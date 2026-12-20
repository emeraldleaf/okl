"""REPORT §4br's instrument: what it sends, to which model, whose answer counts, and how it reads.

Reads only committed files and made-up rows: the rendered reviews are private and are not in CI (lesson
n_119528a07fa5).
"""
import importlib.util
import json
import sys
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


sm = _load("stronger_model")
LIST = "### Every lesson in scope (4), one line each\n- [L1] one\n- [L2] two\n- [L3] three\n- [L4] four"
TASKS = [{"id": "t1", "lesson": "L1", "pr": 10, "base": "a", "frozen": "af", "in_sample": False},
         {"id": "t2", "lesson": "L2", "pr": 10, "base": "b", "frozen": "bf", "in_sample": False},
         {"id": "t3", "lesson": "L3", "pr": 11, "base": "c", "frozen": "cf", "in_sample": True}]


@pytest.fixture
def small(monkeypatch):
    """Three made-up tasks, two of them in one pull request, with a list of four lessons each."""
    monkeypatch.setattr(sm.lf, "tasks", lambda: TASKS)
    monkeypatch.setattr(sm.lf, "lessons_section", lambda task: LIST)
    monkeypatch.setattr(sm.lf, "lesson_text", lambda task, lesson: f"the text of {lesson}")
    monkeypatch.setattr(sm.lf, "after_parts", lambda task: [("a.py", "x = 1")])
    monkeypatch.setattr(sm.lf, "full", lambda task: f"the change of {task['id']}")
    monkeypatch.setattr(sm.lf, "diff", lambda task, room=0: f"the change of {task['id']}")
    monkeypatch.setattr(sm.lf, "seen", lambda task, kind="pick", room=0: {"left_out": [], "defect_whole": True})
    monkeypatch.setattr(sm.run_guard, "commit", lambda: "abc1234")


def test_the_run_is_a_pick_and_two_checks_a_task_on_each_model_in_one_mixed_order(small):
    """Six calls a task: on each model a pick, a check of the right lesson and a check of the decoy."""
    got = sm.calls()
    assert len(got) == 3 * 2 * 3 and got == sm.calls() and len({sm.ident(c) for c in got}) == 18
    assert list(sm.MODELS) == ["sonnet", "fable"] and (sm.CONTROL, sm.STRONG) == ("sonnet", "fable")
    mine = [c for c in got if c["id"] == "t1"]
    assert sorted((c["model"], c["kind"], c["role"]) for c in mine) == sorted(
        (m, k, r) for m in sm.MODELS for k, r in (("pick", ""), ("check", "right"), ("check", "decoy")))
    assert {c["lesson"] for c in mine if c["role"] == "right"} == {"L1"}


def test_a_decoy_is_never_a_lesson_the_change_breaks_by_the_key(small):
    """Drawn from the task's list, seeded, leaving out every right lesson of its pull request: t1 and t2
    share one, so neither's decoy is L1 or L2, and both models are given the same decoy."""
    for t in TASKS:
        wrong = sm.decoy(t, TASKS)
        assert wrong == sm.decoy(t, TASKS) and wrong in ("L1", "L2", "L3", "L4")
        assert wrong not in {x["lesson"] for x in TASKS if x["pr"] == t["pr"]}
    assert sm.decoy(TASKS[0], TASKS) in ("L3", "L4") and sm.decoy(TASKS[2], TASKS) in ("L1", "L2", "L4")
    assert len({c["lesson"] for c in sm.calls() if c["id"] == "t1" and c["role"] == "decoy"}) == 1


def test_the_real_plan_is_258_calls_and_thirteen_tasks_are_left_out_of_the_reading():
    """43 graded tasks; the thirteen whose prompt gives the answer away are named and are all graded tasks."""
    tasks = {t["id"] for t in sm.lf.tasks()}
    assert len(tasks) == 43 and set(sm.LEAKY) < tasks and len(sm.LEAKY) == 13
    assert all(len(why) > 20 for why in sm.LEAKY.values())


