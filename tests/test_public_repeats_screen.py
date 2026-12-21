"""#413's next repositories: the screen and the seeded pick, with GitHub stood in for."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "evals"), str(REPO / "src")]
import public_repeats_screen as s  # noqa: E402

ASKS = "please check the return value of malloc here before using the buffer"


def _thread(n, i, who, body):
    return {"isOutdated": False, "path": "a.c", "line": 1, "comments": {"nodes": [{
        "author": {"login": who, "__typename": "Bot" if who.endswith("[bot]") else "User"}, "body": body,
        "createdAt": "2026-11-01T01:00:00Z", "url": f"https://example.invalid/{n}/{i}", "diffHunk": "@@",
        "originalCommit": {"oid": "c"}}]}}


def _pr(n, *firsts, threads_key="threads"):
    """A merged pull request by `bo` whose review threads open with these (login, body) comments."""
    threads = [_thread(n, i, who, body) for i, (who, body) in enumerate(firsts)]
    return {"number": n, "createdAt": "2026-11-01T00:00:00Z", "mergedAt": "2026-11-02T00:00:00Z", "baseRefOid": "b",
            "author": {"login": "bo", "__typename": "User"},
            threads_key: {"nodes": threads} if threads_key == "reviewThreads" else threads}


@pytest.fixture
def github(monkeypatch, tmp_path):
    """Every repository exists, is MIT and no fork; `sizes` sets one's pull requests, merged count and its year's pull
    requests. By default each passes: 2,000 pull requests, 800 merged, one kept thread on each of four. Mines are
    counted in `sizes["mined"]`."""
    sizes = {"mined": []}

    def gh(args):
        if args[1] == "rate_limit":
            return json.dumps({"remaining": 5_000, "reset": 0})
        repo = args[1].removeprefix("repos/")
        return json.dumps({"fork": False, "archived": False, "licence": sizes.get(repo, {}).get("licence", "MIT")})

    def graphql(query, **v):
        repo = v["q"].split()[0].removeprefix("repo:")
        got = sizes.get(repo, {})
        if query == s.COUNT:
            return {"search": {"issueCount": got.get("merged", 800) if "is:merged" in v["q"] else got.get("prs", 2_000)}}
        return {"search": {"nodes": [_pr(i, ("al", ASKS), threads_key="reviewThreads") for i in range(2)]
                           + [_pr(9, threads_key="reviewThreads")]}}

    def mine(repo):
        sizes["mined"].append(repo)
        prs = sizes.get(repo, {}).get("year", [_pr(i, ("al", ASKS)) for i in range(4)])
        found = sizes.get(repo, {}).get("found", len(prs))
        return {"repo": repo, "windows": [{"created": "x", "found": found, "read": len(prs)}], "prs": prs}
    monkeypatch.setattr(s.pr, "gh", gh)
    monkeypatch.setattr(s.pr, "graphql", graphql)
    monkeypatch.setattr(s.pr, "mine", mine)
    monkeypatch.setattr(s.pr, "unknown", lambda repo: None)
    monkeypatch.setattr(s.pr, "PRIVATE", tmp_path / "private")
    monkeypatch.setattr(s, "REPO", tmp_path)
    monkeypatch.setattr(s.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda r: r)})())
    (tmp_path / "evals" / "results").mkdir(parents=True)
    return sizes


def test_the_order_is_drawn_from_the_seed_not_the_alphabet_or_the_pool():
    """The languages' and candidates' order comes from the seed alone: not the pool's order, not the alphabet."""
    langs = list(s.POOL)
    assert s.seeded(langs) == s.seeded(list(reversed(langs)))
    assert s.seeded(langs) not in (langs, sorted(langs))


