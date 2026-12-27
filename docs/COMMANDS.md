# Every okl command

Part of okl's documentation; the [README](../README.md) is the short version.

The four everyday commands are in the README's "Use it"; these are the rest.

```bash
okl verify <id> --run "pytest -q" --expect "passed"
                     # run the named check and stamp the node verified ONLY on an observed
                     #   pass; the command + result is stored as the evidence trail. --timeout
                     #   (default 600 s) kills a check that runs longer.
                     #   --expect requires a positive success signal in the output, so an
                     #   exit code alone can't self-certify. (`record --verified` is
                     #   refused; historical receipts import through `okl seed`.)
                     #   --covers new-code records your claim that the check reads every
                     #   file the rule applies to, ones not yet written included; the
                     #   briefing then marks the lesson COVERS NEW CODE, and one checked
                     #   on the code as it stood carries no mark. --covers instance takes
                     #   the claim back; a run of the same command without --covers leaves
                     #   it as it was; a different check command starts with no claim.
okl reverify         # re-run the stored check of every drifted lesson, and of any last checked
                     #   on another branch, and re-stamp the passes;
                     #   lists the commands first and runs them only after you confirm
                     #   (or --yes), because they come from the store; --dry-run lists only;
                     #   each check gets --timeout (default 600 s);
                     #   --untimed also re-runs, once, each lesson whose check could run on edit
                     #   and has no timed run, so `okl on-edit add --quick` can judge it
okl retire <id> --reason "why"
                     # retire a lesson, keeping the reason with it; nothing is deleted. With no
                     #   other flag it was wrong: it stays briefed as AVOID, so nobody restates
                     #   it as fact. --by <id> names the lesson that replaces it: briefings leave
                     #   this one out and point to that one. --obsolete: its subject is gone, and
                     #   it is no longer briefed. Not both. A resolved defect is not retired; it
                     #   keeps briefing against its return. Drift stops checking a retired lesson,
                     #   and one that governs files refreshes okl-drift.json as `okl verify` does.
                     #   It names the live lessons built on this one (their ENCODES links), and
                     #   the briefing marks each of them BUILT ON A RETIRED LESSON until you
                     #   retire it, link it to the replacement, or remove the link.
                     #   Exit 2, writing nothing, when it is refused, with the reason (a --by
                     #   lesson that is missing, retired or scoped more narrowly, for one), or the
                     #   store cannot be reached; exit 2 too when a service's answer is lost
                     #   (MAYBE RETIRED: running it again is safe).
okl link <id> <RELATION> <id>
                     # join two lessons: a gate CATCHES a defect, a rule ENCODES the decision it
                     #   is built on. --remove takes that link away (exit 2 when there is none, or when it is
                     #   the link `okl retire --by` wrote: change that with okl retire). `okl seed`
                     #   does not put back an ENCODES link you removed from a lesson you retired.
                     #   An ENCODES link needs both lessons in this store (exit 2 when one is
                     #   not); other relations may name something else, such as a repo.
                     #   A copy made with `okl push` keeps a link you remove: push only adds.
okl intake pr <n>    # a PR's resolved review threads, each with the commit that resolved it (named in
                     #   a reply, or else the first commit after it to touch the file, marked a
                     #   guess), the lessons a briefing on it already shows, the encoding-loop
                     #   question, and the okl record and okl verify commands that would encode it;
                     #   unresolved threads are left out. Reads through gh (--repo OWNER/NAME; default:
                     #   the repo gh sees here); --format json for an agent; writes nothing, not
                     #   even the briefing log `okl metric` reads; exit 2 when gh cannot read the PR.
okl standing         # the lessons this repo names on every task briefing, one line each, because
                     #   changes here keep needing them; `okl standing add <id>...` and `remove
                     #   <id>...` keep the list in .okl/config.json, at most 10 (REPORT §4am measured
                     #   ten: the ones most needed on earlier work, named on every task, raised the
                     #   briefing's reach on later work). A lesson the briefing already names is not
                     #   repeated, a file briefing gets none, and OKL_STANDING=0 leaves them out.
