"""A renamed seed pack takes the records a store holds under its old name with it (#379).

A seed record's id is `seed:<pack>:<key>`. b28bf64 renamed ten bundled packs, keeping their keys,
so a store seeded before it held ids no refresh could find, and seeding a renamed pack stored
the same lessons a second time. core.PACK_RENAMES maps each old name, as its sha256, to the
current one; these tests register a made-up old name the same way, so they name no real one.
"""
import hashlib
import json

import pytest

from okl import core, review
from okl.cli import main
from okl.cli.lessons import _person_notes
from okl.client import Client
from okl.store import Node

OLD, NEW = "old-rag-pack", "rag-defects"
EVIDENCE = "`pytest -q tests/test_x.py` exit 0, matched 'passed' on commit {c} @ 2026-08-01T10:00Z"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A configured repo with a local store, and OLD registered as a past name of NEW."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "interests": ["python-rag"]}))
    monkeypatch.setitem(core.PACK_RENAMES, hashlib.sha256(OLD.encode()).hexdigest(), NEW)
    return tmp_path


def _pack_nodes() -> list[dict]:
    return json.loads((core.bundled_seed_dir() / f"{NEW}.json").read_text())["nodes"]


def _seed_under_old_name(c: Client, keys: list[str]) -> None:
    """The store as it was before the rename: these records under the old pack name."""
    for node in _pack_nodes():
        if node["key"] in keys:
            fields = {k: v for k, v in node.items() if k != "key"}
            fields.setdefault("repo", None)
            c.record(id=f"seed:{OLD}:{node['key']}", **fields)


def _keys(n: int = 2) -> list[str]:
    return [node["key"] for node in _pack_nodes()[:n]]


def test_a_refresh_moves_old_named_records_to_the_renamed_pack_with_their_proof(repo, capsys):
    """Refresh found no pack for the old ids: it now refreshes them from the renamed pack, each
    under the pack's id with its verification and first creation date, and the old id is
    superseded by it, so nothing is briefed twice and the old id keeps its history."""
    # ARRANGE — two records under the old name, one of them proven
    c = Client()
    k1, k2 = _keys()
    _seed_under_old_name(c, [k1, k2])
    proven = c.verify(f"seed:{OLD}:{k1}", EVIDENCE.format(c="a" * 40), commit="a" * 40)
    old1 = next(n for n in c.all_nodes() if n.id == f"seed:{OLD}:{k1}")

    # ACT
    assert main(["seed", "--refresh"]) == 0
    capsys.readouterr()

    # ASSERT (1) — the pack's ids now hold them, the first with its proof and creation date
    nodes = {n.id: n for n in c.all_nodes()}
    new1, new2 = nodes[f"seed:{NEW}:{k1}"], nodes[f"seed:{NEW}:{k2}"]
    assert (new1.verified_at, new1.verified_by, new1.verified_commit) == (
        proven["verified_at"], proven["verified_by"], proven["verified_commit"])
    assert new1.created_at == old1.created_at
    assert new1.status not in ("superseded", "obsolete") and new2.status not in ("superseded", "obsolete")
    # (2) — each old id is superseded by its new one, with the reason logged
    for k in (k1, k2):
        old = nodes[f"seed:{OLD}:{k}"]
        assert old.status == "superseded"
        retired = c._local_store().retirements(old.id)
        assert retired[-1].by == f"seed:{NEW}:{k}" and "renamed" in retired[-1].reason
    # (3) — only the held records came across: a refresh imports nothing new
    assert sum(1 for i in nodes if i.startswith(f"seed:{NEW}:")) == 2

    # ACT / ASSERT (4) — a second refresh changes nothing
    assert main(["seed", "--refresh"]) == 0
    again = {n.id: (n.status, n.verified_at) for n in c.all_nodes()}
    assert again == {i: (n.status, n.verified_at) for i, n in nodes.items()}
    # (5) — dedup reports no old id against its own copy: a real store's refresh moved 158
    # records, and each pair buried any real duplicate
    capsys.readouterr()
    main(["dedup"])
    assert f"seed:{OLD}:" not in capsys.readouterr().out


