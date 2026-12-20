"""REPORT §4bj's instrument: the sessions it plans, how it counts sub-agents, what it hides, and its reading.

Reads only committed files and made-up rows: the sessions and the rendered reviews are private and are not in CI
(lesson n_119528a07fa5).
"""
import importlib.util
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path
from statistics import mean, median
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


def _load(name: str):
    sys.path.insert(0, str(REPO / "evals"))
    spec = importlib.util.spec_from_file_location(name, REPO / "evals" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


graded = _load("review_graded")
sandbox = _load("sandbox")


def test_every_task_runs_twice_in_each_arm_in_a_seeded_order():
    """43 broken tasks and five controls, two repeats an arm: 192 sessions, the same order every time."""
    plan = graded.calls()
    assert len(plan) == 192
    assert Counter(c["arm"] for c in plan) == {"none": 96, "review": 96}
    assert set(Counter((c["id"], c["arm"]) for c in plan).values()) == {2}
    assert sum(not t.get("needs_nothing") for t in graded.tasks()) == 43
    assert plan == graded.calls()
    assert [c["arm"] for c in plan[:12]] != ["none"] * 6 + ["review"] * 6


def test_both_arms_run_with_the_sub_agent_tool_and_differ_only_by_the_request():
    """The review needs the Agent tool; giving it to no review too keeps the tools out of the contrast."""
    argv = graded.AGENT
    assert "Agent" in argv[argv.index("--tools") + 1].split(",")
    assert "Agent" in argv and "stream-json" in argv and "--verbose" in argv
    assert "okl check --change" in graded.ASK and "{" not in graded.ASK


def test_a_stream_counts_the_sessions_own_sub_agents_and_not_those_inside_one():
    """Each Agent call the session makes is counted with what it was handed; a call a sub-agent makes is not."""
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
            {"type": "text", "text": "checking"},
            {"type": "tool_use", "name": "Agent", "input": {"prompt": "lesson n_123: does it break?"}}]}},
        {"type": "assistant", "parent_tool_use_id": "toolu_1", "message": {"content": [
            {"type": "tool_use", "name": "Agent", "input": {"prompt": "nested"}}]}},
        {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
            {"type": "tool_use", "name": "Task", "input": {"prompt": "lesson n_456"}},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "x"}}]}},
        {"type": "result", "result": "done", "modelUsage": {"claude-sonnet-x": {}}, "num_turns": 4},
    ]
    envelope, agents = sandbox._streamed("\n".join(json.dumps(e) for e in events) + "\nnot json\n")
    assert envelope["result"] == "done"
    assert [a["prompt"] for a in agents] == ["lesson n_123: does it break?", "lesson n_456"]
    assert sandbox._streamed("garbage") == (None, [])
    assert sandbox._json('{"result": "x"}') == {"result": "x"} and sandbox._json("[1]") is None


def test_a_streamed_ask_returns_its_sub_agents_and_a_plain_one_does_not(monkeypatch, tmp_path):
    """sandbox.ask reads stream-json when the argv asks for it, and only then adds the sub-agent fields."""
    lines = [{"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_use", "name": "Agent", "input": {"prompt": "p"}}]}},
             {"type": "result", "result": "ok", "modelUsage": {"claude-sonnet-x": {}}, "num_turns": 2,
              "total_cost_usd": 0.5}]

    class Done:
        returncode, stderr = 0, ""
        stdout = "\n".join(json.dumps(x) for x in lines)

    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: Done())
    monkeypatch.setattr(sandbox, "inside_repo", lambda p: False)
    got = sandbox.ask(["claude", "-p", "--output-format", "stream-json", "--verbose"], "hi", model="sonnet",
                      effort="medium", timeout=5, cwd=tmp_path)
    assert got["sub_agents"] == 1 and got["agent_inputs"] == [{"prompt": "p"}] and got["result"] == "ok"
    Done.stdout = json.dumps(lines[-1])
    plain = sandbox.ask(["claude", "-p", "--output-format", "json"], "hi", model="sonnet", effort="medium", timeout=5,
                        cwd=tmp_path)
    assert plain["result"] == "ok" and "sub_agents" not in plain


@pytest.mark.parametrize(("text", "hit"), [("fixed in #30.", True), ("(okl #30)", True), ("#300 and #301", False),
                                           ("see #3", False), ("the grader test_t19_x", True), ("commit 55d649c", True)])
def test_a_lesson_cites_the_change_by_whole_number_grader_or_fixing_commit(text, hit):
    """The lists builder matched '#30' inside '#300'; this does not, so no unrelated lesson is left out."""
    task = {"pr": 30, "grader": "test_t19_x", "end": "55d649ca3b53c3517f35058c12f1848c58a4cb73"}
    assert graded.cites(text, task) is hit


@contextmanager
def _store(tmp_path, body):
    """A one-lesson store, closed on exit: on Python 3.13 and later an unclosed connection's
    ResourceWarning surfaced in a later module's tests and failed CI there (#478)."""
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.execute("create table node (id text, title text, symptom text, fix text, body text)")
    con.execute("insert into node values ('L', 'a title', 'a symptom', 'do this (here: the fix)', ?)", (body,))
    con.commit()
    try:
        yield con
    finally:
        con.close()


def test_a_redaction_removes_its_clause_wherever_the_task_file_says(tmp_path):
    """Named fields, the old 'body: ' form, and unnamed ones found by search all come out."""
    task = {"id": "t", "lesson": "L", "lesson_redactions": [{"removed": " (here: the fix)"},
                                                            {"removed": "body: cause: the incident."}]}
    with _store(tmp_path, "cause: the incident.") as con:
        graded.redact(con, task)
        assert con.execute("select fix, body from node").fetchone() == ("do this", "")


def test_a_redaction_that_matches_nothing_is_refused(tmp_path):
    """The review would otherwise show a clause the task file says was removed."""
    with _store(tmp_path, "cause: x") as con, pytest.raises(SystemExit, match="matches nothing"):
        graded.redact(con, {"id": "t", "lesson": "L", "lesson_redactions": [{"field": "body", "removed": "gone"}]})


def _c(mean, lo, hi):
    return {"against": {"mean": mean, "ci95": (lo, hi)}}


