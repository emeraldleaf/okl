"""evals/realwork_label.py, REPORT §4al's judge: each call goes through evals/sandbox.ask at a pinned effort and keeps
what it cost and which model answered, a usage limit stops the run, and a lesson a reply leaves out is asked once
more on its own. Until 2026-12-18 its calls went straight to the CLI and kept neither (found pricing the #572 re-runs)."""
import importlib.util
import json
import sys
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
    sys.path.insert(0, str(REPO / "evals"))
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
