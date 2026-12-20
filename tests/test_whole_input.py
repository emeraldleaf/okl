"""evals/whole_input.py, and that no harness cuts a change, a file or a lesson anywhere else (#572, lesson
no-arbitrary-cap-on-decision-data). Reads committed code and made-up values only."""
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "evals"))
import audit_sample as aus  # noqa: E402
import briefing_arms as ba  # noqa: E402
import drift_mutate as dm  # noqa: E402
import event_replay as er  # noqa: E402
import lesson_finding as lf  # noqa: E402
import pick_fix as pf  # noqa: E402
import pick_pages as pg  # noqa: E402
import pick_prefilter as pp  # noqa: E402
import realwork_adjudicate as radj  # noqa: E402
import realwork_suggest as rs  # noqa: E402
import review_repo as rp  # noqa: E402
import whole_input as wi  # noqa: E402

# A start-slice this long is an input's size and not a hash, a date or the ten best of a list.
LONG = 200
# What a model said back, or an error's words, kept short in the row that records the call: no model reads it.
SAID = re.compile(r"^str\((?:e|\w+\.get\('(?:line|reason|evidence|why|to_author|found|checked)'.*)\)$|stderr.*\.strip\(\)$")
KEEPS_THE_PATCH = "the agent's own patch as the row keeps it, with its whole length beside it, after it was graded whole"
ALLOWED = {
    ("evals/pick_order.py", "full[:DIFF_CHARS]"): "§4bo measures this cut: its old arm and its groups are the cut itself",
    ("evals/pick_order.py", "text[:limit]"): "the same cut, kept for §4bo's old arm alone",
    ("evals/reach_detail.py", "rl.git('diff', f\"{t388['base']}..{t388['commit']}\")[:rl.CUT]"):
        "says whether a file was inside what §4ao's reviewer read, which was cut there",
    ("evals/briefing_arms.py", "f'{path} {body}'.strip()[:CUT]"): "§4am's pre-registered arm: the query is the first 1,500 characters",
    ("evals/explain_search.py", "re.sub('\\\\s+', ' ', ' '.join(lines)).strip()[:CODE_CUT]"):
        "§4at's pre-registered arm C: the query is the first 4,000 characters",
    ("evals/ab_harness.py", "code[:300]"): "an excerpt for the row; the judge refuses code past its window and says so",
    ("evals/review_graded.py", "json.dumps(a)[:600]"): "what a sub-agent was asked, as the row keeps it",
    ("evals/review_model.py", "json.dumps(a)[:600]"): "what a sub-agent was asked, as the row keeps it",
    ("evals/review_repo_detail.py", "m['reason'][:420]"): "printed for a person; the receipt holds it whole",
    **{(f"evals/{f}.py", "patch[:20000]"): KEEPS_THE_PATCH for f in (
        "outcome_replay", "replay_list", "replay_one", "replay_turn", "replay_turn_look", "review_e2e", "review_graded")},
}


def _number(node: ast.expr, known: dict[str, int]) -> int | None:
    """A slice bound's value: written out, or a name this repo gives a number to."""
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
    if name:
        return known.get(name)
    try:
        got = eval(compile(ast.Expression(node), "bound", "eval"), {"__builtins__": {}}, {})  # noqa: S307 - the repo's own code, arithmetic only
    except Exception:  # noqa: BLE001 - not a constant
        return None
    return got if type(got) is int else None


def _numbers(tree: ast.AST) -> dict[str, int]:
    """Every name the code gives a number, with its largest: a constant, one of a tuple, or a parameter's default."""
    given: list[tuple[str, ast.expr]] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                both = isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple)
                given += [(a.id, b) for a, b in (zip(t.elts, n.value.elts, strict=False) if both else [(t, n.value)])
                          if isinstance(a, ast.Name)]
        elif isinstance(n, ast.AnnAssign) and n.value and isinstance(n.target, ast.Name):
            given.append((n.target.id, n.value))
        elif isinstance(n, ast.FunctionDef | ast.Lambda):
            at = [*n.args.posonlyargs, *n.args.args]
            given += [(a.arg, d) for a, d in zip(at[len(at) - len(n.args.defaults):], n.args.defaults, strict=True)]
            given += [(a.arg, d) for a, d in zip(n.args.kwonlyargs, n.args.kw_defaults, strict=True) if d]
    out: dict[str, int] = {}
    for name, node in given:
        got = _number(node, {})
        if got is not None:
            out[name] = max(got, out.get(name, got))
    return out


def _cutters(tree: ast.AST) -> set[int]:
    """The slices of a function that is given a text and a size and keeps the text's start: `_cut(text, limit)`."""
    out = set()
    for f in ast.walk(tree):
        if isinstance(f, ast.FunctionDef):
            kinds = {a.arg: ast.unparse(a.annotation) for a in [*f.args.args, *f.args.kwonlyargs] if a.annotation}
            out |= {id(s) for s in ast.walk(f) if isinstance(s, ast.Subscript) and isinstance(s.slice, ast.Slice)
                    and isinstance(s.value, ast.Name) and isinstance(s.slice.upper, ast.Name)
                    and kinds.get(s.value.id) == "str" and kinds.get(s.slice.upper.id) == "int"}
    return out


def cuts(source: str, elsewhere: dict[str, int]) -> list[str]:
    """Each place `source` keeps only the start of something, `LONG` or more of it."""
    tree = ast.parse(source)
    known, cutters = {**elsewhere, **_numbers(tree)}, _cutters(tree)
    out = []
    for s in ast.walk(tree):
        if isinstance(s, ast.Constant) and isinstance(s.value, str) and re.search(r"\bhead\s+-c\s*\S", s.value):
            out.append("head -c")
        if not (isinstance(s, ast.Subscript) and isinstance(s.slice, ast.Slice) and s.slice.upper):
            continue
        start = s.slice.lower is None or (isinstance(s.slice.lower, ast.Constant) and s.slice.lower.value == 0)
        if start and ((_number(s.slice.upper, known) or 0) >= LONG or id(s) in cutters) and not SAID.search(ast.unparse(s.value)):
            out.append(ast.unparse(s))
    return out


