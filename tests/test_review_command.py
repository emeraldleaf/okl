"""The review log's store, command and report (#464).

`okl recap --transcript <path> --log-review` writes one row per review (#129); `okl recap --reviews`
reads the rows back. The parser is tested in test_review_log.py, the Stop hook's side in
test_review_log_hook.py. Transcripts are synthetic (tests/review_transcripts.py).
"""
import contextlib
import json
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from review_transcripts import (
    REVIEW_OUT,
    call,
    feedback,
    repo_root,
    result,
    say,
    shown,
    start_review,
    turn,
    two_agents,
    typed,
    user,
    write,
)

from okl import recap
from okl import store as store_mod
from okl.cli import lessons, main
from okl.client import Client
from okl.store import Store

# --- the store ---------------------------------------------------------------------------------


def test_a_session_logged_again_replaces_its_row(tmp_path):
    """One row per (session, repo, review): the transcript grew since the last stop, so the last reading wins."""
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    check = {"agent": "a", "model": "opus", "lessons": ["l1"], "edited": True, "edited_files": ["x.py"],
             "edited_outside": 0, "tests": [], "tokens": 5, "cache_read_tokens": 50, "read": True}
    s.log_review("s1", "r", asked=True, ran=False)
    s.log_review("s1", "r", asked=True, ran=True, files_changed=3, lessons_listed=9, tokens=100,
                 cache_read_tokens=2_000_000, duration_s=40, failed_launches=2, checks=[check])
    s.log_review("s1", "other", asked=False, ran=True)
    s.log_review("s2", "r", asked=True, ran=False)

    mine = s.reviews("r")

    assert [(x.session_id, x.asked, x.ran) for x in mine] == [("s1", True, True), ("s2", True, False)]
    first = mine[0]
    assert (first.files_changed, first.lessons_listed, first.tokens, first.duration_s) == (3, 9, 100, 40)
    assert (first.cache_read_tokens, first.failed_launches) == (2_000_000, 2)
    assert first.checks == (check,) and isinstance(first.asked, bool)
    assert (mine[1].files_changed, mine[1].tokens, mine[1].checks) == (None, None, ())
    assert (mine[1].cache_read_tokens, mine[1].failed_launches) == (None, 0)
    assert len(s.reviews()) == 3 and [x.repo for x in s.reviews("other")] == ["other"]


def test_a_store_from_before_the_log_gains_its_table_when_opened(tmp_path):
    """An older okl never made `review_run`: opening the store makes it, and keeps what was in it."""
    path = tmp_path / "okl.db"
    s = Store(f"sqlite:///{path}")
    s.add_node(store_mod.Node(id="l1", type="Rule", scope="org", title="a lesson"))
    s.close()
    db = sqlite3.connect(path)
    db.execute("DROP TABLE review_run"); db.commit(); db.close()

    reopened = Store(f"sqlite:///{path}")
    reopened.log_review("s", "r", asked=True, ran=False)

    assert [x.session_id for x in reopened.reviews()] == ["s"]
    assert reopened.get_node("l1") is not None


def test_rows_logged_in_the_same_millisecond_come_back_in_one_order(tmp_path, monkeypatch):
    """A tie on the time breaks on repo then session, which both backends hold: a replaced row keeps its
    id on Postgres and gets a new rowid on SQLite, so neither can say which came first."""
    monkeypatch.setattr(store_mod, "_now_ms", lambda: 1_000)
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    for session, repo in (("s1", "r"), ("s2", "r"), ("s0", "other")):
        s.log_review(session, repo, asked=True, ran=False)
    s.log_review("s1", "r", asked=True, ran=True)      # replaced: it must not move to the end

    assert [(x.repo, x.session_id) for x in s.reviews()] == [("other", "s0"), ("r", "s1"), ("r", "s2")]
    assert [x.session_id for x in s.reviews("r")] == ["s1", "s2"]


# --- the command -----------------------------------------------------------------------------------

