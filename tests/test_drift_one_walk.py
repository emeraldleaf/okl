"""Drift reads the history once for every rule (the 2026-12-09 sweep of silent drops).

One `git log -1` per rule, each with its own 15-second timeout, skipped a rule git could not
date in time and the gate printed OK with the rest; #573 made it say so. Now one walk answers
every rule, and the gate waits for git. These tests hold the walk to what one `git log -1` per
rule says, on the histories where the two must agree, and hold the briefing's one deadline.
"""
import contextlib
import json
import os
import shutil
import signal
import stat
import subprocess
import time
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


def test_the_walk_dates_as_git_log_does_on_a_git_whose_m_follows_every_parent(history, monkeypatch):
    """git 2.56 reads `-m` as --diff-merges=separate, which turns history simplification off: the
    walk, run with `-m`, went down the side a `-s ours` merge discarded and dated a.py by it (CI on
    #576), where `git log -1 -- a.py` follows only the parent the merge kept. That git is emulated on
    any git here by adding --full-history wherever a `git log` carries -m."""
    real = subprocess.Popen

    def popen(cmd, *a, **k):
        if "log" in cmd and "-m" in cmd:
            at = cmd.index("log") + 1
            cmd = [*cmd[:at], "--full-history", *cmd[at:]]
        return real(cmd, *a, **k)
    monkeypatch.setattr(drift.subprocess, "Popen", popen)
    hist = drift._History(str(history))
    keys = [drift._key(s.split(",")) for s in SPECS]
    hist.walk(keys)
    got = {s: hist.last(k) for s, k in zip(SPECS, keys, strict=True)}
    monkeypatch.setattr(drift.subprocess, "Popen", real)
    assert got == {s: _one_by_one(history, s) for s in SPECS}


def test_rules_past_the_argument_limit_together_are_asked_one_by_one(history, monkeypatch):
    """Every rule's entries in one git call can pass the host's limit on a command's arguments, and the
    walk raised E2BIG before any rule was dated (the sweep before 0.23.0, #584). Past that limit, here
    any call naming more than three entries, each rule is asked alone and dated as one `git log -1` per
    rule dates it; the diff of every rule's entries at a commit falls back the same way."""
    import errno
    real = subprocess.Popen

    def popen(cmd, *a, **k):
        if "--" in cmd and len(cmd) - cmd.index("--") > 4:
            raise OSError(errno.E2BIG, "Argument list too long")
        return real(cmd, *a, **k)
    keys = [drift._key(s.split(",")) for s in SPECS]
    root = _git(history, "rev-list", "--max-parents=0", "HEAD")
    whole = drift._History(str(history))
    whole.walk(keys)
    want = {s: whole.changed_since(root, k) for s, k in zip(SPECS, keys, strict=True)}
    monkeypatch.setattr(drift.subprocess, "Popen", popen)
    hist = drift._History(str(history))
    hist.walk(keys)
    got = {s: hist.last(k) for s, k in zip(SPECS, keys, strict=True)}
    changed = {s: hist.changed_since(root, k) for s, k in zip(SPECS, keys, strict=True)}
    monkeypatch.setattr(drift.subprocess, "Popen", real)
    assert got == {s: _one_by_one(history, s) for s in SPECS}
    assert changed == want and True in changed.values() and False in changed.values(), changed


def test_a_walk_whose_second_git_cannot_start_ends_the_first(history, monkeypatch):
    """When diff-tree could not start for a reason other than the argument limit, the error was raised
    with `git log`, started first, still running and never waited for (CodeRabbit on #584): it is ended
    either way, and the error still raised."""
    import errno
    real, started = subprocess.Popen, []

    def popen(cmd, *a, **k):
        if "diff-tree" in cmd:
            raise OSError(errno.EAGAIN, "Resource temporarily unavailable")
        started.append(real(cmd, *a, **k))
        return started[-1]
    monkeypatch.setattr(drift.subprocess, "Popen", popen)
    hist = drift._History(str(history))
    with pytest.raises(OSError) as raised:
        hist.walk([drift._key(["a.py"])])
    monkeypatch.setattr(drift.subprocess, "Popen", real)
    assert raised.value.errno == errno.EAGAIN
    assert any("log" in p.args for p in started) and all(p.returncode is not None for p in started), started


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
    ran = list(walks)                           # what drift ran, before the test's own git calls below
    undated = sum(1 for n in rules if _one_by_one(history, n.files) is None)
    assert "-m" not in ran[0], ran            # the walk is git log's own: -m on it follows every parent
    assert all("-1" in w for w in ran[1:]), ran
    assert len(ran) == 1 + undated, ran         # the walk, and alone only each rule it left undated
    assert checked == sum(1 for n in rules if _one_by_one(history, n.files) is not None)
    assert all(h.reason.startswith("governed source has commits") for h in hits)


