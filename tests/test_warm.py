"""The warm model (warm.py, #293, REPORT §4z), with a stub encoder in place of EmbeddingGemma:
what it adds to the briefing, what happens when it does not answer, the index, and the
server's protocol. No model is loaded here."""
import base64
import contextlib
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from okl import core, hub, warm
from okl.client import warm_setting
from okl.store import MissingExtraError, Store

# Each concept is a direction; a text points along the concepts whose words it holds.
CONCEPTS = [("logged out", "session", "token", "reload", "refresh"), ("invoice", "billing", "charge")]


def _stub(texts: list[str], _kind: str) -> list[list[float]]:
    rows = []
    for text in texts:
        v = [0.0] * warm.DIM
        for i, words in enumerate(CONCEPTS):
            if any(w in text.lower() for w in words):
                v[i] = 1.0
        if not any(v):
            v[warm.DIM - 1] = 1.0
        norm = sum(x * x for x in v) ** 0.5
        rows.append([x / norm for x in v])
    return rows


@pytest.fixture
def stub():
    """Encode in this process with the stub, and stop after the test."""
    warm.set_encoder(_stub)
    yield
    warm.set_encoder(None)


def _store() -> Store:
    s = Store("sqlite:///:memory:")
    core.record(s, type="Rule", scope="org", id="tokens", title="store access tokens in memory, never in web storage",
                triggers=["the session token disappears after a page refresh"])
    core.record(s, type="Rule", scope="org", id="pages", title="pagination cursor format")
    return s


def test_meaning_briefs_a_lesson_that_shares_no_word_with_the_prompt(stub):
    """A prompt in other words than the lesson's: no full-text candidate, so nothing without the
    model; with it, the model's nearest lesson clears the line by meaning (§4w, §4z)."""
    s = _store()
    try:
        warm.index(s)
        task = "users get logged out whenever they reload the app"
        assert core.briefed_ids(core.check(s, repo="r", task=task)) == []
        on = core.check(s, repo="r", task=task, warm=True)
        assert core.briefed_ids(on) == ["tokens"]
        assert on["warm"] is True
        assert on["rules"][0]["warm_score"] == 1.0
    finally:
        s.close()


def test_without_an_answer_the_briefing_is_the_model_free_one_and_says_why(monkeypatch):
    """No server and no encoder: the same briefing as without the model, the reason in the
    result, and never an exception into the prompt hook."""
    monkeypatch.setenv("OKL_WARM_SOCKET", str(Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "none.sock"))
    s = _store()
    try:
        task = "the session token disappears after a refresh"
        off = core.check(s, repo="r", task=task)
        on = core.check(s, repo="r", task=task, warm=True)
        assert core.briefed_ids(on) == core.briefed_ids(off)
        assert on["warm"] is False
        assert "warm" in on["warm_unavailable"]
    finally:
        s.close()


def test_the_floor_decision_does_not_ask_the_model(stub):
    """The meaning score belongs to the calibrated line; the floor decides on words alone."""
    s = _store()
    try:
        warm.index(s)
        res = core.check(s, repo="r", task="users get logged out whenever they reload", decision="floor", warm=True)
        assert core.briefed_ids(res) == []
        assert "warm_unavailable" not in res
    finally:
        s.close()


def test_the_index_embeds_what_changed_and_drops_what_is_gone(stub):
    """A lesson is embedded once per change of its phrasings, one row per phrasing, and a
    retired lesson's vectors go."""
    s = _store()
    try:
        assert warm.index(s)["embedded"] == 2
        assert warm.index(s)["embedded"] == 0
        core.update(s, "pages", triggers=["the next page repeats the last row"])
        assert warm.index(s)["embedded"] == 1
        core.retire(s, "pages", reason="replaced by keyset pagination")
        assert warm.index(s)["removed"] == 1
        rows = {node_id: blob for node_id, _h, blob in s.embeddings(warm.MODEL_ID)}
        assert len(rows["tokens"]) == 2 * warm.DIM * 4   # title, and one trigger
    finally:
        s.close()


def test_the_server_answers_ping_embed_and_stop(monkeypatch):
    """The protocol end to end over a real socket, the model replaced by the stub."""
    path = Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"
    monkeypatch.setenv("OKL_WARM_SOCKET", str(path))
    monkeypatch.setattr(warm, "load_model", lambda: _stub)
    server = threading.Thread(target=warm.serve, kwargs={"idle_exit_s": 30}, daemon=True)
    server.start()
    deadline = time.monotonic() + 5
    while warm.ping() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert warm.ping()["model"] == warm.MODEL_ID
    assert warm.embed(["a session token"], "query") == _stub(["a session token"], "query")
    assert warm.stop() is True
    server.join(timeout=5)
    assert not server.is_alive()
    assert not path.exists()
    assert warm.ping() is None


@contextlib.contextmanager
def _answering(monkeypatch, reply):
    """A process on the warm socket that is not okl's server: `reply(conn)` answers each request."""
    path = Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"
    monkeypatch.setenv("OKL_WARM_SOCKET", str(path))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(8)
    srv.settimeout(0.05)   # closing a socket does not wake an accept() on Linux, so it looks for `over`
    over = threading.Event()

    def run():
        while not over.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            with conn, contextlib.suppress(OSError):   # a client that gave up has closed its end
                conn.settimeout(5)
                while (chunk := conn.recv(1 << 16)) and not chunk.endswith(b"\n"):
                    pass
                if chunk:
                    reply(conn)
    server = threading.Thread(target=run, daemon=True)
    server.start()
    try:
        yield
    finally:
        over.set()
        server.join(timeout=10)
        srv.close()
    assert not server.is_alive()


def test_a_reply_sent_a_byte_at_a_time_ends_at_the_deadline(monkeypatch):
    """The timeout is for the whole exchange: set on each read, it started again at every byte, and a
    reply dripped one every 0.6 s held a prompt 4.9 s past a 1 s deadline (#635)."""
    def drip(conn):
        for byte in b'{"ok": true, "vectors": ""}\n':
            time.sleep(0.1)
            conn.sendall(bytes([byte]))
    with _answering(monkeypatch, drip):
        started = time.monotonic()
        with pytest.raises(warm.WarmUnavailableError, match="did not answer within 0.3 s") as e:
            warm.embed(["a"], "query", timeout=0.3)
        assert time.monotonic() - started < 1.0
        assert e.value.reason == "unavailable"   # it runs: never read as a server to start


def test_no_time_left_is_no_answer_in_time_not_a_server_that_is_not_running(monkeypatch):
    """settimeout(0) means "do not wait", and its error is the one that starts a server."""
    with _answering(monkeypatch, lambda conn: None), pytest.raises(warm.WarmUnavailableError) as e:
        warm.embed(["a"], "query", timeout=0)
    assert e.value.reason == "unavailable"


def _rows(n: int, dim: int = warm.DIM) -> str:
    return base64.b64encode(warm._pack([[1.0] + [0.0] * (dim - 1)] * n)).decode()


