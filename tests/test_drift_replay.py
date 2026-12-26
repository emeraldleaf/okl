"""evals/drift_replay.py (REPORT §4ae): what counts as an event, a pair and a verdict, on a small
history built here, so the replay's numbers rest on tested rules."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
CHECK = "grep -q ok a.txt && echo FINE"


@pytest.fixture
def dr(monkeypatch):
    """evals/drift_replay.py as a module (it is a script, not part of the package), registered
    first: its dataclasses resolve their annotations through sys.modules. Its sibling modules come from
    evals/, put on the path here: run alone, this file found them only if another test file had."""
    monkeypatch.syspath_prepend(str(HERE / "evals"))
    spec = importlib.util.spec_from_file_location("drift_replay", HERE / "evals" / "drift_replay.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "drift_replay", mod)
    spec.loader.exec_module(mod)
    return mod


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo, files: dict[str, str], stamp: str | None = None, cmd: str = CHECK,
            governs: str = "a.txt") -> str:
    """Write `files`, and a snapshot stamping lesson L at commit `stamp`, governing `governs`,
    when given; commit."""
    for name, text in files.items():
        (repo / name).write_text(text)
    if stamp:
        rule = {"id": "L", "type": "Rule", "title": "t", "scope": "repo:r", "files": governs,
                "verified_at": 1, "verified_commit": stamp,
                "verified_by": f"`{cmd}` exit 0, matched 'FINE' on commit {stamp[:12]}"}
        (repo / "okl-drift.json").write_text(json.dumps({"format": "okl-drift-snapshot/1", "repo": "r",
                                                          "rules": [rule]}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def history(tmp_path):
    """c0 ok; c1 stamps c0; c2 breaks a.txt; c3 mends it; c4 stamps c3 (an event the check
    needed); c5 changes b.txt only; c6 changes a.txt harmlessly; c7 stamps c6 (an unneeded
    event); c8 re-stamps with a.txt unchanged; c9 changes a.txt; c10 changes it again and stamps
    c9 in the same commit (verified before its code commit)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    c = {0: _commit(repo, {"a.txt": "ok\n", "b.txt": "x\n"})}
    c[1] = _commit(repo, {}, stamp=c[0])
    c[2] = _commit(repo, {"a.txt": "bad\n"})
    c[3] = _commit(repo, {"a.txt": "ok again\n"})
    c[4] = _commit(repo, {}, stamp=c[3])
    c[5] = _commit(repo, {"b.txt": "y\n"})
    c[6] = _commit(repo, {"a.txt": "ok ok\n"})
    c[7] = _commit(repo, {}, stamp=c[6])
    c[8] = _commit(repo, {}, stamp=c[7])
    c[9] = _commit(repo, {"a.txt": "ok 3\n"})
    c[10] = _commit(repo, {"a.txt": "ok 4\n"}, stamp=c[9])
    return repo, c


def test_a_stamp_is_read_in_either_recorded_form(dr):
    """Older stamps end with the date, newer ones with the commit; both carry the check."""
    assert dr.parse_check("`x y` exit 0, matched 'OK' on commit abc") == ("x y", "OK")
    assert dr.parse_check("`x` exit 0, matched 'OK' @ 2026-09-26T14:07Z") == ("x", "OK")
    assert dr.parse_check("stamped by hand") is None


def test_a_check_that_asks_the_present_is_not_replayed(dr):
    """Live GitHub settings, or the lesson store through the preflight, answer for today."""
    assert dr.outside_commit("gh api repos/o/r --jq x") == "reads live GitHub settings"
    assert "store" in dr.outside_commit("python3 evals/preflight.py && pytest -q")
    assert dr.outside_commit("grep -q ok a.txt") == ""


def test_events_are_classified_as_the_gate_read_them(dr, history):
    """Each replaced stamp against its first parent's, which is what CI's gate compared."""
    repo, c = history
    evs = {(e.p, e.v): e for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo)}
    red = evs[(c[0], c[3])]
    assert red.kind == "drift-red" and red.touched == [c[2], c[3]] and red.cmd == CHECK
    assert evs[(c[3], c[6])].kind == "drift-red" and evs[(c[3], c[6])].touched == [c[6]]
    assert evs[(c[6], c[7])].kind == "re-verified, governed content unchanged"
    assert evs[(c[7], c[9])].kind == "verified before its code commit"
    assert evs[("", c[0])].kind == "first stamp"


def test_a_replayed_event_is_needed_only_when_the_check_failed_at_a_change(dr, history, tmp_path):
    """c2 broke the lesson and c3 mended it before the re-verification, which history keeps
    only as a pass at c3; the replay finds the failure at c2."""
    repo, c = history
    evs = {(e.p, e.v): e for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo)}
    r = dr.Replayer(tmp_path / "scratch", repo)
    try:
        needed, unneeded = evs[(c[0], c[3])], evs[(c[3], c[6])]
        dr.replay_event(r, needed)
        dr.replay_event(r, unneeded)
        assert (needed.outcome, needed.first_fail) == ("needed", c[2])
        assert unneeded.outcome == "unneeded"
        # A check that does not pass where history says it passed proves nothing here.
        odd = dr.Event("L", c[0], c[3], c[4], "drift-red", "grep -q nope a.txt && echo FINE", "FINE", [c[2]])
        dr.replay_event(r, odd)
        assert odd.outcome == "not reproducible"
    finally:
        r.close()
    assert len(_git(repo, "worktree", "list").splitlines()) == 1    # the scratch worktree is gone


