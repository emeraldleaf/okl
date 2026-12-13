# E2E receipt: 2026-12-13, okl's Claude Code hooks under GitHub Copilot CLI, on #583's branch

Three headless Copilot CLI sessions in one scratch git repo set up by `okl init --claude --no-seed` from this
branch (commit 6c06068, `init.txt`). `init` pinned the released okl it found on PATH, so `okl_bin` in
`.okl/config.json` was set by hand to this branch's dev environment (`.venv/bin/python -m okl`), as in
`e2e-20261212-copilot-cli/`. One lesson was recorded: `price-guard`, "Order totals reject a negative price with a
ValueError that names the price", governing `calc.py`, with triggers and no passing check.

Each session ran as `copilot -p "<prompt>" --trust-folder --model claude-haiku-4.5 --allow-tool='write'` under
`env -i` with HOME, PATH (`/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin`, which holds no okl and no python3
that can import it), USER, LOGNAME, SHELL and TMPDIR. With no one to approve them, the agent's shell and MCP calls
were denied; file edits were allowed. Copilot CLI 1.0.125. Budget: three sessions, approved by the maintainer
before the run. Footers: "AI Credits 0 (36s)" for the first, "0 Premium (1s)" for the two blocked before any
model call.

The evidence is Copilot's own session record (`~/.copilot/session-state/<id>/events.jsonl`): each hook's input
and output (`hook.start`, `hook.end`), the user message as the model got it (`transformedContent`, where a
hook's context is a `<system_reminder>`), and each tool result. `summarise.py` printed `session-summaries.txt` (`python summarise.py <events.jsonl> <scratch dir>`; tidied for the linter after the run, and re-run on the same three records to identical output);
`s1-key-events.json` holds the key events of the first session whole. Home and scratch paths are shortened to
`~` and `<scratch>`.

## Results

| What | Evidence | Outcome |
|---|---|---|
| The prompt hook's briefing reaches the agent | `s1-key-events.json` (first `hook.end` userPromptSubmitted, first `user.message`) | **yes**: Copilot kept the top-level `additionalContext`, and the briefing for `price-guard` is the task message's one `<system_reminder>` |
| The read hook's briefing reaches the agent (Copilot's `view`, sent as `Read` with `tool_input.path`) | `s1-key-events.json` (`hook.end` postToolUse, `tool.execution_complete`) | **yes**: "Additional guidance from postToolUse hooks:" and the framed briefing, in the tool result of each view of `calc.py`. A view of the folder and of `.okl/config.json` got nothing |
| The agent acts on it | `stdout-s1-task-6c06068.txt`, `diff-s1-calc.py.txt` | it cited "the OKL briefing" and wrote the lesson's fix, `raise ValueError(f'negative price: {p}')` |
| The Stop hook holds the first stop | `s1-key-events.json` (`hook.end` agentStop) | **yes**: `decision: block`, a 4,184-character reason, the review after writing and the question. The agent then loaded the okl-review skill and reported on `price-guard` (its `okl check --change` was denied for want of approval) |
| okl's own question, sent back as a prompt, is not briefed | `s1-key-events.json` (second userPromptSubmitted pair, second `user.message`) | **yes**: the prompt Copilot sent is the reason, character for character; the prompt hook gave no output and the message has no `<system_reminder>` |
| The second stop | `session-summaries.txt` | `stop_hook_active: true`; the hook let it stop |
| okl cannot run: the prompt is blocked | `stdout-s2-failclosed-6c06068.txt`, `stdout-s3-failclosed-a0724d6.txt` | **yes**, both times: `okl_bin` pointed at a missing file, Copilot showed the reason, called no model and exited 1 |
| SessionStart | `session-summaries.txt` (sessions 2 and 3) | **found and fixed**: Copilot runs okl's SessionStart hook at every session start (`source: "new"`), though okl registers it for `compact\|clear`. On 6c06068, with okl unable to run, it told the agent "the context was compacted". a0724d6 has the hook step aside for any other source; session 3, on a0724d6, shows no output |

Also seen: Copilot fires `postToolUse` for every tool (bash, view, edit, skill), and okl's read hook answered only
for the views of `calc.py`, so the `Read` matcher holds there. The read hook briefed `price-guard` at all four
views because it has no passing check, so drift keeps marking it, which is the hook's documented behaviour.

## Claude Code, the other agent reading the same output

The hooks now give each context in both keys. Whether Claude Code accepts the extra top-level key was checked
in a Claude Code session (VS Code extension, Claude Code 2.1.346 by the session's own record; the `claude` on
PATH reports 2.1.302, but this session did not run it): its read hook was
swapped for one that answered a single file's read with
`{"additionalContext": "TOP-LEVEL-PROBE is OSPREY", "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "NESTED-PROBE is PLOVER"}}`,
and restored straight after. The read reported no error, and the session was handed "NESTED-PROBE is PLOVER"
alone. So each agent reads its own key, and neither gets the text twice. The JSON block on Claude Code rests
on Claude Code's hooks reference (https://code.claude.com/docs/en/hooks, read 2026-12-13), whose decision-control
table lists `decision: "block"` with `reason` for UserPromptSubmit and for Stop, and which says to "exit 0 and
print JSON for structured control" rather than mix that with exit codes. The same session then ran the Stop
block itself: on this branch at aa47d75, whose `.claude/hooks/stop-okl-encode.sh` blocks with that JSON on
exit 0, Claude Code 2.1.346 logged the hook's reason as a blocking error at the session's first stop
(`hook_blocking_error`, `exitCode: null`) and the session went on to answer it; its next stop, ten seconds
later, had no output and ended (`claude-code-stop-block.json`, the three events from the session's record,
home shortened to `~`). The prompt hook's block was not run in Claude Code: it would have blocked this
session's next prompt.

## Not tested here

- The edit hook with an approved check (`okl on-edit add`): this repo had none, so the hook returned before okl.
- A compaction under Copilot, and so the forget hook doing its work there.
- VS Code's Copilot agent, which its docs say reads `.claude/settings.json` too.
- `OKL_DISABLED_HOOKS=encode` under Copilot: no run set it, so that Copilot passes the caller's environment to
  its hooks (the off-switch a headless `copilot -p` run needs, since S1's printed answer was the reply to okl's
  question) is unchecked.
- `readOnlyHint` on `okl_search` and `okl_get` as Copilot code review reads it (`okl_check` carries none, since it
  writes): the suite checks the annotations the server lists.

## Cleanup

The scratch repo is in this session's scratch folder; Copilot's session records are in `~/.copilot/session-state/`.
