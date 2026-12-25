"""The shared OKL service — a small FastAPI app exposing check/record/search/link.

This is the "option 3" piece: one always-on service that owns the database, so
any repo on any machine reaches the SAME curated knowledge via a URL. Storage is
the store OKL_DATABASE_URL names (postgres://... when you deploy), or else the one of
the repo it starts in; with neither it refuses to start. The code here never changes
when you promote the backend.

Run: `okl serve` (or `uvicorn okl.service:app`).
"""
from __future__ import annotations

import hmac
import logging
import os
import threading
from typing import Any, Literal

from . import core, decide
from .client import OKLNotConfiguredError, model_wait_setting, store_url
from .store import Store

# How long into one /check the hybrid index's refresh and the reranker may still start work, unless
# OKL_MODEL_WAIT says. What has started ends, so an answer can come later than this; it is kept under the 5 s a client waits for the first of the answer (client._HTTP_TIMEOUT_S). A long prompt
# reranked piece by piece took longer, so its client gave up on an answer that was coming.
MODEL_WAIT_S = 3.0


def _version() -> str:
    # Was hard-coded "0.1.0" through six releases (docs audit).
    try:
        from importlib.metadata import version
        return version("observed-knowledge-ledger")
    except Exception:  # noqa: BLE001 - a source checkout without metadata still serves
        return "unknown"

try:
    from fastapi import FastAPI, Header, HTTPException
    from pydantic import BaseModel, ConfigDict, Field
except ImportError as e:  # pragma: no cover
    raise RuntimeError("The service needs FastAPI: install 'observed-knowledge-ledger[service]'") from e


class CheckReq(BaseModel):
    """Request body for POST /check."""

    repo: str
    task: str = ""
    # Repo-relative files about to be read or edited: answered with the lessons governing them,
    # in place of a task (#94). A client sends them only when it asked, and refuses an answer
    # without them, so an older service is never read as "nothing governs this file".
    paths: list[str] | None = None
    limit: int = 12
    interests: list[str] | None = None   # the calling repo's declared subject tags
    hybrid: str | None = None            # None, "rrf" or "linear" (#258); the service's own vectors
    index: bool = False                  # the index arm (REPORT §4r)
    near_misses: bool = False            # the near-miss arm (REPORT §4s)
    rerank: bool = False                 # the cross-encoder second stage (REPORT §4t); the service's own model
    # How candidates become a briefing (#291, REPORT §4w); a closed set, so an unknown value is a
    # 422 from validation rather than a 500 from inside check.
    decision: Literal["floor", "calibrated", "tiered"] = decide.DEFAULT
    # False when the caller briefs no agent (okl intake), so the lookup counts as no exposure.
    log: bool = True


class RecordReq(BaseModel):
    """Request body for POST /record: one lesson to write. type, title and scope are required."""

    type: str
    title: str
    scope: str
    repo: str | None = None
    body: str | None = None
    status: str | None = None
    found_by: str | None = None
    ttl_days: int | None = None
    owner: str | None = None
    files: str | None = None
    symptom: str | None = None
    fix: str | None = None
    tags: str | None = None
    # A pack writes aliases as a list and `okl seed` against a service forwards it as one;
    # core.record joins either form (review on #266).
    aliases: str | list[str] | None = None
    # Phrasings of the moments the lesson applies, one per line or a list (#291); a pack
    # forwarded by `okl seed` sends a list, as it does for aliases.
    triggers: str | list[str] | None = None
    # Was missing, and pydantic drops unknown fields silently: `okl record --applies-to`
    # against a shared service stored the lesson as valid on every stack (docs audit).
    applies_to: str | None = None
    id: str | None = None
    verified: bool = False
    # okl seed re-importing a lesson the store holds: keep its verification (#110).
    keep_verification: bool = False
    # An explicit overwrite of an existing id; without it, a re-record is refused (R1).
    replace: bool = False
    # The id a renamed pack's record had before, which this one carries over and supersedes
    # (#379). Sent by `okl seed` against a service.
    supersedes: str | None = None


class SearchReq(BaseModel):
    """Request body for POST /search."""

    query: str
    scope: str | None = None
    node_types: list[str] | None = None
    limit: int = 25


class LinkReq(BaseModel):
    """Request body for POST /link and POST /unlink. Closed: a misspelled field is refused, not dropped."""

    model_config = ConfigDict(extra="forbid")

    src: str
    rel: str
    dst: str


