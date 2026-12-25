"""Which `.okl/config.json` okl uses, in the cases where the nearest one is the wrong answer.

A git worktree of a repo that commits its config holds a copy of that config, and okl opened a new,
empty store beside the copy: no lessons reached the agent there, and what it recorded was lost with
the worktree (#649). A `.okl` folder okl cannot open ended every command in a traceback on Python 3.11
to 3.13, and on 3.14 was passed over for an outer repo's (#645). The hooks look for the same file in
shell, so each case is asked of them too: the two must give one answer.
"""
import ast
import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from okl import client, core
from okl.cli import main
from okl.gitenv import REPOSITORY_VARS

pytestmark = [pytest.mark.skipif(shutil.which("git") is None, reason="git not available"),
              pytest.mark.skipif(shutil.which("bash") is None, reason="the hooks are bash scripts")]
needs_a_closed_folder = pytest.mark.skipif(os.geteuid() == 0, reason="root opens any folder")
HOOKS = Path(client.__file__).parent / "scaffold" / "hooks"
GUIDE = (Path(__file__).resolve().parents[1] / "docs" / "GETTING-STARTED.md").read_text()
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

@pytest.mark.parametrize("name", ["with space", "a line\nbreak"], ids=["space", "line-break"])
@pytest.mark.parametrize("nested", [False, True], ids=["beside-the-checkout", "inside-it"])
def test_a_config_git_tracks_is_the_main_checkouts_in_a_worktree(tmp_path, nested, name):
    """The worktree's copy is git's, not a choice someone made there."""
    checkout = tmp_path / name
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
    set_up(checkout / "pkg1", "the one the pattern matches")
    cfg = set_up(checkout / "pkg[1]", "part")
    repo(checkout, commit=(".okl/config.json", ":(literal)pkg[1]/.okl/config.json"))
    wt = worktree(checkout, tmp_path / "wt")
    (wt / "pkg[1]" / "src").mkdir()
    assert both_say(wt / "pkg[1]" / "src") == cfg
    assert client.project_root(wt / "pkg[1]" / "src") == (wt / "pkg[1]").resolve()
    # Read as a pattern, pkg[1] also names pkg1, whose config git does track: this one's was taken for tracked.
    git(checkout, "add", "-f", "pkg1/.okl/config.json")
    git(checkout, "rm", "-q", "--cached", ":(literal)pkg[1]/.okl/config.json")
    git(checkout, "commit", "-qm", "b")
    other = worktree(checkout, tmp_path / "wt2")
    own = set_up(other / "pkg[1]", "its own")
    assert both_say(other / "pkg[1]") == own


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
    wt = worktree(checkout, tmp_path / "it's here" / "wt")      # a quote and a space: the command must survive both
    left = wt / ".okl" / "okl.db"
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{left}")
    monkeypatch.chdir(wt)
    assert main(["check", "--task", "anything at all"]) == 0
    monkeypatch.delenv("OKL_DATABASE_URL")
    capsys.readouterr()
    assert main(["check", "--task", "anything at all"]) == 0
    assert "store of its own" not in capsys.readouterr().err
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{left}")
    for name, title in (("left-one", "Left behind"), ("left-two", "Tried and wrong"), ("left-three", "Hides\x1b[1A\x1b[2K this")):
        assert main(["record", "--type", "Rule", "--scope", "repo", "--title", title, "--id", name]) == 0
    assert main(["retire", "left-two", "--reason", "it was wrong"]) == 0
    monkeypatch.delenv("OKL_DATABASE_URL")
    before = left.read_bytes()
    capsys.readouterr()
    assert main(["check", "--task", "anything at all"]) == 0
    out, err = capsys.readouterr()
    assert "okl · this worktree holds 3 lesson(s) in a store of its own" in err and "okl doctor" in err
    assert "| `okl · this worktree holds N lesson(s) in a store of its own…` |" in GUIDE
    assert "store of its own" not in out, "the agent's briefing is not the place"
    main(["doctor"])
    said = capsys.readouterr().out
    assert "[left-one] Left behind\n" in said
    assert "[left-two] Tried and wrong (retracted)\n" in said, "a briefing shows one too, as a lesson to avoid"
    assert "\x1b" not in said and r"[left-three] 'Hides\x1b[1A\x1b[2K this'" in said
    command = next(x for x in said.splitlines() if "okl show <id>" in x).strip()
    where = str(left.resolve()).replace("'", "'\"'\"'")
    assert command == f"OKL_DATABASE_URL='sqlite:///{where}' okl show <id>"
    shows = subprocess.run(["bash", "-c", f'okl() {{ printf "%s" "$OKL_DATABASE_URL"; }}; {command.replace("<id>", "left-one")}'],
                           capture_output=True, text=True, check=True).stdout
    monkeypatch.setenv("OKL_DATABASE_URL", shows)
    assert main(["show", "left-one"]) == 0 and "Left behind" in capsys.readouterr().out
    monkeypatch.delenv("OKL_DATABASE_URL")
    monkeypatch.setenv("OKL_SERVICE_URL", "http://127.0.0.1:9")        # asked first, whatever the variable says
    main(["doctor"])
    assert f"(cd / && env -u OKL_SERVICE_URL {command})" in capsys.readouterr().out
    monkeypatch.delenv("OKL_SERVICE_URL")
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
    assert out == "" and err.startswith(f"OKL: okl cannot open {folder.resolve()}") and "Traceback" not in err
    assert "| `OKL: okl cannot open <folder>…` (exit 2)" in GUIDE
    assert not (outer / ".okl" / "okl.db").exists()


