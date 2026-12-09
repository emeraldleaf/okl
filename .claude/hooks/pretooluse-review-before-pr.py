#!/usr/bin/env python3
"""PreToolUse hook on Bash, in Claude Code: stop `gh pr create` for a branch of this repository
that has no recorded review, where the review CLI is installed (docs/DEVELOPING.md, "Review before
the PR"; the review is optional where it is not).

Why it exists. The rule was a paragraph in the developer guide, and the agent opened twelve pull
requests in a row without the review (#500 to #511). The push-time line
(`bash ci/review-before-pr.sh --check || true`) lives in each developer's own git hook and only
reports, so the rule was still something nobody ran. This hook is committed
(.claude/settings.json), and it holds the agent at the step the rule names.

It is okl's own rule for its own repository: `okl init` installs no copy of it.

What it reads. The command as the shell reads it: words with their quotes and escapes taken off,
operators, compound commands (`if`, loops, `case`, groups, subshells) and every place a command
runs, after the wrappers that run one (env, sudo, timeout, nohup, nice, command, exec...).
`gh pr create` and its alias `gh pr new` are found however the words are quoted or escaped and
however gh is named (a path, `\\gh`); a word a glob or a brace expansion spells (`{gh,}`) is one
an expansion decides. Quoted strings, a heredoc whose delimiter is quoted, a
comment, a `for` list, an array and what echo or printf print are text, so a commit message or a
pull request body that mentions `gh pr create` is not one. A command substitution, `$(...)` or
backticks, runs, even inside double quotes or in a heredoc whose delimiter is not quoted, so its
commands are read, in a subshell of their own, with their own words. The branch is the one
`--head` names, else the one checked out in the folder the `cd`s (and `pushd`, `popd`) before it
lead to, else the one checked out where the command runs. A `cd` or a `pushd` in a subshell, a
substitution, a pipeline or the background stays there, with pushd's stack, as it does in the
shell; one in a brace group or in code eval runs does not. Each arm of an `if` or a `case` begins where its condition
left the shell. A folder is read as written: a `~` at its start outside quotes and `$HOME` outside
single quotes are home, and quoted text is itself. Each `gh pr create` in the call
is read, with its own waiver. A script file's own commands, a string another program runs as code
(`python -c`, ssh), an alias, and a function defined before this call are not seen.

What it stops because it cannot tell. The hook runs before the command, so a branch the command
itself checks out first (`git checkout x && gh pr create`) is not the one it would read: that is
stopped unless `--head` names the branch. So is `--head owner:branch` for another owner, since
the reviews on record are of this repository's own branches. Code run from a string or from a
shell's input (`eval`, `trap`, `bash -c`, `sh -c`, `env -S`, `watch`, a here-string, a heredoc or
a pipe fed to a shell) that holds `gh pr create`, gh or a shell that xargs runs with words from
its input, a `gh pr create` that a command such as `find -exec` may run with words of its own, a
command or `--head` or `--repo` that an expansion decides, when the call mentions a pull request,
a folder it cannot tell (`cd -`, a
`cd` that may not have run because it follows `&&` or `||` or is in a loop, an `if` or a `case`
whose arms leave the shell in different folders, a loop that opens a pull request and may begin
a run somewhere else than the first, a `cd` at a pipeline's end, which bash drops and
zsh keeps, a folder another expansion names, `cd $DIR`, `env -C`, `sudo -D`), and a command
it could not read at all: each is stopped, and the reason says which.

A waiver is said in the command itself, as written, where whoever approves the command reads it
(one a variable or a substitution gives may be empty, and is not counted):

    PR_REVIEW_WAIVED=docs-only gh pr create ...

Exit: 0 lets the command through (not a `gh pr create`, another repository, reviewed, nothing to
review, no CodeRabbit CLI installed here, since the review is optional, or waived). 2 stops it, and stderr is the reason Claude Code gives the agent: no review is
recorded, the review command PR_REVIEW_CMD names is not installed, or the hook could not tell. Input it cannot read as a Bash call is let through.
"""
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import NoReturn

CHECK = Path(__file__).resolve().parents[2] / "ci" / "review-before-pr.sh"

# The shell's operators, longest first. `&&` is read before the redirections, so `&>` stays one.
OPERATOR = re.compile(r"&&|\|\||;;&|;;|;&|\|&|[|&;()\n]")
REDIRECT = re.compile(r"(?:\d+|\{[A-Za-z_]\w*\})?(?P<op>&>>|&>|<<<|<<-|<<|<>|<&|>&|>>|>\||<|>)")
METACHARACTERS = frozenset(" \t\n;&|()<>")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*(?:\[[^]]*\])?\+?=")
# The words `pr` and then `create` (or `new`, its alias) anywhere in a call, once quotes and
# escapes are off: where an expansion decides what runs, a call that says them is stopped.
PR_WORD = re.compile(r"(?<![\w-])pr(?![\w-])")
CREATE_WORD = re.compile(r"(?<![\w-])(?:create|new)(?![\w-])")

# Reserved words at the start of a command: the compound command each one opens or closes.
OPENS = {"if": ("if", ""), "while": ("loop", ""), "until": ("loop", ""), "{": ("{", ""),
         "for": ("for", "header"), "select": ("for", "header"), "case": ("case", "subject")}
CLOSES = {"fi": ("if",), "done": ("loop", "for"), "esac": ("case",), "}": ("{",)}
# The phases of a compound command in which no word runs: a `case`'s subject, its `in` and a
# pattern, and a `for` header (its name and list).
NO_COMMANDS = frozenset({"subject", "in", "pattern", "header"})

PRINTERS = frozenset({"echo", "printf", "print", ":", "true", "false", "test", "["})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish"})


@dataclass(frozen=True)
class Wrapper:
    """A command that runs the command written after its own options and arguments."""
    values: frozenset[str] = frozenset()   # its options that take the next word as their value
    positional: int = 0                    # words after its options that are its own (timeout's duration)
    chdir: frozenset[str] = frozenset()    # options that run the command in another folder
    split: frozenset[str] = frozenset()    # options whose value is a command line, read as code
    by: bool = False                       # it adds words of its own to the command (xargs)
    joins: bool = False                    # it runs its words joined into one string of code (watch)


def _options(spelled: str) -> frozenset[str]:
    """A set of option names, written as one string separated by spaces."""
    return frozenset(spelled.split())


