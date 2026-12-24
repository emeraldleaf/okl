"""A shared service that stalls, drops the connection or answers garbage fails the check
closed, in time.

Incident (okl review R10, reproduced on 0.8.1): the client caught only urllib's HTTPError
and URLError. urllib wraps a failure to connect in URLError, but a service that accepts
the connection and then never answers raises a bare TimeoutError, and one that hangs up
raises ConnectionResetError or http.client.RemoteDisconnected. `okl check` died on those
with a traceback and exit 1. Worse, each try waited 10 s and the prompt hook tries three
times, about 31 s in all, while Claude Code cancels a UserPromptSubmit hook after 30 s and
then lets the prompt through: the agent started unbriefed, which is the fail-open the hook
exists to prevent.

The review of that fix found three more ways through. A reply that is not HTTP, or is cut
off mid-body, raises an http.client error that is not an OSError, so it still escaped as a
traceback. The timeout applies to each address a host resolves to, so a dual-stack host
whose addresses both drop the connection took 10 s a try and the hook ran 31.5 s anyway.
And these errors arrive only after the request was sent, so `okl record` reporting
"NOT RECORDED" for one could be wrong, and a retry then stored the lesson twice.
"""
import contextlib
import http.client
import json
import math
import os
import re
import socket
import socketserver
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Thread
from urllib.error import URLError

import pytest
from hook_output import blocked

from okl import drift
from okl.cli.install import HOOKS, OKL_WROTE_TIMEOUTS, PROMPT_HOOK_TIMEOUT

ROOT = Path(__file__).resolve().parents[1]
PROMPT_HOOK = ROOT / "src" / "okl" / "scaffold" / "hooks" / "userpromptsubmit-okl-check.sh"