@needs_a_closed_folder
@pytest.mark.parametrize("argv", [["check", "--task", "x"], ["check", "--change"], ["record", "--type", "Rule", "--scope",
                                  "repo", "--title", "t"], ["drift", "--gate"], ["show", "x"], ["doctor"], ["standing"],
                                  ["on-edit"], ["connect", "https://example.invalid"], ["init", "--no-seed"],
                                  ["init", "--dry-run"]], ids=lambda a: " ".join(a[:2]))
def test_a_config_that_cannot_be_read_is_named_and_refused(tmp_path, monkeypatch, capsys, close, argv):
    """The folder opens and the file in it does not (written by root, say): every command that reads the
    settings ended in a traceback, exit 1, which this CLI keeps for findings."""
    where = repo(tmp_path / "r")
    cfg = close(set_up(where, "r"))
    monkeypatch.chdir(where)
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert f"okl cannot read {cfg} (Permission denied)" in err and "Traceback" not in err
    assert "`OKL: okl cannot read <file>…`" in GUIDE
    assert sorted(p.name for p in where.iterdir()) == [".git", ".gitignore", ".okl", "a.py"]
    assert not (where / ".okl" / "okl.db").exists()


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


@pytest.mark.parametrize("hook", sorted(h.name for h in HOOKS.glob("*.sh")))
@pytest.mark.parametrize("linked", [False, True], ids=["checkout", "worktree"])
def test_a_project_opened_through_a_link_into_the_repo_finds_its_config(tmp_path, linked, hook):
    """Claude Code names the project by the path it was opened at, and the hook goes there: nothing is above
    the link, so the prompt went by unbriefed with nothing said, where okl finds the config."""
    checkout = tmp_path / "main"
    cfg = set_up(checkout, "r")
    repo(checkout, ignore=".okl/\n")
    where = worktree(checkout, tmp_path / "wt") if linked else checkout
    (where / "sub").mkdir()
    link = tmp_path / "elsewhere" / "project"
    link.parent.mkdir()
    link.symlink_to(where / "sub")
    cut = re.search(r"^okl_config\(\) \{.*?^\}\n", (HOOKS / hook).read_text(), re.S | re.M)
    assert cut
    done = subprocess.run(["bash", "-c", f'set -uo pipefail\n{cut.group()}\ncd "$1" && okl_config', "_", str(link)],
                          capture_output=True, text=True)
    assert done.stdout.strip() == str(cfg) == str(client._find_config(link))


@pytest.mark.parametrize("committed", [False, True], ids=["no-config-here", "config-committed"])
def test_a_repo_whose_git_directory_is_kept_apart_is_no_worktree(tmp_path, committed):
    """`git init --separate-git-dir` leaves a .git file too. The hooks took the repo for a worktree and read
    the config of the folder its git directory is kept in; okl never did. A worktree is the control."""
    kept = tmp_path / "kept"
    set_up(kept, "another")
    here = tmp_path / "here"
    here.mkdir()
    git(here, "init", "-q", "-b", "main", f"--separate-git-dir={kept / '.git'}")
    own = set_up(here, "r") if committed else None
    repo(here, commit=(".okl/config.json",) if committed else ())
    assert (here / ".git").is_file()
    (here / "sub").mkdir()
    assert both_say(here) == both_say(here / "sub") == own
    assert _pre_push_reads(here) == (".okl/config.json" if committed else ""), "the push read the other one too"
    assert _inbox(here) == (str(own.parent / client.REVIEW_UNREAD) if own else "None"), "and left its report there"