def test_both_models_are_sent_the_same_prompt(small):
    """The model is the only thing that differs: the prompt is built from the task and the call's step alone."""
    for kind, role, lesson in (("pick", "", ""), ("check", "right", "L1"), ("check", "decoy", "L4")):
        texts = {sm.prompt({"id": "t1", "model": m, "kind": kind, "role": role, "lesson": lesson}, TASKS[0]) for m in sm.MODELS}
        assert len(texts) == 1
        text = texts.pop()
        assert "the change of t1" in text
        if kind == "check":
            assert f"the text of {lesson}" in text and sm.lf.PATHS in text and "--- a.py" in text
        else:
            assert "exactly 10 ids" in text and "- [L1] one" in text


def test_a_check_of_the_right_lesson_and_one_of_the_decoy_are_given_one_room(small, monkeypatch):
    """Each check fitted to the room its own lesson leaves would show a shorter lesson more of the change and the
    files: the arms would differ in what they read, not only in the lesson (CodeRabbit, on the one-room change)."""
    long = "a lesson longer than the decoy's " * 40
    monkeypatch.setattr(sm.lf, "lesson_text", lambda task, lesson: long if lesson == "L1" else "short")
    rooms = []
    monkeypatch.setattr(sm.lf.wi, "check", lambda diff, after, room: (rooms.append(room) or "the change", "", [], []))
    for role, lesson in (("right", "L1"), ("decoy", "L4")):
        sm.fitted({"id": "t1", "model": "sonnet", "kind": "check", "role": role, "lesson": lesson}, TASKS[0])
    assert rooms[0] == rooms[1] == sm.lf.wi.room(sm.lf.CHECK.format(paths=sm.lf.PATHS, lesson=long, diff="", files="(none)"))


def _reply(model: str, text: str, *, other: int = 0) -> dict:
    return {"result": text, "models": sorted([sm.MODELS[model], "claude-haiku-5-5"]), "cost_usd": 0.2,
            "output_tokens": {sm.MODELS[model]: 100, "claude-haiku-5-5": other}}


def test_a_call_is_read_into_its_row_for_a_pick_and_for_a_check(small, monkeypatch, tmp_path):
    """Run through `one` with the model call stubbed: a pick's ids and whether they hold the right lesson, a
    check's verdict, the cost, and the model that wrote it."""
    replies = {"pick": 'thinking\n{"picked": ["L2", "L1", "L9"]}', "check": 'paths...\n{"breaks": true}'}
    monkeypatch.setattr(sm.sb, "ask", lambda argv, text, *, model, effort, timeout, cwd: _reply(
        model, replies["pick" if "exactly 10 ids" in text else "check"], other=5))
    pick = sm.one({"id": "t1", "model": "fable", "kind": "pick", "role": "", "lesson": ""}, TASKS[0], tmp_path)
    assert (pick["picked"], pick["reached"], pick["ok"], pick["error"], pick["usd"]) == (["L2", "L1"], True, True, None, 0.2)
    check = sm.one({"id": "t1", "model": "sonnet", "kind": "check", "role": "right", "lesson": "L1"}, TASKS[0], tmp_path)
    assert (check["breaks"], check["ok"], check["error"]) == (True, True, None)
    assert check["output_tokens"] == {"claude-sonnet-5-5": 100, "claude-haiku-5-5": 5} and check["okl_commit"] == "abc1234"
    monkeypatch.setattr(sm.sb, "ask", lambda argv, text, *, model, effort, timeout, cwd: _reply(model, "no verdict here"))
    none = sm.one({"id": "t1", "model": "sonnet", "kind": "check", "role": "decoy", "lesson": "L4"}, TASKS[0], tmp_path)
    assert (none["breaks"], none["ok"]) == (None, False)