def test_a_merge_that_brings_a_governed_change_is_replayed(dr, tmp_path):
    """The first §4ae run listed an event's commits with `git rev-list -- <files>`, which drops a
    merge whose governed files match one parent. Here main changes a.txt harmlessly, the branch
    breaks u.txt (which the check reads but the lesson does not govern), and only the merge
    holds both; the branch then mends u.txt and re-verifies."""
    cmd = "grep -q ok a.txt && ! grep -q bad u.txt && echo FINE"
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    c0 = _commit(repo, {"a.txt": "ok\n", "u.txt": "fine\n"})
    _commit(repo, {}, stamp=c0, cmd=cmd)
    _git(repo, "checkout", "-q", "-b", "br")
    _commit(repo, {"u.txt": "bad\n"})
    _git(repo, "checkout", "-q", "main")
    main_change = _commit(repo, {"a.txt": "ok 2\n"})
    _git(repo, "checkout", "-q", "br")
    _git(repo, "merge", "-q", "--no-edit", "main")
    merge = _git(repo, "rev-parse", "HEAD")
    mended = _commit(repo, {"u.txt": "fine\n"})
    _commit(repo, {}, stamp=mended, cmd=cmd)
    simplified = _git(repo, "rev-list", "--reverse", f"{c0}..{mended}", "--", "a.txt").split()
    assert merge not in simplified                       # what the first run would have tried
    e = next(e for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo) if e.v == mended)
    assert e.kind == "drift-red" and e.touched == [main_change, merge]
    r = dr.Replayer(tmp_path / "scratch", repo)
    try:
        dr.replay_event(r, e)
    finally:
        r.close()
    assert (e.outcome, e.first_fail) == ("needed", merge)


def test_pairs_are_red_where_the_governed_files_left_their_stamp(dr, history, tmp_path):
    """Red or green by the commit's own snapshot, then broken or intact by the check."""
    repo, c = history
    got, left = dr.pairs(dr.snapshot("HEAD", repo), "HEAD", repo)
    by_x = {q.x: q for q in got}
    assert by_x[c[2]].red and by_x[c[2]].stamp == c[0]       # a.txt broken since the c0 stamp
    assert not by_x[c[5]].red and by_x[c[5]].stamp == c[3]   # only b.txt moved
    assert c[0] not in by_x                                    # no snapshot yet
    r = dr.Replayer(tmp_path / "scratch", repo)
    try:
        dr.replay_pair(r, by_x[c[2]])
        dr.replay_pair(r, by_x[c[5]])
    finally:
        r.close()
    assert by_x[c[2]].outcome == "broken" and by_x[c[5]].outcome == "intact"


def test_a_check_runs_without_the_callers_store_or_repository(dr, history, tmp_path, monkeypatch):
    """No OKL_ variable and no git-location variable reaches a check."""
    repo, c = history
    monkeypatch.setenv("OKL_DATABASE_URL", "sqlite:////nowhere/okl.db")
    r = dr.Replayer(tmp_path / "scratch", repo)
    try:
        # Only what the harness sets on purpose: no warm model, none started, no briefing logged (#446).
        assert not [k for k in r.env if k.startswith("OKL_")
                    and k not in ("OKL_WARM_SOCKET", "OKL_BRIEFING_LOG", "OKL_WARM")]
        assert (r.env["OKL_BRIEFING_LOG"], r.env["OKL_WARM"]) == ("0", "0")
        assert "GIT_DIR" not in r.env and r.env["PYTHONPATH"].endswith("/src")
    finally:
        r.close()


def test_the_sample_is_redrawn_the_same_and_the_rates_add_up(dr):
    """The draw depends on the items, not their order; the rates follow from the counts."""
    items = [f"i{n}" for n in range(50)]
    assert dr.draw(items, 5, str) == dr.draw(list(reversed(items)), 5, str)
    assert len(dr.draw(items, 80, str)) == 50
    assert dr.wilson(0, 0) == [0.0, 1.0]
    lo, hi = dr.wilson(5, 100)
    assert (lo, hi) == (0.0215, 0.1118)
    evs = [dr.Event("L", "p", "v", "c", "drift-red", outcome=o) for o in ("needed", "unneeded", "unneeded",
                                                                          "not reproducible")]
    # The same verification seen twice (on its branch and at the merge) counts once.
    evs[1].v = evs[2].v = "v2"
    red = [dr.Pair("L", "x", "s", True, "", "", "broken"), dr.Pair("L", "y", "s", True, "", "", "intact")]
    green = [dr.Pair("L", "z", "s", False, "", "", "intact")] * 3 + [dr.Pair("L", "w", "s", False, "", "", "broken")]
    s = dr.summary(evs, red, green, n_red=100, n_green=400)
    assert s["event_precision"]["rate"] == round(1 / 3, 4) and s["not_reproducible"]["events"] == 1
    assert (s["verification_precision"]["needed"], s["verification_precision"]["decided"]) == (1, 2)
    # 100 red pairs half broken, 400 green pairs a quarter broken: 50 of 150 breaks flagged.
    assert s["red_break_rate"]["rate"] == 0.5 and s["green_miss_rate"]["rate"] == 0.25
    assert s["recall_estimate"] == round(50 / 150, 4)