@contextlib.contextmanager
def _service_that_stalls():
    """A listener that never accepts. The kernel completes the handshake and buffers the
    request anyway, so the client connects, sends, and waits for an answer that never comes."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"


def _replying(raw: bytes) -> type[BaseHTTPRequestHandler]:
    class _Replies(BaseHTTPRequestHandler):
        """Reads the whole request, writes `raw` (nothing at all is a hang-up), and closes."""

        def _reply(self):
            # Read the body too: closing with unread bytes sends a reset, which can reach
            # the client while it is still sending, where urllib wraps it in URLError and
            # the unwrapped failure these tests are about would never happen.
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.wfile.write(raw)
            self.close_connection = True

        def do_POST(self):
            self._reply()

        def do_GET(self):
            self._reply()

    return _Replies


@contextlib.contextmanager
def _service_that_replies(raw: bytes):
    # TCPServer, not HTTPServer: HTTPServer looks up the host's FQDN on bind, which can
    # stall for seconds on a machine with slow reverse DNS.
    server = socketserver.TCPServer(("127.0.0.1", 0), _replying(raw))
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


# What OKL_SERVICE_URL pointed at the wrong port can get back: an SSH banner, say.
NOT_HTTP = b"SSH-2.0-OpenSSH_9.6\r\n"
# A reply that promises 500 bytes and stops after five: a proxy or service dying mid-answer.
CUT_SHORT = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
             b"Content-Length: 500\r\n\r\n{\"res")

# A 200 from something that is not okl: a proxy's login page, or a web app on that port.
_PAGE = b"<html>\r\n<p>Sign in</p></html>"
NOT_JSON = (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
            b"Content-Length: " + str(len(_PAGE)).encode() + b"\r\n\r\n" + _PAGE)

DEAD_SERVICES = {"stalls": _service_that_stalls,
                 "hangs up": lambda: _service_that_replies(b""),
                 "is not HTTP": lambda: _service_that_replies(NOT_HTTP),
                 "cuts its reply short": lambda: _service_that_replies(CUT_SHORT),
                 "answers 200 with HTML": lambda: _service_that_replies(NOT_JSON)}
# Both verbs: _post carries the briefing, _get carries drift (/nodes) and the metrics.
CALLS = {"POST /check": lambda c: c.check("add a refund endpoint"),
         "GET /nodes": lambda c: c.all_nodes()}


def _okl_env(tmp_path, url):
    """The environment for one okl command against `url`: OKL_SERVICE_URL on this command
    only, a temporary HOME, and nothing else that could name a store."""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path),
           "PATH": "/usr/bin:/bin"}
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        env.pop(k, None)
    env["OKL_SERVICE_URL"] = url
    return env


def _run_okl(tmp_path, url, *argv):
    """Run okl as a separate process, as a hook does, so an exception that escapes shows up
    as the traceback and exit code the caller would read rather than as a pytest error. The
    timeout is shortened before main() runs, so a stalled service costs a fraction of a second."""
    run_okl = ("import sys, okl.client; okl.client._HTTP_TIMEOUT_S = 0.2\n"
               "from okl.cli import main; raise SystemExit(main(sys.argv[1:]))")
    return subprocess.run([sys.executable, "-c", run_okl, *argv], cwd=tmp_path,
                          env=_okl_env(tmp_path, url), text=True, capture_output=True, timeout=30)


@pytest.mark.parametrize("call", list(CALLS))
def test_a_service_that_accepts_and_never_answers_is_unreachable_within_the_timeout(
        tmp_path, monkeypatch, call):
    """The stalled read surfaced as a bare TimeoutError, after 10 s, per try."""
    from okl import client as client_mod
    from okl.client import Client, OKLUnreachableError

    # ARRANGE — a service that takes the connection and then says nothing, and a short
    # timeout so the test waits a fraction of a second rather than the real budget
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(client_mod, "_HTTP_TIMEOUT_S", 0.2)
    with _service_that_stalls() as url:
        c = Client(config={"repo": "r", "service_url": url})

        # ACT
        started = time.monotonic()
        with pytest.raises(OKLUnreachableError) as caught:
            CALLS[call](c)
        elapsed = time.monotonic() - started

    # ASSERT (1) — the failure is the one every caller already fails closed on, and its
    # message says where and why, so the person can tell a stall from a refusal
    assert url in str(caught.value), caught.value
    assert "no full reply came within 0.2 s" in str(caught.value), caught.value
    # (2) the original exception is kept as the cause, for whoever has to debug it
    assert isinstance(caught.value.__cause__, TimeoutError)
    # (3) the wait is bounded by _HTTP_TIMEOUT_S, the value the hook budget is computed
    # from, not by some other timeout hard-coded at a call site
    assert elapsed < 2.0, f"waited {elapsed:.1f}s against a 0.2 s timeout"


@pytest.mark.parametrize("call", list(CALLS))
def test_a_service_that_hangs_up_without_answering_is_unreachable(tmp_path, monkeypatch, call):
    """A dropped connection surfaced as a bare RemoteDisconnected or ConnectionResetError."""
    from okl.client import Client, OKLUnreachableError

    # ARRANGE — a service that reads the request and closes the connection
    monkeypatch.chdir(tmp_path)
    with DEAD_SERVICES["hangs up"]() as url:
        c = Client(config={"repo": "r", "service_url": url})

        # ACT
        with pytest.raises(OKLUnreachableError) as caught:
            CALLS[call](c)

    # ASSERT (1) — reported as unreachable, naming the service
    assert url in str(caught.value), caught.value
    # (2) and it really was the unwrapped socket error, the case that used to escape:
    # a URLError was already translated before this fix and proves nothing here
    cause = caught.value.__cause__
    assert isinstance(cause, OSError), repr(cause)
    assert not isinstance(cause, URLError), repr(cause)


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("reply", ["is not HTTP", "cuts its reply short"])
def test_a_service_whose_reply_is_not_http_or_is_cut_short_is_unreachable(
        tmp_path, monkeypatch, reply, call):
    """BadStatusLine and IncompleteRead are http.client errors, not OSErrors, so they escaped
    the first R10 fix as a traceback and exit 1, and the hook relayed the first 1,500 bytes
    of that traceback, which stopped before the line saying what went wrong."""
    from okl.client import Client, OKLUnreachableError

    # ARRANGE — a service that reads the request and answers with something unusable
    monkeypatch.chdir(tmp_path)
    with DEAD_SERVICES[reply]() as url:
        c = Client(config={"repo": "r", "service_url": url})

        # ACT
        with pytest.raises(OKLUnreachableError) as caught:
            CALLS[call](c)

    # ASSERT (1) — reported as an outage, naming the service and what came back
    message = str(caught.value)
    assert url in message, message
    assert "not HTTP or was cut short" in message, message
    # (2) it was the protocol error the OSError handler missed, kept as the cause
    assert isinstance(caught.value.__cause__, http.client.HTTPException), repr(caught.value.__cause__)
    # (3) one line, whatever the service sent: the CLI prints it under its refusal, and a
    # banner's own line breaks would split it
    assert "\n" not in message, repr(message)
    assert "\r" not in message, repr(message)


@pytest.mark.parametrize("call", list(CALLS))
def test_a_200_that_is_not_json_is_no_answer_not_a_refusal(tmp_path, monkeypatch, call):
    """json.loads raised a ValueError, which `okl check` reports as "OKL REFUSED THE CHECK"
    and the MCP tools as a refusal: nothing refused anything. And after a write, the service
    behind the page may well have stored it (okl review R10)."""
    from okl.client import Client, OKLNoAnswerError

    # ARRANGE — something that answers 200 with a web page
    monkeypatch.chdir(tmp_path)
    with DEAD_SERVICES["answers 200 with HTML"]() as url:
        c = Client(config={"repo": "r", "service_url": url})

        # ACT
        with pytest.raises(OKLNoAnswerError) as caught:
            CALLS[call](c)

    # ASSERT — an outage that may have acted, naming the service and what came back, on
    # one line, with the parse error kept as the cause
    message = str(caught.value)
    assert url in message and "not JSON" in message and "Sign in" in message, message
    assert "\n" not in message and "\r" not in message, repr(message)
    assert isinstance(caught.value.__cause__, ValueError), repr(caught.value.__cause__)


@pytest.mark.parametrize("dead", list(DEAD_SERVICES))
def test_okl_check_against_a_dead_service_exits_2_with_a_reason_not_a_traceback(tmp_path, dead):
    """What the prompt hook actually saw: a traceback and exit 1 from `okl check`."""
    # ARRANGE — an empty directory with a temporary HOME, so nothing but the dead service
    # could answer
    with DEAD_SERVICES[dead]() as url:

        # ACT
        r = _run_okl(tmp_path, url, "check", "--task", "add an endpoint", "--format", "hook")

    # ASSERT (1) — exit 2, okl's "could not run". It was 1, which okl's contract keeps for
    # a command that ran and found something, so the hook misreported it as an okl error.
    assert r.returncode == 2, (r.returncode, r.stderr)
    # (2) nothing on stdout, which the hook would hand the model as a briefing
    assert r.stdout == "", r.stdout
    # (3) a reason a person can act on, not a Python traceback: the refusal, then one
    # line naming the service and what went wrong
    assert "Traceback" not in r.stderr, r.stderr
    lines = r.stderr.strip().splitlines()
    assert len(lines) == 2, r.stderr
    assert "UNREACHABLE" in lines[0], r.stderr
    assert f"OKL service unreachable at {url}/check: " in lines[1], r.stderr


@pytest.mark.parametrize("dead", ["stalls", "answers 200 with HTML"])
@pytest.mark.parametrize("command", ["record", "verify"])
def test_a_write_the_service_took_and_never_answered_is_not_reported_as_lost(tmp_path, command, dead):
    """A stall or hang-up reaches the client only after urllib has sent the whole request,
    so the service may have stored the write. `okl record` said "NOT RECORDED", and recording
    the lesson again without --id stored it a second time under a new id."""
    # ARRANGE — a service that takes the request and never answers
    argv = {"record": ["record", "--type", "Rule", "--scope", "org", "--title", "a lesson"],
            "verify": ["verify", "n_0123456789ab", "--run", "true"]}[command]
    with DEAD_SERVICES[dead]() as url:

        # ACT
        r = _run_okl(tmp_path, url, *argv)

    # ASSERT (1) — still a failure, so a script or hook does not take it as done
    assert r.returncode == 2, (r.returncode, r.stderr)
    assert "Traceback" not in r.stderr, r.stderr
    # (2) it does not claim the write was lost, which is what sent people to repeat it
    assert "not recorded" not in r.stderr.lower(), r.stderr
    # (3) it says the write may have gone through, and how to repeat it safely
    assert "may have" in r.stderr, r.stderr
    if command == "record":
        assert "okl search" in r.stderr, r.stderr   # look before recording a second copy
    else:
        assert "again is safe" in r.stderr, r.stderr  # a second stamp of the same lesson


def test_the_prompt_hook_does_not_retry_a_try_that_failed_slowly(tmp_path):
    """The retry is for a local store rebuilt in about a second. Against a service that
    stalls, each try took the whole timeout once for every address the host resolves to,
    and the hook made three: a dual-stack host whose firewall drops the connection held it
    31.5 s, past Claude Code's 30 s limit, and the prompt went through unbriefed."""

    # ARRANGE — an okl that fails after three seconds, as one stalled on the service would,
    # and logs each call so the count is the number of tries. Three whole seconds always
    # reads as slow to the hook's SECONDS check, wherever in a second the try starts.
    (tmp_path / ".okl").mkdir(); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')
    stub, calls = tmp_path / "okl", tmp_path / "calls"
    calls.write_text("")
    stub.write_text(f"#!/bin/sh\necho call >> '{calls}'\nsleep 3\n"
                    "echo 'OKL UNREACHABLE: no full reply came within 5 s' >&2; exit 2\n")
    stub.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "OKL_BIN": str(stub), "CLAUDE_PROJECT_DIR": str(tmp_path)}

    # ACT
    r = subprocess.run(["bash", str(PROMPT_HOOK)], cwd=tmp_path, text=True, env=env,
                       input=json.dumps({"prompt": "x"}), capture_output=True, timeout=60)

    # ASSERT (1) — the prompt is blocked, with okl's reason relayed
    assert blocked(r), (r.returncode, r.stderr)
    assert "no full reply came within 5 s" in r.stderr, r.stderr
    # (2) after one try: a slow failure is an outage, and retrying it is what overran the
    # limit (a quick failure is still retried; test_scaffold covers that)
    assert len(calls.read_text().splitlines()) == 1, calls.read_text()


