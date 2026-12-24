"""#413's second stage, its first part (REPORT §4cb): the pick's prompt and answers, the lessons each change is shown,
reach, the search's store, and what is refused. Reads only committed code and made-up values: the rows are private
and not in CI (lesson n_119528a07fa5)."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "evals"), str(REPO / "src")]
import public_repeats_review as r  # noqa: E402

from okl import core  # noqa: E402


def _c(url, pr, at, created, commit="c1"):
    return {"url": url, "pr": pr, "at": at, "pr_created": created, "commit": commit, "base": "b", "path": "x.py"}


@pytest.fixture
def kept():
    """One repository: two lessons before PR 9 on other PRs, one on PR 9 itself, one after PR 9 was created, and PR 9's
    later comment, which the judge paired with the second lesson (itself a repeat of the first)."""
    cs = [_c("u/a", 1, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
          _c("u/b", 2, "2026-02-01T00:00:00Z", "2026-02-01T00:00:00Z"),
          _c("u/same", 9, "2026-07-02T00:00:00Z", "2026-07-01T00:00:00Z"),
          _c("u/after", 3, "2026-07-03T00:00:00Z", "2026-07-03T00:00:00Z"),
          _c("u/later", 9, "2026-07-02T01:00:00Z", "2026-07-01T00:00:00Z")]
    lines = {"o/n": {c["url"]: f"line of {c['url']}" for c in cs}}
    accepted = [{"repo": "o/n", "later": "u/b", "earlier": "u/a", "lesson": "u/a", "later_at": "2026-02-01T00:00:00Z"},
                {"repo": "o/n", "later": "u/later", "earlier": "u/b", "lesson": "u/a",
                 "later_at": "2026-07-02T01:00:00Z"}]
    return {"o/n": cs}, lines, accepted


def test_the_review_runs_on_sonnet_named_exactly_and_never_on_the_model_that_labelled_its_pairs(monkeypatch):
    """An alias can name a newer model between two sittings (§4ca's independent read), and the judge must not grade its
    own model (qz_judge_self)."""
    assert r.MODEL == "claude-sonnet-5-5" and r.MODEL not in (r.pp.FILTER_MODEL, r.pp.JUDGE_MODEL)
    monkeypatch.setattr(r.run_guard, "commit", lambda: "abc1234")
    call = {"repo": "o/n", "pr": 9, "commit": "c1"}
    assert r.blocked([call], {r.ident(call): "x"}) is None
    monkeypatch.setattr(r, "MODEL", r.pp.JUDGE_MODEL)
    assert "qz_judge_self" in r.blocked([call], {r.ident(call): "x"})


@pytest.mark.parametrize("commit", ["abc1234+dirty", None])
def test_nothing_is_sent_from_uncommitted_or_unnamed_code(monkeypatch, commit):
    """A row must say what code it ran, and the score counts no answer from uncommitted code."""
    monkeypatch.setattr(r.run_guard, "commit", lambda: commit)
    call = {"repo": "o/n", "pr": 9, "commit": "c1"}
    assert r.blocked([call], {r.ident(call): "x"})


def test_a_lesson_id_is_okls_form_and_the_same_on_every_run():
    """An id in okl's form, made from the comment's link, so a rerun names each lesson the same."""
    assert re.fullmatch(r"n_[0-9a-f]{12}", r.lesson_id("u/a")) and r.lesson_id("u/a") == r.lesson_id("u/a")
    assert r.lesson_id("u/a") != r.lesson_id("u/b")


def test_a_change_is_shown_only_lessons_left_before_its_pr_on_another_pr(kept):
    """What it lists is what a store dated to the PR's creation would hold (#413's dating), the PR's own comments
    left out."""
    by, lines, accepted = kept
    (u,) = r.units(by, lines, r.pp.capped(accepted)[1:])
    assert sorted(u["listed"]) == ["u/a", "u/b"]
    assert u["first"] == "2026-07-02T00:00:00Z" and [p["later"] for p in u["pairs"]] == ["u/later"]


def test_the_list_order_is_drawn_from_the_commit_not_the_date(kept):
    """Position on the list must not say how recent a lesson is: the order is seeded by the change's commit."""
    by, lines, accepted = kept
    many = [_c(f"u/{i:03}", 100 + i, f"2026-03-{1 + i % 28:02}T00:00:00Z", "2026-03-01T00:00:00Z") for i in range(40)]
    by = {"o/n": [*many, *by["o/n"]]}
    lines = {"o/n": {c["url"]: "x" for c in by["o/n"]}}
    later = r.pp.capped(accepted)[1:]
    (u,) = r.units(by, lines, later)
    assert r.units(by, lines, later)[0]["listed"] == u["listed"]
    assert u["listed"] != sorted(u["listed"], key=lambda x: next(c["at"] for c in by["o/n"] if c["url"] == x))


