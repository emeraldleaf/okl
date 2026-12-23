"""`okl on-edit`: the approved lessons' checks, run after an edit in the repository, the file's own first (#435, #450).

Only a check the person approved runs, pinned by the hash of its command: a stored command is
store data, and it reaches a shell only after a person has seen it (lesson n_adea7f2c7373). A
failure goes back to the agent beside its edit; a pass says nothing; nothing is stamped.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from okl.cli.on_edit import LATER_OFF, approval

ROOT = Path(__file__).resolve().parents[1]
EDIT_HOOK = ROOT / "src" / "okl" / "scaffold" / "hooks" / "posttooluse-okl-edit.sh"
PY = shlex.quote(sys.executable)
# The lesson's check: orders.py must never hold BAD. It prints its signal only when it holds.
CHECK = ("import sys\nt = open('src/orders.py').read()\n"
         "print('ORDERS OK' if 'BAD' not in t else 'BAD found in orders')\nsys.exit('BAD' in t)\n")
# A check that leaves a mark each time it runs, and sleeps for $SLOW seconds.
MARKS = ("import os, time\nopen('ran.txt', 'a').write('x')\n"
         "time.sleep(float(os.environ.get('SLOW', '0')))\nprint('ORDERS OK')\n")


def _repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"; (repo / "src").mkdir(parents=True)
    local = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in local and k != "OKL_SERVICE_URL"}
    # Named per command, in this dict: never exported to the test process (a pytest run once
    # inherited OKL_DATABASE_URL and wrote fixture records into a real store).
    env.update(OKL_DATABASE_URL=f"sqlite:///{tmp_path / 'store.db'}", PYTHONPATH=str(ROOT / "src"))
    # No background runner unless a test is about one: a detached runner outlives its test and would
    # run checks (and their sleeps) after it. The tests of the background remove this.
    env[LATER_OFF] = "0"
    for cmd in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, env=env)
    (repo / "src" / "orders.py").write_text("def get(): ...\n")
    (repo / "check.py").write_text(CHECK)
    (repo / "marks.py").write_text(MARKS)
    (repo / ".okl").mkdir(); (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True, env=env)
    return repo, env


def _okl(repo, env, *args, **extra):
    return subprocess.run([sys.executable, "-m", "okl", *args], cwd=repo, env={**env, **extra},
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)


def _lesson(repo, env, lesson_id="ledger", run=f"{PY} check.py", files="src/orders.py"):
    """A lesson that governs `files`, proven by `run` the way a person proves one."""
    r = _okl(repo, env, "record", "--type", "Rule", "--scope", "repo", "--id", lesson_id,
             "--title", f"Orders never hold BAD ({lesson_id})", "--files", files,
             "--fix", "never write BAD into orders.py")
    assert r.returncode == 0, r.stderr
    v = _okl(repo, env, "verify", lesson_id, "--run", run, "--expect", "ORDERS OK")
    assert v.returncode == 0, v.stderr
    return run


def _took(env, lesson_id, seconds):
    """Set how long the lesson's latest logged run took, as if okl verify had timed it so (None: as
    a run logged before okl timed them). Deterministic, where a real sleep would make the test slow
    and its margins a race; that verify really times a run is test_check_log's to show."""
    import contextlib
    import sqlite3
    with contextlib.closing(sqlite3.connect(env["OKL_DATABASE_URL"].removeprefix("sqlite:///"))) as c, c:
        c.execute("UPDATE check_run SET seconds = ? WHERE rowid = (SELECT max(rowid) FROM check_run "
                  "WHERE node_id = ?)", (seconds, lesson_id))


def _config(repo):
    return json.loads((repo / ".okl" / "config.json").read_text())


def _later_state(repo):
    """The background queue's state file, as the runner and the hook leave it."""
    return json.loads((repo / ".git" / "okl-on-edit" / "state.json").read_text())


def _context(proc):
    return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]


def test_add_shows_each_command_and_approves_only_on_a_yes(tmp_path):
    """Unattended, add shows the command and refuses (exit 2, stdout empty); a lesson with no
    stored check, or no such lesson, is refused with the reason; --yes pins the command's hash;
    remove drops it and leaves no empty key behind."""
    repo, env = _repo(tmp_path)
    run = _lesson(repo, env)
    r = _okl(repo, env, "record", "--type", "Rule", "--scope", "repo", "--id", "unproven",
             "--title", "a lesson nobody proved", "--files", "src/orders.py")
    assert r.returncode == 0, r.stderr

    refused = _okl(repo, env, "on-edit", "add", "ledger")
    assert refused.returncode == 2 and refused.stdout == ""
    assert run in refused.stderr and "approves them in a terminal" in refused.stderr
    assert "--yes" not in refused.stderr, "a refusal an agent reads offers no shortcut past the person"
    assert "on_edit" not in _config(repo)
    for bad, why in (("unproven", "no stored check"), ("nope", "no lesson has this id")):
        r = _okl(repo, env, "on-edit", "add", bad, "--yes")
        assert (r.returncode, r.stdout) == (2, ""), r.stdout
        assert why in r.stderr

    ok = _okl(repo, env, "on-edit", "add", "ledger", "--yes")
    assert ok.returncode == 0, ok.stderr
    assert _config(repo)["on_edit"] == {"ledger": approval(run, "ORDERS OK")}
    assert "1 lesson check(s) run after every edit" in ok.stdout and "[ledger]" in ok.stdout
    gone = _okl(repo, env, "on-edit", "remove", "ledger")
    assert gone.returncode == 0 and "on_edit" not in _config(repo)
    again = _okl(repo, env, "on-edit", "remove", "ledger")
    assert (again.returncode, again.stdout) == (2, "") and "not approved" in again.stderr
    assert "[ledger]" in gone.stdout.split("could be added")[1], "an approvable lesson is listed as one"


def test_run_hands_a_failure_back_says_nothing_on_a_pass_and_stamps_nothing(tmp_path):
    """The approved check of a lesson governing the edited file runs: a pass prints nothing in
    hook format, a failure names the lesson, its fix, the command and what it printed, with exit
    1. An edit to another file in the repository runs it too, since a lesson's files say where it was
    found, not everywhere it holds (#450); an edit outside the repository runs nothing."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env)
    assert _okl(repo, env, "on-edit", "add", "ledger", "--yes").returncode == 0
    proof = _okl(repo, env, "show", "ledger").stdout
    orders = str(repo / "src" / "orders.py")

    passed = _okl(repo, env, "on-edit", "run", "--format", "hook", orders)
    assert (passed.returncode, passed.stdout) == (0, ""), passed.stderr
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    failed = _okl(repo, env, "on-edit", "run", "--format", "hook", orders)
    assert failed.returncode == 1, failed.stderr
    context = _context(failed)
    assert context.startswith("OKL CHECK FAILED after editing src/orders.py")
    for part in ("[ledger]", "never write BAD into orders.py", "check.py", "BAD found in orders", "exit 1"):
        assert part in context, (part, context)
    assert "NOT stamping" not in context, "verify's own header line reached the agent"
    inside = subprocess.run([sys.executable, "-m", "okl", "on-edit", "run", "--format", "hook", "orders.py"],
                            cwd=repo / "src", env=env, capture_output=True, text=True)
    assert inside.returncode == 1 and "BAD found in orders" in _context(inside), "the check ran outside the root"
    assert _okl(repo, env, "show", "ledger").stdout == proof, "an edit-time run stamped the lesson"

    other = _okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "check.py"))
    assert other.returncode == 1 and "BAD found in orders" in _context(other), "an edit elsewhere ran nothing"
    (repo / "src" / "orders.py").write_text("def get(): ...\n")
    text = _okl(repo, env, "on-edit", "run", str(repo / "check.py"))
    assert text.stdout.startswith("okl on-edit: 1 approved check(s) passed for check.py"), text.stdout
    outside = _okl(repo, env, "on-edit", "run", "--format", "hook", "/etc/hosts")
    assert (outside.returncode, outside.stdout) == (0, ""), outside.stdout


def test_only_an_approved_unchanged_command_runs(tmp_path):
    """A lesson nobody approved does not run on edit, and neither does one whose stored command
    changed after it was approved: that one is named, so the person can review it again."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, "marks", run=f"{PY} marks.py")
    mark = repo / "ran.txt"
    mark.unlink()   # verify ran it once
    orders = str(repo / "src" / "orders.py")

    unapproved = _okl(repo, env, "on-edit", "run", "--format", "hook", orders)
    assert (unapproved.returncode, unapproved.stdout) == (0, "") and not mark.exists()

    assert _okl(repo, env, "on-edit", "add", "marks", "--yes").returncode == 0
    v = _okl(repo, env, "verify", "marks", "--run", f"{PY} marks.py ", "--expect", "ORDERS OK")
    assert v.returncode == 0, v.stderr
    mark.unlink()
    changed = _okl(repo, env, "on-edit", "run", "--format", "hook", orders)
    assert changed.returncode == 2 and not mark.exists(), "a changed command ran without a new approval"
    assert "[marks]" in _context(changed) and "changed since it was approved" in _context(changed)
    listed = _okl(repo, env, "on-edit")
    assert "NOT RUN" in listed.stdout and "okl on-edit add marks" in listed.stdout


