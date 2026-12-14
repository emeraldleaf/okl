# Repeat lesson reviews: what a later review caught (#605, measuring pass)

No model was called. `measure.py` reads three records already kept and joins them; `counts.json` is its
output from 2026-12-13 (lesson ids and commit ids only: no lesson text, no checker findings).

Question (#605): on a change reviewed against its lessons more than once on the same diff, how many lessons
did a later review report broken that an earlier review had checked and found held?

## Sources

| Source | What it keeps | Span here |
|---|---|---|
| Push review, `.git/okl-lesson-review/runs.jsonl` | each lesson's verdict, branch, base, head | 40 runs, 2026-12-07 to 12-13 (the file starts at 12-07) |
| CI review, the `lesson-review-comment` PR comment | each lesson's verdict; no commit | 130 reviews on 56 PRs, from each comment's edit history |
| In-session review, `review_log` in the store | which lessons each sub-agent checked; no verdict, no commit | 13 logged reviews, 5 naming their lessons |

The CI job replaces its one comment per PR, so earlier reviews come from the comment's edit history. Each
version is pinned to a head commit by the CI run whose comment job was running when it was written: all 130
pinned to exactly one run. Each version's parsed rows match the counts its own summary line states (0
mismatches), and the script reports any that do not.

Same diff means the same head commit. The push review diffs the head against its fork point from main. CI diffs
GitHub's merge of that head into main, which carries the same changes.

## Counts

**Same diff.** Every one of the 40 push reviews has a CI review of the same head. No other repeat on one head
exists: the push review skips a change it already reviewed, and CI reviews each head once.

- The two shared few lessons: 26 of the 40 pairs shared none. Across all 40, the push review checked 558
  lessons and CI 538, and 25 were checked by both. CI reads only okl's seed packs (178 lessons in scope in
  every report that states it), and the push review reads the whole local store (366 to 377 over these
  runs), so the two mostly pick different lessons.
- Of those 25: **held earlier, broken later: 0.** Broken earlier, held later: 2 (#603 at e2e5961, push
  then CI). Held earlier, no bearing later: 3.

**Not the same diff, for context.** Reviews of the same branch at a later head: 179 pairs with a lesson in
common, 1,125 shared lesson checks. Of those, 19 were held earlier and broken later (11 distinct branch and
lesson pairs, 12 of the 17 review pairs CI then CI). New code between the heads can explain any of them, so
they are not a count of what a repeat on the same diff catches.

**In-session log.** It joins to the others by branch only. Its row has no commit and no verdict; the branch
comes from the session transcript's `gitBranch` at the review's tool call (5 of 5 rows that name lessons).
Its diff was the working tree when it ran, which no commit records. So it cannot give the held-then-broken
count. The loosest join: of the 90 lessons those 5 reviews checked, later push or CI reviews on the same branch
reported 1 broken (`paid-call-cost-and-answer-kept`, review-evidence-129) and 52 held, with the session's own
verdict unknown.

## Limits

- One clone's push records, six days long, and one repository.
- 25 shared lesson checks is a small base: 0 of 25 does not show the rate is zero.
- The CI lessons are seed lessons only, so the overlap says nothing about the store's own lessons.
- Verdicts are the checkers' own, not confirmed breaks.

## Re-run

```bash
python3 evals/results/review-repeats-20261213/measure.py > counts.json   # from the main checkout; needs gh
```
