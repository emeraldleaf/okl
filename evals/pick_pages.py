"""REPORT §4bn, pre-registered, a pilot: does a pick made in pages find the right lesson more often? (#529)

The review after writing has one call pick ten lessons from every lesson in scope, one line each, and
that pick is where the review loses most (REPORT §4bk). Three papers find that an item a model handles
alone is handled worse when it shares a prompt (docs/RELATED-WORK.md, "Several tasks in one prompt").
This measures two things on §4bj's 43 graded broken tasks, with single prompts and no tools, as §4bl
did (docs/EVALUATION.md, "When a full run is needed"):

- **Pages.** The same list cut into four pages in its own order. One call a page picks at most five;
  one more call picks ten from what the pages picked. Against the whole list in one call, run again in
  the same sitting.
- **Effort.** The whole-list pick at high reasoning effort, against the same control at medium.

Reach is the outcome: the task's right lesson is among the ten. It decides whether a session test is
worth running, and none of its figures says what a review session would do.

    python3 evals/pick_pages.py power [--receipt]     # before any call: what 43 tasks can detect
    python3 evals/pick_pages.py run [--limit N]      # again to give each unanswered call its one more try
    python3 evals/pick_pages.py score [--receipt]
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

import lesson_finding as lf
import paid_calls as paid
import replay_turn as rt
import review_graded as g
import review_graded_diagnose as diag
import run_guard
import sandbox as sb
import whole_input as wi

from okl import core

REPO = g.REPO
OUT = REPO / "evals" / "bench" / "private" / "realwork" / "pick-pages.jsonl"
PAGES, PER_PAGE, FINAL_N = 4, 5, 10
MODEL, EFFORT, HIGH = "sonnet", "medium", "high"
WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED = 3, 900, 3, 4529
TRIES = 2     # a call with no pick it can read is run again once (REPORT §4bn), and no more
# The reading, fixed before any call (REPORT §4bn): the smallest gain worth acting on, the interval each
# of the two contrasts is read on so that the pair holds 95%, and how much of each arm must be complete.
BAR, LEVEL, MIN_SHARE = 0.15, 0.975, 0.9
# §4bl's receipt: the one earlier pair of picks on these tasks, ten against thirty, for the power step.
EARLIER = "lesson-finding-20261117-0441.json"
POWER_DRAWS, POWER_BOOT = 1000, 1000

PAGE = """You just wrote the change below. This repository keeps lessons: what went wrong before, and what to do instead. One page of them is listed after the change, one line each. It is page {page} of {pages}; the other pages are read separately.

1. {step1}
2. From this page, pick the lessons this change is most likely to break: the ones about something the code does. Pick at most {n}, and fewer or none when fewer on this page bear on the change.

End your answer with one line of JSON and nothing after it: {{"picked": ["<id>", ...]}}, with at most {n} ids from this page.

The change:
```diff
{diff}
```

{lessons}
"""

FINAL = """You just wrote the change below. This repository keeps lessons: what went wrong before, and what to do instead. The lessons listed after the change were picked from the whole list, a page at a time, as the ones this change is likeliest to break.

1. {step1}
2. Pick the {n} of them this change is most likely to break: the ones about something the code does.

End your answer with one line of JSON and nothing after it: {{"picked": ["<id>", ...]}}, with exactly {n} ids from the list.

The change:
```diff
{diff}
```

### Lessons picked from the pages ({count}), one line each
{lessons}
"""


# --- the list, cut into pages --------------------------------------------------------------------------

COUNT = re.compile(r"\((\d+)\)")

def entries(section: str) -> list[tuple[str, str]]:
    """Each lesson line of the review's list with the heading it stands under, in the list's order."""
    out, heading = [], ""
    for line in section.splitlines():
        if line.startswith("### "):
            heading = line
        elif line.startswith("- ["):
            out.append((heading, line))
    return out


def ids_in(text: str) -> list[str]:
    """The ids of the lesson lines in `text`, in order."""
    return diag.LISTED.findall(text)


def pages(section: str, count: int = PAGES) -> list[str]:
    """The list cut into `count` runs of lines in its own order, as near equal as they come, each under
    the headings its lines stood under. Every line lands on exactly one page. A heading's count is the
    whole list's, so on a page it says how many of them the page holds."""
    lines = entries(section)
    size, extra = divmod(len(lines), count)
    out, at = [], 0
    for p in range(count):
        mine = lines[at:at + size + (p < extra)]
        at += len(mine)
        text, heading = [], None
        for h, line in mine:
            if h != heading:
                here = sum(1 for other, _ in mine if other == h)
                text += ([""] if text else []) + [COUNT.sub(lambda m, here=here: f"({here} of {m.group(1)} on this page)", h, count=1)]
                heading = h
            text.append(line)
        out.append("\n".join(text))
    return out


