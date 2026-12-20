"""evals/sandbox.py: a model call or a check runs without the developer's setup (#446)."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
spec = importlib.util.spec_from_file_location("sandbox", ROOT / "evals" / "sandbox.py")
assert spec and spec.loader
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)


def test_a_child_inherits_no_session_okl_or_git_variable(monkeypatch, tmp_path):
    """The launching session's effort, okl's store and a hook's GIT_DIR all stay behind; what
    signs the CLI in stays."""
    kept = {"CLAUDE_CODE_OAUTH_TOKEN": "fake", "ANTHROPIC_API_KEY": "fake", "HOME": "/home/x",
            "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_USE_FOUNDRY": "1", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "1",
            "ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION": "us-east-1"}
    gone = {"CLAUDE_EFFORT": "xhigh", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s",
            "OKL_DATABASE_URL": "sqlite:///x", "OKL_DECISION": "tiered", "GIT_DIR": "/elsewhere",
            "GIT_INDEX_FILE": "/elsewhere/index", "MCP_CONNECTION_NONBLOCKING": "1", "ANTHROPIC_MODEL": "m",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "m", "ANTHROPIC_SMALL_FAST_MODEL": "m", "MAX_THINKING_TOKENS": "9",
            "CLAUDE_CODE_USE_POWERSHELL_TOOL": "1", "CLAUDE_CODE_USE_NATIVE_FILE_SEARCH": "1"}
    for k, v in {**gone, **kept}.items():
        monkeypatch.setenv(k, v)
    env = sb.clean_env(tree=tmp_path)
    assert not [k for k in gone if k in env]
    assert env["OKL_WARM"] == "0"   # a check that found no warm model would otherwise start one
    assert {k: env.get(k) for k in kept} == kept
    assert env["PYTHONPATH"] == str(tmp_path / "src") and env["OKL_BRIEFING_LOG"] == "0"
    assert env["PATH"].startswith(str(Path(sys.executable).parent))


def test_effort_is_pinned_before_the_tool_list():
    """--allowedTools takes the rest of the line, so --effort goes right after `claude -p`."""
    argv = ["claude", "-p", "--model", "opus", "--allowedTools", "Read", "Grep"]
    assert sb.with_effort(argv, "medium") == ["claude", "-p", "--effort", "medium", "--model", "opus",
                                               "--allowedTools", "Read", "Grep"]
    for bad in (["claude", "-p", "--effort", "low"], ["python3", "x.py"]):
        with pytest.raises(ValueError):
            sb.with_effort(bad, "medium")
    with pytest.raises(ValueError):
        sb.with_effort(argv, "extreme")


def test_a_model_call_refuses_to_run_inside_the_checkout():
    """§4ba–§4bc's calls ran in the checkout, where CLAUDE.md loads."""
    for inside in (ROOT, ROOT / "evals"):
        with pytest.raises(ValueError, match="inside the checkout"):
            sb.ask(["claude", "-p"], "x", model="opus", effort="low", timeout=1, cwd=inside)


def _envelope(models: list[str], **more: object) -> str:
    return json.dumps({"result": "ok", "modelUsage": {m: {} for m in models}, "total_cost_usd": 0.01,
                       "num_turns": 1, **more})


def test_a_reply_from_another_model_is_an_error(monkeypatch, tmp_path):
    """A usage limit, or an alias that moved, answers from a model the run did not register."""
    seen = {}

    def fake(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(cmd, 0, stdout=_envelope(["claude-haiku-5-5"]), stderr="")
    monkeypatch.setattr(sb.subprocess, "run", fake)
    monkeypatch.setenv("CLAUDE_EFFORT", "xhigh")   # set, so its absence below means something
    got = sb.ask(["claude", "-p", "--model", "opus"], "q", model="opus", effort="medium", timeout=5, cwd=tmp_path)
    assert got["error"] == "answered by ['claude-haiku-5-5'], not opus" and got["effort"] == "medium"
    assert seen["cwd"] == tmp_path and "CLAUDE_EFFORT" not in seen["env"] and seen["cmd"][2:4] == ["--effort", "medium"]


def test_a_good_reply_carries_its_models_and_effort(monkeypatch, tmp_path):
    """Background Haiku calls beside the registered model are normal; the row records them all."""
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=_envelope(["claude-haiku-5-5", "claude-opus-5-5"]), stderr=""))
    got = sb.ask(["claude", "-p"], "q", model="opus", effort="low", timeout=5, cwd=tmp_path)
    assert "error" not in got and got["result"] == "ok" and got["models"] == ["claude-haiku-5-5", "claude-opus-5-5"]
    assert (got["cost_usd"], got["turns"], got["effort"]) == (0.01, 1, "low")


