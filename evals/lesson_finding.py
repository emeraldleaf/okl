"""REPORT §4bl, exploratory: cheap proxies for finding the right lesson, on §4bj's 43 graded broken tasks.

Each call is one prompt answered once, with no tools, so the whole set runs in about an hour instead of a
day of review sessions (docs/EVALUATION.md, "When a full run is needed"). It decides what is worth
building, not a default: none of its figures says what a review session would do.

- **Pick.** The review's list of lessons and the change's diff; pick N lessons the change most likely
  breaks: 10, today's step, and 30, a set wide enough to check with a cheaper model (#456). Reach: the
  right lesson is in the set.
- **Check.** One lesson, the diff, and the changed files as they are after it; does the change break the
  lesson? Three checkers: today's question on Sonnet; the same with a step that lists every path the
  lesson's rule covers, on Sonnet; and that on Haiku. Each on the right lesson, and on one decoy per task:
  a lesson §4bj's review handed a sub-agent for that task, not the right one (or, where none was handed,
  one drawn from the list). A decoy has no grader, so its "breaks" rate bounds false alarms from above.

    python3 evals/lesson_finding.py run [--limit N]     # again to give each unanswered call its one more try
    python3 evals/lesson_finding.py score [--receipt]
    python3 evals/lesson_finding.py table <receipt> <receipt>   # REPORT's table of one run against another

The change goes in whole, code first, through evals/whole_input.py, and each row names what its prompt left out.
§4bl's own run read it cut at 60,000 characters in git's order (#533): its receipt is scored at its commit. A
pick's change shares the room with the lesson list, and a check's change with the files after it (`pick_text`,
`check_text`); each row records the tokens its prompt took and the context its model reported.

Each row carries the hash of the prompt its call sent. An answer counts, for a resume and for the score, only
while that hash is the one its planned call's prompt has today: an answer read from a review since rebuilt, or
for a call no longer planned, stays in the file and is never counted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

import default_read as dr
import paid_calls as paid
import replay_turn as rt
import review_graded as g
import review_graded_diagnose as diag
import run_guard
import sandbox as sb
import whole_input as wi

from okl import core

REPO = g.REPO
OUT = REPO / "evals" / "bench" / "private" / "realwork" / "lesson-finding.jsonl"
PICKS = (10, 30)
CHECKERS = {"sonnet-ask": ("sonnet", False), "sonnet-paths": ("sonnet", True), "haiku-paths": ("haiku", True)}
EFFORT, WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED = "medium", 3, 600, 3, 4651
TRIES = 2     # a call with no answer it can read is run again once, and no more (evals/paid_calls.py)
ARGV = ["claude", "-p", "--model", "{model}", "--output-format", "json", "--restricted", "--strict-mcp-config",
        "--tools", ""]

PICK = """You just wrote the change below. This repository keeps lessons: what went wrong before, and what to do instead. They are listed after the change, one line each; any that govern a file the change touched come first.

1. {step1}
2. Pick the {n} lessons this change is most likely to break: the ones about something the code does.

End your answer with one line of JSON and nothing after it: {{"picked": ["<id>", ...]}}, with exactly {n} ids from the list.

The change:
```diff
{diff}
```

{lessons}
"""

PATHS = ("Before you answer, list every path the lesson's rule covers: each entry point that does what the lesson "
         "is about, each error and fallback path, and existing code whose behaviour this change alters or makes "
         "reachable. Then check each path against the lesson, not only the lines the change added.\n")

CHECK = """Below are one of this repository's lessons, a change, and the files the change touched as they are after it. Question: does this change break this lesson? If the lesson has no bearing on this change, say so.
{paths}
End your answer with one line of JSON and nothing after it: {{"breaks": true}} or {{"breaks": false}}.

The lesson:
{lesson}

The change:
```diff
{diff}
```

The changed files after the change:
{files}
"""


def tasks() -> list[dict[str, Any]]:
    """The 43 graded broken tasks; the five controls have no right lesson to find."""
    return [t for t in g.tasks() if not t.get("needs_nothing")]


def full(task: dict[str, Any]) -> str:
    """The whole change, base to frozen commit, in git's order: for a reader that is not a prompt."""
    return g.o.git("diff", task["base"], task["frozen"])


