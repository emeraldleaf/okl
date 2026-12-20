"""#413's pilot, the part that calls no model: mining, cleaning, pairing and sizing, with GitHub stood in for."""
import importlib.util
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "evals"))
_spec = importlib.util.spec_from_file_location("public_repeats", REPO / "evals" / "public_repeats.py")
assert _spec and _spec.loader
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)


def _comment(*, login="ana", body="Please add a test for the empty case before merging this", at="2026-01-02T00:00:00Z",
             outdated=True, path="src/a.rs", hunk="@@ -1 +1 @@\n+x", commit="c1", url=None):
    return {"isOutdated": outdated, "path": path, "line": 1, "comments": {"nodes": [{
        "author": {"login": login, "__typename": "Bot" if login.endswith("[bot]") else "User"}, "body": body,
        "createdAt": at, "url": url or f"https://example.invalid/{login}/{at}", "diffHunk": hunk,
        "originalCommit": {"oid": commit}}]}}


def _pr(number, created, threads, author="bo"):
    return {"number": number, "createdAt": created, "mergedAt": created, "baseRefOid": "base",
            "author": {"login": author, "__typename": "Bot" if author.endswith("[bot]") else "User"}, "threads": threads}


def test_the_windows_cover_the_lookback_once_each_month_under_the_search_limit():
    """A search returns at most 1,000 pull requests, so the year is read a month at a time, with no day read twice
    and none left out."""
    w = pr.months(date(2025, 12, 19), date(2026, 12, 19))
    assert w[0][0] == date(2025, 12, 19) and w[-1][1] == date(2026, 12, 18) and len(w) == 13
    assert all(b + timedelta(days=1) == c for (_, b), (c, _) in zip(w, w[1:], strict=False))
    assert all((b - a).days < 31 for a, b in w)


def test_mining_reads_every_page_and_every_thread_and_says_when_a_window_reads_short(monkeypatch):
    """Every search page and every page of a PR's threads is read; a window whose search found more PRs than it gave
    back is recorded as read short, never cut silently (lesson no-arbitrary-cap-on-decision-data)."""
    monkeypatch.setattr(pr, "SINCE", date(2026, 1, 1))
    monkeypatch.setattr(pr, "UNTIL", date(2026, 2, 1))
    asked = []

    def graphql(query, **v):
        asked.append(v.get("after"))
        if "search" in query:
            if v["after"] is None:
                return {"search": {"issueCount": 4, "pageInfo": {"hasNextPage": True, "endCursor": "p2"}, "nodes": [
                    {"number": 1, "createdAt": "2026-01-03T00:00:00Z", "reviewThreads": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "t2"}, "nodes": [_comment()]}}]}}
            return {"search": {"issueCount": 4, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [
                {"number": 2, "createdAt": "2026-01-04T00:00:00Z", "reviewThreads": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}, None]}}
        assert v["n"] == 1 and v["after"] == "t2"
        return {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [_comment(login="cy")]}}}}
    monkeypatch.setattr(pr, "graphql", graphql)
    got = pr.mine("o/n")
    assert [p["number"] for p in got["prs"]] == [1, 2] and len(got["prs"][0]["threads"]) == 2
    assert got["windows"] == [{"created": "2026-01-01..2026-01-31", "found": 4, "read": 2}]
    assert asked == [None, "t2", "p2"]


def test_cleaning_keeps_a_persons_request_on_anothers_pr_and_counts_what_each_rule_drops():
    """A bot's PR, a bot or AI reviewer, the PR's author on their own PR, and a comment that asks for nothing are
    dropped and counted; a thread's first comment only is read."""
    mined = {"repo": "o/n", "prs": [
        _pr(1, "2026-01-01T00:00:00Z", [_comment()], author="dependabot[bot]"),
        _pr(2, "2026-01-01T00:00:00Z", [
            _comment(), _comment(login="copilot-pull-request-reviewer"), _comment(login="renovate[bot]"),
            _comment(login="bo"), _comment(body="LGTM!"), _comment(body="nit: typo"),
            {"isOutdated": False, "path": "x", "comments": {"nodes": []}},
            _comment(outdated=False, body="This needs a safety comment explaining why the pointer is valid")]),
    ]}
    kept, dropped = pr.clean(mined)
    assert [(c["pr"], c["login"], c["addressed"]) for c in kept] == [(2, "ana", True), (2, "ana", False)]
    assert dropped == {"a bot's or an AI's pull request": 1, "a bot or an AI reviewer": 2, "the PR's own author": 1,
                       "asks for nothing (trivial or too few words)": 2, "a thread with no comment": 1}
    assert kept[0]["base"] == "base" and kept[0]["commit"] == "c1" and kept[0]["hunk"].startswith("@@")


