#!/usr/bin/env python3
"""Every decimal figure the docs publish beside a named receipt is one of that receipt's numbers.

Lesson n_6b65aa35593c: a figure is recomputed from what it came from, or it is already wrong. A figure
can go stale three ways: it is copied wrong, its receipt is replaced, or the receipt beside it is not
the one it came from. ci/check-diagram-figures.sh held only that a diagram naming an `ab-` receipt had
it committed. This holds the figures themselves (#415).

What it reads, as git holds it at HEAD (CLAUDE.md: audits read the repo, not the working tree): each
card of every committed diagram (docs/*.excalidraw; a card is the largest drawn rectangle holding a
text, since a card's figures and its receipt are separate elements), and each paragraph of DOCS. In a
card or paragraph that names a receipt (`<name>-YYYYMMDD-HHMM.json` or `.txt`, under evals/results/),
each decimal figure below 1 (0.294, 0.72) must be one of the receipt's numbers, rounded half up to the
figure's own decimals. A JSON receipt's per-row data (`rows`) is left out, so a summary figure is not
met by a stray row. A figure beside no receipt that holds it must be in PINNED with where it comes
from: those of 2026-12-06 are pinned, and a new one fails (decided with the maintainer). A dollar
amount ($0.85) is a price, and a version (0.8.9) is not a figure.

What it does not reach, said here so a clean run is not read as more: integer counts ("13 of 43"),
percentages (ci/check-diagram-figures.sh holds a diagram's to a receipt it names), figures of 1 or
more, and docs not in DOCS.

Exit 0: every figure held or pinned (FIGURES_RECEIPTED, with what it read). 1: a figure no receipt
beside it holds and no pin covers, a receipt named and not committed, or a pin for a figure that is no
longer there. 2: no commit to read, or a source in DOCS gave it no figure, so it did not run on what
it is meant to hold (lesson n_5ddb0776a863).
"""
from __future__ import annotations

if __name__ == "__main__":   # a crash is "did not run": exit 2, never 1 (ci/_ran.py)
    import _ran
    _ran.install()

import json
import re
import subprocess
import sys
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal

README, COSTS, GETTING_STARTED = "README.md", "docs/COSTS-AND-KNOBS.md", "docs/GETTING-STARTED.md"
DOCS = (README, COSTS, GETTING_STARTED, "docs/ARCHITECTURE.md")
# One pass, no backtracking; a full stop after the name ends its sentence, one before a word does not.
FILE_NAME = re.compile(r"(?<![\w.-])[A-Za-z0-9_.-]+\.(?:json|txt)(?![\w-]|\.\w)")
DATED = re.compile(r"-\d{8}-\d{4}\.(?:json|txt)$")
# A full stop then a digit continues a version (0.8.9); any other full stop ends the sentence (0.999.).
FIGURE = re.compile(r"(?<![\w.$])0\.\d+(?!\w|\.\d)")
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w|\.\d)")

# A figure beside no receipt that holds it, kept as it was on 2026-12-06 with where it comes from.
# Name the receipt beside a figure and its pin goes; a pin whose figure is gone fails, so this list
# only shrinks.
PINNED = {
    (README, "0.40"): "a setting the generated pipeline diagram draws (docs/render_pipeline_diagram.py), "
                           "not a measurement",
    (README, "0.429"): "REPORT §4bl, receipt lesson-finding-20261117-0441.json, not named in its paragraph",
    (README, "0.279"): "REPORT §4bl, receipt lesson-finding-20261117-0441.json, not named in its paragraph",
    (COSTS, "0.7"): "okl's release 0.7 (files installed before it), not a measurement",
    (COSTS, "0.8"): "REPORT §4q: the static model's load, per prompt",
    (COSTS, "0.5"): "REPORT §4t: a rerank check with the model loaded",
    (COSTS, "0.9"): "REPORT §4t: a process's first rerank call",
    (GETTING_STARTED, "0.2"): "REPORT §4az: 5 of 25 sessions",
    **{(GETTING_STARTED, f): "REPORT §4bj, receipt review-graded-20261116-0321.json, not named in its "
                                        "paragraph" for f in ("0.267", "0.023", "0.244", "0.25", "0.145")},
}


class NothingReadError(Exception):
    """A source the check is meant to hold gave it nothing: it did not run. `problems` holds what it found
    in the other sources, said beside the reason rather than lost until the empty one is fixed."""

    def __init__(self, reason: str, problems: list[str] | None = None) -> None:
        super().__init__(reason)
        self.problems = problems or []


def receipts(text: str) -> list[str]:
    """The receipts a text names: dated `<name>-YYYYMMDD-HHMM.json` or `.txt` file names, alone or under
    evals/results/."""
    return sorted({name for name in FILE_NAME.findall(text) if DATED.search(name)})


def numbers(obj: object) -> list[float]:
    """Every number in a receipt's JSON, its per-row data (`rows`) left out."""
    if isinstance(obj, dict):
        return [n for k, v in obj.items() if k != "rows" for n in numbers(v)]
    if isinstance(obj, list):
        return [n for v in obj for n in numbers(v)]
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return [float(obj)]
    return []


def receipt_numbers(name: str, text: str) -> list[float]:
    """A receipt's numbers: from its JSON, or every number in a text receipt. A JSON receipt that does not
    parse raises ValueError: read as text, its per-row data would count again, and a figure only a row
    holds passed (the review after writing)."""
    if name.endswith(".json"):
        return numbers(json.loads(text))
    return [float(x) for x in NUMBER.findall(text)]


def held(figure: str, values: list[float]) -> bool:
    """Whether one of `values`, rounded half up to the figure's decimals, is the figure."""
    want = Decimal(figure)
    step = Decimal(1).scaleb(want.as_tuple().exponent)
    return any(Decimal(repr(v)).quantize(step, rounding=ROUND_HALF_UP) == want for v in values)


