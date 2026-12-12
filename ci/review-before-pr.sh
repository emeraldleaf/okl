#!/usr/bin/env bash
# The review docs/DEVELOPING.md asks for before a pull request, and the record that it ran.
#
#   bash ci/review-before-pr.sh            run the review CLI on this branch's commits; when it
#                                          finishes, record the commit it reviewed
#   bash ci/review-before-pr.sh --check    say whether the checked-out branch has a recorded review
#   bash ci/review-before-pr.sh --check <branch>   the same for a named local branch, wherever it is
#                                          checked out (the agent hook names the one a pull request
#                                          is being opened for: .claude/hooks/pretooluse-review-before-pr.py)
#
# Why it exists. The rule was a paragraph in the developer guide, and twelve pull requests in a row
# were opened without the review: nothing looked, so nothing noticed (2026-11, #500 to #511). The
# first of them reviewed afterwards had seven real findings. `--check` is one line for a pre-push
# hook, where the push that precedes a pull request passes:
#
#   bash ci/review-before-pr.sh --check || true
#
# It reports and holds nothing: a docs-only change may wait for the next sweep (DEVELOPING.md).
# It looks at the checked-out branch, not at the refs git is pushing: a push of some other branch
# is not checked.
#
# The record is written only by a run that ended in the CLI's own "Review completed" line: a run
# that was refused for the allowance, or cut short, records nothing. It is kept in the repository's
# git directory (shared by its worktrees, never committed), so this is a check of this machine and
# says nothing in CI, where no record exists.
#
# Exit: 0 reviewed (with --check, also: nothing to review, or no CodeRabbit CLI installed here, since the
# review is optional), 1 not reviewed, or PR_REVIEW_CMD names a command that is not installed (--check),
# 2 did not run.
#
# PR_REVIEW_CMD   the review command, read as a shell reads a command line, so quote a path with a space in
#                 it (default: coderabbit review --committed --base origin/main, with coderabbit found on
#                 PATH or where its installer puts it)
# PR_REVIEW_BASE  the base the branch is compared with (default: origin/main)
# PR_REVIEW_DONE  the line that says the review finished (default: Review completed)
set -uo pipefail

