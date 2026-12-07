"""REPORT §4bp's instrument: which tasks it holds out, what each writer is shown, and how it reads.

Reads only committed files and made-up tasks: the rendered reviews are private and are not in CI (lesson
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


lr = _load("lesson_rule")


def _task(i, lesson, files, change, origin=False):
    return {"id": i, "lesson": lesson, "fix_files": files, "base": change, "frozen": change + "f", "in_sample": origin,
            "defect": f"the defect of {i}", "fix": f"the fix of {i}"}


TASKS = [
    _task("t1", "L1", ["src/okl/core.py"], "a"), _task("t2", "L1", ["src/okl/core.py"], "b"),
    _task("t3", "L1", ["evals/x.py"], "c"), _task("t4", "L2", ["src/okl/cli/a.py"], "d"),
    _task("t5", "L2", ["hooks/h.sh"], "e", origin=True), _task("t6", "L3", ["docs/d.py"], "f"),
    _task("t7", "L5", ["ci/c.sh"], "f"), _task("t8", "L4", ["tests/t.py"], "g"),
]


def test_a_task_is_held_out_only_with_a_second_break_that_is_neither_the_origin_nor_on_its_change():
    """The first other task of the lesson in id order whose defect sits in another area, else the first; never
    the lesson's origin, which with the lesson is one case, and never a task on the same change."""
    assert lr.find_pairs(TASKS) == {"t1": ("t3", "other-area"), "t2": ("t3", "other-area"), "t3": ("t1", "other-area")}
    same = [_task("t1", "L1", ["src/okl/core.py"], "a"), _task("t2", "L1", ["src/okl/core.py"], "b")]
    assert lr.find_pairs(same) == {"t1": ("t2", "same-area"), "t2": ("t1", "same-area")}
    assert lr.area(_task("t", "L", ["src/okl/cli/a.py", "evals/bench/run.py"], "z")) == {"src/okl/cli", "evals"}


def test_the_named_pairs_are_what_the_rule_finds_in_the_committed_tasks():
    """Nineteen held-out tasks from eight lessons, sixteen changes: the table §4bp names is the rule's output."""
    tasks = lr.lf.tasks()
    held = {t["id"]: t for t in tasks}
    assert lr.find_pairs(tasks) == lr.PAIRS and len(lr.PAIRS) == 19
    assert all(held[i]["lesson"] == held[other]["lesson"] and not held[other]["in_sample"] for i, (other, _) in lr.PAIRS.items())
    assert len({held[i]["lesson"] for i in lr.PAIRS}) == 8 and len({lr.change_of(held[i]) for i in lr.PAIRS}) == 16
    assert sum(label == "same-area" for _, label in lr.PAIRS.values()) == 4


def test_a_writer_never_reads_the_held_out_tasks_defect(monkeypatch):
    """One-case is the lesson alone; two-case adds the other break and nothing of the task it is graded on."""
    by_id = {t["id"]: t for t in TASKS}
    monkeypatch.setattr(lr, "PAIRS", {"t1": ("t3", "other-area")})
    monkeypatch.setattr(lr.lf, "lesson_text", lambda task, lesson: f"lesson {lesson} as redacted for {task['id']}")
    one = lr.write_prompt({"id": "t1", "arm": "one-case"}, by_id)
    two = lr.write_prompt({"id": "t1", "arm": "two-case"}, by_id)
    assert "lesson L1 as redacted for t1" in one and "lesson L1 as redacted for t1" in two
    assert "the defect of t3" in two and "the fix of t3" in two and "a second, separate case" in two
    assert "the defect of" not in one and "second" not in one
    assert "the defect of t1" not in two and "the fix of t1" not in two
    assert two.replace(lr.ALSO, "").startswith(one.rstrip("\n")[:200])       # the same instruction in both arms
    assert lr.write_calls() == [{"id": "t1", "arm": "one-case"}, {"id": "t1", "arm": "two-case"}]


