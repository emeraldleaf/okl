"""What the review log keeps of the change a review read, and of what it found (#605).

The review after writing, the review at a push and the one in CI check the same lessons against much the
same code. Whether the later ones find anything new could not be told: the first never wrote down which
change it read, nor what it found for a lesson. It now records an id for the change, the same once the work
is committed and pushed, and the agent's verdict for each lesson. Three things must hold, and the tests here
are about them: a lesson no one gave a verdict for is never counted as held, a row from before this is never
counted as no overlap, and the words a checker is asked are the ones that were measured.
"""
import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from review_transcripts import (
    REVIEW_OUT,
    call,
    feedback,
    handback,
    repo_root,
    result,
    say,
    turn,
    two_agents,
    typed,
    write,
)

from okl import changes, core, recap, reviewlog
from okl import store as store_mod
from okl.cli import main
from okl.client import Client
from okl.store import Node, Store

GIT = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
BASE = "a" * 40
DIFF = "0123456789abcdef" * 2


def _git(r: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(r), *GIT, *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """main with a few files, and a branch `work` with every kind of work: one commit, an edit not added,
    one added, a deletion, a rename, a file never added and one git ignores."""
    if shutil.which("git") is None:
        pytest.skip("git not available")
    for var in ("OKL_REVIEW_LOG", "OKL_REVIEW_AFTER_WRITING", "OKL_SERVICE_URL", "OKL_DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    r = tmp_path / "r"; r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    for name in ("edited.py", "added.py", "gone.py", "old name.py", "run.sh"):
        (r / name).write_text(f"# {name}\n")
    (r / ".gitignore").write_text(".okl/\n*.log\n")
    _git(r, "add", "-A"); _git(r, "commit", "-qm", "base")
    _git(r, "switch", "-qc", "work")
    (r / "committed.py").write_text("x = 1\n"); _git(r, "add", "-A"); _git(r, "commit", "-qm", "work")
    (r / "edited.py").write_text("edited\n")
    (r / "added.py").write_text("added\n"); _git(r, "add", "added.py")
    (r / "gone.py").unlink()
    (r / "old name.py").rename(r / "né w.py")
    (r / "noise.log").write_text("ignored\n")
    (r / ".okl").mkdir(); (r / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(r)
    return r


# --- the change's id -------------------------------------------------------------------------------

def test_work_not_committed_has_the_id_it_has_once_committed(repo):
    """The point of the id: the review after writing reads work in progress, the review at a push reads
    commits, and one change is one id to both, in one commit or in several, from any folder."""
    base = _git(repo, "rev-parse", "main").strip()
    before = changes.diff_id(base)
    assert re.fullmatch(r"[0-9a-f]{32}", before)
    (repo / "sub").mkdir()
    assert changes.diff_id(base, repo_dir=str(repo / "sub")) == before

    _git(repo, "add", "edited.py"); _git(repo, "commit", "-qm", "part")
    assert changes.diff_id(base) == before and changes.diff_id(base, "HEAD") != before
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "rest")
    assert changes.diff_id(base, "HEAD") == changes.diff_id(base) == before


@pytest.mark.parametrize("edit", ["content", "untracked", "deletion", "rename"])
def test_a_different_change_has_a_different_id(repo, edit):
    """One more edit of any kind is another change: the review did not read it."""
    base = _git(repo, "rev-parse", "main").strip()
    before = changes.diff_id(base)
    {"content": lambda: (repo / "edited.py").write_text("edited, again\n"),
     "untracked": lambda: (repo / "new.py").write_text("new\n"),
     "deletion": lambda: (repo / "run.sh").unlink(),
     "rename": lambda: (repo / "né w.py").rename(repo / "other.py")}[edit]()
    assert changes.diff_id(base) not in (before, None)


@pytest.mark.skipif(sys.platform == "win32", reason="git keeps neither on Windows by default")
def test_a_mode_and_a_link_are_part_of_the_change(repo):
    """A file made executable, and a link, which is its target's name and not what that file holds."""
    base = _git(repo, "rev-parse", "main").strip()
    before = changes.diff_id(base)
    (repo / "run.sh").chmod(0o755)
    executable = changes.diff_id(base)
    (repo / "link").symlink_to("edited.py")
    linked = changes.diff_id(base)
    assert len({before, executable, linked}) == 3
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "all")
    assert changes.diff_id(base, "HEAD") == linked


def test_what_git_ignores_and_okls_own_snapshot_are_not_the_change(repo):
    """`okl-drift.json` is rewritten by each `okl verify`, after the review and before the push: counted, it
    would give almost every push in a repo that keeps one another id than the review's."""
    base = _git(repo, "rev-parse", "main").strip()
    before = changes.diff_id(base)
    (repo / "more.log").write_text("ignored too\n")
    (repo / "okl-drift.json").write_text("{}\n")
    assert changes.diff_id(base) == before
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "all")
    assert changes.diff_id(base, "HEAD") == before
    assert changes.diff_id(_git(repo, "rev-parse", "HEAD").strip()) is None          # nothing but an ignored file
    (repo / "okl-drift.json").write_text('{"changed": 1}\n')
    assert changes.diff_id(_git(repo, "rev-parse", "HEAD").strip()) is None          # nor only the snapshot