def _harnesses() -> dict[str, str]:
    """Every committed eval script that can send something to a model: not the copies kept beside a receipt."""
    names = subprocess.run(["git", "ls-files", "--", "evals"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split("\n")
    return {n: (REPO / n).read_text() for n in names if n.endswith((".py", ".sh")) and not n.startswith("evals/results/")}


def test_no_harness_cuts_its_input_outside_the_shared_helper():
    """A cut at a number of a harness's own hid the file with the defect on 11 of 43 graded tasks (#533)."""
    # (the rooms themselves: test_no_harness_gives_a_part_a_room_of_its_own)
    code = _harnesses()
    elsewhere: dict[str, int] = {}
    for n, text in code.items():
        for name, got in (_numbers(ast.parse(text)) if n.endswith(".py") else {}).items():
            if name.isupper():      # a constant another script can import: `rl.CUT`
                elsewhere[name] = max(got, elsewhere.get(name, got))
    found = {(n, c) for n, text in code.items() if n.endswith(".py") for c in cuts(text, elsewhere)}
    found |= {(n, "head -c") for n, text in code.items() if n.endswith(".sh") and re.search(r"\bhead\s+-c", text)}
    assert "evals/lesson_finding.py" in code and "evals/whole_input.py" in code
    assert found - set(ALLOWED) == set(), "give a model its input through evals/whole_input.py, or add the line to ALLOWED with why"
    assert set(ALLOWED) - found == set(), "an allowed cut is gone: take it off the list"


@pytest.mark.parametrize("code, seen", [
    ("x = diff[:60000]", ["diff[:60000]"]),
    ("x = diff[0:60_000]", ["diff[0:60000]"]),
    ("CUT = 60_000\nx = diff[:CUT]", ["diff[:CUT]"]),
    ("BATCH, CUT = 20, 60_000\nx = diff[:CUT] + items[:BATCH]", ["diff[:CUT]"]),
    ("x = diff[:rl.CUT]", ["diff[:rl.CUT]"]),                        # another script's constant
    ("x = f'body: {body[:600]}'", ["body[:600]"]),                  # a lesson's body, the cut in four harnesses
    ("x = str(lesson['fix'])[:600]", ["str(lesson['fix'])[:600]"]),
    ("def cut(t: str, limit: int) -> str:\n    return t[:limit]", ["t[:limit]"]),
    ("def cut(t, limit=4000):\n    return t[:limit]", ["t[:limit]"]),
    ("x = diff[:60 * 1000]", ["diff[:60 * 1000]"]),
    ("run('git diff | head -c 60000')", ["head -c"]),
    ("x = sha[:12] + ids[:K] + said[-600:]", []),
    ("x = str(item.get('why') or '')[:300] + str(e)[:200] + r.stderr.strip()[:200]", []),
])
def test_the_check_sees_the_ways_a_harness_has_cut_its_input(code, seen):
    """Each way one of the fifteen did it is caught, and a short hash, a top-K list or a kept reply is not."""
    assert cuts(code, {"CUT": 60_000}) == seen


DOC, SRC, TEST = (f"diff --git a/{p} b/{p}\n+{'x' * n}\n" for p, n in (("docs/a.md", 40), ("src/a.py", 200), ("tests/t.py", 20)))
CONTEXT_RECEIPT = REPO / "evals" / "results" / "check-context-20261220.json"


def test_the_room_is_the_measured_context_less_the_answer_at_the_fewest_characters_a_token():
    """The three rooms before assumed four characters a token and a 200,000-token context; claude -p reported
    1,000,000 tokens and #413's code ran 2.11 to 2.70 characters a token. Each figure the room is made of is the
    committed receipt's, so a new measurement moves the room or fails here (lesson check-room-set-by-context)."""
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", "--", str(CONTEXT_RECEIPT.relative_to(REPO))],
                             capture_output=True, text=True)
    assert tracked.returncode == 0, "the receipt the room is made of is not committed"     # audits read the repo
    calls = json.loads(CONTEXT_RECEIPT.read_text())["calls"]
    assert len(calls) == 6 and not any(c["error"] for c in calls)
    assert {c["model"] for c in calls} == {"claude-sonnet-5-5", "claude-haiku-5-5"}
    assert {c["context_window"] for c in calls} == {wi.CONTEXT_TOKENS}
    assert {c["max_output_tokens"] for c in calls} == {wi.ANSWER_TOKENS}
    assert max(c["input_tokens"] for c in calls if c["prompt"] == "tiny") == wi.OVERHEAD_TOKENS
    tiny = {c["model"]: c["input_tokens"] for c in calls if c["prompt"] == "tiny"}
    same = {c["model"]: c["input_tokens"] - tiny[c["model"]] for c in calls if c["prompt"] == "prometheus/prometheus"}
    assert len(same) == 2 and len(set(same.values())) == 1          # one tokenizer: the same file, the same count
    assert min(c["chars_per_token"] for c in calls if "chars_per_token" in c) == wi.CHARS_PER_TOKEN
    assert wi.ROOM == int((wi.CONTEXT_TOKENS - wi.ANSWER_TOKENS - wi.OVERHEAD_TOKENS) * wi.CHARS_PER_TOKEN) == 1_833_832
    assert wi.VERSION != "code-first-whole-files-1"            # every saved answer read through the three rooms says so


def test_a_prompts_parts_share_what_its_own_words_leave_of_the_room():
    """A part with a room of its own left out a commented file in 142 of #413's 498 commits while the prompt had
    room to spare (REPORT §4bx). The room is what is left once the prompt's words and its whole parts are counted."""
    assert wi.room() == wi.ROOM and wi.room("abc", "de") == wi.ROOM - 5 and wi.room("x" * (wi.ROOM + 1)) == 0


def test_the_arms_of_one_comparison_share_the_room_their_longest_prompt_leaves():
    """A page of lessons and the whole list, or a check of one lesson and of a decoy, are shown one change: each
    fitted to its own room would show the shorter prompt more of it (CodeRabbit, on the one-room change)."""
    assert wi.shared(["ab", "abcd", ""]) == wi.room("abcd") == wi.ROOM - 4
    assert wi.shared([]) == wi.ROOM


def test_a_checks_change_and_files_share_one_room_the_change_first():
    """The files after the change get what the change leaves, not a room of their own: with room for the whole
    change and one file, the change goes in whole and the larger file is left out and named."""
    after = [("src/a.py", "a" * 90), ("tests/t.py", "t")]
    whole = len(SRC + TEST + DOC)
    assert wi.check(DOC + SRC + TEST, after, 10_000) == (SRC + TEST + DOC, "--- src/a.py\n" + "a" * 90 + "\n--- tests/t.py\nt\n", [], [])
    diff, files, left, gone = wi.check(DOC + SRC + TEST, after, whole + 20)
    assert (diff, left, gone) == (SRC + TEST + DOC, [], ["src/a.py"])
    assert files == "--- tests/t.py\nt\n\n[left out for room, not shown: src/a.py]\n"
    diff, files, left, gone = wi.check(DOC + SRC + TEST, after, len(TEST + DOC))     # a change that fills the room
    assert left == ["src/a.py"] and gone == ["src/a.py", "tests/t.py"]


def test_a_receipt_says_what_context_the_calls_had_and_how_long_their_prompts_were():
    """Longer prompts read worse, so a receipt can read answers by prompt length; and a model that had less context
    than the room assumes is counted, never assumed away. The context that counts is the prompt's reader's, the
    model with the most input tokens; a call whose reader reported none, though a background model did, or a row
    from before the calls said either, counts as reporting none (the push review of #626 found such a row counted
    nowhere)."""
    rows = [{"context_window": {"claude-sonnet-5-5": 1_000_000, "claude-haiku-5-5": 1_000_000},
             "input_tokens": {"claude-sonnet-5-5": 150_000, "claude-haiku-5-5": 300}},
            {"context_window": {"claude-opus-5-5": 200_000}, "input_tokens": {"claude-opus-5-5": 90_000}},
            {"context_window": {"claude-sonnet-5-5": None}, "input_tokens": {"claude-sonnet-5-5": 2_000}},
            {"context_window": {"claude-sonnet-5-5": None, "claude-haiku-5-5": 1_000_000},
             "input_tokens": {"claude-sonnet-5-5": 50_000, "claude-haiku-5-5": 300}},
            {"id": "an old row"}]
    got = wi.context_of(rows)
    assert got["windows_reported"] == {200_000: 1, 1_000_000: 1} and got["calls_below_the_context_assumed"] == 1
    assert got["calls_that_report_none"] == 3
    assert got["input_tokens"] == {"n": 4, "median": 70_000, "p90": 90_000, "max": 150_000}
    assert got["room_chars"] == wi.ROOM and wi.context_of([])["input_tokens"] == {"n": 0}


FITS = ("change", "files", "history", "fit", "check")


def rooms_of_their_own(source: str, elsewhere: dict[str, int]) -> list[str]:
    """Each call that fits a part to a room given as a number: written out, or a name the code gives a number."""
    tree = ast.parse(source)
    known = {**elsewhere, **_numbers(tree)}
    out = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "wi" and n.func.attr in FITS):
            at = 2 if n.func.attr == "check" else 1                 # check(diff, after, room); the rest (x, room)
            room = n.args[at] if len(n.args) > at else next((k.value for k in n.keywords if k.arg == "room"), None)
            either = [room.body, room.orelse] if isinstance(room, ast.IfExp) else [room]
            if room is not None and any(_number(r, known) is not None for r in either):
                out.append(ast.unparse(n))
    return out