@needs_a_closed_folder
@pytest.mark.parametrize("shut", ["folder", "file"])
def test_the_edit_hook_says_when_it_cannot_tell_what_is_approved(tmp_path, close, shut):
    """In a worktree the config is the main checkout's: closed, it read as no check approved, and an edit
    went by with nothing said, though the worktree's own copy names one."""
    checkout = tmp_path / "main"
    cfg = set_up(checkout, "r", on_edit={"x": {"run": "true"}})
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")

    def said() -> str:
        return subprocess.run(["bash", str(HOOKS / "posttooluse-okl-edit.sh")], cwd=wt, capture_output=True, text=True,
                              input=json.dumps({"tool_input": {"file_path": "a.py"}}),
                              env={**os.environ, "OKL_BIN": shutil.which("true") or "", "CLAUDE_PROJECT_DIR": str(wt)}).stdout
    assert said() == "", "the control: readable, okl is asked, and this one has nothing to say"
    close(cfg.parent if shut == "folder" else cfg)
    told = json.loads(said())
    assert told["additionalContext"].startswith("OKL CHECKS NOT RUN")
    assert told["hookSpecificOutput"]["additionalContext"] == told["additionalContext"]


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
    for where in (wt, checkout):
        assert _inbox(where) == str(cfg.parent / client.REVIEW_UNREAD), where


def _inbox(where: Path) -> str:
    """Where the push's review, run in `where`, would leave a report nobody has read."""
    text = (HOOKS.parent / "ci" / "lesson-review.sh").read_text()
    cut = text[text.index("def git_common_dir():"):text.index("def keep_branch(")]
    script = ("import os, subprocess, sys\nSTATE = None\nwarn = print\n"
              "def run(a): return subprocess.run(a, capture_output=True, text=True)\n" + cut + "\nprint(inbox())")
    return subprocess.run([shutil.which("python3") or "python3", "-c", script], cwd=where, capture_output=True,
                          text=True, check=True).stdout.strip()


def test_the_pre_push_hook_reads_the_checkouts_config_in_such_a_worktree(tmp_path):
    """It pins the okl to run and says whether the push is reviewed: the copy lacks what was set since."""
    checkout = tmp_path / "main"
    cfg = set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    assert Path(_pre_push_reads(wt)) == cfg and _pre_push_reads(checkout) == ".okl/config.json"


def _pre_push_reads(where: Path) -> str:
    """The config the shipped pre-push hook's own search finds from `where`, or ""."""
    text = (HOOKS.parent / "git-hooks" / "pre-push").read_text()
    cut = re.search(r"^config_path\(\) \{.*?^closed\(\) [^\n]*\n", text, re.S | re.M)
    assert cut
    return subprocess.run(["bash", "-c", f"set -euo pipefail\n{cut.group()}\nconfig_path"], cwd=where,
                          capture_output=True, text=True).stdout.strip()


@needs_a_closed_folder
@pytest.mark.parametrize("linked", [False, True], ids=["checkout", "worktree"])
@pytest.mark.parametrize("shut", [".okl", ".okl/config.json"])
def test_a_push_says_that_a_closed_folder_left_it_unreviewed(tmp_path, close, linked, shut):
    """Read as no config at all, the review was off for that push and nothing said so."""
    checkout = tmp_path / "main"
    set_up(checkout, "r", review_before_push=True, review_cmd="cat")
    repo(checkout, commit=(".okl/config.json",))
    where = worktree(checkout, tmp_path / "wt") if linked else checkout
    close(checkout / shut)
    fake = tmp_path / "okl"
    fake.write_text("#!/bin/sh\nexit 2\n")
    fake.chmod(0o755)

    def push(**env: str) -> str:
        done = subprocess.run(["bash", str(HOOKS.parent / "git-hooks" / "pre-push"), "origin", "x"], cwd=where.resolve(), input="",
                              capture_output=True, text=True, env={**os.environ, "OKL_BIN": str(fake),
                                                              "OKL_REVIEW_BEFORE_PUSH": "", "REVIEW_CMD": "", **env})
        assert done.returncode == 0, "it never holds a push for this"
        return done.stderr
    assert "LESSONS NOT REVIEWED -- okl cannot read" in (said := push())
    assert f"{(checkout / '.okl').resolve() if linked or shut == '.okl' else '.okl'}/config.json, which says whether" in said
    assert "LESSONS NOT REVIEWED" not in push(OKL_REVIEW_BEFORE_PUSH="0")
    asked = push(OKL_REVIEW_BEFORE_PUSH="1")
    assert "which says whether" not in asked and "ci/lesson-review.sh" in asked, "asked for by name, it goes on to the review"


