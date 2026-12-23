"""A long prompt is searched whole, in pieces, and its briefing fits what a hook can show (#573's
follow-up; the 2026-12-09 sweep of silent drops).

The prompt hook passed on the first 2,000 characters and the search read the first 40 subject
words, so a lesson named later in a long prompt was missed. Now the hook hands okl the whole prompt,
check() briefs each run of up to 40 subject words as a task of its own and merges them, and the
hook's text keeps under what Claude Code shows inline (about 10,000 characters; past that the agent
got a 2 KB preview): every match named, lessons in full best-first while they fit.
"""
from __future__ import annotations

import argparse
import json

import pytest

from okl import core, warm
from okl.cli import lessons
from okl.store import Store


def _words(n: int, prefix: str = "word") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


def test_a_task_within_forty_subject_words_is_one_piece_and_briefed_as_before():
    """A prompt within the limit is not cut: one piece, the task itself."""
    task = "add a refund endpoint that posts to the ledger"
    assert core.task_pieces(task) == [task]
    assert core.task_pieces(_words(core.MAX_BRIEFING_TERMS)) == [_words(core.MAX_BRIEFING_TERMS)]


@pytest.mark.parametrize("n", [41, 80, 81, 250])
def test_pieces_cover_the_whole_task_in_order_each_within_forty_words(n):
    """Each piece holds at most MAX_BRIEFING_TERMS of the words a briefing searches on; together they
    are the task, in order, so every subject word is searched exactly once."""
    task = "the " + _words(n) + ", and again word3 at the end."
    pieces = core.task_pieces(task)
    assert "".join(pieces) == task and len(pieces) >= 2
    assert all(len(core._briefing_words(p)) <= core.MAX_BRIEFING_TERMS for p in pieces)
    searched = [w for p in pieces for w in core.briefing_terms(p)]
    assert set(core._briefing_words(task)) <= set(searched)
    assert [w for w in searched if w.startswith("word")][:n] == [f"word{i}" for i in range(n)]


def test_a_dotted_name_that_opens_a_piece_counts_every_word_it_holds():
    """alpha among the first forty words, then alpha.beta and thirty-nine new ones: the name goes
    whole to the next piece, and that piece counts alpha again, as its own search does. A name
    holding more subject words than a piece can is cut at its dots, not searched in part."""
    task = "alpha " + _words(39) + " alpha.beta " + _words(39, "more")
    pieces = core.task_pieces(task)
    assert "".join(pieces) == task
    assert all(len(core._briefing_words(p)) <= core.MAX_BRIEFING_TERMS for p in pieces), \
        [len(core._briefing_words(p)) for p in pieces]
    searched = {w.lower() for p in pieces for w in core.briefing_terms(p)}
    assert {w.lower() for w in core._briefing_words(task)} <= searched
    long_name = ".".join(f"part{i}" for i in range(90))
    pieces = core.task_pieces("fix " + long_name)
    assert "".join(pieces) == "fix " + long_name and len(pieces) >= 3
    assert all(len(core._briefing_words(p)) <= core.MAX_BRIEFING_TERMS for p in pieces)
    assert {f"part{i}" for i in range(90)} <= {w for p in pieces for w in core.briefing_terms(p)}


def test_a_name_with_a_stopword_counts_in_the_piece_that_holds_it():
    """'Next.js' is a name, not the stopword 'next', in the piece that holds the dot."""
    task = _words(39) + " Next.js " + _words(5, "more")
    pieces = core.task_pieces(task)
    assert all(len(core._briefing_words(p)) <= core.MAX_BRIEFING_TERMS for p in pieces)
    assert any("Next" in core.briefing_terms(p) for p in pieces)


def test_a_last_piece_of_short_words_takes_one_back_and_is_searched():
    """Forty subject words, then "S3": a last piece of short words alone reads as naming no subject
    (briefing_terms) and searched nothing, though the briefing said it searched the whole prompt."""
    task = _words(40) + " then S3."
    pieces = core.task_pieces(task)
    assert "".join(pieces) == task and len(pieces) == 2
    assert "S3" in core.briefing_terms(pieces[-1])
    assert all(len(core._briefing_words(p)) <= core.MAX_BRIEFING_TERMS for p in pieces)