def test_no_harness_gives_a_part_a_room_of_its_own():
    """Three rooms of 300,000, 160,000 and 120,000 characters were set by a guess at the context, and the files after
    a change, in theirs, left out the commented file in 142 of 498 commits (REPORT §4bx). Every harness fits a part to
    `wi.room(...)`, what the prompt's other text leaves of the one room, or to a room handed to it."""
    code = _harnesses()
    elsewhere: dict[str, int] = {}
    for n, text in code.items():
        for name, got in (_numbers(ast.parse(text)) if n.endswith(".py") else {}).items():
            if name.isupper():      # a constant another script can import: `wi.PICK_ROOM` was one
                elsewhere[name] = max(got, elsewhere.get(name, got))
    found = {n: rooms_of_their_own(text, elsewhere) for n, text in code.items() if n.endswith(".py")}
    assert {n: f for n, f in found.items() if f} == {}
    assert rooms_of_their_own("x = wi.change(diff, 160_000)\nROOM = 5\ny = wi.files(p, ROOM)\nz = wi.check(d, a, room=9)", {}) == [
        "wi.change(diff, 160000)", "wi.files(p, ROOM)", "wi.check(d, a, room=9)"]
    assert rooms_of_their_own("x = wi.change(d, wi.DIFF_ROOM if check else wi.PICK_ROOM)", {"PICK_ROOM": 300_000}) == [
        "wi.change(d, wi.DIFF_ROOM if check else wi.PICK_ROOM)"]                    # lesson_finding's, before
    assert rooms_of_their_own("x = wi.change(diff, wi.room(rest))\ny = wi.files(p, room)", {}) == []


def test_a_change_goes_in_code_first_with_every_file_whole_or_named_and_never_cut():
    """The docs come last, the large file is left out whole, and the small one after it still goes in."""
    assert wi.change(DOC + SRC + TEST, 10_000) == (SRC + TEST + DOC, [])
    text, left = wi.change(DOC + SRC + TEST, len(TEST) + len(DOC))
    assert text == TEST + DOC + "\n[left out for room, not shown: src/a.py]\n" and left == ["src/a.py"]
    assert wi.change("", 10) == ("", [])


