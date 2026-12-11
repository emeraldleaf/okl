"""Drift reads the history once for every rule (the 2026-12-09 sweep of silent drops).

One `git log -1` per rule, each with its own 15-second timeout, skipped a rule git could not
date in time and the gate printed OK with the rest; #573 made it say so. Now one walk answers
every rule, and the gate waits for git. These tests hold the walk to what one `git log -1` per
rule says, on the histories where the two must agree, and hold the briefing's one deadline.
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from okl import core, drift
from okl.store import Node, from_top, reads_like_git

GIT = ["-c", "user.email=t@t", "-c", "user.name=t"]
T = 1_700_000_000   # the commits' clock: T plus each commit's own second


def _git(repo, *args, when=None):
    env = {**os.environ}
    if when is not None:
        env.update(GIT_COMMITTER_DATE=f"@{T + when} +0000", GIT_AUTHOR_DATE=f"@{T + when} +0000")
    return subprocess.run(["git", "-C", str(repo), *GIT, *args], capture_output=True, text=True,
                          check=True, env=env).stdout.strip()


def _write(repo, path, text):
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _commit(repo, when, **files):
    """Write `files` (a None value deletes), commit at second `when` after T."""
    for path, text in files.items():
        path = path.replace("__", "/")
        if text is None:
            _git(repo, "rm", "-q", path)
        else:
            _write(repo, path, text)
            _git(repo, "add", path)
    _git(repo, "commit", "-qm", f"at {when}", when=when)


@pytest.fixture
def history(tmp_path):
    """A history with what a walk can get wrong: merges of each kind, a rename, a deletion, a
    file under a folder, and commits whose times are not in the order they were made."""
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _commit(repo, 1000, **{"a.py": "1", "b.py": "1", "docs__x.md": "1", "src__okl__m.py": "1",
                           "src__oka": "1", "old.txt": "1", "Mixed.TXT": "1"})
    _commit(repo, 1100, **{"a.py": "2"})
    _git(repo, "switch", "-qc", "side")
    _commit(repo, 1200, **{"b.py": "side"})
    _commit(repo, 1250, **{"docs__x.md": "side"})
    _git(repo, "switch", "-q", "main")
    _commit(repo, 1300, **{"src__okl__m.py": "2"})
    _git(repo, "merge", "-q", "--no-edit", "side", when=1400)          # both sides changed something
    _git(repo, "mv", "old.txt", "new.txt")
    _git(repo, "commit", "-qm", "rename", when=1500)
    _commit(repo, 1600, **{"b.py": None})                                # a deletion
    _commit(repo, 1550, **{"Mixed.TXT": "2"})                             # an older clock, made later
    _git(repo, "switch", "-qc", "ours")
    _commit(repo, 1700, **{"a.py": "discarded"})
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "-s", "ours", "--no-edit", "ours", when=1800)   # the side's change dropped
    return repo


SPECS = ["a.py", "b.py", "docs/", "docs/*.md", "src/okl", "src/ok?", "src/*.py", "sr*", "old.txt",
         "new.txt", "*.TXT", ":(icase)mixed.txt", ":(glob)src/**/*.py", ":(glob)*.py",
         ":(literal)a.py", ":(top)docs", ":/a.py", "never.py", "src/oka", "a.py,never.py",
         "b.py,docs/x.md", ":!a.py", ":(exclude)docs", "src/ok[l]", "./a.py"]


def _one_by_one(repo, spec):
    """What drift asked before: one `git log -1` for the rule."""
    out = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%ct", "--",
                          *[s for s in spec.split(",") if s]], capture_output=True, text=True)
    return int(out.stdout.strip()) * 1000 if out.returncode == 0 and out.stdout.strip() else None


def test_one_walk_dates_every_rule_as_one_git_log_per_rule_does(history):
    """Every kind of entry, on a history with merges, a rename, a deletion and clocks out of
    order: the walk's date for each rule is the one `git log -1 -- <files>` gives."""
    hist = drift._History(str(history))
    keys = [drift._key(s.split(",")) for s in SPECS]
    hist.walk(keys)
    got = {s: hist.last(k) for s, k in zip(SPECS, keys, strict=True)}
    want = {s: _one_by_one(history, s) for s in SPECS}
    assert got == want


