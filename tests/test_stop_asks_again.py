"""The Stop hook asks again when there is new work since it last asked (#391), and a review after writing that
could not run is still owed.

It asked once per session id, ever: a session that ran for days was asked at its first stop and never again, and
where that first stop came before the repo's first commit, the one question went to a review okl could not run.
Real repositories, the shipped hook and this checkout's okl; only the clock is moved, by dating the hook's record."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from hook_output import blocked, let_through
from review_transcripts import (
    REVIEW_OUT,
    call,
    feedback,
    notification,
    result,
    say,
    shown,
    stop_summary,
    turn,
    typed,
    user,
)

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "src" / "okl" / "scaffold" / "hooks" / "stop-okl-encode.sh"


def _git(where: Path, *args: str, at: str = "") -> str:
    dated = {f"GIT_{who}_DATE": f"{at} +0000" for who in ("AUTHOR", "COMMITTER") if at}
    env = {**os.environ, **dated, **{f"GIT_{who}_{what}": "t@t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}
    return subprocess.run(["git", "-C", str(where), "-c", "commit.gpgsign=false", *args], check=True, capture_output=True,
                          text=True, env=env).stdout


LONG_AGO = "1700000000"


def _commit(where: Path, name: str, text: str = "x = 1\n", at: str = "") -> None:
    (where / name).write_text(text)
    _git(where, "add", "-A")
    _git(where, "commit", "-qm", f"add {name}", at=at)


@pytest.fixture
def project(tmp_path):
    """A repo set up for okl, with no commit yet, and a function that stops a session in it."""
    repo = tmp_path / "repo"; (repo / ".okl").mkdir(parents=True)
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    (repo / ".gitignore").write_text(".okl/\n")
    _git(repo, "init", "-q", "-b", "main")
    markers = tmp_path / "markers"; markers.mkdir()
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(markers), "PYTHONPATH": str(ROOT / "src"),
            "OKL_BIN": f"{sys.executable} -m okl"}

    def stop(session: str = "s", active: bool = False, where: Path = repo, transcript: str = "", **env: str):
        return subprocess.run(["bash", str(HOOK)], cwd=where, text=True, capture_output=True,
                              env={**base, "CLAUDE_PROJECT_DIR": str(where), **env},
                              input=json.dumps({"session_id": session, "stop_hook_active": active,
                                                "transcript_path": transcript}))
    stop.markers = markers
    return repo, stop


def _age(markers: Path, seconds: int) -> None:
    """Date what the hook remembers `seconds` back, as if it had asked then."""
    for record in markers.glob("okl-asked-*"):
        first, *rest = record.read_text().splitlines()
        when, *state = first.split()
        record.write_text("\n".join([" ".join([str(int(when) - seconds), *state]), *rest]) + "\n")
        os.utime(record, (int(when) - seconds,) * 2)


def test_a_commit_after_the_question_was_answered_is_asked_about(project):
    """The bug in #391: the second pull request of a session was never asked about. The repeat is short, and
    still says how to record a lesson and asks for the review."""
    repo, stop = project
    _commit(repo, "app.py")
    _git(repo, "checkout", "-qb", "one"); _commit(repo, "one.py")
    first = blocked(stop())
    assert "REVIEW AFTER WRITING" in first and "Three independent axes" in first
    assert "a fact you had to look up" in first
    assert let_through(stop(active=True))
    assert let_through(stop()), "nothing new since the answer"
    _commit(repo, "two.py")
    again = blocked(stop())
    assert "REVIEW AFTER WRITING" in again and "okl record" in again
    assert "a fact you had to look up" in again, "12 hours of research added no lesson: the question named no such thing"
    assert "ENCODING LOOP" in again and "Three independent axes" not in again and len(again) < len(first) / 2
    assert let_through(stop(active=True)) and let_through(stop())


def test_a_repeat_asks_for_a_review_of_the_new_work_only(project):
    """A review starts a sub-agent for each lesson it checks, so the whole branch reviewed again after each
    commit is the dearest part of asking again. The commit is named only where what came before it was asked
    about and answered: after an interrupted answer the review covers all of it."""
    repo, stop = project
    _commit(repo, "app.py")
    _git(repo, "checkout", "-qb", "one"); _commit(repo, "one.py")
    assert "okl check --change " not in blocked(stop()).replace("`okl check --change`", "")
    upto = _git(repo, "rev-parse", "HEAD").strip()[:12]
    _commit(repo, "fix.py")                                    # while answering: nothing has reviewed it
    assert let_through(stop(active=True)) and let_through(stop())
    _commit(repo, "two.py")
    assert f"`okl check --change {upto}`" in blocked(stop())
    _commit(repo, "three.py")                                  # the person interrupted: no stop after the block
    assert "okl asked for this review before" not in blocked(stop())
    assert let_through(stop(active=True))
    _git(repo, "commit", "-q", "--amend", "-m", "three, reworded")
    assert "okl asked for this review before" not in blocked(stop()), "the commit it was asked at is gone"


def test_what_the_agent_commits_while_answering_is_not_new_work(project):
    """The review's own fixes, committed before the agent stops again, belong to the question it is answering:
    asked about in turn, every review would have started another."""
    repo, stop = project
    _commit(repo, "app.py")
    assert blocked(stop())
    _commit(repo, "fix.py")
    assert let_through(stop(active=True))
    assert let_through(stop())


def _transcript(path: Path, *lines: str) -> str:
    path.write_text("\n".join([user(0, "x"), feedback(10), turn(20, "m1", call("rev", "Bash", command="okl check --change")),
                               result(21, "rev", REVIEW_OUT), turn(30, "m2", call("a1", "Agent", prompt=shown("les-a"))),
                               result(31, "a1", "launched", agentId="aaa", status="async_launched"), *lines]) + "\n")
    return str(path)


@pytest.mark.parametrize("log", ["1", "0"], ids=["log on", "log off"])
def test_the_answer_lasts_as_long_as_the_checks_it_started(project, tmp_path, log):
    """An agent stops while its sub-agents check in the background, and commits what they find after they
    report. Taken as answered at that first stop, each review's own fixes started another review."""
    repo, stop = project
    _commit(repo, "app.py")
    said = tmp_path / "t.jsonl"
    running = _transcript(said)
    kw = {"transcript": running, "OKL_REVIEW_LOG": log}
    assert blocked(stop(**kw)) and let_through(stop(active=True, **kw))
    _commit(repo, "fix.py")
    assert let_through(stop(**kw)), "a check is still running"
    _transcript(said, stop_summary(40), notification(50, "aaa"))
    _commit(repo, "fix2.py")
    assert let_through(stop(**kw)), "the review ends here, with its last fix"
    assert let_through(stop(**kw))
    _commit(repo, "next.py")
    assert blocked(stop(**kw))