def resolve(raw: object, allowed: list[str]) -> str | None:
    """A picked id as the list holds it: as written, or else the one id that ends in ':' and it, since a
    model echoing `seed:pack:key` back often drops the namespace. The rule ci/lesson-review.sh applies."""
    i = str(raw).strip().strip("[]`").strip()
    if i in allowed:
        return i
    tails = [k for k in allowed if k.endswith(":" + i)] if i else []
    return tails[0] if len(tails) == 1 else None


def kept(raw: list[str] | None, allowed: list[str], limit: int) -> list[str] | None:
    """The picks that name a lesson in `allowed`, each once, cut to `limit`; None where there was no pick.

    A reply that names ids and none of them a lesson it was shown is no pick either: {"picked":
    ["not-a-lesson-id"]} once kept nothing and was read as a choice of none, so the task recorded a miss and
    no retry (the CodeRabbit sweep before 0.21.0). An empty list is a choice of none, which a page's prompt
    allows, and stays an answer. The rule and code-order experiments read their picks here too."""
    if raw is None:
        return None
    out: list[str] = []
    for r in raw:
        i = resolve(r, allowed)
        if i is not None and i not in out:
            out.append(i)
    return out[:limit] if out or not raw else None


def candidates(section: str, page_picks: list[list[str] | None]) -> list[str]:
    """What the pages picked, in the list's own order. A page with no pick adds nothing."""
    chosen = {i for picks in page_picks for i in picks or []}
    return [i for i in ids_in(section) if i in chosen]


def lines_of(section: str, ids: list[str]) -> str:
    """The list's own lines for `ids`, in the list's order."""
    want = set(ids)
    return "\n".join(line for _, line in entries(section) if ids_in(line)[0] in want)


# --- the calls ---------------------------------------------------------------------------------------

def first_calls() -> list[dict[str, Any]]:
    """Per task: the whole list at medium and at high effort, and each page; seeded order. Each call names its
    input, so the row of a try used, which keeps only the call's own fields, says what it was read through."""
    out = []
    for t in lf.tasks():
        out += [{"id": t["id"], "variant": "whole", "effort": EFFORT, "input": wi.VERSION},
                {"id": t["id"], "variant": "whole-high", "effort": HIGH, "input": wi.VERSION}]
        out += [{"id": t["id"], "variant": f"page{p}", "effort": EFFORT, "page": p, "input": wi.VERSION}
                for p in range(1, PAGES + 1)]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def planned() -> int:
    """Every call the run can make: the first calls, and one last pick a task."""
    return len(first_calls()) + len(lf.tasks())


