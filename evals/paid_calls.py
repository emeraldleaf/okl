"""Run a list of paid model calls, a few at a time, into a file of rows: what every eval run needs held.

Three rules a run states and the script must hold itself (lessons prereg-rule-held-by-the-script and
paid-call-cost-and-answer-kept, both found by reviews of evals/pick_pages.py and evals/pick_order.py, whose
own copies of this loop it replaced after the CodeRabbit sweep before 0.21.0 found each copy losing a
different one of them):

- A call with no usable answer is written as a try used and gets one more, up to `tries`.
- Several such calls in a row look like a usage limit: the run stops, and nothing in the stop uses a try.
- Every call that ran keeps what it cost, and a call already running at a stop keeps its answer. That
  holds when a call raises (it becomes a row with its error and no answer) and when the run is interrupted.

A row is a dict. `one(call)` returns the call's own fields plus at least `error` (None when it ran), `usd`
and `ok` (whether its answer can be read).
"""
from __future__ import annotations

import itertools
import json
import tempfile
from collections import Counter, deque
from collections.abc import Callable, Hashable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

Row = dict[str, Any]
# What a call with no answer still keeps: its cost, and which models replied. Without `models`, a receipt built
# from rows with no answer said `"models": []` though a model had answered (realwork_label's judge, the CodeRabbit
# sweep before 0.24.1).
SPENT = ("okl_commit", "error", "usd", "output_tokens", "models")


def lines(out: Path) -> list[Row]:
    """Every line written so far: answers, tries used, and calls caught in a stop."""
    return [json.loads(line) for line in out.read_text().splitlines()] if out.exists() else []


def answered(out: Path, read: Callable[[Path], list[Row]] = lines) -> list[Row]:
    """The rows with an answer, read as `read` reads them."""
    return [r for r in read(out) if not r.get("unanswered") and not r.get("stopped")]


def of_calls(out: Path, calls: list[Row], ident: Callable[[Row], Hashable],
             read: Callable[[Path], list[Row]] = lines) -> list[Row]:
    """The rows in `out` of the calls planned now, answered or not. A rows file keeps every run's rows, and a run
    whose prompts changed since leaves the earlier run's there: §4bl's re-run on whole input counted the cut run's
    $42.75 in its own cost (2026-12-18). Which run a row is of, its call's identity says."""
    want = {ident(c) for c in calls}
    return [r for r in read(out) if ident(r) in want]


def cost(out: Path, calls: list[Row], ident: Callable[[Row], Hashable],
         read: Callable[[Path], list[Row]] = lines) -> float:
    """What the planned `calls` cost at API prices, the ones with no answer too: a try that failed was still paid
    for. A row of a call not planned now, an earlier run's for another prompt, is not this run's cost."""
    return round(sum(r.get("usd") or 0.0 for r in of_calls(out, calls, ident, read)), 2)


def cost_beside(out: Path, calls: list[Row], ident: Callable[[Row], Hashable],
                read: Callable[[Path], list[Row]] = lines) -> float:
    """What every row in `out` cost that `cost`, given the same `read`, does not count: an earlier run's, a
    call's read from a prompt since changed, or a row `read` leaves out. Paid for, and kept beside a receipt's cost
    rather than in it, so the two sum to what the file records as billed and a total over the planned calls never
    hides any of it (the lesson review of the fix above). Counted over the rows `read` keeps, evals/lesson_finding.py's
    receipt reported neither the cut run's $42.75, whose rows its reader leaves out, nor where it went (the lesson
    review of #617)."""
    with tempfile.TemporaryDirectory(prefix="okl-rows-") as room:
        # Both sums read one copy of the file: read twice, a row a run appended between the two reads was in the
        # planned calls' sum only, and the rest came out below zero (the CodeRabbit review of #617).
        rows = Path(room) / out.name
        if out.exists():
            rows.write_bytes(out.read_bytes())
        billed = sum(r.get("usd") or 0.0 for r in lines(rows))
        return round(billed - sum(r.get("usd") or 0.0 for r in of_calls(rows, calls, ident, read)), 2)


def no_answer(out: Path, calls: list[Row], ident: Callable[[Row], Hashable],
              read: Callable[[Path], list[Row]] = lines) -> dict[str, int]:
    """How many of the planned `calls` gave no answer, by whether they used a try."""
    got = of_calls(out, calls, ident, read)
    return {"used_a_try": sum(bool(r.get("unanswered")) for r in got), "in_a_stop": sum(bool(r.get("stopped")) for r in got)}


# What the CLI says when the account, not the call, is the reason there is no answer. Such a call says
# nothing about the model and must use no try, wherever it falls: two models' calls mixed in one order let
# one model's limit fall between the other's answers, where "several in a row" never sees it (REPORT §4br).
LIMIT_WORDS = ("usage credits", "session limit", "hour limit", "usage limit", "rate limit")


def limited(row: Row) -> bool:
    """Whether a call got no answer because a usage limit was hit."""
    return any(w in str(row.get("error") or "").lower() for w in LIMIT_WORDS)


def usable(row: Row) -> bool:
    """Whether a call ran and gave an answer that can be read."""
    return not row.get("error") and bool(row.get("ok"))


