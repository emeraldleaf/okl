"""#413's next repositories: the screen and the seeded pick, with GitHub stood in for."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "evals"), str(REPO / "src")]
import public_repeats_screen as s  # noqa: E402


def _pr(n, *firsts):
    """A merged pull request by `bo` whose review threads open with these (login, body) comments."""
    return {"number": n, "createdAt": "2026-11-01T00:00:00Z", "mergedAt": "2026-11-02T00:00:00Z", "baseRefOid": "b",
            "author": {"login": "bo", "__typename": "User"},
            "reviewThreads": {"nodes": [{"isOutdated": False, "path": "a.c", "line": 1, "comments": {"nodes": [{
                "author": {"login": who, "__typename": "Bot" if who.endswith("[bot]") else "User"}, "body": body,
                "createdAt": "2026-11-01T01:00:00Z", "url": f"https://example.invalid/{n}/{i}", "diffHunk": "@@",
                "originalCommit": {"oid": "c"}}]}} for i, (who, body) in enumerate(firsts)]}}


ASKS = "please check the return value of malloc here before using the buffer"


@pytest.fixture
def github(monkeypatch):
    """Every repository in the pool exists, is MIT and no fork; `sizes` sets one's pull requests, merged count and
    sample. By default each passes: 2,000 pull requests, 800 merged, and one kept thread on each of four."""
    sizes = {}

    def gh(args):
        repo = args[1].removeprefix("repos/")
        return json.dumps({"fork": False, "archived": False, "licence": sizes.get(repo, {}).get("licence", "MIT")})

    def graphql(query, **v):
        repo = v["q"].split()[0].removeprefix("repo:")
        got = sizes.get(repo, {})
        if query == s.COUNT:
            return {"search": {"issueCount": got.get("merged", 800) if "is:merged" in v["q"] else got.get("prs", 2_000)}}
        sample = got.get("sample", [_pr(i, ("al", ASKS)) for i in range(4)])
        return {"search": {"nodes": sample}}
    monkeypatch.setattr(s.pr, "gh", gh)
    monkeypatch.setattr(s.pr, "graphql", graphql)
    monkeypatch.setattr(s.pr, "unknown", lambda repo: None)
    return sizes


def test_the_order_is_drawn_from_the_seed_not_the_alphabet_or_the_pool():
    """The languages' and candidates' order comes from the seed alone: not the pool's order, not the alphabet."""
    langs = list(s.POOL)
    assert s.seeded(langs) == s.seeded(list(reversed(langs)))
    assert s.seeded(langs) not in (langs, sorted(langs))


def test_a_repository_fails_for_each_rule_it_breaks_and_says_which(github):
    """Each broken rule is named, and the sample keeps only what the dry run keeps: no author, bot or trivial reply."""
    github["a/b"] = {"licence": "AGPL-3.0", "prs": 900, "merged": 2_000,
                     "sample": [_pr(1, ("bo", ASKS)), _pr(2, ("ci[bot]", ASKS)), _pr(3, ("al", "lgtm"))]}
    r = s.screen("a/b")
    assert not r["passes"] and r["sample_kept"] == 0
    assert [w.split()[0] for w in r["why_not"]] == ["licence", "900", "2000", "0.0"]
    assert s.screen("c/d")["passes"]


def test_one_repository_a_language_first_then_the_next_in_the_same_order(github, monkeypatch):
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


def test_the_receipt_names_repositories_and_counts_only_and_is_usable_with_ten(github, monkeypatch, tmp_path):
    """The receipt holds names and counts, no reviewer's words, and is not usable when the pool gives too few."""
    (tmp_path / "evals" / "results").mkdir(parents=True)
    monkeypatch.setattr(s, "REPO", tmp_path)
    monkeypatch.setattr(s.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda r: r)})())
    assert s.main([]) == 0
    [path] = list((tmp_path / "evals" / "results").glob("public-repeats-screen-*.json"))
    receipt = json.loads(path.read_text())
    assert receipt["usable"] and len(receipt["picked"]) == s.NEED
    assert len({receipt["screened"][r]["language"] for r in receipt["picked"]}) == s.NEED
    assert "malloc" not in path.read_text() and "example.invalid" not in path.read_text()
    for lang in list(s.POOL)[:3]:
        for repo in s.POOL[lang]:
            github[repo] = {"merged": 10}
    monkeypatch.setattr(s, "NEED", 34)                                          # more than the pool can give
    assert s.main([]) == 2
