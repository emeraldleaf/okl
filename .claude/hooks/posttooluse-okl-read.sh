#!/usr/bin/env bash
# okl-fingerprint: sha256:a7877d480e1c98241100b2f4c24ebfb5839f2a2b8d3301c083c1c6d0ff2dacc9
# PostToolUse hook on Read — brief the lessons that govern a file when the agent reads it (#94).
#
# The prompt hook briefs once, when a prompt is sent; within a long turn the edit a lesson
# governs can come many tool calls later. This hook runs after a Read, asks
# `okl check --path <file>` which lessons govern the file, and returns them as
# `hookSpecificOutput.additionalContext`, which Claude Code puts next to the read's result,
# before any edit, and as a top-level `additionalContext`, the one key GitHub Copilot CLI reads
# when it runs this hook from .claude/settings.json (#583). Each lesson once per session, again
# only while drift marks it. REPORT §4aj measured whether it arrives. It never blocks: a read
# has already happened, so when okl cannot
# answer it says so in one line instead of staying silent, and a file no lesson governs gets
# nothing at all.
set -uo pipefail

# Anchor to the project, as the other hooks do: from a directory a `cd` drifted to, okl finds
# no config. Claude Code sets CLAUDE_PROJECT_DIR for every hook; without it, stay where we are.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || exit 0
fi

# Switched off by name: OKL_DISABLED_HOOKS=read (or briefing,encode,read).
case ",${OKL_DISABLED_HOOKS:-}," in *,read,*) exit 0 ;; esac

