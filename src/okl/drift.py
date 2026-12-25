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

That is event-driven: it fires exactly when the governed code moves. A lesson given a time limit
(`--ttl-days`) is also judged by the clock (store.past_ttl), whether or not it governs files: it is for
a rule that rests on something outside the repo, a vendor's API or a published standard, and when that
changes no file here moves. Until #231 only the briefing read it, and every gate passed the lesson by.
"""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from .gitenv import git_env
from .store import (
    MAX_EPOCH_MS,
    MAX_TTL_DAYS,
    MIN_TTL_DAYS,
    NOT_ADVICE,
    RETIRED_STATUSES,
    Node,
    _utc_day,
    from_top,
    has_observed_check,
    in_range,
    past_ttl,
    path_matches,
    reads_like_git,
    stamp_problem,
    watched,
)


@dataclass
class DriftHit:
    """One rule whose governed files changed after its last verification, that was never verified, or
    whose time limit has run out."""

    node_id: str
    title: str
    scope: str
    files: str
    last_change_ms: int          # newest governed-file commit, epoch ms (0: it governs none, or git dates none)
    verified_at: int | None      # node's last verification, epoch ms (None = never)
    reason: str
    evidence: bool = True        # False: verified_at is set but no observed check backs it
    expired: bool = False        # True: nothing but its time limit says so

    def as_dict(self) -> dict[str, Any]:
        """The hit as a JSON-ready dict, the shape `okl drift --format json` prints."""
        return {
            "node_id": self.node_id, "title": self.title, "scope": self.scope,
            "files": self.files, "last_change_ms": self.last_change_ms,
            "verified_at": self.verified_at, "reason": self.reason,
            "evidence": self.evidence, "expired": self.expired,
        }




class GitTimeoutError(Exception):
    """git did not say in time when a rule's files last changed: the rule was not checked."""


# The briefing's time for git, for every briefed lesson together: the prompt hook cannot wait
# on a long history, and the drift gate, which waits as long as git takes, is the full answer.
GIT_TIMEOUT = 15
NOT_CHECKED = ("not checked: git did not say when the briefed lessons' files last changed in the time a "
               f"briefing gives it (at most {GIT_TIMEOUT} s)")

# git's own settings that would change what a walk prints: a root commit's files hidden, a
# signature inside the header, paths printed from the current folder.
_GIT_PLAIN = ["-c", "log.showRoot=true", "-c", "log.showSignature=false", "-c", "diff.relative=false"]

# A commit is passed to `git diff`, so anything but a hex object name is not used: a shared
# store or a committed snapshot can hold whatever someone wrote into it.
_COMMIT = re.compile(r"[0-9a-f]{7,64}")

Key = tuple[str, ...]


def _key(globs: Iterable[str]) -> Key:
    """A rule's `files` entries as one hashable key, blank ones dropped."""
    return tuple(g.strip() for g in globs if g.strip())


def _kill(proc: subprocess.Popen[bytes]) -> None:
    """End `proc` and every process in its session (it was started in one of its own)."""
    if hasattr(os, "killpg"):
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def _end(procs: list[subprocess.Popen[bytes]]) -> None:
    """Kill each of `procs` with its session, and wait for every one. Even one that has exited: a git
    wrapper can exit leaving a process it started in the session, and that process outlived the walk
    when only the running were killed (CodeRabbit)."""
    for p in procs:
        _kill(p)
    for p in procs:
        p.wait()