def test_a_session_can_run_its_copys_code_and_leave_a_variable_unset(monkeypatch, tmp_path):
    """An agent that runs a copy's tests imports the copy's okl, and one whose task is what gets logged
    is not run with the logging turned off; by default neither changes."""
    seen = []
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: seen.append(kw["env"]) or subprocess.CompletedProcess(
        cmd, 0, stdout=_envelope(["claude-sonnet-5-5"]), stderr=""))
    sb.ask(["claude", "-p"], "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path)
    sb.ask(["claude", "-p"], "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path, tree=tmp_path,
           unset=("OKL_BRIEFING_LOG",))
    plain, copy = seen
    assert plain["OKL_BRIEFING_LOG"] == "0" and plain.get("PYTHONPATH") != str(tmp_path / "src")
    assert "OKL_BRIEFING_LOG" not in copy and copy["PYTHONPATH"] == str(tmp_path / "src") and copy["OKL_WARM"] == "0"
    with pytest.raises(ValueError, match="inside the checkout"):
        sb.ask(["claude", "-p"], "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path, tree=sb.REPO)


def test_a_timeout_an_unreadable_reply_and_an_error_reply_are_errors(monkeypatch, tmp_path):
    """None of them is an answer, and none is silent."""
    def timeout(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 5)
    monkeypatch.setattr(sb.subprocess, "run", timeout)
    assert sb.ask(["claude", "-p"], "q", model="opus", effort="low", timeout=5, cwd=tmp_path)["error"] == "timed out after 5s"
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom"))
    assert sb.ask(["claude", "-p"], "q", model="opus", effort="low", timeout=5, cwd=tmp_path)["error"] == "boom"
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=_envelope(["claude-opus-5-5"], is_error=True, result="limit reached"), stderr=""))
    assert sb.ask(["claude", "-p"], "q", model="opus", effort="low", timeout=5, cwd=tmp_path)["error"] == "limit reached"


def test_an_empty_room_is_outside_the_checkout_and_empty():
    """Where a call that needs no files runs."""
    with sb.empty_room() as room:
        assert room.is_dir() and not any(room.iterdir()) and not sb.inside_repo(room)
    assert not room.exists()


def test_a_store_copy_carries_what_the_log_holds(tmp_path):
    """okl's store runs in WAL mode; a writer that has not checkpointed holds its rows in the log,
    and copying the file alone dropped them (#446)."""
    import sqlite3
    db = tmp_path / "okl.db"
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE t (x)")
    writer.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(50)])
    writer.commit()
    assert (tmp_path / "okl.db-wal").stat().st_size > 0   # the rows are in the log, not the file
    copy = tmp_path / "copy.db"
    sb.copy_sqlite(db, copy)
    with contextlib.closing(sqlite3.connect(copy)) as c:
        assert c.execute("SELECT count(*) FROM t").fetchone() == (50,)
    writer.close()


def test_a_store_copy_survives_a_question_mark_in_its_path(tmp_path):
    """The old URI was built by string: a "?" in a folder name cut the path and created a stray file."""
    import sqlite3
    folder = tmp_path / "we?ird"
    folder.mkdir()
    db = folder / "okl.db"
    with contextlib.closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1)")
        c.commit()
    sb.copy_sqlite(db, tmp_path / "copy.db")
    with contextlib.closing(sqlite3.connect(tmp_path / "copy.db")) as c:
        assert c.execute("SELECT count(*) FROM t").fetchone() == (1,)
    assert not (tmp_path / "we").exists()


def test_the_settings_effort_is_read_for_the_receipt(monkeypatch, tmp_path):
    """A call without --restricted reads the user's settings file; the receipt says what it set."""
    import json
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert sb.settings_effort() is None
    (tmp_path / "settings.json").write_text(json.dumps({"effortLevel": "xhigh", "modelSettings": {
        "claude-opus-5": {"effortLevel": "high"}, "claude-sonnet-5-5": {"theme": "x"}}}))
    assert sb.settings_effort() == {"effortLevel": "xhigh", "modelSettings": {"claude-opus-5": "high"}}


def test_a_worktree_of_the_repository_counts_as_inside_it(monkeypatch, tmp_path):
    """A worktree under the temp folder is outside the checkout's path, yet a session there reads this
    repository's git status (review on #451)."""
    repo, wt = tmp_path / "repo", tmp_path / "elsewhere" / "wt"
    ident = ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "a"], check=True)
    subprocess.run(["git", "-C", str(repo), *ident, "commit", "-qm", "c", "--no-verify"], check=True)
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    monkeypatch.setattr(sb, "REPO", repo)
    assert sb.inside_repo(wt) and sb.inside_repo(repo)
    assert not sb.inside_repo(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="git status"):
        sb.ask(["claude", "-p"], "x", model="opus", effort="low", timeout=1, cwd=wt)