def test_two_pull_requests_at_one_commit_are_refused_not_read_as_one_diff(kept):
    """change_file keeps a change by repository and commit, so two pull requests whose change is one commit, each on its
    own base, would read one diff (review on #636)."""
    by, lines, accepted = kept
    twin = _c("u/twin", 11, "2026-07-02T02:00:00Z", "2026-07-01T00:00:00Z")   # PR 11, at PR 9's commit c1
    by = {"o/n": [*by["o/n"], twin]}
    lines = {"o/n": {**lines["o/n"], "u/twin": "line of u/twin"}}
    later = [*r.pp.capped(accepted)[1:], {"repo": "o/n", "later": "u/twin", "lesson": "u/a"}]
    with pytest.raises(r.RefusedError, match="more than one pull request"):
        r.units(by, lines, later)


def test_a_search_made_from_another_lesson_text_is_not_read_as_this_ones(kept):
    """The store the search reads holds each listed lesson's text: hashing the links alone let a search made from
    other texts stand (review on #636)."""
    by, lines, accepted = kept
    (u,) = r.units(by, lines, r.pp.capped(accepted)[1:])
    before = r.search_inputs(u, "words", lines)
    assert r.search_inputs(u, "words", lines) == before
    edited = {"o/n": {**lines["o/n"], "u/a": "another text for u/a"}}
    assert r.search_inputs(u, "words", edited) != before
    assert r.search_inputs(u, "other words", lines) != before


def test_the_registered_pick_is_still_todays_default():
    """§4cb measures today's default pick, written out so a later default cannot change the registered run: when the
    default moves, this fails, and §4cb is rerun or no longer called today's (the lesson review on #636)."""
    assert r.PICK == core.REVIEW_PICK_DEFAULT


def test_the_pick_prompt_asks_todays_default_pick_and_holds_the_change_and_every_lesson(kept):
    """§4bt's words with core.pick_step("relevant"), the change, and every lesson's line in okl's format."""
    by, lines, accepted = kept
    (u,) = r.units(by, lines, r.pp.capped(accepted)[1:])
    text, left = r.pick_prompt(u, lines, "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n")
    assert core.pick_step("relevant") in text and core.REVIEW_STEPS[0] in text and left == []
    assert "### Every lesson in scope (2), one line each" in text
    assert all(f"- [{r.lesson_id(x)}] {lines['o/n'][x]}" in text for x in u["listed"])
    assert "+b" in text


def test_a_pick_keeps_listed_ids_once_and_names_any_that_fit_none():
    """An id named twice counts once; one on no list is named and left out, never guessed."""
    menu = (r.lesson_id("u/a"), r.lesson_id("u/b"))
    reply = "thinking...\n" + json.dumps({"picked": [menu[1], menu[1], "n_000000000000"]})
    assert r.read_pick(reply, menu) == ([menu[1]], ["n_000000000000"])
    assert r.read_pick("no json here", menu) == (None, [])


def test_reach_counts_another_comment_of_the_same_point_and_reads_the_search_at_the_picks_size(kept):
    """The pick named u/b, which the judge tied to lesson u/a: the pair is reached. The search put the point fourth, so
    it reaches at the pick's size only when the pick named four or more."""
    by, lines, accepted = kept
    (u,) = r.units(by, lines, r.pp.capped(accepted)[1:])
    a, b = r.lesson_id("u/a"), r.lesson_id("u/b")
    others = [f"n_{i:012x}" for i in range(3)]
    found = {"|".join(map(str, r.key_of(u))): {"fused": [*others, b], "full_text": []}}
    (row,) = r.reach_rows([u], {r.key_of(u): {"picked": [b]}}, found, accepted)
    assert row["pick"] and not row["fused@matched"] and row["fused@5"] and not row["full_text@10"]
    (row,) = r.reach_rows([u], {r.key_of(u): {"picked": [b, *others]}}, found, accepted)
    assert row["fused@matched"] and row["set_size"] == 4
    (row,) = r.reach_rows([u], {r.key_of(u): {"picked": [a]}}, found, accepted)
    assert row["pick"] and row["lesson"] == "u/a"
    (row,) = r.reach_rows([u], {r.key_of(u): {"picked": []}}, found, accepted)
    assert not row["pick"] and not row["fused@matched"]
    twice = {**u, "pairs": u["pairs"] * 2}       # two later comments on one change making one lesson's point
    assert len(r.reach_rows([twice], {r.key_of(u): {"picked": [b]}}, found, accepted)) == 1