def _store(tmp_path) -> Store:
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    core.record(s, id="early", type="Rule", scope="org", title="refunds post to the ledger",
                symptom="a refund endpoint", fix="post after the charge", triggers="refund endpoint ledger")
    core.record(s, id="late", type="Rule", scope="org", title="webhooks verify their signature",
                symptom="a webhook handler", fix="check the signature before parsing", triggers="webhook signature")
    return s


def test_a_lesson_named_past_the_fortieth_word_is_briefed(tmp_path):
    """The case the cut lost: the subject the lesson is about comes after 40 other subject words."""
    s = _store(tmp_path)
    task = "add a refund endpoint for the ledger. " + _words(60, "filler") + " then verify the webhook signature handler."
    one = core._check_one(s, "r", task, 12, interests=None, hybrid=None, index=False, near_misses=False,
                          rerank=False, decision="tiered", warm=False)
    assert "late" not in json.dumps(one)                      # what reading the first 40 words briefed
    out = core.check(s, "r", task, decision="tiered", warm=False)
    assert out["pieces"] == len(core.task_pieces(task)) == 2 and "_piece" not in out
    briefed = set(core.briefed_ids(out)) | {e["id"] for e in out.get("also_matched") or []}
    assert {"early", "late"} <= briefed, json.dumps(out)[:2000]
    assert out["task"] == task
    assert "searched whole, in 2 pieces" in core.render_check_for_agent(out)


def test_a_shared_service_searches_a_long_task_whole_too(remote):
    """Through Client to a shared service, as a connected repo asks: the service pieces the task as
    the local store does, so the lesson past the fortieth word is briefed and no cut is said."""
    from okl.client import Client
    for id_, title, symptom, fix, triggers in (
            ("early", "refunds post to the ledger", "a refund endpoint", "post after the charge", "refund endpoint ledger"),
            ("late", "webhooks verify their signature", "a webhook handler", "check the signature before parsing",
             "webhook signature")):
        core.record(remote.store, id=id_, type="Rule", scope="org", title=title, symptom=symptom, fix=fix,
                    triggers=triggers)
    task = "add a refund endpoint for the ledger. " + _words(60, "filler") + " then verify the webhook signature handler."
    out = Client().check(task)
    assert remote.sent and remote.sent[-1][1]["task"] == task            # sent whole, not its first words
    assert out["pieces"] == 2 and core.search_cut_note(out) is None
    briefed = set(core.briefed_ids(out)) | {e["id"] for e in out.get("also_matched") or []}
    assert {"early", "late"} <= briefed, json.dumps(out)[:2000]


def test_a_shared_service_says_the_words_it_did_not_search(remote):
    """Through Client to a shared service: the service pieces the task and drops the piece that names no
    subject; what it left out comes back to the client, and so does a count of 0 when nothing was
    searched, and the briefing says so (#590)."""
    from okl.client import Client
    core.record(remote.store, id="mig", type="Rule", scope="org", title="migrations run in a transaction",
                symptom="a migration", fix="wrap it", triggers="migration transaction")
    short = " ".join(f"{c}{d}" for c in "qxzv" for d in "0123456789")
    out = Client().check(short + " migration")
    assert out["pieces"] == 1 and out["unsearched"]["count"] == 40, out
    assert "40 word(s) were not searched" in core.render_check_for_agent(out)
    none = Client().check(short + " " + " ".join(f"w{d}" for d in range(10)))
    assert none["pieces"] == 0 and "nothing was searched" in core.render_check_for_agent(none)


def test_a_short_task_has_no_piece_fields(tmp_path):
    """A short task's result is the one it was: no pieces count, no private merge data."""
    out = core.check(_store(tmp_path), "r", "add a refund endpoint for the ledger", warm=False)
    assert "pieces" not in out and "_piece" not in out


def _piece(order, cut=(), cand=(), **lists):
    r = {"repo": "r", "task": "t", "decision": "tiered", "replaced": [], **{k: [] for k in core._FULL_LISTS},
         "_piece": {"order": list(order), "cut": list(cut), "candidates": list(cand)}}
    for k, ids in lists.items():
        r[k] = [{"id": i, "title": i, "type": "Rule", "fix": "do it", "matched_terms": [k]} for i in ids]
    return r