def test_an_answer_another_model_took_part_in_is_no_answer(small, monkeypatch, tmp_path):
    """The CLI makes a small call of its own on Haiku beside the model asked for, and that is expected. An
    answer the asked-for model did not write, or one a third model also wrote, carries an error and is tried
    again: an alias that moved, or a fallback at a usage limit, must not be scored as the stronger model."""
    call = {"id": "t1", "model": "fable", "kind": "check", "role": "right", "lesson": "L1"}

    def answered_by(tokens):
        monkeypatch.setattr(sm.sb, "ask", lambda argv, text, *, model, effort, timeout, cwd: {
            "result": '{"breaks": true}', "models": sorted(tokens), "cost_usd": 0.2, "output_tokens": tokens})
        return sm.one(call, TASKS[0], tmp_path)

    short = answered_by({"claude-fable-5-1": 8, "claude-haiku-5-5": 400})      # a short verdict beside the background call
    assert short["error"] is None and sm.paid.usable(short)
    moved = answered_by({"claude-fable-5-2": 100})
    assert "claude-fable-5-1 wrote nothing" in moved["error"] and not sm.paid.usable(moved)
    assert "wrote nothing" in answered_by({"claude-haiku-5-5": 100})["error"]
    assert "wrote nothing" in answered_by({"claude-fable-5-1": 0, "claude-haiku-5-5": 9})["error"]
    assert "another model answered as well: ['claude-sonnet-5-5']" in answered_by(
        {"claude-fable-5-1": 50, "claude-sonnet-5-5": 50})["error"]
    assert sm.stranger({}, "fable") == "claude-fable-5-1 wrote nothing: []"


ROWS = [{"id": "a", "model": "fable", "kind": "pick", "role": "", "reached": True},
        {"id": "a", "model": "fable", "kind": "check", "role": "right", "breaks": True},
        {"id": "a", "model": "fable", "kind": "check", "role": "decoy", "breaks": False},
        {"id": "b", "model": "fable", "kind": "pick", "role": "", "reached": True},
        {"id": "b", "model": "fable", "kind": "check", "role": "right", "breaks": False},
        {"id": "c", "model": "fable", "kind": "pick", "role": "", "reached": None}]


def test_a_task_is_caught_only_when_its_lesson_is_picked_and_then_flagged():
    """Caught is both steps at once."""
    strong = sm.outcomes(ROWS, "fable", ["a", "b"], against_strong=True)
    assert strong["a"] == {"picked": 1.0, "flagged": 1.0, "decoy": 0.0, "caught": 1.0}
    assert (strong["b"]["picked"], strong["b"]["flagged"], strong["b"]["caught"]) == (1.0, 0.0, 0.0)


def test_a_gap_is_filled_against_whichever_reading_it_could_make():
    """Counted against the stronger model, a missing answer is its miss and its false alarm, and the control's
    reach; counted for it, the reverse. So a gap can make neither a gain nor a null."""
    against = {m: sm.outcomes(ROWS, m, ["c"], against_strong=True)["c"] for m in sm.MODELS}
    assert against["fable"] == {"picked": 0.0, "flagged": 0.0, "decoy": 1.0, "caught": 0.0}
    assert against["sonnet"] == {"picked": 1.0, "flagged": 1.0, "decoy": 0.0, "caught": 1.0}
    for_it = {m: sm.outcomes(ROWS, m, ["c"], against_strong=False)["c"] for m in sm.MODELS}
    assert for_it["fable"] == {"picked": 1.0, "flagged": 1.0, "decoy": 0.0, "caught": 1.0}
    assert for_it["sonnet"] == {"picked": 0.0, "flagged": 0.0, "decoy": 1.0, "caught": 0.0}
    assert sm.outcomes(ROWS, "fable", ["b"], against_strong=True)["b"]["decoy"] == 1.0     # no answer on b's decoy


def test_the_reading_is_the_rule_stated_before_any_call():
    """Better needs the gain, both low ends clear of zero by two tasks, and no flood of flagged decoys; no
    better needs both tops under the bar."""
    assert sm.reading(0.15, (0.05, 0.05), (0.4, 0.4)) == "better"
    assert sm.reading(0.15, (0.05, 0.049), (0.4, 0.4)) == "inconclusive"        # the by-lesson interval decides too
    assert sm.reading(0.149, (0.06, 0.06), (0.4, 0.4)) == "inconclusive"
    assert sm.reading(0.3, (0.1, 0.1), (0.5, 0.5), 0.11) == "inconclusive"       # it flagged the decoys more as well
    assert sm.reading(0.3, (0.1, 0.1), (0.5, 0.5), 0.10) == "better"
    assert sm.reading(0.05, (-0.05, -0.05), (0.149, 0.149)) == "no better"
    assert sm.reading(0.05, (-0.05, -0.05), (0.149, 0.15)) == "inconclusive"
    assert (sm.BAR, sm.CLEAR, sm.GUARD, sm.FLOOR) == (0.15, 0.05, 0.10, 0.9)