def test_todays_briefing_is_counted_beside_the_pick_on_the_same_rows_and_says_when_it_is_not_usable(kept):
    """§4cb's amendment: shown in full, named at all, and either arm, on the rows the briefing ran on; descriptive,
    with its own usability, which a missed warm model, a change not briefed, or a stale briefing takes away."""
    by, lines, accepted = kept
    (u,) = r.units(by, lines, r.pp.capped(accepted)[1:])
    key = "|".join(map(str, r.key_of(u)))
    a, b = r.lesson_id("u/a"), r.lesson_id("u/b")
    found = {key: {"fused": [], "full_text": []}}
    briefed = {"okl_commit": "abc", "okl_commit_at_end": "abc", "model": "m", "warm_missed": [], "warm_fallback": [],
               "warm_retries": 0, "units": {key: {"answered": True, "warm": True, "full": [], "named": [b],
                                                  "inputs_sha256": "x", "okl_commit": "abc"}}}
    (row,) = r.reach_rows([u], {r.key_of(u): {"picked": [a]}}, found, accepted, briefed["units"])
    assert row["pick"] and not row["briefing_full"] and row["briefing_named"]
    (bare,) = r.reach_rows([u], {r.key_of(u): {"picked": [a]}}, found, accepted)
    assert "briefing_full" not in bare
    got = r.briefing_of([row], briefed, {key}, [])
    assert got["usable"] and got["all"]["briefing_named"]["reached"] == 1 and got["all"]["briefing_full"]["reached"] == 0
    assert got["all"]["pick_or_briefing_named"]["reached"] == 1 and got["shown_in_full"]["max"] == 0
    assert got["warm_missed_some_pieces"] == 0
    # Either arm: the briefing alone reaches a row the pick missed.
    assert r.briefing_of([{**row, "pick": False}], briefed, {key}, [])["all"]["pick_or_briefing_named"]["reached"] == 1
    partly = {**briefed, "units": {key: {**briefed["units"][key], "warm_unavailable": "for 1 of the 2 pieces: ..."}}}
    assert r.briefing_of([row], partly, {key}, [])["warm_missed_some_pieces"] == 1
    # The code a change ran: each `okl check` loads it as the checkout holds it then (harness-reads-a-moving-working-tree).
    moved = {**briefed, "units": {key: {**briefed["units"][key], "okl_commit": "def"}}}
    for broken in ({**briefed, "warm_missed": ["store-1.db: 40 characters"]}, {**briefed, "units": {}},
                   {**briefed, "okl_commit": "abc-dirty"}, moved, {**briefed, "okl_commit_at_end": "def"}):
        assert not r.briefing_of([row], broken, {key}, [])["usable"]
    assert not r.briefing_of([row], briefed, {key}, [key])["usable"]     # it read other words or another list


class StoppedError(Exception):
    """A run stopped partway. Not KeyboardInterrupt: one a test does not catch would end the whole suite."""


def _briefing_of_four(tmp_path, monkeypatch, answer):
    """briefing() over four changes of one repository, everything but its own loop stubbed: `answer(n, rr)` is the nth
    `okl check` of the test, over every start. Returns the changes asked, in order."""
    import realwork_reach as rr

    from okl import warm
    us = [{"repo": "o/n", "pr": i, "commit": f"c{i}", "listed": ["u/a"], "pairs": []} for i in range(4)]
    for name, value in {"REPO": tmp_path, "BRIEFING_OUT": tmp_path / "b.json", "REPOS": ("o/n",),
                        "stage_a": lambda: ({"o/n": {"u/a": "a line"}}, (), ()), "fetched_words": dict,
                        "units": lambda *a: us, "left_out": lambda *a: None,
                        "words_of": lambda f, u: {"title": "t", "body": "b"},
                        "repo_store": lambda *a, **k: tmp_path / "s.db"}.items():
        monkeypatch.setattr(r, name, value)
    for k in r.BRIEFING_SETTINGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(r.pp, "kept", lambda repo: [])
    monkeypatch.setattr(warm, "ping", lambda timeout: {"pid": 1})
    monkeypatch.setattr(r.run_guard, "commit", lambda: "abc")

    def cut(task, room, snapshot):
        db = Path(room) / f"{task['pr']}.db"
        db.write_text("")
        return db
    monkeypatch.setattr(rr, "store_as_of", cut)
    asked = []

    def check(db, *args, cwd):
        asked.append(db.stem)
        return answer(len(asked), rr)
    monkeypatch.setattr(rr, "okl_check", check)
    return asked