def test_the_merge_keeps_every_record_any_piece_found_once_by_interleaved_rank():
    """Every record any piece briefed is briefed once, ranks interleaved; counts are of distinct records."""
    a = _piece(["a1", "a2", "x"], cut=["c1", "x2"], cand=["w1", "a1"], rules=["a1", "a2", "x"])
    b = _piece(["b1", "x"], cut=["c1"], cand=["w1", "w2"], rules=["b1", "x"])
    a["also_matched"] = [{"id": "m1", "title": "m1"}, {"id": "b1", "title": "b1"}]
    b["also_matched"] = [{"id": "m1", "title": "m1"}, {"id": "m2", "title": "m2"}]
    out = core._merge_pieces("the whole task", [a, b])
    assert [r["id"] for r in out["rules"]] == ["a1", "b1", "a2", "x"]
    assert [e["id"] for e in out["also_matched"]] == ["m1", "m2"]      # b1 is briefed in full already
    assert out["match_count"] == 4 and out["pieces"] == 2 and out["task"] == "the whole task"
    assert out["dropped_by_cutoff"] == 2 and out["weak_matches"] == 2   # c1, x2; w1, w2 (a1 is shown)
    assert [a_["id"] for a_ in out["next_actions"]] == ["a1", "b1", "a2", "x"]
    assert "_piece" not in out


def test_a_record_two_pieces_brief_under_two_kinds_is_briefed_under_one():
    """Retracted between two pieces' searches, a rule came back in rules and in live_retractions,
    and the agent was told to apply it and to avoid it. The withdrawal is the newer word: avoid it.
    Two kinds neither of which withdraws it keep the first piece's."""
    rule = {"id": "x", "type": "Rule", "title": "t", "fix": "do it", "matched_terms": []}
    gone = {**rule, "type": "Retraction", "status": "retracted"}
    for first, then in ((rule, gone), (gone, rule)):
        a, b = _piece([]), _piece([])
        a.update({"rules" if first is rule else "live_retractions": [first]}); a["_piece"]["order"] = ["x"]
        b.update({"rules" if then is rule else "live_retractions": [then]}); b["_piece"]["order"] = ["x"]
        out = core._merge_pieces("t", [a, b])
        assert out["rules"] == [] and [r["id"] for r in out["live_retractions"]] == ["x"], out
        assert out["live_retractions"][0]["type"] == "Retraction" and out["match_count"] == 1
        assert [a_["id"] for a_ in out["next_actions"]] == ["x"]
    a, b = _piece([], rules=["x"]), _piece([], decisions=["x"])
    a["_piece"]["order"] = b["_piece"]["order"] = ["x"]
    out = core._merge_pieces("t", [a, b])
    assert [r["id"] for r in out["rules"]] == ["x"] and out["decisions"] == []


def test_the_merge_says_for_how_many_pieces_the_warm_model_did_not_answer():
    """The warm model answering for some pieces is said, never read as answering for all."""
    a, b = _piece([]), _piece([])
    a.update(warm=True)
    b.update(warm=False, warm_unavailable="the warm model did not answer within 0.5 s", warm_reason="timeout")
    out = core._merge_pieces("t", [a, b])
    assert out["warm"] is True and out["warm_unavailable"].startswith("for 1 of the 2 pieces: the warm model")


def test_the_pieces_are_embedded_in_one_call_and_a_failure_is_not_asked_again(monkeypatch):
    """One warm call for every piece, with their time together; a failed call is not repeated per piece."""
    calls = []

    def embed(texts, kind, *, timeout=warm.TIMEOUT_S):
        calls.append((list(texts), timeout))
        return [[1.0] for _ in texts]
    monkeypatch.setattr(warm, "embed", embed)
    monkeypatch.setattr(warm, "_PRIMED", {})
    warm.prime(["p1", "p2", "p3"])
    assert calls == [(["p1", "p2", "p3"], warm.TIMEOUT_S * 3)]
    many = [f"m{i}" for i in range(60)]
    warm.prime(many)                                       # 60 x 0.5 s would be the hook's whole 30 s
    assert calls[-1] == (many, warm.PRIME_TIMEOUT_S) and warm.PRIME_TIMEOUT_S < warm.TIMEOUT_S * 60

    def down(texts, kind, *, timeout=warm.TIMEOUT_S):
        calls.append(list(texts))
        raise warm.WarmUnavailableError("the warm model did not answer within 1.5 s")
    monkeypatch.setattr(warm, "embed", down)
    warm.prime(["q1", "q2"])

    class S:
        def embeddings(self, model):
            return [("n1", "h", b"\x00\x00\x80\x3f" * warm.DIM)]
    with pytest.raises(warm.WarmUnavailableError, match="1.5 s"):
        warm.cosines(S(), "q1")
    assert calls[-1] == ["q1", "q2"]                       # not asked again for q1


