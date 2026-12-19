"""REPORT §4bu, §4bv and §4bw's instrument: the arms' reviews, the sessions it plans, what a row keeps, and the reading.
No model is called: the session is stubbed where it would be."""
from __future__ import annotations

import contextlib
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


rm = _load("review_model")
sys.path.insert(0, str(REPO / "src"))
from okl import core  # noqa: E402

REVIEW = f"1. Say what it does.\n3. Check each one. {rm.SENTENCE} Give it the lesson.\n- [L1] a lesson\n"


def test_the_sentence_each_arm_replaces_is_the_one_okl_prints_today():
    """A review whose third step changed wording would leave the arms' sentence unplaced: the build refuses it,
    and this says so before a build is tried."""
    assert rm.SENTENCE in core.REVIEW_STEPS[2]


def test_the_arms_reviews_differ_only_by_the_models_name():
    """Each arm puts one sentence of the same shape in place of today's, naming only its own model."""
    sonnet, haiku = rm.arm_review(REVIEW, "sonnet"), rm.arm_review(REVIEW, "haiku")
    assert "run each on Haiku (the Agent tool's model: haiku)." in haiku and "sonnet" not in haiku.lower()
    assert sonnet.replace("Sonnet", "Haiku").replace("sonnet", "haiku") == haiku
    assert "never tested" not in sonnet + haiku          # today's reasons would be false in the Haiku arm


@pytest.mark.parametrize("text", [REVIEW.replace(rm.SENTENCE, "run each on Opus."), REVIEW + rm.SENTENCE])
def test_a_review_without_the_sentence_exactly_once_is_refused(text):
    """A review an arm could not be given as written is refused, never sent half-changed."""
    with pytest.raises(ValueError, match="not once"):
        rm.arm_review(text, "haiku")


def test_the_full_run_plans_every_task_twice_in_each_arm_in_a_seeded_order():
    """§4bj's design: 48 tasks (five of them controls), two sessions in each arm, so stopping early favours neither."""
    plan = rm.calls()
    assert len(plan) == 48 * 2 * 2 and plan == rm.calls()
    assert {a: sum(c["arm"] == a for c in plan) for a in rm.ARMS} == {"sonnet": 96, "haiku": 96}
    assert sum(c["control"] for c in plan) == 5 * 2 * 2
    assert plan[:8] != sorted(plan[:8], key=lambda c: (c["id"], c["arm"]))


def test_the_pilot_is_two_broken_tasks_once_in_each_arm():
    """The pilot prices a session in each arm; it runs no control and nothing reads it."""
    plan = rm.pilot_calls()
    assert len(plan) == 4 and plan == rm.pilot_calls() and not any(c["control"] for c in plan)
    assert len({c["id"] for c in plan}) == 2 and {c["arm"] for c in plan} == set(rm.ARMS)
    assert {c["rep"] for c in plan} == {0}


def test_a_session_counts_only_for_the_review_and_inputs_its_planned_session_is_given():
    """A row that read another review, or ran under other inputs, answers no planned session (§4bl's rows)."""
    call = rm.pilot_calls()[0]
    assert rm.ident({**call, "passed": True}) == rm.ident(call)
    assert rm.ident({**call, "review_sha": "another"}) != rm.ident(call)
    assert rm.ident({**call, "inputs_sha": "another"}) != rm.ident(call)


def test_a_session_at_another_effort_answers_no_planned_session(monkeypatch):
    """The inputs hash leaves the effort out, so a plan at high would have been answered by sessions run at medium,
    and scored as high (the CodeRabbit sweep before 0.24.1). Each planned session carries its effort; the rows saved
    so far all ran at medium, so they still answer today's plan."""
    call = rm.pilot_calls()[0]
    assert call["effort"] == rm.EFFORT == "medium"
    monkeypatch.setattr(rm, "EFFORT", "high")
    assert rm.ident(rm.pilot_calls()[0]) != rm.ident(call)
    assert rm.ident({**call, "effort": "high"}) == rm.ident(rm.pilot_calls()[0])