def test_a_briefing_run_goes_on_where_it_stopped_and_keeps_what_its_model_missed(tmp_path, monkeypatch, capsys):
    """Each start asked every change again and wrote over the file, so a run whose warm model missed, started again
    until it did not, left no record of the miss, and the four tries held for a start, not the run (#559)."""
    def answer(n, rr):
        if n == 1:
            rr.WARM_MISSED.append("0-c0.db: 3 characters")
            return {"warm": False}
        if n == 2:
            return {}                    # no answer: asked again
        if n == 4:
            raise StoppedError      # the run is stopped here
        return {"warm": True}
    asked = _briefing_of_four(tmp_path, monkeypatch, answer)
    with pytest.raises(StoppedError):
        r.briefing()
    assert r.briefing() == 0
    assert asked == ["0-c0", "1-c1", "2-c2", "3-c3", "1-c1", "3-c3"]   # not the one the model missed, nor the answered
    done = json.loads((tmp_path / "b.json").read_text())
    assert done["warm_missed"] == ["0-c0.db: 3 characters"] and len(done["units"]) == 4
    assert "2 of 4 changes already briefed at abc" in capsys.readouterr().out
    before = (tmp_path / "b.json").read_text()
    assert r.briefing() == 0 and len(asked) == 6 and (tmp_path / "b.json").read_text() == before

    # A run at another commit is another run: the earlier one is kept beside it, and named with what it missed.
    monkeypatch.setattr(r.run_guard, "commit", lambda: "def")
    assert r.briefing() == 0 and len(asked) == 10
    new = json.loads((tmp_path / "b.json").read_text())
    assert new["okl_commit"] == "def" and new["warm_missed"] == []
    assert new["earlier"] == [{"file": "b.abc.1.json", "okl_commit": "abc", "changes": 4, "warm_missed": 1}]
    assert (tmp_path / "b.abc.1.json").read_text() == before
    assert r.briefing_of([], new, set(), [])["earlier_runs"] == new["earlier"]


def test_a_run_stopped_before_its_first_answer_still_names_the_earlier_one(tmp_path, monkeypatch):
    """The earlier run was moved aside and the new one written only at its first answer: stopped between the two,
    the next start found no file and named no earlier run."""
    asked = _briefing_of_four(tmp_path, monkeypatch, lambda n, rr: {"warm": True})
    assert r.briefing() == 0
    monkeypatch.setattr(r.run_guard, "commit", lambda: "def")

    def stopped(*a, **k):
        raise StoppedError
    with monkeypatch.context() as m:
        m.setattr(r, "repo_store", stopped)
        with pytest.raises(StoppedError):
            r.briefing()
    assert len(asked) == 4 and r.briefing() == 0
    new = json.loads((tmp_path / "b.json").read_text())
    assert [e["file"] for e in new["earlier"]] == ["b.abc.1.json"] and len(new["units"]) == 4


def test_a_change_is_asked_at_most_its_tries_over_every_start_of_a_run(tmp_path, monkeypatch, capsys):
    """An ask counts when it is made: one that got no answer, or that a stop cut short, was asked again at every
    start, so starting again bought tries the plan does not give (prereg-rule-held-by-the-script)."""
    def answer(n, rr):
        if len(asked) and asked[-1] == "1-c1":
            return {}
        if asked[-1] == "2-c2":
            raise StoppedError
        return {"warm": True}
    asked = _briefing_of_four(tmp_path, monkeypatch, answer)
    for _ in range(2):
        with pytest.raises(StoppedError):
            r.briefing()
    assert r.briefing() == 0 and r.briefing() == 0
    assert (asked.count("1-c1"), asked.count("2-c2"), asked.count("3-c3")) == (r.TRIES, r.TRIES, 1)
    said = capsys.readouterr().out
    assert f"no answer after {r.TRIES} asks" in said and "briefed 2 of 4 changes" in said
    done = json.loads((tmp_path / "b.json").read_text())
    got = r.briefing_of([], done, {f"o/n|{i}|c{i}" for i in range(4)}, [])
    assert not got["usable"] and got["asked_again"] == 2


