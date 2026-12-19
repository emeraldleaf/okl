"""Tests for the method-kit scaffold: the files `okl scaffold` stamps into a repo, and
the gates it ships.

The governing idea here is **verify-by-making-it-fail**. A gate that has only ever been
seen passing is untested: it might pass because the repo is clean, or because the gate is
broken and can no longer detect anything. So every gate test deliberately breaks the rule
the gate exists to catch, proves it goes red, and (where useful) proves it goes green
again once the breakage is repaired.

Tests follow ARRANGE / ACT / ASSERT with a story per phase, so the contract is readable
without opening the gate scripts.
"""
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import pytest
from hook_output import blocked, let_through

from okl.scaffold_cmd import scaffold


def test_scaffold_writes_tree(tmp_path):
    """Scaffolding a repo lands the whole method kit, with the repo's name substituted in.

    `claude_dir="dotclaude"` is a test-only override: some sandboxes refuse to create a
    literal `.claude` directory, so the tests exercise the same code path under a normal
    name. Real use always writes `.claude`.
    """
    # ARRANGE / ACT — stamp the kit into an empty directory
    res = scaffold(target=str(tmp_path), repo="myrepo", plugin=True, claude_dir="dotclaude")
    written = set(res["written"])

    # ASSERT (1) — the canon, the method doc, and the plugin manifest all landed
    assert "CLAUDE.md" in written
    assert "AGENTS.md" in written, "same canon must ship under both filenames"
    assert (tmp_path / "CLAUDE.md").read_bytes() == (tmp_path / "AGENTS.md").read_bytes()
    assert "METHOD.md" in written
    assert ".claude-plugin/plugin.json" in written
    # every path the scaffolded manifest names must exist where the kit put it (it once
    # named ./skills, ./agents... that the scaffold never writes)
    import json
    manifest = json.loads((tmp_path / ".claude-plugin" / "plugin.json").read_text())
    for rel in [*manifest["skills"], *manifest["agents"], *manifest["commands"]]:
        assert rel.startswith("./.claude/"), rel
        assert (tmp_path / rel.replace("./.claude/", "dotclaude/", 1)).exists(), rel

    # ASSERT (2) — and the enforcement surfaces: a skill, a review agent, the gate runner
    assert any("skills/encoding-loop/SKILL.md" in w for w in written)
    assert any("agents/architecture-reviewer.md" in w for w in written)
    assert any("gates/run-gates.sh" in w for w in written)

    # ASSERT (3) — the {{REPO}} placeholder was replaced, and none survives. A leftover
    # placeholder in a canon file is worse than an empty one: it reads as real config.
    assert "myrepo" in (tmp_path / "CLAUDE.md").read_text()
    assert "{{REPO}}" not in (tmp_path / "CLAUDE.md").read_text()

    # ASSERT (4) — stack-specific blanks are REPORTED, not silently left behind, so the
    # user gets a worklist instead of discovering <<FILL>> markers months later
    assert res["fills"], "should report FILL slots to complete"


def test_scaffold_no_clobber(tmp_path):
    """Scaffolding never overwrites your work unless you ask it to.

    People run `okl scaffold` on repos that already have a CLAUDE.md they care about.
    Silently replacing it would destroy hand-written canon, so existing files are skipped
    and reported; `--force` is the explicit opt-in to overwrite.
    """
    # ARRANGE — a repo that already has its own canon file
    (tmp_path / "CLAUDE.md").write_text("MINE — keep this")
    # ACT (1) / ASSERT (1) — a normal run reports the file as skipped and leaves it alone
    res = scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    assert "CLAUDE.md" in res["skipped"]
    assert (tmp_path / "CLAUDE.md").read_text() == "MINE — keep this", "must not clobber"

    # ACT (2) / ASSERT (2) — --force is the deliberate override, and it does overwrite
    res2 = scaffold(target=str(tmp_path), repo="r", force=True, claude_dir="dotclaude")
    assert "CLAUDE.md" in res2["written"]


def test_tombstone_gate_fails_on_resurrection(tmp_path):
    """The tombstone gate catches a retired identifier reappearing in prose.

    The compiler catches a dead identifier in code; nothing catches it in documentation,
    comments, or config. That is how a doc keeps teaching a removed system as current
    long after the code is gone. This test proves the gate actually detects it, by
    planting the exact violation it exists to find.
    """
    # ARRANGE — a scaffolded repo, plus a tombstone declaring an identifier retired
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    ts = tmp_path / "registries" / "tombstones.txt"
    ts.write_text(ts.read_text() + "\ndead_id_v1\tstray\t2026-07\n")
    (tmp_path / "docs").mkdir(exist_ok=True)
    # ...and a doc that still refers to it, which is the drift being hunted
    (tmp_path / "docs" / "bad.md").write_text("we still import dead_id_v1 here\n")

    # ACT — run the gate
    r = subprocess.run(["bash", "gates/check-tombstones.sh"], cwd=tmp_path,
                       capture_output=True, text=True)

    # ASSERT (1) — non-zero exit, so CI fails the build rather than merely warning
    assert r.returncode != 0
    # ASSERT (2) — and it names the offender, so the fix is obvious without hunting
    assert "dead_id_v1" in r.stdout


def test_retractions_gate_fails_on_restatement(tmp_path):
    """A claim you formally withdrew must not quietly reappear as fact somewhere else.

    Retracting something in one document does not un-write it everywhere else it was
    repeated. This gate greps for the exact withdrawn sentence outside the retraction
    registry, so a stale copy cannot keep teaching a claim you no longer stand behind.
    """
    # ARRANGE — a registry entry retracting one specific quoted claim
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    reg = tmp_path / "registries" / "RETRACTIONS.md"
    reg.write_text(reg.read_text() + '\n### R1\n- **Retracted:** "the widget is threadsafe"\n')
    (tmp_path / "docs").mkdir(exist_ok=True)
    # ...and another doc still asserting it, and reasoning from it ("so we skip locks"),
    # which is exactly why a withdrawn claim is dangerous rather than merely untidy
    (tmp_path / "docs" / "claim.md").write_text('Note: "the widget is threadsafe" so we skip locks.\n')

    # ACT — run the gate
    r = subprocess.run(["bash", "gates/check-retractions.sh"], cwd=tmp_path,
                       capture_output=True, text=True)

    # ASSERT — it fails the build; the restatement has to be removed or itself retracted
    assert r.returncode != 0


@pytest.mark.parametrize("gate,entry,registry,offence", [
    ("check-tombstones.sh", "dead_id_v1\tstray\t2026-07\n", "tombstones.txt", "we still import dead_id_v1 here\n"),
    ("check-retractions.sh", '\n### R1\n- **Retracted:** "the widget is threadsafe"\n', "RETRACTIONS.md",
     'Note: "the widget is threadsafe" so we skip locks.\n'),
])
def test_tombstone_and_retraction_gates_read_the_committed_tree(tmp_path, gate, entry, registry, offence):
    """#352: both gates grepped the working tree, so an uncommitted edit passed or failed a local
    run that CI, on a clean checkout, would answer the other way. In a git repository they now
    read what HEAD holds, the registry included; the tests above cover the files-on-disk fallback.
    """
    if shutil_which("git") is None:
        pytest.skip("git not available")
    local = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True).stdout.split()
    env = {**{k: v for k, v in os.environ.items() if k not in local},
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git", "-C", str(tmp_path), *a], capture_output=True, text=True, check=True, env=env)
    def run():
        return subprocess.run(["bash", f"gates/{gate}"], cwd=tmp_path, capture_output=True, text=True, env=env)
    # ARRANGE — a scaffolded repo whose committed registry names one retired thing
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    reg = tmp_path / "registries" / registry
    reg.write_text(reg.read_text() + entry)
    (tmp_path / "docs").mkdir(exist_ok=True)
    doc = tmp_path / "docs" / "guide.md"; doc.write_text("clean\n")
    git("init", "-q"); git("add", "-A"); git("commit", "-qm", "init")
    assert run().returncode == 0, run().stdout

    # An offence only in the working tree, tracked or untracked, is not the repo's: it passes.
    doc.write_text(offence)
    (tmp_path / "docs" / "scratch.md").write_text(offence)
    assert run().returncode == 0, run().stdout
    # Committed, it fails, and undoing it on disk alone does not pass.
    git("add", "docs/guide.md"); git("commit", "-qm", "restate it")
    assert run().returncode == 1
    doc.write_text("clean\n")
    assert run().returncode == 1
    # The registry is read from HEAD as well: an uncommitted entry for committed text does not apply.
    git("commit", "-qam", "fix it")
    (tmp_path / "docs" / "scratch.md").unlink()
    reg.write_text(reg.read_text() + entry.replace("dead_id_v1", "clean").replace("the widget is threadsafe",
                                                                                 "clean and also long enough"))
    doc.write_text("clean and also long enough\n")
    git("add", "docs/guide.md"); git("commit", "-qm", "text only the uncommitted registry names")
    assert run().returncode == 0, run().stdout


def test_canon_size_gate_takes_only_whole_numbers(tmp_path):
    """#356: [[ ]] reads -gt's operands as arithmetic, so a CANON_WARN or CANON_FAIL that is not a
    whole number would run what it hides, or read 0200 as octal. The gate refuses it, exit 2, and
    runs nothing; under [ ] such a value failed the test quietly and the gate passed."""
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    def run(**env):
        return subprocess.run(["bash", "gates/check-canon-size.sh"], cwd=tmp_path, capture_output=True,
                              text=True, env={**os.environ, **env})
    assert run().returncode == 0
    for bad in ("a[$(touch pwned)]", "200x", "0200", "-1"):   # empty means the default
        r = run(CANON_WARN=bad)
        assert r.returncode == 2 and "whole numbers" in r.stdout, (bad, r.stdout)
    assert not (tmp_path / "pwned").exists()
    (tmp_path / "CLAUDE.md").write_text("x\n" * 12)
    assert run(CANON_FAIL="10").returncode == 1


def _single_bracket_tests(text):
    """Each `[ … ]` test in a bash script's text, comments left out (#356)."""
    test = re.compile(r"(?<![\[\w$])\[[ \t](.+?)[ \t]\](?!\])")   # a tab separates as a space does
    return [m.group(0) for line in text.splitlines() if not line.lstrip().startswith("#")
            for m in test.finditer(line)]


def test_every_bash_script_tests_with_double_brackets():
    """#356: in bash, [[ ]] neither word-splits nor globs its operands, and SonarCloud flagged every
    [ ] a PR touched (S7688), 279 on main. Every tracked bash script uses [[ ]], so CI catches a new
    [ ] first. The examples' demo scripts are left as measured: the README's results ran on them."""
    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True,
                             check=True).stdout.split("\0")   # NUL-separated: a path may hold a space
    found, checked = [], 0
    for rel in tracked:
        path = root / rel
        if rel.startswith("examples/") or not path.is_file():
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        if not (text.startswith("#!") and "bash" in text.split("\n", 1)[0]):
            continue
        checked += 1
        found += [f"{rel}: {t}" for t in _single_bracket_tests(text)]
    assert checked >= 20, checked                  # the hooks, gates, CI scripts and pre-push hook
    assert found == []
    # Red where it should be: a planted [ ] is found, and [[ ]], arrays and character classes are not.
    assert _single_bracket_tests('if [ -n "$x" ]; then :; fi') == ['[ -n "$x" ]']
    assert _single_bracket_tests('if [\t-n "$x"\t]; then :; fi') == ['[\t-n "$x"\t]']
    assert _single_bracket_tests('[[ -n "$x" ]] && echo "${a[0]}" | grep -q "[a-z]"') == []


def test_clean_repo_gates_pass(tmp_path):
    """The other half of verify-by-making-it-fail: the gates must also go GREEN.

    A gate that fails on everything is as useless as one that fails on nothing — people
    switch it off, and then it catches nothing forever. Proving a clean repo passes is
    what makes a red result meaningful.
    """
    # ARRANGE — a scaffolded repo with empty registries: nothing retired, nothing retracted
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    (tmp_path / "registries" / "tombstones.txt").write_text("# none yet\n")
    (tmp_path / "registries" / "RETRACTIONS.md").write_text("# Retractions\n\nNone yet.\n")
    for g in ["check-tombstones.sh", "check-retractions.sh", "check-canon-size.sh"]:
        r = subprocess.run(["bash", f"gates/{g}"], cwd=tmp_path, capture_output=True, text=True)
        assert r.returncode == 0, f"{g} should pass on clean repo: {r.stdout}\n{r.stderr}"


def test_scaffold_stamps_both_hooks(tmp_path):
    """Both hooks ship, and they are registered under the right events.

    The event name is load-bearing, not cosmetic. An earlier version used PreToolUse,
    whose output never reaches the model: the hook fired, produced correct text, and
    changed nothing. UserPromptSubmit output does reach the model. The final assertion
    guards against that regression returning.
    """
    res = scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    written = set(res["written"])
    assert any("hooks/userpromptsubmit-okl-check.sh" in w for w in written)
    assert any("hooks/stop-okl-encode.sh" in w for w in written)
    import json
    hooks_cfg = json.loads((tmp_path / "dotclaude" / "hooks" / "hooks.json").read_text())
    # UserPromptSubmit, never PreToolUse: only the former's stdout reaches the model's context
    # the plugin loader's shape: events live under a top-level "hooks" key (#45)
    assert "UserPromptSubmit" in hooks_cfg["hooks"] and "Stop" in hooks_cfg["hooks"]
    assert "PreToolUse" not in hooks_cfg["hooks"]


def test_encode_hook_loop_guard_and_fires_once(tmp_path, monkeypatch):
    """The session-end hook asks "did we learn anything?" once, and cannot trap you.

    Three properties, and every one exists because getting it wrong is painful:
      1. `stop_hook_active` guard — when the agent is already stopping because the hook
         blocked it, blocking again would loop forever.
      2. fires once per session — a marker file. Asking twice trains people to dismiss it.
      3. a NEW session gets its own reminder — the marker must be per session, not global,
         or the hook goes quiet forever after its first use.

    It blocks with `{"decision": "block"}` on exit 0, which Claude Code and Copilot CLI both obey
    (`blocked`); exit 0 with nothing on stdout lets the session end.
    """
    import json
    import shutil
    if shutil.which("git") is None or shutil.which("okl") is None:
        pytest.skip("git or okl CLI not on PATH")
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "stop-okl-encode.sh"
    repo = tmp_path / "wt"; repo.mkdir()
    if subprocess.run(["git", "-C", str(repo), "init"], capture_output=True).returncode != 0:
        pytest.skip("git init blocked in this environment")
    (repo / "dirty.txt").write_text("uncommitted change")
    markers = tmp_path / "markers"; markers.mkdir()
    env = {"PATH": __import__("os").environ["PATH"], "TMPDIR": str(markers)}

    def stop(payload):
        return subprocess.run(["bash", str(hook)], cwd=repo, input=json.dumps(payload),
                              capture_output=True, text=True, env=env)

    assert let_through(stop({"session_id": "s1", "stop_hook_active": True}))
    first = stop({"session_id": "s1", "stop_hook_active": False})
    assert "ENCODING LOOP" in blocked(first)
    assert let_through(stop({"session_id": "s1", "stop_hook_active": False})), \
        "second stop in the same session must not re-fire"
    assert blocked(stop({"session_id": "s2", "stop_hook_active": False})), \
        "a new session gets its own reminder"


def test_encode_hook_resolver_layers(tmp_path):
    """The hook finds the `okl` binary even when PATH does not contain it.

    Hooks run in whatever process the agent spawns, which routinely lacks the venv or
    pipx directory your shell has. A hook that works only on the author's machine is the
    "surface nobody runs" bug wearing an environment-variable costume, so resolution is
    layered: an explicit env override, then a path pinned into config at install time,
    then PATH, then any interpreter that can import the package.

    `bare_path` below is the trick that makes this test real: /usr/bin:/bin has a system
    python3 (so JSON parsing still works) but no okl, simulating the stripped environment
    a hook actually runs in.
    """
    import json
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git not available")
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "stop-okl-encode.sh"
    repo = tmp_path / "wt"; repo.mkdir()
    if subprocess.run(["git", "-C", str(repo), "init"], capture_output=True).returncode != 0:
        pytest.skip("git init blocked in this environment")
    (repo / "dirty.txt").write_text("uncommitted change")
    markers = tmp_path / "markers"; markers.mkdir()
    bare_path = "/usr/bin:/bin"  # system python3 (can parse JSON) but no okl, and no okl-importing python

    def stop(payload, **extra_env):
        env = {"PATH": bare_path, "TMPDIR": str(markers), **extra_env}
        return subprocess.run(["bash", str(hook)], cwd=repo, input=json.dumps(payload),
                              capture_output=True, text=True, env=env)

    # A layer counts only if its command can run: the stub is a real executable.
    stub = tmp_path / "opt" / "bin" / "okl"; stub.parent.mkdir(parents=True)
    stub.write_text("#!/bin/sh\nexit 0\n"); stub.chmod(0o755)

    # layer-4 miss: nothing resolves -> best-effort reminder silently disabled
    assert let_through(stop({"session_id": "rA", "stop_hook_active": False}))
    # layer 2: okl_bin pinned in .okl/config.json resolves without PATH
    (repo / ".okl").mkdir()
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "wt", "okl_bin": str(stub)}))
    r = stop({"session_id": "rB", "stop_hook_active": False})
    assert "ENCODING LOOP" in blocked(r)
    # A stale pin (the venv it pointed into was rebuilt) is skipped, not run: with a real
    # okl further down the chain the hook still fires; with none it stays quiet, and in
    # neither case does the shell's "No such file or directory" reach stderr.
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "wt", "okl_bin": str(tmp_path / "gone" / "okl")}))
    r = stop({"session_id": "rD", "stop_hook_active": False}, PATH=f"{stub.parent}:{bare_path}")
    assert "ENCODING LOOP" in blocked(r), r.stderr
    r = stop({"session_id": "rE", "stop_hook_active": False})
    assert let_through(r) and "No such file" not in r.stderr, r.stderr
    # layer 1: OKL_BIN env override resolves even with no config
    shutil.rmtree(repo / ".okl")
    assert blocked(stop({"session_id": "rC", "stop_hook_active": False}, OKL_BIN=str(stub)))


