"""#497's mechanism harness: how it keeps what each paid call cost and answered, and how many tries a call gets.

A scripted model stands in for the paid one, and the rows go to a temporary file: the real rows are private
and are not in CI (lesson n_119528a07fa5).
"""
import importlib.util
import itertools
import json
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str):
    sys.path.insert(0, str(REPO / "evals"))
    spec = importlib.util.spec_from_file_location(name, REPO / "evals" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mq = _load("mechanism_query")
JOBS = [{"id": f"t{n}", "source": "diff", "prompt": f"change {n}", "sha": f"sha{n}"} for n in (1, 2, 3)]


def _a_run(monkeypatch, tmp_path, answer, cost=0.0):
    """Calls answered by `answer(n)` for the n-th call: a list of mechanisms, or None for a reply with none."""
    asked = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        asked.append(text)
        got = answer(len(asked))
        return {"result": "no json" if got is None else json.dumps({"mechanisms": got}), "models": ["m"],
                "cost_usd": cost}

    monkeypatch.setattr(mq, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(mq, "WORKERS", 1)
    monkeypatch.setattr(mq.sb, "ask", ask)
    return asked


def test_an_unanswered_call_gets_one_more_try_and_no_more(monkeypatch, tmp_path):
    """A reply with no mechanisms is run again once, on the next start; a third start runs nothing."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None if n in (2, 4) else ["a retry needs a deadline"])
    assert mq.call_all(JOBS) == 0 and len(asked) == 3 and len(mq.cached()) == 2
    assert mq.tries_used() == {("t2", "diff", "sha2"): 1}
    assert mq.call_all(JOBS) == 0 and len(asked) == 4 and len(mq.cached()) == 2     # its second try also failed
    assert mq.call_all(JOBS) == 0 and len(asked) == 4


def test_a_call_that_answers_on_its_second_try_is_answered(monkeypatch, tmp_path):
    """Failing once does not lose the call: the second try's answer is the one kept."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None if n == 1 else ["a lock is held across a call"])
    assert mq.call_all(JOBS) == 0 and mq.call_all(JOBS) == 0 and len(asked) == 4
    assert sorted(k[0] for k in mq.cached()) == ["t1", "t2", "t3"]
    assert mq.call_all(JOBS) == 0 and len(asked) == 4


def test_three_unanswered_calls_in_a_row_stop_the_run_and_use_no_try(monkeypatch, tmp_path):
    """A usage limit looks like three calls in a row with no answer: no answer kept, no try held against a call."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None)
    assert mq.call_all(JOBS) == 2 and mq.cached() == {} and not mq.tries_used()
    assert all(r.get("stopped") for r in mq.lines()) and len(mq.lines()) == 3
    assert mq.call_all(JOBS) == 2 and len(asked) == 6                # every call still has both its tries


def test_a_call_with_no_mechanisms_keeps_what_it_cost(monkeypatch, tmp_path):
    """A try that failed was paid for: its row carries the cost, and it is no answer."""
    _a_run(monkeypatch, tmp_path, lambda n: None if n == 2 else ["a cache is keyed by its prompt"], cost=0.1)
    assert mq.call_all(JOBS) == 0 and mq.call_all(JOBS) == 0
    rows = mq.lines()
    assert len(rows) == 4 and sum(bool(r.get("unanswered")) for r in rows) == 1 and len(mq.cached()) == 3
    assert round(sum(r["usd"] for r in rows), 2) == 0.4             # three answers and the try that gave none


def test_a_stop_keeps_the_answers_of_calls_it_could_not_cancel(monkeypatch, tmp_path):
    """A call already running when the run stops still answers: its row is kept, so it is not paid for twice,
    and every call that ran is written with its cost."""
    jobs = [{"id": f"t{n}", "source": "diff", "prompt": f"change {n}", "sha": f"sha{n}"} for n in range(1, 13)]
    _a_run(monkeypatch, tmp_path, lambda n: ["x"])
    monkeypatch.setattr(mq, "WORKERS", 3)
    order, started, stopping = itertools.count(1), [], threading.Event()

    def say(*args, **kwargs):
        if args and str(args[0]).startswith("three calls in a row"):
            stopping.set()

    def ask(argv, text, *, model, effort, timeout, cwd):
        n = next(order)
        started.append(n)
        if n == 1:
            # Held until the run has said it is stopping, so it is running at the stop whatever the machine's
            # speed: a fixed sleep would pass or fail by timing (lesson tq_flaky_time_random_sleep).
            assert stopping.wait(30)
        return {"result": json.dumps({"mechanisms": ["held"]}) if n == 1 else "no json", "models": ["m"],
                "cost_usd": 0.1}

    monkeypatch.setattr(mq, "print", say, raising=False)
    monkeypatch.setattr(mq.sb, "ask", ask)
    assert mq.call_all(jobs) == 2
    rows = mq.lines()
    assert len(mq.cached()) == 1                                    # the held call's answer, kept
    assert sum(bool(r.get("stopped")) for r in rows) == len(started) - 1 >= 3 and not mq.tries_used()
    assert round(sum(r["usd"] for r in rows), 2) == round(0.1 * len(started), 2) and len(started) < len(jobs)


def test_an_answer_from_another_model_or_effort_is_not_reused(monkeypatch, tmp_path):
    """The cache is keyed by prompt, and read only for the model and effort this run asks."""
    monkeypatch.setattr(mq, "OUT", tmp_path / "rows.jsonl")
    mq.write([{"id": "t1", "source": "diff", "prompt_sha256": "sha1", "model": "sonnet", "effort": mq.EFFORT,
               "usd": 0.1, "mechanisms": ["x"]},
              {"id": "t1", "source": "diff", "prompt_sha256": "sha1", "model": mq.MODEL, "effort": "high",
               "usd": 0.1, "mechanisms": ["x"]}])
    assert mq.cached() == {} and mq.lines() == []


def test_a_call_out_of_tries_counts_last_in_every_mechanism_arm(monkeypatch):
    """No mechanism named, nothing reached: the right lesson is placed last, against the claim."""
    monkeypatch.setattr(mq.pp, "listed", lambda task: (["n_1", "n_2", "n_3"], set(), {}))
    got = mq.last_place({"id": "t1", "lesson": "n_2"})
    assert got == {a + s: 3 for a in mq.ARMS for s in ("", "+governing")}
