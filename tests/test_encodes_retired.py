"""Retiring a lesson says which live lessons were built on it, and a briefing says so beside them (#230).

A rule or gate often ENCODES another lesson. When that one was retired, whatever encoded it was briefed
as if nothing had changed, and nothing told the person retiring it that something rested on it.
"""
import asyncio
import json
import re

import pytest

from okl import core
from okl.cli import main
from okl.client import Client
from okl.store import Store

TASK = "write the csv exporter for monthly invoices"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A folder set up for okl as repo `r`, as the current directory, holding a rule built on a decision."""
    for k in ("OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(tmp_path)
    c = Client()
    c.record(type="Decision", title="Amounts are stored as cents", scope="org", id="cents")
    c.record(type="Rule", title="The csv exporter divides invoices by 100", scope="repo:r", id="divide",
             fix="Divide by 100 in the exporter.")
    c.link("divide", "ENCODES", "cents")
    return tmp_path


def store() -> Store:
    """The repo's own store."""
    return Client()._local_store()


def briefing() -> str:
    """What an agent is shown before TASK."""
    return core.render_check_for_agent(Client().check(TASK))


def line(text: str, node_id: str = "divide") -> str:
    """The one briefing line that names `node_id` as its lesson."""
    found = [x for x in text.splitlines() if x.startswith("- ") and re.findall(r"\[([\w-]+)\]", x)[:1] == [node_id]]
    assert len(found) == 1, text
    return found[0]


# --- said when the lesson is retired -------------------------------------------------------------


def test_retire_names_the_live_lessons_built_on_it(repo, capsys):
    """Not a retired one, nor one joined by another kind of link."""
    Client().record(type="Gate", title="A retired gate", scope="repo:r", id="gone")
    Client().link("gone", "ENCODES", "cents")
    Client().retire("gone", "no longer used", obsolete=True)
    Client().record(type="Rule", title="A rule linked another way", scope="repo:r", id="other")
    Client().link("other", "CATCHES", "cents")
    assert main(["retire", "cents", "--reason", "amounts are decimals now"]) == 0
    out = capsys.readouterr().out
    assert "[divide] The csv exporter divides invoices by 100" in out
    assert "okl link divide ENCODES cents --remove" in out
    assert "[gone]" not in out and "[other]" not in out


def test_retire_says_nothing_more_when_nothing_is_built_on_it(repo, capsys):
    """No note without a lesson to name."""
    assert main(["retire", "divide", "--reason", "x"]) == 0
    assert "built on" not in capsys.readouterr().out


def test_mcp_retire_names_them_too(repo):
    """Agents retire through this tool."""
    pytest.importorskip("mcp")
    from okl.mcp_server import _build
    out = str(asyncio.run(_build().call_tool("okl_retire", {"id": "cents", "reason": "decimals now"})))
    assert "divide" in out and "built on" in out


def test_a_shared_service_answers_with_them(repo):
    """The service does the reading, so its answers carry the notice and /unlink removes a link."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from okl.service import create_app
    s = store()
    with TestClient(create_app(s)) as http:
        got = http.post("/retire", json={"id": "cents", "reason": "decimals now"}).json()
        assert [e["id"] for e in got["encoded_by"]] == ["divide"]
        rows = http.post("/check", json={"repo": "r", "task": TASK}).json()
        assert rows["rules"][0]["built_on_retired"][0]["id"] == "cents"
        assert http.post("/unlink", json={"src": "divide", "rel": "ENCODES", "dst": "cents"}).json() == {"ok": True}
        assert "built_on_retired" not in http.post("/check", json={"repo": "r", "task": TASK}).json()["rules"][0]


# --- said in the briefing ------------------------------------------------------------------------


@pytest.mark.parametrize("retire, said", [
    ({}, "was retired as wrong"),
    ({"obsolete": True}, "was retired as obsolete"),
    ({"by": "decimals"}, "was replaced by [decimals]"),
])
def test_a_briefed_lesson_built_on_a_retired_one_says_so(repo, retire, said):
    """Beside the lesson, with what became of the one it was built on."""
    Client().record(type="Decision", title="Amounts are stored as decimals", scope="org", id="decimals")
    assert "BUILT ON" not in briefing()
    Client().retire("cents", "changed", **retire)
    got = line(briefing())
    assert "BUILT ON A RETIRED LESSON" in got and "[cents]" in got and said in got
    # the prompt hook's compact form and the one-line form carry it as well
    result = Client().check(TASK)
    assert "[cents]" in line(core.render_actions_only(result))
    # and the one line a lesson is cut to when the hook's text has no room for it in full
    assert "BUILT ON RETIRED [cents]" in core._also_line(core._one_line_entry(result["rules"][0]))


def test_a_lesson_named_on_one_line_says_so(repo):
    """The second tier and the standing list name a lesson without showing it."""
    Client().retire("cents", "changed")
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "standing": ["divide"]}))
    assert "BUILT ON RETIRED [cents]" in line(core.render_check_for_agent(Client().check("unrelated kubernetes probe")))


def test_a_file_briefing_says_so(repo):
    """`okl check --path`, which finds lessons by the files they govern."""
    Client().update("divide", files="export.py")
    Client().retire("cents", "changed")
    out = core.check_paths(store(), "r", ["export.py"])
    assert "BUILT ON A RETIRED LESSON" in line(core.render_check_for_agent(out))


def test_a_long_prompt_searched_in_pieces_says_so(repo):
    """Merging the pieces rebuilds the routed actions, which must keep the mark."""
    Client().retire("cents", "changed")
    filler = " ".join(f"unrelated{i}word" for i in range(core.MAX_BRIEFING_TERMS + 20))
    result = Client().check(f"{TASK}. {filler}")
    assert result.get("pieces", 0) > 1
    assert "BUILT ON A RETIRED LESSON" in line(core.render_check_for_agent(result))


def test_show_says_so(repo, capsys):
    """`okl show` reads one lesson whole."""
    Client().retire("cents", "changed")
    assert main(["show", "divide"]) == 0
    assert "built on a retired lesson: [cents]" in capsys.readouterr().out


# --- and it clears -------------------------------------------------------------------------------


def test_undoing_the_retirement_clears_it(repo):
    """The mark is read from the retired lesson's status, not stored."""
    Client().retire("cents", "a mistake")
    assert "BUILT ON" in briefing()
    s = store()          # what an undone retirement leaves (no command does it yet: #228)
    cents = s.get_node("cents")
    cents.status = None
    s.add_node(cents)
    assert "BUILT ON" not in briefing()


