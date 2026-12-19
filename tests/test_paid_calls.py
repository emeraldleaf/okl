"""The loop every paid eval run shares: one more try, a stop that uses none, and nothing paid for lost."""
import importlib.util
import itertools
import json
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
    assert paid.no_answer(out, CALLS, ident) == {"used_a_try": 2, "in_a_stop": 0}
    assert paid.cost(out, CALLS, ident) == 0.7 and len(paid.answered(out)) == 5                # five answers and two failed tries


def test_a_call_with_no_answer_keeps_which_models_replied(tmp_path):
    """A row with no answer kept only its cost, error and commit, so the models that replied were dropped and a
    receipt built from such rows said `"models": []` though a model had answered (realwork_label's judge, the
    CodeRabbit sweep before 0.24.1)."""
    out = tmp_path / "rows.jsonl"

    def one(call):
        return {**call, "okl_commit": "abc1234", "ok": False, "error": None, "usd": 0.1, "models": ["claude-x"],
                "said": "a reply with no label in it"}
    assert _run(one, out, limit=1) == 0
    row = paid.lines(out)[0]
    assert row["unanswered"] is True and row["models"] == ["claude-x"] and "said" not in row


def test_a_limit_runs_only_that_many(tmp_path):
    """A limit is a smoke run."""
    out = tmp_path / "rows.jsonl"
    assert _run(_one(lambda n, c: True), out, limit=2) == 0 and len(paid.answered(out)) == 2


def test_the_runner_reads_the_saved_rows_as_the_harness_does(tmp_path):
    """A harness that reads a row an older version wrote as a try used gets its one more try from the runner,
    which read the row as written and dropped the call (the CodeRabbit sweep before 0.22.0)."""
    out = tmp_path / "rows.jsonl"
    out.write_text('{"id": "t1", "arm": "a", "old": true}\n')
    def read(path):
        return [{**r, "unanswered": True} if r.get("old") else r for r in paid.lines(path)]
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)][0] == ("t2", "a")
    assert _run(_one(lambda n, c: True), out, read=read) == 0
    assert [ident(r) for r in paid.answered(out, read)][0] == ("t1", "a") and paid.left(CALLS, out, ident, 2, read) == []


def test_three_unanswered_calls_in_a_row_stop_the_run_and_use_no_try(tmp_path):
    """A usage limit looks like three calls in a row with no answer: no row, and nothing held against a call."""
    out = tmp_path / "rows.jsonl"
    assert _run(_one(lambda n, c: False), out) == 2 and paid.answered(out) == []
    assert paid.no_answer(out, CALLS, ident)["used_a_try"] == 0 and paid.no_answer(out, CALLS, ident)["in_a_stop"] >= 3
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
    assert paid.no_answer(out, CALLS, ident) == {"used_a_try": 0, "in_a_stop": len(started) - 1}
    assert paid.cost(out, CALLS, ident) == round(0.1 * len(started), 2)                         # every call that ran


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
    assert paid.cost(out, CALLS, ident) == round(0.1 * len(started), 2) and paid.no_answer(out, CALLS, ident) == {"used_a_try": 0, "in_a_stop": 0}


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
    assert paid.no_answer(out, CALLS, ident)["used_a_try"] == 0 and paid.no_answer(out, CALLS, ident)["in_a_stop"] == 2
    answered = {ident(r) for r in paid.answered(out)}
    assert ("t2", "a") not in answered and ("t3", "a") not in answered and ("t1", "a") in answered
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [ident(c) for c in CALLS if ident(c) not in answered]
    assert paid.limited({"error": "You've hit your session limit · resets 2am"}) and not paid.limited({"error": "timed out"})


