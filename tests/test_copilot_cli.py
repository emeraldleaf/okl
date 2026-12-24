"""okl's hooks and MCP tools under GitHub Copilot CLI (#583).

Copilot CLI runs the hooks okl registers in `.claude/settings.json`, but reads only part of what
Claude Code reads (evals/results/e2e-20261212-copilot-cli/): a top-level `additionalContext`, never
`hookSpecificOutput`; a JSON `{"decision": "block"}`, never exit 2. It names the file a Read or an
edit touched `path`, and hands a Stop hook's block reason to the agent as the next prompt. Copilot
code review calls only MCP tools marked `readOnlyHint` (GitHub's docs, docs.github.com/en/copilot/concepts/customizations/mcp,
read 2026-12-13; not run here).
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hook_output import blocked

from okl.cli import on_edit

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "src" / "okl" / "scaffold" / "hooks"


def both_keys(stdout: str) -> str:
    """The context a hook gave, after checking that both agents get the same text."""
    out = json.loads(stdout)
    nested = out["hookSpecificOutput"]["additionalContext"]
    assert out["additionalContext"] == nested, out
    return nested


def _repo(tmp_path: Path, config: dict | None = None) -> tuple[Path, dict[str, str]]:
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"; (repo / "src").mkdir(parents=True)
    local = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in local and not k.startswith("OKL_")}
    for cmd in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, env=env)
    (repo / "src" / "orders.py").write_text("def get(): ...\n")
    (repo / ".okl").mkdir()
    (repo / ".okl" / "config.json").write_text(json.dumps(config or {"repo": "r"}))
    subprocess.run(["git", "-C", str(repo), "add", "src"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True, env=env)
    return repo, env


def _stub(tmp_path: Path) -> tuple[Path, Path]:
    """An okl that logs each command line and answers the hooks in both keys."""
    log = tmp_path / "okl-calls.log"
    stub = tmp_path / "bin" / "okl"; stub.parent.mkdir(exist_ok=True)
    answer = '{"additionalContext": "%s", "hookSpecificOutput": {"hookEventName": "%s", "additionalContext": "%s"}}'
    stub.write_text("#!/bin/sh\n"
                    f'printf "%s\\n" "$*" >> "{log}"\n'
                    'case "$*" in\n'
                    f"  *'check --path'*) echo '{answer % ('READ BRIEFING', 'PostToolUse', 'READ BRIEFING')}' ;;\n"
                    f"  *'on-edit run'*) echo '{answer % ('EDIT CHECKED', 'PostToolUse', 'EDIT CHECKED')}' ;;\n"
                    f"  *'check --task'*) echo '{answer % ('PROMPT BRIEFING', 'UserPromptSubmit', 'PROMPT BRIEFING')}' ;;\n"
                    "esac\nexit 0\n")
    stub.chmod(0o755)
    return stub, log


def _hook(name: str, repo: Path, env: dict[str, str], payload: dict, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(HOOKS / name)], cwd=repo, input=json.dumps(payload), capture_output=True,
                          text=True, env={**env, "CLAUDE_PROJECT_DIR": str(repo), **extra})


def _okl(repo: Path, env: dict[str, str], db: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "okl", *args], cwd=repo, capture_output=True, text=True,
                          env={**env, "OKL_DATABASE_URL": f"sqlite:///{db}", "PYTHONPATH": str(ROOT / "src")})


def test_okls_briefings_come_in_both_agents_keys(tmp_path):
    """`okl check --format hook` for a prompt and for a file, and `okl on-edit run --format hook`,
    put the same text in `hookSpecificOutput.additionalContext`, which Claude Code reads, and in a
    top-level `additionalContext`, the one Copilot CLI reads."""
    repo, env = _repo(tmp_path)
    db = tmp_path / "store.db"
    r = _okl(repo, env, db, "record", "--type", "Rule", "--scope", "repo", "--id", "ledger-audit",
             "--title", "Every ledger read goes through the audit trail", "--files", "src/orders.py",
             "--fix", "call audit_trail_7Q(account_id) before returning entries",
             "--trigger", "read the ledger entries for an account")
    assert r.returncode == 0, r.stderr
    prompt = _okl(repo, env, db, "check", "--task", "read the ledger entries for an account through the audit trail",
                  "--format", "hook")
    assert prompt.returncode == 0, prompt.stderr
    assert "audit_trail_7Q" in both_keys(prompt.stdout)
    assert json.loads(prompt.stdout)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    read = _okl(repo, env, db, "check", "--path", "src/orders.py", "--format", "hook", "--hook-event", "PostToolUse")
    assert read.returncode == 0, read.stderr
    assert "audit_trail_7Q" in both_keys(read.stdout)

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        on_edit._say("hook", 1, "a check failed")
    assert both_keys(buf.getvalue()) == "a check failed"


def test_the_read_and_edit_hooks_take_the_file_copilot_names_path(tmp_path):
    """Copilot CLI sends its view tool to a Read hook as `{"tool_name": "Read", "tool_input": {"path":
    ...}}`, where Claude Code says `file_path`: the read hook read no file and briefed nothing. Its
    edits are read the same way."""
    repo, env = _repo(tmp_path, {"repo": "r", "on_edit": {}})
    stub, log = _stub(tmp_path)
    orders = str(repo / "src" / "orders.py")
    copilot = {"hook_event_name": "PostToolUse", "session_id": "c1", "timestamp": "2026-12-12T05:40:00.293Z",
               "tool_name": "Read", "tool_input": {"path": orders},
               "tool_result": {"result_type": "success", "text_result_for_llm": "def get(): ...\n"}}
    r = _hook("posttooluse-okl-read.sh", repo, env, copilot, OKL_BIN=str(stub), TMPDIR=str(tmp_path))
    assert r.returncode == 0 and both_keys(r.stdout) == "READ BRIEFING", (r.stdout, r.stderr)
    assert f"check --path {orders} --format hook" in log.read_text()
    r = _hook("posttooluse-okl-edit.sh", repo, env, {**copilot, "tool_name": "Edit"}, OKL_BIN=str(stub))
    assert r.returncode == 0 and both_keys(r.stdout) == "EDIT CHECKED", (r.stdout, r.stderr)
    assert f"on-edit run --format hook -- {orders}" in log.read_text()
    # Claude Code's own key still comes first.
    claude = {**copilot, "session_id": "c2", "tool_input": {"file_path": orders, "path": "elsewhere.py"}}
    log.write_text("")
    _hook("posttooluse-okl-read.sh", repo, env, claude, OKL_BIN=str(stub), TMPDIR=str(tmp_path))
    assert f"check --path {orders} --format hook" in log.read_text(), log.read_text()
    assert "elsewhere.py" not in log.read_text()


def test_what_a_hook_says_when_okl_cannot_answer_reaches_both_agents(tmp_path):
    """The hooks' own lines (not briefed, checks not run, could not forget, passed unbriefed under
    OKL_OFFLINE) are in both keys too: a silence there reads to the agent as "no lessons"."""
    repo, env = _repo(tmp_path, {"repo": "r", "on_edit": {}})
    gone = {"OKL_BIN": str(tmp_path / "gone" / "okl"), "PATH": "/usr/bin:/bin", "PYTHONPATH": "",
            "TMPDIR": str(tmp_path)}
    read = {"session_id": "s", "tool_name": "Read", "tool_input": {"file_path": str(repo / "src" / "orders.py")}}
    assert both_keys(_hook("posttooluse-okl-read.sh", repo, env, read, **gone).stdout).startswith("OKL NOT BRIEFED")
    assert both_keys(_hook("posttooluse-okl-edit.sh", repo, env, {**read, "tool_name": "Edit"}, **gone).stdout) \
        .startswith("OKL CHECKS NOT RUN")
    forgot = _hook("sessionstart-okl-forget.sh", repo, env, {"session_id": "s", "source": "compact"}, **gone)
    assert "could not forget" in both_keys(forgot.stdout), forgot.stderr
    offline = _hook("userpromptsubmit-okl-check.sh", repo, env, {"prompt": "fix the ledger"}, OKL_OFFLINE="1", **gone)
    assert offline.returncode == 0 and both_keys(offline.stdout).startswith("OKL NOT BRIEFED"), offline.stderr


def test_the_forget_hook_runs_only_after_a_compaction_whatever_the_host_runs_it_for(tmp_path):
    """Copilot CLI runs okl's SessionStart hook at every session start (source "new"), though okl
    registers it only for `compact|clear`. With okl unable to run, it told the agent its context had
    been compacted (seen live, #583's receipt). It now steps aside, without starting okl, unless
    the session restarted after a compaction or /clear."""
    repo, env = _repo(tmp_path)
    stub, log = _stub(tmp_path)
    gone = {"OKL_BIN": str(tmp_path / "gone" / "okl"), "PATH": "/usr/bin:/bin", "PYTHONPATH": "",
            "TMPDIR": str(tmp_path)}
    copilot = {"hook_event_name": "SessionStart", "session_id": "c1", "timestamp": "2026-12-13T15:20:01.000Z",
               "cwd": str(repo), "source": "new", "initial_prompt": "Add a docstring to total() in calc.py."}
    for source in ("new", "startup", "resume", ""):
        r = _hook("sessionstart-okl-forget.sh", repo, env, {**copilot, "source": source}, **gone)
        assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (source, r.stdout, r.stderr)
        _hook("sessionstart-okl-forget.sh", repo, env, {**copilot, "source": source}, OKL_BIN=str(stub))
    assert not log.exists(), "okl was started for a session that was not compacted"
    for source in ("compact", "clear"):
        assert "could not forget" in both_keys(
            _hook("sessionstart-okl-forget.sh", repo, env, {**copilot, "source": source}, **gone).stdout)


def _without_python3(tmp_path: Path) -> str:
    """A PATH with the tools the hooks use and no python3, so each takes its shell-built JSON."""
    bare = tmp_path / "no-python3"; bare.mkdir()
    for tool in ("bash", "sh", "cat", "sed", "tr", "cut", "git", "mktemp", "dirname", "rm", "cksum", "date",
                 "touch", "head", "tail", "grep", "sleep", "env", "wc", "mkdir"):
        found = shutil.which(tool)
        if found:
            (bare / tool).symlink_to(found)
    return str(bare)


def test_without_python3_every_hook_still_answers_in_json_an_agent_can_read(tmp_path):
    """Without python3 the hooks build their JSON in the shell: a block that did not parse would let
    the prompt through in Claude Code, and say nothing in Copilot CLI."""
    repo, env = _repo(tmp_path, {"repo": "r", "on_edit": {}})
    (repo / "dirty.txt").write_text("work")
    stub, _ = _stub(tmp_path)
    bare = {"PATH": _without_python3(tmp_path), "TMPDIR": str(tmp_path), "HOME": str(tmp_path)}
    read = {"session_id": "s", "tool_name": "Read", "tool_input": {"file_path": "src/orders.py"}}
    assert "python3 is not on PATH" in both_keys(_hook("posttooluse-okl-read.sh", repo, env, read, **bare).stdout)
    assert "python3 is not on PATH" in both_keys(
        _hook("posttooluse-okl-edit.sh", repo, env, {**read, "tool_name": "Edit"}, **bare).stdout)
    # No okl can be found without python3 (and none is on this PATH): fail closed, in JSON.
    r = _hook("userpromptsubmit-okl-check.sh", repo, env, {"prompt": 'fix "the" ledger\\path'}, **bare)
    assert "okl could not be resolved" in blocked(r) and "\n" not in blocked(r), (r.stdout, r.stderr)
    offline = _hook("userpromptsubmit-okl-check.sh", repo, env, {"prompt": "x"}, OKL_OFFLINE="1", **bare)
    assert both_keys(offline.stdout).startswith("OKL NOT BRIEFED"), offline.stdout
    stop = _hook("stop-okl-encode.sh", repo, env, {"session_id": "s", "stop_hook_active": False},
                 OKL_BIN=str(stub), **bare)
    assert "ENCODING LOOP" in blocked(stop), (stop.stdout, stop.stderr)


def test_okls_own_question_sent_back_as_a_prompt_is_not_briefed(tmp_path):
    """Copilot CLI hands a Stop hook's block reason to the agent as its next prompt, and the prompt
    hook then briefed the agent on okl's own end-of-session question (#583). The Stop hook leaves a
    marker for that exact text in that session and folder; the prompt hook takes it once and lets the
    prompt through unbriefed. Any other prompt is briefed, one that quotes the question or the same
    question in another checkout included."""
    repo, env = _repo(tmp_path)
    (repo / "dirty.txt").write_text("work")
    stub, log = _stub(tmp_path)
    markers = tmp_path / "markers"; markers.mkdir()
    extra = {"OKL_BIN": str(stub), "TMPDIR": str(markers)}

    def prompt(text, session="c7ddd65f-c61c"):
        before = log.read_text() if log.exists() else ""
        r = _hook("userpromptsubmit-okl-check.sh", repo, env,
                  {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": text}, **extra)
        return r, "check --task" in log.read_text()[len(before):]

    stop = _hook("stop-okl-encode.sh", repo, env, {"hook_event_name": "Stop", "session_id": "c7ddd65f-c61c",
                                                   "stop_hook_active": False}, **extra)
    question = blocked(stop)
    assert "ENCODING LOOP" in question, (stop.stdout, stop.stderr)
    assert "\n" in question, "built by python3, not by the shell's one-line fallback"
    assert len(list(markers.glob("okl-encode-reminder-c7ddd65f-c61c-*"))) == 1

    # The same text in the same session, but from another checkout: briefed, and the marker stays.
    other, _ = _repo(tmp_path / "other")
    before = log.read_text() if log.exists() else ""
    _hook("userpromptsubmit-okl-check.sh", other, env,
          {"hook_event_name": "UserPromptSubmit", "session_id": "c7ddd65f-c61c", "prompt": question}, **extra)
    assert "check --task" in log.read_text()[len(before):]
    assert len(list(markers.glob("okl-encode-reminder-c7ddd65f-c61c-*"))) == 1

    r, briefed = prompt(f"\n{question}  \n")      # as Copilot CLI sends it back, give or take the ends
    assert r.returncode == 0 and r.stdout == "" and not briefed, (r.stdout, r.stderr)
    assert not list(markers.glob("okl-encode-reminder-c7ddd65f-c61c-*")), "taken once"
    r, briefed = prompt(question)                  # the same text again is a prompt like any other
    assert briefed and both_keys(r.stdout) == "PROMPT BRIEFING", (r.stdout, r.stderr)

    # A second session's question: not briefed in its own session, briefed in any other, and a
    # prompt that quotes it is briefed.
    _hook("stop-okl-encode.sh", repo, env, {"session_id": "s2", "stop_hook_active": False}, **extra)
    assert prompt(question, session="s3")[1]
    assert prompt(f"why did okl say this? {question}", session="s2")[1]
    assert not prompt(question, session="s2")[1]

    # A session id that is not a plain name gets no marker, so nothing can be named outside TMPDIR:
    # this one, taken as a name, would put the marker in tmp_path, through a folder made for it.
    (markers / "okl-encode-reminder-x").mkdir()
    _hook("stop-okl-encode.sh", repo, env, {"session_id": "x/../../s4", "stop_hook_active": False}, **extra)
    assert not list(tmp_path.glob("s4-*")) and not list(markers.glob("*s4-*"))
    # Nor does the prompt hook take one by such a name: a marker put where it would point stays there.
    _hook("stop-okl-encode.sh", repo, env, {"session_id": "s5", "stop_hook_active": False}, **extra)
    [made] = markers.glob("okl-encode-reminder-s5-*")
    outside = tmp_path / made.name.replace("okl-encode-reminder-s5-", "s4-")
    made.rename(outside)
    assert prompt(question, session="x/../../s4")[1] and outside.exists()


def test_the_tools_that_only_read_say_so_and_the_others_do_not(monkeypatch, tmp_path):
    """okl_search and okl_get carry readOnlyHint: Copilot code review calls only tools marked
    read-only, per GitHub's docs. okl_check carries none, since it writes (the briefing log, a delivered review marked
    read, the warm model restarted), nor do the three that write lessons. An SDK older than tool annotations
    (mcp>=1.2 is allowed) serves all six unmarked rather than failing to start."""
    pytest.importorskip("mcp")
    from okl import mcp_server
    monkeypatch.chdir(tmp_path)     # no checkout's .okl/config.json above it
    server_cls = None
    for module, name in (("mcp.server.mcpserver", "MCPServer"), ("mcp.server.fastmcp", "FastMCP")):
        try:
            server_cls = getattr(__import__(module, fromlist=[name]), name)
            break
        except (ImportError, AttributeError):
            continue
    assert server_cls is not None
    real = server_cls.tool
    tools = {t.name: t for t in asyncio.run(mcp_server._build().list_tools())}
    if "annotations" not in inspect.signature(real).parameters:     # the installed SDK is that old one
        assert len(tools) == 6 and all(getattr(t, "annotations", None) is None for t in tools.values())
        return
    marked = {n for n, t in tools.items() if t.annotations and t.annotations.model_dump(by_alias=True)
              .get("readOnlyHint")}
    assert marked == {"okl_search", "okl_get"}, marked
    assert {n for n, t in tools.items() if t.annotations is None} == {"okl_check", "okl_record", "okl_update", "okl_retire"}

    def old_tool(self, name=None, description=None):     # mcp 1.2's signature
        return real(self, name=name, description=description)
    monkeypatch.setattr(server_cls, "tool", old_tool)
    old = asyncio.run(mcp_server._build().list_tools())
    assert len(old) == 6 and all(t.annotations is None for t in old)


def test_init_says_which_kept_hooks_do_not_answer_copilot(tmp_path, monkeypatch, capsys):
    """init keeps an edited hook as it is, and one from before #583 does not answer Copilot CLI: its block
    is a warning there, and the read hook finds no file. init names each such hook and `--force`; okl's
    own hooks, or none in the project, say nothing (owned-file-features-check-the-kept-copy)."""
    from okl.cli import install
    monkeypatch.chdir(tmp_path)
    install._say_hooks_answer_copilot()
    assert capsys.readouterr().out == ""                      # no project hooks: the plugin's, or none
    hooks = tmp_path / ".claude" / "hooks"; hooks.mkdir(parents=True)
    names = ("userpromptsubmit-okl-check.sh", "stop-okl-encode.sh", "posttooluse-okl-read.sh")
    for name in names:     # as edited copies from before: the new line in a comment only
        (hooks / name).write_text('# own_question, "decision": "block", .get("path")\nexit 2\n')
    install._say_hooks_answer_copilot()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3 and all("okl init --force" in line for line in out), out
    assert all(any(name in line for line in out) for name in names), out
    for name in names:
        shutil.copy(HOOKS / name, hooks / name)
    install._say_hooks_answer_copilot()
    assert capsys.readouterr().out == ""


def test_init_says_when_a_kept_prompt_hook_does_not_tell_okl_its_time(tmp_path, monkeypatch, capsys):
    """init keeps an edited prompt hook, and one from before #635 gives git its whole time after the hook's failed
    tries, so the prompt can go through unbriefed (owned-file-features-check-the-kept-copy)."""
    from okl.cli import install
    monkeypatch.chdir(tmp_path)
    install._say_prompt_hook_tells_its_time()
    assert capsys.readouterr().out == ""                      # no project hook
    hook = tmp_path / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh"; hook.parent.mkdir(parents=True)
    hook.write_text("# OKL_HOOK_SPENT_S in a comment only\nexit 2\n")
    install._say_prompt_hook_tells_its_time()
    out = capsys.readouterr().out
    assert hook.name in out and "okl init --force" in out and len(out.splitlines()) == 1
    shutil.copy(HOOKS / hook.name, hook)
    install._say_prompt_hook_tells_its_time()
    assert capsys.readouterr().out == ""