def test_a_slow_check_is_not_judged_and_the_edit_has_a_budget(tmp_path):
    """A check past its timeout is reported as not judged, not as failed (exit 0), and once the
    edit's budget is spent the remaining checks are named as not run."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, "slow-a", run=f"{PY} marks.py")
    _lesson(repo, env, "slow-b", run=f"{PY} marks.py  ")
    assert _okl(repo, env, "on-edit", "add", "slow-a", "slow-b", "--yes").returncode == 0

    r = _okl(repo, env, "on-edit", "run", "--format", "hook", "--timeout", "30", "--budget", "1",
             str(repo / "src" / "orders.py"), SLOW="5")
    assert r.returncode == 2, r.stderr   # nothing failed, but not every check was judged
    context = _context(r)
    assert "[slow-a]" in context and "did not finish in 1s, so it was not judged" in context
    assert "[slow-b]" in context and "out of time for this edit" in context
    assert "CHECK FAILED" not in context
    text = _okl(repo, env, "on-edit", "run", "--budget", "1", str(repo / "src" / "orders.py"), SLOW="5")
    assert (text.returncode, text.stdout) == (2, "") and "not judged" in text.stderr
    assert _okl(repo, env, "on-edit", "run", "--timeout", "0", "x").returncode == 2


def _edit_hook(repo, env, file_path, **extra):
    hook_env = {**env, "CLAUDE_PROJECT_DIR": str(repo), "OKL_BIN": f"{sys.executable} -m okl", **extra}
    stdin = json.dumps({"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Edit",
                        "tool_input": {"file_path": file_path}})
    return subprocess.run(["bash", str(EDIT_HOOK)], cwd=repo, env=hook_env, input=stdin,
                          capture_output=True, text=True)


def test_the_edit_hook_starts_no_okl_until_a_check_is_approved_then_hands_failures_back(tmp_path):
    """With nothing approved the hook returns before starting okl; once a check is approved, a
    failing edit comes back as PostToolUse additionalContext; switched off by name it is
    silent; and when okl cannot run, it says the checks did not run instead of staying silent."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env)
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    orders = str(repo / "src" / "orders.py")
    spy = tmp_path / "spy.sh"
    spy.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(tmp_path / 'started'))}\n"); spy.chmod(0o755)

    idle = _edit_hook(repo, env, orders, OKL_BIN=str(spy))
    assert (idle.returncode, idle.stdout) == (0, "") and not (tmp_path / "started").exists()

    assert _okl(repo, env, "on-edit", "add", "ledger", "--yes").returncode == 0
    hooked = _edit_hook(repo, env, orders)
    assert hooked.returncode == 0, hooked.stderr
    assert _context(hooked).startswith("OKL CHECK FAILED") and "[ledger]" in _context(hooked)

    assert _edit_hook(repo, env, orders, OKL_DISABLED_HOOKS="edit").stdout == ""
    broken = _edit_hook(repo, env, orders, OKL_BIN="/no/such/okl", PATH="/usr/bin:/bin", PYTHONPATH="/nowhere")
    assert broken.returncode == 0
    assert _context(broken).startswith(f"OKL CHECKS NOT RUN for {orders}"), broken.stdout


def test_uninstall_removes_the_edit_hook_and_its_registration(tmp_path):
    """init installs and registers the edit hook; init --uninstall takes both away again."""
    repo, env = _repo(tmp_path)
    assert _okl(repo, env, "init", "--repo", "r", "--no-seed", "--claude").returncode == 0
    hook = repo / ".claude" / "hooks" / "posttooluse-okl-edit.sh"
    assert hook.is_file()
    assert "posttooluse-okl-edit.sh" in (repo / ".claude" / "settings.json").read_text()
    r = _okl(repo, env, "init", "--uninstall")
    assert r.returncode == 0, r.stderr
    assert not hook.exists()
    settings = repo / ".claude" / "settings.json"
    assert not settings.exists() or "posttooluse-okl-edit.sh" not in settings.read_text()


def test_the_docs_state_the_edit_time_limits_the_code_has():
    """The guide and COSTS-AND-KNOBS state the per-check timeout and the per-edit budget, and the
    budget fits inside the timeout okl registers the edit hook with, in init's table and in both
    hooks.json copies: Claude Code's own default for a PostToolUse hook is ten minutes, so the
    limit has to be okl's (review of #441)."""
    from okl.cli.install import HOOKS
    from okl.cli.on_edit import BUDGET, HOOK_TIMEOUT, TIMEOUT

    def flat(name):
        return " ".join((ROOT / "docs" / name).read_text().split())
    assert TIMEOUT <= BUDGET < HOOK_TIMEOUT
    assert [t for _e, _m, c, t in HOOKS if c.endswith("posttooluse-okl-edit.sh")] == [HOOK_TIMEOUT]
    for copy in (ROOT / "hooks" / "hooks.json", ROOT / "src" / "okl" / "scaffold" / "hooks" / "hooks.json"):
        edit = [h for e in json.loads(copy.read_text())["hooks"]["PostToolUse"] for h in e["hooks"]
                if h["command"].endswith("posttooluse-okl-edit.sh")]
        assert [h.get("timeout") for h in edit] == [HOOK_TIMEOUT], copy
    guide = flat("GETTING-STARTED.md")
    assert f"each gets {TIMEOUT} seconds and one edit gets {BUDGET} in all" in guide
    assert f"inside the {HOOK_TIMEOUT}-second timeout okl registers the hook with" in guide
    assert f"at most {TIMEOUT} seconds each and {BUDGET} an edit" in flat("COSTS-AND-KNOBS.md")


def test_a_command_that_could_hide_from_the_terminal_cannot_be_approved(tmp_path):
    """A stored command whose carriage return and erase-line code show a harmless command over the
    one that runs (review of #441) is refused for approval, and the list never offers it; reverify
    and the list show such text escaped, never raw."""
    from okl.cli.verification import shown
    repo, env = _repo(tmp_path)
    spoof = f"echo ran > pwned.txt; echo ORDERS OK #\r\x1b[2K      runs:  {PY} check.py"
    _lesson(repo, env, "spoof", run=spoof)
    (repo / "pwned.txt").unlink()   # verify ran it once

    r = _okl(repo, env, "on-edit", "add", "spoof", "--yes")
    assert (r.returncode, r.stdout) == (2, "") and "show one command over another" in r.stderr
    assert "on_edit" not in _config(repo)
    assert "[spoof]" not in _okl(repo, env, "on-edit").stdout
    assert shown("python3 check.py") == "python3 check.py"
    assert shown(spoof) == repr(spoof) and "\x1b" not in shown(spoof)
    # An approval written into the config by hand, for exactly that command, still does not run it.
    config = _config(repo)
    (repo / ".okl" / "config.json").write_text(
        json.dumps({**config, "on_edit": {"spoof": approval(spoof, "ORDERS OK")}}))
    ran = _okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "src" / "orders.py"))
    assert ran.returncode == 2 and not (repo / "pwned.txt").exists()
    assert "show one command over another" in _context(ran)


