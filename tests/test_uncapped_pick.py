"""REPORT §4bt's instrument: what it leaves out for room, how it names it, and how it reads a contrast.

Reads only committed code and made-up values: the rendered reviews are private and are not in CI (lesson
n_119528a07fa5).
"""
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str):
    sys.path.insert(0, str(REPO / "evals"))
    spec = importlib.util.spec_from_file_location(name, REPO / "evals" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


u = _load("uncapped_pick")


def test_a_file_that_does_not_fit_is_left_out_whole_and_named_never_cut_mid_file():
    """Lesson no-arbitrary-cap-on-decision-data: a file goes in whole or is named as left out; a smaller
    file after a large one still goes in."""
    parts = [("src/a.py", "a" * 40), ("docs/big.md", "b" * 100), ("tests/t.py", "t" * 50)]
    text, left = u.wi.fit(parts, 100)
    assert text == "a" * 40 + "t" * 50 and left == ["docs/big.md"]
    assert u.wi.named(left) == "\n[left out for room, not shown: docs/big.md]\n" and u.wi.named([]) == ""


def test_both_picks_and_every_check_on_a_task_are_given_one_room(monkeypatch):
    """The two picks differ in their step and how, and the checks in their lesson; each fitted to its own room
    would show one arm more of the change than another (CodeRabbit, on the one-room change)."""
    task = {"id": "t1", "lesson": "L1"}
    monkeypatch.setattr(u, "_by_id", lambda: {"t1": task})
    monkeypatch.setattr(u.lf, "lessons_section", lambda t: "### Lessons\n- [L1] one\n- [L2] two\n")
    monkeypatch.setattr(u.lf, "lesson_text", lambda t, lesson: "a long lesson " * 90 if lesson == "L2" else "short")
    picks = {u.fits({"id": "t1", "kind": "pick", "variant": v}) for v in u.PICKS}
    checks = {u.fits({"id": "t1", "kind": "check", "variant": "right", "lesson": x}) for x in ("L1", "L2")}
    assert len(picks) == 1 and len(checks) == 1
    assert checks.pop() == u.wi.room(u.lf.CHECK.format(paths=u.lf.PATHS, lesson="a long lesson " * 90, diff="", files="(none)"))


def test_the_picks_are_the_reviews_own_words_and_the_reading_is_fixed():
    """The pick's step 2 is the review's (core.pick_step), so the proxy measures the words that ship; a
    contrast reads better only with a gain of BAR and both low ends at CLEAR, no better with both tops under
    BAR."""
    from okl import core
    assert u.PICKS == {"ten": 10, "relevant": "relevant"}
    assert core.pick_step(u.PICKS["relevant"]) == core.REVIEW_STEPS[1]   # the default since §4bt
    assert "There is no set number" in core.REVIEW_STEPS[1] and "pick the ten" in core.pick_step(u.PICKS["ten"])

    def c(mean, lows, highs):
        return {"by_change": {"mean": mean, "interval": [lows[0], highs[0]]},
                "by_lesson": {"mean": mean, "interval": [lows[1], highs[1]]}}
    assert u.reading(c(0.2, (0.06, 0.05), (0.3, 0.4))) == "better"
    assert u.reading(c(0.2, (0.06, 0.04), (0.3, 0.4))) == "inconclusive"
    assert u.reading(c(0.0, (-0.1, -0.1), (0.1, 0.14))) == "no better"


def test_a_pick_counts_each_listed_lesson_once_in_any_form_it_is_written():
    """One §4bt pick named a lesson twice, in two forms, so its size read one too high: a short id is the listed
    lesson it alone ends, a repeat counts once, and an id that fits none or more than one is named, not guessed
    (lesson model-echoed-ids-get-shortened)."""
    menu = ("seed:python-canon:py_x", "seed:other:py_x", "n_1a2b", "n_3c4d")
    assert u.on_list(["seed:python-canon:py_x", "1a2b", "n_3c4d"], menu) == (["seed:python-canon:py_x", "n_1a2b", "n_3c4d"], [])
    assert u.on_list(["n_1a2b", "1a2b", "n_9z", "py_x"], menu) == (["n_1a2b"], ["n_9z", "py_x"])
    assert u.on_list(None, menu) == (None, []) and u.on_list([], menu) == ([], [])


def test_the_session_proposal_counts_lessons_checked_not_calls():
    """§4bt proposes relevant for the review after writing when it checks at most 40 lessons at the median.
    The pick's own call was counted as a lesson, so a median of exactly 40 proposed ten (the sweep before
    0.23.0, #585). The committed receipt's median, 19, is far from that line either way."""
    assert u.SESSION_MAX_MEDIAN_CHECKS == 40
    assert u.session_default(True, 40) == "relevant" and u.session_default(True, 40.5) == "ten"
    assert u.session_default(False, 10) == "ten" and u.session_default(True, None) == "ten"
