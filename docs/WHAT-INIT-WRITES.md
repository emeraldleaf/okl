# Wire a repo: what `okl init` writes

Part of okl's documentation; the [README](../README.md) is the short version. Run `okl init --dry-run` first; it lists every path and writes nothing.


```bash
cd my-repo
okl init --repo my-repo        # writes .okl/config.json; wires the selected agents
                               # --claude / --no-claude and --copilot / --no-copilot choose
okl connect https://okl.myorg.dev   # optional: point at the shared service (else local file)
```

## What `okl init` writes to your repo

Run `okl init --dry-run` first: it lists every path and writes nothing. In full, `init`
touches only the current directory, and only these:

| Path | What it is |
|---|---|
| `.okl/config.json` | the repo's settings: its name, subject interests, the path to your `okl` binary and the choices listed below the table |
| `.okl/.gitignore` | keeps `.okl/` (config and store) out of git, with no edit to your own `.gitignore` |
| `.okl/okl.db` | the local store (local mode only; seeded with the starter lessons and your stack's packs unless `--no-seed`) |
| `.claude/hooks/userpromptsubmit-okl-check.sh` | **executable**; runs when you submit a task, injects the briefing |
| `.claude/hooks/stop-okl-encode.sh` | **executable**; runs at session end: asks for the review after writing (on unless turned off) and what was learned, when the session changed files here or another worktree of the repo had a commit or an uncommitted edit in the last hour (it names that worktree), and again at a later stop with work done since (a commit made here, or, once an hour has passed, an uncommitted edit). What it last asked is kept in a small file in the temp folder, named by the session and a checksum of the folder: times and commit ids, no text (an edited copy from before that is kept, and init says it cannot see other worktrees until `okl init --force`). At a later stop of the same session it reads the session's transcript and its sub-agents' under `~/.claude/projects` and writes a row for each review the session asked for or ran to the store, which is `.okl/okl.db` unless `OKL_DATABASE_URL` names a shared database (`okl recap --log-review`: ids, paths, counts, hashes, model names and a verdict word for each lesson, no code, command line or session text; `okl recap --reviews` reads it back). It prints nothing, cannot change whether the session ends, is cut off after about five seconds, and writes nothing where the review after writing is off or `OKL_REVIEW_LOG=0` (or `"review_log": false` in `.okl/config.json`) turns the log off |
| `.claude/hooks/posttooluse-okl-read.sh` | **executable**; runs after the agent reads a file, briefs the lessons that govern it |
| `.claude/hooks/posttooluse-okl-edit.sh` | **executable**; runs after the agent edits a file in the repo, runs every lesson check you approved with `okl on-edit add`, the file's lessons first (none until you approve one) |
| `.claude/hooks/sessionstart-okl-forget.sh` | **executable**; runs when the session starts again after a compaction or `/clear`, so the read hook briefs again the lessons whose text left the agent's context |
| `.claude/skills/okl-review/SKILL.md` | the review after writing as a skill: run `okl check --change` where the work is, read every page, follow its steps. The Stop hook names it. Kept, like the hooks, once you edit it (`--force` replaces it) |
| `.claude/skills/okl-plan/SKILL.md` | the planning contract as a skill: before a feature is written, list its mechanisms in the branch's contract, run `okl check --plan`, pick the lessons it could break and write how, and agree them with the person. Nothing runs it by itself: you or your agent start it. The contract it writes lives in `.okl/contracts/`, never committed. Kept once you edit it (`--force` replaces it) |
| `.claude/settings.json` | registers those five hooks (merged in place; your existing keys are preserved) |
| `.claude/hooks/okl-mcp.sh` | **executable**; starts the okl MCP server for Claude Code's `.mcp.json` entry, the way the hooks start okl — only when the `mcp` extra is installed |
| `.github/copilot-instructions.md` | only with `--copilot` (or a saved opt-in): an OKL-owned, fingerprinted block instructing GitHub Copilot to call `okl_check` before a task and for relevant paths |
| `.github/okl-mcp.sh` | **executable**, only with `--copilot`, only when the `mcp` extra is installed, and only when `.mcp.json` has no `okl` entry pointing at a live launcher (Claude Code's is shared). Its `.mcp.json` entry starts it through `/bin/sh` from the repository root, so the repo-relative paths Copilot passes resolve from there. Not under okl's Claude Code plugin: its server is Claude Code's, and an entry here would register it twice, so init says Copilot has none |
| `.mcp.json` | registers the okl MCP server — only when the `mcp` extra is installed. Without `--copilot` the entry is Claude Code's, exactly as before Copilot wiring existed; `--copilot` reuses a live one, otherwise writes Copilot's. A file that is not JSON, or not objects where okl merges, is never rewritten: init stops with exit 2 and says why. The file is the workspace-root VS Code MCP config; `.vscode/mcp.json` is not written. VS Code's December 9, 2026 reference says `chat.mcp.workspaceRootConfig.enabled` enables this destination in guided setup, while existing workspace-root `.mcp.json` files remain available with the setting off |
| `.github/workflows/okl-verify.yml` | **a CI workflow** running the drift gate on pull requests — only with `--ci`, or where an earlier okl installed it |
| `.github/okl-version` | **one line, the okl release CI installs**, written beside the workflow so CI runs what your hooks run. `okl init` writes it for an okl installed from PyPI, and moves it when re-run after an upgrade, never backwards; a dev or editable okl leaves it alone. Written only where okl's workflow reads it: an edited workflow from before 0.11.0 is kept and does not, so init says so instead (`--force` replaces the workflow). Without it, CI installs the newest release. Commit it |
| `.github/CODEOWNERS` (or the CODEOWNERS file GitHub already reads) | **okl's block of owner-approved paths** — only with `--owner @you`: names you code owner of `docs/THESIS.md`, of every place GitHub reads CODEOWNERS from and of any `--owned` path, so a branch rule requiring code-owner review, which you set up, needs your approval for each change. Spliced into an existing file in its own line endings, changing no line of yours; `okl doctor` says whether GitHub enforces it ([docs/AGENT-IDENTITY.md](AGENT-IDENTITY.md)). Commit it |
| `.claude/settings.json` `permissions.deny` | **in Claude Code, with `--owner`: deny rules** for the usual ways to edit branch protection or rulesets through `gh api` (REST or GraphQL) and to merge past them (`gh pr merge --admin`, the merge API). They advise the agent; the branch rule is what enforces |
| `.git/hooks/pre-push` (or your `core.hooksPath`) | **executable**; in a git repository with no okl workflow, or with `--git-hook`; runs the drift gate before a push and holds it on drift; where `"review_before_push"` is on, it then starts the review before a push, in the background, or with `"hold"` holds the push for it, and where `"review_status"` is true too, the review sets its outcome as the commit's `okl/lessons` status on GitHub; never written over another tool's hook |

`init` keeps these keys in `.okl/config.json`, so a re-run keeps its answers:

- `"repo"`: the repo's name.
- `"interests"`: the subjects this repo works in. An org lesson that has tags is briefed here
  only when it shares one. They come from `--interests`, or from the stacks `init` detects in a
  repo that has none.
- `"okl_bin"`: how the hooks run okl on this machine (the end of this page says how).
- `"ci"` and `"git_hook"`: whether `init` installs the CI workflow and the pre-push hook. Both
  are written even when they are the defaults, so a later run does not change its answer.
- `"copilot"`: present only after explicit `--copilot` or `--no-copilot`; a missing key means
  not opted in. A later plain `init` remembers a saved true or false choice.
- `"review_after_writing"`: written only when you pass `--review-after-writing` or
  `--no-review-after-writing`. Without it, the review after writing is on.
- `"owner"` and `"owned"`: with `--owner` and `--owned`, who approves changes to okl's
  owner-approved paths, and the paths you added. `okl doctor` reads them.
- `"service_url"`: with `--service`, the shared service.

Other commands keep their own keys in `.okl/config.json`. `okl connect` writes
`"service_url"` and, with `--token`, `"token"`; a config holding a token is written readable by
you alone, and `OKL_SERVICE_URL` and `OKL_TOKEN` win over both keys. `okl push` writes
`"push_url"` and, with `--token`, `"push_token"`, the service it copies the lessons to, in a
config protected the same way; no environment variable stands in for either. `okl standing` keeps
`"standing"`, and `okl on-edit` keeps `"on_edit"`. `okl init --review-before-push "<reviewer>"` writes `"review_before_push"` (`true`, or `"hold"` with
`--review-holds-push`) and `"review_cmd"`, installs the pre-push hook, and puts `ci/lesson-review.sh` in the
repo when it has none; `"review_status": true`, added by hand, has the review set its outcome as the pushed
commit's `okl/lessons` status on GitHub. The review then leaves a report nobody has read as `.okl/review-unread.md`, and the
last one read as `.okl/review-last.md`
([COSTS-AND-KNOBS.md](COSTS-AND-KNOBS.md#lesson-review-before-a-push-off-by-default)); `okl init --uninstall`
leaves that script, which is the kit's and yours to keep. The settings you add by hand (`"decision"`,
`"warm"`, `"hybrid"`, `"rerank"`, `"model_wait"` and `"review_log"`) are in [COSTS-AND-KNOBS.md](COSTS-AND-KNOBS.md).

Re-running `init` is safe: it keeps the repo name already configured here (`--repo` renames,
which stops the old `repo:<name>` lessons from briefing), upgrades okl's own files, keeps any you edited (say so
with `--force` to replace them), and merges settings without duplicating entries.

The executable ones deserve a second look before you run it: the Claude Code hooks are
shell scripts that execute automatically during agent sessions (the check hook can *block* a
task when the store is unreachable — that is the fail-closed design), and the pre-push hook
runs on every `git push` and blocks it on drift (with `--ci`, the workflow runs in your
Actions instead). All are plain text you can read first, in
[`src/okl/scaffold/hooks/`](../src/okl/scaffold/hooks/),
[`src/okl/scaffold/git-hooks/`](../src/okl/scaffold/git-hooks/) and
[`src/okl/scaffold/ci/`](../src/okl/scaffold/ci/). Nothing executes at install time; nothing
is written outside the directory you run `init` in; nothing contacts a network unless you
run `okl connect` and point it somewhere yourself.

`init` writes `.okl/config.json`. When it wires Claude Code (the repo has a `.claude/`
directory, `claude` is on PATH, or you passed `--claude`), it also installs five hooks:
a `UserPromptSubmit` hook that runs `check` on
the prompt you actually typed (or on `OKL_TASK` instead, when that is set) and puts the
briefing into the model's context (the
enforced read — it must be this event: `PreToolUse` stdout never reaches the model,
which an end-to-end test caught the hard way; it is registered with a 30-second timeout, which okl's
own waits are budgeted against, since Claude Code lets a prompt through unbriefed when the hook runs
past it; what has no limit of its own, such as loading a model or searching a very large store piece by
piece for a prompt of thousands of words, can still run past it; a timeout you set yourself is kept), and a session-end hook that blocks the first stop
of a session that changed files. It first asks for the review after writing (`okl check --change`:
check the code just written against the lessons, each in a sub-agent of its own; on by default,
`okl init --no-review-after-writing` turns it off), then one question — *did this session learn
anything worth `okl record`ing?* — so the write side of the loop gets a mechanical prompt too,
not just a convention. It asks again only at a stop with work done since it last asked, and it never blocks
twice in a row. The third runs after the
agent reads a file (`PostToolUse` on `Read`): it returns `okl check --path` for that file as
`additionalContext`, which Claude Code puts next to the read's result, before any edit. Each
lesson is briefed once a session, again only while drift marks it or after a compaction (the fifth
hook); a file no lesson governs
gets nothing; when okl cannot answer it says so in one line. REPORT §4aj measured that the
briefing arrives (5 of 5 sessions); it did not show that it changes the edit. The fourth runs
after the agent edits a file (`PostToolUse` on `Edit`, `Write`, `MultiEdit` and `NotebookEdit`).
Until you approve a check with `okl on-edit add` it returns after one read of `.okl/config.json`,
without starting okl. Once one is approved it runs `okl on-edit run` for the file: every approved
check, those of the lessons governing the file first, each with its own timeout, and a failure goes back to the
agent as `additionalContext`. It never blocks and never stamps a lesson verified. A check the edit's
budget cannot fit runs afterwards in a background process, whose queue and results okl keeps in the
working tree's git directory (`.git/okl-on-edit/` in an ordinary checkout, `okl-on-edit/` in the folder
`git rev-parse --git-dir` names in a linked worktree; never committed); the next edit hands its result
to the agent. The fifth runs when the session starts again after a compaction or `/clear`
(`SessionStart`, matchers `compact` and `clear`): a compaction replaces the briefed lessons' text in
the agent's context with a summary, while the read hook still counted them read, so it runs
`okl check --forget --session <id>` and the next read of a file a lesson governs briefs it in full
again. It never blocks; when okl cannot forget, it says so in one line, and
`OKL_DISABLED_HOOKS=read` turns it off with the read hook.

