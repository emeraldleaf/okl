"""What an eval puts in front of a model, whole: the one place a harness fits a change, a file or a lesson to a
prompt (#572, lesson no-arbitrary-cap-on-decision-data).

Fifteen harnesses each cut their input at a number of their own, most in git's order, which is by path, so docs
and receipts came before `src/`. On 11 of §4bj's 43 graded tasks the 60,000-character cut hid every file holding
the defect (#533), and a figure read through it was low for the harness's reason and not the model's.

Here the code comes first (§4bo's order) and each file goes in whole while the prompt has room. A file there is
no room for is left out whole and named in the prompt, never cut partway. The room is the context claude -p gives
the model, measured, less space for the answer: one room a prompt's parts share, not a number chosen for cost or a
part's own share (`ROOM`, `room`, lesson check-room-set-by-context).

`VERSION` goes in every saved answer whose resume key does not already hold the whole prompt. A run never adds
answers read through this input to a file of answers read through another (`same_input`); those still score, as
what they are, and their receipt names the commit that made them.
tests/test_whole_input.py fails a harness that cuts its input anywhere else.
"""
from __future__ import annotations

import re
import statistics
import sys
from collections.abc import Iterable
from typing import Any

# 2: one room set by the measured context, where three rooms of 300,000, 160,000 and 120,000 characters were set by
# a guess at the context, the arms of one comparison shown one change (`shared`); and a .txt file in a docs folder
# ranks as prose.
VERSION = "code-first-one-room-2"
BEFORE = "not recorded: before evals/whole_input.py (#572), most cut"
# A prompt's room, in characters, from what claude -p reported for the models these evals call, measured 2026-12-20
# in six calls (evals/results/check-context-20261220.json): Sonnet 5.5 and Haiku 5.5 each have a 1,000,000-token
# context and up to 128,000 output tokens, and the two share one tokenizer; claude's own words before a prompt took
# 2,061 and 2,885 tokens; #413's code ran 2.11 (Go), 2.41 (Rust) and 2.70 (Python) characters a token. The rooms
# before assumed four characters a token and a 200,000-token context, both wrong. The room is the context less the
# longest answer and the larger overhead, at the fewest characters a token. Opus and Fable were not measured, nor
# characters a token on drawn files and data (JSON, SVG), which the room now admits whole. sandbox.ask returns the
# context each call's model reported and the tokens its prompt took; lesson_finding, uncapped_pick, stronger_model and
# pick_pages keep both in each row, and the first three's receipts count the calls that had less context than this
# (`context_of`).
CONTEXT_TOKENS, ANSWER_TOKENS, OVERHEAD_TOKENS, CHARS_PER_TOKEN = 1_000_000, 128_000, 2_885, 2.11
ROOM = int((CONTEXT_TOKENS - ANSWER_TOKENS - OVERHEAD_TOKENS) * CHARS_PER_TOKEN)      # 1,833,832

# What a path is, for the order alone: code a reviewer reads first, prose, then files nobody reads as a diff.
DRAWN = re.compile(r"(?:\.(?:svg|excalidraw|json|jsonl|txt|png|lock|csv|html)$)|(?:^evals/results/)|(?:^seed/)")
# A .txt file in a docs folder is prose: django writes its documentation that way, and it ranked with the receipts
# (REPORT §4bx). okl's history has none, and its own .txt files are receipts and data.
DOCS_TEXT = re.compile(r"(?:^|/)docs?/(?:[^/]+/)*[^/]+\.txt$")
CODE = re.compile(r"(?:^(?:src|tests|ci|hooks|gates|\.github|\.claude)/)|(?:\.(?:py|sh|toml|ya?ml|cfg)$)")
# Code in other languages, by extension or build file. CODE knew okl's own layout only, so in #413's public
# repositories tokio's .rs and prometheus's .go ranked as prose and git's path order decided what a cut left out: the
# check's files, in a room of their own then, dropped a commented file in 146 of 498 reviewed commits (REPORT §4bx).
# This rule alone left VERSION 1 as it was: of every path in okl's history only examples/dotnet-minimal-api's three
# .cs files rank higher (tests/test_whole_input.py holds that), and no stored eval input held a change to them when
# it came in (searched once, 2026-12-20).
LANGUAGE = re.compile(r"\.(?:rs|go|c|h|cc|cpp|cxx|hpp|hh|hxx|m|mm|java|kt|kts|scala|groovy|cs|fs|fsx|vb|swift|js|jsx|mjs"
                      r"|cjs|ts|tsx|mts|cts|rb|php|pl|pm|lua|dart|ex|exs|erl|hrl|hs|ml|mli|clj|cljs|zig|nim|jl|sql|ps1"
                      r"|bash|zsh|fish|proto|gradle|cmake|vue|svelte|pyi|pyx)$|(?:^|/)(?:Makefile|Dockerfile)$")