def _part(path, body):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x\n+{body}\n"


def test_code_in_another_language_goes_in_before_the_docs_a_cut_would_keep_instead():
    """okl's order knew okl's layout only, so tokio's .rs and prometheus's .go ranked as prose, and git's path order
    let CHANGELOG and docs take the room (#413: a commented file left out in 146 of 498 reviewed commits)."""
    log, guide = _part("CHANGELOG.md", "c" * 50), _part("docs/guide.md", "g" * 50)
    rust, go = _part("tokio/src/io/read_line.rs", "r" * 50), _part("tsdb/head.go", "h" * 50)
    text, left = wi.change(log + guide + rust + go, len(rust) + len(go))
    assert text.startswith(rust + go) and left == ["CHANGELOG.md", "docs/guide.md"]
    assert [wi.rank(p) for p in ("web/app.tsx", "lib/x.rb", "Makefile", "build/Dockerfile", "README.md")] == [0, 0, 0, 0, 1]


def test_a_text_file_in_a_docs_folder_is_prose_and_okls_text_receipts_stay_last():
    """django writes its documentation as .txt files under docs/, and they ranked with the receipts and drawings,
    after every other change (#413, REPORT §4bx). okl's own .txt files are receipts and data, and stay where they were."""
    assert [wi.rank(p) for p in ("docs/ref/models/fields.txt", "docs/releases/6.0.txt", "doc/notes.txt",
                                 "pkg/docs/guide.txt")] == [1, 1, 1, 1]
    assert [wi.rank(p) for p in ("evals/results/admission-grid-20261024.txt", "evals/rule_mutate_control.txt",
                                 "examples/python-fastapi/receipts/rate_limiter/arms.txt",
                                 "src/okl/scaffold/registries/tombstones.txt", "docs/arch/overview.svg",
                                 "mydocs/x.txt")] == [2, 2, 2, 2, 2, 2]


# CODE before #413 named code for okl's layout only; every path in okl's history still ranks by it, but these. No
# stored eval input held a change to them when the rule changed (a one-time search of every input, 2026-12-20, for
# the two PRs and six commits that touched them). VERSION 2 (one measured room) also ranks a .txt file in a docs
# folder as prose, and okl's history holds none. Another path moving means a prompt okl's evals have built may
# change: bump whole_input.VERSION, or search the saved inputs for the path first and add it here.
OKL_CODE_BEFORE = re.compile(r"(?:^(?:src|tests|ci|hooks|gates|\.github|\.claude)/)|(?:\.(?:py|sh|toml|ya?ml|cfg)$)")
MOVED_ON_PURPOSE = {"examples/dotnet-minimal-api/src/Program.cs", "examples/dotnet-minimal-api/src/Store.cs",
                    "examples/dotnet-minimal-api/tests/ApiTests.cs"}


def test_no_path_in_okls_history_moves_in_the_order_but_those_checked():
    """VERSION says what a saved answer was read through, so a rule change that moves one of okl's paths would change
    prompts its evals have built under the same version. Every path a commit reachable from here ever touched is read,
    not only those tracked now: an eval builds its prompts from past changes (CI checks out the whole history). The
    language rule moves none but three .cs files; a new one fails here before a run reads it."""
    def before(p):
        return 2 if wi.DRAWN.search(p) else 0 if OKL_CODE_BEFORE.search(p) else 1
    def git(*args):
        return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout.split("\n")
    paths = set(git("log", "--name-only", "--format=", "HEAD")) | set(git("ls-files"))
    assert len(paths) > 1000, "the history is shallow: this reads too few paths to say anything"
    assert {p for p in paths if p and wi.rank(p) != before(p)} == MOVED_ON_PURPOSE


def test_files_after_a_change_follow_the_same_order_and_rule():
    """Each with its path above it."""
    parts = [("README.md", "r"), ("src/a.py", "a"), ("src/b.py", "b" * 90)]
    assert wi.files(parts, 100) == ("--- src/a.py\na\n--- README.md\nr\n\n[left out for room, not shown: src/b.py]\n", ["src/b.py"])


def test_a_history_keeps_its_order_and_its_commits_whole():
    """`git log -p` is read in time order, so a commit is never moved; one with no room is named by its line."""
    one, two, three = (f"commit {h * 7} {h}\n\ndiff --git a/{h} b/{h}\n+{h * n}\n" for h, n in (("a", 5), ("b", 200), ("c", 5)))
    assert wi.history(one + two + three, 1000) == (one + two + three, [])
    assert wi.history(one + two + three, 150) == (one + three + "\n[left out for room, not shown: commit bbbbbbb b]\n", ["commit bbbbbbb b"])


def test_pieces_lose_nothing_and_break_at_a_line_where_they_can():
    """For an encoder: each piece fits its window, and together they are the text."""
    text = "one\ntwo\n" + "x" * 25 + "\nend"
    got = wi.pieces(text, 10)
    assert "".join(got) == text and max(map(len, got)) <= 10 and got[0] == "one\ntwo\n"
    assert wi.pieces("", 10) == [""] and wi.pieces("short", 10) == ["short"]


def test_a_harness_that_keeps_answers_says_what_they_were_read_through():
    """One whose rows hold no hash of the whole prompt writes the input's version in them and refuses to add to
    answers read through another; nothing else would stop a resume from mixing the two."""
    builds = {n: t for n, t in _harnesses().items() if n != "evals/whole_input.py" and re.search(r"\bwi\.(?:change|files|history)\(", t)}
    once = {"evals/drift_replay.py": "a judge run writes a receipt of its own, with the version, and never resumes one",
            "evals/public_repeats.py": "calls no model: its dry run keeps no answer, writes a receipt of its own with the "
                                       "version, and never resumes one"}
    unsaid = [n for n, t in builds.items() if "prompt_sha256" not in t and not ("wi.VERSION" in t and ("wi.same_input(" in t or n in once))]
    assert len(builds) >= 8 and unsaid == []


