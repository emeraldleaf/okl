"""`okl on-edit`: run the approved lessons' checks after the agent edits a file in the repository
(#435, #450), those governing the edited file first.

A lesson can name the files it governs and carry the command that proves it, but the command
ran only when a person ran `okl verify` or `okl reverify`; the gates notice only that a governed
file changed. A lesson handed over alone changed the code where the same lesson in a list of ten
mostly did not (REPORT §4ax), and a failing check is not a list item. So after an edit, the
approved checks run, those of the lessons governing the edited file first, and a failure goes
straight back to the agent beside its edit.

Only checks a person approved run. The commands come from the store, which on a shared service
holds records other people wrote, and stored data reaching a shell unasked is how a shared
store becomes remote code execution (lesson n_adea7f2c7373). So `okl on-edit add` shows each
command and asks, and the approval is the command's hash: a check whose stored command changes
afterwards is not run until it is approved again. The command runs through `okl verify`'s own
runner, the one place okl hands a confirmed command to a shell. Nothing here stamps a lesson
verified or blocks an edit: verification stays `okl verify`, on a commit.

A lesson's files say where it was found, not everywhere it holds. A lesson whose check CI already
runs is given none (#39), many rules hold wherever code does what they are about, and a lesson tied
to one file can be broken in another its files never name (#450). Tied to files only, the hook would
have run a check for 4 of REPORT §4bf's 61 confirmed breaks. So every approved check runs after any
edit inside the repository: those of the lessons governing the edited file first, since the budget
is spent in order, then the rest. Files decide the order, and drift; never whether a check runs.
For a check CI runs, this changes when a break is found, at the edit rather than at the push, not
whether.

A check that cannot fit in what is left of an edit's budget is not dropped: it runs in the
background, after the hook has returned, with its whole --timeout, and its result comes with the
next edit's checks (`okl on-edit later` shows it before then). Only said as skipped, the agent read
the edit as every check passing until CI ran (the 2026-12-09 sweep of silent drops, #573). One
runner per working tree drains a queue kept in that tree's own git directory, and it re-reads the
store and the approvals before each check, so a command changed since it was queued does not run.

Which checks are quick enough to run after every edit is the person's call, made from each check's
time (#467): `okl verify` and `okl reverify` log how long each run took, and `okl on-edit add
--quick` offers the lessons whose stored check last passed in at most `--under` seconds, each shown
and approved on one yes, pinned as one named by id is. A check never timed is listed apart and never
offered: its time is unknown, not short, and `okl reverify --untimed` re-runs such checks once, on
the person's yes, to time them. Runs here are neither logged nor timed, so an edit never
adds to the check log: `okl recap` counts a logged run as a stale lesson re-checked, and changing
what counts there is not this command's to do.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import core
from ..client import (
    Client,
    OKLUnreachableError,
    _find_config,
    _repo_relative,
    project_root,
    save_config,
)
from ..store import RETIRED_STATUSES
from .verification import CheckResult, _run_check, _stored_check, shown

if TYPE_CHECKING:
    from ..store import Node

KEY = "on_edit"          # in .okl/config.json: {lesson id: approval hash}
TIMEOUT = 30             # seconds one check may take at edit time
BUDGET = 50              # seconds for every check one edit runs, from okl's start
HOOK_TIMEOUT = 60        # seconds okl registers the edit hook with, so Claude Code stops it there
QUICK = 10               # seconds: `okl on-edit add --quick` offers the checks whose last pass took at most this
LATER = "okl-on-edit"    # the background checks' folder, in the working tree's own git directory
LATER_OFF = "OKL_ON_EDIT_BACKGROUND"   # "0" or "off": a check that does not fit is said, not run later


def approval(run: str, expect: str | None) -> str:
    """What an approval pins: the exact command and the signal it must print, as one JSON
    pair, so no command and signal can be rearranged into another with the same hash."""
    return hashlib.sha256(json.dumps([run, expect or ""]).encode()).hexdigest()


def cmd_on_edit(args: argparse.Namespace) -> int:
    """List the approved edit-time checks, approve or drop some by id, or run them after an edit to
    the files given. Exit 2 when there is no config here or the store cannot be read, an id
    cannot be approved, or approval was not given; `run` exits 1 when a check failed."""
    started = time.monotonic()
    try:
        if getattr(args, "action", None) == "later":   # reads the store itself, before each check it runs
            if _find_config() is None:
                print("okl on-edit: no .okl/config.json here or above: run okl init first", file=sys.stderr)
                return 2
            return _later(project_root(), drain_first=getattr(args, "run", False))
        return _on_edit(args, started)
    # A crash exits 1 with nothing on stdout, which the hook and any caller read as a finding with
    # nothing to say, and the approved checks then never ran unnoticed (a corrupt store, a
    # malformed config: review of #441). Anything unforeseen is a could-not-run.
    except Exception as e:  # noqa: BLE001 - see above
        print(f"okl on-edit: could not run: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


def _on_edit(args: argparse.Namespace, started: float) -> int:
    path = _find_config()
    if path is None:
        print("okl on-edit: no .okl/config.json here or above: run okl init first", file=sys.stderr)
        return 2
    config = json.loads(path.read_text())
    raw = config.get(KEY) or {}
    if not isinstance(raw, dict):
        print(f"okl on-edit: `{KEY}` in {path} must map lesson ids to approvals; fix or remove it",
              file=sys.stderr)
        return 2
    approved = {str(k): str(v) for k, v in raw.items()}
    client = Client()
    try:
        nodes = {n.id: n for n in client.all_nodes()}
    except OKLUnreachableError as e:
        print(f"okl on-edit: the store could not be read ({e})", file=sys.stderr)
        return 2
    args.action = args.action or "list"
    if args.action == "run":
        return _run(args, project_root(), approved, nodes, client.repo, started=started)
    change = {"add": _add, "remove": _remove}.get(args.action)
    code = change(args, approved, nodes, client) if change else None
    if code:
        return code
    if change and approved != (config.get(KEY) or {}):
        if approved:
            config[KEY] = approved
        else:
            config.pop(KEY, None)
        save_config(config, path.parent.parent)
    _list(approved, nodes, client)
    return 0


def _why_not(node: Node | None, repo: str) -> str | None:
    """Why a lesson cannot have an edit-time check, or None when it can: the first reason that
    holds, in order."""
    if node is None:
        return "no lesson has this id"
    check = _stored_check(node.verified_by)
    hidden = check is not None and not all(
        s.isprintable() for s in (check[0], check[1] or "", node.title, node.files or ""))
    reasons = (
        (node.status in RETIRED_STATUSES, f"it is retired ({node.status})"),
        (node.scope not in ("org", f"repo:{repo}"), f"it belongs to another repository ({shown(node.scope)})"),
        (check is None, "it has no stored check: prove it first with "
                        f"okl verify {shown(node.id)} --run \"<check>\" --expect \"<signal>\""),
        # What the person approves must be what runs: a control code, a zero-width or a direction
        # mark can show one command over another (review of #441; issue #185).
        (hidden, "its command, signal, title or files hold a control, format or separator character "
                 "(an escape code, a zero-width or a direction mark, a line break), which a terminal "
                 "can use to show one command over another, so it cannot be approved: fix the lesson "
                 "first"),
    )
    return next((why for bad, why in reasons if bad), None)


def _add(args: argparse.Namespace, approved: dict[str, str], nodes: dict[str, Node], client: Client) -> int | None:
    """Show each command and approve them on the person's yes, or --yes; None when approved. With
    --quick, the lessons shown are the quick ones (_add_quick), not ones named by id."""
    wanted = list(dict.fromkeys(args.targets))
    under = getattr(args, "under", None)
    if getattr(args, "quick", False):
        if wanted:
            print("okl on-edit add: --quick chooses the lessons by their checks' time; name lessons by id "
                  "or pass --quick, not both", file=sys.stderr)
            return 2
        return _add_quick(args, approved, nodes, client, QUICK if under is None else under)
    if under is not None:
        print("okl on-edit add: --under goes with --quick, which chooses the lessons by it", file=sys.stderr)
        return 2
    if not wanted:
        print("okl on-edit add: name the lessons by id (okl on-edit lists the ones that can be added), or "
              "pass --quick for the ones whose check is quick", file=sys.stderr)
        return 2
    bad = [(i, why) for i in wanted if (why := _why_not(nodes.get(i), client.repo))]
    if bad:
        for i, why in bad:
            print(f"okl on-edit: cannot add [{shown(i)}]: {why}", file=sys.stderr)
        return 2
    return _approve(args, wanted, approved, nodes)


def _add_quick(args: argparse.Namespace, approved: dict[str, str], nodes: dict[str, Node], client: Client,
               under: float) -> int | None:
    """Offer the lessons that could be added whose stored check last passed in at most `under`
    seconds, each shown with its time, and approve them as _approve does. The ones never timed are
    listed apart, by id and title, and never offered; the slow ones and the ones whose check last
    failed are counted."""
    if under > TIMEOUT:
        print(f"okl on-edit add: --under {under:g} is longer than the {TIMEOUT} seconds a check gets after an "
              "edit, so a check that slow would never be judged there", file=sys.stderr)
        return 2
    quick, unknown, slow, failing = _by_time(client, _addable(approved, nodes, client.repo), under)
    apart = []
    if unknown:
        apart.append("Time unknown, so --quick does not offer these: no run of their check has been timed yet.")
        apart.extend(f"  [{shown(n.id)}] {n.title}" for n in unknown)
        apart.append("`okl reverify --untimed` re-runs their checks once to time them; it shows them and asks "
                     "first.")
    left = [f"{slow} whose last passing run took over {under:g} s" if slow else "",
            f"{failing} whose check failed its last run" if failing else ""]
    if any(left):
        apart.append("Also left out: " + ", ".join(x for x in left if x) + ".")
    if not quick:
        print("\n".join([f"okl on-edit add --quick: no lesson's check last passed in {under:g} s or less, so "
                         "there is nothing to approve.", *apart]))
        return None
    times = {n.id: t for n, t in quick}
    return _approve(args, list(times), approved, nodes, times=times, apart=apart,
                    intro=(f"These {len(quick)} lesson checks" if len(quick) > 1 else "This lesson check")
                    + f" last passed in {under:g} s or less.")


def _approve(args: argparse.Namespace, wanted: list[str], approved: dict[str, str], nodes: dict[str, Node], *,
             times: dict[str, float] | None = None, apart: list[str] | None = None, intro: str = "") -> int | None:
    """Show each lesson's stored command (with its last time, given `times`), then `apart`, and approve
    them all on one yes, or --yes; refuse unattended without --yes. None when approved."""
    # A refusal leaves stdout empty, so where it will refuse, the plan goes to stderr with it.
    asking = args.yes or sys.stdin.isatty()
    out = sys.stdout if asking else sys.stderr
    if intro:
        print(intro, file=out)
    print("After EVERY edit the agent makes in this repository, okl will run each of these lessons' stored "
          "checks, a command from the store (first when the edit touches a file the lesson governs), so "
          "approve only checks that are quick:", file=out)
    for i in wanted:
        print(_offered(nodes[i], (times or {}).get(i)), file=out)
    for line in apart or []:
        print(line, file=out)
    if not asking:
        # Said to whoever ran it, often an agent: the way forward is a person, not a flag
        # (lesson refusal-offers-no-destructive-shortcut).
        print("refusing to approve stored commands unattended: a person reviews them above and "
              "approves them in a terminal", file=sys.stderr)
        return 2
    if not args.yes and input("Approve them? [y/N] ").strip().lower() not in ("y", "yes"):
        print("okl on-edit: not approved; nothing changed", file=sys.stderr)
        return 2
    for i in wanted:
        approved[i] = approval(*(_stored_check(nodes[i].verified_by) or ("", None)))
    return None


def _offered(node: Node, took: float | None = None) -> str:
    """One lesson as add shows it before asking: its files, the command it would run, the signal that
    command must print, and with `took`, how long its last passing run took."""
    run, expect = _stored_check(node.verified_by) or ("", None)
    return (f"  [{shown(node.id)}] {node.title}\n      files: {node.files or 'none'}\n      runs:  {run}"
            + (f"\n      passes when its output contains {expect!r}" if expect else "")
            + (f"\n      last passing run took {_took(took)}" if took is not None else ""))


def _remove(args: argparse.Namespace, approved: dict[str, str], _nodes: dict[str, Node],
            _client: Client) -> int | None:
    """Drop the named approvals in place; 2, changing nothing, when one was never approved."""
    unknown = [i for i in args.targets if i not in approved]
    if unknown:
        print(f"okl on-edit: not approved, so nothing to remove: {', '.join(map(shown, unknown))}", file=sys.stderr)
        return 2
    for i in args.targets:
        approved.pop(i, None)
    return None


def _addable(approved: dict[str, str], nodes: dict[str, Node], repo: str) -> list[Node]:
    """The lessons whose check could be approved and is not, by id."""
    return sorted((n for n in nodes.values() if n.id not in approved and _why_not(n, repo) is None),
                  key=lambda n: n.id)


FAILED = "failed"        # check_time: the latest run of the lesson's stored check failed
UNTIMED = "untimed"      # check_time: no timed passing run of it among the runs okl can see


def _latest_run(client: Client, node: Node) -> dict[str, Any] | None:
    """The latest logged run of the lesson's stored check, the command and signal an approval pins,
    among the runs `okl show` lists; None when they hold none of it. A run of another command is
    another check, whatever it took."""
    check = _stored_check(node.verified_by)
    got = client.get(node.id) if check else None
    if not check or not got:
        return None
    mine = [r for r in got.get("checks") or []
            if (r.get("command"), r.get("expect") or None) == (check[0], check[1] or None)]
    return mine[-1] if mine else None


def _seconds_of(run: dict[str, Any]) -> float | None:
    """How long a logged run took; None for one logged before okl timed runs."""
    took = run.get("seconds")
    if isinstance(took, int | float) and not isinstance(took, bool) and math.isfinite(took):
        return float(took)
    return None


def check_time(client: Client, node: Node) -> float | str:
    """How long the lesson's stored check took at its latest logged run, which passed; FAILED when
    that run failed; UNTIMED when it passed untimed or there is none. `okl on-edit add --quick` offers
    the quick ones and lists the UNTIMED ones apart as time unknown."""
    last = _latest_run(client, node)
    if last is None:
        return UNTIMED
    if not last.get("passed"):
        return FAILED
    took = _seconds_of(last)
    return UNTIMED if took is None else took


def untimed(client: Client, nodes: dict[str, Node]) -> list[Node]:
    """The lessons whose check could run on edit, approved or not, and whose latest run is untimed,
    passed or failed, by id: the ones `okl reverify --untimed` re-runs once to time them. That is
    --quick's time-unknown list and, beside it, the checks whose untimed last run failed: a check that
    failed before okl timed runs is re-run too (CodeRabbit on #467), or it could never be timed or
    offered until its lesson drifted."""
    return [n for n in _addable({}, nodes, client.repo)
            if (last := _latest_run(client, n)) is None or _seconds_of(last) is None]


def _by_time(client: Client, lessons: list[Node], under: float) -> tuple[list[tuple[Node, float]], list[Node], int, int]:
    """`lessons` sorted by their check's last run: the quick ones (last passed in at most `under`
    seconds) with that time, the UNTIMED ones, and how many were slow and how many last failed. A
    check whose latest run failed would fail at every edit, so it is not offered, however fast."""
    quick: list[tuple[Node, float]] = []
    unknown: list[Node] = []
    slow = failing = 0
    for n in lessons:
        took = check_time(client, n)
        if took == FAILED:
            failing += 1
        elif isinstance(took, str):     # UNTIMED
            unknown.append(n)
        elif took <= under:
            quick.append((n, took))
        else:
            slow += 1
    return quick, unknown, slow, failing


def _took(seconds: float) -> str:
    """A run's time as the lists show it."""
    return f"{seconds:.1f} s" if seconds >= 0.05 else "under 0.1 s"