def test_seeding_the_renamed_pack_into_an_old_store_stores_nothing_twice(repo, capsys):
    """Seeding a renamed pack stored each lesson again under its new id beside the old one.
    Now the old one steps aside, and a second seed adds nothing at all."""
    c = Client()
    k1, k2 = _keys()
    _seed_under_old_name(c, [k1, k2])

    assert main(["seed", NEW]) == 0
    live = [n.id for n in c.all_nodes() if n.status != "superseded"]
    # Every live record is the pack's own, one per key: the old two stepped aside.
    assert not [i for i in live if i.startswith(f"seed:{OLD}:")]
    assert len(live) == len(_pack_nodes())
    count = len(c.all_nodes())

    assert main(["seed", NEW]) == 0
    assert len(c.all_nodes()) == count


def test_a_store_holding_both_names_keeps_the_new_ids_own_proof(repo, capsys):
    """Seeded under both names before this fix: the new id is the lesson now, so it keeps its
    own proof, and the old one is superseded rather than carried over it."""
    c = Client()
    (k1,) = _keys(1)
    _seed_under_old_name(c, [k1])
    c.verify(f"seed:{OLD}:{k1}", EVIDENCE.format(c="a" * 40), commit="a" * 40)
    assert main(["seed", NEW]) == 0
    # The old id was superseded on that run; re-create the duplicate a pre-fix seed left.
    store = c._local_store()
    dup = store.get_node(f"seed:{OLD}:{k1}")
    dup.status = None
    store.add_node(dup)
    new_proof = c.verify(f"seed:{NEW}:{k1}", EVIDENCE.format(c="b" * 40), commit="b" * 40)

    assert main(["seed", NEW]) == 0

    nodes = {n.id: n for n in c.all_nodes()}
    assert nodes[f"seed:{NEW}:{k1}"].verified_commit == new_proof["verified_commit"] == "b" * 40
    assert nodes[f"seed:{OLD}:{k1}"].status == "superseded"


def test_a_retracted_record_stays_retracted_under_its_new_id(repo, capsys):
    """A team's decision travels with the lesson: one retracted under its old name is retracted
    under the new one, and the old id steps aside, so the briefing says AVOID once."""
    c = Client()
    (k1,) = _keys(1)
    _seed_under_old_name(c, [k1])
    c.retire(f"seed:{OLD}:{k1}", "wrong for this repo")

    assert main(["seed", "--refresh"]) == 0

    nodes = {n.id: n for n in c.all_nodes()}
    assert nodes[f"seed:{NEW}:{k1}"].status == "retracted"
    assert nodes[f"seed:{OLD}:{k1}"].status == "superseded"


def test_a_service_carries_and_supersedes_too(remote):
    """`okl seed` against a service sends `supersedes` in the record request. The request model
    drops a field it does not declare, silently, so without it the service stored a second
    copy and left the old one briefed."""
    c = Client()
    c.record(id="seed:old-p:k", type="Rule", title="t", scope="org", repo=None)
    c.record(id="seed:new-p:k", type="Rule", title="t", scope="org", repo=None,
             keep_verification=True, supersedes="seed:old-p:k")
    assert remote.store.get_node("seed:old-p:k").status == "superseded"
    assert remote.store.get_node("seed:new-p:k").status not in ("superseded", "obsolete")


def test_the_rename_map_names_only_bundled_packs_and_no_current_name():
    """Every rename leads to a bundled pack, and no key is the hash of a current pack's name,
    which would send a live pack's records to another."""
    bundled = core.bundled_packs()
    assert len(core.PACK_RENAMES) == 10
    assert set(core.PACK_RENAMES.values()) <= bundled
    current = {hashlib.sha256(p.encode()).hexdigest() for p in bundled}
    assert not current & set(core.PACK_RENAMES)
    assert all(core.current_pack(p) == p for p in bundled)


