"""REPORT §4bq, pre-registered, a pilot: does §4bp's gain come back, and do rule lines push other lessons out? (#534)

§4bp's two-case lines got their lesson picked more, by a margin of one call, with three writers who had read
their task's own fix, and with more wrong picks. Two things it could not say, on tasks already graded:

- **the repeat:** on §4bp's 15 tasks whose writer had read nothing of them, with every two-case line written
  again, in a new sitting: does two-case still beat plain?
- **the harm check:** on the 18 graded tasks whose right lesson is not a test lesson and whose pull request
  breaks none, with the same new lines in their lists: is their own right lesson found less often?

    python3 evals/lesson_rule_again.py sets
    python3 evals/lesson_rule_again.py power [--receipt]
    python3 evals/lesson_rule_again.py write [--limit N]
    python3 evals/lesson_rule_again.py run [--limit N]     # again to give each unanswered call its one more try
    python3 evals/lesson_rule_again.py score [--receipt]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

import lesson_finding as lf
import lesson_rule as lr
import paid_calls as paid
import pick_order as po
import pick_pages as pp
import review_graded as g
import run_guard
import sandbox as sb

from okl import core

REPO = g.REPO
OUT, WRITTEN = lr.PRIVATE / "lesson-rule-again.jsonl", lr.PRIVATE / "lesson-rule-again-lines.jsonl"
LINES = REPO / "evals" / "rule-lines-4bq.json"
FIRST = "lesson-rule-20261201-0249.json"        # §4bp's receipt: its rows are the first sitting
ARMS = ("plain", "two-case")
MODEL, EFFORT, N = "sonnet", "medium", 10
# The repeat has few tasks, so it takes six picks a task and arm; `power` shows three could not decide.
REPEATS = {"repeat": 6, "harm": 3}
WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED, TRIES = 3, 900, 3, 4535, 2
FLOOR = 0.9
# The repeat's reading: a gain of at least GAIN that shuffling each task's own picks between the arms matches
# in fewer than ALPHA of SHUFFLES tries; it does not come back at NONE or under, or with the interval's top
# under GAIN. The harm check's: a loss of at least LOSS with the interval under zero is harm; an interval that
# stays above -TOLERATED is none.
GAIN, NONE, ALPHA, SHUFFLES, LOSS, TOLERATED = 0.10, 0.03, 0.05, 10000, 0.05, 0.10
POWER_DRAWS, POWER_SHUFFLES, POWER_BOOT = 500, 300, 500
# A fourth task whose writer would read its own fix, found by the review of this plan before any call.
ALSO_TOLD = {"t09": "the lesson's fix was amended from this task's own incident ('an input the client filters or "
                    "trims before sending, down to empty'), and its redaction left that clause in"}
# §4bp's held-out tasks less the four whose writer read their own fix. Named in REPORT §4bq before any call.
REPEAT = ("t03", "t05", "t10", "t14", "t21", "t24", "t25", "t26", "t27", "t30", "t35", "t38", "t39", "t43", "t45")
# The graded tasks that are not §4bp's, whose right lesson is not one of its eight test lessons, and whose
# pull request holds no task of a test lesson: where it does, a test lesson is a right pick and not a wrong one.
HARM = ("t01", "t02", "t08", "t19", "t20", "t22", "t28", "t29", "t31", "t34", "t36", "t37", "t40", "t41", "t42",
        "t44", "t46", "t47")
# Harm tasks where a rule line, once written, arguably bears on the change though the key holds another lesson:
# read from the lines before any pick, as §4bq said it would be. The harm check is also reported without them.
ARGUABLE = {"t01": "its pull request also holds t47's defect, which the exit-code and empty-result lines describe",
            "t31": "a missing lesson id reads as a miss: the empty-result line describes it",
            "t47": "a store that cannot be read returns silently: the exit-code and empty-result lines describe it"}
# Whether a held-out task's defect and its second break's are the same kind of code, as an independent reviewer
# read them before any call (§4bp's file-area rule called three one-surface pairs different). Reported, no rule.
SURFACE = {"t03": "different", "t05": "same", "t10": "different", "t14": "different", "t21": "same", "t24": "same",
           "t25": "same", "t26": "same", "t27": "different", "t30": "same", "t35": "same", "t38": "different",
           "t39": "same", "t43": "different", "t45": "different"}


# --- the sets: no model call -----------------------------------------------------------------------------

def sets() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Every graded task, the repeat's and the harm check's, each checked against its rule."""
    tasks = lf.tasks()
    test = {t["lesson"] for t in tasks if t["id"] in lr.PAIRS}
    repeat = tuple(sorted(set(lr.PAIRS) - set(lr.TOLD) - set(ALSO_TOLD)))
    theirs = {t["pr"] for t in tasks if t["lesson"] in test}
    harm = tuple(sorted(t["id"] for t in tasks if t["id"] not in lr.PAIRS and t["lesson"] not in test and t["pr"] not in theirs))
    if repeat != REPEAT or harm != HARM:
        raise SystemExit(f"the sets are not the ones §4bq names: {repeat} {harm}")
    if SURFACE and set(SURFACE) != set(REPEAT):
        raise SystemExit("the surface reading does not cover the repeat's tasks")
    return tasks, [t for t in tasks if t["id"] in REPEAT], [t for t in tasks if t["id"] in HARM]