def test_the_prompt_hook_finishes_before_claude_code_cancels_it():
    """Three tries at 10 s each came to about 31 s, past Claude Code's 30 s limit on a
    UserPromptSubmit hook, so the hook was cancelled and the prompt went through unbriefed.

    The retry count, the pause, and the duration past which a try is not retried are read
    from the hook itself, so changing any of them, or the timeout, fails here instead of
    quietly reopening the fail-open. The model: quick failures are retried, then one slow
    try ends the loop. urllib's timeout is not a limit on the whole call: it applies to each
    connect and each read, and a connect is tried once per address the host resolves to,
    so the limit on a whole briefing (_CHECK_WAIT_S) leaves room for two stalled addresses (an A and
    an AAAA record behind a firewall that drops rather than refuses). That limit also ends what no
    per-socket timeout does: a DNS lookup that hangs, a service that sends a byte every few seconds.
    """
    from okl import core
    from okl.client import _CHECK_WAIT_S, _HTTP_TIMEOUT_S

    # ARRANGE — the retry loop as the hook ships it (the repo's own copies are held
    # byte-identical to this one by test_mirror_files_identical)
    hook = PROMPT_HOOK.read_text()
    loop = re.search(r"^\s*for attempt in ([0-9 ]+); do$", hook, re.MULTILINE)
    # A command that cannot start ends the loop and the hook moves on to the next layer
    # (#152), but only after a quick failure, and never to a command that already failed:
    # budget that quick failure for every layer but the last, which gets the full loop.
    fallthrough = re.search(r'\[\[ "\$run_s" -lt ([0-9]+) \]\]; do$', hook, re.MULTILINE)
    layers = {int(n) for n in re.findall(r"okl_layer=([0-9]+);", hook)}
    pause = re.search(r"&& sleep ([0-9.]+)$", hook, re.MULTILINE)
    quick = re.search(r"^\s*\[\[ \$\(\(SECONDS - started\)\) -ge ([0-9]+) \]\] && break$", hook, re.MULTILINE)
    assert loop, "the hook's retry loop changed shape; re-derive this budget from it"
    assert pause, "the hook's pause between tries changed shape; re-derive this budget"
    assert quick, "the hook no longer stops after a slow try; three of them overran Claude Code's limit"
    assert fallthrough, "the hook's fall-through to the next layer changed shape; re-derive this budget"
    assert layers == {1, 2, 3, 4}, f"the hook resolves okl in layers {sorted(layers)}; re-derive this budget"
    layers_passed_over, quick_fail_s = len(layers) - 1, int(fallthrough.group(1))
    attempts = len(loop.group(1).split())
    # SECONDS counts whole seconds, so a try the hook retried took less than this.
    quick_try_s = int(quick.group(1))
    stalled_addresses = 2
    # Starting okl and the hook's own python3 calls take about 0.1 s each; a second for
    # each leaves room for a slow or busy machine.
    start_allowance_s = 1.0
    hook_prelude_s = 1.0

    # ACT — the longest the hook can take: quick failures until the last try, which stalls or answers late
    assert stalled_addresses * _HTTP_TIMEOUT_S <= _CHECK_WAIT_S   # else the second address is never tried
    failed_s = hook_prelude_s + layers_passed_over * quick_fail_s + (attempts - 1) * (quick_try_s + float(pause.group(1)))
    slow_try_s = _CHECK_WAIT_S + start_allowance_s
    # A service that answers at the end of its time is followed by git, which gets what the failed tries
    # left of its own (OKL_HOOK_SPENT_S, whole seconds, so up to one less than was spent). Held apart, the
    # tries, the service and git each fitted, and together they took 40 s (#635).
    assert "OKL_HOOK_SPENT_S=$((SECONDS - hook_t0))" in hook, "the hook no longer says what it has spent"
    git_s = max(0.0, drift.GIT_TIMEOUT - math.floor(failed_s - 1))
    worst_case_s = failed_s + slow_try_s + git_s

    # ASSERT — the hook ends, and blocks, before Claude Code gives up on it
    assert worst_case_s < PROMPT_HOOK_TIMEOUT, (
        f"{attempts - 1} quick tries (< {quick_try_s} s each, then a {pause.group(1)} s pause) "
        f"+ one try whose service takes {_CHECK_WAIT_S} s + git's {git_s} s = "
        f"{worst_case_s} s, which Claude Code cuts off at {PROMPT_HOOK_TIMEOUT} s "
        f"and lets the prompt through unbriefed")
    # and the same tries before a local briefing whose every wait runs to its limit (its 2 s are the two starts)
    from okl.cli.health import _briefing_waits_s
    local_s = failed_s - hook_prelude_s + _briefing_waits_s(core.MODEL_WAIT_S) - drift.GIT_TIMEOUT + git_s
    assert local_s < PROMPT_HOOK_TIMEOUT, local_s


