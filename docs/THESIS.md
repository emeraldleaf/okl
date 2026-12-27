# Thesis

What okl claims to do, how much of it holds today, measured, and how the claim has changed.
The [README](../README.md) carries the claim's first line. This page carries the rest, and okl
keeps it current like anything else a team maintains (#317): it changes when the claim changes,
when a receipt behind the baseline is replaced, or when a pre-registered measurement of the claim
lands. `tests/test_docs.py` holds the README's headline to the claim below.

## The claim

**Keeps your coding agent true to your rules, specs and docs. Keeps them true to the code. Keeps learning as you build.**

Before each task, okl briefs the agent with what applies. When something you maintain falls out of
step with what it describes, okl notices and has the agent bring it back, telling you or asking
first. After the agent writes, okl has it check its change against the lessons the change is most
likely to break. Each session's lessons are recorded, so the next starts from more. Every claim is
backed by a check you choose, or marked unchecked.

Three rules hold throughout:
- **okl calls no generative model unasked.** It notices mechanically, and the agent in the session
  does the work. By default it runs no model at all, and the briefing, the Stop hook (Claude Code)
  and the gate never run a generative one; three local models, off until you turn them on, can help
  choose what the briefing shows. The review after writing runs in the session's own agent; before a
  push (`okl init --review-before-push`) and in the scaffold's optional CI review step it runs a
  generative model only if you name one, and `okl review`, which checks the lessons nothing
  re-checks, runs one only when you run it (§4ai).
- **Nothing is written to the store without you knowing.**
- **Your lessons stay where you keep them.** The store is a file in your checkout unless you point
  okl at another, and okl sends a lesson elsewhere only where you tell it to: to a store or service
  you name, or to the model you named for a review.

## What holds today, and what is still direction

| the claim says | today | evidence |
|---|---|---|
| it briefs the agent with what applies | built for lessons whose subject the task names; not for a lesson that applies to what the code does, which only a channel that reads the code can reach ([EVALUATION](EVALUATION.md)) | 42% → 7% defects reproduced on eight bait tasks, pooled over seven A/B runs ([REPORT](../evals/REPORT.md) §5 finding 7); on real work, reach was measured (§4al), but its judge failed a person's audit by one sampled label (§4bh), so no reach figure is quoted here; 0 of 2 lessons that applied by what the code did reached the agent through any arm that ran (47 of 48 text and arm pairs ran), ranked 54th to 299th of 364 (§4ak). Reaching the agent is not acting on it: in pilots on real past bugs, a lesson in a list of ten changed the code far less often than the same lesson given alone (§4ax, §4ay) |
| it has the agent check its change against the lessons | built: at the end of a session the agent checks every lesson its change could break, with no set number (ten until REPORT §4bt), each in a fresh sub-agent where the agent has them (Claude Code), and the same review runs before a push and on a pull request where you turn it on; on a pull request it reads only okl's bundled packs, not the lessons the repo recorded, unless CI is pointed at a copy of the store (#504) | with the review, 0.267 of sessions redoing past changes passed their graders, against 0.023 without, over 86 sessions an arm: it helps, under the bar it was registered to clear (`review-graded-20261116-0321.json`, §4bj); picking every lesson the change could break held the one it broke 0.767 of the time against 0.721 for ten, a gain that read inconclusive, and the pick and its check together caught the broken lesson 0.465 of the time against 0.442, inconclusive too, both single-prompt estimates (`uncapped-pick-20261210-0937.json`, §4bt) |
| it notices when something you maintain falls out of step | built for lessons that govern files and carry a check, including docs a lesson names (this README is one); not yet for docs, diagrams, specs, reports or results in general (#317, #314): a pilot of four page-linking rules found none good enough to build, one of them inconclusive (§4cc) | 16 of the 155 lessons recorded here were watched at the 2026-10-31 census below, 12 after #318 moved four whose check CI runs (§4ah); of 52 patches written to break those lessons, a judge confirmed 36 as breaks, and drift caught 14 of them (§4af); after #318, it caught 16 of 24 on the nine whose check runs from the commit, counts only (§4ah). A flag asks for a re-check; whether the check then sees the break depends on what it tests. Lessons' own checks caught none of the later breaks of their lessons, counted against a model's answer key that a second model disputed and no person has checked (§4bd, §4bh). On fresh breaks, checks that sweep their rule caught just under half and older checks about a quarter, not under one, so both registered predictions (at least half, under a quarter) failed narrowly; counting the breaks the judge left without a verdict as missed, the better reading by §4bh, the older checks fall under a quarter and the second holds. Nine lessons a group are too few to settle the gap (§4bf). The judge behind these breaks was checked by a second model, not by a person (§4bh) |
| it has the agent bring it back, telling you or asking first | partly: a drifted lesson blocks the push or fails CI, and the briefing marks it STALE; telling or asking for other artifacts is #317 | §4ae, §4af |
| each session's lessons are recorded | partly: in Claude Code, the Stop hook asks what was learned once per session id while its marker in the temp folder stands, so a long-running session can go a day of work unasked (#391) | this repository's own working session was last asked on 2026-11-07 and not again before `missed-evidence-20261108-0344.json` was made on 2026-11-08 |
| every claim is backed by a check, or marked unchecked | built: a briefed lesson no observed check backs, and drift has no verdict on, is marked UNCHECKED (#222); 102 of 233 lessons have a check at the 2026-12-05 census | census and briefing marks below |

## Baseline (2026-10-31)

Each figure names its receipt in `evals/results/`.

| measure | value | receipt |
|---|---|---|
| lessons recorded in this repo: watched by drift / checked only by CI / no check | 16 / 55 / 84 of 155; all 55 CI-left checks pass at f645d81 | `lesson-census-20261031-1409.json` |
| the same on 2026-11-02, at §4ai's run | 12 / 60 / 96 of 168; this census ran no checks | `lesson-census-20261102-2119.json` |
| the same on 2026-12-05 | 13 / 89 / 131 of 233; this census ran no checks | `lesson-census-20261205-0325.json` |
| drift's red that was a committed break | 4 of 1,865 events (0.21%) | `drift-replay-20261101-0143.json` (§4ae) |
| judge-confirmed breaks of watched lessons (of 52 patches written to break them) that drift caught | 14 of 36 (38.9%, 95% interval 24.8–55.1%); of the 22 misses, 14 changed a file the lesson does not watch, and 8 passed a check too narrow to see them | `drift-mutate-20261031-1522.json` (§4af) |
| the same after #318, on the nine watched lessons whose check runs from the commit (of 36 patches written to break them) | 16 of 24, counts only: the judge gave no verdict on 11 of the 54 patches, over the 20% that allows a rate; §4af caught 8 of 22 on the same nine | `drift-mutate-20261101-1935.json` (§4ah) |
| lessons with no check judged stale | 2 of 65 that make a claim about this repo, both confirmed and corrected; the judge let wrong details pass, so this is a count, not a rate | `stale-lessons-20261031-1527.json` (§4ag) |
| lessons with no check questioned, on a scale that names a wrong detail and an outlived workaround (2026-11-02) | 9 of 80 that make a claim about this repo: 7 with a wrong detail (8.8%, 95% interval 4.3–17.0%), 1 outlived, 1 stale; all 9 confirmed and corrected. The judge caught 8 of 10 planted wrong details and wrongly flagged 1 of 10 known-current lessons, both exactly at the registered bars | `stale-review-20261102-2133.json` (§4ai) |
| briefed lessons marked UNCHECKED, on 13 briefed prompts (eval tasks and probe prompts) | 121 of the 172 the mark could reach (all 172 briefed could); the marks add 3,466 characters to 68,673 (5.0%) | `briefing-marks-size-20261101-1110.txt` (#222) |


## History

- **2026-12-26.** The row on noticing what falls out of step gained the pilot of four rules that
  link a code change to the pages it makes due (§4cc, #317). None was good enough to build, and one
  of them was inconclusive. The claim is unchanged: for docs in general it is still direction.
- **2026-12-18.** §4bl, the run the entry below names, was read again on whole changes
  (`lesson-finding-20261219-0050.json`, #572). The page quotes §4bt, so no figure here changed.
- **2026-12-15.** What the review catches is now quoted from a run that read each change whole
  (§4bt). The figure here before, one check catching 0.333 of the lessons a change broke
  (`lesson-finding-20261117-0441.json`, §4bl), came from changes cut short and from a pick of ten,
  so the two do not compare and the rise is not a gain in okl (#572).
- **2026-12-05.** The page caught up with okl, at the maintainer's direction. The review after
  writing joined the claim and the table: it is the step measured to make code follow the lessons
  (§4bj), and the page had not named it. The first rule now says where a model may run, since the
  review before a push runs one when you turn it on and name it. A third rule states that your
  lessons stay where you keep them: CI may read a copy you send it (#504), and the local store
  stays the source of truth.
- **2026-11-14.** Three read-only reviews (#446) checked the claims against the evidence and found
  the docs promising more than the results: "each proven by a check", "goes stale loudly",
  "briefed haiku beat unbriefed sonnet", transfer to other repositories. The README, the guide and
  the evaluation standard now say what was measured (#452), and the posts that said a check makes a
  rule hold were corrected. The table above gained the list result (§4ax, §4ay) and what checks
  catch (§4bd, §4bf). The audit a day later (§4bh) failed the judge of reach on real work by one
  label, so that figure (§4al) stays out of the table, and found the answer key behind §4bd
  unvalidated. The claim itself is unchanged: it is the aim, and the table says how much of it holds.
- **2026-11-02.** The first rule above changed, at the maintainer's direction: okl had run no
  generative model of its own, and now runs one when the person asks, so that `okl review` could
  ship as §4ai measured it. The briefing, the hooks and the gate still run none; the review runs
  one only when the person runs it, asks first, and writes nothing.
- **2026-11-01.** The unchecked mark landed (#316, #222): a briefed lesson that no observed check
  backs is marked UNCHECKED, 121 of 172 on the measured prompts.
- **2026-11-01.** The claim became three sentences. "Keeps learning as you build" joined the two
  directions of drift, because learning is as much the point as keeping things true, at the
  maintainer's direction. The README names drift in the line beneath it.
- **2026-10-31.** The headline was "Verified memory for coding agents, and the loop that keeps
  it true." It changed to the claim above. The scope widened from lessons to everything a team
  maintains, and this page and its baseline were added (#317).
  - **Why:** the census found that drift watched 16 of the 155 lessons, and that the briefing
    marked none of the rest. The drift that mattered, in stale lessons and in docs whose prose had
    fallen behind the code, sat outside what okl watched.

## Still to align

Nothing in okl's own files. Since 0.10.0, PyPI's description, the plugin's and `okl --help` carry
the claim word for word, and the MCP Registry's carries it shortened to fit its 100-character
limit: "Keeps your agent true to your rules. Keeps them true to the code. Keeps learning as you
build." The overview and anatomy sheets in `docs/overview/` and the okl page on emeraldleaf.dev
carry it too.