class _History:
    """What git says about the rules' files, asked in as few calls as it takes: ONE walk over
    history for when every rule's files last changed, one diff per verified commit, one ancestry
    test per commit.

    One `git log -1` per rule, each with its own 15-second timeout, skipped a rule git could not
    date in time, and the gate printed OK with the rest (the 2026-12-09 sweep of silent drops;
    #573 made it say so). The walk reads the history once, whatever the number of rules, and
    stops when every rule has its answer. `deadline` (time.monotonic) bounds every call together:
    None, as the gate runs it, waits for git; the briefing, inside a prompt hook, cannot, and what
    git has not answered by then raises GitTimeoutError, which the briefing marks NOT_CHECKED.

    The walk asks git for the union of every rule's entries and matches each changed path to the
    rules in Python, with path_matches, the reading the briefing by path uses. `git log` walks the
    history, simplified as `git log -- <files>` simplifies it, and `git diff-tree -m`, which walks
    nothing, gives each commit's files and a merge's against each parent, so a merge counts for a
    rule only where it differs from every parent in that rule's files, as `git log -- <files>`
    shows it; `--no-renames` lists both sides of a rename. (`-m` on the log itself turns the
    simplification off on git 2.56, which follows every parent of every merge.) An entry path_matches does not read as git does (store.reads_like_git) is
    asked of git alone, one `git log -1` for its rule.

    Where the two can differ: `git log -- <files>` follows a merge into only the parent whose
    files it kept, and the walk follows the parents the union of every rule's files leads to. A
    merge that dropped one side's change to a rule's file can then be dated by that dropped
    commit. Only the date shown can differ, never the verdict: it compares the files' content at
    the commit `okl verify` recorded with HEAD (changed_since), or, with no such commit here, dates
    the rule by its own `git log -1` (alone), so the gate and the briefing agree. And a rule the
    whole walk leaves undated is asked alone before it is read as untouched: the parents the union
    leads to can miss a rule's own history (a file added and deleted on main, beside a merge of a
    side that never had it), and an undated rule is skipped (CodeRabbit).
    """

    def __init__(self, repo_dir: str, deadline: float | None = None) -> None:
        self.repo_dir = repo_dir
        self.deadline = deadline
        self._last: dict[Key, int | None] = {}
        self._unanswered: set[Key] = set()
        self._specs: set[str] = set()               # every entry the walk asked about
        self._prefix: str | None = None            # the folder okl runs in, from the top
        self._matched: dict[str, frozenset[str]] = {}
        self._diffs: dict[str, frozenset[str] | None] = {}
        self._branch: dict[str, bool | None] = {}
        self._alone: dict[Key, int | None] = {}     # git log -1 for one rule alone (alone())

    def _left(self) -> float | None:
        """Seconds left before the deadline; None when there is none."""
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())

    def _run(self, args: list[str]) -> subprocess.CompletedProcess[bytes] | None:
        """git with `args` in the repo, within the deadline; None when git is not there or ran out of time."""
        left = self._left()
        if left == 0:
            return None
        try:
            return subprocess.run(["git", "-C", self.repo_dir, *_GIT_PLAIN, *args],
                                  capture_output=True, timeout=left, env=git_env(self.repo_dir))
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None

    def walk(self, keys: Iterable[Key]) -> None:
        """When each rule's files last changed, for every key not asked before, in one walk."""
        todo = {k for k in keys if k and k not in self._last and k not in self._unanswered}
        alone = {k for k in todo if not all(reads_like_git(s) for s in k)}
        for k in sorted(alone):
            self._per_rule(k)
        todo -= alone
        if todo and self._prefix is None:
            out = self._run(["rev-parse", "--show-prefix"])
            if out is None or out.returncode != 0:
                self._no_answer(todo, out)
                return
            self._prefix = out.stdout.decode("utf-8", "surrogateescape").strip()
        if todo:
            self._specs |= {s for k in todo for s in k}
            self._walk(todo)

    def _no_answer(self, keys: set[Key], out: object) -> None:
        """git gave no answer for `keys`: out of time (not checked), or no git or no repository
        here (no commit touched them, as `git log` found none)."""
        if out is None and self._left() == 0:
            self._unanswered |= keys
        else:
            self._last.update(dict.fromkeys(keys))

    def _per_rule(self, key: Key) -> None:
        """One `git log -1` for a rule whose entries the walk cannot match in Python."""
        out = self._run(["log", "-1", "--format=%ct", "--", *key])
        if out is None or out.returncode != 0:
            self._no_answer({key}, out)
            return
        ts = out.stdout.decode("ascii", "replace").strip()
        self._last[key] = int(ts) * 1000 if ts.isdecimal() else None   # git %ct is epoch seconds

    def _walk(self, todo: set[Key]) -> None:
        """The walk itself: every commit that touched any entry in `todo`, newest first, read as
        it streams, and stopped once every key has a commit."""
        left = self._left()
        if left == 0:
            self._unanswered |= todo
            return
        procs = self._spawn(todo)
        if procs is None:
            return
        log, proc = procs
        stopped = threading.Event()             # set when the deadline, not git, ended the stream

        def stop() -> None:
            stopped.set()
            for p in procs:   # even one that has exited: what it started can still hold the pipe
                _kill(p)
        timer = threading.Timer(left, stop) if left is not None else None
        if timer is not None:
            timer.start()
        pending = set(todo)
        rc = None
        try:
            tail = self._read(proc.stdout, pending)
            if pending and not stopped.is_set():
                # The stream ended: git's own exits, before any kill. diff-tree first, whose output
                # was read to its end; then the walk, which refuses an entry it rejects.
                rc = proc.wait() or log.wait()
        finally:
            _end(procs)                # done, or every rule has its commit: the rest is not needed
            if proc.stdout is not None:
                proc.stdout.close()
            if timer is not None:
                timer.cancel()
        if pending:
            self._settle(pending, tail, None if stopped.is_set() else rc)

    def _spawn(self, todo: set[Key]) -> list[subprocess.Popen[bytes]] | None:
        """The walk's two gits, `git log` piped into `diff-tree`, started over every entry in `todo`;
        None when they cannot start, each rule then answered without them."""
        # `git log -- <entries>` walks, and follows a merge into only the parent whose files it kept, as
        # `git log -1 -- <files>` does for one rule; diff-tree, which walks nothing, prints each commit's
        # files. `-m` on the log itself turns that simplification off on a newer git (2.56 reads it as
        # --diff-merges=separate): the walk went down the side a `-s ours` merge discarded (CI on #576).
        specs = sorted({s for k in todo for s in k})
        base, env = ["git", "-C", self.repo_dir, *_GIT_PLAIN], git_env(self.repo_dir)
        procs: list[subprocess.Popen[bytes]] = []
        try:
            # Each in a session of its own, so the deadline ends git and all it started: a process git
            # (or a wrapper around it) started still holds the pipe, and the read waits for it.
            procs.append(subprocess.Popen([*base, "log", "--no-color", "--no-renames", "--format=%H", "--", *specs],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                                          env=env))
            procs.append(subprocess.Popen([*base, "diff-tree", "--stdin", "--root", "-m", "-r", "--no-renames",
                                           "--name-only", "-z", "--format=%x00%H %ct %P", "--", *specs],
                                          stdin=procs[0].stdout, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, start_new_session=True, env=env))
        except FileNotFoundError:
            _end(procs)
            self._last.update(dict.fromkeys(todo))
            return None
        except OSError as e:
            _end(procs)       # the first git, started before the second failed, ends either way (CodeRabbit)
            if e.errno != errno.E2BIG:
                raise
            # Every rule's entries together passed the host's limit on a command's arguments, and the
            # walk raised before any rule was dated (the sweep before 0.23.0, #584): each is asked
            # alone, within the same deadline.
            for key in sorted(todo):
                self._per_rule(key)
            return None
        finally:
            if procs and procs[0].stdout is not None:   # diff-tree holds it now: the walk ends if diff-tree does
                procs[0].stdout.close()
        return procs

    def _settle(self, pending: set[Key], tail: tuple[int, list[list[str]]] | None, rc: int | None) -> None:
        """The rules the stream ended without dating, by how it ended: `rc` is git's exit status,
        None when the deadline stopped it."""
        if rc is None:
            # Stopped by the deadline: the last commit may be cut short inside one of a merge's
            # blocks, or inside its file list, so it dates nothing, and every rule left is not checked.
            self._unanswered |= pending
        elif rc != 0:
            # git refused the walk (an entry it rejects): asked alone, a rule's own entries decide
            # its answer, and one bad entry cannot leave every rule walked with it undated.
            for key in sorted(pending):
                self._per_rule(key)
        else:
            if tail is not None:
                self._attribute(tail[0], tail[1], pending)
            # History read to its end, and nothing the walk followed touched them: asked alone, since
            # the merges' parents it followed for the union are not always the ones a rule's own leads to.
            for key in sorted(pending):
                self._per_rule(key)

    def _read(self, stdout: IO[bytes] | None, pending: set[Key]) -> tuple[int, list[list[str]]] | None:
        """Attribute each commit the walk prints to the keys it touched, removing them from
        `pending`, until every key has one or the output ends. The last commit is returned, not
        attributed: only the caller knows whether git finished it or the deadline cut it short."""
        if stdout is None:
            return None
        commit: tuple[str, int, int] | None = None
        blocks: list[list[str]] = []          # a merge's files against each parent, in turn
        for sha, when, parents, files in _blocks(stdout):
            if commit is not None and commit[0] != sha:
                self._attribute(commit[1], _every_parent(blocks, commit[2]), pending)
                blocks = []
                if not pending:
                    return None
            commit = (sha, when, parents)
            blocks.append(files)
        return (commit[1], _every_parent(blocks, commit[2])) if commit is not None else None

    def _attribute(self, when: int, blocks: list[list[str]], pending: set[Key]) -> None:
        """Give `when` to every pending key whose entries match a file in each block: one block
        for a commit, one per parent for a merge, which `git log -- <files>` shows only where it
        differs from every parent in those files."""
        for key in [k for k in pending if all(any(self._covers(k, p) for p in files) for files in blocks)]:
            self._last[key] = when
            pending.discard(key)

    def _covers(self, key: Key, path: str) -> bool:
        """Whether one of a key's entries matches a path git printed (from the repository's top)."""
        if path not in self._matched:
            prefix = self._prefix or ""
            here = path[len(prefix):] if path.startswith(prefix) else None
            self._matched[path] = frozenset(
                s for s in self._specs
                if (path_matches(s, path) if from_top(s) else here is not None and path_matches(s, here)))
        return not self._matched[path].isdisjoint(key)

    def alone(self, key: Key) -> int | None:
        """When the rule's files last changed as `git log -1 -- <its entries>` says it for that rule
        alone, epoch-ms; None when no commit touched them. A verdict by time rests on this, not on
        the walk's date, which a merge can make depend on the other rules walked with it: the gate
        walks every rule and the briefing the briefed ones, and they must not disagree. Raises
        GitTimeoutError when the deadline passed before git answered."""
        if key not in self._alone:
            out = self._run(["log", "-1", "--format=%ct", "--", *key])
            if out is None and self._left() == 0:
                raise GitTimeoutError(NOT_CHECKED)
            ts = out.stdout.decode("ascii", "replace").strip() if out is not None and out.returncode == 0 else ""
            self._alone[key] = int(ts) * 1000 if ts.isdecimal() else None   # git %ct is epoch seconds
        return self._alone[key]

    def last(self, key: Key) -> int | None:
        """When the rule's files last changed, epoch-ms; None when no commit touched them or git
        cannot say. Raises GitTimeoutError when the deadline passed before git answered."""
        if key not in self._last and key not in self._unanswered:
            self.walk([key])
        if key in self._unanswered:
            raise GitTimeoutError(NOT_CHECKED)
        return self._last.get(key)

    def changed_since(self, commit: str | None, key: Key) -> bool | None:
        """Whether the rule's files differ between `commit` and HEAD; None if git can't say.

        Compares content, not history: a change and its revert, or a squash of the commits a
        check already saw, leave the files as verified. None (no commit recorded, or one this
        clone does not have) sends the caller back to comparing times. One diff per commit,
        over every entry the walk asked about, answers every rule stamped at that commit.
        """
        if not commit or not _COMMIT.fullmatch(commit) or not key:
            return None
        if not all(reads_like_git(s) for s in key) or not set(key) <= self._specs:
            return self._diff_alone(commit, key)
        if commit not in self._diffs:
            try:
                out = self._run(["diff", "--name-only", "-z", "--no-renames", commit, "HEAD",
                                 "--", *sorted(self._specs)])
            except OSError as e:
                if e.errno != errno.E2BIG:
                    raise
                # Past the host's limit on a command's arguments, as the walk can be (#584): no answer
                # for every rule at once, so each is asked alone, below.
                self._diffs[commit] = None
            else:
                self._in_time(out)
                self._diffs[commit] = (None if out is None or out.returncode != 0   # 128: commit unknown here
                                       else frozenset(p for p in out.stdout.decode("utf-8", "surrogateescape")
                                                      .split("\0") if p))
        paths = self._diffs[commit]
        if paths is None:
            # git refused the diff of every rule's entries (one it rejects, which the walk asks alone too) or
            # does not know the commit: asked of this rule alone, so one bad entry cannot send every rule
            # stamped at that commit back to the weaker comparison of times (CodeRabbit).
            return self._diff_alone(commit, key)
        return any(self._covers(key, p) for p in paths)

    def _diff_alone(self, commit: str, key: Key) -> bool | None:
        """Whether the rule's own files differ between `commit` and HEAD, asked of git for it alone."""
        out = self._run(["diff", "--quiet", "--no-ext-diff", "--no-textconv", commit, "HEAD", "--", *key])
        self._in_time(out)
        return None if out is None else {0: False, 1: True}.get(out.returncode)

    def _in_time(self, out: object) -> None:
        """Raise GitTimeoutError when a diff had no answer because the deadline passed: falling
        back to comparing times would be a weaker verdict, given without a word."""
        if out is None and self._left() == 0:
            raise GitTimeoutError(NOT_CHECKED)

    def on_this_branch(self, commit: str | None) -> bool | None:
        """_on_this_branch, asked once per commit."""
        if (commit or "") not in self._branch:
            self._branch[commit or ""] = _on_this_branch(commit, self.repo_dir, self._left())
        return self._branch[commit or ""]


