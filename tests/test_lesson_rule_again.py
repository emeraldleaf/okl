"""REPORT §4bq's instrument: its two sets, which line each lesson carries, and how each part is read.

Reads only committed files and made-up rows: the rendered reviews are private and are not in CI (lesson
n_119528a07fa5).
"""
import importlib.util
import json
import random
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


la = _load("lesson_rule_again")


def test_the_two_sets_are_what_the_rules_find_in_the_committed_tasks():
    """The repeat is §4bp's tasks less the four whose writer read their own fix; the harm check is every other
    graded task whose right lesson is not a test lesson and whose pull request breaks none. No task is in both."""
    tasks, repeat, harm = la.sets()
    assert len(repeat) == 15 and len(harm) == 18 and not set(la.REPEAT) & set(la.HARM)
    assert set(la.REPEAT) == set(la.lr.PAIRS) - set(la.lr.TOLD) - {"t09"} and len(la.clean_lessons(tasks)) == 7
    test = {t["lesson"] for t in tasks if t["id"] in la.lr.PAIRS}
    assert not {t["lesson"] for t in harm} & test
    assert not {t["pr"] for t in harm} & {t["pr"] for t in tasks if t["lesson"] in test}     # no test lesson is right there
    assert len({la.lr.change_of(t) for t in repeat}) == 13 and len({t["lesson"] for t in harm}) == 17
    by_id = {t["id"]: t for t in tasks}
    assert all(by_id[i]["pr"] != by_id[la.lr.PAIRS[i][0]]["pr"] for i in la.REPEAT)       # no line from its own pull request
    assert set(la.SURFACE) == set(la.REPEAT) and set(la.SURFACE.values()) == {"same", "different"}
    assert set(la.ARGUABLE) < set(la.HARM) and len(la.ARGUABLE) == 3


def test_the_run_is_six_picks_a_task_and_arm_in_the_repeat_and_three_in_the_harm_check():
    """288 picks in one seeded order, the two parts mixed, so they share a sitting."""
    got = la.calls()
    assert len(got) == 15 * 2 * 6 + 18 * 2 * 3 == 288 and got == la.calls()
    assert {(c["arm"], c["repeat"]) for c in got if c["id"] == "t38"} == {(a, k) for a in la.ARMS for k in range(1, 7)}
    assert {(c["arm"], c["repeat"]) for c in got if c["id"] == "t47"} == {(a, k) for a in la.ARMS for k in (1, 2, 3)}
    assert {c["part"] for c in got[:40]} == {"repeat", "harm"} and len({la.ident(c) for c in got}) == 288
    assert la.write_calls() == [{"id": i, "arm": "two-case"} for i in la.REPEAT]


def _task(i, lesson, change, pr):
    return {"id": i, "lesson": lesson, "base": change, "frozen": change + "f", "pr": pr}


# h2 is on another change of r2's pull request.
TASKS = [_task("r1", "L1", "a", 1), _task("r2", "L1", "b", 2), _task("r3", "L2", "c", 3), _task("h1", "L9", "d", 4),
         _task("h2", "L8", "b2", 2)]
LIST = "### Every lesson in scope (4), one line each\n- [L1] one — fix\n- [L2] two — fix\n- [L8] eight — fix\n- [L9] nine — fix\n"
LINES = {"r1": "rule from r1", "r2": "rule from r2", "r3": "rule from r3"}


@pytest.fixture
def small(monkeypatch):
    """Three tasks of the repeat on two lessons, two tasks of the harm check; r1's line was written from r2's break."""
    monkeypatch.setattr(la, "REPEAT", ("r1", "r2", "r3"))
    monkeypatch.setattr(la, "HARM", ("h1", "h2"))
    monkeypatch.setattr(la.lr, "PAIRS", {"r1": ("r2", "x"), "r2": ("r1", "x"), "r3": ("r1", "x")})
    monkeypatch.setattr(la.lf, "lessons_section", lambda task: LIST)


def test_a_tasks_own_lesson_carries_its_own_line_and_plain_changes_nothing(small):
    """In the repeat the right lesson's line is the one written for that task."""
    assert la.section(TASKS[1], "plain", TASKS, LINES) == (LIST, [])
    text, done = la.section(TASKS[1], "two-case", TASKS, LINES)
    assert "- [L1] rule from r2\n" in text and "- [L2] rule from r3\n" in text and done == ["L1", "L2"]
    assert "- [L8] eight — fix" in text and "- [L9] nine — fix" in text