okl on-edit          # the approved lesson checks, which run after every edit in the repo, those
                     #   of the lessons governing the edited file first
                     #   (Claude Code's edit hook calls `okl on-edit run <file>`; another agent's
                     #   hook can too). `okl on-edit add <id>...` shows each stored command and
                     #   approves it on your yes (--yes skips the question; unattended without it,
                     #   exit 2), pinned to the command's hash: a command that changes afterwards
                     #   is not run until approved again. `add --quick` does the same for the
                     #   lessons whose stored check last passed in at most --under seconds (10;
                     #   above 0, up to 30, 2.5 works), as okl verify and okl reverify timed it,
                     #   each shown with its time; a check that failed its last run is left out,
                     #   and one never timed is listed apart by id and title, never approved
                     #   (`okl reverify --untimed` times them). While none is approved, `okl
                     #   on-edit` and `okl init` say how many are quick (local stores only).
                     #   `remove <id>...` drops one. `run` exits
                     #   1 when a check failed, 2 when one could not be judged (out of time, or
                     #   changed since approved), 0 when every one passed or the file lies
                     #   outside the repo; each gets --timeout (30 s) and one edit --budget (50 s). Nothing is
                     #   stamped verified, and nothing runs until a check is approved. A check the
                     #   budget cannot fit runs in the background right after, with its whole
                     #   --timeout, and the next `run` hands its result over and counts it in its
                     #   exit code (OKL_ON_EDIT_BACKGROUND=0 turns that off).
okl on-edit later    # the checks an edit's budget could not fit, run in the background: what is
                     #   running, what is queued, and the finished results the agent has not been
                     #   handed yet (shown here, still handed over at the next edit). Exit 1 when
                     #   one failed, 2 when one was not judged (its lesson, approval or command
                     #   changed after it was queued, or it ran out of time), else 0. `--run` runs
                     #   the queue now, in the foreground, unless a background runner already is.
okl on-edit list     # what `okl on-edit` alone prints: the approved checks, each with the command
                     #   it runs, marked NOT RUN when its stored check changed since it was
                     #   approved or its lesson can no longer have one (gone, retired, another
                     #   repo's, no stored check, or an unprintable character in its command,
                     #   signal, title or files); then the lessons that could be added, with the
                     #   command each would run. Exit 2, for every on-edit command, when there is
                     #   no .okl/config.json here or above or the store cannot be read.
okl on-edit remove <id>...
                     # stop running these lessons' checks after an edit, then list as `list`
                     #   does; exit 2, changing nothing, when one of them was never approved.
okl changes          # what a change did to the files lessons name, read from git with no model:
                     #   new, deleted and renamed files, and code moved between files (5 or more
                     #   lines removed from one file and added to another, which git's rename
                     #   detection misses); the lessons governing each new file; where the tree
                     #   still names a removed path; and, for each of this repo's lessons left
                     #   pointing at the wrong place, a proposed `okl update --files` (a deleted
                     #   file's lesson is yours to re-point, drop or retire). Compares the merge base
                     #   with --base (default: the remote's default branch) to --head (default HEAD),
                     #   in the git checkout --repo-dir names (default: the current directory; the
                     #   lessons still come from this directory's store); --format json for an
                     #   agent; writes nothing; exit 2 when git cannot read it.
okl review           # opt-in: a model reads each lesson that governs no files and that no check
                     #   backs (the ones the briefing marks UNCHECKED) against the repo at HEAD,
                     #   in a scratch worktree, and reports each it questions (detail wrong,
                     #   outlived or stale) with the words that no longer hold; writes nothing.
                     #   It asks before the first model call (--yes skips; unattended without
                     #   it, exit 2); --list names the lessons and calls no model; <id>... judges
                     #   only those; --judge '<cmd>' swaps the judge (§4ai's rates are the default's);
                     #   --workers sets how many lessons are judged at once (3), and --timeout the
                     #   seconds each may take (300). Exit 1 some questioned; else 2 could not run
                     #   or a lesson got no answer; 0 none questioned. REPORT §4ai measured the
                     #   default.
