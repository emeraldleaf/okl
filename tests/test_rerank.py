"""The cross-encoder second stage (REPORT §4t), with a stub model so the suite needs no ML stack."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import pytest

from okl import core, rerank
from okl.store import Store


class FakeEncoder:
    """Scores a pair by how many task words the record's subject text contains."""

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        """One score per document, in fastembed's shape."""
        words = set(query.lower().split())
        return [float(sum(w in words for w in d.lower().replace(".", " ").split())) for d in documents]


@pytest.fixture
def store():
    """A fresh in-memory store, closed after the test."""
    s = Store("sqlite:///:memory:")
    yield s
    s.close()


def test_rerank_reorders_the_pool_and_leaves_the_tail(store, monkeypatch):
    """Only the first `pool` candidates are scored and reordered; the rest keep their order,
    and the scores come back by id."""
    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: FakeEncoder())
    ids = [core.record(store, type="Rule", title=t, scope="org") for t in
           ("pagination caps", "token storage on refresh", "logging hygiene", "refresh token rotation")]
    nodes = [store.get_node(i) for i in ids]
    out, scores = rerank.rerank("refresh the token", nodes, pool=3)
    assert [n.title for n in out] == ["token storage on refresh", "pagination caps", "logging hygiene", "refresh token rotation"]
    assert set(scores) == set(ids[:3]) and scores[ids[1]] == 2.0
    assert rerank.rerank("anything", [], pool=3) == ([], {})


def test_rerank_says_why_when_the_model_is_missing(store, monkeypatch):
    """Without the extra or the cached model the error names the remedy; nothing is reordered."""
    def missing(*a, **k):
        raise rerank.RerankUnavailableError("the rerank extra is not installed")
    monkeypatch.setattr(rerank, "load_model", missing)
    n = store.get_node(core.record(store, type="Rule", title="t", scope="org"))
    with pytest.raises(rerank.RerankUnavailableError, match="extra"):
        rerank.rerank("task", [n])


FOLDER = "models--Xenova--ms-marco-MiniLM-L-6-v2"


def _cache(root):
    """A cache laid out as the hub lays it out, holding files that are not a model."""
    snap = root / FOLDER / "snapshots" / "abc"
    (snap / "onnx").mkdir(parents=True)
    for name in ("config.json", "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json"):
        (snap / name).write_text("{}")
    (snap / "onnx" / "model.onnx").write_text("not a model")
    (root / FOLDER / "refs").mkdir()
    (root / FOLDER / "refs" / "main").write_text("abc")


def _loading_raises(monkeypatch, error):
    import types

    class Damaged:
        def __init__(self, model_name, cache_dir=None):
            raise error
    fake = types.ModuleType("fastembed.rerank.cross_encoder"); fake.TextCrossEncoder = Damaged
    monkeypatch.setitem(sys.modules, "fastembed", types.ModuleType("fastembed"))
    monkeypatch.setitem(sys.modules, "fastembed.rerank", types.ModuleType("fastembed.rerank"))
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", fake)
    monkeypatch.setattr(rerank, "_LOADED", {})