def _big_result(full: int, also: int, standing: int = 0) -> dict:
    recs = [{"id": f"f{i}", "type": "Rule", "title": f"full lesson {i}", "body": "cause " * 200,
             "symptom": "when you see this", "fix": f"fix {i}. " + "detail " * 40, "matched_terms": []}
            for i in range(full)]
    r = {"repo": "r", "task": "a long task", "match_count": full, "rules": recs, "replaced": [],
         "next_actions": core._route_actions({**{k: [] for k in core._FULL_LISTS}, "rules": recs}),
         "also_matched": [{"id": f"a{i}", "type": "Rule", "title": f"also lesson {i} " + "word " * 8,
                           "fix": "do the thing " * 8} for i in range(also)],
         "standing": [{"id": f"s{i}", "type": "Rule", "title": f"standing {i}", "fix": "always"} for i in range(standing)]}
    for k in core._FULL_LISTS:
        r.setdefault(k, [])
    return r


def _frame(r: dict) -> int:
    """The smallest budget a briefing names within: its heading, notes and footer, with no lesson named.
    Below it fit_briefing gives the matches counted (#587), so a budget of 1 no longer measures it."""
    lo, hi = 1, core.INLINE_LIMIT
    while lo < hi:
        mid = (lo + hi) // 2
        if core.fitted_briefing(r, mid, notice=False)[0]:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _ids(text: str) -> set[str]:
    import re
    return set(re.findall(r"\[([a-z]\d+)\]", text))


def test_a_briefing_within_the_limit_is_left_exactly_as_it_was():
    """Under the inline limit the hook's briefing is today's, byte for byte."""
    r = _big_result(2, 3)
    assert core.fit_briefing(r) == core.render_check_for_agent(r)


def test_an_over_long_briefing_fits_and_still_names_every_lesson_best_first_in_full():
    """Over it: within the limit, every lesson named, the best ones in full, the next by one line."""
    r = _big_result(30, 20, 5)
    assert core._size(core.render_check_for_agent(r)) > core.INLINE_LIMIT
    text = core.fit_briefing(r)
    assert core._size(text) <= core.INLINE_LIMIT
    assert _ids(text) == {f"f{i}" for i in range(30)} | {f"a{i}" for i in range(20)} | {f"s{i}" for i in range(5)}
    full = [i for i in range(30) if f"**FIX: full lesson {i}**" in text]
    assert full and full == list(range(len(full))) and len(full) < 30     # a prefix of the best
    assert f"[f{len(full)}] full lesson {len(full)}" in text                # the next, by one line
    assert "named first under Also matched" in text and "okl show <id>" in text


def test_when_titles_cannot_all_fit_the_tail_is_named_by_id():
    """When even one line each cannot fit, the tail is named by id, and that is said."""
    r = _big_result(5, 400)
    text = core.fit_briefing(r)
    assert core._size(text) <= core.INLINE_LIMIT
    assert _ids(text) == {f"f{i}" for i in range(5)} | {f"a{i}" for i in range(400)}
    assert "[f0] full lesson 0" in text and "\n- [a399]\n" in text + "\n" and "named by id alone" in text


def test_when_not_even_every_id_fits_the_best_are_named_and_the_rest_counted():
    """Past some 500 matches the ids alone pass the limit: the best are named, the rest counted, never
    a briefing over the limit that shows the agent a 2 KB preview."""
    r = _big_result(5, 2000)
    text = core.fit_briefing(r)
    assert core._size(text) <= core.INLINE_LIMIT
    named = _ids(text)
    assert {f"f{i}" for i in range(5)} <= named and "a0" in named and "a1999" not in named
    assert named - {f"f{i}" for i in range(5)} == {f"a{i}" for i in range(len(named) - 5)}   # best first
    assert f"{2005 - len(named)} more matched lesson(s)" in text and "--format json" in text