okl drift --gate     # flag lessons whose governed source changed after they were last verified,
                     #   or whose --ttl-days have passed since (since they were recorded, for
                     #   one never verified)
                     #   (exit 1 on drift, 2 when nothing could be checked; the pre-push hook
                     #   and CI run it; lessons last checked on another branch are listed
                     #   below the report, exit code unchanged). --repo-dir names the git
                     #   checkout whose history it reads (default: the top of the git repository
                     #   it runs in, from any folder of it).
okl export --drift   # write okl-drift.json, the committed snapshot CI's drift gate reads
                     #   when it has no store; `okl verify` creates it for the first lesson
                     #   with --files or --ttl-days and refreshes it after that (with no CI workflow, it
                     #   only refreshes a committed one). A stamp made on a commit
                     #   outside this branch's history is not written: the lesson keeps
                     #   the entry this branch committed, or is left out, and is named.
                     #   CI reads the COMMITTED copy, and refuses an entry whose timestamp
                     #   does not match its verify evidence, so editing the timestamp alone
                     #   cannot clear it (editing both fields can; review is the guard).
                     #   Every refresh refuses to drop a rule the committed copy holds and
                     #   this store does not (another clone's), or to write one for another
                     #   repo, and names them; --allow-shrink writes it anyway. --output (-o)
                     #   writes it to another path (default: okl-drift.json at the project root).
okl doctor           # names other agent-memory tools installed beside okl (claude-mem,
                     #   agentmemory, ECC, beads) and how each collides with okl's hooks,
                     #   read from Claude Code's settings files (the user's in CLAUDE_CONFIG_DIR
                     #   when that is set, else ~/.claude, then the project's); and whether
                     #   the pre-push drift gate is installed and CI gates drift; with
                     #   `init --owner`, asks GitHub (through gh) whether the owner's
                     #   approval is enforced; and which org lessons this
                     #   repo's interests keep out of every briefing, with the default
                     #   subjects the list lacks; how many lessons the warm model's index
                     #   and the hybrid search's lack, recorded or changed since each was
                     #   built, and the command that adds them; the lessons a git worktree
                     #   still holds in a store of its own, which okl no longer reads there,
                     #   and the command that shows one; and, where the repo turned the warm model
                     #   on, whether the okl its hooks run can load it (exit 1 when it
                     #   cannot and no warm server answers: every briefing there uses word
                     #   search alone; a repo a shared service briefs is not asked); and whether
                     #   `model_wait` is a number okl can use and a briefing's waits fit the timeout
                     #   set on the prompt hook (exit 1 when not). Writes nothing.
okl --version        # the installed release, for a repo whose hooks run a pinned okl
okl coverage         # ratio of encoded-knowledge lines to code lines — a health signal.
                     #   Code lines are those of the .py, .cs, .ts, .tsx, .js, .jsx, .go, .rs,
                     #   .java and .rb files git tracks in --repo-dir (default: the current
                     #   directory); --format json for a script.
okl bootstrap        # cold-start a new repo: propose starter notes from its own
                     #   git history + docs into a reviewable file you edit, then seed.
                     #   --out names the file (default okl-bootstrap.json); --repo-dir the
                     #   checkout it reads (default: the current directory).
okl metric           # recurrence: defect classes that came back, split by whether a
                     #   gate existed, with how many defects the number can speak for;
                     #   exposure: how many briefings okl has logged, the lessons
                     #   never shown, those shown most with no stored check, and how
                     #   many the interests keep out of those figures;
                     #   and hygiene: stale-use (briefings that included a lesson whose
                     #   code had changed since its check, or whose TTL had run out) and over-scope (org lessons
                     #   whose title, symptom or fix names one repository's world),
                     #   each with its denominator and the lessons it flags; and proof:
                     #   how many lessons in scope have a check claimed to cover new code,
                     #   are watched by drift, were checked once, or have no check
okl dedup            # pairs of lessons that may say the same thing, for a person to rule on;
                     #   it never merges. Only lessons a briefing can show are compared: a
                     #   superseded or obsolete one is left out, and a retracted one, briefed as
                     #   AVOID, stays in. --threshold: the similarity, 0 to 1, a pair must reach
                     #   (default 0.45, set to over-report); --limit: pairs to print (20). Keep
                     #   one of a pair and retire the other with `okl retire <other> --by <kept>
                     #   --reason "..."`. Exit 1 when it finds a pair, 0 when none, 2 when okl is
                     #   not configured here.
