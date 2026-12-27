#!/usr/bin/env bash
# okl-fingerprint: sha256:ccc8a0beee39a88a2ce051202bad6e93815c05f844a0795917499ded15d884a9
# Stop hook — the write-side mechanical catch for the encoding loop.
#
# The read side (okl check) is enforced by the UserPromptSubmit hook; nothing enforced the WRITE
# side, so a session could end without recording what it learned ("a merged fix without the
# rule is a half-finished job"). This hook asks the question at the ship moment: if the session
# changed the working tree, block the first stop with a prompt to either `okl record` the lesson or
# state that there is none. It asks again, in short, at a stop with work done since it last asked, or where
# the review it asked for could not run and now can (#391), and never loops (stop_hook_active guard). At every later stop it also logs what the
# session's review after writing did (`okl recap --log-review`, #464), silently.
#
# It blocks with `{"decision": "block", "reason": ...}` on exit 0, which Claude Code and GitHub
# Copilot CLI both obey. Copilot CLI runs this hook from .claude/settings.json too, and took the
# exit 2 it used to block with as a warning: the agent stopped and the question went unasked
# (#583, evals/results/e2e-20261212-copilot-cli/).
set -uo pipefail

# The JSON the shell builds when python3 is missing: json_str escapes only a backslash and a quote,
# so one_line goes first, dropping every control character and folding newlines into spaces.
json_str() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
one_line() { tr '\n' ' ' | tr -d '\000-\037\177'; }

# Anchor to the project. A hook runs in the session's CURRENT directory, and a `cd` in any
# command moves it; from outside the project, okl finds no config and the hook blocked
# every prompt as "unreachable" until the session was restarted. Claude Code sets
# CLAUDE_PROJECT_DIR for every hook; without it, stay where we are.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  if ! cd "$CLAUDE_PROJECT_DIR" 2>/dev/null; then
    # Continuing from the drifted directory is the failure this block exists to prevent.
    echo "okl encode reminder skipped — cannot enter the project directory $CLAUDE_PROJECT_DIR." >&2
    exit 0   # a reminder: never block ending the session over it
  fi
fi

# Switched off by name: OKL_DISABLED_HOOKS=briefing,encode. For running beside tools whose
# hooks already cover the same moment, or for debugging. Turning off the end-of-session question is a choice
# the operator makes explicitly, never a fallback the hook takes on its own.
case ",${OKL_DISABLED_HOOKS:-}," in *,encode,*) exit 0 ;; esac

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

# Same resolver as userpromptsubmit-okl-check.sh (env → pinned config → PATH → python3 -m okl);
# the reminder is best-effort, so an unresolvable okl silently disables it rather than blocking.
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
# Sets OKL and resolve_note in the calling shell (not via $(...): a subshell would drop the note).
resolve_note=""
OKL=()
resolve_okl() {
  if [[ -n "${OKL_BIN:-}" ]]; then
    if try_pinned "$OKL_BIN"; then return 0; fi
    resolve_note="OKL_BIN=$OKL_BIN cannot be run (it takes a path to okl, or \"<python> -m okl\" with a python that can import okl); "
  fi
  local cfg
  if cfg=$(okl_config); then
    local bin
    bin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("okl_bin") or "")' \
          "$cfg" 2>/dev/null || true)
    if [[ -n "$bin" ]]; then
      if try_pinned "$bin"; then return 0; fi
      resolve_note="${resolve_note}the okl_bin pinned in $cfg ($bin) cannot be run -- re-run okl init to re-pin; "
    fi
  fi
  if command -v okl >/dev/null 2>&1; then OKL=(okl); return 0; fi
  if python3 -c "import okl" >/dev/null 2>&1; then OKL=(python3 -m okl); return 0; fi
  return 1
}

resolve_okl || exit 0