def _pool(on_submit):
    """The pool `run` uses, with `on_submit(call)` told of each call before it is handed over."""
    class Pool(paid.ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            on_submit(args[0])
            return super().submit(fn, *args, **kwargs)
    return Pool


def test_a_call_is_handed_to_the_pool_only_after_the_results_before_it_were_read_so_a_limit_starts_no_other(tmp_path, monkeypatch):
    """With the whole schedule queued up front, a worker freed by a refused call started the next paid call
    before the refusal was read, and no cancel stops a call already running (the CodeRabbit sweep before
    0.21.0): one worker hands over one call, and a usage limit on it leaves every other call unstarted."""
    out, started, submitted = tmp_path / "rows.jsonl", [], []

    def one(call):
        started.append(call["id"])
        limit = "You've hit your session limit · resets 2am" if call["id"] == "t1" else None
        return {**call, "okl_commit": "abc1234", "ok": limit is None, "error": limit, "usd": 0.1}

    monkeypatch.setattr(paid, "ThreadPoolExecutor", _pool(lambda call: submitted.append(call["id"])))
    assert paid.run(CALLS, one, out, ident, workers=1, tries=2, stop_after=3, say=lambda s: None) == 2
    assert submitted == ["t1"] and started == ["t1"]
    assert paid.no_answer(out, CALLS, ident) == {"used_a_try": 0, "in_a_stop": 1} and paid.cost(out, CALLS, ident) == 0.1
    assert len(paid.left(CALLS, out, ident, 2)) == 6                              # the refused call too keeps both tries


def test_a_run_with_no_failure_keeps_every_worker_busy_and_never_more_calls_out_than_workers(tmp_path, monkeypatch):
    """Handing over a call only once a result is read must not make a good run serial: the first three
    calls run together, and at no handover are more than `workers` calls out and unread."""
    out, together, submitted, read, out_at_handover = tmp_path / "rows.jsonl", threading.Barrier(3), [], [], []

    def handed(call):
        out_at_handover.append(len(submitted) - len(read))
        submitted.append(call["id"])

    def one(call):
        if call["id"] in ("t1", "t2", "t3"):
            together.wait(30)            # breaks, and the call has no answer, unless all three run at once
        return {**call, "okl_commit": "abc1234", "ok": True, "error": None, "usd": 0.1}

    def say(text):
        if text.startswith("  ["):
            read.append(text)

    monkeypatch.setattr(paid, "ThreadPoolExecutor", _pool(handed))
    assert paid.run(CALLS, one, out, ident, workers=3, tries=2, stop_after=3, say=say) == 0
    assert len(paid.answered(out)) == 6 and sorted(submitted) == [c["id"] for c in CALLS]
    assert max(out_at_handover) == 2                                              # with this one, three out at most


def test_an_interrupt_while_calls_are_handed_over_keeps_the_rows_of_those_already_handed(tmp_path, monkeypatch):
    """Ctrl-C can come while calls are being handed to the pool, before any result is read. The pool still
    waits on the way out for the calls it holds, so they are paid for; before the CodeRabbit sweep before
    0.21.0 none of their rows was written, and a resume paid for them again."""
    out, started, both = tmp_path / "rows.jsonl", [], threading.Event()

    def handed(call):
        if call["id"] == "t3":
            assert both.wait(30)         # the first two are running, so no cancel can stop them
            raise KeyboardInterrupt

    def one(call):
        started.append(call["id"])
        if len(started) == 2:
            both.set()
        return {**call, "okl_commit": "abc1234", "ok": True, "error": None, "usd": 0.1}

    monkeypatch.setattr(paid, "ThreadPoolExecutor", _pool(handed))
    with pytest.raises(KeyboardInterrupt):
        paid.run(CALLS, one, out, ident, workers=3, tries=2, stop_after=3, say=lambda s: None)
    assert sorted(started) == ["t1", "t2"]
    assert sorted(r["id"] for r in paid.answered(out)) == ["t1", "t2"] and paid.cost(out, CALLS, ident) == 0.2
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [(f"t{n}", "a") for n in range(3, 7)]



@pytest.mark.parametrize("where", ["as the finished calls are read", "after a row is written"])
def test_an_interrupt_between_two_steps_of_the_loop_keeps_each_paid_row_and_writes_none_twice(tmp_path, monkeypatch, where):
    """The CodeRabbit review of the follow-ups to #555: `wait` handed back the finished calls and the loop took them
    out of the running set at once, so Ctrl-C before their rows were read found them in neither place a stop reads,
    and their paid answers were lost; Ctrl-C after a row was written and before it left the rows in hand wrote it
    twice. A finished call stays where a stop reads it until its row is written, and a stop writes no call twice."""
    out, real_wait, real_write = tmp_path / "rows.jsonl", paid.wait, paid._write
    if where == "as the finished calls are read":
        class Interrupted(set):
            def __iter__(self):              # Ctrl-C lands as the loop reads the calls `wait` handed back
                raise KeyboardInterrupt

        monkeypatch.setattr(paid, "wait", lambda fs, return_when: (Interrupted(real_wait(fs, return_when=return_when)[0]), set()))
    else:
        writes = itertools.count()

        def write(path, rows):               # Ctrl-C lands once the first row is in the file
            real_write(path, rows)
            if next(writes) == 0:
                raise KeyboardInterrupt

        monkeypatch.setattr(paid, "_write", write)
    with pytest.raises(KeyboardInterrupt):
        _run(_one(lambda n, c: True), out)
    assert [ident(r) for r in paid.lines(out)] == [("t1", "a")] and paid.cost(out, CALLS, ident) == 0.1
    assert [ident(c) for c in paid.left(CALLS, out, ident, 2)] == [(f"t{n}", "a") for n in range(2, 7)]


def test_finished_calls_are_read_in_the_order_they_finished_so_a_success_breaks_the_streak(tmp_path, monkeypatch):
    """`wait` hands back the finished calls as a set, which has no order: after two failures, a success and a
    failure that finished together, read failure first, stopped the run at three though the success had broken
    the streak (CodeRabbit's review of #558). Here `wait` hands them back newest first; the run reads them in the
    order they finished."""
    out, t3_done = tmp_path / "rows.jsonl", threading.Event()

    def one(call):
        if call["id"] == "t4":
            t3_done.wait(30)                       # t4 finishes after t3, so t3 took its number first
        ok = call["id"] == "t3"
        return {**call, "okl_commit": "abc1234", "ok": ok, "error": None if ok else "no reply", "usd": 0.1}

    class Pool(paid.ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            f = super().submit(fn, *args, **kwargs)
            if args[0]["id"] == "t3":
                f.add_done_callback(lambda _: t3_done.set())
            return f

    class NewestFirst(set):
        def __iter__(self):
            def finished_at(f):
                got = f.result()
                return int((got[1] if isinstance(got, tuple) else got)["id"][1:])
            return iter(sorted(super().__iter__(), key=finished_at, reverse=True))

    def every_one_finished(fs, return_when):
        for f in list(fs):
            f.result(timeout=30)
        return NewestFirst(fs), set()

    monkeypatch.setattr(paid, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(paid, "wait", every_one_finished)
    assert paid.run(CALLS[:4], one, out, ident, workers=2, tries=2, stop_after=3, say=lambda s: None) == 0
    assert [r["id"] for r in paid.lines(out) if paid.usable(r)] == ["t3"]


def test_cost_and_calls_with_no_answer_count_only_the_rows_of_the_calls_planned_now(tmp_path):
    """A rows file keeps every run's rows. §4bl's re-run on whole input counted the cut run's $42.75, whose prompts
    no call planned now sends, as its own (2026-12-18). A row's call identity says its run, and what the other rows
    cost is kept beside the receipt's cost, so nothing billed goes unreported."""
    out = tmp_path / "rows.jsonl"
    earlier = [{"id": "t1", "arm": "old", "usd": 0.5, "stopped": True}, {"id": "t9", "arm": "a", "usd": 0.5, "unanswered": True}]
    out.write_text("".join(json.dumps(r) + "\n" for r in earlier))
    assert _run(_one(lambda n, c: 1), out) == 0
    assert paid.cost(out, CALLS, ident) == round(0.1 * len(CALLS), 2)
    assert paid.no_answer(out, CALLS, ident) == {"used_a_try": 0, "in_a_stop": 0}
    assert paid.cost_beside(out, CALLS, ident) == 1.0                               # the earlier rows' cost
    # A reader that leaves rows out leaves their cost beside, never nowhere (the lesson review of #617).
    def read(o):
        return [r for r in paid.lines(o) if r["id"] != "t1"]
    billed = round(sum(r["usd"] for r in paid.lines(out)), 2)
    assert round(paid.cost(out, CALLS, ident, read) + paid.cost_beside(out, CALLS, ident, read), 2) == billed
    assert len(paid.lines(out)) == len(CALLS) + 2                                   # the earlier rows stay in the file

    def appending(o):                       # a run still writing appends a planned call's row between two reads
        with out.open("a") as f:
            f.write(json.dumps({"id": "t2", "arm": "a", "usd": 5.0}) + "\n")
        return paid.lines(o)
    assert paid.cost_beside(out, CALLS, ident, appending) == 1.0     # one copy read: never below zero
