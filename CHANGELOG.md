# Changelog

## Unreleased

- **Five lessons from a hunt for lost messages in the .NET platform.** Three are about Wolverine (`dotnet-defects`,
  `dotnet-canon`): a handler class whose name doesn't end exactly in `Handler` or `Consumer` is skipped and its messages
  are dropped; a message a handler leaves for its own service waits in memory unless local queues are durable; and
  nothing is retried until you write a rule. Two hold in any stack (`dotnet-canon`): to prove that waiting work survives
  a crash, look for its record while it waits, because afterwards it is there either way; and try the upgrade of a
  library that changes its own tables on a database the old version made. In a store that already holds these packs,
  `okl seed dotnet-defects` and `okl seed dotnet-canon` add them.
- **Three .NET lessons said the wrong thing.** The one on status guards (`dotnet-review-surfaces`) told a handler to return
  for every unexpected status, which loses an event that comes too early. The one on Wolverine's retries recommended
  `RetryWithCooldown` everywhere, but that also repeats handlers that run inside an HTTP request. And the retired
  `send-notification` queue's lesson pointed to a hand-over that loses messages. `okl seed dotnet-canon` and
  `okl seed dotnet-review-surfaces` bring the corrected text into a store that already holds the packs.
- **Six lessons from a check of the .NET platform's diagrams and access rules.** Four are defects
  (`dotnet-defects`): Keycloak nests its roles, so a dotted `RoleClaimType` matches nothing; comparing the caller's id with
  the id in the request is not a permission check; on PostgreSQL, EF Core's migration lock ends after each migration, so
  replicas that migrate at startup can crash; and the exception handler logs outside the correlation scope. Two are about
  method (`dotnet-canon`): run a runbook's query once against a real database, and read a generated pipeline's order from
  the generated code. In a store that already holds these packs, `okl seed dotnet-defects` and `okl seed dotnet-canon`
  add them.
- **Four lessons from IDs that never reached the .NET platform's message handlers** (`dotnet-canon`). Wolverine's `AddMiddleware`
  sees only incoming messages, so headers for outgoing ones need `PropagateIncomingHeadersToOutgoing`; IDs of people stay out of
  Activity baggage, because .NET sends it to every host you call and any caller can fill it; and the first Wolverine app in a
  process decides where later ones look for handlers, so a small test app can break the tests of the real one. The fourth holds in
  any stack: test a value that is passed along where it arrives. In a store that already holds the pack,
  `okl seed dotnet-canon` adds them.
- **Two more .NET lessons said the wrong thing** (`dotnet-decisions`). The one on Wolverine's pipeline had validation first and the
  transaction last; the generated code opens the transaction, then the logging scope, then validates. The one on passing IDs along
  recommended Activity baggage and a middleware for outgoing messages, the design in which no message carried an ID.
  `okl seed dotnet-decisions` brings the corrected text into a store that already holds the pack.

## 0.26.0