def test_taking_the_id_leaves_the_repository_as_it_was(repo):
    """The agent's staged and unstaged work is what it was, no content is written to the repository, its
    hooks do not run, and a throwaway folder is not left behind."""
    temp = repo.parent / "temp"; temp.mkdir()
    hook = repo / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho ran >> '{repo.parent}/hook-ran'\n"); hook.chmod(0o755)

    def state():
        objects = sorted(str(p) for p in (repo / ".git" / "objects").rglob("*"))
        return (repo / ".git" / "index").read_bytes(), objects

    before = state()
    base = _git(repo, "rev-parse", "main").strip()
    took = subprocess.run([sys.executable, "-c", "import sys; from okl import changes; print(changes.diff_id(sys.argv[1]))",
                           base], capture_output=True, text=True, check=True, cwd=repo,
                          env={**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temp)),
                               "PYTHONPATH": str(Path(changes.__file__).parents[1])})     # this checkout's code
    assert took.stdout.strip() == changes.diff_id(base) is not None
    assert state() == before
    assert not (repo.parent / "hook-ran").exists() and not list(temp.iterdir())


def test_an_id_git_cannot_give_is_none_not_a_failure(repo, tmp_path, monkeypatch):
    """The commit is gone, git is too slow, or this is no repository: not known, and the review goes on."""
    base = _git(repo, "rev-parse", "main").strip()
    assert changes.diff_id("b" * 40) is None and changes.diff_id(base, "b" * 40) is None
    assert changes.diff_id("None", "None") is None                     # a run of the push log that names no commits
    assert changes.diff_id(base, repo_dir=str(tmp_path)) is None
    target = tmp_path / "written-by-git"
    for refs in ((f"--output={target}", "HEAD"), (base, f"--output={target}"), (f"--output={target}", None)):
        assert changes.diff_id(*refs) is None and not target.exists()  # git reads it as an option, and writes the file
    monkeypatch.setattr(changes, "DIFF_ID_TIMEOUT", 0)
    assert changes.diff_id(base) is None


def test_a_worktree_and_a_first_commit_not_yet_made_have_ids_too(repo, tmp_path):
    """A worktree keeps its index elsewhere and shares the objects: the same work there has the same id."""
    base = _git(repo, "rev-parse", "main").strip()
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "all")
    tree = tmp_path / "a tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (repo / "late.py").write_text("late\n"); (tree / "late.py").write_text("late\n")
    assert changes.diff_id(base, repo_dir=str(tree)) == changes.diff_id(base) is not None