@pytest.mark.parametrize("first, second, missed", [(3, 1, True), (2, 1, False)])
def test_the_warm_models_tries_are_added_up_over_a_changes_asks(tmp_path, monkeypatch, first, second, missed):
    """okl_check gives the warm model four tries and records a miss only when it returns, so a run stopped after three
    misses and started again gave it four more, and named no miss (the lesson review of #642)."""
    def answer(n, rr):
        rr.WARM_RETRIES.extend(["0-c0.db"] * {1: first, 2: second}.get(n, 0))
        if n == 1:
            raise StoppedError
        return {"warm": True}
    _briefing_of_four(tmp_path, monkeypatch, answer)
    with pytest.raises(StoppedError):
        r.briefing()
    assert r.briefing() == 0
    done = json.loads((tmp_path / "b.json").read_text())
    assert bool(done["warm_missed"]) is missed
    assert r.briefing_of([], done, {f"o/n|{i}|c{i}" for i in range(4)}, [])["usable"] is not missed


def test_an_answer_from_other_code_is_not_made_usable_by_starting_again(tmp_path, monkeypatch):
    """The commit was read before each `okl check` only: a switch during one left its answer named as the run's, and
    a start after switching back called the run usable (harness-reads-a-moving-working-tree)."""
    head = ["abc"]

    def answer(n, rr):
        if n == 2:
            head[0] = "def"
        return {"warm": True}
    asked = _briefing_of_four(tmp_path, monkeypatch, answer)
    monkeypatch.setattr(r.run_guard, "commit", lambda: head[0])
    assert r.briefing() == 0
    runs = {f"o/n|{i}|c{i}" for i in range(4)}
    first = json.loads((tmp_path / "b.json").read_text())
    assert first["units"]["o/n|1|c1"]["okl_commit"] == "abc to def"
    assert not r.briefing_of([], first, runs, [])["usable"]
    head[0] = "abc"
    assert r.briefing() == 0 and asked[4:] == ["1-c1", "2-c2", "3-c3"]     # every one not wholly at the run's commit
    done = json.loads((tmp_path / "b.json").read_text())
    assert {u["okl_commit"] for u in done["units"].values()} == {"abc"}
    assert r.briefing_of([], done, runs, [])["usable"]


def test_a_run_that_goes_on_has_not_ended(tmp_path, monkeypatch):
    """Stopped after going on, it kept the commit an earlier start ended at, as though it had finished."""
    def answer(n, rr):
        if n == 1:
            return {}
        if n == 5:
            raise StoppedError
        return {"warm": True}
    _briefing_of_four(tmp_path, monkeypatch, answer)
    assert r.briefing() == 0 and "okl_commit_at_end" in json.loads((tmp_path / "b.json").read_text())
    with pytest.raises(StoppedError):
        r.briefing()
    assert "okl_commit_at_end" not in json.loads((tmp_path / "b.json").read_text())


def test_a_change_whose_words_moved_since_is_briefed_again(tmp_path, monkeypatch):
    """The score reads no briefing made from other words, so a resumed run asks for that change again."""
    asked = _briefing_of_four(tmp_path, monkeypatch, lambda n, rr: {"warm": True})
    assert r.briefing() == 0
    monkeypatch.setattr(r, "words_of", lambda f, u: {"title": "t", "body": "edited" if u["pr"] == 2 else "b"})
    assert r.briefing() == 0 and asked[4:] == ["2-c2"]


def test_the_briefing_refuses_a_setting_that_would_brief_otherwise_than_today(monkeypatch, capsys):
    """Each `okl check` reads the environment: a hybrid or rerank arm, another decision, no standing lessons or a
    service would not be how okl briefs a prompt today."""
    monkeypatch.setattr(r.run_guard, "commit", lambda: "abc")
    for k in r.BRIEFING_SETTINGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OKL_HYBRID", "1")
    assert r.briefing() == 2 and "OKL_HYBRID" in capsys.readouterr().err


def test_a_store_with_warm_vectors_keeps_only_the_listed_lessons_after_the_cut(tmp_path, monkeypatch):
    """The briefing's store is the search's with the warm model's vectors added; the cut leaves no other lesson's."""
    import realwork_reach as rr

    from okl import semantic, warm
    from okl.store import Store
    monkeypatch.setattr(semantic, "build_index", lambda store, offline=True: None)
    warm.set_encoder(lambda texts, kind: [[1.0] * warm.DIM for _ in texts])
    try:
        db = r.repo_store("o/n", {"u/a": "close the file handle", "u/b": "add a test", "u/c": "close the socket"},
                          tmp_path, warm_vectors=True)
    finally:
        warm.set_encoder(None)
    cut = rr.store_as_of({"pr": "9-c1", "lessons": [r.lesson_id("u/a")]}, tmp_path, snapshot=db)
    s = Store(f"sqlite:///{cut}")
    try:
        assert [i for i, _, _ in s.embeddings(warm.MODEL_ID)] == [r.lesson_id("u/a")] and warm.stale(s)[0] == []
    finally:
        s.close()