def quick_hint(client: Client, approved: dict | None, nodes: dict[str, Node] | None = None) -> str | None:
    """The line `okl init` and `okl on-edit` say when no check is approved and some lessons' checks
    last passed in at most QUICK seconds; None when a check is approved or none is quick. None on a
    shared service too: it reads each lesson's runs, one request per lesson there, on every listing.
    Locally that is one indexed read per lesson, cheap at the size of okl's own store."""
    if approved or client.mode == "remote":
        return None
    if nodes is None:
        nodes = {n.id: n for n in client.all_nodes()}
    count = len(_by_time(client, _addable({}, nodes, client.repo), QUICK)[0])
    if not count:
        return None
    return (f"{count} lesson check{'' if count == 1 else 's'} ran in under {QUICK} s; "
            "`okl on-edit add --quick` shows them and asks.")


def _list(approved: dict[str, str], nodes: dict[str, Node], client: Client) -> None:
    """The approved checks, each with whether it still runs, then the lessons that could be added,
    and with none approved, how many of those are quick."""
    repo = client.repo
    if approved:
        print(f"{len(approved)} lesson check(s) run after every edit in this repository, those governing "
              "the edited file first:")
        for i, pinned in sorted(approved.items()):
            node = nodes.get(i)
            chk = _stored_check(node.verified_by) if node else None
            state = ("" if chk and approval(*chk) == pinned and _why_not(node, repo) is None
                     else "  (NOT RUN: " + (_why_not(node, repo) or "its stored check changed since it was "
                                             f"approved; review it with okl on-edit add {shown(i)}") + ")")
            print(f"  [{shown(i)}] {shown(node.title) if node else ''}{state}"
                  + (f"\n      runs: {shown(chk[0])}" if chk else ""))
    else:
        print("No lesson checks run on edit here. Approve the ones that are quick and need nothing but "
              "this checkout: okl on-edit add <id>...")
        hint = quick_hint(client, approved, nodes)
        if hint:
            print(hint)
    can = _addable(approved, nodes, repo)
    if can:
        print(f"{len(can)} more could be added (they carry a stored check):")
        for n in can:
            print(f"  [{shown(n.id)}] {n.title}\n      runs: {(_stored_check(n.verified_by) or ('',))[0]}")  # printable: _why_not


