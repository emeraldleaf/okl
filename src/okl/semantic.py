"""Semantic retrieval beside the full-text search: one local static embedding per record (#258).

Off unless asked for: `okl check --hybrid`, `"hybrid": "rrf"` in .okl/config.json, or
OKL_HYBRID. The model (`minishlab/potion-retrieval-32M`, a Model2Vec static embedding: 131 MB on
disk (evals/results/model-files-20261029-1207.txt), 512 dimensions, well under a millisecond per text on a CPU) comes with the `hybrid`
extra and is downloaded once by `okl embed`, which also writes a vector per record into the
store. At check time the model is loaded from the local cache only, so the hook path never
reaches the network; when the model or the vectors are missing the briefing is the full-text
one and the result says why.

How it scales (evals/semantic_scale.py, receipt semantic-scale-20261031-0559.txt): the search
is one matrix product over every stored vector, in numpy when the extra is installed (numpy
comes with the model). After reading the vectors out of the store (15 ms at 10,000 records,
80 ms at 50,000), joining them into the matrix and the product take about 4 ms at 10,000 and
24 ms at 50,000, each search timed with its own read. The pure-Python fallback below exists for
a process without numpy (the test suite's stub model) and costs 6 ms at 300 records and 214 ms
at 10,000; it is not the path a
hybrid install runs. The figures first quoted here (2026-10-23) timed the product alone, not
the search a check runs (REPORT §4q's erratum). Per process the model load is the fixed cost, 0.8 s
from the local cache, paid once per `okl check` because a hook is a new process each prompt.
Past roughly 100,000 vectors (a 200 MB matrix) the next tier is an approximate index on the
same table's data, sqlite-vec locally and pgvector on the shared service; that is the
retrieval ADR's next amendment, keyed on a store crossing that size or a search over 100 ms,
not something to build before a store exists that needs it.
"""
from __future__ import annotations

import contextlib
import hashlib
import struct
import time
from typing import Any

from . import hub
from .store import Node, Store

MODEL_ID = "minishlab/potion-retrieval-32M"
EXTRA = "observed-knowledge-ledger[hybrid]"
# A candidate whose cosine with the task reaches this is on the task's subject for the
# relevance floor, whatever words it shares. Chosen by the grid in REPORT §4q (receipt
# evals/results/hybrid-grid-20261023.txt): the static model's cosines run in a narrow band
# (true pairs 0.3 to 0.5, chat filler up to 0.42), and 0.40 is the line at which the six
# short real prompts gain at most one record each; 0.25, the first pass, admitted 31 records
# to one of them. Lower lines buy paraphrase recall at the cost of precision; see §4q.
SUBJECT_SIMILARITY = 0.40
# How long a search's writes wait, all of them together, for a store another process holds locked,
# and how long after one was refused this process leaves that store unwritten (search). Longer is
# lost to the prompt, and the next search a minute on, or `okl embed`, adds what this one could not.
SEARCH_WRITE_WAIT_S = 0.5
REFUSED_FOR_S = 60.0
# Stores whose vectors a search could not write, by url, with when (time.monotonic()).
_REFUSED: dict[str, float] = {}


class SemanticUnavailableError(RuntimeError):
    """The semantic arm cannot run here: no extra, no cached model, or no vectors."""


def record_text(n: Node) -> str:
    """The text a record is embedded from: what it is about, when it bites, what to do."""
    return ". ".join(x for x in (n.title, n.symptom, n.aliases, n.body, n.fix) if x)


def text_hash(text: str) -> str:
    """A short digest of the embedded text, so `okl embed` re-embeds only what changed."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# Loaded models, by id. The load is the arm's fixed cost (0.8 s from the cache), paid once
# per process: a hook pays it per prompt, but the MCP server, the service and the probe
# are long-lived and must not pay it per check.
_LOADED: dict[str, Any] = {}


def _pretrained(model_id: str) -> Any:
    """The one call into the library that reads a model's files, for a test to replace."""
    from model2vec import StaticModel
    return StaticModel.from_pretrained(model_id)


def load_model(model_id: str = MODEL_ID, *, offline: bool = True) -> Any:
    """The embedding model, or SemanticUnavailableError with the reason and the remedy.

    `offline` is the check-time rule: a briefing must never wait on the network, so the
    model comes from the local cache or not at all. `okl embed` passes offline=False.
    """
    with hub.loading(offline=offline):
        if model_id in _LOADED:
            return _LOADED[model_id]
        try:
            _LOADED[model_id] = _pretrained(model_id)
        except ImportError as e:
            raise SemanticUnavailableError(f"the hybrid extra is not installed: pip install '{EXTRA}'") from e
        except (OSError, ValueError, RuntimeError) as e:
            raise SemanticUnavailableError(
                f"the model {model_id} is not cached locally ({type(e).__name__}); run `okl embed` once online"
            ) from e
        except Exception as e:
            # Exception from the tokenizer, safetensors' own from the weights. Each ended `okl check`
            # with a traceback, which blocks the prompt (CodeRabbit on #636, reproduced on cut files).
            raise SemanticUnavailableError(
                f"the cached copy of the model {model_id} cannot be read ({type(e).__name__}: {e}); delete it from "
                "the Hugging Face cache, then run `okl embed` once online"
            ) from e
        return _LOADED[model_id]


