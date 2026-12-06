"""`okl check --plan`: the planning contract (#546).

Before any code exists, the agent and the person write down what a feature will do, one mechanism per
line, in the branch's contract file. okl lists every lesson in scope ordered by the words each shares
with those mechanisms, and the agent picks the ones the feature could break and writes, for each, how
this feature could break it and the check that would show it held. The person approves the contract;
the review after writing (`okl check --change`) then checks those lessons first.

Why words and not meaning: on #497's 43 graded tasks, keyword search over a model's mechanism sentences
put the right lesson in the top ten on 13, against 9 for keyword search over the whole diff, while search
by meaning over the same sentences reached 8 (evals/results/mechanism-query-20261206-0121.json). This
module's own order, over mechanisms an agent wrote with a person, is not measured yet.
The order is a hint: a model picking from the whole list did better still (27 of 43, REPORT §4bl), so the
agent reads every lesson. okl calls no model.

The contract is a file under the main checkout's `.okl/`, which okl's own `.gitignore` keeps out of git:
lesson text never reaches a commit or a public pull request through it.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import core
from .store import Node

RRF_K = 60                                   # reciprocal rank fusion's constant, as #497 measured it
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
LESSON = re.compile(r"^\s*[-*]\s*\[([^\]\s]+)\]\s*(.*)$")
FIELD = re.compile(r"^\s+(?:[-*]\s*)?(break|check)\s*:\s*(.*)$", re.IGNORECASE)
SECTION = re.compile(r"^##\s+(.*?)\s*$")

PLAN_STEPS = (
    "The feature's mechanisms are listed below, from the contract file: what it will call and from where, "
    "what it will read and write (files, databases, environment, network, output), what it assumes, how it "
    "can fail and what it returns or prints then, what its tests will check, and what its docs will claim. "
    "If one is missing, add it to the file and run this command again: the order below comes from them.",
    "From the lessons below, pick every one this feature could break: the ones about something it will do. "
    "They are ordered by the words they share with the mechanisms, which is a hint and not a cut: a model "
    "picking from the whole list found more than any order did (REPORT §4bl, #497), so read every page "
    "before you pick. Read each one you pick in full (`okl show <id>`, the okl_get tool).",
    "For each lesson you keep, write under `## Lessons` in the contract file: its line as listed below, then "
    "an indented `break:` line saying how this feature could break it, concretely (a path, a call, an exit "
    "code), and a `check:` line naming the test or command that would show it held, where one exists.",
    "Show the contract to the person before any code is written: they confirm, drop or add lessons and edit "
    "the breaks. A decision made while planning that should outlive this feature is a lesson: record it "
    "(`okl record`), so it is not silently reversed later.",
    "Then write the code. The review after writing (`okl check --change`) reads this contract and checks "
    "each of its lessons first, against the break it names, then picks from the rest for what the plan did "
    "not foresee.",
)


def template(branch: str) -> str:
    """The contract file to start from: the sections `okl check --plan` and the review read."""
    return (f"# Contract: {branch}\n\n"
            "One sentence on what the feature is for.\n\n"
            "## Mechanisms\n\n"
            "- one sentence per mechanism: what it calls, reads and writes, assumes, how it fails, what it returns\n\n"
            "## Lessons\n\n"
            "- [lesson-id] the lesson's line, as okl check --plan lists it\n"
            "  break: how this feature could break it (a path, a call, an exit code)\n"
            "  check: the test or command that would show it held\n")


def branch(repo_dir: str) -> str | None:
    """The branch checked out in `repo_dir`, or None on a detached HEAD or outside git: a contract is
    kept per branch, so one with no branch has nowhere to be found by the review."""
    try:
        p = subprocess.run(["git", "-C", repo_dir, "symbolic-ref", "--quiet", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return (p.stdout.strip() or None) if p.returncode == 0 else None


def file_name(branch_name: str) -> str:
    """The contract's file name for a branch: percent-encoded, so `feature/a` and `feature-a` never share
    one and no branch name can climb out of the folder."""
    return quote(branch_name, safe="") + ".md"


def parse(text: str) -> dict[str, Any]:
    """A contract's mechanisms (each bullet under `## Mechanisms`) and lessons (each `- [id] line` under
    `## Lessons`, with its indented `break:` and `check:`). Anything else is the person's prose, kept in
    the file and not read. The template's placeholder lesson is not a lesson."""
    mechanisms: list[str] = []
    lessons: list[dict[str, str]] = []
    section = ""
    for line in text.splitlines():
        head = SECTION.match(line)
        if head:
            section = head[1].strip().lower()
            continue
        if section == "mechanisms":
            bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
            if bullet:
                mechanisms.append(bullet[1].strip())
            elif line.strip() and line[:1].isspace() and mechanisms:      # a bullet wrapped onto a new line
                mechanisms[-1] = f"{mechanisms[-1]} {line.strip()}"
            elif line.strip():
                mechanisms.append(line.strip())
        elif section == "lessons":
            got = LESSON.match(line)
            if got and got[1] != "lesson-id":
                lessons.append({"id": got[1], "title": got[2].strip(), "break": "", "check": ""})
                continue
            field = FIELD.match(line)
            if field and lessons:
                lessons[-1][field[1].lower()] = field[2].strip()
    return {"mechanisms": [m for m in mechanisms if not m.startswith("one sentence per mechanism")],
            "lessons": lessons}