def _run(args: argparse.Namespace, root: Path, approved: dict[str, str], nodes: dict[str, Node], repo: str,
         *, started: float) -> int:
    """Run every approved check after an edit inside the repository, those of the lessons governing
    the edited files first (see the module's notes); report what failed.

    Exit 1 when a check failed; 2 when none failed but one could not be judged (out of time, its
    command changed since approval, its lesson gone), since a caller reads 0 as every check passing;
    0 when every check that ran passed, or the edit lies outside the repository. A check whose
    lesson does not govern the edited file starts only when its whole --timeout still fits in the
    budget; one that does not fit is not started at this edit but queued to run in the background
    with its whole --timeout (_queue_later), and said. What earlier edits queued and has finished is
    handed over here, and counts in the exit code like this edit's own checks (_take_later). The path
    is read as the file briefing reads it, so a tracked symlink is governed by its own name (review
    of #441).
    """
    inside, _outside = _repo_relative(list(args.targets), root)
    rel = sorted(set(inside))
    governed = sorted((n for n in core.governing(list(nodes.values()), repo, set(rel)) if n.id in approved),
                      key=lambda n: n.id) if rel else []
    first = {n.id for n in governed}
    rest = sorted((n for i in approved if i not in first and (n := nodes.get(i)) is not None),
                  key=lambda n: n.id) if rel else []
    failed: list[tuple[Node, str, str | None, str, str, bool]] = []
    # An approval whose lesson is gone cannot run: said, so exit 0 still means every check that should run did.
    notes = [f"[{shown(i)}]: not run, because no lesson has this id any more; the person can drop it with "
             f"okl on-edit remove {shown(i)}" for i in sorted(approved) if rel and i not in nodes]
    skipped: list[Node] = []   # not started: too little of the budget left for its whole --timeout
    busy: list[Node] = []      # not started: the background runner is running it now
    cut: list[Node] = []       # a governing lesson's check the budget left no time for, or cut short
    ran: dict[str, float] = {}     # each check this edit ran, and when its run began (time.time)
    passed = 0
    deadline = started + args.budget   # from okl's start, so a slow store read counts too
    for n in governed + rest:   # in this order: the budget is spent on the governing lessons first
        mine = n.id in first
        chk = _stored_check(n.verified_by)
        why = _why_not(n, repo)
        if chk is None or why or approval(*chk) != approved[n.id]:
            notes.append(f"[{shown(n.id)}] {shown(n.title)}: not run, because "
                         + (why or ("its stored check changed since it was approved" if chk else
                                    "its stored check is gone"))
                         + f"; the person can review it with okl on-edit add {shown(n.id)}")
            continue
        left = deadline - time.monotonic()
        if not mine and left < args.timeout:
            skipped.append(n)
            continue
        if left <= 0:
            notes.append(f"[{shown(n.id)}] {n.title}: not run, out of time for this edit ({args.budget}s)")
            cut.append(n)
            continue
        run, expect = chk
        timeout = max(1, min(args.timeout, math.ceil(left)))
        if (got := _held_run(root, n.id, chk, timeout)) is None:   # the runner is on it now
            busy.append(n)
            continue
        result, said, ran[n.id] = got
        if result.output is not None:
            passed += 1
        elif result.timed_out:
            notes.append(f"[{shown(n.id)}] {n.title}: its check did not finish in {timeout}s, so it was not judged")
            if timeout < args.timeout:     # cut to what was left of the budget, not slow at its own timeout
                cut.append(n)
        else:
            failed.append((n, run, expect, result.outcome, said, mine))
    text = _report(rel, failed, notes)
    # Run in the background, not dropped: only said, a skipped check read as every check passing.
    later = _queue_later(root, skipped, cut, approved=approved, paths=rel, args=args, ran=ran, busy=busy)
    # What earlier edits queued and has finished: handed to the agent once (the hook), and shown to
    # anyone else without being marked as handed over.
    earlier, bad, unjudged, taken = _take_later(root)
    # A governing lesson's check left to the background is not judged at this edit, as one cut short is not.
    code = 1 if failed or bad else 2 if notes or unjudged or any(n.id in first for n in busy) else 0
    if args.format == "text" and code != 2:
        text = text or _summary(rel, passed, ran_any=bool(governed or rest))
    _say_and_hand_over(root, args.format, code, "\n".join(x for x in (text, later, earlier) if x), taken)
    return code