def test_a_person_whose_login_starts_like_an_ai_service_is_kept_on_both_sides_of_a_pr():
    """An AI service is named by its whole login, never a prefix: django's reviewer claudep, a person, was dropped as
    an AI by `^claude` (review of #413's pilot). A service that comments as a User is still dropped."""
    mined = {"repo": "o/n", "prs": [
        _pr(1, "2026-01-01T00:00:00Z", [_comment(login="claudep"), _comment(login="copilotfan"),
                                         _comment(login="coderabbitai"), _comment(login="Copilot")]),
        _pr(2, "2026-01-01T00:00:00Z", [_comment()], author="codecov-watcher")]}
    kept, dropped = pr.clean(mined)       # copilotfan and codecov-watcher start with a service's login
    assert [(c["pr"], c["login"]) for c in kept] == [(1, "claudep"), (1, "copilotfan"), (2, "ana")]
    assert dropped == {"a bot or an AI reviewer": 2}


def _kept(*rows):
    return [{"repo": "o/n", "pr": n, "pr_created": created, "base": "base", "at": at, "login": "ana", "body": body,
             "path": "src/a.rs", "hunk": "@@", "url": f"u{i}", "addressed": addressed, "commit": "c"}
            for i, (n, created, at, body, addressed) in enumerate(rows)]


def test_a_later_comment_is_paired_only_with_earlier_comments_on_other_prs_links_first():
    """Earlier means left before the later PR was created, on another PR. A shared link comes first, then the most
    alike by words; a later comment that was not addressed is not paired at all."""
    safety = "this unsafe block needs a safety comment explaining why the pointer stays valid"
    comments = _kept(
        (1, "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", safety, True),                          # 0 earlier, alike
        (2, "2026-02-01T00:00:00Z", "2026-02-02T00:00:00Z", "see https://docs.example/x for the rule on panics", True),
        (3, "2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z", "rename this variable to something clearer please", True),
        (9, "2026-07-01T00:00:00Z", "2026-07-02T00:00:00Z", safety + " https://docs.example/x.", True),  # 3 later
        (9, "2026-07-01T00:00:00Z", "2026-07-03T00:00:00Z", safety, True),                        # 4 same PR
        (8, "2026-07-05T00:00:00Z", "2026-07-06T00:00:00Z", safety, True),                        # 5 after PR 9 opened
        (7, "2026-08-01T00:00:00Z", "2026-08-02T00:00:00Z", safety, False),                       # 6 not addressed
    )
    pairs = {p["later"]: p for p in pr.candidates(comments, split=date(2026, 6, 19), until=date(2026, 12, 19), k=3)}
    assert sorted(pairs) == [3, 4, 5]
    got = pairs[3]["earlier"]
    assert [(e["at"], e["by"]) for e in got] == [(1, "link"), (0, "words")]       # 2 shares no word: not listed
    assert all(e["at"] not in (3, 4, 5, 6) for e in got) and pairs[3]["by_link"] == 1 and pairs[3]["pool"] == 3
    assert {e["at"] for e in pairs[5]["earlier"]} <= {0, 1, 2, 3, 4}                # PR 9's comments came before PR 8
    assert len(pr.candidates(comments, split=date(2026, 6, 19), until=date(2026, 12, 19), k=1)[0]["earlier"]) == 1


def test_the_best_word_match_counts_an_earlier_comment_listed_for_its_link():
    """A comment that shares a link and every word with a later one is the strongest word match there is; listing it
    first for the link must not take it out of the best score (review of #413's pilot)."""
    same = "see https://docs.example/x before you hold a lock across an await point"
    comments = _kept(
        (1, "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", same, True),
        (2, "2026-02-01T00:00:00Z", "2026-02-02T00:00:00Z", "rename this variable to something clearer please", True),
        (9, "2026-07-01T00:00:00Z", "2026-07-02T00:00:00Z", same, True))
    [p] = pr.candidates(comments, split=date(2026, 6, 19), until=date(2026, 12, 19))
    assert [(e["at"], e["by"]) for e in p["earlier"]] == [(0, "link")] and p["best"] == 1.0