def test_a_change_with_its_base_moved_after_the_first_comment_or_gone_from_github_is_left_out(tmp_path, monkeypatch):
    """The change the reviewer saw cannot be rebuilt then: each is left out, and why is said."""
    monkeypatch.setattr(r, "CHANGES", tmp_path)
    u = {"repo": "o/n", "pr": 9, "commit": "c1", "base": "b", "first": "2026-07-02T00:00:00Z"}
    words = {"o/n": {"9": {"title": "t", "body": "", "base_changed": None}}}
    assert r.left_out(u, words) == "not fetched"
    r.change_file(u).write_text("diff")
    assert r.left_out(u, words) is None
    words["o/n"]["9"]["base_changed"] = "2026-07-03T00:00:00Z"
    assert r.left_out(u, words) == "the base changed after the first comment"
    words["o/n"]["9"]["base_changed"] = "2026-07-01T00:00:00Z"
    assert r.left_out(u, words) is None
    r.change_file(u).unlink()
    r.change_file(u).with_suffix(".gone").write_text("")
    assert r.left_out(u, words) == "the commit is gone from GitHub"
    assert r.left_out({**u, "base": None}, words) == "no reviewed commit or base"


def test_the_search_reads_the_title_and_description_without_a_templates_hidden_text():
    """HTML comments in a description are a template's hidden text, not the author's words."""
    w = {"title": "Fix the parser", "body": "<!-- Describe your change -->\nHandles empty input.\n<!--\nchecklist\n-->"}
    assert r.search_words(w) == "Fix the parser\n\nHandles empty input."
    assert r.search_words(w, title=False) == "Handles empty input."
    assert r.search_words({"title": "T", "body": None}, title=False) == "" and r.search_words(None) == ""


def test_the_fused_search_is_refused_when_it_fell_back_to_full_text(monkeypatch, tmp_path):
    """An arm that did not run must not be read as one that did (lesson n_b578addf6269)."""
    calls = []

    def fake(store, words, fetch, hybrid):
        calls.append(hybrid)
        return core.Candidates([], {}, frozenset(), "no vectors" if hybrid else None, True)
    monkeypatch.setattr(r.core, "ranked_candidates", fake)
    with pytest.raises(r.RefusedError, match="fell back"):
        r.ranked(tmp_path / "s.db", "words", 10)
    assert calls == ["linear"]


def test_a_store_of_lessons_cut_to_a_changes_list_searches_only_those(tmp_path):
    """The store the search reads holds the change's lessons and no other, each with its vector (realwork_reach's
    store_as_of, on a store this harness builds)."""
    from okl import semantic
    try:
        semantic.load_model()   # raises SemanticUnavailableError without the hybrid extra too
    except semantic.SemanticUnavailableError:
        pytest.skip("the local embedding model is not cached here")
    import realwork_reach as rr
    lines = {"u/a": "close the file handle in the error path", "u/b": "add a test for the empty input",
             "u/c": "close the socket when the handshake fails"}
    db = r.repo_store("o/n", lines, tmp_path)
    cut = rr.store_as_of({"pr": "9-c1", "lessons": [r.lesson_id("u/a"), r.lesson_id("u/b")]}, tmp_path, snapshot=db)
    got = r.ranked(cut, "close the handle when an error is raised", 2)
    assert set(got["fused"]) == {r.lesson_id("u/a"), r.lesson_id("u/b")}
    assert got["fused"][0] == r.lesson_id("u/a") and r.lesson_id("u/c") not in got["full_text"]
    filler = " ".join(f"word{i}" for i in range(r.core.MAX_BRIEFING_TERMS + 5))
    got = r.ranked(cut, f"{filler} close the handle", 2)    # the lesson's words come after the first piece's
    assert got["full_text"] == [r.lesson_id("u/a")] and set(got["fused"]) == {r.lesson_id("u/a"), r.lesson_id("u/b")}


def test_an_interval_resamples_lessons_with_all_their_pairs():
    """#413: clustered on lessons. One lesson with every pair reached and nine with none reached: a pair resample
    would be tight, a lesson resample is wide."""
    rows = [{"lesson": "big", "v": 1.0}] * 30 + [{"lesson": f"l{i}", "v": 0.0} for i in range(9)]
    got = r.clustered(rows, lambda x: x["v"], "t")
    assert got["n"] == 39 and got["lessons"] == 10 and got["mean"] == round(30 / 39, 3)
    assert got["ci95"][0] == 0.0 and got == r.clustered(rows, lambda x: x["v"], "t")


