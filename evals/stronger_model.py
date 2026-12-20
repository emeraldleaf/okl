"""REPORT §4br, pre-registered: does a stronger model choose and recognise the right lesson more often? (#538)

Every test of the review's two judgement steps ran them on Sonnet, with Haiku once as a cheaper checker.
More effort, pages and reworded lessons did not show a gain (§4bn, §4bp, §4bq). Handed the right lesson and
the change, Sonnet said "breaks" under half the time (§4bl). This runs both steps on the strongest model the
CLI reaches beside Sonnet, in one sitting, on §4bj's 43 graded tasks:

- **pick:** §4bl's pick of ten from every lesson in scope, with the change code first (§4bo);
- **check:** §4bl's check with the path question, on the task's right lesson and on a decoy drawn at random.

One call each, per task and model: 258 calls. The reading is made on the 30 tasks whose prompt does not give
the answer away, named before any call.

    python3 evals/stronger_model.py power [--receipt]
    python3 evals/stronger_model.py run [--limit N] [--strong opus]   # again to give each unanswered call its one more try
    python3 evals/stronger_model.py score [--receipt] [--strong opus]

`--strong` names the stronger model. §4br ran `fable`, which on this account draws on paid usage credits,
and it is paused; §4bs runs `opus`, which the subscription covers, with everything else the same.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

import default_read as dr
import lesson_finding as lf
import lesson_rule as lr
import paid_calls as paid
import pick_pages as pp
import review_graded as g
import run_guard
import sandbox as sb
import whole_input as wi

from okl import core

REPO = g.REPO
PRIVATE = REPO / "evals" / "bench" / "private" / "realwork"
OUT = PRIVATE / "stronger-model.jsonl"
EARLIER = "lesson-finding-20261117-0441.json"    # §4bl's receipt: what Sonnet did before, for the power alone
# The alias each call asks for and the model that must have written the answer. `claude -p --model fable`
# was answered by claude-fable-5-1 when this was written; claude-fable-5-2 is not a model the CLI takes.
MODELS = {"sonnet": "claude-sonnet-5-5", "fable": "claude-fable-5-1"}
CONTROL, STRONG = "sonnet", "fable"
SECTION = "4br"
# Each run this script makes: its section, the stronger model's alias and the model that must write its
# answers, and its rows. The control is Sonnet in each.
RUNS = {"fable": ("4br", "claude-fable-5-1", PRIVATE / "stronger-model.jsonl"),
        "opus": ("4bs", "claude-opus-5-5", PRIVATE / "stronger-model-opus.jsonl")}


def use(strong: str) -> None:
    """Point the script at one run: its section, its stronger model and its rows."""
    global SECTION, STRONG, MODELS, OUT
    SECTION, model, OUT = RUNS[strong]
    STRONG, MODELS = strong, {CONTROL: "claude-sonnet-5-5", strong: model}
BACKGROUND = "claude-haiku"   # the CLI makes a small call of its own on this model beside the one asked for
EFFORT, N = "medium", 10
WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED, TRIES = 3, 900, 3, 4538, 2
# A step is better on the stronger model when it gains at least BAR and the low ends of both intervals, one
# resampling changes and one resampling lessons, are at least CLEAR, so that no reading turns on one call
# (lesson reading-rule-not-on-the-smallest-step); and, for the catch, when it does not also flag the decoys
# more by over GUARD. It is no better when both intervals' tops are under BAR.
BAR, CLEAR, GUARD, FLOOR = 0.15, 0.05, 0.10, 0.9
POWER_DRAWS, POWER_BOOT = 1000, 1000
STEPS = ("picked", "flagged", "caught")
# Tasks where the prompt gives the answer away, found by an independent review of this plan before any call:
# the right lesson's text, as redacted, still states the task's own defect or fix (a lesson written from the
# incident, or amended from it), or the change itself names the lesson's id. Matching words is not judging,
# so the reading is made without them. They are run and reported all the same.
LEAKY = {
    "t01": "the lesson's text names an okl intake run, this task's own defect",
    "t09": "the lesson's fix was amended from this task's incident, and the clause is left in",
    "t11": "the lesson's fix was amended from this task's incident, and the clause is left in",
    "t12": "the lesson was written from this task's incident",
    "t13": "the lesson was written from this task's incident",
    "t19": "the lesson's text states this task's own fix",
    "t22": "the lesson names this task's fix, and the defect's file is not in the change",
    "t29": "the lesson names this task's fix, and the defect's file is not in the change",
    "t34": "the change itself names the lesson's id",
    "t40": "the lesson names this task's fix",
    "t41": "the lesson was written from this task's incident",
    "t42": "the lesson was written from this task's incident",
    "t46": "the lesson was written from this task's incident",
}


def decoy(task: dict[str, Any], tasks: list[dict[str, Any]]) -> str:
    """A lesson drawn at random, seeded, from the task's own list: never its right lesson, and never the
    right lesson of a graded task in the same pull request, which the change does break. §4bl's decoys were
    lessons its review had picked, and three of them were real breaks; a random lesson is a floor for false
    alarms that does not count a thorough checker's true finding against it."""
    right_here = {t["lesson"] for t in tasks if t["pr"] == task["pr"]}
    listed = sorted(i for i in pp.ids_in(lf.lessons_section(task)) if i not in right_here)
    return random.Random(f"{SEED}-decoy-{task['id']}").choice(listed)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose


def calls() -> list[dict[str, Any]]:
    """A pick, a check of the right lesson and a check of the decoy, per task and model; one seeded order,
    the two models mixed, so they share a sitting."""
    tasks = lf.tasks()
    out = []
    for t in tasks:
        wrong = decoy(t, tasks)
        for model in MODELS:
            out.append({"id": t["id"], "model": model, "kind": "pick", "role": "", "lesson": ""})
            out += [{"id": t["id"], "model": model, "kind": "check", "role": role, "lesson": lesson}
                    for role, lesson in (("right", t["lesson"]), ("decoy", wrong))]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def ident(c: dict[str, Any]) -> tuple[str, str, str, str]:
    """What makes a call one."""
    return c["id"], c["model"], c["kind"], c["role"]


def prompt(call: dict[str, Any], task: dict[str, Any]) -> str:
    """The one prompt a call sends: the same text whichever model reads it."""
    return fitted(call, task)[0]


def fitted(call: dict[str, Any], task: dict[str, Any]) -> tuple[str, int]:
    """The one prompt a call sends, and the room its change, and a check's files, shared (lesson_finding's rule).
    Fable's and Opus's context were not measured: each row records the context its model reported."""
    if call["kind"] == "pick":
        return lf.pick_text(lf.PICK, task, step1=core.REVIEW_STEPS[0], n=N, lessons=lf.lessons_section(task))
    return lf.check_text(task, lf.lesson_text(task, call["lesson"]), lf.PATHS)


def stranger(got: dict[str, Any], model: str) -> str | None:
    """Why a call's answer is not the asked-for model's, or None when it is: that model wrote something, and
    the only other model that did is the CLI's own background one. A share of the output would not do: on a
    short verdict the background call can write as much as the answer."""
    tokens = {m: n for m, n in (got.get("output_tokens") or {}).items() if isinstance(n, int) and n > 0}
    if not tokens.get(MODELS[model]):
        return f"{MODELS[model]} wrote nothing: {sorted(tokens)}"
    others = sorted(m for m in tokens if m != MODELS[model] and not m.startswith(BACKGROUND))
    return f"another model answered as well: {others}" if others else None