def test_work_a_person_asks_for_once_the_checks_are_back_is_new(project, tmp_path):
    """Every check had reported when the person typed, so the review read as finished, and what they asked for next
    was taken as part of the answer: committed, and never asked about."""
    repo, stop = project
    _commit(repo, "app.py")
    said = tmp_path / "t.jsonl"
    running = _transcript(said)
    assert blocked(stop(transcript=running)) and let_through(stop(active=True, transcript=running))
    _transcript(said, stop_summary(40), notification(50, "aaa"), typed(60, "now build the next thing"))
    _commit(repo, "next.py")
    assert blocked(stop(transcript=running))


@pytest.mark.parametrize("log", ["1", "0"], ids=["log on", "log off"])
def test_a_review_in_another_repository_does_not_answer_for_this_one(project, tmp_path, log):
    """The person moves on before the checks here report, and the agent reviews a change in another project, whole:
    read as this one's review, finished, it took what was committed here since as part of the answer."""
    repo, stop = project
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    _commit(repo, "app.py")
    said = tmp_path / "t.jsonl"
    kw = {"transcript": _transcript(said), "OKL_REVIEW_LOG": log}
    assert blocked(stop(**kw)) and let_through(stop(active=True, **kw))
    _transcript(said, stop_summary(40), typed(50, "the other project first"),
                turn(60, "o1", call("there", "Bash", command=f"cd {other} && okl check --change main")),
                result(61, "there", REVIEW_OUT), turn(62, "o2", say("OKL VERDICTS: held=les-a")))
    _commit(repo, "next.py")
    assert blocked(stop(**kw))


@pytest.mark.parametrize("lost", ["the person typed", "an hour went by"])
def test_a_check_that_never_reports_does_not_silence_okl(project, tmp_path, lost):
    """A lost sub-agent would hold the answer open for ever, and okl would never ask again."""
    repo, stop = project
    _commit(repo, "app.py", at=LONG_AGO)
    (repo / "app.py").write_text("x = 2\n")
    said = tmp_path / "t.jsonl"
    running = _transcript(said)
    assert blocked(stop(transcript=running)) and let_through(stop(active=True, transcript=running))
    if lost == "the person typed":
        _transcript(said, stop_summary(40), typed(50, "never mind, build the next thing"))
    else:
        _age(stop.markers, 3601)
    _commit(repo, "next.py")
    assert blocked(stop(transcript=running))


def test_another_hooks_block_does_not_answer_for_okl(project):
    """stop_hook_active is true after any Stop hook's block. Work committed under another tool's block, when okl
    had asked nothing, was not answered for."""
    repo, stop = project
    _commit(repo, "app.py")
    assert blocked(stop()) and let_through(stop(active=True))
    _commit(repo, "later.py")
    assert let_through(stop(active=True)), "never a second block in a row"
    assert blocked(stop())


