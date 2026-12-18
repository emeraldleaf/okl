"""REPORT §4bo, exploratory: did the harness's cut hide the defect from the pick? (#533)

§4bl's and §4bn's single prompts carry the change cut at 60,000 characters in git's order, which is by
path, so docs, receipts and drawn files come before `src/` and `tests/`. On 11 of §4bj's 43 graded tasks
no file holding the defect starts inside the cut, and four of the eight tasks no pick found are among
them. This asks whether those lessons are found once the code comes first:

- **table** (no model call): the 43 tasks by what the pick was shown, with each earlier run's reach and
  how often §4bj's sessions handed the right lesson to a sub-agent.
- **run**: on the eleven tasks, §4bl's pick of ten with the change *as cut today* and *code first* (the
  same allowance; source and tests, then prose, then drawn files, receipts and snapshots), three repeats
  each in one sitting: 66 calls.

- **the control** (`--control`, stated in #533 before any call): the same two arms on the eleven tasks whose
  defect file is inside the cut either way. Code first changes the order there and not whether the file
  is shown, so it says whether the order alone moves the pick.

    python3 evals/pick_order.py table
    python3 evals/pick_order.py run [--limit N] [--control]   # again to give each unanswered call its one more try
    python3 evals/pick_order.py score [--receipt] [--control]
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

import lesson_finding as lf
import paid_calls as paid
import pick_pages as pp
import replay_turn as rt
import review_graded as g
import run_guard
import sandbox as sb
from whole_input import code_first, files_of, paths_in

from okl import core

REPO = g.REPO
OUT = REPO / "evals" / "bench" / "private" / "realwork" / "pick-order.jsonl"
CONTROL_OUT = OUT.with_name("pick-order-control.jsonl")
ARMS = ("as-cut", "code-first")
MODEL, EFFORT, REPEATS, N = "sonnet", "medium", 3, 10
WORKERS, TIMEOUT, STOP_AFTER_EMPTY, SEED, TRIES = 3, 900, 3, 4533, 2
# The eleven, named in #533 before any call: cut, and no file holding the defect starts inside the cut.
HIDDEN = ("t01", "t12", "t13", "t24", "t26", "t27", "t36", "t37", "t38", "t42", "t47")
# The control's eleven, named in #533 before any call: cut, with a defect file entire under both orders.
SHOWN = ("t02", "t08", "t11", "t14", "t23", "t25", "t32", "t33", "t34", "t39", "t44")
GAP = 0.242     # §4bo's code first minus as cut on the hidden eleven: what the control is read against
EARLIER = {"4bl ten": ("lesson-finding-20261117-0441.json", "n10"),
           "4bn whole": ("pick-pages-20261129-2038.json", "whole"),
           "4bn whole-high": ("pick-pages-20261129-2038.json", "whole-high"),
           "4bn pages": ("pick-pages-20261129-2038.json", "final")}
SESSIONS = "review-graded-20261116-0321.json"

# The cut §4bl's and §4bn's prompts were read through, kept here because it is what this script measures: no other
# harness cuts its input (evals/whole_input.py).
DIFF_CHARS, FILE_CHARS, FILES_CHARS = 60_000, 12_000, 40_000


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n[... {len(text) - limit} more characters cut]\n"


def full_diff(task: dict[str, Any]) -> str:
    """The whole change, base to frozen commit, in git's order."""
    return g.o.git("diff", task["base"], task["frozen"])


def change(task: dict[str, Any], arm: str) -> str:
    """The change as an arm's prompt carries it: in git's order or code first, cut at the same size."""
    full = full_diff(task)
    return _cut(full if arm == "as-cut" else code_first(full), DIFF_CHARS)


def shown(task: dict[str, Any], text: str) -> bool:
    """Whether any file holding the defect starts inside `text`."""
    return any(f in paths_in(text) for f in task["fix_files"])


def whole(task: dict[str, Any], text: str) -> bool:
    """Whether `text` holds all of some defect file's part of the change. A file that only starts inside
    a cut can lose the hunk with the defect, so this is the stricter reading of "shown"."""
    parts = dict(files_of(full_diff(task)))
    return any(f in parts and parts[f] in text for f in task["fix_files"])


def group(task: dict[str, Any]) -> str:
    """What §4bl's and §4bn's pick was shown of this task's change."""
    full = full_diff(task)
    if len(full) <= DIFF_CHARS:
        return "not cut"
    return "cut, defect's file shown" if shown(task, full[:DIFF_CHARS]) else "cut, defect's file not shown"


# --- the table: no model call ----------------------------------------------------------------------------

def receipt_rows(name: str) -> list[dict[str, Any]]:
    """An earlier run's rows, from its receipt as the commit holds it: read from the working tree, bytes saved over
    a receipt and never committed were read as that run's (the review of the follow-ups to #555)."""
    return json.loads(run_guard.committed(REPO / "evals" / "results" / name, REPO))["rows"]


