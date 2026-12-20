#!/usr/bin/env python3
"""Label every lesson against every task of REPORT §4al: which lessons did each real change need?

For each task in evals/realwork/tasks.jsonl, every lesson the store held when its code was first
written is shown to the judge, twenty at a time, with the change (its diff, rebuilt from the
recorded shas, through evals/whole_input.py; §4al's own run read it cut at `CUT`), the issues it closes and its title. The judge answers
each lesson needed, related, no or unsure, with the line it rests on. Every lesson must get exactly
one answer: the ones a reply leaves out are asked once more on their own, and any still unanswered
are counted in the receipt, their calls' rows saying why.

The judge is pinned: the model, the effort and the sha256 of the prompt go in every label and in the receipt,
so a later comparison can refuse a different judge. It runs text-only from an empty folder through
evals/sandbox.ask: --restricted (no settings file, so no hook), no tools, a clean environment, and a check of
which model answered. Each call runs in evals/paid_calls.py's loop and keeps a row in `CALLS` with what it cost:
a usage limit stops the run, and running it again asks only what has no answer. Labels are written as each call
lands. §4al's own labels were made before this, at the CLI's default effort, and no row kept a call's cost or
the model that answered (found pricing the #572 re-runs, 2026-12-18).

    python3 evals/realwork_label.py [--workers 3] [--limit-tasks N]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import paid_calls as paid
import run_guard
import sandbox as sb
import whole_input as wi

REPO = Path(__file__).resolve().parent.parent
TASKS = REPO / "evals" / "realwork" / "tasks.jsonl"
LABELS = REPO / "evals" / "realwork" / "labels.jsonl"
CALLS = REPO / "evals" / "bench" / "private" / "realwork" / "label-calls.jsonl"   # a row a call: cost, models, answered
STORE = REPO / "evals" / "bench" / "private" / "realwork" / "store.db"
MODEL, EFFORT = "opus", "medium"
PIN = f"{MODEL}@{EFFORT}"   # the judge each planned call names, and so each row a stop or an answer writes   # medium, as every harness that pins one; the CLI's default was never recorded
JUDGE = ["claude", "-p", "--model", MODEL, "--restricted", "--strict-mcp-config", "--output-format", "json",
         "--tools", ""]
BATCH, TIMEOUT, STOP_AFTER_EMPTY = 20, 600, 3
CUT = 60_000     # where §4al's run cut a change, git's order first: what its labels on a longer one were read through
VERDICTS = ("needed", "related", "no", "unsure")
PROMPT = """You are labelling which lessons a software change needed. A team keeps lessons: rules, past
defects and decisions it learned. Below is a change as it was first written (a git diff), the issue
it was written for if there is one, its title, and some of the team's lessons.

For each lesson, decide:
- "needed": following the lesson would change this code, or the lesson warns of a defect this change
  has or risks. It applies to what the change does.
- "related": the lesson is about the same subject, but nothing in this change would differ for it.
- "no": it does not apply to this change.
- "unsure": you cannot decide.

Judge each lesson on its own, against what the change does. A lesson can be needed even though the
change shares none of its words, and sharing words does not make it needed. Most lessons will be "no".

TITLE: {title}

ISSUE:
{issues}

CHANGE:
{change}

LESSONS:
{lessons}

Answer with one JSON array and nothing else, one object per lesson, every lesson exactly once:
[{{"id": "<lesson id>", "verdict": "needed|related|no|unsure", "evidence": "the line of the change or sentence of the issue it rests on, or empty"}}]"""
PROMPT_SHA = hashlib.sha256(PROMPT.encode()).hexdigest()[:16]
_lock = threading.Lock()


def git(*args: str) -> str:
    """git's stdout in this repository."""
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True).stdout