def test_every_prompt_carries_each_comment_whole():
    """No comment or hunk is cut to fit (#572): the filter's and the judge's prompts carry them whole."""
    long = "word " * 30_000
    c = _kept((1, "2026-07-01T00:00:00Z", "2026-07-02T00:00:00Z", long, True))[0] | {"hunk": "@@\n" + "+line\n" * 9000}
    assert long in pr.filter_prompt(c) and c["hunk"] in pr.filter_prompt(c)
    judged = pr.judge_prompt(c, [c, c])
    assert judged.count(long) == 3 and "EARLIER 2, on src/a.rs (pull request #1)" in judged


def _mined(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "PRIVATE", tmp_path)
    monkeypatch.setattr(pr.g, "built_as_recorded", lambda: ["not built here"])
    safety = "this unsafe block needs a safety comment explaining why the pointer stays valid"
    mined = {"repo": "o/n", "windows": [{"created": "w", "found": 3, "read": 2}], "prs": [
        _pr(1, "2026-01-01T00:00:00Z", [_comment(body=safety, at="2026-01-02T00:00:00Z", login="secret-login")]),
        _pr(2, "2026-01-05T00:00:00Z", [_comment(body="rename this variable to something clearer please",
                                                  at="2026-01-06T00:00:00Z")]),
        _pr(9, "2026-07-01T00:00:00Z", [_comment(body=safety + " again", at="2026-07-02T00:00:00Z", commit="c9")])]}
    (tmp_path / "o__n.json").write_text(json.dumps(mined))
    return safety


def test_a_dry_run_counts_and_sizes_without_github_and_keeps_no_reviewers_words(tmp_path, monkeypatch):
    """Without fetching, the dry run reads only what was mined; its receipt holds counts and sizes, never a comment's
    words or a reviewer's login, and says which windows read short."""
    safety = _mined(tmp_path, monkeypatch)
    monkeypatch.setattr(pr, "gh", lambda args: pytest.fail("no GitHub call without fetch"))
    got = pr.dry_run(["o/n"], fetch=False)
    r = got["repos"]["o/n"]
    assert (r["prs"], r["kept"], r["later_addressed"], r["with_a_candidate"]) == (3, 3, 1, 1)
    assert r["windows_read_short"] == [{"created": "w", "found": 3, "read": 2}]
    assert r["filter"]["n"] == 3 and r["judge"][1]["n"] == r["judge"][3]["n"] == 1
    assert got["lesson_line"] is None and "not measured" in got["lesson_line_from"]
    text = json.dumps(got)
    assert safety not in text and "secret-login" not in text
    assert json.loads((tmp_path / "o__n.pairs.json").read_text())[0]["earlier"][0]["by"] == "words"


def test_the_pick_and_check_are_sized_as_lesson_findings_prompts_carry_the_change(tmp_path, monkeypatch):
    """The pick carries the change whole and a line per lesson dated before; the check carries the lesson, the change
    and the files after it by whole_input's rule. A reviewed commit GitHub no longer has is counted, not dropped."""
    _mined(tmp_path, monkeypatch)
    diff = "diff --git a/src/a.rs b/src/a.rs\n--- a/src/a.rs\n+++ b/src/a.rs\n@@ -1 +1 @@\n-x\n+y\n"
    monkeypatch.setattr(pr, "change", lambda repo, base, commit: diff)
    monkeypatch.setattr(pr, "sizes_at", lambda repo, commit, paths: {p: 1000 for p in paths})
    monkeypatch.setattr(pr, "line_length", lambda: (100, "made up"))
    monkeypatch.setattr(pr, "last_base_change", lambda repo, numbers: dict.fromkeys(numbers))
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["pick"]["n"] == r["check"]["n"] == 1 and r["commits_gone"] == 0
    assert r["lessons_listed"]["median"] == 2 and r["pick_includes_lesson_lines"] is True
    assert r["check"]["max"] > 1000 + len(diff) and r["pick"]["max"] > 100 + len(diff)
    monkeypatch.setattr(pr, "change", lambda repo, base, commit: None)
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["commits_gone"] == 1 and r["pick"] == {"n": 0}


