"""End-to-end tests for the knowledge layer.

Every test follows ARRANGE / ACT / ASSERT with a short story per phase, so a reader
can learn the contract being checked without opening the code under test. Where a test
guards a security boundary, an ordering rule, or a "silence is not safety" invariant,
the assertions are numbered and each says which failure it prevents.
"""
import contextlib
import dataclasses
import importlib.util
import json
import os
import shlex
import sys
from datetime import UTC
from pathlib import Path
from urllib import request as _req

import pytest

from okl import core
from okl.store import _REVIEW_ADDED, Edge, Node, Retirement, ReviewRun, Store


def check_floor(*args, **kwargs):
    """`core.check` under the word floor (REPORT §4n, §4v). The default decision is calibrated
    since §4w; the tests that call this exercise what the floor does on few-word fixtures (one
    shared word briefs, a gate linked to a briefed defect stays), which the calibrated line
    does by design not do."""
    return core.check(*args, decision="floor", **kwargs)


@pytest.fixture
def store():
    """A throwaway store per test.

    `sqlite:///:memory:` keeps the database in RAM, so tests never touch a real file,
    never see each other's records, and run in milliseconds. The `yield` hands it to the
    test; everything after the yield is teardown that pytest runs even if the test fails.
    """
    s = Store("sqlite:///:memory:")
    yield s
    s.close()


def test_node_roundtrip(store):
    """A record written to the store comes back unchanged. The foundation everything
    else assumes: if this breaks, every other test is meaningless."""
    # ARRANGE / ACT — write one record. add_node returns the id the store assigned it.
    nid = store.add_node(Node(type="Gate", title="import all class_paths", scope="org"))

    # ACT — read it back by that id
    got = store.get_node(nid)

    # ASSERT — the record exists and its fields survived the trip intact
    assert got is not None, "a record written must be findable by the id we were given"
    assert got.title == "import all class_paths"
    assert got.scope == "org"


def test_bad_type_and_scope_rejected(store):
    """Type and scope are closed vocabularies, enforced at write time.

    Why it matters: `check` routes records by type and filters them by scope. A typo in
    either would produce a record that is stored but never retrieved — invisible, and
    worse than a loud failure, because the author believes the rule is protecting them.
    """
    # ARRANGE / ACT / ASSERT (1) — an unknown type is refused
    with pytest.raises(ValueError):
        store.add_node(Node(type="Nonsense", title="x", scope="org"))

    # ARRANGE / ACT / ASSERT (2) — scope must be "org" or "repo:<name>"; "global" is neither
    with pytest.raises(ValueError):
        store.add_node(Node(type="Gate", title="x", scope="global"))


def test_check_buckets_gate_with_catches(store):
    """A gate surfaced in a briefing arrives with the defect it catches attached.

    This is what makes a briefing actionable rather than bossy: "run this check" is an
    order, but "run this check, because it catches THIS bug" is a reason. The link is
    what carries the reason, so the briefing must follow it.
    """
    # ARRANGE — a defect, and the automated gate that catches it, joined by a CATCHES edge
    d = core.record(store, type="Defect", title="rslearn class_path wrong", scope="org",
                    body="module paths written from memory", verified=True)
    g = core.record(store, type="Gate", title="check-scaffold-classpaths",
                    scope="org", body="import all 23 class_paths", verified=True)
    core.link(store, g, "CATCHES", d)

    # ACT — a task whose words overlap both records
    res = check_floor(store, repo="new-repo", task="scaffold rslearn model class_path")

    # ASSERT (1) — the gate was routed into the armed_gates bucket, not lost among rules
    assert res["armed_gates"], "gate should surface for a matching task"
    # ASSERT (2) — and the briefing walked the CATCHES edge to explain WHY it is armed
    assert any("rslearn class_path wrong" in c for c in res["armed_gates"][0]["catches"])


def test_curation_boundary_repo_scope_isolated(store):
    """Scope is the governance boundary, and it holds in both directions.

    This is the single rule that keeps a shared store usable. Without it, one project's
    quirks flood every other project's briefings, people stop reading them, and the whole
    layer becomes noise. The test therefore checks BOTH directions: it must not leak, and
    it must still reach its owner.
    """
    # ARRANGE — a rule true only of one repo, recorded with repo: scope
    core.record(store, type="Rule", title="dotnet regex newline trap", scope="repo:dotnet-repo",
                body="$ matches before trailing newline")

    # ACT (1) — a DIFFERENT repo asks about the very same subject
    res = core.check(store, repo="the geospatial repo", task="regex newline trap validation")
    # ASSERT (1) — it stays invisible. A word-match is not enough to cross the boundary.
    assert not res["rules"], "repo-scoped node must not leak into another repo's check"

    # ACT (2) — the owning repo asks the same question
    res2 = core.check(store, repo="dotnet-repo", task="regex newline trap validation")
    # ASSERT (2) — it is delivered. Isolation must not become suppression.
    assert res2["rules"], "owning repo should see its own repo-scoped rule"


def test_org_scope_visible_everywhere(store):
    """The other half of the boundary: org-scoped records reach every repo, including
    ones that did not exist when the record was written. That reach is the entire point
    of a shared layer — a lesson paid for once should protect the next project too."""
    # ARRANGE — prior art recorded org-wide (a fact about the world, not about one repo)
    core.record(store, type="PriorArt", title="Evangelista 2018 the study basin", scope="org",
                status="live", body="THREAT: refutes novelty claim")

    # ACT — a repo the record has never heard of asks a related question
    res = core.check(store, repo="any-new-repo", task="the target species change mapping the study basin")

    # ASSERT — it arrives, routed to the prior-art bucket so it reads as a warning
    assert res["threat_prior_art"], "org-scope prior art should reach every repo"


def test_staleness_demotes_not_deletes(store):
    """An expired record is marked stale, never removed.

    Deleting it would destroy the record that it was once true, and with it the ability
    to ask "when did we stop believing this, and why?". Demotion keeps the history and
    still stops a reader from trusting it blindly.
    """
    # ARRANGE — a record with a 1-day TTL, last verified at epoch 0 (1970), so far past due
    old = Node(type="Rule", title="license present", scope="org", ttl_days=1,
               verified_at=0)
    nid = store.add_node(old)

    # ACT — read it back
    n = store.get_node(nid)

    # ASSERT (1) — it is still there. Expiry demotes; it does not delete.
    assert n is not None, "an expired record must survive, not vanish"
    # ASSERT (2) — and it reports itself as stale so a briefing can flag it
    assert n.is_stale() is True


def test_recurrence_metric(store):
    """The metric the whole system is scored on: a defect class that came back even
    though a gate existed to catch it.

    It is deliberately an outcome measure, not an activity measure. "How many rules did
    we record" always goes up and flatters the system; "did the same mistake happen
    again" is the only number that can embarrass it.
    """
    # ARRANGE — a known defect and the gate that catches it
    d = core.record(store, type="Defect", title="class_path wrong", scope="org")
    g = core.record(store, type="Gate", title="classpath gate", scope="org")
    core.link(store, g, "CATCHES", d)

    # ASSERT (1) — baseline: a gate existing is not itself a recurrence
    assert core.recurrence_report(store)["armed"] == [], "no recurrence has happened yet"

    # ACT — the defect recurs in a repo that never armed that gate (RECURS_IN edge)
    repo_node = core.record(store, type="Entity", title="dotnet-repo", scope="repo:dotnet-repo",
                            repo="dotnet-repo")
    core.link(store, repo_node, "RECURS_IN", d)
    rows = core.recurrence_report(store)["armed"]

    # ASSERT (2) — exactly one recurrence is reported...
    assert len(rows) == 1
    # ASSERT (3) — ...and it names the gate that would have prevented it, which is the
    # actionable part: the fix is arming that gate here, not inventing something new.
    assert rows[0]["gates"] == ["classpath gate"]


def test_seed_file_loads(store, tmp_path, monkeypatch):
    """A real bundled seed file loads and produces a working briefing.

    Seed files are how a brand-new repo starts with knowledge instead of an empty store.
    This test uses a genuine shipped file rather than a fixture, because a hand-written
    fixture would only prove the loader handles the shape the author imagined.
    """
    seed = Path(__file__).resolve().parents[1] / "seed" / "geospatial-defects.json"
    if not seed.exists():
        pytest.skip("seed file not present")
    # ARRANGE — replay the seed file's nodes and edges into the in-memory store.
    # We drive `core` directly rather than the Client, because the Client would go
    # looking for a config file and a real database on disk; here we only care that
    # the seed FORMAT loads and produces a usable briefing.
    data = json.loads(seed.read_text())
    keymap = {}
    for node in data["nodes"]:
        node = {k: v for k, v in node.items() if not k.startswith("_")}
        key = node.pop("key", None)
        nid = core.record(store, **node)
        if key:
            keymap[key] = nid
    for e in data["edges"]:
        core.link(store, keymap.get(e["src"], e["src"]), e["rel"], keymap.get(e["dst"], e["dst"]))
    # ACT — a brand-new repo, which has learned nothing itself, asks about the task
    # the seeded lesson covers
    res = core.check(store, repo="brand-new-repo", task="scaffold an rslearn OlmoEarth model config class_path")

    # ASSERT (1) — the seeded gate arms for it. This is the cross-repo promise in one
    # line: knowledge paid for elsewhere protects a repo on its first day.
    assert res["armed_gates"], "seeded gate should arm for a new repo"
    # ASSERT (2) — and it survives rendering, so the agent actually sees it
    md = core.render_check_for_agent(res)
    assert "class_path" in md.lower()


def test_service_check(tmp_path, monkeypatch):
    """The shared HTTP service behaves like the local store, including its errors.

    `importorskip` means this test is skipped rather than failed when the optional
    service extras are not installed — the core package has no required dependencies,
    so its test suite must stay runnable without them.
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl.service import create_app

    # ARRANGE — a store with one gate/defect pair, served over HTTP. This is the shape
    # several repos share: they all talk to one service instead of holding their own copy.
    s = Store("sqlite:///:memory:")
    d = core.record(s, type="Defect", title="temporal decoder axes", scope="org", verified=True)
    g = core.record(s, type="Gate", title="laptop dry-run decoder shapes", scope="org", verified=True)
    core.link(s, g, "CATCHES", d)
    app = create_app(store=s)
    client = TestClient(app)   # drives the app in-process; no real network involved

    # ASSERT (1) — the service is up and reports its own health honestly
    assert client.get("/health").json()["ok"] is True

    # ACT / ASSERT (2) — a check over HTTP returns the same briefing shape as local mode.
    # Remote and local must not diverge, or a repo's behaviour would change when it
    # connects to the shared store.
    r = client.post("/check", json={"repo": "x", "task": "temporal segmentation decoder axes",
                                    "decision": "floor"})   # the floor keeps the gate linked to the defect
    assert r.status_code == 200 and r.json()["armed_gates"]
    # ASSERT (3) — the service logs each briefing it answers and reports exposure (#129):
    # over a shared store it is the only party that sees every client's briefings.
    exposure = client.get("/metric/exposure", params={"repo": "x"}).json()["report"]
    assert exposure["briefings"] == 1 and g in {x["id"] for x in exposure["most_shown"]}
    # validation errors are the caller's: 400 WITH the message, never a 500 (E2E finding —
    # an agent inventing tags got an opaque 500 and reported the service as down)
    bad = client.post("/record", json={"type": "Rule", "title": "t", "scope": "org", "tags": "ci,pinning"})
    assert bad.status_code == 400 and "vocabulary" in bad.json()["detail"]
    # /verify carries the commit a check passed at (#102) and refuses anything that is not a
    # commit name, because drift later hands it to git on every client that reads it
    ok = client.post("/verify", json={"id": d, "evidence": "`true` exit 0 @ 2026-10-03T18:42Z",
                                      "commit": "a1b2c3d4e5f6"})
    assert ok.status_code == 200 and ok.json()["verified_commit"] == "a1b2c3d4e5f6"
    hostile = client.post("/verify", json={"id": d, "evidence": "x", "commit": "--output=/tmp/x"})
    assert hostile.status_code == 400 and "git object name" in hostile.json()["detail"]


def test_service_token_gates_reads_as_well_as_writes(monkeypatch):
    """When OKL_TOKEN is set, every endpoint but /health requires it.

    Writes were gated from the start and reads were not, which is the natural-looking
    split and the wrong one: a deployed service handed anyone who found the URL a
    `GET /nodes` dump of the org's whole encoded body — its known defects, its retired
    identifiers, its architecture decisions. That is a map of where the org is weak.
    Found by deploying the service and curling it without a credential.
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl.service import create_app

    # ARRANGE — a token-protected service holding one record worth not leaking
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    s = Store("sqlite:///:memory:")
    core.record(s, type="Defect", title="auth bypass in the admin path", scope="org")
    client = TestClient(create_app(store=s))
    auth = {"Authorization": "Bearer s3cret"}

    # ASSERT (1) — /health stays open on purpose. Schedulers and load balancers probe it
    # holding no credential, and a deploy that cannot be health-checked never goes live.
    # It returns a count and a backend name, never record content.
    health = client.get("/health")
    assert health.status_code == 200
    assert "auth bypass" not in health.text

    # ASSERT (2) — every content endpoint refuses an anonymous caller. /nodes is the one
    # that mattered most: it dumps everything in a single unauthenticated GET.
    assert client.get("/nodes").status_code == 401
    assert client.get("/metric/recurrence").status_code == 401
    assert client.get("/metric/exposure", params={"repo": "x"}).status_code == 401
    assert client.post("/check", json={"repo": "x", "task": "auth"}).status_code == 401
    assert client.post("/search", json={"query": "auth"}).status_code == 401
    assert client.post("/record", json={"type": "Rule", "title": "x", "scope": "org"}).status_code == 401

    # ASSERT (3) — and the token opens all of them, so the gate is a credential check
    # rather than an outage
    assert client.get("/nodes", headers=auth).status_code == 200
    assert client.post("/check", json={"repo": "x", "task": "auth"}, headers=auth).status_code == 200
    assert client.post("/record", json={"type": "Rule", "title": "x", "scope": "org"},
                       headers=auth).status_code == 200


def test_saving_config_keeps_the_service_token_out_of_git(tmp_path, monkeypatch):
    """`.okl/` ignores itself, so `okl connect --token` cannot commit a shared secret.

    The code carried a comment saying ".okl/ is gitignored" and wrote nothing to make it
    so. `okl connect --token` puts the service bearer credential in cleartext in
    `.okl/config.json`, so the next `git add .` committed it — and a token in git history
    outlives any later fix. Found by running the documented connect flow in a real repo
    and asking git what it would stage.
    """
    from okl.client import save_config

    # ARRANGE / ACT — the documented flow: connect with a token
    monkeypatch.chdir(tmp_path)
    save_config({"repo": "r", "service_url": "https://okl.internal", "token": "s3cret"})

    # ASSERT (1) — the directory carries its own ignore file, so no edit to the repo's
    # root .gitignore is needed and a repo that has none is still covered
    ignore = tmp_path / ".okl" / ".gitignore"
    assert ignore.exists()
    assert ignore.read_text().splitlines()[-1] == "*"

    # ASSERT (2) — the secret really is on disk; the ignore file is the only thing
    # standing between it and a commit, which is why assertion (1) is not cosmetic
    assert "s3cret" in (tmp_path / ".okl" / "config.json").read_text()

    # ASSERT (3) — writing config again does not clobber an ignore file someone edited
    ignore.write_text("# hand-edited\n*\n")
    save_config({"repo": "r2"})
    assert "hand-edited" in ignore.read_text()


def test_asgi_entrypoint_resolves_to_a_real_app_without_importing_the_database(monkeypatch):
    """`okl.service:app` is a working ASGI app, and importing the module stays cheap.

    These two requirements pull against each other, which is how the bug got in. `app`
    was a module-level `None` that only `run()` reassigned, so `uvicorn okl.service:app`
    — the command in this module's own docstring, and the default form every platform
    uses — started fine, bound the port, passed a port-liveness check, and returned 500
    to every request. Building the app at import instead would connect to the database
    whenever anything imported the module, including the CLI and this test suite.
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    import okl.service as svc

    # ARRANGE — a database URL that would fail loudly if anything connected to it, and a
    # token, without which this entry point refuses to build the app (#371)
    monkeypatch.setenv("OKL_DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    monkeypatch.setattr(svc, "_app", None)   # forget any app a previous test built

    # ASSERT (1) — importing does not build the app, so it does not touch storage
    assert svc._app is None

    # ACT — resolve the attribute the way an ASGI server does
    app = svc.app

    # ASSERT (2) — what comes back actually serves requests. `is not None` would have
    # passed against the old code the moment any earlier test called run().
    assert TestClient(app).get("/health").json()["ok"] is True

    # ASSERT (3) — a typo'd entrypoint still raises AttributeError rather than silently
    # resolving, so `uvicorn okl.service:aap` fails at startup instead of at request time
    with pytest.raises(AttributeError):
        getattr(svc, "nonexistent_attribute")  # noqa: B009 — the lookup IS the assertion


def test_token_also_takes_down_the_openapi_spec_and_docs_ui(monkeypatch):
    """Setting OKL_TOKEN removes /openapi.json, /docs and /redoc; without it they stay.

    These were missed when the data routes were closed, because they are the one part of
    the surface `_auth` cannot reach — FastAPI mounts them itself, so adding a dependency
    to every handler leaves them open. They do not leak records, but they publish the
    endpoint list, every schema and exactly which routes want a credential: the map you
    would draw before attacking the rest. Found by reading the store's own rule that
    OpenAPI specs are dev-only, then testing whether this service obeyed it.
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl.service import create_app

    s = Store("sqlite:///:memory:")

    # ASSERT (1) — with a token, the spec routes are gone entirely (404, not 401: the
    # route does not exist, so there is nothing to probe or brute-force)
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    closed = TestClient(create_app(store=s))
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert closed.get(path).status_code == 404, f"{path} still served with a token set"

    # ASSERT (2) — the data routes still work with the credential, so removing the spec
    # did not remove the API
    assert closed.post("/check", json={"repo": "x", "task": "t"},
                       headers={"Authorization": "Bearer s3cret"}).status_code == 200

    # ASSERT (3) — with no token this is someone's laptop, and the interactive docs are
    # useful there. Taking them away unconditionally would be a worse tool for no gain.
    monkeypatch.delenv("OKL_TOKEN", raising=False)
    open_app = TestClient(create_app(store=s))
    assert open_app.get("/openapi.json").status_code == 200
    assert open_app.get("/docs").status_code == 200


def test_cli_check_fails_closed_when_the_service_refuses_it(tmp_path, monkeypatch, capsys):
    """A 401 is a REFUSED check, not a clean one: exit 2, no reassuring output.

    Fail-closed was implemented for the unreachable case only. An authorization failure
    took a different code path — `ValueError`, not `OKLUnreachable` — and fell through
    to an unhandled traceback with exit 0, which a hook reads as "no rules apply".
    Silence is never safety, whatever the reason for the silence.
    """
    from okl.cli import main

    # ARRANGE — a repo pointed at a service that will reject it. Nothing listens on this
    # port; the rejection is simulated at the client boundary below.
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(
        json.dumps({"repo": "r", "service_url": "http://127.0.0.1:9"}))

    def refuse(self, task, repo=None, limit=None, paths=None):
        raise ValueError("OKL service rejected the request (401): missing or bad bearer token")
    monkeypatch.setattr("okl.client.Client.check", refuse)

    # ACT
    code = main(["check", "--task", "add a refund endpoint"])
    out = capsys.readouterr()

    # ASSERT (1) — non-zero, so a hook or CI step blocks instead of proceeding
    assert code == 2
    # ASSERT (2) — nothing on stdout that could be mistaken for a clean briefing
    assert out.out.strip() == ""
    # ASSERT (3) — and the message names the credential, since that is the actual fix
    assert "REFUSED" in out.err and "401" in out.err


# ---- new-feature tests: schema, router, drift, idempotent seed, coverage ----

def test_record_symptom_cause_fix_roundtrip(store):
    """Symptom, cause and fix are stored as separate fields, not prose.

    That separation is what lets a briefing say "when you see X, do Y" instead of
    printing a paragraph. A reader skims the symptom to decide whether the record
    applies to them at all, which prose cannot support.
    """
    # ARRANGE / ACT — record a defect with all three parts (cause lives in `body`)
    nid = core.record(store, type="Defect", title="price tamper", scope="org",
                      body="cause: trusts client price", symptom="DTO carries Price",
                      fix="compute server-side", verified=True)

    # ASSERT — the structure survives the round trip; symptom and fix stay addressable
    n = store.get_node(nid)
    assert n.symptom == "DTO carries Price"
    assert n.fix == "compute server-side"


def test_check_router_actions(store):
    """A matched record becomes an imperative instruction, not just context.

    The difference matters: given a wall of background, a model tends to acknowledge it
    and carry on. Given "FIX: do this specific thing", it acts. The router turns records
    into that ordered action list, and the renderer puts it FIRST in the briefing.
    """
    # ARRANGE — one defect carrying a fix, so the router has something imperative to emit
    core.record(store, type="Defect", title="price tamper", scope="org",
                body="trusts client price", symptom="DTO carries Price",
                fix="compute server-side", verified=True)

    # ACT — ask about a task the record covers
    res = check_floor(store, repo="r", task="add endpoint that sets a price")

    # ASSERT (1) — it was routed as an action to apply, not merely listed as background
    kinds = {a["kind"] for a in res["next_actions"]}
    assert "apply_fix" in kinds
    # ASSERT (2) — and the rendered briefing leads with that action list, carrying the
    # concrete fix text through to what the model actually reads
    md = core.render_check_for_agent(res)
    assert "Do this" in md
    assert "compute server-side" in md


def test_drift_refuses_a_stamp_with_no_observed_check(store, tmp_path):
    """A verified_at nothing backs is drift, not verification (#20).

    `okl record --verified` is refused outright, but `okl seed` and the Python API still
    stamp verified_at directly, so a record declaring `files` could clear the gate on a
    stamp it awarded itself. The snapshot path has refused that since #36; this is the
    live-store path catching up, and it is the claim the tool is sold on: a lesson counts
    once a check you wrote has passed.
    """
    import shutil
    import subprocess

    from okl import drift
    if shutil.which("git") is None:
        pytest.skip("git not available")
    rd = tmp_path / "repo"; rd.mkdir()
    def git(*a): return subprocess.run(["git", "-C", str(rd), *a], capture_output=True)
    if git("init").returncode != 0:
        pytest.skip("git init blocked in this environment")
    git("config", "user.email", "t@t.co"); git("config", "user.name", "t")
    (rd / "orders.py").write_text("x=1\n")
    if git("add", "-A").returncode != 0 or git("commit", "-m", "init").returncode != 0:
        pytest.skip("git commit blocked in this environment")

    # ARRANGE — stamped verified without ever running anything, which is what seeding does.
    nid = core.record(store, type="Rule", title="orders rule", scope="org",
                      files="orders.py", verified=True)

    # ASSERT — the source has NOT changed since the stamp, so the only thing wrong with
    # this record is that nothing earned the stamp. Before #20 this returned [].
    hits = drift.detect_drift(store.all_nodes(), "r", str(rd))
    assert [h.node_id for h in hits] == [nid]
    assert hits[0].evidence is False
    assert "no `okl verify` evidence stamp" in hits[0].reason
    # and the report must not call it verified
    text = drift.render_drift(hits)
    assert "unverified" in text and "verified 2" not in text
    # and the briefing marks it the same way: the briefing and the gate must never
    # disagree about the same lesson (the briefing path once trusted verified_at alone).
    from dataclasses import asdict
    briefing = {"rules": [asdict(store.get_node(nid))]}
    assert drift.annotate_briefing(briefing, "r", str(rd)) == 1
    assert briefing["rules"][0]["drift"]["reason"] == "verified with no observed check"

    # ACT — an observed check clears it, and nothing else had to change.
    core.verify(store, nid, _evidence_now())
    assert drift.detect_drift(store.all_nodes(), "r", str(rd)) == []
    assert drift.annotate_briefing({"rules": [asdict(store.get_node(nid))]}, "r", str(rd)) == 0


def _evidence_now(run: str = "pytest -q") -> str:
    """An evidence string shaped exactly as `okl verify` writes one.

    drift.stamp_problem reads the trailing `@ <minute>` back and requires verified_at to
    land in that minute, so a test that hand-rolls the string has to use the real clock.
    """
    import datetime as _d
    return f"`{run}` exit 0, matched 'passed' @ " + _d.datetime.now(_d.UTC).strftime("%Y-%m-%dT%H:%MZ")


def test_drift_fires_when_source_changes(store, tmp_path):
    """Drift fires when the code a rule governs changes after the rule was verified.

    This is the difference between a rule that merely got old and one whose subject moved
    underneath it. The first is handled by a TTL clock; this is event-driven, and it is
    the stronger signal because it means someone must actually go and look.

    The test builds a throwaway git repo because drift asks git — not the filesystem —
    when the governed files last changed.
    """
    import shutil
    import subprocess
    import time

    from okl import drift
    if shutil.which("git") is None:
        pytest.skip("git not available")
    rd = tmp_path / "repo"; rd.mkdir()
    def git(*a): return subprocess.run(["git","-C",str(rd),*a], capture_output=True)
    if git("init").returncode != 0:
        pytest.skip("git init blocked in this environment (e.g. sandbox git protection)")
    git("config","user.email","t@t.co"); git("config","user.name","t")
    src = rd / "orders.py"; src.write_text("x=1\n")
    if git("add","-A").returncode != 0 or git("commit","-m","init").returncode != 0:
        pytest.skip("git commit blocked in this environment")
    # ARRANGE — a rule that declares the file it governs, verified right now. `files`
    # is what enrols a record in drift detection; a record without it is watched by nothing.
    # The stamp has to carry real evidence: since #20 a verified_at with no observed check
    # behind it is itself drift, so recording with verified=True would fire on that instead
    # and this test would pass for the wrong reason.
    nid = core.record(store, type="Rule", title="orders rule", scope="org",
                      files="orders.py")
    core.verify(store, nid, _evidence_now())

    # ASSERT (1) — nothing has changed since verification, so there is no drift
    assert drift.detect_drift(store.all_nodes(), "r", str(rd)) == []

    # ACT — the governed file changes. The sleep is not decorative: git commit timestamps
    # have one-second resolution, so without it the new commit could share a timestamp
    # with the verification and the comparison would be ambiguous.
    time.sleep(1)
    src.write_text("x=2\n"); git("add","-A"); git("commit","-m","change")
    hits = drift.detect_drift(store.all_nodes(), "r", str(rd))

    # ASSERT (2) — drift fires, naming the record whose ground truth moved underneath it.
    # This is the difference between a rule that expired on a clock and one whose subject
    # actually changed: only the second means someone must go look.
    assert len(hits) == 1
    assert hits[0].node_id == nid


def test_seed_is_idempotent(store, tmp_path):
    """Loading the same seed file twice must not duplicate its records.

    Seeding is something people re-run — after editing a file, or in CI. If each run
    appended, the store would fill with near-identical records and every briefing would
    repeat itself. Stable ids derived from the file name plus each node's `key` make a
    second run overwrite the same rows instead.
    """
    # ARRANGE — a seed file with two records and one edge between them
    seed = tmp_path / "x-defects.json"
    seed.write_text(json.dumps({"nodes":[
        {"key":"a","type":"Defect","title":"A","scope":"org"},
        {"key":"b","type":"Gate","title":"B","scope":"org"}],
        "edges":[{"src":"B","rel":"CATCHES","dst":"a"}]}))
    from okl.seed import seed_from_file
    class _C:  # minimal client shim over the in-memory store
        repo="r"
        def record(self, **k): return core.record(store, **k)
        def link(self, s,r,d): return core.link(store, s, r, d)
    c=_C()
    seed_from_file(c, str(seed)); n1=len(store.all_nodes())
    seed_from_file(c, str(seed)); n2=len(store.all_nodes())
    assert n1 == n2 == 2, f"re-seed duplicated: {n1} -> {n2}"


def test_seed_refresh_updates_only_the_records_the_store_holds(store, tmp_path):
    """A store that took two records of a three-record pack (a starter subset) refreshes those
    two from the pack's newer text without importing the third, keeps what the pack does not
    mention, and writes an edge only when both ends were refreshed."""
    pack = tmp_path / "p.json"
    def write(title_a):
        pack.write_text(json.dumps({"nodes": [
            {"key": "a", "type": "Defect", "title": title_a, "scope": "org", "repo": "r"},
            {"key": "b", "type": "Gate", "title": "B", "scope": "org", "repo": "r"},
            {"key": "c", "type": "Rule", "title": "C, never imported here", "scope": "org", "repo": "r"}],
            "edges": [{"src": "b", "rel": "CATCHES", "dst": "a"}, {"src": "c", "rel": "CATCHES", "dst": "a"}]}))
    from okl.seed import seed_from_file
    class _C:
        repo = "r"
        def record(self, **k): return core.record(store, **k)
        def link(self, s, r, d): return core.link(store, s, r, d)
    write("A, first wording")
    # ARRANGE — the starter subset: a and b, by reference, as okl init does.
    for key, typ, title in (("a", "Defect", "A, first wording"), ("b", "Gate", "B")):
        core.record(store, id=f"seed:p:{key}", type=typ, title=title, scope="org", repo="r")
    core.record(store, id="local", type="Rule", title="recorded here", scope="org", repo="r")
    # ACT — the pack gains new wording (and, in life, a symptom and aliases); refresh.
    write("A, second wording")
    n = seed_from_file(_C(), str(pack), only={m.id for m in store.all_nodes()})
    # ASSERT
    assert n == 2
    ids = {m.id for m in store.all_nodes()}
    assert ids == {"seed:p:a", "seed:p:b", "local"}, ids          # c was not imported
    assert store.get_node("seed:p:a").title == "A, second wording"
    assert [(e.src, e.rel) for e, _m in store.neighbors("seed:p:a")] == [("seed:p:b", "CATCHES")]   # c->a not written


