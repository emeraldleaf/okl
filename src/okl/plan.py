"""`okl check --plan`: the planning contract (#546).

Before any code exists, the agent and the person write down what a feature will do, one mechanism per
line, in the branch's contract file. okl lists every lesson in scope ordered by the words each shares
with those mechanisms, and the agent picks the ones the feature could break and writes, for each, how
this feature could break it and the check that would show it held. The person approves the contract;
the review after writing (`okl check --change`) then checks those lessons first.

Why words and not meaning: on #497's 43 graded tasks, keyword search over a model's mechanism sentences
put the right lesson in the top ten on 14, against 8 for keyword search over the diff, while search by
meaning over the same sentences reached 10 (evals/results/mechanism-query-20261215-1315.json). This module's
own order, over mechanisms an agent wrote with a person, is not measured yet. The order is a hint: a model
picking ten from the whole list did better still (31 of 43, REPORT §4bt), so the agent reads every lesson.
okl calls no model.

The contract is a file under the main checkout's `.okl/`, which the `.gitignore` okl init writes there keeps
out of git, so its lesson text reaches no commit or public pull request. A repo set up by hand may have none:
`okl check --plan` asks git whether the contract is ignored and says so on page 1 when it is not.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import stat
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import core
from .gitenv import git_env
from .store import Node

RRF_K = 60                                   # reciprocal rank fusion's constant, as #497 measured it
NAME_CHARS = 120                             # the readable part of a contract's file name
LINE_CHARS = 2_000                           # one printed line at most; a longer one is cut with a note
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
LESSON = re.compile(r"^\s*(?:[-*]|\d+[.)])\s*\[([^\]\s]+)\]\s*(.*)$")
FIELD = re.compile(r"^\s+(?:[-*]\s*)?(break|check)\s*:\s*(.*)$", re.IGNORECASE)
SECTION = re.compile(r"^##\s+(.*?)\s*$")


class ContractError(Exception):
    """A contract okl will not read: one that is a link, or one the filesystem will not give it."""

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
    "Then write the code. When you review it (`okl check --change`, which the Stop hook asks for where the "
    "review after writing is on), the review reads this contract and checks each of its lessons first, "
    "against the break it names, then picks from the rest for what the plan did not foresee.",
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
    kept per branch, so one with no branch has nowhere to be found by the review. The full ref, not
    `--short`: with a tag of the same name, `--short` answers `heads/<name>`, and the contract was looked
    for under that. An answer that is not one `refs/heads/` line is no branch. A git that cannot run
    raises ContractError: an outage is not a detached HEAD."""
    try:
        p = subprocess.run(["git", "-C", repo_dir, "symbolic-ref", "--quiet", "HEAD"],
                           capture_output=True, text=True, timeout=30, env=git_env(repo_dir))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ContractError(f"git could not run to name the branch: {e}") from e
    ref = p.stdout.strip()
    if p.returncode != 0 or "\n" in ref or not ref.startswith("refs/heads/"):
        return None
    return ref.removeprefix("refs/heads/") or None


def file_name(branch_name: str) -> str:
    """The contract's file name for a branch: percent-encoded and cut to NAME_CHARS, then a hash of the
    exact name. So `feature/a` and `feature-a`, or `Feat-A` and `feat-a` where the filesystem ignores
    case, never share one; a branch of any length is a legal file name; and none climbs out of the folder."""
    return f"{quote(branch_name, safe='')[:NAME_CHARS]}-{hashlib.sha256(branch_name.encode()).hexdigest()[:10]}.md"


def read(where: Path, branch_name: str) -> tuple[Path, str | None]:
    """This branch's contract file and its text, or None for the text where there is none yet. Every
    reader goes through here, so the rules hold for all of them (lesson
    integrity-check-in-the-shared-reader): a contract that is a link, or one the filesystem will not give
    (a folder okl cannot open, a name it refuses), raises ContractError, never a traceback."""
    path = where / file_name(branch_name)
    try:
        if where.is_symlink():
            raise ContractError(f"{path} sits in a link; okl reads no contract through one")
        # lstat itself, not exists() or is_file(): from Python 3.14 those answer False for a file in a
        # folder okl cannot open, and the contract read as missing (CI on 3.14 and 3.15); lstat raises.
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return path, None
        if stat.S_ISLNK(mode):
            raise ContractError(f"{path} is a link; okl reads no contract through one")
        if not stat.S_ISREG(mode):       # a FIFO with no writer would hold the read, and both commands with it
            raise ContractError(f"{path} is not a regular file; okl reads a contract only from one")
        return path, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ContractError(f"{path} could not be read: {e}") from e