@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A configured repository with a local store and two lessons."""
    for var in ("OKL_REVIEW_LOG", "OKL_REVIEW_AFTER_WRITING", "OKL_SERVICE_URL", "OKL_DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    r = tmp_path / "repo"; (r / ".okl").mkdir(parents=True)
    (r / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(r)
    c = Client()
    c.record(id="les-a", type="Rule", title="the first lesson", scope="org")
    c.record(id="les-b", type="Rule", title="the second lesson", scope="org")
    return r


def _rows(repo: Path):
    return Client()._local_store().reviews("r")


def _log(tmp_path, repo, *extra):
    """`okl recap --log-review` on the two-agent session whose edits are inside `repo`."""
    t = two_agents(tmp_path, repo)
    return main(["recap", "--transcript", str(t), "--log-review", *extra])


def test_log_review_writes_the_row_and_exits_0(repo, tmp_path, capsys):
    """The command reads the transcript, writes the row with paths relative to the repository, and a
    later stop of the same session replaces it rather than adding a second."""
    t = two_agents(tmp_path, repo)

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    got = capsys.readouterr()
    assert "logged session sess-1" in got.err and got.out == ""
    (row,) = _rows(repo)
    assert (row.session_id, row.asked, row.ran, row.files_changed, row.lessons_listed) == ("sess-1", True, True, 4, 12)
    assert (row.pages_total, row.pages_read) == (1, 1)          # the review came whole, and was read
    assert [c["lessons"] for c in row.checks] == [["les-a"], ["les-b"]]
    assert row.checks[0]["edited_files"] == ["src/x.py"]       # relative to the repository okl runs in
    assert row.checks[0]["model"] == "claude-opus-5-5"
    # the work and the cache reads apart, in the row and in each check
    assert (row.tokens, row.cache_read_tokens) == (111, 61)
    assert [(c["tokens"], c["cache_read_tokens"]) for c in row.checks] == [(12, 4), (12, 4)]
    # a later stop of the same session replaces the row
    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0
    assert len(_rows(repo)) == 1


def test_log_review_exits_0_and_writes_nothing_when_there_was_no_review(repo, tmp_path, capsys):
    """A session with no review, and a transcript that cannot be read, are both exit 0 and no row."""
    quiet = write(tmp_path, [user(0, "x"), turn(5, "m1", say("ok"))], session="quiet")

    assert main(["recap", "--transcript", str(quiet), "--log-review"]) == 0
    assert "nothing logged" in capsys.readouterr().err
    assert main(["recap", "--transcript", str(tmp_path / "gone.jsonl"), "--log-review"]) == 0
    assert "cannot read" in capsys.readouterr().err
    assert _rows(repo) == []


def test_log_review_exits_2_when_the_store_cannot_be_written(repo, tmp_path, monkeypatch, capsys):
    """A store that refuses the write is the failure the caller must hear of."""
    t = two_agents(tmp_path, repo)

    def refuse(self, session_id, repo, runs):
        raise sqlite3.OperationalError("attempt to write a readonly database")
    monkeypatch.setattr(store_mod._SQLiteBackend, "replace_reviews", refuse)

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 2
    err = capsys.readouterr().err
    assert "review log cannot be used" in err and "readonly" in err


def test_log_review_refuses_a_missing_transcript_a_report_and_a_service(repo, tmp_path, monkeypatch, capsys):
    """The other exit-2 cases, each saying why and writing nothing: no transcript named, `--report`
    asked for beside it, and a shared service, which keeps no such log."""
    t = two_agents(tmp_path, repo)

    assert main(["recap", "--log-review"]) == 2
    assert "needs --transcript" in capsys.readouterr().err
    assert main(["recap", "--transcript", str(t), "--log-review", "--report"]) == 2
    assert "--report does not combine" in capsys.readouterr().err
    monkeypatch.setenv("OKL_SERVICE_URL", "http://127.0.0.1:9")
    assert main(["recap", "--transcript", str(t), "--log-review"]) == 2
    assert "use the local store" in capsys.readouterr().err
    assert main(["recap", "--reviews"]) == 2
    assert "use the local store" in capsys.readouterr().err
    monkeypatch.delenv("OKL_SERVICE_URL")
    assert _rows(repo) == []


def test_log_review_writes_nothing_where_the_directory_was_never_set_up(tmp_path, monkeypatch, capsys):
    """A store URL exported does not enroll a directory: with no .okl/config.json found, exit 0 and no
    row, and the database is not even created."""
    bare = tmp_path / "bare"; bare.mkdir()
    monkeypatch.chdir(bare)
    db = tmp_path / "elsewhere.db"
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.delenv("OKL_REVIEW_LOG", raising=False)
    t = two_agents(tmp_path, repo_root(tmp_path))

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    assert "never set up with `okl init`" in capsys.readouterr().err
    assert not db.exists()


def test_log_review_writes_nothing_where_the_review_after_writing_is_off(repo, tmp_path, monkeypatch, capsys):
    """No review is asked for there, so none is logged: `review_after_writing` false in the config, or
    OKL_REVIEW_AFTER_WRITING=0 for one session."""
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "review_after_writing": False}))

    assert _log(tmp_path, repo) == 0
    assert "review after writing is off" in capsys.readouterr().err
    assert _rows(repo) == []

    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.setenv("OKL_REVIEW_AFTER_WRITING", "0")
    assert _log(tmp_path, repo) == 0
    assert _rows(repo) == []
    monkeypatch.delenv("OKL_REVIEW_AFTER_WRITING")
    assert _log(tmp_path, repo) == 0
    assert len(_rows(repo)) == 1       # and with it on, the same session is logged


def test_the_log_has_its_own_off_switch(repo, tmp_path, monkeypatch, capsys):
    """`review_log: false` in the config and OKL_REVIEW_LOG=0 each stop the log and nothing else, the
    environment wins over the config, and a value okl cannot read is refused rather than taken for on."""
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "review_log": False}))
    assert _log(tmp_path, repo) == 0
    assert "the review log is off" in capsys.readouterr().err
    assert _rows(repo) == []

    monkeypatch.setenv("OKL_REVIEW_LOG", "1")       # the environment wins over the config
    assert _log(tmp_path, repo) == 0
    assert len(_rows(repo)) == 1
    monkeypatch.setenv("OKL_REVIEW_LOG", "0")
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    assert _log(tmp_path, repo) == 0
    assert "the review log is off" in capsys.readouterr().err

    monkeypatch.setenv("OKL_REVIEW_LOG", "of")
    assert _log(tmp_path, repo) == 2
    assert "review_log must be on or off" in capsys.readouterr().err
    assert main(["recap"]) == 0     # a setting only the log reads breaks no other command


def test_log_review_and_a_json_report_together_give_one_json_document(repo, tmp_path, capsys):
    """The status of the log goes to stderr, so stdout is the report and only the report."""
    t = two_agents(tmp_path, repo)

    assert main(["recap", "--transcript", str(t), "--log-review", "--reviews", "--format", "json"]) == 0

    got = capsys.readouterr()
    data = json.loads(got.out)
    assert data["sessions"] == 1 and data["ran"] == 1
    assert "logged session sess-1" in got.err


def test_ids_that_are_no_lesson_here_never_reach_the_row(repo, tmp_path, capsys):
    """The command filters what a command line named to the lessons this store has: the sub-agent here
    ran `okl show` on a lesson, on a word that is none, and on text that was never an id."""
    agent = [turn(40, "x1", call("c1", "Bash", command="okl show les-a; okl show passw0rd-hunter2; okl show nope"),
                  usage=(1, 1, 1, 1)),
             turn(41, "x2", call("c2", "mcp__okl__okl_get", id="another-secret"), usage=(1, 1, 1, 1))]
    t = write(tmp_path, [*start_review(), turn(120, "m2", call("tu-a", "Agent", prompt="p"), usage=(1, 1, 1, 1)),
                         result(121, "tu-a", "launched", agentId="hhh")], {"hhh": (None, agent)})

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    (row,) = _rows(repo)
    assert row.checks[0]["lessons"] == ["les-a"]
    assert "hunter2" not in json.dumps(row.checks) and "another-secret" not in json.dumps(row.checks)


def test_a_failed_launch_is_counted_in_the_row(repo, tmp_path):
    """An Agent call that came back as an error started no sub-agent: no check, and a count in the row."""
    bad = call("tu-bad", "Agent", prompt="p")
    t = write(tmp_path, [*start_review(), turn(120, "m2", bad, usage=(1, 1, 1, 1)),
                         result(121, "tu-bad", "no such agent type", error=True)])

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    (row,) = _rows(repo)
    assert (row.failed_launches, row.checks) == (1, ())


def _check(lessons, *, read=True, edited=False):
    return {"agent": "a", "model": "opus", "lessons": lessons, "read": read, "edited": edited,
            "edited_files": [], "edited_outside": 0, "tests": [], "tokens": 1, "cache_read_tokens": 100}


def _fill(store):
    """Four sessions: two reviews with checks, one asked and skipped, one run without being asked."""
    store.log_review("s1", "r", asked=True, ran=True, files_changed=3, lessons_listed=10, tokens=1000,
                     cache_read_tokens=400_000, duration_s=60,
                     checks=[_check(["les-a"], edited=True), _check(["les-b"])])
    store.log_review("s2", "r", asked=True, ran=True, files_changed=2, lessons_listed=10, tokens=3000,
                     cache_read_tokens=2_000_000, duration_s=120, failed_launches=1,
                     checks=[_check(["les-a"]), _check(["les-c"], read=False),
                             _check([])])      # a sub-agent that was given no lesson
    store.log_review("s3", "r", asked=True, ran=False)
    store.log_review("s4", "r", asked=False, ran=True)         # no figures could be read
    store.log_review("s5", "other", asked=True, ran=True)      # another repo's, left out


def test_the_report_counts_what_the_log_holds(repo):
    """The report's figures, from four sessions in one repo and one in another, each hand-counted."""
    store = Client()._local_store()
    _fill(store)

    r = recap.reviews_report(store, "r")

    assert (r["sessions"], r["asked"], r["asked_and_ran"], r["asked_not_run"], r["ran_unasked"]) == (4, 3, 2, 1, 1)
    assert (r["ran"], r["ran_on_changed_files"], r["files_changed_unread"]) == (3, 2, 1)
    assert r["lessons_per_review"] == {"median": 2, "mean": 1.3, "max": 2}      # 2, 2 and 0 lessons
    assert r["reviews_without_subagent"] == 1
    # checks are sub-agents given a lesson: four; one unread; of the three read, one led to an edit
    assert (r["checks"], r["checks_read"], r["checks_unread"], r["checks_acted_on"]) == (4, 3, 1, 1)
    assert r["subagents_without_lesson"] == 1
    assert r["tokens"] == {"median": 2000, "mean": 2000.0, "max": 3000}
    assert r["cache_read_tokens"] == {"median": 1_200_000, "mean": 1_200_000.0, "max": 2_000_000}
    assert r["failed_launches"] == 1
    assert r["duration_s"] == {"median": 90, "mean": 90.0, "max": 120}
    # most checked first, then most edited, then by id; edits count over the checks that were read
    assert [(x["id"], x["checked"], x["read"], x["edited"]) for x in r["lessons"]] == [
        ("les-a", 2, 2, 1), ("les-b", 1, 1, 0), ("les-c", 1, 0, 0)]
    assert r["lessons"][0]["title"] == "the first lesson"
    assert r["lessons"][2]["title"] == "(no longer in the store)"
    assert recap.reviews_report(store, "r", since_ms=int(time.time() * 1000) + 60_000)["sessions"] == 0
    assert len(recap.reviews_report(store, "r", top=1)["lessons"]) == 1