WRAPPERS = {
    "env": Wrapper(_options("-u --unset -C --chdir -S --split-string -P"), chdir=_options("-C --chdir"),
                   split=_options("-S --split-string")),
    "sudo": Wrapper(_options("-u -g -C -h -p -r -t -U -D -R -T --user --group --close-from --host --prompt --role "
                             "--type --other-user --chdir --chroot --command-timeout"),
                    chdir=_options("-D --chdir -R --chroot")),
    "doas": Wrapper(_options("-u -C")),
    "nice": Wrapper(_options("-n --adjustment")),
    "timeout": Wrapper(_options("-k --kill-after -s --signal"), positional=1),
    "stdbuf": Wrapper(_options("-i -o -e --input --output --error")),
    "ionice": Wrapper(_options("-c -n -p -P -u --class --classdata")),
    "caffeinate": Wrapper(_options("-t -w")),
    "time": Wrapper(_options("-o --output -f --format")),
    "exec": Wrapper(_options("-a")),
    "xargs": Wrapper(_options("-I -L -n -P -s -d -E -a -R -S -J --max-args --max-procs --max-lines --max-chars "
                              "--delimiter --arg-file --eof"), by=True),
    "watch": Wrapper(_options("-n --interval"), joins=True),
    **{name: Wrapper() for name in ("nohup", "command", "builtin", "noglob", "nocorrect", "setsid", "chronic",
                                    "unbuffer")},
}
# Words that can start a command line inside another command's words.
STARTS = frozenset({"gh", "eval", *SHELLS, *WRAPPERS})
# gh pr create's options that take a value, so a value that looks like `--head` is not read as one.
GH_VALUES = _options("-H --head -R --repo -B --base -t --title -b --body -F --body-file -a --assignee -l --label "
                     "-m --milestone -p --project -r --reviewer -T --template --recover")
GH_FLAGS = {"--head": "head", "-H": "head", "--repo": "repo", "-R": "repo"}

# A folder the hook can tell, or the reason it cannot.
Folder = Path | str
MAYBE = ("review-before-pr: cannot tell which folder the pull request is opened from: a `cd` that may not have run "
         "(after `&&` or `||`, or in an `if`, a loop or a `case`) moved the shell. Open it in a call of its own.")
PIPED = ("review-before-pr: cannot tell which folder a `cd` in a pipeline leaves the command in (bash drops it, zsh "
         "keeps it), so not which branch the pull request is for.")
LOOPED = ("review-before-pr: cannot tell which folder the pull request is opened from: the loop that opens it moves the "
          "shell (a `cd`, `pushd` or `popd`), so a run after the first begins somewhere else. Open it in a call of its own.")
UNCLOSED = ("review-before-pr: cannot tell which folder the pull request is opened from: code `eval` runs leaves a "
            "compound command open (an `if`, a loop, a `case`, a `(` or a `{` with no end), a syntax error after which "
            "bash keeps what the lines before it did and zsh none of it. Open it in a call of its own.")
# Where a shell is: its folder, and pushd's stack beneath it (the top last). The two move together:
# a subshell that closes gives both back (CodeRabbit's review of #558 found its stack kept).
Place = tuple[Folder, tuple[Folder, ...]]


def _either(places: list[Place], reason: str = MAYBE) -> Place:
    """Where the shell is when it may be at any of `places`: the folder they all share, else
    `reason`; the stack they all share, else none, so a `popd` cannot tell where it returns to."""
    folders, stacks = {p[0] for p in places}, {p[1] for p in places}
    return (places[0][0] if len(folders) == 1 else reason), (places[0][1] if len(stacks) == 1 else ())


# A backstop under the reading: `git ... checkout|switch` or `gh pr checkout` anywhere in the call's text. The reader
# notices a checkout only where git or gh is the command it reads, and `flock l git checkout x`, `direnv exec . git
# switch x` or `find . -exec git checkout x \;` ran one it did not see (the review before the push of #558; lesson
# pre-command-hook-reads-state-the-command-changes). A text that only mentions one is stopped too: name the branch
# with --head, or open the pull request in a call of its own.
CHANGES_BRANCH = re.compile(r"(?<![\w-])git\s[^;&|\n]*?(?<![\w-])(?:checkout|switch)(?![\w-])|(?<![\w-])gh\s+pr\s+checkout(?![\w-])")

class RefusedError(Exception):
    """A `gh pr create` that must not run. The message is the reason the agent is given."""


@dataclass
class Word:
    """One word of a command: as written, what it says with its quotes and escapes off, and whether
    that is all of it (False when a variable or a substitution decides part of it)."""
    raw: str
    said: str
    literal: bool = True


@dataclass
class Redirect:
    """A redirection, with its word: the file, the here-string, or a heredoc's body."""
    op: str
    word: Word


@dataclass
class Run:
    """The command a simple command runs, once the assignments before it and the wrappers that run
    it (env, sudo, timeout...) are read."""
    name: str | None                  # its name without a folder; None when an expansion decides it
    word: Word                        # its name as written
    args: list[Word]
    assigned: list[Word] = field(default_factory=list)   # NAME=value words it runs with
    wrappers: list[str] = field(default_factory=list)
    by: str | None = None             # a wrapper that adds words of its own (xargs)
    elsewhere: str | None = None      # why it runs in a folder the hook cannot tell (env -C)
    fed: list[tuple[str, Word]] = field(default_factory=list)   # strings a wrapper runs as code


@dataclass
class Frame:
    """A compound command the shell is inside, and where each list and pipeline in it began."""
    kind: str                     # "top", "(", "{", "if", "loop", "for" or "case"
    saved: Place                  # where it began: a subshell `(` returns there when it closes
    phase: str = ""               # one of NO_COMMANDS while its words run nothing
    pipeline_start: Place = field(init=False)
    list_start: Place = field(init=False)
    sure: Place = field(init=False)   # where the first command of the list it is reading left the shell
    entry: Place = field(init=False)  # where an arm begins: after an `if`'s condition, or a `case`'s start
    arms: list[Place] = field(default_factory=list)   # where each arm read so far left the shell
    otherwise: bool = False       # the `if` has an `else`, so one of its arms runs
    pipelines: int = 0            # the pipelines of that list read so far
    either: bool = False          # that list has had a `||`
    piped: bool = False           # the pipeline it is reading has had a `|`
    pulls: int = 0                # the `gh pr create`s the call had read when it began (a `for`: past its list)
    left: list[Place] = field(default_factory=list)   # a loop: where a `break` or `continue` left its words

    def __post_init__(self) -> None:
        self.pipeline_start = self.list_start = self.sure = self.entry = self.saved


def _plain(text: str) -> str:
    """Text with its quote characters and backslashes taken off."""
    return re.sub(r"[\\'\"]", "", text)


def _mentions(text: str) -> bool:
    """Whether text says the words `pr` and then `create` (or `new`), once its quotes and escapes
    are off. Two searches, not one pattern: `pr.*create` went back over the whole call for each
    `pr` in it, and a long command took most of a minute."""
    plain = _plain(text)
    first = PR_WORD.search(plain)
    return bool(first and CREATE_WORD.search(plain, first.end()))


