#!/usr/bin/env python3
"""PreToolUse hook on Bash, in Claude Code: stop `gh pr create` for a branch of this repository
that has no recorded review (docs/DEVELOPING.md, "Review before the PR").

Why it exists. The rule was a paragraph in the developer guide, and the agent opened twelve pull
requests in a row without the review (#500 to #511). The push-time line
(`bash ci/review-before-pr.sh --check || true`) lives in each developer's own git hook and only
reports, so the rule was still something nobody ran. This hook is committed
(.claude/settings.json), and it holds the agent at the step the rule names.

It is okl's own rule for its own repository: `okl init` installs no copy of it.

What it reads. The command as text, with heredoc bodies and quoted strings set aside, so a commit
message or a pull request body that mentions `gh pr create` is not one; a command substitution,
`$(...)` or backticks, runs even inside double quotes, so it is read as a command. The branch is the
one `--head` names, else the one checked out in the folder the `cd`s earlier in the same command
lead to (a `cd` inside parentheses or a substitution stays there: it ran in a subshell), else the
one checked out where the command runs. Each `gh pr create` in the call is read, with
its own waiver. A `gh pr create` inside `bash -c '...'` or behind a variable is not seen.

What it stops because it cannot tell. The hook runs before the command, so a branch the command
itself checks out first (`git checkout x && gh pr create`) is not the one it would read: that is
stopped unless `--head` names the branch. So is `--head owner:branch` for another owner, since
the reviews on record are of this repository's own branches.

A waiver is said in the command itself, where whoever approves the command reads it:

    PR_REVIEW_WAIVED=docs-only gh pr create ...

Exit: 0 lets the command through (not a `gh pr create`, another repository, reviewed, nothing to
review, or waived). 2 stops it, and stderr is the reason Claude Code gives the agent: no review is
recorded, or the hook could not tell. Input it cannot read as a Bash call is let through.
"""
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

CHECK = Path(__file__).resolve().parents[2] / "ci" / "review-before-pr.sh"
WORD = r"([^\s;&|()<>]+)"
START = r"(?:^|[;&|({\n])\s*(?:(?:if|then|else|do|!|time|command|exec)\s+)*"
CREATE = re.compile(START + r"((?:[A-Za-z_]\w*=\S*\s+)*)gh\s+pr\s+(?:(?:-R|--repo)(?:=|\s+)\S+\s+)?create(?![\w-])")
CD = re.compile(START + r"cd\s+(?:--\s+)?" + WORD)
HEAD = re.compile(r"\s(?:--head|-H)(?:=|\s+)" + WORD)
REPO = re.compile(r"\s(?:--repo|-R)(?:=|\s+)" + WORD)
WAIVED = re.compile(r"(?:^|\s)PR_REVIEW_WAIVED=(\S*)")
CHANGES_BRANCH = re.compile(r"(?<![\w-])git\s[^;&|\n]*?(?<![\w-])(?:checkout|switch)(?![\w-])|(?<![\w-])gh\s+pr\s+checkout(?![\w-])")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(?:.*?\n)?[ \t]*\2[ \t]*(?=\n|$)", re.S)
MARK = re.compile("\x00(\\d+)\x00")


class RefusedError(Exception):
    """A `gh pr create` that must not run. The message is the reason the agent is given."""


def skeleton(command: str) -> tuple[str, list[str]]:
    """The command with each heredoc body dropped and each quoted string replaced by a numbered
    mark, and the strings the marks stand for. What is left is the words the shell runs. A command
    substitution inside double quotes runs, so it stays, in parentheses after the string's mark:
    `url="$(gh pr create)"` hid the command whole, and the hook let it through (the CodeRabbit sweep
    before 0.21.0). The parentheses keep a `cd` in it to its subshell, as the shell does."""
    words: list[str] = []
    return _code(HEREDOC.sub(lambda m: " " + m.group(3), command), words), words


def _code(command: str, words: list[str]) -> str:
    """skeleton() of one stretch of shell, adding the strings it sets aside to `words`."""
    out: list[str] = []
    i = 0
    while i < len(command):
        c = command[i]
        if c == "\\" and i + 1 < len(command):
            out.append(" " if command[i + 1] == "\n" else command[i:i + 2])
            i += 2
        elif c == "'":
            j = command.find("'", i + 1)
            j = len(command) if j < 0 else j
            words.append(command[i + 1:j])
            out.append(f"\x00{len(words) - 1}\x00")
            i = j + 1
        elif c == '"':
            j, runs = _double_quoted(command, i + 1)
            words.append(command[i + 1:j])
            out.append(f"\x00{len(words) - 1}\x00")
            out += [f" ( {_code(body, words)} ) " for body in runs]
            i = j + 1
        elif c == "`":
            j = _backquote_end(command, i + 1)
            out.append(f" ( {_code(command[i + 1:j], words)} ) ")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _double_quoted(s: str, i: int) -> tuple[int, list[str]]:
    """Where the double-quoted string that starts at `i` ends (its closing quote), and the bodies
    of the command substitutions in it, which the shell runs."""
    runs: list[str] = []
    while i < len(s) and s[i] != '"':
        if s[i] == "\\":
            i += 2
        elif s.startswith("$(", i) and not s.startswith("$((", i):     # $(( is arithmetic
            end = _substitution_end(s, i + 2)
            runs.append(s[i + 2:end])
            i = end + 1
        elif s[i] == "`":
            end = _backquote_end(s, i + 1)
            runs.append(s[i + 1:end])
            i = end + 1
        else:
            i += 1
    return min(i, len(s)), runs


