"""`okl push`: a repo's lessons copied to a deployed okl service, one way (#504).

The review on a pull request reads only okl's seed packs in CI, since a runner cannot see the
gitignored local store. A deployed service holds a copy that the local store pushes to, and CI
reads the copy. These run the real client against the real service app in this process.
"""
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import pytest

from okl import core
from okl.cli import main
from okl.cli.install import _push_refusal
from okl.client import Client, _same_row
from okl.store import Edge, Node, Store

ROOT = Path(__file__).resolve().parent.parent
TARGET = "https://okl.test"
GIT = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]


@pytest.fixture
def deployed(tmp_path, monkeypatch, serve_in_process):
    """A deployed service that needs the token `s3cret`, with an empty store, and a repo set up
    with okl in the current directory whose local store holds the lessons to push."""
    from okl.service import create_app
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    copy = Store("sqlite:///:memory:")
    seen = serve_in_process(create_app(store=copy, copy=True))     # a copy, as CI reads
    monkeypatch.delenv("OKL_TOKEN")
    repo = tmp_path / "repo"
    (repo / ".okl").mkdir(parents=True)
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(repo)
    seen.copy, seen.repo = copy, repo
    return seen


def _fill(local: Client) -> dict[str, str]:
    """A declared tag and a lesson that carries it, a retired lesson, one with proof, and an edge."""
    store = local._local_store()
    core.record(store, type="Vocabulary", title="golang", scope="org")
    tagged = core.record(store, type="Rule", title="Close the response body", scope="org", tags="golang",
                         fix="defer resp.Body.Close()", id="close-the-body")
    wrong = core.record(store, type="Rule", title="Always retry", scope="repo:r", id="always-retry")
    core.retire(store, wrong, "it retried a payment")
    store.add_node(Node(id="proven", type="Rule", title="Pin the linter", scope="org", verified_at=1_700_000_000_000,
                        verified_by="`ruff --version` exit 0", verified_commit="abc1234", created_at=1_600_000_000_000))
    store.add_edge(Edge(src=tagged, rel="SUPERSEDES", dst=wrong, created_at=1_650_000_000_000))
    return {"tagged": tagged, "wrong": wrong}


def _rows(store: Store) -> list[dict]:
    return sorted((asdict(n) for n in store.all_nodes()), key=lambda r: r["id"])


# Every route of the service that changes a lesson, with a body it takes and the word docs/DEPLOY.md
# uses for it: what a copy refuses. A route the service gains is a write or is not, and says so here.
def _writes(ids: dict[str, str]) -> dict[str, tuple[dict, str]]:
    return {"/record": ({"type": "Rule", "title": "t", "scope": "org"}, "recording"),
            "/update": ({"id": ids["tagged"], "fields": {"fix": "something else"}}, "updating"),
            "/retire": ({"id": ids["tagged"], "reason": "decided on the copy"}, "retiring"),
            "/link": ({"src": ids["tagged"], "rel": "SUPERSEDES", "dst": "proven"}, "linking"),
            "/unlink": ({"src": ids["tagged"], "rel": "SUPERSEDES", "dst": "proven"}, "unlinking"),
            "/verify": ({"id": "proven", "evidence": "`true` exit 0"}, "verifying a lesson"),
            "/check-run": ({"id": "proven", "passed": True, "command": "true", "outcome": "exit 0"},
                           "logging a check")}
NOT_WRITES = {"/check", "/search", "/sync"}       # a read, and the push itself


def _doc(path: str, start: str = "", end: str = "") -> str:
    """A doc's text, whitespace and the `#` that opens a comment line collapsed, from the line that
    starts `start` to the next that starts `end` (the whole file when none is given): the shape its
    prose has once it is wrapped or sits in a command's comments."""
    text = (ROOT / path).read_text()
    if start:
        text = re.search(rf"^{re.escape(start)}.*?(?=^{re.escape(end)}|\Z)", text, re.S | re.M)[0]
    return " ".join(text.replace("#", " ").split())


def test_a_push_copies_every_row_as_the_local_store_holds_it(deployed, capsys):
    """Each lesson arrives whole: its id, times, status and proof as the local store has them,
    which `record` on the service would have stamped anew. The tag's declaration goes first, or
    the lesson that carries the tag would be refused. The target and token are remembered, and
    the token is never printed."""
    local = Client()
    _fill(local)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    out = capsys.readouterr().out
    assert "pushed 4 lesson(s) and 1 edge(s) to okl.test" in out and "s3cret" not in out
    assert _rows(deployed.copy) == _rows(local._local_store())
    assert core.all_edges(deployed.copy) == core.all_edges(local._local_store())
    assert deployed.copy.get_node("always-retry").status in ("retracted", "obsolete", "superseded")
    cfg = json.loads((deployed.repo / ".okl" / "config.json").read_text())
    assert (cfg["push_url"], cfg["push_token"]) == (TARGET, "s3cret")
    if os.name == "posix":      # a config holding a token is a credential file: its owner's alone
        assert (deployed.repo / ".okl" / "config.json").stat().st_mode & 0o077 == 0
    assert all(h.get("authorization") == "Bearer s3cret" for h in deployed.headers)


def test_a_second_push_sends_only_what_changed(deployed, capsys):
    """A push with nothing new is two reads and no write, so it can run before every git push.
    After one lesson changes, a bare `okl push` sends that one to the remembered target."""
    local = Client()
    ids = _fill(local)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    writes = len(deployed.sent)
    assert main(["push"]) == 0
    assert "pushed 0 lesson(s) and 0 edge(s)" in capsys.readouterr().out and len(deployed.sent) == writes
    core.update(local._local_store(), ids["tagged"], fix="defer resp.Body.Close(), after the error check")
    assert main(["push"]) == 0
    assert "pushed 1 lesson(s) and 0 edge(s) to okl.test; 3 lesson(s) there already matched" in capsys.readouterr().out
    assert deployed.copy.get_node(ids["tagged"]).fix.endswith("after the error check")
    assert _rows(deployed.copy) == _rows(local._local_store())


def test_a_push_larger_than_one_request_still_declares_its_tags_first(deployed):
    """A push goes in requests of a hundred rows, each inside the client's timeout. The service
    writes a declaration first within a request; across requests only the client can, or a lesson
    in the first request is refused for a tag whose declaration is in the second."""
    store = Client()._local_store()
    store.add_node(Node(id="zz-declared-last-by-id", type="Vocabulary", title="golang", scope="org"))
    for i in range(120):
        store.add_node(Node(id=f"a-{i:03d}", type="Rule", title=f"lesson {i}", scope="org", tags="golang"))
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert len(deployed.copy.all_nodes()) == 121
    batches = [len(body["nodes"]) for path, body in deployed.sent if path == "/sync"]
    assert batches == [100, 21] and deployed.sent[0][1]["nodes"][0]["type"] == "Vocabulary"


def test_ci_reads_the_pushed_lessons_through_the_service(deployed, tmp_path, monkeypatch, capsys):
    """What the push is for: with only the service's URL and token, as a runner has them, the
    review's listing (`okl check --change --format json`) names exactly the lessons the local
    store would list, and `okl show` prints one. Before, CI could list the seed packs alone."""
    local = Client()
    ids = _fill(local)
    here = {e["id"] for e in core.review_menu(local._local_store().all_nodes(), "r", None)}
    assert {ids["tagged"], "proven"} <= here
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    runner = tmp_path / "runner"; runner.mkdir()
    for args in (["init", "-q", "-b", "main"], [*GIT, "commit", "-q", "--allow-empty", "-m", "base"]):
        subprocess.run(["git", "-C", str(runner), *args], check=True)
    (runner / "fetch.go").write_text("package main\n")
    monkeypatch.chdir(runner)
    monkeypatch.setenv("OKL_SERVICE_URL", TARGET); monkeypatch.setenv("OKL_TOKEN", "s3cret")
    capsys.readouterr()
    assert main(["check", "--change", "main", "--repo", "r", "--format", "json"]) == 0
    assert {e["id"] for e in json.loads(capsys.readouterr().out)["lessons"]} == here
    assert main(["show", "--", ids["tagged"]]) == 0
    assert "defer resp.Body.Close()" in capsys.readouterr().out


def test_a_dry_run_sends_and_remembers_nothing(deployed, capsys):
    """`--dry-run` reads the service to count what differs, and writes nothing to it or the config."""
    _fill(Client())
    assert main(["push", "--to", TARGET, "--token", "s3cret", "--dry-run"]) == 0
    assert "would send 4 lesson(s) and 1 edge(s) to okl.test" in capsys.readouterr().out
    assert deployed.sent == [] and deployed.copy.all_nodes() == []
    assert "push_url" not in json.loads((deployed.repo / ".okl" / "config.json").read_text())


def test_a_push_never_sends_another_services_token(deployed, monkeypatch):
    """OKL_TOKEN belongs to the service a repo reads. A push that honoured it would hand that
    token to the push target; it sends the one named for the target, and none when none is."""
    _fill(Client())
    monkeypatch.setenv("OKL_TOKEN", "the-other-services-token")
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert {h.get("authorization") for h in deployed.headers} == {"Bearer s3cret"}
    deployed.headers.clear()
    assert main(["push", "--to", TARGET, "--token", "wrong"]) == 2      # a 401 is a refusal, not an outage
    assert {h.get("authorization") for h in deployed.headers} == {"Bearer wrong"}