def clean_lessons(tasks: list[dict[str, Any]]) -> list[str]:
    """The test lessons that have a line here: the repeat's tasks' right lessons."""
    return sorted({t["lesson"] for t in tasks if t["id"] in REPEAT})


# --- writing the lines -----------------------------------------------------------------------------------

def write_calls() -> list[dict[str, Any]]:
    """One two-case line a task of the repeat, written again."""
    return [{"id": i, "arm": "two-case"} for i in REPEAT]


def write(limit: int | None) -> int:
    """Write every line not yet written, with §4bp's prompt unchanged, then the file of lines once all are there."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    tasks, _, _ = sets()
    by_id = {t["id"]: t for t in tasks}
    with tempfile.TemporaryDirectory(prefix="okl-4bq-") as room:
        code = paid.run(write_calls(), lambda c: lr.write_one(c, by_id, Path(room)), WRITTEN, lr.ident,
                        workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit)
    rows = paid.answered(WRITTEN)
    if code or len(rows) != len(write_calls()):
        print(f"{len(rows)} of {len(write_calls())} lines written: the file of lines waits for all of them", file=sys.stderr)
        return 2
    LINES.write_text(json.dumps({
        "section": "4bq", "asked_characters": lr.ASKED, "cap": lr.CAP, "model": MODEL, "effort": EFFORT,
        "written_at_commit": sorted({r["okl_commit"] for r in rows}), "api_priced_usd": paid.cost(WRITTEN, write_calls(), lr.ident),
        "api_priced_usd_beside": paid.cost_beside(WRITTEN, write_calls(), lr.ident),
        "calls_with_no_answer": paid.no_answer(WRITTEN, write_calls(), lr.ident),
        "lines": {r["id"]: r["line"] for r in sorted(rows, key=lambda r: r["id"])}}, indent=1) + "\n")
    print(f"lines: {LINES.relative_to(REPO)} (commit it before any pick)")
    return 0


def read_lines() -> tuple[dict[str, str], str]:
    """The committed lines and the file's hash. A pick may only read lines that are committed as they stand, and
    reads them from the commit, as §4bp's does."""
    raw = lr.committed(LINES)
    return json.loads(raw)["lines"], hashlib.sha256(raw).hexdigest()[:16]


# --- the picks -------------------------------------------------------------------------------------------

def line_for(task: dict[str, Any], lesson: str, tasks: list[dict[str, Any]], lines: dict[str, str]) -> str | None:
    """The rule line `lesson` carries on `task`'s list, or None to leave its own. A task's right lesson gets
    the line written for that task. Any other test lesson gets the line of its first task of the repeat, in
    id order, whose line was not written from a break in this task's pull request. §4bp compared changes,
    which let through a break on another change of the same pull request."""
    by_id = {t["id"]: t for t in tasks}
    if lesson == task["lesson"]:
        return lines.get(task["id"])
    for i in REPEAT:
        if by_id[i]["lesson"] == lesson and by_id[lr.PAIRS[i][0]]["pr"] != task["pr"]:
            return lines[i]
    return None


def section(task: dict[str, Any], arm: str, tasks: list[dict[str, Any]], lines: dict[str, str]) -> tuple[str, list[str]]:
    """The task's list of lessons as `arm` carries it, and the lessons whose line it replaced."""
    text, done = lf.lessons_section(task), []
    if arm == "plain":
        return text, done
    for lesson in clean_lessons(tasks):
        line = line_for(task, lesson, tasks, lines)
        if line is None:
            continue
        text, n = re.subn(rf"(?m)^- \[{re.escape(lesson)}\] .*$", lambda _m, i=lesson, s=line: f"- [{i}] {s}", text)
        if n > 1 or (n == 0 and lesson == task["lesson"]):
            raise SystemExit(f"{task['id']}: {lesson} has {n} lines in the list")
        done += [lesson] * n
    return text, done