def test_old_named_records_of_a_renamed_pack_are_not_asked_for_triggers(repo):
    """A bundled pack's lessons ship their triggers, so the store's own lessons without any are
    what the briefing asks about. Records under a renamed pack's old name are the pack's."""
    c = Client()
    (k1,) = _keys(1)
    _seed_under_old_name(c, [k1])
    store = c._local_store()
    node = store.get_node(f"seed:{OLD}:{k1}")
    node.triggers = None
    store.add_node(node)
    assert f"seed:{OLD}:{k1}" not in {n.id for n in core.lessons_without_triggers(c.all_nodes())}


def test_old_named_records_of_a_renamed_pack_are_not_the_stores_own_to_review(repo):
    """`okl review` judges the store's own lessons and leaves a bundled pack's out. A record under
    a renamed pack's old name is the pack's; a team's own pack is still the team's."""
    def node(id):
        return Node(id=id, type="Rule", title=id, scope="org")
    nodes = [node(f"seed:{OLD}:k"), node(f"seed:{NEW}:k"), node("seed:team-pack:k"), node("mine")]
    assert {n.id for n in review.unchecked(nodes)} == {"seed:team-pack:k", "mine"}


def test_a_store_seeded_under_an_old_name_is_told_to_refresh(repo):
    """The note keeps only names that are bundled now. Reported under the old name, a pack that
    predates its triggers was dropped from the note, in the store that most needs the refresh."""
    behind = core._packs_without_triggers([Node(id=f"seed:{OLD}:k", type="Rule", title="t", scope="org")])
    assert behind == [NEW]
    assert any("okl seed --refresh" in line for line in _person_notes({"packs_without_triggers": behind}))


def test_triggers_under_either_name_count_for_the_one_pack(repo):
    """A store holding both names mid-refresh is one pack: triggers on either side mean it is not behind."""
    nodes = [Node(id=f"seed:{OLD}:a", type="Rule", title="t", scope="org"),
             Node(id=f"seed:{NEW}:b", type="Rule", title="t", scope="org", triggers="retry")]
    assert core._packs_without_triggers(nodes) == []


def test_a_record_already_moved_is_neither_carried_nor_retired_again():
    """`supersedes` naming a lesson that already stepped aside does nothing to it: a re-run logs
    no second retirement, and a new id does not inherit its superseded status, which would keep
    the new lesson out of every briefing. okl seed never passes one; a service client may."""
    from okl.store import Store
    store = Store("sqlite:///:memory:")
    core.record(store, id="seed:old-p:k", type="Rule", title="t", scope="org")
    core.record(store, id="seed:new-p:k", type="Rule", title="t", scope="org",
                keep_verification=True, supersedes="seed:old-p:k")

    core.record(store, id="seed:new-p:k", type="Rule", title="t", scope="org",
                keep_verification=True, supersedes="seed:old-p:k")
    core.record(store, id="seed:other-p:k", type="Rule", title="t", scope="org",
                keep_verification=True, supersedes="seed:old-p:k")

    assert len(store.retirements("seed:old-p:k")) == 1
    assert store.get_node("seed:other-p:k").status not in ("superseded", "obsolete")


def test_supersedes_needs_the_new_id():
    """With no id the store would mint a random one, and the old record would be retired as
    replaced by a lesson no later run could find again."""
    from okl.store import Store
    store = Store("sqlite:///:memory:")
    core.record(store, id="seed:old:k", type="Rule", title="t", scope="org")
    with pytest.raises(ValueError, match="pass id"):
        core.record(store, type="Rule", title="t", scope="org", keep_verification=True,
                    supersedes="seed:old:k")
    assert store.get_node("seed:old:k").status not in ("superseded", "obsolete")
    assert len(store.all_nodes()) == 1


def test_a_lesson_cannot_supersede_itself():
    """`supersedes` equal to `id` would retire the lesson as replaced by itself, so no briefing
    showed it again. Refused before anything is written (CodeRabbit on #387)."""
    from okl.store import Store
    store = Store("sqlite:///:memory:")
    core.record(store, id="seed:p:k", type="Rule", title="t", scope="org")
    with pytest.raises(ValueError, match="cannot be its new id"):
        core.record(store, id="seed:p:k", type="Rule", title="t", scope="org",
                    keep_verification=True, supersedes="seed:p:k")
    assert store.get_node("seed:p:k").status not in ("superseded", "obsolete")
    assert store.retirements("seed:p:k") == []