def _every_parent(blocks: list[list[str]], parents: int) -> list[list[str]]:
    """A merge's blocks with one, empty, for each parent git printed none for: diff-tree -m prints a
    block only for each parent a merge differs from. The simplified walk passes on only merges that
    differ from every parent in the union's files, but a walk down every parent (git 2.56's `log -m`)
    passed one whose files match a parent's, and its one block read as a merge differing from every
    parent: a `-s ours` merge dated a.py, which `git log -- a.py` passes over."""
    return blocks + [[] for _ in range(parents - len(blocks))]


def _blocks(stream: IO[bytes]) -> Iterator[tuple[str, int, int, list[str]]]:
    """The blocks diff-tree prints with `--format=%x00%H %ct %P --name-only -z`, as they stream: each
    commit's hash, its time in epoch-ms, how many parents it has, and the files it printed; a merge
    under `-m` is one block per parent it differs from. A header follows an empty token (no path is
    empty), and the first path after it carries the newline git puts between a header and its files."""
    buf = b""
    head: tuple[str, int, int] | None = None
    files: list[str] = []
    header_next = False
    read = getattr(stream, "read1", stream.read)     # read1: what has arrived, without waiting for more
    while chunk := read(1 << 16):
        *done, buf = (buf + chunk).split(b"\0")
        for raw in done:
            tok = raw.decode("utf-8", "surrogateescape")
            if header_next:
                if head is not None:
                    yield head[0], head[1], head[2], files
                sha, ct, *parents = tok.split(" ")
                head, files, header_next = (sha, int(ct) * 1000 if ct.isdecimal() else 0, len(parents)), [], False
            elif tok == "":
                header_next = True
            elif head is not None:
                files.append(tok[1:] if not files and tok.startswith("\n") else tok)
    if head is not None:
        yield head[0], head[1], head[2], files