@needs_a_closed_folder
def test_the_push_review_leaves_no_report_beside_a_copy_when_the_checkouts_folder_is_closed(tmp_path, close):
    """okl refuses there, so a report beside the worktree's copy is one nobody reads."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    close(checkout / ".okl")
    assert _inbox(wt) == "None"


def test_init_says_when_a_kept_review_script_leaves_its_report_elsewhere(tmp_path, monkeypatch, capsys):
    """init never replaces ci/lesson-review.sh, so a repo that has it goes on writing the report beside a
    worktree's copy of the config, where okl no longer looks."""
    from okl.cli import install
    where = tmp_path / "main"
    set_up(where, "r")
    repo(where, commit=(".okl/config.json",))
    monkeypatch.chdir(where)
    script = where / "ci" / "lesson-review.sh"
    script.parent.mkdir()
    now = (HOOKS.parent / "ci" / "lesson-review.sh").read_text()
    cfg = {"review_before_push": True}
    said = "leaves its report where okl does not look"
    script.write_text(now)
    install._say_review_before_push(cfg)
    assert said not in capsys.readouterr().out, "the control: today's script"
    script.write_text(now.replace("folders.reverse()", "pass"))
    install._say_review_before_push(cfg)
    assert said in capsys.readouterr().out
    git(where, "rm", "-q", "--cached", ".okl/config.json")
    client._tracked.cache_clear()
    install._say_review_before_push(cfg)
    assert said not in capsys.readouterr().out, "a config git ignores has no copy in a worktree"


@needs_a_closed_folder
def test_init_refuses_by_name_when_only_a_folder_above_can_be_read(tmp_path, monkeypatch, capsys, close):
    """An outer folder's config answers the first question, and the main checkout's closed folder is
    then asked about directly: that ended in a traceback on Python 3.11 to 3.13, exit 1."""
    set_up(tmp_path / "dev", "outer")
    checkout = tmp_path / "dev" / "main"
    set_up(checkout, "r")
    repo(checkout, ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "dev" / "wt")
    folder = close(checkout / ".okl")
    monkeypatch.chdir(wt)
    assert main(["init", "--no-seed"]) == 2
    assert f"okl cannot open {folder.resolve()}" in capsys.readouterr().err
    assert not (wt / ".okl").exists()


def test_the_wait_for_git_comes_out_of_the_briefings_time_for_git(tmp_path, monkeypatch, capsys):
    """The prompt hook's waits together must fit its timeout, and this one was added beside them."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    repo(checkout, commit=(".okl/config.json",))
    wt = worktree(checkout, tmp_path / "wt")
    spent: list[float] = []
    real = client.drift.annotate_briefing
    monkeypatch.setattr(client.drift, "annotate_briefing",
                        lambda *a, spent_s, **k: (spent.append(spent_s), real(*a, spent_s=spent_s, **k))[1])
    monkeypatch.setenv("OKL_HOOK_SPENT_S", "3")
    client._tracked.cache_clear()
    client._waited_for_git()
    for where in (wt, wt, checkout):
        monkeypatch.chdir(where)
        assert main(["check", "--task", "x"]) == 0
    assert 3 < spent[0] < 3 + client._TRACKED_WAIT_S + 1, "the hook's own seconds, and git's"
    assert spent[1:] == [3, 3], "asked once a command, and never in an ordinary checkout"
    client._tracked.cache_clear()
    monkeypatch.chdir(wt)
    for argv in (["--path", "a.py"], ["--task", "x"]):
        assert main(["check", *argv]) == 0
    assert 0 < spent[3] < client._TRACKED_WAIT_S + 1 and spent[4] == 3, "a check by path uses its own wait up"


def test_a_left_store_in_use_is_not_waited_for(tmp_path, monkeypatch):
    """Every prompt in such a worktree asks, beside waits that already fill most of the hook's time."""
    path = tmp_path / "okl.db"
    waits: list[float] = []
    real = sqlite3.connect
    monkeypatch.setattr(client.sqlite3, "connect", lambda *a, **k: (waits.append(k["timeout"]), real(*a, **k))[1])
    with contextlib.closing(real(path, isolation_level=None)) as db:
        db.execute("CREATE TABLE node (id TEXT, title TEXT, status TEXT)")
        db.execute("BEGIN EXCLUSIVE")
        assert client._own_lessons(path) == []
    assert waits == [0]