def test_a_line_is_one_line_within_the_cap_or_it_is_no_answer():
    """The last JSON object with a line; whitespace folded; over the cap refused."""
    assert lr.line_in('thinking {"line": "first"} more\n{"line": "Code that  opens\\nthe store must not."}') == "Code that opens the store must not."
    assert lr.line_in('{"line": "' + "x" * lr.CAP + '"}') == "x" * lr.CAP
    assert lr.line_in('{"line": "' + "x" * (lr.CAP + 1) + '"}') is None
    assert lr.line_in("no json") is None and lr.line_in('{"line": ""}') is None and lr.line_in('{"line": 3}') is None


LINES = {"t1": {"one-case": "one for t1", "two-case": "two for t1"}, "t2": {"one-case": "one for t2", "two-case": "two for t2"},
         "t3": {"one-case": "one for t3", "two-case": "two for t3"}}
LIST = "### Every lesson in scope (4), one line each\n- [L0] other — fix\n- [L1] old title — old fix\n- [L4] four — fix\n"


@pytest.fixture
def three(monkeypatch):
    """Three held-out tasks of one lesson, and one task of another lesson."""
    monkeypatch.setattr(lr, "PAIRS", {"t1": ("t3", "other-area"), "t2": ("t3", "other-area"), "t3": ("t1", "other-area")})
    monkeypatch.setattr(lr.lf, "lessons_section", lambda task: LIST)


def test_the_right_lesson_gets_the_line_written_for_this_task_and_plain_changes_nothing(three):
    """On t2's list the lesson carries t2's line, the one written without t2."""
    t2 = TASKS[1]
    assert lr.section(t2, "plain", TASKS, LINES) == (LIST, 0)
    text, n = lr.section(t2, "two-case", TASKS, LINES)
    assert n == 1 and "- [L1] two for t2\n" in text and "old title" not in text and "- [L0] other — fix" in text
    assert lr.section(t2, "one-case", TASKS, LINES)[0].count("one for t2") == 1


def test_another_test_lesson_gets_a_line_not_written_from_this_tasks_change(three):
    """On t8's list, L1 is not the right lesson: it carries its first line whose second break is off t8's change."""
    t8 = TASKS[7]
    assert lr.line_for(t8, "L1", "two-case", TASKS, LINES) == "two for t1"
    on_c = {**t8, "base": "c", "frozen": "cf"}                                   # t3's change, which t1's and t2's lines were written from
    assert lr.line_for(on_c, "L1", "two-case", TASKS, LINES) == "two for t3"
    assert lr.line_for(on_c, "L1", "one-case", TASKS, LINES) == "one for t3"      # the same task's line in both arms
    assert lr.line_for(t8, "L1", "plain", TASKS, LINES) is None


def test_a_lesson_listed_twice_or_a_right_lesson_not_listed_stops_the_run(three, monkeypatch):
    """Each task gets its treatment, or the run does not start."""
    monkeypatch.setattr(lr.lf, "lessons_section", lambda task: LIST + "- [L1] again — fix\n")
    with pytest.raises(SystemExit):
        lr.section(TASKS[1], "two-case", TASKS, LINES)
    monkeypatch.setattr(lr.lf, "lessons_section", lambda task: "### Every lesson in scope (1), one line each\n- [L0] other — fix\n")
    with pytest.raises(SystemExit):
        lr.section(TASKS[1], "two-case", TASKS, LINES)
    assert lr.section(TASKS[7], "two-case", TASKS, LINES)[1] == 0                 # another lesson missing from a list is left


def test_a_lesson_another_task_holds_broken_on_the_same_change_is_not_a_wrong_pick():
    """t6 and t7 share a change: each one's lesson is right on the other's task."""
    assert lr.also_right(TASKS[5], TASKS) == {"L3", "L5"} and lr.also_right(TASKS[0], TASKS) == {"L1"}


def test_the_reading_is_the_rule_stated_before_any_call():
    """Supported needs the interval above zero and the mean at the bar; contradicted needs its top under the bar."""
    assert lr.reading(0.2, 0.01, 0.4) == "supported" and lr.reading(0.14, 0.01, 0.4) == "inconclusive"
    assert lr.reading(0.2, 0.0, 0.4) == "inconclusive" and lr.reading(0.05, -0.1, 0.149) == "contradicted"
    assert lr.reading(0.05, -0.1, lr.BAR) == "inconclusive" and lr.BAR == 0.15 and lr.LEVEL == 0.975


