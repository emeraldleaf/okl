"""Storage layer for the Observed Knowledge Ledger (OKL).

Swappable backend: SQLite by default (a file, or :memory:), Postgres when
``OKL_DATABASE_URL`` starts with ``postgres``.  Both speak the same node/edge
schema from the design doc (``the-sixth-surface.md`` Appendix A).

The store is the ONLY thing that touches the database.  The service and the
client reach it through this class, never through raw SQL of their own — so
promoting SQLite -> Postgres is a one-env-var change, no call-site edits.
"""
from __future__ import annotations

import ast
import contextlib
import datetime as _dt
import fnmatch
import json
import os
import re
import time
import uuid
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Protocol, runtime_checkable

# Node types and edge relations are closed vocabularies (design doc §3.2).
NODE_TYPES = {
    "Defect", "Gate", "Rule", "Claim", "Retraction", "Tombstone",
    "Decision", "PriorArt", "Vocabulary", "Entity",
}
EDGE_RELS = {
    "CATCHES", "ENCODES", "REFUTES", "RETRACTS", "SUPERSEDES",
    "VERIFIED_ON", "RECURS_IN", "CONTRADICTS", "DEFINED_IN",
}
VALID_STATUS = {
    None, "live", "narrowed", "retracted", "open", "resolved", "stale", "obsolete",
    "superseded",
}
# The statuses `okl retire` sets (okl review R2). A retired lesson is not a rule anyone
# keeps proven, so drift skips it; superseded and obsolete ones are also left out of
# briefings, while a retracted one is briefed as AVOID. "resolved" is not here: a fixed
# defect keeps briefing against its return.
RETIRED_STATUSES = frozenset({"retracted", "obsolete", "superseded"})
# The kinds a Retirement records (core.retire): wrong, obsolete, or superseded by another lesson.
RETIREMENT_KINDS = frozenset({"wrong", "obsolete", "superseded"})
# What the columns hold. ttl_days is a 32-bit INTEGER on Postgres and the times are BIGINT, so a number past
# these refuses the write there (a 500 from a service) and, past 64 bits, on SQLite too; a negative one is no
# count of days or epoch time at all. Text may not hold a NUL: Postgres refuses it, SQLite keeps it.
MAX_TTL_DAYS = 2**31 - 1
MIN_TTL_DAYS = -(2**31)        # the column's own floor: a store from before this check may hold one below 0
# The last millisecond of 9999-12-31: a datetime can say no later time, and `okl show` formats these
# (a synced verified_at near 2**63 - 1 crashed it; CodeRabbit CLI review of #505).
MAX_EPOCH_MS = 253_402_300_799_999


def in_range(value: Any, high: int, low: int = 0) -> bool:
    """Whether `value` is a whole number from `low` to `high`: a bool is not one, nor is a float."""
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high



def watched(files: str | None, ttl_days: int | None) -> bool:
    """Whether drift has anything to judge a lesson by: files it governs, or a time limit."""
    return bool((files or "").strip()) or ttl_days is not None


def past_ttl(ttl_days: int | None, verified_at: int | None, created_at: int, now_ms: int | None = None) -> bool:
    """Whether a lesson's time limit has run out: `ttl_days` after its last verification, or after it was
    recorded when it never had one. False with no limit. The one clock the briefing, `okl drift` and CI's
    snapshot read: each with a rule of its own, the gate passed what the briefing called stale (#231)."""
    if ttl_days is None:
        return False
    base = verified_at if verified_at is not None else created_at
    return (now_ms if now_ms is not None else _now_ms()) - base > ttl_days * 86_400_000


# Records that are never advice: a withdrawn claim, a retired identifier, a tag declaration. Kept
# here, below drift and core, because both ask it and neither may import the other: drift for
# the UNCHECKED mark, core for the count of how lessons are held (#524).
NOT_ADVICE = frozenset({"Retraction", "Tombstone", "Vocabulary"})


# What a check can be claimed to cover (CheckRun.covers, #524).
COVERS = ("new-code", "instance")

# The evidence stamp `okl verify` writes at the end of verified_by, and the predicate the drift
# gate, the briefing and the hygiene report share. Here, below drift and core, so both read one
# rule (review of #316: the report counted a lesson checked that every briefing marked UNCHECKED).
# The commit sits BEFORE the time stamp, so an okl older than #102 still finds the stamp
# at the end and keeps reading the snapshot (it just compares times).
_STAMP = re.compile(r"(?: on commit ([0-9a-f]{7,64}))? @ (\d{4}-\d\d-\d\dT\d\d:\d\dZ)$")
# `okl verify` writes its evidence stamp (minute resolution) just before the store sets
# verified_at, so the two can straddle a minute boundary, and a remote service's clock is
# not the caller's. So verified_at must fall from one minute before the stamped minute to
# five minutes after it -- a hand edit can move it that far at most, never past a commit
# made later than that. Pinned at both edges by a test.
_STAMP_SKEW_MS = (-60_000, 5 * 60_000)

def _utc_day(ms: int) -> str:
    """Epoch-ms -> YYYY-MM-DD in UTC.

    `utcfromtimestamp` is deprecated from 3.12 and returns a naive datetime that silently
    reads as local time wherever it is later compared or formatted. Drift timestamps are
    compared against git commit times across machines and timezones, so naive is wrong.
    """
    return _dt.datetime.fromtimestamp(ms / 1000, tz=_dt.UTC).strftime("%Y-%m-%d")

def stamp_problem(rule: Mapping[str, Any]) -> str | None:
    """Why this entry's verification cannot be trusted, or None.

    The snapshot is an ordinary file, so its verified_at can be edited. An entry is
    accepted only when verified_at falls at the minute `okl verify` stamped into its
    evidence: editing the number alone is refused. Editing both is still possible -- it
    is a deliberate forgery in a reviewed diff, and review is the guard for that.
    """
    at = rule.get("verified_at")
    if at is None:
        return None                      # never verified: drift reports it, nothing to trust
    m = _STAMP.search(rule.get("verified_by") or "")
    if not m:
        return "verified_at is set but verified_by carries no `okl verify` evidence stamp"
    stamped = int(_dt.datetime.strptime(m.group(2), "%Y-%m-%dT%H:%MZ")
                  .replace(tzinfo=_dt.UTC).timestamp() * 1000)
    lo, hi = _STAMP_SKEW_MS
    if not (stamped + lo <= at < stamped + hi):
        return (f"verified_at ({_utc_day(at)}) does not match the evidence stamp "
                f"({m.group(2)}) -- edited by hand?")
    # The commit is bound the same way. Unbound, setting it to HEAD would clear drift with
    # one edit -- the forgery the stamp check exists to stop.
    commit = rule.get("verified_commit")
    if commit is not None and not (m.group(1) and commit.startswith(m.group(1))):
        return "verified_commit does not match the commit its evidence names -- edited by hand?"
    return None


