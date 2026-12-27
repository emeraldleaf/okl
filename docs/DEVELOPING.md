# Developing okl

How okl is built, tested, measured and released, end to end. It is for contributors and
for the maintainer six months from now.

The rules the build enforces are in [CONTRIBUTING.md](../CONTRIBUTING.md), and the short
contract every agent working here follows is [CLAUDE.md](../CLAUDE.md). This guide doesn't
repeat them. It puts them in the order you meet them. The evaluation method and every
result live in [evals/REPORT.md](../evals/REPORT.md).

## The shape of the code

```text
src/okl/
  store.py        the port: Node/Edge, the SQLite and Postgres backends, append-only logs
  core.py         the domain: check, record, update, retire, verify, get, log_check
  drift.py        which lessons' governed files changed since their check passed
  recap.py        the lessons a session touched (read from its transcript)
  reviewlog.py    what a session's review after writing did (read from its transcript)
  reviewcmd.py    what a shell command line in that transcript ran: the review, a lesson opened, a test run
  client.py       one entry point, local store or remote service
  cli/            the okl command (one module per area)
  service.py      the shared FastAPI service
  mcp_server.py   the MCP tools for agents
  seed.py         loading the packs in seed/
  scaffold/       what okl init and okl scaffold write into other repos
```

- **Dependencies point one way.** The order is cli, then service, mcp_server and seed, then
  client, recap, core and drift, then store. `lint-imports` fails the first import that
  points up (the contract is in `pyproject.toml`).
- **The core is stdlib-only.** Every third-party import lives behind an extra (`[mcp]`,
  `[service]`, `[postgres]`).
- **Both store backends meet one contract.** It is written in the `_Backend` docstring, and
  one conformance test runs against SQLite and, when `OKL_TEST_POSTGRES_URL` is set,
  against Postgres.

## The everyday loop

[How a change reaches main](architecture/okl-dev-workflow.svg) draws this loop end to end: the
plan, the session, the local checks, drift, the push, CI, the merge and the release, each marked
with who runs it: the hooks Claude Code and GitHub Copilot CLI run, any agent, or the maintainer. okl's own steps and CI are the spine. The dashed boxes are optional
tools you may add (CodeRabbit, CodeQL, SonarQube Cloud), drawn apart from it.

1. **Branch from main.** Use a git worktree if the main checkout is busy, for example
   during an A/B run. A worktree has no `.okl/` of its own (git ignores it), so okl run in one
   uses the main checkout's config and store, and step 6 works there as it does in the checkout.
2. **Write the test first, and watch it fail on the old code.** A test that passes on both
   versions proves nothing. When a change touches shell hooks, run the tests under macOS's
   `/bin/bash` 3.2 as well: the hooks must work there.
3. **Make the change, then run what CI runs:**

   ```bash
   pytest -q --cov=okl               # strict, and enforces the coverage floor (66%)
   pytest -q -n auto                 # the same suite across cores, about a minute: run it while you work
   ruff check .
   mypy src/okl
   lint-imports
   bash gates/run-gates.sh           # links, doc orphans, diagram pairs, tombstones, canon size
   ./ci/check-diagram-figures.sh     # every figure in a diagram names a committed receipt, and
                                     # each decimal figure in a diagram's card or in four docs is a
                                     # number of the receipt beside it (ci/check-figures.py; reads HEAD)
   python3 ci/check-diagram-names.py # names in the drawn diagrams exist in the code, and each
                                     # .svg carries its source's text: reads HEAD,
                                     # so commit first, or pass the .excalidraw paths to check
                                     # the working copies (as tests/test_architecture.py does)
   python3 ci/check-guard-mutations.py # each guard switched off must fail a test (commit first).
                                     # It first runs its tests with every guard on and exits 2
                                     # when they do not pass: a test that fails anyway would
                                     # count every guard as caught. Where the installed okl is
                                     # a release and not this checkout, the version test cannot
                                     # pass: run `pip install -e .`, or leave that one test out
                                     # by name and the result says so:
                                     #   --deselect tests/test_scaffold.py::test_the_package_version_is_the_installed_distributions
   python3 ci/e2e.py --okl <installed okl> # okl end to end on a fresh repo, as CI's e2e job runs it
   ```

   Exit codes mean the same everywhere: 0 clean, 1 findings, 2 did not run. A command or
   check that cannot run says why on stderr and leaves stdout empty, and one that inspected
   nothing has not passed. `tests/test_exit_codes.py` runs every command, every `ci/` check and
   every gate where it cannot do its job, so a new one is added to its tables; a new `ci/` check
   installs `ci/_ran.py` (as the others do), which turns a crash into exit 2.