def test_mirror_files_identical():
    """Files that exist in more than one place must stay byte-identical.

    Some files live twice on purpose: the version this repo runs on itself (`ci/`,
    `hooks/`) and the version shipped to users (`src/okl/scaffold/...`). Fixing a bug in
    one copy and not the other means the project tests behaviour it does not ship, or
    ships behaviour it never tested. This test caught exactly that divergence the day it
    was written, so it is not hypothetical.

    Edit one copy, copy it to the others in the same change.
    """
    root = Path(__file__).resolve().parents[1]
    pairs = [
        (root / "ci" / "okl-verify.yml", root / "src" / "okl" / "scaffold" / "ci" / "okl-verify.yml"),
        (root / "ci" / "okl-verify.yml", root / ".github" / "workflows" / "okl-verify.yml"),
        # one canon, two filenames: Claude Code reads CLAUDE.md, other agents read AGENTS.md
        (root / "CLAUDE.md", root / "AGENTS.md"),
    ]
    pairs.extend((h, root / "src" / "okl" / "scaffold" / "hooks" / h.name)
                 for h in (root / "hooks").glob("*.sh"))
    # The launcher `okl init --copilot` places beside Copilot's instructions; this repo has one.
    pairs.append((root / ".github" / "okl-mcp.sh", root / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh"))
    # hooks.json joined when okl became a plugin (#45): the plugin loads the repo-root
    # copy, `okl scaffold --plugin` ships the scaffold copy.
    pairs.append((root / "hooks" / "hooks.json",
                  root / "src" / "okl" / "scaffold" / "hooks" / "hooks.json"))
    # gates/ joined the mirror set when this repo started running the gates it ships.
    # It is the same trap as hooks/: a fix that lands in one copy and not the other means
    # consumers get a gate the author has never actually run, or vice versa.
    pairs.extend((g, root / "src" / "okl" / "scaffold" / "gates" / g.name)
                 for g in (root / "gates").glob("*.sh"))
    # This repo's own Claude Code setup: it uses project hooks, not the plugin, so it runs
    # repo copies of the hooks, /record and the encoding-loop skill. Without these pairs
    # the repo that ships them was not using them (found 2026-09-29).
    scaffold_claude = root / "src" / "okl" / "scaffold" / "claude"
    pairs.extend((h, root / ".claude" / "hooks" / h.name) for h in (root / "hooks").glob("*.sh"))
    pairs.append((scaffold_claude / "commands" / "record.md", root / ".claude" / "commands" / "record.md"))
    pairs.append((scaffold_claude / "commands" / "triggers.md", root / ".claude" / "commands" / "triggers.md"))
    pairs.extend((scaffold_claude / "skills" / name / "SKILL.md", root / ".claude" / "skills" / name / "SKILL.md")
                 for name in ("encoding-loop", "okl-review", "okl-plan"))
    # The CI review scripts the kit ships run on this repo's own pull requests: a fix in one copy and
    # not the other ships a reviewer this repo never ran.
    pairs.extend((root / "ci" / name, root / "src" / "okl" / "scaffold" / "ci" / name)
                 for name in ("review-agent.sh", "lesson-review.sh"))
    assert pairs, "expected mirrored files to exist"
    for a, b in pairs:
        assert b.exists(), f"missing mirror: {b}"
        assert a.read_bytes() == b.read_bytes(), f"mirror drift: {a} != {b}"




def test_the_shipped_workflow_detects_okls_checkout_by_a_file_that_exists():
    """okl-verify.yml installs the checkout when `[ -f <path> ]` holds, and the PyPI release
    otherwise. The path was src/okl/cli.py until that file became a package (#120), after
    which okl's own CI would have tested the release, not the branch, with every check
    still green. The path it tests must be a file git tracks."""
    import re
    root = Path(__file__).resolve().parents[1]
    workflow = (root / "src/okl/scaffold/ci/okl-verify.yml").read_text()

    # ARRANGE — the path the install step tests before installing the checkout.
    paths = re.findall(r"if \[ -f (\S+) \]; then\s*\n\s*pip install -e \.", workflow)
    assert paths, "no checkout-detection step found in okl-verify.yml"

    # ASSERT — it names a file this repo tracks, so the test is true in okl's own CI.
    for path in paths:
        tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", path],
                                 capture_output=True, text=True)
        assert tracked.returncode == 0, f"okl-verify.yml detects the checkout by {path}, which git does not track"

def test_the_package_version_is_the_installed_distributions():
    """okl.__version__ said 0.1.0 through release 0.7.8: a hand-kept constant nothing
    checked. It is now read from the installed distribution, so wherever okl is installed
    (CI installs it with pip -e) it must equal pyproject's version."""
    from importlib.metadata import PackageNotFoundError, version

    import okl
    root = Path(__file__).resolve().parents[1]
    wanted = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    try:
        installed = version("observed-knowledge-ledger")
    except PackageNotFoundError:
        assert okl.__version__ == "unknown"   # a source tree with no install says so
        return
    assert installed == wanted and okl.__version__ == wanted, (okl.__version__, installed, wanted)

def test_eval_harness_refuses_self_grading(tmp_path, monkeypatch):
    """The eval harness refuses to run when the judge is the same model as the generator.

    A model grading its own output shares its own blind spots, so it reliably approves
    the mistakes it just made. This is enforced as a hard refusal (exit 3) rather than a
    warning, because a warning in a test harness is a warning nobody reads.
    """
    harness = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "evals" / "run_evals.py"
    monkeypatch.setenv("GENERATOR_MODEL", "m1")
    monkeypatch.setenv("JUDGE_MODEL", "m1")
    r = subprocess.run([sys.executable, str(harness)], capture_output=True, text=True)
    assert r.returncode == 3
    assert "REFUSING TO RUN" in r.stderr


def test_eval_harness_refuses_an_unfilled_golden_set(tmp_path, monkeypatch):
    """The shipped cases.jsonl is a <<FILL>> placeholder. Run as-is, it scored avg 5.00 at
    a 0% failure rate and exited 0 — a green number over nothing. It must refuse instead."""
    harness = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "evals" / "run_evals.py"
    monkeypatch.delenv("GENERATOR_MODEL", raising=False); monkeypatch.delenv("JUDGE_MODEL", raising=False)
    r = subprocess.run([sys.executable, str(harness)], capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2 and "<<FILL" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert "avg score" not in r.stdout


def test_eval_harness_with_no_cases_file_says_nothing_was_measured(tmp_path, monkeypatch):
    """A missing cases file exited 0 while an empty one exited 2, though both mean nothing
    ran (#117). A CI job reading the exit code took the missing file for a clean run."""
    harness = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "evals" / "run_evals.py"
    monkeypatch.delenv("GENERATOR_MODEL", raising=False); monkeypatch.delenv("JUDGE_MODEL", raising=False)
    r = subprocess.run([sys.executable, str(harness), "--cases", str(tmp_path / "none.jsonl")],
                       capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2 and r.stdout == "" and "Nothing was measured" in r.stderr, (r.returncode, r.stdout, r.stderr)


def test_layout_preflight_does_not_count_its_briefings_as_exposure(tmp_path):
    """A pre-flight's briefings are not lessons shown to an agent, so they are not exposure.

    The A/B harness sets OKL_BRIEFING_LOG=0 for exactly this reason. evals/layout_preflight.py
    fetched its briefings through the same Client without it, so one run wrote a row per
    eval task into the real store's exposure log. Found on 2026-10-10 as a burst of 8
    briefings inside one second, which inflated `okl metric` until they were deleted by hand.
    """
    import sqlite3
    from contextlib import closing
    script = Path(__file__).resolve().parents[1] / "evals" / "layout_preflight.py"
    tasks = (Path(__file__).resolve().parents[1] / "evals" / "tasks.jsonl").read_text().splitlines()
    db = tmp_path / "store.db"

    # ARRANGE — a throwaway store, named the one way that wins over any config, and no
    # inherited OKL_BRIEFING_LOG that would hide the bug by switching logging off for us.
    env = {k: v for k, v in os.environ.items() if k not in ("OKL_BRIEFING_LOG", "OKL_SERVICE_URL", "OKL_TOKEN")}
    env["OKL_DATABASE_URL"] = f"sqlite:///{db}"

    # ACT
    r = subprocess.run([sys.executable, str(script), "--old-ref", "HEAD"],
                       cwd=tmp_path, env=env, capture_output=True, text=True)

    # ASSERT (1) — it ran and briefed every task, so (2) is not passing by doing nothing.
    assert r.returncode == 0 and "LAYOUT PRE-FLIGHT OK" in r.stdout, r.stdout + r.stderr
    assert sum("  lost " in ln for ln in r.stdout.splitlines()) == len(tasks), r.stdout
    # ASSERT (2) — and logged none of those briefings as exposure. closing(), because
    # sqlite3's own `with` only commits: Python 3.13+ warns on the unclosed connection.
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("select count(*) from briefing").fetchone()[0] == 0


def test_ab_harness_flags_an_off_series_instrument_but_still_runs():
    """A run graded off the series says so; a run on the series stays quiet. Neither refuses.

    REPORT §4f was launched with an opus judge where every prior run used haiku. Nothing
    failed: the run was internally valid, the judge!=generator guard held, and both arms
    simply shifted up together the way a stricter grader shifts them. It was caught only by
    tabulating receipts by hand afterwards.

    The comparison is against the MODAL instrument, not the most recent receipt. The first
    version of this guard compared against the latest one and got its first live run exactly
    backwards — the run before it was the anomalous §4f, so a run returning to the documented
    judge was announced as NOT COMPARABLE when it had just restored the series. A guard that
    tells you to discard the run that fixed the problem is worse than no guard.
    """
    harness = Path(__file__).resolve().parents[1] / "evals" / "ab_harness.py"

    def run(judge, results_dir):
        env = {**os.environ, "GENERATOR_CMD": "claude -p --model sonnet",
               "JUDGE_CMD": judge, "AB_RESULTS_DIR": str(results_dir)}
        return subprocess.run([sys.executable, str(harness), "--dry-run"],
                              capture_output=True, text=True, env=env)

    # ARRANGE — a CONSTRUCTED history, not this repo's own. The distinction under test is
    # modal-vs-latest, and real receipts stop discriminating it the moment the series is
    # restored: once the newest receipt is also the modal one, both implementations agree
    # and the regression test passes against the broken code. It did exactly that.
    #
    # This history separates them: haiku is the series (3 runs), and the NEWEST receipt is
    # the off-series opus run — the §4f shape precisely. Every receipt records the judge's
    # current window, which is also part of the instrument (#198), so only the judge differs.
    spec = importlib.util.spec_from_file_location("ab_harness", harness)
    ab = importlib.util.module_from_spec(spec); spec.loader.exec_module(ab)
    with tempfile.TemporaryDirectory() as d:
        results = Path(d)
        for name, judge in [("ab-20260101-0000.json", "haiku"), ("ab-20260102-0000.json", "haiku"),
                            ("ab-20260103-0000.json", "haiku"), ("ab-20260104-0000.json", "opus")]:
            (results / name).write_text(json.dumps(
                {"generator": "claude -p --model sonnet", "judge": f"claude -p --model {judge}",
                 "judge_max_chars": ab.JUDGE_MAX_CHARS, "results": [], "failures": []}))

        # ASSERT (1) — the load-bearing one. Running haiku here matches the SERIES while
        # differing from the newest receipt. It must not warn: this is the run that restores
        # comparability, and a guard that tells you to discard it is worse than no guard.
        on_series = run("claude -p --model haiku", results)
        assert "INSTRUMENT DIFFERS" not in on_series.stderr
        assert "restores comparability" in on_series.stderr, \
            "returning to the series should be reported as a restoration, not silence"

        # ASSERT (2) — genuinely off the series: warns, and names the series plus how many
        # runs back it, so the reader knows what the number may not be quoted against.
        off = run("claude -p --model some-other-model", results)
        assert "INSTRUMENT DIFFERS FROM THE SERIES" in off.stderr
        assert "claude -p --model haiku" in off.stderr, "must name the series it departs from"
        assert "3 runs" in off.stderr, "must say how many runs back the series"

        # ASSERT (3) — it warns, never refuses. §4a's cross-model run changed both arms on
        # purpose; a change must be impossible to MISS, not impossible to make.
        assert off.returncode != 3, "an off-series instrument must warn, never refuse"

        # ASSERT (4) — the REPORT-time banner renders from the same record, without
        # reaching for a field it does not have. Every assertion above uses --dry-run,
        # which returns before a report is printed, so the report formatter was executed
        # by no test at all; when the record's shape changed it kept reading a key that no
        # longer existed and crashed at the end of a real off-series run.
        #
        # Called directly rather than through a full run: on a clean checkout the harness
        # refuses at pre-flight (exit 5, no .okl store is committed), so a subprocess test
        # passes on a developer machine and never reaches the report in CI. Testing the
        # formatter is the part that was untested; testing it through six minutes of
        # preconditions tests the preconditions.
        spec = importlib.util.spec_from_file_location("_abh", harness)
        abh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(abh)
        banner = abh.drift_banner({"differs_from": "modal instrument",
                                   "judge": {"series": "claude -p --model haiku", "runs": 3}})
        assert "NOT COMPARABLE ACROSS RUNS" in banner
        assert "claude -p --model haiku" in banner and "3 runs" in banner


def _git_repo(tmp_path):
    """Build a scaffolded repo whose files are TRACKED by git, and hand it back.

    Why the `git add` matters: the link and diagram gates iterate `git ls-files` rather
    than walking the directory. That is deliberate — an audit should answer the question
    "is main correct?", not "is this developer's messy working copy correct?". A file that
    is not committed is invisible to those gates, so a test that skipped `git add` would
    pass for the wrong reason.
    """
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    if subprocess.run(["git", "-C", str(tmp_path), "init"], capture_output=True).returncode != 0:
        pytest.skip("git init blocked in this environment")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], capture_output=True)
    return tmp_path


def _run_gate(repo, gate):
    return subprocess.run(["bash", f"gates/{gate}"], cwd=repo, capture_output=True, text=True)


def test_links_gate_fails_on_broken_link(tmp_path):
    """A markdown link pointing at a file that does not exist fails the build.

    This is drift the compiler cannot see: the prose still reads as true, while the file
    it cites was renamed or deleted. Nothing else in a normal toolchain checks it.
    """
    # ARRANGE — a tracked doc citing a path that was never there
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "a.md").write_text("See [the handler](../src/gone.py) for details.\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    r = _run_gate(repo, "check-links.sh")
    assert r.returncode != 0, f"broken link should fail the gate: {r.stdout}"
    assert "gone.py" in r.stdout


def test_links_gate_passes_on_resolving_links(tmp_path):
    """The gate must not cry wolf. Four link shapes that are all legitimate:

    a sibling file that exists, an in-page anchor (`#section`), an external URL, and a
    path carrying a line anchor (`file.md#L2`). A gate that flagged any of these would be
    switched off within a week, and then it would catch nothing at all.
    """
    # ARRANGE — one doc containing all four shapes, plus the sibling it points at
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "real.md").write_text("# real\n")
    (repo / "docs" / "a.md").write_text(
        "[sibling](real.md), [anchor](#section), [external](https://example.com), "
        "[with line](real.md#L2)\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    r = _run_gate(repo, "check-links.sh")
    assert r.returncode == 0, f"resolving links must pass: {r.stdout}"


def test_diagram_pair_gate_fails_on_unpaired_source(tmp_path):
    """A diagram source with no rendered export fails; a hand-drawn image alone does not.

    The asymmetry is the point. Reviewers read the rendered image on the forge, so a
    source with no export means they see nothing — that is a failure. The reverse, an
    image with no editor source, usually means somebody authored the picture directly,
    which is legitimate, so it is reported and allowed. An earlier draft of this gate
    failed that case and flagged this project's own hand-authored chart.
    """
    # ARRANGE — a diagram source with no sibling export
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "arch.excalidraw").write_text("{}")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    r = _run_gate(repo, "check-diagram-pairs.sh")
    assert r.returncode != 0 and "arch.excalidraw" in r.stdout
    # pairing it makes the gate pass
    (repo / "docs" / "arch.svg").write_text("<svg/>")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    assert _run_gate(repo, "check-diagram-pairs.sh").returncode == 0
    # a hand-authored image with no editor source is reported, never failed
    (repo / "docs" / "handmade.svg").write_text("<svg/>")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    r2 = _run_gate(repo, "check-diagram-pairs.sh")
    assert r2.returncode == 0, "a hand-authored svg must not fail the gate"
    assert "handmade.svg" in r2.stdout and "note:" in r2.stdout


def test_diagram_gate_is_format_agnostic(tmp_path):
    """Defaults are excalidraw + svg, but the RULE is about sources and renders, not
    about one editor. A team on draw.io and PNGs must be able to point the same gate at
    their own extensions rather than be told they have nothing to check."""
    """The defaults suit one workflow; the rule is general. A repo using another editor
    must be able to point the gate at its own extensions rather than be told it has
    nothing to check."""
    import os
    repo = _git_repo(tmp_path)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "flow.drawio").write_text("<mxfile/>")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    env = {**os.environ, "OKL_DIAGRAM_SRC_EXT": "drawio", "OKL_DIAGRAM_OUT_EXT": "png"}
    r = subprocess.run(["bash", "gates/check-diagram-pairs.sh"], cwd=repo,
                       capture_output=True, text=True, env=env)
    assert r.returncode != 0 and "flow.drawio" in r.stdout
    (repo / "docs" / "flow.png").write_bytes(b"\x89PNG")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    r2 = subprocess.run(["bash", "gates/check-diagram-pairs.sh"], cwd=repo,
                        capture_output=True, text=True, env=env)
    assert r2.returncode == 0, r2.stdout


def test_new_gates_noop_without_content(tmp_path):
    """Gates stay silent in a repo that has nothing for them to check.

    A gate that fails an empty repo trains people to ignore it, and an ignored gate
    enforces nothing. Silence here is correct behaviour, not a missing feature.
    """
    """A repo with no diagrams and no local links must not fail — a gate that cries
    wolf on an empty repo gets disabled, and then it catches nothing."""
    repo = _git_repo(tmp_path)
    for gate in ("check-links.sh", "check-diagram-pairs.sh"):
        r = _run_gate(repo, gate)
        assert r.returncode == 0, f"{gate} should no-op cleanly: {r.stdout}"

def test_seed_from_codebase_command_ships_with_its_guard_rails(tmp_path):
    """The agent-driven bootstrap command ships, and states the rules that keep it honest.

    Asking a model to read a codebase and write down its rules invites confident
    invention: a plausible rule that no file supports is worse than an empty store,
    because it gets injected into every future task and believed. Three constraints
    prevent that, and all three must survive future edits to the file, so they are
    asserted here rather than left to a reviewer's memory.
    """
    # ARRANGE / ACT — stamp the kit into an empty repo
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    cmd = tmp_path / "dotclaude" / "commands" / "seed-from-codebase.md"

    # ASSERT (1) — the command actually ships; a documented-but-absent command is the
    # "surface nobody runs" failure in its purest form
    assert cmd.exists(), "the agent-driven bootstrap command must ship with the kit"
    text = cmd.read_text()

    # ASSERT (2) — evidence is mandatory: no citation, no record
    assert "cites evidence, or it does not exist" in text
    assert "found_by" in text, "must tell the agent where to put the citation"

    # ASSERT (3) — proposals stay repo-scoped. Claiming org scope would assert a rule is
    # true for every project, which is a human judgment about the world, not an inference
    # available from reading one codebase.
    assert '"scope": "repo:' in text

    # ASSERT (4) — nothing arrives pre-verified, because reading code is not running a
    # check. A stamp has to be earned with `okl verify`.
    assert "Nothing is `verified`" in text

    # ASSERT (5) — it proposes; it does not import. Importing is the human's decision.
    assert "Do **not** run `okl seed` yourself" in text



def test_seed_from_docs_command_ships_with_its_guard_rails(tmp_path):
    """The docs-to-records command ships, and states the rule that keeps it honest.

    Specs and plans are the highest-confidence material a team has, because a human
    already decided each line was true. They are also the easiest to mine badly: prose
    invites confident paraphrase, and a plan is mostly work items that expire the moment
    the ticket closes. A store full of expired tasks is worse than an empty one, because
    it gets injected into future tasks and believed.
    """
    # ARRANGE / ACT — stamp the kit into an empty repo
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    cmd = tmp_path / "dotclaude" / "commands" / "seed-from-docs.md"

    # ASSERT (1) — it ships; a documented-but-absent command is the surface nobody runs
    assert cmd.exists(), "the docs-to-records command must ship with the kit"
    text = cmd.read_text()

    # ASSERT (2) — the durable/expiring distinction is the whole job, so it must survive
    # any future edit to this file
    assert "outlives the work item" in text

    # ASSERT (3) — citations are mandatory and the agent is told where to put them
    assert "found_by" in text
    assert "path:line" in text

    # ASSERT (4) — it proposes, it does not import. Importing is the human's decision,
    # made after reading what was proposed.
    assert "Do **not** run `okl seed` yourself" in text

    # ASSERT (5) — the marker that makes the citation rule mechanical rather than
    # remembered is present in the template it tells the agent to emit
    assert "_proposed_by" in text


def test_shipped_workflows_are_hardened_and_ship_their_update_path(tmp_path):
    """Every workflow okl stamps into someone's repo carries the CI baseline.

    These files land in other people's repositories, so the org rule this store already
    holds — least-privilege permissions, a concurrency group, pipefail, no persisted
    credentials, actions pinned to a SHA — applies to them more strongly than to okl's
    own, not less. They satisfied none of it until a review checked.

    The dependabot config ships with them because pinning to a SHA closes one hole and
    opens a quieter one: the pin never updates, so a fix in an action never arrives.
    Shipping the hardening without the thing that maintains it is half a job.
    """
    # ARRANGE / ACT
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    workflows = sorted((tmp_path / ".github" / "workflows").glob("*.yml"))
    assert workflows, "the kit must stamp its workflows"
    # okl's drift workflow is installed by `okl init --ci`, not by scaffold, since 0.8.0
    # made it opt-in; it reaches other people's repos all the same, so it is held to the
    # same baseline from its shipped template.
    workflows.append(Path(__file__).resolve().parents[1] / "src/okl/scaffold/ci/okl-verify.yml")

    for wf in workflows:
        text = wf.read_text()
        # ASSERT (1) — least privilege, declared rather than inherited from repo defaults
        assert "permissions:" in text, f"{wf.name} declares no permissions"
        # ASSERT (2) — a superseded push should stop burning minutes
        assert "concurrency:" in text, f"{wf.name} has no concurrency group"
        # ASSERT (3) — without pipefail a green step can hide a red command in a pipeline
        assert "pipefail" in text, f"{wf.name} does not set pipefail"
        # ASSERT (4) — a read-only job must not leave a usable token in .git/config
        assert "persist-credentials: false" in text, f"{wf.name} persists credentials"
        # ASSERT (5) — every action pinned to a 40-char commit SHA. A tag is mutable, so
        # `@v5` is an unpinned dependency with access to the consumer's runner.
        for line in text.splitlines():
            if "uses:" in line and "#" in line:
                ref = line.split("uses:")[1].split("#")[0].strip()
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref), f"{wf.name}: unpinned {ref}"

    # ASSERT (6) — and the thing that keeps those pins from rotting ships too
    assert (tmp_path / ".github" / "dependabot.yml").exists(), \
        "SHA pins without an update path go stale; the dependabot config must ship with them"



def test_review_agent_soft_passes_until_it_is_configured(tmp_path, monkeypatch):
    """The headless reviewer ships, and cannot wedge merges before it is wired.

    A gate that blocks before anyone has configured it teaches people to bypass gates, so
    every unconfigured path here exits 0 and says why. It becomes blocking the moment the
    secret exists, with no second step to remember — which is the difference between this
    and the review surface it replaces, which ran only when someone thought of it.
    """
    # ARRANGE — the kit, stamped, with the reviewer and the runner both present
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    script = tmp_path / "ci" / "review-agent.sh"
    assert script.exists(), "the review runner must ship with the kit"

    def run(env_extra):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
        env.update(env_extra)
        return subprocess.run(["bash", str(script)], capture_output=True, text=True,
                              cwd=str(tmp_path), env=env)

    # ASSERT (1) — OFF by default. Installing the kit must not call anybody's API or
    # spend anybody's money, so an unset REVIEW_CMD is a soft pass that says how to opt in.
    r = run({})
    assert r.returncode == 0, r.stderr
    assert "soft pass" in r.stdout
    assert "REVIEW_CMD" in r.stdout

    # ASSERT (2) — vendor-neutral: the runner takes a COMMAND, not a provider. Naming one
    # vendor's CLI here would contradict okl being harness-agnostic and would hand every
    # consumer a bill. A command that is not installed is still a soft pass, never a
    # mysterious red build.
    r = run({"REVIEW_CMD": "definitely-not-installed -p"})
    assert r.returncode == 0, r.stderr
    assert "not on PATH" in (r.stdout + r.stderr)

    # ASSERT (3) — the verdict logic itself blocks only on must-fix. Extracted from the
    # script so the contract is tested rather than assumed; a reviewer that blocks on
    # "consider" would be ignored within a week.
    verdict = script.read_text().split("python3 -c '")[-1].rsplit("'", 1)[0]
    for payload, expected in [
        ('{"findings":[{"severity":"must-fix","file":"a","line":1,"rule":"r","finding":"f"}]}', 1),
        ('{"findings":[{"severity":"consider","file":"a","line":1,"rule":"r","finding":"f"}]}', 0),
        ('{"findings":[]}', 0),
    ]:
        p = subprocess.run([sys.executable, "-c", verdict], input=payload,
                           capture_output=True, text=True)
        assert p.returncode == expected, f"{payload} -> {p.returncode}: {p.stdout}{p.stderr}"


def test_review_agent_gives_the_reviewer_what_the_diff_cannot_and_annotates_its_findings(tmp_path):
    """The CI reviewer saw only its checklist and the diff: the repo's instructions, the knowledge
    layer's briefing and the PR's own claim never reached it, it never said what it could not
    check, and its findings sat in a log (review on #307). A stand-in reviewer records the
    prompt it was given and answers with a must-fix."""
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    # Longer than the 20,000 bytes it is given, so the cut must be said (the 2026-12-09 sweep of silent drops).
    (tmp_path / "CLAUDE.md").write_text("# rules\nRULE-MARKER: mirror files change together\n" + "pad\n" * 6000)

    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    git("add", "a.py")
    git("commit", "-qm", "change")
    prompt = tmp_path / "prompt.txt"
    fake = tmp_path / "fake-reviewer.sh"
    fake.write_text("#!/bin/bash\ncat > \"$PROMPT_OUT\"\n"
                    "echo '{\"findings\":[{\"severity\":\"must-fix\",\"file\":\"a.py\",\"line\":3,"
                    "\"rule\":\"r1\",\"finding\":\"bad, really: 100%\"}],"
                    "\"checked\":[\"c1\"],\"not_checked\":[\"n1\"]}'\n")
    fake.chmod(0o755)
    briefing = tmp_path / "briefing.md"
    briefing.write_text("BRIEFING-MARKER: pin every tool that gates CI\n")
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
           "REVIEW_CMD": str(fake), "REVIEW_BASE_REF": base, "REVIEW_PR_TITLE": "TITLE-MARKER",
           "REVIEW_PR_BODY": "what it claims" + "x" * 5000, "REVIEW_BRIEFING_FILE": str(briefing),
           "GITHUB_ACTIONS": "true", "PROMPT_OUT": str(prompt)}
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    assert r.returncode == 1, r.stdout + r.stderr          # must-fix blocks
    seen = prompt.read_text()
    for marker in ("RULE-MARKER", "BRIEFING-MARKER", "TITLE-MARKER", "A\ta.py", '"not_checked"'):
        assert marker in seen, marker
    assert "[cut here: 20000 of 24050 bytes shown; the rest is in CLAUDE.md]" in seen
    assert "[the description is cut here: 4000 of 5014 characters shown]" in seen
    assert "checked: c1" in r.stdout and "could not check: n1" in r.stdout
    assert "::error file=a.py,line=3,title=architecture review%3A r1::bad, really: 100%25" in r.stdout


@pytest.mark.parametrize("reply,code,expect", [
    # okl #363: a line of prose, then a fenced review. Stripping fences left the prose, the reply
    # failed to parse, and its findings were dropped while the job passed.
    ("I'm done reading and am writing up the review now.\n\n```json\n"
     '{"findings":[{"severity":"must-fix","file":"a.py","line":1,"rule":"r","finding":"f"}],'
     '"checked":["c"],"not_checked":[]}\n```\n', 1, "1 must-fix, 0 to consider"),
    # braces before the review are skipped; the last object with findings is the review
    ('Looked at {"a": 1} first. {"findings":[{"severity":"consider","file":"b.py","line":2,'
     '"rule":"r","finding":"f"}],"checked":[],"not_checked":[]} Done.', 0, "0 must-fix, 1 to consider"),
    # no review at all: not blocking, but a warning on the PR says there is no verdict
    ("I could not finish the review.", 0, "::warning title=architecture review::no review verdict"),
    # a reply quoting the format is not a review (CLI review): it needs all three lists
    ('Reply as {"findings":[]} when there is nothing to report.', 0,
     "::warning title=architecture review::no review verdict"),
])
def test_review_agent_finds_the_review_wherever_the_reply_puts_it(tmp_path, reply, code, expect):
    """The reviewer's JSON is read from anywhere in its reply, and a reply with none is said on the
    PR rather than passing quietly as if reviewed."""
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    def git(*args):
        return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q"); git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "a.py").write_text("x = 1\n"); git("add", "a.py"); git("commit", "-qm", "change")
    (tmp_path / "reply.txt").write_text(reply)
    fake = tmp_path / "fake-reviewer.sh"
    fake.write_text(f"#!/bin/bash\ncat >/dev/null\ncat {tmp_path / 'reply.txt'}\n"); fake.chmod(0o755)
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
           "REVIEW_CMD": str(fake), "REVIEW_BASE_REF": base, "GITHUB_ACTIONS": "true"}
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    assert r.returncode == code, r.stdout + r.stderr
    assert expect in r.stdout, r.stdout + r.stderr


def _review_repo(tmp_path, files: dict[str, str]) -> str:
    """A scaffolded repo with a base commit, then one commit writing `files`; returns the base."""
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    def git(*args):
        return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q"); git("add", "-A"); git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    git("add", "-A"); git("commit", "-qm", "change")
    return base


def _run_review(tmp_path, base, replies: list[str], **env_extra):
    """Run the runner with a stand-in reviewer that saves each prompt it gets and gives the reply for
    its turn (the last reply again past the end)."""
    (tmp_path / "replies.json").write_text(json.dumps(replies))
    fake = tmp_path / "fake-reviewer.py"
    fake.write_text("import json, sys, pathlib\n"
                    f"d = pathlib.Path({str(tmp_path)!r})\n"
                    "n = len(list(d.glob('prompt-*.txt')))\n"
                    "(d / ('prompt-%d.txt' % n)).write_text(sys.stdin.read())\n"
                    "r = json.loads((d / 'replies.json').read_text())\n"
                    "print(r[min(n, len(r) - 1)])\n")
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
           "REVIEW_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(fake))}", "REVIEW_BASE_REF": base, "GITHUB_ACTIONS": "true",
           **env_extra}
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    prompts = [(tmp_path / f"prompt-{i}.txt").read_text()
               for i in range(len(list(tmp_path.glob("prompt-*.txt"))))]
    return r, prompts


