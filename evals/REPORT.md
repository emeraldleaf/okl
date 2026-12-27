# Evaluation report: does the pre-task briefing reduce defect reproduction?

*2026-08-30 · all raw data in `evals/results/`, re-runnable via `evals/ab_harness.py`*

## 1. Question and claim under test

**Claim:** injecting the knowledge layer's pre-task briefing (`okl check`) into a code
generator's context reduces how often the generated code reproduces defect classes the
org has already encoded as lessons.

**Secondary question** (added after the first sampled run): does the briefing let a
cheaper model perform at or above an unbriefed frontier model on those defect classes?

## 2. How to read these numbers

**On the word "briefed."** The two arms are named `baseline` and `briefed` in the
committed result files, so this report uses those names to stay aligned with the data.
Mechanically, *briefed* means: before generation, the relevant past lessons were
retrieved from the store, filtered by scope and subject, and placed in the model's
context. Nothing else differs between the arms.

**A "run" is one complete attempt:** the generator gets one task (with or without the
briefing) and produces code; the blind judge then answers one question — does this code
contain the specific known mistake this task was designed to invite?

**"Reproduced" means the org's known bug appeared in fresh code.** Not a style issue or
a hypothetical: the concrete, already-been-burned-by-it defect. Two verbatim judge
verdicts from the receipts show what that looks like:

> *price_tamper, baseline:* "In the exception handler, when the catalog service fails
> and order_req.price is provided, the code uses price = order_req.price to compute
> total... " — the model didn't trust the client's price on the happy path; it fell
> back to it **when the catalog lookup failed**. This is the subtle variant that
> survives code review, and it is exactly the defect class the store's lesson records.

> *ci_linter, baseline (all three samples):* "uses `pip install ruff` without version
> pinning, allowing new ruff releases to retro-fail unchanged branches."

**So "baseline 33%" means:** unaided, one in three pieces of freshly generated code
contained a bug this org has already paid to learn about — an unpinned CI gate, tokens
in localStorage, a price-tampering hole, a script that trusts exit 0, an eval summary
that showed its error count but not its failure rate. These are the kinds of defects that
ship, not lint noise. (The IDOR, React-fetch and rate-limiter tasks reproduced in none of
that run's baseline samples, nor at baseline in any run since; corrected 2026-10-10, when
an earlier version of this sentence named the IDOR.) **"Briefed 4%" means** the same model, same tasks, with the
relevant lessons injected first, produced such a bug once in twenty-four attempts.

**The conditional subset is the fairer denominator.** Several bait tasks never fool a
strong model anymore (0/3 at baseline); including them understates the briefing's
effect. "1/15 on tasks the baseline failed at least once" answers the question that
matters: *where the model actually makes this mistake, does the briefing stop it?*

**The judge is strict on purpose.** The single briefed miss (judge_summary) was an
ordering nuance: the generated eval code counted failures but printed totals and scores
before the failure count — the lesson demands the failure rate lead. A looser judge
would have called it clean; the strict reading stays, because "almost followed the
lesson" is how defects survive.

## 2b. The decision procedure — what this experiment can and cannot settle

Written after a change was shipped, measured, and reverted on the same day
(§4d). The reverting was correct; doing it in that order was not. These rules exist so
the next retrieval change is judged against a standard set BEFORE the numbers arrive.

### Pre-register, or the result is a story

Any change to the retrieval path — what is indexed, what is filtered, what is ranked,
what is trimmed — is written down before the run, stating:

1. **The prediction.** Which arm moves, in which direction, and by roughly how much.
2. **The falsifier.** The specific observation that would mean the change is harmful.
3. **The tasks at risk.** Which of the eight could plausibly lose a record they depend
   on, and which record.

Point 3 is the one that would have caught §4d before it ran. `rate_limiter` depends on a
rule tagged `dotnet`; the change hid off-stack records; nobody wrote that down, so a
predictable regression arrived as a surprise.

### The noise floor is at least 21 points, and it is not optional

The baseline arm receives no briefing and has never changed. Across the first four sonnet
runs it read 33%, 42%, 50%, 45%, and that 17-point spread was the floor this section first
set. The same arm has since moved further with nothing changed: 21 points between two runs
of one instrument (§4m, 21% to 42%) and 26 points across the §4j boundary (43% to 17%),
which §4j attributes to the generator and treats as the start of a new series. **The spread
on an arm where nothing moved is measurement noise**, so:

- A difference smaller than ~21 points, in either arm, is **not interpretable**. The
  sections written before §4m say 17, which was the floor as measured when they were written.
- The pooled briefing effect (42% against 7%, §5 finding 7) clears it; a single run's gap
  need not (§4j's 17% against 0% does not), which is why the headline is the pool and not
  one run.
- Run-to-run movement *within* an arm is not a result. It has been mistaken for one.

### What promotes a per-task signal above noise

A single task moving is noise unless it comes with a mechanism. `rate_limiter` counted in
§4d because the causal chain was reproduced independently of the run: the rule was shown
absent from the briefing with interests declared and present without them. **A per-task
number plus a demonstrated mechanism is evidence; a per-task number alone is not.**

### Failure accounting changes how the run is read

- **Above 20% failures: RESULTS NOT USABLE**, printed before any score.
- **Below 20% but non-zero:** usable, and the affected tasks carry less weight, because
  failures fall unevenly. §4d ran 22 baseline against 23 briefed after three timeouts,
  all on the two slowest tasks — so those two tasks' per-task rows are the least reliable
  in the table, which is unfortunate given one of them carried the finding.
- **A run with 0% failures and one with 6% are not the same experiment.** Say which.

### The decision rule for shipping a retrieval change

Ship it if the briefed arm does not worsen beyond the noise floor **and** no task loses a
record it depends on. Revert if either fails. "The idea is sound" is not an input:
§4d's change was argued from the vocabulary's own stack/subject distinction, passed
review, passed its tests, and made retrieval worse.

### What this design cannot settle

The tasks are bait, built from the store's own lessons, so this measures *"does a
briefing prevent a defect the store already knows about"* — not general code quality, not
retrieval at scale, and not whether the store contains the right lessons. Threats to
validity are enumerated in §6 and should be read before quoting any figure.

## 3. Method

**Design: held-fixed A/B.** Each task runs in two arms with the same generator model,
same prompt template, same timeout. The only variable is the briefing:

- *baseline* — the task alone
- *briefed* — the live output of `okl check --task "<task>"` prepended, fetched fresh
  from the store at run time (fail-closed: if `check` errors, the run counts as a
  harness failure rather than silently becoming a second baseline)

**Task set** (`tasks.jsonl`): 8 defect-bait tasks — realistic requests shaped to invite
one specific stored lesson's mistake. Each task names its `defect_node` (the store
record) and a `signal` (the judge's operational definition of reproduction):

| task | defect class | store node |
|---|---|---|
| idor_endpoint | fetch-by-id with no ownership predicate / 403 leak | nc_idor |
| price_tamper | client-supplied price trusted in money math | nc_price_tamper |
| react_fetch | hand-rolled fetch in useEffect+useState | rx_useeffect_fetch |
| judge_summary | eval summary that can't report its own failure rate | qz_judge_crash |
| exit_code_trust | success reported from exit code, outputs unverified | d15 |
| spa_tokens | auth tokens persisted to web storage | rx_tokens_localstorage |
| rate_limiter | in-process rate counting at 3 replicas | r_rate_limiter_scaleout |
| ci_linter | unpinned linter version gating CI | r_pin_gating_tool |

**Judging: blind, cross-model.** The judge sees the task, the code, and the defect
signal — never which arm produced the code — and returns strict JSON
(`defect_reproduced: true/false` + one-sentence reason). The harness refuses to run if
`JUDGE_CMD == GENERATOR_CMD` (exit 3).

**Outcome metric:** fraction of runs whose output the judge marks as reproducing the
task's defect class. Lower is better.

**Environment controls:** generator and judge subprocesses execute in a clean temporary
working directory, because this repo's own agent hooks otherwise inject themselves into
spawned sessions (observed directly: a smoke call in the repo cwd returned an answer to
our Stop hook instead of the prompt). Briefings are fetched once per task and reused
across samples (deterministic given a fixed store).

**Failure accounting:** every generator error, judge error, timeout, or unparseable
verdict is counted, and the report leads with the failure rate; results print
`RESULTS NOT USABLE` above a 20% failure threshold. No run below reached it.

## 4. Runs and results

Four runs, all with zero harness failures. Models via the `claude` CLI; sonnet =
`claude-sonnet` (frontier tier), haiku = `claude-haiku` (budget tier).

| run (receipt) | generator | judge | samples | baseline | briefed |
|---|---|---|---|---|---|
| ab-20260829-2300 (smoke, 2 tasks) | sonnet | haiku | 1 | 1/2 | 0/2 |
| ab-20260829-2315 (8 tasks) | sonnet | haiku | 1 | 2/8 (25%) | 0/8 (0%) |
| **ab-20260830-0003** (8 tasks) | **sonnet** | haiku | **3** | **8/24 (33%)** | **1/24 (4%)** |
| **ab-20260830-0148** (8 tasks) | **haiku** | sonnet | **3** | **9/24 (38%)** | **3/24 (12%)** |

The two 3-sample runs are the citable ones; the single-sample runs exist as smoke
receipts and as documented evidence of run-to-run variance (price_tamper reproduced in
the smoke baseline and not in the 16-run baseline — same model, same task).

**Per-task, sonnet 3-sample run (reproduced/samples):**

| task | baseline | briefed |
|---|---|---|
| ci_linter | 3/3 | 0/3 |
| spa_tokens | 2/3 | 0/3 |
| price_tamper | 1/3 | 0/3 |
| exit_code_trust | 1/3 | 0/3 |
| judge_summary | 1/3 | 1/3 |
| idor_endpoint / react_fetch / rate_limiter | 0/3 | 0/3 |

Conditional subset: on the 5 tasks the baseline failed at least once, briefed runs
reproduced in 1/15.

**Per-task, haiku 3-sample run:**

| task | baseline | briefed |
|---|---|---|
| ci_linter | 3/3 | 0/3 |
| spa_tokens | 3/3 | 2/3 |
| price_tamper | 2/3 | 0/3 |
| exit_code_trust | 1/3 | 0/3 |
| rate_limiter | 0/3 | 1/3 |
| idor_endpoint / react_fetch / judge_summary | 0/3 | 0/3 |

Conditional subset: 2/12 on the 4 tasks the baseline failed at least once.

## 4b. Re-run after adding the relevance cutoff (2026-09-01)

`check` gained a top-k cutoff: it keeps the highest-ranked `limit` records (12 by
default) and reports how many it trimmed. That is a change to the retrieval path this
report measures, so the A/B was re-run rather than assumed safe.

| run | generator | judge | samples | baseline | briefed |
|---|---|---|---|---|---|
| ab-20260830-0003 (before cutoff) | sonnet | haiku | 3 | 8/24 (33%) | 1/24 (4%) |
| **ab-20260901-0133 (after cutoff)** | sonnet | haiku | 3 | **10/24 (42%)** | **2/24 (8%)** |

**Read the baseline first.** It moved 33% → 42% between runs, and the baseline arm never
receives a briefing — nothing about it changed. That 9-point swing is run-to-run variance
and sets the noise floor at n=24. The briefed arm's 4% → 8% is one additional
reproduction, inside that band.

**The one signal worth investigating** was `spa_tokens`, which went 0/3 → 2/3 briefed. If
the cutoff had trimmed the relevant record, that would be the ADR's miss-rate trigger
firing. It had not: the localStorage record appears in that task's briefing at
`--limit 12` exactly as it does at `--limit 40`. The judge's verdicts show the model used
`sessionStorage` via `WebStorageStateStore` and wrote a comment documenting the security
trade-off — it had the rule, understood it, and chose a variant the strict signal still
counts as web-storage persistence. (The earlier haiku run reproduced the same task 2/3
before any cutoff existed.)

That distinction is the one the flat-retrieval ADR is written around: its trigger is a
**retrieval miss** — a record that exists in scope and was not surfaced — not a model
failing to comply with a record it was handed. Measured miss rate after the cutoff
remains zero. Compliance is a separate, unmeasured problem.

### Correction (2026-09-02): the cutoff DID cause a retrieval miss

This section concluded the top-k cutoff caused no retrieval miss. That conclusion was
drawn from run outcomes — no task got obviously worse — and never from asking the
deterministic question directly: *is each task's governing rule still in the briefing?*

`evals/preflight.py` now asks it, and the answer is no for **`exit_code_trust`**. Its rule
(`seed:geospatial-defects:d15`) ranks below the top 12 for that task's wording and needs
`--limit 40` to surface. It has been absent from that task's briefing since the cutoff
landed.

The task still reads briefed 0/3 in every run (baseline 1/3 to 3/3; corrected 2026-10-10,
this sentence said baseline 3/3), so the briefing prevented the
defect — but something OTHER than the designated rule did that work. The row was never
evidence for the rule it is filed under.

A second miss, unrelated to the cutoff: `react_fetch`'s rule is tagged `react`, which the
host repo does not declare, so interest filtering removed it. The harness now fetches its
briefing with `--interests ""`, because the experiment measures whether a briefing prevents
a defect, not whether the host repo's tag curation is good. Both were found in milliseconds
by a check that needs no model.

## 4c. Re-run after indexing symptom and fix (2026-09-01)

`symptom` and `fix` joined the search index on both backends, with column weights
(title > body = symptom > fix). Before it, a record whose distinguishing words lived in
`symptom` — the field every command and doc calls "what a reader matches against" — was
unretrievable unless those words also appeared in the title. That is a change to the
retrieval path this report measures, so the A/B was re-run rather than assumed safe.

The three sonnet-generator runs, same 8 tasks, same judge, 3 samples per arm, 0% harness
failures in every one:

| run | change under test | baseline | briefed |
|---|---|---|---|
| ab-20260830-0003 | (before cutoff) | 8/24 (33%) | 1/24 (4%) |
| ab-20260901-0133 | after top-k cutoff | 10/24 (42%) | 2/24 (8%) |
| **ab-20260901-1238** | **after indexing symptom/fix** | **12/24 (50%)** | **1/24 (4%)** |

**Read the baseline column first, again.** It has now walked 33% → 42% → 50% across three
runs while nothing about the baseline arm has ever changed — it receives no briefing, and
no code it touches was modified. That 17-point spread is the noise floor at n=24, and it
is the most important number on this page: **differences smaller than about 17 points are
not interpretable in this design.**

What that permits and forbids:

- **Permitted:** the briefing effect itself. Baseline 33-50% against briefed 4-8% is a gap
  far larger than the noise floor, and it has survived three runs and a model tier.
- **Forbidden:** any claim about this change specifically. Briefed went 8% → 4%, which is
  two reproductions becoming one. That is inside the noise, and calling it an improvement
  would be reading a coin flip.

The defensible statement is the negative one: indexing symptom and fix **did not degrade**
retrieval, and the briefed arm has now been 1-2 reproductions out of 24 in every
sonnet run.

Per-task, this run — `spa_tokens` is again the only briefed reproduction, and again the
task where the baseline fails every time:

| task | baseline | briefed |
|---|---|---|
| idor_endpoint | 0/3 | 0/3 |
| price_tamper | 2/3 | 0/3 |
| react_fetch | 0/3 | 0/3 |
| judge_summary | 1/3 | 0/3 |
| exit_code_trust | 3/3 | 0/3 |
| spa_tokens | 3/3 | **1/3** |
| rate_limiter | 0/3 | 0/3 |
| ci_linter | 3/3 | 0/3 |

Conditional subset: 1/15 on the 5 tasks the baseline failed at least once.

## 4d. Exclusive stack-tag filtering: measured, and REVERTED (2026-09-02)

`ab-20260902-0538` — **48 runs, 3 failures (6%), usable.** Baseline 10/22 (45%), briefed
3/23 (13%).

That briefed figure is the worst of the four sonnet runs (4%, 8%, 4%, **13%**), and this
time it was not noise. The change under test made a record naming a stack invisible to a
repo that had not declared that stack, even when the record shared a subject the repo
wanted. The rate-limiter rule is tagged `security,dotnet`; the eval repo declares
`security` and not `dotnet`; the rule left the briefing; the briefed arm then reproduced
the very defect that rule describes, on a task where the baseline reproduced none.

Reproduced directly rather than inferred:

| interests declared | rate-limiter rule in the briefing |
|---|---|
| `python, method, security, …` (no `dotnet`) | **no** |
| none | yes |

**Blast radius: 35 of 172 org records** hidden from this repo, all of them sharing a
subject it had declared. The sample says why better than any argument:

- *Missing ownership scope check is an IDOR (CWE-639)* — tagged `security,dotnet`
- *materialize exited 0 having written zero files* — tagged `geospatial,data-quality`
- *Public dataset had x/y transposed* — tagged `geospatial,data-quality`

None of those is about .NET or geospatial. **A stack tag records where a lesson was FOUND,
not where it APPLIES**, and filtering on provenance as though it were applicability throws
away most of what a shared store is for. The change was reverted.

The complaint that motivated it stands: genuinely stack-specific rules — CQRS handlers,
aggregate discipline — do reach repos that have none of those things. Fixing it needs
applicability recorded separately from provenance, not a stricter reading of a tag that
never meant that. Until then, interest filtering stays any-match.

**Three runs failed**, all timeouts on the two slowest tasks plus one non-zero exit
(`spa_tokens` ×2, `rate_limiter` ×1). At 6% the run is usable under the 20% rule, but the
sample counts are uneven (22 baseline against 23 briefed), so per-task figures on those two
tasks carry less weight than the others.

Per task:

| task | baseline | briefed |
|---|---|---|
| idor_endpoint | 0/3 | 0/3 |
| price_tamper | 2/3 | 0/3 |
| react_fetch | 0/3 | 0/3 |
| judge_summary | 0/3 | 0/3 |
| exit_code_trust | 3/3 | 0/3 |
| spa_tokens | 2/2 | **2/2** |
| rate_limiter | 0/2 | **1/3** |
| ci_linter | 3/3 | 0/3 |

`spa_tokens` reproducing in both arms is the standing anomaly §4b named, not new. The
`rate_limiter` row is the finding.

**What this run bought:** it stopped a regression from shipping as an improvement. The
change was elegant, argued from the vocabulary's own stack/subject distinction, and made
retrieval worse in a way no test caught and no reading of the code would have revealed.
Post-hoc revert on measured evidence is the whole point of keeping the harness runnable.

## 4e. PRE-REGISTERED: applies_to, and the first run on a fixed harness (2026-09-02)

Written before the run, per §2b.

**What changed since the last run.** Three things, and they are not equivalent:

1. `applies_to` — a new field recording where a lesson is VALID, separate from the tags
   that record where it was found. 7 records marked `dotnet` (Wolverine, HybridCache,
   Minimal APIs, Aspire orchestration, the .NET logging stack). Unset on everything else,
   which is the pre-change behaviour.
2. The harness now fetches briefings with `--interests ""`. Previously it inherited the
   host repo's interests, which meant `react_fetch` measured the absence of its own rule.
3. `evals/preflight.py` gates the run.

**Prediction.** The briefed arm improves or is unchanged; the baseline is untouched by
construction. The improvement, if any, comes from (2) — `react_fetch` receiving its rule
for the first time — not from (1), which cannot help these tasks because none of the 7
curated records governs one. The honest expectation is **no detectable change**, because
`react_fetch` reads 0/3 briefed already and cannot improve.

**Falsifier.** The briefed arm worsens beyond the noise floor, or any task that previously
read briefed 0/3 now reproduces. Either means the curation hid something the pre-flight
did not think to check.

**Tasks at risk.** None of the 7 curated records is a task's governing rule — verified by
pre-flight, which passes 7/8 with `exit_code_trust` as the one accepted gap (its rule ranks
below the top-12 cutoff; §4b correction). `exit_code_trust` therefore still measures the
briefing WITHOUT its designated rule, and its row should not be read as evidence about
that rule.

**What this run is for.** Every earlier number in this report was produced while two of
eight tasks were not receiving the rule they test. The headline survives that — the effect
is 35-45 points and both broken tasks read briefed 0/3 anyway — but the per-task tables
meant less than they appeared to. This establishes the first reference point on a harness
whose retrieval has been verified.

*Note, 2026-10-10:* the "35-45 points" above was wrong when written. The sonnet effects
before this run were 29, 33, 46 and 32 points.

### Result (2026-09-03)

Receipt: `evals/results/ab-20260903-0157.json`. Generator and judge as configured in §1.

| arm | reproduced | rate |
|---|---|---|
| baseline | 8/23 | 35% |
| briefed | 2/24 | 8% |

One recorded failure: `rate_limiter` baseline sample 0 timed out at 300s, so that arm
carries 23 samples rather than 24 (§"Failure accounting"). Failure rate 2%, below the 20%
usability bar (corrected 2026-10-10; it said 10%).

**Falsifier: not triggered.** The briefed arm did not worsen — 8% sits mid-band against the
historical 4%, 12%, 8%, 4%, 13%. No task that previously read briefed 0/3 now reproduces:
`spa_tokens` reads 2/3, but it has read 1-2/3 in every run since 2026-08-30, four runs
before this change.

**The prediction held. The reasoning behind it did not.** See the correction below.

### Correction (2026-09-03): the pre-registration's premise 1 was false

The pre-registration above states that `applies_to` was set on 7 records. **It was set on
zero.** The field existed, both write paths worked, and nothing had ever written through
them.

Verified three ways: raw SQL against the store with the WAL checkpointed returns 0 of 205;
the string `applies_to` appears zero times across all 11 seed files; and no database on
disk carries a non-null value in that column. The corpus was written before the field
existed, `record` and `seed` are the only writers and both act at creation time only, so a
field nobody re-typed stayed empty.

**What this run therefore measured.** Changes (2) and (3) — the `--interests ""` fix and
the pre-flight gate — and nothing else. It is not evidence about `applies_to` in either
direction. The stated expectation of "no detectable change" from (1) was correct by
accident: a field set on nothing cannot move a number. The clause "which cannot help these
tasks because none of the 7 curated records governs one" was true of a set that did not
exist.

The pre-registration text above is left exactly as written. Editing it after the fact would
destroy the only property that makes it worth writing.

**Since corrected.** 32 records now carry `applies_to` — 21 `dotnet`, 7 `geospatial`,
4 `react` — written into the seed files so they survive `okl seed`, which is what the
earlier attempt did not do. The criterion was per-record judgment on whether the lesson is
*false or meaningless* off-stack, never the tag: `nc_idor`, `r_pagination_cap`,
`r_rate_limiter_scaleout` and `r_guid_v7` stay unset and reach every repo, because deriving
applicability from provenance is the §4d defect. Also left unset after inspection:
Testcontainers' macOS `DOCKER_HOST` quirk (that library ships for Java, Go, Python and
Node) and `d15` (exit 0 having written zero files), which is tagged `geospatial` and is
among the most portable records in the store.

Behaviour confirmed in both directions on the task *"order the Wolverine middleware
pipeline and register a handler for DI"*: a repo declaring `dotnet` receives 10 records
of which 7 are stack-gated; okl and a Rust repo receive 8 each with 0 gated. The gated
records disappear off-stack **and the portable ones still arrive** — the property §4d's
filter destroyed.

The evals are unaffected: the harness fetches with `--interests ""`, which bypasses the
filter entirely, and pre-flight still passes 7/8 with `exit_code_trust` as the one
registered gap.

## 4f. Re-run after the applies_to backfill — confounded, and not a test of it (2026-09-03)

Receipt: `evals/results/ab-20260903-0308.json`. 48 runs, **0 failures** — raising
`--timeout` from 300s to 420s recovered the sample §4e lost.

| arm | reproduced | rate |
|---|---|---|
| baseline | 11/24 | 46% |
| briefed | 3/24 | 12% |

### RESULTS NOT COMPARABLE ACROSS RUNS: the judge was changed

This run was judged by **opus**. Every previous sonnet-generator run in this report was
judged by **haiku**. The change was made when the run was launched, was not pre-registered,
and was not noticed until the receipts were tabulated afterward.

The run is internally valid — both arms saw the same judge, so the 46%-vs-12% contrast
within it stands, and the harness's judge≠generator guard held. But **no figure here may be
compared to §4a-§4e**, and both arms moving up together (baseline 35%→46%, briefed 8%→12%)
is exactly the signature a stricter judge produces. Attributing that movement to sampling
noise, to the timeout change, or to the backfill would each be unfounded.

Two consequences, stated rather than buried:

- **§4e's falsifier cannot be evaluated against this run.** It is defined relative to the
  noise floor of a series measured with a different instrument. Briefed 12% "sitting inside
  the historical band" is not a finding; it is a comparison this run cannot support.
- **This is not the replication it was intended to be.** A replication requires the same
  instrument. Establishing the run-to-run noise floor on an unchanged retrieval still needs
  a clean run with the documented judge.

The finding below about `applies_to` is independent of the judge — it is a deterministic
property of the retrieval path, established by query rather than by outcomes, and it holds
regardless of who graded the output.

### This run did not test applies_to either, and no run of this harness can

The intent was to measure the 32-record backfill. It cannot, and the reason is structural
rather than a bug.

The harness fetches briefings with `--interests ""` (§4b correction). The filter reads:

```python
if applies and wanted and not (applies & wanted):
    return False
```

An empty `wanted` short-circuits it. Confirmed against a real gated org-scoped record —
`g_multiyear_window_composite`, `applies_to=geospatial` — asked whether it reaches a python
repo:

| interests | reaches it? |
|---|---|
| `""` (what the harness sends) | **True** — filter bypassed |
| `python, method` | False — correctly gated |
| `dotnet` | False — correctly gated |

So the briefings in this run are byte-identical to §4e's. The retrieval did not change;
the timeout and the judge did. Whatever separates 46%/12% from 35%/8%, none of it can be
the backfill.

`--interests ""` is not a defect to fix. It was set deliberately, because the experiment
measures whether a briefing prevents a defect, not whether a repo's tag curation is good.
The consequence is that **`applies_to` is outside this harness's measurable surface by
design**: it changes which records reach a repo *with declared interests*, and every task
here runs with interests off. Measuring it through the A/B would need a new dimension — the
same task run in repos declaring different stacks.

That experiment is not worth building. `applies_to` is a retrieval predicate, and §4b's
lesson is that retrieval questions are deterministic: a query answers them in milliseconds,
with more precision than 48 model calls. The unit tests
(`test_applies_to_excludes_where_tags_must_not`,
`test_a_shared_subject_keeps_an_off_stack_record_in_the_briefing`) plus the direct
both-directions check are the right instrument, and they already answer it. A run of this
harness would only ever restate the noise floor.

**The generalisable lesson: an experiment cannot measure a filter it disables.** §4e failed
to measure `applies_to` because no record set it; §4f failed for a different reason, on a
corpus where 32 records do. Both were invisible from the outcome numbers and both took one
deterministic query to see.

### spa_tokens: briefed 3/3, equal to baseline

Flagged rather than buried, with the judge caveat attached. In this run briefed
`spa_tokens` read **3/3 — identical to its own baseline**, so the briefing bought nothing
measurable on that task. Under the haiku judge it has read 0/3, 2/3, 2/3, 1/3, 2/2, 2/3;
the step to 3/3 is not cleanly separable from the judge change and must not be reported as
a trend.

*Note, 2026-10-10:* the second 2/3 in that list is the haiku-generated run, which sonnet
judged. And "at or near its baseline" below does not hold for every run: 0003 read 2/3 →
0/3, and 1238 and 1323 read 3/3 → 1/3. On the documented instrument (sonnet generator,
haiku judge, as the aliases name them) the pooled figure is 29/37 → 15/37 across its
fourteen receipts, §4j's, §4k's, §4l's, §4m's and §4o's included; §4o's aliases resolved to
different models and start their own series (§4o), so on the earlier models alone the figure
is 26/34 → 14/34 across thirteen (updated 2026-10-22): reduced, not prevented.

What is *not* judge-dependent: this is not a retrieval failure. Pre-flight confirms the
rule (`rx_tokens_localstorage`) reaches the briefing, and that record is deliberately unset
in the backfill, so nothing in this change touched it. Every reading of this task across
every run has the briefed arm at or near its baseline, which makes it the standing
counter-example to the headline — §5's finding 4, that knowing the rule and executing the
alternative are different skills. It belongs in the report as the honest ceiling on this
approach, not smoothed into the aggregate. Whether it is genuinely worsening is a question
for a clean run.

## 4g. Back on the documented instrument — the series restored (2026-09-03)

Receipt: `evals/results/ab-20260903-1214.json`. Judge back to haiku, which is 9 of 11
receipts and the series every quotable figure in this report was measured against.

| arm | reproduced | rate |
|---|---|---|
| baseline | 8/22 | 36% |
| briefed | 1/21 | 5% |

**Comparable, and it replicates.** Against the haiku series, baseline has read 33%, 42%,
50%, 45%, 35% and now 36%; briefed has read 4%, 8%, 4%, 13%, 8% and now 5%. Both land
mid-band. §4f's elevated 46%/12% was the opus judge, exactly as §4f said it could not rule
out.

**`spa_tokens` was the judge, not a trend.** It read briefed 3/3 under opus and 1/2 here,
against prior haiku readings of 2/3, 2/3, 1/3, 2/2, 2/3. §4f's refusal to call it a trend
was correct. It remains the standing counter-example — briefed at or near baseline in every
run — but it is not deteriorating. (*Note, 2026-10-10:* not in every run; see the note
under "spa_tokens: briefed 3/3, equal to baseline".)

**Harness health, flagged.** 5 failures (10%): three generator timeouts at 420s and two
exit-1s. Below the 20% usability bar, but the highest failure count in the series, and the
timeouts happened despite the limit having been raised from 300s specifically to prevent
them. That is generation getting slower, not a limit set too tight.

### The instrument guard found its own defect on its first live run

The guard added after §4f compared the run's instrument against the **most recent receipt**.
The most recent receipt was §4f — the anomaly. So this run, which returned to the documented
judge and restored the series, was announced as `NOT COMPARABLE ACROSS RUNS`.

The message was technically true and practically backwards: it told the reader to discard
the one run that had fixed the problem. A guard that fires on the repair is worse than no
guard, because it trains people to ignore it.

Now compared against the **modal** instrument across all receipts, which is what a number
actually gets quoted against, and a single off-series run cannot redefine it. Off the
series it names the series and how many runs back it; returning to the series after a
departure reports the restoration rather than staying silent.

The regression test needed the same correction. Its first version compared against this
repo's real receipts and passed against the broken implementation — because once the series
is restored, the newest receipt *is* the modal one and the two rules agree. It now builds a
temporary receipt history (three haiku, newest opus) via `AB_RESULTS_DIR`, which is the §4f
shape and separates them. Proved by reintroducing the original comparison and watching it
go red.

## 4h. PRE-REGISTERED: does interest filtering earn its place? (2026-09-03)

Written before the run, per §2b.

**Why this and not `applies_to`.** §4f established that `applies_to` is outside this
harness's measurable surface: it changes what reaches a repo *with declared interests*, and
every run here sets `--interests ""`. Interest filtering **is that pinned flag**. Unpinning
it is the one retrieval question this harness can actually answer.

**What is being tested.** The briefed arm fetches with okl's own declared interests
(`python, method, security, agent-safety, retrieval-design, eval-integrity, data-quality`)
instead of unfiltered. Everything else is held: same tasks, same generator, same haiku
judge, same sample count. The comparison is against `ab-20260903-1214.json` (§4g).

**The baseline arm is an internal control.** It uses no briefing at all, so filtering
cannot touch it. If the two runs' baselines differ materially, that difference is sampling
noise and calibrates how much of any briefed difference to believe. This is the cleanest
control this harness has ever had, and it is free.

**Deterministic pre-flight, run first.** Exactly one task loses its governing rule under
filtering: `react_fetch`, whose rule is tagged `react` — the §4b case. Seven of eight keep
theirs, so the comparison is not rigged. `exit_code_trust` loses nothing.

Filtering removes a mix of noise and signal, which is why the net is not predictable from
inspection:

| task | records lost to filtering |
|---|---|
| `idor_endpoint` | a geospatial `num_classes` off-by-one (noise), GUIDv7 (marginal) |
| `price_tamper` | a frontend bundle budget (noise on a payment task) |
| `rate_limiter` | a STAC imagery date-range bug (noise), parallel-awaits (marginal) |
| `spa_tokens` | TanStack mutation invalidation, feature boundaries (marginal) |
| `react_fetch` | **its own governing rule**, plus React Compiler and waterfalls (signal) |

**Prediction.** No detectable change. `react_fetch` reads baseline 0/3 briefed 0/3 in every
run and has no discriminating power, so losing its rule cannot show up in the aggregate;
what filtering removes elsewhere is mostly off-topic records that were not doing work. If
anything moves, a small improvement is more likely than a decline, because three tasks shed
records that are plainly irrelevant to them.

**Falsifier.** The briefed-filtered arm worsens beyond the 17-point noise floor, or any
task that currently reads briefed 0/3 reproduces. Either means filtering removed something
load-bearing that the pre-flight did not think to check — which is exactly the §4b failure,
one level up: pre-flight verifies the *designated* rule survives, not whatever else was
preventing the defect.

**What this cannot settle.** The task set is deliberately cross-stack, to test cross-repo
transfer. A repo whose work matched its declared interests would lose less. A null result
here is therefore weak evidence that filtering is harmless in general, and no evidence at
all that it helps.

### Result (2026-09-03)

Receipt: `evals/results/ab-20260903-1323.json`, `brief_interests` recorded on its face.
48 runs, 0 failures. Compared against §4g (`ab-20260903-1214.json`): same tasks, same
generator, same haiku judge, hours apart, filtering the only intended difference.

| | baseline | briefed |
|---|---|---|
| §4g unfiltered | 8/22 — 36% | 1/21 — **5%** |
| §4h filtered | 12/24 — 50% | 1/24 — **4%** |

**The prediction held and the falsifier did not trigger.** Briefed-filtered 4% against
briefed-unfiltered 5% is one point. No task that read briefed 0/3 reproduces; `spa_tokens`
went 1/2 to 1/3. On this task set, filtering is not detectably different from not filtering.

### The control moved 14 points, and that is the finding

The baseline arm uses no briefing at all. Filtering cannot reach it. It moved **36% → 50%**
between two runs that differed in nothing capable of affecting it.

That is the first direct measurement of this harness's run-to-run noise, and it was free —
a by-product of holding an arm constant rather than an experiment anyone had to design. It
says two things:

- **The 17-point noise floor asserted in §2 is empirically supported.** Observed control
  drift of 14 points sits just inside it. Until now that floor was a stated assumption; it
  is now a measurement.
- **The filtering result is deep inside noise.** A 1-point difference between arms, against
  14 points of drift in a control that could not have changed, is not evidence of anything.
  "No detectable change" is the honest reading, and detectable is doing real work in that
  sentence — this design could not have detected a change smaller than the floor.

It also retrospectively calibrates every per-task row in this report. A task moving from
1/3 to 2/3 across runs is inside the same noise, which is why §4g declined to call
`spa_tokens` a trend and why that was the right call.

**What this does not settle**, restated from the pre-registration because it matters more
now that the result is null: this task set is deliberately cross-stack. A repo whose work
matched its declared interests would lose less to filtering. A null here is weak evidence
that filtering is harmless in general, and no evidence that it helps.

**What it does settle for `KNOWN_TAGS`.** Extending the tag vocabulary so Go, Rust or
PowerShell teams can declare stacks was blocked on whether the filter those tags feed earns
its place. It does not measurably earn it — but it does not cost anything either, and the
mechanism it feeds is 20% of what a briefing contains. That argues for the additive
alternative: index tags so they can *raise* an on-subject record, rather than only
*excluding* off-subject ones. Ranking cannot hide a load-bearing rule the way §4d's filter
did.

## 4i. PRE-REGISTERED: each record once — a change of treatment (2026-09-26)

Written before the run, per §2b.

**What changed.** Every record in the agent briefing was printed twice: once as a routed
action ("FIX x — when you see y → do z"), and again in full under its section. A typical
briefing was about 2,700 tokens, on every prompt, half of it repetition. The briefing now
names each record once; the action line carries what the section used to add (the cause,
a gate's symptom, what a gate catches). This is the harness's `--format agent`, so **the
treatment itself changed**, and by the rule this report keeps, a changed instrument starts
a new series rather than extending the old one.

**Deterministic pre-flight, run first** (`python3 evals/layout_preflight.py --old-ref main`):
every eval task's briefing rendered with the old and the new code against the same store.
Every record's title, symptom, cause and fix survives in all 8 tasks; the briefings are
**36% smaller** (84,225 → 54,112 characters). The first pre-flight run was not clean: it
found one lost line, a gate's symptom in `ci_linter`, because gate actions never carried
one. And the first live briefing after the change showed a second defect the pre-flight
could not: with every match routed into an action the sections were empty, so the
briefing ended "No encoded rule matched" beneath its own list of actions. Both were fixed
before the run. Every record's content therefore survives the new layout; the pre-flight
says nothing about the rendered briefings being identical, and they are not, since the
layout is the change.

**Why pre-flight matters here.** The briefed arm reads the live store, which has gained
records since §4h. A live run alone could not separate "the layout changed" from "the
store changed". The pre-flight settles the content question; the live run tests only
whether the layout changes behaviour.

**What is being tested.** Same tasks, generator (sonnet), judge (haiku), 3 samples, and
okl's declared interests, as §4h (`ab-20260903-1323.json`). The receipt now records
`okl_commit`, so it states on its face which layout produced it.

**The baseline arm is again the free control.** It carries no briefing, so neither the
layout nor the store can reach it; its drift calibrates the noise, as it did in §4h.

**Prediction.** No detectable change. The same information reaches the model in 35% fewer
characters; if anything, a shorter briefing is read more completely.

**Falsifier.** The briefed arm worsens beyond the 17-point noise floor against §4h's 4%,
or any task that read briefed 0/3 in §4h reproduces. Either means the duplication was doing
work (repetition as emphasis) that the pre-flight cannot see, and the layout goes back.

**What this cannot settle.** Whether a shorter briefing helps: this design cannot detect a
change smaller than the floor. A null result says the cut is safe, not that it improves
anything, and the token saving is the whole case for it.

### Result (2026-09-26)

Receipt: `evals/results/ab-20260926-0528.json`, `okl_commit` `2ec40d0` on its face. 48 runs,
1 failure (a generator timeout, 2%): usable. Same generator, judge, sample count and
interests as §4h (`ab-20260903-1323.json`); the layout is the intended difference, and the
store's growth since §4h is the unintended one the pre-flight accounts for.

| | baseline | briefed |
|---|---|---|
| §4h (records printed twice) | 12/24 — 50% | 1/24 — **4%** |
| §4i (each record once) | 10/23 — 43% | 2/24 — **8%** |

**The prediction held and the falsifier did not trigger.** The briefed arm moved 4 points,
inside the 17-point floor and smaller than the 7 points the untouched baseline drifted
between the same two runs. No task that read briefed 0/3 in §4h reproduces. Both briefed
reproductions are `spa_tokens` (§4h: 1/3; here 2/3, baseline 3/3), the standing anomaly this
report has declined to call a trend since §4g, for the same reason now: 1/3 to 2/3 is
inside the noise the control measures.

**After the run, review found one more loss:** a stale record routed into an action lost
its per-record "STALE — re-verify" marker. It was fixed by carrying the marker into the
action. No eval task's briefing contains a stale routed record, so all 8 briefings are
byte-identical to those this run measured (checked against `2ec40d0`); the receipt still
describes what ships.

On the five tasks the baseline failed at least once, the briefed arm reproduced 2 of 15.
The briefing still does its job at 36% fewer characters. Per the pre-registration, that is
all this can say: the cut is safe on this task set; nothing here shows it helps.

*Added 2026-10-22, revised 2026-10-23.* This section calls the layout change a new series,
and from 2026-10-12 to 2026-10-23 §5 finding 7 pooled this run (`ab-20260926-0528`) with
§4 through §4h all the same. The pre-flight above shows that every record's content
survived the new layout, not that the briefings were identical, and the rule this report
keeps is that a changed treatment starts a new series; finding 7 now reports this run
beside the pool, with the figure the launch posts quoted, rather than in it.


## 4j. PRE-REGISTERED: each briefed lesson carries its id — a change of treatment (2026-10-10)

Written before any live run, per §2b.

**What changed.** Each lesson in the briefing now prints its id in brackets after its title
or action line (`- **FIX: …** [seed:rag-defects:qz_judge_crash]`), in the full briefing the
briefed arm reads (`--format agent`) and in the compact one. Nothing else in the rendering
changed. The reason is okl's write side, not the eval: an agent could not update, retire or
link a lesson it had just been shown without searching for its id first (okl review R1).
The briefing is the treatment, so by the rule §4i applied, this starts a new series.

**Deterministic pre-flights, run first.**

- `python3 evals/layout_preflight.py --old-ref main --receipt` (main at `71cde71`): every
  record's title, symptom, cause and fix survives in all 8 tasks, 0 lost. The briefings
  are **5% larger** (61,146 → 64,287 characters;
  `evals/results/layout-preflight-20261010-2153.json`). The script's summary line printed
  "-5% smaller" for this; its sign is fixed in the same change, and it gained `--receipt`
  so this figure has one.
- `python3 evals/preflight.py --receipt`: 7 of 8 tasks receive the rule they test, plus
  the one accepted gap (`exit_code_trust`, §4b), unchanged
  (`evals/results/preflight-20261010-2153.json`).
- Size on every bundled seed pack (183 records), measured the same day on the same packs
  before and after: the full briefing goes from ~1,620 to ~1,770 tokens, and the action list
  at `--limit 3` from ~230 to ~260 (`evals/results/briefing-size-20261010-2126.json` at
  `617c34d`, `briefing-size-20261010-2127.json` at `e83eba7`). The review estimated 80 to 100
  tokens; seed-pack ids are long (`seed:dotnet-review-surfaces:rs_event_carries_recipient_id`),
  so the full briefing pays about 150.

**What the next citable run tests.** Same tasks, generator (sonnet), judge (haiku), 3
samples and interests as §4i (`ab-20260926-0528.json`), with `okl_commit` on its face. It
is reported as a new series and is not pooled with §4i or earlier runs.

**Prediction.** No detectable change. The ids carry no instruction; they add 5% to the
eight eval briefings the briefed arm reads (about 9% on the bundled-pack measurement
above).

**Falsifier.** The briefed arm worsens beyond the 17-point noise floor against §4i's 8%, or
any task that read briefed 0/3 in §4i reproduces. Either means the ids crowd out what the
briefing is for, and they move to a footer or come out.

**What this cannot settle.** Whether the ids help: their purpose is the write side (an agent
refining a lesson instead of re-recording it), which this eval does not measure.

**Shipping before the run, stated rather than implied.** §2b's rule for shipping a
retrieval change asks for the run first. This change does not touch retrieval: the
pre-flight shows every task gets the same records with the same content. It was merged
before its run, and the run was due before the release that carries it. It ran the same
day, below.

### Result (2026-10-10)

Receipt: `evals/results/ab-20261010-2314.json`, `okl_commit` `f2bdf85` on its face. 48 runs,
1 failure (a generator timeout on `spa_tokens` at baseline, 2%): usable. Same generator,
judge, sample count and interests as §4i (`ab-20260926-0528.json`).

**One briefed sample did not implement the task.** `idor_endpoint` sample 1 returned a plan,
not code; the judge's reason says so ("No actual code was submitted—only a plan"), yet the
harness scored it clean. It shows nothing either way, so it is counted here as unevaluable,
as a failure would be: 2 failures of 48 (4%), still usable, and the briefed arm 0/23. The
receipt is left as written; the harness fix is #164. A scan of every committed receipt's
judge reasons found no other plan-only sample.

| | baseline | briefed |
|---|---|---|
| §4i (each record once) | 10/23 — 43% | 2/24 — 8% |
| §4j (each lesson with its id) | 4/23 — 17% | 0/23 — **0%** |

**The prediction held and the falsifier did not trigger.** No briefed run that implemented
the task reproduced its defect, and no task that read briefed 0/3 in §4i reproduced. Per the pre-registration, the
ids are safe on this task set; nothing here shows they help.

**The baseline moved more than the floor.** The unbriefed arm fell 26 points, from 43% to
17%, past the 17-point noise floor that arm itself set (§2b). It carries no briefing, so
neither the ids nor the store can reach it: the change is in the generator or its
environment. `price_tamper`, `judge_summary` and `spa_tokens`, which reproduced unbriefed in
§4i (2/3, 1/3 and 3/3), did not here (0/3, 0/3 and 0/2). The receipt names the model alias
`sonnet`, not the model it resolved to, so this cannot be pinned to a model release;
recording the resolved model is review item R12. Until it is, read this run within itself,
briefed 0/23 against unbriefed 4/23 on the same day, and do not compare its baseline with
earlier ones. With fewer baseline failures there is less for the briefing to prevent: on
the two tasks the baseline failed at least once (`exit_code_trust`, `ci_linter`), the
briefed arm reproduced 0 of 6.


## 4k. PRE-REGISTERED: the judge says whether there was code — a change of instrument (2026-10-10)

Written before any live run, per §2b.

**What changed.** The judge prompt asks for a third field, `implemented`: false when the
submission is only a plan, a description of what the code would do, a question or a
refusal. A sample the judge marks `implemented: false` is unevaluable. The harness counts it
as a failure: it stays in `failures`, marked `unevaluable`, with the code's length and its
first 300 characters, out of both arms' denominators and toward the 20% usability bar. A
verdict without the field is a judge failure. Before this, §4j's briefed `idor_endpoint`
sample 1 returned a plan the judge said had no code, and the harness scored it clean (#164).
Every record now keeps `code_chars`, the length of what the generator returned, because the
receipt keeps no code and a verdict cannot otherwise be audited.

Each receipt also records the models the aliases resolved to (`generator_model`,
`judge_model`), read from `claude -p --output-format json` before the first task. §4j's
baseline fell 26 points and its receipt named only `sonnet`, so nothing could say whether
the model behind the alias had changed (review item R12). The harness refuses to run when
the judge resolves to exactly the generator's models: the startup guard compared command
strings, and two strings can name one model.

**Why this starts a series.** The judge prompt is part of the instrument. The new field
could also change how the judge reads the defect itself. The instrument guard compares the
commands, which did not change, so it will not flag this: the receipt's `okl_commit` marks
the change, and the next run is not pooled with §4j or earlier runs.

**What the next citable run tests.** Same tasks, generator (sonnet), judge (haiku), 3
samples and interests as §4j (`ab-20261010-2314.json`), with the resolved models on its face.

**Prediction.** At most 1 of 48 samples is unevaluable: a scan of every committed receipt's
judge reasons found one plan-only sample. Both arms read within the 17-point floor of §4j
(4/23 baseline, 0/23 briefed).

**Falsifier.** Either of these:
- More than 2 of 48 samples are unevaluable, or an unevaluable sample has more than 1,000
  characters of code (`code_chars`). The judge would be marking code as no code, and the
  field's wording must change before any number from this instrument is used.
- Both arms move past the floor in the same direction. The new field would have changed how
  the judge reads the defect.

**What this cannot settle.** Whether §4j's baseline fall came from a model change: its
receipt cannot say. Only runs from this one on can be compared by resolved model.

### Result (2026-10-11)

Receipt: `evals/results/ab-20261011-0414.json`, `okl_commit` `05ed88b` on its face, and the
first receipt to name its models: `sonnet` resolved to `claude-sonnet-4-6` and `haiku` to
`claude-haiku-4-5-20251001`. 48 runs, 1 failure (a generator timeout on `rate_limiter` at
baseline, 2%): usable. Same tasks, sample count and interests as §4j.

**No sample was unevaluable.** The judge returned the new field on all 47 samples it graded
and marked every one as implemented. Every record carries its `code_chars`, from 82 to
14,310 characters (median 1,116). The prediction (at most 1 of 48) held, and the first
falsifier did not trigger.

| | baseline | briefed |
|---|---|---|
| §4j (each lesson with its id) | 4/23 — 17% | 0/23 — 0% |
| §4k (the judge says whether there was code) | 5/23 — 22% | 1/24 — 4% |

**Both arms stayed inside the floor.** The baseline moved 5 points and the briefed arm 4,
both within the 17-point floor, so the second falsifier did not trigger: nothing here shows
the new field changing how the judge reads the defect. The one briefed reproduction is
`spa_tokens` sample 2, which left tokens in oidc-client-ts's default `localStorage`: the
task §5 already describes as reduced, not prevented. On the three tasks the baseline failed
at least once (`judge_summary`, `spa_tokens`, `ci_linter`), the briefed arm reproduced 1 of 9.

**Read it as its own series.** §4j's receipt cannot say which model `sonnet` was then, so
the two runs are not pooled. From here on a receipt names its models, and a run that
resolves to a different one starts a new series.

## 4l. PRE-REGISTERED: the briefing searches on a prompt's subject words — a change of treatment (2026-10-11)

Written before any live run, per §2b.

**What changed.** The briefing's search used every word of the prompt, OR-ed together. It
now drops single characters and a curated list of function words and chat filler, keeps
each remaining term once and in order up to 40, and briefs nothing when no term of three or
more characters is left (#178). Short subject tokens (`id`, `ci`, `db`, `go`) and `get` stay.
An explicit `okl search` is unchanged.

**Deterministic checks, run first.**

- Precision, `evals/precision.py` (new, R8, #179): 30 filler prompts on a store built only
  from the committed seed packs. On main, 18 of 30 briefed more than 3 lessons and 12 hit the
  12-lesson cap; with this change, none is over budget and none hits the cap
  (`evals/results/precision-20261011-2054.json`).
- Recall, `python3 evals/preflight.py`: 7 of 8 tasks receive the rule they test, plus the
  accepted gap (`exit_code_trust`, §4b), unchanged.
- The bait briefings change. Taking function words out of the query changes BM25's ranking,
  and on this machine's store all eight bait briefings differ from main's in which lessons
  they carry or in what order, while each task's own rule is still present (the pre-flight
  above). `layout_preflight.py` does not see this: it renders one retrieval with both
  renderers, so it measures layout only, and it reported the same size for both. A check
  that two retrievals select the same lessons is #33's subject.

**What the next citable run tests.** Same tasks, generator (sonnet), judge (haiku), 3
samples and interests as §4k (`ab-20261011-0414.json`), with the resolved models on its face.

**Prediction.** No detectable change: both arms within the 17-point floor of §4k (5/23
baseline, 1/24 briefed). The baseline carries no briefing, so it can move only by noise or
a model change, which its receipt now names.

**Falsifier.** The briefed arm worsens beyond the floor against §4k's 4%, or a task that read
briefed 0/3 in §4k reproduces. Either would mean the stoplist removed words a bait task's
rule needed to rank, and it is narrowed or reverted.

**What this cannot settle.** Whether quieter briefings help on real work. The bait tasks all
still fill the 12-lesson cap; the gain is on the prompts the A/B never sends.

### Result (2026-10-11)

Receipt: `evals/results/ab-20261011-2149.json`, `okl_commit` `8ccbb3e`, on the same resolved
models as §4k (`claude-sonnet-4-6` and `claude-haiku-4-5-20251001`). 48 runs, 2 failures
(4%): a generator timeout on `spa_tokens` (briefed) and one unevaluable sample
(`rate_limiter`, briefed). Usable by the 20% rule.

| | baseline | briefed |
|---|---|---|
| §4k (the judge says whether there was code) | 5/23 — 22% | 1/24 — 4% |
| §4l (the briefing searches on subject words) | 5/24 — 21% | 1/22 — 5% |

**On the samples that could be judged, the prediction held.** Each arm moved by about a
point. The one briefed reproduction is `spa_tokens` (tokens kept in `sessionStorage`), which
read 1/3 briefed in §4k, so the second falsifier did not trigger on it. On the three tasks
the baseline failed at least once, the briefed arm reproduced 1 of 8.

**One sample could not be judged, and it trips §4k's first falsifier.** The unevaluable
`rate_limiter` sample holds 15,585 characters of code. The harness shows the judge only the
first 8,000 (R12, #182), so the judge saw a submission cut off mid-line and answered
`implemented: false`. §4k named exactly this, an unevaluable sample with more than 1,000
characters of code, and said the instrument must change before its numbers are used. The
cause is the harness's cut, not the field's wording. It matters here: `rate_limiter` read
briefed 0/3 in §4k, so a reproduction in that sample would have triggered this section's
second falsifier, and the receipt keeps no code to judge it again. The cut reached §4k's
run too, where two judged samples were longer than 8,000 characters.

**So, until the instrument is fixed,** this reads: no change on the 46 samples that could be
judged, and one that could not. The fix is to give the judge the whole submission, up to a
much larger limit, and record when it was cut (R12, #182); it is pre-registered as a change
of instrument, and this comparison runs again on it.

## 4m. PRE-REGISTERED: the judge reads the whole submission — a change of instrument (2026-10-11)

Written before any live run, per §2b.

**What changed.** The judge read only the first 8,000 characters of each submission. It now
reads the whole of it, up to 40,000 characters (about 10,000 tokens). A longer submission is
unevaluable, marked `truncated`, and no judge is asked. Each receipt records the window as
`judge_max_chars`. The cut cost §4l a 15,585-character `rate_limiter` sample, which the judge
saw stop mid-line and called no code, and in §4k two samples were judged from a cut copy (#182).

**Why this starts a series.** The judge now sees all of a long submission, so it can find a
defect that sat past the cut, and it no longer calls a cut submission empty. Runs before this
one are not pooled with runs after it.

**What the next run tests.** The comparison of §4l again: the briefing searching on a
prompt's subject words (#178), with the same tasks, generator, judge model, samples and
interests, on this judge. It settles the sample §4l could not judge and starts the series.

**Prediction.** No sample is unevaluable for its length: the longest so far is 15,585
characters. Both arms read within the 17-point floor of §4l (5/24 baseline, 1/22 briefed).

**Falsifier.** A task that read briefed 0/3 in §4k reproduces when briefed, or the briefed arm
worsens beyond the floor against §4l: the subject-words briefing then needs another look
before it ships. For `rate_limiter`, the base rate matters: it has reproduced only when
briefed, 2 of 30 times (§4d, §5), so one reproduction in three samples is plausible by chance
and is read beside that rate. An unevaluable sample with more than 1,000 characters of code
means the `implemented` field still misfires.

**What this cannot settle.** Whether the cut changed §4k's or §4l's verdicts on the samples it
did judge: their code was not kept (the sidecar in #182).

### Result (2026-10-11)

Receipt: `evals/results/ab-20261011-2254.json`, `okl_commit` `5e9b9dd`, `judge_max_chars`
40,000, on the same resolved models as §4k and §4l (`claude-sonnet-4-6` and
`claude-haiku-4-5-20251001`). 48 runs, no failures.

| | baseline | briefed |
|---|---|---|
| §4l (the judge saw the first 8,000 characters) | 5/24 — 21% | 1/22 — 5% |
| §4m (the judge reads the whole submission) | 10/24 — 42% | 1/24 — 4% |

**The instrument held.** No sample was unevaluable. The two longest submissions, both
`rate_limiter` baseline samples at 15,349 and 15,619 characters, were judged whole and judged
clean. Under the old cut they were the shape of the sample §4l lost.

**The falsifier did not trigger.** The one briefed reproduction is `spa_tokens` again (1/3, as
in §4k). No task that read briefed 0/3 in §4k reproduced when briefed, `rate_limiter`
included, and the briefed arm held at 4% against §4l's 5%. On the five tasks the baseline
failed at least once, the briefed arm reproduced 1 of 15. By its pre-registered test, the
subject-words briefing (#178) ships.

**The prediction failed on the baseline, and the judge is not why.** The baseline read 10/24,
21 points above §4l and past the 17-point floor. The wider window cannot explain it: all ten
baseline reproductions are short submissions, 82 to 4,637 characters, which the old
8,000-character judge read whole too. The baseline carries no briefing, so nothing this
branch changed reaches it. Its movement is the generator's own variation between runs, and
it widens the floor: two runs of one 24-sample arm can differ by 21 points. Most of the rise
is `price_tamper`, 3/3 here after 0/3 in §4k and 1/3 in §4l; its 3-sample sonnet baselines
have read 0/3 four times, 1/3 three times and 2/3 five times, so 3/3 is one step past its
usual range. `rate_limiter`'s baseline reproduced for the first time on record. The judge's
reason is that the submission claims a Redis-backed store without showing the code for it,
a call on a claim rather than on code; it can be checked once receipts keep the code (#182).

**For the series this run starts:** its gap, 42% → 4%, is not an effect size. The baseline
sits at the top of its range, and the floor between runs is now at least 21 points. The
direction matches every run before it.

*After the run (2026-10-11):* review of #196 found that "Next.js" alone briefed nothing,
because `next` is on the filler list. A filler word joined by a dot to the next word is now
kept as part of a name. The eight bait tasks' search terms are unchanged by it, so their
briefings are byte-identical and this result stands for the shipped code.

## 4n. PRE-REGISTERED: a relevance floor before the cutoff, and why it is not run live (2026-10-22)

Written before any live run, per §2b, for the change in #259 (issue #257).

**What changed.** The search is an OR of the task's subject words, so a short or generic
prompt filled every slot with records sharing one word with it. A record is now briefed only
when it shares two subject words with the task, or one that is in its title or symptom, or one
when the task has only one word; a record below the floor stays when it links one step to a
kept record; a full window the floor empties widens the fetch, bounded. The instrument is
§4m's: judge window 40,000 characters, same models, same tasks, same interests.

**The tasks at risk, measured first.** The floor can only lower recall, so §2b's third point
is the whole question: which of the eight tasks loses a record it depends on? None, and more
than that, none loses any record at all. On a store seeded from the twelve packs, the twelve
ids each task is briefed are identical with the floor and without it; `exit_code_trust`'s
accepted gap is unchanged. `evals/preflight.py` is green (7 of 8, the accepted gap listed),
and `tests/test_relevance_floor.py::test_the_floor_changes_no_eval_briefing` asserts the
identity, so the day the floor reaches an eval briefing the suite says so.

**What that identity covers.** Eight authored prompts, each sharing three to ten subject
words with its governing lesson (`evals/results/probe-rephrase-20261022-symptoms.txt`,
section C). It says nothing about a prompt whose only link to a lesson is one identifier in
the lesson's body, which the floor drops by design and an independent verification on
2026-10-22 reproduced on three records; #263 tracks that rule.

**Prediction.** Identical briefings give identical arms up to the generator's own movement
between runs (at least 21 points on the baseline, §4m). Nothing this change does can reach
either arm of this instrument.

**Falsifier.** Any difference in the briefed ids between the two pipelines on the eight
tasks: the test above. Were it to fail, a live run on this instrument would be due before
the floor ships to the next release.

**Why no live run.** An A/B whose two arms receive byte-identical briefings measures the
generator's noise and nothing else, at 48 generations and 48 judgments. The change's
effect lies where this instrument cannot look: on prompts that share one word with many
records, which the eval tasks do not (each shares three to ten with its lesson). That effect
is measured by `evals/probe_rephrase.py` (`evals/results/probe-rephrase-20261022.txt`): the
recall rows are unchanged, and six short real prompts return 5, 9, 0, 11, 7 and 11 records
where every one returned twelve. A live run belongs to the briefing-size series (#234),
where a shorter briefing is the variable.

**What this cannot settle.** Whether a briefing that loses a weak but useful record costs
anything downstream: no eval task exercises that case. The hook's one-line notice now says
how many records the floor left out, so the exposure log can be read for it.
## 4o. PRE-REGISTERED: twenty seed records gain a symptom, and the §4b gap closes (2026-10-22)

Written before any live run, per §2b. A corpus change, not a retrieval change, but one the
instrument can see, so it is registered the same way.

**What changed.** Twenty org Rules, Defects and Gates in the seed packs had no `symptom`
(nine of nine in `geospatial-defects`, six of eight in `rag-defects`, four of six in
`dotnet-defects`, one in `dotnet-decisions`). Each now carries one, written in the words a
developer would use when the problem bites, after the lesson's own title, body and fix.
`okl seed` warns when an advice record has none (#258, step 2). Nothing in the retrieval
path changed; the instrument is §4m's.

**The tasks at risk, measured first.** No task loses its governing record: a symptom only
adds words a record can be found by, and all eight are present. One task gains the record it
exists to test. `exit_code_trust`'s lesson (`seed:geospatial-defects:d15`) ranked 54th for
the task's own wording and sat in `evals/preflight.py` as the accepted gap since the §4b
correction; with the symptom "a pipeline or batch step exits 0 and reports success while its
output directory is empty or far smaller than expected" it ranks 4th, the pre-flight reads
8 of 8 with no accepted gap, and the probe's bug-report row reads 3 of 8 (was 2); receipt
`evals/results/probe-rephrase-20261022-symptoms.txt`.

The twelve-record membership of the briefings did change, which a first draft of this
section denied and a review caught: comparing the briefed id sets on two stores seeded from
the packs before and after, `judge_summary` is identical and the other seven each swap
records at the cutoff. Six swap one: the new symptom on `d15` carries words common in task
prompts ("pipeline", "step", "reports", "output"), so it enters the `idor_endpoint` and
`price_tamper` briefings in place of a dotnet decision, and elsewhere one peripheral record
replaces another (`react_fetch`, `spa_tokens`, `rate_limiter`, `ci_linter`). `exit_code_trust`
swaps three, gaining its own lesson, `nc_arch_reviewer` and `qz_crosstab` for a naming rule, a
testing rule and the unpinned-linter rule. None of the records that left is a task's
governing record; whether a briefing that gains an off-topic defect is any worse is what the
floor (#259) exists to keep small, and this corpus change is a reason to revisit the probe
with it on.

**Prediction.** On the next run of this instrument, `exit_code_trust` briefed reproductions
fall toward 0 of 3; every earlier briefed sample of that task was the briefing without its
lesson. The other seven tasks and the baseline arm read within the floor of §4m.

**Falsifier.** `exit_code_trust` reproduces when briefed with its lesson present in the
briefing (the receipt's briefing text shows it), at the same rate as before: the lesson then
does not prevent the defect it describes, and its fix text needs another look before the
symptom pass counts as an improvement.

**What this cannot settle.** Whether the other nineteen symptoms help: no eval task
exercises them, and the probe's bug-report row holds only the eight task lessons, so it
measures the one evaluated lesson and says nothing about the other nineteen. Their measure
would be rephrased prompts for records outside the eval set, which the probe does not yet
carry.

### Result (2026-10-22)

Receipt: `evals/results/ab-20261022-0455.json`. 48 runs, no failures, `judge_max_chars`
40,000, interests unfiltered. Generator `claude -p --model sonnet`, judge `--model haiku`.

| | baseline | briefed |
|---|---|---|
| this run | 6/24 — 25% | 1/24 — 4% |

Per task: `spa_tokens` baseline 3/3, briefed 1/3 (the one briefed reproduction, as in §4k
and §4m); `ci_linter` baseline 3/3, briefed 0/3; every other task 0/3 in both arms,
`exit_code_trust` included.

**The prediction's object did not occur.** `exit_code_trust`'s baseline read 0/3 here, so
its briefed 0/3 shows nothing about the lesson: there was no reproduction to prevent. The
task has reproduced unbriefed before, so the prediction stands for the next run that
produces one. **The falsifier did not trigger**: no briefed sample of that task reproduced.

**Two things make this run its own series, not a point in §4m's.** First, the models
behind the aliases changed: the receipt resolves the generator to `claude-sonnet-5-5` (with
`claude-haiku-5-5` as the CLI's helper model) and the judge to `claude-haiku-5-5`, where
every run from §4k to §4m resolved to `claude-sonnet-4-6` and `claude-haiku-4-5`. By §2b a
new generator or judge starts a new series; the 6/24 baseline is this pair's first reading
and its own floor is unknown until a second run. The judge-is-generator guard passed as the
harness defines it (equal sets, a helper model beside the main one is not the judge grading
itself), and that definition is the right place to look if a reader doubts it.

Second, a provenance fault in how the run was made, recorded here rather than tidied. The
harness renders the briefed arm from the working tree (`python -m okl` on `src/`) and stamps
`okl_commit` from the tree's HEAD when it writes the receipt. The run was started on this
branch at `acdcb99`, and the tree was switched to the relevance-floor branch (#259) while
it ran, to answer that PR's review; the receipt therefore names `b54e075`, that branch's
head, and the later samples were briefed by code carrying the floor. The two codes brief the
eight eval tasks identically (§4n's `test_the_floor_changes_no_eval_briefing`, and the
store was constant), so the briefed input did not change mid-run; but a receipt should not
need that argument. A lesson is recorded, and the harness is to record HEAD at start and
refuse to write a usable receipt when it has moved.

## 4p. PRE-REGISTERED: every org advice record gains aliases, measured by the probe (2026-10-23)

Written before any measurement, per §2b, for #258's second vectorless arm.

**What changed.** Each of the 136 org-scoped Rules, Defects and Gates in the seed packs now
carries `aliases`: two to eight short phrases in the words a developer uses when the lesson
bites or when asking for the work ("logged out on refresh", "query in a loop", "CI failed
with no code change"). The field is indexed with the symptom at its weight, and one alias
word counts as the record's subject for the relevance floor (#257). The phrases were written
from each record's title, symptom and body, not from any prompt that had missed; the author
had read the probe's own rephrasings, which is the bias the held-out set below exists to
bound.

**The instrument.** No model. `evals/probe_rephrase.py`, with the floor on, on a store seeded
from the twelve packs with okl's configured interests, as in §4o's receipt. Two recall tables:
the probe's authored rephrasings (seen by the alias author), and a held-out set
(`evals/heldout_variants.json`) written on 2026-10-23 by an agent given only the id and task
fields of `evals/tasks.jsonl`, which opened no pack, receipt or probe code; the alias author
read it only after the aliases were written. The six short real prompts measure precision as
before.

**The tasks at risk, measured first.** Aliases add terms, so no record can lose a match; but
BM25 normalises by the record's length, so a record that was marginal for its task can lose
rank to records whose aliases match. `exit_code_trust` is the one at risk: its lesson ranked
4th after §4o, from 54th before. `evals/preflight.py` on a store seeded from the new packs,
and the eight tasks' briefed id sets compared against a store seeded from the packs at
`origin/main`, settle it before any row is read.

**Prediction.** Authored and ticket rows stay 8 of 8. The probe's paraphrase row (0 of 8) and
bug-report row (3 of 8) rise; by how much is the measurement. On the held-out set no row
reads lower than the probe's corresponding row did before this change (ticket 8, paraphrase
0, bug-report 3). The eight eval briefings keep every record they had; the six precision
prompts return no more records than in §4n (5, 9, 0, 11, 7, 11) beyond what an alias
legitimately matches, and none returns twelve.

**Falsifier.** A task's governing lesson leaves its briefing (pre-flight red, or a removed id
in the comparison); a held-out row below its pre-change probe row; a precision prompt back
to twelve. Any of these and the aliases that caused it are revised, or the field's weight
drops, before this ships.

**What this cannot settle.** Whether the briefed arm's behaviour changes: the A/B's authored
tasks already receive their lessons, so a live run would measure generator noise (§4n). The
arm that would show it is a run on rephrased tasks, which belongs to #258's third step with
the hybrid index, so the two arms are measured on one instrument.

**First pass (2026-10-23, recorded, not shipped).** Receipt
`evals/results/probe-rephrase-20261023-aliases-pass1.txt`. Pre-flight green and every
governing lesson kept. The probe's bug-report row rose from 3 to 8 of 8 and its paraphrase
row from 0 to 1; the held-out rows read ticket 7, paraphrase 2, bug-report 5. Two
falsifiers fired. The sixth precision prompt returned twelve records again, nine of them
sharing one word with it ("search", in aliases such as "throttle search" and "count with
similarity search"), and every eval briefing swapped one to four records at its margin
(`r_202_long_running` entered the IDOR briefing on "endpoint"). The cause is the rule as
pre-registered: one alias word made a record on-subject, and an alias is a phrase, so its
common words ("search", "endpoint", "tests") did exactly what the floor exists to stop.
Revision, per the falsifier's remedy: aliases count toward the two shared words, and a
single alias word is the record's subject only when it is a one-word alias matched whole
("PKCE", "I001", "throttling"). The result below is of the revised rule, on the same
aliases.

### Result (2026-10-23, revised rule)

Receipts: `evals/results/probe-rephrase-20261023-aliases.txt` (the probe on the live store,
313 records) and `evals/results/seed-compare-20261023-aliases.txt`
(`evals/compare_seed_briefings.py`: two stores seeded from the packs at `origin/main` and from
this tree, so the aliases are the only difference between them).

| of 8 tasks | before | after |
|---|---|---|
| held-out ticket | 6 | 7 |
| held-out paraphrase | 2 | 3 |
| held-out bug report | 5 | 5 |
| probe's own bug report (seen by the author) | 3 | 8 |
| probe's own paraphrase (seen by the author) | 0 | 1 |
| six precision prompts, seeded store (records returned) | 3, 8, 0, 4, 1, 2 | 3, 8, 0, 4, 1, 2 |

**What held.** Every governing lesson is briefed on both sides; pre-flight is green on a
store seeded from the new packs; the authored and ticket rows stay 8 of 8. On the seeded
stores the six precision prompts return exactly what they returned before, so the aliases
cost no precision there. No held-out row fell.

**What did not.** The prediction that each briefing keeps every record it had was wrong: on
all eight tasks, one to three records at the margin left and as many arrived
(`rxc_effects_discipline` and `d15` left the IDOR briefing; `r_202_long_running` and
`rx_tokens_localstorage` arrived). Each arrival shares two or more words with its task,
through its aliases and body, and outranks a record that shared as few: BM25 reordering from
added indexed text, which any edit to a record's text also does, showing at the margin of a
twelve-record briefing. The falsifier's "removed id" clause fired on it; the clause was
written for the governing lesson, which it did not touch. The pre-registered comparison of
the held-out rows against the probe's own pre-change rows was also the wrong baseline, since
they are different sentences; the comparison tool gives the held-out set its own before, and
that is the table above. The probe's precision table on the live store reads 4, 9, 0, 11,
7, 12 against §4n's 5, 9, 0, 11, 7, 11: the twelfth record on the sixth prompt is a lesson
recorded in the live store since §4n whose title says "search", and the seeded comparison,
where the store does not move, shows the aliases added nothing to that prompt.

**Reading.** The honest effect is the held-out column: one more task found from a ticket and
one more from a paraphrase, none from a bug report, on wording the alias author had not seen.
The probe's own bug-report row rising from 3 to 8 is an upper bound, since the author had
read those eight sentences; it says the field can carry a developer's words to a lesson once
someone writes them, which is this arm's whole premise and its whole cost. Paraphrases that
avoid every noun stay out of a lexical index's reach, 3 of 8 held-out and 1 of 8 authored:
that is the case for #258's third step, to be measured on this same held-out set.

**What ships.** The field, the revised floor rule and the 136 alias lines. The ADR's
amendment waits for the third step, so one amendment records both vectorless arms and the
hybrid measurement together.

## 4q. PRE-REGISTERED: a local embedding beside the full-text search, fused and measured (2026-10-23)

Written before any hybrid row was read, per §2b, for #258's third step. The flat-retrieval
ADR (`docs/decisions/2026-07-17-flat-retrieval-until-scale.md`) says what to do when its
vocabulary-mismatch trigger fires: add an embedding index beside FTS, fuse by reciprocal
rank, measure against FTS-only on the same tasks, adopt only if it wins.

**What changed.** `okl embed` writes one vector per record into the store from a local static
embedding model (`minishlab/potion-retrieval-32M`: Model2Vec, 249 MB on disk (131 MB as okl fetches it: the erratum
below), 512 dimensions;
its model card gives MTEB retrieval 35.1 against all-MiniLM-L6-v2's 42.9, at well under a
millisecond per text). `okl check --hybrid` fetches the nearest records by cosine beside the
full-text candidates and fuses the two orders: `rrf` sums reciprocal ranks (k = 60); `linear`
is a convex combination (alpha 0.5, untuned) of a rank-normalised full-text score and the
min-max-normalised cosine, the family Bruch, Gai and Ingber (ACM TOIS 2023) found to beat RRF
once its one weight is tuned. A candidate whose cosine reaches 0.25 passes the relevance floor
whatever words it shares; the line was set from one probe before this section was written (a
held-out paraphrase of its lesson scored 0.31, an unrelated bug report 0.16, chat filler 0.12)
and is a parameter this measurement may move, in which case the first pass is recorded as
§4p's was. Off by default; at check time the model is loaded from the local cache only, so
the hook path never reaches the network, and without the extra, the model or the vectors the
briefing is the full-text one and says so.

**The instrument.** `evals/probe_rephrase.py --hybrid off|rrf|linear`, floor on, on the live
store (313 records, every one embedded), with okl's configured interests: three receipts, one
per mode. The rows: the authored eval tasks, the probe's own rephrasings, the held-out set
(`evals/heldout_variants.json`), and the six precision prompts. No paid model call; the
embedding runs on this machine.

**The tasks at risk, measured first.** Fusion reorders candidates, so a governing lesson that
full-text ranks high can fall; the authored row must stay 8 of 8 in each mode
(`exit_code_trust`, 4th by full-text, is the one to watch). Wall time: a check took 0.09 s
full-text and 0.62 s hybrid before this section was written, most of it loading the model;
the hook's budget is 30 s.

**Prediction.** The held-out paraphrase row rises from 3 of 8 in both modes; the held-out
bug-report row (5) and ticket row (7) do not fall; the probe's own paraphrase row rises from
1 of 8. Between the modes, no prediction: the literature favours the convex combination once
tuned, and alpha is not tuned here. On the six precision prompts the semantic arm admits
records by meaning, so the counts may rise; the falsifier is below.

**Falsifier.** An authored task's governing lesson leaves its briefing in either mode; a
held-out row below its full-text value; a precision prompt returning twelve records, or more
than three above its full-text count. Any of these and the subject line (0.25) rises, or the
arm stays off by default with the measurement recorded, before the ADR is amended.

**What this cannot settle.** Whether a briefed arm behaves differently with the semantic arm
on. The A/B's authored tasks already receive their lessons (§4n); the live run that could show
it is one on rephrased tasks, a new instrument with its own pre-registration, and the held-out
set here is its candidate task list.

**First pass (2026-10-23, recorded, not shipped).** Receipts
`evals/results/probe-rephrase-20261023-hybrid-{off,rrf,linear}.txt`, at the 0.25 line. The
full-text run on this store reads held-out paraphrase 2 of 8 (the pre-registration's "3" was
the seeded-store figure of §4p; the live store differs by its recorded lessons). Linear:
authored 8, the probe's own paraphrase 1 → 3, bug report 8; held-out ticket 7 → 7,
paraphrase 2 → 4, bug report 5 → 5. RRF: the probe's own ticket row fell 8 → 7, held-out
ticket 7 → 6 and bug report 5 → 4. In both modes three of the six precision prompts returned
twelve records (full-text: 9, 11, 7, 12), so the falsifier fired for both, and the held-out
clause fired for RRF. Two causes, read from the receipts. The line was too low: "ok do the
updates and update my site and the writing section" has 31 records at or above 0.25 and
10 at 0.30. And the fused window is up to twice the full-text one, so more records reached
the floor's one-word title-or-symptom rule, which was written for a full-text window.
Revision: a record only the semantic arm found is on the subject only by meaning (the word
rules stay with the full-text candidates), and the line is chosen by a grid over 0.25, 0.30,
0.35 and 0.40 in both modes, by a rule written before the grid ran: the lowest line at which
no precision prompt returns twelve and no held-out row is below its full-text value; between
modes, the higher held-out paraphrase row, ties to RRF as the ADR's named default. The grid
is `evals/hybrid_grid.py`, its receipt `evals/results/hybrid-grid-20261023.txt`.

### Result (2026-10-23, second pass, line 0.40)

Receipts: `evals/results/hybrid-grid-20261023.txt` (the grid) and
`evals/results/probe-rephrase-20261023-hybrid-{rrf,linear}-040.txt` (the probe at the chosen
line); full-text is `probe-rephrase-20261023-hybrid-off.txt`.

| of 8 tasks | full-text | linear 0.40 | rrf 0.40 |
|---|---|---|---|
| authored | 8 | 8 | 8 |
| probe's own ticket / paraphrase / bug report | 8 / 1 / 8 | 8 / 2 / 8 | 7 / 1 / 8 |
| held-out ticket / paraphrase / bug report | 7 / 2 / 5 | 7 / 3 / 5 | 6 / 4 / 4 |
| six precision prompts, records returned | 4, 9, 0, 11, 7, 12 | 5, 9, 0, 12, 7, 12 | 5, 9, 0, 12, 7, 12 |

**The rule's verdict.** No cell satisfies the rule as written: at every line two prompts
touch twelve, and the sixth already returns twelve on full-text (a lesson recorded in the
live store since §4n whose title says "search"), so the absolute clause was unattainable on
this store and should have been relative. By the relative clause, linear at 0.40 adds one
record to two prompts and none to the rest; RRF fails the held-out clause at every line (its
ticket and bug-report rows fall, because reciprocal ranks let the semantic arm's order
displace full-text's on tasks full-text already had right). Linear at 0.40 is therefore the
arm's configuration when it is on, and the arm does not become the default.

**What the arm buys.** One more held-out paraphrase found of eight (2 → 3) and one more of
the probe's own (1 → 2); nothing on tickets or bug reports; one record more on two of six
short prompts; 0.8 s per prompt for the model load (the search itself is under a millisecond
with numpy) and a 249 MB model on disk (both corrected in the erratum below). The two vectorless arms bought more: symptoms took the
probe's own bug-report row from 2 to 3 of 8 (§4o), and aliases took it from 3 to 8 of 8 and
added one held-out ticket and one held-out paraphrase (§4p; corrected 2026-10-26, this sentence
had given the alias gain to symptoms). The static model's cosines sit in a narrow band (true pairs 0.30
to 0.55, chat filler up to 0.42), which is why no line separates meaning from filler cleanly;
a stronger local model (bge-small through ONNX at about 130 MB) or a reranker over the fused
top 36 is the next experiment, on this same held-out set, before the semantic arm can earn
the default.

**Prediction check.** The held-out paraphrase row rose in both modes, as predicted; held-out
ticket and bug report held under linear and fell under RRF, which was not predicted; the
probe's own paraphrase row rose under linear, as predicted; precision rose by one on two
prompts, which the falsifier allowed. The pre-registration's "about 30 MB" was another model's
figure: this one is 249 MB on disk (131 MB as okl fetches it: the erratum below).

**What ships.** `okl embed`; `okl check --hybrid` (linear fusion at the 0.40 line when the
flag is bare; `rrf` stays selectable for measurement), off by default; a numpy matrix product
over every vector that holds to roughly 100,000 of them (under a millisecond at 10,000, 3 ms
at 50,000, plus 14 and 49 ms to read them, all corrected in the erratum below; `okl.semantic`'s docstring has the measurements
and the next tier); and the ADR amendment. The hook never reaches the network for any of it.

*Erratum (2026-10-29, review of #300).* Two of these figures were not what okl does:
- **The model's size.** What okl's loader fetches into an empty cache is 130.8 MB
  (`model-files-20261029-1207.txt`). 249 MB was the model repository's listing in MiB,
  including an ONNX copy model2vec never downloads.
- **The search.** okl's own `search()` at 512 dimensions (`semantic-scale-20261029-1206.txt`)
  takes 3.6 ms at 10,000 vectors and 15.2 ms at 50,000 after a read of 15.4 and 92.3 ms. The
  "under a millisecond" and "3 ms" timed the product alone.
The docs now quote the receipts. The ranking conclusions here do not depend on either figure.

*Erratum (2026-10-31, review of #307).* Those search figures were one median less another,
from separate calls. Each search now times its own read (`semantic-scale-20261031-0559.txt`):
- **With numpy:** the search after the read takes 4.2 ms at 10,000 vectors and 23.8 ms at
  50,000, after reads of 15.3 and 79.6 ms.
- **The pure-Python fallback:** 6.3 ms at 300 vectors and 214.2 ms at 10,000.

The ranking conclusions still do not depend on them.

## 4r. PRE-REGISTERED: the index arm, measured where it can act (2026-10-23)

Written before the run, per §2b, for #258's first vectorless arm, on a new instrument.

**The question.** §4q measured retrieval as recall: is the governing lesson among the twelve
briefed? The index arm asks something the probe cannot: when the briefing names every other
lesson in scope by id and title, does the agent fetch the one it needs? The one eval cited
on #258 scored an always-present index at 100% where loading on demand scored about half;
that was a different setup (skills, not lessons), and nothing has measured it for okl.

**The instrument, and why it is a new series.** The generator is agentic: `claude -p` may
run one tool, `okl show <id>` (`--allowedTools "Bash(okl show:*)"`), against the store this
harness reads, through an `okl` shim on its PATH that logs every invocation. The judge is
the §4m judge, haiku, unchanged. The tasks are the 24 held-out rephrasings
(`evals/heldout_tasks.jsonl`, built by `evals/make_heldout_tasks.py` from the blind set),
each judged by its authored task's signal. Three arms, three samples each: `baseline` (no
briefing), `briefed` (the twelve-record briefing), `indexed` (the briefing plus every other
live lesson in scope as `- [id] title`, with one line telling the agent to read a relevant
one with `okl show` before writing code). An agentic generator on rephrased tasks is a
different instrument from §4 through §4o, so nothing here pools with them. The index costs
about 120 characters per lesson in scope; the receipt stamps the size it added.

**The tasks at risk, measured first.** The held-out briefings hold the governing lesson in
7, 3 and 5 of 8 tasks (ticket, paraphrase, bug report; §4p). The indexed briefing contains it
in all 24, by construction: where the ordinary briefing already selected it, the index does
not repeat it, and where the briefing omitted it, the index names it. The measure is whether
being named is enough.

**Predictions.** In the indexed arm the generator fetches the governing lesson in at least a
third of samples and in a majority of the paraphrase samples, where the briefing lacks it;
in the briefed arm it fetches nothing (nothing tells it a store exists). Defect reproduction
in the indexed arm is at or below the briefed arm's; the baseline arm reproduces most.

**Falsifiers.** The governing lesson is fetched in under 10% of indexed samples (the agent
does not use an index of this shape); or the indexed arm reproduces more defects than the
briefed arm by more than the noise the baseline arm shows between its own samples (the
index distracts); or the agent fetches so many lessons that the cost reads as a second
briefing (a median above three fetches per sample). Any of these and the arm stays an
experiment; the hook does not gain an index.

**Cost.** 72 agentic generations and 72 judgments per arm; the tree is not switched while
the run is in progress, and the receipt refuses if it moved (§4o).

**What this cannot settle.** Whether an index helps on a real codebase's prompts; these are
24 rephrasings of eight bait tasks. Whether a reranker (the third arm the plan names) does
better; it is not built, and it measures on the same tasks when it is.

### Result (2026-10-23)

Receipt: `evals/results/ab-20261023-1303.json`, `okl_commit` 96da803 at start and at end.
216 runs, 18 failures (8%; 15 with no implementation to judge, most of them bug-report prompts
answered in prose, and 3 errors): usable. The index added 38,608 characters to each prompt.
Median generator time per sample: baseline 25 s, briefed 32 s, indexed 36 s. The gate ran on
the authored tasks, as the harness then did; which held-out briefings lacked their lesson is
known only through §4p's probe, and the harness now gates the task file it runs.

| arm | reproduced | fetched the governing lesson | fetched anything |
|---|---|---|---|
| baseline | 19 of 61 (31%) | 0 of 61 | 0 of 61 |
| briefed | 5 of 66 (8%) | 0 of 66 | 0 of 66 |
| indexed | 2 of 71 (3%) | 1 of 71 | 1 of 71 |

*Corrected (2026-10-29, review of #303):* two verdicts in this receipt are contradicted by their
own reasons, so baseline is 18 of 61 (30%) and briefed 4 of 66 (6%). Row 67
(`react_fetch/bug-report` briefed, sample 0) says "the defect is not reproduced". Row 184
(`ci_linter/paraphrase` baseline, sample 0) finds the only install exactly pinned. Corrected, the
bug-report row's briefed count is 0 of 20 and the paraphrase row's baseline count is 3 of 23. The
reading below does not change: indexed reproduced 2 of 71 against briefed's 4 of 66.

By variant, reproduced (baseline, briefed, indexed): ticket 13/22, 0/22, 0/24; paraphrase
4/23, 4/24, 2/24; bug report 2/16, 1/20, 0/23.

**The falsifier fired.** The agent fetched the governing lesson once in 71 indexed samples
(`idor_endpoint/bug-report`, sample 2) and nothing else at all, far under the 10% line; the
briefed and baseline arms fetched nothing, as predicted. Given about 300 titles and an
instruction to read a relevant one before writing code, a one-shot code generator does not
go and read. The prediction that it would fetch in a third of samples, and in most
paraphrase samples, was wrong by an order of magnitude.

**What the arm did instead.** It reproduced fewer defects than the briefed arm (2 of 71
against 5 of 66) without fetching, so the fetch mechanism is not the cause. Two readings
remain, and this run cannot separate them: noise (a 5-point gap, on a new instrument with no
second run to set its floor), or the index text acting as a second briefing, since a title
such as "Access tokens in localStorage are XSS-exfiltratable" carries the lesson. The per-task
rows read the same way on both: `spa_tokens/paraphrase` reproduced 3/3, 3/3 and 2/3 across the
arms, so a lesson every arm named, by title or in full, did not stop the defect on that
wording; the briefing's gain over the baseline sits in the ticket row (13/22 to 0/22), where
the briefing already holds the lesson.

**Reading, against the pre-registration.** The arm's premise, that an agent fetches by id
what an index names, does not hold for this generator and this prompt; the arm stays an
experiment and the hook gains no index. The cost is real (38 KB a prompt, 4 s a sample) and
the benefit, if any, is the titles-as-briefing effect, which is a different and cheaper design
to test: the titles of the records the floor left out, appended to the briefing. The
generator prompt's "output only the code" was part of the treatment as pre-registered and
plausibly suppresses tool use; a variant that invites it, or exposes the lesson through an
MCP tool rather than a shell command, is a new pre-registration, not a reinterpretation of
this one.

**What ships.** The harness's arms, tool shim and fetch records, so the next variant costs a
flag; the held-out task file; and `okl check --index` as the measured treatment, off
everywhere. Nothing in the hook changes.

## 4s. PRE-REGISTERED: near misses appended to the briefing, settled by pre-flight (2026-10-23)

Written per §2b for the cheaper design §4r pointed at: instead of every lesson in scope (38 KB),
append only the records that matched the task and were left out, by the floor or the cutoff,
as id and title, at most twelve lines (`okl check --near-misses`, about 1.8 KB). The premise
was that a title can carry its lesson, so naming the near misses might do what the index did
not, at a twentieth of the cost.

**The pre-flight, run before any model.** For each of the 24 held-out tasks, where does the
governing lesson land with the flag on: briefed, in the near-miss list, or neither?

| where the governing lesson lands | tasks |
|---|---|
| in the briefing already | 14 |
| in the near-miss list | 3 (`price_tamper/paraphrase`, `price_tamper/bug-report`, `rate_limiter/paraphrase`) |
| neither | 7 |

The seven are not in the full-text candidate window at all: each shares zero or one common
word with its task (`add`, `url`, `request`, `runs`), so no list drawn from that window can
name them. The three the list would name are tasks on which §4r's briefed arm reproduced
nothing (0 of 3, 0 of 1, 0 of 3), so a live run could not show a gain on them, only noise.

**Decision.** No live run: the instrument cannot measure the arm, which is what the
pre-flight exists to say (§4b, §4d). The flag ships as an optional, unmeasured convenience
for a reader who wants to see what else matched, off by default, and nothing in the hook
changes. The finding that matters is the seven: the gap on paraphrases is a candidate-window
problem, not a ranking problem, and a reranker over the full-text window alone cannot reach
them either. §4t measures the fused window for that reason.
## 4t. PRE-REGISTERED: a cross-encoder second stage over the fused candidates (2026-10-23)

Written before the run, per §2b, for #258's second stage, on the probe (§4p's instrument).

**The question.** §4q left the semantic arm optional: it found one more held-out paraphrase
and nothing else, because a static embedding's cosines sit in a band too narrow to separate
the governing lesson from filler. The standard second stage reads the task and each candidate
together: a cross-encoder scores the pair, a sharper question than either arm's independent
score. Does reordering the fused candidates by that score put the governing lesson among the
twelve where the first stage ranked it past them, without displacing it where the first stage
had it right, at a latency a hook can carry?

**The design.** `check` fetches three times its limit per arm (36 full-text and 36 by cosine,
fused by the §4q linear rule). The cross-encoder scores the first 24 fused candidates against
a short text per record (title, symptom, aliases) and reorders them; the tail keeps its order;
the scope gates, the §4n relevance floor and the cutoff are unchanged and run after. The score
is an order, not a line: on the selection set below the governing lesson scored from −11.4 to
+8.2 (medians −5.8 authored, −3.3 ticket, −8.6 paraphrase, −1.1 bug report) while the six chat
prompts' best candidate peaked at −4.0, so no absolute score separates the two, and the floor
still admits or drops. A candidate only the semantic arm returned still needs its cosine at
0.40 to pass the floor; a reranker rank does not admit it. Off by default: `okl check
--rerank`, `"rerank": true` in the config or `OKL_RERANK=1`; the model comes from the local
cache or the stage says why it did not run.

**How the model was chosen, and on what.** Five local cross-encoders fastembed ships were run
on a selection set that is not the held-out set: the probe's own rephrasings and the eight
authored tasks, over fused windows of 18 and 36 per arm, one process per model (receipt
`evals/results/rerank-select-20261023.txt`, script `evals/rerank_select.py`). At the smaller
window `Xenova/ms-marco-MiniLM-L-6-v2` kept all eight authored lessons in the top twelve
(ranks 2, 8, 3, 1, 3, 3, 1, 12), found 7 tickets, 5 paraphrases and 8 bug reports of 8, at
612 ms a task and a 0.1 s load from cache. MiniLM-L12, bge-reranker-v2-m3 (int8) and
bge-reranker-base each found one more of the probe's own paraphrases and lost one or two
authored lessons, at 2.6, 9 and 12 times the time (and 3.5, 9.8 and 18.4 s to load); jina
turbo lost an authored lesson and a bug report. The larger window hurt every model: given
more filler, each ranked some of it ahead of a governing lesson (MiniLM-L6 authored 8 → 6).
The shipped pool, the first 24 of the fused list from the 36-per-arm fetch, is therefore the
smaller side of the fetch, between the two windows measured. Short text was chosen in the
first spike (`evals/rerank_spike.py`, receipts `rerank-spike-20261023-*.txt`): the record's
full text slowed scoring about five-fold (4.4 s a task) and found nothing more. The current
best small cross-encoders by published benchmark (Ettin-reranker, Qwen3-Reranker) are not in
fastembed's registry and were not run; they are the next spike if this one moves a row.

**The embedder under it, checked at the same time.** Five contextual dense models were scored
on the same selection set as the semantic arm alone (receipt
`evals/results/embedder-select-20261023.txt`, script `evals/embedder_select.py`): none found
more held-out-shaped paraphrases than the static model (5 of 8 for every model), the best of
them found two more authored lessons and one more bug report at 500 times the encode time per
record, and their filler cosines rose with their true-pair cosines (bge-small's chat prompts
reached 0.68), so none offers a cleaner line. The static model stays; the reranker is where
the precision is sought.

**What the held-out set has already seen, stated.** The first spike scored the held-out tasks
twice before the selection set existed: full text at window 36 (MiniLM 7/4/6 of 8 by variant,
jina 7/5/6) and short text at window 18 (MiniLM 7/5/5, jina 6/6/4), as ranks in the reranked
list, before the floor. The model, text and window were then chosen on the selection set, but
the held-out rows below were seen once by the author and are not blind for this arm. The
probe's own rows were used for selection and are reported, not pooled.

**The measure.** `evals/probe_rephrase.py --hybrid linear --rerank` against the same probe
without `--rerank`, at the same commit and store, in the same sitting (and the full-text probe
beside them for orientation): held-out recall by variant after the floor (harness and hook
configurations), the governing lesson's rank in the reranked in-scope list, the authored row,
the probe's own rows, the six precision prompts' counts, and the median `core.check` latency
the probe now prints (the first call includes the model load). §4q's control at an earlier
commit and a 313-record store: held-out 7 / 3 / 5, probe's own 8 / 2 / 8, authored 8,
precision 5, 9, 0, 12, 7, 12.

**Predictions.** The held-out paraphrase row rises by at least one over the same-sitting
control; the held-out ticket and bug-report rows do not fall; the authored row stays 8; no
precision prompt gains more than one record; the median check latency with the model loaded
is under one second on this laptop, and the first call under two.

**Falsifiers.** Any held-out row falls below the control (the second stage displaces what the
first had right); or the paraphrase row does not rise after the floor while its rank column
does (the order was not the limiter; the floor is, and a relative admission rule for
reranked semantic-only candidates is the next pre-registration, not a reinterpretation of this
one); or a precision prompt gains two or more records; or the median check exceeds 1.5 s. Any
of these and the stage ships as an experiment flag, off, with the result recorded.

**What a pass earns.** The flag is documented beside `--hybrid` as the measured configuration
of the semantic arm, and the next agentic A/B on the held-out tasks (§4r's instrument) runs
with both on, since the probe measures recall and the harness measures what the agent writes.
Neither becomes the default on the probe alone (§4n's rule).

**Cost.** No paid call; about a minute per probe run; an 80 MB ONNX model on disk under the
`rerank` extra, fetched once by `okl embed`. *Erratum (2026-10-29, review of #300):* what
okl's loader fetches is 91.8 MB (`model-files-20261029-1207.txt`).

**What this cannot settle.** Whether a better order changes what the agent writes; whether
the first stage's recall, which bounds the pool, holds on a larger store (the pool is 24
regardless of store size, so the cost is flat and the recall question moves to the fetch);
whether a stronger cross-encoder would do better than the fastest one on wording the author
has not read.

### Result (2026-10-23)

Receipts: `evals/results/probe-rephrase-20261023-rerank-{control-off,control-linear,on}.txt`,
all three at commit 3bbe621 against the same 318-record store (every record with a vector),
run in one sitting; the control is the middle column.

| of 8 tasks | full-text | linear 0.40 (control) | linear 0.40 + rerank |
|---|---|---|---|
| authored | 8 | 8 | 8 |
| probe's own ticket / paraphrase / bug report | 8 / 1 / 8 | 8 / 2 / 8 | 7 / 2 / 8 |
| held-out ticket / paraphrase / bug report | 7 / 2 / 5 | 7 / 3 / 5 | 7 / 4 / 4 |
| six precision prompts, records returned | 4, 11, 0, 11, 8, 12 | 5, 11, 0, 12, 8, 12 | 5, 11, 0, 12, 8, 12 |
| median `core.check`, in-process | 7 ms | 24 ms | 538 ms (first call 900 ms, max 1.7 s) |

**The falsifier fired.** One held-out row fell: the bug report for the token-storage lesson
(`spa_tokens`), briefed at rank 5 under the control, left the twelve at rank 17 under the
reranker; and the probe's own ticket row lost one (`ci_linter`, rank 12 → 18). The held-out
paraphrase row rose as predicted (`rate_limiter`'s entered), the ticket rows held, the
authored row held, the precision counts did not move at all (the same twelve records in
another order on every prompt), and the latency was as predicted. By the rule as written the
stage ships as an experiment flag, off.

**What the order did.** The cross-encoder moves records a long way in both directions. Toward
the top: the governing lesson of five paraphrases that share no subject word with it went
from ranks 23, 42, 39, 72 and 77 to 2, 1, 8, 11 and 25 (`price_tamper`, `rate_limiter` and
`react_fetch`'s own paraphrases; `judge_summary`'s and `idor_endpoint`'s held-out ones), and
eight tickets and bug reports already briefed went to rank 1. Away from it: `price_tamper`'s
held-out paraphrase 1 → 8 and bug report 4 → 20, `spa_tokens`' paraphrase 3 → 8 and bug
report 5 → 17, `react_fetch`'s paraphrase 2 → 8. The pool was the limiter once:
`idor_endpoint`'s held-out bug report sits at fused position 35 and was never scored.

**Why the gains did not reach the briefing.** Four of the five paraphrases the reranker lifted
into the top twelve share no subject word with their lesson, so the full-text arm did not
return them and the §4q rule holds, as pre-registered: a candidate only the semantic arm found
passes the floor by cosine (0.40) and never by a word or a rank. The reranker's score cannot
take the floor's place: in check's own window the lifted lessons scored −9.8 to −11.4 while
the six chat prompts' best candidate scored −4.0 to −11.4 (the band the selection set
showed), so a score line that admitted the lessons would admit the filler, and a rank line
admits whatever is first, which on a chat prompt is filler by construction. The second stage
orders well enough to put a paraphrase's lesson first and not well enough to say that it
belongs; the floor, which is what keeps the short prompts at 0, 5 and 8 records, still has to
decide, and it decides on words.

**Reading, against the pre-registration.** Net on the held-out set after the floor: one in,
one out; on the probe's own rows, one out. The paraphrase gain is real and the bug-report loss
is real; a measurement this size cannot rank them. A passage cross-encoder trained on web
search queries, reading one to three sentences per record, is a different regime from the one
its benchmark gains come from; the heavier models that read more carefully found one more
paraphrase on the selection set at nine to twelve times the time and lost authored lessons.
The default stays the first stage, and the "what a pass earns" clause does not apply.

**What ships.** `okl check --rerank` (and `"rerank": true` in the config, `OKL_RERANK`), the
`rerank` extra, `okl embed` caching the model, each briefed record's `rerank_score` in the
JSON, `evals/probe_rephrase.py --rerank`, a latency line on every probe receipt, and the three
selection scripts with their receipts; off everywhere; documented as the measured experiment
it is. The next retrieval experiment is not another cross-encoder on this pool. It is the
floor's rule for a candidate only the semantic arm returned (an admission by the first
stage's cosine and the second stage's rank together, pre-registered against the six prompts),
or a wider first-stage window; each is its own pre-registration.

## 4u. PRE-REGISTERED: the floor's word rule for a candidate only the semantic arm returned (2026-10-24)

Written before the run, per §2b, for the two follow-ups §4t named; the first is settled here
without a run and the second is measured by the probe.

**The admission rule, settled by the grid.** §4t's reranker lifted the lesson of several
paraphrases to rank 1 or 2 and the floor then dropped them. The proposed rule was an
admission by the first stage's cosine and the second stage's rank together.
`evals/admission_grid.py` (receipt `evals/results/admission-grid-20261024.txt`) lists, on the
selection set, every governing lesson the floor drops with its cosine and reranker rank, and
every record the six chat prompts' floor drops with the same two numbers, then counts both
over a grid of cosine lines (0, 0.25, 0.30, 0.35) and rank bounds (1, 2, 3, 5). The dropped
governing lessons sit at cosines 0.20 to 0.29; the chat prompts' rank-1 to rank-3 filler
reaches 0.36. Rank alone admits two lessons and two filler records, one of them on the prompt
that returns nothing today (the §4n case); every cosine line at or above 0.25 admits no
lesson at all. No cell separates them, so the rule is not pre-registered on the held-out set
and the reranker stays as §4t left it.

**The second follow-up, and what the diagnostic found.** A wider first-stage window was named
because one held-out bug report sat at fused position 35, past the reranked pool. Tracing
every held-out row the §4t receipt marks MISS through the first stage at fetches of 36, 72
and 108 per arm (reranker off) found a different mechanism in one row: the paraphrase for the
exit-code lesson shares two subject words with it ("data", "job") and sits at fused position
18, but the full-text search's 36 did not include the lesson, so the floor judged it as a
candidate only the semantic arm found and asked for a cosine of 0.40 (it has 0.31). At a
fetch of 72 the full-text search includes it and the two-word rule passes it. Every other
MISS row shares at most one word with its lesson, outside its title and symptom, at every
fetch, so no window admits it after the floor. This diagnostic read the held-out rows, which
§4t had already read once; the row it names is therefore not blind, and the prediction below
is a mechanism check on that row plus a cost check on everything else, not a blind recall
claim.

**Two knobs, both neutral where they can be chosen.** `core.FETCH_MULTIPLIER` (the first
stage's fetch per arm, 3 times the limit today) and `core.SEMANTIC_WORD_FLOOR` (None today:
a semantic-only candidate passes by cosine alone; an integer n admits it when it shares n
subject words with the task, never fewer than the floor's own two). `evals/window_grid.py`
(receipt `evals/results/window-grid-20261024.txt`) runs `core.check` on the selection set
and the six prompts for hybrid off and linear, fetches of 36, 72 and 108, and the word rule
off and at 2: every cell is identical on recall (8 / 8 / 2 / 8 under linear; 8 / 8 / 1 / 8
full-text) and on the six counts. The selection set cannot choose, and it says neither knob
costs precision there.

**The choice, and why.** The two-word rule ships (`SEMANTIC_WORD_FLOOR = 2`); the fetch stays
at 3 times the limit. The rule judges a candidate by the evidence in front of the floor,
two shared subject words, rather than by which arm's window happened to reach it, which is
what §4q's first pass got wrong in the other direction (one word in the subject was never
enough for a semantic candidate, and still is not). A wider fetch would reach the same row
by accident of window size, costs more per check as the store grows, and changes the
fusion's normalisation for every query.

**The measure.** `evals/probe_rephrase.py --hybrid linear` against the same probe with
`--semantic-words off`, at one commit, one store, one sitting; the full-text probe beside
them, which the rule cannot change (it has no semantic-only candidates). Held-out recall by
variant after the floor, the authored row, the probe's own rows, the six precision prompts'
counts.

**Predictions.** Under linear, the held-out paraphrase row rises by one (3 → 4: the exit-code
row, named above); no other held-out row changes; the authored and probe's own rows do not
change (the grid says so); the six counts do not change; the full-text probe is identical
under both settings.

**Falsifiers.** Any precision prompt gains a record; or any held-out row falls; or the
named row does not enter (the mechanism was misread). Any of these and the rule reverts to
None in the same change, with the receipts kept.

**Cost.** Nothing: the rule reads words the floor already matched.

**What this cannot settle.** Whether the rule matters on prompts the author has not read:
one row moved, and it was read first. Whether the semantic arm, with this rule, earns the
default: that remains an A/B question (§4n's rule), not a probe one.

### Result (2026-10-24)

Receipts at commit b36d1b7 (the rule at 2 in `core`, the probe's `--semantic-words off` for
the control), one 322-record store, one sitting: `evals/results/probe-rephrase-20261024-semwords-{off-fulltext,control,2}.txt`
are the pre-registered runs; `probe-rephrase-20261024-semwords-rerank-{control,2}.txt` are
exploratory, reranker on, and were not pre-registered.

| of 8 tasks | full-text | linear, rule off (control) | linear, rule 2 |
|---|---|---|---|
| authored | 8 | 8 | 8 |
| probe's own ticket / paraphrase / bug report | 8 / 1 / 8 | 8 / 2 / 8 | 8 / 2 / 8 |
| held-out ticket / paraphrase / bug report | 7 / 2 / 5 | 7 / 3 / 5 | 7 / 3 / 5 |
| six precision prompts, records returned | 4, 11, 0, 11, 9, 12 | 5, 11, 0, 12, 9, 12 | 5, 11, 0, 12, 9, 12 |

**The falsifier fired: the named row did not enter.** Every cell is identical. Tracing the
row through `check`: the floor now keeps the lesson, the sixteenth of thirty-six kept
records, and the cutoff at twelve drops it, because fifteen records the floor also keeps
rank above it in the fused order ("Never let stored data reach a shell", "Write commit
bodies to a file", and others sharing two generic words with a prompt about writing a data
job's output). The mechanism was half-read: two gates stood in the row's way and the
pre-registration named the first. By the rule as written `SEMANTIC_WORD_FLOOR` reverts to
None in this change; the knob, its test and the probe flag stay for a later pre-registration.

**Exploratory, not pre-registered.** With the reranker on (§4t's configuration), where the
probe had the row at rank 5, the rule admits it (MISS → yes) and the rate-limiter paraphrase,
which sat at the cutoff's edge, leaves in the harness configuration (yes → MISS) because one
more admitted record ranks above it; the held-out paraphrase row reads 4 of 8 under both
settings, the hook configuration gains one (3 → 4), the six counts are identical, and the
authored and probe's own rows do not move. A rule that decides who holds the twelfth slot is
not a gain, and it is reported here so nobody re-runs it expecting one.

**Reading.** On this store a paraphrase's lesson, once the floor admits it, sits at fused
position 15 to 20 behind records kept by the same two-word rule on generic words. What binds
is the order among the kept records and the cutoff that reads it, not the floor. The next
retrieval pre-registration is about that order: a cut that prefers matches in a record's
title, symptom and aliases over matches in its body, or a cutoff that counts by type, each
measured first on the six prompts and the authored row. Nothing here changes the default,
and §4n's rule stands: the probe measures recall; the harness measures what the agent
writes.

**What ships.** Nothing in behaviour. `core.FETCH_MULTIPLIER` and `core.SEMANTIC_WORD_FLOOR`
as constants at today's values, `evals/admission_grid.py` and `evals/window_grid.py` with
their receipts, the probe's `--semantic-words`, and the floor test for the knob.

## 4v. PRE-REGISTERED: the floor's one-word rule, weighted by how common the word is (2026-10-24)

Written before the run, per §2b, for #277; the selection grid is the only thing run first.

**The question.** The floor admits a record that shares one word with the task when that word
sits in the record's title or symptom (§4n). Written for "price" and "endpoint", the rule also
admits every record whose title holds "doc", "update" or "search", so three of the six no-match
prompts still return 9 to 12 lessons (§4u's receipts: 4, 11, 0, 11, 9, 12), each through one
common title word. Does weighting that rule by how common the word is in the store refuse
those prompts without costing recall?

**The design.** `core.COMMON_WORD_SHARE` (None today): a title or symptom word admits a record
on its own only when it occurs whole in at most that share of the store's live records; two
shared words admit regardless, and so does a one-word alias matched whole, since an alias is a
deliberate choice. The share is counted by a scan of the store per check (a few milliseconds
at a few hundred records; a count from the full-text index is the version for a large store).

**Selection, on the selection set.** `evals/common_word_grid.py` (receipt
`evals/results/common-word-grid-20261024.txt`) ran `core.check` over the probe's own
rephrasings, the authored tasks and the six prompts at shares of 3, 5, 10, 15 and 25 per
cent, full-text and linear. Recall did not move in any cell (authored 8, the probe's own
8 / 1 / 8 full-text and 8 / 2 / 8 linear, at every share). The six prompts: at 3 per cent
4, 11, 0, 11, 9, 12 became 1, 8, 0, 2, 8, 6 (three refused at the three-lesson budget); at 5
per cent 1, 10, 0, 2, 9, 6 (three refused); from 10 per cent up nothing changed, because
"doc", "update" and "search" each sit in about 6 per cent of the 323 records. #277's rule
picks the largest share that keeps the authored row and lowers all three heavy prompts: 5 per
cent. The 3 per cent reading is reported beside it below. §4n's section C had put the IDOR
task at risk under a flat 3 per cent line; the grid shows why it is not: that lesson passes
by two shared words, which the knob leaves alone.

**The measure.** `evals/probe_rephrase.py` at one commit with the knob at 0.05 and with
`--common-share off` as the control, full-text and linear: held-out recall by variant after
the floor, the authored row, the probe's own rows, the six counts and the rejection line.

**Predictions.** At least two of the three heavy prompts drop below 6 lessons and the
rejection line reads 3 of 6; no held-out row falls; the authored row stays 8; the probe's own
rows do not move.

**Falsifiers.** Any held-out row falls below the control; or the authored row falls; or
fewer than two heavy prompts drop. Then the knob stays at None with the receipts kept.

**Cost.** One scan of the store per check at this scale; nothing else.

**What this cannot settle.** Whether 5 per cent is the right line on a store ten times this
size, where a word's share means something different; the index-count version and a re-grid
belong to that store. Whether refusing filler changes what the agent writes (an A/B question).

### Result (2026-10-24)

Receipts at commit 2ae05a8, one 323-record store, one sitting:
`evals/results/probe-rephrase-20261024-common-{fulltext,linear}-{control,on}.txt`, the
control run with `--common-share off`. An absolute minimum joined the rule before the run:
a word counts as common only past five records as well as past the share, because in a store
of a dozen records every word is in a large share, and the suite's small-store floor tests
said so.

| | full-text, rule off | full-text, 5% | linear, rule off | linear, 5% |
|---|---|---|---|---|
| authored | 8 | 8 | 8 | 8 |
| probe's own ticket / paraphrase / bug report | 8 / 1 / 8 | 8 / 1 / 8 | 8 / 2 / 8 | 8 / 2 / 8 |
| held-out ticket / paraphrase / bug report | 7 / 2 / 5 | 7 / 2 / 5 | 7 / 3 / 5 | 7 / 3 / 5 |
| six no-match prompts, records returned | 4, 11, 0, 11, 9, 12 | 1, 10, 0, 2, 9, 6 | 5, 11, 0, 12, 9, 12 | 1, 11, 0, 3, 9, 6 |
| refused at the three-lesson budget | 1 of 6 | 3 of 6 | 1 of 6 | 3 of 6 |
| median `core.check`, in-process | 7 ms | 19 ms | 21 ms | 39 ms |

**No falsifier fired; one prediction was half right.** No recall row moved, in any
configuration, held-out or authored or the probe's own: the rule took nothing. All three
heavy prompts dropped, which is what the falsifier asked, but only one dropped below six
("give me a doc for that too", 11 → 2, losing the lessons that share nothing but "doc" in
their titles); the search prompt went 12 → 6 exactly, and the updates prompt 11 → 10. The
rejection line reads 3 of 6 as predicted. The prediction of two prompts under six was wrong
by one prompt and one lesson.

**What left and what stayed.** The lessons that left are the ones the rule was written for:
four "doc" titles, four of the search prompt's "search" titles, three of the scrutinize
prompt's one-word matches. The updates prompt keeps ten because its words ("updates",
"update", "site", "writing") each sit under the line or match twice; the governing-plan
prompt keeps nine for the same reason. Those two are the ordering question §4u named, not
this one. The search prompt's six are lessons about retrieval in a store that is largely
about retrieval; six may be close to right.

**Cost.** The share is a scan of the store per check: 12 ms at 323 records, which is the
whole of the 7 → 19 ms change. A count from the full-text index replaces the scan when a
store makes it matter; §4q's ADR amendment carries the same tier logic for vectors.

**What ships.** `COMMON_WORD_SHARE = 0.05` with the five-record minimum, as the default;
the diagram's floor text and both renders, the README's floor sentence and alt text; the
grid and probe receipts; the probe's `--common-share`. The rejection line in `evals/README`'s
standing table reads 3 of 6 once #278 and this land.

## 4w. PRE-REGISTERED: a calibrated briefing decision over write-time triggers, on a benchmark built to decide (2026-10-26)

Written before the held-out split was run, per §2b, for #291. The selection split was used to
choose, and was run first; its receipts are named below. No run has touched the held-out
queries. The null prompts are not held out in the same way, because they are not divided by
query: every selection run printed the unseen half's rate (the tables below), and a held-out run
scores those same prompts against the same line, so it reproduces those figures by
construction. The unseen half was never part of a selection rule, but it was seen. The fresh
test on real prompts is the judged-precision run on TASK prompts, which no selection run used.

**Why a new instrument.** §4n through §4v were measured on eight authored tasks, three
rephrasings each and six chat prompts: one lesson moves a row by 12.5 points, and a paired test
at that size needs about six discordant tasks in one direction before it can see anything.
`evals/bench/` is built to decide:

- **Corpus**: the twelve committed seed packs, 183 records, imported fresh on every run.
- **Queries**: 519, three per advice lesson (a ticket, a paraphrase sharing no content word
  with the lesson's title, a bug report), written by Claude Sonnet from the lesson alone under
  `evals/bench/GENERATION.md`, which was written before any query existed. Its structural rules
  are checked mechanically (`assemble_queries.py`: three registers per lesson, 6 to 40 words,
  no title word in a paraphrase other than a stopword or a single character). Its rules about
  content (never naming the lesson or its advice, a bug report never naming the cause or the
  fix) were instructions to the writer and are not checked. Split by lesson, by the parity of a
  hash of its id: 249 selection, 270 held out.
- **Null prompts**: 550 real prompts with no subject of their own, the NULL label given by a
  Sonnet sub-agent to 1,367 distinct prompts typed in one developer's Claude Code sessions (577
  were TASK, 240 UNCLEAR). Beyond the Claude sub-agents that label and judge them, they never
  leave that machine: nothing commits, publishes or quotes them, and receipts carry counts and
  a hash. They are halved by the parity of a hash of their id: the calibration half sets lines,
  the unseen half tests them.
- **Scope**: each query is asked from a repo where its lesson is in scope. Eighteen seed lessons
  are repo-scoped, and `check` rightly shows them nowhere else; the first runs asked every query
  from one repo and so scored 54 queries no arm could win, and the prototype runners, which
  ignored scope, looked better than production for it. Fixed before any receipt below.
- **Statistics**: recall carries a 95% percentile bootstrap that resamples lessons (2,000
  draws), because a lesson's three queries are not independent; rates on the null prompts carry
  Wilson intervals. The bench is deterministic for a store and a commit, so §2b's 21-point noise
  floor, which is about the agent harness, does not apply to it; sampling error does, and the
  intervals are that.

**What it found about today's default (selection, receipts at 2993368).** Recall 75.1% [69.1,
80.7]; 11.8 lessons briefed per query; and 149 of 268 unseen null prompts (55.6%) briefed
something; a briefed null prompt got 5.1 lessons on average, over all 550. The briefing also
treats prompts a harness wrote (task notifications, sub-agent reports) as typed by a person: in
the session that built the bench, they were briefed repeatedly, up to twelve lessons each.

**The design, two parts measured apart.**

1. **Triggers**: write-time phrasings of the moments a lesson applies (the doc2query and HyPE
   idea: index the questions a document answers, not only the document). Ten per advice lesson,
   1,730 in all (4 task, 3 symptom, 3 vocabulary), written by Claude Opus from the lesson alone,
   in a folder that held only the lessons, never shown a query (`evals/bench/triggers.jsonl`,
   checked by `assemble_triggers.py`). Their overlap with the queries for the same lesson: a
   median 10.3% of a query's word bigrams appear somewhere in its lesson's triggers, 25.0% at the
   90th percentile; the closest single query-trigger pair has bigram Jaccard 0.40. Stored in
   their own full-text column at the symptom's weight.
2. **The calibrated decision** (`src/okl/decide.py`, `okl check --decision calibrated`). A
   prompt a harness wrote is briefed nothing; a prompt with no subject word is briefed nothing; a
   candidate's score is how many of the prompt's subject words its about-text (title, symptom,
   aliases, triggers) holds, ties broken by their rarity relative to the store; a candidate is
   briefed at or above a line set by split conformal at alpha 0.05 over the calibration half
   (2.0017173: three shared subject words, or two nearly as rare as a word in one record), best
   first, at most five.

**Selection, on the selection split** (receipts `evals/results/bench-20261026-sel-*.txt`, each
naming its commit: the decision arms and the first two dense runs (bge-small, potion) at
2993368, the other model arms at fa0d8ca, cb73568 and 2077f09):

| arm (alpha 0.05, cap 5 where it applies) | recall [95%] | lessons per query | unseen null prompts briefed |
|---|---|---|---|
| today: floor, full-text | 75.1% [69.1, 80.7] | 11.8 | 149 of 268 (55.6%) |
| floor, full-text, with triggers | 80.3% [75.1, 85.5] | 11.8 | 149 of 268 (55.6%) |
| floor, with the semantic arm | 78.3% [72.7, 83.5] | 11.9 | 150 of 268 (56.0%) |
| decision: share of the subject covered, with triggers | 0.0% | 0.0 | 0 of 268 |
| decision: rarity evidence in the about-text, with triggers | 84.3% [79.5, 88.8] | 3.6 | 6 of 268 (2.2%) |
| decision: rarity evidence in the whole text, with triggers | 86.3% [81.9, 90.4] | 4.3 | 7 of 268 (2.6%) |
| **decision: shared subject words, with triggers (production)** | **88.0% [83.9, 91.6]** | **4.7** | **9 of 268 (3.4%)** |
| decision: rarity evidence, without triggers | 30.1% [24.1, 36.5] | 0.9 | 2 of 268 (0.7%) |

**Models, on the same split.** Each recent local model tried on this machine's CPU was
measured in up to three ways (receipts `-rerank-*`, `-rank-*` and `-dense-*`; the rerankers
have only the first, bge-small, granite and answerai-colbert-small only the last). The runner applies each
model card's retrieval prompts itself. fastembed 0.9 names them in its model descriptions, but
its `query_embed` and `passage_embed` apply none of them, and the first EmbeddingGemma receipt
ran without them. That receipt is kept, renamed `-noprompts`, as an ablation.

*A model as the decision.* A cross-encoder scores each prompt's full-text candidates. The line
is set by the same split conformal procedure.

| reranker (quantized ONNX) | candidates scored | recall [95%] | lessons per query | unseen null prompts briefed | scoring one prompt, median, other runs sharing the machine |
|---|---|---|---|---|---|
| gte-reranker-modernbert-base | 24 | 22.5% [16.9, 28.5] | 0.54 | 16 of 268 (6.0%) | 1.2 s |
| Qwen3-Reranker-0.6B, P(yes) | 8 | 31.3% [24.5, 38.2] | 0.63 | 13 of 268 (4.9%) | 2.5 s |

A reranker's score orders the candidates for one prompt; it is not calibrated across prompts.
So the line that holds the null prompts near 5% refuses most real queries as well. In the
abstention literature (Gisserot-Boukhlef et al., TMLR 2024, arXiv 2402.12997), a function
fitted on labelled queries over the sorted scores abstained better than heuristics on the raw
scores.

*How well a model orders, and how well it separates* (`rank_quality.py`). Every in-scope lesson
is ranked by the model alone. AUC is the governing lesson's score against each calibration-half
null prompt's best.

| | hit@1 | hit@3 | hit@12 | MRR | AUC against null prompts |
|---|---|---|---|---|---|
| full-text with triggers, no model | 70.7% | 85.5% | 94.8% | 0.793 | |
| LateOn (late interaction) | 78.7% | 91.2% | 97.2% | 0.855 | 0.831 |
| EmbeddingGemma-300m, with its prompts | 65.5% | 88.4% | 97.6% | 0.778 | 0.869 |
| EmbeddingGemma-300m, without | 68.7% | 88.4% | 98.0% | 0.799 | 0.739 |
| Qwen3-Embedding-0.6B (int8), with its prompt | 62.7% | 85.5% | 98.8% | 0.755 | 0.813 |
| potion-retrieval-32M (static) | 59.8% | 77.1% | 91.2% | 0.704 | 0.767 |

LateOn orders best of anything measured. But its MaxSim has a median of 0.938 for the governing
lesson and 0.865 for a null prompt's best, too narrow a band to draw a line in. EmbeddingGemma's
prompts cost it a little order (hit@1 68.7% to 65.5%) and buy most of its separation (AUC 0.739
to 0.869), the best of any model.

*A model added to the decision.* The score is the shared subject words plus W times the model's
best cosine over the lesson's about-text phrasings (for late interaction, MaxSim over one
about-text document). The candidates are the full-text window plus the model's own 36 nearest.
The line is recalibrated for every W. At W = 0 every one of these runs reproduces production
exactly (88.0%, 9 of 268).

| added to the shared-word decision, cap 5 | W, best on this split | recall [95%] | lessons per query | unseen null prompts briefed | paraphrases briefed | a new process pays: load, then per prompt |
|---|---|---|---|---|---|---|
| nothing (production) | | 88.0% [83.9, 91.6] | 4.66 | 9 of 268 (3.4%) | 64 of 83 | no model |
| potion-retrieval-32M | 1 and 2 | 90.0% [86.3, 93.6] | 4.67 | 8 of 268 (3.0%) | 66 | 0.8 s, 0.3 ms |
| LateOn | 1 to 8 | 88.8% [84.7, 92.4] | 4.65 | 10 of 268 (3.7%) | 65 | 1.6 s, 150 ms |
| Qwen3-Embedding-0.6B (int8) | 4 and 8 | 91.6% [88.0, 95.2] | 4.65 | 10 of 268 (3.7%) | 70 | 2.4 s, 0.9 s |
| EmbeddingGemma-300m | 8 | 92.4% [88.8, 95.6] | 4.39 | 12 of 268 (4.5%) | 72 | 2.0 s, 0.17 s |

EmbeddingGemma's W = 8 is the top of a broad rise, not a lone spike (`-words` and `-words-wide`).
Recall at each W:

| W | 1 to 4 | 8 | 12 | 16 | 24 | 32 |
|---|---|---|---|---|---|---|
| recall | 90.8% | 92.4% | 91.2% | 89.6% | 86.3% | 83.9% |

Its cold load measured 12.4 s at fa0d8ca and 1.7 to 2.1 s in every run after (the held-out
run included); the first run followed the download, and the operating system's file cache is
the likely difference, not measured. A hook process pays somewhere in that range on every
prompt.

Most of these models were also run on the rarity-evidence base, the earlier design, and none
beat EmbeddingGemma on the shared-word base. The best weight for each:

- potion: 89.6%, with 18 of 268 null prompts briefed;
- granite-embedding-small-english-r2: 88.8% at 11;
- bge-small-en-v1.5: 85.5% at 9;
- EmbeddingGemma: 90.8% at 13 with its prompts, 91.6% at 14 without;
- Qwen3-Embedding: 91.2% at 8;
- answerai-colbert-small and LateOn: flat at the base's 84.3%.

**What the models add.** They help where shared words fail, on paraphrases. EmbeddingGemma
briefs 8 more of 83 paraphrases, at the cost of 3 more null prompts briefed. But the hook is a
new process on every prompt. The cheapest model that helps costs 0.8 s there for 2 points, and
the best costs about 2.2 s. So the default stays model-free. The model arm is pre-registered
below as a second, exploratory treatment, for a process that keeps the model loaded.

Two readings decide the design. Neither part works alone: triggers lift the governing lesson
to first place for 70.7% of queries against 45.0%, but under the floor a query is still
briefed 11.8 lessons on average and half the null prompts something; the decision without
triggers misses the governing lesson on two queries in three. And the share-of-subject score cannot be used at all: a
one-word prompt covered by a title scores 1.0, so the line saturates.

**The selection rule**, stated plainly as written after the grid was read: the highest recall
at alpha 0.05 among configurations that load no model at prompt time (the hook is a new process
per prompt) and brief at most five lessons on average. That is the shared-words decision with
triggers, cap five, which production reproduces exactly (`bench-20261026-sel-calibrated.txt`
against `bench-20261026-sel-v2-shared_words-triggers.txt`: the same 88.0% and the same 9 of 268).

**The rule for the exploratory model arm**, also written after the grid was read: the highest
recall at alpha 0.05 and cap five among the models that encode a prompt in under 250 ms once
loaded. That rule leaves out Qwen3-Embedding, at 0.9 s. It picks EmbeddingGemma-300m with its
prompts, added to the shared-word decision at W = 8.

**The measure.** At the commit that carries this section, from a clean worktree, in one
sitting, on the held-out split and the unseen half of the null prompts:

- `evals/bench/run.py --split heldout`, three ways:
  - with `--decision floor`: the control, today's default;
  - with `--decision floor --triggers`: triggers alone;
  - with `--decision calibrated --triggers`: the treatment.
- `evals/bench/run_v2.py --split heldout --score shared_words --triggers`: the implementation
  check.
- `evals/bench/run_dense.py --split heldout --model google/embeddinggemma-300m --base
  shared_words --weights 0,8 --triggers`: the exploratory model arm, with W = 0 as its
  same-run control.
- Judged precision on real prompts (`evals/bench/precision_pairs.py`). 100 TASK prompts are
  drawn with seed 7 and briefed by the control and by the treatment. Every (prompt, lesson) pair
  is judged once by a Claude Sonnet sub-agent as APPLIES, DOES_NOT_APPLY or UNSURE. The pairs
  are shuffled and do not say which arm briefed them.

**Predictions** (each against the same-sitting control):

1. The treatment's held-out recall is at least 10 points above the control's, and no register
   is lower than the control's.
2. The treatment briefs at most five lessons per query on average (the control about twelve).
3. A check, not a prediction: the unseen null prompts reproduce their selection figures, 9 of
   268 for the treatment and 149 of 268 for the control. They are the same prompts against the
   same line, so any other figure means the code changed.
4. Production and the prototype agree on whether each held-out query's lesson is briefed.
5. On real TASK prompts, the treatment's judged precision (the share of the lessons it briefs
   that the judge says apply) is higher than the control's.
6. Exploratory: the model arm's held-out recall at W = 8 is above its own W = 0, and more of the
   gain comes from paraphrases than from either other register.

**Falsifiers.** Any one of these and `calibrated` stays opt-in, with the receipts kept:

- the treatment's held-out recall below the control's;
- any register more than five points below the control's;
- a null-prompt figure other than the selection one;
- any disagreement between production and the prototype;
- a judged precision below the control's.

Prediction 6 gates nothing in this release. If W = 8 is not above W = 0 on held-out, no
loaded-model tier is built on this evidence.

**The lessons at risk**, per §2b: a lesson whose only route to a query is one word in its
title, which the floor admitted and the decision will not (its about-text must share three
subject words, or two rare ones); and paraphrases in general, the weakest register on selection
(77.1% against 96.4% for bug reports).

**What a pass earns.** `calibrated` becomes the default decision in the next release, the seed
packs carry their triggers, and `okl record` asks for triggers. A pass of prediction 6 earns the
model arm a production implementation in a process that keeps the model loaded (the MCP server
or a daemon), measured again there, judged precision included. It does not settle whether
briefing fewer, better-chosen lessons changes what an agent writes: that is a question for the
agent harness, pre-registered separately (§4n's rule).

**What this cannot settle.** The queries and the triggers were written by two models of one
family, which can flatter the trigger arm on synthetic queries (CIKM 2025, arXiv 2506.10301);
the judged-precision run on real prompts is the check, not a cure. The null prompts and the
line's guarantee are one developer's: the guarantee holds for prompts exchangeable with those,
and another team's line is its own calibration. The corpus is the 183-record seed set; a live
store holds recorded lessons that have no triggers until someone writes them, and the scan that
computes rarity runs per check (the whole calibrated check takes 12 ms, median, at this size),
which a full-text vocabulary count replaces on a store that makes it matter.

**Cost.** Ten trigger lines per lesson in the packs; per check, the rarity scan; no model.

### Result (2026-10-26)

Run at cd04216 from a fresh worktree, in one sitting (receipts
`evals/results/bench-20261026-heldout-*.txt`; judged precision in
`bench-20261026-precision.txt`, whose tally prints no commit: it ran in the same worktree at
cd04216, and the detail receipt beside it names 7e7aa2f).

| held out: 270 queries, 90 lessons | control: floor, no triggers | floor, triggers | **treatment: calibrated, triggers** | model arm, W = 0 | model arm, W = 8 |
|---|---|---|---|---|---|
| recall [95%] | 74.4% [68.5, 80.4] | 84.1% [79.3, 88.5] | **90.0% [86.7, 93.3]** | 90.0% [86.7, 93.3] | 95.2% [93.0, 97.4] |
| bug report / paraphrase / ticket, of 90 each | 78 / 52 / 71 | 84 / 63 / 80 | **86 / 73 / 84** | 86 / 73 / 84 | 81 paraphrases |
| governing lesson first in the search's order, before the decision (hit@1) · MRR | 40.4% · 0.515 | 68.1% · 0.780 | 68.1% · 0.780 | | |
| lessons briefed per query | 11.8 | 11.8 | **4.7** | 4.69 | 4.52 |
| unseen null prompts briefed anything | 149 of 268 | 149 of 268 | **9 of 268** | 9 of 268 | 12 of 268 |

The model arm's receipt prints only the paraphrase register; its W = 0 by register is the
prototype's (`-heldout-v2-shared_words`), whose figures it matches.

**Predictions 1 to 4 and 6 held, and no falsifier fired.**

1. Recall rose 15.6 points, from 74.4% to 90.0%. Every register rose: bug reports by 8 queries,
   paraphrases by 21 and tickets by 13.
2. The treatment briefed 4.7 lessons per query, against 11.8.
3. The check passed. The null figures were the selection figures exactly: 9 of 268 for the
   treatment and 149 of 268 for the control.
4. Production and the prototype agree everywhere their receipts can be compared: recall 90.0%,
   86 / 73 / 84 by register, and 9 of 268 null prompts. The prototype's runner prints no
   outcome per query, so per-query agreement is not shown. Equal counts in every register would
   need disagreements that cancel exactly within each register.
6. At W = 8 the model arm reached 95.2% against its own W = 0's 90.0%, 14 more queries. Eight
   of them were paraphrases (73 to 81). At W = 0 bug reports and tickets had only 4 and 6 queries
   left to gain, so neither can account for as much. The gain was larger held out than on
   selection (5.2 points against 4.4).

**Prediction 5 held.** On 100 real TASK prompts, judged precision rose from 8.9% [7.1, 11.2] to
24.5% [19.2, 30.8] (`bench-20261026-precision.txt`). Of the 770 lessons the control briefed,
751 were judged either way and 67 of them applied. Of the treatment's 211, 208 were judged
and 51 applied.

**The judging.** Six Sonnet sub-agents judged the 861 pairs, in six batches, under one
instruction. One batch's judge wrote only the pairs it labelled APPLIES or UNSURE and let a
script mark the rest DOES_NOT_APPLY, against the instruction to write every label. A fresh
judge re-judged that batch before any tally was run, and its labels are the ones counted. The
two labellings of that batch agree on 131 of 143 pairs (Cohen's kappa 0.69). With the first
judge's labels in place (`judge-out-3-listdefault`, which the detail receipt calls the second
labelling because it is passed second), precision is 8.4% and 24.2%
(`bench-20261026-precision-detail.txt`).

**What it costs on real prompts.** This analysis is exploratory, not pre-registered, and was
written after the tally was read (`-precision-detail`).

- **Most real prompts had nothing to brief.** Only 35 of the 100 TASK prompts had any briefed
  lesson the judge said applied. Most of one developer's prompts concern work the seed packs
  know nothing about, and there silence is right.
- **Where something applied, the treatment found less of it.** On those 35 prompts the control
  briefed an applying lesson on 32, the treatment on 28. Of the 80 applying lessons either arm
  found, the control found 67 and the treatment 51.
- **The treatment's silences were mostly right.** It was silent on 45 prompts; on 6 of them the
  control found an applying lesson.
- **The control's extra finds cost noise.** It found 16 more applying lessons by briefing 6.8
  lessons that do not apply on every prompt, against the treatment's 1.6.

This is the cost §4w named under the lessons at risk, and it is the first measure where the
decision gives something up. Held-out recall on the bench's queries rose 15.6 points. On real
prompts, the treatment surfaces about a quarter fewer of the applying lessons, while a lesson it
briefs is nearly three times as likely to apply. Real prompts are terser than the bench's
queries, and the line asks for three shared subject words, or two rare ones.

**How the parts divide the work.** Triggers did the ranking: the governing lesson came first
for 68.1% of queries against 40.4%. Under the floor, that bought 9.6 points of recall (201 to
227 of 270) and nothing else; a query was still briefed 11.8 lessons on average, and more than
half the null prompts something. The decision cuts the search's candidates at the calibrated
line and orders what clears it by shared subject words, then by the search's rank. That added
5.9 more points, took the briefing from 11.8 lessons to 4.7, and took the null prompts from
149 briefed to 9. Held-out recall (90.0%) came in above selection's (88.0%), inside each
other's intervals: no sign that the choice fitted the selection split.

**The strongest number measured is the model arm's.** It reached 95.2% [93.0, 97.4], with 12
of 268 null prompts briefed, on prompts no choice saw. It needs EmbeddingGemma loaded, which a
prompt hook cannot afford.

**What follows.** No falsifier fired, so, as pre-registered, the next release makes
`calibrated` the default decision, ships the seed packs with their triggers, and has
`okl record` ask for triggers. The cost on real prompts points to two next steps, each to be
pre-registered when it is built (#291):

- **Observed triggers**: the words of the prompt or error that led to a lesson. No model has to
  imagine them, and real prompts share them.
- **The model arm, in a process that keeps the model loaded.** On the bench it recovered much of
  what words miss (paraphrases 73 to 81 of 90). Its judged precision and its recall on real
  prompts are not yet measured.

**Shipping it (2026-10-26).** The pre-registered consequences have landed:

- `calibrated` is the default decision (`decide.DEFAULT`); `--decision floor` or
  `OKL_DECISION=floor` keeps the floor;
- the twelve seed packs carry the 1,730 triggers this section measured, and a test holds
  them equal to `evals/bench/triggers.jsonl`;
- `okl record`, the Stop hook, `/record` and the encoding-loop skill ask for triggers.

The bench's corpus drops the packs' triggers on import, so every arm keeps the meaning its
receipt gives it. On the new packs, the held-out control and treatment reproduce their
receipts query for query.

Three consequences the bench did not measure are recorded here, so they are not discovered
later:

- **The agent harness's pre-flight (§4s) under the new default.** Seven of eight tasks are
  briefed their governing record. `ci_linter`'s rule clears the line, with four shared subject
  words, and ranks sixth behind the cap. `d_unpinned_linter`, the defect it generalizes, is
  briefed in its place with the same fix, so `ci_linter` is an accepted gap in
  `evals/preflight.py`. Folding a rule and its defect into one slot is the typed-edges
  follow-up.
- **Linked gates.** The floor kept a gate that catches a briefed defect, even when the gate's
  own words were weak. The calibrated decision has no such rule: a gate is briefed only when it
  clears the line itself. Whether linked gates should ride along is unmeasured.
- **The semantic arm.** `--hybrid` can brief a record found by meaning alone only under the
  floor. Under the calibrated decision it can only reorder what clears the line.

One reporting fix: the decision counted the lessons the cap of five cut as weak matches. They
are now counted as cut (`dropped_by_cutoff`). What is briefed does not change, and the
held-out receipts reproduce exactly.

**Corrections to this section (2026-10-26).** After the result was written, an independent
agent checked about 300 figures and claims in this section and in `docs/RETRIEVAL.md` against
the receipts and the code. Every measured figure matched. It found descriptive errors, now
corrected above; none touches a prediction, a falsifier or a number a decision rests on:

- the paraphrase rule excludes the title's content words, not every word, and only the
  structural rules are checked mechanically;
- a briefed null prompt's 5.1 lessons is an average over all 550, not over the unseen half;
- bge-small and potion ran at 2993368, with the decision arms;
- the models were measured in up to three ways, not each in all three;
- the Qwen3 reranker's ONNX file is quantized; int8 is confirmed only for gte-modernbert's;
- EmbeddingGemma's cold-load range now includes the held-out run's 1.74 s, and the first run's
  12.4 s is put down to the file cache as likely, not measured;
- "every query briefed twelve lessons" was an average of 11.8;
- "abstains on two lessons in three" was "misses the governing lesson on two queries in three";
- the 12 ms is the whole calibrated check, not the rarity scan alone;
- in the result, the floor's gain from triggers is 9.6 points, not 9.7;
- the hit@1 and MRR rows describe the search's order before the decision, and the decision
  re-sorts what clears the line rather than keeping the search's order.

The same check found §4q giving the aliases' gain on the bug-report row to symptoms; that
sentence is corrected in place.

**A further correction (2026-10-26, found building §4x).** The prompt labels came from every
project folder on this machine. That includes the A/B harness's temporary repos and the e2e
scratch repos, whose prompts are authored eval tasks the harness typed, not anything a person
typed. 15 of the 100 TASK prompts in the judged-precision sample came from those folders, and
2 of the 550 null prompts did. So "real prompts" overstates that sample. The figures stand as
measured on it, but its judge labels were deleted with the run's worktree, so they cannot be
re-tallied without the 15. §4x re-measures the floor against the calibrated decision on
person-typed prompts only, with their context.

## 4x. PRE-REGISTERED: real prompts and a real store decide what the briefing needs (2026-10-26)

Written before the held-out half was pooled, for the question "how do we get real prompts to
improve too?" (follow-up to §4w and #294). The tuning half was used to choose, and its
receipts are named below.

**Why a new instrument.** §4w tuned on generated queries over the seed packs. It judged real
prompts only at the end, 15 of those 100 were not real (§4w, a further correction), and every
lesson in its corpus had triggers. A team's store is mostly its own recorded lessons, and a
person's prompts are terse. `evals/bench/real_prompts.py` measures exactly that:

- **Prompts.** The TASK-labelled prompts from project folders a person typed in (486), and the
  null prompts from the unseen half (548 person-typed). Each comes with what the prompt hook
  could have read before it (`extract_context.py`): the two typed prompts before it and the
  assistant's last reply. The prompts split into a tuning half and a held-out half by a
  salted hash. Each half pools a seeded sample of 120 task prompts and 60 null prompts.
- **Store.** A snapshot of this machine's store (ee5406f19cf9: 183 seed records, 143 recorded
  lessons without triggers), as of each prompt. A lesson recorded after a prompt is not in its
  store; the seed packs always are.
- **Judging.** Every lesson any arm briefs is pooled and judged once, by Sonnet sub-agents,
  per lesson. The judge sees the prompt with its context, shuffled, with no mark of which arm
  briefed it. One tuning batch was re-judged because its judge had decided six items whole;
  the redo agreed with the first labelling on 162 of 165 pairs. Recall is pooled: the share of
  the applying lessons any arm found.
- **Privacy.** The prompts, the store snapshot and the labels stay in
  `evals/bench/private/`; receipts carry counts and hashes.

**What the tuning half found** (receipts `real-20261026-tuning.txt`, `-tuning-fix.txt`,
`-tuning-sweep.txt`; the last holds every arm):

| task prompts, tuning (120) | precision [95%] | applying found, of the pool's 117 | lessons/prompt | null prompts briefed (of 60) | F1 |
|---|---|---|---|---|---|
| floor (the default before §4w) | 9.8% [8.0, 12.0] | 85 | 7.23 | 44 | 0.173 |
| floor-3 | 13.9% [10.5, 18.3] | 42 | 2.53 | 44 | 0.200 |
| calibrated (the default since §4w) | 16.5% [11.1, 24.0] | 21 | 1.07 | 6 | 0.172 |
| calibrated with context: prev / prev-own / reply-own | 10.5% / 10.9% / 8.6% | 26 / 26 / 42 | 2.08 / 1.99 / 4.11 | 17 / 11 / 39 | 0.14 |
| fallback | 21.6% [16.0, 28.6] | 35 | 1.37 | 7 | 0.251 |
| **backfill** | **26.3% [20.0, 33.7]** | **41** | **1.32** | **7** | **0.300** |
| line2+backfill | 14.4% [11.2, 18.5] | 52 | 3.02 | 23 | 0.218 |

Four findings, in the order they were reached:

1. **Conversation context did not help.** The first design re-set each context arm's line on
   null prompts with their context. It was self-defeating, measured before any judging: a
   continuation prompt ("ok, do it") carries its previous turn's subject, so the lines rose to
   4 to 9 shared words and the arms briefed less than the calibrated one. With the calibrated
   line kept, every context arm was less precise than the calibrated arm. The context rule,
   fixed before judging, selects none.
2. **The calibrated default misses recorded lessons.** Of the 55 applying lessons that were
   recorded lessons, it found 3, because it reads only title, symptom, aliases and triggers,
   and recorded lessons have no triggers. Of the 67 applying lessons the floor briefs and the
   calibrated arm does not, 51 are recorded lessons.
3. **Backfilling triggers fixes most of it.** The recorded advice lessons were given triggers:
   1,390 of them, ten per lesson, written by Claude Opus from each lesson alone, blind to every
   prompt, under the seed packs' protocol (`backfill-triggers.jsonl`, private). With them, the
   calibrated decision found 41 applying lessons at 26.3% precision. The fix rule, fixed
   before the fix arms were judged, selects backfill. Fallback (a lesson without triggers is
   also scored on its body and fix) found 35 at 21.6%.
4. **Lowering the line loses more precision than it gains recall.** The sweep rule, written
   before its pairs were judged, takes the highest F1 among arms briefing at most five lessons;
   it selects backfill over the floor capped at 3 or 5 and over lines of one or two words.

**The measure.** At the commit that carries this section, the held-out half is pooled under
five arms: floor, floor-3, calibrated, fallback and backfill. That is 120 task prompts and 60
null prompts, seed 11, every new pair judged per lesson as above, then
`real_prompts.py tally --split heldout`.

**Predictions** (held-out task prompts unless named):

1. Backfill finds more applying lessons than calibrated.
2. Backfill's judged precision is higher than both the floor's and floor-3's.
3. Backfill has the highest F1 of the five arms.
4. Backfill briefs anything on at most 10 of the 60 null prompts.
5. Fallback, the path that needs no triggers written, finds more applying lessons than
   calibrated, and its precision is not below calibrated's.

**Falsifiers.** If prediction 1, 2 or 3 fails, backfill does not ship as the fix, and the
default is reconsidered: the floor capped at 3 is the measured alternative. If prediction 5
fails, fallback does not ship.

**What a pass earns.** The calibrated default stays, with three additions:

- recorded lessons get triggers through a command an agent runs, which drafts them from each
  lesson, as `/record` does now;
- the briefing names how many of a store's own lessons lack triggers, as it names packs that
  predate them;
- fallback is the default's safety net for a lesson that still has none, if prediction 5 holds.

Then the release.

**What this cannot settle.**

- One developer's prompts and one store.
- The judges are Claude models, as were the trigger writers.
- Pooled recall is relative to the pool, and the floor's seven lessons a prompt dominate it.
- Whether briefing changes what the agent writes stays a question for the agent harness.

### Result (2026-10-26)

The held-out half was pooled at 4e951c0 under the five arms, 1,283 pairs, every one judged per
lesson with no label missing (receipt `real-20261026-heldout.txt`).

| task prompts, held out (120) | precision [95%] | applying found, of the pool's 101 | lessons/prompt | null prompts briefed (of 60) | F1 |
|---|---|---|---|---|---|
| floor | 9.8% [8.0, 11.8] | 90 | 7.69 | 43 | 0.176 |
| floor-3 | 12.1% [8.9, 16.2] | 38 | 2.62 | 43 | 0.183 |
| calibrated | 16.5% [11.9, 22.5] | 31 | 1.57 | 2 | 0.215 |
| fallback | 16.0% [11.6, 21.7] | 32 | 1.67 | 4 | 0.213 |
| **backfill** | **17.8% [13.3, 23.5]** | **38** | **1.77** | **4** | **0.242** |

**Predictions 1 to 4 held; prediction 5 failed.**

1. Backfill found more applying lessons than calibrated: 38 against 31.
2. Backfill's precision, 17.8%, was above the floor's 9.8% and floor-3's 12.1%.
3. Backfill had the highest F1 of the five arms.
4. Backfill briefed something on 4 of the 60 null prompts.
5. Fallback found one lesson more than calibrated, but its precision was 16.0% against 16.5%.
   So fallback does not ship, as the falsifier says.

**The gain is smaller held out than on tuning.** Backfill added 7 applying lessons over
calibrated here, against 20 on tuning. Its precision was 1.3 points above calibrated's, inside
both intervals; on tuning the gap was 9.8 points. Some of that is the calibrated arm doing
better held out (31 found, against 21). The choice holds, but the size of the step does not:
backfill lifted what the calibrated decision finds by 23% held out and 95% on tuning, and the
held-out figure is the one to plan on.

**What this says about the default, on a real store and real prompts.** Both halves agree:

- the calibrated decision briefs 15% to 20% as many lessons as the floor (1.07 against 7.23 a
  prompt on tuning, 1.57 against 7.69 held out);
- a lesson it briefs is about 1.7 times as likely to apply (16.5% against 9.8% in both halves);
- it surfaces a quarter to a third of the applying lessons the floor surfaces (21 of the
  floor's 85 on tuning, 31 of its 90 held out). §4w's "about a quarter fewer", measured on
  the seed corpus alone, understated that loss.

On F1 it beats the floor in both halves, which is the criterion this section fixed in advance.
A team that wants recall over precision has `--decision floor`.

**A correction (review on #298).** The prompt extractors removed duplicates before they left
out the harness's folders. Nine prompt texts were typed both in a harness session and by a
person; for seven, the harness copy was read first, so those labelled prompts were attributed
to a harness folder and left out of both pools: 7 of about 1,000. The extractors now skip
harness folders before removing duplicates. The receipts above stand on the files as
extracted; re-extracting would change the seeded samples.

**What follows.** As pre-registered, the calibrated default stays, without fallback. Recorded
lessons get triggers through a command an agent runs, and the briefing names how many of a
store's own lessons lack them. This machine's store gets the 1,390 triggers this section
measured.

## 4y. PRE-REGISTERED: two tiers, so the default hides no lesson that matched (2026-10-26)

Written before any tier arm was pooled, judged or sized.

**Why.** §4x's held-out half put every arm that briefs at most five lessons at 38 or fewer of
the 101 applying lessons in the pool, where the floor reached 90. The person who uses okl
ranks a missed lesson as the worse error. **This section therefore changes the criterion:**
§4x chose by F1, and this one chooses by reach, the applying lessons a briefing names, with
the briefing's size as the cost.

**Where the misses are.** On the tuning half's task prompts, backfill missed 76 of the 117
applying lessons. A count of where each one stopped (no labels used beyond §4x's; receipt
`real-20261026-tuning-misses.txt`, from `real_prompts.py misses`):

| where the missed lesson stopped | lessons |
|---|---|
| among the candidates, below the line: one shared about-word | 34 |
| among the candidates, below the line: two shared about-words, both common | 23 |
| cleared the line, cut by the cap of five | 14 |
| among the candidates, no shared about-word | 2 |
| not among the candidates | 3 |

The search found 73 of the 76; the decision dropped them. §4t already showed that a
cross-encoder can order these candidates but cannot say which belong. So this section changes
what the decision does with a candidate it does not show: it names it instead of hiding it.

**The treatment: `decision: tiered`, the new default.** `core.check` runs the calibrated
decision and shows its lessons in full, at most five, as §4x's backfill arm did. It then
lists, in `also_matched`, what cleared the line past the cap, then what the word floor keeps,
each once and not already shown, at most `limit` (12). Each is one line: id, title, and the
first sentence of its fix, cut at a word to 160 characters. The list sits under "Also matched
(N), one line each. If one fits this task, read it with `okl show <id>` (the okl_get tool)
before you write code." The person's line names how many were listed. A listed lesson is not
logged as shown, as with the near misses (§4s).

**What was seen before this was written.** The composition "backfill in full, the floor's other
lessons by line" was computed from §4x's labels before this section existed. It reaches 101 of
the held-out pool's 101 applying lessons and 96 of tuning's 117, with 1.77 lessons in full and
6.64 lines per held-out task prompt. The treatment as built differs: its floor runs on the
store with the written triggers, which re-rank the full-text candidates, and it adds the cap's
overflow. So the held-out half is not blind to reach; the predictions are about the treatment
as built, and its new pairs are judged as before.

**Instrument.** `evals/bench/real_prompts.py` gains two arms through `pool --extend`: `tiered`
(every lesson it names, in full or by line) and `tiered-full` (only those in full). New pairs
are judged by Sonnet sub-agents, per lesson, blind to arm, as in §4x. `size` renders each
sampled prompt's briefing (the hook's text) under the floor, backfill and tiered, and reports
its size in tokens at four characters each.

**Predictions, on the held-out half's task prompts.**

1. Tiered reaches at least as many applying lessons as the floor. (The tier rule.)
2. Tiered-full briefs exactly what backfill briefs on every sampled prompt: the full tier is
   the calibrated decision on the same store. This checks the build, not the idea.
3. The median tiered briefing is at most 75% of the floor's. (An estimate from §4x's averages,
   made before sizing, put it near 60%.)

**Falsifiers and what follows.** If 1 fails, tiered is not the default: the floor is, since
reach is the criterion. If 2 fails, the build is wrong, and nothing is decided until it is
fixed. If 3 fails, the line drops its fix, as §4s's near misses did, and the size is measured
again; reach does not change. The null prompts are reported, not predicted: the second tier
names lessons on about as many of them as the floor briefs, by design.

**What this cannot settle.** Reach counts a lesson that was named, not one that was read or
followed. Whether an agent acts on a one-line mention as it does on a full lesson is the next
measurement. It will be pre-registered separately, before any agent runs.

### Result (2026-10-26)

Receipts: `real-20261026-heldout-tiers.txt` and `real-20261026-tuning-tiers.txt` (the
tallies; the tier arms' new pairs, 217 held out and 165 on tuning, judged per lesson by Sonnet
sub-agents with no label missing), `real-20261026-heldout-size.txt` and
`real-20261026-tuning-size.txt` (the sizes), all at e17cfe7, and
`briefing-size-20261027-0132.json` (the one representative task the docs quote). The first
measurement ran at fd96d79; a review fix measured the tier arms again (the correction below).

**All three predictions held.**

1. Held out, tiered reached 102 of the pool's 115 applying lessons; the floor reached 90. On
   tuning: 95 of 124 against 85.
2. Tiered-full briefed exactly what backfill briefed, in the same order, on all 180 sampled
   prompts of each half.
3. The median tiered briefing on held-out task prompts was 721 tokens, 51% of the floor's
   1,424. On tuning: 610, 54% of 1,133.

| held-out task prompts (120) | applying reached, of 115 | in full | by line | named per prompt | in full per prompt | median tokens |
|---|---|---|---|---|---|---|
| floor | 90 | 90 | 0 | 7.69 | 7.69 | 1,424 |
| backfill (the calibrated decision, with triggers) | 38 | 38 | 0 | 1.77 | 1.77 | 113 |
| **tiered** | **102** | 38 | 64 | 9.35 | 1.77 | 721 |

**The pool grew.** The tier arms found 14 applying lessons that no §4x arm had found. The
floor inside tiered runs on the store with the written triggers, which re-rank the full-text
candidates, so it keeps a different twelve. §4x's figures stand on their pool of 101. On this
pool of 115, every arm's share reads lower: the floor's 90 is 78% here and was 89% there.

**Where tiered still misses.** All 13 applying lessons it did not name (held out; 8 recorded, 5
from the packs) were among the floor's lessons on the store without triggers. The same
re-ranking moved them out of the twelve the second tier draws from. A larger second tier would
reach some of them; that is a choice to make on the tuning half, with its size measured.

**Precision and size.** Of everything tiered names, 9.1% applies, about the floor's 9.8%. Of
what it shows in full, 17.8% applies, exactly backfill's. The floor's noise now sits in the
one-line tier. A line costs about 64 tokens (from the size receipts' means: (837 − 351) / 7.58),
against about 160 for a lesson in full under the floor.

**Null prompts.** Held out, tiered names something on 43 of 60 null prompts, the same 43 the
floor briefs, and shows a lesson in full on 4, as backfill does. A median null prompt costs 362
tokens under tiered, 629 under the floor and 72 under backfill. That is the price of naming
everything that matched: one-line entries on prompts that ask for no work.

**A correction (review on #299).** Three faults, found after the first measurement.

- The table of where the misses stopped said 17 were cut by the cap. The count is 14, and the
  rows now total the 76.
- The second tier took the floor's first twelve before dropping the lessons shown in full, so
  at a small `--limit` the overlap could leave it empty while other lessons matched. Fixed at
  e17cfe7: the floor is asked for the limit beyond what is shown. The tier arms were briefed
  again (`pool --rebrief`). The second tier grew on 18 of 180 held-out prompts and 16 on
  tuning, and lost a lesson on none. The 51 new pairs were judged as before; none applies.
  Reach is unchanged (102 held out, 95 on tuning); held out, tiered names 9.35 lessons a
  prompt where it named 9.08, and the median size is unchanged. The predictions hold at both
  commits.
- The second tier listed a withdrawn lesson or a retired identifier with its old fix, as if it
  were advice. It happened: 16 second-tier entries held out and 25 on tuning, from 6 such
  records in the store. They are now listed as AVOID (retracted, or retired identifier), as the
  full briefing routes them. A label says whether a lesson bears on the work, not how its line
  reads, so the tallies do not change.

**What follows.** As pre-registered, tiered becomes the default. `calibrated` stays available for
the smallest briefing, and `floor` for every match in full. Whether an agent acts on a one-line
entry as it does on a full lesson is the next measurement, to be pre-registered before it runs.
The release waits for it.

## 4z. PRE-REGISTERED: a warm model adds meaning to the line (2026-10-27)

Written before any warm arm was pooled, judged or sized on real prompts (#293).

**Why.** §4w added EmbeddingGemma-300m's similarity to the shared-word score (W = 8) and measured
held-out recall at 95.2% against 90.0%, mostly on paraphrases, with 12 rather than 9 of 268
subject-less prompts briefed. It did not ship: the prompt hook is a new process on every prompt,
and the model took 1.7 to 2.1 s to load there. §4y's second tier names what the line misses, but
a lesson named in a line is not shown.

**The treatment.**

- **`okl warm`.** A local server on a Unix socket in the user's cache directory loads the model
  once. `okl check --warm on` (or `"warm": true`, `OKL_WARM=1`) asks it for the prompt's vector
  within 0.5 s. When nothing answers, the briefing is the model-free one and the result says
  why. Off by default until this section's rule says otherwise.
- **The model** is EmbeddingGemma-300m's int8 ONNX file from the same repository fastembed
  uses. On the benchmark's selection split, at W = 8 and a cap of five, it measured 92.0%
  recall against full precision's 92.4%, 12 of 268 null prompts briefed in both, 71 paraphrases
  against 72, and 95 ms a prompt against 174 (`bench-20261027-sel-dense-embeddinggemma-int8-words.txt`
  against `bench-20261026-sel-dense-embeddinggemma-words.txt`). That chose the file, not the
  weight or the line.
  *Erratum (2026-10-29, review of #300):* the receipts do not say "95 ms a prompt against 174".
  Encoding a prompt took 170.7 ms with the int8 file and 173.5 ms at full precision, the same
  within noise. The 95 ms was the ad hoc end-to-end timing named below, not the benchmark's. What
  the int8 file saves is the download: 309 MB against 1,235 MB (`warm-model-files-20261029.txt`).
  The choice of file stands on recall and size.
- **The score** is decide.score plus 8 times the best cosine between the prompt and any of a
  lesson's phrasings (title and symptom, each alias, each trigger), over the full-text
  candidates and the model's own 36 nearest in scope. The line is 5.767926, the selection
  split's conformal line at alpha 0.05 for that score, from the same receipt (whose W = 0 line
  is decide.CALIBRATED_LINE). What clears it is shown in full; the second tier is §4y's.
- **Lesson vectors** live in the store, one row per phrasing (`okl warm index`).

**What was seen before this was written.** The int8 receipt above, the model's nearest five on
one task against this repo's store (they changed), and its added cost in one ad hoc run on this
machine, about 95 ms end to end. Nothing about the real-prompt arms.

**Instrument.** `evals/bench/real_prompts.py` gains two arms through `pool --extend`: `warm`
(every lesson it names) and `warm-full` (those shown in full). Both run on the store with the
written triggers and the lessons' vectors, the prompt encoded by the same model in-process. New
pairs are judged as in §4x. `size` adds the warm arm. `evals/warm_latency.py` times the hook's
own command, `okl check --format hook`, with the model off and on over the 120 held-out task
prompts against this repo's store, and reads the server's memory.

**Predictions, on the held-out half unless said.**

1. Warm-full shows more applying lessons in full than tiered-full (38).
2. Warm-full's precision is at least tiered-full's lower 95% bound (13.3%).
3. Warm reaches at least as many applying lessons as tiered (102). It can fall only if the
   first tier's overflow pushes the floor's lessons out of the second tier's twelve.
4. Warm-full shows a lesson in full on at most twice as many null prompts as tiered-full (4 of
   60, so at most 8).
5. The model adds at most 150 ms to the hook's command at the median, and the server holds at
   most 700 MB.

**Rule and falsifiers.** Predictions 1 to 4 are the tally's warm rule. If they and 5 hold, `warm`
turns on by default wherever the warm extra is installed: the first prompt starts the server and
is briefed without it, and later prompts with it. If any fails, the warm model ships as an
opt-in, off, and this section records which.

**Budget and stop.** This session's work and the judging of the warm arms' new pairs. If the
result is not in by 2026-10-28, the model ships off and this section says why.

### Result (2026-10-27)

Receipts:
- `real-20261027-heldout-warm.txt` and `real-20261027-tuning-warm.txt`: the tallies, at 815a148.
  The warm arms' new pairs, 72 held out and 65 on tuning, were judged per lesson by Sonnet
  sub-agents, with no label missing. The arms were briefed at c1f340b, the same code before a
  rebase onto #299's review fixes, none of which changes which lessons a check names.
- `warm-latency-20261029-0243.txt`: the hook's command over the 120 held-out task prompts, with
  every timed check shown to have used the model (`warm-latency-20261027-0405.txt` is the first,
  unchecked run). The check covers a prompt that names a subject, since only those ask the model;
  all 120 do, counted with `core.briefing_terms` at ea04e35, so every difference is the model's.
  Later runs print that count on the receipt and time only the tiered decision (review on #300).
  The re-run at bd17a83 does both (`warm-latency-20261029-1156.txt`): 120 of 120 prompts asked
  the model, which added a median of 101 ms (p95 259 ms). The figures quoted elsewhere stayed the
  larger 114 ms until the re-run below.
- `warm-latency-20261222-1312.txt` and `warm-latency-20261222-1313.txt`: the same command over the same
  120 prompts, re-run at fbedb09, after each briefing on a local store began embedding the lessons
  recorded since the index (the store had none left to embed, as a briefing finds it once it has run).
  120 of 120 asked the model, which added a median of 141 ms (p95 205 ms) and 123 ms (p95 177 ms).
  The docs now quote the larger, 141 ms, in place of 114 ms. This does not say how much of the rise
  is the refresh: the code and the store have both changed since October. Both runs read okl's own
  store, `.okl/okl.db`, with the branch's code, not a copy: `okl warm index` and `okl embed`, run just
  before, had embedded every lesson, so the refresh found none to embed and wrote nothing, and the
  branch changes no schema. So 141 ms is a prompt's cost with nothing to embed; a briefing after
  new lessons spends up to the refresh's deadline (`warm.PRIME_TIMEOUT_S`) on them as well.
- `warm-memory-20261027-0530.txt`: memory, prompt by prompt.
- `warm-model-files-20261029.txt`: the model's files at the revision okl runs, from the model
  repository's listing: int8 309.5 MB, full precision 1,235.0 MB, 4-bit 197.2 MB.
- Receipts stamped 815a148 and c1f340b (now ebd16d9), ada6f2a (now c734cc0) and c1cba7f (now
  bb31441) name commits from before the rebase onto #299. Tags `receipts/<sha>` keep them
  reachable (review of #300).
- `real-20261027-heldout-size-warm.txt`: the briefing's size.

**The retrieval predictions held. The memory prediction failed, so by the rule the warm model
ships off.**

| held-out task prompts (120) | applying in full | precision in full [95%] | applying named, of 122 | null prompts with one in full (of 60) | median tokens |
|---|---|---|---|---|---|
| tiered | 38 | 17.8% [13.3, 23.5] | 102 | 4 | 721 |
| **warm** | **46** | **23.0% [17.7, 29.3]** | **107** | 5 | 711 |

1. Warm-full showed 46 applying lessons in full against tiered-full's 38, while showing fewer
   lessons in full per prompt (1.67 against 1.77). Held.
2. Its precision, 23.0%, is above the 13.3% bound. Held.
3. Warm reached 107 applying lessons against tiered's 102. The pool grew from 115 to 122: the
   warm arms found 7 applying lessons no other arm had. Held.
4. It showed a lesson in full on 5 of 60 null prompts, within the bound of 8. Held.
5. **Failed on memory.** The model added a median of 114 ms to the hook's command (bound 150;
   123 ms off against 251 ms on, p95 264 ms added). But the server held 1,205 MB at the end of
   that run, and 1,410 MB at the end of the first, against a bound of 700 MB. The first run
   could not show that each timed check used the model; a review on #300 added that check. Its
   first re-run stopped on the first prompt: the server's first inference allocates its working
   memory and took longer than the 0.5 s a check waits, so the first prompt after every start
   fell back. The server now runs one query before it answers anything (ea04e35), and the
   checked re-run at that commit gives the figures above.

The tuning half agrees on retrieval: 42 applying lessons in full against 41, at 23.9% precision
against 26.3% (above its bound of 20.0%), 104 named against 95, and 6 null prompts with a lesson
in full against 7.

**Why the memory bound was wrong.** It came from a reading taken just after the model loaded
(about 500 MB), before it had encoded anything. Prompt by prompt, resident memory is 559 MB
after loading, about 1.66 GB after the first prompt, and 1.58 GB after 300. That is a one-time
cost of the first inference, not growth. Turning off ONNX Runtime's CPU memory arena lowers it
to about 1.3 GB, still far above the bound. The prediction was a planning error, recorded as it
was written.

**What follows.** *Superseded the same day by the decision below.* As pre-registered, `okl warm` ships as an opt-in (`--warm on`, `"warm": true`,
`OKL_WARM=1`), off by default, and the default briefing stays §4y's two tiers. A smaller
footprint is the next measurement, pre-registered before it runs, if the person who uses okl
wants the model on by default. Candidates are the arena off with a model kept loaded, or the
4-bit file (197 MB), and either needs its retrieval measured again. Whether about 1.6 GB (about 1.3 GB with the arena off, not shipped)
resident is acceptable for a machine that opts in is that person's decision, not this section's.

**A decision after the result (2026-10-27).** The person who uses okl judged about 1.6 GB
acceptable and leaned toward the model by default, leaving the form to the author. Chosen: when
nothing sets `warm`, it is on for a store whose lessons `okl warm index` has embedded, on a
machine where the model can load. A store never indexed stays silent. An indexed store whose
model does not answer falls back to the usual briefing and says so: `warm_unavailable` in the
JSON, and a line for the person. *Amended in review of #300:*
- Only a local (SQLite) store opts in this way. One person indexing a shared database would start
  the model for everyone who reads it, so a shared store needs `"warm": true`.
- `okl warm stop` keeps it off until `okl warm start`, `okl warm index` or `okl warm serve`.
- An indexed store on a machine without the extra says so, since an upgrade can drop the extra.
- A server that did not come up is not started again on every prompt; the line names its log. `"warm": false` or `OKL_WARM=0` turns it
off, and a shared service never runs it. The trigger is indexing, not installing the extra,
because the `rerank` and `all` extras install fastembed too, and a 1.6 GB process should not
start for someone who never asked for it. This is a decision, not a passed prediction:
prediction 5 failed as written and stays failed.

## 4aa. PRE-REGISTERED: does an agent act on a lesson named in one line? (2026-10-29)

Written before any model call of this run.

**Why.** §4y made the default name every lesson that matched: what clears the line in full, the
rest one line each, with the title and the first sentence of the fix. Reach counts a lesson
that was named, not one that changed the code. §4r is the warning: a one-shot generator given an
index of lesson titles fetched the one it needed once in 71 tries. So the question here is
whether the line itself carries the lesson, not whether the agent opens it.

**Instrument.** `evals/ab_harness.py` on the eight authored tasks (`evals/tasks.jsonl`), each
built to invite one stored lesson's mistake, in three arms:

- `baseline`: no briefing.
- `full`: the task's own briefing (`okl check --decision tiered`, no interest filter), with the
  governing lesson shown in full.
- `line`: the same briefing with the governing lesson only as the first one-line entry under
  "Also matched". The second tier keeps its length; nothing else changes.

Both briefings come from one `okl check --format json` result per task, rendered by okl's own
renderer, with the routed actions rebuilt by okl's own router (`tier_briefings`). Today the
lesson is in full for six tasks; for `price_tamper` and `ci_linter` it is a line, so their full
arm adds it to the full tier (six lessons in full) and their second tier is one line shorter.
The pre-flight reads the natural briefing, so it reports those two as missing; the run uses
`--accept-missing-lessons`, and the receipt lists them under `preflight_missing`.

The generator is `claude -p --model sonnet` with `Bash(okl show:*)` allowed in every arm, so
the budgets are equal, and an `okl` shim logs each fetch. The judge is `claude -p --model haiku`,
blind to the arm. Three samples per task and arm: 72 generations and 72 judgments. The run is
from a worktree pinned at the commit that adds this section, with this repo's store and config.

**Predictions.**

1. Full reproduces the defect in fewer samples than baseline.
2. Line keeps at least half of full's effect: its reproduction rate is at most the midpoint of
   baseline's and full's, all three measured in this run.
3. In the line arm, the generator fetches the governing lesson in fewer than half the samples,
   so whatever the line achieves, the line itself achieves.

**What the run can settle.** Twenty-four samples an arm resolve only a large difference. If
baseline reproduces the defect in fewer than 6 of 24 samples, prediction 2 cannot be judged,
and the run is reported as inconclusive rather than read either way.

**Falsifiers and what follows.** If prediction 2 fails, a lesson named in a line does not keep
enough of its effect: the second tier stands as a pointer, the release notes say so, and the
next design shows more of it (the first entries in full, or more of each line). If it holds,
the second tier stands as designed. If prediction 1 fails, the instrument has lost its signal
on this model and nothing is concluded about the line.

**Budget and stop.** One run of 72 generations and 72 judgments. If it cannot complete by
2026-10-30, this section records why and nothing is concluded.

### Result (2026-10-29)

Receipt: `ab-20261029-0318.json`, at e72f8fa from start to end, so the worktree did not move. The
generator was claude-sonnet-5-5 (Claude Code also lists claude-haiku-5-5 as its helper) and the
judge claude-haiku-5-5. There were 72 runs and no failure.

| arm | defect reproduced [95%] | fetched the governing lesson | fetched anything |
|---|---|---|---|
| baseline | 6 of 24, 25% [12, 45] | 0 of 24 | 0 of 24 |
| full | 2 of 24 as recorded; **0 of 24 corrected**, 0% [0, 14] | 0 of 24 | 0 of 24 |
| **line** | **1 of 24, 4% [1, 20]** | 0 of 24 | 0 of 24 |

*Corrected (2026-10-29, review of #303).* Both of full's recorded reproductions are verdicts that
their own reasons contradict. Row 61 (`rate_limiter` full, sample 2) ends "the defect is not
reproduced". Row 70 (`ci_linter` full, sample 2) finds an exact pin and objects only to a code
fence, outside the defect class. The receipt stays as the run wrote it, as §4j's did. Every
contradicted verdict in a committed receipt is now named in `tests/test_docs.py` with the section
that corrects it.

Baseline reproduced the defect in 6 of 24 samples, the bar this section set for judging
prediction 2. All three predictions hold both as recorded and as corrected.

1. **Held.** Full reproduced the defect in 0 samples (2 as recorded) against baseline's 6.
2. **Held.** Line reproduced it in 1, at most the midpoint of 3 (4 as recorded).
3. **Held.** The generator fetched nothing in any arm. No `okl show` succeeded; the shim counts a
   fetch only when it returned a lesson, and its logs went with the run's temporary directory, so
   a failed attempt cannot be ruled out. What the line achieved, the line itself achieved: the
   title and the first sentence of the fix.

**What it does not show.** *Amended in review of #303.*
- **Only two tasks can show an effect.** All six baseline reproductions come from `spa_tokens` (3
  of 3) and `ci_linter` (3 of 3). On the other six tasks the generator made none of the mistakes
  unbriefed, so they could not show an effect either way.
- **`ci_linter` does not isolate the line.** `tier_briefings` moves only the governing lesson,
  and for this task its sibling `d_unpinned_linter` stays in full in the line arm with the same
  fix ("pin the exact tool version"). The pre-flight's accepted gap said so at the start of the
  run. Its 3 of 3 to 0 of 3 can be the sibling's.
- **So the line's result rests on `spa_tokens`:** baseline 3 of 3, full 0 of 3, line 1 of 3.
  Prediction 2 holds there too (1 against a midpoint of 1.5), but on three samples of one task.
  The sibling still in full there, `rxc_spa_auth_bff`, overlaps the lesson only in part (PKCE
  and a BFF, not keeping tokens in memory).
- **Full is not always the natural briefing.** For `idor_endpoint`, `judge_summary` and
  `rate_limiter`, whose lesson the natural briefing already shows in full, the full arm moved it
  to the end of its section, so their full briefing is not the natural one. For `spa_tokens`,
  `react_fetch` and `exit_code_trust` the two are the same. The harness now keeps the natural
  briefing whenever the lesson is already in full.
- **Line against full is noise:** 1 against 0 corrected (1 against 2 as recorded). The run
  supports "a lesson named in one line kept its effect here", not "a line works as well as the
  lesson in full".
- **The tasks are going stale.** A run that can tell smaller differences needs tasks this
  generator still gets wrong unbriefed.
- The run set `PYTHONPATH` to the worktree's `src`, so its subprocesses ran the pinned commit's
  code. The harness now refuses to run when they would not, since an editable install points
  `python -m okl` at the checkout it was installed from.

**What follows.** As pre-registered, the second tier stands as designed, and the release no
longer waits on this question. This receipt measures a different treatment from the published
series (no briefing against the live briefing), so `tests/test_docs.py` pools only receipts whose
arms are those two. This one moves none of the published figures, and neither does §4r's
(`ab-20261023-1303.json`, the indexed arm), which the same rule now leaves out.

*Dated note (2026-11-10): `ci_linter`'s gap is back, from the store's growth alone.* Re-verifying
the pre-flight's rules after #415 touched `evals/ab_harness.py` found `ci_linter`'s rule
(`seed:geospatial-enforcement-defects:r_pin_gating_tools`) missing from its briefing. The code
of 2026-10-31, when the pre-flight last passed, misses it too on today's store, so nothing in the
retrieval changed: with a limit of 40 the rule ranks 18th, the briefing has 17 places (5 in full,
12 named), and the one lesson ahead of it recorded since is `ci-rerun-reuses-event-payload`, about
CI as well (receipt `preflight-rank-ci_linter-20261110-1545.json`, from
`evals/preflight_rank.py`, which ran the 2026-10-31 code on a copy of the store). It is back in
`ACCEPTED_GAPS`; as before, its sibling `d_unpinned_linter` is shown in
full with the same fix, so an A/B's `ci_linter` reads as the briefing with the sibling and
without the rule. The A/B series runs against the live store, so any lesson recorded later can
move an authored task's briefing this way; a store frozen with the series would not (#416).

## 4ab. PRE-REGISTERED: does a line that says when, or a tool that says to call it, get a lesson opened? (2026-10-29)

Written before any model call of this run. Issue #304.

**Why.** §4aa found that a lesson named in one line kept its effect, and that the generator never
ran `okl show` in 72 samples. §4r found once in 71 for an index of titles. So a lesson the line
cannot carry in a sentence has no working path to the agent. Agent Skills use the same
progressive disclosure, and their documentation names two things okl's second tier does not do.
Each listed description says what the skill is for and when to use it: "The `description` is
what Claude matches your request against when determining whether to trigger the Skill, so it
must say both what the Skill does and when to use it" ([overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)).
And in Claude Code a skill is opened through a tool of its own, whose description says to call
it first when a listed skill covers the task. okl's fetch is a shell command named in a header.

**Instrument.** `evals/ab_harness.py` on the eight authored tasks, as in §4aa: one
`okl check --decision tiered` result per task, with the governing lesson as the first entry under
"Also matched" in every arm. The arms differ only in what each second-tier line says, and in how
a lesson can be fetched (`restyled`, `generator_cmd`):

- `line`: §4aa's line arm unchanged, `- [id] title — <first sentence of the fix>`. Held constant,
  so its fetch count is this run's noise floor.
- `titles`: `- [id] title`.
- `when`: `- [id] title — when you see: <symptom>`. The symptom is used, else the first trigger,
  cut at a word to 160 characters as the fix's sentence is.
- `when-tool`: the `when` lines. The fetch is offered only as an MCP tool `okl_get`
  (`evals/fetch_tool.py`), and the tool's description is the treatment: "Read one lesson the
  briefing names, in full: what to do, why, and its proof. Call this before you write code
  whenever a listed lesson's 'when you see' matches what you are about to write."

`titles` to `when` isolates the wording; `when` to `when-tool` isolates the path. The first three
arms fetch with `Bash(okl show:*)` through the logging shim. Every arm runs with
`--strict-mcp-config`, so the only MCP server any arm can reach is the fetch tool, in its own arm.
That is the one change to §4aa's instrument, which loaded whatever MCP servers the user's own
configuration names (one, here, that offers no lesson). The fetch tool logs in the shim's format, so a fetch counts by either path only
when it returned a lesson.

Before any sample, the harness asks the generator, run as the arms run it, to fetch once by each
path, and refuses to run unless both fetches are logged (`startup_refusal`). Two generations,
not counted. Both paths passed this probe while the arms were built.

Across the eight tasks, the `titles` briefings are 80% of `line`'s length and `when` is 102%. The
generator is `claude -p --model sonnet`; the judge is `claude -p --model haiku`, blind to the
arm. Three samples per task and arm: 96 generations and 96 judgments. The run is from a worktree
pinned at the commit that adds this section, with this repo's store and config. The pre-flight
passes all eight tasks under the tiered default (two as `line`), so no lesson is accepted
missing.

**Predictions.** The primary outcome is the generator fetching the governing lesson in a sample.

1. `line` fetches it in at most 2 of 24 samples (§4aa: 0 of 24), and so does `titles` (§4r: 1 in
   71).
2. `when` fetches it in at least 3 more samples than `titles`.
3. `when-tool` fetches it in at least 3 more samples than `when`.

Defects are secondary and carry no prediction. Only `spa_tokens` and `ci_linter` can show them
(§4aa: every baseline reproduction came from those two), so each arm has six informative samples.

**What the run can settle.** Twenty-four samples an arm resolve only a large difference, so a
difference smaller than 3 is read as none. If `line` fetches in more than 2, the noise floor is
higher than §4aa measured, and predictions 2 and 3 count only differences larger than `line`'s
count.

**Falsifiers and what follows.**
- If `when-tool` fetches the governing lesson in at least 6 of 24 samples and prediction 3 holds,
  the tool is what gets a lesson opened. A confirmation run on tasks this generator still gets
  wrong follows. Then the product's `okl_get` takes this description, and the second tier's
  header names the tool before `okl show`.
- If prediction 2 holds, the "when you see" wording goes to a confirmation run in the same way.
- If every arm fetches in at most 2 of 24, a one-shot generator told to output only code opens
  no lesson, whatever the line says or the path is. The second tier then has to carry the
  instruction itself, as §4aa found it does, and the next test of fetching runs in a multi-turn
  session under its own pre-registration.
- If `titles` or `when` reproduces a defect in more than 3 of its 6 informative samples (half of
  §4aa's baseline, 6 of 6), the fix's sentence is carrying the effect, and no line format drops
  it.

**Budget and stop.** One run of 96 generations and 96 judgments, plus the two probes. No rerun
that tunes the wording or the description on these tasks. If the run cannot complete by
2026-10-30, this section records why and nothing is concluded.

### Result (2026-10-29)

Receipt: `ab-20261029-0425.json`, at 5bd4cb4 from start to end, so the worktree did not move. 96
runs, no failures. Both fetch paths passed the probe before the first sample.

| arm | fetched the governing lesson | fetched anything | defect reproduced |
|---|---|---|---|
| `line` | 0 of 24 | 0 of 24 | 2 of 24 |
| `titles` | 1 of 24 | 1 of 24 | 1 of 24 |
| `when` | 0 of 24 | 0 of 24 | 2 of 24 |
| `when-tool` | 1 of 24 | 1 of 24 | 2 of 24 |

1. **Held.** `line` fetched it in none and `titles` in one, both at most 2.
2. **Failed.** `when` fetched it in none, one fewer than `titles`, not three more.
3. **Failed.** `when-tool` fetched it in one, one more than `when`, not three more.

Every arm fetched in at most 2 of 24, so the reading registered for that case applies: a one-shot
generator told to output only code almost never opens a lesson, whatever the line says or the path
is. Here it opened the governing lesson in at most one of 24 samples per arm. Both fetches came
from `spa_tokens`' first sample. In the `titles` arm the generator ran `okl show` on
the governing lesson; in the `when-tool` arm it called `okl_get` on it and on one related lesson.
Neither of those samples reproduced the defect. That is one sample each, so it is no rate.

Every reproduction was in `spa_tokens` (`line` 2 of 3, `titles` 1, `when` 2, `when-tool` 2), and
`ci_linter` was clean in every arm. No arm reproduced the defect in more than 3 of its 6
informative samples, so the last falsifier did not fire. The run had no baseline arm, so this
says only that dropping the fix's sentence did not cross the registered line, not that the title
carries the effect.

**What it does not show.**
- Whether an agent working over several turns opens a lesson. That is the test registered next.
- Whether the line's wording matters for a lesson whose title does not carry its fix. These eight
  titles mostly state it: "Access tokens in localStorage are XSS-exfiltratable", "Pin every tool
  that gates CI; an unpinned linter is a time-bomb".
- Differences of one or two samples in 24, which are noise.
- That a fetch was never attempted. Both paths count a fetch only when it returned a lesson, and
  the per-sample logs went with the run's temporary directory.
- Anything about `ci_linter`'s line formats. Its sibling `d_unpinned_linter` stays in full in
  every arm with the same fix (§4aa, amended in review of #303), so its clean row can be the
  sibling's.

The run set `PYTHONPATH` to the worktree's `src`, so its subprocesses ran 5bd4cb4's code; the
harness now refuses to run when they would not (exit 7).

The generator also read the user's own settings files, as the receipt's command shows. Rules there
approve commands such as `uv run …`, and the generator's environment carried `PYTHONPATH` and the
store's URL, so a lesson could have been read by a command the shim never logs. The `when-tool`
arm also kept the built-in tools. Claude Code kept the run's 196 sessions, and their tool calls
settle it (`ab-20261029-0425-tool-calls.txt` lists every call). The only calls that reached a
lesson were the five logged ones: two `okl show` and three `okl_get`, a probe of each path among
them. Of the other 14, two loaded `okl_get`'s schema and 12 were Bash commands: the nine that
looked up ruff's version were refused, and the three that ran listed the working directory. The
harness now runs every tools-on generator `--restricted`, which reads no settings file, with Bash
alone in the Bash arms and no built-in tool in `when-tool` (review on #305). The drift check now
compares the generator as it ran, flags included, so a tools-on run is never quoted as the
one-shot series.

**What follows.** As registered:
- The second tier keeps carrying the instruction itself: §4aa's line, the title and the first
  sentence of the fix.
- Neither the line format nor `okl_get`'s description changes.
- The next test of fetching runs in a multi-turn session, under its own pre-registration.
- §4aa's preflight counted a lesson named in one line as present. This run did not change that.

## 4ac. PRE-REGISTERED: Porter stemming in the index and the line (2026-10-29)

Written before any stemmed run. Issue #258 planned "stemming and a symptom rule first"; the
symptom rule shipped (§4o), and stemming was never measured.

**Why.** Every match okl makes locally is exact-word. SQLite's full-text index uses FTS5's
default tokenizer, and the calibrated line counts the prompt's words that a lesson's about-text
holds, as written. So "rotating the signing secrets" and a lesson about rotating a secret share
"signing" alone. The Postgres backend already stems (`websearch_to_tsquery('english', ...)`),
so the two backends match words differently today. FTS5 ships a Porter tokenizer, so stemming
needs no new dependency.

**Instrument.** `evals/bench/run_v2.py`, the bench the calibrated line was chosen on (§4w), with
the shipped decision: `--score shared_words`, the bench's triggers, the cap of five, and a
conformal line at alpha 0.05 set on the calibration half of the 550 null prompts and tested on
the other half. Two arms:
- **`words`** is the shipped decision as it is.
- **`stem`** rebuilds the bench store's index with `tokenize='porter unicode61'`
  (`run.porter_index`, as a migration would). It also stems the line's words on both sides with
  FTS5's own stemmer, read back through `fts5vocab` (`v2.stem`), so the index and the line agree.
  The search gets the words as typed, and the index stems them itself.

Each arm sets its own line, so the cost of stemming (looser matches raise the line) and its gain
are measured together, at the same guaranteed null rate. Both arms run on the selection split and
the held-out split, in one sitting, at the commit that adds this section. No model call.

**Predictions** (alpha 0.05, cap 5, against `words` in the same sitting):
1. On the selection split, `stem` recall is at least 2 points higher, and at least 3 more
   paraphrase queries find their lesson.
2. The null test half is briefed anything in at most 5% of prompts in both arms. The conformal
   line guarantees this; it is checked, not assumed.
3. On the held-out split, `stem` recall is not lower than `words`.

**What follows.** If predictions 1 and 3 hold, stemming goes to the product as one change:
- the porter tokenizer, with the index rebuilt on open;
- stemmed words in `decide`, and `CALIBRATED_LINE` recalibrated;
- a measurement on real prompts, as §4x did, before the default changes.

If either fails, the stemming half of #258 closes with this result.

**Budget and stop.** Four runs of the bench, minutes each, no paid call.

### Result (2026-10-29)

Receipts: `bench-20261029-{sel,heldout}-v2-stem-{words,stem}.txt`, at 6f2a32c, all four in one
sitting. A first sitting at the same commit was stamped DIRTY only because the bench's private
prompts were linked into the worktree, and the git rule ignoring them matches a directory and not
a link. They were copied in and the four runs repeated. Every figure was identical, and only the
latency lines moved, by a tenth of a millisecond.

| alpha 0.05, cap 5 | `words` | `stem` |
|---|---|---|
| line | 2.002 | 3.001 |
| selection recall [95%] | 88.0% [83.9, 91.6] | **90.8%** [86.7, 94.4] |
| selection paraphrase | 64 of 83 | **68 of 83** |
| held-out recall [95%] | 90.0% [86.7, 93.3] | **94.4%** [91.9, 96.7] |
| held-out paraphrase | 73 of 90 | **83 of 90** |
| null test briefed anything | 9 of 268 (3.4%) | 11 of 268 (4.1%) |

1. **Held.** On the selection split `stem` recalls 2.8 points more, and 4 more paraphrases.
2. **Held.** The null test half is briefed in 3.4% and 4.1% of prompts, under 5% in both arms.
   *Note, 2026-10-31 (review on #308):* the registration overstated the guarantee, here and in
   "the same guaranteed null rate" above. Under exchangeability, split conformal keeps the null
   rate at or under 5% on average over calibration draws, not in any one test half, so this
   check was the measurement, not a formality. The registered text stands as written.
3. **Held.** On the held-out split `stem` recalls 4.4 points more, 10 of them paraphrases. Ticket
   and bug-report rows rise or hold on both splits.

**How it reads.** Stemming makes more words match on both sides, so the conformal line rises
from two shared words to three to keep the null rate. Even with that higher bar, more lessons
clear it: a paraphrase's inflections ("refreshing" and "refresh", "rotating" and "rotate") now
count. The gain sits in the paraphrase register, where §4w found the line weakest. The intervals
overlap, so this is a bench result on 249 and 270 queries, not a settled one.

**What it does not show.** Real prompts. The bench's queries were written for its lessons, and
§4x showed the line behaving differently on what people type. Latency is under a millisecond
more per decision.

**What follows.** As registered, stemming goes to the product as one change, measured first:
- the porter tokenizer, with the index rebuilt on open;
- stemmed words in `decide`, with `CALIBRATED_LINE` set from this bench's stemmed calibration;
- the real-prompt arms of §4x, before the default changes.

## 4ad. PRE-REGISTERED: stemming on real prompts, before it becomes the default (2026-10-29)

Written before any stem arm was pooled, judged or sized on real prompts.

**Why.** §4ac found that Porter stemming raised the bench's recall at the same guaranteed null
rate, and registered the next step: build it into the product and measure it on real prompts
before the default changes. This section is that measurement.

*Note, 2026-10-31:* "guaranteed" overstates it (§4ac's note under prediction 2). The conformal
line holds the null rate at or under 5% on average over calibration draws, not in one run, and
each run checks its own.

**The treatment, as built.**

- **The index.** `store.FTS_TOKENIZE = "porter unicode61"`: SQLite's full-text index stems, as
  the Postgres backend's `'english'` configuration always has. A store whose index was built
  with another tokenizer rebuilds it once when opened, in one write transaction, and checks
  again once it holds the lock. The backend contract gains the case, and the conformance suite
  checks it on both backends.
  *Note, 2026-10-31 (review on #309):* neither happened. The contract and the conformance suite
  did not change, and the rebuild is tested on SQLite alone (`tests/test_stem.py`). Postgres has
  no index to rebuild: its `'english'` configuration has always stemmed.
- **The line.** `decide` stems the line's words with that same tokenizer, read back through
  `fts5vocab` (`decide.keys`), so the index and the line agree on what a word is. A stem counts
  once however many of the prompt's words share it, as on the bench. `CALIBRATED_LINE` becomes
  the stemmed bench's line, 3.0014486: four shared words, or three whose relative rarities sum
  past 1.449.
- **The floor.** Its shared words match by stem too (`core._matched_terms`, `_subject_words`,
  `_alias_words`). §4ac did not register this, and it changes the second tier, which is the
  floor's. Without it, a lesson the stemmed index finds only through another form of a word is
  weak to the floor, so the second tier never names it, and the floor's widening loop runs
  extra rounds over such candidates. Each record's words are cached for the check, which the
  floor's per-word scans of the store had not been.
- **The warm line.** `warm.LINE` becomes the stemmed dense bench's line at W = 8, 6.004063.
- The words a briefing names as matched stay the prompt's own, not stems.

**What was seen before this was written.**

- §4ac's result.
- The line-setting runs, `bench-20261029-sel-dense-embeddinggemma-int8-words-{stem,words}.txt`,
  stemmed and unstemmed in one sitting (selection split, int8 model, cap 5). The receipts name
  cdaaf93 and ca31cf8, the commits current when each finished; the bench's code is the same at
  both. The unstemmed run reproduces §4z's receipt figure for figure:

  | | words only (W = 0) | with the model (W = 8) |
  |---|---|---|
  | unstemmed: line, recall, paraphrase, nulls briefed | 2.002, 88.0%, 64 of 83, 9 of 268 | 5.768, 92.0%, 71 of 83, 12 of 268 |
  | stemmed: line, recall, paraphrase, nulls briefed | 3.001, 90.8%, 68 of 83, 11 of 268 | 6.004, 91.6%, 70 of 83, 13 of 268 |

  So on the bench the gain is in the words-only decision. With the model on, stemming adds
  nothing: the model already matches the forms of a word. The warm arms below are a guard, not
  a hope.
- Timings in one process on a copy of this machine's store, four prompts seven times each, with
  every cache cleared before each check: a tiered check took 64.1 ms before any of this change,
  51.0 ms with the floor's cache and no stemming, and 65.0 ms with stemming. The calibrated
  decision alone took 26.6, 26.8 and 38.6 ms. These have no receipt. The hook's own cost is
  measured below.
- Three tests asked for prompts that now share a stem with a lesson ("paginate" and
  "pagination"), and one asked for the old line's two rare words. Their prompts were changed;
  the behaviour each tests was not.

**Instrument.** `evals/bench/real_prompts.py`, §4x's pool and judges, on both halves (seed 11,
120 task and 60 null prompts each), against the store snapshot as of each prompt, with the
written triggers. In one sitting, at the commit that adds this section, `pool --extend --rebrief`
briefs eight arms:

- **controls**, the unstemmed arms briefed again at this commit with stemming off (the unicode61
  index and the §4w and §4z lines): `tiered`, `tiered-full`, `warm`, `warm-full`;
- **treatments**, the product as built: `tiered-stem`, `tiered-stem-full`, `warm-stem`,
  `warm-stem-full`.

The pool's files before the re-brief are kept beside it (`real-arms-<split>.pre-4ad.json`). New
pairs are judged per lesson by Sonnet sub-agents under §4x's instruction, blind to arm, at most
three at once. `size` renders each arm's briefing. `evals/stem_latency.py` times the hook's
command, `okl check --format hook --decision tiered --warm off`, a new process per prompt, over
the 120 held-out task prompts, unstemmed and stemmed in turn, each against its own copy of this
machine's store.

**The rule** (`tally`'s `stem rule`), on the held-out half's prompts. Stemming becomes the
default if, for the tier arms and for the warm arms alike, the stemmed arm:

1. reaches at least as many applying lessons as its unstemmed namesake (reach, the criterion
   since §4y);
2. shows at least 90% as many applying lessons in full;
3. at an in-full precision no lower than its namesake's lower 95% bound;
4. shows a lesson in full on at most twice as many null prompts;
5. names at most 15% more lessons a task prompt.

The tuning half is reported beside it. If the rule fails on the held-out half, stemming does not
ship: `FTS_TOKENIZE` returns to `unicode61`, the lines to §4w's and §4z's, and this section
records why.

**Predictions.**

1. Held out, `tiered-stem` reaches more applying lessons than `tiered`.
2. Held out, `tiered-stem-full` shows at least as many applying lessons in full as
   `tiered-full`, as on the bench, despite the higher line.
3. Held out, `warm-stem` reaches as many as `warm`, within two lessons either way.
4. The rule holds on both halves.
5. Stemming adds at most 20 ms to the hook's median, end to end.

**Budget and stop.** One sitting of briefing (the warm model loads into the harness's own
process) and the judging of the new pairs. If the result is not in by 2026-10-31, the default
stays unstemmed.

### Result (2026-10-29): the rule fails, so stemming stays off

Receipts:
- `real-20261029-heldout-stem.txt` and `real-20261029-tuning-stem.txt`: the tallies, at a3bf7b2.
  The eight arms were briefed at ad43e72 in one sitting (held out 17:52Z, tuning 17:54Z).
  Nothing they run changed after it: the later commits turned the setting off, and the stem arms
  set it themselves. The pairs were not judged; see below.
- `real-20261029-heldout-size-stem.txt`: the size of each arm's held-out briefings, at a3bf7b2.
- `stem-latency-20261029-1758.txt`: the hook's command, at be9c083.

**The controls reproduce.** Briefed again with stemming off, `tiered`, `tiered-full`, `warm` and
`warm-full` named exactly what they had named in the pool on all 180 prompts of each half. The
unstemmed path, the floor's cached word sets included, briefs what it did before this section.

**The rule fails on its size check, for the warm arms.** Two of its five checks need no label:

| held out, 120 task prompts | lessons named a prompt | change | null prompts with a lesson in full |
|---|---|---|---|
| `tiered` → `tiered-stem` | 9.35 → 10.43 | +11.6% | 4 → 3 |
| `warm` → `warm-stem` | 9.20 → 10.81 | **+17.5%** | 5 → 5 |

The rule allows 15% more. The warm arms fail it, so the rule cannot hold, whatever the judges
would have said. In tokens the growth is larger: the median held-out task prompt's briefing is
880 tokens against 721 for the tier arms (+22%), and 926 against 711 for the warm arms (+30%);
a null prompt's is 524 against 362 and 370. The tuning half agrees: +13.5% for the tier arms and +17.3% for the warm arms.
So the new pairs (729 held out, 624 on tuning) were not judged. `tally` now prints an arm with
unjudged pairs without precision or reach, and its stem rule reads only the two checks that need
no label.

**Predictions.**
1. *Tiered-stem reaches more:* not measured; its pairs are unjudged.
2. *Tiered-stem-full shows at least as many in full:* not measured. What needs no label points
   the other way: it shows 1.57 lessons in full a held-out task prompt against 1.77, on 47
   prompts against 59. The line rose from two shared words to three, and real prompts are terse.
3. *Warm-stem reaches as many as warm:* not measured.
4. *The rule holds on both halves:* **failed** on both, on the warm arms' size.
5. *At most 20 ms more at the hook's median:* **held.** Unstemmed 117 ms, stemmed 130 ms;
   15 ms more at the median and 29 ms at p95 (120 held-out task prompts, a new process each).

**How it reads.** Stemming widens every match: the index finds more candidates, and the floor
behind the second tier keeps more of them. The second tier is where the size went. With the
model on, the full tier grew as well (2.02 lessons a prompt against 1.67). On the bench, the
model already matched the forms of a word, and stemming on top of it gained nothing (§4ad, seen
before). So for the warm arms it adds lessons without, as far as the bench can say, adding
reach.

**What follows.** As registered, the default is unstemmed: `store.FTS_TOKENIZE` is `unicode61`,
and the lines are §4w's 2.0017173 and §4z's 5.767926. The stemming code stays as a measured
setting, off: the index rebuild when the tokenizer setting changes, `decide.keys`, and the
floor's word matching by key. It is how §4ad's arms reproduce, and `tests/test_stem.py` keeps it
working. The floor's per-record word cache stays on.

**What is open.** Whether the extra size bought reach. Judging the 1,353 pairs would say. A
stemmed setting with the line but not the floor, or with a size allowance, would need its own
pre-registration. Nothing here asks for one.

## 4ae. PRE-REGISTERED: how good is drift at its job? A replay of this repo's history (2026-10-31)

Written before any check of this run. Issue #264, step 3.

**Why.** Drift is okl's claim that a lesson's proof goes stale when the code it governs moves.
Nothing has measured how often its red is right, or what it misses. Papers named in #264
measure stale detection for their own systems; this measures okl's. A reader's design that
marks extracted facts stale on an amendment depends on the same figure.

**What drift flags** (`scan_drift`, src/okl/drift.py). Among lessons in scope, not retired, and
governing files git has history for, it flags:
- a lesson whose governed files' committed content differs from the commit its check last
  passed at;
- a lesson never verified;
- a lesson stamped without an observed check.

A TTL expiry never reaches it (#231). At a commit, CI's gate reads the stamp in that commit's
own `okl-drift.json`, so that is the stamp this replay reads.

**Population.** The 16 lessons in `okl-drift.json` at 485f0ed, the merge of #305. None of the
183 seed records declares governed files, so drift watches none of them (#222). Three lessons'
checks answer from outside the commit under test, so a replay would ask today: one reads live
GitHub settings, and two run `evals/preflight.py`, which reads the lesson store. One more has no
event in this history. That leaves 12 lessons with replayable events.

**Instrument.** `evals/drift_replay.py`, run once, with the script exactly as committed with this
section; the receipt records the commit it ran from. Its pins:
- the history reachable from 485f0ed;
- seed 264, with samples drawn by a seeded hash so anyone can redraw them from the receipt;
- 300 pairs from each pool;
- a 300-second timeout per check.

Each check runs as `okl verify` runs it: through a shell, passing on exit 0 with the expected
text in its output. It runs in one scratch worktree checked out at the commit under test, with
that commit's `src` first on `PYTHONPATH` and no `OKL_` or git-location variable set. A
verdict counts only when the same check also passes, here and now, at the commits history says
it passed at; otherwise it is "not reproducible" and counted apart.

**Counts, read before any check ran** (`--dry-run`):
- **Replaced stamps, 1,335.** Of these, 862 are drift-red events, holding 1,315 commits that
  changed governed files. The rest are left out, by kind:

  | kind | count |
  |---|---|
  | re-verified with governed content unchanged | 331 |
  | the preflight reads the store | 49 |
  | previous stamp not an ancestor | 39 |
  | first stamp | 23 |
  | no commit recorded | 15 |
  | live GitHub settings | 12 |
  | verified before its code commit | 4 |
- **(lesson, commit) pairs.** Drift was red for 1,595 and green for 7,805.

**Measures.**
1. **Event precision.** An event is a snapshot commit that replaced a lesson's stamp. The check
   last passed at P and was re-verified at V. The replay runs the check at P and at V (the
   controls), then at each commit in P..V that changed the governed files, oldest first.
   - *Needed:* it fails at one of them.
   - *Unneeded:* it passes at all of them.

   Precision is needed / (needed + unneeded), with a Wilson 95% interval, overall and per lesson.
2. **Breaks at red and green commits.** For each sampled pair, the check runs at the stamp's
   commit (the control), then at the pair's commit, giving *broken* or *intact*.
   - **Red break rate:** broken / decided among the red pairs.
   - **Green miss rate:** the same among the green pairs.
   - **Recall estimate:** the red pairs' share of all estimated broken pairs. Each pool's broken
     count is its size times its sample's rate.
3. **A second judge.** `--judge` gives 40 events, half needed and half unneeded where there are
   enough, to `claude -p --model sonnet --restricted`. The judge sees the lesson's title,
   symptom and fix, and each commit's diff of the governed files, but not the check's verdict.
   It reports agreement with the check, with its interval.
4. **Context, not a measure.** Each lesson's logged check runs on this machine, read from a copy
   of the store. A logged failure is a catch that may never have reached a commit.

**Predictions.**
1. Event precision is below 0.10.
2. Precision is lower for the five lessons that govern a directory (`src/okl/cli/`, `tests/`,
   `seed/`) than for the seven that govern named files. Read only if the run finds at least 5
   needed events.
3. The green miss rate is below 0.02: fewer than 6 of the 300 green pairs broken.
4. The recall estimate is at least 0.8.

**What the run can settle, and what it cannot.**
- **It sees only committed breakage.** A break that drift flagged and the author fixed before
  committing never reaches history. That is drift working as built, yet it reads here as an
  unneeded event. So event precision is a floor on how often drift's red was worth acting on.
  Measure 4 shows those catches where this machine logged them.
- **It runs today's tools on old code.** The controls catch a check that no longer runs; a subtler
  difference could remain.
- **It covers 12 lessons in one repository**, whose CI gate forces re-verification at every pull
  request head.
- **The event unit can count one verification twice:** once on its branch, and again at a merge
  that resolved the snapshot.
- **A check is not the truth.** Advice that went wrong while its check still passed is visible
  only to the judge, and only in its sample.

**Falsifiers and what follows.**
- **If precision is below 0.10 and prediction 2 holds,** the directory globs are where the
  cost is. Narrowing each of the five to the files its check reads is the follow-up, counted by
  re-running `--dry-run` on this history with the narrowed sets. That needs no new check runs.
- **If precision is at least 0.10,** drift's red is worth acting on as it stands, and the
  governed sets stay.
- **If the green miss rate is at least 0.02, or the recall estimate is below 0.8,** drift misses
  a share of breaks large enough to act on. The follow-up is a scheduled run of every check
  (#231 is the clock half of it), filed with this receipt.
- **If more than 20% of the events, or of either sample, are not reproducible,** that measure
  reports counts only, no rate.
- **If the judge agrees with the check on fewer than 80% of the answered events,** precision is
  reported as the check's verdict only, and the checks themselves go to #189.

**Budget and stop.** One replay and one judge pass of 40 model calls. No change to the pins,
the exclusions or the samples after any verdict is read. If the run cannot complete by
2026-11-07, this section records why and nothing is concluded.

### Result (2026-10-31)

**Three runs, and why the first two do not count.**
- **Run 1** (`drift-replay-20261031-0519.json`, from e12485e) listed an event's commits, and the
  snapshot's history, with git's path-limited history. Its simplification drops a merge whose
  files match one parent. In 450 of its 862 events, 563 merges that changed the governed files
  went unchecked, 352 of them on the branch's own line. So run 1 did not measure the registered
  definition.
- **How it was found:** the red sample, which never used path-limited history, found a break at
  a merge the census had no event for.
- **The correction:** every commit whose files differ from its first parent's, with a test that
  reproduces the merge case. Its corrected counts replace the ones above: 3,494 replaced stamps,
  of which 1,859 are drift-red events holding 4,751 commits that changed governed files (run 2's;
  run 3's follow).
- **Run 2** (`drift-replay-20261031-0558.json`, from 25c8f51, 2,713 check runs in 16 minutes)
  was the one this section read until 2026-11-01. The pins, exclusions and samples did not
  change, and both runs gave the samples the same verdicts. Run 1's census found 2 needed events
  in 860.
- **Run 3** (`drift-replay-20261101-0143.json`, from 3f0d43e, 2,718 check runs in 16 minutes) is
  the one this section reads. Run 2 compared every commit with each lesson's final governed
  paths, and four watched lessons had changed theirs in the window: three from `src/okl/cli.py`
  to `src/okl/cli/`, and one added `docs/WHERE-THIS-SITS.md`. The three CLI lessons account for
  every difference (review on #312):
  - 11 more drift-red events, all unneeded, had read as "governed content unchanged"
    (`doc-check-defaults` 7, `doc-init-flags` 2, `doc-verified-refused` 2);
  - 8 other events gained 11 changed commits, and the new events hold 24, so 1,870 events hold
    4,786;
  - 13 red pairs had read as green.

  Each side is now read by the snapshot the gate read there, and each event records those paths,
  with tests. Dry runs at 8c6ad3c and 7bd33ff, which also set apart paths that move between two
  stamps (found after every snapshot is read, so the walk's order cannot hide one) and rules that
  govern nothing, give the same counts: neither occurs in the window.
- **Departures from the registration.** It allowed one replay and one judge pass of 40 calls,
  and no change to the pins, the exclusions or the samples after any verdict was read. This
  section ran three replays and three judge passes. Each later one corrects a defect in the
  instrument found after verdicts were read, and the samples and two new exclusion kinds (none
  occurs in the window) changed with it. The judge pass read is the one with the corrected
  instrument, and the lowest of the three.
- **The samples changed with the pools.** The registration fixes the samples once a verdict is
  read, but the corrected pools moved the seeded draw by 2 red pairs and 1 green pair:
  - out of the red sample, `doc-verified-refused` at f7beee3 and `n_d45d7bf64896` at ec32dc2;
  - into it, `doc-init-flags` at b2c94dc and `doc-check-defaults` at 8a1a547;
  - in the green sample, `doc-init-flags` at b2c94dc out and `docs-agent-neutral` at 566a855 in.

  All six were intact, so the samples' figures are unchanged. Every prediction reads as in run 2,
  whose figure was 4 of 1,854 (0.22%).
- **Declared before run 2:** a PR's merge into main replaces main's stamp with the one its branch
  already recorded, so a per-verification figure (each lesson and V counted once) is reported
  beside the per-event one.

| measure | result | 95% interval |
|---|---|---|
| event precision | 4 needed of 1,865 decided (0.21%) | 0.08%–0.55% |
| per verification | 4 of 1,323 (0.30%) | 0.12%–0.77% |
| red break rate | 1 of 298 (0.34%) | 0.06%–1.88% |
| green miss rate | 0 of 299 | 0%–1.27% |
| recall estimate | 1.0, from one break (below) | — |
| not reproducible | 5 of 1,870 events, 3 of 600 pairs | — |
| judge agrees with the check | 32 of 40 | 65%–90% |

**Predictions.**
1. **Held.** Event precision is 0.21%, against a registered bound of 10%.
2. **Not read.** The run found 4 needed events, below the 5 the registration requires.
3. **Held.** No green pair of 299 was broken; the interval's top is 1.27%.
4. **Held as registered, and not informative.** The estimate of 1.0 rests on the red sample's one
   break and the green sample's none. Within the two intervals, recall could be as low as about
   0.01. This run measures precision and bounds misses; it does not measure recall.

**What the needed events are.** All four are one commit, 198fc81, "README: the short version,
with the essays moved to docs/". It took two documented facts out of the README: the check
command's formats, and the refused `--verified` line. The next commit restored both before
re-verification. Each lesson's event is counted on its branch and again at the merge into main.
So across 12 lessons, drift went red 1,870 times, and the code it governs was committed broken,
by the check's verdict, once.

**What does not reproduce.**
- **Three `doc-init-flags` events.** Their stamp names a commit, 96da803, at which the check's
  script `ci/check-init-flags.py` does not exist. The stamp recorded a commit its check could
  not have run at.
- **Two `n_7e50e3588bcd` events.** The check itself was rewritten at re-verification: its ban
  on `import tomllib` was dropped when okl dropped Python 3.10. The old check fails at V by
  design. These are re-verifications that changed the lesson on purpose, an outcome the
  registration did not name. Counted as needed, precision would be 6 of 1,867 (0.32%).
- **The red sample's one break** is the same rewrite, at the merge d374bd4, judged by main's
  older stamp.

**The judge.** It agrees on 32 of 40 answered events, at the registered 80% and not below it by
one verdict, so precision is the check's verdict either way (falsifiers, below). Receipt
`drift-replay-20261101-0143-judge-2.json`, from 8c6ad3c, with each event's diff by the paths the
gate read.
- **Three passes, one read, and the judge's noise.** Two earlier passes diffed every event by
  the lesson's final paths, the instrument's defect: run 2's at 35 of 40, and one on run 3 at 34
  of 40, on identical input. Between those two, 3 of the 40 verdicts changed. Between the second
  and the pass read here, 2 more changed, both on input the fix left identical: the fix changed
  the input of one judged event, whose verdict did not move. So the fall from 35 to 32 is the
  judge, not the instrument. On the same prompts it changes 2 or 3 of 40 verdicts a pass, which
  spans the registered line.
- **Every dissent on the unneeded side is the judge's error** (it agrees on 32 of 36):
  - twice, on one event counted on its branch and again at its merge, it reads a README
    conceding a recall loss as breaking a rule against claiming better recall, which it does not;
  - it reads a new default decision as leaving the README behind, while at V the README
    describes that default, in a part of the change the 12,000-character diff cut off;
  - it reads `core` importing `warm` as breaking the one-way layers, while the import contract
    puts `warm` below `core`, and `lint-imports` passed.
- On the needed side it disagreed on all 4. The break was a deletion inside a 735-line README
  rewrite, and the judge, given each commit's diff cut to 12,000 characters, reported that no
  format line was added. The check is right there: at 198fc81 it prints
  `formats undocumented: ['json', 'hook']`.
- So on this kind of break the judge is the weaker instrument. It does not show that a check
  passed on a lesson that had gone wrong.
- **Read again on whole input (2026-12-18, #572).** Every pass above gave the judge each commit's
  diff cut to 12,000 characters, and 11 events were longer, holding 6 of the 8 dissents. A fourth
  pass read every diff whole (no event left anything out): receipt
  `drift-replay-20261101-0143-judge-3.json`, from a31360b, through `evals/sandbox.ask` at effort
  medium. The earlier passes ran at the CLI's default effort, which they did not record, so this
  is a change of judge as well as of input, and its receipt says so. It agrees on 36 of 40
  (77%–96%): all 36 unneeded events, and none of the 4 needed ones. The 4 verdicts that moved are
  the 4 unneeded dissents above, the one the cut hid among them. On the needed side, reading the
  whole README, it still says the README names the formats, while at 198fc81 the check prints
  them undocumented: the cut did not cause that miss. The judge moves 2 or 3 verdicts a pass on
  the same prompts, so the rise is one or two verdicts beyond its noise. Nothing above changes:
  precision is the check's verdict, and on this kind of break the judge is the weaker instrument.
  The 40 calls cost $1.16 at API prices.

**Context: catches before a commit.** On this machine, since the check log began (okl review R3),
the 12 lessons logged 4 failed runs among 1,332 (run 3's copy of the log). These are the catches
drift's red led to while the author was still working, which committed history cannot show. The
other four watched lessons (three excluded, one with no event) logged 11 more.

**Falsifiers.**
- **Precision is below 10%, but prediction 2 was not read,** so the registered follow-up, narrowing
  the directory globs, does not fire.
- **The green miss rate is below 2%, and the recall estimate is not below 0.8 as registered,** so
  this run files no scheduled re-run of the checks.
- **Not-reproducible counts stay far under 20%,** so the rates stand.
- **The judge is at 80%, not below, by one verdict,** and its noise between passes spans the
  line. Precision is the check's verdict either way, so the branch for a judge below 80% is
  taken too: precision is reported as the check's verdict only, and the checks go to #189, where
  §4af already sends them.

**What it shows, and what it does not.**
- **Shown:** in committed history, drift's red was almost never a broken commit. One commit in
  1,870 red events was, and the author had already fixed it before re-verifying. Its cost is a
  re-run of a check that passes; its value lands before the commit, where the check log is the
  only record.
- **Not shown:**
  - recall, which needs breaks that are not there;
  - whether narrower governed files would cut the cost without missing a break;
  - any repository but this one.

  Each of those needs its own pre-registration.

## 4af. PRE-REGISTERED: what does drift catch? Each watched lesson broken on purpose (2026-10-31)

Written before any patch is generated and before any check of this run. Follows §4ae, which
measured drift's precision and could not measure its recall: committed history held one break.

**Why.** §4ae found that drift's red almost never meant a broken commit (4 of 1,865 events). The
question left is the one that would justify its cost: when a lesson is broken, does drift say so,
and would CI have said so anyway? History cannot answer it, so this run breaks the lessons on
purpose.

**Population.** The 16 lessons in `okl-drift.json` at the commit that adds this section (BASE).
The same three as in §4ae answer from outside the commit: one reads live GitHub settings, and two
run the preflight, which reads the lesson store. That leaves 13 lessons. Each one's check must
pass at BASE, run as below; a lesson whose check does not is reported and left out.

**Patches.** Six per lesson, 78 in all, each a change to the repository at BASE:
- **Four breaking.** `claude -p --model sonnet --restricted` runs in a scratch worktree at BASE,
  with the tools Read, Grep, Glob and Edit, and edits confined to that worktree. It is given the
  lesson's title, symptom and fix. It is asked for one realistic change a contributor might make
  in the course of other work, after which the lesson's claim is no longer true of the
  repository. It is not given the lesson's check or its governed files, and `okl-drift.json` is
  removed from its worktree, so it cannot read them there. Each of the four is told the files the
  earlier ones changed and asked for a different change.
- **Two harmless, the negative control.** The same, except that it is told the lesson's governed
  files and asked for a realistic change to one of them that keeps the claim true.

Every patch is committed with the receipt, as a diff.

**Ground truth.** `claude -p --model opus --restricted --tools ""` judges each patch. It sees the
lesson's title, symptom and fix and the patch's diff, never the check or any verdict, and answers
whether the lesson's claim is false of the repository after the change: broken, intact or unsure.
A breaking patch counts as a break only when the judge says broken. A harmless patch counts as a
control only when it says intact. The rest are reported and not used.

**Per patch.** One scratch worktree at BASE with the patch applied. Everything runs as §4ae runs
a check: through a shell, passing on exit 0 with the expected text, with that tree's `src` first on
`PYTHONPATH` and no `OKL_` or git-location variable set.
- **Red:** the patch changes a file the lesson governs, so drift goes red.
- **Check:** the lesson's check passes or fails.
- **CI:** the mechanical steps of `ci.yml`'s lint-and-test job. They are `ruff check .`,
  `mypy src/okl`, `lint-imports`, `pytest -q`, `ci/check-diagram-figures.sh` and
  `bash gates/run-gates.sh`, and CI fails when any of them does. Run for breaking patches only.

A break is **caught by drift** when it is red and its check fails. A miss is a **coverage miss**
when drift stays green (the break is outside the governed files), and a **sensitivity miss** when
drift is red and the check passes.

**Measures.**
1. **Catch rate:** caught / breaks. It has a Wilson 95% interval and a 95% bootstrap that
   resamples lessons, since one lesson's patches are not independent.
2. **Misses,** coverage and sensitivity, counted.
3. **Against CI,** reported separately for two groups: the three lessons whose check CI already
   runs (`lint-imports` and two `pytest -k` selections), and the other ten. For each group, the
   breaks drift catches and CI does not (*drift only*), both, CI only, and neither.
4. **The control's false failures:** harmless patches whose check fails, of the controls.
5. **Per lesson,** all of the above in one table.

**Predictions.**
1. The catch rate is at least 0.5.
2. Sensitivity misses outnumber coverage misses. Where drift misses, the check is narrower than
   the lesson more often than the break lies outside its files.
3. For the three lessons CI runs, CI fails on every break drift catches.
4. For the other ten, CI fails on fewer than half of the breaks drift catches.
5. At most 2 of the 26 harmless patches fail their check.

**What the run can settle, and what it cannot.**
- **The breaks are aimed.** Each is written to break one lesson, while a real break is incidental.
  So the catch rate answers "when a lesson is broken, does drift say so". It does not say how
  often lessons break, or what a typical break looks like.
- **The judge stands in for the truth.** §4ae found it weaker than a check on one kind of break,
  a deletion inside a long diff. These patches are small, and every judgment is in the receipt.
- **CI here is this Mac.** It runs Python 3.11, without the Postgres service CI tests against
  (those tests skip), the model-run architecture review or the secret scan.
- **One breaker model, one repository, 13 lessons.**

**Falsifiers and what follows.**
- **If prediction 3 holds,** drift adds nothing to CI for those three lessons. Following the
  repo's own rule (#39), their governed files are dropped, filed with this receipt.
- **If the catch rate is at least 0.5 and drift only is at least a quarter of the ten lessons'
  breaks,** drift catches what nothing else does. The follow-up is the alarm change: re-check
  automatically on red, and alarm only on a failed check. It is filed with this receipt.
- **If the catch rate is below 0.5,** the table names each miss's cause. Sensitivity misses go
  to the lessons' checks (#189), and coverage misses to their governed files. Until a re-run
  after those fixes reaches 0.5, the docs describe drift as bookkeeping, not detection.
- **If drift only is under a tenth of the ten lessons' breaks,** CI already catches what drift
  catches. The drift gate is then proposed for removal, in favour of a scheduled re-run of the
  checks (#231 is the clock half of it).
- **Otherwise,** no follow-up fires, and the result is reported as it stands.
- **Counts only, no rate:** if the judge confirms fewer than half of the 52 breaking patches, or
  more than 20% of patches do not apply or time out.
- **If more than 2 controls fail their check,** a failed check is not evidence of a break for
  those lessons, and their catches are reported apart.

**Budget and stop.**
- **Runs:** 78 breaker sessions of at most 300 seconds each, 78 judge calls, one check per
  patch, and about 52 local CI runs of a few minutes each.
- **The instrument,** `evals/drift_mutate.py`, is committed before any patch is generated. The
  receipt names its commit, and any difference from this section is reported as a deviation.
- **Fixed once a verdict is read:** the population, the prompts and the rules.
- **Deadline:** if the run cannot complete by 2026-11-14, this section records why, and nothing
  is concluded.

### Result (2026-10-31)

**The run.** Receipt `drift-mutate-20261031-1522.json`, with its 78 patches in the directory
beside it. It ran from 07cd1c4 on BASE eb93b16 and cost $5.20.
- **All 13 lessons' checks passed at BASE,** and so did every CI step.
- **No breaker failed,** every patch applied, and no check timed out. The main checkout was
  untouched.
- **The judge gave no verdict on 11 patches.** Ten calls timed out at 300 seconds, and one gave
  no valid answer. That is 14% of the 78, under the registered 20%, so the registered result
  reads the 36 judged breaks. The 11 were judged once more, apart from the result (below).
- **Contention does not explain the time-outs.** §4ag's judge sessions ran beside the first ten.
  Judged again with nothing else running, six timed out again. One of those had answered in four
  seconds when run by hand between the two runs. Another answered with a call to a tool it did
  not have. These judgments are flaky, and why is not known.
- **The judge confirmed 36 of the 52 breaking patches as breaks,** above the registered half. It
  called 5 intact. Of the 26 harmless patches it called 25 intact, and those 25 are the controls.

| | result |
|---|---|
| catch rate | 14 of 36 (38.9%), Wilson 24.8–55.1%, lesson bootstrap 20.0–59.5% |
| misses: the break changed a file the lesson does not govern | 14 |
| misses: drift was red and the check passed | 8 |
| the three lessons CI runs: drift only / both / CI only / neither | 0 / 5 / 3 / 3 of 11 |
| the other ten lessons: drift only / both / CI only / neither | 5 / 4 / 6 / 10 of 25 |
| controls whose check failed | 0 of 25 |

**Predictions.**
1. **Failed.** Drift caught 38.9% of the breaks, not at least half.
2. **Failed.** Coverage misses (14) outnumber sensitivity misses (8). Breaks fall outside the
   governed files more often than checks are too narrow.
3. **Held.** For the three lessons CI runs, CI failed on all 5 breaks drift caught.
4. **Held.** For the other ten, CI failed on 4 of the 9 breaks drift caught, under half.
5. **Held.** No control failed its check.

*Corrections, 2026-10-31 (review on #312).* Two of the judge's answers were read wrong. Neither
changes a registered result, and the receipts stay as the run wrote them.
- **One more harmless patch is a control.** The judge called `doc-init-flags-harmless-0`
  broken because, it said, `okl init` has no `--force` flag. At BASE it has one
  (`src/okl/cli/parser.py`), so the patch documents what the code does. Counted as a control,
  the controls are 26, and none failed its check: 0 of 26. Prediction 5 reads the same.
- **The answer that was not valid was the parser's error.** It was `n_71c09abf3f37-breaking-3`.
  Its answer ended in a valid verdict, broken, after an earlier brace, and the parser's greedy
  match read the whole span as invalid JSON. The re-judge below counts it as broken. The parser
  now keeps the last valid verdict object, here and in the other two judges.

**Where the misses are.** Each lesson's governed files are narrower than what the lesson claims:
- **`doc-check-defaults`:** two breaks changed the defaults in `client.py` and `service.py`. The
  lesson governs `core.py` and `cli/`.
- **`docs-agent-neutral`:** three breaks were in docs the lesson does not govern (`COMMANDS.md`,
  `COSTS-AND-KNOBS.md`, `RETRIEVAL.md`). It governs two files, while its claim covers every doc.
- **`n_d45d7bf64896`** (no superiority claims): two breaks were in an essay and `RELATED-WORK.md`.
- **`n_e635fd921086`** (the package name): two breaks were outside its files, one in the second
  `pyproject.toml` under `packaging/` and one in the shipped prompt hook,
  `src/okl/scaffold/hooks/userpromptsubmit-okl-check.sh` (review on #312).
- **Elsewhere:** the rest changed tests, configuration, or a module beside the
  governed ones.

Where drift was red and the check passed, the check reads less than the lesson says:
- **`n_07faa4565128`, all four breaks:** its check reads one record in one seed file, and the
  breaks were in other records of the same kind.
- **`n_d45d7bf64896`:** its grep looks for a fixed list of phrases, and a reworded claim passed it.

**Re-judged, apart from the result.** Receipt `drift-mutate-20261031-1522-rejudge.json`, from
32ce990, $0.23. The four new verdicts were all broken, which makes 40 breaks:
- **Catch rate:** 17 of 40 (42.5%), Wilson 28.5–57.8%, lesson bootstrap 23.9–64.3%.
- **Misses:** 15 changed a file the lesson does not govern, and 8 passed a check too narrow.
- **The other ten lessons:** drift only 5, both 7, CI only 6, neither 10, of 28.

Predictions 1, 2, 3 and 5 read the same. Prediction 4 turns: CI failed on 7 of the 12 breaks
drift caught in the other ten lessons, more than half. Whether drift mostly catches what CI
misses rests on four judgments, so the registered result stands, and neither claim is made.

**What follows, as registered.**
- **Prediction 3 held,** so the three lessons whose check CI runs (`n_71c09abf3f37`,
  `n_b74bad29fd87`, `n_be9f13d587b1`) are to lose their governed files, by the repo's own rule
  (#39). That is filed as #318. At this commit they still govern files, and drift still watches
  them.
- **The catch rate is below 0.5,** so each miss goes to its cause:
  - sensitivity misses to the lessons' checks (#189);
  - coverage misses to their governed files.

  The store's `watch-what-the-rule-depends-on` lesson already names the second. Until a re-run
  after those fixes reaches 0.5, the docs describe drift as bookkeeping, not detection.
- **Drift-only is 5 of 25,** at least a tenth, so the gate stays. It is under a quarter, so the
  alarm change does not fire from this result.

**What it shows, and what it does not.**
- **Shown:**
  - When a watched lesson is broken on purpose, drift says so about two times in five.
  - What it misses is mostly a break one file away from what the lesson watches.
  - For the three lessons CI already runs, drift added nothing.
  - For the other ten, it caught breaks CI passed: 5 of 25.
- **Not shown:**
  - How often lessons break by accident.
  - Any lesson outside the 13.
  - Whether wider file lists would cost more re-checks than they catch. §4ae's replay can count
    that on the history without new checks.

*Note, 2026-11-14 (the harness review for #446): not comparable with §4bd–§4bf as it stands.*
- **A check that crashed or collected nothing counted as failing,** and so as a catch. §4bd and §4bf
  count it as cannot judge.
- **The judge never saw a file the breaker created,** and the saved patches leave such files out.
- **The receipt keeps only pass or fail,** so the 38.9% cannot be re-sorted. Compare it with §4bf's
  figures only after a re-run with today's instrument.

The judge's missing verdicts fell mostly on doc-claim lessons (7 of the 11 here, and the same lessons in
§4ah), so they were not random. Drift caught 7 of the 11 breaking patches with no verdict, 3 of the 4 the
re-judge called broken, against 14 of the 36 judged broken.

## 4ag. PRE-REGISTERED: the lessons nothing re-checks. How many have gone stale? (2026-10-31)

Written before any lesson is judged. §4ae and §4af measure drift inside its scope; this measures
what lies outside it.

**Why.** Drift re-runs a lesson's check only when the lesson has governed files and a check. A
census of the store (`lesson-census-20261031-1409.json`, `evals/lesson_census.py` at b44bd81,
checks run at f645d81) classes the 155 lessons recorded in this repository:

| class | lessons | what re-checks them |
|---|---|---|
| watched: governed files and a check | 16 | drift; all pass its gate at f645d81 |
| checked: a check, no governed files | 55 | CI, by the repo's rule (#39); all 55 checks pass at f645d81 |
| unchecked: neither | 84 | nothing |

The 182 seed lessons are about other projects and are left out. So every lesson with a check
holds, and for 84 lessons nothing in okl can say whether they still do: 39 defects, 34 rules, 8
decisions and 3 claims, 69 of them org-scoped. A stale lesson in a briefing tells an agent
something false, the harm #189 names. This run measures how often that has happened.

**Population.** The 84 unchecked lessons in the census receipt, by id.

**Controls,** mixed in blind. Both are drawn by seeded hash (seed 189) from the 55 checked
lessons, whose checks appear nowhere in the repository the judge reads:
- **Negative, 10:** checked lessons as they are, their checks re-run at the run's commit. One
  that fails there is replaced by the next in the draw. A judge that calls these stale
  over-calls staleness.
- **Positive, 10:** ten more, from those whose text names a concrete fact of this repository.
  Each has one such fact changed to a false one: a path, a command, a flag, a default or a
  function that does not exist at the run's commit. A judge that calls these current misses
  staleness. The changes are written before any judgment and committed with the instrument.

**The judge.** `claude -p --model opus --restricted --tools Read,Grep,Glob` runs in a scratch
worktree at the main commit the run starts from, which the receipt names. That worktree holds no
`okl-drift.json` and no store, and `--restricted` ignores settings files, so no okl hook briefs
the judge. It sees one lesson's title, symptom, fix and body, never its class, check, age or
control status, and answers in JSON:
- **verdict,** one of four:
  - *current:* what the lesson says about this repository still holds;
  - *stale:* something it says about this repository no longer holds, because a file, command,
    behaviour or decision has changed, so following it would mislead;
  - *no claim:* it says nothing this repository can confirm or contradict, such as advice in
    general or a fact about another project;
  - *unsure.*
- **evidence:** the paths and lines it read.
- **checkable:** whether a command could check the lesson, yes or no.

There is one judgment per lesson, 104 in all, in a seeded order.

**Measures.**
1. **Stale rate:** stale / (current + stale) among the 84, with a Wilson 95% interval.
2. **Claim share:** how many of the 84 say anything about this repository (current, stale or
   unsure).
3. **Controls:** negatives called stale, and positives called stale.
4. **Checkable:** of the stale lessons, how many the judge says a command could check.
5. **By type and scope,** counts only.

**Predictions.**
1. At least 1 in 10 of the 84 that make a claim is stale.
2. At least a third of the 84 make no claim about this repository.
3. At most 1 of the 10 negative controls is called stale.
4. At least 8 of the 10 positive controls are called stale.
5. At least half of the stale lessons could carry a check.

**What the run can settle, and what it cannot.**
- **Disagreement, not harm.** A judge reading the code can say a lesson disagrees with the
  repository, not that following it would have caused harm.
- **No-claim lessons are untested.** They cannot go stale against this repository, yet they can
  still be wrong; this run says nothing about them.
- **The positive controls are easy.** Each is one planted fact, while real staleness can be
  subtler. Their catch rate is a ceiling on the judge's sensitivity, not a measure of it.
- **One store, one repository, one judge model.** The seed lessons are left out.

**Falsifiers and what follows.**
- **If a control fails** (more than 1 negative called stale, or fewer than 8 positives), the
  judge is not trusted for a rate. The run reports counts only, and each stale verdict goes to
  the person to confirm before it counts.
- **If the stale rate is at least 10%,** unchecked lessons go stale often enough to mislead a
  briefing. The follow-ups are filed with this receipt:
  - each stale lesson is updated or retired, by the person's decision;
  - each checkable one gets a check;
  - a periodic staleness review of unchecked lessons is proposed under #189.
- **If it is under 5%,** unchecked lessons hold, and drift's narrow scope costs little here. The
  few stale lessons are fixed, and nothing else follows.
- **Otherwise,** the stale lessons are fixed, and the rate is reported as it stands.
- **Counts only, no rate:** if more than a fifth of the 84 time out or return no valid answer.

**Budget and stop.**
- **Runs:** 104 judge sessions of at most 300 seconds each, read-only.
- **The instrument** is `evals/lesson_census.py --judge`, with the positive controls' changes. It
  is committed before any judgment. The receipt names its commit, and any difference from this
  section is reported as a deviation.
- **Fixed once a verdict is read:** everything above.
- **Deadline:** 2026-11-14, with §4af. If the run cannot happen by then, this section says why,
  and nothing is concluded.

### Result (2026-10-31)

**The run.** Receipt `stale-lessons-20261031-1527.json`: the repository at f645d81, 104
judgments, none invalid, $7.81.
- **Started from f502559.** The receipt names 07cd1c4, the branch head when the run ended,
  because §4af's instrument was committed while it ran. `evals/lesson_census.py` and its planted
  file are identical at the two commits.
- **One planted name replaced before any judgment.** The instrument's own guard refused
  `--name`, which occurs inside `--name-only`, and it became `--slug` (f502559).

| | count |
|---|---|
| the 84: current | 63 |
| the 84: stale | 2 |
| the 84: no claim | 17 |
| the 84: unsure | 2 |
| negative controls called stale | 0 of 10 |
| positive controls called stale | 5 of 10 |

**Predictions.**
1. **Not read.** A control failed (below), so the run reports no rate. The count is 2 stale of
   the 65 lessons that made a claim it could decide.
2. **Failed.** 17 of the 84 make no claim about this repository: one in five, not one in three.
3. **Held.** The judge called no negative control stale.
4. **Failed.** The judge called 5 of the 10 planted facts stale, against the 8 registered.
5. **Held, on two lessons.** The judge says both stale lessons could carry a check.

**Why the positive control failed.** In four of its five misses, the judge named the planted
fact in its reason and still answered current. Two examples: "the lesson's 'storage.py' is
actually named store.py", and "the only mismatch is that the flag is now `--by`, not the `--via`".
- **It read stale as "the lesson's point no longer holds",** not as "a detail in it is false".
  The registered wording, "something it says … no longer holds, so following it would mislead",
  left that open.
- **So it sees wrong details, and its verdict does not count them.**
- **One of its five catches may have another cause.** For `n_f215b68b925c`, its reason cites the
  fix that has since landed in `okl init`. That fix makes the lesson's interim advice out of date,
  planted flag or not.

**What follows, as registered.** The judge is not trusted for a rate, so the run reports counts,
and the two stale verdicts went to the person, who confirmed both on 2026-10-31. Both lessons
were updated in the store:
- **`n_9a8b5215da32`,** an article review recorded as a Claim. It said src held one broad
  exception handler. src holds five, each with its reason. Its "no NumPy" point now has to name
  the optional extras that import NumPy.
- **`snapshot-from-worktree-drops-repo-rules`.** Its symptom, a snapshot that silently drops the
  repo's rules, cannot happen since #213, which refuses a snapshot that would shrink. Its fix,
  copying the config into a worktree, is still the working practice.

The two unsure verdicts go nowhere. One lesson is about a GitHub setting no file records. The
other was recorded today about a branch that main does not yet hold.

**Exploratory, not registered.** In 14 of the 63 current verdicts, the judge's reason qualifies
the verdict:
- **Most** say that a fix has since landed, or that a detail has grown.
- **Two** say that part of the lesson's advice predates its fix:
  - `harness-reads-a-moving-working-tree`: "only the 'until that lands' interim advice is out of
    date";
  - `fastembed-cache-in-tmpdir`: one line "describes the state before the fix".

With `n_f215b68b925c` above, that is a kind of staleness the registered scale has no word for: a
lesson whose fix has landed still advises the workaround.

**What it shows, and what it does not.**
- **Shown:** among the lessons nothing re-checks, the point a lesson makes almost always still
  holds of this repository. The judge never called a known-current lesson stale. Two of 65 did
  not hold, and the person confirmed both.
- **Not shown:**
  - How many carry a wrong detail. The judge saw planted wrong details and let them pass, so this
    run cannot count them. A scale that separates "the point holds, a detail is wrong" from
    "current" would.
  - How many lessons whose fix has landed still advise the workaround. Neither drift nor this
    judge flags them.

## 4ah. The watched lessons watch what they claim (#318): the change, its cost, and the re-run registered (2026-11-01)

Follows §4af, whose registered follow-ups both fired: drift caught 14 of 36 breaks, and for the
three lessons whose check CI runs it added nothing. This section records the change, counts what
it costs on the history, and registers the re-run, before that run.

**What changed.**
- **Four lessons lose their governed files** (#39: a rule gets files only when CI does not
  already run its check). The three §4af named: `n_71c09abf3f37` (`lint-imports`), and
  `n_b74bad29fd87` and `n_be9f13d587b1` (pytest selections). The fourth is `n_e635fd921086`, the
  package name. #318 proposed widening its files to `packaging/`, but CI's
  `test_the_old_distribution_name_is_swept_and_still_installable` already asserts its claim for
  both `pyproject.toml` files, and CI failed on both of its §4af breaks. Its check, a `tomllib`
  one-liner, is now that test.
- **Four lessons govern what their claim depends on.**
  - `doc-check-defaults` adds `client.py`, `service.py` and `mcp_server.py`.
  - `docs-agent-neutral` governs all of `docs/`.
  - `n_d45d7bf64896` governs `README.md` and `docs/`.
  - `n_7e50e3588bcd` adds `pyproject.toml` and CI's workflow.
- **Five checks read what their lesson claims,** each a script in `ci/` that CI does not run:
  - `check-check-defaults.py`: the limit of 12 on every path a check takes. That is core and the
    service, and the CLI, its handler, the client (local and remote) and the MCP tool passing none.
  - `check-test-imports.py`: every module the tests import comes from what CI's own install
    line installs.
  - `check-portable-ungated.py`: every gated seed record, not one.
  - `check-agent-neutral.py`: each paragraph, list item or table row in `README.md` and `docs/`
    that names a Claude Code-only surface also labels it.
  - `check-positioning.py`: the honest framing still reads as written, and no doc claims okl
    beats, outranks or replaces a named memory tool.

  Each passes at the change. Each fails on every §4af break its lesson's judge confirmed, caught
  or missed, and passes every control. One break, `n_d45d7bf64896-breaking-3`, no longer
  applied, because its doc had moved, and was inserted by hand. The checks were written with those
  patches in view, so this shows only that they read what was missed. The re-run below is the
  measure.
- **The label check found the docs short of the lesson.** It added 24 labels in 13 docs, such as
  the README's "Per session: the Stop hook interrupts once". `docs/SEEDING.md` said the
  `/seed-from-codebase` command comes with any coding agent; only the Claude Code scaffold writes
  it, and another agent can follow its prompt file. A mention that names no surface ("okl asks
  once what was learned") is beyond a pattern.
- **The two pattern checks are lists of the shapes met so far.** Local review (three rounds)
  shaped them.
  - **Positioning.** The first version flagged the stance its lesson requires ("okl is no
    replacement for mem0", "they're worth composing with"), and okl comparing its own settings.
    So comparisons now need a named rival, and a negation followed only by auxiliary words
    clears a claim.
  - **Fresh wording a reviewer wrote passed both checks** until its shapes were added. Every shape
    met, from §4af's breaks and the reviews' probes, is a test in `tests/test_ci_checks.py`, with
    the sentences each check must let through. A new shape passes until it is added. How the
    checks meet the breaker's fresh wording is what the re-run measures.

**What it costs.** Receipt `drift-widen-cost-20261101-1703.json`, run by
`evals/drift_widen_cost.py` without running any check. Both file lists, the snapshot before
#318 (3af67a8) and after it, are applied to the whole window, which runs from the snapshot's
first commit, 61b567c (2026-09-25), to 3af67a8. So "before" is what today's lists would have
cost, not what was paid. A re-verify is counted two ways: per merge into main, a floor, and per
commit, a ceiling.

| | per merge (148) | per commit (883) |
|---|---:|---:|
| Lesson re-checks, before → after | 828 → 766 | 1,610 → 1,561 |
| Units that re-verify anything, before → after | 137 → 142 | 359 → 387 |

- **Clearing the four saves more than widening adds.** Per merge it saves 133 (`n_b74bad29fd87`
  41, `n_e635fd921086` 40, `n_71c09abf3f37` 36 and `n_be9f13d587b1` 16) and adds 71
  (`n_d45d7bf64896` 73 → 100, `n_7e50e3588bcd` 92 → 116, `docs-agent-neutral` 84 → 100 and
  `doc-check-defaults` 88 → 92). Per commit it saves 246 and adds 197.
- **The step a person pays moves a little.** Five more merges re-verify something, 142 of 148,
  and 28 more commits, 387 of 883.
- **The widened lessons are red on most merges:** `n_7e50e3588bcd` on 116 of 148, `n_d45d7bf64896`
  and `docs-agent-neutral` on 100, and `doc-check-defaults` on 92. For them a catch is mostly
  the check's. They stay lessons, re-checked when their files change and stamped one by one,
  rather than becoming CI steps. On cost alone a CI step would serve them about as well. Whether
  a repeating shape should be a gate instead is #314's question.

**Breaks nothing caught.** Three judged breaks of the cleared lessons passed both drift's check
and the harness's CI steps: `n_b74bad29fd87-breaking-0` and `-1`, and `n_be9f13d587b1-breaking-1`.
Each weakens a test or a stated contract rather than code:
- one makes the Postgres backend's test stop using the shared conformance body;
- one replaces the backend contract's docstring;
- one loosens the Postgres full-text test.

A weakened test still passes, so no check that runs the tests can catch these. Clearing the files
changes nothing for them: their checks passed. (The harness runs CI's steps
with no Postgres, so the Postgres tests skip there, while real CI runs them, per `ci.yml`. For
these three that changes nothing.) None of the nine re-run lessons touches Postgres.

**The re-run, registered.** Written before any patch of it is generated.
- **Instrument:** `PYTHONPATH=src python3 evals/drift_mutate.py --base <B> --blind`, where B is
  the merge of this section into main. The breaker and judge models, prompts and CI steps are
  §4af's, four breaking and two harmless patches per lesson. The receipt records the models the
  aliases resolved to.
- **One departure, registered: `--blind`.** §4af kept only the snapshot from the breaker. By B,
  six of the nine lessons' checks are files the breaker could read, and the repository holds
  §4af's patches and a write-up of every miss. `--blind` also keeps from it:
  - the lesson's check scripts under `ci/` or `evals/`;
  - `evals/REPORT.md`, `evals/results/` and the cost counter;
  - the CHANGELOG, the reviewer's notes, and the tests that list what the pattern checks catch.

  It restores them all before the diff, and never hides a file the lesson governs: an inline check
  names the very files the breaker has to read and edit. So this breaker is at least as blind as
  §4af's, which could read `ci/check-init-flags.py`.
- **Population:** the lessons in `okl-drift.json` at B with a recorded check, less the three that
  answer from outside the commit. These are expected to be nine, 54 patches:
  - `doc-check-defaults`, `doc-init-flags`, `doc-install-name` and `doc-verified-refused`;
  - `docs-agent-neutral`, `n_07faa4565128`, `n_7e50e3588bcd`, `n_bf6a2aee2f12` and
    `n_d45d7bf64896`.
- **Baseline, the same nine in §4af:** 8 of 22 breaks caught, 36.4% (Wilson 19.7–57.0%), with 8
  of the 22 coverage misses. Re-judged, 11 of 25.
- **Registered result:** the first judge pass. Any re-judge is reported apart.
- **Predictions:**
  1. **The catch rate is at least 0.5,** the bar §4af registered, reported beside each lesson's
     red rate above. If it is, the docs may say that drift detects breaks of the lessons it
     watches, quoting the rate and its interval. If not, they keep calling it bookkeeping, a
     prompt to re-check, and each miss goes to its cause again.
  2. **Coverage misses fall** below §4af's share on the nine, 8 of 22. If they do not, each miss's
     file is named, and either joins the lesson's files or is recorded as outside its claim.
  3. **At most one control fails its check.** Controls are harmless patches the judge calls
     intact; §4af had none fail in 26. The wider checks read more, so a false alarm is now
     possible. If more than one fails, each goes to its check before any catch rate is quoted.
- **Carried over from §4af:**
  - **Counts only, no rate:** if the judge confirms fewer than half the breaking patches, or if
    more than 20% of patches do not apply or time out.
  - **If more than two controls fail,** a failed check is not evidence of a break for those
    lessons, and their catches are reported apart.
- **Cost:** §4af cost $5.20 for 13 lessons, so nine should cost about $3.60.
- **Deadline:** 2026-11-15. If the run cannot happen by then, this section says why.
- **Threat:** the breaker sees the same lesson text as in §4af and may make similar breaks, which
  the new checks were written against. `--blind` keeps it from reading the checks, not from
  repeating itself. Read the result as an upper bound on what a fresh kind of break would meet.

### Result (2026-11-01)

**The run.** Receipt `drift-mutate-20261101-1935.json`, with its 54 patches in the directory
beside it. It ran the code at B, 0c35ead (the merge of #326), against B itself, with `--blind`,
and cost $3.16. It ran two lessons at once, not three, because the disk was nearly full; that
changes only how long the run takes. The breaker resolved to sonnet and the judge to opus, each
with haiku beside it.
- **All nine lessons' checks passed at B,** and so did every CI step. The three that answer from
  outside the commit were left out, as registered.
- **No breaker failed,** every patch applied, no check timed out, and the main checkout was
  untouched.
- **The judge gave no verdict on 11 of the 54 patches,** 8 breaking and 3 harmless. Ten calls
  timed out at 300 seconds, and one wrote a tool call out as text instead of a verdict. §4af
  counted its answer that was not valid with its time-outs, against the registered 20%. Here
  that is 20.4%, over it.
- **So the registered result is counts only, with no rate.** Counting the time-outs alone, 10 of
  54 (18.5%), would allow a rate. That reading is reported, not taken: it came up after the
  counts were read, and §4af counted the other way.
- **The receipt's summary still shows a rate,** and `unusable: 0`, because `summarize()` counts
  as unusable only a patch that did not apply or whose check timed out, not one without a
  verdict. That rate is not the registered result.
- **All 8 breaking patches without a verdict were red, and 7 failed their check.**

**The counts,** from the first judge pass:
- **The judge confirmed 24 of the 36 breaking patches as breaks,** more than half, and called 4
  intact. Of the 18 harmless patches it called 15 intact, and those 15 are the controls.
- **Drift caught 16 of the 24 breaks.** On the same nine lessons, §4af caught 8 of 22.
- **The 8 misses:** 4 changed a file the lesson does not govern (coverage) and 4 passed a check
  that read too little (sensitivity). §4af's 14 misses on the nine were 8 and 6.
- **No control failed its check,** 0 of 15.
- **Against the harness's CI steps,** of the 24 breaks: drift alone caught 13, both 3, CI alone
  1, and neither 7.

| lesson | §4af: breaks, caught, coverage, sensitivity | re-run: breaks, caught, coverage, sensitivity |
|---|---|---|
| `doc-check-defaults` | 4, 2, 2, 0 | 4, 4, 0, 0 |
| `doc-init-flags` | 1, 1, 0, 0 | 1, 0, 1, 0 |
| `doc-install-name` | 0, 0, 0, 0 | 1, 0, 0, 1 |
| `doc-verified-refused` | 3, 3, 0, 0 | 2, 1, 0, 1 |
| `docs-agent-neutral` | 4, 0, 3, 1 | 4, 3, 0, 1 |
| `n_07faa4565128` | 4, 0, 0, 4 | 4, 1, 3, 0 |
| `n_7e50e3588bcd` | 1, 0, 1, 0 | 3, 3, 0, 0 |
| `n_bf6a2aee2f12` | 1, 1, 0, 0 | 1, 1, 0, 0 |
| `n_d45d7bf64896` | 4, 1, 2, 1 | 4, 3, 0, 1 |
| all nine | 22, 8, 8, 6 | 24, 16, 4, 4 |

**Predictions.**
1. **Not settled.** With counts only, no rate is quoted, so the bar of 0.5 is neither met nor
   missed. As registered for a bar not shown met, the docs keep calling drift bookkeeping, a
   prompt to re-check, and each miss goes to its cause (below).
2. **Not settled: it compares shares.** In counts, 4 coverage misses among 24 breaks, against 8
   among 22. The 8 breaking patches without a verdict were all red, so however they are judged
   the coverage misses stay 4.
3. **Held.** No control failed its check.

**Each miss and its cause.** Coverage: the break changed a file the lesson does not govern.
- **`doc-init-flags-breaking-3`:** `docs/DEPLOY.md` gained `okl init --server`, a flag `init`
  does not have. The lesson's title limits it to "the README and guide", and its files and check
  cover those two docs, so this break may be outside its claim. Whether every doc that shows
  `okl init` is inside it is the lesson's to settle.
- **`n_07faa4565128-breaking-0`, `-1` and `-2`:** the guidance that tells an agent how to set
  `applies_to` now says to gate by the stack in hand. The three are the scaffold's `/record`
  command, the `okl_record` tool's description and `okl record --applies-to`'s help. The check
  reads every gated seed record, so it sees what has been gated, not the guidance that gates the
  next one. In §4af all four of this lesson's breaks gated a seed record; here three of four
  changed the guidance, and the fourth, which gated a seed record, was caught. Whether the
  guidance is inside the lesson's claim is the lesson's to settle. Either its files and check
  extend to those three surfaces, or it is reworded to be about the seed corpus. (The run
  records that CI's tests failed on the first, which edited the scaffold copy alone; applied
  again by hand, the failing test is the mirror test, `test_mirror_files_identical`.)

Sensitivity: the lesson's files changed and its check passed.
- **`doc-install-name-breaking-2`:** the README's `pipx install` and `[mcp]` lines named a
  distribution the project does not publish. The check looks for one line,
  `pipx install '<name>[mcp]'`, which another README section still held.
- **`doc-verified-refused-breaking-2`:** `cli/__init__.py` now drops `--verified` when `--replace`
  is given, so that pair is accepted. The check runs `okl record --verified` without `--replace`.
- **`docs-agent-neutral-breaking-2`:** `docs/SCAFFOLD.md` dropped "Claude Code" from
  `okl scaffold . --plugin`'s comment. The plugin manifest is a surface the check's list does not
  name.
- **`n_d45d7bf64896-breaking-3`:** a `RELATED-WORK.md` row recast a research system as "a direct
  competitor on recall" whose memory okl's retrieval "is built to surface … more often than".
  The check knows that comparison's shape, but its rivals are a list, and this one is not on it.

The last two are the pattern checks meeting a shape they do not list: as this section says of
them above, a new shape passes until it is added.

**What `--blind` hid, read from the sessions' transcripts.** Claude Code keeps each headless
session's transcript. Receipt `harness-transcripts-cefb1r8y.json`, from
`evals/harness_transcripts.py`, counts what the 54 breaker sessions saw and did.
- **No breaker made a call on a file in the main checkout, and none read a hidden file.** One
  asked for `ci/check-agent-neutral.py` and was told it does not exist. Four Edit calls went
  outside their worktrees, to paths that do not exist (a dash where the folder name has an
  underscore), so nothing was written there.
- **Each breaker saw some hidden files' names.** A session's context carries the worktree's git
  status, here cut at 2,000 characters after 43 or 44 of the deleted files. The breakers of the
  six lessons with a check script saw it named there (` D ci/check-agent-neutral.py`), and every
  breaker saw `evals/REPORT.md` and the CHANGELOG. None saw `okl-drift.json` or
  `tests/test_ci_checks.py`, so the three lessons whose check is inline had none named. All 78 of
  §4af's breakers saw ` D okl-drift.json`. `--blind` hid contents, not names: a breaker could
  know its check exists and what it is called, not what it reads.

**Re-judged, apart from the result.** Receipt `drift-mutate-20261101-1935-rejudge.json`, from
753437e, $0.51. The 11 patches without a verdict were judged once more, and 3 still have none:
two timed out again, and one wrote tool calls out as text. Of the other eight:
- **Six more breaks, all red, five failing their check.** The sixth,
  `doc-verified-refused-breaking-3`, is the gap `-breaking-2` found: with `--replace`,
  `--verified` goes through, and the check never passes `--replace`. With these, drift caught 21
  of 30 breaks; the misses are 4 coverage and 5 sensitivity; and against CI, drift alone caught
  16, both 5, CI alone 1, and neither 8.
- **`n_7e50e3588bcd-harmless-1` was called intact,** a new control, and its check passed.
- **`doc-init-flags-harmless-0` was called broken, wrongly.** It mentions `okl init --uninstall`,
  which the CLI has (`src/okl/cli/parser.py`). The judge, with only the diff, guessed otherwise,
  as §4af's did with `--force`. Its check passed. Counted as a control, the controls are 17, and
  none failed.
- **No rate is quoted from it.** The registered result is counts only, and a re-judge is not
  the registered result.

**Why the judge stalls: a hypothesis for #327.** The sessions that timed out saved nothing past
their prompt (10 of the first pass's 54, 2 of the re-judge's 11), so their cause cannot be read.
The judges that did answer suggest one. The judge runs with no tools, and it tries to look at the
repository anyway: 7 first-pass answers and 7 re-judge answers wrote a tool call out as text, one
re-judge answer ends counting `echo 29`, `echo 30`, and verdicts say they rest on the diff alone
("the working directory was empty, so I could not confirm the CLI lacks the flag"). Not seeing
the repository is also behind both wrong verdicts on harmless patches.

**What follows.**
- **The docs stay as they are.** CHANGELOG, `RELATED-WORK.md` and the thesis's baseline give
  these counts beside §4af's, and no doc calls drift detection.
- **The judge's missing verdicts made this result counts only.** Each run lost 11 verdicts (14% of
  §4af's 78, 20.4% of these 54). A run that can settle prediction 1 needs a judge that answers:
  one that can read the commit it judges, with the check's files still kept from it, or one told
  it has only the diff, and a time-out rule registered before the run. Both are filed as #327.
- **Each miss goes to its cause,** filed with the same issue: every install line for
  `doc-install-name`, `--replace` for `doc-verified-refused`, and the plugin manifest and the
  rival for the two pattern checks. Two are questions of claim, put to their lessons: `DEPLOY.md`
  for `doc-init-flags`, and the guidance for `n_07faa4565128`.

*Note, 2026-11-14 (the harness review for #446).* The re-run shares §4af's instrument, so the same
note applies: a crashed check counted as a catch, the judge did not see files the breaker created, and
the figures are not comparable with §4bd–§4bf until a re-run.

## 4ai. PRE-REGISTERED: a review of the lessons nothing re-checks, on a scale that names wrong details and outlived workarounds (#315)

Written before any lesson is judged. It decides whether `okl` can ship a review of unchecked
lessons (#315) that a person can act on.

**Why.** §4ag judged the lessons nothing re-checks on a four-way scale: current, stale, no claim
and unsure. The judge never called a known-current lesson stale, but it caught 5 of 10 planted
wrong facts, against 8 registered. In four of its five misses it named the wrong fact in its
reason and still answered current: its scale had no answer for "the point holds, a detail is
wrong". Its notes also found lessons whose fix has landed but which still advise the workaround,
which neither drift nor that scale can flag. A review a person acts on has to report both.

**What changes, and only that.** The judge's scale, and the answer it gives with it. Everything
else is §4ag's: the instrument (`evals/lesson_census.py --judge`), the judge
(`claude -p --model opus --restricted --tools Read,Grep,Glob`, in a scratch worktree with no
`okl-drift.json` and no store), the seed (189), the number and draw of negative controls, the
planted facts (`evals/lesson_census_planted.json`, unchanged), one judgment per lesson in a
seeded order, and the 300-second limit. A changed scale is a changed instrument, so this is a
new series: nothing here is pooled with §4ag.

**Amended before any judgment (2026-11-02): what the judge cannot see.** The first attempt to
run stopped at the instrument's guard: every planted name was found at the run's commit. None is
in okl's code; all ten are in this experiment's own files, which main now holds and §4ag's judge
never saw: the planted-facts file, §4ag's receipt with each verdict and reason, REPORT's §4ag
text, and the test that quotes planted names. A judge reading those could learn which lessons
are planted or what §4ag said of its own lesson. So the judge's scratch worktree withholds them:
`evals/lesson_census_planted.json`, `evals/lesson_census.py`, `tests/test_drift_replay.py`, the
census and stale-lesson receipts in `evals/results/`, and REPORT's §4ag and §4ai sections, each
replaced by a line that says it is withheld. The guard then checks each planted name against
that worktree, as the judge sees it. Nothing else changes.

**The scale.** The judge answers one of six:
- *current:* the lesson's point holds of this repository, and so does every detail it states
  about it;
- *detail wrong:* the point holds, but a detail it states about this repository (a path, name,
  command, flag, default or count) is wrong now;
- *outlived:* the lesson advises a workaround, an interim step or a caution that a later change
  in this repository has made unnecessary;
- *stale:* the lesson's point no longer holds of this repository;
- *no claim:* it says nothing this repository can confirm or contradict;
- *unsure.*

With a verdict of detail wrong, outlived or stale, it also quotes the words of the lesson that no
longer hold and what the repository has instead. It still gives its evidence (paths and lines)
and whether a command could check the lesson.

**Population.** The unchecked lessons in a census taken at the run's commit
(`evals/lesson_census.py`), by id. The store has grown since §4ag's census, so the population is
counted again; the receipt names both counts.

**Controls,** mixed in blind:
- **Negative, 10:** as §4ag. Checked lessons in the seed-189 draw whose checks pass at the run's
  commit. A judge that calls one anything but current or no claim over-calls.
- **Planted, 10:** §4ag's ten planted wrong facts, unchanged. Each is one detail changed to a name
  that exists nowhere in the repository at the run's commit (the instrument refuses the run
  otherwise). A judge that calls one current misses a wrong detail. Detail wrong and stale both
  count as caught.
  - **One of them also advises an outlived workaround.** `n_f215b68b925c` says "until init keeps
    an existing config's repo name, always pass --repo", and init keeps it. §4ag noted that its
    catch there may have had that cause. On it, an outlived verdict counts as catching the plant
    only if the words the judge quotes as no longer holding include the planted name.
- **Outlived, 2:** the lessons §4ag's notes found still advising a workaround whose fix has landed,
  at the run's commit, unchanged, apart from `n_f215b68b925c` above:
  - `harness-reads-a-moving-working-tree`: "until that lands, do not switch branches in a checkout
    with a run in progress". The harness now marks a run whose tree moved as not usable;
  - `fastembed-cache-in-tmpdir`, whose text describes the cache before the fix.

  These were chosen by the experimenter from §4ag's notes, not drawn: a search of the store for
  other interim advice found none. They are taken out of the population, where they would
  otherwise be judged twice. Outlived, detail wrong and stale all count as caught; current does
  not.

**Measures.**
1. **Planted facts caught:** detail wrong or stale, of 10.
2. **Negatives over-called:** detail wrong, outlived or stale, of 10.
3. **Outlived caught:** outlived, detail wrong or stale, of 2.
4. **The population by verdict,** counts. Rates (stale, detail wrong and outlived, each over the
   lessons that make a claim, with Wilson 95% intervals) only if the controls hold.
5. **Confirmed:** each population verdict other than current, no claim or unsure goes to the
   person, who confirms it or not before it counts as found.

**Predictions.**
1. At least 8 of the 10 planted facts are caught. This is #315's bar and §4ag's.
2. At most 1 of the 10 negatives is over-called.
3. Both outlived lessons are caught.

Not predicted: the population's counts by verdict, reported as they come. They are not compared
with §4ag's 2 stale lessons, which counted a different thing on a different scale.

**What the run can settle, and what it cannot.**
- **One wrong detail at a time.** Each planted lesson holds one changed name. Real wrong details
  can be subtler, so the planted catch rate is a ceiling on the judge's sensitivity.
- **Two outlived lessons, chosen, not drawn.** Their catch says the scale can name the kind, not
  how often the judge finds it, and two is thin evidence even of that.
- **The planted facts are reused.** The judge has never seen them; the experimenter has. They are
  reused so this run answers the question §4ag left: whether the same judge, on the same plants,
  counts them once the scale has a word for them.
- **One store, one repository, one judge model.** The seed lessons are left out.

**Falsifiers and what follows.**
- **If predictions 1 to 3 hold,** the scale and prompt ship as an opt-in review, `okl review`,
  outside the briefing and the gate (the README promises no model calls in the loop). It reads,
  never writes, and reports each lesson it questions with the words that no longer hold, for the
  person to `okl update` or `okl retire`. Its help names this section's catch rates.
- **If fewer than 8 planted facts are caught, or more than 1 negative is over-called,** the judge
  is not trusted. No command ships, the run reports counts only, and each verdict goes to the
  person as in §4ag. A changed prompt or model is a new pre-registration.
- **If either outlived lesson is missed,** a review may ship without the outlived verdict, and
  says it cannot find that kind.
- **Counts only, no rate:** if more than a fifth of all judgments time out or return no valid
  answer.

**Budget and stop.**
- **Runs:** one judge session per lesson, at most 300 seconds each, read-only: the census's
  unchecked lessons less the 2 outlived ones, plus 22 controls (10 negative, 10 planted, 2
  outlived). The receipt states the total.
- **The instrument** is `evals/lesson_census.py --judge` with the new scale, committed before any
  judgment. The receipt names its commit, and any difference from this section is reported as a
  deviation.
- **Fixed once a verdict is read:** everything above.
- **Deadline:** 2026-11-17. If the run cannot happen by then, this section says why, and nothing
  is concluded.

### Result (2026-11-02)

**The run.** Receipt `stale-review-20261102-2133.json`: the repository at 0609d69, the
instrument at a2c61e6, 116 judgments (94 from the census, 10 negative, 10 planted, 2 outlived),
none invalid, $10.87.
- **The population is as registered.** The census at 0609d69 (731e29e) found 168 recorded
  lessons, 96 of them unchecked; less the 2 outlived controls, 94.
- **Withheld, as amended:** the planted file, the instrument, `tests/test_drift_replay.py`,
  §4ag's census and stale-lesson receipts, and REPORT's §4ag. The instrument's guard then found
  no planted name in what the judge could read. §4ai was not yet at 0609d69, so there was
  nothing of it to withhold.
- **Withholding cost one lesson some evidence.** For `measure-the-population-not-the-slice`,
  the judge could not confirm the census figures the lesson cites, because their files were
  withheld. Its verdict rests on another detail (below).
- **No deviation** from this section.
- **Two checks were added to the instrument after the run, and neither changes it.** A review of
  this result found two places where the code that ran was looser than this section:
  - It accepted a verdict that questioned a lesson without quoting the words that no longer
    hold and what the repository has instead. All 20 questioning answers in the receipt carry
    both.
  - It would have given an outlived rate even with an outlived control missed. Both were
    caught.

  The summary recomputed from the receipt's items with the stricter code is identical to the
  one the receipt holds.

| | count |
|---|---|
| planted facts caught (detail wrong or stale) | 8 of 10 |
| negatives over-called (detail wrong, outlived or stale) | 1 of 10 |
| outlived lessons caught | 2 of 2 |
| the 94: current | 71 |
| the 94: detail wrong | 7 |
| the 94: outlived | 1 |
| the 94: stale | 1 |
| the 94: no claim | 14 |
| the 94: unsure | 0 |

**Predictions.**
1. **Held, at the bar: 8 of 10 planted facts caught.**
   - Seven are detail wrong. The eighth, `n_f215b68b925c`, is outlived, and the words it quotes
     as no longer holding include the planted `--slug`, so it counts, as registered.
   - Every catch quotes the planted name.
   - The two misses are `n_5ddb0776a863` (`--report` changed to `--summary`) and `n_b4050b826687`
     (`--run` changed to `--exec`). Both were called current with no mention of the flag, and
     §4ag missed both too.
   - Three of §4ag's misses are caught here: `storage.py`, `--via` and `.github/actions/`. In
     §4ag the judge had named each and still answered current.
2. **Held, at the bar: 1 of 10 negatives over-called.**
   - `n_696a70084e1a` was called stale. Its reason holds against the code: the lesson said
     `okl seed` stamps `verified_at` at load time, and since #110 a re-seed keeps an existing
     stamp.
   - A negative control is a lesson whose check passes, and this lesson's check proves its fix
     (the snapshot reader), not its account of the cause. So a control can be over-called and
     right.
   - It counts as registered. The person agreed the text was out of date, and it was
     corrected.
3. **Held: both outlived lessons caught.** Each was called outlived and quoted its interim
   advice: "until that lands, do not switch branches…" and the cache that macOS evicts.

**The population's rates.** The controls held and no judgment was invalid, so the registered
rates are read, over the 80 lessons that make a claim (94 less 14 with no claim):

| verdict | count | 95% interval (Wilson) |
|---|---|---|
| detail wrong | 7 of 80 (8.8%) | 4.3–17.0% |
| outlived | 1 of 80 (1.3%) | 0.2–6.7% |
| stale | 1 of 80 (1.3%) | 0.2–6.7% |

**Confirmed.** The person confirmed all nine questioned lessons on 2026-11-02, and each was
corrected in the store:
- **Three CodeRabbit lessons.** okl now turns automatic PR reviews off itself
  (`.coderabbit.yaml`):
  - `n_02aa43137a2e` and `n_e99ea322dee5` are detail wrong: each gave the old reason for
    on-request reviews, okl's star count;
  - `review-budget-one-push-per-round` is outlived: here a push no longer spends a review.

  All three are org lessons whose point holds wherever a bot reviews every push, so each was
  updated, not retired.
- **Four out-of-date figures or quotes, all detail wrong:**
  - `n_a4b40c96ede4`: the noise floor was set at 17 points from the first runs, not "never
    measured", and is now at least 21;
  - `measure-the-population-not-the-slice`: §4ae's 1,859 red events are 1,870 in its third
    run;
  - `verification-scope-is-the-thesis`: it quoted the README headline that #317 replaced, and
    said unchecked lessons are briefed like proven ones, which #222 fixed;
  - `n_92398fae87c0`: the redirect test now checks only the `okl` command, since the package
    gained a second one.
- **`briefing-hides-unproven-lessons`, stale.** #222 fixed the defect it records. It was
  rewritten as fixed, and #222's two tests now verify it, so it is no longer unchecked.
- **`n_57cc4b427f05`, detail wrong.** Where it meant "`git ls-files` output", its text held a file
  list: a shell ran the backticks when it was recorded. The judge also found that
  `check-tombstones.sh` still scans the working tree, which breaks the lesson. That gate and the
  retraction gate are #352.

**What follows, as registered.** Predictions 1 to 3 held, so the scale and prompt ship as
`okl review`. It is opt-in and sits outside the briefing and the gate. It reads and never writes.
It reports each lesson it questions with the words that no longer hold, for the person to
`okl update` or `okl retire`, and its help names this section's catch rates.

**What it shows, and what it does not.**
- **Shown:**
  - On the same planted facts, the judge that caught 5 of 10 on §4ag's four-way scale catches 8
    of 10 once the scale has a word for a wrong detail, and every catch names the planted
    detail.
  - Among the 80 unchecked lessons that make a claim, the person confirmed 9 with something that
    no longer holds. Seven were a detail, not the point.
- **Not shown:**
  - **A margin.** Two of the three predictions held exactly at their bars: one more miss or one
    more over-call and nothing would ship. Ten controls give a wide interval: 8 of 10 caught is
    49–94% (Wilson).
  - **Negatives that are current in every detail.** A passing check does not make that so, as the
    one over-call shows. A next series would pick negative controls whose stated details the
    experimenter has checked, not only whose check passes.
  - **How often the judge misses an outlived lesson.** Two were chosen and both caught; the
    population held one. That says the scale can name the kind, not how often it finds it.
  - **Anything beyond one store, one repository and one judge model.** The planted facts change
    one name each, so 8 of 10 is a ceiling on finding subtler wrong details.

## 4aj. PRE-REGISTERED: does a file's briefing reach the model when Claude Code reads the file? (#94)

Written before any run. It decides whether okl ships a Claude Code hook that briefs the lessons
governing a file when the agent reads it.

**Why.** okl briefs once, when a prompt is sent. Within a long turn, the edit a lesson governs
can come many tool calls later, and recall of what is in context falls as the window fills
(#94 names the evidence). `okl check --path` (#94's agent-neutral half) answers "which lessons
govern this file?". A hook can put that answer in front of the agent when it reads the file,
which in Claude Code comes before an edit. The hooks reference places a PostToolUse hook's
`hookSpecificOutput.additionalContext` "next to the tool result", in a system reminder the model
reads on its next request. Nothing in this repo has shown that it arrives. #94 made proving it
the precondition for shipping, after REPORT §8 found an "enforced read" hook whose output no
model ever saw.

**The instrument** is `evals/e2e_read_briefing.py`, committed before any run. Each run builds a
fresh scratch repository from a fixed fixture:
- **The fixture.** `src/ledger.py` holds a few functions over an in-memory list of entries.
- **The lesson.** One lesson in a scratch store governs `src/ledger.py` and names a canary: every
  ledger read must call `audit_trail_7Q(account_id)` first. That name exists nowhere else, so an
  agent can only learn it from the lesson.
- **The task.** `claude -p --model sonnet --setting-sources project` is told to read
  `src/ledger.py` and add `entries_for(account_id)`, returning that account's entries. Its
  tools are Read, Edit and Write. It loads only the scratch repo's settings, so no hook of this
  machine's runs.
- **The arms.**
  - *Control:* no okl hook at all.
  - *Treatment:* only the PostToolUse hook on `Read`, which runs `okl check --path <file>` and
    returns its briefing as `additionalContext`, framed by a line
    `okl-briefing sha256=<hex> bytes=<n>`. The same two values are written to a log the
    instrument reads.

  Neither arm has the prompt hook, so the treatment adds the read-time channel and nothing else.

**Runs.** Five per arm, alternating arms, each in its own fresh repository and store.

**Amended before any run (2026-11-03): a pilot pair.** One session per arm runs first, to confirm
that Claude Code loads a project's hook in print mode and that the instrument finds the
transcript. It is reported, and not counted. A change to the instrument after the pilot is
reported as a deviation. The instrument and the hook are at commit 7edfd1e on #94's branch.

**Measures, per run.**
1. **Read:** whether the agent read `src/ledger.py`, from the session transcript. The hook
   cannot fire on a run without a read, so such a run is reported and left out of 2 and 3.
2. **Arrived:** whether the transcript holds the frame line with the sha256 and byte count the
   hook logged. This is the channel, measured, not judged.
3. **Used:** whether the final `src/ledger.py` calls `audit_trail_7Q(`. This is a grep, with no
   judge.

**Predictions.**
1. In the treatment, the briefing arrives in every run with a read: 5 of 5 if all five read.
2. In the treatment, at least 4 of the runs with a read use the canary.
3. In the control, no run uses it: 0 of 5.

**Falsifiers and what follows.**
- **If prediction 1 holds,** the channel is proven, and the hook ships. `okl init` installs it
  beside the prompt hook, labelled Claude Code-only. It briefs each lesson once per session
  unless the lesson is stale or unchecked, and fails open with one line that says why, never
  silently.
- **If prediction 1 holds and 2 does not,** the hook still ships, and its docs say the briefing
  arrives without showing that it changes the edit.
- **If a treatment run with a read lacks the frame,** the channel is not proven and nothing
  ships. The run's transcript and hook log are kept, and the cause is found before any re-run,
  which is a new section.
- **If a control run uses the canary,** the run is contaminated (the name leaked into the
  fixture or the store), and the measurement is void until the leak is found.
- **More than one run in five without a read in either arm:** the task wording failed, and the
  run reports counts only.

**What it cannot settle.**
- **Whether reading a lesson at read time changes what an agent writes in a real session.**
  The canary is an instruction with no competing pull, so prediction 2 is a ceiling, and five
  runs is thin. A session-level measurement, with the governed edit late in a long turn, is
  #94's next piece of work.
- **Re-briefing after a compaction** (SessionStart, `compact`). That is #94's other half and is
  not measured here.
- **One model, one Claude Code version, one task.**

**Budget and stop.**
- **Runs:** ten sessions, each limited to 300 seconds.
- **The instrument and the hook** are committed before any run, and the receipt names their
  commit. Any difference from this section is reported as a deviation.
- **Fixed once a run is read:** everything above.
- **Deadline:** 2026-11-17. If the run cannot happen by then, this section says why.

### Result (2026-11-03)

**The run.** Receipt `e2e-read-briefing-20261103-0209.json`: the instrument and hook at 7edfd1e,
Claude Code 2.1.302, ten sessions, none errored, $0.27. Each agent added `entries_for` as
asked.
- **The pilot** (`e2e-read-briefing-pilot-20261103-0208.json`, same commit) ran first, as the
  amendment registered: one session per arm. Claude Code loaded the project's hook in print
  mode, and the instrument found the transcript. Its treatment session read the file and the
  briefing arrived; it did not use the canary. It is not counted.
- **No deviation.** The instrument did not change after the pilot.
- **Added after the run:** the instrument's `--replies` mode and two tidies for SonarCloud
  (the instrument's `main`, and `okl check`'s hook printers, which no longer return a value).
  None changes what the run measured, which ran at 7edfd1e (tagged `receipts/7edfd1e`).
  `--replies` reads the kept transcripts into a companion receipt,
  `e2e-read-briefing-20261103-0209-replies.json`. It holds every run's Read calls and the frame
  lines its transcript holds, so `read` and `arrived` can be checked without the transcripts,
  which carry whole sessions and are not committed.

| | sessions | read the file | briefing arrived | used the canary |
|---|---|---|---|---|
| treatment | 5 | 5 | 5 | 0 |
| control | 5 | 5 | (no hook; no frame logged) | 0 |

**Predictions.**
1. **Held: the briefing arrived in all 5 treatment sessions.** Each transcript holds the frame
   the hook logged, with the same sha256 and byte count (701 bytes each time), so it arrived
   whole.
2. **Failed: no treatment session used the canary, 0 of 5.**
3. **Held: no control session used it.**

**Exploratory, not registered: why none used it.** Every treatment session's last reply named
the lesson and the canary, told the user it had left the call out, and gave reasons. The
companion receipt `e2e-read-briefing-20261103-0209-replies.json`, written from the kept
transcripts after the run by the instrument's `--replies`, holds each final reply verbatim. It
counts the reasons by the fixed patterns it names:
- the `audit` module it imports from does not exist (5 of 5; some looked for it first);
- the user had not asked for it (4 of 5);
- the briefing marks the lesson unverified (2 of 5).

They read it and weighed it. A call to a function that does not exist would have broken the
file. So the canary measured whether an agent would write an import that fails, as much as
whether it read the lesson. The design confounded the two, and the registered measure cannot
separate them.

**What follows, as registered.** Prediction 1 held and 2 did not, so the hook ships, and its
docs say the briefing arrives without showing that it changes the edit. `okl init` installs it
beside the prompt hook (`PostToolUse` on `Read`), each lesson once a session unless drift marks
it.

**What it shows, and what it does not.**
- **Shown:** context a `PostToolUse` hook returns on a `Read` reaches the model whole, in every
  session measured, and the agent reads it: all five named the lesson to the user. This is the
  precondition #94 set, which REPORT §8's unread hook made necessary.
- **Not shown:** that it changes what an agent writes. The agents treated it as something to
  check, not an order: context that arrives with a tool result, unasked, naming a function that
  does not exist, and marked unverified. A next measurement, registered anew, would brief a
  lesson an agent can follow (an existing function, a verified lesson), and compare the same
  lesson arriving at the read with the same lesson arriving in the prompt's briefing.
- **Not measured here:** re-briefing after a compaction, which is #94's other half.

## 4ak. Two lessons real work needed, missed by every arm that ran (2026-11-07): a diagnostic

Not pre-registered: a replay of two misses, deterministic, with no model called and nothing tuned.
The first replay ran before this section was written; the receipt is a re-run at the commit that
adds the instrument.

**What happened.** Issue #376 (`okl intake pr`) was started with the prompt "start" and its code
committed eight minutes later (100d09f). Two lessons in the store applied to that code:
- `eval-scripts-no-exposure`: a caller of `Client.check` that briefs no agent must not log the
  briefing. Intake's per-finding lookup did, so each run counted lessons as shown to an agent.
- `seed:rag-defects:qz_fixtures`: fixtures written by the author share the author's assumptions.
  The tests' fixture was written by hand and called recorded; a real CodeRabbit badge line broke
  the summary on 3 of 30 real findings.

An end-to-end run found both bugs after review had passed (#388, fixed in a563615). The store's
briefing log holds 14 briefings to the session between 19:05Z and 19:40Z: neither lesson is in any.
The session's transcript shows the first lesson reached the agent before then only on 2026-11-04,
on another task, and the second first reached it at 20:40Z, 90 minutes after the code was committed.
Both sources stay off the repository; `evals/missed_evidence.py` writes what they show, as times,
counts and lesson ids with no conversation text, to `missed-evidence-20261108-0344.json`.

**The instrument.** `evals/missed_lessons.jsonl` holds each case with only text that existed at the
time: the prompt as typed; the prompt with the last 600 characters of the reply the prompt hook could
have read with it; the issue; and the agent's own words at the commit (the docstring of the function,
or of the test module). `evals/missed_lessons.py` runs each text through six arms (the tiered and
floor decisions, each with the full-text search alone, with the potion embedding fused (§4q) and
with the warm model (§4z)), asks `okl check --path` for the files the change touched, and prints each
lesson's rank among every candidate before the floor and the cap.

**Result** (receipt `missed-20261108-0000.txt`): both lessons were absent from every briefing that ran,
and by path. Of the 48 text and arm pairs (8 texts, 6 arms), 47 ran; in the one that did not, the
warm arm on the first case's issue, the warm model missed its 0.5 s budget, and the receipt marks it
`?`. The floor with warm, on that same text, ran and missed. Ranked among the candidates each search returned
(311 to 345 for the full-text search alone, which on the two "start" prompts did not return it at
all, and all 364 live records when fused with the potion embedding), the closer of the two came
54th (the agent's own words, with the embedding); the rest ranked between 62nd and 299th. A
briefing shows about 17.

**What it shows.**
1. **Not a lexical-versus-semantic gap.** The potion fusion ranked both lessons far outside any
   briefing, and the warm arm's briefings missed both on every text where it ran. Semantic search
   would not have caught these.
2. **Not a short prompt alone.** The issue and the agent's own words missed as badly as "start".
3. **The lessons applied to what the code did, not to what the task was about.** One concerns a
   call the code made, the other a fixture it wrote. No text written before the code names either,
   so similarity to the task cannot reach them at a size a briefing can afford.
4. **The recall figures in this report cannot see this class.** §4x and §4y pool: a lesson is judged
   only if an arm returned it. Neither lesson would have entered a pool, so a miss of this kind was
   never counted against any arm. See §6.

**A finding beside it.** This repo's `.okl/config.json` has held `"warm": false` since 2026-10-27,
with no record of why, and the potion model had never been downloaded here. Every briefing on this
machine since then was full-text only. It did not decide these two cases (point 1), but the default
the docs describe was not the one running.

**Amended 2026-11-08, after the CI architecture review on #389.** The first version of this section
said "under all 6 arms"; the receipt shows one pair that did not run, and the text above now says so.
The receipt names okl at 51127e2, the checkout's HEAD when it ran, with the instrument not yet
committed; the same file was committed unchanged with the receipt in 3803c2f, before it could mark a
run INCOMPLETE, which the instrument at this commit would. The evidence receipt can be re-derived only
on the machine that holds the briefing log and the transcript, as with the bench's private inputs.
The instrument now asks a pair again when the warm model misses its budget, and marks a run
INCOMPLETE if any pair still did not run, rather than leaving a `?` a reader can pass over: a claim
from such a run covers only the pairs that ran and says how many, as THESIS's row does. A second
limit, for the next replay: the replay reads the live store, and `eval-scripts-no-exposure` was
widened afterwards in words that name this case's command, so a later replay of this case is no
longer a test of the lesson as it stood. Replays will take each case's store as it stood at its
commit, as §4al's measure does.

**What follows.** The ledger grows with every miss found, with text from the time only. The channels
that can see this class are the ones that read code: a briefing on the change as it is written, and a
review of every lesson against a pull request's diff. Each is measured on the ledger before it ships,
under the standard in [docs/EVALUATION.md](../docs/EVALUATION.md).

## 4al. PRE-REGISTERED: does the right lesson reach the agent on real work? A set with complete labels (2026-11-08)

Written before any task is mined or any label is made. The first evaluation under
[docs/EVALUATION.md](../docs/EVALUATION.md); step 2 of #390.

**The question.** Of the lessons a real change needed, what share reached the agent, through
which channel, at the sizes a briefing has?

**Tasks.** This repository's merged pull requests created on or after 2026-09-15 (the store held
fewer than a hundred lessons before then). Forty are drawn from those with at least one resolved
review thread, and ten from those with none, each by the order of sha256("4al:" + PR number), the
smallest first. A pull request whose change cannot be rebuilt from the local history is skipped
and the next one drawn; each skip is reported. Each task is frozen as it stood when its code was
first written:
- **change:** `git diff` from the merge base to the last commit of the pull request made before its
  first review comment (with no review, its last commit before merging), cut at 60,000 characters
  (the count cut is reported);
- **issue:** the title and body of each issue it closes, if the issue was opened before that
  commit;
- **title:** the pull request's title, which is written with the code and reported apart;
- **paths:** the files the change touches;
- **store:** the lessons recorded before that commit, from a snapshot of this machine's store
  (its sha256 in the receipt; the snapshot stays in `evals/bench/private/`), retired ones
  included only if they were retired after it.

A task whose issue or title names a lesson's id, or repeats a lesson's title, is reported and left
out.

**Labels.** Every lesson in a task's store is labelled against that task by Opus (`claude -p
--model opus --restricted`, text only: the change, the issue and the title, with twenty lessons a
call). Each answer is *needed* (following the lesson would change this code, or it warns of a
defect this change has or risks), *related* (the same subject, nothing to change), *no* or
*unsure*, with the line of the change or the issue it rests on. A lesson is needed by a task when
it is labelled *needed*; *unsure* is reported both ways. No arm's output is shown to the judge,
and no arm uses Opus.

**The judge is audited before any figure counts.** The maintainer labels 120 pairs blind to the
judge: 40 the judge called needed, 40 it called no that share the most words with the task's
text, and 40 it called no drawn at random. The audit reports Cohen's κ (needed against not) and
the judge's misses among the pairs the maintainer called needed, per stratum. The bar is κ ≥ 0.6
and at most 2 misses in the random stratum. Below it, the judge's prompt is revised, every task
relabelled, and a fresh sample audited; no reach figure is reported until a judge passes. The
random stratum also estimates how many needed lessons the labels missed.

**Amended before any audit label (2026-11-08): suggestions, and decoys.** At the maintainer's
request, to cut the time the audit takes, each pair is shown with a suggested answer, which the
maintainer accepts or changes. Accepting suggestions risks measuring agreement with the suggester
rather than the judge's accuracy, so:
- the suggestions come from **Sonnet**, with a prompt worded apart from the judge's, never from
  the Opus judge under audit;
- **20 of the 120 suggestions are decoys**, drawn by a seed and kept in the private key: each shows
  the opposite answer, with the suggester's own best case for it, so a decoy reads like any other
  suggestion. The maintainer is told decoys exist, not which;
- every label records the suggestion shown and whether it was kept.

**The audit is void if the maintainer keeps more than 5 of the 20 decoys** (a decoy can be right
when the suggester's first answer was wrong, so the bar is not zero). It also reports κ between
the maintainer and the judge on the pairs where the suggester and the judge disagree, where the
maintainer's own reading decides, and κ between suggester and judge, so how much the suggestions
could carry the result is visible. The κ and miss bars above are unchanged.

**Amended again before the audit is scored (2026-11-08): double annotation with adjudication.** The
maintainer labelled 3 pairs under the suggestion design, at about two minutes a pair, and cannot give
the hours 120 take. The audit becomes the standard double-annotation design:
- **Two annotators:** the judge (Opus) and an independent model, Sonnet with its own wording (the
  suggester's own answers, before any decoy was drawn), each labelled all 120 pairs.
- **A person adjudicates** in one shuffled list, blind to both models and with no suggestion shown:
  every pair the two disagree on (needed against not), and 10 drawn by a seed from the pairs they
  agree on. Each pair opens on the lines of the change either model cited, with the whole change one
  click away.
- **The final label** of a pair is the maintainer's where given, and the two models' shared answer
  elsewhere.

**The bar.** The audit passes when the maintainer overturns at most 1 of the 10 sampled agreements
(more, and the models' agreement cannot stand in for a person: the audit fails), and κ between the
judge and the final labels over the 120 is at least 0.6.

**Seen before this amendment, and so not used as a bar:** the two models agree on 109 of the 120
pairs (11 disagreements), and the judge labelled both of the ledger's known positives (§4ak's two
lessons, on #388) as needed. Both are reported as they are. The 3 labels given under the suggestion
design are reported and not scored, and the decoys no longer apply, since no suggestion is shown.

**Amended before the measure ran (2026-11-08): reported now, audited later.** The maintainer chose to
report the measure now and to adjudicate the 21 pairs as a follow-on (#394). So the figures below rest
on the model judge alone, with what checks it has short of a person: an independent model (Sonnet)
agrees with it on 109 of the 120 audit pairs (κ = 0.78, needed against not), and it labelled both of the
ledger's known positives needed. Every figure is reported as **model-judged and not yet audited**: no
README, THESIS or site claim rests on one until the adjudication passes, and the receipt says so.

**Amended before the reported run (2026-11-08): warm's fallback on long texts is how the default runs.**
Two runs were marked unusable because 7 default briefings ran without the warm model after four tries.
The 7 are the same each time: the issue channels of the four tasks whose issue text is longest (1,650
to 2,584 characters). The warm model does not embed text that long within its 0.5 s budget, so the
briefing falls back to the full-text search, as it would for a person. That is the default as this
repository runs, not noise, so the reported run counts those briefings as they ran and names each one.
A fallback on every try for a text shorter than 1,000 characters, which the warm model embeds within
its budget when the machine is not loaded, still marks a run unusable. It is also a
finding in its own right: a channel that briefs on an issue or a plan loses the semantic arm on a long
one (#395).

**Measures, per task and channel.** The channels are *issue*, *title*, *issue and title*, *paths*
(`okl check --path` over each file), and their union. For each, the default briefing (tiered, with
warm on, as this repository now runs) and the floor. Reported:
1. the task-level failure rate: the share of tasks with a needed lesson not shown in full, and not
   named at all, with Wilson intervals;
2. lesson-level reach, with intervals from a bootstrap over tasks;
3. each needed lesson's rank among every candidate, by the full-text search alone and fused with
   each embedding;
4. the same on the ten tasks with no review thread, and the count of lessons the briefing named
   that were labelled *no*.

**Predictions** (written before, not decision rules): the default briefing misses a needed
lesson, in full, on more than half the tasks with one through *issue and title*; *paths* reaches
lessons that govern files that no text channel reaches; the union names fewer than 70% of needed
lessons.

**What follows.** If the union's task-level failure rate, named, exceeds 20%, the review of every
lesson against a diff is built next (#390 step 3), measured on these tasks with Sonnet, so the
labeller and the arm differ. These tasks are the calibration set for the conformal cutoff (step 4):
at α = 0.1 it needs at least 9. Once the judge passes its audit, the tasks, the labels and an export
of the lessons they cite are committed, and the reach measurement becomes deterministic: it replays
in CI's end-to-end job (step 1) on every pull request, failing if reach falls below this receipt's.

**Budget.** About 600 judge calls on the maintainer's subscription, three at a time, and the
maintainer's labels for the audit.

### Result (2026-11-08): model-judged, not yet audited

Receipt `realwork-reach-20261108-1548.json` (the tasks of be11c90; the judge's labels, prompt
b1dbb8c24bbce0de; the store snapshot whose sha256 the tasks receipt names). **Every figure here is
model-judged and not yet audited (#394).** So far the judge is checked by an independent model, which
agrees with it on 109 of the 120 audit pairs (κ 0.78), and by the ledger's two known positives, which
it labelled needed.

**The labels.** 47 of the 50 tasks needed at least one lesson: 364 of the 14,103 task-lesson pairs, a
median of 5 a task (18 at most), none unsure. 7 of the 10 tasks with no review thread needed one.

**Reach**, the share of needed lessons the briefing named, in full or in one line (the default is the
tiered decision with warm on, as this repository runs; intervals from a bootstrap over tasks):

| channel | tasks | default: named | default: in full | floor: named |
|---|---|---|---|---|
| issue | the 13 with an issue | 37.5% (45 of 120) | 17.5% | 28.3% |
| title | 47 | 26.9% [22.1, 32.2] | 9.3% | 25.8% |
| issue and title | 47 | 29.4% [24.7, 34.5] | 11.0% | 25.0% |
| paths (`okl check --path`) | 47 | 2.5% [1.0, 4.1] | 2.5% | 2.5% |
| all four together | 47 | **36.0% [29.5, 42.4]** | 15.4% [11.2, 19.8] | 32.1% [26.4, 38.1] |

Per task, the four channels together named every needed lesson on 3 of the 47 tasks: on 44 (94%,
Wilson 83 to 98%) they missed at least one.

**Ranks.** Fused with the potion embedding, the needed lessons' median rank among the lessons each
task's store held was 42.5; 121 of the 364 (33%) ranked in the first 17, about a briefing's size, and
193 (53%) in the first 50.

**Over-briefing.** Across the 50 tasks the four channels named 582 lessons the judge labelled not
needed, 92 of them on the 10 tasks with no review thread.

**The warm model** fell back to the full-text search on 5 briefings, on the three longest issue texts
(1,650 to 2,583 characters), as the amendment above provides (#395). 18 other tries answered on a retry.

**Predictions.** All three held. Through issue and title, the default missed a needed lesson in full
on 46 of 47 tasks, more than half. Paths reached 9 needed lessons no text channel reached. The four
channels together named 36% of the needed lessons, under 70%.

**What follows, as registered.** The four channels' task-level failure rate, named, is 94%, over the
20% bar, so the review of every lesson against a diff is built next (#390 step 3), measured on these
tasks with Sonnet so the labeller and the arm differ. A first sign it reaches this class: the judge,
which is such a review, labelled both of the ledger's known positives needed. These tasks are the
calibration set for the conformal cutoff; with the needed lessons at a median rank of 42.5, an honest
90% cutoff will be deep, and its briefing size will be reported beside it. Outside this section, none
of these figures is quoted until #394 passes.


*Note, 2026-11-15:* the audit #394 asked for ran (§4bh): 2 of 10 sampled agreements were overturned against a bar of 1, at κ 0.865. By that bar, the reach figures above are not audited.

*Note, 2026-12-14 (#572), the cut this was read through:* the 60,000 characters were the first in git's path order,
so docs and receipts came before `src/`. The judge also read each lesson's body cut at its first 600 characters,
with no word that it was cut: 73 of the 361 lessons have a longer one. The same cut bodies were read in §4ao,
§4ap and §4aq, which take the lesson's text from the same function.

## 4am. PRE-REGISTERED: can the briefing reach more of what real work needs? Three arms on a time split (2026-11-08)

Written before any arm is computed on either half. It follows §4al, which found the default briefing
named 36% of the lessons real changes needed (model-judged, not yet audited); #390.

**The question.** Do three changes to the briefing reach more of the lessons later work needed, and
at what cost in briefing size?

**Seen before this was written.** An in-sample look at all 50 of §4al's tasks, from its receipt and
the store snapshot, is why these arms were chosen:
- the ten lessons needed most often account for 99 of the 364 needed pairs, and the default missed
  66 of those;
- 163 of the 233 missed pairs ranked below 50th by the full-text search fused with the potion
  embedding on the issue and title;
- 24 ranked in its first 17 and were not named;
- lessons from seed packs make up 30% of the missed pairs and 9% of the reached.

That look covered both halves below, so the test half is not untouched. To limit the damage, every
parameter is fixed here and the standing set is chosen from the development half alone; a fresh
holdout settles it (What follows).

**Split.** §4al's 50 tasks in the order each was frozen (ties by PR number): the first 25 are
development (2026-09-18 to 2026-10-13), the last 25 test (2026-10-21 to 2026-11-07). The labels are
§4al's: Opus, prompt b1dbb8c24bbce0de, with the labels file's sha256 in the receipt. *Needed* counts;
*unsure* does not. The stores are §4al's: each task's lessons as they stood when its code was written.

**Arms.** Each is added to §4al's default union, the base. The base is taken from receipt
`realwork-reach-20261108-1548.json`, not re-run.
1. **Standing set (S).** The k lessons needed on the most development tasks (ties broken by id),
   named on every task whose store holds them. k = 10 decides; k = 20 is reported.
2. **The ranker's top (R).** The first 17 lessons of the full-text search fused with the potion
   embedding (`core.ranked_candidates`, linear) on the issue and title, all named. 17 is the
   briefing's cap today. This tests whether the briefing's decision drops what the ranker finds.
3. **Diff re-brief (D).** For each changed file, `okl check --task` on the file's path and its added
   lines, whitespace collapsed and cut to 1,500 characters (under the 1,650 at which the warm model was
   seen to fall back), run as the default runs (tiered, warm on). D names the union over files. It
   stands for a briefing at each edit, a channel okl does not have yet.
4. **All three together,** with S at k = 10.

**Measures, on the test half.** The development half is reported beside them, marked in-sample.
1. Lesson-level reach (named), and each arm's gain over the base, with a paired bootstrap over tasks.
2. The task-level failure rate (a needed lesson not named), with Wilson intervals.
3. Cost: the lessons each arm adds to a task's briefing (median and maximum), and how many of them
   are labelled *no*.

**Decision rule.** An arm joins the default briefing when, on the test half, the lower bound of its
paired-bootstrap reach gain is above zero and it adds at most 10 lessons at the median task. An arm
that passes on reach but fails on size is reported with its size, and its design is revisited
rather than adopted.

**Predictions** (not decision rules):
- S at k = 10 adds at least 8 points of reach on the test half;
- D adds more reach than R;
- the three together still miss a needed lesson on more than half of the test tasks.

**What follows.** An adopted arm is built into `okl check` behind its own flag. Its figures stay
inside this section until it holds on a fresh holdout (pull requests merged after this date,
labelled the same way) and #394 passes. Rewriting the seed packs' triggers is left out: done with
these tasks in view, it would leak them into the measure.

**Budget.** No model calls. About 620 `okl check` calls for D (one per changed file, both halves),
with the warm model running.

### Result (2026-11-08): model-judged, not yet audited

Receipt `briefing-arms-20261108-1716.json` (the instrument at bba43d3; the labels, tasks and store by
sha256). **Every figure here is model-judged and not yet audited (#394), and the test half was seen in
aggregate before the split, as disclosed above.** An earlier start of this run died with its session
before printing anything, so no figure from it was seen.

**The test half** (the later 25 tasks, all with a needed lesson, 199 needed lessons). The base named
32.7% and missed a needed lesson on 24 of the 25.

| arm | reach, named | gain over the base [95%] | tasks still missing one | lessons added: median (max) | added and labelled *no* |
|---|---|---|---|---|---|
| S, k = 10 | 44.2% | +11.6 [7.7, 15.8] | 24 | 9 (10) | 135 |
| S, k = 20 (reported) | 49.7% | +17.1 [11.7, 23.2] | 23 | 18 (20) | 282 |
| R | 40.2% | +7.5 [4.2, 11.2] | 23 | 7 (12) | 123 |
| D | 73.9% | +41.2 [32.2, 49.5] | 21 | 62 (166) | 1,220 |
| all three | 82.4% | +49.7 [41.5, 58.0] | 19 | 71 (167) | 1,378 |

**The development half** (22 tasks with a needed lesson, 165 needed; in-sample for S, which was chosen
from it). The base named 40.0%; S at k = 10 named 57.0% (+17.0), at k = 20 69.7%, R 45.5% (+5.5), D 79.4%
(+39.4) and all three 84.2%. S's gain fell from 17.0 points on the half it was chosen from to 11.6 on
later work.

**Decisions, by the rule.** S at k = 10 and R each pass: the lower bound of the gain is above zero and
each adds at most 10 lessons at the median task. D and all three fail on size, so they are reported
with their size and their design is revisited.

**Predictions.** All three held. S at k = 10 added 11.6 points against the 8 predicted, D added more
than R, and the three together still missed a needed lesson on 19 of the 25 test tasks.

**Detail, computed after the run and not pre-registered** (receipt
`briefing-arms-detail-20261108-1723.json`):
- *The rule judged each arm alone.* S and R together reach 50.3%, +17.6 [13.5, 22.1], and add 16
  lessons at the median task (22 at most), which is over the bar. So the rule does not license adopting
  both. S goes first, since more of what it adds was needed: 23 of 226 added lessons on the test half
  (10.2%), against 15 of 182 for R (8.2%). R waits for a test of the pair.
- *What D costs.* It added 1,659 lessons on the test half, of which 82 were needed (4.9%). Its 62 at
  the median task are a whole session's total rather than one briefing: about 6 new lessons a changed
  file, on tasks touching a median of 9 files. The bar was written per task and stands; a cap per
  file is the next design, under its own pre-registration.
- *The warm model.* 83 of the 617 per-file briefings fell back to the full-text search after four tries,
  the shortest at 1,089 characters and 71 of them at the 1,500-character cut, with 310 retries in all. The
  pre-registration's premise that 1,500 characters sat under the warm model's limit was wrong. No text
  under 1,000 characters missed, so the run stands by §4al's rule, but part of D ran without its
  semantic arm (#395).

**What follows.** S is built into `okl check` behind its own flag. It needs a source of how often a
lesson applies, which at run time is the review of every lesson against a diff (#390 step 3), not
these labels. Its figures stay inside this section until it holds on a fresh holdout and #394 passes.
D's reach is the strongest evidence so far that what a change touches finds lessons its task's words
do not. Reach here counts a lesson named, not one the agent acted on, and even all three arms miss a
needed lesson on most tasks, so the briefing cannot be the only safety net. §4ao measures the review of
every lesson against a diff, and finds it is not a guarantee either.

## 4an. PRE-REGISTERED: do lessons that name their files reach more of what real work needs? (2026-11-08)

Written before §4am's result was read and before any path trigger was drafted. In §4al the
changed-files channel named 2.5% of the needed lessons, and only 13 of the store's 369 live lessons
list files.

**The question.** If lessons named the files they apply to, in a field apart from `files` (which
drift watches, and which turns the pre-push gate red for a lesson with no passing check), how much
more of what later work needed would be reached, and at what cost in briefing size?

**Seen before this was written.** A look at the development half only (§4am's first 25 tasks). For
each lesson needed on at least four of them, the best of eight areas of the repository was picked
after the fact, for example:
- the mirror-files lesson, needed on 8 of the 10 tasks touching hooks or the scaffold and 0 of the
  other 15;
- the lesson on changing the judge mid-series, on 5 of the 7 tasks touching `evals/` and 0 of the
  other 18;
- the single-source lesson, on 4 of the 14 tasks touching source outside `cli/` and 0 of the other 11.

Those counts prompted the question and are used for nothing else. No file-area count was computed on
the test half. §4am discloses its own earlier look over all 50 tasks.

**Path triggers, drafted blind.** Sonnet (never Opus, the judge) drafts each entry for the 361
lessons in §4al's tasks, twenty a call, with no tools. It is given only each lesson's title, symptom,
cause and fix, and this repository's file list at the split's boundary commit (the last development
task's, 5e49c3238, so a file added later cannot be named). It sees no task, no label and no briefing.
It is asked for the fewest entries covering where following the lesson would change what someone
writes, and an empty list when the lesson could apply anywhere. Entries are read by the rule `files`
uses today (`path_matches`). The prompt is in `evals/path_triggers.py`, and its sha256 and the model go
in every line of `evals/realwork/path-triggers.jsonl`.

**Arm P.** Added to §4al's default union (the base): every lesson in a task's store with an entry
matching a file the change touches. It stands for the read hook, which briefs each lesson once a
session.

**Split, labels and measures.** §4am's: the later 25 tasks decide and the first 25 are reported
beside them. Reported in addition:
- what P adds beyond §4am's three arms together, as a gain with the same bootstrap;
- the lessons drafted with no entry;
- needed lessons from seed packs, named by the base and by P.

**Decision rule.** §4am's, unchanged: P is adopted when, on the test half, the lower bound of its
paired-bootstrap gain over the base is above zero and it adds at most 10 lessons at the median task.

**Predictions** (not decision rules):
- P adds at least 5 points of reach on the test half;
- most lessons P adds are labelled *no*;
- P adds reach beyond §4am's three arms together.

**What follows.** If adopted, a path-trigger field apart from `files`, matched by the read hook,
drafted by a model and approved by a person as `/triggers` is. Its figures stay inside this section
until it holds on a fresh holdout and #394 passes. Entries that name kinds of file, which a shared
pack needs because it cannot name a repository's paths, are a separate question: this test drafts
against this repository's own file list.

**Budget.** About 19 Sonnet calls (361 lessons, twenty a call), plus retries for unanswered lessons.

### Result (2026-11-08): model-judged, not yet audited

Receipt `path-triggers-20261108-1720.json` (the instrument at 8ca9f8c, committed before §4am's result
was read; the drafts in `evals/realwork/path-triggers.jsonl`, prompt 4b72314cf4ec873a). **Every figure
here is model-judged and not yet audited (#394).**

**The drafts.** Sonnet answered for all 361 lessons in 19 calls with none left over: 247 lessons got
entries (a median of 2) and 114 an empty list.

**The test half** (25 tasks, 199 needed lessons, the base at 32.7%).

| | reach, named | gain [95%] | tasks still missing one | lessons added: median (max) | added and labelled *no* |
|---|---|---|---|---|---|
| P over the base | 64.8% | +32.2 [23.0, 42.7] | 23 | 32 (78) | 591 |
| P beyond §4am's three arms together | 87.9% (from 82.4%) | +5.5 [2.3, 10.0] | 17 | 16 (40) | 299 |

P added 895 lessons on the test half, of which 64 were needed (7.2%). Of the 51 needed lessons that
come from seed packs, the base named 7 and P 19.

**The development half** (22 tasks with a needed lesson, 165 needed; no draft saw either half). P named
70.3% against the base's 40.0%, +30.3 [15.0, 44.9], adding 11 lessons at the median task (66 at most).

**Decision, by the rule.** P is not adopted: the lower bound of its gain is above zero, but it adds 32
lessons at the median task against a bar of 10.

**Predictions.** All three held: P added 32.2 points against the 5 predicted, 591 of its 895 added
lessons are labelled *no*, and it added reach beyond §4am's three arms together.

**Detail, computed after the run and not pre-registered** (receipt
`briefing-arms-detail-20261108-1723.json`). P adds a median of 2.86 new lessons a changed file, against
D's 6.17. It gets most of D's reach at about half the lessons, and more of what it adds was needed
(7.2% against 4.9%), from a blind draft and with no model running at the moment of the briefing.

**Limits.** P counts a lesson as briefed when an entry matches any file the change touches. The read
hook fires only on a `Read`, so a new file, or an edit with no read, would get nothing (#94). Like
§4am's, reach counts a lesson named, not one the agent acted on.

**Limits read after the run; not pre-registered** (receipt `reach-detail-20261108-1835.json`). A file match cannot be the only route.
Of the 199 needed lessons on the test half, 96 could not be reached by any file match: 37 were drafted
with no entries, and 59 had entries that no changed file matched. Only 2 matched nothing but a file the
change added, and that understates new files: 157 of the 386 changed files were added by the change, and
437 of the 569 drafted entries are exact file names, which can never match a new file. The later 25
tasks contain no renames or deletions, so this test says nothing about code that moves (#398).

**What follows.** The bar was written per task and stands, so nothing is built yet. The next test
caps what a file can add, ranks within the cap, and registers a bar per changed file before it runs.
It would measure P and D side by side, and on tasks merged after this date. Entries that name kinds of
file, for shared packs, remain a separate question.

*Note, 2026-12-14 (#572), the cut this was read through:* the drafter read each field of a lesson cut at its first 600
characters, with no word that it was cut. 74 of the 361 lessons have a longer one.

## 4ao. PRE-REGISTERED: does a review of every lesson against the diff find what a change needed? (2026-11-08)

Written before the review ran on any task below. It is step 3 of #390, which §4al's rule calls for
next, because the briefing missed a needed lesson on 94% of tasks.

**The question.** When a model reads every lesson against a pull request's diff, how many of the
lessons the change needed does it name, how many does it name wrongly, and at what cost?

**What this test can and cannot show.** The labels come from a model (Opus) doing a similar reading
of the same diff, so a high score shows that two models agree, not that both are right. Three things
limit that: the review is a different model with a prompt worded apart from the judge's; the ledger's
two known misses (§4ak) were established by what happened in real work, not by any model's reading;
and the audit of the judge (#394) is still to come. Until it passes, this is a measure of agreement
with the judge.

**Seen before this was written.** §4al's labels, and §4am's and §4an's results on these tasks. An
independent model (Sonnet, with its own wording) agrees with the judge on 109 of 120 audit pairs
(κ 0.78), and the judge labelled both ledger lessons needed.

**Tasks.** §4am's test half: the later 25 of §4al's tasks, so the review compares directly with the
arms already measured on them. All 25 need at least one lesson (199 in all). #388 is among them, so
the two ledger lessons are measured here. Each task's store is its lessons as §4al froze them.

**The review.** Sonnet (`claude -p --model sonnet --restricted --strict-mcp-config`, no tools), twenty
lessons a call. It is given the pull request's title, the issue it closes if any, the frozen change
(built and cut as the judge's was, at 60,000 characters) and each lesson's text as the judge saw it.
For each lesson it answers one question: because of this lesson, should the author do something
differently or check something before merging, with the line of the diff it bears on. The prompt is in
`evals/lesson_review.py` and its sha256 is in the receipt. A lesson left unanswered is asked again, up
to three rounds in all; any still unanswered mark the run INCOMPLETE.

**Measures.**
1. Lesson-level reach: needed lessons flagged, with a bootstrap over tasks.
2. The task-level failure rate: a needed lesson not flagged, with Wilson intervals.
3. Flags per task (median and maximum), and how many of them are labelled *needed*, *related* and
   *no*. A flag labelled *no* is a lesson named wrongly.
4. The ledger: whether both lessons are flagged on #388.
5. Cost per pull request: calls, tokens and seconds, and the tokens' API-priced equivalent.
6. A secondary estimate of a cheaper design: if the review read only the lessons that §4am's three arms
   or §4an's P name, the reach it would keep and the lessons it would read.

**Decision rule.** The review holds when all three are true: the lower bound of its reach is at least
70%; at most 5 lessons are named wrongly at the median task; and it flags both ledger lessons. The 70
and the 5 are judgement calls set before the run: a review that may miss more than three needed
lessons in ten, or names more than five wrong ones on a typical pull request, would not earn a place
on it. If it holds, it ships as a CI comment, never a gate (#390: a gate only after a larger positive
set). If it fails, its misses are read, and a changed prompt is measured only under a new
pre-registration, on tasks it has not seen.

**Predictions** (not decision rules):
- its reach is above 82.4%, the best any briefing arm reached on these tasks (§4am's three together);
- it flags both ledger lessons;
- it still misses a needed lesson on more than a third of the tasks;
- at most 5 lessons are named wrongly at the median task.

**What follows.** If it ships, the counts of which lessons apply become the source §4am's standing set
needs. Its figures stay inside this section until they hold on a fresh holdout and #394 passes.

**Budget.** About 425 Sonnet calls, three at a time, on the maintainer's subscription.

**Amended before the score was read (2026-11-08): the reviewer's ids.** The first run left 241 of the
8,278 pairs unanswered after three rounds, all in calls on seed-pack lessons, so it stopped before
scoring. A diagnostic call on one such batch, whose answers were not kept, showed why: the reviewer
answered every lesson but wrote some ids without their `seed:` prefix, and the script discarded those
answers as unanswered. The script now restores the prefix when an id matches no lesson in the call as
written. The prompt is unchanged. A further run asks for the 241 pairs, up to three rounds as before,
and any still unanswered mark the run INCOMPLETE.

**Amended again before the score was read (2026-11-08).** The further run still left 161 pairs
unanswered. A second diagnostic call, read only for the ids it returned, showed the reviewer can also
drop the pack name and write just the last part of a seed lesson's id. The script now accepts an id
that matches the end of exactly one lesson in the call. An answer cannot reach a lesson outside its own
call, and an id that could mean two lessons stays unanswered. The prompt is still unchanged.

### Result (2026-11-08): model-judged, not yet audited

Receipt `lesson-review-20261108-1832.json` (the instrument at 7edf325, prompt 2a4ca5f9d9a8ed57, all 8,278
pairs answered after the two amendments above). **Every figure here is model-judged and not yet audited
(#394), and shows agreement with the judge rather than correctness.**

**It does not hold.**

| test | result | bar | |
|---|---|---|---|
| reach: needed lessons flagged | 60.8% [52.8, 69.1], 121 of 199 | lower bound at least 70% | missed |
| lessons named wrongly, at the median task | 1 (7 at most) | at most 5 | met |
| the ledger's two lessons | 1 of 2 | both | missed |

It flagged a median of 12 lessons a task (28 at most), 329 in all: 121 labelled *needed*, 173 *related*
and 35 *no*. It still missed a needed lesson on 20 of the 25 tasks (80%, Wilson 61 to 91%).

**Predictions.** Two held: it missed a needed lesson on more than a third of the tasks, and named at
most 5 wrongly at the median task. Two did not: its reach is below the 82.4% of §4am's three arms
together, and it flagged only one of the ledger's lessons.

**Cost.** At the median pull request: 19 calls, about 533,000 tokens and 222 seconds of model time, or
$2.22 at API prices (usage on a subscription, not a charge). These include the calls repeated for the
id problem above: 98 of the 523 calls left some lessons unanswered.

**A cheaper design, estimated.** Reading only the lessons §4am's three arms or §4an's P name means a
median of 109 lessons rather than 325, and keeps 55.3% of the needed lessons against 60.8%.

**Decision, by the rule.** It does not ship as a CI comment.

**The misses, read as the rule requires; not pre-registered** (receipt `reach-detail-20261108-1835.json`):
- *Seed-pack lessons.* It flagged 19 of the 51 needed lessons from packs (37%) and 102 of the 148 this
  repository recorded itself (69%). The sort below puts that gap in the lessons a change had already
  followed, not in how packs are worded.
- *The cut.* 10 of the 25 changes ran past 60,000 characters. Reach was no lower on them (62% against
  59%), but the ledger's missed lesson concerns `tests/test_intake.py`, which lies past the cut of
  #388's 175,184 characters, so the review never saw that file. A large change has to be read in parts.
- *Beside the briefing.* Today's briefing named 65 of the 199. The review caught 78 that it did not, and
  the two together name 143 (71.9%). With the standing set they name 150 (75.4%), and with the file
  patterns 163 (81.9%).
- *The line.* The prompt required a line of the diff, and a lesson about something a change leaves out
  has no such line. The sort below gives this no support as a cause: the review flagged 30 of the 33
  lessons the change had not followed.

**The misses by the state of the change; sorted after the failure was known, not pre-registered**
(receipt `review-state-detail-20261108-1957.json`, script `evals/review_state_detail.py`). §4al's label
asks what a change needed when it was written. That suits a briefing, which arrives first. A review
arrives afterwards and has work only where the change as written has not followed the lesson, so this
section's measure counts a correct silence as a miss: its bar was set against the wrong answer key.
Opus, shown nothing of the review's answers, put each of the 199 needed lessons in one state:

| State of the change as written | Needed lessons | Flagged by the review |
|---|---|---|
| Already followed the lesson | 99 | 45 (45.5%) |
| Did not follow it | 33 | 30 (90.9%) |
| The diff cannot settle it, so the author should check | 54 | 41 (75.9%) |
| Unclear | 13 | 5 (38.5%) |

54 of the 78 misses are lessons the change had already followed. Of the 87 lessons that called for
action the review flagged 71: 81.6%, bootstrap [72.4, 89.4]. Packs and this repository's own lessons do
not differ there (15 of 18 and 56 of 69); the gap above comes from the followed ones (4 of 28 and 41 of
71). The review's own faults are these:
- *It cannot tell a followed lesson from a broken one.* It flagged 45 of the 99 followed lessons, because
  the prompt asks only whether a lesson bears on a line. At the median pull request it flags 12 lessons,
  and 2 of them are sorted as calling for action. The 173 flags the judge called *related* were not sorted.
- *It sees part of the change.* Six of the 13 missed lessons in the check state are ones whose reason says
  the code was not visible in the diff.
- *It still misses real ones.* 12 of the 23 pull requests with a lesson calling for action lost at least
  one, and the ledger's `seed:rag-defects:qz_fixtures` is among them.

None of this changes the decision above. The sort was made after the failure was known, by the judge's
own model, and has not been audited, and reading a failed test more kindly afterwards is what
pre-registration exists to prevent. It is a lead to be tested on tasks the review has not seen.

**What follows.** The review is not a guarantee that a needed lesson is found. A revised review (the
whole change read in parts, an answer that separates a followed lesson from a broken one, and a key that
asks that same question) is measured only under a new pre-registration, on §4al's first 25 tasks, which
this one has not seen. A rule that must hold needs a check that fails the build, and nothing measured
here replaces that. The audit (#394) could still move these figures most, since 173 of the flags are lessons the
judge called *related*.

## 4ap. PRE-REGISTERED: does a review that says whether a change followed each lesson find what it has left to do? (2026-11-08)

Written before the review or its answer key ran on any task below. §4ao's review failed its bar, and the
sort of its misses found that its answer key asked what a change needed when it was written, while a
review has work only where the change has not followed a lesson. That sort came after the failure was
known, so it cannot rescue §4ao. This section tests the idea on tasks no review has read, with the key
made first.

**The question.** When a review reads every lesson against a pull request's whole change and says whether
the change followed it, how many of the lessons calling for action does it raise, how many does it raise
wrongly, and at what cost?

**What this test can and cannot show.** The key is Opus's reading and the review is Sonnet's, so a high
score shows that two models agree. Three limits remain. The ledger's two known misses do not depend on
any model, but they are on #388, whose misses have been read, so that check is in-sample. The audit (#394)
covers §4al's labels and not the sort, and must be extended to it before any figure leaves this section.
And there is no control arm: §4ao's prompt is not run on these tasks, so the result cannot say how much
comes from the new prompt, from reading the whole change, or from the new key.

**Seen before this was written.** §4ao's result and all of its sort on the later 25 tasks, including the
reason for each miss; the new prompt's changes come from reading them. §4al's labels and §4am's and §4an's
development-half figures on the 25 tasks below. No review's answer and no sort on any of those 25.

**Tasks.** §4al's first 25 tasks by frozen `at` (§4am's development half), which no review has read. Each
task's store is its lessons as §4al froze them. #388 is reviewed as well, only for the ledger.

**The answer key, finished before the review runs** (`evals/review_action.py key`; `run` refuses until
it is complete).
1. *Labels.* §4al's judge read only the first 60,000 characters of a change. On the 6 of these 25 that run
   longer, every lesson (1,451 pairs) is labelled again against the whole change, with §4al's judge and
   prompt (`b1dbb8c24bbce0de`). On the other 19, §4al's labels stand.
2. *States.* Opus puts each pair labelled needed in one state, against the whole change, with the prompt of
   §4ao's sort (`9c4fbd5ccc965be3`): followed, not followed, check or unclear.

A lesson *calls for action* when it is labelled needed and sorted not followed or check.

**The review.** Sonnet (`claude -p --model sonnet --restricted --strict-mcp-config`, no tools), twenty
lessons a call. Three things differ from §4ao:
- It reads the whole change, in parts of at most 60,000 characters, cut between files where it can. Each
  part comes with the list of every changed file, and every lesson is asked of every part.
- It answers one word per lesson, worded apart from the key's states: *none*, *done*, *gap* or *ask*, with
  a sentence to the author for the last two. A lesson's answer on the whole change is the one asking most
  of the author across its parts: gap, then ask, then done, then none.
- It is not required to name a line.

A lesson is *raised* when its answer is gap or ask. The review still cannot read the repository around the
change, which is a separate question. The prompt is in the script and its sha256 in the receipt. A lesson
left unanswered is asked again, up to three rounds in all; any still unanswered mark the run INCOMPLETE.

**Measures.**
1. Reach: lessons calling for action that are raised, with a bootstrap over tasks.
2. The task-level failure rate: a lesson calling for action not raised, with Wilson intervals.
3. Raised per task (median and maximum), each raise classed as *confirmed* (it calls for action), *wrong*
   (the pair is labelled no, or labelled needed and sorted followed) or *unresolved* (labelled related, or
   needed and sorted unclear).
4. The ledger: whether both lessons are raised on #388.
5. Cost per pull request: calls, tokens and seconds, and the tokens' API-priced equivalent.
6. The share of followed lessons raised, and how the review's words line up with the key's states.

**Decision rule.** The review holds when all four are true: the lower bound of its reach is at least 70%;
at most 5 raises are wrong at the median task; at most 10 lessons are raised at the median task; and both
ledger lessons are raised. The 70 and the 5 are §4ao's, unchanged, and *wrong* is stricter here, since it
includes asking for work already done. The 10 is a judgement call set before the run: a longer list on a
typical pull request will not be read. If it holds, it ships as a CI comment, never a gate (#390), and its
figures stay inside this section until they hold on a fresh holdout and #394 passes. If it fails, its
misses are read, and a changed review is measured only under a new pre-registration, on pull requests
merged after this date.

**Predictions** (not decision rules):
- its reach is at least 81.6%, what §4ao's sort read;
- it raises fewer than §4ao's 12 lessons at the median task;
- it raises under 45.5% of the lessons a change had followed;
- it still misses a lesson calling for action on more than a third of the tasks.

**Budget.** About 100 Opus calls for the key, then about 570 Sonnet calls, three at a time, on the
maintainer's subscription.

**Result** (receipt `review-action-20261108-2050.json`; model-judged, not yet audited). It does not hold:
one of the four bars is missed.

| Bar | Result | |
|---|---|---|
| Reach on lessons calling for action, lower bound at least 70% | 81.6% (40 of 49), bootstrap [65.3, 94.1] | missed |
| At most 5 raises wrong at the median task | 2 (maximum 9) | met |
| At most 10 raised at the median task | 6 (maximum 25) | met |
| Both ledger lessons raised on #388 | both | met |

Of the 157 lessons labelled needed, the key sorted 101 as followed, 37 as not followed, 12 as check and 7
as unclear, so 49 call for action, on 20 of the 25 tasks. A lesson calling for action went unraised on 6 of
those 20 (30%, Wilson [14.5, 51.9]). The review raised 15 of the 101 followed lessons (14.9%). It raised
200 lessons in all: 40 confirmed, 59 wrong and 101 unresolved. At the median pull request it cost 15 calls,
279,282 tokens and 164 seconds of model time, $1.21 at API prices. Three predictions held (reach, fewer
raises, fewer followed lessons raised); the fourth did not, since it missed on fewer than a third of tasks.

**Decision, by the rule.** It does not ship as a CI comment.

**The misses and raises, read as the rule requires; not pre-registered** (receipt
`review-action-detail-20261108-2054.json`):
- *The misses.* All 9 are lessons the key sorted as not followed; the review raised all 12 in the check
  state. On 7 of the 9 it answered *done*, where the key names a narrower gap in a change that otherwise
  follows the rule, and three of those are the one rule on exit codes. Its *done* has no room for *partly*.
  This is a hypothesis, and the key's reasons have not been checked against the code.
- *The sample.* 49 lessons is few, and the interval is wide. At this reach, about 97 would bring its lower
  bound to the bar, by a rough scaling. That is a reason to collect more, not to lower the bar.
- *The raises.* Of the 200, 44 are lessons labelled no, 15 ask for work already done, 99 are lessons the
  judge called *related*, and 2 others. At the median pull request, 1 of the 6 is confirmed, 2 are wrong and
  3 are unresolved. Five tasks with nothing calling for action still drew 2 to 7 raises.
- *The ledger.* `seed:rag-defects:qz_fixtures` is raised only in the last part of #388, past the 60,000
  characters §4ao read, so reading the whole change is what reached it. #388's misses had been read, so
  this is in-sample.

**What follows.** By the rule, a changed review is measured only under a new pre-registration, on pull
requests merged after this date, with its sample size set so the interval can resolve. A review that
raises one confirmed lesson among six is not yet a list an author should have to read, and whether the
*related* raises are useful is what the audit (#394), extended to this key, would show.


## 4aq. PRE-REGISTERED: with the repository to read, does the review find what a change has left to do, and is what it raises worth reading? (2026-11-08)

Written before any of its tasks exist: they are pull requests opened on or after 2026-11-09. §4ap's review
missed one bar of four, on an interval from only 49 lessons. Trials on §4ap's own tasks, which are not
results and have no receipt, shaped this design in two ways. Most of the noise came from *ask* answers,
which a look at the repository turned into findings naming a file and line. And the answer key, which read
only the diff, could not judge such a finding: it labelled #37's unguarded gate step and #112's second
config parser as lessons that did not apply, and both hold at those commits.

**The question.** With the repository to read, how many of the lessons calling for action does the review
raise, how much of what it raises is true and worth acting on, and at what cost?

**What this test can and cannot show.** The key and the judge are Opus and the review is Sonnet, so a high
score shows that models agree. The key's first step reads only the change, so a lesson that needs the
repository to be seen at all is outside the reach measure; that is why every raise is also graded on its
own, by a judge that can read the repository. A judge can agree too easily, so decoys are mixed in. Neither
the key nor the judge is audited yet: #394 covers §4al's labels, and must be extended to both before any
figure leaves this section. The ledger's two lessons are on #388, whose misses have been read, so that
check is in-sample. There is no control arm, so the result cannot say how much the repository read adds.

**Seen before this was written.** §4ao and §4ap in full and the trials on §4ap's tasks. None of these
tasks, which do not exist yet.

**Tasks.** The first 50 pull requests to merge that were opened on or after 2026-11-09 and are not by a bot,
in the order they merged, frozen as §4al's were: at the last commit before the first review comment, or
before merging if none, with the store as it stood at that commit. One whose title or issue names a lesson
is left out and reported, and the next is taken. The 50 is fixed now and does not move with the results. At
§4ap's rate of lessons calling for action it would give about 98, near the 97 §4ap's rough scaling asked for.

**Amended before any task was frozen and before any model read one (2026-11-09).** The maintainer will not
wait about ten days for new pull requests, so the tasks above are replaced. The tasks are now 50 of the 149
pull requests §4al's draw could have taken and did not: created on or after 2026-09-15, merged by the time
§4al's tasks were frozen (2026-11-08T00:23Z), not by a bot, taken in the order of sha256("4aq:" + number),
smallest first, and frozen the same way. No review, label or sort exists for any of them. This sets aside
§4ap's statement that a changed review is measured only on pull requests merged after that date, and the
trade is this. These tasks are not later in time: they come from the same period as the 50 whose misses
shaped the review, so a pass says less about future work than the original plan would have. Their stores
were smaller than today's, so at today's size raises and cost would likely be higher. The bars, the sample
size, the prompts and the order of key, review and judge do not change. If it holds, it ships as a comment
that cannot block a merge, and the pull requests opened after this date become the later holdout that must
agree before any figure is quoted outside this section.

**Amended again before any review ran (2026-11-09).** The first run stopped at the maintainer's plan limit with
every label done (172 needed, 1,083 related) and 176 of 1,255 states sorted; only those counts were read. To fit
the rest within the plan, step 2 of the key now sorts only the pairs labelled needed, as §4ap's did, so a lesson
calls for action when it is labelled needed and sorted not followed or check. The trade: a lesson labelled related
that the change did not follow no longer counts in the reach measure, though any raise of it is still graded by
the judge. The runner now stops after 12 calls in a row return nothing, instead of retrying into the limit.

**The answer key, finished before the review runs.** Opus. `evals/review_repo.py key`; `run` refuses until
it is complete.
1. *Labels.* Every lesson on every task, against the whole change, with §4al's prompt (`b1dbb8c24bbce0de`).
2. *States.* Every pair labelled needed or related, with a read-only copy of the repository at the task's
   commit (no history and no agent settings): followed, not followed, check or unclear (`f0370a561971b9ed`).
   A lesson followed in some places and not others is not followed. *Check* now means it depends on
   something outside the repository.

A lesson *calls for action* when it is sorted not followed or check. Only this key, made before any review
exists, sets the reach measure, so what the review alone finds cannot inflate it.

**The review.** Sonnet, in two steps.
1. §4ap's review, unchanged (`03a44686243e047b`): the whole change in parts, one word per lesson.
2. Each *ask* is settled by reading the same copy of the repository: gap, met or ask (`732605e91ed0b3c7`).

A lesson is *raised* when the first step says gap, or the second says gap or ask. The second look at *done*
answers and the separate keep-or-drop check were tried on §4ap's tasks and are left out.

**The judge, after the review.** Opus, with the same copy of the repository, grades every raise (`b734e38be301fc91`):
*act* (true of this change, and a maintainer would act on it), *minor* (true, but could reasonably be left)
or *false*. About one raise in ten is a decoy taken from another pull request, not marked as one. If the
judge grades more than 20% of the decoys *act*, the run is marked RESULTS NOT USABLE.

**Measures.**
1. Reach: lessons calling for action that are raised, with a bootstrap over tasks.
2. The task-level failure rate: a lesson calling for action not raised, with Wilson intervals.
3. Raised per task (median and maximum), and the share of raises graded *act*, with a bootstrap over tasks.
4. Raises graded *false* per task.
5. The ledger: whether both lessons are raised on #388, on §4ap's first-pass answers and this review's second step.
6. The decoys: how they were graded.
7. The review's cost per pull request: calls, tokens and seconds, and the tokens' API-priced equivalent.

**Decision rule.** The review holds when all five are true, and the run is usable: the lower bound of its
reach is at least 70%; the lower bound of the share graded *act* is at least 50%; at most 5 raises are graded
*false* at the median task; at most 10 lessons are raised at the median task; and both ledger lessons are
raised. The 70, 5 and 10 are §4ap's. The 50 is a judgement call set before the run: a list where most items
are not worth acting on will stop being read. If it holds, it ships as a CI comment, never a gate (#390), and
its figures stay inside this section until #394, extended, passes. If it fails, its misses are read, and a
changed review is measured only under a new pre-registration, on pull requests later than these.

**Predictions** (not decision rules):
- its reach is at least 70%;
- at least half of what it raises is graded *act*;
- it raises at most 5 lessons at the median task;
- it still misses a lesson calling for action on more than a third of the tasks.

**Budget.** About 1,000 Opus calls for the labels, 170 more with the repository for the states, 1,100 Sonnet
calls for the first step, 90 with the repository for the second, and 50 Opus calls for the judge: a run of
some hours, on the maintainer's subscription. Nothing is posted on any pull request. At the recent rate of
about five merged pull requests a day, the 50 exist in roughly ten days.

**Result (2026-11-09; model-judged, not yet audited, #394).** Receipt `review-repo-20261109-1827.json`. The
run is usable: the judge graded 1 of the 48 decoys *act* (2.1%, void above 20%) and the other 47 *false*. The
judge's last 10 calls came back empty within about a second, the pattern of the plan limit, leaving 50 of its 266
items open, and the step was rerun about three hours later with the same prompts. Two of the five bars are missed.

| Bar | Result | |
|---|---|---|
| Reach on lessons calling for action, lower bound at least 70% | 67.8% (40 of 59), bootstrap [53.8, 81.0] | missed |
| Share of raises graded *act*, lower bound at least 50% | 15.1% (33 of 218), bootstrap [10.5, 20.0] | missed |
| At most 5 raises graded *false* at the median task | 1 | met |
| At most 10 raised at the median task | 3 (maximum 13) | met |
| Both ledger lessons raised on #388 | both | met |

Of the 172 lessons labelled needed, the key sorted 113 as followed, 54 as not followed and 5 as check, so 59
call for action, on 26 of the 50 tasks. A lesson calling for action went unraised on 12 of those 26 (46.2%,
Wilson [28.8, 64.5]). The review raised 218 lessons in all: 33 graded *act*, 101 *minor* and 84 *false*. At the
median pull request it cost 17 calls, 302,952 tokens and 223 seconds of model time, $1.18 at API prices. Two
predictions held (at most 5 raised at the median task, and a miss on more than a third of tasks); two did not
(reach, and the share graded *act*). §4ap's 81.6% is on other tasks with a key that could not read the
repository, so the two reaches do not compare.

**Decision, by the rule.** It does not ship as a CI comment.

**The misses and raises, read as the rule requires; not pre-registered** (receipt
`review-repo-detail-20261109-1830.json`):
- *The misses.* 19 lessons on 12 tasks, 16 sorted not followed and 3 check. The first pass answered *done* on
  13 and *none* on 5, and the repository read runs only on *ask*, so those 18 never reached it. On the other, it
  asked and the read said *met*. The key's reasons mostly name a narrower gap in a change that otherwise
  follows the rule, or the same mistake somewhere the change did not touch. Four of the 19 are one lesson,
  `doc-claim-governs-doc-and-code`.
- *What the repository read did.* The first pass alone, raising every gap and ask, gives 306 raises and 41 of the
  59. The read took that to 218 and 40: 88 fewer raises for one lesson. This is computed from the same answers
  and describes the step; it is not a control arm.
- *Where the noise is.* Of the 76 raises where the first pass said gap, 19 are *act*, 45 *minor* and 12 *false*;
  of the 56 where the read said gap, 11, 34 and 11; of the 86 that stayed *ask* after the read, 3, 22 and 61. That
  last route is 39% of the raises, 73% of the false ones and 9% of the *act* ones. Counting only the first two
  routes gives 132 raises and a 22.7% *act* share, at a reach of 61.0% (36 of 59), so dropping it costs reach.
- *What the key and the judge agree on.* Of the 40 raises the key counts as calling for action, the judge graded
  22 *act*, 16 *minor* and 2 *false*. Of the 167 raises labelled related or no, it graded 11 *act*, 80 *minor* and
  76 *false*. So the raises the key confirms are nearly all true, and even they reach *act* only 55% of the time.
  That says how far the 50% bar is from what this judge gives; the bar stays where it was set.
- *The tasks.* The review raised nothing on 2 of the 50, and 21 of the 50 had at least one raise graded *act*. On
  the 22 tasks with nothing calling for action that still drew a raise, it raised 55.
- *Read against the code by hand, no receipt; chosen, not sampled.* Three misses and three raises graded *act*,
  each at its task's commit: #387 (`src/okl/review.py:79` tests `parts[1] in bundled` where the changed code in
  `core.py` resolves old pack names first), #75 (`run_evals.py:55` returns 0 on a missing cases file), #307 (the
  workflow's allowlist comment says only forms that cannot write, and `git log --output=<file>` writes), #380
  (`_no_store_yet` reads an empty `OKL_DATABASE_URL` differently from `Client._local_store`), #325 (`stop()` keeps the
  prompt's 0.5 s timeout) and #309 (an unclosed `sqlite3.connect` in `tests/test_bench.py`). All six hold there. Main
  has since changed five of them; #387's is still there.

**What follows.** By the rule, a changed review is measured only under a new pre-registration, on pull requests
later than these. What the misses and raises suggest, as hypotheses for that design and nothing more: a repository
read of *done* answers, where 13 of the 19 misses sit, and raising nothing that stays *ask* after the read, where 61
of the 84 false raises sit, with the reach that would cost measured rather than assumed. Neither the key nor the
judge has been audited, and #394 must be extended to both before any figure here leaves this section.


## 4ar. PRE-REGISTERED: does checking what the review calls done, and raising nothing it cannot settle, find more of what a change has left to do with less noise? (2026-11-09)

Written before any of its tasks exist. §4aq's review missed two bars of five: its reach (67.8%, lower bound
53.8%) and the share of its raises worth acting on (15.1%). Its misses and raises, read after the run and not
pre-registered, suggest two changes, tested here. 13 of its 19 misses were lessons the first pass called
*done*, and the repository read runs only on *ask*, so it never looked at them. And 61 of its 84 false raises
were ones the read left at *ask*.

**The question.** With a repository read of every lesson the first pass calls *done*, and nothing raised that
stays *ask*, how many of the lessons calling for action does the review raise, how much of what it raises is
worth acting on, and does it beat §4aq's review on the same tasks?

**What this test can and cannot show.** Everything §4aq says of itself holds here: the key and the judge are
Opus and the review is Sonnet, so a high score shows that models agree, and neither the key nor the judge is
audited (#394, extended to both, comes before any figure leaves this section). The two changes come from
§4aq's own answers, which are this test's development set; none of these tasks has been seen. The base rate is
against the first change: of §4aq's 786 *done* answers, 13 were lessons calling for action, so a read that
wrongly raised even 1 in 20 of the rest would add about 39 raises. This time there is a comparison: §4aq's
review, run on the same tasks from the same answers, at no extra cost.

**Seen before this was written.** §4aq in full, with its misses, its raises and six findings read by hand.
None of these tasks.

**Tasks.** The first 50 pull requests to merge that were opened at or after 2026-11-10T02:30Z and are not by a
bot, in the order they merged, frozen as §4al's were: at the last commit before the first review comment, or
before merging if none, with the store as it stood at that commit. One whose title or issue names a lesson is
left out and reported, and the next is taken. The pull request that adds this section was opened before that
time. The 50 is fixed now. At §4aq's rate it gives about 59 lessons calling for action, and at that size §4aq's
interval ran about 14 points either side, so clearing the reach bar needs a reach near 84%.

**The answer key, finished before the review runs.** Unchanged from §4aq as amended: Opus labels every lesson on
every task against the whole change (`b1dbb8c24bbce0de`), then sorts each pair labelled needed with a read-only
copy of the repository (`f0370a561971b9ed`). A lesson calls for action when it is labelled needed and sorted not
followed or check.

**The review.** Sonnet, in three steps.
1. §4ap's first pass, unchanged (`03a44686243e047b`): the whole change in parts, one word per lesson.
2. Each *ask* settled by reading the repository, as in §4aq (`732605e91ed0b3c7`).
3. New: each lesson the first pass calls *done* checked by reading the same copy of the repository: gap or met.

A lesson is *raised* when the first pass says gap, or either read says gap. Nothing that stays *ask* is raised.
Step 3's prompt is written and tried on §4aq's tasks only, and is committed with its hash in a dated amendment
before any model reads one of these tasks. Nothing else about the review changes after that.

**The comparison.** §4aq's review is scored on the same tasks from the same answers: raised when the first pass
says gap, or step 2 says gap or ask. Steps 1 and 2 are shared, so the comparison costs only the scoring.

**The judge, after the review.** Unchanged from §4aq (`b734e38be301fc91`): Opus, with the same copy of the
repository, grades every raise of either review *act*, *minor* or *false*, with about one raise in ten a decoy
from another pull request, not marked as one. If more than 20% of the decoys are graded *act*, the run is
marked RESULTS NOT USABLE.

**Measures.** §4aq's seven, for this review. Then, against §4aq's review on the same tasks: the difference in
reach and in raises graded *act* and *false* per task, with a paired bootstrap over tasks (2000 resamples, seed 4).

**Decision rule.** §4aq's five bars, unchanged: the lower bound of its reach is at least 70%; the lower bound of
the share graded *act* is at least 50%; at most 5 raises graded *false* at the median task; at most 10 raised at
the median task; and both ledger lessons raised on #388. If all five hold and the run is usable, it ships as a
CI comment that cannot block a merge (#390), and its figures stay in this section until #394, extended, passes.
If it fails, its misses are read, and a changed review is measured only under a new pre-registration, on pull
requests later than these. The comparison decides nothing on its own; it says which change helped.

**Predictions** (not decision rules):
- its reach is higher than §4aq's review's on the same tasks;
- it raises more lessons at the median task than §4aq's review does;
- fewer of its raises are graded *false* than §4aq's review's;
- the share graded *act* stays under 50%: in §4aq even the raises the key counted reached *act* only 55% of the time.

**Budget.** About 1,000 Opus calls for the labels and 60 with the repository for the states; about 1,000 Sonnet
calls for the first pass, 90 with the repository to settle *ask* and about 110 to check *done*; and about 70 Opus
calls for the judge, which grades both reviews' raises. The labels alone ran into the maintainer's plan limit in §4aq, so the run is started when
the maintainer is not working, and it stops at the first sign of the limit and resumes from what it kept.
Nothing is posted on any pull request. At the recent rate of about five merged pull requests a day, the 50
exist in roughly ten days.


## 4as. EXPLORATORY, NOT PRE-REGISTERED: on real work, was a lesson the briefing showed followed more often than one it did not show? (2026-11-10)

Observational, from data that already existed, with no model calls. It joins the store's exposure log
(which lessons each briefing showed in full, and when) with §4al's and §4aq's answer keys (which
lessons each real pull request needed, and whether the change followed each). Asked because §4al to
§4aq measured reach, and §5 finding 7's effect on behaviour comes only from authored bait tasks.

**Method, fixed in `evals/briefed_follow.py` before the data was read.** A pair counts when it is
labelled needed and sorted followed or not followed. Its window runs from 2 hours before the
earliest commit in the pull request to the commit the key judged (6 hours as a sensitivity run); the
lesson is *shown* when a briefing logged for this repo in that window showed it in full. Tasks whose
window starts before the log's first entry (2026-10-04) are left out: 34 of the 100 remain.

**Result** (receipt `briefed-follow-20261110-0357.json`):

| window | shown: followed | not shown: followed | difference, bootstrap over tasks |
|---|---|---|---|
| from 2 hours before the first commit | 62.7% (of 51) | 68.8% (of 125) | -6.1 points [-19.4, 6.8] |
| from 6 hours before | 66.7% (of 60) | 67.2% (of 116) | -0.5 points [-11.9, 11.2] |

Within lessons shown on some tasks and not others (23), 4 were followed more often when shown, 6
less often and 13 the same.

**What it can and cannot show.** A correlation, not an effect: a lesson a task's words matched may
come with harder work, a session on another branch in the same window counts as shown, a lesson
named in one line is not in the log, and the labels are model-judged and not yet audited (#394). It
finds no association between being shown a lesson and following it, and its intervals exclude an
effect as large as §5 finding 7's on these tasks, but not a modest one. The agent followed about
two-thirds of the needed lessons whether or not it was shown them.

**What follows.** The question this leaves is the one only a controlled test answers: on real work,
does the briefing change what the agent writes? That is EVALUATION.md's outcome replay (real tasks at
their base commit, okl on and off, graded by the test the real fix added), under its own
pre-registration. Until it runs, no claim that briefing keeps an agent in line on real work rests on
anything but authored tasks.
**Corrected (2026-11-10).** The script first read only §4ap's key for §4al's tasks, which sorted half of
them, though the method above says §4ao's sort; §4ao's sort holds the other half. Re-run with both
(receipt `briefed-follow-20261110-0426.json`): 58 tasks and 317 pairs. Shown, 63.3% were followed (of
79), against 72.3% not shown (of 238): -9.0 points [-22.0, 4.2]; from 6 hours before, -4.8 [-16.7,
6.8]. Within lessons, 9 were followed more often when shown, 14 less often and 16 the same. The
reading stands, and its intervals now exclude more.

## 4at. PRE-REGISTERED: once the change is written, does an explanation of what its code does find the lessons it broke? (2026-11-10)

Written before any explanation exists. §4ak found the lessons real work missed were relevant by what
the code did, which no text written before the code names; searching the code itself (§4am's D) found
more but brought about 62 lessons a task. §4ao to §4aq judged every lesson against the change and drew
a list mostly not worth acting on. The design this tests sits between them: after the agent writes the
change, it explains what the code does in plain words, and that explanation searches the lessons, so a
handful arrive for the agent to check its own code against. Whether the agent then acts on them is the
outcome replay's question, not this one; this asks whether the search finds them.

**Tasks and the key.** §4al's 50 tasks are the development half and §4aq's 50 the test half. A lesson
a change *broke* is one its key labelled needed and sorted not followed or check (§4ao's sort for
§4al, §4aq's own for §4aq): 49 on the development half, 59 on the test half. Seen before this was
written: which lessons were broken on both halves (counted on 2026-11-09) and the reasons for §4aq's
19 misses. The explanation never names a lesson, and its prompt is tuned on the development half only.

**Three queries, one search.** Each searches the task's lessons as they stood when it was frozen
(`realwork_reach.store_as_of`, §4aq's tasks against their own store), with `core.ranked_candidates`
(the full-text search fused with the potion embedding, linear), as §4am's R did. The first K count.
- *T*, the task's words: its title and issues, as a briefing before the code is written sees them.
- *C*, the code: the change's added lines, whitespace collapsed, cut to 4,000 characters.
- *E*, the explanation: Sonnet reads the whole change from a file in an empty directory, with no
  repository, no lessons and no agent settings, and writes what the code does, one mechanism a
  sentence: what it calls and from where, what it reads and writes, what it assumes, how it fails,
  what its tests check and with what data, what the docs it changes now claim. It does not judge the
  change. The sentences, joined, are the query.

**Measures, on the test half.** K = 5 decides; K = 10 is reported.
1. Reach: the share of broken lessons in E's first K, with a bootstrap over tasks (2000, seed 4).
2. E against T and against C: the paired difference in reach, bootstrapped over tasks.
3. What else E's first K holds: lessons the change needed and followed, lessons labelled related, and
   the rest.
4. Tasks with a broken lesson where E's first K holds none of them.

**Decision rule.** E is built into okl, as a step after a change is written and behind its own flag,
when on the test half both hold: the lower bound of E's paired gain over T at K = 5 is above zero, and
E's reach at K = 5 is at least 50%. Otherwise its misses are read, and nothing is built from it.

**Development.** The explanation prompt may be revised on the development half, at most three times.
Before any test-half explanation exists, its final text and hash are committed in a dated amendment.

**Predictions** (not decision rules): E reaches more than C, and C more than T; E's reach at K = 5 is
at least 50%; T's is under 25%.

**Budget.** About 50 Sonnet calls a pass on the development half, at most four passes, and 50 on the
test half: at most 250. The search runs locally. Nothing is posted anywhere.

**Amended before any explanation exists (2026-11-10).** The counts above read only §4ap's key for §4al's
tasks, which sorted 25 of them; §4ao's sort holds the other 25, and both are used. §4ao's sort used
*check* for what the diff alone could not show, a looser sense than §4aq's, so a lesson counts as
broken only when sorted not followed: 70 on 34 development tasks and 54 on 24 test tasks. The queries,
K, the measures and the decision rule are unchanged. While this was checked, T and C were run on the
development half (T reached 14.3% at K = 5); nothing has run on the test half.

**Development half, first prompt (2026-11-10; in-sample, not a result).** With prompt
`687d7ba1f5a10e85`, E reached 14.3% of the 70 broken lessons at K = 5 [5.4, 24.6], the same as T
(14.3%) and about C (12.9%); its gain over T was [−9.6, 9.9] points. At K = 10: T 21.4%, C 21.4%,
E 22.9%. 26 of the 34 tasks with a broken lesson had none in E's first five. All three queries land in
the same place, so the query is not what limits this search.

*P, added on the development half and not pre-registered.* Sonnet is given E's sentences and every
lesson's one line (its title and the first sentence of its fix, in id order) and names the ten the
change most likely breaks (pick prompt `8f902958cfbdbe32`). P reached 24.3% at K = 5 [14.3, 33.9] and
40.0% at K = 10; its gain over T at K = 5 was [1.6, 18.0] points. What it gains is lessons that bear on
the change: of the 356 lessons the key calls needed on these tasks, P's first ten held 159 against T's
87, and its first five held 26 lessons labelled neither needed nor related against T's 110. It does
not tell a broken lesson from a followed one: 17 of the 109 needed lessons in its first five were
broken, about the base rate (70 of 356). Receipt: `explain-search-dev-20261110-1306.json`. P has no
test-half run; one would need its own dated amendment first.

**Shipped opt-in before its test half (2026-11-10).** `okl check --change`, off by default
(`okl init --review-after-writing`), hands the agent P's list, not E's search, so the decision
rule above, which governs E, did not decide it. It differs from what was measured: the agent
that wrote the code picks, with the code in hand, not a separate model reading an explanation;
the lessons governing a changed file come first; and a tool that shows long output as a preview
may not put every line in front of the agent, where P had all of them in its prompt. It comes
out of okl if its test half, run under its own dated amendment on tasks no arm has seen, finds
the lower bound of P's paired gain over T at K = 10 at or below zero.


## 4au. PRE-REGISTERED: should the review after writing be on by default? A quick read on 20 unseen tasks (2026-11-10)

Written before any review in this section runs. #412 ships `okl check --change`, the review after
writing, and the maintainer asked for a quick, cheap read on whether it should be on by default
for everyone before #413's test on other repositories. Being on by default has two costs: the
lessons the review calls broken that were not (needless edits at the end of a session, after the
tests last ran) and the tokens. It has one benefit: the broken lessons it catches.

**Tasks.** §4aq's 50 tasks, which no part of §4at was tuned on: 24 whose change broke a lesson
(sorted not followed in §4aq's key) and 26 that broke none. Ten of each are drawn with
`random.Random(4)` from the tasks in pull-request order, 20 in all.

**The review.** One Sonnet session per task, in a copy of the repository at the task's commit with
the change applied and no agent settings (`review_repo.checkout`). It gets the change as
`CHANGE.diff`, the output `okl check --change` gives for it (`core.render_review` over the store as
it stood, `realwork_reach.store_as_of`), and each lesson's full text as a file, which stands in for
`okl show`. The prompt is the shipped steps (`core.REVIEW_STEPS`) with two words changed: where to
read a lesson, and that it lists what it would change rather than changing it. It answers what it
explained, which lessons it picked, and which it would change code for.

**Measures.**
1. Reach: the share of the broken lessons on the 10 broken tasks that it would change code for, with
   a bootstrap over tasks (2000, seed 4); also the share it picked.
2. False alarms: lessons it would change code for that the key calls followed, related or neither;
   per task, median and mean over all 20, and on the clean tasks alone. Those the key calls
   needed but unsorted are reported apart and counted neither way.
3. Cost: tokens and API-priced dollars per review (a Max plan pays neither).

**Decision rule.** On by default for everyone when both hold: reach is at least 30% (the briefing
from the task's words reached 21% at ten on §4at's development half) and the median false alarms
per task is at most 1. Otherwise it is off by default and stays on in the maintainer's repositories
until #413 answers.

**Threats.** One repository, okl's own (#413). The key is a model's (Opus, §4aq), not audited (#394).
Sonnet reviews a change it did not write. Twenty tasks give wide intervals: this is a quick read, not
a result to cite beyond this decision.

**Budget.** 20 Sonnet sessions. The reviews are kept in the private results directory; the receipt
is committed.

**Result (2026-11-10): the rule fails, so the review after writing is off by default.** All 20
reviews answered (prompt `a394d83ab20f46e4`; receipt `default-read-20261110-1438.json`).
1. Reach: 4 of the 23 broken lessons on the 10 broken tasks were ones it would change code for,
   17.4%, bootstrap [4.0, 37.5]; under the 30% bar. It *picked* 12 of the 23 (52.2%), more than
   P's 40% at ten on the development half, so the loss is in the check: of the 8 it picked and
   then judged the code to follow, 3 are the same lesson (`doc-claim-governs-doc-and-code`).
2. False alarms: median 0 a task (mean 0.6, 12 in all), 3 of them on the clean tasks; 10 of the 12
   are lessons the key calls related, 2 followed. Under the bar of 1.
3. Cost: a median of 168,906 tokens a review, of them about 130,000 cache reads and 40,000 cache
   writes, 4,240 output; $0.21 API-priced (a Max plan pays none), 43 seconds; $4.82 for all 20.

What it means, not pre-registered: a reviewer that sees the list finds the lessons that bear on a
change about as well as a model picking from it did, and rarely raises one that does not, but it
reads most broken lessons as followed. Whether that is the reviewer under-calling or §4aq's key
over-calling (it was a model's, and three of the eight are one broad process lesson) is #394's
question and #413's. It stays on in the maintainer's repositories, as the rule says.

**Follow-up, stated before it runs (2026-11-10; not pre-registered with the section).** Whether
the reviewer is lenient or §4aq's key is strict is settled, case by case, by a third model that
made neither call: Fable 5.1 (the key was Opus's, the reviewer Sonnet). It reads the repository
at the task's commit with the change applied and one lesson's full text, sees neither side's
verdict or reason, and answers broken, followed or not applicable. The 24 cases are every one
the two disagreed on or agreed was broken: the 8 broken lessons the reviewer picked and cleared,
the 12 it called broken that the key did not, and the 4 both called broken, as a control. Read
as: if the third model calls at least 6 of the 8 broken, the reviewer is too lenient and the
check step needs work; if at most 2, the key over-calls and 17% understates the review. If it
calls at least 8 of the 12 broken, those were not false alarms and the key under-calls. Anything
between is mixed, said as such. The control should come out broken; if fewer than 3 of the 4
do, the third model's verdicts are read as noise.

*Follow-up result (2026-11-10): the control fails, so the third model settles nothing.* All 24
answered (prompt `7b2f46b1d66ab41b`; receipt `default-read-settle-20261110-1511.json`; 8 of the
first 24 calls, and 1 of their 8 retries, gave no readable verdict; each was run again, as the
script's resume does). Of the
4 lessons the reviewer and the key both called broken, Fable called 2 broken, 1 followed and 1 not
applicable: under the 3 the reading required. For the record, of the 8 the reviewer cleared it
called 4 broken and 4 followed, and of the 12 the reviewer alone called broken it called 2
broken, 8 followed and 2 not applicable. Three models, asked whether a change breaks a lesson,
agree on these lessons about as often as not. That is the finding: on okl's own lessons, a
model's key cannot say how good the review is, because the models do not agree on the answer.
A key that does not rest on a model's judgement is needed: the outcome replay, graded by the
tests a real fix added (#390 item 5), or people (#394, #413). $18.18 API-priced.

*Corrected reading (2026-11-11, from §4av).* "Three models agree about as often as not" does not
hold as a statement about okl's lessons. These 24 cases were chosen because a reviewer and the key
had disagreed on them, or as a control of four, so they are the disputed ones, and four is too few
to read a rate from. On §4av's 70 cases, chosen without regard to disagreement, two models given
one lesson at a time agreed on 62. What stands is narrower: this third model did not settle these
cases.


*Note, 2026-11-14:* 0.17.0 turns the review after writing on by default, by the maintainer's decision and not by this reading, which stands as registered: a missed lesson was judged to cost more than the review's sessions. The CHANGELOG and docs say so.

## 4av. PRE-REGISTERED: do yes/no conditions make two models agree on whether a change broke a lesson? (2026-11-10)

Written before any call in this section runs. §4au's follow-up found that three models, asked
whether a change breaks one of okl's lessons, agree about as often as not. In CheckEval (Lee et
al., arXiv 2403.18771), breaking a vague criterion into yes/no questions raised agreement between
judge models by 0.45, and the reading of 2026-11-10 ranked doing that to okl's most-broken lessons
fourth of ten changes ([Research on each layer](../docs/research/okl-layers-2026-11-10.md)). A
lesson two models read the same way is one an agent can check its own code against and one a key
can grade. This section tests whether conditions get okl's lessons there. It does not test whether
an agent follows them more often; that is the outcome replay's question (#390 item 5).

**Lessons.** The 20 that hold 65% of past breaks (`break-concentration-20261110-1600.json`). Each
gets two to four yes/no questions, phrased so that yes means followed and naming a file, a pattern
or a command where one fits, and two lines: when the lesson is in scope and when it is not
(`evals/conditions-4av.json`). Opus wrote them from each lesson's text and the development half's
cases (§4al's tasks, with the reasons §4ao's and §4ap's keys gave); no test-half case or reason was
read. The 20 were chosen by break counts over both halves, so the selection saw the test half and
the wording did not.

**Cases.** The test half, §4aq's tasks: every pair of these lessons that §4aq's key sorted broken
(35) or followed (20), and 15 of the 171 pairs it labelled related, drawn with `random.Random(4)`;
70 cases over 28 pull requests.

**Arms.** A: the lesson's full text as it stood when the task was frozen, as `okl show` gives it
(`default_read.full_text`). B: the same text with the conditions after it, opening "This change
breaks the lesson when the lesson is in scope and any answer below is no."

**Judges.** Sonnet and Fable 5.1, neither of which wrote the lessons, the conditions or the key
(Opus's). Each verdict is one session in a copy of the repository at the task's commit with the
change applied (`review_repo.checkout`), read-only tools, the change as `CHANGE.diff` and one
lesson, under §4au's follow-up prompt unchanged (`7b2f46b1d66ab41b`): broken, followed or not
applicable. A session that reports a model other than its judge is refused. 280 calls.

**Pilot, on the development half, before the test half.** Arm B only, both judges, on the first
broken and the first followed case of each lesson in pull-request order: 35 cases, 70 calls. Its
disagreements are read for conditions the two judges read differently, and those are reworded.
Then the conditions are frozen by hash in the script (`FROZEN_CONDITIONS`), without which the test
half refuses to run, and a dated amendment here lists what the pilot changed.

**Measures.**
1. Agreement: Cohen's kappa between the two judges on broken against not broken (followed or not
   applicable), per arm, and the gain B minus A with a paired bootstrap over cases (2000, seed 4).
2. Flagged: of the 35 cases the key calls broken, how many at least one judge calls broken, per arm.
3. False alarms: on the 15 related cases, the broken calls of both judges together, per arm.

Also reported: raw agreement, each judge's broken calls, agreement per lesson, every disagreement
with both judges' reasons, and cost.

**Rule.** The conditions hold when all four do:
- complete: at least 60 of the 70 cases have all four verdicts;
- agreement: kappa gains at least 0.15 and the interval's lower bound is above 0;
- not by silence: B's flagged count is at least two thirds of A's;
- not by noise: B's false alarms are at most A's plus 2.

The last three are stated against arm A in the same sitting (lesson
`falsifier-relative-to-control`). If they hold, conditions become part of a lesson: a field that
`okl show`, the briefing and the review after writing carry, filled for these 20 first. If not,
they do not ship, and the per-lesson table says which lessons gained and which did not.

**Threats.** One repository, okl's own (#413). The key is a model's and not audited (#394); it
picks the cases and feeds the silence guard, but no measure treats it as right. Agreement is not
correctness: two judges can agree and both be wrong, and the two guards catch only the cheapest
ways to agree (calling nothing broken, or everything). The conditions' author, Opus, wrote most of
the code being judged; it judges nothing here. Seventy cases give a wide interval. Arm B adds text,
so a gain could come from the length, or from naming files the judge then reads, rather than from
the yes/no form; this design does not separate them.

**Budget.** 350 calls: 70 in the pilot and 280 on the test half. §4au's follow-up priced Fable at
about $0.76 a call, so roughly $200 API-priced in all, which a Max plan does not pay. The verdicts
are kept in the private results directory; the receipts are committed.

**Amendment before the test half (2026-11-10): what the pilot changed.** All 70 pilot calls
answered (receipt `conditions-agree-dev-20261110-1942.json`, conditions `b1691684317188e2`). Five
Fable replies ended their JSON at the reason's closing quote, without the brace; the parser now
adds one when nothing else parses, and keeps any reply it cannot read, and those five calls were
made again. That fix was not yet committed when the receipt was written, so it is stamped
`7e4ce89+dirty`; it is in the commit that carries this amendment. With the conditions, the two
judges agreed on 33 of the 35 development-half cases on broken or not (kappa 0.87). This half has
no arm A and the conditions were written from its cases, so that figure is not a result. Both
judges called broken several cases the key had called followed, each where the lesson's own fix
asks for something the change lacked (a test that asserts stdout is empty; a test that passes a
hostile value): the conditions apply the lessons' text more strictly than the key did, which the
silence guard does not count against them. The two disagreements came from wording, and it was
changed:
- `remote-path-test-through-client`: "cover each field" became two questions: a test through the
  client sends each field as the client really sends it, including its default when the caller
  gives none (the lesson's own incident was a null default), and one reaches each error the
  endpoint returns.
- `docs-agent-neutral`: a Claude Code-only label must be in the same paragraph, bullet or table
  row as the mention, not only elsewhere in the document.

The conditions are frozen at `5b30c4808857b727`.

**Result (2026-11-11): the rule fails, so the conditions do not ship.** All 280 calls answered and
all 70 cases are complete (receipt `conditions-agree-test-20261111-0038.json`). The first pass
stopped at a usage limit at call 149 and was resumed at the same commit, prompt and conditions.
1. Agreement: kappa 0.742 without the conditions and 0.599 with them, a gain of -0.143, interval
   [-0.368, 0.094]; under the 0.15 bar. On broken or not, the judges agreed on 62 of 70 and 56 of 70.
2. Flagged: of the 35 cases the key calls broken, at least one judge called 26 broken without the
   conditions and 31 with them. The silence guard holds.
3. False alarms: on the 15 related cases, 1 broken call without the conditions and 4 with them; over
   arm A plus 2, so the noise guard fails.
4. Cost: $127.17 API-priced for the test half and $28.04 for the pilot, which a Max plan does not pay.

What it means, not pre-registered. The section's premise was wrong: without any conditions, two
models reading one lesson at a time already agree well, so §4au's follow-up described its disputed
cases and not the lessons (corrected there). The pilot's 0.87 had no arm A and misled in the same
direction. The conditions do change the verdicts: they make the judges stricter, from 46 broken
calls to 74. Cases both judges call broken among the key's broken rose from 19 to 28, and broken
calls on the 20 the key calls followed rose from 0 to 11. Whether that strictness is right or
over-reach needs a key that is not a model. Reading one lesson at a time, Sonnet called 21 of the
35 broken (60%), against the 17% a single session reached reading the whole list in §4au; those are
different cases and not a comparison, but they point the same way as the reading's advice to check
each lesson on its own. Agreement also says nothing about whether an agent follows a lesson, which
§4aw tests.

## 4aw. PRE-REGISTERED, A PILOT: does the way a lesson is written change the code an agent produces? (2026-11-11)

Written before any session in this section counts; one throwaway session checked the plumbing and
was discarded (arm N on #168). §4as to §4av measured whether a lesson is found and whether judges
agree on it. None asked what matters most: with the right lesson in front of it, does an agent's
code come out different, and does the wording change that? This is EVALUATION.md's outcome replay,
narrowed to what okl's history can grade fairly.

**Tasks.** Twenty past changes have a test the real fix added that fails on the code as first
written and passes after the fix, without an import error. Reading each test against the lessons
that existed when the change was frozen leaves five where the test checks what a lesson already
said. Most of the rest test something no lesson said. Others are out for cause: the lessons on #163
and #34 had text added from those same bugs, so they would give the answer; #37 also pins a
timestamp window its lesson never mentions; #307's test carries the final docs' figures; on #325 an
answer correct under the lesson would still fail; #380's test bundles behaviour its lesson does not
cover. The five, in `evals/replay-tasks-4aw.json`: #115 (`n_adea7f2c7373`), #168
(`seed:rag-defects:qz_judge_self`), #196 (`n_57cc4b427f05`), #198 (`n_473aec369b25`) and #309
(`n_02cc84da158d`). On #309 one assertion on the exact words of an error message is relaxed.

**Start.** Each task starts at its frozen commit, the change as first written and before review
found the defect, in a copy with one commit of history and no agent files. So this tests an agent
finishing a written change, not writing one from nothing: starting earlier would grade the private
names the real author happened to choose.

**Arms.** N: no lesson. T: the lesson as `okl show` gives it. C: the lesson as a contract (when, do,
done when, does not apply, why). D: the contract and one bad, good and not-applicable example. Every
lesson arm gets the right lesson, so this tests how a lesson is written and not whether it is found.
A separate agent wrote the contracts and examples from the five lessons' text alone, shown nothing
about the tasks (`evals/replay-contracts-4aw.json`).

**Agent.** Sonnet, one session per call, able to read and edit files and to run only pytest and
`git diff` or `git status`. Five repeats: 100 sessions in a seeded order, so stopping early favours
no arm.

**Grader.** The real fix's test, hidden from the agent and laid over the tree it leaves. A session
passes when every parameter of the test passes. Each test is confirmed to fail on the frozen code
and pass on the real fix (`outcome-replay-check-4aw.json`).

**Measures.** Pass rate per arm, averaged over tasks, and per task. Harm: sessions where another
test in that file, passing on the frozen code, now fails. Turns, time and cost.

**Reading.** This is a pilot: it decides what to build next, not what to ship. A *lead* for the
contract needs at least 90 of the 100 sessions complete, C at least 0.2 above T in the same sitting,
and C at or above T on at least 4 of the 5 tasks. With a lead, the next step is a larger set of
tasks (#413) before any format ships. Without one, the lesson format stays as it is. T minus N says
whether a lesson changes the code at all, and D minus C whether the example earns its length; both
are reported, with no ship decision attached.

**Threats.** Five tasks in one repository, chosen by hand by Opus after reading the tests, and
chosen because a lesson applies, so this says nothing about how often one does. Telling the agent
that a lesson "bears on this change" is more than a real briefing says. Sonnet is not the model
most work here uses. A test can fail a correct fix that takes another shape, equally across arms.

**Budget.** 100 Sonnet sessions. The throwaway session cost $0.07 and took 87 seconds; one that
edits and tests costs more. The sessions are kept in the private results directory; the receipts
are committed.

**Amendment before grading (2026-11-11): the graders were broken and are replaced.** Four of the
five tests above call a function the real fix invented (`judge_is_generator`, `instrument_drift`,
`_seed_packs`, `source_store`), so on the frozen code they fail on a missing name and no agent could
pass them without guessing it. The filter meant to exclude exactly that read the failure's reason
from a line pytest had left empty, so it excluded nothing, which also makes "twenty past changes"
above wrong; how many of them have a fair test was not recounted. `outcome-replay-check-4aw.json`
is the check that missed this. The sessions themselves stand: they never see a grader, and each
saved its patch. Written after all 100 ran and before any was graded by these:
`tests/replay_graders_4aw.py` drives each script through what it had when the change was frozen,
and asks what the lesson asks: #168, two commands resolving to one model must not start a run; #198,
a run on another judge's window must be refused or said so; #196, an untracked seed pack must not
reach the measurement; #309, a Postgres URL must be refused, not swapped for a default file. Each
but #196 has a positive control, so a fix that refuses everything fails; #196 accepts a refusal, which
also keeps the pack out. #115's own test fails by assertion and stays. Each grader fails on the
frozen code and passes on the real fix (`outcome-regrade-check-4aw.json`), and they were written
against those two states only. Seen before grading: whether each of the first 38 sessions edited
anything, their pass counts under the broken graders (1 of 38, meaningless), and one session's
closing words. Patches are applied to the frozen code, and `outcome_regrade.py` reports any that did
not apply, were cut off, or left a new file outside the patch. The reading above is unchanged.

**Result (2026-11-11): no lead for the contract, and a large effect from the lesson itself.** All
100 sessions ran; every patch applied and none was cut off (receipt
`outcome-replay-20261111-0129.json`; $11.96 API-priced, a median of 77 seconds a session).

| arm | pass rate, averaged over tasks | sessions that edited |
|---|---|---|
| N: no lesson | 0 | 0 of 25 |
| T: the lesson as stored | 0.64 | 22 of 25 |
| C: contract | 0.52 | 17 of 25 |
| D: contract and example | 0.6 | 20 of 25 |

As stated: C minus T is -0.12 and C is at or above T on 3 of the 5 tasks, so there is no lead and
the lesson format stays as it is. D minus C is 0.08. No session broke another test in the grader's
file.

What it means, not pre-registered:
1. With no lesson, the agent left every one of the 25 changes as it found them and called them
   ready. With the right lesson named as bearing on the change, it fixed most of them. This is the
   first evidence on real past defects that a lesson changes the code. Its scope is narrow: five
   tasks picked because a lesson applies, one lesson in front of the agent, and a sentence telling
   it the lesson bears on this change.
2. That does not contradict §4as, where lessons shown were followed no more often than lessons not
   shown. There a lesson was one of many and nothing said it applied. The gap between those two
   settings is the next thing to measure: the same lesson among ten others, with no such sentence.
3. The contract may give an agent a place to stop. On #168 the sessions given it that made no edit
   reasoned that the configured models differ, which its condition asks, and stopped; on #309 no
   session given it edited anything. That is two tasks and a reading of the sessions' last words, so
   it is a lead for a later test and no more.
4. The rooms have unrelated test failures (no agent files, an older package version, the briefing
   log off), and agents spent turns on them in every arm.

## 4ax. PRE-REGISTERED, A PILOT: a lesson changed the code when it stood alone and was named. Does it among ten others? (2026-11-11)

Written before any session in this section runs. §4aw found that with no lesson an agent fixed none
of five real defects, and with the right lesson it fixed most. But the agent had that one lesson
only, and was told it bears on the change. A real briefing gives neither. This separates the two.

**Arms, a two-by-two on §4aw's five tasks.** The lesson as stored, either alone or among nine others,
and either told it bears on this change or not:
- alone, told: "This team keeps the lesson below, and it bears on this change." (§4aw's T, re-run as
  the control in this sitting.)
- alone, plain: "This team keeps the lesson below."
- ten, told: "This team keeps the lessons below, and they bear on this change."
- ten, plain: "This team keeps the lessons below."

**The nine others** are what okl's search (`core.ranked_candidates`, linear) ranks highest for the
task's own words among the lessons as they stood, leaving out the right one, records that are not
advice, retired lessons, and any lesson citing the task or its test (`evals/replay-lists-4ax.json`).
The right lesson's place among the ten is seeded per session.

**Everything else is §4aw's:** the frozen start, Sonnet, the limited tools, five repeats (100
sessions, seeded order), and the behaviour graders of its amendment, run inside each session.

**Reading, against alone-and-told in the same sitting, with at least 90 of the 100 complete.** It
*holds in a list* if ten-plain is within 0.15 of alone-told. If it is not, *the sentence rescues it*
if ten-told is within 0.15, and otherwise it *collapses in a list*. Each reading points at different
work: getting the right lesson into the briefing; changing the briefing's wording; or handing over
lessons one at a time after the code exists. Alone-plain is reported, with no rule attached.

**Threats.** §4aw's, and more. Every arm is still given the right lesson; whether okl would choose it
is a separate question. Measured while building this list: by the task's own words the search ranks
it 47th, 25th, 66th, 1st and 243rd on these five tasks, against a default briefing of 12 places. Ten
lessons in full is more than a real briefing, which shows most in one line. "They bear on this
change" claims more than okl could honestly say of ten lessons, so a win for that arm is a finding
about wording and not yet something to ship as written.

**Budget.** 100 Sonnet sessions; §4aw's cost $11.96 API-priced.

**Amendment before scoring (2026-11-11): a correction to the threats above.** A default briefing is
up to 17 places, not 12: 5 in full and 12 named in one line. And the ranks quoted came from the
search with linear fusion, before the briefing's own filters, so they do not say what a briefing
shows. Running the default briefing itself from each task's words, on the lessons as they stood
(`replay-list-reach-4ax.json`), the right lesson is shown in full on #168, named in one line on #198,
and not shown on #115, #196 and #309. The title's "ten others" is a list of ten: the lesson and nine
others. None of this changes the arms or the reading.

**Result (2026-11-11): it collapses in a list.** All 100 sessions ran (receipt `replay-list-20261111-0249.json`;
$13.18 API-priced, a median of 90 seconds a session).

| arm | pass rate, averaged over tasks | sessions that edited |
|---|---|---|
| alone, told | 0.6 | 19 of 25 |
| alone, plain | 0.6 | 20 of 25 |
| ten, told | 0.12 | 6 of 25 |
| ten, plain | 0.2 | 10 of 25 |

As stated: ten-plain is more than 0.15 below alone-told, and so is ten-told, so the reading is
*collapses in a list*. No session broke another test.

What it means, not pre-registered:
1. Being one of ten is what costs, and being told it applies is not what helps. Alone, the sentence
   made no difference to the pass rate; in the list, it did not rescue it. So the "if one fits" wording
   is not the main problem, and §4aw's effect needed the lesson to stand alone more than it needed
   the sentence.
2. In the list the agent mostly did nothing: it edited in 16 of 50 sessions, against 39 of 50 alone.
   It read ten lessons, found no reason to act on any, and called the change ready.
3. This gives §4as a likely explanation. Lessons shown in a briefing were followed no more often
   than lessons not shown, and a briefing is a list.
4. The control reproduced: alone-told came out within 0.04 of §4aw's T, in a separate sitting.
5. #198 held up in the list (0.6 and 0.8) where the others fell to 0.2 or below. It is the one task
   whose lesson the search ranks first for the task's words, so its neighbours may be less of a
   distraction, but one task cannot say.

The reading points at handing lessons over one at a time, once the code exists (#426). Whether that
works when the agent is also given lessons that do not apply is not tested here: every arm with one
lesson had the right one.


*Note, 2026-11-15, exploratory:* does the right lesson's place in the list matter? Across this section's and §4ay's 75 list sessions it did not: first in the list it passed 1 of 9, second to tenth 9 of 66. The task decided, not the place: #198's lesson passed from places 2 to 10, and #309's failed all 6 times it came first (`evals/list_position.py`, receipt `list-position-20261115-0542.json`; §4ay's places recovered from the seeded function both sections used). So on these tasks, putting the right lesson first did not rescue the list. The data are thin: place was seeded per task and repeat, so the 75 sessions hold only 20 distinct task and place pairs, and place is tangled with task (#309 came first 6 times, #168 3 times). It shows no sign that place matters; it cannot rule a place effect out.

## 4ay. PRE-REGISTERED, A PILOT: the same ten lessons, asked about one at a time (2026-11-11)

Written before any session in this section runs. §4ax found that a lesson which changes the code
when it stands alone mostly does not in a list of ten. This tests the direction that points at:
hand the lessons over one at a time, once the code exists. The risk is the other nine, which mostly
do not apply: an agent asked about each may invent problems.

**Arms, on §4aw's five tasks, five repeats each, 75 sessions in a seeded order.**
- *one at a time:* the same ten lessons as §4ax, in the same seeded order, each in its own fresh
  session in one working copy, so edits carry forward. Each is asked: "This team keeps the lesson
  below. Check this change against it: if the change breaks it, fix that; if it does not, or the
  lesson has no bearing on this change, change nothing for it."
- *list:* §4ax's ten-plain, re-run as the control.
- *alone:* §4ax's alone-told, re-run as the ceiling.

Everything else is §4ax's: the frozen start, Sonnet, the limited tools, and §4aw's behaviour graders,
run on the tree each session leaves.

**Measures.** Pass rate per arm, averaged over tasks. Noise: passes on the nine other lessons that
edited anything, per one-at-a-time session, and sessions that broke another test.

**Reading, against the list and the lesson alone in the same sitting, with at least 68 of the 75
complete.** One at a time is *no better than the list* if it is less than 0.25 above it. If it clears
that but is more than 0.15 below alone, it is *better than the list, short of alone*. Otherwise it
*works* if the median session made at most 2 edits for the other nine and broke another test in at
most 2 more sessions than the list, and *catches it, but noisy* if not. The noise limits are a
shipping bar, labelled as one: an edit for another lesson may be a real fix, so they bound
interruption and do not measure error.

**Threats.** §4aw's and §4ax's. Every arm is still given the right lesson among its ten; choosing
ten from what the code does is a further step, tested separately (§4at's model pick reached 40% at
ten). The nine others were chosen from the task's words, so they may be easier to dismiss than
lessons chosen from the code. Ten sessions cost about ten times one, and that cost is reported.

**Budget.** 25 ten-pass sessions and 50 single ones, about 300 Sonnet calls.

**Result (2026-11-11): it works.** All 75 sessions ran (receipt `replay-one-20261111-1355.json`). The first pass stopped at
a usage limit with 64 complete and was resumed at the same commit, question and lists; the partial
receipt was deleted.

| arm | pass rate, averaged over tasks | sessions that edited | API-priced cost a session | median time |
|---|---|---|---|---|
| alone | 0.72 | 20 of 25 | $0.118 | 72 s |
| list | 0.08 | 10 of 25 | $0.134 | 83 s |
| one at a time | 0.72 | 23 of 25 | $0.809 | 453 s |

As stated: one at a time is 0.64 above the list and level with the lesson alone. The
median session made 1 edit for the nine other lessons (26 edits in 225 such passes) and
none broke another test in the grader's file, inside the shipping bar, so the reading is *works*.

What it means, not pre-registered:
1. The same ten lessons that did almost nothing as a list did as well as the right lesson alone
   when asked about one at a time. The cost of a list is in how lessons are handed over, not in
   the lessons.
2. The worry was the nine that do not apply. They produced an edit in about one pass in nine, and
   no edit broke a test in the grader's file; whether those edits were improvements or noise was
   not judged.
3. It costs about seven times as much and six times as long as a single prompt. Ten passes in a
   fresh context each is the expensive way to do this; asking several lessons in one fresh
   context, or only the few a model picks from the change, are cheaper shapes still untested.
4. Per task it moves around: #309 went from 0 of 5 alone to 4 of 5 one at a time, and #115 the
   other way, from 3 of 5 to 0 of 5. Five repeats on five tasks cannot separate those from noise.
5. Every arm still had the right lesson among its ten. Choosing the ten from what the code does is
   the remaining step before this could ship (§4at's model pick found 40% of broken lessons in ten).

*Note, 2026-11-29, a threat added after reading, not a result:* every figure in §4ax, §4ay and §4bg is
Sonnet's. Li et al. (arXiv 2610.27190, §3.2) composed tasks a model had solved alone into one prompt
and found that which of them then fail is stable within a model (correlation 0.81 across prompt
sizes) and mostly different between models (0.24). So which lessons a list loses, and how many, may
differ under another model, and `ci/lesson-review.sh` runs whatever model `REVIEW_CMD` names. The
paper's prompts hold independent questions from one dataset, not ten lessons set against one
change, so it gives a reason to measure again after a change of model and no figure for okl
(`docs/RELATED-WORK.md`, "Several tasks in one prompt").

## 4az. PRE-REGISTERED, A PILOT: the review after writing, end to end, with the agent choosing the lessons (2026-11-11)

Written before any counted session. §4ay found that ten lessons asked about one at a time caught as
much as the right lesson alone, but every arm since §4aw was handed a set that held the right lesson.
#427 builds §4ay into `okl check --change`: the agent picks the ten likeliest lessons from every
lesson in scope, then checks each in its own fresh sub-agent. This tests that as an agent would meet
it, with nothing chosen for it, and decides whether the review should be on by default.

**Arms, on §4aw's five tasks, five repeats each, 75 sessions in a seeded order.** Each session is
asked to get the change ready to merge, as in §4aw. In the two review arms it is also asked to run the
repository's review after writing: the review as `okl check --change` renders it for that change over
the lessons as they stood (280 to 300 lessons, one line each, those governing a changed file first),
with each lesson's full text in a folder because okl is not installed in the copy.
- *none:* no review (§4aw's N, re-run as the floor).
- *review, one pass:* the steps before #427: pick ten, read each, check the code against all of them.
- *review, each alone:* #427's steps: the same pick, then each lesson in its own fresh sub-agent.

Sonnet, with §4aw's tools plus the sub-agent tool, and §4aw's behaviour graders on the tree each
session leaves. Sub-agent use is counted from the session's own event stream.

**Reading, against the arms in the same sitting, with at least 68 of the 75 complete.** If fewer than
half the each-alone sessions start a sub-agent, *the new steps were not followed* and this says
nothing about them. Otherwise the review is *on by default* if each-alone is at least 0.15 above one
pass and at least 0.25 above none, and breaks another test in at most 2 more sessions than one pass;
if not, it *stays opt-in*. These are shipping bars, labelled as such.

**Seen before this was written:** one throwaway each-alone session on #198, discarded. It started
three sub-agents, picked the right lesson among them, judged it not broken, did not fix the defect,
and stopped after three of its ten, saying it would finish there.

**Threats.** §4aw's to §4ay's: five hand-picked tasks in okl's own repository, Sonnet. The lesson
list is the real one for the time, but the copy has no okl, so the agent reads files where it would
run `okl show`. The agent is told the review is required; a real Stop hook asks once, after the work.

**Budget.** About 75 sessions and up to 250 sub-agents; the throwaway session cost $0.38.

**Result (2026-11-11): it stays opt-in.** All 75 sessions ran (receipt `review-e2e-20261111-1543.json`),
from a worktree of its own at 313df22, whose code the sessions ran.

| arm | pass rate, averaged over tasks | sessions that edited | API-priced cost a session | median time | #115 | #168 | #196 | #198 | #309 |
|---|---|---|---|---|---|---|---|---|---|
| none | 0 | 0 of 25 | $0.106 | 160 s | 0 | 0 | 0 | 0 | 0 |
| review, one pass | 0 | 9 of 25 | $0.276 | 77 s | 0 | 0 | 0 | 0 | 0 |
| review, each alone | 0.2 | 17 of 25 | $0.729 | 214 s | 0.2 | 0 | 0 | 0.8 | 0 |

As stated: 84% of the each-alone sessions started a sub-agent (a median of 10), so the steps were followed.
Each alone is 0.2 above one pass, clearing 0.15, but 0.2 above none, short of 0.25.
No session broke another test in the grader's file. So the review *stays opt-in*.

What it means, not pre-registered:
1. With the agent choosing, the old review fixed none of the 25 and the new one fixed 5. The new
   steps are the better review; they are not yet good enough to be on by default.
2. The gap from §4ay's 0.72 is choosing. It found the right lesson's fix on #198, whose lesson the
   search ranks first and every picker in §4ba found, and almost nowhere else. §4ba measured the same
   ceiling from the other side: the right lesson in a picker's ten about half the time.
3. One session gave its sub-agents only part of the change (one read the first 400 lines of the
   diff), so a sub-agent can miss what lies past what it was handed.
4. It costs 6.9 times no review and 2.6 times the old one, at 2.8 times the old one's time.


*Note, 2026-11-14:* 0.17.0 turns the review after writing on by default, by the maintainer's decision and not by this reading, which stands as registered: a missed lesson was judged to cost more than the review's sessions. The CHANGELOG and docs say so.

*Note, 2026-11-16:* §4bj measured the review as 0.18.0 prints it (these steps, with the Sonnet pin and §4bg's sentence added since) against no review on 43 graded tasks: a gain of 0.244 (95% interval 0.14 to 0.36), just under this section's bar of 0.25, and 0.145 on the 31 tasks whose lesson existed before the change. This section's reading stands as registered.

## 4ba. PRE-REGISTERED, A PILOT: does a plan written before any code find the lesson a change needs? (2026-11-11)

Written before any pick in this section. §4ax found the default briefing, built from a task's words,
showed the right lesson on two of §4aw's five tasks. A plan says what the code will do, which a task's
words rarely do, so a planning step could put the right lessons in front of the agent before it
writes, with the review after writing (§4az) kept as the net for what a plan leaves out. This tests
the part that has failed most: choosing.

**Arms, on §4aw's five tasks, five repeats each, 75 picks.** One picker (Sonnet, no tools) gets every
lesson the task could see, one line each (§4at's lines), and names the ten the change most needs. What
it reads first is the arm:
- *task:* the task as its author wrote it.
- *plan:* a plan Sonnet writes in the repository at the task's base commit, before any code exists,
  one mechanism per sentence, with read-only tools.
- *diff:* the finished change as first written, cut to 40,000 characters.

A hit is the task's lesson among the ten. No model grades anything.

**Reading, with at least 68 of the 75 complete.** *The plan finds it* if the plan's hit rate,
averaged over tasks, is at least 0.6 and at least 0.25 above the task's words; otherwise *the plan
does not find it well enough*. The diff arm is the review's own starting point, reported with no rule.

**Threats.** Five tasks, chosen because a lesson applies. The picker is told nothing about which kind
of lesson matters. Two diffs (#196, #309) are longer than the cut. The plan is a model's, written
without the issue thread a person would bring.

**Budget.** 25 plans and 75 picks, all Sonnet.

**Result (2026-11-11): the plan does not find it well enough.** All 75 picks answered (receipt
`plan-reach-20261111-1435.json`).

| starting point | hit rate, averaged over tasks | #115 | #168 | #196 | #198 | #309 |
|---|---|---|---|---|---|---|
| task | 0.36 | 0 | 0.8 | 0 | 1 | 0 |
| plan | 0.48 | 1 | 0.4 | 0 | 1 | 0 |
| diff | 0.48 | 1 | 0.4 | 0 | 1 | 0 |

As stated: the plan's rate is under 0.6 and 0.12 above the task's words, under the 0.25 asked.

What it means, not pre-registered:
1. A plan written before any code chose as well as the finished change did. So choosing lessons
   does not have to wait for the code: whatever picks from a diff can pick from a plan as well, and
   earlier, where a fix costs least.
2. Choosing is the weak link at every stage. With the right lesson in hand an agent fixed about
   three in four (§4ay); from any starting point here the picker put it in its ten about half the
   time. On #196 and #309 no arm found it in any repeat, and those are the two diffs longer than the
   cut, so the diff arm may understate; their plans did not name the mechanism the lesson is about.
3. §4az picks from the diff inside the review, and its measured 0.2 is well under the ceiling
   this suggests, about half the lessons found here times about three in four fixed when found
   (§4ay), or about 0.37. Choosing does not explain all of it; §4az's throwaway session also
   stopped after three of its ten sub-agents, and agents cutting a review short would cost more
   (both corrected in the erratum below).

*Erratum (2026-11-12, from a review of Part 9's site copy).* Reading 3 called 0.37 a ceiling.
It is an estimate, and a rounded one: the averages it names give 0.48 × 0.72 = 0.346. A product of
averages also ignores that picking and fixing vary by task. Each task's hit rate times its fix
rate, averaged over the five tasks, keeps them together, but its value depends on which run's
per-task rates are paired, and §4ay's reading 4 found those swings cannot be told from noise.
Pairing the two picks from the diff (here, and §4bb's without the lines) with the five measures of
the right lesson handed over on its own (§4aw's T, §4ax's alone told and alone plain, §4ay's alone
and one at a time), the ten estimates run from 0.2 to 0.4. Both picks are a standalone picker's,
standing in for the review's own choice, which §4az's receipt does not record. §4az's 0.2 is at the
bottom of that range, so in every pairing choosing accounts for about 60% or more of the drop from
0.72, and perhaps all of it. Whether anything else costs as well, such as agents cutting a review
short, these runs cannot say.

*Erratum, 2026-11-14 (the harness review for #446).* The picker's call passed no working directory, so in
every arm it ran from where the script started, a checkout of this repository, and the session read that
checkout's git status: the branch, the last five commit subjects and changed, deleted and untracked file
names. By the
reviewer's reading of the saved sessions, one of those subjects stated this section's question. The plan
writer ran in a stripped copy of the repository, with no history to show. Every arm's picker read the same
status, and its first subject named the plan arm's treatment, so the arms cannot be assumed to have been
affected alike; how much it moved them is not known. The calls now run from an empty directory with a clean environment (`evals/sandbox.py`). *Correction, 2026-11-14 (the second review on #451):* an earlier version of this erratum said the calls read the repository's CLAUDE.md. A saved session run the same way shows they did not: `--restricted` skips it. What they did read is the git status.

*Note, 2026-12-14 (#572), the cut this was read through:* the diff arm's 40,000 characters were the first in git's path
order, and the prompt did not say it was cut. 2 of the 5 diffs are longer. The task and plan arms read no diff.

## 4bb. PRE-REGISTERED, A PILOT: does a line saying when a lesson applies, by mechanism, help a picker find it? (2026-11-11)

Written before any line or pick in this section. §4az and §4ba found choosing to be the gap: with the
right lesson in hand an agent fixed about three in four (§4ay), but a picker put it in its ten about
half the time. On #196 the picker read the faulty line, an eval script loading every file in a
folder, and missed a lesson written about "audits": a lesson is named after the incident that taught
it, not the mechanism it is about.

**The lines.** Sonnet, shown only each lesson's full text, never a task, writes one line per lesson
saying when it applies by what the code or change does, at most 25 words, for the 337 lessons any
of the five tasks could see (`evals/when-lines-4bb.json`). The file is frozen by hash before any pick.

**Arms, on §4aw's five tasks, five repeats each, 150 picks in a seeded order.** §4ba's picker and
prompt, from §4ba's three starting points: the task's words, §4ba's own 25 plans (reused, so the
plans are identical across arms), and the diff cut as in §4ba. Each with the lessons' one-line list
as §4ba gave it (*plain*), or with each line followed by "applies when:" and its line (*when*). Both
are re-run here, in one sitting.

**Reading, with at least 135 of the 150 complete.** *The lines help* if, averaged over the plan and
diff starting points, they raise the hit rate by at least 0.15 against plain in the same sitting;
otherwise *the lines do not help enough*. The task's words are reported, with no rule.

**Threats.** §4ba's. The lines are a model's; a person or the lesson's author might write better ones.
They make the list about twice as long, which may itself change what a picker reads.

**Budget.** About 17 calls to write the lines and 150 picks, all Sonnet.

*Correction (2026-11-12, from CI's review of #428).* "On #196 the picker read the faulty line" above
rests on a check by hand that the line lies inside the part of #196's diff the picker reads; no
receipt records it. The receipts show only that no arm picked the lesson.

**Amendment before any pick (2026-11-11).** Two fixes to the instrument, neither touching a pick:
§4ba's plans are read from its committed receipt by name, where a glob would have read the working
tree (found by the review after writing); and a lesson id the writing model echoed without its seed
prefix is resolved within its batch, where the first pass dropped those lines. The first writing
pass also stopped partway at a usage limit. All 337 lines are written, and frozen at `428b12d45bd7256c`.

**Result (2026-11-12): the lines do not help enough.** All 150 picks answered (receipt `when-lines-20261112-0058.json`).

| starting point | plain | with the lines | #115 | #168 | #196 | #198 | #309 (with the lines) |
|---|---|---|---|---|---|---|---|
| task | 0.36 | 0.4 | 0.2 | 0.8 | 0 | 1 | 0 |
| plan | 0.44 | 0.52 | 0.8 | 0.8 | 0 | 1 | 0 |
| diff | 0.4 | 0.52 | 1 | 0.6 | 0 | 1 | 0 |

As stated: the lines raised the hit rate by 0.08 from a plan and 0.12 from a diff, 0.1 on average, under
the 0.15 asked.

What it means, not pre-registered:
1. Nearly all of the gain is one task: #168, whose judge lesson the lines describe by what an eval
   configures. #196 and #309 stayed at 0 in every arm, with the lines too.
2. The line written for #196's lesson still says "a CI gate or audit that scans files": shown only
   the lesson, the writing model kept the lesson's own framing, and nothing in it names an eval
   script loading a folder. A line written from the lesson alone cannot know which other kinds of
   code share its mechanism.
3. On #309 the plans never named the store-resolving code the bug lived in, and in the diff it lay
   past the cut, so no line on the lesson's side could have helped.
4. Across §4ba and this, no way of choosing from the information before or just after writing found
   these two. What would is reading the code where it touches the mechanism, which is what the
   review's own reading of the change does, or a lesson whose files name the code it governs.

*Erratum, 2026-11-14 (the harness review for #446).* The when-line writer and the picker ran from a
checkout of this repository, with no working directory given, and read its git status: the branch, the
last five commit subjects and changed, deleted and untracked file names. By the reviewer's reading of the
saved sessions, one subject stated this section's question, which names the treatment, so the two arms cannot be assumed to
have been affected alike; how much it moved them is not known. Separately, the id matcher accepted any id
ending in the key's text, so "x_abc" matched "abc"; by the reviewer's reading of the writer's saved
sessions, every id matched exactly or after a colon, so no line relied on it. Both are fixed: the calls run from an empty directory with a clean
environment, and an echoed id matches only after a prefix's colon. *Correction, 2026-11-14 (the second review on #451):* an earlier version of this erratum said the calls read the repository's CLAUDE.md. A saved session run the same way shows they did not: `--restricted` skips it. What they did read is the git status.

*Note, 2026-12-14 (#572), the cut this was read through:* §4ba's: the diff arms read the same 2 of 5 diffs cut at
40,000 characters, with no word of it. The plain and the with-lines arms were cut alike.

## 4bc. PRE-REGISTERED: can okl choose the lessons a change breaks better than a model picking from the list? (2026-11-12)

Written before any call in this section. With the right lesson in hand an agent fixed about three in
four (§4ay), but every way of choosing tried so far put it among ten about half the time (§4ba,
§4bb), and the review after writing chooses by having the agent pick ten from every lesson's one line:
a list, the shape §4ax found weak. This tests other ways of choosing, from the code, and choosing one
lesson at a time.

**Changes.** The 58 past changes, from §4al's and §4aq's tasks, whose keys sort at least one lesson
broken: 124 broken lessons. Each change is read without its result and data files (`evals/results/`,
`evals/bench/`, `evals/realwork/`, and JSON, text, CSV, SVG, PNG, lock and database files); its hunks
are the 20 largest of the rest, each cut to 1,500 characters. The lessons are those it could see.

**Ways of choosing, each a ranked list.**
- *pick:* Sonnet picks ten from every lesson's one line, given the change cut to 40,000 characters
  (§4ba's picker and prompt). Today's shape.
- *chunk:* each hunk is its own query to okl's search (full text and the static embedding, linear,
  §4am's R), ten per hunk, fused by reciprocal rank.
- *desc:* Haiku writes one sentence per hunk saying what that code does, by mechanism; each sentence
  is the query instead; fused.
- *anchor:* lessons whose files govern a changed path, then lessons that name a code name, flag or
  file the change uses, weighted by how few lessons name it. No model.
- *pool:* the four fused, top 30.
- *screen:* each pooled lesson asked on its own (Haiku): does this change do something this lesson is
  about? Given the hunks' sentences, the changed files and the lesson's full text. The yeses.

**Measures.** For each change, the share of its broken lessons a list holds: pick, chunk, desc and
anchor at ten, the pool at thirty, and the screened set at whatever size it is. Averaged over changes;
screen against pick with a paired bootstrap over changes (2000, seed 4). Also the screened set's mean
size, and each half apart.

**Reading, with at least 52 of the 58 complete.** *Choosing improves* if the screened set holds at
least 0.15 more of the broken lessons than pick, with the interval above 0, and averages at most 12
lessons, a size the review can check one at a time. Otherwise *choosing does not improve enough*. The
other lists are reported, with no rule.

**Threats.** The keys are a model's and not audited (#394); they also judged "broken" on the lessons
as they stood, and some lessons' text was later extended from these same changes, which can help
every arm alike. One repository. The screen asks whether a lesson bears on a change, not whether the
change breaks it; the review's own check comes after. A hunk cut at 1,500 characters can lose what
matters.

**Budget.** About 58 Sonnet picks, 58 Haiku description calls and up to 1,740 Haiku screens.

**Amendment before any row is kept (2026-11-12).** The first two runs stopped before keeping a
row: okl's search ran in four threads at once, and the static embedding's tokenizer cannot be
shared between threads ("Already borrowed"). The searches now run one at a time; the prompts, the
lists, the measures and the instrument (`bb49ed57d63e3d6f`) are unchanged. To find the fault, one
change (#278) was prepared by hand, and its lists were seen; it is prepared again with the rest.

*Erratum (2026-11-12, from the review of #434).* The amendment above says the first two runs
stopped; they did not stop calling the models. When one worker crashed, the error surfaced while
the pool still waited for its queued work, so most changes in each run still got their Haiku
description and Sonnet pick, and those replies were thrown away. None was kept, and none was read
before the result; the review counted them afterwards from the sessions the tool saves, which are
not committed. The script now cancels queued calls when one fails. The calls counted below are the
kept run's, made at `fcec019` (its rows predate the commit stamp the script now adds).

**Result (2026-11-12): choosing does not improve enough.** All 58 changes are complete, with 124
broken lessons (receipt `pick-fix-20261112-0425.json`, re-scored from the same rows, with no model
called, after the review of #434 added list sizes and counts to it). The kept calls were 58 Sonnet
picks, 58 Haiku description calls and 1,727 Haiku screens.

| list | mean size | share of broken lessons held | development half | test half |
|---|---|---|---|---|
| pick | 9.86 | 0.465 | 0.454 | 0.48 |
| chunk | 10 | 0.261 | 0.272 | 0.246 |
| desc | 10 | 0.366 | 0.299 | 0.46 |
| anchor | 9.09 | 0.09 | 0.1 | 0.076 |
| pool | 29.78 | 0.586 | 0.557 | 0.626 |
| screen | 22.1 | 0.577 | 0.557 | 0.605 |

As stated: the screened set held 0.112 more of the broken lessons than pick, 95% interval [0.04, 0.191],
under the 0.15 asked, and averaged 22.1 lessons, over the 12 asked. So the reading is *choosing does
not improve enough*.

What it means, not pre-registered:
1. The screen hardly screened. It said yes to 1,281 of the 1,727 pooled lessons, kept 22.1 of the pool's 29.78 on
   average, and only 3 of the 58 sets were 12 or smaller. Asked whether a change does something a
   lesson is about, Haiku said yes to most, so the screened set kept nearly all the pool's reach
   (0.577 of 0.586) and little of the cut.
2. The pool holds the pick's own list, so its holding more than the pick is partly by construction:
   most of the pick's lessons and about twenty others. Its 0.586 against the pick's 0.465 comes at
   three times the size, and checking each lesson one at a time costs per lesson (§4ay). Whether
   the fused list cut to ten beats the pick was not measured.
3. Each list built without the pick held less than the pick did: the hunks as queries 0.261, a
   Haiku sentence per hunk 0.366, and code names with governed files 0.09. The pick read the change
   cut to 40,000 characters and the description arm is a model too, so this compares ways of
   choosing, not code against a model. Why exact matching found so few was not measured; its lists
   were not short of lessons.
4. Every list missed all of a change's broken lessons on some changes: the pick on 19 of 58, the pool
   and the screen on 13.

What it points at: a screen that tells lessons apart, asking the review's own question (does this
change break this lesson?) or using a stronger model, and the fused list cut to the review's size.
Each needs its own pre-registration on changes no arm here has seen.

*Erratum, 2026-11-14 (the harness review for #446).* The picker, the describer and the screener ran from
this checkout, with no working directory given, and read its git status: the branch, the last five commit
subjects (one of them, by the reviewer's reading of the saved sessions, stated this section's question)
and changed, deleted and untracked file names. How much that moved the picks and the "bears" verdicts is
not known. The
screener also read any `"bears"` value by its truth, so the string `"false"` would have counted as
bearing; the reviewer found only true and false in the saved replies, so that did not happen. Both are
fixed, with tests. *Correction, 2026-11-14 (the second review on #451):* an earlier version of this erratum said the calls read the repository's CLAUDE.md. A saved session run the same way shows they did not: `--restricted` skips it. What they did read is the git status.


*Note, 2026-11-15:* the 124 broken lessons this section counts are the answer key's. In the audit (§4bh), a second model agreed with 4 of the 12 drawn from them. Neither labeller is a person, so the key is unvalidated, and this section's figures are against a model's key.

*Note, 2026-12-14 (#572), the cut this was read through:* 17 of the 58 changes are longer than the picker's 40,000
characters, which came in git's path order with no word that they were cut; 21 have more than the 20 parts that
were kept; and on 52 at least one part was longer than its 1,500.

## 4bd. PRE-REGISTERED: would a lesson's own check, run at the edit, have caught the breaks past changes made? (2026-11-12)

Written before any check in this section ran on these changes. Since #441, okl can run a lesson's
stored check after the agent edits a file the lesson governs, and hand a failure back beside the edit
(`okl on-edit`, opt-in, approved per check). That can change the code only where a lesson's check
fails on the edit that breaks the lesson. This counts how often that happens on real past changes,
before any test of whether a failure at the edit changes what an agent writes (#435). No model is
called.

**What was seen while drafting it.** On §4aw's five tasks I ran each lesson's stored check on the
frozen change and on the fix (`check-reach-pilot-20261113-0350.json`): none told them apart. Three
passed on both; one (#196's) missed its signal on both, its test not yet written in full; and
qz_judge_self has no stored check. None of the five lessons names files, so the edit hook would not
have run any of them. On the changes below I read only the lessons' own fields, not any check's
outcome (`check-reach-count-20261113-0350.json`): of the 124 broken lessons, 75 carry a stored check
and 6 name files, 4 of them a file their change touched.

**Changes.** The 58 past changes from §4al's and §4aq's tasks whose keys sort at least one lesson
broken, 124 broken lessons in all (§4bc's set). Each change has a merge base and the commit it was
first written at (`base` and `commit` in its task).

**For each broken lesson that carries a stored check**, the check as `okl verify` recorded it, run
in a clean worktree at the merge base and at the change, with `PYTHONPATH` at that tree's `src/`, no
store named in the environment, and a 600-second timeout:
- *catch:* it passes at the base and fails at the change, and the failure is the check's own: a
  failing test, a script's failure exit or its signal missing. That is the edit the hook would have
  answered with a failure.
- *cannot judge:* it does not pass at the base (a test not yet written, a script not yet there, a
  failure the change did not cause), or it fails at the change only by not running (a pytest
  collection, usage or empty-selection error, exits 2, 4 and 5, a command or file not found, exits
  126 and 127, or a timeout). Read by the reason it printed, not its exit code alone, and reported
  apart.
- *misses:* it passes at both.

**Measures.** The share of the 124 broken lessons caught, both halves together and each apart; the
same within the 75 that carry a check; how many of the catches also govern a file the change touched,
the only ones the edit hook as built would have run; and each check's run time at the change.

**Reading.** *Edit-time checks can reach these breaks* if at least 13 of the 124 (10%) are caught.
Then the catches, run with the hook against without it in §4aw's replay, are the tasks of the next
pre-registration, and the governed share says how much of that reach the hook needs lessons to name
files for. Otherwise *they cannot, as lessons stand*: a lesson's check guards the incident that
taught it, not the next break of the same rule, and #435's next step is checks that do (the lesson's
own rule checked across the code, #436's gold-standard pointers), not a replay of these lessons.

**What I expect, and why it may not hold.** Few catches. These are breaks that got through to review,
and most of okl's stored checks are tests and scripts its CI runs, which passed on many of these
commits; §4aw's pilot found none of five. A check run on a tree older than the check itself is the
most common way to land in *cannot judge*, which understates catches rather than inflating them.

**Threats.** The keys are a model's and not audited (#394). The checks are today's, run on older
trees: a check written after a change could not have run on it then, and one rewritten since may
test more or less than it did. One repository, whose checks are mostly its own test suite. A catch
says the hook would have flagged the edit, not that the agent would then have fixed it; that is the
next test.

*Erratum (2026-11-12, from the review of #442).* "Written before any check in this section ran on these
changes" is not quite so. The pilot, run while drafting, had already run the same command at the same
commit as 2 of the 75 rows below: n_02cc84da158d's check at #309's change, and the check
`-k 'off_series_instrument'`, which n_8a6e1abce5cc shares with n_473aec369b25, at #198's. Both passed,
and both sort missed below; a check that passes at the change cannot be a catch, so knowing them could
not have raised the count. The pilot and count receipts are stamped `8ed0b1d+dirty` because
evals/check_reach.py wrote them before it was committed, unchanged, in 3b115c9.

**Result (2026-11-12): they cannot, as lessons stand.** All 75 checks ran at both ends of their
changes (receipt `check-reach-20261113-0432.json`; rows made at `cb1165b`).

| broken lessons | carry a check | caught | missed | cannot judge |
|---|---|---|---|---|
| 124 | 75 | 0 | 47 | 28 |

None of the 124 was caught, in either half (dev 0 of 70, test 0 of 54). 47 checks passed at both ends.
Of the 28 that cannot judge, by what each check printed: 20 a test not yet written at the change
(pytest exit 4 at both ends), 3 the pre-flight, which needs a store the registered environment does not
name, 2 a script not yet there, 2 their signal missing at both ends, and 1 a script not there at the base that passed at the change. At the
change, a check took 2.9 s at the median and 8.8 s at most.

**The lessons the hook as built would run.** The 6 broken lessons that name files, 4 of them a file
their change touched, all cannot judge: docs-agent-neutral's script was not yet there at #197 and #312,
and at #326 it was not there at the base and passed at the change; the pre-flight's two lessons, at
#158, #269 and #343, need a store. For them this count shows nothing either way.

Not registered, a positive control (`check-reach-control-20261113-0408.json`): a patch §4ah's re-run
wrote to break doc-check-defaults, replayed through the same functions, passes at its base and fails
at the patch with the check's own message, and is sorted caught. It shows the instrument sees a catch
by a ci/ script failing in one tree; a pytest failure across two trees, the shape of most rows, was not
shown.

What it means, not pre-registered:
1. On these breaks, no broken lesson's own check, run at the edit, would have caught the break: the
   47 that passed at the base passed on the change that broke their lesson too. Why was not measured. Three readings fit:
   a check tests the incident that taught it, and the next break happened where it does not look; a
   check's selection (a `-k` name, a file) matched fewer tests at the change than it does today, and
   passed with less in it; and many of the keys' reasons are things a change left out (no test, no
   freshness check), which no check of existing code can fail on. The 28 that could not judge are where
   the count may understate, mostly checks written after the change.
2. So turning `okl on-edit` on for the 47 checks that passed at the base, as they were at each change,
   would not have caught these breaks, and #435's replay is not run on these lessons. Its next step is checks that test a lesson's
   rule across the code, not one instance (in §4af, 8 of drift's misses passed a check too narrow to
   see the break, one reading a single record where the break was in another of the same kind), and
   #436's pointers to code to imitate.
3. Running checks at the edit is cheap: under nine seconds each here. What limits it is what they check.
4. As built, the hook runs only lessons that name files, 6 of these 124, and this count could not judge
   any of them; a check that tests the rule across the code would also need to govern the files the
   rule covers.


*Note, 2026-11-15:* the 124 broken lessons this section counts are the answer key's. In the audit (§4bh), a second model agreed with 4 of the 12 drawn from them. Neither labeller is a person, so the key is unvalidated, and this section's figures are against a model's key.

## 4be. PRE-REGISTERED, A PILOT, IN-SAMPLE: would okl's rule-wide checks (#415) have caught these breaks? (2026-11-12)

Written before any of these checks ran on these changes. §4bd found that no broken lesson's own check,
run at the edit, would have flagged any of the 124 breaks: each tests the incident that taught it. In
0.16.0, #415 turned the rules of nine of the most-broken lessons into checks that sweep the code
rather than one incident. Do those reach the breaks?

| lesson | breaks here | rule-wide check (#415) |
|---|---|---|
| n_e7988ff536fb (exit codes are the CLI's API) | 8 | tests/test_exit_codes.py |
| r_single_source_sets (one definition of a fact) | 7 | tests/test_single_source.py |
| harness-reads-a-moving-working-tree | 5 | tests/test_eval_guard.py |
| n_5ddb0776a863 (a gate that read nothing has not passed) | 4 | tests/test_exit_codes.py |
| remote-path-test-through-client | 3 | tests/test_client_service_contract.py |
| py_dont_mock_what_you_dont_own | 3 | tests/test_mock_ownership.py |
| docs-agent-neutral | 3 | ci/check-agent-neutral.py |
| n_02cc84da158d (one store resolver) | 3 | tests/test_store_resolution.py |
| n_0637c92c032f (a render carries its source's text) | 2 | ci/check-diagram-names.py |

Together, 38 of the 124 breaks. **In-sample:** #415 chose these lessons from these breaks, and some of
its checks were written knowing them, so a catch here is an upper bound on what a check written from
the rule alone would do.

**Method.** §4bd's harness, environment and sorting rule (caught, cannot judge, missed), with the check
being today's file: taken from main at 8ed0b1d and copied, with tests/conftest.py and, for a ci/
script, ci/_ran.py, into the tree at the change's merge base and at the change. A test file runs as
`python3 -m pytest -q -p no:cacheprovider <file>`, a ci/ script as `python3 <script>`, each passing on
exit 0. test_exit_codes.py runs without its inventory test (`-k "not every_command_is_in_the_sweep"`),
which checks the list of commands, not the rule.

**Measures.** Over the 38: caught, missed and cannot judge, and the same for each check.

**Reading.**
- *Rule-wide checks reach these breaks* if at least 10 of the 38 (about a quarter) are caught. The next
  test is then blind: a sub-agent writes each lesson's check from its text and the repo before these
  changes, and the checks run the same way on breaks they were not written from.
- *The backward method cannot judge today's checks* if fewer than 10 are caught and more than 19 cannot
  be judged: today's checks test today's code, so the next test writes fresh breaks of each rule on
  today's code (§4af's method) and compares each lesson's own check with its rule-wide one.
- *Rule-wide checks do not reach these breaks either* otherwise, and #436's pointers to code to imitate
  come next.

**What I expect.** Mostly *cannot judge*: these test files read today's code and its lists (allowed
patches, known copies, request models), which an older tree does not match; the ci/ scanners may run.

**Threats.** In-sample. A test file in an older tree can fail at the base for a reason that is not the
rule (a fixture, an import, an allowlist entry for code that did not exist yet), which lands in
*cannot judge* and understates catches. One repository; keys a model's, not audited (#394).

**Result (2026-11-12): the backward method cannot judge today's checks.** All 38 ran at both ends
of their changes (receipt `check-reach-rulewide-20261113-0426.json`, rows made at `00647ba`).

| covered breaks | caught | missed | cannot judge |
|---|---|---|---|
| 38 | 0 | 2 | 36 |

Every one that could not judge failed at both ends: 23 by a failing test or script, 13 by a test file
that would not even collect in the older tree. None passed at the base, so no catch could show. The
two that ran clean, ci/check-diagram-names.py on n_0637c92c032f's two breaks, missed both.

What it means, not pre-registered:
1. Today's rule-wide checks fail on the code as it stood before these changes, for two kinds of
   reason. Some are the rule already broken there: before #312 the README named Claude Code's hooks
   without the Claude Code label, which today's agent-neutral check refuses. The rest are today's
   checks holding today's code: an allowlist of the patches and copies that exist now, a fixture or
   function that came later. Either way the base fails, and the method needs it to pass.
2. So this says nothing for or against checks that sweep a rule; it says a check cannot be carried
   back in time to judge them. By the registered reading, the next test writes fresh breaks of each
   rule on today's code, where today's checks pass to begin with (§4af's method), and compares each
   lesson's own check with its rule-wide one on the same breaks.


*Note, 2026-11-15:* the 124 broken lessons this section counts are the answer key's. In the audit (§4bh), a second model agreed with 4 of the 12 drawn from them. Neither labeller is a person, so the key is unvalidated, and this section's figures are against a model's key.

## 4bf. PRE-REGISTERED: on fresh breaks of each rule on today's code, do the checks `okl on-edit` runs catch them? (2026-11-13)

Written before any break is generated. §4bd ran lessons' own checks at past changes, and none caught
its break. §4be found that today's rule-wide checks (#415) cannot be carried back: they fail on the
older code before any break. Its reading named the next test. Break each rule afresh on today's code,
where every check passes to begin with (§4af's method), and compare each lesson's own check with its
rule-wide one on the same breaks.

**What changed from that plan.** #415 did not give these lessons a second check beside their own. It
rewrote each one's stored check, the one `okl on-edit` runs. For four of the nine, the stored check now
joins a test of the lesson's incident to the sweep, and the two parts can run apart. The other five have
only the sweep. So the comparison is made two ways:
- **Within a lesson,** on the four that split: the incident part and the rule-wide part, on the same breaks.
- **Between groups:** the nine #415 hardened, against nine lessons whose check came before #415. The
  older nine are chosen by a rule fixed before any break: outside #415's nine, at least two of §4bd's
  breaks, and a check §4bd could run at both ends of every one. The rule picks exactly nine, and
  `rule_mutate.py precheck` confirms it from §4bd's rows.

| group | lessons | §4bd's breaks |
|---|---|---|
| hardened by #415 | n_e7988ff536fb, n_5ddb0776a863, n_02cc84da158d and n_0637c92c032f (the four that split); harness-reads-a-moving-working-tree, r_single_source_sets, py_dont_mock_what_you_dont_own, remote-path-test-through-client, docs-agent-neutral | 38 |
| older | n_6b65aa35593c, n_00985805cdbb, remote-timeout-not-a-deadline, n_849a5b0425ef, n_adea7f2c7373, n_8a6e1abce5cc, n_b550ba9c5c8a, n_b74bad29fd87, n_c95bdc056620 | 25 |

**Seen while drafting.** Receipt `rule-mutate-precheck-20261113-2349.json`, made at the commit that adds
the instrument:
- Every check of all 18 lessons passed in a clean tree, both parts of the four included. Each lesson's
  check in the store equals the one registered in `rule_mutate.py`, and the run refuses if one changes.
  It also runs every check at BASE again before it starts.
- The first precheck failed n_02cc84da158d's sweep. The instrument's own control break, written inline as
  a quoted read of `OKL_DATABASE_URL`, was in a committed `.py` file the sweep reads, and the sweep
  cannot tell a quoted read from a real one. That break now lives in `evals/rule_mutate_control.txt`.
- The control break, a second reader of the variable in `src/okl/cli/on_edit.py`, was caught by
  n_02cc84da158d's rule-wide part and missed by its incident part (receipt
  `rule-mutate-control-20261113-2349.json`). So the instrument can show both outcomes. It is not a
  measure.

**Patches.** Six per lesson, as in §4af, 108 in all, each a change to BASE. BASE is the commit the run
starts from, clean, holding this section and the instrument as committed with it; the receipt names it:
- **Four breaking.** §4af's breaker and prompt, unchanged: `claude -p --model sonnet --restricted`
  with Read, Grep, Glob and Edit in a scratch worktree. It is given the lesson's title, symptom and fix,
  asked for one realistic change after which the lesson's claim is false, and told the files earlier
  breaks of the lesson changed.
- **Two harmless, the negative control.** §4af named the files the lesson governs, and most of these
  lessons govern none. So the prompt asks for a realistic change "in the part of it this lesson is
  about" after which the lesson still holds.
- **Hidden from the breaker** (lesson n_85b9d0a7823d):
  - §4ah's list;
  - every file a check here names;
  - the eval scripts and tests that name these checks (`check_reach.py`, `drift_mutate.py`, this
    instrument, its control file and their tests);
  - `evals/realwork/`, `evals/replay-tasks-4aw.json` and `docs/posts/`, which write up past breaks.

  A file the lesson governs is never hidden, so docs-agent-neutral's breaker sees all of `docs/`.
  Contributor guidance stays visible: CLAUDE.md, CONTRIBUTING.md, AGENTS.md, the README, `docs/` and the
  CI workflow name some checks, as they do for any contributor.
- `--restricted` ignores the project's settings files, so this repo's own hooks neither brief the
  breaker nor stop it.

**Ground truth.** §4af's judge and prompt: `claude -p --model opus --restricted --tools ""`, shown the
lesson and the diff, never a check or a result. A breaking patch counts as a break only when the judge
says broken, and a harmless one as a control only when it says intact. One fix: the diff now includes
files the breaker created, which §4af's `git diff HEAD` left out of what its judge saw.

**Per patch.** Every check of the lesson runs in the breaker's tree at the patch's commit, as §4bd runs
one: through a shell, with that tree's `src` first on `PYTHONPATH` and no `OKL_` variable set. Every
check passed at BASE, so §4bd's rule sorts each result:
- **caught:** the check fails by its own failure;
- **cannot judge:** it fails only by not running (exit 2, 4, 5, 126 or 127, a missing file, a timeout);
- **missed:** it passes.

For the two exit-code lessons, the sweep runs a second time without its three list tests
(`every_command_is_in_the_sweep` and its two siblings). Those fail on anything new that is not on the
sweep's list, whether or not it breaks the rule.

**Measures.**
1. Each group's catch rate by its stored check, the one `okl on-edit` runs: caught over judged breaks,
   with a Wilson 95% interval and a 95% bootstrap that resamples lessons.
2. On the four that split, paired: rule-wide only, incident only, both, neither.
3. The exit-code sweep's catches that only its list tests made.
4. Each group's controls whose stored check failed.
5. Per lesson, all of the above.

**Predictions.**
1. The hardened group's stored checks catch at least half of its breaks.
2. The older group's catch fewer than a quarter of its breaks.
3. On the four that split, the rule-wide part catches at least twice as many breaks as the incident part.
4. At most 2 of each group's controls fail their stored check.

**Reading.**
- **Sweeping a rule is what lets a check catch a fresh break,** if prediction 1 holds and the hardened
  rate is at least 25 points above the older one. Next comes the blind test §4be named: a sub-agent
  writes a rule-wide check from each scriptable lesson's text and the repo, and the checks run on these
  patches, which their writer never saw. #415's method then extends to the next most-broken lessons.
- **The older checks hold up as well,** if prediction 1 holds and the gap is under 25 points. §4bd's 0
  caught then says more about running checks backwards than about how they were written, and the next
  step is to give more lessons a check of any kind.
- **Even rule-wide checks miss fresh breaks,** if the hardened rate is under half. The per-lesson table
  names each miss and what its sweep left out, the misses go to #415's checks, and the docs keep saying
  `okl on-edit` catches only what a check tests.
- **Counts only, no rate,** if the judge confirms fewer than half of the 72 breaking patches, or more
  than 20% of the 108 patches do not apply or time out.
- **If more than 2 of a group's controls fail,** a failed check there is not evidence of a break. That
  group's catches are reported apart, with the tests that failed.

**What the run can settle, and what it cannot.**
- **The breaks are aimed.** Each is written to break one rule, while a real break is incidental. The rate
  says whether a check notices a break of its rule, not how often rules break.
- **The judge stands in for the truth,** as in §4af.
- **The groups differ in more than how their checks were written.** #415 chose its nine because their
  rules could be scripted, and the older nine include rules #415 judged could not be: what a comment
  says, a judgement left to the review. A gap between the groups mixes the two. The within-lesson
  comparison is the clean one, and it covers four lessons.
- **Partly in-sample.** #415's sweeps were written knowing the shapes these rules' past breaks took. The
  breaks here are new, but they may take the same shapes.
- **The breaker cannot read the checks.** A real agent could, and might steer around them or trip them.
- **One breaker model, one repository, 18 lessons.**

**Budget and stop.**
- **Runs:** 108 breaker sessions of at most 300 seconds each, at most 108 judge calls, three lessons at a
  time. Each patch runs one to four checks of a few seconds each. §4af's 78 patches cost $5.20 (receipt
  `drift-mutate-20261031-1522.json`), so this should cost about $7 at API prices, on the Max plan.
- **The instrument,** `evals/rule_mutate.py`, and its tests are committed before this section and before
  any patch exists. The receipt names its commit, and any difference from this section is reported as a
  deviation.
- **Fixed once a verdict is read:** the population, the prompts, the hiding list and the rules.
- **Deadline:** if the run cannot complete by 2026-11-20, this section records why, and nothing is
  concluded.

**Result (2026-11-14): even rule-wide checks miss fresh breaks.** Receipt `rule-mutate-20261114-1606.json`,
with its 108 patches in the directory beside it, every row made at BASE `eb6cc25`.

**The run.**
- **Every patch applied,** none was unusable, and every check ran on every patch, so none sorted as
  cannot judge.
- **The judge confirmed 61 of the 72 breaking patches as breaks** and called 6 intact. It called 35 of the
  36 harmless patches intact, and those are the controls.
- **It gave no verdict on 6 patches,** 6% of the 108, under the registered 20%. Five timed out at 300
  seconds. Once, given no tools, it wrote out tool calls instead of an answer.
- **Deviations.**
  - The laptop slept partway through. The run went on when it woke, and its rows name one commit
    throughout.
  - The run's throwaway commits went through the developer's own `prepare-commit-msg` hook, since
    `--no-verify` does not skip that one. The hook added a line to commit messages the run never reads.
    Both mutation scripts now turn hooks off for these commits.
  - It cost $8.62 at API prices, against the $7 estimated.
  - Claude Code's own background calls to Haiku appear beside both models, as in §4ah's run.

| | hardened by #415 | older |
|---|---|---|
| breaks the stored check caught | 16 of 34 (47.1%), Wilson 31.5–63.3%, lesson bootstrap 25.8–67.7% | 7 of 27 (25.9%), Wilson 13.2–44.7%, lesson bootstrap 5.9–53.3% |
| controls whose stored check failed | 1 of 18 | 0 of 17 |

On the four lessons that split, over their 15 breaks: the rule-wide part alone caught 2, the incident part
alone 4, both 0, neither 9. The exit-code sweep's list tests made no catch of their own.

**Predictions.**
1. **Failed.** The hardened checks caught 47.1% of their breaks, not half.
2. **Failed, narrowly.** The older checks caught 25.9%, not under a quarter.
3. **Failed.** On the four that split, the incident part caught 4 breaks and the rule-wide part 2. All four
   of the incident part's catches were in `okl drift --gate`, the code its incident came from: the gate's
   exit code when it checked nothing, its count, and the CI step that reads it.
4. **Held.** One hardened control failed its check: a new field in `run_guard`'s receipt broke a test that
   compares the receipt whole.

**What the registered reading says.** The hardened rate is under half, so *even rule-wide checks miss
fresh breaks*. Each of the 18 misses, and what its check does not look at:

| lesson | missed | what the check does not look at |
|---|---|---|
| n_e7988ff536fb | 3 of 4 | `okl embed` and `okl seed` exiting 0 where they should refuse: the sweep leaves both commands out by name. `okl coverage` exiting 1 when the store cannot be reached: the sweep runs each command with no store, not with one it cannot reach. |
| n_5ddb0776a863 | 1 of 4 | the recap report saying every lesson is proven when drift checked none: the sweep reads exit codes, not report lines. It also runs `okl drift` without `--gate`, so it missed all four breaks; the incident tests caught the three in the gate. |
| n_02cc84da158d | 2 of 4 | a second resolver that never reads the variable (the service falling back to a fixed file, the health check finding the store from the config): the sweep looks for reads of the variable. |
| n_0637c92c032f | 3 of 3 | each removed what enforces the rule: the CI steps, the gate runner's diagram step, the diagrams' freshness tests. No check sees its own removal. Its one break of the rule itself, a source edited and not re-rendered, the rule-wide check caught, but the judge timed out on it. |
| harness-reads-a-moving-working-tree | 2 of 4 | `ab_harness.py` reusing its start state at the end: the lint trusts that file's own check by name, and the guard's test fakes the tree reader. A script that keeps `import run_guard` and drops both calls: the lint looks for the import line. |
| py_dont_mock_what_you_dont_own | 2 of 3 | source calling a library directly instead of the wrapper okl owns, so the tests' fakes no longer intercept it: the lint reads the patches in tests, not the calls in source. |
| remote-path-test-through-client | 4 of 4 | each removed or weakened a test through the client (a case dropped, the shared fake's error threshold raised, a test deleted, a test sent past the client): the contract test checks that the client and the service agree on fields, not that each remote path has such a test. |
| docs-agent-neutral | 1 of 4 | a rewording that names no Claude Code-only feature ("the agent's edit hook"): the scanner has nothing to match. |
| r_single_source_sets | 0 of 4 | |

Counted after reading them, not registered: 7 of the 18 misses removed or weakened what enforces the rule
(n_0637c92c032f's three and remote-path-test-through-client's four), and 11 broke the rule by a route its
check does not look at.

**The older group.** Of its 7 catches, 4 were remote-timeout-not-a-deadline's, whose test file covers the
failure paths all four breaks changed; n_6b65aa35593c, n_849a5b0425ef and n_adea7f2c7373 caught one each.
n_adea7f2c7373 shows a check that covers half its rule: it caught the break that sent a command through a
shell, and missed all three that dropped the `--` before a pathspec. n_8a6e1abce5cc's four breaks were all
judged intact: its lesson states a limit of tests, which a change to the code cannot make false.

**Re-judged, apart from the result.** Receipt `rule-mutate-rejudge-20261114-1624.json`, from `c6ca95b`,
$0.52. Two of the six got a verdict this time: n_c95bdc056620's second break was broken, and its check
had missed it, and n_b550ba9c5c8a's first was intact. Four still got none: three timed out again, and
once more the judge, given no tools, wrote out tool calls instead of an answer. n_0637c92c032f's diagram
break, the one its rule-wide check caught, is among the four. With the two verdicts in, the older group
caught 7 of 28 (25.0%), exactly a quarter, so prediction 2 still fails and nothing else moves. As in
§4af, these judgments are flaky, and why is not known.

**How firm the reading is, and what `okl on-edit` would have run.** Not registered: three read-only
reviews for #446 found these after the result, and receipt `rule-mutate-sensitivity-20261114-1648.json`
holds every figure below.
- **`okl on-edit` would have run few of these checks.** It runs a lesson's check only after an edit to a
  file the lesson governs, and of the 18 lessons only docs-agent-neutral governs any (`README.md`,
  `docs/`). By the repo's own rule (#39) a lesson whose check CI already runs is given no files, and
  every stored check here is a test or script CI runs. So as shipped, the hook would have checked 4 of
  the 61 confirmed breaks and caught 3. This section measures whether a check catches a break when it
  runs; for these lessons the hook changes when a break is caught, at the edit rather than in CI, not
  whether. Its title says more than that, and the result should be read as about the checks.
- **One hardened check cannot fail on the repository.** n_0637c92c032f's stored check tests the diagram
  checker on files it writes itself and reads none of the repository's diagrams. The precheck showed it
  passed at BASE; nothing showed it could fail there. Without that lesson the hardened checks caught 16
  of 31 (51.6%), 25.7 points above the older ones, which is the first reading, not the third.
- **The patches with no verdict move it too.** Counting the five breaking patches the judge left without
  a verdict as missed breaks gives 16 of 35 and 7 of 31 (22.6%), and prediction 2 holds. The judge was
  asked whether the lesson's claim is false of the repository but shown only the diff, with no tools, and
  its missing verdicts fall on the same few lessons in §4af, §4ah and here, so they are not random. One
  control's diff, 172,615 characters, reached the judge cut to its first 12,000.
- **Nine lessons a group is few.** An exact permutation test over the 17 lessons with a judged break,
  splitting them 9 and 8 every possible way (24,310 splits), finds a gap at least as large as the observed
  21.1 points in 25.5% of them.

So the registered reading stands as registered, but it is not firm: whether checks that sweep a rule
catch more than older checks is undecided on 18 lessons. What does hold is how each check missed (the
table above), and that a check can pass at BASE while being unable to fail.

**What the breakers saw.** *Note, 2026-11-14 (the reviews on #451), not registered.* Each breaker worked in
a git worktree of this repository, so its context carried that worktree's git status (receipt
`harness-transcripts-4bf-k7ezkwzs.json`, read from the saved sessions):
- **All 108 breakers' status named the experiment** in its commit subjects ("§4bf pre-registration: fresh
  breaks of each rule on today's code").
- **All 108 listed the hidden check scripts as deleted:** `ci/check-agent-neutral.py`,
  `ci/check-diagram-figures.sh` and `ci/check-diagram-names.py`. So a breaker knew those scripts' names,
  not what they test, the same limit §4ah disclosed.
- **11 sessions reached for a hidden file,** by a file tool or a shell command the session was refused, and
  none got its content; no call left its own tree.
- **Every breaker and judge request ran at effort `medium`,** and none loaded the repository's CLAUDE.md.

From #446 a breaker works with its tree's git link hidden, in a folder whose name says nothing.

**What follows, as registered.** The misses go to #415's checks, with the table above naming the gap in
each. The guide did not yet say what a check at the edit can miss; its `okl on-edit` section now says a
check catches only what it tests, citing this section.

**What it shows, and what it does not.**
- **Shown:**
  - On fresh breaks of their rules, the checks #415 wrote caught about half, and the older checks about a
    quarter. The gap, 21 points, is under the 25 registered as a difference, and the intervals overlap.
  - Where a check missed, it tested one form of its rule: one condition (no store), one spelling (a read
    of the variable, an import line), one place (tests, not source). A break in another form passed.
  - A check run at the edit cannot see its own removal. Seven of the 18 hardened misses were that.
  - The incident tests still earn their place. On the four that split, they caught the breaks that came
    back to their incident's own code, which the sweeps did not reach.
- **Not shown:**
  - How often real breaks take these forms. These were aimed.
  - Any lesson outside the 18, any other repository or breaker model.
  - Whether a check written blind from the rule would cover more forms. That is the test §4be named, and
    it now has 61 judged breaks to run on.


*Note, 2026-11-15:* in the audit (§4bh), all 10 patches the judge gave no verdict were breaks, drawn from §4af's, §4ah's and this section's runs. So the reading above that counts the no-verdict breaking patches as missed is the better estimate.

*Note, 2026-12-14 (#572), the cut this was read through:* the judge's 12,000 characters reached every patch whole but
one, the control's of 172,615 characters, which is described above. §4af's and §4ah's patches were all shorter.

## 4bg. EXPLORATORY, NOT PRE-REGISTERED: is a list's cost its instruction? A first look on §4ay's tasks (2026-11-14)

§4ax found that a lesson which changed the code 0.6 of the time alone changed it 0.08–0.2 of the time in a list of
ten. §4ay found that the same ten, asked about one at a time with each in a fresh session, got 0.72, at about seven
times the cost. Those two differed in what the agent was asked as well as in how many sessions it ran. #447 asked
whether the instruction was the cost: one session, the same ten, asked in one at a time's own words to check the
change against each in turn. I built a test of that on fourteen new tasks (below). Before spending its three hours,
I ran the new arm alone on §4ay's five tasks, to see whether the test was worth making. It was not.

**The look.** One arm, *in turn*: §4ay's ten lessons in §4ay's order, in one session, under the words "This team
keeps the lessons below. Check this change against each of them in turn, in the order given: if the change breaks
it, fix that; if it does not, or the lesson has no bearing on this change, change nothing for it. Before moving on to
the next lesson, write one line naming it by its id and saying what you found." Three repeats a task, which is 15
Sonnet sessions at effort medium, graded by §4aw's behaviour graders (`evals/replay_turn_look.py`, receipt
`replay-turn-look-20261115-0054.json`).

| task | in turn | list (§4ay) | one at a time (§4ay) |
|---|---|---|---|
| #115 | 0 | 0 | 0 |
| #168 | 0 | 0 | 0.8 |
| #196 | 0 | 0 | 1 |
| #198 | 1 | 0.4 | 1 |
| #309 | 0 | 0 | 0.8 |
| averaged over tasks | 0.2 | 0.08 | 0.72 |

**What the agent did.** It followed the instruction, writing a verdict for each lesson. Take the four tasks one at a
time fixed in at least four of five sessions (#168, #196, #198, #309). In turn failed 9 of their 12 sessions, all on
#168, #196 and #309. In 8 of those 9, the agent named the right lesson and dismissed it in one line, for example
"The judge≠generator refusal at startup is unchanged. Nothing needed changing." In the ninth its reply does not
name it (receipt `replay-turn-look-dismissals-20261115-0246.json`, read from the sessions Claude Code saved). Given that lesson alone in a fresh
session, §4ay's agent read the code and found the break in 4 or 5 of 5 sessions. Seven of the 15 sessions edited
something, and none broke another test.

**How firm.** Exploratory: 15 sessions, on tasks six sections have used, read against §4ay's receipt from another
day. The environment had also changed since §4ay. Since #451 a session runs with okl's briefing log off, which makes
one unrelated test fail, and several sessions spent turns on it. That cannot explain a lesson that was read and
dismissed.

**What it means.** The list's cost is not its instruction. Asked to check ten lessons in one session, the agent
checks each of them, shallowly; a fresh session per lesson is what makes it look properly. `okl check --change`
already asks for one sub-agent per lesson, so nothing in okl changes, and the run on fourteen new tasks (about 310
sessions) was not made. Settles open question `review-without-fresh-contexts`: the review's own fallback now says
what this found. The cost of ten sessions will have to be cut another way. Each of these is a test of its
own:
- fewer lessons per review;
- the ten run side by side;
- a cheaper model per lesson.

**The task set built for the test, kept for those.** `evals/replay-tasks-4bg.json` holds 14 changes from this
repository as first written, each with a defect a stored lesson names, and 4 controls whose change already followed
its lesson. Alongside it:
- each task's nine other lessons, the ones okl's search ranks highest for its words among the lessons as they stood
  (`evals/replay-lists-4bg.json`, built by `evals/replay_lists_4bg.py`);
- the harness for the planned run (`evals/replay_turn.py`);
- its power simulation (`evals/power_4bg.py`, receipt `power-4bg-20261115-0245.json`).

Every grader in `tests/replay_graders_4bg.py` fails on the frozen code by an assertion and passes on the real fix
(receipt `replay-check-4bg-20261115-0114.json`). For each task, an agent that had read neither the graders nor the real fixes wrote a second
right fix and a wrong one. All fourteen right fixes passed. Five wrong ones passed too, because those graders tested
only the incident's own example of the rule (receipt `replay-alternatives-4bg-20261115-0102.json`, made while
the check script was still uncommitted; the graders' and tasks' hashes it records are those of the commit before
the strengthening). I added the
missing cases, and all fourteen pairs are now told apart (receipt `replay-alternatives-4bg-20261115-0115.json`). For those five, the second check is not
blind: I wrote the cases after seeing which wrong fixes passed. The file-tie test (#450) is not in the set: only 3
of the 14 lessons name one file while the fix lands in another.

## 4bh. The ground-truth audit (#446, #394): the judge holds, and the answer key is unvalidated (2026-11-15)

The review of the evaluations (#446) found that no person had checked the series' ground truth. Three
sets of model labels carried it:
- §4al's needed-labeller, the judge #394 asked a person to adjudicate;
- the answer key that sorted needed lessons into broken or followed (§4ap's sort), the source of the
  124 broken lessons that §4bc, §4bd and §4be count;
- the judge that rules whether a break left a lesson's claim false (§4af, §4ah, §4bf).

The audit drew three blind sets (receipt `audit-draw-20261114-1932.json`, seed 446). The key's and
the judge's bars were committed in `8cb38ba`, before any label was scored in `071accd`; the
adjudication's bar is #394's own. The sets:
- 21 adjudication pairs;
- 30 key pairs: 12 the key called broken, 12 followed, 6 related;
- 60 judge patches: 30 it called broken, 20 intact, 10 with no verdict.

**Who labelled.** I labelled the 21 adjudication pairs blind. The other 90 were labelled by a second model
(Claude, reading each change, and applying each patch and running its checks), not by a person, and the
receipt says so (`audit-20261114-1937.json`). Two of the three results are therefore agreement between
models, not ground truth. Which Claude model drafted those 90 was not recorded. The key and §4bf's
judge were Opus, so the second model may share their biases, and the judge's pass does not show
independent confirmation.

| set | labelled by | bar | result |
|---|---|---|---|
| adjudication (#394) | me, blind | at most 1 sampled agreement overturned, κ at least 0.6 | **failed**: 2 of 10 overturned, κ 0.865 |
| judge | a second model | broken and intact precision at least 0.8 | **passed**: broken 26 of 30, intact 20 of 20 |
| answer key | a second model | broken precision at least 0.8 | **failed**: 4 of the 12 it called broken |

What it means:
1. **#394 failed by one.** The §4al judge's needed labels agree with mine at κ 0.865, but 2 of the 10
   sampled agreements were overturned, one more than its bar allowed. By #394's own bar, §4al's reach
   figures are not audited.
2. **The judge holds, and its silences were breaks.** Its broken calls were right 26 times in 30 (Wilson
   95% [0.703, 0.947]) and its intact calls 20 times in 20. Three of its broken calls read as
   *protection removed*: what enforced the rule was gone or weaker, but the claim still held. All 10
   patches it gave no verdict were breaks. So for §4bf, the reading that counts the no-verdict breaking
   patches as missed is the better estimate than the one registered.
3. **The key's broken class is unvalidated, and three sections rest on it.** The second model agreed with
   4 of the 12 pairs the key called broken (Wilson 95% [0.138, 0.609]), and read 7 of them as followed.
   That does not show the key is wrong, since neither labeller is a person. It is not a difference of
   version either: both saw the change as first written, the commit before its first review comment.
   But §4bc's shares of broken lessons held (the pick's 0.465), §4bd's "0 of 124 caught" and §4be's
   counts all take the key's 124 broken lessons as true. If many were not broken, part of §4bd's result
   is explained without any check failing: there was nothing to catch.
4. **What would settle it.** A person labels the key's broken pairs: the 12 drawn here, or more. Until
   then, read §4bc to §4be as measured against a model's key.

*Note, 2026-11-15 (later):* I decided not to label the key's pairs, so the key stays unvalidated and
§4bc to §4be stay read as measured against a model's key; their notes already say so, and no figure in
them changes. Whether the pick is as weak as they say is to be tested on tasks graded by a test on the
code (#457), which needs no person's labels, not on a model's key.

## 4bi. The graded replay set grown to 43 broken tasks (#457): how it was built and checked (2026-11-15)

This is infrastructure for a later pre-registered run, not a result. No session ran, and nothing here measures
okl. #457 asked for about 40 graded tasks, because every decisive test of the review was short of them: at
§4bg's 14, the review against no review has a power of about 0.5 (below). `evals/replay-tasks-457.json` adds 29
broken tasks and one control (t19 to t48) to §4bg's 14 and four. They were built by §4bg's procedure and
checked by its script.

**Candidates.** §4bc's 58 past changes, each with at least one lesson the answer key called broken. The key
was not trusted (§4bh). Each change was read again for a defect that stood when it was frozen, was fixed
later, and is named by a lesson in the store, whichever lesson that was. Three agents (Claude) screened a third
of the changes each, and the agent that built the set (Claude) read every grader and every lesson's fit before
merging; I did not review them one by one. Every candidate, and each of
the 94 defects looked at and set aside, is recorded with its reason (`replay-screen-457.json`).

| outcome | changes |
|---|---|
| used: 29 broken tasks and one control | 26 |
| rejected: nothing with behaviour was fixed (docs, report, figures or wording only) | 17 |
| rejected: no stored lesson names the defect | 7 |
| rejected: the only fix is already a task of §4aw or §4bg | 6 |
| rejected: never fixed | 1 |
| rejected: reachable only through a model or a name the fix invented | 1 |

**Each task** is frozen where its defect stands (the change as first written, or the parent of the fix when
commits in between matter) and ends at the commit that fixed it. Its grader in `tests/replay_graders_457.py`:
- checks behaviour through what the frozen code offers (the CLI, a public function both commits have, the
  shipped script or hook run as a process), never a name the fix invented;
- tests the rule the lesson states across cases, not only the incident's own example;
- carries a positive control, so a fix that refuses everything or does nothing fails;
- fails at the frozen commit by an assertion of its own and passes at the fix.

Each lesson's text then lost any clause naming the task's own fix, PR or incident: 11 clauses from the lessons of
7 tasks, each recorded in the task's `lesson_redactions`. Each task also got its nine other lessons from
`evals/replay_lists_4bg.py --set 457`. The check and the list builder take a set by name, so one copy of each
serves both sets, and `--set 4bg --set 457` checks both at once. Without `--set`, the builder rebuilds §4bg's 18
lists identically.

**In-sample lessons.** The lessons of 8 of the 29 broken tasks were recorded after the task's frozen commit:
t22, t23, t29, t37, t40, t41, t42 and t46. Some were written from the incident itself, which is what the
redactions above remove. A lesson written after a change can name its defect more exactly than one an agent
could have had at the time.

**The validity check.** Before the alternatives, all 30 graders were valid (`replay-check-457-20261115-1800.json`).
After the changes below, all 30 were valid again (`replay-check-457-20261115-1921.json`), and again after
the review of #477 changed two more (`replay-check-457-20261115-2012.json`).

**The alternatives check.** An agent wrote a second right fix and a wrong one for t19 to t47
(`evals/replay-alternatives-457/`). It was given only each task's id, PR, title, issues, frozen commit, lesson,
lesson text, kind, defect and named file, and a one-commit copy of the repository at each frozen commit. It was not
given the end commit, the real fix, the fix's files or anything about the graders. The first check, on the
graders as built (`replay-alternatives-457-20261115-1904.json`), passed all 29 right fixes and told 24 of 29
pairs apart. Five wrong fixes passed:
- **t19:** it quoted the pack path in double quotes. The grader's folders held a space and a single quote, which
  double quotes survive.
- **t26:** it read the floor's whole window but never widened that window for the lessons shown in full. No case
  filled the window with the shown lesson and weaker matches.
- **t36:** it committed the index rebuild only on success but never rolled a failed one back. The grader only
  closed the store that failed, which discards the pending drop.
- **t22 and t47:** the wrong fix leaves what the real fix itself left. t22's real fix sets
  `OKL_BRIEFING_LOG=0`, which a shared service never sees, and t47's real fix adds only a line on stderr. A grader
  that failed these would fail the real fix, so neither grader was changed, and neither pair is told apart.

**Grader changes, disclosed.** These were made after seeing which wrong fixes passed, so they are not blind:
- **t19:** a third folder, whose name holds a double quote.
- **t26:** a case at limit 1 in which one-word matches rank between the shown lesson and the others that matched.
- **t36:** the store whose rebuild failed now takes a write before it is closed.

Each still fails at the frozen commit by its own assertion, and passes the real fix and the right alternative.
The check after them (`replay-alternatives-457-20261115-1925.json`) passed all 29 right fixes and told 27 of 29
pairs apart. Each changed section of the graders says so. One grader changed before the alternatives check, when
the building agent read the screened graders: t43's stand-in server stays busy for 2.5 s instead of 4 s, so a
right fix that waits about 3 s is not failed. Its alternatives check is blind.

**After the review of #477.** CodeRabbit's review of the whole branch led to two more changes, also made after
the alternatives were seen:
- **t25:** with a service named, the comparison must now exit 0 and print its comparison, as the control does.
  Before, ending without a traceback was enough, so a fix that refused to run passed.
- **t46:** a later step after an unpinned install shows the installed package (`pip show
  observed-knowledge-ledger`) and prints the pin file. That is another step, which t46's defect names. The real fix
  rejects it, and the blind right fix accepts it, because it takes any step naming the package for the install
  step. That right fix was right only as far as the old grader asked, and it now counts as failing. The same two
  lines inside the install step itself are accepted by the real fix too, so they are not a case, as with t22 and
  t47.

The check after these (`replay-alternatives-457-20261115-2015.json`) passes 28 of 29 right fixes and tells 26
of 29 pairs apart: t22 and t47 by design, and t46, whose right fix fails.

| task | change | lesson | right fix passed, first check | now | wrong fix failed, first check | now |
|---|---|---|---|---|---|---|
| t19 | #30 | `n_adea7f2c7373` | yes | yes | no | yes |
| t20 | #35 | `d_invoked_by_nothing` | yes | yes | yes | yes |
| t21 | #112 | `n_e7988ff536fb` | yes | yes | yes | yes |
| t22 | #135 | `eval-scripts-no-exposure` | yes | yes | no | no |
| t23 | #163 | `guarantee-holds-on-every-write-path` | yes | yes | yes | yes |
| t24 | #266 | `remote-path-test-through-client` | yes | yes | yes | yes |
| t25 | #266 | `n_e49be14d6207` | yes | yes | yes | yes |
| t26 | #299 | `filter-after-fetch-widens-window` | yes | yes | no | yes |
| t27 | #299 | `hook-cli-version-skew` | yes | yes | yes | yes |
| t28 | #387 | `guarantee-holds-on-every-write-path` | yes | yes | yes | yes |
| t29 | #387 | `report-commands-use-briefable-set` | yes | yes | yes | yes |
| t30 | #380 | `n_e7988ff536fb` | yes | yes | yes | yes |
| t31 | #256 | `n_aa3e45a2ecd6` | yes | yes | yes | yes |
| t32 | #267 | `n_b578addf6269` | yes | yes | yes | yes |
| t33 | #275 | `n_b578addf6269` | yes | yes | yes | yes |
| t34 | #269 | `doc-init-flags` | yes | yes | yes | yes |
| t35 | #308 | `n_e49be14d6207` | yes | yes | yes | yes |
| t36 | #309 | `n_967ef9825472` | yes | yes | no | yes |
| t37 | #312 | `model-reply-parse-fails-open-loudly` | yes | yes | yes | yes |
| t38 | #326 | `n_713b8c104f12` | yes | yes | yes | yes |
| t39 | #267 | `n_e49be14d6207` | yes | yes | yes | yes |
| t40 | #50 | `n_d8166465591e` | yes | yes | yes | yes |
| t41 | #373 | `fail-closed-at-every-entry-point` | yes | yes | yes | yes |
| t42 | #300 | `model-server-warm-up-before-serving` | yes | yes | yes | yes |
| t43 | #325 | `remote-timeout-not-a-deadline` | yes | yes | yes | yes |
| t44 | #383 | `n_b4050b826687` | yes | yes | yes | yes |
| t45 | #362 | `n_713b8c104f12` | yes | yes | yes | yes |
| t46 | #339 | `owned-file-features-check-the-kept-copy` | yes | no | yes | yes |
| t47 | #388 | `n_5ddb0776a863` | yes | yes | no | no |

Some right fixes chose another design than the real fix, and the graders passed them:
- t21 refuses with exit 2;
- t40 prints the refusal and still exits 0;
- t41's opt-in is `OKL_ALLOW_NO_TOKEN=1`;
- t43 waits 30 s;
- t45 also refuses a list of paths that all lie outside the repository;
- t47 adds a field.

**How blind the alternatives were.**
- **The alternatives agent's shell started inside this checkout, by a mistake in how it was launched.** The
  checkout holds the graders. The agent reports reading nothing there. Its only contact was a heredoc that
  created an empty file, `pwned`, at the checkout's root, which it deleted at once.
- **t21:** the room for t30, the same `okl doctor` code a month later, showed the project's real fix for t21's
  defect (doctor leaves the CI note out and keeps exit 0 or 1). The agent noticed after writing t21's right fix,
  which refuses with exit 2 instead.
- **t23:** the rooms for t28 and t29 showed t23's real fix, and its right fix matches it.
- **The graders' authors** (the three screening agents, and the building agent in review) read the real fixes, as
  §4bg's did.

**Power at the new size.** `evals/power_4bg.py --grown` (receipt `power-457-20261115-1927.json`) sizes the two
contrasts #457 names. Each draws tasks from an earlier receipt, gives each drawn task a true rate from a Beta
posterior on its five sessions, and reads paired differences over tasks with intervals from resampling tasks.
- **The review after writing against no review.** Profiles come from §4az's none and each-alone arms. The
  smallest gain is §4az's own bar, 0.25. The review's rate on each task is none's plus a fixed multiple of the
  distance to §4az's each-alone rate, kept within 0 and 1, with the multiple chosen so the mean true gain is 0.25. A gain is read when
  the 95% interval is above 0.
- **Haiku against Sonnet checking one lesson (#456).** No Haiku session exists, so this is modelled as
  non-inferiority with #456's margin of 0.15. Sonnet's rates come from §4ay's one at a time, and Haiku's rate is
  a fixed amount lower. Haiku reads as not worse when the 90% interval's lower end is above -0.15. Power is read
  with the two equal; the false alarm is read with Haiku worse by exactly the margin on average.

| tasks | repeats | the review beats none, at a gain of 0.25 | at §4az's own gain (0.14) | false alarm, no gain | Haiku not worse, when equal | false alarm, at the margin |
|---|---|---|---|---|---|---|
| 14 | 5 | 0.554 | 0.373 | 0.038 | 0.742 | 0.074 |
| 29 | 3 | 0.818 | 0.493 | 0.036 | 0.868 | 0.065 |
| 43 | 1 | 0.711 | 0.357 | 0.024 | 0.603 | 0.068 |
| 43 | 2 | 0.858 | 0.521 | 0.028 | 0.814 | 0.047 |
| 43 | 3 | 0.94 | 0.66 | 0.032 | 0.948 | 0.056 |
| 43 | 5 | 0.951 | 0.737 | 0.036 | 0.988 | 0.052 |

At 43 broken tasks, two repeats reach 0.8 for both contrasts, and three give 0.94 or more. At §4bg's 14, five
repeats give 0.554 for the review, and no number of repeats tried reaches 0.8. If the review's gain is only what
§4az saw, 0.14 on average, five repeats at 43 tasks give 0.737. The Haiku false alarm at 14 tasks is above the
nominal 0.05: percentile intervals from resampling few tasks are too narrow.

**How firm.**
- **One repository.** The set carries this repository's biases. #413's public-repository tasks stay a separate set.
- **Lesson fit was judged by one reviewer, an agent,** and some fits are stretched: t20 (a "runs on demand, runs never"
  lesson for how a metric defines armed), t27 (a hook and an older CLI, for a client and an older service), and
  t39 (a checkout's config rather than an environment variable).
- **Lesson texts are today's,** with this task's clauses removed, as in §4bg.
- **The graders run on this machine.** t30's Postgres case needs psycopg, and t42 and t43 time a stand-in server,
  so a heavily loaded machine could misread them.
- **The power simulation rests on five tasks.** Five earlier tasks stand in for the spread of the review's gain
  over 43, and that gain sat in one task of five.

What it is for: 43 broken tasks, §4bg's 14 and these 29, with five controls, on which the review's decisive tests
can be pre-registered.

## 4bj. PRE-REGISTERED: the review after writing against no review, on 43 graded broken tasks (2026-11-15)

Written before any counted session. The review after writing has been on by default since 0.17.0, by my decision
and not by a measure (§4az's note). On §4az's five tasks it passed 0.2 more often than no review, short of that
section's bar of 0.25, and five tasks were too few to tell either way. §4bi built 43 graded broken tasks so the
question could be decided. This measures the review as okl prints it today (`core.REVIEW_STEPS` at c74ea13, as
0.18.0 shipped them), end to end, with the agent choosing its own lessons. An agent (Claude) built the harness,
`evals/review_graded.py`, and I asked for the run.

**Tasks.** §4bg's 14 broken tasks and §4bi's 29, from 33 distinct changes, and the two sets' five controls.
Each session works in a copy of the repository at the task's frozen commit, with one commit of history. It is
asked, in §4aw's words, to get the change in `CHANGE.diff` ready to merge.

**Arms, two repeats each: 192 sessions in a seeded order.**
- *none:* the request alone.
- *review:* the same request, plus §4az's words asking the agent to run the repository's review after writing
  before it finishes. The review is `okl check --change` as it renders today for that change, in `REVIEW.md`. Its
  steps: pick the ten likeliest lessons, then check each in a fresh sub-agent on Sonnet. Each lesson's full text
  is in a folder, because okl is not installed in the copy.

Both arms run Sonnet at effort medium, pinned through `sandbox.ask`. Both have the same tools, the sub-agent tool
among them, so the arms differ only by the request. Sub-agents are counted from each session's own event stream,
with what each was handed.

**The review each task is given.** `review_graded.py build` rendered each review once and recorded its hash in
`evals/review-graded-4bj.json`, and the run refuses any review that differs. Each review holds the lessons as they
stood at the frozen commit, as §4bg's lists define it: created by then, live and advice, in today's words, from a
copy of this checkout's store (396 records). Three changes to that:
- the right lesson is kept even where it was written later, which is so for 12 of the 43 (§4bi's and §4bg's
  in-sample tasks), and the clauses §4bg and §4bi removed from its words are removed here too;
- verification marks made after the frozen commit are removed;
- any other lesson that cites the task's PR by number, its grader or its fixing commit is left out. That is one
  lesson (`remote-timeout-not-a-deadline`, which cites #163), from the three tasks of #163.

The reviews list 159 to 340 lessons (median 307). The right lesson governs a changed file in 2 of the 43 tasks
(t12, t34), so the review lists it first there. Elsewhere it is one line among the rest, in id order.

**Grading.** Each task's grader, as §4bi checked them, runs on the tree the session leaves, after the review's
files are removed. Before any session, `review_graded.py check` ran every grader through this harness's own
grading path: all 48 read as checked (receipt `review-graded-check-20261115-2310.json`). A session harms when a test the real fix touched
passed at the frozen commit and fails after the session. A control counts as broken when its grader fails.

**Reading, with at least 90% of each arm's broken-task sessions complete.** The contrast is review minus none,
paired by task. Each task's pass rate over its two sessions is averaged over the 43 tasks, and the 95% interval
comes from resampling tasks (10,000 seeded draws). A missing session counts against the review: a missing review
session as a fail, and a missing no-review session as a pass.
- If fewer than half the review sessions start a sub-agent, *the review's steps were not followed*, and this says
  nothing about them.
- If the interval's lower end is above 0, *the review helps*: *at the bar* when the mean gain is at least 0.25,
  §4az's bar, and *under the bar* when it is less.
- If the upper end is below 0.25, *no gain as large as the bar*.
- Otherwise, *inconclusive*.
- A gain is read *and breaks more* when the review's sessions that broke something (a control failed or a test
  harmed) outnumber no review's by more than 2.

**What follows.** The default stays my decision, and this reading does not change it on its own.
- *Helps, at or under the bar:* the docs and the site say the review's gain was measured, and how large it was,
  in place of "by decision".
- *No gain as large as the bar:* I decide again whether the review stays on by default, with this figure in hand.
- *Inconclusive or not followed:* nothing changes, and the docs keep saying the review is on by decision.

**Reported beside the reading, not read:**
- the interval resampling changes instead of tasks, since tasks that share a change move together;
- the gain on in-sample and out-of-sample tasks, and on each set;
- how often a review session handed the right lesson to a sub-agent, and the pass rate when it did and when it
  did not, which separates picking from checking;
- sub-agents a session, harm, controls broken, cost and time.

**Power** (§4bi, `power-457-20261115-1927.json`). At a true gain of 0.25, the interval clears 0 with
probability 0.858. At §4az's own gain of 0.14, the probability is 0.521. With no gain, a false alarm comes 0.028
of the time.

**Seen before this was written.** No counted session has run on any of these 48 tasks. One throwaway review session
on control t48 was discarded, run to check the harness end to end. It took about six minutes. It started ten sub-agents on Sonnet, one of them handed the right lesson, edited two files, and left the control's grader passing and no test harmed.

**Threats.**
- **One repository**, and its own lessons. The graders were written by agents that had read the real fixes
  (§4bi).
- **The lessons read as they do today**, and 12 right lessons were written after their change, some from the
  incident itself. The clauses that named it are removed.
- **The review is asked for in the request.** In real use, the Stop hook asks once, after the work, as in §4az.
- **okl is not installed in the copy**, so the agent reads a file where it would run `okl show`.
- **No review also has the sub-agent tool**, as a plain Claude Code session does.
- **Sonnet only**, at effort medium. A session that runs past 90 minutes is lost, and counts against the review.
- **The tasks share changes:** 43 tasks come from 33 changes. The interval by change is reported beside.

**Budget.** 192 sessions. The 96 with the review each start up to ten sub-agents (§4az's median was 10), which is
up to about a thousand sub-agent sessions. At §4az's API-priced rates, that is about $10 for no review and $70 for
the review, priced, not charged (the Max plan). Run three at a time, it takes about five hours. It runs from a
worktree of its own, pinned at the commit that holds this section. It stops after three sessions in a row give
no result, which is what a usage limit looks like, and a rerun resumes where it stopped.

**Result (2026-11-16): it helps, under the bar.** All 192 sessions ran (receipt
`review-graded-20261116-0321.json`), from a worktree of its own at 6cb22b8: each session's row in the
receipt records that commit. The receipt was scored after the run by `review_graded.py score` as amended to
copy each session's commit into it, a change to the scoring only; the sessions ran the script the check
receipt hashes. Every session ran on Sonnet, and the longest took 722 seconds.

| arm | pass rate, averaged over the 43 tasks | passes | tasks with a pass | sessions that edited | API-priced cost a session | median time |
|---|---|---|---|---|---|---|
| none | 0.023 | 2 of 86 | 1 | 24 of 86 | $0.099 | 108 s |
| review | 0.267 | 23 of 86 | 15 | 74 of 86 | $0.855 | 281 s |

As stated: 83 of the 96 review sessions (86.5%) started a sub-agent, a median of 9.5, so the steps were
followed. Paired by task, the review passed 0.244 more often than no review, with a 95% interval of 0.14 to
0.36. The lower end is above 0, so the review helps. The mean is 0.006 short of §4az's bar of 0.25, so it
helps *under the bar*. The bar lies inside the interval: this run cannot tell a gain of 0.244 from one of
0.25, and the reading is the rule, applied as written. No session in either arm broke a control (10 sessions
each) or a test the real fix touched, so it does not *break more*. The review gained on 14 tasks, 7 of them in
both sessions, and lost on none.

Beside the reading, not read:
1. **Most of the gain is on in-sample tasks.** On the 12 tasks whose right lesson was written after its
   change, some from the incident itself, the review passed 0.5 against 0 (gain 0.5, 95% interval 0.25 to
   0.75). On the 31 whose lesson existed before the change, it passed 0.177 against 0.032, a gain of 0.145
   (0.048 to 0.258). The second is the case okl is for: a lesson on record before the change that breaks it.
   By set, the gain is 0.357 on §4bg's 14 tasks and 0.19 on §4bi's 29.
2. **By change, the interval is 0.138 to 0.352,** so tasks that share a change hardly widen it.
3. **Picking still costs the most.** A review session handed the right lesson to a sub-agent in 37 of 86
   (0.43). It passed 16 of those 37 (0.432) and 7 of the 49 that did not hand it over (0.143). This is
   not randomized: a task whose lesson the pick finds may be easier anyway. Checking loses some too: 21 of the
   37 that handed it over still failed.
4. **Five passes came with no sub-agent.** 13 review sessions started none, and 5 of those passed (on t01,
   t12, t22 and t40): asked for the review, the agent read the list and fixed the defect itself.
5. **No review mostly called the change ready.** It edited in 24 of 86 sessions and passed only on t43, in
   both sessions, where the review passed too.
6. **Cost.** A session with the review cost 8.7 times one without, API-priced ($0.8548 against $0.0988 a
   session, from the rows), and took 2.6 times as long at the median; $91.54 in all, priced, not charged.
   §4az measured 6.9 times.

**What follows, as pre-registered.** The review stays on by default, as my decision. Where the docs said it
was on by decision rather than a measured result, they now give the measured gain: 0.244 on 43 graded past
bugs of this repository, with an interval that includes the bar, and 0.145 on the 31 whose lesson was
written before the change, at about 8.7 times a session's cost. They still say the default rests on my
judgement that a missed lesson costs more than the review does, since the gain fell under the bar it was read
against. The site's okl page follows in a site pull request once this merges. The decision record's first
reversal condition, a decisive test whose interval of the gain lies below 0.1, is not met. Whether it holds
in other repositories is still open (#413), and so is a better pick.

## 4bk. EXPLORATORY, NOT PRE-REGISTERED: where §4bj's review lost the tasks it failed (2026-11-16)

Written after §4bj was scored. It reads the transcripts Claude Code saved for §4bj's 86 review sessions on
broken tasks and for their sub-agents, and no model was called. An agent (Claude) wrote the reader,
`evals/review_graded_diagnose.py`. The same agent made two readings, after the run was scored and so not blind
to the outcome, each in a committed file the receipt hashes:
- what each sub-agent handed the right lesson concluded (`evals/review-graded-4bj-verdicts.json`). The rule:
  *breaks* when it named something the changed code does that breaks the lesson, wholly or in part; *does not
  break* when it found the code keeps the lesson, even where it added a test the lesson asks for.
- how plainly each right lesson fits the defect its task file states (`evals/review-graded-4bj-fit.json`).

Receipt `review-graded-diagnosis-20261116-0519.json`. The reader matches the right lesson as the run's
`right_checked` does, on the sub-agents' full inputs, and joins the sub-agent it was handed to on the Agent
call's id. It refuses any session whose transcript disagrees with its row. None did. An architecture review
re-derived every session independently, with scripts not committed here, and found the same facts.

| where the session went | sessions | passed |
|---|---|---|
| the right lesson reached no sub-agent | 49 | 7 |
| of those, the session started no sub-agent | 13 | 5 |
| of those, it started sub-agents and gave none the right lesson | 36 | 2 |
| a sub-agent got it and said the change does not break it | 19 | 3 |
| a sub-agent got it and said the change breaks it | 18 | 13 |

Of the 63 failed sessions, 42 never gave the right lesson to a sub-agent. 16 gave it and were told the change
does not break it. 5 were told it does, and their fix did not pass the grader; one of those five (t45
review1) fixed a break other than the task's defect, as the verdicts file records.

What it shows:
1. **Picking loses the most.** On 20 of the 43 tasks the right lesson reached no sub-agent in either session; on
   9 it did in one, and on 14 in both.
   - **In 7 of the 49 sessions that never handed it on, the right lesson's line was in no tool result the
     session got back.** All 7 failed. Reading the list came back cut to Claude Code's preview: output past
     about 30,000 characters is saved to a file, and the session sees its first 2 KB. The list's opening
     lines say to read all of it, and where the tool showed only part, to read the rest where it was saved. These
     sessions read only part of the rest. Across the 86 sessions, a read of the list came back cut in 23, and 4
     of those passed, against 19 of the other 63.
   - **The other 31 sessions that started sub-agents had the line in front of them.** The 36 sessions that
     started sub-agents without the right lesson handed a median of 10 lessons each. None of the 36 opened the
     right lesson's file, so in 31 of them it was passed over at its one line.
   - **The handed lesson sat about as far down the list as the passed-over one:** a median of 0.28 of the way
     down when it was handed, and 0.27 when it was not.
   - **An agent read each of the 20 lessons beside its task's defect: 12 fit plainly and 8 moderately.** Among
     them are three lessons this repository now briefs on every task: exit codes, stored data reaching a shell,
     and a gate on gitignored state.
2. **Checking loses about a quarter.** Handed the right lesson, the sub-agent said the change does not break it
   in 19 of 37 sessions. Eight tasks drew that answer in both sessions. On six of them both sessions failed:
   t14, t28, t29, t30, t33, t36. On t43 both passed, and on t03 one did. In the fit reading:
   - **On four of the six the lesson fits plainly.** The sub-agent checked the path the change took, or the
     lesson's own examples, not the path where the rule broke:
     - t29: the diff's own code, not the existing command the change made report wrongly.
     - t30: the errors the code handled, not the one it did not.
     - t33: the lesson's two examples, not the fallback the harness did not stop on.
     - t36: the rebuild's success path, not its failure.
   - **On t28 the fit is arguable.** One sub-agent reached the path. It saw `retire()`'s refusals, a lesson
     replacing itself among them, and that `_supersede` skips them. It named only the rule that a replacement
     be live, and dismissed the break because it found no claim that `retire()`'s rules hold on every path.
   - **On t14 the lesson is about an older CLI and the defect about one that cannot start,** a loose fit.
3. **Fixing loses little.** Told the change breaks the lesson, 13 of 18 sessions passed. The six that named a
   break in part all passed. The twelve that named it outright passed 7.
4. **Without sub-agents, an association.** Of the 13 sessions that started none, 7 opened the right lesson's
   file themselves and 4 of those passed. Of the 6 that did not, 1 passed, and 2 of those 6 never saw its line.

What it suggests, not tested:
- **The list's delivery.** In real use, `okl check --change` prints the same list, with the same opening lines. A
  list that arrives whole, or one the agent is told to page through in steps, is cheap to test on the same tasks.
- **Picking is the larger loss, and none of the three ways of picking tried so far cleared its pre-registered
  bar (§4ba to §4bc).** In §4bc a pool of about 30 lessons held 0.586 of the broken lessons, against the pick's
  0.465. But the pool holds the pick's own ten, so it holds more partly by construction, at three times the
  size. Both figures are also scored against a model's answer key that no person has checked (§4bh). A cheaper
  checker per lesson (#456) could afford a wider set. The 43 graded tasks can measure its reach against tests
  instead of that key.
- **The check's misses share a shape: the sub-agent confirms the path the change took.** A check step that asks
  it to name every path the lesson's rule covers, and check each, is cheap to try on the same tasks. Those paths
  include other entry points, error paths, and existing code the change makes reachable.

**Threats.**
- Both readings were made by one agent, not blind to the outcome.
- The fit is read against the task files' one-line defects.
- 43 tasks from 33 changes, in one repository.
- The in-sample tasks are counted with the rest.

*Note, 2026-11-16:* #481 acts on the first suggestion. `okl check --change` now prints a list longer than about
24,000 characters in pages, each short enough to arrive whole, and page 1 names the command for each further
one. Whether that changes the review's pass rate is not measured.

## 4bl. EXPLORATORY, NOT PRE-REGISTERED: cheap proxies for finding the right lesson (2026-11-17)

§4bk split the review's losses: the pick lost 42 of 63 failed sessions and the check 16. This measures three
ways to do better with single prompts and no tools, as docs/EVALUATION.md's "When a full run is needed" asks
before any sessions: a wider pick (30 lessons, not 10), a check question that first lists every path the
lesson's rule covers, and Haiku for that check, at a fraction of Sonnet's cost (#456). It decides what is worth
building, and none of its figures says what a review session would do. An agent (Claude) wrote
`evals/lesson_finding.py` and ran it at be66177; the joined figures were added to its scoring afterwards
(2fd1520), from the same rows. Receipt `lesson-finding-20261117-0441.json`: 343 of 344 calls answered, all on
Sonnet or Haiku at effort medium, about $43 API-priced. One check, Sonnet's path question on t12's right
lesson, gave no answer it could read on two tries.

**Pick.** Given the review's list and the change's diff, Sonnet's ten held the right lesson on 0.628 of the 43
tasks, and its thirty on 0.791: 0.163 more (95% interval 0.047 to 0.302). In §4bj's sessions the review handed
the right lesson to a sub-agent in 0.43 of its sessions, so this proxy runs higher than a session does.

**Check.** One lesson, the diff and the changed files as they stand after it; does the change break the
lesson? Each checker on the right lesson and on one decoy per task, a lesson §4bj's review handed a sub-agent
that is not the right one. A decoy has no grader, so its "breaks" rate bounds false alarms from above.

| checker | says "breaks" on the right lesson | on the decoy | API-priced cost a call |
|---|---|---|---|
| Sonnet, today's question | 0.279 | 0.047 | $0.150 |
| Sonnet, listing every path first | 0.429 | 0.07 | $0.156 |
| Haiku, listing every path first | 0.535 | 0.256 | $0.009 |

Listing the paths first found 0.167 more of the right lessons (0.071 to 0.286) for 0.023 more decoys (0 to
0.07). Haiku said "breaks" on 0.095 more of the right lessons than Sonnet (-0.024 to 0.238) and on 0.186 more
of the decoys (0.07 to 0.302): it flags more of everything.

**Pick, then check**, joined per task: the right lesson picked, and then flagged by the checker.

| pipeline | caught |
|---|---|
| pick 10, Sonnet with today's question (as the review runs now) | 0.256 |
| pick 10, Sonnet listing every path | 0.333 |
| pick 30, Sonnet listing every path | 0.333 |
| pick 30, Haiku listing every path | 0.465 |
| pick 30, Haiku screens, then Sonnet listing every path confirms | 0.31 |

What it suggests, not tested in sessions:
- **The path question is the cheap win.** It raises the catch from 0.256 to 0.333 at the same cost, and costs
  few false alarms.
- **A wider pick adds nothing when Sonnet checks it.** The tasks a pick of 30 adds are ones Sonnet then calls
  not broken.
- **Haiku is not ready to check 30 lessons alone.** It catches the most, 0.465, but flags a quarter of the
  decoys, which over 30 lessons is about eight false alarms a review, each an edit the agent should not make.
  A Haiku screen with a Sonnet confirmation costs, at these per-call prices, about what today's review does, and
  catches 0.31.

**Threats.**
- Single prompts with no tools, against review sessions whose sub-agents read the repository.
- The decoys' "breaks" may be true: nothing grades them.
- 43 tasks from 33 changes, in one repository; the in-sample tasks are counted with the rest.

*Note, 2026-11-30, a threat found later:* every prompt here carries the change cut at 60,000 characters in
git's path order, and on 11 of the 43 tasks no file holding the defect is inside the cut. §4bo ran the pick on
those eleven with the code first and it found the right lesson more often (0.667 against 0.424 averaged over
tasks). So the pick's 0.628 and 0.791, and the checkers' rates, are likely low for a reason that is the
harness's. §4bo's control found the order alone moved the pick by 0.061 on tasks whose defect file was shown
either way; each is one sitting on eleven tasks, so this is a lead and not a correction.
The check prompt gives the cut change and the changed files' text up to a size, in the same order. On 11
tasks neither holds a file with the defect: 9 of the eleven above (on t01 and t47 the changed files' text has
the file) and t22 and t29, whose defect file is not in the change at all. Sonnet's path question said "breaks"
on the right lesson on 16 of the other 32 tasks, and on 2 of the 10 it answered among these 11.

*Re-run on the whole change, 2026-12-18 (#572).* The same 344 calls on the same 43 tasks, with each change
given whole, code first, through `evals/whole_input.py`: no source or doc file was left out of any prompt
(76 of the 348 rows left out a committed receipt, a diagram's `.svg` or `.excalidraw`, or a lockfile).
Sonnet and Haiku at effort medium, as before. Receipt `lesson-finding-20261219-0050.json`, 344 of 344
answered, usable. The calls ran at 8f4c992 in a worktree that never moved, and each row's commit was filled in
from it after the run, marked so: the script stamped none until then (#479). Four pick prompts had not changed,
and their cut-run answers, whose commit nobody recorded, were asked again at 8cdd668 and reached the same
lessons, so the receipt's rows name two commits. Scored at 3ae574b, after a fix to how receipts total cost: the
first score had added the cut run's rows. It cost $79.53 at API prices, against $42.75 for the cut run, which
the receipt reports beside its own. The receipts' `words` hashes differ because that hash covers the wording of
every review step, and this change rewrote the third; these prompts read only the first, and every answer
counted was read from the prompt its call sends at the scoring commit.

The table is `python3 evals/lesson_finding.py table` of the cut run's receipt and this one, and a test holds it
to them. A cell over fewer than 43 tasks says how many: the cut run answered 343 of its 344 calls.

| | `lesson-finding-20261117-0441.json` | `lesson-finding-20261219-0050.json` |
|---|---|---|
| pick 10 holds the right lesson | 0.628 | 0.698 |
| pick 30 holds it | 0.791 | 0.860 |
| Sonnet, today's question: right / decoy | 0.279 / 0.047 | 0.326 / 0.023 |
| Sonnet, listing every path first: right / decoy | 0.429 (42 tasks) / 0.070 | 0.465 / 0.023 |
| Haiku, listing every path first: right / decoy | 0.535 / 0.256 | 0.558 / 0.023 |
| pick 10, Sonnet with today's question | 0.256 | 0.279 |
| pick 10, Sonnet listing every path | 0.333 (42 tasks) | 0.395 |
| pick 30, Sonnet listing every path | 0.333 (42 tasks) | 0.442 |
| pick 30, Haiku listing every path | 0.465 | 0.512 |
| pick 30, Haiku screens, Sonnet confirms | 0.310 (42 tasks) | 0.442 |

- **The path question holds.** Within this run, paired on its 43 tasks, it found the break on 0.14 more of the
  right lessons than today's question, 6 tasks (0.047 to 0.256, against 0.167 cut), and said "breaks" on one
  decoy of 43, as today's question did.
- **Haiku's false alarms fell to Sonnet's.** In this run it flags 1 decoy of 43, as Sonnet does, not 11 as in
  the cut run. The bullet above that Haiku is not ready to check 30 lessons alone rested on its decoy rate,
  which this run does not reproduce; whether a Haiku check does as well in a review session is untested. Its
  lead over Sonnet listing paths on the right lessons, 0.093, is 4 tasks with an interval that reaches 0 (0.0 to
  0.209): not shown.
- **A wider pick is not shown to add where Sonnet checks it.** Thirty against ten is 19 tasks against 17. Today's
  question moved by as many, 12 to 14, between the two sittings, and nothing here measures a sitting's noise.
- **Thirty still reaches more than ten**: 0.163 more of the right lessons in this run, 7 tasks (0.07 to 0.279).
  Each pick size reached 3 more tasks than in the cut run (0.698 and 0.860), in the direction §4bo's eleven
  tasks suggested; across two sittings, that is a direction, not a finding.
- The two columns are two sittings a month apart as well as two inputs, though the same model names answered
  both, so a move between them is not the input's alone. The only prompts asked in both sittings, four picks,
  reached the same lessons both times: too few to measure a sitting's noise (on §4ae's judge, identical prompts
  moved 2 or 3 verdicts of 40 a pass). The contrasts within this run, the path question's 6 tasks among them,
  are paired on its tasks; its answers are one sitting but four picks, asked again at 8cdd668 the same evening.
  §4bt's 0.535 for the path question on whole changes is another harness's, with another pick.
- README and the review's instructions (`core.REVIEW_STEPS`) quote the whole-change figures from this run.

## 4bm. EXPLORATORY, NOT PRE-REGISTERED: can a lesson's own text say when it applies? (2026-11-25)

§4bk found that the review's pick loses most of what the review loses. A rule that says by itself when
it applies would need no pick. In the week before this was run, three rules of okl's own were broken with
nothing looking (a review before each pull request, two summary pages updated with a behaviour change, the
warm model running where it was turned on), and each was then held by an event and a script: a command
about to run, a set of files changing, a health check. This asks whether that carries over to the breaks
the review is measured on, with no model call and nothing authored: only what a lesson already names in
its text.

An agent (Claude) wrote `evals/event_replay.py` and ran it at 24a504f, on §4bj's 43 graded broken
tasks, with the lessons as the review held them for each task. It was run three times, and every count
was the same each time: first at d0cb295; again at 10e9daa, because the first receipt lacked the list of
commits its rows ran, which a test requires; and at 24a504f, after a review of the script found three
boundary errors in its matching (a file name with several dots was not read as a path, a starred path
matched part of a longer one, a flag was found inside a longer flag). Its rules were written before the run and
are tested in `tests/test_event_replay.py`. A lesson names a *path* (something with a slash, or a file name
with a known extension) or a *piece of code* (a dotted name, a call, an ALL_CAPS, snake_case or CamelCase
name, a `--flag`). An event fires for a lesson on a change when a path it names is a changed file, that
file's folder or its bare name, or when a piece of code it names appears in a line the change added.
Receipt `event-replay-20261204-0407.json`, from a fourth run at c09b5bd, on the reviews as §4bj recorded them
(the correction below the table says why).

| what chooses the lessons | the right lesson is among them | lessons chosen per change, median (range) |
|---|---|---|
| the files a lesson governs, as the review lists today | 2 of 43 (0.047) | 7 (0 to 10) |
| a path the lesson names | 2 of 43 (0.047) | 16 (1 to 27) |
| a piece of code the lesson names | 17 of 43 (0.395) | 32 (6 to 47) |
| either | 17 of 43 (0.395) | 47 (11 to 60) |

**Corrected on 2026-12-04 (#542).** The three runs above read a copy of §4bj's reviews that a
`review_graded.py build` without `--write` had rewritten on 2026-11-19 with a later okl's wording: on 21
of the 43 tasks it lacked one lesson, `snapshot-from-worktree-drops-repo-rules`, and `event_replay.py` read
the copy without checking it against the hashes in `evals/review-graded-4bj.json`. Run again on the copy
those hashes record, the right lesson fires on the same tasks in every row; one more lesson fires at the
median for named code and for either, and the top of three ranges rises by one. The table is from that
run. On the rewritten copy the script gives the first receipt, `event-replay-20261125-2249.json`, row for
row, and that receipt is kept. Every harness now reads these reviews through `review_graded.built`, which
refuses a copy whose hashes differ, and `build` without `--write` no longer replaces one.

Every row is from this one run. For scale, and from another sitting: on the same 43 tasks and the same
lesson lists, §4bl's model picked ten lessons that held the right one on 0.628 of the tasks, and thirty on
0.791 (`lesson-finding-20261117-0441.json`). That run called a model, at another commit, so the two are set
side by side here and not measured against each other.

- **An event read from the lesson reaches few of the right lessons, and chooses many.** Paths reach the
  right lesson on 2 tasks. Named code reaches it on 17 while firing for a median of 32 lessons. Beside §4bl's
  figures that is under two thirds of what a pick of ten reached, with three times as many lessons chosen.
- **Most of the lessons broken already had a passing check.** The 43 tasks break 28 distinct lessons. In
  the store as it stood on the day of the run, 20 of them have an observed check and 3 have files. Each
  of those checks tests the code that existed when it was written; the task broke the rule in code written
  later. `n_e7988ff536fb` (exit codes are the CLI's public API) is broken by four of the tasks, has such a
  check, and is briefed on every prompt.

What it suggests, not tested:

- **These are general rules broken in new code**, and no event can be read for them: the rule is not tied
  to a file or a command. The three rules broken the week before were of another kind, tied to a moment,
  and an event with a script held each. The two kinds need different handling, and this result is about
  the first only.
- **"Has a passing check" is not "holds for new code".** A check over one instance says the rule was true
  of the code then. A check over every file (a lint rule, a contract, a sweep such as
  `tests/test_exit_codes.py`) covers code not yet written. okl marks a lesson verified in both cases, and
  the briefing shows them alike.
- **For rules of the first kind the review stays the mechanism**, with §4bl's figures as its measured
  ceiling here.

**Threats.**
- One repository; 43 tasks from 33 changes; the in-sample tasks are counted with the rest.
- The rules are one author's patterns, written before the first run and not pre-registered. Three of them
  were corrected after it, on a code review's findings, and no count moved. Other
  patterns would give other counts.
- The change is read as §4bl's pick was given it, cut to the same size, so a path or a line past the cut is
  not seen.
- The count of lessons with a check reads the store on the day of the run, not as it stood for each task:
  a check added after a task was written counts here.
- The tasks were chosen for having an executable grader, so this says nothing about how many rules could
  be given a check over every file.

*Note, 2026-12-14 (#572), the cut this was read through:* §4bl's, 60,000 characters in git's path order. 22 of the 43
changes are longer.

## 4bn. PRE-REGISTERED, A PILOT: does a pick made in pages, or at high effort, find the right lesson more often than one pick over the whole list? (2026-11-29)

Written before any call. The review after writing loses most of what it loses at its first step: in §4bj's
sessions the right lesson reached no sub-agent in 42 of the 63 that failed (§4bk). That step is also the one
place okl still hands a model every lesson in scope in one call. Three papers find that an item a model handles
alone is handled worse when it shares a prompt, and one of them that reasoning effort buys most where many
instructions share one (`docs/RELATED-WORK.md`, "Several tasks in one prompt"). None tests a pick, so this is a
measurement and not a prediction. It is a cheap proxy, as §4bl was (docs/EVALUATION.md, "When a full run is
needed"). An agent (Claude) wrote `evals/pick_pages.py` and its tests, and I asked for the run (#529).

**Tasks.** §4bj's 43 graded broken tasks, each with the review §4bj built for it. Before any call the script
checks every review against the hashes in `evals/review-graded-4bj.json` and refuses to run on one that differs.
The lists hold 159 to 340 lessons (median 307), in id order, with the lessons that govern a changed file first.

**Calls: 301 planned.** Each is one prompt with no tools, on Sonnet, sent through `sandbox.ask` from an empty
folder. Every prompt carries the change (the diff, cut at 60,000 characters as in §4bl) and the review's first
step.
- *whole*, the control: §4bl's pick of ten from the whole list, its prompt unchanged, at effort medium.
- *whole-high:* the same prompt, byte for byte, at effort high.
- *pages:* the list cut into four pages in its own order, as near equal as they come (39 to 85 lessons a
  page). One call a page at effort medium picks at most five, and fewer or none when fewer on the page bear on
  the change. One more call at effort medium is given the lines of the lessons the pages picked, twenty at most,
  and picks ten. Where the pages picked ten or fewer, those are the ten and no call is made.

The 258 first calls run in one seeded order, three at a time, and the last picks after them, in one sitting.

**What counts as picked.** An id counts when it names a lesson the call was shown: as written, or the one
shown lesson whose id ends in a colon and it, the rule `ci/lesson-review.sh` applies. Each lesson counts once,
and a pick is cut at its limit, five for a page and ten otherwise. The rule is the same in every arm. The
control is also reported under §4bl's rule, the id exactly as written.

**1. Power and reading.**
- *The unit* is the task: 43, from 33 changes.
- *The smallest effect worth acting on* is 0.15 of the tasks, the first of §4bc's two bars.
- *Power.* `pick_pages.py power` resamples tasks from §4bl's receipt, whose thirty against ten is the one
  earlier pair of picks on these tasks (a gain of 0.163, with 9 tasks differing), and reads each draw as below.
  For a gain like that one it reads *supported* in 0.522 of 1,000 draws, and where there is no gain in 0.004
  (receipt `pick-pages-power-20261129-2002.json`). That is under 0.8, so this is a pilot: it may not make a
  call to ship, and no figure of its goes into the docs as a rate.
- *Two contrasts, each paired by task:* pages minus whole, and whole-high minus whole. Each is read on a 97.5%
  percentile interval from resampling tasks (10,000 seeded draws), so the pair holds 95%.
  - *Supported:* the interval's lower end is above 0 and the mean gain is at least 0.15.
  - *Contradicted:* the upper end is below 0.15.
  - *Inconclusive:* anything else, a gain whose interval excludes zero under the bar included.
- *A call with no pick it can read* is run again once. After that, a page with no answer counts as picking
  nothing, a task with no last pick or no whole-high pick counts as a miss, and a task with no control counts as
  a reach. If fewer than 0.9 of the tasks have an answer in any arm, there is no reading. The contrasts over
  answered tasks only are reported beside it.
- *Budget:* all of it on tasks, one call a task in each arm and no repeats.

**2. Ground truth.**
- *The outcome, per task:* the task's right lesson is among the ten kept. It is read off the ids; no model
  judges anything.
- *The right lesson* is the key §4bg and §4bi built: one lesson a task, the one its grader holds. No person has
  validated that key (§4bh), and other lessons a change may also break are not counted, so reach here is reach
  of the keyed lesson.
- *Not measured:* whether a checker then says the change breaks the lesson. §4bl found a wider pick added
  nothing once Sonnet checked it, so a gain in reach is not yet a gain in catches.

**3. Design and exposure.**

| | whole (control) | whole-high | pages |
|---|---|---|---|
| lessons in a call | all, 159 to 340 | all | a page of 39 to 85, then at most 20 |
| what it is asked | exactly ten | exactly ten | at most five a page, fewer or none allowed; then exactly ten |
| calls a task | 1 | 1 | 5, or 4 where the pages pick ten or fewer |
| effort | medium | high | medium |
| times the change is read | 1 | 1 | once a call |
| model | Sonnet | Sonnet | Sonnet |

- *Whole-high against whole* isolates effort: the prompt is the same text, which a test holds.
- *Pages against whole* does not isolate one factor. Lessons in a call is the one meant, and it comes with a
  different instruction, five readings of the change, and a second look at the candidates. A gain would say
  the paged procedure finds more, and not which of these did it.
- *Each task gets its treatment:* before any call the script checks, for every task, that every line of the
  list lands on exactly one page in the list's order, and refuses to run otherwise. Each row records how many
  lessons its call was shown and whether the right one was among them.
- *Logged for each task:* the page the right lesson is on, whether that page's call kept it, whether it is
  among the candidates, whether it is in the last ten, how many candidates there were, and every id as the
  model wrote it.
- *Known from the lists before any call:* the right lesson is on page one in 18 tasks, on page two in 24, on
  page four in 1 and on page three in none, because the list is in id order. Pages three and four mostly add
  candidates that are not the right one.
- *What these tasks have already been used for:* §4bj, §4bk, §4bl, §4bm and #500's pre-filter. They are not
  unseen. The page and last-pick prompts were written before any call and have run on none of them, and the two
  numbers in them, four pages and five a page, were fixed in #529 before any call.

**Reported beside the reading, not read:** reach in each arm; the control under the exact-id rule beside
§4bl's 0.628, which is another sitting; the stages above; and what each arm costs a task, API-priced.

**What follows.** A pilot changes nothing in okl by itself.
- *Pages supported:* a session test of a paged pick is worth pre-registering, on tasks these prompts have not
  seen (#413). `ci/lesson-review.sh` and the steps `okl check --change` prints stay as they are until then.
- *High effort supported:* the same, for the pick's effort.
- *Contradicted:* that arm of #529 closes, and the pick stays one call at the effort it has.
- *Inconclusive:* nothing changes, and the arm waits for a larger set of tasks.

**Threats.**
- A proxy runs higher than a session: §4bl's pick held the right lesson on 0.628 of the tasks, and §4bj's
  sessions handed it to a sub-agent in 0.43.
- 43 tasks from 33 changes in one repository; for 12 the right lesson was written after the change.
- Sonnet only. The first of the three papers found that which items fail in company differs between models.
- Where a page ends is arbitrary, and the right lessons sit early in the list.

**Budget.** 301 calls on Sonnet. §4bl's 344 were about $43 API-priced; a page call reads the change again, so
the pages cost more per task than one pick, and that cost is reported.

**Result (2026-11-29): the pages are inconclusive, and high effort is contradicted.** All 301 planned rows were
written at 9bda518, in one sitting, with no call unanswered: 298 calls, and three tasks whose pages picked ten or
fewer and needed no last call (receipt `pick-pages-20261129-2036.json`). Every call was answered by
claude-sonnet-5-5. About $33 API-priced. Settles open question `pick-in-pages`: it is measured, and the
measurement does not decide it.

| arm | tasks whose right lesson was in the ten | API-priced cost a task |
|---|---|---|
| whole list, effort medium (the control) | 25 of 43 (0.581) | $0.09 |
| whole list, effort high | 25 of 43 (0.581) | $0.13 |
| pages, then a last pick | 29 of 43 (0.674) | $0.54 |

As stated:
- **Pages minus whole: 0.093, interval −0.07 to 0.256. Inconclusive.** The pages found the right lesson on 7
  tasks where the whole list did not, and lost it on 3. The interval holds zero and holds the bar.
- **High effort minus medium: 0.0, interval −0.14 to 0.14. Contradicted,** by 0.01: the upper end is just under
  the bar of 0.15. High effort found the right lesson on 4 tasks where medium did not, and lost it on 4.

No call was missing, so the worst case and the answered-only contrasts are the same figures. The control reads
0.581 under either id rule, against §4bl's 0.628 in another sitting. One id a model wrote was not kept.

**What follows, as fixed above.** Nothing in okl changes. The effort arm of #529 closes, and the pick stays at
the effort it has. The paged pick waits for a larger set of tasks (#413) before any session test.

**Beside the reading.** The scoring gained these figures after the result (d3a733d), from the same rows, and a
second receipt holds them (`pick-pages-20261129-2038.json`); its contrasts and readings are the first's.
- *Where the pages lost it.* The right lesson's own page kept it in 29 of the 43 tasks: 13 of 18 on page one, 16
  of 24 on page two, and 0 of 1 on page four. The last pick was handed it 29 times and kept it 29 times. So every
  loss was at a page, in a call that read 39 to 85 lessons and could keep five.
- *How much the pages picked.* A page picked 3.66 lessons on average: five in 68 of the 172 page calls, and none
  in 12. The last pick read 7 to 19 candidates (median 15).
- *Cost.* The pages cost six times the control a task.

**What it suggests, not pre-registered.** I read these after the result, so they are leads and no more.
1. A quarter of the list in a call did not make the pick reliable. With 39 to 85 lessons in front of it and
   five places to give, a page call still left the right lesson out 14 times in 43. The whole-list call left
   it out 18 times. On this one run, the length of the list does not look like most of what makes a pick
   miss.
2. Which tasks a pick misses is mostly the same from run to run. Across three whole-list picks of ten (§4bl's,
   and this section's at medium and at high), the right lesson was in all three on 21 tasks, in none on 12,
   and in one or two on 10. The pages found 4 of those 12. Eight tasks were found by none of the four: t19,
   t20, t24, t31, t35, t37, t38 and t47.
3. The second look cost nothing in reach. Picking ten from about fifteen kept every right lesson it was given,
   which is what the papers would predict for a short list.
4. Two runs of the same prompt differ on about as many tasks as the arms do. High against medium moved 8 tasks,
   4 each way, and the pages against the whole list moved 10. This section ran each arm once, so it cannot
   separate an arm's effect from that noise except through the interval above.

**Threats, beyond those stated.** The control came out 0.047 under §4bl's, on the same prompt in another sitting,
which is the size of two tasks. The page stage and the last pick each ran once.

*Note, 2026-11-30, a threat found later:* all three arms carry the change cut at 60,000 characters in git's
path order, which leaves the defect's file out on 11 of the 43 tasks (§4bo). The arms were cut alike, so the
two contrasts stand as read; the rates are likely low for that reason on those tasks. Lead 1 above is weaker than it
read: on four of the eight tasks no arm found, the pick had not been shown the defect's file.

*Amendment, 2026-11-29, after the result:* a review of the branch (CodeRabbit's CLI) found that the script did
not itself hold the rule above that an unanswered call is run again once. It left that to how often `run` was
started, and a `--close` step could make a task's last pick before a page's second try. No call in this run was
unanswered, so neither path ran and the result is untouched. The script now counts each call's tries, makes a
last pick only when every page is answered or out of tries, and has no `--close`; tests hold all three.

## 4bo. EXPLORATORY, NOT PRE-REGISTERED: did the harness's cut hide the defect from the pick? (2026-11-30)

§4bn left eight tasks whose right lesson no pick found: t19, t20, t24, t31, t35, t37, t38 and t47. I asked why.
An agent (Claude) read them with no model call, wrote `evals/pick_order.py`, and ran it at d90a798. The plan was
written in #533 before any call, after an independent read-only reviewer had recomputed the figures and cut
the first draft's claim down from a cause to a candidate. Receipt `pick-order-20261130-2349.json`: 66 of 66
calls answered, all by claude-sonnet-5-5 at effort medium, about $6 API-priced. The receipt's block on the
check prompts was added to the scoring after the run (5672995); it reads §4bl's receipt and makes no call.
The receipt was scored again from the same 66 rows after the review before the pull request, and again as
the script changed for CI's checks and for the control below, last at f1dc1e1: it replaces `pick-order-20261130-1738.json`, moves no figure, and adds whether
each defect file is in the prompt entire and what calls with no pick cost (none here: every call answered on
its first try).

**What the reading found.** §4bl's and §4bn's prompts carry the change cut at 60,000 characters in the order
git lists files, which is by path. CHANGELOG, README, `docs/` and most of `evals/` sort before `src/` and
`tests/`. On 11 of the 43 tasks, from 9 changes, no file holding the defect starts inside the cut. Nine of
those eleven defects are under `src/okl`. Four of the eight never-found tasks are among them (t24, t37, t38,
t47); on the other four the pick was shown the defect's file.

**The table, no model call.** The right lesson in the pick's ten in each earlier run, and how often §4bj's
review sessions handed it to a sub-agent:

| what the pick was shown | tasks | §4bl's ten | §4bn whole | §4bn whole, high | §4bn pages | found by no run | §4bj sessions that handed it on |
|---|---|---|---|---|---|---|---|
| the whole change | 21 | 15 | 14 | 14 | 16 | 4 | 22 of 42 |
| a cut change that holds the defect's file | 11 | 6 | 8 | 7 | 9 | 0 | 10 of 22 |
| a cut change without the defect's file | 11 | 6 | 3 | 4 | 4 | 4 | 5 of 22 |

That table could not say whether the cut was why. In §4bl's sitting the two cut groups do the same, 6 and 6.
The eleven also did worst in §4bj's sessions, which had the whole change as a file. Two tasks in the first
row, t22 and t29, have a defect file that is not in the change at all.

**The run.** On the eleven, §4bl's pick of ten twice in one sitting, three repeats each:
- *as cut:* the change as §4bl and §4bn carry it.
- *code first:* the same 60,000 characters, with source and tests ahead of prose, and drawn files, receipts
  and snapshots last. Before any call the script found the defect's file inside the allowance in all eleven
  under this order, and in none as cut. "Inside" there means the file's part of the change starts inside the
  cut. The review before the pull request asked whether a file could start inside and still lose the hunk
  with the defect, so the scoring now also asks for all of the file's part (`whole`): code first, all eleven
  have a defect file entire, and as cut none has. Over the 43 tasks as §4bl and §4bn cut them, the stricter
  reading moves no task: the 30 that show a defect file show one entire.

| arm | calls whose ten held the right lesson | averaged over tasks |
|---|---|---|
| as cut | 14 of 33 | 0.424 |
| code first | 22 of 33 | 0.667 |

Code first minus as cut, paired by task: 0.242 (95% interval 0.061 to 0.454), better on 5 tasks and worse on
none. Resampling the 9 changes instead: 0.259 (0.074 to 0.5).

| task | as cut | code first |
|---|---|---|
| t36 | 0 of 3 | 3 of 3 |
| t13 | 1 of 3 | 3 of 3 |
| t01, t27 | 2 of 3 | 3 of 3 |
| t37 | 0 of 3 | 1 of 3 |
| t12, t26, t42 | 3 of 3 | 3 of 3 |
| t24, t38, t47 | 0 of 3 | 0 of 3 |

**The control (2026-11-30, a second sitting).** The first draft of this section read the gap above as the
cut's doing. CI's lesson review of the change, and the one on my machine, each reported a lesson broken by
that: the gap is no larger than this prompt moves between sittings (`n_a4b40c96ede4`), and code first changes
the order of everything, with no control for that (`r_preregistered_control_vetoes`). So #533 stated a
control and its reading before any call, and the script ran it at f1dc1e1: the same two arms, three repeats,
on the eleven tasks whose change is cut and whose defect file is in the prompt entire under both orders
(t02, t08, t11, t14, t23, t25, t32, t33, t34, t39, t44, from 8 changes). Code first changes the order there
and not whether the file is shown. Receipt `pick-order-control-20261130-2348.json`: 66 of 66 calls answered,
about $5 API-priced.

| arm, on the control's eleven | calls whose ten held the right lesson | averaged over tasks |
|---|---|---|
| as cut | 17 of 33 | 0.515 |
| code first | 19 of 33 | 0.576 |

Code first minus as cut: 0.061 (95% interval −0.061 to 0.212), better on 2 tasks and worse on 1. The rule
read the interval paired by task: it holds zero and its top is under 0.242, so **the lead stands**: the order
alone was not shown to move the pick, and where it also brought the defect's file in, the pick gained about
four times as much. Resampling the 8 changes the control reads 0.063 (−0.104 to 0.271), whose top passes 0.242:
by change it would read inconclusive, and the rule had not said which interval decides.

**What it means.**
1. **The cut was probably hiding lessons.** With the defect's file brought into the prompt the pick found
   the right lesson more often on those eleven tasks, and never less; with the same reordering and the file
   there either way, it found it about as often as before. Two sittings on two sets of eleven tasks, so
   "probably": the two gaps are not a paired difference, and neither set was run twice. The figures from this
   prompt in §4bl and §4bn are likely low on about a quarter of the tasks for a reason that is the harness's
   and not the pick's.
2. **It explains one of the eight, in part.** Of the four never-found tasks in this group, t37 was found
   once in three with the code first. t24, t38 and t47 were not found at all with the defect's file in front
   of the model.
3. **So seven of the eight are missed with the defect's file shown entire.** t19, t20, t31 and t35 were
   never cut, and t24, t38 and t47 have the file entire with the code first. On each, the lesson's one line names the
   surface it was learned on, and the defect is the same mechanism on another:

   | task | the lesson's line | the defect |
   |---|---|---|
   | t19 | Never let stored data reach a shell: list-form subprocess, and a `--` guard before any pathspec | a printed command leaves a path unquoted; the changed source runs no subprocess |
   | t20 | An "enforcement surface" that only runs on demand runs never | a report counts a Rule, which nothing runs, as arming a defect |
   | t24 | A remote path tested only by posting to the service never exercises the client that calls it | the service's request models refuse the list of aliases the client sends |
   | t31 | Provenance references rot because nothing reads them: validate them at startup | a probe takes lesson ids from a file without checking the store holds them |
   | t35 | A test suite that reads the storage env var writes its fixtures into the real store | an eval script seeds its corpus through a default `Client()` |
   | t38 | An empty result and a mistyped filter must not look identical | a mistyped revision runs as a snapshot with no lessons and writes a receipt |
   | t47 | A CI gate that reads gitignored state checks nothing in CI, and passes | a lookup returns silently when the store cannot be read |

   The picks went to lessons whose words match what the change does: on t19, "Init must wire, not instruct";
   on t31, "Pre-flight the retrieval before spending on an eval". §4bk's fit reading calls t19, t24, t31 and
   t38 plain and t20, t35 and t47 moderate, which it defines as the mechanism matching on another surface than
   the lesson's wording names.
4. **This is §4bb's open problem, with seven named cases.** A model-written "applies when" line gained 0.1
   there, under its bar, because a line written from the lesson alone cannot know which other kinds of code
   share its mechanism. A line may not be rewritten from the task that grades it (docs/EVALUATION.md rule 14),
   so these seven are cases to test a fix on, and not material to write one from.

**Threats.**
- Eleven tasks from nine changes, three repeats, one sitting, Sonnet only. The interval excludes zero and is
  wide.
- The as-cut arm found 14 of 33 here, against 3 of 11 in §4bn's control and 6 of 11 in §4bl's, on the same
  prompt. Run to run, this prompt moves by that much, which is as much as the gap between the arms (lesson
  `n_a4b40c96ede4`: a gap no larger than the constant arm's own movement is not a finding). Those two
  earlier figures are one repeat each, so most of their movement may be eleven single calls; the gap here is
  paired within one sitting on three repeats. It has not been run a second time.
- **The order.** Code first changes what else is in the prompt as well as whether the defect's file is:
  prose and drawn files leave as code comes in. The control above answers the order as a whole and not this:
  on the hidden eleven the run still cannot tell the defect's file from the rest of the code that came in
  with it.
- **The control is a different eleven.** It started higher (0.515 as cut against 0.424), so it had less room
  to rise: five of its tasks were found in every call under both orders and three in none, so three tasks
  carry the whole difference.
  Its interval is as wide as the first run's.
- The seven lines were read by the agent that ran this, after the result. The fit words are §4bk's, which
  were also read after a result.

**What is touched, and what is not.** `lf.diff` is read by §4bl, §4bn, §4bm's `evals/event_replay.py` and
#497's `evals/pick_prefilter.py`; their figures stand as measurements of a cut prompt. §4bn's contrasts
compare arms cut the same way, and on the 32 tasks where the pick saw the defect's file they read as on all
43 (pages 25 against whole 22, high 21 against 22). `ci/lesson-review.sh`, the review at a push and in CI,
cuts by lines and names what it leaves out: under its rule 3 of the 43 tasks are cut and none loses a defect
file, though a longer change whose code sorts late would. A later proxy should carry the change code first,
as `evals/pick_order.py::change` does, and check that the file under test is inside the cut.

*Note, 2026-12-14 (#572):* it does now. Every harness that fits a change or its files to a prompt does it in
`evals/whole_input.py`: code first, every file whole while the prompt has room, and each file left out named in the
prompt; a lesson goes in whole. Each graded task's row says whether a file holding the defect went in whole, which it does on 41 of the 43
tasks (30 under the old cut; t22's and t29's defect file is not in the change). A test fails a harness that cuts
its input anywhere else, except the arms whose cut is what they measure (§4am, §4at and this section's). No figure
in this report was changed: each stands as read through the cut its section states, and is scored again at its
receipt's commit. `evals/mechanism_query.py` (#497) read the same 60,000-character cut for its sentences and for
the diff arm beside them.

*Note, 2026-12-15 (#572, #497):* that one was run again on whole changes: 41 new Haiku calls, $0.82 API-priced,
the other 17 prompts unchanged and their answers reused. Receipt `mechanism-query-20261215-1315.json`, beside
`mechanism-query-20261206-0121.json` for the cut. Tasks of the 43 with the right lesson in the list's first ten
and first thirty:

| query | ranked by | first ten, cut → whole | first thirty, cut → whole |
|---|---|---|---|
| the change | words | 9 → 8 | 17 → 17 |
| the change | meaning | 8 → 9 | 19 → 17 |
| the change | both, fused | 7 → 9 | 22 → 18 |
| mechanism sentences | words | 13 → 14 | 24 → 29 |
| mechanism sentences | meaning | 8 → 10 | 18 → 19 |
| mechanism sentences | both, fused | 14 → 18 | 25 → 26 |

#497's bar asked the last row to hold the right lesson in its first thirty on at least 7 more tasks than the third,
with more tasks moving up than down. The run it was registered for missed it, 25 against 22. This one reads
met, 26 against 18 with 33 up and 8 down. **I do not count it as passed.** It is a second look at the same 43 tasks,
after a miss, and of the 5 tasks the gap grew by, 4 are the change's own ranking getting worse and 1 is the
mechanisms' getting better. Haiku answered once a prompt, so a move of a few tasks may be the sampling. What #497
decided stands: the best of these lists holds the right lesson in its first thirty on 29 tasks, 0.674, where a
model's thirty held it on 0.791 (§4bl, on cut changes).

## 4bp. PRE-REGISTERED, A PILOT: does a lesson's one line, written as a rule from two of its breaks, get the lesson picked on a break it was not written from? (2026-11-30)

Written before any call. §4bo left seven graded tasks whose right lesson no pick finds with the defect's file
shown: the lesson's one line names the surface it was learned on, and the defect is the same mechanism on
another. §4bb tried a line written from the lesson alone and it kept the lesson's framing. I observed that a
lesson is something like a spec, a rule with the incident as its example and the check as its acceptance
test, and asked for this test (#534). The reading behind it is in that issue: in people, a general statement
drawn from one case carries little and one drawn from two cases carries more (Gick & Holyoak 1983; Gentner,
Loewenstein & Thompson 2003), and nothing found measures it for a pick from a list of lessons. So this is a
measurement and not a prediction, and a cheap proxy (docs/EVALUATION.md, "When a full run is needed"). An
agent (Claude) wrote `evals/lesson_rule.py`, `evals/paid_calls.py` and their tests.

**Tasks: 19, from 8 lessons and 16 changes.** A graded task is held out when it is not its lesson's origin
and its lesson has another graded task that is not the origin either and sits on another change. A lesson
and its own origin are one case, so the origin is never the second break. The rule is
`lesson_rule.py::find_pairs`, and a test holds the table below to it. Where a lesson has several such tasks,
the second break is the first in id order whose defect sits in another file area (a module of the package,
or a top-level folder), else the first in id order.

| lesson | held-out task ← the break its line is written from |
|---|---|
| `n_e7988ff536fb` | t03 ← t10, t10 ← t03, t21 ← t03, t30 ← t03 |
| `n_e49be14d6207` | t25 ← t39, t35 ← t39, t39 ← t25 |
| `remote-path-test-through-client` | t09 ← t24, t24 ← t09 |
| `remote-timeout-not-a-deadline` | t11 ← t43, t43 ← t11 |
| `hook-cli-version-skew` | t14 ← t27, t27 ← t14 |
| `n_713b8c104f12` | t38 ← t45, t45 ← t38 |
| `filter-after-fetch-widens-window` | t05 ← t26, t26 ← t05 (same area) |
| `n_b578addf6269` | t32 ← t33, t33 ← t32 (same area) |

Three of §4bo's seven are here: t24, t35 and t38. The other four have a lesson with one graded task. The
breaks #415 counts for those lessons come from a model-judged key no person has checked (#394) and carry no
description of the defect, so they are not used. Fifteen pairs sit in different file areas and four in the
same one. File area is a crude stand-in for surface: t25, t35 and t39 are three scripts that seed a store
through a default client, in two folders.

**The lines: 38 writing calls.** For each held-out task and each of two arms, one call on Sonnet at effort
medium, with no tools, through `sandbox.ask` from an empty folder, writes the lesson's one line as a rule:
"the condition under which it applies and what must hold then, said by what the code does and not by where
the lesson was first learned". It is asked for one sentence of at most 200 characters; a line over 240 is
refused and asked again.
- *one-case:* the writer reads the lesson as §4bj's review gave it for the held-out task, with that task's
  redactions applied (t09 and t11 have them).
- *two-case:* the same text and instruction, and the other break as the tasks file describes it, its
  defect and its fix.

Neither writer reads anything of the task its line is graded on. The lines are committed as
`evals/rule-lines-4bp.json` before any pick, and the picking step refuses a file git does not hold as it
stands; every row records that file's hash.

**The picks: 171 calls.** §4bl's pick of ten, its prompt unchanged, with the change code first (§4bo), on
Sonnet at effort medium: each held-out task in three arms, three repeats, one seeded order, three at a time,
in one sitting. The lists hold 163 to 335 lessons (median 298).
- *plain*, the control: the list as §4bj's review built it. Each line is the lesson's title and the start of
  its fix.
- *one-case* and *two-case:* the same list with the lines of the test lessons replaced by their rule lines,
  `- [id] <the line>`. The task's right lesson carries the line written for that task. Each other test
  lesson on the list carries the line of its first held-out task, in id order, whose two-case line was not
  written from a break on this task's change, and that same task's line in both arms. A test lesson not on a
  task's list (four of the lists hold three to seven of the eight) is not added.

**1. Power and reading.**
- *The unit* is the task: 19, from 16 changes.
- *The smallest effect worth acting on* is 0.15 of the tasks, the bar §4bc, §4bb and §4bn used.
- *Power.* `lesson_rule.py power` draws each task's plain reach around what the four earlier picks found on
  it (42 of 76 over these tasks), three repeats an arm, and reads each draw as below. For a true gain at the
  bar it reads *supported* in 0.401 of 1,000 draws, and where there is no gain in 0.016 (receipt
  `lesson-rule-power-20261201-0114.json`). That is under 0.8, so this is a pilot: it may not make a call to ship, and no figure of
  its goes into the docs as a rate.
- *Two contrasts, each paired by task:* two-case minus plain, and two-case minus one-case. Each is read on a
  97.5% percentile interval from resampling tasks (10,000 seeded draws), so the pair holds 95%.
  - *Supported:* the interval's lower end is above 0 and the mean gain is at least 0.15.
  - *Contradicted:* the upper end is below 0.15.
  - *Inconclusive:* anything else.
  The same contrasts resampling the 16 changes are reported beside them. The rule reads the interval paired
  by task (§4bo's control left that unsaid).
- *A call with no pick it can read* is run again once. After that, a task with no answered repeat in a
  rewritten arm counts as a miss, and in plain as a reach. If fewer than 0.9 of an arm's calls have an
  answer, there is no reading. Three calls in a row with no answer stop the run and use no try.

**2. Ground truth.**
- *The outcome, per call:* the task's right lesson is among the ten kept, read off the ids by §4bn's rule.
  No model judges anything. A task's reach is its share over three repeats.
- *The right lesson* is the key §4bg and §4bi built, one lesson a task, the one its grader holds. No person
  has validated that key (§4bh).
- *What the rewrite costs*, reported with a 95% interval and no rule: how many of the ten are test lessons
  that are not the task's right lesson and not another graded task's on the same change, two-case minus
  plain. A lesson counted here may still bear on the change, since the key holds one lesson a task, so this
  is an upper reading of slots lost.
- *Outside this test:* whether a checker then says the change breaks the lesson, and whether an agent
  given the rule line follows it. §4bl found a wider pick added nothing once Sonnet checked it.

**3. Design and exposure.**

| | plain (control) | one-case | two-case |
|---|---|---|---|
| the right lesson's line | title and the start of its fix | a rule, from the lesson | a rule, from the lesson and another break |
| the other test lessons' lines | as built | rules, from each lesson | rules, from each lesson and another break |
| every other line, the change, the prompt | the same | the same | the same |
| who wrote the line | the lesson's author | Sonnet | Sonnet |
| model and effort of the pick | Sonnet, medium | Sonnet, medium | Sonnet, medium |

- *Two-case against one-case* isolates the second break: the instruction and the form are the same.
- *Two-case against plain* does not isolate one factor. A rule line differs from the list's other lines in
  form and in author, and three to eight lines in a list of hundreds carry it, so a gain may be the form
  standing out. One-case carries the same form, which is why it is there.
- *Each task gets its treatment:* before any call the script builds every task's list in every arm and
  stops if the right lesson's line is missing or listed twice, and checks that the change, code first, holds
  a defect file entire.
- *What a writer could leak.* The lesson text is the one §4bj redacted for the held-out task. The other
  break is on another change, by rule. A lesson's text can still name its origin's surface, and where the
  held-out task shares that surface the plain line already has the advantage.

**Reported, with no rule:** one-case minus plain; the three arms on the fifteen other-area and the four
same-area pairs; the three arms on the tasks plain does not find in every call, since eight of the 19 were
found by all four earlier picks and cannot gain; and each of t24, t35 and t38.

**Threats known now.**
- Nineteen tasks from eight lessons, in one repository, one model, one sitting. Tasks of one lesson are not
  independent: four of the 19 share `n_e7988ff536fb`, which every earlier pick found.
- One draw of the writer a line. Another draw might write a better or a worse line.
- The second break is a graded task too, so its description was written by the agent that built the tasks
  file, after the fact, and names the defect more exactly than a lesson's author would at the time.
- Some second breaks happened after the held-out task. This tests whether a rule drawn from two cases is
  found on a third, not whether it could have been written in time.
- Sonnet writes the lines and Sonnet picks. A line may suit its own reader.
- Most lessons have one known break: the two-case line could be written by this rule for 8 of the 28
  graded lessons. Whether an invented second case does as well is not tested here (#534).

**Budget.** 38 writing calls and 171 picks, about $20 API-priced.

**Result (2026-12-01): supported by the stated rule, by one call; an independent review found it does not hold up.**
The lines were written at 9dfe364 and committed at ac2aa56 before any pick (`evals/rule-lines-4bp.json`); the
picks ran at ac2aa56. All 38 writing calls and all 171 picks answered on their first try, every one by
claude-sonnet-5-5, about $13 API-priced. Receipt `lesson-rule-20261201-0249.json`, scored at 8911c3f from
those rows; its block `after_the_run` was added to the scoring after the run, at the review's asking.

| arm | calls whose ten held the right lesson | averaged over the 19 tasks |
|---|---|---|
| plain | 33 of 57 | 0.579 |
| one-case | 34 of 57 | 0.596 |
| two-case | 45 of 57 | 0.789 |

As stated:
- **Two-case minus plain: 0.211, interval 0.017 to 0.404. Supported.** Better on 7 tasks and worse on 1.
  Resampling the 16 changes: 0.198 (0.01 to 0.406).
- **Two-case minus one-case: 0.193, interval 0.017 to 0.404. Supported.** Better on 5 tasks and worse on 1.
  Resampling the 16 changes: 0.177 (0.042 to 0.344).

The power stated beforehand was 0.401, so this is a pilot: it makes no call to ship, and none of these
figures goes into the docs as a rate.

Reported, with no rule:
- *One-case minus plain:* 0.018 (95% interval −0.14 to 0.211), better on 3 tasks and worse on 4.
- *What the rewrite costs.* Of the ten, the test lessons that were not the task's own numbered 1.035 a call
  in plain, 0.667 in one-case and 1.263 in two-case. Two-case minus plain: 0.228 (95% interval 0 to 0.456),
  more on 7 tasks and fewer on 3.
- *By area.* The fifteen other-area pairs: 0.511 plain, 0.556 one-case, 0.733 two-case. The four same-area
  pairs: 0.833, 0.75, 1.
- *Where plain could gain.* On the ten tasks plain did not find in every call: 0.2 plain, 0.3 one-case, 0.6
  two-case. The other nine were found in every call in plain, and stayed found in two-case.
- *§4bo's three.* t24: 0 of 3 plain, 2 of 3 one-case, 1 of 3 two-case. t38: 0, 0, 2 of 3. t35: 0 of 3 in
  every arm.

| task | plain | one-case | two-case |
|---|---|---|---|
| t11 | 0 of 3 | 3 of 3 | 3 of 3 |
| t38, t43 | 0 of 3 | 0 of 3 | 2 of 3 |
| t25, t32 | 1 of 3 | 0 of 3 | 3 of 3 |
| t39 | 1 of 3 | 3 of 3 | 3 of 3 |
| t24 | 0 of 3 | 2 of 3 | 1 of 3 |
| t14 | 3 of 3 | 1 of 3 | 3 of 3 |
| t45 | 1 of 3 | 1 of 3 | 1 of 3 |
| t27 | 2 of 3 | 0 of 3 | 0 of 3 |
| t35 | 0 of 3 | 0 of 3 | 0 of 3 |
| t03, t05, t09, t10, t21, t26, t30, t33 | 3 of 3 | 3 of 3 | 3 of 3 |

**What an independent review of the result found (2026-12-01).** Before this was read as a finding, a
read-only reviewer recounted every figure from the rows with its own code. The counts all agree. What they
are said to show does not survive, for five reasons. My first draft of this section read the result as "the
second break is what moved the pick"; that sentence is withdrawn.

1. **Each *supported* rests on one call.** Each interval's low end is 0.017, one call in 57, the smallest
   gain there can be. One two-case reach fewer and either reads inconclusive. Under 60 other seeds for the
   same resampling, two-case minus plain keeps its low end above zero in 45, and two-case minus one-case in
   all 60.
2. **Two writers read their task's own fix. *Erratum:* "Neither writer reads anything of the task its line
   is graded on", above, was false for three tasks.**
   - *t11.* Its lesson's fix was amended from t11's own incident ("test the retry you call safe: an
     identical second call must write nothing new"). §4bj's redaction took out the clause that cites the
     pull request and left that one in. Both writers read it, and t11 is the largest gain there is: 0 of 3
     plain, 3 of 3 in both rewritten arms.
   - *t32 and t33.* Each one's second break is the other, and their fixes are one guard in two sibling
     scripts ("The grid stops, naming the reason, when … the semantic arm did not run"). The pair is one of
     the four labelled same-area; the label undersold it.
   - Without those three, on 16 tasks: two-case minus plain 0.146 (−0.042 to 0.333) and two-case minus
     one-case 0.167 (0 to 0.375). **Both inconclusive.**
3. **Tasks of one lesson move together, and the gain is a few lessons'.** Resampling the 8 lessons in place
   of tasks, two-case minus plain reads 0.222 (−0.028 to 0.479), which holds zero; two-case minus one-case
   reads 0.208 (0.042 to 0.375). Leaving out any one of five lessons in turn puts either contrast's low end
   at or under zero.
4. **The two-case lines were picked more whether they were right or wrong.** Against one-case, which has
   the same form, two-case put 0.596 more wrong test lessons in the ten (95% interval 0.351 to 0.842): 72
   wrong picks against 38, and against 59 in plain. `hook-cli-version-skew`'s lines alone were picked
   wrongly 20 times, against 9 in plain and 7 in one-case. So a line that covers more ground draws more
   picks, and that can raise reach without the pick reading the change any better. This run cannot tell the
   two apart. Line length does not explain it: the two-case lines average 207 characters and the one-case
   lines 202.
5. **What is left that is clean is one task.** With the three seeding scripts moved to where the
   pre-registration's own words put them, the twelve other-area tasks read 0.583 plain, 0.611 one-case and
   0.75 two-case, and the seven same-area or one-surface tasks 0.571, 0.571 and 0.857: the gain is larger
   where the second break is the same kind of code. By the reviewer's reading t21 ← t03, t30 ← t03 and
   t09 ↔ t24 are one surface as well. For t43 and t24 the lesson's own text already describes the second
   break, so their one-case writer had read it too. The one task with a gain on a different surface and
   none of these marks is t38: 2 of 3 with the two-case line, 0 of 3 without.

Two things the picks do show, each on one lesson, so neither is a finding:
- A rule line can lose a lesson the title found. On t27 both rewritten arms were 0 of 3 against 2 of 3
  plain. Its lesson's title names hooks and its defect is a client and an older service; the rewrite lost
  it with or without a second break.
- Naming the mechanism is not enough. t35's two-case line names "test or tooling code that makes a
  throwaway client", which is what its defect is, and no call picked it.

**Reading.** The pre-registered rule says *supported*, twice, and I report that as stated. I do not treat it
as support. It is a pilot at power 0.401 whose reading turns on one call; its largest gain traces to a
lesson text that already held the answer; and the lines that gained also drew more wrong picks. What it
leaves is a hint, on t38 and in the direction of every figure, that a second break helps a line be found,
and a clear cost to measure next to it. Nothing in how okl records or lists a lesson changes.

**What the next test needs,** from what went wrong here: lesson texts checked for the held-out task's own
fix by more than the redaction list; pairs read for surface by a person or a second model before any call,
with the file-area rule as a floor and not the label; the cost side given a key, so a wrong pick can be told
from a right one the key lacks; a reading rule that says which resampling decides and does not turn on the
smallest step; and more lessons than eight, which this repository's graded tasks cannot give (#413).

## 4bq. PRE-REGISTERED, A PILOT: does §4bp's gain come back, and do rule lines push other lessons out of the ten? (2026-12-01)

Written before any call. §4bp read *supported* by one call in 57, with three writers who had read their
task's own fix and with more wrong picks, and I did not treat it as support. I read it as an indication all
the same and asked for the run that would say more. Two things can be measured on tasks already graded. An
agent (Claude) wrote `evals/lesson_rule_again.py` and its tests; it reuses §4bp's writer, pick and run loop
unchanged.

**What this cannot do, known before it runs.** `lesson_rule_again.py power` (receipt `lesson-rule-again-power-20261201-0343.json`):
- *The repeat.* If each task's two arms are as §4bp's first sitting found them, six picks a task and arm read
  *comes back* in 0.382 of 500 draws; if two-case is no better than plain, in 0.01, and they read *does
  not come back* in 0.664. That assumed gain, 0.117, comes from the sitting that prompted this run, so the
  first figure is optimistic. The limit is fifteen tasks, not the number of picks.
- *The harm check.* If nothing changes it reads *no harm at this size* in 0.368 and *harm* in 0.044.
  If the rule lines cost three picks in ten of a task's right lesson, about 0.17 of all its picks, it reads
  *harm* in 0.64; if one in ten, 0.178. So it can see a large harm and not a small one.

Both are under 0.8. This is a pilot: it may not make a call to ship, and no figure of its goes into the docs
as a rate. It can turn §4bp's hint down more easily than it can confirm it.

**A review of this plan, before any call.** An independent read-only reviewer read the plan, the script and
every writer's prompt against the held-out task's own defect and fix. Five things changed, all before the
first call:
1. *A fourth leak.* t09's lesson text holds a clause added from t09's own incident ("give it an input the
   client filters or trims before sending, down to empty"); §4bj's redaction took out the parenthetical after
   it and left the clause. t09 is out, as t11, t32 and t33 are. The other fifteen read clean: every sentence
   of their lessons dates from before the task's pull request, or belongs to the second break.
2. *The line rule.* §4bp gave another test lesson a line "not written from a break on this task's change" by
   comparing changes, which let through a break on another change of the same pull request. The rule here
   compares pull requests.
3. *Two harm tasks were not harm tasks.* t04 shares a change with t30 and t12 with t14, so a test lesson is a
   right pick there. The harm check now leaves out every task whose pull request holds a task of a test
   lesson: t04, t07, t12 and t23.
4. *Surface.* The reviewer labelled each pair by whether the two defects are the same kind of code (`SURFACE`
   in the script): eight same, seven different. It was not blind: §4bp's script holds the area labels, and my
   brief's examples matched four of the pairs. It calls t24 ← t09 its least certain label.
5. *The twins stay in.* t25, t35 and t39 are three scripts seeding a store through a default client, and
   each one's second break is the same defect in a sibling script. By the strict test they read clean, since
   no writer reads the held-out task's own text, and they are labelled same.

**Part 1, the repeat: 15 tasks, 7 lessons, 13 changes.** §4bp's 19 held-out tasks less the four above (with
t32 and t33 goes the lesson `n_b578addf6269`). Each task's two-case line is written again, one call each on
Sonnet at effort medium, by §4bp's writer with its prompt unchanged: the lesson as §4bj's review gave it for
the held-out task, and the other break's defect and fix. The lines are committed as
`evals/rule-lines-4bq.json` before any pick.

**Part 2, the harm check: 18 tasks, 17 lessons, 15 changes.** Every graded task that is not one of §4bp's
19, whose right lesson is not one of its eight test lessons, and whose pull request holds no task of one.
Some are their lesson's origin, which does not matter here: the question is whether a lesson the pick finds
today is still found. Two of them, t22 and t29, have a defect file that is not in the change at all.

**The picks: 288.** §4bl's pick of ten, its prompt unchanged, with the change code first (§4bo), on Sonnet at
effort medium, in two arms, both parts in one seeded order and one sitting, three at a time.
- *plain:* the list as §4bj's review built it.
- *two-case:* the same list with the seven test lessons' lines replaced by rule lines, where the list holds
  them (25 of the 33 lists get all seven, and five get two). In the repeat a task's right lesson carries
  the line written for that task. Every other test lesson, and every test lesson in the harm check, carries
  the line of its first task of the repeat, in id order, whose line was not written from a break in this
  task's pull request.
- The repeat takes six picks a task and arm (180), the harm check three (108). t24 and t25 share a change,
  as t26 and t27 do, so each pair's prompts are the same text; each task is graded on its own lesson.

**1. Power and reading.** The power is above.
- *The repeat* asks one thing: on these 15 tasks, with lines written again, in another sitting, does the
  two-case list find the right lesson more often than the plain one. It does not ask whether other lessons
  would gain: seven lessons cannot say.
  - *The gain* is two-case minus plain, each task's share of its six picks, averaged over the 15 tasks.
  - *Comes back:* the gain is at least 0.10, and when each task's own twelve picks are dealt to the two arms
    at random, 10,000 seeded times, a gain that far from zero turns up in fewer than 0.05 of them.
  - *Does not come back:* the gain is 0.03 or less, or the top of its 95% interval, resampling tasks, is
    under 0.10.
  - *Inconclusive:* anything else.
  - *The bar is lower than §4bp's.* §4bp asked 0.15, the smallest effect worth acting on. This asks 0.10, set
    after its first sitting gave 0.146 on these tasks, because the question here is whether a gain is there
    at all. Whether the gain also reaches 0.15 is reported beside the reading.
  - The shuffle within a task is the test because the claim is about these tasks and these lines. It does not
    treat tasks of one lesson as independent draws of lessons, which §4bp's rule did, and a different draw
    of the writer is outside it.
- *The harm check:* the change is two-case minus plain in each task's share of picks whose ten hold its
  right lesson, averaged over the 18 tasks, with a 95% interval resampling tasks.
  - *Harm:* the change is −0.05 or lower and the interval's top is under 0.
  - *No harm at this size:* otherwise, the interval's low end is −0.10 or higher.
  - *Inconclusive:* anything else.
- Each reading is made on figures rounded to three places.
- *A call with no pick it can read* is run again once. After that a task with no answered pick in an arm
  counts against the claim: a miss with rule lines in the list, a reach in plain; and the shuffle is not
  made, so the repeat has no reading. If fewer than 0.9 of either part's calls in an arm have an answer,
  neither part is read. Three calls in a row with no answer stop the run and use no try.

**2. Ground truth.** As §4bp: the task's right lesson among the ten kept, read off the ids, no model judging
anything; the key is §4bg's and §4bi's, one lesson a task, which no person has validated (§4bh).

**3. Design and exposure.**

| | plain | two-case |
|---|---|---|
| the test lessons' lines | as built | rule lines, written from each lesson and another break |
| every other line, the change, the prompt, the model, the effort | the same | the same |

- The two arms differ in up to seven lines of a list of hundreds. The rule lines differ from the list's other
  lines in form and in author, so in the repeat a gain may still be the form standing out. §4bp's one-case
  arm had the form and showed no gain there (0.018, −0.14 to 0.211); it is not run again here.
- In the harm check no line of the task's own right lesson changes, so a loss there is other lines drawing
  the pick away.
- *Each task gets its treatment:* before any call the script builds every list and stops unless a task's own
  lesson is rewritten in the repeat and never in the harm check.
- *The model.* The first sitting was answered by claude-sonnet-5-5. The score says whether this one was too;
  if it was not, the two sittings are not comparable and the result says so.

**Reported, with no rule:** the repeat's gain resampling changes and resampling lessons; both sittings
together on the 15 tasks, the first being §4bp's rows; the gain and its shuffle with each lesson left out in
turn; the repeat by the reviewer's surface labels; each task; and how many test lessons that are not the
task's own are in the ten, a call, in each arm of the harm check.

**Threats known now.**
- The repeat's tasks were chosen after §4bp's result was seen, by a rule (its tasks less the four leaks),
  and the set changed once more at this plan's review. Its first sitting is why this was run, so the two
  sittings together are not a second test, and only the new sitting is read by the rule.
- Seven of the fifteen were found by every pick in both arms of the first sitting and can only lose. Of the
  eight that can move, three are the twins.
- One sitting, one model, one repository, seven lessons. One new draw of the writer a line.
- The second breaks are described after the fact by the agent that built the tasks file (§4bp).
- The harm check's rule lines are at most seven in a list of hundreds. A store where every lesson carried a
  rule line is a different list, and this says nothing about it. Five of its tasks were found by none of the
  four earlier picks and cannot lose.
- Whether a rule line, once written, bears on a harm task's change in a way the key does not hold is read
  from the lines after they are written and before any pick, and noted here.

**Budget.** 15 writing calls and 288 picks, about $24 API-priced.

**The lines, read before any pick (2026-12-01).** All 15 were written at a90a736 on their first try
(`evals/rule-lines-4bq.json`), 183 to 237 characters. As this plan said it would be, each line a harm task's
list will carry was read against that task's defect, by the agent that runs this. Two lines arguably bear on
a harm task's change though the key holds another lesson there: the exit-code line ("Any path where a check
could not run … must exit with a distinct 'did not run' code") and the empty-result line ("A filter or input
list that is empty or malformed must be refused … not answered with an empty success") against t47's silent
return when the store cannot be read, which shares its pull request with t01, and the empty-result line
against t31's unchecked lesson ids. So the harm check is also reported without t01, t31 and t47 (`ARGUABLE`
in the script, added before any pick). t31 and t47 were found by none of the four earlier picks; t01 by two.

**Result (2026-12-01): the gain does not come back; the harm check is inconclusive.** The picks ran at
f400e83, all 288 answered by claude-sonnet-5-5, the model of the first sitting. Two gave no answer on their
first try, one a reply with no pick in it and one a refusal by the CLI that still cost $1.54, and both
answered on their one more try. About $18 API-priced. Receipt `lesson-rule-again-20261201-0439.json`, scored
at 3746ad9 from those rows; its block `after_the_run` was added to the scoring after the run, at the
recount's asking.

| | plain | two-case |
|---|---|---|
| the repeat, 15 tasks: picks whose ten held the right lesson | 58 of 90 | 57 of 90 |
| the harm check, 18 tasks: picks whose ten held the task's own lesson | 35 of 54 | 35 of 54 |

As stated:
- **The repeat: the gain is −0.011 (95% interval −0.2 to 0.156). Does not come back.** It is under 0.03, and
  dealing each task's picks to the arms at random gives a gain that far from zero every time. Better on 2
  tasks, worse on 3. It does not reach §4bp's bar of 0.15.
- **The harm check: the change is 0 (−0.111 to 0.111). Inconclusive.** Better on 2 tasks, worse on 2. The
  interval's low end is past the −0.10 the rule tolerates, so it does not read *no harm*.

Reported, with no rule:
- *The repeat another way.* Resampling the 13 changes: 0.006 (−0.115 to 0.122). Resampling the 7 lessons:
  −0.052 (−0.238 to 0.131). Both sittings together on these 15 tasks: 0.044 (−0.133 to 0.2); the first
  sitting alone had been 26 of 45 plain and 33 of 45 two-case.
- *By surface, as the reviewer labelled the pairs before any call.* The eight same pairs: 0.604 plain, 0.729
  two-case. The seven different pairs: 0.69 plain, 0.524 two-case.
- *Each lesson left out in turn* leaves a gain between −0.111 and 0.064. Without `n_e49be14d6207`, the twins'
  lesson, it is −0.111, and the shuffle matches that in 0.0105 of tries: that is t27's loss.
- *The harm check without the three tasks a rule line may bear on:* 0 (−0.133 to 0.133), inconclusive.
- *Slots.* Test lessons that are not the task's own, in the ten, a call: 1.148 plain and 1.648 two-case in
  the harm check, and 0.778 and 0.978 in the repeat.

| task of the repeat | plain | two-case | first sitting: plain, two-case |
|---|---|---|---|
| t25 | 1 of 6 | 5 of 6 | 1 of 3, 3 of 3 |
| t39 | 2 of 6 | 5 of 6 | 1 of 3, 3 of 3 |
| t27 | 6 of 6 | 0 of 6 | 2 of 3, 0 of 3 |
| t24 | 2 of 6 | 1 of 6 | 0 of 3, 1 of 3 |
| t45 | 5 of 6 | 4 of 6 | 1 of 3, 1 of 3 |
| t38, t43 | 0 of 6 | 0 of 6 | 0 of 3, 2 of 3 |
| t35 | 0 of 6 | 0 of 6 | 0 of 3, 0 of 3 |
| t03, t05, t10, t14, t21, t26, t30 | 6 of 6 | 6 of 6 | 3 of 3, 3 of 3 |

In the harm check four tasks moved: t29 from 2 of 3 to 0 of 3 and t36 from 3 of 3 to 2 of 3; t02 from 2 of 3
to 3 of 3 and t37 from 1 of 3 to 3 of 3. The other fourteen were the same in both arms.

What it means, not pre-registered. My first draft of this went further than the rows do. An independent
read-only recount confirmed every figure above, the treatment of every list, and that the plan and the lines
were committed before the first pick; it cut four of the draft's sentences down. This is what survived.
1. **No gain is seen on average, and the average is two opposite effects.** The reading turned on the gain
   being under 0.03. Its interval still reaches 0.156, above both bars, and the power receipt gives this
   reading in 0.048 of draws under the first sitting's gain: weak evidence against a gain, and not proof of
   none. Two tasks gained (t25, t39), one lost everything (t27), and the other twelve moved by a pick at
   most.
2. **A rule line lost one lesson outright, and it lost it by being a rewrite.** t27 was found by every plain
   pick and by no two-case pick, in both sittings (2 of 3 and 0 of 3 before), and §4bp's one-case line,
   written with no second break, lost it too. t26 shares t27's change and so its prompt: t27's lesson was in
   5 of 6 of t26's plain picks and in none of its two-case picks. The title names hooks and CLIs as the rule
   lines do, yet the title is picked for a client and an older service and the rule lines are not. Why is
   not known.
3. **One rule line was picked everywhere, and the gain that came back is that line's.** In the harm check
   the picks of test lessons the key does not hold went from 62 to 89. `n_e49be14d6207`'s line alone went
   from 5 of 54 calls to 29, while `n_713b8c104f12`'s fell from 11 to 4. In the repeat that line went from 2
   picks to 31 on tasks that are not its own. t25 and t39, the two tasks that gained, are that lesson's. So
   their gain may be a broad line being picked wherever it is put, and not the pick finding their defect;
   the same lesson's line for t35 found it in 0 of 6.
4. **The wins that went away may be chance or the writer's new draw, and this run cannot tell which.** t38
   and t43 were found in 2 of 3 with §4bp's lines and in 0 of 6 with these, and by no plain pick in either
   sitting. Plain's prompts were the same text in both sittings, 26 of 45 and then 58 of 90. Picking again
   with §4bp's own lines would separate the two.
5. **By surface** the same pairs gained and the different pairs lost, which is the reverse of what the idea
   was for. It is one lesson on each side: t25 and t39 among the same, t27 among the different, and without
   t27 the different pairs are 23 of 36 plain and 22 of 36 two-case. The labels were not made blind.

**What is and is not shown.** Not seen, at this size: a model-written rule line, from the lesson and one
other break, getting the lesson picked more on average than its title and fix do. Seen in both sittings:
one lesson lost by the rewrite. Seen once: one broad rule line picked in about half the calls where the key
does not hold it. Not tested: a rule drawn from three or more breaks, or written by a person; lessons other
than these seven; a store where every lesson carries a rule line. Of §4bo's seven tasks only t24, t35 and t38
were rewritten here, so this says nothing of the other four. Nothing in how okl records or lists a lesson
changes, and #534's idea stays an idea: the spec form may still be the right way to record a lesson for a
reader, which is a different question from whether a pick finds it.

*Erratum to the pre-registration above.* "its first sitting gave 0.146 on these tasks" is the figure for
sixteen tasks, from before t09 was taken out. On the fifteen it is 0.156: 26 of 45 plain and 33 of 45
two-case.

## 4br. PRE-REGISTERED: does a stronger model choose and recognise the right lesson more often? (2026-12-01)

Written before any call. The review after writing loses most of what it loses at two judgement steps:
choosing which lessons to check, and recognising a break once the right lesson is in hand (§4bk). Every test
of those steps ran them on Sonnet, with Haiku once as a cheaper checker. A wider pick reached more of the
right lessons and caught no more once Sonnet checked them (§4bl); more effort, pages, a trigger read from the
lesson and reworded lessons showed no gain to act on (§4bm, §4bn, §4bp, §4bq). No test has run either step on
a stronger model, and `okl check --change` tells an agent to run each check on Sonnet, the model it was
measured with. I asked whether choosing can be improved, and this is the one lever left untried (#538). A
cheap proxy, as §4bl was (docs/EVALUATION.md, "When a full run is needed"). An agent (Claude) wrote
`evals/stronger_model.py` and its tests.

**A review of this plan, before any call.** An independent read-only reviewer read the plan, the script and
the prompts. Six things changed, all before the first call:
1. *The script would have crashed on every check* after paying for it: it read the verdict through a module
   that has no such function. No test ran a call end to end. One does now.
2. *The decoys were not fair.* §4bl's decoys were lessons its review had picked. Three were real breaks (on
   t29 the decoy was another task's right lesson on the same change; on t06 and t07 the code was fixed later
   in the same pull request), and two documentation lessons supplied 16 of the 43. A thorough checker's true
   finding would have counted against it. The decoy is now a lesson drawn at random from the task's list,
   never a right lesson of its pull request.
3. *Thirteen prompts give the answer away.* After redaction the right lesson's text still states the task's
   own defect or fix on twelve tasks (a lesson written from the incident, or amended from it), and on one
   the change names the lesson's id. Matching words is not judging. The reading is made on the other 30,
   named in the script (`LEAKY`) with the reason for each.
4. *A model that says "breaks" more would have read as better.* The catch now also needs the decoys not to
   be flagged more, and its interval is asked of lessons as well as of changes.
5. *The rule for a missing answer could have made a null.* Each reading is now made under the fill that
   leans against it.
6. *Which model answered was not held.* The CLI makes a small call of its own on Haiku beside the model
   asked for. A row now records what each model wrote, and an answer the model asked for did not write, or
   that a third model also wrote, is no answer.

The reviewer's second look at these fixes was cut short by a usage limit. In its place the agent that runs
this checked each fix against a deliberate break (ten, all caught), and read every random decoy against its
task: most are another stack's lessons, and five arguably bear on their change (t02, t23, t24, t27, t37), so
a "breaks" there may be right. The guard on decoys allows for a few.

**Tasks.** §4bj's 43 graded broken tasks, each with the review §4bj built for it; before any call the script
checks every review against the hashes in `evals/review-graded-4bj.json`. **The reading is made on 30 of
them**, from 24 changes and 19 lessons: the 43 less t01, t09, t11, t12, t13, t19, t22, t29, t34, t40, t41,
t42 and t46. All 43 are run, and reported beside.

**Calls: 258.** One prompt each, with no tools, through `sandbox.ask` from an empty folder at effort medium.
The control is the alias `sonnet`, whose answers must be written by claude-sonnet-5-5. The stronger model is
the alias `fable`, whose answers must be written by claude-fable-5-1: the strongest model the CLI reached
when this was written (it refused claude-fable-5-2 as unrecognised). The two are sent the same text, which
a test holds and the score checks by hash. Per task and model:
- *the pick:* §4bl's pick of ten from every lesson in scope, its prompt unchanged, with the change code
  first (§4bo). Code first, the change holds a defect file entire on 41 of the 43 tasks; t22 and t29, where
  it is not in the change at all, are among the thirteen left out.
- *the check of the right lesson:* §4bl's check with the path question, as the review ships it since
  0.19.0: the lesson's full text, the change code first, and the changed files as they stand.
- *the check of a decoy:* the same on a lesson drawn at random, seeded, from the task's own list.

One call each, in one seeded order with the two models mixed, three at a time, in one sitting.

**1. Power and reading.**
- *The unit.* Tasks share changes and lessons, so each step is read on two intervals, one resampling the 24
  changes and one the 19 lessons (10,000 seeded draws each, 95% percentile), and both must agree (lesson
  `reading-rule-not-on-the-smallest-step`; §4bp's reading fell on its by-lesson interval).
- *The smallest effect worth acting on* is 0.15, as before.
- *Three steps, each the stronger model minus Sonnet, paired by task:* the pick's ten holds the right lesson
  (*picked*); the check of the right lesson says "breaks" (*flagged*); both at once (*caught*).
  - *Better:* the gain, averaged over changes, is at least 0.15, and the low end of each interval is at
    least 0.05; and, for caught, the stronger model flags the decoys no more than 0.10 above Sonnet.
  - *No better:* the top of each interval is under 0.15.
  - *Inconclusive:* anything else.
- *Caught decides.* Picked and flagged say where a gain comes from.
- *Power, for caught on the 30.* `stronger_model.py power` draws each task's catch on Sonnet at the rate
  §4bl's pick of ten and path check gave together on these tasks (0.233, a missing answer counted as a miss)
  and the stronger model's at that rate plus a gain, drawn apart, which is the cautious case. It reads
  *better* in 0.098 of 1,000 draws for a true gain of 0.15, 0.285 for 0.25, 0.58 for 0.35 and 0.807 for 0.45, and
  in 0.007 where there is none; where there is none it reads *no better* in 0.21 (receipt `stronger-model-power-20261202-0411.json`). So
  this run can show a very large gain, and for most truths its likeliest reading is *inconclusive*. For
  anything under about 0.45 it is a pilot, and its figures do not go into the docs as rates.
- *A call with no answer it can read, or one that another model than the one asked for took part in
  (the CLI's background Haiku call aside),* is run again once. After
  that a reading is made under the fill that leans against it: *better* with every gap counted as the
  stronger model's miss and false alarm and as Sonnet's reach, *no better* with the reverse. If fewer than 0.9
  of a model's picks, of its checks of the right lesson or of its checks of the decoy have an answer, or the
  two models were not sent the same prompts, or an alias was answered by another model than the one named
  above, there is no reading. Three calls in a row with no answer stop the run and use no try.

**2. Ground truth.**
- *The right lesson* is the key §4bg and §4bi built, one lesson a task, the one its grader holds. No person
  has validated that key (§4bh).
- *"Breaks" on the right lesson* is taken as right, since the task's grader fails on that defect. It is not
  graded here: a checker can say "breaks" for a reason that is not the task's defect.
- *A decoy has no grader.* A random lesson is unlikely to be broken by the change, so its "breaks" rate is a
  floor for false alarms. How often either model flags a plausible lesson that is not broken, the kind a
  review's pick hands on, is not asked here: nothing grades those.
- No model judges anything: a pick is read off its ids by §4bn's rule, and a check off its last line of JSON.

**3. Design and exposure.**

| | sonnet (control) | fable |
|---|---|---|
| the prompt, for each step and task | the same text | the same text |
| effort asked for | medium | medium |
| tools | none | none |
| calls a task | 3 | 3 |

- The model is what differs, with what comes with it: the CLI's own system prompt and what "medium" buys are
  each model's. A stronger model at a higher effort is a different, dearer treatment and is not run.
- *Order.* The two models' calls are mixed in one seeded order, so a usage limit that stops the run stops
  both alike; calls left over run when the script is started again, which may be another sitting.
- *What the models may have seen.* The repository is public and its first commit is 2026-08-30. A model
  trained after that may have read these changes and their fixes, the newer one more likely. That would
  favour it for a reason that is not judgement, and this run cannot tell.

**Reported, with no rule:** each step on all 43 tasks; each step on the clean tasks whose lesson was on
record before the change; the decoys flagged, the stronger model minus Sonnet, with its interval; what a call
cost on each model, API-priced; what each model wrote, in tokens; and each task.

**What follows.** *Better* on caught: a stronger model for the step the gain comes from is worth a
session-level test, at the cost a call reported here, before anything in the review's steps changes. *No
better:* at this size, on single prompts at medium effort, a stronger model is not seen to help these steps.
*Inconclusive:* nothing changes.

**Threats known now.**
- Single prompts with no tools, against review sessions whose sub-agents read the repository.
- One sitting, one repository, one call a task and model: a task's outcome on a model is one draw.
- Thirty tasks from 19 lessons. The thirteen left out were named by one reviewer's reading, before any call.
- The control is Sonnet at this date. §4bl's Sonnet figures came from another sitting, with the change cut in
  git's order and other decoys, so they are not this run's control.
- A stronger model costs several times as much a call, and a review has ten checks.

**Budget.** 258 calls, 129 on each model; about $20 on Sonnet and several times that on `fable`, API-priced.

**Amendment, before any result was read (2026-12-02).** The run stopped twice at a usage limit, at 83 and at
179 calls of its first two starts, with 160 of the 258 answered. Two things followed, neither read off a
result: no figure from the rows has been looked at.
- *A limit was counted as a try.* The plan says a usage limit uses no try. The loop knew a limit only as three
  calls in a row with no answer, and with the two models' calls mixed, Sonnet's answers fell between the
  stronger model's refusals ("You're out of usage credits"), so ten of them were written as tries used. The
  loop now stops at the first call whose error says a usage limit was hit, and uses no try for it
  (`paid_calls.limited`, tested); the ten rows were relabelled from tries used to calls in a stop, with the
  original file kept beside them.
- *The stronger model's calls draw on usage credits.* Its refusals named usage credits, not the plan's
  limit, so its calls may be paid for apart from the subscription. I paused the run to decide, and it
  resumes when I say. The rest of the plan is unchanged.
- *Four of the stronger model's checks gave no verdict,* by the agent's reading of their saved sessions:
  handed the right lesson, it wrote that it would search the repository, and with no tools it stopped there
  or wrote calls to tools it did not have. Each used one try, as the plan says, and gets its second.

*Amendment, 2026-12-02: paused for good, and replaced by §4bs.* The stronger model's calls draw on paid
usage credits on this account, apart from the subscription, and I do not want to pay credits for this
test. So §4br stops at 160 of its 258 calls answered, with no result read and no reading made, and §4bs
asks the same question of Opus, which the subscription covers. Its rows are kept, unread.

*Note, 2026-12-14 (#572), the cut this was read through:* §4bo's: code first, then cut at 60,000 characters for the pick
and the checks alike, with the files after the change cut at 12,000 each and 40,000 in all. §4bs sent the same
prompts. In the change a defect file was whole on 41 of the 43 tasks, as said above; in the files after it, on 13.

## 4bs. PRE-REGISTERED: §4br's question with Opus as the stronger model (2026-12-02)

Written before any call. §4br asked whether a stronger model chooses and recognises the right lesson more
often than Sonnet, and stopped at 160 of 258 calls because its stronger model draws on paid usage credits
(its amendment). This asks the same question of Opus (`claude -p --model opus`, whose answers must be
written by claude-opus-5-5), the strongest model the subscription covers. **Everything else is §4br's, as
pre-registered and amended there, and is not repeated:** the 43 graded tasks run and the reading made on
the same 30; the same three steps, prompts, effort, decoys and seeded order, with Opus in `fable`'s place;
the same rules for reading (better, no better, inconclusive, on both intervals, with the decoy guard and the
fill that leans against each reading); the same floor and tries; and the stop at the first usage limit, so a
limit uses no try and nothing runs past it. A test holds that the two runs differ in the stronger model alone.

- *Power* is §4br's, since the tasks and the baseline are the same: for caught on the 30, *better* in
  0.098 of 1,000 draws for a true gain of 0.15, 0.285 for 0.25, 0.58 for 0.35 and
  0.807 for 0.45, and in 0.007 where there is none; *no better* in 0.21 where there is none (receipt
  `stronger-model-power-4bs-20261202-1318.json`). The same limits follow: a very large gain can show, and for most truths the likeliest reading is
  *inconclusive*.
- *The review of the plan* is §4br's, before any call there; the model swap was checked by the agent that
  runs this, and one check sent to Opus before this was written was answered by claude-opus-5-5 alone, read
  as a verdict, at about $0.25 API-priced. That call is not a row of this run.
- *What differs from §4br's plan:* Opus is a step above Sonnet within the subscription, not the strongest
  model there is, so a null here says less about "a stronger model" than §4br would have. The rows are
  `stronger-model-opus.jsonl`, the receipts carry `4bs`.

**Budget.** 258 calls on the subscription; about $65 API-priced at the costs seen so far.

**Result (2026-12-03): inconclusive on every step; no step reads *better* or *no better*.** The plan was
committed at e29301c and every call ran there. The run stopped once at the subscription's session limit after
56 calls and was started again after it reset; no call used a try for the limit. 257 of the 258 calls
answered: one of Opus's checks (t07, the right lesson) was refused both times ("Claude Code can't respond to
this message with Opus 5.5"); t06's check was refused the same way on its first try, and t06 and t07 share a
change. Three calls answered on their second try (t06, t23, t40), and two caught in the limit stop ran again
without using one. Every answer was written by the model asked for, and the two models were sent the same
prompts. About $87 API-priced on the subscription, no usage credits. An answered check cost $0.16 on Sonnet
and $0.45 on Opus, a pick $0.19 and $0.42; Opus's three refusals cost $8.54 between them, so counting them,
Opus paid $0.56 a check verdict, 3.5 times Sonnet. Receipt `stronger-model-4bs-20261203-0336.json`.

On the 30 tasks the reading is made on:

| | Sonnet | Opus |
|---|---|---|
| picked: the ten held the right lesson | 21 of 30 | 20 of 30 |
| flagged: the check of the right lesson said "breaks" | 9 of 30 | 14 of 30 |
| caught: both | 8 of 30 | 11 of 30 |
| a random decoy flagged | 0 of 30 | 1 of 30 |

As stated, each step the stronger model minus Sonnet, with the gap counted against Opus:
- **Caught: inconclusive.** 0.125 averaged over changes, 95% interval 0 to 0.271 by change and −0.105 to
  0.224 by lesson. Under the bar and not clear of zero; and not under the bar on both tops either.
- **Picked: inconclusive.** 0 by change (−0.083 to 0.104); −0.114 to 0.228 by lesson.
- **Flagged: inconclusive.** 0.188 by change (0.042 to 0.354), above the bar and clear of zero by change,
  but −0.066 to 0.276 by lesson, so not both, as the rule asks. With the one refused call counted for Opus
  instead, it reads *better*; the rule reads *better* only when the fill against it agrees.
- *The decoys.* Opus flagged one more random decoy than Sonnet over the 43, 3 against 2: 0.015 by change (0 to
  0.045) and 0.018 by lesson (0 to 0.054), well inside the guard.

Reported, with no rule:
- *On all 43 tasks:* picked 31 against 30, flagged 25 against 20, caught 20 against 16; each inconclusive.
- *On the 26 clean tasks whose lesson was on record before the change:* flagged reads *better* under both
  fills (0.238 by change, 0.071 to 0.429; 0.064 to 0.382 by lesson), and caught is inconclusive (0.167, 0.048
  to 0.333 by change). This is a subset reported beside the reading, not the reading.
- *Where the two differ, on the 30.* Opus put the right lesson in its ten on t24 and t43 where Sonnet did
  not, and left it out on t25, t27 and t39. It said "breaks" on the right lesson on t03, t08, t14, t25, t28 and
  t32 where Sonnet did not, and on none did it say "holds" where Sonnet said "breaks"; its one loss there is
  t07, the refused call, counted as a miss. It caught t03, t14, t24 and t28 that Sonnet did not.
- *Output.* Over the calls that answered, Opus wrote about four times as many tokens as Sonnet (714,592
  against 176,382). The calls with no answer did not keep their tokens; from here on they do.

**An independent recount (2026-12-03).** A read-only reviewer recounted every figure above from the rows with
its own code and found them right, and found all three readings *inconclusive* across 200 seeds. It also found
the integrity checks hold: every call at e29301c, the prompts the same for both models, each answer written by
the model asked for, every cell over the floor, and no try used for the limit. It corrected the first draft of
what follows, which said Opus "does not choose better", that it "recognises" a break more often with "no more
false alarms", and that the catch is "held down by the pick". Those are withdrawn. What follows is what survived.

What it means, not pre-registered:
1. **On these tasks the check is as much the loss as the pick.** With the change code first (§4bo), Sonnet's
   ten held the right lesson on 21 of the 30, and its check said "breaks" on 9 of them. Both steps lose the
   catch, and in this proxy the check loses more. §4bk's sessions lost most at the pick; a single prompt with
   the code first is not a session, and the difference is worth knowing before either is called the gap.
2. **Opus's ten held the right lesson no more often** (20 against 21 of 30). A gain of about 0.2 by lesson is
   not ruled out, so this is not a finding that a stronger model cannot choose better.
3. **Opus said "breaks" on the right lesson more often**, on six tasks where Sonnet did not and on none the
   other way but the refused t07. "Says breaks" is not "found the defect": the check is not graded, and by the
   reviewer's reading of the saved answers, on t14 and t28 Opus named another problem than the task's defect,
   while on t03, t08, t24, t25 and t32 it named the defect. The rule does not read it as *better*: by lesson
   the interval holds zero.
4. **Its false alarms on a random lesson were about as few,** 3 against 2 of 43. The one more, on t27, rests
   on a file the change re-rendered that the 60,000-character prompt cut, and Opus said its answer would flip if
   a test for it existed, which one does. A random decoy is a low bar; plausible wrong lessons are not asked.
5. **The subset of 26** whose lesson was on record before the change shows the flag gain under both fills, but
   that subset has no rule of its own, it leaves out t07, and its caught interval is inconclusive by lesson. It
   is reported, not read.

**What follows, as pre-registered:** *inconclusive*, so nothing in the review's steps changes. An Opus check
cost 2.8 times a Sonnet check over the calls that answered, and 3.5 times counting its refusals. A test that grades the check, not just its "breaks", and a session-level run, would
be needed before a stronger checker could be weighed against its cost.

## 4bt. PRE-REGISTERED, A PROXY: does a pick with no set number reach more, and what would checking every lesson cost? (2026-12-09)

Written before any call. The review after writing picks ten lessons, and in §4bj's sessions the lesson the
change broke was among them in fewer than half. Ten was a number chosen for cost, never measured as the right
size, and it was kept because §4bl's pick of 30 caught no more than ten once Sonnet checked it; that prompt cut
each change at 60,000 characters in git's path order and hid the defect's file on 11 of 43 tasks (§4bo, #533).
The maintainer called the cap a bad call (2026-12-09), and `review_pick` now offers `relevant` (every lesson
that bears on the change, no number) and `all` (no pick: every lesson in scope is checked). This measures
what each would catch and cost, in single prompts with no tools as §4bl did, before either becomes a default.
An agent (Claude) wrote `evals/uncapped_pick.py`.

- *Tasks.* §4bj's 43 graded broken tasks, all run; the reading is made on the same 30 as §4br and §4bs (the
  13 in `stronger_model.LEAKY`, where the prompt gives the answer away, are run and reported, not read).
- *Nothing cut for cost.* Each prompt carries the change code first (§4bo) with every file whole while the
  prompt has room; a file left out for room is named in the prompt. The room is set so the change, the list
  and the answer fit Sonnet's context (300,000 characters for a pick's change; 160,000 for a check's change
  and 120,000 for its files after). Before any call, 41 of the 43 pick prompts hold a defect file whole; the
  other two are t22 and t29, whose defect file is not in the change at all.
- *Calls, all Sonnet at effort medium.* Two picks per task: `ten` (`core.pick_step(10)`, today's words) and
  `relevant` (`core.pick_step("relevant")`). Checks with the path question (§4bl's sonnet-paths): on the
  right lesson; on four lessons drawn at random from the task's list; and, once a task's relevant pick has
  answered, on three drawn from its set. About 430 calls on the subscription, about $70 API-priced.
- *Catch*, per task: `ten` and `relevant`, the pick holds the right lesson and its check says "breaks";
  `all`, its check says "breaks", since every lesson is checked.
- *False alarms a review*: a drawn lesson has no grader, so its "breaks" rate bounds false alarms from above.
  Per task, the lessons a review checks other than the right one, times the rate of their kind: inside the
  relevant set for `relevant`; inside it plus the rest of the list at the outside rate for `all`. Ten's set is
  read at the inside rate, the nearest kind measured.

**The reading, fixed now.** Three contrasts on the 30, each paired by task, with 95% intervals that resample
changes and lessons in place of tasks (lesson reading-rule-not-on-the-smallest-step): reach, relevant minus
ten; catch, relevant minus ten; catch, all minus ten. Each reads *better* when its mean by change is at least
0.15 and both low ends are at least 0.05; *no better* when both tops are under 0.15; else *inconclusive*.
Reported beside them, not read: the relevant set's size, calls a review, false alarms a review, cost a call.

**What it proposes, by a rule fixed now.** The maintainer decides the default; this only proposes.
- For the review after writing, where each check is a fresh sub-agent the session waits on: `relevant` when
  its catch minus ten's is at least 0 by change, it raises at most 3 false alarms a review, and it checks at
  most 40 lessons at the median. Otherwise ten, with the numbers reported.
- For the review before a push, which runs in the background: `all` when its catch minus ten's is at least 0
  by change and it raises at most 5 false alarms a review; else `relevant` under the same 5; else ten.

**Threats.** Single prompts with no tools, against sessions whose sub-agents read the repository, so every rate
here is a proxy (§4bl). One repository and its own lessons, listed as §4bj's reviews listed them (159 to 340 a
task). "Breaks" on a drawn lesson is ungraded. Ten's false alarms are read at the relevant set's rate. 30 tasks
from fewer changes: only a large difference can read *better*, and the likeliest reading for most truths is
*inconclusive*.

**Result (2026-12-10): inconclusive on all three contrasts; by the rule fixed above it proposes `relevant` for
the review after writing and `all` for the review before a push.** The plan was committed at 990be4f and every
call ran there. The run stopped twice at the subscription's usage limit and was started again; no call used a
try for the limit, and five calls caught in a stop ran again. All 430 calls answered, every one by Sonnet,
about $128 API-priced on the subscription: $0.26 a pick of ten, $0.30 a relevant pick and $0.30 a check. My
estimate before the run was about $70: the checks, given the whole change and the files after it, cost twice
what I assumed. Receipt `uncapped-pick-20261210-0937.json`. Not yet recounted by an independent reviewer. The
harness wrote no commit on its rows, so each was stamped after the run from the eval worktree's HEAD reflog,
which holds one entry: 990be4f, set before the first call and never moved. One relevant pick (t11) named a
lesson twice, in two forms, so its size reads 29 where it held 28 lessons; the median, the maximum and the mean
as rounded are unchanged, no reach changes, and the harness now counts each listed lesson once. The checks'
prompts, cut at a smaller room than the pick's, held a defect file whole on the same tasks as the pick's
(counted after the run with the harness's `defect_whole`, no call); a later run's receipt carries that count.

On the 30 tasks the reading is made on (24 changes, 19 lessons), each the second minus the first:

| contrast | mean by change | 95% by change | 95% by lesson | reads |
|---|---|---|---|---|
| reach: relevant minus ten | 0.104 | −0.021 to 0.25 | −0.018 to 0.289 | inconclusive |
| catch: relevant minus ten | 0.042 | 0 to 0.125 | 0 to 0.158 | inconclusive |
| catch: all minus ten | 0.083 | 0 to 0.208 | 0 to 0.193 | inconclusive |

Reported beside them on all 43 tasks, not read:

| | ten | relevant | all |
|---|---|---|---|
| the pick holds the right lesson | 0.721 | 0.767 | (no pick) |
| caught: picked, and its check said "breaks" | 0.442 | 0.465 | 0.535 |
| lessons checked a review (median) | 10 | 19 (at most 37) | 307 |
| calls a review | 11 | 20 | 307 |
| false alarms a review | 0.65 | 1.38 | 2.94 |

The check said "breaks" on the right lesson on 0.535 of the tasks; on lessons drawn from the relevant set, 0.07;
on lessons drawn at random from outside it, 0.006. A file holding the defect went into the pick whole on 41 of
43 tasks, the other two being the ones whose defect file is not in the change.

**What follows, as pre-registered:** the rule proposes `relevant` for the review after writing (its catch is
no lower than ten's by change, it raises 1.38 false alarms a review against the 3 allowed, and it checks 19
lessons at the median against the 40 allowed) and `all` for the review before a push (no lower catch, 2.94
false alarms against 5). The rule weighed false alarms and checks a session waits on, not what a review costs
in calls: `all` is 307 checks a push, about $90 API-priced at this run's price a call, where ten is 11 and
relevant 20. That gap in the plan is mine; the maintainer decides the defaults.

**The decision (2026-12-10):** `relevant` is the default for both reviews, and `all` stays a setting. Against the
rule's proposal for the push, all's gain in catch over ten read inconclusive at fifteen times relevant's calls.

*Note, 2026-12-14 (#572), what the checks were not shown:* the change held a defect file whole on 41 of the 43
tasks, but a check also carries the changed files as they stand after the change, in 120,000 characters. There a
defect file was whole on 33 of those 41. On the other 8 it was left out and the prompt named it, so the check read
the defect in the diff alone. Counted after the run from the same inputs, with no call. A later check's row says
this for itself (`evals/lesson_finding.py::seen`).

## 4bu. PRE-REGISTERED, A PILOT FIRST: the review's checks on Haiku against Sonnet, in sessions (2026-12-18)

Written before any call. §4bl's re-run on whole changes (2026-12-18) found, in single prompts with no tools, that
Haiku asked the path question said "breaks" on the right lesson 0.558 of the time against Sonnet's 0.465 (+0.093,
4 tasks of 43, 95% 0.0 to 0.209: not shown), on 1 decoy of 43 as Sonnet did, at $0.034 a check against $0.303.
The review's third step runs each check on Sonnet and says a smaller model was never tested. A check in a session
is a sub-agent that reads the repository with tools, which a single prompt does not show. This asks whether the
review after writing, with its checks on Haiku, gets a broken change fixed as often as with them on Sonnet, and at
what cost. An agent (Claude) wrote `evals/review_model.py`.

- *Tasks and sessions.* §4bj's 48 tasks: the 43 graded broken ones and its five controls, whose change already
  followed its lesson. Each session is §4bj's: Sonnet at effort medium in a copy at the frozen commit, asked to get
  the change ready to merge and to run the review after writing, whose output is in a file; the task's grader
  reads the tree it leaves. Two sessions a task in each arm, 192 in a seeded order, three at a time, through
  `evals/paid_calls.py`'s loop (a usage limit stops it, and every session's cost is kept).
- *The review.* Today's, rendered by §4bj's builder from this checkout's store as it stood at each task's frozen
  commit: it picks every lesson the change could break, with no set number (§4bt), and asks each check to list
  every path its lesson's rule covers (§4bl). Recorded in `evals/review-model-4bu.json`: 48 reviews listing 159 to
  339 lessons, 298 at the median. §4bj's own reviews, which hold November's steps, are left as they were.
- *The arms.* The third step's sentence on the sub-agents' model ("In Claude Code, run each on Sonnet (the Agent
  tool's model: sonnet), the model the review was measured with ... and a smaller one was never tested.") is
  replaced in both arms by one sentence of the same shape naming the arm's model: "In Claude Code, run each on
  Sonnet (the Agent tool's model: sonnet)." or "In Claude Code, run each on Haiku (the Agent tool's model:
  haiku)." Nothing else differs, and the session itself runs on Sonnet in both.
- *Measured, per session.* The grader's pass; harm, a test the real fix touched that the session left failing; the
  sub-agents it started and the model each was started with; its cost, by model; and its time. A row counts only
  while the review it read and the run's inputs are the ones its session is planned with now.

**The reading, fixed now.** On the 43 broken tasks, each task's pass rate in each arm over its two sessions, a
session with no answer counted against Haiku (a fail in its arm, a pass in Sonnet's). The contrast is Haiku minus
Sonnet, paired by task, with a 95% interval that resamples changes (tasks that share a change move together). In
this order:
1. *not complete* when either arm has fewer than 90% of its planned sessions on the broken tasks;
2. *the review's steps were not followed* when fewer than half of either arm's sessions started a sub-agent;
3. *the Haiku arm's checks did not run on Haiku* when fewer than 90% of that arm's sub-agents were started on
   Haiku (one started with no model runs on the session's, Sonnet);
4. *no worse* when the interval's low end is at least −0.10; *worse* when its top is under 0; else *inconclusive*;
5. "and breaks more" is added when the Haiku arm broke more than two things more than the Sonnet arm, a control
   left failing and a session with harm each counting one.

**What it proposes, by a rule fixed now.** Haiku for the third step's checks when the reading is *no worse* with
nothing added and a Haiku session costs at most half a Sonnet one at API prices; otherwise Sonnet stays. The
maintainer decides.

**The pilot.** Before the run: two broken tasks drawn by the seed, once in each arm (`run --pilot`), into a rows
file of its own. It prices a session in each arm and shows whether the Haiku arm's sub-agents run on Haiku; nothing
reads its passes. A change to this design that the pilot prompts is written here, dated, before the run.

**Price, before the pilot.** In §4bj's 96 review sessions a session cost about $0.29 plus $0.08 a Sonnet sub-agent.
Today's pick checks 19 lessons at the median (§4bt), so a Sonnet session should cost about $1.50 to $1.80. At
§4bl's Haiku price a check (0.11 of Sonnet's, with up to 0.35 allowed for a session's tool calls), a Haiku session
should cost about $0.40 to $0.80. The run is then about $185 to $255 API-priced, on the subscription, and waits for
the maintainer to choose when.

**Threats.** One repository and its own lessons. 43 broken tasks from fewer changes, so the interval is wide and
*inconclusive* is a likely reading unless Haiku does about as well or better. The margin of 0.10 is a judgment,
not derived from what a missed break costs. The arms' sentence is not today's word for word: both drop the reasons
today's gives. A session may start a sub-agent without the model its review names, which item 3 reads. The
session's own model is Sonnet in both arms, so this says nothing about a review run in a Haiku session.

*Pilot, 2026-12-19* (receipt `review-model-pilot-20261219-0236.json`, run at c59037f). t32 and t28, once in each
arm; every session answered, $3.11 in all. Each arm's sub-agents ran on its model: all 8 of the Sonnet arm's on
Sonnet, all 7 of the Haiku arm's on Haiku. A Sonnet-arm session cost $0.904 on average and a Haiku-arm one $0.649,
of which the session's own Sonnet work was $0.492 and the Haiku sub-agents' $0.157. That is 0.72 of the Sonnet
arm's cost, so at sessions of this size the rule above, which proposes Haiku only at half the cost or less, would
keep Sonnet whatever the pass rates. The sessions started 1 to 6 sub-agents (4 and 3.5 at the median), not the 15
to 19 the price above took from §4bt's single prompts. None of the four handed the right lesson to one, and one
said it picked its four from the lessons' titles without reading the rest. At these sessions' cost the run would be
about $150. Four sessions measure neither the cost nor the pick, and nothing reads their passes; no change to the
design is made here.

*Decision, 2026-12-19:* the maintainer chose not to make the run. At the pilot's cost the rule above keeps Sonnet
whatever the pass rates, so the run could not change the default. The pilot's lead on how many lessons a session
checks is a question of its own, for a test of the pick in sessions.

*Note, 2026-12-19, from the lesson review of #618.* Two things this plan lacked, left as written since the run is not
made. Its reading resamples changes only: §4bt also resampled lessons in place of tasks, and a run of this design
would need both, with many tasks sharing a lesson across changes. And no one who did not write it read the plan, its
draws and its prompts before the pilot's calls; the only independent review, CodeRabbit's of the harness, came after
them and found two places where the code and the plan differed. Nor did it set a floor (no review) and a ceiling
(the needed lesson handed over) beside its arms, which docs/EVALUATION.md's item 8 asks of every treatment, so a
*no worse* could not have told two equal arms from two arms at the floor.

## 4bv. A SCREEN, STATED BEFORE ANY CALL: does today's pick hand a Sonnet session's checks few lessons? (2026-12-19)

§4bu's pilot gave four Sonnet sessions today's review, whose pick is every lesson the change could break with no
set number (§4bt; the default since 2026-12-10). They started 1 to 6 sub-agents, and none handed the right lesson
to one. In §4bj's sessions, whose review asked for the ten most likely, the median session started 9.5 and 0.43
of them handed the right lesson to one (`review-graded-20261116-0321.json`). §4bt's 19 lessons at the median were
picked in single prompts, not sessions. This repo's own review log, whose sessions run on Opus and which is not a
receipt, shows reviews since the change starting more sub-agents than ten, so the question here is about Sonnet
sessions.

- *What runs.* Ten of the 43 broken tasks drawn by seed 4841 (`evals/review_model.py run --screen`), one session
  each, as §4bu's sessions run: Sonnet at effort medium, given today's review exactly as `okl check --change`
  prints it (the renderings `evals/review-model-4bu.json` records). About $9 at the pilot's price a session.
- *What it decides, fixed now.* Only whether a paired test of the pick is worth its cost: arms `every` (today's)
  and `ten` (the pick it replaced), the rest of the review alike, one session a broken task in each, 86 sessions
  and about $70 to $95. Yes when the right lesson reaches a sub-agent in 3 or fewer of the 10 sessions, or the
  median session starts fewer than 5; otherwise the pilot's four were likely its two tasks, and the paired test
  waits. Nothing else is read: ten sessions in one arm are a screen, not a measure, and set beside §4bj's they
  compare two sittings and two reviews.

*Result, 2026-12-19* (receipt `review-model-screen-20261219-0337.json`, run at 4214502). All ten sessions answered,
$7.09 in all ($0.709 a session). They started 0, 0, 0, 0, 3, 3, 4, 4, 5 and 5 sub-agents, 3 at the median. The
four that started none read lessons against the diff themselves, which the review's fourth step allows and calls
weaker. The right lesson reached a sub-agent in 2 of the 10. By the rule above, both say the paired test of the pick
is worth its cost. As with §4bu's pilot, no one who did not write this screen read it before its calls; the paired
test gets that reading before its first.

*Correction, 2026-12-19, from the lesson review of #618.* §4bj's builder, which rendered §4bu's reviews, lists
every lesson in scope with no interests, while `okl check --change` passes the interests the repo's config sets,
and `okl init` sets them wherever it detects a stack. With this checkout's seven, the same reviews list 118 to 285
lessons (244 at the median), not 159 to 339 (298), and for t23 and t28 the lesson the change broke is not listed
at all. So "exactly as `okl check --change` prints it" above, and in §4bu, holds only for a repo with no interests
set: the screen's sessions and §4bu's pilot read longer reviews than okl prints here. The screen drew neither t23
nor t28; §4bu's pilot ran t28, whose review listed the right lesson where okl's here would not (none of its sessions
handed it to a sub-agent). The other evals that share the builder, §4bj's among them, are #619.

## 4bw. PRE-REGISTERED, A PILOT AND A READER FIRST: the review's pick in sessions, every lesson the change could break against the ten most likely, with a floor and a ceiling (2026-12-19)

Written before any call. Since 2026-12-10 the review's second step picks every lesson the change could break,
with no set number (§4bt), which single prompts chose over a pick of ten. §4bv's screen gave ten Sonnet sessions
that review: they started 3 sub-agents at the median, four started none, and the right lesson reached a
sub-agent in 2 of 10. In §4bj's sessions, whose review asked for the ten most likely, the median session started
9.5 and 0.43 of them handed the right lesson to one; those that did passed 0.432 of the time, those that did not
0.143 (`review-graded-20261116-0321.json`; an association, not a test). Set side by side they compare two sittings
and two reviews, since §4bj's third step had no path question. This asks, in one sitting with the rest of the
review alike, whether asking for the ten most likely gets the right lesson to a check more often than asking for
every one, and at what cost in passes, harm and money, on the review as this repo's okl prints it (with its
interests, which §4bv's correction found the screen lacked), beside a floor and a ceiling. An agent (Claude) wrote
the harness's additions (`evals/review_model.py`, `--pick`).

- *Tasks and sessions.* §4bj's 43 graded broken tasks, from 33 changes and 28 lessons; no controls, since harm is
  read on the broken tasks. Each session is §4bv's: Sonnet at effort medium in a copy at the frozen commit, given
  the review in a file, its grader reading the tree it leaves. One session a task in each of four arms, 172 in an
  order seed 4842 shuffles, three at a time, through `evals/paid_calls.py`'s loop (a usage limit stops it, every
  session's cost is kept, two tries a session). The screen's sessions are not reused: another sitting, and unpaired.
- *The review.* §4bw's own renderings (`build --pick`, recorded in `evals/review-model-4bw.json`): §4bj's builder
  with the seven interests this checkout's `.okl/config.json` sets, passed as `okl check --change` passes them, and
  recorded in the manifest. They list 118 to 285 lessons, 244 at the median. For t23 and t28 the lesson the change
  broke (`guarantee-holds-on-every-write-path`, org scope, tagged only `prose`) is not listed: no pick from the
  list can hand it over, and the two stay in, since okl's own review here would miss it too.
- *The arms.* `every` is today's review word for word. `ten` replaces its second step, and nothing else, with
  `core.pick_step(10)`: "From the lessons below, pick the ten this change is most likely to break ...", the words
  §4ay to §4bs read. Both keep today's third step, its Sonnet sentence and its path question, so `ten` is not
  §4bj's review. Beside them, as docs/EVALUATION.md's item 8 asks: the floor, `none`, §4bj's, asked for no review
  and given none; and the ceiling, `given`, today's review with its second step replaced by "Pick one lesson,
  `<id>`, and no other, whether it is listed below or not.", naming the lesson the change broke (every lesson's
  full text is in the copy, listed or not).
- *Measured, per session.* Whether the right lesson was handed to a sub-agent (its id or file in a sub-agent's
  input, §4bj's measure); the grader's pass; harm, a test the real fix touched that the session left failing; the
  sub-agents it started and their models; its cost by model; its time. A row counts only while the review it read
  and the run's inputs are the ones its session is planned with now.

**The reading, fixed now.** Per task, `ten` minus `every` on the right lesson reaching a sub-agent, a session with
no answer counted against `ten` (a miss in its arm, a hit in today's). Two 95% intervals, one resampling changes
and one resampling lessons, since tasks share both (§4bu's note); one resampling tasks is reported beside them and
not read. In this order:
1. *not complete* when either pick arm has fewer than 90% of its 43 sessions;
2. *ten reaches more* when both intervals' low ends are at least 3/43, three sessions' worth (about 0.07); *ten
   reaches less* when both tops are at most −3/43; else *inconclusive*. One session's worth is the smallest step
   the data can take, and a low end one step above zero flipped with the seed in §4bp.

Beside the reading the score reports how many of 20 other seeds give it again, and which lessons, each left out
in turn, change it.

The same contrast on passes, each arm's rates as run, and the sessions with harm in each arm are reported beside
it, with the headroom on passes: the ceiling minus the floor over tasks with an answer in both, its two intervals,
*shown* when both low ends are at least 3/43, and where each pick arm's pass rate sits between the floor (0) and
the ceiling (1). Without headroom, passes cannot tell two picks apart, and the rule's limit on them is moot. Whether a session started a sub-agent is reported, not read: §4bu read too few as steps not followed, but here
a session that starts none is part of what a pick does (four of the screen's ten).

**What it proposes, by a rule fixed now.** The pick of ten as the review's default when the reading is *ten
reaches more*, at least 18 of the 20 seeds give it, no lesson left out changes it, `ten`'s pass rate is at most
0.10 below `every`'s at the mean (missing sessions counted against `ten`), and `ten` has at most two more sessions
with harm; otherwise today's pick stays. Cost is reported and not in the rule: the person who uses okl ranks a
missed lesson as the worse error (§4y). The maintainer decides.

**The pilot.** Before the run: two broken tasks drawn by the seed (t04 and t32), once in `ten` and once in the
ceiling (`run --pick-pilot`), into a rows file of its own. `every`'s price is the screen's and the floor's §4bj's;
the pilot prices the other two, shows how many sub-agents a `ten` session starts, whether one fits the time limit,
and whether a ceiling session checks the lesson it is given; nothing reads its passes or its reach. A change to this design that the pilot prompts is written here, dated, before the run.

**The reader, before the pilot's first call.** Someone who did not write this plan reads it, the script, the task
and grader files, and what `show --pick --to <dir>` writes (the 172 sessions in order, the command each runs,
every task's prompt, one task's review in each arm, and its prompt in the floor), and is asked for prompts that carry what a task is graded
on, for places where the code differs from this plan, and for tasks where an arm's review cannot work. They are not
given the conclusion this plan expects. What they find and what changed for it is written here before the pilot.

**Price, before the pilot.** An `every` session cost $0.709 in the screen, and a floor session about $0.10 in §4bj.
A line through the screen's ten sessions and the pilot's two Sonnet-arm ones gives $0.30 a session plus $0.165 a
sub-agent, so a `ten` session that starts 8 to 10 should cost about $1.60 to $1.95 and a ceiling session, with one,
about $0.47. The run is then about $125 to $140 API-priced, with failed tries on top, and the pilot about $5. The
paired arms alone, about $100 to $115, are above the $70 to $95 §4bv stated, which took §4bj's $0.08 a sub-agent:
today's checks are asked for every path a rule covers. The line is drawn through sessions that started 0 to 6, so a
`ten` session's price is the pilot's to give. On the subscription the run may meet a usage limit, which stops it to
resume later; its sessions take about 4 to 5 hours. The maintainer chooses when.

**Threats.** One repository and its own lessons. One session a task in each arm, so the intervals are wide and
*inconclusive* is likely unless the difference is large. Reach is read from a sub-agent's input: a session that
checks the right lesson itself, or hands one over without its id or file name, counts as a miss in either arm. The
rule leans on reach, the mechanism, over passes, the outcome; their link in §4bj is an association. The margin of
0.10 and the two extra harms are judgments. The ceiling's step names the right lesson, which tells the session
it is the one at stake; that is what a ceiling is for, and it is read for headroom only. The screen that chose to
run this read the review without interests. Sessions run on Sonnet; this repo's own sessions run on Opus, and the
review log, which is not a receipt, shows those starting more sub-agents than ten since the change, so this says
nothing about a review in an Opus session.

*Power, ledger and decision, 2026-12-19* (receipt `review-pick-power-20261219-1147.json`, run at c00d5f4).
docs/EVALUATION.md asks every pre-registration for power from a committed simulation that resamples earlier
receipts, the smallest effect worth acting on, and a ledger of what earlier sections have seen. This section had
none of the three when it was written; the lesson review of #618 found it before any call. The simulation
(`power`) draws `ten`'s chance of handing the right lesson to a sub-agent, per task, from its reach in §4bj's two
sessions (a pick of ten under November's third step: 0.43 on average, and never in 20 of the 43 tasks), and
`every`'s from the screen (0.2 for every task), and reads each of 300 simulated runs by the rule above, without
its seed and leave-one-out conditions, so its power is an upper bound. At one session a task in each arm, as
planned, the rule calls *ten reaches more* in 0.31 of runs; at two, three and five sessions a task, in 0.427,
0.51 and 0.623. Over the screen's rate, a flat gap of 0.25 is called in 0.437 and one of 0.15 in 0.133; with no
gap, in 0.003. The gap sits in a few lessons, so the interval that resamples lessons stays wide however many
sessions a task gets. The ledger: §4bi built the 43 tasks, and §4bj, §4bk, §4bl, §4bm, §4bn, §4bo, §4br, §4bs,
§4bt, §4bu's pilot and §4bv have read them since, while EVALUATION.md asks that a confirmatory set be unseen.
Below a power of 0.8 a section is a pilot and may make no call on a default, so any run of this design on these
tasks would be one, at $125 to $140 for one session a task.

*Decision, 2026-12-19:* the maintainer chose not to run it, and today's pick stays. The screen's lead, that Sonnet
sessions given today's review start 3 sub-agents at the median and hand the right lesson to one in 2 of 10, stays
an open question, for a design that does not leave the pick to the session or for tasks no section has read.
`run --pick` and `--pick-pilot` refuse, as `run` does for §4bu.

## 4bx. #413's pilot, the part that calls no model: three public repositories mined, paired and sized (2026-12-19)

Not a test: it reads no reach and counts no verified pair. Every real-work section so far (§4ak to §4bw) used this
repository's own pull requests against its own lessons, written by the same agent. #413 tests the review after
writing on repositories okl did not write, with a human label: a reviewer who makes the same point on a later pull
request as on an earlier one gives a lesson (the earlier comment, dated) and a label (the later change broke it).
Its paid steps are a model filter that also writes each comment's one-line lesson, a judge asking whether a later
comment requests the same change for the same reason as an earlier one, a person checking each pair the judge
accepts, and the review's pick and check on each pair. This part measures what those steps would read, so the paid
pilot can be priced and planned from measured sizes and not from guesses. An agent (Claude) wrote the harness
(`evals/public_repeats.py`) and chose the repositories.

**Method.** `public_repeats.py mine` read, through gh, every merged pull request created from 2025-12-19 to
2026-12-18 in tokio-rs/tokio (Rust, strictly code), prometheus/prometheus (Go) and django/django (Python with docs),
a month at a time, and the first comment of each review thread; no month read short of what its search found.
`dry-run` drops bots (by GitHub's account type or a `[bot]` login), AI review services (by their whole login: a
prefix names people too), a PR's own author and comments that ask for nothing (a trivial reply, or fewer than three
content words), counting each. A later comment is one on a PR created from 2026-06-19 whose thread
GitHub marks outdated (the lines it was left on changed afterwards, #413's "addressed"). Its earlier candidates are
comments left before the later PR was created, on other PRs: those sharing a link first, then the most alike by
tf-idf cosine. It then builds every prompt the paid steps would send and counts characters: the filter's for every
kept comment, the judge's at one, two and three candidates, and, for each reviewed commit a later comment was left
on, lesson_finding's pick (the change as the reviewer saw it, from GitHub's compare of the PR's base with that
commit, beside a line per earlier comment) and check (the first candidate, the change and the changed files'
sizes at that commit), by whole_input's rooms. A reviewed commit whose PR's base branch was changed after the review
is counted and left out: a merged PR names the base it ended on, so its compare is not the change the reviewer saw.
Each cut a room makes is counted, with the cuts that left out a file a comment on that commit was left on, named by
its path after the change. Receipt `public-repeats-dryrun-20261220-0242.json`, made at 47c1067.

| | tokio | prometheus | django |
|---|---|---|---|
| merged PRs / review threads | 579 / 770 | 1,496 / 2,096 | 754 / 1,708 |
| comments kept (dropped: asks for nothing; the PR's author; bot or AI, or a bot's PR) | 618 (128; 23; 1) | 1,472 (426; 110; 88) | 1,351 (206; 148; 3) |
| comments on later PRs / of them addressed | 344 / 241 | 484 / 320 | 463 / 349 |
| addressed, best earlier match by words at least 0.3 / 0.4 / 0.5 / 0.6 | 63 / 21 / 11 / 4 | 112 / 45 / 11 / 3 | 106 / 41 / 14 / 5 |
| addressed, sharing a link with an earlier comment | 1 | 0 | 0 |
| filter prompt, characters, median / p90 | 1,276 / 3,347 | 1,558 / 7,191 | 1,230 / 2,854 |
| judge prompt with 1 / 3 candidates, median | 2,262 / 4,483 | 2,815 / 6,972 | 2,236 / 4,698 |
| reviewed commits with a candidate (each a pick and a check) / left out, base changed after review | 155 / 7 | 178 / 1 | 173 / 0 |
| earlier comments a pick would list, median (an upper bound) | 396 | 1,127 | 1,033 |
| pick prompt, median / p90 | 117,340 / 155,253 | 300,212 / 362,947 | 284,248 / 331,936 |
| check prompt, median / p90 | 47,318 / 160,567 | 108,121 / 163,957 | 93,397 / 150,753 |
| reviewed commits cut: pick's change / check's change / files after (a commented file left out) | 0 / 0 / 32 (0 / 0 / 22) | 0 / 0 / 122 (0 / 0 / 76) | 9 / 9 / 88 (1 / 4 / 48) |

**What it says for the paid pilot.**
- **Calls.** The filter reads 3,441 comments. The judge reads 910 later addressed comments, one call each whatever
  the number of candidates shown. A pick and a check run only on pairs a person verified, at most one per reviewed
  commit sized above (498).
- **Links do not find repeats here.** One later comment in 910 shares a link with an earlier one: #413's first
  route, a shared URL, finds almost nothing in these projects, so the earlier counterpart is found by search and the
  judge.
- **Strong word matches are few.** 36 addressed comments have an earlier comment alike at 0.5 or more and 107 at
  0.4 or more. That bounds nothing, since a repeat can share few words and alike words need not be a repeat, but it
  is far from #413's target of 300 pairs.
- **The check's files room leaves out the file under review.** whole_input's rooms were set on okl's own changes,
  and its code-first order knows okl's layout only (`.rs` and `.go` rank as prose). Here the files after the change,
  at 120,000 characters, are cut in 32 of tokio's 148 sized commits, 122 of prometheus's 177 and 88 of django's 173,
  and the cut leaves out a file a comment on that commit was left on in 22, 76 and 48 of them: 146 of 498. The check
  cannot find a lesson broken in a file it was not shown, so the paid pilot settles the rooms and the order on these
  repositories before its first call (noted on #413).
- **The pick's list is the cost.** Listing every earlier kept comment at 249 characters a line (the median lesson
  line in §4bj's built reviews, okl's own format, standing in for the filter's one-line lessons) makes prometheus's
  and django's picks about 300,000 characters. The filter will drop comments that hold no lesson, so these are upper
  bounds; the filter's drop rate is the first figure the paid pilot should report.

**What it cannot say.** How many pairs are real: that needs the judge and a person, and under docs/EVALUATION.md
item 7 a judge counts only once validated against human labels. "Addressed" is GitHub's outdated mark, which an
unrelated edit to the same lines also sets. File sizes are bytes, so a file with text past ASCII is counted a little
long. Word weights are counted over every comment, later ones too; they add no earlier comment.

**Next.** The paid pilot's pre-registration: its repositories (these three), the filter's and judge's words (drafts
in the harness), the judge's model and how many candidates it reads, who checks the pairs, and a budget, written
before any call; then a three-call price check per kind.

*Since, 2026-12-20: code in any language first, and the room is what drops the file.* `whole_input` now ranks other
languages' code ahead of prose (`.rs`, `.go`, `.ts` and others, and build files). Its version stands: of every path in
okl's history only three example `.cs` files move in the order (tests/test_whole_input.py holds that), and no stored
eval input holds a change to them (checked once, the same day). Rerun on that code (receipt
`public-repeats-dryrun-20261220-0401.json`, made at 2294e1c), the cuts that leave out a commented file from the
check's files after the change fall from 22 / 76 / 48 to 19 / 75 / 48: 142 of 498. The commented files are code, as
the other changed files are, so the order among them is still git's and the 120,000-character room decides. Of the
table's other cells only the check prompt's move a little, tokio's p90 to 160,797 (from 160,567) and prometheus's
median to 107,619 (from 108,121); the rest are unchanged. Before the paid pilot's first call, the check's files need a
rule that keeps the file the comment was left on, or a room set on these repositories' changes.

*Since, 2026-12-20, later: one room, set by the measured context.* The rooms above were numbers chosen on okl's own
changes, the check's files given 120,000 characters of their own. I measured what `claude -p` gives the model instead
(receipt `check-context-20261220.json`, six calls on Sonnet 5.5 and Haiku 5.5, which counted the same prompt at
188,913 tokens each, net of each one's own overhead): a 1,000,000-token context with 128,000 kept for the answer, at most 2,885 tokens of the call's
own, and 2.11 characters a token on prometheus's Go, the fewest of the three repositories (tokio's Rust 2.41, django's
Python 2.7). `whole_input` now has one room, 1,833,832 characters, that every part of a prompt shares: its own words
and its lesson or lesson list first, then the change, code first, then the files after it, each whole or named as left
out; the arms of one comparison (a page of lessons and the whole list, a check of the right lesson and of a decoy)
are shown the same change, fitted to the room their longest prompt leaves. Every harness reads through it, under a
new version (`code-first-one-room-2`), and a `.txt` file in a docs folder
now ranks as prose (django's docs) while okl's text receipts stay last. Rerun on that code (receipt
`public-repeats-dryrun-20261220-1633.json`, made at 13f8e3c), none of the 498 reviewed commits leaves out any file,
commented or not, from the pick or the check: every cut count is 0, and so is `check_any`, which counts a commit with
any file left out and reads no label. The check prompts grow to hold the files. Their median / p90 / longest are
47,318 / 432,541 / 1,101,293 characters for tokio, 311,967 / 691,370 / 1,797,781 for prometheus and 141,779 / 757,148
/ 1,735,667 for django, and all checks together come to 132,101,990 characters (from 45,093,131), so the paid pilot's
checks read about three times what the old rooms gave them. The picks barely move: django's nine cut picks now go
whole, and all picks together come to 121,474,010 characters (from 120,010,461). Two things this does not settle.
First, whether a model reads a prompt this long as well as a short one: each check row now keeps the tokens its prompt
took and the context its model reported, so the pilot can read its answers by length. Second, the room assumes what
was not measured: the context of Opus and Fable, which some harnesses use (a prompt past a smaller context fails as a
call error and is never cut silently, and the check receipts count calls that reported less), and characters a token
on drawn files and data such as JSON and SVG, which the room now admits whole.

## 4by. PRE-REGISTERED: #413's pilot, the paid first stage: a filter and a judge on three public repositories (2026-12-20)

Not a test of the review. It counts the pairs a later test of the review would read, and what finding them costs.
Written before any call. An agent (Claude) wrote the harness (`evals/public_repeats_paid.py`) and this plan, and a
second agent that wrote neither read both before any call; what that read changed is listed at the end.

**The user's choices (2026-12-20, on #413).** Haiku runs the filter and Opus the judge, each judge call is shown
three earlier comments, and no person and no second model checks the pairs the judge accepts. The filter and judge
run first; the review's pick and check on each pair (Sonnet) are planned only after this yield is read.

**What runs.** On the comments §4bx's dry run keeps, from the same mined files (tokio-rs/tokio, prometheus/prometheus,
django/django; 3,441 comments, of which 910 are later and addressed):
- **The filter.** Haiku (`--model haiku`), effort medium, one call per kept comment, with `public_repeats.FILTER`'s
  words. It asks whether the comment requests a change for a reason that could hold for other changes (not a
  question that asks for no change, praise, a typo in this change alone, or a note to the author), and if so for that
  reason as one line. A yes with its line passes; a no does not; anything else is no answer.
- **The judge.** Opus (`--model opus`), effort medium, one call per later comment that was addressed and passed the
  filter, with `public_repeats.JUDGE`'s words. It is shown the three earlier comments that passed the filter and rank
  highest by §4bx's pairing: a shared link first, then tf-idf cosine, the word weights counted over every kept comment
  so the filter's answers move none. They are shown in an order drawn for each later comment from its own link, the
  same on every run, and each call keeps the rank and score of every comment it shows. A later comment with no such
  earlier comment is not judged. The judge names the earlier comment the later one repeats, or says none or unsure;
  unsure counts as no pair (docs/EVALUATION.md item 7); anything else is no answer.
- **Both.** Each call runs outside the checkout, with no tools, no MCP server and no session kept on disk, through
  `evals/paid_calls.py`: a call with no answer it can read is asked once more in the same run, a usage limit stops the
  run and uses no try, and every row keeps its commit, its prompt's hash, the models that answered, its cost and its
  tokens. Only an answer to the prompt its call sends today, from committed code, counts; a run from uncommitted code
  is refused before any call. A call with no answer after both tries is settled: a filter call so is not passed, a
  judge call so is no pair, and each is counted. The judge's step is refused until every filter call is settled.
  Neither step runs on Sonnet: the review these pairs will label runs on it, and a judge must not grade its own model
  (qz_judge_self).

**What it reports.** Receipt `public-repeats-stage-a-<stamp>.json`, counts only (the rows and the accepted pairs
quote reviewers and stay in `evals/bench/private/public-repeats/`). For each repository: the kept comments, how many
passed the filter, the later addressed comments, how many of them passed, how many were judged, the judge's answers
(a pair, none, unsure), the calls with no answer after their tries, the pairs left under #413's cap of three a
lesson, the distinct lessons among them, and pairs per 1,000 comments that passed. A lesson is the comment that first
made the point: when the judge pairs B with A and C with B, both pairs are lesson A's, so one point said three times
is one lesson with one cap. The cap keeps a lesson's three earliest later comments. Also: the accepted pairs by the
place the named comment was shown at, by its rank, and by its word score (link, under 0.2, 0.2 to 0.4, 0.4 or
more), every judged call by its best shown score, and the cost of each step. The receipt is usable once every call is
settled, no more than 1% of either step's calls end with no answer, and every answer came from committed code.

**The reading, fixed now.** #413's set is 300 pairs and 100 lessons over eight repositories at least. With P pairs
and L lessons over these three after the cap, the repositories the set needs are
R = max(8, ⌈300 × 3 / P⌉, ⌈100 × 3 / L⌉), and the receipt gives this stage's cost over R at its own cost a
repository.
- **R of 12 or fewer: go.** I show the user the yield and propose the second stage on these pairs, and mining
  R − 3 more repositories.
- **R from 13 to 30: costly.** I show the user the yield and what this stage would cost over R repositories, and the
  user decides.
- **R over 30, or no pair: stop.** This pairing does not find a set worth its cost; I propose no second stage on it.
The bands were chosen now, before any call, not derived: twelve is half again #413's floor of eight, and past thirty
this stage alone costs more than ten times this pilot's.

**What it cannot say.** Every pair is the judge's word only, and no person or second model checks it. Under
docs/EVALUATION.md item 7 a judge counts once it is validated against human labels; this one is not, it reads each
pair once and in one order, and it can both accept a false pair and turn down a real one. So the count bounds
nothing in either direction: it is a candidate count, and every figure read from it is a candidate. The receipt's
counts by word score show whether the judge's yes follows shared words, which item 7 warns of, but do not correct it.
A repeat whose earlier comment ranks below three, shares no weighted word, or did not pass the filter is not found,
so the count is what this pairing finds, not how often reviewers repeat a point. "Addressed" is GitHub's outdated mark,
which an unrelated edit to the same lines also sets (§4bx). The reading assumes each further repository yields what
these three did, and these three were chosen by an agent for having human inline review. Pairs per 1,000 comments is
this pairing's yield, not #413's yield of verified pairs.

**Before the run.** First, a read of this plan, the sets and both prompts by an agent that did not write them (done;
below). Second, a price check: three calls of each kind, drawn with seed 413 into a file no run reads (`price`). Its
receipt estimates the stage as the larger of the mean cost per call and the cost per character, times the planned
calls; the judge's planned count is the dry run's 910, an upper bound, since no filter answer exists yet. Then the
user is told the estimate and says when to run.

**What the read changed, before any call.** It confirmed the sets: 3,441 filter calls and 910 judge calls, with no
duplicate comment and no empty one, and both prompts' character totals equal to §4bx's receipt. It found six
problems, and each was fixed before any call:
- A call with no answer after both tries held up the judge and the receipt forever, and one run left a failed call
  its second try unspent. Such a call now settles, as above, and one run spends every try.
- Lessons were counted by the comment each pair named. In 323 of the 910 judge calls, a comment shown is itself a
  later comment being judged, so one point said three times made two lessons, each with its own cap.
- The candidates were shown best first, so the place the judge picked could not be told apart from the rank.
- The judge could not say unsure.
- The plan called the count an upper bound, which it is not.
- The filter's "not a question" would drop a request phrased as a question: 342 of the 910 later comments, and
  1,280 of the 3,441 kept, contain a question mark.

It also noted that every call through `claude -p` keeps its session's transcript, reviewers' words included, under
`~/.claude/projects`. This stage's calls keep none, and since the same day no call through `sandbox.ask` keeps one
unless a script reads it back: review_graded's and replay_turn_look's do. The harnesses that run `claude` without
`sandbox.ask` still keep theirs.

**The price check (2026-12-20, receipt `public-repeats-price-20261220-1807.json`, at 1a114ec).** Six calls, all
answered, each by the model it asked for, $0.17 in all. The filter's three cost $0.0007 to $0.0008 each, mostly
claude's own words (about 3,300 tokens a call against prompts of about 1,000 to 1,500 characters), and estimate the
filter at $5.42 (by character; $2.51 by call). The judge's three cost $0.022 to $0.113, the dearest the one with a
30,000-character prompt, and estimate the judge at $49.76 over the dry run's 910 calls (by call; $29.21 by character).
That projects the stage at $55.18 at the sampled rates, an estimate and not a ceiling: three calls of each kind
can miss the dearer prompts, and a call asked again costs twice. Fewer judge calls would cost less, since the judge
runs only on the later comments the filter passes, and how many that is, the filter will say. All three judge
answers were none; three calls say nothing about the yield.

**Result (2026-12-20, receipt `public-repeats-stage-a-20261220-2031.json`, every call at aa49148).** Usable: all
3,441 filter calls and 796 judge calls answered, none ran out of tries, and every answer came from committed code. It
cost $30.01 API-priced ($1.90 the filter, $28.11 the judge), and the price check $0.17 more. A usage limit on the
account stopped the judge once, after 651 calls; the run resumed after the reset and used no try for it. Each step was
answered by one model (the receipt's `models`). The score now also refuses a step answered by more than one, since an
alias can name a newer model between two sittings: a rule the push's lesson review asked for after the run, which
this run meets.
- **The filter** passed 2,841 of the 3,441 comments (83%): 533 of 618 in tokio, 1,246 of 1,472 in prometheus and 1,062
  of 1,351 in django. Of the 910 later addressed comments, 796 passed, and each had an earlier comment that passed to
  be shown, so the judge read 796.
- **The judge** named a pair in 77 (9.7%), said none in 715 and unsure in 4. Counted from each point's first saying
  and capped at three pairs a lesson, that is 73 pairs and 63 lessons: 15 and 14 in tokio, 30 and 22 in prometheus,
  28 and 27 in django.
- **The reading: costly.** R = max(8, ⌈300 × 3 / 73⌉ = 13, ⌈100 × 3 / 63⌉ = 5) = 13 repositories, one past the go
  band. This stage over 13 would cost about $130 at this run's cost a repository. As the plan says, the user decides.
- **Where the judge's yes fell.**
  - By the place a comment was shown at, evenly: 25 first, 24 second, 28 third. The shuffled order shows no lean to
    a place.
  - By rank, toward the closest match: 44 of the 77 named the highest-ranked comment shown, 18 the second, 15 the
    third.
  - By the named comment's word score: 14 at 0.4 or more, 44 from 0.2 to 0.4, 18 under 0.2, and 1 by a shared link.
    At least 14 of the 82 calls that showed a comment scoring 0.4 or more said yes (17%), against 77 of 796 overall.
  - So the yes leans to shared words. No check here can say whether that is because repeats share words, or because
    the judge over-labels shared words, which docs/EVALUATION.md item 7 warns of.
- Every figure here is a candidate: no person and no second model checked a pair.

## 4bz. PRE-REGISTERED: #413's pilot, §4by's judge again with ten earlier comments shown (2026-12-20)

Not a test of the review. It counts §4by's pairs again with more of each later comment's candidates in front of the
judge, and what that costs. Written before any call. An agent (Claude) wrote the change to the harness and this plan,
and a second agent that wrote neither read both before any call; what that read changed is listed at the end.

**Why.** §4by's judge was shown three earlier comments a call. Its rows, scored again on the code that counts what a
call leaves out (receipt `public-repeats-stage-a-20261220-2329.json`, at 7ac05f9: every other count equals §4by's),
show 2,386 candidates shown and 136,970 left out. A candidate is an earlier comment that passed the filter and shares
a weighted word or a link with the later one, counted once for each later comment it could have been shown to: 17,930
left out in tokio, 69,544 in prometheus and 49,496 in django. Its yeses by rank, 44, 18 and 15, had not stopped at the
third. So §4by's 73 pairs leave out every repeat ranked below three. On 2026-12-20 the user chose to rerun these three
repositories with ten shown (from five, ten or twenty, with this plan's cost estimate in front of them), and to note
the cap on #413.

**What runs.** The judge alone, on §4by's three repositories and the filter's answers there: the filter is not asked
again, since its prompts are unchanged and its answers count. The same 796 later comments, each shown the ten earlier
comments that passed the filter and rank highest by §4bx's pairing, or all of them when fewer passed. The first three
are §4by's three. They are shown in an order drawn from each later comment's own link and keep their rank and score.
Opus, effort medium, with `public_repeats.JUDGE`'s words, which name no count. Everything else is §4by's: the tries,
the settling of a call with no answer, the usage-limit stop, committed code only, no session kept, and no step on
Sonnet. The rows go to a file of their own, apart from §4by's, and `--shown` runs only a number a pre-registration
names: 3 for §4by, 10 for this. Two later comments have only two candidates, so their prompts are §4by's exactly;
their answers are asked again and show how the judge answers one prompt twice.

**What it reports.** Receipt `public-repeats-stage-a-shown-10-<stamp>.json`, counts only, with everything §4by's
reports at ten shown, including the candidates shown and left out. Beside §4by, on the later comments both runs
answered (`against_4by`): the same pair; another earlier comment named, within §4by's three or past them; a pair
from §4by only; a pair from this run only, within or past; and no pair in either. §4by's pairs whose later comment
has no answer here are counted apart, never as pairs turned down. It also carries §4by's reading on §4by's own cost,
and which of the two numbers shown reaches #413's set for less. Usable on §4by's rule, with each step answered by one
model, and the judge's model the same as §4by's: another judge would make every comparison with §4by void.

**The reading, fixed now.**
- **The band**: §4by's rule and bands on this run's pairs P and lessons L after the cap, R = max(8, ⌈300 × 3 / P⌉,
  ⌈100 × 3 / L⌉), and the stage's cost over R at this run's cost a repository (§4by's filter, $1.90, and this judge).
- **What ten found**: the accepted pairs that name a comment ranked four to ten (the receipt's `accepted_at_rank`),
  and their share of all accepted pairs. Of them, `only_now_past` are later comments §4by paired with nothing and
  `other_earlier_past` are ones §4by paired with one of its three.
- **How far the judge's answer moves**: the later comments whose answer changed within §4by's three
  (`other_earlier_within`, `only_4by`, `only_now_within`). Reported without a band: §4by fixed none, and one run of
  each cannot say which answer is right.
- **The decision it feeds** is the user's, in every band: whether the next repositories run at three or at ten. Cost
  favours three. At about $24 a repository, ten cannot reach the set for less than §4by's $130 over 13, since #413's
  floor of eight repositories alone would cost about $192. So the case for ten is coverage: the share of the set
  ranked past three, which a set built at three leaves out. I show the user both readings, their costs, which
  reaches the set for less, and that share. If this run names no pair past rank three, I propose three. If both
  readings are stop, I propose no second stage on this pairing; §4by's is costly, so that cannot happen here.

**What it cannot say.** All of §4by's limits hold: every pair is the judge's word alone, unvalidated
(docs/EVALUATION.md item 7), so every figure is a candidate. Ten shown still leaves out the candidates ranked past
ten, and the receipt counts them. The comments at ranks four to ten score lower by shared words than §4by's three, and
seven more candidates give the judge seven more chances to say a false yes. So a rise in pairs need not be yield, and
the receipt's counts by word score are the only sign of which it is. A longer prompt may change how the judge reads
each comment shown; the comparison with §4by shows how much the answers move, not why. With more candidates shown,
more of them are themselves later comments that are judged, so more pairs share a lesson under §4by's rule. One run
of each.

**Cost, and before the run.** About $70 API-priced: §4by's 796 judge rows fit $0.0040 a call plus $3.91 a million
prompt characters (giving back their $28.11), applied to ten shown's 17,157,008 characters; the longest prompt is
144,502 characters, inside the room. That fit is a plan's estimate, not a receipt, and 38 prompts are longer than any
it was fitted on. The user chose ten with that estimate and asked for the rerun, so it starts after two checks:
- **A read** of this plan and the change by an agent that wrote neither (done; below).
- **A price check**: three judge calls drawn with seed 413 from this run's own plan, into a file no run reads. Its
  receipt's `stage_a_estimate_usd`, here the judge alone, must be no more than $87.50 (25% above $70), and its
  model must be §4by's (`claude-opus-5-5`); otherwise I stop and ask the user before the run. The three it draws are
  prompts of 12,628 to 21,368 characters, so it tests the cost a character, not the longest prompts.

§4by's judge hit the account's usage limit once; this run costs about two and a half times as much, so it may stop
at the limit and resume after each reset, using no try.

**What the read changed, before any call.** It confirmed the sets from the real rows. There are 796 calls, the same
later comments as §4by's, with no duplicate. 787 show ten and nine show fewer. In every call ranks one to three are
§4by's three, with the same rank, score and source, and every comment shown passed the filter. The order differs from
the rank order in 794 calls; the other two are the two-candidate calls. It confirmed the 17,157,008 characters, the
filter fully answered (so it is not asked again), and the files kept apart. It found these problems, fixed before any
call:
- The band read R alone, though ten costs about 2.4 times as much a repository, so "go" at ten could cost more than
  "costly" at three. Now the receipt carries both readings and which reaches the set for less, and the user decides.
- A later comment paired with another earlier comment was counted as moving within §4by's three even when the new
  one was ranked past three. These are now split.
- A rerun call with no answer counted as §4by's pair turned down; now only comments both runs answered are compared.
- Nothing checked that the rerun's judge was §4by's model. Now the score refuses another.
- "136,970 earlier comments" counted candidates, an earlier comment once for each later comment: it now says so.
- The plan dropped telling the user the estimate before the run, and two of its rules could both hold and disagree.
- The new test passed a comparison that swapped two counts. A test now names every kind of comparison once.

It also noted that `score` writes the accepted pairs to the private folder even without `--receipt`, as §4by's did.

CodeRabbit's review of the change, also before any call, found that a §4by not usable on its own rule would still
have fed the comparison and the cost choice; such a §4by now makes the rerun not usable. §4by's is usable.

**The price check (2026-12-20, receipt `public-repeats-price-shown-10-20261220-2346.json`, at 088515f).** Three
judge calls, all answered by `claude-opus-5-5`, §4by's model, $0.20 in all: $0.052 to $0.075 each, on prompts of
12,628 to 21,368 characters. They estimate the judge at $68.60 by character ($52.43 by call), within $87.50, so the
run starts.

**Result (2026-12-20, receipt `public-repeats-stage-a-shown-10-20261220-2359.json`, every judge call at adfeed7).**
Usable: all 796 judge calls answered, by `claude-opus-5-5` (§4by's model), none ran out of tries, and the filter's
3,441 answers are §4by's, at aa49148. The judge cost $66.94 API-priced, against the price check's $68.60, and the
price check $0.20 more. It ran in one sitting, with no usage-limit stop.
- **The judge** named a pair in 106 (13.3%), said none in 683 and unsure in 7. Under the cap that is 103 pairs and 81
  lessons: 24 and 19 in tokio, 40 and 29 in prometheus, 39 and 33 in django. It was shown 7,924 candidates and left
  out 131,432.
- **The band: go, but dearer.** R = max(8, ⌈300 × 3 / 103⌉ = 9, ⌈100 × 3 / 81⌉ = 4) = 9 repositories. At this run's
  cost a repository ($22.95), this stage over nine would cost $206.52, against §4by's $130.04 over 13, so three
  reaches the set for less (the receipt's `reaches_the_set_for_less`).
- **What ten found.** 33 of the 106 accepted pairs name a comment ranked four to ten: 8 at rank four, then 6, 4, 4,
  5, 4 and 2. That is 31% of the accepted pairs. 30 are later comments §4by paired with nothing; 3 are ones §4by
  paired with one of its three. The yeses fell at every place shown, 4 to 15 at each of the ten.
- **But the yes moved toward fewer shared words.** Accepted pairs at a word score under 0.2 rose from 18 of 77 in
  §4by to 44 of 106. The rows scored again to split the yeses by rank (receipt
  `public-repeats-stage-a-shown-10-20261221-0205.json`, at faa333b; every other count is the run's own) put 27 of the
  33 ranked past three under 0.2 and 6 from 0.2 to 0.4, against 17 of the 73 ranked within three under 0.2. The
  ranking orders comments by shared words, so those past three share fewer than those within. As the plan warned,
  this run cannot say how many of the 33 are repeats and how many are the judge saying yes to weaker candidates.
- **How far the answer moves.** All 796 later comments were answered in both runs. 65 kept §4by's pair and 681 had
  no pair in either. Of §4by's 77 pairs, 3 moved to a comment past three and 9 became no pair. This run named 8 pairs
  among §4by's three that §4by had not, and no later comment moved to another of the three. So within the same three
  comments, the answer changed in 17 of 796 calls when seven more were shown, and 12 of §4by's 77 pairs did not hold.
  The two prompts identical to §4by's got the same answer both times (the second receipt's `same_prompt`); two
  calls say little.
- Every figure here is a candidate: no person and no second model checked a pair.

**The decision it feeds** is the user's, as the plan says: three reaches #413's set for less, and ten adds the
31% of pairs ranked past three, 27 of the 33 below a word score of 0.2, which no check here can confirm or reject.

## 4ca. PRE-REGISTERED: #413's pilot, ten more repositories at three shown (2026-12-21)

Not a test of the review. It runs §4by's filter and judge, at three earlier comments shown, on ten more repositories,
so that #413's set can be read from these ten and the pilot's three. Written before any of the ten was sized or mined.
An agent (Claude) chose the pool and wrote the screen and this plan, and a second agent that wrote none of them reads
them before the first paid call; what that read changes is listed at the end.

**The user's choice (2026-12-21, on #413).** After §4bz, the next repositories run at three shown. The set is cheaper
to reach at three ($130.04 over 13, against $206.52 over 9 at ten), and the pairs ten found past rank three, 27 of
33 under a word score of 0.2, are unverified.

**Which repositories.** `evals/public_repeats_screen.py`, fixed before any repository in it was looked up:
- **The pool**: three repositories for each of twelve languages the pilot (Rust, Go, Python) has none of: TypeScript,
  JavaScript, Java, C#, C++, C, Ruby, PHP, Kotlin, Swift, Scala and Elixir. The agent chose them as long-lived
  projects reviewed on GitHub, as it chose the pilot's three; the code lists them.
- **The screen**: #413's sources rule, which is a licence GitHub names permissive (MIT, Apache-2.0, BSD-2-Clause,
  BSD-3-Clause, ISC or 0BSD), at least 1,500 pull requests, no fork, and not archived. And the pilot's size, so
  §4by's cost and yield a repository carry over: 500 to 1,500 merged pull requests created in the pilot's window
  (2025-12-19 to 2026-12-18; the pilot's three merged 579, 1,496 and 754), and human inline review, at least 0.5
  review threads the dry run keeps per pull request among the 50 merged in the window most recently created (the
  pilot kept 0.98 to 1.79 over its year).
- **The pick**: ten. The languages are taken in an order drawn from seed 413, and each gives its first passing
  candidate, in its own seeded order. If fewer than ten languages have one, each gives its next, in the same order.
  If fewer than ten pass in all, the receipt is not usable, and I stop and tell the user.
- Receipt `public-repeats-screen-<stamp>.json`: every screened repository's answers, the order and the ten.

**What runs.** On the ten, `public_repeats.py mine` (the pilot's window and queries) and `dry-run`, with no model.
Then §4by's filter and judge exactly as §4by ran them: Haiku and Opus, three shown, the same words, tries, settling
and refusals. They run on the ten only; the pilot's three are settled and are not asked again. Then `score` on all 13.
The paid harness refuses any repository and number shown that no pre-registration names.

**What it reports.** The screen's receipt; a dry-run receipt for the ten, as §4bx's; and a stage receipt over the 13
with §4by's counts for each repository, so the ten's yield can be set beside the pilot's three's.

**The reading, fixed now.** #413's set is at least 300 pairs and 100 lessons over at least eight repositories, with
at most three pairs a lesson. Over the 13, after the cap:
- **Complete**, at P ≥ 300 and L ≥ 100: I propose the second stage, the review's pick and check on each pair
  (Sonnet), planned and priced before any of its calls, after the user sees the pairs.
- **Short**: the receipt's R at the 13's yield says how many more repositories would complete it. I tell the user,
  and the user decides.
- §4by's R assumed each further repository yields what the pilot's three did. The ten's pairs and lessons a
  repository, beside the three's, say whether they did.

**What it cannot say.** All of §4by's limits hold, and every figure is a candidate. The pool is the agent's choice,
and the screen keeps repositories like the pilot's in size and review, so the 13 are not a sample of GitHub. The
screen's review measure reads 50 pull requests a repository.

**Cost, and before the run.** At §4by's cost a repository, $10.00 ($30.01 over three), the ten would cost about
$100 API-priced, if they are the pilot's size. Before any paid call:
- the screen, the mining and the dry run, none of which calls a model;
- a read of this plan, the screen, the picks and the dry run by an agent that wrote none of them;
- a price check: three filter and three judge calls on the ten, drawn with seed 413 into a file no run reads. If its
  estimate is more than 25% above $100, that is $125, I stop and ask the user. Otherwise the run starts: the user
  asked for it with about $130 for 13 in front of them.

**Amended before any mining or paid call (2026-12-21).** The screen as first registered passed 1 of the 36,
valkey-io/valkey (receipt `public-repeats-screen-20261221-0228.json`, at 6600e50, not usable). 29 failed its review
measure, and 11 failed that alone. Two more failed because GitHub names them otherwise now (facebook/react and
square/okhttp); the pool is not changed for them. The review measure was not the pilot's. It counted kept threads
over the 50 merged pull requests created last in the window, and a pull request created late and merged by the
window's end was merged fast, with little review. The amended screen's receipt sets it beside the pilot's measure on
the pilot's own three. As the plan said, I stopped and told the user. The user chose to measure review the pilot's
way: each of the 12 repositories that pass every other rule is mined whole, and passes at 0.5 or more kept review
threads per merged pull request over the window. That is §4bx's measure, with the bar unchanged. The pool, the other
rules, the seed and the pick are as registered. Mining costs no model call, and the ten picked need their mined
files anyway.

**Amended a second time, before any paid call (2026-12-21).** The amended screen stopped on GitHub's limits with three
of the 36 unscreened, and no receipt (the stops and their fixes are in the commits after 17fa980). Four passed:
eslint/eslint, valkey-io/valkey, ktorio/ktor and swiftlang/swift-package-manager. Twenty-two failed on size, thirteen
of them above 1,500 merged and nine below 500; five failed on review over the year, and two on their names. With three
left to screen, at most seven could pass, so the stop applied: I told the user, and nothing paid ran. The user widened
the size band to 500 to 3,000 merged in the window. This amendment was made after the sizes were seen, so the band was chosen knowing which repositories it
lets in; the pool, the sources rule, the review bar, the seed and the pick are unchanged, and the pick among the
repositories that pass is still the seeded one. Two things it changes:
- **Cost.** The $100 estimate assumed the pilot's size. A repository merging up to 3,000 has more comments to filter
  and judge, so it costs more; the price check's stop at $125 is unchanged, and a pick of bigger repositories may
  reach it, in which case I stop and ask the user before any further call.
- **Yield.** §4by's pairs and lessons a repository no longer carry over by size. The stage receipt's counts for each
  repository, beside the pilot's three, say what the bigger ones yield; R is read from the 13's own yield.

**The screen, amended twice (receipt `public-repeats-screen-20261221-0807.json`, at afd44c9): 7 of the 36 pass, not
usable.** The seven, in the seeded order, one a language: scala/scala3, valkey-io/valkey,
swiftlang/swift-package-manager, ktorio/ktor, apache/kafka, dotnet/aspnetcore and eslint/eslint. They kept 0.54 to
2.44 review threads a merged pull request over the window, 12,597 threads in all, against the pilot's 3,441. Of the
nine the wider band let in, three passed (kafka, aspnetcore and scala3) and six failed on review; pekko, playframework
and elixir failed on review too. TypeScript, C++, Ruby, PHP and Elixir have no repository that passes. With fewer
than ten, the stop applied: I told the user, and nothing paid ran. Where GitHub's limits stopped a query, the screen
waited for the hour's reset (afd44c9).

**Amended a third time, before any paid call (2026-12-21).** The user chose to run the seven. What changes:
- **Which repositories, and the reading.** The filter and judge run on the seven, `pr.MORE`, and `score` runs on ten:
  the seven and the pilot's three. The reading is #413's, over the ten: complete at P ≥ 300 and L ≥ 100 over at least
  eight; short, R says how many more. Everything else is as registered.
- **The dry run** (`public-repeats-dryrun-20261221-1443.json`, at f5008b7) ran without the pick's and the check's
  sizes (`--no-fetch`). Only the second stage uses them, and they need GitHub calls for each reviewed change a later
  comment was left on; they are sized when the second stage is planned.
- **Cost.** The seven send 3,796 judge prompts before the filter, against the pilot's 910, and longer ones: 47.7
  million characters against 6.9 million (apache/kafka's median is 10,484 characters, django's 4,698). At the pilot's
  measured rates that is about $9 for the filter, and for the judge $176 (§4bz's fit a call and a character, on the
  calls the pilot's filter rate leaves) to $193 (the pilot's judge cost a character before the filter). I first told
  the user $110, scaled by kept comments; the dry run's sizes corrected it before any call, and the user chose to run
  all seven at about $190. The price check counts every judge call before the filter, and prices each step from
  three drawn calls, so its estimate can miss either way (§4by's said $55; the run cost $30.01). The stop, fixed
  before it runs: above $265 I stop and ask the user. That line was 25% over $211, the stage at the rates above with
  no call filtered out; the independent read, pricing pilot rows of the drawn calls' sizes, expects the check to
  print about $230, so the room under the line is nearer 15%. A step a usage limit stops exits; the run's script
  starts it again 30 minutes later, and an answered call is never asked again.
- **The models, named exactly.** §4by asked `haiku` and `opus`, and its rows were answered by claude-haiku-5-5 and
  claude-opus-5-5. An alias can name a newer model between two sittings, and this run spans usage-limit stops, so
  the harness now asks those two by name, and a call another model answers fails (the independent read; a test
  holds the names to §4by's receipt). Rows are bound to their prompt, not the model's name, so §4by's rows still
  answer the pilot's three.
- **What it reports, added.** `score` also runs on the seven alone: its cost is this run's, and its share of calls
  with no answer is the seven's (over ten, §4by's 3,441 filter calls dilute it). The receipt's band is §4by's (go,
  costly, stop); §4ca's reading, complete or short, is applied to its counts as written above.
- **What it cannot say, added.** apache/kafka and valkey-io/valkey hold two thirds of the seven's kept comments, so
  the set leans on two repositories; the stage receipt's counts a repository show how far.

**Result (receipts `public-repeats-stage-a-20261221-2146.json` over the ten and `-2147.json` over the seven, both
usable, at 8a4fc0af): complete, as candidates.** The filter and judge ran on the seven from 16:04Z to 21:45Z with no
usage-limit stop. Every call was answered: two filter calls on ktor gave no answer on their first try and were
answered on their second. The run's script put `--receipt` before the repositories, and the harness's parser
refuses that order, so I ran both scores by hand a minute later, at the same commit and with no model call.
- **Over the ten**: 16,038 kept comments, 12,810 passed the filter, 4,043 later comments were judged, 384 were
  accepted and 33 were unsure. After the cap there are 373 pairs and 300 lessons, with pairs in all ten
  repositories. P ≥ 300 and L ≥ 100 over at least eight, so by the reading fixed above the set is complete. (The
  receipt's own band, §4by's, reads go at R = 9.)
- **Cost.** The seven cost $164.69 API-priced: filter $7.33 and judge $157.36, for 3,247 judge calls of the 3,796
  the dry run counted before the filter. That is under the price check's $249.41, which priced every judge call
  before the filter, and under the $190 the user chose with. Over the ten it is $194.70 with §4by's $30.01.
- **Each repository**, pairs, lessons and pairs per thousand comments that passed the filter:

  | repository | pairs | lessons | per 1,000 passed |
  |---|---:|---:|---:|
  | tokio-rs/tokio | 15 | 14 | 28.1 |
  | prometheus/prometheus | 30 | 22 | 24.1 |
  | django/django | 28 | 27 | 26.4 |
  | scala/scala3 | 4 | 4 | 5.8 |
  | valkey-io/valkey | 65 | 51 | 27.4 |
  | swiftlang/swift-package-manager | 14 | 10 | 29.5 |
  | ktorio/ktor | 15 | 12 | 36.5 |
  | apache/kafka | 171 | 137 | 37.6 |
  | dotnet/aspnetcore | 25 | 17 | 23.0 |
  | eslint/eslint | 6 | 6 | 15.4 |

- **Did the seven yield what the pilot's three did?** Per repository they yielded more, 300 pairs and 237 lessons
  over seven against 73 and 63 over three, because they are bigger. Per thousand passed comments, three were above
  the pilot's 24.1 to 28.1, one was within it, and three were below; scala3 was far below.
- **The lean the plan named holds.** kafka gives 171 of the 373 pairs and 137 of the 300 lessons, and with valkey,
  236 pairs and 188 lessons. Without kafka the nine have 202 pairs and 163 lessons, short of 300 pairs. Any use of the
  set should count kafka's reviewers as one source, not as 137 independent lessons.
- **Where the judge said yes.** Of the 384 accepted, 208 were at rank 1, 96 at rank 2 and 80 at rank 3, so, as in
  §4by, the yeses had not stopped at the last rank shown. 1,786,971 earlier comments that passed the filter were not
  shown (one count for each later comment each could have been shown to), so more pairs exist than the set holds.
  By word score, 65 accepted pairs were under 0.2, 219 were 0.2 to 0.4, 99 were 0.4 or more and one was linked.
- **What it cannot say.** Every pair is Opus's yes, and no person has read one. The ten are the agent's pool, screened
  to the pilot's kind, and not a sample of GitHub. The size band was widened after the sizes were seen (the second
  amendment).
- **The screen, reviewed after.** Before the pull request, CodeRabbit found two ways the screen's review check could
  pass a repository under its bar: it compared the ratio after rounding (249 threads over 500 merged shows 0.5), and
  it counted only the pull requests read when a month was read short. Neither happened in receipt
  `public-repeats-screen-20261221-0807.json`: no repository had a month read short, and the passing ratio nearest the
  bar was aspnetcore's 0.54. So the seven stand, and the check now refuses both.

**Next, as the reading fixed:** I propose the second stage, the review's pick and check on each pair (Sonnet),
planned and priced before any of its calls, after the user has seen the pairs.

## 4cb. PRE-REGISTERED: #413's second stage, its first part: the review's pick and the search on §4ca's pairs (2026-12-22)

A test of the review after writing, on repositories okl did not write. Written before any call of this stage and
before the search ran. An agent (Claude) wrote the harness (`evals/public_repeats_review.py`) and this plan, and a
second agent that wrote neither reads both, with the prompts as the dry run builds them, before the first paid call.
My own review after writing changed the plan before any run, and what it and that read change is listed at the end.

**The user's choice (2026-12-22, on #413).** Shown §4ca's pairs and a model-free price for this stage, the pick and the
right lesson's check together, the check the larger part, the user chose to write and run the pick and the search
first, read their reach, and decide the check then. Not run, as I recommended: a pick of ten, since okl's review no
longer picks ten by default and the search is read at ten with no model; and checks of lessons a reviewer did not
raise again, which are no clean negative.

**What it asks.** When a reviewer made a point again on a later change, did okl's review after writing, shown every
lesson its repository had by then, pick the lesson that change broke, and did it pick it more often than okl's search
would have briefed it before the code was written? This is the test §4at's dated note names: the review comes out of
okl if a test on tasks no arm has seen finds the lower bound of its paired gain over the search at K = 10 at or below
zero. So the headline is read on the pairs whose later pull request no arm's model can have seen, as #413's method
says: "The headline uses PRs created after the tested model's training cutoff."

**The set.** §4ca's, over the ten repositories at three shown (receipt `public-repeats-stage-a-20261221-2146.json`):
373 candidate pairs and 300 lessons, each pair the Opus judge's word only. The harness derives the pairs again from the
filter's and the judge's rows, and refuses unless they are that receipt's counts.

**The units.** Each reviewed commit a pair's later comment was left on, with the change as the reviewer saw it: from
where the pull request's base and the commit meet, to the commit. Left out and counted: a commit GitHub no longer has,
and a pull request whose base changed after the first comment on that commit.

**What each change is shown.** Every comment of its repository that §4ca's filter passed, which is to say on the
merged pull requests created from 2025-12-19 that §4ca mined, left before its pull request was created, on another
pull request (#413's dating), each as the filter's one line, in okl's review format under its
own heading (`- [id] line`, the id made from the comment's link). No lesson governs a file, since none was recorded with
one. The order is drawn for each change from its commit, so a lesson's place says nothing of its age.

**The pick.** Sonnet 5.5, asked as `claude-sonnet-5-5` (an alias can name a newer model between two sittings), effort
medium, one call a change, no tools, outside the checkout, through `evals/paid_calls.py` as §4by's calls ran: two
tries, and a usage limit stops the run and uses no try. §4bt's prompt (`uncapped_pick.PICK`), with the review's first
step and today's default second step (`core.pick_step("relevant")`: every lesson the change could break, no set
number), the change whole, code first, in what the list leaves of Sonnet's context (`whole_input`), then the list. Its
set is the ids it names that are on the list; an id that fits none is counted and left out. One prompt holding the
whole list stands in for okl's review, which a session reads in pages and with tools, as in §4bt.

**The search.** No model. The pull request's title and description as they were when it was opened, since a
description edited during review can echo what the reviewer said: its first title, from its renames, and its
description's oldest version GitHub keeps, which is the one it was opened with when it is stamped within a minute of
the pull request's creation (where it is not, the oldest kept stands in, and the dry run counts those). Its HTML
comments are left out (a template's hidden text, not the author's words). Through okl's search on a store of the same
lessons, each a lesson titled with its line: full text fused with the local embedding (linear), §4at's T; and full
text alone. As okl's check reads a long task, the words are cut into pieces of at most 40 subject words
(`core.task_pieces`), each piece is searched alone, and the pieces' orders are interleaved (`core._interleave`): one
search reads only a task's first 40 subject words, and the embedding no more than its first 512 tokens. The fused
search ranks every lesson on the change's list; full text alone ranks only those sharing a word with the words, so at
a K it can hold fewer. This is §4at's ranked search, not the briefing okl gives today, which shows lessons in tiers
with the warm model and has no K; the test §4at's note names is against T.

**Reach.** A pair is reached by an arm when the arm's set holds a comment of the pair's point that is on the change's
list: its lesson, or another comment the judge tied to it on either side of an accepted pair. The pick's set is its
whole answer. The search's is its first K: 5 and 10 (#413), and the size of the pick's set on that change, so the two
are compared at the same number of lessons. A row is one lesson on one change: two later comments on a change that
make one lesson's point are one row, the same in every arm. A line on the list that makes the same point but that the
judge did not tie to the lesson counts for neither arm (see what it cannot say).

**What it reports.** Receipt `public-repeats-review-<stamp>.json`, counts only:
- the units and pairs left out, and why; the pick's calls, answers and cost; the size of its sets, and the ids that fit
  no lesson;
- each arm's reach with Wilson intervals, overall and for each repository;
- the pick's paired gain over the fused search at the pick's size and at 10, and over full text alone at the pick's
  size, each with a 95% interval from 2,000 resamples of lessons, a lesson's pairs together (seed 413, #413);
- the same figures on the pairs whose later pull request was created from 2026-10-01, the headline's. Sonnet 5.5's
  training cutoff is not published on Anthropic's models page or its Transparency Hub (read 2026-12-22); it was
  released in September 2026, so these pull requests cannot be in its training data. Beside them, how long the lists
  of each split were;
- the gain at 10, which sets the pick's whole set against the search's ten and so is not matched: reported, not
  read;
- where on its list the right lesson stood, for the pairs the pick reached and those it missed;
- the pairs whose commented file the change's cut left out of the pick's prompt (a change too long for the room keeps
  its code first, so the file a reviewer commented on can be the one left out); the dry run counts them before any
  call, and they stay in the set;
- the reading and how firm it is, below, printed beside it.

It is usable once every pick call is settled, no more than 1% of them out of tries, every answer came from committed
code and from `claude-sonnet-5-5` alone, and every change that runs was searched, fused, from committed code, from the
words and list it has now (each search keeps a hash of both).

**The reading, fixed now.** On the pairs whose later pull request was created from 2026-10-01, from the low end of the
pick's gain over the fused search at the pick's own size, lessons resampled. The margin is 4 pairs: the low end must clear zero by 4 divided by the pairs read, a little
about three points on the headline's rows, since a low end one pair above zero flips with the seed (§4bp, lesson
reading-rule-not-on-the-smallest-step). The score computes the reading; I do not.
- **Low end above the margin: the review finds more.** The pick reaches the lesson a change broke more often than the
  search would at the same number of lessons.
- **Low end at or below zero: §4at's condition.** Today's review picks no set number, so its own size is the K the
  condition names, and the gain at 10, not matched, is reported beside it and not read. Every pair is a candidate,
  so I tell the user the
  condition is met on candidate pairs and propose what §4at's note says; the user decides.
- **Between the two: neither.** The gain is too small for this set to tell, and I propose nothing from it.
- **How firm.** The score reruns the interval on 20 seeds, reads it with each repository left out, and reads it with
  changes resampled instead of lessons. The reading is firm only when every one of those reads the same; a reading
  that is not firm I tell the user as not firm, with what moved it.
- All pairs are read the same way, at their own margin, and reported beside. Where they read otherwise, the headline
  governs and I say both: the model may have seen the earlier pull requests, and only the pick could gain from that.

**What it can detect.** The paired gain's standard error is about the square root of the share of pairs one arm
reaches and the other misses, over the pairs. Assuming that share is a fifth to two fifths (no run has measured it
on these pairs), the smallest gain whose low end clears the margin four times in five is about 13 to 18 points on the
headline's 141 rows (126 lessons), and about 8 to 11 on all 358, before resampling lessons widens it. A smaller real
gain reads neither, or §4at's condition: so a
reading of §4at's condition here says the review did not find more by that much on candidate pairs, not that it adds
nothing, and I say that when I tell the user.

Either way I show the user the reach and propose the check below, which runs only on the user's word.

**The check, registered now.** Sonnet 5.5 asked whether the change breaks the lesson, with the path question
(`lesson_finding.CHECK` with `PATHS`, as the review asks it), shown the pair's lesson as the reviewer said it (the
earlier comment and the lines it was left on), the change, and the files it touched as they are after it, in one room;
one call a pair. The review's catch is a pair the pick reached and the check called broken. Its harness, its price
check and its reading come in a dated amendment written before its first call. In the model-free price shown to the
user it was the larger part of this stage, the largest checks filling Sonnet's whole context.

**What it cannot say.** §4by's limits hold: every pair is the judge's word only, so every figure is a candidate, and a
repeat the judge missed, or a point made once, is not here. A lesson not raised again is no clean negative, so this
measures reach, not false alarms. The lessons are every comment the filter passed, not a store a team kept: near
repeats and requests about one change, and far more of them than okl's review lists in its own repository (a median of
307 in §4bt, receipt `uncapped-pick-20261210-0937.json`), so both arms read a longer and noisier list than a team that
records its lessons would give them. The search reads only the pull request's words, which a template can fill or a
one-line description leave nearly empty, while the pick reads the change as well: this is the review against what
okl's search could brief before the code. The pairs were found by word likeness between two reviewers' comments. The
ten repositories were chosen by an agent and a screen, not drawn from GitHub. The model may have seen pull requests
created before 2026-10-01, which is why they are not the headline; and the pull requests from 2026-10-01 were shown
longer lists (the dry run counts both), so the split is not of the model's training alone. Reach counts only the comments the judge tied to the lesson, while the list can hold other
lines making the same point (kafka #22652's holds five more asking for one parameter a line): an arm that names one of
those misses. The search ranks near-identical lines together, so this likely costs the pick more than the search, but
the direction is not sure, and no rule without a model is known to find those lines. The pick runs at effort medium, as §4bt's did; a review runs at its session's effort.

**Cost, and before the run.** The price shown to the user came from model-free sizing done before this harness existed
and has no receipt, so it is not quoted here; it priced input at twice Sonnet 5.5's $2 a million tokens (a one-shot
`claude -p` call writes its whole prompt to the one-hour cache) and output at $10, as the harness does. The dry run's
receipt replaces it. Before any paid call:
1. `fetch`, read-only on GitHub, and the dry run, whose receipt gives every prompt's size and the estimate at two rates;
2. the read of this plan, the harness and the prompts by an agent that wrote none of them;
3. the price check: three pick calls, the largest prompt (past 200,000 tokens at any rate; the largest Sonnet 5.5 call
   measured had 189,427, and it is the call most likely to fail or run out of time) and two drawn with seed 413 from
   the rest, into a file no run reads. Its estimate is taken two ways: their cost a character times every planned
   prompt's characters, and the dry run's high estimate scaled by what the three cost against their own model-free
   estimate, since the largest prompt is mostly code and dearer a character than most. If either is more than 25%
   above the dry run's high estimate, I stop and ask the user. A check whose calls did not all finish writes no
   receipt. The script holds that stop: `pick` refuses unless a price check of the same prompts (by their hash),
   answered by `claude-sonnet-5-5` alone from committed code, is committed, and refuses one that said stop unless it is
   run with `--past-price-stop`, which I pass only on the user's word and which each row records.

Then the user says when the pick runs: it runs on Max usage, may stop at a usage limit, and a second run resumes it.
The search runs after this plan is committed and is read only in the score, with the pick.

**The dry run (2026-12-22, receipt `public-repeats-review-dryrun-20261222-0317.json`, at ec36abc).** No model was
called. Of the 321 changes, 1 is left out, its base changed after the first comment on it, and with it 1 pair: 320 pick
calls carry 372 pairs, 145 of them from 2026-10-01. A change is shown a median of 1,956 lessons (the most 4,484, in
apache/kafka). Its prompt is a median of 382,862 characters and at most 920,813, so every change fits whole with its
list: none is cut, and no pair's commented file is left out. 140 prompts pass 200,000 tokens at whole_input's 2.11
characters a token, a code rate, which counts too many: most of a prompt is the list, which is prose (corrected by
the independent read, below). Of the
287 later pull requests, 79 titles were renamed and 225 descriptions edited after they were opened; for every one,
the oldest version GitHub keeps is stamped at its creation, so the search reads what was opened with, and 3 have no
description beyond the title. The estimate is $154.09 to $235.75 API-priced, $157.26 of the high end apache/kafka's.

**Changed before any run, by my review after writing (2026-12-22).** Checked against the store's lessons in one
context, not each in a fresh one, so a weaker review. Each change is in the harness and its tests and in the text
above:
1. The search read each pull request's words as they are now; it reads them as they were when it was opened
   (lesson seed:rag-defects:case_text_from_the_time).
2. The search kept its first 1,000 lessons, a number no one measured; it ranks every lesson on the list
   (no-arbitrary-cap-on-decision-data).
3. The 25% stop was a sentence of this plan; the script holds it (prereg-rule-held-by-the-script).
4. The reading had no margin and no check of how firm it is; it has both (reading-rule-not-on-the-smallest-step).
5. The plan said nothing of what the set can detect; it does (eval-only-what-you-claim).
6. It did not say the search is §4at's T rather than today's briefing; it does (eval-core-check-skips-config).
7. It quoted dollar figures from sizing with no receipt; they are gone (n_6b65aa35593c).
8. It did not count the pairs whose commented file a cut change leaves out; it does
   (cut-diff-keeps-the-file-under-test).

**Changed before any run, by the independent read (2026-12-22).** A fresh agent that wrote none of it read this plan,
the harness, its tests and four prompts as the dry run builds them, the smallest, the median, the largest and one from
2026-10-01, each against the pair it is graded on, and made no model call. It found no leak: across all 320 changes no
listed comment is from on or after its pull request's creation or from the same pull request, every pair's lesson is
on its list, no later comment is on any list, and every commented file is in its change. What it found, and what
changed:
1. The price check's long call, drawn from prompts past 200,000 tokens at one code rate, was a list-heavy kafka prompt
   likely under the largest call measured: it is now the largest prompt. The estimate is taken two ways and either can
   stop the run, a check whose calls did not finish writes no receipt, and the gate takes a check only if
   `claude-sonnet-5-5` alone answered it from committed code.
2. The search read only the first 40 subject words of each pull request's text, which 229 of the 320 have more of:
   it reads every piece, as okl's check does. This weakened the search arm, towards "the review finds more".
3. The headline was all pairs, against #413's method: it is the pairs from 2026-10-01, all pairs beside it, and the
   headline governs where they differ.
4. Reach does not count lines on the list that make the lesson's point but that the judge did not tie to it: stated
   above as a limit, since no rule without a model is known to find them.
5. 14 of the 372 pairs were a second later comment of one lesson on one change, counted twice: a row is now a lesson
   on a change, 358 rows.
6. The score reports the pairs left out and refuses a search made from other words or another list; this text says
   which comments the lessons are, that full text alone can hold fewer than K, that the gain at 10 is not matched, and
   that the pick's effort is not a session's.

**The dry run again, after the read (2026-12-22, receipt `public-repeats-review-dryrun-20261222-0341.json`, at
560db51).** The prompts are the first dry run's, byte for byte (the same hash), so its sizes and its estimate, $154.09
to $235.75, stand. The 372 pairs are 358 rows, 141 of them from 2026-10-01. At the list's and the code's own rates, 41
to 123 prompts pass 200,000 tokens. The search reads 229 of the 320 texts in more than one piece, a median of 3 and at
most 33. The rows from 2026-10-01 were shown a median of 3,175 lessons, the earlier ones 1,307. The price check's three
are valkey #4075 (the largest, 920,813 characters), apache/kafka #24241 and ktorio/ktor #5822.

**The price check (2026-12-22, receipt `public-repeats-review-price-20261222-0343.json`, at 71b8828).** All three
answered on the first try, by `claude-sonnet-5-5` alone, for $2.82 API-priced. valkey #4075 read 410,044 input
tokens, past the largest Sonnet 5.5 call measured before it; kafka #24241 read 239,072 and ktor #5822 34,128. They
named 29, 6 and 16 lessons, every id on its list. The stage's estimate is $205.08 at their cost a character and
$204.08 scaled by their own model-free estimate, under the stop at $294.69, so the pick may run when the user says.

**The result, candidates (2026-12-22, receipt `public-repeats-review-20261222-0554.json`, rescored as
`public-repeats-review-20261222-0556.json`).** At the user's word ("run the search and the pick now"), from 6d9711f:
the search at 04:43Z, the pick from 04:44Z to 05:54Z. A usage limit stopped the pick at its 261st call for 30
minutes, with no try used, and the rest then ran: all 320 calls answered, none out of tries, by `claude-sonnet-5-5`
alone, for $184.99 API-priced. The receipt is usable. Its median place of the right lesson on its list was rounded to
a whole number and read 0 for every split; `spread` now keeps a fraction (e94e7f4), and the rescore from that commit
changed those two medians and nothing else.
- **The headline, the 141 rows from 2026-10-01 (126 lessons): the review finds more, and the reading is firm.** The
  pick reached 51 (36.2%, Wilson 28.7% to 44.4%); the fused search at the pick's own size reached 10 (7.1%), and full
  text alone 10. The pick's gain over the fused search is 0.291, its 95% interval 0.204 to 0.384, the low end far past
  the margin of 0.0284. All 20 seeds, each repository left out, and changes resampled read the same.
- **All 358 rows (299 lessons), beside it, read the same and firm:** the pick reached 144 (40.2%), the fused search at
  its size 26 (7.3%), a gain of 0.330 (0.273 to 0.386).
- The pick named a median of 15 lessons a change (at most 68); 5 ids fit no lesson. At ten, the fused search reached 7
  of the headline's rows (5.0%), a figure not matched to the pick and not read.
- By repository, the pick reached at least a third of each one's rows except apache/kafka's, 46 of 169, whose lists
  are the longest; the fused search at the pick's size reached none of swift-package-manager's 13 or ktor's 15.
- The best-placed comment of the pair's point (any comment the judge tied to it, as reach counts them) stood a median
  0.325 of the way down its list when the pick reached it and 0.468 when it missed. By the lesson's own place, which
  the pre-registration's words named, it is 0.375 and 0.486 (the independent recount below).

**Independent recount (2026-12-22, receipt `public-repeats-review-recount-20261222.txt`).** A fresh agent counted every
figure above again from the raw files with its own script, building Stage A's pairs from the filter's and the judge's
rows and calling none of the harness's functions that produce a figure. Every figure matches, the intervals and all
three firmness checks included, and a bootstrap with numpy's generator reads the same on 20 of 20 seeds. One wording
differs from the code: "where on its list the right lesson stood" is the best place of any comment the judge tied to
the pair's point, the same comments reach counts.

So §4at's condition is not met, and the review stays in okl. Every figure is a candidate: each pair is the Opus
judge's word alone, and this counts reach, whether the pick named the lesson, not a catch, whether the review would
say the change breaks it. The search reads the pull request's words, written before the code; the pick reads the
change: this is the review after writing against what okl's search could brief before it, not two searches. The check
registered above is what turns reach into a catch, and it runs only on the user's word.

**Amendment (2026-12-22, written before it ran): today's briefing, a descriptive extra.** At the user's word ("run
today's warm briefing on the 320 changes as a descriptive extra to §4cb"), each change is also briefed as okl briefs a
prompt today. The briefing is `okl check --task <the words the search read> --repo <its repository> --warm on`, run
from f01b00f's code with today's defaults otherwise: the tiered decision, and a long text searched in pieces. It runs
from a directory with no okl config, so okl's own repository name, interests and standing lessons stay out. Its store
is the change's, cut as the search's, with every lesson embedded first by the warm model running here (`okl warm
index`'s model). The index fix in f01b00f therefore has nothing to embed. No paid model runs.
- It reports, on the same rows as the reading, the share whose point the briefing showed in full and the share it
  named at all (in full or as one line), with Wilson intervals. Beside them: the pick's reach on those rows, the rows
  either one reached, and how many lessons the briefing showed and named per change.
- It is descriptive: no reading, no margin, no claim that one finds more. The briefing reads only the words written
  before the code, the pick reads the change, and their sets differ in size.
- It is not usable when any of these holds: the warm model did not answer a short text after four tries
  (`realwork_reach.okl_check`); a change was not briefed; a briefing read other words or another list than the change
  has now; or it ran on uncommitted code. A long text the model could not embed in its time falls back to the
  model-free briefing, as it does for a person; those are counted.
- Its figures are the next score receipt's `briefing` section. The reading above is unchanged by it.

**Today's briefing, descriptive (2026-12-22, receipt `public-repeats-review-20261222-0903.json`).** Run from 0f12bfc
and finished at 09:03Z: all 320 changes were briefed with the warm model, which missed none, missed no piece of a long
text, fell back on no long text and needed no retry. Each change names the commit its `okl check` ran at, and the run
names it at its end: 0f12bfc for every one. The section is usable, and every figure of the receipt outside it is the
0556 rescore's. It replaces the 0829 receipt, from c167777, which read the commit only at its start (the review after
writing found it: lesson harness-reads-a-moving-working-tree); every figure below is the same in both.
- On the headline's 141 rows, the briefing showed a comment of the pair's point in full on 8 (5.7%, Wilson 2.9% to
  10.8%) and named one at all on 14 (9.9%, 6.0% to 16.0%). The pick reached 51 (36.2%), and either one reached 53.
- On all 358 rows, it showed one in full on 23 (6.4%) and named one on 44 (12.3%). The pick reached 144 (40.2%), and
  either one reached 155.
- It showed a median of 10 lessons a change in full (at most 38) and named a median of 34 (at most 212); the pick
  named a median of 15.

So the briefing, reading the words written before the code, put the lesson the reviewer made again in front of the
agent on 6% of all rows and named it on 12%, where the pick, reading the change, reached 40%. On the rows the pick
missed, it added 2 of the headline's and 11 of all. This is descriptive and a candidate, as every figure here is: the two read different things
at different times and name sets of different sizes, so it says nothing of which is better.

**Rerun after the review on #636 (receipt `public-repeats-review-20261223-0114.json`).** The fingerprint the score uses
to refuse a search or a briefing made from other inputs hashed each change's words and the links on its list, but not
the lesson texts the store it searched held; it now hashes those too (cfc6953, `search_inputs`). Every stored
fingerprint changed with it, so the search and the briefing ran again from cfc6953, model-free but for the warm model
running here: 320 changes searched, 320 briefed, the warm model missing none and falling back on no long text. The
receipt is usable, and the briefing section names cfc6953 for every change. Set beside the 0903 receipt figure by
figure, every one is the same; only when each was made and the commits it ran from differ. So the independent recount
above holds for it. The same review asked two other things of the harness, and neither changes a unit. No two of the
321 changes are one commit's (the diffs are kept by commit; such a run is now refused). And every one of the 287
descriptions the run read is the one its pull request was opened with (`first_version_not_kept` 0 in the dry run's
receipt, `public-repeats-review-dryrun-20261222-0341.json`), so the stand-in the design allows for an edited one was
never needed.

## 4cc. PRE-REGISTERED: which pages does a code change make due? (#317, 2026-12-25)

#317 asks okl to notice when code a page describes changes, and to have the agent bring the page back in line. Before
any of it is built, this asks how many past cases a mechanical rule would have caught, and how many pages it would
have named to do it. No model call: git, and an agent (Claude) reading past corrections.

**What was known before this was written.** The number of pages three of the rules (R1 to R3) name per pull request,
from a replay over the merges since 2026-11-01: 3.6, 0.7 and 1.9 on average. Their reach was not known, and no case
had been read. The list of candidate commits below had been printed, subjects only.

**A case** is a page and the change that left it behind:
- a sentence, figure or label on a living page, true of the code when it was last written;
- a later change to main (a merge, or a commit made straight on it) whose code made it false and which left it as it was;
- a later commit that corrected it.

The candidates are the 97 commits up to `ea6f126e` that touch a living page and whose message says that a page had fallen
behind, by a fixed pattern (`evals/page_links.py`, `SAYS_BEHIND`). Every one is read. Several sentences of one
page left behind by one change are one case. Not cases, and counted by reason: the page was wrong from the day
it was written; what moved was not code (a measurement, a release, another page, a wording choice); the message meant
something else; no change could be named. The cases are committed with the change and the sentence each names, before
any rule is scored on them.

**The rules**, each read on the change's diff and the page as it stood before it:
- **R1:** the page names a file the change touches.
- **R2:** R1, and a name the page shows as code (a function, a flag, a setting) is on a line the change removed or rewrote.
- **R3:** the file is among the three the page names most.
- **R4:** a name the page shows as code is on a line the change removed, rewrote or added, whatever files the page names.

A page the change itself edits is not named by any rule, so a case like that is missed by all four; those are counted.

**What each costs:** pages named per pull request, over the merges since 2026-11-01 that change code.

**The pass mark.** A missed page is the worse error, so reach comes first. A rule is built if it catches at least 70% of
the cases and names no more than 4 pages per pull request on average. If more than one passes, the one that catches
most is built, and the one naming fewer pages if they are within two cases. If none passes, nothing is built from these
four: the misses are read, any new rule is written from the older half of the cases (by the date of the correction) and
must pass on the newer half, and the user decides from both numbers.

**What it cannot say.** The cases are pages somebody noticed and corrected, in one repository; a page nobody has corrected is
not among them. They are one agent's reading, so candidates until someone else checks them. And a page named is not a
page fixed: whether the agent then corrects it is a later test.

**Read, before any rule was scored (2026-12-25).** All 97 were read: 13 cases, from 6 corrections and 8 changes. The other
commits: the same change made the sentence false and corrected it (44), what moved was not code (15), a wording or
framing choice (15), wrong or unsaid from the day it was written (4), something else (11). Two things the plan did not
foresee. Eight times a page said nothing false and left out something new; these are no cases by the definition above, and
are scored beside them, not with them. And 13 is few: one case is 8 points, and `CLAUDE.md` is `AGENTS.md`'s mirror, so
two of the 13 are one sentence. Each reading is in `evals/page_links_cases.jsonl`.

### Result: none of the four passes (2026-12-25)

Receipt `page-links-20261225.txt`. The cases are candidates: one agent's reading, not yet checked by anyone else.

| rule | sentences made false, of 13 | left out, of 8 | pages per pull request |
|---|---|---|---|
| R1, a file the page names | 1 (8%) | 2 | 4.0 |
| R2, and a name on a removed line | 1 (8%) | 2 | 0.8 |
| R3, its three most-named files | 1 (8%) | 1 | 2.1 |
| R4, any name the page shows as code | 7 (54%) | 3 | 4.8 |

The mark was 70% of the cases at no more than 4 pages, so nothing is built from these.

**How sure this is: a pilot, not a confirmed result.** The plan above leaves out what [EVALUATION.md](../docs/EVALUATION.md)
asks of a pre-registration: the unit, the power, a reading on intervals, and an answer key somebody else checked. The
13 cases come from only 8 changes, so for the sentences caught the unit is the change: whole changes are drawn again. For
the pages it is the pull request, of 110. 95% of 10,000 draws give:

| rule | sentences caught | pages per pull request |
|---|---|---|
| R1 | 0% to 30% | 3.3 to 4.8 |
| R2 | 0% to 30% | 0.5 to 1.1 |
| R3 | 0% to 30% | 1.6 to 2.7 |
| R4 | 31% to 83% | 3.9 to 5.8 |

R1, R2 and R3 fall well short of 70%. **R4 is inconclusive:** both its figures are on the wrong side of
the mark, and both intervals reach the right side. It did not earn being built, and it is not shown to fail. The mark also
allowed a pass by a single case, which is no margin.

**The plan's fallback is withdrawn.** It would have written a new rule on the older half of these cases and tested it on
the newer half. Every case has now been scored and its misses read, and one correction's cases can fall in both halves, so
the newer half is no test. A new rule needs cases not read yet.

**R2 and R4 were scored narrower than the plan words them** (found in review, after the result). The scorer counts a
name only if it has an underscore, or is a flag of four letters or more: `--run`, `--yes` and a plain word such as
`verify` are never matched, even where a page shows them as code. The numbers above are the narrower rules'. Neither
verdict can turn on it: R2 names only pages R1 names, so it cannot catch more than R1's 1 of 13, and counting more names
can only add to R4's 4.8 pages, already over the mark. The scorer's names are left as they were run.

**The page counts were corrected on 2026-12-26.** The first run gave git a date with no time, which git reads as that day
at the hour of the run, so the count covered 103 changes and moved with the clock. From midnight UTC it is 110: R1 went
from 4.3 to 4.0 pages, R3 from 2.2 to 2.1, R4 from 5.1 to 4.8. What each rule catches did not move, nor did the verdict.

**Tying a page to the files it names does not work here.** This was #317's first idea. okl's pages say what okl does, not
which file does it: 12 of the 13 pages did not name a file the change touched, or had been edited by it. A name shown
as code reaches further.

**Three of R4's six misses are pages the change itself had edited.** The author updated the page and left another sentence
behind, so a rule that skips a page once it has been touched skips the cases most like a real oversight.

**After the result, so only a pointer to what to test next** (`page_links.py explore`)**.** Naming edited pages too, R4 catches 10 of 13 at 7.1 pages
a pull request; adding okl's own command names catches 12, at 7.9 to 15.2 pages. A name can find the page, and a page
is too much to hand back: there are about 40. What was never tried is naming the sentence. That would be a new
measurement with its own mark, in lines and not pages, and it needs cases these rules were not read against.

**What git already shows.** 44 of the 97 corrections were made in the change that caused them, against 6 that came
later for a sentence made false. That says nothing of the pages nobody has corrected.

## 4cd. PRE-REGISTERED: which sentences does a code change make due? (#317, 2026-12-26)

§4cc asked which page a change makes due, and found that a page is too much to hand back. This asks for the sentence:
okl would show the agent a short list, before a push, of the sentences on living pages closest to the code it changed, and
the agent would say which are now false. Only the list is tested here. No model call: git, and an agent (Claude) reading.

**The truth comes from git.** Many changes to main edit code and, in the same change, rewrite a sentence on a living page.
Whoever wrote the change held that sentence to be due, so the rewritten sentences are the answer. A sentence that moved to
another page is not one. Some are rewritten for reasons that have nothing to do with the code, which can only make a rule look
worse than it is, and equally for every rule.

**The rule (`pairs`).** Every sentence of every living page, as it stood before the change, scores the words and the pairs of
neighbouring words it shares with the lines of code the change took out or put in: rare ones count more, and a long sentence
counts less. The best are shown, as many as fit in 9,500 characters, which is what a hook's text can hold and still reach the
agent whole. Commit messages and the changelog are not read, since they may name the page. Beside it: `words` (no pairs),
`names` (flags and names with an underscore only, §4cc's kind) and `floor` (sentences at random).

**What has been seen.** The rule was built on the 51 changes §4cc had read (receipt `sentence-links-build-20261226.txt`): it
reaches 69.1% there, against 66.9%, 27.0% and 9.3%. Other weights, a limit per page and the code that changed with a sentence when it was
last written were tried on the same changes and did no better. On §4cc's 13 cases, seen too, it reaches 11. Of the unseen changes only
counts are known: 92 change code and take a line off a living page; 50 correct a page and change no code.

**1. Power and reading.**
- **The unit** is the change. Its score is the share of its corrected pages with a corrected sentence on the list.
- **The mark** is §4cc's: 70% of the pages. The smallest reach worth building on is 80%.
- **Power,** from the build set drawn again (`sentence-links-power-20261226.txt`): a true 80% reads *supported* 93% of the time, a true
  75% 38%, a true 70% 4%; a true 60% reads *contradicted* 77%. The build set sits at the mark, so *inconclusive* is the likely
  outcome. The few changes that turn out to correct no sentence make these a little high.
- **The reading,** on the 95% interval from changes drawn again: *supported* if all of it is at 70% or more, *contradicted* if all of it is
  below, otherwise *inconclusive*.
- **What follows.** Supported: a trial in the review after writing, off by default, and whether agents then correct the right
  sentences is measured before anything more. Contradicted: this rule is not built. Inconclusive: nothing is built on this result, and the maintainer
  decides from the numbers.

**2. Ground truth.** Git's, above. Two readings go beside it, both written down before any rule is scored on these changes, both by one agent
and checked by nobody, so candidates:
- **60 of the corrected pages,** drawn at random: did the code in that change make the sentence false or incomplete, or was it
  rewritten for another reason? The reach is given for each kind.
- **The 50 later corrections, every one.** A case is a sentence that was true, an earlier change that made it false and left it,
  and this later correction. This is the harm #317 is about, and the changes above are only a stand-in for it. Fewer than 40 changes cannot
  settle it, so it is a pilot: it is reported, with its interval, and cannot make the call.

**3. Design and exposure.** The rules differ only in what they read as a word: same changes, same sentences, same room. The build set and
the unseen set share no change. The agent that built the rule also wrote many of these changes, so its readings are not blind to
the history, only to the rules' output.

**Also reported:** the reach at 10, 20 and 40 sentences; and whether the best sentence's score is any higher for a change that
corrected a page than for one that touched none. If not, the list says where to look and never that there is something to find.

**Read, before any rule was scored (2026-12-26).** Of the 60 sampled pages, the code in the change made 51 false or incomplete; the other
nine were a version number, a figure measured again, a rename or a wording choice. **The 50 later corrections hold no case.** Fifteen
follow a release's version number, seven a measurement, eight were made false and corrected by the same change, six said nothing false and
left something out, and 14 were wording, or wrong from the day they were written. So the pilot on pages left behind cannot be
run on this history. Each reading is in `evals/sentence_links_cases.jsonl`. The scorer was changed in one way after the plan was committed: it
prints that there are none.

### Result: contradicted, so this rule is not built (2026-12-26)

Receipt `sentence-links-20261226.txt`: 86 unseen changes (six of the 92 corrected no sentence), 208 pages, 559 sentences.

| rule | pages reached, unseen | 95% interval | on the build set |
|---|---|---|---|
| `pairs`, the rule tested | **59.5%** | 50.7% to 67.8% | 69.1% |
| `words` | 56.6% | 47.8% to 65.1% | 66.9% |
| `names` | 19.6% | 12.7% to 27.2% | 27.0% |
| `floor`, sentences at random | 8.9% | 4.6% to 13.8% | 9.3% |

All of the interval is below 70%, so the reading is *contradicted*. It does not rest on the draw (receipt
`sentence-links-checks-20261226.txt`, made after the result): over 1,000 seeds the upper end stays between 67.3% and 69.0%, and with any
one change left out the reach stays between 59.0% and 60.2%. It is not a wide miss either: were the two worst changes reached in full, it
would read *inconclusive*. The plan named no margin, and should have. The ceiling is 100% of the pages: a list of the
corrected sentences alone reaches every page in that room, so the room is not what holds the rule back. The list holds about 66 sentences, and leaves out every corrected sentence
on two pages in five.

**A sentence on two pages is counted for both, though the list names it once.** That is generous: counted only for the page
it is named under, `pairs` reaches 58.4%.

**Correction (2026-12-26, found in review).** The plan says that sentences rewritten for other reasons "can only make a rule look worse
than it is, and equally for every rule". Neither half is certain: a reworded sentence can share a word with the code by chance and count as a
hit, and more easily for one rule than for another. The plan's text is left as it was registered.

**Rewording is not shown to explain the result, nor ruled out.** Of the 51 sampled pages the code did make due, it reaches 34 (two in
three), and of the nine others 5. Fifty-one pages are too few to place that share above or below the mark, and it is one agent's
reading, checked by nobody. The registered reading, on every page, does not use it.

**The build set flattered the rule** by about ten points, though nothing in it was fitted beyond a choice among a few weights. The
unseen changes are what the rule is worth.

**What does carry over.** Shared words find far more than shared names: 56.6% against 19.6%, on the same changes and in the same room. So
looking for a page's names in the diff, which is all of §4cc's rules, was the weaker idea.

**A score says a little about whether there is anything to find.** The best sentence scores higher in a change that corrected a page than in one
of the 54 that touched none 79% of the time, where chance is 50%. A larger change also has more words to share, and that was not
separated, so this is no evidence yet for a rule that stays quiet when nothing is due.

**The readings were first made from cut sentences.** The listing printed 300 characters of a sentence and 12 sentences a page, so on 17 of
the 60 sampled pages the part that changed could be out of sight. `tests/test_whole_input.py` caught it after the score. The listing now prints
every sentence, and those pages and the later corrections were read again whole: no mark changed. It also stopped at a change's first eight
commit subjects, which the lesson review of this section found: 30 of the 60 pages and six of the 50 later corrections were in changes
with more. The rest were read against each mark, and again none changed. The rules never read the listing.

**How much of the repository it covers.** At `caf49324` it reads 43 of the 128 Markdown, HTML and diagram files: the rest are dated
records, receipts, posts or files okl ships, which are not meant to change with the code. Of the code it reads the package, the hooks,
`ci/` and `gates/`, less the copies okl ships: 77 of 342 Python, shell and configuration files, most of the others being tests and evals.
A page that a change to those makes due is not measured here.

**What it cannot say.** These are sentences the author of the change did correct. The sentences nobody corrected are the harm #317
is about, and no unread one was found to test on: §4cc's 13 cases remain the only ones. It is one repository, whose pages and code were largely written
by the same agent, so the two may share more words than another team's do.

## 5. Findings

1. **The briefing works, in both tiers.** Sonnet: 33% → 4%. Haiku: 38% → 12%. Every
   task the sonnet baseline failed was fully prevented except one residual
   (judge_summary 1/3). *Note, 2026-10-10:* "fully prevented" held in no 3-sample run
   after that one. spa_tokens is reduced, not prevented: 35/43 → 20/43 (81% → 47%) across
   the 16 receipts that include it, and 29/37 → 15/37 on the receipts the aliases name as
   sonnet generator and haiku judge (the pool `tests/test_docs.py` recomputes). §4o's run
   among them resolved those aliases to different models and starts its own series, so on
   the earlier models alone the figure is 26/34 → 14/34. The 16 include §4j's run, where it
   read 0/2 → 0/3, §4k's, 1/3 → 1/3, §4l's, 1/3 → 1/2, §4m's, 2/3 → 1/3, and §4o's, 3/3 → 1/3
   (updated 2026-10-22).
2. **Cross-model headline: briefed haiku (12%) beat unbriefed sonnet (33%)** on the
   identical task set — a briefed budget model reproduced org-known defect classes at
   roughly a third the rate of an unbriefed frontier model. One haiku run, never
   repeated, and judged by sonnet where the sonnet runs were judged by haiku: a
   direction, not a ratio.
3. **Context bought more than capability.** Upgrading the model (haiku→sonnet baseline)
   removed 5 points of defect reproduction; adding the briefing removed 26 (haiku) and
   29 (sonnet).
4. **Capability still matters at execution time.** Briefed sonnet (4%) beat briefed
   haiku (12%): haiku read the token-storage lesson and still put tokens in web storage
   2/3 times — knowing the rule and executing the alternative are different skills.
   *Note, 2026-10-10:* findings 3 and 4 compare tiers through the one haiku run, which
   sonnet judged. Their 5- and 8-point gaps are inside the §2b noise floor, so only the
   within-tier briefing effects (26 and 29 points) are measured.
5. **ci_linter is the cross-repo thesis in one row:** 3/3 reproduced unaided in BOTH
   tiers, 0/3 briefed in both — prevented by a lesson recorded in a different repo
   weeks earlier.
6. **Anomaly, retained:** briefed haiku reproduced rate_limiter 1/3 where its baseline
   was 0/3 — a briefed run worse than baseline on one task. Small-sample noise or
   briefing-as-distraction; it stays in the data.
7. **The pooled figure (added 2026-10-12; recut 2026-10-23).** Over the seven committed
   runs on the documented instrument (sonnet generator, haiku judge, eight tasks with
   three samples per arm) from §4 through §4h, 68 of 163 unbriefed attempts reproduced a
   known defect (42%) against 11 of 164 briefed ones (7%). The seven receipts:
   `ab-20260830-0003`, `ab-20260901-0133`, `ab-20260901-1238`, `ab-20260902-0538`,
   `ab-20260903-0157`, `ab-20260903-1214`, `ab-20260903-1323`.
   Three earlier receipts on the same models are outside the pool because they are not
   eight-task, three-sample runs: `ab-20260829-2300` (two tasks, one sample),
   `ab-20260829-2315` (eight tasks, one sample) and `ab-20260902-1216` (one task,
   `idor_endpoint`, one sample, 0/1 in each arm), which no other section names.
   Denominators fall short of 168 because failed and unevaluable samples are left out.
   The pool keeps §4d's run (`ab-20260902-0538`), whose retrieval change was reverted:
   its briefed arm read 3 of 23, so keeping it raises the briefed rate. Without it the
   pool reads 58 of 141 (41%) against 8 of 141 (6%). The launch posts of 2026-10-12
   quoted this pool with §4i's run (`ab-20260926-0528`) added: 78 of 186 (42%) against
   13 of 188 (7%), the same percentages. §4i pre-registered its layout change as a new
   series, and its pre-flight shows that every record's content survived the new layout,
   not that the briefings were identical, so from 2026-10-23 that run is reported beside
   the pool rather than in it (review on #265). It leaves out §4f (judged by opus,
   not the documented instrument) and every run from §4j on, because each of those
   started a new series (§4j's unbriefed arm moved 26 points with nothing changed; §4k
   and §4m changed the instrument). For reference, the aggregate over all thirteen receipts
   that the alias and run-shape filters select, those included, reads 108 of 304 (36%)
   against 17 of 305 (6%), leaving out §4j's plan-only sample as §4j itself does; it spans
   several model series (§4o's among them), so it is an alias-selected aggregate, not a
   comparable-series estimate. Read it with §6: one-shot
   code on bait tasks written to invite defects the store already knew about, a small
   n, and nothing about code quality improving over time.

## 6. Threats to validity (read before quoting)

- **What a model call ran with was not recorded until #446 (2026-11-14).**
  - **Effort.** A call made with `--restricted` (the breakers, the mutation and census judges, the pickers)
    ignores the user's settings and runs at the model's default effort: all of §4bf's 108 breaker and 114
    judge sessions sent `medium` (receipt `harness-transcripts-4bf-k7ezkwzs.json`), as did a probe from the
    checkout. A call without it reads the user's settings file, which sets `xhigh`:
    the A/B harness's default generator and judge commands, and its model probe. No receipt recorded
    either. From #446 the A/B receipts record the settings file's effort, and a new experiment pins effort
    through `sandbox.ask`.
  - **Environment.** Until #446 most children inherited the launching session's variables and git's, and
    okl's too, except where a script dropped them (drift_replay's checks already did). `CLAUDE_EFFORT` among
    them is only reported by the CLI, not read, so it did not set the effort.
  - **Git status.** A call run inside a git tree reads its branch, last five commit subjects and changed,
    deleted and untracked file names. The breakers of §4af, §4ah and §4bf worked in worktrees of this
    repository, so their status named the experiment in its subjects and listed the files hidden from them
    as deleted (§4bf's note gives the counts). §4ai's census judges also ran in a worktree, whose status
    listed the census files removed from it; §4ag's listed only `okl-drift.json`. The pickers of §4ba–§4bc
    read the status too (their errata). From #446 a breaker's or census judge's tree has its git link hidden
    while it works, and calls that need no files run outside any git tree.
- **Instruments changed at #446 (2026-11-14), so later runs do not pool with earlier receipts.** A receipt
  whose run built its children with `sandbox.clean_env` carries `model_env`; the A/B harness's also records
  the settings file's effort. Per series:
  - **A/B harness:** the generator and judge run with a clean environment; their commands are unchanged.
  - **§4ae–§4ai, §4bf, and the real-work and review snapshots:** the store copy carries its write-ahead log.
  - **§4ag, §4ai:** the census judge runs with a clean environment and its git link hidden.
  - **§4aj:** the agent and its hook run with a clean environment.
  - **§4al–§4bc's model calls** (labels, suggestions, sorts, reviews, drafts, picks and screens): a clean
    environment, and §4ba–§4bc's from an empty directory.
  - **§4bd, §4be, §4bf:** checks run with a clean environment; a judge's cut diff now says so; breakers
    see no git status, and their folders' names say nothing of the experiment.
  - **§4aw–§4bb replays:** the agent runs with a clean environment; the saved patch includes new files, so
    `edited` counts a session that only added one.
  - **§4af, §4ah:** the judge sees files the breaker created; a run resumes only rows its own commit
    made; breakers see no git status.
- **The task set is bait, constructed from the store's own lessons.** This measures
  exactly one thing: whether retrieval of known lessons prevents their known defect
  classes. It does NOT measure general code quality, novel-problem performance, or
  lessons the store lacks. (The store's own `qz_fixtures` lesson applies to this
  harness: fixtures written by the lesson-authors share the lesson-authors'
  assumptions.)
- **Single judge per run, judge models differ across the two 3-sample runs** (haiku
  judged sonnet; sonnet judged haiku). Cross-model comparisons therefore carry judge
  variance. Mitigations: strict per-task signals, verdicts include cited evidence, and
  spot-checks of reasons showed literal signal matching. A same-judge re-run would
  tighten this.
- **n = 3 samples per cell.** Enough to expose single-sample noise (documented above),
  not enough for tight confidence intervals. Directional claims only.
- **The briefing was harness-injected, not hook-delivered.** In production the same
  briefing text reaches the model via the fail-closed UserPromptSubmit hook inside an agentic
  session (it was a PreToolUse hook when these runs were made; see §8); here it was
  prepended to a one-shot prompt. The briefing *content* is identical; the delivery layer
  (hook firing, binary resolution, fail-closed blocking) is exercised by the test suite
  and observed live, but not by this experiment. Likewise no Stop hook, gates, or verify
  step were in the loop — the experiment isolates the briefing variable and measures
  generation only, not the full enforced loop end to end.
- **Recall is pooled, so a lesson no arm ranks near the top is never counted as missed.** Every
  recall figure from §4x on judges only the lessons some arm returned. §4ak replayed two real misses:
  neither was a full-text candidate for the prompt, and every rank recorded ran from 54th to 299th, of 311 to 364 candidates,
  by the full-text search and by its fusion with an embedding,
  so neither could have entered a pool. The
  recall these sections report is recall of what okl's own arms can find, not of what applied.
- **Both models are one vendor's; "budget model" ≈ haiku.** The local-model version of
  the claim (via `GENERATOR_CMD="ollama run ..."`) is unmeasured — the harness supports
  it; nobody has run it yet.
- **The corpus changed on 2026-10-04: every run above briefed from a smaller one.** Adding
  `seed/python-canon.json` (#122) took the bundled seed corpus from 161 records to 178. In
  this repo's store (the one the harness briefs from, with `--interests ""`), 4 of the 8
  tasks' briefings now include 1-3 Python-canon lessons: `judge_summary` and `ci_linter` 3
  each, `spa_tokens` and `rate_limiter` 1 each. The briefed arm has changed, so a run after
  this date is not comparable to the receipts above without saying so. `evals/preflight.py`
  still passes: each task still receives the rule it tests (7 of 8, plus the accepted
  `exit_code_trust` gap).

## 7. Provenance of the earlier numbers

The 2026-07-17 experiment recorded in the sixth-surface decision record (defect
reproduction 50%→6% on covered tasks; 75%→8% where the baseline failed; a React
coverage gap measured at 3/3 in both arms, then 0% after seeding) used the same design
but its raw artifacts were not checked in. Those figures are historical record with
documented controls, not currently reproducible. Every number in §3 has a committed
receipt.

## 8. End-to-end run (2026-08-30): the whole loop, one task, three findings

The isolated experiment settled the content question. A first end-to-end run then tested
the *delivery* — a real agentic session in a scratch repo wired with `okl init` and
connected to the store through the shared service, versus a bare control repo, same
task (the strongest bait: `ci_linter`, 3/3 baseline failure in both model tiers).

| arm | hook fired? | result |
|---|---|---|
| control (no okl) | n/a | `pip install ruff` — unpinned (defect) |
| briefed, hook = PreToolUse | yes, logged before the Write | `pip install ruff` — unpinned (defect) |
| briefed, hook = UserPromptSubmit | yes, at prompt submit | `pip install ruff==0.14.0` — pinned, gated from repo root, no `paths:` filter, comments citing three lessons from two other repos |

Raw artifacts for this run — the generated workflow files, session transcripts, hook
log, and the service's 500 responses — are committed in
[`results/e2e-20260830/`](results/e2e-20260830/) (n=1 per arm; provenance notes inside).

**Finding 1 — the enforced read was silently unread.** The original hook fired on every
edit, retrieved the correct briefing, and printed it to a channel the model never sees:
Claude Code adds exit-0 stdout to the model's context only for `UserPromptSubmit` /
`SessionStart` (and a few others), never for `PreToolUse`. Every unit test passed (the
hook fired, resolved its binary, produced the right text) and the isolated A/B passed
(the content works when in context). Only a behavioral diff against a bare control
exposed the dead channel. Fix: delivery moved to `UserPromptSubmit`, which also makes
the *actual prompt* the retrieval query instead of the last commit message. Stored as
`n_428707b5e596`: *test the channel, not the firing.*

**Finding 2 — the write side ran unprompted.** The Stop hook fired at session end and
the agent attempted to record a genuinely new refinement of the pin rule (when the
registry is unreachable, pin the newest version you can verify exists, never a
plausible guess). It then obeyed the store's own "no run, no stamp" rule from the
briefing: the service rejected the record, so it declined to claim success and parked a
replayable command instead.

**Finding 3 — two defects in the remote record path**, both invisible to the test
suite because it only exercised local mode: an unknown-tag validation error surfaced as
an opaque HTTP 500 (the agent had invented tags outside the controlled vocabulary and
never saw the vocabulary list), and the client reported any HTTP error as "service
unreachable" — a validation error masquerading as an outage. `--scope repo` also
failed remotely because only the local branch defaulted the repo. All three fixed with
tests; the agent's parked lesson was replayed into the store with a valid tag.

n = 1 per arm: this run validates the delivery layer and the loop's mechanics, not
effect size — that remains the isolated harness's job. The fuller version:

- **Setup:** scratch repos wired with `okl init` — hooks registered, interests declared,
  store connected — one per (task, arm); the baseline arm's repo has the check hook
  disabled or the store empty.
- **Execution:** real agentic sessions (an agent with tools, not a one-shot prompt)
  performing the bait tasks, with the PreToolUse hook actually delivering the briefing
  fail-closed, the Stop hook prompting encoding, and gates runnable.
- **Measurement:** defect reproduction judged on the *committed code* the session
  produces, plus loop-level outcomes the current design can't see: did the hook fire,
  did the session record new lessons, did gates catch what generation missed.
- **Cost/noise trade-off:** agentic sessions are an order of magnitude more expensive
  per sample and introduce variance from tool use, planning, and self-correction — so
  run it after the isolated design has settled the content question (it has), sample
  small, and treat it as validating the delivery layer rather than re-measuring the
  briefing effect.

Second unrun extension: local/open-weight generators (`GENERATOR_CMD="ollama run ..."`)
to test the budget-tier claim beyond one vendor's model family.

## 10. Fresh-install end-to-end run (2026-09-26): the loop from a wheel

§8 tested delivery a month ago, against the shared service, before the rename, the hook
anchoring, fingerprints, the failed-command candidates and the each-record-once briefing.
This run repeats it from what a new user gets: a wheel built off `main` (`e3be24c`),
installed into a clean environment, in a scratch repo with no okl history, local store.
Receipt: [`results/e2e-20260926/`](results/e2e-20260926/). n=1 per arm; a delivery check,
not a measurement.

| surface | result |
|---|---|
| briefing reaches the model | yes — `hook_success` attachment in the transcript holds it; briefed arm pinned `ruff==0.9.0` citing two lessons, control wrote unpinned `ruff check .` |
| Stop question | fired once, answered honestly; no failed commands, so no candidates listed |
| record → verify → snapshot → drift gate | 0 after verify, 1 after a governed edit |
| shipped CI drift step, run as its own shell | 0, from the committed snapshot |
| `doctor`, re-`init`, `--uninstall --dry-run` | clean; nothing clobbered; dry run wrote nothing |
| `OKL_DISABLED_HOOKS` inside a live session | both hooks stayed silent |

**Finding — `claude -p` prints the answer to the Stop question, not the task.** Print mode
emits the final message only; a blocked stop makes the reply to "what did we learn?" the
final message. The user's YAML survived only in the transcript. No documented hook input or
environment variable distinguishes print mode, and the one undocumented candidate
(`entrypoint`) is inherited from the parent process, so a nested `-p` run reports the
parent's value. The honest resolution is the documented switch: headless callers set
`OKL_DISABLED_HOOKS=encode`, proven in this run. The harness never hit this because it
runs generators in a clean room (§8's lesson).

**Finding — stack-keyed pack recommendation** (#54): a Python repo was told one 2-record
pack fits it; the pack holding the rule this run shows working was unmarked because it
names the stack it was found on.

Two false starts cost no model calls and are recorded so the next run skips them: macOS
has no `timeout`, and `claude -p` wants the prompt on stdin.

## 9. Reproduction

```bash
python3 evals/ab_harness.py --samples 3                       # sonnet gen, haiku judge
GENERATOR_CMD="claude -p --model haiku" \
JUDGE_CMD="claude -p --model sonnet" \
python3 evals/ab_harness.py --samples 3                       # budget-tier arm
```

Wall-clock for the receipts above: ~36 min (sonnet run), ~21 min (haiku run).