_MAGIC = re.compile(r"^:\(([a-z,]*)\)(.*)$|^:/(.*)$")


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """git's `:(glob)` pattern as a regex: `*` and `?` stay within one directory, `**/` is any
    number of directories, and a trailing `/**` is everything inside."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pattern.startswith("/**", i) and i + 3 == len(pattern):
            out.append("/.*"); i += 3
        elif pattern[i] == "*":
            out.append("[^/]*"); i += 1
        elif pattern[i] == "?":
            out.append("[^/]"); i += 1
        else:
            out.append(re.escape(pattern[i])); i += 1
    return re.compile("".join(out) + r"\Z")


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _ascii_lower(text: str) -> str:
    """`text` with A to Z folded, as git's `:(icase)` folds case, and nothing else: str.lower folds all
    of Unicode, so `:(icase)K*.py` matched a file named with the Kelvin sign, which git does not, and
    drift dated that rule by a commit to it (the sweep before 0.23.0, #593)."""
    return text.translate(_ASCII_LOWER)


def path_matches(glob: str, path: str) -> bool:
    """Whether a lesson's `files` entry covers a repo-relative path, as drift's `git log` reads
    the same entry: by default the path itself, a directory above it, or an fnmatch pattern whose
    `*` also crosses `/`; with git's pathspec magic, `:(glob)` (`**/` for any directories),
    `:(literal)`, `:(icase)` and `:(top)` or `:/` (paths here are already from the top). Any other
    magic matches nothing rather than a guess. Here, below drift and core, so the drift gate and
    the briefing by path (#94) read one rule."""
    entry = glob.strip()
    magic: set[str] = set()
    m = _MAGIC.match(entry)
    if m:
        magic = set(filter(None, (m.group(1) or "").split(",")))
        entry = m.group(2) if m.group(3) is None else m.group(3)
        if magic - {"glob", "literal", "icase", "top"}:
            return False
    g = entry.rstrip("/")
    if not g:
        return False
    if "icase" in magic:
        g, path = _ascii_lower(g), _ascii_lower(path)
    if path == g or path.startswith(g + "/"):
        return True
    if "literal" in magic:
        return False
    if "glob" in magic:
        return bool(_glob_regex(g).match(path))
    return fnmatch.fnmatchcase(path, g)


def _entry_magic(glob: str) -> tuple[str, set[str]] | None:
    """A `files` entry split into its pattern and its pathspec magic; None for an entry that
    starts with ':' in a form path_matches does not parse (`:!x`, `:^x`, `:(attr:...)x`)."""
    entry = glob.strip()
    if not entry.startswith(":"):
        return entry, set()
    m = _MAGIC.match(entry)
    if not m:
        return None
    if m.group(3) is not None:
        return m.group(3), {"top"}
    return m.group(2), set(filter(None, (m.group(1) or "").split(",")))


def reads_like_git(glob: str) -> bool:
    """Whether path_matches reads this `files` entry exactly as `git log -- <entry>` does, so drift
    can match the paths of one walk over history in Python. Not for magic it does not know
    (exclude, attr), a character class or a backslash, which git's wildmatch reads otherwise than
    fnmatch, a `?` (one byte to git, one character here), a non-ASCII `:(icase)` entry, a `**` git
    reads otherwise in `:(glob)`, or a path git would normalise first (`/x`, `./x`, `a/../b`):
    drift asks git itself about an entry like those."""
    split = _entry_magic(glob)
    return split is not None and not _read_otherwise(split[0].rstrip("/"), split[1])


def _read_otherwise(g: str, magic: set[str]) -> bool:
    """Whether git reads the entry `g` (its trailing slashes gone), under `magic`, otherwise than
    path_matches does: see reads_like_git."""
    if magic - {"glob", "literal", "icase", "top"} or not g or g.startswith("/") \
            or any(part in (".", "..", "") for part in g.split("/")):
        return True
    if "icase" in magic and not g.isascii():
        return True      # git folds A to Z only, as path_matches does; whether the rest agree is git's to say
    if "literal" in magic:
        return False
    # git's `?` takes one byte, _glob_regex and fnmatch one character (é is two); in :(glob), git
    # reads `**` as any directories only as a whole segment other than the only one, and
    # _glob_regex reads the rest (`**` alone, `dd**`) as `*`.
    return "?" in g or any(c in g for c in "[\\") or (
        "glob" in magic and "**" in g and (g == "**" or any("**" in part and part != "**" for part in g.split("/"))))


def from_top(glob: str) -> bool:
    """Whether a `files` entry names paths from the repository's top (`:(top)x`, `:/x`), not from
    the folder okl runs in; drift reads the rest from that folder, as git does."""
    split = _entry_magic(glob)
    return split is not None and "top" in split[1]


# What `okl verify` writes after the command it ran: the signal it matched, the commit, the time.
_AFTER_RUN = re.compile(r"(?:, matched (?P<expect>.+?))?(?: on commit [0-9a-f]{7,64})? @ \d{4}-\d\d-\d\dT\d\d:\d\dZ\Z",
                        re.DOTALL)
_RUN_END = "` exit 0"


def stored_check(verified_by: str | None) -> tuple[str, str | None] | None:
    """The command and expected signal `okl verify` recorded in a lesson's evidence, or None
    where it names none (never verified, or stamped by an import that carried no evidence).

    The command ends at the last "` exit 0" whose remainder reads as what verify writes after
    a run. The last one in the whole text is not always it: an --expect that holds those same
    characters puts them in the evidence a second time, and reading from there cut the command
    short, so `okl reverify` listed a command nobody stored and the claim kept under the real
    one was never found (CodeRabbit on #524). One parser, here, for reverify and for the claim."""
    if not verified_by or not verified_by.startswith("`"):
        return None
    end = len(verified_by)
    while (end := verified_by.rfind(_RUN_END, 0, end)) > 0:
        after = _AFTER_RUN.fullmatch(verified_by, end + len(_RUN_END))
        if after and after["expect"] is None:
            return verified_by[1:end], None
        if after:
            try:
                expect = ast.literal_eval(after["expect"])
            except (ValueError, SyntaxError):
                continue
            if isinstance(expect, str):
                return verified_by[1:end], expect
    # Evidence that does not end the way verify writes it now: read as before, from the last one.
    end = verified_by.rfind(_RUN_END)
    rest = verified_by[end + len(_RUN_END):] if end > 0 else ""
    return (verified_by[1:end], None) if end > 0 and not rest.startswith(", matched ") else None


def stored_command(verified_by: str | None) -> str | None:
    """The command in a lesson's evidence (stored_check), or None where it names none."""
    check = stored_check(verified_by)
    return check[0] if check else None


def claimed_cover(claims: Mapping[tuple[str, str], str], node_id: str, verified_by: str | None) -> str | None:
    """What the check behind a lesson's stamp is claimed to cover, or None for no claim. The
    claim belongs to the lesson and the command that verified it: a different command is a
    different check, and has to be claimed for anew."""
    command = stored_command(verified_by)
    return claims.get((node_id, command)) if command else None


def has_observed_check(rule: Mapping[str, Any]) -> bool:
    """Whether an observed check backs this record: `okl verify` stamped it, and the stamp holds."""
    return rule.get("verified_at") is not None and stamp_problem(rule) is None

# Subject tags are a controlled vocabulary like NODE_TYPES: grow it by editing this
# set (a deliberate curation act), not ad hoc — freeform tags sprawl and stop filtering.
# Stacks mirror the scaffold profiles; the rest are cross-cutting subjects.
KNOWN_TAGS = {
    "dotnet", "react", "python-rag", "geospatial",            # stacks (= scaffold profiles)
    "eval-integrity", "agent-safety", "security",             # cross-cutting subjects
    "retrieval-design", "data-quality", "method",
    "messaging",   # added 2026-07-21 for the .NET platform canon import (broker/queue/event-driven design)
    "python",      # added 2026-09-02 for okl's own language canon. Distinct from
                   # `python-rag`, which is a STACK tag for one service's RAG pipeline:
                   # a review found this repo had 75 dotnet-tagged records governing a
                   # Python codebase and no tag under which to file its own conventions.
    "frontend",    # added 2026-09-17 when emeraldleaf-dev joined: a hand-rolled Astro site
                   # with no UI framework, so `react` does not fit. Covers markup whitespace
                   # semantics, CSS layout and responsive behaviour, and browser rendering.
    "prose",       # added 2026-09-17 with `frontend`. Writing is governed in these repos the
                   # way code is (an em-dash budget, a claims-must-be-supported rule, voice),
                   # and those lessons had no subject to file under.
}


# The stack half of the vocabulary — "what technology is this about". Distinguished from
# subject tags because the two filter differently: a repo that does not do .NET wants no
# .NET records, however cross-cutting their subject. Kept beside KNOWN_TAGS so adding a
# stack cannot silently land in the wrong half.
STACK_TAGS = {"dotnet", "react", "python-rag", "geospatial", "python"}


def split_tags(tags: str | None) -> set[str]:
    """Normalize a comma-separated tag string to a set of lowercase labels."""
    return {t.strip().lower() for t in (tags or "").split(",") if t.strip()}


def _now_ms() -> int:
    """Epoch milliseconds. Milliseconds because git commit times are compared against
    verification stamps, and second resolution loses ordering within a busy minute."""
    return int(time.time() * 1000)


def new_id(prefix: str = "n") -> str:
    """A short prefixed id (n_ for nodes).

    Random rather than sequential: ids from different machines land in one shared
    store, so a counter would collide.
    """
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class Node:
    """One record in the ledger: a typed lesson (a Rule, Defect, Gate, ...) and its metadata.

    `id` and `created_at` are filled in when not given. Building a Node does not
    validate it; Store.add_node does, before writing.
    """

    # The text fields. A shared service's /update took any JSON, so a list, or a string
    # where a number belongs, reached the database: `ttl_days="x"` was stored, then crashed
    # every read of that lesson (review of okl R1). Checked in validate, every write path is.
    _TEXT_FIELDS = ("type", "title", "scope", "repo", "body", "status", "found_by", "owner",
                    "files", "symptom", "fix", "tags", "applies_to", "verified_by",
                    "verified_commit", "aliases", "triggers")

    type: str
    title: str
    scope: str = "repo:unknown"          # 'org' or 'repo:<name>'
    repo: str | None = None
    body: str | None = None
    status: str | None = None
    found_by: str | None = None
    verified_at: int | None = None       # epoch ms; None = never verified
    ttl_days: int | None = None
    owner: str | None = None
    files: str | None = None             # comma-sep path globs this node governs (drift detector)
    symptom: str | None = None           # Symptom→Cause→Fix schema (cause lives in body)
    aliases: str | None = None           # the words a developer uses when it bites, "; "-separated
                                         # ("logged out on refresh; session lost"); indexed with the
                                         # symptom; a one-word alias is the record's subject (#258)
    triggers: str | None = None          # whole phrasings of the moments it applies, one per line:
                                         # the tasks, symptoms and other words a developer would use
                                         # before knowing the lesson exists. Write-time expansion
                                         # (doc2query, HyPE), indexed in their own column (#291)
    fix: str | None = None
    tags: str | None = None              # comma-sep subject labels ("react,security"); orthogonal to scope
    applies_to: str | None = None        # comma-sep stacks this lesson is VALID for; None/"any" = everywhere
    verified_by: str | None = None       # evidence trail: the observed check that last stamped verified_at
    verified_commit: str | None = None   # git HEAD that check passed at; drift diffs the governed files there vs HEAD (#102)
    id: str = field(default_factory=lambda: new_id("n"))
    created_at: int = field(default_factory=_now_ms)

    def _check_field_types(self) -> None:
        """Reject a field of the wrong type, before validate reads any of them."""
        # Required text may not be None: a row sent to POST /sync with "scope": null reached
        # validate's scope.startswith and failed as a 500, not a refusal (CodeRabbit CLI review, #505).
        for name in ("id", "type", "title", "scope"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"{name} is required text, got {getattr(self, name)!r}")
        for name in ("id", *self._TEXT_FIELDS):
            value = getattr(self, name)
            if value is not None and "\x00" in value:
                raise ValueError(f"{name} holds a NUL character, which a Postgres store cannot keep")
        if self.ttl_days is not None and not in_range(self.ttl_days, MAX_TTL_DAYS, MIN_TTL_DAYS):
            raise ValueError(f"ttl_days must be a whole number of days from {MIN_TTL_DAYS} to {MAX_TTL_DAYS}, "
                             f"got {self.ttl_days!r}")
        # Times are epoch milliseconds. SQLite keeps text it cannot read as a number in an INTEGER
        # column, so a synced "verified_at": "not-a-time" was stored and broke is_stale on every
        # later read of that row (CodeRabbit CLI review, #505).
        for name, value in (("verified_at", self.verified_at), ("created_at", self.created_at)):
            if (value is not None or name == "created_at") and not in_range(value, MAX_EPOCH_MS):
                raise ValueError(f"{name} must be epoch milliseconds (a whole number from 0 to {MAX_EPOCH_MS}), "
                                 f"got {value!r}")

    def validate(self, known_tags: set[str] | None = None) -> None:
        """Reject a malformed node. `known_tags` widens the tag vocabulary beyond the
        package floor; Store.add_node supplies the store's declared additions."""
        for name in self._TEXT_FIELDS:
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{name} must be text, got {type(value).__name__}")
        self._check_field_types()
        if self.type not in NODE_TYPES:
            raise ValueError(f"unknown node type {self.type!r}; valid: {sorted(NODE_TYPES)}")
        if self.status not in VALID_STATUS:
            raise ValueError(f"unknown status {self.status!r}; valid: {sorted(s for s in VALID_STATUS if s)}")
        if not (self.scope == "org" or self.scope.startswith("repo:")):
            raise ValueError(f"scope must be 'org' or 'repo:<name>', got {self.scope!r}")
        # applies_to is WHERE A LESSON IS VALID, which tags cannot express: a stack tag
        # records where a lesson was FOUND. "In-memory rate limiters weaken at N instances"
        # carries `dotnet` because that is the codebase it came out of, and is true of every
        # runtime. Filtering the first as though it were the second hid 35 of 172 records and
        # caused a measured regression (REPORT.md §4d). None means "anywhere", so the default
        # is the permissive behaviour that was already there.
        applies = split_tags(self.applies_to) - {"any"}
        unknown_stacks = applies - STACK_TAGS
        if unknown_stacks:
            raise ValueError(
                f"applies_to must name stacks from {sorted(STACK_TAGS)} (or 'any'), "
                f"got {sorted(unknown_stacks)}")
        # The vocabulary is closed but not FIXED. KNOWN_TAGS is the floor shipped in the
        # package; a store widens it by recording Vocabulary nodes, and Store.add_node
        # passes the widened set in. Baking the whole vocabulary into the package meant a
        # Go, Rust or PowerShell team could not file a lesson under its own language
        # without forking — everything else in okl is language-agnostic, and this was the
        # single thing that was not. Closed-per-store still catches the typo the closed
        # vocabulary exists to catch: `securty` is rejected everywhere it was not declared.
        vocab = KNOWN_TAGS | (known_tags or set())
        unknown = split_tags(self.tags) - vocab
        if unknown:
            declared = sorted(vocab - KNOWN_TAGS)
            raise ValueError(
                f"unknown tag(s) {sorted(unknown)}; this store's vocabulary is "
                f"{sorted(vocab)}"
                + (f" (of which {declared} were declared here)" if declared else "")
                + " — declare a new one with: okl record --type Vocabulary --scope org "
                  "--title <tag> --body 'why this subject exists here'")

    def is_stale(self, now_ms: int | None = None) -> bool:
        """A node past its TTL is stale (design doc §3.6 — demote, don't delete)."""
        return past_ttl(self.ttl_days, self.verified_at, self.created_at, now_ms)


@dataclass
class Edge:
    """A directed, typed link from `src` to `dst`, read as a sentence: a Gate CATCHES a Defect.

    `dst` need not be a node id: seed packs write `defect RECURS_IN <repo name>`.
    """

    src: str
    rel: str
    dst: str
    created_at: int = field(default_factory=_now_ms)

    def validate(self) -> None:
        """Raise ValueError if a field has the wrong type or `rel` is not one of EDGE_RELS. Only the
        relation was checked, so a synced edge with "created_at": "yesterday" was stored as text in
        an INTEGER column (lesson typed-closed-request-models, review of #505)."""
        for name in ("src", "rel", "dst"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or "\x00" in value:
                raise ValueError(f"an edge's {name} must be text with no NUL character, got {value!r}")
        if not in_range(self.created_at, MAX_EPOCH_MS):
            raise ValueError(f"an edge's created_at must be epoch milliseconds (a whole number from 0 to "
                             f"{MAX_EPOCH_MS}), got {self.created_at!r}")
        if self.rel not in EDGE_RELS:
            raise ValueError(f"unknown edge relation {self.rel!r}; valid: {sorted(EDGE_RELS)}")


# ---------------------------------------------------------------------------
# Backend selection
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Briefing:
    """One logged briefing: when it ran, for which repo, and the lessons it showed.

    No task text: a briefing's task is usually the user's prompt, which can carry
    anything that was pasted into it. The ids are enough to count exposure (#129).
    """

    at: int                    # epoch milliseconds
    repo: str
    node_ids: tuple[str, ...]  # in the order the briefing showed them
    # The briefed lessons whose governed code had changed since their last check, as the
    # briefing marked them at the time (#252). Empty for rows logged before the column
    # existed, and for briefings a shared service answered (it has no checkout to compare).
    drifted_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Retirement:
    """One retirement of a lesson: when, as what, why, and what replaced it (R2).

    Kept in its own table rather than on the lesson's row: an okl from before R2 rewrites
    whole rows on SQLite (INSERT OR REPLACE) and would blank any column it does not know.
    """

    at: int                    # epoch milliseconds
    node_id: str
    kind: str                  # "wrong", "obsolete" or "superseded"
    reason: str
    by: str | None = None      # the replacement, for "superseded"


# A retirement's fields in order, as `okl push` sends them and /sync reads them.
RETIREMENT_FIELDS = tuple(f.name for f in fields(Retirement))


@dataclass(frozen=True)
class CheckRun:
    """One run of a lesson's check, passed or failed (okl review R3).

    The stamp on a lesson keeps only its last pass, so a check that caught a regression
    left no trace. Failures are the catches. Its own table, like retirements, so an older
    okl rewriting the lesson's row cannot lose it.
    """

    at: int                    # epoch milliseconds
    node_id: str
    passed: bool
    command: str
    outcome: str               # "exit 0", "exit 1", "timed out after 120s", ...
    expect: str | None = None
    commit: str | None = None
    # How long the run took, in seconds (#467): what `okl on-edit add --quick` chooses by. None
    # for a run logged before okl timed them, or by a client that did not.
    seconds: float | None = None
    # What the person who ran it says the check covers (#524): "new-code" when it reads every
    # file the rule could apply to, ones not yet written included (a lint rule, a contract, a
    # sweep), "instance" when it tests the code that existed. None is no claim. It is a claim:
    # okl cannot tell the two apart. Kept on the run, not on the lesson's row, for the reason
    # this table exists: an older okl rewrites that row whole and would blank it.
    covers: str | None = None


@dataclass(frozen=True)
class ReviewRun:
    """What one review after writing did, as `okl recap --log-review` read it from the session's
    transcript (#464): one row per (session, repo, review), so a session that asked for many reviews
    keeps each (#129). `review` is which one: the id of the call that ran it, or of the note that asked
    for one that never ran; a row logged before #129 has "" and stood for the session's last review.
    Logging a session again replaces all of its rows: the transcript grows, so the last reading is the
    whole one.

    Only ids, paths, counts, hashes, model names, booleans and the four verdict words: no code and no text
    of the session's. Its own
    table, like the check log, so an older okl rewriting a lesson's row cannot lose it.
    `checks` is one dict per sub-agent the review started: `agent` (its id), `model` (None when
    unknown), `lessons` (the lesson ids it was given or opened), `edited`, `edited_files` (paths in
    the repository, relative), `edited_outside` (how many it edited elsewhere: a count, never a path),
    `tests` (a fixed runner name, existing repository paths and the outcome), `tokens`,
    `cache_read_tokens` and `read` (whether its transcript could be read; an unread one claims no
    edit either way).

    `base` and `diff` say which change the review read, and `verdicts` what it found, by lesson id, in the
    words of reviewlog.VERDICTS, as the agent that ran the checks reported it (#605). None in all three is a
    row from before they were kept, or a transcript that does not hold them. A lesson in `checks` that
    `verdicts` does not name has no known verdict, which is never the same as held (`recap.verdict_of`).
    """

    at: int                    # epoch milliseconds: when the review began, or, where the transcript has no time, when it was logged
    session_id: str
    repo: str
    asked: bool                # the Stop hook's note asked for the review
    ran: bool                  # the agent ran `okl check --change`
    review: str = ""           # which review of the session; "" for a row from before #129
    files_changed: int | None = None     # None: not readable from the transcript
    lessons_listed: int | None = None
    tokens: int | None = None            # the work, with its sub-agents': input, output and cache creation
    pages_total: int | None = None       # the review's pages, 1 when it came whole (#481); None: unread
    pages_read: int | None = None        # how many of them came back to the agent
    cache_read_tokens: int | None = None  # cache reads apart, which dwarf the work and cost far less
    duration_s: int | None = None
    failed_launches: int = 0             # Agent calls that came back as an error, and started nothing
    checks: tuple[dict[str, Any], ...] = ()
    base: str | None = None              # the commit the change was compared with
    diff: str | None = None              # the change's id (changes.diff_id): the same at a push of the same work
    verdicts: dict[str, str] | None = None   # lesson id -> broken, held, no bearing or unknown; None: none reported


class Store:
    """Facade over whichever backend the environment selects."""

    def __init__(self, url: str | None = None) -> None:
        url = url or os.environ.get("OKL_DATABASE_URL") or "sqlite:///okl.db"
        self.url = url
        if url.startswith("postgres"):
            self._impl: _Backend = _PostgresBackend(url)
        elif url.startswith("sqlite"):
            path = url[len("sqlite:///"):] if url.startswith("sqlite:///") else ":memory:"
            self._impl = _SQLiteBackend(path)
        else:
            raise ValueError(f"unsupported OKL_DATABASE_URL scheme: {url!r}")
        try:
            self._impl.init_schema()
        except Exception:
            self._impl.close()   # a store that fails to open leaves no connection behind
            raise
        self._declared: set[str] | None = None
        # Set by the service that serves a copy `okl push` keeps (create_app): see briefings_embed.
        self.is_copy = False

    # -- writes -------------------------------------------------------------
    def add_node(self, node: Node) -> str:
        """Validate and write a node, replacing any node with the same id; return its id.

        Raises ValueError if the node is malformed or uses a tag this store has not declared.
        """
        # Validate against the floor PLUS whatever this store has declared. A
        # Vocabulary node is checked against the floor only, so declaring a tag can
        # never require the tag it is declaring.
        extra = set() if node.type == "Vocabulary" else self.declared_tags()
        node.validate(extra)
        if node.type == "Vocabulary" or self._was_vocabulary(node.id):
            # A declaration written, or one retyped away by an update or a --replace,
            # changes what this store declares.
            self._declared = None
        self._impl.upsert_node(node)
        return node.id

    def _was_vocabulary(self, node_id: str) -> bool:
        """Whether the stored row this write replaces is a Vocabulary declaration. Only
        asked while the declared-tag cache is filled, since only then can it go stale."""
        if self._declared is None:
            return False
        old = self._impl.get_node(node_id)
        return old is not None and old.type == "Vocabulary"

    def add_edge(self, edge: Edge) -> None:
        """Validate and write an edge; writing the same edge twice stores it once, with the
        later write's time.

        Raises ValueError for an unknown relation. The ends are not checked to exist.
        """
        edge.validate()
        self._impl.upsert_edge(edge)

    def remove_edge(self, src: str, rel: str, dst: str) -> bool:
        """Delete the edge `src -rel-> dst`; False when the store holds no such edge."""
        return self._impl.delete_edge(src, rel, dst)

    def declared_tags(self) -> set[str]:
        """Tags this store has declared, beyond the package floor.

        A Vocabulary node's title IS the tag. Cached because add_node calls this on
        every write and a seed run does hundreds; invalidated whenever a Vocabulary
        node is written.
        """
        if self._declared is None:
            self._declared = {n.title.strip().lower()
                              for n in self._impl.all_nodes()
                              if n.type == "Vocabulary" and n.title.strip()}
        return self._declared

    # -- reads --------------------------------------------------------------
    def get_node(self, node_id: str) -> Node | None:
        """Return the node with this id, or None if there is none."""
        return self._impl.get_node(node_id)

    def search(self, query: str, scope: str | None = None,
               node_types: Iterable[str] | None = None, limit: int = 25) -> list[Node]:
        """Return up to `limit` nodes matching any word of `query`, best match first.

        `scope` and `node_types` filter exactly; None or empty means no filter. A query
        with no word in it matches as a substring of any matchable field, unranked: an empty
        one matches every node, and `!!!` the nodes that contain it.
        """
        return self._impl.search(query, scope, list(node_types) if node_types else None, limit)

    def neighbors(self, node_id: str, rels: Iterable[str] | None = None) -> list[tuple[Edge, Node]]:
        """Return (edge, node at the other end) for each edge touching `node_id`, either direction.

        `rels` limits the relations; None or empty means all. Edges whose other end is
        not a node are left out.
        """
        return self._impl.neighbors(node_id, list(rels) if rels else None)

    def edges(self, rels: list[str]) -> list[Edge]:
        """Every edge whose relation is in `rels`. Deliberately dumb: interpretation lives
        in core, once, so the two backends cannot disagree about what an edge means.

        `rels` names what to return, so an empty list returns nothing. It is not a filter,
        as `rels` is in `neighbors` and `node_types` in `search`, where empty means all."""
        return self._impl.edges(list(rels))

    def all_nodes(self) -> list[Node]:
        """Return every node in the store, in no particular order."""
        return self._impl.all_nodes()

    # -- the exposure log (#129) ---------------------------------------------
    def log_briefing(self, repo: str, node_ids: Iterable[str],
                     drifted_ids: Iterable[str] = ()) -> None:
        """Append one briefing to the exposure log: now, for `repo`, showing `node_ids`,
        of which `drifted_ids` were marked as changed since their last check.

        Append-only. Two identical briefings are two rows, because exposure is a count.
        """
        self._impl.log_briefing(Briefing(at=_now_ms(), repo=repo, node_ids=tuple(node_ids),
                                         drifted_ids=tuple(drifted_ids)))

    def briefings(self, repo: str | None = None) -> list[Briefing]:
        """Every logged briefing, oldest first. `repo` filters exactly; None means all."""
        return self._impl.briefings(repo)

    # -- retirements (okl review R2) -------------------------------------------
    def log_retirement(self, node_id: str, kind: str, reason: str,
                       by: str | None = None) -> None:
        """Append why and how a lesson was retired. Append-only, like the exposure log."""
        self._impl.log_retirement(Retirement(at=_now_ms(), node_id=node_id, kind=kind,
                                             reason=reason, by=by))

    def retirements(self, node_id: str) -> list[Retirement]:
        """Every retirement logged for `node_id`, oldest first."""
        return self._impl.retirements(node_id)

    def copy_retirement(self, retirement: Retirement) -> bool:
        """Log a retirement as another store recorded it, time and all (`okl push`), unless it is
        logged here already. True when it was written."""
        if retirement in self.retirements(retirement.node_id):
            return False
        self._impl.log_retirement(retirement)
        return True

    # -- check runs (okl review R3) ---------------------------------------------
    def log_check(self, node_id: str, passed: bool, command: str, outcome: str, *,
                  expect: str | None = None, commit: str | None = None,
                  seconds: float | None = None, covers: str | None = None) -> None:
        """Append one run of a lesson's check. Append-only: each run is a row."""
        self._impl.log_check(CheckRun(at=_now_ms(), node_id=node_id, passed=passed,
                                      command=command, outcome=outcome, expect=expect,
                                      commit=commit, seconds=seconds, covers=covers))

    def coverage_claims(self) -> dict[tuple[str, str], str]:
        """What each lesson's check is claimed to cover, by lesson and command: the latest claim
        made on a passing run of that command. A run that makes no claim changes nothing, so a
        re-run by `okl reverify`, or by an okl from before the claim existed, keeps it."""
        return self._impl.coverage_claims()

    def checks(self, node_id: str) -> list[CheckRun]:
        """Every check run logged for `node_id`, oldest first."""
        return self._impl.checks(node_id)

    # -- review runs (#464) ----------------------------------------------------------
    def log_review(self, session_id: str, repo: str, *, asked: bool, ran: bool, review: str = "",
                   at: int | None = None, files_changed: int | None = None, lessons_listed: int | None = None,
                   tokens: int | None = None, cache_read_tokens: int | None = None,
                   duration_s: int | None = None, failed_launches: int = 0,
                   checks: Iterable[dict[str, Any]] = (), pages_total: int | None = None,
                   pages_read: int | None = None, base: str | None = None, diff: str | None = None,
                   verdicts: dict[str, str] | None = None) -> None:
        """Write the row for one review, (`session_id`, `repo`, `review`), replacing one logged under the
        same key. `at` is when the review began; None is now."""
        self._impl.log_review(ReviewRun(
            at=_now_ms() if at is None else at, session_id=session_id, repo=repo, asked=asked, ran=ran,
            review=review, files_changed=files_changed, lessons_listed=lessons_listed, tokens=tokens,
            cache_read_tokens=cache_read_tokens, duration_s=duration_s, failed_launches=failed_launches,
            checks=tuple(checks), pages_total=pages_total, pages_read=pages_read, base=base, diff=diff,
            verdicts=verdicts))

    def replace_reviews(self, session_id: str, repo: str, runs: Iterable[ReviewRun]) -> None:
        """Make `runs` the session's rows in `repo`, in one transaction: every row it had in the log goes,
        and a log cut off part way leaves the rows as they were. A row an okl from before #129 wrote for
        the session stays in that okl's table, unread while the session has rows here (see `reviews`)."""
        self._impl.replace_reviews(session_id, repo, list(runs))

    def reviews(self, repo: str | None = None) -> list[ReviewRun]:
        """Every logged review run, oldest first. `repo` filters exactly; None means all. A session's row
        from before #129 (review "") comes back only while the session has no row of its own, so its last
        review is never counted twice."""
        return self._impl.reviews(repo)

    # -- semantic vectors (#258) ----------------------------------------------
    def put_embedding(self, node_id: str, model: str, text_hash: str, vector: bytes) -> None:
        """Store one record's vector under `model`, replacing the one it had. `text_hash`
        names the text it was computed from, so a rebuild can skip unchanged records."""
        self._impl.put_embedding(node_id, model, text_hash, vector)

    def embeddings(self, model: str) -> list[tuple[str, str, bytes]]:
        """Every (node id, text hash, vector) stored under `model`, in no particular order."""
        return self._impl.embeddings(model)

    def has_embeddings(self, model: str) -> bool:
        """Whether any record has a vector under `model`, without reading the vectors."""
        return self._impl.has_embeddings(model)

    @property
    def local(self) -> bool:
        """Whether this store is a file on this machine (SQLite), not a database others share."""
        return self.url.startswith("sqlite")

    @property
    def briefings_embed(self) -> bool:
        """Whether a briefing may write the vectors of lessons recorded since an index was built: only
        in a store on this machine that is its own source of truth. One reader of a shared store would
        write them for everyone, and a SQLite copy that `okl push` keeps, served with `okl serve
        --copy`, was written by each hybrid `/check` (#635)."""
        return self.local and not self.is_copy

    def delete_embedding(self, node_id: str, model: str) -> None:
        """Drop one record's vector under `model`; nothing happens when there is none."""
        self._impl.delete_embedding(node_id, model)

    def write_wait(self, seconds: float) -> contextlib.AbstractContextManager[None]:
        """Within it, a write on this thread waits at most `seconds` for a lock another process holds,
        then raises, rather than SQLite's 5 s: a briefing's two refreshes and its log write only when
        they can, inside waits of their own. The connection's wait is back after it. Changes
        nothing on Postgres, where a briefing never refreshes the vectors (Store.briefings_embed)."""
        return self._impl.write_wait(seconds)

    def close(self) -> None:
        """Close the database connection; calling it again does nothing."""
        self._impl.close()


class MissingExtraError(RuntimeError):
    """A store was named that needs an optional extra which is not installed. Its message names
    the extra; the CLI's backstop turns it into exit 2, where a bare RuntimeError ended `okl
    record` with a traceback and exit 1, which reads as "findings" to a hook or a CI job."""


def backend_errors() -> tuple[type[Exception], ...]:
    """What a backend raises when its database cannot be opened or read: sqlite3's errors,
    and psycopg's where that optional extra is installed. Neither is an OSError, so a caller
    that reports an unreadable store rather than failing, as doctor does, needs both
    (CodeRabbit on #380)."""
    import sqlite3
    try:
        import psycopg
    except ImportError:
        return (sqlite3.Error,)
    return (sqlite3.Error, psycopg.Error)


@runtime_checkable
class _Backend(Protocol):
    """What a storage backend must provide.

    A Protocol rather than a base class: the backends are independent implementations
    over different drivers, not variations on shared behaviour, and there is nothing to
    inherit. `runtime_checkable` lets the conformance test assert a backend satisfies
    this without importing a driver it may not have.

    THE SIGNATURES ARE NOT THE CONTRACT. This interface was satisfied in full while the
    Postgres backend ran an unranked substring match against SQLite's BM25 — same method
    names, same types, silently worse retrieval for anyone who promoted their store
    (recorded as "a swappable backend must match on quality, not just interface"). The
    behavioural half of the contract is stated here and enforced by the parity tests:

      search(q, scope, node_types, limit)
        - RANKED, best first. Not insertion order, not arbitrary.
        - Matches title, body, symptom, aliases and fix — every field the design treats
          as matchable — with title weighted highest.
        - OR-permissive across terms: a two-term query returns records matching either.
          (Postgres's websearch_to_tsquery ANDs by default, which silently tightens
          recall relative to SQLite.)
        - `limit` caps the rows returned; `scope` and `node_types` filter exactly.
        - A query with no word in it (empty, or punctuation only) is a substring match
          over title, body, symptom, fix, aliases and triggers, unranked, the query's own
          `%` and `_` literal. SQLite ran an empty full-text query for `!!!` and found
          nothing, while Postgres matched title and body only.
        - SQLite built without FTS5 owes the same: any word, best first, by the same
          field weights. Its fallback matched the whole query as one phrase, unranked.

      every write
        - Whole or not at all, and one that raises leaves no transaction open and the connection
          usable. SQLite's refused write left one, and the next read held it on the store as it
          then was: once another process wrote, this connection read the old rows and its every
          write failed (review on #636).

      upsert_node / upsert_edge
        - Idempotent on the primary key: writing the same id twice replaces, never
          duplicates, and leaves any derived index consistent with the row.
        - A replaced edge carries the later write's `created_at`. Postgres kept the
          first write's, so an edge linked again today read back as today's in a local
          store and as months old in a shared one.

      delete_edge(src, rel, dst)
        - Removes that one edge and says whether there was one; every other edge stays.

      edges(rels)
        - Exactly the edges whose relation is in `rels`, each stored edge once.
        - Returns an edge even when its far end is NOT a node. The seed packs write
          `defect RECURS_IN <repo name>`; a backend that joined edges to nodes would
          drop every one of them silently -- the second half of issue #31.
        - Empty `rels` returns []. (SQLite and Postgres take different paths here:
          `IN ()` against `= ANY('{}')`.)
        - Interprets nothing. What an edge means is decided once, in core, so two
          backends cannot compute two different metrics from the same store.

      log_retirement(r) / retirements(node_id)
        - Append-only, filtered exactly by node id, read back by time (`at`), oldest first,
          not by arrival: a row logged later with an earlier `at` comes first (okl push sends
          a lesson's older retirements after its newest), and rows of an equal `at` keep the
          order they arrived in.

      log_check(run) / checks(node_id)
        - Append-only, oldest first, filtered exactly by node id; `passed` reads back as
          a bool on every backend (SQLite stores 0/1). A rewrite of the lesson's row
          leaves its runs alone.

      log_review(run) / replace_reviews(session, repo, runs) / reviews(repo)
        - One row per (session id, repo, review): logging the same three again REPLACES that row,
          never adds a second, and a session's other reviews are rows of their own (#129).
          replace_reviews swaps all of a session's rows in a repo for the ones given, in one
          transaction. reviews returns every row oldest first (ties by repo, then session id, then
          review, as bytes, the same on both backends), `repo` filtering exactly, with
          `asked` and `ran` as bools, the counts None where they were None, and the checks
          as logged; a row's base, diff and verdicts are None where they were None (#605). The rows
          are review_log's; review_run, the table okl wrote before #129
          (one row per session and repo), is read and never written: its row for a session
          comes back as review "" only while review_log has none for that session and repo.
          Both tables are created when a store opens, so a store from before either gains it.

      put_embedding(id, model, hash, vector) / embeddings(model) / has_embeddings(model) /
      delete_embedding(id, model)
        - One vector per record per model: a re-put replaces it, delete drops it (nothing
          happens when there is none), and embeddings returns every (id, text hash, vector)
          under `model`, byte for byte, and no other model's.
        - has_embeddings(model) is True exactly when embeddings(model) would return a row,
          without reading the vectors. An explicit warm check asks it before it calls the
          model (#594), on every backend, so a backend that answered True for an empty model
          would start the model for nothing, and one that answered False would never warm.

      write_wait(seconds)
        - Inside the block, a write that finds the store locked by another process waits at most
          `seconds` and then raises; the wait the connection had before is back after the block,
          raised or not. Writes inside it otherwise behave as outside. Postgres has no
          store-wide lock to wait for, so there it changes nothing (#636).

      log_briefing(b) / briefings(repo)
        - Append-only: logging the same briefing twice stores two rows.
        - briefings returns every row oldest first, `repo` filtering exactly, with each
          row's node ids in the order they were logged, and its drifted ids (empty for a
          row logged before that column existed).
    """

    def init_schema(self) -> None: ...
    def upsert_node(self, node: Node) -> None: ...
    def upsert_edge(self, edge: Edge) -> None: ...
    def delete_edge(self, src: str, rel: str, dst: str) -> bool: ...
    def get_node(self, node_id: str) -> Node | None: ...
    def search(self, q: str, scope: str | None, node_types: list[str] | None,
               limit: int) -> list[Node]: ...
    def neighbors(self, node_id: str, rels: list[str] | None) -> list[tuple[Edge, Node]]: ...
    def edges(self, rels: list[str]) -> list[Edge]: ...
    def all_nodes(self) -> list[Node]: ...
    def log_briefing(self, briefing: Briefing) -> None: ...
    def briefings(self, repo: str | None) -> list[Briefing]: ...
    def log_retirement(self, retirement: Retirement) -> None: ...
    def retirements(self, node_id: str) -> list[Retirement]: ...
    def log_check(self, run: CheckRun) -> None: ...
    def coverage_claims(self) -> dict[tuple[str, str], str]: ...
    def checks(self, node_id: str) -> list[CheckRun]: ...
    def log_review(self, run: ReviewRun) -> None: ...
    def replace_reviews(self, session_id: str, repo: str, runs: list[ReviewRun]) -> None: ...
    def reviews(self, repo: str | None) -> list[ReviewRun]: ...
    def put_embedding(self, node_id: str, model: str, text_hash: str, vector: bytes) -> None: ...
    def embeddings(self, model: str) -> list[tuple[str, str, bytes]]: ...
    def has_embeddings(self, model: str) -> bool: ...
    def delete_embedding(self, node_id: str, model: str) -> None: ...
    def write_wait(self, seconds: float) -> contextlib.AbstractContextManager[None]: ...
    def close(self) -> None: ...


# The full-text weight of the triggers column against the others (title 8, body, symptom and
# aliases 4, fix 2, tags 1). Provisional at the symptom's weight until the retrieval bench
# (evals/bench/) chooses it on the selection split (#291). The Postgres backend gives the
# column the symptom's 'B' class.
TRIGGERS_WEIGHT = 4.0
# The SQLite full-text index's tokenizer. A store whose index was built with another rebuilds it
# once when opened, and decide stems the line's and the floor's words whenever it is "porter
# unicode61". Porter stemming raised the retrieval bench's recall (REPORT §4ac) and was measured
# on real prompts (§4ad): with the warm model on, it named 17.5% more lessons a prompt, past the
# rule's 15%, so it stays a setting, off.
FTS_TOKENIZE = "unicode61"
# One weight per full-text column, in the index's column order, written here and nowhere else: the
# FTS5 ranking reads it, and so does the ranking an SQLite without FTS5 does in Python. They were two
# literals for a moment, which the lesson review of that change caught. The id is not matched.
_FTS_WEIGHTS = {"id": 0.0, "title": 8.0, "body": 4.0, "symptom": 4.0, "fix": 2.0, "tags": 1.0,
                "aliases": 4.0, "triggers": TRIGGERS_WEIGHT}
_FTS_COLS = "id UNINDEXED, " + ", ".join(c for c in _FTS_WEIGHTS if c != "id")
_TOKENIZE = re.compile(r"""tokenize\s*=\s*(?:'([^']*)'|"([^"]*)"|(\w+)\s*[,)])""", re.I)


def fts_tokenizer(sql: str) -> str | None:
    """The tokenizer a full-text table's definition names: unicode61 when it names none (FTS5's
    default), None when it names one in a form this cannot read. SQLite takes the value
    single-quoted, double-quoted or bare (review on #309)."""
    if not re.search(r"\btokenize\b", sql, re.I):
        return "unicode61"
    m = _TOKENIZE.search(sql)
    return next(g for g in m.groups() if g is not None).strip() if m else None

_NODE_COLS = ["id", "type", "scope", "repo", "title", "body", "status",
              "found_by", "verified_at", "ttl_days", "owner", "files",
              "symptom", "fix", "tags", "verified_by", "applies_to", "verified_commit",
              "aliases", "triggers", "created_at"]


def _row_to_check(r: dict) -> CheckRun:
    """A check_run row as a CheckRun; SQLite stores the flag as 0/1, Postgres as a boolean."""
    return CheckRun(at=r["at"], node_id=r["node_id"], passed=bool(r["passed"]),
                    command=r["command"], outcome=r["outcome"], expect=r["expect"],
                    commit=r["commit_id"], seconds=r.get("seconds"), covers=r.get("covers"))


# The review log's columns, in the order every write names them; `review` joined the key in #129.
_REVIEW_COLUMNS = ("session_id", "repo", "review", "at", "asked", "ran", "files_changed", "lessons_listed",
                   "tokens", "cache_read_tokens", "duration_s", "failed_launches", "checks", "pages_total",
                   "pages_read", "base", "diff", "verdicts")
# The last three joined the table in #605, so a store from before gains them, and the older table has none.
_REVIEW_ADDED = ("base", "diff", "verdicts")
_REVIEW_LIST = ", ".join(_REVIEW_COLUMNS)
_SQLITE_REVIEW_TABLE = """
    session_id TEXT NOT NULL, repo TEXT NOT NULL, review TEXT NOT NULL DEFAULT '', at INTEGER NOT NULL,
    asked INTEGER NOT NULL, ran INTEGER NOT NULL, files_changed INTEGER,
    lessons_listed INTEGER, tokens INTEGER, cache_read_tokens INTEGER, duration_s INTEGER,
    failed_launches INTEGER NOT NULL DEFAULT 0, checks TEXT NOT NULL, pages_total INTEGER, pages_read INTEGER,
    base TEXT, diff TEXT, verdicts TEXT,
    PRIMARY KEY (session_id, repo, review)"""


# Both review tables read as one (#129). review_run is what okl wrote before: one row per session and repo,
# so a session that asked for many reviews kept only its last. It is left as it was and never written, so
# an older okl sharing the store keeps writing it: changing its key in place broke that okl's write on
# Postgres, whose upsert names the old key (the lesson review on #562, r_migrations_immutable). Its row
# for a session is read as review "" only while review_log holds none for that session and repo.
_OLD_REVIEW_LIST = ", ".join("'' AS review" if c == "review" else f"NULL AS {c}" if c in _REVIEW_ADDED else c
                             for c in _REVIEW_COLUMNS)
_REVIEWS_SQL = (f"SELECT {_REVIEW_LIST} FROM (SELECT {_REVIEW_LIST} FROM review_log UNION ALL "  # noqa: S608 - fixed names
                f"SELECT {_OLD_REVIEW_LIST} FROM review_run o WHERE NOT EXISTS (SELECT 1 FROM review_log l "
                "WHERE l.session_id = o.session_id AND l.repo = o.repo)) AS r")


def _review_values(run: ReviewRun, flag: Callable[[bool], Any]) -> tuple[Any, ...]:
    """A ReviewRun as the values of `_REVIEW_COLUMNS`; `flag` stores a boolean as its backend does."""
    return (run.session_id, run.repo, run.review, run.at, flag(run.asked), flag(run.ran), run.files_changed,
            run.lessons_listed, run.tokens, run.cache_read_tokens, run.duration_s, run.failed_launches,
            json.dumps(list(run.checks)), run.pages_total, run.pages_read, run.base, run.diff,
            None if run.verdicts is None else json.dumps(run.verdicts, sort_keys=True))


def _row_to_review(r: dict) -> ReviewRun:
    """A review row as a ReviewRun; SQLite stores the flags as 0/1, Postgres as booleans."""
    return ReviewRun(at=r["at"], session_id=r["session_id"], repo=r["repo"], asked=bool(r["asked"]),
                     ran=bool(r["ran"]), review=r.get("review") or "", files_changed=r["files_changed"],
                     lessons_listed=r["lessons_listed"], tokens=r["tokens"],
                     cache_read_tokens=r["cache_read_tokens"], duration_s=r["duration_s"],
                     failed_launches=r["failed_launches"] or 0, checks=tuple(json.loads(r["checks"] or "[]")),
                     pages_total=r.get("pages_total"), pages_read=r.get("pages_read"), base=r.get("base"),
                     diff=r.get("diff"), verdicts=json.loads(r["verdicts"]) if r.get("verdicts") else None)


def _row_to_briefing(r: dict) -> Briefing:
    """One exposure-log row as a Briefing; a row from before the drift column reads as none."""
    raw = r.get("drifted_ids")
    return Briefing(at=r["at"], repo=r["repo"], node_ids=tuple(json.loads(r["node_ids"])),
                    drifted_ids=tuple(json.loads(raw)) if raw else ())


def _row_to_node(row: dict[str, Any]) -> Node:
    """Build a Node from a database row, ignoring columns it does not declare.

    Tolerating extra columns is what lets an older client read a database written by
    a newer one instead of crashing on an unknown field.
    """
    return Node(**{k: row[k] for k in _NODE_COLS if k in row})


def _close_when_collected(owner: object, conn: Any) -> weakref.finalize:
    """Close `conn` when `owner` is garbage-collected, unless something closed it first.

    The CLI opens a store for each command and never closes it, which was harmless until
    Python 3.13 began warning about every connection that is never closed ("unclosed
    database"); the strict pytest config turns those warnings into failures. Python's
    docs recommend `weakref.finalize` over `__del__` for this. Calling the returned
    finalizer closes the connection now, and a second call does nothing.
    """
    return weakref.finalize(owner, conn.close)


# ---------------------------------------------------------------------------
# SQLite backend (default) — FTS5 full-text search
# ---------------------------------------------------------------------------
# The fields that say what a record is about, with the weight of a word found there: every full-text
# column but the id and the tags. A match in these sorts ahead of a tag-only one. A search with no
# index to ask reads these and, for a query's words, the tags after them.
_MATCHED = tuple((name, weight) for name, weight in _FTS_WEIGHTS.items() if name not in ("id", "tags"))


def _words(q: str) -> list[str]:
    """The words of a query: its runs of letters and digits. None for `!!!` or an empty one."""
    return [t for t in "".join(ch if ch.isalnum() else " " for ch in q).split() if t]


def _like(text: str) -> str:
    """A LIKE pattern that finds `text` anywhere, with its own `%`, `_` and backslash escaped by a
    backslash, the ESCAPE character each query names: unescaped, a search for `%` matched every row."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _weighted_hits(node: Node, words: list[str]) -> float:
    """How well `node` matches `words` with no full-text index to ask: each word counts once per
    field it appears in, by that field's weight, whatever its case."""
    return sum(weight for name, weight in _MATCHED for w in words
               if w.lower() in (getattr(node, name) or "").lower())


class _SQLiteBackend(_Backend):
    def __init__(self, path: str) -> None:
        import sqlite3
        import threading
        self._sqlite3 = sqlite3
        # check_same_thread=False so the FastAPI threadpool can share the conn;
        # a lock serializes access since sqlite3 connections aren't thread-safe.
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self._closer = _close_when_collected(self, self.conn)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()  # reentrant: neighbors() calls get_node()
        # :memory: and some filesystems do not support WAL; the store works without it.
        with contextlib.suppress(sqlite3.OperationalError):
            self.conn.execute("PRAGMA journal_mode=WAL")
        self._has_fts = True

    def init_schema(self) -> None:
        c = self.conn
        c.execute("""CREATE TABLE IF NOT EXISTS node(
            id TEXT PRIMARY KEY, type TEXT NOT NULL, scope TEXT NOT NULL, repo TEXT,
            title TEXT NOT NULL, body TEXT, status TEXT, found_by TEXT,
            verified_at INTEGER, ttl_days INTEGER, owner TEXT,
            files TEXT, symptom TEXT, fix TEXT, tags TEXT, verified_by TEXT,
            applies_to TEXT, verified_commit TEXT, aliases TEXT, triggers TEXT,
            created_at INTEGER NOT NULL)""")
        # Idempotent migration: add columns introduced after v0.1 to pre-existing DBs.
        existing = {r[1] for r in c.execute("PRAGMA table_info(node)").fetchall()}
        for col in ("files", "symptom", "fix", "tags", "verified_by", "applies_to",
                    "verified_commit", "aliases", "triggers"):
            if col not in existing:
                c.execute(f"ALTER TABLE node ADD COLUMN {col} TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS edge(
            src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL, created_at INTEGER NOT NULL,
            PRIMARY KEY (src, rel, dst))""")
        # The exposure log. A store opened by an older okl simply gains the table.
        c.execute("""CREATE TABLE IF NOT EXISTS briefing(
            at INTEGER NOT NULL, repo TEXT NOT NULL, node_ids TEXT NOT NULL)""")
        # The drift verdict per briefed lesson (#252); a store from before it gains the column.
        if "drifted_ids" not in {r[1] for r in c.execute("PRAGMA table_info(briefing)").fetchall()}:
            c.execute("ALTER TABLE briefing ADD COLUMN drifted_ids TEXT")
        # Why and how lessons were retired (R2); its own table, so no row rewrite by an
        # older okl can lose it. A store opened by an older okl simply gains the table.
        c.execute("""CREATE TABLE IF NOT EXISTS retirement(
            at INTEGER NOT NULL, node_id TEXT NOT NULL, kind TEXT NOT NULL,
            reason TEXT NOT NULL, by_id TEXT)""")
        # Every run of a lesson's check, pass or fail (R3). Its own table for the same reason.
        c.execute("""CREATE TABLE IF NOT EXISTS check_run(
            at INTEGER NOT NULL, node_id TEXT NOT NULL, passed INTEGER NOT NULL,
            command TEXT NOT NULL, outcome TEXT NOT NULL, expect TEXT, commit_id TEXT,
            seconds REAL)""")
        # How long each run took (#467); a store from before it gains the column, its rows untimed.
        self._add_column("check_run", "seconds", "REAL")
        # What the check is claimed to cover (#524); a store from before it gains the column, its
        # rows claiming nothing.
        self._add_column("check_run", "covers", "TEXT")
        # reverify can run a check hundreds of times; reads are always one lesson's runs.
        c.execute("CREATE INDEX IF NOT EXISTS check_run_node ON check_run(node_id, at)")
        # What each session's review after writing did (#464), as okl wrote it before #129: one row per
        # session and repo. Read, never written: an older okl sharing the store still writes it.
        c.execute("""CREATE TABLE IF NOT EXISTS review_run(
            session_id TEXT NOT NULL, repo TEXT NOT NULL, at INTEGER NOT NULL,
            asked INTEGER NOT NULL, ran INTEGER NOT NULL, files_changed INTEGER,
            lessons_listed INTEGER, tokens INTEGER, cache_read_tokens INTEGER, duration_s INTEGER,
            failed_launches INTEGER NOT NULL DEFAULT 0,
            checks TEXT NOT NULL, PRIMARY KEY (session_id, repo))""")
        # How many pages the review had and how many came back (#481); a store from before gains them.
        for column in ("pages_total", "pages_read"):
            self._add_column("review_run", column, "INTEGER")
        # One row per review, keyed by its session, repo and which review it was (#129); a session's rows
        # are replaced when it is logged again. A store from before it gains the table.
        c.execute(f"CREATE TABLE IF NOT EXISTS review_log({_SQLITE_REVIEW_TABLE})")
        # Which change each review read and what it found (#605); a store from before gains them, unset.
        for column in _REVIEW_ADDED:
            self._add_column("review_log", column, "TEXT")
        # One vector per record per embedding model (#258); derived from the node table
        # by `okl embed`, so a store from before it simply gains the empty table.
        c.execute("""CREATE TABLE IF NOT EXISTS embedding(
            node_id TEXT NOT NULL, model TEXT NOT NULL, text_hash TEXT NOT NULL,
            vector BLOB NOT NULL, PRIMARY KEY (node_id, model))""")
        try:
            # symptom and fix are indexed, not just title and body. `symptom` is the
            # field every command and doc calls "what a reader matches against" — the
            # observable that tells you the record applies — and it was the one field
            # search could not see. A record following the guidance (short title, the
            # distinguishing words in symptom/fix) was unretrievable unless those words
            # happened to repeat in the title. Found by seeding a record from a spec and
            # watching `check` return nothing for a task quoting its symptom verbatim.
            c.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS node_fts USING fts5({_FTS_COLS}, "
                      f"tokenize='{FTS_TOKENIZE}')")
            # FTS5 cannot ALTER in new columns or a new tokenizer, so a store built before
            # either rebuilds its index once. The node table is the source of truth; the index
            # is derived. In one write transaction, checked again once it is held: a hook
            # reading between the DROP and the CREATE would find no index, and a second
            # process opening the store at the same moment would rebuild it twice.
            if self._fts_stale():
                c.execute("BEGIN IMMEDIATE")
                if self._fts_stale():
                    c.execute("DROP TABLE node_fts")
                    c.execute(f"CREATE VIRTUAL TABLE node_fts USING fts5({_FTS_COLS}, tokenize='{FTS_TOKENIZE}')")
                    c.execute("""INSERT INTO node_fts(id, title, body, symptom, fix, tags, aliases, triggers)
                                 SELECT id, coalesce(title,''), coalesce(body,''),
                                        coalesce(symptom,''), coalesce(fix,''),
                                        replace(coalesce(tags,''), ',', ' '),
                                        coalesce(aliases,''), coalesce(triggers,'') FROM node""")
        except self._sqlite3.OperationalError as e:
            # A rebuild that fails after its DROP is undone, not committed: the next open would
            # create an empty index that looks current, and search would miss every lesson
            # (review on #309).
            if c.in_transaction:
                c.rollback()
            # Only a SQLite without FTS5 falls back to LIKE. A rebuild that failed (a writer
            # holding the lock past the timeout, a tokenizer SQLite lacks) raises instead: the
            # fallback ranks without bm25, and while it is on, writes skip the index (review on #309).
            if "no such module: fts5" not in str(e):
                raise
            self._has_fts = False
        c.commit()

    def _add_column(self, table: str, column: str, kind: str) -> None:
        """Give a table from before `column` existed that column (lesson n_967ef9825472). Two
        processes opening an old store at once can both find it missing, and the second ALTER
        then finds it there: that is the column it wanted, not an error."""
        if column in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}:
            return
        try:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        except self._sqlite3.OperationalError as e:
            if "duplicate column" not in str(e):
                raise

    def _fts_stale(self) -> bool:
        """Whether the full-text index lacks a column or was built with another tokenizer than
        FTS_TOKENIZE (one built before the setting existed has none, so unicode61). A tokenizer
        this cannot read counts as another, so the index is rebuilt rather than trusted."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(node_fts)").fetchall()}
        row = self.conn.execute("SELECT sql FROM sqlite_master WHERE name='node_fts'").fetchone()
        return (not {"symptom", "tags", "aliases", "triggers"} <= cols
                or fts_tokenizer(row[0] if row else "") != FTS_TOKENIZE)

    @contextlib.contextmanager
    def _write(self) -> Iterator[None]:
        """Every write runs in this: committed whole, or rolled back and raised. A write another
        process's lock refused left its transaction open, and the next read held it on the store as
        it then was: once that process wrote, this connection read the old rows and its every write
        failed, until okl-mcp or the service was restarted. The briefing log's refusal is swallowed
        (core.record_briefing), so nothing said so. Where SQLite has no WAL (__init__), that read's
        lock failed the other process's commit instead (review on #636)."""
        with self._lock:
            try:
                yield
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise

    def upsert_node(self, node: Node) -> None:
        with self._write():
            vals = asdict(node)
            cols = ",".join(_NODE_COLS)
            ph = ",".join("?" for _ in _NODE_COLS)
            self.conn.execute(
                f"INSERT OR REPLACE INTO node({cols}) VALUES({ph})",
                [vals[k] for k in _NODE_COLS],
            )
            if self._has_fts:
                self.conn.execute("DELETE FROM node_fts WHERE id=?", (node.id,))
                self.conn.execute(
                    "INSERT INTO node_fts(id,title,body,symptom,fix,tags,aliases,triggers) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (node.id, node.title or "", node.body or "",
                     node.symptom or "", node.fix or "",
                     # comma-separated -> space-separated so FTS tokenises each tag
                     (node.tags or "").replace(",", " "), node.aliases or "", node.triggers or ""))

    def upsert_edge(self, edge: Edge) -> None:
        with self._write():
            self.conn.execute("INSERT OR REPLACE INTO edge(src,rel,dst,created_at) VALUES(?,?,?,?)",
                              (edge.src, edge.rel, edge.dst, edge.created_at))

    def delete_edge(self, src: str, rel: str, dst: str) -> bool:
        with self._write():
            return self.conn.execute("DELETE FROM edge WHERE src=? AND rel=? AND dst=?",
                                     (src, rel, dst)).rowcount > 0

    def get_node(self, node_id: str) -> Node | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM node WHERE id=?", (node_id,)).fetchone()
            return _row_to_node(dict(r)) if r else None

    def _filters(self, scope: str | None, node_types: list[str] | None) -> tuple[str, list[Any]]:
        """The exact filters as SQL on the node table `n`, with their parameters."""
        sql, params = "", []
        if scope:
            sql += " AND n.scope=?"
            params.append(scope)
        if node_types:
            sql += f" AND n.type IN ({','.join('?' for _ in node_types)})"
            params += list(node_types)
        return sql, params

    def _search_unindexed(self, q: str, words: list[str], scope: str | None,
                          node_types: list[str] | None, limit: int) -> list[Node]:
        """Search with no full-text index. A query with no word in it is one substring, unranked.
        Words, on an SQLite built without FTS5, match singly and are ranked here: the rows holding
        any of them are read and sorted by `_weighted_hits`, ties in id order, since LIKE has no
        relevance to order by. A word found only in a record's tags finds it too, after every record
        that says the word (a tag adds no weight), as the index does it: read from `_MATCHED` alone, a lesson tagged
        `messaging` was found by that word with FTS5 and on Postgres and not here (found by the
        review sweep after #503). A query with no word in it stays out of the tags."""
        needles = words or [q]
        names = [name for name, _ in _MATCHED] + (["tags"] if words else [])
        field_sql = " OR ".join(f"n.{name} LIKE ? ESCAPE '\\'" for name in names)
        where = " OR ".join(f"({field_sql})" for _ in needles)
        params: list[Any] = [_like(w) for w in needles for _ in names]
        more, more_params = self._filters(scope, node_types)
        # Only the fixed column names and "?" marks are interpolated; every value is bound.
        sql = f"SELECT n.* FROM node n WHERE ({where}){more}"  # noqa: S608
        if not words:
            rows = self.conn.execute(sql + " LIMIT ?", [*params, *more_params, limit]).fetchall()
            return [_row_to_node(dict(r)) for r in rows]
        found = [_row_to_node(dict(r)) for r in self.conn.execute(sql, [*params, *more_params]).fetchall()]
        found.sort(key=lambda n: (-_weighted_hits(n, words), n.id))
        return found[:limit]

    def search(self, q: str, scope: str | None, node_types: list[str] | None,
               limit: int) -> list[Node]:
        words = _words(q)
        with self._lock:
            if not (self._has_fts and words):
                return self._search_unindexed(q, words, scope, node_types, limit)
            sql = ("SELECT n.* FROM node_fts f JOIN node n ON n.id=f.id "
                   "WHERE node_fts MATCH ?")
            params: list[Any] = [_fts_query(q)]
            more, more_params = self._filters(scope, node_types)
            sql += more
            params += more_params
            # Order by FTS5 relevance so the most task-relevant nodes come first, not insertion order.
            # Explicit column weights rather than bare `rank`, which weights every
            # column equally: a term in the title should still beat the same term
            # buried in a fix. One weight per FTS column, id first. The ratios track
            # the Postgres tsvector weights so the two backends rank alike. They multiply
            # each column's BM25 term score, which saturates in term frequency, so the
            # effective per-hit ratios are nearer 1.9 : 1.7 : 1.7 : 1.4 : 1.0 than
            # 8 : 4 : 4 : 2 : 1 (independent verification, 2026-10-22): the order is
            # what the weights buy, not the magnitudes. aliases ranks with symptom (#258);
            # triggers carry TRIGGERS_WEIGHT, measured on the retrieval bench (#291).
            #
            # Content matches ALWAYS sort ahead of tag-only matches; bm25 orders within
            # each tier. The weights alone could not guarantee that: FTS5 normalises by
            # the length of the whole row, so a record whose TITLE was about the subject
            # but whose body ran past ~1,500 characters fell below five unrelated records
            # that merely carried the tag (#1 -> #6). The tag column is tiny and scores
            # high; no weight ratio survives an arbitrarily long body. Measured on the
            # real store, tiering keeps every gain tag indexing bought, because the
            # records tags lifted already matched on content — the tag was reordering
            # within that tier, which is all it is now allowed to do.
            # The interpolated values are this module's own weights and column names, never input.
            sql += (" ORDER BY (f.id NOT IN (SELECT id FROM node_fts WHERE node_fts MATCH ?)),"  # noqa: S608
                    f" bm25(node_fts, {', '.join(str(w) for w in _FTS_WEIGHTS.values())})")
            params.append("{" + " ".join(name for name, _ in _MATCHED) + "} : (" + params[0] + ")")
            sql += " LIMIT ?"
            params.append(limit)
            rows = self.conn.execute(sql, params).fetchall()
            return [_row_to_node(dict(r)) for r in rows]

    def neighbors(self, node_id: str, rels: list[str] | None) -> list[tuple[Edge, Node]]:
        with self._lock:
            sql = ("SELECT e.src,e.rel,e.dst,e.created_at FROM edge e "
                   "WHERE e.src=? OR e.dst=?")
            params: list[Any] = [node_id, node_id]
            if rels:
                marks = ",".join("?" for _ in rels)
                sql += f" AND e.rel IN ({marks})"
                params += list(rels)
            out = []
            for r in self.conn.execute(sql, params).fetchall():
                e = Edge(src=r["src"], rel=r["rel"], dst=r["dst"], created_at=r["created_at"])
                other = e.dst if e.src == node_id else e.src
                n = self.get_node(other)
                if n:
                    out.append((e, n))
            return out

    def edges(self, rels: list[str]) -> list[Edge]:
        with self._lock:
            # Only "?" placeholders are interpolated; every relation is bound as a parameter.
            marks = ",".join("?" for _ in rels)
            rows = self.conn.execute(
                f"SELECT src, rel, dst, created_at FROM edge WHERE rel IN ({marks})",  # noqa: S608
                rels).fetchall()
            return [Edge(src=r["src"], rel=r["rel"], dst=r["dst"], created_at=r["created_at"])
                    for r in rows]

    def all_nodes(self) -> list[Node]:
        with self._lock:
            return [_row_to_node(dict(r)) for r in self.conn.execute("SELECT * FROM node").fetchall()]

    def log_briefing(self, briefing: Briefing) -> None:
        with self._write():
            self.conn.execute(
                "INSERT INTO briefing(at, repo, node_ids, drifted_ids) VALUES(?,?,?,?)",
                (briefing.at, briefing.repo, json.dumps(list(briefing.node_ids)),
                 json.dumps(list(briefing.drifted_ids))))

    def put_embedding(self, node_id: str, model: str, text_hash: str, vector: bytes) -> None:
        with self._write():
            self.conn.execute("INSERT OR REPLACE INTO embedding(node_id, model, text_hash, vector) "
                              "VALUES(?,?,?,?)", (node_id, model, text_hash, vector))

    def embeddings(self, model: str) -> list[tuple[str, str, bytes]]:
        with self._lock:
            rows = self.conn.execute("SELECT node_id, text_hash, vector FROM embedding WHERE model=?",
                                     (model,)).fetchall()
            return [(r[0], r[1], bytes(r[2])) for r in rows]

    def has_embeddings(self, model: str) -> bool:
        with self._lock:
            return self.conn.execute("SELECT 1 FROM embedding WHERE model=? LIMIT 1", (model,)).fetchone() is not None

    def delete_embedding(self, node_id: str, model: str) -> None:
        with self._write():
            self.conn.execute("DELETE FROM embedding WHERE node_id=? AND model=?", (node_id, model))

    @contextlib.contextmanager
    def write_wait(self, seconds: float) -> Iterator[None]:
        # The thread holds the lock throughout, so no other thread's write runs under this wait.
        with self._lock:
            before = self.conn.execute("PRAGMA busy_timeout").fetchone()[0]
            self.conn.execute(f"PRAGMA busy_timeout = {max(0, int(seconds * 1000))}")
            try:
                yield
            finally:
                self.conn.execute(f"PRAGMA busy_timeout = {int(before)}")

    def briefings(self, repo: str | None) -> list[Briefing]:
        with self._lock:
            # rowid breaks ties between briefings logged in the same millisecond.
            sql = "SELECT at, repo, node_ids, drifted_ids FROM briefing"
            rows = (self.conn.execute(sql + " WHERE repo=? ORDER BY at, rowid", (repo,))
                    if repo is not None else self.conn.execute(sql + " ORDER BY at, rowid"))
            return [_row_to_briefing(dict(r)) for r in rows.fetchall()]

    def log_retirement(self, retirement: Retirement) -> None:
        with self._write():
            self.conn.execute(
                "INSERT INTO retirement(at, node_id, kind, reason, by_id) VALUES(?,?,?,?,?)",
                (retirement.at, retirement.node_id, retirement.kind, retirement.reason,
                 retirement.by))

    def retirements(self, node_id: str) -> list[Retirement]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT at, node_id, kind, reason, by_id FROM retirement WHERE node_id=? "
                "ORDER BY at, rowid", (node_id,)).fetchall()
            return [Retirement(at=r["at"], node_id=r["node_id"], kind=r["kind"],
                               reason=r["reason"], by=r["by_id"]) for r in rows]

    def log_check(self, run: CheckRun) -> None:
        with self._write():
            self.conn.execute(
                "INSERT INTO check_run(at, node_id, passed, command, outcome, expect, commit_id, "
                "seconds, covers) VALUES(?,?,?,?,?,?,?,?,?)",
                (run.at, run.node_id, int(run.passed), run.command, run.outcome, run.expect,
                 run.commit, run.seconds, run.covers))

    def coverage_claims(self) -> dict[tuple[str, str], str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT node_id, command, covers FROM check_run WHERE covers IS NOT NULL AND passed "
                "ORDER BY at, rowid").fetchall()
            return {(r["node_id"], r["command"]): r["covers"] for r in rows}

    def checks(self, node_id: str) -> list[CheckRun]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT at, node_id, passed, command, outcome, expect, commit_id, seconds, covers "
                "FROM check_run WHERE node_id=? ORDER BY at, rowid", (node_id,)).fetchall()
            return [_row_to_check(dict(r)) for r in rows]

    _REVIEW_INSERT = (f"INSERT OR REPLACE INTO review_log({_REVIEW_LIST}) "
                      f"VALUES({','.join('?' * len(_REVIEW_COLUMNS))})")

    def log_review(self, run: ReviewRun) -> None:
        with self._write():
            self.conn.execute(self._REVIEW_INSERT, _review_values(run, int))

    def replace_reviews(self, session_id: str, repo: str, runs: list[ReviewRun]) -> None:
        with self._write():     # a log cut off part way (the Stop hook's deadline) leaves the old rows
            self.conn.execute("DELETE FROM review_log WHERE session_id=? AND repo=?", (session_id, repo))
            for run in runs:
                self.conn.execute(self._REVIEW_INSERT, _review_values(run, int))

    def reviews(self, repo: str | None) -> list[ReviewRun]:
        with self._lock:
            sql = _REVIEWS_SQL
            # Ties break on the key, which both backends hold: a replaced row gets a new rowid on SQLite
            # and keeps its id on Postgres, so neither says which came first.
            order = " ORDER BY at, repo, session_id, review"
            rows = (self.conn.execute(sql + " WHERE repo=?" + order, (repo,))
                    if repo is not None else self.conn.execute(sql + order))
            return [_row_to_review(dict(r)) for r in rows.fetchall()]

    def close(self) -> None:
        self._closer()