def calls() -> list[dict[str, Any]]:
    """Each task of both parts, each arm, three times; one seeded order, so the parts share a sitting."""
    out = [{"id": i, "part": part, "arm": arm, "repeat": k} for part, ids in (("repeat", REPEAT), ("harm", HARM))
           for i in ids for arm in ARMS for k in range(1, REPEATS[part] + 1)]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def one(call: dict[str, Any], tasks: list[dict[str, Any]], lines: dict[str, str], sha: str, room: Path) -> dict[str, Any]:
    """One pick and its row."""
    task = next(t for t in tasks if t["id"] == call["id"])
    listed, rewritten = section(task, call["arm"], tasks, lines)
    text = lf.PICK.format(step1=core.REVIEW_STEPS[0], n=N, diff=po.change(task, "code-first"), lessons=listed)
    got = sb.ask([a.replace("{model}", MODEL) for a in lf.ARGV], text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    picked = pp.kept(lf.picked(reply), pp.ids_in(listed), N)
    others = set(clean_lessons(tasks)) - lr.also_right(task, tasks)
    return {**call, "okl_commit": run_guard.commit(), "model": MODEL, "effort": EFFORT, "models": got.get("models"),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16], "lines_sha256": sha, "rewritten": rewritten,
            "picked": picked, "ok": picked is not None, "reached": None if picked is None else task["lesson"] in picked,
            "test_lessons_not_its_own": None if picked is None else len(others & set(picked)),
            "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "said": reply[-400:]}


def run(limit: int | None) -> int:
    """Every pick not yet answered that has a try left, three at a time."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    tasks, repeat, harm = sets()
    if not SURFACE:
        raise SystemExit("the surface reading is not in the script: it is made, and committed, before any pick")
    lines, sha = read_lines()
    lr.bound(OUT, sha)                             # a resume with other lines would pool two treatments, as in §4bp
    for t in repeat + harm:                        # each task gets its treatment, checked before any call
        _, done = section(t, "two-case", tasks, lines)
        if (t["lesson"] in done) != (t["id"] in REPEAT):
            raise SystemExit(f"{t['id']}: its own lesson's line is rewritten on the wrong side")
    lost = [t["id"] for t in repeat if not po.whole(t, po.change(t, "code-first"))]
    if lost:
        raise SystemExit(f"the change, code first, lacks a defect file entire on: {lost}")
    planned = [c | {"lines_sha256": sha} for c in calls()]    # so a try used, too, names the lines it was used on
    with tempfile.TemporaryDirectory(prefix="okl-4bq-") as room:
        return paid.run(planned, lambda c: one(c, tasks, lines, sha, Path(room)), OUT, ident,
                        workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit)


def ident(c: dict[str, Any]) -> tuple[Any, ...]:
    """What makes a pick one."""
    return c["id"], c["part"], c["arm"], c["repeat"]


# --- the reading -----------------------------------------------------------------------------------------

def reach(rows: list[dict[str, Any]], ids: tuple[str, ...], arm: str) -> dict[str, float]:
    """Each task's share of answered repeats whose ten held its right lesson; a task no repeat answered counts
    against the claim, as in §4bp: a miss with rule lines in the list, a reach in plain."""
    got: dict[str, list[float]] = {}
    for r in rows:
        if r["arm"] == arm and r["id"] in ids and r.get("reached") is not None:
            got.setdefault(r["id"], []).append(float(r["reached"]))
    return {i: mean(got[i]) if i in got else (1.0 if arm == "plain" else 0.0) for i in ids}


def gain(picks: dict[str, tuple[list[float], list[float]]]) -> float:
    """Two-case minus plain, each task's share of its picks, averaged over tasks."""
    return mean(mean(two) - mean(plain) for plain, two in picks.values())


def chance(picks: dict[str, tuple[list[float], list[float]]], shuffles: int, rng: random.Random) -> float:
    """How often a gain at least this far from zero turns up when each task's own picks are dealt to the two
    arms at random. It asks only whether these tasks' arms differ: it says nothing of other lessons."""
    seen = abs(gain(picks))
    hits = 0
    for _ in range(shuffles):
        dealt = {}
        for i, (plain, two) in picks.items():
            pool = plain + two
            rng.shuffle(pool)
            dealt[i] = (pool[:len(plain)], pool[len(plain):])
        hits += abs(gain(dealt)) >= seen - 1e-12
    return (hits + 1) / (shuffles + 1)


def repeat_reading(mean_gain: float, p: float, high: float) -> str:
    """The repeat's reading, fixed before any call."""
    if mean_gain >= GAIN and p < ALPHA:
        return "comes back"
    return "does not come back" if mean_gain <= NONE or high < GAIN else "inconclusive"


def without_each_lesson(picks: dict[str, tuple[list[float], list[float]]], lesson_of: dict[str, str]) -> dict[str, Any]:
    """The gain and its shuffle with each lesson's tasks left out in turn: whether the reading is one lesson's."""
    out = {}
    for lesson in sorted({lesson_of[i] for i in picks}):
        rest = {i: v for i, v in picks.items() if lesson_of[i] != lesson}
        if rest:
            out[lesson] = {"gain": round(gain(rest), 3),
                           "chance": round(chance(rest, 2000, random.Random(f"{SEED}-without-{lesson}")), 4)}  # noqa: S311  # NOSONAR - seeded
    return out


def picks_of(rows: list[dict[str, Any]], ids: tuple[str, ...]) -> dict[str, tuple[list[float], list[float]]] | None:
    """Each task's answered picks by arm, or None where some task has an arm with none: then there is no shuffle."""
    out = {i: ([float(r["reached"]) for r in rows if r["id"] == i and r["arm"] == "plain" and r.get("reached") is not None],
               [float(r["reached"]) for r in rows if r["id"] == i and r["arm"] == "two-case" and r.get("reached") is not None])
           for i in ids}
    return out if all(plain and two for plain, two in out.values()) else None


def harm_reading(mean_change: float, low: float, high: float) -> str:
    """The harm check's reading, fixed before any call."""
    if mean_change <= -LOSS and high < 0:
        return "harm"
    return "no harm at this size" if low >= -TOLERATED else "inconclusive"


def after_the_run(rows: list[dict[str, Any]], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """What an independent recount of the result asked the receipt to hold, none of it stated before the run:
    which test lessons the picks went to where the key does not hold them, and, where two tasks share a
    change, how often each one's picks held the other's lesson, which the same prompt answers for both."""
    by_id = {t["id"]: t for t in tasks}
    test = set(clean_lessons(tasks))
    went: dict[str, dict[str, dict[str, int]]] = {part: {arm: {} for arm in ARMS} for part in ("repeat", "harm")}
    shared: dict[str, dict[str, dict[str, int]]] = {}
    for r in rows:
        task, picked = by_id[r["id"]], set(r["picked"] or [])
        for lesson in sorted((test - lr.also_right(task, tasks)) & picked):
            went[r["part"]][r["arm"]][lesson] = went[r["part"]][r["arm"]].get(lesson, 0) + 1
        for lesson in sorted((lr.also_right(task, tasks) & test) - {task["lesson"]}):
            got = shared.setdefault(r["id"], {}).setdefault(lesson, {arm: 0 for arm in ARMS})
            got[r["arm"]] += lesson in picked
    calls = {part: {arm: sum(r["part"] == part and r["arm"] == arm for r in rows) for arm in ARMS} for part in went}
    return {"calls": calls, "picks_of_a_test_lesson_the_key_does_not_hold_there": went,
            "a_call": {part: {arm: round(sum(went[part][arm].values()) / calls[part][arm], 3) for arm in ARMS} for part in went},
            "picks_holding_the_lesson_of_the_other_task_on_the_same_change": shared}


def first_sitting() -> list[dict[str, Any]]:
    """§4bp's picks on the repeat's tasks, from its committed receipt: read from the commit, where this said
    "committed" and read the working tree (the review of the follow-ups to #555)."""
    rows = json.loads(lr.committed(REPO / "evals" / "results" / FIRST))["rows"]
    return [r for r in rows if r["id"] in REPEAT and r["arm"] in ARMS]


def score(write_receipt: bool) -> int:
    """Both parts' reach, contrasts and readings, the two sittings pooled, and the slots the rule lines took."""
    guard = run_guard.start()
    tasks, repeat, harm = sets()
    lr.bound(OUT, read_lines()[1])
    rows = paid.answered(OUT)
    by = {"change": {t["id"]: lr.change_of(t) for t in tasks}, "lesson": {t["id"]: t["lesson"] for t in tasks}}
    planned = calls()
    share = {f"{part} {arm}": sum(r["part"] == part and r["arm"] == arm for r in rows)
             / sum(c["part"] == part and c["arm"] == arm for c in planned) for part in ("repeat", "harm") for arm in ARMS}
    waiting = len(paid.left(planned, OUT, ident, TRIES))
    complete = waiting == 0 and min(share.values()) >= FLOOR
    if not complete:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate
        # (lesson qz_judge_crash).
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(planned)} calls answered, {waiting} with a try left; "
              f"the least-answered arm has {min(share.values()):.2f} of its calls", file=sys.stderr)
    out: dict[str, Any] = {
        "section": "4bq", "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "calls": len(rows), "of": len(planned), "answered_share": {k: round(v, 3) for k, v in share.items()},
        "repeats": REPEATS, "effort": EFFORT, "models": sorted({m for r in rows for m in r.get("models") or []}),
        "lines_sha256": sorted({r["lines_sha256"] for r in rows}), "first_sitting": FIRST, "surface": SURFACE,
        "same_model_as_the_first_sitting": sorted({m for r in rows for m in r.get("models") or []})
        == sorted({m for r in first_sitting() for m in r.get("models") or []}),
        "api_priced_usd": {"picks": paid.cost(OUT, planned, ident), "lines": paid.cost(WRITTEN, write_calls(), lr.ident)},
        "api_priced_usd_beside": {"picks": paid.cost_beside(OUT, planned, ident),
                                  "lines": paid.cost_beside(WRITTEN, write_calls(), lr.ident)},
        "calls_with_no_answer": paid.no_answer(OUT, planned, ident),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "part", "arm", "repeat", "okl_commit", "model", "models", "effort", "prompt_sha256",
                                        "lines_sha256", "rewritten", "picked", "reached", "test_lessons_not_its_own", "usd")} for r in rows],
    }
    if complete:
        mine = {part: [r for r in rows if r["part"] == part] for part in ("repeat", "harm")}
        a, b = reach(mine["repeat"], REPEAT, "plain"), reach(mine["repeat"], REPEAT, "two-case")
        new = lr.contrast(a, b, list(REPEAT), by, level=0.95, seed="4bq-repeat")
        picks = picks_of(mine["repeat"], REPEAT)
        p = chance(picks, SHUFFLES, random.Random(f"{SEED}-shuffle")) if picks else None  # noqa: S311  # NOSONAR - seeded
        both = mine["repeat"] + first_sitting()
        pooled = lr.contrast(reach(both, REPEAT, "plain"), reach(both, REPEAT, "two-case"), list(REPEAT), by, level=0.95, seed="4bq-pooled")
        out["repeat"] = {
            "calls_reached": {arm: [sum(bool(r["reached"]) for r in mine["repeat"] if r["arm"] == arm),
                                    sum(r["arm"] == arm for r in mine["repeat"])] for arm in ARMS},
            "per_task": {i: {"plain": round(a[i], 3), "two-case": round(b[i], 3)} for i in REPEAT},
            "two_case_minus_plain": new | {"chance_of_a_gain_this_far_from_zero": p, "reading": (
                "no reading" if p is None else repeat_reading(new["mean"], p, new["interval"][1]))},
            "both_sittings": pooled, "without_each_lesson": without_each_lesson(picks, by["lesson"]) if picks else None,
            "gain_at_the_bar_4bp_used": new["mean"] >= lr.BAR,
            "by_surface": {label: {"tasks": pick, "plain": round(mean(a[i] for i in pick), 3), "two-case": round(mean(b[i] for i in pick), 3)}
                           for label in sorted(set(SURFACE.values())) if (pick := [i for i in REPEAT if SURFACE[i] == label])}}
        c, d = reach(mine["harm"], HARM, "plain"), reach(mine["harm"], HARM, "two-case")
        change = lr.contrast(c, d, list(HARM), by, level=0.95, seed="4bq-harm")
        taken = {arm: round(mean(r["test_lessons_not_its_own"] for r in mine["harm"] if r["arm"] == arm), 3) for arm in ARMS}
        out["harm"] = {
            "calls_reached": {arm: [sum(bool(r["reached"]) for r in mine["harm"] if r["arm"] == arm),
                                    sum(r["arm"] == arm for r in mine["harm"])] for arm in ARMS},
            "per_task": {i: {"plain": round(c[i], 3), "two-case": round(d[i], 3)} for i in HARM},
            "rule_lines_minus_plain": change | {"reading": harm_reading(change["mean"], *change["interval"])},
            "without_the_tasks_a_rule_line_may_bear_on": {"left_out": ARGUABLE} | (
                rest := lr.contrast(c, d, [i for i in HARM if i not in ARGUABLE], by, level=0.95, seed="4bq-harm-rest")) | {
                "reading": harm_reading(rest["mean"], *rest["interval"])},
            "test_lessons_in_the_ten_a_call": taken}
        out["after_the_run"] = after_the_run(rows, tasks)
    out = guard.stamp(out)          # a run whose code moved is marked not usable there; it never marks one usable
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"lesson-rule-again-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete else 2


