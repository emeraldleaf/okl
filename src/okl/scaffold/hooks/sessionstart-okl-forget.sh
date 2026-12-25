#!/usr/bin/env bash
# okl-fingerprint: sha256:0de195012d14a9f8ec44740e84c2ec87ffb6fb0a0e1ec65cb11fa7a8a6dc3c79
# SessionStart hook, after a compaction or /clear: forget which lessons the read hook briefed (#577).
#
# The read hook briefs each lesson once a session (#94) and remembers the ones it showed in full,
# so that a lesson the agent has read does not fill its context again on every read of the file.
# A compaction replaces their text in the agent's context with a summary, and the memory still
# counted them read: from then on a read of the file a lesson governs briefed nothing about it, for
# the rest of the session. This hook runs `okl check --forget --session <id>` when the session
# starts again after a compaction or /clear, so the next read briefs those lessons in full. It
# never blocks the session; when okl cannot forget, it says so in one line of context.
set -uo pipefail

# Anchor to the project, as the other hooks do: from a directory a `cd` drifted to, okl finds
# no config. Claude Code sets CLAUDE_PROJECT_DIR for every hook; without it, stay where we are.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  cd "$CLAUDE_PROJECT_DIR" 2>/dev/null || exit 0
fi

# Switched off with the read hook it serves: OKL_DISABLED_HOOKS=read.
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

# Without python3 the read hook cannot tell which session read a file, so it remembers nothing,
# and there is nothing to forget.
command -v python3 >/dev/null 2>&1 || exit 0

# Which session, and what started it again. With no session id the read hook kept no memory.
payload=$(cat 2>/dev/null || true)
parsed=$(printf '%s' "$payload" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
print(d.get("session_id", ""))
print(d.get("source", ""))
' 2>/dev/null) || parsed=""
session_id=$(printf '%s\n' "$parsed" | sed -n 1p)
source_=$(printf '%s\n' "$parsed" | sed -n 2p)
[[ -n "$session_id" ]] || exit 0
# Only after a compaction or /clear. Claude Code runs this hook only then (its matcher), but GitHub
# Copilot CLI runs it at every session start, source "new", whatever the matcher says: when okl could
# not run there, the agent was told its context had been compacted (#583).
[[ "$source_" =~ compact|clear ]] || exit 0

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

# One line of context when okl cannot forget: the lessons the read hook showed before the
# compaction would then not be briefed by file again, and the agent should know to ask.
not_forgotten() {
  python3 -c '
import json, sys
what = "cleared" if sys.argv[1] == "clear" else "compacted"
said = (f"OKL: the context was {what}, and okl could not forget which lessons the read hook briefed "
        f"before it ({sys.argv[2]}). Reading a file will not brief those lessons again this session: "
        "run `okl check --path <file>` before you edit a file, to see the lessons that govern it.")
# In both keys: Claude Code reads the nested one, GitHub Copilot CLI only the top-level one (#583).
print(json.dumps({"additionalContext": said,
                  "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": said}}))' "$source_" "$1"
}

if ! resolve_okl; then
  not_forgotten "okl could not be found (not as OKL_BIN, a pin in .okl/config.json, on PATH, or as python3 -m okl)"
  exit 0
fi

errf=$(mktemp 2>/dev/null || echo "")
run_forget() {
  local started=$SECONDS
  "${OKL[@]}" check --forget --session "$session_id" >/dev/null 2>"${errf:-/dev/null}"
  rc=$?
  run_s=$((SECONDS - started))
}
run_forget
# A command that resolved but could not start (exit 126 or 127, quickly) resumes at the next
# layer, as in the read hook (#152); a command that already failed is never run again.
while { [[ "$rc" -eq 126 ]] || [[ "$rc" -eq 127 ]]; } && [[ "$run_s" -lt 2 ]]; do
  failed_cmds="${failed_cmds}$(cmd_key)|"
  next_layer || break
  run_forget
done
if [[ "$rc" -ne 0 ]]; then
  why=$( { [[ -n "$errf" ]] && tail -n 1 "$errf"; } 2>/dev/null)
  # An okl older than this hook has no --forget, and argparse then names the flags it does have:
  # in okl's own repo, the 0.22.0 release under this hook said only that one of --task --path
  # --change --plan is required, which told the agent nothing. The help is read into a variable,
  # not piped to grep -q, because pipefail would count okl's SIGPIPE as a missing flag.
  if [[ "$rc" -eq 2 ]]; then
    help=$("${OKL[@]}" check --help 2>/dev/null)
    [[ "$help" == *--forget* ]] || why="this okl is older than its hooks and has no \`okl check --forget\`; upgrade okl"
  fi
  not_forgotten "okl exited $rc${why:+: $why}"
fi
[[ -n "$errf" ]] && rm -f "$errf"
exit 0