# --- what the review asks for, and where -----------------------------------------------------------

def _result(n=2, **more):
    return {"repo": "r", "base": None, "merge_base": BASE, "files": ["a.py"], "governing": [],
            "lessons": [{"id": f"n_{i:04d}", "title": f"lesson {i}, with a title about as long as a real one is",
                         "fix": "the fix line, with enough words to look like a real one in a repository's store"}
                        for i in range(n)], **more}


def test_the_review_names_the_change_and_asks_for_the_verdicts_only_where_they_are_logged():
    """Where nothing is logged the review is, to the letter, what it was; where it is, the lines follow the
    steps. The steps are the words that were measured (§4ay, §4bl): none of them speaks of the line, and the
    line tells the agent not to hand it to a checker."""
    plain, logged = core.render_review(_result()), core.render_review(_result(logged=True, diff=DIFF))
    added = "\n".join(["", core.VERDICT_LINE, core._diff_line(DIFF, BASE)]) + "\n"
    assert logged.replace(added, "", 1) == plain and added in logged
    assert logged.index(core.REVIEW_STEPS[-1]) < logged.index(core.VERDICT_LINE) < logged.index("Changed: a.py")
    for pick in ("relevant", 10, "all"):
        for contract in ({}, {"contract": {"path": "p", "lessons": [], "dropped": []}}):
            assert not any(reviewlog.VERDICTS_MARK in s for s in core.review_steps({**_result(), "pick": pick, **contract}))
    assert "do not put it in what you ask a checker" in core.VERDICT_LINE
    # git could not say which change this is: the verdicts are asked for all the same
    unnamed = core.render_review(_result(logged=True, diff=None))
    assert core.VERDICT_LINE in unnamed and "Diff id" not in unnamed


def test_the_lines_the_review_prints_are_the_ones_the_log_reads():
    """Two modules hold one format: what core prints is what reviewlog matches, and the example in the
    request, with ids in it, reads back as it was meant."""
    found = reviewlog._DIFF.search(core.render_review(_result(logged=True, diff=DIFF)))
    assert found.groups() == (DIFF, BASE)
    example = re.search(rf"`({reviewlog.VERDICTS_MARK}: [^`]+)`", core.VERDICT_LINE).group(1)
    assert reviewlog.read_verdicts(example) == {}                      # the request itself is no verdict
    filled = iter(["l1, l2", "l3", "l4", "l5"])
    assert reviewlog.read_verdicts(re.sub("<ids>", lambda _: next(filled), example)) == {
        "l1": "broken", "l2": "broken", "l3": "held", "l4": "no bearing", "l5": "unknown"}


def test_pages_break_in_the_same_place_whether_or_not_git_named_the_change():
    """git can be too slow on one page and not on another: the breaks must not move, or a lesson could be on
    no page read. The fingerprint moves only with whether the lines are asked for, which is in page 1's size."""
    named, unnamed = (_result(400, logged=True, diff=d) for d in (DIFF, None))
    plain = _result(400)
    assert len(core.review_pages(named)) > 1
    assert core.review_pages(named)[1:] == core.review_pages(unnamed)[1:]
    assert core.review_fingerprint(named) == core.review_fingerprint(unnamed) != core.review_fingerprint(plain)
    first = core.review_pages(named)[0]
    assert core.VERDICT_LINE in first and core._diff_line(DIFF, BASE) in first
    assert not any(core.VERDICT_LINE in p for p in core.review_pages(named)[1:] + core.review_pages(plain))
    for data in (named, unnamed):
        assert all(len(p) <= core.REVIEW_PAGE_CHARS for p in core.review_pages(data))


