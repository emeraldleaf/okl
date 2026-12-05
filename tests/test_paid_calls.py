"""The loop every paid eval run shares: one more try, a stop that uses none, and nothing paid for lost."""
import importlib.util
import itertools
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load(name: str):
    sys.path.insert(0, str(REPO / "evals"))
    spec = importlib.util.spec_from_file_location(name, REPO / "evals" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


paid = _load("paid_calls")
CALLS = [{"id": f"t{n}", "arm": "a"} for n in range(1, 7)]


def ident(c):
    """What makes a call one."""
    return c["id"], c["arm"]


def _one(answer):
    count = itertools.count(1)

    def one(call):
        ok = answer(next(count), call)
        return {**call, "okl_commit": "abc1234", "ok": ok, "error": None, "usd": 0.1, "picked": ["x"] if ok else None}
    return one


def _run(one, out, **kw):
    return paid.run(CALLS, one, out, ident, workers=kw.pop("workers", 1), tries=2, stop_after=3, say=lambda s: None, **kw)


def test_every_call_runs_once_and_a_second_run_has_nothing_to_do(tmp_path):
    """Each call once; with every answer in the file, a later run makes no call."""
    out = tmp_path / "rows.jsonl"
    assert _run(_one(lambda n, c: True), out) == 0
    assert sorted(ident(r) for r in paid.answered(out)) == sorted(ident(c) for c in CALLS)
    assert paid.left(CALLS, out, ident, 2) == [] and _run(_one(lambda n, c: 1 / 0), out) == 0   # no call is made


def test_an_unanswered_call_gets_one_more_try_and_no_more_and_keeps_what_it_cost(tmp_path):
    """A call with no answer is run again once; a third start runs nothing; both failed tries were paid for."""
    out = tmp_path / "rows.jsonl"
    lost = _one(lambda n, c: c["id"] != "t2")
    assert _run(lost, out) == 0 and len(paid.answered(out)) == 5
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [("t2", "a")]
    assert _run(lost, out) == 0 and paid.left(CALLS, out, ident, 2) == []          # its second try also failed
    assert paid.no_answer(out) == {"used_a_try": 2, "in_a_stop": 0}
    assert paid.cost(out) == 0.7 and len(paid.answered(out)) == 5                # five answers and two failed tries


def test_a_limit_runs_only_that_many(tmp_path):
    """A limit is a smoke run."""
    out = tmp_path / "rows.jsonl"
    assert _run(_one(lambda n, c: True), out, limit=2) == 0 and len(paid.answered(out)) == 2


def test_three_unanswered_calls_in_a_row_stop_the_run_and_use_no_try(tmp_path):
    """A usage limit looks like three calls in a row with no answer: no row, and nothing held against a call."""
    out = tmp_path / "rows.jsonl"
    assert _run(_one(lambda n, c: False), out) == 2 and paid.answered(out) == []
    assert paid.no_answer(out)["used_a_try"] == 0 and paid.no_answer(out)["in_a_stop"] >= 3
    assert len(paid.left(CALLS, out, ident, 2)) == 6                              # every call still has both tries


def test_a_stop_keeps_the_answers_of_calls_it_could_not_cancel(tmp_path):
    """A call already running when the run stops still answers: its row is kept, so it is not paid for twice."""
    out, stopping, started = tmp_path / "rows.jsonl", threading.Event(), []
    count = itertools.count(1)

    def one(call):
        n = next(count)
        started.append(n)
        if n == 1:
            # Held until the run has said it is stopping, so it is running at the stop whatever the machine's
            # speed: a fixed sleep would pass or fail by timing (lesson tq_flaky_time_random_sleep).
            assert stopping.wait(30)
        return {**call, "okl_commit": "abc1234", "ok": n == 1, "error": None, "usd": 0.1}

    def say(text):
        if "stopping" in text:
            stopping.set()

    assert paid.run(CALLS, one, out, ident, workers=3, tries=2, stop_after=3, say=say) == 2
    assert len(paid.answered(out)) == 1                                           # the held call's answer, kept
    assert paid.no_answer(out) == {"used_a_try": 0, "in_a_stop": len(started) - 1}
    assert paid.cost(out) == round(0.1 * len(started), 2)                         # every call that ran


def test_an_error_is_no_answer_even_with_a_reply():
    """A reply from a call that failed, or was answered by another model, is not an answer."""
    assert not paid.usable({"ok": True, "error": "timed out"}) and paid.usable({"ok": True, "error": None})
    assert not paid.usable({"ok": False}) and not paid.usable({})


def test_a_call_that_raises_is_a_call_with_no_answer_and_the_run_goes_on(tmp_path):
    """An exception from one call becomes its row, with the error and a try used; the others still run."""
    out = tmp_path / "rows.jsonl"

    def one(call):
        if call["id"] == "t3":
            raise RuntimeError("boom")
        return {**call, "okl_commit": "abc1234", "ok": True, "error": None, "usd": 0.1}

    assert _run(one, out) == 0 and len(paid.answered(out)) == 5
    lost = [r for r in paid.lines(out) if r.get("unanswered")]
    assert [(r["id"], r["error"]) for r in lost] == [("t3", "RuntimeError: boom")]
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [("t3", "a")]


def test_an_interrupt_keeps_every_row_that_was_paid_for_and_runs_nothing_more(tmp_path, monkeypatch):
    """Ctrl-C mid-run: queued calls are cancelled, calls that ran keep their rows, and the interrupt still ends it."""
    out, started, cancels, released = tmp_path / "rows.jsonl", [], [], threading.Event()
    real = paid._cancel

    def cancel(future):
        # The third call is held until every other call has been asked to cancel, so whether it was running
        # or still queued at the interrupt, nothing after it can start: no sleep, no timing.
        cancels.append(real(future))
        if len(cancels) == len(CALLS) - 2:
            released.set()
        return cancels[-1]

    def one(call):
        started.append(call["id"])
        if len(started) > 2:
            assert released.wait(30)
        return {**call, "okl_commit": "abc1234", "ok": True, "error": None, "usd": 0.1}

    def say(text):
        if text.startswith("  [2/"):
            raise KeyboardInterrupt

    monkeypatch.setattr(paid, "_cancel", cancel)
    with pytest.raises(KeyboardInterrupt):
        paid.run(CALLS, one, out, ident, workers=1, tries=2, stop_after=3, say=say)
    assert 2 <= len(started) <= 3                                                 # the queue did not run on the way down
    assert sorted(r["id"] for r in paid.answered(out)) == sorted(started)         # one row for each call that ran
    assert paid.cost(out) == round(0.1 * len(started), 2) and paid.no_answer(out) == {"used_a_try": 0, "in_a_stop": 0}


def test_a_usage_limit_stops_the_run_at_once_and_uses_no_try_even_between_answers(tmp_path):
    """One model's limit can fall between another model's answers, where three failures in a row never
    come: a call that says a limit was hit stops the run on its own, and neither it nor any call waiting
    for a try is held against a call."""
    out = tmp_path / "rows.jsonl"
    count = iter(range(1, 100))

    def one(call):
        n = next(count)
        error = "You're out of usage credits. Switch to another model" if n == 3 else None
        return {**call, "okl_commit": "abc1234", "ok": n not in (2, 3), "error": error, "usd": 0.1}

    assert _run(one, out) == 2
    # Calls that finished before the stop was read keep their answers (they were paid for); the limited call
    # and the one waiting for a try are kept as part of the stop, so neither has used a try.
    assert paid.no_answer(out)["used_a_try"] == 0 and paid.no_answer(out)["in_a_stop"] == 2
    answered = {ident(r) for r in paid.answered(out)}
    assert ("t2", "a") not in answered and ("t3", "a") not in answered and ("t1", "a") in answered
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [ident(c) for c in CALLS if ident(c) not in answered]
    assert paid.limited({"error": "You've hit your session limit · resets 2am"}) and not paid.limited({"error": "timed out"})