def _session(monkeypatch, tmp_path, reply):
    """`one` over a made-up built review, with the room, the session and the grading stubbed; returns the row and
    the review the session was given."""
    here = tmp_path / "built" / "t01"
    (here / "lessons").mkdir(parents=True)
    (here / rm.REVIEW).write_text(REVIEW)
    (here / "lessons" / "L1.md").write_text("the lesson")
    room = tmp_path / "room"

    @contextlib.contextmanager
    def room_at(commit):
        room.mkdir()
        yield room

    seen = {}

    def ask(argv, prompt, **kw):
        seen["review"] = (room / rm.dr.LIST_FILE).read_text()
        return reply

    monkeypatch.setattr(rm, "RENDERED", tmp_path / "built")
    monkeypatch.setattr(rm.o, "room_at", room_at)
    monkeypatch.setattr(rm.o, "git", lambda *a: "+ the change")
    monkeypatch.setattr(rm.sb, "ask", ask)
    monkeypatch.setattr(rm.g, "finish", lambda room, task, before: {"passed": True, "harm": [], "edited": True})
    monkeypatch.setattr(rm.run_guard, "commit", lambda: "abc1234")
    task = {"id": "t01", "frozen": "f", "base": "b", "lesson": "L1", "title": "a change", "issues": []}
    call = {**rm.pilot_calls()[0], "id": "t01", "arm": "haiku"}
    return rm.one(call, task, set()), seen


def test_a_session_is_given_its_arms_review_and_its_row_says_what_each_sub_agent_ran_on_and_cost(monkeypatch, tmp_path):
    """The arm is only as good as its sub-agents' model: each row counts the model each was started on, and what
    each model cost, so the pilot can say whether the Haiku arm ran on Haiku and what it saved."""
    reply = {"result": "done", "cost_usd": 0.5, "models": ["claude-haiku-5-5", "claude-sonnet-5-5"], "effort": "medium",
             "model_usd": {"claude-sonnet-5-5": 0.4, "claude-haiku-5-5": 0.1}, "turns": 9,
             "agent_inputs": [{"model": "haiku", "prompt": "check L1"}, {"model": "haiku"}, {"prompt": "no model"}]}
    row, seen = _session(monkeypatch, tmp_path, reply)
    assert "run each on Haiku (the Agent tool's model: haiku)." in seen["review"]
    assert row["ok"] and row["usd"] == 0.5 and row["model_usd"] == reply["model_usd"] and row["okl_commit"] == "abc1234"
    assert row["sub_agents"] == 3 and row["agent_models"] == {"haiku": 2, "None": 1} and row["right_checked"]
    assert row["review_sha"] == rm.sha(REVIEW) and row["passed"]


def test_a_session_with_no_answer_keeps_what_it_cost(monkeypatch, tmp_path):
    """A session that gave no answer was still paid for (lesson paid-call-cost-and-answer-kept)."""
    row, _ = _session(monkeypatch, tmp_path, {"error": "usage limit reached", "cost_usd": 0.2, "models": []})
    assert row["ok"] is False and row["usd"] == 0.2 and row["error"] == "usage limit reached"
    assert rm.paid.limited(row)                         # the runner stops at it and uses no try


def test_the_share_of_sub_agents_on_the_arms_model():
    """A sub-agent started with no model runs on the session's own, Sonnet: it is not on the Haiku arm's model."""
    rows = [{"arm": "haiku", "agent_models": {"haiku": 9, "None": 1}}, {"arm": "sonnet", "agent_models": {}}]
    assert rm.on_model(rows, "haiku") == 0.9 and rm.on_model(rows, "sonnet") is None


def _diff(lo, hi):
    return {"mean": (lo + hi) / 2, "ci95_by_change": (lo, hi)}


