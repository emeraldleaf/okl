"""REPORT §4bp, pre-registered, a pilot: does a lesson's one line, written as a rule from two of its breaks,
get the lesson picked on a break the line was not written from? (#534)

§4bo left seven graded tasks whose right lesson no pick finds with the defect's file shown: the lesson's
one line names the surface it was learned on. §4bb's line, written from the lesson alone, kept that framing.
Here the line is written from the lesson and a second real break, and graded on a third thing: a graded task
neither the lesson nor the line was written from.

- **pairs** (no model call): the graded tasks that have such a second break, and which break each uses.
- **power** (no model call): how often this many tasks would read *supported* for a gain at the bar.
- **write**: one line a task in each of two arms, 38 calls. *one-case* is written from the lesson alone,
  *two-case* from the lesson and the other break. The lines are committed before any pick.
- **run**: §4bl's pick of ten with the change code first (§4bo), three repeats a task in three arms:
  the list as it is, and with the test lessons' lines replaced by their one-case or two-case lines.

    python3 evals/lesson_rule.py pairs
    python3 evals/lesson_rule.py power [--receipt]
    python3 evals/lesson_rule.py write [--limit N]
    python3 evals/lesson_rule.py run [--limit N]     # again to give each unanswered call its one more try
    python3 evals/lesson_rule.py score [--receipt]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any, NoReturn

import lesson_finding as lf
import paid_calls as paid
import pick_order as po
import pick_pages as pp
import replay_turn as rt
import review_graded as g
import run_guard
import sandbox as sb

from okl import core

REPO = g.REPO
PRIVATE = REPO / "evals" / "bench" / "private" / "realwork"
OUT, WRITTEN = PRIVATE / "lesson-rule.jsonl", PRIVATE / "lesson-rule-lines.jsonl"
LINES = REPO / "evals" / "rule-lines-4bp.json"
ARMS = ("plain", "one-case", "two-case")
MODEL, EFFORT, REPEATS, N = "sonnet", "medium", 3, 10
WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED, TRIES = 3, 900, 3, 4534, 2
ASKED, CAP = 200, 240           # the writer is asked for 200 characters; a line over 240 is refused and asked again
BAR, LEVEL, FLOOR = 0.15, 0.975, 0.9
POWER_DRAWS, POWER_BOOT = 1000, 1000
# Each held-out task, the break its two-case line is written from, and whether the two defects sit in
# different file areas. Named in REPORT §4bp before any call; `pairs` rebuilds it by rule and must agree.
PAIRS = {
    "t03": ("t10", "other-area"), "t05": ("t26", "same-area"), "t09": ("t24", "other-area"),
    "t10": ("t03", "other-area"), "t11": ("t43", "other-area"), "t14": ("t27", "other-area"),
    "t21": ("t03", "other-area"), "t24": ("t09", "other-area"), "t25": ("t39", "other-area"),
    "t26": ("t05", "same-area"), "t27": ("t14", "other-area"), "t30": ("t03", "other-area"),
    "t32": ("t33", "same-area"), "t33": ("t32", "same-area"), "t35": ("t39", "other-area"),
    "t38": ("t45", "other-area"), "t39": ("t25", "other-area"), "t43": ("t11", "other-area"),
    "t45": ("t38", "other-area"),
}

# Found by an independent review of the result, after the run, and used only for what the score reports
# beside the stated reading. TOLD: tasks whose line's writer read the held-out task's own fix. ONE_SURFACE:
# pairs the area rule calls other-area and §4bp's own text calls one surface (three scripts seeding a store).
TOLD = {"t11": "the lesson's fix was amended from this task's own incident, and its redaction left that clause in",
        "t32": "the other break's fix is this task's own fix, in a sibling script",
        "t33": "the other break's fix is this task's own fix, in a sibling script"}
ONE_SURFACE = ("t25", "t35", "t39")
SEEDS = 60

WRITE = """A team keeps lessons: what went wrong before, and what to do instead. Each lesson is shown to a reviewer as one line, and the reviewer decides from that line alone whether a new change might break the lesson. Below is one lesson as the team recorded it{also}.

