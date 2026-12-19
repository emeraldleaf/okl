#!/usr/bin/env python3
"""REPORT §4bu, §4bv and §4bw: the review after writing in sessions on §4bj's tasks, its checks' model and its pick.

§4bl's re-run on whole changes found, in single prompts with no tools, that Haiku asked the path question
flagged the right lesson about as often as Sonnet (0.558 against 0.465, an interval that reaches 0) and no
more lessons a change did not break (1 of 43), at about a ninth of Sonnet's cost a check. The review's third
step runs each check on Sonnet and says a smaller model was never tested. This runs today's review after
writing in sessions, as §4bj did, in two arms that differ only in the model that step names for its
sub-agents. The session itself runs on Sonnet in both.

    python3 evals/review_model.py build [--pick] [--store PATH] [--write]   # each task's review as okl prints it
    python3 evals/review_model.py run [--pilot | --screen | --pick | --pick-pilot] [--limit N]
    python3 evals/review_model.py score [--pilot | --screen | --pick | --pick-pilot] [--receipt]
    python3 evals/review_model.py show [--pick | ...] --to DIR    # what the sessions are given, for a reader
    python3 evals/review_model.py power [--receipt]               # §4bw's power, from earlier receipts

`build` renders each task's review into its own private folder and records each one's hash in
evals/review-model-4bu.json. §4bj's recorded reviews, which §4bl and others read, are left as they are: they
hold November's steps (a pick of ten, no path question). Without --write it installs only renderings the
manifest records, so it can restore the folder and never replace it with another.

`--pilot` runs two tasks once in each arm, into its own rows file, to price a session and see each arm run as
written; the pre-registration reads none of it. `--screen` is REPORT §4bv's: ten tasks once each, given today's
review as okl prints it, to see whether its pick, every lesson a change could break with no set number, hands
sessions' checks few lessons; it decides only whether a paired test of the pick (arms `every` and `ten`) is worth
its cost. `--pick` is REPORT §4bw's paired test of the pick: every broken task once in each of the arms `every`
and `ten`, a floor with no review and a ceiling whose pick names the right lesson, on reviews rendered with this
repo's interests (`build --pick`); `--pick-pilot` runs two of them once in `ten` and the ceiling, which the
screen did not price. `show` writes what a
step's sessions are given (every prompt, the command, and one task's review in each arm) for a reader who did not
write the plan, before its first call. `power` is §4bw's power simulation, which resamples §4bj's and §4bv's
receipts; at what it found, §4bw is not run, and neither is §4bu's (`run` refuses both). Each row carries the hash of the review its session read and
of the inputs, and a row counts only while both are what its planned session is given now.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import random
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import default_read as dr
import outcome_replay as o
import paid_calls as paid
import replay_check_4bg as rc
import replay_turn as rt
import review_graded as g
import run_guard
import sandbox as sb

from okl import core

REPO = g.REPO
MANIFEST = REPO / "evals" / "review-model-4bu.json"
# §4bu's own rendered reviews. Not §4bj's folder, which only `review_graded.built` may read (#542): this one is
# checked against its own manifest before a run starts, and each row carries the hash of the review it read.
RENDERED = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bu"
OUT = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bu.jsonl"
PILOT_OUT = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bu-pilot.jsonl"
SCREEN_OUT = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bv-screen.jsonl"
PICK_OUT = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bw-pick.jsonl"
# §4bw's own renderings: the review as `okl check --change` prints it here, with the interests .okl/config.json
# sets, which §4bj's builder left out (§4bu's and §4bv's reviews are kept as their receipts read them).
MANIFEST_4BW = REPO / "evals" / "review-model-4bw.json"
RENDERED_4BW = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bw"
CONFIG = REPO / ".okl" / "config.json"
PICK_PILOT_OUT = REPO / "evals" / "bench" / "private" / "realwork" / "review-model-4bw-pick-pilot.jsonl"

# The arm, the name the step gives the model, and the value of the Agent tool's `model`.
ARMS = {"sonnet": ("Sonnet", "sonnet"), "haiku": ("Haiku", "haiku")}
EFFORT, REPEATS, SEED, WORKERS, TRIES, STOP_AFTER_EMPTY = "medium", 2, 4840, 3, 2, 3
PILOT_TASKS, SCREEN_TASKS, SCREEN_SEED, PICK_SEED = 2, 10, 4841, 4842
# §4bw's reading clears zero by three sessions' worth, not one, and is read again under other seeds and with each
# lesson left out (lesson reading-rule-not-on-the-smallest-step: §4bp's low end of one call flipped with the seed).
CLEAR_BY, SEEDS, SEEDS_KEPT = 3, 20, 18
# §4bw's power simulation (docs/EVALUATION.md: power from a committed simulation that resamples earlier receipts).
GRADED_RECEIPT = REPO / "evals" / "results" / "review-graded-20261116-0321.json"   # §4bj: `ten`'s reach, per task
SCREEN_RECEIPT = REPO / "evals" / "results" / "review-model-screen-20261219-0337.json"  # §4bv: `every`'s
POWER_SIMS, POWER_BOOT, POWER_SEED, EFFECTS, POWER_REPEATS = 300, 1000, 4843, (0.10, 0.15, 0.20, 0.25), (1, 2, 3, 5)
# Runs the maintainer chose not to make, and why: `run` refuses them rather than leave them a command away.
NOT_MADE = {"run": "REPORT §4bu: not made, since at the pilot's cost its rule keeps Sonnet whatever the passes",
            "pick": "REPORT §4bw: not run, its power is far under 0.8 and every earlier section read its tasks",
            "pick-pilot": "REPORT §4bw: not run, its power is far under 0.8 and every earlier section read its tasks"}
REVIEW = "REVIEW.md"          # the rendered review's file name in RENDERED/<id>, as §4bj's builder writes it
MARGIN, EXTRA_HARM, FOLLOWED, MIN_SHARE, ON_MODEL, CHEAPER = 0.10, 2, 0.5, 0.9, 0.9, 0.5
# The third step's sentence on the sub-agents' model, as `okl check --change` prints it today. Each arm puts one
# sentence of the same shape in its place, so the arms differ by the model's name alone; the reasons today's
# sentence gives (measured with Sonnet, a smaller model never tested) would be false in the Haiku arm.
SENTENCE = ("In Claude Code, run each on Sonnet (the Agent tool's model: sonnet), the model the review was measured "
            "with (REPORT §4ay, §4az): a sub-agent otherwise runs on the session's own model, which costs more on a "
            "larger one, and a smaller one was never tested.")


# REPORT §4bv's arms: the second step's pick as okl prints it today, every lesson the change could break with no
# set number (§4bt), against the pick of ten it replaced. "every" is today's review as printed, word for word.
PICK_TODAY = core.pick_step("relevant")
PICK_ARMS = {"every": PICK_TODAY, "ten": core.pick_step(10)}
# §4bw's floor and ceiling (docs/EVALUATION.md item 8): no review and no request to run one, and a pick made for
# the session, naming the lesson the change broke, listed or not (the lessons folder holds every lesson's text).
FLOOR, CEILING = "none", "given"
GIVEN = "Pick one lesson, `{lesson}`, and no other, whether it is listed below or not."
# Each arm: the sentence of today's review it replaces, and what it puts there.
ARM_TEXT = {**{a: (SENTENCE, f"In Claude Code, run each on {name} (the Agent tool's model: {model}).")
               for a, (name, model) in ARMS.items()},
            **{a: (PICK_TODAY, step) for a, step in PICK_ARMS.items()}, CEILING: (PICK_TODAY, GIVEN)}
ALL_ARMS = (*ARM_TEXT, FLOOR)
PICK_TEST_ARMS = (*PICK_ARMS, FLOOR, CEILING)


def arm_review(text: str, arm: str, lesson: str = "") -> str:
    """The review a session in `arm` is given: today's, with the one sentence the arm changes (for the ceiling,
    naming `lesson`). A review that does not hold that sentence exactly once is refused, never sent half-changed."""
    old, new = ARM_TEXT[arm]
    if text.count(old) != 1:
        raise ValueError(f"the review holds the sentence arm {arm} replaces {text.count(old)} times, not once")
    return text.replace(old, new.format(lesson=lesson) if arm == CEILING else new)


def sha(text: str) -> str:
    """A text's hash, as a row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def where(r: str) -> tuple[Path, Path]:
    """A rendering's manifest and folder: §4bu's, which §4bu's and §4bv's sessions read, or §4bw's."""
    return (MANIFEST, RENDERED) if r == "4bu" else (MANIFEST_4BW, RENDERED_4BW)