def test_doctor_escapes_the_folder_and_the_ids_it_prints(tmp_path, monkeypatch):
    """A folder's name, or an id in a store a repo brought, can hide the command the person is to run."""
    from okl.cli import health
    monkeypatch.setattr(health, "left_store", lambda: (Path("/w\x1b[2K/okl.db"), [("a\x1b[1A", "T")]))
    _, command, lesson = health._left_store_lines(client.Client({"repo": "r"}))
    assert command == r'''  "OKL_DATABASE_URL='sqlite:////w\x1b[2K/okl.db' okl show <id>"'''
    assert lesson == r"  ['a\x1b[1A'] T"


def test_the_left_store_is_read_without_writing_to_it(tmp_path):
    """Read through SQLite's read-only mode: opening it as a store would migrate it."""
    path = tmp_path / "okl.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE node (id TEXT, title TEXT, status TEXT)")
        db.executemany("INSERT INTO node VALUES (?, ?, ?)", [("a", "A", None), ("seed:x:b", "B", None),
                                                             ("c", "C", "superseded"), ("d", "D", "obsolete"), ("e", "E", "retracted")])
    db.close()
    before = path.read_bytes()
    assert client._own_lessons(path) == [("a", "A"), ("e", "E (retracted)")]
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
    assert err.startswith(f"OKL: git could not say whether it tracks {wt.resolve()}")
    assert "| `OKL: git could not say whether it tracks <file>…` (exit 2) |" in GUIDE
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


# -- a worktree inside another folder that is set up (#651) ----------------------------------------

def test_a_worktree_inside_another_set_up_folder_uses_its_main_checkouts_config(tmp_path):
    """The nearest config above it is another project's: the agent was briefed with that one's lessons,
    and what it recorded went into that one's store."""
    outer = set_up(tmp_path / "dev", "the-outer-folder")
    cfg = set_up(tmp_path / "dev" / "main", "r")
    checkout = repo(tmp_path / "dev" / "main", ignore=".okl/\n")
    wt = worktree(checkout, tmp_path / "dev" / "wt")
    (wt / "sub").mkdir()
    assert both_say(wt) == both_say(wt / "sub") == cfg
    assert client.project_root(wt / "sub") == wt.resolve(), "the store is the checkout's, the code the worktree's"
    # the folder itself, and a repo in it that is no worktree, are as they were
    assert both_say(tmp_path / "dev") == outer
    assert both_say(repo(tmp_path / "dev" / "plain")) == outer


def test_a_worktree_whose_checkout_was_never_set_up_uses_the_folder_above(tmp_path):
    """Nothing names a store of the repo's own, so the folder above speaks for it, as for the checkout."""
    outer = set_up(tmp_path / "dev", "the-outer-folder")
    checkout = repo(tmp_path / "dev" / "main")
    wt = worktree(checkout, tmp_path / "dev" / "wt")
    assert both_say(wt) == both_say(checkout) == outer


def test_a_worktree_set_up_on_its_own_inside_another_set_up_folder_keeps_its_own(tmp_path):
    """The way to keep a store apart: a config in the worktree that git does not track."""
    set_up(tmp_path / "dev", "the-outer-folder")
    set_up(tmp_path / "dev" / "main", "r")
    wt = worktree(repo(tmp_path / "dev" / "main", ignore=".okl/\n"), tmp_path / "dev" / "wt")
    own = set_up(wt, "own")
    assert both_say(wt) == own