def test_a_run_never_adds_to_answers_read_through_another_input(capsys):
    """The file would hold answers to two questions and say neither; with none saved, or all of them this
    input's, the run goes on."""
    now, before = {"input": wi.VERSION}, {"id": "t1"}
    wi.same_input([], "rows.jsonl")
    wi.same_input([now, now], "rows.jsonl")
    for rows in ([before], [now, before], [{"input": "an-older-version"}]):
        with pytest.raises(SystemExit) as stopped:
            wi.same_input(rows, "rows.jsonl")
        assert stopped.value.code == 2 and "refused: rows.jsonl holds answers read through another input" in capsys.readouterr().err
    assert wi.read_through([now, before]) == sorted([wi.VERSION, wi.BEFORE])


def test_screens_of_another_input_are_never_scored_with_newly_prepared_changes(tmp_path, monkeypatch):
    """With every pooled lesson already screened there is nothing to ask, and the old verdicts would have been
    scored beside descriptions read through a new input (CodeRabbit's review of #572's branch)."""
    prepared = {"half": "dev", "pr": 1, "instrument": pf.INSTRUMENT, "input": wi.VERSION, "files": [], "sentences": [],
                "pick": ["L1"], "chunk": [], "desc": [], "anchor": []}
    screened = {"half": "dev", "pr": 1, "lesson": "L1", "instrument": pf.INSTRUMENT, "bears": True}
    monkeypatch.setattr(pf, "PREP", tmp_path / "prep.jsonl")
    monkeypatch.setattr(pf, "SCREEN", tmp_path / "screen.jsonl")
    monkeypatch.setattr(pf, "cases", lambda: [("dev", {"pr": 1}, {"L1"})])
    monkeypatch.setattr(pf.es, "store_for", lambda half, task, side: side)
    monkeypatch.setattr(pf.dr, "full_text", lambda db: {"L1": "the lesson"})
    monkeypatch.setattr(pf, "run_parallel", lambda todo, fn, sink: 0 if not todo else pytest.fail("nothing is left to ask"))
    pf.PREP.write_text(json.dumps(prepared) + "\n")
    pf.SCREEN.write_text(json.dumps(screened) + "\n")
    with pytest.raises(SystemExit) as stopped:
        pf.screen()
    assert stopped.value.code == 2
    pf.SCREEN.write_text(json.dumps({**screened, "input": wi.VERSION}) + "\n")
    assert pf.screen() == 0


def test_a_receipt_names_the_input_of_the_key_and_the_judge_and_not_only_the_reviews(tmp_path, monkeypatch):
    """A complete key is never added to, so nothing refuses one read through another input, and the receipt named
    the first pass's input alone over it (CodeRabbit's review of #572's branch)."""
    monkeypatch.setattr(rp.W, "home", tmp_path)
    monkeypatch.setattr(rp.ra, "load_answers", lambda: {(388, 0, "L1"): {"pr": 388}})
    for name in (rp.STATES, rp.FIRST, rp.SETTLED, rp.VERDICTS):
        (tmp_path / name).write_text(json.dumps({"pr": 1, "lesson": "L1", "input": wi.VERSION}) + "\n")
    (tmp_path / rp.LABELS).write_text(json.dumps({"pr": 1, "lesson": "L1"}) + "\n")
    got = rp.inputs_read()
    assert got.pop(rp.LABELS) == got.pop("4ap first pass, for the ledger") == [wi.BEFORE]
    assert got == {name: [wi.VERSION] for name in (rp.STATES, rp.FIRST, rp.SETTLED, rp.VERDICTS)}


def test_the_prefilter_reports_its_arms_and_not_what_a_row_says_of_its_input(monkeypatch, capsys):
    """It took every key of a row it did not know for an arm, so the files left out stopped the report after every
    task had run (CodeRabbit's review of #572's branch)."""
    monkeypatch.setattr(pp.semantic, "load_model", object)
    monkeypatch.setattr(pp, "embed", lambda model, texts: [[float("retry" in t), 1.0] for t in texts])
    monkeypatch.setattr(pp.lf, "diff", lambda task, room=10: wi.change(pp.lf.full(task), room)[0])  # a prompt's room: the file left out (#613)
    monkeypatch.setattr(pp.lf, "tasks", lambda: [{"id": "t1", "lesson": "L2", "fix_files": ["src/a.py"]}])
    monkeypatch.setattr(pp, "listed", lambda task: (["L1", "L2"], {"L1"}, {"L1": "a sheet", "L2": "a retry needs a deadline"}))
    monkeypatch.setattr(pp.lf, "full", lambda task: SRC + "+retry until the deadline\n")
    monkeypatch.setattr(sys, "argv", ["pick_prefilter.py"])
    assert pp.main() == 0
    printed = [line.split() for line in capsys.readouterr().out.splitlines()]
    arms = {line[0]: float(line[-1]) for line in printed if line and line[0].split("+")[0] in pp.ARMS}
    assert arms == {"words": 1, "words+governing": 2, "meaning": 1, "meaning+governing": 2, "fused": 1, "fused+governing": 2}


def test_a_changed_file_is_left_out_only_when_it_was_deleted_or_is_not_text(monkeypatch):
    """Any failure to read one was taken for a deletion, so a file git could not read left the prompt and no one
    was told (CodeRabbit's review of #572's branch)."""
    gone = subprocess.CalledProcessError(128, "git show")
    texts = {"src/a.py": "a = 1", "docs/i.png": UnicodeDecodeError("utf-8", b"x", 0, 1, "an image"), "src/b.py": gone}

    def git(*args):
        if args[0] == "ls-tree":
            return "\0".join(there) + "\0"
        got = texts[args[1].split(":", 1)[1]]
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(lf.g.o, "git", git)
    monkeypatch.setattr(lf, "full", lambda task: "".join(f"diff --git a/{p} b/{p}\n" for p in texts))
    there = ["src/a.py", "docs/i.png"]                          # src/b.py was deleted
    assert lf.after_parts({"frozen": "f"}) == [("src/a.py", "a = 1")]
    there = list(texts)                                         # it is there, and git failed on it
    with pytest.raises(subprocess.CalledProcessError):
        lf.after_parts({"frozen": "f"})