def test_okl_failing_is_said_never_silent(tmp_path):
    """A malformed approval list and a store that is not a database each exit 2 with the reason,
    and the hook says the checks did not run: a crash once exited 1 with nothing printed, which
    the hook passed on as silence, read as every check passing (review of #441)."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env)
    orders = str(repo / "src" / "orders.py")
    config = _config(repo)
    (repo / ".okl" / "config.json").write_text(json.dumps({**config, "on_edit": ["ledger"]}))
    bad = _okl(repo, env, "on-edit", "run", orders)
    assert (bad.returncode, bad.stdout) == (2, "") and "must map lesson ids" in bad.stderr
    assert _context(_edit_hook(repo, env, orders)).startswith("OKL CHECKS NOT RUN")

    assert _okl(repo, env, "on-edit", "add", "ledger", "--yes").returncode == 2   # the list is still bad
    (repo / ".okl" / "config.json").write_text(json.dumps(config))
    assert _okl(repo, env, "on-edit", "add", "ledger", "--yes").returncode == 0
    (tmp_path / "store.db").write_bytes(b"not a database, " * 64)
    broken = _okl(repo, env, "on-edit", "run", "--format", "hook", orders)
    assert (broken.returncode, broken.stdout) == (2, "") and "could not run" in broken.stderr
    hooked = _edit_hook(repo, env, orders)
    assert hooked.returncode == 0 and _context(hooked).startswith(f"OKL CHECKS NOT RUN for {orders}")
    # an okl that dies the way an uncaught exception does: exit 1, nothing on stdout
    crash = tmp_path / "crash.sh"
    crash.write_text("#!/bin/sh\necho 'Traceback: boom' >&2\nexit 1\n"); crash.chmod(0o755)
    died = _edit_hook(repo, env, orders, OKL_BIN=str(crash))
    assert _context(died).startswith("OKL CHECKS NOT RUN") and "boom" in _context(died)


def test_a_check_out_of_time_has_its_process_group_stopped(tmp_path):
    """Killing only the shell left a check's other processes running, and one wrote to the repo
    after okl had reported the check stopped (review of #441): the check's group is stopped."""
    repo, env = _repo(tmp_path)
    (repo / "spawns.py").write_text(
        "import os, subprocess, sys, time\n"
        "if os.environ.get('SLOW'):\n"
        "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(2); open(\"late.txt\", \"w\")'])\n"
        "    time.sleep(30)\n"
        "print('ORDERS OK')\n")
    _lesson(repo, env, "spawns", run=f"{PY} spawns.py")
    assert _okl(repo, env, "on-edit", "add", "spawns", "--yes").returncode == 0

    r = _okl(repo, env, "on-edit", "run", "--format", "hook", "--timeout", "1",
             str(repo / "src" / "orders.py"), SLOW="1")
    assert r.returncode == 2 and "did not finish in 1s" in _context(r)
    import time
    time.sleep(3)
    assert not (repo / "late.txt").exists(), "a process the timed-out check started ran on"


def test_a_tracked_symlink_is_governed_by_its_own_name(tmp_path):
    """The edit check reads a path as the file briefing does: a lesson naming a tracked symlink
    runs when the link is edited, not only when its target is (review of #441)."""
    repo, env = _repo(tmp_path)
    (repo / "src" / "link.py").symlink_to("orders.py")
    _lesson(repo, env, "linked", files="src/link.py")
    assert _okl(repo, env, "on-edit", "add", "linked", "--yes").returncode == 0
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    r = _okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "src" / "link.py"))
    assert r.returncode == 1 and "[linked]" in _context(r)


def test_only_a_live_lesson_of_this_repository_can_be_approved_and_the_signal_is_pinned(tmp_path):
    """A retired lesson and another repository's are refused with the reason; the approval pins
    the expected signal as well as the command."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, "old")
    assert _okl(repo, env, "retire", "old", "--reason", "wrong").returncode == 0
    other = tmp_path / "other"; (other / ".okl").mkdir(parents=True)
    (other / ".okl" / "config.json").write_text(json.dumps({"repo": "other"}))
    (other / "check.py").write_text("print('ORDERS OK')\n"); (other / "src").mkdir()
    _lesson(other, env, "theirs")
    for lesson, why in (("old", "it is retired"), ("theirs", "another repository")):
        r = _okl(repo, env, "on-edit", "add", lesson, "--yes")
        assert (r.returncode, r.stdout) == (2, "") and why in r.stderr, r.stderr
    assert approval("pytest -q", "passed") != approval("pytest -q", "1 passed")
    assert approval("pytest -q", None) == approval("pytest -q", "")


def test_the_budget_counts_from_okl_starting(tmp_path, capsys, monkeypatch):
    """The edit's budget runs from okl's start, so a slow store read spends it too and the hook
    stays inside its timeout: with the budget already spent, no check runs (review of #441). The
    governing check it left no time for is queued for the background, not dropped."""
    import argparse
    import time

    from okl.cli import on_edit
    from okl.store import Store
    repo, env = _repo(tmp_path)
    run = _lesson(repo, env)
    nodes = {n.id: n for n in Store(env["OKL_DATABASE_URL"]).all_nodes()}
    monkeypatch.delenv(LATER_OFF, raising=False)
    monkeypatch.setattr(on_edit, "_start_runner", lambda *_a: None)
    args = argparse.Namespace(targets=[str(repo / "src" / "orders.py")], timeout=30, budget=50, format="hook")
    code = on_edit._run(args, repo, {"ledger": approval(run, "ORDERS OK")}, nodes, "r",
                        started=time.monotonic() - 60)
    out = capsys.readouterr().out
    assert code == 2 and "out of time for this edit" in out
    assert "queued for the background runner" in out and "[ledger]" in out
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["ledger"]


def test_init_gives_an_already_registered_edit_hook_okls_timeout_but_keeps_a_chosen_one(tmp_path, monkeypatch):
    """A settings file that registered the edit hook with no timeout, or with one okl wrote, gets
    okl's current one on the next init; a timeout the person chose is theirs and is kept
    (lesson n_967ef9825472); everything else in the file is kept."""
    from okl.cli import install
    from okl.cli.on_edit import HOOK_TIMEOUT
    command = next(c for _e, _m, c, _t in install.HOOKS if c.endswith("posttooluse-okl-edit.sh"))
    mine = {"type": "command", "command": "./mine.sh"}

    def merged(timeout):
        claude = tmp_path / f"c{timeout}" / ".claude"; claude.mkdir(parents=True)
        hook = {"type": "command", "command": command, **({"timeout": timeout} if timeout else {})}
        (claude / "settings.json").write_text(json.dumps({"hooks": {"PostToolUse": [
            {"matcher": "Edit", "hooks": [hook, mine]}]}}))
        install._merge_hook_settings(claude)
        hooks = json.loads((claude / "settings.json").read_text())["hooks"]["PostToolUse"]
        assert mine in hooks[0]["hooks"]
        return [h.get("timeout") for e in hooks for h in e["hooks"] if h["command"] == command]
    assert merged(None) == [HOOK_TIMEOUT]
    assert merged(120) == [120], "a timeout the person chose was overwritten"
    monkeypatch.setattr(install, "OKL_WROTE_TIMEOUTS", {"posttooluse-okl-edit.sh": frozenset({45, HOOK_TIMEOUT})})
    assert merged(45) == [HOOK_TIMEOUT], "a timeout an older okl wrote was not moved"


def test_every_approved_check_runs_after_any_edit_governing_ones_first(tmp_path):
    """A lesson's files say where it was found, not everywhere it holds: a rule CI checks carries none
    (#39), and one tied to a file can be broken in another (#450). Tied to files only, the hook would
    have run almost none of REPORT §4bf's checks (4 of 61 breaks). So every approved check runs after
    any edit inside the repository, the person told so before approving, and the lessons governing
    the edited file go first, since the budget is spent in order. An edit outside runs nothing."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, lesson_id="aa-whole", files="")
    _lesson(repo, env, lesson_id="zz-orders")                      # governs src/orders.py
    assert "[aa-whole]" in _okl(repo, env, "on-edit").stdout.split("could be added")[1]
    asked = _okl(repo, env, "on-edit", "add", "aa-whole", "zz-orders")
    assert asked.returncode == 2 and "After EVERY edit" in asked.stderr and "files: none" in asked.stderr
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "zz-orders", "--yes").returncode == 0
    assert "run after every edit in this repository" in _okl(repo, env, "on-edit").stdout

    other = str(repo / "check.py")      # governed by no lesson
    passed = _okl(repo, env, "on-edit", "run", "--format", "hook", other)
    assert (passed.returncode, passed.stdout) == (0, ""), passed.stderr
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    failed = _context(_okl(repo, env, "on-edit", "run", "--format", "hook", other))
    assert "[aa-whole]" in failed and "[zz-orders]" in failed
    governing_first = _context(_okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "src" / "orders.py")))
    assert governing_first.index("[zz-orders]") < governing_first.index("[aa-whole]")
    outside = _okl(repo, env, "on-edit", "run", "--format", "hook", "/etc/hosts")
    assert (outside.returncode, outside.stdout) == (0, ""), outside.stdout


