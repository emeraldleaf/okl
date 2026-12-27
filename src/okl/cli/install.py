"""`okl init`, `okl connect` and `okl scaffold`: wiring okl into a repo, and taking it out.

Everything here writes into somebody else's repository, so every write is idempotent
and non-clobbering: an edited file is kept, a symlinked destination is refused, and
`okl init --uninstall` removes only what okl installed.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from .. import core
from ..client import (
    Client,
    OKLNotConfiguredError,
    _config_in,
    _find_config,
    _linked_worktree,
    _tracked,
    load_config,
    review_setting,
    save_config,
    warm_gap,
)
from ..gitenv import git_env
from .on_edit import HOOK_TIMEOUT, quick_hint
from .on_edit import KEY as ON_EDIT_KEY
from .packs import _empty_store_guidance, _seed_first_run


def _merge_hook_settings(claude: Path) -> bool:
    """Register okl's hooks (HOOKS) in .claude/settings.json. Idempotent: existing settings and
    unrelated hooks are preserved; an already-registered okl hook is left alone. A hook
    that is installed but unregistered is a surface nobody runs."""
    settings_path = claude / "settings.json"
    if _refuse_symlink(settings_path):
        return False
    try:
        settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    except json.JSONDecodeError:
        print(f"! {settings_path} is not valid JSON — not touching it; register the hooks manually.")
        return False
    hooks_cfg = settings.setdefault("hooks", {})
    changed = False
    # The task briefing is UserPromptSubmit, not PreToolUse: plain stdout reaches the model only
    # from UserPromptSubmit and SessionStart, and a PreToolUse briefing printed that way fired
    # unread (REPORT §8). The read hook returns JSON `additionalContext`, which does reach it from
    # PostToolUse, next to the read's result: measured, 5 of 5 (REPORT §4aj).
    for event, matcher, command, timeout in HOOKS:
        entries = hooks_cfg.setdefault(event, [])
        mine = [h for e in entries for h in e.get("hooks", [])
                if h.get("command", "").endswith(Path(command).name)]
        if mine:
            # Registered already: keep it, and give it okl's timeout only where it has none or one
            # okl wrote for that hook, so a change to okl's value reaches an older settings file while a value
            # the person chose stays theirs (lesson n_967ef9825472: never clobber).
            for h in mine:
                wrote = OKL_WROTE_TIMEOUTS.get(Path(command).name, frozenset())
                if timeout and h.get("timeout") != timeout and h.get("timeout") in (None, *wrote):
                    h["timeout"] = timeout
                    changed = True
            continue
        hook: dict = {"type": "command", "command": command}
        if timeout:
            hook["timeout"] = timeout
        entry: dict = {"hooks": [hook]}
        if matcher:
            entry = {"matcher": matcher, **entry}
        entries.append(entry)
        changed = True
    if changed:
        settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    return changed


# The usual forms of what would undo the owner's approval from inside a Claude Code session
# (#329): editing branch protection or rulesets through the REST or GraphQL API (matching is
# case-sensitive, so both spellings), and merging past the rules, as an admin or through the API.
# They advise the agent; GitHub enforces. A Bash rule does not match `sh -c '...'`, gh called by
# its full path or `git push` (Claude Code's permissions docs), so they never stand in for the
# branch rule. `*protection*` also stops reading protection through the agent's shell; `okl
# doctor` reads it itself. Uninstall removes these exact strings, an identical one you wrote too.
OWNER_DENY = ("Bash(gh api *protection*)", "Bash(gh api *Protection*)", "Bash(gh api *rulesets*)",
              "Bash(gh api *Ruleset*)", "Bash(gh api *pulls/*/merge*)", "Bash(gh pr merge *--admin*)")


# Seconds okl registers the prompt hook with. It is Claude Code's default for that event, written down
# because okl's waits are budgeted against it: past it the prompt goes through unbriefed.
# tests/test_remote_failures.py adds up the waits that have a limit. Loading a model and the word search
# have none, and model work already started when `model_wait` runs out is finished.
PROMPT_HOOK_TIMEOUT = 30

# okl registers exactly these commands; uninstall removes exactly these and nothing else. Each is
# (event, the tools it answers for events Claude Code filters by tool, command, seconds Claude
# Code may run it, or None for its default). The read hook briefs the lessons governing a file
# when it is read, which comes before an edit (#94); the edit hook runs every approved check after an
# edit, the edited file's lessons first (#435, #450), under a timeout of okl's own: Claude Code's
# default for a PostToolUse hook is ten minutes, not the minute okl's budget was written for. The
# session-start hook forgets what the read hook briefed once a compaction or /clear has taken the
# lessons' text out of the agent's context (#577).
HOOKS: tuple[tuple[str, str | None, str, int | None], ...] = (
    ("UserPromptSubmit", None, '"$CLAUDE_PROJECT_DIR"/.claude/hooks/userpromptsubmit-okl-check.sh',
     PROMPT_HOOK_TIMEOUT),
    ("Stop", None, '"$CLAUDE_PROJECT_DIR"/.claude/hooks/stop-okl-encode.sh', None),
    ("PostToolUse", "Read", '"$CLAUDE_PROJECT_DIR"/.claude/hooks/posttooluse-okl-read.sh', None),
    ("PostToolUse", "Edit|Write|MultiEdit|NotebookEdit",
     '"$CLAUDE_PROJECT_DIR"/.claude/hooks/posttooluse-okl-edit.sh', HOOK_TIMEOUT),
    ("SessionStart", "compact|clear",
     '"$CLAUDE_PROJECT_DIR"/.claude/hooks/sessionstart-okl-forget.sh', None),
)
# Every timeout okl has written, by hook script. Init replaces one of a hook's own, or a missing one,
# with the current value; any other is the person's and is kept, so a value okl wrote for one hook is
# never taken for okl's on another. Changing a timeout? Add the old value here, or repos set up before
# the change keep it.
OKL_WROTE_TIMEOUTS = {"posttooluse-okl-edit.sh": frozenset({60}),
                      "userpromptsubmit-okl-check.sh": frozenset({30})}


# The MCP server starts through .claude/hooks/okl-mcp.sh, which finds okl in the hooks'
# layers (#206): a bare "okl" failed with ENOENT in a session launched without the shell's
# PATH. Claude Code sets CLAUDE_PROJECT_DIR in the server's environment, not its own, so the
# shell reads it at start; `$VAR` without braces, because .mcp.json expands `${VAR}` itself,
# when loading, where it is unset.
MCP_ENTRY = {"command": "/bin/sh",
             "args": ["-c", 'd=$CLAUDE_PROJECT_DIR; [ -n "$d" ] || d=.; exec "$d/.claude/hooks/okl-mcp.sh"']}
# What okl wrote before: init upgrades it, uninstall still recognises it.
LEGACY_MCP_ENTRIES = ({"command": "okl", "args": ["mcp"]},)
MCP_LAUNCHER = Path(".claude/hooks/okl-mcp.sh")
# Copilot's entry, for a repo where Claude Code's is not there to share. VS Code sets no
# CLAUDE_PROJECT_DIR, so it starts from the working directory, made absolute (a relative start
# never reaches "/" by dirname), and climbs to the launcher, never past the repository's own
# root (the first folder holding .git): an ancestor's launcher is not this repo's. It runs the
# launcher FROM the root, because the instruction block has Copilot pass repo-relative paths,
# and okl reads a relative path from the working directory; it hands the launcher that root as
# CLAUDE_PROJECT_DIR, whose cd would otherwise read a relative value again from the root.
# The working directory comes from `pwd -P`, never from $PWD: VS Code's Copilot agent host
# starts the server in the workspace but passes on its own PWD=/, the shell kept it, and the
# climb from / found no launcher, so a Copilot session had no okl tools (the VS Code check
# before tagging 0.23.0). `$VAR` without braces, as above.
COPILOT_MCP_ENTRY = {"command": "/bin/sh",
                     "args": ["-c",
                              'w=$(pwd -P); s=$CLAUDE_PROJECT_DIR; [ -n "$s" ] || s=$w; '
                              'case $s in /*) ;; *) s=$w/$s;; esac; d=$s; '
                              'while [ ! -f "$d/.github/okl-mcp.sh" ]; do '
                              '[ ! -e "$d/.git" ] && p=$(dirname "$d") && [ "$p" != "$d" ] || '
                              '{ echo "okl MCP server: no .github/okl-mcp.sh in the repository at '
                              'or above $s; run okl init --copilot there" >&2; exit 1; }; '
                              'd=$p; done; CLAUDE_PROJECT_DIR=$d; export CLAUDE_PROJECT_DIR; '
                              'cd "$d" && exec "$d/.github/okl-mcp.sh"']}
COPILOT_MCP_LAUNCHER = Path(".github/okl-mcp.sh")
# Copilot's entries from builds of #581 before this one, none of them released: init replaces each
# with COPILOT_MCP_ENTRY, and uninstall recognises it. All but the first climbed from an inherited PWD,
# which VS Code's Copilot agent host passes on as /, so a repo set up with them had no okl tools
# there until init rewrote the entry (CodeRabbit, on the fix).
LEGACY_COPILOT_MCP_ENTRIES = (
    {"command": "/bin/sh", "args": ["-c",
        'd=$CLAUDE_PROJECT_DIR; [ -n "$d" ] || d=.; exec "$d/.github/okl-mcp.sh"']},
    {"command": "/bin/sh", "args": ["-c",
        'd=${CLAUDE_PROJECT_DIR:-$PWD}; while [ "$d" != / ] && [ ! -f "$d/.github/okl-mcp.sh" ]; do d=$(dirname "$d"); done; exec "$d/.github/okl-mcp.sh"']},
    {"command": "/bin/sh", "args": ["-c",
        's=$CLAUDE_PROJECT_DIR; [ -n "$s" ] || s=$PWD; case $s in /*) ;; *) s=$PWD/$s;; esac; d=$s; while [ ! -f "$d/.github/okl-mcp.sh" ]; do [ ! -e "$d/.git" ] && p=$(dirname "$d") && [ "$p" != "$d" ] || { echo "okl MCP server: no .github/okl-mcp.sh in the repository at or above $s; run okl init --copilot there" >&2; exit 1; }; d=$p; done; cd "$d" && exec "$d/.github/okl-mcp.sh"']},
    {"command": "/bin/sh", "args": ["-c",
        's=$CLAUDE_PROJECT_DIR; [ -n "$s" ] || s=$PWD; case $s in /*) ;; *) s=$PWD/$s;; esac; d=$s; while [ ! -f "$d/.github/okl-mcp.sh" ]; do [ ! -e "$d/.git" ] && p=$(dirname "$d") && [ "$p" != "$d" ] || { echo "okl MCP server: no .github/okl-mcp.sh in the repository at or above $s; run okl init --copilot there" >&2; exit 1; }; d=$p; done; CLAUDE_PROJECT_DIR=$d; export CLAUDE_PROJECT_DIR; cd "$d" && exec "$d/.github/okl-mcp.sh"']},
)
# Said when Copilot shares Claude Code's entry and the launcher init kept is not the one it ships.
# That entry names no project, so only the launcher's own `pwd -P` start finds the repo in VS Code's
# Copilot agent host, which passes on PWD=/; an edited or older copy may not have it (the lesson
# review of the fix: a feature in an owned file must check the copy init kept).
KEPT_LAUNCHER_NOTE = ("! Copilot shares that server, and its launcher, .claude/hooks/okl-mcp.sh, is not "
                      "the one this okl ships: an edited or older copy may not find this repo's okl in "
                      "VS Code's Copilot agent host. `okl init` upgrades an unedited copy; `okl init "
                      "--force` replaces an edited one.")
# The review after writing as a skill: the Stop hook names it, so init installs it beside the hooks.
REVIEW_SKILL = Path(".claude/skills/okl-review/SKILL.md")
REVIEW_SKILL_SRC = Path(__file__).parent.parent / "scaffold" / "claude" / "skills" / "okl-review" / "SKILL.md"
PLAN_SKILL = Path(".claude/skills/okl-plan/SKILL.md")
PLAN_SKILL_SRC = Path(__file__).parent.parent / "scaffold" / "claude" / "skills" / "okl-plan" / "SKILL.md"
COPILOT_INSTRUCTIONS = Path(".github") / "copilot-instructions.md"
COPILOT_BLOCK_SRC = (
    Path(__file__).parent.parent / "scaffold" / "copilot" / "copilot-instructions.md"
)
COPILOT_BLOCK_START = "<!-- okl:copilot:start -->"
COPILOT_BLOCK_END = "<!-- okl:copilot:end -->"
COPILOT_FINGERPRINT = re.compile(
    r"<!-- okl-fingerprint: sha256:([0-9a-f]+) -->(?:\r\n|\n)?"
)

# The GitHub Actions drift workflow: where init installs it, and the copy okl ships.
WORKFLOW = Path(".github") / "workflows" / "okl-verify.yml"
WORKFLOW_SRC = Path(__file__).parent.parent / "scaffold" / "ci" / "okl-verify.yml"
# The okl release a repo's CI installs, so CI runs what the local hooks run. It sits beside the
# workflow rather than inside it: a workflow Dependabot has bumped counts as edited and is never
# replaced, which would freeze a pin written into it (review of the 0.11.0 release prep).
OKL_VERSION_FILE = Path(".github") / "okl-version"
# A version PyPI publishes (PEP 440, public): releases, pre-releases and post-releases. A dev or
# local build has no release to pin. The groups are what _version_key orders by.
PUBLIC_VERSION = re.compile(r"(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?(?:\.post(\d+))?")


def _symlinked(path: Path) -> Path | None:
    """The first symlink on the way to `path` inside this repo, or None.

    okl writes into repositories it did not create. A cloned repo can hold a symlink
    (dangling or not) where okl writes -- a hook, settings.json, a symlinked .claude/ --
    and following it writes okl's file wherever the link points, outside the repo
    (CWE-59, found in review of #50). okl writes only real files under real directories.
    """
    root = Path.cwd().resolve()
    p = Path(path)
    for part in [p, *p.parents]:
        if str(part) in ("", "."):
            break
        if part.is_symlink():
            return part
        try:
            if part.resolve() == root:
                break
        except OSError:
            return part
    return None


def _refuse_symlink(path: Path) -> bool:
    link = _symlinked(path)
    if link is not None:
        print(f"! refused {path}: {link} is a symlink, and okl only writes real files inside "
              f"this repo. Replace the link with a real file or directory, then re-run.")
    return link is not None


def _place_owned(dst: Path, shipped: str, label: str, force: bool) -> bool:
    """Install or upgrade one okl-owned file without clobbering an edit (#49).

    `okl init` used to overwrite the hooks on every run, silently discarding a local edit.
    A file is replaced only when its fingerprint says it is an unmodified okl file (any
    version), or with --force; an edited one is kept and reported.
    """
    from .. import ownership
    if _refuse_symlink(dst):
        return False
    state = ownership.status(dst, shipped)
    if state == ownership.MISSING or (state == ownership.OKL and dst.read_text() != shipped):
        verb = "installed" if state == ownership.MISSING else "upgraded"
    elif state == ownership.OKL:
        print(f"• {label} already current → {dst}")
        return True
    elif force:
        verb = "replaced (--force)"
    else:
        why = ("edited since okl installed it" if state == ownership.MODIFIED
               else "not recognisably okl's (no fingerprint, and not this version)")
        print(f"! kept {dst}: {why}. Your version stays; `okl init --force` replaces it "
              f"with okl's.")
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Exact bytes: text mode would turn \n into \r\n on Windows, and bash cannot run a
    # script whose shebang line ends in \r.
    dst.write_bytes(shipped.encode("utf-8"))
    if shipped.startswith("#!"):   # git runs its hooks by name: pre-push has no .sh
        dst.chmod(0o755)
    print(f"✓ {verb} {label} → {dst}")
    return True


def _uninstall(dry_run: bool) -> int:
    """Remove what okl owns and nothing else (#49). The store (.okl/) is user data and is
    never touched; an edited okl file is kept and named, never deleted."""
    act = "would remove" if dry_run else "removed"
    kept = (_uninstall_files(act, dry_run) + _uninstall_hook_registrations(act, dry_run)
            + _uninstall_copilot(act, dry_run) + _uninstall_mcp(act, dry_run)
            + _uninstall_owner_paths(act, dry_run)
            + _uninstall_owner_denies(act, dry_run))
    for k in kept:
        print(f"! kept {k}")
    print("• .okl/ (your store and config) is never removed by uninstall; delete it yourself "
          "if you mean to.")
    return 0


def _uninstall_files(act: str, dry_run: bool) -> list[str]:
    from .. import ownership
    scaffold = Path(__file__).parent.parent / "scaffold"
    kept: list[str] = []
    workflow_removed = False
    owned = [(Path(".claude/hooks/userpromptsubmit-okl-check.sh"),
              scaffold / "hooks" / "userpromptsubmit-okl-check.sh"),
             (Path(".claude/hooks/stop-okl-encode.sh"), scaffold / "hooks" / "stop-okl-encode.sh"),
             (Path(".claude/hooks/posttooluse-okl-read.sh"), scaffold / "hooks" / "posttooluse-okl-read.sh"),
             (Path(".claude/hooks/posttooluse-okl-edit.sh"), scaffold / "hooks" / "posttooluse-okl-edit.sh"),
             (Path(".claude/hooks/sessionstart-okl-forget.sh"), scaffold / "hooks" / "sessionstart-okl-forget.sh"),
             (MCP_LAUNCHER, scaffold / "hooks" / "okl-mcp.sh"),
             (COPILOT_MCP_LAUNCHER, scaffold / "hooks" / "okl-mcp.sh"),
             (REVIEW_SKILL, REVIEW_SKILL_SRC),
             (PLAN_SKILL, PLAN_SKILL_SRC),
             (WORKFLOW, WORKFLOW_SRC)]
    hooks, _ = _git_hooks_dir()
    if hooks is not None:
        owned.append((hooks / "pre-push", GIT_HOOK_SRC))
    for dst, src in owned:
        if _symlinked(dst) is not None:
            kept.append(f"{dst} (a symlink, or under one — okl does not follow links)")
            continue
        state = ownership.status(dst, src.read_text())
        if state == ownership.OKL:
            if not dry_run:
                dst.unlink()
                if dst in (REVIEW_SKILL, PLAN_SKILL):
                    _remove_if_empty(dst.parent)   # the skill's own folder, never .claude/skills
            print(f"✓ {act} {dst}")
            workflow_removed = workflow_removed or dst == WORKFLOW
        elif state != ownership.MISSING:
            why = "edited" if state == ownership.MODIFIED else "not recognisably okl's"
            kept.append(f"{dst} ({why})")
    return kept + _uninstall_pin(act, dry_run, workflow_removed)


def _remove_if_empty(folder: Path) -> None:
    with contextlib.suppress(OSError):      # not empty: something of the person's is in it, and stays
        folder.rmdir()


def _uninstall_pin(act: str, dry_run: bool, workflow_removed: bool) -> list[str]:
    """The CI pin goes only with okl's workflow. Beside a kept workflow it stays, so that workflow
    goes on installing the same okl; with no okl workflow beside it, nothing says it is okl's."""
    if not OKL_VERSION_FILE.is_file() or _symlinked(OKL_VERSION_FILE) is not None:
        return []
    if workflow_removed:
        if not dry_run:
            OKL_VERSION_FILE.unlink()
        print(f"✓ {act} {OKL_VERSION_FILE}")
        return []
    if WORKFLOW.exists():
        return [f"{OKL_VERSION_FILE} (the pin of the kept workflow)"]
    return [f"{OKL_VERSION_FILE} (no okl workflow beside it; delete it if it is okl's)"]


def _uninstall_hook_registrations(act: str, dry_run: bool) -> list[str]:
    """Remove okl's exact hook commands, then any group or event that is left empty.
    Another tool's hook in the same group or event is never touched."""
    path = Path(".claude/settings.json")
    if not path.exists():
        return []
    if _symlinked(path) is not None:
        return [f"{path} (a symlink — okl's hook entries not removed)"]
    try:
        settings = json.loads(path.read_text())
    except json.JSONDecodeError:
        return [f"{path} (not valid JSON — okl's hook entries not removed)"]
    hooks_cfg = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks_cfg, dict):
        return []
    removed = _drop_okl_hooks(hooks_cfg)
    if not hooks_cfg:
        del settings["hooks"]
    if removed:
        if not dry_run:
            path.write_text(json.dumps(settings, indent=2) + "\n")
        print(f"✓ {act} {removed} okl hook registration(s) from {path}")
    return []


def _uninstall_owner_paths(act: str, dry_run: bool) -> list[str]:
    """okl's CODEOWNERS block (#329): every other byte of the file as it was, and a file that
    held only okl's block goes with it. Unpaired markers keep the file, named."""
    from .. import codeowners
    kept: list[str] = []
    # Every location, not only the one GitHub reads now: init may have written the block into a
    # file that a CODEOWNERS added since, earlier in GitHub's order, has replaced.
    for path in codeowners.LOCATIONS:
        if not path.is_file() and not path.is_symlink():
            continue
        if _symlinked(path) is not None:
            kept.append(f"{path} (a symlink — okl's owner-approved paths not removed)")
            continue
        try:
            text = path.read_bytes().decode("utf-8")
            rest = codeowners.remove(text)
        except (UnicodeDecodeError, codeowners.MalformedBlockError) as e:
            kept.append(f"{path} ({e}; okl's owner-approved paths not removed)")
            continue
        if rest != text:
            if not dry_run:
                if rest:
                    path.write_bytes(rest.encode("utf-8"))   # exact bytes: no newline translation
                else:
                    path.unlink()
            print(f"✓ {act} okl's owner-approved paths from {path}" + ("" if rest else " (the file held nothing else)"))
    return kept


def _uninstall_owner_denies(act: str, dry_run: bool) -> list[str]:
    """okl's Claude Code deny rules (OWNER_DENY), and nothing else: a list they leave empty stays,
    since okl cannot tell whether it was there before init."""
    kept: list[str] = []
    settings = Path(".claude/settings.json")
    if not settings.is_file() or _symlinked(settings) is not None:
        return kept
    try:
        data = json.loads(settings.read_text())
    except json.JSONDecodeError:
        return kept
    perms = data.get("permissions") if isinstance(data, dict) else None
    if not isinstance(perms, dict) or not isinstance(perms.get("deny"), list):
        return kept
    deny = perms["deny"]
    if any(rule in deny for rule in OWNER_DENY):
        perms["deny"] = [rule for rule in deny if rule not in OWNER_DENY]
        if not dry_run:
            settings.write_text(json.dumps(data, indent=2) + "\n")
        print(f"✓ {act} okl's deny rules from {settings}")
    return kept


def _drop_okl_hooks(hooks_cfg: dict) -> int:
    """Remove okl's exact commands from `hooks_cfg` in place; return how many went."""
    removed = 0
    for event, _matcher, command, _timeout in HOOKS:
        groups = hooks_cfg.get(event)
        if not isinstance(groups, list):
            continue
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                before = len(g["hooks"])
                g["hooks"] = [h for h in g["hooks"] if not (isinstance(h, dict)
                                                            and h.get("command") == command)]
                removed += before - len(g["hooks"])
        hooks_cfg[event] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == [])]
        if not hooks_cfg[event]:
            del hooks_cfg[event]
    return removed


