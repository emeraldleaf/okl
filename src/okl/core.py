"""The three operations, independent of transport (CLI / HTTP / MCP all call these).

check(repo, task)   -> the pre-task neighborhood: armed gates, live retractions,
                       in-scope tombstones, THREAT prior-art, vocabulary, stale warnings.
                       This is the load-bearing read (design doc §3.4). Fails CLOSED
                       at the transport layer, never here.
record(node, scope) -> the org-scope arm of the encoding response (§3.3).
search(query, ...)  -> targeted retrieval (progressive disclosure).
"""
from __future__ import annotations

import functools
import hashlib
import itertools
import json
import math
import os
import re
import shlex
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

# STACK_TAGS is re-exported, not used here: adapters may import core and client but
# never store (dependency direction is one-way), and the CLI needs the stack list to
# judge which bundled seed packs fit a repo.
from . import decide, semantic, warm
from . import rerank as rerank_stage
from .reviewlog import VERDICTS, VERDICTS_MARK
from .store import (
    COVERS,
    EDGE_RELS,
    MAX_EPOCH_MS,
    NOT_ADVICE,
    RETIRED_STATUSES,
    RETIREMENT_FIELDS,
    RETIREMENT_KINDS,
    Edge,
    Node,
    Retirement,
    Store,
    _now_ms,
    claimed_cover,
    has_observed_check,
    path_matches,
    split_tags,
    watched,
)
from .store import STACK_TAGS as STACK_TAGS


def _node_public(n: Node) -> dict[str, Any]:
    """A record as the API exposes it: every field, plus computed staleness.

    Staleness is derived rather than stored so it cannot go out of date on disk.
    """
    d = asdict(n)
    d["stale"] = n.is_stale()
    return d


def _in_scope(n: Node, repo_scope: str, interests: list[str] | None) -> bool:
    """Decide whether one record may appear in this repo's briefing.

    Two independent axes, and it helps to keep them straight:
      - SCOPE is permission. "org" means every repo; "repo:<name>" means exactly one.
      - TAGS are subject. They narrow an org record to repos that care about the topic.

    The order below matters. A repo's own records pass first and unconditionally, so a
    repo can never be filtered away from its own knowledge by its own settings.

    TWO FILTERS, AND THEY ARE NOT SYMMETRIC.

    `applies_to` is EXCLUSIVE: it says where a lesson is valid, and a repo outside that
    set does not get it. Unset means "anywhere", which is the overwhelming default and
    the reason this is safe — a store that has never used the field behaves exactly as it
    did before.

    `tags` are INCLUSIVE: one shared subject is enough. Exclusive stack-tag filtering was
    tried here and reverted after the A/B measured it (REPORT.md §4d) — it hid 35 of 172
    org records and the briefed arm reproduced a defect whose rule it had dropped. The
    reason is that a stack tag records where a lesson was FOUND, not where it applies:
    "in-memory rate limiters weaken at N instances" carries `dotnet` because that is the
    codebase it came from, and is true of every runtime.

    That is the whole distinction. Provenance is inferred at import and is often wrong
    about applicability; `applies_to` is a judgment someone made deliberately, so it is
    the only one allowed to exclude.
    """
    if n.scope == repo_scope:
        return True
    if n.scope != "org":
        return False

    # APPLICABILITY first, and it is the only exclusive test. `applies_to` says where a
    # lesson is VALID, set deliberately by whoever recorded it. Unset means "anywhere",
    # so a store that has never used the field behaves exactly as before — the default is
    # the permissive path, which is what makes this safe to introduce. Contrast the tag
    # filter below, which is inclusive: one shared subject is enough.
    applies = split_tags(n.applies_to) - {"any"}
    wanted = {t.strip().lower() for t in (interests or []) if t.strip()}
    if applies and wanted and not (applies & wanted):
        return False

    if not interests:
        return True
    tags = split_tags(n.tags)
    return not tags or bool(tags & {t.strip().lower() for t in interests if t.strip()})


# Words that carry no subject, so they never reach a briefing's search (okl review R7,
# #178). Every word of a prompt was OR-ed into the full-text query, and "ok go", "do it"
# or "what about this one?" each matched enough of a store to fill the 12-lesson cap.
# Curated rather than a standard English list: a standard list still briefs most chatty
# prompts, and one that drops short tokens loses rules that hang on `id`, `ci` or `db`.
# So function words and chat filler only; `get` stays (the HTTP verb), and so does `go`
# (the language): a prompt still needs one term of 3+ characters to brief at all.
_BRIEFING_STOP = frozenset({
    # articles and determiners
    "a", "an", "the", "this", "that", "these", "those", "some", "any", "each", "every", "all",
    "both", "either", "neither", "another", "such",
    # pronouns and question words
    "i", "me", "my", "mine", "we", "us", "our", "ours", "you", "your", "yours", "he", "him",
    "his", "she", "her", "hers", "it", "its", "they", "them", "their", "who", "whom", "whose",
    "which", "what", "whats", "where", "when", "why", "how", "there", "here",
    # auxiliaries
    "is", "am", "are", "was", "were", "be", "been", "being", "do", "does", "did", "doing",
    "done", "have", "has", "had", "having", "will", "would", "shall", "should", "can", "could",
    "may", "might", "must", "let", "lets",
    # prepositions, conjunctions, adverbs
    "to", "of", "in", "on", "at", "by", "for", "with", "from", "into", "onto", "about", "as",
    "than", "then", "so", "if", "or", "and", "but", "not", "no", "nor", "yet", "up", "out",
    "off", "over", "under", "again", "just", "also", "too", "very", "really", "still", "only",
    "even", "now", "once", "more", "most", "much", "many", "few",
    # chat filler
    "ok", "okay", "kk", "yes", "yeah", "yep", "yup", "sure", "thanks", "thank", "thx", "ty",
    "please", "pls", "plz", "hi", "hello", "hey", "cool", "nice", "great", "good", "fine",
    "awesome", "perfect", "lgtm", "sounds", "looks", "seems", "right", "alright", "agreed",
    "hmm", "um", "uh", "oh", "ah", "huh", "wow", "going", "gone", "keep", "continue", "proceed",
    "next", "ahead", "try", "one", "ones", "thing", "things", "stuff", "something", "anything",
    "everything", "nothing", "think", "know", "want", "like", "see", "say", "tell", "ask",
})
# An order-preserving cap: a pasted log or a long notification otherwise ORs hundreds of
# terms and matches most of a store. The eval tasks run 24 to 47 words, well under it.
MAX_BRIEFING_TERMS = 40
MIN_SUBJECT_CHARS = 3   # a task names a subject only with a word this long (briefing_terms)
UNSEARCHED_NAMED = 12   # of the words a long prompt's search left out (check), those the briefing names


def briefing_terms(task: str) -> list[str]:
    """The words of `task` a briefing searches on, in order, each once, at most
    MAX_BRIEFING_TERMS; [] when the task has no subject (no term of 3+ characters).

    Single characters and _BRIEFING_STOP words are left out, except a stopword joined by a
    dot to the next word, which is part of a name: "Next.js" alone briefed nothing (review
    of #196). Explicit `okl search` is not filtered: a person searching names what they want.
    """
    out = _briefing_words(task)[:MAX_BRIEFING_TERMS]
    return out if any(len(w) >= MIN_SUBJECT_CHARS for w in out) else []


def _briefing_words(task: str) -> list[str]:
    """Every word of `task` a briefing could search on, in order, each once: briefing_terms keeps the
    first MAX_BRIEFING_TERMS, and the briefing says how many it left (search_cut_note)."""
    named = {m.group(1).lower() for m in re.finditer(r"([^\W_]+)\.(?=[^\W_])", task)}
    seen: set[str] = set()
    out: list[str] = []
    for raw in "".join(ch if ch.isalnum() else " " for ch in task).split():
        w = raw.lower()
        if len(w) < 2 or (w in _BRIEFING_STOP and w not in named) or w in seen:
            continue
        seen.add(w)
        out.append(raw)
    return out


def search_cut_note(result: dict[str, Any]) -> str | None:
    """What the briefing's search left unread, said: a prompt hook before okl 0.23 passes on the
    first 2,000 characters of a prompt (`prompt_chars` is the whole prompt's length), and a store
    before 0.23, reached as a service, searches only a task's first MAX_BRIEFING_TERMS subject
    words. Neither was said, so a lesson named only later in a long prompt was missed with nothing
    to show it (the 2026-12-09 sweep of silent drops). The hook now passes the whole prompt (`okl
    check --task-file`), and this okl searches every subject word, in pieces (task_pieces): a
    result over MAX_BRIEFING_TERMS words without `pieces` came from a store that did not."""
    task = str(result.get("task") or "")
    full = result.get("prompt_chars")
    words = len(_briefing_words(task))
    parts = []
    if isinstance(full, int) and full > len(task):
        parts.append(f"the first {len(task):,} of the prompt's {full:,} characters")
    if words > MAX_BRIEFING_TERMS and "pieces" not in result and not result.get("skipped"):
        parts.append(f"{'of those, ' if parts else ''}the first {MAX_BRIEFING_TERMS} of {words} subject words")
    if not parts:
        return None
    return ("> This briefing searched " + " and ".join(parts) + ", so a lesson named only later can be "
            "missed: for the part that matters, run `okl check --task \"...\"`.")


def task_pieces(task: str) -> list[str]:
    """`task` cut into consecutive runs of its text, each holding at most MAX_BRIEFING_TERMS of the
    words a briefing searches on (_briefing_words): one piece, the task itself, when it holds no
    more. Each run ends where the next subject word would be one too many, so no word is in two
    pieces and a word repeated later counts again in its own piece. A cut never falls inside a
    dotted name ("Next.js", "os.path"): a stopword joined by a dot to the next word is a name only
    beside its dot, and cut there it was dropped as a stopword.

    A last piece of short words alone ("then S3."), which briefing_terms reads as naming no subject
    and which so searched nothing, takes words back from the piece before until it names one
    (CodeRabbit), while it still holds no more than MAX_BRIEFING_TERMS."""
    if len(_briefing_words(task)) <= MAX_BRIEFING_TERMS:
        return [task]
    cuts: list[int] = []        # where each piece after the first starts in `task`
    seen: set[str] = set()      # the subject words of the piece being built, as _briefing_words counts them
    starts = [unit.start() for unit in _units(task)]
    for unit in _units(task):
        words = {w.lower() for w in _briefing_words(unit.group())}
        if seen and len(seen | words) > MAX_BRIEFING_TERMS:
            cuts.append(unit.start())
            seen = set()                            # the unit goes whole to the next piece, every word counted
        seen |= words
    while cuts and not briefing_terms(task[cuts[-1]:]):
        back = starts[starts.index(cuts[-1]) - 1]  # the unit before: the piece before keeps at least one
        if back <= (cuts[-2] if len(cuts) > 1 else 0) or len(_briefing_words(task[back:])) > MAX_BRIEFING_TERMS:
            break
        cuts[-1] = back
    bounds = [0, *cuts, len(task)]
    return [piece for a, b in itertools.pairwise(bounds) if (piece := task[a:b]).strip()]


_UNIT = re.compile(r"[^\W_]+(?:\.[^\W_]+)*")      # a word, or a dotted name whole
_WORD = re.compile(r"[^\W_]+")


def _units(task: str) -> Iterator[re.Match[str]]:
    """The units task_pieces cuts between: each word, and each dotted name whole, except one holding
    more subject words than a piece can, which is cut at its dots rather than searched in part."""
    for unit in _UNIT.finditer(task):
        if len(_briefing_words(unit.group())) > MAX_BRIEFING_TERMS:
            yield from _WORD.finditer(task, unit.start(), unit.end())
        else:
            yield unit


# The lists of a check result that hold records briefed in full, in the order the briefing reads
# them; _merge_pieces rebuilds each from the pieces' answers.
_FULL_LISTS = ("armed_gates", "relevant_defects", "live_retractions", "in_scope_tombstones",
               "threat_prior_art", "rules", "vocabulary", "decisions", "context", "stale_warnings")


def _interleave(lists: list[list[str]]) -> list[str]:
    """Each list's first, then each one's second, and so on, every id once: the pieces' ranks
    merged without letting one piece's whole list go before another's best."""
    out: list[str] = []
    seen: set[str] = set()
    for rank in range(max((len(x) for x in lists), default=0)):
        for x in lists:
            if rank < len(x) and x[rank] not in seen:
                seen.add(x[rank])
                out.append(x[rank])
    return out


# The lists whose lessons say when they were built on a retired one (#230).
_BUILT_ON_LISTS = frozenset({*_FULL_LISTS, "next_actions", "also_matched"})

_WITHDRAWN = ("live_retractions", "in_scope_tombstones")   # the kinds that say: do not use this


def _kept_as(k: str, rec: dict[str, Any], kind: dict[str, str], lists: dict[str, set[str]],
             full: dict[str, dict[str, Any]]) -> bool:
    """Whether a piece's record, found under kind `k`, is briefed under it. A record changed between two
    pieces' searches came back under two kinds, and the agent was told both to apply and to avoid it
    (CodeRabbit): one kind each, the first piece's, unless a later one saw it withdrawn, which is the
    newer word and says avoid it, and takes the earlier kind's place. Stale warnings are apart."""
    if k == "stale_warnings":
        return True
    was = kind.setdefault(rec["id"], k)
    if was == k:
        return True
    if k not in _WITHDRAWN or was in _WITHDRAWN:
        return False
    lists[was].discard(rec["id"])
    kind[rec["id"]], full[rec["id"]] = k, rec
    return True


def _withdraw_listed(results: list[dict[str, Any]], full: dict[str, dict[str, Any]], lists: dict[str, set[str]],
                     kind: dict[str, str]) -> None:
    """A record one piece briefed in full that another piece listed as withdrawn (retracted, or its id
    retired): no longer briefed in full, so its one-line withdrawal is what the agent gets. A piece can
    list a withdrawal in the second tier only, and the merge dropped that line because the id was
    briefed in full already, so the agent was still told to apply the rule (the sweep before 0.23.0,
    #589). Withdrawn in full under another piece, _kept_as has settled it."""
    withdrawn = {e["id"] for r in results for e in r.get("also_matched") or [] if e.get("avoid")}
    for i in withdrawn & set(full):
        if kind.get(i) in _WITHDRAWN:
            continue
        for ids in lists.values():
            ids.discard(i)
        del full[i]
        kind.pop(i, None)


def _merge_named(out: dict[str, Any], results: list[dict[str, Any]], named: set[str]) -> set[str]:
    """The pieces' one-line lists (the second tier, the near misses) merged into `out`, each id once and
    none already in `named`, by the pieces' ranks interleaved; returns `named` with them added."""
    for key in ("also_matched", "near_misses"):
        if any(key in r for r in results):
            entries: dict[str, dict[str, Any]] = {}
            for r in results:
                for e in r.get(key) or []:
                    # A withdrawal is the newer word, listed under either piece: kept over the fix (#589).
                    if e["id"] not in entries or (e.get("avoid") and not entries[e["id"]].get("avoid")):
                        entries[e["id"]] = e
            ids = [i for i in _interleave([[e["id"] for e in r.get(key) or []] for r in results]) if i not in named]
            out[key] = [entries[i] for i in ids]
            named |= set(ids)
    return named