def test_the_report_says_acted_on_not_caught_and_claude_code_only(repo, capsys):
    """An edit after a check is the review acting on a lesson; whether it fixed a real break is what the
    log cannot tell. Other agents leave no transcript, so the report says whose sessions it covers."""
    _fill(Client()._local_store())

    assert main(["recap", "--reviews"]) == 0

    out = capsys.readouterr().out
    assert "Claude Code sessions only" in out
    assert "acted on that lesson, not that it caught a break" in out
    assert "**Asked for:** 3 reviews: 2 ran (67%) and 1 was skipped (1 more ran without being asked)." in out
    assert "**Reviews run:** 3, 2 against changed files (1 where" in out
    assert "**Lessons checked per review:** median 2, mean 1.3, most 2; 1 review started no sub-agent." in out
    assert "**Checks:** 4 (a sub-agent given a lesson); 1 could not be read, and of the 3 that could, 1 (33%)" in out
    # the work is the cost; the reads of the context, far larger and far cheaper, are said apart
    assert ("Tokens: median 2,000, mean 2,000, largest 3,000 (cache reads, which a call makes of the whole "
            "context and which cost far less, not counted: median 1,200,000, largest 2,000,000).") in out
    assert "Duration: median 90 s" in out and "1 Agent call came back as an error" in out
    assert "- [les-a] the first lesson: checked 2×, 1 of the 2 read followed by an edit" in out
    assert "caught" not in out.replace("not that it caught a break", "")     # nothing else claims a catch