@pytest.mark.parametrize(("diff", "state", "said"), [
    (_diff(-0.05, 0.1), (False, {"sonnet": 1, "haiku": 1}, 1.0, True), "not complete"),
    (_diff(-0.05, 0.1), (True, {"sonnet": 1, "haiku": 0.4}, 1.0, True), "the review's steps were not followed"),
    (_diff(-0.05, 0.1), (True, {"sonnet": 1, "haiku": 1}, 0.8, True), "the Haiku arm's checks did not run on Haiku"),
    (_diff(-0.05, 0.1), (True, {"sonnet": 1, "haiku": 1}, None, True), "the Haiku arm's checks did not run on Haiku"),
    (_diff(-0.10, 0.1), (True, {"sonnet": 1, "haiku": 1}, 0.9, True), "no worse"),
    (_diff(-0.3, -0.01), (True, {"sonnet": 1, "haiku": 1}, 1.0, True), "worse"),
    (_diff(-0.2, 0.05), (True, {"sonnet": 1, "haiku": 1}, 1.0, True), "inconclusive"),
    (_diff(-0.05, 0.1), (True, {"sonnet": 1, "haiku": 1}, 1.0, False), "no worse, and breaks more"),
])
def test_the_reading_is_the_one_pre_registered(diff, state, said):
    """REPORT §4bu's reading, case by case, in the order it is stated."""
    assert rm.reading(diff, *state) == said


@pytest.mark.parametrize(("read", "usd", "proposed"), [
    ("no worse", {"sonnet": 1.6, "haiku": 0.8}, "Haiku for the third step's checks"),
    ("no worse", {"sonnet": 1.6, "haiku": 0.81}, "Sonnet stays"),
    ("inconclusive", {"sonnet": 1.6, "haiku": 0.5}, "Sonnet stays"),
    ("no worse, and breaks more", {"sonnet": 1.6, "haiku": 0.5}, "Sonnet stays"),
])
def test_it_proposes_haiku_only_when_no_worse_quiet_and_at_most_half_the_cost(read, usd, proposed):
    """The rule fixed in REPORT §4bu: Haiku is proposed only when it is no worse, breaks no more, and costs half."""
    assert rm.proposes(read, usd) == proposed


def test_the_pilots_receipt_prices_each_arm_and_says_what_each_model_cost(monkeypatch, tmp_path, capsys):
    """The pilot's receipt is prices and fidelity, never a reading."""
    plan = rm.pilot_calls()
    out = tmp_path / "pilot.jsonl"
    rows = [{**c, "ok": True, "passed": False, "harm": [], "edited": True, "seconds": 300.0, "okl_commit": "abc1234",
             "usd": 1.5 if c["arm"] == "sonnet" else 0.5, "sub_agents": 10,
             "agent_models": {c["arm"]: 10}, "model_usd": {"claude-sonnet-5-5": 1.5} if c["arm"] == "sonnet" else
             {"claude-sonnet-5-5": 0.3, "claude-haiku-5-5": 0.2}} for c in plan]
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(rm, "PILOT_OUT", out)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert rm.score("pilot", False) == 0
    said = capsys.readouterr().out
    got = json.loads(said[said.index("{"):])
    assert got["usd_per_session"] == {"sonnet": 1.5, "haiku": 0.5} and got["api_priced_usd"] == 4.0
    assert got["usd_per_session_by_model"]["haiku"] == {"claude-sonnet-5-5": 0.3, "claude-haiku-5-5": 0.2}
    assert got["sub_agents_on_the_arms_model"] == {"sonnet": 1.0, "haiku": 1.0} and "reading" not in got
    assert got["run_commits"] == ["abc1234"]


def test_the_manifest_records_a_review_for_every_task():
    """The reviews themselves are private; what each one was is committed, as §4bj's manifest records its own."""
    rows = rm.recorded()
    assert rows is not None and len(rows) == 48 and all(r["review_sha"] and r["lessons_sha256"] for r in rows.values())


def test_a_session_whose_inputs_changed_while_it_ran_keeps_its_cost_and_answers_nothing(monkeypatch, tmp_path):
    """The CodeRabbit review of §4bu's harness: stamped with the inputs found at its end, such a row could answer a
    later plan it never ran under."""
    reply = {"result": "done", "cost_usd": 0.5, "models": ["claude-sonnet-5-5"], "agent_inputs": []}
    stamps = iter(["planned", "changed"])                  # at the plan, then at the session's end
    monkeypatch.setattr(rm, "inputs_sha", lambda r="4bu": next(stamps))
    row, _ = _session(monkeypatch, tmp_path, reply)
    assert row["ok"] is False and row["usd"] == 0.5 and "inputs changed" in row["error"]
    assert row["inputs_sha"] == "planned"