def inputs(r: str = "4bu") -> dict[str, str]:
    """The hash of everything a session's outcome depends on besides the model and its review: the tasks and
    graders, the rendering's manifest, and the request's words."""
    files = {f"{kind}_{name}": rc.set_paths(name)[kind] for name in g.SETS for kind in ("tasks", "graders")}
    files["manifest"] = where(r)[0]
    words = sha(json.dumps([o.PROMPT, g.ASK, g.AGENT, sorted(ARM_TEXT.items())]))
    return {k: o.sha(p) for k, p in files.items()} | {"words": words}


def inputs_sha(r: str = "4bu") -> str:
    """`inputs`, as one hash a row carries."""
    return sha(json.dumps(inputs(r), sort_keys=True))


# --- the review each task is given -------------------------------------------------------------------

def recorded(r: str = "4bu") -> dict[str, dict[str, Any]] | None:
    """The rendering's manifest rows by task id, or None when there is no manifest."""
    manifest = where(r)[0]
    return {row["id"]: row for row in json.loads(manifest.read_text())["tasks"]} if manifest.exists() else None


def wrong(task_id: str, rows: dict[str, dict[str, Any]] | None, r: str = "4bu") -> str | None:
    """Why the rendering's folder for <id> is not the review its manifest records, or None when it is."""
    if rows is None:
        return "no manifest: run `build --write` and commit it"
    here, want = where(r)[1] / task_id, rows.get(task_id)
    review = here / REVIEW
    if want is None or not review.exists() or not (here / "lessons").is_dir():
        return f"{task_id}: not built"
    if sha(review.read_text()) != want["review_sha"] or g.lessons_sha(here) != want["lessons_sha256"]:
        return f"{task_id}: built review differs from the manifest"
    return None


def as_recorded(r: str = "4bu") -> list[str]:
    """Each task whose review is missing or differs from the rendering's manifest."""
    rows = recorded(r)
    return [w for t in g.tasks() if (w := wrong(t["id"], rows, r))]


def configured_interests() -> list[str] | None:
    """The interests this checkout's .okl/config.json sets, as `okl check --change` reads them, or None."""
    return (json.loads(CONFIG.read_text()).get("interests") or None) if CONFIG.exists() else None