def test_the_report_as_json_and_when_nothing_is_logged(repo, capsys):
    """An empty log says so rather than printing zeros; JSON carries the same figures; a window the
    command cannot read is refused."""
    assert main(["recap", "--reviews"]) == 0
    empty = capsys.readouterr().out
    assert "Nothing is logged for this repo yet" in empty and "Claude Code sessions only" in empty

    _fill(Client()._local_store())
    assert main(["recap", "--reviews", "--format", "json", "--limit", "2"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["checks_acted_on"] == 1 and len(data["lessons"]) == 2 and data["lessons_total"] == 3
    assert main(["recap", "--reviews", "--since", "garbled"]) == 2
    assert "cannot read --since" in capsys.readouterr().err


def test_the_review_commands_say_when_nothing_is_configured(tmp_path, monkeypatch, capsys):
    """`--reviews` reads a store, so with none named it refuses as every command does; `--log-review`
    in the same place is not enrolled and says nothing worse than that nothing was logged."""
    for var in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_REVIEW_LOG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert main(["recap", "--reviews"]) == 2
    assert "NOT CONFIGURED" in capsys.readouterr().err
    assert main(["recap", "--transcript", str(tmp_path / "t.jsonl"), "--log-review"]) == 0
    assert "never set up" in capsys.readouterr().err


needs_alarm = pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="needs SIGALRM")


@needs_alarm
def test_the_log_step_is_abandoned_quietly_when_it_runs_past_its_deadline(repo, tmp_path, monkeypatch, capsys):
    """The hook kills the logger at four seconds, but a launcher can leave its child running: the
    command sets an alarm of its own, abandons the log step quietly and exits 0, and puts the alarm and
    its handler back."""
    before = signal.getsignal(signal.SIGALRM)
    monkeypatch.setattr(lessons, "LOG_DEADLINE", 1)
    monkeypatch.setattr(recap, "log_review", lambda *a, **k: time.sleep(30))
    t = two_agents(tmp_path, repo)

    start = time.monotonic()
    code = main(["recap", "--transcript", str(t), "--log-review"])

    assert code == 0 and time.monotonic() - start < 10
    got = capsys.readouterr()
    assert (got.out, got.err) == ("", "")
    assert signal.alarm(0) == 0 and signal.getsignal(signal.SIGALRM) == before     # no alarm left, handler restored
    assert _rows(repo) == []


@needs_alarm
def test_an_alarm_during_the_log_step_still_prints_the_report(repo, tmp_path, monkeypatch, capsys):
    """`--log-review --reviews`: the alarm abandons only the log step. The report is still printed, as one
    JSON document on stdout."""
    _fill(Client()._local_store())
    monkeypatch.setattr(lessons, "LOG_DEADLINE", 1)
    monkeypatch.setattr(recap, "log_review", lambda *a, **k: time.sleep(30))
    t = two_agents(tmp_path, repo)

    code = main(["recap", "--transcript", str(t), "--log-review", "--reviews", "--format", "json"])

    got = capsys.readouterr()
    assert code == 0 and got.err == ""
    assert json.loads(got.out)["sessions"] == 4      # the four rows _fill wrote; the log step wrote none


@needs_alarm
def test_the_reader_cannot_swallow_the_deadline_and_write_a_part_read_row(repo, tmp_path, monkeypatch):
    """The reader catches every Exception so it never fails a stop. The deadline is not one, so a read
    cut off by it leaves no row, rather than a row from what was read so far."""
    from okl import reviewlog

    def slow(path, repo_dir, known_ids):
        time.sleep(30)
    monkeypatch.setattr(lessons, "LOG_DEADLINE", 1)
    monkeypatch.setattr(reviewlog, "_read_all", slow)
    t = two_agents(tmp_path, repo)

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    assert _rows(repo) == []


@needs_alarm
def test_a_log_cut_off_part_way_keeps_the_rows_it_had(repo, tmp_path, monkeypatch):
    """#129: a session logged again has its rows deleted and written anew in one transaction, so the
    deadline falling between the two leaves the rows of the stop before, not none."""
    t = two_agents(tmp_path, repo)
    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0
    before = _rows(repo)

    def slow(run, flag):
        time.sleep(30)
    monkeypatch.setattr(lessons, "LOG_DEADLINE", 1)
    monkeypatch.setattr(store_mod, "_review_values", slow)      # after the DELETE, before any insert

    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0

    assert _rows(repo) == before and len(before) == 1


@needs_alarm
def test_an_alarm_set_before_the_deadline_gets_its_remaining_time_back():
    """The deadline is a guest of the process's one alarm: it puts back the handler that was there, and
    an earlier alarm with the seconds it had left, rather than cancelling it."""
    before = signal.getsignal(signal.SIGALRM)
    signal.alarm(100)
    try:
        with lessons._deadline(5):
            time.sleep(0.05)
        remaining = signal.alarm(0)
    finally:
        signal.alarm(0)

    assert 95 <= remaining <= 100
    assert signal.getsignal(signal.SIGALRM) == before
    with lessons._deadline(5):
        pass
    assert signal.alarm(0) == 0                                 # and with none before, none is left after


def test_the_review_report_says_one_session_not_one_sessions():
    """Counts of one read in the singular (found running the review log end to end before 0.18.0)."""
    from okl import recap
    one = {"repo": "r", "reviews": 1, "sessions": 1, "asked": 1, "asked_and_ran": 1, "asked_not_run": 0, "ran_unasked": 0,
           "ran": 1, "ran_on_changed_files": 1, "files_changed_unread": 0,
           "lessons_per_review": {"median": 1, "mean": 1, "max": 1}, "reviews_without_subagent": 1,
           "checks": 2, "checks_read": 2, "checks_unread": 0, "checks_acted_on": 1, "subagents_without_lesson": 1,
           "tokens": None, "cache_read_tokens": None, "duration_s": None, "failed_launches": 0,
           "lessons": [{"id": "a", "title": "t", "checked": 1, "read": 1, "edited": 1}], "lessons_total": 1}
    out = recap.render_reviews(one)
    for said in ("· 1 review logged, from 1 session", "**Asked for:** 1 review: 1 ran", "1 review started no sub-agent",
                 "(50%) was followed by an edit", "1 sub-agent the review started named no lesson and is not",
                 "(1 lesson checked)"):
        assert said in out, said
    for wrong in ("1 sessions", "1 reviews", "1 sub-agents", "1 lessons"):
        assert wrong not in out, wrong


# --- one row per review (#129) -------------------------------------------------------------------

def _two_reviews(tmp_path: Path) -> Path:
    """One session, two notes, each answered by a review that starts a sub-agent of its own."""
    a1, a2 = (call("tu-a1", "Agent", prompt=shown("les-a")), call("tu-a2", "Agent", prompt=shown("les-b")))

    def review(sec: int, tid: str) -> list[str]:
        return [turn(sec, f"r{tid}", call(tid, "Bash", command="okl check --change")),
                result(sec + 1, tid, REVIEW_OUT)]
    return write(tmp_path, [
        typed(0, "fix it"), feedback(10), *review(20, "tu-r1"),
        turn(30, "m2", a1), result(31, "tu-a1", "done", agentId="aaa"),
        typed(90, "and now this"), feedback(100), *review(120, "tu-r2"),
        turn(130, "m4", a2), result(131, "tu-a2", "done", agentId="bbb")],
        {"aaa": ({"toolUseId": "tu-a1"}, [turn(32, "a1", say("no bearing"))]),
         "bbb": ({"toolUseId": "tu-a2"}, [turn(132, "b1", say("no bearing"))])})


def test_two_notes_and_two_reviews_are_two_rows_each_with_its_own_sub_agents(repo, tmp_path):
    """The session asked twice and ran twice: two rows, keyed by the call that ran each, at the time it
    began, each with its own sub-agent; logged again at a later stop, still two."""
    store = Client()._local_store()
    t = _two_reviews(tmp_path)

    readings, written = recap.log_review(store, "r", t, str(repo))
    rows = store.reviews("r")

    assert written and readings is not None and len(readings) == 2
    assert [(x.session_id, x.review, x.asked, x.ran) for x in rows] == [
        ("sess-1", "tu-r1", True, True), ("sess-1", "tu-r2", True, True)]
    assert [[c["agent"] for c in x.checks] for x in rows] == [["aaa"], ["bbb"]]
    assert [[c["lessons"] for c in x.checks] for x in rows] == [[["les-a"]], [["les-b"]]]
    assert rows[1].at - rows[0].at == 100_000          # each row's time is its own review's start
    assert recap.log_review(store, "r", t, str(repo))[1]
    assert store.reviews("r") == rows                  # no duplicate, nothing moved
    report = recap.reviews_report(store, "r")
    assert (report["reviews"], report["sessions"], report["asked"], report["asked_and_ran"]) == (2, 1, 2, 2)
    assert "· 2 reviews logged, from 1 session" in recap.render_reviews(report)


def test_the_row_a_session_had_before_129_is_replaced_by_its_reviews(repo, tmp_path):
    """A session logged by an older okl has one row with review "": logged now, that row goes, so its
    last review is not counted twice; another session's row, and another repo's, stay."""
    store = Client()._local_store()
    store.log_review("sess-1", "r", asked=True, ran=True)           # the old row, review ""
    store.log_review("sess-0", "r", asked=True, ran=False)
    store.log_review("sess-1", "other", asked=True, ran=False)

    recap.log_review(store, "r", _two_reviews(tmp_path), str(repo))

    assert sorted((x.session_id, x.review) for x in store.reviews("r")) == [
        ("sess-0", ""), ("sess-1", "tu-r1"), ("sess-1", "tu-r2")]
    assert [(x.session_id, x.review) for x in store.reviews("other")] == [("sess-1", "")]


def test_a_session_with_no_review_or_no_transcript_keeps_what_it_had(repo, tmp_path):
    """Nothing asked and nothing run writes nothing, and a transcript that cannot be read deletes nothing."""
    store = Client()._local_store()
    store.log_review("quiet", "r", asked=True, ran=False)
    quiet = write(tmp_path, [user(0, "x"), turn(5, "m1", say("ok"))], session="quiet")

    assert recap.log_review(store, "r", quiet) == ([], False)
    assert recap.log_review(store, "r", tmp_path / "quiet-gone.jsonl") == (None, False)
    assert [(x.session_id, x.review) for x in store.reviews("r")] == [("quiet", "")]


_OLD_REVIEW_RUN = """CREATE TABLE review_run(
    session_id TEXT NOT NULL, repo TEXT NOT NULL, at INTEGER NOT NULL,
    asked INTEGER NOT NULL, ran INTEGER NOT NULL, files_changed INTEGER,
    lessons_listed INTEGER, tokens INTEGER, cache_read_tokens INTEGER, duration_s INTEGER,
    failed_launches INTEGER NOT NULL DEFAULT 0,
    checks TEXT NOT NULL, pages_total INTEGER, pages_read INTEGER, PRIMARY KEY (session_id, repo))"""
# what okl 0.21.0 ran to log a session, with no `review`
_OLD_INSERT = ("INSERT OR REPLACE INTO review_run(session_id, repo, at, asked, ran, files_changed, lessons_listed, "
               "tokens, cache_read_tokens, duration_s, failed_launches, checks, pages_total, pages_read) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)")


def _shape(path: Path) -> tuple:
    with contextlib.closing(sqlite3.connect(path)) as db:
        return (db.execute("SELECT sql FROM sqlite_master WHERE name = 'review_run'").fetchone(),
                db.execute("PRAGMA table_info(review_run)").fetchall(),
                db.execute("SELECT * FROM review_run ORDER BY rowid").fetchall())


def test_a_review_log_from_before_129_gains_the_key_when_opened_and_keeps_its_rows(tmp_path):
    """The key was (session, repo); opened, the table is keyed by review too, its row kept as review "",
    and a second open finds the key and changes nothing (lesson n_967ef9825472)."""
    path = tmp_path / "okl.db"
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute(_OLD_REVIEW_RUN)
        db.execute(_OLD_INSERT, ("s1", "r", 5, 1, 1, 3, 9, 100, 50, 40, 0, "[]", 1, 1))
        db.commit()

    Store(f"sqlite:///{path}").close()
    first = _shape(path)
    Store(f"sqlite:///{path}").close()

    assert _shape(path) == first
    keyed = sorted((col[5], col[1]) for col in first[1] if col[5])
    assert [name for _, name in keyed] == ["session_id", "repo", "review"]
    (row,) = Store(f"sqlite:///{path}").reviews("r")
    assert (row.session_id, row.review, row.at, row.files_changed, row.tokens) == ("s1", "", 5, 3, 100)
    assert (row.pages_total, row.pages_read) == (1, 1)


def test_an_older_okls_write_still_works_on_a_store_keyed_by_review(tmp_path):
    """An okl from before #129 sharing the store names no `review`: its row lands as review "", and its
    second write replaces that row rather than adding one."""
    path = tmp_path / "okl.db"
    s = Store(f"sqlite:///{path}")
    s.log_review("s1", "r", asked=True, ran=True, review="tu-r1", at=10)
    s.close()

    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute(_OLD_INSERT, ("s1", "r", 20, 1, 0, None, None, None, None, None, 0, "[]", None, None))
        db.execute(_OLD_INSERT, ("s1", "r", 30, 1, 1, None, None, None, None, None, 0, "[]", None, None))
        db.commit()

    store = Store(f"sqlite:///{path}")
    rows = store.reviews("r")
    assert [(x.review, x.at, x.ran) for x in rows] == [("tu-r1", 10, True), ("", 30, True)]
    # The report counts the session's own reviews once: the older okl's row repeats its last review.
    assert recap.reviews_report(store, "r")["reviews"] == 1
    store.log_review("s2", "r", asked=True, ran=True, at=40)       # a session only an older okl logged
    assert recap.reviews_report(store, "r")["reviews"] == 2
    store.close()


def test_a_review_log_with_no_key_at_all_migrates_its_last_row_per_session(tmp_path):
    """A table rebuilt with CREATE TABLE AS (as an earlier test of this file does) has no key and can
    hold a session twice: the migration keeps the later row."""
    path = tmp_path / "okl.db"
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE review_run(session_id TEXT, repo TEXT, at INTEGER, asked INTEGER, ran INTEGER, "
                   "files_changed INTEGER, lessons_listed INTEGER, tokens INTEGER, cache_read_tokens INTEGER, "
                   "duration_s INTEGER, failed_launches INTEGER, checks TEXT)")
        for at in (1, 2):
            db.execute("INSERT INTO review_run VALUES('s1', 'r', ?, 1, 1, NULL, NULL, NULL, NULL, NULL, 0, '[]')",
                       (at,))
        db.commit()

    assert [(x.session_id, x.review, x.at) for x in Store(f"sqlite:///{path}").reviews("r")] == [("s1", "", 2)]


# --- pages (#481): how many the review had, and how many came back -----------------------------

def test_a_row_keeps_its_pages_and_an_older_table_gains_the_columns(tmp_path):
    """The pages logged come back; a review_run table from before pages gains both columns when opened,
    and its rows read as not known."""
    path = tmp_path / "okl.db"
    s = Store(f"sqlite:///{path}")
    s.log_review("old", "r", asked=True, ran=True)
    s.close()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE r2 AS SELECT session_id, repo, at, asked, ran, files_changed, lessons_listed, tokens, "
               "cache_read_tokens, duration_s, failed_launches, checks FROM review_run")
    db.execute("DROP TABLE review_run"); db.execute("ALTER TABLE r2 RENAME TO review_run"); db.commit(); db.close()

    reopened = Store(f"sqlite:///{path}")
    reopened.log_review("new", "r", asked=True, ran=True, pages_total=3, pages_read=2)

    rows = {x.session_id: x for x in reopened.reviews("r")}
    assert (rows["old"].pages_total, rows["old"].pages_read) == (None, None)
    assert (rows["new"].pages_total, rows["new"].pages_read) == (3, 2)


