"""The semantic arm beside the full-text search (#258): fusion, the floor's semantic pass, and
its fail-open fallback, tested with a stub model so the suite needs no ML stack."""
from __future__ import annotations

import hashlib
import math
import os
import re
import sys
from pathlib import Path

import pytest

from okl import core, hub, rerank, semantic
from okl.client import hybrid_setting
from okl.store import Store

# Words the stub treats as one concept, so a paraphrase lands near its lesson the way a real
# embedding would, while unrelated text does not.
_CONCEPTS = {"token": "C_TOKEN", "credential": "C_TOKEN", "jwt": "C_TOKEN",
             "storage": "C_STORE", "localstorage": "C_STORE", "saved": "C_STORE",
             "refresh": "C_RELOAD", "reload": "C_RELOAD",
             "logged": "C_SIGN", "signed": "C_SIGN", "out": "C_OUT", "off": "C_OUT"}
_STOP = {"the", "a", "an", "is", "on", "to", "in", "of", "every", "and", "or"}


class FakeModel:
    """Bag of concepts hashed into 64 dimensions, unit length, in model2vec's encode shape."""

    def encode(self, texts: list[str], normalize: bool = True) -> list[list[float]]:
        """Unit vectors for `texts`; `normalize` is accepted for the real model's signature."""
        out = []
        for text in texts:
            v = [0.0] * 64
            for w in re.findall(r"[a-z0-9]+", text.lower()):
                if w in _STOP:
                    continue
                w = _CONCEPTS.get(w, w)
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0  # noqa: S324 - a hash, not a secret
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


@pytest.fixture
def store():
    """A fresh in-memory store, closed after the test."""
    s = Store("sqlite:///:memory:")
    yield s
    s.close()


@pytest.fixture
def fake_model(monkeypatch):
    """The stub model in place of the real one, so no extra or download is needed."""
    monkeypatch.setattr(semantic, "load_model", lambda *a, **k: FakeModel())


def _seed(store):
    a = core.record(store, type="Rule", title="token storage", scope="org",
                    symptom="an access token written to web storage", fix="keep it in memory",
                    aliases="logged out on refresh")
    b = core.record(store, type="Rule", title="pagination", scope="org",
                    symptom="an offset-based query over a large table", fix="use a cursor")
    return a, b


def test_build_index_embeds_each_record_once_and_only_changed_text_again(store, fake_model):
    """`okl embed` writes one vector per record and skips records whose text is unchanged."""
    a, _ = _seed(store)
    first = semantic.build_index(store)
    assert (first["embedded"], first["unchanged"], first["removed"], first["dim"]) == (2, 0, 0, 64)
    again = semantic.build_index(store)
    assert (again["embedded"], again["unchanged"]) == (0, 2)
    core.update(store, a, fix="keep it in memory, never in web storage")
    assert semantic.build_index(store)["embedded"] == 1


def test_semantic_search_ranks_by_cosine_and_round_trips_the_vectors(store, fake_model):
    """Nearest first by cosine over the stored vectors, which read back as they were written."""
    a, b = _seed(store)
    semantic.build_index(store)
    ranked = semantic.search(store, "where should the JWT be saved", limit=5)
    assert [i for i, _ in ranked] == [a, b] and ranked[0][1] > 0.4 > ranked[1][1]
    assert semantic.unpack(semantic.pack([0.5, -1.0, 0.25])) == [0.5, -1.0, 0.25]


def test_a_paraphrase_with_no_shared_word_is_briefed_through_the_semantic_arm(store, fake_model):
    """The case the whole arm exists for: the task and the lesson share meaning but no words.
    Full-text finds nothing; the semantic arm scores the lesson above the subject line, so the
    floor keeps it, with no matched words and its score on the record."""
    a, _ = _seed(store)
    semantic.build_index(store)
    task = "the signed-in credential is lost on every reload"
    assert core.check(store, decision="floor", repo="r", task=task)["rules"] == []            # full-text only
    for method in ("rrf", "linear"):
        res = core.check(store, decision="floor", repo="r", task=task, hybrid=method)
        assert [r["id"] for r in res["rules"]] == [a], method
        assert res["rules"][0]["matched_terms"] == [] and res["rules"][0]["semantic_score"] >= semantic.SUBJECT_SIMILARITY
        assert res["hybrid"] == method and "hybrid_unavailable" not in res