def test_a_file_briefing_that_shows_no_lesson_in_full_does_not_say_none_governs():
    """Fitted, a file's one governing lesson can be left named on one line: the briefing said "No
    lesson governs these files" under it."""
    r = {**_big_result(1, 0), "paths": ["a.py"]}
    r["rules"][0]["title"] = "long " * 3000
    r["next_actions"] = core._route_actions({**{k: [] for k in core._FULL_LISTS}, "rules": r["rules"]})
    text = core.fit_briefing(r)
    assert core._size(text) <= core.INLINE_LIMIT and "[f0]" in text
    assert "No lesson governs" not in text and "govern these files" in text


def test_a_briefing_too_small_to_name_one_lesson_never_says_none_matched():
    """Fitted to a budget that holds not even one id, a file briefing said "No lesson governs these
    files" and a task briefing "a clean slate", beside the line counting the lessons left unnamed (the
    sweep before 0.23.0, #584). Each now says how many matched, and where to read them."""
    for extra, says, never in (({"paths": ["a.py"]}, "3 lesson(s) govern these files", "No lesson governs"),
                               ({}, "3 matched lesson(s) are too many to name", "clean slate")):
        r = {**_big_result(1, 2), **extra}
        budget = _frame(r) + 2                                          # every line but a lesson's own
        text = core.fit_briefing(r, budget=budget)
        assert _ids(text) == set() and "3 more matched lesson(s)" in text, text
        assert says in text and never not in text and "named first under Also matched" not in text, text
    r = {**_big_result(1, 400), "paths": ["a.py"]}                      # some named, the rest counted
    text = core.fit_briefing(r, budget=3000)
    named = len(_ids(text))
    assert 0 < named < 401 and f"The {named} lesson(s) named above, and the {401 - named} not named here," in text


def test_lessons_that_did_not_match_are_never_counted_as_matched():
    """The index names every lesson in scope that did not match. Past the limit its entries were counted
    as matched lessons left unnamed, so a briefing with no match said "N matched lesson(s) are too many to
    name" (CodeRabbit on #584). Only matches are counted as matched; the rest are said as their lists'."""
    for extra, says in (({}, "clean slate"), ({"paths": ["a.py"]}, "No lesson governs these files")):
        index = [{"id": f"i{i}", "type": "Rule", "title": f"indexed lesson {i}"} for i in range(2000)]
        r = {**_big_result(0, 0), **extra, "index": index}
        text = core.fit_briefing(r)
        assert core._size(text) <= core.INLINE_LIMIT and "[i0]" in text and "[i1999]" not in text
        assert says in text and "matched lesson(s)" not in text, text[-1200:]
        assert "of the standing, near-miss and index lists are not named here" in text, text[-1200:]
    r = {**_big_result(1, 2), "index": [{"id": f"i{i}", "type": "Rule", "title": "x"} for i in range(50)]}
    text = core.fit_briefing(r, budget=_frame(r) + 2)
    assert "3 more matched lesson(s), the least relevant, and 50 lesson(s) of the standing" in text, text


def test_a_compact_hook_briefing_past_the_limit_is_fitted_too(capsys):
    """--compact lists every lesson governing a file, whatever --limit, and its list alone could pass
    the inline limit; past it the hook gives the fitted briefing, every lesson still named."""
    r = {**_big_result(60, 0), "paths": ["a.py"]}
    assert core._size(core.render_actions_only(r, limit=None)) > core.INLINE_LIMIT
    shown = lessons._print_file_hook(r, argparse.Namespace(compact=True, limit=None))
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert core._size(ctx) <= core.INLINE_LIMIT and _ids(ctx) == {f"f{i}" for i in range(60)}
    assert shown is not None and len(shown) < 60


def test_a_file_line_names_whole_paths_and_counts_the_rest():
    """Counted from the list, not its commas: one path past the room was "and 0 more", and a path
    holding ", " counted twice."""
    assert core._paths_echo(["a.py", "b.py"]) == "a.py, b.py"
    long = "d/" + "x" * 400
    assert core._paths_echo([long]) == long[:core.TASK_ECHO] + "…"
    odd = ["dir, with comma/" + "y" * 150, "z" * 200, "w.py"]
    assert core._paths_echo(odd) == f"{odd[0]}, and 2 more"
    out = core.render_check_for_agent({**_big_result(0, 0), "paths": ["a.py"],
                                       "outside_repo": [f"/elsewhere/{'q' * 110}{i}" for i in range(100)]})
    assert core._size(out) < 2000 and "and 98 more" in out