def test_a_row_says_whether_a_file_holding_the_defect_went_in_whole(monkeypatch):
    """What #533 found by hand, asked of every call: in whole, left out, or not a file the change has."""
    monkeypatch.setattr(lf, "full", lambda task: DOC + SRC + TEST)
    monkeypatch.setattr(lf, "after_parts", lambda task: [("src/a.py", "a" * 90), ("tests/t.py", "t")])
    task = {"fix_files": ["src/a.py"]}
    assert lf.seen(task) == {"left_out": [], "defect_whole": True} and lf.diff(task) == SRC + TEST + DOC
    assert lf.seen(task, room=len(TEST) + len(DOC)) == {"left_out": ["src/a.py"], "defect_whole": False}
    assert lf.seen({"fix_files": ["src/other.py"]})["defect_whole"] is None
    # A check's files share the room with its change: 50 characters are left them, and src/a.py's text takes 104.
    assert lf.seen(task, "check", len(SRC + TEST + DOC) + 50) == {
        "left_out": [], "defect_whole": True, "after_left_out": ["src/a.py"], "defect_after_whole": False}


def test_the_prefilter_encodes_each_hunk_and_lesson_with_no_length_limit():
    """okl's encoder stops at 512 tokens unless told otherwise, so the meaning arm lost a long hunk's tail while
    the comparison line said it read the change whole (the CodeRabbit sweep before 0.24.0, #613).

    The model is a fake on purpose. model2vec is an optional extra that CI does not install, so a test of the real
    library would skip there and hold nothing. In model2vec 0.10.0, StaticModel.encode takes max_length as an int,
    None or unset, and None is its own "no limit"; unset falls back to 512 (the CI lesson review of #614 asked)."""
    asked = {}

    class Model:
        def encode(self, texts, **how):
            asked.update(how)
            return [[1.0, 0.0] for _ in texts]
    assert pp.embed(Model(), ["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]] and asked == {"normalize": True, "max_length": None}


QUOTED_PATHS = ["src/a.py", "src/\u00fcn\u00ef.py", 'src/q"uote.py', "docs/with space.md"]


def _git(repo, *steps):
    """Each git step in `repo` (made with QUOTED_PATHS on first use), with the user's git config shut out; the
    last step's output. Git's own diffs, so a header is quoted where git quotes it."""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    git = ["git", "-C", str(repo), "-c", "core.quotePath=true", "-c", "user.name=t", "-c", "user.email=t@t"]
    if not (repo / ".git").exists():
        for path in QUOTED_PATHS:
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(f"{path}\n")
        subprocess.run([*git, "init", "-q"], check=True, env=env)
    out = ""
    for step in steps:
        out = subprocess.run([*git, *step], check=True, env=env, capture_output=True, text=True).stdout
    return out


def test_a_header_git_quoted_starts_its_own_file_and_names_its_path(tmp_path):
    """The split looked for "diff --git a/", so a header git quoted joined its file to the one before, and a path
    with a space was named by its first word (the CodeRabbit sweep before 0.24.0, #613). The diff is git's own."""
    paths = QUOTED_PATHS
    diff = _git(tmp_path, ["add", "--", *paths], ["diff", "--cached"])
    assert '"b/src/\\303\\274n' in diff and '"b/src/q\\"uote.py"' in diff     # git quoted both
    got = wi.files_of(diff)
    assert sorted(path for path, _ in got) == sorted(paths) == sorted(wi.paths_in(diff))
    assert "".join(text for _, text in got) == diff and all(text.count("diff --git ") == 1 for _, text in got)
    assert wi.path_of("diff --git a/old.py b/new.py\n") == "old.py" and wi.path_of("+x\n") == ""
    assert wi.path_of("diff --git a/src/okl/core.py b/src/okl/c") == "src/okl/core.py"      # a header cut partway
    assert wi.path_of('diff --git a/src/old.py "b/src/new\\"name.py"\n') == "src/old.py"       # one side quoted
    assert wi.sides('diff --git a/src/old.py "b/src/new\\"name.py"') == ("src/old.py", 'src/new"name.py')
    assert wi.sides("diff --git a/old name.py b/new.py") == ("old name.py", "new.py")
    assert wi.sides('diff --git a/old b/name.py "b/new\\"name.py"') == ("old b/name.py", 'new"name.py')
    for cut, first in (("a/src/okl/core.py b", "src/okl/core.py"), ('a/src/x.py "b/s', "src/x.py"),
                       ('"a/src/\\303\\274n.py" "b/sr', "src/\u00fcn.py"), ("a/src/ok", "src/ok")):
        assert wi.sides(f"diff --git {cut}") == (first, "")       # a header cut before or inside its second path
    assert lf.dr.changed_files(diff) == sorted(paths)          # the paths `after_parts` asks git for


def test_a_resume_refuses_a_try_used_through_another_input(monkeypatch, tmp_path):
    """Tries were counted whatever input they were read through, and the check read answers only, so another
    input's two tries left a page with none and it was settled as no pick without a call (the CodeRabbit sweep
    before 0.24.0, #613). This input's own try, which keeps only the call's fields, still resumes."""
    monkeypatch.setattr(pg, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(pg.g, "built_as_recorded", list)
    monkeypatch.setattr(pg.lf, "tasks", lambda: [{"id": "t1", "lesson": "L1"}])
    monkeypatch.setattr(pg.lf, "lessons_section", lambda task: "### Lessons\n- [L1] one\n")
    monkeypatch.setattr(pg, "_batch", lambda todo, by_id, room: pytest.fail("no call is made"))
    tried = {"id": "t1", "variant": "page1", "effort": "medium", "page": 1, "usd": 0.1, "error": "x", "unanswered": True}
    pg.OUT.write_text(json.dumps(tried) + "\n" + json.dumps(tried) + "\n")
    with pytest.raises(SystemExit) as stopped:
        pg.run(None)
    assert stopped.value.code == 2
    assert {c["input"] for c in pg.first_calls()} == {wi.VERSION}      # so this input's tries say so
    pg.OUT.write_text(json.dumps({**tried, "input": wi.VERSION}) + "\n")
    monkeypatch.setattr(pg, "_batch", lambda todo, by_id, room: False)
    assert pg.run(None) == 2                                            # it got as far as asking


def test_suggestions_from_another_input_are_not_written_out_again_with_nothing_to_ask(monkeypatch, tmp_path):
    """With every pair already suggested no call was left, the check ran only before calls, and the old
    suggestions were written out again as this run's (the CodeRabbit sweep before 0.24.0, #613)."""
    monkeypatch.setattr(rs, "PRIVATE", tmp_path)
    monkeypatch.setattr(rs, "RAW", tmp_path / "raw.json")
    monkeypatch.setattr(rs, "DECOYS", 1)
    (tmp_path / "audit-pairs.json").write_text(json.dumps({"pairs": [{"id": "p1", "pr": 1}], "tasks": {}}))
    (tmp_path / "audit-key.json").write_text(json.dumps({"p1": {}}))
    said = {"answer": "no", "reason": "r", "line": "", "other": {"answer": "needed", "reason": "o", "line": ""}}
    rs.RAW.write_text(json.dumps({"p1": said}))
    with pytest.raises(SystemExit) as stopped:
        rs.main()
    assert stopped.value.code == 2 and not (tmp_path / "audit-suggestions.json").exists()
    rs.RAW.write_text(json.dumps({"p1": {**said, "input": wi.VERSION}}))
    assert rs.main() == 0 and (tmp_path / "audit-suggestions.json").exists()


def test_every_reader_of_a_diff_header_names_a_quoted_path_as_the_file_system_does(tmp_path, monkeypatch):
    """Nine readers took the text after " b/" or "+++ b/", or `a/(\\S+)`, so a path git quoted kept its quotes or was
    missed, and a path with a space lost its end or kept git's tab (found while fixing #613, the last two by the CI
    lesson review of #614). One change: every file edited and one deleted, which a +++ reader leaves out."""
    _git(tmp_path, ["add", "--", *QUOTED_PATHS], ["commit", "-q", "-m", "files"])
    for path in QUOTED_PATHS[1:]:
        (tmp_path / path).write_text(f"{path}\nchanged in {path}\n")
    (tmp_path / "src/a.py").unlink()
    diff = _git(tmp_path, ["diff"])
    kept = sorted(QUOTED_PATHS[1:])
    assert sorted(wi.paths_in(diff, after=True)) == sorted(QUOTED_PATHS)
    assert wi.kept(diff) == dm.changed_files(diff) == er.changed_paths(diff) == aus.dm_files(diff) == kept
    assert sorted({c["file"] for c in pf.chunks(diff)}) == sorted(QUOTED_PATHS)
    assert all(f"diff --git {h}" in pf.view(diff) for h in ("a/src/a.py", '"a/src/q', "a/docs/with space.md"))
    monkeypatch.setattr(ba.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, diff, ""))
    texts = ba.file_texts({"base": "b", "commit": "c", "paths": kept})
    assert all(texts[path].endswith(f"changed in {path}") for path in kept)
    monkeypatch.setattr(radj, "CONTEXT", 0)                      # an excerpt names the header above where it starts
    assert [e["file"] for e in radj.excerpts(diff, [f"+changed in {path}" for path in kept])] == kept


def test_every_reader_of_a_changed_file_names_it_after_the_change(tmp_path, monkeypatch):
    """A reader asked for the file a change leaves takes the header's second path. With no rename in a test, taking
    the first passed every test in four readers (the lesson review of #614's push, then a swap of each). One file
    renamed and edited, both names quoted by git."""
    old, new = 'src/q"uote.py', 'src/re named q"uote.py'
    _git(tmp_path, ["status"])                                  # the repo, with QUOTED_PATHS written
    (tmp_path / old).write_text("".join(f"line {i}\n" for i in range(20)))
    _git(tmp_path, ["add", "--", *QUOTED_PATHS], ["commit", "-q", "-m", "files"], ["mv", "--", old, new])
    (tmp_path / new).write_text((tmp_path / new).read_text() + "added after the rename\n")
    diff = _git(tmp_path, ["add", "--", new], ["diff", "--cached", "-M"])
    assert "rename from" in diff and '"b/src/re named q\\"uote.py"' in diff      # git renamed it and quoted both
    assert wi.paths_in(diff) == [old] and wi.paths_in(diff, after=True) == wi.kept(diff) == [new]
    assert lf.dr.changed_files(diff) == [new]
    assert [c["file"] for c in pf.chunks(diff)] == [new]
    monkeypatch.setattr(ba.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, diff, ""))
    assert ba.file_texts({"base": "b", "commit": "c", "paths": [new]})[new].endswith("added after the rename")
    monkeypatch.setattr(radj, "CONTEXT", 0)
    assert [e["file"] for e in radj.excerpts(diff, ["+added after the rename"])] == [new]


def test_a_renamed_file_whose_old_path_holds_b_slash_is_named_by_its_rename_lines(tmp_path, monkeypatch):
    """Git does not quote a path for a space, so `diff --git a/src/old b/name.py b/src/new.py` can split at either
    " b/", and the split at the first named the new path `name.py b/src/new.py`, a file that does not exist (the
    CodeRabbit sweep before 0.24.1). The rename's own lines name each path whole."""
    old, new = "src/old b/name.py", "src/new.py"
    _git(tmp_path, ["status"])                                  # the repo, with QUOTED_PATHS written
    (tmp_path / old).parent.mkdir(parents=True)
    (tmp_path / old).write_text("".join(f"line {i}\n" for i in range(20)))
    _git(tmp_path, ["add", "--", *QUOTED_PATHS, old], ["commit", "-q", "-m", "files"], ["mv", "--", old, new])
    (tmp_path / new).write_text((tmp_path / new).read_text() + "added after the rename\n")
    diff = _git(tmp_path, ["add", "--", new], ["diff", "--cached", "-M"])
    assert f"diff --git a/{old} b/{new}" in diff and f"rename to {new}" in diff
    assert wi.paths_in(diff) == [old] and wi.paths_in(diff, after=True) == wi.kept(diff) == [new]
    assert aus.dm_files(diff) == [new] and [c["file"] for c in pf.chunks(diff)] == [new]
    monkeypatch.setattr(ba.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, diff, ""))
    assert ba.file_texts({"base": "b", "commit": "c", "paths": [new]})[new].endswith("added after the rename")
    assert wi.path_of(f"diff --git a/{old} b/{new}\n") == "src/old"       # a header alone: the split it always made


