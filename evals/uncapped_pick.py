"""REPORT §4bt, pre-registered proxy: does a pick with no set number reach the right lesson more often than the
pick of ten, and what would checking every lesson it keeps, or every lesson in scope, cost in calls and false
alarms? On §4bj's 43 graded broken tasks, single prompts with no tools, as §4bl.

Nothing is cut at a number chosen for cost (lesson no-arbitrary-cap-on-decision-data). Each prompt carries the
change code first (§4bo) and every file whole while the prompt has room; a file left out for room is named in
the prompt, and each task records whether a file holding its defect went in whole. The room is the model's,
not a choice made for cost: it is set so the change, the list of lessons and the answer fit Sonnet's context.

- **Pick.** `ten`, the review's step today (core.pick_step(10)), and `relevant`, the step with no set number
  (core.pick_step("relevant")). Reach: the right lesson is in the set. Size: how many lessons the set holds.
- **Check.** Sonnet with the path question, as the review asks it and as §4bl's sonnet-paths, on the right
  lesson; on four lessons drawn at random from the task's list; and on three drawn from the relevant pick's set.
  The right lesson's rate is what a review that checks every lesson would catch. A drawn lesson has no grader,
  so its "breaks" rate bounds false alarms from above; times the lessons a review checks, it is that review's
  false alarms.

    python3 evals/uncapped_pick.py run [--limit N]   # twice: the checks drawn from a relevant set need its pick
    python3 evals/uncapped_pick.py score [--receipt]

A row counts only while the hash of the prompt it read is its planned call's today (evals/lesson_finding.py).
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import random
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from typing import Any

import default_read as dr
import lesson_finding as lf
import lesson_rule as lr
import paid_calls as paid
import pick_order as po
import review_graded as g
import review_graded_diagnose as diag
import run_guard
import sandbox as sb
import stronger_model as sm
import whole_input as wi

from okl import core

REPO = g.REPO
OUT = REPO / "evals" / "bench" / "private" / "realwork" / "uncapped-pick.jsonl"
PICKS = {"ten": 10, "relevant": "relevant"}
HOW = {"ten": "with exactly 10 ids from the list", "relevant": "with every id you pick from the list, however many"}
RANDOM_N, IN_PICK_N = 4, 3
MODEL, EFFORT, WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED, TRIES = "sonnet", "medium", 3, 900, 3, 7193, 2
# The reading, fixed before any call (REPORT §4bt), on the 30 tasks whose prompt does not give the answer away
# (stronger_model.LEAKY, found by §4br's independent review), with intervals resampling changes and lessons, not
# tasks (lesson reading-rule-not-on-the-smallest-step). A review is *better* than ten when it gains at least BAR
# and both low ends are at least CLEAR; *no better* when both tops are under BAR; else *inconclusive*.
BAR, CLEAR = 0.15, 0.05
# What is proposed to the maintainer as a default, by a rule fixed now; the maintainer decides. A review in the
# session checks one lesson per fresh sub-agent, so its size is time; a false alarm is an edit nobody needed.
SESSION_MAX_ALARMS, SESSION_MAX_MEDIAN_CHECKS, PUSH_MAX_ALARMS = 3, 40, 5

PICK = """You just wrote the change below. This repository keeps lessons: what went wrong before, and what to do instead. They are listed after the change, one line each; any that govern a file the change touched come first.

1. {step1}
2. {step2}

End your answer with one line of JSON and nothing after it: {{"picked": ["<id>", ...]}}, {how}.

The change:
```diff
{diff}
```

{lessons}
"""


def tasks() -> list[dict[str, Any]]:
    """§4bj's 43 graded broken tasks, as §4bl reads them."""
    return lf.tasks()


@functools.cache
def _full(task_id: str) -> str:
    return po.full_diff(_by_id()[task_id])


@functools.cache
def _after(task_id: str) -> tuple[tuple[str, str], ...]:
    return tuple(lf.after_parts(_by_id()[task_id]))


def change(task_id: str, room: int) -> str:
    """The whole change, code first, every file whole while it fits in `room`; those left out named."""
    return wi.change(_full(task_id), room)[0]