Write the one line for this lesson as a rule: the condition under which it applies and what must hold then, said by what the code does and not by where the lesson was first learned. Name a file, command, tool or framework only if the rule is true of that one alone. One sentence, at most {asked} characters.

End your answer with one line of JSON and nothing after it: {{"line": "<the line>"}}

The lesson:
{lesson}
{second}"""
ALSO = ", and a second, separate case in which it was broken"
SECOND = "\nA second case in which this lesson was broken:\n{defect}\nWhat fixed it: {fix}\n"


# --- the pairs: no model call ----------------------------------------------------------------------------

def change_of(task: dict[str, Any]) -> tuple[str, str]:
    """The change a task was graded on."""
    return task["base"], task["frozen"]


def area(task: dict[str, Any]) -> set[str]:
    """Where a task's defect sits: a module of the package, or a top-level folder. A crude stand-in for the
    surface: two scripts in different folders can be one surface, and two functions in one module can differ."""
    return {"/".join(f.split("/")[:3]) if f.startswith("src/okl/") else f.split("/")[0] for f in task["fix_files"]}


def find_pairs(tasks: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """For each graded task that is not its lesson's origin: another task of the same lesson, on another change,
    that is not the origin either (a lesson and its own origin are one case). The first in id order whose
    defect sits in another area, else the first in id order."""
    out = {}
    for t in tasks:
        if t["in_sample"]:
            continue
        others = sorted((s for s in tasks if s["lesson"] == t["lesson"] and s["id"] != t["id"]
                         and not s["in_sample"] and change_of(s) != change_of(t)), key=lambda s: s["id"])
        apart = [s for s in others if not area(s) & area(t)]
        if others:
            out[t["id"]] = (apart[0]["id"], "other-area") if apart else (others[0]["id"], "same-area")
    return out


def held() -> list[dict[str, Any]]:
    """The held-out tasks, checked against the rule and against what the pick will be shown."""
    tasks = lf.tasks()
    if find_pairs(tasks) != PAIRS:
        raise SystemExit(f"the pairs are not the ones §4bp names: {find_pairs(tasks)}")
    mine = [t for t in tasks if t["id"] in PAIRS]
    lost = [t["id"] for t in mine if not po.whole(t, po.change(t, "code-first"))]
    if lost:
        raise SystemExit(f"the change, code first, lacks a defect file entire on: {lost}")
    return mine


def lessons(tasks: list[dict[str, Any]]) -> list[str]:
    """The test lessons: the held-out tasks' right lessons."""
    return sorted({t["lesson"] for t in tasks})


# --- writing the lines -----------------------------------------------------------------------------------

def write_calls() -> list[dict[str, Any]]:
    """One line a held-out task in each rewritten arm."""
    return [{"id": i, "arm": arm} for i in sorted(PAIRS) for arm in ARMS[1:]]