def test_seed_refresh_cli_finds_bundled_packs_from_the_store_and_names_foreign_ones(tmp_path, monkeypatch, capsys):
    """`okl seed --refresh` with no path refreshes from the bundled packs the store's own seed
    ids name, reports a pack it cannot find, and refuses an empty store."""
    from okl.cli import main
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text('{"repo": "r", "database_url": "sqlite:///okl.db", "interests": ["python"]}')
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False); monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    assert main(["seed", "--refresh"]) == 2
    assert "no records to refresh" in capsys.readouterr().err
    # Two records by reference from the bundled Python canon, with stale text, plus one from a pack that is not bundled.
    from okl.client import Client
    c = Client()
    c.record(id="seed:python-canon:py_pyproject_versions", type="Rule", title="stale title", scope="org", repo=None)
    c.record(id="seed:python-canon:py_strict_pytest", type="Rule", title="stale too", scope="org", repo=None)
    c.record(id="seed:my-site:x", type="Rule", title="from a repo's own pack", scope="org", repo=None)
    assert main(["seed", "--refresh"]) == 0
    out = capsys.readouterr()
    assert "refreshed 2 of" in out.out and "python-canon.json" in out.out
    assert "my-site" in out.err and "not bundled" in out.err
    titles = {n.id: n.title for n in c.all_nodes()}
    assert titles["seed:python-canon:py_pyproject_versions"] != "stale title"
    assert titles["seed:my-site:x"] == "from a repo's own pack"
    assert len(titles) == 3      # the rest of the Python canon stayed out


def test_seed_refresh_does_not_read_a_bundled_pack_over_a_same_named_local_file(tmp_path, monkeypatch, capsys):
    """A repo's own seed/python-canon.json makes ids a bundled pack also makes; the no-path
    refresh must not pick the bundled text over the repo's (review on #276). It skips that
    pack, says how to name the source, and refreshes from the file when it is named."""
    from okl.cli import main
    from okl.client import Client
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir(); (tmp_path / "seed").mkdir()
    (tmp_path / ".okl" / "config.json").write_text('{"repo": "r", "database_url": "sqlite:///okl.db", "interests": ["python"]}')
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False); monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    (tmp_path / "seed" / "python-canon.json").write_text(json.dumps({"nodes": [
        {"key": "py_pyproject_versions", "type": "Rule", "scope": "org", "repo": "r", "title": "OUR wording"}]}))
    Client().record(id="seed:python-canon:py_pyproject_versions", type="Rule", title="stale", scope="org", repo=None)
    assert main(["seed", "--refresh"]) == 2
    err = capsys.readouterr().err
    assert "shares the bundled pack's name" in err and "seed/python-canon.json" in err
    assert Client().get("seed:python-canon:py_pyproject_versions")["title"] == "stale"
    assert main(["seed", "--refresh", "seed/python-canon.json"]) == 0
    assert Client().get("seed:python-canon:py_pyproject_versions")["title"] == "OUR wording"


def test_seed_refresh_in_the_checkout_reads_its_own_seed_dir_as_bundled(tmp_path, monkeypatch, capsys):
    """In okl's own checkout the bundled packs ARE ./seed; the no-path refresh must read them,
    not call them a local collision and refuse (review on #276)."""
    from okl.cli import main, packs
    from okl.client import Client
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir(); (tmp_path / "seed").mkdir()
    (tmp_path / ".okl" / "config.json").write_text('{"repo": "r", "database_url": "sqlite:///okl.db", "interests": ["python"]}')
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False); monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    (tmp_path / "seed" / "mine.json").write_text(json.dumps({"nodes": [
        {"key": "k", "type": "Rule", "scope": "org", "repo": "r", "title": "pack wording"}]}))
    monkeypatch.setattr(packs, "_bundled_seed_dir", lambda: tmp_path / "seed")
    Client().record(id="seed:mine:k", type="Rule", title="stale", scope="org", repo=None)
    assert main(["seed", "--refresh"]) == 0
    out = capsys.readouterr()
    assert "refreshed 1 of 1" in out.out and "shares the bundled pack" not in out.err
    assert Client().get("seed:mine:k")["title"] == "pack wording"


def test_reseeding_keeps_what_the_pack_leaves_out_and_the_stored_check(store, tmp_path):
    """#214: a re-seed rewrote every field and blanked the ones the pack leaves out, so files
    added with okl update went, with their proof, and drift checked nothing; and after a
    re-seed that changed the files, the next one dropped the stored check. A pack's silence is
    not a deletion, and the check stays while the files do. The pack still owns its text."""
    from okl.seed import seed_from_file
    class _C:  # minimal client shim over the in-memory store
        repo = "r"
        def record(self, **k): return core.record(store, **k)
        def link(self, s, r, d): return core.link(store, s, r, d)
    pack = tmp_path / "team.json"
    def write_pack(title, files=None, verified=False):
        node = {"key": "k", "type": "Rule", "scope": "org", "repo": "r", "title": title}
        node.update({"files": files} if files else {})
        node.update({"verified": True} if verified else {})
        pack.write_text(json.dumps({"nodes": [node]}))
    nid = "seed:team:k"

    # Files and triggers added here, on a lesson whose pack has neither, and a check stored.
    write_pack("Pin the linter"); seed_from_file(_C(), str(pack))
    core.update(store, nid, files="ci.yml", triggers=["the lint step fails after a release"])
    core.verify(store, nid, "`grep -q ruff== ci.yml` exit 0 on commit abc123def456 @ 2026-10-29T03:00Z",
                commit="abc123def456" * 3 + "abcd")
    write_pack("Pin every linter CI runs"); seed_from_file(_C(), str(pack))
    n = store.get_node(nid)
    assert n.title == "Pin every linter CI runs"
    assert (n.files, n.triggers) == ("ci.yml", "the lint step fails after a release")
    assert n.verified_at is not None
    assert n.verified_by.startswith("`grep -q ruff== ci.yml`")

    # The pack's own files change: the stamp goes, the check stays; the next re-seed keeps it.
    write_pack("Pin every linter CI runs", files="ci/lint.yml"); seed_from_file(_C(), str(pack))
    assert store.get_node(nid).verified_at is None
    seed_from_file(_C(), str(pack))
    assert store.get_node(nid).verified_by.startswith("`grep -q ruff== ci.yml`")

    # A pack that says "verified" does not stamp a lesson no check has passed since.
    write_pack("Pin every linter CI runs", files="ci/lint.yml", verified=True); seed_from_file(_C(), str(pack))
    assert store.get_node(nid).verified_at is None


def test_a_pack_clears_what_it_sets_empty_and_keeps_what_it_leaves_out(store, tmp_path):
    """#214, review on #310: keeping every empty field meant a pack could not stop governing
    a file ("files": "") or drop triggers ([]), and the old stamp stayed with the restored
    files. Left out keeps the store's value, a status included; set empty clears."""
    from okl.seed import seed_from_file
    class _C:  # minimal client shim over the in-memory store
        repo = "r"
        def record(self, **k): return core.record(store, **k)
        def link(self, s, r, d): return core.link(store, s, r, d)
    pack = tmp_path / "team.json"
    nid = "seed:team:k"
    def seed(**fields):
        pack.write_text(json.dumps({"nodes": [{"key": "k", "type": "Rule", "scope": "org", "repo": "r",
                                               "title": "Pin the linter", **fields}]}))
        seed_from_file(_C(), str(pack))
    seed(files="ci.yml", triggers=["the lint step fails after a release"])
    core.verify(store, nid, "`true` exit 0 on commit abc123def456 @ 2026-10-29T03:00Z", commit="abc123def456" * 3 + "abcd")
    core.update(store, nid, status="narrowed")

    seed(files="ci.yml", triggers=["the lint step fails after a release"])   # status left out
    assert store.get_node(nid).status == "narrowed"
    seed(files="", triggers=[])                                                # set empty: cleared
    n = store.get_node(nid)
    assert not n.files and not n.triggers and n.verified_at is None


def test_reseeding_keeps_verification_unless_the_governed_files_change(store, tmp_path):
    """#110: okl seed went through record(), which replaced the row, so every re-seed
    re-stamped each lesson as verified now and wiped its evidence and commit. A repo that
    keeps its lessons in a seed file and re-seeds after an edit (emeraldleaf-dev does) could
    therefore never drift. Re-seeding now updates a lesson's content and keeps its
    verification while the governed files are the same; a change to those files clears it."""
    import subprocess

    from okl import drift
    from okl.seed import seed_from_file
    class _C:  # minimal client shim over the in-memory store
        repo = "r"
        def record(self, **k): return core.record(store, **k)
        def link(self, s, r, d): return core.link(store, s, r, d)
    repo = tmp_path / "repo"; repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    def commit(text):
        (repo / "a.css").write_text(text)
        subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "c"], check=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    pack = tmp_path / "site.json"
    def write_pack(files, title="Grid minimums fit their container"):
        pack.write_text(json.dumps({"nodes": [{"key": "grid", "type": "Rule", "scope": "org", "repo": "r",
                                               "verified": True, "title": title, "files": files}]}))
    nid = "seed:site:grid"

    # ARRANGE — seed the lesson, then prove it with a check at the current commit.
    head = commit("a { min-width: min(22rem, 100%); }\n")
    write_pack("a.css"); seed_from_file(_C(), str(pack))
    core.verify(store, nid, f"`check` exit 0 on commit {head[:12]} @ 2026-10-03T21:00Z", commit=head)
    checked = store.get_node(nid)

    # ASSERT (1) — re-seeding new wording keeps the stamp, its evidence and its commit.
    write_pack("a.css", title="Grid minimums never exceed their container"); seed_from_file(_C(), str(pack))
    n = store.get_node(nid)
    assert n.title == "Grid minimums never exceed their container"
    assert (n.verified_at, n.verified_by, n.verified_commit) == (checked.verified_at, checked.verified_by, head)

    # ASSERT (2) — the website's flow: the governed file changes, then the pack is re-seeded.
    # Re-stamping here used to clear the drift; it must still be reported.
    commit("a { min-width: 22rem; }\n")
    seed_from_file(_C(), str(pack))
    assert [h.node_id for h in drift.scan_drift(store.all_nodes(), "r", str(repo))[0]] == [nid]

    # ASSERT (3) — the same globs written in another order or spacing are the same files.
    write_pack(" a.css ,"); seed_from_file(_C(), str(pack))
    assert store.get_node(nid).verified_commit == head

    # ASSERT (4) — pointing the lesson at other files clears its stamp: it proved nothing
    # about them, so drift asks for a check of the new paths. The stored check stays, so
    # okl reverify can re-run it there (review of okl R1).
    write_pack("b.css"); seed_from_file(_C(), str(pack))
    n = store.get_node(nid)
    assert (n.verified_at, n.verified_commit) == (None, None)
    assert n.verified_by == checked.verified_by

    # ASSERT (5) — a plain re-record of an existing id is refused (okl review R1), and a
    # deliberate overwrite (--replace) keeps none of the old proof.
    core.verify(store, nid, "`check` exit 0 @ 2026-10-03T21:05Z")
    with pytest.raises(core.LessonExistsError):
        core.record(store, id=nid, type="Rule", title="t", scope="org", files="b.css")
    core.record(store, id=nid, type="Rule", title="t", scope="org", files="b.css", replace=True)
    assert store.get_node(nid).verified_at is None


# ---- subject tags: controlled vocabulary + interest filtering ----

def test_tags_roundtrip_and_vocabulary_enforced(store):
    """Subject tags come from a closed vocabulary, checked at write time.

    Tags decide which records a repo sees, so a typo ("securty") would quietly file a
    record where nobody looks. Rejecting unknown tags at the door is what keeps the
    filter trustworthy — the alternative is free-text tags that drift into noise.
    """
    nid = core.record(store, type="Defect", title="judge crash", scope="org",
                      tags="eval-integrity,data-quality")
    assert store.get_node(nid).tags == "eval-integrity,data-quality"
    with pytest.raises(ValueError):
        core.record(store, type="Defect", title="x", scope="org", tags="not-a-real-tag")


def test_check_filters_org_nodes_by_declared_interests(store):
    """Interests filter org-wide records by subject, with two deliberate escape hatches.

    Scope answers "who may see this"; tags answer "what is this about". A Python service
    should not be briefed on React rules however well the words match. But the filter must
    never hide a repo's OWN records, and must never hide an untagged one — missing
    metadata is not a reason to withhold a warning. Both exemptions are asserted below.
    """
    # ARRANGE — four records covering every combination the filter must handle
    core.record(store, type="Defect", title="judge crash on eval run", scope="org",
                tags="eval-integrity", fix="lead with failure count")
    core.record(store, type="Defect", title="localStorage tokens on eval page", scope="org",
                tags="react,security")
    core.record(store, type="Rule", title="eval budget parity", scope="org")  # untagged
    core.record(store, type="Defect", title="local eval quirk", scope="repo:r",
                tags="react")  # own repo, off-interest tag
    # ACT — a repo that declares two interests asks a question touching all four
    res = check_floor(store, repo="r", task="eval judge localStorage budget quirk",
                     interests=["eval-integrity", "python-rag"])
    titles = {d["title"] for d in res["relevant_defects"]} | {r["title"] for r in res["rules"]}
    assert "judge crash on eval run" in titles, "matching-tag org node must pass"
    assert "eval budget parity" in titles, "untagged org node must pass"
    assert "local eval quirk" in titles, "own repo-scoped node must pass regardless of tags"
    assert "localStorage tokens on eval page" not in titles, "off-interest org node must be dropped"
    # ACT / ASSERT — with no interests declared, nothing is filtered: a repo that has
    # not opted in gets everything rather than silently getting less.
    res2 = check_floor(store, repo="r", task="eval judge localStorage budget quirk")
    titles2 = {d["title"] for d in res2["relevant_defects"]}
    assert "localStorage tokens on eval page" in titles2


def test_init_wires_everything_mechanically(tmp_path, monkeypatch, capsys):
    """`okl init` must DO the wiring, not print instructions: hooks installed AND
    registered in settings.json (idempotently, preserving existing settings), and drift
    gated by default without GitHub: no workflow unless asked, the pre-push hook instead."""
    import argparse
    import importlib.util

    from okl.cli.install import cmd_init
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".git").mkdir()  # cmd_init only checks for the directory's existence
    # pre-existing settings must survive the merge
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(
        {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash",
         "hooks": [{"type": "command", "command": "mine.sh"}]}]}}))
    args = argparse.Namespace(repo="wired", service=None, interests="security")
    assert cmd_init(args) == 0
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert settings["model"] == "opus", "unrelated settings must be preserved"
    pre = settings["hooks"]["PreToolUse"]
    assert any(h["command"] == "mine.sh" for e in pre for h in e["hooks"]), "existing hooks preserved"
    assert not any("okl" in h["command"] for e in pre for h in e["hooks"]), \
        "the briefing must NOT be a PreToolUse hook — its stdout never reaches the model"
    ups = settings["hooks"]["UserPromptSubmit"]
    assert any("userpromptsubmit-okl-check.sh" in h["command"] for e in ups for h in e["hooks"])
    assert any("stop-okl-encode.sh" in h["command"] for e in settings["hooks"]["Stop"] for h in e["hooks"])
    assert (tmp_path / ".claude" / "hooks" / "userpromptsubmit-okl-check.sh").exists()
    assert not (tmp_path / ".github").exists(), "the GitHub workflow is opt-in (--ci)"
    cfg = json.loads((tmp_path / ".okl" / "config.json").read_text())
    assert cfg["ci"] is False and cfg["git_hook"] is True, cfg
    if importlib.util.find_spec("mcp"):
        assert "okl" in json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]
    # idempotent: second run adds nothing
    assert cmd_init(args) == 0
    settings2 = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert settings2 == settings, "re-running init must not duplicate hook registrations"


def test_init_warns_without_git(tmp_path, monkeypatch, capsys):
    """Without git, the drift gate cannot work, and init must say so out loud.

    Drift compares governed files against commit history; with no history there is
    nothing to compare. Installing a CI workflow that silently checks nothing would be
    worse than installing none, so init warns and skips it.
    """
    import argparse

    from okl.cli.install import cmd_init
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(repo="nogit", service=None, interests=None)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "not a git repository" in out and "DISABLED" in out
    assert not (tmp_path / ".github").exists()


def test_verify_stamps_only_from_evidence(store):
    """A verification stamp requires evidence. No run, no stamp.

    A "verified" flag anyone can set is a step grading its own homework. Requiring an
    evidence string means every stamp records WHICH check was run, so a weak check is at
    least a visible artifact rather than an invisible belief.
    """
    nid = core.record(store, type="Rule", title="outputs must exist", scope="org")
    assert store.get_node(nid).verified_at is None
    with pytest.raises(ValueError):
        core.verify(store, nid, "   ")          # no evidence, no stamp
    with pytest.raises(ValueError):
        core.verify(store, "n_missing", "x")    # unknown node
    out = core.verify(store, nid, "`pytest -q` exit 0 @ 2026-08-09")
    n = store.get_node(nid)
    assert n.verified_at is not None and "pytest -q" in n.verified_by
    assert out["verified_by"] == n.verified_by


def test_cmd_verify_runs_the_check_first(tmp_path, monkeypatch, capsys):
    """The CLI half: exit != 0 -> no stamp; exit 0 without the expected signal -> no stamp
    (a step's own success report isn't enough); observed pass -> stamped with evidence."""
    import argparse

    from okl.cli.verification import cmd_verify
    from okl.client import Client
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "t"}))
    nid = Client().record(type="Gate", title="g", scope="org")
    def ns(run, expect=None):
        return argparse.Namespace(node_id=nid, run=run, expect=expect, timeout=60)
    assert cmd_verify(ns("false")) == 1                       # failing check
    assert cmd_verify(ns("echo done", expect="238 files")) == 1   # exit 0 but no success signal
    fresh = Client()  # re-read the store after the CLI's writes
    assert fresh.all_nodes()[0].verified_at is None, "no stamp without an observed pass"
    assert cmd_verify(ns("echo wrote 3 files", expect="3 files")) == 0
    n = Client().all_nodes()[0]
    assert n.verified_at is not None and "echo wrote 3 files" in n.verified_by


def test_postgres_search_is_ranked_fulltext():
    """The Postgres backend must mirror the FTS5 path: OR-permissive websearch query,
    ts_rank ordering, ILIKE only for blank queries. (SQL shape asserted via a fake
    connection — live-Postgres coverage still needs a real server/Testcontainers.)"""
    from okl.store import _NODE_COLS, _pg_ts_query, _PostgresBackend
    assert _pg_ts_query("add an LLM judge!") == "add OR an OR LLM OR judge"
    assert _pg_ts_query("   ") == ""
    captured = {}
    class _Cur:
        description = [type("D", (), {"name": n}) for n in _NODE_COLS]
        def execute(self, sql, params): captured["sql"], captured["params"] = sql, params
        def fetchall(self): return []
        def __enter__(self): return self
        def __exit__(self, *a): return False
    class _Conn:
        def cursor(self): return _Cur()
    b = _PostgresBackend.__new__(_PostgresBackend)  # bypass __init__ (no psycopg/server here)
    b.conn = _Conn()
    b.search("llm judge eval", None, ["Defect"], 5)
    assert "websearch_to_tsquery" in captured["sql"] and "ts_rank" in captured["sql"]
    assert "ORDER BY" in captured["sql"] and "ILIKE" not in captured["sql"]
    b.search("   ", None, None, 5)
    assert "ILIKE" in captured["sql"] and "ts_rank" not in captured["sql"]


def test_seed_node_without_repo_stays_unattributed(store, tmp_path, capsys):
    """A seeded record with no stated origin must not inherit the seeding repo's name.

    Seed files carry knowledge from OTHER projects. Defaulting a missing `repo` to
    whoever ran the import would rewrite history — the record would claim to come from
    a repo that never learned it, corrupting provenance and any per-repo metric built
    on it. Unknown origin must stay unknown, loudly.
    """
    seed = tmp_path / "y-defects.json"
    seed.write_text(json.dumps({"nodes": [
        {"key": "a", "type": "Gate", "title": "A", "scope": "org"}], "edges": []}))
    from okl.seed import seed_from_file
    class _C:  # mimics Client.record's repo default, the mislabeling path
        repo = "current-repo"
        def record(self, **k):
            k.setdefault("repo", self.repo)
            return core.record(store, **k)
        def link(self, s, r, d): return core.link(store, s, r, d)
    seed_from_file(_C(), str(seed))
    (n,) = store.all_nodes()
    assert n.repo is None, "seed node without repo must not inherit the seeding repo"
    assert "no 'repo'" in capsys.readouterr().err

def test_init_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    """--dry-run must list what init would touch and leave the filesystem alone.
    Anyone about to let a package install executable hooks and a CI workflow into
    their repo should be able to see the list first."""
    import argparse

    from okl.cli.install import cmd_init
    monkeypatch.chdir(tmp_path)
    # Not the developer's home: with okl's own plugin enabled there, init skips the hooks and the
    # list below changes on that machine only (CodeRabbit's sweep, 2026-11-02).
    monkeypatch.setenv("HOME", str(tmp_path)); monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".git").mkdir()
    before = sorted(p.name for p in tmp_path.iterdir())
    args = argparse.Namespace(repo="demo", service=None, interests=None, dry_run=True)
    assert cmd_init(args) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    for expected in ("hooks/userpromptsubmit-okl-check.sh", "settings.json", "skills/okl-review/SKILL.md",
                     "skills/okl-plan/SKILL.md", "no CI workflow", "pre-push", ".okl/config.json"):
        assert expected in out, f"dry run must disclose {expected}"
    assert sorted(p.name for p in tmp_path.iterdir()) == before, "dry run wrote something"
    assert not (tmp_path / ".okl").exists()
    assert not (tmp_path / ".github").exists()

def test_init_dry_run_names_the_interests_init_would_keep(tmp_path, monkeypatch, capsys):
    """A config that records interests keeps them: init detects only for one with none. The dry
    run said detected stacks would replace them (#340), and lists the MCP launcher init installs."""
    import argparse
    import json

    from okl.cli.install import cmd_init
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path)); monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".claude").mkdir(); (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "s"\n')
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "demo", "interests": ["python-rag", "eval-integrity"]}))
    args = argparse.Namespace(repo="demo", service=None, interests=None, dry_run=True)

    assert cmd_init(args) == 0

    out = capsys.readouterr().out
    assert "(interests kept: python-rag, eval-integrity; --interests replaces them)" in out, out
    assert "would be set from it" not in out
    assert ".claude/hooks/okl-mcp.sh" in out
    assert "copilot-instructions.md" not in out, "Copilot is opt-in: a plain dry run lists none of it"


def test_actions_format_fits_a_small_context_budget(store):
    """A subagent working in a few thousand tokens cannot afford the full briefing.
    The compact format must carry the imperative content at a fraction of the size,
    and --limit must actually cap it."""
    for i in range(12):
        core.record(store, type="Defect", title=f"defect {i} in the orders endpoint", scope="org",
                    body="cause: " + ("prose that would bloat a full briefing. " * 20),
                    symptom=f"symptom {i} appears in the orders endpoint",
                    fix=f"apply fix {i}")
    res = check_floor(store, repo="r", task="orders endpoint defect symptom")
    full = core.render_check_for_agent(res)
    compact = core.render_actions_only(res, limit=3)

    assert len(compact) < len(full) / 5, "compact must be far smaller than the full briefing"
    assert compact.count("\n- ") == 3, "limit must cap the number of actions"
    # the imperative content survives the compression
    assert "apply fix 0" in compact and "when:" in compact
    # and none of the prose bulk does
    assert "prose that would bloat" not in compact


def test_empty_store_is_never_reported_as_a_clean_check(store):
    """Zero matches has two causes that must not sound alike: the store holds rules and
    none apply here, or the store is empty and the check proved nothing. Conflating them
    reports silence as safety."""
    # empty store
    empty = core.check(store, repo="r", task="anything at all")
    assert empty["store_records"] == 0
    assert "EMPTY" in core.render_actions_only(empty)
    assert "proves nothing" in core.render_actions_only(empty)
    assert "EMPTY" in core.render_check_for_agent(empty)

    # populated store, genuinely unrelated task
    core.record(store, type="Rule", title="a rule about database migrations", scope="org",
                symptom="editing an applied migration", fix="add a new migration")
    none_apply = core.check(store, repo="r", task="zzz totally unrelated query zzz")
    assert none_apply["match_count"] == 0
    assert none_apply["store_records"] == 1
    out = core.render_actions_only(none_apply)
    assert "no encoded rule applies" in out and "EMPTY" not in out


def test_check_fails_closed_when_repo_is_not_configured(tmp_path, monkeypatch, capsys):
    """An unconfigured directory must not get a clean check. Reading there would create
    an empty database and then report 'no rules apply' against it, forever."""
    import argparse

    from okl.cli.lessons import cmd_check
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    # ...and the database URL. The CLI honours it now, so a developer or CI job that
    # exports it would point this test's subprocesses at their own store instead.
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    args = argparse.Namespace(task="add an endpoint", repo=None, format="agent", limit=None)
    assert cmd_check(args) == 2, "must fail closed, not report a clean check"
    assert "NOT CONFIGURED" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.db")), "must not create a store just to read from it"


def test_check_limit_threads_through_the_client(tmp_path, monkeypatch):
    """--limit has to reach core.check, not just trim the rendered output."""
    import argparse

    from okl.cli.lessons import cmd_check
    from okl.client import Client
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "t"}))
    c = Client()
    for i in range(10):
        c.record(type="Rule", title=f"rule {i} about widgets", scope="org",
                 symptom=f"widget {i}", fix=f"do {i}")
    wide = c.check("widgets", limit=10)
    narrow = c.check("widgets", limit=1)
    assert narrow["match_count"] <= wide["match_count"]
    args = argparse.Namespace(task="widgets", repo=None, format="actions", limit=2)
    assert cmd_check(args) == 0



def _postgres_url() -> str:
    """The real server's URL: skipped without one, and failed when OKL_TEST_POSTGRES_REQUIRED is
    set, as CI sets it beside its Postgres service, so a lost URL cannot pass as a skip there.
    CI used to grep pytest's output for this skip's reason instead, and a reworded reason would
    have turned the guard off (CI reviewer on #307)."""
    url = os.environ.get("OKL_TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("OKL_TEST_POSTGRES_REQUIRED"):
            pytest.fail("OKL_TEST_POSTGRES_REQUIRED is set, but OKL_TEST_POSTGRES_URL is not")
        pytest.skip("set OKL_TEST_POSTGRES_URL to run against a real Postgres")
    return url


def test_postgres_matches_sqlite_ranking_on_a_real_server():
    """Both backends must rank the SAME record first for the same query.

    The interface contract (an identical `search()` signature) is the easy half. The
    quality contract is the one that broke before: Postgres ran an unranked substring
    match while SQLite ran BM25, so promoting a repo to the shared service silently gave
    it worse retrieval than it had on a laptop. Asserting SQL shape against a fake
    connection cannot catch that — only a real server can.

    Skipped unless OKL_TEST_POSTGRES_URL is set; docs/DEPLOY.md has a throwaway cluster
    in four commands.

    The test builds its table inside a temporary schema and drops it afterwards, so it
    never touches a `node` table that was already there. The first version opened with
    `DELETE FROM node` against whatever the URL pointed at, which would have destroyed
    the whole store of anyone who set the variable to their real service to "just check
    parity" — a test whose worst case is worse than the bug it guards against.
    """
    # ARRANGE — one corpus, loaded identically into both backends. The fourth record
    # deliberately mentions BOTH topics, so a backend that merely MATCHES (rather than
    # ranks) can still return the wrong record first.
    records = [
        ("Defect", "rate limiter counts in process across replicas",
         "in-memory limiter grants a fresh allowance per instance"),
        ("Rule", "pin every tool that gates CI",
         "an unpinned linter retro-fails a branch that changed nothing"),
        ("Rule", "tokens never go in localStorage",
         "web storage is readable by any script on the page"),
        ("Defect", "the linter version was not pinned in the rate limiter repo",
         "mentions both topics, so matching alone is not enough to pass"),
        ("Rule", "ownership predicate belongs in the WHERE clause",
         "a non-owner row must never leave the database"),
    ]
    url = _postgres_url()
    schema = "okl_parity_test"
    # Create the scratch schema on a throwaway connection, then hand the Store a URL
    # whose search_path points at it. libpq passes `options` straight through, so the
    # Store's own CREATE TABLE lands in the scratch schema without the Store needing to
    # know anything about schemas — and any real `public.node` stays invisible to it.
    import psycopg
    with psycopg.connect(url, autocommit=True) as setup:
        setup.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        setup.execute(f"CREATE SCHEMA {schema}")
    sep = "&" if "?" in url else "?"
    pg = Store(f"{url}{sep}options=-csearch_path%3D{schema}")
    lite = Store("sqlite:///:memory:")
    try:
        for s_ in (pg, lite):
            for t, title, body in records:
                core.record(s_, type=t, title=title, scope="org", body=body)

        # ACT / ASSERT (1) — the same record leads on every query, on both backends
        for query in ["rate limiter replicas", "pin linter CI", "tokens localStorage",
                      "ownership WHERE clause"]:
            a, b = lite.search(query, limit=3), pg.search(query, limit=3)
            assert a and b, f"both backends must return something for {query!r}"
            assert a[0].title == b[0].title, (
                f"backends disagree on {query!r}: sqlite={a[0].title!r} postgres={b[0].title!r}")

        # ASSERT (2) — the GIN index exists. Without it the ranked query still returns
        # the right answer but degrades to a sequential scan as the store grows, which is
        # the kind of regression nobody notices until the store is large.
        with pg._impl.conn.cursor() as c:
            c.execute("select indexname from pg_indexes where tablename='node' "
                      f"and schemaname='{schema}'")
            assert "node_tsv_idx" in {r[0] for r in c.fetchall()}
    finally:
        # Leave the server as it was found, whether the assertions passed or not.
        pg.close()
        with psycopg.connect(url, autocommit=True) as teardown:
            teardown.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None,
                    reason="requires the mcp extra: pip install 'observed-knowledge-ledger[mcp]'")