class UpdateFields(BaseModel):
    """The fields POST /update may change (core.UPDATABLE_FIELDS), typed like /record.

    Typed and closed: an untyped dict let `ttl_days="x"` reach the store, where it was
    written and then crashed every read of the lesson (review of okl R1).
    """

    model_config = ConfigDict(extra="forbid")

    type: str | None = None
    title: str | None = None
    scope: str | None = None
    body: str | None = None
    status: str | None = None
    found_by: str | None = None
    ttl_days: int | Literal[""] | None = None   # "" clears it, as it does locally (#231)
    owner: str | None = None
    files: str | None = None
    symptom: str | None = None
    fix: str | None = None
    tags: str | None = None
    applies_to: str | None = None
    aliases: str | list[str] | None = None   # a list clears when empty, as core.update reads it
    triggers: str | list[str] | None = None  # likewise (#291)


class UpdateReq(BaseModel):
    """Request body for POST /update: the fields to change on one lesson (core.update)."""

    id: str
    repo: str | None = None   # what scope "repo" becomes repo:<name> against
    fields: UpdateFields


class RetireReq(BaseModel):
    """Request body for POST /retire (core.retire)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    reason: str
    by: str | None = None
    obsolete: bool = False


class SyncReq(BaseModel):
    """Request body for POST /sync (core.import_rows): whole rows of another store."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    retirements: list[dict[str, Any]] = Field(default_factory=list)