okl check --task-file FILE
                     # read the task from a file instead of --task: how the Claude Code prompt
                     #   hook hands okl the whole prompt, past what a command line holds. A task
                     #   over 40 subject words is searched in pieces of up to 40, each briefed as
                     #   a task of its own, and the results merged; the briefing says so. Exit 2,
                     #   naming the file on stderr, when it cannot be read.
okl check --path src/orders.py
                     # every lesson whose `files` govern a file, before it is read or edited,
                     #   with its drift and proof marks, in any --format (repeatable; #94).
                     #   Found by the files a lesson names, not by words, so none is ranked
                     #   out. Relative to the working directory or absolute; a file outside
                     #   the repo has none. Instead of --task; okl_check takes `path` too.
                     #   --format hook --hook-event PostToolUse --session <id> is what the
                     #   Claude Code read hook runs (GitHub Copilot CLI runs it too, and reads
                     #   the top-level additionalContext): each lesson once a session, again only
                     #   while drift marks it or after a compaction (--forget, below), the
                     #   briefing framed by its sha256 and bytes.
                     #   OKL_FRAME_LOG=<file> appends that frame too (REPORT §4aj's instrument).
okl check --forget --session ID
                     # forget which lessons session ID was briefed by file, so the next read
                     #   of a file a lesson governs briefs it in full again: a compaction or
                     #   /clear took their text out of the agent's context, while okl still
                     #   counted them read. The Claude Code SessionStart hook runs it after
                     #   either (#577). Reads no store, so it needs no config. Exit 2, the
                     #   reason on stderr, without --session or when a record cannot be removed.
okl check --change [BASE]
                     # the review after writing: the files changed since BASE (default: the
                     #   remote's default branch, then main, then master), committed or not,
                     #   untracked included; on a branch with no commits yet, every file), and
                     #   every lesson in scope one line each (those governing a changed file
                     #   first; about 60 tokens a lesson, never cut;
                     #   a list past about 24,000 characters comes in pages, each short enough
                     #   to arrive whole as one command's output, page 1 naming the command for
                     #   each further one), with the steps: say what
                     #   the changed code does, pick every lesson it could break, with no set
                     #   number (`relevant`; `review_pick` in .okl/config.json, OKL_REVIEW_PICK for
                     #   one session, can say a number instead, or `all` for every lesson in scope
                     #   with no pick; any other value exits 2), check
                     #   each in its own fresh sub-agent (on Sonnet in Claude Code, the model it was
                     #   measured with) with one question (does this change break
                     #   it?), asked to list every path the lesson's rule covers first,
                     #   fix only what breaks one and run its tests again. okl calls no model;
                     #   the agent does the review. A step under measurement (REPORT §4at to §4bg).
                     #   Where the review log may write (below), page 1 also names the change by an id
                     #   (`Diff id:`) and asks the agent to end its last message with one line,
                     #   `OKL VERDICTS: broken=<ids>; held=<ids>; no bearing=<ids>; unknown=<ids>`,
                     #   what the checks found, which the log reads back (#605). The question each
                     #   check is asked is unchanged, and the line is not for a checker. The id is a
                     #   hash of each changed path with its mode and content on both sides, the same
                     #   before and after the work is committed, with okl-drift.json left out, since okl
                     #   rewrites it after the review. --format json for a script; it
                     #   lists the lessons even when nothing changed, so `files` can be empty with `lessons` full. --format hook
                     #   prints only the Stop hook's one-line note, unless `okl init
                     #   --no-review-after-writing` turned it off (OKL_REVIEW_AFTER_WRITING=1 or 0 for
                     #   one session); on by default. A retracted lesson stays in the list as
                     #   what to avoid. Exit 2 when git or the store cannot be read, or BASE
                     #   starts with '-'.