def _renamed_with_links(moved: bool):
    """A store where `old`, a defect with this team's own links, became `new` through a pack rename;
    `moved` False leaves the links as an okl before this fix left them, on the old id alone."""
    from okl.store import Edge, Store
    store = Store("sqlite:///:memory:")
    for i, kind in (("old", "Defect"), ("gate", "Gate"), ("why", "Decision")):
        core.record(store, id=i, type=kind, title=f"the {i} lesson", scope="org")
    for src, rel, dst in (("gate", "CATCHES", "old"), ("old", "RECURS_IN", "svc"), ("old", "ENCODES", "why")):
        store.add_edge(Edge(src=src, rel=rel, dst=dst, created_at=1000))
    core.record(store, id="new", type="Defect", title="the old lesson", scope="org", keep_verification=True,
                supersedes="old")
    if not moved:
        for e in store.edges(["CATCHES", "RECURS_IN", "ENCODES"]):
            store.remove_edge(e.src, e.rel, e.dst)
            store.add_edge(Edge(src=e.src.replace("new", "old"), rel=e.rel, dst=e.dst.replace("new", "old")))
    return store


def test_a_rename_carries_the_links_a_team_made():
    """The pack writes its own links again under the new id; a team's gate stayed on the retired one."""
    store = _renamed_with_links(moved=True)
    got = {(e.src, e.rel, e.dst, e.created_at) for e in store.edges(["CATCHES", "RECURS_IN", "ENCODES"])}
    assert got == {("gate", "CATCHES", "new", 1000), ("new", "RECURS_IN", "svc", 1000), ("new", "ENCODES", "why", 1000)}
    assert [(e.src, e.dst) for e in store.edges(["SUPERSEDES"])] == [("new", "old")]


@pytest.mark.parametrize("moved", [True, False])
def test_a_renamed_defect_is_counted_once_with_its_gate(moved):
    """Counted under both ids, "1 of 1 defects have a gate" became "1 of 2"; also where an older okl
    did the rename and left the links on the old id."""
    report = core.recurrence_report(_renamed_with_links(moved))
    assert (report["defects_with_gate"], report["defects"]) == (1, 1)
    assert report["unarmed"] == []
    assert report["armed"] == [{"defect_class": "the old lesson", "defect_id": "new", "recurred_in": "svc",
                                "gates": ["the gate lesson"]}]


def test_a_defect_renamed_twice_is_still_counted_once():
    """Its first id leads to the last one through the one between."""
    store = _renamed_with_links(moved=False)
    core.record(store, id="newest", type="Defect", title="the old lesson", scope="org", keep_verification=True,
                supersedes="new")
    report = core.recurrence_report(store)
    assert (report["defects_with_gate"], report["defects"]) == (1, 1)
    assert [r["defect_id"] for r in report["armed"]] == ["newest"]


def test_a_link_removed_after_a_rename_is_gone():
    """Copied rather than moved, the one left on the old id went on counting (CodeRabbit on #653)."""
    store = _renamed_with_links(moved=True)
    core.unlink(store, "gate", "CATCHES", "new")
    report = core.recurrence_report(store)
    assert (report["defects_with_gate"], report["defects"]) == (0, 1)


def test_a_damaged_old_link_does_not_stop_a_rename_half_way():
    """A link with an empty end, which an older okl could store, is one no store takes now: moving it
    raised after the retirement was logged and before the lesson was retired (CodeRabbit on #653)."""
    from okl.store import Edge, Store
    store = Store("sqlite:///:memory:")
    core.record(store, id="old", type="Rule", title="t", scope="org")
    store._impl.upsert_edge(Edge(src="old", rel="RECURS_IN", dst=""))
    core.record(store, id="new", type="Rule", title="t", scope="org", keep_verification=True, supersedes="old")
    assert store.get_node("old").status == "superseded" and len(store.retirements("old")) == 1