def test_a_review_that_could_not_run_is_owed_until_it_can(project):
    """The table in #391's newest comment: a commit on `work`, an edited file and no `main`, so okl's note said it
    could list nothing, and the session counted as asked, so no review was ever asked for. It is asked for at
    the first stop where okl can list the change, with no commit since, and not at the ones before; and a
    commit after that is asked about as well."""
    repo, stop = project
    _git(repo, "checkout", "-q", "--orphan", "work")
    _commit(repo, "app.py")
    (repo / "app.py").write_text("x = 2\n")
    assert "could not list the changes" in blocked(stop())
    assert let_through(stop(active=True))
    assert let_through(stop()), "still nothing to compare with: not asked at every stop"
    _git(repo, "branch", "main")
    owed = blocked(stop())
    assert "REVIEW AFTER WRITING (on" in owed and "could not list" not in owed
    assert let_through(stop(active=True)) and let_through(stop()), "asked for once it ran"
    _commit(repo, "later.py")
    assert "REVIEW AFTER WRITING (on" in blocked(stop())


def test_the_first_commits_of_a_new_repo_are_asked_about(project):
    """How it was found: set up, first stop before any commit, then a day of pull requests and no review."""
    repo, stop = project
    (repo / "app.py").write_text("x = 1\n")
    assert blocked(stop()) and let_through(stop(active=True))
    _commit(repo, "app.py", "x = 2\n")
    _git(repo, "checkout", "-qb", "feature"); _commit(repo, "feature.py")
    assert "REVIEW AFTER WRITING (on" in blocked(stop())


def test_an_edit_not_committed_is_asked_about_once_an_hour_has_passed(project):
    """An agent whose user commits by hand has no commit to go by. Asked at every stop with an edit, it would be
    asked in every turn, so an edit waits for the hour the hook already counts as recent."""
    repo, stop = project
    _commit(repo, "app.py", at=LONG_AGO)
    (repo / "app.py").write_text("x = 2\n")
    assert blocked(stop()) and let_through(stop(active=True))
    (repo / "app.py").write_text("x = 3\n")
    assert let_through(stop())
    _age(stop.markers, 3601)
    assert blocked(stop()) and let_through(stop(active=True))
    _age(stop.markers, 3601)
    os.utime(repo / "app.py", (1, 1))
    assert let_through(stop()), "a dirty file nobody touched since is not new work"


def test_a_commit_in_another_worktree_and_old_work_pulled_in(project, tmp_path):
    """New work is looked for in every worktree. A branch checked out, or old commits brought in, is not work
    done since the question."""
    repo, stop = project
    _commit(repo, "app.py")
    _git(repo, "checkout", "-qb", "old"); _commit(repo, "old.py", at=LONG_AGO)
    _git(repo, "checkout", "-q", "main")
    assert blocked(stop()) and let_through(stop(active=True))
    _git(repo, "checkout", "-q", "old")
    assert let_through(stop()), "an old commit checked out since is no new work"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    assert let_through(stop())
    _commit(tmp_path / "side", "side.py")
    assert str(tmp_path / "side") in blocked(stop())


def test_commits_pulled_in_are_not_this_sessions_work(project, tmp_path):
    """Someone else's commit, made after the question and pulled, is dated since but was not made here."""
    repo, stop = project
    _commit(repo, "app.py")
    theirs = tmp_path / "theirs"
    subprocess.run(["git", "clone", "-q", str(repo), str(theirs)], check=True)
    assert blocked(stop()) and let_through(stop(active=True))
    _commit(theirs, "theirs.py")
    _git(repo, "pull", "-q", "--ff-only", str(theirs), "main")
    assert (repo / "theirs.py").exists() and let_through(stop())


@pytest.mark.parametrize("reflog", ["true", "false"])
def test_a_commit_is_seen_whatever_its_message_or_the_repos_reflog(project, reflog):
    """A subject that is no valid UTF-8 stops macOS's sed in a UTF-8 locale, and a repo can keep no reflog."""
    repo, stop = project
    _git(repo, "config", "core.logAllRefUpdates", reflog)
    _git(repo, "config", "i18n.commitEncoding", "latin-1"); _git(repo, "config", "i18n.logOutputEncoding", "latin-1")
    _commit(repo, "app.py")
    assert blocked(stop(LC_ALL="en_US.UTF-8")) and let_through(stop(active=True, LC_ALL="en_US.UTF-8"))
    (repo / "b.py").write_text("b = 1\n"); _git(repo, "add", "-A")
    message = repo.parent / "message"; message.write_bytes("caf\xe9".encode("latin-1"))
    _git(repo, "commit", "-qF", str(message))
    assert blocked(stop(LC_ALL="en_US.UTF-8")) and let_through(stop(active=True, LC_ALL="en_US.UTF-8"))
    assert let_through(stop(LC_ALL="en_US.UTF-8"))