def _on_this_branch(commit: str | None, repo_dir: str, timeout: float | None = None) -> bool | None:
    """Whether the stamped commit is in HEAD's history; None when git can't say.

    One local store serves every branch, so a lesson verified on branch B carries B's
    commit when drift runs on branch A (#126). The content comparison still answers
    correctly while that commit exists, but the evidence now depends on a sibling branch,
    and a message built from times reads as nonsense ("changed 10-07, after its check on
    10-08"). None: no commit recorded, not an object name, or one this clone lacks.
    """
    if not commit or not _COMMIT.fullmatch(commit) or timeout == 0:
        return None
    try:
        out = subprocess.run(["git", "-C", repo_dir, "merge-base", "--is-ancestor", commit, "HEAD"],
                             capture_output=True, timeout=timeout, env=git_env(repo_dir))
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(out.returncode)    # 128: commit unknown to this clone


def _off_branch_reason(commit: str) -> str:
    """The drift reason for a lesson checked on another branch whose files differ here."""
    return (f"verified on {commit[:7]}, a commit outside this branch's history, and the "
            "governed files differ from it: re-verify on this branch")


def _changed_since_check(commit: str | None, verified_at: int, key: Key, hist: _History) -> bool:
    """The one drift verdict for a verified rule, shared by the gate and the briefing.

    Comparing times alone missed a commit made in the same second as the verification,
    because git keeps commit time to the second and `verified_at` is in milliseconds
    (#102), and it trusted whatever clock made each commit. The recorded commit has
    neither problem; time is only the fallback for verifications that recorded none, or one
    this clone does not have, and it dates the rule's files by its own `git log -1`
    (_History.alone), never by the walk's date, which can depend on the rules walked with it.
    """
    since = hist.changed_since(commit, key)
    if since is not None:
        return since
    own = hist.alone(key)
    return own is not None and own > verified_at