def encode(model: Any, texts: list[str]) -> list[list[float]]:
    """Unit-length vectors for `texts`, as plain lists so the rest of okl needs no numpy."""
    return [[float(x) for x in row] for row in model.encode(texts, normalize=True)]


def pack(vector: list[float]) -> bytes:
    """A vector as little-endian float32 bytes, the form the store keeps."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(blob: bytes) -> list[float]:
    """The vector a `pack` wrote."""
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def stale(store: Store, model_id: str = MODEL_ID,
          rows: list[tuple[str, str, bytes]] | None = None) -> tuple[list[Node], list[Node], set[str]]:
    """The records whose vectors are missing or older than their text, every record, and the ids
    that have vectors; `rows` are the store's vectors when the caller has read them already."""
    have = {node_id: digest for node_id, digest, _ in (store.embeddings(model_id) if rows is None else rows)}
    nodes = store.all_nodes()
    return [n for n in nodes if have.get(n.id) != text_hash(record_text(n))], nodes, set(have)


def _embed_records(store: Store, model: Any, model_id: str, todo: list[Node],
                   wait: float | None = None) -> list[list[float]]:
    """Vectors for `todo`, kept in the store and returned. With `wait`, the writes together wait that
    long for a store another process holds locked (Store.write_wait), not SQLite's 5 s each."""
    vectors = encode(model, [record_text(n) for n in todo]) if todo else []
    end = None if wait is None else time.monotonic() + wait
    for n, v in zip(todo, vectors, strict=True):
        with contextlib.nullcontext() if end is None else store.write_wait(max(0.0, end - time.monotonic())):
            store.put_embedding(n.id, model_id, text_hash(record_text(n)), pack(v))
    return vectors


def build_index(store: Store, model_id: str = MODEL_ID, *, offline: bool = False) -> dict[str, Any]:
    """Embed every record whose text changed since it was last embedded; drop vectors of
    records that are gone. Returns the counts and the model, for `okl embed` to print."""
    model = load_model(model_id, offline=offline)
    todo, nodes, have = stale(store, model_id)
    vectors = _embed_records(store, model, model_id, todo)
    gone = sorted(have - {n.id for n in nodes})
    for node_id in gone:
        store.delete_embedding(node_id, model_id)
    return {"model": model_id, "dim": len(vectors[0]) if vectors else None,
            "embedded": len(todo), "unchanged": len(nodes) - len(todo), "removed": len(gone)}


def search(store: Store, text: str, limit: int, model_id: str = MODEL_ID) -> list[tuple[str, float]]:
    """The `limit` records nearest to `text` by cosine, best first, as (id, score).

    Raises SemanticUnavailableError when the model is not cached or no record has a vector, so
    the caller falls back to the full-text search and says so. On a local store, records recorded
    or changed since their vectors were made are embedded first.
    """
    rows = store.embeddings(model_id)
    if not rows:
        raise SemanticUnavailableError("no record has a vector yet; run `okl embed`")
    model = load_model(model_id, offline=True)
    # A local store's records recorded or changed since `okl embed`, embedded with the model this
    # search loaded anyway: nothing else kept the vectors current, and on 2026-12-22 okl's own
    # store had records added since with none. Not a shared store: one reader would write it for
    # all. Finding them reads every record's text, a cost that grows with the store as the vectors'
    # read does. A store that refuses a write keeps the vectors it has: one another process holds
    # locked, after a wait of SEARCH_WRITE_WAIT_S, not SQLite's 5 s a write, or one that cannot be
    # written. It is not written again for REFUSED_FOR_S: a briefing searches each piece of a long
    # prompt, and again each time it widens the window, so each search's wait came again on top of
    # the hook's own (review on #636).
    if store.local and time.monotonic() - _REFUSED.get(store.url, float("-inf")) >= REFUSED_FOR_S:
        from .store import backend_errors
        try:
            if _embed_records(store, model, model_id, stale(store, model_id, rows)[0], SEARCH_WRITE_WAIT_S):
                rows = store.embeddings(model_id)
        except backend_errors():
            _REFUSED[store.url] = time.monotonic()
            rows = store.embeddings(model_id)
    q = encode(model, [text])[0]
    try:
        import numpy as np
    except ImportError:
        # No numpy in this process (the test suite's stub model): the same product, slowly.
        scored = [(node_id, sum(a * b for a, b in zip(q, unpack(blob), strict=False)))
                  for node_id, _, blob in rows]
        scored.sort(key=lambda t: -t[1])
        return scored[:limit]
    # One matrix product over every vector: the cost that scales (see the module docstring).
    matrix = np.frombuffer(b"".join(blob for _, _, blob in rows), dtype="<f4").reshape(len(rows), -1)
    sims = matrix @ np.asarray(q, dtype=np.float32)
    k = min(limit, len(rows))
    top = np.argpartition(-sims, k - 1)[:k]
    top = top[np.argsort(-sims[top])]
    return [(rows[i][0], float(sims[i])) for i in top]
