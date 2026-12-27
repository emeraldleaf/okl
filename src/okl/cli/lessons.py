"""Reading and writing lessons: `okl check`, `record`, `update`, `show`, `link`, `search`,
`bootstrap`, `dedup`."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shlex
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import changes, core, plan, reviewlog
from ..client import (
    REVIEW_NOTE,
    Client,
    OKLNoAnswerError,
    OKLNotConfiguredError,
    OKLRejectedError,
    OKLUnreachableError,
    _find_config,
    contracts_dir,
    left_store,
    mark_review_read,
    unread_review,
    unread_review_path,
)
from ..store import backend_errors, watched
from .common import _print_json, hook_context
from .packs import _bundled_seed_dir, _empty_store_guidance
from .verification import _refresh_snapshot


def _briefing_text(result: dict[str, Any], args: argparse.Namespace, budget: int | None = None, *,
                   notice: bool = True) -> str:
    """The briefing for the agent: in full, or only its action list under --compact; within
    `budget` bytes when given (core.fit_briefing), as a hook's text must be to be shown inline.
    Empty, with `notice` False, where not even the briefing's frame fits (core.fitted_briefing)."""
    return _briefing_shown(result, args, budget, notice=notice)[0]


def _briefing_shown(result: dict[str, Any], args: argparse.Namespace,
                    budget: int | None = None, *, notice: bool = True) -> tuple[str, list[str] | None]:
    """_briefing_text, and the ids of the records it shows in full when it was fitted to `budget`
    (None: every record the result briefs, as the text was not cut)."""
    # A prompt hook before --task-file passes on the first 2,000 characters of a prompt and says how long
    # it was, so the briefing can say what its search did not read (core.search_cut_note).
    # isdecimal, not isdigit: a hand-set "²" is a digit int() refuses, and the briefing ended in a
    # traceback (the lesson review of #584, fix-the-class-not-the-instance).
    chars = os.environ.get("OKL_PROMPT_CHARS", "")
    if chars.isdecimal():
        result = {**result, "prompt_chars": int(chars)}
    # getattr, as for interests in cmd_check: a library caller's Namespace may not have it.
    if getattr(args, "compact", False):
        text = core.render_actions_only(result, limit=args.limit)
        if budget is None or core._size(text) <= budget:
            return text, None
        # The action list alone past a hook's limit (a file's every lesson is listed, whatever --limit):
        # the fitted briefing, which names every lesson within it, rather than a 2 KB preview (CodeRabbit).
    if budget is None:
        return core.render_check_for_agent(result), None
    return core.fitted_briefing(result, budget, notice=notice)


def _apply_check_flags(client: Client, args: argparse.Namespace) -> None:
    """The per-call retrieval flags, each overriding the config only when given.

    An explicit --interests overrides the repo's configured list for this one call.
    `--interests ""` means "no filtering", which is distinct from omitting the flag
    (use the config). The eval harness needs this: inheriting the host repo's interests
    made one of its tasks silently measure the absence of the rule it tests.
    getattr, not attribute access: tests and library callers construct a Namespace by
    hand with only the fields they care about, and a command handler that assumes the
    full argparse surface breaks for every caller that is not the parser.
    """
    override = getattr(args, "interests", None)
    if override is not None:
        client.interests = [t.strip().lower() for t in override.split(",") if t.strip()]
    fusion = getattr(args, "hybrid", None)
    if fusion is not None:
        client.hybrid = None if fusion == "off" else fusion
    client.index = bool(getattr(args, "index", False))
    client.near_misses = bool(getattr(args, "near_misses", False))
    second = getattr(args, "rerank", None)
    if second is not None:
        client.rerank = second == "on"
    chosen = getattr(args, "decision", None)
    if chosen is not None:
        client.decision = chosen
    meaning = getattr(args, "warm", None)
    if meaning is not None:
        client.warm = meaning == "on"


def _checked(client: Client, args: argparse.Namespace) -> dict[str, Any] | None:
    """The check's result, or None once it has said on stderr why none could be had."""
    if getattr(args, "page", 1) != 1 or getattr(args, "of", None):
        print("okl check: --page and --of page the review after writing or the plan; give them with --change "
              "or --plan", file=sys.stderr)
        return None
    if not _read_task_file(args):
        return None
    try:
        return client.check(args.task or "", repo=args.repo, limit=args.limit, paths=getattr(args, "path", None))
    except OKLUnreachableError as e:
        # FAIL CLOSED — loud, non-zero, no reassuring empty result.
        print(f"OKL UNREACHABLE — refusing to report a clean check.\n{e}", file=sys.stderr)
    except ValueError as e:
        # A 4xx (usually a 401 against a token-protected service) is a REFUSED check,
        # not a clean one, so it fails closed just the same. It gets its own message
        # because the fix is different: a credential, not connectivity. Before this,
        # an unauthorized check exited 0 with a raw urllib traceback.
        print(f"OKL REFUSED THE CHECK — refusing to report a clean check.\n{e}", file=sys.stderr)
    return None


def cmd_check(args: argparse.Namespace) -> int:
    """Print the lessons that apply to `--task`, or that govern each `--path`, in the shape
    `--format` names.

    Exit 0 when the check ran, even if nothing applies; 2 when it could not run (no
    config, an unreachable store, or a rejected request), so a hook never reads a
    failure as a clean check.
    """
    if getattr(args, "forget", False):
        return _forget(args)
    client = Client()
    if not client.configured:
        # FAIL CLOSED. Without a config there is no store to read; proceeding would
        # create an empty database here and then report a clean check against it —
        # "no rules apply" when the truth is "nothing was ever asked".
        print("OKL NOT CONFIGURED — refusing to report a clean check.\n"
              "No .okl/config.json in this directory or any parent, and no OKL_SERVICE_URL.\n"
              "Run `okl init` here, or `okl connect <url>` to point at a shared store.",
              file=sys.stderr)
        return 2
    _apply_check_flags(client, args)
    listing = (_review_after_writing if getattr(args, "change", None) is not None
               else _plan if getattr(args, "plan", False) else None)
    if listing is not None:
        return listing(client, args)
    result = _checked(client, args)
    if result is None:
        return 2
    remember = (_once_per_session(result, args.session, f"{Path.cwd().resolve()}\0{result.get('repo') or client.repo}")
                if getattr(args, "path", None) and getattr(args, "session", None) else lambda shown: None)
    if args.format == "hook":   # a file hook gives back the lessons it showed in full; a prompt hook, None
        shown = (_print_file_hook if getattr(args, "path", None) else _print_prompt_hook)(result, args)
        sys.stdout.flush()      # remembered as shown only once it is out: a closed pipe tells it again
        remember(shown)
        return 0
    remember(None)
    if args.format == "json":
        _print_json(result)
    elif args.format == "actions":
        # compact: the imperative list only, for small-context callers (subagents, CI)
        print(core.render_actions_only(result, limit=args.limit))
    else:
        _print_briefing(result, args)
    # stdout is what the UserPromptSubmit hook hands the agent; setup advice is for the
    # person, so it goes to stderr and never enters the agent's context. Skipped for json,
    # whose consumers parse the output.
    if args.format != "json" and result.get("store_records") == 0:
        for line in _empty_store_guidance(client):
            print(line, file=sys.stderr)
    if args.format != "json":
        for line in _person_notes(result):
            print(line, file=sys.stderr)
    return 0