def test_the_report_says_how_many_paged_reviews_read_every_page(tmp_path):
    """Only reviews that came in pages count; one that came whole is not a paged review."""
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    s.log_review("a", "r", asked=True, ran=True, files_changed=1, pages_total=2, pages_read=2)
    s.log_review("b", "r", asked=True, ran=True, files_changed=1, pages_total=3, pages_read=1)
    s.log_review("c", "r", asked=True, ran=True, files_changed=1, pages_total=1, pages_read=1)
    data = recap.reviews_report(s, "r")
    assert (data["paged"], data["paged_read_every_page"]) == (2, 1)
    assert "**Pages:** 2 reviews came in pages; 1 (50%) read every page." in recap.render_reviews(data)


# --- the review at a push, tallied from its own records (#537) -----------------------------------

def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, check=True).stdout


def _keep(folder: Path, name: str, record) -> None:
    """Write one file as ci/lesson-review.sh keeps them, in the repository's git directory."""
    state = folder / ".git" / recap.PUSH_STATE
    state.mkdir(parents=True, exist_ok=True)
    (state / name).write_text(record if isinstance(record, str) else json.dumps(record))


def _local(at: str) -> str:
    """A record's time as the report prints it, in this machine's zone: the report is in local time, so an
    expected date written out in UTC would fail east of the date line's morning."""
    return recap._ms_iso(recap._iso_ms(at.replace(" ", "T").replace("Z", ":00Z")))