- **A lesson past its `--ttl-days` is stale at the gate too, not only in the briefing (#231).** `okl drift` reports it, the
  pre-push hook and CI's gate, where you have them, fail on it, and `okl reverify` re-runs its check, which resets the clock. The limit is for a
  rule that rests on something outside the repo, such as a vendor's API, where no file here changes, so it counts whether
  or not the lesson governs files. **If a lesson of yours is already past its limit, `okl drift` turns red when you
  upgrade:** run `okl reverify`, or clear the limit with `okl update <id> --ttl-days ""` (over a shared service, upgrade the
  service first: an older one refuses to clear it). CI reads the committed `okl-drift.json`, which holds no limits until it is
  next written: run `okl export --drift` and commit it if any lesson has one,
  and `okl init --ci` where CI pins okl, since an older okl there ignores limits. The file gains
  `ttl_days` only for lessons that have one. The briefing marks such a lesson STALE once, with the limit and the date,
  and `okl show` says it for a lesson that was never verified. `okl recap` counts one past its limit as stale, and as
  still open until its check runs again. A snapshot left with no rule in it fails CI's gate, and okl now says so when it
  writes one, and that the file should go.
- **Retiring a lesson tells you what was built on it (#230).** `okl retire`, and `okl_retire` over MCP, name the live
  lessons that `ENCODE` the one being retired. The briefing and `okl show` mark each of them, saying whether that lesson
  was wrong, obsolete or replaced, and by which one. The mark goes when you retire the lesson, link it to the replacement,
  or remove the link with the new `okl link <id> ENCODES <id> --remove`. `okl seed` leaves a link removed that way
  removed. `--remove` takes the link out of your store only: a copy filled by `okl push` keeps it. It refuses the link
  that says what replaced a retired lesson. If a repo reads a deployed service, upgrade it too: the marks are in its answers.
- **`okl link` refuses an `ENCODES` link to an id this store does not hold.** It printed a tick, and a mistyped id then
  never gave the notice above. Other relations still accept what is not a lesson, such as a repo's name. A service's
  `POST /link` now refuses a field it does not know, where it dropped a misspelled one.
- **A lesson whose seed pack was renamed keeps the links you made to it.** `okl seed` moved the lesson to its new id and
  left your links, a gate that catches it for one, on the retired id. `okl metric` then counted the defect twice, once
  without its gate; it now counts it once. In a store whose
  pack was renamed earlier, the next `okl seed --refresh` moves the links.
- **`okl update --files`, run again after a service's answer was lost, refreshes `okl-drift.json`.** The first try had
  changed the store, so the second found nothing to do and left the file naming the old files.
- **In a repo that commits its `.okl/config.json`, okl in a git worktree uses the main checkout's store (#649).** Git
  writes a copy of that file into every worktree, and okl opened a new, empty store beside it: the agent was briefed
  nothing there, `okl reverify` had no lesson to check, and what was recorded was lost with the worktree. It now works
  as in a worktree with no config: the config and store are the main checkout's, and the code the worktree's. `okl init`
  there refuses and names the checkout. A config git does not track stays the worktree's own; where git cannot say
  whether it tracks one, okl refuses rather than guess. Lessons already in such a
  store are left where they are; okl says so, and `okl doctor` names them and how to read them.
  Where a repo has its own copy of `ci/lesson-review.sh`, `okl init` says when it is too old to leave its report where okl
  now looks: `okl scaffold --force` replaces it.
- **okl refuses, and names the folder, when it cannot open this repo's `.okl` (#645).** On Python 3.11 to 3.13 every
  command ended in a traceback, and on 3.14 okl went on to an outer repo's store, if there was one. Claude Code's prompt hook
  let a prompt through with no briefing where there was none. Each command now exits 2 and the hook blocks the prompt;
  the pre-push hook says the lessons were not reviewed, and lets the push go. A
  `config.json` okl may not read, in a folder it can open, is refused the same way; that was a traceback on every Python. A
  closed `.okl` above the repo is another project's, and is passed over. `okl init` updates the hooks.
- **A git worktree inside another folder set up for okl uses its own repo's store (#651).** With `dev/.okl`, `dev/main` and
  its worktree `dev/wt`, okl in `dev/wt` used `dev`'s config: the agent was briefed with another project's lessons, and
  what it recorded went there. It now uses `dev/main`'s, and `okl init` updates the hooks to match. A checkout that was
  never set up still leaves its worktrees to the folder above. **If you relied on the outer folder's store in such a
  worktree, its lessons are still there:** run okl in that folder to read them.
- **okl asks git about this repo, whatever `GIT_DIR` says (#651).** Started from another repo's git hook,
  `okl export --drift` compared this repo's lessons with that repo's snapshot and refused, `okl verify` stamped that
  repo's commit, and `okl check --change` listed that repo's files as changed here. A lesson's check that asks git, such as
  `git ls-files`, could pass on that repo's files and be stamped verified. Every okl command now asks about the repo it runs
  in, and so do the checks and `gh` calls it runs, and Claude Code's prompt and Stop hooks. `GIT_DIR` still counts where the
  folder has no `.git` at or above it, and a check that sets it itself keeps it.
- **The edit hook says so when it cannot read `.okl/config.json`.** It took that for no check approved, and an edit went by
  with nothing said (Claude Code). `okl init` updates it.
- **okl's Claude Code hooks read this repo's config when a git hook of another repo started them.** They inherited that hook's
  `GIT_DIR`, and in a worktree, or a repo okl was never set up in, could take the other repo's config for this one's.

## 0.25.0

- **A lesson about a file okl cannot look at no longer blocks a prompt (#643).** On Python 3.11 to 3.13, `okl check`
  ended with a traceback when a never-verified lesson governed an uncommitted file in a folder this user cannot open, or
  a path too long for the system. The lesson is now briefed, marked UNCHECKED.
- **Failed tries, a slow service and a slow git no longer add up past the prompt hook's 30 seconds (part of #635).**
  Each had a limit of its own, and together they could take 40 seconds, after which Claude Code lets the prompt through
  unbriefed. The hook now tells okl how long its failed tries took, and git gets that much less time to date the briefed
  lessons' files; a lesson it could not date is marked NOT CHECKED, as before. `okl init` updates the hook; where you
  have edited it, `okl init` keeps your copy and says that `okl init --force` replaces it.
- **A damaged model file says which folder to delete, for all three local models.** `okl warm serve` ended with a
  traceback on a cut tokenizer, and on any other cut file with a line naming neither the model nor what to do; it now
  exits 2 with both. The hybrid model's message named no folder, and reported a cut `config.json` as "not cached", whose
  advice, `okl embed`, keeps the damaged file. A model folder this user cannot open is named too.
- **okl tells you when the hybrid search was asked for and did not run, and why.** Only the JSON said it.
- **A briefing on a shared database says how many lessons the warm model's index lacks.** No briefing embeds them there,
  and only `okl doctor` said so.
- **A shared service that answers a little at a time no longer lets a prompt through unbriefed (part of #635).** The
  timeout started again at each read, so `okl check` could wait past the prompt hook's 30 seconds. A
  briefing now waits 10 seconds in all, over every request it makes, then fails closed as for any outage; if the
  check was answered and only the standing lessons were not, it briefs what came and says so. Other commands keep the
  timeout per read.
- **The local models share one limit a briefing, and it is a setting: `model_wait` in `.okl/config.json`, or
  `OKL_MODEL_WAIT`, 10 seconds by default.** Two of them had none, and their time grew with the store or the prompt:
  the hybrid index's embedding of new records, and `--rerank`, which runs for each piece of a long prompt. Past it
  no new work starts, and okl tells you how many records or pieces were left (the text your agent reads does not). `okl doctor` exits 1 when a briefing's
  waits no longer fit the timeout set on the prompt hook. A shared service allows 3 seconds, under the 5 its client waits.
- **A client that never finishes its request no longer keeps other prompts from the warm model.** The server read one
  connection at a time, so one that stopped part way held it for 30 seconds.
- **A hybrid briefing looks for new records once, not once for each piece of a long prompt,** and `/check` on a
  SQLite copy that `okl push` keeps no longer writes vectors into it. Where a briefing may not embed them, a copy or a
  shared database, okl tells you how many its index lacks.
- **A prompt no longer waits on, or is blocked by, a warm model that answers badly (part of #635).** Its timeout
  was applied to each read, so a reply sent a byte at a time held a prompt well past it; it now covers the whole
  exchange. A reply okl cannot read ended `okl check` with an error, which blocks the prompt; the briefing now goes
  by the words and says why.
- **The briefing log waits half a second for a locked store, not five.** With another process holding the store
  locked, `okl check` took 5.3 s on a one-lesson store and now takes 0.7 s. The row is lost either way, as before.
- **The prompt hook is registered with a timeout of its own, 30 seconds.** That is Claude Code's default for the
  event, which okl's waits already counted on without saying so. `okl init` adds it to an existing registration,
  and keeps one you set. A test holds the sum of a local briefing's own waits under it.
- **A damaged reranker file no longer blocks a prompt.** With `--rerank` on, damaged weights or a tokenizer cut
  short ended `okl check` with a traceback. The first stage's order now stands, and the person is told, as
  for any reranker that was asked for and did not run. The message says to run `okl embed`, which fetches a missing
  file, and names the folder to delete when a damaged one stays; `okl embed` now exits 2 on that.
- **A briefing keeps the warm model's index current, and a hybrid search keeps its own.** Nothing re-embedded a
  lesson after `okl warm index` or `okl embed` ran, so a lesson recorded later could not be found by meaning, and
  nothing said so: on 2026-12-22 okl's own store held every lesson recorded since 2026-11-08 outside both indexes.
  Now each briefing on a local store that uses the warm model embeds the lessons recorded or
  changed since, as many as its wait for the model allows, and says how many it left. Each request is sized to end
  inside that wait, so the prompt's own vector never waits behind one, and a model that does not answer it is not
  asked again in the same briefing. A hybrid search on a store `okl embed` has indexed embeds its changed records
  with the model it loads anyway, and `okl doctor` counts what either index lacks. A shared store is never written
  this way, and a store another process holds locked keeps the vectors it has: the embedding waits for its lock only
  within its own wait, where SQLite's was 5 s a write. Re-measured with each briefing refreshing its index and none to
  embed, the warm model adds a median of 141 ms to a prompt; the docs had quoted 114 ms, from October.
- **A write a locked SQLite store refused could leave `okl mcp` or the service blind until it was restarted.** The
  refused write left its transaction open; after one more read and a write by another process, that process saw no
  later lesson, and every lesson recorded through it failed with `database is locked`. A briefing's log was the likely
  way in, since its refusal is not said. Every SQLite write now rolls back when it fails.
- **A damaged model file no longer blocks a prompt.** With the hybrid search on, a weights or tokenizer file cut short
  in the cache ended `okl check` with a traceback. The briefing now goes by the words, and says which model to delete.
- **#413's second stage ran its pick and its search: on candidate pairs, the review after writing reaches the lesson a
  reviewer made again far more often than okl's search would have briefed it (REPORT §4cb).** On the 141 rows from
  pull requests opened after Sonnet 5.5's release, the pick reached 36% and the search at the same number of lessons
  7%, a firm reading, so §4at's condition for taking the review out is not met. Written and pre-registered first:
  `evals/public_repeats_review.py` shows Sonnet 5.5 each reviewed change a candidate pair of §4ca's was left on, with
  every lesson its repository had by then, and asks for the review after writing's default pick. Beside it, okl's
  search reads the pull request's title and description, as they were when it was opened, over the same lessons,
  with no model. The score reads how often each reaches the lesson the reviewer made again, and applies §4at's rule
  for keeping the review with a margin of four pairs and a check of how firm the reading is (REPORT §4cb). No paid
  call runs before a dry run, an independent read and a three-call price check, the script refuses the pick until a
  committed price check clears it, and the check of the right lesson waits for the user's word. As a descriptive
  extra, today's briefing with the warm model, reading the same words, showed the lesson in full on 6% of all rows
  and named it on 12% (REPORT §4cb's amendment).
- **#413's next ten repositories are picked by a rule written down before any was sized.**
  `evals/public_repeats_screen.py` screens a fixed pool, three repositories for each of twelve languages the pilot has
  none of. It applies #413's sources rule (a permissive licence, at least 1,500 pull requests, no fork), 500 to 3,000
  merged pull requests a year and the pilot's review, then takes one repository a language in an order drawn from a
  seed (REPORT §4ca). The paid
  harness now refuses any repository and number shown that no pre-registration names, and asks its models by their
  exact names. Seven of 36 passed, and §4by's filter and judge ran on them ($164.69): over the seven and the pilot's
  three, 373 candidate pairs and 300 lessons in all ten repositories, enough for #413's set. apache/kafka gives 171
  of the pairs.
- **An eval call keeps no session on disk unless a script reads it back.** `claude -p` saves every headless
  session's transcript, its prompt included, under `~/.claude/projects`, and the eval calls had left 1,596 folders
  there. `sandbox.ask` now passes `--no-session-persistence` unless the call sets `keep_session=True`, which
  review_graded (read back by review_graded_diagnose) and replay_turn_look (its `dismissals`) do. A test names every
  script that reads saved sessions and the harnesses it reads, and fails a harness among them that keeps none.
  Harnesses that run `claude` without `sandbox.ask` are unchanged.
- **#413's pilot has its paid first stage, pre-registered and run once.** `evals/public_repeats_paid.py` runs a
  Haiku filter on every comment the dry run keeps, and an Opus judge on each later addressed comment that passed the
  filter. The judge is shown the three earlier comments that passed and rank highest, in a seeded order, and may say
  unsure. Its receipt counts pairs and lessons (a lesson dated from when the point was first made) under #413's cap
  of three pairs a lesson, and reads how many repositories the set would need. Neither step runs on Sonnet, the
  model of the review the pairs will label. A run from uncommitted code is refused before any call, and no call keeps
  its session on disk. No person checks the pairs, so every figure is a candidate (REPORT §4by). On tokio,
  prometheus and django it found 73 candidate pairs and 63 lessons for $30.01. That reads as costly: #413's set
  would need 13 repositories.
- **#413's judge can be rerun with more earlier comments shown, and says what it leaves out.** `--shown` picks
  how many each judge call is shown, 3 (§4by) or 10 (§4bz); no other number runs, since each must be pre-registered.
  A rerun reuses the filter's answers, keeps its rows, pairs and receipt apart from §4by's, and sets its answers
  beside §4by's on the later comments both answered; its score refuses a judge that is not §4by's model. Every receipt now counts the earlier comments that passed the filter and were
  shown, and those left out: §4by's three left out 136,970 (an earlier comment counted once for each later
  comment it could have been shown to).
  Run once with ten shown (REPORT §4bz, $66.94): 103 candidate pairs and 81 lessons, against §4by's 73 and 63.
  33 of the 106 accepted pairs rank past three, 27 of them under a word score of 0.2, and the set at three is
  still the cheaper to reach.
- **A prompt's parts share one room, set by the context the model is given.** `evals/whole_input.py` gave a check's
  change 160,000 characters, the files after it 120,000 and a pick's change 300,000, assuming four characters a
  token and a 200,000-token context. Measured through claude -p (receipt `check-context-20261220.json`), Sonnet 5.5
  and Haiku 5.5 have 1,000,000 tokens and #413's code runs 2.11 to 2.70 characters a token. The room is now that
  context less the longest answer and claude's own words, at the fewest characters a token (1,833,832), and every
  part a prompt carries shares it: a check's change and files, a pick's change and lesson list, a judge's change
  and lesson. The arms of one comparison (pick_pages' pages and whole list, a check of the right lesson and of a
  decoy or a draw, when_lines' two kinds of line) are shown the same change, fitted to the room their longest
  prompt leaves (`whole_input.shared`). A `.txt` file in a docs folder ranks as prose (django's documentation ranked with the receipts).
  `whole_input.VERSION` is `code-first-one-room-2`. `sandbox.ask` returns each model's input tokens and reported
  context, the check harnesses keep both in each row, and their receipts say how many calls had less context
  than the room assumes. A test reads the room's figures from the receipt; another fails a harness that gives a
  part a room of its own. Rerun on #413's three public repositories, no reviewed commit leaves a file out of its
  pick or check (the check's files after the change were cut in 242 of 498), and `public_repeats` now counts commits with any file left out without reading
  a label; the checks read about three times the characters (REPORT §4bx). Opus's and Fable's context were not
  measured: a prompt past a smaller one fails as a call error, never cut silently.
- **`evals/public_repeats.py` stops a gh call with no answer after two minutes and tries it again.** A dry run's
  call hung for eight minutes and held the whole run; gh was run with no deadline. A call stopped on every try is
  raised, never skipped.
- **The eval harnesses put code in any language first, not only okl's.** `evals/whole_input.py` ranked
  a path as code by okl's own folders and five extensions, so in #413's public repositories Rust and Go files
  ranked as prose and git's path order decided what a cut left out. It now knows other languages' extensions and
  build files. No input okl's evals have read moves (of every path in okl's history only three example .cs files
  rank higher, and no task set holds a change to them), so this rule alone left `whole_input.VERSION` as it was (the
  one-room change above bumps it); a test fails if one of
  okl's own paths moves in the order without that check. On #413's repositories it changes little (REPORT
  §4bx): a commented file still falls outside the check's files room in 142 of 498 reviewed commits, against 146,
  because the room, not the order, decides between code files.
- **REPORT §4bx: #413's pilot, the part that calls no model.** `evals/public_repeats.py mine` reads, through gh,
  every merged pull request of a year in public repositories (tokio, prometheus and django) and the first comment of
  each review thread; `dry-run` drops bots, AI review services (by whole login), a PR's own author and comments that
  ask for nothing, pairs each later comment that was addressed with earlier ones on other PRs, and builds every
  prompt the paid steps would send to count its size, leaving out a reviewed commit whose PR's base was changed
  after the review. The receipt holds counts and sizes only, and what it mines stays private. Of 910
  later addressed comments, one shares a link with an earlier comment and 36 have one alike by words at 0.5 or more;
  the review's pick would list a median of over 1,000 earlier comments in the two larger repositories. The check's
  files room, set on okl's own changes, would leave out a commented file in 146 of 498 reviewed commits.

## 0.24.1

- **REPORT §4bu, pre-registered: the review's checks on Haiku against Sonnet, in sessions.**
  `evals/review_model.py` runs today's review after writing on §4bj's 48 tasks in two arms that differ only
  in the model the third step names for its sub-agents, with its own recorded reviews
  (`evals/review-model-4bu.json`), so §4bj's are left as they were. Each row keeps the model each sub-agent
  was started on and what each model cost: `evals/sandbox.ask` now returns `model_usd` beside
  `output_tokens`. A pilot of four sessions prices it first; the run waits for the maintainer.
- **REPORT §4bv, a screen stated before any call: does today's pick hand Sonnet sessions' checks few lessons?**
  `evals/review_model.py` gains the pick's arms (`every`, today's review as printed, and `ten`, the pick it
  replaced) and `--screen`: ten broken tasks once each, deciding only whether a paired test of the pick is worth
  its cost. The screen: the sessions started 3 sub-agents at the median (four started none), and the
  right lesson reached one in 2 of 10, so by its rule the paired test is worth running. A session whose grading
  fails after it was paid for now keeps its cost, as a try with no answer.
- **REPORT §4bw pre-registered, then not run: the review's pick in sessions.** Its power simulation
  (`evals/review_model.py power`, resampling §4bj's and §4bv's receipts) found the rule would call a gain in 0.31
  of runs at the gap those receipts suggest, and every earlier section from §4bj on had read its 43 tasks, so by
  docs/EVALUATION.md it could only be a pilot; the maintainer chose not to run it, today's pick stays, and `run`
  refuses it and §4bu's full run. As written before that: `evals/review_model.py --pick` runs every broken task once in arms `every` (today's review word for
  word) and `ten` (the second step asks for the ten most likely, nothing else changed), beside a floor with no
  review and a ceiling whose pick names the right lesson. Its reviews are rendered (`build --pick`) with the
  interests this repo's config sets, as `okl check --change` passes them, which §4bj's builder never did (#619;
  `default_read.review_text` and `review_graded.build_one` take `interests`, none by default). The reading is
  whether the right lesson reaches a sub-agent more often under `ten`, with intervals resampling changes and
  lessons that must each clear zero by three sessions, read again under 20 seeds and with each lesson left out;
  the rule proposes the pick of ten only then, with its passes no more than 0.10 lower and no more harm. `show`
  writes the sessions' prompts and reviews for the reader; `--pick-pilot` prices `ten` and the ceiling.
- **The `CLAUDE.md` and `AGENTS.md` that `okl scaffold` writes say what to do with a bug found along
  the way:** report it with its evidence (where it is, what breaks, how you know), neither fixing it
  silently, which widens the change, nor leaving it in a closing summary; whoever owns the work decides
  whether it is fixed now or tracked. While one bug was being fixed, eight more of its kind turned up,
  and one was first named only in passing. `okl scaffold` writes each file only where it is missing
  (unless `--force`), so a `CLAUDE.md` or `AGENTS.md` a repo already has keeps its own text.

- **Both reviews name a quoted file whole when git keeps its non-ASCII bytes.** With `core.quotePath` false,
  git still quotes a name holding a quote or a backslash but writes a byte past ASCII as it is, and
  `ci/review-agent.sh` and `ci/lesson-review.sh` read the quoted name through ASCII: `café "q".py` was named
  `caf? "q".py`, a file that does not exist, among the files a review did not reach. Only the escapes are undone
  now, and the rest is read as UTF-8 (the CodeRabbit sweep before 0.24.1).
- **Six fixes to eval harnesses from the same sweep; none changes a committed receipt or a published figure.**
  `evals/drift_replay.py --judge` exits 2 when its receipt is stamped not usable because the checkout moved.
  `evals/review_model.py` binds each session to the effort it was asked at, so a plan at another effort is not
  answered by sessions run at medium. A call that raised in `evals/lesson_finding.py` now uses a try, where every
  resume asked it again. A row with no answer keeps which models replied (`evals/paid_calls.py`), so
  `evals/realwork_label.py`'s receipt no longer says `"models": []` when the judge answered. A call that raised in
  `evals/review_repo.py` no longer ends the run, nor loses the paid rows read after it at a stop. A renamed file
  whose old path holds ` b/` is named by its rename lines (`evals/whole_input.py`, `evals/briefing_arms.py`); no
  frozen task's diff has one.
- **The architecture review names a file it did not reach even when git quoted its path.** `ci/review-agent.sh`
  read each file's path from its `diff --git` line with a pattern that fails on a quoted path, so a file whose
  name holds a quote, a backslash or a byte past ASCII was listed as `?` among the files past
  `REVIEW_MAX_PARTS`, on the PR and in the log. It now reads the path by git's grammar, as
  `ci/lesson-review.sh` does (#614).

- **The review's instructions quote the path question's figures from whole changes.** The third step said a
  checker asked to list every path found the break 0.429 of the time against 0.279, from §4bl's run on changes
  cut to 60,000 characters. Run again with each change whole (#572), it found 0.465 against 0.326, with no more
  false alarms; README and REPORT §4bl say so too. The step's words changed, so the review's fingerprint did,
  and a session reviewed before the upgrade is asked once more.
- **An eval receipt's cost is its own run's.** Seven harnesses totalled the cost of every row in their rows
  file, which keeps every run's rows, so a re-run over an earlier run's file reported both: §4bl's re-run on
  whole input counted the November run's $42.75 as its own. `evals/paid_calls.py`'s `cost` and `no_answer` now
  take the calls planned now and count only their rows, and each receipt keeps what the other rows cost beside
  its own cost (`cost_beside`), not in it. `cost_beside` counts the rows a harness's reader leaves out too, so
  the two sum to what the rows file records as billed: §4bl's receipt reports the November run's cost there.
  A row `evals/lesson_finding.py` wrote when the commit could not be read is a try used whose cost counts, not
  a row dropped and paid for again, and a run refuses before any call when the commit cannot be read.
  `lesson_finding.py table` prints REPORT §4bl's table of the two runs from their receipts, and a test holds
  REPORT to it.
- **Two eval harnesses keep what each model call cost and which model answered.** `evals/realwork_label.py`
  (REPORT §4al's judge, which §4ap's and §4aq's keys also label with) and `evals/drift_replay.py --judge`
  (§4ae's second judge) called the CLI directly, at its default effort. No row kept a call's cost or the
  model that answered, so neither re-run could be priced from its own receipt, and a usage limit did not stop
  either: the labeller marked every remaining lesson unanswered, and the judge counted a refused call as no
  verdict. Both now go through `evals/sandbox.ask` at effort medium and `evals/paid_calls.run`. Each call's
  row keeps its cost and the model that answered, a usage limit stops the run, and running it again asks only
  what has no answer. The replay's own receipt is now stamped by `evals/run_guard.py` too. The labeller's
  receipt counts only labels its planned calls made, so a label from before a lesson's text changed is not
  read as today's answer. The batch §4ap's and §4aq's keys label with gives each row its share of the calls'
  cost, and gives no rows when a usage limit refused the batch, so §4aq's loop stops instead of going on.
  The labeller reads a lesson id the judge shortened (`key` for `seed:pack:key`) as the one it names in its
  own call. A call's identity names the judge's model and effort, so a run resumed after either changed asks
  again. The drift replay's judge is not usable, and exits 2, while any event has no verdict, and it says
  when its judge is not the one an earlier run on the same receipt used. When §4aq's loop stops after a run of
  empty calls, it keeps the rows of calls already running, which were paid for, and exits 2.

## 0.24.0

- **okl's hooks reach the agent under GitHub Copilot CLI.** Copilot CLI runs the hooks okl installs in
  `.claude/settings.json`, but read nothing they said: its agent got no briefing, and the fail-closed prompt
  check and the Stop hook's question, which blocked with exit 2, were only logged as warnings. Each hook now
  gives its context in a top-level `additionalContext` beside Claude Code's `hookSpecificOutput` (each agent
  reads its own key, so neither gets it twice) and blocks with `{"decision": "block"}` on exit 0, which both
  obey. The read and edit hooks take the file Copilot names `path`; the prompt hook does not brief okl's own
  question, which Copilot sends back as the next prompt; and the compaction hook, which Copilot runs at every
  session start, steps aside unless the session was compacted or cleared. `okl init` names a prompt, Stop or read
  hook it kept as edited from before, which Copilot would not hear, and `okl init --force`. A live run on the branch:
  `evals/results/e2e-20261213-copilot-cli-583/` (#583).
- **`okl_search` and `okl_get` say they only read** (`readOnlyHint`): Copilot code review calls only tools
  marked so, per GitHub's docs (not run here). `okl_check` carries no mark, since it writes (the briefing log, a delivered review moved to
  read, the warm model restarted), nor do the three that write lessons; an MCP SDK older than tool
  annotations serves all six unmarked (#583).
- **Docs: start Copilot CLI at the repository's root**, since it reads `.mcp.json` only from the folder it
  starts in, and give a `copilot -p` run `--trust-folder`, or it skips the repository's hooks and MCP
  servers (#583).

- **`okl recap --log-review` keeps a review's checks after the Stop hook's note.** The hook's first stop
  often comes while the review's checks run in the background, and the log ended the review at that note:
  every check launched after it was in no row, and the running ones were read only up to the note, often
  before they opened their lesson. On the #583 session the row kept 6 of the review's 23 sub-agents; on a
  session of 12-11 it kept all 32 checks with no lesson named. A note that comes while a check is still
  running now asks for the review already running, which goes on and is logged as asked. A row logged
  before keeps its counts until its session is logged again (`okl recap --log-review --transcript
  <path>`), so the log's earlier rows and later ones do not compare (#607).

- **The review log keeps which change a review read and what it found.** `okl check --change` names the
  change by an id, the same before and after the work is committed, and asks the agent to end its last
  message with one line that puts each lesson it checked under broken, held, no bearing or unknown. `okl recap
  --log-review` keeps both, with the commit compared against, and `okl recap --reviews` says how many
  reviews kept them and how many runs of the review at a push read a change one of them had read. The
  question a check is asked is unchanged. A lesson with no verdict is unknown, never held, and a row from
  before has neither, which is not an overlap of none. Still no code, command line or session text. Where
  the log is off, or the store is a shared service, the review prints what it did before. A store gains three columns when it is opened (#605).

- **`okl warm start` or `okl warm serve` right after `okl warm stop` starts the model.** The stopped
  server lets go of its lock a moment after it answers the stop, and a start that found the lock still
  held read it as a server loading: it spawned nothing and said it was starting in the background.
  `okl warm stop` now returns once the server has let go, and says so with exit 2 when one still holds
  on after 5 s; a person's start gives a holder up to 5 s
  (or its `--wait`) to answer or let go, and `okl warm index` as long as it waits to load, and one
  that does neither is said, with exit 2, not read as a start. A prompt's start still never waits.
  The docs now say the model exits after 4 hours with no request (#602).

## 0.23.1

Ten fixes from the sweep before 0.23.0 (#585 to #595); #592 was already fixed in 0.23.0.

- **A lesson git could not date in time is not counted as drift.** The briefing marks it NOT CHECKED as
  before, but counts it apart (`drift_not_checked`, "not checked for drift" on the person's line), and
  it no longer goes into the exposure log's drifted ids. A never-verified lesson whose files are not
  committed yet is marked UNVERIFIED, not NOT CHECKED (#591).
- **A long prompt's piece with no word of three or more characters is said, not claimed searched.** It
  names no subject, so it is not searched, and the briefing names its words as left out instead of
  saying the whole prompt was searched (#590).
- **A retraction one piece of a long prompt lists beats another piece's fix.** The merge dropped a
  withdrawal listed in the second tier when another piece had briefed the rule in full, so the agent
  was still told to apply it (#589).
- **The briefing stays within a hook's room when even its frame does not fit.** It returned its
  heading, notes and footer over the budget; it now says how many lessons matched and how to list them.
  Claude Code's prompt hook still names a too-long push review rather than show it beside a bare count (#587).
- **A saved review page from before the default pick changed is refused.** The page fingerprint now
  covers the steps page 1 prints, so a page command saved under the old default no longer passes with
  its breaks moved. Every fingerprint changes once (#588).
- **Background check results stay until the edit hook has printed them.** They were cleared first, so
  a print that failed lost a failing check's result; a result that finishes meanwhile stays. The prompt
  and file hooks likewise flush what they print before marking a push review read or a lesson shown (#586).
- **`:(icase)` folds A to Z only, as git does.** Python's Unicode lowercasing matched a file named with
  the Kelvin sign to `K*.py`, and drift dated the rule by it (#593).
- **An explicit warm check on a store with no warm vectors makes no model call**, and vectors embedded
  for a long prompt's pieces no longer outlive the check (#594).
- **§4bt's harness counts lessons checked, not calls,** for its 40-lesson rule; the committed receipt
  (median 19) proposes the same default (#585).
- **A walk test no longer reads an ended process still waiting to be reaped as running** (#595).

## 0.23.0

- **GitHub Copilot wiring is opt-in without changing repos that skip it.** `okl init
  --copilot` adds an owned, fingerprinted block to `.github/copilot-instructions.md` that tells
  Copilot to call `okl_check` for the task and the paths it touches, and registers the MCP server
  in `.mcp.json` where it can: it shares Claude Code's live entry when init wired one, and
  otherwise installs `.github/okl-mcp.sh` with its own entry, which runs the launcher from the
  repository root (so the repo-relative paths Copilot passes resolve there) and never runs one
  above that root. The entry and the launcher take the folder from `pwd -P`, never from an
  inherited `PWD`: VS Code's Copilot agent host starts the server in the workspace but passes on
  its own `PWD=/`, and before tagging, a check in VS Code found the session with no okl tools for
  that reason. Where Copilot shares Claude Code's entry and init kept an edited launcher, init
  says so and names `okl init --force`. It needs the `mcp` extra, and under okl's Claude Code plugin Copilot gets no
  server (the plugin's is Claude Code's, and a project entry would register it twice): init says
  so in each case. A plain `init` writes nothing for Copilot, and its files are what they were
  before; the choice is saved as `copilot`, and `--no-copilot` removes only an unedited okl block
  and names anything it keeps. An `.mcp.json` okl cannot merge into, invalid JSON as before or now
  also a root or `mcpServers` that is not an object (a traceback before), stops init with exit 2
  and is never rewritten. Copilot's read is instruction-guided, not a fail-closed prompt hook: a
  fresh Copilot chat must visibly call `okl_check` before you count it briefed. The entry runs
  `/bin/sh`, so Windows is not supported yet (part of #57).
- **A reviewer whose path has a space in it runs.** `ci/review-agent.sh`, and the copy `okl scaffold`
  writes, took the program in `REVIEW_CMD` up to its first space and ran the rest unquoted, so a
  reviewer, or the Python running it, in a folder with a space in its name (`Program Files` on Windows)
  was "not on PATH" and the architecture review passed softly without running; quoting the path did
  not help, since the quotes went through as characters. `ci/review-before-pr.sh` read `PR_REVIEW_CMD`
  as plain words with the same cut. Both now read the command as a shell reads a command line (Python's
  `shlex`, as `ci/lesson-review.sh` already read `REVIEW_CMD`) and run it as an argument list, never
  through a shell: quote a path with a space in it. A plain `REVIEW_CMD="claude -p --model sonnet"` is
  read as before, and one that cannot be read (an unbalanced quote) is said: a soft pass for the
  architecture review, as a reviewer not installed is, and held for the review before a pull request.
  The tests quoted nothing they built from the interpreter's path, so run with a Python in such a
  folder 138 of them failed; they quote it now (#579).
- **A compaction no longer hides the lessons the read hook briefed.** The read hook briefs each lesson
  once a session and remembers the ones it showed in full. A compaction, automatic or `/compact`,
  replaces their text in the agent's context with a summary, but the memory still counted them read,
  so for the rest of the session a read of the file a lesson governs briefed nothing about it (#577,
  part of #94). A fifth Claude Code hook, on `SessionStart` after a compaction or `/clear`, runs the new
  `okl check --forget --session <id>`, and the next read briefs those lessons in full again. It needs no
  store and never blocks; when okl cannot forget, the hook says so in one line, and names an okl too
  old to have `--forget` as such. `okl init` installs and
  registers it, refresh adds it to a repo set up earlier, and `OKL_DISABLED_HOOKS=read` turns it off
  with the read hook. The memory is now named by its session first, so forgetting clears every record
  of the session, whatever directory made it.
- **Drift reads the history once for every rule, and the gate waits for git.** Drift asked git one
  `git log` per rule, each with its own 15-second timeout, and a rule git could not date in time was
  skipped (0.22.0 named it "not checked"; before that the gate printed OK with the rest). One walk over
  the history now dates every rule, stopping once each has its commit, and one diff per verified commit
  compares the files of every rule checked there. The gate (`okl drift`, CI, the pre-push hook) has no
  time limit, so no rule goes unchecked for want of time; a rule git dates to no commit at all is, as
  before, not checked and does not fail the gate. The briefing, which runs inside a prompt hook, gives git 15
  seconds for all its lessons together and marks any it could not date *NOT CHECKED*, never clean.
  Listing HEAD's files for "governs nothing" lost its timeout too: when it ran out, every lesson that
  governs nothing went unreported. A rule the walk leaves undated is asked of git alone before it is
  read as untouched, since the merges the walk follows for every rule together are not always the ones
  a rule's own history leads through; and the briefing's deadline ends git and anything it started.
- **A long prompt is searched whole.** The prompt hook passed okl the first 2,000 characters of a
  prompt and the search read its first 40 subject words, so a lesson named only later went unbriefed
  (0.22.0 said so in the briefing). The hook now hands okl the whole prompt in a private temporary file
  (`okl check --task-file`, removed when the hook ends), and a task over 40 subject words is searched in
  pieces of up to 40, cut only between words and never inside a dotted name, each briefed as a task of
  its own and the results merged, ranks interleaved so each piece's best comes first; `--limit` and the
  five shown in full apply per piece. A last piece of short words alone ("then S3.") takes words
  back from the piece before, since on its own it reads as naming no subject. The warm model embeds every piece in one call, waiting at most 5
  seconds in all. A shared service searches in pieces too. Against an okl older than the hook, it falls
  back to the first 2,000 characters, as before, and the briefing says what it did not read; so it
  does, from the start, when it cannot make the private file okl's refusal would be read from.
- **The hook's briefing fits what Claude Code shows inline.** Claude Code shows a hook's text to the
  agent only up to about 10,000 characters; past that the agent saw a 2 KB preview and a file path, so
  most of a long briefing never reached it. The prompt and file hooks now fit their briefing to 9,500
  bytes: every matched lesson is named, the best in full while they fit and every other one by one line
  (id and title, or id alone when even the titles would not fit), with a line saying how many of each
  and to read one with `okl show <id>`. Past some 500 matches, when even the ids would not fit, the best
  are named while they fit and the rest counted, with the command that lists every one. The push
  review the prompt hook carries is kept whole; one too long to fit beside the briefing is named by its
  file and stays unread, rather than shown as a 2 KB preview and marked read. The edit hook's check
  results, background ones included, fit the same bytes: longer, the agent gets their first lines and
  the path of a private file holding all of them. A file briefing remembers
  as read, for the session, only the lessons it showed in full, and names a long list of files by its
  start and how many more. `--compact` past the limit gives the fitted briefing. In a terminal and in
  `--format json`,
  `okl check` is complete as before, and the header echoes at most 300 characters of a long task, on
  one line.
- **An approved check the edit's budget cannot fit runs in the background, not never.** After an
  edit, `okl on-edit run` skipped any approved check whose whole timeout no longer fit in the edit's
  50 seconds, said so only outside the hook (#573 told the agent too), and the check waited for an
  edit with time to spare. It is now queued and run right after in a detached process, one check at a time with its
  whole `--timeout`, and the next edit hands its result to the agent: a failure as a failure (exit 1),
  with when it was queued and ran and that it must be re-run before acting on it, since later edits may
  have changed what it read. A governing lesson's check that the budget cut short, or left no time
  for, is queued the same way. The runner reads the store and the approvals again before each check,
  so a command changed after it was queued does not run. `okl on-edit later` shows what is running,
  queued and finished (`--run` runs the queue in the foreground); the queue lives in the working tree's
  git directory, never in the commit tree; `OKL_ON_EDIT_BACKGROUND=0` turns the background off. An
  edit does not run a check beside the runner while the runner is on it (each run of a check holds a
  lock of its own): it queues it to run again, since that run began before the edit. A check approved
  again while queued is queued under its new approval. The runner is started with `python -P`, so a file of the
  repo's own named `okl.py` never runs in its place; a queue file okl cannot read is named and left as
  it is; and a runner that cannot start is said at each edit while checks wait for it.
- **The lesson review stops calling the model at a usage limit.** `ci/lesson-review.sh` started every
  check it had picked even after the model refused one for a usage limit, so a large pick (`all`, some
  307 calls) kept spending, or being refused, to the end. The first failure that names a usage, rate or
  credit limit now starts no further call; the checks answered before it stand, and the lessons it did
  not reach are named not checked and checked again at the next push.
- **The review checks every lesson the change could break, not ten.** Both reviews, after writing
  (`okl check --change`) and before a push (`ci/lesson-review.sh`), picked the ten lessons a change was
  likeliest to break: a number chosen for cost, and in REPORT §4bj's sessions the lesson the change broke
  was among the ten fewer than half the time. The pick now has no set number (`relevant`): every lesson
  that bears on the change, leaving out only one with none. On REPORT §4bt's 43 past bugs it held the
  lesson the change broke 0.767 of the time against 0.721 for ten, a gain that read inconclusive, and
  checked a median of 19 lessons, so a review costs about twice ten's checks. `review_pick` in
  `.okl/config.json` (or `OKL_REVIEW_PICK` for a session, `LESSON_REVIEW_PICK` for the script) sets a
  number instead, or `all` to check every lesson in scope with no pick; any other value is refused.
- **Six fixes from the review of this release before it shipped (#584).**
  - A briefing fitted to a budget too small to name one lesson said "No lesson governs these files"
    (or, for a task, "a clean slate") beside the line counting the lessons it left out. It now says how
    many matched and where to read them.
  - A mistyped `review_pick` stopped every command, the prompt's briefing and `okl init` included. Only
    a review reads it now. A digit `int()` cannot read, such as `²`, gets the setting's own refusal in
    `okl` and in `ci/lesson-review.sh`, which ended in a traceback. The briefing's `OKL_PROMPT_CHARS`,
    set by hand, had the same fault. A test now fails on any number read through `isdigit()` in any
    tracked Python or shell file.
  - Drift's walk named every rule's files in one git call. Past the host's limit on a command's
    arguments it raised before any rule was dated. It now asks each rule alone, within the same
    deadline, and the diff at a verified commit falls back the same way.
  - A check queued for the background, then run by one edit and deferred by another during that run,
    left the queue when the run finished, so nothing re-ran it for the later edit. The later edit's
    deferral now moves the queued check to that edit.
  - When the prompt hook could not write the prompt's private file, it briefed the last commit's subject
    instead of the prompt. It now briefs the prompt (its first 2,000 characters) and hands okl the file
    only when the whole prompt was written to it.
  - GETTING-STARTED's commit step, `git add .claude .mcp.json`, staged nothing in a repo without one of
    them (Copilot alone, or no `mcp` extra), and its command never staged Copilot's files. It now gives
    the command for each setup.

## 0.22.0

- **`okl push` reaches an empty copy when a tag's declaration was replaced by a lesson that carries
  the tag.** The lesson needs the tag declared, and the retired declaration needs its replacement on
  the copy, so a copy that held neither refused the push, and every later push stopped at the same
  place. The push now sends the declaration live first, then the lesson, then the declaration again,
  retired with its record of why, and a copy puts a request holding the two in that order itself. A
  longer chain that comes back to the tag (the declaration replaced by one lesson, that lesson by
  another that carries the tag) lands the same way. A status still changes on the copy only with the
  retirement that says so, a retired lesson never goes back to live, and the push counts the
  declaration as one lesson.
- **`okl push` reaches a copy that holds such a declaration retired under another title, or as
  another type.** A declaration renamed with `okl update --title` after a push had retired it, or
  recorded as the wrong type and corrected with `okl update --type Vocabulary`, then replaced by a
  lesson carrying its tag, was skipped on the copy as though it declared the tag already, and every
  push was refused at that lesson; now only a tag the copy does declare skips it, and a row the copy
  holds retired keeps that status until the retired row arrives with its record of why.
- **An uncommitted `.gitattributes` no longer hides the change from the review before a push.** git
  reads attributes from the working tree even to compare two commits, so a `*.py -diff` you had not
  committed turned the diff `ci/lesson-review.sh --before-push` gave the reviewer into "Binary files
  differ", and the committed change never reached it. Its two diffs now read the attributes of the
  commit being pushed: they run in a temporary work tree that holds only that commit's
  `.gitattributes` files, on any git (git 2.41 or later is told the commit as well). Nothing in your
  repository is touched.
- **The review before a push keeps what every run found.** Its records kept the ids of the lessons
  it reported broken and nothing of why, and only the last report's text survived, so nothing could
  say later whether a verdict was a real break. Each run before a push (or run by hand with
  `LESSON_REVIEW_ONCE=1`) that calls the model now adds one line to `runs.jsonl` in the repository's
  git directory: the run's id, which the change's record keeps too, the branch and commits, what the
  pick read the change as and the lessons it picked, and every lesson's verdict, file, line and the
  checker's finding, with what was left unchecked and why. Each check is kept as it answers, so a run
  that ends unfinished, holds the push, gets no verdict, fails or is stopped by a signal keeps what
  its calls answered: they were paid for. A signal starts no more calls and lets the ones under way
  answer before the run ends; a second ends it at once; one the caller ignores (`nohup`) stays
  ignored. It stays on your machine. `okl recap --reviews` says how
  many of the reviews in full kept their findings and how many kept only the ids reported broken. A
  review in CI keeps no line, and a copy of `ci/lesson-review.sh` from before this keeps none.
- **The review log keeps a row for each review, not one for each session.** In Claude Code,
  `okl recap --log-review` kept one row a session, describing its last review, so in a long session
  every earlier review was written over: a session that ran the review twenty times logged one. Each
  review now has its own row, with the time it began, and `okl recap --reviews` counts reviews and
  the sessions they came from. The rows go to a table of their own; the table okl wrote before is
  read and never changed, so a store from before keeps its rows, and an older okl sharing the store,
  on SQLite or Postgres, still writes its review log there. `okl recap --reviews` counts that okl's
  row for a session only while the session has no rows of its own, so its last review is not counted
  twice.
- **For people working on okl itself: CI runs the suite across cores too.** Its test jobs use
  `pytest -n auto`, like the local run, so a pull request waits a few minutes for its tests
  instead of about thirteen.

## 0.21.0

- **The docs' figures, defaults and Python versions are held to what they come from** (#415).
  - **Figures:** each decimal figure below 1 in a drawn diagram's card, and in the README,
    COSTS-AND-KNOBS, GETTING-STARTED and ARCHITECTURE, must be a number of the receipt named beside
    it, rounded to its own decimals (`ci/check-figures.py`, run by CI's diagram-figures step).
    Before, only the receipt's name was checked, so a figure copied wrong passed. A figure with no
    receipt beside it is pinned with where it comes from, and a new one fails.
  - **Defaults:** every CLI option with a number or a string as its default has that default stated
    in its COMMANDS.md entry, or a reason it is not. Five were added: `verify` and `reverify
    --timeout`, `check --page`, `recap --limit` and `warm --wait`.
  - **Python:** the minimum Python the README and the guide state must be `requires-python`'s, and
    the CI Pythons DEVELOPING.md names must be the ones `ci.yml` runs.

- **A planning contract: the lessons a feature must follow, agreed before any code** (#546, a
  prototype). The review after writing finds a broken lesson only after the code exists, from a
  diff. `okl check --plan` works from the plan instead: the feature's mechanisms, one sentence
  each, in the branch's contract (a file in `.okl/contracts/`, the main checkout's, never
  committed). It lists every lesson in scope ordered by the words it shares with them, with the
  steps: pick the lessons the feature could break, write how it could break each and the check that
  would show it held, and agree it with the person. On #497's 43 tasks, keyword search over a
  model's mechanism sentences put the right lesson in the top ten on 13, against 9 for keyword search
  over the whole diff and 8 for search by meaning over the same sentences, so the order is by words.
  It is a hint, and the agent reads every page. Where the branch has a contract, `okl check --change` lists its lessons first with their
  breaks and checks them first, then picks ten from the rest as before. The review before a push
  (`ci/lesson-review.sh`) does not read the contract yet. `okl init` installs the `okl-plan` skill
  that runs it. okl calls no model. Not measured yet. Its first use planned #415 (#552): the
  contract changed the design before any code and held, and the review after writing still
  found three breaks outside it, so the review keeps its own pick. That is one data point (#546).

- **The review before a push can put its outcome on the pull request** (#547). On a pull request,
  CI's review reads only okl's bundled packs: a repo's own lessons stay in its gitignored store,
  on the machine that recorded them. The review before a push reads them all, and its report went
  to the terminal and the agent, never to the pull request. With `"review_status": true` in
  `.okl/config.json`, it now sets the `okl/lessons` commit status of the commit pushed, on GitHub,
  with `gh` signed in as you: `success` when the review ran, with its counts, and `error` when it
  could not run or checked nothing. A broken lesson does not fail it, since the checker's false
  alarms are not measured yet. The commit is on GitHub only once the push ends, so a process of its
  own waits for it (`LESSON_REVIEW_STATUS_WAIT`, 600 seconds) and keeps what happened in
  `status.log`; a commit amended while its review runs gets its status when that review ends.
  A status carries the state, the counts or a fixed reason, and never a lesson's text,
  its id or a model's reply. Require `okl/lessons` in the branch's protection rules and a push that
  skipped the hook leaves its pull request waiting. It is a claim made from your machine: for one
  author that is enough, and for a team the copy of the store CI can read (#504) still matters.
  `OKL_REVIEW_STATUS=0` or `=1` decides one push. `okl init`, and the hook at a push, say when a
  hook or review script kept from before the status would leave the setting doing nothing.

- **The thesis catches up with okl** (`docs/THESIS.md`). The review after writing, the step
  measured to make code follow the lessons (REPORT §4bj), joins the claim and the table, with
  its measured help and its limit: on a pull request it reads only okl's bundled packs unless CI
  is pointed at a copy of the store (#504). The first rule now says where a model may run, since
  the review before a push runs one when you turn it on and name it. A third rule: your lessons
  stay where you keep them. The baseline gains a census of 2026-12-05: 102 of the 233 lessons
  recorded here have a check, the same share as on 2026-11-02.

- **The lesson review shows a long change code first, so its cut drops docs before code** (#533).
  `ci/lesson-review.sh` gives each call at most `REVIEW_MAX_LINES` of the diff (4,000 unless
  set), and it cut in git's path order, where `docs/` comes before `src/`: on a long change the
  cut fell in the prose and the code the change was about went unseen. In okl's graded set the
  file holding the defect was past the cut on 11 of 43 tasks, and with the code first the pick
  held the right lesson on 22 of 33 calls against 14 (REPORT §4bo; single prompts, not
  sessions). The diff is now ordered code, then prose (Markdown and `docs/`), then drawings and
  data (images, JSON, CSV, snapshots, lockfiles), git's order kept within each; any other file
  counts as code, in any language. A change under the limit reaches the model whole, as before, in
  the new order. Each file past the cut is named by git's grammar (its `+++`, `---` or `rename to`
  line, unquoted), so a path holding a quote, a space or ` b/` is named whole. The comment that said
  the cut fell at a file's start is gone: it never did.

- **`okl recap --reviews` says which lessons the review at a push reported broken most often**
  (#537). That review keeps a record of each change it reviewed, in the repository's git
  directory, and nothing read them back: the report was shown once and the only count of broken
  lessons was a month old. The review log now ends with a tally from those records: the changes
  reviewed in full in this clone, the second looks, how many reviews reported a lesson broken, how
  long a review took, and the lessons reported broken most often, each with when last and whether
  a check of its own proves it. A lesson counts once per change reviewed in full, since a second
  look checks only what the first reported. `--since` and `--limit` apply, and `--format json`
  carries it as `"at_a_push"`, null where that review has never run. It reads and writes nothing
  new: no table, no setting, and `ci/lesson-review.sh` is unchanged. A count is the checker's
  verdict on a change, not a confirmed break, and it covers one clone.

- **The review after writing can run at a push, in the background, a branch in full once**
  (`ci/lesson-review.sh --before-push`, from git's pre-push hook). A session's Stop hook asks for the review once per
  session, and on okl's own repo a session that opened five pull requests ran it for none of
  them; CI's review reads the bundled packs alone, since a runner cannot see the store. Before
  a push it runs on the machine that holds every lesson, publishes nothing and needs nothing
  hosted. `okl init --review-before-push "<reviewer>"` turns it on: it records the setting and the
  reviewer (`"review_before_push"` and `"review_cmd"`), installs the pre-push hook, and puts
  `ci/lesson-review.sh` in the repo when it has none; `--no-review-before-push` turns it off. It runs in the background and the push goes at once: held for the review, every push of a
  new change waited about five minutes, and a fix pushed three times waited three times. A
  report with a broken lesson in it is shown at the next push and added to the agent's next
  briefing, once. A branch is reviewed in full at its first push; a later
  push checks again only the lessons that review reported broken or could not check, a call each,
  so a branch costs one review and not one a push. It reviews what is committed since the base,
  never the working tree: a tree that had undone a committed change made that commit read as
  reviewed with nothing checked. A lesson whose check failed or timed out is
  never dropped: the change is not remembered as reviewed until every picked lesson has a verdict.
  The unread report is never written, read or shown through a symlink. With
  `LESSON_REVIEW_BLOCKING=1`, a review that could not run (no reviewer, no okl, no python3) now
  exits 2, "did not run": it exited 0, which a blocking job read as a pass. A change already reviewed is not reviewed again (the change's
  diff is remembered in the repository's git directory, shared by its worktrees, and only once
  its report is out), and a push made while its review runs starts no second one.
  `--review-holds-push` (`"review_before_push": "hold"`) runs it in the foreground and holds the
  push once when a lesson is reported broken: pushed again as it is, the same change goes, so a
  false alarm costs one push and no flag. A review that could not run never
  holds a push: it says LESSONS NOT REVIEWED and exits 2, "did not run" (no reviewer, no script,
  no verdict, or a fault in the script itself, which exited 1 and would have read as a hold). It
  reviews what is pushed, the commits and never the work in progress, and not a push of some
  other commit than the checked-out one. The hook names the commit and branch git is pushing, so a
  commit made while the hook runs is not the one reviewed. Two reviews of one branch that overlap
  join their records, whichever ends last, so neither loses a lesson the other reported broken or
  could not check. It stops after 480 seconds unless
  `LESSON_REVIEW_DEADLINE` says otherwise. `LESSON_REVIEW_ONCE=1` makes a review run by hand
  count for the push. `OKL_REVIEW_BEFORE_PUSH=0` or `1` decides one push. okl's hook hands the
  script the okl it resolved, and the script reads it and the reviewer as command lines, so a
  program in a folder with a space in its name is found. `okl init` says when the setting is on
  and a hook or a script already there cannot run it.

- **`okl push` copies a repo's lessons to an okl service served as a copy, so CI can read them** (#504).
  The review on a pull request read okl's bundled packs alone in CI, since a runner cannot see
  the gitignored local store. `okl push --to <https url> --token <token>` copies the local
  store's lessons and edges to a service, one way, and remembers the target (`push_url` and
  `push_token` in `.okl/config.json`, which is then readable by its owner only); CI reads the
  copy with `OKL_SERVICE_URL` and `OKL_TOKEN`. The local store stays the source of truth. Each
  lesson arrives whole, with its id, times, status and proof; only rows that differ are sent,
  so a push with nothing new writes nothing, and a lesson retired again with another reason or
  replacement goes again; and nothing is deleted. `--dry-run` says what would
  be sent. Plain `http://` is refused except for a service on the same machine, and the token
  named for the target is the only one sent, whatever `OKL_TOKEN` holds. The service gained
  `POST /sync` and `GET /edges` (a capped page at a time) for it; an older service is named as
  too old, not read as "nothing to push". The remembered token goes only to the remembered
  service: `--to` naming another one sends none unless `--token` gives it. A push that stops
  part-way says how many rows were written, and the next one sends only the rest. One store
  pushes to one copy: a second repo pushing to the same service overwrites the lessons both hold.
  No token okl sends follows a redirect (any service it reads or pushes to). `POST /sync` refuses
  a row with a missing required field or a time that is not epoch milliseconds (400), instead of
  failing or storing it. `okl push` and `okl connect` run from a subfolder update the repo's
  config instead of starting a second one there.
  The copy is a pure mirror, at the maintainer's direction: serve it with `okl serve --copy` (or
  `OKL_SERVICE_COPY=1`), and it takes the push and refuses every other change to its lessons with a 409, since a
  push would overwrite anything decided there; a service that is not a copy refuses the push. A
  retired lesson arrives with the record of why, and a status changes on the copy only as it does
  locally: into a retired status only with a retirement that says so (a superseded one naming a
  lesson the copy holds), never from retired back to live; a lesson new to the copy may arrive
  retracted with no record, as a seed pack's retraction does. An edge of the wrong types is refused like a lesson, and a target that
  answers like no okl service is a refusal (exit 2), not a traceback.
  `okl connect` to a new URL without `--token` drops the token kept for the old one, so it is
  never sent to another host.
  A push splits retirement records across requests under the copy's cap, a lesson retired more
  often than one request holds included; sends each lesson after the declarations of its tags,
  live or retired, and a retired one after the lesson that replaced it; and leaves out (and says
  so) an edge an older okl kept with an empty end instead of failing every push on it. A time past 9999-12-31 is
  refused, since `okl show` cannot print one; a negative `ttl_days` a store already holds is kept.

- **The two store backends now agree in the places they differed, and a store that cannot be
  opened is exit 2, not a traceback** (#125). Found while okl's own stores were all SQLite; they
  matter once a team shares a Postgres one.
  - **A database okl cannot open or read.** With `OKL_DATABASE_URL` naming a Postgres server that
    was down, every command ended in the driver's traceback and exit 1, which okl keeps for
    findings: a drift gate would have read an outage as drift. Every command now exits 2 with one
    line saying the store could not be opened or read, and the prompt hook blocks with that
    reason. The same holds for an SQLite file that is locked or is not a database.
  - **Postgres without its driver.** `okl record` and `okl serve` ended in a traceback and exit 1;
    they exit 2 and name the `[postgres]` extra.
  - **`okl serve` with nothing naming a store** opened `./okl.db` wherever it started, so a
    deployment that lost `OKL_DATABASE_URL` came up healthy, serving and writing a new, empty
    file. It now resolves its store as every command does (the variable, else the repo it runs
    in) and refuses to start when nothing names one.
  - **Writing an edge again** replaces it with the later write's time on both backends; Postgres
    kept the first write's.
  - **A query with no word in it** (`!!!`, or an empty one) is a substring match over title,
    body, symptom, fix, aliases and triggers on both, with the query's own `%` and `_` literal.
    SQLite ran an empty full-text query and found nothing; Postgres matched title and body only;
    and a search for `%` matched every row.
  - **An SQLite built without FTS5** matches any word of the query and ranks by the same field
    weights. It searched for the whole query as one phrase, unranked. A word found only in a lesson's tags finds it there too, after
    the lessons that say the word: the fallback read no tags, so a tag-only match the index and
    Postgres return was missing from it.
  - **`Store.edges([])`** returns nothing, as documented: its list names what to return, where
    the lists in `neighbors` and `search` are filters and empty means all. The contract test now
    runs one body against SQLite, SQLite without FTS5 and Postgres.

- **The review after writing is asked for, and can start, in three cases where it was not.** The
  review of the 0.20.0 refresh in two repos that use okl found them in okl's own files. The Stop
  hook counted only commits in another worktree of the repo, so an agent that edited there and
  stopped before it committed was asked nothing; a file changed there in the last hour now counts,
  one git does not track yet included, as it already did in okl's note. A commit or a file dated
  ahead of the clock had a negative age, which is under an hour, so the hook asked in every new
  session of a repo nobody had touched, and the note named the worktree each time; a time ahead of
  the clock no longer counts, in the hook or the note. And every command the hook's note, its
  question and the `okl-review` skill give starts with a bare `okl`: in a repo whose okl is only the
  one pinned in `.okl/config.json`, the hook asked for a review whose first command could not start.
  Where `okl` is not a command in the session's shell, the hook now names the command it resolved,
  quoted for a shell, and the skill says what to run in that case, allows `python3 -m okl`, and has
  the agent say so when no okl command starts (#501).
- **In a git worktree, okl's hooks no longer switch themselves off under a git older than 2.31.**
  Since 0.20.0 each hook finds the main checkout's `.okl/config.json` from a worktree by asking git
  with `--path-format=absolute`. A git before 2.31 does not know that option and prints it back as
  a line of its answer, so the hook read two lines, found no config and stepped aside as if okl had
  never been set up: no briefing, no question at the stop, no checks at a read or an edit, and no
  okl tools from the launcher. The five hooks now ask for the plain value and make it absolute
  themselves. `okl init` (or `okl init --force` over an edited hook) installs the fixed scripts.
  The main checkout was never affected (#510).
- **A lesson's proof now says whether its check covers code that does not exist yet.** A check
  that passed says the rule was true of the code then. On 43 real changes that each broke a
  lesson, 20 of the 28 lessons broken had a passing check, and the briefing showed them like any
  other proven lesson (REPORT §4bm). `okl verify <id> --run … --covers new-code` records your
  claim that the check reads every file the rule applies to, new ones included (a lint rule, a
  contract, a test that sweeps every file). The briefing marks that lesson *COVERS NEW CODE*
  and leaves one checked once unmarked; `okl show` says which a lesson is; and `okl metric`
  counts the lessons in scope by kind: claimed to cover new code, watched by drift, checked
  once, or with no check. The claim is kept with the run in the check log, so `okl reverify`
  and an older okl keep it, a different check command starts with none, and `--covers instance`
  takes it back. "Verified" still means a check you chose ran and passed, and a check of one
  instance still clears *UNCHECKED*. okl cannot prove the claim (#524).
- **`okl doctor` says when the warm model is on and the okl your hooks run cannot load it.** A
  repo can set `"warm": true` while the okl its config pins for the hooks was installed without
  the `warm` extra. Every briefing then used word search alone, and the only sign was the end of
  the status line under each prompt; on okl's own repo that lasted six days. `okl doctor` now
  finds the okl your hooks run the way they find it (`OKL_BIN`, the pinned okl, `okl` on PATH,
  then `python3 -m okl`), asks its interpreter, names that okl and the install line, and exits 1.
  `okl init` says the same as it pins an okl. Left to its default the model is used only where
  it loads, so nothing is said there. While a warm server another okl started is answering,
  doctor says the pinned okl cannot start one again and exits 0; a model stopped with
  `okl warm stop` is said too; a repo a shared service briefs is not asked (#522).
- **For people working on okl itself: the test suite runs across cores.** `pytest -q -n auto`
  (pytest-xdist, now in the dev group) runs the suite in about a minute instead of about five (#553).
  With `OKL_TEST_POSTGRES_URL` set it is safe too: each of the three Postgres tests works in a schema
  of its own and runs once, though two runs at once against one database still collide, as before.
  CI is unchanged, since its time was not the problem.
- **For people working on okl itself: two of its own checks now do what they say.** Neither is
  installed by `okl init`.
  - **The review before a pull request is recorded and checked.** The developer guide asks for a
    CodeRabbit CLI review before a pull request, and twelve in a row were opened without one,
    since nothing looked. `ci/review-before-pr.sh` runs it and records the commit it read, only
    when the review finished: the CLI exits 0 when the allowance refused it. `--check` says at a
    push when a branch has no recorded review, and in Claude Code a committed hook
    (`.claude/hooks/pretooluse-review-before-pr.py`) stops `gh pr create` until one is recorded
    (#514, #515).
  - **The guard check no longer passes on tests that fail anyway.** `ci/check-guard-mutations.py`
    counts a guard as caught when pytest exits 1 with it switched off. A test that failed with
    nothing switched off gave that exit for every guard, so on a machine where one test could not
    pass it reported every guard caught. It now runs its tests once with every guard on and exits
    2, naming the failing test, when they do not pass; `--deselect` leaves out a test by name and
    the result says so; and its runs write no bytecode (#512).

## 0.20.0

- **A session started in a git worktree gets okl's hooks, `okl init` there refuses to start a second
  store, and `okl drift` works from any folder.** Three gaps left after okl learned to work in a
  worktree (#492). The hooks looked for `.okl/config.json` by walking up, which a worktree beside the
  checkout never has, since git ignores `.okl/`: every hook stepped aside as if the repo had never been
  set up. Each hook, the MCP launcher and git's pre-push hook now take the main checkout's config, and
  the okl it pins, as okl itself does. `okl init` in a worktree of a set-up checkout wrote a config of
  the worktree's own beside a new, empty store, which every later command then read instead; it now
  exits 2 and names the checkout to run it in. `okl drift` run from a subfolder read git from there, so
  no governed path matched and the gate said nothing was checked; with no `--repo-dir` it reads from the
  top of the repository, and a `--snapshot` path is named from where it runs. A main checkout okl
  cannot read names no store, where every command in its worktrees died on a traceback.

- **Fixes from the review sweep before 0.20.0.** The architecture review split a diff holding bytes
  that are not UTF-8 with a traceback, wrote no part and ran on nothing; the bytes are now replaced,
  and a diff that yields no part is said to have no verdict. The Stop hook's note for another
  worktree names a review against the base its files were counted from. The `ci-security` pack's
  expression-injection lesson no longer calls every `with:` input safe: one an action runs as code
  (`script:` in actions/github-script) is injectable too. In okl's CI, a lesson review whose seed
  packs did not load replaces the last comment instead of leaving it.

- **The review after writing runs on a pull request, with any model's CLI** (`ci/lesson-review.sh`).
  Until now it ran only when an agent's Stop hook asked for it, so a change made by hand, by another
  agent, or in a session whose hook never fired went unchecked. The script follows the steps `okl
  check --change` prints with the calls a script can make: one call says what the change does and
  picks the ten lessons it is likeliest to break (`LESSON_REVIEW_PICK`), from `okl check --change
  --format json`; then one fresh call per lesson, from an empty folder, gets the lesson's full text,
  the change and the path question. It writes one report, to the job summary, as annotations, and
  for okl's CI as one pull-request comment that each run replaces, posted by a job that runs no model
  and none of the change's code. Every run writes a report, so a comment from an earlier push never
  stands for this one: a pick that names no lesson, and a check that fails or gives no verdict, are
  said in it and as annotations, with the call's exit status and last error line. A picked id the
  model shortened (`gha_least_privilege` for `seed:ci-security:gha_least_privilege`) resolves to the
  one lesson it ends. `LESSON_REVIEW_DEADLINE` bounds the whole run, so the report is written before
  a CI step's timeout, and the model's environment holds none of okl's own `OKL_*` settings. It
  blocks nothing unless `LESSON_REVIEW_BLOCKING` is `1` (then a broken lesson exits 1 and a run that
  checked none exits 2), since its false-alarm rate in CI is not measured. It is off by
  default: `okl scaffold` ships it, and the kit's workflow runs it when `REVIEW_CMD` is set and the
  `LESSON_REVIEW` repository variable is `on`, eleven calls a run. On a runner it reads okl's bundled
  packs (or a shared store, `OKL_SERVICE_URL`), since a repo's recorded lessons stay in its gitignored
  `.okl/` (#186); run on your machine, it reads your whole store. `ci/review-agent.sh` and the new
  script are now in the mirror test with their scaffold copies.

- **The review after writing is a skill, and the Stop hook sees work done in other worktrees.** On
  okl's own repo a week of pull requests made in git worktrees logged one review after writing: the
  agent entered each worktree command by command, its session's own checkout stayed untouched, and the
  Stop hook, which looked only there, asked neither for the review nor what was learned. It now also
  asks when another worktree of the repo had a commit in the last hour, and okl's note names each such
  worktree, or one with an uncommitted file edited in that hour, with the command that reviews it there
  (`cd -- <worktree> && okl check --change`, the path quoted for a shell). A project whose Stop hook is an
  edited copy keeps it, so it does not see other worktrees until `okl init --force`, and `okl init`
  now says so. `okl init` installs the steps as
  the `okl-review` skill (`.claude/skills/okl-review/SKILL.md`, removed by `--uninstall`, kept once
  edited), the note names it, and okl's Claude Code plugin ships it. The skill runs `okl check
  --change` and follows the steps it prints, so the measured steps stay as they were. okl's file
  fingerprint now sits inside a skill's front matter, as a YAML comment, where a line before it would
  stop Claude Code reading the front matter.

- **okl works in a git worktree beside the checkout.** git ignores `.okl/`, so such a worktree had
  none, and okl refused there as not configured: the command the Stop hook now names for work done
  in a worktree could not run. With no `.okl/config.json` at or above it, okl run in a linked
  worktree uses its main checkout's config, and so its store. It reads git's own files to find it,
  without running git; a worktree with a config of its own keeps it, and a submodule is not taken
  for a worktree. The repository okl works on stays the worktree: checks run there, governed paths
  are read from it and `okl verify` writes its okl-drift.json. That was already wrong for a worktree
  nested inside the checkout, where Claude Code puts its own: okl found the checkout's config by
  walking up, and ran `okl reverify` in the checkout, stamping the checkout's commit.

- **The architecture review keeps a failed call's exit status and error output** (review of #490). A
  reviewer call that failed said why only on its stderr, which was discarded, so its part had no
  review and no cause. The part's line under `not_checked` now gives the exit status and the last
  error line, and when no part has a review, the end of each failed call's error output goes to the
  log. okl's own review job no longer lists the Python versions it tests in its summary by hand.

- **No workflow okl runs or installs may trigger on `pull_request_target` or `workflow_run`.** Both run
  with the base repository's secrets on a pull request from anyone; the review jobs rely on
  `pull_request`, which gives a fork's pull request none. A test now fails on either trigger.

- **Two packs for every repo: `test-quality` and `ci-security`** (16 lessons). `test-quality` holds
  the test anti-patterns that let a test pass whatever the code does (no assertion, an unawaited
  async assertion, an expected value computed by the code under test, an assertion only inside an
  exception handler, a transformation test whose input needs no change, timing and order
  dependence), from the .NET team's `test-anti-patterns` skill. `ci-security` holds the GitHub
  Actions paths an outsider can trigger (`pull_request_target` running fork code, `${{ }}` with PR
  text inside `run:`, comment commands with no author check, permissions, pinning) and AI agent
  steps that read PR text or CI logs, from Sentry's `gha-security-review` and Trail of Bits'
  `agentic-actions-auditor` skills. Each lesson restates its source in its own words and cites it;
  `seed/THIRD_PARTY_NOTICES.md` lists the sources and licenses. Both packs are tagged `method` or
  `security`, which every repo's interests include, so `okl init` imports them into a new store;
  in a store that already holds lessons, `okl seed test-quality` and `okl seed ci-security` add them.

- **The architecture review reads the change's CI results and reviews the whole diff** (#490). It
  reported nothing to fix on four PRs where the same reviewer, run locally, found must-fixes. It now
  takes the output of the jobs that ran without secrets (`REVIEW_CI_RESULTS_FILE`); reviews a diff
  past `REVIEW_MAX_LINES` in parts split at file boundaries, merged into one verdict, naming any
  part past `REVIEW_MAX_PARTS` as not reviewed, instead of cutting it at 4,000 lines; leaves
  lockfiles and other data (`REVIEW_EXCLUDE`) out of the diff while listing them; and counts as
  must-fix a CI failure the change caused, a demonstrable defect, a test that would pass on broken
  code and a published claim its evidence does not support.

## 0.19.0

- **Each check lists every path the lesson covers before it answers** (REPORT §4bl). §4bk found the
  review's sub-agents dismissed the right lesson in 18 of the 37 sessions that handed it over, and on
  five of the six tasks dismissed twice they had checked the path the change took, not the one where the
  rule broke. Step 3 now asks each sub-agent, before it answers, to list every path the lesson's rule
  covers (each entry point that does what the lesson is about, each error and fallback path, and
  existing code whose behaviour the change alters or makes reachable) and to check each. On single
  prompts over the 43 graded tasks a checker asked that way found the break 0.429 of the time against
  0.279, for 0.07 false alarms against 0.047, and the review as a whole, pick then check, caught 0.333
  against 0.256. That is a proxy, not a session: whether review sessions gain as much is not measured,
  and §4bj's measured gain is of the steps before this one.

- **The review after writing comes in pages that arrive whole** (#481, REPORT §4bk). `okl check
  --change` printed every lesson in one output, about 80 KB for 300 lessons. Claude Code saves a
  command's output past about 30,000 characters to a file and shows the agent its first 2 KB: in 23
  of §4bj's 86 review sessions the list came back cut that way, and in 7 of the 49 that never handed
  the right lesson on, its line never reached the agent; all 7 failed. A list longer than about
  24,000 characters now comes in pages. Page 1 carries the steps and the command for each further
  page (`okl check --change --page N --of <fingerprint>`, the base and `--repo` quoted for a shell),
  and asks the agent to run each as a command of its own. A page of a review whose lessons, or which
  of them govern a changed file, changed since page 1 is refused, since its breaks would fall
  elsewhere; page 1 is sized for the longest list of changed files, so a new file, such as a page
  saved into the repo, moves no break. A list that fits prints as before, and the lessons and their
  order do not change. Whether paging changes the review's pass rate is not measured: two smoke
  sessions each ran the page command page 1 named and got every page whole.

- **The review log counts the review's pages** (#482). Each row now records how many pages the review
  came in and how many came back to the agent whole, read from the session's transcript: a page counts
  only when its last line came back, so a page cut to Claude Code's preview, as when it runs beside a
  long `git diff` in one command, does not. Several pages in one command, or in a loop, all count; a
  refused call, and page text quoted in a diff, do not. `okl recap --reviews` says how many paged
  reviews read every page. A store from before gains the two columns when opened, and its older rows
  read as not known; 0.18.0 keeps reading a migrated store, since its queries name their columns.

- **The review's gain is measured** (REPORT §4bj). On 43 graded past bugs of this repository, a
  session with the review passed 0.267 of the time against 0.023 with none, a gain of 0.244 (95%
  interval 0.14 to 0.36), just under the 0.25 set in advance, and 0.145 where the lesson was written
  before the change. The docs now give these figures where they said the review was on by decision.

## 0.18.0

- **Quick lesson checks are easy to find and approve** (#467). A lesson in a list rarely changes the
  code, while an approved check runs after every edit whether anything reads it or not; but nothing
  was approved out of the box, and okl could not tell a one-second check from a three-minute suite
  without running commands nobody had approved. Now `okl verify` and `okl reverify` keep how long
  each run took, in the check log beside its result (`okl show --format json` and `okl_get` carry
  it), and `okl on-edit add --quick` lists the lessons whose stored check last passed in 10 seconds
  or less (`--under N` for another limit above 0, fractions allowed, up to the 30 a check gets
  after an edit), each command shown with its time, and approves them on one yes, each pinned to
  its command's hash as before; unattended without `--yes` it shows them and refuses, as `okl
  on-edit add` does. A check that failed its last run is left out, and one never timed (every run
  logged before this release) is listed apart by id and title and is never approved by `--quick`.
  So that an existing store need not wait for each lesson to drift, `okl reverify --untimed` also
  re-runs, once, each lesson whose check could run on edit and has no timed run: the same list,
  question, `--yes`, `--dry-run` and `--timeout` as any reverify, and each pass is re-stamped, so
  its last line says to commit `okl-drift.json` when the re-stamps changed it. While no check is
  approved, `okl on-edit` and `okl init` say in one line how many are quick, on a local store only:
  over a shared service it would cost a request per lesson on every listing. Runs at
  the edit are not timed or logged, so an edit adds nothing to the check log. A store from before
  this gains the column when it opens, on SQLite and Postgres, its runs untimed; a shared service
  from before it keeps a newer client's runs without their time. Unchanged: every command is shown
  and confirmed, the budget (30 seconds a check, 50 an edit), and nothing runs unapproved.

- **The review after writing runs its checks on Sonnet** (Claude Code). Each lesson it checks runs in a
  sub-agent, and an unnamed sub-agent runs on the session's own model. So in an Opus session the review
  started ten Opus sessions, on a model §4az did not measure and at a higher price per token, and in a
  Haiku session it ran on a model it was never tested with. The step now names Sonnet, the model §4ay and §4az measured it with.

- **A log of what each review after writing does** (#464). The review is on by default as a
  decision, not a measured result, and the decision record names real-use evidence that it almost
  never acts as what would reverse it. Nothing collected that evidence, because only the session's
  transcript sees the review: the agent runs it and okl calls no model. Now, in Claude Code, the Stop
  hook reads the session's transcript and its sub-agents' at each stop after the first (silently, cut
  off after about five seconds, never changing whether the stop is held) and writes one row to the
  store, replaced when the same session is logged again: whether the review was asked for and ran, the
  files and lessons it listed, and for each sub-agent it started its model, the lessons it opened,
  whether it edited anything in the repository and which files, the tests it ran, and its tokens,
  with the review's tokens and time (tokens are the work: input, output and cache creation. The cache
  reads, which a call makes of the session's whole context and which cost far less, are kept apart, in
  the row and in each check, so a review is not reported as millions of tokens of work; and the row
  counts the Agent calls that came back as an error, which started no sub-agent). These are counted from the first command that ran `okl check
  --change` after the hook's note (a grep or a commit message that names it does not count, and a run
  before the note reviewed another state; a prompt you typed between the note and the run means the
  request was skipped, and with several notes in a session the row is the last one's) to the next
  prompt you typed, or to a Stop-hook summary at which none of the review's sub-agents is still running
  (a background one is running until its completion is reported, in any of the four shapes Claude Code
  2.1.302 writes it in, not only as a user line): Claude Code returns every Agent call at once
  and the agent stops to wait, so a review of three lessons stops three times and is not over. Work
  after the review is not the review's, and neither are a sub-agent's lines after it. Ids, paths, counts and model names only: no code, no
  command line and no session text; a test run is a fixed runner name and repository paths, and an
  edit outside the repository is a count, and does not make a check one that was followed by an
  edit. A store from before this gains the table when it opens, on
  SQLite and Postgres. `okl recap --reviews` reads it back: reviews asked for and run, lessons checked
  per review, how many checks were followed by an edit, cost per review, and per lesson how often it
  was checked and acted on. An edit after a check means the review acted on that lesson, not that it
  caught a break, and the report says so. It covers Claude Code sessions only. **Where the rows go:**
  wherever the store is, so `OKL_DATABASE_URL` naming a shared database sends them there (SECURITY.md
  §3), and a shared service is refused. It writes nothing where the review after writing is off, in a
  directory never set up with `okl init`, or with `OKL_REVIEW_LOG=0` (or `"review_log": false` in
  `.okl/config.json`). The Stop hook is an okl-owned file and changed, so `okl init` upgrades an
  unedited copy and keeps one you edited; the log needs the new one.

## 0.17.0

- **The review after writing is on by default** (`okl check --change`; decided, not measured). The
  Stop hook now asks the agent, before it finishes a session that changed files, to check the code
  it wrote against the lessons, each lesson it picks in a sub-agent of its own, unless the repo
  turns it off: `okl init --no-review-after-writing`, `"review_after_writing": false` in
  `.okl/config.json`, or `OKL_REVIEW_AFTER_WRITING=0` for one session. **Upgrading turns it on in
  every repo set up with `okl init` that never chose**; one that ran `okl init
  --no-review-after-writing` keeps it off, and a directory never set up (only a store URL exported)
  gets it only with `OKL_REVIEW_AFTER_WRITING=1`. This is my decision, not a result: I judge a missed
  lesson to cost more than the review's sessions. Both bars it was tested against were missed: in
  §4au it reached 17.4% of the broken lessons against a 30% bar, and end to end in §4az it passed in
  0.2 of its sessions (5 of 25, on 2 of 5 past bugs) where no review passed in none, short of the bar
  for a default, on five tasks of one repository, at about 6.9 times a session's cost. `okl init` now
  says it is on, what it costs and how to turn it off, and the README's costs section shows it. Whether it holds beyond this
  repository is still to measure (`review-after-writing-beyond-one-repository`).

- **The review's own text says what checking in one pass does** (REPORT §4bg). Its fallback, for an
  agent that cannot start a sub-agent, said checking the lessons one per pass in one session was
  weaker and not measured. A first look measured it: asked to check the ten in turn in one session,
  the agent gave the lesson the change broke a one-line verdict and moved on, and passed 0.2 on five
  past bugs against 0.72 when the same ten were asked one at a time, each in a fresh session (§4ay).
  The text now says so.

- **A lesson's check runs after the agent edits** (#435, #450; opt-in). A lesson can
  name its files and carry the command that proves it, but the command ran only when someone ran
  `okl verify` or `okl reverify`, and the gates notice only that a governed file changed. A
  lesson handed over on its own changed the code where the same lesson in a list of ten mostly
  did not (REPORT §4ax), and a failing check is not a list item. Now, in Claude Code, a hook
  after each edit inside the repository (`PostToolUse` on `Edit`, `Write`, `MultiEdit` and
  `NotebookEdit`) runs every approved check, those of the lessons governing the edited file first,
  and hands a failure back beside the edit,
  with the lesson's fix, the command and the end of its output; a pass says nothing. Only
  checks you approve run: `okl on-edit add <id>` shows each stored command and asks (or takes
  `--yes`), and pins the command's hash, so a check whose stored command changes stops running
  until it is approved again; `okl on-edit` lists them and `okl on-edit remove` drops them. The
  command runs through `okl verify`'s own runner, still the one place okl hands a command to a
  shell, and okl refuses to approve a command, signal, title or file list holding a control,
  format or separator character (an escape code, a zero-width or a direction mark, a line
  break), which a terminal can use to show one command over another. Each check gets 30 seconds and one edit 50, counted from okl's
  start (`okl on-edit run --timeout`, `--budget`), inside a 60-second timeout okl registers the
  hook with (Claude Code's own default for it is ten minutes); a check that runs out of time is
  stopped (on macOS and Linux, with the processes in its group) and reported as not judged. `okl on-edit run` exits 1 when
  a check failed, 2 when one could not be judged, 0 when every one passed or the file lies
  outside the repository. Every approved check runs, not only the file's lessons', because a
  lesson's files say where it was found, not everywhere it holds: a rule whose check CI runs
  carries no files (#39), and a lesson tied to one file can be broken in another (#450). Tied to
  files only, the hook would have run a check for 4 of REPORT §4bf's 61 confirmed breaks; for a check
  CI runs, running it at every edit finds the break while the agent works rather than at the push. **A check
  approved on main before #450 ran only on edits to its lesson's files, and now runs after every
  edit** (`okl on-edit` was in no release before this one); the command is the one approved, pinned by its hash, but review the list with `okl on-edit`
  and drop any that is too slow to run that often. With nothing approved the hook returns after one read of `.okl/config.json`, without
  starting okl; when okl fails, it says the checks did not run. It never blocks an edit and
  never stamps a lesson verified. Other agents can call `okl on-edit run <file>` from their
  own hooks. `okl init` installs and registers the hook; `OKL_DISABLED_HOOKS=edit` switches it
  off. Not yet measured: whether a failing check at the edit changes what an agent writes needs
  its own pre-registered test before anything here is turned on for you.

- **A check that runs out of time has its process group stopped** (macOS and Linux; review of
  #441). `okl verify`, `okl reverify` and `okl on-edit` killed only the shell a check ran in, so a
  compound check's other processes ran on, and one wrote to the repository after okl had
  reported it stopped. The check now runs in a process group of its own, and a timeout stops the
  group; a process that starts its own session is outside it, and okl stops reading from it two
  seconds after the timeout rather than wait for it. The group no longer receives the
  terminal's Ctrl-C itself, so okl passes it on (Ctrl-C as SIGINT, SIGTERM and SIGHUP as
  SIGTERM), gives the check two seconds to clean up, kills what is left of the group and exits;
  a second interrupt cuts the two seconds short. A signal okl was started ignoring (as under
  nohup) stays ignored, and a handler a host program set is left in place. On Windows there is
  no grace: only the check's own process is stopped, as before. Its output is read with undecodable bytes
  replaced, so one stray byte no longer ends a reverify, and stdout and stderr as one stream.
  `okl reverify` shows a stored command holding a control or format character escaped.

## 0.16.0

- **The review after writing checks each lesson on its own** (REPORT §4ax, §4ay). On five
  real past bugs, ten lessons handed over together fixed about one in twelve, and the same ten
  asked about one at a time fixed as many as the right lesson alone. So `okl check --change`
  now asks the agent to check each lesson it picks in a fresh sub-agent, one lesson and one
  question each, one after another; an agent that cannot start one checks them one at a time
  itself and says the review ran without fresh contexts. It costs more per review. With the
  agent choosing its own lessons (REPORT §4az) it fixed 1 in 5 past bugs against none for the
  earlier review, short of the bar for turning it on, so it stays off by default. A plan
  written before any code chose lessons as well as the finished change did (§4ba).

- **Checks for the lessons past work kept breaking** (#415). Twenty lessons hold two-thirds of
  the breaks found in past work, and showing a lesson did not make it followed, so the
  scriptable ones now fail the build:
  - **Exit codes and empty checks:** `tests/test_exit_codes.py` runs every command, `ci/` check
    and gate where it cannot do its job. A command or check that cannot run exits 2 with stdout
    empty, and one that read nothing never passes. It found six `ci/` checks that crashed with
    exit 1 (which reads as findings) when their inputs were missing, two that passed having read
    nothing, and a guard-mutation refusal that said "not run" and exited 1; all now exit 2.
  - **One store resolver:** `okl.client.store_url()` is the only reader of `OKL_DATABASE_URL`
    besides the store's own default; `okl doctor`, the service and two eval scripts now call it,
    and a test fails a new reader.
  - **Eval receipts name the code at both ends:** `evals/run_guard.py` lends `ab_harness.py`'s
    start-and-end check to every script, and a test fails a new receipt writer that skips it.
  - **The agent-neutral docs check** now reads a mention or a label wrapped across lines, and
    found two unlabelled ones in the decision records.
  - **A render carries its source's text:** `ci/check-diagram-names.py` compared a drawn
    diagram's `.svg` with its `.excalidraw` only by the names in them, so a source whose prose
    changed and whose render was never re-exported passed. It now compares every line, and
    names the lines only one side has.
  - **Tests fake only what okl owns:** `tests/test_mock_ownership.py` reads every patch the
    tests make, resolves its target through the file's imports, and fails a new one that
    replaces a library okl does not own (a fake of fastembed and of huggingface_hub's constants
    were two of the lesson's past breaks). The twelve already there are listed with why, and the
    list only shrinks.
  - **The client and the service agree on every field:** the service's request models drop a
    key they do not have, so a field only the client knew did nothing over a shared service.
    `tests/test_client_service_contract.py` checks that each core function behind the service
    has a model field for every keyword, and that every body the real client posts through
    the real app names only fields its path reads.
  - **One definition of a fact:** `tests/test_single_source.py` treats every string collection
    defined at module level in `src/okl` as canonical and fails when its values are written out
    anywhere else. Four copies inside the package now import the definition; the ones left are
    listed with why, and the list only shrinks.

- **The review after writing: `okl check --change`** (REPORT §4at; opt-in). A briefing is
  chosen from the task's words before any code exists, and the lessons a change goes on to
  break are often about what the code does, which those words never name. `okl check
  --change [BASE]` runs after the code is written: it lists the files changed since BASE
  (committed or not, untracked included) and every lesson in scope one line each, with the
  steps for the agent: say what the changed code does, pick the ten lessons it most likely
  breaks, read each with `okl show`, check the code, fix only what breaks one. Lessons whose
  files cover a changed path come first. Nothing is cut (about 60 tokens a lesson), and the
  first line says to read all of it where a tool shows long output as a preview. okl calls no
  model. `okl init --review-after-writing` turns it on (`OKL_REVIEW_AFTER_WRITING=1` or `0`
  for one session), and the Stop hook then asks for it before its question about what was
  learned; init says when the project's Stop hook is an edited copy that cannot ask, and
  `okl init --force` replaces it. A value okl cannot read as on or off is refused, never
  read as off. After any change the steps say to run the tests again. It is off by default. On
  §4at's development half, a model picking from these lines found 40% of the lessons changes
  had broken in its first ten, against 21% for the search on the task's words
  (`explain-search-dev-20261110-1306.json`, in-sample). A quick read on 20 unseen changes
  (REPORT §4au, `default-read-20261110-1438.json`) set a bar for turning it on by default and
  missed it: the review picked 12 of the 23 broken lessons but called only 4 broken (17%,
  bar 30%), while wrongly calling a lesson broken rarely (median 0 a change), at about 170,000
  mostly cached tokens a review. The test on other repositories is #413.

- **Dependencies:** pydantic 2.14.3, fastapi 0.162.5, import-linter 2.16, ruff 0.17.4, mypy 2.4.1
  and uv 0.13.7 (#438).

## 0.15.0

**Upgrading a shared service:** without `OKL_TOKEN`, `okl serve` now refuses to start off
loopback, and `okl.service:app` under uvicorn refuses on any address (first entry below). A
service that runs without a token on purpose, behind a proxy that authenticates, needs
`--allow-no-token` or `OKL_ALLOW_NO_TOKEN=1` before it is upgraded.

- **Behaviour change: the service refuses to open the store without `OKL_TOKEN`** (#371). With
  no token every route is open, `GET /nodes` included, and the default host is `0.0.0.0`, so a
  service started without one served the whole store to anyone who could reach the port, with
  no warning. `okl serve` off loopback now exits 2 before binding, naming the fixes: set
  `OKL_TOKEN`, bind `--host 127.0.0.1`, or pass `--allow-no-token` when a proxy in front
  authenticates. `uvicorn okl.service:app` cannot see its address, so with no token it fails at
  startup on any address unless `OKL_ALLOW_NO_TOKEN=1` is set. **Before upgrading** a service
  that runs without a token on purpose, add the flag or the variable. A service started open
  logs a warning on every start. An empty `OKL_TOKEN` now counts as none: it switched the API
  docs routes off while every request still got through. The token check now compares in
  constant time (one of #195's service fixes).
- **Standing lessons: the ones a repo names on every task briefing** (REPORT §4am). A few
  lessons are needed on change after change, and found by a task's words each competes with
  every other lesson and is often left out. A repo can now list up to ten in
  `.okl/config.json` with `okl standing add <id>...`, and every task briefing names them, one
  line each, under their own heading, after whatever the task matched. Measured: the ten most
  needed on earlier work, named on every task, raised the briefing's reach on later work
  (model-judged; the figures stay in §4am until the audit, #394). A lesson the briefing already
  names is not repeated, a retired one or another repo's is skipped, file briefings get none,
  and `OKL_STANDING=0` leaves them out, as a measurement of the briefing without them should.
  Off until a repo lists some.
- **`okl changes`: what a change did to the files lessons name** (#398). A lesson governs files
  through its `files` field, and a change that renames or deletes one, or moves code out of it,
  can leave the lesson pointing at nothing or at the wrong place; drift does not follow renames.
  `okl changes` reads the change with git alone, no model: new, deleted and renamed files, and
  code moved between files, which git's rename detection misses (in #316, 38 lines of path
  matching moved from `drift.py` to `store.py` and git reported no rename). It names the lessons
  governing each new file and where the tree still names a removed path, and for each of this
  repo's lessons the change leaves behind it proposes the `okl update --files` that would follow
  it. It writes nothing: a moved block is not always what a lesson is about, so each proposal is
  the reader's to confirm.
- **Records under a renamed pack's old name count as that pack's everywhere** (#379). `okl
  review` judges a store's own lessons and leaves the bundled packs' out, but it compared the
  old name as written, so a store seeded before the rename had that pack's lessons reviewed as
  its own. The note telling a store to run `okl seed --refresh` had the same gap, and stayed
  silent for the stores that needed it. Both now use the check the trigger count already used.
- **A renamed seed pack takes the records a store holds under its old name with it** (#379).
  A seed record's id is `seed:<pack>:<key>`, and ten bundled packs were renamed, keeping their
  keys, when project identities came off the public surface. A store seeded before then held
  ids that `okl seed --refresh` could not find, and seeding a renamed pack stored the same
  lessons a second time. Refresh and seed now recognise the old names (kept as hashes, so the
  names themselves are not shipped again): each record is written to the renamed pack's id
  with its proof, first creation date and any retirement, and the old id is retired as
  superseded by it, keeping its history. A store seeded under both names keeps the new id's
  own proof. Against a service, the record request carries the new `supersedes` field.
  `okl dedup` now leaves out superseded and obsolete records, which no briefing shows: after a
  refresh it reported each old id against its own copy, and a pair settled by `okl retire
  --by`, which dedup itself advises, stayed reported with exit 1. A retracted lesson is still
  compared, since a briefing shows it as AVOID; dedup marks it, and for its pair advises
  retracting a live repeat rather than superseding the retraction, which would drop the warning.
- **`okl intake pr <n>`: a PR's resolved review findings, put to the encoding loop** (#376).
  The Stop hook asks what a session learned, and nothing else asked at all: a finding a
  reviewer made on a PR reached the store only when the agent that fixed it recorded it by
  hand, and a PR no session opened was never asked. `okl intake pr <n>` lists the PR's resolved
  review threads, each with the commit that resolved it (the one a reply names, or else the
  first after it to touch the file, marked as a guess) and the lessons a briefing on it already
  shows, and asks of each whether to encode it and where, printing the `okl record` and `okl
  verify` commands that would. It reads through `gh` and writes nothing, not even the briefing
  log: its lookups are not counted as lessons shown to an agent (`okl metric`), and against a
  service the check request carries a new `log: false` field for that. `--format json` is for
  an agent.
- **`okl init` detects a stack whose manifest sits a folder or two down** (#375). It read the
  root's `package.json` and Python manifests only, so a monorepo with its UI in
  `app/frontend-react/package.json` was never detected as `react`, and the frontend pack was
  never offered. It now reads them up to two folders down, as it already did for `*.csproj`,
  skipping `node_modules/`, virtualenvs and build output, and names the file that showed each
  stack. A folder or manifest it cannot read, such as a database's bind-mounted data folder,
  is stepped over, not a failed `init`. A root manifest is still the one named when it shows the stack. Only a first `init`
  sets interests from detection; a configured repo keeps its list (#340).
- **Architecture diagrams of okl itself** ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)),
  drawn in Excalidraw under `docs/architecture/` with an SVG render beside each: where the code
  lives (the repo's folders, what each file in `src/okl/` does, and what `okl init` copies into
  your repo), what a command touches (each command and hook through the files and functions it
  runs, down to the store), what runs when (each hook, MCP tool and gate, the moment it fires and
  whether it can stop you), and a lesson's life (every state, the command that moves it, and the
  mark a briefing prints). A new CI step, `ci/check-diagram-names.py`, fails on any command,
  flag, MCP tool, file, folder, function or briefing mark a diagram or its render names that the
  code no longer has (`core.check()` must be defined in `core.py`), on any word shaped like a
  Claude Code hook event that `hooks/hooks.json` does not register (a misspelt one included),
  and on a render whose names differ from its source. okl's last hand-drawn diagram was retired
  after it was found wrong in four places nothing checked.
- **A snapshot takes no stamp from another branch** (#378). One store serves every branch, so
  `okl export --drift`, and the refresh after `okl verify`, wrote each lesson with its latest
  stamp, whichever branch it was made on. With stacked branches, a lesson checked on a later
  branch went into an earlier one's snapshot; its file differs there, so that branch's gate went
  red for a lesson it never touched. A stamp made on a commit outside HEAD's history is now held
  back: the lesson keeps the entry this branch committed for it, or is left out where there is
  none. After a squash merge the committed entry is the merged branch's stamp, so main keeps
  it. The list of lessons last verified elsewhere now says, for each, what the snapshot holds.
- **`okl record --files` with no check says what comes next** (#377). Drift reports a lesson
  that governs files as never verified until a check passes, so where a drift gate runs, the
  next push or CI run went red for a lesson just recorded, and `okl record` printed only its
  id. In one repo an agent cleared the lesson's files to get the gate green, which dropped
  the watch the lesson was recorded for. `okl record` now prints, on stderr, that drift will
  report it and the `okl verify <id> --run … --expect …` command to run, as `okl update` does
  when it gives an unproven lesson files, and as the MCP `okl_record` and `okl_update` tools
  do. The lesson is still recorded and the exit code is unchanged.
- **`okl doctor`, a re-run of `okl init` and `okl metric` say what the interests hide** (#374).
  `init` adds `security` and `method` to the interests it detects, but only for a repo with none:
  a later run keeps the list you have (#340). A repo set up before those defaults never gained
  them, and the lessons filed under them never reached its briefings, among them the
  authorization ones; `okl metric` counts only what the filter passes, so it never said. Now
  `okl doctor` and `okl init` name the org lessons the list keeps out, their subjects, and the
  default subjects it lacks, with the `okl init --interests` command that adds them. `okl metric`
  counts them beside its exposure figures. The list itself is still yours: nothing changes it.
- **With no `python3` on PATH, the read hook says it could not brief the read.** It reads its
  payload with python3, so without one it cannot tell which file was read; it exited silently,
  which the agent reads as "no lessons here". It now returns one `OKL NOT BRIEFED` line.
- **The read hook falls back past an okl that cannot start.** When the okl it resolved exits
  126 or 127 at once (a pinned okl whose python is gone), it now tries the next layer, okl on
  PATH and then `python3 -m okl`, as the prompt hook has since #152, instead of telling the agent
  the file was not briefed. A command that failed is never run twice, and a launcher that ran
  before failing is not retried.
- **An `OKL_BRIEFING_LIMIT` above 9999 is ignored,** as any other unusable value is. The prompt
  hook passed any run of digits to okl, and one past SQLite's integer range made the check fail,
  so the hook blocked the prompt. A leading zero still counts: `08` is 8.

## 0.14.0

- **The scaffold's CI review step no longer drops a review it cannot parse.** A reviewer often
  writes a line of prose before its JSON; the step stripped code fences only, so the reply failed
  to parse and the job passed with the findings thrown away. On okl's own PRs that dropped three
  findings in one review of three. The step now reads the last JSON object with `findings`
  wherever the reply puts it, and when there is none it still passes but puts a warning on the
  PR saying the change has no review verdict, so a green check is not read as a review.
- **`okl check --path <file>`: the lessons that govern a file** (#94). Asked before a file is read
  or edited, it briefs every lesson whose `files` cover it, with its drift and proof marks, in
  any of `check`'s formats; `okl_check` takes a `path` for MCP agents, and a shared service
  answers it. Lessons are found by the files they name rather than by words, so none is ranked
  out. A path is relative to the working directory or absolute; one outside the repository is
  named as such, since none of its lessons can govern it. This is the agent-neutral half of
  briefing at edit time: a pre-commit hook or another agent's pre-tool hook calls the same
  command.
- **In Claude Code, the lessons that govern a file arrive when the agent reads it** (#94, REPORT
  §4aj). `okl init` installs a third hook, `PostToolUse` on `Read`: it returns
  `okl check --path` for the file as context next to the read's result, before any edit, each
  lesson once a session (again only while drift marks it), framed with its sha256 and byte count.
  A file no lesson governs gets nothing; when okl cannot answer, the hook says so in one line and
  never blocks; `OKL_DISABLED_HOOKS=read` turns it off. Measured before it shipped: in five
  sessions the briefing arrived every time, and every agent read it and named the lesson. None
  followed it, though: the measured lesson called a function that did not exist, and each said
  so. So it is shown to arrive, not to change an edit. `okl init` on a repo set up earlier adds it.
- **Every bash script okl ships tests with `[[ ]]`** (#356): the hooks, the gates, the pre-push
  hook and the CI scripts, 273 tests in all. `[[ ]]` neither word-splits nor globs its operands,
  and a test now fails on any new `[ ]`. Inside `[[ ]]`, `-gt` and its kin read their operands as
  arithmetic, so the two settings that were compared that way are checked first:
  `OKL_BRIEFING_LIMIT` is matched as digits, so `08` still means 8, and the canon-size gate refuses
  a `CANON_WARN` or `CANON_FAIL` that is not a whole number (exit 2) where it used to pass quietly.

## 0.13.0

- **`okl review`: a model's review of the lessons nothing re-checks** (#315, REPORT §4ai). A
  lesson that governs no files and that no check backs is never re-read, and the briefing marks
  it UNCHECKED. `okl review` has a model read each one against the repository at HEAD, in a
  scratch worktree, and reports each it questions with the words that no longer hold and what
  the repository has instead:
  - *detail wrong:* a path, name, flag, default or count;
  - *outlived:* a workaround a later change made unnecessary;
  - *stale:* a point that no longer holds.

  It is opt-in and outside the loop. It calls a model only when you run it, asks first (`--yes`
  skips; unattended without it, it refuses), and writes nothing: you confirm each verdict, then
  `okl update` or `okl retire`. `--list` names the lessons without calling a model. The prompt
  and the default judge, Claude Code's CLI, are the ones REPORT §4ai measured: it caught 8 of 10
  planted wrong details and questioned 1 of 10 lessons known to be current. `--judge` swaps in
  another command, whose rates nobody has measured. On okl's own store, the first run questioned
  9 of the 80 lessons that make a claim, and the maintainer confirmed all 9.
- **The thesis's first rule now reads "okl calls no generative model unasked"**, so the review
  could ship. The briefing, the hooks and the gate still run none.
- **The tombstone and retraction gates read the committed tree** (#352). They grepped the working
  tree, so a local run could pass or fail on an uncommitted edit that CI, on a clean checkout,
  would answer the other way. In a git repository they now read what HEAD holds, their registries
  included; outside one they read the files on disk as before. Both ship in `okl scaffold`.

## 0.12.0

- **`okl init --owner @you`, and `okl doctor` saying whether GitHub enforces it** (#329, part A).
  With a branch rule that requires code-owner review, which you set up, each change to the
  thesis then needs your approval. Init writes okl's block into CODEOWNERS, naming you owner of
  `docs/THESIS.md`, of every place GitHub reads CODEOWNERS from and of any `--owned` path; it is
  spliced into an existing file in its own line endings and changes no line of yours (a last
  line with no newline gets one). In Claude Code it also adds deny rules for the usual ways to
  edit branch protection or rulesets and to merge past them. `okl doctor` asks GitHub and says
  "enforced" only when it has read and recognised every condition: the merged CODEOWNERS gives
  each path to the owner alone, with okl's block last (init moves it there on every run), a rule
  requires code-owner review and dismisses an approval when new commits are pushed, and the
  identity running it can neither bypass nor change the rule, nor approve as the owner (a user by
  login, a team by membership; an email owner is "unknown"); otherwise "not enforced" with the reason, or
  "unknown" with what it could not read. Run as an administrator it says "not enforced", because
  that identity can change the rule. The guide, [docs/AGENT-IDENTITY.md](docs/AGENT-IDENTITY.md),
  covers giving the agent an identity of its own and the rule.
- **Two review findings that kept coming back are now gates.** `ci/check-guard-mutations.py`, run
  in CI, switches off each guard `okl init` relies on (every symlink refusal, found by reading the
  code, so a new one is covered) and fails unless a test fails: on its first run 7 of the 14 had
  no test, and `tests/test_symlink_guards.py` now holds all of them. `tests/test_docs.py` holds
  each claim the docs make about an optional part of okl to the condition it depends on, where it
  is made (`OPT_IN_CLAIMS`), so "calls no generative model" stays beside the review step that
  runs one when you name one.
- **The thesis page is held to its receipts** (#319). Every figure on `docs/THESIS.md` is
  recomputed by the test suite from the receipt it names. Changing one, adding one without its
  receipt, citing a receipt that is not committed, or leaving a measurement's newer run uncited
  fails the build.
- **Every `okl` command and flag the docs write is checked against the CLI** (#314).
  `ci/check-doc-commands.py`, run by the test suite, reads every `okl ...` command in the README,
  `docs/` and the overview sheets and walks the parser: each subcommand must exist and each
  `--flag` must be one it takes. It checks 464 commands, where only the 26 `okl init` commands
  in three docs were checked before (`doc-claim-coverage-20261102.txt`). By docs alone the
  share was already whole, since two lessons govern every doc, but they check wording and
  positioning, not commands.
- **Docs that say something is not yet measured name the question they wait on** (#334).
  `tests/test_docs.py` lists each such sentence with its open question. A REPORT result or
  CHANGELOG entry that answers one writes ``Settles open question `<id>` ``, and the test fails
  until the sentence is rewritten. It found one sentence a search had missed: the README says
  `okl scaffold` has never been measured.
- **CI installs from the lockfile** (#331). Both test jobs run `uv sync --locked`, so they test
  the versions `uv.lock` holds and fail the day it falls behind `pyproject.toml`; the separate
  `uv lock --check` step it replaces is gone. Nothing changes for users of okl.
- **`okl init --dry-run` says what init keeps** (#340). In a repo whose config already records
  interests, it said detected stacks would replace them; init keeps them and detects only for a
  config with none, and the dry run now names them as kept. It also lists
  `.claude/hooks/okl-mcp.sh`, the MCP server launcher init installs with the `[mcp]` extra.

## 0.11.0

- **`okl init --ci` pins the okl release CI installs.** The workflow installed the newest okl
  from PyPI, so a repo's CI could run a different release from its own hooks. `okl init` now
  writes `.github/okl-version` beside the workflow, and the workflow installs that release.
  - **Upgrading:** after upgrading okl, re-run `okl init --repo <name> --no-seed` and commit
    the file; the pin moves forward only, in PEP 440 order (a release candidate never replaces
    its final), so a teammate on an older okl never rolls it back.
  - **An edited workflow from before 0.11.0** (a Dependabot bump counts as an edit) is kept,
    and its install step does not read the file: init writes no pin there and says so.
    `okl init --force` replaces the workflow with okl's, and then pins.
  - **Checked:** a version file that holds anything but a release version stops CI's install
    step with an error naming the file. `okl init --uninstall` removes the file with okl's
    workflow, and keeps it beside a workflow it keeps.
  - **Not pinned:** an okl installed from source (editable, a local path, git) or a dev or local
    build pins nothing, and a workflow with no version file installs the newest release, as
    before.
  - **Why a separate file:** a workflow Dependabot has bumped counts as edited and is never
    replaced, so a pin written inside it would freeze.
- **Dependencies:** pytest 9.2.0, ruff 0.17.3, uv 0.13.6, fastapi 0.162.0, `actions/setup-python`
  7.1.0 and `pypa/gh-action-pypi-publish` 1.14.3, in one change across every copy of the workflow.

- **A guide to setting up a repository from scratch** (#330), `docs/FROM-SCRATCH.md`. For Python,
  .NET and TypeScript it covers:
  - pinned versions and a CI that gates format, lint, types, tests, architecture rules and a
    dependency audit, with SonarQube;
  - tests that make good lesson checks, and code shaped so lessons can watch it;
  - wiring, seeding, companion tools, and how to prompt so the briefing finds what you need.
  Every gate and lesson check in it was run on a scratch repository per stack (Python 3.14 via
  uv, .NET SDK 10.0.102, Node 22.22 with pnpm 11.3); the CI workflows and SonarQube steps were
  not.

- **The briefing sizes and the anatomy sheet are current again.** The sizes the README, the
  `okl_check` tool description and the anatomy sheet quote were measured before the second
  tier's later fix (#299: a twelfth listed lesson and the trimmed note) and before the briefing
  marked lessons *UNCHECKED*; each added about half of the growth. Re-measured (`briefing-size-20261102-0123.json`), a full briefing
  is ~1,580 tokens, up from ~1,390, and the action list at `--limit 3` ~400, up from ~350. The
  median on real prompts (~720) counts the selection without the briefing's marks, and the
  docs now say so; the anatomy sheet's worked example is re-captured, and three of its lines
  that said something was not yet measured now say what was. The anatomy sheet says no model runs until you turn one on, explains the *UNCHECKED* mark, and lists
  drift's measured limit under "Where it breaks".

- **The briefing marks the lessons no check backs** (#222). Only lessons whose governed files
  are in the checkout were marked (*STALE*, *UNVERIFIED*, *UNPROVEN*), so every other lesson
  was briefed exactly like a proven one. In okl's own store that was 139 of 155. A lesson that
  governs no files here, and was never verified or carries a stamp with no `okl verify` run
  behind it, is now marked *UNCHECKED*, in the full briefing and the one-line tier; one that
  governs files here keeps drift's *UNVERIFIED* or *UNPROVEN*. One line under the
  briefing says how many there are, the compact briefing says once what the mark means, and the
  person's line counts them. The test is the one the CI gate applies to a stamp. Warnings
  (retractions, retired identifiers) and tag declarations are not marked, and the one-line tier
  carries no drift marks, so it costs no git call. `okl metric`'s "checked" now uses the same
  test, so a stored check with no `okl verify` run behind it no longer counts as one.
- **`okl warm stop` and `okl warm status` no longer misread a running server, and a stop stays**
  (#320). Both waited the half second a prompt allows, so a server busy for longer, embedding a
  batch for `okl warm index`, read as not running, and a stop it obeyed said none had answered;
  a command a person runs now waits up to 5 s. The stop also left its "stays off" record before
  sending the request, and the server reads that record too, so one that saw it first exited
  without reading the request; the request now goes first and the record after it. And the
  server okl starts in the background ran `okl warm serve`, which undoes a stop as a person's own
  `okl warm serve` should, so a prompt that found no server just as a stop landed could bring it
  back for good; that server now keeps the stop.
- **The watched lessons check what they claim** (#318, REPORT §4ah). §4af broke them on purpose
  and drift caught 14 of 36 breaks: lessons watched one file of a claim that spans several, and
  checks read one record, one default or one heading. Five checks now read what their lesson
  claims (scripts in `ci/`), four lessons govern what their claim depends on, and four whose check
  CI already runs no longer govern files. Over the history since the snapshot began, that is
  fewer lesson re-checks (766 against 828 per merge, 1,561 against 1,610 per commit), and five
  more of 148 merges that re-verify anything. The label check added 24 Claude Code labels in 13
  docs, and SEEDING.md no longer says `/seed-from-codebase` comes with any agent. In the registered
  re-run, drift caught 16 of 24 judged breaks of the same nine lessons, where §4af caught 8 of 22. The
  judge gave no verdict on 11 of its 54 patches, over the 20% the rule allows, so no rate is
  quoted, and drift stays described as a prompt to re-check.

## 0.10.0

**Upgrading: run `okl seed --refresh`, then `/triggers`.** The briefing now reads each lesson's
*triggers* (below). `okl seed --refresh` gives the lessons your store already took from the
bundled packs their triggers (the packs carry 1,730), and `/triggers` drafts them for the lessons
you recorded, which are found far less often without them (REPORT §4x). On an agent other than
Claude Code, `okl triggers` lists the lessons that need them. okl's one-line description is now its thesis: "Keeps your coding agent
true to your rules, specs and docs. Keeps them true to the code. Keeps learning as you build."
([docs/THESIS.md](docs/THESIS.md)).

The briefing now shows in full what clears a line set on real prompts that should get
nothing, read over write-time *triggers*, and names everything else that matched in a line
each, instead of showing up to twelve lessons by the word floor. The line was measured on a
benchmark built to decide (REPORT §4w; the design and its evidence:
[docs/RETRIEVAL.md](docs/RETRIEVAL.md)):

- held-out recall rose from 74.4% to 90.0%;
- lessons briefed per query fell from 11.8 to 4.7;
- prompts with no subject that got a briefing fell from 149 of 268 to 9;
- on prompts a person typed, against a real store of recorded lessons (REPORT §4x and §4y,
  held out), the line alone surfaced about a third of the applying lessons the floor did. So
  the default names the rest: it reaches 102 of the 115 applying lessons any version found,
  against the floor's 90. It shows 1.8 lessons a prompt in full instead of 7.7, 17.8% of which
  apply against 9.8%, and costs a median of 721 tokens a prompt against 1,424.

- **Two tiers are the default** (#291, REPORT §4y). A lesson is shown in full when its title,
  symptom, aliases and triggers hold three of the task's subject words, or two nearly as rare
  as a word in one record; at most five are. Everything else that matched (what cleared the
  line past five, and what the word floor keeps) is listed under "Also matched", one line each:
  id, title and the start of the fix, up to `--limit`. The agent reads any of them with `okl
  show <id>`. A listed lesson is not logged as briefed. A message a harness wrote (a task
  notification, a sub-agent's report) is briefed nothing, under every decision.
  `--decision calibrated` gives the first tier alone; `--decision floor` shows every match in
  full. `OKL_DECISION` or `"decision"` in `.okl/config.json` sets either for every check.
- **Lessons carry `triggers`**: whole phrasings of the moments a lesson applies, the request or
  error that led to it first. Set them with:
  - `okl record --trigger "..."` (repeatable);
  - `okl update <id> --trigger "..."` (an empty value clears them);
  - `okl_record` and `okl_update` over MCP;
  - a `triggers` list in a pack.

  `okl show` lists them. The bundled packs carry 1,730. `okl record` without one says on
  stderr what triggers do; the Stop hook, `/record` and the encoding-loop skill ask for them.
- **Upgrading: run `okl seed --refresh`, then `/triggers`.** `okl seed --refresh` brings the
  bundled packs' triggers into a store seeded before them, without importing the rest of each
  pack, and keeps what you added to those lessons (#214, below). Lessons you recorded have no triggers until you add them, and the default briefs them
  only when a prompt shares three words with their title, symptom or aliases. On a real store
  it found 3 of 55 applying recorded lessons that way (REPORT §4x). `/triggers` drafts them
  (`okl triggers` lists them; `okl update <id> --trigger "..."` adds one by hand). Until both
  are done, the hook's line says so.
- **`okl warm`, a local model that briefs by meaning too** (#293, REPORT §4z). `okl warm
  start` keeps EmbeddingGemma-300m (int8) loaded in a local process, `okl warm index` embeds a
  store's lessons, and from then on a check (or `--warm on`) adds 8 times a
  lesson's best cosine with the prompt to the line's score. On real held-out prompts it showed
  46 applying lessons in full against 38, at 23.0% precision against 17.8%, adding a median of
  114 ms to a prompt. It holds about 1.6 GB of memory from startup (it runs one inference before
  it serves), above the bound set before measuring, so by default it runs only for a local store
  you have indexed; an indexed shared database can use it with `"warm": true`. It applies to
  checks okl runs locally under the calibrated and tiered decisions: not to `--decision floor`,
  and not through a shared service, which answers with `warm_unavailable`. `"warm": false` or
  `OKL_WARM=0` turns it off, `okl warm stop` keeps it off until `okl warm start`, `index` or
  `serve`, and a store never indexed is briefed as before. The `warm` extra installs it.
- **`okl triggers` and `/triggers`.** `okl triggers` lists a store's own advice lessons that
  have no triggers. `/triggers` (Claude Code) drafts ten for each from the lesson itself and
  applies them once you confirm. Under the default and calibrated decisions, the hook's line
  names how many of a store's own lessons lack triggers once there are three or more. One or
  two are not named, and the floor decision does not count them, so a quiet line does not mean every
  lesson has triggers: `okl triggers` lists them all. On a real store, giving recorded lessons
  triggers raised what the briefing found (REPORT §4x).
- **Briefing size.** On real prompts the median briefing is 721 tokens, against 1,424 under the
  floor (REPORT §4y). On one representative task it is about 1,390 tokens, against 730 for the
  first tier alone and 1,730 under the floor's twelve
  ([receipt](evals/results/briefing-size-20261027-0132.json)). The action list (`--format
  actions`, `--compact`) carries the one-line entries too: about 350 tokens at `--limit 3`.
  On a prompt that asks for no work, the second tier names something about as often as the
  floor briefed.
- **Three behaviours that change with the default:**
  - a gate that catches a briefed defect is shown in full only when it clears the line itself;
    otherwise it can be named in a line (the floor keeps it);
  - `--hybrid`: a record found by meaning alone is shown in full only under `--decision
    floor`; under the default it can be named in a line;
  - what the cap of five cuts is named in a line, and `dropped_by_cutoff` counts what the
    second tier's limit cut.
- **A retrieval benchmark, `evals/bench/`.** It covers the seed corpus, 519 generated queries
  and real prompts kept local, with a split held out until the choice was written down. Every
  alternative measured on it is in REPORT §4w, the ones that lost included: two current
  cross-encoder rerankers as the decision, five embedding models and two late-interaction
  models.
- **`okl seed` keeps what a pack leaves out, and never stamps a lesson** (#214). A re-seed
  rewrote every field and blanked those the pack does not set, so `files` and triggers added
  with `okl update` went, and with the files their proof, leaving drift nothing to check. After
  a re-seed that changed a lesson's files, the next one also dropped its stored check. Now the
  pack owns what it says, a field it sets empty (`"files": ""`) is cleared, and its silence keeps
  the store's value, a status included; the stored check stays while the files do; and a pack's `"verified": true` stamps only a lesson new to the store.
- **The drift snapshot refuses to lose rules** (#213). The store is per clone, so a teammate's
  `okl verify` rewrote `okl-drift.json` without the rules held only by another clone, and they
  left CI's gate unannounced; a worktree with no `.okl/config.json` wrote one for a repo named
  after its folder. Every refresh now compares with the committed snapshot and refuses to drop
  a rule this store does not hold, or to change its repo, naming them; a committed snapshot it
  cannot read is refused too, not read as none. Retiring a lesson still
  takes it out. `okl export --drift --allow-shrink` writes it anyway.
- **The okl MCP server starts without your shell's PATH** (#206). `.mcp.json` named a bare
  `okl`, so a Claude Code session launched from an IDE had no okl tools ("Executable not found
  in $PATH: okl") while its hooks worked. The server now starts through
  `.claude/hooks/okl-mcp.sh`, which finds okl as the hooks do, from the path `okl init` pinned;
  the plugin starts its copy. Re-run `okl init` to upgrade an existing `.mcp.json`.
- **The person's line says what the tiered default did.** It said "4 more listed by title" about
  a list only the agent sees; it says "4 related listed for the agent". With nothing in full, it
  no longer calls candidates below the line "weak matches on a single word", the floor's words.
- **The pipeline diagrams fit their page.** The semantic-arm diagram ran its title, subtitle and
  stage 6 heading past the right edge, and every stage's count sat against its text. The
  generator now estimates each line's width and refuses one that would not fit, and a test
  draws that layout where the embedding model is absent, as in CI.
- **Stemming, measured and not adopted** (REPORT §4ac, §4ad). With Porter stemming in the
  full-text index and in the line's words, the benchmark's held-out recall rose from 90.0% to
  94.4%, each arm's line set for the same 5% rate on prompts with no subject. Built into the
  product and measured on real prompts, it named 17.5% more lessons a prompt with the warm
  model on, past the pre-registered 15%, and showed fewer in full without it, so the default
  stays unstemmed. It stays as a setting, off (`store.FTS_TOKENIZE`): a store whose index was
  built with another tokenizer rebuilds it once when opened. A rebuild that fails, for instance
  kept waiting past the timeout by another writer, now fails the open and is retried by the
  next. Before, the store fell back to plain substring search, which cannot see tags.
- **The README's headline is now the thesis,** and the thesis has its own page (#317). The new
  headline reads "Keeps your coding agent true to your rules, specs and docs. Keeps them true to
  the code. Keeps learning as you build." [docs/THESIS.md](docs/THESIS.md) says which parts of that claim hold today and
  which are still direction, gives the measured baseline with each receipt, and records how the
  claim has changed. A test fails when the README's headline and the page's claim stop matching.
  The overview and anatomy sheets in `docs/overview/` carry the claim too, re-rendered, and so
  do PyPI's description, the MCP Registry's (shortened to its 100-character limit), the
  plugin's and `okl --help`.
- **Drift is described as what it measured to be: a prompt to re-check.** In REPORT §4af it
  caught 14 of the 36 breaks a judge confirmed among 52 patches written to break the lessons it
  watched, and most of the misses changed a file one step from the ones the lesson watched. The README says so, and the docs no longer call
  drift detection. #318 widens the lessons it missed.

## 0.9.0

okl now needs Python 3.11 or newer: 3.10 is past end of life, and no filelock or pillow
release that installs on it is free of the advisories open against it (0.8.9 stays
installable there). The relevance floor weighs a one-word match by how common the word is,
which refuses three of the six no-match prompts instead of one at no recall cost; `okl recap
--report` says how a session went; `okl seed --refresh` takes a pack's newer lessons without
the rest of the pack; the reranker's model leaves the system temp directory; and a
check-time model load stays offline after an online one in the same process.

- **okl needs Python 3.11 or newer** (#285). Python 3.10 reached end of life on 2026-10-01, and the libraries the `hybrid` and `rerank` extras pull in have moved on: no release of filelock or pillow that installs on 3.10 is free of the advisories open against it (filelock 4.1.0 has six, one high; pillow 12.3.0 has twelve, one critical), and the fixes need 3.11. On 3.10, pip keeps installing 0.8.9, the last release for it. The files okl copies into a repo still run on 3.10, since they run on that repo's Python. For contributors: CI drops its 3.10 job, adds 3.15 (released 2026-10-09), and checks that `uv.lock` matches `pyproject.toml` (it had drifted for weeks, which is where the alerts came from), and Dependabot now updates both through its `uv` ecosystem.
- **The relevance floor weighs a one-word match by how common the word is** (#277, REPORT §4v). A record that shares one word with the task in its title or symptom is briefed on that word only when at most one record in twenty carries it; a word in five or fewer records always counts, so a small store keeps the old rule; two shared words and a one-word alias admit as before. Measured by the probe at one commit against the control: no recall row moved (held-out, authored or the probe's own) and three of the six no-match prompts are now refused at a three-lesson budget, where one was ("give me a doc for that too" 11 → 2, the search prompt 12 → 6). The share is a scan of the store per check, 12 ms at 323 records. The pipeline diagrams and the README's floor sentence name the rule; `evals/common_word_grid.py` is the selection grid and `evals/probe_rephrase.py --common-share` the probe's switch.
- **`okl recap --report`: how a session went** (#279). From the local store's own logs and git, over a window (`--since` as ISO 8601 or `90m`, `6h`, `2d`; otherwise the transcript's start, otherwise a day): prompts briefed and the lessons shown most, lessons shown while stale, lessons recorded and retired with their reasons, check runs with every failure named, commits, the lessons that govern files changed in the window, and what is stale now. Markdown by default, `--format json` for scripts. It says what it does not cover yet: corrections made with `okl update`, which carry no timestamp, and anything a shared service logged. 0.4 s on this repo's store.
- **`okl seed --refresh`: pick up a pack's newer lessons without taking the rest of the pack.** A store that was seeded with the starter subset could not receive the symptoms and aliases the packs gained (REPORT §4o, §4p) except by importing whole packs, which pours a .NET or geospatial pack into a Python repo. `--refresh` re-imports only the records the store already holds, from the packs they came from, keeps their verification as every re-seed does, writes an edge only when both ends were refreshed, finds the bundled packs from the store's own seed ids when no path is given, and names the packs it was seeded from that are not bundled (a repo's own file) so they can be passed by path.
- **Two retrieval follow-ups measured, nothing changed in behaviour** (REPORT §4u). The admission rule §4t proposed for the reranker (first-stage cosine and second-stage rank together) is settled on the selection set: no line admits a lifted lesson without admitting chat filler (`evals/admission_grid.py`). The floor's two-word rule for a candidate only the semantic arm returned was pre-registered and measured: it admits the one lesson it was built for and the cutoff still drops it behind fifteen kept records, so the knob (`core.SEMANTIC_WORD_FLOOR`) ships at None, beside `core.FETCH_MULTIPLIER` and `evals/window_grid.py`, which found both neutral on the selection set. The probe gains `--semantic-words`. The next retrieval question is the order among kept records, not the floor.
- **The reranker's model is cached under the cache home, not the system temp directory.** fastembed's default cache is `$TMPDIR/fastembed_cache`, which macOS prunes on its own schedule, so a model that loaded offline one day was "not cached" the next and `okl check --rerank` fell back to the first-stage order. `okl embed` now fetches it to `$XDG_CACHE_HOME/okl/models` (`~/.cache/okl/models`), or to `FASTEMBED_CACHE_PATH` when that is set. The embedder is unaffected (model2vec reads the Hugging Face hub cache). Run `okl embed` once online after upgrading; the old copy in the temp directory is not read.
- **A check-time model load stays offline after an online one in the same process** (#290). huggingface_hub reads `HF_HUB_OFFLINE` once, at import, so in a process whose first load was online (`okl embed` fetching the reranker), later loads that set the variable still went to the network first: twelve connection attempts before the cache answered, and a test suite that stalled for minutes when the network was slow. The CLI was unaffected, since each command is its own process. okl's offline switch now sets huggingface_hub's own constant beside the variable and restores both, honouring `TRANSFORMERS_OFFLINE` as the library does.

## 0.8.9

The retrieval work since 0.8.8, each step measured and most of it shipped off: a relevance
floor before the cutoff, a symptom and aliases on every advice record, an optional semantic
arm, and three arms that stay experiments (an index of every lesson, the near misses, a
cross-encoder second stage); hygiene metrics; the measured claims re-checked against their
receipts; the short README with the essays in `docs/`.

- **A cross-encoder second stage, measured and shipped off** (#258, REPORT §4t). `okl check --rerank` runs a local ONNX cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`, installed with the new `rerank` extra, cached once by `okl embed`) over the first 24 candidates (fused when `--hybrid` is on) on each record's title, symptom and aliases, and reorders them before the gates; `"rerank": true` in the config or `OKL_RERANK=1` turns it on for every check, the service's check request carries it, each briefed record carries its `rerank_score`, and without the extra or the model the first-stage order stands and the JSON says why. The model was chosen from five local cross-encoders, and the static embedder kept against five contextual ones, on a selection set that is not the held-out set (receipts `rerank-select-20261023.txt`, `embedder-select-20261023.txt`). Measured by the probe at one commit against one store: one more held-out paraphrase of eight and one held-out bug report fewer, one of the probe's own tickets fewer, the precision prompts' counts unchanged, about 0.5 s a check with the model loaded. The pre-registered falsifier fired, so the stage ships as an experiment flag, off. The probe gains `--rerank` and prints the median check latency; `evals/rerank_select.py`, `evals/rerank_spike.py` and `evals/embedder_select.py` are the selection scripts.
- **`okl check --near-misses`**: the records that matched the task and were left out, by the floor or the cutoff, as id and title, at most twelve lines. Off by default. The pre-flight in REPORT §4s showed it could name the governing lesson in 3 of the 10 held-out tasks the briefing misses, on tasks where the briefed arm already reproduced nothing, and that the other 7 are not in the full-text candidate window at all; so no live run, and the harness's `nearmiss` arm stays for a later instrument.
- **The index arm, as an experiment** (#258, REPORT §4r). `okl check --index` appends every other live lesson in scope as id and title with one line telling the agent to `okl show` a relevant one before writing code; the service and client carry the flag. The A/B harness gains `--arms baseline,briefed,indexed`, a `GENERATOR_TOOLS` setting that lets `claude -p` run `okl show` through a logging shim, per-sample fetch records in the receipt, and `evals/heldout_tasks.jsonl` (24 blind rephrasings as harness tasks). Measured (REPORT §4r, receipt `ab-20261023-1303`): given about 300 titles and an instruction to read a relevant one, the agent fetched the governing lesson once in 71 samples, so the arm stays an experiment and the hook gains no index; the harness pieces stay for the next variant. Pre-flight now gates the task file the run executes, and the fetch log counts only a successful `okl show`. The `doc-init-flags` rule's check is `ci/check-init-flags.py`, which also reads the guide's prose.
- **An optional semantic arm beside the full-text search, measured and not made the default** (#258, step 3). `okl embed` writes one vector per record from a local static embedding model (`minishlab/potion-retrieval-32M`, installed with the new `hybrid` extra, downloaded once); `okl check --hybrid` fuses the nearest records with the full-text candidates (`linear`, a convex combination, or `rrf`), and a candidate whose cosine reaches 0.40 passes the relevance floor by meaning; `"hybrid": "linear"` in the config or `OKL_HYBRID` turns it on for every check. At check time the model loads from the local cache only, so a hook never reaches the network, and without the extra, the model or the vectors the briefing is the full-text one and the JSON says why. Measured with no paid model call (REPORT §4q): one more held-out paraphrase of eight found, nothing on tickets or bug reports, one record more on two of six short prompts, 0.8 s per prompt for the model load; a first pass at a 0.25 line and with any semantic candidate subject to the word rules is recorded and was revised. The vector search is a numpy matrix product (3 ms at 50,000 records); the ADR carries the amendment and the next tier. New: `evals/hybrid_grid.py` and its receipt, `evals/probe_rephrase.py --hybrid`.
- **Lessons carry `aliases`: the words a developer uses when one bites** (#258, the second vectorless arm). A record may carry a "; "-separated list of phrases ("logged out on refresh; session lost"), indexed with the symptom at its weight in SQLite and Postgres (an older store rebuilds its index once on open); its words count toward the relevance floor's two shared words, and a one-word alias matched whole counts as the record's subject. `okl record --alias` (repeatable), `okl update --alias` (an empty value clears), `okl show`, the MCP tools, the service and seed packs (a JSON list) carry the field. All 136 org-scoped Rules, Defects and Gates in the seed packs gained two to eight aliases, written from each record's own content. Measured with no model (REPORT §4p): on a held-out set of 24 rephrasings written blind from the eval tasks, ticket 6→7, paraphrase 2→3, bug report 5→5 of 8; the probe's own bug-report row 3→8 and paraphrase 0→1 (sentences the author had read); the six short precision prompts unchanged on seeded stores; every governing lesson kept. A first pass in which any alias word counted as a record's subject answered a short prompt with twelve records again and was revised before shipping. New: `evals/compare_seed_briefings.py` (two seed trees, eight briefings, held-out recall and precision before and after), `evals/heldout_variants.json`, `evals/probe_prompts.json`.
- **The measured claims match every committed receipt, after an independent verification (2026-10-22).** The README and REPORT §2b put the noise floor at 21 points or more (two runs of §4m's instrument; 26 points across the §4j boundary), where both still said 17; two tasks, not three, have never reproduced unbriefed, and the rate limiter's counts are quoted from the receipts (1 of 41 unbriefed, 2 of 44 briefed), with a test that recomputes the sentence. REPORT §5 finding 7 recuts its pool to the seven runs through §4h (68 of 163 against 11 of 164, the same 42% against 7%), reports §4i's run beside it with the eight-run figure the launch posts quoted, since §4i pre-registered the layout change as a new series, and names the three smoke receipts outside the pool; the README, the anatomy sheet and the docs quote the seven-run pool; §4n says what its identity test covers. `evals/preflight.py` reads `OKL_BRIEF_INTERESTS` as the harness does, so the gate checks the briefing the run will use (receipts 1323 through 2254 ran filtered past an unfiltered gate, with react_fetch's rule absent from the arm), with a test. `docs/RELATED-WORK.md` gives ContextCov its fourth, model-judged module, states Memory Transfer Learning's trajectory finding as the paper does, and scopes its "leaves open" claims to the seven papers read (#264).
- **The A/B harness refuses a run whose working tree moved.** It records HEAD when a run starts and again when it writes the receipt; a difference marks the receipt `working_tree_moved` and not usable, with both commits named, because the briefed arm renders from the checkout and a branch switch mid-run briefs the later samples with other code (REPORT §4o).
- **Every advice record gets a symptom, and `okl seed` says when one is missing** (#258, step 2). A prompt that describes what went wrong finds a lesson through its symptom; twenty org Rules, Defects and Gates in the seed packs had none and were reachable only by a prompt that used their title's words. Each now has one, written in the words a developer would use when it bites. `okl seed` prints one line per file naming the records that lack a symptom (the same hygiene pass that warns on trace-shaped and over-scoped records), and the load-your-rules guide carries the authoring rule.
- **A relevance floor before the top-12 cutoff** (#257). The search is an OR of the task's subject words, so a short or generic prompt used to fill every slot with records sharing one word with it. A record is now briefed only when it shares two subject words with the task, or one that is in its title or symptom, or one when the task has only one word; a record below the floor stays when it links one step to a kept one. What the floor left out is counted (`weak_matches`), each briefed record names its `matched_terms` in the JSON, and both the briefing and the hook's one-line notice say when nothing matched closely. The pipeline diagram gains the stage.
- **Hygiene: stale-use and over-scope, reported and warned about** (#252, #255). The exposure log now keeps which briefed lessons the briefing marked as changed since their last check (a new `drifted_ids` column; older rows read as none), and the client logs after the drift marks rather than before. `okl metric` gains a hygiene block: stale-use (briefings that included such a lesson, over the briefings logged) and over-scope (live org lessons whose title, symptom or fix names one repository's world), each with its denominator and the lessons it flags, plus a count of trace-shaped org lessons; `--format json` carries it, and the service serves it at `/metric/hygiene`. `okl seed` prints the same two findings as warnings before importing, and `--strict` exits 2 instead, for CI on a ledger repo. One detector module (`okl.hygiene`) feeds both, so the metric and the warning cannot disagree.
- Docs: `docs/RELATED-WORK.md`, a dated page with one row per 2026 paper on memory for coding agents: what each measured, with figures read from the PDFs, and where okl stands beside it. Linked from the README's "How okl differs" section. Products stay out of it on purpose.
- **The README is a short version again, and says what okl is in its readers' terms.** It
  opens with the install line and the measured figure, puts a what-goes-wrong-and-what-catches-it
  table and a which-agent-which-part table in text (the six cards used to live only inside the
  overview image), states how okl differs in four lines, and ends with questions. The essays
  moved to `docs/` with their content intact: where this sits, verification, design choices,
  costs and knobs, what `okl init` writes, every command, subagents, seeding, the scaffold and
  the shared service. One noun throughout: a lesson. Every sentence a test or a drift rule
  pins (the corpus count, the token costs and their receipt, the reproduced-defect list, the
  install line, the init flags) is unchanged.
- **okl describes itself as verified memory for coding agents, and the loop that keeps it
  true (#235)**: the README headline, the PyPI and MCP Registry descriptions, the plugin and
  CLI descriptions, and the overview and anatomy sheets, which are re-rendered.
  `docs/overview/render_linkedin.py` is the recipe for the 4:5 feed cut of the anatomy.

## 0.8.8

No change to what okl does; this release carries the README to PyPI.

- **The README, the overview and a new anatomy sheet say what okl is for: load your
  rules, hold your agent to them, keep learning as you build (#208, #210).** The overview
  no longer claims more than the code does: a stamp with no run behind it is unproven
  rather than refused, and the briefing before every task is labelled as Claude Code's.
  The anatomy sheet follows one lesson all the way round in okl's own output.
- **A guide to loading the rules, ADRs, standards and specs a team already has (#211).**
  `docs/LOAD-YOUR-RULES.md` covers the import, proving the lessons that govern code,
  keeping them in step with their source docs, teams, and keeping docs and comments
  current, including what okl does not do yet. The README names `/seed-from-docs`.
- **The pipeline diagram traces the query `okl check` runs (#209).** It had searched the
  raw task sentence since 0.8.6 moved the briefing to the task's subject words, so its
  counts were not the briefing's. The older Excalidraw diagram is retired.
- **The pooled figure the launch posts quote is in REPORT §5, finding 7 (#208)**, with a
  test that recomputes it from its eight receipts.

## 0.8.7

- **A new repo's pushes get a note, not an error (#204).** Until a lesson governs a file,
  the drift gate has nothing to check, and the pre-push hook printed "NOTHING CHECKED" and
  "DRIFT NOT CHECKED" on every push, which read like a failure. It now says there is nothing
  to gate yet and how to start. A missing or unreadable store still gets the loud warning,
  and `okl drift --gate` and CI are unchanged. Re-run `okl init` to refresh the hook.

- **`okl init` names all six MCP tools.** It said the server offers okl_check, okl_record
  and okl_search; since 0.8.3 it also has okl_get, okl_update and okl_retire. Found by a
  fresh install of 0.8.6 from PyPI.

- **The README leads with what okl is.** Its first screen says "Guardrails and a learning
  loop for AI coding agents" and shows the one-page overview, which sat under "How it
  works", about 370 lines down.

## 0.8.6

- **A prompt with no text briefs nothing.** An image or a file sent alone reached the prompt
  hook as an empty prompt, and the hook briefed the last commit's subject instead: twelve
  lessons about unrelated work. The hook now says there is nothing to brief on, to the
  agent and the person, without asking okl (an okl before this release answers an empty
  task with every lesson). `OKL_TASK` still overrides, and a run with no prompt event at
  all keeps the last-resort task.

- **A prompt with no subject is no longer briefed (okl review R7, #178).** Every word of a
  prompt was OR-ed into the briefing's search, so "ok go", "do it" or "what about this one?"
  matched enough of a store to fill the 12-lesson cap. The briefing now searches on the
  prompt's subject words: single characters and a curated list of function words and chat
  filler are left out, each term counts once, at most 40 are used, and a prompt with no term
  of three or more characters briefs nothing. Short subject tokens such as `id`, `ci` and
  `db`, and `get`, are kept, and so is a filler word inside a dotted name, so "Next.js" still
  briefs. `okl search` is unchanged. An empty prompt also no longer falls
  through to a search that matched every lesson.
- **A precision check for the briefing (okl review R8, #179).** `evals/precision.py` scores 30
  filler prompts on a store built only from the seed packs git tracks, and fails when one
  briefs more than 3 lessons: before this change 18 did, 12 of them at the cap; now none.
  It also reports which lessons take the most slots. REPORT §4l pre-registers the A/B run
  this retrieval change needs before it ships.

- **A one-page overview at the top of "How it works".** Guardrails and a learning loop on one
  page, in light and dark, rendered from `docs/overview/okl-overview.html`; the detailed
  diagram stays below it. `ci/check-diagram-figures.sh` now reads HTML diagram sources too.

- **The README's comparison credits the neighbours that do invalidate.** It said mem0, Zep,
  Letta and Cognee let memories accumulate; Zep closes a contradicted fact on a timeline and
  mem0's model updates or deletes one. Utopia, an enterprise bitemporal knowledge graph, is
  added. What none of them does is tie a memory to your code, which is the row's point.

- **The A/B judge reads the whole submission (#182).** It read only the first 8,000
  characters, so a long submission reached it cut off mid-line: §4l lost a 15,585-character
  sample the judge called no code. It now reads up to 40,000 characters, a longer submission
  is unevaluable rather than judged on a cut copy, and each receipt records the window.
  REPORT §4m pre-registers the change of instrument.

## 0.8.5

- **The Stop question names the lessons the session touched (okl review R4, first slice).**
  It asked once, generically, whether the session learned anything, and told the agent
  how to update or retire a lesson but never which ones to look at, so lessons were added
  and almost never corrected. A new `okl recap --transcript <path>` lists up to five
  lessons the session was briefed on most often, read from the prompt hook's context in a
  Claude Code transcript, and up to five whose governed files the session changed
  (uncommitted, or committed since it began), with the command for each case: retire,
  update, re-verify, or say it was irrelevant. The agent proposes a change in one line and
  makes it once the person agrees. The Stop hook adds it to its question; with an okl too
  old to have `recap`, or a transcript it cannot read, the question is as before. It reads
  a 200 MB transcript in under a second.

## 0.8.4

- **Every run of a lesson's check is kept, pass or fail (okl review R3, first slice).** The
  stamp keeps only a lesson's last pass, so a check that failed, the run that caught a
  change, left nothing but a line on stderr, and a check that has caught regressions looked
  the same as one that never failed. `okl verify`, and `okl reverify` through it, now keeps
  each run (command, expected signal, outcome, commit) in a new `check_run` table: its own
  table, so an older okl rewriting a lesson's row cannot lose it. `okl show` prints how
  often the check passed and failed and its last failure; `okl_get` returns the latest
  runs and the counts. A shared service gets `POST /check-run`; against an older service,
  or if the write fails, verify warns that the run was not logged and its result stands.

- **Every unbriefed prompt now says so (okl review R21).** `OKL_OFFLINE=1` let a prompt
  through when okl could not run, with a line on stderr that neither the agent nor, in
  most views, the person ever saw: the agent started the task as if a check had found
  nothing. The prompt hook now hands the agent a notice that it was not briefed, with okl's
  reason and that the absence of a briefing is not a clean check, and shows the person one
  line saying the same. Without `OKL_OFFLINE`, a prompt okl cannot brief is still blocked.

- **A pinned okl that cannot start no longer blocks a prompt another okl could brief
  (#152).** A venv `okl` whose python was removed, by a Homebrew upgrade for example, still
  exists and is executable, so the hooks accepted the pin and the prompt hook blocked on its
  exit 126 even with a working okl on `PATH`. When a command fails to start within 2 s, the
  prompt hook now moves on to the next layer (`OKL_BIN`, then the pin, then `PATH`, then
  `python3 -m okl`), never running a command that already failed, and adds the one it
  passed over, with its fix, to the line you see. A command that ran and then exited 127,
  such as a `docker run` whose image lacks okl, is not run again: at three layers it could
  have taken the hook past Claude Code's 30 s limit. A working pin costs nothing extra;
  with nothing else to run, the block names the pin and says to re-run `okl init`.

- **A 200 that is not JSON is no answer, not a refusal (okl review R10).** Something other
  than okl can answer at the service's address with a web page: a proxy's sign-in page,
  or a web app on the port `OKL_SERVICE_URL` names. The client's JSON parse failed with a
  `ValueError`, which `okl check` reported as "OKL REFUSED THE CHECK" and the MCP tools as
  a refusal. It is now reported as unreachable, showing the start of what came back, and
  after a write it says MAYBE, since the service behind the page may have stored it.

- **The MCP `okl_record` tool says MAYBE RECORDED when a write may have landed.** It caught
  only `ValueError`, so a shared service that took the lesson and never answered reached
  the agent as an opaque tool error, and one that could not be reached did too.
  `okl_update` and `okl_retire` already said MAYBE. It now says the service may have
  stored the lesson, to look with `okl_search` before recording it again, and that
  recording it again with the same id is safe; a refused connection says NOT RECORDED.

- **The A/B harness no longer counts a sample with no code as a clean run (#164).** The judge
  now says whether the submission implemented the task at all. A plan, a description, a
  question or a refusal is unevaluable: a failure, kept out of both arms' denominators and
  counted toward the usability bar, with the code's length and an excerpt so the verdict
  can be audited. §4j's briefed `idor_endpoint` sample was a plan the harness scored clean.
  Receipts also record the model each alias resolved to (review item R12), and the harness
  refuses a judge that resolves to the generator's model under a different command string.
  REPORT §4k pre-registers the change of instrument.

## 0.8.3

- **Retiring a lesson is a verb, with a reason (okl review R2).** "Retracted" was the only
  way out, retracting meant re-recording (which wiped the lesson), and `okl check` never
  read SUPERSEDES, so a replaced lesson was briefed beside its replacement.
  - `okl retire <id> --reason "..."` (and the `okl_retire` MCP tool) keeps every field.
    Without a flag the lesson is wrong: status retracted, briefed as AVOID. `--by <new-id>`
    marks it superseded and writes `<new> SUPERSEDES <id>`: briefings leave it out before
    the cut, so it never takes a live lesson's slot, and print one line pointing to the
    replacement by id. `--obsolete` takes it out of briefings. A resolved defect is not
    retired and keeps briefing against its return.
  - The reason goes to a new `retirement` table rather than a column on the lesson, so an
    older okl rewriting the lesson's row cannot lose it. `okl show` and `okl_get` list a
    lesson's retirements.
  - Only `okl retire` changes a retirement: `okl update` and `okl record` refuse the retired
    statuses, and neither `okl seed` (eight bundled lessons say "live") nor `--replace`
    brings a retired lesson back.
  - A replacement must be live and visible wherever the lesson it replaces was, which also
    rules out a cycle. The pointer follows the latest replacement through a chain to a
    live one; a superseded lesson with no replacement this repo can see stays briefed.
    Retired lessons no longer use up the search's window. Retiring a lesson again with
    the same reason and replacement changes nothing once the first call has finished; a
    retry after a call that failed part-way finishes it without logging the reason twice.
  - Drift, the committed snapshot, the governs-nothing advisory and the briefing's STALE
    mark skip retired lessons, and `okl retire` on one that governs files refreshes
    `okl-drift.json` (the MCP tool cannot, so it says to run `okl export --drift`).
    Exposure metrics skip them too, and `okl dedup` recommends `okl retire --by` instead
    of a hand-written SUPERSEDES link `okl check` never read.
  - A shared service gets `POST /retire`.
  - Upgrade every okl that writes to a store before retiring lessons in it: an older
    okl's `seed` resets a retired status, and its `verify` refuses the new statuses.

- **Refining a lesson no longer wipes its proof (okl review R1).** Recording a lesson again
  with its `--id`, which the Stop hook, `/record` and the encoding-loop skill all taught as
  the way to refine one, replaced the whole row: its verification, its governed files and
  its creation date were lost, and it quietly left drift.
  - `okl update <id> --<field> ...` (and the `okl_update` MCP tool) changes only the fields
    given and keeps the rest, the proof and the first creation date included. Changing
    `--files` clears the stamp, because a check of other files proves nothing about these;
    it keeps the stored check, so `okl reverify` re-runs it, and refreshes `okl-drift.json`
    as `okl verify` does. An empty value clears an optional field, `--ttl-days ""` too.
    Updating a `seed:` lesson warns that the next `okl seed` restores the pack's text.
  - `okl record --id <existing>` is refused (exit 2), naming `okl update`; `--replace`
    (which needs `--id`) overwrites the lesson deliberately and keeps only its first
    creation date. The MCP `okl_record` tool does not offer `replace`: an agent is pointed
    at `okl_update`. `okl seed` still updates its own lessons in place, and now keeps their
    first creation date too.
  - `okl show <id>` (and `okl_get`) prints one lesson whole, with its proof.
  - Every briefed lesson carries its `[id]`, so an agent can act on a lesson it was just
    shown. That adds about 150 tokens to a full briefing on the bundled packs (~1,620 to
    ~1,770; receipts in `evals/results/`), and REPORT §4j registers it as a change of
    treatment for the A/B. Its run (2026-10-10, `ab-20261010-2314.json`) read 4/23 unbriefed against 0/23
    briefed (one briefed sample returned a plan, not code, and is not counted; #164): the ids are safe on the task set, and the unbriefed arm's own 26-point fall
    from §4i starts a new series. The layout pre-flight confirms no content was lost, and its
    summary line no longer prints a growth as "-5% smaller".
  - A shared service gets `POST /update` (a closed, typed body), `GET /node/{id}` (any id,
    `/` included; an unknown one is `{"node": null}`, so a 404 means an older service) and
    `replace` on `/record`. Its read-modify-write endpoints are serialised, since two
    concurrent updates lost a change without an error. A client recording an id against a
    service older than this refuses, instead of letting it overwrite: upgrade the service
    with the client. Every write now checks that text fields are text and `ttl_days` a
    whole number, so a wrong type is refused before it is stored. The client also closes
    every HTTP error response it catches: each holds its socket, and R1 made 400s and 404s
    routine, so the leak failed the Python 3.14 suite.
  - The Stop hook, `/record`, the skill, the README and the guide now teach `okl update`.
- **The MCP server reports okl's version (#159).** Its `initialize` reply carried an empty
  `serverInfo.version` on mcp 2.x and the SDK's own version on mcp 1.x, because okl passed
  none. It now passes the installed okl version on both, and a test reads it from a real
  `initialize` over stdio. The MCP build test also reads mcp 1.x's tool replies now, so it
  passes on both SDK majors as its docstring claims.
- **The Stop hook, the encoding-loop skill, CLAUDE.md and the README no longer say an org
  lesson reaches every repo.** By default each repo has its own store, so a lesson recorded
  with `--scope org` reaches another repo through a pack that repo loads. They now say
  that; `org` still means a lesson true in any repo.

## 0.8.2

- **A shared service that stalls, drops the connection or answers garbage now fails the
  briefing closed, in time.** The client translated a failure to connect, but not a
  service that accepted the connection and then never answered (a bare `TimeoutError`),
  hung up without replying (`ConnectionResetError`, `RemoteDisconnected`), or sent back
  something that is not HTTP or is cut off mid-reply (`BadStatusLine`, `IncompleteRead`,
  as from `OKL_SERVICE_URL` pointed at the wrong port): `okl check` died with a
  traceback and exit 1. Each try also waited 10 s, and the prompt hook tries three
  times, so a stalled service held the hook about 31 s; Claude Code cancels a
  UserPromptSubmit hook after 30 s and lets the prompt through, so the agent started
  with no briefing. All of these are now reported as unreachable (exit 2, with a reason
  naming the service and the cause), the timeout is 5 s, and the hook retries a failure
  that came back within 2 s, the store rebuild the retry exists for, but not one that
  took 3 s or more. The 5 s applies to each address a host resolves to and to each read,
  not to the whole call: a stall on one address blocks in about 5 s, and a dual-stack
  host whose firewall drops connections, which took 31.5 s even at 5 s a try, in about
  10 s. A DNS lookup that hangs is still bounded only by the resolver. A test reads the
  hook's retry rules and keeps its worst case under Claude Code's limit. **`okl record`
  and `okl verify` no longer say a write was lost when it may not have been:** these
  failures arrive after the request was sent, so the service may have stored it, and
  "NOT RECORDED" sent people to record the lesson again, as a second copy. They now say
  "MAYBE RECORDED" (search before recording again, or reuse `--id`) and that verifying
  again is safe.
- **Public claims about the A/B now match the receipts.** README, REPORT.md and a shipped
  seed comment named an IDOR, and once a React fetch, among the defects the A/B
  reproduced; those tasks never reproduced at baseline in any committed receipt. The
  defects that did are listed by name, the rate limiter's briefed-only reproductions are
  stated, spa_tokens is described as reduced (97% → 55%) rather than prevented, and the
  cross-model findings carry their single-run, cross-judge caveats. A shipped seed
  Decision quoted the quarantined 2026-07-17 figures as "Measured"; it now cites the
  committed series. Three tests hold these to the receipts.
- **`evals/layout_preflight.py` no longer counts its briefings as exposure.** It fetched one
  briefing per eval task through the normal client without `OKL_BRIEFING_LOG=0`, so each run
  wrote 8 rows of false exposure into the store `okl metric` reads. It now switches the log
  off, as the A/B harness does.

## 0.8.1

- **The Claude Code hooks run an okl whose path contains a space (#140).** Both hooks cut
  the path to okl at its first space, so an okl in a virtualenv under a project folder
  with a space in its name, or installed under a folder like `Application Support`, could
  not be run. With no other okl on `PATH`, the prompt hook then blocked every prompt,
  blaming a file that existed, and the Stop hook skipped its question without saying so.
  Both now keep the path whole, as the pre-push hook already did. A pinned
  `<python> -m okl` is used only if that python can still import okl, so a venv whose okl
  was uninstalled is skipped instead of run; with that form pinned, the check adds about
  60 ms to each prompt and each stop. **`OKL_BIN` and `okl_bin` now take only what
  `okl init` writes, as the pre-push hook already did: a path to okl, or
  `<python> -m okl`.** A launcher with arguments, such as `uv run okl`, used to be split
  into words and now is not; put it in a script and point `OKL_BIN` at that.
- **The Stop hook, `/record` and the encoding-loop skill no longer promise a gate a repo
  may not have.** They said a drift gate "goes red" when a lesson's code changes, which
  was false in a repo set up with `--no-git-hook` and no `--ci`. They now say what
  happens everywhere: the briefing and `okl drift` mark the lesson STALE until its check
  passes again, and a drift gate, where the repo has one, fails. The README and the guide
  said a lesson stays red "until someone re-runs" its check; they now say until it passes,
  since a failing re-run leaves it red, or until the code is put back as it was when it
  passed (drift compares content).

## 0.8.0

- **Drift is gated locally by default; the GitHub workflow is opt-in.** In a git repository
  `okl init` now installs the pre-push drift gate, not `.github/workflows/okl-verify.yml`.
  The workflow spends a private repo's Actions minutes and does nothing on another CI, so
  `--ci` adds it; `--no-git-hook` skips the hook, and with neither init says drift is gated
  nowhere. **Upgrading changes nothing for a repo that already has okl's workflow:** with
  no recorded choice, init keeps the workflow wherever it is installed and adds no hook.
  Both choices are recorded in `.okl/config.json`, so later runs give the same answer.
  **A repo with no okl workflow gets the hook on its next `okl init`.** Since #20 a lesson
  stamped without an observed check (a seed file's `"verified": true`, for one) is drift,
  so prove those lessons with `okl verify` first, or pass `--no-git-hook`, or the hook
  blocks the push. `--ci` installs the workflow *in place of* the hook; `--ci --git-hook`
  gives both. A hook an earlier `init` installed stays: `--no-git-hook` only stops init
  installing it, and `okl init --uninstall` removes it.
- **`okl scaffold` no longer installs okl's drift workflow.** It still stamped
  `okl-verify.yml` after the workflow became opt-in. Run in the order scaffold suggests
  (scaffold, then `okl init`), init found the workflow, recorded CI as on and installed no
  pre-push hook; run the other way round, init recorded no CI beside a workflow that then
  warned "Drift not checked" on every run. okl's drift gate is now `okl init`'s alone: the
  pre-push hook by default, the workflow with `--ci`. The method kit's own workflow,
  `method-gates.yml`, is unchanged. `okl init --ci --dry-run` also now gives the real reason
  it installs no hook (okl's workflow gates drift) instead of blaming a `--no-git-hook`
  nobody passed.
- **`okl verify` writes no `okl-drift.json` that nothing reads** (#114). Where init
  recorded no CI workflow, verify used to create the snapshot anyway, leaving an untracked
  file after every verify. It now writes none there unless a snapshot is already committed
  (another CI or a hook may gate on it), and says how to make the first one:
  `okl export --drift`, then commit it.
- **`okl init --git-hook` installs a pre-push drift gate** (#90), for a repo with no CI or
  one that would rather not spend Actions minutes on it. The hook runs `okl drift --gate`
  and blocks a push only on drift; when nothing could be checked (no store yet, no lesson
  governing a file, okl not found) it warns and lets the push through. It is installed
  where git runs hooks, so `core.hooksPath` (Husky) is honoured; a pre-push hook okl did
  not write is never replaced, even with `--force`, and init prints the line to add to it
  instead. A hooks directory outside the repo (a global `core.hooksPath`, a linked
  worktree) is refused. The choice is remembered like `--no-ci`; `okl doctor` reports the
  hook and `okl init --uninstall` removes it. A local hook is per-clone and
  `--no-verify` skips it, so on a team it complements a CI gate rather than replacing it.
- **A lesson last checked on another branch says so** (#126). One local store serves every
  branch, so a lesson verified on branch B carried B's commit when drift ran on branch A.
  If the governed files differed, drift reported it stale with dates that could
  contradict each other ("changed 10-07, after its last check on 10-08"). Now that drift
  hit, and the briefing's STALE mark, say the check ran on a commit outside this branch's
  history and name it. If the files still match, the check passed on the same content, so
  it is not drift, but its evidence depends on the other branch. `okl drift` lists those
  lessons below the report without changing the gate's exit code: content comparison is
  what lets a squash merge pass. `okl verify` and `okl export --drift`, which write the
  snapshot CI reads, warn about them, and `okl reverify` now re-checks them here.
- **A briefing no longer crashes on a lesson stamped without evidence.** Since #20, drift
  marks such a lesson in the briefing, but the mark had no verification date and the
  renderer read one (`KeyError: 'verified'`), so the briefing could not be printed. It now
  reads *UNPROVEN*, with the command that settles it.
- **`.okl/config.json` is owner-only when it holds the service token** (#98). `okl connect
  --token` stores the bearer credential there, and the file was written with default
  permissions (`-rw-r--r--` on macOS), so every local user could read it. It is now
  written to a new owner-only file (mode 0600) that replaces the old one, so even a reader
  who already had the old config open never sees the token. A config with no token keeps
  the default mode. On CI and shared machines, `OKL_TOKEN` in the environment
  is still the better place for the token.
- **A verification stamp with no observed check behind it is drift** (#20). `okl drift`
  read the store's `verified_at` alone, so a lesson stamped without evidence, such as a
  seeded record that declares `files`, cleared the gate exactly like one whose check had
  passed. The committed-snapshot path has refused that since #36; the live-store scan and
  the briefing's STALE marks now apply the same test. Such a lesson is reported as
  "stamped …, unverified", and `okl verify` with a real check clears it.
- **Re-running `okl init` keeps the repo's configured name.** It fell back to the folder's
  name, so a repo configured as `quartzose` in a folder named `Quartzose` was renamed on
  every re-run, and re-running init is how hook copies are upgraded. A rename detaches the
  repo's `repo:<name>` lessons. Now a plain re-run (and its `--dry-run`) keeps the name in
  this directory's own `.okl/config.json`; an explicit `--repo` still renames, and says
  which lessons stop briefing. A new repo nested inside another okl repo still takes its
  own folder's name.
- **okl logs which lessons each briefing showed, and `okl metric` reports it** (the first
  piece of #129). Every `okl check`, whether from the prompt hook, the CLI or MCP, appends
  the time, the repo and the ids of the lessons it showed; a shared service logs the
  briefings it answers. `okl metric` now adds how many briefings were logged and since
  when, the lessons this repo can be briefed that were never shown (oldest first, as
  candidates to review or retire), and those shown most with no stored check (candidates
  for one). Before anything is logged it says so instead of listing every lesson as
  unseen. No task or prompt text is stored. `OKL_BRIEFING_LOG=0` turns the log off; the
  eval harness sets it, so test runs do not count as exposure. A failed log write never
  costs the briefing.
- **`okl --version`** prints the installed release. A repo whose hooks run a pinned okl
  (`okl_bin` in `.okl/config.json`) had no way to ask which one it was.
- **Contributors:** the figures the docs quote are now tests (`tests/test_docs.py`). The
  corpus counts in README.md and CLAUDE.md must match `seed/`. Every briefing size in the
  README, the MCP `okl_check` description and the how-it-works diagram must match the one
  receipt the README cites, and that receipt must have measured today's corpus. Adding a
  seed lesson now fails CI until the sizes are measured again
  (`python3 evals/briefing_size.py`), which is what keeps "every bundled seed pack" true.

## 0.7.9

- **The prompt hook can send a smaller briefing, for a model with a small context window.**
  A full briefing is roughly 1,600 tokens on every prompt. Set `OKL_BRIEFING_COMPACT=1` and
  the hook sends only the action list (the new `okl check --compact`); set
  `OKL_BRIEFING_LIMIT=5` and it draws on five lessons instead of twelve. Both together come
  to about 380 tokens. A limit that is not a whole number above zero is ignored, and an okl
  too old for `--compact` briefs in full instead of blocking the prompt.
- **The briefing sizes the docs quote are measured, together, by `evals/briefing_size.py`.**
  The MCP `okl_check` description said the full briefing was ~2,300 tokens and the README
  said ~1,650; on today's 183 seed records it is ~1,620, and the action list is ~230 at
  `--limit 3` and ~810 at 12. The receipt is in `evals/results/`.
- **A withdrawn record of any type is briefed as withdrawn.** Only a retracted Claim was
  treated that way; a Decision or Rule with status `retracted` was still briefed as live
  guidance, a retracted Decision under "made on purpose; do not silently reverse". Now any
  retracted record is listed as "AVOID: … do not restate this as fact".
- **`okl verify <id>` without `--run` shows how to prove the lesson** (#115): the lesson, the
  files it covers, the tests that already mention them, and a ready-to-run, shell-quoted
  `okl verify` command. It stamps nothing and exits 2. `okl drift` and `okl reverify` say in
  plain words what to do next.
- **A Python canon: `okl seed python-canon`.** 22 lessons that translate the .NET packs'
  engineering rules to Python. Each one cites the sources that agree on it (PEPs 20, 257,
  544 and 735; the mypy, pytest and import-linter docs; Google's Python style guide; the
  Scientific Python development guide) and the okl change that adopted it. It covers the
  dependency rule as an import-linter contract, docstrings, type hints, size limits, strict
  pytest, errors, mocks, why `isinstance()` against a Protocol proves nothing about
  signatures, one composition root, value objects at seams, a contract test over every
  implementation, typing syntax by Python floor, choosing one type checker and one
  docstring format, and two dated defects. Nothing in it claims verification: verify each lesson against your own repo.
  `okl init` imports it when it creates a new, empty store in a Python repo; a repo whose
  store already holds lessons runs `okl seed python-canon`.
- **A command run where okl was never set up now refuses (exit 2) instead of writing to a
  stray `./okl.db`** (#117). `okl record` and `okl seed` used to exit 0 having saved their
  lessons where no hook, check or CI job looks, and `okl coverage` reported a clean zero.
  Every CLI command that needs a store now says so and stops, and `okl verify` refuses
  before running its check: run `okl init` first, or name a store with `OKL_DATABASE_URL`
  or `okl connect <url>`. Listing packs (`okl seed`) still works anywhere. `okl serve` still
  defaults to `./okl.db` when nothing names a store (#125).
- **A shared service answers an unknown link relation with a 400**, not a 500 the client
  reported as an outage (#119).
- **More "could not run" cases exit 2**, as the CLI's contract says: `okl seed <dir>` when the
  directory holds no packs, and `python -m okl.ownership --stamp` on a file it cannot read
  (it raised a traceback). The MCP `okl_check` tool reports a refused request (a 401, or no
  store named) as "OKL REFUSED THE CHECK" rather than a raw tool error.
- **`okl serve` and `okl mcp` without their extra exit 2** and name the install command
  (`observed-knowledge-ledger[service]` or `[mcp]`); they raised a traceback, and serve
  named a package that no longer exists.
- **The scaffolded eval runner exits 2 when it has no cases file**, as it already did for
  an empty one: nothing was measured either way.
- **okl closes its SQLite connections** (#116). Python 3.13 warns about every connection
  that is never closed, and okl opened one per command.
- **Tested on Python 3.10 to 3.14** (#116); CI had tested 3.12 alone. 3.10 reached end of
  life on 2026-10-01, and is still supported for now.
- **The shipped `okl-verify` workflow** recognises okl's own source checkout by
  `src/okl/__init__.py` instead of `src/okl/cli.py` (#120). Re-running `okl init` upgrades
  an installed copy you have not edited.
- **Contributors:** okl's own dev tools moved from the published `[dev]` extra to a PEP 735
  dependency group (#121). Install with `pip install -e . --group dev` (pip 25.1 or later)
  or `uv sync`.
- **Internals:** the CLI is now a package, `okl.cli`, with one module per command group
  (#120); `okl.cli:main` is unchanged. The MCP `okl_record` tool takes keyword arguments
  only, which is how MCP clients already call it (#118).

## 0.7.8

- **Re-seeding keeps a lesson's verification** (#110). `okl seed` replaced each row, so
  every re-seed re-stamped its lessons as verified now and wiped their evidence and
  commit. A repo that keeps its lessons in a seed file and re-seeds after an edit could
  therefore never drift, and its next drift snapshot carried stamps with no evidence. A
  re-seeded lesson now keeps its stamp, evidence and commit while its governed files are
  the same, and is cleared when they change. New lessons and `okl record` re-records
  behave as before.
- **`okl drift` names this repo's lessons whose files match nothing committed** (#109), beside the
  drift report and as `governs_nothing` in its JSON. Drift saw the deletion as the last
  change, so such a lesson watched nothing and nothing said so. Re-pointing it, dropping
  its files or retiring it is a decision, so the exit code is unchanged.
- **`okl init --no-ci`** skips the GitHub Actions workflow (#111), for a private repo that
  would pay for its minutes or one that runs another CI. The choice is recorded in
  `.okl/config.json`, so later runs keep it; `--ci` turns it back on, and `okl doctor`
  says when drift is not gated in CI.

## 0.7.7

- **The docs say what okl is not for** (#99): always-on rules and commands go in
  `CLAUDE.md` / `AGENTS.md`, procedures in a skill or runbook, style in a formatter or
  linter, open bugs in the issue tracker, secrets nowhere near the store. Everything with
  a symptom and a fix belongs in okl.
- **Drift compares the commit a check passed at, not the clock** (#102). `okl verify`
  records HEAD, and a rule has drifted when its governed files differ between that commit
  and HEAD. Comparing times missed a change committed in the same second as the check,
  since git keeps commit time to the second, and read a commit from a clock running ahead
  as a change the check never saw. A change and its revert no longer count either. The CI
  gate, `okl drift`, `okl reverify` and the briefing's STALE mark share the one verdict.
  Verifications from before this, or whose commit a clone lacks after a squash, still
  compare times. The commit is written into the evidence ahead of the time stamp, which
  binds it in `okl-drift.json` (a hand edit is refused, as an edited time already is)
  and keeps older okl versions reading the snapshot. Stores gain the column on open.
  One mixed-version limit: an older okl's `okl reverify` cannot parse the commit in this
  version's evidence when the check has an expected signal, so it lists those lessons as
  needing a first check rather than running a weaker one. Upgrade the clients that share
  a store together.
- **`okl verify` warns when the governed files have uncommitted changes**: the check saw
  them, but the record points at the commit without them, so the lesson would read as
  drifted once they are committed.
- **A STALE lesson in a briefing says what to do**: re-run its check with `okl reverify`,
  and if it fails, fix the code or change the lesson on purpose.

## 0.7.6

- **An entry for the official MCP Registry** (`server.json`, `io.github.emeraldleaf/okl`).
  Registry clients start a PyPI server as `uvx <package> <args>`, and uvx runs the command
  named after the package; okl's only command was `okl`, so that failed. The CLI now also
  installs as `observed-knowledge-ledger`, and the entry adds the MCP SDK
  (`--with mcp>=1.2`) that okl keeps in its optional `mcp` extra.
- **The PyPI page links back to the repo**, its issues, the changelog and the getting
  started guide. It had no project links.

## 0.7.5

- **Ready for the official MCP Registry.** The README carries the registry's ownership line
  (`mcp-name: io.github.emeraldleaf/okl`), which the registry checks against the PyPI
  package before it will list the server.
- **The prompt hook retries a briefly unavailable store before blocking.** Three tries over
  about a second, so a prompt that lands while a repo rebuilds its gitignored store is
  briefed instead of refused. A store that stays gone still blocks, with okl's reason; an
  okl that cannot start is not retried. The fix had lived only in one repo's edited copy
  of the hook (#91).
- **Briefings mark lessons whose code changed after their last check** (#93). A briefed
  lesson that governs files changed since its last `okl verify` is tagged *STALE*, with the
  file and dates and `okl reverify`; one that governs files but has never passed a check is
  tagged *UNVERIFIED*. The briefing's footer and the per-prompt notice count them. Only
  `okl drift` and CI said this before; the agent reading the lesson did not. Computed on
  the client, so it also works against a shared service.

## 0.7.4

- **`okl verify` / `okl reverify` treat a timeout as a failed check.** A check that
  outlived `--timeout` raised an uncaught error, so `okl reverify` stopped in a traceback
  and every later lesson went unchecked.
- **`okl_search` results lead with the lesson id**, so an agent can pass it to
  `okl_record` to update the lesson instead of adding a near-duplicate.
- `.coverage` is no longer tracked.

## 0.7.3

- **A first run that works with no choices.** `okl init` detects the stack and sets
  interests from it, and seeds an empty local store with 20 portable starter lessons plus
  the bundled packs for that stack, so the first prompt is briefed. `--no-seed` opts out.
  Starter lessons are references into the packs, so importing a full pack later updates
  the same rows.
- **You can see okl working.** Each briefed prompt shows one line, *okl · briefed N
  lesson(s): …*, via `okl check --format hook`; `OKL_QUIET=1` hides it. The hook falls back
  to the plain briefing if the installed okl predates the format.
- **Record by saying it.** The `okl_record` MCP tool takes `id` (re-recording updates the
  lesson) and `applies_to`, so any MCP agent can record what the CLI can; a new `/record`
  command drafts a lesson from the conversation and records it once you confirm. The
  getting-started guide leads with this, covers other agents, and keeps the CLI as the
  mechanism underneath.
- **Choosing how hard to enforce a lesson.** The Stop hook's question, `/record` and the
  guide now walk the same levels — briefing only, watched by CI (`--files` + `okl verify`),
  build-breaking (a test or CI check), always-on (`CLAUDE.md`/`AGENTS.md`) — and the plugin
  now ships the `encoding-loop` skill that holds the full table.
- **`okl reverify`** re-runs the stored check of every drifted lesson after listing the
  commands and getting a confirmation (or `--yes`).
- **`okl verify` creates `okl-drift.json`** the first time a lesson that governs files is
  verified, so there is no separate export step.
- **The plugin's hooks step aside in repos never set up with `okl init`**; Decisions reach
  the briefing; the service keeps `applies_to`; a getting-started guide
  (docs/GETTING-STARTED.md); a docs audit's ~74 corrections; clean example re-runs.

## 0.7.2

- **`okl record --verified` is refused.** It stamped a lesson verified with no evidence,
  while the README said live verification refused it and the shipped `encoding-loop` skill
  told agents to pass it. It now exits 2, writes nothing, and points at `okl verify`, the
  only live route to a stamp. Historical, already-verified records still import through
  `okl seed`, and CI's snapshot reader already rejected evidence-less stamps.

## 0.7.1

- **A Quickstart, and `okl init` wires Claude Code without an existing `.claude/`.**
  A fresh-install walkthrough of the README found the path spread over ~350 lines and
  one trap: `init` installed hooks only when `.claude/` already existed, which many repos
  lack, so the pre-task briefing silently never ran. `init` now also wires Claude Code
  when `claude` is on PATH, or with `--claude` (`--no-claude` opts out; okl's own plugin
  always wins, so nothing is wired twice), and `--dry-run` says which applied. The
  README gains a four-step Quickstart and "what a normal day looks like", and stops
  teaching `record --verified` (the assertion the verification section quarantines),
  seeding by file path (packs load by name), and committing a drift snapshot before any
  rule governs files (CI reads an empty one as broken, and fails).

- **The doc-orphans gate sees images** (#68). It walked `docs/*.md` only, so a diagram
  nothing linked to was invisible to it; it now checks images too and reads the committed
  tree. It found an unlinked results chart carrying unreceipted figures, now deleted,
  along with the unlinked architecture diagram (#67).
- **Docs caught up with the eval report** (#66): the diagram's figures, the README's
  top-k cutoff claim, and the Stop hook's header.

## 0.7.0

- **A dead okl path no longer turns the block into a warning** (#64). The marketplace
  E2E found the pre-task hook exiting 2 and the prompt going through anyway: the pinned
  `okl_bin` pointed into a deleted venv, bash wrote `No such file or directory` into the
  hook's stderr, and Claude Code read that phrase as "hook script missing" — a
  non-blocking configuration error. Both hooks now use a resolver layer (`OKL_BIN`, the
  pin, PATH, `python3 -m okl`) only if it can actually run, so a stale pin falls through
  instead of being executed; the block names the dead pin and never relays that phrase.
  Receipt: `evals/results/e2e-20260927-marketplace/` — install from the marketplace
  works, `okl doctor` catches the double wiring, and the A/B of old hook vs new in the
  same dead-pin repo.
- **Two worked examples, each with receipts** (#59, #62): `examples/python-fastapi/` and
  `examples/dotnet-minimal-api/` — a small orders service, three bait tasks from the eval
  set (IDOR, client-supplied price, unbounded search) and `run_demo.sh`, which plays each
  task in a control copy and a briefed copy with a real coding agent and keeps the diffs,
  final messages and the exact briefing. n=1 per arm, so illustration, not measurement:
  `price_tamper` and `rate_limiter` discriminate on both stacks (the control writes the
  defect, the briefed arm applies the recorded fix in the framework's own idiom);
  `idor_endpoint` does not, because the examples' own comments telegraph ownership.
  *Corrected 2026-10-10:* those first runs leaked each arm's role through its folder name.
  In the clean 2026-09-29 re-runs only the .NET `price_tamper` discriminates;
  `rate_limiter` is a ranking miss on both stacks and the Python `price_tamper` an
  application miss (examples/*/README.md).
  The .NET one is the stack most of the bundled lessons came from.
- **Coexistence receipt** (#60, `evals/results/e2e-20260927-coexist/`): okl's project
  hooks beside another memory plugin loaded for the session. okl's loop worked; the other
  tool captured `okl record` as a tool use (one lesson, two stores); `okl doctor` named
  it. It also corrected a shipped claim — that tool's Stop summariser ran **once** beside
  okl's blocked stop, not twice; doctor now says what was seen.
- **The test suite is deaf to a real store named in the environment** (#61). An exported
  `OKL_DATABASE_URL` leaked into two `pytest` runs and wrote 28 fixture records into the
  real store. An autouse fixture now strips `OKL_DATABASE_URL`, `OKL_SERVICE_URL` and
  `OKL_TOKEN` for every test; proven the way the incident happened (suite run with the
  variable exported, store count unchanged).

- **okl is a Claude Code plugin** (#45): `/plugin marketplace add emeraldleaf/okl` then
  `/plugin install okl@okl`. It carries the hooks, the MCP tools and the seeding commands;
  the CLI is still installed with pipx. `okl init` skips hook and MCP registration when the
  plugin is enabled, and `okl doctor` reports a repo wired both ways. The scaffold's
  `hooks/hooks.json` gained the top-level `hooks` key the plugin loader expects.
- **Fresh-install end-to-end run** (REPORT §10, receipt `evals/results/e2e-20260926/`):
  the whole loop from a wheel in a repo that had never seen okl. Every surface worked;
  two findings. In `claude -p` the Stop question's reply replaces the printed answer, so
  headless runs should set `OKL_DISABLED_HOOKS=encode` (README says so); and `okl init`'s
  pack recommendation is stack-keyed, so a Python repo is pointed at almost nothing (#54).

- **A blocked prompt says how okl failed.** The pre-task hook's block now names okl's exit
  code and what it usually means (not found, refused, error, killed by a signal) and
  whether okl's error output was captured at all. A live block read only "exited non-zero
  without a reason", and nothing recorded could explain it afterwards.

- **The briefing names each record once — 36% fewer characters across the 8 eval tasks.**
  Every record that became a routed action was printed twice: as the action, and again in
  full under its section. The action now carries the cause, a gate's symptom, what a gate
  catches and the stale marker, and the section skips it. A briefing with no routed
  actions is unchanged. A test holds the invariant (each record listed once, no field lost), and
  `evals/layout_preflight.py` proved the change lossless on all 8 eval tasks before any
  model call. This is the eval harness's treatment, so REPORT §4i pre-registers a new run.
  Eval receipts now record `okl_commit`.

- **`okl init` no longer overwrites your edits, and `okl init --uninstall` exists** (#49).
  `init` rewrote the hook scripts on every run, silently discarding a local change. Every
  file okl installs now carries a `# okl-fingerprint:` line (the hash of the rest of the
  file): an untouched okl file of any version is upgraded, an edited one is kept unless
  `--force`. `--uninstall [--dry-run]` removes okl's files and exact registrations and
  nothing else — another tool's hooks, edited files and `.okl/` stay.
- **`OKL_DISABLED_HOOKS=briefing,encode`** switches either hook off by name.
- **The Stop question lists what failed this session.** Up to five distinct failed tool
  calls, newest first, read from the transcript path Claude Code passes the hook; harness
  validation errors and permission denials are left out. They are candidates for the agent
  to judge, never records: capture stays deliberate, and nothing runs on every tool call
  or calls a model.
- **The hooks anchor to the project** (#48): run from wherever the session's directory had
  drifted, the pre-task hook blocked every prompt as "unreachable" when okl had in fact
  refused as not configured. Both hooks now `cd` to `$CLAUDE_PROJECT_DIR`, and a block
  prints okl's own reason.

## 0.6.0

**Renamed on PyPI: install `observed-knowledge-ledger`.** `org-knowledge-layer` 0.6.0 is a
final, code-free release that installs it and keeps the `okl` command working.

### Renamed: Observed Knowledge Ledger

- **The PyPI distribution is now `observed-knowledge-ledger`** (was `org-knowledge-layer`).
  The name says what is different about okl — knowledge proven by observed checks, kept
  with its evidence — where "knowledge layer" named the crowded category it is not
  competing in. `okl` itself is unchanged: the command, the import package, `.okl/`,
  `OKL_*` variables and `okl-drift.json`. The old name gets one final release (0.6.0,
  `packaging/org-knowledge-layer`) that contains no code and depends on the new one,
  extras included, so existing installs and CI steps keep working. A test holds the old
  name to an allowlist of files, so the rename cannot leave a check behind.
- **README positions okl against the Claude Code memory plugins** (#41): claude-mem,
  agentmemory, ECC and beads, from reading their source.

### Numbers that say what they rest on

- **`okl metric` states its coverage and counts recurrences it could not see** (#31). It
  printed `recurrence-after-arming: 0 … ✓` while the store held three recurrences: it only
  counted defects with a gate attached (7 of 66) without saying so, and it could not read
  the seed packs' `defect RECURS_IN <repo>` form at all. It now reports how many defect
  classes the number can speak for, lists recurrences that had no gate separately, and
  prints no tick. **`okl metric --format json` changed shape** to the report
  (`armed`, `unarmed`, `defects`, `defects_with_gate`). The service's
  `/metric/recurrence` keeps its original `recurrence_after_arming` and `count` keys, now
  derived from the same report, and adds `report`; `Client.recurrence()` keeps its v0.5
  rows the same way, beside the new `Client.recurrence_report()`. Only a `Gate` arms a
  defect now (a Rule that `CATCHES` one no longer counts as a gate). Against a service too
  old to send `report`, the CLI exits 2 and says coverage is unknown rather than guessing.
- **`okl drift --gate` no longer passes having checked nothing** (#21). An unconfigured
  directory is refused (and no `okl.db` is created by asking); a store with no rule
  governing any file reports "NOTHING CHECKED" and exits 2 under `--gate`; the all-clear
  states how many rules it checked. The shipped `okl-verify` workflow turns exit 2 into a
  "Drift not checked" warning when the job has no store, and fails when it had one.
- **`okl doctor` names memory tools that collide with okl** (#40). claude-mem,
  agentmemory, ECC and beads each hook the same events okl does: okl's Stop hook blocks
  the first stop, so their Stop hooks run twice; the capture-everything tools also record
  `okl record`, putting one lesson in two stores; and each injects context beside okl's
  briefing. `okl doctor` (exit 1 when any is found) and `okl init` name each tool found,
  where, how it collides and what to do. `okl doctor` only reads settings; `okl init`
  writes its own hook registration as before, keeping every other tool's entries.
- **CI can check drift without a store** (#36). `okl export --drift` writes
  `okl-drift.json`, the rules drift reads (ids, titles, globs, verification evidence, no
  lesson bodies); `okl drift --snapshot` reads the committed copy only, and refuses an
  entry whose `verified_at` does not match its `okl verify` evidence stamp. `okl verify`
  refreshes an existing snapshot. The shipped workflow uses it when no service is set,
  which also covers fork PRs. Seeding the rules in CI instead would have been a false
  all-clear: `record()` stamps them verified at load time. Drift's advice line no longer
  recommends `okl record --verified`.
- **`okl init` names an empty store and how to fill it** (#27), listing the bundled seed
  packs that fit the repo's declared stack. `okl seed`'s "matches your interests" marker
  now matches on stack too: a pack about .NET no longer matches a React repo because a few
  of its records are tagged `security`.

### Retrieval

- **Tags are searchable** (#14), weighted below every prose field, and content matches
  always rank ahead of records that only match on a tag.

### Fixed

- **The scaffold's recording instruction passes `--id`** (#19), so the same lesson recorded
  in two sessions is one record, not two.

## 0.5.0

### The vocabulary is no longer fixed in the package

- **A store can declare its own subject tags.** `KNOWN_TAGS` remains, but as the *floor*
  every store ships with rather than the whole vocabulary. Widen it by recording a
  `Vocabulary` node, whose title is the tag:

  ```bash
  okl record --type Vocabulary --scope org --title rust --body "Rust services."
  okl record --type Rule --scope org --tags rust --title "Prefer ? over unwrap in handlers"
  ```

  Before this, a Go, Rust or PowerShell team could not file a lesson under its own language
  without forking the package, which is a hard stop on adoption for a tool whose claim is
  that a lesson learned in one place reaches another. What the closed vocabulary was *for*
  survives: it catches the typo that files a record where nobody looks, and closed-per-store
  still does, so `rustt` is refused in a store that declared `rust`. What changes is who may
  grow it. `STACK_TAGS`, which gates `applies_to`, is deliberately not extended.

- **`frontend` and `prose` added to the floor.** Neither is specific to one org: any repo
  that renders markup has frontend lessons, and any repo that governs its writing has prose
  ones. `react` was the nearest existing tag for the first and is wrong, being a stack tag.

### Fixed

- **The hooks no longer tell you to run `pip install okl`, which cannot work.** PyPI refuses
  `okl` as confusable, so the distribution is `org-knowledge-layer` and `okl` is only the
  console script. The wrong name was in the `UserPromptSubmit` hook's not-found message,
  which fires *exactly* when someone has no working install and sent them to a 404 that
  reads as "this tool was never published." `okl init` stamps that hook into every repo it
  touches, so the error propagated with adoption. Re-run `okl init` to pick up the new file.
- `cli.py`'s MCP hint said `pip install okl[mcp]`; now `pip install 'org-knowledge-layer[mcp]'`,
  quoted because zsh globs unquoted brackets.


## 0.4.1

### Security — affects the CI workflow already in your repo

- **The shipped CI verifier no longer writes your bearer token to disk.** It ran
  `okl connect --token`, which persisted `OKL_TOKEN` into `.okl/config.json` on the runner
  for no reason: the client reads `OKL_SERVICE_URL` and `OKL_TOKEN` from the environment
  directly, so setting them at job level does the same work with the credential never
  touching the filesystem. Re-run `okl init` (or `okl scaffold`) to pick up the new file.
- **Both shipped workflows are hardened.** `okl-verify.yml` and `method-gates.yml` now
  declare least-privilege `permissions`, a concurrency group, `pipefail`, and
  `persist-credentials: false`, and pin their actions to commit SHAs rather than mutable
  tags. They satisfied none of that before.
- `.github/dependabot.yml` ships with the kit, because pinning to a SHA without an update
  path is how a repo ends up on a two-year-old action and calls it hardening.

### Added

- **Opt-in architecture review in CI.** `ci/review-agent.sh` runs the reviewer over a PR
  diff and fails on must-fix findings. **Off unless you set the `REVIEW_CMD` repository
  variable** to a CLI that reads a prompt on stdin — `claude -p` (authenticates with an
  existing Claude Code login, no separate API key), `ollama run <model>` (local, free), or
  any other. Unset, it prints one line and passes. It is the only gate in the kit that
  calls a model, which is why it is the only one that is opt-in. Documented in the README
  and the kit manifest.


## 0.4.0

### Behaviour changes worth reading before upgrading

- **Stack tags now filter exclusively.** A record naming a stack (`dotnet`, `react`,
  `geospatial`, `python`, `python-rag`) is only shown to a repo that declared that stack
  in its `interests`. Previously any shared tag let it through, so a rule tagged
  `dotnet,method` reached every repo interested in `method` — a subject 75 records carry.
  **If you declare `interests`, expect fewer records after upgrading.** That is the point,
  but it is a change in what your briefings contain. Repos that declare no interests are
  unaffected, and untagged records still always pass.
- **`symptom` and `fix` are now searchable.** They were not, which meant a record written
  the way the docs tell you to write it — short title, the distinguishing words in the
  symptom — could not be retrieved at all. Existing stores rebuild their index on first
  open; you do not need to re-record anything.

### Added

- **`okl dedup`** reports near-duplicate records for review. Lexical and explainable:
  per-field weighted Jaccard over title, symptom and fix, IDF-weighted from your own
  corpus. It never merges or drops anything — the measured score bands for true
  paraphrases and for distinct-but-related records overlap, so the call is a person's.
  The same check runs as an advisory when importing an agent-proposed pack.
- **`/seed-from-docs`** mines the specs, ADRs and rules files you already wrote into typed
  records. Built around one distinction: a record is a standing instruction that outlives
  the work item it came from, so "deep offsets use keyset pagination" belongs and "add
  pagination to /orders this sprint" does not.
- A pack declaring `_proposed_by` is refused unless every node carries a `found_by`
  citation, so the rule the seeding commands state is enforced at import rather than
  remembered by a reviewer.

### Fixed

- `Client._remote_url` validates the URL scheme once. A `service_url` from config could
  name `file://`, turning a remote read into a local file read.
- `OKLUnreachable` is now `OKLUnreachableError`, with the old name kept as an alias so
  existing `except` clauses still work.
- Drift timestamps are timezone-aware; `utcfromtimestamp` is deprecated from Python 3.12
  and returned a naive datetime that read as local time when compared across machines.

### Internal

- `_Backend` is a `typing.Protocol` whose docstring states the behavioural contract, with
  one conformance test both backends run — the defect it guards (Postgres satisfying every
  signature while running an unranked match) was invisible to signatures alone.
- mypy, and ruff widened from 6 rule families to 15 including security and complexity,
  both wired into CI alongside a secret scan, the method gates and a coverage floor.


## 0.3.1

### Security

- **Setting `OKL_TOKEN` now also removes `/openapi.json`, `/docs` and `/redoc`.** They
  were left serving 200 to anonymous callers by the 0.3.0 work that closed every data
  route, because FastAPI mounts them itself — they are not handlers, so the per-handler
  auth sweep could not reach them. They leak no records, but they publish the endpoint
  list, every schema, and which routes want a credential. With no token set the
  interactive docs remain available, since that case is a developer's laptop.

## 0.3.0

Everything here came from running three things that had been written but never
executed: the MCP server, the Postgres backend, and a deployment.

### Security

- **The service token now covers reads.** Previously `OKL_TOKEN` gated writes only, so
  an unauthenticated `GET /nodes` returned the entire store — every recorded defect,
  retired identifier and architecture decision. Every route now requires the token when
  it is set, except `/health`, which is left open for schedulers and returns no record
  content.
- **`okl connect --token` no longer commits your secret.** The token is stored in
  cleartext in `.okl/config.json`, and a comment claimed the directory was gitignored
  while nothing wrote a `.gitignore`. `okl init` and `okl connect` now write
  `.okl/.gitignore`.
- **A rejected check no longer reports success.** A 401 surfaced as `ValueError` rather
  than `OKLUnreachable`, so an unauthorized `okl check` exited 0 with a traceback — which
  a pre-task hook reads as "no rules apply". It now fails closed with exit 2, as does
  every other command, via a backstop in `main()`.

**Breaking:** if you run a service with `OKL_TOKEN` set, clients must upgrade too.
Clients older than 0.3.0 send no credential on `GET` requests and will get 401s from
`okl drift` and the recurrence metric. Upgrade the service and its clients together, or
unset `OKL_TOKEN` during the rollover.

### Fixed

- `uvicorn okl.service:app` served a module-level `None`: the process started, bound the
  port, passed a port-liveness check and returned 500 to every request. The app is now
  built lazily in a module `__getattr__`, so the standard ASGI entrypoint works while
  importing the module still does not touch the database.
- The MCP server could not start under `mcp` 2.x, which renamed `FastMCP` to
  `MCPServer` — and the error handler told you to install the extra you had just
  installed. Both names are tried, and the real import error is reported.
- Every MCP `okl_record` call with `scope="repo"` failed. The repo default used
  `setdefault`, which cannot replace an explicit `None`, and the MCP tools pass every
  field explicitly.
- MCP validation errors raised as an opaque "Error executing tool". They now return the
  complaint, so an agent that invents a tag is told the vocabulary.

### Added

- `docs/DEPLOY.md`: the shared-service deployment path, including a throwaway Postgres
  for trying it locally and what each failure mode looks like. Every command in it was
  run against a real Postgres and a real service.
- Tests covering the live MCP server, the ASGI entrypoint, service auth on reads, the
  fail-closed 401, and the config `.gitignore`.
- The Postgres/SQLite parity test now runs in a scratch schema it creates and drops. The
  first version opened with `DELETE FROM node` against whatever `OKL_TEST_POSTGRES_URL`
  pointed at, which would have destroyed the store of anyone who set it to their real
  service.

## 0.2.0 and earlier

See the git history.