def _spells(bare: str) -> bool:
    """Whether the unquoted characters of a word hold a glob or a brace expansion, which make it
    other words: `{gh,} pr create` runs gh."""
    return ("*" in bare or "?" in bare or ("[" in bare and "]" in bare.split("[", 1)[1])
            or ("{" in bare and "}" in bare and ("," in bare or ".." in bare)))


def _blank(s: str, i: int) -> int:
    """Past the blanks at `i`, and past a backslash-newline, which joins two lines."""
    while i < len(s):
        if s[i] in " \t":
            i += 1
        elif s.startswith("\\\n", i):
            i += 2
        else:
            break
    return i


def _single_quoted(s: str, i: int) -> tuple[int, str, bool]:
    """The single-quoted string at `i`, `'...'` or ANSI-C `$'...'`: where it ends, what it says,
    and whether that is literal. In `$'...'` a backslash escapes the quote too, so `$'it\\'s'`
    is one string (the review of the follow-ups to the sweep before 0.21.0 found `echo $'it\\'s';
    gh pr create` hid the command), and an escape there spells a character the hook does not
    decode, so such a string is not literal."""
    if s[i] == "'":
        j = s.find("'", i + 1)
        j = len(s) if j < 0 else j
        return j + 1, s[i + 1:j], True
    j = i + 2
    while j < len(s) and s[j] != "'":
        j += 2 if s[j] == "\\" else 1
    body = s[i + 2:min(j, len(s))]
    return j + 1, body, "\\" not in body


def _backquote_end(s: str, i: int) -> int:
    """The backquote that closes the one before `i`."""
    while i < len(s) and s[i] != "`":
        i += 2 if s[i] == "\\" else 1
    return min(i, len(s))


def _arithmetic_close(s: str, i: int) -> int | None:
    """Where `))` closes an arithmetic `((` whose body starts at `i`, or None when its parentheses
    close another way: then it is two subshells, `((cd x); gh pr create)`. An arithmetic `<<` read
    as a heredoc would hide the lines after it."""
    depth = 0
    for k in range(i, len(s)):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            if depth == 0:
                return k if s.startswith("))", k) else None
            depth -= 1
    return None


def _name(word: Word) -> str | None:
    """The name of the command a word runs, without its folder (`/opt/homebrew/bin/gh` and `./gh`
    are gh); None when an expansion decides it."""
    return PurePath(word.said).name if word.literal else None


def _flags(option: str, wrapper: Wrapper) -> list[tuple[str, str | None]]:
    """The options one word holds, each with the value written in the same word (None when it is
    the next word, or the option takes none): `--name=value`, `--name`, or short options run
    together (`-iS'code'`), which end at the first that takes a value: the rest of the word is it."""
    if option.startswith("--"):
        name, equals, value = option.partition("=")
        return [(name, value if equals else None)]
    found: list[tuple[str, str | None]] = []
    for k in range(1, len(option)):
        flag = "-" + option[k]
        if flag in wrapper.values:
            return [*found, (flag, option[k + 1:] or None)]
        found.append((flag, None))
    return found


def _joined(words: list[Word]) -> Word:
    """Words joined into one string of code, as eval and watch join them."""
    return Word(" ".join(w.raw for w in words), " ".join(w.said for w in words), all(w.literal for w in words))


def unwrap(words: list[Word]) -> Run | None:
    """The command a simple command runs: past the assignments before it and the wrappers that run
    it. None for a command of assignments alone."""
    i = 0
    while i < len(words) and ASSIGNMENT.match(words[i].raw):
        i += 1
    if i == len(words):
        return None
    run = Run(_name(words[i]), words[i], words[i + 1:], assigned=words[:i])
    while (wrapper := WRAPPERS.get(run.name or "")) is not None:
        j = _past_options(words, i + 1, wrapper, run)
        if run.fed or j >= len(words):
            return run
        run.wrappers.append(run.name or "")
        run.by = run.by or (run.name if wrapper.by else None)
        i = j
        run.word, run.name, run.args = words[i], _name(words[i]), words[i + 1:]
    return run


def _past_options(words: list[Word], i: int, wrapper: Wrapper, run: Run) -> int:
    """Where the command a wrapper runs begins, past the wrapper's options and its own words. A
    wrapper that runs a string of code (`env -S`, watch) records it in `run.fed`: the string is the
    option's own value when the word holds it (`--split-string='gh pr create'`, `-S'...'`), with
    the words after it, which CodeRabbit's review of #558 found the hook did not read."""
    while i < len(words):
        word, option = words[i], words[i].said
        if run.name == "env" and ASSIGNMENT.match(word.raw):
            run.assigned.append(word)
            i += 1
            continue
        if option == "--":
            i += 1
            break
        if not option.startswith("-") or option == "-":
            break
        flags = _flags(option, wrapper)
        for name, value in flags:
            if name in wrapper.split:
                code = words[i + 1:] if value is None else [Word(value, value, word.literal), *words[i + 1:]]
                run.fed.append((f"`{run.name} {name}`", _joined(code)))
                return len(words)
            if name in wrapper.chdir:
                run.elsewhere = (f"review-before-pr: cannot tell which folder `{run.name} {option}` runs the command "
                                 "in, so not which branch the pull request is for.")
        name, value = flags[-1] if flags else (option, None)
        i += 2 if name in wrapper.values and value is None else 1
    i += wrapper.positional
    if wrapper.joins:
        run.fed.append((f"`{run.name}`", _joined(words[i:])))
        return len(words)
    return i


def _shell_operand(args: list[Word]) -> tuple[bool, Word | None]:
    """Whether a shell's options include `-c`, and its first operand: the string `-c` runs, or else
    a script file. None when it reads its input instead (no operand, or `-s`)."""
    string = stdin = False
    k = 0
    while k < len(args) and args[k].said[:1] in ("-", "+") and args[k].said not in ("-", "+"):
        option = args[k].said
        if option == "--":
            k += 1
            break
        short = not option.startswith("--")
        string = string or (short and "c" in option[1:])
        stdin = stdin or (short and "s" in option[1:])
        # -o and -O (alone or ending a cluster, `-euo pipefail`) and the rc-file options take a value.
        k += 2 if option in ("--rcfile", "--init-file") or (short and option[-1] in "oO") else 1
    operand = args[k] if k < len(args) else None
    return string, (None if stdin and not string else operand)


def _checks_out(run: Run) -> bool:
    """Whether a command checks out a branch: `git checkout`, `git switch`, `gh pr checkout`."""
    said = [w.said for w in run.args]
    if run.name == "git":
        return "checkout" in said or "switch" in said
    return run.name == "gh" and "pr" in said and "checkout" in said