@pytest.mark.parametrize("error", [Exception("EOF while parsing a string"), ValueError("Expecting value")])
def test_a_damaged_model_leaves_the_first_order_and_says_how_to_repair_it(store, tmp_path, monkeypatch, error):
    """A bare Exception (a cut tokenizer; onnxruntime's errors are no closer to the three types caught) ended
    `okl check` with a traceback, which blocks the prompt; a cut config.json's ValueError read as a model
    never fetched, whose advice, `okl embed`, keeps the damaged file (#635, both reproduced on damaged
    copies of the real files). The person is told, and `okl embed` does not exit 0 on it."""
    from okl import semantic
    from okl.cli.embed import cmd_embed
    from okl.cli.lessons import _person_notes
    _loading_raises(monkeypatch, error)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    nid = core.record(store, type="Rule", title="refresh tokens rotate", scope="org")

    def check():
        return core.check(store, decision="floor", repo="r", task="rotate the refresh tokens", rerank=True)
    never_fetched = check()
    assert "is not cached locally" in never_fetched["rerank_unavailable"]
    _cache(tmp_path)
    res = check()
    assert core.briefed_ids(res) == [nid] and res["rerank"] is False and rerank._LOADED == {}
    why = res["rerank_unavailable"]
    assert f"cannot be read ({type(error).__name__}: {error}); run `okl embed` once online" in why
    assert f"if it says this again, delete {tmp_path / FOLDER} and run it once more" in why
    assert f"okl · briefed without the reranker: {why}" in _person_notes(res)

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text('{"repo": "r", "database_url": "sqlite:///:memory:"}')
    monkeypatch.setattr(semantic, "build_index", lambda s: {"embedded": 0, "unchanged": 0, "removed": 0,
                                                            "model": "m", "dim": 0})
    code = cmd_embed(argparse.Namespace())
    doc = " ".join((Path(__file__).resolve().parents[1] / "docs" / "COSTS-AND-KNOBS.md").read_text().split())
    said = re.findall(r"`okl embed` fetches a missing file, and exits (\d) on a damaged one until you delete the folder", doc)
    assert said == [str(code)] == ["2"]


def test_the_real_library_reading_damaged_weights_is_an_unavailable_reranker(tmp_path, monkeypatch):
    """onnxruntime's own error, not a guess at it, where the extra is installed."""
    _cache(tmp_path)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    monkeypatch.setattr(rerank, "_LOADED", {})
    with pytest.raises(rerank.RerankUnavailableError) as e:
        rerank.load_model()
    if "not installed" in str(e.value):
        pytest.skip("the rerank extra is not installed here")
    assert "cannot be read (InvalidProtobuf" in str(e.value) and str(tmp_path / FOLDER) in str(e.value)


def test_pair_text_is_the_subject_not_the_cause(store):
    """The cross-encoder reads title, symptom and aliases, never the cause paragraph."""
    n = store.get_node(core.record(store, type="Rule", title="token storage", scope="org",
                                   symptom="a token in web storage", aliases="logged out on refresh",
                                   body="a long cause paragraph that the reranker should not read"))
    assert rerank.pair_text(n) == "token storage. a token in web storage. logged out on refresh"


def test_check_reranks_the_candidates_and_records_the_scores(store, monkeypatch):
    """With the second stage on, the candidate the cross-encoder prefers moves ahead of the one
    the first stage ranked higher, each briefed record carries its score, and the result says
    the stage ran; without the extra the first-stage order stands and the result says why."""
    core.record(store, type="Rule", title="refresh tokens rotate", scope="org",
                symptom="a refresh token reused after rotation")
    core.record(store, type="Rule", title="token storage", scope="org",
                symptom="a refresh token kept in web storage")
    task = "rotate the refresh token"
    plain = core.check(store, decision="floor", repo="r", task=task)
    first, second = [r["id"] for r in plain["rules"]]
    assert "rerank" not in plain
    preferred = store.get_node(second).title

    class Prefers:
        def rerank(self, query: str, documents: list[str]) -> list[float]:
            return [1.0 if preferred in d else -1.0 for d in documents]

    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: Prefers())
    res = core.check(store, decision="floor", repo="r", task=task, rerank=True)
    assert [r["id"] for r in res["rules"]] == [second, first] and res["rerank"] is True
    assert res["rules"][0]["rerank_score"] == 1.0 and res["rules"][1]["rerank_score"] == -1.0

    def missing(*a, **k):
        raise rerank.RerankUnavailableError("the rerank extra is not installed")
    monkeypatch.setattr(rerank, "load_model", missing)
    res = core.check(store, decision="floor", repo="r", task=task, rerank=True)
    assert [r["id"] for r in res["rules"]] == [first, second] and res["rerank"] is False
    assert "extra" in res["rerank_unavailable"]