def check_input(task_id: str, room: int) -> tuple[str, str]:
    """A check's change and the changed files after it, sharing `room` (whole_input's `check`); those left out named."""
    diff, files, _, _ = wi.check(_full(task_id), list(_after(task_id)), room)
    return diff, files or "(none)"


@functools.cache
def _by_id() -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in tasks()}


@functools.cache
def listed(task_id: str) -> tuple[str, ...]:
    """The ids on the task's list, as §4bj's review listed them."""
    return tuple(diag.LISTED.findall((g.built(task_id) / "REVIEW.md").read_text()))


def on_list(ids: list[str] | None, menu: tuple[str, ...]) -> tuple[list[str] | None, list[str]]:
    """A pick's lessons as the list writes them, each once, and the ids that fit none. An id is the listed one
    as written, or else the one listed id that ends in it after ':' or '_' (py_x for seed:pack:py_x, 1a2b for
    n_1a2b), since a model echoing ids back shortens them; one that fits none, or more than one, is named and
    left out, never guessed (lesson model-echoed-ids-get-shortened; ci/lesson-review.sh's resolve() does the
    same). In §4bt's run one pick named a lesson twice, in two forms, so its size read one too high."""
    if ids is None:
        return None, []
    kept: list[str] = []
    unknown: list[str] = []
    for i in ids:
        fits = [i] if i in menu else [m for m in menu if m.endswith((":" + i, "_" + i))]
        if len(fits) != 1:
            unknown.append(i)
        elif fits[0] not in kept:
            kept.append(fits[0])
    return kept, unknown


def defect_whole(call: dict[str, Any]) -> bool:
    """Whether a call's prompt holds all of some defect file's part of the change: a check's could leave out the
    file the lesson is about, where its change and files outgrow the room they share (lesson
    cut-diff-keeps-the-file-under-test)."""
    return po.whole(_by_id()[call["id"]], prompt(call))


def fits(call: dict[str, Any]) -> int:
    """The room a call's change, and a check's files, have: what the longest prompt of its kind on the task leaves
    with them empty (`wi.shared`), so the two picks are shown the same change, and every check, of the right lesson
    or a draw, the same change and files (`lf.check_fits`)."""
    task = _by_id()[call["id"]]
    if call["kind"] == "pick":
        return wi.shared(PICK.format(step1=core.REVIEW_STEPS[0], step2=core.pick_step(PICKS[v]), how=HOW[v], diff="",
                                     lessons=lf.lessons_section(task)) for v in PICKS)
    return min(wi.room(lf.CHECK.format(paths=lf.PATHS, lesson=lf.lesson_text(task, call["lesson"]), diff="", files="(none)")),
               lf.check_fits(task))


def prompt(call: dict[str, Any]) -> str:
    """The one prompt a call sends: the change, and a check's files, in the room `fits` gives them."""
    task, room = _by_id()[call["id"]], fits(call)
    if call["kind"] == "pick":
        return PICK.format(step1=core.REVIEW_STEPS[0], step2=core.pick_step(PICKS[call["variant"]]),
                           how=HOW[call["variant"]], diff=change(task["id"], room),
                           lessons=lf.lessons_section(task))
    diff, files = check_input(task["id"], room)
    return lf.CHECK.format(paths=lf.PATHS, lesson=lf.lesson_text(task, call["lesson"]), diff=diff, files=files)


