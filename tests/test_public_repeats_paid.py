"""#413's pilot, the paid first stage: the filter and the judge, with the model and GitHub stood in for."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "evals"), str(REPO / "src")]
import public_repeats_paid as p  # noqa: E402

SAFETY = "this unsafe block needs a safety comment explaining why the pointer stays valid"


def _comment(body, at, *, outdated=True, path="src/a.rs"):
    return {"isOutdated": outdated, "path": path, "line": 1, "comments": {"nodes": [{
        "author": {"login": "secret-login", "__typename": "User"}, "body": body, "createdAt": at,
        "url": f"https://example.invalid/{at}", "diffHunk": "@@ -1 +1 @@\n+x", "originalCommit": {"oid": "c1"}}]}}


def _pr(number, created, *threads):
    return {"number": number, "createdAt": created, "mergedAt": created, "baseRefOid": "base",
            "author": {"login": "bo", "__typename": "User"}, "threads": list(threads)}


class _Guard:
    def stamp(self, receipt):
        return receipt


@pytest.fixture
def mined(tmp_path, monkeypatch):
    """One repository: an earlier comment the filter passes (PASS), one alike that it does not, a later addressed
    comment that passes, and a later addressed one that does not, most like the earlier one that does not. Every model call is stood in for: the filter
    passes a comment that says PASS, the judge names the first earlier comment it is shown."""
    monkeypatch.setattr(p.pr, "PRIVATE", tmp_path)
    monkeypatch.setattr(p.pr, "REPOS", ("o/n",))
    monkeypatch.setattr(p.pr, "MORE", ())
    for name in ("FILTER_OUT", "JUDGE_OUT", "PRICE_OUT", "PAIRS_OUT"):
        monkeypatch.setattr(p, name, tmp_path / getattr(p, name).name)
    monkeypatch.setattr(p, "REPO", tmp_path)
    (tmp_path / "evals" / "results").mkdir(parents=True)
    monkeypatch.setattr(p.run_guard, "commit", lambda: "abc1234")
    monkeypatch.setattr(p.run_guard, "start", lambda: _Guard())
    mined = {"repo": "o/n", "windows": [], "prs": [
        _pr(1, "2026-01-01T00:00:00Z", _comment(SAFETY + " PASS", "2026-01-02T00:00:00Z")),
        _pr(2, "2026-01-05T00:00:00Z", _comment(SAFETY + " about the pointer staying valid", "2026-01-06T00:00:00Z")),
        _pr(9, "2026-07-01T00:00:00Z", _comment(SAFETY + " again PASS", "2026-07-02T00:00:00Z")),
        _pr(8, "2026-07-05T00:00:00Z", _comment(SAFETY + " staying put once more", "2026-07-06T00:00:00Z"))]}
    (tmp_path / "o__n.json").write_text(json.dumps(mined))
    sent = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        assert effort == p.EFFORT and model in argv and not str(cwd).startswith(str(REPO))
        sent.append((model, text))
        if model == p.FILTER_MODEL:
            body = text.split("COMMENT:")[-1]
            reply = "no json" if "NEVER" in body else json.dumps({"lesson": "PASS" in body, "line": "keep it"})
        else:           # the judge names the first earlier comment shown that says PASS, wherever it is shown
            blocks = text.split("\nEARLIER ")[1:]
            reply = json.dumps({"same": next((b.split(",", 1)[0] for b in blocks if "PASS" in b), "none"),
                                "why": "the same request"})
        return {"result": reply, "cost_usd": 0.01, "models": [model], "error": None,
                "input_tokens": {model: 900}, "context_window": {model: 1_000_000},
                "output_tokens": {model: 40}}
    monkeypatch.setattr(p.sb, "ask", ask)
    return sent


def test_neither_step_runs_on_the_model_of_the_review_it_labels(mined, monkeypatch):
    """The review under test runs on Sonnet: a filter or judge on it would grade its own model (qz_judge_self)."""
    assert p.REVIEW_MODEL not in (p.FILTER_MODEL, p.JUDGE_MODEL)
    monkeypatch.setattr(p, "JUDGE_MODEL", p.REVIEW_MODEL)
    assert p.main(["filter", "o/n"]) == 2 and mined == [] and not p.FILTER_OUT.exists()


def test_nothing_is_sent_from_uncommitted_or_unnamed_code(mined, monkeypatch):
    """A row must say what code it ran, and the score counts no answer from uncommitted code: such a run is refused
    before any call, not paid for and thrown away."""
    for commit in ("abc1234+dirty", None):
        monkeypatch.setattr(p.run_guard, "commit", lambda c=commit: c)
        assert p.main(["filter", "o/n"]) == 2 and p.main(["price", "o/n"]) == 2
    assert mined == [] and not list(p.REPO.glob("evals/results/*"))


def test_the_answers_are_read_strictly():
    """A filter answer counts only as a yes with its line or a plain no; a judge answer only as "none", "unsure" or
    the number of an earlier comment it was shown. Anything else is no answer, and the call gets its one more try."""
    assert p.read_filter('so {"lesson": true, "line": "  keep  it  "}') == (True, "keep it")
    assert p.read_filter('{"lesson": false, "line": "ignored"}') == (False, "")
    assert p.read_filter('{"lesson": true, "line": ""}') == p.read_filter('{"lesson": "yes"}') == (None, "")
    assert p.read_judge('{"same": "2", "why": "w"}', 3) == (2, "w") and p.read_judge('{"same": "None"}', 3)[0] == "none"
    assert p.read_judge('{"same": " Unsure", "why": "w"}', 3) == ("unsure", "w")
    for bad in ('{"same": 4}', '{"same": 0}', '{"same": true}', '{"same": "EARLIER 1"}', "no json"):
        assert p.read_judge(bad, 3) == (None, "")


def test_the_judge_waits_for_the_filter_and_sees_only_comments_that_passed_it(mined):
    """Until every filter call has an answer the judge is refused, calling nothing. Then a later comment is judged
    only if it passed, against the earlier comments that passed: here one call, shown the first comment and not the
    second, alike as it is."""
    assert p.main(["judge", "o/n"]) == 2 and mined == []
    assert p.main(["filter", "o/n"]) == 0 and len(mined) == 4
    assert p.main(["judge", "o/n"]) == 0
    judged = [text for model, text in mined if model == p.JUDGE_MODEL]
    assert len(judged) == 1 and "again PASS" in judged[0] and SAFETY + " PASS" in judged[0]
    assert "staying" not in judged[0] and "once more" not in judged[0]
    assert p.main(["judge", "o/n"]) == 0 and len(mined) == 5          # answered: not asked again


def test_an_answer_counts_only_for_the_prompt_its_call_sends_today(mined, monkeypatch):
    """A row binds the hash of the prompt it read. Once a prompt changes, its old answer counts for nothing and the
    call is asked again; the old row's cost is kept beside the receipt's."""
    assert p.main(["filter", "o/n"]) == 0
    monkeypatch.setattr(p.pr, "FILTER", p.pr.FILTER + "\nOne more sentence.\n")
    plan, _ = p.filter_plan(["o/n"])
    got, left_out = p.counted(p.FILTER_OUT, plan)
    assert got == {} and left_out == 4
    assert p.main(["filter", "o/n"]) == 0 and len(mined) == 8


def test_the_score_is_counts_only_and_not_usable_until_every_call_answered(mined, capsys):
    """Before the judge runs the score says RESULTS NOT USABLE; after, its receipt holds counts and no reviewer's
    words or links, and the accepted pairs go to the private file."""
    assert p.main(["filter", "o/n"]) == 0
    assert p.main(["score", "o/n"]) == 2 and "RESULTS NOT USABLE" in capsys.readouterr().err
    assert p.main(["judge", "o/n"]) == 0 and p.main(["score", "o/n", "--receipt"]) == 0
    [path] = list(p.REPO.glob("evals/results/public-repeats-stage-a-*.json"))
    receipt = json.loads(path.read_text())
    assert receipt["usable"] is True and receipt["run_commits"] == ["abc1234"]
    assert receipt["per_repo"]["o/n"].items() >= {"kept": 4, "passed": 2, "later_addressed": 2, "later_passed": 1,
                                                 "judged": 1, "accepted": 1, "pairs": 1, "lessons": 1}.items()
    assert receipt["api_priced_usd"] == {"filter": 0.04, "judge": 0.01} and receipt["reading"]["band"] == "stop"
    text = path.read_text()
    assert "example.invalid" not in text and "safety" not in text and "secret-login" not in text
    pairs = json.loads(p.PAIRS_OUT.read_text())
    assert [a["earlier"] for a in pairs["capped"]] == ["https://example.invalid/2026-01-02T00:00:00Z"]


def test_a_step_answered_by_two_models_is_not_usable(mined, capsys):
    """A run resumed in a later sitting can reach a newer model under the same alias: the score then refuses, since a
    series that changed its judge part way compares nothing (n_473aec369b25)."""
    assert p.main(["filter", "o/n"]) == 0 and p.main(["judge", "o/n"]) == 0
    assert p.main(["score", "o/n"]) == 0
    rows = [json.loads(line) for line in p.FILTER_OUT.read_text().splitlines()]
    rows[0]["models"] = ["claude-haiku-6"]
    p.FILTER_OUT.write_text("".join(json.dumps(r) + "\n" for r in rows))
    capsys.readouterr()
    assert p.main(["score", "o/n"]) == 2
    assert "more than one model" in capsys.readouterr().err


def test_a_rerun_with_more_shown_keeps_apart_and_says_what_it_left_out(mined, monkeypatch, tmp_path, capsys):
    """§4bz reruns §4by's judge with more shown, a number a pre-registration names: the filter's answers are reused,
    the rerun's rows, pairs and receipt are its own, each receipt says how many earlier comments that passed were
    shown and how many were left out, and the rerun's pairs are set beside §4by's on the same later comments."""
    monkeypatch.setattr(p, "SHOWN", 1)
    monkeypatch.setattr(p, "RUNS", {1: "4by", 2: "4bz"})
    data = json.loads((tmp_path / "o__n.json").read_text())
    data["prs"].append(_pr(3, "2026-01-10T00:00:00Z", _comment(SAFETY + " PASS too", "2026-01-11T00:00:00Z")))
    (tmp_path / "o__n.json").write_text(json.dumps(data))
    with pytest.raises(SystemExit):
        p.main(["judge", "o/n", "--shown", "7"])                    # no pre-registration names seven
    assert p.main(["filter", "o/n"]) == 0 and p.main(["judge", "o/n"]) == 0
    assert p.main(["judge", "o/n", "--shown", "2"]) == 0
    assert sum(1 for model, _ in mined if model == p.FILTER_MODEL) == 5         # the filter was asked once
    rerun = [json.loads(line) for line in p.judge_out(2).read_text().splitlines()]
    assert p.judge_out(2) != p.JUDGE_OUT and len(rerun) == 1 and len(rerun[0]["shown"]) == 2
    [first] = [json.loads(line) for line in p.JUDGE_OUT.read_text().splitlines()]
    by_rank = [dict(zip(row["rank"], row["shown"], strict=True)) for row in (first, rerun[0])]
    assert by_rank[0][1] == by_rank[1][1]                                      # §4by's shown come first
    assert p.main(["score", "o/n", "--receipt"]) == 0 and p.main(["score", "o/n", "--receipt", "--shown", "2"]) == 0
    [base] = list(p.REPO.glob("evals/results/public-repeats-stage-a-2*.json"))
    [more] = list(p.REPO.glob("evals/results/public-repeats-stage-a-shown-2-*.json"))
    base, more = json.loads(base.read_text()), json.loads(more.read_text())
    assert (base["section"], base["shown"], base["against_4by"]) == ("4by", 1, None)
    assert base["per_repo"]["o/n"].items() >= {"candidates_shown": 1, "candidates_left_out": 1}.items()
    assert (more["section"], more["shown"]) == ("4bz", 2)
    assert more["per_repo"]["o/n"].items() >= {"candidates_shown": 2, "candidates_left_out": 0, "accepted": 1}.items()
    both = more["against_4by"]
    assert both["settled"] and both["answered_in_both"] == 1 and sum(both[k] for k in p.COMPARED) == 1
    assert both["judge_models"] == ["claude-opus-5-5"] and both["reading"]["band"] == "stop"
    assert more["reaches_the_set_for_less"] == 1                               # the same cost: the fewer shown
    assert sum(more["accepted_by_rank_and_score"].values()) == more["per_repo"]["o/n"]["accepted"]
    assert p.pairs_out(2).exists() and p.pairs_out(2) != p.PAIRS_OUT
    assert p.main(["price", "o/n", "--shown", "2"]) == 0                       # the judge alone is priced again
    [priced] = list(p.REPO.glob("evals/results/public-repeats-price-shown-2-*.json"))
    priced = json.loads(priced.read_text())
    assert priced["section"] == "4bz" and "judge" in priced and "filter" not in priced and priced["calls"] == 1
    rows = [{**json.loads(line), "models": ["claude-opus-6"]} for line in p.judge_out(2).read_text().splitlines()]
    p.judge_out(2).write_text("".join(json.dumps(r) + "\n" for r in rows))
    capsys.readouterr()
    assert p.main(["score", "o/n", "--shown", "2"]) == 2                       # another judge than §4by's compares nothing
    assert "is not §4by's" in capsys.readouterr().err
    p.judge_out(2).write_text("".join(json.dumps({**r, "models": ["claude-opus-5-5"]}) + "\n" for r in rows))
    base_rows = [{**json.loads(line), "okl_commit": "abc1234+dirty"} for line in p.JUDGE_OUT.read_text().splitlines()]
    p.JUDGE_OUT.write_text("".join(json.dumps(r) + "\n" for r in base_rows))
    assert p.main(["score", "o/n", "--shown", "2"]) == 2                       # nor does a §4by that is not usable
    assert "§4by's judge is not usable" in capsys.readouterr().err


def test_the_usage_names_each_number_shown_a_pre_registration_names():
    """The module's usage says which section each run falls under, read from section() on every set of repositories a
    section names: a number added to RUNS, or a set section() maps, without its line in the usage fails here."""
    sets = [list(p.pr.REPOS), list(p.pr.MORE), list(p.pr.REPOS) + list(p.pr.MORE)]
    named = {(shown, sec) for shown in p.RUNS for repos in sets if (sec := p.section(repos, shown))}
    assert {sec for _, sec in named} == {*p.RUNS.values(), "4ca"}
    for shown, sec in named:
        assert f"{shown} is §{sec}" in p.__doc__, (shown, sec)


def test_a_run_no_pre_registration_names_is_refused_before_any_call(mined, monkeypatch, capsys):
    """The pilot's repositories run at 3 or 10 shown; §4ca's ten only at 3, and only once the screen named them."""
    assert p.main(["filter", "o/n", "x/y"]) == 2 and mined == []
    assert "no pre-registration names" in capsys.readouterr().err
    monkeypatch.setattr(p.pr, "MORE", ("x/y",))
    assert p.section(["o/n", "x/y"], 3) == "4ca" and p.section(["x/y"], 3) == "4ca"
    assert p.section(["x/y"], 10) is None and p.section(["o/n"], 10) == "4bz" and p.section(["o/n"], 3) == "4by"


def _judged(url, ranks):
    """A planned judge call on `url` showing the earlier comments ranked `ranks`, best first; the comment at rank r is
    the same comment in every call."""
    return {"kind": "judge", "repo": "o/n", "url": url, "at": "2026-07-01T00:00:00Z",
            "shown": [f"e{r}" for r in ranks], "by": ["words"] * len(ranks), "rank": list(ranks),
            "score": [0.3] * len(ranks)}


def test_a_rerun_is_set_beside_4by_on_the_comments_both_answered_and_each_kind_is_counted_once():
    """Every kind `compare` counts, one later comment each (two for neither), with §4by shown three and the rerun
    five: an answer moved within §4by's three is told apart from one past them, and a call with no answer in one run
    is no pair turned down."""
    said = {   # later comment: (§4by's answer, the rerun's), a rank or "none"/"unsure"; None is no answer
        "same": (1, 1), "within": (1, 2), "past": (2, 5), "dropped": (1, "none"), "new_within": ("none", 3),
        "new_past": ("unsure", 4), "neither": ("none", "none"), "neither_unsure": ("none", "unsure"),
        "unanswered_now": (1, None), "unanswered_4by": (None, 4)}
    base_plan = [{**_judged(u, (1, 2, 3)), "prompt_sha256": f"{u}-3"} for u in said]
    plan = [{**_judged(u, (1, 2, 3, 4, 5)), "prompt_sha256": f"{u}-{3 if u == 'same' else 5}"} for u in said]
    base_got = {p.ident(c): {"same": said[c["url"]][0]} for c in base_plan if said[c["url"]][0] is not None}
    got = {p.ident(c): {"same": said[c["url"]][1]} for c in plan if said[c["url"]][1] is not None}
    assert p.compare(base_plan, base_got, plan, got) == {
        "answered_in_both": 8, "same_pair": 1, "other_earlier_within": 1, "other_earlier_past": 1, "only_4by": 1,
        "only_now_within": 1, "only_now_past": 1, "no_pair_in_both": 2, "4by_pairs_with_no_answer_now": 1,
        "same_prompt": 1, "same_prompt_same_answer": 1}


def test_the_receipt_says_which_number_shown_reaches_the_set_for_less():
    """Ten shown costs more a repository than three, so a better band at ten can still cost more over the
    repositories it needs: at §4by's $30 for three, ten at $72 is dearer even at #413's floor of eight."""
    three, ten = p.reading(73, 63, 3, 30.0), p.reading(300, 100, 3, 72.0)
    assert three["band"] == "costly" and ten["band"] == "go" and ten["repos_needed"] == 8
    assert p.for_less(ten, three, 10) == 3
    assert p.for_less(p.reading(300, 100, 3, 30.0), three, 10) == 10
    assert p.for_less(p.reading(73, 63, 3, 30.0), three, 10) == 3              # a tie goes to the fewer shown
    assert p.for_less(p.reading(0, 0, 3, 72.0), p.reading(0, 0, 3, 30.0), 10) is None


def test_a_lesson_keeps_its_three_earliest_pairs():
    """#413 counts at most three pairs a lesson, so one lesson repeated often cannot fill the set: the three later
    comments left first are kept."""
    accepted = [{"earlier": "e", "later": f"l{i}", "later_at": f"2026-07-0{9 - i}"} for i in range(5)]
    accepted.append({"earlier": "f", "later": "m", "later_at": "2026-08-01"})
    kept = p.capped(accepted)
    assert sorted(a["later"] for a in kept if a["earlier"] == "e") == ["l2", "l3", "l4"] and len(kept) == 4


def test_the_reading_names_the_repositories_needed_and_its_band():
    """At the pilot's yield a repository, #413's 300 pairs and 100 lessons over 8 repositories at least: go at 12 or
    fewer, costly at 30 or fewer, stop past that or with no pair."""
    assert p.reading(150, 60, 3, 30.0).items() >= {"repos_needed": 8, "band": "go", "stage_a_usd_over_them": 80.0}.items()
    assert p.reading(75, 25, 3, 30.0)["repos_needed"] == 12 and p.reading(75, 24, 3, 30.0)["band"] == "costly"
    assert p.reading(30, 10, 3, 30.0)["band"] == "costly" and p.reading(29, 29, 3, 30.0)["band"] == "stop"
    assert p.reading(0, 0, 3, 30.0).items() >= {"repos_needed": None, "band": "stop"}.items()


def test_the_price_check_keeps_its_calls_apart_and_writes_a_receipt(mined, monkeypatch):
    """Three calls of each kind, drawn with a fixed seed, into a file no run reads; the judge's from the plan with
    every comment passing, since no filter answer exists yet. Its receipt estimates the whole stage."""
    monkeypatch.setattr(p, "PRICE_CALLS", 1)
    assert p.main(["price", "o/n"]) == 0
    assert sorted(m for m, _ in mined) == sorted([p.FILTER_MODEL, p.JUDGE_MODEL]) and not p.FILTER_OUT.exists()
    [path] = list(p.REPO.glob("evals/results/public-repeats-price-*.json"))
    receipt = json.loads(path.read_text())
    assert (receipt["filter"]["answered"], receipt["filter"]["planned_calls"], receipt["judge"]["planned_calls"]) == (1, 4, 2)
    assert receipt["filter"]["by_call"] == 0.04 and receipt["judge"]["by_call"] == 0.02
    assert receipt["stage_a_estimate_usd"] >= 0.06 and receipt["usable"] is not False
    assert "example.invalid" not in path.read_text()


def test_a_call_out_of_tries_settles_as_not_passed_and_one_run_spends_every_try(mined, tmp_path, capsys):
    """A filter call that never gives an answer it can read is asked twice in one run, then settles as not passed
    and is counted; the judge is not held up by it, and the receipt is usable while such calls are 1% or fewer
    (here one of five is not)."""
    mined_file = tmp_path / "o__n.json"
    data = json.loads(mined_file.read_text())
    data["prs"].append(_pr(3, "2026-02-01T00:00:00Z", _comment(SAFETY + " NEVER", "2026-02-02T00:00:00Z")))
    mined_file.write_text(json.dumps(data))
    assert p.main(["filter", "o/n"]) == 0
    assert sum("NEVER" in text for _, text in mined) == p.TRIES
    passed, why = p.filter_passed(["o/n"])
    assert why == "" and len(passed) == 2
    assert p.main(["judge", "o/n"]) == 0 and p.main(["score", "o/n"]) == 2
    err = capsys.readouterr().err
    assert "RESULTS NOT USABLE" in err and "1 of 5 filter calls" in err and "try left" not in err
    assert json.loads(p.PAIRS_OUT.read_text())["capped"]


def test_the_judge_is_shown_its_candidates_in_a_seeded_order_and_each_keeps_its_rank(monkeypatch):
    """Shown best first, the judge's preferred place and the best rank are one figure. The order is drawn from the
    later comment's own link, the same on every run, and each shown comment keeps its rank and score."""
    bodies = ["rename the shared helper", "rename the shared helper", "rename the shared helper", "rename the helper",
              "bump the version number", "typo in this docstring", "rename the shared helper"]
    comments = [{"url": f"u{i}", "at": f"2026-0{i}-02", "pr": i, "pr_created": f"2026-0{i}-01", "addressed": True,
                 "path": "a", "hunk": "", "body": b, "base": "b", "commit": "c"} for i, b in enumerate(bodies, 1)]
    comments[-1] |= {"at": "2026-07-02", "pr_created": "2026-07-01"}
    monkeypatch.setattr(p, "kept", lambda repo: comments)
    orders = set()
    for later in (f"https://example.invalid/{n}" for n in range(12)):
        comments[-1]["url"] = later
        [call], _, _ = p.judge_plan(["o/n"], None)
        assert sorted(call["rank"]) == [1, 2, 3] and len(call["score"]) == 3
        assert p.judge_plan(["o/n"], None)[0][0]["rank"] == call["rank"]
        orders.add(tuple(call["rank"]))
    assert len(orders) > 1


