"""Which `.okl/config.json` okl uses, in the cases where the nearest one is the wrong answer.

A git worktree of a repo that commits its config holds a copy of that config, and okl opened a new,
empty store beside the copy: no lessons reached the agent there, and what it recorded was lost with
the worktree (#649). A `.okl` folder okl cannot open ended every command in a traceback on Python 3.11
to 3.13, and on 3.14 was passed over for an outer repo's (#645). The hooks look for the same file in
shell, so each case is asked of them too: the two must give one answer.
"""
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from okl import client
from okl.cli import main

pytestmark = [pytest.mark.skipif(shutil.which("git") is None, reason="git not available"),
              pytest.mark.skipif(shutil.which("bash") is None, reason="the hooks are bash scripts")]
needs_a_closed_folder = pytest.mark.skipif(os.geteuid() == 0, reason="root opens any folder")
HOOKS = Path(client.__file__).parent / "scaffold" / "hooks"
GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false"]


@pytest.fixture(autouse=True)
def _no_store_named(monkeypatch, tmp_path):
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_BIN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def close() -> Iterator:
    """Close a folder for the test, and open it again after, so pytest can clear its own files."""
    closed: list[Path] = []

    def _close(folder: Path) -> Path:
        folder.chmod(0)
        closed.append(folder)
        return folder
    yield _close
    for folder in closed:
        folder.chmod(0o755)


def git(where: Path, *args: str) -> str:
    """What git prints, run in `where`; a failure raises."""
    return subprocess.run([*GIT, "-C", str(where), *args], check=True, capture_output=True, text=True).stdout


def set_up(folder: Path, name: str, **more: object) -> Path:
    """A config, as `okl init` leaves it, for `folder`."""
    (folder / ".okl").mkdir(parents=True)
    path = folder / ".okl" / "config.json"
    path.write_text(json.dumps({"repo": name, **more}))
    return path.resolve()


def repo(folder: Path, *, commit: tuple[str, ...] = (), ignore: str = "") -> Path:
    """A git repo with one commit, holding the files named in `commit`."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    (folder / "a.py").write_text("a = 1\n")
    (folder / ".gitignore").write_text(ignore)
    git(folder, "add", "a.py", ".gitignore")
    if commit:
        git(folder, "add", "-f", *commit)
    git(folder, "commit", "-qm", "a")
    return folder


def worktree(checkout: Path, at: Path) -> Path:
    """A linked worktree of `checkout` at `at`, on a branch of its own."""
    git(checkout, "worktree", "add", "-q", "-b", f"w-{at.name}", str(at))
    return at


def hook_says(where: Path, hook: str = "userpromptsubmit-okl-check.sh") -> Path | None:
    """The config the shipped hook's own `okl_config` finds from `where`, or None."""
    text = (HOOKS / hook).read_text()
    cut = re.search(r"^okl_config\(\) \{.*?^\}\n", text, re.S | re.M)
    assert cut, hook
    done = subprocess.run(["bash", "-c", f"set -uo pipefail\n{cut.group()}\nokl_config"], cwd=where.resolve(),
                          capture_output=True, text=True)
    return Path(done.stdout.strip()) if done.returncode == 0 else None


def both_say(where: Path) -> Path | None:
    """The config okl and the hooks find from `where`, once they are seen to agree."""
    found = client._find_config(where)
    assert hook_says(where) == found, (where, hook_says(where), found)
    return found


def test_every_hook_looks_for_the_config_the_same_way():
    """The cases below run one hook's copy of the search. This is what lets them speak for the rest."""
    copies = {re.search(r"^okl_config\(\) \{.*?^\}\n", h.read_text(), re.S | re.M).group()   # type: ignore[union-attr]
              for h in HOOKS.glob("*.sh")}
    assert len(list(HOOKS.glob("*.sh"))) >= 6 and len(copies) == 1


# -- a worktree of a repo that commits its config (#649) ------------------------------------------