def test_a_commit_reviewed_before_its_prs_base_was_changed_is_counted_and_not_sized(tmp_path, monkeypatch):
    """The base a merged PR names is the one it ended on. A PR retargeted after a review (tokio's master to a release
    branch) had another base when reviewed, so its compare is not the change the reviewer saw: it is counted and left
    out. A base changed before the review is the one the reviewer saw, and is sized (review of #413's pilot)."""
    _mined(tmp_path, monkeypatch)
    monkeypatch.setattr(pr, "line_length", lambda: (100, "made up"))
    monkeypatch.setattr(pr, "sizes_at", lambda repo, commit, paths: {p: 1 for p in paths})
    fetched = []
    monkeypatch.setattr(pr, "change", lambda repo, base, commit: fetched.append(commit) or "diff --git a/x b/x\n")
    monkeypatch.setattr(pr, "last_base_change", lambda repo, numbers: {9: "2026-07-03T00:00:00Z"})
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["base_changed_after_review"] == 1 and r["pick"] == {"n": 0} and fetched == []
    monkeypatch.setattr(pr, "last_base_change", lambda repo, numbers: {9: "2026-07-01T12:00:00Z"})
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["base_changed_after_review"] == 0 and r["pick"]["n"] == 1 and fetched == ["c9"]


def test_the_last_base_change_is_read_from_the_event_not_from_totalcount(monkeypatch):
    """GitHub's totalCount on a PR's timeline counts every event whatever itemTypes asks for (21 on a tokio PR with
    no base change): the time is read from the event, PAGE PRs a query."""
    monkeypatch.setattr(pr, "PAGE", 2)
    asked = []

    def graphql(query, **v):
        asked.append(query.count("pullRequest("))
        nodes = {1: [], 2: [{"createdAt": "2026-07-01T18:02:14Z"}], 3: []}
        return {"repository": {f"p{n}": {"timelineItems": {"totalCount": 21, "nodes": nodes[n]}}
                               for n in nodes if f"p{n}:" in query}}
    monkeypatch.setattr(pr, "graphql", graphql)
    assert pr.last_base_change("o/n", [1, 2, 3]) == {1: None, 2: "2026-07-01T18:02:14Z", 3: None}
    assert asked == [2, 1]


def _fake_gh(tmp_path, monkeypatch, said):
    """A gh on PATH that fails saying `said`, and counts how often it was run."""
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\necho run >> "{tmp_path}/runs"\necho "{said}" >&2\nexit 1\n')
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setattr(pr, "PAUSE", 0)
    return lambda: len((tmp_path / "runs").read_text().splitlines())


def test_github_saying_a_thing_does_not_exist_is_not_tried_again(tmp_path, monkeypatch):
    """A commit pushed over answers 404: that is an answer, so gh is run once and the change reads as gone; any other
    failure is tried again, TRIES times in all, and raised (review of #624: the test read only GhError's flag)."""
    runs = _fake_gh(tmp_path, monkeypatch, "HTTP 404: Not Found (https://api.github.com/repos/o/n/compare/b...c)")
    assert pr.change("o/n", "b", "c") is None and runs() == 1
    with pytest.raises(pr.GhError) as raised:
        pr.gh(["api", "repos/o/n"])
    assert raised.value.missing and runs() == 2
    again = tmp_path / "again"
    again.mkdir()
    runs = _fake_gh(again, monkeypatch, "HTTP 502: Bad Gateway")
    with pytest.raises(pr.GhError, match="502") as raised:
        pr.change("o/n", "b", "c")
    assert not raised.value.missing and runs() == pr.TRIES


def test_a_gh_call_with_no_answer_is_stopped_at_the_deadline_and_tried_again(monkeypatch):
    """A dry run's gh call hung for eight minutes with no deadline and held the whole run; the retry answered at once.
    gh is run with GH_DEADLINE (subprocess.run kills a call past it), a call stopped there is tried again, and one
    stopped on every try is raised. No real sleep: a timed test is flaky on a loaded runner (CI's review of #626)."""
    timeouts = []

    def run(argv, **kw):
        timeouts.append(kw.get("timeout"))
        if len(timeouts) == 1 or never:
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return subprocess.CompletedProcess(argv, 0, stdout="answered\n", stderr="")
    never = False
    monkeypatch.setattr(pr.subprocess, "run", run)
    monkeypatch.setattr(pr, "PAUSE", 0)
    assert pr.gh(["api", "repos/o/n"]) == "answered\n" and timeouts == [pr.GH_DEADLINE] * 2
    timeouts.clear()
    never = True
    with pytest.raises(pr.GhError, match=f"no answer in {pr.GH_DEADLINE} s") as raised:
        pr.gh(["api", "repos/o/n"])
    assert not raised.value.missing and len(timeouts) == pr.TRIES