def _say_and_hand_over(root: Path, fmt: str, code: int, said: str, taken: list[dict[str, Any]]) -> None:
    """_say, then, in hook format, the background results `taken` removed as handed over: once the text is
    written out, not left in a buffer a closed pipe refuses at exit, so a print that failed leaves them
    for the next edit (#586). Anywhere else they were only shown, and stay."""
    _say(fmt, code, said)
    if fmt == "hook":
        sys.stdout.flush()
        _handed_over(root, taken)


def _summary(rel: list[str], passed: int, *, ran_any: bool) -> str:
    """The text a person reads when every check that ran here passed."""
    if ran_any:
        return f"okl on-edit: {passed} approved check(s) passed for {', '.join(rel)}"
    return (f"okl on-edit: no approved check ran for {', '.join(rel) or 'these files'}"
            + ("" if rel else " (outside this repository)"))


def _say(fmt: str, code: int, said: str) -> None:
    """What `run` prints: in hook format the JSON Claude Code hands the agent (nothing when there is
    nothing to say), else the text, on stderr when a check could not be judged. The checks queued for
    the background go to the agent too: printed only outside a hook, the agent was never told and the
    edit read as every check passing (the 2026-12-09 sweep of silent drops)."""
    if fmt == "hook":
        if said:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                     "additionalContext": _fit_inline(said)}}))
    elif code == 2:
        print(said, file=sys.stderr)
    else:
        print(said)