okl check --change [BASE] [--repo R] --page N --of FINGERPRINT
                     # --page (default 1): page N of that review, as page 1 names it (REPORT §4bk: a list past Claude
                     #   Code's ~30,000-character cap came back as a 2 KB preview). Exit 2 for a
                     #   page the review does not have, a page below 1, a FINGERPRINT other than
                     #   the review's now (its lessons, which govern a changed file, or its steps
                     #   changed since page 1; a page saved into the repo is no change), and
                     #   --page other than 1 or --of with --task, --path, or --format json or hook.
okl check --plan [--repo R] [--interests T] [--page N --of FINGERPRINT]
                     # the planning contract (#546), before writing a feature: the mechanisms in this
                     #   branch's contract, a file in .okl/contracts/ (the main checkout's .okl/, also
                     #   from a linked worktree; named for the branch, percent-encoded and cut to 120
                     #   characters, then a hash of the exact name; never committed, and page 1 warns
                     #   when git does not ignore it), and
                     #   every lesson in scope one line each, ordered by the words it shares with them
                     #   (BM25 for each mechanism, fused; on #497's 43 tasks keyword search over a model's
                     #   mechanism sentences put the right lesson in the top ten on 14, over the diff on 8,
                     #   and search by meaning over the same sentences on 10; this command's own
                     #   order is not measured yet), with the steps: pick the lessons the feature could
                     #   break, write each under `## Lessons` with a `break:` (how this feature could break it)
                     #   and a `check:` (what would show it held), agree it with
                     #   the person. `## Mechanism` and `## Lesson` count too, an indented line continues
                     #   the line above it, and a line under Lessons it cannot read is named. Paged like
                     #   --change, the mechanisms with the lessons; a line past 2,000 characters is cut
                     #   with a note. With no contract yet, or none listing a mechanism, it says what to
                     #   write (exit 0; under --format json a `state` and the `template`). okl calls no
                     #   model. Exit 2 with no branch checked out, no .okl/ to keep the contract in, a
                     #   contract that is a link or that okl cannot read, a later page of a plan that
                     #   changed or is gone, a store that cannot be read, or --limit, --compact, --format
                     #   actions or hook. Where the branch has a contract, `okl check --change` lists its
                     #   lessons first with their breaks and checks them first, then picks from the
                     #   rest as `review_pick` says; a contract lesson the store no longer holds is marked so, and a contract it
                     #   will not read, or lines it cannot, are said on stderr while the review runs
                     #   without them. The review before a push (ci/lesson-review.sh) does not read the
                     #   contract yet. The okl-plan skill runs it.
okl recap --transcript <path> --log-review
                     # in Claude Code: read the session's transcript, and its sub-agents' under
                     #   ~/.claude/projects, and keep one row for each review after writing in it in the
                     #   store (the local file, or the database OKL_DATABASE_URL names), the session's
                     #   rows replaced together when it is logged again. A row is one review: one for each
                     #   time the Stop hook asked, run or skipped (a note repeated before anything ran is
                     #   the same request), and one for each the agent ran without being asked. A run that
                     #   listed nothing, since okl could not tell what changed, is no review: asked, not
                     #   run. Nor is one of its own that only looked at the list, or that it ran in
                     #   another repository. Each says whether
                     #   Claude Code's Stop hook asked for
                     #   the review and the agent ran `okl check --change`, the files and lessons it
                     #   listed, and for each sub-agent the review started its model, the lessons it
                     #   opened, whether it edited anything in the repository and which files (the
                     #   edits elsewhere only counted), the tests it ran (a runner name, repository
                     #   paths and the outcome), and its tokens, with the review's tokens and seconds
                     #   (tokens are the work, input, output and cache creation; the cache reads, which a
                     #   call makes of the whole context and which cost far less, are kept apart), and how
                     #   many Agent calls came back as an error,
                     #   all counted from the review's command to the next prompt you typed, or to a
                     #   Stop-hook summary at which none of the review's sub-agents is still running (a
                     #   background one is running until its completion is reported, in any of the
                     #   shapes Claude Code writes it), so the stops between one lesson and the next
                     #   do not end it. The review is the first command that ran `okl check --change`
                     #   after the hook's note and before your next prompt; a prompt first means the
                     #   request was skipped (asked, not run), and a run after that prompt is no row. A
                     #   review that has not ended when the next note comes ends at that note, unless
                     #   one of its sub-agents is still running then: that note asks for the review
                     #   already running, which goes on, now asked for (#607). Before any note,
                     #   the first run is a row, asked for by nobody. An Agent call that returned an
                     #   error started no sub-agent and is no check (the row does not count it). The row
                     #   also keeps which change the review read (its id and the commit it was compared
                     #   with) and the verdict the agent reported for each lesson, from the line `okl check
                     #   --change` asks for: a lesson named under two words is unknown, one left out has
                     #   no verdict and is never counted as held, and broken stands when a later line calls
                     #   it held. Ids, paths, counts, hashes, model names and those four words only: no
                     #   code, no command
                     #   line, no text from the session. The Stop hook runs it at a later stop, silently
                     #   and cut off after about five seconds.
                     #   It writes nothing, and exits 0, where the directory was never set up with
                     #   `okl init` (a store URL exported does not enroll it), where the review after
                     #   writing is off, where OKL_REVIEW_LOG=0 or `"review_log": false` in
                     #   .okl/config.json turns the log off (the environment wins), and for a session
                     #   that neither asked for the review nor ran it. Status goes to stderr. Exit 0 as
                     #   well when the transcript cannot be read. Exit 2: no --transcript; --report
                     #   given beside it; OKL_SERVICE_URL or `service_url` set (a shared service keeps
                     #   no such log); a review_log setting that is not on or off; the store cannot
                     #   be opened or written.