def sha(text: str) -> str:
    """A prompt's hash, as a row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def ident(c: dict[str, Any]) -> tuple[str, ...]:
    """What makes a call one: its task, kind, variant, draw and lesson."""
    return c["id"], c["kind"], c["variant"], c.get("role", ""), c.get("lesson", "")


def bound(c: dict[str, Any]) -> tuple[Any, ...]:
    """A call and the prompt it reads; an answer is the answer to a planned call only when the two agree."""
    return (*ident(c), c.get("prompt_sha256"))


def drawn(task_id: str, k: int, pool: list[str], salt: str) -> list[str]:
    """`k` of `pool`, seeded per task and kind of draw, so a rerun draws the same."""
    rng = random.Random(f"{SEED}-{salt}-{task_id}")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    pool = sorted(set(pool))
    return rng.sample(pool, min(k, len(pool)))  # NOSONAR - seeded, reproducible on purpose


def relevant_sets(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Each task's relevant pick, from the answered rows read from the pick's prompt as it is today."""
    want = {t["id"]: sha(prompt({"id": t["id"], "kind": "pick", "variant": "relevant"})) for t in tasks()}
    return {r["id"]: r["picked"] for r in rows if r.get("kind") == "pick" and r.get("variant") == "relevant"
            and r.get("picked") is not None and r.get("prompt_sha256") == want.get(r["id"])}