payload=$(cat 2>/dev/null || true)
parsed=$(printf '%s' "$payload" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
print(d.get("session_id", ""))
print("true" if d.get("stop_hook_active") else "false")
print(d.get("transcript_path", ""))
' 2>/dev/null) || parsed=""
session_id=$(printf '%s\n' "$parsed" | sed -n 1p)
stop_hook_active=$(printf '%s\n' "$parsed" | sed -n 2p)
transcript=$(printf '%s\n' "$parsed" | sed -n 3p)
[[ -n "$stop_hook_active" ]] || stop_hook_active="false"

# What the session's review after writing did (#464): at a stop after the first, the transcript
# holds the whole review, so okl reads it and keeps a row per review in the local store (ids,
# paths, counts, hashes, model names and a verdict word per lesson; nothing the session said). Never part of the stop: it prints
# nothing, it cannot change the exit code, and it is cut off after a few seconds, so a slow
# transcript or a store that will not open costs a missed row and never a held stop. An okl too
# old to know `--log-review` refuses it, and the refusal goes nowhere. okl itself writes nothing
# where the review after writing is off for the repo, or OKL_REVIEW_LOG=0 (or `review_log: false`
# in .okl/config.json) turns the log off. The watchdog is shell only, since macOS has no
# `timeout`: TERM after four seconds, KILL a second later. It holds its own sleeps as jobs it
# waits on, so killing it on a fast finish also ends the sleep it was in, and leaves none running.
# What it says of the last review goes in `review`: "running" while a sub-agent it started has not
# reported, "interrupted" where the person typed before the agent had stopped on it, "finished", or nothing (no review ran, or
# an okl too old to say).
review=""
log_review() {
  [[ -n "$transcript" ]] && [[ -r "$transcript" ]] || return 0
  local logger watchdog said
  said=$(mktemp "${TMPDIR:-/tmp}/okl-review.XXXXXX" 2>/dev/null) || said=/dev/null
  "${OKL[@]}" recap --transcript "$transcript" --log-review >/dev/null 2>"$said" </dev/null &
  logger=$!
  ( trap 'kill "$s" 2>/dev/null; exit 0' TERM
    sleep 4 & s=$!; wait "$s"; kill "$logger"; sleep 1 & s=$!; wait "$s"; kill -9 "$logger" ) >/dev/null 2>&1 &
  watchdog=$!
  wait "$logger" >/dev/null 2>&1
  kill "$watchdog" >/dev/null 2>&1
  wait "$watchdog" >/dev/null 2>&1
  review=$(sed -n 's/^the last review: //p' "$said" 2>/dev/null | tail -1)
  [[ "$said" = /dev/null ]] || rm -f "$said"
  return 0
}

# A commit time that counts as work in the last hour. A whole number first, base 10: git prints a
# commit's date as written, and `08` is a bash arithmetic error (lesson bash-double-brackets). And
# never one ahead of the clock: its age is negative, which is under an hour, so a commit dated a day
# ahead made the hook ask in every new session of a repo nobody had touched.
now=$(date +%s)
recent() {
  [[ "$1" =~ ^[0-9]{1,12}$ ]] || return 1
  local age=$((now - 10#$1))
  [[ "$age" -ge 0 && "$age" -lt 3600 ]]
}
# An uncommitted file in the worktree $1 that was modified after $2, a time or a file whose own time is
# meant (finer than a second, so an edit just after the answer is told from one just before), untracked ones
# included: the rule okl's note uses for another worktree (changes.worktrees_with_recent_work). A file
# deleted there has no time to read and does not count. Python reads git's NUL-separated list, where a
# path with a space or a newline in it stays one path.
edited_since() {
  git -C "$1" status --porcelain -z --untracked-files=all 2>/dev/null | python3 -c '
import os, sys, time
root, since, now = os.fsencode(sys.argv[1]), sys.argv[2], time.time()
since = int(since) if since.isdecimal() else os.stat(since).st_mtime
entries, i = sys.stdin.buffer.read().split(b"\0"), 0
while i < len(entries):
    entry = entries[i]; i += 1
    if len(entry) < 4:
        continue
    if entry[0:1] in (b"R", b"C") or entry[1:2] in (b"R", b"C"):
        i += 1                       # a rename or a copy is followed by the path it came from
    try:
        edited = os.stat(os.path.join(root, entry[3:])).st_mtime
    except OSError:
        continue
    if since < edited <= now:
        sys.exit(0)
sys.exit(1)' "$1" "$2" 2>/dev/null
}
worktrees() { git worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p'; }
# The commits made here at or after the time $1, in every worktree, one id a line. Read from each
# worktree's reflog, which says how a commit came to be there: one pulled, merged or checked out is not
# work done here, and one made on a branch since switched away from is. Where git keeps no reflog, the
# commits HEAD holds that are dated since then, a pulled one among them: nothing there tells it apart, and
# asking once too often is the smaller fault. In the C locale, since macOS's sed stops at a subject that
# is not valid UTF-8.
made_since() {
  local wt
  while IFS= read -r wt; do
    [[ -n "$wt" && -d "$wt" ]] || continue
    if git -C "$wt" reflog exists HEAD 2>/dev/null; then
      git -C "$wt" log -g --since="@$1" --format='%H %gs' HEAD 2>/dev/null |
        LC_ALL=C sed -nE 's/^([0-9a-f]+) (commit|cherry-pick|revert|am)(:| \().*/\1/p'
    else
      git -C "$wt" log --no-merges --since="@$1" --format=%H HEAD 2>/dev/null
    fi
  done < <(worktrees)
}

# Below, git is asked about this folder's repository. Started from another repository's git hook, GIT_DIR
# and its like name that one, and the question was asked, or not, for that one's work (#651). The ones
# that hold settings stay, and all of them do where no .git is above: there they are how git finds it.
d=$(pwd -P 2>/dev/null) || d="$PWD"   # the real path: no .git is above a symlink into the repo
while [[ "$d" != "/" && ! -e "$d/.git" ]]; do d=$(dirname "$d"); done
if [[ -e "$d/.git" ]]; then
  while IFS= read -r v; do unset "$v"; done < <(git rev-parse --local-env-vars 2>/dev/null | grep -v '^GIT_CONFIG')
fi

# What this session was last asked in this folder, in a file of its own: when; whether the question
# still waits for its answer (1), or its review goes on in sub-agents (2); whether its review is owed, since
# okl could not list the change; the commit it was asked at; and the commits made in that same second, which the time alone cannot tell from later ones.
# It was an empty marker, so a session was asked once, ever: one that ran for days was asked about its
# first pull request and no other (#391), and where that stop came before okl could list a change, no
# review was asked for at all. TMPDIR can be shared, so only a plain file of this user's is read, a link at its name
# is replaced and never followed, and a session id that is no plain name goes in as its checksum.
sum() { printf '%s' "$1" | cksum | cut -d' ' -f1; }
who="$session_id"
[[ "$who" =~ ^[A-Za-z0-9_-]{1,128}$ ]] || who=$(sum "$session_id")
record="${TMPDIR:-/tmp}/okl-asked-$who-$(sum "$(pwd)")"
remember() {   # $1: 0 answered, 1 waiting, 2 its review still going on; $2: 1 while the review is owed; $3: the commit
  local new
  new=$(mktemp "${TMPDIR:-/tmp}/okl-asking.XXXXXX" 2>/dev/null) || return 0
  { printf '%s %s %s %s\n' "$now" "$1" "$2" "${3:-$(git rev-parse -q --verify HEAD 2>/dev/null || echo -)}"
    made_since "$now"; } > "$new" 2>/dev/null
  rm -f "$record" 2>/dev/null
  mv -f "$new" "$record" 2>/dev/null || rm -f "$new" 2>/dev/null
}
asked="" waiting=0 owed=0 upto=""
if [[ -f "$record" && ! -L "$record" && -O "$record" ]]; then
  first=$(sed -n 1p "$record" 2>/dev/null)
  if [[ "$first" =~ ^([1-9][0-9]{0,11})\ ([012])\ ([01])\ (-|[0-9a-f]{40,64})$ ]] && [[ "${BASH_REMATCH[1]}" -le "$now" ]]; then
    asked="${BASH_REMATCH[1]}" waiting="${BASH_REMATCH[2]}" owed="${BASH_REMATCH[3]}" upto="${BASH_REMATCH[4]}"
  fi
fi

# Never loop: a stop that follows a block is let through. Where the block was okl's, what the agent did
# meanwhile was its answer (the review's own fixes, committed), and is not asked about in turn. Another
# hook's block answers nothing of okl's, so what was done under it is still asked about, at a later stop.
# An agent stops while the checks it started run in the background, and what they find is fixed after that:
# the answer is over only when the review is. Taken as over at the first such stop, every review's own fixes
# were asked about, and reviewed, in turn. Waited for an hour at most, since a sub-agent can be lost, and not
# past a prompt the person types. The commit kept is the one asked at, so a repeat's review reads the
# fixes too: nothing has checked those.
[[ -z "$asked" ]] || log_review 2>/dev/null
if [[ "${stop_hook_active}" = "true" ]]; then
  [[ -n "$asked" ]] || log_review 2>/dev/null
  if [[ "$waiting" != "0" ]]; then
    if [[ "$review" = "running" ]]; then remember 2 "$owed" "$upto"; else remember 0 "$owed" "$upto"; fi
  fi
  exit 0
fi
if [[ "$waiting" = "2" && $((now - asked)) -lt 3600 ]]; then
  case "$review" in
    running) exit 0 ;;
    finished) remember 0 "$owed" "$upto"; exit 0 ;;
  esac
fi

# okl's note on the review after writing, which `ask` prints first. That okl could not list the change is
# read from its words, so an okl older than this hook is understood too.
# A run that fails says nothing, and is no review either. OKL_ASKED_AT has the note name every worktree
# with work since the question before, not in the last hour alone: the work that is asked about again may be
# older than that. Where that question's review never ran, never less than the hour.
note="" noted=0 failed=0
read_note() {
  noted=1
  if [[ -n "$asked" ]] && [[ "$waiting$owed" = "00" || $((now - asked)) -ge 3600 ]]; then export OKL_ASKED_AT="$asked"; fi
  note=$("${OKL[@]}" check --change --format hook 2>/dev/null) || failed=1
}
unlisted() { [[ "$failed" = "1" || "$note" == *"could not list the changes"* ]]; }

# Asked before: again only for work done since. A commit is work at once. An edit not committed counts once
# an hour has passed, or an agent whose user commits by hand would be asked in every turn. A review that is
# owed is asked for as soon as okl can list the change, and tried again in silence until then.
again=0
if [[ -n "$asked" ]]; then
  if [[ -n "$(made_since "$asked" | grep -vxFf <(sed 1d "$record"; echo -))" ]]; then
    again=1
  elif [[ $((now - asked)) -ge 3600 ]]; then
    while IFS= read -r wt; do
      [[ -n "$wt" && -d "$wt" ]] || continue
      if edited_since "$wt" "$record"; then again=1; break; fi
    done < <(worktrees)
  fi
  if [[ "$again" = "0" && "$owed" = "1" ]]; then
    read_note
    if [[ -n "$note" ]] && ! unlisted; then again=1; fi
  fi
  [[ "$again" = "1" ]] || exit 0
fi

# Only fire when the session plausibly did work: uncommitted changes, or a commit in the
# last hour (covers commit-then-stop sessions).
changed=$again
if [[ "$changed" = "1" ]]; then :
elif [[ -n "$(git status --porcelain 2>/dev/null)" ]]; then
  changed=1
elif last=$(git log -1 --format=%ct 2>/dev/null) && recent "$last"; then
  changed=1
fi
# Work in the last hour in another worktree of this repo counts too: a commit, or a file edited and
# not yet committed. An agent that works in a worktree, entering it in each command, leaves this
# checkout untouched, so neither question was asked: on okl's own repo, a week of pull requests made
# that way logged one review after writing. Commits alone were counted at first, so an agent that
# stopped before it committed there was asked nothing, while okl's note would have named the
# worktree. okl names the worktrees in its note, below.
if [[ "$changed" = "0" ]]; then
  while IFS= read -r wt; do
    [[ -n "$wt" && -d "$wt" ]] || continue
    if { last=$(git -C "$wt" log -1 --format=%ct 2>/dev/null) && recent "$last"; } || edited_since "$wt" $((now - 3600)); then
      changed=1; break
    fi
  done < <(worktrees)
fi
[[ "$changed" = "1" ]] || exit 0

[[ "$noted" = "1" ]] || read_note
if unlisted; then remember 1 1; else remember 1 0; fi

# The question, whole, as one text: the reason the block gives. A function, called once below, so
# that its heredocs are not read inside a command substitution, where bash 3.2 can misparse a quote.
ask() {
# The review after writing (REPORT §4at), first, unless the repo turns it off (on by default
# since 0.17.0; `review_after_writing` in .okl/config.json): okl prints a one-line note pointing at
# `okl check --change` and the okl-review skill, with any worktree that had work in the last hour
# named, or nothing. Advisory, as the recap below: an okl too old to know
# --change, or one that cannot read git, adds nothing and the question stands as it was.
[[ -z "$note" ]] || printf '%s\n' "$note"
# Asked again, the review need not start over: it checks each lesson in a sub-agent of its own, so a whole
# branch read again after every commit costs the most and finds the least. Said only where the question
# before was answered, its review could run, and the commit it was asked at is still under this one.
if [[ "$again" = "1" && -n "$note" && "$waiting$owed" = "00" ]] && ! unlisted &&
   git merge-base --is-ancestor "$upto" HEAD 2>/dev/null &&
   { [[ "$(git rev-parse HEAD 2>/dev/null)" != "$upto" ]] || [[ -n "$(git status --porcelain 2>/dev/null)" ]]; }; then
  printf '%s\n' "okl asked for this review before, at commit ${upto:0:12}. If it was run then, run \`okl check --change ${upto:0:12}\` here instead: it lists only what changed since. If that is reviewed too, say so and do not review it again."
fi

# Where `okl` is not a command in this shell, name the one this hook resolved. Every command the
# note, the question below and the okl-review skill give starts with a bare `okl`, and a repo whose
# okl is only the one pinned in .okl/config.json was asked for a review whose first command could not
# start. Each word quoted for a shell, since the agent pastes it and a pinned path is the user's text.
if ! command -v okl >/dev/null 2>&1; then
  resolved=$(printf '%q ' "${OKL[@]}")
  printf '%s\n' "\`okl\` is not a command in this shell. Wherever okl's output, this message or the okl-review skill says \`okl\`, run this in its place: ${resolved% }"
fi

if [[ "$again" = "1" ]]; then
cat <<'MSG'
ENCODING LOOP — again, for the work done since okl last asked: did it surface a lesson worth
keeping, a fact you had to look up among them (name the source in --body)? If yes, record it now, as this session was shown before (`okl record --help` has the fields):

  okl record --type Defect|Rule|Decision --scope org|repo --tags "<subjects>" \
    --id "<stable-key>" --title "..." --symptom "..." --body "cause: ..." --fix "..." \
    --trigger "<the request or error that led here, as said>" --trigger "<another moment>"

To refine a lesson that exists: `okl update <id>`. If this work taught nothing durable, state that
explicitly and finish.
MSG
else
cat <<'MSG'
ENCODING LOOP — before this session ends: did it surface a lesson worth keeping?
A non-obvious failure mode, a rule discovered the hard way, a fact you had to look up (how a
service, a library or an API really behaves: name the source in --body), a decision that
shouldn't be silently reversed? If yes, record it now. Three independent axes, each chosen deliberately:

  --scope       WHO it is for: 'org' if true in any repo, 'repo' if true only here. By
                default each repo has its own store, which gets org lessons from packs
  --tags        WHAT it is about, from the closed vocabulary
  --applies-to  WHERE IT IS TRUE — omit unless the lesson is false or meaningless off
                that stack. Unset means valid on every stack - still subject to scope
                and the repo's declared interests - which is the safe default; a wrong
                value hides the record silently. A tag says where a lesson was FOUND and
                is never a reason to set this.

  okl record --type Defect|Rule|Decision --scope org|repo --tags "<subjects>" \
    --id "<stable-key>" --title "..." --symptom "..." --body "cause: ..." --fix "..." \
    --trigger "<the request or error that led here, as said>" --trigger "<another moment>" \
    [--applies-to <stack>]   # ONLY for a genuinely framework-bound lesson

  Triggers decide whether it is ever briefed: a prompt must share three subject words (or
  two rare ones) with the title, symptom, aliases and triggers. Give two or three, in a
  developer's own words, this session's request or error first.

  Then decide how hard it must be enforced (softest that holds):
  - Every lesson reaches the per-task briefing; most need nothing more.
  - Governs specific code? Add --files "<paths>" and prove it:
      okl verify <id> --run "<check that fails if broken>" --expect "<success text>"
    When that code changes, the briefing and `okl drift` mark the lesson STALE until
    the check passes again, and a drift gate, where the repo has one, fails.
  - Broken more than once, or costly when broken? Propose a test or CI check that
    fails the build, rather than a sterner lesson.
  - Needed in every session regardless of task? Only then CLAUDE.md / AGENTS.md.

  Give a NEW lesson an --id, a short stable key; leaving it off is the common mistake.
  Without it the lesson gets a random id, so the same lesson recorded in two sessions
  becomes two rows, which `okl dedup` will report but cannot remove: there is no delete
  subcommand. To REFINE a lesson that exists, including one the briefing showed you by
  its [id], run `okl update <id> --fix "..."`: it changes only the fields you give and
  keeps the lesson's proof, unless --files changes (then `okl reverify` re-runs its check).
  Recording an existing id again is refused. If a lesson is WRONG or REPLACED, retire it,
  never record over it: `okl retire <id> --reason "..." [--by <new-id>]`. Where a repo
  keeps its lessons in a seed file, use the id that file derives,
  "seed:<seed-file-stem>:<key>", so a later `okl seed` updates that same row.

If the session genuinely learned nothing durable, state that explicitly and finish.
MSG
fi

# Candidates: what failed during this session, read from its own transcript -- no extra
# hook on every tool call, no log file, no model call. Failed commands are where lessons
# usually hide; the agent decides which, if any, is worth a record. Harness validation
# errors and permission denials are about the tooling, not the code, and are left out. Asked again,
# only what failed since: the rest was answered for.
if [[ -n "$transcript" ]] && [[ -r "$transcript" ]]; then
  python3 - "$transcript" "${asked:-0}" <<'PY' 2>/dev/null || true
import json, sys
from datetime import datetime
calls, failed, since = {}, [], int(sys.argv[2])
def before(stamp):   # a line with no time to read is kept
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() < since
    except (AttributeError, TypeError, ValueError):
        return False
with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
    for line in f:
        try:
            entry = json.loads(line)
            content = (entry.get("message") or {}).get("content")
        except (ValueError, AttributeError):
            continue
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                inp = b.get("input") or {}
                what = inp.get("command") or inp.get("file_path") or inp.get("description") or ""
                # Full text here: shortening before de-duplication merged two different
                # commands that differ only late. Shortened only when printed.
                calls[b.get("id")] = (b.get("name", "?"), " ".join(str(what).split()))
            elif b.get("type") == "tool_result" and b.get("is_error"):
                out = b.get("content")
                if isinstance(out, list):
                    # Newlines, not spaces: a result split across text blocks keeps its
                    # line boundaries, so "Exit code 1" and the error stay separate lines.
                    out = "\n".join(x.get("text", "") for x in out if isinstance(x, dict))
                out = str(out or "")
                if before(entry.get("timestamp")) or "<tool_use_error>" in out or "Permission for this action was denied" in out:
                    continue
                first = next((ln.strip() for ln in out.splitlines()
                              if ln.strip() and not ln.startswith("Exit code")), "")
                failed.append((*calls.get(b.get("tool_use_id"), ("?", "")), first[:120]))
seen, picks = set(), []
for name, what, why in reversed(failed):
    if (name, what) not in seen:
        seen.add((name, what)); picks.append((name, what, why))
    if len(picks) == 5:
        break
if picks:
    print("\nCandidates from this session's transcript (failures, newest first; not findings):")
    for name, what, why in picks:
        print(f"  - {name} `{what[:90]}` -> {why}")
PY
fi

# The lessons this session touched: the ones it was briefed on, and the ones whose governed
# files it changed, with the commands that act on them. The question used to name none, so
# lessons were added and never corrected or retired (okl review R4). Advisory: an okl too
# old to know `recap`, or one that cannot read its store, adds nothing and the question
# stands as it was; its own errors are not the agent's business.
"${OKL[@]}" recap --transcript "$transcript" 2>/dev/null || true
}
question=$(ask)
printf '%s\n' "$question" >&2   # for a run by hand

# The block, and a marker for the prompt hook. Copilot CLI hands the reason to the agent as its next
# prompt, so the prompt hook would brief on okl's own question: an empty file named by the session
# and a sha256 of this folder and the question tells it this prompt is that question, here and not
# in another checkout (userpromptsubmit-okl-check.sh).
# TMPDIR can be shared, so the marker is created new and never through a link planted at its name
# (O_NOFOLLOW where the platform has it), and only for a session id that is a plain name, since the
# file name is built from it. Best effort: with no marker the question is briefed, and still asked.
# The hash is the prompt hook's recipe exactly, ends stripped on both sides.
out=$(OKL_REASON="$question" python3 -c '
import hashlib, json, os, re, sys
reason = os.environ["OKL_REASON"]
if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sys.argv[2]):
    try:
        digest = hashlib.sha256(os.fsencode(os.getcwd()) + b"\0" + reason.strip().encode("utf-8")).hexdigest()[:32]
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        os.close(os.open(os.path.join(sys.argv[1], "okl-encode-reminder-%s-%s" % (sys.argv[2], digest)), flags, 0o600))
    except (OSError, UnicodeError):
        pass
print(json.dumps({"decision": "block", "reason": reason}))
' "${TMPDIR:-/tmp}" "$session_id" 2>/dev/null) || out=""
# Without python3 the shell builds it, on one line. One object only, or no agent can read it.
[[ -n "$out" ]] || out="{\"decision\": \"block\", \"reason\": \"$(json_str "$(printf '%s' "$question" | one_line)")\"}"
printf '%s\n' "$out"
exit 0