def test_links_an_earlier_rename_left_behind_move_at_the_next_refresh(repo):
    """An okl from before links moved had already superseded the old id, so nothing looked at it again.
    A rule built on it is not marked before the refresh either: it is the same lesson, not a replaced one."""
    from okl.store import Edge, Store
    key = {"key": "k", "type": "Decision", "title": "Chunks hold 512 tokens", "scope": "org", "repo": "x"}
    pack = repo / f"{NEW}.json"
    pack.write_text(json.dumps({"nodes": [key], "edges": []}))
    old, new = f"seed:{OLD}:k", f"seed:{NEW}:k"
    c = Client()
    c.record(id=old, type="Decision", title=key["title"], scope="org")
    c.record(id="mine", type="Rule", title="Split on 512", scope="repo:r")
    assert main(["seed", str(pack)]) == 0
    store: Store = c._local_store()
    store.add_edge(Edge(src="mine", rel="ENCODES", dst=old))          # as that okl left it
    assert not core.built_on_retired(store, ["mine"], "repo:r")
    assert main(["seed", "--refresh", str(pack)]) == 0
    assert [(e.src, e.dst) for e in store.edges(["ENCODES"])] == [("mine", new)]
    assert not core.built_on_retired(store, ["mine"], "repo:r")
    assert len(store.retirements(old)) == 1
    c.retire(new, "measured: it is wrong")
    assert core.built_on_retired(store, ["mine"], "repo:r")["mine"][0]["id"] == new


def test_a_retirement_keeps_its_reason_through_a_rename():
    """Only the status went along, so a retirement decided here read as the pack's own: seeding put back
    a link removed because of it, and `okl show` had no reason to give."""
    from okl.store import Store
    store = Store("sqlite:///:memory:")
    core.record(store, id="old", type="Rule", title="t", scope="org")
    core.retire(store, "old", "measured: it is wrong")
    core.record(store, id="new", type="Rule", title="t", scope="org", keep_verification=True, supersedes="old")
    assert [(r.kind, r.reason, r.by) for r in store.retirements("new")] == [("wrong", "measured: it is wrong", None)]
    assert store.retirements("new")[0].at == store.retirements("old")[0].at
    core.record(store, id="new", type="Rule", title="t", scope="org", keep_verification=True, supersedes="old")
    assert len(store.retirements("new")) == 1


def test_the_link_to_a_replacement_is_kept_after_the_replacement_is_renamed():
    """The log names the replacement by the id it had, and the link by the one it has."""
    from okl.store import Store
    store = Store("sqlite:///:memory:")
    for i in ("gone", "old"):
        core.record(store, id=i, type="Rule", title="t", scope="org")
    core.retire(store, "gone", "replaced", by="old")
    core.record(store, id="new", type="Rule", title="t", scope="org", keep_verification=True, supersedes="old")
    with pytest.raises(ValueError, match="okl retire"):
        core.unlink(store, "new", "SUPERSEDES", "gone")


@pytest.mark.parametrize("removed", [True, False])
def test_the_first_seed_after_a_rename_keeps_what_was_decided_about_a_link(repo, removed):
    """The check for links removed here looked under the new ids, which nothing is held under yet
    (CodeRabbit on #653). A link that was not removed moves to them."""
    def write(name: str) -> str:
        pack = repo / f"{name}.json"
        pack.write_text(json.dumps({
            "nodes": [{"key": "a", "type": "Rule", "title": "Split on 512", "scope": "org", "repo": "x"},
                      {"key": "b", "type": "Decision", "title": "Chunks hold 512 tokens", "scope": "org", "repo": "x"}],
            "edges": [{"src": "a", "rel": "ENCODES", "dst": "b"}]}))
        return str(pack)
    c = Client()
    assert main(["seed", write(OLD)]) == 0
    c.retire(f"seed:{OLD}:b", "measured: it is wrong")
    if removed:
        c.unlink(f"seed:{OLD}:a", "ENCODES", f"seed:{OLD}:b")
    assert main(["seed", write(NEW)]) == 0
    links = [(e.src, e.dst) for e in c._local_store().edges(["ENCODES"])]
    assert links == ([] if removed else [(f"seed:{NEW}:a", f"seed:{NEW}:b")])