def test_a_lesson_is_classed_by_what_could_rerun_its_check(monkeypatch):
    """evals/lesson_census.py (REPORT §4ag): drift watches a lesson with files and a check, CI a
    check alone, and nothing a lesson with neither; a hand stamp is not a check."""
    from okl.store import Node
    monkeypatch.setattr(sys, "path", list(sys.path))     # the script puts evals/ on the path
    spec = importlib.util.spec_from_file_location("lesson_census", HERE / "evals" / "lesson_census.py")
    lc = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "lesson_census", lc)
    spec.loader.exec_module(lc)
    stamp = "`pytest -q -k x` exit 0, matched 'passed' on commit abc"

    def node(**kw):
        return Node(type="Rule", title="t", scope="org", **kw)
    assert lc.classify(node(files="a.py", verified_by=stamp)) == "watched"
    assert lc.classify(node(files="a.py")) == "unverified"
    assert lc.classify(node(verified_by=stamp)) == "checked"
    assert lc.classify(node(verified_by="stamped by hand")) == "unchecked"


def test_the_stale_lesson_judge_reads_only_a_valid_verdict_and_counts_by_role(monkeypatch):
    """§4ag: a planted fact replaces whole tokens only; an answer without a valid verdict is no
    verdict; the stale rate is stale / (current + stale) among the population alone."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("lesson_census", HERE / "evals" / "lesson_census.py")
    lc = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "lesson_census", lc)
    spec.loader.exec_module(lc)
    assert lc.plant("edit store.py, not okl-store.py or store.pyc", "store.py", "storage.py") \
        == "edit storage.py, not okl-store.py or store.pyc"
    assert lc.plant("pass --repo, not --repo-name", "--repo", "--name") == "pass --name, not --repo-name"
    assert lc.parse_verdict('Here: {"verdict": "stale", "checkable": true}')["verdict"] == "stale"
    assert lc.parse_verdict('{"verdict": "probably"}') is None and lc.parse_verdict("no json") is None
    # A brace before the verdict made the greedy match invalid JSON (review on #312).
    assert lc.parse_verdict('It says {repo} twice. {"verdict": "current"}')["verdict"] == "current"
    assert lc.drawn(["a", "b", "c"]) == lc.drawn(["c", "a", "b"])
    items = ([{"role": "population", "verdict": v, "type": "Rule", "scope": "org", "checkable": True}
              for v in ("stale", "current", "current", "no claim")]
             + [{"role": "population", "type": "Rule", "scope": "org", "error": "timed out"},
                {"role": "negative", "verdict": "stale"}, {"role": "positive", "verdict": "stale"},
                {"role": "positive", "verdict": "current"}])
    s = lc.summarize(items)
    assert s["stale_rate"]["stale"] == 1 and s["stale_rate"]["decided"] == 3
    assert s["claim_share"] == {"claims": 3, "of": 5} and s["invalid_share"] == 0.2
    assert (s["negatives_called_stale"], s["positives_called_stale"], s["stale_checkable"]) == (1, 1, 1)


def test_the_4ai_review_counts_its_controls_first_and_rates_only_when_they_hold(monkeypatch):
    """§4ai: the six-way scale parses; a planted fact is caught as detail wrong or stale, a
    negative is over-called as detail wrong, outlived or stale, an outlived lesson is caught by any
    of the three; rates are given only when the planted and negative controls hold (REPORT §4ai)."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("lesson_census", HERE / "evals" / "lesson_census.py")
    lc = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "lesson_census", lc)
    spec.loader.exec_module(lc)
    full = '{"verdict": "detail wrong", "no_longer": "x", "instead": "y"}'
    assert lc.parse_verdict(full, lc.VERDICTS_4AI)["verdict"] == "detail wrong"
    assert lc.parse_verdict(full) is None                                   # §4ag's scale has no such verdict
    # A questioning answer without the words that no longer hold, or what is there instead, is no answer.
    for bare in ('{"verdict": "detail wrong", "no_longer": "x"}', '{"verdict": "stale", "instead": "y"}',
                 '{"verdict": "outlived", "no_longer": " ", "instead": "y"}'):
        assert lc.parse_verdict(bare, lc.VERDICTS_4AI) is None, bare
    assert lc.parse_verdict('{"verdict": "current"}', lc.VERDICTS_4AI)["verdict"] == "current"
    assert set(lc.OUTLIVED) == {"harness-reads-a-moving-working-tree", "fastembed-cache-in-tmpdir"}

    def run(planted_caught, over_called, outlived_caught, extra=()):
        items = ([{"role": "positive", "verdict": "detail wrong"}] * planted_caught
                 + [{"role": "positive", "verdict": "current"}] * (10 - planted_caught - len(extra))
                 + list(extra)
                 + [{"role": "negative", "verdict": "outlived"}] * over_called
                 + [{"role": "negative", "verdict": "current"}] * (10 - over_called)
                 + [{"role": "outlived", "verdict": "outlived"}] * outlived_caught
                 + [{"role": "outlived", "verdict": "current"}] * (2 - outlived_caught)
                 + [{"role": "population", "verdict": v, "type": "Rule", "scope": "org", "checkable": True}
                    for v in ("current", "current", "detail wrong", "detail wrong", "detail wrong", "stale",
                              "no claim")])
        return lc.summarize_4ai(items)

    held = run(8, 1, 2)
    assert held["planted_caught"] == {"caught": 8, "of": 10} and held["negatives_over_called"] == {"over": 1, "of": 10}
    assert held["outlived_caught"] == {"caught": 2, "of": 2}
    assert all(held["predictions"].values())
    assert held["rates"]["detail wrong"]["count"] == 3 and held["rates"]["detail wrong"]["decided"] == 6
    assert held["questioned_checkable"] == 4
    assert run(7, 0, 2)["rates"] is None                       # planted below 8: counts only
    assert run(10, 2, 2)["rates"] is None                      # two negatives over-called: counts only
    missed = run(8, 1, 1)
    assert missed["predictions"]["3_both_outlived"] is False
    assert set(missed["rates"]) == {"detail wrong", "stale"}            # it cannot find that kind: no outlived rate
    # n_f215b68b925c: an outlived verdict catches its plant only when it quotes the planted name.
    quoted = {"role": "positive", "verdict": "outlived", "planted": {"new": "--slug"}, "no_longer": "pass --slug"}
    unquoted = {**quoted, "no_longer": "until init keeps the name"}
    assert run(7, 0, 2, extra=[quoted])["planted_caught"]["caught"] == 8
    assert run(7, 0, 2, extra=[unquoted])["planted_caught"]["caught"] == 7