def _ttl_reason(ttl_days: int | None, verified_at: int | None, created_at: int, now_ms: int | None) -> str | None:
    """Why a lesson past its time limit is stale, or None: the one wording of that verdict, for the
    gate, the snapshot and the briefing."""
    if not past_ttl(ttl_days, verified_at, created_at, now_ms):
        return None
    since = (f"last verified {_utc_day(verified_at)}" if verified_at is not None
             else f"never verified since it was recorded on {_utc_day(created_at)}")
    return f"past its TTL of {ttl_days} day{'' if ttl_days == 1 else 's'}: {since}"


def detect_drift(nodes: Iterable[Node], repo: str, repo_dir: str = ".") -> list[DriftHit]:
    """Return nodes whose governed source changed after they were last verified.

    See scan_drift for the same result plus the number of rules actually checked, which
    is what a caller needs to tell "no drift" from "nothing was checked".

    `nodes` is any iterable of Node (Client.all_nodes() in local OR remote mode) —
    drift is mode-agnostic on the node side; only the git lookup is local to `repo_dir`.
    In scope: org nodes and this repo's own nodes (the same curation boundary as check()).
    Only nodes with a non-empty `files` glob list or a TTL participate.
    """
    return scan_drift(nodes, repo, repo_dir)[0]


def scan_drift(nodes: Iterable[Node], repo: str, repo_dir: str = ".", *,
               now_ms: int | None = None) -> tuple[list[DriftHit], int]:
    """Detect drift, and count the rules that were actually checked.

    A rule counts as checked only if it is in scope and either has a time limit, which the clock
    (`now_ms`, or the time now) answers, or declares `files` git could attribute a change to.
    Anything less is not a verdict either way, and an empty result with nothing checked is not
    "no drift": it is no evidence at all.
    """
    repo_scope = f"repo:{repo}"
    hits: list[DriftHit] = []
    checked = dated = 0
    # A retired lesson is not a rule anyone keeps proven (R2).
    rules = [(n, n.files or "") for n in nodes if n.scope in ("org", repo_scope)
             and watched(n.files, n.ttl_days) and n.status not in RETIRED_STATUSES]
    hist = _History(repo_dir)   # no deadline: the gate waits for git rather than skip a rule
    hist.walk(_key(files.split(",")) for _n, files in rules)
    for n, files in rules:
        key = _key(files.split(","))
        base = n.verified_at
        # A stamp with no observed check behind it is an assertion, and an assertion is not
        # a verification: that is the whole claim this tool makes. The snapshot path has
        # refused one since #36, while this path trusted verified_at alone, so a record
        # stamped without evidence cleared the gate exactly like a real pass (#20). Same
        # predicate on both paths now, and in the briefing's mark below.
        stamp = stamp_problem({"verified_at": base, "verified_by": n.verified_by,
                               "verified_commit": n.verified_commit})
        last = hist.last(key) if key else None
        if last is None and n.ttl_days is None:
            continue  # git couldn't attribute a change — not evidence of drift
        checked += 1
        dated += last is not None
        expired = _ttl_reason(n.ttl_days, base, n.created_at, now_ms)
        if base is None and last is not None:
            hits.append(DriftHit(
                n.id, n.title, n.scope, files, last, None,
                "governed source has commits but the rule was never verified",
            ))
        elif stamp:
            hits.append(DriftHit(n.id, n.title, n.scope, files, last or 0, base, stamp,
                                 evidence=False))
        elif base is not None and last is not None and _changed_since_check(n.verified_commit, base, key, hist):
            reason = "governed source changed after the rule was last verified"
            if n.verified_commit and hist.on_this_branch(n.verified_commit) is False:
                reason = _off_branch_reason(n.verified_commit)
            hits.append(DriftHit(n.id, n.title, n.scope, files, last, base, reason))
        elif expired:
            hits.append(DriftHit(n.id, n.title, n.scope, files, last or 0, base, expired, expired=True))
    if not hits and not dated and any(files for _n, files in rules) and _head_files(repo_dir) is None:
        return [], 0        # git answers nothing here: clocks alone are no all-clear for the lessons with files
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
    """Whether any governed path exists in this checkout, committed or not. A path that cannot be looked at, in
    a folder this user cannot open or with a name too long, counts as not here, as Python 3.14 answers it: on
    3.11 to 3.13 exists() raises, which ended `okl check` with a traceback and blocked the prompt (#643). The
    lesson is still briefed, marked UNCHECKED."""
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
        except (OSError, ValueError, NotImplementedError):   # not readable, or an absolute or malformed pattern
            continue
    return False