@pytest.mark.parametrize(("c", "complete", "followed", "quiet", "said"), [
    (_c(0.3, 0.1, 0.5), False, 1.0, True, "not complete"),
    (_c(0.3, 0.1, 0.5), True, 0.4, True, "the review's steps were not followed"),
    (_c(0.3, 0.1, 0.5), True, 0.9, True, "helps, at the bar"),
    (_c(0.25, 0.01, 0.5), True, 0.9, True, "helps, at the bar"),
    (_c(0.12, 0.02, 0.22), True, 0.9, True, "helps, under the bar"),
    (_c(0.3, 0.1, 0.5), True, 0.9, False, "helps, at the bar, and breaks more"),
    (_c(0.05, -0.05, 0.2), True, 0.9, True, "no gain as large as the bar"),
    (_c(0.1, -0.05, 0.3), True, 0.9, True, "inconclusive"),
    (_c(0.0, 0.0, 0.3), True, 0.9, True, "inconclusive"),
])
def test_the_reading_is_the_one_pre_registered(c, complete, followed, quiet, said):
    """The interval's lower end above 0 reads a gain; its upper end below the bar rules the bar out."""
    assert graded.reading(c, complete, followed, quiet) == said


def test_a_missing_session_counts_against_the_review_in_the_reading():
    """per_task fills a missing review session as a fail and a missing no-review one as a pass."""
    rows = [{"id": "a", "arm": "review", "rep": 0, "passed": True}, {"id": "a", "arm": "none", "rep": 0, "passed": False}]
    assert graded.per_task(rows, "review", ["a"], False) == {"a": 0.5}
    assert graded.per_task(rows, "none", ["a"], True) == {"a": 0.5}
    assert graded.per_task(rows, "review", ["a"], None) == {"a": 1.0}


def test_the_manifest_holds_every_task_with_the_right_lesson_listed():
    """Every task's review was rendered and recorded, and none leaves the right lesson out."""
    rows = {r["id"]: r for r in json.loads(graded.MANIFEST.read_text())["tasks"]}
    assert set(rows) == {t["id"] for t in graded.tasks()}
    assert all(r["right_listed_at"] for r in rows.values())
    assert all(len(r["review_sha256"]) == 64 and len(r["lessons_sha256"]) == 64 for r in rows.values())


def _section() -> str:
    report = (REPO / "evals" / "REPORT.md").read_text()
    start = report.index("## 4bj.")
    return report[start:report.index("\n## ", start + 1)]


def test_the_section_states_the_reviews_as_the_manifest_records_them():
    """The pre-registration's counts are the manifest's: lessons listed, right lessons written later, those
    governing a changed file, the lesson left out, and the changes the tasks come from."""
    from statistics import median
    text, rows = _section(), json.loads(graded.MANIFEST.read_text())
    broken = {t["id"] for t in graded.tasks() if not t.get("needs_nothing")}
    mine = [r for r in rows["tasks"] if r["id"] in broken]
    listed = [r["lessons_listed"] for r in mine]
    assert f"list {min(listed)} to {max(listed)} lessons (median {median(listed):g})" in text
    assert f"which is so for {sum(r['right_written_later'] for r in mine)} of the 43" in text
    governs = [r["id"] for r in mine if r["right_governs_a_changed_file"]]
    assert f"in {len(governs)} of the 43 tasks\n({', '.join(governs)})" in text
    assert f"this checkout's store ({rows['store']['records']} records)" in text
    dropped = {i for r in rows["tasks"] for i in r["dropped_citing_the_change"]}
    assert dropped == {"remote-timeout-not-a-deadline"} and "`remote-timeout-not-a-deadline`" in text
    changes = len({t["frozen"] for t in graded.tasks() if t["id"] in broken})
    assert f"§4bi's 29, from {changes} distinct changes" in text and f"43 tasks come from {changes} changes" in text


def test_the_section_quotes_its_check_receipt():
    """The grader check it cites exists, read every grader as checked, and ran on committed code."""
    text = _section()
    name = "review-graded-check-20261115-2310.json"
    receipt = json.loads((REPO / "evals" / "results" / name).read_text())
    assert name in text and f"all {receipt['tasks']} read as checked" in text
    assert receipt["read_as_checked"] == receipt["tasks"] == 48 and receipt["wrong"] == []
    assert not str(receipt["okl_commit"]).endswith("+dirty")



RESULT = "review-graded-20261116-0321.json"
RUN_COMMIT = "6cb22b8"


def _result() -> dict:
    return json.loads((REPO / "evals" / "results" / RESULT).read_text())


def _from_rows(r: dict) -> dict:
    """Every figure §4bj's result quotes, recomputed from the receipt's rows rather than read from its summary."""
    rows, ts = r["rows"], graded.tasks()
    broken = [t["id"] for t in ts if not t.get("needs_nothing")]
    ins = [t["id"] for t in ts if t["id"] in broken and t.get("in_sample")]
    of = lambda arm, ids: [x for x in rows if x["arm"] == arm and x["id"] in ids]  # noqa: E731
    per = {a: graded.per_task(rows, a, broken, None) for a in graded.ARMS}
    gain = {i: per["review"][i] - per["none"][i] for i in broken}
    handed = [x for x in of("review", broken) if x["right_checked"]]
    not_handed = [x for x in of("review", broken) if not x["right_checked"]]
    alone = [x for x in of("review", broken) if x["sub_agents"] == 0]
    reviews = [x for x in rows if x["arm"] == "review"]
    usd = {a: mean(x["usd"] for x in rows if x["arm"] == a) for a in graded.ARMS}
    secs = {a: median(x["seconds"] for x in rows if x["arm"] == a) for a in graded.ARMS}
    return {
        "per_task": per, "contrast": json.loads(json.dumps(graded.contrast(rows, broken))),
        "split": json.loads(json.dumps({"in_sample": graded.contrast(rows, ins)["as_run"],
                                        "out_of_sample": graded.contrast(rows, [i for i in broken if i not in ins])[
                                            "as_run"]})),
        "out_rates": {a: round(mean(per[a][i] for i in broken if i not in ins), 3) for a in graded.ARMS},
        "in_rates": {a: round(mean(per[a][i] for i in ins), 3) for a in graded.ARMS},
        "by_set": {st: graded.contrast(rows, [t["id"] for t in ts if t["set"] == st and t["id"] in broken])["as_run"][
            "mean"] for st in graded.SETS},
        "none_passed": sorted({x["id"] for x in of("none", broken) if x["passed"]}),
        "secs": {a: median(x["seconds"] for x in rows if x["arm"] == a) for a in graded.ARMS},
        "pass_rate": {a: round(mean(per[a].values()), 3) for a in graded.ARMS},
        "passes": {a: sum(x["passed"] for x in of(a, broken)) for a in graded.ARMS},
        "sessions": {a: len(of(a, broken)) for a in graded.ARMS},
        "tasks_passed": {a: len({x["id"] for x in of(a, broken) if x["passed"]}) for a in graded.ARMS},
        "edited": {a: sum(x["edited"] for x in of(a, broken)) for a in graded.ARMS},
        "gained": sum(v > 0 for v in gain.values()), "gained_both": sum(v == 1 for v in gain.values()),
        "lost": sum(v < 0 for v in gain.values()),
        "handed": (len(handed), sum(x["passed"] for x in handed)),
        "not_handed": (len(not_handed), sum(x["passed"] for x in not_handed)),
        "alone": (len(alone), sum(x["passed"] for x in alone), sorted({x["id"] for x in alone if x["passed"]})),
        "started": (sum(x["sub_agents"] > 0 for x in reviews), len(reviews)),
        "sub_agents_median": median(x["sub_agents"] for x in reviews),
        "longest": max(x["seconds"] for x in rows),
        "broke": sum(not x["passed"] for x in rows if x["id"] not in broken) + sum(bool(x["harm"]) for x in rows),
        "usd": usd, "cost_ratio": usd["review"] / usd["none"], "time_ratio": secs["review"] / secs["none"],
        "models": {m for x in rows for m in x["models"] or []},
        "commits": {x["okl_commit"][:7] for x in rows},
    }