def test_the_4ai_judge_cannot_see_the_experiments_own_files(monkeypatch, tmp_path):
    """§4ai, amended before judging: main now holds §4ag's planted file, receipts and REPORT text,
    which name the plants and §4ag's verdicts; the judge's worktree withholds them and keeps the
    rest of REPORT."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("lesson_census", HERE / "evals" / "lesson_census.py")
    lc = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "lesson_census", lc)
    spec.loader.exec_module(lc)
    (tmp_path / "evals" / "results").mkdir(parents=True); (tmp_path / "tests").mkdir()
    for rel in [*lc.WITHHELD_FILES, "evals/results/stale-lessons-1.json", "evals/results/lesson-census-1.json",
                "evals/results/ab-1.json", "src.py"]:
        (tmp_path / rel).write_text("x")
    (tmp_path / "evals" / "REPORT.md").write_text("## 4af. kept\nA\n## 4ag. planted storage.py\nB\n## 4ah. kept\nC\n")

    gone = lc.withhold(tmp_path)

    assert not any((tmp_path / rel).exists() for rel in lc.WITHHELD_FILES)
    assert not (tmp_path / "evals/results/stale-lessons-1.json").exists()
    assert (tmp_path / "evals/results/ab-1.json").exists() and (tmp_path / "src.py").exists()
    report = (tmp_path / "evals" / "REPORT.md").read_text()
    assert "storage.py" not in report and "## 4af. kept" in report and "## 4ah. kept" in report
    assert "evals/REPORT.md §4ag" in gone


def test_the_mutation_run_counts_catches_misses_and_ci_by_group(monkeypatch):
    """§4af: a break is caught when drift is red and the check fails; a miss is coverage when
    drift stayed green and sensitivity when it was red; only judged breaks and judged-intact
    controls count."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("drift_mutate", HERE / "evals" / "drift_mutate.py")
    dm = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "drift_mutate", dm)
    spec.loader.exec_module(dm)
    assert dm.ci_run_lesson("lint-imports") and dm.ci_run_lesson("python3 -m pytest -q -k x")
    assert not dm.ci_run_lesson("bash -c \"grep -q x README.md\"")
    assert dm.judged('so: {"verdict": "broken", "reason": "r"}') == "broken" and dm.judged('{"verdict": "maybe"}') is None
    assert dm.judged('core imports {client}, so:\n\n{"verdict": "broken", "reason": "r"}') == "broken"
    assert dm.changed_files("+++ b/a.py\n--- a/a.py\n+++ b/README.md\n") == ["README.md", "a.py"]

    def p(*row, ci_run=False):
        return {**dict(zip(("lesson", "kind", "red", "check", "ci", "judge"), row, strict=True)),
                "k": 0, "diff": "d", "ci_run": ci_run}
    s = dm.summarize([p("A", "breaking", True, "fail", "pass", "broken"),     # drift only
                      p("A", "breaking", True, "pass", "fail", "broken"),     # a sensitivity miss CI caught
                      p("B", "breaking", False, "pass", "pass", "broken"),    # a coverage miss nobody caught
                      p("B", "breaking", True, "fail", "fail", "intact"),     # the judge says intact: no break
                      p("C", "breaking", True, "fail", "fail", "broken", ci_run=True),
                      p("A", "harmless", True, "fail", None, "intact"),       # a control whose check failed
                      p("B", "harmless", True, "pass", None, "broken")])      # judged broken: no control
    assert s["breaks"] == 4 and s["catch"]["caught"] == 2
    assert (s["coverage_misses"], s["sensitivity_misses"]) == (1, 1)
    assert s["against_ci"]["other_lessons"] == {"drift_only": 1, "both": 0, "ci_only": 1, "neither": 1, "breaks": 3}
    assert s["against_ci"]["ci_run_lessons"]["both"] == 1
    assert s["controls"] == {"n": 1, "check_failed": 1}