def one(call: dict[str, Any], task: dict[str, Any], room: Path) -> dict[str, Any]:
    """One call and its row. An answer counts only when the model asked for wrote it, and no other did
    but the CLI's background one."""
    text, fits = fitted(call, task)
    got = sb.ask([a.replace("{model}", call["model"]) for a in lf.ARGV], text, model=call["model"], effort=EFFORT,
                 timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    error = got.get("error") or stranger(got, call["model"])
    row = {**call, "okl_commit": run_guard.commit(), "effort": EFFORT, "models": got.get("models"),
           "output_tokens": got.get("output_tokens"), "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16],
           "usd": got.get("cost_usd") or 0.0, "error": error, "said": reply[-400:],
           "input_tokens": got.get("input_tokens"), "context_window": got.get("context_window"),
           **lf.seen(task, call["kind"], fits)}
    if call["kind"] == "pick":
        picked = pp.kept(lf.picked(reply), pp.ids_in(lf.lessons_section(task)), N)
        return row | {"picked": picked, "reached": None if picked is None else task["lesson"] in picked,
                      "ok": picked is not None}
    answer = dr.answer_in(reply)
    breaks = answer.get("breaks") if answer and isinstance(answer.get("breaks"), bool) else None
    return row | {"breaks": breaks, "ok": breaks is not None}


def stale(rows: list[dict[str, Any]], tasks: list[dict[str, Any]],
          planned: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Each answer whose prompt is not the one this checkout's plan sends for its call now, and each answer to a
    call the plan no longer holds. The score's other checks compare the rows with each other, so answers all made
    at one commit passed them after a later commit changed a prompt's input, and the receipt, which names today's
    inputs, read usable (the CodeRabbit sweep before 0.21.0). The prompt is built from the planned call, not from
    the row: rebuilt from the row's own lesson, an answer still matched after the plan drew its task another
    decoy (CodeRabbit on the follow-ups to #555)."""
    by_id = {t["id"]: t for t in tasks}
    plan = {ident(c): c for c in planned}
    now: dict[tuple[str, str, str], str] = {}        # the models are sent one prompt: build it once
    out = []
    for r in rows:
        call = plan.get(ident(r))
        if call is None:
            out.append(ident(r))
            continue
        key = (call["id"], call["kind"], call["lesson"])
        if key not in now:
            now[key] = hashlib.sha256(prompt(call, by_id[call["id"]]).encode()).hexdigest()[:16]
        if r.get("prompt_sha256") != now[key]:
            out.append(ident(r))
    return out


def run(limit: int | None) -> int:
    """Every call not yet answered that has a try left, three at a time. A file holding answers to prompts this
    plan no longer sends is refused before any call: a resume takes an answered call as done, so it would mix the
    two plans' answers and spend calls on a score that cannot be usable (CodeRabbit on the follow-ups to #555)."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    by_id = {t["id"]: t for t in lf.tasks()}
    if not set(LEAKY) < set(by_id):
        raise SystemExit("a task named as leaky is not one of the graded tasks")
    planned = calls()
    for c in planned:                                # each call gets its prompt, checked before any is sent
        prompt(c, by_id[c["id"]])
    old = stale(paid.answered(OUT), list(by_id.values()), planned)
    if old:
        print(f"{OUT.name} holds {len(old)} answers whose prompt is not the one this plan sends now, or whose call it "
              f"no longer makes ({old[:3]}): move the file aside to start again", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix=f"okl-{SECTION}-") as room:
        return paid.run(planned, lambda c: one(c, by_id[c["id"]], Path(room)), OUT, ident,
                        workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit)


# --- the reading -----------------------------------------------------------------------------------------

def outcomes(rows: list[dict[str, Any]], model: str, ids: list[str], *, against_strong: bool) -> dict[str, dict[str, float]]:
    """Per task, for `model`: whether its ten held the right lesson (picked), whether its check of the
    right lesson said "breaks" (flagged), both at once (caught), and whether its check of the decoy said
    "breaks". A call with no answer is filled against the stronger model, or in its favour: a reading must
    hold under the fill that leans against it, so a gap in the rows can make neither a gain nor a null."""
    lose = (model == STRONG) == against_strong       # this model is the one the fill leans against
    miss, hit = (0.0, 1.0) if lose else (1.0, 0.0)
    got: dict[str, dict[str, float]] = {i: {} for i in ids}
    for r in rows:
        if r["model"] != model or r["id"] not in got:
            continue
        if r["kind"] == "pick" and r.get("reached") is not None:
            got[r["id"]]["picked"] = float(r["reached"])
        if r["kind"] == "check" and r.get("breaks") is not None:
            got[r["id"]]["flagged" if r["role"] == "right" else "decoy"] = float(r["breaks"])
    for v in got.values():
        v.setdefault("picked", miss)
        v.setdefault("flagged", miss)
        v.setdefault("decoy", hit)                   # a false alarm is the loss on a decoy
        v["caught"] = float(v["picked"] and v["flagged"])
    return got


def reading(gain: float, lows: tuple[float, float], highs: tuple[float, float], decoy_excess: float = 0.0) -> str:
    """One step's outcome, fixed before any call. `lows` and `highs` are the ends of the two intervals, by
    change and by lesson; `decoy_excess` is how much more often the stronger model flagged the decoys."""
    # The decoy excess is a difference of two shares, so 12 of 30 less 9 of 30 comes out a hair over 0.10.
    if gain >= BAR and min(lows) >= CLEAR and decoy_excess <= GUARD + 1e-9:
        return "better"
    return "no better" if max(highs) < BAR else "inconclusive"


def step_reading(rows: list[dict[str, Any]], ids: list[str], by: dict[str, dict[str, Any]], step: str) -> dict[str, Any]:
    """`step`, the stronger model minus the control over `ids`, read under the fill that leans against each
    outcome: *better* must hold with gaps counted against the stronger model, *no better* with gaps counted
    for it. Anything else is inconclusive."""
    out: dict[str, Any] = {}
    seen = {}
    for name, against in (("gaps_against_the_stronger_model", True), ("gaps_for_the_stronger_model", False)):
        a = outcomes(rows, CONTROL, ids, against_strong=against)
        b = outcomes(rows, STRONG, ids, against_strong=against)
        c = lr.contrast({i: a[i][step] for i in ids}, {i: b[i][step] for i in ids}, ids, by, level=0.95, seed=f"{SECTION}-{step}")
        excess = (mean(b[i]["decoy"] for i in ids) - mean(a[i]["decoy"] for i in ids)) if step == "caught" else 0.0
        seen[name] = reading(c["by_change"]["mean"], (c["by_change"]["interval"][0], c["by_lesson"]["interval"][0]),
                             (c["by_change"]["interval"][1], c["by_lesson"]["interval"][1]), excess)
        out[name] = c | {"decoy_excess": round(excess, 3), "reads": seen[name]}
    worst, best = seen["gaps_against_the_stronger_model"], seen["gaps_for_the_stronger_model"]
    out["reading"] = "better" if worst == "better" else "no better" if best == "no better" else "inconclusive"
    return out


def score(write_receipt: bool) -> int:
    """Each step on each model, the stronger model minus the control with its reading, the decoys, and cost."""
    guard = run_guard.start()
    tasks = lf.tasks()
    ids = [t["id"] for t in tasks]
    clean = [i for i in ids if i not in LEAKY]
    rows = paid.answered(OUT)
    planned = calls()
    by = {"change": {t["id"]: lr.change_of(t) for t in tasks}, "lesson": {t["id"]: t["lesson"] for t in tasks}}
    cells = [(m, k, r) for m in MODELS for k, r in (("pick", ""), ("check", "right"), ("check", "decoy"))]
    share = {" ".join(x for x in cell if x): sum((r["model"], r["kind"], r["role"]) == cell for r in rows)
             / sum((c["model"], c["kind"], c["role"]) == cell for c in planned) for cell in cells}
    waiting = len(paid.left(planned, OUT, ident, TRIES))
    hashes: dict[tuple[str, str, str], set[str]] = {}
    for r in rows:
        hashes.setdefault((r["id"], r["kind"], r["role"]), set()).add(r["prompt_sha256"])
    same_prompts = all(len(v) == 1 for v in hashes.values())
    tokens: dict[str, dict[str, int]] = {m: {} for m in MODELS}
    for r in rows:
        for name, n in (r.get("output_tokens") or {}).items():
            tokens[r["model"]][name] = tokens[r["model"]].get(name, 0) + (n if isinstance(n, int) else 0)
    # All answers from one commit: a run started again after the prompts changed would mix two protocols
    # wherever both models had already answered a pair, which the per-pair hash cannot see.
    one_commit = len({r.get("okl_commit") for r in rows}) <= 1
    one_model = all(MODELS[m] in tokens[m] and all(MODELS[m] in (r.get("models") or []) for r in rows if r["model"] == m)
                    for m in MODELS)
    old = stale(rows, tasks, planned)   # and that one commit's prompts are the ones sent now, whose inputs the receipt names
    complete = waiting == 0 and min(share.values()) >= FLOOR and same_prompts and one_model and one_commit and not old
    if not complete:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate
        # (lesson qz_judge_crash).
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(planned)} calls answered, {waiting} with a try left; "
              f"the least-answered cell has {min(share.values()):.2f} of its calls; the two models read the same "
              f"prompts: {same_prompts}; each alias was answered by its one model: {one_model}; every answer from one "
              f"commit: {one_commit}; every answer's prompt is the one sent now: {not old}", file=sys.stderr)
    plain = {m: outcomes(rows, m, ids, against_strong=True) for m in MODELS}

    def table(which: list[str]) -> dict[str, Any]:
        return {m: {k: [int(sum(plain[m][i][k] for i in which)), len(which)] for k in (*STEPS, "decoy")} for m in MODELS}

    out: dict[str, Any] = {
        "section": SECTION, "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "asked_for": MODELS, "output_tokens_on_answered_calls": tokens, "effort": EFFORT, "calls": len(rows), "of": len(planned),
        "input": wi.VERSION, "context": {m: wi.context_of(r for r in rows if r["model"] == m) for m in MODELS},
        "answered_share": {k: round(v, 3) for k, v in share.items()}, "same_prompts": same_prompts,
        "answers_whose_prompt_is_not_the_one_sent_now": len(old),
        "left_out_of_the_reading": LEAKY, "counts_on_the_clean_tasks": table(clean), "counts_on_all_tasks": table(ids),
        "api_priced_usd": {m: {k: round(sum(r.get("usd") or 0.0 for r in paid.of_calls(OUT, planned, ident)
                                            if r["model"] == m and r["kind"] == k), 2)
                               for k in ("pick", "check")} for m in MODELS},
        "api_priced_usd_beside": paid.cost_beside(OUT, planned, ident),   # an earlier run's rows
        "calls_with_no_answer": paid.no_answer(OUT, planned, ident),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "model", "kind", "role", "lesson", "okl_commit", "models", "output_tokens",
                                        "effort", "prompt_sha256", "picked", "reached", "breaks", "usd")} for r in rows],
    }
    if complete:
        first = [t["id"] for t in tasks if not t["in_sample"] and t["id"] not in LEAKY]
        out["on_the_clean_tasks"] = {step: step_reading(rows, clean, by, step) for step in STEPS}
        out["on_all_tasks"] = {step: step_reading(rows, ids, by, step) for step in STEPS}
        out["clean_and_lesson_written_before_the_change"] = {"tasks": first} | {
            step: step_reading(rows, first, by, step) for step in STEPS}
        d = lr.contrast({i: plain[CONTROL][i]["decoy"] for i in ids}, {i: plain[STRONG][i]["decoy"] for i in ids}, ids, by,
                        level=0.95, seed=f"{SECTION}-decoy")
        out["decoy_flagged_stronger_minus_control"] = d
        out["per_task"] = {i: {m: {k: int(plain[m][i][k]) for k in (*STEPS, "decoy")} for m in MODELS} for i in ids}
        out["api_priced_usd_a_call"] = {m: {k: round(mean(r.get("usd") or 0.0 for r in rows if r["model"] == m and r["kind"] == k), 3)
                                            for k in ("pick", "check")} for m in MODELS}
    out = guard.stamp(out)          # a run whose code moved is marked not usable there; it never marks one usable
    print(json.dumps({k: v for k, v in out.items() if k not in ("rows", "per_task")}, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"stronger-model-{SECTION}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete and out.get("usable") is not False else 2      # the guard may have marked it since


def power(write_receipt: bool) -> int:
    """How often the catch on the clean tasks would read *better*, *no better* or neither, for a true gain
    and for none. Each task's catch on Sonnet is drawn at the rate §4bl's pick of ten and path check gave
    together on those tasks, a missing answer counted as a miss; the stronger model's is that rate plus the
    gain, drawn apart, which is the cautious case: outcomes two models share on a task would move together."""
    guard = run_guard.start()
    tasks = [t for t in lf.tasks() if t["id"] not in LEAKY]
    change, lesson = [lr.change_of(t) for t in tasks], [t["lesson"] for t in tasks]
    rows = json.loads(lr.committed(REPO / "evals" / "results" / EARLIER))["rows"]     # as committed, as pick_pages reads it
    reached = {r["id"]: bool(r["reached"]) for r in rows if r.get("kind") == "pick" and r["variant"] == "n10"}
    flagged = {r["id"]: bool(r["breaks"]) for r in rows
               if r.get("kind") == "check" and r["variant"] == "sonnet-paths" and r["role"] == "right"}
    base = mean(float(reached.get(t["id"], False) and flagged.get(t["id"], False)) for t in tasks)
    rng = random.Random(f"{SEED}-power")  # noqa: S311  # NOSONAR - seeded, reproducible on purpose

    def ends(groups: list[Any], diffs: list[float]) -> tuple[float, float, float]:
        by: dict[Any, list[float]] = {}
        for key, d in zip(groups, diffs, strict=True):
            by.setdefault(key, []).append(d)
        means = [mean(v) for v in by.values()]
        n = len(means)
        boot = sorted(sum(rng.choices(means, k=n)) / n for _ in range(POWER_BOOT))
        return mean(means), boot[int(0.025 * POWER_BOOT)], boot[min(POWER_BOOT - 1, int(0.975 * POWER_BOOT))]

    def reads(gain: float) -> str:
        diffs = [float(rng.random() < base + gain) - float(rng.random() < base) for _ in tasks]
        by_change, by_lesson = ends(change, diffs), ends(lesson, diffs)
        return reading(by_change[0], (by_change[1], by_lesson[1]), (by_change[2], by_lesson[2]))

    def shares(gain: float) -> dict[str, float]:
        got = [reads(gain) for _ in range(POWER_DRAWS)]
        return {k: round(got.count(k) / len(got), 3) for k in ("better", "no better", "inconclusive")}

    out = guard.stamp({
        "section": f"{SECTION}-power", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "from": EARLIER, "tasks": len(tasks),
        "changes": len(set(change)), "lessons": len(set(lesson)), "catch_on_sonnet_assumed": round(base, 3),
        "bar": BAR, "clear": CLEAR, "draws": POWER_DRAWS, "boot": POWER_BOOT,
        "for_a_gain_of": {str(gain): shares(gain) for gain in (0.0, 0.15, 0.25, 0.35, 0.45)},
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    print(json.dumps(out, indent=1))
    if write_receipt:
        dest = REPO / "evals" / "results" / f"stronger-model-power-{SECTION}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0


def main() -> int:
    """power, run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["power", "run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    ap.add_argument("--strong", choices=sorted(RUNS), default="fable", help="the stronger model: §4br fable, §4bs opus")
    a = ap.parse_args()
    use(a.strong)
    if a.step == "power":
        return power(a.receipt)
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