BASE="${PR_REVIEW_BASE:-origin/main}"
DONE="${PR_REVIEW_DONE:-Review completed}"
did_not_run() { echo "review-before-pr: $1" >&2; exit 2; }
# The review CLI, as words in cmd: PR_REVIEW_CMD when set, else CodeRabbit's, found on PATH or where its
# installer puts it. Returns 1 when it is not installed. A hook can run with a shorter PATH than the
# developer's shell, and the review is optional where the CLI is absent, so a lookup on PATH alone read
# a CLI it could not see as one not installed and let the pull request through unreviewed on the
# maintainer's own machine (the lesson review of release 0.22.0). PR_REVIEW_CMD is read with Python's
# shlex, as ci/lesson-review.sh reads REVIEW_CMD, and run as its words, never through a shell: read as
# plain words, it was cut at a space in its path, and quoting the path did not help (#579).
cmd=()
review_cli() {
  if [[ -n "${PR_REVIEW_CMD:-}" ]]; then
    cmd=()
    local word
    while IFS= read -r -d '' word; do
      cmd+=("$word")
    done < <(python3 -c 'import shlex, sys; sys.stdout.write("".join(w + "\0" for w in shlex.split(sys.argv[1])))' \
               "$PR_REVIEW_CMD" 2>/dev/null)
    [[ ${#cmd[@]} -gt 0 ]] && command -v "${cmd[0]}" >/dev/null 2>&1
    return
  fi
  local found=""
  found=$(command -v coderabbit 2>/dev/null) || found=""
  if [[ -z "$found" ]]; then
    for at in "${HOME:-}/.local/bin/coderabbit" /opt/homebrew/bin/coderabbit /usr/local/bin/coderabbit; do
      [[ -x "$at" ]] && { found=$at; break; }
    done
  fi
  cmd=("${found:-coderabbit}" review --committed --base "$BASE")
  [[ -n "$found" ]]
}

command -v git >/dev/null 2>&1 || did_not_run "git is not on PATH."
tip=$(git rev-parse --verify -q 'HEAD^{commit}' 2>/dev/null) || did_not_run "no commit is checked out here."
branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
# Asked without --path-format: an older git prints that option back as part of its answer, and the
# record went into a folder of that name (lesson git-option-echoed-by-older-git).
common=$(git rev-parse --git-common-dir 2>/dev/null) || did_not_run "this is not a git repository."
[[ "$common" == /* ]] || common="$PWD/$common"
state="$common/okl-pr-review"

if [[ "${1:-}" == "--check" ]]; then
  [[ $# -le 2 ]] || did_not_run "--check takes one branch name at most."
  if [[ $# -eq 2 ]]; then
    branch=$2
    tip=$(git rev-parse --verify -q "refs/heads/$branch^{commit}" 2>/dev/null) || did_not_run "no local branch '$branch' is here, so it cannot tell."
  fi
  # Nothing to review is not a missing review: the default branch, a detached commit, or a branch
  # with no commit of its own.
  [[ "$branch" != "HEAD" && "$branch" != "${BASE#*/}" ]] || exit 0
  git rev-parse --verify -q "$BASE^{commit}" >/dev/null 2>&1 || did_not_run "$BASE is not here to compare with, so it cannot tell."
  [[ -n "$(git rev-list -n 1 "$BASE..$tip" 2>/dev/null)" ]] || exit 0
  record="$state/$(printf '%s' "$branch" | git hash-object --stdin)"
  reviewed=""
  [[ -f "$record" && ! -L "$record" ]] && reviewed=$(head -n 1 "$record" 2>/dev/null)
  # A review of this branch at the pushed commit or one under it counts: the fixes it asked for
  # come after it. A record from before the branch was started again does not.
  if [[ "$reviewed" =~ ^[0-9a-f]{40,64}$ ]] && git merge-base --is-ancestor "$reviewed" "$tip" 2>/dev/null \
     && [[ -n "$(git rev-list -n 1 "$BASE..$reviewed" 2>/dev/null)" ]]; then
    # Passed, and the commits after the review are said: they count as reviewed without having
    # been, which was silent (the 2026-12-09 sweep of silent drops).
    after=$(git rev-list --count "$reviewed..$tip" 2>/dev/null || echo 0)
    if [[ "$after" =~ ^[0-9]+$ ]] && (( after > 0 )); then
      echo "review-before-pr: the review at ${reviewed:0:7} counts for this branch; the $after commit(s) after it were not reviewed (bash $0 reviews them)." >&2
    fi
    exit 0
  fi
  # The review is optional. A clone with no CodeRabbit CLI here has nothing to run, and holding its pull
  # requests for a tool it does not have made the tool a requirement; the maintainer asked on 2026-12-08
  # that CodeRabbit and other tools stay optional. A review command PR_REVIEW_CMD names is one someone
  # chose: one that cannot run (not installed, or not a command line that can be read) is a setting to
  # fix, and passing it read as optional let the pull request through unreviewed (the push lesson
  # review of release 0.22.0; lesson n_7e292a18d45d: an enforcement check fails closed).
  if ! review_cli; then
    if [[ -n "${PR_REVIEW_CMD:-}" ]]; then
      if [[ ${#cmd[@]} -eq 0 ]]; then
        echo "review-before-pr: PR_REVIEW_CMD cannot be read as a command line (an unbalanced quote, or no python3" >&2
        echo "  on PATH). Name a review command that runs, or unset PR_REVIEW_CMD." >&2
      else
        echo "review-before-pr: PR_REVIEW_CMD names '${cmd[0]}', which is not installed here. It is read as a command" >&2
        echo "  line, so quote a path with a space in it. Name a review command that runs, or unset PR_REVIEW_CMD." >&2
      fi
      exit 1
    fi
    echo "review-before-pr: '${cmd[0]}' is not installed here, so no review before the pull request is asked for (it is optional)." >&2
    exit 0
  fi
  echo "review-before-pr: NO REVIEW RECORDED for branch '$branch'. docs/DEVELOPING.md asks for one before the" >&2
  echo "  pull request: bash ci/review-before-pr.sh (then fix what it finds in one push). A docs-only" >&2
  echo "  change can wait for the next sweep." >&2
  exit 1
fi
[[ $# -eq 0 ]] || did_not_run "unknown argument '$1' (the one option is --check)."

[[ "$branch" != "HEAD" ]] || did_not_run "no branch is checked out, so there is nothing to record a review for."
git rev-parse --verify -q "$BASE^{commit}" >/dev/null 2>&1 || did_not_run "$BASE is not here to compare with (git fetch origin)."
[[ -n "$(git rev-list -n 1 "$BASE..$tip" 2>/dev/null)" ]] || did_not_run "branch '$branch' has no commit that $BASE lacks, so there is nothing to review."
# Run as its words, never through a shell: the command comes from the environment.
if ! review_cli; then
  [[ ${#cmd[@]} -gt 0 ]] || did_not_run "PR_REVIEW_CMD cannot be read as a command line (an unbalanced quote, or no python3 on PATH)."
  did_not_run "'${cmd[0]}' is not installed: not on PATH, nor where CodeRabbit's installer puts it (PR_REVIEW_CMD names the review command)."
fi

out=$(mktemp "${TMPDIR:-/tmp}/review-before-pr.XXXXXX") || did_not_run "no temporary file could be made."
trap 'rm -f "$out"' EXIT
# Everything it prints goes to stderr, with the review: stdout stays empty for a caller that reads it.
"${cmd[@]}" 2>&1 | tee "$out" >&2
status=${PIPESTATUS[0]}
if [[ "$status" -ne 0 ]] || ! grep -qF -- "$DONE" "$out"; then
  did_not_run "REVIEW NOT RECORDED: '${cmd[0]}' exited $status and $( grep -qF -- "$DONE" "$out" && echo "printed" || echo "did not print" ) \"$DONE\". Nothing counts as reviewed."
fi
# The commit read before the review began: one made while it ran was not reviewed.
mkdir -p "$state" || did_not_run "REVIEW NOT RECORDED: $state could not be made."
record="$state/$(printf '%s' "$branch" | git hash-object --stdin)"
[[ ! -L "$record" ]] || did_not_run "REVIEW NOT RECORDED: $record is a symlink."
printf '%s\n%s\n%s\n' "$tip" "$branch" "$(date -u +%Y-%m-%dT%H:%MZ)" > "$record" || did_not_run "REVIEW NOT RECORDED: $record could not be written."
# What the review found, kept beside the record under the commit it read. The record says only that a
# review ran, and its output went with the temporary file: when #129 came to count which findings a
# stored lesson covers, the only CodeRabbit findings left were the few still in a scratch folder.
# A finished review stays recorded even when this cannot be written. mktemp makes each file new, so
# two reviews of one commit that finish in the same second keep a file each.
kept="$common/okl-pr-review-output"
if [[ ! -L "$kept" ]] && mkdir -p "$kept" && found=$(mktemp "$kept/$tip-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX") \
   && { printf '%s\n%s\n%s\n\n' "$tip" "$branch" "$(date -u +%Y-%m-%dT%H:%MZ)"; cat "$out"; } > "$found"; then
  echo "review-before-pr: what it found is kept in $found." >&2
else
  echo "review-before-pr: what it found could not be kept in $kept; the review is still recorded." >&2
fi
echo "review-before-pr: recorded a finished review of '$branch' at ${tip:0:12}. Fix what it found, in one push." >&2
exit 0