def test_a_repeat_names_the_worktree_whose_work_it_is_about(project, tmp_path):
    """The note named worktrees with work in the last hour, and a repeat can be about older work."""
    repo, stop = project
    _commit(repo, "app.py", at=LONG_AGO)
    (repo / "app.py").write_text("x = 2\n")
    _git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    assert blocked(stop()) and let_through(stop(active=True))
    _age(stop.markers, 6000)
    _commit(tmp_path / "side", "side.py", at=str(int(time.time()) - 5400))
    os.utime(tmp_path / "side" / "side.py", (1, 1)); os.utime(repo / "app.py", (1, 1))
    again = blocked(stop())
    assert str(tmp_path / "side") in again and "since okl last asked" in again


def test_an_edit_in_the_second_the_answer_came_is_still_new(project):
    """The record's first line counts whole seconds; the file's own time tells the two apart."""
    repo, stop = project
    _commit(repo, "app.py", at=LONG_AGO)
    (repo / "app.py").write_text("x = 2\n")
    assert blocked(stop()) and let_through(stop(active=True))
    _age(stop.markers, 4000)
    [record] = stop.markers.glob("okl-asked-*")
    answered = record.stat().st_mtime
    os.utime(repo / "app.py", (answered - 0.4,) * 2)
    assert let_through(stop())
    os.utime(repo / "app.py", (answered + 0.4,) * 2)
    assert blocked(stop())


def test_a_review_stays_owed_while_okl_itself_fails(project, tmp_path):
    """okl that crashes says nothing at all. Read as nothing to review, it cleared the debt."""
    repo, stop = project
    okl = tmp_path / "okl"
    okl.write_text(f'#!/bin/sh\n[ "$2" = --change ] && [ -e {tmp_path}/broken ] && exit 1\nexec {sys.executable} -m okl "$@"\n')
    okl.chmod(0o755)
    (tmp_path / "broken").touch()
    _commit(repo, "app.py")
    _git(repo, "checkout", "-qb", "one"); _commit(repo, "one.py")
    assert "REVIEW AFTER WRITING" not in blocked(stop(OKL_BIN=str(okl)))
    assert let_through(stop(active=True, OKL_BIN=str(okl))) and let_through(stop(OKL_BIN=str(okl)))
    (tmp_path / "broken").unlink()
    assert "REVIEW AFTER WRITING (on" in blocked(stop(OKL_BIN=str(okl)))


def test_the_record_is_this_checkouts_and_a_damaged_one_asks(project, tmp_path):
    """One session id used from two checkouts is asked in each (lesson temp-marker-keyed-by-scope), a session id
    that is no plain name puts nothing outside the temp folder, and a link planted at the record's name is
    replaced and never written through."""
    repo, stop = project
    _commit(repo, "app.py")
    other = tmp_path / "other"; (other / ".okl").mkdir(parents=True)
    (other / ".okl" / "config.json").write_text(json.dumps({"repo": "o"}))
    _git(other, "init", "-q", "-b", "main"); _commit(other, "b.py")
    assert blocked(stop())
    [record] = stop.markers.glob("okl-asked-s-*")
    assert blocked(stop(where=other))
    assert let_through(stop()) and let_through(stop(where=other))
    victim = tmp_path / "victim"; victim.write_text("mine")
    record.unlink(); record.symlink_to(victim)
    assert blocked(stop()), "a record okl did not write says nothing about what was asked"
    assert victim.read_text() == "mine" and not record.is_symlink()
    before = set(tmp_path.iterdir())
    assert blocked(stop(session="x/../../s4"))
    assert set(tmp_path.iterdir()) == before


def test_a_repeat_lists_only_what_failed_since_the_last_question(project, tmp_path):
    """The failures listed as candidates came from the whole transcript, so a repeat named the ones already
    answered for."""
    repo, stop = project
    _commit(repo, "app.py")

    def failure(command: str, stamp: str) -> str:
        use = {"type": "tool_use", "id": command, "name": "Bash", "input": {"command": command}}
        result = {"type": "tool_result", "tool_use_id": command, "is_error": True, "content": "Exit code 1\nboom"}
        return "".join(json.dumps({"timestamp": stamp, "message": {"content": [part]}}) + "\n" for part in (use, result))
    log = tmp_path / "t.jsonl"; log.write_text(failure("make first", "2020-01-01T00:00:00.000Z"))
    assert "make first" in blocked(stop(transcript=str(log)))
    assert let_through(stop(active=True))
    _commit(repo, "two.py")
    log.write_text(log.read_text() + failure("make second", "2099-01-01T00:00:00.000Z"))
    again = blocked(stop(transcript=str(log)))
    assert "make second" in again and "make first" not in again