def test_a_task_no_repeat_answered_counts_against_the_rewritten_arms(monkeypatch):
    """A miss where the line was rewritten, a reach in plain: the rule leans against the claim."""
    monkeypatch.setattr(lr, "PAIRS", {"t1": ("t3", "other-area"), "t2": ("t3", "other-area")})
    rows = [{"id": "t1", "arm": arm, "reached": hit} for arm, hit in (("plain", True), ("plain", False), ("two-case", True))]
    assert lr.filled(rows, "plain") == {"t1": 0.5, "t2": 1.0} and lr.filled(rows, "two-case") == {"t1": 1.0, "t2": 0.0}
    assert lr.rates(rows + [{"id": "t1", "arm": "plain", "reached": None}], "plain") == {"t1": 0.5}


def test_a_contrast_is_paired_by_task_and_by_each_grouping():
    """Two tasks on one change, or of one lesson, count once when that grouping is resampled."""
    a, b = {"t1": 0.0, "t2": 0.0, "t3": 1.0}, {"t1": 1.0, "t2": 1.0, "t3": 1.0}
    by = {"change": {"t1": ("x", "y"), "t2": ("x", "y"), "t3": ("z", "w")}, "lesson": {"t1": "L1", "t2": "L2", "t3": "L2"}}
    got = lr.contrast(a, b, ["t1", "t2", "t3"], by, level=0.95, seed="s")
    assert got["mean"] == 0.667 and got["better"] == 2 and got["worse"] == 0
    assert got["by_change"]["changes"] == 2 and got["by_change"]["mean"] == 0.5
    assert got["by_lesson"]["lessons"] == 2 and got["by_lesson"]["mean"] == 0.75


def test_a_gain_that_one_lesson_carries_is_named():
    """Left out in turn, the lesson holding the whole gain puts the low end at zero; a gain on every lesson holds."""
    ids = [f"t{n}" for n in range(1, 9)]
    lesson_of = {i: ("L1" if i in ("t1", "t2") else f"L{i}") for i in ids}
    flat, one = {i: 0.0 for i in ids}, {i: (1.0 if lesson_of[i] == "L1" else 0.0) for i in ids}
    got = lr.steadiness(flat, one, ids, lesson_of, level=0.95, seed="s")
    assert "L1" in got["lessons_whose_removal_puts_the_low_end_at_or_under_zero"]
    assert got["without_each_lesson"]["L1"] == {"mean": 0.0, "low": 0.0}
    every = lr.steadiness(flat, {i: 1.0 for i in ids}, ids, lesson_of, level=0.95, seed="s")
    assert every["lessons_whose_removal_puts_the_low_end_at_or_under_zero"] == [] and every["low_end_above_zero_in_seeds"] == [lr.SEEDS, lr.SEEDS]
    assert lr.steadiness(flat, flat, ids, lesson_of, level=0.95, seed="s")["low_end_above_zero_in_seeds"] == [0, lr.SEEDS]