def _verdict(severity="consider", file="a.py", checked="c", not_checked=None):
    return json.dumps({"findings": [{"severity": severity, "file": file, "line": 1, "rule": "r",
                                     "finding": f"in {file}"}] if severity else [],
                       "checked": [checked], "not_checked": not_checked or []})


def test_review_agent_runs_a_reviewer_whose_interpreter_path_has_a_space(tmp_path):
    """REVIEW_CMD is read as a command line: a quoted interpreter path with a space in it stays one
    word, and so does each quoted argument. Cut at its first space and run unquoted, a reviewer in a
    folder with a space in its name (a Python under "Program Files", a clone in "My Course") was "not
    on PATH" and the review never ran, and quoting the path did not help (#579)."""
    base = _review_repo(tmp_path, {"a.py": "x = 1\n"})
    folder = tmp_path / "a folder with a space"; folder.mkdir()
    python = folder / "python3"; python.symlink_to(sys.executable)
    fake = folder / "fake reviewer.py"
    fake.write_text("import json, sys\n"
                    f"open({str(tmp_path / 'argv.json')!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                    "sys.stdin.read()\n"
                    f"print({_verdict()!r})\n")
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path), "REVIEW_BASE_REF": base,
           "REVIEW_CMD": f"{shlex.quote(str(python))} {shlex.quote(str(fake))} --model 'two words'"}
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    assert r.returncode == 0 and "0 must-fix, 1 to consider" in r.stdout, r.stdout + r.stderr
    assert json.loads((tmp_path / "argv.json").read_text()) == ["--model", "two words"]
    # A relative path is the repository's, though the reviewer runs from a clean room elsewhere.
    (tmp_path / "argv.json").unlink()
    env["REVIEW_CMD"] = f"'./{folder.name}/python3' {shlex.quote(str(fake))} relative"
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    assert r.returncode == 0 and "0 must-fix, 1 to consider" in r.stdout, r.stdout + r.stderr
    assert json.loads((tmp_path / "argv.json").read_text()) == ["relative"]
    # A command line that cannot be read is said, and passes softly as one not installed does.
    env["REVIEW_CMD"] = "python3 'unbalanced"
    r = subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,
                       text=True, cwd=str(tmp_path), env=env)
    assert r.returncode == 0 and "cannot be read as a command line" in r.stderr, r.stdout + r.stderr


def test_review_agent_reviews_a_long_diff_in_parts_and_merges_them(tmp_path):
    """A diff past one part's lines goes to several fresh reviews, one part each, never cut silently;
    their findings are merged. On okl's own pull requests the old single cut at 4,000 lines left the
    code after it unreviewed on two changes in one week."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big, "c.py": big})
    r, prompts = _run_review(tmp_path, base, [_verdict(file="a.py", checked="c1"),
                                              _verdict("must-fix", file="b.py", checked="c2"),
                                              _verdict(None, checked="c3")], REVIEW_MAX_LINES="20")
    assert len(prompts) == 3, r.stdout + r.stderr
    assert [f"PART {i} OF 3" in p for i, p in enumerate(prompts, 1)] == [True, True, True]
    assert ["+++ b/a.py" in p for p in prompts] == [True, False, False]
    assert ["+++ b/c.py" in p for p in prompts] == [False, False, True]
    assert r.returncode == 1 and "1 must-fix, 1 to consider" in r.stdout          # merged across parts
    assert "checked: c1; c2; c3" in r.stdout
    # Every part's prompt carries the reviewer's checklist. Built inside the clean room, the
    # prompt lost it: the agent file is found by a repo-relative path (okl #490's own review).
    agent = next(p for p in tmp_path.rglob("architecture-reviewer.md") if ".git" not in p.parts)
    assert all(agent.read_text().strip() in p for p in prompts)
    assert "No such file" not in r.stderr, r.stderr


def test_review_agent_shows_a_file_longer_than_a_part_up_to_the_limit_and_says_so(tmp_path):
    """One file's diff longer than a part is shown up to the limit, and the reviewer is told how much
    is not shown and to read the rest in the repository, rather than the rest vanishing."""
    base = _review_repo(tmp_path, {"a.py": "".join(f"line {i}\n" for i in range(60))})
    r, prompts = _run_review(tmp_path, base, [_verdict(None)], REVIEW_MAX_LINES="20")
    assert len(prompts) == 1 and r.returncode == 0, r.stdout + r.stderr
    shown = prompts[0].split("--- DIFF UNDER REVIEW")[1].split("--- END DIFF ---")[0]
    assert "+line 10" in shown and "+line 59" not in shown
    assert "more lines of a.py are not shown: read the file in the repository]" in shown


def test_review_agent_with_no_review_in_any_part_has_no_verdict_and_says_so(tmp_path):
    """When no part's reply holds a review, the change has no verdict: it does not block, but the
    PR gets a warning, so a green check is not read as a review."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big})
    r, prompts = _run_review(tmp_path, base, ["I could not finish."], REVIEW_MAX_LINES="20")
    assert len(prompts) == 2 and r.returncode == 0, r.stdout + r.stderr
    assert "::warning title=architecture review::no review verdict" in r.stdout
    assert "must-fix" not in r.stdout.split("::warning")[0]


def test_review_agent_keeps_a_failed_calls_exit_status_and_error_output(tmp_path):
    """A reviewer call that fails says why only on its stderr. Discarded, a part had no review and no
    cause (review of okl #490): the exit status and the last error line are named under not_checked,
    and with no review at all, the end of each failed call's error output reaches the log."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big})
    fail = tmp_path / "fail.py"
    fail.write_text("import sys, pathlib\n"
                    f"d = pathlib.Path({str(tmp_path)!r})\n"
                    "n = len(list(d.glob('call-*')))\n"
                    "(d / ('call-%d' % n)).write_text(sys.stdin.read())\n"
                    f"print({_verdict(None, checked='c1')!r}) if n == 0 else None\n"
                    "if n: print('Error: credit balance too low', file=sys.stderr); sys.exit(3)\n")
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
           "REVIEW_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(fail))}", "REVIEW_BASE_REF": base, "GITHUB_ACTIONS": "true",
           "REVIEW_MAX_LINES": "20"}
    run = lambda: subprocess.run(["bash", str(tmp_path / "ci" / "review-agent.sh")], capture_output=True,  # noqa: E731
                                 text=True, cwd=str(tmp_path), env=env)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "part 2 of 2: the reviewer gave no review (it exited 3: Error: credit balance too low)" in r.stdout
    # Every call fails: no verdict, and each failure's cause in the log.
    for f in tmp_path.glob("call-*"):
        f.unlink()
    (tmp_path / "call-x").write_text("")      # every call from here on is past the first, so fails
    r = run()
    assert r.returncode == 0 and "no review verdict" in r.stdout
    assert "the call for part 1 exited 3" in r.stderr and "credit balance too low" in r.stderr, r.stderr
    # Error output that is not UTF-8 costs the other part nothing: read as such, it raised, the merge
    # failed in silence, and part 1's review was thrown away (review of okl #492).
    fail.write_text(fail.read_text().replace(
        "print('Error: credit balance too low', file=sys.stderr)",
        "sys.stderr.buffer.write(b'Error: \\xff\\xfe bytes\\n'); sys.stderr.flush()"))
    for f in tmp_path.glob("call-*"):
        f.unlink()
    r = run()
    assert r.returncode == 0 and "checked: c1" in r.stdout, r.stdout + r.stderr
    assert "part 2 of 2: the reviewer gave no review (it exited 3: Error:" in r.stdout


def test_review_agent_names_what_it_did_not_review_past_its_parts(tmp_path):
    """Parts past REVIEW_MAX_PARTS are not sent: their files are named in the log, on the PR and
    under not_checked, so a green check is never read as a review of them."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big, "c.py": big})
    r, prompts = _run_review(tmp_path, base, [_verdict(None)], REVIEW_MAX_LINES="20", REVIEW_MAX_PARTS="2")
    assert len(prompts) == 2 and r.returncode == 0
    assert "not reviewed, past 2 part(s) of 20 lines: c.py" in r.stdout
    assert "::warning title=architecture review::not reviewed, past REVIEW_MAX_PARTS: c.py" in r.stdout
    assert "could not check: not reviewed, past REVIEW_MAX_PARTS: c.py" in r.stdout


def test_review_agent_names_a_file_git_quoted_past_its_parts(tmp_path):
    """The files past the last part were named by a pattern over each header line, so a path git quoted came
    out "?" and nobody could tell which file went unreviewed (found with okl #614)."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big, "caf\u00e9.py": big})
    r, prompts = _run_review(tmp_path, base, [_verdict(None)], REVIEW_MAX_LINES="20", REVIEW_MAX_PARTS="2")
    assert len(prompts) == 2 and r.returncode == 0
    assert "not reviewed, past 2 part(s) of 20 lines: caf\u00e9.py" in r.stdout, r.stdout


def test_review_agent_names_a_quoted_file_whole_when_git_keeps_its_non_ascii_bytes(tmp_path):
    """With core.quotePath false git writes caf\u00e9 as it is inside quotes it still uses for a quote in the
    name. The name was read through ASCII, so the file past the parts was named with ? for its \u00e9, a file
    that does not exist (the CodeRabbit sweep before 0.24.1)."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big, 'caf\u00e9 "q".py': big})
    r, _ = _run_review(tmp_path, base, [_verdict(None)], REVIEW_MAX_LINES="20", REVIEW_MAX_PARTS="2",
                       GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.quotePath", GIT_CONFIG_VALUE_0="false")
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'not reviewed, past 2 part(s) of 20 lines: caf\u00e9 "q".py' in r.stdout, r.stdout


def test_review_agent_reviews_a_diff_that_is_not_utf8(tmp_path):
    """A changed file in another encoding ended the split into parts with a traceback: no part was
    written, and the loop ran on the unmatched pattern (CodeRabbit's sweep before 0.20.0). The bytes
    are replaced and the change is reviewed."""
    base = _review_repo(tmp_path, {"a.py": "x = 1\n"})
    (tmp_path / "latin.py").write_bytes(b"caf\xe9 = 1  # LATIN-MARKER\n")
    for args in (["add", "latin.py"], ["-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "latin"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    r, prompts = _run_review(tmp_path, base, ['{"findings":[],"checked":["c"],"not_checked":[]}'])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 must-fix, 0 to consider" in r.stdout
    assert len(prompts) == 1
    assert "LATIN-MARKER" in prompts[0]


def test_review_agent_with_no_part_to_send_has_no_verdict_and_calls_no_reviewer(tmp_path):
    """A diff that yields no part once sent the reviewer an empty prompt built from an unmatched file
    pattern. It is now no review, said as a warning on the pull request, with no call made."""
    base = _review_repo(tmp_path, {"a.py": "x = 1\n"})
    r, prompts = _run_review(tmp_path, base, [_verdict(None)], REVIEW_MAX_PARTS="0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert prompts == []
    assert "::warning title=architecture review::no review verdict" in r.stdout
    assert "must-fix" not in r.stdout


def test_review_agent_leaves_data_files_out_of_the_diff_but_lists_them(tmp_path):
    """A lockfile is listed for the reviewer to open, not sent as diff lines; so is a pattern the repo
    names in REVIEW_EXCLUDE."""
    base = _review_repo(tmp_path, {"a.py": "x = 1\n", "uv.lock": "LOCK-LINE\n" * 50,
                                   "receipt.json": "RECEIPT-LINE\n" * 50})
    r, prompts = _run_review(tmp_path, base, [_verdict(None)],
                             REVIEW_EXCLUDE="*.lock receipt.json")
    assert len(prompts) == 1 and r.returncode == 0, r.stdout + r.stderr
    p = prompts[0]
    assert "LOCK-LINE" not in p and "RECEIPT-LINE" not in p and "+++ b/a.py" in p
    left = p.split("--- LEFT OUT OF THE DIFF AS DATA")[1].split("--- DIFF UNDER REVIEW")[0]
    assert "uv.lock" in left and "receipt.json" in left
    assert "left out as data: 2 file(s)" in r.stdout


def test_review_agent_hands_the_reviewer_the_ci_results_and_counts_a_silent_part(tmp_path):
    """The reviewer cannot run code while a token is in its environment, so the change's CI results
    reach it as input; and a part whose reply holds no review is said, not passed over."""
    big = "".join(f"line {i}\n" for i in range(12))
    base = _review_repo(tmp_path, {"a.py": big, "b.py": big})
    results = tmp_path / "ci-results.md"
    results.write_text("tests-other-pythons (3.13): failure\nFAILED tests/test_x.py::test_y\n")
    r, prompts = _run_review(tmp_path, base, [_verdict(None, checked="c1"), "I could not finish."],
                             REVIEW_MAX_LINES="20", REVIEW_CI_RESULTS_FILE=str(results))
    assert all("FAILED tests/test_x.py::test_y" in p for p in prompts)
    assert "a failure the change caused is must-fix" in prompts[0]
    assert "a test that would pass" in prompts[0] and "on broken code" in prompts[0]
    assert r.returncode == 0 and "could not check: part 2 of 2: the reviewer gave no review" in r.stdout


def test_no_workflow_runs_a_pull_requests_code_with_the_base_repos_secrets():
    """`pull_request_target` and `workflow_run` run with the base repository's secrets and a write
    token, on a pull request from anyone, fork included; a workflow that then checks out or runs the
    pull request's code hands both to it (lesson seed:ci-security:gha_pwn_request). okl's own
    workflows and the ones it installs use `pull_request`, which gives a fork none, and the review jobs
    rely on that: on a fork's pull request they soft-pass with no secret to leak. A comment may name
    either event; a trigger may not. The tracked files are read, not the working tree, so a stray
    or half-edited file answers no differently than main would (CLAUDE.md), and GitHub runs `.yaml`
    workflows as well as `.yml`."""
    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True,
                             check=True).stdout.split("\0")
    workflows = [rel for rel in tracked
                 if re.fullmatch(r"(\.github/workflows|ci|src/okl/scaffold/ci)/[^/]+\.ya?ml", rel)]
    assert len(workflows) >= 6, workflows
    for rel in workflows:
        text = subprocess.run(["git", "-C", str(root), "show", f":{rel}"], capture_output=True, text=True,
                              encoding="utf-8", check=True).stdout      # as git holds it, not as the tree has it
        code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        found = re.findall(r"\b(pull_request_target|workflow_run)\b", code)
        assert not found, f"{rel} triggers on {found[0]}"


def test_stored_data_never_reaches_a_shell():
    """Data from the store reaches subprocesses list-form; only a typed arg may be shelled.

    The rule this guards is "never let stored data reach a shell" — record fields are
    attacker-influenced in a shared layer, and `drift` feeds file globs straight from a
    record into git. The distinction that matters is the SOURCE of the string, not the
    presence of `shell=True`: `okl verify --run` shells a command the operator just typed,
    which is its documented purpose and no escalation. A blanket "no shell=True anywhere"
    check fails on that legitimate call site and tests a stricter claim than the rule makes
    — it did, which is why this test exists in this shape.
    """
    root = Path(__file__).resolve().parents[1]
    src = root / "src" / "okl"

    # ASSERT (1) — the stored globs go to git as list items, after a `--` guard so a glob
    # beginning with a dash can never be read as a git option.
    # Every git call that takes them puts them after `--`: the walk, the per-rule log and diff
    # (*key), the shared diff (*sorted(...)); tests/test_drift_one_walk.py passes a hostile one.
    drift = (src / "drift.py").read_text()
    calls = [ln for ln in drift.splitlines() if re.search(r"\*(key\]|sorted\()", ln)]
    assert len(calls) >= 4 and all('"--", *' in ln for ln in calls), \
        f"drift lost its list-form/-- guard on stored globs: {calls}"

    # ASSERT (2) — exactly one shell=True in the package, and it is verify running the
    # operator's own --run. A second one is a new hazard and must be justified here.
    shelled = [f"{p.name}:{i}" for p in src.rglob("*.py")
               for i, line in enumerate(p.read_text().splitlines(), 1)
               if "shell=True" in line]
    assert len(shelled) == 1 and shelled[0].startswith("verification.py:"), \
        f"unexpected shell=True: {shelled}"
    assert "subprocess.Popen(args.run, shell=True" in (src / "cli" / "verification.py").read_text()
    # ...and only these reach it: verify (a command the person typed, or reverify's, which the
    # person confirmed) and on-edit (a command the person approved by its exact text, #435). A
    # third caller hands a command to the shell and must be justified here.
    callers = sorted(f"{p.name}:{i}" for p in src.rglob("*.py")
                     for i, line in enumerate(p.read_text().splitlines(), 1)
                     if "_run_check(" in line and "def _run_check(" not in line)
    assert [c.split(":")[0] for c in callers] == ["on_edit.py", "verification.py"], callers

    # ASSERT (3) — the remote path can never trigger execution: /verify accepts EVIDENCE
    # already produced by a local run, and the commit it ran at, never a command for the
    # server to execute. If this ever takes a `run` field, a token holder gets RCE on the
    # shared layer.
    service = (src / "service.py").read_text()
    assert "core.verify(_store, req.id, req.evidence, req.commit)" in service
    assert "shell" not in service, "the service must never shell out"

    # ASSERT (4) — that commit is stored data that later reaches `git diff` (#102), so it
    # is refused unless it is a hex object name, both where it is written and where it is
    # used: a shared store or a committed snapshot holds whatever someone put there.
    assert 're.fullmatch(r"[0-9a-f]{7,64}", commit)' in (src / "core.py").read_text()
    assert "_COMMIT.fullmatch(commit)" in drift


def test_shipped_drift_step_warns_when_nothing_was_checked():
    """The shipped CI step maps okl's exit codes onto a job result, and that mapping is
    part of the contract: drift must fail the job, but "did not run" must be SAID -- as a
    warning annotation -- rather than passing silently or blocking every PR.

    Before #21 the step was `okl drift --gate`, which on a store-less runner checked
    nothing and passed. Run the step's own shell against a stub `okl` for each exit code.
    """
    # Read as text, like the other workflow tests: PyYAML is not a test dependency here,
    # and importing it made this test pass on the machine that had it and fail in CI.
    root = Path(__file__).resolve().parents[1]
    lines = (root / "ci" / "okl-verify.yml").read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if "- name: Drift gate" in ln)
    run_at = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run_at + 1]) - len(lines[run_at + 1].lstrip())
    block = []
    for ln in lines[run_at + 1:]:
        if ln.strip() and len(ln) - len(ln.lstrip()) < indent:
            break
        block.append(ln[indent:])
    body = "\n".join(block)
    assert "okl drift --gate" in body, "extracted the wrong block"

    # (okl exit, the job's store, expected step exit, expect the warning?)
    # With a store configured, exit 2 is an outage or a misconfiguration, and turning it
    # into a warning hid it behind green (found in review). A committed okl-drift.json IS
    # that store (#36): it must be passed to okl, and its exit 2 must fail too. Each case
    # runs in its own repo, so this repo's own snapshot cannot leak into the "absent" rows.
    cases = [(0, "absent", 0, False), (1, "absent", 1, False), (2, "absent", 0, True),
             (0, "service", 0, False), (1, "service", 1, False), (2, "service", 2, False),
             (0, "snapshot", 0, False), (1, "snapshot", 1, False), (2, "snapshot", 2, False)]
    base = {k: v for k, v in os.environ.items() if k not in ("OKL_SERVICE_URL", "OKL_DATABASE_URL")}
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    for okl_code, store, want_code, want_warning in cases:
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d) / "bin" / "okl"
            stub.parent.mkdir()
            stub.write_text(f'#!/bin/sh\necho "okl $*" > "{d}/args"\nexit {okl_code}\n')
            stub.chmod(0o755)
            env = {**base, "PATH": f"{stub.parent}:{os.environ['PATH']}"}
            subprocess.run(["git", "init", "-q", d], check=True)
            if store == "service":
                env["OKL_SERVICE_URL"] = "https://store.example"
            if store == "snapshot":
                (Path(d) / "okl-drift.json").write_text("{}\n")
                subprocess.run([*git, "-C", d, "add", "okl-drift.json"], check=True)
                subprocess.run([*git, "-C", d, "commit", "-qm", "s"], check=True)
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True,
                               text=True, env=env, cwd=d)
            called = (Path(d) / "args").read_text()
        label = f"okl exit {okl_code}, store {store}"
        assert r.returncode == want_code, f"{label} -> step exit {r.returncode}"
        assert ("--snapshot okl-drift.json" in called) == (store == "snapshot"), label
        assert ("::warning title=Drift not checked" in r.stdout) == want_warning, label


def test_the_old_distribution_name_is_swept_and_still_installable():
    """0.6.0 renamed the distribution org-knowledge-layer -> observed-knowledge-ledger.

    The last rename (okl -> org-knowledge-layer) left a CI step grepping for the old name,
    which silently took its fallback branch: a rename sweeps the thing renamed, not the
    checks that test for it. So the old name is held to an explicit allowlist across the
    tracked files, and the redirect package must offer every extra the real one does,
    or `pip install "org-knowledge-layer[mcp]"` would quietly install without the extra.
    """
    root = Path(__file__).resolve().parents[1]
    allowed = {
        "CHANGELOG.md",                                  # history
        "README.md",                                     # "(formerly org-knowledge-layer)"
        ".github/workflows/publish.yml",                 # builds the redirect release
        "packaging/org-knowledge-layer/pyproject.toml",  # the redirect itself
        "packaging/org-knowledge-layer/README.md",
        "tests/test_scaffold.py",                        # this test
        "evals/realwork/tasks.jsonl",                    # issues frozen as written (REPORT §4al)
        "evals/realwork/path-triggers.jsonl",            # drafts naming the redirect package's real path (§4an)
        "evals/review-graded-4bj.json",                  # files past changes touched, frozen (§4bj)
        "evals/review-model-4bu.json",                   # the same changes' files, rendered again for §4bu
        "evals/review-model-4bw.json",                   # the same, rendered with this repo's interests for §4bw
    }
    tracked = subprocess.run(["git", "-C", str(root), "grep", "-l", "org-knowledge-layer"],
                             capture_output=True, text=True).stdout.split()
    # Eval receipts are history too: a record of what a run saw. REPORT §4af's breaks of the
    # package-name lessons wrote the old name on purpose, and its judges quote them.
    tracked = [f for f in tracked if not f.startswith("evals/results/")]
    assert set(tracked) <= allowed, f"old name outside the allowlist: {set(tracked) - allowed}"

    new = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    old = tomllib.loads((root / "packaging/org-knowledge-layer/pyproject.toml").read_text())["project"]
    assert new["name"] == "observed-knowledge-ledger"
    assert old["dependencies"] == [f"{new['name']}>={old['version']}"]
    wanted = {e for e in new["optional-dependencies"] if e != "dev"}
    assert set(old["optional-dependencies"]) == wanted
    for extra, deps in old["optional-dependencies"].items():
        assert deps == [f"{new['name']}[{extra}]>={old['version']}"], extra
    # pipx exposes only the named package's own commands, so the redirect must declare
    # `okl` itself or `pipx install org-knowledge-layer` refuses to install. Only `okl`:
    # the package's second command is named after the NEW distribution, for uvx.
    assert old.get("scripts") == {"okl": new["scripts"]["okl"]}, "the redirect must provide the okl command"