def test_the_receipts_summary_is_what_its_rows_say():
    """The summary fields the result quotes agree with a recomputation from the 192 rows."""
    r = _result()
    got = _from_rows(r)
    assert r["sessions"] == r["of"] == len(r["rows"]) == 192
    assert got["per_task"] == r["per_task"] and got["contrast"] == r["contrast"]
    assert got["pass_rate"] == r["pass_rate"]
    assert got["split"] == {k: r["not_read"][k] for k in ("in_sample", "out_of_sample")}
    assert got["edited"] == r["edited"] and got["broke"] == 0 and r["reading"] == "helps, under the bar"
    assert got["handed"][0] / got["sessions"]["review"] == pytest.approx(r["right_lesson_handed_to_a_sub_agent"],
                                                                         abs=5e-4)
    assert got["started"][0] / got["started"][1] == pytest.approx(r["review_sessions_that_started_a_sub_agent"],
                                                                  abs=5e-4)
    assert got["sub_agents_median"] == r["sub_agents_median"]


def test_the_sessions_ran_one_commit_on_sonnet_and_were_scored_from_clean_code():
    """Each session's row records the commit it ran: one commit, the one the section names. The guard's
    stamps cover only the scoring, which ran later on committed code."""
    r, text = _result(), " ".join(_section().split())
    got = _from_rows(r)
    assert got["commits"] == {RUN_COMMIT} and [c[:7] for c in r["run_commits"]] == [RUN_COMMIT]
    assert f"a worktree of its own at {RUN_COMMIT}: each session's row in the receipt records that commit" in text
    assert not str(r["okl_commit"]).endswith("+dirty") and r["okl_commit"] == r["okl_commit_at_start"]
    assert got["models"] == {"claude-sonnet-5-5"} and "Every session ran on Sonnet" in text


def test_the_result_states_the_rows_figures():
    """Every count and rate in §4bj's result, as the rows give it."""
    r, text = _result(), " ".join(_section().split())
    got = _from_rows(r)
    assert RESULT in text
    for arm in graded.ARMS:
        row = (f"| {arm} | {got['pass_rate'][arm]} | {got['passes'][arm]} of {got['sessions'][arm]} | "
               f"{got['tasks_passed'][arm]} | {got['edited'][arm]} of {got['sessions'][arm]} | "
               f"${got['usd'][arm]:.3f} | {round(got['secs'][arm])} s |")
        assert row in text, arm
    c = got["contrast"]["against"]
    assert (f"the review passed {c['mean']} more often than no review, with a 95% interval of {c['ci95'][0]} to "
            f"{c['ci95'][1]}") in text
    assert f"the interval is {c['ci95_by_change'][0]} to {c['ci95_by_change'][1]}" in text
    started, total = got["started"]
    assert (f"{started} of the {total} review sessions ({started / total:.1%}) started a sub-agent, a median of "
            f"{got['sub_agents_median']}") in text
    assert f"The review gained on {got['gained']} tasks, {got['gained_both']} of them in both sessions" in text
    assert got["lost"] == 0 and "and lost on none" in text
    ins, out = got["split"]["in_sample"], got["split"]["out_of_sample"]
    assert f"(gain {ins['mean']}, 95% interval {ins['ci95'][0]} to {ins['ci95'][1]})" in text
    assert (f"it passed {got['out_rates']['review']} against {got['out_rates']['none']}, a gain of {out['mean']} "
            f"({out['ci95'][0]} to {out['ci95'][1]})") in text
    (n_h, p_h), (n_n, p_n) = got["handed"], got["not_handed"]
    assert (f"handed the right lesson to a sub-agent in {n_h} of {got['sessions']['review']} "
            f"({n_h / got['sessions']['review']:.2f})") in text
    assert f"It passed {p_h} of those {n_h} ({p_h / n_h:.3f}) and {p_n} of the {n_n}" in text
    assert f"({p_n / n_n:.3f})" in text and f"{n_h - p_h} of the {n_h} that handed it over still failed" in text
    n_a, p_a, ids = got["alone"]
    assert f"{n_a} review sessions started none, and {p_a} of those passed (on {', '.join(ids[:-1])} and {ids[-1]})" \
        in text
    assert f"the longest took {round(got['longest'])} seconds" in text
    assert f"cost {got['cost_ratio']:.1f} times one without" in text
    assert f"(${got['usd']['review']:.4f} against ${got['usd']['none']:.4f} a session, from the rows)" in text
    assert f"took {got['time_ratio']:.1f} times as long" in text and f"${r['api_priced_usd']} in all" in text
    assert f"the review passed {got['in_rates']['review']:g} against {got['in_rates']['none']:g} (gain" in text
    assert f"By set, the gain is {got['by_set']['4bg']} on §4bg's 14 tasks and {got['by_set']['457']} on §4bi's 29" \
        in text
    assert got["none_passed"] == ["t43"] and "passed only on t43, in both sessions, where the review passed too" in text
    assert f"at about {got['cost_ratio']:.1f} times a session's cost" in text