# A file's part of a diff starts at "diff --git ". Git quotes a path in that line, C-style, when it holds a quote, a
# backslash, a control character or a byte past ASCII; split at "diff --git a/", a quoted header joined its file to
# the one before (the CodeRabbit sweep before 0.24.0, #613).
FILE_START = re.compile(r"(?m)^(?=diff --git )")
QUOTED = r'"(?:[^"\\]|\\.)*"'
# Git quotes each side alone (a/old.py "b/new\"name.py"), and an unquoted side can hold " b/": a quoted new path is
# matched first, then the first " b/", then a header cut before its second path (the CodeRabbit review of #613's branch).
QUOTED_NEW = re.compile(rf"({QUOTED}|a/.*) ({QUOTED})")
SIDES = re.compile(rf"({QUOTED}|a/.*?) ({QUOTED}|b/.*)")
CUT_BEFORE_NEW = re.compile(rf"({QUOTED}|a/.*?)(?: (?:\"(?:b/.*)?|b)?)?")
# Where git's lines about a file (mode, rename, index) end and its text starts; and the line that says it is gone.
AFTER_HEAD = re.compile(r"(?m)^(?:@@ |--- |\+\+\+ |Binary files |GIT binary patch)")
DELETED = re.compile(r"(?m)^deleted file mode ")
# A rename's or copy's own lines name each path whole, with no a/ or b/, quoted as the header quotes it.
MOVED_FROM, MOVED_TO = re.compile(r"(?m)^(?:rename|copy) from (.+)$"), re.compile(r"(?m)^(?:rename|copy) to (.+)$")
ESCAPED = {"a": b"\a", "b": b"\b", "t": b"\t", "n": b"\n", "v": b"\v", "f": b"\f", "r": b"\r", '"': b'"', "\\": b"\\"}
COMMIT = re.compile(r"(?m)^(?=commit [0-9a-f]{7,40}\b)")


def rank(path: str) -> int:
    """0 for code, 1 for prose, 2 for drawn files, receipts and snapshots."""
    if DOCS_TEXT.search(path):
        return 1
    return 2 if DRAWN.search(path) else 0 if CODE.search(path) or LANGUAGE.search(path) else 1


def files_of(diff: str) -> list[tuple[str, str]]:
    """Each file's part of a diff with its path, in the diff's order. Together they are the diff."""
    return [(path_of(p), p) for p in FILE_START.split(diff) if p]


def paths_in(text: str, *, after: bool = False) -> list[str]:
    """The path of every file whose part of a diff starts in `text`: before the change, or `after` it."""
    return [path_of(p, after=after) for p in FILE_START.split(text) if p.startswith("diff --git ")]


def kept(diff: str) -> list[str]:
    """The files a diff changes and keeps, as the file system names them after the change: each file's path after
    it, from its header, unless git's lines before its text say it was deleted; in text with no git header, each
    +++ line's path (a deleted file's is /dev/null). Two readers took the text after "+++ b/" themselves and missed
    every path git quoted (found while fixing #613); a +++ line alone also misses a changed binary file and a
    rename with no edit, which have none (found with #614)."""
    out = set()
    for part in FILE_START.split(diff):
        if path := path_of(part, after=True):
            if not DELETED.search(AFTER_HEAD.split(part, maxsplit=1)[0]):
                out.add(path)
        else:
            names = (line[4:].rstrip("\t") for line in part.splitlines() if line.startswith("+++ "))
            out |= {side(name, "b/") for name in names if name != "/dev/null"}
    return sorted(out)