def test_the_price_check_holds_the_largest_prompt():
    """The largest Sonnet 5.5 call measured had 189,427 tokens: the largest prompt is past it at any rate, and the
    call most likely to fail or run out of time. The other two are drawn with the seed."""
    calls = [{"repo": "o/n", "pr": i, "commit": f"c{i}"} for i in range(20)]
    prompts = {r.ident(c): "x" * (900_000 if c["pr"] == 7 else 10 + c["pr"]) for c in calls}
    draw = r.price_draw(calls, prompts)
    assert len(draw) == r.PRICE_CALLS == 3 and draw[0]["pr"] == 7 and draw == r.price_draw(calls, prompts)
    assert len({r.ident(c) for c in draw}) == 3 and r.price_draw([], {}) == []


def test_a_spread_of_places_keeps_its_fraction():
    """The right lesson's place on its list runs from 0 to 1: a median rounded whole said 0 for every split."""
    assert r.spread([0.2, 0.4, 0.9])["median"] == 0.4 and r.spread([3, 4, 10])["median"] == 4
    assert r.spread([1, 2])["median"] == 2 and r.spread([0.1, 0.2])["median"] == 0.15


def test_the_estimate_prices_input_at_twice_the_list_price():
    """A one-shot claude -p call writes its whole prompt to the one-hour cache (lesson
    claude-p-one-shot-pays-cache-write): Sonnet 5.5's $2/M input is $4/M here."""
    assert r.IN_USD == 4e-6
    rate = {"list": 1.0, "code": 1.0, "out": 0}
    assert r.estimate(1_000_000, 0, rate) == pytest.approx((1_000_000 + r.OVERHEAD_TOKENS) * 4e-6)


def test_stage_a_refuses_a_set_that_is_not_its_receipts(monkeypatch):
    """The pairs are derived again from §4ca's rows and must be its receipt's counts, read from the commit."""
    r.stage_a.cache_clear()
    monkeypatch.setattr(r.pp, "filter_plan", lambda repos: ([], {}))
    rows = {("filter", u): {"repo": "o/n", "url": u, "lesson": True, "line": "x"} for u in ("u/a", "u/b")}
    monkeypatch.setattr(r.pp, "settled", lambda out, plan: (rows if out == r.pp.FILTER_OUT else {}, [], []))
    monkeypatch.setattr(r.pp, "judge_plan", lambda repos, passed, k: ([], {}, {}))
    monkeypatch.setattr(r.pp, "accepted_pairs", lambda plan, got: [
        {"repo": "o/n", "later": "u/b", "earlier": "u/a", "later_at": "2026-07-01T00:00:00Z"}])
    monkeypatch.setattr(r.run_guard, "committed", lambda path, repo: json.dumps({"total": {"pairs": 1, "lessons": 1}}))
    try:
        assert len(r.stage_a()[2]) == 1
        r.stage_a.cache_clear()
        monkeypatch.setattr(r.run_guard, "committed",
                            lambda path, repo: json.dumps({"total": {"pairs": 373, "lessons": 300}}))
        with pytest.raises(r.RefusedError, match="373 pairs"):
            r.stage_a()
    finally:
        r.stage_a.cache_clear()


def test_report_4cb_states_what_the_harness_runs():
    """The plan and the code say the same numbers (lesson doc-claim-governs-doc-and-code)."""
    text = (REPO / "evals" / "REPORT.md").read_text()
    sec = text[text.index("## 4cb."):text.index("## 5. Findings")]
    for fact in (r.MODEL, str(r.UNSEEN_FROM), f"{r.BOOT:,}", f"seed {r.SEED}", f"{r.LONG_TOKENS:,}", f"{r.SEEDS} ",
                 f"{round((r.OVER_BY - 1) * 100)}%", r.STAGE_A.name, "core.pick_step(\"relevant\")", f"{r.MARGIN_PAIRS} pairs",
                 "--past-price-stop", "core.task_pieces", "the largest prompt", *map(str, r.KS),
                 "--warm on", "no okl config", "four tries"):
        assert fact in sec, fact
    import realwork_reach as rr
    assert '"--warm", "on", cwd=bare' in Path(r.__file__).read_text() and rr.WARM_TRIES == 4   # "four tries"
    assert "§4cb" in r.__doc__