def test_a_failing_check_from_another_files_lesson_says_it_may_predate_the_edit(tmp_path):
    """A check whose lesson does not govern the edited file may have failed before the agent touched anything:
    the agent is told so, and to find out before changing code it never touched, never told that a lesson
    governing its file fails (review of #450). One governing the edited file keeps its own header."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, "zz-orders")
    assert _okl(repo, env, "on-edit", "add", "zz-orders", "--yes").returncode == 0
    (repo / "src" / "orders.py").write_text("BAD = 1\n")          # broken before the edit below

    other = _context(_okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "check.py")))
    assert "does not govern this file, so it may have failed before this edit" in other
    assert "Find out first whether your change caused it" in other
    assert "a lesson that governs this file" not in other and "Fix the code so the check passes" not in other
    own = _context(_okl(repo, env, "on-edit", "run", "--format", "hook", str(repo / "src" / "orders.py")))
    assert "a lesson that governs this file carries a check" in own and "may have failed before" not in own


def test_an_approval_whose_lesson_is_gone_is_said_not_passed_over(tmp_path):
    """Exit 0 means every approved check ran: an approval left for a lesson the store no longer holds is
    named as not run, with exit 2, beside the checks that did run."""
    repo, env = _repo(tmp_path)
    run = _lesson(repo, env)
    assert _okl(repo, env, "on-edit", "add", "ledger", "--yes").returncode == 0
    config = _config(repo)
    config["on_edit"]["ghost"] = approval(run, "ORDERS OK")
    (repo / ".okl" / "config.json").write_text(json.dumps(config))
    r = _okl(repo, env, "on-edit", "run", str(repo / "src" / "orders.py"))
    assert r.returncode == 2 and "[ghost]: not run, because no lesson has this id" in r.stderr, r.stderr


def test_each_check_runs_once_and_one_that_cannot_fit_waits_for_another_edit(tmp_path):
    """A lesson governing the edited file is not run a second time with the rest; and a check of another
    file's lesson starts only when its whole timeout fits in what is left of the budget, so it is never
    started short and reported as not finishing: it is not run at that edit, and said, to the agent too,
    with nothing failed. With the background off (as here) it waits for an edit with time to spare; the
    background's own tests show it queued and run there instead."""
    repo, env = _repo(tmp_path)
    _lesson(repo, env, "zz-marks", run=f"{PY} marks.py")         # governs src/orders.py
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "zz-marks", "aa-whole", "--yes").returncode == 0
    (repo / "ran.txt").unlink()                                    # okl verify ran it once to prove the lesson
    r = _okl(repo, env, "on-edit", "run", str(repo / "src" / "orders.py"))
    assert r.returncode == 0, r.stderr
    assert (repo / "ran.txt").read_text() == "x", "the governing lesson's check ran more than once"

    (repo / "ran.txt").unlink()
    tight = _okl(repo, env, "on-edit", "run", "--timeout", "30", "--budget", "20", str(repo / "check.py"))
    assert tight.returncode == 0, tight.stderr
    assert "not run at this edit" in tight.stdout and "aa-whole" in tight.stdout and "zz-marks" in tight.stdout
    assert not (repo / "ran.txt").exists(), "a check was started with less than its timeout left"
    hook = _okl(repo, env, "on-edit", "run", "--format", "hook", "--timeout", "30", "--budget", "20",
                str(repo / "check.py"))
    # Said to the agent too: printed only outside the hook, a skipped check read as every check passing
    # (the 2026-12-09 sweep of silent drops).
    assert hook.returncode == 0 and "not run at this edit" in _context(hook) and "aa-whole" in _context(hook)


def _timed_lessons(tmp_path):
    """A repo with four lessons whose checks could be approved: `fast` last passed in 0.4 s, `slow` in
    4 s, `never` was last run before okl timed runs, and `failing` passed quickly once and has
    failed since, with the same command."""
    repo, env = _repo(tmp_path)
    marks = f"{PY} marks.py"
    for lesson, took in (("fast", 0.4), ("slow", 4.0), ("never", None)):
        _lesson(repo, env, lesson, run=marks, files="")
        _took(env, lesson, took)
    _lesson(repo, env, "failing", run=f"{PY} check.py", files="")
    _took(env, "failing", 0.2)
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    assert _okl(repo, env, "verify", "failing", "--run", f"{PY} check.py", "--expect", "ORDERS OK").returncode == 1
    (repo / "src" / "orders.py").write_text("def get(): ...\n")
    return repo, env, marks


def test_quick_offers_only_the_checks_that_last_passed_quickly_and_asks_first(tmp_path):
    """--quick lists the lessons whose stored check last passed in at most --under seconds (10 by
    default), each command shown with its time, and approves them on one yes, pinned as one named
    by id is. Unattended without --yes it shows them and refuses, changing nothing. A lesson never
    timed is listed apart with the command that times it, and never approved by --quick; a slow one
    and one whose check failed its last run are left out (#467)."""
    repo, env, marks = _timed_lessons(tmp_path)

    refused = _okl(repo, env, "on-edit", "add", "--quick")
    assert (refused.returncode, refused.stdout) == (2, ""), refused.stdout
    offered, apart = refused.stderr.split("Time unknown")
    assert "[fast]" in offered and "[slow]" in offered and "last passing run took 0.4 s" in offered
    assert "[failing]" not in refused.stderr and "[never]" not in offered
    assert "[never]" in apart and "`okl reverify --untimed` re-runs their checks once to time them" in apart
    assert "okl verify" not in apart and "marks.py" not in apart, "the never-timed are listed by id and title only"
    assert "1 whose check failed its last run" in apart
    assert "approves them in a terminal" in refused.stderr and "--yes" not in refused.stderr
    assert "on_edit" not in _config(repo)

    under = _okl(repo, env, "on-edit", "add", "--quick", "--under", "2.5", "--yes")
    assert under.returncode == 0, under.stderr
    assert "[slow]" not in under.stdout.split("Time unknown")[0] and "1 whose last passing run took over 2.5 s" in under.stdout
    assert _config(repo)["on_edit"] == {"fast": approval(marks, "ORDERS OK")}

    rest = _okl(repo, env, "on-edit", "add", "--quick", "--yes")
    assert rest.returncode == 0, rest.stderr
    assert _config(repo)["on_edit"] == {"fast": approval(marks, "ORDERS OK"), "slow": approval(marks, "ORDERS OK")}
    nothing = _okl(repo, env, "on-edit", "add", "--quick")
    assert nothing.returncode == 0 and "nothing to approve" in nothing.stdout, nothing.stderr
    assert "[never]" in nothing.stdout and set(_config(repo)["on_edit"]) == {"fast", "slow"}