def test_a_file_kept_with_no_plus_line_is_still_kept(tmp_path):
    """A +++ line alone missed a changed binary file and a rename with no edit, which have none, though the change
    keeps both (found with #614). A deleted file still is not kept."""
    _git(tmp_path, ["status"])                                  # the repo, with QUOTED_PATHS written
    (tmp_path / "logo.png").write_bytes(b"\x00\x01")
    _git(tmp_path, ["add", "--", *QUOTED_PATHS, "logo.png"], ["commit", "-q", "-m", "files"])
    (tmp_path / "logo.png").write_bytes(b"\x00\x02")
    renamed = 'src/renamed q"uote.py'
    diff = _git(tmp_path, ["mv", "--", 'src/q"uote.py', renamed], ["rm", "-q", "--", "src/a.py"], ["add", "--", "logo.png"],
                ["diff", "--cached", "-M"])
    assert "Binary files" in diff and "rename to" in diff and "+++ b/logo.png" not in diff      # git wrote no +++ line
    assert wi.kept(diff) == sorted(["logo.png", renamed])


# Where a diff's header is read for a path: the eval scripts' helper, okl's own parser, and the two CI review scripts,
# which have no okl to import and undo git's quoting themselves (each in both its copies).
HEADER_READERS = {"evals/whole_input.py", "src/okl/changes.py"} | {
    f"{folder}/{name}" for folder in ("ci", "src/okl/scaffold/ci") for name in ("lesson-review.sh", "review-agent.sh")}