def _substitution_end(s: str, i: int) -> int:
    """The `)` that closes a `$(` whose body starts at `i`: quotes in the body are its own."""
    depth = 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            i = len(s) if j < 0 else j + 1
            continue
        if c == '"':
            i = _double_quoted(s, i + 1)[0] + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(s)


def _backquote_end(s: str, i: int) -> int:
    """The backquote that closes the one before `i`."""
    while i < len(s) and s[i] != "`":
        i += 2 if s[i] == "\\" else 1
    return min(i, len(s))


def git(folder: Path, *args: str) -> str | None:
    """What a git command run in a folder printed, or None when it failed."""
    try:
        p = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def repository(folder: Path) -> Path | None:
    """The git directory a folder's repository keeps, shared by its worktrees."""
    common = git(folder, "rev-parse", "--git-common-dir")
    return (folder / common).resolve() if common else None


def stop(reason: str) -> NoReturn:
    """Stop the command: the reason goes to stderr, which Claude Code gives the agent with exit 2."""
    sys.stderr.write(
        f"{reason.rstrip()}\n"
        "PULL REQUEST NOT OPENED (docs/DEVELOPING.md, \"Review before the PR\"). Run the review in that\n"
        f"  branch's folder first: bash {CHECK}\n"
        "  Fix what it finds in one push, then open the pull request.\n"
        "  A docs-only change says so in the command: PR_REVIEW_WAIVED=docs-only gh pr create ...\n"
        "  Any other waiver is the user's to give.\n")
    sys.exit(2)


def main() -> None:
    """Read one PreToolUse payload from stdin and let the command through or stop it."""
    try:
        payload = json.load(sys.stdin)
        command = payload["tool_input"]["command"]
    except (ValueError, TypeError, KeyError):
        return
    if not isinstance(command, str) or "create" not in command:
        return
    text, words = skeleton(command)

    def said(word: str) -> str:
        return MARK.sub(lambda m: words[int(m.group(1))], word)

    # Every `gh pr create` in the call, each with its own waiver: one waived command does not
    # cover the next.
    start = Path(payload.get("cwd") or Path.cwd())
    try:
        for create in CREATE.finditer(text):
            clear(create, text, said, start)
    except RefusedError as why:
        stop(str(why))


def clear(create: re.Match[str], text: str, said: Callable[[str], str], start: Path) -> None:
    """Return when one `gh pr create` in the command may run; raise RefusedError when it must not."""
    waived = WAIVED.search(" " + create.group(1))
    if waived and said(waived.group(1)).strip():
        return
    folder = folder_of(text[:create.start()], said, start)
    branch = branch_of(create, text, said, folder)
    if branch is None:
        return   # another repository's pull request: not this repository's rule
    try:
        check = subprocess.run(["bash", str(CHECK), "--check", *branch], cwd=folder, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise RefusedError(f"review-before-pr: the check did not run ({type(e).__name__}), so it cannot tell whether the branch was reviewed.") from e
    if check.returncode != 0:
        raise RefusedError(check.stderr or f"review-before-pr: the check exited {check.returncode} and said nothing.")


def folder_of(before: str, said: Callable[[str], str], start: Path) -> Path:
    """Where the command will be when it reaches `gh pr create`. RefusedError when that cannot be told.
    Each cd starts where the last one ended, and one inside parentheses ends with them: it ran in a
    subshell. `(cd /tmp && pwd); gh pr create` read as a pull request from /tmp, another
    repository's, and was let through (the CodeRabbit sweep before 0.21.0)."""
    events = sorted([(m.start(), m.group(0)) for m in re.finditer(r"[()]", before)]
                    + [(m.start(1), m.group(1)) for m in CD.finditer(before)])
    folder, scopes = start, []
    for _, what in events:
        if what == "(":
            scopes.append(folder)
        elif what == ")":
            folder = scopes.pop() if scopes else folder
        else:
            folder = folder / Path(os.path.expandvars(said(what))).expanduser()
            if not folder.is_dir():
                raise RefusedError(f"review-before-pr: cannot tell which folder `cd {said(what)}` is, so not which branch the pull request is for.")
    return folder


def branch_of(create: re.Match[str], text: str, said: Callable[[str], str], folder: Path) -> list[str] | None:
    """The branch to ask the check about: [name] when `--head` names it, [] for the one checked
    out in `folder`, None for another repository's pull request. RefusedError when it cannot be told."""
    theirs, ours = repository(folder), repository(CHECK.parents[1])
    if theirs is None or theirs != ours:
        return None   # another repository, or none
    rest = re.split(r"[;&|)\n]", text[create.end():], maxsplit=1)[0]
    # Owner and name, however each is written: git@host:owner/name.git, https://host/owner/name,
    # owner/name, host/owner/name.
    origin = [p for p in re.split(r"[/:]", (git(folder, "remote", "get-url", "origin") or "").lower().removesuffix(".git")) if p][-2:]
    named = REPO.search(" " + create.group(0) + rest)
    if named and len(origin) == 2 and said(named.group(1)).lower().removesuffix(".git").split("/")[-2:] != origin:
        return None   # a pull request in another repository
    head = HEAD.search(rest)
    if head:
        owner, _, name = said(head.group(1)).rpartition(":")
        if owner and (len(origin) != 2 or owner.lower() != origin[0]):
            raise RefusedError(f"review-before-pr: cannot tell which branch `--head {owner}:{name}` is. The reviews on record are of "
                          "this repository's own branches, and that names another owner's.")
        return [name]
    if CHANGES_BRANCH.search(text[:create.start()]):
        raise RefusedError("review-before-pr: a branch is checked out earlier in this command, so it cannot tell which branch the "
                      "pull request is for. Open it in a call of its own, or name the branch with --head.")
    return []


if __name__ == "__main__":
    main()