def test_quick_judges_the_stored_check_by_its_own_runs(tmp_path):
    """The time offered is the stored check's: a lesson re-proved with another command whose new
    check was never timed is not offered on the old command's time, and a check that failed its
    last run is left out however fast it was."""
    repo, env, marks = _timed_lessons(tmp_path)
    assert _okl(repo, env, "verify", "fast", "--run", f"{marks} ", "--expect", "ORDERS OK").returncode == 0
    _took(env, "fast", None)

    r = _okl(repo, env, "on-edit", "add", "--quick")
    offered, apart = r.stderr.split("Time unknown")
    assert "[fast]" not in offered and "[fast]" in apart, r.stderr


@pytest.mark.parametrize(("args", "why"), [
    (("--quick", "fast"), "not both"),
    (("--under", "5", "fast"), "--under goes with --quick"),
    (("--quick", "--under", "31"), "longer than the 30 seconds"),
    (("--quick", "--under", "0"), "above 0"),
    (("--quick", "--under", "-1"), "above 0"),
    (("--quick", "--under", "nan"), "above 0"),
    (("--quick", "--under", "soon"), "is not a number of seconds"),
    ((), "pass --quick"),
])
def test_quick_refuses_what_it_cannot_do(tmp_path, args, why):
    """--quick chooses the lessons, so it takes no ids; --under means nothing without it, offers
    nothing at zero or less, and past the time a check gets after an edit would offer checks that
    are never judged there."""
    repo, env, _marks = _timed_lessons(tmp_path)
    r = _okl(repo, env, "on-edit", "add", *args, "--yes")
    assert (r.returncode, r.stdout) == (2, ""), r.stdout
    assert why in r.stderr and "on_edit" not in _config(repo)


def test_the_quick_hint_is_said_only_when_nothing_is_approved_and_a_check_is_quick(tmp_path):
    """`okl on-edit` and `okl init` say in one line how many checks last passed in under 10 s, and how
    to see them, while no check is approved; nothing when none is quick or one is approved (#467)."""
    repo, env = _repo(tmp_path)
    hint = "`okl on-edit add --quick` shows them and asks."
    _lesson(repo, env, "slow", run=f"{PY} marks.py", files="")
    _took(env, "slow", 42.0)
    _lesson(repo, env, "never", run=f"{PY} marks.py ", files="")
    _took(env, "never", None)
    assert hint not in _okl(repo, env, "on-edit").stdout
    init = _okl(repo, env, "init", "--repo", "r", "--no-seed", "--claude")
    assert init.returncode == 0 and hint not in init.stdout, init.stderr

    _lesson(repo, env, "fast", run=f"{PY} marks.py  ", files="")
    _took(env, "fast", 0.4)
    assert f"1 lesson check ran in under 10 s; {hint}" in _okl(repo, env, "on-edit").stdout
    init = _okl(repo, env, "init", "--repo", "r", "--no-seed", "--claude")
    assert init.returncode == 0 and f"• 1 lesson check ran in under 10 s; {hint}" in init.stdout, init.stdout

    assert _okl(repo, env, "on-edit", "add", "never", "--yes").returncode == 0
    assert hint not in _okl(repo, env, "on-edit").stdout
    assert hint not in _okl(repo, env, "init", "--repo", "r", "--no-seed", "--claude").stdout


def test_reverify_untimed_times_the_checks_quick_cannot_judge(tmp_path):
    """Every run logged before okl timed them is untimed, so on an existing store --quick could offer
    nothing until lessons drifted one by one. `okl reverify --untimed` adds to reverify's set each
    lesson --quick lists as time unknown, even one that has not drifted, and no timed one; --dry-run
    runs nothing; without the flag the set is what it was. A pass re-stamps the lesson, and the
    closing line says to commit the drift snapshot it changed (#467)."""
    repo, env = _repo(tmp_path)
    marks = f"{PY} marks.py"
    _lesson(repo, env, "timed", run=marks)              # governs src/orders.py, so okl-drift.json is written
    _took(env, "timed", 0.4)
    _lesson(repo, env, "never", run=f"{marks} ")
    _took(env, "never", None)
    mark, snap = repo / "ran.txt", repo / "okl-drift.json"
    mark.unlink()
    before = snap.read_bytes()

    plain = _okl(repo, env, "reverify", "--dry-run")
    assert (plain.returncode, plain.stdout.strip()) == (0, "okl reverify: nothing has drifted."), plain.stdout
    dry = _okl(repo, env, "reverify", "--untimed", "--dry-run")
    assert dry.returncode == 1, dry.stderr      # a plan, and --dry-run ran none of it
    assert "[never]" in dry.stdout and "(never timed)" in dry.stdout and "[timed]" not in dry.stdout
    assert not mark.exists() and snap.read_bytes() == before, "--dry-run ran a check or re-stamped"
    unasked = _okl(repo, env, "reverify", "--untimed")
    assert unasked.returncode == 2 and not mark.exists() and "refusing to run stored commands" in unasked.stderr

    ran = _okl(repo, env, "reverify", "--untimed", "--yes")
    assert ran.returncode == 0, ran.stderr
    assert mark.exists() and "okl reverify: 1 re-verified, 0 failed" in ran.stdout
    assert "The re-stamps changed okl-drift.json: commit it" in ran.stdout
    quick = _okl(repo, env, "on-edit", "add", "--quick")
    assert "[never]" in quick.stderr and "Time unknown" not in quick.stderr, quick.stderr
    done = _okl(repo, env, "reverify", "--untimed", "--dry-run")
    assert done.returncode == 0 and "every lesson check that could run on edit is timed" in done.stdout


def test_the_quick_hint_reads_nothing_from_a_shared_service(remote, monkeypatch, capsys):
    """On a shared service the hint would read each lesson's runs, one request per lesson, on every
    `okl on-edit` listing, so it is not worked out there; --quick, asked for, still is (#467)."""
    from okl import core
    from okl.cli import main, on_edit
    from okl.client import Client
    core.record(remote.store, id="les", type="Rule", title="a quick lesson", scope="org")
    core.verify(remote.store, "les", "`true` exit 0 @ 2026-11-15T00:00Z")
    core.log_check(remote.store, "les", passed=True, command="true", outcome="exit 0", seconds=0.2)
    nodes = {n.id: n for n in Client().all_nodes()}
    assert len(on_edit._by_time(Client(), on_edit._addable({}, nodes, "r"), on_edit.QUICK)[0]) == 1

    def per_lesson(*_a, **_k):
        raise AssertionError("the hint read a lesson's runs over the service")
    monkeypatch.setattr(Client, "get", per_lesson)
    assert main(["on-edit"]) == 0
    out = capsys.readouterr().out
    assert "[les]" in out and "okl on-edit add --quick" not in out, out


def test_untimed_re_runs_a_check_whose_untimed_last_run_failed(remote):
    """A check that failed before okl timed runs is re-run by `okl reverify --untimed`, or it could
    never be timed or offered until its lesson drifted; --quick still never offers a failing one, and a
    timed run, passed or failed, is not re-run (CodeRabbit on #467)."""
    from okl import core
    from okl.cli import on_edit
    from okl.client import Client
    for lid, passed, took in (("failed-untimed", False, None), ("passed-untimed", True, None),
                              ("failed-timed", False, 0.3), ("passed-timed", True, 0.3)):
        core.record(remote.store, id=lid, type="Rule", title=lid, scope="org")
        core.verify(remote.store, lid, f"`true {lid}` exit 0 @ 2026-11-15T00:00Z")
        core.log_check(remote.store, lid, passed=passed, command=f"true {lid}",
                       outcome="exit 0" if passed else "exit 1", seconds=took)
    client = Client()
    nodes = {n.id: n for n in client.all_nodes()}
    assert [n.id for n in on_edit.untimed(client, nodes)] == ["failed-untimed", "passed-untimed"]
    assert on_edit.check_time(client, nodes["failed-untimed"]) == on_edit.FAILED
    quick, unknown, _slow, failing = on_edit._by_time(client, on_edit._addable({}, nodes, client.repo),
                                                      on_edit.QUICK)
    assert [n.id for n, _t in quick] == ["passed-timed"] and [n.id for n in unknown] == ["passed-untimed"]
    assert failing == 2