# A path taken off a diff header by hand: the text after "+++ b/", "--- a/" or " b/", a capture after a/ or b/, a
# split at "diff --git a/", or a +++ or --- line sliced. Each missed a path git quoted or kept the tab git ends a path
# holding a space with (#613).
HAND_READ = re.compile(r"\+\+\+ b/|--- a/|\\\+\\\+\\\+ b/|(?<![\w.-])[ab]/\((?:\\S|\.)|^diff --git a/|^ b/$|^(?:\+\+\+|---) $")


def hand_read(text: str, path: str) -> list[str]:
    """Each string in a script that takes a path off a diff header by hand: in Python each string in the code, not a
    docstring, which may say how a header was misread, nor a piece of an f-string, which writes text and reads none;
    in a shell script each quoted string on a line."""
    if not path.endswith(".py"):
        return [m.group(2) for m in re.finditer(r"""(["'])((?:(?!\1).)*)\1""", text) if HAND_READ.search(m.group(2))]
    tree = ast.parse(text)
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr)}
    docs |= {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and HAND_READ.search(n.value)]


def test_no_script_reads_a_diff_header_by_hand():
    """Nine eval readers each took a path off a diff header their own way, and each missed a path git quoted or kept
    the tab git ends a path holding a space with (#613; the CI lesson review of #614 asked for this check). A path
    comes from whole_input's sides, path_of, paths_in or kept, or from okl.changes."""
    names = subprocess.run(["git", "ls-files", "--", "evals", "src/okl", "ci"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split("\n")
    code = {n: (REPO / n).read_text() for n in names if n.endswith((".py", ".sh")) and not n.startswith("evals/results/")}
    assert len(code) > 100 and set(code) >= HEADER_READERS          # it read the repo, and each reader is still there
    assert hand_read(code["src/okl/changes.py"], "src/okl/changes.py")      # and it sees one reading a header
    found = {n for n, text in code.items() if n not in HEADER_READERS and hand_read(text, n)}
    assert found == set(), "take a path off a diff header through evals/whole_input.py or okl.changes"


@pytest.mark.parametrize("code, seen", [
    ('x = [ln[6:] for ln in d.splitlines() if ln.startswith("+++ b/")]', True),        # audit_sample's, before
    ('x = re.findall(r"(?m)^\\+\\+\\+ b/(.+)$", d)', True),                             # event_replay's, before
    ('x = [ln[4:] for ln in d.splitlines() if ln.startswith("+++ ")]', True),
    ('x = line.split(" b/", 1)[1]', True),
    ('x = re.search(r"a/(\\S+)", line)', True),
    ('x = re.split("diff --git a/", d)', True),
    ('x = re.match(r"diff --git a/(.*) b/(.*)", line)', True),
    ('x = [ln for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")]', False),   # added lines
    ('x = wi.side(name, "b/")', False),
    ('x = f"--- {path}\\n{text}"', False),                                            # pick_order writes its own
    ('x = re.findall(r"^--- (\\S+)\\n(?!\\[left out)", after, re.M)', False),          # and reads it back
    ('x = re.compile(r"src/sub/(.*)")', False),
    ('def f(d):\n    """It took the text after " b/"."""\n    return wi.kept(d)', False),
    ('# the text after "+++ b/"\nx = 1', False),
])
def test_the_check_sees_each_way_a_reader_took_a_path_off_a_header(code, seen):
    """Each way the nine readers did it is caught; reading a header through the helper, or saying how one was
    misread, is not."""
    assert bool(hand_read(code, "x.py")) is seen