def _lines() -> list[dict[str, Any]]:
    return [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.exists() else []


def _named_nothing_shown(row: dict[str, Any]) -> bool:
    """A row written before `kept` read a reply naming no lesson it was shown as no pick: it holds ids and kept
    none. Read now as a try used, as the same reply is on a fresh call (CodeRabbit's review of #558). An empty
    reply, a choice of none, and the last pick a task makes with no call stay answers."""
    return not row.get("no_call") and bool(row.get("raw")) and row.get("picked") == []


def _on_settled_pages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`rows` without the last picks that do not stand on their pages as read now.

    A last pick is made once its task's pages are settled, from what they picked. A page row read now as a
    try used opens its page again, and a last pick made when that row was read as a choice of none was still
    counted as made, and kept after the page's one more try picked lessons it never saw (the CodeRabbit
    sweep before 0.22.0). A last pick, answered or a try used, counts only while its pages are settled and
    have picked what they had when it was made; one that does not is made again once they are."""
    answer = [not r.get("unanswered") and not r.get("stopped") for r in rows]
    used = Counter(ident(r) for r in rows if r.get("unanswered"))
    chosen: dict[str, set[str]] = {}
    made_from: dict[int, set[str]] = {}
    for n, r in enumerate(rows):
        if r["variant"] == "final":
            made_from[n] = set(chosen.get(r["id"], set()))
        elif answer[n] and r["variant"].startswith("page"):
            chosen.setdefault(r["id"], set()).update(r["picked"] or [])
    pages_answered = {ident(r) for n, r in enumerate(rows) if answer[n]}

    def stands(n: int, task: str) -> bool:
        settled = all((task, f"page{p}") in pages_answered or used[(task, f"page{p}")] >= TRIES for p in range(1, PAGES + 1))
        return settled and made_from[n] == chosen.get(task, set())
    return [r for n, r in enumerate(rows) if n not in made_from or stands(n, r["id"])]


def saved(out: Path) -> list[dict[str, Any]]:
    """The rows in `out` as this script reads them now: a row an earlier run wrote for a reply naming no lesson it
    was shown is a try used, and a last pick counts only on its pages as they now are. This script's scheduler,
    the shared runner and the score all read the rows here, so what one sends to be run another does not drop."""
    return _on_settled_pages([{**r, "unanswered": True} if _named_nothing_shown(r) else r for r in paid.lines(out)])


def read_rows() -> list[dict[str, Any]]:
    """Every answered call so far: not a try used, and not a call caught in a stop."""
    return paid.answered(OUT, saved)


def tries_used() -> Counter[tuple[str, str]]:
    """How many times each call came back with no pick it could read. `run` refuses a file holding any row read
    through another input, so these are this input's tries."""
    return Counter((r["id"], r["variant"]) for r in saved(OUT) if r.get("unanswered"))


def page_picks(task_id: str, rows: list[dict[str, Any]]) -> list[list[str] | None]:
    """Each page's kept picks for a task, None for a page with no answered call."""
    got = {r["variant"]: r["picked"] for r in rows if r["id"] == task_id and r["variant"].startswith("page")}
    return [got.get(f"page{p}") for p in range(1, PAGES + 1)]


def prompt(call: dict[str, Any], task: dict[str, Any], cands: list[str] | None = None) -> str:
    """The one prompt a call sends."""
    return fitted(call, task, cands)[0]


def fitted(call: dict[str, Any], task: dict[str, Any], cands: list[str] | None = None) -> tuple[str, int]:
    """The one prompt a call sends, and the room its change shared with the lessons it lists: the room the longest
    variant leaves (`wi.shared`), so a page, the final pick and the whole list are shown the same change. The final
    pick's list is bounded by the whole list, which holds its candidates."""
    section, step1 = lf.lessons_section(task), core.REVIEW_STEPS[0]
    fits = wi.shared([lf.PICK.format(diff="", step1=step1, n=FINAL_N, lessons=section),
                      FINAL.format(diff="", step1=step1, n=FINAL_N, count=len(ids_in(section)), lessons=section),
                      *(PAGE.format(diff="", step1=step1, n=PER_PAGE, page=k, pages=PAGES, lessons=p)
                        for k, p in enumerate(pages(section), 1))])
    if call["variant"].startswith("whole"):
        return lf.pick_text(lf.PICK, task, fits, step1=step1, n=FINAL_N, lessons=section)
    if call["variant"] == "final":
        return lf.pick_text(FINAL, task, fits, step1=step1, n=FINAL_N, count=len(cands or []),
                            lessons=lines_of(section, cands or []))
    return lf.pick_text(PAGE, task, fits, step1=step1, n=PER_PAGE, page=call["page"], pages=PAGES,
                        lessons=pages(section)[call["page"] - 1])