def _read_task_file(args: argparse.Namespace) -> bool:
    """Put `--task-file`'s text in args.task; False, said on stderr, when it cannot be read."""
    task_file = getattr(args, "task_file", None)
    if task_file is None:
        return True
    try:
        # newline="": a prompt's \r\n kept as it came, so its length is the one the hook counted
        # (OKL_PROMPT_CHARS), and a whole prompt is not said to have been read in part (CodeRabbit).
        with Path(task_file).open(encoding="utf-8", errors="replace", newline="") as f:
            args.task = f.read()
    except OSError as e:
        print(f"okl check: could not read the task from {task_file}: {e.strerror or e}", file=sys.stderr)
        return False
    return True


def _review_after_writing(client: Client, args: argparse.Namespace) -> int:
    """`okl check --change [BASE]`: the files changed since BASE, committed or not, and every
    lesson in scope one line each, with the steps of the review after writing (REPORT §4at).
    okl calls no model: the agent explains its change, picks, reads and checks.

    With --format hook it prints only the Stop hook's note, and only when the review is on (the
    default where okl was set up, unless the repo turns it off) and something changed. Exit 0 when it ran, 2 when git or the store could not be
    read, or a flag that shapes a briefing (--limit, --compact, --format actions) was given."""
    refused = _review_flags_refused(args)
    if refused:
        print(f"okl check --change: {refused}", file=sys.stderr)
        return 2
    if args.format == "hook":
        _review_note(client, args)
        return 0
    try:
        merge_base, files = changes.touched(args.change or None)
    except changes.ChangesError as e:
        print(f"okl check --change: {e}", file=sys.stderr)
        return 2
    repo = args.repo or client.repo
    lessons: list[dict[str, Any]] = []
    governed: list[str] = []
    # As JSON the lessons are listed even when nothing in the working tree changed: the review before a
    # push reads them for what is committed, which the working tree may have reverted, and found none to
    # check against, so a commit reviewed by nothing could be reported as reviewed (the sweep before 0.21.0).
    if files or args.format == "json":
        unreadable: tuple[type[Exception], ...] = (OKLUnreachableError, OKLRejectedError, OSError, *backend_errors())
        try:
            nodes = client.all_nodes()
        except unreadable as e:
            print(f"OKL UNREACHABLE — cannot list the lessons to review against.\n{e}", file=sys.stderr)
            return 2
        lessons = core.review_menu(nodes, repo, client.interests or None)
        listed = {e["id"] for e in lessons}
        governed = sorted(n.id for n in core.governing(nodes, repo, set(files)) if n.id in listed)
    result = {"repo": repo, "base": args.change or None, "merge_base": merge_base, "files": files,
              "governing": governed, "lessons": lessons, "pick": client.review_pick}
    if merge_base in changes.EMPTY_TREES:
        result["no_commits"] = True
    if files and args.format != "json" and _review_logged(client):
        result |= {"logged": True, "diff": changes.diff_id(merge_base)}
    found = _branch_contract() if files else None
    contract = plan.for_review(found[1], found[0], {e["id"]: e for e in lessons}) if found else None
    if contract:
        result["contract"] = contract
    command = _page_command(args, "--change", *([args.change] if args.change else []))
    try:
        text = None if args.format == "json" else core.review_page(result, getattr(args, "page", 1), command,
                                                                   getattr(args, "of", None))
    except core.ReviewPageError as e:
        print(f"okl check --change: {e}", file=sys.stderr)
        return 2
    if text is None:
        _print_json(result)
    else:
        print(text, end="")
    return 0


def _review_logged(client: Client) -> bool:
    """Whether the review log may write here, so the review asks for what it records (#605): not for a shared
    service, since only the local store keeps the log (`_review_plan`). A setting okl cannot read is refused
    where the log is written, and here it only asks for nothing: the review runs."""
    try:
        return client.mode == "local" and _log_skipped(client) is None
    except ValueError:
        return False


def _branch_contract() -> tuple[Path, dict[str, Any]] | None:
    """This branch's planning contract (`okl check --plan`) for the review, parsed, or None where there is
    none: no branch, no .okl/ to keep one in, or no file. One okl will not read (a link, or one the
    filesystem refuses), and lines under `## Lessons` it could not read, are said on stderr, so a review
    that ran without them does not look like one that had none to read."""
    where = contracts_dir()
    if where is None:
        if _find_config() is not None:      # a config, in a folder okl will not read through
            print("okl: the plan's contract was not read, so the review runs without it: the .okl/ folder is a "
                  "link, and okl reads no contract through one", file=sys.stderr)
        return None
    try:
        name = plan.branch(".")
    except plan.ContractError as e:
        print(f"okl: the plan's contract was not read, so the review runs without it: {e}", file=sys.stderr)
        return None
    if name is None:        # a contract is kept per branch: with none checked out, none can be found
        with contextlib.suppress(OSError):
            if not where.is_symlink() and any(where.glob("*.md")):
                print("okl: no branch is checked out, so no plan's contract was read for this review",
                      file=sys.stderr)
        return None
    try:
        path, text = plan.read(where, name)
    except plan.ContractError as e:
        print(f"okl: the plan's contract was not read, so the review runs without it: {e}", file=sys.stderr)
        return None
    if text is None:
        return None
    contract = plan.parse(text)
    if contract["unread"]:
        print(f"okl: {len(contract['unread'])} line(s) under `## Lessons` in {path} were not read as a lesson, a "
              "`break:` or a `check:`, so the review does not see them", file=sys.stderr)
    return path, contract


def _continuation(args: argparse.Namespace) -> bool:
    """Whether this asks for a later page of a listing page 1 already printed."""
    return getattr(args, "page", 1) != 1 or getattr(args, "of", None) is not None


def _plan_contract(args: argparse.Namespace) -> tuple[str, Path, dict[str, Any]] | int:
    """This branch's contract for `okl check --plan`: (branch, path, parsed), or the exit code once it has
    said why there is none to plan from. With no contract yet it prints the one to start from, and with no
    mechanism in it says to write them: both exit 0 on a first page, since the command ran and there is
    nothing to list (as JSON under --format json), and 2 on a later page, whose plan is gone."""
    try:
        name = plan.branch(".")
    except plan.ContractError as e:
        print(f"okl check --plan: {e}", file=sys.stderr)
        return 2
    where = contracts_dir()
    why = ("no branch is checked out here (a detached HEAD, or not a git repository), and a contract is kept "
           "per branch so the review finds it: switch to the feature's branch first" if name is None
           else "there is no .okl/ to keep the contract in (no config, or it is a link)" if where is None
           else None)
    try:
        path, text = plan.read(where, name) if name is not None and where is not None else (None, None)
    except plan.ContractError as e:
        why = str(e)
    if why or path is None or name is None:
        print(f"okl check --plan: {why}", file=sys.stderr)
        return 2
    contract = plan.parse(text) if text is not None else None
    if contract is not None and contract["mechanisms"]:
        return name, path, contract
    if _continuation(args):
        print(f"okl check --plan: {path} {'is gone' if contract is None else 'lists no mechanism'} since page 1; "
              "run `okl check --plan` again", file=sys.stderr)
        return 2
    state = "no contract" if contract is None else "no mechanisms"
    if args.format == "json":
        _print_json({"branch": name, "contract": str(path), "state": state, "ignored": plan.ignored(path),
                     **({"template": plan.template(name)} if contract is None else {})})
    elif contract is None:
        print(f"No contract for branch {name} yet. Write the feature's mechanisms into {path} (create the "
              f"folder), starting from this, then run `okl check --plan` again:\n\n{plan.template(name)}")
    else:
        print(f"{path} lists no mechanism under `## Mechanisms`. Write one sentence per mechanism there, "
              "each a bullet, then run `okl check --plan` again.")
    return 0