def test_the_note_under_4az_quotes_the_rows():
    """§4az's dated note carries §4bj's gain and its out-of-sample gain."""
    got = _from_rows(_result())
    c, out = got["contrast"]["against"], got["split"]["out_of_sample"]
    report = (REPO / "evals" / "REPORT.md").read_text()
    start = report.index("## 4az.")
    note = " ".join(report[start:report.index("\n## ", start + 1)].split())
    assert (f"a gain of {c['mean']} (95% interval {c['ci95'][0]:.2f} to {c['ci95'][1]:.2f}), just under this "
            f"section's bar of 0.25, and {out['mean']} on the 31 tasks") in note


DOCS_QUOTING = ("README.md", "docs/COSTS-AND-KNOBS.md", "docs/GETTING-STARTED.md", "docs/EVALUATION.md",
                "docs/decisions/2026-11-15-review-after-writing-on-by-default.md",
                "docs/decisions/2026-11-15-making-the-review-earn-its-default.md", "src/okl/client.py",
                "src/okl/core.py")


def test_the_docs_quote_the_measured_gain_as_the_rows_give_it():
    """The pre-registered follow-up: every doc that quotes §4bj quotes the rows' gain, the bar inside its interval,
    and, where it gives them, the rows' pass rates, the out-of-sample gain and the cost."""
    got = _from_rows(_result())
    c, out = got["contrast"]["against"], got["split"]["out_of_sample"]
    # The figures rounded so that they misread (0.27 - 0.02 = 0.25, the bar) or rounded twice ($0.86, 8.6
    # times, from the summary's 0.855 and 0.099): the first draft's, which the review of #478 caught.
    stale = ("a gain of 0.24,", "a gain of 0.24 ", "gained 0.24 ", "passed 0.27 ", "0.15 on the 31", "$0.86",
             "8.6 times", "the gain was 0.15")
    for doc in DOCS_QUOTING:
        flat = " ".join((REPO / doc).read_text().split())
        assert f"{c['mean']} over no review" in flat or f"a gain of {c['mean']}" in flat \
            or f"gained {c['mean']} over none" in flat, doc
        assert not [w for w in stale if w in flat], doc
    for doc in ("README.md", "docs/COSTS-AND-KNOBS.md"):
        flat = " ".join((REPO / doc).read_text().split())
        assert (f"passed {got['pass_rate']['review']} of its sessions against {got['pass_rate']['none']}" in flat
                and f"a gain of {c['mean']} (95% interval {c['ci95'][0]:.2f} to {c['ci95'][1]:.2f})" in flat
                and "with an interval that includes it" in flat and RESULT in flat), doc
        assert f"{out['mean']} on the 31" in flat or f"the gain was {out['mean']}" in flat, doc
        assert f"${got['usd']['review']:.2f} API-priced" in flat and f"${got['usd']['none']:.2f}" in flat, doc
        assert f"about {got['cost_ratio']:.1f} times the cost" in flat or doc.endswith("KNOBS.md"), doc
    for doc in ("docs/GETTING-STARTED.md", "docs/decisions/2026-11-15-review-after-writing-on-by-default.md"):
        flat = " ".join((REPO / doc).read_text().split())
        assert f"about {got['cost_ratio']:.1f} times" in flat and f"{out['mean']}" in flat, doc
        assert f"passed {got['pass_rate']['review']} of its sessions against {got['pass_rate']['none']}" in flat, doc
    flat = lambda doc: " ".join((REPO / doc).read_text().split())  # noqa: E731
    record = flat("docs/decisions/2026-11-15-review-after-writing-on-by-default.md")
    assert f"reached a sub-agent in {got['handed'][0]} of {got['sessions']['review']}" in record
    assert f"cost ${got['usd']['review']:.2f} against ${got['usd']['none']:.2f}" in record
    plan = flat("docs/decisions/2026-11-15-making-the-review-earn-its-default.md")
    assert f"{got['pass_rate']['review']} against {got['pass_rate']['none']} with no review" in plan
    assert f"and {out['mean']} where the lesson came before the change" in plan
    assert f"and {out['mean']} where the lesson came before the change" in flat("docs/EVALUATION.md")
    readme = flat("README.md")
    assert (f"a median of {round(got['secs']['review'])} seconds, against ${got['usd']['none']:.2f} and "
            f"{round(got['secs']['none'])} seconds with no review") in readme


def _graded_copy(tmp_path, monkeypatch, g):
    """One task's review and lesson file in a made-up BUILT, and a manifest recording them."""
    import hashlib
    built, manifest = tmp_path / "built", tmp_path / "review-graded-4bj.json"
    here = built / "t01"
    (here / "lessons").mkdir(parents=True)
    (here / "REVIEW.md").write_text("### Every lesson in scope (1), one line each\n- [L1] one\n")
    (here / "lessons" / "L1.md").write_text("the lesson as recorded")
    row = {"id": "t01", "review_sha256": hashlib.sha256((here / "REVIEW.md").read_bytes()).hexdigest(),
           "lessons_sha256": g.lessons_sha(here)}
    manifest.write_text(json.dumps({"store": {}, "tasks": [row]}))
    for name, value in (("BUILT", built), ("MANIFEST", manifest), ("_CHECKED", set())):
        monkeypatch.setattr(g, name, value)
    return here


def test_every_reader_of_the_graded_reviews_refuses_a_copy_the_manifest_does_not_record(tmp_path, monkeypatch, capsys):
    """#497's pre-filter read the reviews with no check and, on 2026-11-20, read a copy a build had rewritten
    the night before (#542). Every harness now reads them through review_graded.built, which exits 2 unless
    the review and lesson files are the ones the manifest records."""
    lf = _load("lesson_finding")
    here, task = _graded_copy(tmp_path, monkeypatch, lf.g), {"id": "t01"}
    assert lf.lessons_section(task).startswith("### Every lesson")
    assert lf.lesson_text(task, "L1") == "the lesson as recorded"
    elsewhere = _graded_copy(tmp_path / "elsewhere", monkeypatch, lf.g)
    monkeypatch.setattr(lf.g, "_CHECKED", {(str(tmp_path / "built"), "t01")})     # checked in the first folder only
    (elsewhere / "REVIEW.md").write_text("rewritten\n")
    with pytest.raises(SystemExit):                                     # a pass there is no pass here
        lf.lessons_section(task)
    capsys.readouterr()
    for path, text in (("REVIEW.md", "### Every lesson in scope (0), one line each\n"),
                       ("lessons/L1.md", "the lesson as a later build wrote it")):
        _graded_copy(tmp_path / path.replace("/", "-"), monkeypatch, lf.g)       # a fresh copy, as recorded
        (lf.g.BUILT / "t01" / path).write_text(text)                               # then one file rewritten
        for read in (lambda: lf.lessons_section(task), lambda: lf.lesson_text(task, "L1")):
            monkeypatch.setattr(lf.g, "_CHECKED", set())
            with pytest.raises(SystemExit) as e:
                read()
            assert e.value.code == 2, path
            assert "refused: t01: built review differs from the manifest" in capsys.readouterr().err, path
    import shutil
    shutil.rmtree(_graded_copy(tmp_path / "no-lessons", monkeypatch, lf.g) / "lessons")     # a half-built folder
    with pytest.raises(SystemExit) as e:
        lf.lessons_section(task)
    assert e.value.code == 2 and "refused: t01: not built" in capsys.readouterr().err
    monkeypatch.setattr(lf.g, "_CHECKED", set())
    monkeypatch.setattr(lf.g, "MANIFEST", tmp_path / "no-manifest.json")
    with pytest.raises(SystemExit) as e:
        lf.lessons_section(task)
    assert e.value.code == 2 and "no manifest" in capsys.readouterr().err
    assert here.exists()


