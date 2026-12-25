"""Seed the layer from a JSON file of nodes and edges.

The canonical first seed is the geospatial pipeline's defect table + the gates
that catch each defect — so a brand-new repo's very first `okl check` can return
a real, earned lesson (e.g. error #14's class-path gate) rather than an empty set.

File format:
{
  "nodes": [ {"key": "d14", "type": "Defect", "title": "...", "scope": "org", ...}, ... ],
  "edges": [ {"src": "g_classpath", "rel": "CATCHES", "dst": "d14"}, ... ]
}
`key` is a local alias used only to wire edges within the file; the store
assigns the real id. Edges reference keys, which are resolved to ids on load.
A node's `aliases` may be a list of phrases; core.record joins them into the one "; "-joined
string the store holds.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from . import core, hygiene
from .client import Client, OKLRejectedError
from .store import RETIRED_STATUSES


def hygiene_warnings_for_file(path: str, repo_names: list[str] | None = None) -> list[str]:
    """The hygiene warnings a seed file would earn on import (#255), from the same
    detectors `okl metric` uses. Reads the file only; imports nothing."""
    return hygiene_findings_for_file(path, repo_names)[0]


def hygiene_findings_for_file(path: str, repo_names: list[str] | None = None) -> tuple[list[str], int]:
    """The warning lines and how many records they cover (the missing-symptom line is one
    per file, so `--strict` counts records, not lines)."""
    data = json.loads(Path(path).read_text())
    return hygiene.hygiene_findings(data.get("nodes", []), repo_names or [])


def seed_from_file(client: Client, path: str, *, only: set[str] | None = None) -> int:
    """Ingest a *-defects.json file. Idempotent: re-seeding the same file REPLACES
    its own nodes instead of duplicating them.

    Each node's stable id is derived from the seed file's stem + the node's local
    `key` (e.g. `seed:geospatial-defects:d14`). `key` remains the in-file alias used
    to wire edges; here it does double duty as the persistent identity so a second
    `okl seed` run upserts the same rows. A node without a `key` falls back to a
    fresh random id (non-idempotent) — every bundled seed node has a key.

    `only` is the refresh mode (`okl seed --refresh`): import a node only when its stable
    id is in that set (the ids the store already holds), so a store that took a starter
    subset of a pack picks up the pack's newer text for those records without importing
    the rest; a node with no key is skipped, and an edge is written only when both ends
    were imported. Returns how many nodes were imported.
    """
    p = Path(path)
    data = json.loads(p.read_text())

    # A pack that declares itself agent-proposed is held to its citation rule here, not
    # by the reviewer remembering to check. The commands that write these files tell the
    # agent "no citation, no record" — but an instruction with no mechanical trigger is
    # the surface nobody runs, and an uncited record is the worst thing this store can
    # hold: a plausible sentence nobody can trace, injected into every future task and
    # believed. Curated packs carry provenance in other ways and are not affected.
    if data.get("_proposed_by"):
        _require_citations(data, p.name)

    # Near-duplicate advisory for proposal packs. Unlike the citation rule above this
    # only reports: the similarity score cannot separate a paraphrase from a
    # genuinely-distinct record that shares a subject (see core.DEDUP_THRESHOLD), and a
    # blocking check on a signal that noisy would refuse good imports. An uncited record
    # is unambiguously wrong; a similar one is a question for a person.
    if data.get("_proposed_by") and getattr(client, "mode", "local") == "local":
        _warn_near_duplicates(client, data)

    ns = f"seed:{p.stem}"
    # The records this store holds under a name the pack had before a rename (#379): each is
    # written to the pack's id with its proof carried over, and the old id is superseded.
    renamed = _held_under_old_names(client, p.stem)
    keymap: dict[str, str] = {}
    removed = _links_removed_here(client, ns, data, renamed)
    for node in data.get("nodes", []):
        key = node.pop("key", None)
        old_id = renamed.get(key) if key else None
        if only is not None and (not key or (f"{ns}:{key}" not in only and old_id is None)):
            continue
        # Seed nodes carry provenance from ANOTHER repo. Client.record defaults a
        # missing `repo` to the CURRENT repo, which would mislabel it — pass None
        # explicitly ("unknown") and warn, rather than inherit that default.
        if "repo" not in node:
            node["repo"] = None
            print(f"  ! {key or node.get('title', '?')}: seed node has no 'repo' — "
                  "recording provenance as unknown, not this repo", file=sys.stderr)
        stable_id = f"{ns}:{key}" if key else None
        # A re-seed updates a lesson's content; it does not verify it (#110).
        node_id = (client.record(id=stable_id, keep_verification=True, supersedes=old_id, **node)
                   if stable_id else client.record(**node))
        if key:
            keymap[key] = node_id
    for edge in data.get("edges", []):
        if only is not None and not (edge["src"] in keymap and edge["dst"] in keymap):
            continue
        src = keymap.get(edge["src"], edge["src"])
        dst = keymap.get(edge["dst"], edge["dst"])
        if (src, edge["rel"], dst) not in removed:
            client.link(src, edge["rel"], dst)
    return len(keymap) if only is not None else len(data.get("nodes", []))


def _links_removed_here(client: Client, ns: str, data: dict[str, Any], renamed: dict[str, str]) -> set[tuple[str, str, str]]:
    """The pack's ENCODES links an import leaves as it finds them: those between two lessons this store
    already holds, the one built on having been retired here (`okl retire` logs a reason; a pack that
    retracts its own lesson does not). `okl link --remove` is how such a lesson is settled, so putting
    the link back would undo that and mark the lesson again (#230). Asked before the pack is written, so on
    the first import after a rename each lesson is still under its old id, which `renamed` gives by key."""
    keep: set[tuple[str, str, str]] = set()
    held: dict[str, dict[str, Any] | None] = {}
    keys = {n.get("key") for n in data.get("nodes", [])}
    for edge in data.get("edges", []):
        if edge["rel"] != "ENCODES":
            continue
        ends = [f"{ns}:{i}" if i in keys else i for i in (edge["src"], edge["dst"])]   # another pack's: a whole id
        for i, key in zip(ends, (edge["src"], edge["dst"]), strict=True):
            if i not in held:
                held[i] = _held(client, i) or (_held(client, renamed[key]) if key in renamed else None)
        src, dst = (held[i] for i in ends)
        if src and dst and dst.get("status") in RETIRED_STATUSES and dst.get("retirements"):
            keep.add((ends[0], "ENCODES", ends[1]))
    return keep


def _held(client: Client, node_id: str) -> dict[str, Any] | None:
    """The lesson the store holds under `node_id`; None too where the service is too old to be asked."""
    try:
        return client.get(node_id)
    except OKLRejectedError as e:
        if e.status == 404:
            return None
        raise


def _held_under_old_names(client: Client, pack: str) -> dict[str, str]:
    """{key: id} for the records this store holds under a name `pack` had before a rename (#379), or
    nothing for a pack never renamed, without reading the store. One that moved already is here only
    beside its new id: an okl that left its links behind did the move, and core.record moves them."""
    if pack not in core.PACK_RENAMES.values():
        return {}
    held: dict[str, str] = {}
    nodes = client.all_nodes()
    ids = {n.id for n in nodes}
    for n in sorted(nodes, key=lambda n: n.status != "superseded"):      # one still live is the one to move
        parts = n.id.split(":", 2)
        if (len(parts) == 3 and parts[0] == "seed" and parts[1] != pack and core.current_pack(parts[1]) == pack
                and (n.status != "superseded" or f"seed:{pack}:{parts[2]}" in ids)):
            held[parts[2]] = n.id
    return held


def pack_node_count(path: str) -> int:
    """How many nodes a pack holds, for the refresh report's "X of Y"."""
    return len(json.loads(Path(path).read_text()).get("nodes", []))


STARTER = Path(__file__).parent / "starter.json"


def seed_starter(client: Client, seed_dir: Path) -> int:
    """Import the starter lessons: portable records drawn from the bundled packs BY
    REFERENCE, so each keeps the id its pack gives it (`seed:<pack>:<key>`). Importing the
    full pack later then updates these same rows instead of adding near-duplicates.

    Why it exists: a first run that briefs nothing reads as "this does not work". Before
    it, a new user faced an empty store and eleven packs from other people's stacks —
    none of them for the most common case, a Python or JS web app.
    """
    refs = json.loads(STARTER.read_text())["records"]
    by_pack: dict[str, list[str]] = {}
    for r in refs:
        by_pack.setdefault(r["pack"], []).append(r["key"])
    n = 0
    for pack, keys in by_pack.items():
        data = json.loads((seed_dir / f"{pack}.json").read_text())
        wanted = set(keys)
        inside = [e for e in data.get("edges", []) if e["src"] in wanted and e["dst"] in wanted]
        removed = _links_removed_here(client, f"seed:{pack}", data, {})
        for node in data.get("nodes", []):
            if node.get("key") not in wanted:
                continue
            node = dict(node)
            key = node.pop("key")
            node.setdefault("repo", None)   # provenance is another repo's: unknown, not this one
            client.record(id=f"seed:{pack}:{key}", keep_verification=True, **node)
            n += 1
        for edge in inside:
            src, dst = f"seed:{pack}:{edge['src']}", f"seed:{pack}:{edge['dst']}"
            if (src, edge["rel"], dst) not in removed:
                client.link(src, edge["rel"], dst)
    return n


def _require_citations(data: dict, filename: str) -> None:
    """Refuse a self-declared proposal pack unless every node carries a citation.

    The commands that write these files tell the agent "no citation, no record". An
    instruction with no mechanical counterpart is the surface nobody runs, and on a
    forty-record proposal the reviewer is the step that gets skipped. Refusing the whole
    file rather than the offending nodes is deliberate: a partial import leaves the
    reviewer unable to tell which half they still have to check.
    """
    uncited = [n.get("key") or n.get("title", "?")
               for n in data.get("nodes", []) if not (n.get("found_by") or "").strip()]
    if not uncited:
        return
    raise ValueError(
        f"{filename} declares _proposed_by={data['_proposed_by']!r}, so every node "
        f"must carry a found_by citation. {len(uncited)} do not:\n  - "
        + "\n  - ".join(uncited[:10])
        + ("\n  ..." if len(uncited) > 10 else "")
        + "\nAdd the path:line each came from, or delete the record.")


def _warn_near_duplicates(client: Client, data: dict) -> None:
    """Report incoming records that resemble records already in the store.

    Reports and imports anyway, unlike the citation rule which refuses. The similarity
    score cannot separate a paraphrase from a genuinely distinct record that shares a
    subject, so a blocking check here would refuse good imports. An uncited record is
    unambiguously wrong; a similar one is a question for a person.
    """
    store = client._local_store()
    if not store.all_nodes():
        return
    idf = core._idf(store)
    flagged = [(score, node.get("title", "?"), existing)
               for node in data.get("nodes", [])
               for score, existing in core.find_duplicates(store, node, idf=idf, limit=1)]
    if not flagged:
        return
    print(f"  ? {len(flagged)} incoming record(s) resemble records already in the store. "
          "Importing anyway — review these:", file=sys.stderr)
    for score, title, existing in sorted(flagged, key=lambda f: -f[0])[:10]:
        print(f"      {score:.2f}  incoming: {title[:64]}", file=sys.stderr)
        print(f"            existing: [{existing.id}] {existing.title[:56]}", file=sys.stderr)