@pytest.mark.parametrize("nested", [False, True], ids=["beside-the-checkout", "inside-it"])
def test_a_config_git_tracks_is_the_main_checkouts_in_a_worktree(tmp_path, nested):
    """The worktree's copy is git's, not a choice someone made there."""
    checkout = tmp_path / "with space"
    cfg = set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",), ignore=".claude/worktrees/\n")
    wt = worktree(checkout, checkout / ".claude" / "worktrees" / "w" if nested else tmp_path / "wt")
    (wt / "sub").mkdir()
    assert (wt / ".okl" / "config.json").is_file(), "the control: git wrote the worktree a copy"
    assert both_say(wt) == both_say(wt / "sub") == cfg
    assert client.store_url(wt) == f"sqlite:///{cfg.parent / 'okl.db'}"
    assert client.project_root(wt / "sub") == wt.resolve(), "the store is the checkout's, the code the worktree's"
    assert both_say(checkout) == cfg


def test_a_worktrees_own_config_stays_its_own_when_git_does_not_track_it(tmp_path):
    """Someone set that worktree up as a place of its own, which git's copy never says."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "wt")
    own = set_up(wt, "own")
    assert both_say(wt) == own
    assert client.project_root(wt) == wt.resolve()


def test_a_tracked_config_the_main_checkout_does_not_have_is_used_where_it_is(tmp_path):
    """The branch that sets okl up, before it is merged: the main checkout has no config to use."""
    checkout = repo(tmp_path / "main")
    wt = worktree(checkout, tmp_path / "wt")
    own = set_up(wt, "r")
    git(wt, "add", "-f", ".okl/config.json")
    assert both_say(wt) == own


def test_a_tracked_config_in_a_part_of_the_repo_is_the_main_checkouts_for_that_part(tmp_path):
    """A repo with one okl for each package: the config used is the same package's, and so is the root.
    A folder named as a git pattern is still looked up by its name."""
    checkout = tmp_path / "main"
    set_up(checkout, "whole")
    cfg = set_up(checkout / "pkg[1]", "part")
    repo(checkout, commit=(".okl/config.json", ":(literal)pkg[1]/.okl/config.json"))
    wt = worktree(checkout, tmp_path / "wt")
    (wt / "pkg[1]" / "src").mkdir()
    assert both_say(wt / "pkg[1]" / "src") == cfg
    assert client.project_root(wt / "pkg[1]" / "src") == (wt / "pkg[1]").resolve()


def test_check_and_record_in_such_a_worktree_use_the_checkouts_store(tmp_path, monkeypatch, capsys):
    """The two halves of the bug, through the commands: a lesson of the checkout is briefed in the
    worktree, and one recorded in the worktree is there in the checkout. `okl init` refuses, as it does
    in a worktree with no config."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    record = ["record", "--type", "Rule", "--scope", "repo", "--fix", "key the cache by tenant"]
    monkeypatch.chdir(checkout)
    assert main([*record, "--title", "Never cache invoice totals across tenants"]) == 0
    monkeypatch.chdir(wt)
    capsys.readouterr()
    assert main(["check", "--task", "cache invoice totals across tenants"]) == 0
    assert "Never cache invoice totals across tenants" in capsys.readouterr().out
    assert main([*record, "--title", "Session tokens expire within the hour"]) == 0
    assert not (wt / ".okl" / "okl.db").exists(), "a store was started in the worktree"
    monkeypatch.chdir(checkout)
    capsys.readouterr()
    assert main(["search", "session tokens expire"]) == 0
    assert "Session tokens expire within the hour" in capsys.readouterr().out
    monkeypatch.chdir(wt)
    assert main(["init", "--dry-run"]) == 2
    assert f"okl init: this is a git worktree of {checkout.resolve()}" in capsys.readouterr().err