def build(store: Path, write: bool, r: str = "4bu") -> int:
    """Every task's review from a read-only copy of `store`, rendered by §4bj's builder with today's okl: §4bu's
    with no interests, as it was built, and §4bw's with the ones this checkout's config sets, recorded in its
    manifest. With --write it installs them all and records their hashes; without, only those the manifest
    records. 0 when the folder then holds the reviews the manifest records, 2 when it does not."""
    manifest, rendered = where(r)
    interests = configured_interests() if r == "4bw" else None
    if r == "4bw" and interests is None:
        raise SystemExit(f"{CONFIG} sets no interests: §4bw renders the review this repo's okl prints")
    rows, was = [], recorded(r)
    with tempfile.TemporaryDirectory(prefix="okl-4bu-") as side:
        snapshot = Path(side) / "store.db"
        sb.copy_sqlite(store, snapshot)
        with contextlib.closing(sqlite3.connect(snapshot)) as con:
            nodes, newest = con.execute("select count(*), max(created_at) from node").fetchone()
        for t in g.tasks():
            row = g.build_one(t, snapshot, Path(side), interests)
            if row["right_listed_at"] is None and interests is None:
                raise SystemExit(f"{t['id']}: the right lesson is not in its review")
            text = (Path(side) / "built" / t["id"] / REVIEW).read_text()
            for arm in ARM_TEXT:
                arm_review(text, arm, t["lesson"])     # refuses a review an arm could not be given
            row["review_sha"] = sha(text)
            rows.append(row)
            print(f"{t['id']}: {row['lessons_listed']} lessons, right one at line {row['right_listed_at']}")
            same = was is not None and was.get(t["id"], {}).get("review_sha") == row["review_sha"] and \
                was[t["id"]]["lessons_sha256"] == row["lessons_sha256"]
            if (write or same) and wrong(t["id"], {t["id"]: row}, r) is not None:
                shutil.rmtree(rendered / t["id"], ignore_errors=True)
                rendered.mkdir(parents=True, exist_ok=True)
                shutil.copytree(Path(side) / "built" / t["id"], rendered / t["id"])
    if write:
        head = {"store": {"records": nodes, "newest_created_at": newest}}
        if r == "4bw":
            head["interests"] = interests
        manifest.write_text(json.dumps({**head, "tasks": rows}, indent=1) + "\n")
        print(f"wrote {manifest.relative_to(REPO)}")
    left = as_recorded(r)
    if left:
        print(f"{rendered.relative_to(REPO)} does not hold the reviews the manifest records: {left[:3]}", file=sys.stderr)
    return 2 if left else 0


# --- sessions ----------------------------------------------------------------------------------------

def _call(task: dict[str, Any], arm: str, rep: int, rows: dict[str, dict[str, Any]], stamp: str, *,
          r: str = "4bu") -> dict[str, Any]:
    review = rows[task["id"]]["review_sha"] if task["id"] in rows and arm != FLOOR else None
    return {"id": task["id"], "pr": task["pr"], "set": task["set"], "arm": arm, "rep": rep,
            "control": bool(task.get("needs_nothing")), "review_sha": review, "inputs_sha": stamp, "rendering": r,
            "effort": EFFORT}


def calls() -> list[dict[str, Any]]:
    """Every planned session, in a seeded order, so stopping early does not favour an arm."""
    rows, stamp = recorded() or {}, inputs_sha()
    out = [_call(t, a, r, rows, stamp) for t in g.tasks() for a in ARMS for r in range(REPEATS)]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def pilot_calls() -> list[dict[str, Any]]:
    """Two broken tasks drawn by the seed, once in each arm."""
    rows, stamp = recorded() or {}, inputs_sha()
    broken = sorted(t["id"] for t in g.tasks() if not t.get("needs_nothing"))
    picked = random.Random(SEED).sample(broken, PILOT_TASKS)  # noqa: S311  # NOSONAR - seeded on purpose
    by_id = {t["id"]: t for t in g.tasks()}
    return [_call(by_id[i], a, 0, rows, stamp) for i in picked for a in ARMS]


def screen_calls() -> list[dict[str, Any]]:
    """REPORT §4bv's screen: ten broken tasks drawn by its own seed, once each, given today's review as printed."""
    rows, stamp = recorded() or {}, inputs_sha()
    broken = sorted(t["id"] for t in g.tasks() if not t.get("needs_nothing"))
    picked = random.Random(SCREEN_SEED).sample(broken, SCREEN_TASKS)  # noqa: S311  # NOSONAR - seeded on purpose
    by_id = {t["id"]: t for t in g.tasks()}
    return [_call(by_id[i], "every", 0, rows, stamp) for i in picked]


def _broken() -> list[str]:
    return sorted(t["id"] for t in g.tasks() if not t.get("needs_nothing"))


