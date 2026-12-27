# okl — repo instructions

Read [evals/REPORT.md](evals/REPORT.md) before touching anything measurement-adjacent —
it is the most load-bearing document in the repo (method, results, threats to validity).

## The loop is LIVE in this repo

The hooks fire on your own session: `UserPromptSubmit` injects the store's briefing into
your context before you start; `Stop` blocks your first stop, and a later one with work done since, to ask what was learned.
Answer it honestly — record with a deliberate scope (`org` for a lesson true in any repo,
`repo` for one true only here; by default each repo has its own store, so an `org`
lesson reaches another repo through a pack it loads) and tags from the closed vocabulary in
`store.KNOWN_TAGS`. Growing
that vocabulary is a deliberate act, never an ad-hoc tag: `okl record --type Vocabulary
--scope org --title <tag>` declares one for THIS store (a Go or Rust team needs no fork),
and editing `KNOWN_TAGS` changes the floor every store ships with.

- **`applies_to` is where a lesson is TRUE; tags are where it was FOUND.** Leave it unset
  unless the lesson is false or meaningless off that stack — unset reaches every repo and
  is the safe default, while a wrong value hides the record silently. Never derive it from
  a tag: that is the reverted §4d defect, which measured worse than no filter at all.

- **Verification is evidence-based**: `okl verify <id> --run "<check>" --expect "<signal>"`.
  Never re-record with `--verified` to clear drift — run the check.
- **After changing files a rule governs, `okl drift` goes red on purpose.** Re-verify
  the affected nodes (their tests are usually the right `--run`) before finishing, in
  this order: commit the change, `okl verify`, then commit the `okl-drift.json` it
  refreshed. CI's drift gate reads that committed snapshot, not the store, so a
  verification left uncommitted fails CI. Verifying before the code commit re-drifts.
  Give a rule `--files` only when CI does not already run its check (#39).
- The local store (`.okl/okl.db`, gitignored) should hold all 14 seed files plus
  recorded nodes; `okl seed seed/` (or `okl seed --all`) loads all 14 packs.

## Commands

```bash
pytest -q -n auto                  # full suite, across cores (about a minute); green before any commit
ruff check .                       # lint (config in pyproject.toml)
mypy src/okl                       # types; CI runs it too, and it caught what pytest and ruff passed
lint-imports                       # architecture: imports point one way (contract in pyproject.toml)
python3 evals/ab_harness.py --dry-run     # eval harness; see evals/README.md before running live
okl drift                          # rules whose governed source changed after verification
```

## Rules that are enforced (and why)

- **Mirror files are byte-identical, test-enforced**: `ci/okl-verify.yml` ==
  `.github/workflows/okl-verify.yml` == `src/okl/scaffold/ci/okl-verify.yml`,
  `hooks/*.sh` == `src/okl/scaffold/hooks/*.sh` (and `.github/okl-mcp.sh` == its `okl-mcp.sh`), `ci/review-agent.sh` and `ci/lesson-review.sh` ==
  their `src/okl/scaffold/ci/` copies, and `gates/*.sh` == `src/okl/scaffold/gates/*.sh`; `.claude/hooks`, `.claude/commands/record.md`
  and `.claude/skills/encoding-loop`, `okl-review` and `okl-plan` mirror theirs too. The scaffold copies are what consumers
  receive; the repo copies are the dogfood. Edit ONE, copy to the others in the same
  change — `tests/test_scaffold.py::test_mirror_files_identical` fails otherwise.
- **ruff `E702` is ignored deliberately** (semicolon one-liners): the tests use a
  compact setup style throughout; re-enabling it is a repo-wide style decision, not a
  cleanup.
- **Audits read the repo, not the working tree**: any gate/check that scans content
  must scan `git ls-files` output (committed reality), never the dirty working tree —
  scanning the tree makes an uncommitted edit pass or fail an audit that main would
  answer differently. (Bit the .NET platform twice.)
- **Eval integrity**: the harness refuses judge==generator; never quote a number from a
  run marked RESULTS NOT USABLE; every cited figure needs a committed receipt in
  `evals/results/`.
- **The diagram and README move with the system**: `ci/check-diagram-figures.sh` fails
  any diagram figure that does not name a committed receipt, and (through `ci/check-figures.py`)
  any decimal figure below 1, in a diagram's card or in README, COSTS-AND-KNOBS, GETTING-STARTED or
  ARCHITECTURE, that is not a number of the receipt beside it (the rule is
  `n_b550ba9c5c8a`; it governs no files, because that check tests the claims rather than
  noticing an edit). The drawn diagrams in `docs/architecture/` are `.excalidraw`
  sources with the `.svg` render beside each: edit the source, re-export the render, and
  `ci/check-diagram-names.py` fails on any command, file, folder or function in them the
  code no longer has, and on a render whose text is not its source's. The pipeline diagrams are generated from the code
  (`docs/render_pipeline_diagram.py`), and a test fails when one is stale.

## Layout truth

`src/okl/` is the package (store/core/client/cli/service/mcp + scaffold templates);
`seed/` is the curated 199-node corpus (real lessons, real project names — deliberate);
`evals/` is the A/B harness and receipts; `docs/posts/` is the 4-part write-up;
`e2e/` (gitignored) holds scratch repos for end-to-end loop tests.

This file stays lean — always-on rules only. Everything conditionally relevant belongs
in the store, where the briefing selects it per task. If you're about to add a section
here, ask whether it should be an `okl record` instead. It usually should.