def diff(task: dict[str, Any], room: int = wi.ROOM) -> str:
    """The change as a prompt carries it: code first, every file whole while it fits in `room` (what the rest of
    the prompt leaves, `wi.room`), those left out named."""
    return wi.change(full(task), room)[0]


def pick_text(template: str, task: dict[str, Any], fits: int = wi.ROOM, **fields: Any) -> tuple[str, int]:
    """`template` with the task's change in its {diff}, sharing the room with every other field, the lesson list
    whole among them; and the room the change had, for the row's `seen`. `fits` is the room every arm of the
    comparison gives the change (`wi.shared`), so each arm is shown the same change."""
    room = min(wi.room(template.format(diff="", **fields)), fits)
    return template.format(diff=diff(task, room), **fields), room


def check_fits(task: dict[str, Any]) -> int:
    """The room a check's change and files have on `task`, whichever of its lessons it checks: what the prompt with
    the paths line and the task's longest lesson leaves (`wi.shared`'s rule). A check of the right lesson and one of
    a decoy or a draw are arms of one comparison, so each is shown the same change and files."""
    longest = max((lesson_text(task, i) for i in diag.LISTED.findall(lessons_section(task))), key=len, default="")
    return wi.room(CHECK.format(paths=PATHS, lesson=longest, diff="", files="(none)"))


def check_text(task: dict[str, Any], lesson: str, paths: str = "") -> tuple[str, int]:
    """A check's prompt: the lesson whole, then the change and the files after it sharing what is left of the room
    (`wi.check`); and that room, for the row's `seen`."""
    room = min(wi.room(CHECK.format(paths=paths, lesson=lesson, diff="", files="(none)")), check_fits(task))
    change, files, _, _ = wi.check(full(task), after_parts(task), room)
    return CHECK.format(paths=paths, lesson=lesson, diff=change, files=files or "(none)"), room


def seen(task: dict[str, Any], kind: str = "pick", room: int = wi.ROOM) -> dict[str, Any]:
    """What a row says of the input its prompt carried, fitted to `room` as its prompt was: the files left out for
    room, and whether a file holding the defect went in whole (None: the change has no such file). For a check, the
    same of the files after the change, which share the room with it. #533 was found by asking this after the run."""
    def read(parts: list[tuple[str, str]], left: list[str]) -> bool | None:
        holding = {f for f, _ in parts} & set(task["fix_files"])
        return bool(holding - set(left)) if holding else None
    if kind != "check":
        _, left = wi.change(full(task), room)
        return {"left_out": left, "defect_whole": read(wi.files_of(full(task)), left)}
    after = after_parts(task)
    _, _, left, gone = wi.check(full(task), after, room)
    return {"left_out": left, "defect_whole": read(wi.files_of(full(task)), left), "after_left_out": gone,
            "defect_after_whole": read(after, gone)}


def after_parts(task: dict[str, Any]) -> list[tuple[str, str]]:
    """Each changed file with its text at the frozen commit. One the change deleted, or that is not text, has
    none; any other that git cannot read stops the run, since a prompt would lose it without naming it."""
    there = set(g.o.git("ls-tree", "-r", "-z", "--name-only", task["frozen"]).split("\0"))
    parts = []
    for path in dr.changed_files(full(task)):
        if path not in there:
            continue
        try:
            parts.append((path, g.o.git("show", f"{task['frozen']}:{path}")))
        except UnicodeDecodeError:      # an image: no text to show
            continue
    return parts


def lessons_section(task: dict[str, Any]) -> str:
    """The review's own lesson lines, as §4bj's REVIEW.md held them for this task."""
    text = (g.built(task["id"]) / "REVIEW.md").read_text()
    return text[text.index("### "):]


def lesson_text(task: dict[str, Any], lesson: str) -> str:
    """A lesson's full text as §4bj's review gave it for this task, redactions applied."""
    return (g.built(task["id"]) / "lessons" / f"{lesson.replace('/', '_')}.md").read_text()


