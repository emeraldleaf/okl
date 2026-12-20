"""REPORT §4bn's instrument: how it cuts the list into pages, which picks it keeps, and how it reads.

Reads only committed files and made-up rows: the rendered reviews are private and are not in CI (lesson
n_119528a07fa5). The list it cuts is rendered here by okl's own renderer, so the fixture has the shape
the run meets (lesson qz_fixtures).
"""
import importlib.util
import itertools
import json
import re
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


pp = _load("pick_pages")

from okl import core  # noqa: E402


def _section(lessons: int, governing: int) -> str:
    """The lessons part of `okl check --change` as okl renders it, for `lessons` made-up lessons."""
    ids = [f"seed:pack:k{i:02d}" if i % 3 == 0 else f"n_{i:02d}" for i in range(lessons)]
    text = core.render_review({"repo": "r", "files": ["a.py"], "base": "main", "merge_base": "abc1234",
                               "lessons": [{"id": i, "title": f"title of {i}", "fix": "do the thing"} for i in sorted(ids)],
                               "governing": sorted(ids)[:governing]})
    return text[text.index("### "):]


def test_every_line_of_the_list_lands_on_exactly_one_page_in_its_order():
    """The pages together are the list: no lesson twice, none dropped, none moved."""
    for lessons, governing in ((23, 3), (40, 0), (7, 7), (3, 1)):
        section = _section(lessons, governing)
        cut = pp.pages(section)
        assert len(cut) == pp.PAGES
        assert [i for page in cut for i in pp.ids_in(page)] == pp.ids_in(section)
        sizes = [len(pp.ids_in(page)) for page in cut]
        assert max(sizes) - min(sizes) <= 1 and sum(sizes) == lessons


def test_a_page_keeps_each_lines_heading_and_says_how_many_of_them_it_holds():
    """A line keeps the heading it stood under, and the heading's count is the page's share of the whole."""
    section = _section(23, 8)      # 6, 6, 6, 5: the eight governing lessons end on page two
    first, second, third, _ = pp.pages(section)
    assert first.splitlines()[0] == "### Lessons that govern a file this change touched (6 of 8 on this page): read each"
    assert second.splitlines()[0] == "### Lessons that govern a file this change touched (2 of 8 on this page): read each"
    assert "### Every other lesson in scope (4 of 15 on this page), one line each" in second.splitlines()
    assert third.splitlines()[0] == "### Every other lesson in scope (6 of 15 on this page), one line each"
    assert all(line in section.splitlines() for page in (first, second, third) for line in page.splitlines()
               if line.startswith("- ["))


def test_a_pick_is_kept_only_when_it_names_a_lesson_the_call_was_shown():
    """An id from another page, a made-up id and a repeat are dropped; a pick past the limit is cut."""
    shown = ["n_01", "n_02", "seed:pack:k03", "seed:other:k03x", "n_05", "n_06", "n_07"]
    assert pp.kept(["n_02", "n_99", "n_02", "`k03`", "[n_01]"], shown, 5) == ["n_02", "seed:pack:k03", "n_01"]
    assert pp.kept(["n_01", "n_02", "n_05", "n_06", "n_07"], shown, 3) == ["n_01", "n_02", "n_05"]
    assert pp.kept([], shown, 5) == []
    assert pp.kept(None, shown, 5) is None          # no pick at all is not an empty pick


def test_a_pick_that_names_no_lesson_it_was_shown_is_no_pick_and_an_empty_pick_is_an_answer():
    """Ids that all fail to resolve are a reply that cannot be read, not a page that chose none; an empty
    list is a choice, which a page prompt allows. Some names resolving keeps those."""
    shown = ["n_01", "seed:pack:k03"]
    assert pp.kept(["not-a-lesson-id"], shown, 5) is None
    assert pp.kept(["n_99", "", "`n_98`"], shown, 5) is None
    assert pp.kept([], shown, 5) == []
    assert pp.kept(["n_99", "k03"], shown, 5) == ["seed:pack:k03"]


def test_a_shortened_id_that_fits_two_lessons_is_not_guessed():
    """`seed:pack:key` echoed back as `key` counts only when one lesson ends with it."""
    assert pp.resolve("k03", ["seed:a:k03", "seed:b:k03"]) is None
    assert pp.resolve("k03", ["seed:a:k03", "n_k03"]) == "seed:a:k03"
    assert pp.resolve("", ["seed:a:k03"]) is None


