# What okl costs, and how to turn it down

Part of okl's documentation; the [README](../README.md) is the short version. The headline numbers and the receipt are in the README's "What it costs"; this page has what `okl init` writes, every knob, how to turn parts off, and the opt-in architecture review.

**In your repo:** `okl init` writes `.okl/` (config, the local database, a `.gitignore`
covering both) and, when it wires Claude Code, five hook scripts plus their registration. In a
git repository it also installs a pre-push hook that runs the drift gate (`--no-git-hook`
skips it). `--ci` installs `.github/workflows/okl-verify.yml`, which runs the gate on every
PR, instead of the hook, and `--no-ci` leaves it out; `init` records both choices in
`.okl/config.json` (`"ci"` and `"git_hook"`), so a later run keeps them. A hook or workflow
an earlier `init` installed stays: `--no-git-hook` and `--no-ci` only stop `init` installing them, and
`okl init --uninstall` removes them. GitHub Copilot is opt-in: `--copilot` (recorded as
`"copilot"`) adds okl's block to `.github/copilot-instructions.md` and, where Claude Code's
entry is not there to share, `.github/okl-mcp.sh` with its `.mcp.json` entry.
CI has no store of its own (the local one is gitignored), so give it one: once a lesson
governs files, commit `okl-drift.json` (`okl verify` refreshes it; `okl export --drift`
writes it; a snapshot of the rules drift reads, no lesson bodies), or set the
`OKL_SERVICE_URL` secret. Without either, the step warns "Drift not checked" rather than
passing as if it had. Do not commit a snapshot holding zero rules: CI reads a configured
store that checked nothing as broken, and fails.
Not on GitHub Actions? The gate is one command; [Getting started §4](GETTING-STARTED.md#4-run-the-drift-gate-without-github-actions)
covers GitLab, Azure Pipelines and the pre-push hook.
`okl scaffold` is separate and optional — nothing installs it unless you ask.

## The knobs, cheapest first

```bash
okl check --task "..." --format actions   # imperatives only, about half the size
okl check --task "..." --format json      # the raw result, for scripts
okl check --task "..." --format hook      # what the Claude Code hook prints: the briefing plus
                                            #   the one-line notice you see (OKL_QUIET=1 drops it),
                                            #   the briefing also in the key Copilot CLI reads
okl check --task "..." --limit 3          # fewer records; the briefing says how many it trimmed
okl check --task "..." --decision calibrated  # only what is shown in full: no one-line list
okl check --task "..." --decision floor   # every match by the word floor, in full, up to --limit
okl init --interests "python,security"    # drop records tagged for stacks you do not use
```

- **`--format actions`** is the single biggest saving and loses the least: you keep every
  "when you see X → do Y" and drop the explanatory prose.
- **`--limit N`** caps how many records are drawn on: per piece, for a task over 40 subject
  words, which is searched in pieces. The full briefing reports how many it trimmed;
  `--format actions` does not, so a short actions list can hide a miss without saying so.
- **`--decision`** is how candidates become a briefing. The default, `tiered`, shows in full
  at most five lessons that share three subject words with the task (or two rare ones) in
  their title, symptom, aliases and triggers, and names the rest of what matched in a line
  each, up to `--limit`. `calibrated` is the first tier alone, the smallest briefing; `floor`
  shows up to `--limit` that share two words, all in full. On real prompts against a real
  store, the default reached 102 of 115 applying lessons, the floor 90 and `calibrated` 38,
  at a median of 721, 1,424 and 113 tokens a prompt before the briefing's marks, which add
  about 5% ([RETRIEVAL.md](RETRIEVAL.md)). Give your
  own lessons triggers (`okl triggers`, or `/triggers` in Claude Code) so they reach the first tier.
  `"decision"` in `.okl/config.json` or `OKL_DECISION` sets it for every check.
- **`--warm on`** adds what a lesson means to the words it shares, from a model `okl warm start`
  keeps loaded in a local process (EmbeddingGemma-300m, int8; the `warm` extra; `okl warm index`
  once per local store, whose briefings then embed the lessons recorded or changed since, as many
  as their wait for the model allows, saying any they left; a shared database needs it again after
  its lessons change, and a briefing the model answers says how many it lacks). On real held-out prompts it showed 46 applying
  lessons in full against 38; it adds a median of 141 ms to a prompt (2026-12-22, with no new lesson
  to embed; a briefing after new lessons spends up to 5 s more embedding them, half of `model_wait`). It holds
  about 1.6 GB of memory from startup (it runs one inference before it serves), so by default it
  runs only for a local store whose lessons `okl warm index` has embedded, and a shared database
  uses it with `"warm": true`; `"warm": false` or `OKL_WARM=0` turns it off, and `okl warm stop`
  keeps it off until `okl warm start`, `index` or `serve`. It runs apart from any editor or session
  and exits after 4 hours with no request; the next prompt starts it again.
  It applies to a local store's calibrated and tiered checks,
  not to a shared service or `--decision floor`. When the model does not answer in time, or answers
  with something okl cannot read, the briefing is the usual one; `--format json` says why in `warm_unavailable`, and counts in `warm_unindexed` the
  lessons recorded or changed since the index that the briefing could not embed in its time, or, on a
  shared database, where no briefing embeds them, all of them
  ([REPORT §4z](../evals/REPORT.md)). In Claude Code the status line under the prompt says so too. Where
  `"warm": true` turns it on, the okl your hooks run lacks the extra and no warm server is
  answering, `okl doctor` exits 1 and names that okl (found as the hooks find it: `OKL_BIN`, the
  pinned okl, `okl` on PATH, then `python3 -m okl`), and `okl init` says it as it pins one: left
  unsaid, every briefing there used word search alone. While a server another okl started is
  answering, doctor says the pinned okl cannot start one again, and exits 0; it also says when the
  model is on and was stopped with `okl warm stop`.
- **`"model_wait"`** in `.okl/config.json`, or `OKL_MODEL_WAIT`, is how many seconds into a briefing
  its local models may still start work: 10 unless you set it. The warm model's embedding of new
  lessons and its reading of a long prompt get half each; the hybrid index's embedding of new
  records and `--rerank` get what is left. What has started is finished (loading a model, one rerank); then
  the briefing goes on without the rest, and okl tells you what was left out (`--format json` has it too; the text your agent reads does not). Lower it for a faster prompt. Claude Code cancels the prompt hook at its timeout
  (30 seconds unless you set another), a briefing's other waits included; `okl doctor` exits 1 when they no longer fit. A shared
  service reads only `OKL_MODEL_WAIT`, and allows 3 seconds without it, since its client waits 5 for an answer.
- **The Claude Code prompt hook takes two of these from the environment**: `OKL_BRIEFING_LIMIT=N`
  becomes `--limit N`, and `OKL_BRIEFING_COMPACT=1` sends only the action list, ending with how
  many matched lessons it left out. They are for a model with a small context window; see
  [Small context budgets](SUBAGENTS.md).
- **What the briefing's search reads**: all of it. The Claude Code prompt hook hands okl the whole
  prompt in a private temporary file (`okl check --task-file`), and a task over 40 subject words is
  searched in pieces of up to 40, cut only between words, each briefed as a task of its own and the
  results merged, so a lesson named only late in a long prompt is found. The briefing says how many
  pieces it searched. A piece with no word of three or more characters names no subject and is not
  searched; the briefing names its words as left out. An okl older than the hook gets the first 2,000 characters, and its briefing
  says how much it searched (the hook passes the prompt's whole length as `OKL_PROMPT_CHARS`).
- **What the hook's briefing shows in full**: Claude Code shows a hook's text to the agent only up
  to about 10,000 characters; past that the agent sees a 2 KB preview and a file path. So the prompt
  and file hooks fit their briefing to 9,500 bytes: every matched lesson is named, the best shown in
  full while they fit, every other one by one line (its id and title, or its id alone when even
  titles would not fit), and the briefing says how many of each, to read with `okl show <id>`. Past
  some 500 matches, when even the ids would not fit, it names the best while they fit and counts the
  rest. In a terminal and in `--format json`, `okl check` stays complete.
- **`interests`** is the one to reach for on a mature shared store. Tags filter
  inclusively — an org record passes when it is untagged or shares any one tag with your
  interests, so declaring `python` keeps out a record tagged only `dotnet`, but not one
  tagged `dotnet,security` when you also declared `security`. Only a record's
  `applies_to` excludes by stack. `okl init --interests` keeps the list as `"interests"` in
  `.okl/config.json`.
- **Standing lessons** are named on every task briefing in the repo, one line each, whatever
  the task says. `okl standing add` and `remove` choose them, at most ten, and keep them as
  `"standing"` in `.okl/config.json`. A lesson the briefing already names is not repeated, and a
  file briefing gets none. `OKL_STANDING=0` leaves them out.
- **Scope records `repo:` rather than `org`** when a lesson is local. Org scope is a claim
  that every project in the organization should see it, and it costs every project's
  budget to be wrong about that.

## Turning parts off

`OKL_BRIEFING_LOG=0` stops okl logging which lessons each briefing showed, the log
`okl metric` reads to report exposure. The log keeps the time, the repo and the lesson ids,
never the task: a briefing's task is usually your prompt.

`OKL_QUIET=1` keeps the briefing but hides the one-line *okl · briefed …* notice. Switch a
hook off by name with `OKL_DISABLED_HOOKS=briefing` (the pre-task read),
`OKL_DISABLED_HOOKS=encode` (the end-of-session question), `OKL_DISABLED_HOOKS=read` (the
lessons briefed when the agent reads a file, and the hook that lets them be briefed again after a
compaction), `OKL_DISABLED_HOOKS=edit` (the lesson checks
after an edit), or several, comma-separated. The edit hook costs one read of `.okl/config.json`
an edit until you approve a check with `okl on-edit add`, which keeps each approval there under
`"on_edit"`: the lesson's id and a hash of its command and expected output. After that, it costs
the approved checks' own run time, at most 30 seconds each and 50 an edit
(`okl on-edit run --timeout` and `--budget`). A check the budget cannot fit is not run at that edit,
and the agent is told which, beside the edit; it runs right after in the background, with its whole
timeout, one check at a time, and its result goes to the agent with the next edit's checks (`okl
on-edit later` shows it sooner). What an edit hands the agent fits the same 9,500 bytes as a briefing:
longer, the agent gets its first lines and the path of a private file holding all of it. That costs the check's own run time again, beside the agent's work;
the queue and its results live in the working tree's git directory (`.git/okl-on-edit/` in an
ordinary checkout; in a linked worktree, `okl-on-edit/` in the folder `git rev-parse --git-dir`
names; with no git, beside the config), never in the commit tree. `OKL_ON_EDIT_BACKGROUND=0` keeps such checks out of the background: they then run
only at an edit with time to spare (CI runs a lesson's check only where its tests do).
`okl on-edit add --quick` offers only the checks whose last passing run took 10 seconds or less
(`--under N` to choose another limit, above 0 and up to 30). A check never timed costs one run of
it to time, with `okl reverify --untimed`, which shows the commands and asks first. While no check
is approved, `okl on-edit` and `okl init` count the quick ones, reading each lesson's check log once,
on a local store only: about 17 ms on okl's own store, 48 ms on a made-up store of 1,000 lessons and
231 ms on one of 5,000, growing with the number of lessons that carry a check.
**Set `OKL_DISABLED_HOOKS=encode` for headless runs (`claude -p`, CI agents, scripts):**
print mode emits only the final message, and a blocked stop makes the reply to "what did
we learn?" that final message — the answer you asked for is then only in the transcript.
Hooks inherit the caller's environment, so the variable set on the `claude` command is
enough (`evals/REPORT.md` §10). The
pre-task hook is the read side and the Stop hook is the write side, and they are
independent — running the read without the write is a reasonable way to start, and turning
off `encode` is the usual choice beside a tool whose own Stop hooks already run.

Nothing is load-bearing on the hooks: `okl check` and `okl record` work from the terminal,
from CI, and through the MCP server whether or not any hook is installed.

To remove okl from a repo: `okl init --uninstall` (add `--dry-run` to preview). It removes
the five hook scripts, their exact entries in `.claude/settings.json`, okl's `.mcp.json`
server, `.github/workflows/okl-verify.yml` with the `.github/okl-version` pin beside it, its
pre-push hook, okl's block in `.github/copilot-instructions.md` (the file too, if it held
nothing else) and `.github/okl-mcp.sh`, and with `--owner` okl's CODEOWNERS block and its deny rules — and nothing
else: another tool's hooks in the same events stay, a file
you edited is kept and named, and `.okl/` (your store) is never touched; delete it yourself
if you mean to. Nothing outside the repo was ever written.

The five Claude Code hook scripts, the MCP launchers, the pre-push hook and the CI workflow
each carry a `# okl-fingerprint:` line, the hash
of the rest of the file (okl's Copilot block carries one as an HTML comment inside the block;
settings and `.mcp.json` are merged entry by entry instead). That
is how `init` and `--uninstall` tell an untouched okl file (of any fingerprinted version:
upgraded or removed freely) from one you edited. Files installed before 0.7 carry no
fingerprint, so unless one is byte-identical to the current version, `init` keeps it and
`okl init --force` is what upgrades it. `init` keeps an edited file unless you pass
`--force`; `--uninstall` always keeps it. There is no local state, so this works the
same for a teammate who cloned the repo. okl never writes through a symlink: a hook,
settings or workflow path that is a link, or sits under one, is refused and named.

## The review after writing (on by default)

The Stop hook asks the agent, before it finishes a session that changed files, to run
`okl check --change` and check the code it wrote against the lessons
([REPORT §4at](../evals/REPORT.md)). Work in another worktree of the repo counts when that worktree had a
commit or an uncommitted edit in the last hour, and the hook names it, since an agent working there leaves its own checkout
untouched. `okl init` installs the steps as the `okl-review` skill too; `okl init --no-review-after-writing` turns it off and
`okl init --review-after-writing` turns it back on (`init` records the choice as
`"review_after_writing"` in `.okl/config.json`), and `OKL_REVIEW_AFTER_WRITING=0` (or `1`)
decides for one session.
The cost is the list: every lesson in scope, one line each, about 270 bytes (roughly 60 tokens) a lesson, so about 80 KB
for 300 lessons, plus the lessons the agent then opens with `okl show` and a sub-agent for each one it checks. It is
read at the first stop after a change, and again at a later stop with work done since: a commit made here, or, once
an hour has passed, an uncommitted edit. So a long session pays for more than one. What the agent commits while it answers, or while the checks it started still run, starts no
repeat. A repeat names the commit okl last
asked at, where that review was answered, and `okl check --change <commit>` lists only what changed since. The hook tells okl when that was in `OKL_ASKED_AT`, so that
every worktree with work since then is named. Until 0.27.0 a session was asked
once, whatever it did afterwards (#391). Nothing is cut, because in id order a cut would drop lessons at
random. A list longer than about 24,000 characters comes in pages, each short enough to
arrive whole, and page 1 names the command for each further one (`okl check --change --page N
--of <fingerprint>`; a page of a review whose lessons, which of them govern a changed file, or the
steps page 1 prints changed since page 1 is refused).
Claude Code saves a command's output past about 30,000 characters by default to a file and shows
the agent 2 KB of it. In 23 of 86 measured review sessions the list came back cut that way, and
in 7 of the 49 that never handed the right lesson on, its line never reached the agent; all 7
failed (REPORT §4bk). okl calls
no model for this; the agent's own turns are the cost. Measured on
20 of this repository's changes with 280 lessons in scope (REPORT §4au), one review took a
median of about 170,000 tokens, nearly all of them cached context the session re-reads, about
$0.21 at API prices and 43 seconds. That cost, and a catch rate below the bar §4au set, kept it
off by default until 0.17.0. Since §4ay the agent checks each lesson it picks in its own fresh
sub-agent (in Claude Code on Sonnet, the model it was measured with, so its checks do not run on
a larger session model; the session itself still runs on its own), which costs more again: in that test, ten lessons asked one at a time took about
seven times the cost and six times the time of a single pass. With the agent choosing its own
lessons (REPORT §4az, receipt `review-e2e-20261111-1543.json`), a session with the review cost
$0.73 API-priced on average and a median of 214 seconds, and passed in 0.2 of its sessions (5 of 25,
on 2 of the 5 past bugs tested), against none for the earlier one-pass review: short of the bar for
turning it on. Checking the ten in turn in one session would cost a single pass, but the agent then
gave the lesson the change broke a one-line verdict (REPORT §4bg, a first look), so the review keeps a
sub-agent per lesson. It has been on by default since 0.17.0, and its gain has since been measured
on 43 graded past bugs of this repository (REPORT §4bj, receipt `review-graded-20261116-0321.json`): a session with
the review cost $0.85 API-priced on average and a median of 281 seconds, against $0.10 and 108 seconds
with none, and passed 0.267 of its sessions against 0.023, a gain of 0.244 (95% interval 0.14 to 0.36),
just under the 0.25 set in advance, with an interval that includes it. On the 31 bugs whose lesson was
written before the change the gain was 0.145. Since the gain fell under that bar, the default rests on
my judgement that a missed lesson costs more than these sessions do. Turn it off if the cost matters
more to you. The reasoning, its gap and what would reverse it are in
[the decision record](decisions/2026-11-15-review-after-writing-on-by-default.md).

### How many lessons the review checks

Every lesson the change could break, with no set number (`relevant`), unless `"review_pick"` in
`.okl/config.json` says otherwise (`OKL_REVIEW_PICK` for one session; any other value is refused). Until
REPORT §4bt the review picked ten: a cap chosen for cost, not a measured number, and in fewer than half of
§4bj's sessions was the lesson the change broke among the ten, so most reviews never checked it. On
REPORT §4bt's 43 past bugs of this repository (receipt `uncapped-pick-20261210-0937.json`), a relevant pick
held the lesson the change broke 0.767 of the time against 0.721 for ten, and checked a median of 19
lessons (at most 37), so a review makes about twice ten's checks; the gain in reach read inconclusive. A
whole number picks that many. `all` picks none out: every lesson in scope gets its own check, one fresh
sub-agent each, 307 checks a review on that store, for a catch whose gain over ten also read
inconclusive. The review before a push reads the same setting unless `LESSON_REVIEW_PICK` says otherwise.

### The log of what the review did

In Claude Code, the Stop hook also logs the review, so the default can be judged on real sessions: at
each stop after the first it runs `okl recap --log-review`, which reads the session's transcript and
its sub-agents' under `~/.claude/projects` and writes a row for each review the session asked for or
ran to your store (ids, paths, counts, hashes, model names and a verdict word for each lesson; no code,
command line or session text). `okl recap --reviews` reads
the rows back, with a review's tokens as the work (input, output, cache creation) and its cache reads
said apart: a call re-reads the session's whole context, so a short review shows millions of cache
reads that cost far less than the work. No model is called. While the log is on, the review asks the agent for
one thing more: to end its last message with a line of the lessons it checked under four words, broken, held, no
bearing and unknown (`okl check --change` prints how; any agent is asked, and only a Claude Code session can be
read back). That line is the agent's own report of its checks, and
a lesson it leaves out is unknown, never held. The review also names the change it read by an id that stays the
same once the work is committed, so the reviews of one change, in the session and at a push, can be set side
by side (#605). It is the change as the review first read it: an edit made since, a fix the review asked for
included, makes another change with another id. The line costs the agent an id for each lesson it checked, and
naming the change costs a few git commands, dropped if one takes over 20 seconds. The other cost is time at the stop: the hook
waits for it. Timed as a full process (`evals/review_log_time.py`, receipt
`evals/results/review-log-time-20261115-0848.json`), the largest real transcript on my machine, 569 MB,
took about 0.9 seconds. The hook cuts it off at about 5 seconds, so a slower read costs a missed row,
never a held stop. Where the review after writing is off for the repo,
nothing is logged. To keep the review and drop only the log, set `OKL_REVIEW_LOG=0` for a session, or
`"review_log": false` in `.okl/config.json` for the repo (the environment wins; any other value is
refused). A directory never set up with `okl init` is never logged, even with a store URL exported.
The row goes wherever the store is: a shared database named by `OKL_DATABASE_URL` receives it, and a
shared service (`OKL_SERVICE_URL`) is refused.

## The planning contract (opt-in, a prototype)

Nothing runs it by itself: you or your agent start the `okl-plan` skill before a feature
(`okl init` installs it). It costs what the review's list costs, once a plan: `okl check --plan`
lists every lesson in scope one line each, ordered by the words it shares with the feature's
mechanisms and paged the same way (`okl check --plan --page N --of <fingerprint>`), plus the lessons
the agent opens with `okl show` and the turns it takes to write the contract with you. okl calls no
model. The contract is a file per branch in the main checkout's `.okl/contracts/`, which okl's
`.gitignore` keeps out of git. Where one exists, the review after writing lists its lessons first and
checks each one too, on top of the ones it picks (`review_pick`), one fresh context each: a contract of five lessons
adds about five checks to the review. The review before a push
(`ci/lesson-review.sh`) does not read the contract yet. Whether the contract catches more than the
review alone is not measured yet (#546).

## Architecture review in CI (off by default)

The kit ships a reviewer that reads a PR diff against your encoded rules and fails the
build on a must-fix finding. It is **off unless you ask for it**, and it is not tied to any
vendor. Set the `REVIEW_CMD` repository variable to any CLI that reads a prompt on stdin:

```bash
gh variable set REVIEW_CMD --body "claude -p --model sonnet"   # Claude Code CLI, installed on the runner
gh variable set REVIEW_CMD --body "ollama run qwen2.5-coder"   # local model, no API cost
gh variable set REVIEW_CMD --body "llm -m gpt-4o"              # any other CLI
```

Two things worth knowing:

- **In CI, the runner needs the CLI and a credential.** The scaffolded job does not install
  whatever `REVIEW_CMD` names, and if that command is not on the runner's PATH the step
  skips with a soft pass. Install it in the workflow and give it the secret it needs (the
  job passes `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` through when set). Your personal
  Claude Code login does not reach a hosted runner.
- **Run locally, `claude -p` needs no separate API key.** It authenticates with the Claude
  Code login you already have. Verified headless with `ANTHROPIC_API_KEY` unset.
- **Locally you do not need this at all.** The reviewer is a subagent
  (`.claude/agents/architecture-reviewer.md`); ask your agent to run it on your changes and
  it costs nothing beyond the session you are already in. The CI job exists for the case
  where no human and no agent is in the loop — a PR nobody reviewed.

Unset, the step prints one line saying it is off and exits 0. Every other gate in the kit is
deterministic and free, except the lesson review below; the two that call a model are the two
that are opt-in.

## Lesson review in CI (off by default)

`ci/lesson-review.sh` runs the review after writing on a pull request: one call picks every lesson
the change could break (`LESSON_REVIEW_PICK`), then one fresh call checks each, so **about twenty
model calls a run**, four at a time (`LESSON_REVIEW_PARALLEL`), at REPORT §4bt's median. It uses the same
`REVIEW_CMD`, and the kit's workflow runs it only when the `LESSON_REVIEW` repository variable is
also `on`:

```bash
gh variable set LESSON_REVIEW --body on
```

It reports and blocks nothing unless `LESSON_REVIEW_BLOCKING` is `1`: how often a check in CI
raises a false alarm is not measured yet. Set `LESSON_REVIEW_DEADLINE` below your CI step's
timeout, so a run with slow calls still writes its report. On a runner it reads okl's bundled packs, since the lessons you record stay in your gitignored `.okl/`.
When `OKL_SERVICE_URL` is set it reads that service instead: your shared store, or a copy of your
lessons that `okl push` keeps ([DEPLOY.md](DEPLOY.md#or-keep-the-local-store-and-push-a-copy-for-ci)).
Run on your machine, from the checkout or one of its worktrees, it reads your whole store:

```bash
REVIEW_CMD="claude -p --model sonnet" bash ci/lesson-review.sh
```

## Lesson review before a push (off by default)

The same review, where the work is: from git's pre-push hook, on the machine that holds your
whole store. In Claude Code, the Stop hook asks a session for the review after new work, and the agent
can still skip it; a push is once per change, whatever wrote it. Turn it on with the command that
reviews, which reads a prompt on stdin:

```bash
okl init --review-before-push "claude -p --model sonnet"
```

init records it (`"review_before_push": true` and `"review_cmd"` in `.okl/config.json`), installs
the pre-push hook, and puts `ci/lesson-review.sh` in the repo when it has none; it says when a
hook or a script already there cannot run the review. `okl init --no-review-before-push` turns
it off. A pre-push hook of another tool runs it with one line, which holds the push on exit 1 alone:
`REVIEW_CMD="..." bash ci/lesson-review.sh --before-push || [ $? -ne 1 ] || exit 1`.

- **It runs in the background, and the push goes at once.** Held for the review, every push of a
  new change waited about five minutes. The report is kept (`last-report.md` in the repository's
  git directory). When it reports a broken lesson, or could not check one, it is also shown at
  your next push, and okl adds it to your agent's next briefing, once. A report not yet read is
  never written over: the next one is added under it, each under its branch's name. It is never
  written, read or shown through a symlink: a repo can commit a link where the report goes.
- **Every run keeps what it found.** Each run before a push that called the model adds one line to
  `runs.jsonl`, in the same folder: the run's id (the change's record keeps it too, so `okl recap
  --reviews` pairs them), the branch, the commits, what the pick read the change as and the
  lessons it picked, and for each lesson checked its verdict, file, line and the checker's finding,
  with the lessons left unchecked and why. Each check is kept as it answers, so a run that ended
  unfinished, held the push, got no verdict, failed or was stopped keeps what its calls answered,
  since they were paid for: a signal starts no more calls and lets the ones under way answer, and a
  second ends the run at once. It stays on your machine and okl never sends it anywhere; `okl recap
  --reviews` says how many of the reviews in full kept their findings. The review in CI keeps no
  line.
- **A usage limit ends the run's calls.** The first call that fails saying it hit a usage, rate or
  credit limit starts no further one: what answered before it stands, and the lessons it did not
  reach are named not checked and checked at the next push. With `all`, some 307 calls a review,
  the run would otherwise go on spending or being refused.
- **A branch is reviewed in full once.** Its first push costs one call to pick and one per lesson
  picked, every lesson the change could break unless `LESSON_REVIEW_PICK` says otherwise, so about
  twenty calls at REPORT §4bt's median, four checks at a time (`LESSON_REVIEW_PARALLEL`). A later push of the same branch checks again only the lessons that review reported broken
  or could not check: a call each, and none once nothing is left. `bash ci/lesson-review.sh` reviews the whole
  change again whenever you ask. New code in a later push is not picked over again; CI's review
  still reads every push.
- **It reviews what is pushed:** the commits since the base, never an uncommitted edit or a
  scratch file. A push of some commit other than the checked-out one is not reviewed.
- **Once per change.** A change already reviewed is not reviewed again, and a second push while a
  review of it is running starts nothing. A change counts as reviewed only when every lesson
  picked for it got a verdict and the report was kept or shown: a lesson whose check failed or
  timed out is checked at the branch's next push, and pushed again as it is, the change is
  checked for those lessons alone. What it remembers is kept in the repository's git
  directory, shared by its worktrees.
- **What it has reported can be read back.** `okl recap --reviews` ends with a tally from those
  records: the changes reviewed in full in this clone, the second looks, how many reviews reported
  a lesson broken, and the lessons reported broken most often, each marked where no check of its
  own proves it. That list is where to look for the next lesson worth a scripted check. A lesson
  counts once per change reviewed in full, and a count is the checker's verdict, not a confirmed
  break. The records are this clone's: another clone, and the review in CI, keep their own.
- **It can hold the push, if you ask.** `okl init --review-before-push "<reviewer>"
  --review-holds-push` (`"review_before_push": "hold"`) runs it in the foreground: the push waits,
  and is refused once when a lesson is reported broken. Fix it and push, or push again as it is:
  the same change is never held twice, so a false alarm costs one push and no flag. It stops after
  480 seconds (`LESSON_REVIEW_DEADLINE`), so the push returns. How often it raises one is not
  measured yet.
- **It never holds a push it could not review.** No reviewer, no script, a model that does not
  answer, or a fault in the review itself: it says LESSONS NOT REVIEWED, exits 2 ("did not run"),
  and the push goes. okl's hook hands it the okl it resolved, so it runs from a git client that
  has no `okl` on its PATH.
- **It can put its outcome on the pull request, if you ask.** CI's review reads only the bundled
  packs, since your own lessons stay on your machine; this review reads them all. With
  `"review_status": true` in `.okl/config.json`, it sets the `okl/lessons` commit status of the
  commit pushed, on GitHub, with `gh` signed in as you: `success` when the review ran, with its
  counts ("10 lessons checked, picked from 233: 1 broken, 8 held, 1 with no bearing"), or when a
  later push of the branch had nothing left to check, which it says ("No new review: ..."); and
  `error` when it could not run or checked nothing. A broken lesson does not fail it, since how often the
  checker reports a lesson broken that holds is not measured yet; the report says which. The
  commit is not on GitHub until the push ends, so a process of its own waits for it, up to 600
  seconds (`LESSON_REVIEW_STATUS_WAIT`), and keeps what happened in `status.log` beside the
  report. A push held for a broken lesson sends no commit and gets no status; pushed again, the
  change already reviewed gets one. A commit amended while its review runs gets its status when
  that review ends. Require `okl/lessons` in your branch's protection rules, and a
  push that skipped the hook leaves its pull request waiting. The status is set from your machine,
  so anyone who can push can set one by hand: for one author that is enough, for a team it is a
  claim and not proof. It sends the state, the counts or a fixed reason, never a lesson's text, its
  id or the change. `okl init` says when the hook or the review script it kept is from before the
  status, so the setting would do nothing, and the hook says so at a push. Only a push to GitHub (or to the GitHub Enterprise host `GH_HOST` names) gets one.
- **One push:** `OKL_REVIEW_BEFORE_PUSH=0 git push` skips it, `=1` runs it in the background and
  `=hold` in the foreground, whatever the config says, and `git push --no-verify` skips the whole hook.
  `OKL_REVIEW_STATUS=0` or `=1` decides the commit status for one push.

## The semantic arm (`--hybrid`), off by default

Measured in REPORT §4q and not made the default. Turning it on costs a 131 MB static model on
disk (`pip install 'observed-knowledge-ledger[hybrid]'`, then `okl embed` once online), about
0.8 s per prompt for the model load (the hook runs `okl check` as a new process each time; with
numpy the search takes about 4 ms at 10,000 records and 24 ms at 50,000, after reading the
vectors out of the store in 15 ms and 80 ms; on a local store it also reads every record's text, to
find those recorded or changed since, a cost that grows with the store as that read does), and one vector
per record in the store, built by `okl embed` and kept current by each hybrid briefing on a local store,
which embeds the records recorded or changed since for as long as `model_wait` allows and tells you how many it
left (all of them on a shared database, or a copy that `okl push` keeps: a briefing never writes those). It buys one more
paraphrased task in eight finding its lesson on the held-out set, nothing on tickets or bug
reports, and one record more on two of six short prompts. Before it, the two free arms did
more: a `symptom` on every lesson and `aliases` in your team's words (`docs/LOAD-YOUR-RULES.md`,
items 7 and 8). It briefs a record found by meaning alone only under `--decision floor`; under
the default it can only reorder what clears the line. Past roughly 100,000 vectors the search needs an approximate index; the
retrieval ADR names that tier and its trigger.

When the hybrid search cannot run, the briefing is the full-text one and okl tells you why on each prompt
(`hybrid_unavailable` in the JSON). For a model file that is damaged it names the folder to delete, after which
`okl embed` fetches the model again.

## The second stage (`--rerank`), off by default

Measured in REPORT §4t and not made the default. It costs a 92 MB ONNX cross-encoder
(`pip install 'observed-knowledge-ledger[rerank]'`, then `okl embed` once online caches it under
`$XDG_CACHE_HOME/okl/models`, which is `~/.cache/okl/models` unless you set that variable, or
under `FASTEMBED_CACHE_PATH` when you set it; the temp directory fastembed would use by default
is pruned by the OS), about 0.5 s per check with the model loaded and 0.9 s for a process's first call (the hook runs
`okl check` as a new process each time, so each check pays the load), and nothing in the
store. A long prompt is searched in pieces of up to 40 subject words and each is reranked, so the time
grows with the prompt, up to `model_wait`; the pieces after that keep the first stage's order, and
okl tells you for how many. When a cached file is missing or damaged the first stage's order stands and `okl check` says how to
repair it (`rerank_unavailable` in the JSON): `okl embed` fetches a missing file, and exits 2 on a
damaged one until you delete the folder it names. It reorders the first 24 candidates by how well each record answers the task. On the
held-out set that moved one paraphrase into the briefing and one bug report out, left the
precision prompts' counts unchanged, and the pre-registered falsifier fired. The relevance
floor still decides what is briefed, on words and cosine, because the cross-encoder's scores
on records of one to three sentences do not separate a lesson from chat filler.