# The .okl/config.json okl reads here, as okl itself finds it (client._find_config; a test holds the two
# to one answer): the nearest at or above this folder. In a git worktree it is the main checkout's, both
# where the worktree has none (git ignores .okl/), whatever a folder above it holds (#651), and where its own is the copy git keeps of a committed
# one: walking up alone, the first took the repo for one never set up, so every hook stepped aside, and
# the second briefed from a new, empty store (#649). A .okl this user cannot open, up to the top of the
# repo, is answered too, so the hook goes on and okl says why it refuses: passed over, a prompt went
# through unbriefed, or was briefed from an outer repo's store (#645).
okl_config() {
  local d own="" top="" gitdir common="" main rel above=""
  # The folder's real path, as okl resolves it: a project opened through a symlink to a folder inside the
  # repo has no .okl or .git above the link, and the hook took it for one never set up.
  d=$(pwd -P 2>/dev/null) || d="$PWD"
  # Git as it finds the repository from the folder: started from another repository's git hook, these
  # name that one, and the answer was its config.
  local here=(env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR -u GIT_OBJECT_DIRECTORY
              -u GIT_ALTERNATE_OBJECT_DIRECTORIES -u GIT_IMPLICIT_WORK_TREE -u GIT_GRAFT_FILE
              -u GIT_NO_REPLACE_OBJECTS -u GIT_REPLACE_REF_BASE -u GIT_PREFIX -u GIT_INTERNAL_SUPER_PREFIX
              -u GIT_SHALLOW_FILE git)
  while [[ "$d" != "/" ]]; do
    if [[ -z "$own" ]]; then
      if [[ -f "$d/.okl/config.json" ]]; then own="$d/.okl/config.json"
      elif [[ -z "$top" && -d "$d/.okl" && ! -x "$d/.okl" ]]; then printf '%s\n' "$d/.okl/config.json"; return 0; fi
    fi
    if [[ -z "$top" && -e "$d/.git" ]]; then top="$d"; fi
    [[ -n "$own" && -n "$top" ]] && break
    d=$(dirname "$d")
  done
  # A linked worktree's .git is a file. So is a submodule's, and that of a repo whose git directory is
  # kept apart from its files: which one it is, git's answer below tells.
  if [[ -n "$own" ]] && [[ -z "$top" || ! -f "$top/.git" ]]; then
    printf '%s\n' "$own"; return 0
  fi
  if [[ -n "$own" && "$own" != "$top/"* ]]; then
    above=$(cd -P "${own%/.okl/config.json}/" 2>/dev/null && pwd -P) || above="${own%/.okl/config.json}"
  fi
  # Asked for plainly and made absolute here. --path-format is git 2.31's, and an older git prints
  # an option it does not know back as a line of its answer: in a worktree under git 2.30 this
  # read two lines, found no config, and the hook stepped aside as if okl had never been set up.
  gitdir=$("${here[@]}" rev-parse --git-dir 2>/dev/null) || gitdir=""
  [[ "$gitdir" == /* ]] || gitdir="$PWD/$gitdir"
  # Only a linked worktree's own git directory holds a commondir file, as okl itself asks. Without this, a
  # repo made with --separate-git-dir took the config of whatever folder its git directory is kept in.
  if [[ -f "$gitdir/commondir" ]]; then
    common=$("${here[@]}" rev-parse --git-common-dir 2>/dev/null) || common=""
  fi
  [[ "$common" == /* ]] || common="$PWD/$common"
  if [[ "${common##*/}" == ".git" ]]; then
    main=$(cd -P "${common%/.git}" 2>/dev/null && pwd -P) || main="${common%/.git}"
    rel=".okl/config.json"
    # One above the worktree is the checkout's own where it lies inside it, and another project's where
    # it does not: there the checkout's comes first (#651).
    if [[ -n "$above" && "$above/" == "$main/"* ]]; then printf '%s\n' "$own"; return 0; fi
    [[ -n "$own" && -z "$above" ]] && rel="${own#"$top/"}"
    if [[ -f "$main/$rel" ]] || [[ -d "$main/${rel%/config.json}" && ! -x "$main/${rel%/config.json}" ]]; then
      if [[ -z "$own" || -n "$above" ]] || "${here[@]}" -C "$top" --literal-pathspecs ls-files --error-unmatch -- "$rel" \
           >/dev/null 2>&1; then
        printf '%s\n' "$main/$rel"; return 0
      fi
    fi
  fi
  [[ -n "$own" ]] || return 1
  printf '%s\n' "$own"
}

# Not enrolled: step aside, as the other hooks do. The plugin's hooks run in every repo the user
# opens, and most were never set up with `okl init`.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -z "${OKL_SERVICE_URL:-}${OKL_DATABASE_URL:-}" ]]; then
  okl_config >/dev/null || exit 0
fi

# python3 reads the payload below. Without it the hook cannot tell which file was read, and
# exiting silent reads to the agent as "no lessons here": say so instead, in JSON built
# without python (a fixed text, so nothing needs escaping).
if ! command -v python3 >/dev/null 2>&1; then
  said="OKL NOT BRIEFED: python3 is not on PATH, so the read hook could not tell which file was read. Lessons may govern it that you cannot see; check before relying on what you read."
  printf '{"additionalContext": "%s", "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "%s"}}\n' "$said" "$said"
  exit 0
fi

# The read: which file, in which session. Anything unreadable is no file, and no briefing.
# Claude Code names the file `file_path`; Copilot CLI, sending its view tool as Read, `path` (#583).
payload=$(cat 2>/dev/null || true)
parsed=$(printf '%s' "$payload" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
t = d.get("tool_input") or {}
print(t.get("file_path") or t.get("path") or "")
print(d.get("session_id", ""))
' 2>/dev/null) || parsed=""
file=$(printf '%s\n' "$parsed" | sed -n 1p)
session_id=$(printf '%s\n' "$parsed" | sed -n 2p)
[[ -n "$file" ]] || exit 0

# Same resolver as the other hooks (env → pinned config → PATH → python3 -m okl). OKL is an
# array, so a path with spaces stays one word; a pinned value is a path, or a python followed
# by " -m okl" that can still import okl.
try_pinned() {
  case "$1" in
    *" -m okl") command -v "${1% -m okl}" >/dev/null 2>&1 \
                  && "${1% -m okl}" -c "import okl" >/dev/null 2>&1 && OKL=("${1% -m okl}" -m okl) ;;
    *) command -v "$1" >/dev/null 2>&1 && OKL=("$1") ;;
  esac
}
OKL=()
okl_layer=0
# The layers, in order: 1 OKL_BIN, 2 the okl_bin pinned in .okl/config.json, 3 okl on PATH,
# 4 python3 -m okl. $1 is the first layer to try, so a command that resolved but then could
# not start can resume at the next one, as in the prompt hook (#152).
resolve_okl() {
  local from="${1:-1}"
  if [[ "$from" -le 1 ]] && [[ -n "${OKL_BIN:-}" ]] && try_pinned "$OKL_BIN"; then okl_layer=1; return 0; fi
  local cfg
  if [[ "$from" -le 2 ]] && cfg=$(okl_config); then
    local bin
    bin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("okl_bin") or "")' \
          "$cfg" 2>/dev/null || true)
    if [[ -n "$bin" ]] && try_pinned "$bin"; then okl_layer=2; return 0; fi
  fi
  if [[ "$from" -le 3 ]] && command -v okl >/dev/null 2>&1; then OKL=(okl); okl_layer=3; return 0; fi
  if [[ "$from" -le 4 ]] && python3 -c "import okl" >/dev/null 2>&1; then OKL=(python3 -m okl); okl_layer=4; return 0; fi
  return 1
}
# One key per command, so a file reached through two layers (pinned, and on PATH) counts once.
cmd_key() {
  if [[ "${#OKL[@]}" -eq 1 ]]; then command -v "${OKL[0]}" 2>/dev/null || printf '%s' "${OKL[0]}"
  else printf '%s' "${OKL[*]}"; fi
}
# Resolve the next layer whose command has not already failed this read.
failed_cmds="|"
next_layer() {
  while resolve_okl $((okl_layer + 1)); do
    case "$failed_cmds" in *"|$(cmd_key)|"*) ;; *) return 0 ;; esac
  done
  return 1
}