def test_a_partly_passed_prompt_searched_in_pieces_is_not_said_searched_whole():
    """An older hook passes 2,000 characters of a longer prompt: the pieces cover what was passed, not
    the prompt, and the note under the cut note does not contradict it."""
    r = {**_big_result(0, 0), "task": "x " * 900, "pieces": 2}
    assert "A long prompt: searched whole" in core.render_check_for_agent(r)
    cut = core.render_check_for_agent({**r, "prompt_chars": 5000})
    assert "A long prompt" not in cut and "What okl was given of the prompt: searched whole" in cut


def test_a_file_briefing_that_counts_lessons_it_cannot_name_says_how_to_list_them_by_path():
    """A file briefing has paths, not a task: "okl check on the task" did not list its lessons."""
    r = {**_big_result(5, 2000), "paths": ["a.py"]}
    text = core.fit_briefing(r)
    assert "`okl check --path` on these files" in text and "on the task" not in text


def test_a_check_of_many_files_names_them_within_the_limit():
    """The header named every file, and a check of hundreds passed the inline limit on its own."""
    paths = [f"src/pkg/module_{i}.py" for i in range(800)]
    r = {**_big_result(3, 0), "paths": paths}
    text = core.fit_briefing(r)
    head = text.splitlines()[0]
    assert core._size(text) <= core.INLINE_LIMIT and head.startswith("## OKL briefing — r · files: src/pkg/module_0.py")
    shown = head.count(".py")
    assert head.endswith(f", and {800 - shown:,} more")


def test_the_prompt_hooks_text_fits_with_the_last_reviews_note_beside_it(monkeypatch, capsys):
    """The prompt hook's whole text fits, the last push's review included, and the review is kept whole."""
    monkeypatch.setattr(lessons, "_review_of_the_last_push", lambda args: "\n" + "review " * 300)
    lessons._print_prompt_hook(_big_result(12, 20, 5), argparse.Namespace(compact=False, limit=None))
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert core._size(ctx) <= core.INLINE_LIMIT and ctx.endswith("review " * 299 + "review ")


def test_a_review_too_long_to_show_inline_is_named_and_left_unread(monkeypatch, capsys):
    """A push's review that cannot sit inline even beside the smallest briefing is not printed for a
    2 KB preview and marked read: the briefing names where it is, and it stays unread."""
    read = []
    monkeypatch.setattr(lessons, "_review_of_the_last_push", lambda args: "\n" + "review " * 2000)
    monkeypatch.setattr(lessons, "unread_review_path", lambda: "/w/.okl/review-unread.md")
    monkeypatch.setattr(lessons, "mark_review_read", lambda: read.append(1))
    lessons._print_prompt_hook(_big_result(12, 20, 5), argparse.Namespace(compact=False, limit=None))
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert core._size(ctx) <= core.INLINE_LIMIT and "review review" not in ctx
    assert "too long to show here (14,001 bytes)" in ctx and "/w/.okl/review-unread.md" in ctx and read == []


def test_the_header_repeats_a_long_task_on_one_line_by_its_start():
    """A long prompt repeated whole took the lessons' room, and its newlines began headings."""
    task = "Review this:\n## Heading\n" + "word " * 400
    head = core.render_check_for_agent({**_big_result(0, 0), "task": task}).splitlines()[0]
    assert "\n" not in head and "## Heading" in head and f"({len(task):,} characters, all searched)" in head
    assert len(head) < core.TASK_ECHO + 120
    many = " ".join(f"subject{i}" for i in range(55)) + " " + "word " * 100   # a store that did not cut it
    for part in ({"task": many}, {"task": task, "prompt_chars": len(task) + 5000}):
        head = core.render_check_for_agent({**_big_result(0, 0), **part}).splitlines()[0]
        assert "characters)" in head and "all searched" not in head      # the cut note says what was read