class _NoHistory:
    """A git history nobody reads, for a test of the time it is given."""

    def walk(self, keys):
        list(keys)


def test_git_gets_what_the_hooks_failed_tries_left_of_its_time(tmp_path, monkeypatch):
    """Two failed tries, a slow shared service and a slow git together took up to 40 s, past the 30 s after
    which Claude Code lets the prompt through unbriefed (#635). The hook says what it has spent, and git's
    share, which a briefing can go without and say so, is what gives way."""
    from okl.client import Client

    # ARRANGE — an okl that fails its first try after more than a second, and logs what it is told; and a
    # SECONDS left in the environment, which bash starts counting from
    (tmp_path / ".okl").mkdir(); (tmp_path / ".okl" / "config.json").write_text('{"repo": "t"}')
    stub, spent = tmp_path / "okl", tmp_path / "spent"
    spent.write_text("")
    stub.write_text(f"#!/bin/sh\necho \"$OKL_HOOK_SPENT_S\" >> '{spent}'\n"
                    f"[ $(wc -l < '{spent}') -gt 1 ] && {{ echo '{{}}'; exit 0; }}\nsleep 1.2; exit 2\n")
    stub.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "OKL_BIN": str(stub), "CLAUDE_PROJECT_DIR": str(tmp_path), "SECONDS": "500"}

    # ACT
    r = subprocess.run(["bash", str(PROMPT_HOOK)], cwd=tmp_path, text=True, env=env,
                       input=json.dumps({"prompt": "x"}), capture_output=True, timeout=60)

    # ASSERT (1) — the second try is told of the first one's time, and neither of anything before this hook
    first, second = (int(x) for x in spent.read_text().split())
    assert r.returncode == 0 and second - first >= 1 and second < 60, (first, second, r.stderr)

    # (2) and okl takes it from git's time; anything but whole seconds is no claim at all
    monkeypatch.chdir(tmp_path)
    given = []

    def history(repo_dir, deadline):
        given.append(deadline - time.monotonic())
        return _NoHistory()
    monkeypatch.setattr(drift, "_History", history)
    c = Client(config={"repo": "t", "database_url": "sqlite:///:memory:"})
    for value, left in (("4", drift.GIT_TIMEOUT - 4), ("99", 0), ("", drift.GIT_TIMEOUT), ("²", drift.GIT_TIMEOUT),
                        ("-5", drift.GIT_TIMEOUT)):
        monkeypatch.setenv("OKL_HOOK_SPENT_S", value)
        c.check("add a refund endpoint", log=False)
        assert given.pop() == pytest.approx(left, abs=0.5), value


