#!/usr/bin/env bash
# okl-fingerprint: sha256:6f22cb0ce5382571f44e505014838f3a00c84dcd7b1637a8a19a83cdb26c156b
# UserPromptSubmit hook — inject the org's relevant lessons into the model's context
# BEFORE it starts the task. This event is the only correct one for delivery: its stdout
# (exit 0) is added to Claude's context, and its stdin carries the actual prompt text, so
# the briefing is retrieved for the task the user really asked for.
#
# (The earlier PreToolUse version fired on every edit and printed the briefing to a channel
# the model never sees — PreToolUse exit-0 stdout goes to the transcript only. Discovered by
# an end-to-end test: hook fired, briefing correct, defect reproduced anyway.)
#
# FAILS CLOSED: if the knowledge layer is unreachable, the prompt is blocked rather than
# letting the agent proceed blind. A check that reports "clean" while broken is worse than
# no check.
#
# GitHub Copilot CLI runs this hook too, from .claude/settings.json, and reads only part of
# what Claude Code does (#583, evals/results/e2e-20261212-copilot-cli/): so the briefing comes
# in both agents' shapes, a block is JSON rather than exit 2, and the end-of-session question
# Copilot sends back as a prompt is not briefed.
set -uo pipefail
hook_t0=$SECONDS

json_str() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
# okl's reason goes into a JSON string and a one-line message: drop control characters
# (a colour code, a carriage return) and fold newlines into spaces.
one_line() { tr '\n' ' ' | tr -d '\000-\037\177'; }

# Block this prompt and say why: `{"decision": "block", "reason": ...}` on exit 0. Copilot CLI
# 1.0.125 obeyed it in a live run (evals/results/e2e-20261213-copilot-cli-583/); Claude Code's hook
# docs say it obeys it too, which was not run. Copilot CLI took the exit 2 this hook used to block
# with as a warning, and sent the prompt on unbriefed. The reason is shown to the person, never put in the
# model's context, and goes to stderr too, for a run by hand. python3 builds the JSON with its
# lines kept; without it the shell does, on one line. Only one object is printed, or neither agent
# could read it, and an output Claude Code cannot read lets the prompt through.
block_with() {
  local reason="$1" out
  printf '%s\n' "$reason" >&2
  out=$(OKL_REASON="$reason" python3 -c '
import json, os
print(json.dumps({"decision": "block", "reason": os.environ["OKL_REASON"]}))' 2>/dev/null) || out=""
  [[ -n "$out" ]] || out="{\"decision\": \"block\", \"reason\": \"$(json_str "$(printf '%s' "$reason" | one_line)")\"}"
  printf '%s\n' "$out"
  exit 0
}

# Anchor to the project. A hook runs in the session's CURRENT directory, and a `cd` in any
# command moves it; from outside the project, okl finds no config and the hook blocked
# every prompt as "unreachable" until the session was restarted. Claude Code sets
# CLAUDE_PROJECT_DIR for every hook, and Copilot CLI sets it to the repository's root; without
# it, stay where we are.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  if ! cd "$CLAUDE_PROJECT_DIR" 2>/dev/null; then
    # Continuing from the drifted directory is the failure this block exists to prevent.
    block_with "OKL CHECK DID NOT RUN — cannot enter the project directory $CLAUDE_PROJECT_DIR, so
a briefing from here would read the wrong configuration. Blocking this prompt."
  fi
fi

# Switched off by name: OKL_DISABLED_HOOKS=briefing,encode. For running beside tools whose
# hooks already cover the same moment, or for debugging. Turning off the pre-task briefing is a choice
# the operator makes explicitly, never a fallback the hook takes on its own.
case ",${OKL_DISABLED_HOOKS:-}," in *,briefing,*) exit 0 ;; esac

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

# Not enrolled: step aside. okl's Claude Code plugin is installed per user, so these hooks
# run in EVERY repo the user opens, and most were never set up with `okl init`. There the
# pre-task hook blocked every prompt as "OKL NOT CONFIGURED" and the Stop hook asked
# "what did we learn?" of repos with no store to record into (found by a docs audit,
# 2026-09-29, before any user hit it). Only when Claude Code names the project: with no
# CLAUDE_PROJECT_DIR the hook cannot tell an unenrolled repo from a session that drifted
# out of an enrolled one, and fail-closed still wins there.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -z "${OKL_SERVICE_URL:-}${OKL_DATABASE_URL:-}" ]]; then
  okl_config >/dev/null || exit 0