def _drift_eligible(rec: dict[str, Any], repo_scope: str) -> bool:
    """Whether drift judges a briefed record at all: it governs files or has a TTL, is in scope, is live.

    Retired: scan_drift skips it, so marking it STALE here broke "the briefing and the CI
    gate never disagree", with no okl reverify able to clear it (R2 review)."""
    return (watched(rec.get("files"), rec.get("ttl_days")) and rec.get("scope") in ("org", repo_scope)
            and rec.get("status") not in RETIRED_STATUSES)


def _record_expired(rec: dict[str, Any], now_ms: int | None = None) -> dict[str, Any] | None:
    """The verdict on a briefed record whose time limit has run out, or None. It asks git nothing."""
    if rec.get("ttl_days") is not None and stamp_problem(rec):
        # The clock would run from a stamp no check stands behind.
        return {"files": rec.get("files") or "", "reason": "verified with no observed check"}
    base = rec.get("verified_at")
    created = rec.get("created_at")
    if base is None and created is None:
        return None      # nothing says when its clock began: counted from 1970, a new lesson read as expired
    reason = _ttl_reason(rec.get("ttl_days"), base, created or 0, now_ms)
    return None if reason is None else {"files": rec.get("files") or "", "reason": reason, "expired": True,
                                        "proven": base is not None}


def _record_drift(rec: dict[str, Any], repo_scope: str, repo_dir: str,
                  hist: _History | None = None, now_ms: int | None = None) -> dict[str, Any] | None:
    """scan_drift's verdict for one briefed record (a dict, as check returns it), or None.
    Raises GitTimeoutError when `hist`'s deadline passed before git said when its files changed."""
    if not _drift_eligible(rec, repo_scope):
        return None
    found = _files_drift(rec, repo_dir, hist or _History(repo_dir)) if rec.get("files") else None
    past = _record_expired(rec, now_ms)
    if found and past and past.get("expired"):
        found["also"] = past["reason"]       # one verdict, and what clears it leaves this one standing
    return found or past


def _files_drift(rec: dict[str, Any], repo_dir: str, hist: _History) -> dict[str, Any] | None:
    """_record_drift's verdict from the files the record governs, or None."""
    globs = [g for g in rec["files"].split(",") if g.strip()]
    key = _key(globs)
    last = hist.last(key)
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
    if last is None or not _changed_since_check(commit, base, key, hist):
        return None
    out = {"files": rec["files"], "changed": _utc_day(last), "verified": _utc_day(base),
           "reason": "changed since last verified"}
    # Checked on another branch: its dates cannot explain the verdict (the check can be
    # newer than the change), so say what happened instead (#126).
    if commit and hist.on_this_branch(commit) is False:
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