def test_entries_the_walk_cannot_read_as_git_does_are_asked_of_git():
    """Exclusion, attributes, character classes, escapes and paths git normalises go to git."""
    assert all(reads_like_git(s) for s in ["a.py", "docs/", "src/*.py", ":(glob)**/x", ":/a",
                                            ":(top,icase)A", ":(literal)a[1].py", ":(glob)a/**",
                                            ":(glob)a/**/b", "a**"])
    assert not any(reads_like_git(s) for s in [":!a.py", ":^a.py", ":(exclude)a", ":(attr:x)a",
                                                "src/ok[l]", "a\\*", "./a.py", "a/../b", "/abs", ":()"])
    # In :(glob), git reads `**` alone as everything and a `**` inside a segment unlike path_matches.
    assert not any(reads_like_git(s) for s in [":(glob)**", ":(glob)dd**", ":(glob)a/b**/c"])
    # git's `?` is one byte and its icase ASCII only: é is two bytes, and É folds only in Python.
    assert not any(reads_like_git(s) for s in [":(glob)src/??.py", "a?.py", ":(icase)É.py"])
    assert reads_like_git(":(literal)a?.py") and reads_like_git(":(icase)A.py")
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
    # A prompt hook whose tries had used all of git's time still briefs, and says the same (#635).
    monkeypatch.setattr(drift, "GIT_TIMEOUT", 60)
    late = {"rules": [{"id": "slow-rule", "files": "a.py", "scope": "org", "verified_at": 1}]}
    drift.annotate_briefing(late, "r", str(history), spent_s=60)
    assert late["rules"][0]["drift"]["reason"] == drift.NOT_CHECKED and late["drift_not_checked"] == 1
    tag = core._drift_tag({"id": "slow-rule", "drift": result["rules"][0]["drift"]})
    assert "NOT CHECKED" in tag and "okl drift waits for git" in tag
    # Not knowing is not drift: counted apart, and kept out of the exposure log's drifted ids (#591).
    assert "drifted" not in result and result["drift_not_checked"] == 1 and core.drifted_ids(result) == []
    assert "not checked for drift" in core._notice_marks(result) and "need re-checking" not in core._notice_marks(result)


def test_a_never_verified_lesson_on_uncommitted_files_is_unverified_not_not_checked():
    """Told apart from drift's NOT_CHECKED by the fields it lacks, a never-verified lesson whose files are
    not committed yet (no date to give) was marked NOT CHECKED; it reads by its own `checked` field (#591)."""
    d = {"files": "new.py", "reason": "never verified"}
    assert "UNVERIFIED" in core._drift_tag({"id": "n", "drift": d}) and core._drift_word(d) == "UNVERIFIED"
    assert core.drifted_ids({"rules": [{"id": "n", "drift": d}]}) == ["n"]
    late = {"files": "a.py", "reason": drift.NOT_CHECKED, "checked": False}
    assert core._drift_word(late) == "NOT CHECKED" and core.drifted_ids({"rules": [{"id": "s", "drift": late}]}) == []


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
    assert len(walks) == 2 and "-1" in walks[1] and "never.py" in walks[1]   # the walk; never.py, undated, alone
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