def test_a_blind_breaker_cannot_read_how_its_lesson_is_checked(monkeypatch, tmp_path):
    """§4ah: by default the breaker loses only the snapshot, as in §4af. With --blind it also loses
    the files its lesson's check command names, and the receipts and write-ups that describe every
    check, which did not exist at §4af's BASE (review on #318)."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("drift_mutate", HERE / "evals" / "drift_mutate.py")
    dm = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "drift_mutate", dm)
    spec.loader.exec_module(dm)
    for path in ("okl-drift.json", "evals/REPORT.md", "evals/results/r.json", "ci/check-x.py", "ci/other.py",
                 "README.md", "docs/GUIDE.md"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("x")
    assert dm.hidden(tmp_path, "python3 ci/check-x.py", ["README.md"], blind=False) == ["okl-drift.json"]
    kept = dm.hidden(tmp_path, "python3 ci/check-x.py", ["README.md"], blind=True)
    assert {"okl-drift.json", "evals/REPORT.md", "evals/results", "ci/check-x.py"} <= set(kept)
    assert "ci/other.py" not in kept and "CHANGELOG.md" not in kept   # absent paths are not named
    # An inline check names the files its lesson governs; the breaker must still read and edit them.
    inline = dm.hidden(tmp_path, "grep -q okl README.md docs/GUIDE.md", ["README.md", "docs/"], blind=True)
    assert "README.md" not in inline and "docs/GUIDE.md" not in inline
    # Nor is a hidden path one that holds a governed file.
    assert "evals/results" not in dm.hidden(tmp_path, "true", ["evals/results/r.json"], blind=True)


def test_a_stopped_run_resumes_only_patches_judged_against_the_lesson_as_it_is(monkeypatch, tmp_path):
    """A lesson edited in the store between a stopped run and its resume: its old patches were
    judged against other words, so they are made again; the rest are reused (review on #318)."""
    import json as _json
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("drift_mutate", HERE / "evals" / "drift_mutate.py")
    dm = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "drift_mutate", dm)
    spec.loader.exec_module(dm)
    partial = tmp_path / "partial.jsonl"
    lines = [{"lesson": "a", "lesson_sha": "s1", "okl_commit": dm.CODE, "kind": "breaking", "k": 0},
             {"lesson": "b", "lesson_sha": "old", "okl_commit": dm.CODE, "kind": "breaking", "k": 0},
             {"lesson": "c", "kind": "breaking", "k": 0},          # written before hashes were kept
             {"lesson": "d", "lesson_sha": "s4", "okl_commit": "0000000", "kind": "breaking", "k": 0}]   # another instrument (#446)
    partial.write_text("\n".join(_json.dumps(x) for x in lines) + "\n")
    assert set(dm.resumable(partial, {"a": "s1", "b": "new", "c": "s3", "d": "s4"})) == {("a", "breaking", 0)}
    assert dm.resumable(tmp_path / "none.jsonl", {}) == {}


def test_a_judge_reads_each_lesson_as_its_receipt_recorded_it(dr):
    """A judge run after the store moved on would read today's lesson beside the run's code, so a
    receipt without hashes, or a lesson whose text changed, is refused (review on #312)."""
    from okl.store import Node
    node = Node(type="Rule", title="t", scope="org", symptom="s", fix="f")
    recorded = {"L": dr.text_sha(node)}
    dr.as_recorded({"L": node}, recorded)                                   # unchanged: reads on
    node.verified_by = "`x` exit 0, matched 'y' on commit abc"              # a re-verify is not a change
    dr.as_recorded({"L": node}, recorded)
    with pytest.raises(SystemExit, match="no lesson hashes"):
        dr.as_recorded({"L": node}, None)
    with pytest.raises(SystemExit, match="missing from the store or the receipt: M"):
        dr.as_recorded({"M": None}, {"M": None})                          # absent then and now
    with pytest.raises(SystemExit, match="missing from the store or the receipt: L"):
        dr.as_recorded({"L": node}, {})                                    # absent when recorded
    node.fix = "another fix"
    with pytest.raises(SystemExit, match="changed since the receipt was written: L"):
        dr.as_recorded({"L": node}, recorded)