def _uninstall_mcp(act: str, dry_run: bool) -> list[str]:
    path = Path(".mcp.json")
    if not path.exists():
        return []
    if _symlinked(path) is not None:
        return [f"{path} (a symlink — the okl server entry not removed)"]
    try:
        # Not `cfg`: that name holds .okl/config.json, and tests/test_docs.py reads its keys by it.
        mcp = json.loads(path.read_text())
    except json.JSONDecodeError:
        return [f"{path} (not valid JSON — the okl server entry, if any, not removed)"]
    servers = mcp.get("mcpServers") if isinstance(mcp, dict) else None
    if not (isinstance(servers, dict) and "okl" in servers):
        return []
    if servers["okl"] not in (MCP_ENTRY, COPILOT_MCP_ENTRY, *LEGACY_MCP_ENTRIES,
                                *LEGACY_COPILOT_MCP_ENTRIES):
        return [f"{path} okl server (changed from what okl wrote)"]
    del servers["okl"]
    if not dry_run:
        path.write_text(json.dumps(mcp, indent=2) + "\n")
    print(f"✓ {act} the okl MCP server from {path}")
    return []


def _uninstall_copilot(act: str, dry_run: bool) -> list[str]:
    """Remove only OKL's unedited managed block from Copilot instructions."""
    if not COPILOT_INSTRUCTIONS.exists() and not COPILOT_INSTRUCTIONS.is_symlink():
        return []
    if _symlinked(COPILOT_INSTRUCTIONS) is not None:
        return [f"{COPILOT_INSTRUCTIONS} (a symlink — OKL instructions not removed)"]
    try:
        current = COPILOT_INSTRUCTIONS.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [f"{COPILOT_INSTRUCTIONS} ({_unreadable(e)} — OKL instructions not removed)"]
    newline = "\r\n" if "\r\n" in current else "\n"
    block = _copilot_block(current)
    if block is None:
        return []
    if not block or not _copilot_block_owned(block):
        return [f"{COPILOT_INSTRUCTIONS} (edited or ambiguous OKL instruction block)"]
    marked = newline * 2 + block
    rest = current.replace(marked, "", 1) if marked in current else current.replace(block, "", 1)
    if not dry_run:
        if rest:
            COPILOT_INSTRUCTIONS.write_bytes(rest.encode("utf-8"))
        else:
            COPILOT_INSTRUCTIONS.unlink()
    print(f"✓ {act} OKL's instruction block from {COPILOT_INSTRUCTIONS}"
          + ("" if rest else " (the file held nothing else)"))
    return []