def test_reverify_in_such_a_worktree_runs_there_and_writes_its_snapshot(tmp_path, monkeypatch):
    """A lesson's check runs on the worktree's code and the branch's own okl-drift.json is refreshed. In
    the worktree's empty store there was no lesson to check, so CI's drift gate failed on the branch."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    monkeypatch.chdir(checkout)
    assert main(["record", "--type", "Rule", "--scope", "repo", "--title", "a.py sets a", "--id", "sets-a",
                 "--files", "a.py"]) == 0
    assert main(["verify", "sets-a", "--run", "grep -c a a.py", "--expect", "1"]) == 0
    (checkout / "okl-drift.json").unlink(missing_ok=True)
    wt = worktree(checkout, tmp_path / "wt")
    (wt / "a.py").write_text("a = 2\n")
    git(wt, "commit", "-qam", "b")
    monkeypatch.chdir(wt)
    assert main(["export", "--drift"]) == 0
    assert main(["drift", "--gate"]) == 1, "the control: the worktree's change is what the lesson governs"
    assert main(["reverify", "--yes"]) == 0
    assert main(["drift", "--gate"]) == 0
    assert git(wt, "rev-parse", "HEAD").strip() in (wt / "okl-drift.json").read_text()
    assert not (checkout / "okl-drift.json").exists()


def test_lessons_left_in_a_worktrees_own_store_are_named(tmp_path, monkeypatch, capsys):
    """Up to 0.25.0 a lesson recorded in such a worktree went to a store of its own, which okl no longer
    reads. okl says the lessons are there, how to read them, and leaves the store as it is. An empty
    one, which every check there made, is nothing to say."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    left = wt / ".okl" / "okl.db"
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{left}")
    monkeypatch.chdir(wt)
    assert main(["check", "--task", "anything at all"]) == 0
    monkeypatch.delenv("OKL_DATABASE_URL")
    capsys.readouterr()
    assert main(["check", "--task", "anything at all"]) == 0
    assert "store of its own" not in capsys.readouterr().err
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{left}")
    assert main(["record", "--type", "Rule", "--scope", "repo", "--title", "Left behind", "--id", "left-one"]) == 0
    monkeypatch.delenv("OKL_DATABASE_URL")
    before = left.read_bytes()
    capsys.readouterr()
    assert main(["check", "--task", "anything at all"]) == 0
    out, err = capsys.readouterr()
    assert "1 lesson(s) in a store of its own" in err and "okl doctor" in err
    assert "store of its own" not in out, "the agent's briefing is not the place"
    main(["doctor"])
    said = capsys.readouterr().out
    assert "[left-one] Left behind" in said and f"OKL_DATABASE_URL={shlex.quote(f'sqlite:///{left.resolve()}')} okl show" in said
    assert left.read_bytes() == before
    left.write_bytes(b"not a database")          # a damaged one is not a reason to fail
    assert main(["check", "--task", "anything at all"]) == 0


def test_the_prompt_hook_briefs_a_worktree_from_the_checkouts_store(tmp_path, monkeypatch):
    """The way it was met: a session started in such a worktree. The hook runs the shipped script and
    the real okl, and the lesson is in what the agent is given."""
    import sys
    checkout = tmp_path / "main"
    set_up(checkout, "r", okl_bin=f"{sys.executable} -m okl")
    repo(checkout, commit=(".okl/config.json",))
    monkeypatch.chdir(checkout)
    assert main(["record", "--type", "Rule", "--scope", "repo", "--title", "Never cache invoice totals across tenants"]) == 0
    wt = worktree(checkout, tmp_path / "wt")
    assert "Never cache invoice totals" in _prompt(wt, tmp_path, "cache invoice totals across tenants")


# -- a .okl folder okl cannot open (#645) ----------------------------------------------------------

@needs_a_closed_folder
@pytest.mark.parametrize("argv", [["check", "--task", "x"], ["check", "--path", "a.py"], ["check", "--change"],
                                  ["drift"], ["doctor"], ["init", "--dry-run"], ["search", "x"],
                                  ["record", "--type", "Rule", "--scope", "repo", "--title", "t"]],
                         ids=lambda a: " ".join(a[:2]))