def test_the_walk_reads_entries_from_the_folder_okl_runs_in(history):
    """In a folder below the top, git reads an entry from that folder and `:(top)` from the top;
    the walk's paths come from the top, so it reads them the same way."""
    sub = history / "src"
    hist = drift._History(str(sub))
    specs = ["okl", "okl/m.py", ":(top)docs", ":/a.py", "a.py", "oka"]
    keys = [drift._key([s]) for s in specs]
    hist.walk(keys)
    assert {s: hist.last(k) for s, k in zip(specs, keys, strict=True)} == {
        s: _one_by_one(sub, s) for s in specs}


def test_one_walk_for_any_number_of_rules(history, monkeypatch):
    """Twenty rules, one `git log` over history: the per-rule calls were what ran out of time."""
    walks = []
    real = subprocess.Popen

    def popen(cmd, *a, **k):   # subprocess.run starts its own Popen: every git call passes here
        walks.append(cmd) if "log" in cmd else None
        return real(cmd, *a, **k)
    monkeypatch.setattr(drift.subprocess, "Popen", popen)
    rules = [Node(id=f"r{i}", type="Rule", title="t", scope="org", files=s) for i, s in
             enumerate(s for s in SPECS if reads_like_git(s.split(",")[0]) and s != "./a.py")]
    assert len(rules) >= 15
    hits, checked = drift.scan_drift(rules, "r", str(history))
    assert len(walks) == 1 and "-m" in walks[0], walks      # the walk, and no rule asked one by one
    assert checked == sum(1 for n in rules if _one_by_one(history, n.files) is not None)
    assert all(h.reason.startswith("governed source has commits") for h in hits)


def test_entries_the_walk_cannot_read_as_git_does_are_asked_of_git():
    """Exclusion, attributes, character classes, escapes and paths git normalises go to git."""
    assert all(reads_like_git(s) for s in ["a.py", "docs/", "src/*.py", ":(glob)**/x", ":/a",
                                            ":(top,icase)A", ":(literal)a[1].py"])
    assert not any(reads_like_git(s) for s in [":!a.py", ":^a.py", ":(exclude)a", ":(attr:x)a",
                                                "src/ok[l]", "a\\*", "./a.py", "a/../b", "/abs", ":()"])
    assert from_top(":/a") and from_top(":(top)a") and not from_top("a") and not from_top(":(glob)a")


def test_a_verified_rule_is_judged_by_one_diff_per_commit(history, monkeypatch):
    """Rules stamped at one commit share one diff, and the verdict is the per-rule diff's."""
    head = _git(history, "rev-parse", "HEAD")
    first = _git(history, "rev-list", "--max-parents=0", "HEAD")
    hist = drift._History(str(history))
    keys = [drift._key([s]) for s in ["a.py", "docs/", "src/okl", "new.txt", "never.py"]]
    hist.walk(keys)
    want = {(c, k): subprocess.run(["git", "-C", str(history), "diff", "--quiet", c, "HEAD", "--", *k]
                                   ).returncode == 1 for c in (first, head) for k in keys}
    diffs = []
    real_run = subprocess.run

    def run(cmd, *a, **k):
        diffs.append(cmd) if "diff" in cmd else None
        return real_run(cmd, *a, **k)
    monkeypatch.setattr(drift.subprocess, "run", run)
    assert {(c, k): hist.changed_since(c, k) for c, k in want} == want
    assert len(diffs) == 2, diffs
    assert hist.changed_since("0" * 40, keys[0]) is None          # a commit this clone lacks