def test_a_local_briefings_waits_together_fit_the_prompt_hooks_timeout():
    """A local store's waits that have a limit, each at its limit in one briefing: the warm model's refresh and the long
    prompt's pieces, the vector of a prompt in one piece, git dating the briefed lessons' files, and the two writes a locked store holds up.
    Each limit is set where it is used, so one raised alone could pass the hook's timeout and let the
    prompt through unbriefed (#635). At 5 s for the log it did."""
    from okl import client, core, drift, semantic, warm
    from okl.cli.health import _briefing_waits_s
    waits = (core.MODEL_WAIT_S, warm.TIMEOUT_S, drift.GIT_TIMEOUT, core.LOG_WRITE_WAIT_S, semantic.REFRESH_WRITE_WAIT_S)
    assert sum(waits) + 2.0 == _briefing_waits_s(core.MODEL_WAIT_S) < PROMPT_HOOK_TIMEOUT, waits
    # and over a shared service: its answer, then git
    assert 2.0 + client._CHECK_WAIT_S + drift.GIT_TIMEOUT < PROMPT_HOOK_TIMEOUT


def _dripping(head: bytes, body: bytes, every: float) -> type[BaseHTTPRequestHandler]:
    """A service that sends `head` at once and `body` a byte at a time."""
    class _Drips(_replying(head)):  # type: ignore[misc]
        def _reply(self):
            super()._reply()
            with contextlib.suppress(OSError):   # the client gave up
                for byte in body:
                    time.sleep(every)
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
    return _Drips