_BY_PLUGIN = "okl's Claude Code plugin is enabled and provides the hooks"


_OPTED_OUT = "--no-claude"
_COPILOT_OPTED_OUT = "--no-copilot"


# What a repo is built with, read from files every stack keeps at a known place. Nothing is
# executed and nothing is installed; a miss just means fewer packs are suggested.
_RAG_DEPS = ("langchain", "llama-index", "llama_index", "chromadb", "qdrant", "faiss",
             "sentence-transformers", "pgvector", "weaviate", "pinecone")


_GEO_DEPS = ("rasterio", "geopandas", "gdal", "rslearn", "shapely", "xarray")


_SKIP_DIRS = (".git", "node_modules", ".venv", "venv", "bin", "obj")
# The root, then one and two folders down: a monorepo keeps its UI or its service a level or two
# in (app/frontend-react/package.json), and reading the root alone never saw it (#375).
_MAX_DEPTH = 2


def _kept(root: Path, hit: Path) -> bool:
    """Whether `hit` lies outside dependency folders and build output."""
    return not any(part in _SKIP_DIRS for part in hit.relative_to(root).parts)


def _manifests(root: Path, *names: str) -> list[Path]:
    """Every file by one of `names`, the root's first, then one and two folders down, each depth
    in path order. A skipped folder is never listed: globbing `*/*/package.json` walked every
    package under node_modules/ only to drop it (CodeRabbit on #386)."""
    found: list[Path] = []
    level = [root]
    for depth in range(_MAX_DEPTH + 1):
        # All names together, so a/requirements.txt comes before z/pyproject.toml.
        found += sorted(d / n for d in level for n in names if _readable(d / n))
        if depth < _MAX_DEPTH:
            level = sorted(c for d in level for c in _subfolders(d))
    return found


def _readable(p: Path) -> bool:
    """Whether `p` is a file detection can read. In a folder it cannot open, is_file() raises
    PermissionError (Python 3.11 ignores only "no such file"), and one bind-mounted database
    folder (`data/postgres`, owned by the container's user) failed `okl init` outright; a
    manifest it cannot read shows no stack."""
    try:
        return p.is_file() and os.access(p, os.R_OK)
    except OSError:
        return False


def _subfolders(d: Path) -> list[Path]:
    """The folders directly in `d` that detection reads, none of _SKIP_DIRS; none if unreadable."""
    try:
        return [c for c in d.iterdir() if c.is_dir() and c.name not in _SKIP_DIRS]
    except OSError:
        return []


def _mentions(p: Path, deps: tuple[str, ...]) -> bool:
    """Whether manifest `p` names any of `deps`, ignoring case; False if it cannot be read."""
    try:
        text = p.read_text(errors="ignore").lower()
    except OSError:
        return False
    return any(d in text for d in deps)


def _detect_stacks(root: Path) -> list[tuple[str, str]]:
    """[(stack tag, the file that showed it)], strongest evidence first. Manifests are read at
    the root and up to two folders down, the root first, so a root manifest is the one named
    whenever it shows the stack; dependency folders and build output are skipped."""
    found: list[tuple[str, str]] = []
    dn = next((hit for pat in ("*.sln", "*.slnx", "*.csproj", "*/*.csproj", "*/*/*.csproj")
               for hit in sorted(root.glob(pat)) if _kept(root, hit)), None)
    if dn:
        found.append(("dotnet", dn.relative_to(root).as_posix()))
    js = _manifests(root, "package.json")
    if js:
        react = next((p for p in js if _mentions(p, ('"react"',))), None)
        found.append(("react", react.relative_to(root).as_posix()) if react
                     else ("frontend", js[0].relative_to(root).as_posix()))
    py = _manifests(root, "pyproject.toml", "requirements.txt", "setup.py")
    if py:
        found.append(("python", py[0].relative_to(root).as_posix()))
        for tag, deps in (("python-rag", _RAG_DEPS), ("geospatial", _GEO_DEPS)):
            hit = next((p for p in py if _mentions(p, deps)), None)
            if hit:
                found.append((tag, hit.relative_to(root).as_posix()))
    return found


def _should_wire_claude(args: argparse.Namespace) -> tuple[bool, str]:
    """Whether init should install Claude Code hooks here, and why.

    It required an existing .claude/ directory, and many repos have none: Claude Code
    creates it only once project settings exist. A fresh-install walkthrough of the
    README hit exactly that -- init succeeded, installed no hooks, and the enforced
    pre-task read never ran. Now init also wires when Claude Code is installed on this
    machine, or when asked to with --claude. --no-claude opts out, and okl's own plugin
    (which carries the hooks itself) always wins, so nothing is wired twice.
    """
    import shutil

    from .. import coexist
    wire, why = False, ""
    if coexist.okl_plugin_enabled(Path.cwd(), Path.home()):
        why = _BY_PLUGIN
    else:
        choice = getattr(args, "claude", None)
        if choice is False:
            why = _OPTED_OUT
        elif choice:
            wire, why = True, "--claude"
        else:
            claude = Path(".claude")
            if claude.exists():
                wire, why = True, ".claude/ exists"
            elif shutil.which("claude"):
                wire, why = True, "Claude Code is installed (`claude` is on PATH)"
    return wire, why


def _wire_claude_code(args: argparse.Namespace) -> None:
    """init's Claude Code step: defer to okl's plugin, wire the project, or say how to."""
    claude = Path(".claude")
    wire = _should_wire_claude(args)
    if wire[1] == _BY_PLUGIN:
        # The plugin carries the hooks and the MCP server; registering them here too
        # would brief every prompt twice and ask the Stop question twice (#45).
        print("• okl's Claude Code plugin is enabled here, so it provides the hooks and the MCP "
              "server: none are installed into .claude/ or registered in settings.")
    elif wire[1] == _OPTED_OUT:
        print("• --no-claude: no Claude Code hooks installed.")
    elif wire[0]:
        if _refuse_symlink(claude):
            pass  # a (dangling) link at .claude: said so, and wrote nothing through it
        else:
            if not claude.exists():
                claude.mkdir()
                print(f"✓ created .claude/ ({wire[1]})")
            _install_claude_wiring(claude, force=getattr(args, "force", False))
    else:
        print("• no .claude/ dir here and Claude Code was not found, so no hooks were installed.")
        print("  `okl init --claude` installs them anyway. The store still works:")
        print("    - retrieval: `okl check --task \"...\"`, or the MCP server (`okl mcp`)")
        print("    - canon for any agent: `okl scaffold .` writes CLAUDE.md and AGENTS.md")
        print("    - the enforced pre-task read needs a hook, and okl auto-wires Claude Code only.")
        print("      The scripts in src/okl/scaffold/hooks/ are plain bash on stdin/stdout; if your")
        print("      agent has a pre-prompt hook, point it at them. Registration formats differ.")


def _should_wire_copilot(args: argparse.Namespace) -> tuple[bool, str]:
    """Whether init was explicitly asked to wire Copilot, or that choice was remembered."""
    choice = getattr(args, "copilot", None)
    if choice is False:
        return False, _COPILOT_OPTED_OUT
    if choice:
        return True, "--copilot"
    if load_config().get("copilot") is True:
        return True, "remembered `copilot: true`"
    return False, ""


def _unreadable(e: Exception) -> str:
    """Why okl could not read a file it would rewrite: not UTF-8, or the OS refused (a folder
    where the file should be, no permission). Either way the file is kept, never a traceback."""
    if isinstance(e, UnicodeDecodeError):
        return "not UTF-8"
    return f"unreadable ({getattr(e, 'strerror', None) or e})"


def _read_mcp_json(path: Path) -> dict:
    """The project's .mcp.json as an object, {} when there is none. A file okl cannot merge
    into raises ValueError: init stops with exit 2 and the reason on stderr (the CLI's
    backstop), as an invalid .mcp.json always has, and the file is never rewritten."""
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON ({e}); okl did not register its MCP server. "
                         "Fix the file, then re-run `okl init`.") from e
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError(f"{path}: its root and its mcpServers must be JSON objects; okl did not "
                         "register its MCP server. Fix the file, then re-run `okl init`.")
    return data


def _copilot_block(text: str) -> str | None:
    """Return the one OKL-managed instruction block in `text`, if its markers are paired."""
    starts = text.count(COPILOT_BLOCK_START)
    ends = text.count(COPILOT_BLOCK_END)
    if starts == 0 and ends == 0:
        return None
    if starts != 1 or ends != 1:
        return ""
    start = text.index(COPILOT_BLOCK_START)
    end_at = text.find(COPILOT_BLOCK_END, start)
    if end_at < 0:
        return ""
    end = end_at + len(COPILOT_BLOCK_END)
    return text[start:end]


def _copilot_digest(block: str) -> str:
    """Hash an OKL Copilot block with its fingerprint line removed."""
    body = COPILOT_FINGERPRINT.sub("", block, count=1).replace("\r\n", "\n").rstrip()
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _copilot_block_owned(block: str) -> bool:
    """Whether an installed Copilot block still matches its embedded fingerprint."""
    mark = COPILOT_FINGERPRINT.search(block)
    return bool(mark and mark.group(1) == _copilot_digest(block))


def _stamp_copilot_block(block: str) -> str:
    """Return a Copilot instruction block carrying an ownership fingerprint."""
    body = COPILOT_FINGERPRINT.sub("", block, count=1).replace("\r\n", "\n").rstrip()
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    mark = f"<!-- okl-fingerprint: sha256:{digest} -->"
    return body.replace(COPILOT_BLOCK_START, f"{COPILOT_BLOCK_START}\n{mark}", 1)