def power(write_receipt: bool) -> int:
    """What each part could read. The repeat: each task's two arms as §4bp's first sitting found them, or
    two-case no better than plain. The harm check: each task's plain reach as the four earlier picks found
    it, with no change or with one pick in ten of its right lesson lost."""
    guard = run_guard.start()
    sets()
    first = first_sitting()
    rate = {arm: {i: (sum(bool(r["reached"]) for r in first if r["arm"] == arm and r["id"] == i) + 0.5) / 4
                  for i in REPEAT} for arm in ARMS}
    earlier = po.earlier_reach()
    base = {i: (sum(earlier[run].get(i, False) for run in earlier) + 0.5) / (len(earlier) + 1) for i in HARM}
    rng = random.Random(f"{SEED}-power")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose

    def draws(p: float, n: int) -> list[float]:
        return [float(rng.random() < p) for _ in range(n)]

    def interval(vals: list[float]) -> tuple[float, float]:
        n = len(vals)
        means = sorted(sum(rng.choices(vals, k=n)) / n for _ in range(POWER_BOOT))
        return means[int(0.025 * POWER_BOOT)], means[min(POWER_BOOT - 1, int(0.975 * POWER_BOOT))]

    def repeat_reads(treated: dict[str, float]) -> str:
        n = REPEATS["repeat"]
        picks = {i: (draws(rate["plain"][i], n), draws(treated[i], n)) for i in REPEAT}
        return repeat_reading(gain(picks), chance(picks, POWER_SHUFFLES, rng), interval([mean(t) - mean(p) for p, t in picks.values()])[1])

    def harm_reads(lost: float) -> str:
        n = REPEATS["harm"]
        vals = [mean(draws(p * (1 - lost), n)) - mean(draws(p, n)) for p in base.values()]
        return harm_reading(mean(vals), *interval(vals))

    def shares(got: list[str]) -> dict[str, float]:
        return {k: round(got.count(k) / len(got), 3) for k in sorted(set(got))}

    out = guard.stamp({
        "section": "4bq-power", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "from": FIRST, "repeats": REPEATS,
        "draws": POWER_DRAWS, "shuffles": POWER_SHUFFLES, "boot": POWER_BOOT,
        "repeat": {"tasks": len(REPEAT), "gain_assumed": round(mean(rate["two-case"][i] - rate["plain"][i] for i in REPEAT), 3),
                   "for_a_gain_like_the_first_sitting": shares([repeat_reads(rate["two-case"]) for _ in range(POWER_DRAWS)]),
                   "when_there_is_no_gain": shares([repeat_reads(rate["plain"]) for _ in range(POWER_DRAWS)])},
        "harm": {"tasks": len(HARM), "plain_reach_assumed": round(mean(base.values()), 3),
                 "when_nothing_changes": shares([harm_reads(0.0) for _ in range(POWER_DRAWS)]),
                 "when_one_pick_in_ten_is_lost": shares([harm_reads(0.1) for _ in range(POWER_DRAWS)]),
                 "when_three_picks_in_ten_are_lost": shares([harm_reads(0.3) for _ in range(POWER_DRAWS)])},
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    print(json.dumps(out, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"lesson-rule-again-power-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0


def main() -> int:
    """sets, power, write, run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["sets", "power", "write", "run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    if a.step == "sets":
        tasks, repeat, harm = sets()
        print(json.dumps({"repeat": {"tasks": len(repeat), "lessons": clean_lessons(tasks), "changes": len({lr.change_of(t) for t in repeat})},
                          "harm": {"tasks": len(harm), "lessons": len({t["lesson"] for t in harm}),
                                   "changes": len({lr.change_of(t) for t in harm})}}, indent=1))
        return 0
    if a.step == "power":
        return power(a.receipt)
    if a.step == "write":
        return write(a.limit)
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