def _judged_receipt(dr, tmp_path, monkeypatch, outcomes):
    """A receipt of events on lesson L, each governing a.py, with the store, git and the judge's rows faked or kept
    in tmp_path; and the list git's calls go to. git's log of an event is its range, so each prompt names its own."""
    import contextlib

    from okl.store import Node
    node = Node(type="Rule", title="t", scope="org", symptom="s", fix="f")
    receipt = tmp_path / "drift-replay-x.json"
    events = [{"lesson": "L", "p": f"p{i}", "v": f"v{i}", "c": f"c{i}", "files": ["a.py"], "outcome": o}
              for i, o in enumerate(outcomes)]
    receipt.write_text(json.dumps({"until": "u", "events": events, "lesson_sha": {"L": dr.text_sha(node)}}))

    class Copy:
        def get_node(self, _i):
            return node
    monkeypatch.setattr(dr, "store_copy", lambda _db: contextlib.nullcontext(Copy()))
    logged: list[tuple] = []
    monkeypatch.setattr(dr, "git", lambda *a, **_k: logged.append(a) or (f"range {a[4]}" if a[0] == "log" else "abc"))
    monkeypatch.setattr(dr, "REPO", tmp_path)
    monkeypatch.setattr(dr, "JUDGE_ROWS", tmp_path / "rows")
    return receipt, logged


def _answer(verdict: str = "true") -> dict:
    """What evals/sandbox.ask returns for a judge that answered."""
    return {"result": f'a {{b}} then {{"broken": {verdict}, "why": "w"}}', "models": ["claude-sonnet-5-5"],
            "cost_usd": 0.02, "effort": "medium"}


def test_a_judge_that_times_out_gives_no_verdict_and_the_rest_still_count_but_not_as_a_usable_run(dr, tmp_path,
                                                                                                    monkeypatch, capsys):
    """One time-out raised out of the replay's judge and lost every judgment made before it
    (review on #312). Each call goes through evals/sandbox.ask at a pinned effort, from a room outside the checkout,
    and the receipt says what the calls cost and which model answered: until 2026-12-18 they went straight to the
    CLI and kept neither."""
    receipt, logged = _judged_receipt(dr, tmp_path, monkeypatch, ("needed", "unneeded"))
    asked: list[tuple] = []

    def ask(argv, prompt, *, model, effort, timeout, cwd):
        asked.append((model, effort, dr.sb.inside_repo(cwd), "p0..v0" in prompt))
        return {"error": f"timed out after {timeout}s", "effort": effort, "models": [], "cost_usd": 0.0} \
            if "p0..v0" in prompt else _answer()
    monkeypatch.setattr(dr.sb, "ask", ask)
    assert dr.judge(receipt, tmp_path / "okl.db") == 2       # an event with no verdict leaves the run not usable
    out = json.loads((tmp_path / "drift-replay-x-judge.json").read_text())
    assert sorted(o["judge"] is None for o in out["judged"]) == [False, True]
    assert out["answered"] == 1 and out["usable"] is False
    assert sorted(asked) == [("sonnet", "medium", False, False)] + [("sonnet", "medium", False, True)] * 2  # one more try
    assert (out["api_priced_usd"], out["models"], out["effort"]) == (0.02, ["claude-sonnet-5-5"], "medium")
    assert (out["events_with_no_verdict"], out["tries_with_no_answer"]) == (1, 2)
    assert "--effort medium" in out["judge"] and out["okl_commit_at_start"]
    # Each diff by the paths the event recorded, not the lesson's final ones (review on #312).
    logs = [a for a in logged if a[0] == "log"]
    assert len(logs) == 2 and all(a[-1] == "a.py" for a in logs)
    # The failure is said before the figure (lesson qz_judge_crash), and the figure says what it is over.
    said = capsys.readouterr()
    assert "RESULTS NOT USABLE: 1 of 2 events have no verdict" in said.err and "1 of 2 events judged" in said.out


def test_a_judge_whose_checkout_moved_exits_as_its_receipt_says(dr, tmp_path, monkeypatch):
    """The run guard marks a receipt not usable when the checkout moved during the run, and the judge exited 0
    beside it, read from its own count of verdicts (the CodeRabbit sweep before 0.24.1)."""
    receipt, _ = _judged_receipt(dr, tmp_path, monkeypatch, ("needed", "unneeded"))
    monkeypatch.setattr(dr.sb, "ask", lambda *a, **k: _answer())
    monkeypatch.setattr(dr.run_guard.ab, "head_moved",
                        lambda started, now: {"okl_commit_at_start": "aaa", "okl_commit": "bbb"})
    assert dr.judge(receipt, tmp_path / "okl.db") == 2
    out = json.loads((tmp_path / "drift-replay-x-judge.json").read_text())
    assert out["answered"] == 2 and out["events_with_no_verdict"] == 0
    assert out["usable"] is False and out["working_tree_moved"] is True


def test_a_judge_stopped_by_a_usage_limit_writes_no_receipt_and_the_next_run_judges_the_rest(dr, tmp_path, monkeypatch):
    """A usage limit is the account's answer, not the judge's: the run stops with no receipt and uses no try, and
    running it again asks only the events with no verdict, keeping the answers already paid for."""
    receipt, _ = _judged_receipt(dr, tmp_path, monkeypatch, ("needed", "unneeded", "unneeded"))
    monkeypatch.setattr(dr, "JUDGE_WORKERS", 1)
    replies = iter([_answer(), {"error": "You've hit your usage limit", "effort": "medium", "models": [],
                                "cost_usd": 0.0}])
    monkeypatch.setattr(dr.sb, "ask", lambda *_a, **_k: next(replies))
    assert dr.judge(receipt, tmp_path / "okl.db") == 2
    assert not list(tmp_path.glob("*-judge*.json"))
    asked: list[str] = []
    monkeypatch.setattr(dr.sb, "ask", lambda _argv, prompt, **_k: asked.append(prompt) or _answer("false"))
    assert dr.judge(receipt, tmp_path / "okl.db") == 0
    out = json.loads((tmp_path / "drift-replay-x-judge.json").read_text())
    assert len(asked) == 2 and out["answered"] == 3
    assert sorted(o["judge"] for o in out["judged"]) == [False, False, True]
    assert out["api_priced_usd"] == 0.06 and (out["events_with_no_verdict"], out["tries_with_no_answer"]) == (0, 0)


