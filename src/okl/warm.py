"""The warm model (#293, REPORT §4z): one local process keeps EmbeddingGemma loaded, so the
briefing can add what a lesson means to the words it shares with the prompt.

The prompt hook is a new process on every prompt, and loading even the int8 model there costs
about a second (§4w, §4z). So `okl warm start` runs a small server on a Unix socket in the
user's cache directory: it loads the model once and answers each connection with the vectors
for a list of texts. `okl check` asks it for the prompt's vector with a short timeout; when
nothing answers (not started, still loading, too slow) the briefing is the model-free one and
says why. Nothing here imports the model unless it serves or indexes.

The score is §4w's: a lesson's shared subject words (decide.score) plus WEIGHT times the best
cosine between the prompt and any of its phrasings (title and symptom, each alias, each
trigger), over the full-text candidates and the model's own NEAREST, against LINE: split
conformal at alpha 0.05 on the benchmark's calibration prompts, as decide.CALIBRATED_LINE is.
A lesson's vectors are kept in the store's embedding table, its phrasings' rows in one blob.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
import re
import selectors
import shutil
import socket
import struct
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import hub
from .store import RETIRED_STATUSES, Node, Store

# The one-server lock's flock; where it does not exist (Windows), nothing is locked.
fcntl: Any = importlib.import_module("fcntl") if importlib.util.find_spec("fcntl") else None

BASE_MODEL = "google/embeddinggemma-300m"
# The int8 file of the same model: 92.0% recall on the benchmark's selection split against full
# precision's 92.4%, and a quarter of the download, 309.5 MB against 1,235 MB
# (warm-model-files-20261029.txt). Encoding a prompt takes about as long (170.7 ms against 173.5
# in the benchmark's receipts; REPORT §4z's erratum).
MODEL_ID = BASE_MODEL + "-quantized"
DIM = 768
QUERY = "task: search result | query: {}"     # the model card's retrieval prompts
DOC = "title: none | text: {}"
WEIGHT = 8.0       # §4w: the top of a broad rise on the selection split
# The 269th of 282 calibration nulls' best scores at W = 8 with this model, 5.7679259776, and just
# above it (bench-20261027-sel-dense-embeddinggemma-int8-words.txt; its W = 0 line is
# decide.CALIBRATED_LINE's, so the two are set the same way). With stemmed words it is 6.004063
# (REPORT §4ad).
LINE = 5.767926
NEAREST = 36       # the model's own candidates, as many as the full-text window
TIMEOUT_S = 0.5    # what a prompt waits for the prompt's vector before briefing without it
# What a person's `okl warm stop` or `status` waits: nothing waits on them the way a prompt
# does, and a server embedding a batch for `okl warm index` is busy for longer (#320).
COMMAND_TIMEOUT_S = 5.0
# The most a long prompt's pieces wait for their vectors together (prime): TIMEOUT_S each, but no
# more than this, the time one read of a remote store is given (client._HTTP_TIMEOUT_S), and the most
# the refresh before them takes. `model_wait` sets both, half of it each (core.check). Sixty pieces
# at TIMEOUT_S each would wait 30 s for a model that accepts and never answers: Claude Code's whole
# limit on a prompt hook, past which the prompt goes through unbriefed.
PRIME_TIMEOUT_S = 5.0
IDLE_EXIT_S = 4 * 3600
# How long a person's start waits for a server holding the lock to answer or let go, and a stop
# for the server it stopped to let go: a server answers the stop before it leaves its loop, and an
# `okl warm start` or `okl warm serve` right after the stop found its lock still held and started
# nothing (#602). A prompt waits for neither.
SETTLE_S = 5.0
# How long the server keeps a connection whose request has not all come, and how long a reply waits for
# its client to read it. okl's own client sends its whole request at once and then reads.
REQUEST_S = 30.0
REPLY_S = 5.0
# How long after a start the default waits before starting the server again: loading takes about
# a second, so a server that is not up by then failed, and starting another each prompt would
# fail the same way (review on #300).
RESTART_AFTER_S = 300
# A start this recent is still coming up: the new process has not yet imported okl and taken
# the lock, so a free lock does not mean it failed (review on #300).
STARTING_S = 30
INDEX_BATCH = 32   # lessons a request when indexing
EXTRA = "observed-knowledge-ledger[warm]"

UNREADABLE = "the warm model sent an unreadable answer"

Encoder = Callable[[list[str], str], list[list[float]]]
_encoder: Encoder | None = None   # tests and evals encode in-process; production asks the server


class WarmUnavailableError(RuntimeError):
    """The warm model could not answer: not started, still loading, too slow, or no vectors.
    `reason` is the check result's `warm_reason`, so a caller can act on the cause rather than
    its wording."""
    reason = "unavailable"


class WarmNotRunningError(WarmUnavailableError):
    """Nothing answers on the socket: never started, stopped, idle past IDLE_EXIT_S, or crashed.
    The one reason the client starts the server for, told by its type, not its words (review on
    #300)."""
    reason = "not_running"


class WarmBusyError(WarmUnavailableError):
    """A server holds the lock and has neither answered nor let go while a person's start waited:
    it is still loading, or slow to exit. Said, not read as a start: the start before #602 said it
    was starting in the background when it had started nothing."""
    reason = "busy"


class WarmNotIndexedError(WarmUnavailableError):
    """No lesson in this store has warm vectors: `okl warm index` has never run here. Asked for,
    that is a reason to say; by default, it means the store has not opted in (§4z decision)."""
    reason = "not_indexed"


def set_encoder(encoder: Encoder | None) -> None:
    """Encode in this process instead of asking the server: (texts, "query" | "doc") -> rows."""
    global _encoder
    _encoder = encoder


def socket_path() -> Path:
    """The server's socket: OKL_WARM_SOCKET, else okl's cache directory. One per user, since the
    model is the same for every store; each store keeps its own lesson vectors."""
    override = os.environ.get("OKL_WARM_SOCKET")
    if override:
        return Path(override).expanduser()
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "okl" / "warm.sock"


def phrasings(n: Node) -> list[str]:
    """What a lesson says it is about and when it applies, one text per phrasing (§4w)."""
    head = ". ".join(x for x in (n.title, n.symptom) if x)
    return ([head] if head else []) + [a.strip() for a in (n.aliases or "").split(";") if a.strip()] \
        + [t.strip() for t in (n.triggers or "").splitlines() if t.strip()]


def phrasings_hash(n: Node) -> str:
    """Changes whenever a lesson's phrasings do, so its vectors are re-embedded."""
    return hashlib.sha256("\n".join(phrasings(n)).encode()).hexdigest()[:16]


def _pack(rows: list[list[float]]) -> bytes:
    return b"".join(struct.pack(f"<{len(r)}f", *r) for r in rows)


def _unpack(blob: bytes) -> list[list[float]]:
    flat = struct.unpack(f"<{len(blob) // 4}f", blob)
    return [list(flat[i:i + DIM]) for i in range(0, len(flat), DIM)]


# -- the client side --------------------------------------------------------------------------

def _ask(request: dict[str, Any], timeout: float) -> dict[str, Any]:
    """One request to the server, one JSON line each way, in `timeout` seconds for the whole of it: the
    socket's own timeout starts again at each read, so a reply sent a byte at a time held a prompt far
    past it (#635). A reply that is not a JSON object raises WarmUnavailableError, as no reply does."""
    end = time.monotonic() + timeout

    def left() -> float:
        seconds = end - time.monotonic()
        if seconds <= 0:   # settimeout(0) means "do not wait", whose error reads as no server running
            raise TimeoutError
        return seconds
    path = socket_path()
    if not hasattr(socket, "AF_UNIX"):   # Windows without it: say so, never an AttributeError (review on #300)
        raise WarmUnavailableError("this platform has no Unix sockets, which the warm model needs")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(left())
            s.connect(str(path))
            s.settimeout(left())
            s.sendall(json.dumps(request).encode() + b"\n")
            buf = b""
            while not buf.endswith(b"\n"):
                s.settimeout(left())
                chunk = s.recv(1 << 16)
                if not chunk:
                    break
                buf += chunk
    except FileNotFoundError:
        raise WarmNotRunningError("the warm model is not running: `okl warm start`") from None
    except TimeoutError:
        raise WarmUnavailableError(f"the warm model did not answer within {timeout:.1f} s") from None
    except OSError as e:
        raise WarmNotRunningError(f"the warm model is not running ({e.strerror or e}): `okl warm start`") from None
    try:
        reply = json.loads(buf)
    except (ValueError, RecursionError):   # not JSON, not UTF-8, or nested past what json reads
        reply = None
    if not isinstance(reply, dict):
        raise WarmUnavailableError(UNREADABLE)
    if not reply.get("ok"):
        raise WarmUnavailableError(str(reply.get("error") or "the warm model refused the request"))
    return reply


def embed(texts: list[str], kind: str, *, timeout: float = TIMEOUT_S) -> list[list[float]]:
    """Unit vectors for `texts`, one each, read as queries or as documents (the model card's prompts).
    An answer that is not that many whole vectors raises WarmUnavailableError: its KeyError, struct.error
    or StopIteration ended `okl check` with a traceback, which blocks the prompt (#635)."""
    if _encoder is not None:
        return _encoder(texts, kind)
    reply = _ask({"op": "embed", "kind": kind, "texts": texts}, timeout)
    try:
        blob = base64.b64decode(reply["vectors"])
    except (KeyError, TypeError, ValueError):
        raise WarmUnavailableError(UNREADABLE) from None
    if len(blob) != 4 * DIM * len(texts):
        raise WarmUnavailableError(UNREADABLE)
    return _unpack(blob)


# Vectors embedded ahead for cosines(), or why they could not be: the pieces of one long prompt.
_PRIMED: dict[str, list[float] | WarmUnavailableError] = {}


def prime(texts: list[str], limit_s: float | None = None) -> None:
    """Embed `texts` in one call, for cosines() to take: a long prompt's pieces (core.task_pieces),
    which one call each kept waiting a round trip apiece. Given the time the calls one by one would
    have had, TIMEOUT_S each, and no more than `limit_s` together (PRIME_TIMEOUT_S unless it says).
    When the model does not answer, each text's cosines() raises why rather than ask again, so a prompt waits that time once."""
    todo = [t for t in dict.fromkeys(texts) if t not in _PRIMED]
    if not todo:
        return
    timeout = min(TIMEOUT_S * len(todo), PRIME_TIMEOUT_S if limit_s is None else limit_s)
    try:
        _PRIMED.update(zip(todo, embed(todo, "query", timeout=timeout), strict=True))
    except WarmUnavailableError as e:
        _PRIMED.update(dict.fromkeys(todo, e))


def hold(texts: list[str], error: WarmUnavailableError) -> None:
    """Answer `texts` with `error` when cosines() or prime() would ask: the model did not answer the
    refresh just before, and asking again would wait a second time. unprime() lets them go."""
    _PRIMED.update(dict.fromkeys(texts, error))


def unprime(texts: list[str]) -> None:
    """Drop what prime() and hold() kept for `texts`: an error, which cosines() leaves for a repeated
    piece, and a vector it did not take. Kept, either stayed for the life of the process and answered
    the same text in a later prompt, an error even after the model came back (the sweep before
    0.23.0, #594)."""
    for t in texts:
        _PRIMED.pop(t, None)


def ping(timeout: float = TIMEOUT_S) -> dict[str, Any] | None:
    """The server's model, process id and load time, or None when nothing answers with them."""
    try:
        reply = _ask({"op": "ping"}, timeout)
    except WarmUnavailableError:
        return None
    return reply if {"model", "pid", "loaded_s"} <= reply.keys() else None


def cosines(store: Store, text: str) -> dict[str, float]:
    """Each lesson's best cosine with `text` over its phrasings. Raises WarmUnavailableError
    when the model does not answer or no lesson has vectors."""
    rows = store.embeddings(MODEL_ID)
    if not rows:
        raise WarmNotIndexedError("no lesson has warm vectors yet: `okl warm index`")
    primed = _PRIMED.get(text)
    if isinstance(primed, WarmUnavailableError):
        # Kept until unprime(): a prompt that repeats a piece asked the model again for the second,
        # and waited a second time for the answer it had (review on #636).
        raise primed
    _PRIMED.pop(text, None)
    q = primed if primed is not None else embed([text], "query")[0]
    try:
        import numpy as np
    except ImportError:
        return {node_id: max(sum(a * b for a, b in zip(q, r, strict=False)) for r in _unpack(blob))
                for node_id, _h, blob in rows if blob}
    qv = np.asarray(q, dtype=np.float32)
    return {node_id: float(np.max(np.frombuffer(blob, dtype="<f4").reshape(-1, DIM) @ qv))
            for node_id, _h, blob in rows if blob}


def nearest(store: Store, cos: dict[str, float], visible: Callable[[Node], bool], k: int = NEAREST) -> list[Node]:
    """The `k` live lessons nearest by meaning that `visible` lets this repo see, best first."""
    out: list[Node] = []
    for node_id in sorted(cos, key=lambda i: -cos[i]):
        n = store.get_node(node_id)
        if n is not None and n.status not in RETIRED_STATUSES and visible(n):
            out.append(n)
            if len(out) == k:
                break
    return out


def stale(store: Store) -> tuple[list[Node], list[Node], set[str]]:
    """The live lessons whose vectors are missing or older than their phrasings, every live lesson,
    and the ids that have vectors."""
    have = {node_id: digest for node_id, digest, _ in store.embeddings(MODEL_ID)}
    live = [n for n in store.all_nodes() if n.status not in RETIRED_STATUSES and phrasings(n)]
    return [n for n in live if have.get(n.id) != phrasings_hash(n)], live, set(have)


def _embed_lessons(store: Store, batch: list[Node], timeout: float, end: float | None = None,
                   kept: list[str] | None = None) -> int:
    """One request's vectors for `batch`, one per phrasing, kept in the store; how many texts it sent.
    With `end` (a time.monotonic() reading), each write waits for a locked store only until then.
    Each lesson written goes on `kept`, so a write refused part way still counts those before it."""
    texts = [p for n in batch for p in phrasings(n)]
    rows = iter(embed(texts, "doc", timeout=timeout))
    for n in batch:
        vector = _pack([next(rows) for _ in phrasings(n)])
        with (store.write_wait(max(0.0, end - time.monotonic())) if end is not None
              else contextlib.nullcontext()):
            store.put_embedding(n.id, MODEL_ID, phrasings_hash(n), vector)
        if kept is not None:
            kept.append(n.id)
    return len(texts)


def _fit(lessons: list[Node], texts: float) -> int:
    """How many of `lessons`, from the first, hold no more than `texts` phrasings together."""
    n = total = 0
    for node in lessons:
        total += len(phrasings(node))
        if total > texts:
            break
        n += 1
    return n


def index(store: Store, *, timeout: float = 120.0) -> dict[str, Any]:
    """Embed every live lesson whose phrasings changed since it was last embedded, and drop the
    vectors of lessons that are gone or retired. Asks the server; `okl warm index` starts one
    in this process when none runs."""
    todo, live, have = stale(store)
    # A few dozen lessons a request: one request a lesson spent most of its time on the round trip.
    for i in range(0, len(todo), INDEX_BATCH):
        _embed_lessons(store, todo[i:i + INDEX_BATCH], timeout)
    gone = sorted(have - {n.id for n in live})
    for node_id in gone:
        store.delete_embedding(node_id, MODEL_ID)
    return {"model": MODEL_ID, "embedded": len(todo), "unchanged": len(live) - len(todo), "removed": len(gone)}


def refresh(store: Store, deadline_s: float | None = None) -> tuple[int, WarmUnavailableError | None]:
    """Embed the lessons recorded or changed since this store's vectors were made, until none is
    left or `deadline_s` (PRIME_TIMEOUT_S unless it says) has passed. Returns how many are left, and
    why the model did not answer when it runs and did not: a briefing then takes that answer rather
    than wait a second time. A briefing calls it: nothing else kept the vectors current after `okl
    warm index`, and on 2026-12-22 okl's own store held every lesson recorded since 2026-11-08
    outside the index, where the model could not find it by meaning, with nothing to say so.

    The first request is one lesson; each after it holds what the rate so far says ends in half the
    time left. A request the deadline cut off kept the server, which answers one request at a time,
    busy with it, so the prompt's own vector waited behind it and the briefing lost the model: one
    request of 32 of okl's lessons, 421 texts, took 3.5 s that day, and the second began with 1.5 s
    left. Half leaves room for a request twice as slow as the one before it.

    A store it cannot write, one another process holds locked, ends the refresh, and the briefing
    goes on with the vectors it has: before, the briefing only read, and a raised write error ended
    `okl check` with exit 2, which blocks the prompt. Each write waits for the lock only as long as
    the deadline leaves (Store.write_wait): SQLite's own wait, 5 s a write, ran past it."""
    from .store import backend_errors
    todo, _live, _have = stale(store)
    end = time.monotonic() + (PRIME_TIMEOUT_S if deadline_s is None else deadline_s)
    per_text: float | None = None
    done = 0
    while done < len(todo):
        left = end - time.monotonic()
        n = 1 if per_text is None else _fit(todo[done:done + INDEX_BATCH], left / 2 / per_text)
        if left <= 0 or n == 0:
            break
        started = time.monotonic()
        kept: list[str] = []
        try:
            sent = _embed_lessons(store, todo[done:done + n], left, end, kept)
        except WarmNotRunningError:
            # Nothing to wait for. A briefing that asks the model says it is not running and starts
            # it; one that asks nothing (no subject, a harness prompt) leaves the count to say so.
            break
        except WarmUnavailableError as e:
            return len(todo) - done, e
        except backend_errors():
            # A store another process holds locked: the lessons of this request written before the
            # refused one are in the index, and the count left says only the rest (review on #636).
            done += len(kept)
            break
        per_text = max(time.monotonic() - started, 1e-6) / max(sent, 1)
        done += n
    return len(todo) - done, None


# -- the server side --------------------------------------------------------------------------

def load_model() -> Callable[[list[str], str], list[list[float]]]:
    """Load the int8 model from okl's cache (downloading it once) and return an encoder. Raises
    WarmUnavailableError when it cannot: a file cut short raised the library's own error, which ended
    `okl warm serve` with a traceback, or with a line that named neither the model nor its folder (#635)."""
    try:
        from fastembed import TextEmbedding
        from fastembed.common.model_description import DenseModelDescription
        from fastembed.text import builtin_sentence_embedding as builtin
    except ImportError:
        raise WarmUnavailableError(f"the warm model needs its extra: pip install '{EXTRA}'") from None
    known = builtin.supported_builtin_sentence_embedding_models
    base = next(m for m in known if m.model == BASE_MODEL)
    if not any(m.model == MODEL_ID for m in known):
        known.append(DenseModelDescription(
            model=MODEL_ID, dim=base.dim, description=f"{base.description} int8.", license=base.license,
            size_in_GB=0.31, sources=base.sources, model_file="onnx/model_quantized.onnx",
            additional_files=["onnx/model_quantized.onnx_data"]))
    try:
        model = TextEmbedding(model_name=MODEL_ID, cache_dir=str(hub.model_cache_dir()))
    except Exception as e:
        folder = hub.repo_folder(hub.model_cache_dir(), str(base.sources.hf))
        raise WarmUnavailableError(
            hub.damaged_copy(f"the warm model {MODEL_ID}", folder, e, "okl warm serve")
            or f"the warm model {MODEL_ID} is not cached and could not be fetched ({hub.said(e)}); run "
               "`okl warm serve` once online"
        ) from e

    def encode(texts: list[str], kind: str) -> list[list[float]]:
        template = QUERY if kind == "query" else DOC
        out = []
        for v in model.embed([template.format(t) for t in texts], batch_size=32):
            norm = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([float(x) / norm for x in v])
        return out
    return encode


def _take_lock(path: Path) -> Any:
    """The one-server lock next to the socket, taken without waiting: the open lock file while
    this process holds it, None while another server does. A server still loading answers no
    ping, so without it every prompt in that second started another (review on #300). Where
    flock does not exist, nothing is locked."""
    if fcntl is None:
        return contextlib.nullcontext()
    lock = path.with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    f = lock.open("a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:   # another process holds it
        f.close()
        return None
    except OSError as e:      # not contention (ENOLCK and the like): never read as a running server
        f.close()
        raise WarmUnavailableError(f"the warm model's lock could not be taken ({e.strerror or e})") from None
    return f


def serve(path: Path | None = None, *, idle_exit_s: float = IDLE_EXIT_S) -> int:
    """Load the model, then answer requests on the socket until stopped or idle for
    `idle_exit_s`. One request per connection: ping, embed or stop. A second server exits at
    once while one holds the lock."""
    path = path or socket_path()
    lock = None
    for _ in range(20):   # a start's probe holds the lock for an instant; wait it out (review on #300)
        lock = _take_lock(path)
        if lock is not None:
            break
        time.sleep(0.05)
    if lock is None:
        sys.stderr.write("okl warm: another server holds the lock; this one exits\n")
        return 0
    with lock:
        return _serve(path, idle_exit_s)


def _serve(path: Path, idle_exit_s: float) -> int:
    started = time.perf_counter()
    encode = load_model()
    # The first inference allocates the runtime's working memory, about 1.1 GB once (§4z), and
    # took over TIMEOUT_S, so the first prompt after a start always fell back. Pay it here,
    # before the socket exists, so no prompt waits for it.
    encode(["warm up"], "query")
    if stopped():
        # `okl warm stop` while this was loading found no socket to ask (review on #300).
        sys.stderr.write("okl warm: stopped with `okl warm stop` while loading; exiting\n")
        return 0
    state: dict[str, Any] = {"loaded_s": round(time.perf_counter() - started, 2), "served": 0}
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    path.chmod(0o600)   # this user's prompts only
    srv.listen(8)
    srv.setblocking(False)
    last = time.monotonic()
    unread = _Unread(srv)
    try:
        # A stop asked while this was busy can time out before its answer, so the record
        # `okl warm stop` leaves is read here too (review on #300).
        while time.monotonic() - last < idle_exit_s and not stopped():
            asked = unread.next(60.0)
            if asked is None:
                continue
            last = time.monotonic()
            conn, request = asked
            with conn:
                try:
                    if _handle(conn, request, encode, state) == "stop":
                        break
                except Exception as e:  # noqa: BLE001 - one vanished or broken client must not end the server
                    # A prompt gives up after TIMEOUT_S and closes its end, so a late answer
                    # meets a broken pipe; that ended the server (review on #300).
                    sys.stderr.write(f"okl warm: a request failed: {e!r}\n")
    finally:
        unread.close()
        srv.close()
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
    return 0


class _Unread:
    """The connections whose request has not all come yet, read side by side: the server read one to its
    end before it looked at the next, so a client that connected and never finished its request kept
    every prompt from the model for 30 s, and again each time (#635). The model still answers one
    request at a time."""

    def __init__(self, srv: socket.socket) -> None:
        self._srv = srv
        self._selector = selectors.DefaultSelector()
        self._selector.register(srv, selectors.EVENT_READ)
        self._parts: dict[socket.socket, tuple[bytearray, float]] = {}   # what came, and when to give up
        self._whole: list[tuple[socket.socket, bytes]] = []

    def next(self, wait_s: float) -> tuple[socket.socket, bytes] | None:
        """A connection and its whole request, or None when none was complete within `wait_s`."""
        end = time.monotonic() + wait_s
        while not self._whole:
            now = time.monotonic()
            for conn in [c for c, (_, until) in self._parts.items() if until <= now]:
                self._drop(conn)
            if now >= end:
                return None
            for key, _ in self._selector.select(min([end, *(until for _, until in self._parts.values())]) - now):
                if key.fileobj is self._srv:
                    self._accept()
                else:
                    self._read(key.fileobj)
        return self._whole.pop(0)

    def _accept(self) -> None:
        with contextlib.suppress(OSError):   # it left between the connect and here
            conn, _ = self._srv.accept()
            conn.setblocking(False)
            self._parts[conn] = (bytearray(), time.monotonic() + REQUEST_S)
            self._selector.register(conn, selectors.EVENT_READ)

    def _read(self, conn: Any) -> None:
        buf, _ = self._parts[conn]
        try:
            chunk = conn.recv(1 << 16)
        except BlockingIOError:
            return
        except OSError:   # reset by a client that vanished
            self._drop(conn)
            return
        buf += chunk
        if not chunk or buf.endswith(b"\n"):   # its end: whole, or all there will be
            self._selector.unregister(conn)
            del self._parts[conn]
            self._whole.append((conn, bytes(buf)))

    def _drop(self, conn: socket.socket) -> None:
        self._selector.unregister(conn)
        del self._parts[conn]
        conn.close()

    def close(self) -> None:
        """Close every connection not answered."""
        for conn in [*self._parts, *(c for c, _ in self._whole)]:
            conn.close()
        self._selector.close()


def _handle(conn: socket.socket, request: bytes, encode: Encoder, state: dict[str, Any]) -> str | None:
    """Answer one connection's request; return "stop" when asked to. `state` holds the load time and
    how many embed requests were answered, which ping reports: answered, not necessarily received,
    since a check that gave up has closed its end (review on #300)."""
    conn.settimeout(REPLY_S)
    try:
        req = json.loads(request)
        op = req.get("op")
        if op == "ping":
            reply: dict[str, Any] = {"ok": True, "model": MODEL_ID, "pid": os.getpid(), **state}
        elif op == "embed" and req.get("kind") in ("query", "doc") and isinstance(req.get("texts"), list):
            vectors = encode([str(t) for t in req["texts"]], req["kind"])
            reply = {"ok": True, "dim": DIM, "vectors": base64.b64encode(_pack(vectors)).decode()}
            state["served"] += 1
        elif op == "stop":
            reply = {"ok": True}
        else:
            reply = {"ok": False, "error": f"unknown request {op!r}"}
    except (AttributeError, TypeError, ValueError) as e:   # a JSONDecodeError is a ValueError
        reply, op = {"ok": False, "error": f"bad request: {e}"}, None
    conn.sendall(json.dumps(reply).encode() + b"\n")
    return "stop" if op == "stop" else None


def installed() -> bool:
    """Whether this environment can load the model at all (the warm extra is installed)."""
    return importlib.util.find_spec("fastembed") is not None


def _interpreter_of(okl_bin: str) -> str | None:
    """The Python an okl command runs under: the one named before ` -m okl`, or the one its
    script's first line names. pip and uv write that line; where the path is too long for a
    kernel's `#!` or holds a space, the installer writes `#!/bin/sh` and the interpreter on the next
    line: pip in double quotes, or bare when the path has no space, and uv in single quotes."""
    if okl_bin.endswith(" -m okl"):
        return okl_bin[: -len(" -m okl")].strip() or None
    # A bare name is a command: the hooks find it on PATH (`command -v`), so it is found the same
    # way here, and not opened as a file beside wherever this runs.
    if os.sep not in okl_bin:
        okl_bin = shutil.which(okl_bin) or ""
    try:
        with Path(okl_bin).open("rb") as f:
            head = f.read(1024).decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    if not head or not head[0].startswith("#!"):
        return None
    words = head[0][2:].split()
    if words and Path(words[0]).name == "sh" and len(head) > 1:
        named = re.search(r"""exec'?\s+(?:"([^"]+)"|'([^']+)'|([^\s"']+))""", head[1])
        return next((g for g in named.groups() if g), None) if named else None
    if words and Path(words[0]).name == "env":
        return shutil.which(words[-1]) if len(words) > 1 else None
    return words[0] if words else None


def installed_for(okl_bin: str) -> bool | None:
    """Whether the okl a repo's hooks run (the `okl_bin` its config pins) can load the model,
    or None when that cannot be told.

    `installed()` answers for the okl that is running, which is not always the one that briefs:
    on okl's own repo the config pinned a released okl installed without the warm extra, while a
    development okl with it ran the commands, and every briefing fell back to word search for six
    days with nothing saying so but the end of a status line (#522). It asks that okl's own
    interpreter, since an older release has no command to ask."""
    return _has_module(_interpreter_of(okl_bin), "fastembed")


def _has_module(interpreter: str | None, module: str) -> bool | None:
    """Whether an interpreter can find a module, or None when it cannot be asked."""
    if not interpreter:
        return None
    probe = f"import importlib.util, sys; sys.exit(0 if importlib.util.find_spec({module!r}) else 3)"
    try:
        done = subprocess.run([interpreter, "-c", probe], capture_output=True, timeout=COMMAND_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 3: False}.get(done.returncode)


def _hooks_take(candidate: object) -> bool:
    """Whether a hook would run this OKL_BIN, pin or command on PATH (`try_pinned` in the hook
    scripts). `<python> -m okl` counts only when that Python can import okl: a venv whose okl was
    uninstalled keeps its Python, and the hooks move on from it. Anything else is a command the
    hooks run when it is there, so one whose first line cannot be read is taken, and okl then
    says it could not tell what that okl can load. One whose own Python is gone cannot start,
    and the hooks go on to the next place (#152).

    Asking any `<python> -m okl` only whether its Python started took a pin the hooks skip, and
    refusing a command whose first line could not be read skipped one the hooks run: both named
    an okl the hooks never ran (found by the review at a push on #525)."""
    if not isinstance(candidate, str) or not candidate.strip():
        return False
    if candidate.endswith(" -m okl"):
        return _has_module(_interpreter_of(candidate), "okl") is True
    if not shutil.which(candidate):
        return False
    interpreter = _interpreter_of(candidate)
    return interpreter is None or _has_module(interpreter, "sys") is True


def hooks_okl(pinned: object) -> str:
    """The okl a repo's hooks run, found in the order each hook looks (`resolve_okl` in the hook
    scripts): OKL_BIN, the `okl_bin` the config pins, `okl` on PATH, then `python3 -m okl`. The
    first the hooks would take is the one; "" when there is none.

    Asking only the pin missed the other three: a session that sets OKL_BIN runs that okl
    whatever the config says, and a repo with no pin runs the first okl on PATH, which need not
    be the okl running `okl doctor` (lesson n_ec568941f68a, found by the review at a push)."""
    python3 = shutil.which("python3")
    for candidate in (os.environ.get("OKL_BIN"), pinned, shutil.which("okl")):
        if _hooks_take(candidate):
            return str(candidate)
    return f"{python3} -m okl" if python3 and _has_module(python3, "okl") is True else ""


def log_path() -> Path:
    """Where the server writes what it says, including why it failed to load."""
    return socket_path().with_suffix(".log")


def _stopped_path() -> Path:
    return socket_path().with_suffix(".stopped")


def _started_path() -> Path:
    return socket_path().with_suffix(".started")


def model_revision() -> str:
    """The model's revision in okl's cache: the hub snapshot(s) its files came from, "" when none
    is there. A cache of document vectors keys on it, so new model files cannot meet old vectors
    (review on #300)."""
    return ",".join(sorted(p.name for p in hub.model_cache_dir().glob("models--*embeddinggemma*/*snapshots/*")
                           if p.is_dir()))


def stopped() -> bool:
    """Whether the person stopped the server with `okl warm stop` and has not started it since:
    the default then leaves it off (review on #300: the next prompt started it again)."""
    return _stopped_path().exists()


def resume() -> None:
    """Undo `okl warm stop`: what the person's own start, index or serve does first. The
    default's start for a prompt never does (review on #300), nor the server a start spawns
    (review on #320)."""
    _stopped_path().unlink(missing_ok=True)


def start(*, wait_s: float = 0.0, settle_s: float = 0.0) -> dict[str, Any] | None:
    """Start the server in the background unless one answers; with `wait_s`, wait that long
    for it to load. Returns its ping, or None while it is still loading.

    A held lock is a server loading, which will answer, or one exiting after a stop or its idle
    time, which will let go: an `okl warm start` right after `okl warm stop` read the exiting one
    as loading, waited for its answer and spawned nothing, and said it was starting (#602). So
    while it waits, up to `wait_s` or `settle_s`, whichever is longer, it takes the lock again and
    spawns once it is free; a holder that does neither by then raises WarmBusyError. A prompt's
    start gives neither: on a held lock it returns None at once, and never waits."""
    began = time.monotonic()
    running = ping()
    if running:
        return running
    if not installed():
        raise WarmUnavailableError(f"the warm model needs its extra: pip install '{EXTRA}'")
    deadline = began + max(wait_s, settle_s)
    while (probe := _take_lock(socket_path())) is None:
        left = deadline - time.monotonic()
        if left <= 0:
            if deadline > began:
                raise WarmBusyError(f"a server holds the lock and neither answered nor let go in "
                                    f"{deadline - began:g} s: it is still loading, or slow to exit")
            return None   # a prompt's start: one is loading, or exiting; do not start another
        time.sleep(min(0.1, left))
        # each ping within what is left, so the wait ends at its deadline, not a ping after it
        running = ping(max(0.01, min(TIMEOUT_S, deadline - time.monotonic())))
        if running:
            return running
    with probe:   # released at once, for the server to take; the fallback has no close() (review on #300)
        pass
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    _started_path().touch()
    with log.open("ab") as out:
        subprocess.Popen([sys.executable, "-m", "okl", "warm", "serve", "--spawned"], stdin=subprocess.DEVNULL,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    return _wait(wait_s - (time.monotonic() - began))


def _wait(wait_s: float) -> dict[str, Any] | None:
    """Ping until the server answers or `wait_s` passes."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        time.sleep(0.25)
        running = ping()
        if running:
            return running
    return None


def revive() -> str:
    """For a prompt that found no server: start one for the next prompt, unless one is loading or
    the last start, under RESTART_AFTER_S ago, did not come up. Returns what it found: "started",
    "loading" (the lock is held, or the start is under STARTING_S old) or "failed". Raises what
    start() raises (review on #300: a server that crashed while loading was started again on
    every prompt)."""
    probe = _take_lock(socket_path())
    if probe is None:
        return "loading"
    with probe:
        pass
    try:
        since = time.time() - _started_path().stat().st_mtime
    except OSError:
        since = None
    if since is not None and since < STARTING_S:
        return "loading"
    if since is not None and since < RESTART_AFTER_S:
        return "failed"
    start()
    return "started"


def stop() -> bool:
    """Ask a running server to exit, and keep the default from starting it again until `okl warm
    start` (review on #300). False when none answered. It returns once the server has let go of its
    lock, so a start or serve right after it takes the lock (#602); a server that answered but still
    holds it after SETTLE_S raises WarmBusyError, not a True a serve would then trip on. The record
    is left after the request: the server reads it too, and left first it could end the server
    before the request was read, which then said none had answered (#320)."""
    try:
        _ask({"op": "stop"}, COMMAND_TIMEOUT_S)
    except WarmUnavailableError:
        return False
    finally:
        _stopped_path().parent.mkdir(parents=True, exist_ok=True)
        _stopped_path().touch()
    if not _let_go(SETTLE_S):
        raise WarmBusyError(f"the server answered the stop but still holds its lock after {SETTLE_S:g} s: "
                            "it is slow to exit")
    return True


def _let_go(wait_s: float) -> bool:
    """Wait until no server holds the lock, up to `wait_s`: the server answers a stop before it
    leaves its loop, and a start or serve right after the stop found the lock held and started
    nothing (#602). False when one still holds it."""
    deadline = time.monotonic() + wait_s
    while True:
        probe = _take_lock(socket_path())
        if probe is not None:
            with probe:   # released at once: the next start or serve takes it
                pass
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