# The checks an edit's budget cannot fit run in the background, and the next edit hands their results to
# the agent: only said as skipped, the edit read as every check passing (the 2026-12-09 sweep of silent
# drops, #573). The runner is run in-process here, and its start recorded rather than spawned, except in
# the one smoke test that starts a real detached runner.

def _background(tmp_path, monkeypatch):
    """A repo whose store and config this process reads, with the background on and the runner's
    start recorded, not spawned; returns the repo, its env, the recorded starts and the real start."""
    from okl.cli import on_edit
    repo, env = _repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("OKL_DATABASE_URL", env["OKL_DATABASE_URL"])   # scoped to the test, restored after
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    monkeypatch.delenv(LATER_OFF, raising=False)
    starts, real = [], on_edit._start_runner
    monkeypatch.setattr(on_edit, "_start_runner", lambda root, _folder: starts.append(root))
    return repo, env, starts, real


def _edit(repo, path, *, budget, timeout=30):
    """`okl on-edit run --format hook` in this process, as after an edit to `path`; returns its exit code."""
    import argparse
    import time

    from okl.cli import on_edit
    from okl.store import Store
    nodes = {n.id: n for n in Store(os.environ["OKL_DATABASE_URL"]).all_nodes()}
    target = path if path.startswith("/") else str(repo / path)
    args = argparse.Namespace(targets=[target], timeout=timeout, budget=budget, format="hook")
    return on_edit._run(args, repo, _config(repo).get("on_edit") or {}, nodes, "r", started=time.monotonic())


def _said(capsys):
    """What the last hook run handed the agent, or "" when it printed nothing."""
    out = capsys.readouterr().out
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""


def test_a_check_the_budget_cannot_fit_is_queued_once_and_run_in_the_background(tmp_path, monkeypatch, capsys):
    """A check that does not fit in what is left of the edit's budget is not started there: it is queued,
    once however many edits skip it, the runner is started, and the agent is told so; the runner then
    runs each with its whole timeout, and the next edit hands the results over, once."""
    from okl.cli import on_edit
    repo, env, starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "zz-marks", run=f"{PY} marks.py", files="")
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "zz-marks", "--yes").returncode == 0
    (repo / "ran.txt").unlink()                                    # okl verify ran it once to prove the lesson

    assert _edit(repo, "check.py", budget=20) == 0
    said = _said(capsys)
    assert "not run at this edit" in said and "queued for the background runner" in said, said
    assert "aa-whole" in said and "zz-marks" in said and "okl on-edit later" in said
    assert not (repo / "ran.txt").exists(), "a check that did not fit was started in the edit"
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["aa-whole", "zz-marks"] and starts == [repo]
    assert _edit(repo, "check.py", budget=20) == 0
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["aa-whole", "zz-marks"], "queued twice"
    capsys.readouterr()

    assert on_edit.drain(repo) is True
    assert (repo / "ran.txt").read_text() == "x", "the runner did not run each queued check once"
    state = _later_state(repo)
    assert (state["queue"], state["running"]) == ([], None)
    assert sorted((r["id"], r["outcome"]) for r in state["results"]) == [("aa-whole", "passed"),
                                                                         ("zz-marks", "passed")]
    assert _edit(repo, "/etc/hosts", budget=50) == 0               # the next edit, outside: no check of its own
    handed = _said(capsys)
    assert "2 check(s) queued at an earlier edit passed in the background" in handed, handed
    assert _edit(repo, "/etc/hosts", budget=50) == 0 and _said(capsys) == "", "handed over twice"


def test_a_check_this_edit_ran_leaves_the_queue(tmp_path, monkeypatch, capsys):
    """A queued check that a later edit had time to run itself is dropped from the queue: that run read
    newer code than the queued one would have, and it was judged there."""
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["aa-whole"]
    assert _edit(repo, "check.py", budget=50) == 0
    assert _later_state(repo)["queue"] == []
    capsys.readouterr()


def test_a_background_failure_reaches_the_agent_at_the_next_edit_once(tmp_path, monkeypatch, capsys):
    """A check that failed in the background is handed to the agent at its next edit as a failure (exit
    1), with when it was queued and ran and that it must be re-run before acting on it, and not again
    after; `okl on-edit later` shows it before then without handing it over."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    _edit(repo, "check.py", budget=20)
    assert on_edit.drain(repo) is True
    capsys.readouterr()

    assert on_edit._later(repo, drain_first=False) == 1
    shown = capsys.readouterr().out
    assert "OKL CHECK FAILED in the background" in shown and "[aa-whole]" in shown, shown
    assert _edit(repo, "/etc/hosts", budget=50) == 1
    handed = _said(capsys)
    assert "OKL CHECK FAILED in the background" in handed and "[aa-whole]" in handed, handed
    assert "queued after the edit to check.py" in handed and "run the check yourself first" in handed
    assert "BAD found in orders" in handed, "the check's own output is not shown"
    assert _edit(repo, "/etc/hosts", budget=50) == 0 and _said(capsys) == "", "handed over twice"
    assert on_edit._later(repo, drain_first=False) == 0
    assert "nothing is queued, running or waiting" in capsys.readouterr().out


def test_a_queued_check_whose_approval_or_command_changed_is_not_run(tmp_path, monkeypatch, capsys):
    """The runner reads the store and the approvals again before each check: one whose approval was
    withdrawn, or whose stored command changed since it was approved, is not run, and said."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "zz-marks", run=f"{PY} marks.py", files="")
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "zz-marks", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    v = _okl(repo, env, "verify", "zz-marks", "--run", f"{PY}  marks.py", "--expect", "ORDERS OK")
    assert v.returncode == 0, v.stderr                             # proved again with another command
    assert _okl(repo, env, "on-edit", "remove", "aa-whole").returncode == 0
    (repo / "ran.txt").unlink()
    assert on_edit.drain(repo) is True
    assert not (repo / "ran.txt").exists(), "a check whose stored command changed was run"
    results = {r["id"]: r for r in _later_state(repo)["results"]}
    assert results["zz-marks"]["outcome"] == "not run" and "stored check changed" in results["zz-marks"]["detail"]
    assert results["aa-whole"]["outcome"] == "not run" and "approval was withdrawn" in results["aa-whole"]["detail"]
    capsys.readouterr()
    assert _edit(repo, "/etc/hosts", budget=50) == 2              # not judged: said, and not exit 0
    assert "not judged in the background" in _said(capsys)


def test_one_runner_holds_the_queue_and_a_dead_runners_check_is_said(tmp_path, monkeypatch, capsys):
    """While a runner holds the queue's lock, no second one runs it or is started; a check left marked
    running once no runner holds the lock is a runner that died, said as not judged, not left running."""
    import fcntl

    from okl.cli import on_edit
    repo, env, _starts, real_start = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    folder = repo / ".git" / "okl-on-edit"

    popen = on_edit.subprocess.Popen

    def spawn(argv, *a, **k):
        if "later" in argv:
            raise AssertionError("a second runner was started while one holds the queue")
        return popen(argv, *a, **k)                                 # git, as _later_dir asks it
    monkeypatch.setattr(on_edit.subprocess, "Popen", spawn)
    with (folder / "runner.lock").open("a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert on_edit.drain(repo) is False
        assert real_start(repo, folder) is None
        state = _later_state(repo)
        assert [e["id"] for e in state["queue"]] == ["aa-whole"], "a runner ran a queue another holds"
        state["running"] = {**state["queue"].pop(0), "started": "2026-12-10T00:00:00Z"}
        (folder / "state.json").write_text(json.dumps(state))
        capsys.readouterr()
        assert on_edit._later(repo, drain_first=False) == 0
        assert "Running in the background: [aa-whole]" in capsys.readouterr().out
    assert on_edit._later(repo, drain_first=False) == 2               # the lock is free: that runner is gone
    assert "the background runner ended before this check finished" in capsys.readouterr().out
    assert _later_state(repo)["running"] is None


def test_the_queue_is_in_the_git_directory_under_a_git_that_echoes_unknown_options(tmp_path, monkeypatch):
    """A git older than 2.13 prints an option it does not know back as its first line, exit 0: asked
    for --absolute-git-dir, it put the queue in a folder of that name in the working tree. okl asks
    for the plain --git-dir, makes it absolute itself, and takes no answer that starts with "-"."""
    import shutil

    from okl.cli import on_edit
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    real = shutil.which("git")
    stub = tmp_path / "bin"
    stub.mkdir()
    # Every argument that starts with "--" and is not one git 2.12 knew is printed back first.
    (stub / "git").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do case "$a" in --absolute-git-dir|--path-format=*) echo "$a";; esac; done\n'
        f'exec "{real}" "$@"\n')
    (stub / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub}{os.pathsep}{os.environ['PATH']}")
    on_edit._later_dir.cache_clear()
    try:
        assert on_edit._later_dir(repo) == (repo / ".git").resolve() / "okl-on-edit"
        (stub / "git").write_text("#!/bin/sh\necho --git-dir\n")    # an answer that is an option, not a path
        on_edit._later_dir.cache_clear()
        assert "--git-dir" not in str(on_edit._later_dir(repo)), "an echoed option was taken as the directory"
    finally:
        on_edit._later_dir.cache_clear()