def test_a_step_reads_better_only_when_gaps_counted_against_it_still_say_so():
    """Six tasks on six changes and lessons: the stronger model catches all and the control none, so it reads
    better; take away two of its answers and the same rows no longer do, though filled for it they would."""
    ids = [f"t{n}" for n in range(6)]
    by = {"change": {i: i for i in ids}, "lesson": {i: i for i in ids}}
    full = [{"id": i, "model": m, "kind": k, "role": r, "reached": m == "fable", "breaks": m == "fable" and r == "right"}
            for i in ids for m in sm.MODELS for k, r in (("pick", ""), ("check", "right"), ("check", "decoy"))]
    got = sm.step_reading(full, ids, by, "caught")
    assert got["reading"] == "better" and got["gaps_against_the_stronger_model"]["mean"] == 1.0
    holed = [r for r in full if not (r["model"] == "fable" and r["id"] in ("t0", "t1", "t2", "t3", "t4") and r["kind"] == "pick")]
    less = sm.step_reading(holed, ids, by, "caught")
    assert less["gaps_for_the_stronger_model"]["reads"] == "better" and less["reading"] == "inconclusive"
    none = [dict(r, reached=False, breaks=False) for r in full]
    assert sm.step_reading(none, ids, by, "caught")["reading"] == "no better"
    assert json.dumps(got)                                                       # the reading goes into a receipt as it is


def test_the_opus_run_is_its_own_section_with_its_own_rows_and_the_same_calls(small, monkeypatch):
    """`--strong opus` points the script at §4bs: Sonnet against Opus, rows apart from §4br's, and the same
    tasks, decoys and order, so only the stronger model differs between the two runs."""
    before = [(c["id"], c["kind"], c["role"], c["lesson"]) for c in sm.calls()]
    for name in ("SECTION", "STRONG", "MODELS", "OUT"):
        monkeypatch.setattr(sm, name, getattr(sm, name))     # restored after the test
    sm.use("opus")
    assert (sm.SECTION, sm.STRONG, sm.CONTROL) == ("4bs", "opus", "sonnet")
    assert sm.MODELS == {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
    assert sm.OUT.name == "stronger-model-opus.jsonl" and sm.RUNS["fable"][2] != sm.OUT
    after = sm.calls()
    assert {c["model"] for c in after} == {"sonnet", "opus"} and len(after) == 3 * 2 * 3
    assert [(c["id"], c["kind"], c["role"], c["lesson"]) for c in after] == before
    sm.use("fable")
    assert (sm.SECTION, sm.MODELS["fable"]) == ("4br", "claude-fable-5-1")


def test_a_decoy_excess_of_exactly_the_guard_is_allowed_however_it_is_computed():
    """12 of 30 less 9 of 30 is 0.1 to a person and a hair over it to a float: the guard admits it."""
    excess = 12 / 30 - 9 / 30
    assert excess > sm.GUARD and sm.reading(0.3, (0.1, 0.1), (0.5, 0.5), excess) == "better"
    assert sm.reading(0.3, (0.1, 0.1), (0.5, 0.5), 13 / 30 - 9 / 30) == "inconclusive"


def _answered(commit_of, breaks) -> list[dict]:
    """Every planned call answered, each with the hash of the prompt it would be sent today."""
    import hashlib
    by_id = {t["id"]: t for t in TASKS}
    return [{**c, "okl_commit": commit_of(n), "prompt_sha256": hashlib.sha256(sm.prompt(c, by_id[c["id"]]).encode()).hexdigest()[:16],
             "models": [sm.MODELS[c["model"]]], "output_tokens": {sm.MODELS[c["model"]]: 10}, "usd": 0.1, "error": None,
             "ok": True, "reached": True, "breaks": breaks(c)} for n, c in enumerate(sm.calls())]


def test_a_score_over_answers_from_two_commits_is_not_usable(small, monkeypatch, tmp_path, capsys):
    """Answers from two commits may come from two prompt versions: the score says not usable, exits 2, and
    gives no reading, even when every cell is full and every pair has one prompt hash."""
    monkeypatch.setattr(sm, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(sm.g, "inputs", dict)
    monkeypatch.setattr(sm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda out: out)})())
    rows = _answered(lambda n: "aaa1111" if n < 9 else "bbb2222", lambda c: c["role"] == "right")
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert sm.score(False) == 2
    said = capsys.readouterr()
    assert "every answer from one commit: False" in said.err and '"usable": false' in said.out
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps({**r, "okl_commit": "aaa1111"}) + "\n" for r in rows))
    assert sm.score(False) == 0 and '"on_the_clean_tasks"' in capsys.readouterr().out