def test_what_is_reported_after_the_run_names_the_told_tasks_and_where_wrong_picks_went(monkeypatch):
    """The contrasts without the tasks whose writer read their own fix, the moved area split, and wrong picks by lesson."""
    pairs = {"t1": ("t3", "other-area"), "t2": ("t3", "other-area"), "t3": ("t1", "other-area")}
    monkeypatch.setattr(lr, "PAIRS", pairs)
    monkeypatch.setattr(lr, "TOLD", {"t1": "why"})
    monkeypatch.setattr(lr, "ONE_SURFACE", ("t2",))
    monkeypatch.setattr(lr.lf, "tasks", lambda: TASKS)
    held = [t for t in TASKS if t["id"] in pairs] + [TASKS[3]]
    reach = {"plain": {"t1": 0.0, "t2": 0.0, "t3": 0.0}, "one-case": {"t1": 0.0, "t2": 0.0, "t3": 0.0},
             "two-case": {"t1": 1.0, "t2": 0.0, "t3": 1.0}}
    rows = [{"id": "t1", "arm": "two-case", "picked": ["L1", "L2"]}, {"id": "t3", "arm": "plain", "picked": ["L2", "L9"]},
            {"id": "t2", "arm": "plain", "picked": None}]
    by = {"change": {t["id"]: lr.change_of(t) for t in held}, "lesson": {t["id"]: t["lesson"] for t in held}}
    got = lr.after_the_run(rows, reach, held, by)
    untold = got["without_the_tasks_whose_writer_read_their_own_fix"]
    assert untold["tasks"] == 2 and untold["two_case_minus_plain"]["mean"] == 0.5 and untold["left_out"] == {"t1": "why"}
    split = got["area_split_with_the_one_surface_pairs_moved"]
    assert split["other_area"]["tasks"] == ["t1", "t3"] and split["same_area_or_one_surface"]["tasks"] == ["t2"]
    assert got["wrong_picks_by_test_lesson"] == {"plain": {"L2": 1}, "one-case": {}, "two-case": {"L2": 1}}


def _refused(capsys, step, why):
    """`step` exits 2, okl's code for a run that could not run, with `why` said on stderr. A SystemExit given its
    text exits 1, the code of a run that ran and found something (the review of the follow-ups to #555)."""
    with pytest.raises(SystemExit) as e:
        step()
    assert e.value.code == 2 and why in capsys.readouterr().err


def test_a_pick_reads_only_lines_that_are_committed_as_they_stand(monkeypatch, tmp_path, capsys):
    """Lines written after a pick could be written to fit it: the run refuses a file git does not hold as it is."""
    monkeypatch.setattr(lr, "LINES", tmp_path / "rule-lines.json")
    (tmp_path / "rule-lines.json").write_text(json.dumps({"lines": LINES}))
    _refused(capsys, lr.read_lines, "rule-lines.json is not committed as it stands")


def _committed(tmp_path, monkeypatch, lines, name="rule-lines.json"):
    """A made-up repository whose one commit holds a file of rule lines, and lesson_rule pointed at it."""
    import subprocess
    repo, who = tmp_path / "repo", ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / name).write_text(json.dumps({"lines": lines}))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), *who, "commit", "-qm", "lines", "--no-verify"], check=True)
    monkeypatch.setattr(lr, "REPO", repo)
    monkeypatch.setattr(lr, "LINES", repo / name)
    return repo / name


def test_a_file_of_lines_whose_name_git_could_take_for_an_option_is_still_read_as_committed(monkeypatch, tmp_path):
    """CodeRabbit on the follow-ups to #555: `git ls-files --error-unmatch <path>` had no `--` before the path, so a
    path git can take for an option was refused as not committed though the commit held it."""
    path = _committed(tmp_path, monkeypatch, LINES, name="-rule-lines.json")
    monkeypatch.chdir(path.parent)
    monkeypatch.setattr(lr, "REPO", Path())                                   # the repository, relative to here
    monkeypatch.setattr(lr, "LINES", Path(path.name))
    assert lr.read_lines()[0] == LINES


def test_a_pick_reads_the_lines_from_the_commit_and_never_bytes_saved_after_the_check_found_them_clean(monkeypatch, tmp_path):
    """The CodeRabbit sweep before 0.21.0 (lesson n_57cc4b427f05, audits read the repo, not the working tree): the
    lines were read from the file after `git status` found it clean, so an editor saving between the two had its
    uncommitted bytes hashed and sent. They are read from the commit the check was made at. Here git is told not
    to look at the file, so its status is clean while the file holds bytes no commit holds, as after such a save."""
    import hashlib
    import subprocess
    path = _committed(tmp_path, monkeypatch, LINES)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    subprocess.run(["git", "-C", str(path.parent), "update-index", "--skip-worktree", path.name], check=True)
    path.write_text(json.dumps({"lines": {"t1": {"one-case": "saved", "two-case": "saved after the check"}}}))
    assert lr.read_lines() == (LINES, sha)