def test_a_build_without_write_installs_only_a_rendering_the_manifest_records(tmp_path, monkeypatch):
    """`build` rendered straight into BUILT, so a run without --write on 2026-11-19 replaced the recorded
    reviews with a later okl's wording (#542). It now renders aside and, without --write, installs a
    rendering only where it is the one the manifest records: one that differs never replaces what is there."""
    here = _graded_copy(tmp_path, monkeypatch, graded)
    # A later okl's rendering of the same task, made the way `build` makes one, with what it reads stubbed.
    for mod, name, stub in ((graded, "as_they_stood", lambda snapshot, db, task: {}),
                            (graded.o, "git", lambda *args: ""),
                            (graded.dr, "changed_files", lambda diff: ["a.py"]),
                            (graded.dr, "review_text", lambda task, db, files, interests=None: "### Every lesson in scope (0), one line each\n"),
                            (graded.dr, "full_text", lambda db: {"L1": "the lesson as a later build wrote it"})):
        monkeypatch.setattr(mod, name, stub)
    side = tmp_path / "side"
    later = graded.build_one({"id": "t01", "set": "4bg", "lesson": "L1", "base": "b", "frozen": "f"}, side / "store.db", side)
    staged = side / "built" / "t01"
    assert (staged / "REVIEW.md").exists()                                             # rendered aside...
    assert (here / "REVIEW.md").read_text().startswith("### Every lesson in scope (1)")  # ...not over the copy
    was = graded.recorded()
    assert not graded.install("t01", staged, later, was, write=False)
    assert not graded.install("t01", staged, later, None, write=False)                 # no manifest: nothing
    assert (here / "REVIEW.md").read_text().startswith("### Every lesson in scope (1)")
    assert graded.built_wrong("t01", was) is None                                      # still the recorded copy
    assert graded.install("t01", staged, later, {"t01": later}, write=False)           # one it records: installed
    assert (here / "lessons" / "L1.md").read_text() == "the lesson as a later build wrote it"
    again = _graded_copy(tmp_path / "again", monkeypatch, graded)
    assert graded.install("t01", staged, later, graded.recorded(), write=True)         # --write: installed
    assert (again / "REVIEW.md").read_text().startswith("### Every lesson in scope (0)")


def test_a_build_that_leaves_the_built_folder_unrecorded_exits_2_not_1(tmp_path, monkeypatch, capsys):
    """Exit codes are the CLI's API (lesson n_e7988ff536fb): a build that could not leave BUILT holding the
    reviews the manifest records did not do its job, which is 2 as `built` and the other harnesses' checks give, not 1."""
    here = _graded_copy(tmp_path, monkeypatch, graded)
    monkeypatch.setattr(graded, "REPO", tmp_path)                                  # the paths it names are under it
    row = {"id": "t01", "lessons_listed": 1, "right_listed_at": 1, "right_governs_a_changed_file": False,
           "right_written_later": False, "dropped_citing_the_change": [], "review_sha256": "x", "lessons_sha256": "y"}

    def stub_snapshot(store, snapshot):
        with closing(sqlite3.connect(snapshot)) as con:      # `with` on a connection only commits (lesson unclosed-sqlite-in-test-pr154)
            con.execute("create table node (created_at text)")

    monkeypatch.setattr(graded.sb, "copy_sqlite", stub_snapshot)
    monkeypatch.setattr(graded, "tasks", lambda: [{"id": "t01"}])
    monkeypatch.setattr(graded, "build_one", lambda task, snapshot, side: row)     # a rendering the manifest lacks
    assert graded.build(tmp_path / "store.db", write=False) == 0                   # BUILT is still as recorded
    capsys.readouterr()
    for gone in ((here / "REVIEW.md").unlink, graded.MANIFEST.unlink):
        gone()
        assert graded.build(tmp_path / "store.db", write=False) == 2
        assert "does not hold the reviews the manifest records" in capsys.readouterr().err


def test_no_reader_gets_round_the_check_to_the_built_folder():
    """The three tests above reach two readers; this holds the rest. A reader that goes round `built` to BUILT is
    #542's defect again, and no test of one reader sees another doing it (lesson tq_assertion_cannot_fail:
    reverting pick_prefilter, decoy, the diagnosis or the session to BUILT left every test green)."""
    import inspect
    import re
    import subprocess
    files = subprocess.run(["git", "-C", str(REPO), "ls-files", "evals/*.py"], capture_output=True, text=True,
                           check=True).stdout.split()
    assert {"evals/pick_prefilter.py", "evals/review_graded_diagnose.py", "evals/lesson_finding.py"} <= set(files)
    named = [f for f in files if f != "evals/review_graded.py" and re.search(r"\bBUILT\b", (REPO / f).read_text())]
    assert named == []
    assert "BUILT" not in inspect.getsource(graded.session)


def test_a_run_over_the_graded_reviews_exits_2_on_a_copy_the_manifest_does_not_record(tmp_path, monkeypatch, capsys):
    """lesson_finding.run asks before it spends a call. With every call stubbed away it can start none, so its exit
    code is the guard's alone: 2 on a rewritten review, and 0 on the recorded one, so the guard is not a constant."""
    lf = _load("lesson_finding")
    here = _graded_copy(tmp_path, monkeypatch, lf.g)
    monkeypatch.setattr(lf.g, "tasks", lambda: [{"id": "t01"}])          # the one task the made-up copy holds
    monkeypatch.setattr(lf, "calls", lambda: [])                         # nothing to run: no model is reached
    monkeypatch.setattr(lf, "OUT", tmp_path / "answers" / "lesson-finding.jsonl")
    assert lf.run(None) == 0                                             # the copy as recorded
    capsys.readouterr()
    (here / "REVIEW.md").write_text("### Every lesson in scope (0), one line each\n")
    assert lf.run(None) == 2
    assert "the reviews are not the ones the manifest records" in capsys.readouterr().err