def test_the_command_prints_the_id_of_the_work_it_lists(repo, capsys, monkeypatch):
    """`okl check --change` names the change it lists, and adds nothing where the log is off, in JSON, or
    where the log's setting cannot be read: the review runs either way."""
    base = _git(repo, "rev-parse", "main").strip()
    Client()._local_store().add_node(Node(id="les-a", type="Rule", title="a lesson", scope="org"))
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert core._diff_line(changes.diff_id(base), base) in out and core.VERDICT_LINE in out

    assert main(["check", "--change", "--format", "json"]) == 0
    assert not {"diff", "logged"} & set(json.loads(capsys.readouterr().out))
    for value in ("0", "garbled"):
        monkeypatch.setenv("OKL_REVIEW_LOG", value)
        assert main(["check", "--change"]) == 0
        out = capsys.readouterr().out
        assert "[les-a]" in out and "Diff id" not in out and core.VERDICT_LINE not in out


def test_a_shared_service_is_not_asked_for_verdicts_it_cannot_keep(repo, capsys, monkeypatch):
    """The review log writes to the local store only, so a review read from a service asks for no line nobody
    would keep (the sweep before 0.24.0)."""
    monkeypatch.setenv("OKL_SERVICE_URL", "http://okl.invalid")
    monkeypatch.setattr(Client, "_get", lambda *_a, **_k: {
        "nodes": [{"id": "les-a", "type": "Rule", "title": "a lesson", "scope": "org"}]})
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert "[les-a]" in out and "Diff id" not in out and core.VERDICT_LINE not in out


# --- reading the verdicts back ---------------------------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("All done.\n\nOKL VERDICTS: broken=l1, l2; held=l3; no bearing=; unknown=l4",
     {"l1": "broken", "l2": "broken", "l3": "held", "l4": "unknown"}),
    ("**OKL VERDICTS:** broken=`l1`; held=[l2], [l3].", {"l1": "broken", "l2": "held", "l3": "held"}),
    ("`OKL VERDICTS: held=l1; no-bearing=l2`", {"l1": "held", "l2": "no bearing"}),
    ("OKL VERDICTS:\n- broken = l1\n- held = l2, l3\n- no bearing = l4\n\nheld = l9",      # a blank line ends it
     {"l1": "broken", "l2": "held", "l3": "held", "l4": "no bearing"}),
    ("OKL VERDICTS: broken=none; held=None, l1; no bearing=<ids>", {"l1": "held"}),
    ("OKL VERDICTS: broken=l1; held=l1, l2", {"l1": "unknown", "l2": "held"}),          # two words for one lesson
    ("OKL VERDICTS: l1 was fine", {}),                                                   # no word for it
    ("OKL VERDICTS: held by everyone", {}),
    ("I will end with `OKL VERDICTS: held=l1`.", {}),                                    # not on a line of its own
    ("The change held=l1 and broken=l2", {}),
    ("", {}),
])
def test_the_verdict_line_is_read_as_agents_write_it(text, want):
    """Markdown around it, one word to a line, an empty or a `none` list: read. What cannot be told is
    unknown or left out, and left out is unknown too, never held."""
    assert reviewlog.read_verdicts(text) == want


def test_a_later_report_stands_but_what_was_found_broken_stays_so(tmp_path):
    """An agent that fixed what a check found may report again and call it held. The question is what the
    check found in the change as it was."""
    tail = [turn(300, "m4", say("OKL VERDICTS: broken=les-a; held=; unknown=les-b")),
            turn(320, "m5", say("OKL VERDICTS: held=les-a, les-b"))]
    r = _read(tmp_path, tail=tail)
    assert r.verdicts == {"les-a": "broken", "les-b": "held"}


def _read(tmp_path, **kw):
    root = repo_root(tmp_path)
    return reviewlog.read_review(two_agents(tmp_path, root, **kw), repo_dir=str(root), known_ids={"les-a", "les-b"})