def _gh_flags(words: list[Word]) -> dict[str, Word]:
    """The values of `--head` and `--repo` among a `gh pr create`'s words, the last of each, however
    each is written (`--head x`, `--head=x`, `-H x`, `-Hx`)."""
    found: dict[str, Word] = {}
    k = 0
    while k < len(words):
        word = words[k]
        flag, equals, value = word.said.partition("=")
        if flag in GH_FLAGS and equals:
            found[GH_FLAGS[flag]] = Word(word.raw, value, word.literal)
        elif word.said[:2] in ("-H", "-R") and len(word.said) > 2:
            found[GH_FLAGS[word.said[:2]]] = Word(word.raw, word.said[2:], word.literal)
        elif word.said in GH_VALUES:
            if word.said in GH_FLAGS and k + 1 < len(words):
                found[GH_FLAGS[word.said]] = words[k + 1]
            k += 1
        k += 1
    return found


def _path(raw: str) -> str | None:
    """The folder a `cd` or `pushd` word names once the shell has expanded it, read from the word
    as written; None when the hook cannot tell. A `~` at its start outside quotes is home, and so is
    `$HOME` or `${HOME}` outside single quotes; quoted text is as written, so `cd '$HOME'` names a
    folder called `$HOME` (CodeRabbit's review of #558 found the hook expanded it a second time).
    Any other expansion (another variable, a substitution, `~user`, a glob) is the shell's to
    decide, so the hook does not guess it."""
    home = os.environ.get("HOME") or None
    out: list[str] = []
    bare: list[str] = []      # its characters outside quotes, for a glob or a brace expansion
    i, quoted = 0, False      # quoted: inside double quotes
    if raw.startswith("~"):
        if raw[1:2] not in ("", "/") or home is None:
            return None
        out.append(home)
        i = 1
    while i < len(raw):
        c = raw[i]
        if c == '"' or (raw.startswith('$"', i) and not quoted):
            quoted, i = not quoted, i + 1 + (c == "$")
        elif c == "\\":
            escaped = raw[i + 1:i + 2]
            out.append(escaped.replace("\n", "") if not quoted or escaped in '"\\$`\n' else c + escaped)
            i += 2
        elif not quoted and (c == "'" or raw.startswith("$'", i)):
            start = i + 1 + (c == "$")
            end = raw.find("'", start)
            if end < 0 or (c == "$" and "\\" in raw[start:end]):
                return None   # an ANSI-C escape spells a character the hook does not decode
            out.append(raw[start:end])
            i = end + 1
        elif c == "$" and re.match(r"[\w{(@*#?$!-]", raw[i + 1:i + 2]):   # an expansion; else `$` is itself
            home_here = re.match(r"\$(?:HOME(?!\w)|\{HOME\})", raw[i:])
            if home_here is None or home is None or (not quoted and re.search(r"[\s*?[]", home)):
                return None
            out.append(home)
            i += home_here.end()
        elif c == "`":
            return None
        else:
            out.append(c)
            bare.append(c if not quoted else " ")
            i += 1
    return None if _spells("".join(bare)) else "".join(out)


def _moved(folder: Folder, raw: str, verb: str = "cd") -> Folder:
    """Where `cd <raw>` from `folder` leads, or the reason the hook cannot tell."""
    cannot = f"review-before-pr: cannot tell which folder `{verb} {raw}` is, so not which branch the pull request is for."
    said = _path(raw)
    if said is None or said == "-":
        return cannot
    path = Path(said)
    if isinstance(folder, str) and not path.is_absolute():
        return folder
    # `..` is taken off the path as written, as cd does by default (-L), so one folder is one path.
    moved = Path(os.path.normpath(path if isinstance(folder, str) else folder / path))
    return moved if moved.is_dir() else cannot


class Call:
    """What one Bash call shares while it is read: its text, whether a branch was checked out so
    far, and whether each `gh pr create` is checked or only looked for (`find`, for code run from
    a string)."""

    def __init__(self, root: str, find: bool = False, mentions: bool | None = None) -> None:
        self.root = root
        self.mentions = _mentions(root) if mentions is None else mentions
        self.find = find
        self.checked_out = False
        self.pulls = 0   # the `gh pr create`s read so far that are not waived: where each opens matters