def _inside(text: dict, box: dict) -> bool:
    return (box["x"] <= text["x"] and box["y"] <= text["y"]
            and text["x"] + text["width"] <= box["x"] + box["width"] + 1
            and text["y"] + text["height"] <= box["y"] + box["height"] + 1)


def cards(source: str) -> list[str]:
    """A diagram's text by card: the texts inside the largest rectangle holding each, one card each; a
    text in no rectangle is a card of its own."""
    elements = [e for e in json.loads(source).get("elements", []) if not e.get("isDeleted")]
    boxes = [e for e in elements if e.get("type") == "rectangle"]
    grouped: dict[str, list[str]] = {}
    for text in (e for e in elements if e.get("type") == "text"):
        holders = [b for b in boxes if _inside(text, b)]
        key = max(holders, key=lambda b: b["width"] * b["height"])["id"] if holders else text["id"]
        grouped.setdefault(key, []).append(text.get("text") or "")
    return ["\n".join(texts) for texts in grouped.values()]


def paragraphs(text: str) -> list[str]:
    """A doc's paragraphs: its text between blank lines (a list or a table is one)."""
    return [p for p in re.split(r"\n[ \t]*\n", text) if p.strip()]


def _part(path: str, part: str, read: Callable[[str], str | None], pinned: set[tuple[str, str]]) -> tuple[int, list[str]]:
    """One card or paragraph: how many figures it holds, and the problems with them. Records in `pinned`
    each pin it used."""
    figures = FIGURE.findall(part)
    names = receipts(part)
    problems, values = [], []
    for name in names:
        body = read(f"evals/results/{name}")
        if body is None:
            problems.append(f"{path}: names {name}, which is not committed under evals/results/")
            continue
        try:
            values += receipt_numbers(name, body)
        except ValueError as e:
            problems.append(f"{path}: names {name}, which is not valid JSON ({e}), so no figure beside it "
                            "can be checked")
    for figure in figures:
        if values and held(figure, values):
            continue
        if (path, figure) in PINNED:
            pinned.add((path, figure))
        elif names:
            problems.append(f"{path}: {figure} is not one of the numbers in {', '.join(names)} (rounded to its "
                            "decimals): correct it, or name the receipt it comes from")
        else:
            problems.append(f"{path}: {figure} names no receipt beside it: name the receipt it comes from")
    return len(figures), problems


def _sources(read: Callable[[str], str | None], diagrams: list[str]) -> list[tuple[str, list[str]]]:
    """Each diagram's cards and each doc's paragraphs. Raises NothingReadError for a doc in DOCS not committed."""
    out = []
    for path in [*diagrams, *DOCS]:
        text = read(path)
        if text is None:
            if path in DOCS:
                raise NothingReadError(f"{path} is not committed")
            continue
        out.append((path, cards(text) if path.endswith(".excalidraw") else paragraphs(text)))
    return out


def check(read: Callable[[str], str | None], diagrams: list[str]) -> tuple[list[str], dict[str, int]]:
    """The problems, and how many figures each source gave, for the diagrams named and DOCS, each read
    with `read` (a path to its text, or None where it is not committed). Raises NothingReadError where a
    source in DOCS is missing or gave no figure, or the diagrams gave none."""
    problems: list[str] = []
    counts: dict[str, int] = {}
    pinned: set[tuple[str, str]] = set()
    for path, parts in _sources(read, diagrams):
        counts[path] = 0
        for part in parts:
            n, found = _part(path, part, read, pinned)
            counts[path] += n
            problems += found
    problems += [f"{path}: {figure} is pinned and no longer appears without a receipt that holds it: remove "
                 "the pin" for path, figure in sorted(set(PINNED) - pinned)]
    empty = [path for path in DOCS if counts.get(path) == 0]
    if empty or not sum(counts.get(d, 0) for d in diagrams):
        raise NothingReadError("no figure was read in " + (", ".join(empty) if empty else "any diagram")
                               + ": the check did not run on what it is meant to hold", problems)
    return problems, counts


def _say(msg: str, *, err: bool = False) -> None:
    print(msg, file=sys.stderr if err else sys.stdout)


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def main() -> int:
    """Read HEAD, check, report; the exit code is the outcome (see the module's docstring)."""
    if _git("rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        _say("FIGURES NOT CHECKED: no commit to read here", err=True)
        return 2
    top = _git("rev-parse", "--show-toplevel").stdout.strip()
    # Listed from HEAD, as it is read: from the index, a diagram staged and not committed was listed and
    # then not found, and was passed over without a word.
    diagrams = [f for f in _git("-C", top, "ls-tree", "-r", "--name-only", "HEAD", "--", "docs").stdout.split()
                if f.endswith(".excalidraw")]

    def read(path: str) -> str | None:
        got = _git("-C", top, "show", f"HEAD:{path}")
        return got.stdout if got.returncode == 0 else None

    try:
        problems, counts = check(read, diagrams)
    except NothingReadError as e:
        for p in e.problems:            # on stderr: a run that did not run prints nothing on stdout
            _say(f"FAIL: {p}", err=True)
        _say(f"FIGURES NOT CHECKED: {e}", err=True)
        return 2
    for p in problems:
        _say(f"FAIL: {p}")
    if problems:
        return 1
    read_from = ", ".join(f"{path} {n}" for path, n in counts.items() if n)
    _say(f"FIGURES_RECEIPTED: {sum(counts.values())} figure(s) read ({read_from}); {len(PINNED)} pinned with "
         "no receipt beside them. Not read: integer counts, percentages, figures of 1 or more, docs not "
         "listed in ci/check-figures.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