@pytest.mark.parametrize("raw", [
    pytest.param(b'{"ok": "\xff"}', id="not UTF-8"),
    pytest.param(b"{", id="not JSON"),
    pytest.param(b"", id="nothing"),
    pytest.param(b"[]", id="a list"),
    pytest.param(b"[" * 200_000, id="nested past what json reads"),
    pytest.param(b'{"ok": true}', id="no vectors"),
    pytest.param(b'{"ok": true, "vectors": 5}', id="vectors not text"),
    pytest.param(b'{"ok": true, "vectors": "a"}', id="not base64"),
    pytest.param(b'{"ok": true, "vectors": "AAAA"}', id="not whole floats"),
    pytest.param(b'{"ok": true, "vectors": ""}', id="no rows"),
    pytest.param(json.dumps({"ok": True, "vectors": _rows(1, warm.DIM - 1)}).encode(), id="a short row"),
    pytest.param(json.dumps({"ok": True, "vectors": _rows(50)}).encode(), id="more rows than texts"),
])
def test_a_reply_that_is_not_the_expected_shape_briefs_without_the_model_and_says_why(monkeypatch, raw):
    """Each ended `okl check` with an error, which blocks the prompt (#635): in the prompt's own vector,
    in a long prompt's pieces (prime) and in the lessons recorded since the index (refresh)."""
    long = DOUBLE + ". " + " ".join(f"filler{i}" for i in range(45)) + " then close the handle"
    s = _store()
    try:
        warm.set_encoder(_stub)
        try:
            warm.index(s)
        finally:
            warm.set_encoder(None)
        with _answering(monkeypatch, lambda conn: conn.sendall(raw + b"\n")):
            for since in (False, True):
                if since:
                    core.record(s, type="Rule", scope="org", id="since", title="a lesson recorded since the index")
                for task in (DOUBLE, long):
                    on = core.check(s, repo="r", task=task, warm=True)
                    assert on["warm"] is False and "unreadable answer" in on["warm_unavailable"]
                    assert on["warm_reason"] == "unavailable"
                    assert on.get("warm_unindexed", 0) == since
            assert warm.ping() is None   # `okl warm status` reads its fields
    finally:
        s.close()


def test_the_warm_setting_reads_env_over_config():
    """Unset is None, the automatic default; OKL_WARM wins over the config; an empty value falls
    through; an unknown one is refused."""
    assert warm_setting(None, None) is None
    assert warm_setting("", False) is False
    assert warm_setting(None, False) is False
    assert warm_setting(None, True) is True
    assert warm_setting("0", True) is False
    assert warm_setting("on", None) is True
    with pytest.raises(ValueError, match="warm"):
        warm_setting("maybe", None)


def _serving(monkeypatch) -> tuple[Path, threading.Thread]:
    """A stub-model server on a short socket path, answering ping before this returns."""
    path = Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"
    monkeypatch.setenv("OKL_WARM_SOCKET", str(path))
    monkeypatch.setattr(warm, "load_model", lambda: _stub)
    server = threading.Thread(target=warm.serve, kwargs={"idle_exit_s": 30}, daemon=True)
    server.start()
    deadline = time.monotonic() + 5
    while warm.ping() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    return path, server


def test_a_client_that_vanishes_does_not_end_the_server(monkeypatch):
    """A prompt gives up after TIMEOUT_S and closes its socket; the late answer met a broken pipe
    and ended the server, so the next prompt started another (review on #300)."""
    import socket
    path, server = _serving(monkeypatch)
    for request in (b'{"op": "embed", "kind": "query", "texts": ["a session token"]}\n', b"", b"not json\n"):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(path))
        if request:
            s.sendall(request)
        s.close()   # gone before the answer
    time.sleep(0.2)
    assert warm.ping()["served"] >= 0
    assert server.is_alive()
    warm.stop()
    server.join(timeout=5)