def test_the_usage_names_every_step_the_parser_takes():
    """The docstring's usage lists the steps main() accepts, in order."""
    steps = re.findall(r"public_repeats_review\.py (\S+)", r.__doc__)
    assert steps == ["fetch", "dry-run", "price", "pick", "search", "briefing", "score"]


def test_the_search_reads_a_pull_requests_words_as_it_was_opened():
    """An edit made during review can echo the reviewer (lesson case_text_from_the_time). GitHub keeps a
    description's versions newest first, the oldest stamped with the creation, and the title's renames in order."""
    node = {"title": "Now", "body": "now, after review", "createdAt": "2026-07-01T00:00:00Z",
            "userContentEdits": {"totalCount": 3, "nodes": [{"editedAt": "2026-07-01T00:00:20Z", "diff": "as opened"}]},
            "timelineItems": {"nodes": [{"previousTitle": "First"}]}}
    assert r.words_at_creation(node) == {"title": "First", "body": "as opened", "renamed": True, "edited": True,
                                         "first_kept": True}
    node["userContentEdits"]["nodes"][0]["editedAt"] = "2026-07-02T00:00:00Z"
    assert r.words_at_creation(node)["first_kept"] is False
    plain = {"title": "T", "body": None, "createdAt": "2026-07-01T00:00:00Z",
             "userContentEdits": {"totalCount": 0, "nodes": []}, "timelineItems": {"nodes": []}}
    assert r.words_at_creation(plain) == {"title": "T", "body": "", "renamed": False, "edited": False,
                                          "first_kept": True}


def test_the_pick_waits_for_a_committed_price_check_of_its_prompts_and_its_stop(tmp_path, monkeypatch):
    """The plan's stop at 25% over the dry run is held by the script (lesson prereg-rule-held-by-the-script), and
    only a committed check counts."""
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)
    def put(name, body, commit=True):
        (results / name).write_text(json.dumps(body))
        if commit:
            git("add", "-A"); git("commit", "-qm", name)
    monkeypatch.setattr(r, "REPO", tmp_path)
    results = tmp_path / "evals" / "results"
    results.mkdir(parents=True)
    git("init", "-q"); put("other.json", {})
    assert "run `price` first" in r.price_cleared("abc", past_stop=False)
    check = {"prompts_sha256": "abc", "usable": True, "stop": True, "estimate_usd": 300.0, "stop_above_usd": 292.5,
             "models": [r.MODEL], "run_commits": ["1b0a3835"]}
    put("public-repeats-review-price-20261222-0040.json", {**check, "stop": False, "models": [r.MODEL, "x"]})
    put("public-repeats-review-price-20261222-0045.json", {**check, "stop": False, "run_commits": ["1b0a3835+dirty"]})
    put("public-repeats-review-price-20261222-0050.json", {**check, "stop": False}, commit=False)
    assert "run `price` first" in r.price_cleared("abc", past_stop=False)
    (results / "public-repeats-review-price-20261222-0050.json").unlink()
    put("public-repeats-review-price-20261222-0100.json", check)
    assert "--past-price-stop" in r.price_cleared("abc", past_stop=False)
    assert r.price_cleared("abc", past_stop=True) is None
    assert "run `price` first" in r.price_cleared("other", past_stop=True)
    put("public-repeats-review-price-20261222-0200.json", {**check, "stop": False})
    assert r.price_cleared("abc", past_stop=False) is None


def test_the_reading_needs_its_margin_and_says_how_firm_it_is():
    """One pair above zero is not a pass (lesson reading-rule-not-on-the-smallest-step)."""
    n = 100
    assert r.read_gain(r.MARGIN_PAIRS / n + 0.001, n) == "the review finds more"
    assert r.read_gain(1 / n, n).startswith("neither")
    assert r.read_gain(0.0, n).startswith("§4at's condition") and r.read_gain(None, n) is None
    rows = [{"repo": repo, "lesson": f"{repo}-{i}", "change": f"{repo}-c{i // 2}", "pick": True, "fused@matched": i % 5 == 0}
            for repo in r.REPOS for i in range(30)]
    got = r.held(rows)
    assert got["reading"] == "the review finds more" and got["seeds_reading_the_same"] == r.SEEDS
    assert set(got["without_each_repo"]) == set(r.REPOS) and got["by_change"] == got["reading"] and got["firm"]
    one_repo = [{**x, "pick": x["repo"] == r.REPOS[0], "fused@matched": False} for x in rows]
    got = r.held(one_repo)
    assert got["reading"] == "the review finds more" and not got["firm"]
    assert got["without_each_repo"][r.REPOS[0]].startswith("§4at's condition")
