# Related work: what the research measured, and where okl stands

Part of okl's documentation; the [README](../README.md) is the short version, and
[Where this sits](WHERE-THIS-SITS.md) covers the product landscape. This page covers the
research literature only. It is dated, it cites arXiv ids, and every figure was read from
the paper's own pages (noted per row), never from a search snippet. Products are not
compared here; a product enters public copy only with a measured comparison and a receipt
in [evals/results/](../evals/results/).

Read on 2026-10-21. A wider reading on 2026-11-10, about 150 papers across every layer of okl from
recording to evaluation, is [Research on each layer of okl](research/okl-layers-2026-11-10.md).
A reading on 2026-11-29 added three papers on several tasks sharing one prompt; they have their own
section at the end of this page.

## Seven results from 2026

| Paper | Who | What it shows | Where okl stands |
| --- | --- | --- | --- |
| **ContextCov**: Bridging the Gap Between Developer Intent and Autonomous Agent Execution. [arXiv 2603.00822](https://arxiv.org/abs/2603.00822), v2 4 May 2026 (pp. 1–3 read) | University of Washington | Compiles instruction files (`AGENTS.md`, `CLAUDE.md`, `copilot-instructions.md`) into four check modules: Tree-sitter queries for code patterns, PATH shims that intercept forbidden commands, architectural validators for layering, and a fourth that puts a model in the loop as judge. On SWE-bench Lite (12 repositories, 300 tasks) it reaches 88.3% constraint compliance against 67.0% prompt-only and 50.3% LLM reflection, at 3.4× lower feedback cost. Code: reSHARMA/ContextCov. | The closest prior art to loading rules as lessons that carry a check. ContextCov generates the checks from the prose and enforces at agent run time; okl keeps the check you wrote beside the lesson that says why, marks the lesson stale when the governed files move, re-runs the check on `okl reverify`, and blocks the push until it passes. The README's "instruction-file linters" bullet describes a narrower category than this; ContextCov is a constraint compiler, and the two are complementary: its three static modules generate candidate `--run` values; the model-judged one has no deterministic counterpart in okl. |
| **TRACE**: Getting Better at Working With You: Compiling User Corrections into Runtime Enforcement for Coding Agents. [arXiv 2606.13174v1](https://arxiv.org/abs/2606.13174v1), 11 Jun 2026 (pp. 1–3 read; v2 of 25 Oct 2026 is retitled *TellOnce: Correcting Coding Agents Once, Improving Their Future Actions* and no longer reports the 100.0%, 37.6%, 2.0% and 60.5% figures quoted here, which are v1's; its 57.5% stands, checked 2026-11-08) | University of Notre Dame, IBM Research, Tencent AI Lab | Memory alone does not force compliance: with Mem0 memory, 57.5% of applicable preference checks were still violated. Compiling corrections into runtime checks the agent must pass cut held-out violations from 100.0% to 37.6% in distribution and to 2.0% out of distribution on ClawArena, and from 100.0% to 60.5% on MemoryArena-derived tasks, while matching the strongest memory baseline on task pass. Code: YujunZhou/TRACE_exp and YujunZhou/tellonce. | The same thesis as a lesson with a `--run` check and a gate, measured on different benchmarks. TRACE mines corrections per user at session time; okl's checks are committed, re-run on demand after drift, and gated at push and in CI. Its "access–compliance gap" is the analogue of what okl's harness reports, not the same measure: TRACE counts violations of applicable user-preference checks, while [evals/REPORT.md](../evals/REPORT.md) §5 finding 7 counts reproduction of known defects on seeded tasks, 42% → 7% (68 of 163 unbriefed attempts against 11 of 164 briefed), and claims nothing about general code quality. |
| **Phantom Guardrails**: When Self-Improving Agent Harnesses Fix Failures That Never Happened. [arXiv 2607.13083](https://arxiv.org/abs/2607.13083), 13 Jul 2026 (pp. 1–3 read) | Carnegie Mellon University, Corespeed Inc., Georgia Tech, independent researchers | A suppression-rewarded proposer invented a guardrail for a rule violation that provably never occurred in 15/60 runs when the input carried a harmless rule-like pattern, against 0/60 on featureless input, across five proposer models. Three conditions must co-occur: a rule-shaped pattern, an open-ended rule set, and an instruction that presupposes failures. Under add-only acceptance the phantom is absorbing; warrant-aware acceptance excludes it. Instrument: the Counterfactual Fabrication Lab, deterministic, with a byte-exact oracle. | The failure mode okl's evidence rule exists to prevent: no stamp without a run, `found_by` on every seed record (a corpus convention the CLI does not yet enforce; see the open work below), and "reproduced" in the evals is a blind cross-model judge's verdict against a stated signal, with the receipt committed. The Claude Code Stop hook's question ("did it surface a lesson worth keeping?") presupposes a lesson, which is their third condition. Their lab is the control condition for any auto-curation experiment. |
| **DreamBench-SWE**: A Multi-Session Memory-Hygiene Benchmark for Software Agents. [arXiv 2608.20664](https://arxiv.org/abs/2608.20664), 21 Aug 2026 (pp. 1–3 read) | Sarthak Singh, independent researcher | Later tasks depend on non-inferable evidence from earlier sessions, graded by hidden executable oracles. The primary contrast between a typed-plus-raw memory probe and verbatim event memory was null (95/180 against 89/180, p=.518). In the successor audit: no memory 21/180, verbatim event memory 82/180, the reference probe 83/180, a hosted Mem0 literal-storage configuration 97/180. In the original v2 fold, the aggregate executable hygiene diagnostics were StaleUseRate 0.200, RepeatedErrorRate 0.571, OverscopeRate 0.167 and IrrelevantImportRate 0.474. | Staleness is measured here as stale *use* by the agent. DreamBench-SWE does not report whether a memory system *detects* that a stored lesson has gone stale before it briefs; papers outside this reading do (#264). okl's drift is not yet such a detector, only a prompt to re-check: REPORT §4ae measured its precision on this repository's history, and §4af its recall, by breaking lessons on purpose. It caught 14 of 36 breaks, under the 0.5 a re-run must reach before these docs call it detection. The re-run, §4ah, reports counts only, since its judge gave no verdict on too many patches for a rate: drift caught 16 of 24 breaks of the nine lessons whose check runs from the commit. The paper's own habit of narrowing its claims is the standard this documentation is written to. |
| **Memory Transfer Learning**: How Memories are Transferred Across Domains in Coding Agents. [arXiv 2604.14004](https://arxiv.org/abs/2604.14004), 15 Apr 2026 (pp. 1–3 read) | KAIST, New York University, DeepAuto.ai | A unified memory pool across heterogeneous coding domains improved average scores on 6 benchmarks by 3.7%. The gain comes from meta-knowledge such as validation routines, not task-specific code. Abstraction dictates transferability: Insight-format memories transferred best; raw Trajectories were the weakest format, negative on two of the six benchmarks, which the abstract states as often inducing negative transfer. Transfer scales with pool size and works across models. | A design implication rather than a test of okl: the paper did not evaluate `org` scope, `applies_to` or the Gate type. It argues for recording abstract rules and validation routines, which is what those three exist for, and against recording raw traces as lessons without abstracting them first. |
| **ReasoningBank**: Scaling Agent Self-Evolving with Reasoning Memory. [arXiv 2509.25140](https://arxiv.org/abs/2509.25140), v2 16 Mar 2026 (pp. 1–3 read) | University of Illinois Urbana-Champaign, Google Cloud AI Research, Yale University | Distils reasoning strategies from successful and failed experiences, judged by the agent itself without ground-truth labels. Its headline maxima, up to 20% relative improvement and up to 16% fewer interaction steps, come from its Table 1 (the WebArena experiment); it also evaluates Mind2Web and SWE-Bench-Verified. Code: google-research/reasoning-bank. | The unverified end of the line: admission by self-judgment. Its released code is the baseline for a verified-against-unverified comparison. |
| **ACE**: Agentic Context Engineering: Evolving Contexts for Self-Improving Language Models. [arXiv 2510.04618](https://arxiv.org/abs/2510.04618), v3 29 Mar 2026, ICLR 2026 (pp. 1–2 read) | Stanford University, SambaNova Systems, UC Berkeley | Contexts as evolving playbooks updated by generation, reflection and curation. +10.6% on agents (AppWorld) and +8.6% on the finance benchmark, without labeled supervision, using execution feedback. Finds that concise summaries lose domain detail ("brevity bias") and that iterative rewriting erodes contexts ("context collapse"). Code: ace-agent/ace. | The playbook shape okl shares, with admission by reflection rather than by a check that ran. Its brevity-bias finding is a reason to measure the 12-record briefing limit rather than assume it. |

## What the literature leaves open

Of the seven papers reviewed here, none describes a system that admits a lesson only when one
named check per lesson ran red on the old state and green on the new one in the real
repository, okl included: its verify step proves a lesson after admission, which the third
piece of work below would change. None of the benchmarks they use reports a memory system's
precision and recall at detecting that a stored lesson has gone stale. Both are measurable,
with an instrument each still lacks: admission needs an arm on the existing harness
([evals/ab_harness.py](../evals/ab_harness.py)) that admits a proposed lesson only when its
check passes (#253), and stale detection needs a controlled set with stale ground truth and
a receipt that records the detector's decisions, which the rules in
[evals/REPORT.md](../evals/REPORT.md) do not yet define (#264). Both claims stop at these seven papers: an
independent verification on 2026-10-22 named others, outside this reading, that measure stale
detection and that gate admission at the metric or rule-set level, and #264 tracks reading
them and narrowing this page to what survives, the per-lesson, real-repository form of each.
The seven came from two web searches on 2026-10-20 for memory in coding agents and from those
papers' own related-work sections; this is a reading, not a systematic review, so a claim
about the whole field needs a search this page does not document.

Three pieces of work follow directly from the rows above and are tracked as issues:

- **Fabrication under the Stop hook** (#251). Phantom Guardrails' third condition is an instruction
  that presupposes failures. The Claude Code Stop hook asks whether the session surfaced a lesson worth
  keeping; it already accepts "nothing durable" and lists the session's failed commands as
  candidates. Measure how often a session with nothing to learn records a lesson anyway, then
  lead with the evidence question: which check went red and then green, which correction was
  made.
- **Stale-use and over-scope as okl metrics** (#252). DreamBench-SWE's diagnostics have direct
  equivalents: a lesson briefed while its drift was red, and an `org` lesson whose text names
  one repository's paths.
- **Verified against unverified curation** (#253). Run the released ReasoningBank code on the
  harness beside an okl arm that admits a proposed lesson only when its check passes, with
  the Counterfactual Fabrication Lab's featureless pool as the control.

## Several tasks in one prompt: three results (read 2026-11-29)

The seven above are about memory and rule enforcement. These three bear on a result of okl's own. A
lesson that passed its task's grader 0.6 of the time when it stood alone passed 0.12 to 0.2 of the
time in a list of ten ([evals/REPORT.md](../evals/REPORT.md) §4ax). In §4ay the figures were 0.72
alone, 0.08 in the list, and 0.72 again when the same ten were asked about one at a time, each in a
fresh session. Both are pilots on five tasks, on Sonnet. The three papers came from a post about the
first one, which the maintainer passed on, and from that paper's own reference list, so this is a
reading and not a search.

| Paper | Who | What it shows | Where okl stands |
| --- | --- | --- | --- |
| **On the Fragility of Tasks under Composition**: Implicit Budgeting in Language Models. [arXiv 2610.27190](https://arxiv.org/abs/2610.27190), v1 19 Oct 2026 (pp. 1–11 and Appendix A.1.4 read) | TU Munich, MIT CSAIL | Eight reasoning models, seven open-weight and Claude Opus 5 at medium effort. Each was given only tasks it had solved alone three times out of three, 3, 6, 10 or 20 to a prompt, every answer graded on its own. Accuracy fell on six of the eight datasets; the two whose tasks need little reasoning showed no loss. The thinking spent on each task shrank by about the same share whatever the task, roughly k to the power m with a median m of −0.54, so the tasks that need long reasoning alone are the ones that failed. Which tasks fail is stable within a model (correlation 0.81 across prompt sizes) and mostly different between models (0.24). On those solved tasks Claude Opus 5 lost about 7 percentage points at ten to a prompt on GPQA-Diamond; thinking per task was measured on the open-weight models only. Giving each task a group size by its measured fragility, small for the fragile ones, saved 43% of output tokens on average at no loss in accuracy, a figure that leaves out AIME, where nearly every task stayed alone. On the whole of GPQA-Diamond, Opus 5 saved 24% at 0.4 points lost, against 0.9 points lost in random groups of six. In most models the tasks at the end of a prompt got less thinking and lost more. Its stated limit: independent tasks drawn from one dataset. Code: chenpanli/fragility. | The same direction as §4ax and §4ay, and as the review after writing, which gives each lesson a fresh call; the paper's own advice for agents is to hand reasoning-heavy steps to subagents that start from a fresh context. It does not explain the size of okl's result: a frontier model here lost about 7 percentage points at ten to a prompt, and okl's list lost 64 on Sonnet, with ten lessons set against one change and nine of them not applying, a case the paper does not test. It is a reason to say which model a review figure was measured on: okl's are Sonnet's, and `ci/lesson-review.sh` runs whatever model `REVIEW_CMD` names. |
| **Large Language Models Can Follow Instructions, But Not Many at Once**: Phase Transitions in Compositional Constraint Satisfaction. [arXiv 2608.12426](https://arxiv.org/abs/2608.12426), v1 12 Aug 2026 (pp. 1–3, 5 and 8–9 read) | Mariya I. Vasileva | 15 models, 36 kinds of constraint, each scored by a deterministic verifier with no model as judge, at 1 to 12 constraints at once. The average pass rate of a constraint decays as 72.0% × 0.922 to the power k−1; meeting all of them at once falls under 50% at seven constraints for the strongest model and at three or fewer for 12 of the 15. Failures are nearly independent of each other (mean φ of +0.067), from which the paper concludes that no choice or arrangement of constraints can help; the order was shuffled, and a constraint's place barely moved its pass rate (mean ρ of 0.029 in size). Kinds differ: yes-or-no decisions were immune, and constraints that must be tracked through the whole output degraded fastest. On three models each, planning before writing moved nothing, and a self-correction pass and the best of five tries each bought one to two constraints. | A reason the briefing stays short, and, as okl reads it, a limit on what reordering a list can do. It is also a reason for the order okl works in: a rule a check enforces has left the list, and the paper's one lever is each rule's own pass rate (rung 2 of [VERIFICATION.md](VERIFICATION.md), and the `proof:` line of `okl metric`). Its tasks are writing to format constraints, not code. |
| **When Instructions Multiply**: Measuring and Estimating LLM Capabilities of Multiple Instructions Following. [arXiv 2509.21051](https://arxiv.org/abs/2509.21051), v1 25 Sep 2025; the first paper's reference list gives it as Findings of EMNLP 2025 (pp. 1, 5–7 and 16 read) | The University of Tokyo, Kyoto University, University of the Ryukyus | Ten models, up to ten instructions on text and up to six style rules on code. Following all of them at once falls as instructions are added, while the code keeps passing its tests. On text the share of single instructions followed stayed nearly level (Claude 3.5 Sonnet 0.95 at one, 0.93 at ten); the clear loss on a single rule is on code, where a line-length rule that Gemini 1.5 Pro met 99% of the time and Claude 3.5 97% alone was met 20% and 2% of the time among six. Each reasoning model beat its non-reasoning counterpart, and o3-mini did best at high reasoning effort: following all ten at once 0.53 at low effort, 0.64 at medium and 0.78 at high, against 0.97, 0.98 and 1.00 at one instruction. | Already cited for the briefing's limit in [the capture research](research/2026-11-10-capture-format.md). What it adds here: reasoning effort bought most where many items share a prompt, which in okl's review is the pick. okl then tried the pick at high effort, in a pilot on its own tasks, and it found the right lesson no more often than at medium (REPORT §4bn). |

**Where the three agree, and where they stop.** All three find that meeting several demands in one
prompt gets harder as demands are added, even when each is easy alone. On what happens to a single
item they are less uniform: the first and second measure a loss per item, and the third finds it
plainly on code and barely on text. On arrangement they differ. The second concludes that no choice
or order of items helps, and found planning first moved nothing. The first found one arrangement
that does help, which is grouping by measured fragility, and found that items late in a prompt lose
more. Sharing a prompt does not always cost: the first paper found no loss on two datasets whose
tasks need little reasoning, and cites earlier work that reports gains from batching in some
settings. None of the three tests okl's case, a list of advice read against a code change where most
of the list does not apply.

Two experiments follow, tracked as issues. The first has had a pilot; the second is not run:

- **A pick made in pages** (#529). The review's first step is the one place okl still hands a
  model every lesson in scope in one call, and it is where the review loses most (§4bk). A pilot
  on 43 tasks (REPORT §4bn) cut the list into four pages and picked from each. Its reading is
  inconclusive: the pages found the right lesson a little more often, a gain the run cannot tell
  from noise, at six times the cost. High reasoning effort for the pick, tested beside it, did not
  help. The pick stays one call until a larger set of tasks can say more.
- **Lessons that hold up in company sharing a check** (#530). One fresh call per lesson is
  what works and what costs. Grouping lessons by how well each was measured to survive it is the
  first paper's method; okl has no such measurement of its own lessons yet.