def _unfinished(path: Path) -> socket.socket:
    """A client that connects, sends the start of a request, and stops there."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(str(path))
    s.sendall(b'{"op": "embed", ')
    return s


def test_a_client_that_never_finishes_its_request_keeps_no_prompt_from_the_model(monkeypatch):
    """The server read one connection to its end before it looked at the next: a client that stopped
    part way kept every prompt waiting, and so briefed without the model, for 30 s (#635)."""
    path, server = _serving(monkeypatch)
    stuck = [_unfinished(path) for _ in range(3)]
    try:
        for _ in range(3):
            assert warm.embed(["a session token"], "query") == _stub(["a session token"], "query")
        stuck[0].sendall(b'"kind": "query", "texts": ["late"]}\n')   # it was slow, not gone: still answered
        stuck[0].settimeout(5)
        assert stuck[0].recv(20).startswith(b'{"ok": true')
        assert warm.stop() is True   # and none of them holds the server up
        server.join(timeout=5)
        assert not server.is_alive()
    finally:
        for s in stuck:
            s.close()


def test_the_server_closes_a_connection_whose_request_never_comes(monkeypatch):
    """Kept open, each would hold a file of a process that runs for hours."""
    monkeypatch.setattr(warm, "REQUEST_S", 0.2)
    path, server = _serving(monkeypatch)
    with contextlib.closing(_unfinished(path)) as s:
        s.settimeout(5)
        assert s.recv(1) == b""
    warm.stop()
    server.join(timeout=5)


def test_one_server_at_a_time(monkeypatch):
    """While one server holds the lock a second exits at once, and start() spawns nothing: a
    server still loading answers no ping, and every prompt started another (review on #300)."""
    path, server = _serving(monkeypatch)
    assert warm.serve(path, idle_exit_s=1) == 0   # gives up after a second: the first holds the lock
    assert warm.ping()["served"] == 0
    spawned = []
    monkeypatch.setattr(warm, "installed", lambda: True)
    monkeypatch.setattr(warm, "ping", lambda timeout=warm.TIMEOUT_S: None)   # as while loading
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    assert warm.start() is None
    assert spawned == []
    monkeypatch.undo()
    monkeypatch.setenv("OKL_WARM_SOCKET", str(path))
    warm.stop()
    server.join(timeout=5)


def test_ping_counts_the_queries_it_answered(monkeypatch):
    """evals/warm_latency.py tells a warm check from a fallback by this count (review on #300)."""
    _path, server = _serving(monkeypatch)
    before = warm.ping()["served"]
    warm.embed(["a session token"], "query")
    assert warm.ping()["served"] == before + 1
    warm.stop()
    server.join(timeout=5)


def test_a_lesson_without_a_vector_answers_to_the_line_for_words(stub):
    """A lesson recorded since the last index has no vector; held to the meaning line on words
    alone, it lost a briefing the model-free decision gave it (review on #300)."""
    s = _store()
    try:
        warm.index(s)
        core.record(s, type="Rule", scope="org", id="fresh", title="rotate webhook signing secrets on schedule")
        task = "rotate the webhook signing secrets"
        assert core.briefed_ids(core.check(s, repo="r", task=task)) == ["fresh"]
        on = core.check(s, repo="r", task=task, warm=True)
        assert on["warm"] is True
        assert "fresh" in core.briefed_ids(on)
    finally:
        s.close()


def test_a_remote_check_says_the_warm_model_did_not_run(monkeypatch):
    """A shared service has no warm model and no field for it; the answer says so rather than
    read as briefed by meaning (review on #300)."""
    from okl.client import Client
    c = Client(config={"repo": "r", "service_url": "http://service.invalid"})
    c.warm = True
    monkeypatch.setattr("okl.client.drift.annotate_briefing", lambda *a, **k: None)
    monkeypatch.setattr(c, "_post", lambda path, body: {"repo": "r", "task": body["task"], "rules": [],
                                                         "match_count": 0, "decision": body["decision"]})
    res = c.check("a task")
    assert res["warm"] is False
    assert "shared service" in res["warm_unavailable"]


def test_a_failed_start_is_said_not_raised(monkeypatch, tmp_path):
    """Starting the server in the background cannot fail the briefing it follows (review on #300)."""
    from okl.client import Client
    monkeypatch.setenv("OKL_WARM_SOCKET", str(Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "none.sock"))
    s = _store()
    warm.set_encoder(_stub)
    warm.index(s)        # vectors present, so the only thing missing is the server
    warm.set_encoder(None)
    c = Client(config={"repo": "r"})
    c.warm = True
    monkeypatch.setattr(c, "_local_store", lambda: s)
    monkeypatch.setattr("okl.client.drift.annotate_briefing", lambda *a, **k: None)
    monkeypatch.setattr(warm, "installed", lambda: True)

    def broken_start(**_k):
        raise OSError("no room to start")
    monkeypatch.setattr(warm, "start", broken_start)
    res = c.check("the session token disappears after a refresh")
    assert "starting it failed: no room to start" in res["warm_unavailable"]


def test_without_flock_start_still_starts_one(monkeypatch):
    """Where flock does not exist the lock is a no-op context, which has no close(); start() raised
    AttributeError into the briefing instead of starting the server (review on #300)."""
    monkeypatch.setenv("OKL_WARM_SOCKET", str(Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"))
    monkeypatch.setattr(warm, "fcntl", None)
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    assert warm.start() is None
    assert len(spawned) == 1


def test_the_person_is_told_when_the_warm_model_did_not_run():
    """The reason was only in the JSON; the line the person sees says it too, and it is the
    check's own word on whether the model ran (review on #300)."""
    from okl.cli.lessons import _person_notes
    notes = _person_notes({"warm_unavailable": "the warm model is not running: `okl warm start`"})
    assert "okl · briefed without the warm model: the warm model is not running: `okl warm start`" in notes
    assert not [n for n in _person_notes({"warm": True}) if "warm" in n]


def test_by_default_the_model_runs_for_a_local_indexed_store_and_is_silent_otherwise(stub, monkeypatch):
    """The decision recorded in §4z: unset, warm is on for a local store `okl warm index` has
    embedded, where the model can load, and says nothing for a store never indexed, a shared
    store, or one stopped with `okl warm stop`; set off, it never runs (review on #300)."""
    from okl.store import Store as StoreClass
    monkeypatch.setattr(warm, "installed", lambda: True)
    task = "users get logged out whenever they reload the app"
    s = _store()
    try:
        never = core.check(s, repo="r", task=task, warm=None)
        assert "warm" not in never
        assert "warm_unavailable" not in never
        warm.index(s)
        auto = core.check(s, repo="r", task=task, warm=None)
        assert auto["warm"] is True
        assert core.briefed_ids(auto) == ["tokens"]
        assert core.briefed_ids(core.check(s, repo="r", task=task, warm=False)) == []
        with monkeypatch.context() as m:   # a shared database: one person's index is not everyone's opt-in
            m.setattr(StoreClass, "local", property(lambda self: False))
            shared = core.check(s, repo="r", task=task, warm=None)
            assert "warm" not in shared and core.briefed_ids(shared) == []
        warm.stop()                        # no server answers; the record is what keeps it off
        stopped = core.check(s, repo="r", task=task, warm=None)
        assert "warm" not in stopped and "warm_unavailable" not in stopped
    finally:
        s.close()


def test_an_indexed_store_that_lost_the_extra_says_so(stub, monkeypatch):
    """An upgrade that reinstalls without the warm extra turned the model off with no word; the
    store's own vectors say the person opted in (review on #300)."""
    s = _store()
    try:
        warm.index(s)
        monkeypatch.setattr(warm, "installed", lambda: False)
        res = core.check(s, repo="r", task="users get logged out whenever they reload the app", warm=None)
        assert "extra is not installed" in res["warm_unavailable"]
        assert res["warm_reason"] == "unavailable" and res["warm"] is False
    finally:
        s.close()


def _client_on(monkeypatch, s, warm_setting=None):
    """A local Client over `s`, with the warm setting given and drift marks off."""
    from okl.client import Client
    c = Client(config={"repo": "r"})
    c.warm = warm_setting
    monkeypatch.setattr(c, "_local_store", lambda: s)
    monkeypatch.setattr("okl.client.drift.annotate_briefing", lambda *a, **k: None)
    return c


def test_a_prompt_that_finds_no_server_starts_one_and_not_one_per_prompt(monkeypatch):
    """The default starts the server for the next prompt and says so; a server that did not come
    up is not started again on every prompt, and the line names its log (review on #300)."""
    s = _store()
    warm.set_encoder(_stub)
    warm.index(s)
    warm.set_encoder(None)
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    c = _client_on(monkeypatch, s)
    first = c.check("the session token disappears after a refresh")
    assert first["warm_reason"] == "not_running"
    assert "starting now for the next prompt" in first["warm_unavailable"]
    assert len(spawned) == 1
    soon = c.check("the session token disappears after a refresh")      # still coming up
    assert "still loading" in soon["warm_unavailable"]
    import os
    old = time.time() - warm.STARTING_S - 1                            # and then it never came up
    os.utime(warm._started_path(), (old, old))
    second = c.check("the session token disappears after a refresh")
    assert "did not come up after its last start" in second["warm_unavailable"]
    assert str(warm.log_path()) in second["warm_unavailable"]
    assert len(spawned) == 1


def test_okl_warm_stop_is_not_undone_by_the_next_prompt(monkeypatch):
    """`okl warm stop` was undone at once: the next prompt found no server and started one
    (review on #300). Asked for explicitly, the stopped model says how to resume it."""
    s = _store()
    warm.set_encoder(_stub)
    warm.index(s)
    warm.set_encoder(None)
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    assert warm.stop() is False                     # none was running; it stays off anyway
    auto = _client_on(monkeypatch, s).check("the session token disappears after a refresh")
    assert "warm_unavailable" not in auto
    asked = _client_on(monkeypatch, s, True).check("the session token disappears after a refresh")
    assert "stopped with `okl warm stop`" in asked["warm_unavailable"]
    assert spawned == []
    warm.start()                                   # the default's start for a prompt keeps the stop
    assert warm.stopped() and len(spawned) == 1
    warm.resume()                                  # the person's own start, index or serve undoes it
    assert not warm.stopped()


def test_the_server_is_started_detached_from_the_prompt_hook(monkeypatch):
    """The hook reads okl's output through $(...), which waits for every holder of the pipe: a
    server that inherited it would hold the prompt to Claude Code's 30 s limit (review on #300)."""
    import subprocess
    monkeypatch.setattr(warm, "installed", lambda: True)
    calls = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: calls.append(k))
    warm.start()
    (k,) = calls
    assert k["stdin"] is subprocess.DEVNULL and k["stderr"] is subprocess.STDOUT
    assert k["stdout"] not in (None, subprocess.PIPE) and k["stdout"].name == str(warm.log_path())
    assert k["start_new_session"] is True and k["close_fds"] is True


def test_the_lines_are_the_receipts_and_just_above_them():
    """Both briefing lines were copied by hand from a receipt, and a comment's copy slipped a
    digit (review on #300): each constant is the receipt's line at alpha 0.05, just above it."""
    import re

    from okl import decide
    text = (Path(__file__).resolve().parents[1] / "evals" / "results"
            / "bench-20261027-sel-dense-embeddinggemma-int8-words.txt").read_text()
    exact = next(ln for ln in text.splitlines() if ln.startswith("exact lines:"))
    for weight, line in ((8, warm.LINE), (0, decide.CALIBRATED_LINE)):
        m = re.search(rf"\bW {weight}: ([0-9.]+)", exact)
        assert m, f"no W {weight} line in the receipt"
        assert float(m.group(1)) < line <= float(m.group(1)) + 1e-6


def test_meaning_only_neighbours_are_not_counted_as_weak_matches(stub):
    """With the model on, the calibrated decision scored the model's own neighbours too, and the
    briefing said they shared too little of the task's subject (review on #300)."""
    s = _store()
    try:
        warm.index(s)
        task = "users get logged out whenever they reload the app"
        words = core.check(s, repo="r", task=task, decision="calibrated")
        on = core.check(s, repo="r", task=task, decision="calibrated", warm=True)
        assert core.briefed_ids(on) == ["tokens"]
        assert on["weak_matches"] == words["weak_matches"] == 0
    finally:
        s.close()


def _latency():
    """evals/warm_latency.py as a module (a script, not part of the package)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "warm_latency", Path(__file__).resolve().parents[1] / "evals" / "warm_latency.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_latency_receipt_times_the_decision_that_asks_the_model():
    """The floor never asks the model, so OKL_DECISION=floor in the caller's environment would
    time no model at all (review on #300)."""
    cmd = _latency().check_cmd("on", "rotate the secrets")
    assert cmd[cmd.index("--decision") + 1] == "tiered"


def test_only_a_prompt_that_asked_the_model_counts_toward_what_it_added():
    """A prompt that names no subject asks nothing, so its difference is not the model's
    (review on #300)."""
    times = {"on": [300.0, 130.0, 260.0], "off": [100.0, 120.0, 110.0]}
    assert _latency().model_diffs(times, [True, False, True]) == [150.0, 200.0]


def test_a_stop_reaches_a_server_that_was_loading_or_busy(monkeypatch):
    """A stop sent while the server loaded found no socket, and one that timed out while it was
    busy was never read: 1.6 GB stayed up for hours (review on #300). The record it leaves is."""
    path = Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"
    monkeypatch.setenv("OKL_WARM_SOCKET", str(path))
    monkeypatch.setattr(warm, "load_model", lambda: _stub)
    assert warm.stop() is False                    # nothing answers yet: it is still loading
    assert warm.serve(path, idle_exit_s=30) == 0   # and exits once loaded, never serving
    assert not path.exists()
    warm.resume()
    path, server = _serving(monkeypatch)
    warm._stopped_path().touch()                   # a stop whose request was never answered
    warm.ping()                                    # the next connection wakes the loop
    server.join(timeout=5)
    assert not server.is_alive()


def test_a_stop_is_answered_when_the_server_looks_for_the_record_first(monkeypatch):
    """stop() left its record before asking, so a server that looked for the record between its
    last answer and the stop request exited unasked, and `okl warm stop` said none had answered
    (#320; not a timeout). The server is held here after a ping until the stop request is on its
    way, where a busy machine put it."""
    _path, server = _serving(monkeypatch)
    sending, real_ask, real_handle = threading.Event(), warm._ask, warm._handle

    def ask(request, timeout):
        if request.get("op") == "stop":
            sending.set()
        return real_ask(request, timeout)

    def handle(*args):
        answer = real_handle(*args)
        sending.wait(5)
        return answer

    monkeypatch.setattr(warm, "_ask", ask)
    monkeypatch.setattr(warm, "_handle", handle)
    assert warm.ping() is not None
    assert warm.stop() is True
    assert warm.stopped()                          # and it stays off
    server.join(timeout=5)
    assert not server.is_alive()


def test_a_person_s_status_and_stop_wait_for_a_busy_server(monkeypatch, capsys):
    """`okl warm status` and `okl warm stop` waited TIMEOUT_S, the half second a prompt allows,
    so a server busy for longer (embedding a batch for `okl warm index`) read as not running,
    and a stop it obeyed said none had answered (#320)."""
    from okl.cli import main
    _path, server = _serving(monkeypatch)
    real_handle = warm._handle

    def busy(*args):
        time.sleep(warm.TIMEOUT_S + 0.5)
        return real_handle(*args)

    monkeypatch.setattr(warm, "_handle", busy)
    assert main(["warm", "status"]) == 0
    assert main(["warm", "stop"]) == 0
    status, stop = capsys.readouterr().out.splitlines()
    assert status.startswith("running")
    assert stop.startswith("stopped;")
    server.join(timeout=5)
    assert not server.is_alive()


def test_a_server_okl_starts_itself_does_not_undo_a_stop(monkeypatch):
    """start() spawned `okl warm serve`, which undoes `okl warm stop` for a person who runs it,
    so a prompt that found no server just as a stop landed brought the server back for good
    (review on #320). The person's own start and index undo the stop before they spawn it."""
    from okl.cli import main
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda cmd, **k: spawned.append(cmd))
    monkeypatch.setattr(warm, "serve", lambda *a, **k: 0)   # no model is loaded here
    warm.start()
    warm.stop()                                    # lands before the spawned server runs
    assert main(spawned[0][3:]) == 0               # the command after `python -m okl`
    assert warm.stopped()
    assert main(["warm", "serve"]) == 0            # a person's own serve still undoes it
    assert not warm.stopped()


def test_a_start_still_coming_up_reads_as_loading_not_failed(monkeypatch):
    """The new process has not taken the lock in its first seconds; a prompt then was told the
    start had failed (review on #300)."""
    import os
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    warm._started_path().parent.mkdir(parents=True, exist_ok=True)
    warm._started_path().touch()
    assert warm.revive() == "loading" and spawned == []
    old = time.time() - warm.STARTING_S - 1
    os.utime(warm._started_path(), (old, old))
    assert warm.revive() == "failed" and spawned == []
    old = time.time() - warm.RESTART_AFTER_S - 1
    os.utime(warm._started_path(), (old, old))
    assert warm.revive() == "started" and len(spawned) == 1


def test_a_start_right_after_a_stop_waits_for_the_old_server_to_let_go(monkeypatch, capsys):
    """`okl warm stop` returns once the server answers, before it lets go of its lock, and an
    `okl warm start` right after it read the held lock as a server loading: it spawned nothing and
    said it was starting in the background (#602). It now waits for the holder to answer or let go."""
    from okl.cli import main
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned, asked = [], []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda cmd, **k: spawned.append(cmd))
    real_start = warm.start
    monkeypatch.setattr(warm, "start", lambda **k: asked.append(k) or real_start(**k))
    exiting = warm._take_lock(warm.socket_path())   # the old server, between its answer and its exit
    threading.Timer(0.3, exiting.close).start()
    assert main(["warm", "start"]) == 0
    assert len(spawned) == 1, "the start gave up on a lock its holder was about to let go of"
    assert "starting in the background" in capsys.readouterr().out
    assert asked == [{"wait_s": 0.0, "settle_s": warm.SETTLE_S}] and warm.SETTLE_S == 5


def test_a_held_lock_that_never_lets_go_is_said_not_read_as_a_start(monkeypatch, capsys):
    """A holder that neither answers nor lets go (a server loading slowly, or slow to exit) ends a
    person's start at its deadline with nothing spawned, and says so: the start before #602 said it
    was starting in the background. A prompt's start returns at once (#602)."""
    from okl.cli import main
    # Arrange: the warm extra is there, a spawn is recorded instead of run, and the test itself
    # holds the server lock for the whole test, as a server that never answers nor exits would.
    monkeypatch.setattr(warm, "installed", lambda: True)
    spawned = []
    monkeypatch.setattr(warm.subprocess, "Popen", lambda cmd, **k: spawned.append(cmd))
    held = warm._take_lock(warm.socket_path())
    try:
        # Act and assert, a person's start: it retries until its settle time is spent, then says so.
        # The lower bound is the deadline itself, so it cannot flake on a slow runner.
        began = time.monotonic()
        with pytest.raises(warm.WarmBusyError):
            warm.start(wait_s=0.0, settle_s=0.4)
        assert time.monotonic() - began >= 0.4 and spawned == []
        # Act and assert, a prompt's start: one ping, no sleep, no retry, no spawn. Counted, not
        # timed: a wall-clock ceiling here could fail on a loaded runner with the code right (review on #602).
        pings, slept = [], []
        real_ping, real_time = warm.ping, warm.time
        monkeypatch.setattr(warm, "ping", lambda *a: pings.append(a) or real_ping(*a))
        monkeypatch.setattr(warm, "time", type("Clock", (), {
            "monotonic": staticmethod(real_time.monotonic),
            "sleep": staticmethod(lambda s: slept.append(s) or real_time.sleep(s))}))
        assert warm.start() is None and spawned == []
        assert len(pings) == 1 and slept == [], "a prompt's start waited on a held lock"
        monkeypatch.setattr(warm, "ping", real_ping)
        monkeypatch.setattr(warm, "time", real_time)
        # Act and assert, the CLI: the same holder is said, exit 2, and nothing goes to stdout.
        monkeypatch.setattr(warm, "SETTLE_S", 0.3)
        assert main(["warm", "start"]) == 2 and spawned == []
        out, err = capsys.readouterr()
        assert out == "" and "NOT STARTED" in err and "neither answered nor let go" in err
    finally:
        held.close()


def test_a_stop_returns_once_the_server_has_let_go(monkeypatch):
    """The server answers a stop before it leaves its loop and lets go of its lock, so an `okl warm
    start` or `okl warm serve` right after the stop found the lock held and started nothing (#602):
    stop now waits for the lock to be free."""
    slow = warm._serve
    def slow_to_exit(path, idle_exit_s):   # holds the lock half a second after its loop ends
        rc = slow(path, idle_exit_s)
        time.sleep(0.5)
        return rc
    monkeypatch.setattr(warm, "_serve", slow_to_exit)
    path, server = _serving(monkeypatch)
    assert warm.stop() is True
    free = warm._take_lock(path)
    assert free is not None, "stop returned while the stopped server still held the lock"
    free.close()
    server.join(timeout=5)


def test_a_stop_whose_server_keeps_its_lock_says_so(monkeypatch, capsys):
    """A server that answered the stop and still held its lock after SETTLE_S was said "stopped",
    exit 0, so a serve run next met its lock (review on #602): it is said, exit 2, and stays off."""
    from okl.cli import main
    slow = warm._serve
    let_go = threading.Event()
    def holds_on_until_told(path, idle_exit_s):   # keeps the lock after its loop ends until the test
        rc = slow(path, idle_exit_s)               # has its answer: no sleep races the settle time
        let_go.wait(timeout=10)
        return rc
    monkeypatch.setattr(warm, "_serve", holds_on_until_told)
    monkeypatch.setattr(warm, "SETTLE_S", 0.3)
    path, server = _serving(monkeypatch)
    capsys.readouterr()
    try:
        assert main(["warm", "stop"]) == 2
    finally:
        let_go.set()
    out, err = capsys.readouterr()
    assert out == "" and "NOT YET STOPPED" in err and "still holds its lock after 0.3 s" in err
    assert warm.stopped(), "a stop that is said not done yet still keeps the default from starting it"
    server.join(timeout=5)
    free = warm._take_lock(path)
    assert free is not None
    free.close()


def test_a_stop_whose_lock_cannot_be_read_says_so(monkeypatch, capsys):
    """stop now takes the lock to see the server let go, and the lock's own error (ENOLCK and the
    like) reached the CLI as a traceback and exit 1, this CLI's "findings" (review on #602)."""
    from okl.cli import main
    monkeypatch.setattr(warm, "_ask", lambda request, timeout: {"stopping": True})
    def no_locks(path):
        raise warm.WarmUnavailableError("the warm model's lock could not be taken (No locks available)")
    monkeypatch.setattr(warm, "_take_lock", no_locks)
    assert main(["warm", "stop"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "NOT YET STOPPED" in err and "could not be taken" in err
    assert warm.stopped(), "the stop was asked, so the default still leaves it off"


def test_a_server_that_cannot_take_the_lock_says_so(monkeypatch, capsys):
    """A start's probe holds the lock for an instant, and a server meeting it exited with no
    word, so the log a failed start points at was empty (review on #300)."""
    path = Path(tempfile.mkdtemp(prefix="okl", dir="/tmp")) / "w.sock"
    held = warm._take_lock(path)
    try:
        assert warm.serve(path, idle_exit_s=1) == 0
    finally:
        held.close()
    assert "another server holds the lock" in capsys.readouterr().err


def test_a_platform_without_unix_sockets_is_unavailable_not_an_error(monkeypatch):
    """Without AF_UNIX, _ask raised AttributeError past every caller (review on #300)."""
    monkeypatch.delattr(warm.socket, "AF_UNIX")
    assert warm.ping() is None
    with pytest.raises(warm.WarmUnavailableError, match="Unix sockets") as err:
        warm.embed(["a"], "query")
    assert err.value.reason == "unavailable"     # not "not_running": nothing to start


def test_only_a_held_lock_reads_as_another_server(monkeypatch, tmp_path):
    """Every OSError from flock read as another server, so ENOLCK made start() skip spawning and
    revive() report "loading" for ever (review on #300)."""
    import errno
    from types import SimpleNamespace

    def flock_raising(exc):
        def flock(*_a):
            raise exc
        return SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4)
    monkeypatch.setattr(warm, "fcntl", flock_raising(BlockingIOError(errno.EWOULDBLOCK, "held")))
    assert warm._take_lock(tmp_path / "w.sock") is None
    monkeypatch.setattr(warm, "fcntl", flock_raising(OSError(errno.ENOLCK, "No locks available")))
    with pytest.raises(warm.WarmUnavailableError, match="lock could not be taken"):
        warm._take_lock(tmp_path / "w.sock")


def test_the_model_revision_is_the_cached_snapshot(monkeypatch, tmp_path):
    """The real-prompt bench keys its document vectors on it, so new model files cannot meet
    vectors the old ones made (review on #300)."""
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    assert warm.model_revision() == ""
    (tmp_path / "models--onnx-community--embeddinggemma-300m-ONNX" / "onnx_snapshots" / "abc123").mkdir(parents=True)
    assert warm.model_revision() == "abc123"


def test_a_harness_prompt_does_not_count_as_asking_the_model():
    """core.check gates a harness-wrapped prompt before the model, but the latency receipt counted
    its model-free timing as the model's (review on #300)."""
    lat = _latency()
    assert lat.asks_model("rotate the webhook signing secrets")
    assert not lat.asks_model("<task-notification>rotate the webhook signing secrets</task-notification>")
    assert not lat.asks_model("ok")


def _with_a_lesson_since(s: Store) -> None:
    """Index the store, then record a lesson the index has not seen: by meaning it is about the
    invoice concept, and it shares no word with the prompts below."""
    warm.index(s)
    core.record(s, type="Rule", scope="org", id="charges", title="refund a double charge from the ledger")


DOUBLE = "a customer saw two invoice lines for one order"


def test_a_briefing_embeds_a_lesson_recorded_since_the_index_and_briefs_it(stub):
    """Nothing else kept the vectors current after `okl warm index`: on 2026-12-22 okl's own store
    held every lesson recorded since 2026-11-08 outside the index. The next briefing embeds a
    lesson recorded since, and the model finds it at once."""
    s = _store()
    try:
        _with_a_lesson_since(s)
        assert [n.id for n in warm.stale(s)[0]] == ["charges"]
        on = core.check(s, repo="r", task=DOUBLE, warm=True)
        assert "charges" in core.briefed_ids(on) and "warm_unindexed" not in on
        assert warm.stale(s)[0] == []
    finally:
        s.close()


def test_a_briefing_that_cannot_embed_a_lesson_says_so_and_does_not_wait_twice(stub, monkeypatch):
    """A model that runs and does not answer the lessons' request: the briefing counts the lesson it
    could not embed and tells the person (not only the JSON), and does not ask the model again for
    the prompt's own vector, which would double what a prompt waits (warm.PRIME_TIMEOUT_S). The count
    is in the JSON either way; the person is told the model was not used, the note that matters then."""
    from okl.cli.lessons import _person_notes
    asks = []

    def unanswered(texts, kind, *, timeout=warm.TIMEOUT_S):
        asks.append(kind)
        raise warm.WarmUnavailableError(f"the warm model did not answer within {timeout:.1f} s")
    monkeypatch.setattr(warm, "_PRIMED", {})   # this test's own, so what another test left cannot pass or fail it
    s = _store()
    try:
        _with_a_lesson_since(s)
        on = core.check(s, repo="r", task=DOUBLE, warm=True, model_wait=0.0)   # the model answers, and the time is gone
        assert on["warm"] is True and on["warm_unindexed"] == 1 and "charges" not in core.briefed_ids(on)
        assert any("1 lesson(s) recorded or changed since the warm model's index" in n for n in _person_notes(on))
        monkeypatch.setattr(warm, "embed", unanswered)
        for task in (DOUBLE, DOUBLE + ". " + " ".join(f"filler{i}" for i in range(45)) + " then close the handle"):
            asks.clear()
            on = core.check(s, repo="r", task=task, warm=True)
            assert asks == ["doc"] and on["warm_unindexed"] == 1 and "did not answer" in on["warm_unavailable"]
            notes = _person_notes(on)
            assert any("briefed without the warm model" in n for n in notes)
            assert not any("since the warm model's index" in n for n in notes)   # one note, the one that matters
            assert warm._PRIMED == {}   # what the briefing held is let go
    finally:
        s.close()


def test_a_shared_stores_lessons_outside_the_index_are_counted_and_not_embedded(stub, monkeypatch):
    """No briefing embeds a shared store's lessons, and only `okl doctor` said some were not in the index:
    the search passed for one of the whole store (#635)."""
    from okl.cli.lessons import _person_notes
    monkeypatch.setattr(Store, "local", property(lambda self: False))
    s = _store()
    try:
        _with_a_lesson_since(s)
        on = core.check(s, repo="r", task=DOUBLE, warm=True)
        assert on["warm"] is True and on["warm_unindexed"] == 1 and [n.id for n in warm.stale(s)[0]] == ["charges"]
        (note,) = [n for n in _person_notes(on) if "since the warm model's index" in n]
        assert "a local store's briefings each add what they can" in note   # and this one does not
        for setting in (None, False):   # a shared store has not opted in, or is turned off: nothing to say
            assert "warm_unindexed" not in core.check(s, repo="r", task=DOUBLE, warm=setting)
        warm.index(s)
        assert "warm_unindexed" not in core.check(s, repo="r", task=DOUBLE, warm=True)
    finally:
        s.close()


WARM_FOLDER = "models--onnx-community--embeddinggemma-300m-ONNX"


def _fastembed(monkeypatch, error):
    """A fastembed whose model does not load, raising `error`."""
    import types

    class Damaged:
        def __init__(self, model_name, cache_dir):
            raise error
    base = types.SimpleNamespace(model=warm.BASE_MODEL, dim=warm.DIM, description="d", license="l",
                                 sources=types.SimpleNamespace(hf="onnx-community/embeddinggemma-300m-ONNX"))
    top = types.ModuleType("fastembed"); top.TextEmbedding = Damaged
    described = types.ModuleType("fastembed.common.model_description")
    described.DenseModelDescription = lambda **kw: types.SimpleNamespace(**kw)
    text = types.ModuleType("fastembed.text")
    text.builtin_sentence_embedding = types.SimpleNamespace(supported_builtin_sentence_embedding_models=[base])
    for name, module in (("fastembed", top), ("fastembed.common", types.ModuleType("fastembed.common")),
                         ("fastembed.common.model_description", described), ("fastembed.text", text)):
        monkeypatch.setitem(sys.modules, name, module)


@pytest.mark.parametrize("error", [Exception("EOF while parsing a value"), ValueError("Unterminated string")])
def test_a_warm_model_that_does_not_load_ends_serve_with_what_to_do(tmp_path, monkeypatch, capsys, error):
    """A cut tokenizer ended `okl warm serve` with a traceback and exit 1, and any other cut file with the
    library's words alone, naming neither the model nor what to do (#635, reproduced on cut copies of the
    real files)."""
    from okl.cli import main
    _fastembed(monkeypatch, error)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path / "models"))
    # Loud if the stub is ever missed: a real server would start here and hold the socket.
    monkeypatch.setattr(warm.socket.socket, "bind", lambda *a: pytest.fail("a server started"), raising=False)
    assert main(["warm", "serve"]) == 2
    never = capsys.readouterr().err
    assert f"NOT SERVING — the warm model {warm.MODEL_ID} is not cached and could not be fetched ({type(error).__name__}" in never
    snap = tmp_path / "models" / WARM_FOLDER / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "tokenizer.json").write_text("{")
    assert main(["warm", "serve"]) == 2
    err = capsys.readouterr().err
    assert f"cannot be read ({type(error).__name__}: {error}); run `okl warm serve` once online" in err
    assert f"delete {tmp_path / 'models' / WARM_FOLDER} and run it once more" in err