@contextlib.contextmanager
def _service_that_drips(head: bytes, body: bytes, every: float = 0.1):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _dripping(head, body, every))
    server.daemon_threads = True
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


_HEAD = b"HTTP/1.1 %s\r\nContent-Type: application/json\r\nContent-Length: 40\r\n\r\n"
_SLOW_BODY = b'{"repo": "t"}' + b" " * 27


@pytest.mark.parametrize(("head", "body"), [
    pytest.param(_HEAD % b"200 OK", _SLOW_BODY, id="its answer"),
    pytest.param(_HEAD % b"500 Internal Server Error", _SLOW_BODY, id="its error's text"),
    pytest.param(b"", _HEAD % b"200 OK", id="its headers"),
])
def test_a_service_that_sends_a_little_at_a_time_is_given_up_on(monkeypatch, tmp_path, head, body):
    """The timeout starts again at each read: a service sending a byte every 2 s was still waited for
    past the hook's 30, so the prompt hook was cancelled and the prompt went through unbriefed (#635)."""
    from okl import client
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(client, "_CHECK_WAIT_S", 0.4)
    with _service_that_drips(head, body) as url:
        started = time.monotonic()
        with pytest.raises(client.OKLUnreachableError, match="no full reply came within the 0.4 s a briefing waits"):
            client.Client({"repo": "t", "service_url": url}).check("add a refund endpoint")
        assert time.monotonic() - started < 3.5   # the whole reply takes 4 s