def _merge_copilot_instructions(force: bool = False) -> bool:
    """Merge or upgrade OKL's owned block in Copilot's repository-wide instructions."""
    if _refuse_symlink(COPILOT_INSTRUCTIONS):
        return False
    try:
        current = COPILOT_INSTRUCTIONS.read_bytes().decode("utf-8") \
            if COPILOT_INSTRUCTIONS.exists() else ""
    except (OSError, UnicodeDecodeError) as e:
        print(f"! kept {COPILOT_INSTRUCTIONS}: it is {_unreadable(e)}; OKL will not rewrite it.")
        return False
    newline = "\r\n" if "\r\n" in current else "\n"
    shipped = _stamp_copilot_block(COPILOT_BLOCK_SRC.read_text()).replace("\n", newline)
    old = _copilot_block(current)
    if old == "":
        print(f"! kept {COPILOT_INSTRUCTIONS}: OKL's instruction markers are ambiguous; "
              "repair them, then re-run `okl init --copilot`.")
        return False
    if old is not None:
        if not _copilot_block_owned(old) and not force:
            print(f"! kept {COPILOT_INSTRUCTIONS}: the OKL Copilot instructions were edited. "
                  "Your version stays; `okl init --copilot --force` replaces that block.")
            return False
        if old == shipped:
            print(f"• Copilot instructions already current → {COPILOT_INSTRUCTIONS}")
            return True
        updated = current.replace(old, shipped, 1)
        verb = "replaced (--force)" if not _copilot_block_owned(old) else "upgraded"
    else:
        if current:
            updated = f"{current}{newline}{newline}{shipped}"
            verb = "appended its block to"
        else:
            updated = shipped
            verb = "installed"
    COPILOT_INSTRUCTIONS.parent.mkdir(parents=True, exist_ok=True)
    COPILOT_INSTRUCTIONS.write_bytes(updated.encode("utf-8"))
    print(f"✓ {verb} GitHub Copilot OKL briefing instructions → {COPILOT_INSTRUCTIONS}")
    return True


def _wire_copilot(args: argparse.Namespace) -> None:
    """Install GitHub Copilot's always-on OKL instructions, or explain why not."""
    wire = _should_wire_copilot(args)
    if wire[1] == _COPILOT_OPTED_OUT:
        kept = _uninstall_copilot("removed", False)
        for note in kept:
            print(f"! kept {note}")
        print("• --no-copilot: saved the opt-out and attempted to remove OKL's Copilot block.")
    elif wire[0]:
        _merge_copilot_instructions(force=getattr(args, "force", False))
    else:
        print("• Copilot wiring is opt-in: `okl init --copilot` installs its instructions and, "
              "where it can, its MCP server.")


def _mcp_launcher(entry: object) -> Path | None:
    """The workspace-relative launcher an MCP entry invokes, if it is one of OKL's."""
    if entry == MCP_ENTRY:
        return MCP_LAUNCHER
    if entry == COPILOT_MCP_ENTRY:
        return COPILOT_MCP_LAUNCHER
    if isinstance(entry, dict) and isinstance(entry.get("args"), list):
        match = next((re.search(r'exec "\$d/([^"]+)"', str(arg))
                      for arg in entry["args"] if "exec \"$d/" in str(arg)), None)
        if match:
            return Path(match.group(1))
    return None


def _copilot_mcp_config() -> tuple[Path, dict] | None:
    """Read Copilot's project MCP config, reporting every refusal without returning a partial one."""
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("• MCP extra not installed — `pip install 'observed-knowledge-ledger[mcp]'` then "
              "re-run init to register the agent tools. "
              "(The distribution is not named `okl`; PyPI refuses that.)")
        return None
    mcp_path = Path(".mcp.json")
    if _refuse_symlink(mcp_path):
        return None
    return mcp_path, _read_mcp_json(mcp_path)


def _install_copilot_mcp(force: bool = False) -> None:
    """Register Copilot MCP only when no existing okl entry has a live launcher."""
    loaded = _copilot_mcp_config()
    if loaded is None:
        return
    mcp_path, mcp_cfg = loaded
    servers = mcp_cfg.setdefault("mcpServers", {})
    scaffold_hooks = Path(__file__).parent.parent / "scaffold" / "hooks"
    current = servers.get("okl")
    launcher = _mcp_launcher(current)
    if launcher == MCP_LAUNCHER and launcher.is_file() and _symlinked(launcher) is None:
        print("• Claude Code's okl MCP server already registered in .mcp.json")
        if launcher.read_bytes() != (scaffold_hooks / MCP_LAUNCHER.name).read_bytes():
            print(KEPT_LAUNCHER_NOTE)
        return
    # An earlier build's entry is not "already registered": it goes on to be rewritten below.
    if launcher == COPILOT_MCP_LAUNCHER and launcher.is_file() \
            and _symlinked(launcher) is None and current not in LEGACY_COPILOT_MCP_ENTRIES:
        shipped = (scaffold_hooks / COPILOT_MCP_LAUNCHER.name).read_text()
        if not _place_owned(COPILOT_MCP_LAUNCHER, shipped,
                            "Copilot MCP server launcher", force):
            return
        print("• Copilot okl MCP server already registered in .mcp.json")
        return
    recognized = current is None or current in (MCP_ENTRY, COPILOT_MCP_ENTRY, *LEGACY_MCP_ENTRIES,
                                                *LEGACY_COPILOT_MCP_ENTRIES)
    if not recognized:
        print("! kept .mcp.json: its existing okl server entry is customized; OKL did not "
              "replace it with the Copilot launcher.")
        return
    shipped = (scaffold_hooks / COPILOT_MCP_LAUNCHER.name).read_text()
    if not _place_owned(COPILOT_MCP_LAUNCHER, shipped, "Copilot MCP server launcher", force):
        print("  so .mcp.json was left as it was: no okl MCP server was registered for Copilot.")
        return
    servers["okl"] = dict(COPILOT_MCP_ENTRY)
    mcp_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n")
    print("✓ registered Copilot okl MCP server → .mcp.json (okl_check, okl_search, okl_get, "
          "okl_record, okl_update, okl_retire)")


def _wire_agents(args: argparse.Namespace) -> None:
    """Wire every selected agent and the MCP server their tools share.

    Copilot's MCP server is decided by the opt-in, not by whether its instruction block was
    written: a block init kept (edited, or a file it will not rewrite) still tells Copilot to
    call okl_check, so the server it names is registered all the same."""
    claude = _should_wire_claude(args)
    _wire_claude_code(args)
    _wire_copilot(args)
    if not _should_wire_copilot(args)[0]:
        return
    if claude[1] == _BY_PLUGIN:
        # The plugin's server is Claude Code's; a project entry would give Claude Code two.
        print("! GitHub Copilot has no okl MCP server here: okl's Claude Code plugin provides "
              "Claude Code's, and an .mcp.json entry would register it a second time. Copilot's "
              "instructions fall back to the okl CLI.")
    else:
        _install_copilot_mcp(force=getattr(args, "force", False))


def _say_agent_review(cfg: dict, args: argparse.Namespace) -> None:
    """Name who, if anyone, asks for the review after writing in this agent setup."""
    try:
        on = review_setting(None, cfg.get("review_after_writing"))
    except ValueError:
        return
    if not on:
        return
    wire, why = _should_wire_claude(args)
    copilot = _should_wire_copilot(args)[0]
    if copilot and not (wire or why == _BY_PLUGIN):
        print("• review after writing is not automated for Copilot by a prompt hook. Run "
              "`okl check --change` before finishing.")
    else:
        _say_review_after_writing(cfg)


