"""The argparse table for every `okl` command: the CLI's whole contract in one place."""
from __future__ import annotations

import argparse
import math

from .. import __version__, core, decide, semantic
from ..store import COVERS
from .changes import cmd_changes
from .embed import cmd_embed
from .health import cmd_coverage, cmd_doctor, cmd_metric
from .install import cmd_connect, cmd_init, cmd_push, cmd_scaffold
from .intake import cmd_intake
from .lessons import (
    cmd_bootstrap,
    cmd_check,
    cmd_dedup,
    cmd_link,
    cmd_recap,
    cmd_record,
    cmd_retire,
    cmd_search,
    cmd_show,
    cmd_triggers,
    cmd_update,
)
from .on_edit import BUDGET, HOOK_TIMEOUT, LATER_OFF, QUICK, TIMEOUT, cmd_on_edit
from .packs import cmd_seed
from .review import cmd_review
from .servers import cmd_mcp, cmd_serve
from .standing import cmd_standing
from .verification import cmd_drift, cmd_export, cmd_reverify, cmd_verify
from .warm import cmd_warm

COPILOT_DEFAULT_HELP = (
    "GitHub Copilot wiring is opt-in: only --copilot, or a later plain init after "
    "--copilot was saved, enables it."
)


def _seconds(value: str) -> int:
    """`okl on-edit run --timeout` and `--budget`: a whole number of seconds, at least 1. A zero
    or negative limit marked every check out of time, or was quietly read as 1 (review of #441)."""
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number of seconds of at least 1")
    return n


def _seconds_above_zero(value: str) -> float:
    """`okl on-edit add --under`: a number of seconds above 0, a fraction allowed (2.5), since run
    times are shown to a tenth of a second. Zero or less offers nothing, and a value that is not
    finite is no limit."""
    try:
        n = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number of seconds") from None
    if not math.isfinite(n) or n <= 0:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number of seconds above 0")
    return n


def _days_or_blank(value: str) -> int | str:
    """`okl update --ttl-days`: a whole number of days, or "" to clear it, as an empty
    value clears every other optional field."""
    return "" if not value.strip() else int(value)