def test_a_repository_fails_for_each_rule_it_breaks_and_says_which(github):
    """Each broken sources or size rule is named; review is measured after, over the year, as the dry run keeps
    threads: not the author's own, a bot's or a trivial reply."""
    github["a/b"] = {"licence": "AGPL-3.0", "prs": 900, "merged": 3_001}
    r = s.screen("a/b")
    assert not r["passes"] and [w.split()[0] for w in r["why_not"]] == ["licence", "900", "3001"]
    github["g/h"] = {"merged": 3_000}                                          # the band, widened, holds its ends
    github["i/j"] = {"merged": 499}
    assert s.screen("g/h")["passes"] and not s.screen("i/j")["passes"]
    assert s.screen("c/d")["passes"] and github["mined"] == []                 # the screen alone mines nothing
    github["e/f"] = {"year": [_pr(1, ("bo", ASKS)), _pr(2, ("ci[bot]", ASKS)), _pr(3, ("al", "lgtm")), _pr(4)]}
    assert s.reviewed("e/f") == {"merged_read": 4, "kept": 0, "kept_per_pr": 0.0, "read_short": []}
    assert s.reviewed("c/d")["kept_per_pr"] == 1.0


def test_one_repository_a_language_first_then_the_next_in_the_same_order(monkeypatch):
    """Each language gives its first passing candidate before any gives a second, all in the seeded order."""
    monkeypatch.setattr(s, "NEED", 3)
    pool = {"X": ("x/1", "x/2"), "Y": ("y/1", "y/2"), "Z": ("z/1", "z/2")}
    monkeypatch.setattr(s, "POOL", pool)
    screened = {r: {"passes": True} for rs in pool.values() for r in rs}
    picked = s.pick(screened)
    assert sorted(r.split("/")[0] for r in picked) == ["x", "y", "z"]          # one a language
    assert picked == [s.seeded(list(pool[lang]))[0] for lang in s.seeded(list(pool))]
    for r in ("y/1", "y/2", "z/1", "z/2"):
        screened[r]["passes"] = False                                          # one language left: it gives two
    assert s.pick(screened) == s.seeded(["x/1", "x/2"])


def test_the_receipt_holds_names_and_counts_and_the_first_measure_beside_the_year(github, monkeypatch, tmp_path):
    """Usable with ten picked, one a language; the pilot's three show the first measure beside the year's; no
    reviewer's words; a repository mined whole is not mined again; too few passing is not usable."""
    assert s.main([]) == 0
    [path] = list((tmp_path / "evals" / "results").glob("public-repeats-screen-*.json"))
    receipt = json.loads(path.read_text())
    assert receipt["usable"] and len(receipt["picked"]) == s.NEED
    assert len({receipt["screened"][r]["language"] for r in receipt["picked"]}) == s.NEED
    assert receipt["pilot_first_measure_beside_the_window"]["django/django"] == {
        "sampled": 0.67, "merged_read": 4, "kept": 4, "kept_per_pr": 1.0, "read_short": []}
    assert "malloc" not in path.read_text() and "example.invalid" not in path.read_text()
    every = sum(len(v) for v in s.POOL.values()) + len(s.pr.REPOS)
    assert len(github["mined"]) == every
    path.unlink()
    for lang in list(s.POOL)[:3]:
        for repo in s.POOL[lang]:
            github[repo] = {"year": [_pr(1), _pr(2)]}                            # mined already: still 1.0 a PR
            s.pr.mined_file(repo).unlink()                                      # so these are mined again, with none
    monkeypatch.setattr(s, "NEED", 34)
    assert s.main([]) == 2 and len(github["mined"]) == every + 9


def test_a_ratio_rounded_up_to_the_bar_or_a_month_read_short_fails_the_review(github, tmp_path):
    """249 kept threads over 500 merged pull requests is under 0.5 though it shows 0.5, and 250 is not; a month read
    short fails, since its unread pull requests are not counted (CodeRabbit, on §4ca's screen)."""
    (under, at), short = list(s.POOL.values())[0][:2], list(s.POOL.values())[1][0]
    year = lambda kept: [_pr(i, ("al", ASKS)) for i in range(kept)] + [_pr(i) for i in range(kept, 500)]  # noqa: E731
    github[under], github[at], github[short] = {"year": year(249)}, {"year": year(250)}, {"found": 5}
    assert s.main([]) == 0
    [path] = list((tmp_path / "evals" / "results").glob("public-repeats-screen-*.json"))
    got = json.loads(path.read_text())["screened"]
    assert got[under]["kept_per_pr"] == 0.5 and not got[under]["passes"] and got[at]["passes"]
    assert got[under]["why_not"] == ["249 review threads kept over 500 merged pull requests in the window, under 0.5 "
                                     "a pull request"]
    assert not got[short]["passes"] and got[short]["why_not"][0].startswith("months read short (x)")
    assert s.review_why_not({"kept": 0, "merged_read": 0, "kept_per_pr": 0.0, "read_short": []})   # none read: fails