def test_doctor_names_memory_tools_beside_okl_and_changes_nothing(tmp_path):
    """#40: installed next to okl, the popular memory tools collide at the hooks and
    nobody is told. `okl doctor` (and `okl init`) name each one found and how it collides.

    Plugins are matched on their exact plugin name, so `ecc` does not match `necc`; a
    disabled plugin is not reported; hand-registered hooks are matched on their command;
    okl's own hooks are never reported; an unreadable settings file is skipped, not fatal.
    """
    import json
    import subprocess
    import sys

    from okl import coexist

    proj, home = tmp_path / "proj", tmp_path / "home"
    (proj / ".claude").mkdir(parents=True); (home / ".claude").mkdir(parents=True)

    def okl(*a):
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
        env.pop("CLAUDE_CONFIG_DIR", None)
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True,
                              text=True, cwd=proj, env=env)

    # Nothing but okl's own wiring: nothing to report, exit 0.
    own = {"hooks": {"Stop": [{"hooks": [{"type": "command",
                                          "command": ".claude/hooks/stop-okl-encode.sh"}]}]}}
    (proj / ".claude" / "settings.json").write_text(json.dumps(own))
    (home / ".claude" / "settings.json").write_text("{ not json")
    assert coexist.detect(proj, home) == []
    r = okl("doctor")
    assert r.returncode == 0 and "no known agent-memory tool" in r.stdout, r.stdout + r.stderr

    # Near-miss names and a disabled plugin are not findings.
    (home / ".claude" / "settings.json").write_text(json.dumps(
        {"enabledPlugins": {"necc@x": True, "ecc-extras@y": True, "agentmemory@agentmemory": False}}))
    assert coexist.detect(proj, home) == []

    # A plugin enabled for the user, and a hook registered by hand in the project.
    user = {"enabledPlugins": {"claude-mem@thedotmack": True, "ecc@ecc": True}}
    project = {"hooks": {**own["hooks"], "SessionStart": [{"hooks": [
        {"type": "command", "command": "bd prime --hook-json"}]}]}}
    (home / ".claude" / "settings.json").write_text(json.dumps(user))
    (proj / ".claude" / "settings.json").write_text(json.dumps(project))
    before = {p: p.read_bytes() for p in (home / ".claude").iterdir()}
    before.update({p: p.read_bytes() for p in (proj / ".claude").iterdir()})

    assert [f.tool.name for f in coexist.detect(proj, home)] == ["claude-mem", "ECC", "beads"]
    r = okl("doctor")
    assert r.returncode == 1, "a tool found is a finding: exit 1"
    assert "claude-mem" in r.stdout and "plugin `claude-mem` enabled" in r.stdout
    assert "SessionStart hook `bd prime --hook-json`" in r.stdout
    assert "runs again" in r.stdout and "Nothing was changed" in r.stdout
    after = {p: p.read_bytes() for p in list((home / ".claude").iterdir())
             + list((proj / ".claude").iterdir())}
    assert after == before, "doctor must never edit another tool's configuration"

    # And `okl init` says so at install time, when someone is reading its output.
    r = okl("init", "--repo", "r")
    assert r.returncode == 0 and "3 agent-memory tool(s) installed beside okl" in r.stdout


def test_doctor_reads_settings_the_way_claude_code_resolves_them(tmp_path, monkeypatch):
    """#44 review: doctor must resolve settings as Claude Code does, or it reports a tool
    that is off, misses one that is on, or crashes on a file it could have skipped.

    - project-local settings override user settings for the same plugin key;
    - CLAUDE_CONFIG_DIR, when set, is where the user settings live, not ~/.claude;
    - a malformed `hooks` value is skipped, and the rest of the file still counts;
    - settings are decoded as UTF-8 whatever the platform's default encoding.
    """
    import json

    from okl import coexist

    proj, home, cfgdir = tmp_path / "proj", tmp_path / "home", tmp_path / "cfg"
    for d in (proj / ".claude", home / ".claude", cfgdir):
        d.mkdir(parents=True)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    # A plugin on for the user, switched off for this project: not a finding.
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"claude-mem@thedotmack": True}}))
    (proj / ".claude" / "settings.local.json").write_text(
        json.dumps({"enabledPlugins": {"claude-mem@thedotmack": False}}))
    assert coexist.detect(proj, home) == []

    # CLAUDE_CONFIG_DIR moves the user settings; ~/.claude is then not the user layer.
    (proj / ".claude" / "settings.local.json").unlink()
    (cfgdir / "settings.json").write_text(json.dumps({"enabledPlugins": {"ecc@ecc": True}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfgdir))
    assert [f.tool.name for f in coexist.detect(proj, home)] == ["ECC"]
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")

    # A malformed hooks value does not hide the plugin in the same file, or crash.
    (home / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"Stop": [{"hooks": 1}], "SessionStart": "x"},
         "enabledPlugins": {"agentmemory@agentmemory": True}}))
    assert [f.tool.name for f in coexist.detect(proj, home)] == ["agentmemory"]

    # UTF-8 settings with non-ASCII text, read under a non-UTF-8 default encoding.
    (home / ".claude" / "settings.json").write_bytes(json.dumps(
        {"note": "caf\u00e9 \u2014 \u6771\u4eac", "enabledPlugins": {"beads@beads-marketplace": True}},
        ensure_ascii=False).encode("utf-8"))
    # Simulate a platform whose default text encoding is not UTF-8, at the call doctor makes.
    real_read_text = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, encoding=None, errors=None:
                        real_read_text(self, encoding=encoding or "ascii", errors=errors))
    assert [f.tool.name for f in coexist.detect(proj, home)] == ["beads"]


def test_hooks_step_aside_in_a_repo_okl_was_never_set_up_in(tmp_path):
    """okl's plugin is installed per user, so its hooks run in every repo the user opens.
    In a repo never set up with `okl init` the pre-task hook blocked every prompt as "OKL
    NOT CONFIGURED", and the Stop hook asked what was learned of a repo with no store.
    Found by a docs audit before any user hit it. Unenrolled + a named project = no-op;
    an enrolled repo whose okl fails still blocks.
    """
    import json
    import shutil
    import sys
    if shutil.which("git") is None:
        pytest.skip("git not available")
    hooks = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    src = str(Path(__file__).resolve().parents[1] / "src")
    other = tmp_path / "some-other-repo"; other.mkdir(); markers = tmp_path / "m"; markers.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "dirty.txt").write_text("uncommitted change")   # the Stop hook's trigger
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(markers),
           "PYTHONPATH": src, "OKL_BIN": f"{sys.executable} -m okl",
           "CLAUDE_PROJECT_DIR": str(other)}

    def hook(name, payload, **extra):
        return subprocess.run(["bash", str(hooks / name)], cwd=other, text=True,
                              input=json.dumps(payload), capture_output=True, env={**env, **extra})

    # Unenrolled repo, project named: every hook is a silent no-op.
    r = hook("userpromptsubmit-okl-check.sh", {"prompt": "fix the login page"})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.returncode, r.stderr)
    r = hook("stop-okl-encode.sh", {"session_id": "u1", "stop_hook_active": False})
    assert let_through(r) and r.stdout == "" and r.stderr == "", (r.stdout, r.stderr)
    r = hook("posttooluse-okl-read.sh", {"session_id": "u1", "tool_name": "Read",
                                         "tool_input": {"file_path": str(other / "dirty.txt")}})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.returncode, r.stderr)
    r = hook("sessionstart-okl-forget.sh", {"session_id": "u1", "source": "compact"})
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.returncode, r.stderr)
    # Enrolled, but okl cannot run: still fail-closed.
    (other / ".okl").mkdir(); (other / ".okl" / "config.json").write_text('{"repo": "o"}')
    r = hook("userpromptsubmit-okl-check.sh", {"prompt": "fix the login page"},
             OKL_BIN=str(tmp_path / "gone" / "okl"), PATH="/usr/bin:/bin", PYTHONPATH="")
    assert blocked(r), (r.returncode, r.stderr)


@pytest.mark.parametrize("older_git", [False, True], ids=["this-git", "a-git-older-than-2.31"])
def test_hooks_in_a_worktree_use_the_main_checkouts_config_and_pinned_okl(tmp_path, older_git):
    """git ignores .okl/, so a worktree beside the checkout has no config, and a session started in one
    found none by walking up: every hook stepped aside as if the repo had never been set up, though okl
    itself reads the main checkout's config there since #492. Each hook now finds it the same way, runs
    the okl it pins, and runs it in the worktree, as does git's pre-push hook. A worktree of a checkout
    never set up still steps aside.

    Under a git older than 2.31 the same holds (#510). The hooks asked with `--path-format=absolute`,
    which that git does not know and prints back as a line of its answer, so they read two lines,
    found no config and stepped aside: no briefing, no question at the stop, no edit checks. The
    suite's git was newer, so this test passed. It now also runs under a git that answers the old way."""
    import json
    import shlex
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git not available")
    hooks = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    checkout, wt, markers = tmp_path / "main", tmp_path / "wt", tmp_path / "m"
    checkout.mkdir(); markers.mkdir()
    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    (checkout / "a.py").write_text("a = 1\n"); (checkout / ".gitignore").write_text(".okl/\n")
    subprocess.run([*git, "-C", str(checkout), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(checkout), "commit", "-qm", "a"], check=True)
    subprocess.run([*git, "-C", str(checkout), "worktree", "add", "-q", "-b", "w", str(wt)], check=True)
    (wt / "a.py").write_text("a = 2\n")      # work in the worktree, for the Stop hook
    log = tmp_path / "okl-calls.log"
    fake = tmp_path / "pinned" / "okl"; fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\n[ "$1" = --version ] && exit 0\necho "$PWD|$*" >> "{log}"\nexit 0\n')
    fake.chmod(0o755)
    (checkout / ".okl").mkdir()
    (checkout / ".okl" / "config.json").write_text(json.dumps({"repo": "m", "okl_bin": str(fake), "on_edit": {}}))
    path = "/usr/bin:/bin"
    if older_git:
        stand_in = tmp_path / "older-git"; stand_in.mkdir()
        (stand_in / "git").write_text(
            "#!/bin/sh\n"
            'for a in "$@"; do case "$a" in --path-format=*) echo "$a";; esac; done\n'
            'n=$#; i=0\n'
            'while [ $i -lt $n ]; do a=$1; shift; i=$((i+1)); case "$a" in --path-format=*) ;; *) set -- "$@" "$a";; esac; done\n'
            f'exec {shlex.quote(shutil.which("git"))} "$@"\n')
        (stand_in / "git").chmod(0o755)
        path = f"{stand_in}:{path}"
        probe = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=wt,
                               env={"PATH": path, "HOME": str(tmp_path)}, capture_output=True, text=True).stdout
        assert probe.startswith("--path-format=absolute\n"), "the stand-in must answer as the older git does"
    # No okl on PATH and none importable: only the pin in the main checkout's config can be run.
    env = {"PATH": path, "HOME": str(tmp_path), "TMPDIR": str(markers), "CLAUDE_PROJECT_DIR": str(wt)}

    def run(name: str, payload: dict | None) -> list[str]:
        before = log.read_text().splitlines() if log.exists() else []
        script = hooks.parent / "git-hooks" / name if name == "pre-push" else hooks / name
        subprocess.run(["bash", str(script)], cwd=wt, text=True, capture_output=True, timeout=60,
                       input=json.dumps(payload) if payload is not None else "", env=env)
        return (log.read_text().splitlines() if log.exists() else [])[len(before):]

    calls = {
        "userpromptsubmit-okl-check.sh": run("userpromptsubmit-okl-check.sh", {"prompt": "fix the login page"}),
        "stop-okl-encode.sh": run("stop-okl-encode.sh", {"session_id": "w1", "stop_hook_active": False}),
        "posttooluse-okl-read.sh": run("posttooluse-okl-read.sh", {"session_id": "w1", "tool_name": "Read",
                                                                   "tool_input": {"file_path": str(wt / "a.py")}}),
        "posttooluse-okl-edit.sh": run("posttooluse-okl-edit.sh", {"session_id": "w1", "tool_name": "Edit",
                                                                   "tool_input": {"file_path": str(wt / "a.py")}}),
        "sessionstart-okl-forget.sh": run("sessionstart-okl-forget.sh", {"session_id": "w1", "source": "compact"}),
        "okl-mcp.sh": run("okl-mcp.sh", None),
        "pre-push": run("pre-push", None),     # git's hook, which `okl init --git-hook` installs
    }
    for name, lines in calls.items():
        assert lines, f"{name} stepped aside in a worktree of a set-up checkout"
        for line in lines:
            assert os.path.realpath(line.split("|", 1)[0]) == os.path.realpath(wt), (name, line)
    # A worktree of a checkout never set up: the hooks step aside, and okl is never called.
    shutil.rmtree(checkout / ".okl")
    env["PATH"] = f"{path}:{fake.parent}"
    assert run("userpromptsubmit-okl-check.sh", {"prompt": "fix the login page"}) == []


def test_the_mcp_server_starts_without_the_shells_path(tmp_path):
    """#206: .mcp.json named a bare `okl`, so a session launched from an IDE, with
    PATH=/usr/bin:/bin, failed with ENOENT and had no okl tools, while its hooks worked. The
    entry now starts the launcher, which finds okl in the hooks' layers from the project
    the agent harness names, wherever the server was started."""
    import shutil

    from okl.cli.install import MCP_ENTRY
    root = Path(__file__).resolve().parents[1]
    proj, elsewhere = tmp_path / "proj", tmp_path / "elsewhere"
    (proj / ".okl").mkdir(parents=True); elsewhere.mkdir()
    (proj / ".claude" / "hooks").mkdir(parents=True)
    shutil.copy2(root / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh",
                 proj / ".claude" / "hooks")
    # An okl that is on no PATH: it starts (--version), and says what it was asked and from where.
    fake = tmp_path / "bin" / "okl"; fake.parent.mkdir()
    fake.write_text('#!/bin/sh\n[ "$1" = --version ] && exit 0\necho "args=$* cwd=$PWD"\n'); fake.chmod(0o755)
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": str(fake)}))
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(proj)}

    def start(entry, **extra):
        return subprocess.run([entry["command"], *entry.get("args", [])], cwd=elsewhere, env={**env, **extra},
                              capture_output=True, text=True, timeout=30)

    # The entry okl init writes, as Claude Code spawns it: the pinned okl, in the project.
    r = start(MCP_ENTRY)
    assert r.returncode == 0 and r.stdout.strip() == f"args=mcp cwd={proj}", (r.stdout, r.stderr)
    # A pin that exists but cannot start (its interpreter went with its venv) gives way to the
    # next layer, here okl on PATH, as in the prompt hook (review on #310).
    stale = tmp_path / "old-venv" / "okl"; stale.parent.mkdir()
    stale.write_text("#!/gone/python\n"); stale.chmod(0o755)
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": str(stale)}))
    r = start(MCP_ENTRY, PATH=f"/usr/bin:/bin:{fake.parent}")
    assert r.returncode == 0 and r.stdout.strip() == f"args=mcp cwd={proj}", (r.stdout, r.stderr)
    # So does one that starts but cannot serve: an okl installed without the [mcp] extra.
    bare = tmp_path / "no-extra" / "okl"; bare.parent.mkdir()
    bare.write_text('#!/bin/sh\necho "OKL: the MCP SDK is not installed" >&2; exit 2\n'); bare.chmod(0o755)
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": str(bare)}))
    r = start(MCP_ENTRY, PATH=f"/usr/bin:/bin:{fake.parent}")
    assert r.returncode == 0 and r.stdout.strip() == f"args=mcp cwd={proj}", (r.stdout, r.stderr)
    # No python3 on the PATH: the pin is read without it, as okl init writes the config.
    tools = tmp_path / "tools"; tools.mkdir()
    for t in ("bash", "sed", "dirname"):
        (tools / t).symlink_to(shutil.which(t))
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": str(fake)}, indent=2))
    r = start(MCP_ENTRY, PATH=str(tools), PYTHONPATH="")
    assert r.returncode == 0 and r.stdout.strip() == f"args=mcp cwd={proj}", (r.stdout, r.stderr)
    # No okl anywhere: it fails, and says how to fix it.
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p"}))
    r = start(MCP_ENTRY, PYTHONPATH="")
    assert r.returncode == 1 and "okl init" in r.stderr and "OKL_BIN" in r.stderr, r.stderr

    # With the extra installed, the real server answers `initialize` through the launcher.
    if importlib.util.find_spec("mcp") is None:
        return
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": f"{sys.executable} -m okl"}))
    hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
    r = subprocess.run([MCP_ENTRY["command"], *MCP_ENTRY["args"]], cwd=elsewhere, input=hello + "\n",
                       env={**env, "PYTHONPATH": os.environ.get("PYTHONPATH", ""), "OKL_DATABASE_URL":
                            f"sqlite:///{tmp_path / 'okl.db'}"}, capture_output=True, text=True, timeout=60)
    assert '"serverInfo"' in r.stdout, (r.stdout[-400:], r.stderr[-400:])


def test_copilot_mcp_entry_runs_the_repos_launcher_from_the_repo_root(tmp_path):
    """Copilot's entry may start below the repository root, and okl reads the repo-relative
    paths the instruction block asks for from the server's working directory: started in
    src/, a server left there would read `src/orders.py` as `src/src/orders.py` and answer
    "no lesson" for it. So the entry climbs to the launcher and runs it from the root; a
    relative start does not hang (`dirname .` is `.`), and the climb stops at the repo's own
    root, never running an enclosing folder's launcher."""
    import shutil

    from okl.cli.install import COPILOT_MCP_ENTRY

    root = Path(__file__).resolve().parents[1]
    (tmp_path / ".github").mkdir()                      # an enclosing folder's launcher
    shutil.copy2(root / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh", tmp_path / ".github")
    proj = tmp_path / "project"
    for d in (".okl", ".github", ".git", "src/deep", "deep", "nested/.git"):
        (proj / d).mkdir(parents=True)
    shutil.copy2(root / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh", proj / ".github")
    fake = tmp_path / "bin" / "okl"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\n[ "$1" = --version ] && exit 0\necho "args=$* cwd=$PWD"\n')
    fake.chmod(0o755)
    (proj / ".okl" / "config.json").write_text(json.dumps({"repo": "p", "okl_bin": str(fake)}))
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def entry(cwd, **extra):
        return subprocess.run([COPILOT_MCP_ENTRY["command"], *COPILOT_MCP_ENTRY["args"]],
                              cwd=cwd, env={**env, **extra}, capture_output=True, text=True,
                              timeout=30)

    # A relative CLAUDE_PROJECT_DIR (`deep` from src/) climbs like the working directory does,
    # and the launcher is handed the root, so its own cd does not read `deep` again from there.
    for cwd, extra in ((proj / "src" / "deep", {}), (proj / "src", {"CLAUDE_PROJECT_DIR": "deep"}),
                       (proj, {"CLAUDE_PROJECT_DIR": "."}),
                       (tmp_path, {"CLAUDE_PROJECT_DIR": str(proj)})):
        r = entry(cwd, **extra)
        assert r.returncode == 0 and r.stdout.strip() == f"args=mcp cwd={proj}", (cwd, extra, r)
    # A stale PWD: VS Code's Copilot agent host starts the server in the workspace but passes on its
    # own PWD=/, and the shell kept it. The entry climbed from / and found no launcher, so the
    # session had no okl tools (the VS Code check before tagging 0.23.0). A shell that sets PWD
    # itself has the same variable state; the folder the process is really in is the workspace.
    stale = subprocess.run([COPILOT_MCP_ENTRY["command"], "-c", "PWD=/; " + COPILOT_MCP_ENTRY["args"][1]],
                           cwd=proj / "src" / "deep", env=env, capture_output=True, text=True, timeout=30)
    assert stale.returncode == 0 and stale.stdout.strip() == f"args=mcp cwd={proj}", stale
    # The launcher, started with that PWD and no CLAUDE_PROJECT_DIR (as Claude Code's shared entry
    # starts it there), finds the repo's config and its pinned okl, not / and none.
    launched = subprocess.run(["bash", "-c", 'PWD=/; . "$1"', "launcher", str(proj / ".github" / "okl-mcp.sh")],
                              cwd=proj, env=env, capture_output=True, text=True, timeout=30)
    assert launched.returncode == 0 and launched.stdout.strip() == f"args=mcp cwd={proj}", launched
    r = entry(proj / "nested")          # its own repository, with no launcher of its own
    assert r.returncode == 1 and r.stdout == "", r
    assert "no .github/okl-mcp.sh in the repository" in r.stderr and "okl init --copilot" in r.stderr
    assert "${" not in COPILOT_MCP_ENTRY["args"][1], ".mcp.json hosts expand ${VAR} themselves"


def test_hooks_anchor_to_the_project_not_the_sessions_cwd(tmp_path):
    """A hook runs in the session's CURRENT directory, and any `cd` in a command moves it.

    Found live: a command cd'd into a scratch folder, and every prompt after it was blocked
    as "OKL UNREACHABLE" until the session was restarted. The service was fine -- the hook
    ran `okl check` outside the project, okl correctly refused as NOT CONFIGURED, and the
    hook swallowed that reason and reported an outage. The Stop hook ran `git status` in the
    same wrong place and so could skip its question silently.

    Both hooks now anchor to CLAUDE_PROJECT_DIR, which Claude Code sets for every hook, and
    the prompt hook reports okl's own reason when it does block.
    """
    import json
    import shutil
    import sys
    if shutil.which("git") is None:
        pytest.skip("git not available")
    scaffold = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    proj, elsewhere, markers = tmp_path / "proj", tmp_path / "elsewhere", tmp_path / "m"
    for d in (proj, elsewhere, markers):
        d.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    # PYTHONPATH: this checkout's okl, not whichever one the venv installed (a worktree's own code).
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(markers),
            "OKL_BIN": f"{sys.executable} -m okl", "PYTHONPATH": str(scaffold.parents[2])}
    subprocess.run([sys.executable, "-m", "okl", "init", "--repo", "p"], cwd=proj, env=base,
                   capture_output=True, check=True)
    (proj / "dirty.txt").write_text("uncommitted change")

    def hook(name, payload, **env):
        return subprocess.run(["bash", str(scaffold / name)], cwd=elsewhere, text=True,
                              input=json.dumps(payload), capture_output=True, env={**base, **env})

    # The session's cwd has drifted out of the project; the hook must still brief.
    r = hook("userpromptsubmit-okl-check.sh", {"prompt": "add an endpoint"},
             CLAUDE_PROJECT_DIR=str(proj))
    assert let_through(r) and json.loads(r.stdout).get("additionalContext"), (r.stdout, r.stderr)
    # With nothing to anchor to, it still blocks -- but says why, not "unreachable".
    r = hook("userpromptsubmit-okl-check.sh", {"prompt": "add an endpoint"})
    assert "NOT CONFIGURED" in blocked(r), r.stderr
    assert "UNREACHABLE" not in r.stderr, "a refusal must not be reported as an outage"
    # The Stop hook checks the PROJECT's working tree, wherever the session wandered.
    r = hook("stop-okl-encode.sh", {"session_id": "s1", "stop_hook_active": False},
             CLAUDE_PROJECT_DIR=str(proj))
    assert "ENCODING LOOP" in blocked(r), r.stderr


def test_okl_owned_files_carry_a_current_fingerprint():
    """Every file okl writes into a repo carries `# okl-fingerprint: sha256:<hash of the
    rest>`, which is how init and uninstall tell an untouched okl file from an edited one
    (#49). Editing one without re-stamping would make okl treat its own file as yours."""
    from okl import ownership
    from okl.cli.install import _copilot_block_owned
    root = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold"
    for rel in ("hooks/userpromptsubmit-okl-check.sh", "hooks/stop-okl-encode.sh", "hooks/okl-mcp.sh",
                "ci/okl-verify.yml", "git-hooks/pre-push", "claude/skills/okl-review/SKILL.md",
                "claude/skills/okl-plan/SKILL.md"):
        text = (root / rel).read_text()
        assert ownership.embedded(text) == ownership.digest(text), (
            f"{rel}: stale fingerprint; run `python -m okl.ownership --stamp "
            f"src/okl/scaffold/{rel}` (should be {ownership.digest(text)}) and copy the mirrors")
    copilot = (root / "copilot" / "copilot-instructions.md").read_text()
    assert _copilot_block_owned(copilot), "recalculate the Copilot block fingerprint"
    assert (Path(__file__).resolve().parents[1] / ".github" / "okl-mcp.sh").read_bytes() == \
        (root / "hooks" / "okl-mcp.sh").read_bytes()


def test_init_never_clobbers_and_uninstall_removes_only_okls(tmp_path):
    """#49: `okl init` overwrote the hooks on every run, and there was no uninstall.

    Now an edited okl file is kept (unless --force), an unmodified one of any version is
    upgraded, and `okl init --uninstall` removes okl's files and exact registrations while
    another tool's hooks in the same events, and the store, are left alone.
    """
    import json
    import sys

    from okl import ownership

    repo = tmp_path / "r"; (repo / ".claude").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    other = {"type": "command", "command": "npx other-memory-tool stop"}
    (repo / ".claude" / "settings.json").write_text(json.dumps(
        {"model": "keep-me", "hooks": {"Stop": [{"hooks": [other]}]}}))
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "okl": {"command": "okl", "args": ["mcp"]}, "other": {"command": "x"}}}))
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("OKL_DATABASE_URL", None); env.pop("OKL_SERVICE_URL", None)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=repo, env=env,
                              capture_output=True, text=True)

    hook = repo / ".claude" / "hooks" / "stop-okl-encode.sh"
    shipped = hook_src = (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold"
                          / "hooks" / "stop-okl-encode.sh").read_text()
    assert okl("init", "--repo", "r").returncode == 0
    assert hook.read_text() == shipped
    # The skill the Stop hook names is installed beside it, fingerprinted inside its front matter.
    skill = repo / ".claude" / "skills" / "okl-review" / "SKILL.md"
    skill_src = (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "claude" / "skills"
                 / "okl-review" / "SKILL.md").read_text()
    assert skill.read_text() == skill_src and skill_src.startswith("---\n# okl-fingerprint: sha256:")
    plan_skill = repo / ".claude" / "skills" / "okl-plan" / "SKILL.md"
    assert plan_skill.read_text() == (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "claude"
                                      / "skills" / "okl-plan" / "SKILL.md").read_text()
    # The bare "okl" entry an older init wrote is upgraded to start through the launcher (#206).
    from okl.cli.install import MCP_ENTRY
    launcher = repo / ".claude" / "hooks" / "okl-mcp.sh"
    if importlib.util.find_spec("mcp"):
        assert json.loads((repo / ".mcp.json").read_text())["mcpServers"]["okl"] == MCP_ENTRY
        assert launcher.is_file() and os.access(launcher, os.X_OK)

    # An edit is kept on re-init, and replaced only with --force.
    hook.write_text(shipped + "echo my local tweak\n")
    r = okl("init", "--repo", "r")
    assert "kept" in r.stdout and "my local tweak" in hook.read_text(), r.stdout
    okl("init", "--repo", "r", "--force")
    assert hook.read_text() == shipped

    # An unmodified okl file from another version (valid fingerprint, other content) is
    # upgraded; a pre-fingerprint file identical to this version is recognised as okl's.
    hook.write_text(ownership.stamp(ownership.body(hook_src) + "# older release\n"))
    okl("init", "--repo", "r")
    assert hook.read_text() == shipped
    assert ownership.status(hook.parent / "x.sh", shipped) == ownership.MISSING
    (hook.parent / "old.sh").write_text(ownership.body(shipped))
    assert ownership.status(hook.parent / "old.sh", shipped) == ownership.OKL
    (hook.parent / "old.sh").unlink()

    # A dry run changes nothing.
    tracked = [repo / ".claude" / "settings.json", repo / ".mcp.json", hook]
    before = {p: p.read_bytes() for p in tracked}
    r = okl("init", "--uninstall", "--dry-run")
    assert r.returncode == 0 and "would remove" in r.stdout
    assert {p: p.read_bytes() for p in tracked} == before

    # Uninstall: okl's pieces go; the other tool, the settings' other keys, an edited
    # okl file and the store stay.
    prompt = repo / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh"
    prompt.write_text(prompt.read_text() + "# edited\n")
    r = okl("init", "--uninstall")
    assert r.returncode == 0, r.stderr
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    assert settings["model"] == "keep-me"
    assert settings["hooks"] == {"Stop": [{"hooks": [other]}]}, "only okl's entries removed"
    assert json.loads((repo / ".mcp.json").read_text())["mcpServers"] == {"other": {"command": "x"}}
    assert not hook.exists() and not (repo / ".github" / "workflows" / "okl-verify.yml").exists()
    assert not launcher.exists()
    assert not skill.parent.exists() and (repo / ".claude" / "skills").is_dir(), "its folder only"
    assert not plan_skill.parent.exists()
    assert prompt.exists() and "kept" in r.stdout, "an edited okl file is never deleted"
    assert (repo / ".okl" / "config.json").exists(), "the store is never removed"


