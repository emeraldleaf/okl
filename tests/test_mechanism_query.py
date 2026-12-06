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


FAILED = "failed"


def _a_run(monkeypatch, tmp_path, answer, cost=0.0):
    """Calls answered by `answer(n)` for the n-th call: a list of mechanisms, None for a reply that names
    none, or FAILED for a call sandbox.ask reports as failed (a timeout: a usage limit's own text stops the
    run at once, tested apart)."""
    asked = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        asked.append(text)
        got = answer(len(asked))
        if got == FAILED:
            return {"result": "", "models": ["m"], "cost_usd": cost, "error": "timed out after 300s"}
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


def test_a_call_that_fails_once_is_answered_on_its_second_try(monkeypatch, tmp_path):
    """A failed call is held until the next gets through, then counts as a try; its second try's answer is
    the one kept."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: FAILED if n == 1 else ["a lock is held across a call"])
    assert mq.call_all(JOBS) == 0 and mq.tries_used() == {("t1", "diff", "sha1"): 1}
    assert mq.call_all(JOBS) == 0 and len(asked) == 4
    assert sorted(k[0] for k in mq.cached()) == ["t1", "t2", "t3"]
    assert mq.call_all(JOBS) == 0 and len(asked) == 4


def test_three_failed_calls_in_a_row_stop_the_run_and_use_no_try(monkeypatch, tmp_path):
    """Three calls in a row that failed, the backstop for a limit whose text is not recognised: no answer
    kept, no try held against a call."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: FAILED)
    assert mq.call_all(JOBS) == 2 and mq.cached() == {} and not mq.tries_used()
    assert all(r.get("stopped") for r in mq.lines()) and len(mq.lines()) == 3
    assert mq.call_all(JOBS) == 2 and len(asked) == 6                # every call still has both its tries