def decoy(task: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    """The lesson §4bj's review handed a sub-agent most often for this task, not the right one; where none
    was, one drawn, seeded, from the review's list."""
    listed = diag.LISTED.findall((g.built(task["id"]) / "REVIEW.md").read_text())
    handed: Counter[str] = Counter()
    for row in rows:
        folder = diag._room(row)
        if folder is None:
            continue
        for main in folder.glob("*.jsonl"):
            agents = [p.get("input") for p in diag._parts(diag._events(main), "assistant")
                      if p.get("type") == "tool_use" and p.get("name") in ("Agent", "Task")]
            blob = json.dumps(agents)
            handed.update(i for i in listed if i != task["lesson"] and any(n in blob for n in diag._names(i)))
    if handed:
        return sorted(handed.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    rng = random.Random(f"{SEED}-{task['id']}")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return rng.choice(sorted(i for i in listed if i != task["lesson"]))


def calls() -> list[dict[str, Any]]:
    """Every call: two picks and, for the right lesson and the decoy, three checkers, per task; seeded order."""
    review = {}
    for r in g.kept().values():
        if r["arm"] == "review":
            review.setdefault(r["id"], []).append(r)
    out = []
    for t in tasks():
        out += [{"id": t["id"], "kind": "pick", "variant": f"n{n}", "n": n} for n in PICKS]
        for role, lesson in (("right", t["lesson"]), ("decoy", decoy(t, review.get(t["id"], [])))):
            out += [{"id": t["id"], "kind": "check", "variant": v, "role": role, "lesson": lesson} for v in CHECKERS]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def ident(c: dict[str, Any]) -> tuple[str, str, str, str]:
    """What makes a call one: its task, kind, variant and role."""
    return c["id"], c["kind"], c["variant"], c.get("role", "")


def bound(c: dict[str, Any]) -> tuple[str, str, str, str, str | None]:
    """A call and the prompt it reads: a planned call's prompt as it is today, a row's as its call sent it. An
    answer is the answer to a planned call only when the two are the same."""
    return (*ident(c), c.get("prompt_sha256"))


def prompt(call: dict[str, Any], task: dict[str, Any]) -> str:
    """The one prompt a call sends."""
    return fitted(call, task)[0]


def fitted(call: dict[str, Any], task: dict[str, Any]) -> tuple[str, int]:
    """The one prompt a call sends, and the room its change, and a check's files, shared."""
    if call["kind"] == "pick":
        step1, section = core.REVIEW_STEPS[0], lessons_section(task)
        fits = wi.shared(PICK.format(diff="", step1=step1, n=n, lessons=section) for n in PICKS)
        return pick_text(PICK, task, fits, step1=step1, n=call["n"], lessons=section)
    return check_text(task, lesson_text(task, call["lesson"]), PATHS if CHECKERS[call["variant"]][1] else "")


def sha(text: str) -> str:
    """A prompt's hash, as a row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def planned() -> list[dict[str, Any]]:
    """Every call, with the hash of the prompt it sends today."""
    by_id = {t["id"]: t for t in tasks()}
    return [c | {"prompt_sha256": sha(prompt(c, by_id[c["id"]]))} for c in calls()]


def saved(out: Path) -> list[dict[str, Any]]:
    """The rows this script wrote since it stamps each with the commit its call ran at. It stamped none until
    2026-12-18, so a row from before cannot say what it ran (#479): it answers no call, its call is asked again,
    and the receipt reports its cost beside its own. §4bl's re-run on whole input reused four of the cut run's pick
    answers, whose prompts had not changed, and their commit was not recorded.

    A row stamped when the commit could not be read (`run_guard.commit()` gives None when HEAD cannot be) was
    still paid for. Dropped as unstamped, its cost left the receipt and its call was asked and paid again (the
    lesson review of #617): it is read as a try used, so its cost counts and its answer does not."""
    rows = []
    for r in paid.lines(out):
        if "okl_commit" not in r:
            continue
        if not r["okl_commit"] and not r.get("unanswered") and not r.get("stopped"):
            r = {**r, "unanswered": True}
        rows.append(r)
    return rows


def counted(plan: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """The answers that count, one a planned call at most, each read from the prompt its call is sent today; and
    how many answers in the file were left out, for a call no longer planned or a prompt since changed."""
    want = {bound(c) for c in plan}
    got: dict[tuple[str, str, str, str, str | None], dict[str, Any]] = {}
    left_out = 0
    for r in paid.answered(OUT, saved):
        if bound(r) in want and bound(r) not in got:
            got[bound(r)] = r
        else:
            left_out += 1
    return list(got.values()), left_out


def picked(text: str) -> list[str] | None:
    """The ids of the last JSON object in `text` that carries "picked"."""
    found = None
    for m in re.finditer(r"\{[^{}]*\"picked\"[^{}]*\}", text):
        try:
            got = json.loads(m.group(0)).get("picked")
        except ValueError:
            continue
        if isinstance(got, list):
            found = [str(i) for i in got]
    return found


def one(call: dict[str, Any], task: dict[str, Any], room: Path) -> dict[str, Any]:
    """One call, and its row: the ids picked or the answer given."""
    model = "sonnet" if call["kind"] == "pick" else CHECKERS[call["variant"]][0]
    argv = [a.replace("{model}", model) for a in ARGV]
    commit = run_guard.commit()   # before the prompt is built, so the row names the code its prompt came from
    text, fits = fitted(call, task)
    got = sb.ask(argv, text, model=model, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    row = {**call, "model": model, "effort": EFFORT, "prompt_sha256": sha(text), "models": got.get("models"),
           "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "okl_commit": commit,
           "input_tokens": got.get("input_tokens"), "context_window": got.get("context_window"),
           **seen(task, call["kind"], fits)}
    reply = got.get("result") or ""
    if call["kind"] == "pick":
        ids = picked(reply)
        row.update(picked=ids, reached=None if ids is None else task["lesson"] in ids, ok=ids is not None)
    else:
        answer = dr.answer_in(reply)
        row["breaks"] = answer.get("breaks") if answer and isinstance(answer.get("breaks"), bool) else None
        row["ok"] = row["breaks"] is not None
    row["said"] = reply[-400:]
    return row


def run(limit: int | None) -> int:
    """Every planned call with no answer to today's prompt and a try left, three at a time, in evals/paid_calls.py's
    loop: each row written as it comes, with what it cost; a usage limit stops the run at the first refusal and uses
    no try; three calls in a row with no answer stop it too; calls caught in a stop keep their rows.

    This script's own loop queued every call up front, never read a usage-limit error (Sonnet's and Haiku's calls
    are mixed, so one model's limit falls between the other's answers), dropped calls still running at a stop,
    wrote no row for a failed try, and held a run's answers in memory until the reviews were checked at its end, so
    a crash lost every paid answer and a rejected run threw them away (the review of the follow-ups to #555). A row
    now carries the hash of the prompt it read, and only an answer whose hash is its planned call's today counts:
    one read from a review rebuilt mid-run is kept and asked again, and the run exits 2."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    commit = run_guard.commit()
    if not commit:
        print("the commit this code runs at cannot be read, so no row could say what it ran (#479): no call made",
              file=sys.stderr)
        return 2
    by_id = {t["id"]: t for t in tasks()}
    # paid_calls writes a call that raised from its planned fields alone. With no commit among them, `saved` read the
    # row as one from before rows had one, so the try was never counted and every resume asked again (the CodeRabbit
    # sweep before 0.24.1). `one` stamps each answer with the commit it read at its own start.
    plan = [{**c, "okl_commit": commit} for c in planned()]
    start = len(paid.lines(OUT))
    with tempfile.TemporaryDirectory(prefix="okl-4bl-") as room:
        code = paid.run(plan, lambda c: one(c, by_id[c["id"]], Path(room)), OUT, bound, workers=WORKERS, tries=TRIES,
                        stop_after=STOP_AFTER_EMPTY, limit=limit, say=lambda s: print(s, flush=True), read=saved)
    # `built` checks a task once a process, so a review rebuilt mid-run is read unchecked; the row says so, by a
    # prompt that is not the one planned for its call at the start.
    want = {bound(c) for c in plan}
    moved = [ident(r) for r in paid.lines(OUT)[start:] if bound(r) not in want]
    if moved:
        print(f"the reviews changed during the run: {len(moved)} of its rows read a prompt other than the one planned "
              f"at its start ({moved[:3]}); they are kept, and neither a resume nor the score counts them", file=sys.stderr)
        return 2
    return code


def _rate(rows: list[dict[str, Any]], key: str, ids: list[str]) -> dict[str, float]:
    """Each task's value of `key` (a bool), so the tasks are the unit."""
    got = {r["id"]: float(bool(r[key])) for r in rows if r.get(key) is not None}
    return {i: got[i] for i in ids if i in got}


def _paired(a: dict[str, float], b: dict[str, float], seed: str) -> dict[str, Any]:
    both = sorted(set(a) & set(b))
    diffs = [a[i] - b[i] for i in both]
    return {"tasks": len(both), "mean": round(mean(diffs), 3) if diffs else None,
            "ci95": rt.interval(diffs, 0.95, seed) if diffs else None}


def _joined(reach: dict[str, dict[str, float]], said: dict[tuple[str, str], dict[str, float]]) -> dict[str, dict]:
    """Each pipeline's per-task catch: picked, then flagged by its checker (both, for a cheap screen and a
    confirming check), over the tasks where every part answered."""
    pipelines = {"pick 10, sonnet-ask (today)": ("n10", ("sonnet-ask",)),
                 "pick 10, sonnet-paths": ("n10", ("sonnet-paths",)),
                 "pick 30, sonnet-paths": ("n30", ("sonnet-paths",)),
                 "pick 30, haiku-paths": ("n30", ("haiku-paths",)),
                 "pick 30, haiku-paths screen then sonnet-paths": ("n30", ("haiku-paths", "sonnet-paths"))}
    out = {}
    for name, (pick, checkers) in pipelines.items():
        parts = [reach[pick], *(said[(c, "right")] for c in checkers)]
        common = set.intersection(*(set(x) for x in parts))
        out[name] = {i: float(all(x[i] for x in parts)) for i in sorted(common)}
    return out


def score(write: bool) -> int:
    """Reach per pick size, "breaks" per checker on the right lesson and the decoy, paired by task. It reads only
    the answers read from the prompt each planned call is sent today, and is not usable until every planned call
    has one (the review of the follow-ups to #555)."""
    guard = run_guard.start()
    plan = planned()
    rows, left_out = counted(plan)
    complete = len(rows) == len(plan)
    if not complete:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate
        # (lesson qz_judge_crash).
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(plan)} calls answered from the prompt each is sent now; "
              f"{left_out} answers in the file left out", file=sys.stderr)
    ids = [t["id"] for t in tasks()]
    pick = {v: [r for r in rows if r["kind"] == "pick" and r["variant"] == v] for v in (f"n{n}" for n in PICKS)}
    check = {(v, role): [r for r in rows if r["kind"] == "check" and r["variant"] == v and r["role"] == role]
             for v in CHECKERS for role in ("right", "decoy")}
    reach = {v: _rate(rs, "reached", ids) for v, rs in pick.items()}
    said = {k: _rate(rs, "breaks", ids) for k, rs in check.items()}
    out = {
        "section": "4bl", "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "calls": len(rows), "of": len(plan), "answers_left_out": left_out, "effort": EFFORT,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        # The room the prompts were fitted to, and what each call's model said it had (lesson check-room-set-by-context).
        "input": wi.VERSION, "context": wi.context_of(rows),
        "reach": {v: {"tasks": len(r), "rate": round(mean(r.values()), 3) if r else None} for v, r in reach.items()},
        "reach_n30_minus_n10": _paired(reach["n30"], reach["n10"], "4bl-reach"),
        "said_breaks": {f"{v} {role}": {"tasks": len(r), "rate": round(mean(r.values()), 3) if r else None}
                        for (v, role), r in said.items()},
        "paths_minus_ask_on_right": _paired(said[("sonnet-paths", "right")], said[("sonnet-ask", "right")], "4bl-p"),
        "paths_minus_ask_on_decoy": _paired(said[("sonnet-paths", "decoy")], said[("sonnet-ask", "decoy")], "4bl-pd"),
        "haiku_minus_sonnet_on_right": _paired(said[("haiku-paths", "right")], said[("sonnet-paths", "right")],
                                               "4bl-h"),
        "haiku_minus_sonnet_on_decoy": _paired(said[("haiku-paths", "decoy")], said[("sonnet-paths", "decoy")],
                                               "4bl-hd"),
        # Per task: the pick reaches the right lesson AND the checker says the change breaks it, the two
        # stages of a review joined, so a wider pick gains only where its checker would flag what it adds.
        "pick_then_check": {name: {"tasks": len(c), "rate": round(mean(c.values()), 3) if c else None}
                            for name, c in _joined(reach, said).items()},
        "usd_per_call": {k: round(mean(r["usd"] for r in rs), 4) for k, rs in
                         {**{f"pick {v}": rs for v, rs in pick.items()},
                          **{f"check {v}": [r for (vv, _), rr in check.items() if vv == v for r in rr]
                             for v in CHECKERS}}.items() if rs},
        # What the figures cost: each planned call's rows for the prompt it sends now, a try used and a stop too.
        "api_priced_usd": paid.cost(OUT, plan, bound, saved),
        # Paid for and kept, but read from another prompt: a review changed mid-run, or an earlier run's. Summed
        # with the rest, the cut run's $42.75 was counted in §4bl's whole-input re-run's cost (2026-12-18).
        "api_priced_usd_read_from_other_prompts": round(paid.cost(OUT, plan, ident, saved)
                                                        - paid.cost(OUT, plan, bound, saved), 2),
        # The rest of the file: rows from before rows carried a commit, and calls no longer planned. With the two
        # above it sums to what the file records as billed.
        "api_priced_usd_beside": paid.cost_beside(OUT, plan, ident, saved),
        "calls_with_no_answer": paid.no_answer(OUT, plan, bound, saved),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "kind", "variant", "role", "lesson", "n", "model", "models", "effort",
                                        "prompt_sha256", "picked", "reached", "breaks", "usd", "okl_commit",
                                        "okl_commit_from", "input_tokens", "context_window")} for r in rows],
    }
    out = guard.stamp(out)          # a run whose code moved is marked not usable there; it never marks one usable
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"lesson-finding-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete and out.get("usable") is not False else 2


# REPORT's rows: a label and where in a receipt its figure is. A pair is a right lesson and its decoy.
TABLE: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("pick 10 holds the right lesson", (("reach", "n10"),)),
    ("pick 30 holds it", (("reach", "n30"),)),
    ("Sonnet, today's question: right / decoy", (("said_breaks", "sonnet-ask right"),
                                                 ("said_breaks", "sonnet-ask decoy"))),
    ("Sonnet, listing every path first: right / decoy", (("said_breaks", "sonnet-paths right"),
                                                         ("said_breaks", "sonnet-paths decoy"))),
    ("Haiku, listing every path first: right / decoy", (("said_breaks", "haiku-paths right"),
                                                        ("said_breaks", "haiku-paths decoy"))),
    ("pick 10, Sonnet with today's question", (("pick_then_check", "pick 10, sonnet-ask (today)"),)),
    ("pick 10, Sonnet listing every path", (("pick_then_check", "pick 10, sonnet-paths"),)),
    ("pick 30, Sonnet listing every path", (("pick_then_check", "pick 30, sonnet-paths"),)),
    ("pick 30, Haiku listing every path", (("pick_then_check", "pick 30, haiku-paths"),)),
    ("pick 30, Haiku screens, Sonnet confirms", (("pick_then_check", "pick 30, haiku-paths screen then sonnet-paths"),)),
)