def test_a_request_given_up_on_ends(monkeypatch, tmp_path):
    """Its thread and socket stayed for as long as the service kept sending, one more for each briefing
    of a process that runs for hours (CodeRabbit on this change)."""
    import threading

    from okl import client
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(client, "_CHECK_WAIT_S", 0.3)
    before = set(threading.enumerate())
    with _service_that_drips(_HEAD % b"200 OK", b" " * 40) as url, pytest.raises(client.OKLUnreachableError):
        client.Client({"repo": "t", "service_url": url}).check("add a refund endpoint")
    left = [t for t in threading.enumerate() if t.name == "okl-request" and t not in before]
    for t in left:
        t.join(1.0)   # the reply itself takes 4 s
    assert not any(t.is_alive() for t in left)


def test_a_briefings_requests_share_one_wait_and_what_came_is_briefed(monkeypatch):
    """The check answers and the standing lessons' requests crawl: each had its own wait, so ten of
    them could outlast the hook together. What was answered is briefed, and the rest is said."""
    from okl import client
    clock, asked = [100.0], []
    monkeypatch.setattr(client, "time", type("Clock", (), {"monotonic": staticmethod(lambda: clock[0])}))

    def ask(self, path, payload=None):
        asked.append(path)
        if path != "/check":
            clock[0] += 0.6 * client._CHECK_WAIT_S
        return {"decision": self.decision} if path == "/check" else {"node": None}
    monkeypatch.setattr(client.Client, "_post_now", ask)
    monkeypatch.setattr(client.Client, "_get_now", ask)
    c = client.Client({"repo": "t", "service_url": "http://127.0.0.1:9", "standing": [f"n{i}" for i in range(10)]})
    out = c.check("add a refund endpoint")
    assert len(asked) == 3, asked   # the check, and the two that fit
    assert "no full reply came" in out["standing_unavailable"]


def test_only_a_briefing_has_the_limit(monkeypatch):
    """A drift reading of a large store over a slow line may take longer and still move."""
    from okl import client
    monkeypatch.setattr(client, "_CHECK_WAIT_S", 0.1)
    with _service_that_drips(_HEAD % b"200 OK", b'{"nodes": []}' + b" " * 27, every=0.01) as url:
        assert client.Client({"repo": "t", "service_url": url}).all_nodes() == []


def test_the_services_models_fit_the_wait_its_client_gives_an_answer():
    """Reranking a long prompt piece by piece took longer, and the client gave up. The guide states each."""
    from okl import client, core, service
    assert service.MODEL_WAIT_S + 1 < client._HTTP_TIMEOUT_S
    doc = " ".join((ROOT / "docs" / "COSTS-AND-KNOBS.md").read_text().split())
    assert re.findall(r"may still start work: (\d+) unless you set it", doc) == [f"{core.MODEL_WAIT_S:g}"]
    assert re.findall(r"allows (\d+) seconds without it, since its client waits (\d+) for an answer", doc) == [
        (f"{service.MODEL_WAIT_S:g}", f"{client._HTTP_TIMEOUT_S:g}")]
    log = " ".join((ROOT / "docs" / "COMMANDS.md").read_text().replace("#", " ").split())
    assert re.findall(r"for up to (\d+) s \(half of `model_wait`\)", log) == [f"{core.MODEL_WAIT_S / 2:g}"]


