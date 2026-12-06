"""ci/check-figures.py: every decimal figure beside a named receipt is one of that receipt's numbers (#415).

The check reads what git holds at HEAD; these tests hand it texts through its reader, so a planted figure
never touches the working tree (lesson n_57cc4b427f05), and run the script itself in throwaway repositories
for what only HEAD can show.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ci" / "check-figures.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_figures", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cf = _load()
RECEIPT = "reach-20260101-1200.json"
RECEIPT_TEXT = json.dumps({"rates": {"named": 0.2946, "full": 0.11}, "rows": [{"rate": 0.31}]})


def _card(*texts, box=(0, 0, 400, 200)):
    """A diagram with one card holding `texts`, each its own text element, as Excalidraw draws them."""
    x, y, w, h = box
    elements = [{"type": "rectangle", "id": "card", "x": x, "y": y, "width": w, "height": h}]
    elements += [{"type": "text", "id": f"t{i}", "x": x + 10, "y": y + 10 + 20 * i, "width": 100, "height": 16,
                  "text": t} for i, t in enumerate(texts)]
    return json.dumps({"elements": elements})


def _docs(**over):
    """The four docs the check reads, each with one receipted figure, and any of them replaced."""
    base = {doc: f"A rate of 0.295 (receipt `evals/results/{RECEIPT}`).\n" for doc in cf.DOCS}
    return {**base, **over}


def _reader(files):
    return lambda path: files.get(path)


def _check(diagram=None, receipts=None, pins=None, monkeypatch=None, **docs):
    files = {**_docs(**docs), "docs/d.excalidraw": diagram or _card("0.295", f"evals/results/{RECEIPT}"),
             **{f"evals/results/{k}": v for k, v in
                (receipts if receipts is not None else {RECEIPT: RECEIPT_TEXT}).items()}}
    if monkeypatch is not None:
        monkeypatch.setattr(cf, "PINNED", pins or {})
    return cf.check(_reader(files), ["docs/d.excalidraw"])


def test_a_figure_is_held_by_its_receipt_rounded_half_up_to_its_own_decimals():
    """The receipt's number must change to meet the figure: 0.2946 is 0.295 and 0.29, not 0.294; half up
    where Python's round() would go down; a trailing zero counts as a decimal."""
    assert cf.held("0.295", [0.2946]) and cf.held("0.29", [0.2946]) and not cf.held("0.294", [0.2946])
    assert cf.held("0.29", [0.285]) and not cf.held("0.28", [0.285])
    assert cf.held("0.110", [0.11]) and cf.held("0.110", [0.1104]) and not cf.held("0.110", [0.1106])


def test_what_counts_as_a_figure_and_as_a_receipt():
    """Rates below 1 are figures; a price, a version, a date or a tag is not. A receipt is a dated
    results file, named alone or under evals/results/."""
    text = ("0.294 and 0.72 of tasks; $0.85 a session; release 0.8.9 and 0.20.0; Python 3.11; postgres:17.6; "
            "2026-12-06")
    assert cf.FIGURE.findall(text) == ["0.294", "0.72"]
    # A figure that ends its sentence is still a figure; a version is still not (CodeRabbit).
    assert cf.FIGURE.findall("It passed 0.999. Then release 0.8.9 shipped.") == ["0.999"]
    assert cf.receipt_numbers("r-20260101-1200.txt", "rate 0.42. done") == [0.42]
    text = ("see evals/results/reach-20261108-1548.json and review-graded-20261116-0321.json, not okl-drift.json "
            "or a-20260101-1200.json.bak. It ends one sentence: b-20260101-1200.json.")
    assert cf.receipts(text) == ["b-20260101-1200.json", "reach-20261108-1548.json", "review-graded-20261116-0321.json"]
    assert cf.numbers({"rates": {"a": 0.5, "n": 3, "ok": True}, "rows": [{"a": 0.9}]}) == [0.5, 3.0]