@pytest.fixture
def slow_git(tmp_path, monkeypatch):
    """A git whose history walk takes two seconds: a long history, as the briefing meets it."""
    real = shutil.which("git")
    shim = tmp_path / "bin" / "git"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/sh\ncase " $* " in *" log "*) sleep 2;; esac\nexec "{real}" "$@"\n')
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")


def test_the_gate_waits_for_git_and_the_briefing_says_what_it_could_not_wait_for(history, slow_git,
                                                                                 monkeypatch):
    """The gate has no deadline: a slow walk still answers every rule. The briefing, in a prompt
    hook, has one for all its lessons together, and marks each it could not date NOT CHECKED,
    never clean."""
    monkeypatch.setattr(drift, "GIT_TIMEOUT", 0.5)
    rule = Node(id="slow-rule", type="Rule", title="slow", scope="org", files="a.py")
    hits, checked = drift.scan_drift([rule], "r", str(history))
    assert checked == 1 and [h.node_id for h in hits] == ["slow-rule"], hits
    assert "OK —" not in drift.render_drift(hits, checked)
    result = {"rules": [{"id": "slow-rule", "files": "a.py", "scope": "org", "verified_at": 1}]}
    drift.annotate_briefing(result, "r", str(history))
    assert result["rules"][0]["drift"]["reason"] == drift.NOT_CHECKED, result
    tag = core._drift_tag({"id": "slow-rule", "drift": result["rules"][0]["drift"]})
    assert "NOT CHECKED" in tag and "okl drift waits for git" in tag


def test_the_briefing_reads_every_briefed_lesson_in_one_walk(history, monkeypatch):
    """Ten briefed lessons, one walk, each marked as scan_drift would mark it."""
    walks = []
    real = subprocess.Popen

    def popen(cmd, *a, **k):
        walks.append(cmd) if "log" in cmd else None
        return real(cmd, *a, **k)
    monkeypatch.setattr(drift.subprocess, "Popen", popen)
    specs = ["a.py", "docs/", "src/okl", "new.txt", "never.py", "*.TXT", "sr*", "old.txt", "src/oka", "b.py"]
    result = {"rules": [{"id": f"r{i}", "files": s, "scope": "org", "verified_at": None}
                        for i, s in enumerate(specs)]}
    drift.annotate_briefing(result, "r", str(history))
    assert len(walks) == 1
    marked = {r["files"] for r in result["rules"] if r.get("drift")}
    assert marked == set(specs) - {"never.py"}, json.dumps(result)


def test_the_troubleshooting_table_states_the_briefings_time_for_git():
    """GETTING-STARTED names the deadline; it moves with the code (doc-claim-governs-doc-and-code)."""
    text = (Path(__file__).resolve().parents[1] / "docs" / "GETTING-STARTED.md").read_text()
    assert f"git took over {drift.GIT_TIMEOUT} s to say when the briefed lessons' files" in text


def test_an_entry_that_looks_like_an_option_reaches_git_as_a_path(history, tmp_path):
    """Stored entries go to git after `--` in every call the walk makes (lesson n_adea7f2c7373):
    an entry written as an option is a path that matches nothing, not git writing a file."""
    pwned = tmp_path / "pwned"
    hostile = [f"--output={pwned}", "-p", "$(touch pwned)"]
    head = _git(history, "rev-parse", "HEAD")
    rules = [Node(id=f"h{i}", type="Rule", title="t", scope="org", files=f"{h},a.py", verified_at=1,
                  verified_commit=head) for i, h in enumerate(hostile)]
    hits, checked = drift.scan_drift(rules, "r", str(history))
    hist = drift._History(str(history))
    hist.walk([drift._key([f"--output={pwned}"])])
    assert hist.last(drift._key([f"--output={pwned}"])) is None
    assert hist.changed_since(head, drift._key([f"--output={pwned}", "a.py"])) is False
    assert not pwned.exists() and not (history / "pwned").exists() and checked == len(rules), hits