def _merge_pieces(task: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The briefings of a long task's pieces as one, with nothing any piece found left out: each
    record any piece briefed in full is briefed in full, each one any piece listed is listed, by
    the pieces' ranks interleaved (_interleave). The counts are of distinct records, and the
    flags say what held for every piece, or how many pieces it failed for."""
    full: dict[str, dict[str, Any]] = {}
    lists: dict[str, set[str]] = {k: set() for k in _FULL_LISTS}
    kind: dict[str, str] = {}     # each record's one list, stale warnings aside
    for r in results:
        for k in _FULL_LISTS:
            for rec in r.get(k) or []:
                if not _kept_as(k, rec, kind, lists, full):
                    continue
                lists[k].add(rec["id"])
                kept = full.setdefault(rec["id"], rec)
                if kept is not rec:   # the same record from another piece: the words both matched
                    kept["matched_terms"] = list(dict.fromkeys([*kept.get("matched_terms", []),
                                                                *rec.get("matched_terms", [])]))
    _withdraw_listed(results, full, lists, kind)
    order = _interleave([r["_piece"]["order"] for r in results])
    order += [i for i in full if i not in set(order)]   # none: every record briefed is in its piece's order
    buckets = {k: [full[i] for i in order if i in lists[k]] for k in _FULL_LISTS}
    shown = set(full)
    out = {**results[0], **buckets, "task": task, "pieces": len(results)}
    out.pop("_piece", None)
    out["next_actions"] = _route_actions(buckets)
    out["match_count"] = sum(len(v) for k, v in buckets.items() if k != "stale_warnings")
    named = _merge_named(out, results, set(shown))
    if "index" in out:
        out["index"] = [e for e in out["index"] if e["id"] not in shown]
    cut = {i for r in results for i in r["_piece"]["cut"]} - named
    out["dropped_by_cutoff"] = len(cut)
    out["weak_matches"] = len({i for r in results for i in r["_piece"]["candidates"]} - named - cut)
    out["replaced"] = list({e["id"]: e for r in results for e in r.get("replaced") or []}.values())[:3]
    if out["match_count"] or "store_records" not in out:
        out.pop("store_records", None)
    _merge_ran(out, results, "warm")
    _merge_ran(out, results, "rerank")
    return out


def _merge_ran(out: dict[str, Any], results: list[dict[str, Any]], model: str) -> None:
    """The flags of `model` ("warm" or "rerank") over every piece: on when it ran for any, and said
    when it did not for some, with the first reason."""
    missed = [r for r in results if r.get(f"{model}_unavailable")]
    out.pop(f"{model}_unavailable", None)
    out.pop(f"{model}_reason", None)
    if any(model in r for r in results):
        out[model] = any(r.get(model) for r in results)
    if missed:
        why = missed[0][f"{model}_unavailable"]
        out[f"{model}_unavailable"] = (why if len(missed) == len(results)
                                       else f"for {len(missed)} of the {len(results)} pieces: {why}")
        out.update({f"{model}_reason": missed[0][f"{model}_reason"]} if missed[0].get(f"{model}_reason") else {})


# How long into a briefing the local models may start work (check's `model_wait`; the setting is
# `model_wait` or OKL_MODEL_WAIT). With git's dating of the briefed lessons' files, the store's own
# waits and okl's start it stays under the prompt hook's 30 s (tests/test_remote_failures.py).
MODEL_WAIT_S = 2 * warm.PRIME_TIMEOUT_S

# Why an optional arm did not run on a prompt that names nothing to search: nothing was missed.
NO_SUBJECT = "the task has no subject words to search"
RERANK_LATE = "the time the local models may take had passed (`model_wait`, or OKL_MODEL_WAIT for a service)"


NEAR_MISSES = 12   # the most records the near-miss list names: one line each, about 120 characters
# The first stage's window: each arm fetches FETCH_MULTIPLIER times the limit (REPORT §4u grids it).
FETCH_MULTIPLIER = 3
# The floor's word rule for a candidate only the semantic arm returned: None is §4q's rule
# (cosine alone); an integer n admits it when it shares n subject words with the task, never
# fewer than the floor's own two. Measured at 2 in §4u and reverted: the floor admitted the
# one lesson it was built for and the cutoff still dropped it, so the knob stays at None until
# a pre-registration about the order of kept records earns it.
SEMANTIC_WORD_FLOOR: int | None = None
# §4v (#277): a single shared word in a record's title or symptom admits the record only when
# that word is in at most this share of the store's live records; None is §4n's rule (any such
# word). Two shared words, and a one-word alias matched whole, admit regardless.
COMMON_WORD_SHARE: float | None = 0.05
# A word is "common" only past this many records as well as past the share: in a store of a
# dozen records every word is in a large share, and calling one generic would be unjustified.
COMMON_WORD_MIN_RECORDS = 5


def check(store: Store, repo: str, task: str, limit: int = 12,
          interests: list[str] | None = None, *, hybrid: str | None = None,
          index: bool = False, near_misses: bool = False, rerank: bool = False,
          decision: str = decide.DEFAULT, warm: bool | None = False,
          model_wait: float | None = None) -> dict[str, Any]:
    """Return the slice of the encoded body relevant to starting `task` in `repo`.

    Matches on the task text across all node types, then buckets by type so the
    agent gets an actionable briefing rather than a flat list. Org-scope nodes
    and this repo's own nodes are both in scope; other repos' repo-scope nodes
    are not (that is the curation boundary, §"repo vs org scope").

    `interests` is the repo's declared subject-tag list (.okl/config.json). When
    set, org-scope nodes tagged entirely OUTSIDE it are dropped: scope answers
    "who may see this", tags answer "what is this about". Untagged nodes and the
    repo's own nodes always pass — declaring interests must never hide them.

    `hybrid` is None (full-text search only, the default), "linear" (the measured
    configuration) or "rrf": fuse the full-text candidates with the nearest records by a
    local embedding (#258, REPORT §4q).

    `rerank` runs a local cross-encoder over the first candidates (fused when `hybrid`, the
    full-text window otherwise) and reorders them before the gates (#258, REPORT §4t); when
    asked for and not possible here, the first-stage order stands and `rerank_unavailable`
    says why. Off by default.

    `model_wait` is how many seconds into a briefing its local models may still start work
    (MODEL_WAIT_S when None): the warm model's refresh gets half, and so does reading a long prompt's
    pieces; the hybrid index's refresh and the reranker get what is left. Past it the briefing goes on
    without the rest and says so: a prompt hook that waits longer is cancelled, and the prompt then
    goes through with no briefing at all. It is looked at before each batch of records and each run of
    the reranker, so what has started ends: loading a model, one batch, one rerank. The vector of a
    prompt in one piece has its own wait (warm.TIMEOUT_S).

    `decision` is how candidates become a briefing: "calibrated" briefs the candidates whose
    about-text (title, symptom, aliases, triggers) holds enough of the task's subject words to
    clear a line calibrated on real subjectless prompts, at most decide.CALIBRATED_CAP of them
    (#291, REPORT §4w); "floor" keeps a candidate that shares enough words with the task
    (REPORT §4n, §4v) and briefs up to `limit`; "tiered", the default, briefs what
    "calibrated" briefs and lists in `also_matched`, one line each, what else cleared the
    line and what the floor keeps, up to `limit` (REPORT §4y). In all three, a prompt a
    harness wrote (a task notification, a sub-agent report) is briefed nothing.

    `warm` adds what a lesson means to the calibrated line's score, when the warm model answers
    (warm.py, #293, REPORT §4z): its nearest lessons join the candidates, and the line is the
    one set for that score. When it does not answer, the briefing is the model-free one and
    `warm_unavailable` says why; the floor decision does not use it. None is the default the
    client passes when nothing sets it: on for a store `okl warm index` has embedded, where the
    model can load, and silent otherwise (§4z's decision). On a local store it first embeds
    the lessons recorded or changed since the vectors were made, for as long as
    `model_wait` allows, and `warm_unindexed` counts those still left (warm.refresh); on
    a shared database, whose vectors no briefing writes, it counts all of them (warm.stale);
    `hybrid_unindexed` counts them for the hybrid index (semantic.refresh).

    `index` adds every other live lesson this repo may see, as id and title, so an agent
    can fetch one by id when the briefing did not select it (#258's first vectorless arm,
    REPORT §4r: measured, the agent did not fetch). `near_misses` adds instead only the
    records that matched the task and were left out, by the floor or the cutoff, as id and
    title, at most NEAR_MISSES of them (REPORT §4s). Both are treatments under measurement,
    off by default.
    When asked for and not possible here (no extra, no cached model, no vectors) the
    briefing is the full-text one and `hybrid_unavailable` in the result says why.

    A task with more than MAX_BRIEFING_TERMS subject words is searched in pieces (task_pieces):
    each piece, a run of the task holding at most that many, is briefed as a task of its own,
    by the same decision, and the briefings are merged (_merge_pieces). The search read only the
    first MAX_BRIEFING_TERMS words, so a lesson named later in a long prompt was missed (the
    2026-12-09 sweep of silent drops, said since #573). A piece with no word of three or more
    characters names no subject and is not searched; its words are listed under `unsearched`. A
    task within it is briefed as before.
    """
    decide.check_setting(decision)
    kw: dict[str, Any] = {"interests": interests, "hybrid": hybrid, "index": index,
                          "near_misses": near_misses, "rerank": rerank, "decision": decision, "warm": warm}
    half = (MODEL_WAIT_S if model_wait is None else model_wait) / 2   # the warm model's two steps, half each
    until = time.monotonic() + 2 * half
    unindexed, unanswered = _refresh_warm(store, half, **_warm_gate(warm, decision))
    pieces = [] if decide.from_harness(task) else task_pieces(task)
    # A model that runs and did not answer the refresh is not asked again by this briefing: a
    # second wait would double what a prompt waits (warm.PRIME_TIMEOUT_S), and the answer is known.
    held = [task, *pieces] if unanswered else []
    if unanswered:
        _hold_warm(held, unanswered)
    try:
        out = _check_pieces(store, repo, task, pieces, limit, half=half, until=until, kw=kw)
    finally:
        _unprime_warm(held)
    out.update({"warm_unindexed": unindexed} if unindexed else {})
    _attach_built_on(out, store, f"repo:{repo}")
    return out


def _check_pieces(store: Store, repo: str, task: str, pieces: list[str], limit: int, *,
                  half: float, until: float, kw: dict[str, Any]) -> dict[str, Any]:
    """check() once the warm vectors are refreshed: the task as one, or piece by piece. `half` is what
    the pieces' vectors may take, and `until` when the local models' time is up (`model_wait`)."""
    warm, decision = kw["warm"], kw["decision"]
    if len(pieces) <= 1:
        unembedded = _refresh_hybrid(store, kw["hybrid"], pieces, until)
        out = _check_one(store, repo, task, limit, until=until, **kw)
        out.pop("_piece", None)
        out.update({"hybrid_unindexed": unembedded} if unembedded else {})
        return out
    # A run of short words alone names no subject (briefing_terms), and its piece searched nothing
    # while the briefing said the whole prompt was searched (the sweep before 0.23.0, #590): only a
    # piece that names one is searched, and the words of the rest are said as left out. task_pieces
    # gives a last piece words back to name one; a full piece of short words alone cannot be helped.
    searched = [piece for piece in pieces if briefing_terms(piece)]
    left_out = [w for piece in pieces if not briefing_terms(piece) for w in _briefing_words(piece)]
    primed = bool(searched) and _warm_ready(store, **_warm_gate(warm, decision))
    memo: dict[str, Any] = {}  # what every piece reads alike: the live lessons and their rarity
    try:
        if primed:   # inside the try: a prime that fails part way leaves nothing kept either
            _prime_warm(searched, half)   # one call for every piece's vector, not one each
        unembedded = _refresh_hybrid(store, kw["hybrid"], searched, until)
        out = _merge_pieces(task, [_check_one(store, repo, piece, limit, until=until, memo=memo, **kw)
                                   for piece in searched or pieces])
        out.update({"hybrid_unindexed": unembedded} if unembedded else {})
    finally:
        if primed:
            _unprime_warm(searched)   # a vector no piece took, kept, would answer a later prompt's text
    if left_out:
        out["unsearched"] = {"count": len(left_out), "words": left_out[:UNSEARCHED_NAMED]}
        out["pieces"] = len(searched)   # 0 when no piece names a subject: each was asked, and searched nothing
    return out


def _check_one(store: Store, repo: str, task: str, limit: int, *, interests: list[str] | None,
               hybrid: str | None, index: bool, near_misses: bool, rerank: bool, decision: str,
               warm: bool | None, until: float = math.inf, memo: dict[str, Any] | None = None) -> dict[str, Any]:
    """check() for one task or one piece of a long one: the result check returns, and under
    `_piece` what _merge_pieces needs and a result never shows (the ids in rank order, those the
    cutoff left out, and every candidate).

    A search made after `until` keeps the first stage's order (_reranked): the reranker reads each
    piece's candidates anew, so its time grew with the prompt (#635)."""
    # THE PIPELINE, in four steps. Each one narrows what reaches the agent:
    #
    #   1. SEARCH   — full-text match the task description against every record's title
    #                 and body. We ask for 3x `limit` because the next two steps throw
    #                 records away, and we would rather over-fetch cheaply than come up
    #                 short after filtering.
    #   2. FILTER   — drop anything this repo may not see (scope) or does not care about
    #                 (interests). See _in_scope below.
    #   3. BUCKET   — sort survivors by type, so the briefing can lead with gates and
    #                 defects rather than emitting one undifferentiated list.
    #   4. ROUTE    — turn the buckets into an ordered list of imperatives.
    repo_scope = f"repo:{repo}"
    # A message a harness delivers as a user turn searches as an empty task: nothing.
    harness = decide.from_harness(task)
    query = "" if harness else task
    hits, replaced, exhausted, cand = _live_hits(store, query, limit, repo_scope, interests, hybrid=hybrid,
                                                 rerank=rerank, until=until)
    # THE FLOOR. The search is an OR of the task's subject words, so on a short or generic
    # task every slot fills with records that share one word with it ("point", "doc"):
    # twelve imperatives chosen by a word in common, at about two thousand tokens a
    # prompt (evals/results/probe-rephrase-20261021.txt, #257). A record is briefed only
    # when it shares two subject words with the task, or one that is in its title or symptom
    # (or is a one-word alias), or one when the task has only one word. Trimmed records are counted, not hidden: the
    # briefing says how many weak matches it left out.
    candidates = hits
    untriggered: list[str] = []
    own_untriggered = 0
    asked, first = limit, (hits, replaced, exhausted, cand)
    meaning, hits, warm_err = _warm_candidates(store, query, hits, repo_scope, interests,
                                               **_warm_gate(warm, decision))
    if decision in ("calibrated", "tiered"):
        hits, matched, weak, limit, untriggered, own_untriggered = _calibrated(store, hits, query, limit,
                                                                               meaning=meaning, words=candidates,
                                                                               memo=memo)
    else:
        candidates, hits, matched, weak, replaced, cand = _floor_widened(
            store, query, limit, repo_scope, interests, hybrid=hybrid, rerank=rerank, until=until,
            first=(hits, replaced, exhausted, cand))
    # THE CUTOFF. store.search returns BM25-ranked results, but full-text matching is
    # permissive: on a mature store a plausible task matches most of it, so without a
    # cap the "briefing" becomes the library. Ranking already put the best first, so
    # taking the top `limit` keeps what matters and drops the tail. This is the fix for
    # the recorded defect "ranking works, filtering doesn't" — raise `limit` when a task
    # genuinely needs more, rather than removing the cap.
    cut = [n.id for n in hits[limit:]]   # their count is dropped_by_cutoff
    kept_ids = {n.id for n in hits[:limit]}
    # What matched and was left out, in rank order: the cutoff's tail first (it passed the
    # floor), then the floor's weak matches. The near-miss list (REPORT §4s) is drawn from it.
    left_out = [n for n in candidates if n.id not in kept_ids and n.status not in RETIRED_STATUSES]
    also: list[Node] = []
    if decision == "tiered" and query:
        also, cut, wider = _also_matched(store, query, asked, repo_scope, interests, hybrid=hybrid, rerank=rerank,
                                         until=until, first=first, overflow=hits[limit:], shown=kept_ids)
        if wider and cand.rerank_note is None:
            cand = replace(cand, rerank_note=wider)   # it ran for the first search, not for every wider one
        listed = kept_ids | {n.id for n in also}
        weak = sum(1 for n in candidates if n.id not in listed)
    hits = hits[:limit]

    buckets = _bucket_by_type(hits)
    for recs in buckets.values():
        for pub in recs:
            pub["matched_terms"] = matched.get(pub["id"], [])
            if pub["id"] in cand.scores:
                pub["semantic_score"] = round(cand.scores[pub["id"]], 3)
            if pub["id"] in cand.rerank_scores:
                pub["rerank_score"] = round(cand.rerank_scores[pub["id"]], 2)
            pub.update({"warm_score": round(meaning[pub["id"]], 3)} if pub["id"] in meaning else {})
    _attach_catches(store, buckets["armed_gates"])
    actions = _route_actions(buckets)

    # stale_warnings is excluded from the count because those records are already
    # counted inside their own type bucket; including them would double-count.
    total = sum(len(v) for k, v in buckets.items() if k != "stale_warnings")
    out: dict[str, Any] = {"repo": repo, "task": task, "match_count": total,
           "next_actions": actions, "dropped_by_cutoff": len(cut), "weak_matches": weak,
           "hybrid": hybrid if hybrid and cand.note is None else None, "decision": decision,
           **buckets, "replaced": replaced[:3]}
    out.update({"skipped": "harness"} if harness else {})
    out.update({"packs_without_triggers": untriggered} if untriggered else {})
    out.update({"lessons_without_triggers": own_untriggered} if own_untriggered else {})
    out.update({"warm": bool(meaning)} if warm or meaning or warm_err else {})
    out.update({"warm_unavailable": str(warm_err), "warm_reason": warm_err.reason} if warm_err else {})
    out.update(_arms_ran(cand, hybrid=bool(hybrid), rerank=rerank))
    # Zero matches has two very different causes: the store holds rules and none apply
    # here, or the store holds nothing at all. Reporting both as "proceed" is the
    # silence-as-safety failure this project exists to prevent, so the count travels
    # with the result. Only computed on the (rare) empty-result path.
    if total == 0:
        out["store_records"] = len(store.all_nodes())
    _attach_named(out, store, buckets, also=also if decision == "tiered" else None,
                  near=left_out[:NEAR_MISSES] if near_misses else None,
                  index_scope=(repo_scope, interests) if index else None)
    _attach_cover(out, store)
    out["_piece"] = {"order": [n.id for n in hits], "cut": cut, "candidates": [n.id for n in candidates]}
    return out


def _arms_ran(cand: Candidates, *, hybrid: bool, rerank: bool) -> dict[str, Any]:
    """What a result says of the optional arms: whether the lessons briefed in full are in the reranker's
    order (not when a wider search replaced the one it ran on and its time was up), and why an arm that
    was asked for did not run, or not for every search. Said in the result rather than raised, because a briefing must never fail on one: it
    is then the full-text one, in the first stage's order."""
    out: dict[str, Any] = {"hybrid_unavailable": cand.note} if hybrid and cand.note else {}
    if rerank:
        note = cand.rerank_note
        out |= {"rerank": note is None or bool(cand.rerank_scores), **({"rerank_unavailable": note} if note else {})}
    return out


def governing(nodes: list[Node], repo: str, paths: set[str]) -> list[Node]:
    """Live lessons in this repo's view whose governed files include one of `paths`
    (repo-relative): the org's, and this repo's own."""
    repo_scope = f"repo:{repo}"
    out = []
    for n in nodes:
        if not n.files or n.status in RETIRED_STATUSES or n.scope not in ("org", repo_scope):
            continue
        globs = [g for g in n.files.split(",") if g.strip()]
        if any(path_matches(g, p) for g in globs for p in paths):
            out.append(n)
    return out


def unproven_watch(node_id: str) -> str:
    """What to say when a lesson governs files and no check has passed (#377). Drift reports
    such a lesson as never verified once git attributes a change to its files, so the
    pre-push gate goes red for a lesson just recorded, and CI's once a refreshed
    okl-drift.json (any verify or export writes one) is committed. Unsaid, that reads as okl breaking the build, and in one
    repo an agent cleared the lesson's files to get past it, dropping the watch it was for.
    The id is shell-quoted: `--id` is the caller's choice (CodeRabbit on #381)."""
    return (f"it governs files and no check has passed, so drift reports it as never verified "
            f"wherever git finds a commit to those files (the pre-push gate at once, CI's once a "
            f"refreshed okl-drift.json is committed), until one passes: "
            f"okl verify {shlex.quote(node_id)} --run \"<check>\" --expect \"<signal>\"")


def check_paths(store: Store, repo: str, paths: list[str]) -> dict[str, Any]:
    """The lessons that govern `paths` (repo-relative) in `repo`, in the shape check() returns,
    so every format renders it (#94): the question an agent asks before it reads or edits a
    file, where check() answers the one it asks before a task. They are found by the files a
    lesson names, not by words, so none is ranked out: every lesson governing the file is
    briefed. A path outside the repo, or one no lesson names, is answered with nothing, and
    `store_records` then says whether the store held anything to match against."""
    hits = sorted(governing(store.all_nodes(), repo, set(paths)), key=lambda n: n.id)
    buckets = _bucket_by_type(hits)
    _attach_catches(store, buckets["armed_gates"])
    out = _paths_answer(repo, paths, buckets)
    if out["match_count"] == 0:
        out["store_records"] = len(store.all_nodes())
    _attach_cover(out, store)
    _attach_built_on(out, store, f"repo:{repo}")
    return out


def built_on_retired(store: Store, node_ids: Iterable[str], repo_scope: str) -> dict[str, list[dict[str, Any]]]:
    """For each live lesson of `node_ids` that ENCODES a retired one, what it was built on: each retired
    lesson's id, title and status, and the live lesson that replaced it (#230). A lesson that also
    encodes a successor of the retired one has been linked to it, and is left out, as is that successor.

    Read from the retired lesson's status now, so undoing a wrong retirement clears it. A lesson of
    another repo is named by its id alone: its title is not this repo's to read."""
    wanted = set(node_ids)
    encodes: dict[str, set[str]] = {}
    for e in store.edges(["ENCODES"]):
        if e.src in wanted and e.src != e.dst:
            # A renamed lesson by the id it has now: a rename by okl 0.25.0 or older left the link on the
            # old id, and the same lesson under a new name read as a replaced one.
            encodes.setdefault(e.src, set()).add(_current_id(store, e.dst))
    ends = {i: store.get_node(i) for i in set(encodes).union(*encodes.values())}
    out: dict[str, list[dict[str, Any]]] = {}
    for src, bases in encodes.items():
        lesson = ends[src]
        if lesson is None or lesson.status in RETIRED_STATUSES:
            continue
        for base in sorted(bases):
            old = ends[base]
            if old is None or old.status not in RETIRED_STATUSES:
                continue
            after = _successors(store, old) if old.status == "superseded" else []
            if (bases | {src}) & {n.id for n in after}:     # linked to what replaced it, or itself what did
                continue
            by = after[-1] if after else None
            known = by is not None and by.status not in RETIRED_STATUSES and _in_scope(by, repo_scope, None)
            out.setdefault(src, []).append({
                "id": old.id, "title": old.title if _in_scope(old, repo_scope, None) else "",
                "status": old.status, "by": by.id if by is not None and known else None})
    return out


def _attach_built_on(out: dict[str, Any], store: Store, repo_scope: str) -> None:
    """Put `built_on_retired` on every record a result briefs, in full, as an action or on one line."""
    recs = [rec for key, value in out.items() if key in _BUILT_ON_LISTS and isinstance(value, list)
            for rec in value if isinstance(rec, dict) and rec.get("id")]
    found = built_on_retired(store, {rec["id"] for rec in recs}, repo_scope) if recs else {}
    for rec in recs:
        if rec["id"] in found:
            rec["built_on_retired"] = found[rec["id"]]


def _attach_cover(out: dict[str, Any], store: Store) -> None:
    """Put on each briefed record what its check is claimed to cover (#524), where a claim was
    made. A passing check says the rule was true of the code that existed; only a check that
    reads every file the rule applies to, new ones included, says anything about code written
    later, and the briefing showed the two alike. The client's proof mark reads this field, as
    it reads the stamp's: the claim is in the store, and a shared service's client has none."""
    claims = store.coverage_claims()
    if not claims:
        return
    for value in out.values():
        for rec in value if isinstance(value, list) else ():
            if isinstance(rec, dict) and rec.get("id") and "verified_by" in rec:
                cover = claimed_cover(claims, rec["id"], rec.get("verified_by"))
                if cover:
                    rec["covers"] = cover


def no_paths_answer(repo: str) -> dict[str, Any]:
    """check_paths' answer when every path asked about lies outside the repo, where no lesson can
    govern one. Built without a store, because a shared service refuses an empty list; so
    `store_records` is left out, there being no store read to count."""
    return _paths_answer(repo, [], _bucket_by_type([]))


def _paths_answer(repo: str, paths: list[str], buckets: dict[str, list[dict]]) -> dict[str, Any]:
    """A file briefing in check()'s shape, from its buckets."""
    total = sum(len(v) for k, v in buckets.items() if k != "stale_warnings")
    return {"repo": repo, "task": "", "paths": sorted(set(paths)), "match_count": total,
            "next_actions": _route_actions(buckets), "dropped_by_cutoff": 0,
            "weak_matches": 0, "hybrid": None, "decision": None, **buckets, "replaced": []}


def _attach_named(out: dict[str, Any], store: Store, buckets: dict[str, list[dict]], *, also: list[Node] | None,
                  near: list[Node] | None, index_scope: tuple[str, list[str] | None] | None) -> None:
    """Add the lists that name lessons by id without showing them, each when asked for: the
    tiered decision's second tier (REPORT §4y), the near misses (§4s) and the index (§4r)."""
    if also is not None:
        out["also_matched"] = [_also_entry(n) for n in also]
    if near is not None:
        out["near_misses"] = [{"id": n.id, "title": n.title} for n in near]
    if index_scope is not None:
        repo_scope, interests = index_scope
        briefed = {pub["id"] for recs in buckets.values() for pub in recs}
        out["index"] = sorted(
            ({"id": n.id, "title": n.title} for n in store.all_nodes()
             if n.id not in briefed and n.status not in RETIRED_STATUSES
             and _in_scope(n, repo_scope, interests)),
            key=lambda e: e["title"].lower())


@functools.lru_cache(maxsize=4096)
def _words_in(text: str, stemmed: bool) -> frozenset[str]:
    """decide.words, cached: the floor asks it of every live record for every subject word.
    `stemmed` is part of the key because decide.words reads the setting when called."""
    return frozenset(decide.words(text))


def _matched_terms(terms: list[str], n: Node) -> list[str]:
    """The task's lower-cased subject words that occur whole in the record's prose.

    Whole-word, with letters and digits as word characters, which is how the FTS5 tokenizer
    splits text: `OKL_DATABASE_URL` is three words to both. A word matches another form of
    itself when the index stems (decide.keys): a lesson the search found by "migration" for
    "migrations" shares that word, rather than being counted weak (REPORT §4ad).
    """
    have = _words_in(" ".join(x or "" for x in (n.title, n.symptom, n.aliases, n.body, n.fix, n.tags)),
                     decide.stemmed())
    k = decide.keys(terms)
    return [t for t in terms if k[t] in have]


def _distinct(words: list[str]) -> int:
    """How many words `words` are as okl matches them: two forms of one stem are one word, as the
    line counts them (decide.score), so "migrate" and "migrations" are not two (review on #309)."""
    return len(set(decide.keys(words).values()))


def _in_subject(words: list[str], n: Node) -> bool:
    """Whether any of `words` occurs whole in the record's title or symptom, or is one of
    its one-word aliases (the union of _subject_words and _alias_words).

    Title and symptom say what a lesson is about and when it applies. An alias is a phrase
    in a developer's words, so its common words are not the subject: when any alias word
    counted, "throttle search" made the rate-limit decision on-subject for every prompt
    that said "search", and a short prompt was answered with twelve records again
    (REPORT §4p, first pass). A one-word alias ("PKCE", "I001", "throttling") is the
    subject when the task says that word; longer aliases count toward the two shared
    words the floor asks for, through _matched_terms.
    """
    return bool(_subject_words(words, n) or _alias_words(words, n))


def _subject_words(words: list[str], n: Node) -> list[str]:
    """The words among `words` that occur whole in the record's title or symptom."""
    have = _words_in(f"{n.title or ''} {n_symptom(n)}", decide.stemmed())
    k = decide.keys(words)
    return [w for w in words if k[w] in have]


def _alias_words(words: list[str], n: Node) -> list[str]:
    """The words among `words` that are one of the record's one-word aliases (by stem, when the
    index stems; an alias with punctuation in it is never one word)."""
    single = {a.strip().lower() for a in (n.aliases or "").split(";") if a.strip() and " " not in a.strip()}
    ka = decide.keys(a for a in single if a.isalnum())
    aliases = {ka.get(a, a) for a in single}
    k = decide.keys(words)
    return [w for w in words if k[w] in aliases]


def _subject_admits(words: list[str], n: Node, is_common: Callable[[str], bool]) -> bool:
    """The one-word rule: a word in the record's title or symptom, or a one-word alias, says
    the record is on the task's subject. With COMMON_WORD_SHARE set, a title or symptom word
    counts only when it is specific enough, in at most that share of the store's live records,
    because "doc" or "update" in a title names no subject (REPORT §4v); an alias is a deliberate
    choice and counts regardless."""
    if _alias_words(words, n):
        return True
    subject = _subject_words(words, n)
    if COMMON_WORD_SHARE is None:
        return bool(subject)
    return any(not is_common(w) for w in subject)


def n_symptom(n: Node) -> str:
    """The record's symptom, or '' when it has none."""
    return n.symptom or ""


def _apply_floor(store: Store, hits: list[Node], terms: list[str],
                 cand: Candidates | None = None,
                 ) -> tuple[list[Node], dict[str, list[str]], int]:
    """Keep the hits that share enough subject words with the task; count the rest.

    The floor is two words, or one when the task has only one, or one that appears in the
    record's title or symptom, or is one of its one-word aliases: those say what the
    lesson is about, when it applies and what a developer calls it, so a task using that
    word is on its subject ("add an endpoint that sets a
    price" reaches the price-tamper lesson through "price" in its symptom). A hit
    below the floor still stays when it links one step to a hit above it (a Gate that
    CATCHES a matched Defect, a Decision that SUPERSEDES one): the link is the relevance,
    not the words. A hit the semantic arm scored at or above semantic.SUBJECT_SIMILARITY
    is on the subject by meaning, whatever words it shares; a hit only that arm found is on
    the subject only by meaning (or, with SEMANTIC_WORD_FLOOR set, by sharing that many
    subject words, §4u), never by one word in its subject, because that rule belongs to the
    full-text candidates and a wider fused window must not admit the one-word matches the
    full-text search would never have reached (#258, REPORT §4q first pass). Returns the
    kept hits in rank order,
    each hit's matched words by id, and how many were left out.
    """
    words = [t.lower() for t in terms]
    # A one-word task keeps §4n's rule: its word is the whole subject and admits on its own,
    # common or not. §4v's common-word weighting covers the one-word match inside a longer
    # task only; no probe prompt has one subject word, so extending it is unmeasured (#282).
    floor = 2 if _distinct(words) >= 2 else 1
    near = cand.scores if cand else {}
    lexical = cand.lexical if cand else frozenset(n.id for n in hits)
    matched = {n.id: _matched_terms(words, n) for n in hits}
    share = COMMON_WORD_SHARE
    is_common = _common_word_test(store, share) if share is not None else (lambda _w: False)
    strong = {n.id for n in hits
              if near.get(n.id, 0.0) >= semantic.SUBJECT_SIMILARITY
              or (n.id in lexical and (_distinct(matched[n.id]) >= floor
                                       or bool(matched[n.id]) and _subject_admits(matched[n.id], n, is_common)))
              or (n.id not in lexical and SEMANTIC_WORD_FLOOR is not None
                  and _distinct(matched[n.id]) >= max(SEMANTIC_WORD_FLOOR, floor))}
    if not strong:
        # No hit to link to, so no neighbour lookup can rescue one (review on #259).
        return [], matched, len(hits)
    kept = [n for n in hits
            if n.id in strong or any(m.id in strong for (_e, m) in store.neighbors(n.id))]
    return kept, matched, len(hits) - len(kept)


def _common_word_test(store: Store, share: float) -> Callable[[str], bool]:
    """Whether a word is too common to name a subject on its own: in more than
    COMMON_WORD_MIN_RECORDS of the store's live records and in more than `share` of them
    (COMMON_WORD_SHARE; 0 makes every word past the minimum common), counted once per word
    per call (§4v). A scan of the store, a few milliseconds at a
    few hundred records; a count from the full-text index is the version for a large store."""
    live = [m for m in store.all_nodes() if m.status not in RETIRED_STATUSES]
    total = max(len(live), 1)
    seen: dict[str, bool] = {}

    def is_common(word: str) -> bool:
        if word not in seen:
            count = sum(1 for m in live if _matched_terms([word], m))
            seen[word] = count > COMMON_WORD_MIN_RECORDS and count / total > share
        return seen[word]
    return is_common


def _live_hits(store: Store, task: str, limit: int, repo_scope: str,
               interests: list[str] | None, *, hybrid: str | None = None, rerank: bool = False,
               until: float = math.inf) -> tuple[list[Node], list[dict[str, Any]], bool, Candidates]:
    """Steps 1 and 2 without retired lessons, the pointers for the replaced ones, whether
    the search was exhausted (returned fewer rows than the window asked for), and the
    Candidates the floor needs (each one's semantic score, which arm found it).

    Obsolete lessons, and superseded ones whose live replacement this repo can see, leave
    BEFORE the cut, so they never take a live lesson's slot (okl review R2); check never
    read SUPERSEDES, so a replaced lesson was briefed beside its successor. A superseded
    lesson with no such replacement stays briefed: dropping it would leave nothing. The
    search widens by as many as were left out, so they do not use up its window either.
    """
    # The search runs on the task's subject words, never on an empty query: the store
    # turns an empty query into a substring match on "" that returns every record.
    if not briefing_terms(task):
        # Nothing to search on, so neither arm ran; when the semantic arm was asked for, the
        # result must not report it as on (review on #267).
        note = NO_SUBJECT
        return [], [], True, Candidates([], {}, frozenset(), note if hybrid else None, True,
                                        rerank_note=note if rerank else None)
    fetch = limit * FETCH_MULTIPLIER
    for _ in range(3):
        cand = ranked_candidates(store, task, fetch, hybrid, rerank=rerank, until=until)
        found = cand.nodes
        live: list[Node] = []
        replaced: list[dict[str, Any]] = []
        left_out = 0
        for n in (m for m in found if _in_scope(m, repo_scope, interests)):
            to = (_live_replacement(store, n, repo_scope, interests)
                  if n.status == "superseded" else None)
            if n.status == "obsolete" or to is not None:
                left_out += 1
                if to is not None:
                    replaced.append({"id": n.id, "title": n.title, "by": to.id,
                                     "by_title": to.title})
                continue
            live.append(n)
        if not left_out or cand.short:
            break
        fetch += left_out
    # Exhaustion is judged against the window the last search asked for, not the wider one
    # the loop may have set after it (review on #259); with the semantic arm on, both arms
    # must have come up short.
    return live, replaced, cand.short, cand


RRF_K = 60          # the constant of reciprocal-rank fusion; 60 is the value its paper used
LINEAR_ALPHA = 0.5  # the convex combination's weight on the full-text arm


@dataclass(frozen=True)
class Candidates:
    """Step 1's output: the candidates in order, the cosine of each one the semantic arm
    scored, the ids the full-text search returned (`lexical`), why the semantic arm did not
    run when it was asked for, and whether both arms returned fewer than asked."""

    nodes: list[Node]
    scores: dict[str, float]
    lexical: frozenset[str]
    note: str | None
    short: bool
    rerank_scores: dict[str, float] = field(default_factory=dict)   # by id, when the reranker ran
    rerank_note: str | None = None                                  # why it did not, when asked for


def ranked_candidates(store: Store, task: str, fetch: int, hybrid: str | None,
                      *, rerank: bool = False, until: float = math.inf) -> Candidates:
    """Step 1: the `fetch` best candidates for `task`, best first.

    Full-text alone when `hybrid` is None. Otherwise the nearest `fetch` records by the
    local embedding join the list and the two orders are fused: "rrf" sums reciprocal
    ranks (unsupervised, the ADR's named default); "linear" is a convex combination of a
    rank-normalised full-text score and the min-max-normalised cosine, the family Bruch,
    Gai and Ingber (TOIS 2023) found to beat RRF once its one weight is tuned. Returns the
    candidates, each one's cosine where the semantic arm scored it, why that arm did not
    run when it was asked for, and whether both arms returned fewer than asked (the
    exhaustion signal the caller widens on).

    With `rerank`, a local cross-encoder reads the task against each of the first
    `rerank_stage.RERANK_POOL` candidates and reorders them (REPORT §4t); the rest keep
    their first-stage order behind them. After `until` (a time.monotonic() reading) it does not run.
    """
    query = " ".join(briefing_terms(task))
    found = store.search(query, limit=fetch) if query else []
    lexical = frozenset(n.id for n in found)
    if not hybrid:
        return _reranked(Candidates(found, {}, lexical, None, len(found) < fetch), task, rerank, until)
    try:
        nearest = semantic.search(store, task, limit=fetch)
    except semantic.SemanticUnavailableError as e:
        return _reranked(Candidates(found, {}, lexical, str(e), len(found) < fetch), task, rerank, until)
    fused = _fuse(store, found, nearest, hybrid)
    return _reranked(Candidates(fused, dict(nearest), lexical, None, len(found) < fetch and len(nearest) < fetch),
                     task, rerank, until)


def _reranked(cand: Candidates, task: str, rerank: bool, until: float) -> Candidates:
    """The candidates with the cross-encoder's order over their head when `rerank` (§4t);
    unchanged, with the reason recorded, when it was asked for and cannot run here or `until` has
    passed. Looked at before each run: one piece can search again, wider, several times."""
    if not rerank:
        return cand
    if time.monotonic() >= until:
        return replace(cand, rerank_note=RERANK_LATE)
    try:
        nodes, scores = rerank_stage.rerank(task, cand.nodes)
    except rerank_stage.RerankUnavailableError as e:
        return replace(cand, rerank_note=str(e))
    return replace(cand, nodes=nodes, rerank_scores=scores)


def _fuse(store: Store, fts: list[Node], nearest: list[tuple[str, float]], method: str) -> list[Node]:
    """One order from two: see ranked_candidates. A record only the semantic arm found is
    fetched by id; one the store no longer holds is dropped."""
    by_id = {n.id: n for n in fts}
    for node_id, _ in nearest:
        if node_id not in by_id:
            n = store.get_node(node_id)
            if n is not None:
                by_id[node_id] = n
    nearest = [(i, sc) for i, sc in nearest if i in by_id]
    score: dict[str, float] = dict.fromkeys(by_id, 0.0)
    if method == "linear":
        for rank, n in enumerate(fts):
            score[n.id] += LINEAR_ALPHA * (1 - rank / len(fts))
        if nearest:
            lo, hi = min(sc for _, sc in nearest), max(sc for _, sc in nearest)
            for node_id, sc in nearest:
                # Min-max over the semantic list; when every cosine ties the range is zero and
                # the raw cosine stands in, or a semantic-only candidate would weigh nothing
                # and fall off the cut (review on #267).
                score[node_id] += (1 - LINEAR_ALPHA) * (sc if hi == lo else (sc - lo) / (hi - lo))
    elif method == "rrf":
        for rank, n in enumerate(fts):
            score[n.id] += 1 / (RRF_K + rank + 1)
        for rank, (node_id, _) in enumerate(nearest):
            score[node_id] += 1 / (RRF_K + rank + 1)
    else:
        raise ValueError(f"hybrid must be 'rrf' or 'linear', not {method!r}")
    return sorted(by_id.values(), key=lambda n: -score[n.id])


def _live_replacement(store: Store, n: Node, repo_scope: str,
                      interests: list[str] | None) -> Node | None:
    """The live lesson that replaces a superseded one, through any chain of replacements,
    if this repo may see it; otherwise None.

    """
    after = _successors(store, n)
    last = after[-1] if after else None
    if last is None or last.status in RETIRED_STATUSES or not _in_scope(last, repo_scope, interests):
        return None
    return last


def _successors(store: Store, n: Node) -> list[Node]:
    """The lessons that replaced `n`, in order: its replacement, that one's own where it was replaced
    too, and so on, at most eight.

    A replacement is the one the latest retirement named: the log keeps their order,
    and edges do not (a second --by left the pointer on the first). The SUPERSEDES edges
    are the fallback for data written before the log, taken in a fixed order.
    """
    seen = {n.id}
    out: list[Node] = []
    cur = n
    for _ in range(8):
        named = [r.by for r in store.retirements(cur.id) if r.kind == "superseded" and r.by]
        edges = sorted(m.id for (e, m) in store.neighbors(cur.id, rels=["SUPERSEDES"])
                       if e.dst == cur.id)
        by = named[-1] if named else (edges[0] if edges else None)
        nxt = store.get_node(by) if by and by not in seen else None
        if nxt is None:
            break
        out.append(nxt)
        if nxt.status != "superseded":
            break
        seen.add(nxt.id)
        cur = nxt
    return out


def _floor_widened(store: Store, query: str, limit: int, repo_scope: str, interests: list[str] | None, *,
                   hybrid: str | None, rerank: bool, until: float = math.inf,
                   first: tuple[list[Node], list[dict[str, Any]], bool, Candidates],
                   ) -> tuple[list[Node], list[Node], dict[str, list[str]], int, list[dict[str, Any]], Candidates]:
    """The floor over the first window, widened while it leaves fewer than `limit`: the
    candidates seen, the records kept, each one's matched words, the weak count, the
    replaced pointers and the last window's Candidates.

    The floor can empty a full window: when every fetched record was weak, a qualifying
    one ranked just past the window would read as "no close match". Widen the fetch,
    bounded, while the window was full and the floor left fewer than the limit
    (review on #259; the same shape as the retired-lesson widening in _live_hits).
    """
    hits, replaced, exhausted, cand = first
    candidates = hits
    hits, matched, weak = _apply_floor(store, hits, briefing_terms(query), cand)
    window = limit
    while len(hits) < limit and not exhausted and window < limit * 27:
        window *= 3
        candidates, replaced, exhausted, cand = _live_hits(store, query, window, repo_scope, interests,
                                                           hybrid=hybrid, rerank=rerank, until=until)
        hits, matched, weak = _apply_floor(store, candidates, briefing_terms(query), cand)
    return candidates, hits, matched, weak, replaced, cand


# The lesson types triggers are written for (the advice the seed packs carry them on).
TRIGGER_TYPES = frozenset({"Rule", "Defect", "Gate", "Decision"})


def bundled_seed_dir() -> Path:
    """Where the shipped seed packs live: the repo's seed/ in a checkout, or inside the
    installed package. Checked in that order so a clone exercises its own files."""
    repo_seed = Path(__file__).resolve().parent.parent.parent / "seed"
    return repo_seed if repo_seed.exists() else Path(__file__).resolve().parent / "seed"


@functools.cache
def bundled_packs() -> frozenset[str]:
    """The bundled packs' names, the `<pack>` in the `seed:<pack>:<key>` ids `okl seed` gives."""
    return frozenset(f.stem for f in bundled_seed_dir().glob("*.json"))


# Bundled packs renamed since a store may have been seeded, old name -> current name (#379).
# b28bf64 renamed ten when it took project identities off the public surface, keeping every
# record's key, so a store seeded before it holds `seed:<old name>:<key>` ids that `okl seed
# --refresh` could not find and a re-seed stored a second time. Each old name is written as its
# sha256, so this map does not put back the names that commit removed: current_pack() hashes
# the name it reads from an id and looks that up. Add a rename here when a pack is renamed.
PACK_RENAMES: dict[str, str] = {
    "2537bc2a741f3238b1e2024e7fb416898c3c589322828f8fc55c16176e4512b9": "dotnet-canon",
    "891389c1e9a0d3e8f7ca9ca5533b56eddd0fb67df45b02b3e944eae540f49d29": "dotnet-decisions",
    "9dca98f3a749cbfd995e2bc23cf119cba120d66c49f7ba236c2a27e963f36fb4": "dotnet-defects",
    "f6ef38dd63cc7179190cca0191ac2bf61626590f48c27fa5f5f6517819fe5f3e": "dotnet-review-surfaces",
    "d7d7d3ae76eb712cc4e922a50fbccfbb38dcb20cba38ec15450f273653763720": "frontend-canon",
    "1add6a3b13b4ce7510dbe9e276317e1e558d3c748bb51715b73152a2b8bf8d96": "geospatial-deeptime-defects",
    "0130604b40df44d95c39da91299cb2174a46decf48cffac8996d5ab7de6ea468": "geospatial-defects",
    "8734c888f76cd4d0d7c5d67a0d48d50b3714023d723135193a2ad2675e1119ee": "geospatial-enforcement-defects",
    "531e11b6ad763de0d2d215b8311775b1c151c1bcbae997a2673a28c54f32f670": "geospatial-eval-defects",
    "4015214610a69829afa4579a461b39ac0556a19b3313beb9c5f383fe98446f3a": "rag-defects",
}


def current_pack(pack: str) -> str:
    """The name pack `pack` has now: the one it was renamed to, or itself (#379)."""
    return PACK_RENAMES.get(hashlib.sha256(pack.encode("utf-8")).hexdigest(), pack)


def from_bundled_pack(node_id: str, bundled: frozenset[str]) -> bool:
    """Whether a record id is a bundled pack's, under the pack's name now or an old one (#379)."""
    parts = node_id.split(":")
    return len(parts) >= 3 and parts[0] == "seed" and current_pack(parts[1]) in bundled


def lessons_without_triggers(nodes: list[Node]) -> list[Node]:
    """The store's own live advice lessons that carry no triggers. The calibrated decision reads
    triggers, and on a real store it found 3 of the 55 applying recorded lessons without them
    (REPORT §4x). A bundled pack's lessons are left out, since the bundled packs ship their
    own (a store seeded before they did is told by packs_without_triggers); a team's own pack
    is the team's to give triggers, so its lessons count (review on #298)."""
    bundled = bundled_packs()
    return [n for n in nodes if n.status not in RETIRED_STATUSES and n.type in TRIGGER_TYPES
            and not from_bundled_pack(n.id, bundled) and not n.triggers]


def _calibrated(store: Store, hits: list[Node], query: str, limit: int, *,
                meaning: dict[str, float] | None = None, words: list[Node] | None = None,
                memo: dict[str, Any] | None = None,
                ) -> tuple[list[Node], dict[str, list[str]], int, int, list[str], int]:
    """The calibrated decision (decide.py) in place of the floor and its widening: what clears
    the line, best first; each record's shared words; how many fell below the line; the limit
    the cutoff then applies (at most CALIBRATED_CAP); the packs that predate triggers; and how
    many of the store's own lessons have none. With `meaning` from the warm model, the score
    and the line are §4z's, and the count below the line is of `words`, the full-text
    candidates: the model's own neighbours are scored too, and counting them told the person
    that up to 36 more lessons shared too little of the task's subject (review on #300). `memo`
    keeps the live lessons and their rarity for the next piece of the same task."""
    if memo is None or "live" not in memo:
        live = [n for n in store.all_nodes() if n.status not in RETIRED_STATUSES]
        found = (live, decide.Rarity(live), _packs_without_triggers(live), len(lessons_without_triggers(live)))
        if memo is not None:
            memo["live"] = found
    live_all, rarity, packs, untriggered = memo["live"] if memo is not None else found
    if meaning:
        kept, matched, _weak = decide.select(hits, briefing_terms(query), rarity,
                                             meaning=meaning, weight=warm.WEIGHT, line=warm.LINE)
        shown = {n.id for n in kept}
        weak = sum(1 for n in (hits if words is None else words) if n.id not in shown)
    else:
        kept, matched, weak = decide.select(hits, briefing_terms(query), rarity)
    return kept, matched, weak, min(limit, decide.CALIBRATED_CAP), packs, untriggered


def _prime_warm(texts: list[str], limit_s: float) -> None:
    """warm.prime, from where check()'s `warm` argument hides the module."""
    warm.prime(texts, limit_s)


def _unprime_warm(texts: list[str]) -> None:
    """warm.unprime, from where check()'s `warm` argument hides the module."""
    warm.unprime(texts)


def _hold_warm(texts: list[str], error: warm.WarmUnavailableError) -> None:
    """warm.hold, from where check()'s `warm` argument hides the module."""
    warm.hold(texts, error)


def _refresh_hybrid(store: Store, hybrid: str | None, texts: list[str], until: float) -> int:
    """Before a hybrid briefing searches: embed the records its index lacks (semantic.refresh), until
    `until`; how many are left. Nothing for a prompt that names no subject, which searches nothing. A
    model that cannot run is not said here: the search raises the same reason."""
    if not hybrid or not any(briefing_terms(t) for t in texts):
        return 0
    try:
        return semantic.refresh(store, until)
    except semantic.SemanticUnavailableError:
        return 0


def _refresh_warm(store: Store, deadline_s: float, *, on: bool,
                  auto: bool) -> tuple[int, warm.WarmUnavailableError | None]:
    """Before a briefing asks the warm model: embed the lessons recorded or changed since this
    store's vectors were made (warm.refresh). Returns how many are still not, for the briefing to
    say, and why a model that runs did not answer. Embeds only on a local store: one reader writing a
    shared store's vectors would start the model for everyone who reads it (_warm_candidates). On any
    other the lessons are counted, as semantic.refresh counts them: the search passed for one of the
    whole store, and only `okl doctor` said it was not (#635)."""
    if not _warm_ready(store, on=on, auto=auto):
        return 0, None
    if not store.briefings_embed:
        return len(warm.stale(store)[0]), None
    return warm.refresh(store, deadline_s)


def _warm_gate(setting: bool | None, decision: str) -> dict[str, bool]:
    """The `on` and `auto` a briefing's `warm` setting and decision give _refresh_warm, _warm_ready
    and _warm_candidates, in one place: `okl doctor` says what a briefing's refresh does, and its
    copy of this test could drift from theirs unseen (the lesson review on #636)."""
    return {"on": setting is not False and decision != "floor", "auto": setting is None}


def warm_refreshes(store: Store, *, on: bool, auto: bool) -> bool:
    """Whether a briefing embeds this store's lessons recorded since its warm index (_refresh_warm),
    for `okl doctor` to say so only where it does."""
    return store.briefings_embed and _warm_ready(store, on=on, auto=auto)


def _warm_opted_in(store: Store) -> bool:
    """Whether a store opted in to the warm model when nothing set it: a local store `okl warm
    index` embedded, and not stopped with `okl warm stop` (_warm_candidates)."""
    return not warm.stopped() and store.local and store.has_embeddings(warm.MODEL_ID)


def _warm_ready(store: Store, *, on: bool, auto: bool) -> bool:
    """Whether _warm_candidates will ask the warm model, so its pieces can be embedded ahead. Not for a
    store with no warm vectors, even with the model asked for: cosines() refuses before it reads a
    piece's vector, and the call that embedded them was wasted (the sweep before 0.23.0, #594)."""
    if not on:
        return False
    if auto:
        return _warm_opted_in(store) and warm.installed()
    return store.has_embeddings(warm.MODEL_ID)


def _warm_candidates(store: Store, query: str, hits: list[Node], repo_scope: str, interests: list[str] | None,
                     *, on: bool, auto: bool = False,
                     ) -> tuple[dict[str, float], list[Node], warm.WarmUnavailableError | None]:
    """With the warm model on and answering: each lesson's best cosine with the prompt, and the
    candidates with the model's own nearest added (REPORT §4z). Otherwise no scores, the
    candidates as they were, and why (None when it was not asked for or there is no subject).

    With `auto` (nothing set it), only a local store whose lessons `okl warm index` has embedded
    has opted in, and `okl warm stop` keeps it off; otherwise nothing is said. A shared store
    does not count: one person indexing it would start the model for everyone who reads it. An
    opted-in store on a machine without the extra says so, since an upgrade can drop the extra
    (review on #300)."""
    if not on or not briefing_terms(query):
        return {}, hits, None
    if auto and not _warm_opted_in(store):
        return {}, hits, None
    if auto and not warm.installed():
        return {}, hits, warm.WarmUnavailableError(
            "this store's lessons are indexed for the warm model, but its extra is not installed "
            f"here: pip install '{warm.EXTRA}', or set \"warm\": false")
    try:
        meaning = warm.cosines(store, query)
    except warm.WarmUnavailableError as e:
        return {}, hits, e
    seen = {n.id for n in hits}
    near = warm.nearest(store, meaning, lambda n: _in_scope(n, repo_scope, interests))
    return meaning, hits + [n for n in near if n.id not in seen], None


def _also_matched(store: Store, query: str, limit: int, repo_scope: str, interests: list[str] | None, *,
                  hybrid: str | None, rerank: bool, until: float = math.inf,
                  first: tuple[list[Node], list[dict[str, Any]], bool, Candidates],
                  overflow: list[Node], shown: set[str]) -> tuple[list[Node], list[str], str | None]:
    """The tiered decision's second tier: what cleared the calibrated line past its cap, then
    what the floor keeps, each once and not already shown, at most `limit`; the ids of the
    rest, which the cutoff left out; and why the reranker did not run for the last search, if it did not. On real prompts the line alone left out most of the lessons that applied, and
    nearly all of them were among the floor's (REPORT §4x, §4y).

    The floor is asked for `limit` beyond what is shown, so the lessons shown in full never use
    up the second tier's places: a `--limit 3` whose three shown lessons were the floor's first
    three named nothing else (review on #299)."""
    _cands, kept, _matched, _weak, _replaced, cand = _floor_widened(
        store, query, limit + len(shown), repo_scope, interests, hybrid=hybrid, rerank=rerank, until=until, first=first)
    seen = set(shown)
    also = []
    for n in (*overflow, *kept):
        if n.id not in seen:
            seen.add(n.id)
            also.append(n)
    return also[:limit], [n.id for n in also[limit:]], cand.rerank_note


# The most characters of a lesson's fix its one line in the second tier carries.
ALSO_FIX_CHARS = 160


STANDING_CAP = 10   # the size REPORT §4am measured


def add_standing(result: dict[str, Any], lessons: list[Node], repo: str) -> int:
    """Add this repo's standing lessons to a task briefing, one line each, and return how many.

    A few lessons are needed on change after change. Found by the task's words, each competes
    with every other lesson on every prompt and is often left out. Named on every task, the ten
    most needed on earlier work lifted reach on later work (REPORT §4am, model-judged; its
    figures stay in that section until audited). The repo chooses them (`okl standing`). A lesson the briefing already names
    is not repeated, nor is a retired one or one outside this repo's view; a file briefing gets
    none, since it repeats on every read, and neither does a prompt the harness wrote, which
    briefs nothing (CodeRabbit sweep 7). Named in the one-line form `also_matched` uses."""
    if result.get("paths") is not None or result.get("skipped") == "harness":
        return 0
    named = set(briefed_ids(result)) | {e.get("id") for e in result.get("also_matched") or []}
    named |= {a.get("id") for a in result.get("next_actions") or []}
    out: list[dict[str, Any]] = []
    for n in lessons:
        if len(out) >= STANDING_CAP:
            break
        if n.id in named or n.status in RETIRED_STATUSES or n.scope not in ("org", f"repo:{repo}"):
            continue
        out.append(_also_entry(n))
        named.add(n.id)
    if out:
        result["standing"] = out
    return len(out)


def _also_entry(n: Node) -> dict[str, Any]:
    """A lesson in the second tier: id, type, title, and the first sentence of its fix, cut at
    a word to ALSO_FIX_CHARS, so the line says what to do and `okl show <id>` has the rest.

    A withdrawn record or a retired identifier is a warning, never an action: it carries what
    to avoid instead of a fix, as the full briefing routes it (review on #299)."""
    stale = {"stale": True} if n.is_stale() else {}   # past its TTL: marked, as in the full briefing
    avoid = _avoid_kind(n)
    if avoid:
        return {"id": n.id, "type": n.type, "title": n.title, "fix": "", "avoid": avoid, **stale}
    fix = re.split(r"(?<=[.!?])\s", (n.fix or "").strip(), maxsplit=1)[0]
    if len(fix) > ALSO_FIX_CHARS:
        fix = fix[:ALSO_FIX_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    # What the client's proof mark reads (#222): a second-tier line said nothing about whether
    # any check backed it. Not the governed files: drift's verdict costs a git call per entry on
    # every prompt, and the one-line tier stays without drift marks (review of #316).
    proof = {"verified_at": n.verified_at, "verified_by": n.verified_by,
             "verified_commit": n.verified_commit}
    return {"id": n.id, "type": n.type, "title": n.title, "fix": fix, **proof, **stale}


def _avoid_kind(n: Node) -> str:
    """'retracted' for a withdrawn record of any type, 'retired identifier' for a Tombstone, and
    '' for guidance, the split _bucket_by_type makes."""
    if n.type == "Retraction" or n.status == "retracted":
        return "retracted"
    return "retired identifier" if n.type == "Tombstone" else ""


def _packs_without_triggers(live: list[Node]) -> list[str]:
    """The packs (by the `seed:<pack>:<key>` ids `okl seed` gives, under the name each has now)
    none of whose live lessons here carry triggers. The calibrated decision reads triggers, and
    a store seeded before the packs carried them briefs those lessons worse until `okl seed
    --refresh` brings them in."""
    seen: dict[str, bool] = {}
    for n in live:
        parts = n.id.split(":")
        if len(parts) >= 3 and parts[0] == "seed" and n.type != "Vocabulary":
            pack = current_pack(parts[1])
            seen[pack] = seen.get(pack, False) or bool(n.triggers)
    return sorted(pack for pack, any_triggers in seen.items() if not any_triggers)


def _bucket_by_type(hits: list[Node]) -> dict[str, list[dict]]:
    """Step 3 — sort matched records into the buckets a briefing is organised around.

    A record can land in stale_warnings AND its type bucket. Staleness demotes a record,
    it does not hide it: the reader still sees the content and is told not to trust it
    blindly. Deleting or withholding it would destroy the fact that it was once true.
    """
    buckets: dict[str, list[dict]] = {
        "armed_gates": [], "relevant_defects": [], "live_retractions": [],
        "in_scope_tombstones": [], "threat_prior_art": [], "rules": [],
        "vocabulary": [], "decisions": [], "context": [], "stale_warnings": [],
    }
    for n in hits:
        pub = _node_public(n)
        if n.is_stale():
            buckets["stale_warnings"].append(pub)
        if n.type == "Retraction" or n.status == "retracted":
            # A withdrawn record of ANY type is a retraction, never live guidance. Only a
            # retracted Claim used to land here, so a Decision withdrawn in #122 was still
            # briefed under "made on purpose; do not silently reverse".
            buckets["live_retractions"].append(pub)
        elif n.type == "Gate":
            buckets["armed_gates"].append(pub)
        elif n.type == "Defect":
            buckets["relevant_defects"].append(pub)
        elif n.type == "Tombstone":
            buckets["in_scope_tombstones"].append(pub)
        elif n.type == "PriorArt" and (n.status == "live" or (n.body and "THREAT" in n.body)):
            buckets["threat_prior_art"].append(pub)
        elif n.type == "Rule":
            buckets["rules"].append(pub)
        elif n.type == "Vocabulary":
            buckets["vocabulary"].append(pub)
        elif n.type == "Decision":
            buckets["decisions"].append(pub)
        else:
            # Everything else that won a top-k slot (a live Claim, an Entity, prior art that
            # is not a threat) is still shown. These types had no bucket: they took a slot
            # and vanished, uncounted, so a Decision matching the task by its own title never
            # reached the agent (found by a docs audit, 2026-09-29).
            buckets["context"].append(pub)
    return buckets


def _attach_catches(store: Store, gates: list[dict]) -> None:
    """Name, on each gate, the defect it prevents — by following its CATCHES edge.

    "Run this check" is an order; "run this check, it catches THIS bug" is a reason, and
    a reason is what survives contact with someone in a hurry. Mutates in place because
    the gate dicts are already the objects the briefing will render.
    """
    for g in gates:
        why = {n.title for (_e, n) in store.neighbors(g["id"], rels=["CATCHES"])
               if n.type == "Defect"}
        g["catches"] = sorted(why)


def _route_actions(buckets: dict[str, list[dict]]) -> list[dict]:
    """Step 4 — turn matched records into an ordered list of imperatives.

    The briefing leads with this. An agent handed context decides what to do with it; an
    agent handed "FIX x, ARM y, AVOID z" has already been told. Order is deliberate:
    gates first (cheapest to act on), then fixes, then the two prohibitions.
    """
    # `id` and `cause` let the briefing name each record once: the action line carries
    # everything the record's section entry used to repeat (see render_check_for_agent).
    actions: list[dict] = [
        {"kind": "arm_gate", "target": g["title"], "id": g.get("id"), "cause": g.get("body"), "stale": g.get("stale"),
         "symptom": g.get("symptom"), "why": g.get("catches") or None,
         "how": g.get("fix") or "run this gate before you finish the task"}
        for g in buckets["armed_gates"]
    ]
    actions += [
        {"kind": "apply_fix", "target": d["title"], "id": d.get("id"), "cause": d.get("body"), "stale": d.get("stale"),
         "symptom": d.get("symptom"), "how": d["fix"]}
        for d in buckets["relevant_defects"] + buckets["rules"] if d.get("fix")
    ]
    actions += [
        {"kind": "avoid_retracted", "target": r["title"], "id": r.get("id"), "cause": r.get("body"), "stale": r.get("stale"),
         "how": "do not restate this as fact; it was retracted"}
        for r in buckets["live_retractions"]
    ]
    actions += [
        {"kind": "avoid_identifier", "target": t["title"], "id": t.get("id"), "cause": t.get("body"), "stale": t.get("stale"),
         "how": "do not reintroduce this retired identifier"}
        for t in buckets["in_scope_tombstones"]
    ]
    return actions


def record(store: Store, *, type: str, title: str, scope: str, repo: str | None = None,
           body: str | None = None, status: str | None = None, found_by: str | None = None,
           ttl_days: int | None = None, owner: str | None = None,
           files: str | None = None, symptom: str | None = None,
           applies_to: str | None = None, fix: str | None = None,
           tags: str | None = None, aliases: str | None = None, triggers: Any = None,
           verified: bool = False, id: str | None = None,
           keep_verification: bool = False, replace: bool = False,
           supersedes: str | None = None,
           ) -> str:
    """Create a node. `scope` is 'org' (meant for every repo) or 'repo:<name>'.

    The scope decision is the curation gate: only world-facts (prior art, API
    contracts, data-source gotchas, vocabulary) should be 'org'. Repo-specific
    quirks stay 'repo:<name>' and never leak into another repo's `check`.

    `files` is a comma-separated list of path globs the node governs; setting it
    enrolls the node in the source-vs-spec drift detector (see drift.py).
    `symptom`/`fix` populate the Symptom→Cause→Fix schema (cause lives in `body`)
    so `check` can surface "if you see X, it's Y, do Z" instead of prose.
    `aliases` is a "; "-separated list of the phrases a developer uses when the lesson
    bites ("logged out on refresh; session lost"); it is indexed with the symptom, its words
    count toward the relevance floor, and a one-word alias matched whole counts as the
    record's subject (#258).
    `triggers` are whole phrasings of the moments the lesson applies, one per line (or a
    list): the tasks, symptoms and other words a developer would use before knowing the lesson
    exists. They are indexed in their own column and read by the calibrated decision (#291).
    `tags` is a comma-separated subject list from the controlled vocabulary
    (store.KNOWN_TAGS); repos declare interest tags so `check` can filter by subject.

    `keep_verification` is for re-importing a lesson the store already holds (`okl seed`).
    Verification is about the code, not the lesson's wording, so the existing stamp, its
    evidence and its commit are kept while the governed files are the same, and cleared
    when they change (#110). Without it, every re-seed re-stamped each lesson as verified
    now and wiped its evidence, so a repo that re-seeds after edits could never drift.

    An `id` that already names a lesson raises LessonExistsError unless `replace` (or
    `keep_verification`) says the overwrite is meant. Re-recording an id used to replace
    the whole row, proof and creation date included, and every surface taught it as the
    way to refine a lesson (okl review R1); `update` is that way now. An overwrite keeps
    the lesson's first creation date.

    `supersedes` names the id this lesson had before (a pack renamed since the store was
    seeded, #379). When `id` is not held yet, the lesson is written as a re-import of that
    record: its proof, first creation date, retirement and locally set fields carry over by
    the rules above. Either way the old id is then retired as superseded by `id`, so it stops
    being briefed and keeps its history; its links move to `id`. A second run finds it superseded and
    moves only the links that an okl from before links moved had left on it.
    """
    # The fields the caller set, before normalising: a re-import keeps what its pack leaves
    # out, and an explicit "" or [] is the pack clearing the field (#214, review on #310).
    given = {k for k, v in locals().items() if k in _KEPT_ON_SILENCE and v is not None}
    if scope == "repo" and repo:
        scope = f"repo:{repo}"
    if status in _UNBRIEFED:
        # Only `okl retire` sets these, with a reason. A re-import of a lesson retired here
        # passes (its status is kept anyway); a NEW record, re-import path or not, may not
        # arrive already retired with nothing logged (CodeRabbit on #163).
        existing = store.get_node(id) if id else None
        if existing is None or existing.status not in RETIRED_STATUSES:
            raise ValueError(f"status {status!r} is set by `okl retire`, which keeps the "
                             "reason (and, for superseded, the replacement)")
    # Annotated dict[str, Any] because Node's fields are genuinely heterogeneous
    # (str, int, None); without it the ** splat is checked against whichever field
    # type mypy infers for the whole dict and every argument looks wrong.
    kw: dict[str, Any] = {
        "type": type, "title": title, "scope": scope, "repo": repo, "body": body,
        "status": status, "found_by": found_by, "ttl_days": ttl_days, "owner": owner,
        "files": files, "symptom": symptom, "fix": fix, "tags": tags,
        "applies_to": applies_to, "aliases": join_aliases(aliases) or None,
        "triggers": join_triggers(triggers) or None,
        "verified_at": _now_ms() if verified else None,
    }
    # An explicit id names the lesson; omit it and the store mints a fresh random one.
    if supersedes is not None and id is None:
        raise ValueError("supersedes names the lesson's old id, so it needs the new one: pass id")
    if supersedes is not None and supersedes == id:
        # It would retire the lesson as replaced by itself, out of every briefing (CodeRabbit on #387).
        raise ValueError(f"supersedes names the lesson's old id, which cannot be its new id {id!r}")
    prior = store.get_node(supersedes) if supersedes else None
    moved = prior is not None and prior.status == "superseded"
    if moved:
        prior = None                                  # moved already: no proof to carry, nothing to retire
    if id is not None:
        kw["id"] = id
        if prior is not None and store.get_node(id) is None:
            # The renamed record is the same lesson: it carries over as a re-import of itself.
            _carry_over(store, kw, prior.id, replace=False, keep_verification=True, given=given)
        else:
            _carry_over(store, kw, id, replace=replace, keep_verification=keep_verification, given=given)
    new_id = store.add_node(Node(**kw))
    if prior is not None:
        _supersede(store, prior, new_id)
    elif moved and supersedes and _current_id(store, supersedes) == new_id:
        _carry_to_new_id(store, supersedes, new_id)
    return new_id


_RENAMED = "its pack was renamed: "      # how the reason of a rename's retirement starts


def _current_id(store: Store, node_id: str) -> str:
    """The id a lesson has now: its own, or the one its pack's rename gave it, followed through eight."""
    for _ in range(8):
        n = store.get_node(node_id)
        past = store.retirements(node_id) if n is not None and n.status == "superseded" else []
        if not (past and past[-1].by and past[-1].reason.startswith(_RENAMED)):
            break
        node_id = past[-1].by
    return node_id


def _renamed_ids(store: Store, nodes: Iterable[Node]) -> dict[str, str]:
    """{old id: the id it has now} for each lesson whose pack was renamed: one lesson under two ids."""
    now = {n.id: _current_id(store, n.id) for n in nodes if n.status == "superseded"}
    return {old: new for old, new in now.items() if old != new}


def _carry_to_new_id(store: Store, old_id: str, new_id: str) -> None:
    """Give a renamed lesson's new id what was decided here about the old one: its links, and why it was
    retired where it was. Safe to repeat.

    It is the same lesson, so each link moves: the pack writes only its own again, and a team's gate
    stayed on the retired id, leaving the defect it catches without one. With the date it was made, and
    off the old id, or removing it later would leave a second one behind. Read as edges: a RECURS_IN
    names a repo, which is no lesson and so no neighbor. A link no store would take today (an old one
    with an empty end) stays where it is, rather than stop the rename half way."""
    for e in store.edges(sorted(EDGE_RELS)):
        if old_id in (e.src, e.dst) and new_id not in (e.src, e.dst) and e.src != e.dst and all((e.src, e.dst)):
            store.add_edge(replace(e, src=new_id if e.src == old_id else e.src, dst=new_id if e.dst == old_id else e.dst))
            store.remove_edge(e.src, e.rel, e.dst)
    # With no reason under the new id, a retirement decided here read as the pack's own, and seeding put
    # back a link removed because of it.
    new = store.get_node(new_id)
    if new is not None and new.status in RETIRED_STATUSES and not store.retirements(new_id):
        for past in [r for r in store.retirements(old_id) if not r.reason.startswith(_RENAMED)][-1:]:
            store.copy_retirement(replace(past, node_id=new_id))


def _supersede(store: Store, old: Node, new_id: str) -> None:
    """Retire `old` as superseded by `new_id`, as `okl retire --by` writes it: the reason first,
    the edge, the status last. Without retire()'s rule that a replacement be live: a renamed
    lesson its team had retracted carries the retraction to its new id, and the old id must
    still step aside rather than brief the same AVOID twice."""
    reason = f"{_RENAMED}{old.id} is now {new_id} (#379)"
    store.log_retirement(old.id, "superseded", reason, new_id)
    _carry_to_new_id(store, old.id, new_id)
    store.add_edge(Edge(src=new_id, rel="SUPERSEDES", dst=old.id))
    old.status = "superseded"
    store.add_node(old)


class LessonExistsError(ValueError):
    """Raised when `record` is given the id of a lesson the store already holds.

    A ValueError, so every caller that reports a rejected write (exit 2, a 400 from the
    service, NOT RECORDED over MCP) reports this one too, with its message.
    """


# The fields a re-import keeps from the store when the pack leaves them out (#214).
_KEPT_ON_SILENCE = ("body", "status", "found_by", "ttl_days", "owner", "files", "symptom", "fix", "tags",
                    "applies_to", "aliases", "triggers")


def _carry_over(store: Store, kw: dict[str, Any], node_id: str, *,
                replace: bool, keep_verification: bool, given: frozenset[str] | set[str] = frozenset()) -> None:
    """Decide what a write to an existing id keeps from the lesson it overwrites.

    Refuses unless the overwrite is meant. Always keeps the first creation date. Keeps
    the proof only for a re-import (`keep_verification`) whose governed files are the
    same: verification is about the code, so a check of other files proves nothing here.
    When the files differ the stamp goes but the stored check (`verified_by`) stays, so
    `okl reverify` can re-run it against the new files.
    """
    old = store.get_node(node_id)
    if old is None:
        return
    if not (replace or keep_verification):
        raise LessonExistsError(
            f"a lesson with id {node_id!r} already exists ({old.title!r}). To change it, use "
            f"`okl update {node_id} --<field> ...` (the okl_update tool over MCP), which keeps "
            "its proof; to overwrite it entirely, record it again with --replace.")
    kw["created_at"] = old.created_at
    if old.status in RETIRED_STATUSES:
        # A retirement is changed only by `okl retire`, which keeps the reason. A re-seed
        # rewrites a lesson from its pack, which knows nothing of a local decision and
        # sets "live" on eight bundled lessons; a --replace rewrites it from scratch.
        # Neither may quietly bring a retired lesson back (review of okl R2).
        kw["status"] = old.status
    if not keep_verification:
        return
    # A re-import (okl seed, --refresh): the pack owns what it says, and its silence is not a
    # deletion. A field it leaves out that the store holds was set here (okl update --files, a
    # /triggers draft, a status), so it stays; re-seeding used to blank it, and files added
    # locally went with their proof, leaving drift nothing to check (#214). Left out, not
    # empty: a pack that says "files": "" stops governing them (review on #310).
    for name in _KEPT_ON_SILENCE:
        if name not in given and getattr(old, name) not in (None, ""):
            kw[name] = getattr(old, name)
    if not same_files(old.files, kw.get("files")):
        kw.update(verified_at=None, verified_commit=None, verified_by=old.verified_by)
    else:
        # The stored check and the stamp stay while the files do, as the store has them: after
        # a re-seed that changed the files cleared the stamp, the next one dropped the check and
        # okl reverify had nothing to run; and a pack's "verified": true restamped a lesson no
        # check had passed (#214). Only okl verify stamps a lesson the store already holds.
        kw.update(verified_at=old.verified_at, verified_commit=old.verified_commit,
                  verified_by=old.verified_by)


def join_aliases(aliases: Any) -> str | None:
    """The stored form of `aliases`: a "; "-joined string. A seed pack writes a list and the
    CLI collects repeated flags, so every writer meets one rule here; a string passes as is.
    An empty list is "", the clearing value, so `update(aliases=[])` clears rather than
    reading as "not given" (review on #266); `record` stores it as none."""
    if isinstance(aliases, (list, tuple)):
        return "; ".join(str(a).strip() for a in aliases if str(a).strip())
    return aliases


def join_triggers(triggers: Any) -> str | None:
    """The stored form of `triggers`: one phrasing per line. A list is joined; a string passes
    as is; an empty list is "", which clears in `update` and is stored as none by `record`."""
    if isinstance(triggers, (list, tuple)):
        return "\n".join(" ".join(str(t).split()) for t in triggers if str(t).strip())
    return triggers


# The fields `update` may change, and those it may not leave empty.
UPDATABLE_FIELDS = ("type", "title", "scope", "body", "status", "found_by", "ttl_days",
                    "owner", "files", "symptom", "fix", "tags", "applies_to", "aliases", "triggers")
_REQUIRED = ("type", "title", "scope")


def update(store: Store, node_id: str, repo: str | None = None,
           **fields: Any) -> dict[str, Any]:
    """Change the given fields of an existing lesson, keep the rest, and return it.

    The way to refine a lesson (okl review R1). A field passed as None is left alone, and
    an empty string clears an optional one. The proof (verified_at, verified_by,
    verified_commit) and the first creation date are kept, unless the governed `files`
    change: a check of other files proves nothing about these, so the stamp
    (verified_at, verified_commit) is cleared and the lesson shows as unproven until it
    is verified again. The stored check (verified_by) stays, so `okl reverify` can re-run
    it. `scope="repo"` becomes `repo:<repo>`, as in `record`, and is refused when there is
    no repo to name.

    Raises ValueError for an unknown id, an unknown field, nothing to change, an empty
    required field, or a value the store rejects (an unknown tag, a bad scope).
    """
    if "aliases" in fields:
        fields["aliases"] = join_aliases(fields["aliases"])
    if "triggers" in fields:
        fields["triggers"] = join_triggers(fields["triggers"])
    n = store.get_node(node_id)
    if n is None:
        raise ValueError(f"no lesson with id {node_id!r}")
    status = fields.get("status")
    if status is not None and ((status or None) in RETIRED_STATUSES
                               or (n.status in RETIRED_STATUSES and (status or None) != n.status)):
        # Retiring without a reason (or a replacement), and un-retiring with nothing
        # logged, both went around `okl retire` through here (review of okl R2).
        raise ValueError("a lesson's retirement is set only by `okl retire` (okl_retire over "
                         "MCP), which keeps the reason; okl update cannot retire a lesson or "
                         "bring a retired one back")
    changes = _update_values(fields, repo or n.repo)
    old_files = n.files
    for k, v in changes.items():
        setattr(n, k, v)
    if "files" in changes and not same_files(old_files, n.files):
        n.verified_at = n.verified_commit = None
    store.add_node(n)
    return _node_public(n)


def _update_values(fields: dict[str, Any], repo: str | None) -> dict[str, Any]:
    """The values `update` writes: None is left out, an empty string clears the field, and
    a required field may not be cleared. Raises ValueError, naming what is wrong."""
    unknown = set(fields) - set(UPDATABLE_FIELDS)
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}; updatable: {list(UPDATABLE_FIELDS)}")
    given = {k: v for k, v in fields.items() if v is not None}
    if not given:
        raise ValueError(f"nothing to change: pass at least one of {list(UPDATABLE_FIELDS)}")
    out: dict[str, Any] = {}
    for k, v in given.items():
        blank = isinstance(v, str) and not v.strip()
        if blank and k in _REQUIRED:
            raise ValueError(f"{k} cannot be empty")
        if (k, v) == ("scope", "repo"):
            if not repo:
                raise ValueError("scope 'repo' needs a repo name to become repo:<name>; "
                                 "pass the repo, or give the scope as repo:<name>")
            v = f"repo:{repo}"
        out[k] = None if blank else v
    return out


# How many of a lesson's latest check runs `get` lists; it counts them all.
CHECKS_SHOWN = 10


def get(store: Store, node_id: str, repo: str | None = None) -> dict[str, Any] | None:
    """One lesson by id, as the API exposes it, with its retirements and check runs;
    None if there is none. `repo` is who reads it: a retired lesson of that repo which this one was
    built on is named by its title too, where without it only what the lesson's own scope may read is."""
    n = store.get_node(node_id)
    if n is None:
        return None
    d = _node_public(n)
    d["retirements"] = [asdict(r) for r in store.retirements(node_id)]
    runs = store.checks(node_id)
    d["checks"] = [asdict(r) for r in runs[-CHECKS_SHOWN:]]
    d["check_counts"] = {"passed": sum(r.passed for r in runs),
                         "failed": sum(not r.passed for r in runs)}
    # Separately: the latest runs can all be passes, and the last failure is the catch.
    failed = [r for r in runs if not r.passed]
    d["last_failed_check"] = asdict(failed[-1]) if failed else None
    d["covers"] = claimed_cover(store.coverage_claims(), n.id, n.verified_by)
    built = built_on_retired(store, [n.id], f"repo:{repo}" if repo else n.scope).get(n.id)
    if built:
        d["built_on_retired"] = built
    return d


def log_check(store: Store, node_id: str, *, passed: bool, command: str, outcome: str,
              expect: str | None = None, commit: str | None = None,
              seconds: float | None = None, covers: str | None = None) -> None:
    """Keep one run of a lesson's check, pass or fail (okl review R3), how long it took (#467)
    when the caller timed it, and what the check is claimed to cover (#524) when the caller says.

    The stamp keeps only the last pass, so a check that caught a regression left no trace,
    and nothing could tell a check that has caught changes from one that never failed.
    Refuses a run it cannot record truthfully: no command, a commit that is not an object
    name (it is shown beside the run, and a shared store is written by other people), a
    time that is not a finite number of seconds of at least zero (`okl on-edit add --quick`
    chooses checks by it), or a lesson that does not exist.
    """
    if not command or not command.strip():
        raise ValueError("refusing to log a check run without the command that ran")
    if commit is not None and not re.fullmatch(r"[0-9a-f]{7,64}", commit):
        raise ValueError(f"commit must be a git object name (7-64 hex digits), got {commit!r}")
    if seconds is not None and (not math.isfinite(seconds) or seconds < 0):
        raise ValueError(f"seconds must be a finite number of at least 0, got {seconds!r}")
    if covers is not None and covers not in COVERS:
        raise ValueError(f"covers must be one of {', '.join(COVERS)}, got {covers!r}")
    if store.get_node(node_id) is None:
        raise ValueError(f"no node with id {node_id!r}")
    # The command as it ran, unstripped, so it matches the one in the lesson's evidence;
    # an empty expected signal is no signal.
    store.log_check(node_id, bool(passed), command, outcome.strip() or "unknown",
                    expect=expect or None, commit=commit,
                    seconds=None if seconds is None else float(seconds), covers=covers)


_RETIRED_AS = {"wrong": "retracted", "obsolete": "obsolete", "superseded": "superseded"}


def retire(store: Store, node_id: str, reason: str, *, by: str | None = None,
           obsolete: bool = False) -> dict[str, Any]:
    """Retire a lesson with a reason, keep everything else, and return it (okl review R2).

    Three outcomes. Wrong (the default) sets status retracted, and the briefing shows it
    as AVOID. `by` names the lesson that replaces it: status superseded, a `by SUPERSEDES
    node_id` edge, and briefings leave it out with a pointer to the replacement.
    `obsolete` is for a lesson whose subject is gone: it is no longer briefed. The reason
    goes to the retirement log, which no rewrite of the lesson's row can lose.

    The answer's `encoded_by` names the live lessons that ENCODE this one, which nothing told the
    person retiring it before (#230); one that encodes the replacement already is left out.

    Raises ValueError, before writing anything, for an empty reason, an unknown id or
    replacement, a lesson replacing itself, or `by` with `obsolete`.
    """
    if not (reason or "").strip():
        raise ValueError("a retirement needs a reason: say why the lesson is wrong, replaced "
                         "or obsolete")
    n = store.get_node(node_id)
    if n is None:
        raise ValueError(f"no lesson with id {node_id!r}")
    if by is not None and obsolete:
        raise ValueError("a lesson is either replaced (--by) or obsolete, not both")
    if by is not None:
        if by == node_id:
            raise ValueError("a lesson cannot replace itself")
        new = store.get_node(by)
        if new is None:
            raise ValueError(f"no lesson with id {by!r} to replace it")
        if new.status in RETIRED_STATUSES:
            # Also what blocks a cycle: A by B, then B by A, would leave neither briefed.
            raise ValueError(f"{by!r} is itself retired ({new.status}): replace a lesson only "
                             "with a live one")
        if not (new.scope == "org" or new.scope == n.scope):
            raise ValueError(f"{by!r} is scoped {new.scope}, narrower than {node_id!r} "
                             f"({n.scope}): a replacement must be visible wherever the lesson "
                             "it replaces was")
    kind = "superseded" if by else ("obsolete" if obsolete else "wrong")
    # Idempotent for an identical request: the same kind, replacement and reason as the
    # latest retirement add no second row. A different reason or replacement is a new
    # retirement and is logged (CodeRabbit on #163).
    past = store.retirements(node_id)
    same = bool(past) and (past[-1].kind, past[-1].by, past[-1].reason) == (kind, by, reason.strip())
    if same and n.status == _RETIRED_AS[kind]:
        return {**(get(store, node_id) or {}), "encoded_by": _encoded_by(store, node_id)}
    # The reason first, the status last. The three writes are not one transaction; in this
    # order a failure part-way leaves a reason logged and the lesson not yet retired, and
    # a retry finishes it without logging twice, never a retired lesson with no reason
    # that only `okl retire` could then touch (CodeRabbit on #163).
    if not same:
        store.log_retirement(node_id, kind, reason.strip(), by)
    if by is not None:
        store.add_edge(Edge(src=by, rel="SUPERSEDES", dst=node_id))
    n.status = _RETIRED_AS[kind]
    store.add_node(n)
    return {**(get(store, node_id) or {}), "encoded_by": _encoded_by(store, node_id)}


def _encoded_by(store: Store, node_id: str) -> list[dict[str, Any]]:
    """The live lessons built on `node_id`, just retired: the ones a briefing now marks for it."""
    linked = {n.id: n for e, n in store.neighbors(node_id, rels=["ENCODES"]) if e.dst == node_id}
    marked = {src for src in linked
              if any(b["id"] == node_id for b in built_on_retired(store, [src], linked[src].scope).get(src, []))}
    return [{"id": i, "title": linked[i].title, "scope": linked[i].scope} for i in sorted(marked)]


def shown(text: str) -> str:
    """`text` as a terminal can show it faithfully: itself when every character prints, else its
    repr. A control, format or separator character (an escape code, a zero-width or a direction
    mark, a line break) can hide what a command does from the person asked to approve it (a carriage return and an erase-line code showed a
    harmless command over one that wrote a file: review of #441)."""
    return text if text.isprintable() else repr(text)


def encoded_by_note(node: dict[str, Any], by: str | None) -> list[str]:
    """What to say to whoever retired `node`: the live lessons built on it, and what to do about each."""
    built = node.get("encoded_by") or []
    if not built:
        return []
    old, first = (shown(shlex.quote(i)) for i in (node["id"], built[0]["id"]))
    relink = f"link it to the replacement (okl link {first} ENCODES {shown(shlex.quote(by))}); " if by else ""
    return [f"{len(built)} live lesson(s) were built on it (ENCODES), and a briefing says so beside each until you settle it:",
            *(f"  - [{shown(e['id'])}] {shown(e['title'])} ({shown(e['scope'])})" for e in built),
            f"For each: {relink}retire it too (--obsolete when its subject is gone, --by when another lesson replaces it, neither when it was wrong); or, once you have checked or corrected it to "
            f"stand on its own, remove the link (okl link {first} ENCODES {old} --remove)."]


def same_files(a: str | None, b: str | None) -> bool:
    """Whether two `files` values name the same globs, ignoring order, spacing and blanks.
    The one test of "the governed files changed": proof, and every message about it."""
    def norm(v: str | None) -> set[str]:
        return {g.strip() for g in (v or "").split(",") if g.strip()}
    return norm(a) == norm(b)


def link(store: Store, src: str, rel: str, dst: str) -> None:
    """Join two records with a typed edge, validating the relation."""
    store.add_edge(Edge(src=src, rel=rel, dst=dst))


def unlink(store: Store, src: str, rel: str, dst: str) -> None:
    """Remove the typed edge `src -rel-> dst`. ValueError for an unknown relation, no such edge, or the
    link that says what replaced a superseded lesson: `okl retire` wrote that with a reason, and
    without it a briefing could not point from the old lesson to the new one."""
    Edge(src=src, rel=rel, dst=dst).validate()
    if rel == "SUPERSEDES":
        old, past = store.get_node(dst), store.retirements(dst)
        if old is not None and old.status == "superseded" and (
                not past or src in (past[-1].by, _current_id(store, past[-1].by or ""))):
            raise ValueError(f"{dst!r} was retired as replaced by {src!r}, and this link says so: change that "
                             f"with okl retire (--by another lesson, or --obsolete), not by removing the link")
    if not store.remove_edge(src, rel, dst):
        raise ValueError(f"no link {src} -[{rel}]-> {dst}: nothing was removed")


# The most rows one import takes. `okl push` sends fewer per request; the cap is the service's
# guard against a body that holds the whole store, or anything else, in one request.
IMPORT_MAX_ROWS = 500


def _imported_retirements(rows: list[dict[str, Any]]) -> list[Retirement]:
    """Each retirement row of an import as a Retirement, or ValueError naming the malformed one."""
    out = []
    for row in rows:
        at, node_id, kind, reason, by = (row.get(k) for k in RETIREMENT_FIELDS)
        # `kind` is checked as text first: a list or object is unhashable, and `in` on a set raises.
        if (isinstance(at, bool) or not isinstance(at, int) or not 0 <= at <= MAX_EPOCH_MS
                or not isinstance(node_id, str) or not node_id
                or not isinstance(kind, str) or kind not in RETIREMENT_KINDS
                or not isinstance(reason, str) or not reason.strip()
                or not (by is None or isinstance(by, str))
                or any("\x00" in v for v in (node_id, reason, by) if v is not None)):
            raise ValueError(f"an imported retirement is not whole: {row!r}; it needs at (epoch ms), node_id, "
                             f"kind (one of {sorted(RETIREMENT_KINDS)}), reason and by (a lesson id, or null), "
                             "and no text may hold a NUL character")
        # As `retire` writes one: a replacement is named by a superseded retirement, and by it alone.
        if (kind == "superseded") != bool(by) or by == node_id:
            raise ValueError(f"an imported retirement names a replacement only when it is superseded, and never "
                             f"the lesson itself: {row!r}")
        out.append(Retirement(at=at, node_id=node_id, kind=kind, reason=reason, by=by))
    return out


def _check_imported_keys(row: dict[str, Any]) -> None:
    """Raise ValueError unless a lesson row names its id, scope and creation time. Node defaults the
    last two, which `record` wants and a copy does not: a row without them would arrive in the wrong
    scope ("repo:unknown") or stamped as created now, and keep that."""
    if not isinstance(row.get("id"), str) or not row["id"].strip():
        raise ValueError("an imported lesson has no id, so it cannot replace the row it copies")
    if lacking := [k for k in ("scope", "created_at") if k not in row]:
        raise ValueError(f"imported lesson {row['id']!r} is not a whole row: it has no {', '.join(lacking)}")


def _whole_rows(nodes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], ValueError | None]:
    """The rows before the first that lacks its id, scope or creation time, and that row's refusal.
    Checked before any id orders the rows, so a row without one is the named refusal (a 400), never a
    KeyError (a 500), and the rows before it are still written (CodeRabbit CLI review of the sweep fixes)."""
    for i, row in enumerate(nodes):
        try:
            _check_imported_keys(row)
        except ValueError as e:
            return nodes[:i], e
    return nodes, None


def import_rows(store: Store, nodes: list[dict[str, Any]], edges: list[dict[str, Any]],
                retirements: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Write whole lessons and edges as another store holds them, replacing each by its id
    (`okl push`). Not `record`: that makes a new lesson and stamps it now, while a copy must keep
    each row's id, times, status and proof as its own store has them.

    A declaration of a tag (a Vocabulary row) is written before the lessons that carry the tag,
    and every row is validated as any write is. A field this okl does not know is left out, so
    a newer client can push to an older service. Raises ValueError naming the row that is
    malformed; the rows before it are written, and sending the batch again is harmless.

    A lesson's status changes only as its verb changes it, with the reason (lesson
    one-verb-owns-a-transition, review of #505). Here a change INTO a retired status needs a
    retirement whose kind says that status (sent beside the lesson or logged here already), and
    a superseded one names a replacement the copy holds; a retired lesson is never taken back to
    live, which `okl update`, `okl record` and `okl seed` refuse too. Only a lesson new to the
    copy may arrive retracted with no record, as `record` takes one (a seed pack's retraction).
    A lesson's reason is written before the lesson, as `retire` does: a batch that stops part-way
    never leaves a retired lesson with nothing logged, which a later push would not resend. A
    declaration superseded by a lesson that carries its tag is written live first (at the status the
    copy holds, if it holds it retired), then the lesson, then the declaration retired with its reason
    (import_order, _to_write).
    """
    why = _imported_retirements(retirements or [])
    if len(nodes) > IMPORT_MAX_ROWS or len(edges) > IMPORT_MAX_ROWS or len(why) > IMPORT_MAX_ROWS:
        raise ValueError(f"an import takes at most {IMPORT_MAX_ROWS} lessons and {IMPORT_MAX_ROWS} edges at a time")
    known = set(Node.__dataclass_fields__)
    sent: dict[str, list[Retirement]] = {}
    for r in why:
        sent.setdefault(r.node_id, []).append(r)
    whole, refused = _whole_rows(nodes)
    # Each lesson after the declarations of its tags, live or retired, and a superseded one after the
    # replacement its newest retirement names, by time as _check_status_change reads it, never by the
    # order sent (sorted() is stable: a tie keeps the order sent). Otherwise the order sent.
    replaced = {node_id: by for node_id, rs in sent.items() if rs and (by := sorted(rs, key=lambda r: r.at)[-1].by)}
    for row, live_copy in _to_write(store, import_order(whole, replaced, store.declared_tags())):
        try:
            node = Node(**{k: v for k, v in row.items() if k in known})
        except TypeError as e:
            raise ValueError(f"imported lesson {row['id']!r} is not a whole row: {e}") from e
        try:     # before its reason is written: a lesson refused here leaves no retirement behind
            node.validate(set() if node.type == "Vocabulary" else store.declared_tags())
        except ValueError as e:
            raise ValueError(f"imported lesson {row['id']!r}: {e}") from e
        _check_status_change(store, store.get_node(node.id), node, sent.get(node.id, []))
        # The record goes with the retired row. A declaration that goes first, ahead of the lesson that replaced
        # it (import_order), live or at the retired status the copy holds, would otherwise log a replacement this
        # copy does not hold yet.
        for retirement in sent.pop(node.id, []) if node.status in RETIRED_STATUSES and not live_copy else []:
            store.copy_retirement(retirement)
        try:
            store.add_node(node)
        except ValueError as e:
            raise ValueError(f"imported lesson {row['id']!r}: {e}") from e
    if refused is not None:
        raise refused
    _import_edges(store, edges)
    for node_id, rest in sent.items():       # a retirement of a lesson this request did not carry
        if store.get_node(node_id) is None:
            raise ValueError(f"an imported retirement is of {node_id!r}, a lesson this copy does not hold")
        for retirement in rest:
            store.copy_retirement(retirement)
    return {"nodes": len(nodes), "edges": len(edges), "retirements": len(why)}


def _to_write(store: Store, ordered: list[dict[str, Any]]) -> list[tuple[dict[str, Any], bool]]:
    """The rows of an import to write, in order, each with whether it is a declaration's live copy
    (import_order). The live copy only lets a store that lacks the tag take the lessons carrying it; one that
    declares the tag already takes the retired row alone. Sending a batch again was refused, the live copy
    arriving over the row the first sending had retired (the review of the follow-ups to #555). A store that
    holds the lesson retired, declaring another tag or none, takes the live copy at the status it holds, as no
    push brings a retired lesson back."""
    retired_at = {r["id"]: k for k, r in enumerate(ordered) if _retired(r)}
    out: list[tuple[dict[str, Any], bool]] = []
    for k, row in enumerate(ordered):
        if _retired(row) or retired_at.get(row["id"], -1) < k:
            out.append((row, False))
        # Only a tag the copy declares already makes the live copy needless. Skipped because the copy held the
        # lesson, under another title (CodeRabbit's review of #558), as another type than a declaration, or retired
        # under any title (the CodeRabbit sweep before 0.22.0), the lessons carrying the tag were refused, on every push.
        elif _tag(row.get("title")) not in store.declared_tags():
            held = store.get_node(row["id"])
            if held is not None and held.status in RETIRED_STATUSES:
                row = {**row, "status": held.status}
            out.append((row, True))
    return out


def _retired(row: dict[str, Any]) -> bool:
    """Whether an imported row says it is retired. A status that is not a string is not, so it reaches
    Node.validate, which refuses it by name (a 400): a membership test on a list raised, and /sync answered
    500 (CodeRabbit's review of #558)."""
    status = row.get("status")
    return isinstance(status, str) and status in RETIRED_STATUSES


def _tag(title: Any) -> str:
    """The tag a Vocabulary title declares, as Store.declared_tags reads it."""
    return str(title or "").strip().lower()


def import_order(rows: list[dict[str, Any]], replaced_by: dict[str, str],
                 held_tags: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Lesson rows in an order a store can take them: each after a declaration among them of each tag it
    carries that the store does not declare already (`held_tags`), and a superseded one after the
    replacement its retirement names (`replaced_by`, id to id), as `okl retire` refuses a replacement
    the store does not hold. A Vocabulary row's title is the tag it declares, live or retired, as
    Store.declared_tags counts it: put first only when live, a retired declaration came after the
    lessons carrying its tag, and on an empty copy they were refused (the CodeRabbit sweep before
    0.21.0). One declaration of a tag is enough, a live one first. Ties keep the order given.

    No order can place a declaration superseded by a lesson that carries its tag, itself or through the
    lessons that replaced it in turn, on a store that declares the tag nowhere: each waits for the
    other, and the copy refused the push for good (the review round on #556). Such a declaration goes
    twice: live first, as it was before it was retired, for the lessons carrying its tag, and retired
    after its replacement. A lesson new to a store may arrive live, and its record of why goes with its
    retired row (import_rows), so its status still changes only with the retirement that says it. Any
    other cycle, which `okl retire` never makes, keeps the order given."""
    declares: dict[str, list[int]] = {}      # a tag: the rows declaring it, by position
    first: dict[str, int] = {}                # an id: the first row with it
    for i, r in enumerate(rows):
        first.setdefault(r["id"], i)
        if r.get("type") == "Vocabulary" and str(r.get("title") or "").strip():
            declares.setdefault(str(r["title"]).strip().lower(), []).append(i)

    held = {t.strip().lower() for t in held_tags}

    def tag_deps(i: int) -> list[int]:
        row = rows[i]
        if row.get("type") == "Vocabulary":     # checked against the package's floor alone (Store.add_node)
            return []
        tags = {t.strip().lower() for t in str(row.get("tags") or "").split(",") if t.strip()} - held
        deps = []
        for t in sorted(tags):
            # Depending on every declaration of a tag made cycles where one declaration would do.
            ok = [d for d in declares.get(t, []) if rows[d]["id"] != row["id"]]
            live = [d for d in ok if not _retired(rows[d])]
            deps += (live or ok)[:1]
        return deps

    def replacement(i: int) -> list[int]:     # only a superseded row waits for the lesson that replaced it
        by = first.get(replaced_by.get(rows[i]["id"], "")) if rows[i].get("status") == "superseded" else None
        return [by] if by is not None and rows[by]["id"] != rows[i]["id"] else []

    tagged = [tag_deps(i) for i in range(len(rows))]
    graph = [[*tagged[i], *replacement(i)] for i in range(len(rows))]
    # A declaration in such a cycle has a live copy of its own (a position past the rows), which waits for
    # nothing, and the lessons carrying its tag wait for that copy instead.
    live_first = {d: len(rows) + k for k, d in enumerate(
        d for d in range(len(rows))
        if rows[d].get("type") == "Vocabulary" and rows[d].get("status") == "superseded" and _waits_for_itself(graph, d))}
    # And the retired row waits for its own live copy: with two such declarations in one cycle, each waiting
    # on the other's replacement, the retired row could come first and its live copy be refused after it (the
    # review of the follow-ups to #555).
    graph = [[*(live_first.get(d, d) for d in tagged[i]), *replacement(i), *([live_first[i]] if i in live_first else [])]
             for i in range(len(rows))]
    copies = {at: {**rows[d], "status": None} for d, at in live_first.items()}
    return [copies[i] if i in copies else rows[i] for i in _depth_first(graph + [[] for _ in live_first], len(rows))]


def _waits_for_itself(graph: list[list[int]], d: int) -> bool:
    """Whether position `d` waits, through what it waits for, for itself."""
    stack, met = list(graph[d]), set()
    while stack:
        j = stack.pop()
        if j == d:
            return True
        if j not in met:
            met.add(j)
            stack.extend(graph[j])
    return False


def _depth_first(graph: list[list[int]], roots: int) -> list[int]:
    """Each position below `roots` and what it waits for, each after what it waits for, ties in the order given.
    Without recursion, so a long chain of replacements in a big push cannot overflow the stack. A position
    met again while it is being placed (a cycle) is left where it falls."""
    out: list[int] = []
    seen: set[int] = set()
    for root in range(roots):
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(graph[root]))]
        while stack:
            i, deps = stack[-1]
            for dep in deps:
                if dep not in seen:
                    seen.add(dep)
                    stack.append((dep, iter(graph[dep])))
                    break
            else:
                stack.pop()
                out.append(i)
    return out


def _import_edges(store: Store, edges: list[dict[str, Any]]) -> None:
    """Write each edge of an import as another store holds it, or ValueError naming the bad one."""
    for row in edges:
        try:
            edge = Edge(**{k: row[k] for k in ("src", "rel", "dst", "created_at")})
        except KeyError as e:
            raise ValueError(f"an imported edge has no {e.args[0]}: {row!r}") from e
        try:
            store.add_edge(edge)
        except ValueError as e:
            raise ValueError(f"imported edge {row!r}: {e}") from e


def _check_status_change(store: Store, held: Node | None, node: Node, sent: list[Retirement]) -> None:
    """Raise ValueError unless `node` may replace `held` (what the copy has, or None) as its status
    says: the transitions `record`, `update`, `retire` and `seed` allow locally, and no others."""
    was = held.status if held is not None else None
    if node.status == was or (node.status not in RETIRED_STATUSES and was not in RETIRED_STATUSES):
        return
    if node.status not in RETIRED_STATUSES:
        raise ValueError(f"imported lesson {node.id!r} arrives live, but this copy holds it {was}: no command "
                         "brings a retired lesson back, so a push does not either")
    logged = store.retirements(node.id)
    trail = sorted(logged + [r for r in sent if r not in logged], key=lambda r: r.at)
    if not trail:
        if held is None and node.status == "retracted":
            return      # a new lesson may arrive retracted with no record: a seed pack's retraction
        raise ValueError(f"imported lesson {node.id!r} arrives {node.status} with no record of why: send its "
                         "retirement with it, as okl push does (`okl retire` writes one for a lesson retired "
                         "before it logged any)")
    last = trail[-1]
    if _RETIRED_AS[last.kind] != node.status:
        raise ValueError(f"imported lesson {node.id!r} arrives {node.status}, but the latest record of why "
                         f"says it was retired as {last.kind}")
    if node.status == "superseded" and (last.by is None or store.get_node(last.by) is None):
        raise ValueError(f"imported lesson {node.id!r} arrives superseded by {last.by!r}, which this copy does "
                         "not hold: send the replacement first")


def all_edges(store: Store) -> list[dict[str, Any]]:
    """Every edge in the store, as rows in one fixed order (source, relation, target), so a
    reader can take them a page at a time: what `okl push` compares its own against."""
    return sorted((asdict(e) for e in store.edges(sorted(EDGE_RELS))),
                  key=lambda e: (e["src"], e["rel"], e["dst"]))


def verify(store: Store, node_id: str, evidence: str, commit: str | None = None) -> dict[str, Any]:
    """Stamp a node verified from an OBSERVED check — never from assertion.

    `evidence` names the check that passed (the command + when). This is the
    store-side half of the verify-before-claiming rule: callers (the CLI, CI)
    must actually run the check first; this function just refuses to stamp
    without an evidence string and records it as the audit trail.

    `commit` is the git HEAD the check passed at. Drift compares the governed files
    there with HEAD instead of comparing clocks, which git keeps to the second (#102).
    It is always overwritten, so a re-verification outside git cannot leave an older
    commit standing in for a check it never saw.
    """
    if not evidence or not evidence.strip():
        raise ValueError("refusing to stamp verification without evidence — run a check and pass it")
    # The commit reaches `git diff` later, so anything but a hex object name is refused
    # here: a shared store is written by other people.
    if commit is not None and not re.fullmatch(r"[0-9a-f]{7,64}", commit):
        raise ValueError(f"commit must be a git object name (7-64 hex digits), got {commit!r}")
    n = store.get_node(node_id)
    if n is None:
        raise ValueError(f"no node with id {node_id!r}")
    n.verified_at = _now_ms()
    n.verified_by = evidence.strip()
    n.verified_commit = commit
    store.add_node(n)
    return _node_public(n)


def search(store: Store, query: str, scope: str | None = None,
           node_types: list[str] | None = None, limit: int = 25) -> list[dict]:
    """Free-text search with optional scope and type filters, ranked by the backend."""
    return [_node_public(n) for n in store.search(query, scope, node_types, limit)]


def briefing_notice(result: dict[str, Any], shown: int = 3) -> str | None:
    """One line for the PERSON, not the model: what okl just briefed, or None when nothing
    matched (a line on every prompt saying "nothing" is noise). The briefing itself goes to
    the model's context and is invisible in the UI, so without this a user never sees okl
    work and cannot tell a helping tool from a dead one."""
    also = result.get("also_matched") or []
    # Said for the person, who never sees the list: it went to the agent (REPORT §4y).
    listed = f"{len(also)} related listed for the agent" if also else ""
    if not result.get("match_count"):
        if result.get("store_records") == 0:
            return "okl · the store is empty, so nothing was briefed — see docs/GETTING-STARTED.md"
        if also:
            # The second tier named them: "nothing briefed" would hide that (REPORT §4y).
            return (f"okl · {len(also)} related lesson(s) listed for the agent; none close enough to show "
                    f"in full{_notice_marks(result)}")
        if result.get("weak_matches"):
            # Not silence: okl ran and found only weak matches, which is a different fact
            # from an empty store and from a task with no subject words. Under the tiered
            # default they are candidates below the line, not single-word matches.
            if result.get("decision") in ("calibrated", "tiered"):
                return (f"okl · nothing briefed: {result['weak_matches']} candidate(s) shared too "
                        "little of the task's subject to clear the line")
            return (f"okl · nothing briefed: {result['weak_matches']} weak match(es) on a "
                    "single word were left out")
        return None
    titles = [a["target"] for a in result.get("next_actions") or []]
    for key in ("armed_gates", "relevant_defects", "rules", "decisions", "live_retractions",
                "in_scope_tombstones", "threat_prior_art", "context"):
        titles += [r["title"] for r in result.get(key) or [] if r["title"] not in titles]
    def trim(t: str, n: int = 48) -> str:
        t = t.split(" — ")[0].split(" = ")[0].strip()
        return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    short = [trim(t) for t in titles[:shown]]
    more = result["match_count"] - len(short)
    return (f"okl · briefed {result['match_count']} lesson(s): " + "; ".join(short)
            + (f" (+{more} more)" if more > 0 else "")
            + (f" · {listed}" if also else "") + _notice_marks(result))


def _notice_marks(result: dict[str, Any]) -> str:
    """The person's line's counts of marked lessons, on every line that names a lesson: a listed
    lesson can be unchecked while none is shown in full (review of #316)."""
    return ((f" · {result['drifted']} need re-checking" if result.get("drifted") else "")
            + (f" · {result['drift_not_checked']} not checked for drift" if result.get("drift_not_checked") else "")
            + (f" · {result['unchecked']} unchecked" if result.get("unchecked") else ""))


def render_actions_only(result: dict[str, Any], limit: int | None = None) -> str:
    """The routed action list and nothing else, for callers on a small context budget.

    A subagent working in a few thousand tokens cannot afford the full briefing (~4-5k
    tokens of bucketed detail). What it actually needs to change its behaviour is the
    imperative list: what to fix, when you see it, what to do. This drops the buckets,
    the prose bodies, and the stale-node footer, keeping one line per action. A file
    briefing ends by naming the paths outside the repo, as the full briefing does.
    """
    text = _actions_text(result, limit)
    # What this short list left out, said: it cut at the limit and never printed the trimmed count,
    # so a lesson past it was dropped with no trace (the 2026-12-09 sweep of silent drops).
    actions = result.get("next_actions") or []
    shown = min(len(actions), limit) if limit is not None and result.get("paths") is None else len(actions)
    notes = [f"OKL: {len(actions) - shown} more matched lesson(s) were left out of this short list; the full "
             "briefing (without --compact) lists them."] if len(actions) > shown else []
    if result.get("dropped_by_cutoff"):   # cut before rendering, so only a wider search shows them
        notes.append(f"OKL: {result['dropped_by_cutoff']} lower-ranked record(s) were trimmed by the limit; "
                     "raise --limit or narrow the task to see them.")
    notes += [said.removeprefix("> ") for said in (search_cut_note(result), unsearched_note(result)) if said]
    if notes:
        text = "\n".join([text, *notes])
    outside = result.get("outside_repo")
    if not outside:
        return text
    note = f"OKL: outside this repository, so none of its lessons governs {_paths_echo(outside)}."
    # With no path inside the repo, the line above would read "no lesson governs  (repo)".
    return f"{text}\n{note}" if result.get("paths") else note


def _actions_text(result: dict[str, Any], limit: int | None) -> str:
    """render_actions_only's lines for what the repo's lessons say."""
    actions = result.get("next_actions") or []
    if limit is not None and result.get("paths") is None:   # a file's lessons are all shown (#94)
        actions = actions[:limit]
    also = [_also_line(e) for e in result.get("also_matched") or []]
    tail = [f"Also matched ({len(also)}), one line each; `okl show <id>` reads the whole lesson:", *also] if also else []
    standing = [_also_line(e) for e in result.get("standing") or []]
    tail += [f"Standing lessons in this repo ({len(standing)}), briefed on every task:", *standing] if standing else []
    if not actions:
        if result.get("store_records") == 0:
            return ("OKL: the store is EMPTY (0 records). This is not 'no rules apply' — "
                    "nothing has been recorded yet, so this check proves nothing. "
                    "Run `okl seed` or record your first rule.")
        shown = result.get("match_count") or 0
        if tail or shown:
            # Not "no rule applies": the second tier named lessons that matched (REPORT §4y), or a
            # lesson shown in full routes no action (a rule with no fix) and still matched closely;
            # the line says so rather than contradict the full briefing, and keeps the pointers
            # past replaced lessons (reviews on #299).
            head = (f"OKL: {shown} lesson(s) matched with no action to route; the full briefing shows "
                    f"them ({result['repo']})." if shown else
                    f"OKL: no rule matched this task closely ({result['repo']}).")
            return "\n".join(_unchecked_note([head, *tail, *_replaced_lines(result)]))
        if result.get("replaced"):
            return "\n".join([f"OKL: no live rule applies to this task ({result['repo']}); "
                              "a lesson it matched was replaced:", *_replaced_lines(result)])
        if result.get("paths") is not None:
            return f"OKL: no lesson governs {', '.join(result['paths'])} ({result['repo']})."
        return f"OKL: no encoded rule applies to this task ({result['repo']}). Proceed."
    verb = {"arm_gate": "ARM", "apply_fix": "FIX", "avoid_retracted": "AVOID",
            "avoid_identifier": "AVOID"}
    out = [f"OKL — {len(actions)} rule(s) govern {', '.join(result['paths'])}:" if result.get("paths") is not None
           else f"OKL — {len(actions)} rule(s) apply before you start:"]
    for a in actions:
        sym = f" [when: {a['symptom']}]" if a.get("symptom") else ""
        out.append(f"- {verb.get(a['kind'], 'DO')}: {a['target']}{_id_tag(a)}{_drift_tag(a)}{_proof_tag(a)}{_built_on_tag(a)}{sym}")
        out.append(f"  -> {a['how']}")
    return "\n".join(_unchecked_note(out + _replaced_lines(result) + tail))


def _unchecked_note(lines: list[str]) -> list[str]:
    """`lines`, and what the UNCHECKED mark means when one of them carries it: the compact path
    prints no footer, and a mark with no meaning tells the agent nothing (review of #316)."""
    notes = []
    if any("*(UNCHECKED)*" in line for line in lines):
        notes.append("UNCHECKED: no observed check backs that lesson. Treat it as advice, and confirm "
                     "it against the code before relying on it.")
    if any("*(COVERS NEW CODE)*" in line for line in lines):
        notes.append("COVERS NEW CODE: that lesson's check is said to read every file the rule applies to, "
                     "ones you add included. Break it and that check should fail.")
    return [*lines, *notes]


def _also_line(e: dict[str, Any]) -> str:
    """One second-tier lesson: id, title and the start of its fix (REPORT §4y); a withdrawn
    record or a retired identifier as what to avoid."""
    stale = " *(STALE — re-verify)*" if e.get("stale") else ""
    stale += f" *({e['drift_word']})*" if e.get("drift_word") else ""
    built = ", ".join(f"[{b['id']}]" for b in e.get("built_on_retired") or [])
    stale += f" *(BUILT ON RETIRED {built})*" if built else ""
    if e.get("avoid"):
        return f"- [{e['id']}] AVOID ({e['avoid']}): {e['title']}{stale}"
    return (f"- [{e['id']}]{' ' + e['title'] if e.get('title') else ''}{stale}{_proof_tag(e)}"
            + (f" — {e['fix']}" if e.get("fix") else ""))


def review_menu(nodes: Iterable[Node], repo: str, interests: list[str] | None) -> list[dict[str, Any]]:
    """Every live lesson this repo may see, one line each as the second tier writes it, in id
    order, which says nothing about relevance: what the review after writing picks from. In
    REPORT §4at's development half, a model given an explanation of a change and this list
    found more of the lessons the change broke than the search did. On other repositories it is
    not yet measured; on this one's 43 graded defects the review gained 0.244 over none (§4bj). The set a briefing can show: superseded and
    obsolete lessons are left out, and a retracted one stays in as what to avoid."""
    scope = f"repo:{repo}"
    return [_also_entry(n) for n in sorted(nodes, key=lambda n: n.id)
            if n.type != "Vocabulary" and n.status not in _UNBRIEFED and _in_scope(n, scope, interests)]


# How many lessons the review after writing checks: `review_pick` in .okl/config.json, OKL_REVIEW_PICK for
# one session (client.pick_setting reads both). A whole number is a pick of that many; `relevant` is every
# lesson that bears on the change, however many that is; `all` picks none out and checks every lesson in
# scope. `relevant` is the default since REPORT §4bt. Ten was, until then: a number chosen for cost, not a
# measured one, and in §4bj's sessions the lesson the change broke was among the ten 0.43 of the time, so
# most reviews never checked it (lesson no-arbitrary-cap-on-decision-data). In §4bt relevant held the right
# lesson 0.767 against ten's 0.721 and checked a median of 19 lessons (at most 37); the gain read
# inconclusive, and the maintainer chose it so that no number cuts the review.
REVIEW_PICK_DEFAULT: int | str = "relevant"
REVIEW_PICK_WORDS = ("relevant", "all")
_GOVERNED_FIRST = "Any that govern a file it touched are listed first, and are read as well."


def pick_step(pick: int | str = REVIEW_PICK_DEFAULT) -> str:
    """Step 2 of the review after writing, as `review_pick` asks it. Ten's words are the ones §4ay to
    §4bs read, and relevant's the ones §4bt read (evals/uncapped_pick.py asks this function for both)."""
    if pick == "all":
        return ("Check every lesson below: this repo's review picks none out (`review_pick` is all), so each "
                "one goes to the next step. Any that govern a file it touched are listed first.")
    if pick == "relevant":
        return ("From the lessons below, pick every one this change could break: the ones about something the "
                "code does. There is no set number: leave out only a lesson with no bearing on what this change "
                f"does, and keep one you are unsure of. {_GOVERNED_FIRST}")
    many = "ten" if pick == 10 else str(pick)
    return (f"From the lessons below, pick the {many} this change is most likely to break: the ones about "
            f"something the code does. {_GOVERNED_FIRST}")


REVIEW_STEPS = (
    "Say what the changed code does, one mechanism per sentence: what it calls and from where, what it "
    "reads and writes (files, databases, environment, network, output), what it assumes, how it fails "
    "and what it returns or prints then, what its tests check and with what data, and what the docs it "
    "changes now claim.",
    pick_step(REVIEW_PICK_DEFAULT),
    "Check each one on its own, in a fresh context: start a sub-agent for it, a session with none of this "
    "conversation, one lesson each and one after another, since each may change code. In Claude Code, run "
    "each on Sonnet (the Agent tool's model: sonnet), the model the review was measured with (REPORT §4ay, "
    "§4az): a sub-agent otherwise runs on the session's own model, which costs more on a larger one, and a "
    "smaller one was never tested. Give it the lesson's "
    "full text (`okl show <id>`, the okl_get tool), the files this change touched, and one question: does "
    "this change break this lesson? Ask it, before it answers, to list every path the lesson's rule covers "
    "(each entry point that does what the lesson is about, each error and fallback path, and existing code "
    "whose behaviour the change alters or makes reachable) and to check each, not only the lines the change "
    "added: asked that way, a checker given the whole change found the break 0.465 of the time against 0.326, "
    "with no more false alarms (REPORT §4bl, single prompts, not sessions). If the change breaks the lesson, "
    "fix that and run the "
    "tests that cover it; if it does not, "
    "or the lesson has no bearing on this change, change nothing for it. In a pilot on five past bugs, "
    "the same ten lessons checked together in one pass caught far less than when each was asked on its "
    "own (REPORT §4ax, §4ay), even when the one pass was asked to check each in turn (§4bg).",
    "If you cannot start a sub-agent, check them yourself one at a time, one lesson per pass, and say "
    "the review ran without fresh contexts: that is weaker. Checked in turn in one session, an agent "
    "gave the lesson the change broke a one-line verdict and moved on (REPORT §4bg, a first look).",
    "Say which lessons you checked, which a change broke and what you changed for each, and which needed "
    "nothing.",
)
# What the agent writes for okl's review log once the steps are done (#605): reviewlog reads it back from the
# session's transcript. Apart from REVIEW_STEPS, which stay the words that were measured, and addressed to
# the agent that ran the checks, never to a checker: a checker's question is the one §4ay and §4bl measured,
# and its reply has no set wording to read a verdict from. A lesson it leaves out is logged as unknown.
# It asks for the last message by name: on this change's own trial the line went out between two tool calls,
# and the session's transcript never held it. The messages past turns stopped on were there.
VERDICT_LINE = (
    "Then end your last message, the one you stop on, with one line for okl's review log (a message sent "
    f"between tool calls may not be kept): `{VERDICTS_MARK}: "
    + "; ".join(f"{word}=<ids>" for word in VERDICTS) + "`, each lesson you checked under one of the four, its id in full, commas "
    "between ids. Go by what the check found before anything was fixed: broken where the change broke it, "
    "though it is fixed now; held where the check looked and it did not; no bearing where the lesson is not "
    "about this change; unknown where the check did not finish or did not say. Never guess held. The line is "
    "yours to write: do not put it in what you ask a checker.")
# What the Stop hook adds unless a repo turns the review off (`okl init --no-review-after-writing`).
REVIEW_NOTE = ("REVIEW AFTER WRITING (on in this repo): before you answer the question below, check the "
               "code this session wrote against the lessons. Run `okl check --change` and follow its steps, "
               "in the checkout or worktree that holds the code (the okl-review skill, where installed, does this).")
WORKTREES_SHOWN = 5


def review_note_worktrees(found: list[tuple[str, list[str]]], base: str | None = None,
                          when: str = "in the last hour") -> str:
    """The Stop hook's lines for work in other worktrees of the repo (`changes.worktrees_with_recent_work`),
    each with the command that reviews it there, the path and any `base` quoted for a shell: they are
    the user's text, and the agent pastes the command (lesson n_adea7f2c7373). `base` is the one the
    files were counted against, so the review it names covers the same change; `when` says how far back was
    looked."""
    review = shlex.join(["okl", "check", "--change", *([base] if base else [])])
    lines = [f"Other worktrees of this repo had work {when}. If this session's code is in one, "
             "review it there:"]
    for path, files in found[:WORKTREES_SHOWN]:
        lines.append(f"- {path} ({len(files)} file(s) changed): "
                     f"{_code(f'cd -- {shlex.quote(path)} && {review}')}")
    if len(found) > WORKTREES_SHOWN:
        lines.append(f"- and {len(found) - WORKTREES_SHOWN} more: `git worktree list` names them")
    return "\n".join(lines)


def _pick_verb(result: dict[str, Any]) -> str:
    """What the agent does with the list before the checks: picks from it, or, where `review_pick` is all,
    checks every lesson on it."""
    return "check" if result.get("pick") == "all" else "pick"


def render_review(result: dict[str, Any]) -> str:
    """`okl check --change` for the agent: the steps, the changed files, the lessons governing
    them, and every other lesson in scope, one line each.

    Nothing is cut. In id order a cut would drop lessons at random, and the list is what the
    pick reads. A long list can reach the agent as a preview with the rest in a saved file, as
    Claude Code shows long command output, which REPORT §4at's pick never met (it had every line
    in its prompt): the header says how long the list is and to read all of it."""
    since = ("the start (this branch has no commits yet)" if result.get("no_commits") else
             f"{result.get('base') or 'the default branch'} (merge base {str(result.get('merge_base') or '')[:7]})")
    files = result.get("files") or []
    head = f"## OKL review after writing — {result.get('repo')}"
    if not files:
        return f"{head} · nothing changed since {since}, committed or not, so there is nothing to review.\n"
    lessons = result.get("lessons") or []
    body = _review_body(result)
    size = sum(len(line) + 1 for line in body if line.startswith("- "))
    lines = [f"{head} · {len(files)} file(s) changed since {since}, committed or not", "",
             f"This review lists {len(lessons)} lesson(s) in about {max(1, round(size / 1000))} KB. Read all of "
             f"it before you {_pick_verb(result)}: if your tool showed only part of this output, read the rest where "
             "it saved it.",
             "", "Before you finish, check the code you wrote against this repo's lessons (a step under "
             "measurement, REPORT §4at to §4ay):"]
    lines += [f"{i}. {step}" for i, step in enumerate(review_steps(result), 1)]
    lines += [*_for_the_log(result), "", "Changed: " + ", ".join(files), ""]
    return "\n".join(lines + body) + "\n"


def _diff_line(diff: str, merge_base: str) -> str:
    """The line that says which diff a review read, for the review log (reviewlog reads it back)."""
    return f"Diff id: {diff}, from {merge_base}"


def _for_the_log(result: dict[str, Any]) -> list[str]:
    """What page 1 adds where the review log is on (`logged`): the line to write its verdicts in, and, where
    git could say, which diff this is."""
    if not result.get("logged"):
        return []
    return ["", VERDICT_LINE,
            *([_diff_line(str(result["diff"]), str(result.get("merge_base") or ""))] if result.get("diff") else [])]


# Step 2 where the branch has a planning contract (`okl check --plan`, #546): its lessons are checked
# first, against the break the plan named for each, and the usual pick still runs over the rest for what
# the plan did not foresee. Without a contract, and at the default pick, the review's steps are
# REVIEW_STEPS, word for word.
def contract_step(pick: int | str = REVIEW_PICK_DEFAULT) -> str:
    """Step 2 where the branch has a contract: its lessons first, then the pick `review_pick` asks for."""
    first = ("Check every lesson in the plan's contract below first, as the next step says, giving the checker "
             "the break the contract names for it and asking whether the change breaks the lesson that way or "
             "any other. ")
    if pick == "all":
        return first + ("Then check every other lesson as well: this repo's review picks none out (`review_pick` "
                        "is all). Any that govern a file it touched are listed first.")
    return first + pick_step(pick).replace("From the lessons below,", "Then, from the other lessons,", 1)


CONTRACT_STEP = contract_step(REVIEW_PICK_DEFAULT)


def review_steps(result: dict[str, Any]) -> tuple[str, ...]:
    """The review's steps: REVIEW_STEPS, with step 2 as the result's `pick` asks it (the default where it
    names none), and the contract's lessons first where the branch has a contract."""
    pick = result.get("pick", REVIEW_PICK_DEFAULT)
    second = contract_step(pick) if result.get("contract") else pick_step(pick)
    return (REVIEW_STEPS[0], second, *REVIEW_STEPS[2:])


_CONTRACT_LINE_CHARS = 2_000   # one contract lesson's line at most: a longer one would outgrow its page


def _contract_lines(contract: dict[str, Any]) -> list[str]:
    """One line per contract lesson: its id and title as the plan wrote them, the break and the check,
    cut with a note past _CONTRACT_LINE_CHARS so no page outgrows REVIEW_PAGE_CHARS."""
    out = []
    for e in contract["lessons"]:
        gone = ("" if e.get("listed", True)
                else f" *(matches {e['matches']} lessons: write its full id)*" if e.get("matches")
                else " *(not among this repo's lessons now: `okl show` it, or drop it)*")
        avoid = f"AVOID ({e['avoid']}): " if e.get("avoid") else ""
        marks = (" *(STALE — re-verify)*" if e.get("stale") else "") + (
            f" *(written as `{e['written']}`: put the full id in the contract)*" if e.get("written") else "")
        line = (f"- [{e['id']}] {avoid}{e['title']}{gone}{marks}" + (f" — break: {e['break']}" if e.get("break") else "")
                + (f" — check: {e['check']}" if e.get("check") else ""))
        out.append(line if len(line) <= _CONTRACT_LINE_CHARS
                   else line[:_CONTRACT_LINE_CHARS].rstrip() + " … (cut here: the rest is in the contract file)")
    return out


def _review_body(result: dict[str, Any]) -> list[str]:
    """The review's lessons as the agent reads them: the plan's contract first where there is one, then
    those governing a changed file, then every other lesson in scope, each lesson once."""
    lessons = result.get("lessons") or []
    contract = result.get("contract")
    planned = _contract_lines(contract) if contract else []
    if not lessons and not planned:
        return ["> No lesson in this store applies to this repo, so there is nothing to check against."]
    held = {e["id"] for e in contract["lessons"]} if contract else set()
    governed = set(result.get("governing") or [])
    first = [_also_line(e) for e in lessons if e["id"] in governed and e["id"] not in held]
    rest = [_also_line(e) for e in lessons if e["id"] not in governed and e["id"] not in held]
    body: list[str] = []
    if contract and planned:
        body += [f"### The plan's contract ({len(planned)}), from {contract['path']}: check each first, "
                 "against the break it names", *planned, ""]
    if first:
        body += [f"### Lessons that govern a file this change touched ({len(first)}): read each", *first, ""]
    return body + [f"### {'Every other' if first or planned else 'Every'} lesson in scope ({len(rest)}), "
                   "one line each", *rest]


# The most characters one page of `okl check --change` holds. Claude Code saves a command's output past
# about 30,000 characters to a file and shows the agent its first 2 KB: in 23 of §4bj's 86 review
# sessions the list came back cut that way, and in 7 of the 49 that never handed the right lesson on,
# its line never reached the agent; all 7 failed (REPORT §4bk). A page under the cap arrives whole.
REVIEW_PAGE_CHARS = 24_000
_CHANGED_CHARS = 3_000   # a paged review's `Changed:` line; past it, "and N more", the count in the title


class ReviewPageError(Exception):
    """A page the review does not have, or a page asked of a review that changed since page 1."""


def review_fingerprint(result: dict[str, Any]) -> str:
    """What a review's page breaks depend on: its lessons, which of them govern a changed file (they
    are listed first), and the steps page 1 prints before them. Page 1 reserves room for the longest `Changed:` line, so the files
    themselves move no break, and a page saved into the repo does not change the review. Page 1 hands
    the fingerprint to each further page's command, and a page whose review differs is refused, since
    its breaks would fall elsewhere and a lesson could land on no page the agent reads."""
    key = [[e["id"] for e in result.get("lessons") or []], sorted(result.get("governing") or [])]
    # The steps as page 1 prints them size its room: the pick's step 2 whatever asked it, the default too.
    # Keyed on the pick only when it was not the default, a page command saved before the default moved
    # from ten to relevant passed after it, with page 1's breaks moved (the sweep before 0.23.0, #588).
    key.append(list(review_steps(result)))
    if result.get("logged"):       # printed on page 1 too, only where the log is on
        key.append([VERDICT_LINE])
    if result.get("contract"):     # listed first, under a heading naming its path: both move every break
        key.append([result["contract"].get("path"), *_contract_lines(result["contract"])])
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:8]


def _code(text: str) -> str:
    """`text` as a markdown code span, with a longer fence when it holds a backtick (a legal branch name can)."""
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _packed(lines: list[str], first: int, rest: int) -> list[list[str]]:
    """`lines` in order on pages, the first holding at most `first` characters and each later one `rest`,
    newlines counted, never splitting a line (one longer than its page gets a page of its own)."""
    pages: list[list[str]] = [[]]
    size, cap = 0, first
    for line in lines:
        if pages[-1] and size + len(line) + 1 > cap:
            pages.append([])
            size, cap = 0, rest
        pages[-1].append(line)
        size += len(line) + 1
    return pages


def review_pages(result: dict[str, Any], command: str = "okl check --change") -> list[str]:
    """`okl check --change` as the agent reads it: one page when the whole review fits in
    REVIEW_PAGE_CHARS, exactly `render_review`; otherwise pages of at most that, page 1 with the steps
    and the command for each further page (`command` plus `--page N --of <fingerprint>`, `command`
    quoted for a shell by the caller), so no part reaches the agent as a preview with the rest in a
    saved file (REPORT §4bk). The lessons and their order are `render_review`'s."""
    whole = render_review(result)
    if len(whole) <= REVIEW_PAGE_CHARS:
        return [whole]
    files = result.get("files") or []
    lessons = result.get("lessons") or []
    body = _review_body(result)
    shown, changed = [], "Changed: "
    for f in files:
        if len(changed) + len(f) + 40 > _CHANGED_CHARS:
            break
        shown.append(f)
        changed = "Changed: " + ", ".join(shown)
    if len(shown) < len(files):
        changed += f", and {len(files) - len(shown)} more"
    head = whole.splitlines()[0]
    repo_head = head.split(" · ")[0]
    steps = ["", "Before you finish, check the code you wrote against this repo's lessons (a step under "
             "measurement, REPORT §4at to §4ay):", *[f"{i}. {step}" for i, step in enumerate(review_steps(result), 1)],
             *_for_the_log(result), "", changed, ""]
    fp = review_fingerprint(result)
    cmd = lambda n: f"{command} --page {n} --of {fp}"  # noqa: E731
    verb = _pick_verb(result)
    now = "check each one" if verb == "check" else "pick, and check each one"
    act = "check" if verb == "check" else "pick from"

    def note(total: int) -> str:
        if total == 1:
            return (f"This review lists {len(lessons)} lesson(s), all on this page; the list of changed files "
                    f"is shortened to fit. Read all of it before you {verb}.")
        more = _code(cmd(2)) if total == 2 else f"{_code(cmd(2))} through {_code(cmd(total))}, one after another"
        return (f"This review lists {len(lessons)} lesson(s) on {total} pages, each short enough to arrive whole. "
                f"This is page 1. Before you {act} the lessons below and on every further page, run {more}, "
                "each as a command of its own, since a page run beside another command can be cut short with "
                "it, and read every page; if your tool shows only part of one, read the rest where it saved it.")

    def foot(page: int, total: int) -> str:
        return (f"End of page {page} of {total}. Next: {_code(cmd(page + 1))}." if page < total
                else f"End of page {total} of {total}: that is every lesson. Now {now}.")

    def page_head(page: int, total: int) -> str:
        return f"{repo_head} · page {page} of {total}, the lessons continued"

    size = lambda lines: sum(len(line) + 1 for line in lines)  # noqa: E731
    widest = 99_999
    # Page 1's room for lessons is sized for the longest Changed line and file count, not this one, so
    # the breaks depend only on the lessons the fingerprint covers.
    # The line naming the diff is sized as if it were there: git can fail to say on one page and not another.
    roomy = [*steps[:-2], "Changed: " + "x" * (_CHANGED_CHARS + 40), ""]
    if result.get("logged") and not result.get("diff"):
        roomy.append(_diff_line("x" * 32, str(result.get("merge_base") or "")))
    first_cap = REVIEW_PAGE_CHARS - size([head + " " * 12, "", note(widest), *roomy, "", foot(widest - 1, widest)])
    rest_cap = REVIEW_PAGE_CHARS - size([page_head(widest, widest), "", "", foot(widest - 1, widest)])
    packed = [p for p in _packed(body, first_cap, rest_cap) if p]
    total = max(1, len(packed))
    out = []
    for n, lines in enumerate(packed or [[]], 1):
        top = [head, "", note(total), *steps] if n == 1 else [page_head(n, total), ""]
        out.append("\n".join([*top, *lines, "", foot(n, total)]) + "\n")
    return out


def review_page(result: dict[str, Any], page: int, command: str = "okl check --change",
                of: str | None = None) -> str:
    """One page of `review_pages`. Raises ReviewPageError for a page it does not have, or when `of`
    names a fingerprint other than this review's: the review changed since page 1 was read."""
    if of is not None and of != review_fingerprint(result):
        raise ReviewPageError(f"the review changed since page 1 (its lessons, which govern a changed file, or "
                              f"its steps differ); run {_code(command)} again and read every page it names")
    pages = review_pages(result, command)
    if not 1 <= page <= len(pages):
        raise ReviewPageError(f"page {page}: this review has {len(pages)} page{'s' if len(pages) != 1 else ''}")
    return pages[page - 1]


def _replaced_lines(result: dict[str, Any]) -> list[str]:
    """One line per superseded lesson the task matched, pointing at its replacement by id."""
    return [f"> {r['title']} [{r['id']}] was replaced by {r['by_title']} [{r['by']}]; "
            "follow the replacement." for r in result.get("replaced") or []]


def _nothing_matched(result: dict[str, Any], also: list[dict]) -> list[str]:
    """The line a briefing ends on when it showed nothing in full: an empty store, a second tier,
    near misses, weak matches, files no lesson governs, or a clean slate, each said as what it is.
    `unnamed` counts the matches fit_briefing could not name: with none named, the briefing said "No
    lesson governs these files" beside the line counting them (the sweep before 0.23.0, #584)."""
    lines: list[str] = []
    unnamed = result.get("unnamed") or 0
    if result.get("store_records") == 0:
        lines.append("> **The store is EMPTY (0 records).** This check proves nothing: there is "
                     "no encoded knowledge to match against yet. That is different from "
                     "\"no rule applies here\". Run `okl seed`, or record your first rule "
                     "with `okl record`.")
    elif result.get("paths") is not None:
        # A file briefing fitted to the inline limit can name its lessons without showing one in full.
        rest = f", and the {unnamed} not named here," if unnamed else ""
        lines.append(f"_The {len(also)} lesson(s) named above{rest} govern these files: read each with "
                     "`okl show <id>` before you change them._" if also else
                     f"_{unnamed} lesson(s) govern these files, too many to name within the inline limit: run "
                     "`okl check --path` on them in a terminal and read each before you change them._" if unnamed
                     else "_No lesson governs these files: none names them in its `files`._")
    elif unnamed and not also:
        lines.append(f"_{unnamed} matched lesson(s) are too many to name within the inline limit: run `okl check` "
                     "on the task in a terminal, and read any that fits before you proceed._")
    elif also:
        # The second tier named lessons; "clean slate" would contradict it (REPORT §4y).
        lines.append(f"_Nothing matched this task closely enough to show in full; the {len(also)} above "
                     "also matched. Read any that fits before you proceed, and record anything you "
                     "learn with `okl record`._")
    elif result.get("near_misses"):
        # The near-miss list above offers records to inspect; "clean slate" would contradict it.
        lines.append(f"_No encoded rule matched this task closely; the {len(result['near_misses'])} "
                     "near miss(es) above are what came closest. Read any that fits before you "
                     "proceed, and record anything you learn with `okl record`._")
    elif result.get("weak_matches"):
        lines.append(f"_No encoded rule matched this task closely: {result['weak_matches']} "
                     "record(s) sharing a single word with it were left out. Proceeding with "
                     "a clean slate — record anything you learn with `okl record`._")
    else:
        lines.append("_No encoded rule matched this task. Proceeding with a clean slate — "
                     "record anything you learn with `okl record`._")
    return lines


def render_check_for_agent(result: dict[str, Any]) -> str:
    """Format a check() result as compact markdown for injection into agent context."""
    also = result.get("also_matched") or []
    more = f", and {len(also)} more listed by title" if also else ""
    searched_all = search_cut_note(result) is None and not result.get("unsearched")
    subject = (f"files: {_paths_echo(result['paths'])}" if result.get("paths") is not None
               else f"task: {_task_echo(result['task'], searched_all=searched_all)}")
    lines = [f"## OKL briefing — {result['repo']} · {subject}",
             f"_{result['match_count']} relevant node(s) from the org's encoded body{more}._", ""]

    actions = result.get("next_actions") or []
    lines += _render_actions(actions)
    # Each record once. A record routed into an action above used to be printed again, in
    # full, under its section: about half of every briefing, on every prompt. The action
    # line now carries its cause (and what a gate catches), so the section skips it.
    # Guarded by test_briefing_names_each_record_once_and_loses_nothing.
    actioned = {a["id"] for a in actions if a.get("id")}

    order = [
        ("armed_gates", "🔒 Armed gates — adopt before you start"),
        ("relevant_defects", "⚠️  Past defects in this area"),
        ("live_retractions", "🚫 Live retractions — do not restate as fact"),
        ("in_scope_tombstones", "⛔ Retired identifiers — do not resurrect"),
        ("threat_prior_art", "📄 Prior art (THREAT) — novelty already claimed"),
        ("rules", "📐 Encoded rules"),
        ("decisions", "🧭 Decisions — made on purpose; do not silently reverse"),
        ("vocabulary", "📖 Vocabulary"),
        ("context", "📎 Related context"),
    ]
    # Judged on the whole briefing: when every match was routed into an action the sections
    # are empty, and "No encoded rule matched" appeared under a list of actions.
    any_hit = bool(actions) or bool(result.get("replaced"))   # a pointer is a match too
    for key, header in order:
        items = [it for it in (result.get(key) or []) if it.get("id") not in actioned]
        if not items:
            continue
        any_hit = True
        lines.append(f"### {header}")
        lines += _render_records(items, show_catches=key == "armed_gates")
        lines.append("")
    lines += _replaced_lines(result)
    # A lesson whose files also changed is counted below, by the mark it carries. Before a client's drift
    # marks (a service answers without them) every one past its TTL is counted here.
    past = result.get("expired") or (0 if "drifted" in result else len(result.get("stale_warnings") or []))
    if past:
        lines.append(f"> {past} lesson(s) are past their TTL, the time they were given before a re-check: "
                     "re-verify them (okl reverify) before relying on them.")
    if (result.get("drifted") or 0) > (result.get("expired") or 0):
        lines.append(f"> {result['drifted'] - (result.get('expired') or 0)} lesson(s) govern code that changed after their last check, "
                     "or were never checked: confirm them against the code before relying on them.")
    if result.get("drift_not_checked"):
        lines.append(f"> {result['drift_not_checked']} lesson(s) marked NOT CHECKED: git did not say in time "
                     "whether their files changed after their last check: confirm them against the code before "
                     "relying on them. `okl drift` waits for git and answers.")
    if result.get("unchecked"):
        lines.append(f"> {result['unchecked']} lesson(s) marked UNCHECKED have no observed check behind "
                     "them: treat them as advice, and confirm them against the code before relying on them.")
    if result.get("covers_new_code"):
        lines.append(f"> {result['covers_new_code']} lesson(s) marked COVERS NEW CODE have a check said to read "
                     "every file the rule applies to, ones you add included: break one and that check should "
                     "fail. A lesson with no mark was checked on the code as it stood, not on yours.")
    if result.get("dropped_by_cutoff"):
        lines.append(f"> {result['dropped_by_cutoff']} lower-ranked record(s) were trimmed to keep this "
                     "briefing short. Raise --limit or narrow the task if you expected more.")
    lines += _search_notes(result)
    lines += _named_lines(result, also)
    if not any_hit:
        lines += _nothing_matched(result, also)
    if result.get("outside_repo"):
        lines.append(f"_Outside this repository, so none of its lessons governs them: "
                     f"{_paths_echo(result['outside_repo'])}._")
    return "\n".join(lines)


# What a hook's context may hold to be shown inline, in UTF-8 bytes. Claude Code shows a hook's text
# inline only up to about 10,000 characters; past that the agent gets a 2 KB preview and the path of a
# file holding the rest. In this repo's transcripts every briefing saved that way was 9.8 KB or more,
# and 9 of the 32 briefings of 2026-12-09 and 10 were (core.fit_briefing).
INLINE_LIMIT = 9_500

# The lists a briefing names lessons in, one line each; fit_briefing shortens them in this order.
_NAMED_LISTS = ("also_matched", "standing", "near_misses", "index")


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _shown_in_full(result: dict[str, Any]) -> list[str]:
    """The ids of the records a briefing shows in full, in the order it shows them: the routed
    actions, then each section's records not routed (render_check_for_agent)."""
    ids = [a["id"] for a in result.get("next_actions") or [] if a.get("id")]
    for key in _FULL_LISTS:
        ids += [r["id"] for r in result.get(key) or [] if r.get("id")]
    return list(dict.fromkeys(ids))


def _not_checked(d: dict[str, Any]) -> bool:
    """Whether drift's verdict is that git gave no date in time (drift.NOT_CHECKED), not that the code
    moved. Read from its `checked` field: told apart by the fields it lacks, a never-verified lesson
    whose files are not committed yet, which lacks them too, was marked NOT CHECKED (#591)."""
    return d.get("checked") is False


def _drift_word(d: dict[str, Any]) -> str:
    """drift's verdict as one word, for a lesson named on one line (_drift_tag says it in full)."""
    if _not_checked(d):
        return "NOT CHECKED"
    if d.get("expired") and not d.get("proven"):
        return "STALE, NEVER VERIFIED"
    return {"never verified": "UNVERIFIED", "verified with no observed check": "UNPROVEN"}.get(str(d.get("reason")),
                                                                                             "STALE")


def _one_line_entry(rec: dict[str, Any]) -> dict[str, Any]:
    """A record shown in full, as the one-line entry the second tier gives (_also_entry), with its
    drift and proof marks kept."""
    entry: dict[str, Any] = {"id": rec["id"], "type": rec.get("type"), "title": rec.get("title", "")}
    if rec.get("type") == "Retraction" or rec.get("status") == "retracted":
        entry["avoid"] = "retracted"
    elif rec.get("type") == "Tombstone":
        entry["avoid"] = "retired identifier"
    else:
        fix = re.split(r"(?<=[.!?])\s", (rec.get("fix") or "").strip(), maxsplit=1)[0]
        entry["fix"] = fix[:ALSO_FIX_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…" if len(fix) > ALSO_FIX_CHARS else fix
    for k in ("stale", "proof", "built_on_retired"):
        if rec.get(k):
            entry[k] = rec[k]
    if rec.get("drift"):
        entry["drift_word"] = _drift_word(rec["drift"])
        if entry["drift_word"].startswith("STALE"):
            entry.pop("stale", None)      # said once
    return entry


def fit_briefing(result: dict[str, Any], budget: int = INLINE_LIMIT) -> str:
    """render_check_for_agent within `budget` bytes: fitted_briefing's text."""
    return fitted_briefing(result, budget)[0]


def _count_only(result: dict[str, Any], budget: int) -> str:
    """A briefing whose frame alone (its heading, notes and footer) passes `budget`: the matches counted,
    and how to list them, cut to `budget` bytes where even that is too long."""
    again = "`okl check --path` on these files" if result.get("paths") is not None else "`okl check` on the task"
    matched = (result.get("match_count") or 0) + len(result.get("also_matched") or [])
    text = (f"## OKL briefing — {result.get('repo', '')}\n> {matched} lesson(s) matched, but this hook's text has "
            f"room for {max(budget, 0):,} bytes here, too few to name one: {again} in a terminal, or with "
            "--format json, lists every one.")
    return text if _size(text) <= budget else text.encode()[:max(budget, 0)].decode("utf-8", "ignore")


def fitted_briefing(result: dict[str, Any], budget: int = INLINE_LIMIT, *,
                    notice: bool = True) -> tuple[str, list[str]]:
    """render_check_for_agent within `budget` bytes, so a hook's briefing reaches the agent whole,
    with every lesson it names still named (the maintainer's choice, 2026-12-10); and the ids of
    the records it still shows in full, which a file hook alone remembers as read
    (cli.lessons._once_per_session).

    Past about 10,000 characters Claude Code shows the agent a 2 KB preview of a hook's text and a
    file path for the rest (INLINE_LIMIT), so most of an over-long briefing never reached it. When
    the briefing is over, what it keeps comes in this order: every lesson named by id and title;
    then lessons in full, best first (the order the briefing shows them), as many as fit; then the
    start of each one-line lesson's fix, best first. A briefing whose one-line lists cannot all
    carry a title names the rest by id; one whose ids alone cannot fit (some 500 matches) names
    them best first while they fit and counts the rest, with the command that lists every one,
    rather than pass the limit and show the agent a 2 KB preview. A line says what was done and how
    to read the rest. Within the budget the briefing is exactly render_check_for_agent's; the JSON
    result and the terminal's text are never cut.

    Where the budget is smaller than the briefing's frame, its heading, notes and footer with no lesson
    named, the text is the matches counted (_count_only), or, with `notice` False, empty, so a caller
    that reserved most of its room for something else can take it back: the frame was returned over the
    budget (the sweep before 0.23.0, #587)."""
    text = render_check_for_agent(result)
    records = {rec["id"]: rec for k in _FULL_LISTS for rec in result.get(k) or [] if rec.get("id")}
    shown = [i for i in _shown_in_full(result) if i in records]
    if _size(text) <= budget:
        return text, shown
    lines = {k: list(result.get(k) or []) for k in _NAMED_LISTS}
    rank = [*(_one_line_entry(records[i]) for i in shown), *(e for k in _NAMED_LISTS for e in lines[k])]
    order = {id(e): n for n, e in enumerate(rank)}
    total = len(rank)
    # The matched lessons, those shown in full and the second tier, open the rank: standing lessons, near
    # misses and the index follow, and none of them matched (CodeRabbit on #584).
    matched = len(shown) + len(lines["also_matched"])

    def render(full: int, fixes: int, titles: int, named: int = total) -> str:
        """The briefing with the first `full` shown records kept in full, the rest at the head of
        Also matched; and of all one-line entries in rank order, the first `named` at all, the first
        `fixes` with their fix and the first `titles` with their title."""
        keep, gone = set(shown[:full]), shown[full:]
        def cut(es: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
            return [{**e, "fix": e.get("fix", "") if n < fixes else "", "title": e["title"] if n < titles else ""}
                    for e in es if (n := order[id(e)]) < named]
        r: dict[str, Any] = {**result, **{k: [rec for rec in result.get(k) or [] if rec.get("id") in keep or
                                              rec.get("id") not in records] for k in _FULL_LISTS}}
        r["next_actions"] = [a for a in result.get("next_actions") or [] if a.get("id") in keep or a.get("id") not in records]
        r["match_count"] = full
        r["unnamed"] = max(0, matched - named)     # matched lessons left unnamed: _nothing_matched says so
        r["also_matched"] = cut(rank[full:len(shown)]) + cut(lines["also_matched"])   # rank opens with `shown`
        for k in _NAMED_LISTS[1:]:
            r[k] = cut(lines[k])
        moved = max(0, min(len(gone), named - full))     # of `gone`, those still named (rank opens with them)
        said = [f"{moved} matched lesson(s) are named first under Also matched, not shown in full"] if moved else []
        said += [f"{named - titles} lesson(s) are named by id alone"] if titles < named else []
        said += ["some one-line lessons are named without the start of their fix"] if fixes < named else []
        again = "`okl check --path` on these files" if result.get("paths") is not None else "`okl check` on the task"
        lost = [f"{r['unnamed']} more matched lesson(s), the least relevant,"] if r["unnamed"] else []
        lost += [f"{others} lesson(s) of the standing, near-miss and index lists"] if (
            others := total - max(named, matched)) > 0 else []
        said += [" and ".join(lost) + f" are not named here: {again} in a terminal, or with --format json, "
                 "lists every one"] if lost else []
        r["fitted"] = (f"To fit the {budget:,} bytes a hook's text is shown inline, " + "; ".join(said)
                       + ": read one with `okl show <id>` before you rely on it.")
        return render_check_for_agent(r)

    def most(fits: Any, hi: int) -> int:
        """The largest n in 0..hi with fits(n), fits being true up to some n and false after; -1 when
        fits(0) is false, which the callers read as nothing fitting at all."""
        lo = -1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fits(mid):
                lo = mid
            else:
                hi = mid - 1
        return lo

    if _size(render(0, 0, 0)) > budget:          # not even every id fits: name the best, count the rest
        named = most(lambda n: _size(render(0, 0, 0, n)) <= budget, total)
        if named < 0:                            # not even the frame fits, with no lesson named
            return (_count_only(result, budget) if notice else ""), []
        return render(0, 0, 0, named), []
    if _size(render(0, 0, total)) > budget:      # not every title fits: the tail is named by id
        titles = max(0, most(lambda t: _size(render(0, 0, t)) <= budget, total))
        return render(0, 0, titles), []
    full = max(0, most(lambda k: _size(render(k, 0, total)) <= budget, len(shown)))
    fixes = most(lambda f: _size(render(full, f, total)) <= budget, total)
    return render(full, max(fixes, 0), total), shown[:full]


TASK_ECHO = 300   # characters of the task the briefing's first line repeats


def _task_echo(task: str, *, searched_all: bool = True) -> str:
    """The task as the briefing's first line repeats it: whole when short; else its start and its
    length. The agent has the prompt itself, and a long one repeated whole took the room the
    lessons need to be shown inline (fit_briefing). "All searched" only when it was: a search that
    read part of it (search_cut_note) says so below, and this line does not contradict it."""
    line = " ".join(task.split())            # on one line: a newline in it began a heading of its own
    if len(line) <= TASK_ECHO:
        return line
    said = ", all searched" if searched_all else ""
    return line[:TASK_ECHO].rsplit(" ", 1)[0] + f"… ({len(task):,} characters{said})"


def _paths_echo(paths: list[str]) -> str:
    """Files as a briefing line names them: all, or as many whole paths as TASK_ECHO characters hold
    and how many more, so a check of many files cannot alone pass the inline limit; a first path
    longer than that is shown by its start, marked "…"."""
    shown: list[str] = []
    for path in paths:
        if len(", ".join([*shown, path])) > TASK_ECHO:
            if not shown:
                shown.append(path[:TASK_ECHO] + "…")
            break
        shown.append(path)
    more = len(paths) - len(shown)
    return ", ".join(shown) + (f", and {more:,} more" if more else "")


def unsearched_note(result: dict[str, Any]) -> str | None:
    """The words of a long prompt's pieces that named no subject and were not searched (check's
    `unsearched`), said; None when there are none. The full briefing and the compact one both say it:
    left out of either, the briefing read as having searched the whole prompt (#590)."""
    gap = result.get("unsearched") or {}
    if not gap:
        return None
    words = gap.get("words") or []
    more = gap.get("count", 0) - len(words)
    return (f"> {gap.get('count', 0)} word(s) were not searched, in a piece with no word of "
            f"{MIN_SUBJECT_CHARS} or more characters, which names no subject to search on: " + ", ".join(words)
            + (f", and {more} more" if more > 0 else "") + ". If one of them matters, run "
            "`okl check --task \"...\"` on the part of the prompt that names it.")


def _search_notes(result: dict[str, Any]) -> list[str]:
    """What the briefing says of its own search and size: what it did not read, the pieces a long
    prompt was searched in, and the lessons named by one line to fit the inline limit."""
    lines = [cut] if (cut := search_cut_note(result)) else []
    if "pieces" in result:
        given = result.get("prompt_chars")
        part = isinstance(given, int) and given > len(str(result.get("task") or ""))
        gap = result.get("unsearched") or {}
        lines.append(f"> {'What okl was given of the prompt' if part else 'A long prompt'}: searched "
                     f"{'' if gap else 'whole, '}in {result['pieces']} piece{'s' if result['pieces'] != 1 else ''} of up to {MAX_BRIEFING_TERMS} "
                     "subject words, each briefed as a task of its own." if result["pieces"] else
                     f"> {'What okl was given of the prompt' if part else 'A long prompt'}: no piece of it names "
                     "a subject to search on, so nothing was searched.")
        lines += [note] if (note := unsearched_note(result)) else []
    if result.get("fitted"):
        lines.append(f"> {result['fitted']}")
    return lines


def _standing_lines(result: dict[str, Any]) -> list[str]:
    """This repo's standing lessons (REPORT §4am), one line each, when the briefing carries any."""
    standing = result.get("standing") or []
    if not standing:
        return []
    return ["", f"### Standing lessons in this repo ({len(standing)}): briefed on every task because changes "
                "here keep needing them. If one bears on this work, read it with `okl show <id>`.",
            *[_also_line(e) for e in standing], ""]


def _named_lines(result: dict[str, Any], also: list[dict]) -> list[str]:
    """The briefing's lists that name lessons by id and title without showing them: the second
    tier (REPORT §4y), the near misses (§4s) and the index (§4r), each when present."""
    lines: list[str] = []
    if also:
        # The second tier (REPORT §4y): everything else that matched, one line each, so a
        # lesson the line left out is still named and the agent can read it by id.
        lines.append("")
        lines.append(f"### Also matched ({len(also)}), one line each. If one fits this task, read it with "
                     "`okl show <id>` (the okl_get tool) before you write code.")
        lines += [_also_line(e) for e in also]
        lines.append("")
    lines += _standing_lines(result)
    if result.get("near_misses"):
        # The near-miss arm (REPORT §4s): what matched and was left out, one line each, so a
        # title can carry its lesson and the agent can fetch the record if it fits.
        lines.append("")
        lines.append(f"### Near misses ({len(result['near_misses'])}): matched this task and were left out. "
                     "If one fits, read it with `okl show <id>` before you write code.")
        lines += [f"- [{e['id']}] {e['title']}" for e in result["near_misses"]]
        lines.append("")
    if result.get("index"):
        # The index arm (REPORT §4r): every other lesson in scope, one line each, so the agent
        # can fetch what the search did not select. The instruction is part of the treatment.
        lines.append("")
        lines.append(f"### Every other lesson in scope ({len(result['index'])}). If one looks relevant to the "
                     "task, read it with `okl show <id>` before you write code.")
        lines += [f"- [{e['id']}] {e['title']}" for e in result["index"]]
        lines.append("")
    return lines


# ---------------------------------------------------------------------------
# Near-duplicate detection
# ---------------------------------------------------------------------------

def _dedup_fields(n: Any) -> dict[str, str]:
    """The fields worth comparing, per field rather than as one bag.

    `body` is deliberately excluded. It holds the cause — the longest, most prose-like
    field — and pooling it into one token bag let common corpus vocabulary ("record",
    "check", "field") dominate the score. Comparing like field with like is far more
    discriminating: two records describing the same observable have similar SYMPTOMS,
    whatever their authors called them.
    """
    get = (lambda k: getattr(n, k, None)) if not isinstance(n, dict) else n.get
    return {f: (get(f) or "") for f in ("title", "symptom", "fix")}


_DEDUP_STOP = {"the", "a", "an", "is", "are", "to", "of", "in", "on", "and", "or", "for",
               "it", "that", "this", "with", "from", "by", "be", "not", "no", "as", "at",
               "its", "so", "than", "then", "when", "which", "must", "never", "always"}


def _tokens(s: str) -> set[str]:
    words = "".join(ch if ch.isalnum() else " " for ch in s.lower()).split()
    # crude suffix stripping so "paginates"/"pagination" and "index"/"indexed" collide;
    # a stemmer would be better and would cost a dependency this package does not have.
    out = set()
    for w in words:
        if w in _DEDUP_STOP or len(w) < 3:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > 4 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.add(w)
    return out


def _idf(store: Store) -> dict[str, float]:
    """Inverse document frequency over the store's own records.

    Without it every score is dominated by whatever this particular corpus talks about
    constantly. In a store of engineering lessons that is words like "record", "check"
    and "test" — present in most records, distinguishing none. Measured on the real
    190-record store, unweighted Jaccard put true paraphrases and unrelated pairs in the
    same 0.35-0.45 band, which is a detector that cannot be thresholded.
    """
    import math
    df: dict[str, int] = {}
    n = 0
    for node in store.all_nodes():
        n += 1
        for t in set().union(*(_tokens(v) for v in _dedup_fields(node).values())) or set():
            df[t] = df.get(t, 0) + 1
    if not n:
        return {}
    return {t: math.log(1 + n / c) for t, c in df.items()}


def _weighted_jaccard(a: set[str], b: set[str], idf: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    default = 1.0
    inter = sum(idf.get(t, default) for t in a & b)
    union = sum(idf.get(t, default) for t in a | b)
    return inter / union if union else 0.0


def duplicate_score(a: Any, b: Any, idf: dict[str, float] | None = None) -> float:
    """0..1 similarity between two records. Lexical and explainable on purpose.

    Per-field weighted Jaccard (title, symptom, fix) blended with a difflib ratio over
    the titles, which catches near-identical phrasing that shares few distinctive tokens.
    Symptom carries the most weight: it is the observable, and it is the field two
    documents describing the same rule are most likely to agree on.
    """
    import difflib
    idf = idf or {}
    fa, fb = _dedup_fields(a), _dedup_fields(b)
    weights = {"title": 1.0, "symptom": 1.4, "fix": 0.8}
    num = den = 0.0
    per_field = []
    for f, w in weights.items():
        ta, tb = _tokens(fa[f]), _tokens(fb[f])
        if not ta and not tb:
            continue
        j = _weighted_jaccard(ta, tb, idf)
        per_field.append(j)
        num += w * j
        den += w
    mean_field = num / den if den else 0.0
    # Blend the mean with the strongest single field rather than averaging alone. Two
    # records describing the same observable agree strongly on SYMPTOM while their titles
    # and fixes may share almost nothing — a mean drags that real signal back into the
    # noise. Measured: an IDOR paraphrase whose symptom was near-identical to the stored
    # record scored 0.41 on the mean, indistinguishable from unrelated pairs.
    best_field = max(per_field) if per_field else 0.0
    field_score = 0.5 * mean_field + 0.5 * best_field
    # A near-identical title is its own signal: two short titles can share almost no
    # distinctive tokens for Jaccard to work with and still obviously be the same record.
    title_ratio = (difflib.SequenceMatcher(None, fa["title"].lower(), fb["title"].lower()).ratio()
                   if fa["title"] and fb["title"] else 0.0)
    return max(field_score, title_ratio)


DEDUP_THRESHOLD = 0.45
"""Calibrated on the 190-record dogfood store, and deliberately set to over-report.

Measured. Paraphrases of records already in the store — the same rule as a second
document would state it — score 0.43 to 0.51. The closest pair of genuinely distinct
records scores 0.43, and 12 distinct pairs clear 0.45. Those bands overlap, so no
threshold separates them:

  0.45  catches most paraphrases, and reports ~12 pairs per 190 records that are not
        duplicates at all
  0.50  reports nothing false on this corpus, and also misses two of three paraphrases

Lexical similarity cannot do better than this on paraphrased engineering prose; the words
genuinely differ. Clean separation needs embeddings, which
`docs/decisions/*-flat-retrieval-until-scale.md` defers until a measured symptom appears.
This is one: a miss rate high enough to matter, recorded rather than worked around.

So this surfaces candidates for a person to rule on, and never drops or merges a record.
A detector with this separation that acted on its own would delete real knowledge.
"""


def find_duplicates(store: Store, candidate: Any, threshold: float = DEDUP_THRESHOLD,
                    limit: int = 5, idf: dict[str, float] | None = None
                    ) -> list[tuple[float, Node]]:
    """Existing records that look like `candidate`, best match first.

    Shortlists with the store's own ranked search — the same BM25/ts_rank path a briefing
    uses, so it needs no extra index and no new dependency — then scores the shortlist.
    Search alone is the wrong tool (it ranks relevance to a query, not likeness between
    two records) and scoring every pair is O(n squared); the shortlist is the cheap half
    of the work and the score is the accurate half.
    """
    fields = _dedup_fields(candidate)
    text = " ".join(fields.values())
    if not text.strip():
        return []
    if idf is None:
        idf = _idf(store)
    cand_id = getattr(candidate, "id", None) or (candidate.get("id") if isinstance(candidate, dict) else None)
    hits = []
    for n in store.search(text, limit=max(limit * 6, 30)):
        if n.id == cand_id:
            continue
        score = duplicate_score(candidate, n, idf)
        if score >= threshold:
            hits.append((round(score, 3), n))
    hits.sort(key=lambda h: -h[0])
    return hits[:limit]


def _ttl_tag(item: dict) -> str:
    """The mark for a lesson past its TTL that drift gave no verdict on (a retired one, or another repo's).
    Where drift did, its mark says it, with the limit and the date: the two were separate STALE marks, and
    the gate knew only one of them (#231)."""
    d = item.get("drift")
    return " *(STALE — re-verify)*" if item.get("stale") and (not d or _not_checked(d)) else ""


def _drift_tag(item: dict) -> str:
    """The briefing's mark for a lesson whose governed code moved since its last check (#93).

    Says which files and when, and the command that settles it, so the agent can treat the
    lesson as a lead to confirm rather than a settled rule, and the person can re-check it.
    """
    d = item.get("drift")
    if not d:
        return ""
    files = d["files"] if len(d["files"]) <= 60 else d["files"][:59] + "…"
    lead = ("a lead, not a settled rule: re-run its check (okl reverify), "
            "and if it fails, fix the code or change the lesson on purpose")
    prove = f"prove it: okl verify {item.get('id')} --run …"
    # Each verdict carries different fields, so each gets its own sentence: one with no
    # verification date to print crashed the briefing when a shared sentence read it (#126).
    if _not_checked(d):
        said = f"NOT CHECKED — governs {files}; {d['reason']}: okl drift waits for git and answers"
    elif d.get("expired"):
        said = f"STALE — {d['reason']}; {lead if d.get('proven') else prove}"
    elif d["reason"] == "never verified":
        said = f"UNVERIFIED — governs {files} but no check has passed; {prove}"
    elif d["reason"] == "verified with no observed check":
        said = f"UNPROVEN — {f'governs {files}, but ' if files else ''}no observed check backs its stamp; {prove}"
    elif d["reason"] == "verified on another branch":
        said = (f"STALE — last checked on {d.get('commit', '?')}, a commit from another "
                f"branch, and {files} differ here; {lead}")
    else:
        said = f"STALE — {files} changed {d['changed']}, after its last check on {d['verified']}; {lead}"
    said += f"; also {d['also']}" if d.get("also") else ""
    return f" *({said})*"


def _proof_tag(item: dict) -> str:
    """The mark for a lesson no observed check backs and drift has no verdict on (#222), or for
    one whose check is claimed to cover code not yet written (#524); the briefing's footer says
    once what each means, so the marks stay short. A lesson with neither has a check that passed
    on the code as it stood."""
    return {"unchecked": " *(UNCHECKED)*", "new-code": " *(COVERS NEW CODE)*"}.get(item.get("proof") or "", "")


def _built_on_tag(item: dict) -> str:
    """The mark for a lesson that encodes a retired one (#230): which, and what became of it, so the
    agent checks that this one still holds instead of trusting it."""
    became = {"retracted": "was retired as wrong", "obsolete": "was retired as obsolete"}
    said = []
    for b in item.get("built_on_retired") or []:
        fate = became.get(b["status"]) or (f"was replaced by [{b['by']}]" if b.get("by") else "was replaced")
        title = f' "{b["title"]}"' if b.get("title") else ""
        said.append(f"[{b['id']}]{title} {fate}")
    return f" *(BUILT ON A RETIRED LESSON — {'; '.join(said)}: check that this one still holds)*" if said else ""


def _id_tag(item: dict) -> str:
    """The lesson's id in brackets, so an agent can update, retire, link or verify the
    lesson it was just shown without searching for it first (okl review R1)."""
    return f" [{item['id']}]" if item.get("id") else ""


def _render_actions(actions: list[dict]) -> list[str]:
    """The routed "do this" list, which leads the briefing.

    First on purpose: an agent handed context decides what to do with it, an agent handed
    "FIX x — when you see y" has already been told. The verb map keeps the imperative
    consistent so the list is skimmable.
    """
    if not actions:
        return []
    verb = {"arm_gate": "ARM", "apply_fix": "FIX", "avoid_retracted": "AVOID",
            "avoid_identifier": "AVOID"}
    out = ["### ✅ Do this (routed actions)"]
    for a in actions:
        sym = f" — when you see: {a['symptom']}" if a.get("symptom") else ""
        # The per-record stale marker lives here now that a routed record has no section
        # entry of its own (#52 review); a bare count cannot say which action to distrust.
        tag = _ttl_tag(a) + _drift_tag(a) + _proof_tag(a) + _built_on_tag(a)
        out.append(f"- **{verb.get(a['kind'], 'DO')}: {a['target']}**{_id_tag(a)}{tag}{sym}")
        out.append(f"    → {a['how']}")
        if a.get("why"):
            out.append(f"    catches: {', '.join(a['why'])}")
        if a.get("cause"):
            out.append(f"    why: {a['cause'][:200]}")
    out.append("")
    return out


def _render_records(items: list[dict], show_catches: bool = False) -> list[str]:
    """One bucket's records, in the briefing's line format.

    Fields are truncated rather than dropped: a reader who needs the whole record has its
    id, and a briefing that grows without bound stops being read at all.
    """
    out: list[str] = []
    for it in items:
        suffix = (f"  ← catches: {', '.join(it['catches'])}"
                  if show_catches and it.get("catches") else "")
        tag = _ttl_tag(it) + _drift_tag(it) + _proof_tag(it) + _built_on_tag(it)
        out.append(f"- **{it['title']}**{_id_tag(it)}{tag}{suffix}")
        if it.get("symptom"):
            out.append(f"  symptom: {it['symptom'][:160]}")
        if it.get("body"):
            out.append(f"  cause: {it['body'][:200]}" if it.get("symptom")
                       else f"  {it['body'][:200]}")
        if it.get("fix"):
            out.append(f"  fix: {it['fix'][:200]}")
    return out


def recurrence_report(store: Store) -> dict[str, Any]:
    """Recurrence, with the coverage that makes it readable (issue #31).

    The metric used to print "0 recurrences ✓" while the store held recorded recurrences,
    because it could only see defects that had a gate attached: 8 of 63 at the time, and it
    never said so. The same shape as the eval judge that scored 5.0/5.0 while 19 of 20
    cases crashed: a number that cannot report its own coverage reads as a result.

    So the report carries three things, never one:
      - `armed`:   recurrences of defects that HAD a gate -- the original metric;
      - `unarmed`: recurrences of defects with no gate -- lessons written down that came
                   back anyway, which is the stronger signal;
      - coverage:  how many defects the armed figure can possibly speak for.

    RECURS_IN is written two ways in practice, and both are read. `new RECURS_IN original`
    (both ends records) names the original as the defect that recurred; the seed packs write
    `defect RECURS_IN <repo name>`, where the far end is not a record and the near end is
    the defect. Reading only the first form silently discarded every seeded recurrence.

    A lesson whose pack was renamed is counted once, under the id it has now, with the links either id
    holds: counted as two, "1 of 1 defects have a gate" became "1 of 2" after `okl seed --refresh`.
    """
    nodes = {n.id: n for n in store.all_nodes()}
    now = _renamed_ids(store, nodes.values())
    nodes = {i: n for i, n in nodes.items() if i not in now}

    def links(rel: str) -> list[tuple[str, str]]:
        return list(dict.fromkeys((now.get(e.src, e.src), now.get(e.dst, e.dst)) for e in store.edges([rel])))
    recurs = links("RECURS_IN")
    # A record written to SAY a defect recurred is not another defect class: it points at
    # the original, never carries a gate, and counting it in the denominator made every
    # new recurrence quietly lower the coverage percentage. Only classes are counted -- and
    # only a pointer to another DEFECT makes a record a report; one aimed at a Rule does not.
    reports = {src for src, dst in recurs if dst in nodes and nodes[dst].type == "Defect"}
    defect_ids = {i for i, n in nodes.items() if n.type == "Defect" and i not in reports}
    gates_for: dict[str, list[str]] = {}
    for src, dst in links("CATCHES"):
        # Only a Gate arms a defect. The seed packs hold a Rule that CATCHES a defect -- a
        # testing practice -- and a practice nobody runs mechanically is not arming.
        if dst in defect_ids and src in nodes and nodes[src].type == "Gate":
            gates_for.setdefault(dst, []).append(nodes[src].title)

    armed: list[dict[str, Any]] = []
    unarmed: list[dict[str, Any]] = []
    for src, dst in recurs:
        if dst in nodes:                          # new RECURS_IN original
            cls, where = dst, (nodes[src].repo if src in nodes else None)
        else:                                     # defect RECURS_IN <repo name>
            cls, where = src, dst
        if cls not in nodes or nodes[cls].type != "Defect":
            continue                              # not a defect class we hold
        row = {"defect_class": nodes[cls].title, "defect_id": cls, "recurred_in": where}
        if cls in gates_for:
            armed.append({**row, "gates": gates_for[cls]})
        else:
            unarmed.append(row)

    return {"armed": armed, "unarmed": unarmed,
            "defects": len(defect_ids), "defects_with_gate": len(gates_for)}


def recurrence_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The pre-#31 flat shape -- one row per gate on each armed recurrence -- derived from
    the report, never computed beside it, so the legacy and new shapes cannot disagree.
    `/metric/recurrence` and `Client.recurrence()` both serve it to callers written
    against v0.5."""
    return [{"recurred_in": r["recurred_in"], "defect_class": r["defect_class"], "gate": g}
            for r in report["armed"] for g in r["gates"]]


# ---------------------------------------------------------------------------
# The exposure log (#129): which lessons briefings actually show. Recurrence says which
# lessons came back; this says which ones anybody was shown, so a lesson nobody has seen
# in months, or one shown constantly with nothing checking it, becomes visible.
# ---------------------------------------------------------------------------

# Left out of "could have been shown": a Vocabulary record declares a tag. It is not
# advice, so going unseen says nothing about whether to keep it.
_NOT_ADVICE = frozenset({"Vocabulary"})

# Result keys whose lists are not the lessons a briefing showed: two repeat records already
# counted, one points past superseded lessons, and the rest name lessons by id and title
# without showing them (#269, §4s, §4y).
_NAMED_NOT_SHOWN = frozenset({"next_actions", "stale_warnings", "replaced", "index", "near_misses",
                              "also_matched", "standing"})


def briefed_ids(result: dict[str, Any]) -> list[str]:
    """The ids of the lessons a briefing showed, in the order it showed them, each once.

    Read from the type buckets, where every briefed record sits exactly once, skipping the
    keys in _NAMED_NOT_SHOWN.
    """
    ids: dict[str, None] = {}
    for key, items in result.items():
        # "replaced" holds superseded lessons the briefing pointed past, not ones it showed.
        if key in _NAMED_NOT_SHOWN or not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                ids.setdefault(str(item["id"]), None)
    return list(ids)


# How long the briefing log waits for a store another process holds locked. SQLite's own wait is 5 s,
# and a prompt spent all of it on a counter it then lost (#635).
LOG_WRITE_WAIT_S = 0.5


def record_briefing(store: Store, repo: str, result: dict[str, Any]) -> bool:
    """Log which lessons `result` showed, and return whether the log was written.

    OKL_BRIEFING_LOG=0 turns logging off; the eval harness sets it, so test runs do not
    count as exposure. A failed write returns False instead of raising. The log is a side
    channel: the prompt hook fails closed, so an exception here would block the user's
    prompt over a counter.
    """
    if os.environ.get("OKL_BRIEFING_LOG") == "0":
        return False
    try:
        with store.write_wait(LOG_WRITE_WAIT_S):
            store.log_briefing(repo, briefed_ids(result), drifted_ids(result))
    except Exception:  # noqa: BLE001 - losing one log row beats losing the briefing; see above
        return False
    return True


def drifted_ids(result: dict[str, Any]) -> list[str]:
    """The briefed lessons the briefing marked as changed since their last check, or past their TTL (#252, #231); not one git
    gave no date for in time, which the briefing marks NOT CHECKED and which is not drift (#591).

    Read the same way as briefed_ids, skipping the same keys; a record carries `drift` once
    drift.annotate_briefing has run, which is why the client annotates before it logs.
    """
    ids: dict[str, None] = {}
    for key, items in result.items():
        if key in _NAMED_NOT_SHOWN or not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and item.get("id") and item.get("drift") and not _not_checked(item["drift"]):
                ids[item["id"]] = None
    return list(ids)


def hygiene_report(store: Store, repo: str, top: int = 10) -> dict[str, Any]:
    """Two hygiene rates with their denominators (#252), after DreamBench-SWE's diagnostics.

    stale-use: the share of this repo's logged briefings that included a lesson marked as
    changed since its last check or past its TTL. A stale lesson can still be right, so this is a hygiene
    signal, not a defect count; it covers only briefings logged since the drift column
    existed, and a shared service logs none as drifted (it has no checkout).

    over-scope: the share of live org lessons whose title, symptom or fix names one
    repository's world (an absolute path, a repository-deep path, a known repo name).
    Each flagged lesson is listed so it can be re-scoped or generalised.
    """
    from . import hygiene  # local import: core is imported by hygiene's callers too

    logged = store.briefings(repo)
    with_drift = [b for b in logged if b.drifted_ids]
    times = Counter(i for b in with_drift for i in b.drifted_ids)
    nodes = store.all_nodes()
    by_id = {n.id: n for n in nodes}
    repo_names = {n.scope[len("repo:"):] for n in nodes if n.scope.startswith("repo:")}
    repo_names |= {n.repo for n in nodes if n.repo}
    org = [n for n in nodes if n.scope == "org" and n.type not in _NOT_ADVICE
           and n.status not in RETIRED_STATUSES]
    over = [(n, hygiene.overscope_signals(n, repo_names)) for n in org]
    over = [(n, sig) for n, sig in over if sig]
    trace = [(n, hygiene.trace_signals(n)) for n in org]
    trace = [(n, sig) for n, sig in trace if sig]
    return {
        "repo": repo,
        "stale_use": {
            "briefings": len(logged),
            "with_drifted": len(with_drift),
            "rate": (len(with_drift) / len(logged)) if logged else None,
            "lessons": [{"id": i, "title": by_id[i].title if i in by_id else "?", "times": t}
                        for i, t in times.most_common(top)],
        },
        "over_scope": {
            "org_lessons": len(org),
            "flagged": len(over),
            "rate": (len(over) / len(org)) if org else None,
            "lessons": [{"id": n.id, "title": n.title, "signals": sig}
                        for n, sig in sorted(over, key=lambda x: x[0].id)[:top]],
        },
        "trace_shaped": {
            "org_lessons": len(org),
            "flagged": len(trace),
            "lessons": [{"id": n.id, "title": n.title, "signals": sig}
                        for n, sig in sorted(trace, key=lambda x: x[0].id)[:top]],
        },
        "proof": proof_kinds(store, repo, nodes),
    }


def proof_kinds(store: Store, repo: str, nodes: list[Node]) -> dict[str, int]:
    """How many of the lessons in scope for `repo` are held, and how (#524). Each lesson counts
    once, under the strongest thing that is true of it:

    - covers_new_code: a passing check claimed to read every file the rule applies to, ones not
      yet written included;
    - watched: a passing check and files or a time limit, so drift asks for the check again when they
      change or it runs out;
    - checked_once: a passing check on the code as it stood, and nothing that looks again;
    - unchecked: no observed check.

    Counted because the briefing showed the first three alike, and of 28 lessons real changes
    broke, 20 had a passing check (REPORT §4bm): the check was of the code that existed."""
    claims = store.coverage_claims()
    # Advice only: a retraction, a retired identifier and a tag declaration are not rules to hold.
    mine = [n for n in nodes if n.scope in ("org", f"repo:{repo}") and n.status not in RETIRED_STATUSES
            and n.type not in NOT_ADVICE]
    kinds = {"lessons": len(mine), "covers_new_code": 0, "watched": 0, "checked_once": 0, "unchecked": 0}
    for n in mine:
        if not _proven(n):
            kinds["unchecked"] += 1
        elif claimed_cover(claims, n.id, n.verified_by) == "new-code":
            kinds["covers_new_code"] += 1
        elif watched(n.files, n.ttl_days):
            kinds["watched"] += 1
        else:
            kinds["checked_once"] += 1
    return kinds


def _proven(n: Node) -> bool:
    """Whether an observed check backs `n`, by the predicate the briefing's UNCHECKED mark reads:
    the report counted any stored check as one, whatever its stamp said (review of #316)."""
    return has_observed_check({"verified_at": n.verified_at, "verified_by": n.verified_by,
                               "verified_commit": n.verified_commit})


# Retired so that no briefing shows them, as `exposure_report` and `hidden_by_interests` both
# count: a retracted lesson is retired too, but it is still briefed, as AVOID.
_UNBRIEFED = frozenset({"superseded", "obsolete"})

# The subjects okl's portable lessons are filed under. `okl init` adds them to the
# interests it detects; a list set without them hides those lessons from every briefing.
DEFAULT_INTERESTS = frozenset({"security", "method"})


def hidden_by_interests(nodes: Iterable[Node], repo: str, interests: list[str] | None) -> list[Node]:
    """The org lessons `repo`'s interests alone keep out of its briefings, by id (#374).

    The subject filter in _in_scope and nothing else: a lesson `applies_to` rules out was
    excluded on purpose, so it is not hidden, and a superseded or obsolete lesson or a
    vocabulary entry is nothing a briefing would show. A retracted one is: it is briefed
    as AVOID, so it counts. Empty with no interests, which filter nothing. A list set
    before a default subject existed kept that subject's lessons out silently, and the
    metric, which counts only what the filter passes, never mentioned them.
    """
    if not interests:
        return []
    repo_scope = f"repo:{repo}"
    wanted = {t.strip().lower() for t in interests if t.strip()}

    def applies_here(n: Node) -> bool:
        applies = split_tags(n.applies_to) - {"any"}
        return not applies or bool(applies & wanted)

    return sorted((n for n in nodes if n.scope == "org" and n.type not in _NOT_ADVICE
                   and n.status not in _UNBRIEFED and applies_here(n)
                   and not _in_scope(n, repo_scope, interests)), key=lambda n: n.id)


def exposure_report(store: Store, repo: str, interests: list[str] | None = None,
                    top: int = 10) -> dict[str, Any]:
    """Which of the lessons `repo` can be briefed its briefings have actually shown (#129).

    Coverage travels with the figures, as in recurrence_report. The log holds only the
    briefings since it existed, and only while OKL_BRIEFING_LOG was not 0, so "never
    shown" means never shown in `briefings` logged briefings since `first_at`. Over zero
    briefings the report says nothing about any lesson, and the caller must say so.

    "Can be briefed" is _in_scope, the test check applies, so a lesson this repo's scope
    or interests filter out is not reported as unseen. Each list holds at most `top`.
    """
    logged = store.briefings(repo)
    repo_scope = f"repo:{repo}"
    nodes = store.all_nodes()
    # Superseded and obsolete lessons are retired: no briefing is meant to show them, so
    # "never shown" would offer them for review again (review of okl R2).
    reachable = [n for n in nodes
                 if n.type not in _NOT_ADVICE and _in_scope(n, repo_scope, interests)
                 and n.status not in _UNBRIEFED]
    times = Counter(i for b in logged for i in b.node_ids)

    def row(n: Node) -> dict[str, Any]:
        return {"id": n.id, "type": n.type, "title": n.title, "times": times[n.id], "checked": _proven(n)}

    # Never shown, oldest first: the longer a lesson has gone unseen, the better a
    # candidate it is to review or retire.
    never = sorted((n for n in reachable if not times[n.id]), key=lambda n: (n.created_at, n.id))
    shown = sorted((n for n in reachable if times[n.id]), key=lambda n: (-times[n.id], n.id))
    return {
        "repo": repo,
        "briefings": len(logged),
        "first_at": logged[0].at if logged else None,
        "last_at": logged[-1].at if logged else None,
        "reachable": len(reachable),
        # Left out of `reachable`, so of every figure here, and said beside it: a count the
        # report leaves out is one nobody asks about (#374).
        "hidden_by_interests": len(hidden_by_interests(nodes, repo, interests)),
        "shown": len(shown),
        "never_shown_count": len(never),
        "never_shown": [row(n) for n in never[:top]],
        "most_shown": [row(n) for n in shown[:top]],
        # Shown often with nothing proving it: candidates for a check (`okl verify --run`).
        # A warning to avoid is never a candidate for a check: the briefing says not to use it
        # (review of #316).
        "most_shown_unchecked": [row(n) for n in shown if not _proven(n) and not _avoid_kind(n)][:top],
    }