# --- ordering by shared words, as #497 measured it ------------------------------------------------------
def words(text: str) -> list[str]:
    """Identifier-like words, lower-cased, with snake_case and camelCase parts as words too."""
    out = []
    for w in WORD.findall(text):
        out.append(w.lower())
        parts = [p for p in re.split(r"_|(?<=[a-z0-9])(?=[A-Z])", w) if len(p) > 2]
        if len(parts) > 1:
            out += [p.lower() for p in parts]
    return out


def lesson_text(n: Node) -> str:
    """What a lesson is searched by: its title, rule, symptom, fix, the words people use for it and the
    moments it applies in."""
    return "\n".join(x for x in (n.title, n.body, n.symptom, n.fix, n.aliases, n.triggers, n.tags) if x)


def _bm25(query: list[str], docs: dict[str, list[str]]) -> dict[str, float]:
    """BM25 with the query's words counted once each."""
    n = len(docs)
    avg = sum(len(d) for d in docs.values()) / max(n, 1)
    df = Counter(w for d in docs.values() for w in set(d))
    scores = {}
    for doc_id, d in docs.items():
        tf = Counter(d)
        s = 0.0
        for w in set(query) & tf.keys():
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / max(avg, 1)))
        scores[doc_id] = s
    return scores


def order(ids: list[str], text: dict[str, str], mechanisms: list[str]) -> list[str]:
    """`ids` by reciprocal rank fusion of each mechanism's BM25 ranking, ties in the given order."""
    place = {i: n for n, i in enumerate(ids)}
    docs = {i: words(text.get(i, "")) for i in ids}
    rrf = dict.fromkeys(ids, 0.0)
    for m in mechanisms:
        scores = _bm25(words(m), docs)
        for n, i in enumerate(sorted(ids, key=lambda i: (-scores[i], place[i])), 1):
            rrf[i] += 1 / (RRF_K + n)
    return sorted(ids, key=lambda i: (-rrf[i], place[i]))


# --- the plan as the agent reads it ---------------------------------------------------------------------
def fingerprint(result: dict[str, Any]) -> str:
    """What the plan's page breaks depend on: the lessons in their order and the mechanisms page 1 shows."""
    key = [[e["id"] for e in result.get("lessons") or []], result.get("mechanisms") or []]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:8]