def _plan(client: Client, args: argparse.Namespace) -> int:
    """`okl check --plan`: this branch's contract's mechanisms and every lesson in scope, ordered by the
    words each shares with them, with the steps of planning (#546). okl calls no model: the agent picks
    and the person approves. Exit 0 when it ran (with no contract yet it prints the one to start from);
    2 with no branch to keep a contract for, no .okl/ to keep it in, a contract that is a link or
    unreadable, a later page of a plan that changed, a store that cannot be read, or a flag that does
    not apply."""
    refused = _review_flags_refused(args, "plan") or (
        "--format hook is for the hooks; the plan has none" if args.format == "hook" else None)
    if refused:
        print(f"okl check --plan: {refused}", file=sys.stderr)
        return 2
    found = _plan_contract(args)
    if isinstance(found, int):
        return found
    name, path, contract = found
    unreadable: tuple[type[Exception], ...] = (OKLUnreachableError, OKLRejectedError, OSError, *backend_errors())
    try:
        nodes = client.all_nodes()
    except unreadable as e:
        print(f"OKL UNREACHABLE — cannot list the lessons to plan against.\n{e}", file=sys.stderr)
        return 2
    repo = args.repo or client.repo
    by_id = {e["id"]: e for e in core.review_menu(nodes, repo, client.interests or None)}
    ordered = plan.order(list(by_id), {n.id: plan.lesson_text(n) for n in nodes}, contract["mechanisms"])
    result = {"repo": repo, "branch": name, "contract": str(path), "ignored": plan.ignored(path),
              "mechanisms": contract["mechanisms"], "planned": contract["lessons"], "unread": contract["unread"],
              "lessons": [by_id[i] for i in ordered]}
    try:
        text = None if args.format == "json" else plan.page(result, getattr(args, "page", 1),
                                                            _page_command(args, "--plan"), getattr(args, "of", None))
    except core.ReviewPageError as e:
        print(f"okl check --plan: {e}", file=sys.stderr)
        return 2
    if text is None:
        _print_json(result)
    else:
        print(text, end="")
    return 0


def _page_command(args: argparse.Namespace, *mode: str) -> str:
    """The command a later page repeats, quoted for a shell: the agent pastes it, and a branch, repo or
    interests list is the user's text (lesson n_adea7f2c7373). It carries every flag that changes which
    lessons are listed, or the later page would list others and be refused. A value that starts with
    `-` is written `--flag=value`: argparse reads it as the next flag otherwise, however it is quoted."""
    def flag(name: str, value: str) -> list[str]:
        return [f"{name}={value}"] if value.startswith("-") else [name, value]
    interests = getattr(args, "interests", None)
    return shlex.join(["okl", "check", *mode, *(flag("--repo", args.repo) if args.repo else []),
                       *(flag("--interests", interests) if interests is not None else [])])


def _print_briefing(result: dict[str, Any], args: argparse.Namespace) -> None:
    """The briefing as text, with the last push's review after it where there is one to show. The
    report is marked read only when it was shown: a file's briefing shows none, and marked it read
    anyway, so it was lost unshown."""
    review = _review_of_the_last_push(args)
    print(_briefing_text(result, args) + review)
    if review:
        mark_review_read()


def _review_of_the_last_push(args: argparse.Namespace) -> str:
    """What a task's briefing adds when the last push's review reported something and nobody has
    read it: the report, under a line that says what it is. Nothing for a file's briefing, which
    arrives beside a file the agent read and is about that file. The caller marks it read."""
    if getattr(args, "path", None):
        return ""
    report = unread_review()
    return f"\n\n{REVIEW_NOTE}{report}" if report else ""


def _review_flags_refused(args: argparse.Namespace, what: str = "review") -> str | None:
    """Why a flag given with --change or --plan does not apply, or None: those that shape a briefing
    would be ignored silently, and --format json holds every lesson, so a page of it means nothing."""
    if getattr(args, "limit", None) is not None or getattr(args, "compact", False) or args.format == "actions":
        return (f"--limit, --compact and --format actions shape a briefing; the {what} lists every lesson in "
                "scope, so they do not apply")
    page = getattr(args, "page", 1)
    if page < 1:
        return f"--page {page}: pages start at 1"
    if (page != 1 or getattr(args, "of", None) is not None) and args.format in ("json", "hook"):
        return f"--page and --of page the {what} for the agent; --format {args.format} does not"
    return None


def _review_note(client: Client, args: argparse.Namespace) -> None:
    """The Stop hook's note: nothing, without a git call, where the review is off; the note where
    it is on and the work changed something, here or in another worktree of the repo in the last
    hour, those named with the command for each; and, where it is on but git cannot list the change,
    a note saying so, since the hook discards stderr and a review that never ran would otherwise
    look like one with nothing to review."""
    if not client.review_after_writing:
        return
    try:
        _, files = changes.touched(args.change or None)
    except changes.ChangesError as e:
        print(f"REVIEW AFTER WRITING is on in this repo, but okl could not list the changes ({e})."
              + (" Run `okl check --change <the branch this work started from>` and follow its steps."
                 if isinstance(e, changes.NoBaseError) else ""))
        return
    # The Stop hook, asking again, says when it last asked: that work may be more than an hour old.
    asked = os.environ.get("OKL_ASKED_AT", "")
    ago = int(time.time()) - int(asked) + 1 if re.fullmatch(r"[0-9]{1,12}", asked) else 0
    elsewhere = changes.worktrees_with_recent_work(args.change or None, ago if ago > 0 else 3600)
    if files or elsewhere:
        print(core.REVIEW_NOTE)
    if elsewhere:
        print(core.review_note_worktrees(elsewhere, args.change or None,
                                         "since okl last asked" if ago > 0 else "in the last hour"))


_BRIEFED_BUCKETS = ("armed_gates", "relevant_defects", "live_retractions", "in_scope_tombstones",
                    "threat_prior_art", "rules", "vocabulary", "decisions", "context")


def _digest(text: str) -> str:
    """Sixteen hex characters of text's sha256; a path's undecodable bytes kept, not refused."""
    return hashlib.sha256(text.encode(errors="surrogatepass")).hexdigest()[:16]


def _briefed_record(session: str, where: str) -> Path:
    """The file that remembers which lessons `session` was briefed by file in `where` (_once_per_session):
    in the temp directory, as the Stop hook's marker is, and named by the session first, so that
    forget_briefed finds every record of a session whatever directory and repo made it."""
    place = f"{where}\0{session}"
    return Path(tempfile.gettempdir()) / f"okl-read-briefed-{_digest(session)}-{_digest(place)}"


def forget_briefed(session: str) -> int:
    """Forget every lesson `session` was briefed by file, in any directory, and give how many records
    went; raises OSError when one cannot be removed. A compaction replaces the lessons' text in the
    agent's context with a summary while the record still counted them read, so from then on a read
    of the file a lesson governs briefed nothing about it, for the rest of the session (#577)."""
    gone = 0
    for record in Path(tempfile.gettempdir()).glob(f"okl-read-briefed-{_digest(session)}-*"):
        record.unlink(missing_ok=True)
        gone += 1
    return gone


def _forget(args: argparse.Namespace) -> int:
    """`okl check --forget --session <id>`: forget which lessons the session was briefed by file, so
    the next read of a file a lesson governs briefs it in full again. The SessionStart hook runs it
    after a compaction or /clear. It reads no store, so it needs no config. Exit 0, or 2 when it
    cannot (no session given, or a record that cannot be removed), with the reason on stderr."""
    if not args.session:
        print("okl check --forget needs --session <id>: the session whose file briefings to forget",
              file=sys.stderr)
        return 2
    try:
        gone = forget_briefed(args.session)
    except OSError as e:
        print(f"okl check --forget: the file briefings of session {args.session} could not be "
              f"forgotten: {e}", file=sys.stderr)
        return 2
    print(f"okl: forgot {gone} record(s) of what session {args.session} was briefed by file; the next "
          "read of a file a lesson governs briefs that lesson in full")
    return 0