def test_rerank_setting_reads_the_environment_over_the_config():
    """OKL_RERANK wins over the config key; off and empty disable; on and 1 enable."""
    from okl.client import rerank_setting
    assert rerank_setting(None, None) is False and rerank_setting(None, True) is True
    assert rerank_setting("off", True) is False and rerank_setting("1", None) is True
    with pytest.raises(ValueError, match="rerank"):
        rerank_setting("maybe", None)


def test_check_reports_the_reranker_off_when_the_task_has_no_subject_words(store, monkeypatch):
    """A task with nothing to search on runs no stage; the result must not say the second
    stage ran (review on #271)."""
    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: FakeEncoder())
    res = core.check(store, decision="floor", repo="r", task="the of and", rerank=True)
    assert res["rerank"] is False and "no subject words" in res["rerank_unavailable"]


def test_embed_caches_the_reranker_without_the_embedding_extra(tmp_path, monkeypatch, capsys):
    """An install with only the rerank extra still needs `okl embed` to fetch its model: the
    embedding step's failure is reported and the command goes on to the reranker, exiting 2
    for the step that failed (review on #271)."""
    from okl import semantic
    from okl.cli.embed import cmd_embed

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text('{"repo": "r", "database_url": "sqlite:///:memory:"}')
    monkeypatch.delenv("OKL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OKL_SERVICE_URL", raising=False)

    def no_embedder(store):
        raise semantic.SemanticUnavailableError("the hybrid extra is not installed")
    monkeypatch.setattr(semantic, "build_index", no_embedder)
    loaded = []
    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: loaded.append(k) or FakeEncoder())
    rc = cmd_embed(argparse.Namespace())
    out = capsys.readouterr()
    assert rc == 2 and "NOT EMBEDDED" in out.err
    assert loaded == [{"offline": False}] and "reranker" in out.out