4. **Keep mirrored files identical.** If you edit a hook, re-stamp its ownership line and
   copy it to its twins:

   ```bash
   python3 -m okl.ownership --stamp hooks/<file>.sh
   cp hooks/<file>.sh src/okl/scaffold/hooks/ && cp hooks/<file>.sh .claude/hooks/
   ```

5. **Change the docs in the same PR.** That means the README, `docs/GETTING-STARTED.md`,
   the CHANGELOG's `## Unreleased` section, and the diagrams if what they show changed. A
   drawn one (`docs/architecture/`) is edited in its `.excalidraw` source and re-exported to
   SVG, and `ci/check-diagram-names.py` fails until every file, folder, function and command it
   names exists and the render carries the source's text; the pipeline diagrams are rewritten by `python3 docs/render_pipeline_diagram.py`,
   and their tests fail until they are. The hybrid
   pipeline render is separate (`docs/render_pipeline_diagram.py --hybrid linear`), and its
   test skips wherever the embedding model is not cached, CI included, so re-render it by
   hand when the retrieval changes; the one-page
   overview is edited in `docs/overview/okl-overview.html` and re-rendered with the
   `render.py` beside it. The website's okl page and its copies of both follow each release.
6. **Commit, then re-verify, then commit the snapshot** (maintainer). This order matters:

   ```bash
   git commit ...                          # the code change first
   okl reverify --yes                      # re-runs each drifted lesson's stored check
   git commit -am "Re-verify ..."          # the refreshed okl-drift.json
   okl drift --gate --snapshot okl-drift.json   # exits 0: what CI will see
   ```

   CI's drift gate reads the committed `okl-drift.json`, not the store. Verifying before
   the code commit records the old commit, so the lesson drifts again.

## The loop runs on this repo

okl is developed with its own hooks switched on:

- **Before every prompt,** the Claude Code UserPromptSubmit hook briefs the agent with the lessons that
  match the prompt.
- **At the end of a session,** the Claude Code Stop hook first asks for the review after writing
  (`okl check --change`, or the `okl-review` skill; on by default), naming any other worktree
  that had a commit or an uncommitted edit in the last hour (run it there: `cd -- <worktree> && okl check --change`), then asks what was learned and lists the lessons the
  session touched (`okl recap`). Answer both. It asks again at a later stop with new work: a commit, or, after an
  hour, an uncommitted edit.
- **Recording:** `okl record` with a stable `--id`, a deliberate `--scope` (`org` if true
  in any repo, `repo` if true only here), and tags from the closed vocabulary.
- **Correcting:** `okl update <id>` changes a lesson and keeps its proof, unless its
  governed files change.
- **Retiring:** `okl retire <id> --reason "..." [--by <new-id>]` takes a wrong or replaced
  lesson out of use. No lesson is ever deleted. It names the live lessons built on it (their
  `ENCODES` links); settle each as it says.
- **Never export `OKL_DATABASE_URL`.** Set it per command. An exported one once made a test
  run write fixtures into the real store.

## CI: what runs, and why

| Workflow | Job | What it checks |
|---|---|---|
| `ci.yml` | lint-and-test (Python 3.12) | installs from `uv.lock` (`uv sync --locked`, which fails on a stale lockfile), then ruff, mypy, lint-imports, the test-import check (`ci/check-test-imports.py`), pytest with a coverage floor (66%) and the Postgres tests against a `postgres:17.6` service (a service that fails to start fails this job), the guard mutations (`ci/check-guard-mutations.py`: each symlink guard in install.py switched off must fail a test), diagram figures and names, the method gates, and gitleaks, each run whatever the checks before it did, so one red cannot hide another; each check's output is kept for the review job. `review` (pull requests, after lint-and-test, the other Pythons and e2e, whether they passed or failed): the architecture reviewer on the maintainer's Claude subscription (`CLAUDE_CODE_OAUTH_TOKEN`; it soft-passes without it, and `REVIEW_CMD` swaps in another CLI), given those results since it runs no code with the token present, with receipts, eval rows, the drift snapshot and lockfiles left out of its diff as data, and a long diff reviewed in parts |
| `ci.yml` | tests-other-pythons | the suite on 3.11, 3.13, 3.14 and 3.15, installed from `uv.lock` the same way |
| `okl-verify.yml` | drift gate | the committed `okl-drift.json`: a rule whose governed files changed since its check passed, or whose TTL ran out, fails the build |
| CodeQL | Analyze | GitHub's code scanning |
| `publish.yml` | build, publish | on a `v*` tag only (see Releasing) |