def _once_per_session(result: dict[str, Any], session: str, where: str) -> Callable[[list[str] | None], None]:
    """Drop from a file briefing the lessons this session was already briefed by file, unless
    drift marks one (stale, or never verified), and give back what remembers the rest (#94) once
    the briefing is out: given the ids it showed in full, only those, since a lesson a fitted
    briefing named on one line was not read (core.fitted_briefing); given None, all. A lesson the agent
    has read once need not fill its context again on every read of the file; a stale one is
    news each time. Remembered in the temp directory, per session, as the Stop hook's marker is,
    and per `where` (the directory okl runs from and its repo). Claude Code's hook anchors to one
    project, but another caller may pass one session id from several checkouts, and another
    store can hold the same seed id saying something else; moving within a repo costs a repeat,
    never a dropped lesson."""
    seen_file = _briefed_record(session, where)
    try:
        seen = set(seen_file.read_text().split())
    except OSError:
        seen = set()
    keep = lambda rec: rec.get("id") not in seen or bool(rec.get("drift"))  # noqa: E731 - a predicate named once
    for key in (*_BRIEFED_BUCKETS, "stale_warnings"):
        result[key] = [r for r in result.get(key) or [] if keep(r)]
    result["next_actions"] = [a for a in result.get("next_actions") or [] if keep(a)]
    result["match_count"] = sum(len(result[k]) for k in _BRIEFED_BUCKETS)
    briefed = {r["id"] for k in _BRIEFED_BUCKETS for r in result[k] if r.get("id")}

    def remember(shown: list[str] | None) -> None:
        read = (briefed if shown is None else briefed & set(shown)) - seen
        if read:
            # A temp directory that cannot be written costs a repeat, not the briefing.
            with contextlib.suppress(OSError):
                seen_file.write_text("\n".join(sorted(seen | read)) + "\n")
    return remember


def _print_prompt_hook(result: dict[str, Any], args: argparse.Namespace) -> None:
    """What okl's prompt hook prints (UserPromptSubmit, which GitHub Copilot CLI runs as well): the
    briefing into the model's context, in the shape each agent reads, and one line the person can
    see. OKL_QUIET=1 keeps the line out."""
    # The last push's review goes inside the context, with the briefing: printed after this object it
    # made the hook's output two things and no longer JSON, and a host that cannot parse the output
    # drops the briefing with it (found by CI's review of the change that added it).
    review = _review_of_the_last_push(args)
    # Empty when the room the report leaves is too small for the briefing's frame: then the report is
    # named, not shown, as it was when that frame came back over the budget (#587).
    text = _briefing_text(result, args, core.INLINE_LIMIT - core._size(review), notice=not review)
    whole = bool(text) and core._size(text) + core._size(review) <= core.INLINE_LIMIT
    if review and not whole:
        # A report too long to sit inline even beside the smallest briefing: printed, Claude Code would
        # show the agent a 2 KB preview of both, and the report would be marked read unread. Named
        # instead, and left unread.
        review = (f"\n\n## OKL: the lesson review of your last push reported findings too long to show "
                  f"here ({core._size(review):,} bytes)\nRead them whole in {unread_review_path()}. They "
                  "stay unread, and this note comes with each prompt, until `okl check --task \"...\"` "
                  "prints them in a terminal.")
        text = _briefing_text(result, args, core.INLINE_LIMIT - core._size(review))
    out = hook_context(getattr(args, "hook_event", None) or "UserPromptSubmit", text + review)
    quiet = os.environ.get("OKL_QUIET") == "1"
    lines = [] if quiet else [x for x in (core.briefing_notice(result), *_person_notes(result)) if x]
    if lines:
        out["systemMessage"] = " · ".join(lines)
    print(json.dumps(out))
    if review and whole:
        sys.stdout.flush()      # out, not buffered: a pipe closed at exit would lose a report marked read
        mark_review_read()      # once it is out, and not before