# One line of context when okl cannot answer: never a silence the agent reads as "no rules".
not_briefed() {
  python3 -c '
import json, sys
said = (f"OKL NOT BRIEFED for {sys.argv[1]}: {sys.argv[2]}. Lessons may govern this file that you "
        "cannot see; check before relying on what you read.")
print(json.dumps({"additionalContext": said,
                  "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": said}}))' "$file" "$1"
}

if ! resolve_okl; then
  not_briefed "okl could not be found (not as OKL_BIN, a pin in .okl/config.json, on PATH, or as python3 -m okl)"
  exit 0
fi

errf=$(mktemp 2>/dev/null || echo "")
run_check() {
  local started=$SECONDS
  out=$("${OKL[@]}" check --path "$file" --format hook --hook-event PostToolUse \
        ${session_id:+--session "$session_id"} 2>"${errf:-/dev/null}")
  rc=$?
  run_s=$((SECONDS - started))
}
run_check
# A command that resolved but could not start (a pinned okl whose interpreter is gone exits
# 126 or 127) resumes at the next layer rather than lose the briefing (#152). Only a QUICK
# failure falls through, as in the prompt hook: a launcher that ran and exited 127 would run
# again at each layer. A command that already failed is never run again.
while { [[ "$rc" -eq 126 ]] || [[ "$rc" -eq 127 ]]; } && [[ "$run_s" -lt 2 ]]; do
  failed_cmds="${failed_cmds}$(cmd_key)|"
  next_layer || break
  run_check
done
if [[ "$rc" -eq 0 ]]; then
  printf '%s' "$out"
else
  why=$( { [[ -n "$errf" ]] && tail -n 1 "$errf"; } 2>/dev/null)
  not_briefed "okl exited $rc${why:+: $why}"
fi
[[ -n "$errf" ]] && rm -f "$errf"
exit 0