def test_mcp_server_builds_and_its_tools_actually_run(tmp_path, monkeypatch):
    """Build the real MCP server and call every tool through it.

    This test exists because the server shipped for weeks without ever being run, and
    the first live invocation found three defects at once: the SDK renamed its server
    class in 2.x (so `pip install [mcp]` produced a server that could not start), an
    explicit `repo=None` from the tool layer defeated the client's `setdefault` (so every
    repo-scoped record failed), and validation errors surfaced as an opaque "Error
    executing tool" the agent could not act on.

    Testing the tool functions in isolation would have caught none of them.
    """
    import asyncio

    from okl.client import Client
    from okl.mcp_server import _build

    # ARRANGE — a configured repo holding one record, so search has something to find
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "mcpdemo"}))
    Client().record(type="Defect", title="price tampering via a client-supplied amount",
                    scope="org", symptom="a request body carries a price",
                    fix="compute it server-side")

    def unwrap(res):
        if isinstance(res, tuple):   # mcp 1.x: (content blocks, structured result)
            res = res[0]
        c = getattr(res, "content", res)
        if isinstance(c, list | tuple):
            c = c[0]
        return getattr(c, "text", str(c))

    async def exercise():
        mcp = _build()   # ASSERT (1) — constructs under whichever SDK major is installed
        names = {t.name for t in await mcp.list_tools()}
        assert {"okl_check", "okl_record", "okl_search"} <= names

        # ASSERT (2) — the read path returns a real briefing, compact form included
        out = unwrap(await mcp.call_tool("okl_check", {
            "task": "add an endpoint that accepts a price the client supplies in the request body",
            "compact": True, "limit": 2}))
        assert "price" in out.lower()

        # ASSERT (3) — scope="repo" resolves to repo:<name>. The tool layer passes every
        # field explicitly, so repo arrives as None and setdefault cannot fill it.
        rec = unwrap(await mcp.call_tool("okl_record", {
            "type": "Rule", "title": "recorded through the MCP layer", "scope": "repo"}))
        assert rec.startswith("recorded "), rec

        # ASSERT (3b) — an agent can give a new lesson a stable id; recording that id
        # again is refused (it used to wipe the lesson's proof, okl review R1), and the
        # refusal names okl_update, which refines it in place.
        rec = unwrap(await mcp.call_tool("okl_record", {
            "type": "Rule", "title": "first wording", "scope": "repo", "id": "mcp-stable-id"}))
        assert rec.startswith("recorded mcp-stable-id"), rec
        again = unwrap(await mcp.call_tool("okl_record", {
            "type": "Rule", "title": "refined wording", "scope": "repo", "id": "mcp-stable-id"}))
        assert again.startswith("NOT RECORDED") and "okl_update" in again, again
        upd = unwrap(await mcp.call_tool("okl_update", {
            "id": "mcp-stable-id", "title": "refined wording"}))
        assert upd.startswith("updated mcp-stable-id"), upd
        found = unwrap(await mcp.call_tool("okl_search", {"query": "refined wording", "limit": 3}))
        assert "refined wording" in found and found.startswith("mcp-stable-id "), found

        # ASSERT (4) — a bad tag returns readable guidance naming the vocabulary, not an
        # exception. An agent that cannot read the complaint cannot fix its own call.
        bad = unwrap(await mcp.call_tool("okl_record", {
            "type": "Rule", "title": "x", "scope": "org", "tags": "not-a-real-tag"}))
        assert bad.startswith("NOT RECORDED")
        assert "vocabulary" in bad

        # ASSERT (5) — the search path returns matches
        assert "tampering" in unwrap(await mcp.call_tool(
            "okl_search", {"query": "price tampering", "limit": 2})).lower()

    asyncio.run(exercise())


def test_the_mcp_server_reports_okls_version_when_a_client_connects(tmp_path):
    """MCP clients read the server's version from its `initialize` reply. okl passed none,
    so mcp 2.x reported "" and mcp 1.x reported the SDK's own version (#159). Run as a
    registry client runs it: the real server over stdio, so either SDK major is covered."""
    import subprocess
    import sys

    import okl
    pytest.importorskip("mcp")

    # ARRANGE — the initialize request a client sends first
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "test", "version": "0"}}}

    # ACT — closing stdin after the request ends the server once it has replied
    r = subprocess.run([sys.executable, "-m", "okl", "mcp"], cwd=tmp_path, text=True,
                       input=json.dumps(init) + "\n", capture_output=True, timeout=60,
                       env={**os.environ, "HOME": str(tmp_path)})

    # ASSERT — the reply names okl's installed version, not "" or the SDK's
    replies = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
    reply = next((m for m in replies if m.get("id") == 1), None)
    assert reply, (r.returncode, r.stdout[-500:], r.stderr[-500:])
    assert reply["result"]["serverInfo"]["version"] == okl.__version__, reply["result"]


def test_a_self_declared_proposal_pack_must_cite_every_record(tmp_path, monkeypatch):
    """A pack marked `_proposed_by` is refused unless every node carries a citation.

    The commands that generate these files tell the agent "no citation, no record". An
    instruction with no mechanical trigger is the surface nobody runs, and the reviewer
    checking by hand is exactly the step that gets skipped on a 40-record proposal. An
    uncited record is the worst thing this store can hold: a plausible sentence nobody
    can trace, injected into every future task and believed.
    """
    from okl.client import Client
    from okl.seed import seed_from_file

    # ARRANGE — a configured repo, and a proposal pack with one cited and one uncited node
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    client = Client()

    def pack(nodes):
        p = tmp_path / "proposed.json"
        p.write_text(json.dumps({"_proposed_by": "seed-from-docs", "nodes": nodes}))
        return str(p)

    cited = {"key": "a", "type": "Rule", "title": "money is computed server-side",
             "scope": "repo:r", "found_by": "docs/specs/checkout.md:118"}
    uncited = {"key": "b", "type": "Rule", "title": "always validate input", "scope": "repo:r"}

    # ACT / ASSERT (1) — the import is refused, and names the offender so it can be fixed
    with pytest.raises(ValueError) as e:
        seed_from_file(client, pack([cited, uncited]))
    assert "found_by" in str(e.value)
    assert "b" in str(e.value)

    # ASSERT (2) — refused means NOTHING landed, not "the good ones went in". A partial
    # import would leave the reviewer unable to tell which half they still have to check.
    assert client.search("money computed server-side") == []

    # ASSERT (3) — with every node cited, the same pack imports
    assert seed_from_file(client, pack([cited])) == 1
    assert client.search("money computed server-side")

    # ASSERT (4) — curated packs carry provenance in other ways and are untouched by
    # this rule; only a pack that declares itself agent-proposed opts into it
    p = tmp_path / "curated.json"
    p.write_text(json.dumps({"nodes": [
        {"key": "c", "type": "Rule", "title": "outbox pattern for write-then-publish",
         "scope": "org", "repo": None}]}))
    assert seed_from_file(client, str(p)) == 1


def test_symptom_and_fix_are_searchable(store):
    """A record is retrievable by the words in its symptom and fix, not only its title.

    `symptom` is the field every command, doc and diagram calls "what a reader matches
    against" — the observable that says this record applies to the task in hand. It was
    the one field the index could not see, so a record written the way the guidance says
    to write it (short title, the distinguishing words in symptom and fix) came back from
    `check` as "no encoded rule applies". Found by seeding a record seeded from a spec and
    watching a task quoting its symptom verbatim match nothing.
    """
    # ARRANGE — the distinguishing words appear ONLY in symptom and fix. The title is
    # deliberately generic, the way a real one often is.
    core.record(store, type="Rule", title="money handling", scope="org",
                symptom="a request DTO carrying a price or total field",
                fix="drop the field; compute it from the catalogue server-side")
    core.record(store, type="Rule", title="pagination", scope="org",
                symptom="an offset-based query over a large table",
                fix="use keyset pagination past a few thousand rows")

    # ASSERT (1) — a task quoting the symptom finds the record
    hits = store.search("request DTO carrying a price", limit=5)
    assert hits, "a record must be findable by its symptom"
    assert hits[0].title == "money handling"

    # ASSERT (2) — and by words that appear only in the fix
    assert [n.title for n in store.search("keyset pagination", limit=5)][:1] == ["pagination"]

    # ASSERT (3) — title still outranks the other fields, so adding them did not flatten
    # relevance: "pagination" in a title beats "pagination" inside another record's fix
    assert store.search("pagination", limit=5)[0].title == "pagination"

    # ASSERT (4) — and the whole point, end to end: a briefing surfaces it
    res = check_floor(store, repo="any", task="add an endpoint that takes a price")
    assert any("money handling" in r["title"] for r in res["rules"])


def test_an_index_built_before_symptom_was_indexed_is_rebuilt(tmp_path):
    """A store created by an older version rebuilds its search index on open.

    FTS5 cannot ALTER a column in, so the table is dropped and rebuilt from `node`, which
    is the source of truth. Without this, existing users would get the fix in the code and
    none of it in their data — the worst kind of upgrade, because everything looks fixed.
    """
    # ARRANGE — hand-build the pre-fix index shape and a record whose only distinguishing
    # words live in symptom, exactly as the old code would have left it
    db = tmp_path / "old.db"
    s = Store(f"sqlite:///{db}")
    core.record(s, type="Rule", title="money handling", scope="org",
                symptom="a request DTO carrying a price or total field", fix="compute it server-side")
    conn = s._impl.conn
    conn.execute("DROP TABLE node_fts")
    conn.execute("CREATE VIRTUAL TABLE node_fts USING fts5(id UNINDEXED, title, body)")
    conn.execute("INSERT INTO node_fts(id,title,body) SELECT id, title, coalesce(body,'') FROM node")
    conn.commit()
    assert s.search("request DTO carrying a price", limit=5) == []   # the old, broken state
    s.close()

    # ACT — reopen with the current code
    s2 = Store(f"sqlite:///{db}")

    # ASSERT — the index was rebuilt from the existing rows, so old records become
    # findable without anyone re-recording them
    assert [n.title for n in s2.search("request DTO carrying a price", limit=5)] == ["money handling"]
    s2.close()


def test_aliases_are_searchable_and_count_as_the_records_subject(store):
    """A lesson is reachable through the words a developer uses when it bites (#258).

    The probe's bug-report row read 3 of 8 after the symptom pass: "users get logged out
    when they refresh" shares no word with a lesson about tokens in web storage. The
    `aliases` field carries those words, indexed with the symptom at its weight; its words
    count toward the floor's two shared words, and a one-word alias matched whole is the
    record's subject (REPORT §4p: any alias word as subject let "throttle search" answer
    every prompt that said "search").
    """
    # ARRANGE — the distinguishing words live ONLY in aliases; a second record shares none.
    core.record(store, type="Rule", title="token storage", scope="org",
                symptom="an access token written to web storage", fix="keep it in memory",
                aliases="logged out on refresh; session lost; JWT")
    core.record(store, type="Rule", title="pagination", scope="org",
                symptom="an offset-based query", fix="use a cursor", aliases="slow pages")

    # ASSERT (1) — the search sees the alias words
    assert [n.title for n in store.search("logged out refresh", limit=5)] == ["token storage"]
    # ASSERT (2) — two task words found in the aliases clear the floor, and the briefing
    # carries the field and the words that matched
    res = check_floor(store, repo="r", task="users get logged out after every refresh of the page")
    assert [r["title"] for r in res["rules"]] == ["token storage"]
    assert res["rules"][0]["aliases"] == "logged out on refresh; session lost; JWT"
    assert {"logged", "refresh"} <= set(res["rules"][0]["matched_terms"])
    # ASSERT (3) — one word is the subject only as a one-word alias matched whole ...
    res = check_floor(store, repo="r", task="where should the JWT live in this app")
    assert [r["title"] for r in res["rules"]] == ["token storage"]
    # ... and one word from inside a longer alias is a weak match, counted and left out
    res = check_floor(store, repo="r", task="a session that does not survive a browser reload")
    assert res["rules"] == [] and res["weak_matches"] == 1


def test_an_index_built_before_aliases_was_indexed_is_rebuilt(tmp_path):
    """A store from before the aliases column rebuilds its search index on open, as it did
    when symptom joined the index: the node table is the source of truth."""
    # ARRANGE — the pre-aliases index shape, with the alias words nowhere else
    db = tmp_path / "old.db"
    s = Store(f"sqlite:///{db}")
    core.record(s, type="Rule", title="token storage", scope="org",
                symptom="an access token written to web storage", aliases="logged out on refresh")
    conn = s._impl.conn
    conn.execute("DROP TABLE node_fts")
    conn.execute("CREATE VIRTUAL TABLE node_fts USING fts5(id UNINDEXED, title, body, symptom, fix, tags)")
    conn.execute("INSERT INTO node_fts(id,title,body,symptom,fix,tags) SELECT id, title, coalesce(body,''),"
                 " coalesce(symptom,''), coalesce(fix,''), coalesce(tags,'') FROM node")
    conn.commit()
    assert s.search("logged out refresh", limit=5) == []   # the old state
    s.close()

    # ACT — reopen with the current code; ASSERT — the aliases are searchable
    s2 = Store(f"sqlite:///{db}")
    assert [n.title for n in s2.search("logged out refresh", limit=5)] == ["token storage"]
    s2.close()


def test_duplicate_scoring_ranks_a_paraphrase_above_an_unrelated_record(store):
    """The same rule, worded as a second document would word it, scores above noise.

    This is the case doc mining creates: CLAUDE.md, an ADR and a spec all state one rule,
    an agent paraphrases each heading, and three records arrive with different titles and
    nearly identical symptoms. Comparing titles alone misses exactly those.
    """
    # ARRANGE — one stored rule, plus an unrelated one to compete with it
    core.record(store, type="Rule", title="Missing ownership scope check is an IDOR",
                scope="org", symptom="an endpoint fetches an entity by id with no owner predicate",
                fix="add the caller's id to the WHERE clause; return 404 on no match")
    core.record(store, type="Rule", title="Log rotation on ingest hosts", scope="org",
                symptom="disk fills on a long-running ingest host", fix="rotate daily, keep 7")

    paraphrase = {"title": "Queries must filter by the requesting user",
                  "symptom": "an endpoint fetches a row by id with no owner predicate",
                  "fix": "put the owner in the WHERE clause and 404 when nothing matches"}

    # ACT
    hits = core.find_duplicates(store, paraphrase, threshold=0.0)

    # ASSERT (1) — it finds the right record, not merely *a* record. Matching the wrong
    # one is worse than matching none: it sends a reviewer to compare against the wrong
    # thing, and they conclude there is no duplicate.
    assert hits, "a paraphrase of a stored rule must surface it"
    assert "IDOR" in hits[0][1].title

    # ASSERT (2) — and it outranks the unrelated record by a clear margin
    scores = {n.title: s for s, n in core.find_duplicates(store, paraphrase, threshold=0.0, limit=9)}
    assert len(scores) >= 1
    top = max(scores.values())
    others = [v for k, v in scores.items() if "IDOR" not in k]
    assert all(top > v for v in others), f"paraphrase must outrank unrelated records: {scores}"

    # ASSERT (3) — a record never matches itself, or every import would flag everything
    stored = [n for n in store.all_nodes() if "IDOR" in n.title][0]
    assert all(n.id != stored.id for _, n in core.find_duplicates(store, stored, threshold=0.0))


def test_dedup_never_drops_or_merges(tmp_path, monkeypatch, capsys):
    """A proposal pack that resembles existing records still imports, with a warning.

    The citation rule blocks because an uncited record is unambiguously wrong. Similarity
    is not: the measured score bands for true paraphrases and for distinct-but-related
    records overlap, so a blocking check here would refuse good imports. Report, and let
    a person rule on it.
    """
    from okl.client import Client
    from okl.seed import seed_from_file

    # ARRANGE — a store holding a rule, and a pack proposing a paraphrase of it
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    client = Client()
    client.record(type="Rule", title="Missing ownership scope check is an IDOR", scope="org",
                  symptom="an endpoint fetches an entity by id with no owner predicate",
                  fix="add the caller's id to the WHERE clause")
    pack = tmp_path / "proposed.json"
    pack.write_text(json.dumps({"_proposed_by": "seed-from-docs", "nodes": [
        {"key": "a", "type": "Rule", "scope": "repo:r",
         "title": "Queries must filter by the requesting user",
         "symptom": "an endpoint fetches a row by id with no owner predicate",
         "fix": "put the owner in the WHERE clause", "found_by": "docs/rules.md:12"}]}))

    # ACT
    n = seed_from_file(client, str(pack))

    # ASSERT (1) — it imported. A fuzzy signal must not silently discard a record.
    assert n == 1
    assert client.search("filter by the requesting user")

    # ASSERT (2) — and the reviewer was told, with both sides named so the comparison
    # can actually be made
    err = capsys.readouterr().err
    assert "resemble records already in the store" in err
    assert "IDOR" in err


def _backend_conformance(store, label):
    """The behavioural contract every backend owes, asserted identically for each.

    Shared rather than duplicated per backend on purpose: the defect this guards was two
    backends satisfying the same *signatures* while one ranked results and the other
    returned an unranked substring match. Separate test bodies drift apart exactly the way
    the implementations did. One body, run against both, cannot.
    """
    from okl.store import _Backend

    # ASSERT (1) — it satisfies the declared Protocol at all
    assert isinstance(store._impl, _Backend), f"{label}: backend does not satisfy _Backend"

    core.record(store, type="Rule", title="ownership predicate belongs in the WHERE clause",
                scope="org", symptom="a fetch by id with no owner column in the query",
                fix="add the caller id to the WHERE clause")
    core.record(store, type="Rule", title="pin every tool that gates CI", scope="org",
                symptom="an unpinned linter in a required check",
                fix="pin the exact version")
    core.record(store, type="Defect", title="unrelated cache warming behaviour", scope="org",
                symptom="a cold cache on deploy", fix="warm it")

    # ASSERT (2) — RANKED, not insertion order. The best match leads.
    top = store.search("ownership predicate WHERE clause", limit=3)
    assert top, f"{label}: search returned nothing for a matching query"
    assert "ownership predicate" in top[0].title, f"{label}: results are not ranked, got {top[0].title!r}"

    # ASSERT (3) — symptom and fix are matchable, not just title and body
    assert any("pin every tool" in n.title for n in store.search("unpinned linter", limit=5)), \
        f"{label}: symptom is not searchable"

    # ASSERT (3b) — a word found only in a record's tags finds it, after every record that says the
    # word. The SQLite search with no FTS5 read no tags at all, so a lesson found by its tag with
    # the index, and on Postgres, was not found without it.
    core.record(store, type="Rule", title="page every list endpoint", scope="org", tags="messaging",
                fix="return a cursor with each page")
    core.record(store, type="Rule", title="messaging consumers are idempotent", scope="org", tags="method")
    assert [n.title for n in store.search("messaging", limit=5)] == \
        ["messaging consumers are idempotent", "page every list endpoint"], \
        f"{label}: a tag-only match is found, after the content match"

    # ASSERT (4) — OR-permissive across terms. Postgres's websearch_to_tsquery ANDs by
    # default, which silently returns fewer results than SQLite for the same query.
    assert len(store.search("ownership unpinned", limit=5)) >= 2, \
        f"{label}: multi-term query is AND-ing, not OR-ing"

    # ASSERT (5) — filters are exact
    assert store.search("ownership", scope="repo:nope", limit=5) == []
    assert all(n.type == "Rule" for n in store.search("ownership", node_types=["Rule"], limit=5))

    # ASSERT (6) — limit is honoured
    assert len(store.search("ownership OR pin OR cache", limit=1)) <= 1

    # ASSERT (6b) — a query with no word in it is a substring match over every matchable field,
    # its own `%` and `_` literal, and the filters still apply. For `?!?!` SQLite ran an empty
    # full-text query and found nothing, and Postgres matched title and body only (#125); a `%`
    # passed through unescaped matched every row on both.
    core.record(store, type="Defect", title="shouting log line", scope="org",
                symptom="the last line ends in ?!?! and stops")
    core.record(store, type="Defect", title="quiet twin", scope="org", fix="strip the ?!?! before parsing")
    core.record(store, type="Defect", title="progress bar", scope="org", body="it shows 50 %% when half done")
    assert {n.title for n in store.search("?!?!", limit=10)} == {"shouting log line", "quiet twin"}, \
        f"{label}: a query with no word in it must match as a substring of symptom and fix too"
    assert store.search("?!?!", node_types=["Rule"], limit=10) == [], f"{label}: filters apply to it"
    assert [n.title for n in store.search("%%", limit=10)] == ["progress bar"], \
        f"{label}: the query's own % must be literal"
    assert len(store.search("", limit=1000)) == len(store.all_nodes()), f"{label}: an empty query matches all"

    # ASSERT (7) — upsert is idempotent AND keeps any derived index consistent with the
    # row. Re-writing a record with a changed symptom must change what finds it.
    # Distinctive single tokens, because search is OR-permissive: asserting the ABSENCE
    # of "first symptom wording" would fail on a record still containing "symptom" and
    # "wording". Only a term unique to the old version can prove the old row is gone.
    nid = core.record(store, type="Rule", title="idempotency probe", scope="org",
                      symptom="zebrafish")
    before = len(store.all_nodes())
    store.add_node(Node(id=nid, type="Rule", title="idempotency probe", scope="org",
                        symptom="narwhal"))
    assert len(store.all_nodes()) == before, f"{label}: upsert duplicated instead of replacing"
    assert store.search("narwhal", limit=3), f"{label}: index went stale on upsert"
    assert not store.search("zebrafish", limit=3), f"{label}: stale index row survived the upsert"

    # ASSERT (8) — edges() returns exactly the requested relations, each once. The
    # recurrence report is computed from it in core, once, for both backends; a backend
    # that filtered differently would give the two a different metric.
    a = core.record(store, type="Defect", title="edge probe a", scope="org")
    b = core.record(store, type="Gate", title="edge probe b", scope="org")
    core.link(store, b, "CATCHES", a)
    core.link(store, a, "RECURS_IN", "some-repo")
    got = {(e.src, e.rel, e.dst) for e in store.edges(["CATCHES"])}
    assert (b, "CATCHES", a) in got, f"{label}: edges() missed a requested relation"
    assert all(rel == "CATCHES" for _, rel, _ in got), f"{label}: edges() leaked another relation"
    both = store.edges(["CATCHES", "RECURS_IN"])
    assert len({(e.src, e.rel, e.dst) for e in both}) == len(both), f"{label}: duplicate edges"
    # The case issue #31 turns on: an edge whose far end is a repo name, not a record. A
    # backend that joined edges to nodes would pass everything above and fail this.
    assert (a, "RECURS_IN", "some-repo") in {(e.src, e.rel, e.dst) for e in both}, \
        f"{label}: edges() dropped an edge whose far end is not a node"
    assert store.edges([]) == [], f"{label}: empty rels must return nothing"
    # A repeated write of one edge replaces it: one row, with the later write's time. Postgres
    # kept the first write (ON CONFLICT DO NOTHING) while SQLite replaced it (#125).
    store.add_edge(Edge(src=a, rel="CATCHES", dst=b, created_at=1_000))
    store.add_edge(Edge(src=a, rel="CATCHES", dst=b, created_at=2_000))
    assert [e.created_at for e in store.edges(["CATCHES"]) if (e.src, e.dst) == (a, b)] == [2_000], \
        f"{label}: writing an edge again must replace it, once, with the later time"
    # Removing one edge says whether there was one, and leaves every other: the same ends the other
    # way round, and the same ends under another relation (#230).
    store.add_edge(Edge(src=a, rel="ENCODES", dst=b))
    assert store.remove_edge(a, "CATCHES", b) is True, f"{label}: a removed edge must be reported"
    assert store.remove_edge(a, "CATCHES", b) is False, f"{label}: no edge there, so nothing was removed"
    left = {(e.src, e.rel, e.dst) for e in store.edges(["CATCHES", "ENCODES"])}
    assert (a, "CATCHES", b) not in left and {(b, "CATCHES", a), (a, "ENCODES", b)} <= left, \
        f"{label}: removing one edge must remove that one and no other"

    # ASSERT (9) — the exposure log appends and reads back in order (#129). Two identical
    # briefings are two rows: exposure is a count, and a backend that upserted them would
    # undercount every lesson shown twice.
    store.log_briefing("conf-repo", [a, b])
    store.log_briefing("conf-repo", [a, b])
    store.log_briefing("other-repo", [b])
    store.log_briefing("conf-repo", [a, b], drifted_ids=[a])
    mine = store.briefings("conf-repo")
    assert [x.node_ids for x in mine] == [(a, b), (a, b), (a, b)], f"{label}: briefings not appended in order"
    assert [x.drifted_ids for x in mine] == [(), (), (a,)], f"{label}: drifted ids not kept per row"
    assert {x.repo for x in mine} == {"conf-repo"}, f"{label}: the repo filter leaked another repo"
    assert mine[0].at <= mine[1].at, f"{label}: briefings not oldest first"
    assert len(store.briefings()) >= 3, f"{label}: briefings(None) must return every repo's rows"

    # ASSERT (10) — the retirement log appends, reads back oldest first, and filters by
    # lesson (okl review R2). Its own table, so a rewrite of the lesson's row keeps it.
    store.log_retirement(a, "superseded", "replaced", b)
    store.log_retirement(a, "wrong", "it was wrong")
    store.log_retirement(b, "obsolete", "gone")
    store.add_node(store.get_node(a))
    mine = store.retirements(a)
    assert [(r.kind, r.reason, r.by) for r in mine] == [
        ("superseded", "replaced", b), ("wrong", "it was wrong", None)], f"{label}: retirements"
    assert mine[0].at <= mine[1].at, f"{label}: retirements not oldest first"
    assert [r.node_id for r in store.retirements(b)] == [b], f"{label}: retirement filter"
    # Read back by time, not arrival (okl push sends a lesson's older retirements after its newest), and
    # a tie keeps the order it arrived in; a copied one keeps its time and is not logged twice.
    for at, why in ((9_000, "new"), (1_000, "old"), (9_000, "tie")):
        store._impl.log_retirement(Retirement(at=at, node_id=b, kind="wrong", reason=why))
    assert [r.reason for r in store.retirements(b)][:3] == ["old", "new", "tie"], f"{label}: retirements by time"
    copied = Retirement(at=500, node_id=b, kind="obsolete", reason="copied")
    assert store.copy_retirement(copied) and not store.copy_retirement(copied), f"{label}: copy_retirement"
    assert store.retirements(b)[0] == copied, f"{label}: a copied retirement keeps its time"

    # ASSERT (11) — the check log appends pass and fail alike, reads back oldest first with
    # every field, filters by lesson, and survives a rewrite of the lesson's row (R3).
    store.log_check(a, False, "pytest -q", "exit 1", expect="passed", commit="abc1234", seconds=12.25)
    store.log_check(a, True, "pytest -q", "exit 0")
    store.log_check(b, True, "true", "exit 0")
    store.add_node(store.get_node(a))
    runs = store.checks(a)
    assert [(r.passed, r.command, r.outcome, r.expect, r.commit, r.seconds) for r in runs] == [
        (False, "pytest -q", "exit 1", "passed", "abc1234", 12.25),
        (True, "pytest -q", "exit 0", None, None, None)], f"{label}: checks (an untimed run reads back None, #467)"
    assert runs[0].at <= runs[1].at, f"{label}: checks not oldest first"
    assert [r.node_id for r in store.checks(b)] == [b], f"{label}: check filter"

    # ASSERT (11b) — what a check is claimed to cover (#524): kept on the run, read back per lesson and
    # command as the latest claim made on a passing run; a run that claims nothing changes none, and a
    # failed run's claim does not count.
    assert store.coverage_claims() == {}, f"{label}: no claim yet"
    store.log_check(a, True, "pytest -q", "exit 0", covers="new-code")
    store.log_check(a, True, "pytest -q", "exit 0")
    store.log_check(a, False, "pytest -q", "exit 1", covers="instance")
    store.log_check(b, True, "true", "exit 0", covers="instance")
    assert store.coverage_claims() == {(a, "pytest -q"): "new-code", (b, "true"): "instance"}, f"{label}: claims"
    assert [r.covers for r in store.checks(a)][-3:] == ["new-code", None, "instance"], f"{label}: covers reads back"
    store.log_check(a, True, "pytest -q", "exit 0", covers="instance")
    assert store.coverage_claims()[(a, "pytest -q")] == "instance", f"{label}: the latest claim stands"

    # ASSERT (12) — the review log keeps one row per (session, repo, review): logging the same again
    # replaces it, the repo filter is exact, flags read back as bools, a count left out reads back None, and the
    # checks come back as logged (#464).
    one = {"agent": "x", "model": "opus", "lessons": [a], "edited": True, "edited_files": ["f.py"],
           "tests": [], "tokens": 7, "read": True}
    store.log_review("conf-session", "conf-repo", asked=True, ran=False)
    store.log_review("conf-session", "conf-repo", asked=True, ran=True, files_changed=2, lessons_listed=5,
                     tokens=900, cache_read_tokens=3_000_000_000, duration_s=31, failed_launches=2, checks=[one],
                     pages_total=3, pages_read=2, base="b" * 40, diff="d" * 32, verdicts={b: "no bearing", a: "held"})
    store.log_review("conf-session", "other-repo", asked=False, ran=True)
    got = store.reviews("conf-repo")
    assert len(got) == 1 and (got[0].asked, got[0].ran) == (True, True), f"{label}: a logged session must be replaced"
    assert isinstance(got[0].asked, bool) and isinstance(got[0].ran, bool), f"{label}: review flags must be bools"
    assert (got[0].files_changed, got[0].lessons_listed, got[0].tokens, got[0].duration_s) == (2, 5, 900, 31), \
        f"{label}: review counts"
    assert got[0].checks == (one,), f"{label}: review checks"
    assert (got[0].pages_total, got[0].pages_read) == (3, 2), f"{label}: review pages"
    assert (got[0].base, got[0].diff, got[0].verdicts) == ("b" * 40, "d" * 32, {a: "held", b: "no bearing"}), \
        f"{label}: which change a review read, and what it found (#605)"
    assert (got[0].cache_read_tokens, got[0].failed_launches) == (3_000_000_000, 2), f"{label}: review cache reads"
    assert [x.repo for x in store.reviews("other-repo")] == ["other-repo"], f"{label}: review repo filter"
    bare = store.reviews("other-repo")[0]
    assert (bare.tokens, bare.base, bare.diff, bare.verdicts) == (None,) * 4, f"{label}: what is not known reads None"
    assert len(store.reviews()) >= 2, f"{label}: reviews(None) must return every repo's rows"
    # a tie on the time breaks on the key as bytes: "B" before "a", which a locale's order would reverse
    for session in ("b-sess", "B-sess", "a-sess"):
        store._impl.log_review(ReviewRun(at=5_000, session_id=session, repo="tie-repo", asked=True, ran=False))
    assert [x.session_id for x in store.reviews("tie-repo")] == ["B-sess", "a-sess", "b-sess"], \
        f"{label}: review ties must order as bytes"

    # ASSERT (12b) — a row is one review (#129): two reviews of one session are two rows, read back by
    # time and then by key, the review last and as bytes; the same review logged again replaces its row;
    # a row logged with no review is review ""; replace_reviews swaps one session's rows in one go and
    # leaves every other row, and with none given it deletes them.
    store.log_review("two-sess", "two-repo", asked=True, ran=True, review="tu-b", at=7_000, tokens=2)
    store.log_review("two-sess", "two-repo", asked=True, ran=False, review="tu-B", at=7_000)
    store.log_review("two-sess", "two-repo", asked=True, ran=False, review="tu-a", at=7_000)
    store.log_review("two-sess", "two-repo", asked=False, ran=True, at=6_000)
    assert [(x.review, x.at) for x in store.reviews("two-repo")] == [
        ("", 6_000), ("tu-B", 7_000), ("tu-a", 7_000), ("tu-b", 7_000)], f"{label}: two reviews of one session"
    store.log_review("two-sess", "two-repo", asked=True, ran=True, review="tu-b", at=7_000, tokens=3)
    assert [x.tokens for x in store.reviews("two-repo") if x.review == "tu-b"] == [3], \
        f"{label}: a review logged again must be replaced, not added"
    store.log_review("one-sess", "two-repo", asked=True, ran=False, review="tu-a", at=1)
    store.log_review("two-sess", "elsewhere", asked=True, ran=False, review="tu-a", at=1)
    store.replace_reviews("two-sess", "two-repo", [
        ReviewRun(at=9_000, session_id="two-sess", repo="two-repo", asked=True, ran=True, review="tu-2", tokens=5),
        ReviewRun(at=8_000, session_id="two-sess", repo="two-repo", asked=True, ran=False, review="tu-1")])
    assert [(x.session_id, x.review, x.tokens) for x in store.reviews("two-repo")] == [
        ("one-sess", "tu-a", None), ("two-sess", "tu-1", None), ("two-sess", "tu-2", 5)], \
        f"{label}: replace_reviews must swap one session's rows"
    store.replace_reviews("two-sess", "two-repo", [])
    assert [x.session_id for x in store.reviews("two-repo")] == ["one-sess"], f"{label}: replace with none deletes"
    assert [x.review for x in store.reviews("elsewhere")] == ["tu-a"], f"{label}: another repo's row stays"

    # ASSERT (12c) — the table an okl from before #129 writes (one row per session and repo) is read and
    # never written: its row comes back as review "" while the session has no row of its own, is hidden
    # once it has, and stays in its table, where that okl's write still lands (r_migrations_immutable:
    # changing that table's key in place broke an older okl's write on Postgres, lesson review on #562).
    def older_okl(at: int) -> None:      # okl 0.21.0's write: no `review`, keyed by session and repo
        store._impl.conn.execute(
            "INSERT INTO review_run(session_id, repo, at, asked, ran, failed_launches, checks) "
            f"VALUES('old-sess', 'old-repo', {at}, TRUE, TRUE, 0, '[]') ON CONFLICT(session_id, repo) "
            "DO UPDATE SET at = EXCLUDED.at")
        store._impl.conn.commit()        # SQLite's write needs it; on Postgres's autocommit it does nothing
    older_okl(1)
    older_okl(2)
    assert [(x.session_id, x.review, x.at, x.ran) for x in store.reviews("old-repo")] == [
        ("old-sess", "", 2, True)], f"{label}: an older okl's row must read back once, as review ''"
    assert [(x.base, x.diff, x.verdicts) for x in store.reviews("old-repo")] == [(None, None, None)], \
        f"{label}: an older okl's table has no change or verdicts"
    store.replace_reviews("old-sess", "old-repo", [
        ReviewRun(at=3, session_id="old-sess", repo="old-repo", asked=True, ran=True, review="tu-1")])
    older_okl(4)
    assert [(x.review, x.at) for x in store.reviews("old-repo")] == [("tu-1", 3)], \
        f"{label}: the session's own rows must hide its older row"
    store.replace_reviews("old-sess", "old-repo", [])
    assert [(x.review, x.at) for x in store.reviews("old-repo")] == [("", 4)], \
        f"{label}: the older row must be left in its table"

    # Semantic vectors (#258): one per record per model, replaced on re-put, dropped on delete,
    # read back byte for byte. has_embeddings answers for a model exactly as embeddings would:
    # an explicit warm check asks it before calling the model, on either backend (#594).
    assert not store.has_embeddings("m"), f"{label}: has_embeddings on an empty store"
    store.put_embedding(a, "m", "h1", b"\x00\x00\x80\x3f")
    store.put_embedding(b, "m", "h2", b"\x00\x00\x00\x40")
    store.put_embedding(a, "other", "h9", b"\x01")
    assert set(store.embeddings("m")) == {(a, "h1", b"\x00\x00\x80\x3f"), (b, "h2", b"\x00\x00\x00\x40")}, f"{label}: embeddings"
    store.put_embedding(a, "m", "h3", b"\x00\x00\x40\x40")
    assert dict((i, h) for i, h, _ in store.embeddings("m"))[a] == "h3", f"{label}: re-put replaces"
    store.delete_embedding(a, "m")
    assert [i for i, _, _ in store.embeddings("m")] == [b], f"{label}: delete"
    assert store.embeddings("other") == [(a, "h9", b"\x01")], f"{label}: models are separate"
    assert store.has_embeddings("m") and store.has_embeddings("other"), f"{label}: has_embeddings"
    store.delete_embedding(b, "m")
    assert not store.has_embeddings("m") and store.has_embeddings("other"), \
        f"{label}: has_embeddings after the model's last vector is deleted"
    # write_wait (#636): a write inside it lands, and the store writes as before once it is over,
    # raised out of or not.
    with store.write_wait(0.05):
        store.put_embedding(a, "m", "h4", b"\x02")
    with pytest.raises(ZeroDivisionError), store.write_wait(0.05):
        raise ZeroDivisionError
    store.put_embedding(b, "m", "h5", b"\x03")
    assert set(store.embeddings("m")) == {(a, "h4", b"\x02"), (b, "h5", b"\x03")}, f"{label}: write_wait"