def test_a_cards_figures_and_receipt_are_one_card_though_drawn_apart():
    """Excalidraw keeps a card's figures and its receipt as separate texts with no group: the largest
    rectangle holding each puts them together, and a text in no rectangle is a card of its own."""
    diagram = json.loads(_card("0.72", f"evals/results/{RECEIPT}"))
    diagram["elements"].append({"type": "text", "id": "loose", "x": 900, "y": 900, "width": 50, "height": 16,
                                "text": "0.31"})
    got = cf.cards(json.dumps(diagram))
    assert sorted(got) == sorted([f"0.72\nevals/results/{RECEIPT}", "0.31"])
    # A code box inside the card holds the receipt: the largest rectangle, the card, still joins them.
    diagram["elements"].append({"type": "rectangle", "id": "box", "x": 5, "y": 25, "width": 300, "height": 30})
    assert f"0.72\nevals/results/{RECEIPT}" in cf.cards(json.dumps(diagram))


def test_the_real_docs_and_diagrams_pass(monkeypatch):
    """The committed tree passes, read the way CI reads it, and reads figures in every source."""
    p = subprocess.run([sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    # Written out, not taken from cf.DOCS: a doc dropped from the check's list must fail here.
    read = ("docs/architecture/okl-lesson-paths.excalidraw", "README.md", "docs/COSTS-AND-KNOBS.md",
            "docs/GETTING-STARTED.md", "docs/ARCHITECTURE.md")
    assert p.stdout.startswith("FIGURES_RECEIPTED: ") and all(f"{doc} " in p.stdout for doc in read), p.stdout


def test_a_figure_its_receipt_does_not_hold_fails(monkeypatch):
    """A figure copied wrong, in a diagram card or a paragraph: the receipt beside it does not hold it."""
    problems, _ = _check(diagram=_card("0.296", f"evals/results/{RECEIPT}"), monkeypatch=monkeypatch)
    assert problems == [f"docs/d.excalidraw: 0.296 is not one of the numbers in {RECEIPT} (rounded to its "
                        "decimals): correct it, or name the receipt it comes from"]
    problems, _ = _check(monkeypatch=monkeypatch, **{"README.md": f"0.31 of tasks, {RECEIPT}.\n"})
    assert problems and "README.md: 0.31 is not one of the numbers" in problems[0]   # 0.31 is only in its rows


def test_a_figure_beside_no_receipt_fails_unless_pinned_and_a_stale_pin_fails(monkeypatch):
    """The decision of 2026-12-06: today's figures with no receipt are pinned with where they come from;
    a new one fails. The pin is what lets it through, and a pin whose figure is gone must be removed."""
    doc = {"docs/COSTS-AND-KNOBS.md": "Measured at 0.8 s (REPORT §4q).\n\nAnd 0.295 in " + RECEIPT + ".\n"}
    problems, _ = _check(monkeypatch=monkeypatch, **doc)
    assert problems == ["docs/COSTS-AND-KNOBS.md: 0.8 names no receipt beside it: name the receipt it comes from"]
    pin = {("docs/COSTS-AND-KNOBS.md", "0.8"): "REPORT §4q"}
    assert _check(monkeypatch=monkeypatch, pins=pin, **doc)[0] == []
    stale = {**pin, ("README.md", "0.5"): "gone"}
    assert _check(monkeypatch=monkeypatch, pins=stale, **doc)[0] == [
        "README.md: 0.5 is pinned and no longer appears without a receipt that holds it: remove the pin"]


def test_a_receipt_named_and_not_committed_fails(monkeypatch):
    """A receipt the figures point at must be one git holds, or nothing can recompute them."""
    problems, _ = _check(receipts={}, monkeypatch=monkeypatch)
    assert any(f"names {RECEIPT}, which is not committed" in p for p in problems)


def test_a_source_that_gives_no_figure_means_the_check_did_not_run(monkeypatch):
    """A doc in DOCS gone or without a figure, or no diagram figure: NothingReadError, never a pass."""
    with pytest.raises(cf.NothingReadError, match="README.md"):
        _check(monkeypatch=monkeypatch, **{"README.md": "No numbers here.\n"})
    with pytest.raises(cf.NothingReadError, match="any diagram"):
        _check(diagram=_card("no figure"), monkeypatch=monkeypatch)
    monkeypatch.setattr(cf, "PINNED", {})
    files = {k: v for k, v in _docs().items() if k != "README.md"}
    with pytest.raises(cf.NothingReadError, match="README.md is not committed"):
        cf.check(_reader(files), [])


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "-c",
                           "commit.gpgsign=false", *args], capture_output=True, text=True, check=True)