def test_linking_to_the_replacement_clears_it(repo):
    """The lesson was moved to what replaced its base."""
    Client().record(type="Decision", title="Amounts are stored as decimals", scope="org", id="decimals")
    Client().retire("cents", "changed", by="decimals")
    assert "BUILT ON" in briefing()
    Client().link("divide", "ENCODES", "decimals")
    assert "BUILT ON" not in briefing()


def test_removing_the_link_clears_it(repo, capsys):
    """For a lesson that stands on its own."""
    Client().retire("cents", "changed")
    assert main(["link", "divide", "ENCODES", "cents", "--remove"]) == 0
    assert "BUILT ON" not in briefing()
    capsys.readouterr()
    assert main(["link", "divide", "ENCODES", "cents", "--remove"]) == 2     # no such link: said, not passed
    assert "no link" in capsys.readouterr().err


def test_a_retired_lesson_is_not_marked_itself(repo):
    """It is briefed as what to avoid; what it was built on no longer matters."""
    Client().retire("cents", "changed")
    Client().retire("divide", "changed too")
    assert "BUILT ON" not in briefing()


def test_another_repos_lesson_is_named_by_id_alone(repo):
    """Its title belongs to a repo this one may not read."""
    s = store()
    core.record(s, type="Decision", title="A private plan", scope="repo:elsewhere", id="private")
    core.link(s, "divide", "ENCODES", "private")
    core.retire(s, "private", "changed")
    got = line(briefing())
    assert "[private]" in got and "A private plan" not in got


def test_a_renamed_pack_is_not_a_retirement_to_tell_about(repo):
    """`okl seed` supersedes a renamed pack's old id by its new one: the same lesson, so a lesson built
    on the old id is linked to the new one and carries no mark."""
    core.record(store(), type="Decision", title="Amounts are stored as cents", scope="org", id="cents-2",
                supersedes="cents", keep_verification=True)
    assert store().get_node("cents").status == "superseded"
    assert "BUILT ON" not in briefing()
    Client().retire("cents-2", "decimals now")
    assert "[cents-2]" in line(briefing())


def test_a_replacement_built_on_what_it_replaces_is_not_marked(repo, capsys):
    """It took the old one's place: "built on a lesson replaced by this one" tells nobody anything."""
    assert main(["retire", "cents", "--reason", "the rule says it all", "--by", "divide"]) == 2     # narrower scope
    capsys.readouterr()
    Client().record(type="Decision", title="The csv exporter writes invoices as decimals", scope="org", id="decimals")
    Client().link("decimals", "ENCODES", "cents")
    assert main(["retire", "cents", "--reason", "changed", "--by", "decimals"]) == 0
    out = capsys.readouterr().out
    assert "[divide]" in out and "- [decimals]" not in out
    assert "BUILT ON" not in line(briefing(), "decimals") and "BUILT ON" in line(briefing())


def test_a_removal_whose_answer_was_lost_is_not_called_undone(repo, monkeypatch, capsys):
    """The service may have removed it (CodeRabbit on #230)."""
    from okl.client import OKLNoAnswerError

    def lost(*_a):
        raise OKLNoAnswerError("no answer")
    monkeypatch.setattr(Client, "unlink", lost)
    assert main(["link", "divide", "ENCODES", "cents", "--remove"]) == 2
    err = capsys.readouterr().err
    assert "MAYBE REMOVED" in err and "NOT REMOVED" not in err


def test_a_renamed_lesson_keeps_what_it_was_built_on(repo):
    """The rename carried the links into the old id and left those out of it on the retired record."""
    Client().record(type="Rule", title="A rule with no link", scope="repo:r", id="other")
    Client().retire("cents", "decimals now")
    core.record(store(), type="Rule", title="The csv exporter divides invoices by 100", scope="repo:r", id="divide-2",
                fix="Divide by 100 in the exporter.", supersedes="divide", keep_verification=True)
    assert "BUILT ON A RETIRED LESSON" in line(briefing(), "divide-2")
