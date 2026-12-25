# Verification: don't let a step grade itself

Part of okl's documentation; the [README](../README.md) is the short version.

A step reporting "I succeeded" and the work actually being done are two different facts,
and a loop that accepts the first one compounds garbage confidently. (The founding
receipt: a pipeline step that was supposed to write 238 files failed on every one,
swallowed the errors, and exited 0 — everything downstream ran happily on an empty
folder.) Two clarifications that stop the common misreadings:

- **The grader is usually `ls`, not an LLM.** Checking the work means observing the
  work product — files exist, counts match, tests ran, the output contains the success
  signal you named. Boring, deterministic checks. A second model only enters when the
  verify signal is itself a model's *judgment* (LLM-as-judge) — there, and only there,
  the judge must differ from the generator.
- **Not every step — every claim the loop acts on.** Verify at decision boundaries
  (mark done, merge, deploy), cheap invariants in between.

`okl` applies this to its own knowledge in four escalating rungs:

1. **Assertion is refused at the CLI.** `okl record --verified` (a bare claim, no
   evidence) exits 2 and points at `okl verify`. Two doors stay open: `okl seed` imports
   historical, already-verified stamps, and the shared service's API still accepts
   `verified: true` on a record. What closes the loop is the drift gate: the live-store
   scan (and so the pre-push hook) reports a stamp with no `okl verify` evidence as drift,
   CI's snapshot reader refuses a snapshot that carries one (exit 2), and the briefing
   marks it *UNPROVEN* when it governs files here and *UNCHECKED* otherwise.
2. **Observed check with a stored trail** — `okl verify <id> --run "pytest -q"
   --expect "passed"` runs the check itself, reads the real outcome, requires the
   positive signal (exit 0 alone can't self-certify), and stores command + result +
   timestamp on the node (`verified_by`). Every stamp is inspectable and re-runnable;
   a lazy check becomes a visible artifact instead of an invisible belief.
   A pass says the rule was true of the code that existed, and nothing about code written
   later: of 28 lessons that real changes in this repo broke, 20 had a passing check
   ([REPORT §4bm](../evals/REPORT.md)). Only a check that reads every file the rule applies
   to, new ones included, holds new code: a lint rule, a contract, a test that sweeps every
   file. `--covers new-code` on `okl verify` records your claim that this check is one, kept
   with the run in the check log; the briefing then marks the lesson *COVERS NEW CODE*, a
   lesson checked once carries no mark, and `okl metric` counts each kind. okl cannot tell the
   two kinds of check apart, so it is a claim, and `--covers instance` takes it back.
3. **An independent actor re-checks** — with `okl init --ci` (or your own CI), CI runs
   `okl drift --gate` and the method gates on every PR: a mechanical grader with no stake
   in the original claim. The default pre-push hook runs the same gate locally, but it is
   per-clone and `--no-verify` skips it, so it is an early warning, not an independent grader. Nothing
   shipped writes `VERIFIED_ON` receipts by default; a gate script can emit one with
   `okl link <gate_id> VERIFIED_ON <defect_id>` when it watches a gate prove itself.
4. **Time attacks every stamp** — `drift` re-grades verifications the moment governed
   files change after their last verification; a record given `--ttl-days` decays into `STALE` when
   nobody re-earns it (there is no TTL by default), in the briefing and at the gate alike, whether
   or not it governs files;
   and `okl metric` scores the whole system on outcomes — defect classes that came
   back — the one number it can't flatter itself on. It earns that by stating its own
   coverage (how many defects have a gate it could speak for) and by counting
   recurrences with no gate separately: lessons written down that came back anyway.
   Until issue #31 it printed a bare "0 ✓" while the store held three recurrences.
   A lesson that governs no files, has no time limit and carries no check has nothing to re-grade it, and the
   briefing marks it *UNCHECKED*. `okl review`, run by hand, has a model read each one against
   the repository and report what no longer holds; the person confirms each verdict before
   changing anything. The judge is not the lesson's author, and §4ai measured it before it
   shipped, with planted wrong details and lessons known to be current mixed in blind.