okl recap --reviews  # the review log, from those rows, a row per review and the sessions they came from
                     #   said apart: how often the review was asked for and run,
                     #   how many reviews came in pages and how many of those read every page,
                     #   lessons checked per review, how many checks were followed by an edit, tokens (the work, with the cache reads apart)
                     #   and seconds per review, and per lesson how often it was checked and how often
                     #   that was followed by an edit. An edit after a check means the review acted on
                     #   that lesson, not that it caught a break: the log cannot tell whether the edit
                     #   fixed a real one, and only an edit in the repository counts. Claude Code sessions only, since other agents leave no
                     #   transcript okl can read. It also says how many reviews kept which change they
                     #   read and what they found, the lessons under each verdict, and how many runs of
                     #   the review at a push in this clone read a change one of them had read (in JSON
                     #   `recorded` and `same_diff`, null where there is nothing to compare). A review with
                     #   no row, such as one run after a prompt that skipped the hook's request, is not in
                     #   that count, so it is a floor. A row from
                     #   before okl kept these has neither: it is counted as not known, not as held or as
                     #   no match (#605). --since limits it, --limit sets how many lessons are
                     #   listed (default 5), --format json for a script; beside --log-review it still prints only
                     #   the report on stdout. Exit 2: --report given beside it, a service, or no store.
                     #   It ends with the review at a push, read from the records ci/lesson-review.sh
                     #   keeps in this clone's git directory: the changes it reviewed in full, its second
                     #   looks, and the lessons it reported broken most often, each counted once per change
                     #   reviewed in full and marked where no check of its own proves it. A lesson reported
                     #   broken is the checker's verdict, not a confirmed break. It says how many of the
                     #   reviews in full kept every verdict and finding in runs.jsonl, beside the records,
                     #   how many kept only the ids reported broken, and what else the log keeps (second
                     #   looks, runs stopped short). The same --since and --limit
                     #   apply; in JSON it is the key "at_a_push", null where that review never ran here.
okl embed            # build or refresh one local vector per record for --hybrid briefings
                     #   (needs the `hybrid` extra; downloads a 131 MB static model once;
                     #   re-embeds only records whose text changed, and a hybrid briefing embeds
                     #   those recorded since on a local store, as many as `model_wait` allows;
                     #   `hybrid_unindexed` in the JSON counts the rest). Off by default: a check
                     #   never reaches the network for it, and without the extra, the model or
                     #   the vectors the briefing is the full-text one, and okl tells you why
                     #   (`hybrid_unavailable` in the JSON).