def test_a_reply_says_how_much_each_model_wrote(monkeypatch, tmp_path):
    """`models` names every model a call used; the output tokens say which of them wrote the answer, so a
    caller can refuse one a background model wrote."""
    usage = {"claude-haiku-5-5": {"outputTokens": 14, "inputTokens": 900, "costUSD": 0.01},
             "claude-fable-5-1": {"outputTokens": 480, "costUSD": 0.29}, "claude-odd": "not a dict"}
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=json.dumps({"result": "ok", "modelUsage": usage, "total_cost_usd": 0.3}), stderr=""))
    got = sb.ask(["claude", "-p"], "q", model="fable", effort="medium", timeout=5, cwd=tmp_path)
    assert got["output_tokens"] == {"claude-haiku-5-5": 14, "claude-fable-5-1": 480} and "error" not in got
    assert got["models"] == ["claude-fable-5-1", "claude-haiku-5-5", "claude-odd"]
    assert got["model_usd"] == {"claude-haiku-5-5": 0.01, "claude-fable-5-1": 0.29}      # what each model cost



def test_a_reply_says_what_each_model_read_and_the_context_it_had(monkeypatch, tmp_path):
    """whole_input's room is set by the context claude -p reported once (2026-12-20), so each call says the context
    its own model had and the tokens its prompt took, cached or not (lesson check-room-set-by-context). The keys are
    those of claude's own report in that measurement."""
    usage = {"claude-sonnet-5-5": {"inputTokens": 2, "cacheReadInputTokens": 649, "cacheCreationInputTokens": 1410,
                                   "outputTokens": 4, "costUSD": 0.006, "contextWindow": 1_000_000,
                                   "maxOutputTokens": 128_000},
             "claude-haiku-5-5": {"inputTokens": 300, "outputTokens": 9, "costUSD": 0.0001}}
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=json.dumps({"result": "OK", "modelUsage": usage, "total_cost_usd": 0.006}), stderr=""))
    got = sb.ask(["claude", "-p"], "q", model="sonnet", effort="medium", timeout=5, cwd=tmp_path)
    assert got["input_tokens"] == {"claude-sonnet-5-5": 2061, "claude-haiku-5-5": 300} and "error" not in got
    assert got["context_window"] == {"claude-sonnet-5-5": 1_000_000, "claude-haiku-5-5": None}


def test_a_call_keeps_no_session_on_disk_unless_a_script_reads_it_back(monkeypatch, tmp_path):
    """claude -p saves each session's transcript, its prompt included, under ~/.claude/projects; the eval calls had
    left 1,596 folders there by 2026-12-20. The flag goes after the effort, before any flag that takes the rest of
    the line, and is never doubled."""
    seen = []
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(
        cmd, 0, stdout=_envelope(["claude-sonnet-5-5"]), stderr=""))
    argv = ["claude", "-p", "--model", "sonnet", "--allowedTools", "Read", "Bash"]
    sb.ask(argv, "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path)
    sb.ask(argv, "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path, keep_session=True)
    sb.ask([*argv[:2], sb.SESSION_OFF, *argv[2:]], "q", model="sonnet", effort="low", timeout=5, cwd=tmp_path)
    off, kept, given = seen
    assert off[:5] == ["claude", "-p", "--effort", "low", sb.SESSION_OFF] and off[-3:] == argv[-3:]
    assert sb.SESSION_OFF not in kept and given.count(sb.SESSION_OFF) == 1


# Each eval script that reads saved sessions back from ~/.claude/projects, and the harnesses whose sessions it reads.
# A harness among them that calls sandbox.ask must keep its sessions, or the reader finds nothing.
SESSION_READERS = {
    "review_graded_diagnose": ("review_graded",),
    "replay_turn_look": ("replay_turn_look",),
    "harness_transcripts": ("drift_mutate", "rule_mutate"),
    "e2e_read_briefing": ("e2e_read_briefing",),
}


def test_a_harness_whose_sessions_are_read_back_keeps_them():
    """A script that reads ~/.claude/projects names the harness it reads, and that harness keeps its sessions: with
    sandbox.ask keeping none by default, a reader left out would find nothing and say so only as a zero. It reads the
    scripts git tracks, not the folder: an untracked scratch script would fail it here and never in CI (n_57cc4b427f05)."""
    evals = ROOT / "evals"
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--", "evals/*.py"],
                             capture_output=True, text=True, check=True).stdout.split()
    # A tracked script deleted on disk is skipped, as the folder's glob skipped it; the text read is the one about to
    # be committed, so an uncommitted removal of keep_session=True fails here before it reaches main.
    readers = {Path(p).stem for p in tracked if p.count("/") == 1 and (ROOT / p).exists()
               and re.search(r'Path\.home\(\)\s*/\s*"\.claude"\s*/\s*"projects"', (ROOT / p).read_text())}
    assert readers == set(SESSION_READERS)
    for harness in {h for hs in SESSION_READERS.values() for h in hs}:
        text = (evals / f"{harness}.py").read_text()
        assert not re.search(r"\b(?:sb|sandbox)\.ask\(", text) or "keep_session=True" in text, harness