def test_a_new_target_never_gets_the_last_targets_token(deployed, serve_in_process, capsys):
    """`--to` naming another service without `--token` reused the remembered token, which sent one
    service's token to a different host (found by the review of this change). The remembered token
    goes only to the remembered service, and is dropped when another target is remembered."""
    from okl.service import create_app
    _fill(Client())
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    other = serve_in_process(create_app(store=Store("sqlite:///:memory:"), copy=True),     # another copy, with no token
                             origin="https://other.test")
    assert main(["push", "--to", "https://other.test"]) == 0
    assert other.headers and all("authorization" not in h for h in other.headers)
    cfg = json.loads((deployed.repo / ".okl" / "config.json").read_text())
    assert cfg["push_url"] == "https://other.test" and "push_token" not in cfg
    # Back to the first one, by name and without its token: it is not remembered any more, so none is sent.
    other.headers.clear(); deployed.headers.clear()
    assert main(["push", "--to", TARGET]) == 2                 # it needs its token, and none is sent
    assert other.headers == [] and deployed.headers
    assert all("authorization" not in h for h in deployed.headers)
    assert "s3cret" not in capsys.readouterr().out


def test_a_row_is_compared_by_the_fields_both_sides_know():
    """A service one release older or newer has a column more or fewer. Comparing whole rows then
    called every lesson changed, and every push sent the whole store (found by the same review)."""
    mine = {"id": "a", "title": "t", "fix": "defer x", "created_at": 5}     # a fix that is not None: a missing column must not read as one
    assert _same_row(mine, dict(mine))
    assert _same_row(mine, {**mine, "a_column_from_a_newer_service": "x"})
    assert _same_row(mine, {k: v for k, v in mine.items() if k != "fix"})      # an older service lacks it
    assert not _same_row(mine, {**mine, "title": "changed"})
    assert not _same_row(mine, {**mine, "created_at": 6})
    assert not _same_row(mine, None)


def test_a_push_that_stops_part_way_says_what_was_written(deployed, monkeypatch, capsys):
    """Exit 2 alone read as "nothing was pushed" while the batches before the failure were on the
    service. It says how many rows were written, and the next push sends only the rest."""
    store = Client()._local_store()
    for i in range(121):
        store.add_node(Node(id=f"a-{i:03d}", type="Rule", title=f"lesson {i}", scope="org"))
    real, calls = core.import_rows, []

    def fails_on_the_second(s, nodes, edges, retirements=None):
        calls.append(len(nodes))
        if len(calls) == 2:
            raise ValueError("the database went away")
        return real(s, nodes, edges)

    monkeypatch.setattr(core, "import_rows", fails_on_the_second)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "the database went away" in said.err
    assert "100 of 121 row(s) were written before this" in said.err and len(deployed.copy.all_nodes()) == 100
    assert "push_url" not in json.loads((deployed.repo / ".okl" / "config.json").read_text())
    monkeypatch.setattr(core, "import_rows", real)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert "pushed 21 lesson(s)" in capsys.readouterr().out and _rows(deployed.copy) == _rows(store)


def test_the_edges_come_a_capped_page_at_a_time(deployed, capsys):
    """One request never returns a reply that grows with the store: the service caps a page of
    edges whatever is asked, and the push reads page after page until it has them all."""
    store = Client()._local_store()
    store.add_node(Node(id="hub", type="Rule", title="hub", scope="org"))
    n = core.IMPORT_MAX_ROWS + 100
    for i in reversed(range(n)):       # written last-first, so the store's own order is not the pages'
        store.add_edge(Edge(src="hub", rel="RECURS_IN", dst=f"repo-{i:04d}", created_at=1_000 + i))
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    auth = {"Authorization": "Bearer s3cret"}
    page = deployed.api.get("/edges?limit=100000", headers=auth).json()
    assert (len(page["edges"]), page["count"]) == (core.IMPORT_MAX_ROWS, n)
    assert [e["dst"] for e in page["edges"]] == [f"repo-{i:04d}" for i in range(core.IMPORT_MAX_ROWS)], \
        "pages are cut from one fixed order, or two pages could repeat an edge and skip another"
    rest = deployed.api.get(f"/edges?offset={core.IMPORT_MAX_ROWS}", headers=auth).json()["edges"]
    assert len(rest) == 100 and not {e["dst"] for e in rest} & {e["dst"] for e in page["edges"]}
    writes = len(deployed.sent)
    capsys.readouterr()
    assert main(["push"]) == 0          # it read both pages, so no edge looks new
    assert "pushed 0 lesson(s) and 0 edge(s)" in capsys.readouterr().out and len(deployed.sent) == writes


def test_push_refuses_where_it_cannot_or_must_not_run(deployed, monkeypatch, capsys):
    """Exit 2, the reason on stderr, nothing on stdout, nothing sent and nothing remembered."""
    _fill(Client())
    cases = {(): "no service to push to", ("--to", "http://okl.example"): "unencrypted",
             ("--to", "ftp://okl.example"): "must be an https:// URL", ("--to", "okl.example"): "must be an https:// URL",
             ("--to", "https://"): "must be an https:// URL"}
    for args, reason in cases.items():
        assert main(["push", *args]) == 2, args
        said = capsys.readouterr()
        assert said.out == "" and reason in said.err, (args, said.err)
    assert deployed.sent == [] and deployed.headers == []
    assert "push_url" not in json.loads((deployed.repo / ".okl" / "config.json").read_text())
    # http is taken for this machine only, where nothing crosses a network.
    assert _push_refusal("http://127.0.0.1:8080") is None and _push_refusal("http://localhost:8080") is None
    assert _push_refusal(TARGET) is None
    # A repo that reads a shared service has no local store to push.
    monkeypatch.setenv("OKL_SERVICE_URL", "https://another.test")
    assert main(["push", "--to", TARGET]) == 2
    assert "no local store to push" in capsys.readouterr().err