def test_hooks_can_be_switched_off_by_name(tmp_path):
    """OKL_DISABLED_HOOKS=briefing,encode turns a hook off explicitly (#49) -- e.g. the
    Stop question, when another tool's Stop hooks already run at that moment."""
    import json
    scaffold = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    nowhere = tmp_path / "nowhere"; nowhere.mkdir()
    base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}

    def run(name, payload, **env):
        return subprocess.run(["bash", str(scaffold / name)], cwd=nowhere, text=True,
                              input=json.dumps(payload), capture_output=True, env={**base, **env})

    # Not disabled: with no okl reachable the briefing fails closed.
    assert blocked(run("userpromptsubmit-okl-check.sh", {"prompt": "x"}))
    assert let_through(run("userpromptsubmit-okl-check.sh", {"prompt": "x"},
                           OKL_DISABLED_HOOKS="encode,briefing"))
    # A different name does not disable it.
    assert blocked(run("userpromptsubmit-okl-check.sh", {"prompt": "x"},
                       OKL_DISABLED_HOOKS="encode"))
    assert let_through(run("stop-okl-encode.sh", {"session_id": "s", "stop_hook_active": False},
                           OKL_DISABLED_HOOKS="encode", OKL_BIN="/opt/x/okl"))


def test_hooks_neither_run_in_the_wrong_place_nor_use_a_guessable_temp_file(tmp_path):
    """#48 review. A project dir that exists but cannot be entered left the hooks running
    from wherever the session had drifted -- the failure #48 fixes, one step removed. And
    when mktemp failed, the prompt hook fell back to /tmp/okl-hook-<pid>: a path another
    local user can pre-plant a symlink at, to redirect okl's stderr into their own file.
    """
    import json
    import os as _os
    scaffold = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    if _os.geteuid() == 0:
        pytest.skip("root can enter a mode-000 directory")
    locked, elsewhere = tmp_path / "locked", tmp_path / "elsewhere"
    locked.mkdir(); elsewhere.mkdir(); locked.chmod(0o000)
    base = {"PATH": _os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
            "CLAUDE_PROJECT_DIR": str(locked)}
    try:
        def run(name, payload):
            return subprocess.run(["bash", str(scaffold / name)], cwd=elsewhere, text=True,
                                  input=json.dumps(payload), capture_output=True, env=base)
        r = run("userpromptsubmit-okl-check.sh", {"prompt": "x"})
        assert "cannot enter the project" in blocked(r), r.stderr
        # Built by python3, which is on this PATH: the reason keeps its line break. The shell's
        # fallback folds it onto one line, so a broken snippet would show here, not pass unseen.
        assert "\n" in blocked(r), r.stdout
        r = run("stop-okl-encode.sh", {"session_id": "s", "stop_hook_active": False})
        assert let_through(r) and "cannot enter the project" in r.stderr, \
            "the Stop reminder must say it was skipped, not skip silently or block the stop"
    finally:
        locked.chmod(0o755)
    for name in ("userpromptsubmit-okl-check.sh", "stop-okl-encode.sh"):
        assert "/tmp/okl-hook" not in (scaffold / name).read_text(), f"{name}: guessable temp path"


def test_stop_hook_suggests_candidates_from_the_sessions_own_transcript(tmp_path):
    """The Stop question lists what failed in this session, read from the transcript path
    Claude Code passes the hook -- no per-tool-call hook, no log, no model call. Tooling
    noise (harness validation errors, permission denials) is left out; a missing or
    malformed transcript never stops the question itself from being asked.
    """
    import json
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git not available")
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "stop-okl-encode.sh"
    repo = tmp_path / "r"; repo.mkdir(); (tmp_path / "m").mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "dirty.txt").write_text("x")

    def row(*blocks):
        return json.dumps({"message": {"content": list(blocks)}})
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("\n".join([
        row({"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "pytest -q"}}),
        row({"type": "tool_result", "tool_use_id": "a", "is_error": True,
             "content": "Exit code 1\nE  ModuleNotFoundError: No module named 'yaml'"}),
        "{ not json",
        row({"type": "tool_use", "id": "b", "name": "Monitor", "input": {}}),
        row({"type": "tool_result", "tool_use_id": "b", "is_error": True,
             "content": "<tool_use_error>InputValidationError</tool_use_error>"}),
        row({"type": "tool_result", "tool_use_id": "c", "is_error": True,
             "content": "Permission for this action was denied by the classifier"}),
    ]) + "\n")

    def stop(session, path):
        payload = {"session_id": session, "stop_hook_active": False, "transcript_path": path}
        return subprocess.run(["bash", str(hook)], cwd=repo, text=True, input=json.dumps(payload),
                              capture_output=True,
                              env={"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path / "m"),
                                   "OKL_BIN": "/opt/x/okl"})

    r = stop("s1", str(transcript))
    assert "ENCODING LOOP" in blocked(r)
    assert "Bash `pytest -q` -> E  ModuleNotFoundError: No module named 'yaml'" in r.stderr, r.stderr
    assert "InputValidationError" not in r.stderr and "Permission" not in r.stderr
    # #51 review: two long commands that differ only late stay two candidates, and an
    # error split across text blocks keeps its line boundaries.
    long_a, long_b = "x" * 95 + "AAA", "x" * 95 + "BBB"
    split = tmp_path / "split.jsonl"
    split.write_text("\n".join([
        row({"type": "tool_use", "id": "p", "name": "Bash", "input": {"command": long_a}}),
        row({"type": "tool_result", "tool_use_id": "p", "is_error": True, "content": "first"}),
        row({"type": "tool_use", "id": "q", "name": "Bash", "input": {"command": long_b}}),
        row({"type": "tool_result", "tool_use_id": "q", "is_error": True, "content": [
            {"type": "text", "text": "Exit code 1"}, {"type": "text", "text": "real error here"}]}),
    ]) + "\n")
    r = stop("s3", str(split))
    assert r.stderr.count("- Bash `" + "x" * 90) == 2, r.stderr
    assert "-> real error here" in r.stderr, r.stderr
    r = stop("s2", str(tmp_path / "missing.jsonl"))
    assert "ENCODING LOOP" in blocked(r) and "Candidates" not in blocked(r)


def test_init_never_writes_through_a_symlink_out_of_the_repo(tmp_path):
    """#50 review (CWE-59). A cloned repo can hold a dangling symlink where okl installs a
    hook, or a symlinked .claude/ directory; `okl init` followed it and wrote okl's file
    wherever it pointed. okl now refuses any destination that is, or sits under, a symlink.
    """
    import json
    import sys
    repo, outside = tmp_path / "r", tmp_path / "outside"
    (repo / ".claude" / "hooks").mkdir(parents=True); outside.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    # A dangling link at a hook's destination, and settings.json linked out of the repo.
    (repo / ".claude" / "hooks" / "stop-okl-encode.sh").symlink_to(outside / "planted.sh")
    (outside / "settings.json").write_text("{}")
    (repo / ".claude" / "settings.json").symlink_to(outside / "settings.json")
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("OKL_DATABASE_URL", None); env.pop("OKL_SERVICE_URL", None)
    r = subprocess.run([sys.executable, "-m", "okl", "init", "--repo", "r"], cwd=repo, env=env,
                       capture_output=True, text=True)
    assert not (outside / "planted.sh").exists(), "okl wrote through a dangling symlink"
    assert json.loads((outside / "settings.json").read_text()) == {}, \
        "okl rewrote a settings file outside the repo through a symlink"
    assert "symlink" in r.stdout, r.stdout
    # The ordinary file beside it was still installed.
    assert (repo / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh").is_file()
    # Uninstall does not follow the links either. The outside file holds an okl entry, so a
    # followed link would rewrite it; it must stay byte-identical, and be named.
    from okl.cli.install import HOOKS
    planted = json.dumps({"hooks": {"Stop": [{"hooks": [
        {"type": "command", "command": next(c for e, _m, c, _t in HOOKS if e == "Stop")}]}]}})
    (outside / "settings.json").write_text(planted)
    r = subprocess.run([sys.executable, "-m", "okl", "init", "--uninstall"], cwd=repo, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and (outside / "settings.json").read_text() == planted
    assert "a symlink" in r.stdout, r.stdout


def test_a_blocked_prompt_says_how_okl_failed(tmp_path):
    """Seen live: the prompt hook blocked with "okl said: (nothing — it exited non-zero
    without a reason)", and nothing recorded could say why. The block now names okl's exit
    code and what it usually means, and says whether okl's error output was captured at all.
    """
    import json
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"

    (tmp_path / ".okl").mkdir(exist_ok=True); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')

    def run(stub_body, **env):
        stub = tmp_path / "okl"
        stub.write_text(f"#!/bin/sh\n{stub_body}\n"); stub.chmod(0o755)
        return subprocess.run(["bash", str(hook)], cwd=tmp_path, text=True,
                              input=json.dumps({"prompt": "x"}), capture_output=True,
                              env={"PATH": os.environ["PATH"], "HOME": str(tmp_path),
                                   "TMPDIR": str(tmp_path), "OKL_BIN": str(stub), **env})

    r = run("exit 137")
    assert "exit 137" in blocked(r) and "killed" in blocked(r), r.stderr
    assert "printed nothing" in r.stderr, r.stderr
    r = run("echo 'boom: store locked' >&2; exit 1")
    assert "exit 1" in r.stderr and "boom: store locked" in r.stderr, r.stderr
    # A mktemp that fails (macOS falls back to /tmp when TMPDIR is missing, so force it).
    shim = tmp_path / "shim"; shim.mkdir()
    (shim / "mktemp").write_text("#!/bin/sh\nexit 1\n"); (shim / "mktemp").chmod(0o755)
    r = run("exit 1", PATH=f"{shim}:{os.environ['PATH']}")
    assert "not captured" in r.stderr, "an uncapturable reason must be named as such, not as silence"
    # #53 review: output captured but unreadable is not "printed nothing".
    unread = tmp_path / "unread"; unread.mkdir()
    (unread / "head").write_text("#!/bin/sh\nexit 1\n"); (unread / "head").chmod(0o755)
    r = run("echo boom >&2; exit 1", PATH=f"{unread}:{os.environ['PATH']}")
    assert "could not be read back" in r.stderr and "printed nothing" not in r.stderr, r.stderr


def test_a_missing_okl_blocks_without_the_shells_enoent_text(tmp_path):
    """Seen 2026-09-27 on a marketplace install: the pinned okl_bin pointed into a venv that
    had been deleted, the hook ran it anyway, and bash wrote "…/okl: No such file or
    directory" into the hook's stderr. Claude Code reads that phrase as "the hook script
    itself is missing" and downgrades the exit-2 block to a warning — the prompt went
    through with no briefing. Fail-closed had silently become fail-open.

    Probes settled the cause: a plugin hook that exits 2 with clean stderr blocks; the same
    hook relaying the shell's ENOENT line does not. So the hook never runs a command it
    cannot resolve, and never relays that phrase from one it did run.
    """
    import json
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"
    banned = ("No such file or directory", "command not found")
    bare = "/usr/bin:/bin"  # system python3, no okl

    def run(**env):
        return subprocess.run(["bash", str(hook)], cwd=tmp_path, text=True,
                              input=json.dumps({"prompt": "x"}), capture_output=True,
                              env={"PATH": bare, "HOME": str(tmp_path), "TMPDIR": str(tmp_path), **env})

    # A dead OKL_BIN: blocked, the dead path named, and no ENOENT phrasing anywhere.
    r = run(OKL_BIN=str(tmp_path / "gone" / "okl"))
    assert blocked(r), (r.returncode, r.stdout)
    assert "could not be resolved" in r.stderr and "OKL_BIN=" in r.stderr and "cannot be run" in r.stderr, r.stderr
    assert not any(b in r.stderr for b in banned), r.stderr
    # A dead pin in .okl/config.json falls through to a live okl on PATH: briefing delivered.
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "t", "okl_bin": str(tmp_path / "gone" / "okl")}))
    live = tmp_path / "live"; live.mkdir()
    (live / "okl").write_text("#!/bin/sh\necho BRIEFING\n"); (live / "okl").chmod(0o755)
    r = run(PATH=f"{live}:{bare}")
    assert r.returncode == 0 and "BRIEFING" in r.stdout, (r.returncode, r.stderr)
    # A dead pin and nothing live: blocked, the pin named with the re-pin instruction.
    r = run()
    assert "okl_bin pinned" in blocked(r) and "okl init" in blocked(r), r.stderr
    assert not any(b in r.stderr for b in banned), r.stderr
    # #64 review: a dead pin's note survives into a later failure of the live fallback, and
    # the note quotes a path — which can carry the phrase itself.
    odd = tmp_path / "No such file or directory" / "okl"
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "t", "okl_bin": str(odd)}))
    (live / "okl").write_text("#!/bin/sh\nexit 1\n")
    r = run(PATH=f"{live}:{bare}")
    assert "resolver:" in blocked(r), r.stderr
    assert not any(b in r.stderr for b in banned), r.stderr
    r = run(OKL_BIN=str(odd))
    assert blocked(r) and not any(b in blocked(r) for b in banned), r.stderr
    # okl resolved but its own output carries the phrase (a wrapper whose interpreter is
    # gone): still blocked, the reason relayed, the phrase not.
    (live / "okl").write_text("#!/bin/sh\necho '/venv/bin/python3: No such file or directory' >&2\nexit 127\n")
    r = run(PATH=f"{live}:{bare}")
    assert "exit 127" in blocked(r) and "/venv/bin/python3" in blocked(r), r.stderr
    assert not any(b in r.stderr for b in banned), r.stderr


def test_both_claude_hooks_run_an_okl_whose_path_contains_spaces(tmp_path):
    """#140: both hooks found okl with `command -v "${1%% *}"` and ran it unquoted, which
    cuts a path at its first space. `okl init` pins okl_bin as shutil.which("okl") or
    "<sys.executable> -m okl", and either can hold a space (a virtualenv under a project
    folder with a space in its name, or an install under Application Support). With no
    other okl on PATH the prompt
    hook blocked every prompt, blaming a file that existed, and the Stop hook skipped its
    question without a word. The pre-push hook already kept the command whole (#137).
    """
    import json
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git not available")
    hooks = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    bare = "/usr/bin:/bin"  # a system python3 to parse JSON, and no okl

    def stub(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n"); path.chmod(0o755)
        return path

    spaced = stub(tmp_path / "my tools" / "okl", 'echo "BRIEFING $1"')
    # What init pins when okl is not on PATH: a python, under a spaced path, with " -m okl".
    # It answers only the exact import probe and the exact module run, so a probe the hooks
    # get wrong (a typo in "import okl") fails here as it would against a real python.
    spaced_py = stub(tmp_path / "py env" / "python3",
                     '[ "$1" = -c ] && [ "$2" = "import okl" ] && exit 0\n'
                     '[ "$1" = -m ] && [ "$2" = okl ] && { echo "MODULE BRIEFING $3"; exit 0; }\nexit 1')
    # A pinned python whose okl was uninstalled: it still exists, so it must be skipped on
    # whether it can import okl, not on whether the file is there.
    gone_py = stub(tmp_path / "old env" / "python3", 'echo "No module named okl" >&2; exit 1')

    repo = tmp_path / "repo"; (repo / ".okl").mkdir(parents=True)
    # A failed init would look exactly like the bug: the Stop hook stays quiet outside a repo.
    subprocess.run(["git", "-C", str(repo), "init", "-q"], capture_output=True, check=True)
    (repo / "dirty.txt").write_text("an uncommitted change, so the Stop hook has a reason to ask")
    markers = tmp_path / "markers"; markers.mkdir()

    def pin(okl_bin):
        (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "t", "okl_bin": okl_bin}))

    def run(hook, payload, **env):
        return subprocess.run(["bash", str(hooks / hook)], cwd=repo, text=True,
                              input=json.dumps(payload), capture_output=True,
                              env={"PATH": bare, "HOME": str(tmp_path), "TMPDIR": str(markers), **env})

    def prompt(**env):
        return run("userpromptsubmit-okl-check.sh", {"prompt": "x"}, **env)

    def stop(session, **env):
        return run("stop-okl-encode.sh", {"session_id": session, "stop_hook_active": False}, **env)

    # 1 — a spaced path from OKL_BIN and from the pin: the briefing is delivered.
    pin("")
    r = prompt(OKL_BIN=str(spaced))
    assert let_through(r) and "BRIEFING check" in r.stdout, (r.returncode, r.stderr)
    pin(str(spaced))
    r = prompt()
    assert let_through(r) and "BRIEFING check" in r.stdout, (r.returncode, r.stderr)
    # OKL_BIN still wins over a pin that can run: the array changed how each layer runs
    # okl, not the order the layers are tried in.
    pin(str(stub(tmp_path / "pinned" / "okl", 'echo "PINNED $1"')))
    r = prompt(OKL_BIN=str(spaced))
    assert "BRIEFING check" in r.stdout and "PINNED" not in r.stdout, r.stdout
    # 2 — the "<python> -m okl" form, with the python under a spaced path.
    pin(f"{spaced_py} -m okl")
    r = prompt()
    assert let_through(r) and "MODULE BRIEFING check" in r.stdout, (r.returncode, r.stderr)
    # 3 — a pinned python that can no longer import okl is skipped: with nothing else to
    # fall back on, the block names the pin instead of relaying okl's import error as a reason.
    pin(f"{gone_py} -m okl")
    r = prompt()
    assert "okl_bin pinned" in blocked(r), r.stderr
    # The last layer, "python3 -m okl", must reach okl as three words: run as one word it
    # would exit 127 for anyone whose only okl is a python3 that can import it.
    layer4 = stub(tmp_path / "py4" / "python3",
                  '[ "$1" = -c ] && [ "$2" = "import okl" ] && exit 0\n'
                  '[ "$1" = -m ] && [ "$2" = okl ] && { echo "LAYER4 BRIEFING $3"; exit 0; }\n'
                  'exec /usr/bin/python3 "$@"')
    pin("")
    r = prompt(PATH=f"{layer4.parent}:{bare}")
    assert let_through(r) and "LAYER4 BRIEFING check" in r.stdout, (r.returncode, r.stderr)
    # 4 — the Stop hook asks its question with the same spaced okl, from either layer.
    pin(str(spaced))
    r = stop("s1")
    assert "ENCODING LOOP" in blocked(r), r.stderr
    pin("")
    r = stop("s2", OKL_BIN=f"{spaced_py} -m okl")
    assert "ENCODING LOOP" in blocked(r), r.stderr
    # ...and stays quiet when the only okl is a python that can no longer import it: asking
    # what was learned is pointless where okl record cannot run.
    pin(f"{gone_py} -m okl")
    r = stop("s3")
    assert let_through(r) and "ENCODING LOOP" not in r.stderr, r.stderr


def test_doc_orphans_sees_unlinked_images_and_reads_the_committed_tree(tmp_path):
    """The gate walked docs/*.md only, so a diagram nothing embedded was invisible: okl's
    first architecture diagram sat unlinked for weeks with a stale heading and figures its
    receipts no longer supported, while every gate reported clean (deleted in #67).
    """
    import shutil
    if shutil.which("git") is None:
        pytest.skip("git not available")
    gate = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "gates" / "check-doc-orphans.sh"
    repo = tmp_path / "r"; (repo / "gates").mkdir(parents=True); (repo / "docs").mkdir()
    shutil.copy(gate, repo / "gates" / "check-doc-orphans.sh")
    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True)
    git("init", "-q"); git("config", "user.email", "t@example.com"); git("config", "user.name", "t")
    (repo / "README.md").write_text("See [guide](docs/guide.md) and ![flow](docs/flow.svg)\n")
    (repo / "docs" / "guide.md").write_text("guide\n")
    (repo / "docs" / "flow.svg").write_text("<svg/>\n")
    (repo / "docs" / "stale-diagram.svg").write_text("<svg/>\n")
    git("add", "-A"); git("commit", "-qm", "init")
    def run():
        return subprocess.run(["bash", "gates/check-doc-orphans.sh"], cwd=repo, capture_output=True, text=True)
    r = run()
    assert r.returncode == 1 and "docs/stale-diagram.svg" in r.stdout, r.stdout
    assert "flow.svg" not in r.stdout and "guide.md" not in r.stdout, r.stdout
    # Linking it in the working tree only does not satisfy the audit: the committed tree decides.
    (repo / "docs" / "guide.md").write_text("guide ![d](stale-diagram.svg)\n")
    assert run().returncode == 1
    git("commit", "-qam", "link it")
    assert run().returncode == 0, run().stdout
    # An untracked image is not the repo's yet, so it cannot fail the audit either.
    (repo / "docs" / "scratch.png").write_bytes(b"x")
    assert run().returncode == 0