def _write(out: Path, rows: list[Row]) -> None:
    with out.open("a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _since(out: Path, start: int) -> list[Row]:
    """The rows written to `out` after its first `start` bytes: one run's own."""
    if not out.exists():
        return []
    with out.open("rb") as f:
        f.seek(start)
        return [json.loads(line) for line in f.read().decode().splitlines() if line.strip()]


def _cancel(future: Any) -> bool:
    """Ask a queued call not to run. False when it is already running or done, and then its answer is kept."""
    return bool(future.cancel())


def left(calls: list[Row], out: Path, ident: Callable[[Row], Hashable], tries: int,
         read: Callable[[Path], list[Row]] = lines) -> list[Row]:
    """The calls with no answer yet and a try left, in the order given.

    `read` is how a harness reads its saved rows, when that is not the file as written: one that reads a row
    an older version of it wrote as a try used must have the runner read it so too. evals/pick_pages.py sent
    such a call to be run again and this dropped it as answered, on every resume (the CodeRabbit sweep
    before 0.22.0)."""
    done = {ident(r) for r in answered(out, read)}
    used = Counter(ident(r) for r in read(out) if r.get("unanswered"))
    return [c for c in calls if ident(c) not in done and used[ident(c)] < tries]


def run(calls: list[Row], one: Callable[[Row], Row], out: Path, ident: Callable[[Row], Hashable], *,
        workers: int, tries: int, stop_after: int, limit: int | None = None,
        say: Callable[[str], None] = print, read: Callable[[Path], list[Row]] = lines) -> int:
    """Run every call in `calls` that has no answer and a try left, as `read` reads the saved rows (see
    `left`). 0 when it ran them all, 2 when it stopped.

    At most `workers` calls are out at once, and the next is handed over only after the results in hand
    were read and the run chose to go on. With the whole schedule queued up front, a worker freed by a
    refused call started the next paid call before the refusal was read, and no cancel stops a call that
    has started (the CodeRabbit sweep before 0.21.0; evals/mechanism_query.py's loop already had this shape)."""
    todo = deque(left(calls, out, ident, tries, read)[:limit])
    total = len(todo)
    say(f"{total} of {len(calls)} calls to run")
    out.parent.mkdir(parents=True, exist_ok=True)
    keep = set(SPENT).union(*todo)   # every call's own fields: calls of one run need not all have the same ones

    def spent(row: Row, kind: str) -> Row:
        return {k: v for k, v in row.items() if k in keep} | {kind: True}

    def safe(call: Row) -> Row:
        try:
            return one(call)
        except Exception as e:  # noqa: BLE001 - a call that raised is a call with no answer, not the end of the run
            return {**call, "error": f"{type(e).__name__}: {e}", "ok": False, "usd": 0.0}

    start = out.stat().st_size if out.exists() else 0
    finished = itertools.count()

    def timed(call: Row) -> tuple[int, Row]:
        # Each call takes a number as it finishes. `wait` hands back a set, which has no order: a failure
        # read before a success that had finished first ended a streak the success had broken (CodeRabbit's
        # review of #558).
        row = safe(call)
        return next(finished), row

    def keep_and_stop(running: set[Future[tuple[int, Row]]], *held: list[Row]) -> None:
        # A call already running cannot be cancelled: cancel the ones not yet started first, then keep
        # what the running ones answer. Nothing in a stop uses a try, and what it cost is still kept.
        # When an interrupt lands between two steps of the loop, a call's row can be in two of these places
        # at once, or already in the file. The file is the record: each call is written once, and only if
        # this run has not written it (the CodeRabbit review of the follow-ups to #555). A run makes each
        # call at most once, so a call's identity names one row.
        rows: dict[Hashable, Row] = {}
        for r in [o.result()[1] for o in running if not _cancel(o)] + [r for rs in held for r in rs]:
            rows.setdefault(ident(r), r)
        written = {ident(r) for r in _since(out, start)}
        _write(out, [r if usable(r) else spent(r, "stopped") for k, r in rows.items() if k not in written])

    empty, n = 0, 0
    waiting: list[Row] = []
    in_hand: list[Row] = []          # rows read from their calls and not yet written or set to wait
    running: set[Future[tuple[int, Row]]] = set()
    with ThreadPoolExecutor(workers) as pool:
        # Handing calls over is inside the guard too: a Ctrl-C there once left the pool to run every call it
        # held on the way out and wrote none of them (the CodeRabbit sweep before 0.21.0).
        try:
            while todo or running:
                while todo and len(running) < workers:
                    running.add(pool.submit(timed, todo.popleft()))
                # The finished calls leave `running` only once their rows are in hand. Taken out with `wait`'s
                # answer, a Ctrl-C before their rows were read found them in neither place a stop reads, and
                # their paid answers were lost (the CodeRabbit review of the follow-ups to #555).
                done = wait(running, return_when=FIRST_COMPLETED)[0]
                in_hand = [row for _, row in sorted((f.result() for f in done), key=lambda got: got[0])]
                running -= done
                while in_hand:
                    row = in_hand[0]
                    n += 1
                    if limited(row):
                        say(f"  [{n}/{total}] {ident(row)}: USAGE LIMIT {str(row.get('error'))[:80]}")
                        say("a usage limit was hit: stopping, and no call uses a try for it")
                        keep_and_stop(running, in_hand, waiting)
                        return 2
                    empty = 0 if usable(row) else empty + 1
                    if usable(row):
                        _write(out, [spent(lost, "unanswered") for lost in waiting] + [row])
                        waiting = []
                    else:
                        waiting.append(row)
                    in_hand = in_hand[1:]
                    say(f"  [{n}/{total}] {ident(row)}: {'ok' if usable(row) else 'NO ANSWER ' + str(row.get('error'))[:80]}")
                    if empty >= stop_after:
                        say(f"{stop_after} calls in a row gave no answer: stopping (a usage limit looks like this)")
                        keep_and_stop(running, in_hand, waiting)
                        return 2
        except BaseException:
            # An interrupt, or an error in this loop, must not lose what was paid for: without this the
            # pool would still run every call it holds on its way out and write none of them (the review
            # before the pull request; REPORT §4bc's erratum is the same loss in an older loop).
            keep_and_stop(running, in_hand, waiting)
            raise
    _write(out, [spent(lost, "unanswered") for lost in waiting])
    return 0