def test_a_worker_never_meets_the_refusal_after_a_run_has_asked(tmp_path, monkeypatch):
    """`built` refuses with a SystemExit, which a worker thread hands to the loop that reads its future: it slips
    past `run`'s `except Exception`, and the pool then finishes every queued session with no loop left to write the
    rows. So a run asks `built_as_recorded` before it starts its workers, and what that finds as recorded `built`
    does not read again; what it finds wrong it does not mark."""
    from concurrent.futures import ThreadPoolExecutor
    here = _graded_copy(tmp_path, monkeypatch, graded)
    monkeypatch.setattr(graded, "tasks", lambda: [{"id": "t01"}])
    (here / "REVIEW.md").write_text("rewritten\n")
    assert graded.built_as_recorded() and not graded._CHECKED          # wrong: nothing marked
    _graded_copy(tmp_path / "again", monkeypatch, graded)
    assert graded.built_as_recorded() == [] and graded._CHECKED        # as recorded: marked
    monkeypatch.setattr(graded, "recorded", lambda: pytest.fail("a worker read the manifest again"))
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(graded.built, "t01").result() == graded.BUILT / "t01"


def test_a_build_without_write_restores_a_damaged_built_folder_from_the_recorded_rendering(tmp_path, monkeypatch):
    """The point of #542's change: where this checkout's store still renders what the manifest records, a plain
    `build` puts a damaged BUILT back. Reverting build's call to install with no manifest rows left every test green."""
    here = _graded_copy(tmp_path, monkeypatch, graded)
    recorded_row = json.loads(graded.MANIFEST.read_text())["tasks"][0]
    (here / "lessons" / "L1.md").write_text("the lesson as a later build wrote it")        # a damaged folder
    monkeypatch.setattr(graded, "REPO", tmp_path)

    def render(task, snapshot, side):                      # the same rendering the manifest records, staged aside
        (side / "built" / "t01" / "lessons").mkdir(parents=True)
        (side / "built" / "t01" / "REVIEW.md").write_text("### Every lesson in scope (1), one line each\n- [L1] one\n")
        (side / "built" / "t01" / "lessons" / "L1.md").write_text("the lesson as recorded")
        return {**recorded_row, "lessons_listed": 1, "right_listed_at": 1, "right_governs_a_changed_file": False,
                "right_written_later": False, "dropped_citing_the_change": []}

    def stub_snapshot(store, snapshot):
        with closing(sqlite3.connect(snapshot)) as con:
            con.execute("create table node (created_at text)")

    monkeypatch.setattr(graded.sb, "copy_sqlite", stub_snapshot)
    monkeypatch.setattr(graded, "tasks", lambda: [{"id": "t01"}])
    monkeypatch.setattr(graded, "build_one", render)
    assert graded.built_wrong("t01", graded.recorded()) is not None                         # damaged before
    assert graded.build(tmp_path / "store.db", write=False) == 0
    assert (here / "lessons" / "L1.md").read_text() == "the lesson as recorded"
    assert graded.built_wrong("t01", graded.recorded()) is None                             # and as recorded after


def test_a_second_build_writes_no_review_file_with_or_without_write(tmp_path, monkeypatch, capsys):
    """Lesson n_967ef9825472: a re-run converges and writes only what is absent or differs. The first build puts a
    damaged BUILT right (or, with --write, installs a new rendering and records it); the second finds each folder
    already holding the rendering and neither removes nor copies one, and the manifest it writes is the same."""
    import hashlib
    here = _graded_copy(tmp_path, monkeypatch, graded)
    recorded_row = json.loads(graded.MANIFEST.read_text())["tasks"][0]
    monkeypatch.setattr(graded, "REPO", tmp_path)
    monkeypatch.setattr(graded, "tasks", lambda: [{"id": "t01"}])
    text = {"REVIEW.md": "### Every lesson in scope (1), one line each\n- [L1] one\n", "L1.md": "the lesson as recorded"}

    def stub_snapshot(store, snapshot):
        with closing(sqlite3.connect(snapshot)) as con:
            con.execute("create table node (created_at text)")

    def render(task, snapshot, side):                      # a rendering staged aside, as build_one stages one
        (side / "built" / "t01" / "lessons").mkdir(parents=True)
        (side / "built" / "t01" / "REVIEW.md").write_text(text["REVIEW.md"])
        (side / "built" / "t01" / "lessons" / "L1.md").write_text(text["L1.md"])
        row = {**recorded_row, "lessons_listed": 1, "right_listed_at": 1, "right_governs_a_changed_file": False,
               "right_written_later": False, "dropped_citing_the_change": []}
        row["review_sha256"] = hashlib.sha256(text["REVIEW.md"].encode()).hexdigest()
        row["lessons_sha256"] = graded.lessons_sha(side / "built" / "t01")
        return row

    def writes(*args, **kwargs):
        raise AssertionError("a second build wrote a review folder")

    monkeypatch.setattr(graded.sb, "copy_sqlite", stub_snapshot)
    monkeypatch.setattr(graded, "build_one", render)
    (here / "lessons" / "L1.md").write_text("damaged")                                       # without --write
    assert graded.build(tmp_path / "store.db", write=False) == 0
    assert (here / "lessons" / "L1.md").read_text() == "the lesson as recorded"
    with monkeypatch.context() as m:
        m.setattr(graded, "shutil", SimpleNamespace(rmtree=writes, copytree=writes))
        assert graded.build(tmp_path / "store.db", write=False) == 0
    text.update({"REVIEW.md": "### Every lesson in scope (0), one line each\n", "L1.md": "a later build's wording"})
    assert graded.build(tmp_path / "store.db", write=False) == 0                             # differs: not installed
    assert (here / "lessons" / "L1.md").read_text() == "the lesson as recorded"
    assert graded.build(tmp_path / "store.db", write=True) == 0                              # with --write
    assert (here / "lessons" / "L1.md").read_text() == "a later build's wording"
    manifest = graded.MANIFEST.read_text()
    with monkeypatch.context() as m:
        m.setattr(graded, "shutil", SimpleNamespace(rmtree=writes, copytree=writes))
        assert graded.build(tmp_path / "store.db", write=True) == 0
    assert graded.MANIFEST.read_text() == manifest
    capsys.readouterr()