def test_a_sessions_price_counts_a_failed_try(monkeypatch, tmp_path, capsys):
    """The CodeRabbit review of §4bu's harness: a try that failed and was retried still cost money, and the price
    the rule compares must hold it."""
    plan = rm.pilot_calls()
    out = tmp_path / "pilot.jsonl"
    done = {"ok": True, "passed": False, "harm": [], "edited": True, "seconds": 300.0, "okl_commit": "abc1234",
            "sub_agents": 1, "agent_models": {}, "model_usd": {}}
    rows = [{**c, **done, "usd": 0.6} for c in plan]
    rows.insert(0, {**plan[0], "unanswered": True, "usd": 0.9, "okl_commit": "abc1234"})
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert rm.per_session(out, plan) == {plan[0]["arm"]: 1.05, plan[1]["arm"]: 0.6}
    monkeypatch.setattr(rm, "PILOT_OUT", out)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    rm.score("pilot", False)
    said = capsys.readouterr().out
    got = json.loads(said[said.index("{"):])
    assert got["usd_per_session"][plan[0]["arm"]] == 1.05 and got["usd_per_answered_session"][plan[0]["arm"]] == 0.6


def test_the_pick_arms_differ_only_by_the_second_step_and_every_is_todays_review_as_printed():
    """REPORT §4bv: the pick okl prints today against the pick of ten it replaced, the rest of the review alike."""
    text = f"2. {core.pick_step('relevant')}\n3. Check each one. {rm.SENTENCE}\n"
    assert rm.arm_review(text, "every") == text
    ten = rm.arm_review(text, "ten")
    assert core.pick_step(10) in ten and core.pick_step("relevant") not in ten and rm.SENTENCE in ten
    with pytest.raises(ValueError, match="not once"):
        rm.arm_review(REVIEW, "ten")                   # a review without today's pick step


def test_the_screen_is_ten_broken_tasks_once_given_todays_review():
    """The screen draws its own ten by its own seed, runs no control, and gives every session today's review."""
    plan = rm.screen_calls()
    assert len(plan) == 10 == len({c["id"] for c in plan}) and plan == rm.screen_calls()
    assert {c["arm"] for c in plan} == {"every"} and not any(c["control"] for c in plan) and {c["rep"] for c in plan} == {0}


def test_the_screens_receipt_says_how_many_checks_each_session_started_and_whether_the_right_lesson_reached_one(
        monkeypatch, tmp_path, capsys):
    """What the screen decides on: the sub-agents each session started and whether the right lesson was handed to
    one. A pass is reported, never read."""
    plan = rm.screen_calls()
    out = tmp_path / "screen.jsonl"
    rows = [{**c, "ok": True, "passed": n == 0, "harm": [], "edited": True, "seconds": 300.0, "okl_commit": "abc1234",
             "usd": 0.9, "sub_agents": n, "agent_models": {"sonnet": n}, "right_checked": n >= 8, "model_usd": {}}
            for n, c in enumerate(plan)]
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(rm, "SCREEN_OUT", out)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert rm.score("screen", False) == 0
    said = capsys.readouterr().out
    got = json.loads(said[said.index("{"):])
    assert got["section"] == "4bv" and got["sub_agents"] == {"every": list(range(10))}
    assert got["right_lesson_handed_to_a_sub_agent"] == {"every": 0.2} and got["passed_not_read"] == {"every": 0.1}
    assert "reading" not in got and got["usd_per_session"] == {"every": 0.9}


def test_a_session_whose_grading_fails_after_it_was_paid_for_keeps_its_cost(monkeypatch, tmp_path):
    """The lesson review of #618: an error after the ask reached the runner, which wrote the row at $0, and the
    session was paid for again with nothing to say so."""
    reply = {"result": "done", "cost_usd": 0.5, "models": ["claude-sonnet-5-5"], "agent_inputs": []}

    def grader_fails(room, task, before):
        raise RuntimeError("the grader could not start")

    row, _ = _session(monkeypatch, tmp_path, reply)                  # sets the stubs up, then once more:
    monkeypatch.setattr(rm.g, "finish", grader_fails)
    import shutil
    shutil.rmtree(tmp_path / "room")
    row = rm.one({**rm.pilot_calls()[0], "id": "t01", "arm": "haiku"},
                 {"id": "t01", "frozen": "f", "base": "b", "lesson": "L1", "title": "a change", "issues": []}, set())
    assert row["ok"] is False and row["usd"] == 0.5 and "the grader could not start" in row["error"]


