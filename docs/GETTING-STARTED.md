# Getting started with okl

okl keeps what your codebase has learned — its conventions, the decisions made on purpose,
the mistakes already made once, and the claims its docs make — and puts the relevant ones
in front of supported coding agents before every task. An entry you prove carries a check you choose, and
the drift gate (before each push, or in CI) flags it when the files it governs change.

This guide gets you from nothing to that loop working, then shows the two habits that make
it pay off: **adding to the canon as you build a feature**, and **putting your docs in the
canon so a change to what they describe is flagged**. Every command here was run, in this order, in a fresh
repository. The running example is a small service called `shop`.
Starting from an empty folder instead, with no CI, linters or tests yet? [Set up a repository
from scratch](FROM-SCRATCH.md) builds those first, for Python, .NET or TypeScript.

---

## 1. Set up (about 10 minutes)

### Install the CLI

```bash
pipx install 'observed-knowledge-ledger[mcp]'
```

The PyPI name differs (PyPI refuses `okl` as confusable with `oki`); everything you type
afterwards is `okl`.

Needs Python 3.11+ (and git for drift). Tested on macOS and Linux. **Windows is untested**: the core
should work, but the Claude Code hooks likely need fixes there
([#85](https://github.com/emeraldleaf/okl/issues/85)).

### Wire the repository

From the root of your repo:

```bash
okl init --repo shop --dry-run   # lists every file it would write, and what it detected
okl init --repo shop
```

- `--repo` names this repo in the store. A later `okl init` keeps this name; pass `--repo`
  again only to rename, which stops `repo:<old>` lessons from briefing here.
- **It detects your stack** from the files every stack keeps (`*.csproj`/`*.sln`,
  `package.json`, `pyproject.toml`/`requirements.txt`), at the root or up to two folders down,
  so a monorepo's `app/web/package.json` counts (`node_modules/`, virtualenvs and build output
  do not), and sets this repo's *interests* —
  the subjects its briefings cover — to that stack plus `security` and `method`. To choose
  your own, pass `--interests` from this list: `agent-safety data-quality dotnet
  eval-integrity frontend geospatial messaging method prose python python-rag react
  retrieval-design security`. A later `okl init` keeps the list you have, so a subject that
  became a default after you set it never joins: `okl init` and `okl doctor` say how many
  org lessons the list keeps out of your briefings, and which default subjects it lacks.
- **It fills the store** with 20 starter lessons that hold on almost any codebase (web
  security, CI, docs, verification) plus the bundled packs for your stack, so your very
  first prompt is briefed. `--no-seed` leaves it empty.
- `init` wires Claude Code when the repo has a `.claude/` folder or `claude` is on your
  PATH (`--claude` forces it, `--no-claude` skips it). It writes `.okl/` (config and the
  local store, gitignored), five hooks in `.claude/hooks/` registered in
  `.claude/settings.json`, `.mcp.json`, and a git pre-push hook that gates drift
  (`--ci` installs a GitHub Actions workflow instead, unless an earlier `init` already
  installed the hook, which stays; `--ci --git-hook` gives both).
- GitHub Copilot wiring is opt-in: only --copilot, or a later plain init after --copilot was saved, enables it. `--no-copilot` records the opt-out and removes OKL's
  instruction block. It adds an owned block to
  `.github/copilot-instructions.md` that calls `okl_check` for the task and relevant paths,
  and, only when no existing `okl` entry points at a live launcher, registers the MCP server
  in `.mcp.json` (with the `mcp` extra; not under okl's Claude Code plugin, whose server is
  Claude Code's alone: init says so). This is instruction-guided, not a fail-closed
  Claude Code prompt hook: a fresh Copilot chat must visibly run `okl_check` before you rely on it.
  This local wiring is for Copilot in VS Code. Copilot cloud agent and code review need the
  equivalent MCP server configured by a repository administrator in GitHub settings. GitHub
  Copilot CLI also runs the hooks okl registers for Claude Code in `.claude/settings.json`, where
  init wired Claude Code too ([below](#using-another-agent)).

**Prefer the Claude Code plugin?** Install it *before* `init` — `/plugin marketplace add
emeraldleaf/okl`, then `/plugin install okl@okl` — and `init` leaves the hooks to the
plugin. The plugin's hooks do nothing in a repo that has not run `okl init`, so installing
it for your user does not disturb your other projects.

### Add your first rule of your own

The starter lessons are generic. What makes okl pay is what only your codebase knows. Open
your agent in the repo and tell it one convention this codebase already has:

> Record an okl rule for this repo: order lookups are always scoped to the signed-in
> customer, because order ids are sequential. Governs app/orders.py.

The agent records it through okl's `okl_record` MCP tool — any agent that speaks MCP has
it — or by running `okl record`. In Claude Code, `/record` drafts the lesson, shows it to
you and records it once you confirm. Section 2 shows what a good lesson contains and the CLI
underneath.

To start from what the code already does rather than from memory, run
`/seed-from-codebase` (Claude Code): the agent reads the repo and proposes cited lessons
into a file you review before importing anything (`okl scaffold .` adds it outside the plugin). `okl seed`
lists more bundled packs; `okl seed <name>` imports one.

Already have rules files, ADRs, standards or specs? [Load your rules](LOAD-YOUR-RULES.md)
walks through importing them (`/seed-from-docs` in Claude Code, its prompt file with any
other agent), proving the ones that govern code,
and keeping them current.

### Check it works

```bash
okl check --task "add an endpoint that returns an order for the signed-in customer"
okl doctor
```

You should see a briefing that leads with **FIX:** lines, your own rule among them. In
Claude Code you will also see one line per prompt, like *okl · briefed 9 lesson(s): Missing
ownership scope check…; …* — that is okl telling you what it put in front of the agent
(`OKL_QUIET=1` turns it off). If the store is empty or nothing matched, see the step above. `okl doctor` reports other agent-memory tools that would collide with okl's hooks, and
flags okl wired twice (plugin and project hooks) and a warm model that is turned on where the
okl your hooks run cannot load it, says when a slow briefing could outlast Claude Code's prompt hook,
and counts the lessons a vector index lacks.

### Commit the wiring

Stage only what `init` wrote: it names each file as it writes it, and `git status --short`
lists them. A path it did not write stops `git add` with a pathspec error, and nothing is staged.

```bash
# Claude Code (init wired it):
git add .claude
git add .mcp.json                         # when init registered the MCP server (the [mcp] extra)
# GitHub Copilot alone (okl init --no-claude --copilot):
git add .github/copilot-instructions.md
git add .mcp.json .github/okl-mcp.sh      # when init registered Copilot's MCP server: the .mcp.json
                                          # entry runs that launcher, so a clone needs it
# Claude Code and Copilot: the Claude Code lines, then
git add .github/copilot-instructions.md   # Copilot shares Claude Code's .mcp.json entry
# Under okl's Claude Code plugin, init writes no hooks and no .mcp.json: with --copilot, stage
# .github/copilot-instructions.md alone.
# Any setup: with --ci, .github/workflows/okl-verify.yml and .github/okl-version; with --owner,
# the CODEOWNERS init named (.github/CODEOWNERS, unless one already existed elsewhere).
git commit -m "Wire okl"
```

With git's default hooks folder, the pre-push hook lives in `.git/hooks`, which git never
commits: each clone gets it when someone runs `okl init` there. If `core.hooksPath` names a
folder inside the repo, init installs it there instead, and whether it is committed is up to
that folder.

Not `.okl/`: it holds the local store and machine-specific paths, and `init` gitignores it.

From now on you prompt the wired agent as usual. In Claude Code the hook injects the
briefing; in Copilot the repository instruction tells the agent to call `okl_check`, and
the tool result appears in the conversation.

### Using another agent

The store, the CLI, the MCP tools and the CI drift gate do not depend on Claude Code.
Claude Code gets fail-closed per-prompt hooks and an end-of-session question. GitHub
Copilot gets an owned repository instruction plus, where it can, workspace MCP registration:

```bash
okl init --copilot
```

Start a new Copilot chat in VS Code and ask for a small task. Confirm that `.github/copilot-instructions.md`
is discovered and that `okl_check` runs before the work. If the tool call is absent, fix
discovery or invocation before treating the session as briefed. Instructions guide Copilot;
they do not guarantee compliance or replace tests.

In VS Code, select the **Copilot** Session Target. VS Code's
[MCP server setup guide](https://code.visualstudio.com/docs/agent-customization/mcp-servers#_choose-a-configuration-destination)
and [MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration#_configuration-file)
document workspace-root `.mcp.json` as the native shared workspace destination. In the
reference dated December 9, 2026, the experimental
`chat.mcp.workspaceRootConfig.enabled` setting is needed only to offer that destination in
the guided **Add Server** flow; an existing workspace-root `.mcp.json` remains available
when the setting is off. `okl init` does not write `.vscode/mcp.json`, which VS Code treats
as the deprecated Local harness format. The `.mcp.json` entry runs the launcher through `/bin/sh`, so
this Copilot launcher is not supported on Windows yet.

**GitHub Copilot CLI.** Start `copilot` at the repository's root. It reads `.mcp.json` only from the
folder it starts in, so started in a subfolder it has no okl tools
([receipt](../evals/results/e2e-20261212-copilot-cli/)). Where `okl init` also wired Claude Code,
Copilot CLI runs the same hooks from `.claude/settings.json`, and its agent reads what they say: the
prompt hook briefs each prompt and blocks it when okl cannot brief, the read hook briefs each file
a lesson governs as the agent views it, and the Stop hook asks what was learned
([receipt](../evals/results/e2e-20261213-copilot-cli-583/)). Copilot sends that question back as the
next prompt, and the prompt hook, which runs on every prompt, leaves it unbriefed. A `copilot -p`
run in a folder it does not trust skips the repository's hooks and MCP servers: pass
`--trust-folder`, or trust the folder in an interactive session first. Once it runs the hooks, the Stop
hook's question replaces a `copilot -p` run's printed answer, as it does `claude -p`'s, so a headless run sets
`OKL_DISABLED_HOOKS=encode`; that Copilot passes the variable on to its hooks has not been run yet. The
edit hook and the hook for a compaction have not been run under Copilot. `okl init` brings the hooks you
have not edited up to date; one you edited is kept as it is, and init names an edited prompt, Stop or read
hook that does not answer Copilot CLI (`okl init --force` replaces it).

With another MCP-capable agent (Cursor, Codex, Gemini CLI…):

1. Register okl's MCP server in that agent's config — the command is `okl mcp` (stdio).
   It exposes `okl_check`, `okl_record`, `okl_update`, `okl_retire`, `okl_get` and
   `okl_search`.
2. Add one line to the agent's instruction file (`AGENTS.md`, `.cursorrules`…): *Before
   each task, call `okl_check` with the task description and follow what it returns. When
   we learn something worth keeping, record it with `okl_record`.*

That gives the same briefing and recording, triggered by the instruction file instead of a
hook. Agents without MCP can run `okl check --task "…"` and `okl record` as shell commands.

---

## 2. Add to the canon as you build a feature

The store is only as useful as what you put in it. The habit is small: **when something is
worth not relearning, record it the moment you learn it.** Here is one feature, start to
finish — adding discount codes to `shop`.

### Before you start

Just prompt. In Claude Code, the pre-task hook runs `okl check` on what you typed and puts the matching
lessons in the agent's context. To see what it will get, run it yourself:

```bash
okl check --task "add discount codes to checkout"
```

### While you build: say it, and your agent records it

You will not type most lessons. The moment something is worth not relearning — a choice
made on purpose, a convention the agent just broke, a bug you just fixed — say so in the
session:

> That's a decision: discount codes are single-use per customer, because reuse was
> abused in the 2025 pilot. Record it.

> Record a rule: discount amounts are computed server-side, never taken from the request.
> It governs app/checkout.py.

> Record the rounding bug we just fixed so it doesn't come back.

The agent turns each into a lesson with okl's `okl_record` MCP tool, or with `okl record`
if it has no MCP. In Claude Code, `/record` does the same with a checklist: it drafts from
the conversation, shows you the draft, and records it only when you confirm.

**When the agent stops** in Claude Code, if the session changed files, the Stop hook asks:
*did this session learn anything worth recording?* A failure, a rule, a decision, or a fact the agent had to look
up, such as how a service really behaves. It lists commands that failed during the
session as candidates, and the lessons the session touched: the ones it was briefed on most
often, and the ones whose governed files it changed. For each, the agent can say it still
holds, or propose a correction (`okl update`) or retirement (`okl retire`) for you to
approve. That question is the safety net for the lessons nobody stopped to say out loud;
answer it, or say explicitly that nothing was worth keeping. It is asked again, in short, only when
the agent stops with work done since: a commit made here (one pulled or merged in does not count), or,
once an hour has passed, an uncommitted edit.

**The review after writing** (on by default): in Claude Code, once a session has changed files,
the Stop hook first asks the agent to run `okl check --change` and check the code it wrote
against the lessons. The command lists the files changed since the main branch, committed or
not, and every lesson in scope one line each, those governing a changed file first. The agent
says what its code does, picks every lesson the change could break, with no set number (`review_pick` in
`.okl/config.json` can set one, or `all`, [COSTS-AND-KNOBS](COSTS-AND-KNOBS.md)), and checks each
one on its own in a fresh sub-agent on Sonnet, the model it was measured with, asking it first to
list every path the lesson's rule covers (REPORT §4bl), and fixing only what breaks one. In a pilot on five real past
bugs, asking each lesson of a fixed list of ten on its own reached a pass rate of 0.72, against
0.08 when the same ten were given together as a list (REPORT §4ay, receipt `replay-one-20261111-1355.json`);
with the agent choosing its own ten, the review passed in 0.2 of its sessions (5 of 25, on 2 of the
5 bugs) against none for the earlier one-pass review (REPORT §4az). Asking the ten in turn in one session, instead of a sub-agent each,
did not work: the agent gave the lesson the change broke a one-line verdict (REPORT §4bg, a first
look). On 43 graded past bugs it passed 0.267 of its sessions against 0.023 with no review, a gain
of 0.244, just under the 0.25 set in advance, with an interval that includes it, and 0.145 on the bugs
whose lesson was written before the change, at about 8.7 times a session's cost (REPORT §4bj). okl calls no model for it. It is on by
default because I judge a missed lesson to cost more than the review does. It has been measured on
one repository only ([REPORT §4at](../evals/REPORT.md)), the list costs about 60 tokens a lesson,
and each lesson checked is a sub-agent session. After new work it is asked for again, with the commit to
review from, so that only the new work is read. Where okl cannot list the change yet, as in a repo with
no branch to compare with, it says so, and asks for the review at the first stop where it can. Turn it
off with `okl init --no-review-after-writing`, or for one session with `OKL_REVIEW_AFTER_WRITING=0`.

**The planning contract** (opt-in, a prototype): before a feature, ask your agent to plan it
against the lessons (the `okl-plan` skill, which `okl init` installs; any agent can follow
`okl check --plan`). The agent writes the feature's mechanisms into the branch's contract, a file
in `.okl/contracts/` that is never committed, and `okl check --plan` lists every lesson ordered
by the words it shares with them. The agent picks the lessons the feature could break, writes how
it could break each and the check that would show it held, and you approve the contract before
any code is written. The review after writing then checks those lessons first, before its usual
ten. Whether that catches more than the review alone is not measured yet (#546).

In Claude Code, okl also keeps a log of what that review did, so the default can be judged on real
sessions. At a later stop of the session, the Stop hook reads the session's transcript and its
sub-agents' (under `~/.claude/projects`), silently and for no more than about five seconds, and writes
a row for each review to your store, one per time the hook asked for it and one for each review the agent ran without being asked:
whether it was asked for and ran, how many of its pages came
back when it came in pages, which lessons each sub-agent
checked, whether it edited anything in the repository and which files, the tests it ran, which change the
review read (a hash), the verdict your agent reported for each lesson, and the tokens
and time it took, counted from the review's command to the next prompt you typed, or the stop after the
last of its sub-agents has reported. No code, no command line
and no text from the session is stored, only ids, paths, counts, hashes, model names and a verdict word for
each lesson. The store is your
local file unless `OKL_DATABASE_URL` names a shared database, and then the rows go there.
`okl recap --reviews` reads the rows back, and ends with the review at a push where that runs: the changes it
reviewed in this clone and the lessons it reported broken most often, from the records it keeps in the git
directory. An edit after a check means the review acted on that lesson,
not that it caught a break, and the log cannot tell which. It covers Claude Code sessions only:
another agent leaves no transcript okl can read. It writes nothing where the review after writing is
off, and `OKL_REVIEW_LOG=0` (or `"review_log": false` in `.okl/config.json`) turns just the log off.

### What a good lesson contains

Whoever writes it, you or the agent, a lesson is one record. Check the draft for these:

| Field | What it is | Example |
|---|---|---|
| type | **Decision** (made on purpose), **Rule** (a convention), **Defect** (a bug fixed) | Rule |
| id | a short stable key for a new lesson; the briefing shows it in brackets, and `okl update <id>` refines the lesson later | `discount-server-side` |
| symptom → fix | what an agent would see or do that should trigger it, and what to do instead — this is the line the briefing leads with | "a request body carries a discount amount" → "accept only the code; compute totals on the server" |
| files | the code it governs; lets the drift gate (the pre-push hook, or CI) notice when that code changes | `app/checkout.py` |
| scope | `repo` stays here; `org` reaches every repo sharing your store — only for lessons true anywhere | repo |

Leave `applies_to` unset unless the lesson is false off one stack; unset is the safe
default. Tags come from the list in section 1. Other types you will reach for: **Gate** (an
automated check, linked to what it catches with `okl link <gate-id> CATCHES <defect-id>`),
**Tombstone** (a retired name that must not come back), **Retraction** (a claim withdrawn).

### How hard to enforce it

Every lesson reaches the briefing. Beyond that, pick the softest level that holds — the
agent proposes one when it records, and you can overrule it:

| The lesson… | Enforcement | How |
|---|---|---|
| is useful context for some tasks | briefing only | nothing more to do |
| governs specific code | watched for drift | give it `files`, prove it with `okl verify`; when that code changes, the briefing marks it STALE and the drift gate (before the push, or in CI), if installed, fails |
| rests on something outside the repo (a vendor's API, a published standard) | watched by the clock | give it `--ttl-days 90`, say, and a check with `okl verify`; that long after its last passing check it is STALE in the briefing and at the gate, until `okl reverify` passes |
| has been broken before, or is costly when broken | build-breaking | a test or CI check that fails the build — a sterner lesson will not stop a repeat |
| is needed in every session, whatever the task | always-on | a line in `CLAUDE.md` / `AGENTS.md` — rare |

Move a lesson down the table only when it earns it: one that keeps being broken gets a
check, not a longer paragraph.

### Underneath: the CLI

Everything above ends up as an `okl record` call. You can run it yourself — in scripts, in
CI, or when you know exactly what you want:

```bash
okl record --type Rule --scope repo --id discount-server-side \
  --title "Discount amounts are computed server-side, never taken from the request" \
  --symptom "a request body carries a discount, amount or total field" \
  --body "cause: a client can send any amount it likes" \
  --fix "accept only the code; look the discount up and compute totals on the server" \
  --trigger "the order total is wrong when the client sends its own discount" \
  --trigger "add a promo code field to checkout" \
  --files "app/checkout.py"
```

`--trigger` (repeatable) is a phrasing of a moment the lesson applies, in a developer's own
words: the request or error that led to it first. The briefing finds a lesson by its title,
symptom, aliases and triggers ([how](RETRIEVAL.md)), so `okl record` says so when you give none.
With `--files` it also prints the `okl verify` command to run next: until a check passes,
drift reports the lesson as never verified, so a drift gate goes red on it.
`--alias` (repeatable) is a short phrase a developer uses when the lesson bites ("session
lost"), indexed like the symptom. `--applies-to` names the stacks the lesson is valid for,
comma-separated, or `any`: an `org` lesson that names stacks is left out of a repo whose
interests name none of them. Leave it unset, as above, unless the lesson is false off that stack.

The same record from a Decision needs only `--type Decision`, `--title` and a `--body`
starting `why:`. To correct a lesson later, change only what is wrong:
`okl update discount-server-side --fix "..."` keeps everything else, including its proof
(changing `--files` clears the proof until the check passes again: `okl reverify`), and
`okl show discount-server-side` prints the whole lesson, with how often its check has
passed and failed (every `okl verify` run is kept). On `okl update`, `--alias` and
`--trigger` replace the lesson's list with the ones given (`--alias ""` clears it), and
`--applies-to ""` clears its stacks. Recording an existing id again
is refused (`--replace` overwrites it entirely). There is no delete command, on purpose:
a lesson that turns out wrong or replaced is retired with a reason, and kept
(`okl retire discount-server-side --reason "..." [--by <new-id>]`).

If a lesson is built on another, say so: `okl link <rule-id> ENCODES <decision-id>`. When you
retire the decision, okl names the rules built on it, and the briefing marks each one until you
settle it: retire the rule too (`--obsolete` or `--by` unless it was wrong), link it to the replacement, or, once you have checked or corrected
it to stand on its own, remove the link with `okl link <rule-id> ENCODES <decision-id> --remove`.

### Store records vs. CLAUDE.md / AGENTS.md

Your agent's instruction file (`CLAUDE.md`, `AGENTS.md`, `.cursorrules`…) is loaded into
every session in full, so keep it to the few
rules that are always relevant. Everything that matters only for some tasks belongs in the
store, where the briefing picks the relevant lessons for each prompt and CI can check them.
When you are about to add a paragraph to that file, ask whether it should be a lesson
instead. It usually should.

Some things belong in neither. A procedure (how to release, migrate or set up) is read
whole and in order, so it goes in a skill, runbook or script. Formatting and style go to a
formatter or linter, which enforces them on every line. An open bug goes in your issue
tracker until it is fixed; the lesson comes after. Secrets never go in the store: it is
shared, and its lessons are copied into agent context.

### Prove it: a lesson is verified by running a check

A lesson counts as verified when a check actually ran and passed. The easy way is to ask
your agent in plain words: *"prove the discount-server-side lesson"*, or after a change,
*"re-check the stale okl lessons"*. It reads each lesson, finds or writes a test that fails
when the lesson is broken, runs it, and records the result.

Underneath, that is one command with three parts:

| Part | What it is | Where it comes from |
|---|---|---|
| the lesson's id | `discount-server-side` | the `--id` it was recorded with; the briefing and `okl drift` show it in brackets |
| `--run` | a command that fails if the lesson is broken, usually a test | a test that already exists, or one written for the lesson |
| `--expect` | a word that appears in the output when it passes | `passed` for pytest |

```bash
okl verify discount-server-side \
  --run "pytest -q tests/test_checkout.py" --expect "passed"
```

Not sure what to run? `okl verify <id>` on its own shows the lesson, the files it covers and
the tests that already mention them, and stamps nothing. If none does, that is a search
miss, not proof: a test can cover a lesson by driving the command without naming its files.
Look before writing a new check, or hand both jobs to your agent.

`okl verify` stamps the lesson only if the check exits 0 and, when you give `--expect`, its
output contains that text. Give it: exit 0 alone can come from a check that ran nothing. The command is stored as the evidence, so the next time the lesson goes
stale, `okl reverify` re-runs it with no parameters. `okl record --verified` is refused, since
it would mark a lesson verified without running anything. A stamp can still arrive without a check,
from a seed pack or a shared service's API; drift and the briefing then say no check is behind it.

### Run lessons' checks after the agent's edits (opt-in)

A proven lesson can also run its check while the agent works. In Claude Code, after each edit inside
the repository, a hook runs every check you approved, those of the lessons governing the edited file
first, and hands a failure straight back to the agent, beside its edit; a pass says nothing. Every
approved check runs, not only those of the file's lessons, because a lesson's files say where it was
found, not everywhere it holds: a rule whose check CI runs carries none (#39), and a lesson tied to
one file can be broken in another. Tied to files only, the hook would have run few of the checks that
catch real breaks ([REPORT §4bf](../evals/REPORT.md)). For a check CI runs, this finds the break while
the agent is still working rather than at the push. Only checks you approve run, because each
command comes from the store, and on a shared store other people wrote some of them:

```bash
okl on-edit                                # the approved checks, and the ones that could be
okl on-edit add discount-server-side       # shows the command, asks, then runs it on each edit
okl on-edit add --quick                    # the checks whose last passing run took 10 s or less
okl reverify --untimed                     # times, once, the checks never timed; shows them and asks
okl on-edit remove discount-server-side
```

Approve checks that finish in a few seconds and need nothing but the checkout: each gets 30
seconds and one edit gets 50 in all, inside the 60-second timeout okl registers the hook with,
and a check that runs out of time is stopped (on macOS and Linux, with the processes in its
group) and reported as not judged. A check the edit's budget cannot fit is not dropped: it runs in
the background right after, with its whole 30 seconds, and its result goes to the agent with the
next edit's checks; `okl on-edit later` shows it sooner (`OKL_ON_EDIT_BACKGROUND=0` turns this off).
To find the quick ones, `okl verify` and `okl reverify` keep
how long each run took, and `okl on-edit add --quick` lists the lessons whose stored check last
passed in 10 seconds or less (`--under N` for another limit above 0 and up to 30, such as 2.5),
each command with its time, and approves them on one yes, each still pinned to its command. It
leaves out a check that failed its last run, and lists apart, by id and title, one never timed
(every run before okl kept times), which `--quick` never approves. `okl reverify --untimed` re-runs
those checks once to time them, after showing them and asking like any reverify; each that passes
is re-stamped, so commit `okl-drift.json` afterwards, as the command's last line says. While
nothing is approved, `okl on-edit` and `okl init` say how many checks are quick (not over a shared
service, where working it out would ask the service once per lesson). Runs at the edit are not
timed or logged. If a lesson's stored command changes, for instance
after `okl verify` with a different `--run`, it stops running until you approve it again. The
hook stamps nothing: a lesson is still verified only by `okl verify`. Another agent's own hook
can call `okl on-edit run <file>`. A check catches only what it tests: a break of the same rule in
a form the check does not look for passes it, and so does removing the check
([REPORT §4bf](../evals/REPORT.md)). Whether a failing check at the edit changes what an agent
writes has not been measured yet ([#435](https://github.com/emeraldleaf/okl/issues/435)).

### Commit, in this order

1. Commit the code change.
2. Re-check the lessons whose governed files you touched: `okl reverify` lists each one's
   stored check and, once you confirm, re-runs them (`--yes` skips the question).
3. If CI gates drift, commit `okl-drift.json`, which `okl verify` / `okl reverify` keep up
   to date.

`okl-drift.json` is what CI's drift gate reads (your store is not in git). Where `okl init
--ci` installed the GitHub workflow, `okl verify` creates it the first time a lesson with
`--files` is verified — commit it then. Until a lesson governs files there is nothing to
snapshot, and CI warns "Drift not checked" — expected. With no workflow, `okl verify`
writes no snapshot, so none sits untracked; for another CI, run `okl export --drift` once
and commit it, and `okl verify` keeps that committed copy current.

---

## 3. Put your docs in the canon, so a change to what they describe is flagged

A README, an architecture doc or a diagram is a set of claims about code. When the code
moves, the claims go stale and nothing says so. okl cannot read a paragraph and judge it —
but it can hold a claim to a check. The pattern:

> **A doc claim is a Rule that governs both the doc and the code it describes, verified by a
> check that fails if the claim is false.**

Govern **both** files: then editing either one re-opens the question.

### Example: the README documents a flag

The README says `shop serve --port` exists. Record that claim against the README and the
code that defines the flag, with a check that fails if either side stops matching:

```bash
okl record --type Rule --scope repo --id doc-readme-serve-port \
  --title "README's 'shop serve --port' matches the real CLI" \
  --symptom "a README command or flag that the CLI no longer has" \
  --fix "update the README in the same change as the CLI, then re-verify" \
  --files "README.md,app/cli.py"

okl verify doc-readme-serve-port \
  --run "bash -c 'grep -q -- \"shop serve --port\" README.md && python3 -m app.cli serve --help | grep -q -- --port && echo DOC MATCHES CODE'" \
  --expect "DOC MATCHES CODE"
```

Now, when anyone edits `README.md` or `app/cli.py`:

```bash
okl drift
# OKL drift: 1 rule(s) may be stale (source changed after verification):
#   • [doc-readme-serve-port] README's 'shop serve --port' matches the real CLI
```

Locally, at the pre-push hook, and in CI if you added it (from the committed snapshot),
that stays red until the check passes again, or the files are put back as they were
when it last passed. `okl reverify` re-runs the stored check: if
it passes, commit the refreshed `okl-drift.json` if your repo keeps one; if it fails, the doc or the code is wrong, and you fix whichever is.

### Writing checks that mean something

- **Test the claim, not the words.** "The README contains `--port`" passes forever. "The
  README says `--port` *and* the CLI accepts `--port`" fails the day they disagree.
- **Prefer checks that fail on the bad state:** run the documented command, compare a
  documented number with the one the code produces, grep code for what an architecture doc
  says must never happen.
- **Existing tests are often the best check.** An architecture decision ("handlers never
  import the database module") is usually one test away from being provable.

### Diagrams and orphaned docs

`okl scaffold .` adds repo gates you can run in CI (`bash gates/run-gates.sh`): broken
internal links, docs or images nothing links to, and retracted claims or retired names
reappearing. For a diagram, record a Rule that governs the diagram's source and the code it
depicts, exactly as above — and if a diagram states numbers, generate it from the system
rather than drawing it by hand.

### What this does not do

okl does not read your docs and decide they are wrong. A claim nobody wired to a check is
not watched — which is exactly how docs drift in a repo that uses okl everywhere else. Wire
the claims that would hurt most if they were wrong: install steps, commands, flags, security
statements, architecture rules, published numbers.

---

## 4. Run the drift gate without GitHub Actions

`okl init --ci` writes a GitHub Actions workflow, but the gate itself is one command:

```bash
okl drift --gate --snapshot okl-drift.json
```

It exits **0** when nothing has drifted, **1** when a lesson's governed code changed since
its last check or its time limit ran out (fail the build), and **2** when it could not check at all, for example when
no `okl-drift.json` is committed yet. Run it in any CI, or with no CI at all.

### Any CI system

Four things matter, whichever CI you use:

1. **Full git history in the checkout.** The gate compares each lesson's governed files at
   the commit its check passed at with the same files now. A shallow clone does not have
   that commit, so the gate falls back to comparing commit times, and in a clone with one
   commit every file looks freshly changed: okl's own `main`, cloned with `--depth 1`,
   reports all 15 of its lessons stale, and a full clone reports none (measured
   2026-10-06 at `4f830b9`).
   GitHub: `fetch-depth: 0`. GitLab: `GIT_DEPTH: 0`. Azure Pipelines: `fetchDepth: 0`.
   Jenkins: leave shallow clone off.
2. **Merge commits, not squash or rebase.** Squash and rebase replace the commits a check
   passed at with new ones, so main cannot find them, falls back to times, and goes red
   right after a green PR. This is a repository setting, not a CI one.
3. **The committed `okl-drift.json`**, or a shared store through the `OKL_SERVICE_URL` and
   `OKL_TOKEN` environment variables. Without okl's GitHub workflow, `okl export --drift`
   writes the first snapshot; once it is committed, `okl verify` keeps it current.
4. **Python 3.11 or newer** (0.8.9 is the last release for 3.10). Pin okl to the version you run locally, so a new release
   cannot change the gate under you. `okl --version` prints it from 0.8.0; on 0.7.9
   and earlier, `pip show observed-knowledge-ledger` (or `uv tool list`)
   does.

GitLab CI:

```yaml
okl-drift:
  image: python:3.13
  variables:
    GIT_DEPTH: 0
    OKL_VERSION: "0.26.0"   # the version you run locally
  script:
    - pip install "observed-knowledge-ledger==$OKL_VERSION"
    - okl drift --gate --snapshot okl-drift.json
```

Azure Pipelines:

```yaml
steps:
  - checkout: self
    fetchDepth: 0
  - task: UsePythonVersion@0
    inputs:
      versionSpec: "3.13"
  - script: |
      pip install "observed-knowledge-ledger==0.26.0"
      okl drift --gate --snapshot okl-drift.json
    displayName: okl drift gate
```

On GitHub, a self-hosted runner can run the same workflow without using your Actions
minutes.

The GitLab and Azure snippets follow those systems' documented settings but have not been
run there yet. The shallow-clone result above was run as shown, and the hook below is tested
through a real `git push`: a clean push goes through, a drifted lesson blocks it, and a repo
with no store pushes. If one needs a change on your CI, an issue or PR is welcome.

### The default: a pre-push hook

In a git repository, `okl init` installs a git hook that runs the gate against your local
store before every push. It is the default wherever okl's GitHub workflow is not installed:

```bash
okl init                     # the pre-push hook, and no GitHub workflow
okl init --ci --git-hook     # both: the hook warns early, CI is the gate nobody can skip
okl init --no-git-hook       # neither, if you gate drift some other way
```

The hook runs `okl drift --gate` and holds the push when lessons have drifted (exit 1). Where you turn it on (`okl init --review-before-push "<reviewer>"`), it then reviews the change against your lessons in the background, a branch in full at its first push, and shows the report at your next push; `--review-holds-push` holds the push for it.
When nothing could be checked (no store yet, or no lesson governs a file) it says so and lets
the push through. It goes where git runs hooks, so a `core.hooksPath` set by Husky or a similar
tool is honoured. If a pre-push hook is already there, okl leaves it alone, even with
`--force`, and prints the one line to add to it:

```bash
okl drift --gate || [ $? -ne 1 ] || exit 1
```

Later `okl init` runs remember the choice and upgrade the hook; `okl doctor` says whether it is
installed, and `okl init --uninstall` removes it. The hook finds `okl` the way the Claude Code
hooks do (`OKL_BIN`, then the path pinned in `.okl/config.json`, then `PATH`), so a GUI git
client that lacks your shell's `PATH` still runs it.

A local hook is an early warning, not a merge gate: each developer installs it themselves,
`git push --no-verify` skips it, and a teammate without it is not checked. On a team, keep
a CI gate as well.

---

## When something is off

| You see | It means | Do |
|---|---|---|
| `OKL: not configured: no .okl/config.json here or in any parent directory…` (exit 2) | Nothing names a store here: a fresh clone, or the wrong directory. A git worktree uses its main checkout's `.okl/config.json`, even inside another folder that has one, so in one this means neither the checkout nor a folder above has one | Run `okl init` here, `okl connect <url>`, or set `OKL_DATABASE_URL` |
| `okl init: this is a git worktree of <checkout>…` (exit 2) | okl in a git worktree already uses its main checkout's config and store; a store of the worktree's own would start empty | Run `okl init` in the checkout it names. Nothing needs setting up in the worktree: okl and the hooks there use the checkout's |
| `OKL: okl cannot open <folder>…` (exit 2), and prompts are blocked | This repo's `.okl` folder is closed to the user okl runs as, so okl cannot tell which store and settings are yours, and uses no other repo's in their place. `OKL: okl cannot read <file>…` is the same for the `config.json` in it | Give yourself access to the folder or the file (`ls -ld .okl .okl/config.json` shows who owns each), or run okl as its owner |
| `okl · this worktree holds N lesson(s) in a store of its own…` | The repo commits its `.okl/config.json`. Up to 0.25.0 okl then kept a separate, empty store in each git worktree; it now uses the main checkout's, and these lessons were recorded in the old one | `okl doctor` names them and prints the command that reads one. Record again the ones that matter: the old store goes when the worktree does |
| `OKL: git could not say whether it tracks <file>…` (exit 2) | In a git worktree with a `.okl/config.json`, git's answer decides whether that file is the repo's committed one, and so the main checkout's, or the worktree's own | Mend what git says in the brackets, then run it again |
| Prompts are not briefed | this repo has no `.okl/config.json`; the hooks step aside | run `okl init` here |
| A prompt is blocked with "OKL CHECK DID NOT RUN" | okl is set up here but could not brief the prompt; the message says why | fix the cause, or start the session with `OKL_OFFLINE=1`, which lets prompts through and tells the agent each one was not briefed |
| "okl: not briefed (OKL_OFFLINE=1)" on each prompt | `OKL_OFFLINE=1` is set and okl could not brief the prompt; the agent was told it has no briefing | fix the cause the line names, then start a session without `OKL_OFFLINE` |
| `claude -p` or `copilot -p` prints the answer to "what did we learn?" | the Stop hook replaced the printed answer | run headless sessions with `OKL_DISABLED_HOOKS=encode` (not yet run under Copilot CLI) |
| CI warns "Drift not checked" | no `okl-drift.json` committed yet | expected until a lesson with `--files` or `--ttl-days` is verified; then commit the file `okl verify` creates |
| CI fails with "NOTHING CHECKED" | a snapshot with zero rules is committed | remove it, or record a lesson with `--files` and re-export |
| `okl drift` is red right after `okl record --files` | a new rule is unverified until its first `okl verify` | run its check with the `okl verify` command `okl record` printed; clearing the lesson's `--files` turns the gate green by dropping the watch the lesson exists for |
| `okl drift` is red after you changed code | lessons governing those files need re-checking | `okl reverify` |
| A briefed lesson is marked *NOT CHECKED* | git took over 15 s to say when the briefed lessons' files last changed (a very large history, or a slow disk), or less when okl's first tries at that prompt had failed and used some of that time (the hook passes what they took as `OKL_HOOK_SPENT_S`); the briefing cannot keep a prompt waiting longer. It is counted apart from drift, as not known | run `okl drift`: the gate reads the history once for every rule and waits as long as git takes, so it answers for each |
| `git push` stops with "lesson-review: N lesson(s) reported broken (above), so this push is held" | the review before a push, asked to hold (`okl init --review-before-push "<reviewer>" --review-holds-push`), checked the change against your lessons and one or more look broken | read the report above the line; fix what is right and push, or push again as it is: the same change is not held twice. `OKL_REVIEW_BEFORE_PUSH=0 git push` skips the review once |
| `git push` stops with "okl pre-push: lessons drifted" | the pre-push hook found drift | `okl reverify`, commit, push again; `git push --no-verify` skips the check once |
| `okl drift` reports a lesson "past its TTL of N days" | it was given a time limit (`--ttl-days`), and that long has passed since its check last passed, or since it was recorded if none has | `okl reverify` re-runs its check; with no check, `okl verify <id> --run …`. If it no longer needs a limit: `okl update <id> --ttl-days ""` |
| `okl drift` reports a lesson "stamped …, unverified" | its stamp has no observed check behind it, often from a seed file that marked it verified | prove it with `okl verify <id> --run …`, or drop its `files` if nothing should gate it |
| A briefed lesson is marked *STALE*, *UNVERIFIED* or *UNPROVEN* | its governed files changed after its last check or its TTL ran out, no check has passed yet, or its stamp has no observed check behind it | `okl reverify` re-runs stored checks; a lesson with none needs one first: ask your agent to re-check it, or run `okl verify <id>` to see what to run |
| A briefed lesson is marked *UNCHECKED* | no observed check backs it and drift has no verdict on it (its time limit, if it has one, has not run out): it governs no files here, and was never verified or carries a stamp with no `okl verify` run behind it (a lesson that governs files here is marked *UNVERIFIED* or *UNPROVEN* instead) | give it a check with `okl verify <id> --run …`; if code should gate it, first name the files with `okl update <id> --files …`; until then the agent treats it as advice. `okl review` (opt-in; it runs a model when you run it) has a model check these lessons against the repo and report the ones that no longer hold |
| A briefed lesson is marked *COVERS NEW CODE* | its check passed, and you said with `okl verify <id> --run … --covers new-code` that the check reads every file the rule applies to, ones not yet written included | nothing; a lesson with no mark was checked on the code as it stood. `--covers instance` takes the claim back, and a different check command starts with none |
| `okl drift` lists lessons "last verified on a commit outside this branch's history" | one local store serves every branch, and those lessons were checked on another one | `okl reverify` re-checks them on this branch; until then their evidence depends on that branch still existing. A snapshot written here takes none of those stamps: each such lesson keeps the entry this branch committed, or is left out, and `okl verify`, `okl reverify` and `okl export --drift` say which |
| Every lesson is drifted in CI, but `okl drift` is clean locally | the CI checkout is shallow, so every file looks freshly changed | fetch full history (section 4) |

More: the [README](../README.md) covers costs, scopes, the shared service and the MCP tools;
[DEPLOY](DEPLOY.md) covers running a shared store for a team.