def one(call: dict[str, Any], task: dict[str, Any], room: Path, cands: list[str] | None = None) -> dict[str, Any]:
    """One call, and its row: what it picked, kept to the lessons it was shown."""
    section = lf.lessons_section(task)
    if call["variant"] == "final":
        allowed, limit = list(cands or []), FINAL_N
    elif call["variant"].startswith("whole"):
        allowed, limit = ids_in(section), FINAL_N
    else:
        allowed, limit = ids_in(pages(section)[call["page"] - 1]), PER_PAGE
    text, fits = fitted(call, task, cands)
    argv = [a.replace("{model}", MODEL) for a in lf.ARGV]
    got = sb.ask(argv, text, model=MODEL, effort=call["effort"], timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    raw = lf.picked(reply)
    picked = kept(raw, allowed, limit)
    return {**call, "okl_commit": run_guard.commit(), "input": wi.VERSION, **lf.seen(task, room=fits),
            "model": MODEL, "models": got.get("models"), "input_tokens": got.get("input_tokens"),
            "context_window": got.get("context_window"),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16], "shown": len(allowed),
            "right_shown": task["lesson"] in allowed, "raw": raw, "picked": picked, "ok": picked is not None,
            "exact": None if raw is None else task["lesson"] in raw[:limit],
            "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "said": reply[-400:]}


def skipped_final(task: dict[str, Any], cands: list[str]) -> dict[str, Any]:
    """The last pick where the pages named ten or fewer: all of them, with no call to make."""
    return {"id": task["id"], "variant": "final", "effort": EFFORT, "okl_commit": run_guard.commit(),
            "input": wi.VERSION, "model": None, "models": [], "prompt_sha256": None, "shown": len(cands), "right_shown": task["lesson"] in cands,
            "raw": None, "picked": cands, "exact": None, "usd": 0.0, "error": None, "said": "", "no_call": True}


def ident(call: dict[str, Any]) -> tuple[str, str]:
    """What makes a call one: its task and variant."""
    return call["id"], call["variant"]


def _batch(todo: list[tuple[dict[str, Any], list[str] | None]], by_id: dict[str, dict[str, Any]], room: Path) -> bool:
    """Run `todo` three at a time, appending each answered row; False when the run stopped.

    A call with no pick it can read is written as a try used, so that it gets one more and no more: the
    first version left that to how often `run` was started (CodeRabbit on #529). Three in a row look like
    a usage limit and not like three bad replies, and a call refused for the limit says so: either stops
    the run, and the calls in the stop use no try. The loop is evals/paid_calls.py's. This script's own
    copy cancelled the queue at a stop and returned, so a page call already running was paid for and its
    answer never written, and the next run paid for the page again (the CodeRabbit sweep before 0.21.0):
    a stop now keeps what running calls answer, and writes each call caught in it as `stopped`, with what
    it cost and no try used. The runner reads the saved rows as this script does (`saved`)."""
    cands_of = {ident(c): cands for c, cands in todo}
    return paid.run([c for c, _ in todo], lambda c: one(c, by_id[c["id"]], room, cands_of[ident(c)]), OUT, ident,
                    workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, say=lambda s: print(s, flush=True),
                    read=saved) == 0


def run(limit: int | None) -> int:
    """Every first call not yet answered that has a try left, then the last pick of each task whose pages
    are settled: answered, or out of tries and counted as no pick. A page out of tries is never run again,
    so a last pick is made once, from picks that can no longer change.

    It refuses, before any call, a file holding any row read through another input: an answer, a try used or a
    call caught in a stop. It looked at answers only, and only with calls to run, so another input's tries left
    a page with none under this one, and it was settled as no pick without a call (the CodeRabbit sweep before
    0.24.0, #613)."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    by_id = {t["id"]: t for t in lf.tasks()}
    for t in by_id.values():      # every lesson line reaches exactly one page, or the arm is not the list
        section = lf.lessons_section(t)
        if [i for p in pages(section) for i in ids_in(p)] != ids_in(section):
            print(f"{t['id']}: the pages do not hold the list", file=sys.stderr)
            return 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    wi.same_input(_lines(), OUT)
    done, used = {(r["id"], r["variant"]) for r in read_rows()}, tries_used()
    todo = [(c, None) for c in first_calls()
            if (c["id"], c["variant"]) not in done and used[(c["id"], c["variant"])] < TRIES][:limit]
    print(f"{len(todo)} first calls to run, of {len(first_calls())}", flush=True)
    with tempfile.TemporaryDirectory(prefix="okl-4bn-") as room:
        if todo and not _batch(todo, by_id, Path(room)):
            return 2
        if limit is not None:
            return 0
        rows, used = read_rows(), tries_used()
        done = {(r["id"], r["variant"]) for r in rows}
        last = []
        for t in by_id.values():
            picks = page_picks(t["id"], rows)
            open_pages = [p for p, got in enumerate(picks, 1) if got is None and used[(t["id"], f"page{p}")] < TRIES]
            if (t["id"], "final") in done or open_pages or used[(t["id"], "final")] >= TRIES:
                continue
            cands = candidates(lf.lessons_section(t), picks)
            if len(cands) <= FINAL_N:
                with OUT.open("a") as out:
                    out.write(json.dumps(skipped_final(t, cands)) + "\n")
            else:
                last.append(({"id": t["id"], "variant": "final", "effort": EFFORT, "input": wi.VERSION}, cands))
        print(f"{len(last)} last picks to run", flush=True)
        if last and not _batch(last, by_id, Path(room)):
            return 2
    return 0


# --- the reading ---------------------------------------------------------------------------------------

def reading(mean_gain: float | None, low: float | None, high: float | None) -> str:
    """One contrast's outcome on its interval, as §4bn fixed it."""
    if mean_gain is None or low is None or high is None:
        return "no reading"
    if low > 0 and mean_gain >= BAR:
        return "supported"
    if high < BAR:
        return "contradicted"
    return "inconclusive"


def reach(rows: list[dict[str, Any]], variant: str, ids: list[str], right: dict[str, str],
          fill: float | None) -> dict[str, float]:
    """Each task's reach in `variant`: 1.0 when its right lesson is among the kept picks. A task with no
    answered call counts as `fill`, or is left out when `fill` is None."""
    got = {r["id"]: float(right[r["id"]] in (r["picked"] or [])) for r in rows if r["variant"] == variant}
    return {i: got.get(i, fill) for i in ids if i in got or fill is not None}  # type: ignore[misc]


def contrast(a: dict[str, float], b: dict[str, float], seed: str) -> dict[str, Any]:
    """Treatment minus control, paired by task, with the interval from resampling tasks."""
    both = sorted(set(a) & set(b))
    diffs = [a[i] - b[i] for i in both]
    if not diffs:
        return {"tasks": 0, "mean": None, "interval": None, "reading": "no reading"}
    low, high = rt.interval(diffs, LEVEL, seed)
    gain = round(mean(diffs), 3)
    return {"tasks": len(both), "mean": gain, "interval": [low, high], "level": LEVEL,
            "gained": sum(d > 0 for d in diffs), "lost": sum(d < 0 for d in diffs), "reading": reading(gain, low, high)}


def earlier_rows() -> list[dict[str, Any]]:
    """§4bl's rows, from its receipt as the commit holds it: read from the working tree, bytes saved over the
    receipt and never committed were read as that run's (the review of the follow-ups to #555)."""
    return json.loads(run_guard.committed(REPO / "evals" / "results" / EARLIER, REPO))["rows"]


def earlier_ten() -> dict[str, bool]:
    """Per task, whether §4bl's pick of ten held the right lesson: the same prompt in an earlier sitting."""
    rows = earlier_rows()
    return {r["id"]: bool(r["reached"]) for r in rows
            if r["kind"] == "pick" and r["variant"] == "n10" and r.get("reached") is not None}


def beside(rows: list[dict[str, Any]], ids: list[str], right: dict[str, str], earlier: dict[str, bool]) -> dict[str, Any]:
    """Figures read after the result and not part of the reading (REPORT §4bn, "not pre-registered"): how
    each page did, how much the pages picked, and whether the same tasks are missed from run to run."""
    by = {(r["id"], r["variant"]): r for r in rows}
    hit = {v: {i: right[i] in (by[(i, v)]["picked"] or []) for i in ids if (i, v) in by} for v in ("whole", "whole-high", "final")}
    kept_by_page: dict[str, list[int]] = {}
    for i in ids:
        for p in range(1, PAGES + 1):
            row = by.get((i, f"page{p}"))
            if row and row["right_shown"]:
                got = kept_by_page.setdefault(str(p), [0, 0])
                got[0] += right[i] in (row["picked"] or [])
                got[1] += 1
    per_page = [len(r["picked"] or []) for r in rows if r["variant"].startswith("page")]
    common = [i for i in ids if i in earlier and all(i in hit[v] for v in hit)]
    runs = {i: int(earlier[i]) + int(hit["whole"][i]) + int(hit["whole-high"][i]) for i in common}
    never_whole = [i for i in common if runs[i] == 0]
    return {
        "right_lesson_kept_by_its_page": {p: {"kept": k, "of": n} for p, (k, n) in sorted(kept_by_page.items())},
        "picks_a_page": {"calls": len(per_page), "mean": round(mean(per_page), 2) if per_page else None,
                         "picked_five": sum(n == PER_PAGE for n in per_page), "picked_none": sum(n == 0 for n in per_page)},
        "ids_written_and_not_kept": sum(len(r["raw"] or []) - len(r["picked"] or []) for r in rows if not r.get("no_call")),
        "tasks_that_differ": {"high_and_medium": sum(hit["whole"][i] != hit["whole-high"][i] for i in common),
                              "pages_and_whole": sum(hit["whole"][i] != hit["final"][i] for i in common)},
        # Three whole-list picks of ten: §4bl's sitting, and this one's at medium and at high effort.
        "whole_list_picks": {"from": EARLIER, "tasks": len(common),
                             "right_lesson_in_all_three": sum(n == 3 for n in runs.values()),
                             "in_one_or_two": sum(n in (1, 2) for n in runs.values()),
                             "in_none": len(never_whole),
                             "of_those_in_none_found_by_the_pages": sum(hit["final"][i] for i in never_whole),
                             "found_by_no_arm": [i for i in never_whole if not hit["final"][i]]},
    }


def score(write: bool) -> int:
    """Reach per arm, the two contrasts with their readings, and where the pages lost the right lesson."""
    guard = run_guard.start()
    rows = read_rows()
    todo = lf.tasks()
    ids, right = [t["id"] for t in todo], {t["id"]: t["lesson"] for t in todo}
    answered = {v: {r["id"] for r in rows if r["variant"] == v} for v in ("whole", "whole-high", "final")}
    complete = {v: round(len(answered[v]) / len(ids), 3) for v in answered}
    # A missing call counts against the claim: the treatment's as a miss, the control's as a reach.
    whole_worst = reach(rows, "whole", ids, right, 1.0)
    contrasts = {
        "pages_minus_whole": contrast(reach(rows, "final", ids, right, 0.0), whole_worst, "4bn-pages"),
        "high_minus_medium": contrast(reach(rows, "whole-high", ids, right, 0.0), whole_worst, "4bn-effort"),
    }
    if min(complete.values()) < MIN_SHARE:
        for c in contrasts.values():
            c["reading"] = f"no reading: under {MIN_SHARE} of an arm answered"
    answered_only = {
        "pages_minus_whole": contrast(reach(rows, "final", ids, right, None), reach(rows, "whole", ids, right, None), "4bn-pages"),
        "high_minus_medium": contrast(reach(rows, "whole-high", ids, right, None), reach(rows, "whole", ids, right, None), "4bn-effort"),
    }
    stages = {"tasks": 0, "right_on_page": {}, "page_kept_it": 0, "among_candidates": 0, "in_final_ten": 0, "candidates": []}
    by = {(r["id"], r["variant"]): r for r in rows}
    for i in ids:
        final = by.get((i, "final"))
        if final is None:
            continue
        stages["tasks"] += 1
        pages_rows = [by.get((i, f"page{p}")) for p in range(1, PAGES + 1)]
        for p, row in enumerate(pages_rows, 1):
            if row and row["right_shown"]:
                stages["right_on_page"][str(p)] = stages["right_on_page"].get(str(p), 0) + 1
                stages["page_kept_it"] += right[i] in (row["picked"] or [])
        stages["among_candidates"] += bool(final["right_shown"])
        stages["in_final_ten"] += right[i] in (final["picked"] or [])
        stages["candidates"].append(final["shown"])
    kinds = {"whole": ["whole"], "whole-high": ["whole-high"], "page": [f"page{p}" for p in range(1, PAGES + 1)], "final": ["final"]}
    spent = {k: [r["usd"] for r in rows if r["variant"] in v and not r.get("no_call")] for k, v in kinds.items()}
    every_call = [*first_calls(), *({"id": t["id"], "variant": "final"} for t in lf.tasks())]
    out = {
        "section": "4bn", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "read_through": wi.read_through(rows),
        "rows_written": len(rows), "planned": planned(), "calls_made": sum(not r.get("no_call") for r in rows),
        "pages": PAGES, "per_page": PER_PAGE, "final_n": FINAL_N, "bar": BAR, "level": LEVEL,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        "complete": complete,
        "reach": {v: {"tasks": len(x), "rate": round(mean(x.values()), 3) if x else None}
                  for v, x in ((v, reach(rows, v, ids, right, None)) for v in ("whole", "whole-high", "final"))},
        "reach_exact_ids": {v: round(mean(float(bool(r["exact"])) for r in rows if r["variant"] == v), 3)
                            for v in ("whole", "whole-high") if any(r["variant"] == v for r in rows)},
        "contrasts": contrasts, "contrasts_answered_only": answered_only, "stages": stages,
        "beside_the_reading": beside(rows, ids, right, earlier_ten()),
        "usd_per_call": {k: round(mean(v), 4) for k, v in spent.items() if v},
        "usd_per_task": {"whole": round(mean(spent["whole"]), 4) if spent["whole"] else None,
                         "pages": round((sum(spent["page"]) + sum(spent["final"])) / max(1, stages["tasks"]), 4)},
        # Every row's cost: a try used and a call caught in a stop were paid for too, and summing the answered
        # rows alone left them out (the review of the follow-ups to #555).
        "api_priced_usd": paid.cost(OUT, every_call, ident),
        "api_priced_usd_beside": paid.cost_beside(OUT, every_call, ident),   # an earlier run's rows
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "variant", "effort", "page", "okl_commit", "model", "models", "prompt_sha256",
                                        "shown", "right_shown", "raw", "picked", "exact", "usd", "no_call")} for r in rows],
    }
    out = guard.stamp(out)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"pick-pages-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if min(complete.values()) >= MIN_SHARE else 2