def test_a_closed_folder_in_the_repo_is_named_and_refused(tmp_path, monkeypatch, capsys, close, argv):
    """okl cannot tell which store is meant, and never answers from the outer repo's: exit 2, the folder
    named, nothing on stdout, and nothing written to the outer store."""
    outer = repo(tmp_path / "outer", ignore="inner/\n")
    set_up(outer, "outer")
    inner = repo(outer / "inner")
    set_up(inner, "inner")
    folder = close(inner / ".okl")
    monkeypatch.chdir(inner)
    assert main(argv) == 2
    out, err = capsys.readouterr()
    assert out == "" and f"okl cannot open {folder.resolve()}" in err and "Traceback" not in err
    assert not (outer / ".okl" / "okl.db").exists()


@needs_a_closed_folder
def test_a_closed_folder_between_here_and_the_repos_root_is_refused_too(tmp_path, close):
    """It may be the config this folder was set up with, so the root's is not used in its place."""
    top = repo(tmp_path / "r")
    set_up(top, "r")
    set_up(top / "pkg", "pkg")
    (top / "pkg" / "src").mkdir()
    folder = close(top / "pkg" / ".okl")
    with pytest.raises(client.OKLConfigClosedError, match=re.escape(str(folder.resolve()))):
        client._find_config(top / "pkg" / "src")
    assert hook_says(top / "pkg" / "src") == folder.resolve() / "config.json", "the hook goes on, and okl refuses"
    assert both_say(top) == (top / ".okl" / "config.json").resolve()


@needs_a_closed_folder
def test_a_closed_folder_above_the_repo_is_not_this_repos(tmp_path, close):
    """A folder above the repo's root is another project's: closed, it is passed over, and what is
    above it still counts, as an open one there does."""
    outermost = set_up(tmp_path / "x", "x")
    set_up(tmp_path / "x" / "y", "y")
    inner = repo(tmp_path / "x" / "y" / "inner")
    close(tmp_path / "x" / "y" / ".okl")
    assert both_say(inner) == outermost


@needs_a_closed_folder
@pytest.mark.parametrize("committed", [False, True], ids=["config-ignored", "config-committed"])
def test_a_worktree_of_a_checkout_whose_folder_is_closed_is_refused(tmp_path, close, committed):
    """The checkout's store is the one meant. Said as "not configured", the advice was to run `okl
    init`; with the config committed, the worktree's copy would have opened an empty store again."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",) if committed else (), ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "wt")
    folder = close(checkout / ".okl")
    with pytest.raises(client.OKLConfigClosedError, match=re.escape(str(folder.resolve()))):
        client._find_config(wt)
    assert hook_says(wt) == folder.resolve() / "config.json"


@needs_a_closed_folder
def test_a_worktrees_own_config_is_used_when_the_checkouts_folder_is_closed(tmp_path, close):
    """The worktree was set up as a place of its own, so the checkout's folder is not needed."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "wt")
    own = set_up(wt, "own")
    close(checkout / ".okl")
    assert both_say(wt) == own


@needs_a_closed_folder
def test_the_prompt_hook_blocks_on_a_closed_folder(tmp_path, monkeypatch, close):
    """With no other config above, the hook took the repo for one never set up and stepped aside: the
    prompt went through with no briefing and nothing said."""
    import sys
    top = repo(tmp_path / "r")
    set_up(top, "r")
    folder = close(top / ".okl")
    monkeypatch.setenv("OKL_BIN", f"{sys.executable} -m okl")
    said = _prompt(top, tmp_path, "fix the login page")
    assert '"block"' in said and f"okl cannot open {folder.resolve()}" in said


def _prompt(where: Path, tmp_path: Path, text: str) -> str:
    """What the shipped prompt hook prints for a prompt typed in `where`."""
    src = str(Path(client.__file__).parents[1])
    done = subprocess.run(["bash", str(HOOKS / "userpromptsubmit-okl-check.sh")], cwd=where, capture_output=True,
                          text=True, timeout=90, input=json.dumps({"prompt": text, "session_id": "s"}),
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(where), "PYTHONPATH": src, "TMPDIR": str(tmp_path)})
    assert done.returncode == 0, done.stderr
    return done.stdout


