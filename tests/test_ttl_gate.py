"""A lesson past its TTL is stale at the gate as well as in the briefing (#231).

A TTL is for a rule that rests on something outside the repo: a vendor's API, a published standard.
When that changes no file here moves, so the clock is the only signal, and only the briefing read it:
`okl drift`, the pre-push hook, CI's snapshot and `okl reverify` all passed the lesson by.
"""
import datetime as _dt
import json
import subprocess
import time
from pathlib import Path

import pytest

from okl import core, drift
from okl.cli import main
from okl.client import Client
from okl.store import Node, Store

DAY = 86_400_000
NOW = int(_dt.datetime(2026, 12, 20, 12, tzinfo=_dt.UTC).timestamp() * 1000)
GIT = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repo set up for okl, with one committed file, as the current directory."""
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    where = tmp_path / "r"
    (where / ".okl").mkdir(parents=True)
    (where / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    (where / "g.py").write_text("g = 1\n")
    (where / ".gitignore").write_text(".okl/\n")
    subprocess.run([*GIT, "init", "-q", "-b", "main", str(where)], check=True)
    commit(where, "g.py", ".gitignore", when=NOW - 400 * DAY)
    monkeypatch.chdir(where)
    return where


def commit(where: Path, *paths: str, when: int | None = None) -> str:
    """Commit `paths` in `where`, dated `when`, and return the commit."""
    import os
    env = {**os.environ, **({"GIT_COMMITTER_DATE": f"@{when // 1000} +0000"} if when else {})}
    subprocess.run([*GIT, "-C", str(where), "add", "-f", *paths], check=True)
    subprocess.run([*GIT, "-C", str(where), "commit", "-qm", "c"], check=True, env=env)
    return subprocess.run(["git", "-C", str(where), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def lesson(nid: str, *, at: int | None, sha: str | None = None, **more) -> Node:
    """A lesson as `okl verify` stamps one at `at`, or never verified where that is None."""
    stamp = {} if at is None else {
        "verified_at": at, "verified_commit": sha,
        "verified_by": f"`true` exit 0, matched '' on commit {sha} @ "
                       + _dt.datetime.fromtimestamp(at / 1000, tz=_dt.UTC).strftime("%Y-%m-%dT%H:%MZ")}
    return Node(type="Rule", title=f"the {nid} lesson", scope="repo:r", id=nid,
                **{"created_at": NOW - 300 * DAY, **stamp, **more})


def head(where: Path) -> str:
    """HEAD's commit."""
    return subprocess.run(["git", "-C", str(where), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def put(where: Path, *nodes: Node) -> None:
    """Write `nodes` to the repo's store with the dates they carry."""
    store = Store(f"sqlite:///{where / '.okl' / 'okl.db'}")
    for n in nodes:
        store.add_node(n)


def verdicts(nodes: list[Node], where: Path, now: int = NOW) -> tuple[dict[str, str], dict[str, str], dict[str, str], int]:
    """Each lesson's reason from the three readers that must agree: the live scan, the scan of the
    committed snapshot, and the briefing's mark; and how many the live scan checked."""
    hits, checked = drift.scan_drift(nodes, "r", str(where), now_ms=now)
    back, problems = drift.nodes_from_snapshot(json.loads(drift.dump_snapshot(drift.snapshot(nodes, "r"))))
    assert problems == []
    ci, ci_checked = drift.scan_drift(back, "r", str(where), now_ms=now)
    assert ci_checked == checked
    briefing = {"rules": [core._node_public(n) for n in nodes]}
    drift.annotate_briefing(briefing, "r", str(where), now_ms=now)
    return ({h.node_id: h.reason for h in hits}, {h.node_id: h.reason for h in ci},
            {r["id"]: r["drift"]["reason"] for r in briefing["rules"] if r.get("drift")}, checked)


@pytest.mark.parametrize("files", ["g.py", None], ids=["governs-a-file", "governs-none"])
def test_a_lesson_past_its_ttl_is_stale_to_every_reader(repo, files):
    """The files have not changed: the clock alone says it, to the drift scan, CI's snapshot and the
    briefing alike. One still inside its limit, and one with none, are said nothing about."""
    sha = head(repo)
    nodes = [lesson("old", at=NOW - 8 * DAY, sha=sha, files=files, ttl_days=7),
             lesson("fresh", at=NOW - 6 * DAY, sha=sha, files=files, ttl_days=7),
             lesson("no-limit", at=NOW - 200 * DAY, sha=sha, files=files)]
    live, ci, briefed, checked = verdicts(nodes, repo)
    assert set(live) == set(ci) == set(briefed) == {"old"}
    assert live == ci and "past its TTL of 7 days" in live["old"]
    assert checked == (3 if files else 2), "judged by its clock, a lesson with a TTL counts as checked"


def test_the_clock_of_a_never_verified_lesson_runs_from_when_it_was_recorded(repo):
    """Governing files, it is reported as never verified already. Governing none, only the TTL speaks."""
    nodes = [lesson("old", at=None, ttl_days=7, created_at=NOW - 8 * DAY),
             lesson("new", at=None, ttl_days=7, created_at=NOW - 6 * DAY),
             lesson("files", at=None, ttl_days=7, created_at=NOW - 8 * DAY, files="g.py")]
    live, ci, briefed, checked = verdicts(nodes, repo)
    assert set(live) == set(ci) == set(briefed) == {"old", "files"} and checked == 3
    assert "never verified" in live["files"] and "2026-12-12" in live["old"]


def test_changed_files_and_a_stamp_with_no_run_are_said_before_the_ttl(repo):
    """Each says more about what to do. A stamp no check stands behind is refused with no files too:
    it would reset the clock by assertion."""
    old = head(repo)
    (repo / "g.py").write_text("g = 2\n")
    commit(repo, "g.py", when=NOW - 5 * DAY)
    changed = lesson("changed", at=NOW - 8 * DAY, sha=old, files="g.py", ttl_days=7)
    asserted = lesson("asserted", at=None, ttl_days=7)
    asserted.verified_at = NOW - DAY
    hits, _ = drift.scan_drift([changed, asserted], "r", str(repo), now_ms=NOW)
    why = {h.node_id: h for h in hits}
    assert "changed after" in why["changed"].reason
    assert "no `okl verify` evidence" in why["asserted"].reason and why["asserted"].evidence is False


def test_a_retired_lesson_and_another_repos_are_not_timed(repo):
    """The gate asks nobody to re-prove a lesson nobody keeps, or one that belongs elsewhere."""
    nodes = [lesson("gone", at=None, ttl_days=1, status="obsolete"),
             lesson("theirs", at=None, ttl_days=1)]
    nodes[1].scope = "repo:other"
    assert verdicts(nodes, repo) == ({}, {}, {}, 0)
    assert drift.snapshot(nodes, "r")["rules"] == []


def test_a_snapshot_changes_only_for_a_lesson_with_a_ttl(repo):
    """Every other entry keeps its exact form, so upgrading okl rewrites no committed snapshot; and
    okl up to 0.25.0 reads one with a TTL, passing over the lesson that governs no files."""
    sha = head(repo)
    snap = drift.snapshot([lesson("plain", at=NOW, sha=sha, files="g.py"),
                           lesson("timed", at=NOW, sha=sha, ttl_days=7),
                           lesson("unproven", at=None, ttl_days=7)], "r")
    plain, timed, unproven = snap["rules"]
    assert list(plain) == ["id", "type", "title", "scope", "files", "verified_at", "verified_by", "verified_commit"]
    assert timed["ttl_days"] == 7 and "created_at" not in timed and timed["files"] == ""
    assert unproven["created_at"] == NOW - 300 * DAY
    assert snap["format"] == "okl-drift-snapshot/1"


@pytest.mark.parametrize("bad", [{"ttl_days": "7"}, {"ttl_days": True}, {"ttl_days": 2**40},
                                 {"ttl_days": 7, "created_at": None}, {"ttl_days": 7, "created_at": "x"}],
                         ids=str)
def test_a_snapshot_entry_that_cannot_be_timed_is_refused(repo, bad):
    """Read with no date of its own, a never-verified lesson would count as recorded today, for ever."""
    entry = drift.snapshot([lesson("n", at=None, ttl_days=7)], "r")["rules"][0]
    nodes, problems = drift.nodes_from_snapshot({"rules": [{**entry, **bad}]})
    assert nodes == [] and "malformed" in problems[0]


def test_the_ttl_reaches_the_gate_the_snapshot_and_reverify(repo, capsys):
    """Through the commands: red at the gate and in CI's reading, listed with what to do, re-run by
    `okl reverify`, and green on both once its check has passed."""
    now = int(time.time() * 1000)
    put(repo, lesson("vendor-api", at=now - 8 * DAY, sha=head(repo), ttl_days=7))
    assert main(["export", "--drift"]) == 0
    commit(repo, "okl-drift.json")
    capsys.readouterr()
    for argv in (["drift", "--gate"], ["drift", "--gate", "--snapshot", "okl-drift.json"]):
        assert main(argv) == 1, argv
        said = capsys.readouterr().out
        assert "may be stale" in said and "past its TTL of 7 days" in said and "files:" not in said
    assert main(["reverify", "--yes"]) == 0
    assert "1 re-verified, 0 failed" in capsys.readouterr().out
    commit(repo, "okl-drift.json")
    assert main(["drift", "--gate"]) == main(["drift", "--gate", "--snapshot", "okl-drift.json"]) == 0
    assert "NOTHING CHECKED" not in capsys.readouterr().out


def test_a_failing_recheck_leaves_an_expired_lesson_stale(repo, capsys):
    """The clock is reset by a check that passed, and by nothing else."""
    node = lesson("vendor-api", at=int(time.time() * 1000) - 8 * DAY, sha=head(repo), ttl_days=7)
    node.verified_by = node.verified_by.replace("`true`", "`false`")
    put(repo, node)
    assert main(["reverify", "--yes"]) == 1
    assert main(["drift", "--gate"]) == 1


def test_setting_or_clearing_a_ttl_refreshes_the_snapshot(repo, capsys):
    """CI reads the committed file, not the store: a TTL only the store knew about was no gate there."""
    put(repo, lesson("timed", at=int(time.time() * 1000), sha=head(repo), files="g.py"))
    assert main(["export", "--drift"]) == 0
    snap = repo / "okl-drift.json"
    assert "ttl_days" not in snap.read_text()
    assert main(["update", "timed", "--ttl-days", "30"]) == 0
    assert json.loads(snap.read_text())["rules"][0]["ttl_days"] == 30
    assert main(["update", "timed", "--ttl-days", ""]) == 0
    assert "ttl_days" not in snap.read_text()


def test_the_briefing_says_it_once_with_the_limit_and_the_date(repo):
    """The TTL's own mark and drift's were two STALE marks that knew nothing of each other."""
    now = int(time.time() * 1000)
    put(repo, lesson("vendor-api", at=now - 8 * DAY, sha=head(repo), ttl_days=7, symptom="the vendor api call fails",
                     fix="read the changelog"),
        lesson("vendor-none", at=None, ttl_days=7, symptom="the vendor api call fails", fix="ask them"))
    result = Client().check("the vendor api call fails")
    text = core.render_check_for_agent(result)
    lines = {i: next(x for x in text.splitlines() if f"[{i}]" in x) for i in ("vendor-api", "vendor-none")}
    assert all(x.count("STALE") == 1 for x in lines.values()), lines
    day = _dt.datetime.fromtimestamp((now - 8 * DAY) / 1000, tz=_dt.UTC).strftime("%Y-%m-%d")
    assert "past its TTL of 7 days" in lines["vendor-api"] and day in lines["vendor-api"]
    assert "okl reverify" in lines["vendor-api"] and "okl verify vendor-none --run" in lines["vendor-none"]
    assert "2 lesson(s) are past their TTL" in text and "govern code that changed" not in text
    assert result["drifted"] == 2, "what the gate would say"


def test_git_running_out_of_time_does_not_hide_an_expired_lesson(repo):
    """The clock needs no git, so what it says stands where git said nothing."""
    nodes = [lesson("old", at=NOW - 8 * DAY, sha=head(repo), files="g.py", ttl_days=7),
             lesson("other", at=NOW - 8 * DAY, sha=head(repo), files="g.py")]
    briefing = {"rules": [core._node_public(n) for n in nodes]}
    drift.annotate_briefing(briefing, "r", str(repo), spent_s=60, now_ms=NOW)
    old, other = briefing["rules"]
    assert "past its TTL" in old["drift"]["reason"] and other["drift"]["checked"] is False


def test_show_says_a_never_verified_lesson_is_past_its_ttl(repo, capsys):
    """It said so only on the line that names the last check, which such a lesson does not have."""
    put(repo, lesson("vendor-none", at=None, ttl_days=7))
    assert main(["show", "vendor-none"]) == 0
    assert "STALE — past its ttl" in capsys.readouterr().out


def test_mcp_says_the_snapshot_needs_refreshing_for_a_lesson_with_a_ttl(repo):
    """The MCP tools cannot rewrite okl-drift.json, so CI would go on judging a retired lesson, or
    one whose limit changed, by the old one unless they say so."""
    pytest.importorskip("mcp")
    import asyncio

    from okl.mcp_server import _build
    client = Client()
    client.record(type="Rule", title="vendor api", scope="repo:r", id="api", ttl_days=30)
    client.record(type="Rule", title="plain", scope="repo:r", id="plain")

    def call(tool, **args):
        return str(asyncio.run(_build().call_tool(tool, args)))

    assert "okl export --drift" in call("okl_update", id="api", ttl_days=60)
    assert "okl export --drift" not in call("okl_update", id="api", title="vendor api v2")
    assert "has a time limit: run `okl export --drift`" in call("okl_retire", id="api", reason="gone")
    assert "okl export" not in call("okl_retire", id="plain", reason="gone")


def test_a_retried_update_still_refreshes_the_snapshot(repo):
    """The first try reached the store and its answer was lost, so the retry finds nothing to change
    while the committed file CI reads still holds the old limit (CodeRabbit on #231)."""
    Client().record(type="Rule", title="vendor api", scope="repo:r", id="api", ttl_days=30)
    assert main(["export", "--drift"]) == 0
    Client().update("api", ttl_days=1)          # applied, and the command never heard so
    assert main(["update", "api", "--ttl-days", "1"]) == 0
    assert json.loads((repo / "okl-drift.json").read_text())["rules"][0]["ttl_days"] == 1


@pytest.mark.parametrize("files", ["b.py", ""])
def test_a_retried_update_of_the_files_refreshes_the_snapshot_too(repo, files):
    """As for the limit: the retry found nothing to change, and CI's file went on naming the old files.
    Given nothing to watch, the lesson leaves the file; another lesson keeps it from being empty."""
    Client().record(type="Rule", title="another", scope="repo:r", id="other", files="g.py")
    Client().record(type="Rule", title="vendor api", scope="repo:r", id="api", files="a.py")
    assert main(["export", "--drift"]) == 0
    Client().update("api", files=files)         # applied, and the command never heard so
    assert main(["update", "api", "--files", files]) == 0
    held = {r["id"]: r["files"] for r in json.loads((repo / "okl-drift.json").read_text())["rules"]}
    assert held.get("api", "") == files


def test_a_record_that_does_not_say_when_it_began_is_not_called_expired(repo):
    """An answer with no creation date and no check: counting from 1970 would call a new lesson expired."""
    rec = {"id": "n", "scope": "repo:r", "ttl_days": 7, "verified_at": None}
    assert drift._record_expired(rec, NOW) is None
    assert drift._record_expired({**rec, "created_at": NOW - 8 * DAY}, NOW)["expired"] is True


# --- what the lesson review of this change found --------------------------------------------------


def test_a_limit_can_be_cleared_over_a_shared_service(remote):
    """The way out the docs give, `--ttl-days ""`, was refused by the service's int field (422)."""
    c = Client()
    c.record(type="Rule", title="vendor api", scope="org", id="api", ttl_days=30)
    assert c.update("api", ttl_days="")["ttl_days"] is None
    assert remote.store.get_node("api").ttl_days is None


def test_a_lesson_with_a_limit_does_not_hide_that_git_answered_nothing(tmp_path):
    """With no git here no governed file was looked at, so an unexpired limit is no all-clear."""
    nodes = [lesson("files", at=NOW, files="g.py", sha="a" * 40), lesson("timed", at=NOW, ttl_days=7)]
    assert drift.scan_drift(nodes, "r", str(tmp_path), now_ms=NOW) == ([], 0)
    assert drift.scan_drift(nodes[1:], "r", str(tmp_path), now_ms=NOW) == ([], 1)      # the clock alone needs no git


def test_clearing_the_last_watched_lesson_says_the_snapshot_is_empty(repo, capsys):
    """CI fails on a snapshot of no rules, so "commit it" was the wrong thing to say."""
    Client().record(type="Rule", title="vendor api", scope="repo:r", id="api", ttl_days=30)
    assert main(["export", "--drift"]) == 0
    capsys.readouterr()
    assert main(["update", "api", "--ttl-days", ""]) == 0
    out, err = capsys.readouterr()
    assert "commit it so CI sees" not in out and "git rm -f okl-drift.json" in err


def test_one_line_for_an_expired_lesson_marks_it_once_and_says_it_was_never_verified(repo):
    """Cut to one line to fit the hook, it read STALE twice and no longer said that no check had passed."""
    rec = {"id": "n", "title": "t", "type": "Rule", "scope": "repo:r", "ttl_days": 7, "verified_at": None,
           "created_at": NOW - 8 * DAY, "stale": True}
    rec["drift"] = drift._record_drift(rec, "repo:r", str(repo), now_ms=NOW)
    said = core._also_line(core._one_line_entry(rec))
    assert said.count("STALE") == 1 and "NEVER VERIFIED" in said
    # With files too, drift says UNVERIFIED, which does not say its limit ran out: both are said.
    rec["files"] = "g.py"
    rec["drift"] = drift._record_drift(rec, "repo:r", str(repo), now_ms=NOW)
    said = core._also_line(core._one_line_entry(rec))
    assert "STALE" in said and "UNVERIFIED" in said


def test_an_expired_stamp_with_no_check_is_unproven_when_git_is_slow_too(repo):
    """Out of time, it was called last verified, and pointed at `okl reverify`, which has no check to run."""
    rec = {"id": "n", "scope": "repo:r", "files": "g.py", "ttl_days": 7, "verified_at": NOW - 8 * DAY,
           "verified_by": None, "created_at": NOW - 9 * DAY}
    assert drift._record_expired(rec, NOW)["reason"] == "verified with no observed check"


def test_an_entry_kept_from_this_branch_takes_the_new_limit(repo):
    """Checked on another branch, a lesson keeps this branch's stamp in the snapshot; its limit is the
    store's, or the gate would pass what the briefing calls stale."""
    here = head(repo)
    old = drift.snapshot([lesson("n", at=NOW - 8 * DAY, sha=here, files="g.py")], "r")
    subprocess.run([*GIT, "-C", str(repo), "checkout", "-qb", "other"], check=True)
    (repo / "g.py").write_text("g = 2\n")
    there = commit(repo, "g.py")
    subprocess.run([*GIT, "-C", str(repo), "checkout", "-q", "main"], check=True)
    node = lesson("n", at=NOW, sha=there, files="g.py", ttl_days=7)
    (kept,) = drift.branch_snapshot([node], "r", str(repo), old)["rules"]
    assert kept["verified_commit"] == here and kept["ttl_days"] == 7
    # One this branch never verified keeps its limit as well, on a clock that reads, and is still judged.
    node.created_at = NOW - 8 * DAY
    never = {**{k: v for k, v in kept.items() if k != "ttl_days"}, "files": "future.py", "verified_at": None,
             "verified_by": None, "verified_commit": None}
    held = drift.branch_snapshot([node], "r", str(repo), {"rules": [never]})
    assert held["rules"][0]["ttl_days"] == 7 and held["rules"][0]["created_at"] == node.created_at
    nodes, problems = drift.nodes_from_snapshot(held)
    assert problems == []
    assert [h.expired for h in drift.scan_drift(nodes, "r", str(repo), now_ms=NOW)[0]] == [True]
    node.ttl_days = None
    assert "ttl_days" not in drift.branch_snapshot([node], "r", str(repo), {"rules": [kept]})["rules"][0]


def test_a_changed_file_does_not_hide_that_the_limit_ran_out_too(repo):
    """Putting the code back clears only the first: the briefing says both."""
    rec = {"id": "n", "scope": "repo:r", "files": "g.py", "ttl_days": 7, "verified_at": None,
           "created_at": NOW - 8 * DAY, "stale": True}
    rec["drift"] = drift._record_drift(rec, "repo:r", str(repo), now_ms=NOW)
    said = core._drift_tag(rec)
    assert "UNVERIFIED" in said and "also past its TTL of 7 days" in said
    assert "also" not in drift._record_drift({**rec, "created_at": NOW}, "repo:r", str(repo), now_ms=NOW)


def test_the_proof_count_calls_a_lesson_with_a_limit_watched(repo):
    """Drift asks for its check again when the limit runs out, so it is not "checked once"."""
    put(repo, lesson("timed", at=NOW, sha=head(repo), ttl_days=7), lesson("once", at=NOW, sha=head(repo)))
    s = Client()._local_store()
    kinds = core.proof_kinds(s, "r", s.all_nodes())
    assert (kinds["watched"], kinds["checked_once"]) == (1, 1)