def pages(result: dict[str, Any], command: str = "okl check --plan") -> list[str]:
    """`okl check --plan` for the agent: the steps, the mechanisms and every lesson in scope one line each,
    on pages of at most core.REVIEW_PAGE_CHARS, each arriving whole as one command's output (REPORT §4bk),
    page 1 naming the command for each further page."""
    lessons = result.get("lessons") or []
    mechanisms = result.get("mechanisms") or []
    head = (f"## OKL plan — {result.get('repo')} · branch {result.get('branch')} · {len(mechanisms)} mechanism(s), "
            f"{len(lessons)} lesson(s)")
    top = ["", "Before you write the code, agree with the person which lessons it must follow:",
           *[f"{i}. {step}" for i, step in enumerate(PLAN_STEPS, 1)], "",
           f"Contract file: {result.get('contract')}", "", "Mechanisms:", *[f"- {m}" for m in mechanisms], ""]
    body = ([f"### Every lesson in scope ({len(lessons)}), by the words it shares with the mechanisms",
             *[core._also_line(e) for e in lessons]] if lessons
            else ["> No lesson in this store applies to this repo, so there is nothing to plan against."])
    fp = fingerprint(result)
    cmd = lambda n: f"{command} --page {n} --of {fp}"  # noqa: E731

    def note(total: int) -> str:
        if total == 1:
            return f"This plan lists {len(lessons)} lesson(s), all on this page. Read all of it before you pick."
        more = (core._code(cmd(2)) if total == 2
                else f"{core._code(cmd(2))} through {core._code(cmd(total))}, one after another")
        return (f"This plan lists {len(lessons)} lesson(s) on {total} pages, each short enough to arrive whole. "
                f"This is page 1. Before you pick, run {more}, each as a command of its own, and read every page.")

    def foot(page: int, total: int) -> str:
        return (f"End of page {page} of {total}. Next: {core._code(cmd(page + 1))}." if page < total
                else f"End of page {total} of {total}: that is every lesson. Now pick, and write the contract.")

    size = lambda lines: sum(len(line) + 1 for line in lines)  # noqa: E731
    widest = 99_999
    first_cap = core.REVIEW_PAGE_CHARS - size([head, "", note(widest), *top, "", foot(widest - 1, widest)])
    rest_cap = core.REVIEW_PAGE_CHARS - size([f"{head} · page {widest} of {widest}", "", "",
                                              foot(widest - 1, widest)])
    packed = [p for p in core._packed(body, first_cap, rest_cap) if p] or [[]]
    total = len(packed)
    out = []
    for n, lines in enumerate(packed, 1):
        lead = [head, "", note(total), *top] if n == 1 else [f"{head} · page {n} of {total}, the lessons continued", ""]
        out.append("\n".join([*lead, *lines, "", foot(n, total)]) + "\n")
    return out


def page(result: dict[str, Any], number: int, command: str = "okl check --plan", of: str | None = None) -> str:
    """One page of `pages`. Raises core.ReviewPageError for a page it does not have, or when `of` names a
    fingerprint other than this plan's: the mechanisms or the lessons changed since page 1 was read."""
    if of is not None and of != fingerprint(result):
        raise core.ReviewPageError(f"the plan changed since page 1 (its mechanisms or its lessons differ); run "
                                   f"{core._code(command)} again and read every page it names")
    got = pages(result, command)
    if not 1 <= number <= len(got):
        raise core.ReviewPageError(f"page {number}: this plan has {len(got)} page{'s' if len(got) != 1 else ''}")
    return got[number - 1]


def for_review(contract: dict[str, Any], path: Path, listed: set[str]) -> dict[str, Any] | None:
    """The contract as the review after writing reads it: its lessons with their breaks, each marked
    whether this repo's lessons still hold it. None when it names no lesson: nothing to check first."""
    lessons = [{**e, "listed": e["id"] in listed} for e in contract["lessons"]]
    return {"path": str(path), "lessons": lessons} if lessons else None