def test_sqlite_backend_conformance(store):
    """The SQLite backend meets the contract."""
    _backend_conformance(store, "sqlite")


def test_sqlite_without_fts5_meets_the_same_contract(tmp_path):
    """An SQLite built without FTS5 searched for the whole query as one phrase, unranked: "ownership
    unpinned" found nothing where each word had a record, and the best match led only by accident
    (#125). The fallback now matches any word and ranks by the same field weights, so the one
    contract body passes with the index switched off."""
    bare = Store(f"sqlite:///{tmp_path / 'nofts.db'}")
    bare._impl._has_fts = False
    try:
        _backend_conformance(bare, "sqlite without FTS5")
        # A word in the title outranks the same word in a fix, as the weights say. The ids put the
        # fix-only record first wherever the two tie, so an unweighted count fails this.
        bare.add_node(Node(id="a-fix-only", type="Rule", title="unrelated housekeeping", scope="org",
                           fix="feed the quokka daily"))
        bare.add_node(Node(id="z-in-title", type="Rule", title="quokka enclosure rules", scope="org"))
        assert [n.title for n in bare.search("quokka", limit=5)] == ["quokka enclosure rules", "unrelated housekeeping"]
    finally:
        bare.close()


def test_postgres_backend_conformance():
    """The Postgres backend meets the SAME contract, asserted by the same code."""
    url = _postgres_url()
    import psycopg
    schema = "okl_conformance_test"
    with psycopg.connect(url, autocommit=True) as setup:
        setup.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        setup.execute(f"CREATE SCHEMA {schema}")
    sep = "&" if "?" in url else "?"
    pg = Store(f"{url}{sep}options=-csearch_path%3D{schema}")
    try:
        _backend_conformance(pg, "postgres")
    finally:
        pg.close()
        with psycopg.connect(url, autocommit=True) as teardown:
            teardown.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_a_postgres_check_log_from_before_run_times_gains_the_column_on_open():
    """A Postgres check log written before #467 has no `seconds` column: opening the store adds
    it, its rows read back untimed, new runs keep their time, and a second open changes nothing
    (lesson n_967ef9825472). In a scratch schema, so no real store is touched."""
    url = _postgres_url()
    import psycopg
    schema = "okl_check_seconds_test"
    with psycopg.connect(url, autocommit=True) as setup:
        setup.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        setup.execute(f"CREATE SCHEMA {schema}")
        setup.execute(f"""CREATE TABLE {schema}.check_run(
            id BIGSERIAL PRIMARY KEY, at BIGINT NOT NULL, node_id TEXT NOT NULL,
            passed BOOLEAN NOT NULL, command TEXT NOT NULL, outcome TEXT NOT NULL,
            expect TEXT, commit_id TEXT)""")
        setup.execute(f"INSERT INTO {schema}.check_run(at, node_id, passed, command, outcome) "
                      "VALUES(1, 'x', true, 'pytest -q', 'exit 0')")
    sep = "&" if "?" in url else "?"
    scoped = f"{url}{sep}options=-csearch_path%3D{schema}"
    try:
        pg = Store(scoped)
        pg.log_check("x", True, "pytest -q", "exit 0", seconds=2.5)
        pg.close()
        again = Store(scoped)
        assert [(r.command, r.seconds) for r in again.checks("x")] == [("pytest -q", None), ("pytest -q", 2.5)]
        again.close()
        with psycopg.connect(url, autocommit=True) as c:
            kinds = c.execute("SELECT data_type FROM information_schema.columns WHERE table_schema = %s "
                              "AND table_name = 'check_run' AND column_name = 'seconds'", (schema,)).fetchall()
        assert kinds == [("double precision",)], kinds
    finally:
        with psycopg.connect(url, autocommit=True) as teardown:
            teardown.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_a_postgres_review_log_from_before_605_gains_its_columns():
    """A Postgres review log with no base, diff or verdicts gains them when an okl that keeps them opens the
    store, and its row reads None in each, which is not known and never held. In a scratch schema."""
    url = _postgres_url()
    import psycopg
    schema = "okl_review_record_test"
    sep = "&" if "?" in url else "?"
    scoped = f"{url}{sep}options=-csearch_path%3D{schema}"
    try:     # the setup too: one that fails partway still drops the scratch schema
        with psycopg.connect(url, autocommit=True) as setup:
            setup.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            setup.execute(f"CREATE SCHEMA {schema}")
        first = Store(scoped)
        first.log_review("old", "r", asked=True, ran=True, at=1)
        first.close()
        with psycopg.connect(url, autocommit=True) as c:      # the table as okl wrote it before #605
            for column in _REVIEW_ADDED:
                c.execute(f"ALTER TABLE {schema}.review_log DROP COLUMN {column}")
        again = Store(scoped)
        again.log_review("new", "r", asked=True, ran=True, at=2, base="b", diff="d", verdicts={"x": "held"})
        assert [(x.base, x.diff, x.verdicts) for x in again.reviews("r")] == [
            (None, None, None), ("b", "d", {"x": "held"})]
        again.close()
    finally:
        with psycopg.connect(url, autocommit=True) as teardown:
            teardown.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_a_postgres_review_log_from_before_129_is_read_and_left_as_it_was():
    """A Postgres review log from before #129, keyed by (session, repo), is read and never changed: its row
    comes back as review "", its key stays, and an older okl's upsert, which names that key, still lands
    after this okl opened the store and logged the session (r_migrations_immutable: swapping the key in
    place broke that write, lesson review on #562). In a scratch schema."""
    url = _postgres_url()
    import psycopg
    schema = "okl_review_key_test"
    sep = "&" if "?" in url else "?"
    scoped = f"{url}{sep}options=-csearch_path%3D{schema}"

    def key() -> list:
        with psycopg.connect(url, autocommit=True) as c:
            return c.execute(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = %s::regclass AND i.indisprimary "
                "ORDER BY array_position(i.indkey, a.attnum)", (f"{schema}.review_run",)).fetchall()

    def older_okl(at: int) -> None:      # okl 0.21.0's write, word for word but the values
        with psycopg.connect(scoped, autocommit=True) as c:
            c.execute("INSERT INTO review_run(session_id, repo, at, asked, ran, files_changed, lessons_listed, "
                      "tokens, cache_read_tokens, duration_s, failed_launches, checks, pages_total, pages_read) "
                      "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                      "ON CONFLICT(session_id, repo) DO UPDATE SET at=EXCLUDED.at, "
                      "asked=EXCLUDED.asked, ran=EXCLUDED.ran, files_changed=EXCLUDED.files_changed, "
                      "lessons_listed=EXCLUDED.lessons_listed, tokens=EXCLUDED.tokens, "
                      "cache_read_tokens=EXCLUDED.cache_read_tokens, duration_s=EXCLUDED.duration_s, "
                      "failed_launches=EXCLUDED.failed_launches, checks=EXCLUDED.checks, "
                      "pages_total=EXCLUDED.pages_total, pages_read=EXCLUDED.pages_read",
                      ("s1", "r", at, True, True, None, None, 100, None, None, 0, "[]", None, None))
    try:     # the setup too: one that fails partway still drops the scratch schema
        with psycopg.connect(url, autocommit=True) as setup:
            setup.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            setup.execute(f"CREATE SCHEMA {schema}")
            setup.execute(f"""CREATE TABLE {schema}.review_run(
                session_id TEXT NOT NULL, repo TEXT NOT NULL, at BIGINT NOT NULL,
                asked BOOLEAN NOT NULL, ran BOOLEAN NOT NULL, files_changed BIGINT,
                lessons_listed BIGINT, tokens BIGINT, cache_read_tokens BIGINT, duration_s BIGINT,
                failed_launches BIGINT NOT NULL DEFAULT 0, checks TEXT NOT NULL,
                pages_total BIGINT, pages_read BIGINT, PRIMARY KEY (session_id, repo))""")
        older_okl(5)
        pg = Store(scoped)
        assert [(x.session_id, x.review, x.tokens) for x in pg.reviews("r")] == [("s1", "", 100)]
        pg.log_review("s1", "r", asked=True, ran=True, review="tu-r1", at=6)
        pg.close()
        older_okl(7)                     # raised on a store whose key had been swapped
        again = Store(scoped)
        assert key() == [("session_id",), ("repo",)]
        assert [(x.session_id, x.review) for x in again.reviews("r")] == [("s1", "tu-r1")]
        again.close()
        with psycopg.connect(url, autocommit=True) as c:
            assert c.execute(f"SELECT session_id, at FROM {schema}.review_run").fetchall() == [("s1", 7)]
    finally:
        with psycopg.connect(url, autocommit=True) as teardown:
            teardown.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_a_shared_subject_keeps_an_off_stack_record_in_the_briefing(store):
    """Interest filtering is any-match: one shared tag is enough. Exclusive stack
    filtering was tried, measured, and reverted — do not reintroduce it without reading why.

    The idea was that a record naming a stack the repo has not declared should be dropped
    even if it shares a subject, so .NET canon would stop reaching a Python repo. It was
    implemented, and the A/B measured the result: it hid 35 of 172 org records, and the
    briefed arm reproduced the rate-limiter defect described by a rule it had dropped
    (ab-20260902-0538, REPORT.md §4d).

    The reason is what a stack tag means. It records where a lesson was FOUND, not where it
    APPLIES. "In-memory rate limiters weaken to N× the limit at N instances" carries
    `dotnet` because it came from a .NET codebase and is true of every runtime; so is the
    IDOR rule, and "exit 0 having written zero files". Filtering on provenance as if it
    were applicability discards most of what a shared store exists to carry.

    The original complaint is still valid — genuinely stack-specific rules do reach the
    wrong repo — and fixing it needs applicability recorded separately from provenance.
    """
    # ARRANGE — a portable lesson that happens to carry the stack it was found in, and a
    # purely subject-tagged one. Same words, so only the filter can separate them.
    core.record(store, type="Rule", title="in-memory rate limiters weaken across instances",
                scope="org", tags="dotnet,security", body="pattern discipline")
    core.record(store, type="Rule", title="rate limits belong on the expensive endpoints",
                scope="org", tags="security", body="pattern discipline")

    # ACT — a repo that wants `security` but does no .NET
    res = check_floor(store, repo="okl", task="rate limiters pattern discipline",
                     interests=["python", "security"])
    titles = [r["title"] for r in res["rules"]]

    # ASSERT (1) — the portable lesson arrives despite its foreign stack tag. This is the
    # assertion the reverted change broke, and the one the eval caught.
    assert any("in-memory rate limiters" in t for t in titles), \
        f"a portable rule was hidden by its provenance tag: {titles}"

    # ASSERT (2) — and the purely subject-tagged rule still arrives
    assert any("expensive endpoints" in t for t in titles), titles

    # ASSERT (3) — declaring no interests still disables filtering entirely
    assert len(check_floor(store, repo="x", task="rate limiters pattern discipline",
                          interests=None)["rules"]) == 2


def test_client_resolves_the_shared_layer_from_the_environment(tmp_path, monkeypatch):
    """OKL_SERVICE_URL and OKL_TOKEN work with no config file and no `okl connect`.

    The CI verifier okl ships to consumers used to run `okl connect --token`, which wrote
    the bearer token into .okl/config.json on the runner. That step was removed on the
    strength of reading the client and concluding it reads both variables from the
    environment — a claim nothing checked. If it were wrong, every consumer's CI would
    quietly verify against its local store instead of the shared layer and still pass,
    which is the silent-degradation failure this project exists to prevent.

    Found by the architecture reviewer on its first real run, flagging the removal as
    assert-from-memory.
    """
    from okl.client import Client

    # ARRANGE — an empty directory: no .okl/config.json anywhere, so the environment is
    # the only possible source for either value
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OKL_SERVICE_URL", "https://okl.internal")
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    client = Client()

    # ASSERT (1) — the URL is picked up, so the client is in remote mode with no config
    assert client.configured is True
    assert client.mode == "remote"
    assert client._remote_url("/check") == "https://okl.internal/check"

    # ASSERT (2) — the token reaches the Authorization header. Both verbs, because the
    # token used to go on POSTs only and every GET 401-ed against a private deployment.
    for req in (_req.Request("https://okl.internal/check", data=b"{}"),
                _req.Request("https://okl.internal/nodes")):
        client._authorize(req)
        assert req.get_header("Authorization") == "Bearer s3cret"

    # ASSERT (3) — and a config-file token still works when the env var is absent, since
    # that is the laptop path `okl connect --token` writes
    monkeypatch.delenv("OKL_TOKEN", raising=False)
    from_config = Client(config={"service_url": "https://okl.internal", "token": "from-file"})
    req = _req.Request("https://okl.internal/nodes")
    from_config._authorize(req)
    assert req.get_header("Authorization") == "Bearer from-file"


def test_applies_to_excludes_where_tags_must_not(store):
    """`applies_to` is the only exclusive filter, and unset means everywhere.

    Two records can be tagged identically — both `dotnet` — while one is a universal truth
    about distributed state and the other is about one framework's pipeline. Tags cannot
    tell them apart, because a stack tag records where a lesson was FOUND. Filtering on
    that hid 35 of 172 records and caused a measured regression (REPORT.md §4d).

    `applies_to` is a judgment made when recording, which is why it is allowed to exclude.
    Its default of None is the safety property: a store that has never used the field
    behaves exactly as it did before, so introducing it cannot regress retrieval.
    """
    # ARRANGE — a portable lesson found in .NET, and a genuinely .NET-only one. Same tags
    # as far as any tag-based filter can see; same words, so ranking cannot separate them.
    core.record(store, type="Rule", title="rate limiters weaken across instances",
                scope="org", tags="security,dotnet", body="pipeline discipline")
    core.record(store, type="Rule", title="wolverine pipeline order is load-bearing",
                scope="org", tags="dotnet,messaging", body="pipeline discipline",
                applies_to="dotnet")
    q = "rate limiters wolverine pipeline discipline"
    titles = lambda res: [r["title"] for r in res["rules"]]  # noqa: E731

    # ASSERT (1) — the portable lesson reaches a repo that does no .NET. This is the
    # assertion the reverted stack filter broke, and the one the A/B caught.
    py = titles(check_floor(store, repo="okl", task=q, interests=["python", "security", "messaging"]))
    assert any("rate limiters" in t for t in py), py

    # ASSERT (2) — the framework-specific one does not
    assert not any("wolverine" in t for t in py), py

    # ASSERT (3) — but it does reach a repo that declares that stack
    dn = titles(check_floor(store, repo="svc", task=q, interests=["dotnet", "messaging"]))
    assert any("wolverine" in t for t in dn), dn

    # ASSERT (4) — THE SAFETY PROPERTY: with no interests declared nothing is excluded,
    # so a repo that has not opted into filtering is unaffected by any curation.
    assert len(titles(check_floor(store, repo="any", task=q, interests=None))) == 2

    # ASSERT (5) — the two filters compose and do not override each other. An explicit
    # `applies_to="any"` says "valid everywhere"; it does NOT force a record past the tag
    # filter, because tags answer a different question ("is this repo interested in the
    # subject"). A record must satisfy both, and the first draft of this test conflated
    # them — asserting a dotnet-only-tagged record should reach a python-only repo.
    core.record(store, type="Rule", title="explicitly portable pipeline lesson", scope="org",
                tags="dotnet,security", body="pipeline discipline", applies_to="any")
    shared = titles(check_floor(store, repo="okl", task=q, interests=["python", "security"]))
    assert any("explicitly portable" in t for t in shared), shared
    # and with no shared subject, the tag filter still excludes it
    assert not any("explicitly portable" in t
                   for t in titles(check_floor(store, repo="okl", task=q, interests=["python"])))


def test_applies_to_rejects_a_value_that_is_not_a_stack(store):
    """applies_to names stacks, not subjects — a typo must fail loudly at write time.

    `applies_to="security"` would read as sensible and silently exclude the record from
    every repo, since no repo declares a *stack* called security. A closed vocabulary
    checked at write time is the difference between a typo and a record nobody ever sees.
    """
    with pytest.raises(ValueError) as e:
        core.record(store, type="Rule", title="t", scope="org", applies_to="security")
    assert "applies_to must name stacks" in str(e.value)


def test_tags_are_searchable_but_never_outrank_content(store):
    """A tag can raise an on-subject record; it must not let a bare label beat real content.

    Tags were curated, validated, and invisible to retrieval: the index covered title, body,
    symptom and fix, so a tag could get a record EXCLUDED by the interest filter and never
    help it be FOUND. A task saying "run a security review" surfaced 2 of 12 security-tagged
    records; the same store with tags indexed surfaces 6.

    The weight is the whole risk. Tags is a one-or-two-word field and BM25 normalises by
    length, so an unweighted tag column would let a bare label outrank a record whose title
    and body are actually about the subject. It ships at 1.0 against title's 8.0 — additive,
    never dominant. Additive is also why this is safe in a way REPORT §4d was not: ranking
    can promote the wrong record, but it cannot hide a load-bearing one.
    """
    # ARRANGE — two records. One is ABOUT messaging in its content; the other merely
    # carries the tag and is about something else entirely.
    content = core.record(store, type="Rule", scope="org",
                          title="Messaging transport retries are idempotent",
                          body="Every messaging consumer must tolerate redelivery.",
                          symptom="a duplicate message applies an effect twice")
    tagged = core.record(store, type="Rule", scope="org", tags="messaging",
                         title="Prefer keyset pagination for deep offsets",
                         symptom="deep OFFSET scans get slower as the table grows")

    hits = [n.id for n in store.search("messaging", limit=10)]

    # ASSERT (1) — the tag made the second record findable at all. This is the whole point:
    # before indexing, nothing in its text mentioned messaging and it was unreachable.
    assert tagged in hits, "a tagged record must be findable by its subject"

    # ASSERT (2) — and it did NOT overtake the record that is genuinely about the subject.
    # If this flips, the weight is too high and a bare label is beating real content.
    assert hits.index(content) < hits.index(tagged), (
        "a tag match must not outrank a record whose title and body are about the subject")

    # ASSERT (2b) — the same guarantee on the corpus shape that actually breaks weights.
    # FTS5 normalises by the length of the whole row, so a record about the subject with a
    # long body fell to #6, behind five unrelated records that only carried the tag. The
    # two-record case above uses a short body and never saw it (found in review, not by
    # this suite). Content matches must outrank tag-only matches however long the body is.
    s2 = Store("sqlite:///:memory:")
    long_body = "Every messaging consumer must tolerate redelivery." + (
        " Routine operational detail about retries, backoff, paging and limits." * 60)
    about = core.record(s2, type="Rule", scope="org", body=long_body,
                        title="Messaging transport retries are idempotent")
    labelled = [core.record(s2, type="Rule", scope="org", tags="messaging",
                            title=f"Unrelated rule {i} about pagination") for i in range(5)]
    ranked = [n.id for n in s2.search("messaging", limit=10)]
    assert ranked[0] == about, (
        f"a {len(long_body)}-char record about messaging ranked #{ranked.index(about) + 1}, "
        "behind tag-only records")
    assert all(i in ranked for i in labelled), "tag-only records must still be findable"

    # ASSERT (3) — the weight itself, bounded from BOTH sides. The two assertions above
    # cannot do this: FTS5 MATCH finds by presence and bm25 weights only ORDER, so setting
    # the tags weight to 0.0 leaves the record findable and both assertions green while the
    # feature is silently off. Verified by setting it to 0.0 and watching them pass.
    # The weights are written once, in the index's column order, and the ranking is built from them
    # (they were a literal in the SQL, which this read out of the source, until #125 gave the
    # search without FTS5 the same weights).
    from okl import store as store_module
    assert list(store_module._FTS_WEIGHTS) == [c.split()[0] for c in store_module._FTS_COLS.split(", ")]
    _id_w, title_w, _body_w, symptom_w, fix_w, tags_w, aliases_w, triggers_w = store_module._FTS_WEIGHTS.values()
    assert triggers_w == store_module.TRIGGERS_WEIGHT and _id_w == 0
    assert aliases_w == symptom_w, "aliases are indexed with the symptom, at its weight (#258)"
    assert 0 < triggers_w <= title_w, "triggers rank, and never above a title match (#291)"
    assert tags_w > 0, "a zero weight indexes tags and then ignores them when ranking"
    assert tags_w <= fix_w, "tags is a two-word field; weight it below the prose fields"
    assert tags_w * 4 <= title_w, "a tag must stay well under a title match"


def test_postgres_tsvector_covers_tags_and_migrates_its_index():
    """Backend parity: whatever SQLite indexes, the Postgres tsvector indexes too.

    The two backends satisfied the same signature while ranking differently once before —
    SQLite ran BM25 and Postgres ran an unranked substring match, so promoting a store to
    Postgres silently degraded every result. Signature parity is not quality parity, so
    each field added to one index gets asserted in the other.
    """
    from okl.store import _PG_TSV

    # ASSERT (1) — tags are in the vector, at D: the lowest weight Postgres offers, which
    # is the tsvector counterpart of the 1.0 the FTS5 path gives the same column.
    assert "tags" in _PG_TSV, "tags must be in the Postgres tsvector, as in FTS5"
    assert "'D'" in _PG_TSV, "tags belong at the lowest weight, not alongside title"
    # commas are separators, not tokens — same normalisation as the FTS5 insert
    assert "replace(coalesce(tags,''), ',', ' ')" in _PG_TSV

    # ASSERT (2) — the GIN index migration actually RUNS and rebuilds a stale index. This
    # used to grep the source between two markers for the column names, which passes as
    # long as the words appear anywhere in that slice — including in a comment. It is
    # exercised now against a fake connection whose existing index predates tags joining
    # the vector: symptom and fix present, tags absent.
    from okl.store import _PostgresBackend

    class _Cur:
        def __init__(self, indexdef):
            self.indexdef, self.calls = indexdef, []
        def execute(self, sql, params=None):
            self.calls.append(" ".join(sql.split()))
        def fetchone(self):
            return (self.indexdef,) if self.indexdef else None
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _Conn:
        def __init__(self, indexdef): self.cur = _Cur(indexdef)
        def cursor(self): return self.cur

    def migrate(indexdef):
        b = _PostgresBackend.__new__(_PostgresBackend)   # bypass __init__: no psycopg here
        b.conn = _Conn(indexdef)
        b.init_schema()
        return b.conn.cur.calls

    stale = migrate("CREATE INDEX node_tsv_idx ON node USING gin "
                    "((setweight(to_tsvector(title),'A') || to_tsvector(symptom) || to_tsvector(fix)))")
    assert "DROP INDEX node_tsv_idx" in stale, "an index built before tags joined must be rebuilt"
    create = next(i for i, c in enumerate(stale) if c.startswith("CREATE INDEX IF NOT EXISTS node_tsv_idx"))
    assert stale.index("DROP INDEX node_tsv_idx") < create, "drop the stale index before recreating"

    # ...and a current index is left alone: rebuilding a GIN index on every open is its own
    # failure, just a slower one.
    current = migrate(f"CREATE INDEX node_tsv_idx ON node USING gin (({_PG_TSV}))")
    assert "DROP INDEX node_tsv_idx" not in current


def test_search_scope_refuses_a_non_scope_and_resolves_the_repo_shorthand(tmp_path, monkeypatch, capsys):
    """A mistyped --scope is refused; 'repo' resolves; an unknown repo warns but still runs.

    `--scope repo` is the obvious guess and used to return an empty list and exit 0, because
    the stored form is `repo:<name>`. That reads as "this repo has learned nothing" when it
    means "you typed the scope wrong" — the same silence-as-safety failure `check` already
    refuses to make about an empty store, in the command right next to it.

    The three cases are deliberately graded. A non-scope is a refusal (exit 2, the CLI's
    "this did not run"). A well-formed scope naming an unknown repo only WARNS, because a
    fresh repo legitimately has no records and refusing would block a valid query.
    """
    import argparse
    import subprocess
    import sys as _sys

    from okl.cli.lessons import cmd_search
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    # ...and the database URL. The CLI honours it now, so a developer or CI job that
    # exports it would point this test's subprocesses at their own store instead.
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    # Set up through the shipped CLI rather than hand-built Namespaces: a Namespace that
    # happens to omit a field the command reads fails as an AttributeError, which tests the
    # test rather than the behaviour.
    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True)
    okl = [_sys.executable, "-m", "okl"]
    subprocess.run([*okl, "init", "--repo", "acme"], cwd=tmp_path, check=True,
                   capture_output=True)
    subprocess.run([*okl, "record", "--type", "Rule", "--scope", "repo", "--repo", "acme",
                    "--title", "Handlers validate their input",
                    "--symptom", "unvalidated input reaches a handler",
                    "--fix", "validate at the edge"], cwd=tmp_path, check=True,
                   capture_output=True)

    def search(scope):
        return cmd_search(argparse.Namespace(query="handlers", scope=scope, type=None,
                                             limit=10, format="text"))

    # ASSERT (1) — a string that is not a scope at all is REFUSED, not silently empty.
    assert search("nonsense") == 2
    assert "REFUSING" in capsys.readouterr().err

    # ASSERT (2) — 'repo' resolves to the configured repo, so nobody has to know the name.
    assert search("repo") == 0
    assert "Handlers validate their input" in capsys.readouterr().out

    # ASSERT (3) — a well-formed scope for a repo the store has never seen still RUNS
    # (exit 0), but says so, naming what the store does know.
    assert search("repo:notarepo") == 0
    err = capsys.readouterr().err
    assert "no record anywhere carries scope" in err
    assert "repo:acme" in err, "the warning must name the scopes that do exist"