def test_load_model_serialises_concurrent_first_loads(monkeypatch):
    """Two threads loading at once must not race on the process-wide offline flag: the second
    waits for the first and finds the cache (review on #271)."""
    import threading
    import types

    calls = []

    class Encoder:
        def __init__(self, model_name, cache_dir=None):
            calls.append(model_name)
            threading.Event().wait(0.05)

    fake = types.ModuleType("fastembed.rerank.cross_encoder"); fake.TextCrossEncoder = Encoder
    monkeypatch.setitem(sys.modules, "fastembed", types.ModuleType("fastembed"))
    monkeypatch.setitem(sys.modules, "fastembed.rerank", types.ModuleType("fastembed.rerank"))
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", fake)
    monkeypatch.setattr(rerank, "_LOADED", {})
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    threads = [threading.Thread(target=rerank.load_model, kwargs={"model_id": "m"}) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert calls == ["m"] and "HF_HUB_OFFLINE" not in os.environ


def test_both_loaders_share_one_lock_and_one_offline_switch(monkeypatch):
    """An offline reranker load and an online embedder load at the same time: each sees the
    switch it asked for throughout its load, and the switch is as it was afterwards. Two
    locks would let one loader restore the other's value (review on #271)."""
    import threading
    import types

    from okl import semantic

    seen = {}

    class Encoder:
        def __init__(self, model_name, cache_dir=None):
            seen["rerank-start"] = os.environ.get("HF_HUB_OFFLINE")
            threading.Event().wait(0.05)
            seen["rerank-end"] = os.environ.get("HF_HUB_OFFLINE")

    class Static:
        @staticmethod
        def from_pretrained(model_id):
            seen["embed-start"] = os.environ.get("HF_HUB_OFFLINE")
            threading.Event().wait(0.05)
            seen["embed-end"] = os.environ.get("HF_HUB_OFFLINE")
            return object()

    fe = types.ModuleType("fastembed.rerank.cross_encoder"); fe.TextCrossEncoder = Encoder
    m2v = types.ModuleType("model2vec"); m2v.StaticModel = Static
    for name, mod in (("fastembed", types.ModuleType("fastembed")), ("fastembed.rerank", types.ModuleType("fastembed.rerank")),
                      ("fastembed.rerank.cross_encoder", fe), ("model2vec", m2v)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(rerank, "_LOADED", {})
    monkeypatch.setattr(semantic, "_LOADED", {})
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    threads = [threading.Thread(target=rerank.load_model, kwargs={"model_id": "r", "offline": True}),
               threading.Thread(target=semantic.load_model, kwargs={"model_id": "s", "offline": False})]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert seen["rerank-start"] == seen["rerank-end"] == "1"
    assert seen["embed-start"] is None and seen["embed-end"] is None
    assert "HF_HUB_OFFLINE" not in os.environ


def test_the_offline_switch_reaches_huggingface_hubs_own_constant(monkeypatch):
    """huggingface_hub reads HF_HUB_OFFLINE once, at import. After an online first load had
    imported it, a check-time load set the variable and still went to the network (twelve
    attempts, a stalled suite on a slow network). The switch sets the module's constant too,
    and afterwards leaves it as a fresh import would read the restored variable."""
    import types

    from okl import hub

    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    constants = types.SimpleNamespace(HF_HUB_OFFLINE=False)    # imported by an online load
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", constants)
    with hub.loading(offline=True):
        assert constants.HF_HUB_OFFLINE is True
    assert constants.HF_HUB_OFFLINE is False and "HF_HUB_OFFLINE" not in os.environ

    # First imported inside an offline block, it froze True; online loads afterwards must not stay offline.
    monkeypatch.delitem(sys.modules, "huggingface_hub.constants")
    with hub.loading(offline=True):
        late = types.SimpleNamespace(HF_HUB_OFFLINE=True)
        monkeypatch.setitem(sys.modules, "huggingface_hub.constants", late)
    assert late.HF_HUB_OFFLINE is False
    with hub.loading(offline=False):
        assert late.HF_HUB_OFFLINE is False

    # The user's own offline setting, in either variable, holds through an online load and after it.
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "yes")
    with hub.loading(offline=False):
        assert late.HF_HUB_OFFLINE is True
    assert late.HF_HUB_OFFLINE is True

    # The library reads the first variable that is set, so HF_HUB_OFFLINE=0 outranks the other.
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    with hub.loading(offline=False):
        assert late.HF_HUB_OFFLINE is False
    assert late.HF_HUB_OFFLINE is False


def test_the_reranker_is_cached_under_the_cache_home_not_the_temp_dir(monkeypatch, tmp_path):
    """fastembed's default cache is the system temp directory, which macOS prunes; okl passes
    an explicit directory under the cache home, and honours fastembed's own override."""
    import types

    from okl import hub

    seen = {}

    class Encoder:
        def __init__(self, model_name, cache_dir=None):
            seen["cache_dir"] = cache_dir

    fe = types.ModuleType("fastembed.rerank.cross_encoder"); fe.TextCrossEncoder = Encoder
    for name, mod in (("fastembed", types.ModuleType("fastembed")), ("fastembed.rerank", types.ModuleType("fastembed.rerank")),
                      ("fastembed.rerank.cross_encoder", fe)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delenv("FASTEMBED_CACHE_PATH", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(rerank, "_LOADED", {})
    rerank.load_model("m")
    assert seen["cache_dir"] == str(tmp_path / "xdg" / "okl" / "models")   # pytest's tmp is itself under $TMPDIR

    monkeypatch.delenv("XDG_CACHE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert hub.model_cache_dir() == tmp_path / "home" / ".cache" / "okl" / "models"

    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path / "theirs"))
    monkeypatch.setattr(rerank, "_LOADED", {})
    rerank.load_model("m")
    assert seen["cache_dir"] == str(tmp_path / "theirs")


def test_a_long_prompts_later_pieces_keep_the_first_order_once_the_time_is_up(store, monkeypatch):
    """The reranker read every piece's candidates anew, so a prompt waited longer the longer it was (#635)."""
    from okl.cli.lessons import _person_notes
    core.record(store, type="Rule", title="filler1 filler2 filler90 filler91", scope="org")
    runs = []

    class Slow(FakeEncoder):
        def rerank(self, query, documents):
            runs.append(query)
            clock[0] += 3
            return super().rerank(query, documents)
    clock = [100.0]
    monkeypatch.setattr(core, "time", type("Clock", (), {"monotonic": staticmethod(lambda: clock[0])}))
    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: Slow())
    long = " ".join(f"filler{i}" for i in range(120))
    whole = core.check(store, repo="r", task=long, rerank=True)
    assert whole["rerank"] is True and "rerank_unavailable" not in whole
    once = core.check(store, repo="r", task=long, rerank=True, model_wait=1.0)
    assert once["pieces"] == 3 and once["rerank"] is True and core.briefed_ids(once) == core.briefed_ids(whole)
    assert once["rerank_unavailable"].startswith("for 2 of the 3 pieces: ") and "model_wait" in once["rerank_unavailable"]
    assert any("without the reranker: for 2 of the 3 pieces" in n for n in _person_notes(once))
    runs.clear()
    none = core.check(store, repo="r", task=long, rerank=True, model_wait=0.0)
    assert runs == [] and none["rerank"] is False and none["rerank_unavailable"] == core.RERANK_LATE


@pytest.mark.parametrize(("env", "configured", "want"), [
    (None, None, None), ("", 4, 4.0), ("2.5", 4, 2.5), (None, "3", 3.0)])
def test_model_wait_reads_the_environment_over_the_config(env, configured, want):
    """As the settings beside it do; None is the default, core.MODEL_WAIT_S."""
    from okl.client import model_wait_setting
    assert model_wait_setting(env, configured) == want


@pytest.mark.parametrize("bad", ["0", "-1", "ten", "nan", "inf", True, [3], 10**400])
def test_a_model_wait_okl_cannot_use_is_refused(bad):
    """Read as the default it would hide the setting it was meant to make."""
    from okl.client import model_wait_setting
    with pytest.raises(ValueError, match="model_wait must be a number of seconds above zero"):
        model_wait_setting(None, bad)


def test_the_warm_refresh_gets_half_of_model_wait(store, monkeypatch):
    """The docs say up to 5 s, half of `model_wait`. Their checks halve the constant themselves, so the split
    changed in core.check would have left them wrong and green (the lesson review of #640)."""
    given = []
    monkeypatch.setattr(core, "_refresh_warm", lambda _s, deadline_s, **_k: given.append(deadline_s) or (0, None))
    core.check(store, repo="r", task="a task")
    core.check(store, repo="r", task="a task", model_wait=4.0)
    assert given == [core.MODEL_WAIT_S / 2, 2.0]


def test_model_wait_reaches_the_briefing_and_doctor_says_when_it_can_lose_one(store, monkeypatch):
    """In a local check, through the client; and a wait past the prompt hook's timeout loses the whole
    briefing with nothing said, so doctor says it."""
    from okl.cli.health import _model_wait_lines
    from okl.client import Client
    got = {}
    monkeypatch.setattr(core, "check", lambda *a, **k: got.update(k) or {"next_actions": []})
    c = Client({"repo": "r", "model_wait": 4})
    monkeypatch.setattr(c, "_local_store", lambda: store)
    c.check("a task", log=False)
    assert got["model_wait"] == 4.0 and _model_wait_lines(c, 30.0) == []
    assert _model_wait_lines(Client({"repo": "r"}), 30.0) == []
    (long,) = _model_wait_lines(Client({"repo": "r", "model_wait": 25}), 30.0)
    assert "can take 43.5 s here (`model_wait` is 25 of them)" in long and "lower model_wait to 11.5" in long
    assert _model_wait_lines(Client({"repo": "r", "model_wait": 25})) == []         # no prompt hook to cancel it
    assert _model_wait_lines(Client({"repo": "r", "model_wait": 25}), 60.0) == []   # a longer timeout set here
    (short,) = _model_wait_lines(Client({"repo": "r"}), 10.0)                       # and a shorter one
    assert "cancelled at 10 s" in short and "lower model_wait" not in short
    (bad,) = _model_wait_lines(Client({"repo": "r", "model_wait": "soon"}))
    assert "model_wait must be a number of seconds above zero, not 'soon'" in bad


def test_doctor_reads_the_timeout_set_on_the_prompt_hook(tmp_path, monkeypatch):
    """`okl init` keeps a timeout a person chose, so okl's own is not always the one that cancels it."""
    import json

    from okl.coexist import prompt_hook_timeout
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude").mkdir()
    settings = tmp_path / ".claude" / "settings.json"

    def with_hooks(*hooks):
        settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": list(hooks)}, "not a group"]}}))
        return prompt_hook_timeout(tmp_path, tmp_path / "home")
    okl = {"type": "command", "command": '"$CLAUDE_PROJECT_DIR/.claude/hooks/userpromptsubmit-okl-check.sh"'}
    assert with_hooks({**okl, "timeout": 60}, {"command": "other.sh", "timeout": 5}) == 60
    assert with_hooks(okl) == 30 and with_hooks({**okl, "timeout": 60}, okl) == 30   # Claude Code's default
    assert with_hooks({"command": "other.sh", "timeout": 5}) is None


@pytest.mark.parametrize("decision", ["floor", "tiered"])
def test_a_wider_search_after_the_time_is_up_is_not_reranked(store, monkeypatch, decision):
    """One piece searches again, wider, while the floor leaves too few: the time was looked at only when
    the piece began, so each of those searches was reranked past it (CodeRabbit on this change)."""
    for i in range(60):
        core.record(store, type="Rule", title=f"rule {i}", body="alpha", scope="org")
    clock, runs = [100.0], []

    class Slow(FakeEncoder):
        def rerank(self, query, documents):
            runs.append(query)
            clock[0] += 3
            return super().rerank(query, documents)
    monkeypatch.setattr(core, "time", type("Clock", (), {"monotonic": staticmethod(lambda: clock[0])}))
    monkeypatch.setattr(rerank, "load_model", lambda *a, **k: Slow())
    core.check(store, repo="r", task="alpha beta", limit=3, rerank=True, decision=decision)
    assert len(runs) > 1, "the search never widened, so this tests nothing"
    runs.clear()
    out = core.check(store, repo="r", task="alpha beta", limit=3, rerank=True, decision=decision, model_wait=1.0)
    assert len(runs) == 1 and out["rerank_unavailable"] == core.RERANK_LATE
    # the floor briefs from its last, widest search, which was not reranked; the tiered decision's
    # lessons in full come from the first, which was
    assert out["rerank"] is (decision == "tiered")


def test_doctor_exits_1_on_a_model_wait_that_refuses_every_check(tmp_path, monkeypatch, capsys):
    """It said every check is refused, and exited 0: a hook or a CI job read the setup as clean."""
    import json

    from okl.cli import main
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".claude").mkdir()
    config, settings = tmp_path / ".okl" / "config.json", tmp_path / ".claude" / "settings.json"
    hook = {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "userpromptsubmit-okl-check.sh"}]}]}}
    plugin = {"enabledPlugins": {"okl@okl": True}}
    for wired, extra, code in (
            (hook, {}, 0), (hook, {"model_wait": "soon"}, 1), (hook, {"model_wait": 25}, 1), (plugin, {"model_wait": 25}, 1),
            ({}, {"model_wait": 25}, 0), ({}, {"model_wait": "soon"}, 1),   # no prompt hook here to cancel a briefing
            (hook, {"model_wait": "soon", "service_url": "http://127.0.0.1:9"}, 0)):   # not read there
        settings.write_text(json.dumps(wired))
        config.write_text(json.dumps({"repo": "r", **extra}))
        assert main(["doctor"]) == code, (wired, extra)
        assert ("model_wait" in capsys.readouterr().out) is bool(code)