def earlier_reach() -> dict[str, dict[str, bool]]:
    """Per earlier run, whether each task's right lesson was in the ten."""
    right = {t["id"]: t["lesson"] for t in lf.tasks()}
    out: dict[str, dict[str, bool]] = {}
    for name, (receipt, variant) in EARLIER.items():
        rows = receipt_rows(receipt)
        if name == "4bl ten":
            out[name] = {r["id"]: bool(r["reached"]) for r in rows if r.get("kind") == "pick" and r["variant"] == variant}
        else:
            out[name] = {r["id"]: right[r["id"]] in (r["picked"] or []) for r in rows if r["variant"] == variant}
    return out


def sessions_handed() -> dict[str, list[bool]]:
    """Per task, whether each of §4bj's review sessions handed the right lesson to a sub-agent."""
    out: dict[str, list[bool]] = {}
    for r in receipt_rows(SESSIONS):
        if r.get("arm") == "review" and r.get("right_checked") is not None:
            out.setdefault(r["id"], []).append(bool(r["right_checked"]))
    return out


def table() -> dict[str, Any]:
    """The 43 tasks by what the pick was shown: how many each earlier run found, how many no run found, and
    how many of §4bj's review sessions handed the right lesson on."""
    todo = lf.tasks()
    groups: dict[str, list[str]] = {}
    for t in todo:
        groups.setdefault(group(t), []).append(t["id"])
    reach, handed = earlier_reach(), sessions_handed()
    out = {}
    for name, ids in sorted(groups.items()):
        runs = {i: sum(reach[run].get(i, False) for run in reach) for i in ids}
        sessions = [h for i in ids for h in handed.get(i, [])]
        out[name] = {"tasks": len(ids), "ids": ids,
                     "changes": len({(t["base"], t["frozen"]) for t in todo if t["id"] in ids}),
                     "right_lesson_in_the_ten": {run: sum(reach[run].get(i, False) for i in ids) for run in reach},
                     "found_by_no_run": [i for i in ids if runs[i] == 0],
                     "found_by_every_run": sum(n == len(reach) for n in runs.values()),
                     "sessions_that_handed_it_on": {"handed": sum(sessions), "of": len(sessions)},
                     "defect_file_under_src_okl": sum(any(f.startswith("src/okl/") for f in t["fix_files"])
                                                      for t in todo if t["id"] in ids),
                     "defect_file_not_in_the_change": [t["id"] for t in todo if t["id"] in ids
                                                       and not shown(t, full_diff(t))]}
    return out