def test_the_paired_pick_test_plans_every_broken_task_once_in_each_pick_arm_the_floor_and_the_ceiling():
    """REPORT §4bw: 172 sessions on §4bw's renderings, paired by task, no control, arms mixed through the order so
    a stop favours none."""
    plan = rm.pick_calls()
    broken = sorted(t["id"] for t in rm.g.tasks() if not t.get("needs_nothing"))
    arms = ("every", "ten", "none", "given")
    assert len(plan) == 4 * len(broken) == 172 and plan == rm.pick_calls()
    assert sorted((c["id"], c["arm"]) for c in plan) == sorted((i, a) for i in broken for a in arms)
    assert not any(c["control"] for c in plan) and {c["rep"] for c in plan} == {0}
    assert {c["rendering"] for c in plan} == {"4bw"} and all((c["review_sha"] is None) == (c["arm"] == "none") for c in plan)
    first_half = [c["arm"] for c in plan[:86]]
    assert all(10 < first_half.count(a) < 33 for a in arms)


def test_the_pick_pilot_is_two_broken_tasks_once_in_ten_and_the_ceiling():
    """The screen priced `every` and §4bj the floor; the pilot prices `ten` and the ceiling, and nothing reads it."""
    plan = rm.pick_pilot_calls()
    assert len({c["id"] for c in plan}) == 2 and sorted(c["arm"] for c in plan) == ["given", "given", "ten", "ten"]
    assert rm.step_of("pick-pilot")[0] != rm.step_of("pick")[0]


def test_the_ceilings_review_names_the_right_lesson_in_place_of_the_pick_and_changes_nothing_else():
    """The ceiling is the pick made for the session: the second step names the lesson, listed or not."""
    text = f"1. Say.\n2. {rm.PICK_TODAY}\n3. {rm.SENTENCE}\n- [L1] a lesson\n"
    given = rm.arm_review(text, "given", "L9")
    assert given == text.replace(rm.PICK_TODAY, "Pick one lesson, `L9`, and no other, whether it is listed below or not.")


def test_the_floor_is_asked_for_no_review_and_given_none(monkeypatch, tmp_path):
    """As §4bj's floor: the task's words alone, with no review file or lessons in the copy."""
    room, seen = tmp_path / "room", {}

    @contextlib.contextmanager
    def room_at(commit):
        room.mkdir()
        yield room

    def ask(argv, prompt, **kw):
        seen.update(prompt=prompt, files=sorted(f.name for f in room.iterdir()))
        return {"result": "done", "cost_usd": 0.1, "models": ["claude-sonnet-5-5"], "agent_inputs": []}

    monkeypatch.setattr(rm.o, "room_at", room_at)
    monkeypatch.setattr(rm.o, "git", lambda *a: "+ the change")
    monkeypatch.setattr(rm.sb, "ask", ask)
    monkeypatch.setattr(rm.g, "finish", lambda room, task, before: {"passed": False, "harm": [], "edited": False})
    monkeypatch.setattr(rm.run_guard, "commit", lambda: "abc1234")
    monkeypatch.setattr(rm, "inputs_sha", lambda r="4bu": "same")
    task = {"id": "t01", "frozen": "f", "base": "b", "lesson": "L1", "title": "a change", "issues": []}
    row = rm.one({**rm.pick_calls()[0], "id": "t01", "arm": "none", "inputs_sha": "same"}, task, set())
    assert row["ok"] and row["review_sha"] is None and seen["files"] == ["CHANGE.diff"]
    assert rm.dr.LIST_FILE not in seen["prompt"] and "review after writing" not in seen["prompt"]