def _change(at: str, broken: list, *, again: bool = False, seconds: int = 60, held: int = 8) -> dict:
    """A change's record, in the script's own shape (its MARKER)."""
    return {"at": at, "base": "origin/main", "broken": broken, "seconds": seconds, "again": again,
            "breaks": len(set(broken)), "holds": held, "no bearing": 10 - len(set(broken)) - held}


@pytest.fixture
def pushed(repo):
    """The configured repository as a git repository, with records of four changes reviewed at a push:
    three first reviews and one second look, a branch's record, a file that is no JSON, and a record
    with no date."""
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start")
    _keep(repo, "a.json", _change("2026-11-23 10:00Z", ["les-a", "les-gone"], seconds=100))
    _keep(repo, "b.json", _change("2026-11-25 10:00Z", ["les-a", "les-a", "les-b"], seconds=300))   # an id twice counts once
    _keep(repo, "c.json", _change("2026-11-26 10:00Z", [], seconds=200, held=9))
    _keep(repo, "d.json", _change("2026-11-27 10:00Z", ["les-a"], again=True))                     # a second look
    _keep(repo, "branch-0123.json", {"at": "2026-11-27 10:00Z", "base": "x", "head": "y", "broken": ["les-b"],
                                     "unfinished": [], "count": {"breaks": 1, "holds": 0, "no bearing": 0}})
    _keep(repo, "e.json", "{not json")
    _keep(repo, "f.json", {"broken": ["les-b"], "seconds": 5})
    _keep(repo, "g.json.lock", "")
    return repo