def test_init_wires_claude_code_without_an_existing_claude_dir(tmp_path):
    """A fresh-install walkthrough of the README: `okl init` in a repo with no .claude/
    succeeded and installed no hooks, so the enforced pre-task read never ran. Many repos
    have no .claude/ (Claude Code creates it only once project settings exist). init now
    also wires when Claude Code is installed, or when asked with --claude.
    """
    import sys
    home = tmp_path / "home"; home.mkdir()
    bare = tmp_path / "bin"; bare.mkdir()  # a PATH with no `claude` on it
    (bare / "git").symlink_to(shutil_which("git"))

    def okl(proj, *a, path=str(bare)):
        src = str(Path(__file__).resolve().parents[1] / "src")  # this checkout, not an installed okl
        env = {"PATH": path, "HOME": str(home), "USERPROFILE": str(home), "TMPDIR": str(tmp_path),
               "PYTHONPATH": src}
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=proj, env=env,
                              capture_output=True, text=True)

    def repo(name):
        p = tmp_path / name; p.mkdir(); subprocess.run(["git", "init", "-q", str(p)], check=True)
        return p

    # Neither: no hooks, and the message names the way to get them.
    p = repo("neither")
    r = okl(p, "init", "--repo", "x", "--dry-run")
    assert "--claude" in r.stdout and "userpromptsubmit" not in r.stdout, r.stdout
    r = okl(p, "init", "--repo", "x")
    assert r.returncode == 0 and not (p / ".claude").exists() and "okl init --claude" in r.stdout, r.stdout
    # Asked for: .claude/ is created and the hooks are registered, the read hook on Read.
    p = repo("flag")
    r = okl(p, "init", "--repo", "x", "--claude")
    assert r.returncode == 0, r.stderr
    assert (p / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh").is_file(), r.stdout
    registered = json.loads((p / ".claude" / "settings.json").read_text())["hooks"]
    assert "userpromptsubmit-okl-check.sh" in json.dumps(registered["UserPromptSubmit"])
    assert registered["PostToolUse"][0]["matcher"] == "Read"
    assert "posttooluse-okl-read.sh" in json.dumps(registered["PostToolUse"])
    # and the edit checks after an edit (#435), which run nothing until a check is approved
    assert registered["PostToolUse"][1]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert "posttooluse-okl-edit.sh" in json.dumps(registered["PostToolUse"][1])
    assert os.access(p / ".claude" / "hooks" / "posttooluse-okl-edit.sh", os.X_OK)
    # and the reset after a compaction or /clear, so the read hook briefs again (#577)
    assert registered["SessionStart"][0]["matcher"] == "compact|clear"
    assert "sessionstart-okl-forget.sh" in json.dumps(registered["SessionStart"])
    assert os.access(p / ".claude" / "hooks" / "sessionstart-okl-forget.sh", os.X_OK)
    # Claude Code installed: wired without the flag, and the dry run says why.
    p = repo("detected")
    (bare / "claude").write_text("#!/bin/sh\n"); (bare / "claude").chmod(0o755)
    r = okl(p, "init", "--repo", "x", "--dry-run")
    assert "Claude Code is installed" in r.stdout and "userpromptsubmit" in r.stdout, r.stdout
    assert not (p / ".claude").exists(), "a dry run writes nothing"
    r = okl(p, "init", "--repo", "x")
    assert (p / ".claude" / "hooks" / "stop-okl-encode.sh").is_file(), r.stdout
    assert "created .claude/ (Claude Code is installed" in r.stdout, r.stdout
    # Opted out: Claude Code is installed, but this repo gets no hooks.
    p = repo("optout")
    r = okl(p, "init", "--repo", "x", "--no-claude")
    assert r.returncode == 0 and not (p / ".claude").exists() and "--no-claude" in r.stdout, r.stdout
    # okl's own plugin enabled: the dry run must say what the real run does -- no hooks --
    # even though Claude Code is on PATH (#69 review: it listed them).
    p = repo("plugin")
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude" / "settings.json").write_text('{"enabledPlugins": {"okl@okl": true}}')
    r = okl(p, "init", "--repo", "x", "--dry-run")
    assert "userpromptsubmit" not in r.stdout and "plugin" in r.stdout, r.stdout
    r = okl(p, "init", "--repo", "x", "--claude")
    assert not (p / ".claude").exists(), "the plugin wins over --claude: never wired twice"
    assert not (p / ".mcp.json").exists(), "the plugin already owns MCP; init must not register it again"
    (home / ".claude" / "settings.json").unlink()
    # A dangling symlink at .claude is refused, never written through.
    p = repo("link")
    (p / ".claude").symlink_to(tmp_path / "elsewhere")
    r = okl(p, "init", "--repo", "x", "--claude", "--dry-run")
    assert "symlink" in r.stdout and "userpromptsubmit" not in r.stdout, r.stdout
    r = okl(p, "init", "--repo", "x", "--claude")
    assert "refused" in r.stdout and not (tmp_path / "elsewhere").exists(), r.stdout


def test_init_wires_copilot_without_clobbering_existing_instructions(tmp_path, monkeypatch, capsys):
    """Copilot receives an always-on pre-task and path briefing through its own instruction
    file, while the MCP tools are available without installing any Claude Code hooks."""
    import argparse

    from okl.cli.install import (
        COPILOT_BLOCK_START,
        COPILOT_INSTRUCTIONS,
        _copilot_block,
        _copilot_block_owned,
        cmd_init,
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / ".github").mkdir()
    (repo / COPILOT_INSTRUCTIONS).write_text("# Team instructions\n\nKeep existing guidance.\n")
    monkeypatch.chdir(repo)
    args = argparse.Namespace(repo="copilot-repo", service=None, interests=None,
                              copilot=True, claude=False, no_seed=True,
                              dry_run=False, force=False)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "review after writing is not automated for Copilot" in out
    assert "the Stop hook asks it" not in out

    instructions = (repo / COPILOT_INSTRUCTIONS).read_text()
    block = _copilot_block(instructions)
    assert instructions.startswith("# Team instructions")
    assert block and COPILOT_BLOCK_START in block
    assert _copilot_block_owned(block)
    assert "`okl_check` MCP tool" in block and "repository-relative paths" in block
    assert not (repo / ".claude" / "settings.json").exists()
    assert not (repo / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh").exists()
    assert json.loads((repo / ".okl" / "config.json").read_text())["copilot"] is True
    assert not (repo / ".claude").exists()


def test_copilot_installs_mcp_when_the_extra_exists(tmp_path, monkeypatch):
    """The separate MCP assertion is conditional on the optional package; the no-Claude
    contract above always runs."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import COPILOT_MCP_ENTRY, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    args = argparse.Namespace(repo="copilot-mcp", service=None, interests=None,
                              copilot=True, claude=False, no_seed=True,
                              dry_run=False, force=False)
    assert cmd_init(args) == 0

    assert (tmp_path / ".github" / "okl-mcp.sh").is_file()
    assert not (tmp_path / ".claude").exists()
    assert json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["okl"] == \
        COPILOT_MCP_ENTRY


def test_copilot_instruction_block_is_upgraded_but_an_edit_is_kept(tmp_path, monkeypatch):
    """An OKL-owned Copilot block is upgradeable and removable without claiming the
    team's surrounding instructions."""
    from okl.cli.install import (
        _copilot_block,
        _merge_copilot_instructions,
        _uninstall_copilot,
    )

    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".github" / "copilot-instructions.md"
    path.parent.mkdir()
    path.write_text("# Mine\n\nKeep this.\n")
    assert _merge_copilot_instructions()
    first = path.read_text()
    assert _merge_copilot_instructions()
    assert path.read_text() == first

    block = _copilot_block(first)
    assert block is not None
    path.write_text(first.replace("Before starting a task", "Before starting every task"))
    assert not _merge_copilot_instructions()
    assert "Before starting every task" in path.read_text()
    assert _merge_copilot_instructions(force=True)
    assert "Before starting every task" not in path.read_text()

    before = "# Mine\n\nKeep this.\n"
    path.write_text(first.replace(before, before + "\n"))
    assert _uninstall_copilot("removed", False) == []
    assert path.read_text() == before + "\n"


def test_copilot_instructions_preserve_encoding_and_line_endings(tmp_path, monkeypatch):
    """A team file stays byte-for-byte theirs around OKL's managed block."""
    from okl.cli.install import _merge_copilot_instructions, _uninstall_copilot

    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".github" / "copilot-instructions.md"
    path.parent.mkdir()
    original = b"# Team\r\n\r\nKeep CRLF and a trailing blank line.\r\n\r\n"
    path.write_bytes(original)

    assert _merge_copilot_instructions()
    with_block = path.read_bytes()
    assert b"\r\n<!-- okl:copilot:start -->" in with_block
    assert b"<![CDATA[" not in with_block
    assert b"\n" not in with_block.replace(b"\r\n", b"")
    assert _uninstall_copilot("removed", False) == []
    assert path.read_bytes() == original

    path.write_bytes(b"# Team\xff\n")
    assert not _merge_copilot_instructions()
    assert path.read_bytes() == b"# Team\xff\n"


def test_no_copilot_reports_the_refused_instruction_block(tmp_path, monkeypatch, capsys):
    """--no-copilot does not swallow the reason an edited or unowned block was kept."""
    import argparse

    from okl.cli.install import _merge_copilot_instructions, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".github").mkdir()
    path = tmp_path / ".github" / "copilot-instructions.md"
    assert _merge_copilot_instructions()
    path.write_text(path.read_text().replace("Before starting a task", "Before every task"))
    capsys.readouterr()

    args = argparse.Namespace(repo="demo", service=None, interests=None, copilot=False,
                              claude=False, no_seed=True, dry_run=False, force=False)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out

    assert "! kept .github/copilot-instructions.md" in out
    assert "edited or ambiguous" in out


def test_no_copilot_dry_run_names_instruction_removal(tmp_path, monkeypatch, capsys):
    """Opt-out dry-run lists the owned block it will remove without touching the file."""
    import argparse

    from okl.cli.install import _merge_copilot_instructions, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".github").mkdir()
    assert _merge_copilot_instructions()
    path = tmp_path / ".github" / "copilot-instructions.md"
    before = path.read_bytes()
    capsys.readouterr()
    args = argparse.Namespace(repo="demo", service=None, interests=None, copilot=False,
                              claude=False, dry_run=True)

    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "would remove OKL's instruction block from .github/copilot-instructions.md" in out
    assert path.read_bytes() == before

    # An edited block: the real run keeps it, so the dry run says it would.
    path.write_text(path.read_text().replace("Before starting a task", "Before every task"))
    before = path.read_bytes()
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "would remove OKL's instruction block" not in out
    assert "! would keep .github/copilot-instructions.md (edited or ambiguous" in out
    assert path.read_bytes() == before


def test_init_copilot_dry_run_names_instruction_and_shared_mcp(tmp_path, monkeypatch, capsys):
    """The dry-run contract discloses Copilot's instruction and MCP writes."""
    import argparse

    from okl.cli.install import cmd_init
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    args = argparse.Namespace(repo="demo", service=None, interests=None, dry_run=True,
                              copilot=True, claude=False)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert ".github/copilot-instructions.md" in out
    assert ".github/okl-mcp.sh" in out
    assert ".mcp.json" in out and "only if the [mcp] extra is installed" in out
    assert ".claude/hooks/okl-mcp.sh" not in out, "--no-claude: no Claude Code launcher"
    assert not (tmp_path / ".github").exists()


def test_copilot_is_opt_in_and_remembers_the_choice(tmp_path, monkeypatch):
    """Copilot never follows VS Code signals by default; explicit choices survive a plain init."""
    import argparse

    from okl.cli.install import cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".vscode").mkdir()
    base = argparse.Namespace(repo="demo", service=None, interests=None, claude=False,
                              no_seed=True, dry_run=False, force=False)
    assert cmd_init(argparse.Namespace(**vars(base), copilot=None)) == 0
    cfg = json.loads((tmp_path / ".okl" / "config.json").read_text())
    assert "copilot" not in cfg
    assert not (tmp_path / ".github" / "copilot-instructions.md").exists()

    assert cmd_init(argparse.Namespace(**vars(base), copilot=True)) == 0
    assert json.loads((tmp_path / ".okl" / "config.json").read_text())["copilot"] is True
    assert (tmp_path / ".github" / "copilot-instructions.md").is_file()
    (tmp_path / ".github" / "copilot-instructions.md").unlink()
    assert cmd_init(argparse.Namespace(**vars(base), copilot=None)) == 0
    assert (tmp_path / ".github" / "copilot-instructions.md").is_file(), "plain init remembered on"

    assert cmd_init(argparse.Namespace(**vars(base), copilot=False)) == 0
    assert json.loads((tmp_path / ".okl" / "config.json").read_text())["copilot"] is False
    assert not (tmp_path / ".github" / "copilot-instructions.md").exists()
    assert cmd_init(argparse.Namespace(**vars(base), copilot=None)) == 0
    assert not (tmp_path / ".github" / "copilot-instructions.md").exists(), "plain init remembered off"


def test_plain_init_keeps_main_wiring_byte_for_byte(tmp_path, monkeypatch):
    """A repo set up without Copilot keeps every main-owned byte, including config, on a
    later plain init."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".git").mkdir()
    args = argparse.Namespace(repo="main-shape", service=None, interests=None, copilot=None,
                              no_seed=True, dry_run=False, force=False)
    assert cmd_init(args) == 0
    assert not (tmp_path / ".github").exists()
    # What main writes, as literals: a run compared with itself could not see a change.
    assert set(json.loads((tmp_path / ".okl" / "config.json").read_text())) == \
        {"repo", "okl_bin", "ci", "git_hook"}
    assert (tmp_path / ".mcp.json").read_text() == json.dumps({"mcpServers": {"okl": {
        "command": "/bin/sh",
        "args": ["-c", 'd=$CLAUDE_PROJECT_DIR; [ -n "$d" ] || d=.; exec "$d/.claude/hooks/okl-mcp.sh"']}}},
        indent=2) + "\n"
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert set(settings["hooks"]) == {"UserPromptSubmit", "Stop", "PostToolUse", "SessionStart"}
    shipped = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks"
    for hook in (tmp_path / ".claude" / "hooks").glob("*.sh"):
        assert hook.read_bytes() == (shipped / hook.name).read_bytes(), hook.name
    assert (tmp_path / ".claude" / "hooks" / "okl-mcp.sh").is_file()
    before = {p.relative_to(tmp_path): p.read_bytes()
              for p in tmp_path.rglob("*") if p.is_file()}

    assert cmd_init(args) == 0
    after = {p.relative_to(tmp_path): p.read_bytes()
             for p in tmp_path.rglob("*") if p.is_file()}
    assert after == before


def test_copilot_reuses_plugin_mcp_without_project_entry(tmp_path, monkeypatch, capsys):
    """The Claude plugin plus --copilot gets instructions, but never a second project MCP server,
    and init and its dry run both say Copilot has none."""
    import argparse

    from okl.cli.install import cmd_init

    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"okl@okl": True}})
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    args = argparse.Namespace(repo="plugin-copilot", service=None, interests=None,
                              copilot=True, claude=None, no_seed=True,
                              dry_run=True, force=False)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "no Copilot MCP server: okl's Claude Code plugin" in out, out
    assert ".github/okl-mcp.sh" not in out and ".mcp.json  " not in out, "the dry run lists no MCP write"
    args.dry_run = False
    assert cmd_init(args) == 0
    assert "GitHub Copilot has no okl MCP server here" in capsys.readouterr().out

    assert (tmp_path / ".github" / "copilot-instructions.md").is_file()
    assert not (tmp_path / ".mcp.json").exists()
    assert not (tmp_path / ".github" / "okl-mcp.sh").exists()
    assert not (tmp_path / ".claude").exists()


def test_copilot_dry_run_does_not_call_copilots_own_entry_claudes(tmp_path, monkeypatch, capsys):
    """With Claude Code wired and Copilot's entry already in .mcp.json, the real run keeps that
    entry and places Copilot's launcher, so the dry run lists the launcher, not a shared entry."""
    import argparse

    from okl.cli.install import COPILOT_MCP_ENTRY, cmd_init

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"okl": COPILOT_MCP_ENTRY}}))
    args = argparse.Namespace(repo="d", service=None, interests=None, dry_run=True,
                              copilot=True, claude=True)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "shares Claude Code's" not in out and ".github/okl-mcp.sh" in out, out


def test_copilot_reuses_existing_claude_mcp_entry(tmp_path, monkeypatch):
    """With Claude wired, --copilot writes only instructions; the main MCP entry and
    `.claude/hooks/okl-mcp.sh` stay byte-for-byte in place."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import MCP_ENTRY, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    base = argparse.Namespace(repo="both", service=None, interests=None, no_seed=True,
                              dry_run=False, force=False)
    assert cmd_init(argparse.Namespace(**vars(base), copilot=None, claude=True)) == 0
    launcher = tmp_path / ".claude" / "hooks" / "okl-mcp.sh"
    mcp = tmp_path / ".mcp.json"
    before_launcher, before_mcp = launcher.read_bytes(), mcp.read_bytes()

    assert cmd_init(argparse.Namespace(**vars(base), copilot=True, claude=True)) == 0

    assert json.loads(mcp.read_text())["mcpServers"]["okl"] == MCP_ENTRY
    assert launcher.read_bytes() == before_launcher and mcp.read_bytes() == before_mcp
    assert not (tmp_path / ".github" / "okl-mcp.sh").exists()


def test_copilot_preserves_custom_mcp_entry(tmp_path, monkeypatch, capsys):
    """Opting into Copilot never replaces a customized `okl` server entry and its environment."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    custom = {
        "mcpServers": {
            "okl": {
                "command": "okl",
                "args": ["mcp"],
                "env": {"OKL_SERVICE_URL": "https://okl.example.test"},
            }
        }
    }
    mcp = tmp_path / ".mcp.json"
    mcp.write_text(json.dumps(custom, indent=2) + "\n")
    before = mcp.read_bytes()
    args = argparse.Namespace(repo="custom", service=None, interests=None, copilot=True,
                              claude=False, no_seed=True, dry_run=False, force=False)

    assert cmd_init(args) == 0
    out = capsys.readouterr().out

    assert mcp.read_bytes() == before
    assert "existing okl server entry is customized" in out
    assert not (tmp_path / ".github" / "okl-mcp.sh").exists()


@pytest.mark.parametrize("flags", [["--no-claude", "--copilot"], ["--claude"]])
@pytest.mark.parametrize("body", [b'{"mcpServers": \n', b"[]\n", b'{"mcpServers": null}\n',
                                  b'{"mcpServers": []}\n'])
def test_an_mcp_json_okl_cannot_merge_into_stops_init_with_exit_2(
        body, flags, tmp_path, monkeypatch, capsys):
    """An .mcp.json that is not JSON, or not objects where okl merges, is never rewritten, and
    init exits 2 with the reason on stderr: what main does for invalid JSON (its backstop), now
    for Copilot's entry too, and for a wrong shape, which main answered with a traceback."""
    pytest.importorskip("mcp")
    from okl.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".git").mkdir()
    mcp = tmp_path / ".mcp.json"
    mcp.write_bytes(body)
    assert main(["init", "--repo", "shape", "--no-seed", *flags]) == 2
    err = capsys.readouterr().err
    assert mcp.read_bytes() == body
    assert ".mcp.json" in err and "re-run `okl init`" in err, err
    assert not (tmp_path / ".github" / "okl-mcp.sh").exists()