def test_no_line_on_a_list_comes_from_a_break_in_the_tasks_own_pull_request(small):
    """h2 is in r2's pull request, on another change of it, and r1's line was written from r2's break: h2's
    list takes r2's line for that lesson. Comparing changes, as §4bp did, would let r1's line through."""
    assert la.line_for(TASKS[3], "L1", TASKS, LINES) == "rule from r1"
    assert la.line_for(TASKS[4], "L1", TASKS, LINES) == "rule from r2"
    text, done = la.section(TASKS[4], "two-case", TASKS, LINES)
    assert "- [L8] eight — fix" in text and done == ["L1", "L2"]             # its own lesson's line is never touched
    assert la.line_for(TASKS[3], "L7", TASKS, LINES) is None


def test_a_lesson_listed_twice_or_a_right_lesson_not_listed_stops_the_run(small, monkeypatch):
    """Each task gets its treatment, or the run does not start."""
    monkeypatch.setattr(la.lf, "lessons_section", lambda task: LIST + "- [L1] again — fix\n")
    with pytest.raises(SystemExit):
        la.section(TASKS[0], "two-case", TASKS, LINES)
    monkeypatch.setattr(la.lf, "lessons_section", lambda task: "### Every lesson in scope (1), one line each\n- [L9] nine — fix\n")
    with pytest.raises(SystemExit):
        la.section(TASKS[0], "two-case", TASKS, LINES)
    assert la.section(TASKS[3], "two-case", TASKS, LINES) == ("### Every lesson in scope (1), one line each\n- [L9] nine — fix\n", [])


def _rng() -> random.Random:
    return random.Random(1)  # noqa: S311 - a seeded shuffle for a test, not a secret


def test_the_gain_is_averaged_over_tasks_and_the_shuffle_stays_inside_a_task():
    """A gain every task shows is rare under shuffling; the same picks split evenly are not a gain at all."""
    clear = {f"t{n}": ([0.0] * 6, [1.0] * 6) for n in range(6)}
    none = {f"t{n}": ([1.0, 0.0] * 3, [0.0, 1.0] * 3) for n in range(6)}
    assert la.gain(clear) == 1.0 and la.gain(none) == 0.0
    assert la.chance(clear, 500, _rng()) < 0.01 and la.chance(none, 500, _rng()) == 1.0
    # One task found by every pick in one arm and none in the other, among tasks that never move: the mean is
    # small and the shuffle still sees it, because it deals only that task's own picks.
    one = {"t1": ([0.0] * 6, [1.0] * 6)} | {f"s{n}": ([1.0] * 6, [1.0] * 6) for n in range(9)}
    assert la.gain(one) == 0.1 and la.chance(one, 2000, _rng()) < 0.01
    # A loss reads as far from zero as a gain: the test is two-sided.
    assert la.chance({k: (b, a) for k, (a, b) in clear.items()}, 500, _rng()) < 0.01


def test_the_repeats_reading_is_the_rule_stated_before_any_call():
    """Comes back needs the gain and the shuffle; does not come back needs a gain near zero or an interval under it."""
    assert la.repeat_reading(0.10, 0.049, 0.3) == "comes back" and la.repeat_reading(0.10, 0.05, 0.3) == "inconclusive"
    assert la.repeat_reading(0.099, 0.001, 0.3) == "inconclusive" and la.repeat_reading(0.03, 0.5, 0.3) == "does not come back"
    assert la.repeat_reading(0.05, 0.5, 0.099) == "does not come back" and la.repeat_reading(0.05, 0.5, 0.10) == "inconclusive"
    assert (la.GAIN, la.NONE, la.ALPHA, la.SHUFFLES) == (0.10, 0.03, 0.05, 10000)


def test_the_harm_checks_reading_is_the_rule_stated_before_any_call():
    """Harm needs a loss with the interval under zero; no harm needs the interval to stay above the loss tolerated."""
    assert la.harm_reading(-0.05, -0.2, -0.001) == "harm" and la.harm_reading(-0.05, -0.2, 0.0) == "inconclusive"
    assert la.harm_reading(-0.049, -0.09, -0.001) == "no harm at this size" and la.harm_reading(0.0, -0.10, 0.1) == "no harm at this size"
    assert la.harm_reading(0.0, -0.101, 0.1) == "inconclusive" and (la.LOSS, la.TOLERATED) == (0.05, 0.10)