def test_files_after_stand_in_at_their_size_and_leave_out_what_has_no_file(monkeypatch):
    """The files after the change stand in at their size, for the check's prompt to fit by whole_input's rule; a path
    with no file at the commit is left out."""
    monkeypatch.setattr(pr, "sizes_at", lambda repo, commit, paths: {"a.py": 10, "gone.py": None})
    assert pr.files_after("o/n", "c", ["a.py", "gone.py"]) == [("a.py", "x" * 10)] and pr.files_after("o/n", "c", []) == []


def test_the_lesson_line_is_read_only_from_reviews_the_manifest_records(monkeypatch, tmp_path):
    """A reader that goes round review_graded's check to the built folder is #542's defect: the line length is read
    through `built`, and not at all when the reviews are not the ones recorded."""
    monkeypatch.setattr(pr.g, "built_as_recorded", lambda: ["t01: REVIEW.md differs"])
    monkeypatch.setattr(pr.g, "built", lambda task_id: pytest.fail("no read of a review not as recorded"))
    assert pr.line_length() == (None, "not measured: §4bj's built reviews are not the ones its manifest records, or not here")
    (tmp_path / "REVIEW.md").write_text("### Every lesson\n- [a] " + "x" * 10 + "\n- [b] " + "x" * 30 + "\nnot a lesson\n")
    monkeypatch.setattr(pr.g, "built_as_recorded", list)
    monkeypatch.setattr(pr.g, "tasks", lambda: [{"id": "t01"}])
    monkeypatch.setattr(pr.g, "built", lambda task_id: tmp_path)
    assert pr.line_length() == (26, "median of 2 lesson lines in §4bj's built reviews")


def test_each_cut_is_counted_with_the_cuts_that_left_out_the_commented_file(tmp_path, monkeypatch):
    """A change larger than its room is cut, and the check cannot find a lesson broken in a file it was not shown:
    every cut is counted, and those that left out the file the comment was left on, named by its path after a rename
    (lesson cut-diff-keeps-the-file-under-test, review of #624). The check's change and files share one room: here
    the change's code is left out, and the files after it get what the change's prose and its note leave (71)."""
    _mined(tmp_path, monkeypatch)
    monkeypatch.setattr(pr, "line_length", lambda: (100, "made up"))
    monkeypatch.setattr(pr, "last_base_change", lambda repo, numbers: dict.fromkeys(numbers))
    monkeypatch.setattr(pr, "sizes_at", lambda repo, commit, paths: {p: 50 for p in paths})
    room = pr.wi.room
    monkeypatch.setattr(pr.wi, "room", lambda *rest: 200 if "does this change break this lesson" in rest[0] else room(*rest))
    small = "diff --git a/docs/b.md b/docs/b.md\n--- a/docs/b.md\n+++ b/docs/b.md\n@@ -1 +1 @@\n-x\n+y\n"
    renamed = ("diff --git a/src/old.rs b/src/a.rs\nsimilarity index 90%\nrename from src/old.rs\nrename to src/a.rs\n"
               "--- a/src/old.rs\n+++ b/src/a.rs\n@@ -1 +1 @@\n-x\n+" + "y" * 400 + "\n")
    monkeypatch.setattr(pr, "change", lambda repo, base, commit: small + renamed)
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["cut"] == {"pick": 0, "check": 1, "files_after": 1, "check_any": 1}
    assert r["commented_file_cut"] == {"pick": 0, "check": 1, "files_after": 0, "check_any": 1}   # on src/a.rs
    assert pr.left_out(small + renamed, ["src/old.rs"]) == {"src/old.rs", "src/a.rs"}
    # A second comment on the same commit, on the file the shared room left out: the commit counts once, by any file.
    mined = json.loads((tmp_path / "o__n.json").read_text())
    mined["prs"][2]["threads"].append(_comment(body=mined["prs"][2]["threads"][0]["comments"]["nodes"][0]["body"],
                                                at="2026-07-02T01:00:00Z", commit="c9", path="docs/b.md"))
    (tmp_path / "o__n.json").write_text(json.dumps(mined))
    r = pr.dry_run(["o/n"])["repos"]["o/n"]
    assert r["pick"]["n"] == 1 and r["commented_file_cut"] == {"pick": 0, "check": 1, "files_after": 1, "check_any": 1}