def test_the_push_reviews_are_tallied_once_per_change_reviewed_in_full(pushed):
    """A lesson counts once per first review that reported it: a second look checks only what the first
    reported, a branch's record joins several reviews, and neither is counted again."""
    assert main(["verify", "les-b", "--run", "true", "--expect", ""]) == 0     # a check that ran and passed
    store = Client()._local_store()

    r = recap.push_reviews_report(store, str(pushed))

    assert (r["reviews"], r["second_looks"], r["reviews_reporting_a_break"]) == (3, 1, 2)
    assert (r["lessons_checked"], r["reported_broken"]) == (30, 4)             # 2 + 2 breaks, of 10 lessons a review
    assert r["seconds"] == {"median": 200, "mean": 200.0, "max": 300}
    assert [(x["id"], x["reviews"], x["has_check"]) for x in r["lessons"]] == [
        ("les-a", 2, False), ("les-b", 1, True), ("les-gone", 1, False)]
    assert r["lessons"][0]["title"] == "the first lesson" and r["lessons"][2]["title"] == "(no longer in the store)"
    assert r["lessons"][0]["last"] == _local("2026-11-25 10:00Z") and r["lessons_total"] == 3
    assert len(recap.push_reviews_report(store, str(pushed), top=1)["lessons"]) == 1


def test_the_push_tally_keeps_to_its_window(pushed):
    """`--since` leaves out the reviews before it, as it does for the rest of the log."""
    store = Client()._local_store()
    since = recap._iso_ms("2026-11-25T00:00:00Z")

    r = recap.push_reviews_report(store, str(pushed), since_ms=since)

    assert (r["reviews"], r["second_looks"], r["reported_broken"]) == (2, 1, 2)
    assert [(x["id"], x["reviews"]) for x in r["lessons"]] == [("les-a", 1), ("les-b", 1)]
    later = recap.push_reviews_report(store, str(pushed), since_ms=recap._iso_ms("2027-01-01T00:00:00Z"))
    assert (later["reviews"], later["second_looks"], later["lessons"], later["first"]) == (0, 0, [], None)
    assert "No change was reviewed in this window." in recap.render_push_reviews(later)


def test_a_worktree_reads_the_records_its_checkout_keeps(pushed, tmp_path):
    """The script keeps its records in the common git directory, which a worktree shares."""
    tree = tmp_path / "tree"
    _git(pushed, "worktree", "add", "-q", str(tree))
    assert len(recap.push_records(str(tree))) == 4 and len(recap.push_records(str(pushed))) == 4


def test_where_the_review_at_a_push_never_ran_the_log_says_so(repo, tmp_path, capsys):
    """No git repository, or one with no records, is not a list of zeros: the report says it kept none."""
    assert recap.push_records(str(repo)) is None                    # the fixture's folder is no git repository
    _git(repo, "init", "-q")
    assert recap.push_records(str(repo)) is None                    # a repository with no folder of records
    assert recap.push_reviews_report(Client()._local_store(), str(repo)) is None
    assert main(["recap", "--reviews"]) == 0
    out = capsys.readouterr().out
    assert "## The review at a push" in out and "It has kept no record in this clone" in out