def lesson_text(db: Path) -> dict[str, str]:
    """Each lesson's text as the judge sees it: id, type, title, symptom, fix, body."""
    con = sqlite3.connect(db)
    out = {}
    for i, t, title, symptom, fix, body in con.execute(
            "select id, type, title, symptom, fix, body from node"):
        parts = [f"[{i}] ({t}) {title or ''}"]
        if symptom:
            parts.append(f"  symptom: {symptom}")
        if fix:
            parts.append(f"  fix: {fix}")
        if body:
            parts.append(f"  body: {body}")
        out[i] = "\n".join(parts)
    con.close()
    return out


def last_array(text: str) -> list | None:
    """The judge's answer in `text`: the largest JSON array of objects carrying an "id", or None.
    Not merely the last array: evidence that quotes a list ("[4, 11]") parses as one, and taking it
    left a whole batch unanswered in the pilot."""
    dec, found = json.JSONDecoder(), None
    for m in re.finditer(r"\[", text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if (isinstance(obj, list) and obj and all(isinstance(x, dict) and "id" in x for x in obj)
                and (found is None or len(obj) >= len(found))):
            found = obj
    return found


def prompt_for(task: dict, ids: list[str], texts: dict[str, str], diff: str) -> str:
    """The one prompt that asks the judge about `ids` on `task`: the change, whole, shares the room with them. Opus's
    context was not measured (whole_input.ROOM)."""
    issues = "\n\n".join(f"#{i['number']} {i['title']}\n{i['body']}" for i in task["issues"]) or "(none)"
    fields = {"title": task["title"], "issues": issues, "lessons": "\n\n".join(texts[i] for i in ids)}
    return PROMPT.format(change=wi.change(diff, wi.room(PROMPT.format(change="", **fields)))[0], **fields)


def own_id(given: Any, ids: list[str]) -> str | None:
    """The lesson of this call that `given` names: as written, or the one id that ends with it. Asked to echo
    `seed:pack:key`, a model can answer `pack:key` or `key`, and an exact match read its whole reply as unanswered
    (lesson model-echoed-ids-get-shortened, §4ao); an id that could name two is left unanswered."""
    if not isinstance(given, str):
        return None
    if given in ids:
        return given
    ends = [i for i in ids if i.endswith(f":{given}")]   # a dropped prefix ends at a colon
    return ends[0] if len(ends) == 1 else None


def answer(prompt: str, ids: list[str], room: Path) -> tuple[dict[str, dict], dict[str, Any]]:
    """One call: the labels its reply gives for `ids`, and what it spent (its cost, the models that answered, the
    effort), with the sandbox's error when the call failed. A failed call, a usage limit or another model among
    them, gives no labels: its text is not the pinned judge's answer."""
    got = sb.ask(JUDGE, prompt, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    spent = {"usd": got.get("cost_usd") or 0.0, "models": got.get("models") or [], "effort": got.get("effort"),
             "error": got.get("error")}
    if spent["error"]:
        return {}, spent
    out = {}
    for item in last_array(got.get("result") or "") or []:
        lesson = own_id(item.get("id"), ids)
        if lesson and item.get("verdict") in VERDICTS:
            out[lesson] = {"verdict": item["verdict"], "evidence": str(item.get("evidence") or "")[:400]}
    return out, spent


def label_batch(task: dict, ids: list[str], texts: dict[str, str], change: str, room: Path) -> list[dict]:
    """Labels for `ids` on `task`: one per id, asking once more for any the first reply left out. For the scripts
    that label in a loop of their own (§4ap's and §4aq's keys); this script's own run is `label`. Each row's `usd`
    is its share of the calls that asked about it, so the rows of a batch add up to what it cost."""
    out: dict[str, dict] = {}
    usd = dict.fromkeys(ids, 0.0)
    pending, error = list(ids), ""
    for _ in range(2):
        got, spent = answer(prompt_for(task, pending, texts, change), pending, room)
        for i in pending:
            usd[i] += spent["usd"] / len(pending)
        out.update({i: v | {"models": spent["models"]} for i, v in got.items()})
        error = spent["error"] or ""
        pending = [i for i in pending if i not in out]
        if paid.limited(spent):
            # A usage limit is the account's answer, not the judge's. A batch it refused outright, with nothing
            # paid, gives no rows, so a caller's loop sees a run of empty calls and stops (review_repo's pump
            # counted a row with no verdict as an answer and went on through every round; CodeRabbit on this
            # change). A batch that paid for a try before the limit keeps its rows, and with them that cost.
            if not out and not any(usd.values()):
                return []
            break
        if not pending:
            break
    for i in pending:
        out[i] = {"verdict": None, "evidence": "", "error": error or "not answered after a second ask"}
    return [{"pr": task["pr"], "lesson": i, **out[i], "model": MODEL, "effort": EFFORT, "usd": round(usd[i], 6),
             "prompt": PROMPT_SHA, "input": wi.VERSION} for i in ids]


def sha(text: str) -> str:
    """A prompt's hash, as a call's row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def ident(call: dict) -> tuple:
    """What makes a call one: its task, its round, the lessons it asks about, the judge it asks and the prompt it
    sends. A row read from another prompt (another change, input or lesson text), or answered by a judge since
    changed (another model, another effort), answers no call planned today (lesson n_473aec369b25)."""
    return call["pr"], call["round"], tuple(call["ids"]), call.get("judge_pin"), call["prompt_sha256"]


def first_calls(tasks: list[dict], texts: dict[str, str], changes: dict[int, str]) -> list[dict]:
    """Every lesson of every task, twenty a call, in a fixed order: the first round."""
    out = []
    for t in tasks:
        ids = [i for i in sorted(t["lessons"]) if i in texts]
        for k in range(0, len(ids), BATCH):
            batch = ids[k:k + BATCH]
            out.append({"pr": t["pr"], "round": 1, "ids": batch, "input": wi.VERSION, "judge_pin": PIN,
                        "prompt_sha256": sha(prompt_for(t, batch, texts, changes[t["pr"]]))})
    return out


def answered_pairs(calls: list[dict]) -> set[tuple[int, str]]:
    """The (task, lesson) pairs a planned call has answered."""
    want = {ident(c) for c in calls}
    return {(r["pr"], i) for r in paid.answered(CALLS) if ident(r) in want for i in r.get("answered") or []}


def second_calls(first: list[dict], by_pr: dict[int, dict], texts: dict[str, str], changes: dict[int, str]) -> list[dict]:
    """For each first-round call, the lessons its reply left out, asked once more on their own: all of them when it
    gave no answer."""
    done, out = answered_pairs(first), []
    for c in first:
        left = [i for i in c["ids"] if (c["pr"], i) not in done]
        if left:
            out.append({"pr": c["pr"], "round": 2, "ids": left, "input": wi.VERSION, "judge_pin": PIN,
                        "prompt_sha256": sha(prompt_for(by_pr[c["pr"]], left, texts, changes[c["pr"]]))})
    return out


def one(call: dict, task: dict, texts: dict[str, str], change: str, room: Path) -> dict:
    """One call, its labels written as it lands, and its row: what it cost, who answered and which lessons."""
    got, spent = answer(prompt_for(task, call["ids"], texts, change), call["ids"], room)
    commit = run_guard.commit()
    if got:
        with _lock, LABELS.open("a") as f:
            for i, v in got.items():
                f.write(json.dumps({"pr": task["pr"], "lesson": i, **v, "model": MODEL, "models": spent["models"],
                                    "effort": EFFORT, "prompt": PROMPT_SHA, "input": wi.VERSION,
                                    "call": call["prompt_sha256"], "okl_commit": commit}, ensure_ascii=False) + "\n")
    return {**call, **spent, "error": spent["error"] or (None if got else "no label it could read in the reply"),
            "answered": sorted(got), "ok": bool(got), "okl_commit": commit}


def run_round(calls: list[dict], by_pr: dict[int, dict], texts: dict[str, str], changes: dict[int, str],
              workers: int) -> int:
    """One round's calls in evals/paid_calls.py's loop, one try each: 0 when every call ran, 2 when it stopped."""
    if paid.left(calls, CALLS, ident, 1):
        for path in (LABELS, CALLS):
            wi.same_input(paid.lines(path), path)
    LABELS.parent.mkdir(parents=True, exist_ok=True)
    with sb.empty_room() as room:
        return paid.run(calls, lambda c: one(c, by_pr[c["pr"]], texts, changes[c["pr"]], room), CALLS, ident,
                        workers=max(1, workers), tries=1, stop_after=STOP_AFTER_EMPTY,
                        say=lambda s: print(s, file=sys.stderr, flush=True))


def label(tasks: list[dict], texts: dict[str, str], workers: int) -> int:
    """Label every lesson of every task, the first round and then what its replies left out; print the receipt.
    0 when both rounds ran to the end, 2 when a usage limit, or calls in a row with no answer, stopped it."""
    guard = run_guard.start()
    by_pr = {t["pr"]: t for t in tasks}
    changes = {t["pr"]: git("diff", f"{t['base']}..{t['commit']}") for t in tasks}    # fitted to each prompt
    first = first_calls(tasks, texts, changes)
    print(f"{len(tasks)} tasks · {len(first)} calls in the first round · judge {MODEL} at {EFFORT}, prompt {PROMPT_SHA}",
          file=sys.stderr)
    code = run_round(first, by_pr, texts, changes, workers)
    second = [] if code else second_calls(first, by_pr, texts, changes)
    if second:
        code = run_round(second, by_pr, texts, changes, workers)
    plan = first + second
    want = {ident(c) for c in plan}
    rows = [r for r in paid.lines(CALLS) if ident(r) in want]
    pairs = {(c["pr"], i) for c in first for i in c["ids"]}
    # Only a label a planned call made counts: one from an earlier prompt (a lesson's text, or the task, since
    # changed) is no answer to today's, though the template and input are the same (CodeRabbit on this change),
    # and nor is one from a judge at another model or effort.
    asked = {(c["pr"], c["prompt_sha256"]) for c in plan}
    verdicts = {(r["pr"], r["lesson"]): r["verdict"] for r in paid.lines(LABELS)
                if r.get("verdict") and (r["pr"], r.get("call")) in asked and r.get("input") == wi.VERSION
                and (r.get("model"), r.get("effort")) == (MODEL, EFFORT)}
    receipt = {"section": "4al", "step": "labels", "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
               "judge": shlex.join(sb.with_effort(JUDGE, EFFORT)), "model": MODEL, "effort": EFFORT,
               "models": sorted({m for r in rows for m in r.get("models") or []}), "prompt_sha": PROMPT_SHA,
               "input": wi.VERSION, "tasks": len(tasks), "pairs": len(pairs), "stopped": bool(code),
               "calls": {"first": len(first), "second": len(second),
                         "no_answer_used_a_try": sum(bool(r.get("unanswered")) for r in rows),
                         "no_answer_in_a_stop": sum(bool(r.get("stopped")) for r in rows)},
               "labels": dict(Counter(verdicts.get(p) or "unanswered" for p in sorted(pairs))),
               "api_priced_usd": round(sum(r.get("usd") or 0.0 for r in rows), 2)}
    print(json.dumps(guard.stamp(receipt), indent=1))
    return code


def main() -> int:
    """Label every lesson not yet answered; print the receipt."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--limit-tasks", type=int, default=None, help="label only the first N tasks (a pilot)")
    args = ap.parse_args()
    tasks = [json.loads(line) for line in TASKS.read_text().splitlines() if line.strip()][: args.limit_tasks]
    return label(tasks, lesson_text(STORE), args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