def test_a_task_file_with_crlf_line_ends_is_read_at_the_length_the_hook_counted(tmp_path):
    """Read with universal newlines, a \r\n prompt came out shorter than the hook's count, and the
    briefing said the search read only part of it."""
    f = tmp_path / "task.txt"
    f.write_bytes(b"line one\r\nline two\r\n")
    args = argparse.Namespace(task_file=str(f), task=None)
    assert lessons._read_task_file(args) and args.task == "line one\r\nline two\r\n"
    assert core.search_cut_note({"task": args.task, "prompt_chars": len(args.task)}) is None


def test_okl_check_reads_the_task_from_a_file_and_refuses_one_it_cannot_read(tmp_path, capsys):
    """--task-file carries a prompt of any length; a file that cannot be read is a refusal, said."""
    task = tmp_path / "task.txt"
    task.write_text("add a refund endpoint " * 300, encoding="utf-8")
    args = argparse.Namespace(task=None, task_file=str(task))
    assert lessons._read_task_file(args) and args.task == task.read_text()
    missing = argparse.Namespace(task=None, task_file=str(tmp_path / "gone.txt"))
    assert not lessons._read_task_file(missing)
    assert "could not read the task from" in capsys.readouterr().err


def test_a_prompt_length_int_cannot_read_is_ignored_not_a_traceback(monkeypatch):
    """OKL_PROMPT_CHARS set by hand to "²" passed isdigit() and int() refused it: the briefing ended in a
    ValueError (the lesson review of #584). It is read as no length, as an empty one is."""
    monkeypatch.setenv("OKL_PROMPT_CHARS", "²")
    text, _ = lessons._briefing_shown(_big_result(2, 1), argparse.Namespace(compact=False, limit=None))
    assert "full lesson 0" in text and "This briefing searched" not in text
    monkeypatch.setenv("OKL_PROMPT_CHARS", "5000")
    text, _ = lessons._briefing_shown(_big_result(2, 1), argparse.Namespace(compact=False, limit=None))
    assert "the first 11 of the prompt's 5,000 characters" in text   # a length it can read is still said


def test_a_budget_smaller_than_the_frame_counts_the_matches_within_it():
    """Below the briefing's frame (its heading, notes and footer, no lesson named) the fit returned that
    frame over the budget (the sweep before 0.23.0, #587). It now says how many matched within the
    budget, cut to it when even that is too long, and empty for a caller that asks to take the room back."""
    r = _big_result(1, 2)
    frame = _frame(r)
    for budget in (frame - 1, 300, 40, 0):
        text = core.fit_briefing(r, budget=budget)
        assert core._size(text) <= budget, (budget, text)
    said = core.fit_briefing(r, budget=frame - 1)
    assert "3 lesson(s) matched" in said and "`okl check` on the task" in said, said
    assert core.fitted_briefing(r, frame - 1, notice=False) == ("", [])
    assert core.fitted_briefing(r, frame, notice=False)[0]           # at the frame, the frame itself


def test_a_review_that_leaves_less_room_than_the_frame_is_named_not_shown(monkeypatch, capsys):
    """A review that fits beside the count of matches but not beside the briefing's frame is named and left
    unread, as when the frame came back over the budget: never shown whole beside a bare count (#587)."""
    read = []
    r = _big_result(12, 20, 5)
    frame = _frame(r)
    review = "\n" + "r" * (core.INLINE_LIMIT - frame + 40)          # leaves 41 bytes fewer than the frame
    monkeypatch.setattr(lessons, "_review_of_the_last_push", lambda args: review)
    monkeypatch.setattr(lessons, "unread_review_path", lambda: "/w/.okl/review-unread.md")
    monkeypatch.setattr(lessons, "mark_review_read", lambda: read.append(1))
    lessons._print_prompt_hook(r, argparse.Namespace(compact=False, limit=None))
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert core._size(ctx) <= core.INLINE_LIMIT and "rrrr" not in ctx and read == []
    assert "too long to show here" in ctx and "/w/.okl/review-unread.md" in ctx and "[f0]" in ctx