def _report(paths: list[str], failed: list, notes: list[str]) -> str:
    """What the agent is told: each failing lesson with its fix, the command and the end of its
    output, then anything not run. Empty when every check passed. A failing check of a lesson that
    governs the edited file is the agent's to fix; one whose lesson does not govern it may have
    failed before this edit, so the agent is told to find out first, not to fix code it never
    touched on the strength of it."""
    lines: list[str] = []
    here = [f for f in failed if f[5]]
    elsewhere = [f for f in failed if not f[5]]
    if here:
        lines.append(f"OKL CHECK FAILED after editing {', '.join(paths)}: a lesson that governs this file "
                     "carries a check, and the check fails now.")
        lines.extend(_failure_lines(here))
        lines.append("Fix the code so the check passes, and run it again yourself to see. If the lesson itself "
                     "is out of date, say so to the person rather than changing the check. okl recorded nothing.")
    if elsewhere:
        lines.append(f"OKL CHECK FAILED{' also' if here else ''} after editing {', '.join(paths)}: a check you "
                     "approved for the whole repository fails now. Its lesson does not govern this file, so it "
                     "may have failed before this edit.")
        lines.extend(_failure_lines(elsewhere))
        lines.append("Find out first whether your change caused it (run the check on the code without your "
                     "change, or read what it tests). If it did, fix that; if it failed already, say so to the "
                     "person and leave that code alone. okl recorded nothing.")
    if notes:
        lines.append("OKL: some checks for this edit were not run:" if not failed else "Also not run:")
        lines.extend(f"- {s}" for s in notes)
    return "\n".join(lines)


def _failure_lines(failed: list) -> list[str]:
    """Each failing lesson: its title, its fix, the command and the end of what it printed."""
    lines: list[str] = []
    for n, run, expect, outcome, said, _mine in failed:
        fix = " ".join((n.fix or "").split())
        lines.append(f"- [{shown(n.id)}] {n.title}")
        if fix:
            lines.append(f"  fix: {shown(fix[:400])}")
        lines.append(f"  check: {run}" + (f"  (passes when its output contains {expect!r})" if expect else ""))
        tail = [ln for ln in said.splitlines()[1:] if ln.strip()]
        lines.append(f"  result: {outcome}" + (": the last lines it printed:" if tail else ""))
        lines.extend(f"    {ln}" for ln in tail)
    return lines


# The checks an edit's budget could not fit, run later in the background. Only said as skipped, the
# agent read the edit as every check passing until CI ran (the 2026-12-09 sweep of silent drops, #573).
# The queue, what is running and the finished results live in one JSON file in the working tree's own
# git directory, changed under a file lock; one runner at a time drains it, holding a second lock for
# its whole life, so a runner that died is told from one that is running by whether that lock is free.

def _utc() -> str:
    """Now, as the background results say when something happened."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


STATE = "state.json"     # the background queue's one file, in _later_dir
NOT_RUN = "not run"      # a background result's outcome when its check was not started


def _no_locks() -> str | None:
    """Why the background queue cannot work on this platform, or None: it needs fcntl's file locks."""
    try:
        import fcntl  # noqa: F401 - only whether it exists: the locks below need it
    except ImportError:
        return "this platform has no fcntl file locks, which the background queue needs"
    return None


def _background_off() -> str | None:
    """Why checks that do not fit are not run in the background here, or None when they are."""
    setting = os.environ.get("OKL_ON_EDIT_BACKGROUND", "").strip().lower()   # LATER_OFF, by name for the docs test
    if setting in ("0", "off", "no", "false"):
        return f"{LATER_OFF}={setting} keeps them out of the background"
    return _no_locks()


@functools.cache
def _later_dir(root: Path) -> Path:
    """Where the background queue lives: the working tree's own git directory (a linked worktree's
    own, since its checks run in its code), never the commit tree; with no git, the folder holding
    the config, which save_config keeps out of version control. Asked once a process: an edit's run
    both queues and hands over.

    Asked as the plain --git-dir and made absolute here: a git older than 2.13 prints
    --absolute-git-dir back as its first line, exit 0, and the queue then went in a folder of
    that name in the working tree (lesson git-option-echoed-by-older-git). An answer of more than
    one line, or one that starts with "-", is not a directory. A git that does not answer in time
    raises OSError rather than fall back: the queue would be written beside the config, and the
    runner, whose git answers, would look for it in the git directory (CodeRabbit)."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"],
                             capture_output=True, text=True, timeout=10)
        said = out.stdout.strip()
        if out.returncode == 0 and said and "\n" not in said and not said.startswith("-"):
            return (root / said).resolve() / LATER   # a relative answer is relative to root
    except subprocess.TimeoutExpired as e:
        raise OSError(f"git did not say where this checkout's git directory is within {e.timeout:g}s") from e
    except OSError:
        pass                                   # no git here: the folder beside the config
    cfg = _find_config(root)
    return (cfg.parent if cfg else root / ".okl") / LATER


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `path` while the block runs, waiting for it."""
    import fcntl
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