def test_a_verdict_by_time_does_not_depend_on_the_rules_walked_with_it(tmp_path):
    """A rule verified with no commit this clone has is judged by time, and its files are dated by
    their own `git log -1`: the walk's date can follow a merge's other parent when another rule's
    files lead there, and the gate (every rule) and the briefing (the briefed ones) then disagreed.
    Here a merge keeps main's r.py and the side's s.py; r.py last changed at 1000, before the check."""
    import datetime as dt
    repo = tmp_path / "m"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _commit(repo, 1000, **{"r.py": "1", "s.py": "1"})
    _git(repo, "switch", "-qc", "side")
    _commit(repo, 2000, **{"r.py": "side", "s.py": "side"})
    _git(repo, "switch", "-q", "main")
    _commit(repo, 1500, **{"other.txt": "main"})
    subprocess.run(["git", "-C", str(repo), *GIT, "merge", "-q", "--no-commit", "--no-ff", "side"],
                   capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": f"@{T + 3000} +0000",
                                             "GIT_AUTHOR_DATE": f"@{T + 3000} +0000"})
    _git(repo, "checkout", "-q", "main", "--", "r.py")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "merge", when=3000)
    assert _git(repo, "log", "-1", "--format=%ct", "--", "r.py") == str(T + 1000)
    at = (T + 1500) * 1000                       # verified after r.py's own last change, before side's
    stamp = f"`true` exit 0 @ {dt.datetime.fromtimestamp(at / 1000, dt.UTC):%Y-%m-%dT%H:%MZ}"
    r = Node(id="r", type="Rule", title="r", scope="org", files="r.py", verified_at=at, verified_by=stamp)
    s = Node(id="s", type="Rule", title="s", scope="org", files="s.py", verified_at=at, verified_by=stamp)
    together, _ = drift.scan_drift([r, s], "x", str(repo))
    alone, _ = drift.scan_drift([r], "x", str(repo))
    assert "r" not in {h.node_id for h in together} | {h.node_id for h in alone}, together
    assert "s" in {h.node_id for h in together}             # s.py did change after the check
    result = {"rules": [{"id": "r", "files": "r.py", "scope": "org", "verified_at": at, "verified_by": stamp}]}
    drift.annotate_briefing(result, "x", str(repo))
    assert not result["rules"][0].get("drift"), result


def test_a_walk_git_refuses_asks_each_rule_alone_and_a_cut_stream_dates_nothing(history):
    """git refuses the whole walk over one entry it rejects (glob and literal together), and its
    other rules were all left undated as if no commit had touched them: each is now asked alone.
    A stream the deadline stopped can end inside a commit (one block of a merge, part of its
    files), so that last commit dates nothing and every rule left is not checked."""
    bad, good = drift._key([":(glob,literal)a.py"]), drift._key(["a.py"])
    hist = drift._History(str(history))
    hist.walk([bad, good])
    assert hist.last(good) == int(_git(history, "log", "-1", "--format=%ct", "--", "a.py")) * 1000
    assert hist.last(bad) is None
    cut = drift._History(str(history))
    cut._specs |= set(good)
    cut._settle({good}, (T * 1000, [["a.py"]]), None)
    with pytest.raises(drift.GitTimeoutError):
        cut.last(good)
    whole = drift._History(str(history))
    whole._specs |= set(good)
    whole._settle({good}, (T * 1000, [["a.py"]]), 0)
    assert whole.last(good) == T * 1000


def test_a_rule_the_walk_leaves_undated_is_asked_alone_before_it_is_skipped(tmp_path):
    """r.py added and verified on main, then deleted there; a side that never had it, changing only
    s.py, merged. Walked with s.py, git follows the merge into the side, where r.py never was, and
    r.py came back undated: the gate skipped it as untouched, though its own `git log` finds the
    deletion and a briefing of it alone says drifted (CodeRabbit)."""
    import datetime as dt
    repo = tmp_path / "d"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _commit(repo, 1000, **{"s.py": "1"})
    _git(repo, "switch", "-qc", "side")
    _commit(repo, 1100, **{"s.py": "side"})
    _git(repo, "switch", "-q", "main")
    _commit(repo, 1200, **{"r.py": "1"})
    verified = _git(repo, "rev-parse", "HEAD")
    _commit(repo, 1300, **{"r.py": None})
    _git(repo, "merge", "-q", "--no-edit", "side", when=1400)
    at = (T + 1250) * 1000
    stamp = f"`true` exit 0 @ {dt.datetime.fromtimestamp(at / 1000, dt.UTC):%Y-%m-%dT%H:%MZ}"
    r = Node(id="r", type="Rule", title="r", scope="org", files="r.py", verified_at=at, verified_by=stamp,
             verified_commit=verified)
    s_ = Node(id="s", type="Rule", title="s", scope="org", files="s.py", verified_at=at, verified_by=stamp,
              verified_commit=verified)
    alone, _ = drift.scan_drift([r], "x", str(repo))
    together, checked = drift.scan_drift([r, s_], "x", str(repo))
    assert "r" in {h.node_id for h in alone}
    assert "r" in {h.node_id for h in together} and checked == 2, together