fi

# The event (stdin JSON), read once, here.
payload=$(cat 2>/dev/null || true)

# okl's own end-of-session question, come back as a prompt. Copilot CLI hands a Stop hook's block
# reason to the agent as the next prompt, and this hook then briefed the agent on okl's own words
# (#583). The Stop hook leaves an empty marker named by the session and a sha256 of the folder it ran
# in and the question; a prompt in that session and folder whose text hashes the same takes the
# marker and goes through unbriefed, once. Anything else, a prompt that quotes the question or the
# same question in another checkout included, is briefed as before.
own_question() {
  printf '%s' "$payload" | python3 -c '
import hashlib, json, os, re, sys
try:
    d = json.load(sys.stdin)
    sid, text = str(d.get("session_id") or ""), str(d.get("prompt") or "").strip()
    # The id is part of a file name in a folder others may share, and this unlinks it: only a plain
    # name, so no path can reach outside the folder.
    if not text or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
        sys.exit(1)
    # The recipe of stop-okl-encode.sh exactly, ends stripped on both sides.
    digest = hashlib.sha256(os.fsencode(os.getcwd()) + b"\0" + text.encode("utf-8")).hexdigest()[:32]
    os.unlink(os.path.join(sys.argv[1], "okl-encode-reminder-%s-%s" % (sid, digest)))
except Exception:
    sys.exit(1)
' "${TMPDIR:-/tmp}" 2>/dev/null
}
own_question && exit 0

# Resolve how to invoke okl (env → pinned config → PATH → python3 -m okl); hooks run in
# whatever environment the harness spawns, which often lacks the venv/pipx bin dir.
# A layer is used only if its command can actually run. A pinned path goes stale when the
# venv that held it is recreated; running it anyway produced the shell's own "No such file
# or directory" in this hook's stderr, and Claude Code reads that phrase as "the hook script
# is missing" and downgrades a blocking exit 2 to a warning -- the prompt went through with
# no briefing (seen 2026-09-27 on a marketplace install). So: skip what cannot run, and
# never relay that phrase. (The hooks block with JSON on exit 0 since #583; the phrase is kept out
# all the same.)
# OKL is an array, so a path with spaces in it stays one word. The old form found the
# command with "${1%% *}" and ran it unquoted, which cut a pinned path at its first space:
# the prompt hook then blocked every prompt on an okl that existed (#140). As in the
# pre-push hook, a pinned value is a path, or a python path followed by " -m okl" (what
# okl init writes), and the python form counts only if that python can still import okl:
# a venv whose okl was uninstalled keeps its python. Anything else is one path, so a
# launcher with arguments (uv run okl) belongs in a script that OKL_BIN points at.
try_pinned() {
  case "$1" in
    *" -m okl") command -v "${1% -m okl}" >/dev/null 2>&1 \
                  && "${1% -m okl}" -c "import okl" >/dev/null 2>&1 && OKL=("${1% -m okl}" -m okl) ;;
    *) command -v "$1" >/dev/null 2>&1 && OKL=("$1") ;;
  esac
}
# Sets OKL, okl_layer and resolve_note in the calling shell (not via $(...): a subshell
# would drop them). The layers, in order: 1 OKL_BIN, 2 the okl_bin pinned in
# .okl/config.json, 3 okl on PATH, 4 python3 -m okl. $1 is the first layer to try, so a
# command that resolved but then could not start can resume at the next one (#152).
resolve_note=""
OKL=()
okl_layer=0
resolve_okl() {
  local from="${1:-1}"
  if [[ "$from" -le 1 ]] && [[ -n "${OKL_BIN:-}" ]]; then
    if try_pinned "$OKL_BIN"; then okl_layer=1; return 0; fi
    resolve_note="OKL_BIN=$OKL_BIN cannot be run (it takes a path to okl, or \"<python> -m okl\" with a python that can import okl); "
  fi
  local cfg
  if [[ "$from" -le 2 ]] && cfg=$(okl_config); then
    local bin
    bin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("okl_bin") or "")' \
          "$cfg" 2>/dev/null || true)
    if [[ -n "$bin" ]]; then
      if try_pinned "$bin"; then okl_layer=2; return 0; fi
      resolve_note="${resolve_note}the okl_bin pinned in $cfg ($bin) cannot be run -- re-run okl init to re-pin; "
    fi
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
# Resolve the next layer whose command has not already failed this prompt.
failed_cmds="|"
next_layer() {
  while resolve_okl $((okl_layer + 1)); do
    case "$failed_cmds" in *"|$(cmd_key)|"*) ;; *) return 0 ;; esac
  done
  return 1
}
# What to fix when the command a layer gave could not start.
layer_fix() {
  case "$1" in
    1) echo "fix or unset OKL_BIN" ;;
    2) echo "re-run okl init from a shell where okl works, to re-pin" ;;
    *) echo "reinstall okl" ;;
  esac
}