def test_section_4bws_reviews_are_rendered_with_the_interests_this_repos_config_sets():
    """`okl check --change` lists what the repo's interests let through; §4bj's builder listed every lesson. The
    manifest records which interests rendered it, and where the right lesson is not listed at all."""
    m = json.loads(rm.MANIFEST_4BW.read_text())
    assert m["interests"] and len(m["tasks"]) == 48 and all(r["review_sha"] for r in m["tasks"])
    unlisted = sorted(r["id"] for r in m["tasks"] if r["right_listed_at"] is None)
    assert unlisted == ["t23", "t28"]
    assert "interests" not in json.loads(rm.MANIFEST.read_text())      # §4bu's, as its receipts read it


def test_building_section_4bws_reviews_refuses_a_checkout_whose_config_sets_no_interests(monkeypatch, tmp_path):
    """Built without interests, §4bw's reviews would repeat the gap it was built to close."""
    monkeypatch.setattr(rm, "CONFIG", tmp_path / "config.json")
    with pytest.raises(SystemExit, match="sets no interests"):
        rm.build(tmp_path / "store.db", False, "4bw")


def _reach(change, lesson):
    return {"ci95_by_change": change, "ci95_by_lesson": lesson}


@pytest.mark.parametrize(("change", "lesson", "complete", "said"), [
    ((0.08, 0.4), (0.07, 0.45), True, "ten reaches more"),
    ((0.08, 0.4), (0.046, 0.45), True, "inconclusive"),     # two sessions above zero, not the three it takes
    ((0.08, 0.4), (-0.01, 0.45), True, "inconclusive"),     # the lessons' interval reaches 0: both must agree
    ((-0.4, -0.08), (-0.45, -0.07), True, "ten reaches less"),
    ((-0.4, -0.08), (-0.45, 0.01), True, "inconclusive"),
    ((0.08, 0.4), (0.07, 0.45), False, "not complete"),
])
def test_the_pick_reading_needs_both_resampling_units_to_clear_zero_by_three_sessions(change, lesson, complete, said):
    """§4bw reads reach only where the interval resampling changes and the one resampling lessons agree, each
    clearing zero by three of the 43 tasks' sessions (lesson reading-rule-not-on-the-smallest-step)."""
    assert rm.pick_reading(_reach(change, lesson), complete, 43) == said


STEADY = {"seeds_kept": 20, "of_seeds": 20, "lessons_whose_leaving_out_changes_it": []}


@pytest.mark.parametrize(("read", "held", "passed", "quiet", "proposed"), [
    ("ten reaches more", STEADY, -0.10, True, "the pick of ten"),
    ("ten reaches more", {**STEADY, "seeds_kept": 17}, 0.2, True, "today's pick stays"),
    ("ten reaches more", {**STEADY, "lessons_whose_leaving_out_changes_it": ["L1"]}, 0.2, True, "today's pick stays"),
    ("ten reaches more", STEADY, -0.12, True, "today's pick stays"),
    ("ten reaches more", STEADY, 0.2, False, "today's pick stays"),
    ("inconclusive", STEADY, 0.3, True, "today's pick stays"),
])
def test_it_proposes_the_pick_of_ten_only_when_it_reaches_more_steadily_passes_no_less_than_the_margin_and_is_quiet(
        read, held, passed, quiet, proposed):
    """The rule fixed in §4bw: reach first, held under other seeds and with any one lesson left out, with a floor
    on passes and on harm."""
    assert rm.pick_proposes(read, held, {"mean": passed}, quiet) == proposed


def test_a_lesson_whose_leaving_out_changes_the_reading_is_named(monkeypatch):
    """Six tasks, three lessons: `ten` reaches more on L0's and L1's tasks and less on L2's, so the lessons'
    interval holds zero, and leaving L2 out turns the reading."""
    tasks = [{"id": f"x{i}", "lesson": f"L{i // 2}", "frozen": f"c{i}"} for i in range(6)]
    monkeypatch.setattr(rm.g, "tasks", lambda: tasks)
    monkeypatch.setattr(rm.g, "BOOT", 400)
    diffs = {"x0": 1.0, "x1": 1.0, "x2": 1.0, "x3": 1.0, "x4": -1.0, "x5": -1.0}
    read = rm.pick_reading(rm._intervals(diffs, "s"), True, 6)
    held = rm.robust(diffs, read)
    assert read == "inconclusive" and held["lessons_whose_leaving_out_changes_it"] == ["L2"]
    assert held["seeds_kept"] == held["of_seeds"] == rm.SEEDS


