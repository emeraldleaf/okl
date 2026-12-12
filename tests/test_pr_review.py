"""ci/review-before-pr.sh: the review the developer guide asks for before a pull request, and the
record that it ran. Twelve pull requests in a row were opened without it, since nothing looked
(#500 to #511); `--check`, run at a push, says so, and in Claude Code a committed hook stops
`gh pr create` until it has run. The proof of lesson cli-review-before-the-pr."""
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ci" / "review-before-pr.sh"
HOOK = ROOT / ".claude" / "hooks" / "pretooluse-review-before-pr.py"

FAKE = r'''
import subprocess, sys
mode = sys.argv[1]
print("Connecting...")
if mode == "commits":      # a commit lands on the branch while the review runs
    subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q",
                    "--allow-empty", "-m", "made while the review ran"], check=True)
if mode == "limit":
    print("Review limit reached. Try again in 43 minutes.")
    sys.exit(0)
if mode == "cut":
    sys.exit(3)
print("Review completed\n2 findings")
sys.exit(3 if mode == "fails" else 0)
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                          cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def branch(tmp_path):
    """A repository on branch `feature`, one commit ahead of origin/main, and a stand-in for the review CLI."""
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    (repo / "ci").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "ci" / SCRIPT.name)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "-M", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "-b", "feature")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "the change")
    fake = tmp_path / "fake_review.py"
    fake.write_text(FAKE)

    def run(*args: str, mode: str = "completes", **extra: str) -> subprocess.CompletedProcess:
        env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
               "PR_REVIEW_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(fake))} {mode}", **extra}
        return subprocess.run(["bash", "ci/review-before-pr.sh", *args], cwd=repo, env=env, capture_output=True, text=True)

    return repo, run


def _records(repo: Path) -> list[Path]:
    return sorted((repo / ".git" / "okl-pr-review").glob("*")) if (repo / ".git" / "okl-pr-review").is_dir() else []


def _kept(repo: Path) -> list[Path]:
    kept = repo / ".git" / "okl-pr-review-output"
    return sorted(kept.glob("*")) if kept.is_dir() else []


def test_a_branch_with_no_recorded_review_is_named_and_one_that_has_it_passes(branch):
    """`--check` exits 1 and names the branch while no review of it is recorded, and says how to run
    one. A finished review records the commit it read; the check then passes, silently, and still
    passes with the fixes committed on top. Nothing is printed to stdout either way."""
    repo, run = branch
    missing = run("--check")
    assert missing.returncode == 1 and missing.stdout == "", missing.stdout + missing.stderr
    assert "NO REVIEW RECORDED for branch 'feature'" in missing.stderr and "bash ci/review-before-pr.sh" in missing.stderr
    typo = run("--chek")
    assert typo.returncode == 2 and "unknown argument '--chek'" in typo.stderr and _records(repo) == [], "a typo starts no review"
    reviewed = _git(repo, "rev-parse", "HEAD")
    ran = run()
    assert ran.returncode == 0 and ran.stdout == "", ran.stdout + ran.stderr
    assert "2 findings" in ran.stderr and f"recorded a finished review of 'feature' at {reviewed[:12]}" in ran.stderr
    (record,) = _records(repo)
    assert record.read_text().splitlines()[:2] == [reviewed, "feature"]
    assert _git(repo, "status", "--porcelain") == "", "the record is in the git directory, never the work tree"
    passed = run("--check")
    assert (passed.returncode, passed.stdout, passed.stderr) == (0, "", "")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "fix what it found")
    after = run("--check")
    assert after.returncode == 0, "the fixes it asked for come after the review"
    # Said, not silent: those commits count as reviewed without having been (the 2026-12-09 sweep).
    assert "the 1 commit(s) after it were not reviewed" in after.stderr, after.stderr
    # Rewritten, the branch no longer holds the commit that was reviewed.
    _git(repo, "reset", "-q", "--hard", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "the change, written again")
    assert run("--check").returncode == 1
    # Another branch is another change.
    _git(repo, "checkout", "-q", "-b", "other", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "another change")
    other = run("--check")
    assert other.returncode == 1 and "branch 'other'" in other.stderr


@pytest.mark.parametrize("mode, says", [("limit", "did not print"), ("cut", "exited 3"), ("fails", "exited 3")])
def test_a_review_that_did_not_finish_records_nothing(branch, mode, says):
    """The review CLI exits 0 when the allowance refused the review, so its exit alone proves nothing
    (DEVELOPING.md: "Check that a requested PR review actually ran"). Only a run that exited 0 and
    printed its completed line is recorded; anything else is "did not run" (2) and the check stays 1."""
    repo, run = branch
    r = run(mode=mode)
    assert r.returncode == 2 and r.stdout == "" and "REVIEW NOT RECORDED" in r.stderr and says in r.stderr, r.stderr
    assert _records(repo) == [] and run("--check").returncode == 1
    assert _kept(repo) == [], "a review that did not finish found nothing to keep"


def test_what_a_finished_review_found_is_kept_under_the_commit_it_read(branch):
    """The record says only that a review ran. What it printed is kept beside it, a file per review
    named by the commit it read, in the git directory: #129's count of what reviews found had only a
    scratch folder's few outputs to read. A second review of the same commit keeps a second file,
    and a folder that cannot be written loses the output, never the record."""
    repo, run = branch
    reviewed = _git(repo, "rev-parse", "HEAD")
    first = run()
    assert first.returncode == 0 and first.stdout == "", first.stderr
    (kept,) = _kept(repo)
    assert kept.name.startswith(reviewed + "-") and str(kept) in first.stderr
    lines = kept.read_text().splitlines()
    assert lines[:2] == [reviewed, "feature"] and "Review completed" in lines and "2 findings" in lines
    assert _git(repo, "status", "--porcelain") == "", "the output is in the git directory, never the work tree"
    assert run().returncode == 0 and len(_kept(repo)) == 2, "each review keeps its own file, in the same second too"
    for f in _kept(repo):
        f.unlink()
    (repo / ".git" / "okl-pr-review-output").rmdir()
    (repo / ".git" / "okl-pr-review-output").write_text("in the way")
    blocked = run()
    assert blocked.returncode == 0 and "could not be kept" in blocked.stderr and "recorded a finished review" in blocked.stderr
    assert _records(repo) and run("--check").returncode == 0


def test_the_recorded_commit_is_the_one_read_before_the_review_began(branch):
    """A review runs for minutes. A commit made meanwhile was not reviewed, so it is not the one recorded."""
    repo, run = branch
    before = _git(repo, "rev-parse", "HEAD")
    assert run(mode="commits").returncode == 0
    assert _git(repo, "rev-parse", "HEAD") != before and _records(repo)[0].read_text().splitlines()[0] == before


def test_where_there_is_nothing_to_review_the_check_passes_and_a_run_refuses(branch):
    """The default branch, a detached commit and a branch with no commit of its own have nothing to
    review: the check passes, and a run refuses (2) and starts no review. With no base to compare
    with, neither can tell."""
    repo, run = branch
    _git(repo, "checkout", "-q", "main")
    assert run("--check").returncode == 0
    nothing = run()
    _git(repo, "commit", "-q", "--allow-empty", "-m", "a commit on main that origin lacks")
    assert run("--check").returncode == 0, "a push of the default branch is no pull request"
    _git(repo, "reset", "-q", "--hard", "origin/main")
    assert nothing.returncode == 2 and "nothing to review" in nothing.stderr and "Connecting" not in nothing.stderr
    _git(repo, "checkout", "-q", "-b", "empty-branch")
    assert run("--check").returncode == 0 and run().returncode == 2
    _git(repo, "checkout", "-q", "--detach", "feature")
    assert run("--check").returncode == 0 and run().returncode == 2
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    for args in (["--check"], []):
        r = run(*args)
        assert r.returncode == 2 and "is not here to compare with" in r.stderr and r.stdout == "", r.stderr


def test_a_record_from_before_the_branch_was_merged_and_started_again_does_not_count(branch):
    """A branch name is used again. The old record's commit is in main by then, so it is under every
    new commit of that name, and counted as a review of work it never read."""
    repo, run = branch
    assert run().returncode == 0 and run("--check").returncode == 0
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feature", "feature")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "-B", "feature", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "new work under the old name")
    again = run("--check")
    assert again.returncode == 1 and "NO REVIEW RECORDED" in again.stderr


def test_the_record_is_never_written_or_read_through_a_link(branch, tmp_path):
    """The record is a file okl's script writes in the git directory. A link there is refused both
    ways: nothing is written where it points, and what it points at is not a record."""
    repo, run = branch
    assert run().returncode == 0
    (record,) = _records(repo)
    kept = record.read_text()
    outside = tmp_path / "outside.txt"
    outside.write_text(kept)
    record.unlink()
    record.symlink_to(outside)
    assert run("--check").returncode == 1, "a link is not a record"
    _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    refused = run()
    assert refused.returncode == 2 and "is a symlink" in refused.stderr and outside.read_text() == kept


def test_the_check_can_be_asked_about_a_branch_that_is_not_checked_out(branch):
    """`--check <branch>` reads a named local branch at its own tip: a pull request can be opened
    for a branch from another folder. A name that is no branch here cannot be told (2)."""
    repo, run = branch
    _git(repo, "checkout", "-q", "main")
    assert run("--check").returncode == 0, "main itself has nothing to review"
    named = run("--check", "feature")
    assert named.returncode == 1 and "NO REVIEW RECORDED for branch 'feature'" in named.stderr and named.stdout == ""
    for args in (("--check", "no-such-branch"), ("--check", "feature", "more")):
        r = run(*args)
        assert r.returncode == 2 and r.stdout == "" and "review-before-pr:" in r.stderr, (args, r.stderr)
    _git(repo, "checkout", "-q", "feature")
    assert run().returncode == 0
    _git(repo, "checkout", "-q", "main")
    assert run("--check", "feature").returncode == 0


def _asked(repo: Path, command: str, cwd: Path | None = None, payload: str | None = None,
           extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """What the agent hook answers when Claude Code is about to run `command` in `cwd`."""
    hook = repo / ".claude" / "hooks" / HOOK.name
    hook.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(HOOK, hook)
    sent = payload if payload is not None else json.dumps({
        "hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd or repo), "tool_input": {"command": command}})
    # A review CLI that is installed: with none, the review is optional and nothing is stopped.
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(repo.parent),
           "PR_REVIEW_CMD": f"{shlex.quote(sys.executable)} -c pass", **(extra or {})}
    return subprocess.run([sys.executable, str(hook)], input=sent, env=env, capture_output=True, text=True)


def test_the_agent_hook_stops_a_pull_request_until_the_branch_has_a_recorded_review(branch):
    """In Claude Code the hook exits 2 on `gh pr create` for a branch with no recorded review, and
    stderr (what the agent is given) names the branch, how to run the review and how a waiver is
    said. Once a review is recorded the same command goes through, with nothing printed."""
    repo, run = branch
    stopped = _asked(repo, "gh pr create --title x --body y")
    assert stopped.returncode == 2 and stopped.stdout == "", stopped.stdout + stopped.stderr
    for said in ("NO REVIEW RECORDED for branch 'feature'", "PULL REQUEST NOT OPENED", "ci/review-before-pr.sh", "PR_REVIEW_WAIVED=docs-only"):
        assert said in stopped.stderr, stopped.stderr
    assert run().returncode == 0
    through = _asked(repo, "gh pr create --title x --body y")
    assert (through.returncode, through.stdout, through.stderr) == (0, "", "")


def test_with_no_review_cli_installed_the_review_is_optional_and_nothing_is_held(branch):
    """The review before a pull request is optional: where the CodeRabbit CLI is not installed,
    `--check` passes and says why, and the agent hook lets `gh pr create` through, for a branch with
    no recorded review. The maintainer asked on 2026-12-08 that CodeRabbit and other tools stay
    optional; until then a clone without the CLI was held. A command PR_REVIEW_CMD names is one
    someone chose, so one that cannot run (an unquoted path with a space is cut at it) holds
    the pull request: passed as optional, it went through unreviewed (the push lesson review of
    release 0.22.0)."""
    repo, run = branch
    default = {"PR_REVIEW_CMD": ""}
    if not any(os.access(at, os.X_OK) for at in ("/opt/homebrew/bin/coderabbit", "/usr/local/bin/coderabbit")):
        told = run("--check", **default)
        assert told.returncode == 0 and told.stdout == "", told.stderr
        assert "'coderabbit' is not installed here" in told.stderr and "optional" in told.stderr
        assert _asked(repo, "gh pr create --fill", extra=default).returncode == 0
    # Named, it is held, and says the setting is what to fix.
    cut = repo.parent / "review tools" / "review"
    cut.parent.mkdir()
    cut.write_text("#!/bin/sh\nexit 0\n")
    cut.chmod(0o755)
    for named in ("no-such-review-cli review --committed", f"{cut} --committed"):
        held = run("--check", PR_REVIEW_CMD=named)
        assert held.returncode == 1 and "PR_REVIEW_CMD names" in held.stderr and "not installed" in held.stderr, held.stderr
        assert _asked(repo, "gh pr create --fill", extra={"PR_REVIEW_CMD": named}).returncode == 2
    # Installed, it is still asked for.
    assert run("--check").returncode == 1 and _asked(repo, "gh pr create --fill").returncode == 2


def test_a_review_command_whose_interpreter_path_has_a_space_runs_when_quoted(branch, tmp_path):
    """PR_REVIEW_CMD is read as a command line: a quoted interpreter path with a space in it stays one
    word, and the review runs and is recorded. Read as plain words, it was cut at the space and the
    review never ran, quoted or not: a Python under "Program Files", or a clone in a folder with a
    space in its name (#579). One that cannot be read as a command line says so."""
    repo, run = branch
    folder = tmp_path / "a folder with a space"; folder.mkdir()
    python = folder / "python3"; python.symlink_to(sys.executable)
    fake = folder / "fake review.py"; fake.write_text(FAKE)
    spaced = {"PR_REVIEW_CMD": f"{shlex.quote(str(python))} {shlex.quote(str(fake))} completes"}
    ran = run(**spaced)
    assert ran.returncode == 0 and "recorded a finished review of 'feature'" in ran.stderr, ran.stderr
    assert run("--check", **spaced).returncode == 0
    broken = {"PR_REVIEW_CMD": "python3 'unbalanced"}
    assert run(**broken).returncode == 2 and "cannot be read as a command line" in run(**broken).stderr
    _git(repo, "commit", "-q", "--allow-empty", "-m", "after the review")
    held = run("--check", **broken)
    assert held.returncode == 0, "the recorded review still counts; the setting is read only when it is needed"
    _git(repo, "checkout", "-q", "-b", "other", "origin/main"); _git(repo, "commit", "-q", "--allow-empty", "-m", "new")
    held = run("--check", **broken)
    assert held.returncode == 1 and "cannot be read as a command line" in held.stderr, held.stderr


def test_coderabbit_installed_outside_the_hooks_path_is_still_found(branch):
    """A hook can run with a shorter PATH than the developer's shell, and CodeRabbit's installer puts
    the CLI in ~/.local/bin. Looked up on PATH alone, a CLI the hook could not see read as one not
    installed, and the optional review let the pull request through unreviewed on the maintainer's
    own machine (the lesson review of release 0.22.0). With no PR_REVIEW_CMD, the default CLI is also
    looked for where its installer puts it: found there, the review is asked for and the hook holds."""
    repo, run = branch
    default = {"PR_REVIEW_CMD": ""}
    # A machine with CodeRabbit installed system-wide (Homebrew's prefix) finds it there first.
    if not any(os.access(at, os.X_OK) for at in ("/opt/homebrew/bin/coderabbit", "/usr/local/bin/coderabbit")):
        absent = run("--check", **default)
        assert absent.returncode == 0 and "'coderabbit' is not installed here" in absent.stderr, absent.stderr
    cli = repo.parent / ".local" / "bin" / "coderabbit"
    cli.parent.mkdir(parents=True)
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    held = run("--check", **default)
    assert held.returncode == 1 and "NO REVIEW RECORDED for branch 'feature'" in held.stderr, held.stderr
    assert _asked(repo, "gh pr create --fill", extra=default).returncode == 2


BODY = """gh pr create --title "it's ready" --body "$(cat <<'EOF'
Don't read this as a flag: --head nope
gh pr create --head nope
EOF
)" """


@pytest.mark.parametrize("command, checked_out", [
    ("cd {repo} && gh pr create --fill", "feature"),
    ('cd "{repo}" && git push -q && PAGER=cat gh pr create --fill', "feature"),
    ("gh pr create --head feature --title x", "main"),
    ("cd {repo}; gh pr create -H me:feature", "main"),
    ("gh pr create \\\n  --head=feature", "main"),
    ("if gh pr create --fill; then echo opened; fi", "feature"),
    ("cd ci && cd .. && gh pr create --fill", "feature"),
    ("git checkout -q feature && gh pr create --head feature", "main"),
    (BODY, "feature"),
    ('url="$(gh pr create --fill)" && echo "$url"', "feature"),
    ('echo "opened: $(PAGER=cat gh pr create --fill)"', "feature"),
    ("url=`gh pr create --fill`", "feature"),
    ('echo "$(echo "$(gh pr create --fill)")"', "feature"),
    ("(cd .. && pwd); gh pr create --fill", "feature"),
    ('where="$(cd .. && pwd)"; gh pr create --fill', "feature"),
    ("cd {repo} && (cd ci && ls) && gh pr create --fill", "feature"),
    # The review of the follow-ups to the sweep before 0.21.0: places the shell runs a command
    # that the hook did not read, and scopes it closed or opened in the wrong place.
    ("(cd {repo}; case x in x) :;; esac; gh pr create --fill)", "feature"),
    ('gh pr create --title "$(printf title)" --head feature', "main"),
    ("gh pr create --title $(printf title) --head feature", "main"),
    ("cat <<EOF\n$(gh pr create --fill)\nEOF", "feature"),
    ("cat <<EOF\n`gh pr create --fill`\nEOF", "feature"),
    ("echo $'it\\'s'; gh pr create --fill", "feature"),
    ("env X=1 gh pr create --fill", "feature"),
    ("timeout -s KILL 60 gh pr create --fill", "feature"),
    ("nohup gh pr create --fill", "feature"),
    ("sudo -u me gh pr create --fill", "feature"),
    ("nice -n 5 gh pr create --fill", "feature"),
    ("time -p gh pr create --fill", "feature"),
    ("while gh pr create --fill; do break; done", "feature"),
    ("until gh pr create --fill; do :; done", "feature"),
    ("if false; then :; elif gh pr create --fill; then :; fi", "feature"),
    ("coproc gh pr create --fill", "feature"),
    ("case x in x) gh pr create --fill;; esac", "feature"),
    ("/opt/homebrew/bin/gh pr create --fill", "feature"),
    ("./gh pr create --fill", "feature"),
    ("\\gh pr create --fill", "feature"),
    ("gh pr new --fill", "feature"),
    ("gh pr 'create' --fill", "feature"),
    ("gh 'pr' create --fill", "feature"),
    ("gh pr c\\reate --fill", "feature"),
    ("cd .. | true; gh pr create --fill", "feature"),
    ("cd .. & gh pr create --fill", "feature"),
    # CodeRabbit's review of #558: pushd's stack closes with the subshell, pipeline or background
    # job it was changed in, and stays after a brace group.
    ("pushd ..; (pushd repo/ci); popd; gh pr create --fill", "feature"),
    ("pushd ..; (popd); popd; gh pr create --fill", "feature"),
    ("pushd ..; pushd repo | true; popd; gh pr create --fill", "feature"),
    ("pushd ..; pushd repo & popd; gh pr create --fill", "feature"),
    ("{ pushd ..; }; popd; gh pr create --fill", "feature"),
    # Bash runs one arm of an `if` or a `case`: each begins where the condition left the shell.
    ("if false; then cd ..; else gh pr create --fill; fi", "feature"),
    ("if true; then cd ..; elif gh pr create --fill; then :; fi", "feature"),
    ("case x in y) cd ..;; x) gh pr create --fill;; esac", "feature"),
    ("if true; then cd {repo}; else cd {repo}; fi; gh pr create --fill", "feature"),
    ("if true; then cd {repo}; gh pr create --fill; fi", "feature"),
    # A quoted folder is the folder as written; an unquoted `~` or `$HOME` is home.
    ("cd '$HOME' && gh pr create --fill", "feature"),
    ("cd \\~ && gh pr create --fill", "feature"),
    ('cd "~" && gh pr create --fill', "feature"),
    ("cd ~/repo && gh pr create --fill", "feature"),
    ('cd "$HOME/repo" && gh pr create --fill', "feature"),
    ("cd ${HOME}/repo && gh pr create --fill", "feature"),
    # A loop that gives its folder back at the end of each run keeps the check (the CodeRabbit sweep before 0.22.0).
    ("for i in 1 2; do pushd {repo}; gh pr create --fill; popd; done", "feature"),
    # The CodeRabbit review of the 0.22.0 release branch: eval runs its code in this shell, so a `cd`
    # in it moves the shell; `bash -c` runs it in a shell of its own, where a `cd` stays.
    ("eval 'cd {repo}'; gh pr create --fill", "feature"),
    ("bash -c 'cd ..'; gh pr create --fill", "feature"),
], ids=["cd", "cd-quoted-then-push", "head", "head-with-owner", "head-on-the-next-line", "inside-if", "cd-twice",
        "checked-out-then-named", "body-with-quotes", "substitution-in-double-quotes", "substitution-with-assignment",
        "backticks", "nested-substitutions", "cd-in-a-subshell", "cd-in-a-quoted-substitution", "cd-in-a-subshell-after-cd",
        "case-pattern-in-a-subshell", "head-after-a-substitution", "head-after-an-unquoted-substitution",
        "substitution-in-a-heredoc", "backticks-in-a-heredoc", "ansi-c-quote", "env", "timeout", "nohup", "sudo", "nice",
        "time-p", "while", "until", "elif", "coproc", "case-arm", "path-to-gh", "gh-here", "escaped-gh", "the-new-alias",
        "quoted-create", "quoted-pr", "escape-in-create", "cd-in-a-pipeline", "cd-in-the-background",
        "pushd-in-a-subshell-then-popd", "popd-in-a-subshell-then-popd", "pushd-in-a-pipeline-then-popd",
        "pushd-in-the-background-then-popd", "pushd-in-a-brace-group-then-popd", "else-after-a-cd-in-then",
        "elif-after-a-cd-in-then", "case-arm-after-a-cd-in-another", "every-arm-cds-to-the-same-folder",
        "cd-earlier-in-the-same-arm", "single-quoted-home", "escaped-tilde", "double-quoted-tilde", "tilde",
        "home-in-double-quotes", "home-in-braces", "loop-that-gives-its-folder-back", "cd-in-eval",
        "cd-in-bash-c-stays-there"])
def test_the_agent_hook_finds_the_branch_the_pull_request_is_for(branch, command, checked_out):
    """The agent opens pull requests from another folder (`cd <worktree> && gh pr create`) or for a
    named branch (`--head`): the hook reads the branch from the command, not from where the session
    is, and a body's own words (quotes, a heredoc that mentions --head) do not mislead it. One `cd`
    after another is followed from where the last one ended. A command substitution runs even
    inside double quotes, and a `cd` in a subshell stays there: the hook let both through before
    (the CodeRabbit sweep before 0.21.0). It reads every place the shell runs a command: after a
    wrapper (env, timeout, sudo...), a loop's or a `case` arm's start, a path to gh, a quoted or
    escaped word, and in a heredoc whose delimiter is not quoted; a substitution's words are its
    own, and a `cd` in a pipeline or in the background stays there (the review of the follow-ups
    to that sweep). pushd's stack is given back with the folder when a subshell closes, each arm
    of an `if` or a `case` begins where its condition left the shell, and a folder named in quotes
    is named as written (CodeRabbit's review of #558). A `cd` in code eval runs moves the shell; one
    in `bash -c` stays there (the CodeRabbit review of the 0.22.0 release branch)."""
    repo, _ = branch
    _git(repo, "remote", "add", "origin", "git@example.invalid:me/okl.git")
    _git(repo, "checkout", "-q", checked_out)
    for written in ("$HOME", "~"):   # folders named as written, for the cases that quote them
        (repo / written).mkdir()
    elsewhere = repo.parent if "{repo}" in command else repo
    r = _asked(repo, command.replace("{repo}", str(repo)), cwd=elsewhere)
    assert r.returncode == 2 and "NO REVIEW RECORDED for branch 'feature'" in r.stderr and r.stdout == "", r.stderr


@pytest.mark.parametrize("command", [
    'git commit -m "Stop gh pr create for a branch nobody reviewed"',
    "grep -rn 'gh pr create' docs/",
    "echo run gh pr create when the review is done",
    "cat > note.md <<'EOF'\ngh pr create --fill\nEOF",
    "gh pr view 12 && gh pr list && gh issue create --title x && gh pr created",
    "PR_REVIEW_WAIVED=docs-only gh pr create --fill",
    'PR_REVIEW_WAIVED="docs only" gh pr create --fill',
    "gh pr create --repo someone/elsewhere --fill",
    "cd {other} && gh pr create --fill",
    "cd {nowhere} && gh pr create --fill",
    'echo "$(gh pr view 12) is not gh pr create"',
    'url="$(PR_REVIEW_WAIVED=docs-only gh pr create --fill)"',
    "(cd {other} && gh pr create --fill)",
    "git commit -m \"$(cat <<'EOF'\ngh pr create\nEOF\n)\"",
    "echo 'gh pr create'",
    "echo $'gh pr create'",
    "printf '%s\\n' gh pr create",
    "cat <<EOF\ngh pr create --fill\nEOF",
    "cat <<'EOF'\n$(gh pr create --fill)\nEOF",
    'cat <<"EOF"\n`gh pr create --fill`\nEOF',
    "cat <<\\EOF\n$(gh pr create --fill)\nEOF",
    "ls # then gh pr create --fill",
    "for word in gh pr create; do echo \"$word\"; done",
    "words=(gh pr create) && echo \"${words[@]}\"",
    "echo 'gh pr create' | grep gh",
    "bash -c 'gh pr view 12' && eval \"gh pr list\"",
    "case gh in pr) echo create;; esac",
    "bash -c 'ls *.py' && gh pr list && echo 'gh pr create'",
    # CodeRabbit's review of #558.
    "env --split-string='gh pr view 12' && echo 'gh pr create'",
    "pushd {other}; { pushd ..; }; popd; gh pr create --fill",
    "if true; then cd {other}; else cd {other}; fi; gh pr create --fill",
    "case x in x) cd {other}; gh pr create --fill;; esac",
    "cd ~/other && gh pr create --fill",
    'cd "$HOME/other" && gh pr create --fill',
    # The CodeRabbit sweep before 0.22.0: a loop that gives its folder back is read as before, and one
    # that moves the shell but opens no pull request is not stopped for it.
    "for i in 1 2; do pushd {other}; gh pr create --fill; popd; done",
    "for i in 1 2; do cd ..; done; echo 'gh pr create'",
    # The CodeRabbit review of the 0.22.0 release branch: a `for` list is expanded once, before the
    # first run, so a pull request opened there is not the loop's.
    'cd {other} && for url in "$(gh pr create --fill)"; do cd ..; done',
], ids=["commit-message", "grep", "an-argument", "heredoc", "other-gh-commands", "waived", "waived-quoted", "another-repo-named",
        "another-repository", "no-repository", "quoted-words-around-a-substitution", "waived-in-a-substitution",
        "another-repository-in-a-subshell", "commit-message-from-a-quoted-heredoc", "quoted-argument", "ansi-c-argument",
        "printf-arguments", "unquoted-heredoc-that-mentions-it", "quoted-heredoc-with-a-substitution",
        "double-quoted-heredoc-with-backticks", "escaped-heredoc-with-a-substitution", "comment", "for-list",
        "array", "piped-to-grep", "strings-that-open-no-pull-request", "case-words", "quoted-glob-in-a-string",
        "env-split-string-that-opens-no-pull-request", "pushd-in-a-brace-group-stays", "every-arm-leads-to-another-repository",
        "cd-in-a-case-arm-to-another-repository", "tilde-to-another-repository", "home-in-double-quotes-to-another-repository",
        "loop-that-gives-its-folder-back", "loop-that-moves-and-opens-nothing", "loop-list-that-opens-one-before-the-loop"])
def test_the_agent_hook_lets_through_what_is_not_a_pull_request_for_this_repository(branch, tmp_path, command):
    """On a branch with no review the hook still says nothing (exit 0, no output) to a command that
    only mentions `gh pr create`, to one that says its waiver, and to a pull request for another
    repository: the rule is this repository's own. Words the shell does not run are text: quoted
    strings, a heredoc whose delimiter is quoted, what echo prints, a comment, a `for` list, an
    array, a `case` pattern, and a string a shell runs that opens no pull request."""
    repo, _ = branch
    _git(repo, "remote", "add", "origin", "https://example.invalid/me/okl.git")
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    _git(other, "commit", "-q", "--allow-empty", "-m", "another repository's base")
    _git(other, "branch", "-M", "main")
    _git(other, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(other, "checkout", "-q", "-b", "feature")
    _git(other, "commit", "-q", "--allow-empty", "-m", "its own unreviewed work: let through only because it is another repository")
    nowhere = tmp_path / "plain-folder"
    nowhere.mkdir()
    r = _asked(repo, command.replace("{other}", str(other)).replace("{nowhere}", str(nowhere)))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), r.stderr


@pytest.mark.parametrize("command, says", [
    ("PR_REVIEW_WAIVED= gh pr create --fill", "NO REVIEW RECORDED"),
    ("echo PR_REVIEW_WAIVED=yes; gh pr create --fill", "NO REVIEW RECORDED"),
    ('gh pr create --title x --body "PR_REVIEW_WAIVED=yes"', "NO REVIEW RECORDED"),
    ("PR_REVIEW_WAIVED=docs-only gh pr create --head main; gh pr create --fill", "NO REVIEW RECORDED"),
    ("gh pr create --repo me/okl --fill", "NO REVIEW RECORDED"),
    ("gh pr create --repo example.invalid/me/okl --fill", "NO REVIEW RECORDED"),
    ("cd /no/such/folder && gh pr create --fill", "cannot tell which folder"),
    ("cd - && gh pr create --fill", "cannot tell which folder"),
    ("gh pr create --head no-such-branch", "no local branch 'no-such-branch'"),
    ("gh pr create --head someone:feature", "cannot tell which branch `--head someone:feature`"),
    ("git checkout -q main && gh pr create --fill", "checked out earlier in this command"),
    ("gh pr checkout 12; gh pr create --fill", "checked out earlier in this command"),
    ("bash -c 'git checkout -q main' && gh pr create --fill", "checked out earlier in this command"),
    ("eval 'git switch main'; gh pr create --fill", "checked out earlier in this command"),
    ("sh <<'EOF' && gh pr create --fill\ngit checkout -q main\nEOF", "checked out earlier in this command"),
    ("flock /tmp/okl-lock git checkout -q main && gh pr create --fill", "checked out earlier in this command"),
    ("direnv exec . git switch main && gh pr create --fill", "checked out earlier in this command"),
    ("find . -maxdepth 0 -exec git checkout -q main \\; && gh pr create --fill", "checked out earlier in this command"),
    ('eval "gh pr create --fill"', "cannot tell what `eval` runs"),
    ("eval gh pr create --fill", "cannot tell what `eval` runs"),
    ("echo feature | xargs -I{} gh pr create --head {}", "cannot tell which branch `xargs`"),
    ("bash -c 'gh pr create --fill'", "cannot tell what `bash -c` runs"),
    ('sh -euo pipefail -c "cd . && gh pr create --fill"', "cannot tell what `sh -c` runs"),
    ('bash <<< "gh pr create --fill"', "cannot tell what `bash <<<` runs"),
    ("bash <<'EOF'\ngh pr create --fill\nEOF", "cannot tell what a heredoc fed to `bash` runs"),
    ("echo 'gh pr create --fill' | sh", "cannot tell what input piped to `sh` runs"),
    ("watch -n 60 'gh pr create --fill'", "cannot tell what `watch` runs"),
    ("GH=gh; $GH pr create --fill", "cannot tell what `$GH` runs"),
    ("$'\\x67h' pr create --fill", "cannot tell what `$'\\x67h'` runs"),
    ("find . -maxdepth 0 -exec gh pr create --fill \\;", "cannot tell whether `find` runs"),
    ('gh pr create --head "$(git branch --show-current)"', "cannot tell which branch `--head"),
    ('gh pr create --repo "$REPO" --fill', "cannot tell which repository `--repo"),
    ("env -C .. gh pr create --fill", "cannot tell which folder `env -C`"),
    ("true | cd ..; gh pr create --fill", "cannot tell which folder a `cd` in a pipeline"),
    ("true || cd .. && gh pr create --fill", "a `cd` that may not have run"),
    ("if true; then cd ..; fi; gh pr create --fill", "a `cd` that may not have run"),
    ("{gh,} pr create --fill", "cannot tell what `{gh,}` runs"),
    ("gh pr {create,} --fill", "cannot tell what `gh ... {create,}` runs"),
    ('xargs gh pr <<< "create --fill"', "cannot tell which branch `xargs`"),
    ("trap 'gh pr create --fill' EXIT", "cannot tell what `trap` runs"),
    # CodeRabbit's review of #558: env's code in the same word as its option, pushd's stack after an
    # arm that may not have run, an arm that may go on from the one before, an expansion the hook
    # cannot resolve (a folder named as the unexpanded word is there, so this is not a guess).
    ("env --split-string='gh pr create --fill'", "cannot tell what `env --split-string` runs"),
    ("env -S'gh pr create --fill'", "cannot tell what `env -S` runs"),
    ("env -iS'gh pr create --fill'", "cannot tell what `env -S` runs"),
    ("env -S 'gh pr create --fill'", "cannot tell what `env -S` runs"),
    ("env --split-string 'gh pr create --fill'", "cannot tell what `env --split-string` runs"),
    ("pushd ..; if false; then pushd repo/ci; fi; popd; gh pr create --fill", "cannot tell which folder `popd`"),
    ("case x in x) cd ..;& y) gh pr create --fill;; esac", "cannot tell which folder"),
    ("if true; then cd ..; else cd ci; fi; gh pr create --fill", "cannot tell which folder"),
    ("cd $NOPE && gh pr create --fill", "cannot tell which folder `cd $NOPE`"),
    # The CodeRabbit sweep before 0.22.0: a waiver a variable or a substitution gives may be empty, and
    # a loop runs its words again from where its last run (or a `continue`) left the shell; after a
    # `break` it is where the `break` left it. Each first run here opens from a folder that is no
    # repository, and the next from this one.
    ('PR_REVIEW_WAIVED="$NOPE" gh pr create --fill', "NO REVIEW RECORDED"),
    ("PR_REVIEW_WAIVED=$(true) gh pr create --fill", "NO REVIEW RECORDED"),
    ("cd ..; for i in 1 2; do gh pr create --fill; cd repo; done", "the loop that opens it moves the shell"),
    ("cd ..; while gh pr create --fill; do pushd repo; done", "the loop that opens it moves the shell"),
    ("pushd ..; for i in 1 2; do gh pr create --fill; popd; done", "the loop that opens it moves the shell"),
    ("cd ..; for i in 1 2; do gh pr create --fill; cd repo; [ -e x ] || continue; cd ..; done",
     "the loop that opens it moves the shell"),
    ("cd ..; while true; do cd repo; break; cd ..; done; gh pr create --fill", "a `cd` that may not have run"),
    # The CodeRabbit review of the 0.22.0 release branch: a `continue` that eval runs goes on with
    # the loop around it.
    ("cd ..; for i in 1 2; do gh pr create --fill; cd repo; eval continue; cd ..; done",
     "the loop that opens it moves the shell"),
    # The CodeRabbit review of the commits after d6b8c96: code eval runs that leaves an `if` open is a
    # syntax error. Neither shell runs the arm; bash runs the lines before it, zsh none of them.
    ("eval 'if true; then cd ..'; gh pr create --fill", "code `eval` runs leaves a compound command open"),
    ("eval 'cd ..\nif true; then :'; gh pr create --fill", "code `eval` runs leaves a compound command open"),
], ids=["empty-waiver", "waiver-on-another-command", "waiver-in-the-body", "waiver-on-the-first-of-two", "this-repo-named",
        "this-repo-named-with-its-host", "folder-missing", "folder-unknown", "branch-missing", "another-owners-branch",
        "checked-out-first", "pull-request-checked-out-first", "checked-out-in-bash-c", "checked-out-in-eval",
        "checked-out-in-a-heredoc-to-sh", "checked-out-under-flock", "checked-out-under-direnv", "checked-out-by-find-exec", "eval-a-string", "eval-words", "xargs", "bash-c",
        "sh-c-after-options", "here-string-to-bash", "heredoc-to-bash", "piped-to-sh", "watch", "command-from-a-variable",
        "command-in-an-ansi-c-escape", "find-exec", "head-from-a-substitution", "repo-from-a-variable", "env-chdir",
        "cd-at-a-pipelines-end", "cd-after-or", "cd-in-an-if", "brace-expanded-gh", "brace-expanded-create",
        "xargs-gives-the-subcommand", "trap", "env-split-string-attached", "env-S-attached", "env-S-in-a-cluster",
        "env-S", "env-split-string", "pushd-in-an-if-then-popd", "case-fall-through-after-a-cd", "arms-that-cd-apart",
        "folder-from-an-unset-variable", "waiver-from-an-unset-variable", "waiver-from-a-substitution",
        "loop-that-cds-between-runs", "loop-whose-condition-runs-after-a-pushd", "loop-that-popds-between-runs",
        "loop-that-continues-before-it-cds-back", "loop-left-by-a-break-after-a-cd", "loop-that-continues-in-eval",
        "eval-that-leaves-an-if-open", "eval-that-leaves-an-if-open-after-a-cd"])
def test_the_agent_hook_stops_what_it_cannot_tell_and_a_waiver_that_was_not_said(branch, command, says):
    """A waiver counts only as a non-empty assignment written out on the `gh pr create` command
    itself, and only for that one. Where the hook cannot tell which branch is meant, it stops the command and
    says why: silence there would read as reviewed. It runs before the command, so a branch the
    command checks out first is one it cannot read. This repository named with its host is still
    this repository. Code a shell runs from a string or from its input (`eval`, `bash -c`, a
    here-string, a heredoc or a pipe fed to a shell), a command a variable names, a command that
    may run its own arguments (`find -exec`, xargs), a `cd` at a pipeline's end (bash drops it,
    zsh keeps it) and a `cd` that may not have run (after `||`, in an `if`) are stopped, not
    guessed (the review of the follow-ups to the sweep before 0.21.0); so are a `gh pr create` in
    code `env -S` holds however it is written, a folder that depends on which arm ran, and a
    folder an unset variable names (CodeRabbit's review of #558); so are a waiver a variable or a
    substitution gives, which may be empty, a loop that opens a pull request and may begin a run
    somewhere else than the first, and a folder a `break` may have left (the CodeRabbit sweep
    before 0.22.0), a `continue` that eval runs (the CodeRabbit review of the 0.22.0 release
    branch), and the folder after eval code that leaves a compound command open, a syntax error
    bash and zsh run differently (the CodeRabbit review of the commits after d6b8c96)."""
    repo, _ = branch
    _git(repo, "remote", "add", "origin", "git@example.invalid:me/okl.git")
    (repo / "$NOPE").mkdir()
    r = _asked(repo, command)
    assert r.returncode == 2 and says in r.stderr and "PULL REQUEST NOT OPENED" in r.stderr and r.stdout == "", r.stderr


def test_the_agent_hook_lets_through_input_it_cannot_read(branch):
    """Anything that is not a Bash call's payload is let through, silently: the hook never holds a
    tool call it could not read."""
    repo, _ = branch
    for payload in ("", "not json", "[]", json.dumps({"tool_input": {"file_path": "gh pr create"}}), json.dumps({"tool_input": {"command": 7}})):
        r = _asked(repo, "", payload=payload)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), (payload, r.stderr)


def test_the_agent_hook_is_registered_for_every_bash_call_and_can_run():
    """A check nobody runs is a paragraph. The committed Claude Code settings run the hook before
    every Bash call, with no `if` filter (Claude Code calls that filter best-effort, and a command
    it missed would open the pull request unseen); the file is there and executable."""
    entries = json.loads((ROOT / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"]
    ours = [h for e in entries if e.get("matcher") == "Bash" for h in e["hooks"]
            if h["command"].endswith(f"/.claude/hooks/{HOOK.name}")]
    assert len(ours) == 1 and ours[0]["type"] == "command" and "if" not in ours[0], entries
    assert ours[0]["command"].startswith('"$CLAUDE_PROJECT_DIR"/'), "anchored to the project, not to where a cd left the session"
    assert HOOK.is_file() and os.access(HOOK, os.X_OK)
