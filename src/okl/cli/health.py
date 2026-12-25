"""Reports on the install and the store: `okl doctor`, `okl metric`, `okl coverage`."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shlex
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from ..client import (
    Client,
    OKLUnreachableError,
    _find_config,
    left_store,
    project_root,
    store_url,
    warm_gap,
)
from ..core import shown
from ..gitenv import git_env
from .common import _print_json


def cmd_doctor(args: argparse.Namespace) -> int:
    """Report agent-memory tools installed beside okl and how they collide (#40).

    Exit 1 when any is found, when okl itself is wired twice (its plugin enabled AND
    its hooks registered in the project or user settings, so every prompt is briefed
    twice), when the repo turned the warm model on and the okl its hooks run cannot
    load it (#522), or when `model_wait` is refused or a briefing's waits can outlast the prompt hook
    (_model_wait_lines) -- findings, per the CLI contract -- and 0 when none is. It reads settings files, asks git where
    its hooks live, and, where `okl init --owner` set an owner, asks GitHub through gh whether
    the owner's approval is enforced (a few reads; informational, not a finding). Where a
    store exists it reads its lessons, to say which the interests keep out of briefings
    (#374) and what its vector indexes lack: informational too. It writes nothing, beyond the
    schema upgrade any command makes when it opens an older store.
    """
    from .. import coexist
    from .install import PROMPT_HOOK_TIMEOUT
    cfg = _find_config()
    root = project_root()
    found = coexist.detect(root, Path.home())
    print(coexist.render(found))
    twice = coexist.double_wiring(root, Path.home())
    if twice:
        print(f"\n! {twice}")
    # Informational: a choice, not a finding (#111). A diagnostic must not end in a
    # traceback, so an unreadable config simply does not report it (CodeRabbit on #112).
    try:
        ci_off = cfg is not None and json.loads(cfg.read_text()).get("ci") is False
    except (OSError, ValueError, AttributeError):
        ci_off = False
    if ci_off:
        print("\n• drift is not gated in CI here; `okl init --ci` adds the GitHub workflow, and "
              "another CI can run `okl drift --gate`")
    print(_git_hook_state(root))
    try:
        recorded = json.loads(cfg.read_text()) if cfg else {}
    except (OSError, ValueError):
        recorded = {}
    owners = _owner_state(root, recorded if isinstance(recorded, dict) else {})
    if owners:
        print(owners)
    warm_line, warm_fault = warm_gap(recorded if isinstance(recorded, dict) else {}, os.environ.get("OKL_WARM"))
    if warm_line:
        print(f"\n{warm_line}" if warm_fault else warm_line)
    client = Client()
    hook_timeout = coexist.prompt_hook_timeout(root, Path.home())
    if hook_timeout is None and coexist.okl_plugin_enabled(root, Path.home()):
        hook_timeout = PROMPT_HOOK_TIMEOUT   # the plugin's own hooks.json, which no settings file shows
    waits = _model_wait_lines(client, hook_timeout)
    print(*waits, sep="\n", end="")
    for line in (*_left_store_lines(client), *_index_lines(client), *_interest_lines(client)):
        print(line)
    return 1 if (found or twice or warm_fault or waits) else 0


def _briefing_waits_s(model_wait: float) -> float:
    """The longest a local briefing's waits that have a limit can take together, with two seconds for
    the hook and okl to start: the local models, the vector of a prompt in one piece (asked for after the
    hybrid refresh, which may have used all of `model_wait`), git dating the briefed lessons' files, and
    the two writes a locked store holds up. Each limit is set where it is used, and the prompt hook is
    cancelled at a timeout of its own, so what must fit it is added up here."""
    from .. import core, drift, semantic, warm
    return 2.0 + model_wait + warm.TIMEOUT_S + drift.GIT_TIMEOUT + core.LOG_WRITE_WAIT_S + semantic.REFRESH_WRITE_WAIT_S


def _model_wait_lines(client: Client, hook_timeout: float | None = None) -> list[str]:
    """A `model_wait` okl refuses, or waits that together can outlast the prompt hook's timeout
    (`hook_timeout`): Claude Code then cancels the hook, and the prompt goes through with no briefing and
    nothing said. With no prompt hook here (None: `okl init --no-claude`) nothing cancels a briefing, so
    only a refused setting is said. Nothing over a shared service, whose check does not read the setting."""
    from .. import core
    if client.mode == "remote":
        return []
    try:
        wait = client.model_wait or core.MODEL_WAIT_S
    except ValueError as e:
        return [f"\n! {e}; every `okl check` is refused until it is mended\n"]
    if hook_timeout is None:
        return []
    total, room = _briefing_waits_s(wait), hook_timeout - _briefing_waits_s(0.0)
    if total <= hook_timeout:
        return []
    return [f"\n! a slow briefing can take {total:g} s here (`model_wait` is {wait:g} of them), and the prompt hook is "
            f"cancelled at {hook_timeout:g} s: the prompt then goes through unbriefed. Raise the hook's timeout"
            + (f", or lower model_wait to {room:g}\n" if room > 0 else "\n")]


def _unreadable() -> tuple[type[Exception], ...]:
    """What a store that cannot be read raises, for a line that says so: refused, unreachable, or the
    database itself (a corrupt file, a Postgres server down). A ValueError is a store address okl does
    not support; it and a missing Postgres driver ended doctor with exit 2 (CodeRabbit on #636)."""
    from ..client import OKLRejectedError
    from ..store import MissingExtraError, backend_errors
    return (OKLUnreachableError, OKLRejectedError, MissingExtraError, ValueError, OSError, *backend_errors())


def _left_store_lines(client: Client) -> list[str]:
    """The lessons in a worktree's own store that okl no longer reads (client.left_store), and how to read
    one, so the person can record it again where okl looks. Informational: only they can say which matter."""
    left = left_store()
    if left is None:
        return []
    path, lessons = left
    read = f"OKL_DATABASE_URL={shlex.quote(f'sqlite:///{path}')} okl show <id>"
    if client.mode == "remote":     # a service this repo names is asked first, so it is read from outside the repo
        read = f"(cd / && env -u OKL_SERVICE_URL {read})"
    return [f"\n• {len(lessons)} lesson(s) are in this worktree's own store, which okl no longer reads: it uses the main "
            f"checkout's here. Read each with the command below, and `okl record` it again if it matters; the store "
            "goes when the worktree does",
            f"  {shown(read)}",
            # Escaped: a title can hide or replace the command above it (approval-display-escapes-control-chars).
            *(f"  [{shown(i)}] {shown(title)}" for i, title in lessons)]


def _index_lines(client: Client) -> list[str]:
    """What each of this store's vector indexes lacks: the lessons recorded or changed since it was
    built, which that model cannot find by meaning until they are embedded. Informational: on a
    local store a briefing that uses the model embeds them as it goes (warm.refresh, semantic.refresh),
    and said so to a repo whose briefings do not (`"warm": false`, OKL_WARM=0, `okl warm stop`, the
    floor decision, no hybrid) until review on #636; a shared one waits for `okl warm index` or
    `okl embed`. Silent for an index the store never built, and
    with no local store to read, since reading one would create it. A store that cannot be read
    gets one line saying so, whatever the interests lines say: they read the lessons and not the
    indexes, so a broken index was hidden where they were trusted to say it (CodeRabbit on #636)."""
    from .. import core, semantic, warm
    if not client.configured or client.mode == "remote":
        return []
    try:
        if _no_store_yet(client):   # in the try: a folder this user cannot search raises here
            return []
        store = client._local_store()
        # What core.check reads to refresh each index: _refresh_warm's own gate, and the hybrid search's.
        # Neither adds anything without its model here, which the line promised (CodeRabbit on #636).
        warm_on = warm.installed() and core.warm_refreshes(store, **core._warm_gate(client.warm, client.decision))
        indexes = ((warm, "the warm model's index", "live lessons", "since it was built",
                    "`okl warm index`", warm_on),
                   (semantic, "the hybrid search's index", "records", "since `okl embed`",
                    "`okl embed`", store.briefings_embed and bool(client.hybrid)))
        lines = []
        for model, index, unit, since, command, adds in indexes:
            todo, every, _ = model.stale(store) if store.has_embeddings(model.MODEL_ID) else ([], [], set())
            if todo and adds and model is semantic:   # loaded only to say so, and never downloaded
                try:
                    semantic.load_model()
                except semantic.SemanticUnavailableError:
                    adds = False
            if todo:
                lines.append(f"\n• {index} lacks {len(todo)} of {len(every)} {unit}, recorded or changed {since}: "
                             + ("each briefing adds what it can; " if adds else "") + f"{command} adds them all now")
    except _unreadable() as e:
        why = (str(e).strip().splitlines() or [type(e).__name__])[0]
        return [f"\n• what the vector indexes lack: not reported, the store could not be read ({why})"]
    return lines


def _interest_lines(client: Client, *, say_unread: bool = True, shown: int = 5) -> list[str]:
    """What this repo's interests keep out of its briefings (#374), for doctor and init.

    Informational, as the interest list is a choice a re-run of init keeps (#340). That is
    also why a later default never reached a repo set up before it, and nothing said so.
    Silent with no store to read, since reading one would create it. A store that cannot
    be read, refused or unreachable, gets one line saying so with `say_unread`, so silence
    never stands for "nothing hidden"; never an error, since the command already did its job.
    """
    from .. import core
    from ..store import split_tags
    if not client.configured or not client.interests:
        return []
    try:
        if _no_store_yet(client):   # in the try, as in _index_lines
            return []
        hidden = core.hidden_by_interests(client.all_nodes(), client.repo, client.interests)
    except _unreadable() as e:
        why = (str(e).strip().splitlines() or [type(e).__name__])[0]
        return [f"\n• what this repo's interests hide: not reported, the store could not be read ({why})"] \
            if say_unread else []
    if not hidden:
        return []
    have = {t.strip().lower() for t in client.interests}
    missing = sorted(core.DEFAULT_INTERESTS - have)
    lines = [f"\n• this repo's interests ({', '.join(client.interests)}) keep {len(hidden)} org "
             "lesson(s) out of every briefing"]
    if missing:
        revealed = sum(1 for n in hidden if split_tags(n.tags) & set(missing))
        lines.append(f"  okl's default subject(s) {', '.join(missing)} are not among them, and would "
                     f"show {revealed} of these: okl init --interests {','.join(sorted(have | set(missing)))}")
    subjects = Counter(t for n in hidden for t in split_tags(n.tags))
    lines.append("  their subjects: " + ", ".join(f"{t} ({c})" for t, c in subjects.most_common(6)))
    if not missing:
        lines.append(f"  to brief one, add its subject: okl init --interests {','.join(sorted(have))},<subject>")
    # The ones a missing default would bring back first: they are what the offer is about.
    first = sorted(hidden, key=lambda n: (not split_tags(n.tags) & set(missing), n.id))
    lines += [f"  [{n.id}] {n.title}" for n in first[:shown]]
    if len(hidden) > shown:
        lines.append(f"  … and {len(hidden) - shown} more")
    return lines


def _no_store_yet(client: Client) -> bool:
    """Whether this repo's local SQLite store does not exist, so a read would create it."""
    if client.mode == "remote":
        return False
    url = store_url()   # the client's own rule, so the two cannot disagree (#380)
    if url is None:
        return True
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        return not Path(url.removeprefix("sqlite:///")).exists()
    return False


def _owner_state(root: Path, cfg: dict) -> str:
    """okl's owner-approved paths (#329): whether GitHub enforces the owner's approval, then each
    path's owner on the default branch. The owner and paths come from what `okl init --owner`
    recorded; a clone without them (.okl/ is not committed) checks the owner okl's block names on
    the default branch, where a committed CODEOWNERS holds the block. Empty, and no API call made,
    where neither does: whether it runs is decided from committed files, not the working tree."""
    from .. import codeowners, protection
    owner = cfg.get("owner")
    if not owner and not _committed_block(root):
        return ""
    verdict = (protection.check(codeowners.owner_paths(cfg.get("owned", [])), owner) if owner
               else protection.check(None, None))
    mark = {protection.ENFORCED: "✓", protection.NOT_ENFORCED: "!"}.get(verdict.state, "•")
    who = owner or verdict.owner
    lines = [f"\n{mark} owner-approved paths{f' for {who}' if who else ''}: {verdict.state}. {verdict.why}"]
    for p, found in verdict.owners.items():
        held = ("okl could not tell" if found is None else f"owned by {' '.join(found)}" if found else "no owner")
        lines.append(f"    {p}: {held}")
    return "\n".join(lines)


def _committed_block(root: Path) -> bool:
    """Whether a CODEOWNERS committed at HEAD, or on the default branch (origin/HEAD), holds okl's
    block: read from git as bytes, never the working tree, and never a traceback (no git, a
    CODEOWNERS that is not UTF-8)."""
    import subprocess

    from .. import codeowners
    marker = codeowners.BEGIN.encode()
    for ref in ("HEAD", "refs/remotes/origin/HEAD"):
        for location in codeowners.LOCATIONS:
            try:
                r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{location.as_posix()}"],
                                   capture_output=True, timeout=10, env=git_env(root))
            except (OSError, subprocess.SubprocessError):
                return False
            if r.returncode == 0 and marker in r.stdout:
                return True
    return False


def _git_hook_state(root: Path) -> str:
    """One informational line on the pre-push drift gate (#90): okl's, edited, or absent."""
    from .. import ownership
    from .install import GIT_HOOK_SRC, _git_hooks_dir
    hooks, why = _git_hooks_dir(root)
    if hooks is None:
        return f"\n• pre-push drift gate: cannot be installed here ({why})"
    rel = hooks / "pre-push"
    state = ownership.status(root / rel, GIT_HOOK_SRC.read_text())
    if state == ownership.OKL:
        return f"\n• pre-push drift gate: installed ({rel})"
    if state == ownership.MODIFIED:
        return f"\n• pre-push drift gate: installed and edited since okl wrote it ({rel})"
    other = " (another tool's pre-push hook is there)" if state == ownership.UNKNOWN else ""
    return f"\n• pre-push drift gate: not installed{other}; `okl init --git-hook` installs it"


def cmd_metric(args: argparse.Namespace) -> int:
    """Recurrence, with the coverage that makes the number readable (issue #31)."""
    client = Client()
    if not client.configured:
        print("OKL NOT CONFIGURED — refusing to report a metric about a store that is not "
              "there. Run `okl init` or `okl connect <url>`.", file=sys.stderr)
        return 2
    try:
        report = client.recurrence_report()
        exposure = client.exposure_report() if report is not None else None
        hygiene = client.hygiene_report() if report is not None else None
    except OKLUnreachableError as e:
        print(f"OKL UNREACHABLE — cannot compute metric.\n{e}", file=sys.stderr)
        return 2
    if report is None:
        print("OKL: the connected service predates the coverage report, so this metric's "
              "coverage is unknown. Upgrade the service before reading it.", file=sys.stderr)
        return 2
    if args.format == "json":
        _print_json({**report, "exposure": exposure, "hygiene": hygiene})
        return 0
    armed, unarmed = report["armed"], report["unarmed"]
    total, gated = report["defects"], report["defects_with_gate"]
    pct = f" ({100 * gated // total}%)" if total else ""
    # No tick. "0" here speaks only for defects that have a gate; the line says how many
    # that is, so a low-coverage zero cannot read as a result.
    print(f"recurrence-after-arming: {len(armed)} — among the {gated} of {total} "
          f"defects that have a gate{pct}")
    for r in armed:
        print(f"  {r['defect_class']}  recurred in {r['recurred_in']}  "
              f"(gate: {', '.join(r['gates'])})")
    print(f"recurrence without a gate: {len(unarmed)}"
          + (" — lessons that were written down and came back anyway:" if unarmed else ""))
    for r in unarmed:
        print(f"  {r['defect_class']}  recurred in {r['recurred_in']}")
    _print_exposure(exposure)
    _print_hygiene(hygiene)
    return 0


def _print_hygiene(report: dict | None) -> None:
    """The hygiene lines of `okl metric` (#252): stale-use and over-scope, denominators first."""
    if report is None:
        print("\nhygiene: unknown — the connected service predates the hygiene report")
        return
    su, os_ = report["stale_use"], report["over_scope"]
    if not su["briefings"]:
        print("\nstale-use: no briefings logged yet, so not reported")
    else:
        print(f"\nstale-use: {su['with_drifted']} of {su['briefings']} logged briefings included "
              "a lesson whose code had changed since its last check, or whose TTL had run out")
        for r in su["lessons"]:
            print(f"  [{r['id']}] {r['title']} — stale in {r['times']} briefing(s)")
    print(f"over-scope: {os_['flagged']} of {os_['org_lessons']} org lessons name one "
          "repository's world in their title, symptom or fix")
    for r in os_["lessons"]:
        print(f"  [{r['id']}] {r['title']} — {'; '.join(r['signals'])}")
    kinds = report.get("proof")   # a service from before the count sends none, and then nothing is said
    if kinds and kinds["lessons"]:
        print(f"proof: of {kinds['lessons']} lessons in scope here, {kinds['covers_new_code']} have a check claimed "
              f"to cover new code, {kinds['watched']} are watched (a check drift asks for again when their files "
              f"change or their TTL runs out), {kinds['checked_once']} were checked once on the code as it stood, and "
              f"{kinds['unchecked']} have no check")
    ts = report["trace_shaped"]
    if ts["flagged"]:
        print(f"trace-shaped: {ts['flagged']} of {ts['org_lessons']} org lessons read as a pasted "
              "transcript rather than a lesson")
        for r in ts["lessons"]:
            print(f"  [{r['id']}] {r['title']} — {'; '.join(r['signals'])}")


def _print_hidden(report: dict) -> None:
    # Outside every figure above, so said beside them (#374). A service older than the count
    # sends no key, and then nothing is claimed either way.
    if report.get("hidden_by_interests"):
        print(f"kept out by this repo's interests, so in none of the exposure figures: "
              f"{report['hidden_by_interests']} org lesson(s); `okl doctor` names them")


def _print_exposure(report: dict | None) -> None:
    """The briefing-exposure lines of `okl metric` (#129), led by what they cover."""
    if report is None:
        print("\nbriefing exposure: unknown — the connected service predates the briefing log")
        return
    n = report["briefings"]
    if not n:
        # Zero briefings logged says nothing about any lesson. Report the absence, not a
        # list of every lesson as "never shown".
        print("\nbriefings logged: none yet, so which lessons get shown is not reported. "
              "The log fills as okl check runs (OKL_BRIEFING_LOG=0 turns it off).")
        _print_hidden(report)
        return
    since = datetime.fromtimestamp(report["first_at"] / 1000, tz=UTC).date()
    print(f"\nbriefings logged: {n} since {since} — the figures below cover only these")
    print(f"lessons this repo can be briefed: {report['reachable']} — shown at least once: "
          f"{report['shown']}, never shown: {report['never_shown_count']}")
    _print_hidden(report)
    if report["never_shown"]:
        print("  never shown, oldest first (review or retire?):")
        for r in report["never_shown"]:
            print(f"    [{r['id']}] {r['title']}")
        more = report["never_shown_count"] - len(report["never_shown"])
        if more > 0:
            print(f"    … and {more} more")
    if report["most_shown_unchecked"]:
        print("  shown most often with no stored check (worth an `okl verify --run`?):")
        for r in report["most_shown_unchecked"]:
            print(f"    [{r['id']}] {r['title']} — in {r['times']} of {n} briefings")


def cmd_coverage(args: argparse.Namespace) -> int:
    """Knowledge-to-code ratio — a health signal, not a target (Codified Context §4.2)."""
    import subprocess
    client = Client()
    try:
        nodes = client.all_nodes()
    except OKLUnreachableError as e:
        print(f"OKL UNREACHABLE — cannot compute coverage.\n{e}", file=sys.stderr)
        return 2
    repo = args.repo or client.repo
    in_scope = [n for n in nodes if n.scope == "org" or n.scope == f"repo:{repo}"]
    knowledge_lines = sum(len((n.body or "").splitlines()) + 1 for n in in_scope)
    # code lines: git ls-files line count, or None if not a repo
    code_lines = None
    try:
        files = subprocess.run(["git", "-C", args.repo_dir, "ls-files"],
                               capture_output=True, text=True, timeout=15, env=git_env(args.repo_dir))
        if files.returncode == 0:
            code_lines = 0
            for f in files.stdout.splitlines():
                fp = Path(args.repo_dir) / f
                if fp.suffix.lower() in {".py",".cs",".ts",".tsx",".js",".jsx",".go",".rs",".java",".rb"}:
                    with contextlib.suppress(OSError):
                        code_lines += sum(1 for _ in fp.open("rb"))
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    ratio = (knowledge_lines / code_lines) if code_lines else None
    out = {"nodes_in_scope": len(in_scope), "knowledge_lines": knowledge_lines,
           "code_lines": code_lines,
           "knowledge_to_code": round(ratio, 4) if ratio is not None else None}
    if args.format == "json":
        _print_json(out); return 0
    print(f"OKL coverage for {repo}:")
    print(f"  encoded nodes in scope : {out['nodes_in_scope']}")
    print(f"  knowledge lines        : {out['knowledge_lines']}")
    print(f"  code lines             : {out['code_lines'] if out['code_lines'] is not None else '(not a git repo)'}")
    if ratio is not None:
        print(f"  knowledge-to-code      : {ratio:.1%}  (health signal — a sudden spike in agent confusion "
              "means a relevant node is missing or stale, not that this number is wrong)")
    return 0