# -- the push's two readers of the same file ------------------------------------------------------

def test_the_push_review_leaves_its_report_where_okl_reads_it(tmp_path):
    """The review at a push leaves an unread report beside the config, and the next briefing reads it
    there. In a worktree with a committed config the two were different folders."""
    checkout = tmp_path / "main"
    cfg = set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    text = (Path(client.__file__).parent / "scaffold" / "ci" / "lesson-review.sh").read_text()
    cut = text[text.index("def git_common_dir():"):text.index("def keep_branch(")]
    script = ("import os, subprocess, sys\nSTATE = None\nwarn = print\n"
              "def run(a): return subprocess.run(a, capture_output=True, text=True)\n" + cut + "\nprint(inbox())")
    for where in (wt, checkout):
        said = subprocess.run([shutil.which("python3") or "python3", "-c", script], cwd=where, capture_output=True,
                              text=True, check=True).stdout.strip()
        assert said == str(cfg.parent / client.REVIEW_UNREAD), where


def test_the_pre_push_hook_reads_the_checkouts_config_in_such_a_worktree(tmp_path):
    """It pins the okl to run and says whether the push is reviewed: the copy lacks what was set since."""
    checkout = tmp_path / "main"
    cfg = set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    text = (HOOKS.parent / "git-hooks" / "pre-push").read_text()
    cut = re.search(r"^config_path\(\) \{.*?^\}\n", text, re.S | re.M)
    assert cut

    def says(where: Path) -> str:
        done = subprocess.run(["bash", "-c", f"set -euo pipefail\n{cut.group()}\nconfig_path"], cwd=where,
                              capture_output=True, text=True)
        return done.stdout.strip()
    assert Path(says(wt)) == cfg and says(checkout) == ".okl/config.json"


def test_the_left_store_is_read_without_writing_to_it(tmp_path):
    """Read through SQLite's read-only mode: opening it as a store would migrate it."""
    path = tmp_path / "okl.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE node (id TEXT, title TEXT, status TEXT)")
        db.executemany("INSERT INTO node VALUES (?, ?, ?)", [("a", "A", None), ("seed:x:b", "B", None), ("c", "C", "retired")])
    db.close()
    before = path.read_bytes()
    assert client._own_lessons(path) == [("a", "A")]
    assert path.read_bytes() == before and sorted(p.name for p in tmp_path.iterdir()) == ["okl.db"]


def test_with_no_answer_from_git_okl_refuses_rather_than_guess(tmp_path, monkeypatch, capsys):
    """Whether the worktree's config is git's copy decides the store. A guess is an empty store, or
    another's, so okl says it cannot tell. Where only one of the two has a config, git is not asked."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\necho 'fatal: detected dubious ownership' >&2\nexit 128\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    monkeypatch.chdir(wt)
    assert main(["check", "--task", "x"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "dubious ownership" in err and "main checkout's" in err
    (checkout / ".okl" / "config.json").unlink()
    assert client._find_config(wt) == (wt / ".okl" / "config.json").resolve()


@pytest.mark.parametrize("committed", [False, True], ids=["config-ignored", "config-committed"])
def test_a_git_hooks_own_variables_do_not_change_the_answer(tmp_path, monkeypatch, committed):
    """okl, or an agent whose hooks call it, started from another repository's git hook inherits that
    repository's GIT_DIR and index. That repository has a config here, so taking its answer shows."""
    checkout, elsewhere = tmp_path / "main", tmp_path / "other"
    cfg = set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",) if committed else (), ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "wt")
    set_up(elsewhere, "other")
    other = repo(elsewhere, ignore=".okl/\n")
    never = repo(tmp_path / "never-set-up")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    assert both_say(wt) == cfg
    assert both_say(never) is None