def test_the_script_reads_head_not_the_working_tree(tmp_path):
    """A wrong figure only in the working tree does not fail; committed, it does (CLAUDE.md: audits read
    the repo). With nothing committed it did not run: exit 2, stdout empty. The copy run here has no pins,
    so the test holds once the real pins are all gone."""
    import re
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "ci").mkdir()
    unpinned = re.sub(r"\nPINNED = \{.*?\n\}\n", "\nPINNED: dict = {}\n", SCRIPT.read_text(), count=1, flags=re.S)
    assert "PINNED: dict = {}" in unpinned
    (repo / "ci" / SCRIPT.name).write_text(unpinned)
    shutil.copy(SCRIPT.parent / "_ran.py", repo / "ci" / "_ran.py")

    def run():
        return subprocess.run([sys.executable, "ci/check-figures.py"], cwd=repo, capture_output=True, text=True)
    assert (run().returncode, run().stdout) == (2, "")
    files = {**_docs(), "docs/d.excalidraw": _card("0.295", f"evals/results/{RECEIPT}"),
             f"evals/results/{RECEIPT}": RECEIPT_TEXT}
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "docs")
    assert run().returncode == 0 and run().stdout.startswith("FIGURES_RECEIPTED: 5 figure(s) read")
    (repo / "README.md").write_text(f"A rate of 0.999 ({RECEIPT}).\n")
    assert run().returncode == 0                                          # the dirty tree is not read
    _git(repo, "add", "README.md")
    assert run().returncode == 0                                          # nor the index
    _git(repo, "commit", "-qam", "wrong")
    got = run()
    assert got.returncode == 1 and "README.md: 0.999 is not one of the numbers" in got.stdout
    (repo / "README.md").write_text("No figure now.\n")
    _git(repo, "commit", "-qam", "none")
    got = run()                                     # a doc it is meant to hold gave nothing: it did not run
    assert (got.returncode, got.stdout) == (2, "") and "no figure was read in README.md" in got.stderr


def test_a_receipt_that_is_not_json_is_a_problem_not_text(monkeypatch):
    """Read as text, a broken JSON receipt's per-row numbers counted again, and a figure only a row holds
    passed (the review after writing): it is named instead, and nothing beside it is checked against it."""
    broken = RECEIPT_TEXT[:-3]
    problems, _ = _check(receipts={RECEIPT: broken}, monkeypatch=monkeypatch)
    assert any(f"names {RECEIPT}, which is not valid JSON" in p for p in problems), problems


def test_a_run_that_did_not_run_still_says_what_it_found(monkeypatch):
    """One doc with no figure stopped the run, and a wrong figure elsewhere waited unseen until it was
    fixed: the problems found travel with the reason the run stopped."""
    with pytest.raises(cf.NothingReadError) as e:
        _check(monkeypatch=monkeypatch, **{"README.md": "No numbers here.\n",
                                           "docs/COSTS-AND-KNOBS.md": f"0.999 in {RECEIPT}.\n"})
    assert any("docs/COSTS-AND-KNOBS.md: 0.999 is not one of the numbers" in p for p in e.value.problems)


def test_the_diagram_script_never_greps_a_pipe_it_can_close_early():
    """`git show | grep -q` under pipefail: grep stops at its first match, git gets a broken pipe, and the
    pipeline fails, so a quarantined figure or an unreceipted percentage read as absent (4 runs in 30)."""
    script = (ROOT / "ci" / "check-diagram-figures.sh").read_text()
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    assert "| grep -q" not in code and "pipefail" in script