def test_replies_that_name_no_mechanism_use_their_tries_and_never_stop_the_run(monkeypatch, tmp_path):
    """A model that answers but badly is no usage limit: each call uses a try, and after two the run is done
    rather than paying three calls on every start."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None)
    assert mq.call_all(JOBS) == 0 and len(asked) == 3 and not any(r.get("stopped") for r in mq.lines())
    assert mq.call_all(JOBS) == 0 and len(asked) == 6
    assert mq.call_all(JOBS) == 0 and len(asked) == 6 and set(mq.tries_used().values()) == {2}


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
        if n == 1:
            return {"result": json.dumps({"mechanisms": ["held"]}), "models": ["m"], "cost_usd": 0.1}
        return {"result": "", "models": ["m"], "cost_usd": 0.1, "error": "timed out after 300s"}

    monkeypatch.setattr(mq, "print", say, raising=False)
    monkeypatch.setattr(mq.sb, "ask", ask)
    assert mq.call_all(jobs) == 2
    rows = mq.lines()
    assert len(mq.cached()) == 1                                    # the held call's answer, kept
    assert sum(bool(r.get("stopped")) for r in rows) == len(started) - 1 >= 3 and not mq.tries_used()
    assert round(sum(r["usd"] for r in rows), 2) == round(0.1 * len(started), 2)
    # No call starts once the third failure is read: those read, plus at most WORKERS running, plus what
    # finished beside the third. The whole queue submitted at once let every job start (CodeRabbit).
    assert len(started) <= mq.STOP_AFTER_FAILED + 2 * mq.WORKERS - 1 < len(jobs)


def test_an_answer_from_another_model_or_effort_is_not_reused(monkeypatch, tmp_path):
    """The cache is keyed by prompt, and read only for the model and effort this run asks."""
    monkeypatch.setattr(mq, "OUT", tmp_path / "rows.jsonl")
    mq.write([{"id": "t1", "source": "diff", "prompt_sha256": "sha1", "model": "sonnet", "effort": mq.EFFORT,
               "usd": 0.1, "mechanisms": ["x"]},
              {"id": "t1", "source": "diff", "prompt_sha256": "sha1", "model": mq.MODEL, "effort": "high",
               "usd": 0.1, "mechanisms": ["x"]}])
    assert mq.cached() == {} and mq.lines() == []


def test_a_call_out_of_tries_is_a_miss_at_every_cutoff(monkeypatch):
    """No mechanism named, nothing reached: past every real place and every K, even on a list of three."""
    monkeypatch.setattr(mq.pp, "listed", lambda task: (["n_1", "n_2", "n_3"], set(), {}))
    got = mq.last_place({"id": "t1", "lesson": "n_2"})
    assert set(got) == {a + s for a in mq.ARMS for s in ("", "+governing")}
    assert all(place > max(mq.pp.KS) for place in got.values())
    assert mq.rates([got], "mech-fused")["n_top100"] == 0


def test_a_lesson_named_across_a_line_break_withholds_the_issue(monkeypatch):
    """A name no single sentence holds whole is still the name: the issue is not queried."""
    task = {"lesson": "n_abc", "lesson_text": "[n_abc] Rule · Validate request deadlines after request\nbody",
            "defect": "d", "fix": "f"}
    wrapped = {"title": "t", "body": "We should validate request\ndeadlines after request, as before."}
    text, removed, _near = mq.issue_text(task, [wrapped])
    assert text is None and removed
    plain = {"title": "t", "body": "Nothing here names it.\nValidate request deadlines after request. More."}
    text, removed, _near = mq.issue_text(task, [plain])
    assert text == "t\nNothing here names it.\nMore." and len(removed) == 1


def test_an_edit_entry_with_no_text_leaves_the_issue_out(monkeypatch):
    """GitHub may hold an edit with no diff: the text as first filed is then unknown, not the word None."""
    got = {"title": "t", "createdAt": "2026-01-01T00:00:00Z", "body": "now",
           "userContentEdits": {"nodes": [{"editedAt": "2026-01-01T00:00:00Z", "diff": None}]},
           "timelineItems": {"nodes": []}}
    monkeypatch.setattr(mq, "gh", lambda *a: json.dumps({"data": {"repository": {"issue": got}}}))
    assert mq.first_filed(7) is None
    got["userContentEdits"]["nodes"][0]["diff"] = ""
    assert mq.first_filed(7)["body"] == ""


def test_a_call_whose_cost_was_not_reported_is_not_counted_as_free(monkeypatch, tmp_path):
    """A missing cost stays unknown, so the receipt counts it apart; an explicit zero stays zero."""
    monkeypatch.setattr(mq, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(mq, "WORKERS", 1)
    answers = iter([{"result": json.dumps({"mechanisms": ["x"]}), "models": ["m"]},
                    {"result": json.dumps({"mechanisms": ["y"]}), "models": ["m"], "cost_usd": 0.0}])
    monkeypatch.setattr(mq.sb, "ask", lambda *a, **k: next(answers))
    assert mq.call_all(JOBS[:2]) == 0
    assert [r["usd"] for r in mq.lines()] == [None, 0.0]


def test_an_issue_with_nothing_left_after_scrubbing_gives_no_text():
    """Every sentence names the right lesson: the text is empty, which main leaves out rather than send the
    framing alone to the model."""
    task = {"lesson": "n_abc", "lesson_text": "[n_abc] Rule · Validate request deadlines after request\nbody",
            "defect": "d", "fix": "f"}
    text, removed, _near = mq.issue_text(task, [{"title": "n_abc", "body": "See n_abc."}])
    assert text == "" and len(removed) == 2


def test_a_usage_limit_between_answers_stops_the_run_and_uses_no_try(monkeypatch, tmp_path):
    """A refusal for the account's limit falls between answered calls: three in a row never sees it, and it
    was written as the call's try. Its error text stops the run at once; neither it nor a call held then
    uses a try, and the answer before it is kept."""
    replies = iter([{"result": "", "error": "timed out after 300s"},
                    {"result": json.dumps({"mechanisms": ["x"]})},
                    {"result": "", "error": "You're out of usage credits"},
                    {"result": json.dumps({"mechanisms": ["y"]})}])
    monkeypatch.setattr(mq, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(mq, "WORKERS", 1)
    monkeypatch.setattr(mq.sb, "ask", lambda *a, **k: next(replies) | {"models": ["m"], "cost_usd": 0.01})
    jobs = [{"id": f"t{n}", "source": "diff", "prompt": f"change {n}", "sha": f"sha{n}"} for n in range(1, 5)]
    assert mq.call_all(jobs) == 2
    rows = mq.lines()
    assert [k[0] for k in mq.cached()] == ["t2"] and mq.tries_used() == {("t1", "diff", "sha1"): 1}
    assert [r["id"] for r in rows if r.get("stopped")] == ["t3"] and len(rows) == 3     # t4 never started