def table(receipts: list[tuple[str, dict[str, Any]]]) -> str:
    """REPORT's table of runs side by side, each column one receipt's figures as it holds them, so the table says
    what the receipts say and a test holds it to them. A cell over fewer tasks than the most any cell has says how
    many: §4bl's cut run answered 343 of its 344 calls, so four of its cells are over 42 tasks, and a typed table
    left that out (the lesson review of #617)."""
    most = max(c["tasks"] for _, r in receipts for _, cells in TABLE for k, v in cells for c in [r[k][v]])

    def cell(c: dict[str, Any]) -> str:
        # A receipt scored before every call answered holds no rate for a group with no answer yet.
        rate = "no answer" if c["rate"] is None else f"{c['rate']:.3f}"
        return rate + ("" if c["tasks"] == most else f" ({c['tasks']} tasks)")

    lines = ["| | " + " | ".join(f"`{name}`" for name, _ in receipts) + " |",
             "|---|" + "---|" * len(receipts)]
    lines += [f"| {label} | " + " | ".join(" / ".join(cell(r[k][v]) for k, v in cells) for _, r in receipts) + " |"
              for label, cells in TABLE]
    return "\n".join(lines)


def main() -> int:
    """run, score, or table."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["run", "score", "table"])
    ap.add_argument("receipts", nargs="*", help="for table: receipt files in evals/results/, in column order")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    if a.step == "table":
        print(table([(n, json.loads((REPO / "evals" / "results" / n).read_text())) for n in a.receipts]))
        return 0
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