def ignored(path: Path) -> bool | None:
    """Whether git ignores the contract at `path`, asked of the checkout that holds it; None where git
    cannot say. A contract git does not ignore would be committed with its lessons' text."""
    try:
        p = subprocess.run(["git", "-C", str(path.parent.parent.parent), "check-ignore", "-q", "--", str(path)],
                           capture_output=True, timeout=30, env=git_env(path.parent.parent.parent))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(p.returncode)


def _mechanism_line(line: str, mechanisms: list[str]) -> None:
    """One line under `## Mechanisms`: a bullet is a mechanism, an indented line continues the last one."""
    bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
    if bullet:
        mechanisms.append(bullet[1].strip())
    elif line.strip() and line[:1].isspace() and mechanisms:      # a bullet wrapped onto a new line
        mechanisms[-1] = f"{mechanisms[-1]} {line.strip()}"
    elif line.strip():
        mechanisms.append(line.strip())


def _lesson_line(line: str, lessons: list[dict[str, str]], unread: list[str], last: str) -> str:
    """One non-empty line under `## Lessons`, and what it was: a lesson's line, its `break:` or `check:`,
    an indented continuation of the last of those, or a line nobody can read, kept in `unread`."""
    got, field = LESSON.match(line), FIELD.match(line)
    if got:
        if got[1] == "lesson-id":                 # the template's placeholder, and what follows it
            return "placeholder"
        lessons.append({"id": got[1], "title": got[2].strip(), "break": "", "check": ""})
        return "title"
    if last == "placeholder":
        return last
    if field and lessons:
        lessons[-1][field[1].lower()] = field[2].strip()
        return field[1].lower()
    if line[:1].isspace() and lessons and last in ("title", "break", "check"):   # wrapped onto a new line
        lessons[-1][last] = f"{lessons[-1][last]} {line.strip()}".strip()
        return last
    unread.append(line.strip())
    return ""


def parse(text: str) -> dict[str, Any]:
    """A contract's mechanisms (each bullet under `## Mechanisms`) and lessons (each `- [id] line` under
    `## Lessons`, with its indented `break:` and `check:`; an indented line after one continues it).
    `## Mechanism` and `## Lesson` count too. Every other non-empty line under Lessons is returned in
    `unread`, so a contract the parser cannot follow is said, never taken for one with no lessons; prose
    elsewhere is the person's and not read. The template's placeholders are neither."""
    mechanisms: list[str] = []
    lessons: list[dict[str, str]] = []
    unread: list[str] = []
    section, last = "", ""
    for line in text.splitlines():
        head = SECTION.match(line)
        if head:
            section, last = head[1].strip().lower().removesuffix("s"), ""
        elif section == "mechanism":
            _mechanism_line(line, mechanisms)
        elif section == "lesson" and line.strip():
            last = _lesson_line(line, lessons, unread, last)
    return {"mechanisms": [m for m in mechanisms if not m.startswith("one sentence per mechanism")],
            "lessons": lessons, "unread": unread}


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
def _cut(text: str, limit: int = LINE_CHARS) -> str:
    """`text` cut at `limit` characters with a note: one line longer than a page would arrive as a preview."""
    return text if len(text) <= limit else text[:limit].rstrip() + " … (cut here: the rest is in the contract file)"


def _top(result: dict[str, Any]) -> list[str]:
    """Page 1's fixed part: the steps, where the contract is, and whether git keeps it out of commits."""
    top = ["", "Before you write the code, agree with the person which lessons it must follow:",
           *[f"{i}. {step}" for i, step in enumerate(PLAN_STEPS, 1)], "", f"Contract file: {result.get('contract')}"]
    if result.get("ignored") is False:
        top.append("> WARNING: git does not ignore this file here, so `git add` would commit the contract with its "
                   "lessons' text. Add `.okl/` to `.gitignore` (okl init writes `.okl/.gitignore`) before you "
                   "commit.")
    return [*top, ""]