Each hook answers in JSON that Claude Code and GitHub Copilot CLI both read, since Copilot CLI runs
the hooks in `.claude/settings.json` too: what it puts in the agent's context is in Claude Code's
`hookSpecificOutput.additionalContext` and in the top-level `additionalContext` Copilot reads, and the
prompt hook and the Stop hook block with `{"decision": "block", "reason": ...}` on exit 0, which both
obey (Copilot CLI only logs an exit 2). Copilot sends the Stop hook's question back as the next prompt,
so the Stop hook leaves an empty marker in the temp folder, named by the session and a hash of the
folder and the question, and the prompt hook lets that prompt through unbriefed, once. The compaction hook runs only for a
compaction or `/clear`, since Copilot runs it at every session start
([receipt](../evals/results/e2e-20261213-copilot-cli-583/)).

**GitHub Copilot:** `okl init --copilot` merges an owned block into
`.github/copilot-instructions.md` and, where it can, registers the MCP server (see the table above). The repository
instructions guide the model to call `okl_check`; unlike Claude Code's hook, they are not a
fail-closed gate. A fresh-session check must show that the tool was actually called. This
wires local Copilot/VS Code; Copilot cloud agent and code review use repository-level MCP
settings configured separately by a GitHub administrator. The workspace launcher's `.mcp.json`
entry runs `/bin/sh`, so the current Copilot wiring is not supported on Windows. Copilot CLI reads
`.mcp.json` only from the folder it starts in: start it at the repository's root.