def test_every_registration_of_the_prompt_hook_carries_okls_timeout():
    """It ran under Claude Code's default, which okl's waits were budgeted against without saying so
    (#180, #635): init's table, both hooks.json copies and this repo's own settings now name it."""
    name = "userpromptsubmit-okl-check.sh"
    assert [t for _e, _m, c, t in HOOKS if c.endswith(name)] == [PROMPT_HOOK_TIMEOUT]
    for copy in ("hooks/hooks.json", "src/okl/scaffold/hooks/hooks.json", ".claude/settings.json"):
        hooks = [h for e in json.loads((ROOT / copy).read_text())["hooks"]["UserPromptSubmit"] for h in e["hooks"]
                 if h["command"].endswith(name)]
        assert [h.get("timeout") for h in hooks] == [PROMPT_HOOK_TIMEOUT], copy
    doc = " ".join((ROOT / "docs" / "WHAT-INIT-WRITES.md").read_text().split())
    assert re.findall(r"registered with a (\d+)-second timeout, which okl's own waits", doc) == [f"{PROMPT_HOOK_TIMEOUT}"]
    # Init upgrades only a value okl wrote for that hook, so today's must be among them for the next change.
    for _e, _m, command, timeout in HOOKS:
        assert timeout is None or timeout in OKL_WROTE_TIMEOUTS[Path(command).name], command


@pytest.mark.parametrize(("before", "after"), [(None, PROMPT_HOOK_TIMEOUT), (60, 60), (10, 10)])
def test_init_gives_a_registered_prompt_hook_the_timeout_and_keeps_a_chosen_one(tmp_path, before, after):
    """60 is what okl writes for the edit hook: on the prompt hook a person chose it, and it stays."""
    from okl.cli.install import _merge_hook_settings
    command = next(c for e, _m, c, _t in HOOKS if e == "UserPromptSubmit")
    hook = {"type": "command", "command": command, **({"timeout": before} if before else {})}
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [hook]}]}}))
    _merge_hook_settings(tmp_path)
    entries = json.loads(settings.read_text())["hooks"]["UserPromptSubmit"]
    assert [h.get("timeout") for e in entries for h in e["hooks"]] == [after]


def _mcp_text(result) -> str:
    """The text of one MCP tool reply, on either major version of the SDK."""
    if isinstance(result, tuple):
        result = result[0]
    content = getattr(result, "content", result)
    if isinstance(content, list | tuple):
        content = content[0]
    return getattr(content, "text", str(content))


@pytest.fixture
def mcp_record(tmp_path, monkeypatch):
    """okl_record over MCP, against whatever OKL_SERVICE_URL names, with a short timeout."""
    import asyncio
    pytest.importorskip("mcp")
    from okl import client as client_mod
    from okl.mcp_server import _build
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in ("OKL_DATABASE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(client_mod, "_HTTP_TIMEOUT_S", 0.2)

    def record(url: str, **extra: str) -> str:
        monkeypatch.setenv("OKL_SERVICE_URL", url)
        args = {"type": "Rule", "title": "a lesson", "scope": "org", **extra}
        return _mcp_text(asyncio.run(_build().call_tool("okl_record", args)))
    return record


@pytest.mark.parametrize("dead", ["stalls", "answers 200 with HTML"])
def test_mcp_record_says_maybe_when_the_service_may_have_stored_it(mcp_record, dead):
    """okl_record caught only ValueError, so a write that may have landed reached the agent
    as an opaque tool error; okl_update and okl_retire already said MAYBE (okl review R10)."""
    with DEAD_SERVICES[dead]() as url:
        text = mcp_record(url)

    assert text.startswith("MAYBE RECORDED"), text
    assert "okl_search" in text and "same id" in text, text


def test_mcp_record_says_not_recorded_when_the_service_could_not_be_reached(mcp_record):
    """A refused connection is before anything was sent: that write was not made."""
    with socket.create_server(("127.0.0.1", 0)) as s:
        url = f"http://127.0.0.1:{s.getsockname()[1]}"
    # the port is closed now: the connection is refused before anything is sent

    text = mcp_record(url)

    assert text.startswith("NOT RECORDED") and "unreachable" in text, text