def _finding_run(tmp_path, monkeypatch, during_the_first_call):
    """lesson_finding over the made-up copy's one task: its pick and then its check of the right lesson, one call at
    a time, through the real `one` with only the model call stubbed; `during_the_first_call(here)` runs inside the
    first. Returns the module, the copy's folder, and which call each ask was, in order."""
    lf = _load("lesson_finding")
    here = _graded_copy(tmp_path, monkeypatch, lf.g)
    asked = []

    def ask(argv, text, *, model, effort, timeout, cwd):
        asked.append("pick" if '"picked"' in text else "check")
        if len(asked) == 1:
            during_the_first_call(here)
        return {"result": '{"picked": ["L1"]}' if asked[-1] == "pick" else '{"breaks": true}', "models": [model],
                "cost_usd": 0.1}

    monkeypatch.setattr(lf.g, "tasks", lambda: [{"id": "t01", "lesson": "L1"}])
    monkeypatch.setattr(lf, "calls", lambda: [{"id": "t01", "kind": "pick", "variant": "n10", "n": 10},
                                              {"id": "t01", "kind": "check", "variant": "sonnet-ask", "role": "right",
                                               "lesson": "L1"}])
    monkeypatch.setattr(lf, "diff", lambda task, room=0: "+ the change")     # the made-up task has no commits
    monkeypatch.setattr(lf, "full", lambda task: "+ the change")
    monkeypatch.setattr(lf, "seen", lambda task, kind="pick", room=0: {"left_out": [], "defect_whole": True})
    monkeypatch.setattr(lf, "after_parts", lambda task: [("a.py", "")])
    monkeypatch.setattr(lf.sb, "ask", ask)
    monkeypatch.setattr(lf, "WORKERS", 1)
    monkeypatch.setattr(lf, "OUT", tmp_path / "answers" / "lesson-finding.jsonl")
    monkeypatch.setattr(lf.g, "inputs", dict)
    monkeypatch.setattr(lf.run_guard, "start", lambda: type("G", (), {"stamp": staticmethod(lambda o: o)})())
    return lf, here, asked


def _rewrite(here):
    """A later build's wording of the review and of its lesson, as a rebuild in the middle of a run leaves them."""
    (here / "REVIEW.md").write_text("### Every lesson in scope (0), one line each\n")
    (here / "lessons" / "L1.md").write_text("the lesson as a later build wrote it")


def _scored(lf, capsys):
    """The score's exit code and its summary."""
    code = lf.score(False)
    said = capsys.readouterr().out
    return code, json.loads(said[said.index("{"):])


def test_a_run_whose_reviews_change_under_it_exits_2(tmp_path, monkeypatch, capsys):
    """`built` checks a task once per process, so a review rewritten mid-run would be read unchecked (the CodeRabbit
    CLI review of #542's change). Each row carries the hash of the prompt it read, and lesson_finding.run compares
    its rows with the prompts it planned at its start: rows that read two versions of a review are a run that did
    not do its job, 2."""
    lf, _, _ = _finding_run(tmp_path, monkeypatch, _rewrite)
    assert lf.run(None) == 2
    assert "the reviews changed during the run" in capsys.readouterr().err


def test_a_run_whose_reviews_change_under_it_keeps_every_answer_and_neither_a_resume_nor_the_score_counts_one_read_from_the_change(
        tmp_path, monkeypatch, capsys):
    """The review of the follow-ups to #555: the run held its answers in memory and wrote them only if the reviews
    were as it found them at its end, so a crash lost every paid answer and a rejected run threw them away. Each
    row is written as it comes with the hash of the prompt it read, and an answer counts, for a resume and for the
    score, only while that prompt is the one its call is sent now. Here the reviews are damaged mid-run and put
    back: the pick read them as recorded and counts; the check read the damage, is kept, and is asked again."""
    lf, here, asked = _finding_run(tmp_path, monkeypatch, _rewrite)
    recorded = {p: (here / p).read_text() for p in ("REVIEW.md", "lessons/L1.md")}
    assert lf.run(None) == 2
    capsys.readouterr()
    assert [r["kind"] for r in lf.paid.answered(lf.OUT)] == ["pick", "check"]     # both answers kept, as they came
    for p, text in recorded.items():                                         # the reviews put back
        (here / p).write_text(text)
    code, got = _scored(lf, capsys)
    assert code == 2 and got["usable"] is False and (got["calls"], got["of"], got["answers_left_out"]) == (1, 2, 1)
    # The check that read the damaged review was paid for and is kept, beside the figures' cost, not in it: an
    # earlier run's rows for an older prompt are told apart the same way (§4bl's re-run, 2026-12-18).
    assert (got["api_priced_usd"], got["api_priced_usd_read_from_other_prompts"]) == (0.1, 0.1)
    assert lf.run(None) == 0 and asked == ["pick", "check", "check"]         # the resume asks the check again, only
    code, got = _scored(lf, capsys)
    assert code == 0 and got["usable"] is True and (got["calls"], got["of"], got["answers_left_out"]) == (2, 2, 1)
    assert len(lf.paid.lines(lf.OUT)) == 3                                    # the answer left out stays, and its cost
    assert (got["api_priced_usd"], got["api_priced_usd_read_from_other_prompts"]) == (0.2, 0.1)


def test_a_run_whose_review_and_manifest_row_are_both_replaced_under_it_exits_2_and_counts_only_answers_that_read_the_new_review(
        tmp_path, monkeypatch, capsys):
    """The CodeRabbit sweep before 0.21.0: a `build --write` mid-run rewrites a review and its manifest row together,
    so a check of the reviews against the manifest at the end passed, and the run exited 0 with rows from two
    versions. Bound to the prompt it read, each answer counts only while that prompt is the one its call is sent now
    (the review of the follow-ups to #555): the run exits 2, the check, which read the new review, counts, and the
    pick, which read the old one, is kept and asked again."""
    import hashlib

    def rebuilds(here):                                                      # a build --write in the first call
        _rewrite(here)
        row = {"id": "t01", "review_sha256": hashlib.sha256((here / "REVIEW.md").read_bytes()).hexdigest(),
               "lessons_sha256": lf.g.lessons_sha(here)}
        lf.g.MANIFEST.write_text(json.dumps({"store": {}, "tasks": [row]}))

    lf, _, asked = _finding_run(tmp_path, monkeypatch, rebuilds)
    assert lf.run(None) == 2
    assert "the reviews changed during the run" in capsys.readouterr().err
    assert [r["kind"] for r in lf.paid.answered(lf.OUT)] == ["pick", "check"]     # both answers kept
    assert lf.g.built_as_recorded() == []                                    # as the manifest now records
    assert lf.run(None) == 0 and asked == ["pick", "check", "pick"]
    code, got = _scored(lf, capsys)
    assert code == 0 and (got["calls"], got["of"], got["answers_left_out"]) == (2, 2, 1)