def test_a_task_no_pick_answered_counts_against_the_claim_and_leaves_no_shuffle():
    """A miss with rule lines in the list, a reach in plain; and with an arm empty for some task there is no test."""
    rows = [{"id": "a", "arm": "plain", "reached": True}, {"id": "a", "arm": "plain", "reached": False},
            {"id": "a", "arm": "two-case", "reached": True}, {"id": "b", "arm": "two-case", "reached": None}]
    assert la.reach(rows, ("a", "b"), "plain") == {"a": 0.5, "b": 1.0} and la.reach(rows, ("a", "b"), "two-case") == {"a": 1.0, "b": 0.0}
    assert la.picks_of(rows, ("a", "b")) is None and la.picks_of(rows, ("a",)) == {"a": ([1.0, 0.0], [1.0])}


def test_the_first_sitting_is_the_committed_receipts_rows_on_the_repeats_tasks():
    """Three picks a task and arm from §4bp, read from its receipt and not from a private file."""
    rows = la.first_sitting()
    assert len(rows) == 15 * 2 * 3 and {r["arm"] for r in rows} == set(la.ARMS) and {r["id"] for r in rows} == set(la.REPEAT)
    assert json.loads((REPO / "evals" / "results" / la.FIRST).read_text())["section"] == "4bp"


def test_a_pick_reads_only_lines_that_are_committed_as_they_stand(monkeypatch, tmp_path):
    """Lines written after a pick could be written to fit it: the run refuses a file git does not hold as it is."""
    monkeypatch.setattr(la, "LINES", tmp_path / "rule-lines.json")
    (tmp_path / "rule-lines.json").write_text(json.dumps({"lines": LINES}))
    with pytest.raises(SystemExit):
        la.read_lines()


def _committed(tmp_path, monkeypatch, lines, also=None):
    """A made-up repository whose one commit holds a file of rule lines and the files in `also`, and the script
    pointed at it."""
    import subprocess
    repo, who = tmp_path / "repo", ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "rule-lines.json").write_text(json.dumps({"lines": lines}))
    for name, text in (also or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), *who, "commit", "-qm", "lines", "--no-verify"], check=True)
    for mod in (la, la.lr):
        monkeypatch.setattr(mod, "REPO", repo)
    monkeypatch.setattr(la, "LINES", repo / "rule-lines.json")
    return repo / "rule-lines.json"


def test_a_pick_reads_the_lines_from_the_commit_and_never_bytes_saved_after_the_check_found_them_clean(monkeypatch, tmp_path):
    """The CodeRabbit sweep before 0.21.0 (lesson n_57cc4b427f05, audits read the repo, not the working tree): the
    repeat read its lines from the file after `git status` found it clean, as §4bp did, so an editor saving between
    the two had its uncommitted bytes hashed and sent. They are read from the commit the check was made at. Here git
    is told not to look at the file, so its status is clean while the file holds bytes no commit holds."""
    import hashlib
    import subprocess
    path = _committed(tmp_path, monkeypatch, LINES)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    subprocess.run(["git", "-C", str(path.parent), "update-index", "--skip-worktree", path.name], check=True)
    path.write_text(json.dumps({"lines": {"r1": "saved after the check"}}))
    assert la.read_lines() == (LINES, sha)


def test_the_first_sitting_is_read_from_the_commit_and_never_from_bytes_saved_over_the_receipt(monkeypatch, tmp_path):
    """The review of the follow-ups to #555: `first_sitting` said it read §4bp's committed receipt and read the file
    in the working tree, so bytes saved over the receipt and never committed would be pooled with the repeat. It
    reads the commit. Here git is told not to look at the receipt, so its status is clean while the file differs."""
    import subprocess
    receipt = f"evals/results/{la.FIRST}"
    picks = [{"id": "t03", "arm": arm, "reached": True} for arm in la.ARMS] + [{"id": "t11", "arm": "plain", "reached": True}]
    repo = _committed(tmp_path, monkeypatch, LINES, also={receipt: json.dumps({"section": "4bp", "rows": picks})}).parent
    subprocess.run(["git", "-C", str(repo), "update-index", "--skip-worktree", receipt], check=True)
    (repo / receipt).write_text(json.dumps({"section": "4bp", "rows": [{"id": "t03", "arm": "plain", "reached": False}]}))
    assert la.first_sitting() == picks[:2]                                       # t11 is not one of the repeat's tasks