def _run_line(at: str, findings: list, **more) -> str:
    """One line of the runs log, in the script's own shape."""
    return json.dumps({"at": at, "branch": "b", "base": "x", "head": "y", "again": False, "in_scope": 30,
                       "picked": [f["id"] for f in findings], "findings": findings, "unfinished": [],
                       "seconds": 60, **more})


def test_the_runs_log_says_which_reviews_kept_their_findings(pushed, capsys):
    """The records keep the ids reported broken and nothing of why (#129). The runs log keeps every
    verdict with the checker's finding, from its first line on. The log says how many of the reviews in
    full kept theirs, measured against all of them (lesson measure-the-population-not-the-slice): a
    review counts only where the line of the run that made its record is there. Second looks and runs
    that stopped short are counted apart, and a missing log is never read as runs that found nothing."""
    store = Client()._local_store()
    assert recap.push_runs(str(pushed)) is None, "no log yet is not an empty one"
    none_yet = recap.push_reviews_report(store, str(pushed))
    assert (none_yet["runs_kept"], none_yet["log_began"], none_yet["reviews_kept"], none_yet["reviews_ids_only"]) == (
        0, None, 0, 3)
    assert ("**Findings kept:** none yet: the 3 reviews in full in this window kept only the ids of the lessons "
            "reported broken." in recap.render_push_reviews(none_yet))
    held = {"id": "les-a", "verdict": "holds", "file": "", "line": 0, "finding": "it holds"}
    broke = {"id": "les-b", "verdict": "breaks", "file": "a.py", "line": 2, "finding": "it breaks"}
    _keep(pushed, recap.RUNS_LOG, "\n".join([
        _run_line("2026-11-26T09:56:50Z", [held, broke], seconds=200),    # the run that made the 11-26 10:00 record
        "{cut off",
        _run_line("2026-11-28T09:00:00Z", [held], again=True),
        _run_line("2026-11-28T12:00:00Z", [], unfinished=[{"id": "les-a", "why": "timed out"}]),
        json.dumps({"at": "2026-11-29T12:00:00Z", "again": False, "findings": 5}),   # from no writer of ours
        ""]))

    assert [r["at"] for r in recap.push_runs(str(pushed))][:2] == ["2026-11-26T09:56:50Z", "2026-11-28T09:00:00Z"]
    r = recap.push_reviews_report(store, str(pushed))
    assert (r["reviews"], r["reviews_kept"], r["reviews_ids_only"]) == (3, 1, 2)
    assert (r["runs_kept"], r["verdicts_kept"], r["second_looks_kept"], r["runs_unfinished"]) == (4, 3, 1, 2)
    assert r["log_began"] == recap._ms_iso(recap._iso_ms("2026-11-26T09:56:50Z"))
    later = recap.push_reviews_report(store, str(pushed), since_ms=recap._iso_ms("2026-11-27T00:00:00Z"))
    assert (later["reviews_kept"], later["runs_kept"], later["verdicts_kept"]) == (0, 3, 1)
    assert main(["recap", "--reviews"]) == 0
    out = capsys.readouterr().out
    assert ("**Findings kept:** 1 of the 3 reviews in full in this window kept every verdict with the checker's "
            "finding, in `runs.jsonl` in the same folder, which began") in out
    assert ("; the other 2 kept only the ids of the lessons reported broken (from before the log began, or a copy "
            "of the script older than it). The log also keeps 1 second look and 2 runs that stopped before every "
            "lesson had a verdict: 3 verdicts in all in this window.") in out


def test_a_record_is_matched_to_its_run_by_when_the_run_ended_and_how_long_it_took():
    """A record's time is when its run ended, to the minute; a line's is when its run began, to the
    second. A run that began and ended inside the record's minute is the record's run, though it began
    after the time the record gives; one that ended a minute later, or took another time, is not."""
    record = {"at": "2026-11-26 10:00Z", "seconds": 20}
    at = recap._push_at(record)
    assert at is not None
    line = {"at": "2026-11-26T10:00:30Z", "seconds": 20}
    assert recap._made(line, at, record)
    assert not recap._made({**line, "at": "2026-11-26T10:01:45Z"}, at, record), "it ended two minutes on"
    assert not recap._made({**line, "seconds": 45}, at, {**record, "seconds": 200}), "another run's length"
    assert not recap._made({**line, "seconds": "20"}, at, record), "no length, no match"


def test_the_command_prints_the_push_tally_and_carries_it_in_json(pushed, capsys):
    """`okl recap --reviews` ends with the review at a push, and says what a count is and is not."""
    assert main(["recap", "--reviews"]) == 0
    out = capsys.readouterr().out
    assert (f"**Changes reviewed in full:** 3, from {_local('2026-11-23 10:00Z')} to {_local('2026-11-27 10:00Z')}, "
            "and 1 second look at a change already reviewed") in out
    assert "A review took a median of 200 s." in out
    assert "**Reported broken:** 4 of the 30 lessons checked, in 2 of the 3 reviews (67%)." in out
    assert f"- [les-a] the first lesson: in 2 reviews, last {_local('2026-11-25 10:00Z')}" in out
    assert "; no check of its own proves it" in out.split("- [les-a]")[1].splitlines()[0]
    assert "the checker's verdict on one change, not a confirmed break" in out
    assert main(["recap", "--reviews", "--format", "json", "--limit", "1", "--since", "2026-11-24"]) == 0
    data = json.loads(capsys.readouterr().out)["at_a_push"]
    assert (data["reviews"], data["second_looks"], len(data["lessons"]), data["lessons_total"]) == (2, 1, 1, 2)

