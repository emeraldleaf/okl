# E2E receipt: 2026-12-12, okl init --copilot in VS Code's Copilot agent host

Before tagging 0.23.0 I checked whether `okl init --copilot` gets okl's briefing to GitHub
Copilot in VS Code (Copilot chat in agent mode, which VS Code runs in its Copilot agent host).
The first run found it did not. Its MCP server never started there. The fix is #598. A second
run, from the fixed code, found Copilot calling `okl_check` before its first edit and following
the lesson it was given. Part of #57.

## Setup

A scratch repository whose `calc.py` has a `total(items)` that sums each item's `price`, with
one test. `okl init --no-claude --copilot` wired it (`init-run1.txt`, `init-run2.txt`). That
added the instruction block to `.github/copilot-instructions.md`, the launcher
`.github/okl-mcp.sh` and the `okl` entry in `.mcp.json`, and seeded 20 starter lessons. I then
recorded one lesson that governs `calc.py`: "Order totals are summed in integer cents, never
float dollars", which says to keep prices as integer cents and to test a sum that floats get
wrong. Run 1's store holds it as `n_ec64b509a3c7` (recorded 00:38Z, before that run), and run 2's
fresh repository holds it as `n_d336019ab224`.

Each run was one new chat in VS Code, model claude-sonnet-4.6, given the same task: "Add an
optional discount_percent argument to total() in calc.py, and a test for it." Run 1's prompt
had one more line, "Allow the tool calls if VS Code asks."

The agent host log's times are local (UTC-7). The transcripts' times are UTC.

## Run 1: the server never started

- **The failure.** The agent host started the `okl` entry four times (18:10 to 18:43, session
  `e97059d8`), and it failed each time before the MCP handshake:
  `no .github/okl-mcp.sh in the repository at or above /` (`agenthost-okl-lines.log`).
- **The same entry worked from a terminal.** `mcp_smoke.py` starts the entry with the workspace
  as its working directory and calls `okl_check`; it got a briefing naming the cents lesson
  (`mcp-smoke-run1.txt`).
- **The cause, from a logging probe** in place of the entry (`probe-start-lines.txt`). The agent
  host starts the server with the workspace as its physical working directory, but it passes
  on its own `PWD=/`, and no `CLAUDE_PROJECT_DIR`. The entry init wrote
  (`mcp-entry-run1.json`) took the folder from `$PWD`, so it searched from `/`. The probe
  also logged the environment. That part is not kept here.
- **The fix, checked in the agent host before it was a PR.** The entry was changed to start
  from `pwd -P` (`mcp-entry-fixed.txt`). The agent host then connected (18:46:48, session
  `c8049feb`) and reached ready at 18:46:50 (session `069ac83a`).
- **What Copilot did, with no okl tools** (`transcript-run1-no-okl.md`): it viewed both files,
  edited, and ran the tests. Its `total()` returns `subtotal * (1 - discount_percent / 100)`, a
  float (`run1-change-no-okl.diff`). The lesson was in the store, but nothing could brief it.

## The fix

PR #598 (merged as 4488a27, the commit tagged v0.23.0): the entry and the launcher take the
folder from `pwd -P`, never from an inherited `PWD`. Tests cover a stale `PWD=/` for both,
and the fixed entry's search was run under sh, bash, dash, zsh and ksh.

## Run 2: from the fixed code

A fresh scratch repository, initialized from #598's code (`init-run2.txt`), with the same
lesson. okl here was the okl checkout at that commit, which reports 0.23.0; the published
0.23.0 is the same code. The smoke check briefed the lesson from a terminal
(`mcp-smoke-run2.txt`).

- **The server connected** in the agent host at 19:52:50 (session `c6328b9b`).
- **okl_check was Copilot's first call.** Its first batch was `okl_check` with the task
  alongside views of the two files (02:53:42Z). The briefing came back 10.6 s later and named
  the cents lesson (`transcript-run2-with-okl.md`).
- **The edits came after the briefing** (02:54:21Z). Copilot said the lesson applied, and its
  `total()` returns `s * (100 - discount_percent) // 100`, integer arithmetic
  (`run2-change-with-okl.diff`).

## What this shows, and what it does not

- **One chat each, not an A/B.** Run 1 had no okl because the server failed, not by design. The
  prompts differ by one line. This shows that the wiring reaches Copilot in the agent host,
  and that once it did, Copilot read the briefing before editing. It does not measure how often
  a briefing changes Copilot's code.
- **Only the task was passed.** The instructions ask Copilot to call `okl_check` with the
  repository-relative paths before reading or editing files. Run 2's call passed the task
  alone, and the task's words found the lesson. Copilot's read is instruction-guided: nothing
  makes it call `okl_check`, and a chat that does not call it is not briefed.
- **The test does not hold the lesson.** The lesson says to test a sum that floats get wrong.
  Run 2's test (prices 60 and 40, 10% off, 90) passes under the float version too, though
  Copilot's summary says it would catch float arithmetic. The `//` also floors a fractional
  cent, which the lesson says nothing about.
- **The smoke ignored its paths.** `mcp_smoke.py` passes `paths`, but `okl_check`'s argument
  is `path`, so the smoke's briefing came from its task words alone. It shows the server
  starts from the entry and answers, and nothing about path matching.
- **The log lines are cut** after each status; the rest of each line is the same detail as
  JSON.

## Files

| file | what it holds |
|---|---|
| `init-run1.txt`, `init-run2.txt` | `okl init --no-claude --copilot` output for each scratch repository |
| `mcp-entry-run1.json` | the `.mcp.json` entry init wrote before the fix |
| `mcp-entry-fixed.txt` | the entry's command after the fix, as tried in the agent host |
| `mcp_smoke.py` | the terminal smoke check: starts the entry, lists tools, calls `okl_check`. Tidied for this repo's lint after the runs, with the same calls, and it now sets `OKL_BRIEFING_LOG=0`, since a smoke's briefing reaches no agent (the runs logged theirs, into the scratch repositories' own stores only); re-run on run 2's repository, it prints `mcp-smoke-run2.txt` unchanged |
| `mcp-smoke-run1.txt`, `mcp-smoke-run2.txt` | its output for each repository |
| `probe-start-lines.txt` | the probe's working directory, `PWD` and `CLAUDE_PROJECT_DIR` at each start |
| `agenthost-okl-lines.log` | every line of the agent host log about the `okl` server, from the first failure to run 2 |
| `transcript-run1-no-okl.md`, `transcript-run2-with-okl.md` | each session's user message, tool calls and results, and replies, from the agent host's session record; a reply's link to a scratch file is written as its text and target, so the link check does not follow it |
| `run1-change-no-okl.diff`, `run2-change-with-okl.diff` | the change each session made |