def _existing_okl_entry() -> object:
    """The okl server entry .mcp.json holds now, for the dry run; None when there is none or
    the file cannot be read (the real run then says why)."""
    try:
        servers = json.loads(Path(".mcp.json").read_text()).get("mcpServers")
        return servers.get("okl") if isinstance(servers, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def _dry_run_copilot(args: argparse.Namespace, claude_mcp: bool, by_plugin: bool) -> None:
    """The Copilot lines of `okl init --dry-run`, decided as the real run decides them: the
    opt-out runs the removal itself with nothing written, and the MCP lines follow _wire_agents
    (none under okl's plugin; Claude Code's entry shared when Claude Code is wired)."""
    copilot, why = _should_wire_copilot(args)
    if why == _COPILOT_OPTED_OUT:
        print(f"  (no GitHub Copilot instructions: {why})")
        for note in _uninstall_copilot("would remove", True):
            print(f"  ! would keep {note}")
        return
    if not copilot:
        print("  (GitHub Copilot is opt-in; `--copilot` installs its instructions and, where it "
              "can, its MCP server)")
        return
    print(f"  (wiring GitHub Copilot: {why})")
    print(f"  {COPILOT_INSTRUCTIONS!s:<40}okl's block: the task and path checks (an edited block "
          "is kept unless --force)")
    if by_plugin:
        print("  (no Copilot MCP server: okl's Claude Code plugin provides Claude Code's, and an "
              ".mcp.json entry would register it twice)")
    elif claude_mcp and _existing_okl_entry() in (None, MCP_ENTRY, *LEGACY_MCP_ENTRIES):
        print("  (Copilot shares Claude Code's okl MCP server entry in .mcp.json)")
        # The real run upgrades an unedited launcher before Copilot reads it, so only one it keeps counts.
        from .. import ownership
        shipped = (Path(__file__).parent.parent / "scaffold" / "hooks" / MCP_LAUNCHER.name).read_text()
        if not getattr(args, "force", False) and ownership.status(MCP_LAUNCHER, shipped) in (
                ownership.MODIFIED, ownership.UNKNOWN):
            print(f"  {KEPT_LAUNCHER_NOTE}")
    else:
        print("  .github/okl-mcp.sh                      executable; starts the okl MCP server for Copilot")
        print("  .mcp.json                               registers it (both only if the [mcp] extra is "
              "installed; an okl entry you changed is kept)")


def _own_repo_name() -> str | None:
    """The repo name in THIS directory's own .okl/config.json, or None.

    Only this directory's config counts: load_config walks up, and a new repo nested
    inside another okl repo must not inherit, or appear to rename, its parent's name.
    """
    found = _find_config()
    if found is None or found.parent.parent != Path.cwd().resolve():
        return None
    with contextlib.suppress(OSError, ValueError):
        name = json.loads(found.read_text()).get("repo")
        return str(name) if name else None
    return None


def _repo_name(args: argparse.Namespace) -> str:
    """The repo name init writes: --repo, else the name this directory is already
    configured with, else the folder's name.

    Re-running init is how hook copies are upgraded, and it used to fall straight back to
    the folder name, so a repo configured as "quartzose" in a folder named "Quartzose"
    was renamed on every upgrade, detaching its repo-scoped lessons.
    """
    return str(args.repo) if args.repo else (_own_repo_name() or Path.cwd().name)


def _init_dry_run(args: argparse.Namespace) -> int:
    """`okl init --dry-run`: every path init would touch, and nothing written."""
    repo = _repo_name(args)
    print(f"DRY RUN — nothing will be written. `okl init --repo {repo}` would:\n")
    print("  .okl/config.json                        repo name, interests, and the path to this okl")
    wire, why = _should_wire_claude(args)
    link = _symlinked(Path(".claude")) if wire else None
    if link is not None:
        print(f"  (no Claude Code hooks: {link} is a symlink, which init refuses to write through)")
    elif wire:
        print(f"  (wiring Claude Code: {why})")
        print("  .claude/hooks/userpromptsubmit-okl-check.sh   executable; runs when you submit a task")
        print("  .claude/hooks/stop-okl-encode.sh             executable; runs when a session ends")
        print("  .claude/hooks/posttooluse-okl-read.sh        executable; runs after the agent reads a file")
        print("  .claude/hooks/posttooluse-okl-edit.sh        executable; runs approved lesson checks after an edit")
        print("  .claude/hooks/sessionstart-okl-forget.sh     executable; after a compaction, lets the read hook brief again")
        print("  .claude/skills/okl-review/SKILL.md      the review after writing as a skill; the Stop hook names it")
        print("  .claude/skills/okl-plan/SKILL.md        the planning contract as a skill (okl check --plan)")
        print("  .claude/settings.json                   registers those five hooks (merged, existing keys kept)")
        print("  .claude/hooks/okl-mcp.sh                     executable; starts the okl MCP server the way the hooks do")
        print("  .mcp.json                               registers the okl MCP server (both only if the [mcp] extra is installed)")
    elif why:
        print(f"  (no Claude Code hooks: {why})")
    else:
        print("  (no .claude/ here and Claude Code not found, so no hooks; `--claude` installs them anyway)")
    _dry_run_copilot(args, wire and link is None, why == _BY_PLUGIN)
    _dry_run_drift_gates(args)
    # Listed here and not with the hook: init writes the script wherever the review is asked for,
    # with --no-git-hook and outside a git repository too, and the dry run named it for neither.
    if _review_before_push_wanted(args, load_config()) and _symlinked(REVIEW_SCRIPT) is None and not REVIEW_SCRIPT.exists():
        print(f"  {REVIEW_SCRIPT!s:<40}the review the pre-push hook runs (only where the repo has none)")
    if not _dry_run_owner(args, (wire or why == _BY_PLUGIN) and why != _OPTED_OUT and link is None):
        return 2
    recorded = load_config().get("interests")
    if args.interests:
        print(f"  (interests: {args.interests})")
    elif recorded:
        # As _init_interests decides: detection only fills a config that has none (#340).
        print(f"  (interests kept: {', '.join(recorded)}; --interests replaces them)")
    else:
        stacks = _detect_stacks(Path.cwd())
        print("  (detected: " + (", ".join(f"{t} from {f}" for t, f in stacks) or "no known stack")
              + " — interests would be set from it; --interests overrides)")
    if not getattr(args, "no_seed", False):
        print("  .okl/okl.db                             seeded with the starter lessons and matching stack packs"
              " (if empty; --no-seed skips)")
    print("\nNothing is written outside this directory. Read the hooks before you register them:")
    print("  https://github.com/emeraldleaf/okl/blob/main/src/okl/scaffold/hooks/")
    print("  https://github.com/emeraldleaf/okl/blob/main/src/okl/scaffold/git-hooks/pre-push")
    return 0


def _dry_run_owner(args: argparse.Namespace, wiring_claude: bool) -> bool:
    """The dry run's lines for the owner step; False for an owner CODEOWNERS would reject."""
    from .. import codeowners
    cfg = load_config()
    if not _init_owner(cfg, args):
        return False
    owner = cfg.get("owner")
    if owner and _symlinked(path := codeowners.location(Path())) is not None:
        print(f"  (no owner-approved paths: {path} is a symlink, which init refuses to write through)")
    elif owner:
        print(f"  {path!s:<40}names {owner} code owner of "
              f"{', '.join(codeowners.owner_paths(cfg.get('owned', [])))} (okl's block only)")
        if wiring_claude:
            print("  .claude/settings.json                   deny rules for editing branch protection and "
                  "merging as an admin")
    return True


def _dry_run_drift_gates(args: argparse.Namespace) -> None:
    """The dry run's lines for the two places drift can be gated: CI and a pre-push hook."""
    if not Path(".git").exists():
        print("  (not a git repository, so no CI workflow and no drift gate)")
        return
    cfg = load_config()
    ci = _ci_wanted(args, cfg)
    if ci:
        print("  .github/workflows/okl-verify.yml        a CI workflow running the drift gate on PRs")
        print(_dry_run_pin(args))
    else:
        print("  (no CI workflow: opt-in with --ci, or an earlier init recorded --no-ci)")
    if not _git_hook_wanted(args, cfg):
        # Name the real reason: with --ci and no hook choice, the hook is skipped because
        # CI gates drift, and the old line blamed a --no-git-hook nobody had passed.
        chose = getattr(args, "git_hook", None) is not None or "git_hook" in cfg
        print("  (no pre-push hook: " + ("--no-git-hook, or an earlier init recorded it)" if chose or not ci
                                         else "okl's CI workflow gates drift here; --git-hook adds the hook too)"))
        return
    hooks, why = _git_hooks_dir()
    review = _review_before_push_wanted(args, cfg)
    if hooks is None:
        print(f"  (no pre-push hook: {why})")
    else:
        print(f"  {hooks / 'pre-push'!s:<40}a git pre-push hook running the drift gate"
              + (" and the review before a push" if review else "") + " (never over another tool's hook)")


def _dry_run_pin(args: argparse.Namespace) -> str:
    """The dry run's line for the CI pin, decided as the real run decides it: another tool's
    file at the workflow's path stays unless --force, a symlink always, and neither gets a pin."""
    from .. import ownership
    force = getattr(args, "force", False)
    state = _workflow_state()
    foreign = _symlinked(WORKFLOW) is not None or (state == ownership.UNKNOWN and not force)
    if Path("src/okl/__init__.py").is_file():
        return "  (no CI pin: okl's own CI installs its checkout)"
    if foreign:
        return f"  (no CI pin: {WORKFLOW} is not okl's workflow, and is kept)"
    if state == ownership.MODIFIED and not force and not _workflow_reads_pin():
        return f"  (no CI pin: the kept, edited {WORKFLOW} does not read {OKL_VERSION_FILE.as_posix()})"
    version = _pinnable_version()
    if version is None:
        return "  (no CI pin: this okl is a dev or source build, so CI installs the newest release)"
    return (f"  {OKL_VERSION_FILE!s:<40}the okl release CI installs ({version}, or a newer pin "
            "it finds there)")


def _ci_wanted(args: argparse.Namespace, cfg: dict) -> bool:
    """Whether init installs the GitHub Actions workflow: --ci/--no-ci when given, else what
    an earlier init recorded (#111), else only where okl's workflow is already installed.

    Opt-in, because the workflow spends a private repo's Actions minutes and does nothing on
    another CI; drift is gated locally by default instead (_git_hook_wanted). A repo an older
    init gave the workflow keeps it, so upgrading okl never removes a gate."""
    flag = getattr(args, "ci", None)
    if flag is not None:
        return bool(flag)
    if "ci" in cfg:
        return bool(cfg["ci"])
    from .. import ownership
    return _workflow_state() in (ownership.OKL, ownership.MODIFIED)


def _workflow_state() -> str:
    """ownership.status of .github/workflows/okl-verify.yml. Only okl's own workflow (edited
    or not) is a drift gate: another file at that path is kept, never replaced, and checks
    nothing okl knows of."""
    from .. import ownership
    return ownership.status(WORKFLOW, WORKFLOW_SRC.read_text())


def _git_hook_wanted(args: argparse.Namespace, cfg: dict) -> bool:
    """Whether init installs the pre-push drift gate: --git-hook/--no-git-hook when given,
    else what an earlier init recorded, else wherever CI will not gate drift -- no workflow
    wanted, or one wanted where another tool's file holds its path -- so that, by default,
    drift is gated somewhere."""
    flag = getattr(args, "git_hook", None)
    if flag is not None:
        return bool(flag)
    if _review_before_push_wanted(args, cfg):
        return True      # the review before a push runs from this hook
    if "git_hook" in cfg:
        return bool(cfg["git_hook"])
    from .. import ownership
    return not _ci_wanted(args, cfg) or _workflow_state() == ownership.UNKNOWN


def _record_review_before_push(cfg: dict, args: argparse.Namespace) -> None:
    """Write what --review-before-push and --no-review-before-push say into `cfg`: the reviewer
    when one is named, and the setting when either flag is given. Neither flag leaves both alone."""
    if getattr(args, "review_before_push", None):
        cfg["review_cmd"] = args.review_before_push
    if getattr(args, "no_review_before_push", False):
        cfg["review_before_push"] = False
    elif getattr(args, "review_before_push", None) or getattr(args, "review_holds_push", False):
        # "hold" where asked, and kept where an earlier init recorded it; else true, in the background.
        cfg["review_before_push"] = "hold" if (getattr(args, "review_holds_push", False)
                                               or cfg.get("review_before_push") == "hold") else True


def _review_before_push_wanted(args: argparse.Namespace, cfg: dict) -> bool:
    """Whether the review before a push is on after this init: --no-review-before-push, else
    --review-before-push, else what the config records. Asked by the dry run too, which has the
    flags and a config no flag has reached yet."""
    if getattr(args, "no_review_before_push", False):
        return False
    return bool(getattr(args, "review_before_push", None) or getattr(args, "review_holds_push", False)) \
        or cfg.get("review_before_push") in (True, "hold")


def _init_interests(cfg: dict, args: argparse.Namespace) -> None:
    """Explicit --interests win; otherwise detect them, once, for a repo that has none."""
    if args.interests:
        cfg["interests"] = [t.strip().lower() for t in args.interests.split(",") if t.strip()]
    elif not cfg.get("interests"):
        # Detected, not demanded: the interest list gated what a first briefing could show,
        # and a new user had to know a closed vocabulary to fill it in. security and method
        # are added because the portable lessons are filed under them.
        stacks = _detect_stacks(Path.cwd())
        if stacks:
            cfg["interests"] = sorted({t for t, _ in stacks} | core.DEFAULT_INTERESTS)
            print("• detected " + ", ".join(f"{t} ({f})" for t, f in stacks)
                  + " — interests set; pass --interests to choose your own")


def _init_copilot(cfg: dict, args: argparse.Namespace) -> None:
    """Persist only an explicit Copilot choice; absence leaves config byte-for-byte alone."""
    choice = getattr(args, "copilot", None)
    if choice is not None:
        cfg["copilot"] = choice


def _worktree_of_a_set_up_checkout() -> Path | None:
    """The checkout whose config and store okl already uses here, when this is a linked git worktree
    with no config of its own between here and its top (a copy git keeps of the checkout's is not one:
    #649), and that checkout was set up; else None."""
    here = Path.cwd().resolve()
    linked = _linked_worktree(here)
    if linked is None:
        return None
    top, main = linked
    own = _find_config(here)
    if own is not None and own.is_relative_to(top):
        return None
    if own is not None and own.is_relative_to(main):
        return own.parent.parent
    # Where only a folder above both holds a config. Asked through okl's own probe: a checkout whose .okl is
    # closed is refused by name, where is_file() raises (lesson is-file-raises-in-unreadable-dir).
    return main if _config_in(main) is not None else None


def _init_writes_nothing(args: argparse.Namespace) -> int | None:
    """The exit code of an `okl init` that sets nothing up here, or None to go on: --uninstall, a
    git worktree of a set-up checkout (refused, 2), and --dry-run."""
    if getattr(args, "uninstall", False):
        return _uninstall(getattr(args, "dry_run", False))
    main_checkout = _worktree_of_a_set_up_checkout()
    if main_checkout is not None:
        # Since #492 okl in a worktree reads its main checkout's store; init here wrote a config of
        # the worktree's own beside a new, empty store, which every later command then read instead.
        print(f"okl init: this is a git worktree of {main_checkout}, and okl here already uses that "
              "checkout's store and settings. Run `okl init` there to change them: a store of this "
              "worktree's own would start empty, and nothing recorded in it would reach the main "
              "checkout.", file=sys.stderr)
        return 2
    if getattr(args, "dry_run", False):
        return _init_dry_run(args)
    return None


def cmd_init(args: argparse.Namespace) -> int:
    """Wire the current repo so the loop runs without manual follow-up steps:
    config, hooks (installed AND registered), CI verifier, MCP registration.

    `--dry-run` prints every path it would touch and writes nothing. This command
    installs executable hooks and a CI workflow into your repo; you should be able
    to see that list before it happens."""
    import shutil
    stop = _init_writes_nothing(args)
    if stop is not None:
        return stop
    repo = _repo_name(args)
    previous = _own_repo_name()
    if previous and previous != repo:
        # Only an explicit --repo gets here. Say what it costs: lessons recorded as
        # repo:<old> stop briefing in this repo.
        print(f"• repo renamed {previous} → {repo}: lessons scoped repo:{previous} "
              "no longer brief here")
    cfg = load_config()
    if not _init_owner(cfg, args):
        return 2
    cfg["repo"] = repo
    if args.service:
        cfg["service_url"] = args.service
    _init_interests(cfg, args)
    # Pin how to invoke okl on THIS machine, for hooks running outside the dev shell
    # (agent harnesses don't inherit venv/pipx PATH entries). Machine-local by design —
    # .okl/ is gitignored; hooks fall back to PATH and `python3 -m okl` regardless.
    cfg["okl_bin"] = shutil.which("okl") or f"{sys.executable} -m okl"
    # Recorded, defaults included, so a later run does not change its answer because the
    # workflow file came or went in between.
    cfg["ci"] = _ci_wanted(args, cfg)
    _init_copilot(cfg, args)
    _record_review_before_push(cfg, args)
    cfg["git_hook"] = _git_hook_wanted(args, cfg)
    if getattr(args, "review_after_writing", None) is not None:
        cfg["review_after_writing"] = args.review_after_writing
    path = save_config(cfg)
    print(f"✓ wrote {path}  (repo={repo}, mode={'remote' if cfg.get('service_url') else 'local'}"
          + (f", interests={','.join(cfg['interests'])}" if cfg.get("interests") else "") + ")")

    # The okl just pinned is the one the hooks run. Where the repo turned the warm model on and
    # that okl cannot load it, every briefing loses it silently: re-running init is how okl's
    # own repo came to brief without it for six days (#522).
    # A warm setting that is neither on nor off is refused by the commands that brief; init has
    # written the config by now, and stopping here would leave the hooks unwired.
    with contextlib.suppress(ValueError):
        warm_line, _ = warm_gap(cfg, os.environ.get("OKL_WARM"))
        if warm_line:
            print(warm_line)
    _wire_agents(args)
    _say_agent_review(cfg, args)
    _say_stop_hook_sees_worktrees()
    _say_stop_hook_asks_again()
    _say_hooks_answer_copilot()
    _say_prompt_hook_tells_its_time()
    _wire_drift_gates(cfg, force=getattr(args, "force", False))
    _wire_review_before_push(cfg)       # after the hook is in place: it reads the hook that is there
    _wire_owner_paths(cfg, args)
    if not getattr(args, "no_seed", False):
        _seed_first_run(Client())
    for line in _empty_store_guidance(Client()):
        print(line)
    # A kept interest list (#340) never gains a later default, so say what it hides (#374).
    # Local only, as the steps above: a remote store is a download, and doctor reports it.
    from .health import _interest_lines
    if Client().mode != "remote":
        for line in _interest_lines(Client(), say_unread=False):
            print(line)
        _say_quick_checks(cfg)
    # Said at install time, the one moment someone is reading okl's output and deciding
    # what to wire. Informational here: init succeeded; `okl doctor` is the re-runnable check.
    from .. import coexist
    found = coexist.detect(Path.cwd(), Path.home())
    if found:
        print("\n" + coexist.render(found))
    return 0


def _say_quick_checks(cfg: dict) -> None:
    """With no lesson check approved to run on edit, say how many lessons' checks last passed
    quickly, and how to see them (#467). Nothing when one is approved or none is quick. A line of
    advice: whatever stops it from being worked out leaves init's result as it was."""
    try:
        hint = quick_hint(Client(), cfg.get(ON_EDIT_KEY))
    except Exception:  # noqa: BLE001 - see above
        return
    if hint:
        print(f"• {hint}")


def _init_owner(cfg: dict, args: argparse.Namespace) -> bool:
    """Record --owner and --owned in `cfg`; False, having said why, for an owner CODEOWNERS would
    reject, before anything is written."""
    from .. import codeowners
    given = getattr(args, "owner", None)
    if given is not None:
        owner = codeowners.normalise_owner(given)
        if owner is None:
            print(f"! --owner {given!r} is not an owner CODEOWNERS accepts: @user, @org/team or an email")
            return False
        cfg["owner"] = owner
    given_paths = getattr(args, "owned", None) or []
    owned = [p.lstrip("/") for p in given_paths]   # validated as written: `/` alone strips to nothing
    bad = [g for g, p in zip(given_paths, owned, strict=True) if not codeowners.valid_path(p)]
    if bad:
        print(f"! --owned {bad[0]!r} is not one CODEOWNERS pattern (no spaces, '#', '!' or line breaks, "
              "and not the root alone)")
        return False
    if owned:
        cfg["owned"] = sorted({*cfg.get("owned", []), *owned})
        if not cfg.get("owner"):
            print("• --owned is recorded, and takes effect once --owner names who approves it")
    return True


def _wire_owner_paths(cfg: dict, args: argparse.Namespace) -> None:
    """init's owner step (#329): okl's CODEOWNERS block, and the Claude Code rules that keep an
    agent from undoing the branch rule behind it. Nothing without a recorded --owner."""
    from .. import codeowners
    owner = cfg.get("owner")
    if not owner:
        return
    path = codeowners.location(Path())
    if _refuse_symlink(path):
        return
    try:
        current = path.read_bytes().decode("utf-8") if path.is_file() else ""
        text, notes = codeowners.merge(current, owner, codeowners.owner_paths(cfg.get("owned", [])))
    except (UnicodeDecodeError, codeowners.MalformedBlockError) as e:
        print(f"! kept {path}: {e}. Fix or remove okl's lines in it, then re-run `okl init`.")
        return
    for note in notes:
        print(f"• {note}")
    if text == current:
        print(f"• owner-approved paths already current → {path}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))       # exact bytes: the file's own line endings stay
        print(f"✓ named {owner} code owner of {', '.join(codeowners.owned(text))} → {path} (commit it; "
              "GitHub enforces it only where a branch rule requires code-owner review: `okl doctor` "
              "says whether it does here)")
    wire = _should_wire_claude(args)
    if wire[1] != _OPTED_OUT and (wire[0] or wire[1] == _BY_PLUGIN) and _merge_owner_denies(Path(".claude")):
        print("✓ added Claude Code deny rules for editing branch protection and merging as an admin "
              "→ .claude/settings.json (they advise the agent; the branch rule is what enforces)")


def _merge_owner_denies(claude: Path) -> bool:
    """Add OWNER_DENY to permissions.deny in .claude/settings.json, keeping every other entry."""
    path = claude / "settings.json"
    if _refuse_symlink(path):
        return False
    try:
        settings = json.loads(path.read_text()) if path.exists() else {}
    except json.JSONDecodeError:
        print(f"! {path} is not valid JSON — not adding okl's deny rules; add them by hand: {list(OWNER_DENY)}")
        return False
    # `permissions: null` and a missing `deny` are filled in; any other shape is the user's to fix.
    perms = settings.get("permissions") if isinstance(settings, dict) else None
    if isinstance(settings, dict) and perms is None:
        perms = settings["permissions"] = {}
    if isinstance(perms, dict) and perms.get("deny") is None:
        perms["deny"] = []
    deny = perms.get("deny") if isinstance(perms, dict) else None
    if not isinstance(deny, list):
        print(f"! {path}'s permissions are not in the shape Claude Code reads — not adding okl's deny "
              f"rules; add them by hand: {list(OWNER_DENY)}")
        return False
    missing = [rule for rule in OWNER_DENY if rule not in deny]
    if not missing:
        return False
    deny.extend(missing)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n")
    return True


def _install_claude_wiring(claude: Path, force: bool = False) -> None:
    """Install AND register the hooks: the UserPromptSubmit check (the enforced read), the
    Stop encode reminder (the write-side catch), the read briefing after a file is read
    (PostToolUse on Read, #94), the edit checks (PostToolUse on edits, #435), and the forgetting of
    what the read hook briefed after a compaction or /clear (SessionStart, #577). Scripts come
    from the packaged scaffold — one canonical source, no drift. Also registers the MCP server
    when the extra exists."""
    hooks = claude / "hooks"
    hooks.mkdir(exist_ok=True)
    scaffold_hooks = Path(__file__).parent.parent / "scaffold" / "hooks"
    for name, label in [("userpromptsubmit-okl-check.sh", "pre-task check hook (UserPromptSubmit)"),
                        ("stop-okl-encode.sh", "encode reminder (Stop hook)"),
                        ("posttooluse-okl-read.sh", "read briefing (PostToolUse on Read)"),
                        ("posttooluse-okl-edit.sh", "edit checks (PostToolUse on edits; runs only checks "
                                                    "approved with okl on-edit add)"),
                        ("sessionstart-okl-forget.sh", "read-briefing reset (SessionStart after a compaction "
                                                       "or /clear)")]:
        _place_owned(hooks / name, (scaffold_hooks / name).read_text(), label, force)
    _place_owned(claude / REVIEW_SKILL.relative_to(".claude"), REVIEW_SKILL_SRC.read_text(),
                 "review-after-writing skill (okl-review; the Stop hook names it)", force)
    _place_owned(claude / PLAN_SKILL.relative_to(".claude"), PLAN_SKILL_SRC.read_text(),
                 "planning-contract skill (okl-plan; okl check --plan)", force)
    if _merge_hook_settings(claude):
        print("✓ registered the hooks in .claude/settings.json (UserPromptSubmit, Stop, PostToolUse on Read "
              "and on edits, SessionStart after a compaction)")
    else:
        print("• hooks already registered in .claude/settings.json")
    # MCP: register the okl server only if the extra is importable (a registration whose
    # dependency is missing would be a broken tool, worse than none).
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("• MCP extra not installed — `pip install 'observed-knowledge-ledger[mcp]'` then re-run init")
        print("  to register the agent tools. (The distribution is not named `okl`; PyPI refuses that.)")
        return
    mcp_path = Path(".mcp.json")
    if _refuse_symlink(mcp_path):
        return
    mcp_cfg = _read_mcp_json(mcp_path)
    servers = mcp_cfg.setdefault("mcpServers", {})
    _place_owned(MCP_LAUNCHER, (scaffold_hooks / MCP_LAUNCHER.name).read_text(),
                 "MCP server launcher", force)
    if "okl" not in servers:
        servers["okl"] = dict(MCP_ENTRY)
        mcp_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n")
        print("✓ registered okl MCP server → .mcp.json (okl_check, okl_search, okl_get, "
              "okl_record, okl_update, okl_retire)")
    elif servers["okl"] in LEGACY_MCP_ENTRIES:
        servers["okl"] = dict(MCP_ENTRY)
        mcp_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n")
        print("✓ upgraded the okl MCP server in .mcp.json: it starts okl the way the hooks do, "
              "so a session without your shell's PATH still has the okl tools")


def _wire_drift_gates(cfg: dict, force: bool) -> None:
    """init's drift gates, as `cfg` records them: the GitHub workflow, the pre-push hook."""
    if not Path(".git").exists():
        # Loud, because the drift layer is dead without history: drift compares governed
        # files against their last-verified commit.
        print("⚠ not a git repository — the drift verifier (okl drift) and its gates are DISABLED")
        print("  until `git init`: drift compares governed files against their last-verified commit.")
        return
    if cfg["ci"]:
        _install_ci_verifier(force=force)
    else:
        print("• no GitHub Actions workflow (`okl init --ci` adds one). A local hook is skippable "
              "and per-clone; on a team, gate drift in CI too")
    from .. import ownership
    if cfg["git_hook"]:
        _install_git_hook(force=force)
    elif not cfg["ci"] or _workflow_state() == ownership.UNKNOWN:
        print("! drift is gated nowhere here (no pre-push hook, and no okl CI workflow): "
              "`okl init --git-hook` or `okl init --ci` adds a gate")


def _pinnable_version() -> str | None:
    """This okl's version when it is a release installed from an index, the only kind CI can
    install by version; None for an editable, local-path or VCS install (PEP 610 records a
    `direct_url.json` for those: the 0.11.0 review found an editable install reporting a
    version PyPI did not yet hold), for no installed metadata, and for a dev or local build."""
    from importlib import metadata

    from .. import __version__
    try:
        if metadata.distribution("observed-knowledge-ledger").read_text("direct_url.json") is not None:
            return None
    except (metadata.PackageNotFoundError, OSError, ValueError):
        # Unreadable install metadata cannot show an index install: pin nothing, as for a dev build.
        return None
    return __version__ if PUBLIC_VERSION.fullmatch(__version__) else None


def _version_key(version: str) -> tuple:
    """A public version's PEP 440 order; for anything else, a key that orders before every version.

    0.11.0a1 < 0.11.0rc1 < 0.11.0 < 0.11.0.post1, and 0.11 == 0.11.0. Ordering the release
    numbers alone put a release candidate level with its final, so init replaced a final pin
    with the candidate (the 0.11.0 review)."""
    m = PUBLIC_VERSION.fullmatch(version)
    if m is None:
        return ((), -1, 0, -1)          # below every pre-release rank, so below "0a0" too
    release, pre, pre_n, post = m.groups()
    numbers = [int(x) for x in release.split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    pre_rank = {"a": 0, "b": 1, "rc": 2, None: 3}[pre]
    return (tuple(numbers), pre_rank, int(pre_n or 0), int(post) if post else -1)


def _pin_okl_version() -> None:
    """Write the okl release CI installs (OKL_VERSION_FILE), never moving it backwards.

    A teammate on an older okl, or on a dev build, keeps the pin as it is: rewriting it would
    roll CI back, and two okl versions would flip it on every init. okl's own repo pins nothing,
    since its workflow installs the checkout.
    """
    if Path("src/okl/__init__.py").is_file() or _refuse_symlink(OKL_VERSION_FILE):
        return
    ours = _pinnable_version()
    try:
        current = OKL_VERSION_FILE.read_text().strip() if OKL_VERSION_FILE.is_file() else ""
    except (OSError, ValueError) as e:
        # Not overwritten: a file okl cannot read is not one it can tell is its own.
        print(f"! kept {OKL_VERSION_FILE}: unreadable ({type(e).__name__}). Fix or delete it, "
              f"then re-run; CI's install step fails on it until then.")
        return
    if ours is None:
        stays = f"stays on okl {current}" if current else "installs the newest okl release"
        print(f"• CI {stays}: this okl is a dev or source build, so it moves no pin")
    elif _version_key(current) > _version_key(ours):
        print(f"• CI stays on okl {current} ({OKL_VERSION_FILE}), newer than this okl ({ours})")
    elif _version_key(current) == _version_key(ours):
        print(f"• CI already pinned to okl {current} → {OKL_VERSION_FILE}")
    else:
        # Missing, older, or not a version at all (CI refuses that one): this okl's release.
        OKL_VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        OKL_VERSION_FILE.write_text(ours + "\n")
        print(f"✓ CI pinned to okl {ours} → {OKL_VERSION_FILE} (commit it; `okl init` after an "
              f"upgrade moves it)")


def _install_ci_verifier(force: bool = False) -> None:
    """Install the CI verifier workflow instead of printing a copy instruction, and pin the okl
    release it installs."""
    from .. import ownership
    _place_owned(WORKFLOW, WORKFLOW_SRC.read_text(), "CI verifier (drift gate + repo gates on every PR)",
                 force)
    # Only okl's workflow (edited or not) reads the pin: beside another tool's file, or a refused
    # symlink, a pin would be a file nothing uses.
    if _symlinked(WORKFLOW) is not None or _workflow_state() not in (ownership.OKL, ownership.MODIFIED):
        print(f"• no CI pin written: {WORKFLOW} is not okl's workflow")
    elif not _workflow_reads_pin():
        print(f"! no CI pin written: {WORKFLOW} is kept as edited, and its install step does not "
              f"read {OKL_VERSION_FILE.as_posix()} (it predates 0.11.0, or the step was changed), so "
              "CI installs the newest okl. `okl init --force` replaces it with okl's workflow.")
    else:
        _pin_okl_version()


def _say_review_after_writing(cfg: dict) -> None:
    """With the review after writing on (the default since 0.17.0), say so, what it costs and how to
    turn it off, and say when this project's Stop hook cannot ask for it: an edited copy from before
    it, which init keeps unless --force. Read from the copy on disk, comments ignored, as
    _workflow_reads_pin reads the workflow. A hook okl's plugin provides lives outside the project
    and is not read."""
    try:
        on = review_setting(None, cfg.get("review_after_writing"))
    except ValueError:
        return   # okl check refuses the value itself, with the reason
    if not on:
        return
    print("• review after writing: on. Before the agent finishes, the Stop hook asks it to check its "
          "code against the lessons (`okl check --change`), each lesson in a sub-agent of its own, "
          "which costs a session per lesson checked. Turn it off with `okl init "
          "--no-review-after-writing`, or for one session with OKL_REVIEW_AFTER_WRITING=0")
    try:
        text = STOP_HOOK.read_text(errors="replace")
    except OSError:
        return
    if not any("check --change" in line for line in text.splitlines() if not line.lstrip().startswith("#")):
        print(f"! {STOP_HOOK} is an edited copy that does not ask for it, so the review will not run. "
              "`okl init --force` replaces it with okl's.")


def _say_stop_hook_sees_worktrees() -> None:
    """Say when this project's Stop hook is an edited copy from before it looked at other worktrees: init
    keeps it, and then work committed only in another worktree asks neither the review nor what was
    learned (lesson owned-file-features-check-the-kept-copy). Read as _say_review_after_writing reads it,
    and whether the review is on or off, since the hook asks the encode question either way."""
    try:
        text = STOP_HOOK.read_text(errors="replace")
    except OSError:
        return   # no project hook: okl's plugin provides it, or Claude Code is not wired here
    if not any("worktree list" in line for line in text.splitlines() if not line.lstrip().startswith("#")):
        print(f"! {STOP_HOOK} is an edited copy from before the Stop hook looked at other worktrees: work "
              "committed only in another worktree of this repo will not make it ask. `okl init --force` "
              "replaces it with okl's.")


def _say_stop_hook_asks_again() -> None:
    """Say when this project's Stop hook is an edited copy from before it asked again (#391): init keeps it,
    and it asks once a session, whatever the session does afterwards. Read as
    _say_stop_hook_sees_worktrees reads it."""
    try:
        text = STOP_HOOK.read_text(errors="replace")
    except OSError:
        return
    if not any("okl-asked-" in line for line in text.splitlines() if not line.lstrip().startswith("#")):
        print(f"! {STOP_HOOK} is an edited copy from before the Stop hook asked again: it asks once a session, "
              "so later work gets no review and no question. `okl init --force` replaces it with okl's.")


def _say_hooks_answer_copilot() -> None:
    """Say which of this project's hooks are edited copies from before they answered GitHub Copilot CLI
    (#583). Copilot CLI runs them from .claude/settings.json too, and init keeps an edited copy, so the
    docs' promise that it is briefed and held would not hold there, and nothing else says so (lesson
    owned-file-features-check-the-kept-copy). Each is read as _say_stop_hook_sees_worktrees reads the
    Stop hook, by a line only the current copy runs, comments ignored; a hook not in the project
    (okl's plugin provides it) is not read."""
    for hook, needs, lost in (
            (PROMPT_HOOK, "own_question", "a block from it is only a warning there, and okl's own question "
                                          "comes back to the agent briefed"),
            (STOP_HOOK, '"decision": "block"', "its question is only a warning there, so it is never asked"),
            (READ_HOOK, '.get("path")', "it finds no file in Copilot's view tool, so no file's lessons are "
                                        "briefed")):
        try:
            text = hook.read_text(errors="replace")
        except OSError:
            continue
        if not any(needs in line for line in text.splitlines() if not line.lstrip().startswith("#")):
            print(f"! {hook} is an edited copy from before it answered GitHub Copilot CLI, which runs it too: "
                  f"{lost}. `okl init --force` replaces it with okl's.")


def _say_prompt_hook_tells_its_time() -> None:
    """Say when this project's prompt hook is an edited copy from before it told okl how long its failed tries
    took (#635): init keeps it, and then git still gets its whole time after them, so Claude Code can stop the
    hook and let the prompt through unbriefed (lesson owned-file-features-check-the-kept-copy). Read as
    _say_stop_hook_sees_worktrees reads the Stop hook."""
    try:
        text = PROMPT_HOOK.read_text(errors="replace")
    except OSError:
        return   # no project hook: okl's plugin provides it, or Claude Code is not wired here
    if not any("OKL_HOOK_SPENT_S" in line for line in text.splitlines() if not line.lstrip().startswith("#")):
        print(f"! {PROMPT_HOOK} is an edited copy from before it told okl how long its failed tries took: after "
              "them, a slow git can take the hook past Claude Code's 30 seconds, and the prompt goes through "
              "unbriefed. `okl init --force` replaces it with okl's.")


STOP_HOOK = Path(".claude/hooks/stop-okl-encode.sh")
PROMPT_HOOK = Path(".claude/hooks/userpromptsubmit-okl-check.sh")
READ_HOOK = Path(".claude/hooks/posttooluse-okl-read.sh")
REVIEW_SCRIPT = Path("ci/lesson-review.sh")
REVIEW_SCRIPT_SRC = Path(__file__).resolve().parents[1] / "scaffold" / "ci" / "lesson-review.sh"
# The line that runs the review from another tool's pre-push hook. Only exit 1 holds the push: 2 is a
# review that did not run.
_REVIEW_LINE = 'REVIEW_CMD="<your reviewer>" bash ci/lesson-review.sh --before-push || [ $? -ne 1 ] || exit 1'


def _wire_review_before_push(cfg: dict) -> None:
    """Where the repo asks for the review before a push: put the review script in the repo when it
    has none, then say what is still in the way, and what the review costs. The pre-push hook is
    installed with the drift gates, since asking for this review asks for the hook. init does these
    itself: printed as steps to take, they were steps nobody took (lesson n_58119d0a63d9)."""
    if cfg.get("review_before_push") not in (True, "hold"):
        return
    link = _symlinked(REVIEW_SCRIPT)
    if link is not None:
        print(f"! kept {REVIEW_SCRIPT}: {link} is a symlink, and okl does not write through links.")
    elif not REVIEW_SCRIPT.exists():
        REVIEW_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
        # As bytes: written as text, Windows turns each newline into CRLF and bash cannot run the script.
        REVIEW_SCRIPT.write_bytes(REVIEW_SCRIPT_SRC.read_bytes())
        REVIEW_SCRIPT.chmod(0o755)
        print(f"✓ installed the review script → {REVIEW_SCRIPT} (commit it: the pre-push hook runs it from the repo)")
    _say_review_before_push(cfg)
    how = ("It runs in the foreground: the push waits a few minutes, and a lesson reported broken holds it once"
           if cfg.get("review_before_push") == "hold" else
           "It runs in the background, so no push waits: the report is shown at your next push and given to your "
           "agent at its next prompt (--review-holds-push holds the push for it)")
    print(f"• review before a push: on, with `{cfg.get('review_cmd') or '(no reviewer named: --review-before-push <command>)'}`. "
          f"A branch's first push is reviewed in full, one call to pick and one per lesson picked (about twenty at REPORT §4bt's median); a later push checks again only what "
          f"that review reported broken or could not check. {how}. Turn it off with `okl init --no-review-before-push`, or for one "
          "push with OKL_REVIEW_BEFORE_PUSH=0")


def _say_review_before_push(cfg: dict) -> None:
    """Say when the repo asks for the review before a push ("review_before_push") and a file it
    needs cannot give it: no pre-push hook that runs it, or a kept copy of the review script from
    before `--before-push`. Each leaves the setting on and doing nothing, and nothing else says so
    until a push goes unreviewed (lesson owned-file-features-check-the-kept-copy). The same for the
    commit status that review sets ("review_status", #547): a hook or script kept from before it
    never asks for one, and a branch rule that requires it leaves every pull request waiting."""
    status = cfg.get("review_status") is True
    if cfg.get("review_before_push") not in (True, "hold"):
        if status:
            print("! commit status: on in .okl/config.json (\"review_status\"), and the review before a push that "
                  "sets it is off: `okl init --review-before-push <reviewer>` turns it on")
        return
    hooks, _ = _git_hooks_dir()
    hook = hooks / "pre-push" if hooks else None
    try:
        hook_text = hook.read_text(errors="replace") if hook else ""
    except OSError:
        hook_text = ""
    if "--before-push" not in hook_text:
        how = ("none is installed, since --no-git-hook was given or git has no hooks directory okl may write to"
               if not hook_text else
               f"add this line to {hook}, or let `okl init --force` replace an older okl hook:\n    {_REVIEW_LINE}")
        print(f"! review before a push: on in .okl/config.json, and no pre-push hook here runs it ({how})")
    elif status and "LESSON_REVIEW_STATUS" not in hook_text:
        print(f"! commit status: on in .okl/config.json, and {hook} is from before it, so no status is set: "
              "`okl init --force` replaces an older okl hook; another tool's hook passes "
              'LESSON_REVIEW_STATUS=1 LESSON_REVIEW_REMOTE="$2" to the review')
    try:
        script = REVIEW_SCRIPT.read_text(errors="replace")
    except OSError:
        print(f"! review before a push: on, and {REVIEW_SCRIPT} is not in this repo: `okl init` puts it there.")
        return
    if "--before-push" not in script:
        print(f"! review before a push: on, and {REVIEW_SCRIPT} here is from before it: it would review with "
              "nothing remembered, held or timed. `okl scaffold --force` replaces it.")
    elif status and "LESSON_REVIEW_STATUS" not in script:
        print(f"! commit status: on, and {REVIEW_SCRIPT} here is from before it, so no status is set. "
              "`okl scaffold --force` replaces it.")
    if "folders.reverse()" not in script and _config_committed():
        print(f"! review before a push: this repo commits its .okl/config.json, and {REVIEW_SCRIPT} here is an older "
              "copy: after a push from a git worktree it leaves its report where okl does not look, so your agent "
              "is not given it. `okl scaffold --force` replaces it.")


def _config_committed() -> bool:
    """Whether git tracks this repo's own config. False where git cannot say: only a note depends on it."""
    root = Path.cwd().resolve()
    try:
        return _tracked(root, root / ".okl" / "config.json")
    except OKLNotConfiguredError:
        return False


def _workflow_reads_pin() -> bool:
    """Whether the workflow at WORKFLOW reads the pin. One okl wrote before 0.11.0, edited since
    (Dependabot bumps it) and so kept, installs the newest okl whatever the pin says: writing it
    there reported a pin CI never used (the 0.11.0 release sweep)."""
    try:
        text = WORKFLOW.read_text(errors="replace")
    except OSError:
        return False
    # The `Install okl` step's own commands: a comment, or another step, naming the file reads
    # nothing (review of the 0.11.0 release).
    step = re.split(r"\n\s*- name:", text.split("- name: Install okl", 1)[1], maxsplit=1)[0] \
        if "- name: Install okl" in text else ""
    return any(OKL_VERSION_FILE.as_posix() in line for line in step.splitlines()
               if not line.lstrip().startswith("#"))


GIT_HOOK_SRC = Path(__file__).parent.parent / "scaffold" / "git-hooks" / "pre-push"

# What to add to a pre-push hook okl did not write. `|| [ $? -ne 1 ]` lets exit 2 (did not
# run) through, and stays correct in a hook running under `set -e`.
_GATE_LINE = "okl drift --gate || [ $? -ne 1 ] || exit 1"


def _git_hooks_dir(root: Path | None = None) -> tuple[Path | None, str]:
    """Where git runs this repo's hooks, relative to `root` (default: here), or None and why.

    Git is asked, so core.hooksPath (Husky and similar) is honoured. A hooks directory
    outside `root` -- a global core.hooksPath, or the shared .git of a linked worktree --
    is refused: okl writes only inside the repo it was run in.
    """
    import subprocess
    root = root or Path.cwd()
    try:
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-path", "hooks"],
                           capture_output=True, text=True, timeout=10, env=git_env(root))
    except (OSError, subprocess.TimeoutExpired):
        return None, "git could not be run"
    if r.returncode != 0:
        return None, "not a git repository"
    # Lexical, not resolve(): a symlink on the way is _place_owned's to refuse, by name.
    hooks = Path(os.path.normpath(root / r.stdout.strip()))
    if not hooks.is_relative_to(root):
        return None, (f"git runs this repo's hooks from {hooks}, outside this directory "
                      "(a global core.hooksPath, or a linked worktree), and okl writes only "
                      "inside the repo")
    return hooks.relative_to(root), ""


def _install_git_hook(force: bool = False) -> None:
    """Install the pre-push drift gate (#90) where git will run it, never over another
    tool's hook: a pre-push hook okl did not write is kept even with --force, and the line
    that runs the gate from it is printed instead."""
    from .. import ownership
    hooks, why = _git_hooks_dir()
    if hooks is None:
        print(f"! no pre-push hook installed: {why}.")
        return
    dst = hooks / "pre-push"
    shipped = GIT_HOOK_SRC.read_text()
    if _symlinked(dst) is None and ownership.status(dst, shipped) == ownership.UNKNOWN:
        print(f"! kept {dst}: another pre-push hook is there, and okl does not replace a hook "
              f"it did not write. To gate drift from it (with Husky, in .husky/pre-push), add:"
              f"\n    {_GATE_LINE}")
        return
    _place_owned(dst, shipped, "pre-push drift gate (git hook)", force)


def _save_beside_loaded(cfg: dict) -> Path:
    """Write `cfg` to the config `load_config` read, or to this folder when there was none. Saved to
    the current folder instead, `okl push` or `okl connect` run from a subfolder started a second
    .okl/config.json there, and later commands run there opened a new, empty store beside it
    (CodeRabbit CLI review of #505)."""
    found = _find_config()
    try:
        return save_config(cfg, found.parent.parent if found else None)
    except OSError as e:      # a read-only folder: a traceback and exit 1, which says "findings"
        raise ValueError(f"the config could not be saved ({e})") from e


def cmd_connect(args: argparse.Namespace) -> int:
    """Point this repo at a shared service, and optionally store its token.

    Writing the token into .okl/config.json is a convenience for a laptop; CI and
    shared machines should pass OKL_TOKEN instead. save_config drops a .gitignore
    beside it so the secret cannot be committed either way.
    """
    cfg = load_config()
    # A remembered token belongs to the service it was given for: connecting to another one
    # without --token kept it, and the next request sent one service's token to a different host
    # (lesson remembered-token-follows-its-target; found by the review of #505).
    if not args.token and cfg.get("service_url") != args.url:
        cfg.pop("token", None)
    cfg["service_url"] = args.url
    if args.token:
        cfg["token"] = args.token
    path = _save_beside_loaded(cfg)
    print(f"✓ connected → {args.url}  ({path})")
    return 0


def _push_refusal(url: object) -> str | None:
    """Why `url` cannot be pushed to, or None. Plain http is taken only for this machine: a push
    sends every lesson, which say where the code is weak, and the token with them."""
    from urllib.parse import urlsplit
    if not isinstance(url, str):      # a hand-edited config's push_url: urlsplit died on it, exit 1
        return f"the target must be an https:// URL of an okl service, got {url!r}"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return f"the target must be an https:// URL of an okl service, got {url!r}"
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        return (f"plain http to {parts.hostname} would send the lessons and the token unencrypted: "
                "use https, or http only for a service on this machine")
    return None


def cmd_push(args: argparse.Namespace) -> int:
    """Copy this repo's lessons to a deployed okl service, one way: the copy CI reads, since a
    runner cannot see the gitignored local store. `--to` names the service and `--token` its
    token; both are remembered in .okl/config.json (gitignored), so later a bare `okl push`
    repeats it. `--dry-run` says what would be sent and sends and saves nothing.

    Exit 0 when the copy matches the local store, 2 when there is no target, no local store, or
    the service refused or could not be reached; then nothing is remembered."""
    from urllib.parse import urlsplit
    cfg = load_config()
    url = args.to or cfg.get("push_url")
    # The remembered token belongs to the remembered service. `--to` naming another one without
    # `--token` reused it at first, which sent one service's token to a different host.
    token = args.token or (cfg.get("push_token") if url == cfg.get("push_url") else None)
    if not url:
        print("okl push: no service to push to. Name it once with `okl push --to <https url> "
              "[--token <token>]`; it is remembered in .okl/config.json.", file=sys.stderr)
        return 2
    refusal = _push_refusal(url)
    if refusal:
        print(f"okl push: {refusal}", file=sys.stderr)
        return 2
    sent = Client().push_to(Client.for_service(url, token), dry_run=args.dry_run)
    if sent.get("skipped_edges"):
        print(f"okl push: left out {sent['skipped_edges']} edge(s) this okl no longer accepts (an empty end, from an older okl); they stay in the local store", file=sys.stderr)
    where = urlsplit(url).hostname      # never the whole URL: it can carry a password
    counts = f"{sent['nodes']} lesson(s) and {sent['edges']} edge(s)"
    if args.dry_run:
        print(f"okl push --dry-run: would send {counts} to {where}; {sent['unchanged']} lesson(s) there "
              "already match. Nothing was sent.")
        return 0
    if args.to or args.token:
        cfg["push_url"] = url
        cfg.pop("push_token", None)      # never the last target's token beside a new target
        if token:
            cfg["push_token"] = token
        try:
            _save_beside_loaded(cfg)
        except ValueError as e:
            print(f"okl push: the lessons were pushed to {where}, but {e}, so the target is not remembered",
                  file=sys.stderr)
            return 2
    print(f"✓ pushed {counts} to {where}; {sent['unchanged']} lesson(s) there already matched")
    return 0


def cmd_scaffold(args: argparse.Namespace) -> int:
    """Stamp the portable method kit (canon, skills, agent, commands, gates, evals, hook) into a repo."""
    from ..scaffold_cmd import scaffold
    res = scaffold(target=args.target, repo=args.repo, force=args.force, plugin=args.plugin,
                   profile=args.profile)
    print(f"✓ scaffolded method kit into {res['root']}  (repo={res['repo']}"
          + (f", profiles={'+'.join(args.profile)}" if args.profile else "")
          + (", as Claude Code plugin" if res['plugin'] else "") + ")")
    print(f"  {len(res['written'])} file(s) written, {len(res['skipped'])} skipped (already existed).")
    if args.verbose:
        for f in res["written"]:
            print(f"    + {f}")
    if res["skipped"] and not args.force:
        print(f"  skipped (use --force to overwrite): {', '.join(res['skipped'][:8])}"
              + (" …" if len(res['skipped']) > 8 else ""))
    if res["fills"]:
        print(f"\n  {len(res['fills'])} <<FILL>> slot(s) to complete (stack-specific rules):")
        for f in res["fills"]:
            print(f"    • {f}")
        print("  grep -rn '<<FILL' . to find them all later.")
    print("\nNext: `okl init` to wire the knowledge layer, then `/feature-spec` before your first change.")
    return 0