def test_an_event_counted_on_its_branch_and_at_its_merge_is_judged_twice(dr, tmp_path, monkeypatch):
    """One verification is an event on its branch and again at its merge: the same p..v, the same prompt. Each is
    judged, as the judge always did; keyed by p..v alone, the two were one call and shared one verdict."""
    receipt, _ = _judged_receipt(dr, tmp_path, monkeypatch, ("unneeded", "unneeded"))
    data = json.loads(receipt.read_text())
    data["events"][1].update(p="p0", v="v0")                     # c1, the merge, replays c0's p..v
    receipt.write_text(json.dumps(data))
    replies = iter([_answer("false"), _answer("true")])
    monkeypatch.setattr(dr.sb, "ask", lambda *_a, **_k: next(replies))
    assert dr.judge(receipt, tmp_path / "okl.db") == 0
    out = json.loads((tmp_path / "drift-replay-x-judge.json").read_text())
    assert out["answered"] == 2 and sorted(o["judge"] for o in out["judged"]) == [False, True]


def test_a_judge_unlike_an_earlier_runs_on_the_same_receipt_is_said_and_kept(dr, tmp_path, monkeypatch, capsys):
    """The first two judge runs on run 3 used the CLI's default effort; a run at a pinned effort is a change of
    judge, and the receipt and the run say so (lesson n_473aec369b25). The same judge again is no change."""
    receipt, _ = _judged_receipt(dr, tmp_path, monkeypatch, ("needed",))
    (tmp_path / "drift-replay-x-judge.json").write_text(json.dumps({"judge": "claude -p --model sonnet"}))
    monkeypatch.setattr(dr.sb, "ask", lambda *_a, **_k: _answer())
    assert dr.judge(receipt, tmp_path / "okl.db") == 0
    out = json.loads((tmp_path / "drift-replay-x-judge-2.json").read_text())
    assert out["judge_differs_from"] == {"drift-replay-x-judge.json": "claude -p --model sonnet"}
    assert "is not the one drift-replay-x-judge.json used" in capsys.readouterr().err
    (tmp_path / "drift-replay-x-judge.json").unlink()
    assert dr.judge(receipt, tmp_path / "okl.db") == 0
    assert json.loads((tmp_path / "drift-replay-x-judge.json").read_text())["judge_differs_from"] == {}


def test_a_replay_past_its_dry_run_writes_a_receipt_stamped_by_the_run_guard(dr, tmp_path, monkeypatch):
    """main() starts the guard and stamps the receipt only after --dry-run returns, where no dry-run test reaches
    (lesson n_8a6e1abce5cc): drive it there with the history, the replay and the store faked."""
    e = dr.Event(lesson="L", kind="drift-red", c="c1", p="p1", v="v1", touched=["t1"], files=["a.py"])
    monkeypatch.setattr(dr, "git", lambda *a, **_k: "u" * 40 if a[0] == "rev-parse" else "")
    monkeypatch.setattr(dr, "snapshot", lambda *_a, **_k: {"L": {}})
    monkeypatch.setattr(dr, "events", lambda *_a, **_k: [e])
    monkeypatch.setattr(dr, "pairs", lambda *_a, **_k: ([], {}))
    monkeypatch.setattr(dr, "dirty", lambda: False)

    class Replayer:
        runs = 0

        def __init__(self, _room):
            pass

        def close(self):
            pass
    monkeypatch.setattr(dr, "Replayer", Replayer)
    monkeypatch.setattr(dr, "replay_event", lambda _r, ev: setattr(ev, "outcome", "needed"))
    monkeypatch.setattr(dr, "check_log", lambda *_a: {})
    monkeypatch.setattr(dr, "lesson_sha", lambda *_a: {})
    monkeypatch.setattr(dr, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(dr, "REPO", tmp_path)
    monkeypatch.setattr(sys, "argv", ["drift_replay.py", "--store", str(tmp_path / "okl.db")])
    assert dr.main() == 0
    [path] = (tmp_path / "results").glob("drift-replay-*.json")
    out = json.loads(path.read_text())
    assert out["okl_commit_at_start"] and out["okl_commit"] and out["summary"]["event_precision"]["needed"] == 1


def test_an_older_receipt_is_judged_by_the_paths_before_each_snapshot(dr, tmp_path, monkeypatch):
    """A receipt from before events recorded their paths, as run 3's is, takes them from the
    snapshot before c, as events() reads them, never from the lesson's final paths (local
    review on #312)."""
    import contextlib
    from dataclasses import asdict

    from okl.store import Node
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    c0 = _commit(repo, {"old.txt": "ok\n", "a.txt": "ok\n"})
    _commit(repo, {}, stamp=c0, governs="old.txt")
    c2 = _commit(repo, {"old.txt": "changed\n"})
    _commit(repo, {}, stamp=c2, governs="a.txt")              # the final paths are not the event's
    node = Node(type="Rule", title="t", scope="org", symptom="s", fix="f")
    evs = [{k: v for k, v in asdict(e).items() if k != "files"} | {"outcome": "unneeded"}
           for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo) if e.kind == "drift-red"]
    receipt = tmp_path / "drift-replay-x.json"
    receipt.write_text(json.dumps({"until": "HEAD", "events": evs, "lesson_sha": {"L": dr.text_sha(node)}}))

    class Copy:
        def get_node(self, _i):
            return node
    real_git, real_snapshot, logged = dr.git, dr.snapshot, []

    def git(*a, **_k):
        logged.append(a)
        return real_git(*a, repo=repo)
    monkeypatch.setattr(dr, "git", git)
    monkeypatch.setattr(dr, "snapshot", lambda rev, *_a, **_k: real_snapshot(rev, repo))
    monkeypatch.setattr(dr, "store_copy", lambda _db: contextlib.nullcontext(Copy()))
    monkeypatch.setattr(dr, "REPO", tmp_path)
    monkeypatch.setattr(dr, "JUDGE_ROWS", tmp_path / "rows")
    monkeypatch.setattr(dr.sb, "ask", lambda *_a, **_k: _answer("false"))   # the judge answers; git runs as it is
    assert evs and dr.judge(receipt, tmp_path / "okl.db") == 0
    logs = [a for a in logged if a[0] == "log"]
    assert len(logs) == len(evs) == 1 and logs[0][logs[0].index("--") + 1:] == ("old.txt",)