def test_a_planned_session_with_no_answer_counts_against_ten():
    """A session the run lost cannot make `ten` look better: a miss in its arm, a hit in today's."""
    plan = [c for c in rm.pick_calls() if c["id"] in ("t04", "t32")]
    rows = [{**c, "right_checked": False, "passed": False} for c in plan if c["id"] == "t04" and c["arm"] in ("every", "ten")]
    got = rm.pick_contrast(rows, plan, "right_checked")
    assert got["mean"] == -0.5 and got["as_run"] == {"every": 0.0, "ten": 0.0, "none": None, "given": None}


def test_resampling_by_lesson_moves_the_tasks_that_share_one_together(monkeypatch):
    """Four tasks, two lessons: when the lessons' tasks agree within each lesson, the lessons' interval is the
    two lessons' means drawn, and a constant difference has no width at all."""
    tasks = [{"id": f"x{i}", "lesson": f"L{i // 2}", "frozen": f"c{i}"} for i in range(4)]
    monkeypatch.setattr(rm.g, "tasks", lambda: tasks)
    assert rm.clustered({"x0": 1.0, "x1": 1.0, "x2": 0.0, "x3": 0.0}, "lesson", 0.95, "s") == (0.0, 1.0)
    assert rm.clustered(dict.fromkeys(("x0", "x1", "x2", "x3"), 0.25), "frozen", 0.95, "s") == (0.25, 0.25)


def test_the_paired_pick_tests_receipt_reads_reach_and_proposes_by_its_rule(monkeypatch, tmp_path, capsys):
    """A run where `ten` hands the right lesson over in every session and today's in none reads as reaching more."""
    plan = rm.pick_calls()
    out = tmp_path / "pick.jsonl"
    rows = [{**c, "ok": True, "passed": c["arm"] in ("ten", "given"), "harm": [], "edited": True, "seconds": 300.0,
             "okl_commit": "abc1234", "usd": 1.0, "sub_agents": 10 if c["arm"] == "ten" else 3,
             "agent_models": {}, "right_checked": c["arm"] in ("ten", "given"), "model_usd": {}} for c in plan]
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(rm, "PICK_OUT", out)
    monkeypatch.setattr(rm.g, "BOOT", 400)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert rm.score("pick", False) == 0
    said = capsys.readouterr().out
    got = json.loads(said[said.index("{"):])
    assert got["section"] == "4bw" and got["rendering"] == "4bw" and got["complete"]
    assert got["done_per_arm"] == {"every": 43, "ten": 43, "none": 43, "given": 43}
    reach = got["ten_minus_every_right_lesson_reached"]
    assert reach["mean"] == 1.0 and reach["as_run"] == {"every": 0.0, "ten": 1.0, "none": 0.0, "given": 1.0}
    room = got["headroom_on_passes"]
    assert room["ceiling_minus_floor"]["mean"] == 1.0 and room["shown"] and room["place"] == {"every": 0.0, "ten": 1.0}
    assert got["reading"] == "ten reaches more" and got["proposes"] == "the pick of ten"
    assert got["reading_held"] == {"seeds_kept": 20, "of_seeds": 20, "lessons_whose_leaving_out_changes_it": []}