def test_pipeline_diagram_is_current():
    """The committed retrieval diagram must be what the generator produces right now.

    gates/check-diagram-pairs.sh proves a render EXISTS and says so plainly: "it does NOT
    prove the render matches the source; re-rendering after a source edit stays human."
    A generated diagram closes that gap — regenerate and diff.

    This exists because the hand-drawn first draft of this diagram was wrong twice within
    the hour: its record count went stale in ten minutes, and two of its stage counts were
    transcribed backwards from a measurement that had answered a different question.
    """
    import subprocess
    import sys
    import tempfile

    root = Path(__file__).resolve().parents[1]
    svg = root / "docs" / "okl-retrieval-pipeline.svg"
    assert svg.exists(), "the render is missing; run docs/render_pipeline_diagram.py"

    # ARRANGE / ACT — regenerate to a scratch path, never over the committed file: a test
    # that repairs what it is checking always passes and detects nothing.
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "regen.svg"
        r = subprocess.run([sys.executable, str(root / "docs" / "render_pipeline_diagram.py"),
                            "--out", str(out)], capture_output=True, text=True, cwd=root)
        assert r.returncode == 0, f"generator failed: {r.stderr[-400:]}"

        # ASSERT — byte-identical. The generator traces a store seeded from committed files,
        # so this is reproducible on any checkout; tracing the developer's own .okl store
        # would make it pass only on the machine that last rendered it.
        assert out.read_text() == svg.read_text(), (
            "docs/okl-retrieval-pipeline.svg is stale — the pipeline changed and the diagram "
            "did not. Re-run: python3 docs/render_pipeline_diagram.py")


def test_hybrid_pipeline_diagram_is_current():
    """The committed hybrid render (docs/okl-retrieval-pipeline-hybrid.svg) is what the generator
    produces with the semantic arm on. It needs the embedding model in the local cache, so a
    machine without it skips rather than fails; CI has no model and skips."""
    import subprocess
    import sys
    import tempfile

    from okl import semantic
    try:
        semantic.load_model(offline=True)
    except semantic.SemanticUnavailableError as e:
        pytest.skip(f"no cached embedding model here: {e}")
    root = Path(__file__).resolve().parents[1]
    svg = root / "docs" / "okl-retrieval-pipeline-hybrid.svg"
    assert svg.exists(), "the render is missing; run docs/render_pipeline_diagram.py --hybrid linear"
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "regen.svg"
        r = subprocess.run([sys.executable, str(root / "docs" / "render_pipeline_diagram.py"),
                            "--hybrid", "linear", "--out", str(out)], capture_output=True, text=True, cwd=root)
        assert r.returncode == 0, f"generator failed: {r.stderr[-400:]}"
        assert out.read_text() == svg.read_text(), (
            "docs/okl-retrieval-pipeline-hybrid.svg is stale; re-run: "
            "python3 docs/render_pipeline_diagram.py --hybrid linear")


def test_the_hybrid_diagram_layout_fits_without_the_model():
    """CI has no embedding model, so the hybrid freshness test skips there, and the hybrid
    render ran its title, subtitle and stage 6 heading off the page with nothing to say so.
    render() refuses a line that does not fit; this draws the hybrid stages from the default
    trace and the hybrid render's own counts, so CI runs that refusal on the hybrid layout."""
    import importlib.util
    import re
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("render_pipeline_diagram",
                                                  root / "docs" / "render_pipeline_diagram.py")
    r = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r)
    # The hybrid render's own counts, so each bar is drawn against the candidates it was counted
    # from: the default trace fetched 36, and 108 of those ran a bar three tracks long (review on #311).
    counts = {"fetched": 141, "lexical": 108, "nearest": 108, "semantic_only": 33, "widened": 3,
              "after_scope": 124, "dropped_scope": 17, "after_applies": 108, "dropped_applies": 16,
              "after_tags": 78, "dropped_tags": 30, "after_floor": 16, "weak": 62, "retired": 0,
              "delivered": 12, "trimmed": 4, "by_meaning": 0}
    d = {**r.trace(), **counts, "hybrid": "linear", "decision": "floor", "cap": 12, "line": 0.4, "dim": 512}
    svg = r.render(d)
    assert "with the semantic arm on" in svg and "a cosine &gt;= 0.40" in svg
    ends = [float(x) + float(w) for x, w in re.findall(r'<rect x="([\d.]+)" y="[\d.]+" width="([\d.]+)"', svg)]
    assert len(ends) > 30 and max(ends) <= r.W - r.PAD
    with pytest.raises(SystemExit, match="ABORT: a bar's kept and dropped shares"):
        r.render({**d, "lexical": 3 * d["fetched"]})
    # The refusal itself: a heading longer than its card aborts, never clips.
    with pytest.raises(SystemExit, match="ABORT: the title"):
        r._fit("How an okl briefing gets built " * 3, 27, r.W - 2 * r.PAD, "bold", "the title")


def test_naming_a_store_by_env_var_configures_both_reads_and_writes(tmp_path, monkeypatch):
    """`record` and `check` must agree on whether a store has been configured.

    Honouring OKL_DATABASE_URL in the store resolver, without teaching `configured` about
    it, made the two commands disagree: `record` wrote happily while `check` refused as
    unconfigured. You could write to a store you were denied a read from.

    Widening the gate is safe because the failure it was written for is caught downstream —
    `core.check` reports an empty store as EMPTY rather than clean. What it still has to
    protect is the bare directory, where reading would create a database as a side effect
    of asking a question.
    """
    import subprocess
    import sys

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    # ...and the database URL. The CLI honours it now, so a developer or CI job that
    # exports it would point this test's subprocesses at their own store instead.
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True)
    okl = [sys.executable, "-m", "okl"]
    db = tmp_path / "named.db"

    def run(args, url):
        env = {**os.environ, "OKL_DATABASE_URL": url} if url else {
            k: v for k, v in os.environ.items() if k != "OKL_DATABASE_URL"}
        return subprocess.run([*okl, *args], cwd=tmp_path, capture_output=True,
                              text=True, env=env)

    url = f"sqlite:///{db}"
    # ARRANGE / ACT — write to the store the operator named.
    # --fix matters: `--format actions` renders only ROUTED actions, and a Rule routes
    # only when it carries a fix. Without one the record is stored and retrieved and the
    # actions view is still empty, which looks exactly like a configuration failure.
    w = run(["record", "--type", "Rule", "--scope", "org", "--title", "Validate at the edge",
             "--symptom", "unvalidated input reaches a handler",
             "--fix", "validate at the transport edge, never in the handler"], url)
    assert w.returncode == 0, w.stderr[-300:]

    # ASSERT (1) — and read back from it. Before this, the same env var that accepted the
    # write made the read refuse.
    r = run(["check", "--task", "handle unvalidated input", "--format", "actions"], url)
    assert r.returncode == 0, r.stderr[-300:]
    assert "NOT CONFIGURED" not in r.stderr
    assert "Validate at the edge" in r.stdout

    # ASSERT (2) — a bare directory, nothing named, still refuses AND creates nothing.
    # Reading must never bring a store into existence as a side effect of being asked.
    bare = run(["check", "--task", "anything"], None)
    assert "NOT CONFIGURED" in bare.stderr
    assert not list(tmp_path.glob("okl.db")), "a refused read must not create a store"

def test_a_store_can_declare_its_own_tags_and_still_reject_typos(store):
    """The vocabulary is closed per store, not fixed in the package.

    KNOWN_TAGS shipped as the whole vocabulary, so a Go, Rust or PowerShell team could not
    file a lesson under its own language without forking okl. Everything else in the tool
    is language-agnostic — drift asks git about path globs, verification runs whatever
    command you give it, the store holds text — and this was the single thing that was not.

    The point of a closed vocabulary is catching the typo that files a record where nobody
    looks. Closed-PER-STORE keeps that: a declared tag works, an undeclared one does not,
    and the near-miss of a declared tag is still refused.
    """
    # ASSERT (1) — the blocker, before anything is declared.
    with pytest.raises(ValueError, match="unknown tag"):
        core.record(store, type="Rule", title="Prefer ? over unwrap", scope="org", tags="rust")

    # ACT — declare it the way a team would. A Vocabulary node's title IS the tag.
    core.record(store, type="Vocabulary", scope="org", title="rust",
                body="Rust services. Declared so this org can file its own language canon.")

    # ASSERT (2) — now it records, and round-trips.
    nid = core.record(store, type="Rule", title="Prefer ? over unwrap in handlers",
                      scope="org", tags="rust", symptom="unwrap() panics the worker")
    assert store.get_node(nid).tags == "rust"

    # ASSERT (3) — still closed. A near-miss of the tag just declared is refused, which is
    # the whole reason the vocabulary is controlled rather than free text.
    with pytest.raises(ValueError, match="unknown tag"):
        core.record(store, type="Rule", title="x", scope="org", tags="rustt")

    # ASSERT (4) — declaring a tag cannot require the tag it declares. A Vocabulary node is
    # validated against the package floor only, or the first declaration in a fresh store
    # would be unwritable.
    core.record(store, type="Vocabulary", scope="org", title="powershell",
                body="Windows automation.")
    assert "powershell" in store.declared_tags()


def test_a_bundled_pack_fits_only_the_stack_it_is_about():
    """One shared subject must not make a stack-specific pack look like a fit.

    The .NET packs carry `security` on a handful of records. Matching on any shared tag
    recommended 109 .NET records to a repo that had declared `react, security` — REPORT
    §4d's mistake of reading a label on some records as a verdict on the whole, made at
    import time, where a pack arrives all at once.
    """
    from okl.cli.packs import _pack_fits

    # A stack pack fits only a repo that declared that stack, however many subjects match.
    assert not _pack_fits({"dotnet", "security", "messaging"}, {"react", "security"})
    assert _pack_fits({"react", "security"}, {"react", "security"})
    assert _pack_fits({"dotnet", "security"}, {"dotnet"})
    # A pack about no stack still fits on a shared subject.
    assert _pack_fits({"method", "eval-integrity"}, {"eval-integrity"})
    assert not _pack_fits({"method"}, {"security"})


def test_empty_store_guidance_is_tailored_and_reaches_the_person_not_the_agent(tmp_path, monkeypatch):
    """#27: an empty store is named at init, with the next steps that fit THIS repo.

    Four properties, each of which a plainer version got wrong or would:
      1. the packs named are the ones matching the repo's declared stack, not every pack
         that happens to share a subject;
      2. /seed-from-codebase is named only where it is installed, since it exists only
         after `okl scaffold`;
      3. under `check` the guidance goes to stderr — stdout is what the UserPromptSubmit
         hook hands the agent, and setup advice is for the person;
      4. a populated store, or a store owned by a shared service, gets no guidance at all.
    """
    import subprocess
    import sys

    monkeypatch.chdir(tmp_path)
    # Driven through the real CLI, so the process must not inherit a store the developer
    # pointed at: the CLI honours both variables, and either would redirect every call.
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    subprocess.run(["git", "init", "-q", "."], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    # 1. Tailored to the declared stack.
    out = okl("init", "--repo", "r", "--interests", "react,security", "--no-seed").stdout
    assert "store is empty" in out
    assert "react-defects.json" in out and "frontend-canon.json" in out
    assert "dotnet" not in out, "a React repo must not be pointed at the .NET packs"

    # 2. Not scaffolded yet, so the agent command is offered as something to install.
    assert "`okl scaffold .` adds /seed-from-codebase" in out

    # 3. `check` on the empty store: guidance on stderr only; json stays clean.
    chk = okl("check", "--task", "add an endpoint", "--format", "agent")
    assert "store is empty" in chk.stderr
    assert "store is empty" not in chk.stdout, "setup advice must not enter the agent's context"
    js = okl("check", "--task", "add an endpoint", "--format", "json")
    assert "store is empty" not in js.stdout + js.stderr

    # 2 again. Once scaffolded, the command is named directly as something to run.
    okl("scaffold", ".")
    assert "ask your agent to run /seed-from-codebase" in okl("init", "--repo", "r", "--no-seed").stdout

    # 5. From a subdirectory the command is still found. okl locates its config by walking
    # up, so `check` runs from anywhere in the repo; a cwd-relative lookup missed the
    # command installed at the root and advised `okl scaffold .`, which would have stamped
    # the kit into the subdirectory. Found in review.
    (tmp_path / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "src" / "deep")
    sub = okl("check", "--task", "add an endpoint", "--format", "agent")
    assert "ask your agent to run /seed-from-codebase" in sub.stderr
    assert "okl scaffold ." not in sub.stderr
    monkeypatch.chdir(tmp_path)

    # 4. A populated store gets nothing.
    okl("record", "--type", "Rule", "--scope", "repo", "--title", "one lesson")
    assert "store is empty" not in okl("init", "--repo", "r").stdout


def test_suggested_seed_commands_survive_a_path_with_spaces(tmp_path, monkeypatch):
    """A suggested command must be copy-pasteable. The bundled seed directory is a checkout
    or an install path, either of which can contain a space; unquoted, a copied
    `okl seed <path>` splits into two arguments. Found in review."""
    import shlex

    from okl.cli import packs as seed_packs
    from okl.client import Client

    packs = tmp_path / "my project" / "seed"
    packs.mkdir(parents=True)
    (packs / "react-defects.json").write_text(
        '{"nodes": [{"type": "Rule", "title": "t", "scope": "org", "tags": "react"}]}')
    monkeypatch.setattr(seed_packs, "_bundled_seed_dir", lambda: packs)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    # A named, empty store: the guidance reads it, and an unnamed one is refused (#117).
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{tmp_path / 'okl.db'}")

    client = Client(config={"repo": "r", "interests": ["react"]})
    line = next(ln for ln in seed_packs._empty_store_guidance(client) if "okl seed" in ln)
    args = shlex.split(line.split("(")[0])
    assert args[:2] == ["okl", "seed"] and len(args) == 3, f"split into {args}"
    assert args[2] == str(packs / "react-defects.json")


def test_drift_gate_never_reports_clean_having_checked_nothing(tmp_path, monkeypatch):
    """#21: `okl drift --gate` must distinguish "no drift" from "nothing was checked".

    It used to pass in CI on every run: the store is gitignored, so CI had none, and
    reading an unconfigured directory created an empty okl.db, found no rules in it and
    printed "OK". A required check that proves nothing is the failure this project
    exists to prevent. The exit code is the verdict under --gate: 0 ran and clean, 1 ran
    and found drift, 2 did not run.
    """
    import subprocess
    import sys
    import time

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    # 1. No store named: refused, and no database created just by asking.
    r = okl("drift", "--gate")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "NOT CONFIGURED" in r.stderr
    assert not list(tmp_path.glob("*.db")), "a refused read must not create a store"

    # 2. A store with no rule governing any file: nothing was checked, so no all-clear.
    okl("init", "--repo", "r")
    r = okl("drift", "--gate")
    assert r.returncode == 2
    assert "NOTHING CHECKED" in r.stdout
    assert "drift: OK" not in r.stdout, "an all-clear must not print when nothing was checked"
    assert okl("drift").returncode == 0, "without --gate the report is informational"

    # 3. One governed rule, verified after its file's last change: a real, counted pass.
    (tmp_path / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "a.py"], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t",
              "--files", "a.py").stdout.strip().splitlines()[-1]
    okl("verify", rid, "--run", "true", "--expect", "")
    r = okl("drift", "--gate")
    assert r.returncode == 0 and "1 rule(s) checked" in r.stdout

    # 4. The file changes after verification: drift, exit 1, as before. Committed a
    # minute in the future: git stores commit time to the second and verification to the
    # millisecond, so a commit in the same second as the stamp does not count as after it.
    # Real edits never land within a second of a verify; this test otherwise would.
    (tmp_path / "a.py").write_text("x = 2\n")
    later = {**os.environ, "GIT_COMMITTER_DATE": f"@{int(time.time()) + 60} +0000",
             "GIT_AUTHOR_DATE": f"@{int(time.time()) + 60} +0000"}
    subprocess.run([*git, "commit", "-qam", "b"], check=True, env=later)
    assert okl("drift", "--gate").returncode == 1


def test_drift_from_a_subfolder_reads_the_whole_repository(tmp_path, monkeypatch):
    """Run from a subfolder, drift ran git there: no governed path matched, and the gate said nothing
    was checked (exit 2) in a repository whose lesson had drifted. It now reads from the top of the
    repository unless --repo-dir names a folder, and a --snapshot path is named from where it runs."""
    import subprocess
    import sys
    import time

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "src/a.py"], check=True)
    subprocess.run([*git, "commit", "-qm", "a"], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    okl("init", "--repo", "r")
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t",
              "--files", "src/a.py").stdout.strip().splitlines()[-1]
    okl("verify", rid, "--run", "true", "--expect", "")
    assert okl("export", "--drift").returncode == 0
    subprocess.run(["git", "add", "okl-drift.json"], check=True)
    subprocess.run([*git, "commit", "-qm", "snapshot"], check=True)

    monkeypatch.chdir(tmp_path / "src")
    for extra in ([], ["--snapshot", "../okl-drift.json"]):
        r = okl("drift", "--gate", *extra)
        assert r.returncode == 0, (extra, r.stdout + r.stderr)
        assert "1 rule(s) checked" in r.stdout
    # --repo-dir still means the folder it names.
    assert okl("drift", "--gate", "--repo-dir", ".").returncode == 2
    # The commands reference states this default (lesson doc-claim-governs-doc-and-code).
    commands = " ".join((Path(__file__).resolve().parents[1] / "docs" / "COMMANDS.md").read_text().replace("#", "").split())
    assert "--repo-dir names the git checkout whose history it reads (default: the top of the git repository" in commands
    # With no git to ask, drift is refused (2), never a traceback's exit 1, which a gate reads as drift.
    empty = tmp_path / "no-git-here"
    empty.mkdir()
    r = subprocess.run([sys.executable, "-m", "okl", "drift", "--gate"], capture_output=True, text=True,
                       env={**os.environ, "PATH": str(empty)})
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Traceback" not in r.stderr

    (tmp_path / "src" / "a.py").write_text("x = 2\n")
    later = {**os.environ, "GIT_COMMITTER_DATE": f"@{int(time.time()) + 60} +0000",
             "GIT_AUTHOR_DATE": f"@{int(time.time()) + 60} +0000"}
    subprocess.run([*git, "commit", "-qam", "b"], check=True, env=later)
    for extra in ([], ["--snapshot", "../okl-drift.json"]):
        assert okl("drift", "--gate", *extra).returncode == 1, extra


def test_drift_snapshot_gives_ci_a_store_it_cannot_clear_by_hand(tmp_path, monkeypatch):
    """#36: CI has no store, so drift checked nothing. A committed snapshot is its store.

    Seeding the rules in CI would have been a false all-clear -- record() stamps
    verified_at fresh, so nothing could drift. The snapshot is read as it was exported,
    from the COMMITTED copy only, and a timestamp that does not match its `okl verify`
    evidence refuses the run rather than clearing a rule.
    """
    import json
    import shutil
    import subprocess
    import sys
    import time

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    def commit(msg, *paths, env=None):
        subprocess.run(["git", "add", *paths], check=True)
        subprocess.run([*git, "commit", "-qm", msg], check=True, env=env)

    (tmp_path / "a.py").write_text("x = 1\n"); commit("a", "a.py")
    okl("init", "--repo", "r", "--ci")
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t", "--body",
              "a lesson body", "--files", "a.py").stdout.strip().splitlines()[-1]
    snap_file = tmp_path / "okl-drift.json"
    other = okl("record", "--type", "Rule", "--scope", "repo", "--title", "no files").stdout.strip().splitlines()[-1]
    okl("verify", other, "--run", "true", "--expect", "")
    assert not snap_file.exists(), "a lesson without files must not create a (zero-rule) snapshot"
    okl("verify", rid, "--run", "true", "--expect", "")
    assert snap_file.exists(), "the first verify of a lesson that governs files creates the snapshot"

    # 1. Export: the rules drift reads, without their lessons.
    assert okl("export", "--drift").returncode == 0
    snap = json.loads(snap_file.read_text())
    assert [r["id"] for r in snap["rules"]] == [rid]
    assert "a lesson body" not in snap_file.read_text()

    # 2. An uncommitted snapshot is not evidence: a gate reads committed files only.
    r = okl("drift", "--gate", "--snapshot", "okl-drift.json")
    assert r.returncode == 2 and "not committed" in r.stderr
    commit("snapshot", "okl-drift.json")

    # 3. Re-verifying refreshes the snapshot in place, so CI sees it once committed.
    time.sleep(1.1)
    assert "refreshed" in okl("verify", rid, "--run", "true", "--expect", "").stdout
    assert json.loads(snap_file.read_text())["rules"][0]["verified_at"] > snap["rules"][0]["verified_at"]
    commit("reverified", "okl-drift.json")

    # 4. CI: no store at all, only the committed snapshot. A real, counted pass.
    shutil.rmtree(tmp_path / ".okl")
    r = okl("drift", "--gate", "--snapshot", "okl-drift.json")
    assert r.returncode == 0 and "1 rule(s) checked" in r.stdout, r.stdout + r.stderr

    # 5. The governed file changes after verification: drift, from the snapshot alone.
    # (A minute ahead: git stores commit time to the second -- see the #21 test.)
    later = {**os.environ, "GIT_COMMITTER_DATE": f"@{int(time.time()) + 60} +0000",
             "GIT_AUTHOR_DATE": f"@{int(time.time()) + 60} +0000"}
    (tmp_path / "a.py").write_text("x = 2\n"); commit("b", "a.py", env=later)
    r = okl("drift", "--gate", "--snapshot", "okl-drift.json")
    assert r.returncode == 1
    assert "okl record --verified" not in r.stdout, "drift must not advise clearing by assertion"

    # 6. Clearing it by editing the timestamp: the working-tree edit is not read at all...
    forged = json.loads(snap_file.read_text())
    forged["rules"][0]["verified_at"] = (int(time.time()) + 3600) * 1000
    snap_file.write_text(json.dumps(forged))
    assert okl("drift", "--gate", "--snapshot", "okl-drift.json").returncode == 1
    # ...and once committed, it no longer matches its evidence stamp, so the run refuses.
    commit("forged", "okl-drift.json")
    r = okl("drift", "--gate", "--snapshot", "okl-drift.json")
    assert r.returncode == 2 and "does not match the evidence stamp" in r.stderr


def test_a_snapshot_refresh_refuses_to_drop_rules_this_store_does_not_hold(tmp_path, monkeypatch):
    """#213: the store is per clone, so a teammate's verify rewrote okl-drift.json from a store
    without the other clone's rules, and they left CI's gate with no warning. The committed
    snapshot is the reference: a rule it holds that this store does not is refused, named,
    and goes only when asked."""
    import subprocess
    import sys
    monkeypatch.chdir(tmp_path)
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL"):
        monkeypatch.delenv(k, raising=False)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    def commit(msg, *paths):
        subprocess.run(["git", "add", *paths], check=True)
        subprocess.run([*git, "commit", "-qm", msg], check=True)

    (tmp_path / "a.py").write_text("x = 1\n"); commit("a", "a.py")
    okl("init", "--repo", "r", "--ci")
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "t", "--files", "a.py").stdout.strip().splitlines()[-1]
    assert okl("verify", rid, "--run", "true", "--expect", "").returncode == 0
    snap_file = tmp_path / "okl-drift.json"
    snap = json.loads(snap_file.read_text())
    snap["rules"].append({**snap["rules"][0], "id": "teammates-rule"})   # only the other clone's store has it
    snap_file.write_text(json.dumps(snap)); commit("snapshot", "okl-drift.json")

    # ACT / ASSERT — export refuses and names the rule; the file is left as it was.
    r = okl("export", "--drift")
    assert r.returncode == 2 and "teammates-rule" in r.stderr and "--allow-shrink" in r.stderr
    assert "teammates-rule" in snap_file.read_text()
    # A verify still passes; it says the snapshot was not refreshed, and why.
    r = okl("verify", rid, "--run", "true", "--expect", "")
    assert r.returncode == 0 and "NOT refreshed" in r.stderr and "teammates-rule" in r.stderr
    # Asked for, the rule leaves the gate.
    assert okl("export", "--drift", "--allow-shrink").returncode == 0
    assert "teammates-rule" not in snap_file.read_text()


def test_a_snapshot_that_cannot_be_read_is_refused_not_read_as_none(tmp_path, monkeypatch):
    """Review on #310: an unreadable committed snapshot read as no snapshot, so a refresh
    from a partial store replaced it with no guard at all. Only an absent one is none."""
    import subprocess

    import pytest as _pytest

    from okl.cli.verification import SnapshotShrinkError, _committed_snapshot
    monkeypatch.chdir(tmp_path)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    snap = tmp_path / "okl-drift.json"
    assert _committed_snapshot(snap) == (None, False)              # none anywhere, no commits yet
    snap.write_text('{"repo": "r", "rules": []}')
    # On disk, not committed: read for the shrink check, but not HEAD's, so a refresh keeps
    # no entry from it for a lesson last verified on another branch (#378)
    assert _committed_snapshot(snap) == ({"repo": "r", "rules": []}, False)
    subprocess.run(["git", "add", "okl-drift.json"], check=True)
    subprocess.run([*git, "commit", "-qm", "snapshot"], check=True)
    snap.write_text('{"repo": "r", "rules": [{"id": "on-disk-only"}]}')
    assert _committed_snapshot(snap) == ({"repo": "r", "rules": []}, True)   # HEAD's, not the disk's
    snap.write_text("{ not json")
    subprocess.run(["git", "add", "okl-drift.json"], check=True)
    subprocess.run([*git, "commit", "-qm", "broken"], check=True)
    snap.write_text('{"repo": "r", "rules": []}')                  # disk fixed, the commit is not
    with _pytest.raises(SnapshotShrinkError, match="not valid JSON"):
        _committed_snapshot(snap)
    # A rule with no id would have crashed the comparison after the stamp was recorded.
    snap.write_text('{"repo": "r", "rules": [null]}')
    subprocess.run([*git, "commit", "-qam", "null rule"], check=True)
    with _pytest.raises(SnapshotShrinkError, match="each rule needs an id"):
        _committed_snapshot(snap)


def test_the_gate_reads_the_committed_snapshot_as_utf8_in_any_locale(tmp_path):
    """Review on #310: the snapshot is written as UTF-8, and the gate decoded git's output in
    the locale's encoding, so under a Latin-1 locale a governed `café.py` read as `cafÃ©.py`
    and the gate skipped that rule."""
    import subprocess
    import sys
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "okl-drift.json").write_text(json.dumps(
        {"format": "okl-drift-snapshot/1", "repo": "r", "rules": [{"id": "x", "files": "café.py"}]}, ensure_ascii=False),
        encoding="utf-8")
    subprocess.run([*git, "-C", str(tmp_path), "add", "okl-drift.json"], check=True)
    subprocess.run([*git, "-C", str(tmp_path), "commit", "-qm", "s"], check=True)
    code = ("from okl import drift; import sys; "
            "print(ascii(drift.read_committed_snapshot('okl-drift.json', sys.argv[1])['rules'][0]['files']))")
    env = {**os.environ, "LC_ALL": "en_US.ISO8859-15", "LANG": "en_US.ISO8859-15", "PYTHONUTF8": "0"}
    r = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == ascii("café.py"), (r.stdout, r.stderr)


def test_the_shrink_guard_reads_the_repo_and_the_rules_the_store_holds():
    """A rule this store holds may leave the snapshot (retired, or no longer governing files);
    one it does not hold, or a snapshot written for another repo, is refused (#213). The second
    is how a worktree without .okl/config.json wrote one named after its folder."""
    from okl.cli.verification import _shrink_problem
    old = {"repo": "okl", "rules": [{"id": "a"}, {"id": "b"}]}
    assert _shrink_problem(None, {"repo": "okl", "rules": []}, set()) is None
    assert _shrink_problem(old, {"repo": "okl", "rules": [{"id": "a"}]}, {"a", "b"}) is None
    assert "1 rule(s) this store does not hold: b" in _shrink_problem(old, {"repo": "okl", "rules": [{"id": "a"}]}, {"a"})
    assert "'wt-two-tiers'" in _shrink_problem(old, {"repo": "wt-two-tiers", "rules": old["rules"]}, {"a", "b"})


def test_snapshot_entries_are_checked_before_they_are_trusted():
    """#37 review: a malformed snapshot must refuse (exit 2, "did not run"), not crash.

    A traceback exits 1, which under --gate reads as "drift found". And the timestamp
    window is pinned at both edges: `okl verify` stamps its evidence just before the store
    sets verified_at, so a stamp can cross a minute boundary and a service clock can
    differ -- the window allows that, and nothing further.
    """
    from okl import drift
    ok = {"id": "n1", "title": "t", "scope": "org", "files": "a.py",
          "verified_at": 1_790_000_040_000, "verified_by": "`true` exit 0 @ 2026-09-21T14:14Z"}
    stamped = 1_790_000_040_000   # 2026-09-21T14:14:00Z

    for bad in ({"format": "x", "rules": "not a list"},
                {"rules": [{**ok, "title": None}]},
                {"rules": [{k: v for k, v in ok.items() if k != "files"}]},
                {"rules": [{**ok, "verified_at": "1790000040000"}]},
                {"rules": [{**ok, "verified_at": True}]},
                {"rules": ["not an entry"]}):
        nodes, problems = drift.nodes_from_snapshot(bad)
        assert nodes == [] and problems, bad

    def window(at):
        return drift.stamp_problem({**ok, "verified_at": at}) is None
    assert window(stamped) and window(stamped + 59_999)          # the stamped minute
    assert window(stamped - 60_000) and window(stamped + 299_999)  # skew allowed
    assert not window(stamped - 60_001) and not window(stamped + 300_000)


def test_recurrence_report_counts_what_the_metric_could_not_see(store):
    """#31: the metric printed "0 recurrences ✓" while the store held three.

    It could only see recurrences of defects that had a gate attached (7 of 66 at the
    time) and never said so. And RECURS_IN is written two ways -- `new RECURS_IN original`
    and the seed packs' `defect RECURS_IN <repo>` -- of which it read only the first. The
    report counts both forms, splits armed from unarmed, and carries its coverage.
    """
    gated = core.record(store, type="Defect", title="gated defect", scope="org")
    gate = core.record(store, type="Gate", title="the gate", scope="org")
    core.link(store, gate, "CATCHES", gated)
    loose = core.record(store, type="Defect", title="ungated defect", scope="org")
    seeded = core.record(store, type="Defect", title="seed-form defect", scope="org")

    # ARRANGE — one recurrence of each kind the old query mishandled or could handle.
    again = core.record(store, type="Defect", title="it came back", scope="repo", repo="svc")
    core.link(store, again, "RECURS_IN", loose)            # node form, no gate: was invisible
    core.link(store, seeded, "RECURS_IN", "other-repo")    # seed form: was invisible
    back = core.record(store, type="Defect", title="gated one came back", scope="repo", repo="svc")
    core.link(store, back, "RECURS_IN", gated)             # node form, gated: the only one seen

    r = core.recurrence_report(store)

    # ASSERT (1) — the armed recurrence the old metric already saw is still counted.
    assert [x["defect_id"] for x in r["armed"]] == [gated]
    assert r["armed"][0]["gates"] == ["the gate"] and r["armed"][0]["recurred_in"] == "svc"
    # ASSERT (2) — both invisible ones are now reported, each attributed correctly.
    unarmed = {x["defect_id"]: x["recurred_in"] for x in r["unarmed"]}
    assert unarmed == {loose: "svc", seeded: "other-repo"}
    # ASSERT (3) — coverage travels with the number. Three defect CLASSES, one gated.
    # "it came back" and "gated one came back" are records ABOUT recurrences, not classes;
    # counting them (as the first version did) made each recurrence lower the coverage.
    assert (r["defects_with_gate"], r["defects"]) == (1, 3)

    # ASSERT (4) — a RECURS_IN aimed at something that is not a Defect is not a
    # recurrence of a defect class, and is not reported as one.
    rule = core.record(store, type="Rule", title="a rule, not a defect", scope="org")
    note = core.record(store, type="Defect", title="points at a rule", scope="repo", repo="svc")
    core.link(store, note, "RECURS_IN", rule)
    assert rule not in {x["defect_id"] for x in core.recurrence_report(store)["unarmed"]}