def test_a_record_only_the_semantic_arm_found_is_on_the_subject_only_by_meaning(store, fake_model):
    """REPORT §4q, first pass: the fused window is wider than the full-text one, so the
    one-word title-or-symptom rule admitted records full-text would never have reached. A
    semantic-only candidate below the line stays out even when it shares a title word."""
    a, _ = _seed(store)
    # "pagination" is in the record's title, so by the word rules alone one shared word would
    # make it the subject; the stub gives it a low cosine for this task.
    task = "paginate the admin screen without a credential leak on reload"
    semantic.build_index(store)
    res = core.check(store, decision="floor", repo="r", task=task, hybrid="linear")
    titles = [r["title"] for r in res["rules"]]
    assert "pagination" not in titles, titles
    assert res["weak_matches"] >= 1


def test_hybrid_falls_back_to_full_text_and_says_why_when_the_model_is_missing(store, monkeypatch):
    """A briefing never fails on the optional arm: no extra or no cached model means the
    full-text briefing, with the reason in the result for the person to act on."""
    a, _ = _seed(store)
    res = core.check(store, decision="floor", repo="r", task="an access token written to web storage", hybrid="rrf")
    assert [r["id"] for r in res["rules"]] == [a]
    assert res["hybrid"] is None and "okl embed" in res["hybrid_unavailable"]   # no vectors yet

    def missing(*a, **k):
        raise semantic.SemanticUnavailableError("the hybrid extra is not installed")
    monkeypatch.setattr(semantic, "load_model", missing)
    store.put_embedding(a, semantic.MODEL_ID, "h", semantic.pack([1.0]))
    res = core.check(store, decision="floor", repo="r", task="an access token written to web storage", hybrid="rrf")
    assert [r["id"] for r in res["rules"]] == [a] and "extra" in res["hybrid_unavailable"]


def test_a_task_with_no_subject_words_does_not_report_the_arm_as_on(store, fake_model):
    """"ok go" has no subject words, so neither arm runs; the result says the arm did not
    run rather than reporting hybrid as on (review on #267)."""
    _seed(store)
    semantic.build_index(store)
    res = core.check(store, decision="floor", repo="r", task="ok go", hybrid="linear")
    assert res["hybrid"] is None and "subject words" in res["hybrid_unavailable"]
    assert res["match_count"] == 0


def test_fusion_orders_candidates_by_rank_fusion_or_convex_combination(store):
    """RRF sums reciprocal ranks; linear mixes a rank-normalised full-text score with the
    min-max-normalised cosine. A record only one arm found still takes its place."""
    a, b = _seed(store)
    c = core.record(store, type="Rule", title="third", scope="org", symptom="unrelated")
    fts = [store.get_node(a), store.get_node(b)]
    nearest = [(b, 0.9), (c, 0.8)]
    assert [n.id for n in core._fuse(store, fts, nearest, "rrf")] == [b, a, c]
    assert [n.id for n in core._fuse(store, fts, nearest, "linear")] == [b, a, c]
    with pytest.raises(ValueError, match="rrf"):
        core._fuse(store, fts, nearest, "cosine")
    # Tied cosines: the raw score stands in for the zero-range min-max, so a record only the
    # semantic arm found still carries weight instead of falling to the end (review on #267).
    tied = core._fuse(store, fts, [(b, 0.6), (c, 0.6)], "linear")
    assert [n.id for n in tied] == [b, a, c]   # c weighs 0.3, not 0; a's full-text rank still beats it


def test_hybrid_setting_reads_the_environment_over_the_config():
    """OKL_HYBRID wins over the config key; off and empty disable; 1 and rrf mean rank fusion."""
    assert hybrid_setting(None, None) is None and hybrid_setting(None, "rrf") == "rrf"
    assert hybrid_setting("off", "rrf") is None and hybrid_setting("1", None) == "linear"
    assert hybrid_setting(None, "linear") == "linear" and hybrid_setting("", "linear") is None
    with pytest.raises(ValueError, match="hybrid"):
        hybrid_setting("cosine", None)


