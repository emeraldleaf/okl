"""Source-vs-spec drift detection.

The problem (Codified Context, arXiv 2602.20478 §5.2 — their *primary* failure mode):
an encoded rule points at code, the code changes, the rule is never revisited, and the
agent is now primed with a stale mental model. OKL already catches two drift classes —
doc-orphans (a doc nobody links) and resurrected tombstones (a retired id reused) — but
nothing catches "the code this rule governs moved after the rule was last verified."

This closes that gap. A node may declare `files` (comma-separated path globs it governs).
`okl verify` records the commit its check passed at, and the node has *drifted* when the
governed files differ between that commit and HEAD (or it was never verified) — its source
changed under it and a human should re-verify it. A verification that recorded no commit,
or one this history does not contain, falls back to comparing the governed files' last
commit time with `verified_at`.

Unlike the passive TTL clock (store.Node.is_stale), this is event-driven: it fires exactly
when the governed code moves, not on a fixed schedule.
"""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .store import (
    NOT_ADVICE,
    RETIRED_STATUSES,
    Node,
    _utc_day,
    has_observed_check,
    path_matches,
    stamp_problem,
)


@dataclass
class DriftHit:
    """One rule whose governed files changed after its last verification, or that was never verified."""

    node_id: str
    title: str
    scope: str
    files: str
    last_change_ms: int          # newest governed-file commit, epoch ms
    verified_at: int | None      # node's last verification, epoch ms (None = never)
    reason: str
    evidence: bool = True        # False: verified_at is set but no observed check backs it

    def as_dict(self) -> dict[str, Any]:
        """The hit as a JSON-ready dict, the shape `okl drift --format json` prints."""
        return {
            "node_id": self.node_id, "title": self.title, "scope": self.scope,
            "files": self.files, "last_change_ms": self.last_change_ms,
            "verified_at": self.verified_at, "reason": self.reason,
            "evidence": self.evidence,
        }




class GitTimeoutError(Exception):
    """git did not say in time when a rule's files last changed: the rule was not checked."""


GIT_TIMEOUT = 15
NOT_CHECKED = f"not checked: git took over {GIT_TIMEOUT}s to say when its files last changed"