def test_each_side_of_an_event_reads_the_paths_its_snapshot_named(dr, tmp_path):
    """A lesson whose governed paths changed was compared everywhere by its final paths, so an
    event before the change read as "governed content unchanged" and a red commit as green; four
    lessons in §4ae's window had changed theirs, each in the commit that re-stamped them
    (review on #312). Paths that move between two stamps, or a rule with none, are set apart."""
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    c0 = _commit(repo, {"old.txt": "ok\n", "a.txt": "ok\n"})
    _commit(repo, {}, stamp=c0, governs="old.txt")
    c2 = _commit(repo, {"old.txt": "changed\n"})               # governed by the snapshot of its day
    c3 = _commit(repo, {}, stamp=c2, governs="a.txt")           # re-stamped, moving to a.txt at once
    evs = {(e.p, e.v): e for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo)}
    assert evs[(c0, c2)].kind == "drift-red" and evs[(c0, c2)].touched == [c2]
    assert evs[(c0, c2)].files == ["old.txt"]
    red = {q.x: q.red for q in dr.pairs(dr.snapshot("HEAD", repo), "HEAD", repo)[0]}
    assert red[c2] is True and red[c3] is False
    _commit(repo, {}, stamp=c2, governs="b.txt")                # paths move with no new stamp
    c5 = _commit(repo, {"a.txt": "ok 2\n"})
    _commit(repo, {}, stamp=c5, governs="b.txt")
    kinds = {(e.p, e.v): e.kind for e in dr.events(dr.snapshot("HEAD", repo), "HEAD", repo)}
    assert kinds[(c2, c5)] == "governed paths changed between stamps"
    # A rule that governs nothing, in a history of its own.
    bare = tmp_path / "bare"
    bare.mkdir()
    _git(bare, "init", "-q")
    b0 = _commit(bare, {"a.txt": "ok\n"})
    _commit(bare, {}, stamp=b0, governs="")
    b2 = _commit(bare, {"a.txt": "ok 2\n"})
    b3 = _commit(bare, {}, stamp=b2, governs="")
    kinds = {(e.p, e.v): e.kind for e in dr.events(dr.snapshot("HEAD", bare), "HEAD", bare)}
    assert kinds[(b0, b2)] == "no governed paths"
    got, left = dr.pairs(dr.snapshot("HEAD", bare), "HEAD", bare)
    assert not got and b3 and left["no governed paths"] >= 1


def test_what_the_evals_readme_says_of_the_drift_replay_is_in_the_script():
    """evals/README.md names the replay's flags and says its judge calls go through evals/sandbox.ask; a flag
    renamed, or the judge sent another way, left it wrong with every check green (lesson
    doc-claim-governs-doc-and-code, on #616)."""
    import re
    readme = (HERE / "evals" / "README.md").read_text()
    start = readme.index("`evals/drift_replay.py` measures drift")
    para = readme[start:readme.index("`evals/lesson_census.py`", start)]
    source = (HERE / "evals" / "drift_replay.py").read_text()
    flags = set(re.findall(r"`(--[a-z-]+)", para))
    assert flags >= {"--dry-run", "--judge"}
    assert all(f'add_argument("{f}"' in source for f in flags), flags
    assert "`ask()` in `evals/sandbox.py`" in para and "sb.ask(JUDGE_ARGV" in source
