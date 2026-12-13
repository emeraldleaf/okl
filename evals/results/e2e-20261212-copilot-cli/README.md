# E2E receipt: 2026-12-11/12, okl under GitHub Copilot CLI

Two sets of headless Copilot CLI sessions in scratch git repos. Each ran with a clean environment (`env -i` with HOME, PATH, USER, LOGNAME, SHELL and TMPDIR only), and with `--trust-folder`, because a `-p` run in a folder that isn't trusted skips repo hooks and workspace MCP servers (`copilot help permissions`). Models: claude-haiku-4.5, plus one claude-sonnet-4.6 run. Budget: 14 sessions. One was refused before any model call (`claude-sonnet-5` is not available to this account). The CLI's footer showed 0.33 premium requests for the first and 0 AI credits for the rest.

The CLI updated itself between the two days: the hook spike ran on 1.0.88, and the final-commit test on 1.0.125. The two spike results #583 rests on were re-run on 1.0.125 and came out the same.

## 1. `okl init --copilot` on the merged #581 (main at bbd84a9), Copilot CLI 1.0.125

okl came from this repo's dev environment at bbd84a9 (`okl_bin`: `.venv/bin/python -m okl`). PATH left out the folder holding `claude`, so init wired Copilot only: it wrote `.github/copilot-instructions.md`, `.github/okl-mcp.sh` and Copilot's `.mcp.json` entry (`init-copilot.txt`, `mcp.json-written.txt`).

| What | Evidence | Outcome |
|---|---|---|
| Copilot starts okl's MCP server through Copilot's own entry | `session-excerpts.txt` | **yes**: all six okl tools were offered, deferred until the agent searches for them |
| okl's instruction block reaches the agent | `session-excerpts.txt` | **yes**: in the system message, in every run, including the one started in a subfolder |
| `okl_check` called through that server | `transcript-explicit-root-sonnet-4.6.md`, `stdout-explicit-root-sonnet-4.6.txt` | **yes**: two calls (a task and README.md), both returned okl's briefing |
| The agent calls `okl_check` on its own for a plain task | `stdout-task-root-haiku-4.5.txt`, `transcript-task-root.md` | **no** (haiku-4.5): it edited `calc.py` without searching for the okl tools |
| An explicit request with haiku-4.5 | `stdout-explicit-root-haiku-4.5.txt` | it found `okl_check` through the tool search, then ran `okl` in the shell instead, which wasn't on PATH |
| Started in a subfolder (`repo/pkg`) | `stdout-explicit-subfolder.txt`, `transcript-explicit-subfolder.md` | **no okl tools**: a debug-log run from the same folder never mentions okl's server (that log isn't committed, because it carries Copilot's whole system prompt). The CLI read `.mcp.json` only from the folder it started in, so the entry's walk up to the repo root never ran |

## 2. The hook spike behind #583 (Copilot CLI 1.0.88, two checks re-run on 1.0.125)

| Question | Evidence (`hooks-spike/`) | Outcome |
|---|---|---|
| Does Copilot run hooks from `.claude/settings.json`? | `hooks-1.0.88.log` | **yes**, on its own events (`userPromptSubmitted`, `postToolUse`, `agentStop`). It also runs `.github/hooks/*.json` |
| `CLAUDE_PROJECT_DIR` for those hooks | `hooks-1.0.88.log` | set to the repo root (the calling shell had none) |
| Payload | `hooks-1.0.88.log` | Claude-style snake_case, with Copilot's `view` sent as `Read` |
| Context from a hook | `stdout-1.0.88-all-events.txt`, `stdout-3a-1.0.88.txt`, `stdout-3a-1.0.125.txt` | a top-level `additionalContext` reaches the agent; `hookSpecificOutput.additionalContext` does not |
| Blocking the stop | `stdout-3a-*.txt`, `stdout-okl-0.22.0-claude-wired-1.0.88.txt` | `{"decision":"block"}` works; exit 2 is logged as a warning and the agent stops |
| Blocking a prompt | `stdout-3b-json-*.txt`, `stdout-3b-exit2-1.0.88.txt` | `{"decision":"block"}` blocks it (no reply, exit 1); exit 2 shows the reason and the prompt goes through |
| okl 0.22.0, set up for Claude Code | `stdout-okl-0.22.0-claude-wired-1.0.88.txt` | the hooks ran, but no briefing reached the agent and the Stop reminder didn't block |

Two lines of the spike's scripts were edited after the run, for the repo's `[[ ]]` rule: `hook-3a.sh` and
`hooklog.sh` test their once-only file with `[[ ! -f ... ]]` where the run had `[ ! -f ... ]`, which for a
quoted path behaves the same.

## What changed because of this

- #581's open test-plan item (a Copilot host calling `okl_check` on the final commit) is answered for Copilot CLI. VS Code now runs on the same runtime by default; a VS Code run with its transcript kept is still due before 0.23.0.
- #583 records the hook findings. The fix is in how okl's hooks answer: a top-level `additionalContext`, and a JSON block instead of exit 2.
- New, for #583 and the docs: Copilot CLI loads `.mcp.json` only from the folder it starts in, so it has to be started at the repo root. And with the tools deferred, haiku-4.5 didn't call `okl_check` unprompted, which is the instruction-only weakness the hooks would close.

## Cleanup

The scratch repos are in this session's scratch folder, and the CLI's session records are in `~/.copilot/session-state/`. Home and scratch paths in these files are shortened to `~` and `<scratch>`.