def path_of(part: str, *, after: bool = False) -> str:
    """The path a file's part of a diff changes: before the change, as git's header names it first, so a header cut
    partway still names its file; or `after` it, the path a reader of the changed code asks for. "" for text before
    any file's header.

    A rename or copy names each path on a line of its own, which settles what the header cannot: git does not quote
    a path for a space, so in `a/src/old b/name.py b/src/new.py` the old path may end at either " b/", and the split
    at the first gave `name.py b/src/new.py` as the new path (the CodeRabbit sweep before 0.24.1)."""
    line = part.split("\n", 1)[0]
    if not line.startswith("diff --git "):
        return ""
    if m := (MOVED_TO if after else MOVED_FROM).search(AFTER_HEAD.split(part, maxsplit=1)[0]):
        return side(m.group(1), "")
    return sides(line)[1 if after else 0]


def sides(header: str) -> tuple[str, str]:
    """A "diff --git" line's paths before and after the change, as the file system names them: git's quoting
    undone, spaces kept. A line cut inside its first path gives that much of it, and no path after."""
    pair = header[len("diff --git "):]
    same = (len(pair) - len("a/ b/")) // 2               # "a/<path> b/<path>": unless renamed, the path twice
    if pair == f"a/{pair[2:2 + same]} b/{pair[2:2 + same]}":
        return pair[2:2 + same], pair[2:2 + same]
    if m := QUOTED_NEW.fullmatch(pair) or SIDES.fullmatch(pair):
        return side(m.group(1), "a/"), side(m.group(2), "b/")
    if m := CUT_BEFORE_NEW.fullmatch(pair):
        return side(m.group(1), "a/"), ""
    return pair.removeprefix('"').removeprefix("a/"), ""     # cut inside a quoted first path


def side(name: str, prefix: str) -> str:
    """One path of a header, or of a ---/+++ line, without its a/ or b/, unquoted when git quoted it."""
    return (unquote(name[1:-1]) if name.startswith('"') else name).removeprefix(prefix)


def unquote(quoted: str) -> str:
    """A path git quoted, as text: its escapes undone, and its octal bytes read as UTF-8."""
    raw = bytearray()
    for m in re.finditer(r"\\([0-7]{3}|.)|([^\\]+)", quoted, re.S):
        if m.group(2) is not None:
            raw += m.group(2).encode()
        elif len(m.group(1)) == 3:
            raw.append(int(m.group(1), 8))
        else:
            raw += ESCAPED.get(m.group(1), m.group(1).encode())
    return raw.decode("utf-8", "replace")


def code_first(diff: str) -> str:
    """The same diff with code ahead of prose and drawn files last; git's order kept within each."""
    return "".join(part for _, part in sorted(files_of(diff), key=lambda f: rank(f[0])))


def fit(parts: list[tuple[str, str]], room: int) -> tuple[str, list[str]]:
    """The parts whole, in order, while each fits in what is left of `room`; and the names of those left out."""
    out, left, size = [], [], 0
    for path, text in parts:
        if size + len(text) > room:
            left.append(path)
            continue
        out.append(text)
        size += len(text)
    return "".join(out), left


def named(left: list[str]) -> str:
    """The line that tells the model what it was not shown; nothing when it was shown all of it."""
    return f"\n[left out for room, not shown: {', '.join(p or '(a part with no file name)' for p in left)}]\n" if left else ""


def change(diff: str, room: int) -> tuple[str, list[str]]:
    """A change as a prompt carries it, code first, every file whole while it fits, with those left out named in
    the text; and their paths, for the row."""
    text, left = fit(sorted(files_of(diff), key=lambda f: rank(f[0])), room)
    return text + named(left), left


def files(parts: list[tuple[str, str]], room: int) -> tuple[str, list[str]]:
    """Files' texts by path as a prompt carries them, in `change`'s order and by its rule; and the paths left out."""
    blocks = [(path, f"--- {path}\n{text}\n") for path, text in sorted(parts, key=lambda f: rank(f[0]))]
    text, left = fit(blocks, room)
    return text + named(left), left