def test_recurrence_report_arms_only_on_a_gate_and_counts_every_class(store):
    """Review of #35: what counts as a class, and what counts as arming it.

    A defect whose RECURS_IN points at a Rule is still a defect class -- only a pointer to
    another DEFECT marks a record as a report about a recurrence. And only a Gate arms a
    defect: the seed packs have a Rule that CATCHES a defect (a testing practice), and a
    practice nobody runs mechanically is not what "recurrence after arming" measures.
    """
    rule = core.record(store, type="Rule", title="prove it with rollback tests", scope="org")
    d = core.record(store, type="Defect", title="outbox stopped being atomic", scope="org")
    core.link(store, rule, "CATCHES", d)
    odd = core.record(store, type="Defect", title="points at a rule", scope="org")
    core.link(store, odd, "RECURS_IN", rule)
    core.link(store, d, "RECURS_IN", "svc")

    r = core.recurrence_report(store)
    assert r["defects"] == 2, "a defect pointing at a non-Defect is still a class"
    assert r["defects_with_gate"] == 0, "a Rule is not a gate"
    assert [x["defect_id"] for x in r["unarmed"]] == [d] and r["armed"] == []


def test_client_recurrence_keeps_its_released_shape(tmp_path, monkeypatch):
    """`Client.recurrence()` shipped in v0.5.0 and returns flat rows. #35 moved callers to
    `recurrence_report()`; the old method stays, derived from the same report, so a
    consumer written against 0.5 neither breaks nor gets a second answer."""
    from okl.client import Client
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{tmp_path / 'r.db'}")
    c = Client(config={})
    g = c.record(type="Gate", title="the gate", scope="org")
    d = c.record(type="Defect", title="gated defect", scope="org")
    c.link(g, "CATCHES", d); c.link(d, "RECURS_IN", "svc")
    assert c.recurrence() == [{"recurred_in": "svc", "defect_class": "gated defect",
                               "gate": "the gate"}]


def test_metric_output_never_prints_a_bare_tick(tmp_path, monkeypatch):
    """The CLI line carries its coverage, lists recurrences without a gate, and refuses
    an unconfigured directory rather than reporting on a store that is not there."""
    import subprocess
    import sys

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    assert okl("metric").returncode == 2, "an unconfigured directory must be refused"
    subprocess.run(["git", "init", "-q", "."], check=True)
    okl("init", "--repo", "r", "--no-seed")
    d = okl("record", "--type", "Defect", "--scope", "repo", "--title",
            "came back anyway").stdout.strip().splitlines()[-1]
    okl("link", d, "RECURS_IN", "elsewhere")
    out = okl("metric").stdout
    assert "✓" not in out
    assert "among the 0 of 1 defects that have a gate" in out
    assert "recurrence without a gate: 1" in out and "came back anyway" in out


def test_metric_endpoint_answers_once_in_both_shapes(monkeypatch):
    """/metric/recurrence must give ONE answer, in the legacy keys and in `report`.

    The first version of #31's fix added `report` from core but kept serving the legacy
    `recurrence_after_arming`/`count` keys from the old SQL, which cannot read the seed
    packs' `defect RECURS_IN <repo>` form. A gated defect recurring that way came back as
    count 0 beside report.armed 1 -- two answers in one payload, and older clients still
    reading the wrong one. Written before the old SQL was deleted, to prove the legacy
    shape survives the deletion.
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl.service import create_app

    monkeypatch.delenv("OKL_TOKEN", raising=False)
    s = Store("sqlite:///:memory:")
    d = core.record(s, type="Defect", title="gated defect", scope="org")
    g1 = core.record(s, type="Gate", title="gate one", scope="org")
    g2 = core.record(s, type="Gate", title="gate two", scope="org")
    core.link(s, g1, "CATCHES", d)
    core.link(s, g2, "CATCHES", d)
    core.link(s, d, "RECURS_IN", "some-repo")          # the seed form the old SQL missed
    body = TestClient(create_app(store=s)).get("/metric/recurrence").json()

    # ASSERT (1) — the legacy shape is intact for older clients: one row per gate.
    rows = body["recurrence_after_arming"]
    assert body["count"] == len(rows) == 2
    assert {r["gate"] for r in rows} == {"gate one", "gate two"}
    assert all(r["defect_class"] == "gated defect" and r["recurred_in"] == "some-repo"
               for r in rows)
    # ASSERT (2) — and it agrees with the report in the same payload.
    assert len(body["report"]["armed"]) == 1
    assert sorted(body["report"]["armed"][0]["gates"]) == ["gate one", "gate two"]


def test_briefing_names_each_record_once_and_loses_nothing(store):
    """Every record in the agent briefing appeared twice: once as a routed action, and
    again in full under its section -- about half of a ~2,700-token briefing, on every
    prompt. Each record now appears exactly once. The action line carries what the
    section used to add (the cause, and what a gate catches), so nothing is dropped.

    Written as the invariant, not today's layout: any future section or format that
    repeats a record fails here.
    """
    gate = core.record(store, type="Gate", title="gate-title", scope="org",
                       body="gate-cause", symptom="gate-symptom", fix="gate-fix")
    d = core.record(store, type="Defect", title="defect-title", scope="org",
                    body="defect-cause", symptom="defect-symptom", fix="defect-fix")
    core.link(store, gate, "CATCHES", d)
    core.record(store, type="Rule", title="rule-title", scope="org", body="rule-cause",
                symptom="rule-symptom", fix="rule-fix")
    core.record(store, type="Rule", title="plain-rule-title", scope="org", body="plain-cause")
    core.record(store, type="Retraction", title="retraction-title", scope="org",
                body="retraction-cause")
    text = core.render_check_for_agent(check_floor(store, "r", "title cause fix symptom"))
    titles = ["gate-title", "defect-title", "rule-title", "plain-rule-title", "retraction-title"]
    entries = [ln for ln in text.splitlines() if ln.startswith("- **")]
    for t in titles:
        hits = [ln for ln in entries if ln.split("**")[1].split(": ", 1)[-1] == t]
        assert len(hits) == 1, f"{t} is listed {len(hits)} times:\n{text}"
    # When every match was routed into an action the sections are empty, and the briefing
    # said "No encoded rule matched" under a list of actions (seen live, the first prompt
    # after the change). Emptiness is judged on the whole briefing, not on its sections.
    only = check_floor(store, "r", "symptom")
    only_text = core.render_check_for_agent(only)
    assert only["next_actions"] and "No encoded rule matched" not in only_text, only_text
    for kept in ("gate-cause", "defect-cause", "rule-cause", "plain-cause", "retraction-cause",
                 "defect-symptom", "defect-fix", "gate-symptom", "gate-fix",
                 "catches: defect-title"):
        assert kept in text, f"{kept!r} was lost from the briefing:\n{text}"


def test_a_stale_record_stays_marked_when_it_becomes_an_action(store):
    """#52 review: routing a record into an action removed its section entry, and with it
    the only per-record "STALE — re-verify" marker; what remained was a bare count, so an
    agent could not tell which action to distrust. The marker now travels with the action.
    """
    import time
    core.record(store, type="Defect", title="aging-defect", scope="org", body="c",
                symptom="s", fix="f", ttl_days=0)
    time.sleep(0.01)
    text = core.render_check_for_agent(core.check(store, "r", "aging-defect"))
    line = next(ln for ln in text.splitlines() if "aging-defect" in ln and ln.startswith("- **"))
    assert "STALE" in line, text


def test_seed_resolves_a_bundled_pack_by_name(tmp_path, monkeypatch):
    """`okl seed dotnet-defects` imports the bundled pack; `init`'s guidance used to print
    the pack's absolute path inside site-packages for the user to paste. A name that is
    neither a path nor a bundled pack is refused (exit 2) with the pack names listed."""
    import subprocess
    import sys

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)
    subprocess.run(["git", "init", "-q", "."], check=True)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], capture_output=True, text=True)

    okl("init", "--repo", "r")
    r = okl("seed", "dotnet-defects")
    assert r.returncode == 0 and "seeded 10 record(s)" in r.stdout, r.stdout + r.stderr
    assert okl("seed", "react-defects.json").returncode == 0, "with or without the extension"
    r = okl("seed", "no-such-pack")
    assert r.returncode == 2 and "dotnet-defects" in r.stderr and r.stdout == "", r.stderr


def test_the_service_keeps_applies_to(tmp_path, monkeypatch):
    """RecordReq had no applies_to field and pydantic ignores unknown fields, so a record
    sent to a shared service with --applies-to arrived valid on every stack."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")   # TestClient needs it, and the service extra does not install it
    from fastapi.testclient import TestClient

    from okl import service
    monkeypatch.delenv("OKL_TOKEN", raising=False)
    app = service.create_app(Store(f"sqlite:///{tmp_path}/svc.db"))
    c = TestClient(app)
    r = c.post("/record", json={"type": "Rule", "title": "use EF migrations", "scope": "org",
                                "applies_to": "dotnet"})
    assert r.status_code == 200, r.text
    nodes = c.get("/nodes").json()
    node = next(n for n in (nodes.get("nodes", nodes) if isinstance(nodes, dict) else nodes)
                if n["id"] == r.json()["id"])
    assert node.get("applies_to") == "dotnet", node



def test_a_command_with_no_store_named_refuses_and_writes_nothing(tmp_path, monkeypatch, capsys):
    """#117: in a directory where okl was never set up, `okl record` and `okl seed` exited 0
    having written their lessons to a stray ./okl.db that no hook, check or CI job reads,
    and `okl coverage` reported a clean zero. Every command that needs a store must refuse
    with exit 2 instead, say why on stderr, and leave no database behind."""
    import subprocess

    from okl.cli import main
    from okl.client import _find_config
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    # Nothing above this directory may name a store either, or the commands below would
    # write to it before the assertions fail (the 2026-09-27 fixture-records incident).
    assert _find_config() is None, "the test directory sits inside an okl-enrolled repo"

    # ACT / ASSERT (1) — each store command, run where nothing names a store, refuses: exit
    # 2, nothing on stdout (a hook reading stdout must not see a result), the reason on stderr.
    for argv in (["record", "--type", "Rule", "--scope", "repo", "--title", "probe"],
                 ["seed", "dotnet-defects"],
                 ["link", "a", "CATCHES", "b"],
                 ["verify", "x", "--run", "true"],
                 ["verify", "x", "--run", "false"],          # not "check failed" (1): it never ran
                 ["verify", "x", "--run", "touch ran.txt"],  # and the command is not executed
                 ["verify", "x"],
                 ["coverage"]):
        assert main(argv) == 2, argv
        out, err = capsys.readouterr()
        assert out == "" and "not configured" in err, (argv, out, err)

    # ASSERT (2) — no database was created anywhere, by any of them, and verify ran nothing.
    assert not list(tmp_path.rglob("*.db")), list(tmp_path.rglob("*.db"))
    assert not (tmp_path / "ran.txt").exists(), "okl verify ran the check with no store to record it"

    # ASSERT (3) — listing the bundled packs needs no store, so it still works here.
    assert main(["seed"]) == 0



def test_the_mcp_check_reports_a_refused_check_as_no_check(tmp_path, monkeypatch):
    """okl_check caught only OKLUnreachableError, so a request the store refused (a 401
    from a token-protected service, or no store named at all) escaped as a raw tool error
    an agent may read past. It must say, as plainly as an outage, that no check ran.
    Found by the architecture review of #118."""
    pytest.importorskip("mcp")
    import asyncio

    from okl.mcp_server import _build
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)   # ARRANGE — nothing here names a store

    async def ask() -> str:
        res = await _build().call_tool("okl_check", {"task": "add an endpoint"})
        c = getattr(res, "content", res)
        c = c[0] if isinstance(c, list | tuple) else c
        c = c[0] if isinstance(c, list | tuple) else c
        return getattr(c, "text", str(c))

    # ACT / ASSERT — a refusal that names the cause, never a briefing or a raw error.
    out = asyncio.run(ask())
    assert out.startswith("⚠️ OKL REFUSED THE CHECK") and "not configured" in out, out

    # ASSERT (2) — search, the other read tool, says the same instead of a raw tool error.
    async def search() -> str:
        res = await _build().call_tool("okl_search", {"query": "anything"})
        c = getattr(res, "content", res)
        c = c[0] if isinstance(c, list | tuple) else c
        c = c[0] if isinstance(c, list | tuple) else c
        return getattr(c, "text", str(c))
    out = asyncio.run(search())
    assert out.startswith("⚠️ OKL REFUSED THE SEARCH") and "not configured" in out, out