def _picks(sha_of):
    """A full file of answered picks, the n-th made with the lines `sha_of(n)` names."""
    return [{**c, "lines_sha256": sha_of(n), "okl_commit": "abc1234", "model": lr.MODEL, "effort": lr.EFFORT,
             "models": ["claude-sonnet-5-5"], "prompt_sha256": "p", "rewritten": 1, "picked": ["L1"], "ok": True,
             "reached": True, "wrong_test_lessons": 0, "usd": 0.0, "error": None} for n, c in enumerate(lr.calls())]


def test_a_run_or_a_score_over_picks_made_with_other_rule_lines_is_refused(monkeypatch, tmp_path, capsys):
    """The CodeRabbit sweep before 0.21.0: a pick's identity leaves the rule lines out, so a resume after new lines
    were committed took the old lines' picks as done, and the score marked the two treatments usable as one. Each
    file of picks is bound to one file of lines: a run or a score with another is refused before it reads a row."""
    import hashlib
    sha = hashlib.sha256(_committed(tmp_path, monkeypatch, LINES).read_bytes()).hexdigest()[:16]
    out = tmp_path / "picks.jsonl"
    monkeypatch.setattr(lr, "OUT", out)
    monkeypatch.setattr(lr, "WRITTEN", tmp_path / "lines.jsonl")
    monkeypatch.setattr(lr.g, "built_as_recorded", list)
    monkeypatch.setattr(lr.g, "inputs", dict)
    monkeypatch.setattr(lr, "held", lambda: [t for t in lr.lf.tasks() if t["id"] in lr.PAIRS])
    monkeypatch.setattr(lr, "section", lambda *a: ("", 0))                  # the private reviews are not read here
    monkeypatch.setattr(lr.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    monkeypatch.setattr(lr.paid, "run", lambda *a, **k: pytest.fail("the run resumed over picks made with other lines"))
    out.write_text("".join(json.dumps(r) + "\n" for r in _picks(lambda n: "0" * 16 if n < 80 else sha)))
    _refused(capsys, lambda: lr.run(None), "picks.jsonl holds picks made with other rule lines")
    _refused(capsys, lambda: lr.score(False), "picks.jsonl holds picks made with other rule lines")
    out.write_text("".join(json.dumps(r) + "\n" for r in _picks(lambda n: sha)))
    assert lr.score(False) == 0                                                  # one file of lines: scored as before
    capsys.readouterr()


def test_an_answer_or_a_try_used_that_names_no_rule_lines_is_refused_and_a_stopped_call_is_not(tmp_path, capsys):
    """CodeRabbit on the follow-ups to #555: `bound` took a row with no lines hash for one made with the committed
    lines, so an answer or a used try that named no lines passed and counted. A row that counts must name the lines
    it was made with; a call caught in a stop counts for nothing, and may name none."""
    out, sha = tmp_path / "picks.jsonl", "a" * 16
    stopped = {"id": "t1", "arm": "plain", "repeat": 1, "usd": 0.1, "error": None, "stopped": True}
    out.write_text(json.dumps(stopped) + "\n")
    assert lr.bound(out, sha) is None
    for row in ({"id": "t1", "arm": "plain", "repeat": 2, "picked": ["L1"], "ok": True, "usd": 0.1, "error": None},
                {"id": "t1", "arm": "plain", "repeat": 3, "ok": False, "usd": 0.1, "error": None, "unanswered": True}):
        out.write_text(json.dumps(stopped) + "\n" + json.dumps(row) + "\n")
        _refused(capsys, lambda: lr.bound(out, sha), "picks.jsonl holds picks made with other rule lines (none named)")


def test_the_run_is_each_held_out_task_in_three_arms_three_times(monkeypatch):
    """Nine picks a task, in a seeded order that is the same each time."""
    got = lr.calls()
    assert len(got) == 19 * 9 and got == lr.calls() and got != sorted(got, key=lr.ident)
    assert {(c["arm"], c["repeat"]) for c in got if c["id"] == "t35"} == {(a, k) for a in lr.ARMS for k in (1, 2, 3)}