def test_a_point_said_again_and_again_is_one_lesson_dated_from_its_first_saying():
    """Pairs B->A and C->B are one point, first said at A: one lesson, with one cap of three between them."""
    accepted = [{"earlier": "A", "later": "B", "later_at": "1"}, {"earlier": "B", "later": "C", "later_at": "2"},
                {"earlier": "C", "later": "D", "later_at": "3"}, {"earlier": "A", "later": "E", "later_at": "4"},
                {"earlier": "X", "later": "Y", "later_at": "5"}]
    assert [a["lesson"] for a in p.rooted(accepted)] == ["A", "A", "A", "A", "X"]
    assert [a["later"] for a in p.capped(accepted)] == ["B", "C", "D", "Y"]


def test_no_call_keeps_its_session_on_disk(monkeypatch, tmp_path):
    """Each prompt quotes reviewers; claude -p would otherwise keep every session's transcript under ~/.claude."""
    seen = []
    monkeypatch.setattr(p.sb.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or p.sb.subprocess.CompletedProcess(
        cmd, 0, stdout=json.dumps({"result": '{"lesson": false}', "modelUsage": {"claude-haiku-5-5": {}}}), stderr=""))
    monkeypatch.setattr(p.run_guard, "commit", lambda: "abc1234")
    p.one({"kind": "filter", "repo": "o/n", "url": "u"}, "prompt", tmp_path)
    assert seen and p.sb.SESSION_OFF in seen[0]


def test_the_models_are_named_exactly_as_4bys_rows_were_answered():
    """§4by asked `haiku` and `opus`, and an alias can name a newer model between sittings; §4ca, which a usage limit
    may stop and start again, asks the two models §4by's rows record, by their exact names."""
    by = json.loads((REPO / "evals" / "results" / "public-repeats-stage-a-20261220-2031.json").read_text())
    assert by["models"] == {"filter": [p.FILTER_MODEL], "judge": [p.JUDGE_MODEL]}