def test_the_deadline_ends_what_git_started_too(history, tmp_path, monkeypatch):
    """A process git, or a wrapper around it, started holds the walk's pipe open after git is
    killed, and the read waited for it, past the prompt hook's time (CodeRabbit). The deadline
    ends git's whole session."""
    import time
    real = shutil.which("git")
    shim = tmp_path / "bin2" / "git"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/sh\ncase " $* " in *" log "*) sleep 30 & wait;; esac\nexec "{real}" "$@"\n')
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(drift, "GIT_TIMEOUT", 0.5)
    result = {"rules": [{"id": "x", "files": "a.py", "scope": "org", "verified_at": 1}]}
    began = time.monotonic()
    drift.annotate_briefing(result, "r", str(history))
    assert time.monotonic() - began < 5, "the read waited for a process git started"
    assert result["rules"][0]["drift"]["reason"] == drift.NOT_CHECKED


def test_one_entry_git_refuses_does_not_send_every_rule_stamped_at_a_commit_to_times(history):
    """git refuses a diff over every rule's entries when one of them is bad, and every rule verified at
    that commit was judged by time instead: a change reverted since then read as drift."""
    bad, good = drift._key([":(glob,literal)a.py"]), drift._key(["docs/"])
    hist = drift._History(str(history))
    hist.walk([bad, good])
    head = _git(history, "rev-parse", "HEAD")
    assert hist.changed_since(head, good) is False                      # the rule's own diff: unchanged
    first = _git(history, "rev-list", "--max-parents=0", "HEAD")
    assert hist.changed_since(first, good) is True


def test_a_merge_printed_for_only_the_parent_it_differs_from_dates_nothing():
    """diff-tree -m prints a merge's block only for each parent it differs from (git 2.56, walking
    every parent under -m, passed it one whose files match a parent's), and that one block was read
    as a merge that differs from every parent: a `-s ours` merge dated a.py, which `git log -- a.py`
    passes over."""
    import io
    p1, p2, m, c = "1" * 40, "2" * 40, "3" * 40, "4" * 40
    out = (f"\0{m} {T + 1800} {p1} {p2}\n" "\0a.py\0"          # the merge: a block for p2 alone
           f"\0{c} {T + 1100} {p1}\n" "\0a.py\0").encode()
    hist = drift._History(".")
    key = drift._key(["a.py"])
    hist._specs |= set(key)
    hist._prefix = ""
    pending = {key}
    tail = hist._read(io.BytesIO(out), pending)
    assert pending == {key} and tail == ((T + 1100) * 1000, [["a.py"]])   # the merge dated nothing
    both = (f"\0{m} {T + 1800} {p1} {p2}\n" "\0a.py\0" f"\0{m} {T + 1800} {p1} {p2}\n" "\0a.py\0").encode()
    assert hist._read(io.BytesIO(both), {key}) == ((T + 1800) * 1000, [["a.py"], ["a.py"]])