def calls(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every call: two picks, the right lesson's check and four random draws per task; and, once a task's
    relevant pick has answered, three draws from its set. Seeded order."""
    sets = relevant_sets(paid.answered(OUT) if rows is None else rows)
    out: list[dict[str, Any]] = []
    for t in tasks():
        i = t["id"]
        out += [{"id": i, "kind": "pick", "variant": v} for v in PICKS]
        out.append({"id": i, "kind": "check", "variant": "right", "lesson": t["lesson"]})
        others = [x for x in listed(i) if x != t["lesson"]]
        rand = drawn(i, RANDOM_N, others, "random")
        out += [{"id": i, "kind": "check", "variant": "random", "role": str(k), "lesson": x} for k, x in enumerate(rand)]
        if i in sets:
            pool = [x for x in sets[i] if x in others and x not in rand]
            out += [{"id": i, "kind": "check", "variant": "in-pick", "role": str(k), "lesson": x}
                    for k, x in enumerate(drawn(i, IN_PICK_N, pool, "in-pick"))]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def planned(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every call, with the hash of the prompt it sends today."""
    return [c | {"prompt_sha256": sha(prompt(c))} for c in calls(rows)]


def counted(plan: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """The answers that count, one a planned call at most; and how many in the file were left out."""
    want = {bound(c) for c in plan}
    got: dict[tuple[Any, ...], dict[str, Any]] = {}
    left_out = 0
    for r in paid.answered(OUT):
        if bound(r) in want and bound(r) not in got:
            got[bound(r)] = r
        else:
            left_out += 1
    return list(got.values()), left_out


def one(call: dict[str, Any], room: Path) -> dict[str, Any]:
    """One call, and its row: the ids picked or the answer given."""
    argv = [a.replace("{model}", MODEL) for a in lf.ARGV]
    text = prompt(call)
    got = sb.ask(argv, text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    row = {**call, "model": MODEL, "effort": EFFORT, "prompt_sha256": sha(text), "models": got.get("models"),
           "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "okl_commit": run_guard.commit(),
           "input_tokens": got.get("input_tokens"), "context_window": got.get("context_window"),
           **lf.seen(_by_id()[call["id"]], call["kind"], fits(call))}
    reply = got.get("result") or ""
    if call["kind"] == "pick":
        ids, unknown = on_list(lf.picked(reply), listed(call["id"]))
        task = _by_id()[call["id"]]
        row.update(picked=ids, unknown=unknown, reached=None if ids is None else task["lesson"] in ids,
                   ok=ids is not None)
    else:
        answer = dr.answer_in(reply)
        row["breaks"] = answer.get("breaks") if answer and isinstance(answer.get("breaks"), bool) else None
        row["ok"] = row["breaks"] is not None
    row["said"] = reply[-400:]
    return row


def run(limit: int | None) -> int:
    """Every planned call with no answer to today's prompt and a try left, in evals/paid_calls.py's loop: each
    row written as it comes; a usage limit stops the run at the first refusal and uses no try."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    plan = planned()
    with tempfile.TemporaryDirectory(prefix="okl-4bt-") as room:
        return paid.run(plan, lambda c: one(c, Path(room)), OUT, bound, workers=WORKERS, tries=TRIES,
                        stop_after=STOP_AFTER_EMPTY, limit=limit, say=lambda s: print(s, flush=True))


def read_on() -> list[str]:
    """The tasks the reading is made on."""
    return [t["id"] for t in tasks() if t["id"] not in sm.LEAKY]


def reading(c: dict[str, Any]) -> str:
    """One contrast's outcome under the rule fixed before any call."""
    lows = (c["by_change"]["interval"][0], c["by_lesson"]["interval"][0])
    highs = (c["by_change"]["interval"][1], c["by_lesson"]["interval"][1])
    if c["by_change"]["mean"] >= BAR and min(lows) >= CLEAR:
        return "better"
    return "no better" if max(highs) < BAR else "inconclusive"


def _per_task(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    """Each task's mean of `key` over its rows, so the task is the unit."""
    by: dict[str, list[float]] = {}
    for r in rows:
        if r.get(key) is not None:
            by.setdefault(r["id"], []).append(float(bool(r[key])))
    return {i: mean(v) for i, v in by.items()}


def _rate(d: dict[str, float]) -> dict[str, Any]:
    return {"tasks": len(d), "rate": round(mean(d.values()), 3) if d else None}


def session_default(holds: bool, med: float | None) -> str:
    """REPORT §4bt's proposal for the review after writing: relevant when its catch and false alarms hold
    and it checks at most SESSION_MAX_MEDIAN_CHECKS lessons at the median, else ten. Lessons checked, not
    calls: counting the pick's own call as one of them proposed ten at a median of exactly 40, which the
    rule allows (the sweep before 0.23.0, #585); calls_per_review still counts it."""
    return "relevant" if holds and med is not None and med <= SESSION_MAX_MEDIAN_CHECKS else "ten"


def score(write: bool) -> int:
    """The registered readings (REPORT §4bt): reach and set size per pick; catch per review (ten, relevant,
    all); "breaks" on drawn lessons and the false alarms per review they imply; calls per review."""
    guard = run_guard.start()
    plan = planned()
    rows, left_out = counted(plan)
    complete = len(rows) == len(plan)
    if not complete:
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(plan)} calls answered from the prompt each is sent now; "
              f"{left_out} answers in the file left out", file=sys.stderr)
    ts = tasks()
    pick = {v: [r for r in rows if r["kind"] == "pick" and r["variant"] == v] for v in PICKS}
    reach = {v: _per_task(rs, "reached") for v, rs in pick.items()}
    # Each listed lesson once, however it was written: a row from before on_list read one lesson twice (t11).
    size = {r["id"]: len(on_list(r["picked"], listed(r["id"]))[0] or []) for r in pick["relevant"]
            if r.get("picked") is not None}
    right = _per_task([r for r in rows if r["kind"] == "check" and r["variant"] == "right"], "breaks")
    sets = relevant_sets(rows)
    rand_rows = [r for r in rows if r["kind"] == "check" and r["variant"] == "random"]
    outside = [r for r in rand_rows if r["lesson"] not in sets.get(r["id"], [])]
    in_pick = _per_task([r for r in rows if r["kind"] == "check" and r["variant"] == "in-pick"], "breaks")
    rand_out = _per_task(outside, "breaks")
    rate_in = mean(in_pick.values()) if in_pick else None
    rate_out = mean(rand_out.values()) if rand_out else None
    catch = {"ten": {i: reach["ten"][i] * right[i] for i in reach["ten"] if i in right},
             "relevant": {i: reach["relevant"][i] * right[i] for i in reach["relevant"] if i in right},
             "all": dict(right)}
    # False alarms a review would raise, per task: its lessons other than the right one, times the drawn rate of
    # their kind. Ten's set is read at the relevant set's rate, the nearest measured kind (a stated threat).
    alarms: dict[str, list[float]] = {"ten": [], "relevant": [], "all": []}
    if rate_in is not None and rate_out is not None:
        for t in ts:
            i, n = t["id"], len(listed(t["id"]))
            if i in size and i in reach["relevant"]:
                inside = size[i] - reach["relevant"][i]
                alarms["relevant"].append(inside * rate_in)
                alarms["all"].append(inside * rate_in + max(n - size[i] - (1 - reach["relevant"][i]), 0) * rate_out)
            if i in reach["ten"]:
                alarms["ten"].append((10 - reach["ten"][i]) * rate_in)
    usd = {k: round(mean(r["usd"] for r in rs), 4) for k, rs in
           {"pick ten": pick["ten"], "pick relevant": pick["relevant"],
            "check": [r for r in rows if r["kind"] == "check"]}.items() if rs}
    sizes = sorted(size.values())
    lists = [len(listed(t["id"])) for t in ts]
    ids = [i for i in read_on() if all(i in d for d in (reach["ten"], reach["relevant"], right))]
    by = {"change": {t["id"]: lr.change_of(t) for t in ts}, "lesson": {t["id"]: t["lesson"] for t in ts}}
    contrasts = {}
    for name, (a, b) in {"reach: relevant minus ten": (reach["ten"], reach["relevant"]),
                         "catch: relevant minus ten": (catch["ten"], catch["relevant"]),
                         "catch: all minus ten": (catch["ten"], catch["all"])}.items():
        c = lr.contrast(a, b, ids, by, level=0.95, seed=f"4bt-{name}") if ids else None
        contrasts[name] = (c | {"reads": reading(c)}) if c else None
    fa = {k: round(mean(v), 2) if v else None for k, v in alarms.items()}
    med = median(sizes) if sizes else None

    def holds(name: str, max_alarms: float, key: str) -> bool:
        c = contrasts[name]
        return bool(c and c["by_change"]["mean"] >= 0 and fa[key] is not None and fa[key] <= max_alarms)
    session = session_default(holds("catch: relevant minus ten", SESSION_MAX_ALARMS, "relevant"), med)
    push = ("all" if holds("catch: all minus ten", PUSH_MAX_ALARMS, "all") else
            "relevant" if holds("catch: relevant minus ten", PUSH_MAX_ALARMS, "relevant") else "ten")
    out = {
        "section": "4bt", "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "calls": len(rows), "of": len(plan), "answers_left_out": left_out, "model": MODEL, "effort": EFFORT,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        "input": wi.VERSION, "context": wi.context_of(rows),
        "defect_file_whole_in_the_pick": sum(all(defect_whole({"id": t["id"], "kind": "pick", "variant": v}) for v in PICKS)
                                             for t in ts),
        "defect_file_whole_in_the_check": sum(defect_whole({"id": t["id"], "kind": "check", "variant": "right",
                                                            "lesson": t["lesson"]}) for t in ts), "tasks": len(ts),
        "reach": {v: _rate(r) for v, r in reach.items()},
        "read_on": ids, "contrasts": contrasts,
        "proposed_default": {"review after writing": session, "review before a push": push},
        "relevant_set_size": {"tasks": len(sizes), "median": median(sizes) if sizes else None,
                              "mean": round(mean(sizes), 1) if sizes else None, "max": max(sizes) if sizes else None},
        "lessons_listed": {"median": median(lists), "max": max(lists)},
        "right_breaks": _rate(right),
        "catch": {k: _rate(v) for k, v in catch.items()},
        "drawn_breaks": {"in the relevant set": _rate(in_pick), "outside it, at random": _rate(rand_out)},
        "false_alarms_per_review": fa,
        "calls_per_review": {"ten": 11, "relevant": (1 + med) if med is not None else None, "all": median(lists)},
        "usd_per_call": usd,
        "api_priced_usd": paid.cost(OUT, plan, bound),
        "api_priced_usd_beside": paid.cost_beside(OUT, plan, bound),   # an earlier run's rows, or another prompt's
        "calls_with_no_answer": paid.no_answer(OUT, plan, bound),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r.get("okl_commit") or "?" for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "kind", "variant", "role", "lesson", "model", "models", "effort",
                                        "prompt_sha256", "picked", "reached", "breaks", "usd", "okl_commit")}
                 for r in rows],
    }
    out = guard.stamp(out)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"uncapped-pick-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete and out.get("usable") is not False else 2


def main() -> int:
    """run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