okl check --hybrid   # fuse the nearest records by that embedding with the full-text
                     #   candidates (linear, the measured configuration, or --hybrid rrf);
                     #   `"hybrid": "linear"` in .okl/config.json or OKL_HYBRID turns it on for
                     #   every check. What it buys and costs: REPORT §4q. A record found by
                     #   meaning alone is briefed only under --decision floor.
okl check --near-misses
                     # append the records that matched the task and were left out, by the decision
                     #   or the cutoff, as `- [id] title`, at most twelve (about 1.8 KB). Off by
                     #   default; REPORT §4s says why it was not measured live.
okl check --rerank   # reorder the first 24 candidates (fused when --hybrid is on) by a local
                     #   cross-encoder's score for the (task, record) pair before the gates;
                     #   `"rerank": true` in .okl/config.json or OKL_RERANK=1 turns it on for
                     #   every check. Needs the `rerank` extra and `okl embed` once online (a
                     #   92 MB ONNX model). Measured and shipped off (REPORT §4t): one held-out
                     #   paraphrase in, one bug report out, 0.5 s a check.
okl check --decision floor
                     # how candidates become a briefing. The default, tiered, shows in full what
                     #   clears the calibrated line (three shared subject words in the title,
                     #   symptom, aliases and triggers, or two rare ones; at most five; REPORT
                     #   §4w) and lists the rest of what matched, one line each, up to --limit
                     #   (§4y). `calibrated` is the first tier alone; `floor` shows every match by
                     #   the word floor in full, up to --limit. `"decision"` in .okl/config.json
                     #   or OKL_DECISION sets it for every check.
okl check --warm on  # add what a lesson means to the words it shares, from the model `okl warm`
                     #   keeps loaded (REPORT §4z). On by default once `okl warm index` has embedded
                     #   a local store's lessons (a shared database needs `"warm": true`); --warm off,
                     #   `"warm": false` or OKL_WARM=0 turns it off. When the model does not answer
                     #   in time, or answers with something okl cannot read, the briefing is the usual
                     #   one and the JSON says why (`warm_unavailable`, `warm_reason`). On a local
                     #   store it first embeds the lessons recorded or
                     #   changed since the index, for up to 5 s (half of `model_wait`), and `warm_unindexed` counts any it
                     #   left (all of them on a shared database, which no briefing writes). A shared
                     #   service does not run it, and `--decision floor` does not use it.
okl warm start       # start the local process that keeps EmbeddingGemma (int8) loaded; needs the
                     #   warm extra; --wait N waits up to N seconds for it to load (default 0: no wait),
                     #   and a server still loading or exiting gets up to 5 s (or N, if longer) to
                     #   answer or let go first, else it says so and exits 2. stop (it returns once the
                     #   server has let go; one still holding on after those 5 s is said, exit 2),
                     #   status, and serve (the process itself, in the foreground) too; after `okl warm stop`
                     #   the default leaves it off until `okl warm start`, `index` or `serve`. It runs
                     #   apart from any editor or session and exits after 4 hours with no request; the
                     #   next prompt then starts it again, briefed without it itself. About 1.6 GB of
                     #   memory from startup (it runs one inference before it serves). One runs at a time per
                     #   user, at the socket ~/.cache/okl/warm.sock (under XDG_CACHE_HOME when that
                     #   is set; OKL_WARM_SOCKET names another path). Its log is the socket's path
                     #   with .log for .sock: ~/.cache/okl/warm.log by default.
okl warm index       # embed this store's lessons for it, one vector per phrasing. On a local
                     #   store whose briefings use the model, once is enough: each then embeds
                     #   the lessons recorded or changed since, says any it could not, and
                     #   `okl doctor` counts what is missing. A shared database's briefings write no vectors, so it
                     #   needs `okl warm index` again after its lessons change
okl check --index    # append every other lesson in scope as `- [id] title`, so an agent can
                     #   fetch one with `okl show <id>` when the briefing did not select it.
                     #   A treatment under measurement (REPORT §4r); about 120 characters a lesson.
okl triggers         # list this store's own advice lessons that have no triggers (--format json
                     #   carries their text, for an agent to draft from: /triggers in Claude Code).
                     #   The default briefing finds a lesson by its title, symptom, aliases and
                     #   triggers; recorded lessons without them are found far less (REPORT §4x).