def test_a_score_over_answers_whose_prompt_changed_after_they_were_made_is_not_usable(small, monkeypatch, tmp_path, capsys):
    """The CodeRabbit sweep before 0.21.0: the score's checks compared the rows with each other, so answers all made
    at one commit passed them after a later commit changed a prompt's input, and the receipt, which names that later
    commit's inputs, read usable. Each answer's prompt is now compared with the one its call would be sent today."""
    monkeypatch.setattr(sm, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(sm.g, "inputs", dict)
    monkeypatch.setattr(sm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda out: out)})())
    rows = _answered(lambda n: "aaa1111", lambda c: c["role"] == "right")       # every answer from one commit
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(sm.lf, "lesson_text", lambda task, lesson: f"the text of {lesson}, reworded by a later commit")
    assert sm.score(False) == 2
    said = capsys.readouterr()
    assert "every answer's prompt is the one sent now: False" in said.err and '"usable": false' in said.out
    assert '"answers_whose_prompt_is_not_the_one_sent_now": 12' in said.out           # the checks; the picks are as sent


def test_the_exit_code_follows_the_guards_verdict(small, monkeypatch, tmp_path):
    """A run whose code moved while it was scored is marked not usable by the guard, and exits 2."""
    monkeypatch.setattr(sm, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(sm.g, "inputs", dict)
    rows = _answered(lambda n: "aaa1111", lambda c: False)
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(sm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda out: out)})())
    assert sm.score(False) == 0                                                  # the rows alone: usable
    monkeypatch.setattr(sm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda out: out | {"usable": False})})())
    assert sm.score(False) == 2


def test_answers_to_a_plan_that_has_since_changed_are_stale_though_their_own_rows_rebuild_the_prompts_they_read(
        small, monkeypatch, tmp_path, capsys):
    """CodeRabbit on the follow-ups to #555: `stale` rebuilt each prompt from the row's own fields, so after the plan
    changed (a new seed drawing each task another decoy) an answer still reproduced its old hash and the score read
    usable. Each answer is compared with the prompt today's plan sends for its call, an answer for a call the plan
    no longer holds is stale, and a run refuses to resume over such answers before it makes any call."""
    monkeypatch.setattr(sm, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(sm.g, "inputs", dict)
    monkeypatch.setattr(sm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda out: out)})())
    rows = _answered(lambda n: "aaa1111", lambda c: c["role"] == "right")
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert sm.score(False) == 0
    capsys.readouterr()
    first = {t["id"]: sm.decoy(t, TASKS) for t in TASKS}
    monkeypatch.setattr(sm, "decoy", lambda task, tasks: next(i for i in ("L4", "L3", "L1") if i != first[task["id"]]
                                                              and i not in {x["lesson"] for x in tasks if x["pr"] == task["pr"]}))
    assert sm.score(False) == 2
    assert '"answers_whose_prompt_is_not_the_one_sent_now": 6' in capsys.readouterr().out   # each decoy check, on both models
    gone = {**rows[0], "model": "opus"}                                          # a call this run's plan does not hold
    assert sm.stale([gone], TASKS, sm.calls()) == [sm.ident(gone)]
    monkeypatch.setattr(sm.g, "built_as_recorded", list)
    monkeypatch.setattr(sm, "LEAKY", {})
    monkeypatch.setattr(sm.paid, "run", lambda *a, **k: pytest.fail("the run resumed over answers to another plan"))
    assert sm.run(None) == 2
    assert "6 answers whose prompt is not the one" in capsys.readouterr().err