def test_embed_command_exits_2_with_the_remedy_when_the_arm_cannot_run(tmp_path, monkeypatch, capsys):
    """`okl embed` without the extra (or the model) names what to install, and writes nothing."""
    from okl.cli import main
    monkeypatch.setenv("OKL_DATABASE_URL", f"sqlite:///{tmp_path / 'store.db'}")
    monkeypatch.chdir(tmp_path)

    def missing(*a, **k):
        raise semantic.SemanticUnavailableError("the hybrid extra is not installed: pip install 'observed-knowledge-ledger[hybrid]'")
    monkeypatch.setattr(semantic, "load_model", missing)
    # embed goes on to the reranker, its one online step; unmocked, a machine with the rerank
    # extra fetched it for real here, and that online import is what sent later check-time
    # loads to the network (test_rerank: the offline switch reaches huggingface_hub's constant).
    def no_reranker(*a, **k):
        raise rerank.RerankUnavailableError("the rerank extra is not installed")
    monkeypatch.setattr(rerank, "load_model", no_reranker)
    assert main(["embed"]) == 2
    assert "NOT EMBEDDED" in capsys.readouterr().err


TASK = "the API answers 429 too often"


def _with_a_record_since(store, n=1):
    """Index the store, then record what the index has not seen; the ids."""
    _seed(store)
    semantic.build_index(store)
    return [core.record(store, type="Rule", title=f"rate limits {i}", scope="org", symptom="the API answers 429",
                        fix="back off and retry") for i in range(n)]


def test_a_hybrid_briefing_embeds_a_record_recorded_since_okl_embed(store, fake_model):
    """Nothing else kept the vectors current after `okl embed`: a local store's briefing embeds what
    was recorded since, and its search finds it."""
    (c,) = _with_a_record_since(store)
    assert [n.id for n in semantic.stale(store)[0]] == [c]
    out = core.check(store, repo="r", task=TASK, hybrid="linear")
    assert "hybrid_unindexed" not in out and semantic.stale(store)[0] == []
    assert semantic.search(store, TASK, limit=5)[0][0] == c


def test_a_long_prompt_looks_for_stale_records_once(store, fake_model, monkeypatch):
    """Each piece's search read every record's text again to find them (#635)."""
    _with_a_record_since(store)
    looks, real = [], semantic.stale
    monkeypatch.setattr(semantic, "stale", lambda *a: looks.append(1) or real(*a))
    out = core.check(store, repo="r", task=TASK + " " + " ".join(f"filler{i}" for i in range(120)), hybrid="linear")
    assert out["pieces"] > 2 and looks == [1]