okl seed --refresh   # re-import only the records this store already holds, from the packs
                     #   they came from (newer symptoms, aliases, triggers, text; verification kept),
                     #   without importing the rest of each pack. No path: the bundled packs
                     #   the store's own seed ids name; a repo's own pack file is named.
                     #   A bundled pack renamed since the store was seeded refreshes from its
                     #   new name: each record moves to the new id with its proof and links, and the
                     #   old id is superseded by it.
okl seed <pack> --strict
                     # exit 2 instead of importing when an advice record has no symptom,
                     #   a record is trace-shaped, or an org record names one repository's
                     #   paths or name; without it the same findings are printed as
                     #   warnings and the import runs
okl connect https://okl.internal --token "$OKL_TOKEN"
                     # point this repo at a shared okl service: writes the URL as service_url,
                     #   and with --token the token, to the .okl/config.json okl reads from
                     #   here (the current directory's when there is none), keeping the rest
                     #   of the config. A new URL without --token drops the token kept for the
                     #   old one, so it never goes to another host. The .gitignore okl writes
                     #   in .okl/ keeps that file out of git, and on macOS and Linux a config
                     #   that holds a token is readable by its owner only. In CI and on shared
                     #   machines, give the token as OKL_TOKEN instead. `okl init --service <url>`
                     #   writes the same URL, with no token. Running the service: docs/DEPLOY.md.
okl push --to https://okl.example --token "$TOKEN"
                     # copy this repo's lessons, edges and the record of each retirement to an
                     #   okl service served as a copy (`okl serve --copy`), one way:
                     #   the copy CI reads, since a runner cannot see the gitignored local store.
                     #   The local store stays the source of truth. Each lesson arrives whole
                     #   (id, times, status, proof), only rows that differ are sent, and nothing
                     #   is deleted. --to and --token are remembered in .okl/config.json as
                     #   push_url and push_token, so a bare `okl push` repeats it; --dry-run says
                     #   what would be sent, and sends and remembers nothing. http:// is taken
                     #   only for a service on this machine. Exit 2 with no target, no local
                     #   store, or a service that refused, is not a copy, is too old, answers
                     #   like no okl service, or cannot be reached.
okl serve            # run the shared HTTP service (needs the `service` extra); --host (default
                     #   0.0.0.0) and --port (default 8080). With OKL_TOKEN set, every route but
                     #   /health needs it. Without it, off loopback, serve refuses to start (exit
                     #   2), since every route would be open; --allow-no-token, or
                     #   OKL_ALLOW_NO_TOKEN=1, starts it anyway, for a proxy in front that
                     #   authenticates. Exit 2 as well when FastAPI or uvicorn is missing.
                     #   It serves the store OKL_DATABASE_URL names, else the one of the repo it
                     #   starts in, and exits 2 when nothing names one. --copy (or
                     #   OKL_SERVICE_COPY=1) serves a copy that `okl push` keeps, for CI to read:
                     #   it takes the push and refuses every other change to its lessons with a 409.
okl mcp              # serve okl's MCP tools over stdio, for any agent that speaks MCP (needs the
                     #   `mcp` extra): okl_check, okl_search, okl_get, okl_record, okl_update and
                     #   okl_retire, on the same store as the CLI. The agent's MCP config starts
                     #   it; for Claude Code, `okl init` registers it in .mcp.json when the extra
                     #   is installed, and for GitHub Copilot `okl init --copilot` does. Exit 2 when the MCP SDK is missing or has no server class
                     #   okl knows.
okl scaffold .       # stamp the method kit into a folder (default: the current one): what
                     #   docs/SCAFFOLD.md lists, including skills and commands under .claude/
                     #   for Claude Code. It never overwrites a file unless --force, and lists
                     #   the <<FILL>> slots left to complete. --repo names the repo (default: the
                     #   folder's name); --profile <stack> adds that stack's rules to
                     #   .claude/rules/ (repeatable); --plugin also writes
                     #   .claude-plugin/plugin.json, a Claude Code plugin manifest; --verbose
                     #   lists each file written.
```