def test_a_run_or_a_score_over_picks_made_with_other_rule_lines_is_refused(monkeypatch, tmp_path, capsys):
    """The CodeRabbit sweep before 0.21.0: §4bq's picks, like §4bp's, leave the rule lines out of their identity, so a
    resume after new lines were committed took the old lines' picks as done and the score pooled them. A run or a
    score with lines other than those its file of picks was made with is refused before it reads a row."""
    import hashlib
    first = la.first_sitting()                                              # from this repository's receipt
    monkeypatch.setattr(la, "first_sitting", lambda: first)
    sha = hashlib.sha256(_committed(tmp_path, monkeypatch, LINES).read_bytes()).hexdigest()[:16]
    out = tmp_path / "picks.jsonl"
    monkeypatch.setattr(la, "OUT", out)
    monkeypatch.setattr(la, "WRITTEN", tmp_path / "lines.jsonl")
    monkeypatch.setattr(la.g, "built_as_recorded", list)
    monkeypatch.setattr(la.g, "inputs", dict)
    monkeypatch.setattr(la, "section", lambda t, arm, tasks, lines: ("", [t["lesson"]] if t["id"] in la.REPEAT else []))
    monkeypatch.setattr(la.po, "change", lambda task, arm: "")              # the private reviews are not read here
    monkeypatch.setattr(la.po, "whole", lambda task, change: True)
    monkeypatch.setattr(la.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    monkeypatch.setattr(la.paid, "run", lambda *a, **k: pytest.fail("the run resumed over picks made with other lines"))
    rows = [{**c, "okl_commit": "abc1234", "model": la.MODEL, "effort": la.EFFORT, "models": ["claude-sonnet-5-5"],
             "prompt_sha256": "p", "rewritten": [], "picked": ["L1"], "ok": True, "reached": True,
             "test_lessons_not_its_own": 0, "usd": 0.0, "error": None} for c in la.calls()]
    out.write_text("".join(json.dumps(r | {"lines_sha256": "0" * 16 if n < 100 else sha}) + "\n" for n, r in enumerate(rows)))
    for step in (lambda: la.run(None), lambda: la.score(False)):
        with pytest.raises(SystemExit) as e:                                 # exit 2: the step could not run
            step()
        assert e.value.code == 2 and "picks.jsonl holds picks made with other rule lines" in capsys.readouterr().err
    out.write_text("".join(json.dumps(r | {"lines_sha256": sha}) + "\n" for r in rows))
    assert la.score(False) == 0                                                  # one file of lines: scored as before
    capsys.readouterr()


def test_a_gain_one_lesson_carries_is_gone_when_that_lesson_is_left_out():
    """Left out in turn, the lesson holding the whole gain leaves none; any other leaves it standing."""
    picks = {"a1": ([0.0] * 6, [1.0] * 6), "a2": ([0.0] * 6, [1.0] * 6)} | {f"s{n}": ([1.0] * 6, [1.0] * 6) for n in range(4)}
    lesson_of = {"a1": "LA", "a2": "LA"} | {f"s{n}": f"L{n}" for n in range(4)}
    got = la.without_each_lesson(picks, lesson_of)
    assert got["LA"] == {"gain": 0.0, "chance": 1.0} and got["L0"]["gain"] == 0.4 and got["L0"]["chance"] < 0.01


def test_after_the_run_counts_where_the_picks_went_and_what_a_shared_prompt_held(small):
    """A test lesson picked where the key does not hold it is counted by lesson; where two tasks share a change,
    each one's picks are also read for the other's lesson, and that lesson is not counted as a wrong pick."""
    tasks = TASKS + [_task("r4", "L2", "a", 1)]                                  # r4 shares r1's change
    rows = [{"id": "r1", "part": "repeat", "arm": "plain", "picked": ["L1", "L2", "L9"]},
            {"id": "r1", "part": "repeat", "arm": "two-case", "picked": ["L1"]},
            {"id": "h1", "part": "harm", "arm": "two-case", "picked": ["L1", "L2", "L9"]},
            {"id": "h1", "part": "harm", "arm": "plain", "picked": None}]
    got = la.after_the_run(rows, tasks)
    assert got["picks_of_a_test_lesson_the_key_does_not_hold_there"] == {
        "repeat": {"plain": {}, "two-case": {}}, "harm": {"plain": {}, "two-case": {"L1": 1, "L2": 1}}}
    assert got["a_call"]["harm"] == {"plain": 0.0, "two-case": 2.0} and got["calls"]["repeat"] == {"plain": 1, "two-case": 1}
    assert got["picks_holding_the_lesson_of_the_other_task_on_the_same_change"] == {"r1": {"L2": {"plain": 1, "two-case": 0}}}

