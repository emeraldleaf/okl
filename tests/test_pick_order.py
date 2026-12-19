"""REPORT §4bo's instrument: how it puts code first, what it counts as shown, and how it retries.

Reads only committed files and made-up rows: the rendered reviews are private and are not in CI (lesson
n_119528a07fa5). The diff it reorders is a real one, made by git in a scratch repository (lesson qz_fixtures).
"""
import importlib.util
import itertools
import json
import subprocess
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


po = _load("pick_order")
rank = _load("whole_input").rank
FILES = {"CHANGELOG.md": "notes\n", "docs/a.svg": "<svg>" + "x" * 300 + "</svg>\n", "docs/guide.md": "words\n",
         "evals/results/r.json": "{}\n", "evals/tool.py": "print(1)\n", "okl-drift.json": "{}\n",
         "src/okl/core.py": "def f():\n    return 1\n", "tests/test_core.py": "def test_f():\n    assert True\n"}


@pytest.fixture
def diff(tmp_path) -> str:
    """A real diff of eight new files, as git orders them."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, check=True).stdout
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    for name, text in FILES.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    return git("diff", "HEAD~1", "HEAD")


def test_git_lists_the_change_by_path_and_code_first_moves_no_text(diff):
    """Code first is the same diff, every file's part whole and once, in another order."""
    parts = po.files_of(diff)
    assert [name for name, _ in parts] == sorted(FILES)             # git's order is by path
    assert "".join(part for _, part in parts) == diff
    moved = po.files_of(po.code_first(diff))
    assert sorted(moved) == sorted(parts) and len(po.code_first(diff)) == len(diff)


def test_code_comes_before_prose_and_drawn_files_last_with_gits_order_kept_inside_each(diff):
    """Source and tests, then prose, then drawn files, receipts and snapshots."""
    order = [name for name, _ in po.files_of(po.code_first(diff))]
    assert order == ["evals/tool.py", "src/okl/core.py", "tests/test_core.py", "CHANGELOG.md", "docs/guide.md",
                     "docs/a.svg", "evals/results/r.json", "okl-drift.json"]
    assert [rank(p) for p in ("ci/x.sh", ".github/workflows/ci.yml", "pyproject.toml", "README.md", "seed/pack.json",
                                 "docs/d.excalidraw", "evals/results/r.txt")] == [0, 0, 0, 1, 2, 2, 2]
    # A snapshot or a fixture is read last wherever it lives: its folder does not make it code.
    assert [rank(p) for p in ("src/okl/scaffold/config.json", "tests/fixtures/out.txt", "ci/data.csv")] == [2, 2, 2]


def test_a_file_counts_as_shown_only_when_it_starts_inside_the_cut(diff, monkeypatch):
    """Cut where git's order runs out of room, the source file is gone; code first, it is there."""
    task = {"id": "t1", "base": "b", "frozen": "f", "fix_files": ["src/okl/core.py"]}
    monkeypatch.setattr(po, "full_diff", lambda t: diff)
    monkeypatch.setattr(po, "DIFF_CHARS", diff.index("diff --git a/src/okl/core.py") - 1)
    assert po.group(task) == "cut, defect's file not shown"
    assert not po.shown(task, po.change(task, "as-cut")) and po.shown(task, po.change(task, "code-first"))
    assert len(po.change(task, "as-cut")) == len(po.change(task, "code-first"))      # the same allowance
    assert po.group({**task, "fix_files": ["docs/guide.md"]}) == "cut, defect's file shown"
    monkeypatch.setattr(po, "DIFF_CHARS", len(diff))
    assert po.group(task) == "not cut"
    assert not po.shown({**task, "fix_files": ["src/okl/other.py"]}, diff)           # a file the change never touched


def test_a_file_cut_partway_is_shown_and_not_whole(diff, monkeypatch):
    """A file that starts inside the cut can lose the hunk with the defect: `whole` asks for all of its part."""
    task = {"id": "t1", "base": "b", "frozen": "f", "fix_files": ["src/okl/core.py", "src/okl/other.py"]}
    monkeypatch.setattr(po, "full_diff", lambda t: diff)
    monkeypatch.setattr(po, "DIFF_CHARS", diff.index("diff --git a/src/okl/core.py") + 40)
    assert po.shown(task, po.change(task, "as-cut")) and not po.whole(task, po.change(task, "as-cut"))
    assert po.whole(task, po.change(task, "code-first"))
    assert not po.whole({**task, "fix_files": ["src/okl/other.py"]}, diff)           # a file the change never touched