def test_a_service_too_old_to_take_a_push_says_so(deployed, serve_in_process, capsys):
    """A service from before /edges and /sync answers 404, which must not read as "pushed nothing"."""
    from fastapi import FastAPI
    old = FastAPI()
    old.get("/nodes")(lambda: {"nodes": []})
    serve_in_process(old)
    _fill(Client())
    assert main(["push", "--to", TARGET]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "older than this okl client" in said.err and "takes a push" in said.err


def test_the_service_refuses_a_malformed_row_and_names_it(deployed):
    """An import validates as any write does, and says which row it would not take."""
    store = deployed.copy
    good = asdict(Node(id="ok", type="Rule", title="t", scope="org"))
    assert core.import_rows(store, [{**good, "a_field_from_a_newer_okl": 1}], []) == {"nodes": 1, "edges": 0, "retirements": 0}
    for bad, reason in (({**good, "id": ""}, "has no id"), ({**good, "id": "x", "tags": "not-a-tag"}, "'x'"),
                        ({"id": "y", "scope": "org"}, "'y' is not a whole row: it has no created_at"),
                        ({"id": "z", "scope": "org", "created_at": 1}, "'z' is not a whole row: .*missing"),  # no type or title
                        ({"type": "Rule", "scope": "org", "created_at": 1}, "has no id"),
                        ({**good, "id": ["x"]}, "has no id")):
        with pytest.raises(ValueError, match=reason):
            core.import_rows(store, [bad], [])
    # Ordering the rows reads their ids, so a row without one was a KeyError, and /sync a 500 (CodeRabbit
    # CLI review of the sweep fixes): it is the named refusal, and the rows before it are written.
    with pytest.raises(ValueError, match="has no id"):
        core.import_rows(store, [{**good, "id": "before"}, {"type": "Rule", "scope": "org", "created_at": 1}], [])
    assert store.get_node("before") is not None
    r = deployed.api.post("/sync", json={"nodes": [{**good, "id": None}]}, headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 400 and "has no id" in r.json()["detail"], r.text
    with pytest.raises(ValueError, match="has no rel"):
        core.import_rows(store, [], [{"src": "a", "dst": "b", "created_at": 1}])
    with pytest.raises(ValueError, match="unknown edge relation"):
        core.import_rows(store, [], [{"src": "a", "rel": "LIKES", "dst": "b", "created_at": 1}])
    with pytest.raises(ValueError, match="at most"):
        core.import_rows(store, [good] * (core.IMPORT_MAX_ROWS + 1), [])
    r = deployed.api.post("/sync", json={"nodes": [{**good, "id": "x", "tags": "not-a-tag"}]},
                          headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 400 and "'x'" in r.json()["detail"]
    # A null required field and a time that is not epoch milliseconds are refusals (400), not a
    # crash (500) or a row that breaks later reads (CodeRabbit CLI review of #505).
    for bad in ({**good, "id": "s", "scope": None}, {**good, "id": "v", "verified_at": "not-a-time"},
                {**good, "id": "c", "created_at": "yesterday"}, {**good, "id": "l", "status": []},
                {**good, "id": "d", "status": {}}):
        r = deployed.api.post("/sync", json={"nodes": [bad]}, headers={"Authorization": "Bearer s3cret"})
        assert r.status_code == 400 and repr(bad["id"]) in r.json()["detail"], (bad, r.status_code, r.text)
        assert deployed.copy.get_node(bad["id"]) is None
    assert deployed.api.post("/sync", json={"nodes": []}).status_code == 401
    assert deployed.api.get("/edges").status_code == 401
    assert os.environ.get("OKL_TOKEN") is None


def test_a_value_no_column_can_hold_is_a_refusal_not_a_crash(deployed):
    """A number past what the store's columns hold (ttl_days is INTEGER on Postgres, the times
    BIGINT), a NUL in text (Postgres refuses it), a retirement kind that is not text and a row
    without its scope or time were each a 500 or a wrong row, not a 400 naming the row (lesson
    typed-closed-request-models, review of #505). Each is checked on SQLite and, by the same bounds, on Postgres."""
    auth = {"Authorization": "Bearer s3cret"}
    good = asdict(Node(id="ok", type="Rule", title="t", scope="org"))
    edge = {"src": "a", "rel": "SUPERSEDES", "dst": "b", "created_at": 1}
    gone = {"at": 1, "node_id": "rt", "kind": "obsolete", "reason": "x", "by": None}
    old = {**good, "id": "rt", "status": "obsolete"}
    for what, body in (
            ("ttl past INTEGER", {"nodes": [{**good, "ttl_days": 2**31}]}),
            ("ttl past 64 bits", {"nodes": [{**good, "ttl_days": 10**30}]}),
            ("ttl below its column", {"nodes": [{**good, "ttl_days": -(2**31) - 1}]}),   # a legacy -1 is kept
            ("verified_at past BIGINT", {"nodes": [{**good, "verified_at": 2**63}]}),
            ("negative created_at", {"nodes": [{**good, "created_at": -1}]}),
            ("NUL in body", {"nodes": [{**good, "body": "a\x00b"}]}),
            ("NUL in id", {"nodes": [{**good, "id": "a\x00b"}]}),
            ("no scope", {"nodes": [{k: v for k, v in good.items() if k != "scope"}]}),
            ("no created_at", {"nodes": [{k: v for k, v in good.items() if k != "created_at"}]}),
            ("edge time past BIGINT", {"edges": [{**edge, "created_at": 2**63}]}),
            ("edge NUL", {"edges": [{**edge, "dst": "b\x00"}]}),
            ("retirement time past BIGINT", {"nodes": [old], "retirements": [{**gone, "at": 2**63}]}),
            ("retirement kind a list", {"nodes": [old], "retirements": [{**gone, "kind": ["x"]}]}),
            ("retirement kind an object", {"nodes": [old], "retirements": [{**gone, "kind": {}}]}),
            ("retirement NUL", {"nodes": [old], "retirements": [{**gone, "reason": "a\x00b"}]}),
            ("retirement time negative", {"nodes": [old], "retirements": [{**gone, "at": -1}]}),
            ("retirement time a bool", {"nodes": [old], "retirements": [{**gone, "at": True}]}),
            ("retirement kind unknown", {"nodes": [old], "retirements": [{**gone, "kind": "bogus"}]}),
            ("retirement reason blank", {"nodes": [old], "retirements": [{**gone, "reason": "  "}]}),
            ("retirement replacement a number", {"nodes": [old], "retirements": [{**gone, "kind": "superseded", "by": 5}]}),
            ("created_at null", {"nodes": [{**good, "created_at": None}]}),
            ("created_at a fraction", {"nodes": [{**good, "created_at": 1.5}]}),
            ("more edges than one import takes", {"edges": [edge] * (core.IMPORT_MAX_ROWS + 1)}),
            ("more retirements than one import takes", {"nodes": [old], "retirements": [gone] * (core.IMPORT_MAX_ROWS + 1)})):
        r = deployed.api.post("/sync", json=body, headers=auth)
        assert r.status_code == 400, (what, r.status_code, r.text)
    assert deployed.copy.all_nodes() == [] and deployed.copy.retirements("rt") == []
    assert core.all_edges(deployed.copy) == []
    # The bounds themselves are held, and a row at the edge of them is taken.
    from okl.store import MAX_EPOCH_MS, MAX_TTL_DAYS
    ok = {**good, "ttl_days": MAX_TTL_DAYS, "verified_at": MAX_EPOCH_MS, "created_at": 0}
    assert deployed.api.post("/sync", json={"nodes": [ok]}, headers=auth).status_code == 200
    legacy = {**good, "id": "legacy-ttl", "ttl_days": -1}         # a store from before this check may hold one
    assert deployed.api.post("/sync", json={"nodes": [legacy]}, headers=auth).status_code == 200
    # A time at the limit still reads: `okl show` formats it, and one near 2**63 crashed it (CodeRabbit).
    Client()._local_store().add_node(Node(id="far", type="Rule", title="t", scope="org",
                                          verified_at=MAX_EPOCH_MS, verified_by="`true` exit 0"))
    assert main(["show", "--", "far"]) == 0
    # So is a request of exactly the most rows an import takes, of each kind.
    full = {"nodes": [old, *({**good, "id": f"n{i}"} for i in range(core.IMPORT_MAX_ROWS - 1))],
            "edges": [{**edge, "dst": f"d{i}"} for i in range(core.IMPORT_MAX_ROWS)],
            "retirements": [gone] * core.IMPORT_MAX_ROWS}
    assert deployed.api.post("/sync", json=full, headers=auth).status_code == 200


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_the_token_never_follows_a_redirect(tmp_path, monkeypatch, method):
    """urllib copies ordinary headers onto a redirect, to any host and over plain http, so a
    service answering 302 handed the token to wherever it pointed, before anything was pushed and
    on --dry-run too (CodeRabbit CLI review of #505). Two real local servers, so urllib's own
    redirect handling runs: the one redirected to must see no token."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    arrived: list = []
    asked: list = []

    class Elsewhere(BaseHTTPRequestHandler):
        def _answer(self):
            arrived.append(self.headers.get("Authorization"))
            body = b'{"nodes": [], "written": 0}'
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        do_GET = do_POST = _answer   # noqa: N815 - http.server's names

        def log_message(self, *args):
            pass

    elsewhere = HTTPServer(("127.0.0.1", 0), Elsewhere)

    class Redirecting(BaseHTTPRequestHandler):
        def _answer(self):
            asked.append(self.headers.get("Authorization"))
            self.send_response(302)
            # a fixed path: one built from the request's own path is a header made of input (CodeQL)
            self.send_header("Location", f"http://127.0.0.1:{elsewhere.server_port}/answer")
            self.send_header("Content-Length", "0"); self.end_headers()
        do_GET = do_POST = _answer   # noqa: N815 - http.server's names

        def log_message(self, *args):
            pass

    redirecting = HTTPServer(("127.0.0.1", 0), Redirecting)
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (elsewhere, redirecting)]
    for th in threads:
        th.start()
    try:
        monkeypatch.chdir(tmp_path)
        target = Client.for_service(f"http://127.0.0.1:{redirecting.server_port}", "s3cret")
        if method == "GET":
            target._get("/nodes")
        else:
            target._post("/sync", {"nodes": [], "edges": []})
    finally:
        for s in (elsewhere, redirecting):
            s.shutdown(); s.server_close()
    assert asked == ["Bearer s3cret"]      # the service asked was given the token, or the check below proves nothing
    assert arrived == [None]          # it was reached, through the redirect, and was given no token


def test_push_and_connect_from_a_subfolder_update_the_repos_config(deployed, monkeypatch):
    """Run from a subfolder, both saved a second .okl/config.json there, so later commands run there
    opened a new, empty store beside it (CodeRabbit CLI review of #505). They update the config
    they read."""
    _fill(Client())
    sub = deployed.repo / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert main(["connect", "https://reads.test"]) == 0
    assert not (deployed.repo / "src" / ".okl").exists() and not (sub / ".okl").exists()
    cfg = json.loads((deployed.repo / ".okl" / "config.json").read_text())
    assert cfg["push_url"] == TARGET and cfg["service_url"] == "https://reads.test"
    assert cfg["repo"]                                        # the repo's own config, not a new one


def test_a_copy_takes_the_push_and_decides_nothing_itself(deployed, serve_in_process, capsys):
    """The maintainer's choice (2026-12-04): the copy CI reads is a pure mirror. It takes /sync and
    refuses every other write, since a push would overwrite whatever was decided there (lesson
    importer-keeps-local-decision); a service that is not a copy refuses the push."""
    from okl.service import create_app
    ids = _fill(Client())
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    auth = {"Authorization": "Bearer s3cret"}
    posts = {r.path for r in deployed.api.app.routes if "POST" in getattr(r, "methods", ())}
    assert posts == set(_writes(ids)) | NOT_WRITES, \
        f"a POST route the service gained: refuse it on a copy, or say it is no write: {sorted(posts ^ (set(_writes(ids)) | NOT_WRITES))}"
    for path, (body, _) in _writes(ids).items():
        r = deployed.api.post(path, json=body, headers=auth)
        assert r.status_code == 409 and "change the lesson in that store and push again" in r.json()["detail"], (path, r.text)
    assert deployed.copy.get_node(ids["tagged"]).status is None          # nothing was decided on the copy
    shared_store = Store("sqlite:///:memory:")
    serve_in_process(create_app(store=shared_store, copy=False), origin="https://shared.test")   # not OKL_SERVICE_COPY's say
    capsys.readouterr()
    assert main(["push", "--to", "https://shared.test"]) == 2
    assert "not a copy, so it refuses okl push" in capsys.readouterr().err
    assert shared_store.all_nodes() == []                                # it wrote nothing


def test_a_copy_refuses_each_write_to_the_client_the_cli_and_mcp_with_the_reason(tmp_path, monkeypatch, serve_in_process, capsys):
    """What a user or agent sees when they write to the copy CI reads, through the code they run
    (lesson remote-path-test-through-client): the real Client in remote mode, the CLI commands and
    okl mcp's tools. The refusal above is posted to the service; here a 409 meets the client's own
    error mapping, which reads a 404 as "the service is too old" and a 400 "already exists" as an
    existing id. The reason must reach the person, nothing may be written, and a read must still work."""
    import asyncio

    from okl.client import OKLRejectedError
    from okl.service import create_app
    held = Store("sqlite:///:memory:")
    core.record(held, type="Rule", title="Held lesson", scope="org", id="held", fix="f")
    core.record(held, type="Rule", title="Other lesson", scope="org", id="other", fix="f")
    serve_in_process(create_app(store=held, copy=True), origin="https://ci-copy.test")
    reader = tmp_path / "ci"
    (reader / ".okl").mkdir(parents=True)
    (reader / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "service_url": "https://ci-copy.test"}))
    monkeypatch.chdir(reader)
    before = _rows(held)
    why = "change the lesson in that store and push again"

    client = Client()
    assert client.mode == "remote"
    for call in (lambda: client.record(type="Rule", title="t", scope="org"),
                 lambda: client.record(type="Rule", title="t", scope="org", id="fresh"),
                 lambda: client.update("held", title="changed"),
                 lambda: client.retire("held", "wrong"),
                 lambda: client.link("held", "SUPERSEDES", "other"),
                 lambda: client.verify("held", "`true` exit 0"),
                 lambda: client.log_check("held", passed=True, command="true", outcome="exit 0")):
        with pytest.raises(OKLRejectedError) as refused:
            call()
        assert refused.value.status == 409 and why in str(refused.value), str(refused.value)
        assert "older than this okl client" not in str(refused.value)
    assert client.get("held")["title"] == "Held lesson"           # a read is not refused

    for argv, said_first in ((["record", "--type", "Rule", "--title", "t", "--scope", "org"], "NOT RECORDED"),
                             (["record", "--type", "Rule", "--title", "t", "--scope", "org", "--id", "fresh"], "NOT RECORDED"),
                             (["update", "held", "--title", "changed"], "NOT UPDATED"),
                             (["retire", "held", "--reason", "wrong"], "NOT RETIRED"),
                             (["link", "held", "supersedes", "other"], "OKL: "),
                             (["verify", "held", "--run", "echo ok", "--expect", "ok"], "OKL: ")):
        capsys.readouterr()
        assert main(argv) == 2, argv
        said = capsys.readouterr()
        assert said.out == "" and said_first in said.err, (argv, said)
        assert why in said.err and "rejected the request (409)" in said.err, (argv, said.err)
    assert main(["show", "held"]) == 0
    # Checked here as well as at the end: without the mcp extra the test stops at the skip below, and
    # the client's and the CLI's writes would go unchecked (CodeRabbit CLI review of #505).
    assert _rows(held) == before and held.retirements("held") == [] and held.checks("held") == []

    pytest.importorskip("mcp")
    from okl.mcp_server import _build

    async def exercise():
        mcp = _build()
        for tool, args, said_first in (
                ("okl_record", {"type": "Rule", "title": "t", "scope": "org", "id": "fresh"}, "NOT RECORDED"),
                ("okl_update", {"id": "held", "title": "changed"}, "NOT UPDATED"),
                ("okl_retire", {"id": "held", "reason": "wrong"}, "NOT RETIRED")):
            reply = await mcp.call_tool(tool, args)
            reply = reply[0] if isinstance(reply, tuple) else reply      # mcp 1.x: (content blocks, structured result)
            blocks = getattr(reply, "content", reply)
            text = getattr(blocks[0], "text", str(blocks[0]))
            assert text.startswith(said_first) and why in text, (tool, text)

    asyncio.run(exercise())
    assert _rows(held) == before and held.retirements("held") == [] and held.checks("held") == []


def test_a_retired_lesson_reaches_the_copy_with_why(deployed):
    """A status changes only with its reason (lesson one-verb-owns-a-transition): a push carries each
    retired lesson's retirement, and a lesson the copy holds live cannot arrive retired without one."""
    ids = _fill(Client())
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    (why,) = deployed.copy.retirements(ids["wrong"])
    assert why.reason == "it retried a payment" and deployed.copy.get_node(ids["wrong"]).status == "retracted"
    core.retire(Client()._local_store(), ids["tagged"], "the client closes it now", obsolete=True)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0           # pushed again: retired, with why
    assert [r.reason for r in deployed.copy.retirements(ids["tagged"])] == ["the client closes it now"]
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0           # nothing new: logged once
    assert len(deployed.copy.retirements(ids["tagged"])) == 1
    live = {**asdict(deployed.copy.get_node("proven")), "status": "obsolete"}  # retired with no reason
    r = deployed.api.post("/sync", json={"nodes": [live]}, headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 400 and "no record of why" in r.json()["detail"]
    assert deployed.copy.get_node("proven").status is None


def test_a_retirement_logged_again_reaches_the_copy_and_is_not_logged_twice(deployed):
    """`okl retire` on a lesson already retired, with another reason or replacement, logs a new
    retirement and leaves the lesson's own row as it was, so comparing rows alone left the copy with
    the old record for good (lesson idempotent-and-non-clobbering: a push converges on the local
    store). The lesson goes again, and the copy logs each retirement once, however often it is pushed."""
    local = Client()
    store, ids = local._local_store(), _fill(local)
    for name in ("budgeted", "jittered", "old-retry"):
        core.record(store, type="Rule", title=f"Retry {name}", scope="org", id=name)
    core.retire(store, "old-retry", "a budget is enough", by="budgeted")
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    core.retire(store, ids["wrong"], "it retried a payment, and a refund twice")       # the same kind, another reason
    core.retire(store, "old-retry", "jitter beats a budget", by="jittered")             # another replacement
    before = len(deployed.sent)
    assert main(["push"]) == 0
    assert len(deployed.sent) > before
    for lesson in (ids["wrong"], "old-retry"):
        assert deployed.copy.retirements(lesson) == store.retirements(lesson) and len(store.retirements(lesson)) == 2
    assert deployed.copy.retirements("old-retry")[-1].by == "jittered"
    assert _rows(deployed.copy) == _rows(store) and core.all_edges(deployed.copy) == core.all_edges(store)
    before = len(deployed.sent)
    for _ in range(2):                                                                   # nothing new: nothing written
        assert main(["push"]) == 0
    assert len(deployed.sent) == before
    assert [len(deployed.copy.retirements(i)) for i in (ids["wrong"], "old-retry", "budgeted")] == [2, 2, 0]


def _sync(deployed, nodes, retirements=()):
    return deployed.api.post("/sync", json={"nodes": list(nodes), "retirements": list(retirements)},
                             headers={"Authorization": "Bearer s3cret"})


def _row(store, node_id, **over):
    return {**asdict(store.get_node(node_id)), **over}


def _why(node_id, kind, by=None, at=1_700_000_000_000, reason="decided locally"):
    return {"at": at, "node_id": node_id, "kind": kind, "reason": reason, "by": by}


def test_sync_makes_only_the_status_changes_the_local_verbs_make(deployed):
    """Every status change /sync can make on the copy, against the one the local store makes (lesson
    one-verb-owns-a-transition, review of #505): into a retired status only with a record that says
    it (and a superseded one with a replacement the copy holds), never back to live, a different
    retired status only with its own record, and a new lesson arrives retired only as `record` takes
    it: obsolete or superseded with a record, retracted without one (a seed pack's retraction)."""
    copy = deployed.copy
    for i in ("live", "newer", "old"):
        copy.add_node(Node(id=i, type="Rule", title=i, scope="org"))
    refused = {
        "live to retired, no record": ("live", {"status": "obsolete"}, []),
        "live to retracted, no record": ("live", {"status": "retracted"}, []),     # only a lesson NEW to the copy may
        "live to retired, a record of another kind": ("live", {"status": "obsolete"}, [_why("live", "wrong")]),
        "superseded, a replacement the copy lacks": ("live", {"status": "superseded"},
                                                      [_why("live", "superseded", by="nowhere")]),
        "new, obsolete, no record": (None, {"id": "n1", "status": "obsolete"}, []),
        "new, superseded, no record": (None, {"id": "n2", "status": "superseded"}, []),
        "new, retracted by a record of another kind": (None, {"id": "n3", "status": "retracted"},
                                                        [_why("n3", "obsolete")]),
    }
    for name, (base, over, why) in refused.items():
        row = {**asdict(Node(id="x", type="Rule", title="t", scope="org")), **over} if base is None \
            else _row(copy, base, **over)
        before = (copy.get_node(row["id"]), copy.retirements(row["id"]))
        r = _sync(deployed, [row], why)
        assert r.status_code == 400, (name, r.text)
        assert (copy.get_node(row["id"]), copy.retirements(row["id"])) == before, name
    # with its record: obsolete, retracted, and superseded by a lesson the copy holds
    assert _sync(deployed, [_row(copy, "live", status="obsolete")], [_why("live", "obsolete")]).status_code == 200
    assert _sync(deployed, [_row(copy, "old", status="superseded")],
                 [_why("old", "superseded", by="newer")]).status_code == 200
    assert copy.get_node("live").status == "obsolete" and copy.get_node("old").status == "superseded"
    # a status that is not a retirement needs no record: new to the copy, and changed on a lesson it holds
    gap = asdict(Node(id="gap", type="Claim", title="a claim", scope="org", status="open"))
    assert _sync(deployed, [gap]).status_code == 200 and copy.get_node("gap").status == "open"
    assert _sync(deployed, [{**gap, "status": "resolved"}]).status_code == 200 and copy.get_node("gap").status == "resolved"
    # a retirement of a lesson the copy does not hold is no retirement of anything
    r = _sync(deployed, [], [_why("ghost", "obsolete")])
    assert r.status_code == 400 and "does not hold" in r.json()["detail"] and copy.retirements("ghost") == [], r.text
    # retired to live: no verb does it, so a push does not
    for gone in ("live", "old"):
        r = _sync(deployed, [_row(copy, gone, status=None)])
        assert r.status_code == 400 and "arrives live" in r.json()["detail"], r.text
        assert r.status_code == 400 and copy.get_node(gone).status in ("obsolete", "superseded")
    # retired to a different retired status: only with a record of that kind, as `okl retire` logs one
    r = _sync(deployed, [_row(copy, "live", status="retracted")])
    assert r.status_code == 400 and "no record of why" not in r.json()["detail"], r.text
    # a record dated before the one the copy holds is not the latest, whatever order they arrive in
    r = _sync(deployed, [_row(copy, "live", status="retracted")], [_why("live", "wrong", at=1_600_000_000_000)])
    assert r.status_code == 400 and "latest record" in r.json()["detail"] and copy.get_node("live").status == "obsolete", r.text
    assert _sync(deployed, [_row(copy, "live", status="retracted")], [_why("live", "wrong", at=1_800_000_000_000)]
                 ).status_code == 200 and copy.get_node("live").status == "retracted"
    # a lesson new to the copy: retracted with no record (a seed pack's), superseded with its record
    new = asdict(Node(id="seeded", type="Claim", title="a retracted claim", scope="org", status="retracted"))
    assert _sync(deployed, [new]).status_code == 200 and copy.retirements("seeded") == []
    assert _sync(deployed, [new]).status_code == 200                                   # and again, unchanged
    gone = asdict(Node(id="gone", type="Rule", title="gone", scope="org", status="superseded"))
    assert _sync(deployed, [gone], [_why("gone", "superseded", by="newer")]).status_code == 200


def test_a_retirement_is_written_before_its_lesson_so_a_failed_batch_leaves_none_without_why(deployed):
    """`retire` logs the reason and sets the status last. The batch's rows were written first and
    its retirements after, so a malformed row later in the batch left an earlier lesson retired with
    nothing logged, and a push does not resend a row the copy already holds."""
    copy = deployed.copy
    copy.add_node(Node(id="a", type="Rule", title="a", scope="org"))
    bad = {**asdict(Node(id="b", type="Rule", title="b", scope="org")), "scope": "nowhere"}
    r = _sync(deployed, [_row(copy, "a", status="obsolete"), bad], [_why("a", "obsolete")])
    assert r.status_code == 400 and "'b'" in r.json()["detail"]
    assert copy.get_node("a").status == "obsolete" and len(copy.retirements("a")) == 1


@pytest.mark.parametrize("why", [_why("a", "superseded"), _why("a", "wrong", by="b"), _why("a", "superseded", by="a")])
def test_a_retirement_row_that_retire_could_not_write_is_refused(deployed, why):
    """A replacement is named by a superseded retirement and by it alone, and never the lesson itself."""
    r = _sync(deployed, [], [why])
    assert r.status_code == 400 and "names a replacement only when" in r.json()["detail"], r.text


def test_a_push_sends_a_replacement_before_the_lesson_it_replaces(deployed):
    """The copy refuses a superseded lesson whose replacement it does not hold, so the push orders the
    replacement first, across batches, and a real store's retracted seed lesson (no record) still goes.
    The push orders it, and so does the copy, each on its own: one could hide the other's loss (the review
    after writing of the sweep fixes)."""
    store = Client()._local_store()
    store.add_node(Node(id="seed:geospatial-defects:c1", type="Claim", title="a retracted claim", scope="org",
                        status="retracted"))
    for i in range(core.IMPORT_MAX_ROWS // 4 + 3):        # more than a batch of lessons between the two, by id
        store.add_node(Node(id=f"m-{i:03d}", type="Rule", title=f"lesson {i}", scope="org"))
    store.add_node(Node(id="zz-new", type="Rule", title="the replacement", scope="org"))
    store.add_node(Node(id="a-old", type="Rule", title="replaced", scope="org"))
    core.retire(store, "a-old", "zz-new replaces it", by="zz-new")
    empty = Store("sqlite:///:memory:")
    try:                                                   # the copy alone, sent the replaced lesson first
        core.import_rows(empty, [_row(store, "a-old"), _row(store, "zz-new")], [],
                         [asdict(w) for w in store.retirements("a-old")])
        assert empty.get_node("a-old").status == "superseded"
    finally:
        empty.close()
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    first = [n["id"] for n in next(body for path, body in deployed.sent if path == "/sync")["nodes"]]
    assert first.index("zz-new") < first.index("a-old")    # the push alone
    assert _rows(deployed.copy) == _rows(store) and deployed.copy.retirements("seed:geospatial-defects:c1") == []
    assert deployed.copy.get_node("a-old").status == "superseded"


def test_an_edge_of_the_wrong_types_is_refused(deployed):
    """Only an edge's relation was checked, so "created_at": "yesterday" was stored as text in an
    INTEGER column (lesson typed-closed-request-models, review of #505)."""
    auth = {"Authorization": "Bearer s3cret"}
    for edge in ({"src": "a", "rel": "SUPERSEDES", "dst": "b", "created_at": "yesterday"},
                 {"src": None, "rel": "SUPERSEDES", "dst": "b", "created_at": 1},
                 {"src": 5, "rel": "SUPERSEDES", "dst": "b", "created_at": 1},
                 {"src": "", "rel": "SUPERSEDES", "dst": "b", "created_at": 1},
                 {"src": "a", "rel": "SUPERSEDES", "dst": "b", "created_at": True}):
        r = deployed.api.post("/sync", json={"edges": [edge]}, headers=auth)
        assert r.status_code == 400 and "imported edge" in r.json()["detail"], (edge, r.text)
    assert deployed.copy.edges(["SUPERSEDES"]) == []


@pytest.mark.parametrize("answer", [{"status": "ok"}, [], {"nodes": "none"}, {"nodes": [{"no_id": 1}]}])
def test_a_target_that_is_not_an_okl_service_is_refused_not_crashed(deployed, serve_in_process, capsys, answer):
    """A target answering 200 with JSON that is not okl's made the push die with a traceback, exit 1,
    which says "findings"; it could not run, which is 2 (lesson n_e7988ff536fb, review of #505)."""
    from fastapi import FastAPI
    gateway = FastAPI()
    gateway.get("/nodes")(lambda: answer)
    serve_in_process(gateway, origin="https://gateway.test")
    _fill(Client())
    assert main(["push", "--to", "https://gateway.test", "--dry-run"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "is the URL an okl service?" in said.err


_EDGE = {"src": "a", "rel": "SUPERSEDES", "dst": "b", "created_at": 1}


@pytest.mark.parametrize("serves", [
    {"edges": {"edges": [_EDGE], "count": "many"}}, {"edges": {"edges": [_EDGE], "count": None}},
    {"edges": {"edges": [_EDGE], "count": True}},
    {"edges": {"edges": [_EDGE]}}, {"edges": {"edges": [{**_EDGE, "src": ["a"]}], "count": 1}},
    {"nodes": {"nodes": [{"id": ["x"]}], "count": 1}}, {"nodes": {"nodes": [["id"]], "count": 1}},
    {"sync": {"status": "ok"}}, {"sync": []}, {"sync": {"nodes": 0, "edges": 0}},
    # each count on its own: a service that took the edges but not the lessons, and the reverse
    {"sync": lambda body: {"nodes": len(body["nodes"]) - 1, "edges": len(body["edges"])}},
    {"sync": lambda body: {"nodes": len(body["nodes"]), "edges": len(body["edges"]) + 1}}])
@pytest.mark.parametrize("dry_run", [[], ["--dry-run"]])
def test_a_malformed_answer_from_the_target_is_exit_2_never_a_traceback(deployed, serve_in_process, capsys, serves, dry_run):
    """A 200 whose JSON is not okl's, on any of the three routes a push uses, died as a TypeError
    (exit 1, "findings") on the edges and the node ids, and was read as "pushed" (exit 0) on /sync
    (lesson n_e7988ff536fb, review of #505). A dry run reads only, so it has no /sync to fail."""
    from fastapi import Body, FastAPI
    gateway = FastAPI()
    gateway.get("/nodes")(lambda: serves.get("nodes", {"nodes": [], "count": 0}))
    gateway.get("/edges")(lambda: serves.get("edges", {"edges": [], "count": 0}))

    def sync(body: Annotated[dict, Body()]):        # an answer may be worked out from what was sent
        answer = serves.get("sync", {"nodes": 0, "edges": 0})
        return answer(body) if callable(answer) else answer
    gateway.post("/sync")(sync)
    serve_in_process(gateway, origin="https://gateway.test")
    _fill(Client())
    rc = main(["push", "--to", "https://gateway.test", *dry_run])
    said = capsys.readouterr()
    if dry_run and set(serves) == {"sync"}:
        assert rc == 0                      # nothing is posted, so nothing of /sync was read
        return
    assert rc == 2 and said.out == "" and "is the URL an okl service?" in said.err, (rc, said)
    assert "push_url" not in json.loads((deployed.repo / ".okl" / "config.json").read_text())


@pytest.mark.parametrize("status", [400, 401, 409, 500])
def test_a_refused_or_failed_sync_is_exit_2_with_stdout_empty(deployed, serve_in_process, capsys, status):
    """A 400 (a row refused), a 409 (a service that is not a copy) and a 5xx on /sync each end the push
    at 2 with the reason on stderr and nothing remembered; the part-way count is said too."""
    from fastapi import FastAPI, Response
    gateway = FastAPI()
    gateway.get("/nodes")(lambda: {"nodes": [], "count": 0})
    gateway.get("/edges")(lambda: {"edges": [], "count": 0})
    gateway.post("/sync")(lambda: Response(json.dumps({"detail": "no"}), status_code=status, media_type="application/json"))
    serve_in_process(gateway, origin="https://gateway.test")
    _fill(Client())
    assert main(["push", "--to", "https://gateway.test", "--token", "t"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "0 of 5 row(s) were written before this" in said.err
    assert "push_url" not in json.loads((deployed.repo / ".okl" / "config.json").read_text())


def test_an_unreachable_target_is_exit_2(tmp_path, monkeypatch, capsys):
    """Nothing listens on the port: a refused connection is "could not run" (2) for a push and its dry run."""
    repo = tmp_path / "repo"; (repo / ".okl").mkdir(parents=True)
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(repo)
    _fill(Client())
    for extra in ([], ["--dry-run"]):
        assert main(["push", "--to", "http://127.0.0.1:1", *extra]) == 2
        said = capsys.readouterr()
        assert said.out == "" and "unreachable" in said.err


def test_a_config_that_cannot_be_read_or_written_is_exit_2(deployed, monkeypatch, capsys):
    """A push_url that is not text (a hand-edited config) and a config that cannot be saved died as
    tracebacks, exit 1; the second after the copy was already written, so it says that too. `okl
    connect` saves through the same helper."""
    _fill(Client())
    config = deployed.repo / ".okl" / "config.json"
    for bad in (5, ["https://a.test"]):
        config.write_text(json.dumps({"repo": "r", "push_url": bad}))
        assert main(["push"]) == 2
        said = capsys.readouterr()
        assert said.out == "" and "must be an https:// URL" in said.err, (bad, said.err)
    config.write_text(json.dumps({"repo": "r"}))

    def read_only(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("okl.cli.install.save_config", read_only)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "were pushed to okl.test" in said.err and "could not be saved" in said.err
    assert len(deployed.copy.all_nodes()) == 4          # the copy is current, and the message says so
    assert main(["connect", "https://reads.test"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "could not be saved" in said.err


def test_every_documented_start_of_the_service_honours_the_copy_flag(monkeypatch):
    """The refusal lives in create_app, where `okl serve` and `uvicorn okl.service:app` both end up,
    so a start that skips the CLI (the form the deploy guide gives containers) still serves a copy as
    one: a write refused, the push taken, and a service that is not a copy the other way round
    (lesson fail-closed-at-every-entry-point)."""
    import contextlib

    pytest.importorskip("uvicorn")
    import importlib

    from fastapi.testclient import TestClient
    svc = importlib.import_module("okl.service")      # the module `okl serve` imports, from sys.modules
    auth = {"Authorization": "Bearer s3cret"}

    def answers(app) -> tuple[int, int]:
        api = TestClient(app)
        return (api.post("/record", json={"type": "Rule", "title": "t", "scope": "org"}, headers=auth).status_code,
                api.post("/sync", json={}, headers=auth).status_code)

    monkeypatch.setenv("OKL_DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("OKL_TOKEN", "s3cret")
    monkeypatch.setenv("OKL_SERVICE_COPY", "0")          # restored afterwards, which `okl serve --copy` is not
    made: list[Store] = []
    real_store = svc.Store
    monkeypatch.setattr(svc, "Store", lambda url: made.append(real_store(url)) or made[-1])
    with contextlib.ExitStack() as stack:
        stack.callback(lambda: [s.close() for s in made])
        monkeypatch.setattr(svc, "_app", None)
        assert answers(svc.app) == (200, 409)                        # the ASGI import, not a copy
        monkeypatch.setattr(svc, "_app", None)
        monkeypatch.setenv("OKL_SERVICE_COPY", "1")
        assert answers(svc.app) == (409, 200)                        # the ASGI import, a copy
        monkeypatch.setenv("OKL_SERVICE_COPY", "0")
        started = []
        # okl's own run, on the module `okl serve` will import: with `import okl.service as svc` the
        # full suite once stubbed another copy, and okl serve ran a real server that never returned.
        monkeypatch.setattr(svc, "run", lambda host, port=8080: started.append(svc.create_app()))
        assert sys.modules["okl.service"] is svc, "okl serve would import another copy and really serve"
        assert main(["serve", "--host", "127.0.0.1"]) == 0
        assert main(["serve", "--host", "127.0.0.1", "--copy"]) == 0
        assert [answers(app) for app in started] == [(200, 409), (409, 200)]    # okl serve, then okl serve --copy


def test_a_push_refused_for_its_token_says_to_give_the_token(deployed, capsys):
    """A push target takes only the token named for it, never OKL_TOKEN, so the 401 advice to set
    OKL_TOKEN sent people to a variable the push ignores (review of #505)."""
    _fill(Client())
    assert main(["push", "--to", TARGET, "--token", "wrong"]) == 2
    err = capsys.readouterr().err
    assert "okl push --token" in err and "OKL_TOKEN" not in err


def test_a_push_sends_lessons_edges_and_retirements_and_nothing_else(deployed):
    """SECURITY.md and docs/DEPLOY.md say what a push copies and what stays on the machine, that nothing on
    the copy is deleted or read back, and that a lesson both stores hold is replaced by the pusher's. Each
    table the store keeps is one a push sends or one the docs name as staying, so a new table must be told
    here, and the docs named, before it passes."""
    local = Client()
    ids = _fill(local)
    store, copy = local._local_store(), deployed.copy
    store.log_briefing("r", [ids["tagged"]])
    store.log_check(ids["tagged"], True, "true", "exit 0")
    store.log_review("session-1", "r", asked=True, ran=True)
    store.put_embedding(ids["tagged"], "a-model", "a-hash", b"\x00\x01")
    core.record(copy, type="Rule", title="Left by another repo's push", scope="org", id="elsewhere")
    core.record(copy, type="Rule", title="The copy's own wording", scope="org", id=ids["tagged"])
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert copy.briefings() == [] and copy.checks(ids["tagged"]) == [] and copy.reviews() == []
    assert not copy.has_embeddings("a-model")                                  # none of the logs went
    assert [r.reason for r in copy.retirements(ids["wrong"])] == ["it retried a payment"]   # the why did
    assert copy.get_node("elsewhere") is not None and store.get_node("elsewhere") is None   # no delete, no read back
    assert copy.get_node(ids["tagged"]).title == "Close the response body"      # replaced by its id

    tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\(", (ROOT / "src" / "okl" / "store.py").read_text()))
    stays = {"briefing": ("briefing logs", "logs"), "review_run": ("review logs", "logs"),
             "review_log": ("review logs", "logs"),       # the review log since #129; review_run before it
             "check_run": ("check runs", "check runs"), "embedding": ("embeddings", "embeddings")}
    assert tables == {"node", "edge", "retirement"} | set(stays), sorted(tables)
    deploy_words = list(dict.fromkeys(d for d, _ in stays.values()))
    assert (f"{deploy_words[0].capitalize()}, {', '.join(deploy_words[1:-1])} and {deploy_words[-1]} stay on the "
            "machine that made them") in _doc("docs/DEPLOY.md")
    assert f"({', '.join(f'no {w}' for w in dict.fromkeys(s for _, s in stays.values()))})" in _doc("SECURITY.md")


def test_the_docs_state_what_a_copy_and_a_push_do_as_the_code_does(deployed, monkeypatch, capsys):
    """The docs' checkable facts about the copy and the push, each read from the docs and held to the code
    (lesson doc-claim-governs-doc-and-code): the status of a refused write and the writes it names, the
    routes the docs name, OKL_SERVICE_COPY's value, the exit code of a refused push, the secrets the kit's
    workflow reads, and where the code map puts the command. tests/test_docs.py holds the commands, flags,
    config keys and variable names."""
    from fastapi.testclient import TestClient

    from okl.service import create_app
    auth = {"Authorization": "Bearer s3cret"}
    ids = _fill(Client())
    writes = _writes(ids)
    (refused,) = {deployed.api.post(p, json=body, headers=auth).status_code for p, (body, _) in writes.items()}
    elsewhere = TestClient(create_app(store=Store("sqlite:///:memory:"), copy=False))
    assert elsewhere.post("/sync", json={}, headers=auth).status_code == refused    # "not a copy refuses the push"
    deploy = _doc("docs/DEPLOY.md")
    assert ("refuses every other change to its lessons (" + ", ".join(w for _, w in writes.values())
            + f") with a {refused} that") in deploy
    assert f"every other change to its lessons with a {refused}." in _doc("docs/COMMANDS.md", "okl serve", "okl mcp")

    docs = [ROOT / "README.md", ROOT / "SECURITY.md", *sorted((ROOT / "docs").glob("*.md"))]
    served = {(m, r.path) for r in deployed.api.app.routes for m in getattr(r, "methods", ())}
    named = {(m, path) for doc in docs
             for m, path in re.findall(r"\b(GET|POST) (/[a-z][\w-]*(?:/[a-z][\w-]*)*)", doc.read_text())}
    # A route the docs name exists, nested ones whole: `/metric/recurrence` was read as `/metric`, and
    # `/node/<id>` is named by the part before its parameter (CodeRabbit CLI review of #505).
    missing = {(m, path) for m, path in named
               if not any(sm == m and (sp == path or sp.startswith(path + "/")) for sm, sp in served)}
    assert ("POST", "/sync") in named and not missing, sorted(missing)

    for argv in (["--help"], ["serve", "--help"]):                 # push's own help is in the first
        with pytest.raises(SystemExit):
            main(argv)
    helped = " ".join(capsys.readouterr().out.split())
    values = {v for text in (helped, deploy, _doc("docs/COMMANDS.md", "okl serve", "okl mcp"))
              for v in re.findall(r"OKL_SERVICE_COPY=([^\s)`.,]+)", text)}
    assert len(values) == 1 and "okl serve --copy" in helped, (values, helped)
    monkeypatch.setenv("OKL_SERVICE_COPY", values.pop())            # the value the docs and --help give
    assert TestClient(create_app(store=Store("sqlite:///:memory:"))).post(
        "/record", json=writes["/record"][0], headers=auth).status_code == refused

    refusal = main(["push"])                                       # no target: the exit the docs give
    assert refusal and not capsys.readouterr().out
    assert f"Exit {refusal} with no target, no local store," in _doc("docs/COMMANDS.md", "okl push", "okl serve")

    claim = re.search(r"give the job `(\w+)` and `(\w+)` as secrets; the kit's `([\w.-]+)` reads them", deploy)
    assert claim, "docs/DEPLOY.md no longer says which secrets the kit's workflow reads"
    url, token, workflow = claim.groups()
    kit = (ROOT / "src" / "okl" / "scaffold" / "ci" / workflow).read_text()
    assert all(f"{name}: ${{{{ secrets.{name} }}}}" in kit for name in (url, token)), (url, token, workflow)
    monkeypatch.delenv("OKL_SERVICE_COPY")
    monkeypatch.setenv(url, TARGET)
    assert Client().mode == "remote"                               # the variable the workflow sets is the one okl reads


def test_connecting_to_another_service_drops_the_last_ones_token(deployed):
    """`okl connect <new url>` without --token kept the old token beside the new URL, so the next
    request sent one service's token to a different host (lesson remembered-token-follows-its-target,
    found by the review of #505). The same URL again keeps it."""
    cfg_path = deployed.repo / ".okl" / "config.json"
    assert main(["connect", "https://reads.test", "--token", "first"]) == 0
    assert main(["connect", "https://reads.test"]) == 0                     # the same service: kept
    kept = json.loads(cfg_path.read_text()).get("token")
    assert kept == "first"
    assert main(["connect", "https://elsewhere.test"]) == 0                 # another one: dropped
    cfg = json.loads(cfg_path.read_text())
    assert cfg["service_url"] == "https://elsewhere.test" and "token" not in cfg and cfg["repo"] == "r"


def test_a_retired_tag_declaration_arrives_after_the_lesson_that_replaced_it(deployed):
    """A Vocabulary row went first in the push and first again on the copy, so one superseded by a lesson
    the copy did not hold yet was refused, and every later push stopped there (CodeRabbit CLI review).
    A live declaration still goes first, for the lessons that carry its tag."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="golang", scope="org", id="golang")
    core.record(store, type="Vocabulary", title="go-old", scope="org", id="go-old")
    newer = core.record(store, type="Rule", title="Use the go tag", scope="org", tags="golang", id="newer")
    core.retire(store, "go-old", "renamed", by=newer)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert deployed.copy.get_node("go-old").status == "superseded"
    assert [r.by for r in deployed.copy.retirements("go-old")] == [newer]


def test_retirements_are_split_across_requests_under_the_copys_cap():
    """A batch carried every retirement of its hundred lessons, and the copy refuses a request of more than
    its cap of rows of a kind (CodeRabbit CLI review). Each request now stays under it."""
    from okl.client import _batches
    store = Store("sqlite:///:memory:")
    try:
        nodes = []
        for i in range(3):
            node_id = f"r{i}"
            store.add_node(Node(id=node_id, type="Rule", title=f"t{i}", scope="org", status="obsolete"))
            for k in range(core.IMPORT_MAX_ROWS // 2 + 1):
                store.log_retirement(node_id, "obsolete", f"reason {k}")
            nodes.append(asdict(store.get_node(node_id)))
        batches = _batches(store, nodes, [])
        assert len(batches) == 3                                      # two would carry more than the cap
        assert all(len(b["retirements"]) <= core.IMPORT_MAX_ROWS for b in batches)
        assert sum(len(b["retirements"]) for b in batches) == 3 * (core.IMPORT_MAX_ROWS // 2 + 1)
    finally:
        store.close()


def test_a_retired_tag_declaration_reaches_an_empty_copy_before_the_lessons_carrying_its_tag(deployed):
    """Only a live declaration went first, so a retired one, which still declares its tag, came after the
    lessons carrying it, and an empty copy refused them, and every push stopped there (the CodeRabbit sweep
    before 0.21.0). Each lesson now goes after the declarations of its tags, in the push and on the copy."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id="z-tag")
    core.record(store, type="Rule", title="Keep the custom tag", scope="org", tags="customtag", id="a-rule")
    for i in range(core.IMPORT_MAX_ROWS // 4 + 3):        # more than a request of them, all sorting first
        core.record(store, type="Rule", title=f"Tagged {i}", scope="org", tags="customtag", id=f"a-{i:03d}")
    core.retire(store, "z-tag", "no longer used for new lessons", obsolete=True)
    empty = Store("sqlite:///:memory:")
    try:                                                                                # the lesson sent first
        core.import_rows(empty, [_row(store, "a-rule"), _row(store, "z-tag")], [],
                         [asdict(w) for w in store.retirements("z-tag")])
        assert _rows(empty) == [_row(store, "a-rule"), _row(store, "z-tag")]
    finally:
        empty.close()
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0                     # and through a push
    assert next(body for path, body in deployed.sent if path == "/sync")["nodes"][0]["id"] == "z-tag"  # the push alone
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("z-tag") == store.retirements("z-tag")


@pytest.mark.parametrize(("rule", "tag", "fillers"), [("a-rule", "z-tag", 0), ("b-r", "a-v", 0), ("a-rule", "z-tag", 98)])
def test_a_tag_declaration_replaced_by_a_lesson_carrying_its_tag_reaches_a_copy_that_holds_it(deployed, rule, tag, fillers):
    """The lesson needed the declaration for its tag and the declaration needed the lesson as its
    replacement, so one order of their ids put the declaration first and the copy refused it, on every
    later push (two checks of the review after writing). A tag the copy declares already needs nothing,
    and a declaration comes after the lesson that replaced it, whichever side of a request's cut."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id=tag)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    for i in range(fillers):
        core.record(store, type="Rule", title=f"Filler {i}", scope="org", id=f"m-{i:03d}")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id=rule)
    core.retire(store, tag, "folded into the lesson", by=rule)
    assert main(["push"]) == 0
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements(tag) == store.retirements(tag)


def _lands_alone(rows: list[dict], retirements: list[dict]) -> list[dict]:
    """The rows as an empty copy holds them after one import of them, sent in this order."""
    empty = Store("sqlite:///:memory:")
    try:
        core.import_rows(empty, rows, [], retirements)
        return _rows(empty)
    finally:
        empty.close()


@pytest.mark.parametrize(("rule", "tag", "fillers"), [("a-rule", "z-tag", 0), ("b-r", "a-v", 0), ("a-rule", "z-tag", 98)])
def test_a_tag_declaration_replaced_by_a_lesson_carrying_its_tag_reaches_an_empty_copy(deployed, capsys, rule, tag, fillers):
    """The lesson needs the declaration for its tag, and the declaration needs the lesson as its replacement,
    so a copy that held neither refused the push with a named 400, and every later push stopped there (the
    review round on #556). The declaration now arrives live first, as it was before it was retired, then the
    lesson, then the declaration again, retired with its record: a status still changes only with the
    retirement that says it. The push sends that order and the copy makes it from the two rows alone, each on
    its own, whichever side of a request's cut the live declaration falls. Sent twice, it is one lesson."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id=tag)
    for i in range(fillers):
        core.record(store, type="Rule", title=f"Filler {i}", scope="org", id=f"m-{i:03d}")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id=rule)
    core.retire(store, tag, "folded into the lesson", by=rule)
    why = [asdict(w) for w in store.retirements(tag)]
    for sent in ([_row(store, tag), _row(store, rule)], [_row(store, rule), _row(store, tag)]):   # the copy alone
        assert _lands_alone(sent, why) == sorted(sent, key=lambda r: r["id"])
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    sent = [(n["id"], n["status"]) for path, body in deployed.sent if path == "/sync" for n in body["nodes"]]
    assert [s for s in sent if s[0] in (tag, rule)] == [(tag, None), (rule, None), (tag, "superseded")]  # the push alone
    assert f"pushed {fillers + 2} lesson(s) and 1 edge(s) to okl.test; 0 lesson(s)" in capsys.readouterr().out
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements(tag) == store.retirements(tag)
    before = len(deployed.sent)
    assert main(["push"]) == 0 and len(deployed.sent) == before        # nothing new: nothing sent, never live again


def test_a_tag_declaration_in_a_cycle_of_three_lessons_reaches_an_empty_copy(deployed):
    """A declaration replaced by one lesson, that lesson replaced by a second, and the second carrying the
    declared tag: each of the three waits for the next, so no order of them could reach a copy holding none.
    The declaration arrives live first, as in a cycle of two."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id="v-tag")
    core.record(store, type="Rule", title="The first replacement", scope="org", id="a-first")
    core.retire(store, "v-tag", "folded into a lesson", by="a-first")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id="b-second")
    core.retire(store, "a-first", "said better", by="b-second")
    rows = [_row(store, i) for i in ("a-first", "b-second", "v-tag")]
    why = [asdict(w) for i in ("v-tag", "a-first") for w in store.retirements(i)]
    for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2), (2, 0, 1)):                                  # the copy alone
        assert _lands_alone([rows[i] for i in order], why) == rows
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    sent = [(n["id"], n["status"]) for path, body in deployed.sent if path == "/sync" for n in body["nodes"]]
    assert sent == [("v-tag", None), ("b-second", None), ("a-first", "superseded"), ("v-tag", "superseded")]
    assert _rows(deployed.copy) == _rows(store)
    assert [deployed.copy.retirements(i) for i in ("v-tag", "a-first")] == [store.retirements(i) for i in ("v-tag", "a-first")]


def test_two_tag_declarations_each_replaced_by_a_lesson_carrying_the_others_tag_reach_an_empty_copy(deployed):
    """Two declarations in one cycle, each replaced by a lesson that carries the other's tag: both go live first,
    and each retired row could come before its own live copy, which the copy then refused as a lesson it held
    retired arriving live, on every push (the review of the follow-ups to #555). Each retired row waits for its
    own live copy now, whatever the ids."""
    import itertools
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="tagone", scope="org", id="a")
    core.record(store, type="Vocabulary", title="tagtwo", scope="org", id="b")
    core.record(store, type="Rule", title="Carry tag two", scope="org", tags="tagtwo", id="c")
    core.record(store, type="Rule", title="Carry tag one", scope="org", tags="tagone", id="d")
    core.retire(store, "a", "folded into a lesson", by="c")
    core.retire(store, "b", "folded into a lesson", by="d")
    rows = [_row(store, i) for i in "abcd"]
    why = [asdict(w) for i in "ab" for w in store.retirements(i)]
    for order in itertools.permutations(range(4)):                                               # the copy alone
        assert _lands_alone([rows[i] for i in order], why) == rows, order
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert _rows(deployed.copy) == _rows(store)


def test_sending_a_push_again_is_harmless_when_a_declaration_went_live_first(deployed):
    """A request that carries a declaration's live copy and then its retired row was refused when sent again:
    the live copy arrived over the row the first sending had retired (the review of the follow-ups to #555).
    A copy that holds the lesson already skips the live copy."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id="v-tag")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id="a-rule")
    core.retire(store, "v-tag", "folded into the lesson", by="a-rule")
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    bodies = [body for path, body in deployed.sent if path == "/sync"]
    assert any(n["id"] == "v-tag" and n["status"] is None for b in bodies for n in b["nodes"])     # it went live first
    for body in bodies:
        r = deployed.api.post("/sync", json=body, headers={"Authorization": "Bearer s3cret"})
        assert r.status_code == 200, r.text
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("v-tag") == store.retirements("v-tag")


def test_a_declaration_renamed_and_then_replaced_by_a_lesson_carrying_its_new_tag_reaches_a_copy_holding_the_old(deployed):
    """The copy held a declaration live under its old title. Renamed locally and then replaced by a lesson that
    carries the new tag, it went live first, and the copy skipped that live copy because it held the lesson,
    so the lesson's new tag was undeclared and refused, on every push (CodeRabbit's review of #558). A copy
    holding it under another title takes the live copy."""
    import dataclasses
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="oldsubject", scope="org", id="v-tag")
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    store.add_node(dataclasses.replace(store.get_node("v-tag"), title="newsubject"))
    core.record(store, type="Rule", title="Carry the new subject", scope="org", tags="newsubject", id="a-rule")
    core.retire(store, "v-tag", "folded into the lesson", by="a-rule")
    assert main(["push"]) == 0
    assert _rows(deployed.copy) == _rows(store)


def test_a_retired_declaration_renamed_and_then_replaced_by_a_lesson_carrying_its_new_tag_reaches_a_copy_holding_the_old(deployed):
    """The copy held a declaration retired under its old title, which declares the old tag. Renamed locally (okl
    update) and then replaced by a lesson that carries the new tag, it went live first, and the copy skipped that
    live copy because it held the lesson retired, so the new tag was undeclared and the lesson refused, on every
    push (the CodeRabbit sweep before 0.22.0). The copy takes the live copy at the status it holds, since no push
    brings a retired lesson back, and the record of why only with the retired row: a request refused between the
    two logs no replacement the copy does not hold. Sent again, the copy declares the tag and writes no live copy."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="oldsubject", scope="org", id="v-tag")
    core.retire(store, "v-tag", "no longer used for new lessons", obsolete=True)
    held, held_why = _row(store, "v-tag"), [asdict(w) for w in store.retirements("v-tag")]
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    core.update(store, "v-tag", title="newsubject")
    core.record(store, type="Rule", title="Carry the new subject", scope="org", tags="newsubject", id="a-rule")
    core.retire(store, "v-tag", "folded into the lesson", by="a-rule")
    why = [asdict(w) for w in store.retirements("v-tag")]
    other = Store("sqlite:///:memory:")
    try:                                    # the copy alone, refused after the live copy: the old status, no new record
        core.import_rows(other, [held], [], held_why)
        with pytest.raises(ValueError, match="a-rule"):
            core.import_rows(other, [{**_row(store, "v-tag"), "status": None},
                                     {**_row(store, "a-rule"), "tags": "not-a-tag"}, _row(store, "v-tag")], [], why)
        assert other.get_node("v-tag").status == "obsolete" and other.retirements("v-tag") == store.retirements("v-tag")[:1]
    finally:
        other.close()
    before = len(deployed.sent)
    assert main(["push"]) == 0
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("v-tag") == store.retirements("v-tag")
    for body in [body for path, body in deployed.sent[before:] if path == "/sync"]:
        r = deployed.api.post("/sync", json=body, headers={"Authorization": "Bearer s3cret"})
        assert r.status_code == 200, r.text
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("v-tag") == store.retirements("v-tag")


@pytest.mark.parametrize("retired", [False, True])
def test_a_lesson_retyped_as_a_declaration_and_replaced_by_a_lesson_carrying_its_tag_reaches_a_copy_holding_the_old_type(deployed, retired):
    """A tag recorded as the wrong type and corrected with okl update: the copy held the row as a Rule with the
    tag for its title, which declares nothing, and skipped the declaration's live copy as though it did, so the
    lesson carrying the tag was refused, on every push (the CodeRabbit sweep before 0.22.0). Only a tag the copy
    declares already makes the live copy needless."""
    store = Client()._local_store()
    core.record(store, type="Rule", title="customtag", scope="org", id="v-tag")
    if retired:
        core.retire(store, "v-tag", "recorded as the wrong type", obsolete=True)
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    core.update(store, "v-tag", type="Vocabulary")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id="a-rule")
    core.retire(store, "v-tag", "folded into the lesson", by="a-rule")
    assert main(["push"]) == 0
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("v-tag") == store.retirements("v-tag")


def test_a_push_stopped_after_a_declarations_live_copy_is_completed_by_the_next(deployed):
    """A request refused after a declaration's live copy leaves the copy holding it live with no record of why,
    as any lesson that arrived live; the next push sends it again retired, with its reason, and the copy ends
    as the local store (the review of the follow-ups to #555)."""
    store = Client()._local_store()
    core.record(store, type="Vocabulary", title="customtag", scope="org", id="v-tag")
    core.record(store, type="Rule", title="Carry the custom tag", scope="org", tags="customtag", id="a-rule")
    core.retire(store, "v-tag", "folded into the lesson", by="a-rule")
    refused = _sync(deployed, [{**_row(store, "v-tag"), "status": None}, {**_row(store, "a-rule"), "tags": "not-a-tag"}])
    assert refused.status_code == 400
    assert deployed.copy.get_node("v-tag").status is None and deployed.copy.retirements("v-tag") == []
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert _rows(deployed.copy) == _rows(store)
    assert deployed.copy.retirements("v-tag") == store.retirements("v-tag")


def test_a_lesson_retired_more_often_than_one_request_holds_reaches_the_copy_whole(deployed):
    """Every retirement of a lesson went in the request carrying it, so one retired more often than the
    copy's cap was refused for good (the CodeRabbit sweep before 0.21.0). The newest go with the lesson and
    the rest in requests of their own, each under the cap, and never cut between two of one millisecond:
    the copy reads by time, then arrival, and the older would have read as the newer (CodeRabbit CLI)."""
    from okl.client import _batches
    from okl.store import Retirement
    store = Client()._local_store()
    core.record(store, type="Rule", title="Retry with a budget", scope="org", id="often")
    for k in range(core.IMPORT_MAX_ROWS):           # two to a millisecond, so a plain cut parts the oldest two
        store._impl.log_retirement(Retirement(at=1_700_000_000_000 + k // 2, node_id="often", kind="obsolete",
                                              reason=f"reason {k}"))
    core.retire(store, "often", f"reason {core.IMPORT_MAX_ROWS}", obsolete=True)
    batches = _batches(store, [asdict(store.get_node("often"))], [])
    assert all(len(b["retirements"]) <= core.IMPORT_MAX_ROWS for b in batches)
    assert [r["reason"] for r in batches[0]["retirements"]][-1] == f"reason {core.IMPORT_MAX_ROWS}"
    assert [r["reason"] for r in batches[1]["retirements"]] == ["reason 0", "reason 1"]
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    assert deployed.copy.retirements("often") == store.retirements("often")      # in the same order
    assert len(deployed.copy.retirements("often")) == core.IMPORT_MAX_ROWS + 1
    before = len(deployed.sent)
    assert main(["push"]) == 0 and len(deployed.sent) == before                   # nothing new: nothing sent


def test_an_edge_an_older_okl_kept_is_left_out_and_said_not_allowed_to_block_the_push(deployed, capsys):
    """An edge with an empty end, which an older okl took and this one refuses, made the copy refuse every
    push for good (CodeRabbit CLI review). It is left out, counted on stderr, and kept locally."""
    import contextlib
    import sqlite3
    _fill(Client())
    with contextlib.closing(sqlite3.connect(deployed.repo / ".okl" / "okl.db")) as con:
        con.execute("INSERT INTO edge (src, rel, dst, created_at) VALUES ('close-the-body', 'SUPERSEDES', '', 1)")
        con.commit()
    assert main(["push", "--to", TARGET, "--token", "s3cret"]) == 0
    said = capsys.readouterr()
    assert "left out 1 edge(s) this okl no longer accepts" in said.err
    assert all(e["dst"] for e in core.all_edges(deployed.copy))