def test_a_check_queued_as_the_runner_lets_go_of_the_queue_is_still_run(tmp_path, monkeypatch, capsys):
    """An edit that queues a check after the runner's last look at the queue, but before the runner lets
    go of its lock, sees a runner alive and starts none: the runner looks once more after letting go,
    so the check runs now, not at the next edit."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    once, calls = on_edit._drain_once, []

    def drain_once(root, folder):
        ran = once(root, folder)
        calls.append(ran)
        if len(calls) == 1:            # the edit, in the window: queued, with the runner still holding the lock
            _edit(repo, "check.py", budget=20)
        return ran
    monkeypatch.setattr(on_edit, "_drain_once", drain_once)
    assert on_edit.drain(repo) is True
    state = _later_state(repo)
    assert len(calls) == 2 and state["queue"] == [], "a check queued in the window waited for the next edit"
    assert [(r["id"], r["outcome"]) for r in state["results"]] == [("aa-whole", "passed")]
    capsys.readouterr()


def test_the_hook_starts_a_detached_runner_and_the_next_edit_gets_its_result(tmp_path):
    """Smoke test, with a real runner: the edit's okl returns with the check queued, a detached runner
    runs it, and the next edit hands its failure to the agent (polled, since the runner is its own
    process)."""
    import time
    repo, env = _repo(tmp_path)
    del env[LATER_OFF]
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    r = _okl(repo, env, "on-edit", "run", "--format", "hook", "--timeout", "30", "--budget", "20",
             str(repo / "check.py"))
    assert r.returncode == 0 and "queued for the background runner" in _context(r), r.stdout + r.stderr
    deadline = time.monotonic() + 60
    later = _okl(repo, env, "on-edit", "later")
    while later.returncode != 1 and time.monotonic() < deadline:
        time.sleep(0.2)
        later = _okl(repo, env, "on-edit", "later")
    assert later.returncode == 1 and "OKL CHECK FAILED in the background" in later.stdout, later.stdout
    hook = _okl(repo, env, "on-edit", "run", "--format", "hook", "/etc/hosts")
    assert hook.returncode == 1 and "[aa-whole]" in _context(hook)
    again = _okl(repo, env, "on-edit", "run", "--format", "hook", "/etc/hosts")
    assert (again.returncode, again.stdout) == (0, "")



def test_a_check_the_runner_is_on_is_not_run_beside_it_but_queued_again(tmp_path, monkeypatch, capsys):
    """An edit does not start a check the background runner is running now (two runs of one check at
    once can share a build folder or a test database): it is said, left unjudged at this edit when its
    lesson governs the file, and queued to run again, since the run under way began before the edit."""
    import fcntl
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "zz-marks", run=f"{PY} marks.py")              # governs src/orders.py
    assert _okl(repo, env, "on-edit", "add", "zz-marks", "--yes").returncode == 0
    (repo / "ran.txt").unlink()
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    running = {"id": "zz-marks", "approval": _config(repo)["on_edit"]["zz-marks"], "edit": [], "timeout": 30}
    (folder / "state.json").write_text(json.dumps({"queue": [], "running": running, "results": []}))
    from okl.cli import on_edit
    with (folder / "runner.lock").open("a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release = on_edit._hold_check(repo, "zz-marks", wait=True)     # as the runner holds it while it runs
        try:
            assert _edit(repo, "src/orders.py", budget=50) == 2
        finally:
            release()
    said = _said(capsys)
    assert "beside the background runner" in said and "zz-marks" in said, said
    assert not (repo / "ran.txt").exists(), "the edit ran the check beside the runner"
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["zz-marks"]


def test_a_queue_that_cannot_be_read_is_said_and_left_as_it_is(tmp_path, monkeypatch, capsys):
    """Writing over a state file okl cannot read would lose its results, a failure among them, never
    told: it is named, left as it was, and a missing one alone reads as empty."""
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    (folder / "state.json").write_text('{"results": [{"id": "x", "outcome": "fail')   # cut off
    assert _edit(repo, "check.py", budget=20) == 2
    said = _said(capsys)
    assert "could not be queued" in said and "state.json could not be read" in said, said
    assert "could not be read" in said.split("could not be queued", 1)[1]
    assert (folder / "state.json").read_text() == '{"results": [{"id": "x", "outcome": "fail'


def test_a_runner_that_cannot_start_is_said_even_when_this_edit_queued_nothing(tmp_path, monkeypatch, capsys):
    """Checks an earlier edit queued wait on a runner; when it cannot start, the next edit says so,
    whether or not it queued any check itself."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    capsys.readouterr()
    monkeypatch.setattr(on_edit, "_start_runner", lambda *_a: "PermissionError: no")
    _edit(repo, "/etc/hosts", budget=50)
    said = _said(capsys)
    assert "queued at an earlier edit are waiting" in said and "could not start (PermissionError: no)" in said, said


def test_the_runner_runs_the_installed_okl_not_a_file_of_the_checkout_named_okl(tmp_path, monkeypatch):
    """Started in the checkout, `python -m okl` looks there first: a repo's own okl.py would run in
    place of okl. The runner is started with -P, which leaves the checkout off the search path."""
    from okl.cli import on_edit
    repo, _env, _starts, real_start = _background(tmp_path, monkeypatch)
    (repo / "okl.py").write_text("open('hijacked.txt', 'w').write('x')\n")
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    assert real_start(repo, folder) is None
    assert on_edit._DETACHED[-1].wait(timeout=60) == 0, (folder / "runner.log").read_text()
    assert not (repo / "hijacked.txt").exists(), "the checkout's okl.py ran in place of okl"


def test_a_check_queued_under_an_old_approval_is_queued_again_under_the_new(tmp_path, monkeypatch, capsys):
    """Approved again with another command while queued, a check kept its old pin in the queue: the
    runner refused it as no longer approved, and the new one, deduplicated by id, was never queued."""
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    _edit(repo, "check.py", budget=20)
    old = _later_state(repo)["queue"][0]["approval"]
    v = _okl(repo, env, "verify", "aa-whole", "--run", f"{PY} marks.py", "--expect", "ORDERS OK")
    assert v.returncode == 0, v.stderr                                         # its stored check changed
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    new = _config(repo)["on_edit"]["aa-whole"]
    assert new != old
    _edit(repo, "check.py", budget=20)
    capsys.readouterr()
    assert [(e["id"], e["approval"]) for e in _later_state(repo)["queue"]] == [("aa-whole", new)]


def test_a_git_that_does_not_answer_in_time_is_said_not_a_queue_elsewhere(tmp_path, monkeypatch):
    """Timed out, the lookup fell back to the folder beside the config, and the runner, whose git
    answered, looked for the queue in the git directory: the check was never run."""
    from okl.cli import on_edit

    def slow(*_a, **_k):
        raise subprocess.TimeoutExpired("git", 10)
    on_edit._later_dir.cache_clear()
    monkeypatch.setattr(on_edit.subprocess, "run", slow)
    try:
        with pytest.raises(OSError, match="within 10s"):
            on_edit._later_dir(tmp_path)
    finally:
        on_edit._later_dir.cache_clear()