@contextlib.contextmanager
def _state(folder: Path) -> Iterator[dict[str, Any]]:
    """The queue's state, read and written back under its lock: `queue` (waiting), `running` (the one
    check the runner is on, or None) and `results` (finished, not yet handed to the agent). Only a
    missing file reads as empty: one that cannot be read or parsed raises OSError naming it and is
    left as it is, since writing over it would lose results, a failure among them, never told."""
    path = folder / STATE
    with _locked(folder / "state.lock"):
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            got = {}
        except (OSError, ValueError) as e:
            raise OSError(f"{path} could not be read ({e}); remove it to start the queue afresh") from e
        if not isinstance(got, dict):
            raise OSError(f"{path} does not hold the queue's state; remove it to start the queue afresh")
        state = {"queue": list(got.get("queue") or []), "running": got.get("running") or None,
                 "results": list(got.get("results") or [])}
        yield state
        tmp = folder / (STATE + ".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(folder / STATE)


def _runner_alive(folder: Path) -> bool:
    """Whether a runner holds this queue: its lock is held for the runner's whole life, and the
    system frees it when the runner's process ends, however it ends."""
    import fcntl
    try:
        with (folder / "runner.lock").open("a+") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def _stopped(entry: dict[str, Any]) -> dict[str, Any]:
    """The result of a check whose runner ended before it finished (the machine restarted, or the
    runner was stopped): not judged, and said, rather than left marked as running for ever."""
    return {**_result_base(entry), "outcome": NOT_RUN,
            "detail": "the background runner ended before this check finished", "ended": _utc()}


def _recover(state: dict[str, Any], folder: Path) -> None:
    """A check left marked running with no runner alive is a runner that died: said as not judged."""
    if state["running"] and not _runner_alive(folder):
        state["results"].append(_stopped(state["running"]))
        state["running"] = None


def _queue_later(root: Path, skipped: list[Node], cut: list[Node], *, approved: dict[str, str], paths: list[str],
                 args: argparse.Namespace, ran: dict[str, float], busy: list[Node] | None = None) -> str:
    """Queue the checks this edit's budget could not fit (`skipped`, not started; `cut`, a governing
    lesson's check left no time or cut short, already said as not judged) to run in the background,
    each with its whole --timeout, and start the runner; return the line saying so. A check already
    queued is not queued again; one running now is, since its run began before this edit and may not
    read it. A queued one this edit ran itself is dropped when it was queued before that run began,
    whose code it read; one queued after, by an edit made while it ran, stays (CodeRabbit). Nothing
    is written when there is nothing to queue and no queue exists."""
    busy = busy or []
    lead = "; ".join(x for x in (
        (f"not run at this edit, too little of the {args.budget}s budget left for their --timeout: "
         + ", ".join(shown(n.id) for n in skipped)) if skipped else "",
        ("not judged at this edit for want of time, as said above: " + ", ".join(shown(n.id) for n in cut))
        if cut else "",
        ("not run at this edit beside the background runner, which is running it now from before this "
         "edit, so it runs again after: " + ", ".join(shown(n.id) for n in busy)) if busy else "") if x)
    lead = f"okl on-edit: {lead}" if lead else ""
    off = _background_off()
    if off:
        return f"{lead}; they run only at an edit with time to spare ({off})" if skipped else ""
    try:
        folder = _later_dir(root)
        if not lead and not (folder / STATE).exists():
            return ""
        with _state(folder) as state:
            _recover(state, folder)
            # A check approved again since it was queued, and queued again now, waits under its new pin:
            # kept under the old, the runner refused it as no longer approved, and neither ran (CodeRabbit).
            now = {n.id for n in skipped + cut + busy}
            state["queue"] = [e for e in state["queue"] if (str(e.get("id")) not in ran or _number(e.get("at"))
                                                            >= ran[str(e.get("id"))]) and not (
                e.get("id") in now and e.get("approval") != approved.get(str(e.get("id"))))]
            # One queued already is queued again by this edit: its time and edit become this edit's. Kept at
            # the earlier time, a run that began after it and before this edit dropped it on finishing, and
            # nothing re-ran for this edit (the sweep before 0.23.0, #584).
            for e in state["queue"]:
                if e.get("id") in now:
                    e.update(edit=paths, queued=_utc(), at=time.time(), timeout=args.timeout)
            taken = {e.get("id") for e in state["queue"]}
            state["queue"] += [{"id": n.id, "approval": approved[n.id], "edit": paths, "queued": _utc(),
                                "at": time.time(), "timeout": args.timeout}
                               for n in skipped + cut + busy if n.id not in taken]
            waiting = bool(state["queue"])
        why = _start_runner(root, folder) if waiting else None
    except OSError as e:
        return (f"{lead}; they could not be queued for the background ({e}), so they run at an edit with time "
                "to spare") if lead else ""
    if why:
        head = f"{lead}; queued, but" if lead else "okl on-edit: checks queued at an earlier edit are waiting, but"
        return (f"{head} the background runner could not start ({why}): the next edit starts it again, or "
                "`okl on-edit later --run` runs them now")
    if not lead:
        return ""
    return (f"{lead}; queued for the background runner, started now, to run each with its whole {args.timeout}s "
            "--timeout, and their results come with the next edit's checks (`okl on-edit later` shows them "
            "sooner, and whether the runner has them)")


def _hold_check(root: Path, check_id: str, *, wait: bool) -> Callable[[], None] | None:
    """Take the lock every run of one check holds while it runs, so an edit and the background runner
    never run the same check at once (two runs of one check can share a build folder or a test
    database): what lets go of it, or None when `wait` is false and another run holds it. Where the
    platform has no file locks, or the queue's folder cannot be had, there is none to take."""
    if _no_locks():
        return lambda: None
    import fcntl
    try:
        lock = _later_dir(root) / "checks" / f"{hashlib.sha256(check_id.encode()).hexdigest()[:16]}.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        f = lock.open("a+")
    except OSError:
        return lambda: None
    try:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except OSError:
        f.close()
        return None
    return f.close


def _held_run(root: Path, check_id: str, chk: tuple[str, str | None],
              timeout: int) -> tuple[CheckResult, str, float] | None:
    """An edit's run of a check: _approved_run holding the check's lock (_hold_check), and when the
    run began (time.time); None, not run, when another run, the background runner's, holds it."""
    release = _hold_check(root, check_id, wait=False)
    if release is None:
        return None
    began = time.time()
    try:
        return (*_approved_run(*chk, timeout, root), began)
    finally:
        release()


def _number(value: object) -> float:
    """A queue entry's time as a number; 0 for one written before entries carried it."""
    return float(value) if isinstance(value, (int, float)) else 0.0


def _start_runner(root: Path, folder: Path) -> str | None:
    """Start the background runner unless one is running: detached in a session of its own, with no
    hold on the hook's output, so the hook returns at once. None when it started or one runs; else why
    not. A fixed argv: nothing from the store reaches the command line (lesson n_adea7f2c7373)."""
    if _runner_alive(folder):
        return None
    try:
        with (folder / "runner.log").open("wb") as log:
            # Kept, never waited for: the runner outlives okl by design, and a Popen dropped while its
            # process runs warns (ResourceWarning) as if it had been forgotten.
            # -P: `python -m` run in the checkout looks there first, so a file of the repo's own named
            # okl.py, or an okl/ folder, would run in place of the installed okl (CodeRabbit).
            _DETACHED.append(subprocess.Popen(
                [sys.executable, "-P", "-m", "okl", "on-edit", "later", "--run"], cwd=root, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=log, start_new_session=True, close_fds=True))
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return None


_DETACHED: list[subprocess.Popen] = []   # the runners this process started: see _start_runner


def drain(root: Path) -> bool:
    """Run the background queue until it is empty: the runner. False, running nothing, when another
    runner holds the queue (it drains what is added meanwhile).

    The queue is looked at once more after the runner's lock is let go: an edit that queued a check
    between the runner's last look and that release saw a runner alive and started none, so without
    this second look its check waited for the next edit. Queued before the look, the runner takes it;
    after, the edit finds the lock free and starts a runner."""
    folder = _later_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    if not _drain_once(root, folder):
        return False
    while True:
        with _state(folder) as state:
            if not state["queue"]:
                return True
        if not _drain_once(root, folder):   # another runner took it between the look and the lock
            return True


def _drain_once(root: Path, folder: Path) -> bool:
    """Hold the runner's lock and run the queue until it is empty; False when another runner holds it."""
    import fcntl
    with (folder / "runner.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        with _state(folder) as state:
            if state["running"]:     # this runner holds the lock, so whoever left it running died
                state["results"].append(_stopped(state["running"]))
                state["running"] = None
        while True:
            with _state(folder) as state:
                if not state["queue"]:
                    break
                entry = {**state["queue"].pop(0), "started": _utc()}
                state["running"] = entry
            result = _run_later(root, entry)
            with _state(folder) as state:
                state["running"] = None
                state["results"].append(result)
    return True


def _result_base(entry: dict[str, Any]) -> dict[str, Any]:
    """What every background result keeps of its queue entry: which check, and when it was queued."""
    return {"id": str(entry.get("id")), "title": "", "fix": "", "run": "", "expect": None, "said": "",
            "edit": list(entry.get("edit") or []), "queued": entry.get("queued"), "started": entry.get("started")}


def _run_later(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    """Run one queued check, after reading the store and the approvals again: a lesson gone or retired,
    an approval withdrawn, or a stored command changed since it was queued is not run, and said. The
    check's lock is taken first, waiting while an edit runs the same check (it then runs after,
    reading that edit's code): read before the wait, an approval withdrawn during it was not seen."""
    base = _result_base(entry)
    release = _hold_check(root, base["id"], wait=True) or (lambda: None)
    try:
        return _run_later_held(root, entry, base)
    finally:
        release()


def _run_later_held(root: Path, entry: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """_run_later, with the check's lock held."""
    try:
        chk, why = _recheck(root, entry, base)
    except Exception as e:  # noqa: BLE001 - a runner that crashes leaves the rest of the queue unrun
        chk, why = None, f"the store or the config could not be read ({type(e).__name__}: {e})"
    if chk is None:
        return {**base, "outcome": NOT_RUN, "detail": why or "its stored check is gone", "ended": _utc()}
    run, expect = chk
    base.update(run=run, expect=expect)
    try:
        result, said = _approved_run(run, expect, int(entry.get("timeout") or TIMEOUT), root)
    except Exception as e:  # noqa: BLE001 - one check that cannot start must not end the queue
        return {**base, "outcome": NOT_RUN, "detail": f"it could not start ({type(e).__name__}: {e})",
                "ended": _utc()}
    if result.output is not None:
        outcome = "passed"
    else:
        outcome = "timed out" if result.timed_out else "failed"
    return {**base, "outcome": outcome, "detail": result.outcome, "said": said, "ended": _utc()}


def _approved_run(run: str, expect: str | None, timeout: int, root: Path) -> tuple[CheckResult, str]:
    """Run an approved check's command in the checkout, through verify's runner, the one place okl
    hands a command to a shell (lesson n_adea7f2c7373): the result and what the runner said. Both an
    edit and the background runner come here, and only with a command whose approval they checked."""
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
        result = _run_check(argparse.Namespace(run=run, expect=expect, timeout=timeout, cwd=root))
    return result, said.getvalue()


def _recheck(root: Path, entry: dict[str, Any], base: dict[str, Any]) -> tuple[tuple[str, str | None] | None, str | None]:
    """The queued check's command and signal as the store holds them now, or None and why it must not
    run: its lesson gone, retired or moved, its approval withdrawn or changed, or its stored command
    changed since it was approved. Fills `base` with the lesson's title and fix."""
    client = Client()
    node = next((n for n in client.all_nodes() if n.id == base["id"]), None)
    if node is not None:
        base.update(title=node.title, fix=node.fix or "")
    why = _why_not(node, client.repo)
    if why:
        return None, why
    # Read after the store, which can be slow (a service): an approval withdrawn meanwhile is seen.
    cfg = _find_config(root)
    pins = (json.loads(cfg.read_text()).get(KEY) or {}) if cfg else {}
    if not isinstance(pins, dict) or pins.get(base["id"]) != entry.get("approval"):
        return None, "its approval was withdrawn or changed after it was queued"
    chk = _stored_check(node.verified_by) if node else None
    if chk is None or approval(*chk) != entry.get("approval"):
        return None, ("its stored check changed since it was approved; the person can review it with "
                      f"okl on-edit add {shown(base['id'])}")
    return chk, None


def _fit_inline(said: str) -> str:
    """The hook's text within what Claude Code shows the agent inline (core.INLINE_LIMIT): past about
    10,000 characters the agent gets a 2 KB preview, and background results are handed over once, so
    the failures after the first few never reached it (the lesson review of #576). Longer, the whole
    text goes to a private file, and the agent is given its first lines and the file's path; a file
    that cannot be written leaves the text whole, to Claude Code's own preview and file."""
    if core._size(said) <= core.INLINE_LIMIT:
        return said
    try:
        fd, path = tempfile.mkstemp(prefix="okl-on-edit-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(said + "\n")
    except OSError:
        return said
    note = (f"OKL: this report is longer than a hook can show inline; all of it is in {path}. "
            "Read that file before you go on: what is cut here was not shown to you.")
    room = core.INLINE_LIMIT - core._size(note) - 1
    head: list[str] = []
    for line in said.splitlines():
        size = core._size(line) + 1
        if size > room:
            if not head:     # one line longer than the room: its start, cut between characters
                head.append(line.encode("utf-8")[:room - 1].decode("utf-8", "ignore"))
            break
        head.append(line)
        room -= size
    return "\n".join([*head, note])


def _take_later(root: Path) -> tuple[str, bool, bool, list[dict[str, Any]]]:
    """The background results that have finished, as the agent is told them, whether one failed and
    whether one was not judged, and the results told, for _handed_over once the text is out. Nothing is
    removed here: cleared before the hook printed them, a result whose printing failed was never told,
    nor told again (the sweep before 0.23.0, #586)."""
    if _no_locks():
        return "", False, False, []
    try:
        folder = _later_dir(root)
        if not (folder / STATE).exists():
            return "", False, False, []
        with _state(folder) as state:
            _recover(state, folder)
            taken = list(state["results"])
            told = _later_report(taken)
    except OSError as e:
        return f"OKL: the results of checks run in the background could not be read ({e}).", False, True, []
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return (f"OKL: the results of checks run in the background in {folder / STATE} could not be read "
                f"({type(e).__name__}: {e}); they are left there.", False, True, [])
    return (*told, taken)


def _handed_over(root: Path, taken: list[dict[str, Any]]) -> None:
    """Remove the background results `taken` once the agent has been told them; a result that finished
    since stays, for the next edit. Not removed, they are told again at the next edit: told twice
    rather than never."""
    if not taken or _no_locks():
        return
    with contextlib.suppress(OSError), _state(_later_dir(root)) as state:
        left = list(state["results"])
        for r in taken:
            with contextlib.suppress(ValueError):
                left.remove(r)
        state["results"] = left


def _later_report(results: list[dict[str, Any]]) -> tuple[str, bool, bool]:
    """Finished background results as the agent reads them: failures in the shape an edit's own take,
    each with when it was queued and ran, then what was not judged, then the passes counted."""
    from types import SimpleNamespace
    failed = [r for r in results if r.get("outcome") == "failed"]
    passed = [r for r in results if r.get("outcome") == "passed"]
    other = [r for r in results if r.get("outcome") not in ("failed", "passed")]
    lines: list[str] = []
    if failed:
        lines.append("OKL CHECK FAILED in the background: a check queued at an earlier edit, when that edit's "
                     "budget could not fit it, fails. It ran after that edit, and edits since may have changed "
                     "what it read, so run the check yourself first; then find out whether your change caused "
                     "it, as it may have failed before. okl recorded nothing.")
        for r in failed:
            lines.extend(_failure_lines([(SimpleNamespace(id=r["id"], title=r.get("title", ""), fix=r.get("fix")),
                                          r.get("run", ""), r.get("expect"), r.get("detail", ""),
                                          r.get("said", ""), False)]))
            lines.append(f"  {_when(r)}")
    if other:
        lines.append("OKL: some checks queued at an earlier edit were not judged in the background:")
        lines.extend(f"- [{shown(r['id'])}] {r.get('title', '')}: {_unjudged(r)}; {_when(r)}" for r in other)
    if passed:
        lines.append(f"OKL: {len(passed)} check(s) queued at an earlier edit passed in the background, on the "
                     "code as it stood when each ran: " + ", ".join(f"[{shown(r['id'])}]" for r in passed))
    return "\n".join(lines), bool(failed), bool(other)


def _unjudged(r: dict[str, Any]) -> str:
    """Why a background check has no verdict: it ran out of its timeout, or was never started."""
    if r.get("outcome") == "timed out":
        return f"its check {r.get('detail', '')}, so it was not judged"
    return f"not run, because {r.get('detail', '')}"


def _when(r: dict[str, Any]) -> str:
    """When a background check was queued and ran, and after which edit."""
    edit = ", ".join(r.get("edit") or []) or "a file"
    ran = f"ran {r['started']} to {r.get('ended')}" if r.get("started") else "never started"
    return f"queued after the edit to {edit} at {r.get('queued')}; {ran}"


def _later(root: Path, *, drain_first: bool) -> int:
    """`okl on-edit later`: what the background holds here (running, queued, and finished results not
    yet handed to the agent), shown without handing them over; with --run, run the queue first, in the
    foreground. Exit 1 when a finished check failed, 2 when one was not judged or the queue cannot be
    run here, else 0."""
    missing = _no_locks()
    if missing:
        print(f"okl on-edit later: {missing}", file=sys.stderr)
        return 2
    try:
        if drain_first and not drain(root):
            print("okl on-edit later: a background runner is already running this queue; it runs what is "
                  "queued, and its results come with the next edit's checks")
        status = _queue_status(_later_dir(root))
    except OSError as e:
        print(f"okl on-edit later: the background queue could not be read: {e}", file=sys.stderr)
        return 2
    text, bad, unjudged, _taken = _take_later(root)
    said = "\n".join(x for x in (*status, text) if x)
    print(said or "okl on-edit later: nothing is queued, running or waiting to be handed to the agent here")
    if bad:
        return 1
    return 2 if unjudged else 0


def _queue_status(folder: Path) -> list[str]:
    """What the background is on and what waits, one line each; a queue no runner is draining says how
    to run it."""
    if not (folder / STATE).exists():
        return []
    with _state(folder) as state:
        _recover(state, folder)
        running, queue = state["running"], list(state["queue"])
    lines = []
    if running:
        lines.append(f"Running in the background: [{shown(str(running.get('id')))}], {_when(running)}")
    if queue:
        lines.append("Queued: " + ", ".join(f"[{shown(str(e.get('id')))}]" for e in queue)
                     + ("" if _runner_alive(folder) else
                        "; no runner is on it: `okl on-edit later --run` runs them now"))
    return lines