# --- what 43 tasks can detect ----------------------------------------------------------------------------

def earlier_pairs() -> list[tuple[float, float]]:
    """Per task, §4bl's reach at ten and at thirty: the one earlier pair of picks on these tasks."""
    rows = earlier_rows()
    got: dict[str, dict[str, float]] = {}
    for r in rows:
        if r["kind"] == "pick" and r.get("reached") is not None:
            got.setdefault(r["id"], {})[r["variant"]] = float(r["reached"])
    return [(v["n10"], v["n30"]) for _, v in sorted(got.items()) if len(v) == 2]


def power(write: bool) -> int:
    """How often 43 tasks would read *supported* for a gain like §4bl's thirty over ten, and how often
    they would for no gain at all: tasks resampled from that receipt, each draw read as §4bn reads."""
    guard = run_guard.start()
    pairs = earlier_pairs()
    n = len(pairs)
    rng = random.Random(f"{SEED}-power")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose

    def supported(diffs: list[float]) -> bool:
        means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(POWER_BOOT))
        low, high = means[int((1 - LEVEL) / 2 * POWER_BOOT)], means[min(POWER_BOOT - 1, int((1 + LEVEL) / 2 * POWER_BOOT))]
        return reading(mean(diffs), low, high) == "supported"

    effect = [b - a for a, b in pairs]
    with_gain = sum(supported(rng.choices(effect, k=n)) for _ in range(POWER_DRAWS)) / POWER_DRAWS
    # No gain: the same tasks' run-to-run disagreement with its direction set by a coin, so the mean is zero.
    without = sum(supported([d * rng.choice((-1, 1)) for d in rng.choices(effect, k=n)])
                  for _ in range(POWER_DRAWS)) / POWER_DRAWS
    out = guard.stamp({
        "section": "4bn-power", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "from": EARLIER, "tasks": n,
        "earlier_gain": round(mean(effect), 3), "discordant_tasks": sum(d != 0 for d in effect),
        "bar": BAR, "level": LEVEL, "draws": POWER_DRAWS, "boot": POWER_BOOT,
        "power_for_a_gain_like_the_earlier_one": round(with_gain, 3), "supported_when_there_is_no_gain": round(without, 3),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    print(json.dumps(out, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"pick-pages-power-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0


def main() -> int:
    """power, run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["power", "run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    if a.step == "power":
        return power(a.receipt)
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