def test_seed_and_stamp_exit_2_when_they_cannot_run(tmp_path, monkeypatch, capsys):
    """Under the CLI contract, 1 means "ran and found something" and 2 "could not run".
    `okl seed <dir>` with no packs in it, and `python -m okl.ownership --stamp` on a file
    it cannot read, both reported as something else (1, and a traceback). Found by the
    architecture review of #118."""
    import subprocess
    import sys

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]) == 0
    (tmp_path / "empty").mkdir()
    capsys.readouterr()

    # ASSERT (1) — a directory holding no packs: nothing to import, so it could not run.
    assert main(["seed", "empty"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "no seed files found" in err, (out, err)

    # ASSERT (1b) — no bundled packs at all (a broken install): listing and --all both
    # could not run, so 2, with nothing on stdout for a script to mistake for a listing.
    from okl.cli import packs as seed_packs
    monkeypatch.setattr(seed_packs, "_bundled_seed_dir", lambda: tmp_path / "empty")
    for argv in (["seed"], ["seed", "--all"]):
        assert main(argv) == 2, argv
        out, err = capsys.readouterr()
        assert out == "" and "no seed" in err, (argv, out, err)

    # ASSERT (2) — a file that is not there: exit 2 with the reason, not a traceback.
    r = subprocess.run([sys.executable, "-m", "okl.ownership", "--stamp", "missing.yml"],
                       capture_output=True, text=True)
    assert r.returncode == 2 and "cannot stamp missing.yml" in r.stderr, r
    assert r.stdout == "" and "Traceback" not in r.stderr, r


def test_serve_and_mcp_without_their_extra_exit_2_and_name_it(monkeypatch, capsys):
    """`okl serve` without the service extra raised a RuntimeError past main(): a traceback
    and exit 1, naming `okl[service]`, a name the package no longer has. `okl mcp` without
    the MCP SDK did the same. Both could not run, so both must exit 2 and say what to
    install. Found by the architecture review of #120."""
    import sys

    from okl.cli import main

    # ARRANGE — FastAPI is missing, and okl.service must be imported afresh to notice.
    monkeypatch.delitem(sys.modules, "okl.service", raising=False)
    monkeypatch.setitem(sys.modules, "fastapi", None)

    # ACT / ASSERT (1) — serve refuses with the install command, no traceback. On loopback,
    # so the refusal to serve off it without a token (#371) does not answer first.
    assert main(["serve", "--host", "127.0.0.1"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "observed-knowledge-ledger[service]" in err and "Traceback" not in err, err

    # ARRANGE / ACT / ASSERT (1b) — FastAPI present but uvicorn missing: same refusal.
    monkeypatch.delitem(sys.modules, "fastapi")
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    assert main(["serve", "--host", "127.0.0.1"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "needs uvicorn" in err and "[service]" in err, err

    # ARRANGE (2) — the MCP SDK is missing, whether or not another test imported it.
    for mod in ("mcp", "mcp.server", "mcp.server.mcpserver", "mcp.server.fastmcp"):
        monkeypatch.setitem(sys.modules, mod, None)

    # ACT / ASSERT (2) — mcp refuses, names the install command, and never starts serving.
    assert main(["mcp"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "observed-knowledge-ledger[mcp]" in err and "Traceback" not in err, err

def test_serve_refuses_to_open_the_store_off_loopback_without_a_token(monkeypatch, capsys):
    """`okl serve` binds 0.0.0.0 by default, and with no OKL_TOKEN every route is open, GET
    /nodes included: a service started without one handed the whole store to anyone who
    could reach the port, and nothing warned or refused (#371). The same shape, a secret
    defaulting to empty that switched auth off on a published port, turned up in another
    project the day before. A default that fails open gets deployed open."""
    import sys

    from okl.cli import main, servers

    # ARRANGE — okl.service cannot even be imported, so a refusal that came after the
    # import, or after binding, would raise here instead of answering.
    monkeypatch.setitem(sys.modules, "okl.service", None)

    # ACT / ASSERT (1) — the default host, no token: exit 2, naming every way out.
    assert main(["serve"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "OKL_TOKEN" in err and "--host 127.0.0.1" in err and "--allow-no-token" in err, err

    # ACT / ASSERT (2) — an empty token is no token: compose's ${OKL_TOKEN:-} sets exactly
    # that. A host name is not loopback, since it may resolve anywhere, and neither is any
    # spelling ipaddress does not parse, such as a bracketed [::1]: refusing it fails closed.
    monkeypatch.setenv("OKL_TOKEN", "")
    for host in ("10.0.0.5", "::", "okl.internal", "[::1]"):
        assert servers._open_bind_refusal(host, allow_no_token=False), host
    assert main(["serve", "--host", "10.0.0.5"]) == 2
    capsys.readouterr()

    # ASSERT (3) — loopback, the opt-in and a token each let it start.
    for host in ("127.0.0.1", "127.0.0.2", "::1", "localhost"):
        assert servers._open_bind_refusal(host, allow_no_token=False) is None, host
    assert servers._open_bind_refusal("0.0.0.0", allow_no_token=True) is None
    monkeypatch.setenv("OKL_ALLOW_NO_TOKEN", "true")   # only 1 opts in: anything else refuses
    assert servers._open_bind_refusal("0.0.0.0", allow_no_token=False)
    monkeypatch.setenv("OKL_ALLOW_NO_TOKEN", "1")      # the flag's environment form
    assert servers._open_bind_refusal("0.0.0.0", allow_no_token=False) is None
    monkeypatch.delenv("OKL_ALLOW_NO_TOKEN")
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    assert servers._open_bind_refusal("0.0.0.0", allow_no_token=False) is None


def test_the_asgi_entrypoint_refuses_an_open_store_unless_told(monkeypatch):
    """`uvicorn okl.service:app --host 0.0.0.0` is the form the deploy guide gives containers
    and platforms, and it never passes through okl serve's refusal. It cannot see the address
    it is bound to, so with no token it refuses on every one, before building anything,
    unless OKL_ALLOW_NO_TOKEN=1 says the open store is meant (#371)."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    import okl.service as svc

    monkeypatch.setenv("OKL_DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setattr(svc, "_app", None)   # forget any app a previous test built

    # ASSERT (1) — unset, empty, or an opt-in that is not 1: refused, naming both ways out,
    # and nothing built, so no storage was touched.
    for token, allow in ((None, None), ("", None), (None, "yes")):
        for var, value in (("OKL_TOKEN", token), ("OKL_ALLOW_NO_TOKEN", allow)):
            if value is None:
                monkeypatch.delenv(var, raising=False)
            else:
                monkeypatch.setenv(var, value)
        with pytest.raises(RuntimeError, match="OKL_TOKEN") as refused:
            svc.app  # noqa: B018 — resolving the attribute IS what an ASGI host does
        assert "OKL_ALLOW_NO_TOKEN=1" in str(refused.value), (token, allow)
        assert svc._app is None, (token, allow)

    # ASSERT (2) — the opt-in builds an app that serves.
    monkeypatch.setenv("OKL_ALLOW_NO_TOKEN", "1")
    assert TestClient(svc.app).get("/health").json()["ok"] is True


def test_serve_with_the_opt_in_reaches_the_server_on_the_host_asked(monkeypatch):
    """The refusal's ways out have to reach `run`, not just pass the decision: a flag the
    parser dropped would leave `--allow-no-token` refusing like the default (#371)."""
    pytest.importorskip("fastapi")
    uvicorn = pytest.importorskip("uvicorn")
    from okl.cli import main

    # ARRANGE — stub `run` on the module cmd_serve imports: another test re-imports
    # okl.service, after which `from okl import service` can hand back a different one. A
    # stub that missed must fail, not serve the store on 0.0.0.0, which is what it did once.
    service = importlib.import_module("okl.service")
    started: list[str] = []
    monkeypatch.setattr(service, "run", lambda host, port: started.append(host))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("a real server started"))

    assert main(["serve", "--allow-no-token"]) == 0
    assert main(["serve", "--host", "127.0.0.1"]) == 0
    assert started == ["0.0.0.0", "127.0.0.1"]


def test_a_service_built_with_no_token_says_its_routes_are_open(monkeypatch, caplog):
    """A service that starts with no token was asked to, by an opt-in or a loopback host, and
    it still says on every start that its routes are open (#371). An empty OKL_TOKEN counts
    as none: it used to take the docs routes down, as if the service were private, while
    `_auth` let every request through."""
    import logging

    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl.service import create_app

    s = Store("sqlite:///:memory:")

    # ASSERT (1) — unset and empty each log one warning that names the variable, and neither
    # takes the docs routes down: nothing claims an open service is private.
    for value in (None, ""):
        if value is None:
            monkeypatch.delenv("OKL_TOKEN", raising=False)
        else:
            monkeypatch.setenv("OKL_TOKEN", value)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="okl.service"):
            app = TestClient(create_app(store=s))
        assert [r.levelname for r in caplog.records] == ["WARNING"], (value, caplog.records)
        assert "OKL_TOKEN is not set" in caplog.text and "GET /nodes" in caplog.text
        assert app.get("/openapi.json").status_code == 200, value

    # ARRANGE (2) — watch the comparison, so a revert to `!=` fails here (#195): a 401 alone
    # cannot tell a constant-time comparison from a plain one.
    import hmac
    compared: list[tuple[bytes, bytes]] = []
    real_compare = hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        compared.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)

    # ASSERT (2) — with a token it is silent, compares in constant time, and refuses a near
    # miss and a header that is not ASCII with a 401. compare_digest raises on a str that is
    # not ASCII, which would turn that refusal into a 500, so it compares bytes.
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="okl.service"):
        closed = TestClient(create_app(store=s))
    assert caplog.records == []
    for header in ("Bearer s3cre", "Bearer s3cr\xe9t".encode("latin-1")):
        assert closed.get("/nodes", headers={"Authorization": header}).status_code == 401, header
    assert compared[0] == (b"Bearer s3cre", b"Bearer s3cret"), compared
    assert closed.get("/nodes", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_the_service_answers_an_unknown_relation_with_400(tmp_path, monkeypatch):
    """#119: /link let core.link's ValueError escape as a 500, which the client reads as an
    outage, so a caller's typo in a relation looked like the service was down. It must be
    a 400 that carries the message, as /record and /verify already were."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from okl import service
    monkeypatch.delenv("OKL_TOKEN", raising=False)
    c = TestClient(service.create_app(Store(f"sqlite:///{tmp_path}/svc.db")))

    # ACT — a link with a relation the store does not have.
    r = c.post("/link", json={"src": "a", "rel": "BOGUS", "dst": "b"})

    # ASSERT — the caller's error, with the valid relations named, not a server error.
    assert r.status_code == 400, (r.status_code, r.text)
    assert "BOGUS" in r.json()["detail"] and "CATCHES" in r.json()["detail"], r.text


def test_the_core_and_cli_import_only_the_standard_library_at_module_level():
    """okl installs onto other people's machines and runs in their hooks and CI, so the
    local read/write path needs nothing outside the standard library: every third-party
    import lives behind an extra, inside the function that needs it. The stored check for
    this rule covered store, core and client only; the rule names drift and the cli/
    package too, and CI installs the extras, so a top-level `import fastapi` there passed
    everything. This covers every file the rule names (#120 review)."""
    import ast
    import sys
    root = Path(__file__).resolve().parents[1] / "src" / "okl"
    files = [root / f for f in ("store.py", "core.py", "client.py", "drift.py", "plan.py")]
    files += sorted((root / "cli").glob("*.py"))
    allowed = set(sys.stdlib_module_names) | {"okl"}

    # ACT — every import at module level (inside a function is the sanctioned place).
    bad = []
    for f in files:
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            bad += [f"{f.relative_to(root)}: {n}" for n in names if n.split(".")[0] not in allowed]

    # ASSERT — nothing third-party at module level.
    assert not bad, bad


def test_every_seed_pack_edge_resolves():
    """A pack's edges name their ends by a key in the same pack, or by a full id in another
    pack (seed:<pack>:<key>). A typo in either loads without complaint: the edge points at
    nothing, and the link it was meant to make is silently absent. Only RECURS_IN may name
    something outside the packs: the repo a defect came back in. (#122 review)"""
    seed = Path(__file__).resolve().parents[1] / "seed"
    packs = {f.stem: json.loads(f.read_text()) for f in sorted(seed.glob("*.json"))}
    ids = {f"seed:{name}:{n['key']}" for name, pack in packs.items()
           for n in pack["nodes"] if n.get("key")}

    unresolved = []
    for name, pack in packs.items():
        local = {n["key"] for n in pack["nodes"] if n.get("key")}
        for edge in pack.get("edges", []):
            for end in ("src", "dst"):
                if end == "dst" and edge["rel"] == "RECURS_IN":
                    continue
                if edge[end] not in local and edge[end] not in ids:
                    unresolved.append(f"{name}: {edge}")

    assert not unresolved, unresolved


def test_a_retracted_record_of_any_type_is_briefed_as_withdrawn(tmp_path):
    """Only a retracted Claim was routed to retractions. A Decision or Rule given status
    "retracted" fell through to its type's section, so a withdrawn decision was still
    briefed as "made on purpose; do not silently reverse" (found 2026-10-04, after two
    canon decisions were withdrawn in #122)."""
    s = Store(f"sqlite:///{tmp_path}/r.db")

    # ARRANGE — a live decision, and a decision and a rule that were both withdrawn.
    core.record(s, type="Decision", scope="org", title="keep the ledger in sqlite for now")
    core.record(s, type="Decision", scope="org", status="retracted",
                title="keep the ledger in mypy-typed sqlite until ty reaches 1.0")
    core.record(s, type="Rule", scope="org", status="retracted",
                title="the ledger always uses Google-style docstrings")

    # ACT
    result = check_floor(s, repo="r", task="decide how the ledger is kept and typed")

    # ASSERT (1) — the withdrawn records are retractions, not decisions or rules.
    def titles(bucket: str) -> set[str]:
        return {r["title"] for r in result[bucket]}

    assert "keep the ledger in sqlite for now" in titles("decisions")
    assert "keep the ledger in mypy-typed sqlite until ty reaches 1.0" not in titles("decisions")
    assert "the ledger always uses Google-style docstrings" not in titles("rules")
    assert {"keep the ledger in mypy-typed sqlite until ty reaches 1.0",
            "the ledger always uses Google-style docstrings"} <= titles("live_retractions")

    # ASSERT (2) — and the agent is told not to restate them.
    avoid = {a["target"] for a in result["next_actions"] if a["kind"] == "avoid_retracted"}
    assert "keep the ledger in mypy-typed sqlite until ty reaches 1.0" in avoid



def test_version_names_the_installed_release(capsys):
    """okl --version prints the installed distribution's version: a repo whose hooks run a
    pinned release has to be able to ask which one."""
    import pytest

    import okl
    from okl.cli import main
    with pytest.raises(SystemExit) as done:
        main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out.strip() == f"okl {okl.__version__}"

def test_a_compact_briefing_is_the_action_list_and_much_smaller(tmp_path, monkeypatch, capsys):
    """--compact gives a model with a small context window only the action list, in the
    hook's JSON as well as the agent format, so the prompt hook can use it."""
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]) == 0
    assert main(["seed", "dotnet-defects"]) == 0
    capsys.readouterr()
    task = ["check", "--task", "add an endpoint that returns an order for the logged-in user"]

    # ACT — the hook format, in full and compact.
    assert main([*task, "--format", "hook"]) == 0
    full = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert main([*task, "--format", "hook", "--compact"]) == 0
    compact = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]

    # ASSERT — the compact one is the action list (no section headings), and well under the full one.
    assert "###" in full and "###" not in compact, compact
    assert compact.strip() and len(compact) < 0.7 * len(full), (len(compact), len(full))

    # ASSERT — a library caller's hand-built Namespace without the new field still briefs.
    import argparse

    from okl.cli.lessons import cmd_check
    assert cmd_check(argparse.Namespace(task=task[2], repo=None, format="agent", limit=None)) == 0
    assert "###" in capsys.readouterr().out


def test_briefed_ids_counts_each_shown_lesson_once():
    """A briefing lists a record in its type bucket and may repeat it in next_actions and
    stale_warnings; exposure counts it once."""
    result = {"next_actions": [{"id": "a"}], "rules": [{"id": "a"}, {"id": "b"}],
              "stale_warnings": [{"id": "b"}], "dropped_by_cutoff": 3, "task": "t"}
    assert core.briefed_ids(result) == ["a", "b"]


def test_briefing_log_reports_what_was_shown_and_what_never_was(monkeypatch):
    """The exposure report counts what briefings showed, per repo, and never lets the log
    cost a briefing (#129)."""
    # ARRANGE — a lesson the task matches, one it cannot, and another repo's own lesson.
    monkeypatch.delenv("OKL_BRIEFING_LOG", raising=False)
    s = Store("sqlite:///:memory:")
    shown = core.record(s, type="Rule", scope="org", title="put the ownership predicate in the WHERE clause")
    unseen = core.record(s, type="Rule", scope="org", title="close every sqlite connection you open")
    private = core.record(s, type="Rule", scope="repo:other", repo="other", title="the other repo's own lesson")
    result = core.check(s, "app", "add the ownership predicate to the query")
    assert shown in core.briefed_ids(result) and unseen not in core.briefed_ids(result)

    # ACT — the same briefing twice, then one for another repo.
    assert core.record_briefing(s, "app", result) is True
    core.record_briefing(s, "app", result)
    core.record_briefing(s, "other", result)
    report = core.exposure_report(s, "app")

    # ASSERT (1) — coverage first: two briefings for this repo; the other repo's excluded.
    assert report["briefings"] == 2 and report["first_at"] <= report["last_at"]
    # (2) the shown lesson counted twice; the unseen one listed as never shown.
    assert {r["id"]: r["times"] for r in report["most_shown"]}[shown] == 2
    assert unseen in {r["id"] for r in report["never_shown"]}
    # (3) a lesson this repo can never be briefed is not reported as unseen here.
    assert private not in {r["id"] for r in report["never_shown"]}
    # (4) shown, with no stored check: a candidate for one.
    assert shown in {r["id"] for r in report["most_shown_unchecked"]}
    # (5) OKL_BRIEFING_LOG=0 writes nothing (the eval harness sets it).
    monkeypatch.setenv("OKL_BRIEFING_LOG", "0")
    assert core.record_briefing(s, "app", result) is False
    assert core.exposure_report(s, "app")["briefings"] == 2

    # (6) a store that cannot write the log costs a log row, never the briefing: the
    # prompt hook fails closed, so a raise here would block the user's prompt.
    class FullDisk:
        def write_wait(self, seconds):
            return contextlib.nullcontext()

        def log_briefing(self, repo, node_ids, drifted_ids):
            raise OSError("disk full")
    monkeypatch.delenv("OKL_BRIEFING_LOG")
    assert core.record_briefing(FullDisk(), "app", result) is False


def test_metric_reports_briefing_exposure_with_its_coverage(tmp_path, monkeypatch, capsys):
    """okl check logs each briefing in local mode, and okl metric reports exposure only
    once it has some: zero briefings says so rather than listing every lesson as unseen."""
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_BRIEFING_LOG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]) == 0
    assert main(["seed", "dotnet-defects"]) == 0
    capsys.readouterr()

    # ASSERT (1) — before any briefing, the absence is reported, not a list of everything.
    assert main(["metric"]) == 0
    assert "briefings logged: none yet" in capsys.readouterr().out

    # ACT — two briefings, the way the prompt hook asks for them.
    task = ["check", "--task", "add an endpoint that returns an order for the logged-in user"]
    assert main([*task, "--format", "hook"]) == 0
    assert main([*task, "--format", "hook", "--compact"]) == 0
    capsys.readouterr()

    # ASSERT (2) — both counted, with what the figures cover stated first.
    assert main(["metric"]) == 0
    out = capsys.readouterr().out
    assert "briefings logged: 2 since" in out and "never shown:" in out, out
    # (3) the JSON adds exposure beside the recurrence report, which keeps its keys.
    assert main(["metric", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["exposure"]["briefings"] == 2 and "armed" in data


def test_hidden_by_interests_is_the_subject_filter_alone():
    """The lessons a repo's interests keep out are the ones the subject filter drops (#374):
    not one `applies_to` rules out, which was excluded on purpose, nor a superseded or
    obsolete lesson or a vocabulary entry, which no briefing would show either way. A
    retracted lesson is still briefed, as AVOID, so it counts (review of #374)."""
    s = Store("sqlite:///:memory:")
    hidden = core.record(s, type="Rule", title="test that each route checks who may call it",
                         scope="org", tags="security")
    anywhere = core.record(s, type="Rule", title="a security rule valid on any stack", scope="org",
                           tags="security", applies_to="any")
    retracted = core.record(s, type="Rule", title="a retracted security rule", scope="org", tags="security")
    core.retire(s, retracted, "wrong")
    core.record(s, type="Rule", title="pin the interpreter version", scope="org", tags="python")
    core.record(s, type="Rule", title="untagged reaches every repo", scope="org")
    core.record(s, type="Rule", title="a dotnet-only security rule", scope="org", tags="security",
                applies_to="dotnet")
    gone = core.record(s, type="Rule", title="a retired security rule", scope="org", tags="security")
    core.retire(s, gone, "wrong", obsolete=True)
    core.record(s, type="Vocabulary", title="security", scope="org", tags="security")
    core.record(s, type="Rule", title="another repo's own rule", scope="repo:other", tags="security")

    # ASSERT (1) — only the org lessons whose subjects are all outside the list, `applies_to:
    # any` and the retracted one among them, and the retracted one is what a briefing shows.
    assert [n.id for n in core.hidden_by_interests(s.all_nodes(), "r", ["python"])] == sorted(
        [hidden, anywhere, retracted])
    assert next(n for n in s.all_nodes() if n.id == retracted).status == "retracted"
    assert retracted in json.dumps(core.check(s, "r", "a retracted security rule",
                                              interests=["python", "security"])), "a briefing shows it"
    # ASSERT (2) — no interests filter nothing, and a list that names the subject hides nothing.
    assert core.hidden_by_interests(s.all_nodes(), "r", None) == []
    assert core.hidden_by_interests(s.all_nodes(), "r", ["python", "Security"]) == []


def test_doctor_init_and_metric_say_what_the_interests_hide(tmp_path, monkeypatch, capsys):
    """A repo configured before `security` and `method` became default interests keeps its
    list through every re-run of init (#340), so the lessons filed under them never reached
    its briefings, among them the authorization ones, and its metric, which counts only what
    the filter passes, never said. Doctor, a re-run of init and the metric now say so, and
    the list stays the repo's choice (#374)."""
    import subprocess

    from okl.cli import main
    from okl.client import Client, load_config
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci", "--interests", "python"]) == 0
    # Ids chosen so the frontend lesson sorts first by id: listing the security one first is
    # then the ordering's doing, not the ids'.
    frontend = Client().record(type="Rule", title="a form label for every input", scope="org",
                               tags="frontend", id="a-form-label")
    hidden = Client().record(type="Rule", title="test that each route checks who may call it",
                             scope="org", tags="security", id="z-route-authz-test")
    Client().record(type="Rule", title="pin the interpreter version", scope="org", tags="python")
    capsys.readouterr()

    # ACT / ASSERT (1) — doctor names both, the defaults it lacks and the command, and counts
    # only the one a default would bring back, listing it first.
    main(["doctor"])
    out = capsys.readouterr().out
    assert "keep 2 org lesson(s) out of every briefing" in out, out
    assert "method, security are not among them, and would show 1 of these" in out, out
    assert "okl init --interests method,python,security" in out, out
    assert "their subjects: " in out and "security (1)" in out and "frontend (1)" in out, out
    assert out.index(f"[{hidden}]") < out.index(f"[{frontend}]"), out

    # ACT / ASSERT (2) — a re-run of init says the same and leaves the list as it was.
    assert main(["init", "--no-claude", "--no-seed", "--no-ci"]) == 0
    out = capsys.readouterr().out
    assert "keep 2 org lesson(s) out of every briefing" in out, out
    assert load_config()["interests"] == ["python"]

    # ACT / ASSERT (3) — the metric counts it beside the figures that leave it out, before
    # any briefing and after one.
    assert main(["metric"]) == 0
    assert "kept out by this repo's interests, so in none of the exposure figures: 2 org lesson(s)" \
        in capsys.readouterr().out
    assert main(["check", "--task", "pin the interpreter version", "--format", "hook"]) == 0
    capsys.readouterr()
    assert main(["metric"]) == 0
    out = capsys.readouterr().out
    assert "briefings logged: 1 since" in out and "in none of the exposure figures: 2 org lesson(s)" in out, out
    assert main(["metric", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["exposure"]["hidden_by_interests"] == 2

    # ACT / ASSERT (4) — with both defaults the security lesson is back, and the frontend one
    # is still out: no default to offer, so the line says how to add a subject instead.
    assert main(["init", "--no-claude", "--no-seed", "--no-ci", "--interests", "python,security,method"]) == 0
    capsys.readouterr()
    main(["doctor"])
    out = capsys.readouterr().out
    assert "keep 1 org lesson(s) out of every briefing" in out and f"[{frontend}]" in out, out
    assert "default subject" not in out and f"[{hidden}]" not in out, out
    assert "okl init --interests method,python,security,<subject>" in out, out

    # ACT / ASSERT (5) — once the list names every subject, nothing is said.
    assert main(["init", "--no-claude", "--no-seed", "--no-ci", "--interests", "python,security,method,frontend"]) == 0
    capsys.readouterr()
    main(["doctor"])
    assert "out of every briefing" not in capsys.readouterr().out


def test_what_the_interests_hide_never_fails_a_command_or_creates_a_store(tmp_path, monkeypatch, capsys):
    """Doctor and init report what the interests hide only as information (#374). A store
    that refuses the read (a 401 from a service whose token is not set yet) or cannot be
    reached must not turn a finished init, or doctor's 0-or-1 contract, into exit 2; doctor
    says it could not read rather than staying silent, which reads as "nothing hidden"; and
    a repo whose store does not exist yet must not get one from doctor (review of #374)."""
    import subprocess

    from okl.cli import main
    from okl.client import Client, OKLRejectedError, OKLUnreachableError
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci", "--interests", "python"]) == 0
    capsys.readouterr()

    # ASSERT (1) — refused, unreachable, or a Postgres store that is down (psycopg's errors are
    # not OSError; a stand-in, as psycopg is an optional extra): doctor keeps its exit code and
    # says why; init passes. A context rather than `monkeypatch.undo()`, which reverts all set
    # through the fixture, HOME and the cwd too (and conftest's store protections, until they
    # had their own: CodeRabbit on #380).
    import sys
    import types

    class PgError(Exception):
        pass
    with monkeypatch.context() as m:
        m.setitem(sys.modules, "psycopg", types.SimpleNamespace(Error=PgError))
        for err in (OKLRejectedError("rejected (401): missing or bad bearer token", status=401),
                    OKLUnreachableError("service unreachable: connection refused"),
                    PgError("connection failed: server closed the connection unexpectedly")):
            def refuse(self, _err=err):
                raise _err
            m.setattr(Client, "all_nodes", refuse)
            assert main(["doctor"]) in (0, 1)
            out = capsys.readouterr().out
            assert "what this repo's interests hide: not reported, the store could not be read" in out, out
            assert str(err).splitlines()[0] in out, out
            assert main(["init", "--no-claude", "--no-seed", "--no-ci"]) == 0
            assert "could not be read" not in capsys.readouterr().out

    # ASSERT (2) — a corrupt store is one that cannot be read, not a traceback.
    db = tmp_path / ".okl" / "okl.db"
    db.write_bytes(b"not a database " * 100)
    assert main(["doctor"]) in (0, 1)
    assert "the store could not be read" in capsys.readouterr().out

    # ASSERT (3) — no store yet: doctor reads nothing, so it creates nothing, with
    # OKL_DATABASE_URL unset or empty (the client reads empty as unset; review on #380).
    db.unlink()
    for url in (None, ""):
        if url is None:
            monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
        else:
            monkeypatch.setenv("OKL_DATABASE_URL", url)
        assert main(["doctor"]) in (0, 1)
        assert not db.exists(), f"doctor created a store with OKL_DATABASE_URL={url!r}"
        assert "interests" not in capsys.readouterr().out

    # ASSERT (4) — init against a service does not download the store for this; doctor does.
    monkeypatch.setattr(Client, "all_nodes", lambda self: pytest.fail("init read a remote store"))
    assert main(["init", "--service", "http://okl.invalid", "--no-claude", "--no-seed", "--no-ci"]) == 0


def test_remote_exposure_is_unknown_on_an_older_service_but_never_hides_a_refusal(monkeypatch):
    """A service without /metric/exposure (404) makes exposure unknown; any other refusal,
    such as a 401, must still surface rather than read as "no data"."""
    from okl.client import Client, OKLRejectedError
    monkeypatch.setenv("OKL_SERVICE_URL", "http://okl.invalid")
    c = Client()

    def older_service(path):
        raise OKLRejectedError("rejected (404)", status=404)
    monkeypatch.setattr(c, "_get", older_service)
    assert c.exposure_report() is None

    def no_token(path):
        raise OKLRejectedError("rejected (401)", status=401)
    monkeypatch.setattr(c, "_get", no_token)
    with pytest.raises(OKLRejectedError):
        c.exposure_report()

def test_starter_pack_resolves_and_is_portable():
    """The starter lessons are references into the bundled packs; every one must resolve,
    be valid on any stack (no applies_to), and be actionable (a fix, or a gate to arm)."""
    import json
    root = Path(__file__).resolve().parents[1]
    refs = json.loads((root / "src" / "okl" / "starter.json").read_text())["records"]
    assert 15 <= len(refs) <= 30
    for r in refs:
        nodes = json.loads((root / "seed" / f"{r['pack']}.json").read_text())["nodes"]
        node = next((n for n in nodes if n.get("key") == r["key"]), None)
        assert node is not None, f"starter ref does not resolve: {r}"
        assert not node.get("applies_to"), f"starter lesson is stack-bound: {r}"
        assert node.get("fix") or node["type"] == "Gate", f"starter lesson is not actionable: {r}"


def test_a_first_run_briefs_without_any_choices(tmp_path):
    """Before this, a new user met an empty store and eleven packs from other stacks, none
    for a Python or JS web app; testing the getting-started guide in a fresh repo showed a
    first check with nothing in it. init now detects the stack, sets interests, and seeds
    the starter lessons plus the matching stack packs — once, into an empty store only."""
    import json
    import subprocess
    import sys
    src = str(Path(__file__).resolve().parents[1] / "src")
    repo = tmp_path / "shop"; repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "pyproject.toml").write_text('[project]\nname = "shop"\ndependencies = ["fastapi"]\n')
    env = {**os.environ, "PYTHONPATH": src, "HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)

    def okl(*a, cwd=repo):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=cwd, env=env,
                              capture_output=True, text=True)

    r = okl("init", "--repo", "shop")
    assert r.returncode == 0, r.stderr
    assert "detected python (pyproject.toml)" in r.stdout and "seeded 20 starter lessons" in r.stdout, r.stdout
    cfg = json.loads((repo / ".okl" / "config.json").read_text())
    assert set(cfg["interests"]) == {"python", "security", "method"}, cfg
    brief = okl("check", "--task", "add an endpoint that returns an order for the logged-in user").stdout
    assert "FIX: Missing ownership scope check" in brief, brief
    # Re-running init must not re-seed: that would re-stamp every seeded record's verification.
    before = len(okl("search", "", "--limit", "500").stdout.splitlines())
    r = okl("init", "--repo", "shop")
    assert "seeded" not in r.stdout and len(okl("search", "", "--limit", "500").stdout.splitlines()) == before
    # The full pack later updates the starter's rows instead of duplicating them.
    okl("seed", "dotnet-defects")
    hits = [ln for ln in okl("search", "ownership scope check IDOR", "--limit", "50").stdout.splitlines()
            if "Missing ownership scope check" in ln]
    assert len(hits) == 1, hits
    # --no-seed leaves a new repo empty.
    other = tmp_path / "bare"; other.mkdir(); subprocess.run(["git", "init", "-q", str(other)], check=True)
    r = okl("init", "--repo", "bare", "--no-seed", cwd=other)
    assert "seeded" not in r.stdout and "store is empty" in r.stdout, r.stdout


def test_hook_format_briefs_the_model_and_tells_the_person(tmp_path):
    """The briefing goes into the model's context, invisible in the UI, so a user never saw
    okl work. --format hook adds one line for the person — only when something matched."""
    import json
    import subprocess
    import sys
    src = str(Path(__file__).resolve().parents[1] / "src")
    repo = tmp_path / "r"; repo.mkdir(); subprocess.run(["git", "init", "-q", str(repo)], check=True)
    env = {**os.environ, "PYTHONPATH": src, "HOME": str(tmp_path)}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_QUIET"):
        env.pop(k, None)

    def check(task, **extra):
        r = subprocess.run([sys.executable, "-m", "okl", "check", "--task", task, "--format", "hook"],
                           cwd=repo, env={**env, **extra}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    subprocess.run([sys.executable, "-m", "okl", "init", "--repo", "r", "--interests", "security",
                    "--no-claude"], cwd=repo, env=env, capture_output=True, check=True)
    out = check("add an endpoint that returns an order for the logged-in user")
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "OKL briefing" in out["hookSpecificOutput"]["additionalContext"]
    assert out["systemMessage"].startswith("okl · briefed "), out["systemMessage"]
    assert "Missing ownership scope check" in out["systemMessage"], out["systemMessage"]
    assert "systemMessage" not in check("add an endpoint that returns an order", OKL_QUIET="1")
    assert "systemMessage" not in check("zzqx unrelated gibberish task")


def test_reverify_reruns_stored_checks_only_when_asked(tmp_path):
    """okl verify stores the exact check; okl reverify re-runs it for drifted lessons (#63).
    The commands come from the store, so they are listed and run only on --yes (or a
    confirmation at a terminal); unattended without --yes it refuses and runs nothing."""
    import subprocess
    import sys
    src = str(Path(__file__).resolve().parents[1] / "src")
    repo = tmp_path / "r"; repo.mkdir()
    env = {**os.environ, "PYTHONPATH": src, "HOME": str(tmp_path)}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=repo, env=env,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def commit(text):
        (repo / "a.txt").write_text(text)
        subprocess.run([*git, "add", "a.txt"], check=True)
        subprocess.run([*git, "commit", "-qm", "edit"], check=True)

    subprocess.run(["git", "init", "-q", str(repo)], check=True); commit("hello\n")
    okl("init", "--repo", "r", "--no-seed", "--no-claude")
    rid = okl("record", "--type", "Rule", "--scope", "repo", "--title", "a.txt says hello",
              "--files", "a.txt").stdout.strip().splitlines()[-1]
    never = okl("record", "--type", "Rule", "--scope", "repo", "--title", "never checked",
                "--files", "a.txt").stdout.strip().splitlines()[-1]
    check = "grep -q hello a.txt && echo SAYS HELLO"
    assert okl("verify", rid, "--run", check, "--expect", "SAYS HELLO").returncode == 0
    commit("hello again\n")
    assert okl("drift", "--gate").returncode == 1

    r = okl("reverify")                       # unattended, no --yes
    assert r.returncode == 2 and check in r.stdout and "refusing" in r.stderr, (r.stdout, r.stderr)
    assert "no stored check yet" in r.stdout and f"okl verify {never}`" in r.stdout, r.stdout
    assert okl("reverify", "--dry-run").returncode == 1
    r = okl("reverify", "--yes")
    assert "1 re-verified, 0 failed, 1 need a first check" in r.stdout, r.stdout
    drifted = okl("drift").stdout
    assert rid not in drifted and never in drifted, drifted

    commit("goodbye\n")                      # the lesson is now genuinely broken
    r = okl("reverify", "--yes")
    assert r.returncode == 1 and "0 re-verified, 1 failed" in r.stdout, r.stdout
    assert rid in okl("drift").stdout

    # A check that times out is one failure, not the end of the run (CodeRabbit on #79:
    # the TimeoutExpired escaped, so later lessons were never re-checked).
    (repo / "fast").write_text("")
    slow = okl("record", "--type", "Rule", "--scope", "repo", "--title", "slow check",
               "--files", "a.txt").stdout.strip().splitlines()[-1]
    slow_check = "test -f fast && echo QUICK || { sleep 5; echo QUICK; }"
    assert okl("verify", slow, "--run", slow_check, "--expect", "QUICK").returncode == 0
    (repo / "fast").unlink(); commit("goodbye again\n")
    r = okl("reverify", "--yes", "--timeout", "1")
    assert r.returncode == 1 and "0 re-verified, 2 failed" in r.stdout, (r.stdout, r.stderr)
    assert "TIMED OUT" in r.stderr and "TimeoutExpired" not in r.stderr, r.stderr


def test_first_run_notice_and_reverify_in_process(tmp_path, monkeypatch, capsys):
    """The same paths the subprocess tests drive, run in-process so coverage sees them:
    init's detection and first-run seeding, check --format hook's notice, and verify ->
    drift -> reverify with a stored check. (CI's coverage ratchet failed on #77 because
    these ran only in child processes.)"""
    import json
    import subprocess

    from okl import core
    from okl.cli import main
    from okl.cli.verification import _stored_check
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_QUIET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "s"\n')
    (tmp_path / "a.txt").write_text("hello\n")
    subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "i"], check=True)

    assert main(["init", "--repo", "s", "--no-claude", "--dry-run"]) == 0
    assert "detected: python" in capsys.readouterr().out
    assert main(["init", "--repo", "s", "--no-claude", "--ci"]) == 0
    assert "seeded 20 starter lessons" in capsys.readouterr().out

    assert main(["check", "--task", "add an endpoint that returns an order for the logged-in user",
                 "--format", "hook"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["systemMessage"].startswith("okl · briefed ")
    # the notice's own edges: nothing matched -> no line; empty store -> says so
    assert core.briefing_notice({"match_count": 0, "store_records": 5}) is None
    assert "store is empty" in core.briefing_notice({"match_count": 0, "store_records": 0})

    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "hi", "--title",
                 "a.txt says hello", "--files", "a.txt"]) == 0
    assert main(["verify", "hi", "--run", "grep -q hello a.txt && echo SAYS HELLO",
                 "--expect", "SAYS HELLO"]) == 0
    assert "created okl-drift.json" in capsys.readouterr().out
    assert _stored_check("`grep -q hello a.txt && echo SAYS HELLO` exit 0, matched 'SAYS HELLO' @ 2026-09-29T00:00Z") \
        == ("grep -q hello a.txt && echo SAYS HELLO", "SAYS HELLO")
    assert _stored_check("`true` exit 0 @ 2026-09-29T00:00Z") == ("true", None)
    assert _stored_check(None) is None and _stored_check("asserted") is None

    (tmp_path / "a.txt").write_text("hello again\n")
    subprocess.run([*git, "commit", "-qam", "edit"], check=True)
    assert main(["reverify", "--dry-run"]) == 1
    assert main(["reverify", "--yes"]) == 0
    assert "1 re-verified, 0 failed" in capsys.readouterr().out
    assert main(["reverify"]) == 0          # nothing drifted now


def test_a_briefed_lesson_says_when_its_code_changed_after_its_last_check(tmp_path, monkeypatch, capsys):
    """#93: only `okl drift` and the CI gate used to say a lesson's code had moved. The
    briefing that puts the lesson in front of the agent said nothing, so the agent trusted a
    lesson that might no longer hold. Run in-process so coverage sees the client path."""
    import json
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_QUIET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "orders.py").write_text("def get_order(order_id, customer_id): ...\n")
    subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "i"], check=True)
    assert main(["init", "--repo", "s", "--no-claude", "--no-seed"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "order-scope",
                 "--title", "Order lookups are scoped to the signed-in customer",
                 "--symptom", "an endpoint fetches an order by id with no owner filter",
                 "--fix", "filter by the caller's customer id", "--files", "orders.py"]) == 0
    capsys.readouterr()

    def brief():
        assert main(["check", "--task", "fetch an order by id", "--format", "hook"]) == 0
        out = json.loads(capsys.readouterr().out)
        return out["hookSpecificOutput"]["additionalContext"], out["systemMessage"]

    # ASSERT (1) — governs a file but no check has passed yet: marked, with the command.
    ctx, notice = brief()
    assert "UNVERIFIED" in ctx and "okl verify order-scope" in ctx, ctx
    assert "1 need re-checking" in notice, notice

    # ASSERT (2) — checked and the code unchanged: no mark anywhere.
    assert main(["verify", "order-scope", "--run", "grep -q customer_id orders.py && echo SCOPED",
                 "--expect", "SCOPED"]) == 0
    capsys.readouterr()
    ctx, notice = brief()
    assert "STALE" not in ctx and "UNVERIFIED" not in ctx and "re-checking" not in notice, ctx

    # ASSERT (3) — the governed file changes after the check: the briefing says which file,
    # when, and how to settle it, and the footer and the person's notice both count it.
    (tmp_path / "orders.py").write_text("def get_order(order_id): ...\n")
    subprocess.run([*git, "commit", "-qam", "drop the owner filter"], check=True)
    ctx, notice = brief()
    assert "STALE — orders.py changed" in ctx and "okl reverify" in ctx, ctx
    assert "1 lesson(s) govern code that changed after their last check" in ctx, ctx
    assert "1 need re-checking" in notice, notice

    # ASSERT (4) — re-running the stored check settles it; here it fails, because the change
    # really did break the lesson, so the mark stays until the code or the lesson is fixed.
    assert main(["reverify", "--yes"]) == 1
    capsys.readouterr()
    assert "STALE — orders.py changed" in brief()[0]


def test_unverified_mark_covers_uncommitted_files_and_skips_other_repos(tmp_path):
    """A never-verified lesson about a new, uncommitted file has no git time, and was left
    unmarked (CodeRabbit on #101). A lesson whose files are not in this checkout, or that
    belongs to another repo, must stay unmarked."""
    import subprocess

    from okl import drift
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "new_module.py").write_text("x = 1\n")   # exists, never committed
    result = {"rules": [
        {"id": "new", "scope": "repo:s", "files": "new_module.py", "verified_at": None},
        {"id": "glob", "scope": "repo:s", "files": "*.py", "verified_at": None},
        {"id": "elsewhere", "scope": "org", "files": "src/**/*.cs", "verified_at": None},
        {"id": "nofiles", "scope": "repo:s", "files": None, "verified_at": None},
        {"id": "other-repo", "scope": "repo:t", "files": "new_module.py", "verified_at": None},
    ], "next_actions": [{"id": "new"}]}
    assert drift.annotate_briefing(result, "s", str(tmp_path)) == 2
    marked = {r["id"] for r in result["rules"] if r.get("drift")}
    assert marked == {"new", "glob"}, marked
    assert result["rules"][0]["drift"]["reason"] == "never verified"
    assert result["next_actions"][0]["drift"]["reason"] == "never verified"
    assert result["drifted"] == 2


def test_a_lesson_no_observed_check_backs_is_marked_unchecked_in_every_tier(tmp_path):
    """#222: drift marks only lessons whose governed files are here, so a lesson with no files,
    or files elsewhere, was briefed like a proven one whether or not any check had run. It is
    marked unchecked, counted apart from drift's count; an observed check, a warning to avoid
    and drift's own verdict are not marked."""
    import datetime as dt
    import subprocess

    from okl import drift
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "new_module.py").write_text("x = 1\n")
    at = int(dt.datetime(2026, 10, 31, 12, 0, tzinfo=dt.UTC).timestamp() * 1000)
    evidence = "`pytest -q -k x` exit 0, matched 'passed' on commit abcdef1 @ 2026-10-31T12:00Z"
    result = {
        "rules": [
            {"id": "note", "scope": "org", "files": None, "verified_at": None},
            {"id": "proven", "scope": "org", "files": None, "verified_at": at, "verified_by": evidence,
             "verified_commit": "abcdef1"},
            {"id": "bare-stamp", "scope": "org", "files": None, "verified_at": at, "verified_by": None},
            {"id": "elsewhere", "scope": "org", "files": "src/**/*.cs", "verified_at": None},
            {"id": "new", "scope": "repo:s", "files": "new_module.py", "verified_at": None},
        ],
        "live_retractions": [{"id": "gone", "scope": "org", "status": "retracted", "verified_at": None}],
        "also_matched": [{"id": "listed", "title": "t", "fix": "f", "scope": "org", "files": None,
                          "verified_at": None}],
        "next_actions": [{"id": "note"}],
    }
    assert drift.annotate_briefing(result, "s", str(tmp_path)) == 1   # drift's count: "new" alone
    unchecked = {r["id"] for key in ("rules", "also_matched", "live_retractions") for r in result[key]
                 if r.get("proof") == "unchecked"}
    assert unchecked == {"note", "bare-stamp", "elsewhere", "listed"}, unchecked
    assert result["unchecked"] == 4 and result["drifted"] == 1
    assert result["next_actions"][0]["proof"] == "unchecked"


def test_the_briefing_says_which_lessons_no_check_backs(store, tmp_path):
    """#222 end to end: the mark on the lesson's line, one footer that says what it means, and
    the count in the person's line; a lesson that passed a check is not marked."""
    import datetime as dt
    import subprocess

    from okl import drift
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    nid = core.record(store, type="Rule", title="rotate the webhook signing secret every quarter",
                      scope="org", fix="rotate the webhook signing secret before it expires")
    res = core.check(store, repo="s", task="rotate the webhook signing secret")
    drift.annotate_briefing(res, "s", str(tmp_path))
    text = core.render_check_for_agent(res)
    assert f"[{nid}] *(UNCHECKED)*" in text, text
    assert "1 lesson(s) marked UNCHECKED have no observed check behind them" in text, text
    assert "1 unchecked" in core.briefing_notice(res)
    # The compact path prints no footer, so it says once what the mark means (review of #316).
    assert "UNCHECKED: no observed check backs that lesson" in core.render_actions_only(res)
    # Once a check is observed, as okl verify stamps it, the mark and the footer go.
    minute = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%MZ")
    core.verify(store, nid, f"`true` exit 0, matched '' on commit abcdef1 @ {minute}", commit="abcdef1")
    res = core.check(store, repo="s", task="rotate the webhook signing secret")
    drift.annotate_briefing(res, "s", str(tmp_path))
    text = core.render_check_for_agent(res)
    assert "UNCHECKED" not in text and "unchecked" not in (core.briefing_notice(res) or ""), text
    assert "UNCHECKED" not in core.render_actions_only(res)


def test_proof_eligibility_is_what_the_mark_and_its_receipt_count():
    """One test for what the UNCHECKED mark can reach, which the size receipt counts as its
    denominator: advice with its proof fields, live, and with no drift verdict (review of #316)."""
    from okl import drift
    assert drift.proof_eligible({"type": "Rule", "verified_at": None}, None)
    assert not drift.proof_eligible({"type": "Rule", "verified_at": None}, {"reason": "never verified"})
    assert not drift.proof_eligible({"type": "Retraction", "verified_at": None}, None)
    assert not drift.proof_eligible({"type": "Rule", "verified_at": None, "status": "superseded"}, None)
    assert not drift.proof_eligible({"type": "Rule"}, None)                    # an older service's entry


def test_a_second_tier_line_carries_the_proof_mark_and_no_drift_mark():
    """The one-line tier sends no governed files, so drift never judges it; a drift tag on its
    line was dead code that contradicted that (review of #316)."""
    line = core._also_line({"id": "a", "title": "t", "fix": "f", "proof": "unchecked",
                            "drift": {"reason": "never verified"}})
    assert "*(UNCHECKED)*" in line and "UNVERIFIED" not in line


def test_the_persons_line_counts_unchecked_lessons_listed_without_any_in_full():
    """With nothing shown in full and one unchecked lesson listed, the line returned early and
    never counted it (review of #316)."""
    result = {"match_count": 0, "also_matched": [{"id": "a", "title": "t", "fix": "f", "proof": "unchecked"}],
              "unchecked": 1}
    assert core.briefing_notice(result).endswith("none close enough to show in full · 1 unchecked")


def test_only_advice_is_marked_and_an_older_service_marks_nothing(tmp_path):
    """Review of #316: a Retraction record, whose status is None, was marked UNCHECKED, so a
    warning read as unproven advice; a tag declaration was marked in the second tier and not in
    full; and a service older than the mark, which sends no proof fields, had every listed
    lesson marked. The second tier carries no governed files, so drift spends no git call on
    it."""
    import subprocess

    from okl import drift
    from okl.store import Node
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "governed.py").write_text("x = 1\n")
    entry = core._also_entry(Node(type="Rule", title="t", scope="org", files="governed.py", fix="f"))
    assert "files" not in entry and entry["verified_at"] is None
    result = {
        "live_retractions": [{"id": "withdrawn", "type": "Retraction", "scope": "org", "verified_at": None}],
        "in_scope_tombstones": [{"id": "old-name", "type": "Tombstone", "scope": "org", "verified_at": None}],
        "also_matched": [
            {"id": "a-tag", "type": "Vocabulary", "title": "t", "fix": "", "verified_at": None},
            {"id": "a-claim", "type": "Retraction", "title": "t", "fix": "", "verified_at": None},
            {"id": "from-0.9", "type": "Rule", "title": "t", "fix": "f"},         # no proof fields
            {**entry, "id": "listed"},
        ],
    }
    assert drift.annotate_briefing(result, "s", str(tmp_path)) == 0          # no drift on the second tier
    marked = {r["id"] for v in result.values() if isinstance(v, list) for r in v if r.get("proof")}
    assert marked == {"listed"} and result["unchecked"] == 1, marked