def write_prompt(call: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    """The lesson as §4bj's review gave it for the held-out task, its redactions applied, so the writer never
    reads that task's own incident; and, for two-case, the other break as the tasks file describes it."""
    task = by_id[call["id"]]
    other = by_id[PAIRS[call["id"]][0]]
    second = SECOND.format(defect=other["defect"], fix=other["fix"]) if call["arm"] == "two-case" else ""
    return WRITE.format(also=ALSO if second else "", asked=ASKED, lesson=lf.lesson_text(task, task["lesson"]), second=second)


def line_in(text: str) -> str | None:
    """The line of the last JSON object in `text` that carries "line": one line, within the cap."""
    found = None
    for m in re.finditer(r"\{[^{}]*\}", text):     # every flat object, then its key: one pass, no backtracking
        try:
            got = json.loads(m.group(0))
        except ValueError:
            continue
        if isinstance(got, dict) and isinstance(got.get("line"), str):
            found = " ".join(got["line"].split())
    return found if found and len(found) <= CAP else None


def write_one(call: dict[str, Any], by_id: dict[str, dict[str, Any]], room: Path) -> dict[str, Any]:
    """One writing call and its row."""
    text = write_prompt(call, by_id)
    got = sb.ask([a.replace("{model}", MODEL) for a in lf.ARGV], text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    line = line_in(got.get("result") or "")
    return {**call, "okl_commit": run_guard.commit(), "model": MODEL, "effort": EFFORT, "models": got.get("models"),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16], "line": line, "ok": line is not None,
            "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "said": (got.get("result") or "")[-400:]}


def ident(c: dict[str, Any]) -> tuple[Any, ...]:
    """What makes a call one."""
    return c["id"], c["arm"], c.get("repeat")


def write(limit: int | None) -> int:
    """Write every line not yet written, then the file of lines once all are there."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    by_id = {t["id"]: t for t in lf.tasks()}
    held()
    with tempfile.TemporaryDirectory(prefix="okl-4bp-") as room:
        code = paid.run(write_calls(), lambda c: write_one(c, by_id, Path(room)), WRITTEN, ident,
                        workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit)
    rows = paid.answered(WRITTEN)
    if code or len(rows) != len(write_calls()):
        print(f"{len(rows)} of {len(write_calls())} lines written: the file of lines waits for all of them", file=sys.stderr)
        return 2
    lines = {i: {r["arm"]: r["line"] for r in rows if r["id"] == i} for i in sorted(PAIRS)}
    LINES.write_text(json.dumps({
        "section": "4bp", "asked_characters": ASKED, "cap": CAP, "model": MODEL, "effort": EFFORT,
        "written_at_commit": sorted({r["okl_commit"] for r in rows}), "api_priced_usd": paid.cost(WRITTEN),
        "calls_with_no_answer": paid.no_answer(WRITTEN), "lines": lines}, indent=1) + "\n")
    print(f"lines: {LINES.relative_to(REPO)} (commit it before any pick)")
    return 0


# --- the picks -------------------------------------------------------------------------------------------

def refuse(reason: str) -> NoReturn:
    """Say why the step cannot run and exit 2, okl's code for that. A SystemExit given its text exits 1, the code
    of a step that ran and found something (the review of the follow-ups to #555)."""
    print(reason, file=sys.stderr)
    raise SystemExit(2)


def committed(path: Path) -> bytes:
    """`path` as one commit holds it, once the working tree holds it as committed. The bytes come from that commit,
    not the file: read from the file, bytes an editor saved after `git status` returned clean were hashed and sent
    though no commit held them (the CodeRabbit sweep before 0.21.0; lesson n_57cc4b427f05, audits read the repo,
    not the working tree). Every path follows `--`: without it `ls-files` read a path that starts with a dash as
    an option and refused a committed file (CodeRabbit on the follow-ups to #555)."""
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", "--", str(path)], capture_output=True)
    dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", str(path)], capture_output=True, text=True)
    if tracked.returncode or dirty.stdout.strip():
        refuse(f"{path.name} is not committed as it stands: commit it before it is read")
    return subprocess.run(["git", "-C", str(REPO), "show", f"{head}:{path.relative_to(REPO).as_posix()}"],
                          capture_output=True, check=True).stdout


def read_lines() -> tuple[dict[str, dict[str, str]], str]:
    """The committed lines and the file's hash. A pick may only read lines that are committed as they stand."""
    raw = committed(LINES)
    return json.loads(raw)["lines"], hashlib.sha256(raw).hexdigest()[:16]


def bound(out: Path, sha: str) -> None:
    """Refuse a file of picks any row of which was made with other rule lines than `sha`. A pick's identity leaves
    the lines out, so a resume after the lines changed took the first lines' picks as done, and the score pooled
    the two treatments as one (the CodeRabbit sweep before 0.21.0). A row that counts, an answer or a try used, and
    names no lines is not bound to these: let through, it counted though nothing said what it read (CodeRabbit on
    the follow-ups to #555). A call caught in a stop counts for nothing, and may name none."""
    counted = [r for r in paid.lines(out) if not r.get("stopped")]
    other = sorted({r.get("lines_sha256") or "none named" for r in counted if r.get("lines_sha256") != sha})
    if other:
        refuse(f"{out.name} holds picks made with other rule lines ({', '.join(other)}) than the committed file "
               f"holds now ({sha}): move it aside to start again with these lines")


def line_for(task: dict[str, Any], lesson: str, arm: str, tasks: list[dict[str, Any]],
             lines: dict[str, dict[str, str]]) -> str | None:
    """The line `lesson` carries on `task`'s list in `arm`, or None to leave its own. The task's right lesson
    gets the line written for this task, which never saw it. Another test lesson gets the line of its first
    held-out task, in id order, whose two-case line was not written from a break on this task's change."""
    if arm == "plain":
        return None
    if lesson == task["lesson"]:
        return lines[task["id"]][arm]
    by_id = {t["id"]: t for t in tasks}
    for t in sorted((t for t in tasks if t["lesson"] == lesson and t["id"] in PAIRS), key=lambda t: t["id"]):
        if change_of(by_id[PAIRS[t["id"]][0]]) != change_of(task):
            return lines[t["id"]][arm]
    return None


def section(task: dict[str, Any], arm: str, tasks: list[dict[str, Any]], lines: dict[str, dict[str, str]]) -> tuple[str, int]:
    """The task's list of lessons as `arm` carries it, and how many lines it replaced."""
    text, count = lf.lessons_section(task), 0
    for lesson in lessons([t for t in tasks if t["id"] in PAIRS]):
        line = line_for(task, lesson, arm, tasks, lines)
        if line is None:
            continue
        text, n = re.subn(rf"(?m)^- \[{re.escape(lesson)}\] .*$", lambda _m, i=lesson, s=line: f"- [{i}] {s}", text)
        if n > 1 or (n == 0 and lesson == task["lesson"]):
            raise SystemExit(f"{task['id']}: {lesson} has {n} lines in the list")
        count += n
    return text, count


def also_right(task: dict[str, Any], tasks: list[dict[str, Any]]) -> set[str]:
    """Every lesson some graded task holds broken on this task's change: none of them is a wrong pick here."""
    return {t["lesson"] for t in tasks if change_of(t) == change_of(task)}


def calls() -> list[dict[str, Any]]:
    """Each held-out task, each arm, three times; seeded order."""
    out = [{"id": i, "arm": arm, "repeat": k} for i in sorted(PAIRS) for arm in ARMS for k in range(1, REPEATS + 1)]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def one(call: dict[str, Any], tasks: list[dict[str, Any]], lines: dict[str, dict[str, str]], sha: str, room: Path) -> dict[str, Any]:
    """One pick and its row."""
    task = next(t for t in tasks if t["id"] == call["id"])
    listed, rewritten = section(task, call["arm"], tasks, lines)
    text = lf.PICK.format(step1=core.REVIEW_STEPS[0], n=N, diff=po.change(task, "code-first"), lessons=listed)
    got = sb.ask([a.replace("{model}", MODEL) for a in lf.ARGV], text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    picked = pp.kept(lf.picked(reply), pp.ids_in(listed), N)
    test = set(lessons([t for t in tasks if t["id"] in PAIRS])) - also_right(task, tasks)
    return {**call, "okl_commit": run_guard.commit(), "model": MODEL, "effort": EFFORT, "models": got.get("models"),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16], "lines_sha256": sha, "rewritten": rewritten,
            "picked": picked, "ok": picked is not None, "reached": None if picked is None else task["lesson"] in picked,
            "wrong_test_lessons": None if picked is None else len(test & set(picked)),
            "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "said": reply[-400:]}


def run(limit: int | None) -> int:
    """Every pick not yet answered that has a try left, three at a time."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    held()
    tasks = lf.tasks()
    lines, sha = read_lines()
    bound(OUT, sha)
    for t in (t for t in tasks if t["id"] in PAIRS):          # each task gets its treatment, checked before any call
        for arm in ARMS:
            section(t, arm, tasks, lines)
    planned = [c | {"lines_sha256": sha} for c in calls()]    # so a try used, too, names the lines it was used on
    with tempfile.TemporaryDirectory(prefix="okl-4bp-") as room:
        return paid.run(planned, lambda c: one(c, tasks, lines, sha, Path(room)), OUT, ident,
                        workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit)


# --- the reading -----------------------------------------------------------------------------------------

def rates(rows: list[dict[str, Any]], arm: str, key: str = "reached") -> dict[str, float]:
    """Each task's mean of `key` over its answered repeats in `arm`."""
    got: dict[str, list[float]] = {}
    for r in rows:
        if r["arm"] == arm and r.get(key) is not None:
            got.setdefault(r["id"], []).append(float(r[key]))
    return {i: round(mean(v), 3) for i, v in sorted(got.items())}


def filled(rows: list[dict[str, Any]], arm: str) -> dict[str, float]:
    """Reach by task with the rule for a task no repeat answered: a miss in a rewritten arm, a reach in plain."""
    got = rates(rows, arm)
    return {i: got.get(i, 1.0 if arm == "plain" else 0.0) for i in sorted(PAIRS)}


def reading(mean_gain: float, low: float, high: float) -> str:
    """One contrast's outcome on its interval: §4bn's rule, at the same bar."""
    if low > 0 and mean_gain >= BAR:
        return "supported"
    return "contradicted" if high < BAR else "inconclusive"


def contrast(a: dict[str, float], b: dict[str, float], ids: list[str], by: dict[str, dict[str, Any]],
             *, level: float, seed: str) -> dict[str, Any]:
    """b minus a over `ids`, paired by task, and with each grouping in `by` (a name and each task's group)
    resampled in place of tasks: tasks on one change, or of one lesson, are not independent."""
    diffs = [b[i] - a[i] for i in ids]
    low, high = rt.interval(diffs, level, seed)
    out: dict[str, Any] = {"tasks": len(ids), "mean": round(mean(diffs), 3), "interval": [low, high], "level": level,
                           "better": sum(d > 0 for d in diffs), "worse": sum(d < 0 for d in diffs)}
    for name, group_of in by.items():
        groups: dict[Any, list[float]] = {}
        for i in ids:
            groups.setdefault(group_of[i], []).append(b[i] - a[i])
        means = [mean(v) for v in groups.values()]
        out[f"by_{name}"] = {f"{name}s": len(means), "mean": round(mean(means), 3),
                             "interval": list(rt.interval(means, level, f"{seed}-{name}"))}
    return out


def steadiness(a: dict[str, float], b: dict[str, float], ids: list[str], lesson_of: dict[str, str],
               *, level: float, seed: str) -> dict[str, Any]:
    """How far a reading of *supported* leans on chance: in how many of `SEEDS` other seeds the interval's low
    end stays above zero, and whether it does with each lesson's tasks left out in turn."""
    diffs = [b[i] - a[i] for i in ids]
    held_up = sum(rt.interval(diffs, level, f"{seed}-seed{n}")[0] > 0 for n in range(SEEDS))
    without = {}
    for lesson in sorted(set(lesson_of.values())):
        rest = [b[i] - a[i] for i in ids if lesson_of[i] != lesson]
        if not rest:
            continue
        without[lesson] = {"mean": round(mean(rest), 3), "low": rt.interval(rest, level, f"{seed}-without")[0]}
    return {"low_end_above_zero_in_seeds": [held_up, SEEDS],
            "lessons_whose_removal_puts_the_low_end_at_or_under_zero": [k for k, v in without.items() if v["low"] <= 0],
            "without_each_lesson": without}


def after_the_run(rows: list[dict[str, Any]], reach: dict[str, dict[str, float]], tasks: list[dict[str, Any]],
                  by: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What an independent review of the result asked for, none of it stated before the run: how far each
    *supported* leans on a seed or on one lesson, the contrasts without the tasks whose writer read their own
    fix, the area split with the one-surface pairs moved, and which test lessons the wrong picks went to."""
    ids = sorted(PAIRS)
    pairs = {"two_case_minus_plain": ("plain", "two-case", "4bp-two-plain"),
             "two_case_minus_one_case": ("one-case", "two-case", "4bp-two-one")}
    out: dict[str, Any] = {name: steadiness(reach[a], reach[b], ids, by["lesson"], level=LEVEL, seed=seed)
                           for name, (a, b, seed) in pairs.items()}
    untold = [i for i in ids if i not in TOLD]
    out["without_the_tasks_whose_writer_read_their_own_fix"] = {"left_out": TOLD, "tasks": len(untold)} | {
        name: (c := contrast(reach[a], reach[b], untold, by, level=LEVEL, seed=seed + "-untold")) | {
            "reading": reading(c["mean"], *c["interval"])} for name, (a, b, seed) in pairs.items()}
    apart = [i for i in ids if PAIRS[i][1] == "other-area" and i not in ONE_SURFACE]
    near = [i for i in ids if i not in apart]
    out["area_split_with_the_one_surface_pairs_moved"] = {
        name: {"tasks": pick} | {arm: round(mean(reach[arm][i] for i in pick), 3) for arm in ARMS}
        for name, pick in (("other_area", apart), ("same_area_or_one_surface", near))}
    test = set(lessons(tasks))
    by_id = {t["id"]: t for t in tasks}
    all_tasks = lf.tasks()
    went: dict[str, dict[str, int]] = {arm: {} for arm in ARMS}
    for r in rows:
        for lesson in sorted((test - also_right(by_id[r["id"]], all_tasks)) & set(r["picked"] or [])):
            went[r["arm"]][lesson] = went[r["arm"]].get(lesson, 0) + 1
    out["wrong_picks_by_test_lesson"] = went
    return out


def score(write_receipt: bool) -> int:
    """Reach in each arm, the two contrasts and their readings, the slots the rewritten lines took, and the splits."""
    guard = run_guard.start()
    bound(OUT, read_lines()[1])
    rows, tasks = paid.answered(OUT), held()
    by = {"change": {t["id"]: change_of(t) for t in tasks}, "lesson": {t["id"]: t["lesson"] for t in tasks}}
    ids = sorted(PAIRS)
    share = {arm: sum(r["arm"] == arm for r in rows) / (len(ids) * REPEATS) for arm in ARMS}
    waiting = len(paid.left(calls(), OUT, ident, TRIES))
    complete = waiting == 0 and min(share.values()) >= FLOOR
    if not complete:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate
        # (lesson qz_judge_crash).
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(calls())} calls answered, {waiting} with a try left; "
              f"the least-answered arm has {min(share.values()):.2f} of its calls", file=sys.stderr)
    reach = {arm: filled(rows, arm) for arm in ARMS}
    wrong = {arm: rates(rows, arm, "wrong_test_lessons") for arm in ARMS}
    out: dict[str, Any] = {
        "section": "4bp", "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "pairs": {i: list(v) for i, v in sorted(PAIRS.items())}, "calls": len(rows), "of": len(calls()),
        "answered_share": {arm: round(v, 3) for arm, v in share.items()}, "repeats": REPEATS, "effort": EFFORT,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        "lines_sha256": sorted({r["lines_sha256"] for r in rows}),
        "reach": {arm: {"mean": round(mean(reach[arm].values()), 3),
                        "calls_reached": sum(bool(r["reached"]) for r in rows if r["arm"] == arm),
                        "calls": sum(r["arm"] == arm for r in rows)} for arm in ARMS},
        "per_task": {i: {arm: reach[arm][i] for arm in ARMS} for i in ids},
        "api_priced_usd": {"picks": paid.cost(OUT), "lines": paid.cost(WRITTEN)},
        "calls_with_no_answer": paid.no_answer(OUT),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "arm", "repeat", "okl_commit", "model", "models", "effort", "prompt_sha256",
                                        "lines_sha256", "rewritten", "picked", "reached", "wrong_test_lessons", "usd")} for r in rows],
    }
    if complete:
        two = contrast(reach["plain"], reach["two-case"], ids, by, level=LEVEL, seed="4bp-two-plain")
        second = contrast(reach["one-case"], reach["two-case"], ids, by, level=LEVEL, seed="4bp-two-one")
        out["two_case_minus_plain"] = two | {"reading": reading(two["mean"], *two["interval"])}
        out["two_case_minus_one_case"] = second | {"reading": reading(second["mean"], *second["interval"])}
        out["one_case_minus_plain"] = contrast(reach["plain"], reach["one-case"], ids, by, level=0.95, seed="4bp-one-plain")
        both = sorted(set(wrong["plain"]) & set(wrong["one-case"]) & set(wrong["two-case"]))
        out["wrong_test_lessons_in_the_ten"] = {
            arm: round(mean(wrong[arm].values()), 3) if wrong[arm] else None for arm in ARMS} | {
            "two_case_minus_plain": contrast(wrong["plain"], wrong["two-case"], both, by, level=0.95, seed="4bp-wrong"),
            "two_case_minus_one_case": contrast(wrong["one-case"], wrong["two-case"], both, by, level=0.95, seed="4bp-wrong-one")}
        for name, pick in (("other_area", [i for i in ids if PAIRS[i][1] == "other-area"]),
                           ("same_area", [i for i in ids if PAIRS[i][1] == "same-area"]),
                           ("plain_below_every_call", [i for i in ids if reach["plain"][i] < 1])):
            out[f"split_{name}"] = {"tasks": pick} | ({arm: round(mean(reach[arm][i] for i in pick), 3) for arm in ARMS} if pick else {})
        # Added after the run, from an independent review of the result: what the stated reading leans on.
        out["after_the_run"] = after_the_run(rows, reach, tasks, by)
    out = guard.stamp(out)          # a run whose code moved is marked not usable there; it never marks one usable
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"lesson-rule-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete else 2


def power(write_receipt: bool) -> int:
    """How often these tasks would read *supported* for a true gain at the bar, and for none. Each task's
    plain reach is drawn around what the four earlier picks found on it; a gain rescues the calls plain
    misses, at the one rate that makes the mean gain the bar."""
    guard = run_guard.start()
    held()
    ids = sorted(PAIRS)
    earlier = po.earlier_reach()
    base = {i: (sum(earlier[run].get(i, False) for run in earlier) + 0.5) / (len(earlier) + 1) for i in ids}
    rescue = BAR / mean(1 - p for p in base.values())
    rng = random.Random(f"{SEED}-power")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose

    def draw(p: float) -> float:
        return sum(rng.random() < p for _ in range(REPEATS)) / REPEATS

    def supported(gain: float) -> bool:
        diffs = [draw(p + (1 - p) * gain) - draw(p) for p in base.values()]
        n = len(diffs)
        means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(POWER_BOOT))
        low, high = means[int((1 - LEVEL) / 2 * POWER_BOOT)], means[min(POWER_BOOT - 1, int((1 + LEVEL) / 2 * POWER_BOOT))]
        return reading(mean(diffs), low, high) == "supported"

    out = guard.stamp({
        "section": "4bp-power", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "tasks": len(ids), "repeats": REPEATS,
        "plain_reach_assumed": {i: round(p, 3) for i, p in base.items()}, "mean_plain_reach_assumed": round(mean(base.values()), 3),
        "bar": BAR, "level": LEVEL, "draws": POWER_DRAWS, "boot": POWER_BOOT, "share_of_misses_rescued": round(rescue, 3),
        "power_for_a_gain_at_the_bar": round(sum(supported(rescue) for _ in range(POWER_DRAWS)) / POWER_DRAWS, 3),
        "supported_when_there_is_no_gain": round(sum(supported(0.0) for _ in range(POWER_DRAWS)) / POWER_DRAWS, 3),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    print(json.dumps(out, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"lesson-rule-power-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0


def main() -> int:
    """pairs, power, write, run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["pairs", "power", "write", "run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    if a.step == "pairs":
        tasks = held()
        print(json.dumps({"tasks": len(tasks), "lessons": lessons(tasks), "changes": len({change_of(t) for t in tasks}),
                          "pairs": {i: list(v) for i, v in sorted(PAIRS.items())}}, indent=1))
        return 0
    if a.step == "power":
        return power(a.receipt)
    if a.step == "write":
        return write(a.limit)
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
