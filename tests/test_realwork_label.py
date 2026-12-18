"""evals/realwork_label.py, REPORT §4al's judge: each call goes through evals/sandbox.ask at a pinned effort and keeps
what it cost and which model answered, a usage limit stops the run, and a lesson a reply leaves out is asked once
more on its own. Until 2026-12-18 its calls went straight to the CLI and kept neither (found pricing the #572 re-runs)."""
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DIFF = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"
IDS = [f"L{n:02d}" for n in range(22)]
TASK = {"pr": 7, "title": "a title", "issues": [], "base": "b", "commit": "c", "lessons": IDS}
TEXTS = {i: f"[{i}] (Rule) lesson {i}" for i in IDS}
LIMIT = {"error": "You've hit your usage limit", "effort": "medium", "models": [], "cost_usd": 0.0}


@pytest.fixture
def rl(monkeypatch, tmp_path):
    """The script as a module, its labels and call rows in tmp_path, and every change one small diff."""
    monkeypatch.syspath_prepend(str(REPO / "evals"))   # undone after each test, so no other test leans on it
    spec = importlib.util.spec_from_file_location("realwork_label", REPO / "evals" / "realwork_label.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "LABELS", tmp_path / "labels.jsonl")
    monkeypatch.setattr(mod, "CALLS", tmp_path / "calls.jsonl")
    monkeypatch.setattr(mod, "git", lambda *_a: DIFF)
    return mod


def asked_about(prompt: str) -> list[str]:
    """The lessons a prompt asks the judge about."""
    return [i for i in IDS if f"[{i}]" in prompt]


def reply(ids: list[str], leave_out: tuple[str, ...] = ()) -> dict:
    """What evals/sandbox.ask returns for a judge that labelled `ids`, but for `leave_out`."""
    labels = [{"id": i, "verdict": "no", "evidence": ""} for i in ids if i not in leave_out]
    return {"result": f"Here: {json.dumps(labels)}", "models": ["claude-opus-5-5"], "cost_usd": 0.25, "effort": "medium"}


def rows(path: Path) -> list[dict]:
    """A file's JSON lines."""
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_each_call_goes_through_the_sandbox_keeps_its_cost_and_a_left_out_lesson_is_asked_again(rl, monkeypatch, capsys):
    """Twenty lessons a call, a pinned judge and effort, from a room outside the checkout; each call's cost kept."""
    asked: list[dict] = []

    def ask(argv, prompt, *, model, effort, timeout, cwd):
        ids = asked_about(prompt)
        asked.append({"ids": ids, "model": model, "effort": effort, "inside": rl.sb.inside_repo(cwd), "argv": argv})
        return reply(ids, leave_out=("L05",) if len(ids) == 20 else ())
    monkeypatch.setattr(rl.sb, "ask", ask)
    assert rl.label([TASK], TEXTS, workers=1) == 0
    assert [a["ids"] for a in asked] == [IDS[:20], IDS[20:], ["L05"]]        # L05 once more, on its own
    assert {(a["model"], a["effort"], a["inside"]) for a in asked} == {("opus", "medium", False)}
    assert all("--tools" in a["argv"] and "--restricted" in a["argv"] for a in asked)
    labels = rows(rl.LABELS)
    assert sorted(r["lesson"] for r in labels) == IDS
    assert {(tuple(r["models"]), r["effort"], r["input"], r["prompt"]) for r in labels} == \
        {(("claude-opus-5-5",), "medium", rl.wi.VERSION, rl.PROMPT_SHA)}
    assert [c["usd"] for c in rows(rl.CALLS)] == [0.25] * 3
    receipt = json.loads(capsys.readouterr().out)
    assert (receipt["labels"], receipt["api_priced_usd"], receipt["stopped"]) == ({"no": 22}, 0.75, False)
    assert receipt["models"] == ["claude-opus-5-5"] and "--effort medium" in receipt["judge"]
    assert receipt["calls"] == {"first": 2, "second": 1, "no_answer_used_a_try": 0, "no_answer_in_a_stop": 0}


def test_a_usage_limit_stops_the_run_and_the_next_asks_only_what_has_no_answer(rl, monkeypatch, capsys):
    """The limit is the account's answer, not the judge's: no try is used, no second round starts, and the next
    run neither pays again for the labels it has nor asks the left-out round before the first is done."""
    replies = iter([reply(IDS[:20]), LIMIT])
    monkeypatch.setattr(rl.sb, "ask", lambda *_a, **_k: next(replies))
    assert rl.label([TASK], TEXTS, workers=1) == 2
    stopped = json.loads(capsys.readouterr().out)
    assert stopped["stopped"] is True and stopped["labels"] == {"no": 20, "unanswered": 2}
    asked: list[list[str]] = []
    monkeypatch.setattr(rl.sb, "ask", lambda _argv, prompt, **_k: asked.append(asked_about(prompt)) or reply(asked_about(prompt)))
    assert rl.label([TASK], TEXTS, workers=1) == 0
    assert asked == [IDS[20:]]
    done = json.loads(capsys.readouterr().out)
    assert (done["labels"], done["api_priced_usd"], done["calls"]["no_answer_in_a_stop"]) == ({"no": 22}, 0.5, 1)


def test_labels_read_through_another_input_are_refused_before_any_call(rl, monkeypatch):
    """§4al's own labels read each change cut at 60,000 characters and carry no input: a run that adds to them
    would hold two inputs and say neither."""
    rl.LABELS.write_text(json.dumps({"pr": 7, "lesson": "L00", "verdict": "no", "prompt": rl.PROMPT_SHA}) + "\n")
    monkeypatch.setattr(rl.sb, "ask", lambda *_a, **_k: pytest.fail("a call was made"))
    with pytest.raises(SystemExit) as stop:
        rl.label([TASK], TEXTS, workers=1)
    assert stop.value.code == 2


def test_label_batch_asks_a_left_out_lesson_once_more_through_the_sandbox(rl, monkeypatch, tmp_path):
    """The batch §4ap's and §4aq's keys label with, in loops of their own: the same judge at the same effort."""
    asked: list[tuple] = []

    def ask(argv, prompt, *, model, effort, timeout, cwd):
        asked.append((asked_about(prompt), model, effort))
        return reply(asked_about(prompt), leave_out=("L01",))
    monkeypatch.setattr(rl.sb, "ask", ask)
    got = rl.label_batch(TASK, IDS[:3], TEXTS, "the change", tmp_path)
    assert asked == [(IDS[:3], "opus", "medium"), (["L01"], "opus", "medium")]
    assert [(r["lesson"], r["verdict"], r.get("error")) for r in got] == \
        [("L00", "no", None), ("L01", None, "not answered after a second ask"), ("L02", "no", None)]
    assert {r["effort"] for r in got} == {"medium"} and got[0]["models"] == ["claude-opus-5-5"]
    # each row's share of the calls that asked about it, so the batch's rows add up to what it cost
    assert [r["usd"] for r in got] == pytest.approx([0.25 / 3, 0.25 / 3 + 0.25, 0.25 / 3], abs=1e-6)
    assert sum(r["usd"] for r in got) == pytest.approx(0.5, abs=1e-5)


def test_a_label_from_an_earlier_prompt_is_not_counted_as_an_answer_to_todays(rl, monkeypatch, capsys):
    """A lesson's text changed since its label: the new call is asked, and when it leaves that lesson out both times
    the receipt says unanswered, not the old verdict. The other call, its prompt unchanged, is not asked again."""
    monkeypatch.setattr(rl.sb, "ask", lambda _argv, prompt, **_k: reply(asked_about(prompt)))
    assert rl.label([TASK], TEXTS, workers=1) == 0
    capsys.readouterr()
    asked: list[list[str]] = []

    def ask(_argv, prompt, **_k):
        asked.append(asked_about(prompt))
        return reply(asked_about(prompt), leave_out=("L00",))
    monkeypatch.setattr(rl.sb, "ask", ask)
    assert rl.label([TASK], {**TEXTS, "L00": "[L00] (Rule) lesson L00, reworded"}, workers=1) == 0
    assert asked == [IDS[:20], ["L00"]]
    assert json.loads(capsys.readouterr().out)["labels"] == {"no": 21, "unanswered": 1}


def test_a_batch_a_usage_limit_refused_gives_no_rows_so_a_callers_loop_can_stop(rl, monkeypatch, tmp_path):
    """review_repo's pump stops after calls in a row that return nothing; a row per lesson with no verdict kept it
    going through every round. A limit is not asked again, and a partial answer before one keeps its rows."""
    asked: list[list[str]] = []
    monkeypatch.setattr(rl.sb, "ask", lambda _argv, prompt, **_k: asked.append(asked_about(prompt)) or LIMIT)
    assert rl.label_batch(TASK, IDS[:3], TEXTS, "the change", tmp_path) == [] and asked == [IDS[:3]]
    replies = iter([reply(IDS[:3], leave_out=("L01",)), LIMIT])
    monkeypatch.setattr(rl.sb, "ask", lambda *_a, **_k: next(replies))
    got = rl.label_batch(TASK, IDS[:3], TEXTS, "the change", tmp_path)
    assert [(r["lesson"], r["verdict"], r.get("error")) for r in got] == \
        [("L00", "no", None), ("L01", None, LIMIT["error"]), ("L02", "no", None)]


def test_a_lesson_id_the_judge_shortened_is_read_as_the_one_it_names_in_its_own_call(rl, monkeypatch, tmp_path):
    """Asked to echo `seed:pack:key`, a model can answer `pack:key` or `key`; read exactly, its whole reply was
    unanswered (lesson model-echoed-ids-get-shortened). An id that could name two lessons names neither."""
    ids = ["seed:p:a", "seed:p:b", "seed:q:b"]
    said = [{"id": "a", "verdict": "needed"}, {"id": "p:b", "verdict": "no"}, {"id": "b", "verdict": "needed"}]
    replies = iter([{"result": json.dumps(said), "models": ["claude-opus-5-5"], "cost_usd": 0.25, "effort": "medium"},
                    {"result": "[]", "models": ["claude-opus-5-5"], "cost_usd": 0.25, "effort": "medium"}])
    monkeypatch.setattr(rl.sb, "ask", lambda *_a, **_k: next(replies))
    got = rl.label_batch(TASK, ids, {i: f"[{i}]" for i in ids}, "the change", tmp_path)
    assert [(r["lesson"], r["verdict"]) for r in got] == [("seed:p:a", "needed"), ("seed:p:b", "no"), ("seed:q:b", None)]


def test_a_try_paid_for_before_a_usage_limit_keeps_its_rows_and_its_cost(rl, monkeypatch, tmp_path):
    """A batch the limit refused with nothing paid gives no rows; one whose first try was paid for and gave nothing
    it could read keeps a row per lesson, and the cost of that try is on them."""
    replies = iter([{"result": "no array here", "models": ["claude-opus-5-5"], "cost_usd": 0.25, "effort": "medium"},
                    LIMIT])
    monkeypatch.setattr(rl.sb, "ask", lambda *_a, **_k: next(replies))
    got = rl.label_batch(TASK, IDS[:2], TEXTS, "the change", tmp_path)
    assert [(r["verdict"], r["error"]) for r in got] == [(None, LIMIT["error"])] * 2
    assert sum(r["usd"] for r in got) == pytest.approx(0.25, abs=1e-5)


def test_labels_from_a_judge_at_another_effort_are_not_todays_answers(rl, monkeypatch, capsys):
    """A run stopped and resumed after the judge's effort changed asks every call again, and the receipt counts
    only the labels of the judge it names (lesson n_473aec369b25)."""
    monkeypatch.setattr(rl.sb, "ask", lambda _argv, prompt, **_k: reply(asked_about(prompt)))
    assert rl.label([TASK], TEXTS, workers=1) == 0
    capsys.readouterr()
    monkeypatch.setattr(rl, "EFFORT", "high")
    monkeypatch.setattr(rl, "PIN", "opus@high")
    asked: list[list[str]] = []
    monkeypatch.setattr(rl.sb, "ask", lambda _argv, prompt, **_k: asked.append(asked_about(prompt))
                        or reply(asked_about(prompt), leave_out=("L00",)))
    assert rl.label([TASK], TEXTS, workers=1) == 0
    assert asked == [IDS[:20], IDS[20:], ["L00"]]
    assert json.loads(capsys.readouterr().out)["labels"] == {"no": 21, "unanswered": 1}