def test_a_backlog_is_embedded_until_the_time_is_up_and_the_rest_is_said(store, fake_model, monkeypatch):
    """It was embedded whole while the prompt waited, however large (#635)."""
    from okl.cli.lessons import _person_notes
    _with_a_record_since(store, 5)
    looks = iter([0.0, 1.0, 2.0])
    clock = [0.0]
    encode = semantic.encode

    def slow(model, texts):
        clock[0] = next(looks) + 1
        return encode(model, texts)
    from types import SimpleNamespace
    with monkeypatch.context() as mp:
        mp.setattr(semantic, "REFRESH_BATCH", 2)
        mp.setattr(semantic, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        mp.setattr(semantic, "encode", slow)
        assert semantic.refresh(store, until=2.0) == 1 and len(semantic.stale(store)[0]) == 1   # two requests of two
    out = core.check(store, repo="r", task=TASK, hybrid="linear", model_wait=0.0)
    assert out["hybrid"] == "linear" and out["hybrid_unindexed"] == 1
    assert any("1 record(s) recorded or changed since `okl embed`" in n for n in _person_notes(out))


@pytest.mark.parametrize("kind", ["a shared database", "a copy okl push keeps"])
def test_a_briefing_writes_no_vectors_into_a_store_that_is_not_its_own(store, fake_model, monkeypatch, kind):
    """One reader embedding a shared store's records would write them for everyone who reads it, and a
    copy is a mirror: a `/check` on a SQLite one wrote it (#635)."""
    (c,) = _with_a_record_since(store)
    if kind == "a shared database":
        monkeypatch.setattr(Store, "local", property(lambda self: False))
    else:
        store.is_copy = True
    out = core.check(store, repo="r", task=TASK, hybrid="linear")
    assert [n.id for n in semantic.stale(store)[0]] == [c]
    assert out["hybrid_unindexed"] == 1   # or a search that cannot find it passes for one of the whole store


@pytest.mark.parametrize("copy", [True, False])
def test_only_a_service_that_is_not_a_copy_embeds_as_it_answers(store, fake_model, copy):
    """The same through the route a client calls."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from okl.service import create_app
    (c,) = _with_a_record_since(store)
    r = TestClient(create_app(store, copy=copy)).post("/check", json={"repo": "r", "task": TASK, "hybrid": "linear"})
    assert r.status_code == 200 and r.json()["hybrid"] == "linear"
    assert [n.id for n in semantic.stale(store)[0]] == ([c] if copy else [])


def test_a_hybrid_briefing_on_a_store_another_process_holds_locked_uses_the_vectors_it_has(fake_model, tmp_path):
    """The refresh writes the store: a write error ended the briefing with exit 2, which blocks the
    prompt. Now it searches the vectors the store has, after a wait of its own rather than SQLite's
    5 s a write, waited once however many pieces the prompt has, and leaves no transaction open that
    would hold its next searches to the store as it is now (review on #636)."""
    import sqlite3
    import time
    path = tmp_path / "okl.db"
    s = Store(f"sqlite:///{path}")
    other = sqlite3.connect(path)
    try:
        _with_a_record_since(s)
        other.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        out = core.check(s, repo="r", task=TASK + " " + " ".join(f"filler{i}" for i in range(120)), hybrid="linear")
        assert time.monotonic() - started < 2.0, "the briefing waited more than once, or SQLite's 5 s, for the lock"
        assert out["hybrid"] == "linear" and out["hybrid_unindexed"] == 1 and not s._impl.conn.in_transaction
        assert s._impl.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000   # the connection's own wait is back
        other.rollback()
        assert semantic.refresh(s) == 0 and semantic.stale(s)[0] == []
    finally:
        other.close()
        s.close()


def test_a_refreshs_writes_share_one_wait(fake_model, monkeypatch):
    """The wait was a write's, not the refresh's: a store held on and off by another process could
    cost it once for every record (the lesson review on #636)."""
    import contextlib
    from types import SimpleNamespace
    s = Store("sqlite:///:memory:")
    clock, waits = [1000.0], []
    monkeypatch.setattr(semantic, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    try:
        _with_a_record_since(s, 3)
        put = s.put_embedding

        def slow(*a):
            clock[0] += 0.3
            put(*a)
        monkeypatch.setattr(s, "put_embedding", slow)
        monkeypatch.setattr(s, "write_wait", lambda seconds: waits.append(seconds) or contextlib.nullcontext())
        assert semantic.refresh(s) == 0
        assert waits == pytest.approx([0.5, 0.2, 0.0]) and semantic.stale(s)[0] == []
    finally:
        s.close()


def test_doctor_says_a_briefing_adds_to_the_hybrid_index_only_where_one_searches_it(fake_model, monkeypatch):
    """Said to a repo with no hybrid search, whose briefings add nothing, until review on #636; and
    the gate had no test (the lesson review there)."""
    from types import SimpleNamespace

    from okl.cli import health
    s = Store("sqlite:///:memory:")
    try:
        _seed(s)
        semantic.build_index(s)
        core.record(s, type="Rule", title="rate limits", scope="org", symptom="the API answers 429")
        monkeypatch.setattr(health, "_no_store_yet", lambda client: False)
        for hybrid, adds in (("linear", True), (None, False)):
            (line,) = health._index_lines(SimpleNamespace(
                configured=True, mode="local", interests=[], _local_store=lambda: s, warm=None,
                decision="floor", hybrid=hybrid))
            assert "the hybrid search's index lacks 1 of" in line and "`okl embed` adds them all now" in line
            assert ("each briefing adds what it can" in line) is adds, hybrid

        def missing(*a, **k):
            raise semantic.SemanticUnavailableError("the model is not cached locally")
        monkeypatch.setattr(semantic, "load_model", missing)   # a search falls back to the words, and adds nothing
        (line,) = health._index_lines(SimpleNamespace(
            configured=True, mode="local", interests=[], _local_store=lambda: s, warm=None,
            decision="floor", hybrid="linear"))
        assert "each briefing" not in line and "`okl embed` adds them all now" in line
    finally:
        s.close()


FOLDER = "models--minishlab--potion-retrieval-32M"


def _cached(root, monkeypatch):
    """A Hugging Face cache under `root`, laid out as the hub lays it out, whose files are not a model."""
    snap = root / FOLDER / "snapshots" / "abc"
    snap.mkdir(parents=True)
    for name, text in (("config.json", "{}"), ("tokenizer.json", "{}"), ("model.safetensors", "")):
        (snap / name).write_text(text)
    (root / FOLDER / "refs").mkdir()
    (root / FOLDER / "refs" / "main").write_text("abc")
    monkeypatch.setattr(hub, "hf_cache_dir", lambda: root)
    return snap


@pytest.mark.parametrize("error", [ValueError("Unterminated string"), Exception("EOF while parsing\n an object")])
def test_a_damaged_model_names_the_folder_to_delete_and_one_never_fetched_does_not(tmp_path, monkeypatch, error):
    """A cut config.json raises the ValueError a model never fetched does, and was reported as "not cached":
    its advice, `okl embed`, keeps the damaged file. The other files' damage was reported with no folder to
    delete (#635, reproduced on cut copies of the real files)."""
    def cut(model_id):
        raise error
    monkeypatch.setattr(semantic, "_LOADED", {})
    monkeypatch.setattr(semantic, "_pretrained", cut)
    monkeypatch.setattr(hub, "hf_cache_dir", lambda: tmp_path)
    with pytest.raises(semantic.SemanticUnavailableError, match="is not cached locally"):
        semantic.load_model()
    _cached(tmp_path, monkeypatch)
    with pytest.raises(semantic.SemanticUnavailableError) as e:
        semantic.load_model()
    assert f"cannot be read ({type(error).__name__}: {' '.join(str(error).split())}); run `okl embed` once" in str(e.value)
    assert f"delete {tmp_path / FOLDER} and run it once more" in str(e.value)


@pytest.mark.parametrize("shut", ["the cache", "the model's folder"])
def test_a_model_folder_this_user_cannot_open_is_said_and_does_not_end_the_check(tmp_path, monkeypatch, store, shut):
    """Looking for the model's files raised PermissionError on Python 3.11, out of the loader's own error
    handler, so `okl check` ended with a traceback and the prompt was blocked (the lesson review of #642)."""
    root = tmp_path / "cache"
    _cached(root, monkeypatch)
    closed = root if shut == "the cache" else root / FOLDER
    closed.chmod(0)
    try:
        if os.access(closed, os.R_OK):
            pytest.skip("this user reads every folder")

        def cut(model_id):
            raise ValueError("no such model")
        monkeypatch.setattr(semantic, "_LOADED", {})
        monkeypatch.setattr(semantic, "_pretrained", cut)
        with pytest.raises(semantic.SemanticUnavailableError, match=r"okl cannot open .* \(PermissionError\)"):
            semantic.load_model()
    finally:
        closed.chmod(0o755)


def test_a_person_is_told_the_hybrid_search_did_not_run_and_why(store):
    """Only the JSON said it, so a person who had turned it on was briefed without it on every prompt
    (#635). A prompt that names no subject missed nothing, and is not told."""
    from okl.cli.lessons import _person_notes
    _seed(store)
    out = core.check(store, repo="r", task=TASK, hybrid="linear")
    assert f"okl · briefed without the hybrid search: {out['hybrid_unavailable']}" in _person_notes(out)
    # one note, the one that matters, when the index lacks records too
    assert not any("since `okl embed`" in n for n in _person_notes({**out, "hybrid_unindexed": 1}))
    none = core.check(store, repo="r", task="ok", hybrid="linear")
    assert none["hybrid_unavailable"] == core.NO_SUBJECT and not any("hybrid" in n for n in _person_notes(none))
    assert not any("hybrid" in n for n in _person_notes(core.check(store, repo="r", task=TASK)))


def test_a_damaged_model_file_leaves_the_briefing_to_the_words_and_doctor_finishing(fake_model, monkeypatch, tmp_path):
    """A tokenizer or weights file cut short raises neither an OSError, a ValueError nor a
    RuntimeError: `okl check` ended with a traceback, which blocks the prompt (CodeRabbit on #636)."""
    from types import SimpleNamespace

    from okl.cli import health
    s = Store("sqlite:///:memory:")
    try:
        _seed(s)
        semantic.build_index(s)
        core.record(s, type="Rule", title="rate limits", scope="org", symptom="the API answers 429")

        def cut(model_id):
            raise Exception("EOF while parsing an object")
        monkeypatch.undo()   # the real load_model, meeting a damaged file
        monkeypatch.setattr(semantic, "_LOADED", {})
        monkeypatch.setattr(semantic, "_pretrained", cut)
        monkeypatch.setattr(health, "_no_store_yet", lambda client: False)
        _cached(tmp_path, monkeypatch)
        out = core.check(s, repo="r", task="rate limits on the API", hybrid="linear", decision="floor", warm=False)
        assert core.briefed_ids(out) and "cannot be read (Exception: EOF" in out["hybrid_unavailable"]
        (line,) = health._index_lines(SimpleNamespace(
            configured=True, mode="local", interests=[], _local_store=lambda: s, warm=None,
            decision="floor", hybrid="linear"))
        assert "each briefing" not in line and "`okl embed` adds them all now" in line
    finally:
        s.close()


def test_the_real_library_reading_a_damaged_folder_is_an_unavailable_model(tmp_path, monkeypatch):
    """The library's own errors, not a guess at them, where it is installed: weights cut to nothing, then a
    cut config.json. And okl names the cache the library itself reads."""
    real = hub.hf_cache_dir
    # The library reads HF_HUB_CACHE once, when it is first imported. Imported here, before the setting below, or
    # it keeps this folder for the process, and every later test that needs the real model skips.
    before = real()
    monkeypatch.setattr(semantic, "_LOADED", {})
    snap = _cached(tmp_path, monkeypatch)
    monkeypatch.setattr(hub, "hf_cache_dir", real)
    constants = sys.modules.get("huggingface_hub.constants")
    if constants is not None:
        monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    for _ in range(2):
        with pytest.raises(semantic.SemanticUnavailableError) as e:
            semantic.load_model()
        if "not installed" in str(e.value):
            pytest.skip("the hybrid extra is not installed here")
        assert "cannot be read" in str(e.value) and str(tmp_path / FOLDER) in str(e.value)
        (snap / "config.json").write_text('{"model_type": ')
    monkeypatch.undo()
    assert hub.hf_cache_dir() == before


def test_an_eval_that_ranks_with_the_hybrid_index_brings_it_up_to_date_first():
    """A search only reads the vectors there are, and a briefing refreshes them before it searches. A script
    that ranks through core.ranked_candidates alone reports ranks a briefing would not give when a record
    has no vector: five scripts and a probe did (the lesson review of #640)."""
    import re
    evals = Path(__file__).parents[1] / "evals"
    ranking = {str(f.relative_to(evals)): f.read_text() for f in evals.rglob("*.py")
               if re.search(r"core\.ranked_candidates\((?!\.)", f.read_text())}
    assert len(ranking) >= 9, sorted(ranking)   # else the pattern no longer finds them, and this checks nothing
    assert [f for f, text in ranking.items() if not re.search(r"semantic\.(refresh|build_index)\(store", text)] == []