def test_the_last_pick_reads_what_the_pages_picked_in_the_lists_order():
    """The candidates are the pages' picks in the list's order, and a page with no answer adds nothing."""
    section = _section(12, 2)
    ids = pp.ids_in(section)
    got = pp.candidates(section, [[ids[2], ids[0]], None, [ids[7]], []])
    assert got == [ids[0], ids[2], ids[7]]
    assert pp.ids_in(pp.lines_of(section, got)) == got


def test_the_prompts_differ_only_where_the_design_says(monkeypatch):
    """A page call gets the same change and step as the whole-list call, and its own page of the list. The change
    is fitted to one room for every variant: a page's shorter list would leave it more, and show it more of the
    change than the whole list (CodeRabbit, on the one-room change)."""
    section = _section(23, 3)
    monkeypatch.setattr(pp.lf, "lessons_section", lambda task: section)
    monkeypatch.setattr(pp.lf, "diff", lambda task, room=0: f"+ the change, fitted to {room}")
    whole = pp.prompt({"variant": "whole", "effort": "medium"}, {})
    high = pp.prompt({"variant": "whole-high", "effort": "high"}, {})
    page = pp.prompt({"variant": "page3", "effort": "medium", "page": 3}, {})
    final = pp.prompt({"variant": "final", "effort": "medium"}, {}, pp.ids_in(section)[:12])
    assert whole == high                                      # the effort arm changes the effort and nothing else
    assert pp.ids_in(whole) == pp.ids_in(section)
    assert pp.ids_in(page) == pp.ids_in(pp.pages(section)[2])
    assert pp.ids_in(final) == pp.ids_in(section)[:12]
    rooms = {int(re.search(r"\+ the change, fitted to (\d+)", text)[1]) for text in (whole, page, final)}
    assert len(rooms) == 1                                    # one change for every variant
    assert rooms.pop() <= pp.wi.room(pp.lf.PICK.format(diff="", step1=core.REVIEW_STEPS[0], n=pp.FINAL_N, lessons=section))
    for text in (whole, page, final):
        assert core.REVIEW_STEPS[0] in text
    assert "at most 5" in page and "page 3 of 4" in page and "exactly 10" in final and "exactly 10" in whole


def test_the_reading_is_the_one_the_section_fixed():
    """Supported needs the interval above zero and the gain at the bar; contradicted needs the bar ruled out."""
    assert pp.reading(0.16, 0.02, 0.30) == "supported"
    assert pp.reading(0.15, 0.001, 0.30) == "supported"
    assert pp.reading(0.12, 0.02, 0.25) == "inconclusive"     # a gain, under the bar
    assert pp.reading(0.16, 0.0, 0.30) == "inconclusive"      # the interval touches zero
    assert pp.reading(0.02, -0.07, 0.14) == "contradicted"
    assert pp.reading(0.02, -0.07, 0.15) == "inconclusive"
    assert pp.reading(None, None, None) == "no reading"


def test_a_missing_call_counts_against_the_claim():
    """A task whose last pick is missing is a miss for the pages; one whose control is missing is a reach."""
    right = {"t1": "a", "t2": "b", "t3": "c"}
    rows = [{"id": "t1", "variant": "final", "picked": ["a", "x"]}, {"id": "t2", "variant": "final", "picked": ["x"]},
            {"id": "t1", "variant": "whole", "picked": ["x"]}]
    ids = list(right)
    assert pp.reach(rows, "final", ids, right, 0.0) == {"t1": 1.0, "t2": 0.0, "t3": 0.0}
    assert pp.reach(rows, "whole", ids, right, 1.0) == {"t1": 0.0, "t2": 1.0, "t3": 1.0}
    assert pp.reach(rows, "whole", ids, right, None) == {"t1": 0.0}
    got = pp.contrast(pp.reach(rows, "final", ids, right, 0.0), pp.reach(rows, "whole", ids, right, 1.0), "seed")
    assert (got["tasks"], got["gained"], got["lost"]) == (3, 1, 2)


