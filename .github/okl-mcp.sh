#!/usr/bin/env bash
# okl-fingerprint: sha256:c6fc9bfd8f2e75ad63e437e91bb0248ffe90aa8b5a25687b4ede4f4a73e83d39
# The okl MCP server, started the way the hooks start okl (#206). `.mcp.json` named a bare
# `okl`, so a Claude Code session launched from an IDE, with PATH=/usr/bin:/bin and none of
# the directories uv tool or pipx install into, failed with "Executable not found in $PATH:
# okl" and had no okl tools all session, while the hooks in that same session worked: they
# resolve okl in layers. This script runs the same layers and execs `okl mcp`.
set -uo pipefail

# Anchor to the project, as the hooks do: Claude Code sets CLAUDE_PROJECT_DIR in an MCP
# server's environment, and okl finds the store's config from the working directory.
if [[ -n "${CLAUDE_PROJECT_DIR:-}" ]] && [[ -d "$CLAUDE_PROJECT_DIR" ]]; then
  if ! cd "$CLAUDE_PROJECT_DIR" 2>/dev/null; then
    echo "okl MCP server: cannot enter the project directory $CLAUDE_PROJECT_DIR" >&2
    exit 1
  fi
else
  # No project named: make $PWD the folder this process is really in. VS Code's Copilot agent
  # host starts a server in the workspace but passes on its own PWD=/, and a shell can keep it,
  # so the config search below looked from / and missed the repo's pinned okl (the VS Code
  # check before tagging 0.23.0). cd to an absolute path sets PWD afresh.
  cd "$(pwd -P)" 2>/dev/null || true
fi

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

# The layers, in the hooks' order: 1 OKL_BIN, 2 the okl_bin `okl init` pinned in
# .okl/config.json (an absolute path, so it needs no PATH), 3 okl on PATH, 4 python3 -m okl.
# A layer counts only if its command can run; a pinned value is a path, or a python path
# followed by " -m okl" whose python can still import okl.
OKL=()
okl_layer=0
resolve_note=""
try_pinned() {
  case "$1" in
    *" -m okl") command -v "${1% -m okl}" >/dev/null 2>&1 \
                  && "${1% -m okl}" -c "import okl" >/dev/null 2>&1 && OKL=("${1% -m okl}" -m okl) ;;
    *) command -v "$1" >/dev/null 2>&1 && OKL=("$1") ;;
  esac
}
# Sets OKL and okl_layer to the first layer from $1 on whose command exists.
resolve_okl() {
  local from="${1:-1}"
  OKL=()
  if [[ "$from" -le 1 ]] && [[ -n "${OKL_BIN:-}" ]]; then
    if try_pinned "$OKL_BIN"; then okl_layer=1; return 0; fi
    resolve_note="OKL_BIN=$OKL_BIN cannot be run; "
  fi
  local cfg
  if [[ "$from" -le 2 ]] && cfg=$(okl_config); then
    local bin=""
    if command -v python3 >/dev/null 2>&1; then
      bin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("okl_bin") or "")' \
            "$cfg" 2>/dev/null || true)
    else
      # No python3 on the PATH an IDE gives, which is where the pinned path matters most, as in
      # the pre-push hook. okl writes one key per line; a value holding a JSON escape is skipped.
      bin=$(sed -n 's/^ *"okl_bin": *"\([^"\\]*\)",\{0,1\} *$/\1/p' "$cfg" 2>/dev/null || true)
    fi
    if [[ -n "$bin" ]]; then
      if try_pinned "$bin"; then okl_layer=2; return 0; fi
      resolve_note="${resolve_note}the okl_bin pinned in $cfg ($bin) cannot be run; "
    fi
  fi
  if [[ "$from" -le 3 ]] && command -v okl >/dev/null 2>&1; then OKL=(okl); okl_layer=3; return 0; fi
  if [[ "$from" -le 4 ]] && python3 -c "import okl" >/dev/null 2>&1; then OKL=(python3 -m okl); okl_layer=4; return 0; fi
  return 1
}

# A command can exist and still not serve: a pinned script whose interpreter went with its
# venv, or an okl installed without the [mcp] extra. exec cannot come back to try another, so
# each starts the server once on an empty stdin first (it builds, reads the end of input and
# exits 0, about half a second; without the extra it exits 2), and one that fails gives way to
# the next layer, as in the prompt hook (reviews on #310).
while resolve_okl $((okl_layer + 1)); do
  if "${OKL[@]}" mcp </dev/null >/dev/null 2>&1; then
    exec "${OKL[@]}" mcp
  fi
  resolve_note="${resolve_note}${OKL[*]} could not serve MCP (not started, or no [mcp] extra); "
done
echo "okl MCP server: no okl to run (${resolve_note}none on PATH, and python3 cannot import okl)." >&2
echo "Run \`okl init\` from a shell where okl works, which pins its path, or set OKL_BIN." >&2
exit 1