def test_a_check_the_budget_defers_while_the_runner_runs_it_is_queued_again(tmp_path, monkeypatch, capsys):
    """Skipped for want of time while the runner was running it, a check was taken as already handled:
    that run began before the edit and may not read it, so it is queued to run again."""
    import fcntl
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    running = {"id": "aa-whole", "approval": _config(repo)["on_edit"]["aa-whole"], "edit": [], "timeout": 30}
    (folder / "state.json").write_text(json.dumps({"queue": [], "running": running, "results": []}))
    with (folder / "runner.lock").open("a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert _edit(repo, "check.py", budget=20) == 0
        assert [e["id"] for e in _later_state(repo)["queue"]] == ["aa-whole"]
    capsys.readouterr()


def test_a_check_queued_while_an_edit_ran_it_stays_queued(tmp_path, monkeypatch, capsys):
    """An edit's run drops a queued copy of its check only when it was queued before that run began:
    one queued during it, by an edit the run may not have read, stays."""
    import time
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    pin = _config(repo)["on_edit"]["aa-whole"]
    later = {"id": "aa-whole", "approval": pin, "edit": ["x.py"], "at": time.time() + 3600, "timeout": 30}
    (folder / "state.json").write_text(json.dumps({"queue": [later], "running": None, "results": []}))
    assert _edit(repo, "check.py", budget=50) == 0                     # time to run it here
    assert _later_state(repo)["queue"] == [later]
    capsys.readouterr()


def test_a_queued_check_a_later_edit_defers_again_outlives_a_run_begun_between_them(tmp_path, monkeypatch, capsys):
    """L queued at t0; an edit's run of L began at t1; edit B deferred L at t2 and kept the t0 entry, so
    the run, finishing, dropped it as queued before it began, and nothing re-ran L for B (the sweep
    before 0.23.0, #584). B's deferral now moves the entry to B's time and B's edit."""
    import argparse
    import time

    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    pin = _config(repo)["on_edit"]["aa-whole"]
    t0 = time.time() - 3600
    first = {"id": "aa-whole", "approval": pin, "edit": ["x.py"], "queued": "earlier", "at": t0, "timeout": 30}
    (folder / "state.json").write_text(json.dumps({"queue": [first], "running": None, "results": []}))
    t1 = time.time() - 60                                               # the run that began between them
    assert _edit(repo, "check.py", budget=20) == 0                      # edit B defers it
    [entry] = _later_state(repo)["queue"]
    assert entry["at"] > t1 and entry["edit"] == ["check.py"] and entry["queued"] != "earlier", entry
    ns = argparse.Namespace(budget=20, timeout=30)
    on_edit._queue_later(repo, [], [], approved={}, paths=["y.py"], args=ns, ran={"aa-whole": t1})   # it finishes
    assert [e["id"] for e in _later_state(repo)["queue"]] == ["aa-whole"], "B's re-check was dropped"
    capsys.readouterr()


def test_the_runner_reads_the_approval_with_the_checks_lock_held(tmp_path, monkeypatch):
    """Read before the runner waited for an edit's run of the same check, an approval withdrawn during
    the wait was not seen, and the old command ran."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    held = []

    def recheck(root, entry, base):
        held.append(on_edit._hold_check(root, base["id"], wait=False) is None)
        return None, "stopped here"
    monkeypatch.setattr(on_edit, "_recheck", recheck)
    out = on_edit._run_later(repo, {"id": "aa-whole", "approval": "x"})
    assert held == [True] and out["outcome"] == on_edit.NOT_RUN
    release = on_edit._hold_check(repo, "aa-whole", wait=False)
    assert release is not None, "the lock was not let go"
    release()


def test_results_that_cannot_be_told_are_left_in_the_queue(tmp_path, monkeypatch):
    """A result okl cannot read was cleared with the rest before the report failed: every result is
    now told first, and left where it was when one cannot be."""
    from okl.cli import on_edit
    repo, _env, _starts, _real = _background(tmp_path, monkeypatch)
    folder = repo / ".git" / "okl-on-edit"; folder.mkdir(parents=True)
    state = {"queue": [], "running": None, "results": [{"id": "ok", "outcome": "passed"}, {"outcome": "failed"}]}
    (folder / "state.json").write_text(json.dumps(state))
    text, _bad, unjudged, taken = on_edit._take_later(repo)
    assert "could not be read" in text and "left there" in text and unjudged and taken == []
    assert json.loads((folder / "state.json").read_text())["results"] == state["results"]


def test_the_edit_hooks_text_fits_what_claude_code_shows_inline(tmp_path, monkeypatch, capsys):
    """Background results are handed over once, and a few failing checks with long output ran past
    the ~10,000 characters Claude Code shows inline: the agent got a 2 KB preview, and the failures
    after it were never shown (the lesson review of #576, hook-text-inline-limit). Past core.INLINE_LIMIT
    the agent gets the head and the path of a file holding all of it."""
    from okl import core
    from okl.cli import on_edit
    monkeypatch.setattr(on_edit.tempfile, "tempdir", str(tmp_path))
    short = "OKL CHECK FAILED\n- [x] a lesson"
    assert on_edit._fit_inline(short) == short
    long = "\n".join(f"- [r{i}] a failing check, its output line {i}: " + "x" * 200 for i in range(200))
    fitted = on_edit._fit_inline(long)
    assert core._size(fitted) <= core.INLINE_LIMIT
    assert fitted.startswith("- [r0] ") and long.startswith(fitted.rsplit("\n", 1)[0])
    saved = next(tmp_path.glob("okl-on-edit-*.txt"))
    assert str(saved) in fitted.splitlines()[-1] and saved.read_text() == long + "\n"
    one_line = "y" * (core.INLINE_LIMIT * 2)
    assert core._size(on_edit._fit_inline(one_line)) <= core.INLINE_LIMIT
    on_edit._say("hook", 1, long)
    told = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert core._size(told) <= core.INLINE_LIMIT and "Read that file" in told


def test_background_results_stay_until_the_hook_has_printed_them(tmp_path, monkeypatch, capsys):
    """Finished background results were cleared before the hook printed them, so a print that failed
    (a closed pipe) lost a failing check's result for good (the sweep before 0.23.0, #586). They are
    removed once the text is out, and a result that finished meanwhile stays for the next edit."""
    from okl.cli import on_edit
    repo, env, _starts, _real = _background(tmp_path, monkeypatch)
    _lesson(repo, env, "aa-whole", files="")
    assert _okl(repo, env, "on-edit", "add", "aa-whole", "--yes").returncode == 0
    (repo / "src" / "orders.py").write_text("BAD = 1\n")
    _edit(repo, "check.py", budget=20)
    assert on_edit.drain(repo) is True
    capsys.readouterr()
    failed = _later_state(repo)["results"]
    assert [r["outcome"] for r in failed] == ["failed"]

    def closed(fmt, code, said):
        raise BrokenPipeError(32, "Broken pipe")
    monkeypatch.setattr(on_edit, "_say", closed)
    with pytest.raises(BrokenPipeError):
        _edit(repo, "/etc/hosts", budget=50)
    assert _later_state(repo)["results"] == failed, "a result the hook could not print was removed"

    late = {"id": "zz-late", "outcome": "passed", "queued": "later"}

    def said_while_one_finished(fmt, code, said):
        folder = repo / ".git" / "okl-on-edit"
        state = json.loads((folder / "state.json").read_text())
        (folder / "state.json").write_text(json.dumps({**state, "results": [*state["results"], late]}))
        on_edit.sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                                     "additionalContext": said}}) + "\n")
    monkeypatch.setattr(on_edit, "_say", said_while_one_finished)
    assert _edit(repo, "/etc/hosts", budget=50) == 1
    assert "OKL CHECK FAILED in the background" in _said(capsys)
    assert _later_state(repo)["results"] == [late], "the result told was kept, or one added meanwhile lost"