def test_show_writes_every_planned_prompt_and_one_tasks_review_in_each_arm(monkeypatch, tmp_path):
    """What the reader before the first call is given: the review in each arm differs by the pick alone."""
    plan = rm.pick_calls()
    first = plan[0]["id"]
    rendered = tmp_path / "rendered"
    (rendered / first).mkdir(parents=True)
    (rendered / first / rm.REVIEW).write_text(f"1. Say.\n2. {rm.PICK_TODAY}\n3. {rm.SENTENCE}\n")
    monkeypatch.setattr(rm, "RENDERED_4BW", rendered)
    monkeypatch.setattr(rm, "as_recorded", lambda r="4bu": [])
    assert rm.show("pick", tmp_path / "out") == 0
    out = tmp_path / "out"
    assert json.loads((out / "plan.json").read_text()) == plan
    assert (out / "prompts.md").read_text().count("\n## t") + 1 == 43
    every, ten, given = ((out / f"review-{first}-{a}.md").read_text() for a in ("every", "ten", "given"))
    assert every.replace(rm.PICK_TODAY, core.pick_step(10)) == ten != every
    lesson = next(t["lesson"] for t in rm.g.tasks() if t["id"] == first)
    assert f"`{lesson}`" in given and "review after writing" not in (out / f"prompt-{first}-none.md").read_text()


def test_the_headroom_is_shown_against_three_of_the_planned_tasks_not_of_those_that_answered(monkeypatch):
    """The CodeRabbit review of §4bw: two answered pairs, each a ceiling pass and a floor fail, clear 3/43; counted
    over the answered pairs, the bar was 3/2 and the headroom read as not shown."""
    plan = [c for c in rm.pick_calls() if c["arm"] in ("none", "given")]
    two = sorted({c["id"] for c in plan})[:2]
    rows = [{**c, "passed": c["arm"] == "given"} for c in plan if c["id"] in two]
    monkeypatch.setattr(rm.g, "BOOT", 400)
    got = rm.headroom(rows, plan)
    assert got["ceiling_minus_floor"]["mean"] == 1.0 and got["shown"] is True


def test_a_run_stopped_before_any_haiku_session_answered_still_writes_its_receipt(monkeypatch, tmp_path, capsys):
    """The CodeRabbit review of §4bw: the reading looked up the Haiku arm's share before it could say not complete."""
    plan = rm.calls()
    out = tmp_path / "run.jsonl"
    rows = [{**c, "ok": True, "passed": True, "harm": [], "edited": True, "seconds": 300.0, "okl_commit": "abc1234",
             "usd": 1.0, "sub_agents": 4, "agent_models": {"sonnet": 4}, "right_checked": False, "model_usd": {}}
            for c in plan if c["arm"] == "sonnet"]
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(rm, "OUT", out)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert rm.score("run", False) == 2
    said = capsys.readouterr().out
    assert json.loads(said[said.index("{"):])["reading"] == "not complete"


@pytest.mark.parametrize("step", ["run", "pick", "pick-pilot"])
def test_a_run_the_maintainer_chose_not_to_make_refuses_to_start(step, monkeypatch, capsys):
    """§4bu's run and §4bw's are not made; the command says why instead of spending (the lesson review of #618)."""
    monkeypatch.setattr(rm, "preflight", lambda r="4bu": pytest.fail("a refused run reached its preflight"))
    assert rm.run(step, None) == 2 and "not starting: REPORT §4b" in capsys.readouterr().err


def test_power_is_the_share_of_simulated_runs_the_reading_calls_more():
    """Every task reached in `ten` and none in `every` is always read as more; no gap is never read as more."""
    ids = [t["id"] for t in rm.g.tasks() if not t.get("needs_nothing")]
    assert rm.power_of(dict.fromkeys(ids, 1.0), dict.fromkeys(ids, 0.0), 1, 5, "s") == 1.0
    assert rm.power_of(dict.fromkeys(ids, 0.3), dict.fromkeys(ids, 0.3), 1, 20, "s") == 0.0


def test_the_power_receipt_resamples_the_receipts_it_names(monkeypatch, capsys):
    """It reads `ten`'s reach per task from §4bj's receipt and `every`'s from the screen's, and records both files."""
    monkeypatch.setattr(rm, "POWER_SIMS", 3)
    monkeypatch.setattr(rm, "POWER_BOOT", 50)
    monkeypatch.setattr(rm.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert rm.power(False) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["every_rate"] == 0.2 and got["ten_mean"] == 0.43 and got["tasks"] == 43
    assert set(got["from"]) == {rm.GRADED_RECEIPT.name, rm.SCREEN_RECEIPT.name}
    assert set(got["power_at_the_receipts_gap_by_sessions_a_task"]) == {"1", "2", "3", "5"}