def test_only_the_agents_own_words_and_this_stores_lessons_are_a_verdict(tmp_path):
    """The request is in the review's own output and a file can quote the line: a tool result is not the
    agent speaking, and neither is a person, nor a checker whose reply Claude Code hands back as a user
    line. An id that is no lesson here is left out, as elsewhere."""
    line = "OKL VERDICTS: held=les-a"
    quoted = [turn(300, "m4", call("c1", "Bash", command="cat notes.md")), result(301, "c1", line),
              turn(302, "m5", say("done"))]
    assert _read(tmp_path, tail=quoted).verdicts is None
    other = tmp_path / "other"; other.mkdir()
    assert _read(other, tail=[turn(300, "m4", say(f"{line}, sk-secret-value"))]).verdicts == {"les-a": "held"}
    checker = tmp_path / "checker"; checker.mkdir()
    reply = json.loads(handback(290, "bbb"))
    reply["message"]["content"] = [say(line)]
    assert _read(checker, tail=[json.dumps(reply), turn(300, "m4", say("done"))]).verdicts is None
    person = tmp_path / "person"; person.mkdir()
    assert _read(person, tail=[turn(300, "m4", say("done")), typed(400, line)]).verdicts is None


def test_an_id_the_agent_shortened_is_the_one_lesson_it_can_be(tmp_path):
    """Repeating `seed:pack:key` back, a model often drops the namespace (lesson model-echoed-ids-get-shortened).
    An id two lessons end in is neither, and one written both ways keeps what was found broken."""
    known = {"seed:a:one", "seed:a:two", "seed:b:two", "seed:b:three", "one-more"}
    t = write(tmp_path, [typed(0, "x"), turn(110, "m1", call("tu", "Bash", command="okl check --change")),
                         result(112, "tu", REVIEW_OUT),
                         turn(300, "m2", say("OKL VERDICTS: broken=a:one; held=two, b:two, more; unknown=three")),
                         turn(301, "m3", say("OKL VERDICTS: held=seed:a:one"))])
    (r,) = reviewlog.read_reviews(t, repo_dir=str(tmp_path), known_ids=known)
    assert r.verdicts == {"seed:a:one": "broken", "seed:b:two": "held", "seed:b:three": "unknown"}


def test_a_reading_names_the_change_its_own_output_named(tmp_path):
    """From the review's output, page 1 of it or the whole; a review from an okl that printed no id has none."""
    assert (_read(tmp_path).diff, _read_named(tmp_path / "x").diff, _read_named(tmp_path / "y").base) == (
        None, DIFF, BASE)


def _read_named(folder, verdicts="OKL VERDICTS: broken=les-a; held=les-b", said=None):
    """A review whose output names the change, and its agent's closing report."""
    folder.mkdir(exist_ok=True)
    out = (said or REVIEW_OUT) + core.VERDICT_LINE + "\n" + core._diff_line(DIFF, BASE) + "\n"
    rev = call("tu-rev", "Bash", command="okl check --change")
    t = write(folder, [typed(0, "fix it"), turn(110, "m1", rev), result(112, "tu-rev", out),
                       turn(300, "m2", say(verdicts))])
    return reviewlog.read_review(t, repo_dir=str(folder), known_ids={"les-a", "les-b"})


def test_two_reviews_in_a_session_each_keep_their_own(tmp_path):
    """Each review's change and verdicts are its own: the second is after a fix, and reads another change."""
    rev = [call(f"tu-{n}", "Bash", command="okl check --change") for n in (1, 2)]
    ids = [DIFF, DIFF[::-1]]
    lines = []
    for n, (c, diff, said) in enumerate(zip(rev, ids, ("broken=les-a", "held=les-a"), strict=True)):
        t = 100 + 1000 * n
        lines += [typed(t, f"task {n}"), feedback(t + 5), turn(t + 10, f"r{n}", c),
                  result(t + 12, f"tu-{n + 1}", REVIEW_OUT + core._diff_line(diff, BASE) + "\n"),
                  turn(t + 20, f"d{n}", say(f"OKL VERDICTS: {said}"))]
    t = write(tmp_path, lines)
    got = [(r.diff, r.verdicts) for r in reviewlog.read_reviews(t, repo_dir=str(tmp_path), known_ids={"les-a"})]
    assert got == [(ids[0], {"les-a": "broken"}), (ids[1], {"les-a": "held"})]