def annotate_briefing(result: dict[str, Any], repo: str, repo_dir: str = ".", *, spent_s: float = 0.0,
                      now_ms: int | None = None) -> int:
    """Mark the briefed lessons whose governed code changed after their last check (#93), or whose time
    limit has run out (#231).

    Until now only `okl drift` and the CI gate said so; the briefing that puts a lesson in
    front of the agent stayed silent, so the agent trusted a lesson that might no longer
    hold. Copilot Memory re-checks citations before using a fact for the same reason.
    Only the briefed records are checked, all of them in one walk over history within
    GIT_TIMEOUT (one `git log` each, 15 s apiece, could keep a prompt waiting minutes), and
    it runs on the client because a shared service has no checkout of this repo. Returns
    how many were marked as drifted.

    `spent_s` is how long the prompt hook had already spent on tries that failed, and git gets that much
    less: a slow git costs the briefing marks it can say are missing, while a hook that outlasts its own
    timeout costs the whole briefing, with nothing said (#635).

    A lesson git did not date in that time is marked NOT CHECKED (its verdict carries
    `checked: False`) and counted apart, under `drift_not_checked`: not knowing is not drift.

    Every other briefed lesson that no observed check backs is marked unchecked (#222), and
    counted apart: drift's count is still what the gate would say.
    """
    repo_scope = f"repo:{repo}"
    verdicts: dict[str, dict[str, Any] | None] = {}
    proofs: dict[str, str | None] = {}
    hist = _History(repo_dir, deadline=time.monotonic() + max(0.0, GIT_TIMEOUT - spent_s))
    hist.walk(_key((rec.get("files") or "").split(",")) for value in result.values() if isinstance(value, list)
              for rec in value if isinstance(rec, dict) and _drift_eligible(rec, repo_scope))
    for key, value in result.items():
        if key == "next_actions" or not isinstance(value, list):
            continue
        briefed = key in _BRIEFED
        for rec in value:
            if not isinstance(rec, dict) or not rec.get("id"):
                continue
            if rec["id"] not in verdicts:
                try:
                    verdicts[rec["id"]] = _record_drift(rec, repo_scope, repo_dir, hist, now_ms)
                except GitTimeoutError:
                    # Said on the lesson, and counted apart: git never said its files changed, so it is
                    # not drift, and counted as drift it reached the person's line and the exposure log
                    # as a change nobody had seen (the sweep before 0.23.0, #591). Its time limit needs no git.
                    verdicts[rec["id"]] = _record_expired(rec, now_ms) or {"files": rec["files"], "reason": NOT_CHECKED, "checked": False}
            if briefed and rec["id"] not in proofs:
                proofs[rec["id"]] = _record_proof(rec, verdicts[rec["id"]])
            _mark(rec, verdicts[rec["id"]], proofs.get(rec["id"]) if briefed else None)
    # A routed action is the same record, shown once at the top; it carries the marks too.
    for action in result.get("next_actions") or []:
        _mark(action, verdicts.get(action.get("id")), proofs.get(action.get("id")))
    return _count_marks(result, verdicts, proofs)


def _count_marks(result: dict[str, Any], verdicts: dict[str, dict[str, Any] | None],
                 proofs: dict[str, str | None]) -> int:
    """The briefing's counts of its marked lessons, each set on `result` only when there is one; returns
    the drifted count. A lesson git did not date in time is counted apart from drift (#591)."""
    counts = {"drifted": sum(1 for v in verdicts.values() if v and v.get("checked") is not False),
              "expired": sum(1 for v in verdicts.values() if v and v.get("expired")),
              "drift_not_checked": sum(1 for v in verdicts.values() if v and v.get("checked") is False),
              "unchecked": sum(1 for p in proofs.values() if p == "unchecked"),
              "covers_new_code": sum(1 for p in proofs.values() if p == "new-code")}
    result.update({k: n for k, n in counts.items() if n})
    return counts["drifted"]


def _head_files(repo_dir: str) -> list[str] | None:
    """Every path committed at HEAD, or None when git cannot say (no repo, no commits)."""
    try:
        # No timeout: one listing of HEAD, and a timeout here read as no file at all, so every
        # lesson that governs nothing went unreported (the 2026-12-09 sweep of silent drops).
        out = subprocess.run(["git", "-C", repo_dir, "ls-tree", "-r", "--name-only", "-z", "HEAD"],
                             capture_output=True, env=git_env(repo_dir))
    except FileNotFoundError:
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
                "and none with a TTL, so this is not an all-clear.")
    if not hits:
        basis = f"{checked} rule(s) checked, " if checked is not None else ""
        return (f"OKL drift: OK — {basis}no encoded rule's governed source changed after its "
                "last verification.")
    lines = [f"OKL drift: {len(hits)} rule(s) may be stale (source changed after verification"
             + (", or past a TTL" if any(h.expired for h in hits) else "") + "):", ""]
    for h in hits:
        when = _utc_day(h.last_change_ms) if h.last_change_ms else "unknown"
        ver = ("never verified" if h.verified_at is None
               else ("stamped " + _utc_day(h.verified_at) + ", unverified") if not h.evidence
               else "verified " + _utc_day(h.verified_at))
        lines.append(f"  • [{h.node_id}] {h.title}")
        if h.files:
            lines.append(f"      files: {h.files}")
        lines.append((f"      last source change: {when} · " if h.files else "      ") + f"{ver} → {h.reason}")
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