# The prompt went through without a briefing because the operator set OKL_OFFLINE=1. Say
# so where it counts: the agent's context, and one line the person can see. stderr on an
# exit 0 reaches neither, so the agent started the task as if a check had found nothing
# (okl review R21). The JSON is the shape `okl check --format hook` prints, the context in both
# agents' keys; if python3 cannot build it, the shell does.
offline_pass() {
  local why="$1"
  pass_with "OKL NOT BRIEFED — okl's check did not run for this prompt, and OKL_OFFLINE=1 let it through ($why). Lessons, gates and past defects for this task may exist that you cannot see: no briefing is not a clean check. Say so before relying on the absence of a rule, and run \`okl check --task \"...\"\` once okl works." \
    "okl: not briefed (OKL_OFFLINE=1). $why"
}
# Let the prompt through with `context` for the agent and `line` for the person, exit 0.
pass_with() {
  local context="$1" line="$2"
  echo "$line" >&2
  # The person's line is cut short; the agent gets the whole reason.
  if ! OKL_CONTEXT="$context" OKL_LINE="$line" python3 -c '
import json, os
line = os.environ["OKL_LINE"]
print(json.dumps({
    "systemMessage": line if len(line) <= 300 else line[:297] + "...",
    "additionalContext": os.environ["OKL_CONTEXT"],
    "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                           "additionalContext": os.environ["OKL_CONTEXT"]}}))
' 2>/dev/null; then
    # No python3: escape in the shell. Both texts are control-free here (see one_line).
    printf '{"systemMessage": "%s", "additionalContext": "%s", "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "%s"}}\n' \
      "$(json_str "$(printf '%s' "$line" | cut -c1-300)")" "$(json_str "$context")" "$(json_str "$context")"
  fi
  exit 0
}
# Everything this hook relays passes through here: a path or okl's own words can carry the
# phrases Claude Code reads as "hook script missing" (see resolve_okl).
scrub() { sed -e 's/No such file or directory/a file is missing/g' -e 's/command not found/command is absent/g'; }

if ! resolve_okl; then
  [[ "${OKL_OFFLINE:-0}" = "1" ]] && offline_pass "okl could not be found: $(printf '%s' "${resolve_note:-not as OKL_BIN, a pin in .okl/config.json, on PATH, or as python3 -m okl}" | scrub | one_line)"
  reason="okl could not be resolved — blocking (a check that can't run must not pass as clean)."
  [[ -n "$resolve_note" ]] && reason+=$'\n'"  $(printf '%s' "$resolve_note" | scrub)"
  block_with "$reason
Install it: pip install observed-knowledge-ledger. Do not 'pip install okl' — PyPI refuses that
name as confusable, so it fails and looks like the tool does not exist.
Or set OKL_BIN, or re-run 'okl init' from a shell where okl works (that pins okl_bin
into .okl/config.json). OKL_OFFLINE=1 proceeds without the layer."
fi

# The task is the prompt itself (stdin JSON: {"prompt": "..."}); OKL_TASK overrides;
# last-commit-message is only the fallback of last resort, for a run with no prompt event
# at all. The first line printed says which: "event" when Claude Code sent a prompt.
# The whole prompt goes to okl in a private file (`okl check --task-file`): one argument cannot
# carry a long one, and the first 2,000 characters were all the search read (the 2026-12-09
# sweep of silent drops). Those 2,000 are kept for an okl older than --task-file.
taskf=""
[[ -z "${OKL_TASK:-}" ]] && { taskf=$(mktemp 2>/dev/null) || taskf=""; }
[[ -n "$taskf" ]] && trap 'rm -f "$taskf"' EXIT
parsed=$(printf '%s' "$payload" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = None
event = isinstance(d, dict) and ("prompt" in d or d.get("hook_event_name") == "UserPromptSubmit")
text = str(d.get("prompt") or "").strip() if event else ""
# The file is written apart from the prompt read: a write that failed ended this script before it
# printed the prompt, and the hook briefed the last commit subject instead (the sweep before 0.23.0,
# #584). "written" is said only for a file that holds the whole prompt.
written = False
if event and len(sys.argv) > 1 and sys.argv[1]:
    try:
        with open(sys.argv[1], "w", encoding="utf-8", errors="replace") as f:
            f.write(text)
        written = True
    except (OSError, ValueError):
        pass
print(("event\t%d\t%s" % (len(text), "written" if written else "unwritten")) if event else "none")
print(text[:2000])
' "$taskf" 2>/dev/null || true)
prompt=$(printf '%s\n' "$parsed" | sed -n '2,$p')
# The whole prompt's length, so an okl older than --task-file can say its search read only the
# first 2,000 characters: the cut was silent, and a lesson named later was missed with nothing to show it.
first_line=$(printf '%s\n' "$parsed" | sed -n 1p)
prompt_chars=""
if [[ -z "${OKL_TASK:-}" && "$first_line" == event$'\t'* ]]; then
  prompt_chars="${first_line#event$'\t'}"
  prompt_chars="${prompt_chars%%$'\t'*}"
fi
[[ "$prompt_chars" =~ ^[0-9]+$ ]] || prompt_chars=""
# A prompt with no text (an image or a file alone) names no task. It was briefed on the last
# commit's subject instead, twelve lessons about unrelated work. okl is not asked: an okl
# before 0.8.6 answers an empty task with every lesson it has.
if [[ -z "${OKL_TASK:-}" ]] && [[ -z "$prompt" ]] && [[ "$first_line" == event* ]]; then
  pass_with "OKL: nothing briefed. This prompt has no text (an image or a file alone), so it names no task to brief on. If the work has a subject, run \`okl check --task \"...\"\` before relying on the absence of a rule." \
    "okl: nothing to brief on (the prompt has no text)"
fi
# With no prompt to read, the task is this repository's last commit. Started from another one's git hook,
# GIT_DIR and its like name that one, and its commit was the task (#651): cleared as the Stop hook does,
# and in this function's own subshell.
last_subject() {
  local d v
  d=$(pwd -P 2>/dev/null) || d="$PWD"   # the real path: no .git is above a symlink into the repo
  while [[ "$d" != "/" && ! -e "$d/.git" ]]; do d=$(dirname "$d"); done
  if [[ -e "$d/.git" ]]; then
    while IFS= read -r v; do unset "$v"; done < <(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG')
  fi
  git log -1 --pretty=%s 2>/dev/null
}
TASK="${OKL_TASK:-${prompt:-$(last_subject || echo 'general work')}}"
task_args=(--task "$TASK")
[[ -n "$prompt" && -n "$taskf" && "$first_line" == *$'\t'written ]] && task_args=(--task-file "$taskf")

# "${OKL[@]}": a spaced path stays whole and "python3 -m okl" stays three words (#140).
# okl's stderr is kept: it says WHY a check did not run (unreachable, refused, not
# configured), and discarding it turned every refusal into a misreported outage.
# No guessable fallback path: a fixed name under /tmp could be pre-planted as a symlink by
# another local user. Without a private temp file the reason is lost, not the check.
errf=$(mktemp 2>/dev/null) || errf=""
# Without it, an okl older than --task-file could not be told from a refusal: brief on the first
# 2,000 characters, as before --task-file, rather than block a prompt that okl could brief.
[[ -z "$errf" ]] && task_args=(--task "$TASK")
# --format hook: the briefing for the model's context plus one line the person can see,
# as the JSON Claude Code reads from a UserPromptSubmit hook. Without that line nobody
# could tell okl helping from okl doing nothing.
fmt=hook
# A smaller briefing, for a model with a small context window: a full one is roughly 1,600
# tokens on every prompt. OKL_BRIEFING_LIMIT caps how many lessons it draws on (okl's
# default is 12); OKL_BRIEFING_COMPACT=1 sends only the action list. Anything that is not a
# whole number from 1 to 9999 is ignored, so only digits and fixed flags ever reach okl.
size_args=""
case "${OKL_BRIEFING_LIMIT:-}" in
  ''|*[!0-9]*) ;;
  # Digits only here. With the leading zeros gone, above zero means something is left, and at
  # most four digits: a larger limit is beyond any store, and past SQLite's integer range okl
  # cannot run the query, so the prompt would be blocked (review of quartzose#23). Patterns,
  # not -gt: inside [[ ]] -gt reads its operands as arithmetic, where a leading 0 means octal.
  *) n="$OKL_BRIEFING_LIMIT"; while [[ "$n" == 0* ]]; do n="${n#0}"; done
     [[ -n "$n" ]] && [[ "${#n}" -le 4 ]] && size_args="--limit $OKL_BRIEFING_LIMIT" ;;
esac
[[ "${OKL_BRIEFING_COMPACT:-0}" = "1" ]] && size_args="$size_args --compact"
check_once() {
  [[ -n "$errf" ]] && : > "$errf"   # keep only the last attempt's reason
  # $size_args unquoted on purpose: empty, or validated digits and fixed flags only.
  # OKL_HOOK_SPENT_S: what failed tries have used of this hook's time, which okl takes from git's share.
  # Two quick failures, a slow shared service and a slow git together ran past Claude Code's limit (#635).
  out=$(OKL_PROMPT_CHARS="$prompt_chars" OKL_HOOK_SPENT_S=$((SECONDS - hook_t0)) "${OKL[@]}" check "${task_args[@]}" --format "$fmt" $size_args 2>"${errf:-/dev/null}")
  rc=$?   # read here: after an if-block, $? is the if's own status, not okl's
}
# Retried briefly before blocking. A repo that rebuilds its gitignored store from committed
# lessons deletes and recreates the SQLite file in about a second, and a prompt landing in
# that window was refused for a fault that had already healed; the fix lived in one repo's
# hand-edited copy of this hook until it was brought back here. Three tries over ~1s still
# fails closed. A binary that cannot start (126/127) will not heal in a second: no retry.
# Nor does a try that failed slowly: that is a shared service stalled or out of reach, not
# a store being rebuilt, and each such try can take okl's whole timeout once per address
# the host resolves to. Three of them ran this hook past Claude Code's 30 s limit on a
# UserPromptSubmit hook, which then lets the prompt through unbriefed (okl review R10).
run_check() {
  local attempt started t0=$SECONDS
  for attempt in 1 2 3; do
    started=$SECONDS
    check_once
    if [[ "$rc" -eq 2 ]] && [[ "${task_args[0]}" = --task-file ]] && [[ -n "$errf" ]] \
        && grep -qE -- "--task-file|one of the arguments|required: --task" "$errf" 2>/dev/null; then
      # An okl older than --task-file refuses it ("unrecognized arguments: --task-file", or, before
      # 0.14, where --task stood alone, "the following arguments are required: --task"): brief on
      # the first 2,000 characters, as before, and let it say so (OKL_PROMPT_CHARS), rather than
      # block the prompt.
      task_args=(--task "$TASK")
      check_once
    fi
    if [[ "$rc" -eq 2 ]] && [[ "$fmt" = hook ]] && [[ -n "$errf" ]] && grep -q "invalid choice" "$errf" 2>/dev/null; then
      # An okl older than this hook has no --format hook. The plugin updates from main and the
      # CLI only when upgraded, so the two can differ: brief the old way rather than block.
      fmt=agent
      check_once
    fi
    if [[ "$rc" -eq 2 ]] && [[ -n "$size_args" ]] && [[ -n "$errf" ]] && grep -q "unrecognized arguments" "$errf" 2>/dev/null; then
      # An okl older than OKL_BRIEFING_COMPACT: brief in full rather than block the prompt.
      size_args=""
      check_once
    fi
    [[ "$rc" -eq 0 ]] && break
    case "$rc" in 126|127) break ;; esac
    [[ $((SECONDS - started)) -ge 3 ]] && break
    [[ "$attempt" -lt 3 ]] && sleep 0.5
  done
  run_s=$((SECONDS - t0))
}
ran="${OKL[*]}"; ran_layer=$okl_layer
run_check
# A command that resolved but could not start: resume at the next layer rather than block.
# A venv okl whose python was removed (a Homebrew upgrade) still exists and is executable,
# so the pin passed resolution and the prompt was blocked on its exit 126, even with a
# working okl on PATH (#152). Checking each pin up front would cost every user a process
# on every prompt; this costs one only when the pin has already failed. Only a QUICK
# failure falls through: an exec failure takes milliseconds, while a launcher that ran
# (a `docker run` whose image lacks okl also exits 127) would be run again at each layer
# and could take the hook past Claude Code's 30 s limit, which lets the prompt through
# unbriefed (review of R21). A command that already failed is never run again.
while { [[ "$rc" -eq 126 ]] || [[ "$rc" -eq 127 ]]; } && [[ "$run_s" -lt 2 ]]; do
  failed_cmds="${failed_cmds}$(cmd_key)|"
  next_layer || break
  resolve_note="${resolve_note}$ran could not start (exit $rc) -- $(layer_fix "$ran_layer"); "
  ran="${OKL[*]}"; ran_layer=$okl_layer
  run_check
done
if [[ "$rc" -eq 0 ]]; then
  [[ -n "$errf" ]] && rm -f "$errf"
  # A layer was passed over: tell the person, or the broken pin stays unseen and every
  # prompt pays a failed start. Into the line they see when okl printed the hook's JSON
  # (never into the agent's context), and on stderr either way.
  if [[ -n "$resolve_note" ]]; then
    note="okl: $(printf '%s' "$resolve_note" | scrub | one_line)briefed by $ran instead."
    printf '%s\n' "$note" >&2
    merged=$(OKL_OUT="$out" OKL_NOTE="$note" python3 -c '
import json, os
d = json.loads(os.environ["OKL_OUT"])
d["systemMessage"] = "\n".join(m for m in (d.get("systemMessage"), os.environ["OKL_NOTE"]) if m)
print(json.dumps(d))
' 2>/dev/null) && out=$merged
  fi
  printf '%s\n' "$out"      # stdout → the model's context
  exit 0
fi
# Nothing left to fall back on: name the command that could not start and its fix.
case "$rc" in
  126|127) resolve_note="${resolve_note}$ran could not start (exit $rc) -- $(layer_fix "$ran_layer"); " ;;
esac
# Say HOW it failed. Seen live: a block reading only "exited non-zero without a reason",
# with nothing recorded that could explain it afterwards.
case "$rc" in
  126|127) meaning="okl could not be started (absent or not executable)" ;;
  2) meaning="okl refused (its contract: 2 = did not run)" ;;
  1) meaning="okl reported an error" ;;
  *) if [[ "$rc" -gt 128 ]]; then meaning="okl was killed by signal $((rc - 128)) (e.g. the machine slept, or a timeout)"
     else meaning="okl failed"; fi ;;
esac
if [[ -z "$errf" ]]; then
  why="(okl's error output was not captured: no private temp file could be made)"
else
  # A failed read is not silence: only an empty file that read back cleanly is "nothing".
  # The relayed text must not carry the shell's ENOENT phrasing (see resolve_okl).
  if why=$(head -c 1500 "$errf" 2>/dev/null | tr -d '\000-\010\013-\037\177' | scrub); then
    [[ -n "$why" ]] || why="(okl printed nothing)"
  else
    why="(okl's error output was captured but could not be read back)"
  fi
  rm -f "$errf"
fi

if [[ "${OKL_OFFLINE:-0}" = "1" ]]; then
  offline_pass "exit $rc: $meaning. $(printf '%s' "$resolve_note" | scrub | one_line)okl said: $(printf '%s' "$why" | one_line)"
fi
reason="OKL CHECK DID NOT RUN — blocking this prompt. A check that reports 'clean' while broken is worse than no check.
exit $rc: $meaning."
[[ -n "$resolve_note" ]] && reason+=$'\n'"$(printf 'resolver: %s' "$resolve_note" | scrub)"
block_with "$reason
okl said: $why
Ran from: $PWD. Fix the cause above, or start the session with OKL_OFFLINE=1 to proceed without the layer."