def test_copilot_mcp_is_registered_when_its_instruction_block_is_kept(tmp_path, monkeypatch, capsys):
    """An edited block init keeps still tells Copilot to call okl_check, so the opt-in, not the
    merge, decides the server: a kept block once left Copilot told to call a tool it lacked."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import COPILOT_MCP_ENTRY, _merge_copilot_instructions, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    assert _merge_copilot_instructions()
    path = tmp_path / ".github" / "copilot-instructions.md"
    path.write_text(path.read_text().replace("Before starting a task", "Before every task"))
    edited = path.read_bytes()
    args = argparse.Namespace(repo="kept", service=None, interests=None, copilot=True,
                              claude=False, no_seed=True, dry_run=False, force=False)
    assert cmd_init(args) == 0
    assert "! kept .github/copilot-instructions.md" in capsys.readouterr().out
    assert path.read_bytes() == edited
    assert json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["okl"] == COPILOT_MCP_ENTRY
    assert (tmp_path / ".github" / "okl-mcp.sh").is_file()


@pytest.mark.parametrize("flags", [["--copilot"], ["--no-copilot"], ["--no-copilot", "--dry-run"],
                                   ["--uninstall"]])
def test_a_folder_at_the_copilot_instructions_path_is_kept_not_a_traceback(
        flags, tmp_path, monkeypatch, capsys):
    """okl reads the instruction file before it rewrites it; a folder there (or a file it may not
    read) is named and kept, as a file that is not UTF-8 is, never an IsADirectoryError."""
    from okl.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".git").mkdir()
    (tmp_path / ".github" / "copilot-instructions.md").mkdir(parents=True)
    rc = main(["init", "--repo", "dir", "--no-seed", "--no-claude", *flags])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert ".github/copilot-instructions.md" in out and "unreadable" in out, out
    assert (tmp_path / ".github" / "copilot-instructions.md").is_dir()


def test_copilot_uninstall_removes_its_block_launcher_and_entry(tmp_path, monkeypatch, capsys):
    """--uninstall --dry-run names Copilot's wiring and writes nothing; --uninstall removes
    exactly okl's block, launcher and .mcp.json entry, and the team's own text stays."""
    import argparse

    pytest.importorskip("mcp")
    from okl.cli.install import cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".github").mkdir()
    team = tmp_path / ".github" / "copilot-instructions.md"
    team.write_text("# Team\n")
    base = dict(repo="un", service=None, interests=None, claude=False, no_seed=True, force=False)
    assert cmd_init(argparse.Namespace(**base, copilot=True, dry_run=False)) == 0
    assert (tmp_path / ".github" / "okl-mcp.sh").is_file()
    snapshot = {p: p.read_bytes() for p in (team, tmp_path / ".mcp.json",
                                            tmp_path / ".github" / "okl-mcp.sh")}
    capsys.readouterr()

    assert cmd_init(argparse.Namespace(**base, copilot=None, dry_run=True, uninstall=True)) == 0
    out = capsys.readouterr().out
    assert "would remove OKL's instruction block from .github/copilot-instructions.md" in out
    assert "would remove .github/okl-mcp.sh" in out and "would remove the okl MCP server" in out
    assert {p: p.read_bytes() for p in snapshot} == snapshot

    assert cmd_init(argparse.Namespace(**base, copilot=None, dry_run=False, uninstall=True)) == 0
    assert team.read_text() == "# Team\n"
    assert not (tmp_path / ".github" / "okl-mcp.sh").exists()
    assert "okl" not in json.loads((tmp_path / ".mcp.json").read_text()).get("mcpServers", {})


def test_copilot_block_upgrades_an_older_owned_block_and_keeps_ambiguous_markers(
        tmp_path, monkeypatch, capsys):
    """An older block okl wrote (its fingerprint still matches) is upgraded, in LF and CRLF;
    markers that do not pair are kept and named, by the merge and by --no-copilot."""
    import argparse

    from okl.cli.install import (
        COPILOT_BLOCK_END,
        COPILOT_BLOCK_SRC,
        COPILOT_BLOCK_START,
        _merge_copilot_instructions,
        _stamp_copilot_block,
        cmd_init,
    )

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".github").mkdir()
    path = tmp_path / ".github" / "copilot-instructions.md"
    shipped = _stamp_copilot_block(COPILOT_BLOCK_SRC.read_text())
    older = _stamp_copilot_block(shipped.replace("Before starting a task", "Before starting any task"))
    for nl in ("\n", "\r\n"):
        path.write_bytes(f"# Team{nl}{nl}{older}".replace("\n", nl).replace("\r\r", "\r").encode())
        capsys.readouterr()
        assert _merge_copilot_instructions()
        assert "✓ upgraded" in capsys.readouterr().out
        assert path.read_bytes() == f"# Team{nl}{nl}{shipped}".replace("\n", nl).replace("\r\r", "\r").encode()

    for text in (f"{COPILOT_BLOCK_START}\n{shipped}", f"{COPILOT_BLOCK_END}\n{COPILOT_BLOCK_START}\n"):
        path.write_text(text)
        assert not _merge_copilot_instructions()
        assert "markers are ambiguous" in capsys.readouterr().out
        assert path.read_text() == text
        args = argparse.Namespace(repo="amb", service=None, interests=None, copilot=False,
                                  claude=False, no_seed=True, dry_run=False, force=False)
        assert cmd_init(args) == 0
        assert "edited or ambiguous" in capsys.readouterr().out and path.read_text() == text


def test_copilot_without_the_mcp_extra_says_so_and_writes_no_entry(tmp_path, monkeypatch, capsys):
    """Without the mcp extra Copilot gets its instructions, a line saying why there are no
    tools, and no launcher or .mcp.json entry that would start a server that cannot run."""
    import argparse
    import sys

    from okl.cli.install import cmd_init

    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    args = argparse.Namespace(repo="nomcp", service=None, interests=None, copilot=True,
                              claude=False, no_seed=True, dry_run=False, force=False)
    assert cmd_init(args) == 0
    assert "MCP extra not installed" in capsys.readouterr().out
    assert (tmp_path / ".github" / "copilot-instructions.md").is_file()
    assert not (tmp_path / ".mcp.json").exists() and not (tmp_path / ".github" / "okl-mcp.sh").exists()


def test_mcp_launcher_reads_the_path_an_entry_execs():
    """An entry okl did not write is classified by the launcher it execs, never run."""
    from okl.cli.install import _mcp_launcher

    assert _mcp_launcher({"command": "/bin/sh", "args": ["-c", 'exec "$d/.github/okl-mcp.sh"']}) \
        == Path(".github/okl-mcp.sh")
    assert _mcp_launcher({"command": "okl", "args": ["mcp"]}) is None


def test_copilot_upgrades_an_owned_launcher_on_rerun(tmp_path, monkeypatch):
    """A live Copilot entry re-enters `_place_owned`, so an older owned launcher upgrades
    and a later --force can replace an edit."""
    import argparse

    pytest.importorskip("mcp")
    from okl import ownership
    from okl.cli.install import COPILOT_MCP_ENTRY, COPILOT_MCP_LAUNCHER, cmd_init

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".github").mkdir()
    shipped = (Path(__file__).resolve().parents[1] / "src/okl/scaffold/hooks/okl-mcp.sh").read_text()
    COPILOT_MCP_LAUNCHER.write_text(ownership.stamp(ownership.body(shipped) + "# older\n"))
    (tmp_path / ".mcp.json").write_text(json.dumps({
        "mcpServers": {"okl": COPILOT_MCP_ENTRY}
    }))
    args = argparse.Namespace(repo="upgrade", service=None, interests=None, copilot=True,
                              claude=False, no_seed=True, dry_run=False, force=False)

    assert cmd_init(args) == 0
    assert COPILOT_MCP_LAUNCHER.read_text() == shipped
    COPILOT_MCP_LAUNCHER.write_text(shipped + "# local edit\n")
    assert cmd_init(args) == 0
    assert COPILOT_MCP_LAUNCHER.read_text().endswith("# local edit\n")
    args.force = True
    assert cmd_init(args) == 0
    assert COPILOT_MCP_LAUNCHER.read_text() == shipped


def shutil_which(name):
    """Return the full path of the `name` executable, or skip the test when it is not installed."""
    import shutil
    found = shutil.which(name)
    if found is None:
        pytest.skip(f"{name} not available")
    return found


def test_prompt_hook_passes_hook_json_through_and_falls_back_for_an_older_okl(tmp_path):
    """The plugin updates from main; the CLI only when upgraded. A hook asking an older okl
    for --format hook must brief the old way, not block every prompt."""
    import json
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"
    (tmp_path / ".okl").mkdir(); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')
    stub = tmp_path / "okl"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "OKL_BIN": str(stub), "CLAUDE_PROJECT_DIR": str(tmp_path)}

    def run(body):
        stub.write_text("#!/bin/sh\n" + body + "\n"); stub.chmod(0o755)
        return subprocess.run(["bash", str(hook)], cwd=tmp_path, text=True, env=env,
                              input=json.dumps({"prompt": "x"}), capture_output=True)

    payload = '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "B"}, "systemMessage": "okl · briefed 1 lesson(s): x"}'
    r = run(f"echo '{payload}'")
    assert r.returncode == 0 and json.loads(r.stdout)["systemMessage"].startswith("okl · briefed"), r.stdout
    # An okl without --format hook: argparse says "invalid choice" and exits 2.
    older = ('for a in "$@"; do [ "$a" = hook ] && { echo "okl check: error: argument --format: '
             'invalid choice: \'hook\'" >&2; exit 2; }; done; echo "## OKL briefing (agent format)"')
    r = run(older)
    assert r.returncode == 0 and "OKL briefing (agent format)" in r.stdout, (r.returncode, r.stdout, r.stderr)



def test_prompt_hook_shrinks_the_briefing_on_request_and_survives_an_older_okl(tmp_path):
    """A full briefing is roughly 1,600 tokens on every prompt, a fifth of a small model's
    window. OKL_BRIEFING_LIMIT and OKL_BRIEFING_COMPACT=1 shrink it. Only a whole number
    above zero becomes --limit, so nothing else from the environment reaches okl; and an
    okl too old for --compact gets the full briefing rather than a blocked prompt."""
    import json
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"
    (tmp_path / ".okl").mkdir(); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')
    stub, seen = tmp_path / "okl", tmp_path / "args.txt"
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
            "OKL_BIN": str(stub), "CLAUDE_PROJECT_DIR": str(tmp_path)}
    payload = '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "B"}}'

    def run(body, **extra):
        stub.write_text("#!/bin/sh\n" + body + "\n"); stub.chmod(0o755)
        seen.write_text("")
        return subprocess.run(["bash", str(hook)], cwd=tmp_path, text=True, env={**base, **extra},
                              input=json.dumps({"prompt": "x"}), capture_output=True)

    record_and_brief = f'echo "$@" >> {seen}; echo \'{payload}\''

    # ASSERT (1) — both settings reach okl as flags.
    r = run(record_and_brief, OKL_BRIEFING_LIMIT="3", OKL_BRIEFING_COMPACT="1")
    assert let_through(r) and "--limit 3 --compact" in seen.read_text(), (r.stderr, seen.read_text())

    # ASSERT (2) — no settings, no extra flags: the default briefing is unchanged.
    r = run(record_and_brief)
    assert let_through(r) and "--limit" not in seen.read_text() and "--compact" not in seen.read_text()

    # ASSERT (3) — a limit that is not a whole number above zero is ignored, not passed on.
    # Nor is one past 9999: beyond any store, and past SQLite's range okl cannot run the query,
    # so the prompt would be blocked (review of quartzose#23).
    for bad in ("0", "00", "abc", "3; touch pwned", "-1", "a[$(touch pwned)]", "10000",
                "99999999999999999999"):
        r = run(record_and_brief, OKL_BRIEFING_LIMIT=bad)
        assert let_through(r) and "--limit" not in seen.read_text(), (bad, seen.read_text())
    assert not (tmp_path / "pwned").exists()
    # A leading zero is still a whole number above zero: no arithmetic reads 08 as octal (#356).
    r = run(record_and_brief, OKL_BRIEFING_LIMIT="08")
    assert r.returncode == 0 and "--limit 08" in seen.read_text(), (r.stderr, seen.read_text())

    # ASSERT (4) — an okl without --compact: argparse refuses it, and the hook briefs in full.
    older = (f'echo "$@" >> {seen}; for a in "$@"; do [ "$a" = --compact ] && {{ echo "okl: error: '
             f'unrecognized arguments: --compact" >&2; exit 2; }}; done; echo \'{payload}\'')
    r = run(older, OKL_BRIEFING_COMPACT="1")
    assert r.returncode == 0 and json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] == "B", (r.stdout, r.stderr)

def test_prompt_hook_retries_a_briefly_unavailable_store_but_not_a_missing_binary(tmp_path):
    """A repo that rebuilds its gitignored store from committed lessons has no store for
    about a second, and a prompt landing then was blocked for a fault that had healed. The
    retry lived in one repo's hand-edited hook until it was brought back here (#91)."""
    import json
    hook = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"
    (tmp_path / ".okl").mkdir(); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')
    stub, calls = tmp_path / "okl", tmp_path / "calls"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "OKL_BIN": str(stub), "CLAUDE_PROJECT_DIR": str(tmp_path)}

    def run(body, **over):
        # The stub logs each call before doing anything, so the count is the number of tries.
        calls.write_text("")
        stub.write_text(f"#!/bin/sh\necho call >> '{calls}'\n{body}\n"); stub.chmod(0o755)
        r = subprocess.run(["bash", str(hook)], cwd=tmp_path, text=True, env={**env, **over},
                           input=json.dumps({"prompt": "x"}), capture_output=True)
        return r, len(calls.read_text().splitlines())

    payload = '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "B"}, "systemMessage": "okl · briefed 1 lesson(s): x"}'

    # ASSERT (1) — the store is back on the second try: the prompt is briefed, not blocked.
    r, n = run(f"[ \"$(wc -l < '{calls}')\" -ge 2 ] && {{ echo '{payload}'; exit 0; }}\n"
               "echo 'OKL UNREACHABLE: store rebuilding' >&2; exit 2")
    assert r.returncode == 0 and "okl · briefed" in r.stdout and n == 2, (r.returncode, n, r.stderr)

    # ASSERT (2) — a store that stays gone still fails closed, after three tries, and the
    # block relays okl's own reason from the last one.
    r, n = run("echo 'OKL UNREACHABLE: store gone' >&2; exit 2")
    assert n == 3 and "store gone" in blocked(r), (r.returncode, n, r.stderr)

    # ASSERT (3) — a binary that cannot start is not retried: a second will not fix it. The
    # hook moves on to the next layer instead (#152); with no other okl to run, it blocks.
    r, n = run("exit 127", PATH="/usr/bin:/bin")
    assert blocked(r) and n == 1, (r.returncode, n, r.stderr)


def test_init_and_doctor_know_okls_own_plugin(tmp_path):
    """#45: okl ships as a Claude Code plugin too. If the plugin is enabled, `okl init`
    must not also register the project hooks (every prompt would be briefed twice and the
    Stop question asked twice), and `okl doctor` must report a repo where both are active.
    """
    import json
    import sys

    from okl import coexist

    proj, home = tmp_path / "p", tmp_path / "home"
    (proj / ".claude").mkdir(parents=True); (home / ".claude").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    # An "okl" from some other marketplace is not this plugin: init must still wire hooks.
    (home / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"okl@elsewhere": True}}))
    assert not coexist.okl_plugin_enabled(proj, home)
    (home / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"okl@okl": True}}))
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    env.pop("CLAUDE_CONFIG_DIR", None); env.pop("OKL_DATABASE_URL", None); env.pop("OKL_SERVICE_URL", None)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=proj, env=env,
                              capture_output=True, text=True)

    assert coexist.okl_plugin_enabled(proj, home)
    r = okl("init", "--repo", "p", "--ci")
    assert r.returncode == 0 and "plugin" in r.stdout, r.stdout
    settings = json.loads((proj / ".claude" / "settings.json").read_text()) \
        if (proj / ".claude" / "settings.json").exists() else {}
    assert "hooks" not in settings, "the plugin already provides the hooks"
    assert not (proj / ".claude" / "hooks").exists(), "no dead hook files beside the plugin's"
    assert (proj / ".github" / "workflows" / "okl-verify.yml").exists(), "CI is not the plugin's job"
    assert okl("doctor").returncode == 0

    # Hooks registered by hand as well: both would fire. doctor says so and exits 1.
    from okl.cli.install import HOOKS
    (proj / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
        {"type": "command", "command": next(c for e, _m, c, _t in HOOKS if e == "Stop")}]}]}}))
    r = okl("doctor")
    assert r.returncode == 1 and "twice" in r.stdout, r.stdout


def test_plugin_manifest_points_at_real_files_and_the_shipped_version():
    """#45: okl installs as a Claude Code plugin from this repo's root. A manifest path
    that does not exist fails silently at load time, and a plugin version that lags the
    package misleads `claude plugin update`. hooks.json must carry the top-level `hooks`
    key the plugin loader expects (the v0.1 file lacked it and was never loaded as one).
    """
    import json
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "okl"
    package = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert manifest["version"] == package, "plugin version must match pyproject"
    referenced = [manifest["hooks"], manifest["mcpServers"], *manifest["commands"], *manifest["agents"]]
    for rel in referenced:
        assert rel.startswith("./"), f"{rel}: plugin paths are relative to the plugin root"
        assert (root / rel).is_file(), f"{rel}: referenced by the manifest but missing"
    for rel in manifest.get("skills", []):
        assert rel.startswith("./") and (root / rel / "SKILL.md").is_file(), f"{rel}: skill missing"
    # With the plugin enabled, `okl init` skips the project wiring that installs these, so a skill init
    # installs and the plugin does not list was a skill plugin users never got (okl-plan, found by the
    # review before a push of #551).
    from okl.cli.install import PLAN_SKILL_SRC, REVIEW_SKILL_SRC
    for src in (REVIEW_SKILL_SRC, PLAN_SKILL_SRC):
        rel = "./" + src.parent.resolve().relative_to(root).as_posix()
        assert rel in manifest["skills"], f"{rel}: okl init installs it, the plugin does not list it"
    hooks = json.loads((root / manifest["hooks"]).read_text())
    assert set(hooks) == {"hooks"} and {"UserPromptSubmit", "Stop"} <= set(hooks["hooks"])
    for event in ("UserPromptSubmit", "Stop"):
        cmd = hooks["hooks"][event][0]["hooks"][0]["command"]
        # quoted: an install path with a space would otherwise split the command
        assert cmd.startswith('"${CLAUDE_PLUGIN_ROOT}"/hooks/'), cmd
        assert (root / cmd.replace('"${CLAUDE_PLUGIN_ROOT}"/', "")).is_file(), cmd
    market = json.loads((root / ".claude-plugin" / "marketplace.json").read_text())
    assert [p["name"] for p in market["plugins"]] == ["okl"] and market["name"] == "okl"
    # The plugin starts its MCP server through the launcher (#206); the repo's own .mcp.json is
    # the project form okl init writes, which a plugin's root variable would not resolve in.
    from okl.cli.install import MCP_ENTRY
    plugin_mcp = json.loads((root / manifest["mcpServers"]).read_text())["mcpServers"]["okl"]
    assert plugin_mcp["command"] == "${CLAUDE_PLUGIN_ROOT}/hooks/okl-mcp.sh"
    launcher = root / "hooks" / "okl-mcp.sh"
    assert launcher.is_file() and os.access(launcher, os.X_OK)
    assert json.loads((root / ".mcp.json").read_text())["mcpServers"]["okl"] == MCP_ENTRY


def test_registry_entry_starts_the_server_it_lists():
    """server.json lists okl on the official MCP Registry, whose clients start a PyPI
    server as `uvx <package>==<version> <args>`. Each numbered assertion is a way the
    listing would install a server that cannot start, or advertise the wrong one:
    1. uvx runs the command named after the package; with only `okl`, it refused.
    2. okl keeps the MCP SDK in an extra and uvx installs the bare package, so the entry
       must add the SDK itself, at the extra's own requirement.
    3. A version bump that skips server.json lists the previous release.
    4. The registry will not list a PyPI server whose README lacks the mcp-name line.
    5. `okl mcp` serves stdio only; an entry declaring HTTP or SSE would send clients to
       a port nothing listens on.
    """
    import json
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    server = json.loads((root / "server.json").read_text())
    [package] = server["packages"]
    assert package["registryType"] == "pypi" and package["identifier"] == project["name"]
    # 1
    assert project["scripts"][project["name"]] == project["scripts"]["okl"]
    assert [a["value"] for a in package["packageArguments"]] == ["mcp"]
    # 2
    assert [(a["name"], a["value"]) for a in package["runtimeArguments"]] == [
        ("--with", req) for req in project["optional-dependencies"]["mcp"]]
    # 3
    assert server["version"] == package["version"] == project["version"]
    # 4
    assert f"mcp-name: {server['name']}" in (root / "README.md").read_text()
    # 5
    assert package["transport"] == {"type": "stdio"}


def _git_hook_repo(tmp_path):
    """A repo with one commit and a bare remote to push to, an `okl` runner that uses this
    checkout's okl, and a `push` that goes through git, so git itself runs the hook."""
    repo, remote = tmp_path / "r", tmp_path / "remote.git"
    env = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           # The hook resolves okl from OKL_BIN first: this checkout, not a release on PATH.
           "OKL_BIN": f"{sys.executable} -m okl"}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)
    # Run from inside a git hook, GIT_DIR and friends would point every git call below at
    # that repo instead of cwd. git names the variables that locate a repository.
    for k in subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True,
                            text=True, check=True).stdout.split():
        env.pop(k, None)

    def git(*a, **kw):
        return subprocess.run(["git", *a], cwd=repo, env={**env, **kw}, capture_output=True,
                              text=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=repo, env=env,
                              capture_output=True, text=True)

    repo.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env=env)
    git("init", "-q")
    (repo / "a.py").write_text("x = 1\n")
    git("add", "a.py"); git("commit", "-qm", "a")
    git("remote", "add", "origin", str(remote))
    return repo, git, okl


def test_git_hook_blocks_a_push_only_when_lessons_drifted(tmp_path):
    """#90: `okl init --git-hook` installs a pre-push hook running `okl drift --gate`.

    A repo without CI had to copy a script into .git/hooks by hand. The hook blocks only
    on exit 1 (drift). Exit 2 (nothing checked, or no store) lets the push through with a
    warning: blocking there would stop every push from a clone with no store yet.
    """
    import time

    # ARRANGE — init with the hook: installed where git runs hooks, executable, remembered.
    repo, git, okl = _git_hook_repo(tmp_path)
    r = okl("init", "--repo", "r", "--git-hook", "--no-claude", "--no-seed", "--no-ci")
    hook = repo / ".git" / "hooks" / "pre-push"
    assert r.returncode == 0 and "pre-push drift gate" in r.stdout, r.stdout + r.stderr
    assert os.access(hook, os.X_OK)
    assert json.loads((repo / ".okl" / "config.json").read_text())["git_hook"] is True
    assert "already current" in okl("init", "--repo", "r", "--no-claude", "--no-seed").stdout

    # ACT/ASSERT 1 — no lesson governs a file: nothing checked (exit 2), so the push goes,
    # with a calm note on how to start rather than an error on every push (#204).
    p = git("push", "-q", "origin", "HEAD:main")
    assert p.returncode == 0 and "nothing to gate" in p.stderr, p.stderr
    assert "NOT CHECKED" not in p.stdout + p.stderr, p.stdout + p.stderr

    # 2 — a governed lesson, verified after its file's last change: clean, pushed.
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t",
              "--files", "a.py").stdout.strip().splitlines()[-1]
    assert okl("verify", rid, "--run", "true", "--expect", "").returncode == 0
    (repo / "b.txt").write_text("b\n"); git("add", "b.txt"); git("commit", "-qm", "b")
    p = git("push", "-q", "origin", "HEAD:main")
    assert p.returncode == 0 and "NOT CHECKED" not in p.stderr, p.stderr

    # 3 — the governed file changes after verification: drift, and the push is refused.
    # Committed a minute ahead: commit times are whole seconds, verification is in ms.
    later = f"@{int(time.time()) + 60} +0000"
    (repo / "a.py").write_text("x = 2\n")
    git("commit", "-qam", "c", GIT_COMMITTER_DATE=later, GIT_AUTHOR_DATE=later)
    p = git("push", "-q", "origin", "HEAD:main")
    assert p.returncode != 0 and "lessons drifted" in p.stderr, p.stderr
    assert git("push", "-q", "--no-verify", "origin", "HEAD:main").returncode == 0

    # Still drifted. Each push below needs a new commit, or git has nothing to push.
    def push_new_commit(name, **env):
        (repo / name).write_text(name); git("add", name); git("commit", "-qm", name)
        return git("push", "-q", "origin", "HEAD:main", **env)

    def stub(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n"); path.chmod(0o755)
        return path

    # No fallback can run okl from here: okl_bin pins a python whose okl module is gone
    # (it still exists, and `python -m okl` exits 1), and PATH holds no okl.
    fake_py = stub(tmp_path / "fakebin" / "python3",
                   f'[ "$1" = "-m" ] && {{ echo "No module named okl" >&2; exit 1; }}\n'
                   f'exec "{sys.executable}" "$@"')
    cfg_path = repo / ".okl" / "config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg_path.write_text(json.dumps({**cfg, "okl_bin": f"{fake_py} -m okl"}))
    no_okl = {"PATH": f"{fake_py.parent}:/usr/bin:/bin"}

    # 3a — the only working okl is under a directory with spaces: run whole, drift found.
    spaced = stub(tmp_path / "my tools" / "okl", f'exec "{sys.executable}" -m okl "$@"')
    p = push_new_commit("e.txt", OKL_BIN=str(spaced), **no_okl)
    assert p.returncode != 0 and "may be stale" in p.stdout + p.stderr, p.stdout + p.stderr

    # 3b — then only that broken python is left: its exit 1 is not drift.
    p = push_new_commit("f.txt", OKL_BIN="", **no_okl)
    assert p.returncode == 0 and "okl could not be found" in p.stderr, p.stderr
    cfg_path.write_text(json.dumps(cfg))

    # 3c — okl crashes (Python exits 1 on an uncaught exception): not drift, not blocked.
    crashy = stub(tmp_path / "crashy" / "okl",
                  '[ "$2" = "--help" ] && exit 0\necho "Traceback: boom" >&2; exit 1')
    p = push_new_commit("g.txt", OKL_BIN=str(crashy))
    assert p.returncode == 0 and "DRIFT NOT CHECKED (okl exit 1" in p.stderr, p.stderr

    # 3d — a drift report longer than a pipe buffer still blocks. Piped to `grep -q`, grep
    # exits at the first match, printf takes SIGPIPE, and pipefail read that as no match.
    big = stub(tmp_path / "big" / "okl",
               '[ "$2" = "--help" ] && exit 0\necho "OKL drift: 1 rule(s) may be stale"\n'
               'i=0; while [ $i -lt 20000 ]; do echo "  padding line $i of a long report"; '
               'i=$((i+1)); done; exit 1')
    p = push_new_commit("h.txt", OKL_BIN=str(big))
    assert p.returncode != 0 and "lessons drifted" in p.stderr, p.stderr[-500:]

    # 3e — a GUI client's PATH with no python3 and no okl: the pinned okl_bin is still read.
    import shutil
    bare = tmp_path / "bare-path"; bare.mkdir()
    for tool in ("bash", "git", "sed"):
        (bare / tool).symlink_to(shutil.which(tool))
    cfg_path.write_text(json.dumps({**cfg, "okl_bin": str(spaced)}, indent=2) + "\n")
    p = push_new_commit("i.txt", OKL_BIN="", PATH=str(bare))
    assert p.returncode != 0 and "may be stale" in p.stdout + p.stderr, p.stdout + p.stderr
    cfg_path.write_text(json.dumps(cfg))

    # 4 — no store at all (a fresh clone): not checked, and not blocked.
    (repo / ".okl" / "config.json").unlink()
    (repo / "c.txt").write_text("c\n"); git("add", "c.txt"); git("commit", "-qm", "d")
    p = git("push", "-q", "origin", "HEAD:main")
    assert p.returncode == 0 and "DRIFT NOT CHECKED" in p.stderr, p.stderr


def test_git_hook_never_replaces_another_hook_and_goes_where_git_looks(tmp_path):
    """#90's install rules: core.hooksPath (Husky and similar) is honoured; a pre-push hook
    okl did not write is never replaced, not even with --force; a hooks directory outside
    the repo is refused; doctor reports the hook and uninstall removes only okl's."""
    # ARRANGE — Husky's layout: hooks run from .husky/_, which already holds a pre-push.
    repo, git, okl = _git_hook_repo(tmp_path)
    git("config", "core.hooksPath", ".husky/_")
    theirs = repo / ".husky" / "_" / "pre-push"
    theirs.parent.mkdir(parents=True)
    base = ["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]

    # A binary hook (not UTF-8) is another tool's too: no traceback from init or doctor.
    binary = b"\x7fELF\x02\x01\xff\xfe\x00"
    theirs.write_bytes(binary)
    r = okl(*base, "--git-hook")
    assert r.returncode == 0 and theirs.read_bytes() == binary, r.stderr
    r = okl("doctor")
    assert "Traceback" not in r.stderr and "another tool's pre-push hook" in r.stdout, r.stderr
    theirs.write_text("#!/bin/sh\necho husky\n")

    # ACT/ASSERT 1 — their hook is kept, even under --force, and the line to add is printed.
    for extra in ([], ["--force"]):
        r = okl(*base, "--git-hook", *extra)
        assert r.returncode == 0 and "okl drift --gate || [ $? -ne 1 ] || exit 1" in r.stdout, r.stdout
        assert theirs.read_text() == "#!/bin/sh\necho husky\n"
    assert not (repo / ".git" / "hooks" / "pre-push").exists()
    assert "another tool's pre-push hook" in okl("doctor").stdout

    # 2 — with that slot free, okl's hook goes where git runs hooks: .husky/_, not .git/hooks.
    theirs.unlink()
    assert okl(*base).returncode == 0, "the recorded choice installs it on a plain re-run"
    assert "okl-fingerprint" in theirs.read_text()
    assert "pre-push drift gate: installed (.husky/_/pre-push)" in okl("doctor").stdout
    assert ".husky/_/pre-push" in okl(*base, "--dry-run").stdout

    # 3 — uninstall removes okl's hook, and only that.
    r = okl("init", "--uninstall")
    assert r.returncode == 0 and not theirs.exists(), r.stdout
    assert (repo / ".husky").is_dir()

    # 4 — a hooks directory outside the repo (a global core.hooksPath) is refused.
    shared = tmp_path / "shared-hooks"
    git("config", "core.hooksPath", str(shared))
    r = okl(*base, "--git-hook")
    assert r.returncode == 0 and "outside this directory" in r.stdout, r.stdout
    assert not shared.exists()

    # 5 — a symlinked hook slot is refused, not written through.
    git("config", "--unset", "core.hooksPath")
    hooks = repo / ".git" / "hooks"; hooks.mkdir(exist_ok=True)
    (hooks / "pre-push").symlink_to(tmp_path / "elsewhere")
    r = okl(*base, "--git-hook")
    assert "refused" in r.stdout and not (tmp_path / "elsewhere").exists(), r.stdout


def test_init_gates_drift_locally_by_default_and_keeps_an_existing_workflow(tmp_path):
    """The GitHub workflow is opt-in: it spends a private repo's Actions minutes and does
    nothing on another CI. By default init gates drift with the pre-push hook instead, and
    records both choices. A repo an older init gave the workflow keeps it on re-run, so
    upgrading okl never removes a gate."""
    # ARRANGE/ACT 1 — a fresh init with no flags.
    repo, git, okl = _git_hook_repo(tmp_path)
    wf = repo / ".github" / "workflows" / "okl-verify.yml"
    r = okl("init", "--repo", "r", "--no-claude", "--no-seed")
    cfg = json.loads((repo / ".okl" / "config.json").read_text())

    # ASSERT — no workflow, the hook instead, both recorded.
    assert r.returncode == 0 and "no GitHub Actions workflow" in r.stdout, r.stdout
    assert not wf.exists() and (repo / ".git" / "hooks" / "pre-push").exists()
    assert cfg["ci"] is False and cfg["git_hook"] is True, cfg

    # 2 — opting out of both is allowed, and said out loud.
    r = okl("init", "--repo", "r", "--no-claude", "--no-seed", "--no-git-hook")
    assert "drift is gated nowhere" in r.stdout, r.stdout

    # 3 — a repo an older init set up: the workflow is installed and nothing is recorded.
    old = tmp_path / "old"; old.mkdir()
    subprocess.run(["git", "init", "-q", str(old)], check=True)
    env = {k: v for k, v in os.environ.items() if k not in ("OKL_DATABASE_URL", "OKL_SERVICE_URL")}
    env["HOME"] = str(tmp_path)

    def okl_old(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=old, env=env,
                              capture_output=True, text=True)

    assert okl_old("init", "--repo", "o", "--no-claude", "--no-seed", "--ci").returncode == 0
    cfg_path = old / ".okl" / "config.json"
    legacy = {k: v for k, v in json.loads(cfg_path.read_text()).items() if k not in ("ci", "git_hook")}
    cfg_path.write_text(json.dumps(legacy))
    r = okl_old("init", "--repo", "o", "--no-claude", "--no-seed")
    cfg = json.loads(cfg_path.read_text())
    assert (old / ".github" / "workflows" / "okl-verify.yml").exists(), r.stdout
    assert not (old / ".git" / "hooks" / "pre-push").exists(), "a CI-gated repo gets no hook"
    assert cfg["ci"] is True and cfg["git_hook"] is False, cfg

    # 4 — another tool's file at the workflow's path is not a drift gate: it is kept, and
    # the hook gates drift instead, with or without --ci (init will not replace that file).
    for extra in ([], ["--ci"]):
        other = tmp_path / f"other{len(extra)}"; other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        theirs = other / ".github" / "workflows" / "okl-verify.yml"
        theirs.parent.mkdir(parents=True); theirs.write_text("name: someone else's\n")
        r = subprocess.run([sys.executable, "-m", "okl", "init", "--repo", "x", "--no-claude",
                            "--no-seed", *extra], cwd=other, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert theirs.read_text() == "name: someone else's\n"
        assert (other / ".git" / "hooks" / "pre-push").exists(), (extra, r.stdout)
        cfg = json.loads((other / ".okl" / "config.json").read_text())
        # Without --ci, that file must not be recorded as the CI gate this repo has.
        assert cfg["git_hook"] is True and cfg["ci"] is bool(extra), (extra, cfg)


def test_verify_writes_no_snapshot_nothing_reads(tmp_path):
    """#114: `okl verify` created okl-drift.json for CI even where init recorded no CI, so
    every verify left an untracked file. With "ci": false it writes none, unless a snapshot
    is committed: another CI or a hook may run the gate against that one."""
    # ARRANGE — the default init (no CI) and a lesson governing a file.
    repo, git, okl = _git_hook_repo(tmp_path)
    okl("init", "--repo", "r", "--no-claude", "--no-seed")
    snap = repo / "okl-drift.json"
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t",
              "--files", "a.py").stdout.strip().splitlines()[-1]

    # ACT/ASSERT 1 — verified: no snapshot, and verify says how to get one.
    r = okl("verify", rid, "--run", "true", "--expect", "")
    assert r.returncode == 0 and not snap.exists(), r.stdout
    assert "okl export --drift" in r.stdout, r.stdout

    # 2 — exported but not committed: still read by nothing, so not refreshed.
    assert okl("export", "--drift").returncode == 0 and snap.exists()
    before = snap.read_text()
    r = okl("verify", rid, "--run", "true", "--expect", "")
    assert "refreshed" not in r.stdout and snap.read_text() == before, r.stdout

    # 3 — committed: now something reads it, so verify keeps it current.
    git("add", "okl-drift.json"); git("commit", "-qm", "snapshot")
    r = okl("verify", rid, "--run", "true", "--expect", "")
    assert "refreshed okl-drift.json" in r.stdout and snap.read_text() != before, r.stdout


def test_scaffold_leaves_the_drift_workflow_to_init(tmp_path):
    """0.8.0 made okl's GitHub workflow opt-in (`okl init --ci`), but scaffold still stamped
    it. Run in the order scaffold's own "Next: `okl init`" line gives, init then found okl's
    workflow, recorded `ci: true` and installed no pre-push hook, so the opt-in default
    never applied. Run the other way round, init recorded no CI while scaffold put a
    workflow beside it, and `okl verify` refused to write the snapshot that workflow reads.
    """
    # ARRANGE / ACT — a git repo, scaffolded, then wired the way scaffold says to
    repo = tmp_path / "r"; repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    scaffold(target=str(repo), repo="r", claude_dir="dotclaude")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "HOME": str(tmp_path)}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)
    r = subprocess.run([sys.executable, "-m", "okl", "init", "--repo", "r", "--no-claude",
                        "--no-seed"], cwd=repo, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

    # ASSERT (1) — scaffold stamped the method kit's own workflow, not okl's drift workflow
    assert (repo / ".github" / "workflows" / "method-gates.yml").exists()
    assert not (repo / ".github" / "workflows" / "okl-verify.yml").exists()
    # ASSERT (2) — so init applied the 0.8.0 default: the pre-push gate, recorded
    cfg = json.loads((repo / ".okl" / "config.json").read_text())
    assert cfg.get("ci") is False and cfg.get("git_hook") is True, cfg
    hooks = subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-path", "hooks"],
                           capture_output=True, text=True, check=True).stdout.strip()
    assert (repo / hooks / "pre-push").exists() or Path(hooks, "pre-push").exists()