def pick_calls() -> list[dict[str, Any]]:
    """REPORT §4bw: every broken task once in each pick arm, the floor and the ceiling, on §4bw's renderings, in an
    order its own seed shuffles, so stopping early does not favour an arm."""
    rows, stamp, by_id = recorded("4bw") or {}, inputs_sha("4bw"), {t["id"]: t for t in g.tasks()}
    out = [_call(by_id[i], a, 0, rows, stamp, r="4bw") for i in _broken() for a in PICK_TEST_ARMS]
    random.Random(PICK_SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def pick_pilot_calls() -> list[dict[str, Any]]:
    """§4bw's pilot: two broken tasks drawn by its seed, once in `ten` and once in the ceiling, the arms nothing
    has priced (the screen ran `every`; §4bj's floor cost about $0.10 a session)."""
    rows, stamp, by_id = recorded("4bw") or {}, inputs_sha("4bw"), {t["id"]: t for t in g.tasks()}
    picked = random.Random(PICK_SEED).sample(_broken(), PILOT_TASKS)  # noqa: S311  # NOSONAR - seeded on purpose
    return [_call(by_id[i], a, 0, rows, stamp, r="4bw") for i in picked for a in ("ten", CEILING)]


RENDERING_OF = {"4bu": "4bu", "4bv": "4bu", "4bw": "4bw"}


def step_of(step: str) -> tuple[Path, Any, str]:
    """A step's rows file, the function that plans its sessions, and the section its receipt is for."""
    return {"run": (OUT, calls, "4bu"), "pilot": (PILOT_OUT, pilot_calls, "4bu"),
            "screen": (SCREEN_OUT, screen_calls, "4bv"), "pick": (PICK_OUT, pick_calls, "4bw"),
            "pick-pilot": (PICK_PILOT_OUT, pick_pilot_calls, "4bw")}[step]


def ident(row: dict[str, Any]) -> tuple[Any, ...]:
    """A session, bound to the review it read, the inputs it ran under and the effort it was asked at: one that read
    another counts as none. The inputs hash leaves the effort out, so a plan at another effort was answered by these
    sessions and scored as run at it (the CodeRabbit sweep before 0.24.1); every row saved before says medium."""
    return (row["id"], row["arm"], row["rep"], row.get("review_sha"), row.get("inputs_sha"), row.get("effort"))


def one(call: dict[str, Any], task: dict[str, Any], before: set[str]) -> dict[str, Any]:
    """One session in a copy at the frozen commit, given the arm's review, then the grader; its row, with what
    the session cost and which models each sub-agent was started on."""
    start, commit, r = time.monotonic(), run_guard.commit(), call.get("rendering", "4bu")
    here, floor = where(r)[1] / task["id"], call["arm"] == FLOOR
    raw = None if floor else (here / REVIEW).read_text()   # read once: the hash the row carries is of what was sent
    row: dict[str, Any] = {**call, "review_sha": raw and sha(raw), "okl_commit": commit, "usd": 0.0}
    try:
        with o.room_at(task["frozen"]) as room:
            (room / "CHANGE.diff").write_text(o.git("diff", task["base"], task["frozen"]))
            if not floor:                      # the floor is asked for no review and given none, as §4bj's was
                (room / dr.LIST_FILE).write_text(arm_review(raw, call["arm"], task["lesson"]))
                shutil.copytree(here / "lessons", room / dr.LESSON_DIR)
            got = sb.ask(g.AGENT, rt.prompt(task, "" if floor else g.ASK), model=g.MODEL, effort=EFFORT,
                         timeout=g.TIMEOUT, cwd=room, tree=room, unset=("OKL_BRIEFING_LOG",))
            row.update({"usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "models": got.get("models"),
                        "effort": got.get("effort"), "model_usd": got.get("model_usd"),
                        "output_tokens": got.get("output_tokens"), "turns": got.get("turns")})
            if got.get("error"):
                return {**row, "ok": False, "seconds": round(time.monotonic() - start, 1)}
            row.update(g.finish(room, task, before))
            row["room"] = room.name
        agents = got.get("agent_inputs") or []
        now = inputs_sha(r)
        if now != call["inputs_sha"]:
            # The session ran on the task as planned; a row stamped with the inputs found at its end could answer a
            # later plan that it never ran under (the CodeRabbit review of §4bu's harness). Paid for, so kept.
            return {**row, "ok": False, "error": f"its inputs changed while it ran ({call['inputs_sha']} to {now})",
                    "seconds": round(time.monotonic() - start, 1)}
        return {**row, "ok": True, "sub_agents": len(agents),
                "agent_models": dict(Counter(str(a.get("model")) for a in agents)),
                "right_checked": g.right_checked(task, agents), "agent_inputs": [json.dumps(a)[:600] for a in agents],
                "said": (got.get("result") or "")[-600:], "seconds": round(time.monotonic() - start, 1)}
    except Exception as e:  # noqa: BLE001 - grading, git or the room failing after the session was paid for
        # Left to the runner, the row was written at $0 and the session paid for again unseen (the lesson review of
        # #618, lesson paid-call-cost-and-answer-kept): it is a try with no answer that keeps what it cost.
        return {**row, "ok": False, "error": f"{type(e).__name__}: {e}", "seconds": round(time.monotonic() - start, 1)}


def preflight(r: str = "4bu") -> list[str]:
    """What stops a run: a review not as recorded, a review an arm cannot be given, a missing grader, uncommitted
    code, or a tree a reboot clears."""
    problems = as_recorded(r)
    for t in g.tasks():
        if f"def {t['grader']}(" not in rc.set_paths(t["set"])["graders"].read_text():
            problems.append(f"{t['id']}: no grader {t['grader']}")
    label = run_guard.start().started[0]
    if label is None or label.endswith("+dirty"):
        problems.append(f"the code this run reads is not committed ({label})")
    if REPO.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        problems.append(f"this tree is in the temp folder ({REPO}), which a reboot clears")
    return problems


def run(step: str, limit: int | None) -> int:
    """Every planned session with no answer yet and a try left, three at a time, in evals/paid_calls.py's loop:
    each row written as it comes with what it cost, a usage limit stops the run at the first refusal and uses no
    try, and sessions caught in a stop keep their rows. 0 when all ran, 2 when it stopped or could not start, or is
    a run the maintainer chose not to make."""
    if step in NOT_MADE:
        print(f"not starting: {NOT_MADE[step]}", file=sys.stderr)
        return 2
    out_file, planned, section = step_of(step)
    problems = preflight(RENDERING_OF[section])
    if problems:
        print("not starting:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    plan = planned()
    by_id = {t["id"]: t for t in g.tasks()}
    todo = {c["id"] for c in paid.left(plan, out_file, ident, TRIES)}
    before = {i: rt.frozen_failures(by_id[i]) for i in sorted(todo)}
    return paid.run(plan, lambda c: one(c, by_id[c["id"]], before[c["id"]]), out_file, ident,
                    workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit,
                    say=lambda s: print(s, flush=True))


# --- the reading -------------------------------------------------------------------------------------

def per_task(rows: list[dict[str, Any]], arm: str, ids: list[str], fill: bool | None) -> dict[str, float]:
    """Each task's pass rate in `arm`; a planned session with no answer counts as `fill`, or is left out."""
    got = {(r["id"], r["rep"]): r["passed"] for r in rows if r["arm"] == arm}
    out = {}
    for i in ids:
        vals = [float(v) for v in (got.get((i, r), fill) for r in range(REPEATS)) if v is not None]
        out[i] = mean(vals) if vals else 0.0
    return out


def on_model(rows: list[dict[str, Any]], arm: str) -> float | None:
    """The share of the arm's sub-agents that were started on the model its review names."""
    counts = Counter()
    for r in rows:
        if r["arm"] == arm:
            counts.update(r.get("agent_models") or {})
    total = sum(counts.values())
    return round(counts[ARMS[arm][1]] / total, 3) if total else None


def reading(diff: dict[str, Any], complete: bool, followed: dict[str, float], haiku_on_model: float | None,
            quiet: bool) -> str:
    """The stated reading, as pre-registered in REPORT §4bu."""
    if not complete:
        return "not complete"
    if min(followed.values()) < FOLLOWED:
        return "the review's steps were not followed"
    if haiku_on_model is None or haiku_on_model < ON_MODEL:
        return "the Haiku arm's checks did not run on Haiku"
    lo, hi = diff["ci95_by_change"]
    if lo >= -MARGIN:
        said = "no worse"
    elif hi < 0:
        said = "worse"
    else:
        said = "inconclusive"
    return said if quiet else f"{said}, and breaks more"


def proposes(read: str, usd: dict[str, float]) -> str:
    """What the reading proposes, by the rule fixed in REPORT §4bu; the maintainer decides."""
    cheap = usd.get("haiku") is not None and usd.get("sonnet") and usd["haiku"] <= CHEAPER * usd["sonnet"]
    return "Haiku for the third step's checks" if read == "no worse" and cheap else "Sonnet stays"


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What sessions cost, how long they took, what they started and whether the right lesson reached a check, by
    arm. A pass is reported here, never read."""
    by = {a: [r for r in rows if r["arm"] == a] for a in ALL_ARMS if any(r["arm"] == a for r in rows)}
    model_usd: dict[str, dict[str, float]] = {}
    for a, rs in by.items():
        part: Counter[str] = Counter()
        for r in rs:
            part.update({m: c or 0.0 for m, c in (r.get("model_usd") or {}).items()})
        model_usd[a] = {m: round(c / len(rs), 3) for m, c in part.items()} if rs else {}
    return {"sessions": {a: len(rs) for a, rs in by.items()},
            "usd_per_answered_session": {a: round(mean(r["usd"] for r in rs), 3) for a, rs in by.items() if rs},
            "usd_per_session_by_model": model_usd,
            "median_seconds": {a: median(r["seconds"] for r in rs) for a, rs in by.items() if rs},
            "sub_agents_median": {a: median(r["sub_agents"] for r in rs) for a, rs in by.items() if rs},
            "sub_agents": {a: sorted(r["sub_agents"] for r in rs) for a, rs in by.items()},
            "right_lesson_handed_to_a_sub_agent": {a: round(mean(bool(r.get("right_checked")) for r in rs), 3)
                                                   for a, rs in by.items() if rs},
            "passed_not_read": {a: round(mean(bool(r.get("passed")) for r in rs), 3) for a, rs in by.items() if rs},
            "sub_agents_on_the_arms_model": {a: on_model(rows, a) for a in by if a in ARMS},
            "started_a_sub_agent": {a: round(mean(r["sub_agents"] > 0 for r in rs), 3) for a, rs in by.items() if rs}}


def per_planned(rows: list[dict[str, Any]], plan: list[dict[str, Any]], arm: str, field: str,
                fill: bool | None) -> dict[str, float]:
    """Each task's rate of `field` over its planned sessions in `arm`; a planned session with no answer counts as
    `fill`, or is left out when `fill` is None."""
    got = {ident(r): r.get(field) for r in rows}
    out: dict[str, list[float]] = {}
    for c in plan:
        if c["arm"] == arm:
            v = got.get(ident(c), fill)
            if v is not None:
                out.setdefault(c["id"], []).append(float(bool(v)))
    return {i: mean(v) for i, v in out.items()}


def clustered(diffs: dict[str, float], unit: str, level: float, seed: str, boot: int | None = None) -> tuple[float, float]:
    """A percentile interval of the mean paired difference that resamples `unit` (a task's `frozen` change or its
    `lesson`): tasks that share one move together. §4bu resampled changes alone, and many of the broken tasks
    share a lesson across changes (the lesson review of #618)."""
    of = {t["id"]: t[unit] for t in g.tasks()}
    groups: dict[str, list[float]] = {}
    for i, d in diffs.items():
        groups.setdefault(of[i], []).append(d)
    clusters, rng, means, n = list(groups.values()), random.Random(seed), [], boot or g.BOOT  # noqa: S311  # NOSONAR
    for _ in range(n):
        drawn = [d for c in rng.choices(clusters, k=len(clusters)) for d in c]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    return round(means[int((1 - level) / 2 * n)], 3), round(means[min(n - 1, int((1 + level) / 2 * n))], 3)


def _intervals(diffs: dict[str, float], seed: str, boot: int | None = None) -> dict[str, Any]:
    return {"ci95_by_change": clustered(diffs, "frozen", 0.95, seed, boot),
            "ci95_by_lesson": clustered(diffs, "lesson", 0.95, seed, boot)}


def pick_contrast(rows: list[dict[str, Any]], plan: list[dict[str, Any]], field: str, *, a: str = "ten",
                  b: str = "every", fills: tuple[bool | None, bool | None] = (False, True)) -> dict[str, Any]:
    """`a` minus `b` on `field`, paired by task, a session with no answer counted as `fills` says (by default
    against `ten`: a miss in its arm, a hit in today's; None leaves the task out), with intervals resampling
    tasks, changes and lessons; each arm's rate as run; and the per-task differences, which the reading is read
    again from."""
    va, vb = per_planned(rows, plan, a, field, fills[0]), per_planned(rows, plan, b, field, fills[1])
    diffs = {i: va[i] - vb[i] for i in sorted(va.keys() & vb.keys())}
    if not diffs:
        return {"mean": None, "diffs": {}}
    seed = f"4bw-{field}" if (a, b) == ("ten", "every") else f"4bw-{field}-{a}-{b}"
    return {"mean": round(mean(diffs.values()), 3), "ci95_by_task": rt.interval(list(diffs.values()), 0.95, seed),
            **_intervals(diffs, seed), "diffs": diffs,
            "as_run": {arm: round(mean(v.values()), 3) if (v := per_planned(rows, plan, arm, field, None)) else None
                       for arm in dict.fromkeys(c["arm"] for c in plan)}}


def headroom(rows: list[dict[str, Any]], plan: list[dict[str, Any]]) -> dict[str, Any]:
    """The ceiling minus the floor on passes, over tasks with an answer in both, and where each pick arm's pass
    rate as run sits between them (0 the floor, 1 the ceiling). Reported, not read: it says whether passes could
    tell two picks apart (docs/EVALUATION.md item 8)."""
    room = pick_contrast(rows, plan, "passed", a=CEILING, b=FLOOR, fills=(None, None))
    if room["mean"] is None:
        return {"ceiling_minus_floor": room, "shown": None, "place": {}}
    # Three of the planned tasks' sessions, as §4bw registers it: counted over the pairs that answered, the bar
    # rose as sessions went missing (the CodeRabbit review of §4bw).
    tasks = len({c["id"] for c in plan})
    shown = min(room["ci95_by_change"][0], room["ci95_by_lesson"][0]) >= CLEAR_BY / tasks
    rate = room["as_run"]
    gap = (rate.get(CEILING) or 0.0) - (rate.get(FLOOR) or 0.0)
    place = {a: round((rate[a] - rate[FLOOR]) / gap, 3) for a in PICK_ARMS
             if gap > 0 and rate.get(a) is not None and rate.get(FLOOR) is not None}
    return {"ceiling_minus_floor": room, "shown": shown, "place": place}


def pick_reading(reach: dict[str, Any], complete: bool, tasks: int) -> str:
    """The stated reading of the right lesson reaching a check, as pre-registered in REPORT §4bw: both intervals,
    by change and by lesson, clear zero by CLEAR_BY of the tasks' sessions."""
    if not complete:
        return "not complete"
    los, his = (reach["ci95_by_change"][0], reach["ci95_by_lesson"][0]), (reach["ci95_by_change"][1], reach["ci95_by_lesson"][1])
    if min(los) >= CLEAR_BY / tasks:
        return "ten reaches more"
    if max(his) <= -CLEAR_BY / tasks:
        return "ten reaches less"
    return "inconclusive"


def robust(diffs: dict[str, float], read: str) -> dict[str, Any]:
    """The reading again under SEEDS other seeds, and with each lesson's tasks left out in turn: how many seeds
    keep it, and which lessons' leaving out changes it."""
    def again(ds: dict[str, float], seed: str) -> str:
        return pick_reading(_intervals(ds, seed), True, len(ds))
    of = {t["id"]: t["lesson"] for t in g.tasks()}
    kept = sum(again(diffs, f"4bw-seed-{k}") == read for k in range(SEEDS))
    turns = sorted(lesson for lesson in set(map(of.get, diffs))
                   if again({i: d for i, d in diffs.items() if of[i] != lesson}, "4bw-right_checked") != read)
    return {"seeds_kept": kept, "of_seeds": SEEDS, "lessons_whose_leaving_out_changes_it": turns}


def pick_proposes(read: str, held: dict[str, Any], passed: dict[str, Any], quiet: bool) -> str:
    """What §4bw's reading proposes, by the rule fixed there; the maintainer decides."""
    steady = held["seeds_kept"] >= SEEDS_KEPT and not held["lessons_whose_leaving_out_changes_it"]
    fine = read == "ten reaches more" and steady and passed["mean"] >= -MARGIN and quiet
    return "the pick of ten" if fine else "today's pick stays"


def pick_scored(rows: list[dict[str, Any]], plan: list[dict[str, Any]]) -> dict[str, Any]:
    """§4bw's figures: completeness, the two contrasts, harm, the reading and what it proposes."""
    done = {a: sum(r["arm"] == a for r in rows) for a in PICK_TEST_ARMS}
    planned = {a: sum(c["arm"] == a for c in plan) for a in PICK_TEST_ARMS}
    complete = all(done[a] >= MIN_SHARE * planned[a] for a in PICK_ARMS)
    reach, passed = pick_contrast(rows, plan, "right_checked"), pick_contrast(rows, plan, "passed")
    broke = {a: sum(bool(r.get("harm")) for r in rows if r["arm"] == a) for a in PICK_TEST_ARMS}
    quiet = broke["ten"] <= broke["every"] + EXTRA_HARM
    read = pick_reading(reach, complete, len(reach["diffs"]))
    held = robust(reach["diffs"], read)
    return {"done_per_arm": done, "planned_per_arm": planned, "complete": complete,
            "ten_minus_every_right_lesson_reached": reach, "ten_minus_every_passed": passed,
            "sessions_with_harm": broke, "quiet": quiet, "reading": read, "reading_held": held,
            "proposes": pick_proposes(read, held, passed, quiet), "headroom_on_passes": headroom(rows, plan)}


def power_of(p_ten: dict[str, float], p_every: dict[str, float], reps: int, sims: int, seed: str) -> float:
    """The share of `sims` simulated runs that §4bw's reading calls *ten reaches more*: each broken task's sessions
    drawn with these chances of the right lesson reaching a sub-agent, `reps` a task in each arm. Its 20 seeds and
    leave-one-lesson-out conditions are left out, so this is an upper bound on the rule's power."""
    ids, rng, more = sorted(p_ten), random.Random(seed), 0  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    for k in range(sims):
        diffs = {i: sum(rng.random() < p_ten[i] for _ in range(reps)) / reps -
                    sum(rng.random() < p_every[i] for _ in range(reps)) / reps for i in ids}
        more += pick_reading(_intervals(diffs, f"{seed}-{k}", POWER_BOOT), True, len(ids)) == "ten reaches more"
    return round(more / sims, 3)


def power(write: bool) -> int:
    """§4bw's power, from earlier receipts: `ten`'s chance per task is its reach in §4bj's two sessions (a pick
    of ten, under November's third step), `every`'s the screen's rate for every task; then flat gaps over the
    screen's rate, and none. A receipt with --receipt."""
    guard, ids = run_guard.start(), _broken()
    graded = [r for r in json.loads(GRADED_RECEIPT.read_text())["rows"] if r["arm"] == "review"]
    screen = json.loads(SCREEN_RECEIPT.read_text())["rows"]
    ten = {i: mean(bool(r["right_checked"]) for r in graded if r["id"] == i) for i in ids}
    rate = mean(bool(r["right_checked"]) for r in screen)
    flat = dict.fromkeys(ids, rate)
    receipt: dict[str, Any] = {
        "section": "4bw", "step": "power", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
        "from": {p.name: o.sha(p) for p in (GRADED_RECEIPT, SCREEN_RECEIPT)}, "sims": POWER_SIMS,
        "boot": POWER_BOOT, "seed": POWER_SEED, "tasks": len(ids), "every_rate": round(rate, 3),
        "ten_mean": round(mean(ten.values()), 3), "ten_per_task": ten,
        "tasks_ten_never_reached": sum(v == 0 for v in ten.values()),
        "power_at_the_receipts_gap_by_sessions_a_task": {
            n: power_of(ten, flat, n, POWER_SIMS, f"{POWER_SEED}-receipts-{n}") for n in POWER_REPEATS},
        "power_at_a_flat_gap": {e: power_of({i: rate + e for i in ids}, flat, 1, POWER_SIMS, f"{POWER_SEED}-flat-{e}")
                                for e in EFFECTS},
        "called_more_with_no_gap": power_of(flat, flat, 1, POWER_SIMS, f"{POWER_SEED}-null"),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    receipt = guard.stamp(receipt)
    print(json.dumps({k: v for k, v in receipt.items() if k != "ten_per_task"}, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"review-pick-power-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(receipt, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if receipt.get("usable") is not False else 2


def per_session(out_file: Path, plan: list[dict[str, Any]]) -> dict[str, float]:
    """What a session cost in each arm: every row of its planned sessions, a failed try's too, over the sessions
    tried. Averaged over the answered rows alone, a try that failed and was retried left its cost out of the price
    the rule compares (the CodeRabbit review of §4bu's harness)."""
    billed = paid.of_calls(out_file, plan, ident)
    out = {}
    for a in ALL_ARMS:
        rs = [r for r in billed if r["arm"] == a]
        tried = {(r["id"], r["rep"]) for r in rs}
        if tried:
            out[a] = round(sum(r.get("usd") or 0.0 for r in rs) / len(tried), 3)
    return out


def score(step: str, write: bool) -> int:
    """The pilot's or the screen's figures, or the full run's pass rates, contrast and reading; a receipt with
    --receipt."""
    guard = run_guard.start()
    out_file, planned_calls, section = step_of(step)
    plan = planned_calls()
    want = {ident(c) for c in plan}
    rows = [r for r in paid.answered(out_file) if ident(r) in want]
    receipt: dict[str, Any] = {
        "section": section, "step": step, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
        "inputs": inputs(RENDERING_OF[section]), "rendering": RENDERING_OF[section], "session_model": g.MODEL, "effort": EFFORT, "sessions": len(rows), "of": len(plan),
        **summary(rows), "usd_per_session": per_session(out_file, plan),
        "api_priced_usd": paid.cost(out_file, plan, ident), "api_priced_usd_beside": paid.cost_beside(out_file, plan, ident),
        "calls_with_no_answer": paid.no_answer(out_file, plan, ident)}
    if step == "run":
        ts = g.tasks()
        broken = [t["id"] for t in ts if not t.get("needs_nothing")]
        controls = [t["id"] for t in ts if t.get("needs_nothing")]
        of = lambda a, ids: [r for r in rows if r["arm"] == a and r["id"] in ids]  # noqa: E731
        done = {a: len(of(a, broken)) for a in ARMS}
        planned = {a: sum(c["arm"] == a and c["id"] in broken for c in plan) for a in ARMS}
        complete = all(done[a] >= MIN_SHARE * planned[a] for a in ARMS)
        followed = {a: mean(r["sub_agents"] > 0 for r in of(a, broken + controls)) if of(a, broken + controls) else 0.0
                    for a in ARMS}
        broke = {a: sum(not r["passed"] for r in of(a, controls)) + sum(bool(r["harm"]) for r in of(a, broken + controls))
                 for a in ARMS}
        quiet = broke["haiku"] <= broke["sonnet"] + EXTRA_HARM
        h, s = per_task(rows, "haiku", broken, False), per_task(rows, "sonnet", broken, True)
        diffs = {i: h[i] - s[i] for i in broken}
        diff = {"mean": round(mean(diffs.values()), 3),
                "ci95": rt.interval(list(diffs.values()), 0.95, "4bu"), "ci95_by_change": g.by_change(diffs, 0.95, "4bu")}
        # .get: a run stopped before any Haiku session answered has no such key, and reads "not complete" first.
        read = reading(diff, complete, followed, receipt["sub_agents_on_the_arms_model"].get("haiku"), quiet)
        receipt |= {"done_per_arm": done, "planned_per_arm": planned,
                    "pass_rate": {a: round(mean(per_task(rows, a, broken, None).values()), 3) for a in ARMS},
                    "haiku_minus_sonnet": diff, "reading": read,
                    "proposes": proposes(read, receipt["usd_per_session"]),
                    "sessions_that_broke_something": broke, "quiet": quiet}
    if step == "pick":
        receipt |= pick_scored(rows, plan)
    receipt |= {"run_commits": sorted({r["okl_commit"] for r in rows}),
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "rows": [{k: r.get(k) for k in ("id", "pr", "set", "arm", "rep", "control", "passed", "edited", "harm",
                                                "sub_agents", "agent_models", "right_checked", "seconds", "usd",
                                                "model_usd", "models", "effort", "turns", "review_sha", "okl_commit")}
                         for r in rows]}
    receipt = guard.stamp(receipt)
    print(json.dumps({k: v for k, v in receipt.items() if k != "rows"}, indent=1))
    if write:
        name = {"run": "review-model", "pilot": "review-model-pilot", "screen": "review-model-screen",
                "pick": "review-pick", "pick-pilot": "review-pick-pilot"}[step]
        dest = REPO / "evals" / "results" / f"{name}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(receipt, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if len(rows) == len(plan) and receipt.get("usable") is not False else 2


def show(step: str, to: Path) -> int:
    """What a step's sessions are given, written to `to` for a reader who did not write the plan (REPORT §4bw):
    the planned sessions in order, the command each runs, every planned task's prompt, and the first planned
    task's review in each of its arms, and its prompt in the floor, which has no review. Nothing is called. 2 when a review is not the one the manifest records."""
    _, planned, section = step_of(step)
    r = RENDERING_OF[section]
    left = as_recorded(r)
    if left:
        print(f"not as recorded: {left[:3]}", file=sys.stderr)
        return 2
    plan = planned()
    by_id = {t["id"]: t for t in g.tasks()}
    to.mkdir(parents=True, exist_ok=True)
    (to / "plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    (to / "command.json").write_text(json.dumps({"agent": g.AGENT, "model": g.MODEL, "effort": EFFORT,
                                                 "timeout": g.TIMEOUT, "workers": WORKERS, "tries": TRIES}, indent=1) + "\n")
    (to / "prompts.md").write_text("".join(f"## {i}\n\n{rt.prompt(by_id[i], g.ASK)}\n\n"
                                           for i in dict.fromkeys(c["id"] for c in plan)))
    first = plan[0]["id"]
    (to / f"prompt-{first}-{FLOOR}.md").write_text(rt.prompt(by_id[first], ""))
    for arm in dict.fromkeys(c["arm"] for c in plan if c["id"] == first and c["arm"] != FLOOR):
        text = (where(r)[1] / first / REVIEW).read_text()
        (to / f"review-{first}-{arm}.md").write_text(arm_review(text, arm, by_id[first]["lesson"]))
    print(f"wrote {len(plan)} sessions' inputs to {to}")
    return 0


def main() -> int:
    """build, run, score, show or power."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["build", "run", "score", "show", "power"])
    ap.add_argument("--store", type=Path, default=g.STORE, help="the store to copy for build (default: this checkout's)")
    ap.add_argument("--write", action="store_true")
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--pilot", action="store_true", help="§4bu's pilot: two tasks once in each arm, read by nothing")
    which.add_argument("--screen", action="store_true", help="§4bv's screen: ten tasks once, today's review as printed")
    which.add_argument("--pick", action="store_true", help="§4bw's paired test of the pick: arms every and ten")
    which.add_argument("--pick-pilot", action="store_true", help="§4bw's pilot: two tasks once in ten, read by nothing")
    ap.add_argument("--to", type=Path, help="where show writes")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    a = ap.parse_args()
    if a.step == "build":
        return build(a.store, a.write, "4bw" if a.pick else "4bu")
    if a.step == "power":
        return power(a.receipt)
    step = next((name for name, on in (("pilot", a.pilot), ("screen", a.screen), ("pick", a.pick),
                                       ("pick-pilot", a.pick_pilot)) if on), "run")
    if a.step == "show":
        if a.to is None:
            ap.error("show needs --to")
        return show(step, a.to)
    return run(step, a.limit) if a.step == "run" else score(step, a.receipt)


if __name__ == "__main__":
    raise SystemExit(main())