A PR that changes a governed file turns `okl-verify` red until the maintainer re-verifies.
That is expected; see CONTRIBUTING.

## Pull requests and issues

- **Name the issue.** Write `Closes #N` (or `Part of #N` for a slice) in every PR, so
  merging closes it. The roadmap is the
  [`loop-review` issues](https://github.com/emeraldleaf/okl/issues?q=is%3Aopen+label%3Aloop-review).
- **Review before the PR, not after.** Where the CodeRabbit CLI is installed, run it on the
  branch's committed changes with `bash ci/review-before-pr.sh` (it runs
  `coderabbit review --committed --base origin/main`), and fix what it finds in one
  push. The review is optional: where the CodeRabbit CLI is not installed, the check below
  passes and says so, and nothing is held. A review command you name in `PR_REVIEW_CMD` is one
  you chose, so one that cannot run holds the pull request until the setting is fixed; it is read
  as a command line, so quote a path with a space in it. The PR bot no longer reviews automatically (`.coderabbit.yaml`): every push spent a
  review, and the allowance fell to one an hour. Ask for a PR review with
  `@coderabbitai review` when a second look on the PR itself is worth the wait.
  - The script records the commit it reviewed, in the repository's git directory, and only
    when the review finished: the CLI exits 0 when the allowance refused it. It keeps what the
    review printed beside the record, in `.git/okl-pr-review-output/`, one file per review named
    by that commit, so a later count of what reviews found has the findings to read (#129).
  - `bash ci/review-before-pr.sh --check` exits 1 and names the branch when no review of it
    is recorded and the review CLI is installed (on PATH, or where CodeRabbit's installer puts it:
    a hook may run with a shorter PATH than your shell). Put it in your pre-push hook as `bash ci/review-before-pr.sh --check || true`:
    it reports at the push that precedes the pull request and holds nothing, since a
    docs-only change can wait for the next sweep. Twelve pull requests in a row were opened
    without the review while this rule was only a paragraph here (#500 to #511).
  - It checks the branch that is checked out, not the refs git is pushing: `git push origin
    other-branch` from somewhere else is not looked at. `--check <branch>` asks about a named
    local branch instead.
  - In Claude Code the rule holds at the step it names. `.claude/hooks/pretooluse-review-before-pr.py`
    runs before every Bash call (a PreToolUse hook, registered in `.claude/settings.json`) and
    stops `gh pr create` for a branch of this repository with no recorded review, where the
    review CLI is installed, saying how to run one. The push-time line only reports, and an agent opened those twelve pull requests.
    The hook reads the command as the shell does: every place a command runs (after `&&`, in a
    loop or a `case` arm, in a command substitution, even one in double quotes or in a heredoc
    whose delimiter is not quoted, behind a wrapper such as env, sudo or timeout, however `gh`
    and its words are quoted or spelled), and none of the text the shell does not run (quoted
    strings, a quoted heredoc, what echo prints, a comment). It reads the branch from `--head`,
    or from the folder the `cd`s in the same command lead to (each `if` or `case` arm from
    where its condition left the shell, a subshell's `cd` and `pushd` undone when it closes, a
    quoted folder name as written), or from where the command runs.
    It runs before the command, so it stops what it cannot tell, and the reason names it: a
    branch checked out earlier in the same command with no `--head`
    (`git checkout x && gh pr create`), `--head owner:branch` for another owner, a `cd` that
    may not have run or that only some arms make, a folder a variable other than `$HOME`
    names, a command a variable names, and a `gh pr create` in code a shell runs
    from a string or from its input (`eval`, `bash -c '...'`, `sh -c`, a here-string, a
    heredoc or a pipe into a shell) or that a command such as xargs or `find -exec` runs. Run
    `gh pr create` as a command of its own and it is read. A docs-only change says so in the
    command, where whoever approves it reads it: `PR_REVIEW_WAIVED=docs-only gh pr create ...`.
    A script file's own commands are not read; nor is a pull request opened in the browser, or
    by an agent whose settings do not load this hook.
  - The record is on your machine alone, so the check says nothing in CI.
- **Sweep every few merges.** Where you have the CLI, changes that went in without a CLI review
  (docs, figures, small fixes) get one batched review on an up-to-date `main`:
  `coderabbit review --committed --base-commit <the commit the last sweep ended at>`. One
  review covers them all and uses one review of the CLI's hourly allowance. Generated files
  (receipts, renders, the drift snapshot) are left out by `.coderabbit.yaml`. Fix what it
  finds in one follow-up PR.
- **Get an independent review for risky changes:** hooks, retrieval, storage, anything
  that fails open. Ask a reviewer, human or agent, to try to break the change. Several
  real bugs in this repo were found that way before review bots saw them. Different
  reviewers catch different things, so a change to logic gets more than one.
- **Resolve every review thread.** `main` requires every conversation resolved. Fix the
  finding, reply on the thread with the fixing commit, then resolve it.
- **Check that a requested PR review actually ran.** When CodeRabbit posts "Review limit
  reached", its check still shows as passed, but it reviewed nothing.
- **Merge commits only.** Squash and rebase are disabled, because drift reads commit
  history. Head branches delete themselves on merge.

## Releasing

1. **Check for open security alerts:**
   `gh api 'repos/emeraldleaf/okl/dependabot/alerts?state=open' --jq length` (dependencies)
   and `gh api 'repos/emeraldleaf/okl/code-scanning/alerts?state=open' --jq length` (CodeQL's
   default setup, on Python and the Actions workflows): each should print 0. Fix each alert, or
   dismiss it with a reason, before the release. Nothing else surfaces them: CI, the reviews
   and drift all stay green while an alert is open, and CodeQL's PR check fails only on an
   alert the PR adds, not on one its scheduled scan finds in code already on main. Six
   Dependabot alerts sat for a day in October 2026 and were noticed only because a `git push`
   printed them (#285).
2. **Sweep what merged since the last sweep** with the CodeRabbit CLI, as above, where you have
   it, so every change in the release has had at least one review. Fix what it finds first.
   Without the CLI, say in the release PR that no sweep ran.
3. **On a `release-X.Y.Z` branch,** set the version in `pyproject.toml`, in `server.json`
   (twice), in `.claude-plugin/plugin.json` and in `docs/GETTING-STARTED.md` (twice). Tests hold
   each to `pyproject.toml`.
   Rename the CHANGELOG's `## Unreleased` to `## X.Y.Z`. Run `uv lock`, so the lockfile's own
   version follows (CI's `uv sync --locked` fails otherwise). Reinstall the editable package so
   the version test passes: `pip install --no-deps -e .`.
4. **Commit, re-verify, open the PR, merge.**
5. **Tag the merge commit:**
   `gh release create vX.Y.Z --target <sha> --title "okl X.Y.Z" --notes-file <that CHANGELOG section>`.
   The tag starts `publish.yml`. It builds, checks that the tag matches `pyproject.toml`,
   then waits at the `pypi` environment for the maintainer's approval.
6. **Publish to the MCP Registry** from the repo, in a regular terminal (it asks for a
   GitHub device code): `mcp-publisher login github && mcp-publisher publish`. Pull `main`
   first: the publisher reads `server.json` from the checkout, and one still on the commit
   before the release publishes the old version (0.12.0's first attempt was refused as a
   duplicate of 0.11.0). Publish only once the `pypi` environment is approved and PyPI lists
   the release: the registry refuses a version PyPI does not have, and 0.13.0's first two
   attempts came before the approval (`gh api repos/emeraldleaf/okl/actions/runs/<id>/pending_deployments`
   names an environment still waiting).
7. **Check what was published.** PyPI should list the version. Then launch the server the
   way a registry client would,
   `uvx --with 'mcp>=1.2' observed-knowledge-ledger==X.Y.Z mcp`, and confirm it answers
   `initialize` with `serverInfo.version` X.Y.Z and lists its tools.
8. **Refresh the repos set up with `okl init`:** run `okl init --repo <name> --no-seed` in
   each, after reinstalling okl at the new release. Wait until PyPI's index lists the release
   (`curl -s -H "Accept: application/vnd.pypi.simple.v1+json"
   https://pypi.org/simple/observed-knowledge-ledger/` names it): for some minutes after a
   publish the index lags, a pinned CI install fails, and `uv` needs `--refresh` (0.12.0). It refreshes any hooks that changed, and in
   a repo with okl's CI workflow it moves `.github/okl-version`, so CI installs the new release;
   commit that. Where init says the kept workflow does not read the file, it predates 0.11.0:
   `okl init --force` replaces it (and any other edited okl file), then pins.
9. **Bring the website's okl page in line** with what changed: change what it says, not only
   add to it. In the site, `npm run check:okl` must pass before its PR merges. It holds the
   page's claim and rules to `docs/THESIS.md` word for word, each figure to the doc it quotes,
   and its roadmap to open issues, reading this repo's main (`OKL_REPO_DIR=<this checkout>`
   checks changes not yet merged). Each release used to append a paragraph there, until the
   page read as a changelog and listed closed issues as next steps.

## Evaluations

Read [evals/REPORT.md](../evals/REPORT.md) first, and
[evals/README.md](../evals/README.md) for the harness. The rules that keep the numbers
honest:

- **Pre-register before any live run.** Write a REPORT section with what changed, the
  prediction, and the result that would falsify it.
- **The judge is never the generator.** The harness refuses the same command string, and
  the same resolved model.
- **More than 20% failures means RESULTS NOT USABLE.** Never quote a number from such a
  run.
- **Every cited figure has a committed receipt** in `evals/results/`.
- **An eval script does nothing when imported.** Its work is in `main()`, behind
  `if __name__ == "__main__":`; `tests/test_harness_fixes.py` fails a top-level call, loop, or an
  assignment that opens a store, reads the command line or writes a file (#486).
- **A changed instrument starts a new series.** That covers a different judge, judge
  prompt or resolved model, and the new run is not pooled with older ones.
- **The thesis quotes only what its receipts hold.** Every figure on `docs/THESIS.md` is
  recomputed in `tests/test_docs.py` (`_thesis_figures`) from the receipt it names. A new figure
  needs its line there, and a newer run of a measurement the page cites fails the test until
  the page cites it (#319).
- **A figure beside a receipt is that receipt's number, and a default or a Python version is the
  code's** (#415). `ci/check-figures.py` (run by `ci/check-diagram-figures.sh`) holds each decimal
  figure below 1 in a diagram's card, and in the README, COSTS-AND-KNOBS, GETTING-STARTED and
  ARCHITECTURE, to the numbers of the receipt named beside it, rounded to the figure's decimals. A
  figure with no receipt beside it fails unless `PINNED` there names where it comes from: those of
  2026-12-06 are pinned, and the list only shrinks. It does not reach integer counts, percentages or
  figures of 1 or more. In `tests/test_docs.py`, every option with a literal default has it stated in
  its COMMANDS.md entry, or a reason in `DEFAULT_NOT_STATED`; and the minimum Python the README and the
  guide state, and the CI Pythons named here, are the ones `pyproject.toml` and `ci.yml` hold.
- **A file a living doc names is there** (#314). `ci/check-doc-paths.py`, run by `tests/test_docs.py`, holds
  each file name and path, and each name after `::`, in every page but those its `LEFT_OUT` names with a
  reason (dated records, and pages whose paths are the reader's). One that is not here fails until it is
  on a list: a file okl writes in the reader's repository in `WRITTEN`, with the source that names it, and
  a reader's own file in an example in `EXAMPLES`. It reads names, not sentences: what a page says a file
  does is not checked.
- **A result that answers an open question says so.** The docs' "not yet measured", "unmeasured"
  and "still open" sentences are listed in `tests/test_docs.py` (`OPEN_QUESTIONS`), each with
  the question it waits on. When a result answers one, write ``Settles open question `<id>` ``
  in its "What follows": the test then fails until the sentence is rewritten and its entry
  removed. A new sentence of that kind must name its question there too (#334).

### Run the deterministic checks first

They take seconds and call no model:

| Script | What it answers |
|---|---|
| `evals/preflight.py` | Recall: does each eval task still receive the rule it tests? |
| `evals/precision.py` | Noise: does a prompt with no subject ("ok go") brief at most 3 lessons? It uses a store built only from the seed packs. |
| `evals/layout_preflight.py --old-ref main` | Rendering: does a change to the briefing's layout lose any content? It renders one retrieval twice, so it cannot see a retrieval change. |
| `evals/briefing_size.py` | Briefing size in tokens. |

### When an A/B run is required

Run one for any change to what the briefed arm receives: retrieval, ranking, filtering or
rendering. To skip it, show the eight bait briefings are byte-identical before and after
the change. Then:

```bash
python3 evals/ab_harness.py --samples 3 --dry-run
OKL_BRIEF_INTERESTS="python,method,security,agent-safety,retrieval-design,eval-integrity,data-quality" \
  python3 evals/ab_harness.py --samples 3
```

- **Cost:** 48 generations and 48 judgments, about an hour and a half.
- **Keep the checkout still.** It must stay on the committed branch for the whole run: the
  harness briefs from whatever code is checked out, and stamps that commit on the receipt.
- **The receipt** records the commit, the resolved models, each sample's code length, and
  any sample with no code to judge, marked unevaluable.
- **Afterwards,** write the result under its pre-registration in REPORT, against the
  prediction, and commit the receipt with it.

## Observability: what you can see today

| Command | What it shows |
|---|---|
| `okl metric` | Which lessons briefings showed, and which were never shown (candidates to retire); the lessons shown most that have no check; recurrence: lessons that came back after a check guarded them, and without one |
| `okl show <id>` (MCP `okl_get`) | One lesson: its proof, why it was retired, and every run of its check, with pass and fail counts and its last failure |
| `okl drift` | Lessons whose governed files changed since their check passed, or whose TTL ran out |
| `okl recap --transcript <path>` | The lessons a session was briefed on and those whose files it changed |
| `okl recap --report [--since 6h]` | How the session went: briefings, lessons recorded and retired, checks run and failed, commits, and what is stale now, from the local store's logs (`--format json` for scripts) |
| `okl recap --transcript <path> --log-review` | Writes a row for each review after writing in the session to the store (Claude Code transcripts; the Stop hook runs it at a later stop; off with `OKL_REVIEW_LOG=0`) |
| `okl recap --reviews` | The review log: reviews asked for and run, how many paged reviews read every page, lessons checked per review, checks followed by an edit, tokens and time per review, how many reviews kept which change they read and what they found, and per lesson how often it was checked and acted on; then the review at a push, from its own records in the git directory: changes reviewed in full, second looks, the lessons it reported broken most often, and how many of the reviews in full kept every verdict and finding (`runs.jsonl`) |
| `okl dedup` | Near-duplicate lessons a briefing can show, for review (superseded and obsolete ones are left out) |
| `okl doctor` | Other agent-memory tools beside okl, how they collide, where drift is gated, after `okl init --owner` whether GitHub enforces the owner's approval, whether the okl the hooks run can load a warm model the repo turned on, how many lessons the warm model's index and the hybrid search's index lack (recorded or changed since each was built), the lessons a git worktree still holds in a store of its own, and which org lessons the interests keep out of briefings |
| `okl coverage` | How much of the code the store's lessons govern |

`metric`, `show`, `drift` and `coverage` also take `--format json`. Not built yet: which
session saw which lesson, a log of every change to a lesson and why, `okl log`,
`okl explain`, and a weekly sampled review. Those are
[#129](https://github.com/emeraldleaf/okl/issues/129).

## Where decisions are written down

| Where | What it holds |
|---|---|
| [CLAUDE.md](../CLAUDE.md) | The always-on rules |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | What the build enforces, and why |
| [docs/decisions/](decisions/) | ADRs: decisions with their alternatives and triggers |
| [evals/REPORT.md](../evals/REPORT.md) | Every measurement, its method and its limits |
| [CHANGELOG.md](../CHANGELOG.md) | What each release changed, for users |
| Issues | Open work, including the roadmap (`loop-review`) |
| The store | Lessons, briefed to agents as they work |

When you learn something here, ask which of these it belongs in. Usually it's the store.