# --- the store and the report ----------------------------------------------------------------------

def test_the_row_keeps_the_change_and_the_verdicts_and_nothing_the_session_said(repo, tmp_path, monkeypatch):
    """Through the command, from the transcript to the row: ids, hashes and the four words."""
    for i in ("les-a", "les-b"):
        Client()._local_store().add_node(Node(id=i, type="Rule", title=i, scope="org"))
    out = REVIEW_OUT + core._diff_line(DIFF, BASE) + "\n"
    t = write(tmp_path, [typed(0, "fix it"), turn(110, "m1", call("tu", "Bash", command="okl check --change")),
                         result(112, "tu", out),
                         turn(300, "m2", say("SECRET WORDS\n\nOKL VERDICTS: broken=les-a; held=les-b, SECRET"))])
    assert main(["recap", "--transcript", str(t), "--log-review"]) == 0
    (row,) = Client()._local_store().reviews("r")
    assert (row.base, row.diff, row.verdicts) == (BASE, DIFF, {"les-a": "broken", "les-b": "held"})
    assert (recap.verdict_of(row, "les-b"), recap.verdict_of(row, "les-z")) == ("held", "unknown")
    db = next((repo / ".okl").glob("*.db"))
    with contextlib.closing(sqlite3.connect(db)) as c:
        assert "SECRET" not in repr(c.execute("SELECT * FROM review_log").fetchall())


def test_every_place_that_says_what_the_log_keeps_names_all_of_it():
    """What the log keeps is a privacy statement, written out in SECURITY.md, the docs, the hook and the help.
    This change widened it, and the sweep for the old wording missed SECURITY.md (CI's lesson review on #611):
    each committed passage that says it keeps model names and no code also names the hashes and the verdicts."""
    root = Path(__file__).resolve().parent.parent
    files = _git(root, "ls-files", "--", "*.md", "*.sh", "src/*.py", ":!CHANGELOG.md", ":!evals", ":!tests").split("\n")
    said, short = 0, []
    for name in filter(None, files):
        text = re.sub(r'[\s#"]+', " ", (root / name).read_text(encoding="utf-8"))
        for m in re.finditer(r"model names", text):
            near = text[max(0, m.start() - 200):m.end() + 200]
            if not re.search(r"no (code|text)|nothing the session said|verdict words only", near, re.I):
                continue             # some other sentence about models
            said += 1
            if not ("hash" in near and re.search("verdict|four words", near, re.I)):
                short.append(name)
    assert said >= 10 and not short, f"{said} passages; these leave out the hashes or the verdicts: {short}"


def _older_table(path):
    """A store whose review log is as okl wrote it before #605, with one row in it."""
    s = Store(f"sqlite:///{path}")
    s.log_review("old", "r", asked=True, ran=True, files_changed=1, at=1, checks=[
        {"agent": "a", "lessons": ["les-a"], "read": True, "edited": False}])
    s.close()
    with contextlib.closing(sqlite3.connect(path)) as db:
        for column in store_mod._REVIEW_ADDED:
            db.execute(f"ALTER TABLE review_log DROP COLUMN {column}")
        db.commit()


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="SQLite before 3.35 cannot drop a column")
def test_a_row_from_before_is_not_known_never_held_and_never_no_overlap(tmp_path):
    """An older store gains the columns, its rows read None, and the report says what they cannot show: the
    lesson that row checked is in no count, and there is nothing to set beside the review at a push."""
    path = tmp_path / "okl.db"
    _older_table(path)
    s = Store(f"sqlite:///{path}")
    (old,) = s.reviews("r")
    assert (old.base, old.diff, old.verdicts, recap.verdict_of(old, "les-a")) == (None, None, None, "unknown")

    data = recap.reviews_report(s, "r")
    assert data["recorded"] == {"with_diff": 0, "with_verdicts": 0, "with_both": 0,
                                "verdicts": {"broken": 0, "held": 0, "no bearing": 0, "unknown": 0}}
    assert recap.same_diff_report(s, "r", str(tmp_path), lambda b, h: DIFF) is None
    text = recap.render_reviews(data)
    assert ("**Change and verdicts:** 0 of the 1 review run kept which change was read, and none what its checks "
            "found. The 1 review without both (every row from before okl kept them) cannot be compared with the "
            "review at a push, and say") in text
    assert "held" not in text and " 0 read a change" not in text