**Other agents (AGENTS.md):** `okl scaffold` (not `init`) writes the repo canon to both
`CLAUDE.md` and `AGENTS.md` — one content, two filenames, so Codex/Cursor/anything
reading the AGENTS.md convention gets the same rules Claude Code does (byte-identity is
test-enforced). The hooks are registered for Claude Code (GitHub Copilot CLI runs them from the
same file); other agents get the canon via AGENTS.md and the store via the MCP server (`okl mcp`).

That split matters: on Claude Code the pre-task read is *enforced* (fail-closed hook).
Copilot is instructed to perform it and exposes the MCP tool, but the session must prove
the call happened. Other agents only have the tool or shell command available. The hook scripts themselves are
plain bash reading JSON on stdin, so nothing in them is Claude-specific; what is missing
for other agents is the config that registers them, and whether the agent fires an event
early enough to matter. Codex CLI documents a `userpromptsubmit` hook, which is the right
shape; GitHub Copilot CLI runs the hooks okl registers in `.claude/settings.json` as they are
(above); Gemini CLI and Cursor have hook systems worth checking against your version; OpenCode's plugin API captures tool events but, as of this writing, no
pre-prompt event — so there the read stays a tool call rather than a gate. Verify against
your agent's current docs before trusting any of that. Wiring one up is a well-shaped
contribution — see [CONTRIBUTING.md](../CONTRIBUTING.md).

Hooks run in whatever environment the agent harness spawns — often without your venv or
pipx bin dir on PATH — so the hooks resolve the `okl` binary in layers: the `OKL_BIN`
env var, then the `okl_bin` path `init` pins into `.okl/config.json` (machine-local),
then PATH, then any `python3` that can `import okl` (`python3 -m okl`). `OKL_BIN` and
`okl_bin` hold a path to okl (spaces are fine) or `<python> -m okl`; a launcher with
arguments, such as `uv run okl`, belongs in a script they point at. If a command
resolves but cannot start (a venv `okl` whose python was removed), the check hook moves
on to the next layer. If nothing runs, the check hook blocks with install
instructions (fail closed) while the encode reminder silently disables (best-effort by
design). `OKL_OFFLINE=1` lets the prompt through anyway, and says so: the agent is told
it was not briefed and why, and you see one line saying the same.
With no shared service configured it uses a local `.okl/okl.db` — single-machine
mode, good for trying it before you deploy anything.