def _body(result: dict[str, Any]) -> list[str]:
    """Everything else, in pages: what the contract holds so far, the mechanisms and every lesson. A line
    longer than LINE_CHARS is cut with a note, so no page outgrows its cap."""
    planned = result.get("planned") or []
    unread = result.get("unread") or []
    mechanisms = result.get("mechanisms") or []
    lessons = result.get("lessons") or []
    body = [_cut(f"The contract so far: {len(planned)} lesson(s)"
                 + (": " + ", ".join(e["id"] for e in planned) if planned else ", none yet"))]
    ids = {e["id"] for e in lessons}
    short = [f"{e['id']} → {resolve(e['id'], ids)[0] or 'no single lesson'}" for e in planned if e["id"] not in ids]
    if short and lessons:
        body.append(_cut(f"> {len(short)} of them not written as a full id listed below: {'; '.join(short)}. Write "
                         "each lesson's full id: the person approves that lesson, and a short one could come to "
                         "mean another as lessons change."))
    if unread:
        body.append(_cut(f"> {len(unread)} line(s) under `## Lessons` were not read as a lesson, a `break:` or a "
                         f"`check:`, and the review will not see them: {' | '.join(unread)}"))
    body += ["", f"Mechanisms ({len(mechanisms)}):", *[_cut(f"- {m}") for m in mechanisms], ""]
    if not lessons:
        return [*body, "> No lesson in this store applies to this repo, so there is nothing to plan against."]
    return [*body, f"### Every lesson in scope ({len(lessons)}), by the words it shares with the mechanisms",
            *[_cut(core._also_line(e)) for e in lessons]]


def _head(result: dict[str, Any]) -> str:
    """The plan's first line."""
    return (f"## OKL plan — {result.get('repo')} · branch {result.get('branch')} · "
            f"{len(result.get('mechanisms') or [])} mechanism(s), {len(result.get('lessons') or [])} lesson(s)")


def fingerprint(result: dict[str, Any], command: str = "okl check --plan") -> str:
    """What the plan's page breaks depend on: every line it prints, its first line and the command each
    page names included, so a changed mechanism, lesson, contract, repo name or flag refuses a later page
    instead of cutting it elsewhere."""
    return hashlib.sha256(json.dumps([_head(result), command, _top(result), _body(result)]).encode()).hexdigest()[:8]


def pages(result: dict[str, Any], command: str = "okl check --plan") -> list[str]:
    """`okl check --plan` for the agent: the steps, then what the contract holds, the mechanisms and every
    lesson in scope one line each, on pages of at most core.REVIEW_PAGE_CHARS, each arriving whole as one
    command's output (REPORT §4bk), page 1 naming the command for each further page."""
    lessons = result.get("lessons") or []
    head = _head(result)
    top, body = _top(result), _body(result)
    fp = fingerprint(result, command)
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
    rest_cap = core.REVIEW_PAGE_CHARS - size([f"{head} · page {widest} of {widest}, the lessons continued", "", "",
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
    fingerprint other than this plan's: something it prints changed since page 1 was read."""
    if of is not None and of != fingerprint(result, command):
        raise core.ReviewPageError(f"the plan changed since page 1 (its contract, mechanisms or lessons differ); "
                                   f"run {core._code(command)} again and read every page it names")
    got = pages(result, command)
    if not 1 <= number <= len(got):
        raise core.ReviewPageError(f"page {number}: this plan has {len(got)} page{'s' if len(got) != 1 else ''}")
    return got[number - 1]


def resolve(written: str, ids: set[str]) -> tuple[str | None, int]:
    """The lesson id a contract line means, among `ids` only, and how many it could mean. A model writing
    the contract shortens `seed:python-canon:py_contract_tests` to `py_contract_tests` (lesson
    model-echoed-ids-get-shortened): the one id ending in `:<written>` is it. None with no match, or with
    more than one, which the review names instead of guessing."""
    if written in ids:
        return written, 1
    tail = [i for i in ids if i.endswith(":" + written)]
    return (tail[0] if len(tail) == 1 else None), len(tail)


def for_review(contract: dict[str, Any], path: Path, menu: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The contract as the review after writing reads it: its lessons with their breaks, each resolved to
    the lesson it means among this repo's (`menu`, by id) and carrying that lesson's live marks, so one
    retracted or stale since the plan is said so. None when it names no lesson: nothing to check first."""
    lessons = []
    for e in contract["lessons"]:
        found, matches = resolve(e["id"], set(menu))
        live = menu.get(found or "", {})
        lessons.append({**e, "id": found or e["id"], "listed": found is not None,
                        **({"written": e["id"]} if found and found != e["id"] else {}),
                        **({"matches": matches} if found is None and matches > 1 else {}),
                        **{k: live[k] for k in ("avoid", "stale") if live.get(k)}})
    return {"path": str(path), "lessons": lessons} if lessons else None