def test_the_hygiene_report_counts_a_check_as_the_briefing_does(monkeypatch):
    """A stored check with no `okl verify` evidence is no check: the briefing marks the lesson
    UNCHECKED, and the report listed it as checked (review of #316)."""
    import datetime as dt
    monkeypatch.delenv("OKL_BRIEFING_LOG", raising=False)
    s = Store("sqlite:///:memory:")
    hand = core.record(s, type="Rule", scope="org", title="put the ownership predicate in the WHERE clause")
    s.add_node(dataclasses.replace(s.get_node(hand), verified_by="checked by hand"))   # a seed-style stamp
    proven = core.record(s, type="Rule", scope="org", title="rotate the webhook signing secret every quarter")
    core.record(s, type="Rule", scope="org", title="close every sqlite connection you open")
    minute = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%MZ")
    core.verify(s, proven, f"`true` exit 0, matched '' on commit abcdef1 @ {minute}", commit="abcdef1")
    for task in ("add the ownership predicate to the query", "rotate the webhook signing secret"):
        core.record_briefing(s, "app", core.check(s, "app", task))
    report = core.exposure_report(s, "app")
    checked = {r["id"]: r["checked"] for r in report["most_shown"]}
    assert checked == {hand: False, proven: True}, checked
    assert [r["id"] for r in report["most_shown_unchecked"]] == [hand]
    # A retracted lesson is briefed as one to avoid, so it is never offered for a check.
    core.retire(s, hand, reason="wrong")
    core.record_briefing(s, "app", core.check(s, "app", "add the ownership predicate to the query"))
    assert core.exposure_report(s, "app")["most_shown_unchecked"] == []
    s.close()


def test_drift_compares_the_commit_a_check_passed_at_not_the_clock(store, tmp_path, monkeypatch, capsys):
    """#102: drift compared a governed file's last commit TIME with verified_at. Git keeps
    commit time to the second, so a change committed in the same second as the check was
    missed, and a commit stamped by a clock running ahead read as a change the check never
    saw. `okl verify` now records the commit the check passed at, and the gate and the
    briefing both diff the governed files there against HEAD. The tests used to sleep past
    the second, which hid the gap; here the commit dates are pinned so each case is exact."""
    import json
    import subprocess

    from okl import drift
    from okl.cli import main
    from okl.client import Client
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN", "OKL_QUIET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def commit(msg, at=None):
        env = {**os.environ}
        if at is not None:
            env.update(GIT_COMMITTER_DATE=f"@{at} +0000", GIT_AUTHOR_DATE=f"@{at} +0000")
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", msg],
                       check=True, env=env)

    def edit(text):
        (tmp_path / "orders.py").write_text(text)

    subprocess.run(["git", "init", "-q", "."], check=True)
    edit("SCOPED = True\n"); subprocess.run(["git", "add", "-A"], check=True); commit("init")
    assert main(["init", "--repo", "s", "--no-claude", "--no-seed"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "scoped",
                 "--title", "Order lookups are scoped to the customer", "--files", "orders.py"]) == 0
    check = ["verify", "scoped", "--run", "grep -q 'SCOPED = True' orders.py && echo OK", "--expect", "OK"]

    def node():
        return {n.id: n for n in Client().all_nodes()}["scoped"]

    def drifted():
        return [h.node_id for h in drift.scan_drift(Client().all_nodes(), "s", str(tmp_path))[0]]

    # ARRANGE — a passing check records the commit it ran at, in the record and its evidence.
    assert main(check) == 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    n = node()
    assert n.verified_commit == head and f" on commit {head[:12]} @ " in n.verified_by, n.verified_by
    capsys.readouterr()

    # ASSERT (1) — the #102 case: the governed file changes in the SAME second as the check.
    # Comparing times saw last <= verified_at and missed it; the commit diff does not, and the
    # gate and the briefing agree.
    edit("SCOPED = False\n"); commit("drop the scope", at=n.verified_at // 1000)
    assert drifted() == ["scoped"]
    assert main(["check", "--task", "order lookups scoped to the customer", "--format", "hook"]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "STALE — orders.py changed" in ctx and "re-run its check (okl reverify)" in ctx, ctx

    # ASSERT (2) — the reverse: a commit stamped an hour AHEAD by a fast clock, then checked.
    # Comparing times called that a change the check never saw; the check ran on it.
    edit("SCOPED = True\n"); commit("restore", at=n.verified_at // 1000 + 3600)
    assert main(check) == 0
    assert drifted() == []

    # ASSERT (3) — content, not history: a change and its revert leave the file as checked.
    edit("SCOPED = False\n"); commit("break")
    edit("SCOPED = True\n"); commit("revert")
    assert drifted() == []

    # ASSERT (4) — a commit this clone does not have (a squashed branch, a shallow fetch)
    # falls back to comparing times. Each stamp carries evidence shaped as `okl verify`
    # writes it, because since #20 a stamp with none is drift on its own. A value that is
    # not a commit name can never be bound into that evidence, so it is drift before git
    # is ever asked about it, and git writes nothing for it.
    import datetime as _dt

    def evidence(at_ms, commit):
        minute = _dt.datetime.fromtimestamp(at_ms // 1000, tz=_dt.UTC).strftime("%Y-%m-%dT%H:%MZ")
        return f"`grep` exit 0, matched 'OK' on commit {commit[:12]} @ {minute}"
    leak = tmp_path / "leak"
    rules = [Node(type="Rule", title="t", scope="repo:s", files="orders.py", verified_at=1,
                  verified_commit="0" * 40, verified_by=evidence(1, "0" * 40), id="gone"),
             Node(type="Rule", title="t", scope="repo:s", files="orders.py", verified_at=10**13,
                  verified_commit="0" * 40, verified_by=evidence(10**13, "0" * 40),
                  id="checked-later"),
             Node(type="Rule", title="t", scope="repo:s", files="orders.py", verified_at=1,
                  verified_commit=f"--output={leak}", id="hostile")]
    hits = drift.scan_drift(rules, "s", str(tmp_path))[0]
    assert sorted(h.node_id for h in hits) == ["gone", "hostile"] and not leak.exists()
    nid = core.record(store, type="Rule", title="t", scope="org")
    with pytest.raises(ValueError, match="git object name"):
        core.verify(store, nid, "`true` exit 0 @ 2026-10-03T18:42Z", commit="HEAD~1")

    # ASSERT (5) — a check run against uncommitted edits says so: the stamp is the commit
    # without them, so the lesson will read as changed once they are committed.
    edit("SCOPED = True  # edited\n"); capsys.readouterr()
    assert main(check) == 0
    assert "uncommitted changes to orders.py" in capsys.readouterr().err


def test_drift_reports_this_repos_lessons_whose_files_no_longer_exist(tmp_path, monkeypatch, capsys):
    """#109: a lesson governing src/components/PixelGlyph.astro, deleted on 2026-09-22, was
    reported OK. Drift sees the deletion as the last change, and a lesson stamped after it
    reads as unchanged, so it watched nothing and nothing said so. It is reported now, as a
    finding beside the drift rather than drift: what to do with it is a decision."""
    import subprocess

    from okl import drift
    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "src").mkdir(); (tmp_path / "src" / "app.py").write_text("x = 1\n")
    (tmp_path / "Glyph.astro").write_text("<svg/>\n")
    subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "i"], check=True)
    subprocess.run([*git, "rm", "-q", "Glyph.astro"], check=True); subprocess.run([*git, "commit", "-qm", "rm"], check=True)

    def rule(id, files, scope="repo:s", repo="s"):
        return Node(type="Rule", title=id, scope=scope, repo=repo, files=files, verified_at=1, id=id)
    rules = [rule("deleted", "Glyph.astro"),                            # gone: reported
             rule("org-but-ours", "Glyph.astro", scope="org"),         # recorded here: reported
             rule("never-existed", "src/*.zz"),                        # matches nothing: reported
             rule("exists", "src/app.py"), rule("glob", "src/*.py"),   # present: quiet
             rule("folder", "src"), rule("mixed", "Glyph.astro, src/app.py"),
             rule("elsewhere", "src/**/*.cs", scope="org", repo="other"),  # another repo's: quiet
             # git's default pathspec gives ** no special meaning, so src/**/*.py needs a
             # subfolder and misses src/app.py, in drift's own `git log` as here. Reported,
             # since drift cannot see that file either; making ** optional belongs in both.
             rule("recursive", "src/**/*.py")]
    assert [n.id for n in drift.governs_nothing(rules, "s", str(tmp_path))] == \
        ["deleted", "org-but-ours", "never-existed", "recursive"]
    assert drift.governs_nothing(rules, "s", str(tmp_path / "not-a-repo")) == []   # git can't say

    # Through the CLI: reported under the drift output, exit code untouched.
    assert main(["init", "--repo", "s", "--no-claude", "--no-seed"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "pixel",
                 "--title", "Pixel shapes taper one cell per row", "--files", "Glyph.astro"]) == 0
    capsys.readouterr()
    assert main(["drift"]) == 0
    out = capsys.readouterr().out
    assert "1 lesson(s) govern files that match nothing committed here" in out and "[pixel]" in out, out


def test_verify_without_a_check_suggests_one_and_drift_says_what_to_do(tmp_path, monkeypatch, capsys):
    """Drift used to print `okl verify <id> --run "<a check that fails if the rule is broken>"
    --expect "<its success signal>"` under every stale lesson, and a user asked how they were
    supposed to know any of it. `okl verify <id>` on its own now shows the lesson, the files
    it covers and the tests that already mention them, with the command to run, and stamps
    nothing; drift says once, in plain words, how to re-check."""
    import subprocess

    from okl.cli import main
    from okl.client import Client
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "pkg").mkdir(); (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "evaluator.py").write_text("def hit(paths): return any(paths)\n")
    (tmp_path / "tests" / "test_evaluator.py").write_text("from pkg import evaluator\n")
    (tmp_path / "tests" / "test_other.py").write_text("x = 1\n")
    subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "i"], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "hit",
                 "--title", "Retrieval hit counts every evidence path", "--fix", "count tool evidence too",
                 "--files", "pkg/evaluator.py"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "lonely",
                 "--title", "Nothing tests this", "--files", "pkg/unseen.py"]) == 0
    capsys.readouterr()

    # ASSERT (1) — the lesson, its files, the test that mentions them, and the command.
    assert main(["verify", "hit"]) == 2
    out = capsys.readouterr().out
    assert "Retrieval hit counts every evidence path" in out and "covers: pkg/evaluator.py" in out
    assert "tests/test_evaluator.py" in out and "tests/test_other.py" not in out, out
    assert "okl verify hit --run 'pytest -q tests/test_evaluator.py' --expect passed" in out, out
    assert "ask your agent" in out

    # ASSERT (2) — nothing was stamped; for a lesson no test names, it reports a search miss,
    # not that no check exists (a test may drive the command without naming the file).
    assert {n.id: n for n in Client().all_nodes()}["hit"].verified_at is None
    assert main(["verify", "lonely"]) == 2
    assert "No test mentions those files by name" in capsys.readouterr().out

    # ASSERT (3) — an unknown id says where ids come from.
    assert main(["verify", "nope"]) == 2
    assert "show ids in brackets" in capsys.readouterr().err

    # ASSERT (4) — drift says what to do in plain words, with no placeholder to fill in.
    main(["drift"])
    out = capsys.readouterr().out
    assert "re-check the stale okl lessons" in out and "<a check that fails" not in out, out



def test_a_suggested_check_quotes_a_hostile_test_filename(tmp_path, monkeypatch, capsys):
    """The suggestion is a command the user pastes, and `okl verify --run` hands its value to
    a shell. A tracked test file can be named anything, and `git grep -l` prints a space or a
    semicolon in a path as-is, so an unquoted path would carry shell syntax into what the
    user runs (CodeRabbit on #115, CWE-78). The path must reach pytest as one argument."""
    import shlex
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    # ARRANGE — a repo whose only test that mentions the governed file has a hostile name.
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "."], check=True)
    (tmp_path / "pkg").mkdir(); (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "evaluator.py").write_text("def hit(paths): return any(paths)\n")
    hostile = "tests/test_x; touch pwned.py"
    (tmp_path / hostile).write_text("from pkg import evaluator\n")
    subprocess.run([*git, "add", "-A"], check=True); subprocess.run([*git, "commit", "-qm", "i"], check=True)
    assert main(["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]) == 0
    assert main(["record", "--type", "Rule", "--scope", "repo", "--id", "hit",
                 "--title", "Retrieval hit counts every evidence path", "--files", "pkg/evaluator.py"]) == 0
    capsys.readouterr()

    # ACT — ask for a suggestion.
    assert main(["verify", "hit"]) == 2
    line = next(ln.strip() for ln in capsys.readouterr().out.splitlines()
                if ln.strip().startswith("okl verify "))

    # ASSERT — split as a shell would, the command is okl verify with the --run value intact,
    # and that value, split again by the shell okl verify uses, keeps the path as one argument.
    argv = shlex.split(line)
    assert argv[:3] == ["okl", "verify", "hit"] and argv[3] == "--run", argv
    assert argv[5:] == ["--expect", "passed"], argv
    assert shlex.split(argv[4]) == ["pytest", "-q", hostile], argv[4]

def test_init_no_ci_skips_the_workflow_and_remembers_it(tmp_path, monkeypatch, capsys):
    """#111: init always wrote .github/workflows/okl-verify.yml. In a private repo that
    workflow spends the account's Actions minutes on every push, and deleting it did not
    last, because init restores missing files by design. --no-ci skips it and is recorded
    in .okl/config.json, so a later plain init keeps skipping it; --ci turns it back on."""
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "."], check=True)
    wf = tmp_path / ".github" / "workflows" / "okl-verify.yml"
    base = ["init", "--repo", "r", "--no-claude", "--no-seed"]

    assert main([*base, "--no-ci"]) == 0
    assert not wf.exists() and json.loads((tmp_path / ".okl" / "config.json").read_text())["ci"] is False
    assert main(base) == 0 and not wf.exists(), "a later plain init must keep skipping it"
    capsys.readouterr()
    assert main([*base, "--dry-run"]) == 0 and "no CI workflow" in capsys.readouterr().out
    main(["doctor"])
    assert "drift is not gated in CI here" in capsys.readouterr().out
    assert main([*base, "--ci"]) == 0 and wf.exists(), "--ci turns it back on"
    # doctor is a diagnostic: a corrupt config must not end it in a traceback (CodeRabbit on #112)
    (tmp_path / ".okl" / "config.json").write_text("{not json")
    main(["doctor"])



def test_init_rerun_keeps_the_configured_repo_name(tmp_path, monkeypatch, capsys):
    """Re-running init upgrades hook copies, and it used to rename the repo to its folder
    name: a repo configured as "quartzose" in a folder named "Quartzose" lost its
    repo-scoped lessons on every upgrade. It now keeps the configured name; only an
    explicit --repo renames, and says what that costs. A repo nested inside another okl
    repo still gets its own folder's name, not its parent's."""
    import subprocess

    from okl.cli import main
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    repo_dir = tmp_path / "Quartzose"; repo_dir.mkdir(); monkeypatch.chdir(repo_dir)
    subprocess.run(["git", "init", "-q", "."], check=True)
    cfg = repo_dir / ".okl" / "config.json"
    flags = ["--no-claude", "--no-seed", "--no-ci"]
    assert main(["init", "--repo", "quartzose", *flags]) == 0
    capsys.readouterr()

    # ASSERT (1) — a plain re-run, and its dry run, keep the configured name.
    assert main(["init", *flags, "--dry-run"]) == 0
    assert "okl init --repo quartzose" in capsys.readouterr().out
    assert main(["init", *flags]) == 0
    assert json.loads(cfg.read_text())["repo"] == "quartzose"
    assert "renamed" not in capsys.readouterr().out
    # (2) an explicit --repo still renames, and says what it costs.
    assert main(["init", "--repo", "renamed", *flags]) == 0
    assert json.loads(cfg.read_text())["repo"] == "renamed"
    assert "repo renamed quartzose → renamed" in capsys.readouterr().out
    # (3) a new repo nested inside this one takes its own folder's name, silently.
    nested = repo_dir / "inner"; nested.mkdir(); monkeypatch.chdir(nested)
    subprocess.run(["git", "init", "-q", "."], check=True)
    assert main(["init", *flags]) == 0
    assert json.loads((nested / ".okl" / "config.json").read_text())["repo"] == "inner"
    assert "renamed" not in capsys.readouterr().out

def test_the_verified_commit_is_bound_to_its_evidence_and_older_entries_still_read(tmp_path):
    """Drift now trusts the recorded commit to clear a rule, so a committed snapshot must not
    let it be edited on its own, any more than the timestamp can be. The commit is written
    into the evidence BEFORE the stamp: that binds it, and keeps entries written before #102,
    and okl versions older than it reading the evidence the same way."""
    import re
    import sqlite3
    from datetime import datetime

    from okl import drift
    from okl.cli.verification import _stored_check
    sha = "a1b2c3d4e5f6" + "0" * 28
    at = int(datetime(2026, 10, 3, 18, 42, 30, tzinfo=UTC).timestamp() * 1000)
    new = {"id": "r", "title": "t", "scope": "org", "files": "a.py", "verified_at": at,
           "verified_by": "`pytest -q` exit 0, matched 'passed' on commit a1b2c3d4e5f6 @ 2026-10-03T18:42Z",
           "verified_commit": sha}
    old = {**new, "verified_by": "`pytest -q` exit 0, matched 'passed' @ 2026-10-03T18:42Z",
           "verified_commit": None}

    # ASSERT (1) — both shapes are trusted, and reverify finds the stored check in each.
    assert drift.stamp_problem(new) is None and drift.stamp_problem(old) is None
    assert _stored_check(new["verified_by"]) == _stored_check(old["verified_by"]) == ("pytest -q", "passed")
    assert _stored_check("`true` exit 0 on commit a1b2c3d4e5f6 @ 2026-10-03T18:42Z") == ("true", None)

    # ASSERT (2) — pointing the commit somewhere else by hand is refused, like the stamp.
    assert "does not match the commit its evidence names" in drift.stamp_problem(
        {**new, "verified_commit": "f" * 40})

    # ASSERT (3) — an okl older than #102 looks for the stamp at the very end, and finds it.
    assert re.search(r"@ (\d{4}-\d\d-\d\dT\d\d:\d\dZ)$", new["verified_by"])

    # ASSERT (4) — the snapshot carries the commit, and reading it back keeps it.
    nodes, problems = drift.nodes_from_snapshot({"format": drift.SNAPSHOT_FORMAT, "rules": [new, old]})
    assert problems == [] and [n.verified_commit for n in nodes] == [sha, None]

    # ASSERT (5) — a store created before the column existed gains it on open, with nothing
    # to run, and its rows read as having recorded no commit until they are verified again.
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE node(id TEXT PRIMARY KEY, type TEXT NOT NULL, scope TEXT NOT NULL,
        repo TEXT, title TEXT NOT NULL, body TEXT, status TEXT, found_by TEXT, verified_at INTEGER,
        ttl_days INTEGER, owner TEXT, files TEXT, symptom TEXT, fix TEXT, tags TEXT,
        verified_by TEXT, applies_to TEXT, created_at INTEGER NOT NULL)""")
    c.execute("INSERT INTO node(id, type, scope, title, verified_at, created_at) "
              "VALUES('old', 'Rule', 'org', 'an old rule', 1, 1)")
    c.commit(); c.close()
    s = Store(f"sqlite:///{db}")
    assert s.get_node("old").verified_commit is None
    core.verify(s, "old", new["verified_by"], commit=sha)
    assert Store(f"sqlite:///{db}").get_node("old").verified_commit == sha


def test_stack_detection(tmp_path):
    """Stacks are read from manifest files (a .csproj, package.json, requirements.txt and
    the dependencies inside them), each paired with the file that showed it."""
    from okl.cli.install import _detect_stacks
    (tmp_path / "api").mkdir(); (tmp_path / "api" / "Api.csproj").write_text("<Project/>")
    (tmp_path / "package.json").write_text('{"dependencies": {"react": "^19.0.0"}}')
    (tmp_path / "requirements.txt").write_text("langchain\nrasterio\n")
    assert [t for t, _ in _detect_stacks(tmp_path)] == ["dotnet", "react", "python", "python-rag", "geospatial"]
    assert _detect_stacks(tmp_path / "api") == [("dotnet", "Api.csproj")]


def test_stack_detection_reads_manifests_up_to_two_folders_down(tmp_path):
    """A monorepo keeps its UI or its service a level or two in, and only the root's
    package.json and Python manifests were read, so its React app was never detected and the
    frontend pack never offered (#375). Dependency folders stay skipped, the depth stops at
    two, and a root manifest is still the one named when it shows the stack."""
    from okl.cli.install import _detect_stacks

    def stacks(root):
        return dict(_detect_stacks(root))

    # ARRANGE / ASSERT (1) — a React app two folders down
    mono = tmp_path / "mono"
    (mono / "app" / "web").mkdir(parents=True)
    (mono / "app" / "web" / "package.json").write_text('{"dependencies": {"react": "^19.0.0"}}')
    assert stacks(mono) == {"react": "app/web/package.json"}

    # (2) — one inside node_modules, or three folders down, is not read
    deps = tmp_path / "deps"
    (deps / "node_modules" / "x").mkdir(parents=True)
    (deps / "node_modules" / "x" / "package.json").write_text('{"dependencies": {"react": "1"}}')
    (deps / "a" / "b" / "c").mkdir(parents=True)
    (deps / "a" / "b" / "c" / "package.json").write_text('{"dependencies": {"react": "1"}}')
    assert stacks(deps) == {}

    # (3) — a root manifest is the one named when it shows the stack; a nested one still
    # shows what the root does not
    both = tmp_path / "both"
    (both / "app" / "web").mkdir(parents=True)
    (both / "package.json").write_text('{"dependencies": {"react": "^19.0.0"}}')
    (both / "app" / "web" / "package.json").write_text('{"dependencies": {"react": "^18.0.0"}}')
    (both / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    (both / "services" / "rag").mkdir(parents=True)
    (both / "services" / "rag" / "requirements.txt").write_text("langchain\n")
    assert stacks(both) == {"react": "package.json", "python": "pyproject.toml",
                            "python-rag": "services/rag/requirements.txt"}

    # (4) — below the root, path order across every manifest name: a/requirements.txt before
    # z/pyproject.toml, not each name's own sort (CodeRabbit on #386)
    nested = tmp_path / "nested"
    (nested / "a").mkdir(parents=True); (nested / "z").mkdir()
    (nested / "a" / "requirements.txt").write_text("requests\n")
    (nested / "z" / "pyproject.toml").write_text("[project]\nname = 'z'\n")
    assert stacks(nested) == {"python": "a/requirements.txt"}


def test_stack_detection_never_lists_a_skipped_folder(tmp_path, monkeypatch):
    """Globbing `*/*/package.json` walked every package under node_modules/ only to drop it,
    thousands of folders in a JS repo; a skipped folder is now never opened (CodeRabbit on #386)."""
    import pathlib

    from okl.cli.install import _detect_stacks
    for pkg in ("left-pad", "react"):
        (tmp_path / "node_modules" / pkg).mkdir(parents=True)
        (tmp_path / "node_modules" / pkg / "package.json").write_text('{"dependencies": {"react": "1"}}')
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text("{}")
    opened: list[str] = []
    real = pathlib.Path.iterdir
    def spy(self):
        opened.append(self.name)
        return real(self)
    monkeypatch.setattr(pathlib.Path, "iterdir", spy)

    assert dict(_detect_stacks(tmp_path)) == {"frontend": "web/package.json"}
    assert "node_modules" not in opened and ".venv" not in opened, opened


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root reads any file")
def test_stack_detection_steps_over_what_it_cannot_read(tmp_path):
    """A folder it cannot open (a bind-mounted database's, owned by the container's user) made
    is_file() raise PermissionError, and `okl init` failed; a manifest it cannot read is no
    evidence of a stack. Real permissions, not a stub: is_file()'s own handling is the point."""
    from okl.cli.install import _detect_stacks, _mentions
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"dependencies": {"react": "18"}}')
    (tmp_path / "data" / "postgres").mkdir(parents=True)
    (tmp_path / "data" / "postgres" / "pyproject.toml").write_text("[project]")
    (tmp_path / "data" / "postgres" / "pyproject.toml").chmod(0)       # unreadable file
    (tmp_path / "locked").mkdir()
    (tmp_path / "locked" / "package.json").write_text("{}")
    (tmp_path / "locked").chmod(0)                                       # unopenable folder
    try:
        assert dict(_detect_stacks(tmp_path)) == {"react": "web/package.json"}
        # read between the listing and the read (it changed hands): it shows nothing
        assert not _mentions(tmp_path / "data" / "postgres" / "pyproject.toml", ("project",))
    finally:
        (tmp_path / "locked").chmod(0o755)
        (tmp_path / "data" / "postgres" / "pyproject.toml").chmod(0o644)


def test_every_record_that_wins_a_slot_is_shown(tmp_path):
    """A record that wins one of the briefing's top-k slots must appear in it.

    Decision, Entity, a live Claim and non-threat PriorArt had no bucket: they took a slot
    and vanished, uncounted. A Decision whose own title was the task made the top 12 and
    never reached the agent, while the README promised decisions are briefed.
    """
    from okl.store import NODE_TYPES
    s = Store(f"sqlite:///{tmp_path}/t.db")
    ids = {}
    for t in sorted(NODE_TYPES):
        if t == "Vocabulary":
            continue
        ids[t] = core.record(s, type=t, scope="org", title=f"zebra ledger {t} record",
                             body="zebra ledger body")
    r = check_floor(s, repo="r", task="zebra ledger")
    shown = {it["id"] for k, v in r.items() if isinstance(v, list) and k != "next_actions"
             for it in v if isinstance(it, dict) and "id" in it}
    missing = sorted(t for t, i in ids.items() if i not in shown)
    assert not missing, f"won a slot but appear in no section: {missing}"
    text = core.render_check_for_agent(r)
    assert "Decisions" in text and "zebra ledger Decision record" in text, text


def test_record_refuses_a_self_awarded_verified_stamp(tmp_path, monkeypatch):
    """`okl record --verified` stamped a lesson verified with no evidence at all, while the
    README said live verification refused it and the shipped encoding-loop skill told agents
    to pass it. A launch post claiming "never by assertion" was only true in CI. The flag is
    now refused (exit 2, nothing written); `okl verify` is the only live way to a stamp.
    """
    import subprocess
    import sys
    src = str(Path(__file__).resolve().parents[1] / "src")
    monkeypatch.chdir(tmp_path)
    env = {**os.environ, "PYTHONPATH": src, "HOME": str(tmp_path)}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)

    def okl(*a):
        return subprocess.run([sys.executable, "-m", "okl", *a], cwd=tmp_path, env=env,
                              capture_output=True, text=True)

    assert okl("init", "--repo", "t", "--no-claude").returncode == 0
    r = okl("record", "--type", "Rule", "--scope", "repo", "--title", "self-stamped", "--verified")
    assert r.returncode == 2 and r.stdout == "", (r.returncode, r.stdout)
    assert "okl verify" in r.stderr and "okl seed" in r.stderr, r.stderr
    assert "self-stamped" not in okl("search", "self-stamped").stdout, "refused means nothing written"
    # The honest path still works: record, then verify with an observed check.
    r = okl("record", "--type", "Rule", "--scope", "repo", "--title", "checked rule")
    assert r.returncode == 0, r.stderr
    nid = r.stdout.strip().splitlines()[-1]
    v = okl("verify", nid, "--run", f"{shlex.quote(sys.executable)} -c \"print('CHECK OK')\"", "--expect", "CHECK OK")
    assert v.returncode == 0 and "evidence:" in v.stdout, (v.stdout, v.stderr)


def test_the_suite_is_deaf_to_a_real_store_named_in_the_environment(store):
    """conftest strips OKL_DATABASE_URL / OKL_SERVICE_URL / OKL_TOKEN for every test.
    Proven by the incident it prevents: with the variable exported, a test that writes to
    a "throwaway" Client would land in the real store. Here it lands in a temp one."""
    import os
    assert all(v not in os.environ for v in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"))


def test_a_tests_own_undo_keeps_the_suite_deaf_to_a_real_store(monkeypatch):
    """`monkeypatch.undo()` reverts every change made through that fixture. conftest's
    protections went through the same one, so a test that called it got a developer's exported
    store back for the rest of its body (CodeRabbit on #380). They have their own now."""
    import os
    socket = os.environ["OKL_WARM_SOCKET"]
    monkeypatch.setenv("OKL_DATABASE_URL", "sqlite:///never-written.db")
    monkeypatch.undo()
    assert "OKL_DATABASE_URL" not in os.environ
    assert os.environ.get("OKL_WARM_SOCKET") == socket