def test_a_withdrawal_a_later_piece_lists_overrides_an_earlier_pieces_fix():
    """The first piece briefed a rule in full; the second saw it retracted and listed it in the second tier
    only. The merge dropped that line, since the id was briefed already, and the agent was told to apply
    the rule (the sweep before 0.23.0, #589). The withdrawal is the newer word, in either order and in the
    second tier too; a rule no piece withdrew is briefed as before."""
    gone = {"id": "x", "type": "Rule", "title": "x", "avoid": "retracted"}
    for first_full in (True, False):
        a, b = _piece(["x", "k"], rules=["x", "k"]), _piece([])
        b["also_matched"] = [gone]
        out = core._merge_pieces("t", [a, b] if first_full else [b, a])
        assert [r["id"] for r in out["rules"]] == ["k"], out
        assert [a_["id"] for a_ in out["next_actions"]] == ["k"]
        assert [(e["id"], e.get("avoid")) for e in out["also_matched"]] == [("x", "retracted")]
        assert out["match_count"] == 1
    a, b = _piece([]), _piece([])
    a["also_matched"] = [{"id": "y", "type": "Rule", "title": "y", "fix": "do it"}]
    b["also_matched"] = [{**gone, "id": "y"}]
    assert core._merge_pieces("t", [a, b])["also_matched"] == [{**gone, "id": "y"}]


def test_a_piece_of_short_words_alone_is_said_as_not_searched(tmp_path):
    """Forty two-character words, then `migration`: the first piece names no subject, so it searched
    nothing, while the briefing said the whole prompt was searched (the sweep before 0.23.0, #590). Only
    the piece that names one is searched, and the words left out are named."""
    short = " ".join(f"{c}{d}" for c in "qxzv" for d in "0123456789")
    task = short + " migration"
    assert [bool(core.briefing_terms(p)) for p in core.task_pieces(task)] == [False, True]
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    core.record(s, id="mig", type="Rule", scope="org", title="migrations run in a transaction",
                symptom="a migration", fix="wrap it", triggers="migration transaction")
    out = core.check(s, "r", task, decision="tiered", warm=False)
    assert out["pieces"] == 1 and out["unsearched"]["count"] == 40
    assert out["unsearched"]["words"] == short.split()[:core.UNSEARCHED_NAMED]
    text = core.render_check_for_agent(out)
    assert "searched whole" not in text and "40 word(s) were not searched" in text and "q0, q1" in text
    assert "and 28 more" in text and [e["id"] for e in out["also_matched"]] == ["mig"]
    compact = core.render_actions_only(out)                  # --compact says it too (CodeRabbit)
    assert "40 word(s) were not searched" in compact and "q0, q1" in compact
    none = core.check(s, "r", short + " " + " ".join(f"w{d}" for d in range(10)), decision="tiered", warm=False)
    assert none["pieces"] == 0 and none["unsearched"]["count"] == 50 and core.search_cut_note(none) is None
    assert "nothing was searched" in core.render_check_for_agent(none)
    assert "unsearched" not in core.check(s, "r", "add a migration " + _words(60), decision="tiered", warm=False)


def test_the_warm_model_is_not_asked_for_a_store_with_no_vectors_and_keeps_nothing(monkeypatch, tmp_path):
    """With warm asked for explicitly, a long prompt's pieces were embedded for a store with no warm
    vectors; cosines() then refused before taking them, the call was wasted, and every piece's vector or
    error stayed for the life of the process (the sweep before 0.23.0, #594). A piece with no subject was
    embedded and never taken either. The lessons' own requests (warm.refresh) are not the pieces'."""
    calls = []

    def embed(texts, kind, *, timeout=warm.TIMEOUT_S):
        calls.extend([list(texts)] if kind == "query" else [])
        return [[1.0] * warm.DIM for _ in texts]
    monkeypatch.setattr(warm, "embed", embed)
    monkeypatch.setattr(warm, "_PRIMED", {})
    s = _store(tmp_path)
    task = "add a refund endpoint for the ledger. " + _words(60, "filler") + " then verify the webhook signature."
    out = core.check(s, "r", task, decision="tiered", warm=True)
    assert out["pieces"] == 2 and calls == [] and warm._PRIMED == {}
    monkeypatch.setattr(s, "has_embeddings", lambda model: True)
    monkeypatch.setattr(s, "embeddings", lambda model: [("late", "h", b"\x00\x00\x80\x3f" * warm.DIM)])
    short = " ".join(f"{c}{d}" for c in "qxzv" for d in "0123456789")
    core.check(s, "r", short + " then verify the webhook signature.", decision="tiered", warm=True)
    assert len(calls) == 1 and all(core.briefing_terms(t) for t in calls[0]), calls
    assert warm._PRIMED == {}