def test_a_mine_the_hourly_limit_stops_waits_for_the_reset_and_starts_again(github, monkeypatch):
    """grpc/grpc's mine ran past the budget the screen waited for: such a mine waits and is mined again, and any
    other failure, or a third limit, is raised."""
    waits, real = [], s.pr.mine
    monkeypatch.setattr(s, "wait_for_budget", lambda points=s.BUDGET: waits.append(points))
    monkeypatch.setattr(s, "after_limit", lambda: waits.append("limit"))
    calls = iter([s.pr.GhError("gh api graphql: API rate limit exceeded for user ID 1."), None])

    def mine(repo):
        e = next(calls)
        if e:
            raise e
        return real(repo)
    monkeypatch.setattr(s.pr, "mine", mine)
    assert s.reviewed("g/h")["kept_per_pr"] == 1.0 and waits == [s.BUDGET, "limit", s.BUDGET]
    monkeypatch.setattr(s.pr, "mine", lambda repo: (_ for _ in ()).throw(s.pr.GhError("gh api graphql: Bad credentials")))
    with pytest.raises(s.pr.GhError):
        s.reviewed("i/j")


def test_the_screens_own_queries_wait_for_the_reset_too(github, monkeypatch):
    """A second run found the hour's budget spent before its first mine: a count the limit stops waits and asks
    again, and another failure is raised."""
    waits, real = [], s.pr.graphql
    monkeypatch.setattr(s, "after_limit", lambda: waits.append("limit"))
    failures = [s.pr.GhError("gh: API rate limit already exceeded for user ID 1.")]

    def graphql(query, **v):
        if failures:
            raise failures.pop()
        return real(query, **v)
    monkeypatch.setattr(s.pr, "graphql", graphql)
    assert s.count("repo:k/l is:pr") == 2_000 and waits == ["limit"]
    failures.append(s.pr.GhError("gh api graphql: Bad credentials"))
    with pytest.raises(s.pr.GhError):
        s.count("repo:k/l is:pr")


def test_a_limit_waits_for_the_hourly_reset_in_steps_against_the_clock(monkeypatch, capsys):
    """GitHub's short limit refused every large mine for over 40 minutes with points left, past waits of one and two
    minutes: a limit now waits for the hour's reset, never less than a minute. The wait is slept in short steps
    against the clock, so a machine that sleeps through the reset goes on when it wakes, not an hour late."""
    clock = {"now": 1_000.0}
    slept: list[float] = []

    def sleep(n):
        slept.append(n)
        clock["now"] += n
    monkeypatch.setattr(s.time, "time", lambda: clock["now"])
    monkeypatch.setattr(s.time, "sleep", sleep)
    monkeypatch.setattr(s, "graphql_left", lambda: {"remaining": 2_891, "reset": 1_000 + 1_500})
    s.after_limit()
    assert clock["now"] == 2_505 and max(slept) <= s.STEP and "25 min" in capsys.readouterr().out
    monkeypatch.setattr(s, "graphql_left", lambda: {"remaining": 2_891, "reset": 0})     # the reset has passed
    clock["now"], slept[:] = 5_000.0, []
    s.after_limit()
    assert clock["now"] == 5_000 + s.LIMIT_PAUSE
    clock["now"], slept[:] = 0.0, []

    def sleep_through(n):                                                      # the machine sleeps for an hour
        slept.append(n)
        clock["now"] += 3_600
    monkeypatch.setattr(s.time, "sleep", sleep_through)
    s.sleep_until(600)
    assert slept == [s.STEP]                                                   # one step, then on: no hour more


def test_the_paid_steps_run_on_the_screens_pick_and_no_other():
    """pr.MORE is what the screen's committed receipt picked, in its order: the paid harness runs §4ca on no
    repository the screen did not pick (REPORT §4ca's third amendment runs the seven it found)."""
    receipt = json.loads((REPO / "evals" / "results" / "public-repeats-screen-20261221-0807.json").read_text())
    assert receipt["section"] == "4ca" and tuple(receipt["picked"]) == s.pr.MORE