def test_the_plan_is_301_calls_in_a_fixed_order(monkeypatch):
    """43 tasks: the whole list twice, four pages and a last pick each; the same order on every run."""
    monkeypatch.setattr(pp.lf, "tasks", lambda: [{"id": f"t{i:02d}", "lesson": "x"} for i in range(1, 44)])
    first = pp.first_calls()
    assert len(first) == 43 * 6 and pp.planned() == 301
    assert first == pp.first_calls()
    assert {c["effort"] for c in first if c["variant"] != "whole-high"} == {"medium"}
    assert {c["effort"] for c in first if c["variant"] == "whole-high"} == {"high"}


def test_a_call_keeps_only_picks_from_what_it_was_shown_and_says_whether_the_right_lesson_was_there(monkeypatch, tmp_path):
    """A page call that names a lesson from another page does not get it; the row says what the call saw."""
    section = _section(23, 3)
    ids = pp.ids_in(section)
    on_two, elsewhere = pp.ids_in(pp.pages(section)[1]), pp.ids_in(pp.pages(section)[3])
    asked = {}

    def ask(argv, text, *, model, effort, timeout, cwd):
        asked.update(effort=effort, cwd=cwd, argv=argv)
        reply = "thinking\n" + json.dumps({"picked": [elsewhere[0], on_two[1]]})
        return {"result": reply, "models": ["m"], "cost_usd": 0.5}

    monkeypatch.setattr(pp.lf, "lessons_section", lambda task: section)
    monkeypatch.setattr(pp.lf, "diff", lambda task, room=0: "+ the change")
    monkeypatch.setattr(pp.lf, "seen", lambda task, room=0: {"left_out": ["docs/a.md"], "defect_whole": True})
    monkeypatch.setattr(pp.sb, "ask", ask)
    monkeypatch.setattr(pp.run_guard, "commit", lambda: "abc1234")
    row = pp.one({"id": "t1", "variant": "page2", "effort": "medium", "page": 2}, {"id": "t1", "lesson": on_two[1]}, tmp_path)
    assert (row["input"], row["left_out"], row["defect_whole"]) == (pp.wi.VERSION, ["docs/a.md"], True)
    assert row["picked"] == [on_two[1]] and row["shown"] == len(on_two) and row["right_shown"] is True
    assert (row["okl_commit"], row["usd"], asked["effort"], asked["cwd"]) == ("abc1234", 0.5, "medium", tmp_path)
    assert "sonnet" in asked["argv"] and "{model}" not in asked["argv"]
    high = pp.one({"id": "t1", "variant": "whole-high", "effort": "high"}, {"id": "t1", "lesson": ids[0]}, tmp_path)
    assert asked["effort"] == "high" and high["picked"] == [elsewhere[0], on_two[1]] and high["shown"] == 23
    last = pp.one({"id": "t1", "variant": "final", "effort": "medium"}, {"id": "t1", "lesson": ids[0]}, tmp_path, [on_two[1], ids[0]])
    assert last["picked"] == [on_two[1]] and last["right_shown"] is True and last["shown"] == 2


def test_the_figures_beside_the_reading_count_what_they_say():
    """Per page, how often the right lesson was kept; and across three whole-list picks, how many tasks
    were found every time, sometimes, and never, with what the pages added to the never."""
    right = {"t1": "a", "t2": "b", "t3": "c", "t4": "d"}
    def row(i, variant, picked, shown=False, raw=None):
        return {"id": i, "variant": variant, "picked": picked, "right_shown": shown, "raw": raw if raw is not None else picked}
    rows = []
    for i, whole, high, final in (("t1", ["a"], ["a"], ["a"]), ("t2", [], ["b"], []), ("t3", [], [], ["c"]), ("t4", [], [], [])):
        rows += [row(i, "whole", whole), row(i, "whole-high", high), row(i, "final", final)]
    rows += [row("t1", "page1", ["a", "x", "y", "z", "w"], shown=True), row("t2", "page1", [], shown=True),
             row("t3", "page2", ["c"], shown=True, raw=["c", "made-up"]), row("t4", "page2", ["q"], shown=True),
             row("t4", "page1", ["r"], shown=False)]
    got = pp.beside(rows, list(right), right, {"t1": True, "t2": False, "t3": False, "t4": False})
    assert got["right_lesson_kept_by_its_page"] == {"1": {"kept": 1, "of": 2}, "2": {"kept": 1, "of": 2}}
    assert got["picks_a_page"] == {"calls": 5, "mean": 1.6, "picked_five": 1, "picked_none": 1}
    assert got["ids_written_and_not_kept"] == 1
    assert got["tasks_that_differ"] == {"high_and_medium": 1, "pages_and_whole": 1}
    whole = got["whole_list_picks"]
    assert (whole["right_lesson_in_all_three"], whole["in_one_or_two"], whole["in_none"]) == (1, 1, 2)
    assert (whole["of_those_in_none_found_by_the_pages"], whole["found_by_no_arm"]) == (1, ["t4"])