@pytest.mark.parametrize("through_a_link", [False, True])
def test_a_worktree_kept_in_a_part_of_the_checkout_uses_that_parts_config(tmp_path, through_a_link):
    """A config above the worktree and inside its checkout is the repo's own, nearest first. Reached
    through a symlink too, where the shell's folder and git's are spelled differently."""
    checkout = tmp_path / "main"
    set_up(checkout, "r")
    part = set_up(checkout / "pkg", "pkg")
    repo(checkout, ignore=".okl/\n")
    wt = worktree(checkout, checkout / "pkg" / "wt")
    if through_a_link:
        (tmp_path / "link").symlink_to(checkout)
        text = (HOOKS / "okl-mcp.sh").read_text()
        cut = re.search(r"^okl_config\(\) \{.*?^\}\n", text, re.S | re.M)
        assert cut
        said = subprocess.run(["bash", "-c", f'cd "$1"\n{cut.group()}\nokl_config', "-", str(tmp_path / "link/pkg/wt")],
                              capture_output=True, text=True, check=True).stdout.strip()
        assert Path(said).resolve() == part
    assert both_say(wt) == part


@needs_a_closed_folder
def test_a_closed_folder_in_the_checkout_is_refused_not_passed_over_for_the_one_above(tmp_path, close):
    """The checkout was set up; which store it uses cannot be read, and another project's is no answer."""
    set_up(tmp_path / "dev", "the-outer-folder")
    cfg = set_up(tmp_path / "dev" / "main", "r")
    wt = worktree(repo(tmp_path / "dev" / "main", ignore=".okl/\n"), tmp_path / "dev" / "wt")
    close(cfg.parent)
    with pytest.raises(client.OKLConfigClosedError):
        client._find_config(wt)
    assert hook_says(wt) == cfg, "the hook goes on, and okl says why it refuses"


# -- git's own variables, inherited from another repository's hook -----------------------------------

def test_the_variables_that_name_a_repository_are_gits_own_list():
    """One list, for okl and the hooks. A git that adds one fails this; the three that hold settings are
    left alone, since a container gives safe.directory in them."""
    known = set(git(Path.cwd(), "rev-parse", "--local-env-vars").split())
    assert {v for v in known if not v.startswith("GIT_CONFIG")} <= set(REPOSITORY_VARS)
    for hook in HOOKS.glob("*.sh"):
        cut = re.search(r"local here=\(env(.*?) git\)", hook.read_text(), re.S)
        assert cut and tuple(re.findall(r"-u (\w+)", cut.group(1))) == REPOSITORY_VARS, hook.name