def test_an_answer_from_before_rows_carried_their_commit_is_asked_again_and_each_receipt_row_names_its_commit(
        tmp_path, monkeypatch, capsys):
    """#479: a receipt scored after its run shows what the run ran only through each row's own commit, and
    lesson_finding wrote none until 2026-12-18; §4bl's whole-input re-run reused four cut-run pick answers whose
    commit nobody recorded. An answer with no commit answers no call: its call is asked again, and every row the
    receipt counts names the commit it ran at."""
    lf, _, asked = _finding_run(tmp_path, monkeypatch, lambda here: None)
    assert lf.run(None) == 0 and asked == ["pick", "check"]
    rows = lf.paid.lines(lf.OUT)
    assert all(r["okl_commit"] for r in rows)
    lf.OUT.write_text("".join(json.dumps({k: v for k, v in r.items() if k != "okl_commit" or r["kind"] == "check"})
                              + "\n" for r in rows))              # the pick's answer, as the cut run wrote it
    assert lf.run(None) == 0 and asked == ["pick", "check", "pick"]
    counted, _ = lf.counted(lf.planned())
    assert len(counted) == 2 and all(r["okl_commit"] for r in counted)
    code, got = _scored(lf, capsys)
    assert code == 0 and got["run_commits"] == sorted({r["okl_commit"] for r in counted})
    assert got["api_priced_usd"] == 0.2                            # the unstamped answer's cost is not this run's
    assert got["api_priced_usd_beside"] == 0.1                     # but it is reported, beside (the review of #617)
    billed = round(sum(r["usd"] for r in lf.paid.lines(lf.OUT)), 2)
    assert round(got["api_priced_usd"] + got["api_priced_usd_read_from_other_prompts"]
                 + got["api_priced_usd_beside"], 2) == billed


def test_an_answer_stamped_when_its_commit_could_not_be_read_is_a_try_used_whose_cost_counts(
        tmp_path, monkeypatch, capsys):
    """The lesson review of #617: `run_guard.commit()` gives None when HEAD cannot be read, and the reader dropped
    every row with no commit, so a call paid for in that state left the receipt's cost and was asked and paid again
    with nothing to say so. Such a row is a try used: its cost is this run's, and its answer is not counted."""
    lf, _, asked = _finding_run(tmp_path, monkeypatch, lambda here: None)
    assert lf.run(None) == 0 and asked == ["pick", "check"]
    rows = lf.paid.lines(lf.OUT)
    lf.OUT.write_text("".join(json.dumps(r | ({"okl_commit": None} if r["kind"] == "pick" else {})) + "\n"
                              for r in rows))                 # the pick's commit could not be read
    assert lf.run(None) == 0 and asked == ["pick", "check", "pick"]
    code, got = _scored(lf, capsys)
    assert code == 0 and got["usable"] is True and None not in got["run_commits"]
    assert (got["api_priced_usd"], got["calls_with_no_answer"]) == (0.3, {"used_a_try": 1, "in_a_stop": 0})
    assert got["api_priced_usd_beside"] == 0.0


def test_a_call_that_raised_uses_a_try_and_is_not_asked_past_its_tries(tmp_path, monkeypatch):
    """paid_calls writes a call that raised from its planned fields alone, and a planned call carried no commit, so
    `saved` read its row as one from before rows had one: the try was never counted and every resume asked again
    (the CodeRabbit sweep before 0.24.1). Each planned call carries the run's commit, so the row counts as a try."""
    lf, _, asked = _finding_run(tmp_path, monkeypatch, lambda here: None)
    answer = lf.sb.ask

    def ask(argv, text, **kw):
        if '"picked"' not in text:
            asked.append("check raised")
            raise OSError("the CLI could not start")
        return answer(argv, text, **kw)
    monkeypatch.setattr(lf.sb, "ask", ask)
    for _ in range(3):
        lf.run(None)
    assert asked.count("check raised") == lf.TRIES == 2, asked
    raised = [r for r in lf.paid.lines(lf.OUT) if r["kind"] == "check"]
    assert all(r["okl_commit"] and r["unanswered"] for r in raised), raised


def test_a_run_makes_no_call_when_the_commit_cannot_be_read(tmp_path, monkeypatch, capsys):
    """No row a run writes could say what it ran (#479), so it refuses before it pays for any."""
    lf, _, asked = _finding_run(tmp_path, monkeypatch, lambda here: None)
    monkeypatch.setattr(lf.run_guard, "commit", lambda: None)
    assert lf.run(None) == 2 and asked == []
    assert "no call made" in capsys.readouterr().err



def test_every_4bl_table_of_runs_side_by_side_is_the_one_its_receipts_generate():
    """The lesson review of #617: §4bl's table of the cut run against the whole-input re-run was typed from the
    two receipts, and left out that four of the cut run's cells are over 42 tasks, not 43. A table that names its
    receipts in its header row is `lesson_finding.table` of them, as it stands in REPORT."""
    import re
    lf = _load("lesson_finding")
    report = (REPO / "evals" / "REPORT.md").read_text()
    headers = [line for line in report.splitlines() if re.fullmatch(r"\| \|( `lesson-finding-[\d-]+\.json` \|)+", line)]
    assert headers
    for header in headers:
        names = re.findall(r"`(lesson-finding-[\d-]+\.json)`", header)
        got = lf.table([(n, json.loads((REPO / "evals" / "results" / n).read_text())) for n in names])
        assert got in report, f"REPORT's table of {names} is not the one they generate:\n{got}"


def test_a_table_of_a_receipt_scored_before_every_call_answered_says_which_cells_have_no_answer():
    """The CodeRabbit review of #617: `score --receipt` after `run --limit 1` writes a receipt whose groups with no
    answer hold no rate, and the table formatted that as a number and crashed."""
    lf = _load("lesson_finding")
    full = json.loads((REPO / "evals" / "results" / "lesson-finding-20261219-0050.json").read_text())
    part = json.loads(json.dumps(full))
    part["said_breaks"]["haiku-paths decoy"] = {"tasks": 0, "rate": None}
    got = lf.table([("part.json", part), ("full.json", full)])
    assert "| Haiku, listing every path first: right / decoy | 0.558 / no answer (0 tasks) | 0.558 / 0.023 |" in got
