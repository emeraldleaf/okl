#!/usr/bin/env bash
# okl-fingerprint: sha256:796b397553ce8ab6765314a813d81661f2e9f9eb98cfad6bce47cc19962a7344
# PostToolUse hook on Edit|Write|MultiEdit|NotebookEdit — after the agent edits a file in the
# repository, run every lesson check the person approved, those of the lessons governing the file
# first, and hand any failure back beside the edit (#435, #450).
#
# A lesson can carry the command that proves it, but nothing ran it while the agent worked: the
# gates only notice that a governed file changed. A lesson handed over on its own changed the
# code where the same lesson in a list mostly did not (REPORT §4ax), and a failing check is not a
# list item. This hook asks `okl on-edit run <file>`, which runs only checks approved with
# `okl on-edit add` (each command shown and confirmed, and pinned by its hash), each with its own
# short timeout, inside the 60-second timeout okl registers this hook with. A pass says nothing.
# It never blocks and never stamps a lesson verified. With no check approved it returns before
# starting okl, so an edit costs one small read of the config.
set -uo pipefail

# Anchor to the project, as the other hooks do: from a directory a `cd` drifted to, okl finds
# no config. Claude Code sets CLAUDE_PROJECT_DIR for every hook; without it, stay where we are.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || exit 0
fi

# Switched off by name: OKL_DISABLED_HOOKS=edit (or briefing,encode,read,edit).
case ",${OKL_DISABLED_HOOKS:-}," in *,edit,*) exit 0 ;; esac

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

# The approvals live in .okl/config.json: no config, nothing approved, nothing to run. The plugin's
# hooks run in every repo the user opens, and most were never set up with `okl init`.
config=$(okl_config) || exit 0
# Closed to this user, or in a folder that is: whether checks are approved here cannot be told, and the
# grep below took that for none. Said in a fixed text, so nothing needs escaping.
if [[ ! -r "$config" ]]; then
  said="OKL CHECKS NOT RUN: this repository's .okl/config.json cannot be read, so the edit hook could not tell whether lesson checks are approved here. None ran on this edit; run okl on-edit to see why it cannot be read."
  printf '{"additionalContext": "%s", "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "%s"}}\n' "$said" "$said"
  exit 0
fi
grep -q '"on_edit"' "$config" 2>/dev/null || exit 0

# python3 reads the payload below. Checks were approved here, so a silence would read as "they
# passed": say they did not run instead, in JSON built without python (a fixed text).
if ! command -v python3 >/dev/null 2>&1; then
  said="OKL CHECKS NOT RUN: python3 is not on PATH, so the edit hook could not tell which file was edited. Lesson checks approved in this repository did not run on this edit; run them before relying on it."
  printf '{"additionalContext": "%s", "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "%s"}}\n' "$said" "$said"
  exit 0
fi

# The edit: which file. Edit, Write and MultiEdit name file_path; NotebookEdit names
# notebook_path; GitHub Copilot CLI, which runs this hook from .claude/settings.json, names the
# file `path`, as in the Read it sends (#583). Anything unreadable is no file, and no check.
payload=$(cat 2>/dev/null || true)
file=$(printf '%s' "$payload" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
t = d.get("tool_input") or {}
print(t.get("file_path") or t.get("notebook_path") or t.get("path") or "")
' 2>/dev/null) || file=""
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
  if [[ "$from" -le 2 ]]; then
    local bin
    bin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("okl_bin") or "")' \
          "$config" 2>/dev/null || true)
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
# Resolve the next layer whose command has not already failed this edit.
failed_cmds="|"
next_layer() {
  while resolve_okl $((okl_layer + 1)); do
    case "$failed_cmds" in *"|$(cmd_key)|"*) ;; *) return 0 ;; esac
  done
  return 1
}

# One line of context when okl cannot answer: never a silence the agent reads as "they passed".
not_run() {
  python3 -c '
import json, sys
said = (f"OKL CHECKS NOT RUN for {sys.argv[1]}: {sys.argv[2]}. Lesson checks approved in this "
        "repository did not run after this edit; run them before relying on it.")
print(json.dumps({"additionalContext": said,
                  "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": said}}))' "$file" "$1"
}

if ! resolve_okl; then
  not_run "okl could not be found (not as OKL_BIN, a pin in .okl/config.json, on PATH, or as python3 -m okl)"
  exit 0
fi

errf=$(mktemp 2>/dev/null || echo "")
run_checks() {
  local started=$SECONDS
  out=$("${OKL[@]}" on-edit run --format hook -- "$file" 2>"${errf:-/dev/null}")
  rc=$?
  run_s=$((SECONDS - started))
}
run_checks
# A command that resolved but could not start (a pinned okl whose interpreter is gone exits
# 126 or 127) resumes at the next layer, as in the read hook. Only a QUICK failure falls
# through: a launcher that ran its checks and then exited 127 would run them again.
while { [[ "$rc" -eq 126 ]] || [[ "$rc" -eq 127 ]]; } && [[ "$run_s" -lt 2 ]]; do
  failed_cmds="${failed_cmds}$(cmd_key)|"
  next_layer || break
  run_checks
done
# What okl printed goes to the agent whatever its exit: the JSON names a failing check (exit 1)
# or a check it could not judge (exit 2). Exit 0 with nothing printed is every check passing, or
# the file lying outside the repository. Any other silence is okl failing: a crash exits 1 with nothing on
# stdout, and passing that on as silence read as "the checks passed" (review of #441).
if [[ -n "$out" ]]; then
  printf '%s' "$out"
elif [[ "$rc" -ne 0 ]]; then
  why=$( { [[ -n "$errf" ]] && tail -n 1 "$errf"; } 2>/dev/null)
  not_run "okl exited $rc${why:+: $why}"
fi
[[ -n "$errf" ]] && rm -f "$errf"
exit 0