def _fts_query(q: str) -> str:
    """Turn free text into a safe FTS5 OR-query of quoted terms."""
    return " OR ".join(f'"{t}"' for t in _words(q)) or '""'


# ---------------------------------------------------------------------------
# Postgres backend — same schema; ranked full-text search mirroring the FTS5 path
# ---------------------------------------------------------------------------

# Weighted tsvector: title (A) outranks body and symptom (B), which outrank fix (C).
# symptom is indexed because it is the field the whole design calls "what a reader matches
# against"; leaving it out made a record whose distinguishing words lived there
# unretrievable. The GIN index in init_schema uses the EXACT same expression — Postgres
# only uses an expression index when the query matches it character for character.
_PG_TSV = ("setweight(to_tsvector('english', coalesce(title,'')), 'A') || "
           "setweight(to_tsvector('english', coalesce(body,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(symptom,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(aliases,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(triggers,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(fix,'')), 'C') || "
           "setweight(to_tsvector('english', replace(coalesce(tags,''), ',', ' ')), 'D')")
# The same vector minus tags: what a record says, as opposed to how it is labelled. Used
# to sort content matches ahead of tag-only matches (see search()).
_PG_TSV_CONTENT = ("setweight(to_tsvector('english', coalesce(title,'')), 'A') || "
           "setweight(to_tsvector('english', coalesce(body,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(symptom,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(aliases,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(triggers,'')), 'B') || "
           "setweight(to_tsvector('english', coalesce(fix,'')), 'C')")