def test_a_repository_github_does_not_have_under_that_name_is_refused_before_any_mining(monkeypatch, capsys):
    """GitHub's search answers a mistyped repository with no pull requests and no error (tokio-rs/tokioo gave 0), so
    `mine` asks for each repository first and refuses with exit 2, nothing on stdout and nothing mined, when one is
    malformed, missing or moved (lessons n_713b8c104f12 and n_e7988ff536fb, review of #624)."""
    def gh(args):
        repo = args[1].removeprefix("repos/")
        if repo == "o/gone":
            raise pr.GhError("gh api repos/o/gone: HTTP 404: Not Found")
        return {"o/moved": "o/new\n", "O/N": "o/n\n"}.get(repo, repo + "\n")   # GitHub answers its own case
    monkeypatch.setattr(pr, "gh", gh)
    monkeypatch.setattr(pr, "mine", lambda repo: pytest.fail("nothing is mined after a refusal"))
    assert pr.unknown("o/n") is None and pr.unknown("O/N") is None
    assert pr.unknown("nosuchrepo") == "'nosuchrepo' is not OWNER/NAME"
    assert pr.unknown("o/gone") == "GitHub has no repository o/gone"
    assert pr.unknown("o/moved") == "o/moved is now o/new: mine it by that name"
    for repos, said in ((["o/n", "o/gone"], "GitHub has no repository o/gone; nothing mined"),
                        (["o/n/x"], "'o/n/x' is not OWNER/NAME; nothing mined")):
        assert pr.main(["mine", *repos]) == 2
        out, err = capsys.readouterr()
        assert out == "" and said in err


def test_a_dry_run_of_a_repository_not_mined_is_refused_without_a_receipt(tmp_path, monkeypatch, capsys):
    """A dry run with nothing mined for a repository did not run: exit 2, the reason on stderr, nothing on stdout and
    no receipt; a traceback's exit 1 is this CLI's 'ran and found something' (review of #624)."""
    monkeypatch.setattr(pr, "PRIVATE", tmp_path)
    monkeypatch.setattr(pr.run_guard, "start", lambda: pytest.fail("no run starts"))
    (tmp_path / "o__half.json").write_text('{"repo": "o/half", "prs": [')
    assert pr.main(["dry-run", "o/unmined", "nosuchrepo", "o/half", "--no-fetch"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "No receipt written" in err
    assert ("o/unmined (not mined), nosuchrepo (not OWNER/NAME), o/half (its mined file is not whole JSON)") in err


def test_mining_leaves_a_whole_file_or_none(tmp_path, monkeypatch):
    """An interrupted mine must not leave half a file for the dry run to read: a write that fails part way leaves the
    file that was there whole, and no stray part (review of #624). Text that cannot be encoded fails the write after
    the file is opened, as a full disk would; a write straight to the file would have emptied it."""
    monkeypatch.setattr(pr, "PRIVATE", tmp_path)
    path = pr.mined_file("o/n")
    pr.write_whole(path, '{"repo": "o/n", "prs": []}')
    with pytest.raises(UnicodeEncodeError):
        pr.write_whole(path, '{"repo": "o/n", "prs": ["' + "x" * 100_000 + '\udc80"]}')
    assert json.loads(path.read_text()) == {"repo": "o/n", "prs": []} and pr.not_mined("o/n") is None
    assert [f.name for f in tmp_path.iterdir()] == ["o__n.json"]


def test_gh_missing_or_answering_with_no_json_is_a_failure_to_read_github(tmp_path, monkeypatch):
    """With no gh on PATH, or an answer that is not JSON, GitHub was not read: GhError, which main refuses with exit 2,
    never a FileNotFoundError or a decode error escaping as exit 1 (review of #624)."""
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(pr.GhError, match="gh is not installed"):
        pr.gh(["api", "repos/o/n"])
    monkeypatch.setattr(pr, "gh", lambda args: "<html>rate limited</html>")
    with pytest.raises(pr.GhError, match="no JSON"):
        pr.graphql("query{viewer{login}}")
