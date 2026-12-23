"""Tests never touch a real store, whatever the developer's shell has exported.

Incident (2026-09-27): OKL_DATABASE_URL was exported in a shell so `okl drift` could find
the main tree's store from a git worktree; two `pytest` runs inherited it and wrote 28
org-scoped fixture records into the real .okl/okl.db, where they would have reached every
briefing. okl has no delete on purpose, so the cleanup was direct SQL. This fixture makes
the suite deaf to those variables. Tests that need a store name one explicitly.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

STORE_VARS = ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_ALLOW_NO_TOKEN")
# The settings that change what a briefing holds or says. A developer's shell may set any of
# them, and a test that asserts a default must see the default (review on #299).
# OKL_BRIEFING_LOG too: the evals export it as 0, and a suite run in that shell failed every test
# that asserts an agent's briefing is logged.
BRIEFING_VARS = ("OKL_DECISION", "OKL_HYBRID", "OKL_RERANK", "OKL_WARM", "OKL_QUIET",
                 "OKL_BRIEFING_LIMIT", "OKL_BRIEFING_COMPACT", "OKL_BRIEFING_LOG", "OKL_STANDING",
                 "OKL_REVIEW_AFTER_WRITING")
# The variables that locate a git repository, as git names them. Run from inside a git hook
# they are set, and a test that makes a repository under tmp_path would commit to and read the
# caller's instead (review on #305).
GIT_REPO_VARS = tuple(subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True,
                                     text=True).stdout.split())


@pytest.fixture(autouse=True)
def _no_real_store():
    # Its own MonkeyPatch, never the test's `monkeypatch`: a test's `monkeypatch.undo()` reverts
    # every change made through that fixture, so these went with it and a developer's exported
    # store was back for the rest of the test (CodeRabbit on #380).
    with pytest.MonkeyPatch.context() as mp:
        for var in (*STORE_VARS, *BRIEFING_VARS, *GIT_REPO_VARS):
            mp.delenv(var, raising=False)
        # No proxy: tests that call real urllib on 127.0.0.1 went through an inherited http_proxy
        # (CodeRabbit CLI review of #505). no_proxy=* also stops macOS's system proxy settings,
        # which urllib reads when no proxy variable is set.
        for var in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            mp.delenv(var, raising=False)
        mp.setenv("no_proxy", "*")
        mp.setenv("NO_PROXY", "*")
        # The warm model's socket and the records beside it (`okl warm stop`, the last start)
        # are per user, in ~/.cache/okl: a test must neither reach a developer's running server
        # nor read or write those records (review on #300). Under /tmp: a socket's path has a
        # length limit.
        warm_dir = tempfile.mkdtemp(prefix="okl", dir="/tmp")
        mp.setenv("OKL_WARM_SOCKET", str(Path(warm_dir) / "warm.sock"))
        # The stores a hybrid search found locked, kept for REFUSED_FOR_S per process: one test's
        # refused `sqlite:///:memory:` would silence the vector writes of the next on its worker
        # (the lesson review on #636).
        mp.setattr("okl.semantic._REFUSED", {})
        yield
    shutil.rmtree(warm_dir, ignore_errors=True)


@pytest.fixture
def serve_in_process(monkeypatch):
    """Send the Client's requests to an okl service app in this process: the Client's real remote
    code (urllib, its error mapping) talks to the real app, with no socket. Call it with the app;
    it returns what the client sent: `sent`, each posted (path, body) as it left the client, and
    `headers`, each request's headers."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    import io
    from types import SimpleNamespace
    from urllib.error import HTTPError
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    apps: dict = {}

    def serve(app, origin=None):
        """Serve `app` for `origin` (scheme://host), or for any origin no other app names. One app
        for every URL let a test that meant to reach two services reach only the last (#505)."""
        api = TestClient(app)
        seen = SimpleNamespace(api=api, sent=[], headers=[])
        apps[origin] = (api, seen)

        def urlopen(req, timeout=None):
            u = urlsplit(req.full_url)
            api, seen = apps.get(f"{u.scheme}://{u.netloc}") or apps[None]
            if req.data:
                seen.sent.append((u.path, json.loads(req.data)))
            seen.headers.append({k.lower(): v for k, v in req.header_items()})
            r = api.request(req.get_method(), u.path + (f"?{u.query}" if u.query else ""),
                            content=req.data, headers=dict(req.header_items()))
            if r.status_code >= 400:
                raise HTTPError(req.full_url, r.status_code, r.reason_phrase, None,
                                io.BytesIO(r.content))
            return Reply(r.content)

        monkeypatch.setattr("okl.client._req.urlopen", urlopen)
        return seen

    return serve


@pytest.fixture
def remote(tmp_path, monkeypatch, serve_in_process):
    """A repo connected to an okl service served in-process (`serve_in_process`). Both reviews
    found remote paths that only ever had their service posted to directly, never via Client."""
    from types import SimpleNamespace

    from okl.service import create_app
    from okl.store import Store

    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(
        json.dumps({"repo": "r", "service_url": "http://okl.test"}))
    store = Store("sqlite:///:memory:")
    app = create_app(store=store)
    seen = serve_in_process(app)
    return SimpleNamespace(store=store, app=app, api=seen.api, sent=seen.sent)