class Source:
    """Shell code being read, and the heredoc bodies in it, which the reading steps over at the
    newline before them."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.bodies: dict[int, int] = {}   # a newline's index -> where the bodies after it end

    def heredoc(self, i: int, delimiter: str, strip_tabs: bool) -> tuple[int, int]:
        """Where the body of a heredoc whose delimiter word ends at `i` begins and ends: on the line
        after it, or after the body of one earlier on the same line."""
        s = self.text
        newline = s.find("\n", i)
        if newline < 0:
            return len(s), len(s)
        start = line = self.bodies.get(newline, newline + 1)
        while line < len(s):
            end = s.find("\n", line)
            end = len(s) if end < 0 else end
            text = s[line:end]
            if (text.lstrip("\t") if strip_tabs else text) == delimiter:
                self.bodies[newline] = min(end + 1, len(s))
                return start, line
            line = end + 1
        self.bodies[newline] = len(s)
        return start, len(s)


class Shell:
    """One shell reading code: the folder it is in, the compound commands it is inside, and the
    simple command it is reading. Each `gh pr create` it reaches is checked when the command ends."""

    def __init__(self, call: Call, source: Source, folder: Folder, dirs: tuple[Folder, ...] = ()) -> None:
        self.call, self.source = call, source
        self.folder, self.dirs = folder, dirs   # dirs: pushd's stack
        self.frames = [Frame("top", self.place)]
        self.words: list[Word] = []
        self.redirects: list[Redirect] = []
        self.piped_in = False                   # the command being read reads a pipe
        self.after = ""                         # what a reserved word said of the next word
        self.last = ""                          # the last operator
        self.outer: Shell | None = None         # the shell whose eval runs this code

    @property
    def place(self) -> Place:
        """The folder and pushd's stack, which every subshell, pipeline and arm keeps or gives back together."""
        return self.folder, self.dirs

    @place.setter
    def place(self, place: Place) -> None:
        self.folder, self.dirs = place

    def subshell(self, source: Source | None = None) -> "Shell":
        """A shell that starts where this one is: a substitution's, or one that reads a string."""
        return Shell(self.call, source or self.source, self.folder, self.dirs)

    # Reading the text -------------------------------------------------------------------------

    def walk(self, i: int = 0, closer: str = "") -> int:
        """Read code from `i` to its end, or to the `)` that closes it when `closer` is `)` (a
        substitution's), and return where it stopped."""
        s = self.source.text
        while (i := _blank(s, i)) < len(s):
            if s[i] == "#":
                i = len(s) if (end := s.find("\n", i)) < 0 else end
            elif s[i] == ")":
                if self.closing_paren() and closer:
                    return i
                i += 1
            elif s.startswith("((", i) and (close := _arithmetic_close(s, i + 2)) is not None:
                self.expand(i + 2, close, "")
                i = close + 2
            else:
                i = self.token(i)
        self.finish()
        return len(s)

    def token(self, i: int) -> int:
        """Read the operator, redirection or word at `i`; return where it ends."""
        s = self.source.text
        if s.startswith(("<(", ">("), i):
            return self.word(i)
        if not s.startswith("&&", i) and (m := REDIRECT.match(s, i)):
            return self.redirect(m.group("op"), m.end())
        if m := OPERATOR.match(s, i):
            return self.operator(m.group(), m.end())
        return self.word(i)

    def read_word(self, i: int) -> tuple[Word, int]:
        """Read one word from `i`, piece by piece; each command substitution in it is read as code
        where it stands. A glob or a brace expansion outside its quotes makes it not literal."""
        s = self.source.text
        start, said, bare, literal = i, [], [], True
        while i < len(s):
            if s[i] == "(" and ASSIGNMENT.fullmatch(s[start:i]):   # name=(...): an array
                i = self.array(i + 1)
                return Word(s[start:i], "".join(said), False), i
            if s[i] in METACHARACTERS and not (i == start and s.startswith(("<(", ">("), i)):
                break
            bare.append(s[i] if s[i] not in "\\'\"$`<>" else " ")
            i, piece, plain = self.piece(i)
            said.append(piece)
            literal = literal and plain
        return Word(s[start:i], "".join(said), literal and not _spells("".join(bare))), i

    def piece(self, i: int) -> tuple[int, str, bool]:
        """One piece of a word at `i` (an escape, a quoted string, an expansion or a character):
        where it ends, what it says, and whether that is literal."""
        s = self.source.text
        if s[i] == "\\":
            return i + 2, s[i + 1:i + 2].replace("\n", ""), True
        if s[i] == "'" or s.startswith("$'", i):
            return _single_quoted(s, i)
        if s[i] == '"' or s.startswith('$"', i):
            end, said, literal = self.expand(i + 1 + (s[i] == "$"), len(s), '"')
            return end + 1, said, literal
        if s[i] in "$`<>":
            return self.dollar(i)
        return i + 1, s[i], True

    def dollar(self, i: int) -> tuple[int, str, bool]:
        """An expansion at `i`, read like a piece: a substitution or a parameter expansion is
        walked where it stands and is not literal; so is a variable."""
        s = self.source.text
        if s[i] == "`" or s.startswith(("$(", "${", "<(", ">("), i):
            end = self.expansion(i)
            return end, s[i:end], False
        if s[i] == "$" and i + 1 < len(s) and (s[i + 1].isalnum() or s[i + 1] in "_@*#?$!-"):
            return i + 1, "$", False
        return i + 1, s[i], True

    def expansion(self, i: int) -> int:
        """Walk the command substitution, process substitution, arithmetic or parameter expansion
        at `i`: its commands run where it stands, in a subshell. Return where it ends."""
        s = self.source.text
        if s[i] == "`":
            end = _backquote_end(s, i + 1)
            body = re.sub(r"\\([$`\\])", r"\1", s[i + 1:end])
            self.subshell(Source(body)).walk()
            return end + 1
        if s.startswith("${", i):
            k = i + 2
            while k < len(s) and s[k] != "}":
                k = self.piece(k)[0]
            return k + 1
        if s.startswith("$((", i) and (close := _arithmetic_close(s, i + 3)) is not None:
            self.expand(i + 3, close, "")
            return close + 2
        return self.subshell().walk(i + 2, closer=")") + 1

    def expand(self, i: int, end: int, quote: str) -> tuple[int, str, bool]:
        """Read text in which the shell expands `$` and backquotes: a double-quoted string to its
        closing `quote`, or a heredoc body or arithmetic to `end` (`quote` empty). Each command
        substitution in it is walked. Return where it stops, what it says, and whether that is
        literal."""
        s = self.source.text
        said, literal = [], True
        while i < end and (not quote or s[i] != quote):
            if s[i] == "\\" and i + 1 < end and s[i + 1] in '$`"\\\n':
                said.append(s[i + 1].replace("\n", ""))
                i += 2
            elif s[i] in "$`":
                i, piece, plain = self.dollar(i)
                said.append(piece)
                literal = literal and plain
            else:
                said.append(s[i])
                i += 1
        return min(i, len(s)), "".join(said), literal

    def array(self, i: int) -> int:
        """Read the words of an array assignment `name=(...)` from `i`, past its `(`, as words: none
        of them runs. Return where its `)` ends."""
        s = self.source.text
        while (i := _blank(s, i)) < len(s) and s[i] != ")":
            j = self.read_word(i)[1]
            i = j if j > i else i + 1
        return i + 1

    def redirect(self, op: str, i: int) -> int:
        """Read a redirection and its word. A heredoc's body is stepped over at its newline, and
        read for substitutions when its delimiter is not quoted: `cat <<EOF` with `$(gh pr create)`
        in it runs the command (the review of the follow-ups to the sweep before 0.21.0)."""
        target, i = self.read_word(_blank(self.source.text, i))
        if op in ("<<", "<<-"):
            start, end = self.source.heredoc(i, target.said, op == "<<-")
            if not any(c in target.raw for c in "'\"\\"):
                self.expand(start, end, "")
            body = self.source.text[start:end]
            target = Word(body, body)
        if self.frames[-1].phase not in NO_COMMANDS:
            self.redirects.append(Redirect(op, target))
        return i

    def word(self, i: int) -> int:
        """Read the word at `i` and add it to the command, or act on it where it is a reserved word,
        a `case` pattern or a `for` header. Return where it ends."""
        w, j = self.read_word(i)
        frame = self.frames[-1]
        after, self.after = self.after, ""
        if frame.phase in NO_COMMANDS:
            self.header(frame, w)
        elif self.words or self.redirects or not w.literal or not self.reserved(w.said, j, after):
            self.words.append(w)
        return max(j, i + 1)

    # The shell's grammar ----------------------------------------------------------------------

    def reserved(self, word: str, j: int, after: str) -> bool:
        """Act on a word at the start of a command that is a reserved word, or that the reserved
        word before it (`after`) said to drop; True when it is not the command's name."""
        if after == "name" or (after == "options" and word in ("-p", "--")):   # `function f`, `time -p`
            return True
        s, k = self.source.text, _blank(self.source.text, j)
        if after == "coproc" and s[k:k + 1] in ("(", "{"):        # the NAME of `coproc NAME { ...; }`
            return True
        if word in OPENS:
            self.open(*OPENS[word])
            return True
        if word in CLOSES:
            self.close(*CLOSES[word])
            return True
        if word in ("then", "elif", "else"):
            self.arm(word)
            return True
        self.after = {"function": "name", "time": "options", "coproc": "coproc"}.get(word, "")
        return bool(self.after) or word in ("!", "do")

    def arm(self, word: str) -> None:
        """`then`, `elif` or `else` in an `if`. Bash runs one arm, so each begins where the condition
        before it left the shell, not where the arm before it did: a `cd` in a `then` was carried
        into the `else` (CodeRabbit's review of #558)."""
        frame = self.frames[-1]
        if frame.kind != "if":
            return
        self.end_list(background=False)
        if word == "then":
            frame.entry = self.place
        else:
            frame.arms.append(self.place)
            frame.otherwise = word == "else"
            self.restart(frame, frame.entry)

    def restart(self, frame: Frame, place: Place) -> None:
        """A list in `frame` begins at `place`: an arm of an `if` or a `case`."""
        self.place = frame.list_start = frame.pipeline_start = frame.sure = place

    def header(self, frame: Frame, w: Word) -> None:
        """A word of a `case` before its commands (its subject, `in`, a pattern) or of a `for`
        header (its name and list): none of them runs."""
        if frame.phase == "header":
            if w.said == "do":
                # Its list is expanded once, before the first run, so a `gh pr create` there is not the
                # loop's (the CodeRabbit review of the 0.22.0 release branch).
                frame.phase, frame.pulls = "", self.call.pulls
        elif frame.phase == "subject":
            frame.phase = "in"
        elif frame.phase == "in":
            frame.phase = "pattern"
        elif w.said == "esac":
            self.close("case")

    def operator(self, op: str, end: int) -> int:
        """Act on an operator; return where reading goes on (past the heredoc bodies after a newline)."""
        if op == "\n":
            end = self.source.bodies.get(end - 1, end)
            if not self.words and not self.redirects and self.last in ("&&", "||", "|", "|&"):
                return end   # a line that goes on after `&&`, `||` or `|`
        frame = self.frames[-1]
        if frame.phase in NO_COMMANDS:
            return end   # `(`, `|` and newlines of a `case` pattern; `;` of a `for` header
        self.finish()
        self.last = op
        if op == "(":
            self.open("(")
        elif op in ("|", "|&"):
            self.pipe()
        elif op in ("&&", "||"):
            self.joined(either=op == "||")
        else:
            self.end_list(background=op == "&")
            if frame.kind == "case" and op in (";;", ";&", ";;&"):
                # An arm ends. The next begins where the `case` did; after `;&` or `;;&` it may
                # instead go on from where this one left the shell.
                frame.phase = "pattern"
                frame.arms.append(self.place)
                self.restart(frame, frame.entry if op == ";;" else _either([frame.entry, self.place]))
        return end

    def joined(self, either: bool) -> None:
        """`&&` or `||` (`either`) ends a pipeline. What follows `||` runs when what came before it
        failed, so a `cd` after the list's first command may not have run."""
        self.end_pipeline()
        frame = self.frames[-1]
        if either:
            frame.either = True
            if self.place != frame.sure:
                self.place = _either([self.place, frame.sure])

    def closing_paren(self) -> bool:
        """A `)`: the end of a `case` pattern, or of the subshell it closes. True when no `(` of
        this shell's is open, so it closes the shell itself (a substitution). A pattern's `)` read
        as a subshell's ended `(cd B; case x in x) :;; esac; gh pr create)` before the command,
        and the hook checked the wrong worktree (CodeRabbit, the review of the follow-ups to the
        sweep before 0.21.0)."""
        frame = self.frames[-1]
        if frame.phase == "pattern":
            frame.phase = ""
            return False
        self.finish()
        return not self.close("(")

    def open(self, kind: str, phase: str = "") -> None:
        """A compound command begins: `(`, `{`, `if`, a loop or `case`."""
        self.frames.append(Frame(kind, self.place, phase=phase, pulls=self.call.pulls))

    def close(self, *kinds: str) -> bool:
        """The innermost open compound command of one of `kinds` ends, with any left open inside
        it. A subshell's folder and stack end with it; a brace group's stay. After an `if` or a
        `case` the shell is where the arm that ran left it, which the hook cannot tell unless every
        way through leads to the same place; a `cd` in a loop may not have run. False when none is
        open."""
        for k in range(len(self.frames) - 1, 0, -1):
            if self.frames[k].kind in kinds:
                while len(self.frames) > k:
                    self.end_list(background=False)
                    frame = self.frames.pop()
                    if frame.kind == "(":
                        self.place = frame.saved
                    elif frame.kind in ("if", "case"):
                        self.place = _either([*frame.arms, self.place, *([] if frame.otherwise else [frame.entry])])
                    elif frame.kind != "{":
                        self.place = self.looped(frame)
                return True
        return False

    def looped(self, frame: Frame) -> Place:
        """Where a loop that ends leaves the shell: where its words ended, where it began (they may
        not have run), or where a `break` or `continue` left them. Each run after the first begins
        where the one before ended or a `continue` left it, and the hook reads the words once, from
        where the loop began: `for ...; do gh pr create; cd <worktree>; done` opened its second pull
        request from the worktree, unread (the CodeRabbit sweep before 0.22.0). So a loop that opens
        one and may begin a run somewhere else is stopped."""
        if self.call.pulls > frame.pulls and any(p != frame.saved for p in (self.place, *frame.left)):
            raise RefusedError(LOOPED)
        return _either([self.place, frame.saved, *frame.left])

    def pipe(self) -> None:
        """`|`: the command before it ran in a subshell of its own, so a `cd` or `pushd` in it is gone."""
        frame = self.frames[-1]
        frame.piped = True
        self.place = frame.pipeline_start
        self.piped_in = True

    def end_pipeline(self) -> None:
        """A pipeline ends. Its last command ran in a subshell in bash and in the shell itself in
        zsh, so a `cd` there leaves a folder the hook cannot tell."""
        frame = self.frames[-1]
        if frame.piped and self.place != frame.pipeline_start:
            self.place = _either([self.place, frame.pipeline_start], PIPED)
        if frame.pipelines == 0:
            frame.sure = self.place
        frame.pipelines += 1
        frame.piped = False
        frame.pipeline_start = self.place

    def end_list(self, background: bool) -> None:
        """A list ends, at `;`, a newline or `&`. A `cd` after its first command ran only if the
        commands before it succeeded, so after the list the folder cannot be told; one run in the
        background ran in a subshell."""
        self.end_pipeline()
        frame = self.frames[-1]
        if self.place != frame.sure:
            self.place = _either([self.place, frame.sure])
        if background:
            self.place = frame.list_start
        frame.list_start = frame.pipeline_start = frame.sure = self.place
        frame.pipelines, frame.either = 0, False

    # What a command does ----------------------------------------------------------------------

    def finish(self) -> None:
        """The simple command read so far ends: read what it does."""
        if not self.words and not self.redirects:
            return
        words, redirects, piped = self.words, self.redirects, self.piped_in
        self.words, self.redirects, self.piped_in = [], [], False
        run = unwrap(words)
        if run is not None:
            self.command(run, redirects, piped)

    def command(self, run: Run, redirects: list[Redirect], piped: bool, *, arguments: bool = True) -> None:
        """Read what one command does: a folder it moves to, a branch it checks out, a pull request
        it opens, and code it runs from a string, its input or its own arguments."""
        if run.name is None:
            self.unsure(f"`{run.word.raw}`")
            return
        if run.by and run.name in STARTS and self.call.mentions:
            raise RefusedError(_by(run))   # `xargs gh pr <<< create` opens one the words it is given do not show
        if set(run.wrappers) <= {"builtin", "command"}:
            self.move(run)
        if _checks_out(run):
            self.call.checked_out = True
        if run.name == "gh" and (options := self.pr_create(run.args)) is not None:
            self.opened(run, options)
        for form, code in self.fed(run, redirects, piped):
            if self.holds_create(code):
                raise RefusedError(f"review-before-pr: cannot tell what {form} runs: its code holds `gh pr create`, "
                                   "which the hook does not read there. Run `gh pr create` as a command of its own.")
        if arguments and run.name not in PRINTERS:
            self.arguments(run)

    def move(self, run: Run) -> None:
        """`cd`, `pushd` and `popd` move the shell. One after a `||` in its list may not have run,
        even for the commands joined to it by `&&`: in `true || cd /tmp && gh pr create` the pull
        request is opened where the call began."""
        before = self.place
        self.go(run)
        if self.frames[-1].either and self.place != before:
            self.place = _either([self.place, before])

    def go(self, run: Run) -> None:
        """Where `cd`, `pushd` or `popd` takes the shell; each folder is read from its word as
        written. `cd` alone goes home; `pushd` with no folder or with `+N` turns its stack, and
        `popd` with an option or `+N` takes from it, which the hook does not follow. `break` and
        `continue` say where a loop goes on from."""
        if run.name == "cd":
            given = next((w for w in run.args if w.said not in ("-L", "-P", "-e", "-@", "--")), None)
            self.folder = _moved(self.folder, given.raw if given else "~")
        elif run.name == "pushd":
            given = run.args[0] if run.args else Word("+0", "+0")
            if given.said.startswith(("+", "-")):
                self.place = (f"review-before-pr: cannot tell which folder `pushd {given.raw}` leads to, so not which "
                              "branch the pull request is for."), ()
            else:
                self.place = _moved(self.folder, given.raw, "pushd"), (*self.dirs, self.folder)
        elif run.name == "popd":
            self.place = (self.dirs[-1], self.dirs[:-1]) if self.dirs and not run.args else (
                ("review-before-pr: cannot tell which folder `popd` returns to, so not which branch the pull request "
                 "is for."), ())
        elif run.name in ("break", "continue"):
            self.leave(run)
        elif run.name == "eval":
            # eval runs its code in this shell: a `cd` in it moves this shell, and a `continue` goes on with the
            # loop around it, which the hook read in a shell of their own (the CodeRabbit review of the 0.22.0
            # release branch). Whether the code opens a pull request is read with other code run from a string.
            self.found(lambda finder: finder.walk(), Source(_joined(run.args).said), inside=True)

    def leave(self, run: Run, at: Place | None = None) -> None:
        """`break` or `continue`: the loop it is in goes on, or ends, from here (`at`), not from the
        end of its words. With a count (`break 2`) it may leave the loops around that one too; a
        subshell's loops are its own, and the loops around an eval are its code's."""
        at = self.place if at is None else at
        for frame in reversed(self.frames):
            if frame.kind == "(":
                return
            if frame.kind in ("loop", "for"):
                frame.left.append(at)
                if not run.args:
                    return
        if self.outer is not None:
            self.outer.leave(run, at)

    def unsure(self, what: str) -> None:
        """A command name, gh subcommand, `--head` or `--repo` that a variable or a substitution
        decides: the hook cannot tell what it is, which matters when the call mentions a pull request."""
        if self.call.mentions:
            raise RefusedError(f"review-before-pr: cannot tell what {what} runs: a variable or a substitution decides "
                               "it, and this command mentions `gh pr create`. Run `gh pr create` as written, in a "
                               "command of its own.")

    def pr_create(self, args: list[Word]) -> list[Word] | None:
        """The options of a `gh pr create` (or `gh pr new`, its alias), given the words after `gh`;
        None for another gh command."""
        options: list[Word] = []
        k = 0
        for names in (("pr",), ("create", "new")):
            while k < len(args) and args[k].said.startswith("-"):
                takes = 1 + (args[k].said in ("-R", "--repo"))
                options += args[k:k + takes]
                k += takes
            if k >= len(args):
                return None
            if not args[k].literal:
                self.unsure(f"`gh ... {args[k].raw}`")
                return None
            if args[k].said not in names:
                return None
            k += 1
        return options + args[k:]

    def fed(self, run: Run, redirects: list[Redirect], piped: bool) -> list[tuple[str, Word]]:
        """The code a command runs from strings or from its input, each with the form that runs it:
        eval's words, trap's string, `bash -c`'s string, what a shell reads from a here-string, a
        heredoc, a file or a pipe. A script file's own commands are not read."""
        if run.name == "eval":
            return [("`eval`", _joined(run.args))]
        if run.name == "trap":
            return [("`trap`", w) for w in run.args[:1] if not w.said.startswith("-")]
        if run.name not in SHELLS:
            return run.fed
        string, operand = _shell_operand(run.args)
        if string:
            return [(f"`{run.name} -c`", operand)] if operand else []
        if operand is not None:
            return []
        forms = {"<<<": f"`{run.name} <<<`", "<<": f"a heredoc fed to `{run.name}`",
                 "<<-": f"a heredoc fed to `{run.name}`", "<": f"a file fed to `{run.name}`"}
        code = [(forms[r.op], r.word if r.op != "<" else Word(r.word.raw, "", literal=False))
                for r in redirects if r.op in forms]
        return code + ([(f"input piped to `{run.name}`", Word("", "", literal=False))] if piped else [])

    def found(self, action: Callable[["Shell"], object], source: Source | None = None, inside: bool = False) -> bool:
        """Whether `action`, done by a shell that only looks, reaches a `gh pr create` or something
        it cannot tell. `inside`: the code runs in this shell (eval's), so where it leaves the shell
        is where this one is, and a `break` or `continue` in it is this shell's."""
        looked = Call(self.call.root, find=True, mentions=self.call.mentions)
        finder = Shell(looked, source or self.source, self.folder, self.dirs)
        if inside:
            finder.outer = self
        try:
            action(finder)
        except RefusedError:
            return True
        finally:
            # A branch that code run from a string checks out is checked out for the rest of the call: read
            # only for `gh pr create`, `bash -c 'git checkout x' && gh pr create` was checked against the
            # branch before it (the review before the push of #558; lesson pre-command-hook-reads-state-
            # the-command-changes).
            self.call.checked_out = self.call.checked_out or looked.checked_out
        if inside:
            finder.end_list(background=False)
            # Code that leaves a compound command open is a syntax error, and the shells part there: bash runs the
            # whole lines before the one it opens on, zsh none of the code. Read as if its words ran, `eval 'if true;
            # then cd ..'` moved the shell where neither shell does (the CodeRabbit review of the commits after
            # d6b8c96), so where such code leaves the shell is not told.
            self.place = finder.place if len(finder.frames) == 1 else (UNCLOSED, ())
        return False

    def holds_create(self, code: Word) -> bool:
        """Whether code a command runs from a string or its input holds a `gh pr create`. Code a
        variable or a substitution decides holds one when the call mentions one."""
        if not code.literal and self.call.mentions:
            return True
        return self.found(lambda finder: finder.walk(), Source(code.said))

    def arguments(self, run: Run) -> None:
        """A command that may run words of its own as a command (`find -exec`, parallel, a wrapper
        the hook does not know) and has a `gh pr create` among them: the hook cannot tell."""
        for k, w in enumerate(run.args):
            if _name(w) not in STARTS:
                continue
            rest = unwrap(run.args[k:])
            if rest and self.found(lambda finder, r=rest: finder.command(r, [], False, arguments=False)):
                raise RefusedError(f"review-before-pr: cannot tell whether `{run.word.said}` runs the `gh pr create` in "
                                   "its arguments, or with which words. Run `gh pr create` as a command of its own.")

    # Checking one pull request ----------------------------------------------------------------

    def opened(self, run: Run, options: list[Word]) -> None:
        """Return when one `gh pr create` may run; raise RefusedError when it must not."""
        # A waiver counts as written: `PR_REVIEW_WAIVED="$X"` with X unset gives the shell an empty value,
        # and the hook took the words `$X` for the waiver (the CodeRabbit sweep before 0.22.0).
        if any(w.literal and w.said.partition("=")[2].strip() for w in run.assigned if w.said.startswith("PR_REVIEW_WAIVED=")):
            return
        self.call.pulls += 1
        if self.call.find:
            raise RefusedError("found")
        if run.by:
            raise RefusedError(_by(run))
        folder = run.elsewhere or self.folder
        if isinstance(folder, str):
            raise RefusedError(folder)
        branch = self.branch_of(folder, _gh_flags(options))
        if branch is not None:
            check(folder, branch)

    def branch_of(self, folder: Path, flags: dict[str, Word]) -> list[str] | None:
        """The branch to ask the check about: [name] when `--head` names it, [] for the one checked
        out in `folder`, None for another repository's pull request. RefusedError when it cannot be told."""
        theirs, ours = repository(folder), repository(CHECK.parents[1])
        if theirs is None or theirs != ours:
            return None   # another repository, or none
        # Owner and name, however each is written: git@host:owner/name.git, https://host/owner/name,
        # owner/name, host/owner/name.
        origin = [p for p in re.split(r"[/:]", (git(folder, "remote", "get-url", "origin") or "").lower().removesuffix(".git")) if p][-2:]
        repo, head = flags.get("repo"), flags.get("head")
        if repo and not repo.literal:
            raise RefusedError(f"review-before-pr: cannot tell which repository `--repo {repo.raw}` names, so not "
                               "whether the pull request is this repository's.")
        if repo and len(origin) == 2 and repo.said.lower().removesuffix(".git").split("/")[-2:] != origin:
            return None   # a pull request in another repository
        if head:
            return [_head_branch(head, origin)]
        if self.call.checked_out or CHANGES_BRANCH.search(self.call.root):
            raise RefusedError("review-before-pr: a branch is checked out earlier in this command, so it cannot tell which "
                               "branch the pull request is for. Open it in a call of its own, or name the branch with --head.")
        return []