def _entry(n: Node) -> dict[str, Any]:
    """A rule as the snapshot holds it. A lesson with a time limit adds it, and, never verified, the date
    its clock runs from. Added only there, so no other entry changed form when this was new (#231). An
    okl of 0.25.0 or older ignores both fields."""
    e = {f: getattr(n, f) for f in _FIELDS}
    if n.ttl_days is not None:
        e.update(files=n.files or "", ttl_days=n.ttl_days)
        if n.verified_at is None:
            e["created_at"] = n.created_at
    return e


def snapshot(nodes: Iterable[Node], repo: str) -> dict[str, Any]:
    """The rules drift would check for `repo`, in the committed-file shape.

    Only what drift reads: no bodies, so the file publishes titles and evidence, not
    lessons. Sorted and with no generated timestamp, so an unchanged store exports
    byte-identically and the diff shows exactly which verifications moved.
    """
    repo_scope = f"repo:{repo}"
    rules = [_entry(n) for n in nodes
             if watched(n.files, n.ttl_days) and (n.scope == "org" or n.scope == repo_scope)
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
    began = {n.id: n.created_at for n in nodes}
    off = {n.id for n, _c in off_branch(nodes, repo, repo_dir)}
    if not off:
        return snap
    old = {r["id"]: r for r in (committed or {}).get("rules", [])
           if isinstance(r, dict) and isinstance(r.get("id"), str)}
    # The stamp is this branch's; the time limit is the lesson's, the same on every branch (#231).
    def kept(r: dict[str, Any]) -> dict[str, Any]:
        e = {k: v for k, v in old[r["id"]].items() if k not in ("ttl_days", "created_at")}
        if "ttl_days" in r:
            e["ttl_days"] = r["ttl_days"]
            if e.get("verified_at") is None:
                e["created_at"] = began[r["id"]]      # never verified on this branch: the clock runs from here
        return e
    snap["rules"] = [kept(r) if r["id"] in off else r for r in snap["rules"]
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
                         capture_output=True, text=True, encoding="utf-8", env=git_env(repo_dir))
    if top.returncode != 0:
        raise ValueError(f"{repo_dir!r} is not a git repository")
    rel = subprocess.run(["git", "-C", repo_dir, "ls-files", "--full-name", "--", path],
                         capture_output=True, text=True, encoding="utf-8", env=git_env(repo_dir)).stdout.strip()
    if not rel:
        raise ValueError(f"{path} is not committed -- a gate reads committed files only")
    out = subprocess.run(["git", "-C", repo_dir, "show", f"HEAD:{rel}"],
                         capture_output=True, text=True, encoding="utf-8", env=git_env(repo_dir))
    if out.returncode != 0:
        raise ValueError(f"{path} is staged but not in HEAD -- commit it first")
    try:
        snap = json.loads(out.stdout)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(snap, dict) or snap.get("format") != SNAPSHOT_FORMAT:
        raise ValueError(f"{path} is not an {SNAPSHOT_FORMAT} file")
    return snap


def _clock_readable(r: dict[str, Any]) -> bool:
    """Whether a snapshot entry's time limit can be judged. With no date to run from, a lesson never
    verified would count as recorded today, on every run, and never expire."""
    ttl, made = r.get("ttl_days"), r.get("created_at")
    if ttl is None:
        return True
    return in_range(ttl, MAX_TTL_DAYS, MIN_TTL_DAYS) and (r.get("verified_at") is not None
                                                          or in_range(made, MAX_EPOCH_MS))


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
                and (r.get("verified_commit") is None or isinstance(r.get("verified_commit"), str))
                and _clock_readable(r)):
            rid = r.get("id") if isinstance(r, dict) else None
            problems.append(f"[{rid or '?'}] malformed entry: needs string id/title/scope/"
                            "files and an integer verified_at or null, and with a ttl_days a whole "
                            "number of days and, never verified, an integer created_at")
            continue
        why = stamp_problem(r)
        if why:
            problems.append(f"[{r.get('id')}] {why}")
            continue
        nodes.append(Node(type=r.get("type") or "Rule", title=r["title"], scope=r["scope"],
                          files=r["files"], verified_at=r.get("verified_at"),
                          verified_by=r.get("verified_by"),
                          verified_commit=r.get("verified_commit"), id=r["id"], ttl_days=r.get("ttl_days"),
                          **({"created_at": r["created_at"]} if in_range(r.get("created_at"), MAX_EPOCH_MS) else {})))
    return nodes, problems