class CheckRunReq(BaseModel):
    """Request body for POST /check-run (core.log_check)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    passed: bool
    command: str
    outcome: str
    expect: str | None = None
    commit: str | None = None
    seconds: float | None = None     # how long the run took (#467); a client from before it sends none
    covers: str | None = None        # what the check is claimed to cover (#524); sent only when claimed


class VerifyReq(BaseModel):
    """Request body for POST /verify."""

    id: str
    evidence: str   # the observed check that passed (command + timestamp)
    commit: str | None = None   # git HEAD the check passed at; drift diffs against it (#102)


def create_app(store: Store | None = None, copy: bool | None = None) -> FastAPI:  # noqa: C901, PLR0915 - a declarative route table, see pyproject
    """Build the HTTP app over `store`, or over the one okl resolves here: the store
    OKL_DATABASE_URL names, else the one of the repo this runs in (`client.store_url`).

    With none, it raises OKLNotConfiguredError. It used to open ./okl.db in the current
    directory, so a deployment that lost the variable came up healthy, serving and writing
    a new, empty file. When OKL_TOKEN is set, every route except /health
    needs it as a bearer token and the API docs routes (/openapi.json, /docs, /redoc)
    are switched off.

    `copy` (default: OKL_SERVICE_COPY=1, which `okl serve --copy` sets) serves a copy that `okl
    push` keeps from a local store, the one CI reads: it takes POST /sync and refuses every other
    write, since the local store is the source of truth and a push would overwrite anything
    decided here. A service that is not a copy refuses /sync, for the same reason.
    """
    # Optional shared-secret gate. If OKL_TOKEN is set it covers READS as well as
    # writes. Reads used to be open while writes were gated, which meant a deployed
    # service handed anyone who found the URL a `GET /nodes` dump of the org's entire
    # encoded body — its known defects, its retired identifiers, its architecture
    # decisions. That is a catalogue of where the org is weak, and it is exactly the
    # material the layer exists to collect. If you set a token, you want it private.
    # An empty one is no token. It used to take the docs routes down while `_auth` let every
    # request through, and compose's `${OKL_TOKEN:-}` hands a process exactly that (#371).
    token = os.environ.get("OKL_TOKEN") or None
    if token is None:
        # Both entry points refuse this unless told otherwise (#371): `okl serve` off
        # loopback, `module:app` on any address. What starts anyway was asked to, or runs on
        # a laptop, and it still says so on every start.
        logging.getLogger(__name__).warning(
            "OKL: OKL_TOKEN is not set or is empty, so every route, GET /nodes included, is open to anyone "
            "who can reach this service. Set it unless only this machine can (docs/DEPLOY.md §2).")
    # The same reasoning reaches the spec routes, and they were missed when the data
    # routes were closed: FastAPI serves /openapi.json, /docs and /redoc to anyone by
    # default, and no `_auth` call can protect them because the framework mounts them
    # itself. They leak the endpoint list, every schema and where the credential is
    # required — the map you would draw before attacking the routes. Setting the token
    # is the signal that this instance is not a laptop, so the spec comes down with it.
    private = token is not None
    app = FastAPI(title="okl — Observed Knowledge Ledger", version=_version(),
                  openapi_url=None if private else "/openapi.json",
                  docs_url=None if private else "/docs",
                  redoc_url=None if private else "/redoc")
    if store is None:
        url = store_url()
        if url is None:
            raise OKLNotConfiguredError(
                "nothing names a store to serve: set OKL_DATABASE_URL, or start the service in a repo "
                "set up with `okl init`. It will not start on a new, empty okl.db in this directory.")
        store = Store(url)
    _store = store
    # Writes read a lesson, change it and write it back (record's existence check, update,
    # verify). The endpoints run on a thread pool, so two requests could interleave and
    # one change would be lost without an error: measured at 60 in 150 rounds of two
    # concurrent updates (review of okl R1). One lock per app serialises them. It does not
    # span several worker processes; run one, as the Postgres backend's autocommit
    # connection already assumes.
    _write = threading.Lock()

    def _auth(authorization: str | None) -> None:
        # compare_digest, so the time a refusal takes says nothing of how much matched (#195);
        # on bytes, because on str it raises for a header that is not ASCII, a 500 not a 401.
        if token and not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
            raise HTTPException(status_code=401, detail="missing or bad bearer token")

    # A copy that okl push keeps decides nothing itself: the local store is the source of truth (the
    # maintainer's choice, 2026-12-04), and a push would overwrite whatever was decided here
    # (lesson importer-keeps-local-decision, review of #505).
    is_copy = os.environ.get("OKL_SERVICE_COPY") == "1" if copy is None else copy
    _store.is_copy = is_copy
    # Refused here rather than at each request: a value okl cannot read should stop the deploy.
    model_wait = model_wait_setting(os.environ.get("OKL_MODEL_WAIT"), None) or MODEL_WAIT_S

    def _writable(what: str) -> None:
        if is_copy:
            raise HTTPException(status_code=409, detail=(
                f"this service is a copy that okl push keeps from a local store, so {what} is refused here: "
                "change the lesson in that store and push again"))

    @app.get("/health")
    def health() -> dict[str, Any]:
        # Deliberately open even when a token is set: schedulers and load balancers
        # probe this before they hold any credential, and a deploy that cannot be
        # health-checked never goes live. It returns a count and a backend name, no content.
        return {"ok": True, "nodes": len(_store.all_nodes()), "backend": _store.url.split(":")[0]}

    @app.post("/check")
    def check(req: CheckReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        if req.paths is not None:
            if not req.paths:
                raise HTTPException(status_code=422, detail="no paths given: nothing was checked")
            result = core.check_paths(_store, req.repo, req.paths)
            if req.log:
                core.record_briefing(_store, req.repo, result)
            return result
        if not req.task.strip():
            raise HTTPException(status_code=422, detail="give a task, or the paths of the files about to change")
        result = core.check(_store, req.repo, req.task, limit=req.limit,
                            interests=req.interests, hybrid=req.hybrid, index=req.index,
                            near_misses=req.near_misses, rerank=req.rerank, decision=req.decision,
                            model_wait=model_wait)
        # The service is the only party that sees every client's briefings (#129).
        if req.log:
            core.record_briefing(_store, req.repo, result)
        return result

    @app.post("/record")
    def record(req: RecordReq, authorization: str | None = Header(default=None)) -> dict[str, str]:
        _auth(authorization)
        _writable("POST /record")
        try:
            with _write:
                node_id = core.record(_store, **req.model_dump())
        except ValueError as e:
            # Validation (unknown tag, bad scope) is the CALLER's error and must carry the
            # message (e.g. the tag vocabulary) — a 500 hides it and reads as an outage.
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"id": node_id}

    @app.post("/search")
    def search(req: SearchReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        return {"results": core.search(_store, req.query, req.scope, req.node_types, req.limit)}

    @app.post("/link")
    def link(req: LinkReq, authorization: str | None = Header(default=None)) -> dict[str, bool]:
        _auth(authorization)
        _writable("POST /link")
        try:
            core.link(_store, req.src, req.rel, req.dst)
        except ValueError as e:
            # An unknown relation is the caller's mistake, as in /record: a 500 here made
            # the client report a typo as an outage (#119).
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True}

    @app.post("/unlink")
    def unlink(req: LinkReq, authorization: str | None = Header(default=None)) -> dict[str, bool]:
        _auth(authorization)
        _writable("POST /unlink")
        try:
            core.unlink(_store, req.src, req.rel, req.dst)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True}

    @app.post("/update")
    def update(req: UpdateReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        _writable("POST /update")
        try:
            with _write:
                return core.update(_store, req.id, repo=req.repo,
                                   **req.fields.model_dump(exclude_unset=True))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    # `:path`, so an id holding a "/" is found: without it the route never matched the
    # decoded id, and `okl show auth/idor` worked locally and was a 404 here.
    @app.get("/node/{node_id:path}")
    def node(node_id: str, repo: str | None = None, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        # A missing lesson is an explicit null, so a 404 keeps meaning "no such route"
        # (an older service) and the client never mistakes that for a missing lesson.
        return {"node": core.get(_store, node_id, repo)}

    @app.post("/retire")
    def retire(req: RetireReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        _writable("POST /retire")
        try:
            with _write:
                return core.retire(_store, req.id, req.reason, by=req.by, obsolete=req.obsolete)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.post("/check-run")
    def check_run(req: CheckRunReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        _writable("POST /check-run")
        try:
            with _write:
                core.log_check(_store, req.id, passed=req.passed, command=req.command,
                               outcome=req.outcome, expect=req.expect, commit=req.commit,
                               seconds=req.seconds, covers=req.covers)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True}

    @app.post("/verify")
    def verify(req: VerifyReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        _writable("POST /verify")
        try:
            with _write:
                return core.verify(_store, req.id, req.evidence, req.commit)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/metric/recurrence")
    def recurrence(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        report = core.recurrence_report(_store)
        # ONE computation, served in both shapes. The legacy keys used to come from a
        # separate SQL join that could not read the seed packs' `defect RECURS_IN <repo>`
        # form, so one payload could say count 0 beside report.armed 1. They are now
        # derived from the report: one row per gate, the shape older clients read.
        rows = core.recurrence_rows(report)
        return {"recurrence_after_arming": rows, "count": len(rows), "report": report}

    @app.get("/metric/exposure")
    def exposure(repo: str, interests: str = "",
                 authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        wanted = [t for t in interests.split(",") if t] or None
        return {"report": core.exposure_report(_store, repo, wanted)}

    @app.get("/metric/hygiene")
    def hygiene(repo: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        return {"report": core.hygiene_report(_store, repo)}

    @app.get("/nodes")
    def nodes(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        from dataclasses import asdict
        rows = [asdict(n) for n in _store.all_nodes()]
        return {"nodes": rows, "count": len(rows)}

    # A page of the edges, never all of them whatever is asked: `count` is how many there are,
    # and a reader asks again from `offset` until it has them. The cap is the service's, so one
    # request cannot ask for a reply that grows with the store.
    @app.get("/edges")
    def edges(offset: int = 0, limit: int = core.IMPORT_MAX_ROWS,
              authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        rows = core.all_edges(_store)
        start = max(offset, 0)
        return {"edges": rows[start:start + max(1, min(limit, core.IMPORT_MAX_ROWS))], "count": len(rows)}

    # A copy of another store's rows, as `okl push` sends them: this service is then what CI
    # reads in place of the gitignored store a runner cannot see. A malformed row is the
    # caller's error and says which.
    @app.post("/sync")
    def sync(req: SyncReq, authorization: str | None = Header(default=None)) -> dict[str, int]:
        _auth(authorization)
        if not is_copy:
            raise HTTPException(status_code=409, detail=(
                "this service is not a copy, so it refuses okl push: a push would overwrite what was decided "
                "here. Serve a copy for CI with `okl serve --copy` (or OKL_SERVICE_COPY=1)"))
        try:
            with _write:
                return core.import_rows(_store, req.nodes, req.edges, req.retirements)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    """Build `app` on first attribute access, not at import.

    Every ASGI host — uvicorn, gunicorn, a platform's default start command — is
    pointed at `module:app`, and that is what this module's own docstring tells you
    to run. `app` used to be a module-level `None` that `run()` reassigned as a side
    effect, so `uvicorn okl.service:app` served a None: the process started, bound the
    port, looked healthy to anything watching the port, and answered 500 to every
    request. A deploy that fails at startup is a nuisance; one that comes up and then
    fails every call is an outage that reads as a bug in the caller.

    PEP 562 module `__getattr__` fires only when normal lookup fails, which is what
    keeps the database out of import time: `import okl.service` still touches nothing,
    so the CLI and the tests can import this module without a configured backend.
    """
    if name == "app":
        global _app
        if _app is None:
            _refuse_an_open_store()
            _app = create_app()
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _refuse_an_open_store() -> None:
    """Refuse to build `module:app` with no token, unless OKL_ALLOW_NO_TOKEN=1 (#371).

    Only an ASGI host reaches `app`; `okl serve` builds its app in `run()` and refuses off
    loopback itself. Here the bind address is out of sight, and `uvicorn okl.service:app
    --host 0.0.0.0` is the form the deploy guide gives containers and platforms, so it
    refuses on every address: a deploy that fails at startup beats one that serves the
    whole store to anyone who can reach the port.
    """
    if os.environ.get("OKL_TOKEN") or os.environ.get("OKL_ALLOW_NO_TOKEN") == "1":
        return
    raise RuntimeError(
        "OKL: refusing to build the app without OKL_TOKEN: every route, GET /nodes included, "
        "would be open to anyone who can reach the port, and this entry point cannot see which "
        "address it is bound to. Set OKL_TOKEN, or set OKL_ALLOW_NO_TOKEN=1 when only this "
        "machine can reach it or a proxy in front authenticates (docs/DEPLOY.md §2).")


def run(host: str, port: int = 8080) -> None:
    """Serve the app with uvicorn. `create_app()` is called here, not at import.

    No default host: `okl serve` refuses a host other than loopback when no token is set
    (#371), and a caller that skips it should choose the address knowingly.
    """
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)