def test_a_checked_lesson_with_no_verdict_is_counted_unknown(tmp_path):
    """Over the reviews that reported: a lesson a sub-agent was given and the line does not name."""
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    check = {"agent": "a", "lessons": ["l1", "l2"], "read": True, "edited": False}
    s.log_review("told", "r", asked=True, ran=True, files_changed=1, checks=[check], base=BASE, diff=DIFF,
                 verdicts={"l1": "held", "l3": "broken"})
    s.log_review("silent", "r", asked=True, ran=True, files_changed=1, checks=[check], base=BASE, diff=DIFF)
    s.log_review("skipped", "r", asked=True, ran=False)
    got = recap.reviews_report(s, "r")["recorded"]
    assert got == {"with_diff": 2, "with_verdicts": 1, "with_both": 1,
                   "verdicts": {"broken": 1, "held": 1, "no bearing": 0, "unknown": 1}}


def test_the_report_counts_the_pushes_that_read_a_change_a_review_had_read(repo, capsys):
    """By id, from git, over the runs the review at a push logged. A run whose commits are gone is not known
    to match and is said apart. What the matching reviews found is not printed: the threshold that decides
    #605 is to be set before those counts are read."""
    base = _git(repo, "rev-parse", "main").strip()
    read = changes.diff_id(base)
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "all")
    pushed = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "later.py").write_text("later\n"); _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "more")
    state = repo / ".git" / recap.PUSH_STATE; state.mkdir()
    runs = [(pushed, "2026-12-16T10:00:00Z"), (_git(repo, "rev-parse", "HEAD").strip(), "2026-12-16T11:00:00Z"),
            ("c" * 40, "2026-12-16T12:00:00Z")]
    (state / recap.RUNS_LOG).write_text("".join(json.dumps({"at": at, "base": base, "head": h, "findings": []}) + "\n"
                                                for h, at in runs))
    store = Client()._local_store()
    store.log_review("s", "r", asked=True, ran=True, files_changed=1, base=base, diff=read, verdicts={"l1": "held"},
                     at=recap._iso_ms("2026-12-16T09:00:00Z"))

    assert main(["recap", "--reviews", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["same_diff"] == {"push_runs": 3, "matched": 1, "unidentified": 1}
    assert main(["recap", "--reviews"]) == 0
    out = capsys.readouterr().out
    assert ("Of the 3 runs of the review at a push, 1 read a change one of these had read, and 1 could not be "
            "identified.") in out
    late = recap._iso_ms("2026-12-16T10:30:00Z")
    identify = lambda b, h: changes.diff_id(b, h, str(repo))  # noqa: E731
    assert recap.same_diff_report(store, "r", str(repo), identify, since_ms=late) is None     # the review is out


def test_git_is_not_handed_the_users_index_by_the_environment(repo, monkeypatch):
    """A git hook runs with GIT_INDEX_FILE set (a pre-commit hook that calls okl): the copy is still the
    one written, and the id is the work's."""
    base = _git(repo, "rev-parse", "main").strip()
    want, index = changes.diff_id(base), repo / ".git" / "index"
    before = index.read_bytes()
    monkeypatch.setenv("GIT_INDEX_FILE", os.fspath(index))
    assert changes.diff_id(base) == want and index.read_bytes() == before