def _a_run(monkeypatch, tmp_path, answers):
    """One made-up task whose calls answer as `answers(variant)` says: a list of ids, or None for no pick."""
    section = _section(40, 2)
    ids = pp.ids_in(section)
    asked = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        variant = next(v for v, body in bodies.items() if body == text)
        asked.append(variant)
        got = answers(variant, ids)
        return {"result": "no json here" if got is None else json.dumps({"picked": got}), "models": ["m"], "cost_usd": 0.0}

    task = {"id": "t1", "lesson": ids[0]}
    monkeypatch.setattr(pp, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(pp.g, "built_as_recorded", lambda: [])
    monkeypatch.setattr(pp.lf, "tasks", lambda: [task])
    monkeypatch.setattr(pp.lf, "lessons_section", lambda t: section)
    monkeypatch.setattr(pp.lf, "diff", lambda t, room=0: "+ the change")
    monkeypatch.setattr(pp.lf, "seen", lambda t, room=0: {"left_out": [], "defect_whole": True})
    monkeypatch.setattr(pp.sb, "ask", ask)
    monkeypatch.setattr(pp.run_guard, "commit", lambda: "abc1234")
    monkeypatch.setattr(pp, "WORKERS", 1)
    bodies = {c["variant"]: pp.prompt(c, task) for c in pp.first_calls() if c["variant"] != "whole-high"}
    bodies["whole"] = pp.prompt({"variant": "whole", "effort": "medium"}, task)     # whole-high sends the same text
    return ids, asked, bodies


def test_an_unanswered_page_gets_one_more_try_and_then_counts_as_no_pick(monkeypatch, tmp_path):
    """A page with no pick it can read is run once more, and no more; only then is the last pick made, from
    the other pages, and a later run changes nothing."""
    def answers(variant, ids):
        # ids[:4] stand on page one; another page naming them names nothing it was shown, which is no pick
        return None if variant == "page2" else ids[:4] if variant == "page1" else [] if variant.startswith("page") else ids[:10]
    ids, asked, _ = _a_run(monkeypatch, tmp_path, answers)
    assert pp.run(None) == 0
    assert asked.count("page2") == 1 and not any(r["variant"] == "final" for r in pp.read_rows())
    assert pp.tries_used() == {("t1", "page2"): 1}
    assert pp.run(None) == 0
    assert asked.count("page2") == 2 and pp.tries_used() == {("t1", "page2"): 2}
    final = [r for r in pp.read_rows() if r["variant"] == "final"]
    assert len(final) == 1 and final[0]["no_call"] and final[0]["picked"] == ids[:4]     # page one's four; ten or fewer
    before = (tmp_path / "rows.jsonl").read_text()
    assert pp.run(None) == 0
    assert asked.count("page2") == 2 and (tmp_path / "rows.jsonl").read_text() == before


def test_a_page_that_answers_on_its_second_try_is_in_the_last_pick(monkeypatch, tmp_path):
    """The last pick waits for the retry: it is made once, with the late page's picks among its candidates."""
    seen = []

    def answers(variant, ids):
        seen.append(variant)
        if variant == "page3":
            return None if seen.count("page3") == 1 else [pp.ids_in(pp.pages(_section(40, 2))[2])[0]]
        return ids[:2] if variant == "page1" else [] if variant.startswith("page") else ids[:10]
    ids, asked, _ = _a_run(monkeypatch, tmp_path, answers)
    assert pp.run(None) == 0 and not any(r["variant"] == "final" for r in pp.read_rows())
    assert pp.run(None) == 0
    final = [r for r in pp.read_rows() if r["variant"] == "final"]
    late = pp.ids_in(pp.pages(_section(40, 2))[2])[0]
    assert len(final) == 1 and final[0]["picked"] == [*ids[:2], late]


def test_three_unanswered_calls_in_a_row_stop_the_run_and_use_no_try(monkeypatch, tmp_path):
    """A usage limit looks like three calls in a row with no answer: the run stops, and none of them is
    held against its call."""
    ids, asked, _ = _a_run(monkeypatch, tmp_path, lambda variant, ids: None)
    assert pp.run(None) == 2
    assert pp.tries_used() == {} and pp.read_rows() == []
    assert len(pp._lines()) == 3 and all(r.get("stopped") and not r.get("unanswered") for r in pp._lines())


def test_a_stop_keeps_the_answers_of_calls_it_could_not_cancel_and_what_the_stopped_ones_cost(monkeypatch, tmp_path):
    """A page call already running when the third unreadable reply stops the batch still answers, and the
    pool waits for it on the way out: before the CodeRabbit sweep before 0.21.0 its answer was never
    written and the next run paid for the page again. A call caught in the stop is kept apart from a try
    used, with what it cost."""
    _a_run(monkeypatch, tmp_path, lambda variant, ids: None)
    monkeypatch.setattr(pp, "WORKERS", 3)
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
        reply = json.dumps({"picked": pp.ids_in(text)[:1]}) if n == 1 else "no json here"
        return {"result": reply, "models": ["m"], "cost_usd": 0.1}

    monkeypatch.setattr(pp, "print", say, raising=False)
    monkeypatch.setattr(pp.sb, "ask", ask)
    assert pp.run(None) == 2
    lines = pp._lines()
    assert len(pp.read_rows()) == 1 and pp.tries_used() == {}                     # the held call's answer, kept
    assert sum(bool(r.get("stopped")) for r in lines) == len(started) - 1 >= 3
    assert round(sum(r.get("usd") or 0.0 for r in lines), 2) == round(0.1 * len(started), 2)


def test_a_page_whose_every_pick_names_no_lesson_it_was_shown_uses_a_try_and_runs_again(monkeypatch, tmp_path):
    """{"picked": ["not-a-lesson-id"]} kept nothing and was read as a page that chose none, so the task
    recorded a miss with no retry (the CodeRabbit sweep before 0.21.0). It is no pick, and uses a try;
    a page that answers an empty list chose none, which its prompt allows, and that is its answer."""
    def answers(variant, ids):
        return ["not-a-lesson-id"] if variant == "page2" else [] if variant.startswith("page") else ids[:10]
    ids, asked, _ = _a_run(monkeypatch, tmp_path, answers)
    assert pp.run(None) == 0 and pp.tries_used() == {("t1", "page2"): 1}
    assert {r["variant"]: r["picked"] for r in pp.read_rows() if r["variant"].startswith("page")} == \
        {"page1": [], "page3": [], "page4": []}
    assert pp.run(None) == 0 and asked.count("page2") == 2 and pp.tries_used() == {("t1", "page2"): 2}


def test_the_score_costs_every_call_the_ones_with_no_pick_too(monkeypatch, tmp_path, capsys):
    """The review of the follow-ups to #555: a try used and a call caught in a stop keep what they cost, and the
    score summed the answered rows alone. An answer at 0.1, a try used at 0.2 and a stopped call at 0.3 cost 0.6."""
    task = {"id": "t1", "lesson": "n_01"}
    rows = [{"id": "t1", "variant": "whole", "effort": "medium", "okl_commit": "abc1234", "models": ["m"], "raw": ["n_01"],
             "picked": ["n_01"], "exact": True, "right_shown": True, "shown": 40, "usd": 0.1, "error": None, "ok": True},
            {"id": "t1", "variant": "page1", "effort": "medium", "usd": 0.2, "error": None, "unanswered": True},
            {"id": "t1", "variant": "page2", "effort": "medium", "usd": 0.3, "error": None, "stopped": True}]
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(pp, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(pp.lf, "tasks", lambda: [task])
    monkeypatch.setattr(pp, "earlier_ten", dict)
    monkeypatch.setattr(pp.g, "inputs", dict)
    monkeypatch.setattr(pp.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    assert pp.score(False) == 2                                                 # one arm of three answered
    assert json.loads(capsys.readouterr().out)["api_priced_usd"] == 0.6


def test_a_row_written_before_a_reply_naming_nothing_shown_was_no_pick_is_read_as_a_try_used(monkeypatch, tmp_path):
    """A reply naming ids, none of them a lesson the call was shown, became no pick, but a row an earlier run
    wrote for one held its ids and kept none, and a resume took it as answered (CodeRabbit's review of #558). It
    is read as a try used now; an empty reply, a choice of none, stays an answer, and the last pick made with no
    call is no try used. It waits for page one's one more try (the CodeRabbit sweep before 0.22.0)."""
    rows = [{"id": "t1", "variant": "page1", "raw": ["not-a-lesson-id"], "picked": [], "usd": 0.2, "error": None},
            {"id": "t1", "variant": "page2", "raw": [], "picked": [], "usd": 0.1, "error": None},
            {"id": "t1", "variant": "final", "raw": None, "picked": [], "usd": 0.0, "error": None, "no_call": True}]
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(pp, "OUT", tmp_path / "rows.jsonl")
    assert [r["variant"] for r in pp.read_rows()] == ["page2"]
    assert pp.tries_used() == {("t1", "page1"): 1}


def _saved(tmp_path, rows):
    """Rows an earlier run wrote, in the order it wrote them."""
    (tmp_path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _row(variant, picked, raw=None, **more):
    return {"id": "t1", "variant": variant, "effort": "medium", "raw": picked if raw is None else raw, "picked": picked,
            "ok": True, "error": None, "usd": 0.1, "input": pp.wi.VERSION, **more}


def _legacy_page_one():
    """A page one that named no lesson it was shown, written as an answer by a run before 0.21.0."""
    return _row("page1", [], raw=["not-a-lesson-id"], page=1)


def test_a_row_read_as_a_try_used_gets_its_one_more_try_from_the_shared_runner(monkeypatch, tmp_path):
    """This script read such a row as a try used and sent its call on, but the shared runner still read the row
    as an answer and dropped the call: no run gave the page its one more try, and the task's last pick waited
    for good (the CodeRabbit sweep before 0.22.0). Both read it the same way now."""
    def answers(variant, ids):
        return ids[:2] if variant == "page1" else [] if variant.startswith("page") else ids[:10]
    ids, asked, _ = _a_run(monkeypatch, tmp_path, answers)
    _saved(tmp_path, [_legacy_page_one()])
    assert pp.run(None) == 0 and asked.count("page1") == 1
    assert [r["picked"] for r in pp.read_rows() if r["variant"] == "final"] == [ids[:2]]
    assert pp.run(None) == 0 and asked.count("page1") == 1


def test_a_last_pick_made_from_a_page_read_now_as_a_try_used_waits_for_it_and_is_made_again(monkeypatch, tmp_path):
    """A last pick made when such a page was read as choosing none was counted as made while the page had a
    try left, and stayed when the try picked lessons it never saw (the CodeRabbit sweep before 0.22.0). It
    counts only once its pages are settled and picked what they had when it was made."""
    def answers(variant, ids):
        return ids[:2] if variant == "page1" else []
    ids, asked, _ = _a_run(monkeypatch, tmp_path, answers)
    old_final = pp.skipped_final({"id": "t1", "lesson": ids[0]}, [])
    _saved(tmp_path, [_row("whole", ids[:10]), _row("whole-high", ids[:10]), _legacy_page_one(),
                      *[_row(f"page{p}", [], page=p) for p in (2, 3, 4)], old_final])
    assert old_final["picked"] == [] and not any(r["variant"] == "final" for r in pp.read_rows())
    assert pp.run(None) == 0 and asked == ["page1"]
    assert [r["picked"] for r in pp.read_rows() if r["variant"] == "final"] == [ids[:2]]


def test_a_last_pick_whose_pages_picked_nothing_new_stands(monkeypatch, tmp_path):
    """When the page's one more try picks nothing, or the row was already its second try, the last pick was
    made from what the pages picked, and it is kept: no call and no second last pick."""
    for before, retry in (([], []), ([], None), ([_row("page1", None, unanswered=True)], None)):
        ids, asked, _ = _a_run(monkeypatch, tmp_path, lambda variant, ids, retry=retry: retry)
        final = pp.skipped_final({"id": "t1", "lesson": ids[0]}, [])
        _saved(tmp_path, [_row("whole", ids[:10]), _row("whole-high", ids[:10]), *before, _legacy_page_one(),
                          *[_row(f"page{p}", [], page=p) for p in (2, 3, 4)], final])
        assert pp.run(None) == 0 and asked == ([] if before else ["page1"])
        assert [r for r in pp.read_rows() if r["variant"] == "final"] == [final]
        assert sum(r["variant"] == "final" for r in pp._lines()) == 1