def _git_last_change_ms(globs: list[str], repo_dir: str) -> int | None:
    """Epoch-ms of the most recent commit touching any path matching `globs`.

    Uses `git log -1 --format=%ct -- <pathspec...>`. Returns None if git is
    unavailable, the dir isn't a repo, or no commit ever touched those paths. Raises
    GitTimeoutError when git does not answer in GIT_TIMEOUT: read as None, the rule was
    skipped and the gate printed OK with the rest (the 2026-12-09 sweep of silent drops).
    """
    pathspecs = [g.strip() for g in globs if g.strip()]
    if not pathspecs:
        return None
    try:
        out = subprocess.run(
            ["git", "-C", repo_dir, "log", "-1", "--format=%ct", "--", *pathspecs],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired as e:
        raise GitTimeoutError(NOT_CHECKED) from e
    if out.returncode != 0:
        return None
    ts = out.stdout.strip()
    if not ts:
        return None
    try:
        return int(ts) * 1000  # git %ct is epoch *seconds*
    except ValueError:
        return None


# A commit is passed to `git diff`, so anything but a hex object name is not used: a shared
# store or a committed snapshot can hold whatever someone wrote into it.
_COMMIT = re.compile(r"[0-9a-f]{7,64}")


def _git_changed_since(commit: str | None, globs: list[str], repo_dir: str) -> bool | None:
    """Whether the governed files differ between `commit` and HEAD; None if git can't say.

    Compares content, not history: a change and its revert, or a squash of the commits a
    check already saw, leave the files as verified. None (no commit recorded, or one this
    clone does not have) sends the caller back to comparing times.
    """
    pathspecs = [g.strip() for g in globs if g.strip()]
    if not commit or not _COMMIT.fullmatch(commit) or not pathspecs:
        return None
    try:
        out = subprocess.run(
            ["git", "-C", repo_dir, "diff", "--quiet", "--no-ext-diff", "--no-textconv",
             commit, "HEAD", "--", *pathspecs],
            capture_output=True, timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return {0: False, 1: True}.get(out.returncode)   # 128: commit unknown to this clone


def _on_this_branch(commit: str | None, repo_dir: str) -> bool | None:
    """Whether the stamped commit is in HEAD's history; None when git can't say.

    One local store serves every branch, so a lesson verified on branch B carries B's
    commit when drift runs on branch A (#126). The content comparison still answers
    correctly while that commit exists, but the evidence now depends on a sibling branch,
    and a message built from times reads as nonsense ("changed 10-07, after its check on
    10-08"). None: no commit recorded, not an object name, or one this clone lacks.
    """
    if not commit or not _COMMIT.fullmatch(commit):
        return None
    try:
        out = subprocess.run(["git", "-C", repo_dir, "merge-base", "--is-ancestor", commit, "HEAD"],
                             capture_output=True, timeout=15)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(out.returncode)    # 128: commit unknown to this clone


def _off_branch_reason(commit: str) -> str:
    """The drift reason for a lesson checked on another branch whose files differ here."""
    return (f"verified on {commit[:7]}, a commit outside this branch's history, and the "
            "governed files differ from it: re-verify on this branch")


def _changed_since_check(commit: str | None, verified_at: int, last_change_ms: int,
                         globs: list[str], repo_dir: str) -> bool:
    """The one drift verdict for a verified rule, shared by the gate and the briefing.

    Comparing times alone missed a commit made in the same second as the verification,
    because git keeps commit time to the second and `verified_at` is in milliseconds
    (#102), and it trusted whatever clock made each commit. The recorded commit has
    neither problem; time is only the fallback for verifications that recorded none.
    """
    since = _git_changed_since(commit, globs, repo_dir)
    return since if since is not None else last_change_ms > verified_at


def detect_drift(nodes: Iterable[Node], repo: str, repo_dir: str = ".") -> list[DriftHit]:
    """Return nodes whose governed source changed after they were last verified.

    See scan_drift for the same result plus the number of rules actually checked, which
    is what a caller needs to tell "no drift" from "nothing was checked".

    `nodes` is any iterable of Node (Client.all_nodes() in local OR remote mode) —
    drift is mode-agnostic on the node side; only the git lookup is local to `repo_dir`.
    In scope: org nodes and this repo's own nodes (the same curation boundary as check()).
    Only nodes with a non-empty `files` glob list participate.
    """
    return scan_drift(nodes, repo, repo_dir)[0]


def scan_drift(nodes: Iterable[Node], repo: str, repo_dir: str = ".") -> tuple[list[DriftHit], int]:
    """Detect drift, and count the rules that were actually checked.

    A rule counts as checked only if it is in scope, declares `files`, and git could
    attribute a change to those files. Anything less is not a verdict either way, and
    an empty result with nothing checked is not "no drift": it is no evidence at all.
    """
    repo_scope = f"repo:{repo}"
    hits: list[DriftHit] = []
    checked = 0
    for n in nodes:
        if not (n.scope == "org" or n.scope == repo_scope):
            continue
        if not n.files or n.status in RETIRED_STATUSES:
            continue   # a retired lesson is not a rule anyone keeps proven (R2)
        globs = [g for g in n.files.split(",") if g.strip()]
        base = n.verified_at
        # A stamp with no observed check behind it is an assertion, and an assertion is not
        # a verification: that is the whole claim this tool makes. The snapshot path has
        # refused one since #36, while this path trusted verified_at alone, so a record
        # stamped without evidence cleared the gate exactly like a real pass (#20). Same
        # predicate on both paths now, and in the briefing's mark below.
        stamp = stamp_problem({"verified_at": base, "verified_by": n.verified_by,
                               "verified_commit": n.verified_commit})
        try:
            last = _git_last_change_ms(globs, repo_dir)
        except GitTimeoutError:
            # Not checked is not clean: a hit, so the gate and the briefing say so by name.
            hits.append(DriftHit(n.id, n.title, n.scope, n.files, 0, base, NOT_CHECKED,
                                 evidence=base is None or not stamp))
            continue
        if last is None:
            continue  # git couldn't attribute a change — not evidence of drift
        checked += 1
        if base is None:
            hits.append(DriftHit(
                n.id, n.title, n.scope, n.files, last, None,
                "governed source has commits but the rule was never verified",
            ))
        elif stamp:
            hits.append(DriftHit(n.id, n.title, n.scope, n.files, last, base, stamp,
                                 evidence=False))
        elif _changed_since_check(n.verified_commit, base, last, globs, repo_dir):
            reason = "governed source changed after the rule was last verified"
            if n.verified_commit and _on_this_branch(n.verified_commit, repo_dir) is False:
                reason = _off_branch_reason(n.verified_commit)
            hits.append(DriftHit(n.id, n.title, n.scope, n.files, last, base, reason))
    return hits, checked


def off_branch(nodes: Iterable[Node], repo: str, repo_dir: str = ".") -> list[tuple[Node, str]]:
    """Lessons whose last check ran on a commit outside HEAD's history, with that commit (#126).

    Not drift: when the governed files still match that commit, the check passed on the
    same content HEAD has. But the evidence depends on another branch, and if that branch
    is deleted or rebased the commit disappears and drift quietly falls back to comparing
    times. So it is reported beside drift, never as drift: the gate's exit code is
    unchanged, because content comparison is what lets a squash merge pass, and a project
    that squashes would otherwise go red on its main branch after every merge.
    """
    repo_scope = f"repo:{repo}"
    seen: dict[str, bool | None] = {}
    out = []
    for n in nodes:
        if not (n.files and n.verified_at is not None and n.verified_commit
                and n.scope in ("org", repo_scope)) or n.status in RETIRED_STATUSES:
            continue
        if stamp_problem({"verified_at": n.verified_at, "verified_by": n.verified_by,
                          "verified_commit": n.verified_commit}):
            continue                     # reported as drift already: no observed check
        if n.verified_commit not in seen:
            seen[n.verified_commit] = _on_this_branch(n.verified_commit, repo_dir)
        if seen[n.verified_commit] is False:
            out.append((n, n.verified_commit))
    return out


def render_off_branch(items: list[tuple[Node, str]],
                      in_snapshot: Mapping[str, str | None] | None = None,
                      snapshot_name: str | None = None) -> str:
    """The advisory under the drift report; empty when every stamp is on this branch.

    `in_snapshot`, each rule's stamped commit in the snapshot file, adds what that file
    holds for each lesson, as a refresh takes no stamp from outside this branch (#378).
    """
    if not items:
        return ""
    lines = ["", f"OKL: {len(items)} lesson(s) were last verified on a commit outside this branch's "
                 "history, so their evidence depends on another branch. `okl reverify` re-runs "
                 "their checks here:"]
    lines.extend(f"  • [{n.id}] {n.title}  (verified on {commit[:7]}"
                 f"{_snapshot_note(n.id, commit, in_snapshot, snapshot_name or SNAPSHOT_FILE)})"
                 for n, commit in items)
    return "\n".join(lines)


def _snapshot_note(node_id: str, commit: str, in_snapshot: Mapping[str, str | None] | None,
                   name: str) -> str:
    """What the snapshot file holds for a lesson last verified on another branch (#378)."""
    if in_snapshot is None:
        return ""
    if node_id not in in_snapshot:
        return f"; not in {name}"
    held = in_snapshot[node_id]
    if held == commit:
        return f"; {name} holds that stamp too"
    return f"; {name} keeps this branch's entry" + (f", checked on {held[:7]}" if held else "")


def _governed_paths_exist(globs: list[str], repo_dir: str) -> bool:
    """Whether any governed path exists in this checkout, committed or not."""
    root = Path(repo_dir)
    for g in (g.strip().rstrip("/") for g in globs):
        if not g:
            continue
        try:
            if any(c in g for c in "*?["):
                if next(root.glob(g), None) is not None:
                    return True
            elif (root / g).exists():
                return True
        except (ValueError, NotImplementedError):   # an absolute or malformed pattern
            continue
    return False


def _record_drift(rec: dict[str, Any], repo_scope: str, repo_dir: str) -> dict[str, Any] | None:
    """scan_drift's verdict for one briefed record (a dict, as check returns it), or None."""
    if (not rec.get("files") or rec.get("scope") not in ("org", repo_scope)
            or rec.get("status") in RETIRED_STATUSES):
        # Retired: scan_drift skips it, so marking it STALE here broke "the briefing and
        # the CI gate never disagree", with no okl reverify able to clear it (R2 review).
        return None
    globs = [g for g in rec["files"].split(",") if g.strip()]
    last = _git_last_change_ms(globs, repo_dir)   # GitTimeoutError: the caller marks it not checked
    base = rec.get("verified_at")
    if base is None:
        # Never verified. Say so whenever the governed code is here, committed or not: a
        # lesson about a new, uncommitted file has no git time yet and was left unmarked
        # (CodeRabbit on #101). A lesson whose files are not in this repo stays quiet.
        if last is None and not _governed_paths_exist(globs, repo_dir):
            return None
        out = {"files": rec["files"], "reason": "never verified"}
        if last is not None:
            out["changed"] = _utc_day(last)
        return out
    # Same verdict as scan_drift, from the same functions, so the briefing and the CI gate
    # never disagree: a stamp no observed check backs is marked like a stale one (#20).
    if last is not None and stamp_problem(rec):
        return {"files": rec["files"], "changed": _utc_day(last),
                "reason": "verified with no observed check"}
    commit = rec.get("verified_commit")
    if last is None or not _changed_since_check(commit, base, last, globs, repo_dir):
        return None
    out = {"files": rec["files"], "changed": _utc_day(last), "verified": _utc_day(base),
           "reason": "changed since last verified"}
    # Checked on another branch: its dates cannot explain the verdict (the check can be
    # newer than the change), so say what happened instead (#126).
    if commit and _on_this_branch(commit, repo_dir) is False:
        out.update(reason="verified on another branch", commit=commit[:7])
    return out


# The lists of a check result that brief lessons as advice: core's buckets and its second tier.
# Retractions and tombstones are warnings, and the index (§4r) and near-miss (§4s) arms name
# lessons without briefing them; none of them is marked.
_BRIEFED = ("armed_gates", "relevant_defects", "rules", "decisions", "threat_prior_art", "context",
            "also_matched", "standing")
# Records that are never advice (store.NOT_ADVICE). The second tier lists them beside advice, so
# each entry is tested (review of #316). The name review.py and a replay script import.
_NOT_ADVICE = NOT_ADVICE


def _record_proof(rec: dict[str, Any], verdict: dict[str, Any] | None) -> str | None:
    """"unchecked" for a briefed lesson that no observed check backs and drift has no verdict
    on (#222), "new-code" for one whose passing check is claimed to cover code not yet written
    (#524), or None.

    Drift marks only lessons whose governed files are in this checkout, so a lesson with no
    files, or with files elsewhere, was briefed exactly like a proven one whether or not a check
    had ever run: 139 of the 155 lessons recorded in okl's own repo on 2026-10-31. A stamp with
    no `okl verify` evidence is no check, by the gate's own predicate. A record that is not
    advice is not marked, and neither is an entry from a service older than this mark, which
    sends no proof fields: not knowing is not unchecked (review of #316)."""
    if not proof_eligible(rec, verdict):
        return None
    if not has_observed_check(rec):
        return "unchecked"
    # A check that passed, and is claimed to read code not yet written (#524): the one kind of
    # proof that says anything about the change the agent is about to make.
    return "new-code" if rec.get("covers") == "new-code" else None


def proof_eligible(rec: dict[str, Any], verdict: dict[str, Any] | None) -> bool:
    """Whether a briefed record can carry the proof mark at all: advice, live, with its proof
    fields, and with no drift verdict, which marks it already. The eval receipt counts by this,
    so its denominator is the lessons the mark could reach (review of #316)."""
    return not (verdict or rec.get("avoid") or rec.get("type") in _NOT_ADVICE
                or rec.get("status") in RETIRED_STATUSES or "verified_at" not in rec)


def _mark(rec: dict[str, Any], verdict: dict[str, Any] | None, proof: str | None) -> None:
    """Put drift's verdict and the proof mark on one briefed record, where there are any."""
    if verdict:
        rec["drift"] = verdict
    if proof:
        rec["proof"] = proof


def annotate_briefing(result: dict[str, Any], repo: str, repo_dir: str = ".") -> int:
    """Mark the briefed lessons whose governed code changed after their last check (#93).

    Until now only `okl drift` and the CI gate said so; the briefing that puts a lesson in
    front of the agent stayed silent, so the agent trusted a lesson that might no longer
    hold. Copilot Memory re-checks citations before using a fact for the same reason.
    Only the briefed records are checked (one `git log` each), and it runs on the client
    because a shared service has no checkout of this repo. Returns how many were marked.

    Every other briefed lesson that no observed check backs is marked unchecked (#222), and
    counted apart: drift's count is still what the gate would say.
    """
    repo_scope = f"repo:{repo}"
    verdicts: dict[str, dict[str, Any] | None] = {}
    proofs: dict[str, str | None] = {}
    for key, value in result.items():
        if key == "next_actions" or not isinstance(value, list):
            continue
        briefed = key in _BRIEFED
        for rec in value:
            if not isinstance(rec, dict) or not rec.get("id"):
                continue
            if rec["id"] not in verdicts:
                try:
                    verdicts[rec["id"]] = _record_drift(rec, repo_scope, repo_dir)
                except GitTimeoutError:
                    verdicts[rec["id"]] = {"files": rec["files"], "reason": NOT_CHECKED}
            if briefed and rec["id"] not in proofs:
                proofs[rec["id"]] = _record_proof(rec, verdicts[rec["id"]])
            _mark(rec, verdicts[rec["id"]], proofs.get(rec["id"]) if briefed else None)
    # A routed action is the same record, shown once at the top; it carries the marks too.
    for action in result.get("next_actions") or []:
        _mark(action, verdicts.get(action.get("id")), proofs.get(action.get("id")))
    marked = sum(1 for v in verdicts.values() if v)
    if marked:
        result["drifted"] = marked
    unchecked = sum(1 for p in proofs.values() if p == "unchecked")
    if unchecked:
        result["unchecked"] = unchecked
    held = sum(1 for p in proofs.values() if p == "new-code")
    if held:
        result["covers_new_code"] = held
    return marked


def _head_files(repo_dir: str) -> list[str] | None:
    """Every path committed at HEAD, or None when git cannot say (no repo, no commits)."""
    try:
        out = subprocess.run(["git", "-C", repo_dir, "ls-tree", "-r", "--name-only", "-z", "HEAD"],
                             capture_output=True, timeout=15)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return [p for p in out.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def governs_nothing(nodes: Iterable[Node], repo: str, repo_dir: str = ".") -> list[Node]:
    """This repo's lessons whose `files` match nothing committed at HEAD (#109).

    Drift is silent about them: the deletion is the last change git reports, and a lesson
    stamped after it, or diffed against a commit that also lacked the file, reads as
    unchanged. It watches nothing, and nothing said so. Only lessons this repo owns are
    judged, scoped to it or recorded in it: an org lesson's files may live in another repo.
    A finding, not drift: re-pointing, dropping `files` or retiring it is a decision.
    """
    paths = _head_files(repo_dir)
    if paths is None:
        return []
    repo_scope = f"repo:{repo}"
    out = []
    for n in nodes:
        if (not n.files or not (n.scope == repo_scope or n.repo == repo)
                or n.status in RETIRED_STATUSES):
            continue
        globs = [g for g in n.files.split(",") if g.strip()]
        if not any(path_matches(g, p) for g in globs for p in paths):
            out.append(n)
    return out


def render_governs_nothing(nodes: list[Node]) -> str:
    """The advisory under the drift report; empty when every lesson's files exist."""
    if not nodes:
        return ""
    lines = ["", f"OKL: {len(nodes)} lesson(s) govern files that match nothing committed here. "
                 "Re-point each at the code it is about, drop its files, or retire it:"]
    lines.extend(f"  • [{n.id}] {n.title}  (files: {n.files})" for n in nodes)
    return "\n".join(lines)


def render_drift(hits: list[DriftHit], checked: int | None = None) -> str:
    """Format drift hits for a terminal, or the all-clear line.

    The all-clear is deliberately explicit rather than silent: "no output" and "the
    check did not run" look identical, and only one of them is safe.
    """
    # This docstring's own point was once violated right here: with nothing checked, the
    # all-clear still printed, so an empty store reported "OK" in CI (issue #21). The
    # all-clear now states how many rules it rests on, and says so when that is zero.
    if not hits and checked == 0:
        return ("OKL drift: NOTHING CHECKED — no rule governing files in this repo was found, "
                "so this is not an all-clear.")
    if not hits:
        basis = f"{checked} rule(s) checked, " if checked is not None else ""
        return (f"OKL drift: OK — {basis}no encoded rule's governed source changed after its "
                "last verification.")
    lines = [f"OKL drift: {len(hits)} rule(s) may be stale (source changed after verification):", ""]
    for h in hits:
        when = _utc_day(h.last_change_ms) if h.last_change_ms else "unknown"
        ver = ("never verified" if h.verified_at is None
               else ("stamped " + _utc_day(h.verified_at) + ", unverified") if not h.evidence
               else "verified " + _utc_day(h.verified_at))
        lines.append(f"  • [{h.node_id}] {h.title}")
        lines.append(f"      files: {h.files}")
        lines.append(f"      last source change: {when} · {ver} → {h.reason}")
    # Once, in plain words. Each hit used to carry `okl verify <id> --run "<a check that fails
    # if the rule is broken>" --expect "<its success signal>"`, which named three things a
    # person had no way to fill in. (Before that it recommended `okl record --verified`, i.e.
    # clearing drift by assertion -- the one thing verify exists to prevent.)
    lines += ["",
              "To re-check them: `okl reverify` re-runs each lesson's stored check. A lesson with no",
              "stored check needs one first: ask your agent to \"re-check the stale okl lessons\", or run",
              "`okl verify <id>` to see the lesson and the tests that touch its files. If a check fails,",
              "fix the code, or change the lesson on purpose."]
    return "\n".join(lines)


# -- committed snapshot (issue #36) ---------------------------------------------------
#
# CI usually has no store: the local one is gitignored and a hosted service is optional,
# and fork PRs get no secrets either way. So drift ran, checked nothing, and warned. The
# obvious fix -- commit the rules and `okl seed` them in CI -- is a false all-clear:
# seeding goes through record(), which stamps verified_at fresh, so nothing ever drifts.
# A snapshot is read straight into Node objects instead, with its real timestamps.

SNAPSHOT_FILE = "okl-drift.json"
SNAPSHOT_FORMAT = "okl-drift-snapshot/1"
_FIELDS = ("id", "type", "title", "scope", "files", "verified_at", "verified_by", "verified_commit")


def snapshot(nodes: Iterable[Node], repo: str) -> dict[str, Any]:
    """The rules drift would check for `repo`, in the committed-file shape.

    Only what drift reads: no bodies, so the file publishes titles and evidence, not
    lessons. Sorted and with no generated timestamp, so an unchanged store exports
    byte-identically and the diff shows exactly which verifications moved.
    """
    repo_scope = f"repo:{repo}"
    rules = [{f: getattr(n, f) for f in _FIELDS} for n in nodes
             if n.files and (n.scope == "org" or n.scope == repo_scope)
             and n.status not in RETIRED_STATUSES]
    return {"format": SNAPSHOT_FORMAT, "repo": repo,
            "rules": sorted(rules, key=lambda r: r["id"])}


def branch_snapshot(nodes: Iterable[Node], repo: str, repo_dir: str,
                    committed: dict[str, Any] | None) -> dict[str, Any]:
    """snapshot(), holding back every stamp made on a commit outside HEAD's history (#378).

    One store serves every branch, so a lesson verified on branch B carries B's commit
    when the snapshot is written on branch A, and A's gate went red for a lesson A never
    touched, whose governed file differs on A. Such a lesson keeps the entry this branch
    already committed for it, or is left out where there is none. After a squash merge the
    committed entry is the merged branch's stamp, so main keeps what the merge brought.
    A stamp git cannot place (a commit this clone lacks) is written as before.
    """
    nodes = list(nodes)
    snap = snapshot(nodes, repo)
    off = {n.id for n, _c in off_branch(nodes, repo, repo_dir)}
    if not off:
        return snap
    old = {r["id"]: r for r in (committed or {}).get("rules", [])
           if isinstance(r, dict) and isinstance(r.get("id"), str)}
    snap["rules"] = [old[r["id"]] if r["id"] in off else r for r in snap["rules"]
                     if r["id"] not in off or r["id"] in old]
    return snap


def dump_snapshot(snap: dict[str, Any]) -> str:
    """The snapshot as the exact text to write to the committed snapshot file."""
    return json.dumps(snap, indent=2, ensure_ascii=False) + "\n"




def read_committed_snapshot(path: str, repo_dir: str = ".") -> dict[str, Any]:
    """The snapshot as COMMITTED at HEAD, never the working-tree copy.

    An audit reads the repo, not the dirty tree (CLAUDE.md): an uncommitted edit must not
    pass a gate that main would fail. Raises ValueError, with the reason, when the file is
    untracked or not a snapshot. Git's output is read as UTF-8, as the snapshot is written: in
    the locale's encoding a governed `café.py` read as `cafÃ©.py`, and the gate skipped the
    rule (review on #310); bytes that are not UTF-8 raise, a ValueError too.
    """
    top = subprocess.run(["git", "-C", repo_dir, "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, encoding="utf-8")
    if top.returncode != 0:
        raise ValueError(f"{repo_dir!r} is not a git repository")
    rel = subprocess.run(["git", "-C", repo_dir, "ls-files", "--full-name", "--", path],
                         capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if not rel:
        raise ValueError(f"{path} is not committed -- a gate reads committed files only")
    out = subprocess.run(["git", "-C", repo_dir, "show", f"HEAD:{rel}"],
                         capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise ValueError(f"{path} is staged but not in HEAD -- commit it first")
    try:
        snap = json.loads(out.stdout)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(snap, dict) or snap.get("format") != SNAPSHOT_FORMAT:
        raise ValueError(f"{path} is not an {SNAPSHOT_FORMAT} file")
    return snap


def nodes_from_snapshot(snap: dict[str, Any]) -> tuple[list[Node], list[str]]:
    """Nodes to feed scan_drift, and one problem line per entry that cannot be trusted."""
    nodes: list[Node] = []
    problems: list[str] = []
    rules = snap.get("rules")
    if not isinstance(rules, list):
        return [], ["`rules` is not a list"]
    for r in rules:
        # Shape first. The file is hand-editable, and a traceback exits 1 -- which under
        # --gate reads as "drift found" rather than "did not run".
        if not (isinstance(r, dict)
                and all(isinstance(r.get(k), str) for k in ("id", "title", "scope", "files"))
                and (r.get("verified_at") is None or type(r.get("verified_at")) is int)
                and (r.get("verified_by") is None or isinstance(r.get("verified_by"), str))
                and (r.get("verified_commit") is None or isinstance(r.get("verified_commit"), str))):
            rid = r.get("id") if isinstance(r, dict) else None
            problems.append(f"[{rid or '?'}] malformed entry: needs string id/title/scope/"
                            "files and an integer verified_at or null")
            continue
        why = stamp_problem(r)
        if why:
            problems.append(f"[{r.get('id')}] {why}")
            continue
        nodes.append(Node(type=r.get("type") or "Rule", title=r["title"], scope=r["scope"],
                          files=r["files"], verified_at=r.get("verified_at"),
                          verified_by=r.get("verified_by"),
                          verified_commit=r.get("verified_commit"), id=r["id"]))
    return nodes, problems