def test_server_json_description_fits_the_registry_limit():
    """The MCP Registry refuses a server.json whose description is over 100 characters
    (a 422 naming body.description on the 0.8.9 publish, 2026-10-23); the PyPI description
    has no such limit, so the two may differ, and this is the check the publish lacked."""
    server = json.loads((Path(__file__).resolve().parents[1] / "server.json").read_text())
    assert len(server["description"]) <= 100, len(server["description"])
    assert server["description"].startswith("Keeps your agent true to your rules")   # the thesis claim, shortened



def _install_step(workflow: str) -> str:
    """The shell of the workflow's `Install okl` step."""
    step = workflow.split("- name: Install okl", 1)[1].split("\n      - name:", 1)[0]
    lines = step.split("run: |", 1)[1].splitlines()[1:]
    return "\n".join(line[10:] if line.startswith(" " * 10) else line for line in lines)


@pytest.mark.parametrize("case", [
    ("checkout", None, 0, "pip install -e ."),
    ("pinned", "0.11.0\n", 0, "pip install observed-knowledge-ledger==0.11.0"),
    ("pinned", " 0.11.0rc1 \r\n", 0, "pip install observed-knowledge-ledger==0.11.0rc1"),
    ("bare", None, 0, "pip install observed-knowledge-ledger"),
    ("pinned", "latest\n", 1, "found: latest"),
    ("pinned", "0.11.0;curl x\n", 1, "found: 0.11.0;curlx"),
    ("pinned", " \n", 1, "found: "),
])
def test_the_ci_workflow_installs_the_checkout_the_pinned_release_or_the_newest(tmp_path, case):
    """okl's own repo installs its checkout; a repo okl init pinned installs that release; a
    workflow copied by hand, with no pin, installs the newest. A pin that is not a release
    version stops the step with an error naming the file, before pip sees it (0.11.0). Each
    case is the repo, the pin's text, the step's exit code, and its last line."""
    # ARRANGE — the shipped step, a pip that only says what it was asked, and the repo's state.
    setup, pin, code, last = case
    root = Path(__file__).resolve().parents[1]
    script = _install_step((root / "src/okl/scaffold/ci/okl-verify.yml").read_text())
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    (bin_dir / "pip").write_text('#!/bin/sh\necho "pip $*"\n'); (bin_dir / "pip").chmod(0o755)
    repo = tmp_path / "repo"; (repo / ".github").mkdir(parents=True)
    if setup == "checkout":
        (repo / "src" / "okl").mkdir(parents=True); (repo / "src" / "okl" / "__init__.py").write_text("")
    if pin is not None:
        (repo / ".github" / "okl-version").write_text(pin)

    # ACT — strict, as a careful CI would run it: an unset variable or a failed pipe stops it.
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], cwd=repo, capture_output=True,
                       text=True, env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})

    # ASSERT
    assert r.returncode == code, (r.stdout, r.stderr)
    assert r.stdout.splitlines()[-1] == last, r.stdout
    if code:
        assert r.stdout.startswith("::error file=.github/okl-version::"), r.stdout
        assert "pip " not in r.stdout, r.stdout


@pytest.mark.parametrize("case", [
    (None, "0.11.0", "0.11.0", "CI pinned to okl 0.11.0"),
    ("0.11.0", "0.11.0", "0.11.0", "already pinned"),
    ("0.10.0", "0.11.0", "0.11.0", "CI pinned to okl 0.11.0"),
    ("0.12.0", "0.11.0", "0.12.0", "newer than this okl"),
    ("0.10.0", None, "0.10.0", "dev or source build"),
    (None, None, None, "installs the newest okl release"),
    ("0.9.9", "0.10.0", "0.10.0", "CI pinned to okl 0.10.0"),        # numbers, not text
    ("0.11.0", "0.11.0rc1", "0.11.0", "newer than this okl"),        # a candidate is not a final
    ("0.11.0rc1", "0.11.0", "0.11.0", "CI pinned to okl 0.11.0"),
    ("0.11.0b2", "0.11.0rc1", "0.11.0rc1", "CI pinned to okl 0.11.0rc1"),
    ("0.11.0.post1", "0.11.0", "0.11.0.post1", "newer than this okl"),
    ("0.11.0", "0.11.0.post1", "0.11.0.post1", "CI pinned to okl 0.11.0.post1"),
    ("0.11", "0.11.0", "0.11", "already pinned"),                    # the same release
    ("latest", "0.11.0", "0.11.0", "CI pinned to okl 0.11.0"),       # not a version: replaced
])
def test_okl_init_ci_moves_the_pin_forward_only(tmp_path, monkeypatch, capsys, case):
    """The pin is written for a release install and moved up after an upgrade, never back: a
    teammate on an older okl, or on a dev build, leaves it as it is (0.11.0). Each case is the
    pin before, this okl's pinnable version, the pin after, and what init says."""
    from okl.cli import install
    current, ours, after, says = case
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(install, "_pinnable_version", lambda: ours)
    pin = tmp_path / ".github" / "okl-version"
    if current:
        pin.parent.mkdir(); pin.write_text(current + "\n")

    install._pin_okl_version()

    assert (pin.read_text().strip() if pin.exists() else None) == after
    assert says in capsys.readouterr().out


def test_okl_init_ci_keeps_a_pin_file_it_cannot_read(tmp_path, monkeypatch, capsys):
    """A version file that is not UTF-8 crashed init with a traceback (CI review, 0.11.0): it is
    kept as it is and named, since okl cannot tell it is its own."""
    from okl.cli import install
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(install, "_pinnable_version", lambda: "0.11.0")
    pin = tmp_path / ".github" / "okl-version"; pin.parent.mkdir(); pin.write_bytes(b"\xff\xfe0.11\n")

    install._pin_okl_version()

    assert pin.read_bytes() == b"\xff\xfe0.11\n"
    assert "kept .github/okl-version: unreadable (UnicodeDecodeError)" in capsys.readouterr().out


def test_okl_init_ci_pins_nothing_in_okls_own_repo(tmp_path, monkeypatch):
    """okl's own workflow installs the checkout, so no pin is written beside it."""
    from okl.cli import install
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src" / "okl").mkdir(parents=True); (tmp_path / "src" / "okl" / "__init__.py").write_text("")
    monkeypatch.setattr(install, "_pinnable_version", lambda: "0.11.0")

    install._pin_okl_version()

    assert not (tmp_path / ".github" / "okl-version").exists()


class _Dist:
    """An installed distribution, as importlib.metadata shows it: PEP 610's direct_url.json is
    present for an editable, local-path or VCS install, and absent for one from an index."""
    def __init__(self, direct_url):
        self._direct_url = direct_url

    def read_text(self, name):
        return self._direct_url if name == "direct_url.json" else None


@pytest.mark.parametrize(("version", "direct_url", "pinned"), [
    ("0.11.0", None, "0.11.0"),
    ("0.11.0rc1", None, "0.11.0rc1"),
    ("0.11.0.post1", None, "0.11.0.post1"),
    ("0.11.0", '{"dir_info": {"editable": true}, "url": "file:///src/okl"}', None),
    ("0.11.0.dev1", None, None),
    ("0.11.0+local", None, None),
    ("unknown", None, None),
])
def test_only_a_release_installed_from_an_index_is_pinned(monkeypatch, version, direct_url, pinned):
    """An editable install reports a plain version PyPI may not hold yet (the 0.11.0 review), and
    a dev or local build has no release: neither is pinned."""
    import importlib.metadata

    import okl
    from okl.cli import install
    monkeypatch.setattr(okl, "__version__", version)
    monkeypatch.setattr(importlib.metadata, "distribution", lambda _name: _Dist(direct_url))

    assert install._pinnable_version() == pinned


@pytest.mark.parametrize("failure", ["not installed", "unreadable", "undecodable"])
def test_install_metadata_that_cannot_be_read_pins_nothing(monkeypatch, failure):
    """With no readable install record, nothing shows a release from an index: pin nothing, as
    for a dev build, rather than fail init (0.11.0 review)."""
    import importlib.metadata

    from okl.cli import install
    errors = {"not installed": importlib.metadata.PackageNotFoundError("observed-knowledge-ledger"),
              "unreadable": PermissionError("direct_url.json"),
              "undecodable": UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")}

    def distribution(_name):
        raise errors[failure]

    monkeypatch.setattr(importlib.metadata, "distribution", distribution)
    assert install._pinnable_version() is None


@pytest.fixture
def ci_repo(tmp_path, monkeypatch, capsys):
    """An empty git repo as cwd, and `init(version, *flags)`: `okl init --ci` run in-process by a
    release install of okl `version` (None: a dev build), returning what it printed."""
    from okl.cli import install, main
    repo = tmp_path / "r"; repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(tmp_path))

    def init(version, *flags):
        monkeypatch.setattr(install, "_pinnable_version", lambda: version)
        assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--ci", *flags]) == 0
        return capsys.readouterr().out

    return repo, init


def test_okl_init_ci_writes_the_pin_and_moves_it_beside_an_edited_workflow(ci_repo):
    """End to end through `okl init --ci`: the pin is written with the workflow, and after an
    upgrade it moves even though the workflow, edited (Dependabot bumps it), is kept as it is.
    Deleting the pin call from init broke no test before this one (0.11.0 review)."""
    repo, init = ci_repo
    wf, pin = repo / ".github" / "workflows" / "okl-verify.yml", repo / ".github" / "okl-version"

    out = init("0.11.0")
    assert wf.exists() and pin.read_text() == "0.11.0\n", out
    out = init("0.11.0")
    assert "already pinned" in out and pin.read_text() == "0.11.0\n", out

    edited = wf.read_text().replace("runs-on: ubuntu-latest", "runs-on: ubuntu-24.04")
    assert edited != wf.read_text()
    wf.write_text(edited)
    out = init("0.12.0")
    assert f"! kept {Path('.github/workflows/okl-verify.yml')}" in out, out
    assert wf.read_text() == edited and pin.read_text() == "0.12.0\n", out


def test_okl_init_ci_pins_nothing_beside_another_tools_workflow(ci_repo):
    """A file okl did not write holds the workflow's path: it is kept, and no pin goes beside it,
    since nothing would read one (0.11.0 review)."""
    repo, init = ci_repo
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "okl-verify.yml").write_text("name: someone else's\n")

    out = init("0.11.0")

    assert not (repo / ".github" / "okl-version").exists()
    assert "no CI pin written" in out, out


@pytest.mark.parametrize("keeps_comment", [False, True])
def test_okl_init_ci_pins_nothing_beside_an_edited_workflow_that_does_not_read_it(ci_repo, keeps_comment):
    """An okl workflow from before 0.11.0, edited since and so kept, installs the newest okl
    whatever the pin says: init wrote the pin there and said "CI pinned" (the 0.11.0 release
    sweep). It writes none, says why, and the dry run promises none; --force replaces the
    workflow, and then pins. A comment naming the file is not a read (review of the release)."""
    repo, init = ci_repo
    wf, pin = repo / ".github" / "workflows" / "okl-verify.yml", repo / ".github" / "okl-version"
    init("0.11.0")
    pin.unlink()
    old = "\n".join(line for line in wf.read_text().splitlines()
                    if "okl-version" not in line or (keeps_comment and line.lstrip().startswith("#"))) + "\n"
    assert ("# .github/okl-version" in old) == keeps_comment
    assert old != wf.read_text()
    wf.write_text(old)

    assert "does not read .github/okl-version" in init("0.12.0", "--dry-run")
    out = init("0.12.0")
    assert "! no CI pin written" in out and "does not read .github/okl-version" in out, out
    assert not pin.exists() and wf.read_text() == old

    out = init("0.12.0", "--force")
    assert pin.read_text() == "0.12.0\n", out


def test_okl_init_ci_pins_nothing_beside_a_refused_symlink(ci_repo, tmp_path):
    """A workflow path that is a symlink is refused, not followed, even when it points at okl's
    own workflow, and no pin goes beside it (0.11.0 review)."""
    from okl.cli import install
    repo, init = ci_repo
    target = tmp_path / "okl-verify.yml"; target.write_text(install.WORKFLOW_SRC.read_text())
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "okl-verify.yml").symlink_to(target)

    out = init("0.11.0")

    assert not (repo / ".github" / "okl-version").exists()
    assert "refused" in out and "no CI pin written" in out, out


@pytest.mark.parametrize(("version", "foreign", "says"), [
    ("0.11.0", False, ".github/okl-version"),
    (None, False, "(no CI pin: this okl is a dev or source build"),
    ("0.11.0", True, "is not okl's workflow, and is kept)"),
])
def test_okl_init_ci_dry_run_lists_the_pin(ci_repo, version, foreign, says):
    """`--dry-run` lists every path init would touch, the pin among them, and promises no pin
    where the real run writes none: beside another tool's workflow (0.11.0 review)."""
    repo, init = ci_repo
    wf = repo / ".github" / "workflows" / "okl-verify.yml"
    if foreign:
        wf.parent.mkdir(parents=True); wf.write_text("name: someone else's\n")

    out = init(version, "--dry-run")

    assert says in out, out
    assert not (repo / ".github" / "okl-version").exists()
    assert wf.exists() == foreign


def test_uninstall_removes_the_pin_with_the_workflow_and_keeps_it_with_an_edited_one(tmp_path):
    """The pin goes with okl's workflow and only with it: beside a workflow uninstall keeps, or
    with no okl workflow beside it, it stays (0.11.0)."""
    repo, _git, okl = _git_hook_repo(tmp_path)
    wf, pin = repo / ".github" / "workflows" / "okl-verify.yml", repo / ".github" / "okl-version"
    assert okl("init", "--repo", "r", "--no-claude", "--no-seed", "--ci").returncode == 0
    pin.write_text("0.11.0\n")

    # An edited workflow is kept, and its pin with it.
    wf.write_text(wf.read_text() + "# a local edit\n")
    r = okl("init", "--uninstall")
    assert wf.exists() and pin.exists() and "the pin of the kept workflow" in r.stdout, r.stdout

    # An unedited one goes, and its pin with it; the dry run says so and removes nothing.
    assert okl("init", "--repo", "r", "--no-claude", "--no-seed", "--ci", "--force").returncode == 0
    r = okl("init", "--uninstall", "--dry-run")
    assert f"would remove {Path('.github/okl-version')}" in r.stdout and pin.exists(), r.stdout
    r = okl("init", "--uninstall")
    assert not wf.exists() and not pin.exists(), r.stdout

    # With no okl workflow beside it, nothing says the file is okl's: it stays.
    pin.write_text("0.11.0\n")
    r = okl("init", "--uninstall")
    assert pin.exists() and "no okl workflow beside it" in r.stdout, r.stdout


def test_init_replaces_an_earlier_builds_copilot_entry_and_uninstall_knows_it(tmp_path, monkeypatch, capsys):
    """Each Copilot entry builds of #581 wrote before the fix is replaced by the current one on the
    next `init --copilot`, launcher in place or not; kept, the PWD-climbing ones left VS Code's
    Copilot agent host with no okl tools (CodeRabbit, on the fix). Uninstall removes each."""
    pytest.importorskip("mcp")
    import shutil

    from okl.cli.install import (
        COPILOT_MCP_ENTRY,
        LEGACY_COPILOT_MCP_ENTRIES,
        _install_copilot_mcp,
        _uninstall_mcp,
    )

    shipped = Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh"
    assert len(LEGACY_COPILOT_MCP_ENTRIES) == 4 and COPILOT_MCP_ENTRY not in LEGACY_COPILOT_MCP_ENTRIES
    for i, old in enumerate(LEGACY_COPILOT_MCP_ENTRIES):
        for with_launcher in (True, False):
            repo = tmp_path / f"r{i}{with_launcher}"
            (repo / ".github").mkdir(parents=True)
            monkeypatch.chdir(repo)
            if with_launcher:
                shutil.copy2(shipped, repo / ".github" / "okl-mcp.sh")
            other = {"command": "x", "args": []}
            (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"okl": old, "other": other}}))
            _install_copilot_mcp()
            servers = json.loads((repo / ".mcp.json").read_text())["mcpServers"]
            assert servers == {"okl": COPILOT_MCP_ENTRY, "other": other}, (i, with_launcher, servers)
            assert (repo / ".github" / "okl-mcp.sh").read_text() == shipped.read_text()
            capsys.readouterr()
            (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"okl": old}}))
            assert _uninstall_mcp("removed", False) == []
            assert json.loads((repo / ".mcp.json").read_text())["mcpServers"] == {}


def test_copilot_sharing_claudes_entry_says_when_the_kept_launcher_is_not_okls(tmp_path, monkeypatch, capsys):
    """Copilot sharing Claude Code's entry finds the repo in VS Code's agent host only through the
    launcher's own `pwd -P` start, so init reads the launcher it kept: an edited one is named with
    `okl init --force`, in the real run and the dry run alike (the lesson review of the fix)."""
    pytest.importorskip("mcp")
    import argparse

    from okl.cli.install import KEPT_LAUNCHER_NOTE, MCP_ENTRY, _install_copilot_mcp, cmd_init

    shipped = (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "hooks" / "okl-mcp.sh").read_text()
    monkeypatch.setenv("HOME", str(tmp_path))
    for edited in (False, True):
        repo = tmp_path / f"r{edited}"
        (repo / ".claude" / "hooks").mkdir(parents=True)
        monkeypatch.chdir(repo)
        (repo / ".claude" / "hooks" / "okl-mcp.sh").write_text(shipped + ("# my change\n" if edited else ""))
        (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"okl": MCP_ENTRY}}))
        capsys.readouterr()
        _install_copilot_mcp()
        out = capsys.readouterr().out
        assert "already registered" in out and (KEPT_LAUNCHER_NOTE in out) == edited, (edited, out)
        for force in (False, True):
            args = argparse.Namespace(repo="d", service=None, interests=None, dry_run=True,
                                      copilot=True, claude=True, force=force)
            assert cmd_init(args) == 0
            out = capsys.readouterr().out
            assert "shares Claude Code's" in out, out
            assert (KEPT_LAUNCHER_NOTE in out) == (edited and not force), (edited, force, out)