def _runs(pid: int) -> bool:
    """Whether `pid` is a running process. Signal 0 says only that the pid exists, and a killed process
    the system that adopted it has not reaped yet still does, so the test could fail with nothing
    running (CodeRabbit's reading, in the sweep before 0.23.0, #595): an ended one waiting to be reaped
    (a zombie, state Z to `ps`) is not running. Where `ps` gives no state for a pid that exists, it is
    read as running, so the test fails rather than pass on a process it could not see."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    except OSError:
        return True
    return not out.stdout.strip().startswith("Z") if out.stdout.strip() else True


def test_runs_tells_a_zombie_from_a_running_process():
    """A child killed and not yet waited for is a zombie: _runs reads it as ended, a live one as running."""
    child = subprocess.Popen(["sleep", "30"])
    try:
        assert _runs(child.pid)
        child.kill()                  # not waited for: a zombie until it is
        for _ in range(50):
            if not _runs(child.pid):
                break
            time.sleep(0.02)
        os.kill(child.pid, 0)         # the pid is still there, so signal 0 alone read it as running
        assert not _runs(child.pid)
    finally:
        child.kill()
        child.wait()


def test_a_walk_ends_what_an_exited_git_left_in_its_session(history, tmp_path, monkeypatch):
    """A git wrapper that starts a process and exits leaves it in the walk's session; the walk read
    to its end (a rule no commit dates) and killed only what was still running, so that process
    outlived it (CodeRabbit)."""
    real = shutil.which("git")
    pid_file = tmp_path / "left.pid"
    shim = tmp_path / "bin3" / "git"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/sh\ncase " $* " in *" --format=%H "*) sleep 30 >/dev/null 2>&1 & '   # the walk's log
                    f'echo $! > "{pid_file}";; esac\nexec "{real}" "$@"\n')
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    hist = drift._History(str(history))
    hist.walk([drift._key(["never.py"])])
    left = int(pid_file.read_text())
    try:
        for _ in range(50):           # the kill is sent before walk returns; the exit is the kernel's
            if not _runs(left):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("a process the wrapper started outlived the walk")
    finally:
        with contextlib.suppress(OSError):
            os.kill(left, signal.SIGKILL)


def test_icase_folds_ascii_only_as_git_does():
    """`:(icase)K*.py` is ASCII, so the walk matched it in Python, where str.lower folds the Kelvin sign
    (U+212A) to `k`; git does not, and a commit to a file named with it dated the rule (the sweep before
    0.23.0, #593). Only A to Z fold, in the matcher and so in the walk's attribution."""
    from okl.store import path_matches
    kelvin = "\u212a.py"
    assert not path_matches(":(icase)K*.py", kelvin) and path_matches(":(icase)K*.py", "kay.py")
    assert path_matches(":(icase)k*.py", "KAY.PY") and path_matches(":(icase,glob)src/K*.py", "SRC/kay.py")
    assert reads_like_git(":(icase)K*.py") and not reads_like_git(":(icase)\u212a*.py")
    hist = drift._History(".")
    key = drift._key([":(icase)K*.py"])
    hist._specs |= {*key, "*.py"}
    hist._prefix = ""
    assert not hist._covers(key, kelvin) and hist._covers(key, "kay.py")


@pytest.mark.parametrize("governed", ["closed/new.py", "x" * 300], ids=["closed folder", "long name"])
def test_a_lesson_about_a_path_that_cannot_be_looked_at_is_briefed_unchecked(tmp_path, monkeypatch, capsys, governed):
    """A never-verified lesson on an uncommitted file in a folder this user cannot open: exists() raised on Python
    3.11 to 3.13, so `okl check` ended with a traceback, exit 1, and the prompt was blocked (#643). A name too long
    raised the same way."""
    from okl.cli import main
    from okl.store import Store
    repo = tmp_path / "r"; repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, 1, a="a")
    closed = repo / "closed"; closed.mkdir()
    (closed / "new.py").write_text("x")
    db = f"sqlite:///{tmp_path / 's.db'}"
    s = Store(db)
    s.add_node(Node(id="shut", type="Rule", title="close the file handle in the parser", scope="org", files=governed))
    s.close()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("OKL_DATABASE_URL", db)
    closed.chmod(0)
    try:
        if governed.startswith("closed/") and os.access(closed, os.R_OK):
            pytest.skip("this user reads every folder")
        assert main(["check", "--task", "close the file handle in the parser", "--decision", "floor"]) == 0
        # The paths after it are still looked at.
        assert drift._governed_paths_exist([governed, "a"], str(repo))
        assert not drift._governed_paths_exist([governed], str(repo))
    finally:
        closed.chmod(0o755)
    line = next(x for x in capsys.readouterr().out.splitlines() if "[shut]" in x)
    assert "UNCHECKED" in line