def _pg_ts_query(q: str) -> str:
    """Free text -> an OR websearch query, mirroring _fts_query's permissive-OR semantics
    (websearch_to_tsquery ANDs terms by default, which would silently tighten recall vs
    the SQLite backend)."""
    return " OR ".join(_words(q))


class _PostgresBackend(_Backend):
    def __init__(self, url: str) -> None:
        try:
            import psycopg
        except ImportError as e:  # pragma: no cover - only when pg selected
            raise MissingExtraError(
                "the store is a Postgres database, which needs psycopg: install "
                "'observed-knowledge-ledger[postgres]'"
            ) from e
        self.psycopg = psycopg
        self.conn = psycopg.connect(url, autocommit=True)
        self._closer = _close_when_collected(self, self.conn)

    def init_schema(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS node(
                id TEXT PRIMARY KEY, type TEXT NOT NULL, scope TEXT NOT NULL, repo TEXT,
                title TEXT NOT NULL, body TEXT, status TEXT, found_by TEXT,
                verified_at BIGINT, ttl_days INTEGER, owner TEXT,
                files TEXT, symptom TEXT, fix TEXT, tags TEXT, verified_by TEXT,
                applies_to TEXT, verified_commit TEXT, aliases TEXT, triggers TEXT,
                created_at BIGINT NOT NULL)""")
            # Idempotent migration for pre-existing tables.
            for col in ("files", "symptom", "fix", "tags", "verified_by", "applies_to",
                    "verified_commit", "aliases", "triggers"):
                cur.execute(f"ALTER TABLE node ADD COLUMN IF NOT EXISTS {col} TEXT")
            cur.execute("""CREATE TABLE IF NOT EXISTS edge(
                src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL, created_at BIGINT NOT NULL,
                PRIMARY KEY (src, rel, dst))""")
            # The exposure log; id orders briefings logged in the same millisecond.
            cur.execute("""CREATE TABLE IF NOT EXISTS briefing(
                id BIGSERIAL PRIMARY KEY, at BIGINT NOT NULL, repo TEXT NOT NULL,
                node_ids TEXT NOT NULL)""")
            cur.execute("ALTER TABLE briefing ADD COLUMN IF NOT EXISTS drifted_ids TEXT")
            cur.execute("""CREATE TABLE IF NOT EXISTS retirement(
                id BIGSERIAL PRIMARY KEY, at BIGINT NOT NULL, node_id TEXT NOT NULL,
                kind TEXT NOT NULL, reason TEXT NOT NULL, by_id TEXT)""")
            cur.execute("""CREATE TABLE IF NOT EXISTS check_run(
                id BIGSERIAL PRIMARY KEY, at BIGINT NOT NULL, node_id TEXT NOT NULL,
                passed BOOLEAN NOT NULL, command TEXT NOT NULL, outcome TEXT NOT NULL,
                expect TEXT, commit_id TEXT, seconds DOUBLE PRECISION)""")
            # How long each run took (#467); a store from before it gains the column.
            cur.execute("ALTER TABLE check_run ADD COLUMN IF NOT EXISTS seconds DOUBLE PRECISION")
            # What the check is claimed to cover (#524); a store from before it gains the column.
            cur.execute("ALTER TABLE check_run ADD COLUMN IF NOT EXISTS covers TEXT")
            cur.execute("CREATE INDEX IF NOT EXISTS check_run_node ON check_run(node_id, at)")
            # The review log as okl wrote it before #129 (#464): one row per session and repo. Read, never
            # written: an older okl sharing the store still writes it.
            cur.execute("""CREATE TABLE IF NOT EXISTS review_run(
                session_id TEXT NOT NULL, repo TEXT NOT NULL, at BIGINT NOT NULL,
                asked BOOLEAN NOT NULL, ran BOOLEAN NOT NULL, files_changed BIGINT,
                lessons_listed BIGINT, tokens BIGINT, cache_read_tokens BIGINT, duration_s BIGINT,
                failed_launches BIGINT NOT NULL DEFAULT 0, checks TEXT NOT NULL,
                PRIMARY KEY (session_id, repo))""")
            # How many pages the review had and how many came back (#481); a store from before gains them.
            for column in ("pages_total", "pages_read"):
                cur.execute(f"ALTER TABLE review_run ADD COLUMN IF NOT EXISTS {column} BIGINT")
            # One row per review, keyed by its session, repo and which review it was (#129).
            cur.execute("""CREATE TABLE IF NOT EXISTS review_log(
                session_id TEXT NOT NULL, repo TEXT NOT NULL, review TEXT NOT NULL DEFAULT '', at BIGINT NOT NULL,
                asked BOOLEAN NOT NULL, ran BOOLEAN NOT NULL, files_changed BIGINT,
                lessons_listed BIGINT, tokens BIGINT, cache_read_tokens BIGINT, duration_s BIGINT,
                failed_launches BIGINT NOT NULL DEFAULT 0, checks TEXT NOT NULL, pages_total BIGINT,
                pages_read BIGINT, base TEXT, diff TEXT, verdicts TEXT, PRIMARY KEY (session_id, repo, review))""")
            # Which change each review read and what it found (#605); a store from before gains them, unset.
            for column in _REVIEW_ADDED:
                cur.execute(f"ALTER TABLE review_log ADD COLUMN IF NOT EXISTS {column} TEXT")
            cur.execute("""CREATE TABLE IF NOT EXISTS embedding(
                node_id TEXT NOT NULL, model TEXT NOT NULL, text_hash TEXT NOT NULL,
                vector BYTEA NOT NULL, PRIMARY KEY (node_id, model))""")
            # IF NOT EXISTS is keyed on the NAME, not the expression, so a store created
            # before symptom/fix joined the tsvector would keep an index Postgres can no
            # longer use for the new query — silently degrading every search to a
            # sequential scan. Drop it when its definition no longer matches.
            cur.execute("SELECT indexdef FROM pg_indexes WHERE indexname='node_tsv_idx'")
            row = cur.fetchone()
            # Checks every field the tsvector now covers, not just the one that prompted the
            # migration. A condition naming a single column goes stale the next time the
            # vector grows, and the failure is silent: the index still exists, Postgres just
            # stops using it and every search becomes a sequential scan.
            if row and not all(col in row[0] for col in ("symptom", "fix", "tags", "aliases", "triggers")):
                cur.execute("DROP INDEX node_tsv_idx")
            cur.execute(f"CREATE INDEX IF NOT EXISTS node_tsv_idx ON node USING GIN (({_PG_TSV}))")

    def upsert_node(self, node: Node) -> None:
        vals = asdict(node)
        cols = ",".join(_NODE_COLS)
        ph = ",".join(f"%({k})s" for k in _NODE_COLS)
        upd = ",".join(f"{k}=EXCLUDED.{k}" for k in _NODE_COLS if k != "id")
        with self.conn.cursor() as cur:
            cur.execute(f"INSERT INTO node({cols}) VALUES({ph}) "
                        f"ON CONFLICT(id) DO UPDATE SET {upd}", vals)

    def upsert_edge(self, edge: Edge) -> None:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO edge(src,rel,dst,created_at) VALUES(%s,%s,%s,%s) "
                        "ON CONFLICT(src,rel,dst) DO UPDATE SET created_at=EXCLUDED.created_at",
                        (edge.src, edge.rel, edge.dst, edge.created_at))

    def delete_edge(self, src: str, rel: str, dst: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM edge WHERE src=%s AND rel=%s AND dst=%s", (src, rel, dst))
            return bool(cur.rowcount > 0)

    def _fetch(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            # description is None only for statements that return no rows; _fetch runs SELECTs.
            cols = [d.name for d in cur.description or ()]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def get_node(self, node_id: str) -> Node | None:
        rows = self._fetch("SELECT * FROM node WHERE id=%s", (node_id,))
        return _row_to_node(rows[0]) if rows else None

    def search(self, q: str, scope: str | None, node_types: list[str] | None,
               limit: int) -> list[Node]:
        # Ranked full-text when the query has a word in it (parity with the SQLite FTS5/BM25 path);
        # a substring match over the same fields as SQLite's only when it has none. Without ranking, the shared
        # service would silently degrade retrieval below the local-file baseline.
        tsq = _pg_ts_query(q)
        params: list[Any] = []
        if tsq:
            # _PG_TSV is a module constant, not input; every caller-supplied value in
            # this query is bound as a %s parameter below.
            sql = (f"SELECT * FROM node WHERE ({_PG_TSV}) "  # noqa: S608
                   "@@ websearch_to_tsquery('english', %s)")
            params.append(tsq)
        else:
            fields = " OR ".join(f"{name} ILIKE %s ESCAPE '\\'" for name, _ in _MATCHED)
            sql = f"SELECT * FROM node WHERE ({fields})"  # noqa: S608 - fixed column names only
            params += [_like(q)] * len(_MATCHED)
        if scope:
            sql += " AND scope=%s"; params.append(scope)
        if node_types:
            sql += " AND type = ANY(%s)"; params.append(list(node_types))
        if tsq:
            # Same tiering as the FTS5 path, for parity of the GUARANTEE rather than of an
            # accident: ts_rank's default normalisation ignores document length, so Postgres
            # does not exhibit the inversion today, but a normalisation flag would bring it
            # back and the two backends must agree on what "tags never outrank content" means.
            sql += (f" ORDER BY (({_PG_TSV_CONTENT}) @@ websearch_to_tsquery('english', %s)) DESC,"
                    f" ts_rank(({_PG_TSV}), websearch_to_tsquery('english', %s)) DESC")
            params += [tsq, tsq]
        sql += " LIMIT %s"; params.append(limit)
        return [_row_to_node(r) for r in self._fetch(sql, params)]

    def neighbors(self, node_id: str, rels: list[str] | None) -> list[tuple[Edge, Node]]:
        sql = "SELECT src,rel,dst,created_at FROM edge WHERE (src=%s OR dst=%s)"
        params: list[Any] = [node_id, node_id]
        if rels:
            sql += " AND rel = ANY(%s)"; params.append(list(rels))
        out = []
        for r in self._fetch(sql, params):
            e = Edge(**r)
            other = e.dst if e.src == node_id else e.src
            n = self.get_node(other)
            if n:
                out.append((e, n))
        return out

    def edges(self, rels: list[str]) -> list[Edge]:
        return [Edge(src=r["src"], rel=r["rel"], dst=r["dst"], created_at=r["created_at"])
                for r in self._fetch("SELECT src, rel, dst, created_at FROM edge "
                                     "WHERE rel = ANY(%s)", (list(rels),))]

    def all_nodes(self) -> list[Node]:
        return [_row_to_node(r) for r in self._fetch("SELECT * FROM node", ())]

    def log_briefing(self, briefing: Briefing) -> None:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO briefing(at, repo, node_ids, drifted_ids) "
                        "VALUES(%s,%s,%s,%s)",
                        (briefing.at, briefing.repo, json.dumps(list(briefing.node_ids)),
                         json.dumps(list(briefing.drifted_ids))))

    def put_embedding(self, node_id: str, model: str, text_hash: str, vector: bytes) -> None:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO embedding(node_id, model, text_hash, vector) VALUES(%s,%s,%s,%s) "
                        "ON CONFLICT(node_id, model) DO UPDATE SET text_hash=EXCLUDED.text_hash, "
                        "vector=EXCLUDED.vector", (node_id, model, text_hash, vector))

    def embeddings(self, model: str) -> list[tuple[str, str, bytes]]:
        return [(r["node_id"], r["text_hash"], bytes(r["vector"])) for r in
                self._fetch("SELECT node_id, text_hash, vector FROM embedding WHERE model = %s", (model,))]

    def has_embeddings(self, model: str) -> bool:
        return bool(self._fetch("SELECT 1 AS one FROM embedding WHERE model = %s LIMIT 1", (model,)))

    def delete_embedding(self, node_id: str, model: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM embedding WHERE node_id = %s AND model = %s", (node_id, model))

    def write_wait(self, seconds: float) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()

    def briefings(self, repo: str | None) -> list[Briefing]:
        sql = "SELECT at, repo, node_ids, drifted_ids FROM briefing"
        rows = (self._fetch(sql + " WHERE repo = %s ORDER BY at, id", (repo,))
                if repo is not None else self._fetch(sql + " ORDER BY at, id", ()))
        return [_row_to_briefing(r) for r in rows]

    def log_retirement(self, retirement: Retirement) -> None:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO retirement(at, node_id, kind, reason, by_id) "
                        "VALUES(%s,%s,%s,%s,%s)",
                        (retirement.at, retirement.node_id, retirement.kind,
                         retirement.reason, retirement.by))

    def retirements(self, node_id: str) -> list[Retirement]:
        rows = self._fetch("SELECT at, node_id, kind, reason, by_id FROM retirement "
                           "WHERE node_id = %s ORDER BY at, id", (node_id,))
        return [Retirement(at=r["at"], node_id=r["node_id"], kind=r["kind"],
                           reason=r["reason"], by=r["by_id"]) for r in rows]

    def log_check(self, run: CheckRun) -> None:
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO check_run(at, node_id, passed, command, outcome, expect, "
                        "commit_id, seconds, covers) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (run.at, run.node_id, run.passed, run.command, run.outcome, run.expect,
                         run.commit, run.seconds, run.covers))

    def coverage_claims(self) -> dict[tuple[str, str], str]:
        rows = self._fetch("SELECT node_id, command, covers FROM check_run "
                           "WHERE covers IS NOT NULL AND passed ORDER BY at, id", ())
        return {(r["node_id"], r["command"]): r["covers"] for r in rows}

    def checks(self, node_id: str) -> list[CheckRun]:
        rows = self._fetch("SELECT at, node_id, passed, command, outcome, expect, commit_id, seconds, covers "
                           "FROM check_run WHERE node_id = %s ORDER BY at, id", (node_id,))
        return [_row_to_check(r) for r in rows]

    # Every column but the key takes the new row's value on a conflict.
    _REVIEW_UPSERT = (f"INSERT INTO review_log({_REVIEW_LIST}) "
                      f"VALUES({','.join(['%s'] * len(_REVIEW_COLUMNS))}) "
                      "ON CONFLICT(session_id, repo, review) DO UPDATE SET "
                      + ", ".join(f"{c}=EXCLUDED.{c}" for c in _REVIEW_COLUMNS[3:]))

    def log_review(self, run: ReviewRun) -> None:
        with self.conn.cursor() as cur:
            cur.execute(self._REVIEW_UPSERT, _review_values(run, bool))

    def replace_reviews(self, session_id: str, repo: str, runs: list[ReviewRun]) -> None:
        # One transaction: a log cut off part way (the Stop hook's deadline) leaves the old rows.
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute("DELETE FROM review_log WHERE session_id = %s AND repo = %s", (session_id, repo))
            for run in runs:
                cur.execute(self._REVIEW_UPSERT, _review_values(run, bool))

    def reviews(self, repo: str | None) -> list[ReviewRun]:
        sql = _REVIEWS_SQL
        # COLLATE "C": bytes, as SQLite orders text, not the database's locale, which puts "a" and "B"
        # the other way about
        order = ' ORDER BY at, repo COLLATE "C", session_id COLLATE "C", review COLLATE "C"'
        rows = (self._fetch(sql + " WHERE repo = %s" + order, (repo,))
                if repo is not None else self._fetch(sql + order, ()))
        return [_row_to_review(r) for r in rows]

    def close(self) -> None:
        self._closer()