def room(*rest: str) -> int:
    """What is left of ROOM for the parts a prompt fits, once its own words and every part it carries whole are
    counted: `rest` is the prompt with each fitted part empty. A change, the files after it and a lesson list share
    the one room this way, and no part has a room of its own (REPORT §4bx: a check's files, given 120,000 characters
    of their own, left out a commented file in 142 of #413's 498 reviewed commits). The line that names what a fit
    left out is not counted."""
    return max(ROOM - sum(map(len, rest)), 0)


def shared(rests: Iterable[str]) -> int:
    """The room a part has in every arm of one comparison: what the longest arm's prompt, with that part empty,
    leaves (`room`). Each arm fitted to its own room would show a shorter prompt more of the change, and the arms
    would differ in what they read as well as in the arm (a page of lessons against the whole list, a check of one
    lesson against a decoy's)."""
    return min(map(room, rests), default=ROOM)


def check(diff: str, after: list[tuple[str, str]], room: int) -> tuple[str, str, list[str], list[str]]:
    """A check's change and the files it touched as they are after it, sharing `room`: the change first, code first
    and every file whole while it fits, then the files after it, by the same rule, in what the change left. Each
    text names what it left out; then the paths each left out."""
    diff_text, diff_left = change(diff, room)
    files_text, files_left = files(after, room - len(diff_text))
    return diff_text, files_text, diff_left, files_left


def history(log: str, room: int) -> tuple[str, list[str]]:
    """`git log -p` as a prompt carries it: in time order, which the reader needs, every commit whole while it
    fits, with those left out named; and their names."""
    parts = [(p.split("\n", 1)[0], p) for p in COMMIT.split(log) if p]
    text, left = fit(parts, room)
    return text + named(left), left


def same_input(rows: Iterable[dict[str, Any]], where: object) -> None:
    """Refuse, exit 2 before any call, a run that has answers to add to `rows`, those saved in `where`, when any
    was read through another input: the file would hold two and say neither."""
    others = [i for i in read_through(rows) if i != VERSION]
    if others:
        print(f"refused: {where} holds answers read through another input ({'; '.join(others)}), and this run's is "
              f"{VERSION}. Move that file aside to ask again; its answers are left as they are.", file=sys.stderr)
        raise SystemExit(2)


def read_through(rows: Iterable[dict[str, Any]]) -> list[str]:
    """The inputs saved answers were read through, for a receipt."""
    return sorted({r.get("input") or BEFORE for r in rows})


def context_of(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """What the calls' own reports say of the room, for a receipt: the context each model said it had, how many
    calls said less than ROOM assumes, and the tokens their prompts took (longer prompts read worse: Chroma's
    Context Rot, 2025; NoLiMa, ICML 2025). The prompt's reader is the model that took the most input tokens: claude
    -p also runs a small model on a few hundred, whose context says nothing of the prompt's. A call whose reader
    reported no context, or a row from before sandbox.ask recorded these, is counted as reporting none, never as
    fitting (the push review of #626: a row with tokens and no context was counted nowhere)."""
    windows: dict[int, int] = {}
    tokens, below, unsaid = [], 0, 0
    for r in rows:
        used = {m: t for m, t in (r.get("input_tokens") or {}).items() if isinstance(t, int)}
        reader = max(used, key=used.__getitem__) if used else None
        window = (r.get("context_window") or {}).get(reader)
        if reader is not None:
            tokens.append(used[reader])
        if not isinstance(window, int):
            unsaid += 1
            continue
        windows[window] = windows.get(window, 0) + 1
        below += window < CONTEXT_TOKENS
    tokens.sort()
    return {"room_chars": ROOM, "context_assumed": CONTEXT_TOKENS, "windows_reported": dict(sorted(windows.items())),
            "calls_below_the_context_assumed": below, "calls_that_report_none": unsaid,
            "input_tokens": {"n": len(tokens), "median": round(statistics.median(tokens)),
                             "p90": tokens[int(0.9 * (len(tokens) - 1))], "max": tokens[-1]} if tokens else {"n": 0}}


def pieces(text: str, size: int) -> list[str]:
    """All of `text`, in pieces of at most `size` characters broken at a line's end where one allows: for an
    encoder, whose window is small and fixed, so that a long hunk is several texts and not its own start."""
    out = []
    while len(text) > size:
        end = text.rfind("\n", 1, size) + 1 or size
        out.append(text[:end])
        text = text[end:]
    return [*out, text] if text or not out else out