def _by(run: Run) -> str:
    """Why a command that xargs runs, adding words from its input, cannot be told."""
    return (f"review-before-pr: cannot tell which branch `{run.by}` opens a pull request for: it runs "
            f"`{run.word.said}` with words from its input. Run `gh pr create` as a command of its own.")


def _head_branch(head: Word, origin: list[str]) -> str:
    """The branch `--head` names; RefusedError when an expansion decides it or it is another owner's."""
    if not head.literal:
        raise RefusedError(f"review-before-pr: cannot tell which branch `--head {head.raw}` names: a variable or a "
                           "substitution decides it. Name the branch as written.")
    owner, _, name = head.said.rpartition(":")
    if owner and (len(origin) != 2 or owner.lower() != origin[0]):
        raise RefusedError(f"review-before-pr: cannot tell which branch `--head {owner}:{name}` is. The reviews on record are of "
                           "this repository's own branches, and that names another owner's.")
    return name


def check(folder: Path, branch: list[str]) -> None:
    """Run the review check for a branch in its folder; RefusedError when it does not pass."""
    try:
        done = subprocess.run(["bash", str(CHECK), "--check", *branch], cwd=folder, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise RefusedError(f"review-before-pr: the check did not run ({type(e).__name__}), so it cannot tell whether the branch was reviewed.") from e
    if done.returncode != 0:
        raise RefusedError(done.stderr or f"review-before-pr: the check exited {done.returncode} and said nothing.")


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
        "PULL REQUEST NOT OPENED (docs/DEVELOPING.md, \"Review before the PR\"). Where the review CLI is\n"
        f"  installed, run the review in that branch's folder first: bash {CHECK}\n"
        "  Fix what it finds in one push, then open the pull request. Without the CLI the review is optional\n"
        f"  (bash {CHECK} --check says which); where the hook says above that it cannot tell, open the\n"
        "  pull request in a call of its own.\n"
        "  A docs-only change says so in the command: PR_REVIEW_WAIVED=docs-only gh pr create ...\n"
        "  Any other waiver is the user's to give.\n")
    sys.exit(2)


def may_open(command: str) -> bool:
    """Whether a command could hold a `gh pr create` at all: `gh` once quotes and backslashes are
    off, or the words `pr` and `create` (a variable may hold gh). Any other command is let through
    unread."""
    return "gh" in _plain(command) or _mentions(command)


def main() -> None:
    """Read one PreToolUse payload from stdin and let the command through or stop it."""
    try:
        payload = json.load(sys.stdin)
        command = payload["tool_input"]["command"]
    except (ValueError, TypeError, KeyError):
        return
    if not isinstance(command, str) or not may_open(command):
        return
    start = Path(payload.get("cwd") or Path.cwd())
    try:
        Shell(Call(command), Source(command), start).walk()
    except RefusedError as why:
        stop(str(why))
    except Exception as e:  # noqa: BLE001 - a command this hook cannot read is one it cannot clear
        stop(f"review-before-pr: cannot tell what this command runs: the hook could not read it ({type(e).__name__}).")


if __name__ == "__main__":
    main()