def after_blocks(task: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """Each changed file as §4bl's checks read it, in git's order: its path, its block, and whether its text went
    in. Each file's text and all of them together are cut to a size, and a file past the second is named only."""
    out, size = [], 0
    for path, text in lf.after_parts(task):
        block = f"--- {path}\n{_cut(text, FILE_CHARS)}"
        if size + len(block) > FILES_CHARS:
            out.append((path, f"--- {path}\n[left out: the changed files passed {FILES_CHARS} characters]", False))
            continue
        out.append((path, block, True))
        size += len(block)
    return out


def cut_after(task: dict[str, Any]) -> str:
    """The changed files' text as §4bl's checks read it: each and all cut to a size, in git's order."""
    return "\n".join(block for _, block, _ in after_blocks(task)) or "(none)"


def whole_files(task: dict[str, Any]) -> list[str]:
    """The paths whose text `cut_after` gave, leaving out those it named and left out for room. Read back from its
    text with `(\\S+)`, a path holding a space was never one, and a line of a file's text could pass for a path
    (found with #614)."""
    return [path for path, _, shown in after_blocks(task) if shown]


def check_prompts() -> dict[str, Any]:
    """§4bl's check prompt gives the cut diff and the changed files' text up to a size, in the same order:
    the tasks where neither holds a file with the defect, and what Sonnet's path question said on each side."""
    rows = receipt_rows(EARLIER["4bl ten"][0])
    said = {r["id"]: r["breaks"] for r in rows
            if r.get("kind") == "check" and r["variant"] == "sonnet-paths" and r["role"] == "right"}
    hidden, absent = [], []
    for t in lf.tasks():
        if shown(t, change(t, "as-cut")) or any(f in whole_files(t) for f in t["fix_files"]):
            continue
        hidden.append(t["id"])
        if not shown(t, full_diff(t)):
            absent.append(t["id"])
    def breaks(ids: list[str]) -> dict[str, int]:
        got = [said[i] for i in ids if said.get(i) is not None]
        return {"said_breaks": sum(got), "answered": len(got), "tasks": len(ids)}
    seen = [t["id"] for t in lf.tasks() if t["id"] not in hidden]
    return {"defect_file_in_neither": hidden, "of_those_not_in_the_change_at_all": absent,
            "sonnet_paths_on_the_right_lesson": {"file_in_the_prompt": breaks(seen), "file_not_in_the_prompt": breaks(hidden)}}


# --- the run ---------------------------------------------------------------------------------------------

def tasks() -> list[dict[str, Any]]:
    """The eleven, checked against what the script itself finds hidden."""
    found = [t for t in lf.tasks() if group(t) == "cut, defect's file not shown"]
    if tuple(t["id"] for t in found) != HIDDEN:
        raise SystemExit(f"the hidden tasks are not the eleven #533 named: {[t['id'] for t in found]}")
    return found


def control_tasks() -> list[dict[str, Any]]:
    """The control's eleven, checked: cut, and a defect file entire in the prompt under both orders."""
    found = [t for t in lf.tasks() if group(t) == "cut, defect's file shown"]
    if tuple(t["id"] for t in found) != SHOWN:
        raise SystemExit(f"the control's tasks are not the eleven #533 named: {[t['id'] for t in found]}")
    lost = [t["id"] for t in found if not all(whole(t, change(t, arm)) for arm in ARMS)]
    if lost:
        raise SystemExit(f"an order leaves the control without a defect file entire: {lost}")
    return found


def calls() -> list[dict[str, Any]]:
    """Each task, each arm, three times; seeded order."""
    out = [{"id": t["id"], "arm": arm, "repeat": k} for t in tasks() for arm in ARMS for k in range(1, REPEATS + 1)]
    random.Random(SEED).shuffle(out)  # noqa: S311  # NOSONAR - seeded, reproducible on purpose
    return out


def control_reading(low: float, high: float) -> str:
    """The rule #533 fixed before any call. Code first cannot show these tasks a file they lacked, so a
    gain here is the order's; no gain, with the interval under §4bo's gap, leaves the cut as the reason."""
    if low > 0:
        return "the order moves the pick"
    return "the lead stands" if high < GAP else "inconclusive"


def ident(c: dict[str, Any]) -> tuple[str, str, int]:
    """What makes a call one."""
    return c["id"], c["arm"], c["repeat"]


def prompt(call: dict[str, Any], task: dict[str, Any]) -> str:
    """§4bl's pick of ten, with the change as the arm carries it."""
    return lf.PICK.format(step1=core.REVIEW_STEPS[0], n=N, diff=change(task, call["arm"]), lessons=lf.lessons_section(task))


def one(call: dict[str, Any], task: dict[str, Any], room: Path) -> dict[str, Any]:
    """One call and its row."""
    text = prompt(call, task)
    listed = pp.ids_in(lf.lessons_section(task))
    got = sb.ask([a.replace("{model}", MODEL) for a in lf.ARGV], text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    picked = pp.kept(lf.picked(reply), listed, N)
    return {**call, "okl_commit": run_guard.commit(), "model": MODEL, "effort": EFFORT, "models": got.get("models"),
            "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()[:16],
            "defect_file_shown": shown(task, change(task, call["arm"])), "picked": picked, "ok": picked is not None,
            "reached": None if picked is None else task["lesson"] in picked,
            "usd": got.get("cost_usd") or 0.0, "error": got.get("error"), "said": reply[-400:]}


def _lines() -> list[dict[str, Any]]:
    return [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.exists() else []


def read_rows() -> list[dict[str, Any]]:
    """Every answered call so far."""
    return [r for r in _lines() if not r.get("unanswered") and not r.get("stopped")]


def cost() -> float:
    """What every call cost at API prices, the ones with no pick too: a try that failed was still paid for."""
    return round(sum(r.get("usd") or 0.0 for r in _lines()), 2)


def run(limit: int | None) -> int:
    """Every call not yet answered that has a try left, three at a time. A call with no pick it can read
    is written as a try used and gets one more; three in a row look like a usage limit, stop the run and
    use no try (lesson prereg-rule-held-by-the-script). The loop is evals/paid_calls.py's: this script's
    own copy wrote a pick refused for the account's limit as a try used once another call answered, so a
    limit met again on resume ran the pick out of tries with no answer from the model (the CodeRabbit
    sweep before 0.21.0). A refusal now stops the run and uses no try, and calls already running keep
    their answers."""
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    by_id = {t["id"]: t for t in tasks()}
    with tempfile.TemporaryDirectory(prefix="okl-4bo-") as room:
        return paid.run(calls(), lambda c: one(c, by_id[c["id"]], Path(room)), OUT, ident, workers=WORKERS,
                        tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit, say=lambda s: print(s, flush=True))


def rates(rows: list[dict[str, Any]], arm: str) -> dict[str, float]:
    """Each task's share of answered repeats, in `arm`, whose ten held the right lesson."""
    got: dict[str, list[float]] = {}
    for r in rows:
        if r["arm"] == arm and r.get("reached") is not None:
            got.setdefault(r["id"], []).append(float(r["reached"]))
    return {i: round(mean(v), 3) for i, v in sorted(got.items())}


def score(write: bool) -> int:
    """The table, each task's reach in both arms, and code first minus as cut, paired by task and by change."""
    guard = run_guard.start()
    rows, todo = read_rows(), tasks()
    a, b = rates(rows, "as-cut"), rates(rows, "code-first")
    both = sorted(set(a) & set(b))
    diffs = [b[i] - a[i] for i in both]
    by_change: dict[tuple[str, str], list[float]] = {}
    for t in todo:
        if t["id"] in both:
            by_change.setdefault((t["base"], t["frozen"]), []).append(b[t["id"]] - a[t["id"]])
    changes = [mean(v) for v in by_change.values()]
    exposure = {t["id"]: {arm: shown(t, change(t, arm)) for arm in ARMS} for t in todo}
    entire = {t["id"]: {arm: whole(t, change(t, arm)) for arm in ARMS} for t in todo}
    every = {group_name: sum(whole(t, change(t, "as-cut")) for t in lf.tasks() if group(t) == group_name)
             for group_name in sorted({group(t) for t in lf.tasks()})}
    lines = _lines()
    complete = len(rows) == len(calls())
    if not complete:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate
        # (lesson qz_judge_crash).
        print(f"RESULTS NOT USABLE: {len(rows)} of {len(calls())} calls answered", file=sys.stderr)
    out = {
        "section": SECTION, "usable": complete, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"), "inputs": g.inputs(),
        "calls": len(rows), "of": len(calls()), "repeats": REPEATS, "effort": EFFORT,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        **({} if CONTROL else {"table": table(), "check_prompts": check_prompts()}), "defect_file_shown": exposure,
        "defect_file_whole": entire, "defect_file_whole_as_cut_by_group": every,
        "reach": {arm: {"tasks": len(x), "mean": round(mean(x.values()), 3) if x else None,
                        "sessions_reached": sum(bool(r["reached"]) for r in rows if r["arm"] == arm),
                        "sessions": sum(r["arm"] == arm for r in rows)} for arm, x in (("as-cut", a), ("code-first", b))},
        "per_task": {i: {"as-cut": a.get(i), "code-first": b.get(i)} for i in sorted(set(a) | set(b))},
        "code_first_minus_as_cut": {"tasks": len(both), "mean": round(mean(diffs), 3) if diffs else None,
                                    "interval95": list(rt.interval(diffs, 0.95, SECTION)) if diffs else None,
                                    "better": sum(d > 0 for d in diffs), "worse": sum(d < 0 for d in diffs)},
        "by_change": {"changes": len(changes), "mean": round(mean(changes), 3) if changes else None,
                      "interval95": list(rt.interval(changes, 0.95, f"{SECTION}-change")) if changes else None},
        "api_priced_usd": cost(),
        "calls_with_no_pick": {"used_a_try": sum(bool(r.get("unanswered")) for r in lines),
                               "in_a_stop": sum(bool(r.get("stopped")) for r in lines)},
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "run_commits": sorted({r["okl_commit"] for r in rows}),
        "rows": [{k: r.get(k) for k in ("id", "arm", "repeat", "okl_commit", "model", "models", "effort", "prompt_sha256",
                                        "defect_file_shown", "picked", "reached", "usd")} for r in rows],
    }
    if CONTROL and complete:
        low, high = out["code_first_minus_as_cut"]["interval95"]
        out["control"] = {"read_against": GAP, "reading": control_reading(low, high)}
    out = guard.stamp(out)          # a run whose code moved is marked not usable there; it never marks one usable
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))
    if write:
        dest = REPO / "evals" / "results" / f"pick-order{'-control' if CONTROL else ''}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(f"receipt: {dest.relative_to(REPO)}")
    return 0 if complete else 2


SECTION, CONTROL = "4bo", False


def main() -> int:
    """table, run or score."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["table", "run", "score"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--receipt", action="store_true")
    ap.add_argument("--control", action="store_true", help="the eleven tasks whose defect file is shown either way")
    a = ap.parse_args()
    if a.control:
        global OUT, tasks, SECTION, CONTROL
        OUT, tasks, SECTION, CONTROL = CONTROL_OUT, control_tasks, "4bo-control", True
    if a.step == "table":
        print(json.dumps({"table": table(), "check_prompts": check_prompts()}, indent=1))
        return 0
    return run(a.limit) if a.step == "run" else score(a.receipt)


if __name__ == "__main__":
    sys.exit(main())