@pytest.fixture
def foreign(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """This repo, holding one proven lesson and its committed snapshot, and another repo with a different
    snapshot whose GIT_DIR this process then has, as one started from that repo's git hook does."""
    here = tmp_path / "here"
    set_up(here, "r", ci=False)
    repo(here, ignore=".okl/\n")
    monkeypatch.chdir(here)
    client.Client().record(type="Rule", title="a is one", scope="repo:r", id="mine", files="a.py")
    assert main(["verify", "mine", "--run", "echo fine", "--expect", "fine"]) == 0
    assert main(["export", "--drift"]) == 0
    git(here, "add", "okl-drift.json")
    git(here, "commit", "-qm", "snapshot")
    other = repo(tmp_path / "other")
    (other / "a.py").write_text("a = 2\n")
    rules = [{"id": f"theirs-{i}", "title": "t", "scope": "repo:r", "files": "a.py"} for i in range(5)]
    (other / "okl-drift.json").write_text(json.dumps({"format": "okl-drift/1", "repo": "r", "rules": rules}))
    git(other, "add", ".")
    git(other, "commit", "-qm", "theirs")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    return here, other


def test_drift_and_its_snapshot_are_this_repos_whatever_git_dir_says(foreign, capsys):
    """`okl export --drift` compared this repo's lessons with the other's committed snapshot and refused
    (exit 2), and drift dated this repo's files by the other's history."""
    capsys.readouterr()
    assert main(["export", "--drift"]) == 0, capsys.readouterr().err
    assert main(["drift"]) == 0, capsys.readouterr().out
    assert main(["drift", "--snapshot", "okl-drift.json"]) == 0, capsys.readouterr().out
    assert "1 rule(s) checked" in capsys.readouterr().out


def test_a_check_is_stamped_with_this_repos_commit_whatever_git_dir_says(foreign):
    """The stamp named a commit this repo does not have, which drift then could not compare with."""
    here, _other = foreign
    assert main(["verify", "mine", "--run", "echo fine", "--expect", "fine"]) == 0
    stamped = core.get(client.Client()._local_store(), "mine")["verified_commit"]
    head = subprocess.run(["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if k not in REPOSITORY_VARS}).stdout.strip()
    assert stamped == head


def test_what_changed_here_is_read_from_this_repo_whatever_git_dir_says(foreign, capsys):
    """`okl check --change` listed the other repo's files as changed here, so the review after writing read
    the wrong ones. Each command that asks git about the work here, with a control in the last line."""
    here, other = foreign
    (here / "a.py").write_text("a = 3\n")
    (other / "theirs.py").write_text("t = 1\n")
    capsys.readouterr()
    from okl import bootstrap, changes, plan, recap
    from okl.cli.on_edit import _later_dir
    git_dir = (here / ".git").resolve()
    assert main(["check", "--change"]) == 0
    assert re.search(r"^Changed: a\.py$", capsys.readouterr().out, re.M)
    assert changes._git(str(here), "rev-parse", "--absolute-git-dir").strip() == str(git_dir)
    assert recap.changed_paths(str(here), None) == {"a.py"}
    assert "snapshot" in bootstrap._git(["log", "--format=%s"], str(here))
    assert plan.branch(str(here)) == "main"
    assert plan.ignored(here / ".okl" / "contracts" / "x.md") is True
    assert _later_dir(here).parent == git_dir
    said = subprocess.run(["git", "-C", str(here), "log", "--format=%s"], capture_output=True, text=True).stdout
    assert "theirs" in said, "the control: plain git here answers for the other repo"


def test_okls_pre_push_hook_goes_where_this_repo_runs_its_hooks(foreign):
    """Asked with the other's GIT_DIR, git named that repo's hooks folder, and init refused to install here."""
    from okl.cli.install import _git_hooks_dir
    here, _other = foreign
    assert _git_hooks_dir(here) == (Path(".git/hooks"), "")


def test_the_stop_hook_asks_about_this_repos_work(tmp_path):
    """Nothing happened here for a year; the other repo has an edit from just now."""
    old = "2025-01-01T00:00:00Z"
    here, other = tmp_path / "here", tmp_path / "other"
    for where in (here, other):
        set_up(where, where.name)
        repo(where, ignore=".okl/\n")
        subprocess.run([*GIT, "-C", str(where), "commit", "-q", "--amend", "--no-edit", "--date", old], check=True,
                       env={**os.environ, "GIT_COMMITTER_DATE": old})
    (other / "a.py").write_text("a = 9\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "okl").write_text("#!/bin/sh\nexit 0\n")
    (fake / "okl").chmod(0o755)

    def asked(where: Path, **more: str) -> bool:
        done = subprocess.run(["bash", str(HOOKS / "stop-okl-encode.sh")], cwd=where, capture_output=True, text=True,
                              input=json.dumps({"session_id": f"s-{where.name}-{len(more)}", "cwd": str(where)}),
                              env={**os.environ, "OKL_BIN": str(fake / "okl"), "TMPDIR": str(tmp_path),
                                   "CLAUDE_PROJECT_DIR": str(where), **more})
        return "block" in done.stdout
    assert asked(other), "the control: work there is asked about"
    assert not asked(here)
    assert not asked(here, GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
    # and opened through a symlink to a folder inside it, where no .git is above the link
    (here / "sub").mkdir()
    (tmp_path / "link").symlink_to(here / "sub")
    assert not asked(tmp_path / "link", GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))


def test_a_lessons_check_asks_git_about_this_repo(foreign):
    """`okl verify` ran the check with the other repo's GIT_DIR: one looking for what only that repo has
    passed, and the lesson was stamped verified."""
    assert main(["verify", "mine", "--run", "git log --format=%s", "--expect", "theirs"]) == 1
    assert main(["verify", "mine", "--run", "git log --format=%s", "--expect", "snapshot"]) == 0
    _here, other = foreign
    named = f"GIT_DIR='{other / '.git'}' git log --format=%s"
    assert main(["verify", "mine", "--run", named, "--expect", "theirs"]) == 0, "a check that names one keeps it"


def test_gh_is_asked_about_this_repo(foreign, tmp_path, monkeypatch):
    """gh finds the repository through git: `okl doctor` read the other's branch protection, and `okl intake`
    its pull request. This gh answers with the last commit git gives it."""
    from okl import intake, protection
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gh").write_text("#!/bin/sh\nprintf '{\"nameWithOwner\": \"%s\"}' \"$(git log -1 --format=%s)\"\n")
    (fake / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")
    control = subprocess.run(["gh"], capture_output=True, text=True).stdout
    assert json.loads(control)["nameWithOwner"] == "theirs"
    found = protection._gh_repo()
    assert found is not None and found["nameWithOwner"] == "snapshot"
    assert json.loads(intake._gh("repo", "view"))["nameWithOwner"] == "snapshot"


def test_the_prompt_hooks_fallback_task_is_this_repos_last_commit(foreign, tmp_path):
    """Given no prompt to read, the hook briefs on the last commit. It took the other repo's."""
    here, other = foreign
    fake, asked = tmp_path / "okl", tmp_path / "asked"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> '{asked}'\nexit 0\n")
    fake.chmod(0o755)

    def task(where: Path) -> str:
        asked.unlink(missing_ok=True)
        subprocess.run(["bash", str(HOOKS / "userpromptsubmit-okl-check.sh")], cwd=where, capture_output=True, text=True,
                       input="", env={**os.environ, "OKL_BIN": str(fake), "TMPDIR": str(tmp_path),
                                      "CLAUDE_PROJECT_DIR": str(where)})
        said = asked.read_text().splitlines()
        return said[said.index("--task") + 1]
    set_up(other, "other")
    assert task(other) == "theirs", "the control: there, that is the last commit"
    assert task(here) == "snapshot"
    # and opened through a symlink to a folder inside it, where no .git is above the link
    (here / "sub").mkdir()
    (tmp_path / "link").symlink_to(here / "sub")
    assert task(tmp_path / "link") == "snapshot"


def test_the_reviews_judge_asks_git_about_the_scratch_copy(tmp_path, monkeypatch):
    """Files whose repository only GIT_DIR names, as with a bare one that tracks a home folder: that is how git
    finds it to check HEAD out, and the judge, given the same, read the files being edited instead."""
    from okl import review
    from okl.store import Node
    home = repo(tmp_path / "home")
    (home / ".git").rename(tmp_path / "dot.git")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "dot.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(home))
    (home / "a.py").write_text("a = 2\n")
    asked = ["sh", "-c", "echo \"[$(git status --short a.py)] $(git rev-parse --show-toplevel)\""]
    control = subprocess.run(asked, cwd=home, capture_output=True, text=True).stdout
    assert control.startswith("[ M a.py]")
    said = review.review([Node(id="x", type="Rule", title="t")], home, judge=asked)[0]["error"]
    assert "[] " in said and said.endswith("/repo"), said


def test_every_program_okl_runs_says_which_environment_it_runs_in():
    """The calls that did not were found a few at a time (#649, #651): git's own, then gh's and the lessons'
    checks, which this test did not look at. A new one of any kind fails here, whatever it runs, unless it
    starts Python itself: okl again, which clears its own, or a probe for a module."""
    found, bare = 0, []
    for path in sorted(Path(client.__file__).parent.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
                    and node.func.attr in ("run", "Popen", "check_output", "check_call", "call")):
                continue
            found += 1
            argv = node.args[0]
            first = ast.unparse(argv.elts[0]) if isinstance(argv, ast.List) and argv.elts else ""
            if first not in ("sys.executable", "interpreter") and not any(k.arg == "env" for k in node.keywords):
                bare.append(f"{path.name}:{node.lineno}")
    assert found > 25 and not bare, bare


def test_a_repository_kept_apart_from_its_files_is_still_found_by_git_dir(tmp_path, monkeypatch):
    """With no .git at or above the folder, GIT_DIR is how git finds the repository at all, as with a
    bare one that tracks a home folder."""
    from okl.gitenv import git_env
    monkeypatch.setenv("GIT_DIR", "/somewhere.git")
    apart = tmp_path / "home"
    apart.mkdir()
    assert git_env(apart)["GIT_DIR"] == "/somewhere.git"
    repo_here = tmp_path / "r"
    (repo_here / ".git").mkdir(parents=True)
    assert "GIT_DIR" not in git_env(repo_here)