def build_parser() -> argparse.ArgumentParser:  # noqa: PLR0915 - one declarative table, see below
    """Build the argparse tree for every subcommand.

    One long declarative function on purpose: the parser IS the CLI's contract, and a
    reader answering "what flags does verify take" should find the whole answer in one
    place rather than following a chain of registration helpers.
    """
    p = argparse.ArgumentParser(prog="okl", description="Observed Knowledge Ledger. Keeps your coding agent true to your rules, specs and docs. Keeps them true to the code. Keeps learning as you build.")
    # The installed distribution's version, read from package metadata (okl.__version__),
    # so a repo pinned to a release can tell which one its hooks are running.
    p.add_argument("--version", action="version", version=f"okl {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="wire the current repo (config, agent instructions/hooks, MCP, pre-push drift gate; --ci for the GitHub workflow)")
    pi.add_argument("--repo"); pi.add_argument("--service")
    pi.add_argument("--interests", help="comma-sep subject tags this repo cares about "
                    "(filters org-scope lessons in `check`; see store.KNOWN_TAGS)")
    pi.add_argument("--claude", action=argparse.BooleanOptionalAction, default=None,
                    help="--claude wires Claude Code (hooks, settings, MCP) even with no .claude/ "
                         "and no `claude` on PATH; --no-claude skips it. Default: wire when "
                         ".claude/ exists or `claude` is on PATH")
    pi.add_argument("--copilot", action=argparse.BooleanOptionalAction, default=None,
                    help="--copilot wires GitHub Copilot in VS Code (repository instructions and, where it can, MCP); "
                         f"--no-copilot removes OKL's block and saves the opt-out. "
                         f"{COPILOT_DEFAULT_HELP}")
    pi.add_argument("--ci", action=argparse.BooleanOptionalAction, default=None,
                    help="--ci installs the GitHub Actions drift workflow (opt-in: a private repo pays "
                         "for its minutes, and another CI can run `okl drift --gate`); --no-ci skips "
                         "it. Default: keep it where okl installed it before. Recorded in "
                         ".okl/config.json so later runs keep the choice")
    pi.add_argument("--git-hook", dest="git_hook", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="--git-hook installs a git pre-push hook that runs `okl drift --gate` and "
                         "holds a push when lessons have drifted (core.hooksPath honoured; "
                         "another tool's pre-push hook is never replaced); --no-git-hook skips it. "
                         "Default: installed wherever okl's GitHub workflow is not. Recorded in "
                         ".okl/config.json so later runs upgrade it")
    pi.add_argument("--review-before-push", dest="review_before_push", metavar="REVIEWER",
                    help="run the review after writing before each push, once per change, from git's pre-push hook, "
                         "on this machine and against every lesson in its store. REVIEWER is a command that reads a "
                         "prompt on stdin, e.g. \"claude -p --model sonnet\". init installs the pre-push hook and "
                         "ci/lesson-review.sh for it. A branch's first push is reviewed in full, one call to the "
                         "reviewer to pick and one per lesson picked (about twenty at REPORT §4bt's median), in the "
                         "background, so the push is not held; a later push checks again "
                         "only the lessons that review reported broken or could not check. Default: off")
    pi.add_argument("--review-holds-push", dest="review_holds_push", action="store_true",
                    help="with --review-before-push: run the review in the foreground and hold the push, once per "
                         "change, when a lesson is reported broken. It makes each such push wait a few minutes")
    pi.add_argument("--no-review-before-push", dest="no_review_before_push", action="store_true",
                    help="turn the review before a push off; the reviewer it named stays recorded")
    pi.add_argument("--review-after-writing", dest="review_after_writing", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="--review-after-writing has the Stop hook ask the agent, before it finishes, to "
                         "check the code it wrote against the lessons (`okl check --change`; a step under "
                         "measurement, REPORT §4at to §4bg); --no-review-after-writing turns it off. Default: on, "
                         "or whatever an earlier run chose. Recorded in .okl/config.json")
    pi.add_argument("--owner", metavar="HANDLE",
                    help="name a person (@user, @org/team or an email) code owner of docs/THESIS.md and "
                         "of CODEOWNERS itself, so that a branch rule requiring code-owner review needs "
                         "their approval for each change; `okl doctor` says whether GitHub enforces it "
                         "(docs/AGENT-IDENTITY.md). Recorded in .okl/config.json")
    pi.add_argument("--owned", action="append", metavar="PATH",
                    help="another path the --owner must approve, such as your rules or ADRs (repeatable; "
                         "recorded)")
    pi.add_argument("--no-seed", dest="no_seed", action="store_true",
                    help="leave the store empty (by default init imports the starter lessons and "
                         "the bundled packs that match this repo's stack)")
    pi.add_argument("--dry-run", dest="dry_run", action="store_true",
                    help="list every file init would write or modify, and write nothing")
    pi.add_argument("--force", action="store_true",
                    help="replace okl files you have edited with okl's version")
    pi.add_argument("--uninstall", action="store_true",
                    help="remove okl's hooks, registrations, CI workflow and Copilot block (never .okl/); "
                         "edited files are kept. Combine with --dry-run to preview")
    pi.set_defaults(func=cmd_init)

    pc = sub.add_parser("connect", help="point this repo at a shared OKL service URL")
    pc.add_argument("url"); pc.add_argument("--token")
    pc.set_defaults(func=cmd_connect)

    pp = sub.add_parser("push", help="copy this repo's lessons to an okl service served as a copy "
                                     "(okl serve --copy), one way: the copy CI reads")
    pp.add_argument("--to", metavar="URL", help="the service's https URL; remembered in .okl/config.json")
    pp.add_argument("--token", help="the service's OKL_TOKEN; remembered beside the URL")
    pp.add_argument("--dry-run", action="store_true", help="say what would be sent; send and save nothing")
    pp.set_defaults(func=cmd_push)

    pk = sub.add_parser("check", help="the lessons for a task before it starts, for the files about to be read "
                                      "or edited, for a feature being planned (--plan), or for a change just "
                                      "written (--change)")
    what = pk.add_mutually_exclusive_group(required=True)
    what.add_argument("--task", help="the task about to start: the lessons whose words match it")
    what.add_argument("--task-file", metavar="FILE",
                      help="--task, read whole from FILE: the prompt hook passes a prompt this way, since "
                           "one argument cannot carry a long one. A long task is searched in pieces of 40 "
                           "subject words, each briefed as its own task")
    what.add_argument("--path", action="append", metavar="FILE",
                      help="a file about to be read or edited: every lesson whose `files` govern it, with "
                           "its drift and proof marks (repeatable; #94). Relative to the working directory "
                           "or absolute; a file outside this repo has none")
    what.add_argument("--change", nargs="?", const="", metavar="BASE",
                      help="after writing: the files changed since BASE (default: the remote's default "
                           "branch, then main, then master), committed or not, and every lesson in scope "
                           "one line each, with the steps of the review after writing: explain the change, "
                           "pick the lessons it most likely breaks, read and check each, fix. Calls no "
                           "model. A step under measurement (REPORT §4at). With --format hook, only the "
                           "Stop hook's note, unless `review_after_writing` is off in .okl/config.json "
                           "(OKL_REVIEW_AFTER_WRITING=1 or 0 for one session)")
    what.add_argument("--forget", action="store_true",
                      help="with --session: forget which lessons that session was briefed by file, so the "
                           "next read of a file a lesson governs briefs it in full again. The SessionStart "
                           "hook runs it after a compaction or /clear, when the agent's context no longer "
                           "holds the lessons' text (#577). Reads no store")
    what.add_argument("--plan", action="store_true",
                      help="before writing (#546): the mechanisms listed in this branch's contract "
                           "(a file in .okl/contracts/, the main checkout's, never committed) and every lesson "
                           "in scope one line each, ordered by the words it shares with them, with the steps "
                           "of planning: pick the lessons the feature could break, write how it could break "
                           "each and the check that would show it held, and agree them with the person. With "
                           "no contract yet, prints one to start from. The review after writing (--change) "
                           "checks the contract's lessons first. Calls no model")
    pk.add_argument("--page", type=int, default=1,
                    help="with --change or --plan: the page to print (default 1). A list too long to "
                         "arrive whole as one command's output is printed on pages, and page 1 names the "
                         "command for each further page (REPORT §4bk)")
    pk.add_argument("--of", metavar="FINGERPRINT",
                    help="with --change or --plan, and --page: the fingerprint page 1 named; a page of a "
                         "review or plan that changed since then is refused, exit 2")
    pk.add_argument("--repo")
    pk.add_argument("--hook-event", dest="hook_event", choices=["UserPromptSubmit", "PostToolUse", "SessionStart"],
                    help="with --format hook: the Claude Code event the output answers (default: "
                         "UserPromptSubmit for --task, PostToolUse for --path; --change answers the Stop "
                         "hook and takes none)")
    pk.add_argument("--session", help="with --path: brief each lesson once in this session id, again only "
                                      "while drift marks it (#94) or after --forget; the file-read hook "
                                      "passes Claude Code's")
    pk.add_argument("--format", choices=["agent", "actions", "json", "hook"], default="agent",
                    help="agent: the full briefing. actions: the routed action list only, "
                         "for callers on a small context budget. json: the raw result. hook: what a "
                         "Claude Code UserPromptSubmit hook prints (briefing + a line for the user), the "
                         "briefing also in the top-level additionalContext GitHub Copilot CLI reads.")
    pk.add_argument("--limit", type=int, default=None,
                    help="cap how many records the briefing draws on, per piece for a task over 40 "
                         "subject words (searched in pieces), and how many actions '--format actions' "
                         "prints. Use with subagents on a token budget.")
    pk.add_argument("--compact", action="store_true",
                    help="only the action list, in the agent and hook formats: roughly half the "
                         "tokens at the same --limit. For models with a small context window; "
                         "the prompt hook sets it from OKL_BRIEFING_COMPACT=1.")
    pk.add_argument("--interests", default=None,
                    help="override this repo's configured subject tags for this call. Pass "
                         "an empty string to disable interest filtering entirely — the eval "
                         "harness does, because inheriting a host repo's interests made one "
                         "of its tasks measure the absence of the rule it tests.")
    pk.add_argument("--hybrid", nargs="?", const="linear", choices=["rrf", "linear", "off"], default=None,
                    help="fuse the full-text candidates with the nearest records by a local embedding "
                         "(linear, the measured configuration and the default when the flag is bare, "
                         "or rrf); 'off' for full-text "
                         "only. Omit it to follow the config's `hybrid` or OKL_HYBRID. Needs `okl "
                         "embed` to have run once; otherwise the briefing is the full-text one, "
                         "and okl says so to you and in the JSON (#258). A record found by meaning alone shares no word with "
                         "the task, so only `--decision floor` can brief it; under the calibrated "
                         "default the arm can only reorder what clears the line (REPORT §4w).")
    pk.add_argument("--rerank", nargs="?", const="on", choices=["on", "off"], default=None,
                    help="run a local cross-encoder over the first candidates and reorder them before "
                         "the gates (REPORT §4t); 'off' for the first-stage order. Omit it to follow the "
                         "config's `rerank` or OKL_RERANK. Needs the rerank extra and `okl embed` once "
                         "online; otherwise the first-stage order stands and the JSON says why.")
    pk.add_argument("--decision", choices=list(decide.SETTINGS), default=None,
                    help="how candidates become a briefing: 'calibrated' briefs those whose title, "
                         "symptom, aliases and triggers hold enough of the task's subject to clear a "
                         "line set on real subjectless prompts, at most five; 'floor' keeps those "
                         "sharing enough words with the task, up to the limit; 'tiered' (the default) "
                         "briefs what 'calibrated' briefs and lists the rest of what matched, one line "
                         "each, up to the limit (#291, REPORT §4w, §4y). Omit it to follow the "
                         "config's `decision` or OKL_DECISION.")
    pk.add_argument("--warm", choices=["on", "off"], default=None,
                    help="add what a lesson means to the calibrated line's score, from the local warm "
                         "model (`okl warm start`; REPORT §4z). When it does not answer, the briefing is "
                         "the model-free one and the JSON says why. Omit it to follow the config's `warm` "
                         "or OKL_WARM.")
    pk.add_argument("--near-misses", action="store_true", dest="near_misses",
                    help="append the records that matched the task and were left out (by the floor or "
                         "the cutoff) as id and title, at most twelve. A treatment under measurement "
                         "(REPORT §4s).")
    pk.add_argument("--index", action="store_true",
                    help="append every other lesson in scope as id and title, so the agent can fetch "
                         "one with `okl show <id>` when the briefing did not select it. A treatment "
                         "under measurement (REPORT §4r), about 120 characters per lesson.")
    pk.set_defaults(func=cmd_check)

    pe = sub.add_parser("embed", help="build or refresh the local vectors that --hybrid briefings "
                                       "fuse with the full-text search (needs the hybrid extra; "
                                       f"downloads {semantic.MODEL_ID} once). The model is fixed: "
                                       "check searches the vectors of that one model")
    pe.set_defaults(func=cmd_embed)

    pw = sub.add_parser("warm", help="the local process that keeps the briefing's model loaded, so a "
                                     "prompt can be briefed by meaning as well as words (needs the warm "
                                     "extra; REPORT §4z)")
    pw.add_argument("action", choices=["start", "stop", "status", "index", "serve"],
                    help="start it in the background, stop it, say whether it runs, embed this store's "
                         "lessons through it, or run it in the foreground")
    pw.add_argument("--wait", type=float, default=0.0, help="with start: seconds to wait for it to load")
    # with serve: the server okl's own start spawns, which keeps a stop (review on #320)
    pw.add_argument("--spawned", action="store_true", help=argparse.SUPPRESS)
    pw.set_defaults(func=cmd_warm)

    pr = sub.add_parser("record", help="record a node (defect/gate/claim/...)")
    pr.add_argument("--type", required=True); pr.add_argument("--title", required=True)
    pr.add_argument("--scope", required=True, help="'org' or 'repo:<name>' or 'repo'")
    pr.add_argument("--repo"); pr.add_argument("--body"); pr.add_argument("--status")
    pr.add_argument("--found-by", dest="found_by")
    pr.add_argument("--ttl-days", dest="ttl_days", type=int, metavar="N",
                    help="a time limit, for a rule that rests on something outside the repo: past N days without a "
                         "passing check the briefing marks it STALE and okl drift reports it"); pr.add_argument("--owner")
    pr.add_argument("--files", help="comma-sep path globs this node governs (enrolls it in drift detection)")
    pr.add_argument("--symptom", help="Symptom→Cause→Fix: the observable symptom (cause goes in --body)")
    pr.add_argument("--alias", action="append", dest="aliases", metavar="PHRASE",
                    help="the words a developer uses when this bites, repeatable (--alias 'logged out "
                         "on refresh' --alias 'session lost'); indexed like the symptom, so a prompt "
                         "in those words finds the lesson")
    pr.add_argument("--trigger", action="append", dest="triggers", metavar="PHRASING",
                    help="a whole phrasing of a moment the lesson applies, repeatable: the task you "
                         "were doing, the error you saw, other words for it, as typed before knowing "
                         "the lesson. The prompt or error that led to the lesson is the best one. "
                         "The calibrated briefing decision reads these (#291)")
    pr.add_argument("--fix", help="Symptom→Cause→Fix: the fix to apply")
    pr.add_argument("--applies-to", dest="applies_to", default=None,
                    help="stacks this lesson is VALID for (comma-sep), or 'any'. Leave unset "
                         "for a portable lesson — that is the default and the common case. "
                         "Use it only when the lesson genuinely does not transfer, e.g. a "
                         "framework's middleware ordering. Distinct from --tags, which "
                         "records subject and where the lesson was found.")
    pr.add_argument("--tags", help="comma-sep subject tags from the controlled vocabulary "
                    "(store.KNOWN_TAGS), e.g. 'react,security'")
    pr.add_argument("--id", help="a short stable id for a NEW lesson. An id that already exists "
                    "is refused: change that lesson with `okl update <id>`, which keeps its proof")
    pr.add_argument("--replace", action="store_true",
                    help="overwrite the lesson with this --id entirely, proof included (it keeps "
                         "only its first creation date); to refine one, use `okl update`")
    pr.add_argument("--verified", action="store_true",
                    help="refused: verify with `okl verify <id> --run ... --expect ...` instead")
    pr.set_defaults(func=cmd_record)

    pu = sub.add_parser("update", help="change fields of a lesson by id, keeping the rest and its proof")
    pu.add_argument("node_id", help="the lesson's id, as the briefing shows it in [brackets]")
    for flag in ("--type", "--title", "--scope", "--body", "--status", "--owner", "--symptom",
                 "--fix", "--tags"):
        pu.add_argument(flag)
    pu.add_argument("--found-by", dest="found_by")
    pu.add_argument("--alias", action="append", dest="aliases", metavar="PHRASE",
                    help="replace the lesson's aliases (repeatable); --alias \"\" clears them")
    pu.add_argument("--trigger", action="append", dest="triggers", metavar="PHRASING",
                    help="replace the lesson's triggers (repeatable); --trigger \"\" clears them")
    pu.add_argument("--ttl-days", dest="ttl_days", type=_days_or_blank)
    pu.add_argument("--applies-to", dest="applies_to")
    pu.add_argument("--files", help="changing the governed files clears the proof: a check of "
                                    "other files proves nothing about these")
    pu.epilog = ("Only the fields given change. An empty value (--fix \"\") clears an optional "
                 "field. The proof and the first creation date are kept unless --files changes.")
    pu.set_defaults(func=cmd_update)

    prt = sub.add_parser("retire", help="retire a lesson with a reason: wrong, replaced (--by) "
                                        "or obsolete; it is never deleted")
    prt.add_argument("node_id")
    prt.add_argument("--reason", required=True, help="why it is retired; kept with the lesson")
    how = prt.add_mutually_exclusive_group()
    how.add_argument("--by", help="the id of the lesson that replaces it: briefings then leave "
                                  "this one out and point to that one")
    how.add_argument("--obsolete", action="store_true",
                     help="its subject is gone: it is no longer briefed")
    prt.epilog = ("Without --by or --obsolete the lesson is wrong: it stays briefed as AVOID, so "
                  "nobody restates it as fact. A resolved defect is not retired; it keeps "
                  "briefing against its return.")
    prt.set_defaults(func=cmd_retire)

    psh = sub.add_parser("show", help="print one lesson by id, with its proof")
    psh.add_argument("node_id")
    psh.add_argument("--format", choices=["text", "json"], default="text")
    psh.set_defaults(func=cmd_show)

    ptg = sub.add_parser("triggers", help="list this store's own lessons that have no triggers, for an agent "
                                          "to draft them (REPORT §4x)")
    ptg.add_argument("node_id", nargs="?", help="only this lesson, if it has no triggers")
    ptg.add_argument("--format", choices=["text", "json"], default="text")
    ptg.set_defaults(func=cmd_triggers)

    prc = sub.add_parser(
        "recap", help="the lessons a session touched: briefed on, or whose files it changed",
        description="List the lessons this session was briefed on (read from a Claude Code "
                    "transcript) and those whose governed files it changed, with the commands "
                    "that act on them. The Stop hook adds this to its question. Prints nothing "
                    "when the session touched no lesson.")
    prc.add_argument("--transcript", help="the session's transcript (JSONL), as the Stop hook "
                     "receives its path")
    prc.add_argument("--since", help="when the session began: ISO 8601, or relative to now (90m, 6h, "
                     "2d), a time with no zone being yours; default: the transcript's first timestamp, and for --report without one, a day ago")
    prc.add_argument("--limit", type=int, default=5, help="briefed lessons to list (default 5)")
    prc.add_argument("--report", action="store_true",
                     help="how the session went: briefings, lessons recorded and retired, checks run "
                          "and failed, commits, and what is stale now, from the store's own logs (#279)")
    prc.add_argument("--log-review", action="store_true",
                     help="read the transcript for the session's reviews after writing and write a row "
                          "for each to the store, the session's rows replaced together (#129): one per "
                          "note the Stop hook printed, run or skipped, and one for each the agent ran without being "
                          "asked; each says whether it was asked for and ran, how many of its pages "
                          "came back whole, the sub-agents it started with their model, the lessons each opened, what each edited, the tests "
                          "run, the tokens and time it took, which change it read and the verdict the agent "
                          "reported for each lesson (#605). Ids, paths, counts, hashes, model names and those "
                          "verdict words only. "
                          "The Stop hook runs this at a later stop. It writes nothing, and exits 0, where "
                          "the directory was never set up with `okl init`, the review after writing is off, "
                          "or the log is off (OKL_REVIEW_LOG=0, or review_log false in .okl/config.json); "
                          "exit 0 as well when there was no review (#464)")
    prc.add_argument("--reviews", action="store_true",
                     help="the review log: how often the review was asked for and run, how many paged "
                          "reviews read every page, lessons checked per review, how often a check was followed by an edit, what it cost, and per lesson "
                          "how often it was checked and acted on; how many kept which change they read and what "
                          "they found (#605). Claude Code sessions only; --since limits "
                          "it, --limit sets how many lessons are listed (#464). It ends with the review at a "
                          "push: the changes it reviewed in this clone and the lessons it reported broken most "
                          "often, from the records that review keeps (#537)")
    prc.add_argument("--format", choices=["text", "json"], default="text",
                     help="with --report or --reviews: Markdown (default) or JSON")
    prc.set_defaults(func=cmd_recap)

    pl = sub.add_parser("link", help="add an edge between two nodes")
    pl.add_argument("src"); pl.add_argument("rel"); pl.add_argument("dst")
    pl.add_argument("--remove", action="store_true", help="remove that edge instead of adding it")
    pl.set_defaults(func=cmd_link)

    pvf = sub.add_parser("verify", help="run a check and stamp a node verified only on an observed pass")
    pvf.add_argument("node_id")
    pvf.add_argument("--run", help="the check command; exit 0 required to stamp. Without it, "
                     "okl verify shows the lesson and the tests that touch its files, and stamps nothing")
    pvf.add_argument("--expect", help="substring that must appear in the output — a positive success "
                     "signal, so exit 0 alone can't self-certify (the exit-0-zero-files lesson)")
    pvf.add_argument("--timeout", type=int, default=600, help="seconds before the check is killed (default 600)")
    pvf.add_argument("--covers", choices=COVERS,
                     help="what this check covers, as you claim it: new-code when it reads every file the rule "
                          "could apply to, ones not yet written included (a lint rule, a contract, a sweep); "
                          "instance when it tests the code as it stands. okl cannot tell which, so it records "
                          "your claim; without it an earlier claim for this command stands")
    pvf.set_defaults(func=cmd_verify)

    prv = sub.add_parser("reverify", help="re-run the stored check of every drifted lesson, and of any last checked on another branch, and re-stamp the passes")
    prv.add_argument("--yes", action="store_true",
                     help="run the listed stored commands without asking (they come from the store)")
    prv.add_argument("--dry-run", dest="dry_run", action="store_true",
                     help="list what would be re-run, run nothing")
    prv.add_argument("--untimed", action="store_true",
                     help="also re-run, once, the stored check of each lesson that could run on edit and has "
                          "no timed run okl can see (the ones okl on-edit add --quick lists as time unknown), "
                          "so --quick can judge it; a pass re-stamps it, as any re-run does")
    prv.add_argument("--timeout", type=int, default=600)
    prv.set_defaults(func=cmd_reverify)

    pin = sub.add_parser(
        "intake", help="a PR's resolved review findings, each with the question and the okl record "
                       "and okl verify commands that would encode it (reads through gh; writes nothing)")
    pin_sub = pin.add_subparsers(dest="source", required=True)
    pin_pr = pin_sub.add_parser("pr", help="a pull request's resolved review threads, with the "
                                           "commits that resolved them")
    pin_pr.add_argument("number", type=int, help="the PR number")
    pin_pr.add_argument("--repo", default=None, help="OWNER/NAME (default: the repo gh sees here)")
    pin_pr.add_argument("--format", choices=["text", "json"], default="text")
    pin_pr.set_defaults(func=cmd_intake)

    pst = sub.add_parser(
        "standing", help="the lessons this repo names on every task briefing, one line each (REPORT §4am): "
                         "list them, or add or remove some by id")
    pst.add_argument("action", nargs="?", choices=["list", "add", "remove"], default="list")
    pst.add_argument("ids", nargs="*", metavar="id", help="lesson ids, as the briefing shows them in [brackets]")
    pst.set_defaults(func=cmd_standing)

    poe = sub.add_parser(
        "on-edit", help="the lesson checks that run after every edit the agent makes in the repo, those of "
                        "the lessons governing the edited file first (#435, #450): list them, approve some by id "
                        "(add) or drop them (remove), run them for the files given (run, what the Claude "
                        "Code edit hook calls), or see the ones run in the background (later)")
    poe.set_defaults(func=cmd_on_edit, action="list", targets=[])
    poe_sub = poe.add_subparsers(dest="action")
    poe_sub.add_parser("list", help="the approved checks, and the lessons whose check could be approved")
    poe_add = poe_sub.add_parser("add", help="show each lesson's stored command and approve it to run on edit")
    poe_add.add_argument("targets", nargs="*", metavar="id",
                         help="lesson ids, as the briefing shows them in [brackets]; or none, with --quick")
    poe_add.add_argument("--quick", action="store_true",
                         help="instead of ids: the lessons whose stored check last passed in at most --under "
                              "seconds, as okl verify and okl reverify timed it, each shown with its time and "
                              "approved on one yes; one never timed is listed apart and not approved")
    poe_add.add_argument("--under", type=_seconds_above_zero, default=None, metavar="N",
                         help=f"with --quick, the longest last passing run to offer, in seconds, above 0 and "
                              f"at most the {TIMEOUT} a check gets after an edit (default {QUICK}; 2.5 works)")
    poe_add.add_argument("--yes", action="store_true",
                         help="approve the commands it shows without asking; review them first, since they "
                              "come from the store and will run after every edit in the repository")
    poe_rm = poe_sub.add_parser("remove", help="stop running these lessons' checks on edit")
    poe_rm.add_argument("targets", nargs="+", metavar="id", help="lesson ids")
    poe_run = poe_sub.add_parser("run", help="run every approved check after an edit to these files, those of "
                                             "the lessons governing them first (what the Claude Code edit hook "
                                             "calls); exit 1 when one fails")
    poe_run.add_argument("targets", nargs="+", metavar="file", help="the edited files")
    poe_run.add_argument("--format", choices=["text", "hook"], default="text",
                         help="hook prints Claude Code's PostToolUse JSON, and nothing when every check passed")
    poe_run.add_argument("--timeout", type=_seconds, default=TIMEOUT,
                         help=f"seconds one check may take (default {TIMEOUT}); a check that runs longer is "
                              "reported as not judged, not as failed")
    poe_run.add_argument("--budget", type=_seconds, default=BUDGET,
                         help=f"seconds for all the checks one edit runs, from okl's start (default {BUDGET}, "
                              f"inside the {HOOK_TIMEOUT}-second timeout okl registers the edit hook with); "
                              "the checks it cannot fit run in the background with their whole --timeout, "
                              f"and their results come with the next edit's checks ({LATER_OFF}=0 turns "
                              "that off)")
    poe_later = poe_sub.add_parser("later", help="the checks an edit's budget could not fit, run in the "
                                                 "background: what is running, what is queued, and the "
                                                 "results not yet handed to the agent (shown, not handed "
                                                 "over); exit 1 when one failed")
    poe_later.add_argument("--run", action="store_true",
                           help="run the queue now, in the foreground, unless a background runner already "
                                "is (what the edit hook starts in the background)")

    pch = sub.add_parser(
        "changes", help="what a change did to the files lessons name: new, deleted and renamed files and "
                        "moved code, with proposed lesson updates (no model; writes nothing)")
    pch.add_argument("--base", help="compare from the merge base with this ref (default: the remote's "
                                    "default branch, then main, then master)")
    pch.add_argument("--head", default="HEAD", help="the change's last commit (default HEAD)")
    pch.add_argument("--repo", help="the repo's name in the store (default: from .okl/config.json)")
    pch.add_argument("--repo-dir", dest="repo_dir", default=".")
    pch.add_argument("--format", choices=["text", "json"], default="text")
    pch.set_defaults(func=cmd_changes)

    prw = sub.add_parser(
        "review", help="a model reads each lesson nothing re-checks against the repo and reports the "
                       "ones that no longer hold (opt-in; never writes)",
        description="Has a model read each lesson that governs no files and that no check backs (the "
                    "ones the briefing marks UNCHECKED) against the repository at HEAD, and reports each "
                    "it questions: a detail that is wrong now, a workaround a later change made "
                    "unnecessary, or a point that no longer holds, with the words that no longer hold "
                    "and what the repository has instead. It calls a model only when you run it, asks "
                    "first, and writes nothing: you confirm each verdict, then `okl update` or `okl "
                    "retire`. Measured with the default judge (REPORT §4ai): it caught 8 of 10 planted "
                    "wrong details and questioned 1 of 10 lessons known to be current. Exit 1: some "
                    "questioned; otherwise 2: could not run, or a lesson got no answer; 0: none questioned.")
    prw.add_argument("node_id", nargs="*", help="only these lessons (default: every unchecked one)")
    prw.add_argument("--list", action="store_true", help="list the lessons it would judge, call no model")
    prw.add_argument("--yes", action="store_true", help="run without asking (it calls a model once per lesson)")
    prw.add_argument("--judge", help="another judge command, which reads the prompt on stdin and prints its "
                                     "answer (default: Claude Code's CLI as §4ai measured it; its catch rates are that judge's alone)")
    prw.add_argument("--workers", type=int, default=3, help="lessons judged at once (default 3)")
    prw.add_argument("--timeout", type=int, default=300, help="seconds per lesson (default 300)")
    prw.add_argument("--format", choices=["text", "json"], default="text")
    prw.set_defaults(func=cmd_review)

    ps = sub.add_parser("search", help="full-text search over the encoded body")
    ps.add_argument("query")
    ps.add_argument("--scope", help="'org', 'repo:<name>', or 'repo' for this repo "
                                    "(anything else is refused, not silently empty)")
    ps.add_argument("--type", nargs="*"); ps.add_argument("--limit", type=int, default=25)
    ps.add_argument("--format", choices=["text", "json"], default="text")
    ps.set_defaults(func=cmd_search)

    pm = sub.add_parser("metric", help="recurrence-after-arming, plus briefing exposure (lessons never shown, most shown unchecked)")
    pm.add_argument("--format", choices=["text", "json"], default="text")
    pm.set_defaults(func=cmd_metric)

    pdr = sub.add_parser("drift", help="source-vs-spec drift: rules whose governed code changed after verification, or whose --ttl-days ran out")
    pdr.add_argument("--repo"); pdr.add_argument("--repo-dir", dest="repo_dir", default=None,
                                             help="the repository to read (default: the top of the git repository you are in)")
    pdr.add_argument("--gate", action="store_true", help="exit 1 if drift found, 2 if nothing could be checked (for CI and the pre-push hook)")
    pdr.add_argument("--format", choices=["text", "json"], default="text")
    pdr.add_argument("--snapshot", metavar="FILE",
                     help="read rules from a committed snapshot (okl export --drift) "
                          "instead of a store — for CI with no store")
    pdr.set_defaults(func=cmd_drift)

    pex = sub.add_parser("export", help="write the committed drift snapshot CI reads (okl-drift.json)")
    pex.add_argument("--drift", action="store_true", required=True,
                     help="the drift snapshot (the only export today; named so others can follow)")
    pex.add_argument("-o", "--output", help="path (default: okl-drift.json at the project root)")
    pex.add_argument("--allow-shrink", action="store_true",
                     help="write even when the committed snapshot is for another repo or holds rules "
                          "this store does not (refused otherwise, since they would leave CI's gate)")
    pex.set_defaults(func=cmd_export)

    pdoc = sub.add_parser("doctor", help="report other agent-memory tools installed beside okl, "
                                         "how they collide, where drift is gated, and, after `init --owner`, "
                                         "whether GitHub enforces the owner's approval, and which org lessons "
                                         "the interests keep out of briefings (writes nothing)")
    pdoc.set_defaults(func=cmd_doctor)

    pdd = sub.add_parser("dedup", help="report near-duplicate records for review (never auto-merges)")
    pdd.add_argument("--threshold", type=float, default=core.DEDUP_THRESHOLD,
                     help=f"similarity 0-1 to report at (default {core.DEDUP_THRESHOLD}, "
                          "calibrated to over-report)")
    pdd.add_argument("--limit", type=int, default=20, help="pairs to print")
    pdd.set_defaults(func=cmd_dedup)
    pcv = sub.add_parser("coverage", help="knowledge-to-code ratio (health signal)")
    pcv.add_argument("--repo"); pcv.add_argument("--repo-dir", dest="repo_dir", default=".")
    pcv.add_argument("--format", choices=["text", "json"], default="text")
    pcv.set_defaults(func=cmd_coverage)

    pb = sub.add_parser("bootstrap", help="propose starter nodes from repo signals (git log, docs)")
    pb.add_argument("--repo"); pb.add_argument("--repo-dir", dest="repo_dir", default=".")
    pb.add_argument("--out", default="okl-bootstrap.json")
    pb.set_defaults(func=cmd_bootstrap)

    pd = sub.add_parser("seed", help="ingest seed file(s) as nodes (a *-defects.json, or a dir of them)")
    pd.add_argument("path", nargs="?", default=None,
                    help="a seed JSON file, or a directory of them. With no path, lists the "
                         "bundled packs and imports nothing.")
    pd.add_argument("--all", action="store_true",
                    help="import every bundled pack. Explicit on purpose: the packs carry "
                         "stack-specific rules, and importing all of them into an unrelated "
                         "project fills its briefings with noise.")
    pd.add_argument("--refresh", action="store_true",
                    help="re-import only the records this store already holds, from the packs they came "
                         "from (their newer symptoms, aliases and text; verification is kept), without "
                         "importing the rest of each pack. With no path, finds the bundled packs from the "
                         "store's own seed ids; a repo's own pack file still has to be named.")
    pd.add_argument("--strict", action="store_true",
                    help="exit 2 instead of importing when an advice record has no symptom, a record is "
                         "trace-shaped, or an org record names one repository's paths or name "
                         "(for CI on a ledger repo)")
    pd.set_defaults(func=cmd_seed)

    psc = sub.add_parser("scaffold", help="stamp the portable method kit into a repo")
    psc.add_argument("target", nargs="?", default=".", help="target repo dir (default: cwd)")
    psc.add_argument("--repo", help="repo name (default: dir name)")
    psc.add_argument("--plugin", action="store_true", help="also write .claude-plugin/plugin.json (Claude Code plugin)")
    from ..scaffold_cmd import list_profiles
    psc.add_argument("--profile", action="append", choices=list_profiles(), metavar="PROFILE",
                     help="drop a stack's verbatim canon into .claude/rules/; repeatable and composable, "
                          f"e.g. --profile dotnet --profile react (available: {', '.join(list_profiles())})")
    psc.add_argument("--force", action="store_true", help="overwrite existing files")
    psc.add_argument("--verbose", "-v", action="store_true")
    psc.set_defaults(func=cmd_scaffold)

    pv = sub.add_parser("serve", help="run the shared FastAPI service")
    pv.add_argument("--host", default="0.0.0.0"); pv.add_argument("--port", type=int, default=8080)
    pv.add_argument("--allow-no-token", action="store_true",
                    help="serve off loopback with no OKL_TOKEN, every route open (a proxy in front "
                         "authenticates); OKL_ALLOW_NO_TOKEN=1 does the same")
    pv.add_argument("--copy", action="store_true",
                    help="serve a copy that okl push keeps from a local store, for CI to read: it takes "
                         "the push and refuses every other change to its lessons; OKL_SERVICE_COPY=1 does the same")
    pv.set_defaults(func=cmd_serve)

    pmcp = sub.add_parser("mcp", help="run the MCP server (stdio) for agent tools")
    pmcp.set_defaults(func=cmd_mcp)
    return p