def test_a_tasks_reach_is_its_share_of_answered_repeats():
    """Three repeats a task and arm; an unanswered one is left out of that task's share."""
    rows = [{"id": "t1", "arm": "as-cut", "reached": True}, {"id": "t1", "arm": "as-cut", "reached": False},
            {"id": "t1", "arm": "as-cut", "reached": False}, {"id": "t1", "arm": "code-first", "reached": True},
            {"id": "t2", "arm": "as-cut", "reached": None}, {"id": "t2", "arm": "as-cut", "reached": True}]
    assert po.rates(rows, "as-cut") == {"t1": 0.333, "t2": 1.0}
    assert po.rates(rows, "code-first") == {"t1": 1.0}


def _a_run(monkeypatch, tmp_path, answer):
    tasks = [{"id": "t1", "lesson": "n_1", "base": "b", "frozen": "f", "fix_files": ["src/okl/core.py"]}]
    asked = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        asked.append((effort, "code first" in text))
        got = answer(len(asked))
        return {"result": "no json" if got is None else json.dumps({"picked": got}), "models": ["m"], "cost_usd": 0.0}

    monkeypatch.setattr(po, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(po, "tasks", lambda: tasks)
    monkeypatch.setattr(po, "WORKERS", 1)
    monkeypatch.setattr(po.g, "built_as_recorded", lambda: [])
    monkeypatch.setattr(po.lf, "lessons_section", lambda t: "### Every lesson in scope (2), one line each\n- [n_1] a\n- [n_2] b")
    monkeypatch.setattr(po, "change", lambda t, arm: "code first" if arm == "code-first" else "as cut")
    monkeypatch.setattr(po.sb, "ask", ask)
    monkeypatch.setattr(po.run_guard, "commit", lambda: "abc1234")
    return asked


def test_the_run_is_each_task_in_both_arms_three_times_at_one_effort(monkeypatch, tmp_path):
    """Six calls for a task: three as cut and three code first, all at medium, each row saying what it reached."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: ["n_1", "n_9"] if n % 2 else ["n_2"])
    assert po.run(None) == 0
    rows = po.read_rows()
    assert len(asked) == 6 and {e for e, _ in asked} == {"medium"} and sum(c for _, c in asked) == 3
    assert sorted((r["arm"], r["repeat"]) for r in rows) == [(a, k) for a in ("as-cut", "code-first") for k in (1, 2, 3)]
    assert {tuple(r["picked"]): r["reached"] for r in rows} == {("n_1",): True, ("n_2",): False}
    assert po.run(None) == 0 and len(asked) == 6                    # nothing left to run


def test_an_unanswered_call_gets_one_more_try_and_no_more(monkeypatch, tmp_path):
    """A reply with no pick is run again once; a third start runs nothing."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None if n == 2 or n == 7 else ["n_1"])
    assert po.run(None) == 0 and len(asked) == 6 and len(po.read_rows()) == 5
    assert po.run(None) == 0 and len(asked) == 7 and len(po.read_rows()) == 5      # its second try also failed
    assert po.run(None) == 0 and len(asked) == 7


def test_a_pick_that_names_no_lesson_it_was_shown_uses_a_try_and_is_not_a_miss(monkeypatch, tmp_path):
    """A reply whose every id is unknown is no pick (the CodeRabbit sweep before 0.21.0 found it read as a
    pick of none, a miss with no retry): it uses a try, and its other try answers."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: ["not-a-lesson-id"] if n == 2 else ["n_1"])
    assert po.run(None) == 0 and len(po.read_rows()) == 5 and sum(bool(r.get("unanswered")) for r in po._lines()) == 1
    assert po.run(None) == 0 and len(asked) == 7 and len(po.read_rows()) == 6


def test_three_unanswered_calls_in_a_row_stop_the_run_and_use_no_try(monkeypatch, tmp_path):
    """A usage limit looks like three calls in a row with no answer: no row, and nothing held against a call."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: None)
    assert po.run(None) == 2 and po.read_rows() == []
    assert all(r.get("stopped") and not r.get("unanswered") for r in po._lines())
    before = len(asked)
    assert po.run(None) == 2 and len(asked) > before                # every call still has both its tries


def test_a_call_with_no_pick_keeps_what_it_cost(monkeypatch, tmp_path):
    """A try that failed was paid for: the total counts it, and the reach does not."""
    _a_run(monkeypatch, tmp_path, lambda n: None if n == 2 else ["n_1"])
    ask = po.sb.ask
    monkeypatch.setattr(po.sb, "ask", lambda *a, **k: ask(*a, **k) | {"cost_usd": 0.1})
    assert po.run(None) == 0 and po.run(None) == 0                  # the second run gives the lost call its other try
    assert len(po.read_rows()) == 6 and sum(bool(r.get("unanswered")) for r in po._lines()) == 1
    assert po.paid.cost(po.OUT, po.calls(), po.ident) == 0.7                                         # six answers and the try that gave none


def test_a_stop_keeps_the_answers_of_calls_it_could_not_cancel(monkeypatch, tmp_path):
    """A call already running when the run stops still answers: its row is kept, so it is not paid for twice."""
    _a_run(monkeypatch, tmp_path, lambda n: ["n_1"])
    monkeypatch.setattr(po, "WORKERS", 3)
    order, started, stopping = itertools.count(1), [], threading.Event()

    def say(*args, **kwargs):
        if args and "stopping" in str(args[0]):
            stopping.set()

    def ask(argv, text, *, model, effort, timeout, cwd):
        n = next(order)
        started.append(n)
        if n == 1:
            # Held until the run has said it is stopping, so it is running at the stop whatever the machine's
            # speed: a fixed sleep would pass or fail by timing (lesson tq_flaky_time_random_sleep).
            assert stopping.wait(30)
        return {"result": json.dumps({"picked": ["n_1"]}) if n == 1 else "no json", "models": ["m"], "cost_usd": 0.1}

    monkeypatch.setattr(po, "print", say, raising=False)
    monkeypatch.setattr(po.sb, "ask", ask)
    assert po.run(None) == 2
    lines = po._lines()
    assert len(po.read_rows()) == 1                                 # the held call's answer, kept
    assert sum(bool(r.get("stopped")) for r in lines) == len(started) - 1 >= 3 and not any(r.get("unanswered") for r in lines)
    assert po.paid.cost(po.OUT, po.calls(), po.ident) == round(0.1 * len(started), 2)                # every call that ran, answered or not


def test_a_usage_limit_between_answers_stops_the_run_and_uses_no_try(monkeypatch, tmp_path):
    """A pick refused for the account's limit says nothing about the model. Before the CodeRabbit sweep
    before 0.21.0 the next call's answer wrote the refusal as a try used, so a limit met twice on resume
    ran a pick out of tries with no answer from the model: now it stops the run and uses no try."""
    asked = _a_run(monkeypatch, tmp_path, lambda n: ["n_1"])
    answer = po.sb.ask

    def ask(*args, **kwargs):
        got = answer(*args, **kwargs)
        return got | {"result": "", "error": "You're out of usage credits"} if len(asked) == 2 else got

    monkeypatch.setattr(po.sb, "ask", ask)
    assert po.run(None) == 2 and len(asked) == 2 and len(po.read_rows()) == 1
    assert not any(r.get("unanswered") for r in po._lines()) and sum(bool(r.get("stopped")) for r in po._lines()) == 1
    assert po.run(None) == 0 and len(asked) == 7 and len(po.read_rows()) == 6     # the refused pick runs again


def test_a_file_named_and_left_out_for_room_is_not_a_file_the_check_was_shown(monkeypatch):
    """`cut_after` names every changed file, and gives only some their text. Read back from that text with `(\\S+)`,
    a path holding a space was never a file the check was shown (found with #614)."""
    parts = [("a.py", "x = 1\n"), ("big.py", "y" * 50), ("docs/my notes.md", "--- not a path\n")]
    monkeypatch.setattr(po.lf, "after_parts", lambda task: parts)
    monkeypatch.setattr(po, "FILES_CHARS", 55)
    assert po.whole_files({}) == ["a.py", "docs/my notes.md"]
    assert po.cut_after({}) == "--- a.py\nx = 1\n\n--- big.py\n[left out: the changed files passed 55 characters]\n--- docs/my notes.md\n--- not a path\n"


def test_the_controls_reading_is_the_rule_stated_before_any_call():
    """A gain where the file was shown either way is the order's; none, under §4bo's gap, leaves the cut."""
    assert po.control_reading(0.01, 0.5) == "the order moves the pick"
    assert po.control_reading(-0.1, 0.2) == "the lead stands" and po.control_reading(0.0, 0.241) == "the lead stands"
    assert po.control_reading(-0.1, 0.3) == "inconclusive" and po.control_reading(0.0, po.GAP) == "inconclusive"
    assert len(po.SHOWN) == 11 and not set(po.SHOWN) & set(po.HIDDEN)


def test_the_gap_the_control_is_read_against_is_the_first_runs_receipt():
    """`GAP` restates a measured figure, so it is held to the receipt that measured it and not to a literal
    (lesson r_single_source_sets): one committed receipt of the first run, and its mean is the constant."""
    first = [json.loads(p.read_text()) for p in sorted((REPO / "evals" / "results").glob("pick-order-2*.json"))]
    assert [r["section"] for r in first] == ["4bo"] and first[0]["usable"] is True
    assert first[0]["code_first_minus_as_cut"]["mean"] == po.GAP
    control = [json.loads(p.read_text()) for p in sorted((REPO / "evals" / "results").glob("pick-order-control-*.json"))]
    assert [(r["section"], r["control"]["read_against"]) for r in control] == [("4bo-control", po.GAP)]
    low, high = control[0]["code_first_minus_as_cut"]["interval95"]
    assert control[0]["control"]["reading"] == po.control_reading(low, high)


def test_a_score_over_calls_that_did_not_all_answer_says_not_usable_first(monkeypatch, tmp_path, capsys):
    """A rate over the calls that happened to answer is not the run's rate: the mark comes before any figure."""
    _a_run(monkeypatch, tmp_path, lambda n: None if n == 2 else ["n_1"])
    for name in ("table", "check_prompts"):
        monkeypatch.setattr(po, name, dict)
    monkeypatch.setattr(po.g, "inputs", dict)
    monkeypatch.setattr(po.lf, "tasks", po.tasks)
    monkeypatch.setattr(po, "full_diff", lambda t: "diff --git a/src/okl/core.py b/src/okl/core.py\n+x\n")
    assert po.run(None) == 0 and po.score(False) == 2               # five of six answered
    said = capsys.readouterr()
    assert said.err.startswith("RESULTS NOT USABLE: 5 of 6 calls answered")
    assert json.loads(said.out[said.out.index("{"):])["usable"] is False
    assert po.run(None) == 0 and po.score(False) == 0               # the lost call's other try answers
    said = capsys.readouterr()
    assert "NOT USABLE" not in said.err and json.loads(said.out[said.out.index("{"):])["usable"] is True


def test_the_earlier_runs_are_read_from_their_committed_receipts_and_never_from_bytes_saved_over_them(monkeypatch, tmp_path):
    """The review of the follow-ups to #555: §4bo's table and the power steps of §4bn and §4bp read the earlier runs'
    receipts from the working tree, so bytes saved over a receipt and never committed would be read as that run's.
    They read the commit. Here git is told not to look at the receipts, so their status is clean while the files differ."""
    right = {t["id"]: t["lesson"] for t in po.lf.tasks()}
    files = {po.EARLIER["4bl ten"][0]: [{"id": "t01", "kind": "pick", "variant": v, "reached": True} for v in ("n10", "n30")],
             po.EARLIER["4bn whole"][0]: [{"id": "t01", "variant": v, "picked": [right["t01"]]} for v in ("whole", "whole-high", "final")],
             po.SESSIONS: [{"id": "t01", "arm": "review", "right_checked": True}]}
    repo, who = tmp_path / "repo", ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    (repo / "evals" / "results").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for name, rows in files.items():
        (repo / "evals" / "results" / name).write_text(json.dumps({"rows": rows}))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), *who, "commit", "-qm", "receipts", "--no-verify"], check=True)
    for name in files:
        subprocess.run(["git", "-C", str(repo), "update-index", "--skip-worktree", f"evals/results/{name}"], check=True)
        (repo / "evals" / "results" / name).write_text(json.dumps({"rows": []}))       # saved over, never committed
    for mod in (po, po.pp):
        monkeypatch.setattr(mod, "REPO", repo)
    assert po.earlier_reach() == {name: {"t01": True} for name in po.EARLIER}
    assert po.sessions_handed() == {"t01": [True]}
    assert po.pp.earlier_ten() == {"t01": True} and po.pp.earlier_pairs() == [(1.0, 1.0)]

