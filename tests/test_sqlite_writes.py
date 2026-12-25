"""Every write of the SQLite backend, refused by another process's lock, leaves its connection usable.

A refused write left its transaction open. The next read held it on the store as it then was, so once
another process wrote, this connection read the old rows and its every write failed: an okl-mcp whose
briefing log was refused once saw no later lesson and could record none until it was restarted. The
vector writes rolled back first, and the six others, the log among them, did not (review on #636).
"""
import inspect
import re
import sqlite3
import time

import pytest

from okl import core
from okl.store import Briefing, CheckRun, Edge, Node, Retirement, ReviewRun, Store, _SQLiteBackend

WRITES = {
    "upsert_node": lambda b: b.upsert_node(Node(id="n", type="Rule", title="rate limits", scope="org")),
    "upsert_edge": lambda b: b.upsert_edge(Edge("n", "RECURS_IN", "r")),
    "delete_edge": lambda b: b.delete_edge("n", "RECURS_IN", "r"),
    "log_briefing": lambda b: b.log_briefing(Briefing(at=1, repo="r", node_ids=("n",))),
    "put_embedding": lambda b: b.put_embedding("n", "m", "h", b"x"),
    "delete_embedding": lambda b: b.delete_embedding("n", "m"),
    "log_retirement": lambda b: b.log_retirement(Retirement(at=1, node_id="n", kind="wrong", reason="it was")),
    "log_check": lambda b: b.log_check(CheckRun(at=1, node_id="n", passed=True, command="true", outcome="exit 0")),
    "log_review": lambda b: b.log_review(REVIEW),
    "replace_reviews": lambda b: b.replace_reviews("s", "r", [REVIEW]),
}
REVIEW = ReviewRun(at=1, repo="r", session_id="s", asked=True, ran=True)


@pytest.fixture
def two(tmp_path):
    """A store, and another process's connection to it."""
    s = Store(f"sqlite:///{tmp_path / 'okl.db'}")
    other = sqlite3.connect(tmp_path / "okl.db", timeout=0.2)
    yield s, other
    other.close()
    s.close()


@pytest.mark.parametrize("write", WRITES)
def test_a_refused_write_leaves_the_connection_reading_and_writing_the_store_as_it_is(two, write):
    """It sees what another process writes next, and its own next write lands."""
    s, other = two
    other.execute("BEGIN IMMEDIATE")
    with s.write_wait(0.05), pytest.raises(sqlite3.OperationalError, match="locked"):
        WRITES[write](s._impl)
    other.rollback()
    assert s.edges(["SEEN"]) == []        # a read after the refusal, which holds nothing
    other.execute("INSERT INTO edge(src, rel, dst, created_at) VALUES('a', 'SEEN', 'b', 1)")
    other.commit()
    assert [e.src for e in s.edges(["SEEN"])] == ["a"]
    WRITES[write](s._impl)


def test_every_write_is_in_the_list_above_and_commits_in_one_place():
    """A write added with a commit of its own would leave its transaction open again."""
    methods = {name: inspect.getsource(f) for name, f in vars(_SQLiteBackend).items() if inspect.isfunction(f)}
    assert {name for name, source in methods.items() if "self._write()" in source} == set(WRITES)
    writes = re.compile(r"\.commit\(|\"(?:INSERT|DELETE|UPDATE|REPLACE)\b")
    assert {name for name, source in methods.items()
            if writes.search(source) and "self._write()" not in source} == {"init_schema", "_write"}


def test_the_briefing_log_waits_for_a_locked_store_only_briefly(two):
    """It waited SQLite's own 5 s, after the briefing was made, for a counter it then lost (#635)."""
    s, other = two
    core.record(s, type="Rule", title="a ledger rule about rounding", scope="org", id="old")
    briefed = core.check(s, repo="r", task="a ledger rule about rounding")
    other.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    assert core.record_briefing(s, "r", briefed) is False
    assert core.LOG_WRITE_WAIT_S / 2 < time.monotonic() - started < 2.0   # it waits, and gives up
    other.rollback()
    assert s._impl.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000   # the connection's own wait is back
    assert core.record_briefing(s, "r", briefed) is True


def test_a_refused_briefing_log_does_not_stop_a_process_that_stays_up_from_seeing_new_lessons(two):
    """As okl-mcp and the service meet it: record_briefing swallows the refusal, so nothing said so."""
    s, other = two
    core.record(s, type="Rule", title="a ledger rule about rounding", scope="org", id="old")
    briefed = core.check(s, repo="r", task="a ledger rule about rounding")
    other.execute("BEGIN IMMEDIATE")
    with s.write_wait(0.05):
        assert core.record_briefing(s, "r", briefed) is False
    other.rollback()
    assert s.get_node("old")
    second = Store(s.url)
    try:
        core.record(second, type="Rule", title="a ledger rule about cents", scope="org", id="new")
    finally:
        second.close()
    briefed = core.check(s, repo="r", task="a ledger rule about cents")
    assert "new" in core.briefed_ids(briefed)
    assert core.record_briefing(s, "r", briefed) is True