def _print_file_hook(result: dict[str, Any], args: argparse.Namespace) -> list[str] | None:
    """What okl's hook prints after a file is read: the lessons that govern it, framed by
    their own sha256 and byte count so a transcript shows whether they arrived whole (#94,
    REPORT §4aj), and nothing at all when no lesson does, since a line on every read of an
    ungoverned file would be noise. OKL_FRAME_LOG names a file that gets the same two values."""
    if not result.get("match_count"):
        return []
    body, shown = _briefing_shown(result, args, core.INLINE_LIMIT - 100)   # 100: room for the frame line
    digest, size = hashlib.sha256(body.encode()).hexdigest(), len(body.encode())
    frame = f"okl-briefing sha256={digest} bytes={size}"
    out = hook_context(getattr(args, "hook_event", None) or "PostToolUse", f"{frame}\n{body}")
    if os.environ.get("OKL_QUIET") != "1":
        out["systemMessage"] = (f"okl · {result['match_count']} lesson(s) governing "
                                f"{', '.join(result['paths'])} briefed to the agent")
    log = os.environ.get("OKL_FRAME_LOG")
    if log:
        try:
            with Path(log).open("a") as f:
                f.write(json.dumps({"sha256": digest, "bytes": size, "paths": result["paths"],
                                    "session": getattr(args, "session", None),
                                    "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}) + "\n")
        except OSError as e:
            print(f"okl: could not write OKL_FRAME_LOG: {e}", file=sys.stderr)
    print(json.dumps(out))
    return shown


# Below this, a handful of new lessons recorded without triggers do not earn a line on every prompt;
# `okl record` already asks for them one at a time.
OWN_UNTRIGGERED_NOTICE = 3


def cmd_triggers(args: argparse.Namespace) -> int:
    """List the store's own advice lessons that carry no triggers, with the text to draft them from.

    The calibrated decision reads a lesson's title, symptom, aliases and triggers; on a real
    store, giving recorded lessons triggers raised what it found (REPORT §4x). okl calls no
    model, so the drafting is the agent's: /triggers in Claude Code, or `okl update <id>
    --trigger "..."` by hand.
    """
    try:
        missing = core.lessons_without_triggers(Client().all_nodes())
    except (OKLUnreachableError, ValueError) as e:
        print(f"COULD NOT LIST — {e}", file=sys.stderr)
        return 2
    if getattr(args, "node_id", None):
        missing = [n for n in missing if n.id == args.node_id]
    if args.format == "json":
        _print_json([{"id": n.id, "type": n.type, "title": n.title, "symptom": n.symptom or "",
                      "body": n.body or "", "fix": n.fix or "", "aliases": n.aliases or ""} for n in missing])
        return 0
    if not missing:
        # Asked about one lesson, answer for that one, not for the store (review on #298).
        print(f"{args.node_id} needs no triggers: it has them, or it is not one of this store's own advice lessons"
              if getattr(args, "node_id", None) else "every advice lesson recorded in this store has triggers")
        return 0
    for n in missing:
        print(f"[{n.id}] {n.type} · {n.title}")
    print(f"\n{len(missing)} lesson(s) without triggers. For each, write about ten phrasings of the moments it "
          "applies, in a developer's own words, and add them with `okl update <id> --trigger \"...\"` "
          "(repeatable); /triggers in Claude Code drafts them.", file=sys.stderr)
    return 0


def _person_notes(result: dict[str, Any]) -> list[str]:
    """Lines for the person about how this briefing was made: bundled packs in this store that
    predate their triggers, which the calibrated decision reads (REPORT §4w; a pack of the
    repo's own is not bundled, so it never prompts this), a service that answered by a
    decision other than the one asked for, a warm model, hybrid search or reranker that was asked for and
    did not run, and lessons the warm model's index or the hybrid search's does not hold yet."""
    notes = []
    bundled = {f.stem for f in _bundled_seed_dir().glob("*.json")}
    behind = [p for p in result.get("packs_without_triggers") or [] if p in bundled]
    if behind:
        notes.append(f"okl · {len(behind)} bundled pack(s) here predate their triggers, so their lessons "
                     "are briefed less often: run `okl seed --refresh`")
    left = left_store()
    if left is not None:
        notes.append(f"okl · this worktree holds {len(left[1])} lesson(s) in a store of its own, from before okl used the "
                     "main checkout's here, and no briefing reads them: `okl doctor` names them")
    if result.get("decision_unavailable"):
        notes.append(f"okl · {result['decision_unavailable']}")
    if result.get("standing_unavailable"):
        notes.append(f"okl · briefed without its standing lessons: {result['standing_unavailable']}")
    if result.get("warm_unavailable"):
        # Asked for and not used: said where the person looks, not only in the JSON (review on #300).
        notes.append(f"okl · briefed without the warm model: {result['warm_unavailable']}")
    elif result.get("warm_unindexed"):
        # Some lessons have no vector yet, so the model cannot find them by meaning: the refresh ran out
        # of time or could not write the store, or the model is not running and this prompt asked it
        # nothing (no subject, a harness prompt), so no "briefed without" note above says so.
        notes.append(f"okl · {result['warm_unindexed']} lesson(s) recorded or changed since the warm model's index "
                     "are not in it yet, so it cannot find them by meaning: a local store's briefings each add what "
                     "they can, and `okl warm index` adds them all now")
    if result.get("hybrid_unavailable") not in (None, core.NO_SUBJECT):
        # Only the JSON said it, so a person who had turned the hybrid search on was briefed without it
        # on every prompt and never told (#635).
        notes.append(f"okl · briefed without the hybrid search: {result['hybrid_unavailable']}")
    elif result.get("hybrid_unindexed"):
        notes.append(f"okl · {result['hybrid_unindexed']} record(s) recorded or changed since `okl embed` are not in the "
                     "hybrid search's index, so it cannot find them by meaning: `okl embed`, run where the store is, "
                     "adds them all")
    if result.get("rerank_unavailable"):
        notes.append(f"okl · briefed without the reranker: {result['rerank_unavailable']}")
    own = result.get("lessons_without_triggers", 0)
    if own >= OWN_UNTRIGGERED_NOTICE:
        notes.append(f"okl · {own} of this store's own lessons have no triggers, so they are briefed less "
                     "often: `okl triggers` lists them for your agent to draft (/triggers in Claude Code)")
    return notes


def cmd_record(args: argparse.Namespace) -> int:
    """Write one record to the store.

    Validation errors (an unknown tag, a malformed scope) are the caller's mistake and
    exit 2 with the message, which names the vocabulary. A traceback would bury the one
    line that tells them how to fix the call.
    """
    if args.verified:
        # A stamp the recorder awards itself is the step grading its own homework. The
        # README said live verification refused this; it accepted it, silently, and the
        # shipped encoding-loop skill told agents to pass it. Found checking a launch post
        # that claimed "never by assertion". Historical receipts still import via `okl seed`.
        print("okl record --verified is refused: a lesson is verified by running a check, not "
              "by saying so.\n  Record it without --verified, then run `okl verify <id>` to see the "
              "tests that touch its files, or ask your agent to prove it.\n  (Importing historical, "
              "already-verified records? Use okl seed.)", file=sys.stderr)
        return 2
    if getattr(args, "replace", False) and not args.id:
        print("okl record --replace needs --id: it overwrites the lesson with that id. Without "
              "one there is nothing to replace.", file=sys.stderr)
        return 2
    client = Client()
    kwargs = dict(type=args.type, title=args.title, scope=args.scope,
                  applies_to=getattr(args, "applies_to", None),
                  body=args.body, status=args.status, found_by=args.found_by,
                  ttl_days=args.ttl_days, owner=args.owner,
                  files=args.files, symptom=args.symptom, fix=args.fix, tags=args.tags,
                  aliases=_join_aliases(getattr(args, "aliases", None)),
                  triggers=getattr(args, "triggers", None),
                  id=args.id, replace=getattr(args, "replace", False) or None)
    if args.repo:
        kwargs["repo"] = args.repo
    try:
        node_id = client.record(**{k: v for k, v in kwargs.items() if v is not None})
    except ValueError as e:
        # An unknown tag or a malformed scope is the caller's mistake, and the exception
        # text names the vocabulary they need. A traceback buries that under a stack.
        print(f"NOT RECORDED — {e}", file=sys.stderr)
        return 2
    except OKLNoAnswerError as e:
        # The service took the request before the answer was lost, so the lesson may be
        # stored. "NOT RECORDED" sent people to record it again, and without --id the
        # second write is a second lesson.
        again = (f"check with `okl show {args.id}` before recording it again"
                 if args.id else
                 "check with `okl search` before recording it again, or it may be stored twice")
        print(f"MAYBE RECORDED — the service may have stored this lesson; {again}.\n{e}",
              file=sys.stderr)
        return 2
    except OKLUnreachableError as e:
        print(f"NOT RECORDED — {e}", file=sys.stderr)
        return 2
    print(node_id)
    if not kwargs["triggers"] and args.type != "Vocabulary":
        # The default decision (REPORT §4w) briefs a lesson only when a prompt shares enough of
        # its title, symptom, aliases and triggers; a lesson recorded without triggers is the
        # one it misses. stdout stays the bare id, for scripts.
        print(f"okl: no --trigger. A lesson is briefed when a prompt shares three subject words (or "
              f"two rare ones) with its title, symptom, aliases and triggers. Add the request or error "
              f"that led here: okl update {node_id} --trigger \"...\" (repeatable).", file=sys.stderr)
    if args.files:
        # Recorded: a check is the next step, not a condition of keeping it (#377).
        print(f"okl: {core.unproven_watch(node_id)}", file=sys.stderr)
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    """Change the given fields of one lesson, keeping the rest, its proof and its dates.

    Exit 2, with the reason and nothing on stdout, for an unknown id, nothing to change,
    an empty required field or a rejected value; the lesson is left as it was.
    """
    fields = {k: getattr(args, k, None) for k in core.UPDATABLE_FIELDS}
    fields["aliases"] = _join_aliases(fields.get("aliases"))
    client = Client()
    try:
        before = client.get(args.node_id)   # nothing is sent yet: any failure is NOT UPDATED
        node = _send_update(client, args.node_id, fields)
    except (OKLUnreachableError, ValueError) as e:
        print(f"NOT UPDATED — {e}", file=sys.stderr)
        return 2
    if node is None:
        return 2
    print(f"✓ updated {node['id']} — {node['title']}")
    if node.get("verified_at") is not None:
        print("  proof kept")
    elif before and before.get("verified_at") is not None:
        rerun = ("re-run its stored check: okl reverify" if node.get("verified_by")
                 else f"prove it again: okl verify {node['id']} --run \"<check>\" "
                      "--expect \"<signal>\"")
        print(f"  proof cleared: its governed files changed, and a check of other files proves "
              f"nothing about these.\n  To {rerun}")
    elif node.get("files") and before and not core.same_files(before.get("files"), node.get("files")):
        # Files given to a lesson no check had proved: the same red gate as recording it with
        # them (#377).
        print(f"  {core.unproven_watch(node['id'])}")
    if fields.get("files") is not None or (before and (before.get("files") or None) != (node.get("files") or None)):
        # The committed snapshot CI's drift gate reads still showed the old files as proven:
        # green in CI while the store said stale (review of okl R1). Asked by what was given too: a retry
        # after a lost answer finds the store changed already, and the file still has the old ones.
        _refresh_snapshot(node, why="its governed files changed")
    elif fields.get("ttl_days") is not None:
        # CI judges the limit the committed file holds. Asked by what was given, as for files.
        _refresh_snapshot(node, why="its time limit")
    if node["id"].startswith("seed:"):
        # The pack owns what it says: the next `okl seed` of it puts that back. A field it leaves
        # out keeps the store's value (#214).
        print(f"  note: {node['id']} comes from a seed pack, and the next `okl seed` of that "
              "pack restores every field the pack sets (one it leaves out keeps this value). "
              "To keep this change, edit the pack too.", file=sys.stderr)
    return 0


def _send_update(client: Client, node_id: str, fields: dict[str, Any]) -> dict | None:
    """Send the update; on a lost answer say MAYBE UPDATED and return None. Other errors
    propagate: the request was refused or never sent, so NOT UPDATED is the truth."""
    try:
        return client.update(node_id, **fields)
    except OKLNoAnswerError as e:
        print(f"MAYBE UPDATED — the service may have applied this; running it again is "
              f"safe.\n{e}", file=sys.stderr)
        return None


def cmd_retire(args: argparse.Namespace) -> int:
    """Retire one lesson with a reason; exit 2, writing nothing, for anything refused."""
    try:
        node = Client().retire(args.node_id, args.reason, by=args.by, obsolete=args.obsolete)
    except OKLNoAnswerError as e:
        print(f"MAYBE RETIRED — the service may have applied this; running it again is "
              f"safe.\n{e}", file=sys.stderr)
        return 2
    except (OKLUnreachableError, ValueError) as e:
        print(f"NOT RETIRED — {e}", file=sys.stderr)
        return 2
    effect = {"retracted": "briefed from now on as AVOID, so nobody restates it as fact",
              "obsolete": "no longer briefed",
              "superseded": f"left out of briefings, which point to [{args.by}] instead"}
    print(f"✓ retired {node['id']} — {node['title']}\n  {node['status']}: "
          f"{effect.get(node['status'], node['status'])}")
    print("".join(f"  {line}\n" for line in core.encoded_by_note(node, args.by)), end="")
    if watched(node.get("files"), node.get("ttl_days")):
        # Drift skips a retired lesson; the committed snapshot CI reads must say so too, or
        # the local gate and CI's disagree (review of okl R2).
        _refresh_snapshot(node, why="its retirement")
    return 0


def _since_ms(args: argparse.Namespace, transcript: str | None) -> int | None:
    """Where `okl recap`'s window begins, in epoch milliseconds, or None, said on stderr, when --since cannot be read."""
    from .. import recap
    try:
        return recap.window_start(args.since, transcript, int(time.time() * 1000))
    except ValueError:
        print(f"okl recap: cannot read --since {args.since!r}; give ISO 8601 or 90m, 6h, 2d.", file=sys.stderr)
        return None


def cmd_recap(args: argparse.Namespace) -> int:
    """The lessons a session touched, for the Stop question (okl review R4): those it was
    briefed on, from its transcript, and those whose governed files it changed. Prints
    nothing when it touched none. Exit 2 when the store or --since cannot be read."""
    from .. import recap
    from .verification import _snapshot_path
    client = Client()
    repo_dir = str(_snapshot_path().parent)
    if getattr(args, "log_review", False) or getattr(args, "reviews", False):
        return _recap_reviews(client, repo_dir, args)
    if not client.configured:
        print("OKL NOT CONFIGURED — no store to recap from.", file=sys.stderr)
        return 2
    try:
        nodes = client.all_nodes()
    except OKLUnreachableError as e:
        print(f"OKL UNREACHABLE — no recap.\n{e}", file=sys.stderr)
        return 2
    if getattr(args, "report", False):
        return _recap_report(client, repo_dir, args)
    since = _since_ms(args, None) if args.since else None
    if args.since and since is None:
        return 2
    result = recap.recap(nodes, client.repo, repo_dir, args.transcript, since_ms=since, limit=args.limit)
    print(recap.render(result), end="")
    return 0


def _log_skipped(client: Client) -> str | None:
    """Why `okl recap --log-review` writes nothing here, or None when it may: a directory never set
    up with `okl init` (a store URL exported does not enroll it), a repo that turned the review
    after writing off, or one that turned the log off. A setting okl cannot read raises ValueError."""
    if _find_config() is None:
        return "this directory was never set up with `okl init` (no .okl/config.json)"
    if not client.review_after_writing:
        return "the review after writing is off here, so there is no review to log"
    if not client.review_log:
        return "the review log is off here (OKL_REVIEW_LOG=0, or review_log false in .okl/config.json)"
    return None


def _review_plan(client: Client, args: argparse.Namespace) -> tuple[bool, str | None]:
    """What the review commands will do: (whether to write a row, the reason to refuse with exit 2
    or None). A row that is skipped is said on stderr, and is not a refusal."""
    if args.report:
        return False, "okl recap: --report does not combine with --log-review or --reviews; run them apart."
    if args.log_review and not args.transcript:
        return False, "okl recap --log-review needs --transcript <path>, the session's transcript."
    skipped = None
    if args.log_review:
        try:
            skipped = _log_skipped(client)
        except ValueError as e:
            return False, f"okl recap: {e}"
    if skipped:
        print(f"nothing logged: {skipped}.", file=sys.stderr)
    writing = bool(args.log_review and not skipped)
    if writing or args.reviews:
        if not client.configured:
            return False, "OKL NOT CONFIGURED — no store to recap from."
        if client.mode != "local":
            return False, ("okl recap --log-review and --reviews use the local store; a shared service "
                           "keeps its own.")
    return writing, None


LOG_DEADLINE = 4     # seconds the log step may take; the Stop hook's own watchdog TERMs it at 4 and KILLs at 5


class _LogDeadline(BaseException):
    """The log step ran out of time. Not an Exception, so the reader's own `except Exception` cannot
    swallow it and go on to write a row from what it had read."""


@contextlib.contextmanager
def _deadline(seconds: int) -> Any:
    """Raise `_LogDeadline` in the block if it runs past `seconds`: a SIGALRM of this process's own, so a
    log started through a launcher that the hook's kill reaches only in part still ends by itself. Only
    where there is a SIGALRM and this is the main thread; elsewhere the block has no limit. The handler
    and any alarm that was already set are put back, the alarm with the time it had left."""
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def fire(_signum: int, _frame: Any) -> None:
        raise _LogDeadline
    previous = signal.signal(signal.SIGALRM, fire)
    started = time.monotonic()
    earlier = signal.alarm(seconds)           # the seconds an alarm set before this one still had to run
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        if earlier:
            signal.alarm(max(1, earlier - math.ceil(time.monotonic() - started)))


def _log_step(client: Client, args: argparse.Namespace, repo_dir: str) -> None:
    """Write the session's review row. Past `LOG_DEADLINE` this step is abandoned, quietly, and the
    command goes on: with `--reviews` beside it the report is still printed."""
    from .. import recap
    try:
        with _deadline(LOG_DEADLINE):
            store = client._local_store()
            readings, written = recap.log_review(store, client.repo, args.transcript, repo_dir)
            _say_logged(readings, written, args.transcript)
            _say_state(readings)
    except _LogDeadline:
        pass


def _recap_reviews(client: Client, repo_dir: str, args: argparse.Namespace) -> int:
    """`okl recap --log-review` and `--reviews`: write the session's review row, and read the log
    back (#464). `--log-review` exits 0 whatever the transcript held, and whether it logged or
    not; it exits 2 for a usage error, a service, a setting it cannot read, or a store it cannot
    write. Its status goes to stderr, so `--reviews --format json` stays one JSON document."""
    from .. import recap
    writing, refusal = _review_plan(client, args)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    if args.log_review and not writing and _find_config() is not None and client.review_after_writing:
        # The log is off, and the Stop hook still has to know whether the review is over.
        with contextlib.suppress(_LogDeadline), _deadline(LOG_DEADLINE):
            _say_state(recap.own_reviews(reviewlog.read_reviews(args.transcript), repo_dir))
    if not (writing or args.reviews):
        return 0
    since = _since_ms(args, None) if args.reviews and args.since else 0
    if since is None:
        return 2
    try:
        if writing:
            _log_step(client, args, repo_dir)
        if args.reviews:
            store = client._local_store()
            data = recap.reviews_report(store, client.repo, since_ms=since, top=args.limit)
            data["same_diff"] = recap.same_diff_report(
                store, client.repo, repo_dir, lambda base, head: changes.diff_id(base, head, repo_dir), since_ms=since)
            data["at_a_push"] = recap.push_reviews_report(store, repo_dir, since_ms=since, top=args.limit)
            print(json.dumps(data, indent=2) if args.format == "json" else
                  recap.render_reviews(data) + recap.render_push_reviews(data["at_a_push"]), end="")
    except backend_errors() + (OSError, OKLNotConfiguredError) as e:
        print(f"okl recap: the review log cannot be used: {e}", file=sys.stderr)
        return 2
    return 0


def _say_state(readings: list[Any] | None) -> None:
    """How the session's last review stands, on stderr: the Stop hook reads this line."""
    if readings and readings[-1].state:
        print(f"the last review: {readings[-1].state}", file=sys.stderr)


def _say_logged(readings: list[Any] | None, written: bool, transcript: str) -> None:
    """One line on what `okl recap --log-review` did, on stderr; the Stop hook discards it."""
    if readings is None:
        print(f"okl recap: cannot read {transcript}; nothing logged.", file=sys.stderr)
    elif not written:
        print("nothing logged: the session neither asked for a review nor ran one.", file=sys.stderr)
    else:
        logged = [r for r in readings if r.loggable]
        n, ran, agents = len(logged), sum(r.ran for r in logged), sum(len(r.checks) for r in logged)
        print(f"logged session {logged[0].session}: {n} review{'' if n == 1 else 's'} ({ran} run, "
              f"{n - ran} asked for and not run), {agents} sub-agent{'' if agents == 1 else 's'}.",
              file=sys.stderr)


def _recap_report(client: Client, repo_dir: str, args: argparse.Namespace) -> int:
    """`okl recap --report`: how the session went, from the local store's logs (#279)."""
    from .. import recap
    if client.mode != "local":
        print("okl recap --report reads the local store's logs; a shared service keeps its own.",
              file=sys.stderr)
        return 2
    since = _since_ms(args, args.transcript)
    if since is None:
        return 2
    now = int(time.time() * 1000)
    data = recap.report(client._local_store(), client.repo, repo_dir, since_ms=since, now_ms=now,
                        top=args.limit)
    if args.format == "json":
        print(json.dumps(data, indent=2))
    else:
        print(recap.render_report(data), end="")
    return 0


def _join_aliases(given: list[str] | None) -> str | None:
    """`--alias a --alias b` as the stored field, "a; b"; `--alias ""` alone clears it."""
    if given is None:
        return None
    return "; ".join(a.strip() for a in given if a.strip())


def cmd_show(args: argparse.Namespace) -> int:
    """Print one lesson by id, with its proof. Exit 2 when there is no such lesson."""
    try:
        node = Client().get(args.node_id)
    except (OKLUnreachableError, ValueError) as e:
        print(f"COULD NOT SHOW — {e}", file=sys.stderr)
        return 2
    if node is None:
        print(f"no lesson with id {args.node_id!r}", file=sys.stderr)
        return 2
    if args.format == "json":
        _print_json(node)
    else:
        print(_render_lesson(node))
    return 0


def _render_lesson(n: dict[str, Any]) -> str:
    """One lesson as `okl show` prints it: the fields it has, then its proof."""
    def day(ms: int | None) -> str:
        if not ms:
            return "?"
        return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%d %H:%MZ")

    out = [f"[{n['id']}] {n['type']} · {n['scope']} · created {day(n.get('created_at'))}",
           f"  {n['title']}"]
    labels = (("symptom", "symptom"), ("aliases", "aliases"),
              ("body", "cause" if n.get("symptom") else "body"),
              ("fix", "fix"), ("tags", "tags"), ("applies_to", "applies to"),
              ("files", "governs"), ("status", "status"), ("found_by", "found by"),
              ("owner", "owner"), ("ttl_days", "ttl days"))
    out += [f"  {label}: {n[key]}" for key, label in labels if n.get(key) not in (None, "")]
    if n.get("triggers"):
        out.append("  triggers:")
        out += [f"    - {t}" for t in n["triggers"].splitlines() if t.strip()]
    past = " (STALE — past its ttl; re-verify)" if n.get("stale") else ""
    if n.get("verified_at"):
        on = f" on commit {n['verified_commit'][:12]}" if n.get("verified_commit") else ""
        evidence = n.get("verified_by") or "(no evidence recorded)"
        out.append(f"  verified {day(n['verified_at'])}{on}: {evidence}{past}")
        # What that proof reaches (#524). A check that passed says the rule was true of the code
        # then; said or not, only one that reads every file says anything about code written later.
        out.append("  its check is claimed to cover new code: every file the rule applies to, ones not yet written included"
                   if n.get("covers") == "new-code" else
                   "  its check covers the code as it stood: nothing says it reads code written since "
                   f"(if it does: okl verify {n['id']} --run \"<check>\" --covers new-code)")
    elif n.get("verified_by"):
        out.append(f"  not proven for its current files; its stored check: {n['verified_by']}"
                   f" (okl reverify re-runs it){past}")
    else:
        out.append(f"  not proven yet: okl verify {n['id']} --run \"<check>\" --expect \"<signal>\"{past}")
    for b in n.get("built_on_retired") or []:
        by = f", replaced by [{core.shown(b['by'])}]" if b.get("by") else ""
        out.append(f"  built on a retired lesson: [{core.shown(b['id'])}] {core.shown(b['title'])} ({b['status']}{by}); check that this one still holds")
    for r in n.get("retirements") or []:
        by = f" by [{r['by']}]" if r.get("by") else ""
        out.append(f"  retired {day(r['at'])} as {r['kind']}{by}: {r['reason']}")
    counts = n.get("check_counts") or {}
    if counts.get("passed") or counts.get("failed"):
        line = f"  checks: {counts.get('passed', 0)} passed, {counts.get('failed', 0)} failed"
        last = n.get("last_failed_check")
        if last:
            line += f"; last failed {day(last['at'])} ({last['outcome']}): `{last['command']}`"
        out.append(line)
    out.append("  (whether its governed code changed since: okl drift)")
    return "\n".join(out)


def cmd_link(args: argparse.Namespace) -> int:
    """Join two records with a typed edge (e.g. a Gate CATCHES a Defect).

    Edges are what let a briefing say WHY a gate is armed rather than just naming it.
    With --remove, take that edge away; exit 2 when there is none. An ENCODES between ids the store
    does not hold is refused too (exit 2): it was accepted with a tick, and a mistyped id then never
    gave the notice the link is for. Other relations may name what is not a lesson, as RECURS_IN
    names a repo; a seed pack may link to a pack not loaded here, and does not come through this.
    """
    if args.remove:
        try:
            Client().unlink(args.src, args.rel, args.dst)
        except OKLNoAnswerError as e:
            print(f"MAYBE REMOVED — the service may have applied this; running it again is safe, and says "
                  f"there is no such link if it did.\n{e}", file=sys.stderr)
            return 2
        except (OKLUnreachableError, ValueError) as e:
            print(f"NOT REMOVED — {e}", file=sys.stderr)
            return 2
        print(f"✓ removed {args.src} -[{args.rel}]-> {args.dst}")
        return 0
    client = Client()
    if args.rel == "ENCODES":
        missing = [i for i in dict.fromkeys((args.src, args.dst)) if not _holds(client, i)]
        if missing:
            print(f"NOT LINKED — no lesson with id {', '.join(repr(i) for i in missing)}: an ENCODES link joins two "
                  "lessons this store holds. `okl search <words>` finds an id.", file=sys.stderr)
            return 2
    client.link(args.src, args.rel, args.dst)
    print(f"✓ {args.src} -[{args.rel}]-> {args.dst}")
    return 0


def _holds(client: Client, node_id: str) -> bool:
    """Whether the store holds a lesson `node_id`; True where the service is too old to be asked."""
    try:
        return client.get(node_id) is not None
    except OKLRejectedError as e:
        if e.status == 404:
            return True
        raise


def cmd_search(args: argparse.Namespace) -> int:
    """Free-text search across the encoded body.

    Distinct from `check`: search answers "what do we know about X", check answers
    "what applies to the task I am about to start" and applies scope, interest and
    cutoff filtering on the way.
    """
    client = Client()
    # A wrong --scope used to return an empty list and exit 0, which reads as "this repo
    # has learned nothing" when it actually means "you typed the scope wrong". `--scope
    # repo` is the obvious guess and silently found nothing, because the stored form is
    # `repo:<name>`. Reporting an empty result and a misspelling identically is the
    # silence-as-safety failure `check` already refuses to make about an empty store.
    scope = args.scope
    if scope:
        if scope in ("repo", "local", "this"):
            scope = f"repo:{client.repo}"          # shorthand: the configured repo
        elif scope != "org" and not (scope.startswith("repo:") and scope[5:].strip()):
            print(f"REFUSING: --scope {scope!r} is not a scope. Use 'org', 'repo:<name>', "
                  f"or 'repo' for this repo ({client.repo}).", file=sys.stderr)
            return 2
    results = client.search(args.query, scope=scope,
                            node_types=args.type, limit=args.limit)
    # A well-formed scope naming a repo the store has never heard of is almost certainly a
    # typo, and returns the same empty list as a real repo that has recorded nothing yet.
    # Distinguish them the way `check` distinguishes "no rules apply" from "empty store" —
    # a warning, never a refusal, because a fresh repo legitimately has no records.
    if not results and scope and scope.startswith("repo:"):
        known = sorted({n["scope"] for n in client.search("", limit=10_000)
                        if n["scope"].startswith("repo:")})
        if known and scope not in known:
            print(f"note: no record anywhere carries scope {scope!r}. The store knows "
                  f"{', '.join(known)} — check for a typo.", file=sys.stderr)
    if args.format == "json":
        _print_json(results)
    else:
        for r in results:
            tag = " (STALE)" if r.get("stale") else ""
            print(f"[{r['type']:10}] {r['scope']:16} {r['title']}{tag}")
    return 0


def cmd_dedup(args: argparse.Namespace) -> int:
    """Report records that look like near-duplicates of each other.

    A review aid, never an auto-merge. Whether two similar records are "the same" is a
    judgment about intent, and the measured score bands for true paraphrases and for
    genuinely-distinct-but-related records overlap (see core.DEDUP_THRESHOLD). Deciding
    that automatically would delete real records.

    Duplicates are not merely untidy now that `check` applies a top-k cutoff: two records
    saying the same thing both get injected, spend the budget twice, and can push a third
    relevant record out of the briefing entirely.

    Only records a briefing can show are compared. A superseded or obsolete one is briefed no
    more: comparing it reported a pair its own advice (okl retire --by) had settled, with exit
    1, and a refresh after a pack rename (#379) supersedes each old id by its copy, a pair per
    record. A retracted one stays in: it is briefed as AVOID, so a live record repeating it puts
    a warning and its advice in one briefing (CodeRabbit on #387).

    Exit 1 when it finds candidate pairs, 0 when it finds none, 2 when okl is not
    configured here.
    """
    client = Client()
    if not client.configured:
        print("OKL NOT CONFIGURED — run `okl init` here, or `okl connect <url>`.", file=sys.stderr)
        return 2
    nodes = [n for n in client.all_nodes() if n.status not in core._UNBRIEFED]
    store = client._local_store() if client.mode == "local" else None
    idf = core._idf(store) if store is not None else {}

    seen: set[tuple[str, ...]] = set()
    pairs = []
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            score = core.duplicate_score(a, b, idf)
            if score >= args.threshold:
                key = tuple(sorted((a.id, b.id)))
                if key not in seen:
                    seen.add(key)
                    pairs.append((score, a, b))
    pairs.sort(key=lambda p: -p[0])

    if not pairs:
        print(f"OKL dedup: OK — no pair of the {len(nodes)} records scores at or above "
              f"{args.threshold}.")
        return 0

    print(f"OKL dedup: {len(pairs)} candidate pair(s) at or above {args.threshold}, "
          f"out of {len(nodes)} records.\n"
          "These are candidates for a human to rule on, not confirmed duplicates.\n")
    for score, a, b in pairs[: args.limit]:
        print(f"  {score:.2f}")
        for n in (a, b):
            mark = " · RETRACTED, briefed as AVOID" if n.status == "retracted" else ""
            print(f"    [{n.id}] {n.type} · {n.scope}{mark}")
            print(f"       {n.title}")
            if n.symptom:
                print(f"       symptom: {n.symptom[:88]}")
        print()
    if len(pairs) > args.limit:
        print(f"  ... {len(pairs) - args.limit} more (raise --limit)")
    print("Resolve by deciding which record is the one to keep, then retire the other:\n"
          "  okl retire <other> --by <kept> --reason \"...\"\n"
          "Briefings then point from it to the one kept. Nothing is deleted: the record "
          "that it was once believed stays.")
    if any(n.status == "retracted" for _s, a, b in pairs[: args.limit] for n in (a, b)):
        # Retiring the retracted one --by the live one would supersede it, and its AVOID
        # warning would leave every briefing (CodeRabbit on #387).
        print("\nA pair with a RETRACTED record is not two copies to merge: never retire the "
              "retracted one --by the other, which drops its AVOID warning from every briefing. "
              "If the live one repeats the retracted advice, retract it too:\n"
              "  okl retire <live> --reason \"wrong: ...\"\n"
              "If it is the correction, keep both.")
    return 1


def cmd_bootstrap(args: argparse.Namespace) -> int:
    """Propose starter nodes from repo signals into a reviewable okl-bootstrap.json."""
    from .. import bootstrap
    repo = args.repo or Client().repo
    proposal = bootstrap.propose_nodes(repo, repo_dir=args.repo_dir)
    out = Path(args.out)
    out.write_text(json.dumps(proposal, indent=1))
    n = len(proposal["nodes"])
    print(f"✓ proposed {n} starter record(s) → {out}")
    if n == 0:
        print("  Nothing found. This command reads only git history and file names, so it")
        print("  comes up empty on young repos and on ones whose history is uninformative.")
    print("  Review + edit (set scope, add symptom/cause/fix, delete noise), then:")
    print(f"    okl seed {out}")
    print("\n  Better: in Claude Code, run /seed-from-codebase (stamped by `okl scaffold`;")
    print("  another agent can follow .claude/commands/seed-from-codebase.md). It reads the")
    print("  code itself — the guard rails, the CI config, the fix commits — and proposes")
    print("  records with a file:line citation each.")
    return 0