def test_the_real_library_reading_a_damaged_warm_model_names_its_folder(tmp_path, monkeypatch):
    """fastembed's own errors and its own cache folder, not a guess at either, where it is installed."""
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    # What is missing here is not fetched. The library reads the setting once, when it is first imported: imported
    # here first, or it stays offline for the process, and its constant set too, or it is not offline at all.
    hub.hf_cache_dir()
    constants = sys.modules.get("huggingface_hub.constants")
    before = getattr(constants, "HF_HUB_OFFLINE", None)
    if constants is not None:
        monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    snap = tmp_path / WARM_FOLDER / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{")
    (tmp_path / WARM_FOLDER / "refs").mkdir()
    (tmp_path / WARM_FOLDER / "refs" / "main").write_text("abc")
    with pytest.raises(warm.WarmUnavailableError) as e:
        warm.load_model()
    if "needs its extra" in str(e.value):
        pytest.skip("the warm extra is not installed here")
    assert "cannot be read" in str(e.value) and str(tmp_path / WARM_FOLDER) in str(e.value)
    monkeypatch.undo()
    assert getattr(sys.modules.get("huggingface_hub.constants"), "HF_HUB_OFFLINE", None) == before


def test_a_held_or_primed_error_answers_a_repeated_piece_until_unprime(stub, monkeypatch):
    """A prompt that repeats a piece took the held error once, and asked the model again for the
    second: a second wait for an answer it had (review on #636). A vector is still taken once."""
    asks = []

    def unanswered(texts, kind, *, timeout=warm.TIMEOUT_S):
        asks.append(list(texts))
        raise warm.WarmUnavailableError("the warm model did not answer")
    monkeypatch.setattr(warm, "_PRIMED", {})
    s = _store()
    try:
        warm.index(s)
        monkeypatch.setattr(warm, "embed", unanswered)
        error = warm.WarmUnavailableError("the refresh found the model not answering")
        warm.hold(["close the file"], error)
        for _ in range(2):
            with pytest.raises(warm.WarmUnavailableError, match="refresh found"):
                warm.cosines(s, "close the file")
        warm.prime(["open the socket", "open the socket"])
        for _ in range(2):
            with pytest.raises(warm.WarmUnavailableError, match="did not answer"):
                warm.cosines(s, "open the socket")
        assert asks == [["open the socket"]]   # one ask, for the prime: neither repeat asked again
        warm.unprime(["close the file", "open the socket"])
        assert warm._PRIMED == {}
        monkeypatch.setattr(warm, "_PRIMED", {"a vector": [1.0] + [0.0] * (warm.DIM - 1)})
        warm.cosines(s, "a vector")
        assert "a vector" not in warm._PRIMED   # a vector is taken, so a later prompt asks afresh
    finally:
        s.close()


def test_a_model_that_is_not_running_is_not_held_so_the_briefing_says_so_and_starts_it(stub, monkeypatch):
    """Nothing answers the refresh: nothing to wait for, so the briefing asks as it always did, and its
    `not_running` is what makes the client start the server (client._revive_warm). Held, the refresh's
    answer would have stood in for it and the server would not have been started."""
    asks = []

    def stopped(texts, kind, *, timeout=warm.TIMEOUT_S):
        asks.append(kind)
        raise warm.WarmNotRunningError("the warm model is not running")
    s = _store()
    try:
        _with_a_lesson_since(s)
        monkeypatch.setattr(warm, "embed", stopped)
        on = core.check(s, repo="r", task=DOUBLE, warm=True)
        assert asks[0] == "doc" and "query" in asks and on["warm_reason"] == "not_running"
        assert on["warm_unindexed"] == 1
    finally:
        s.close()


def test_a_briefing_that_does_not_use_the_model_does_not_refresh_its_vectors(stub):
    """`--warm off` (or `"warm": false`) and the floor decision do not ask the model: a refresh
    would have asked it for every lesson recorded since."""
    s = _store()
    try:
        _with_a_lesson_since(s)
        for kw in ({"warm": False}, {"warm": True, "decision": "floor"}):
            on = core.check(s, repo="r", task=DOUBLE, **kw)
            assert "warm_unindexed" not in on and [n.id for n in warm.stale(s)[0]] == ["charges"]
    finally:
        s.close()


def test_a_store_another_process_holds_locked_is_briefed_with_the_vectors_it_has(stub, tmp_path, monkeypatch):
    """The refresh writes the store: a write error ended `okl check` with exit 2, which blocks the
    prompt, where the briefing before it only read. Now the refresh stops and the briefing goes on,
    and its write waits for the lock only as long as its deadline leaves: SQLite's own wait, 5 s a
    write, ran past it (review on #636)."""
    import sqlite3
    path = tmp_path / "okl.db"
    s = Store(f"sqlite:///{path}")
    other = sqlite3.connect(path)
    try:
        core.record(s, type="Rule", scope="org", id="tokens", title="store access tokens in memory")
        _with_a_lesson_since(s)
        other.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        on = core.check(s, repo="r", task=DOUBLE, warm=True, model_wait=0.6)
        assert time.monotonic() - started < 2.0, "the refresh's write waited past its deadline"
        assert on["warm"] is True and on["warm_unindexed"] == 1
        assert s._impl.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000   # the connection's own wait is back
        other.rollback()
        assert warm.refresh(s) == (0, None)
    finally:
        other.close()
        s.close()


def test_a_write_refused_part_way_through_a_request_counts_only_what_the_index_lacks(stub, monkeypatch):
    """A request's lessons are written one by one: when a locked store refuses one, those before it are
    in the index, and the count the briefing says was every lesson of the request (review on #636)."""
    import sqlite3
    s = Store("sqlite:///:memory:")
    try:
        for i in range(6):
            core.record(s, type="Rule", scope="org", id=f"l{i}", title=f"lesson number {i} about a ledger")
        todo = [n.id for n in warm.stale(s)[0]]
        refused = todo[3]   # the first request is one lesson; the next holds the rest, and its third write is refused
        real = s.put_embedding

        def put(node_id, *a):
            if node_id == refused:
                raise sqlite3.OperationalError("database is locked")
            real(node_id, *a)
        monkeypatch.setattr(s, "put_embedding", put)
        left, why = warm.refresh(s)
        assert why is None and left == len(warm.stale(s)[0]) == 3
    finally:
        s.close()


def test_a_request_twice_as_slow_as_the_one_before_still_ends_before_the_deadline(monkeypatch):
    """Each request holds what the rate so far says ends in half the time left: a server that slows
    down, each request twice as slow a text as the one before, still answers each before the time
    the refresh gave it, which a request sized to the whole time left would not."""
    from types import SimpleNamespace
    clock, rate = [0.0], [0.01]

    def slowing(texts, kind, *, timeout=warm.TIMEOUT_S):
        cost = rate[0] * len(texts)
        assert cost <= timeout + 1e-9, "a request the deadline would cut off was sent"
        clock[0] += cost
        rate[0] *= 2
        return [[1.0] * warm.DIM for _ in texts]
    monkeypatch.setattr(warm, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(warm, "embed", slowing)
    s = Store("sqlite:///:memory:")
    try:
        for i in range(200):
            core.record(s, type="Rule", scope="org", id=f"l{i}", title=f"lesson number {i} about a ledger")
        left, why = warm.refresh(s, deadline_s=5.0)
        assert why is None and clock[0] <= 5.0 and 0 < left < 200
    finally:
        s.close()


def test_a_refresh_sends_only_what_it_expects_to_end_before_its_deadline(monkeypatch):
    """A request the deadline cut off kept the server, one request at a time, busy with it, and the
    prompt's own vector waited behind it: one request of 32 of okl's lessons took 3.5 s on
    2026-12-22, and the second began with 1.5 s left. The first request is one lesson; each after
    it is sized by the rate so far to end in half the time left."""
    from types import SimpleNamespace
    clock, sent = [0.0], []

    def slow(texts, kind, *, timeout=warm.TIMEOUT_S):
        cost = 0.05 * len(texts)
        assert cost <= timeout, "a request the deadline would cut off was sent"
        clock[0] += cost
        sent.append(len(texts))
        return [[1.0] * warm.DIM for _ in texts]
    monkeypatch.setattr(warm, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(warm, "embed", slow)
    s = Store("sqlite:///:memory:")
    try:
        for i in range(400):
            core.record(s, type="Rule", scope="org", id=f"l{i}", title=f"lesson number {i} about a ledger")
        per = len(warm.phrasings(s.get_node("l0")))
        left, why = warm.refresh(s, deadline_s=5.0)
        assert why is None and clock[0] <= 5.0 and sent[0] == per    # the first request is one lesson
        assert 0 < left < 400 and sum(sent) == (400 - left) * per    # what did not fit is counted, not dropped
        assert max(sent) <= warm.INDEX_BATCH * per
    finally:
        s.close()


def test_a_briefing_does_not_write_a_shared_stores_vectors(stub, monkeypatch):
    """One reader embedding a shared store's lessons would start the model for everyone who reads it."""
    s = _store()
    try:
        _with_a_lesson_since(s)
        monkeypatch.setattr(Store, "local", property(lambda self: False))
        core.check(s, repo="r", task=DOUBLE, warm=True)
        assert [n.id for n in warm.stale(s)[0]] == ["charges"]
    finally:
        s.close()


def test_doctor_names_an_index_that_lacks_lessons(stub, monkeypatch):
    """Said, with how many and the command that adds them; silent once the index is whole."""
    from types import SimpleNamespace

    from okl.cli import health
    s = _store()
    try:
        _with_a_lesson_since(s)
        monkeypatch.setattr(health, "_no_store_yet", lambda client: False)
        client = SimpleNamespace(configured=True, mode="local", interests=[], _local_store=lambda: s,
                                 warm=True, decision="ranked", hybrid=None)
        monkeypatch.setattr(warm, "installed", lambda: False)   # asked for, with no model here to add them
        (line,) = health._index_lines(client)
        assert "lacks 1 of 3" in line and "each briefing" not in line and "`okl warm index`" in line
        monkeypatch.setattr(warm, "installed", lambda: True)
        (line,) = health._index_lines(client)
        assert "lacks 1 of 3 live lessons" in line and "`okl warm index`" in line and "each briefing adds" in line
        # A repo whose briefings do not ask the model refreshes nothing: the line names only the command.
        # Unset, the model is on for this store until `okl warm stop`.
        monkeypatch.setattr(warm, "stopped", lambda: False)
        (line,) = health._index_lines(SimpleNamespace(**{**vars(client), "warm": None}))
        assert "each briefing adds" in line
        for off, stopped in (({"warm": False}, False), ({"decision": "floor"}, False), ({"warm": None}, True)):
            monkeypatch.setattr(warm, "stopped", lambda stopped=stopped: stopped)
            (line,) = health._index_lines(SimpleNamespace(**{**vars(client), **off}))
            assert "lacks 1 of 3" in line and "each briefing" not in line and "`okl warm index`" in line, off
        # A shared database: no briefing writes its vectors, so the line names only the command.
        with monkeypatch.context() as shared:
            shared.setattr(Store, "local", property(lambda self: False))
            (line,) = health._index_lines(client)
            assert "lacks 1 of 3" in line and "each briefing" not in line and "`okl warm index`" in line
        assert health._index_lines(SimpleNamespace(**{**vars(client), "mode": "remote"})) == []
        warm.index(s)
        assert health._index_lines(client) == []
    finally:
        s.close()


def test_doctor_is_silent_for_an_index_never_built_and_says_when_the_store_cannot_be_read(monkeypatch):
    """No warm vectors: the store never opted in, nothing to say. A store or an index that cannot be
    read is said, with interests or without, and never ends doctor."""
    from types import SimpleNamespace

    from okl.cli import health
    s = _store()
    try:
        monkeypatch.setattr(health, "_no_store_yet", lambda client: False)
        client = SimpleNamespace(configured=True, mode="local", interests=[], _local_store=lambda: s,
                                 warm=None, decision="ranked", hybrid=None)
        assert health._index_lines(client) == []

        def unreadable():
            raise OSError("the store file is not readable")
        broken = SimpleNamespace(**{**vars(client), "_local_store": unreadable})
        (line,) = health._index_lines(broken)
        assert "could not be read (the store file is not readable)" in line
        # The interests lines read no index, so they do not say it for this one (CodeRabbit on #636).
        (line,) = health._index_lines(SimpleNamespace(**{**vars(broken), "interests": ["security"]}))
        assert "could not be read (the store file is not readable)" in line
        # An address okl does not support, or a driver that is not installed, ended doctor with exit 2.
        for error in (ValueError("unsupported OKL_DATABASE_URL scheme: 'mysql://h/db'"), MissingExtraError("okl[postgres]")):
            def refused(error=error):
                raise error
            (line,) = health._index_lines(SimpleNamespace(**{**vars(client), "_local_store": refused}))
            assert f"could not be read ({error})" in line
            hiding = SimpleNamespace(configured=True, mode="local", interests=["security"], repo="r", all_nodes=refused)
            (line,) = health._interest_lines(hiding)
            assert f"could not be read ({error})" in line

        def shut(client):   # Path.exists in a folder this user cannot search, before Python 3.14
            raise PermissionError("the folder is shut")
        monkeypatch.setattr(health, "_no_store_yet", shut)
        for lines in (health._index_lines(client), health._interest_lines(hiding)):
            assert len(lines) == 1 and "could not be read (the folder is shut)" in lines[0]
    finally:
        s.close()
