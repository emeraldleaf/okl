"""The planning contract: `okl check --plan`, and the review after writing reading it (#546).

Before any code exists, the branch's contract lists the feature's mechanisms; okl lists every lesson in
scope ordered by the words each shares with them, and the agent writes the lessons it must follow with how
it could break each. `okl check --change` then lists those lessons first. okl calls no model.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from okl import core, plan
from okl.cli import main
from okl.client import Client
from okl.store import Node

GIT = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
CONTRACT = """# Contract: feature/x

Retries for the importer.

## Mechanisms

- It retries a failed HTTP request with a deadline,
  three times at most.
- It writes the import log to a temp file.

## Lessons

- [n-retry] title n-retry
  break: the third retry has no deadline
  check: tests/test_import.py::test_deadline
- [n-gone] a lesson the store no longer holds
"""


def _git(r: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(r), *GIT, *a], capture_output=True, text=True, check=True).stdout


def _n(id, **kw):
    return Node(id=id, type="Rule", title=kw.pop("title", f"title {id}"), fix=f"do {id}.", scope="org", **kw)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repo on branch feature/x with one change, okl set up, and three lessons in its store."""
    if shutil.which("git") is None:
        pytest.skip("git not available")
    r = tmp_path / "r"; r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    (r / "app.py").write_text("print('hi')\n"); (r / ".gitignore").write_text(".okl/\n")
    _git(r, "add", "-A"); _git(r, "commit", "-qm", "base")
    _git(r, "switch", "-qc", "feature/x")
    (r / "app.py").write_text("print('changed')\n")
    (r / ".okl").mkdir(); (r / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    monkeypatch.chdir(r)
    store = Client()._local_store()
    for n in (_n("n-cache", title="A cache keyed by prompt"),
              _n("n-retry", title="A retry needs a deadline", body="Every HTTP retry carries a deadline."),
              _n("n-temp", title="A temp file is removed when the run ends", triggers="writes a temp file")):
        store.add_node(n)
    return r


def _contract(repo: Path, text: str = CONTRACT) -> Path:
    path = repo / ".okl" / "contracts" / plan.file_name("feature/x")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_a_contract_reads_its_mechanisms_and_lessons_and_nothing_else():
    """Bullets under Mechanisms, a wrapped one joined; `- [id] line` under Lessons with its break and check.
    The template's placeholders are not a mechanism or a lesson."""
    got = plan.parse(CONTRACT)
    assert got["mechanisms"] == ["It retries a failed HTTP request with a deadline, three times at most.",
                                 "It writes the import log to a temp file."]
    assert got["lessons"] == [
        {"id": "n-retry", "title": "title n-retry", "break": "the third retry has no deadline",
         "check": "tests/test_import.py::test_deadline"},
        {"id": "n-gone", "title": "a lesson the store no longer holds", "break": "", "check": ""}]
    assert got["unread"] == []
    assert plan.parse(plan.template("b")) == {"mechanisms": [], "lessons": [], "unread": []}


def test_a_contract_written_loosely_is_still_read_and_what_is_not_read_is_said():
    """`## Lesson` for `## Lessons`, a numbered bullet, a break wrapped onto a second line; a line no rule
    reads is returned, never dropped in silence."""
    got = plan.parse("## Mechanism\n- one\n## Lesson\n1. [n-a] title a\n  break: the first half\n"
                     "    and the second half\n  check: a test\nThis line is prose under Lessons.\n")
    assert got["mechanisms"] == ["one"]
    assert got["lessons"] == [{"id": "n-a", "title": "title a", "break": "the first half and the second half",
                               "check": "a test"}]
    assert got["unread"] == ["This line is prose under Lessons."]


def test_a_branch_name_cannot_climb_out_of_the_contracts_folder_or_share_a_file():
    """Percent-encoded and hashed: `feature/a` and `feature-a`, or names differing only in case, get
    different files; `..` stays a name; a branch of any length is a file name a filesystem takes."""
    assert plan.file_name("feature/a") != plan.file_name("feature-a")
    assert plan.file_name("Feat-A").lower() != plan.file_name("feat-a").lower()
    assert "/" not in plan.file_name("../../etc/passwd") and plan.file_name("x").startswith("x-")
    assert len(plan.file_name("/".join(["segment"] * 100)).encode()) < 255


def test_lessons_are_ordered_by_the_words_they_share_with_the_mechanisms():
    """Each mechanism ranks every lesson by BM25 and the rankings are fused; a lesson sharing no word
    keeps its place in the given order, after those that do."""
    text = {"a": "nothing in common", "b": "retry deadline http request", "c": "temp file log import"}
    assert plan.order(["a", "b", "c"], text, ["retries a failed HTTP request with a deadline"])[0] == "b"
    assert plan.order(["a", "b", "c"], text, ["writes the import log to a temp file"])[0] == "c"
    assert plan.order(["a", "b", "c"], text, ["no shared words at all"]) == ["a", "b", "c"]


def test_with_no_contract_yet_it_prints_the_one_to_start_from_and_exits_0(repo, capsys):
    """The command ran and there is nothing to list: the template, and where it goes."""
    assert main(["check", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "No contract for branch feature/x yet" in out and plan.file_name("feature/x") in out
    assert "## Mechanisms" in out and plan.file_name("feature/x").startswith("feature%2Fx-")
    _contract(repo, "# Contract\n\n## Mechanisms\n\n## Lessons\n")
    assert main(["check", "--plan"]) == 0
    assert "lists no mechanism" in capsys.readouterr().out


def test_the_plan_lists_every_lesson_ordered_by_the_mechanisms(repo, capsys):
    """The steps, the mechanisms and every lesson in scope, the retry lesson first for a retry feature."""
    _contract(repo)
    assert main(["check", "--plan"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("## OKL plan — r · branch feature/x · 2 mechanism(s), 3 lesson(s)")
    assert all(step in out for step in plan.PLAN_STEPS) and "- It writes the import log to a temp file." in out
    listed = [line.split("]")[0][3:] for line in out.splitlines() if line.startswith("- [")]
    assert sorted(listed) == ["n-cache", "n-retry", "n-temp"] and listed[-1] == "n-cache"
    assert main(["check", "--plan", "--format", "json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["branch"] == "feature/x" and got["planned"][0]["id"] == "n-retry"
    assert [e["id"] for e in got["lessons"]] == listed


def test_the_plan_refuses_with_exit_2_and_nothing_on_stdout(repo, capsys):
    """No branch, a contract that is a link, or a flag that does not apply: exit 2, the reason on stderr."""
    _contract(repo)
    for extra in (["--limit", "5"], ["--format", "hook"], ["--page", "2", "--format", "json"], ["--page", "0"]):
        assert main(["check", "--plan", *extra]) == 2, extra
        got = capsys.readouterr()
        assert got.out == "" and got.err.startswith("okl check --plan:"), extra
    path = _contract(repo)
    target = repo / "elsewhere.md"; target.write_text(CONTRACT)
    path.unlink(); path.symlink_to(target)
    assert main(["check", "--plan"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "is a link" in got.err
    _git(repo, "switch", "-q", "--detach")
    assert main(["check", "--plan"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "no branch is checked out" in got.err


def test_a_long_plan_comes_in_pages_and_a_changed_plan_refuses_a_later_page(repo, capsys, monkeypatch):
    """Every lesson lands on exactly one page, and a page asked of a plan whose mechanisms changed is refused."""
    monkeypatch.setattr(core, "REVIEW_PAGE_CHARS", 2500)
    _contract(repo)
    store = Client()._local_store()
    for i in range(40):
        store.add_node(_n(f"n-more-{i:02}", title=f"another lesson number {i} with words to fill a line"))
    assert main(["check", "--plan"]) == 0
    first = capsys.readouterr().out
    fp = plan.fingerprint(json.loads(_json(capsys)))
    assert f"--of {fp}" in first and "on " in first and "pages" in first
    total = int(first.split(" pages,")[0].rsplit(" ", 1)[1])
    seen = [line for line in first.splitlines() if line.startswith("- [")]
    for page in range(2, total + 1):
        assert main(["check", "--plan", "--page", str(page), "--of", fp]) == 0
        seen += [line for line in capsys.readouterr().out.splitlines() if line.startswith("- [")]
    ids = [line.split("]")[0][3:] for line in seen if not line.startswith("- It")]
    assert len(ids) == len(set(ids)) == 43
    _contract(repo, CONTRACT.replace("temp file", "scratch folder"))
    assert main(["check", "--plan", "--page", "2", "--of", fp]) == 2
    assert "the plan changed since page 1" in capsys.readouterr().err


def _json(capsys) -> str:
    assert main(["check", "--plan", "--format", "json"]) == 0
    return capsys.readouterr().out


def test_the_review_after_writing_checks_the_contracts_lessons_first(repo, capsys):
    """The contract's lessons come first with their breaks, step 2 says to check them first, each lesson
    is listed once, and one the store no longer holds is marked so."""
    assert main(["check", "--change"]) == 0
    plain = capsys.readouterr().out
    assert core.CONTRACT_STEP not in plain and "plan's contract" not in plain
    _contract(repo)
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert f"2. {core.CONTRACT_STEP}" in out
    assert out.index("### The plan's contract (2)") < out.index("[n-retry]") < out.index("Every other lesson in scope (2)")
    assert "— break: the third retry has no deadline — check: tests/test_import.py::test_deadline" in out
    assert out.count("[n-retry]") == 1 and "[n-gone] a lesson the store no longer holds *(not among" in out
    assert main(["check", "--change", "--format", "json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert [e["id"] for e in got["contract"]["lessons"]] == ["n-retry", "n-gone"]
    assert [e["listed"] for e in got["contract"]["lessons"]] == [True, False]


def test_the_contract_changes_the_reviews_fingerprint_and_only_when_there_is_one():
    """A review without a contract keeps the fingerprint it had; one with a contract gets another."""
    result = {"repo": "r", "files": ["a.py"], "governing": [], "lessons": [{"id": "x", "title": "t", "fix": ""}]}
    before = core.review_fingerprint(result)
    assert before == "446c872c"                 # main's core.py gives this result this fingerprint
    assert before == core.review_fingerprint(dict(result, contract=None))
    planned = dict(result, contract={"path": "p", "lessons": [{"id": "x", "title": "t", "break": "b", "check": ""}]})
    assert core.review_fingerprint(planned) != before


def test_a_worktree_reads_its_branchs_contract_from_the_main_checkout(repo, tmp_path, capsys, monkeypatch):
    """A linked worktree has no .okl/ of its own: its branch's contract is the main checkout's."""
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "change")
    _git(repo, "switch", "-q", "main")
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", str(tree), "feature/x")
    _contract(repo)
    monkeypatch.chdir(tree)
    assert main(["check", "--plan", "--format", "json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["branch"] == "feature/x" and Path(got["contract"]).parent == repo / ".okl" / "contracts"


def test_a_contract_okl_cannot_read_is_refused_by_the_plan_and_said_by_the_review(repo, capsys):
    """A folder okl cannot open raised a PermissionError traceback in both commands (found by planning this
    feature with itself): the plan exits 2 with one line, the review runs without it and says so."""
    import os
    if os.geteuid() == 0:
        pytest.skip("root reads any folder")
    path = _contract(repo)
    path.parent.chmod(0)
    try:
        assert main(["check", "--plan"]) == 2
        got = capsys.readouterr()
        assert got.out == "" and "could not be read" in got.err and "Traceback" not in got.err
        assert main(["check", "--change"]) == 0
        got = capsys.readouterr()
        assert "plan's contract" not in got.out and "the review runs without it" in got.err
    finally:
        path.parent.chmod(0o755)


def test_the_review_says_when_a_contract_is_a_link_or_has_lines_it_cannot_read(repo, capsys):
    """The plan refused a linked contract and the review skipped it in silence; both readers now go through
    plan.read, and a line under Lessons nobody reads is named."""
    path = _contract(repo)
    target = repo / "elsewhere.md"; target.write_text(CONTRACT)
    path.unlink(); path.symlink_to(target)
    assert main(["check", "--change"]) == 0
    got = capsys.readouterr()
    assert "plan's contract" not in got.out and "is a link" in got.err
    path.unlink()
    _contract(repo, CONTRACT + "Some prose under Lessons.\n")
    assert main(["check", "--change"]) == 0
    got = capsys.readouterr()
    assert "### The plan's contract (2)" in got.out and "1 line(s) under `## Lessons`" in got.err


def test_a_tag_named_like_the_branch_does_not_move_its_contract(repo, capsys):
    """`symbolic-ref --short` answers `heads/<name>` when a tag shares the name: the full ref is read."""
    _git(repo, "tag", "feature/x")
    assert plan.branch(str(repo)) == "feature/x"
    _git(repo, "switch", "-q", "--detach")
    assert plan.branch(str(repo)) is None


def test_no_page_outgrows_the_cap_however_long_the_mechanisms_or_a_break(repo, capsys):
    """Sixty mechanisms of 700 characters made page 1 44,356 characters: the mechanisms page with the
    lessons, a line past LINE_CHARS is cut with a note, and so is a contract line in the review."""
    many = "\n".join(f"- mechanism {i} " + "word " * 140 for i in range(60))
    _contract(repo, CONTRACT.replace("- It writes the import log to a temp file.", many + "\n- " + "x" * 30_000))
    assert main(["check", "--plan"]) == 0
    first = capsys.readouterr().out
    fp = first.split("--of ")[1].split("`")[0]
    total = int(first.split(" pages,")[0].rsplit(" ", 1)[1])
    printed = [first]
    for n in range(2, total + 1):
        assert main(["check", "--plan", "--page", str(n), "--of", fp]) == 0
        printed.append(capsys.readouterr().out)
    assert max(len(page) for page in printed) <= core.REVIEW_PAGE_CHARS, [len(page) for page in printed]
    assert sum(page.count("- mechanism ") for page in printed) == 60          # paged, none dropped
    assert sum(page.count("(cut here: the rest is in the contract file)") for page in printed) == 1
    _contract(repo, CONTRACT.replace("the third retry has no deadline", "y" * 30_000))
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert len(out) < 10_000 and "(cut here: the rest is in the contract file)" in out


def test_with_no_contract_json_is_json_and_a_later_page_of_a_gone_plan_is_refused(repo, capsys):
    """--format json stays parseable before there is a plan, and a later page asked after the contract
    went away exits 2 instead of printing the starter again."""
    assert main(["check", "--plan", "--format", "json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["state"] == "no contract" and "## Mechanisms" in got["template"] and got["branch"] == "feature/x"
    assert main(["check", "--plan", "--page", "2", "--of", "abcd1234"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "since page 1" in got.err


def test_a_later_pages_command_keeps_an_interests_override(repo, capsys, monkeypatch):
    """Without it, page 2 listed the configured interests' lessons and was refused."""
    monkeypatch.setattr(core, "REVIEW_PAGE_CHARS", 2500)
    _contract(repo)
    store = Client()._local_store()
    for i in range(30):
        store.add_node(_n(f"n-more-{i:02}", title=f"another lesson number {i} with words to fill a line"))
    assert main(["check", "--plan", "--interests", ""]) == 0
    assert "okl check --plan --interests '' --page 2 --of" in capsys.readouterr().out


def test_the_plans_steps_and_the_skill_hold_where_the_review_after_writing_is_off():
    """init --no-review-after-writing still installs the skill: nothing it or the plan says may claim the
    Stop hook asks for the review where it does not."""
    skill = (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "claude" / "skills" / "okl-plan"
             / "SKILL.md").read_text()
    for text in (" ".join(plan.PLAN_STEPS), " ".join(skill.split())):
        assert "where the review after writing is on" in text or "where\nthe review after writing is on" in text
        assert "When the Stop hook asks" not in text


def test_the_plan_warns_when_git_would_commit_the_contract(repo, capsys):
    """The contract holds lessons' text: where git does not ignore .okl/, page 1 says so before anything."""
    _contract(repo)
    assert main(["check", "--plan"]) == 0
    assert "WARNING: git does not ignore" not in capsys.readouterr().out
    (repo / ".gitignore").write_text("")
    assert main(["check", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "WARNING: git does not ignore this file here" in out and out.index("WARNING") < out.index("Mechanisms (")


def test_a_store_okl_cannot_read_refuses_the_plan(repo, capsys, monkeypatch):
    """Fail closed: no list of lessons is not an empty one."""
    from okl.client import OKLUnreachableError
    _contract(repo)

    def unreachable(self):
        raise OKLUnreachableError("the service did not answer")
    monkeypatch.setattr(Client, "all_nodes", unreachable)
    assert main(["check", "--plan"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "OKL UNREACHABLE" in got.err


def test_a_review_on_a_detached_head_says_no_contract_was_read(repo, capsys):
    """A contract is found by branch: on a detached HEAD the review runs without one, and says so."""
    _contract(repo)
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "change")
    _git(repo, "switch", "-q", "--detach")
    assert main(["check", "--change", "main"]) == 0
    got = capsys.readouterr()
    assert "plan's contract" not in got.out and "no branch is checked out" in got.err


def test_with_a_contract_the_review_keeps_its_other_steps_word_for_word():
    """Only step 2 changes; each lesson is still checked on its own, in a fresh context."""
    steps = core.review_steps({"contract": {"path": "p", "lessons": [{"id": "x"}]}})
    assert steps[0] == core.REVIEW_STEPS[0] and steps[2:] == core.REVIEW_STEPS[2:] and steps[1] == core.CONTRACT_STEP
    assert core.review_steps({}) is core.REVIEW_STEPS and "next step" in core.CONTRACT_STEP


def test_the_documented_numbers_are_the_codes():
    """The command reference states the cut and the file name's length; a change to either moves both."""
    root = Path(__file__).resolve().parents[1]
    entry = (root / "docs" / "COMMANDS.md").read_text().split("okl check --plan", 1)[1].split("\nokl ", 1)[0]
    assert f"cut to {plan.NAME_CHARS}" in entry and f"past {plan.LINE_CHARS:,} characters" in entry
    assert core._CONTRACT_LINE_CHARS == plan.LINE_CHARS


def test_the_plan_skill_covers_an_okl_that_is_not_on_path_or_too_old():
    """The skill's commands start with a bare `okl`: it names what to run when that is not a command, allows
    both forms, and names an older okl's refusal of --plan as a plan not checked."""
    import re
    skill = (Path(__file__).resolve().parents[1] / "src" / "okl" / "scaffold" / "claude" / "skills" / "okl-plan"
             / "SKILL.md").read_text()
    allowed = re.search(r"^allowed-tools: (.+)$", skill, re.M).group(1)
    for form in ("okl", "python3 -m okl"):
        for sub in ("check", "show"):
            assert f"Bash({form} {sub}:*)" in allowed, (form, sub)
    assert "`python3 -m okl`" in skill and "`okl_bin`" in skill
    cannot = " ".join(skill.split("## When it cannot run")[1].split())
    assert "names only `--task`, `--path` and `--change`" in cannot and "No okl command starts" in cannot


def test_a_shortened_id_is_the_one_lesson_it_ends_and_an_ambiguous_one_is_named(repo, capsys):
    """A model writes `py_contract_tests` for `seed:python-canon:py_contract_tests` (lesson
    model-echoed-ids-get-shortened): resolved within this repo's lessons, checked first, listed once;
    one that could mean two lessons is named, never guessed; a retracted one keeps its AVOID."""
    store = Client()._local_store()
    for i in ("seed:a:shared", "seed:b:shared", "seed:python-canon:py_contract_tests"):
        store.add_node(_n(i))
    _contract(repo, CONTRACT.replace("- [n-gone] a lesson the store no longer holds",
                                     "- [py_contract_tests] contract tests\n- [shared] one of two"))
    assert main(["check", "--change", "--format", "json"]) == 0
    got = {e["id"]: e for e in json.loads(capsys.readouterr().out)["contract"]["lessons"]}
    assert got["seed:python-canon:py_contract_tests"]["written"] == "py_contract_tests"
    assert got["shared"]["listed"] is False and got["shared"]["matches"] == 2
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert out.count("[seed:python-canon:py_contract_tests]") == 1 and "written as `py_contract_tests`" in out
    assert "[shared] one of two *(matches 2 lessons: write its full id)*" in out
    assert plan.resolve("x", {"a:x", "x"}) == ("x", 1) and plan.resolve("y", {"a:x"}) == (None, 0)


def test_a_contract_lesson_retracted_since_the_plan_keeps_its_avoid_mark():
    """The review lists a contract lesson from the plan's own line: the live marks are carried onto it."""
    contract = {"lessons": [{"id": "n-1", "title": "planned title", "break": "b", "check": ""}]}
    menu = {"n-1": {"id": "n-1", "title": "t", "avoid": "retracted", "stale": True}}
    lines = core._contract_lines(plan.for_review(contract, Path("p"), menu))
    assert lines == ["- [n-1] AVOID (retracted): planned title *(STALE — re-verify)* — break: b"]


def test_a_hostile_repo_or_interests_stays_one_argument_in_a_later_pages_command(repo, capsys, monkeypatch):
    """The agent pastes the page command (lesson n_adea7f2c7373): every value is quoted for a shell."""
    import shlex
    monkeypatch.setattr(core, "REVIEW_PAGE_CHARS", 2500)
    _contract(repo)
    store = Client()._local_store()
    for i in range(30):
        store.add_node(_n(f"n-more-{i:02}", title=f"another lesson number {i} with words to fill a line"))
    hostile = "x; touch pwned $(id) `id`"
    assert main(["check", "--plan", "--repo", hostile, "--interests=--output=/tmp/x"]) == 0
    import re
    out = capsys.readouterr().out
    command = re.search(r"`` (okl check .+? --page 2 --of \w+) ``", out)[1]     # fenced: the value holds a backtick
    argv = shlex.split(command)
    assert argv[argv.index("--repo") + 1] == hostile and "--interests=--output=/tmp/x" in argv
    assert main(argv[1:]) == 0                  # the command as pasted parses, and lists the same plan
    assert not (repo / "pwned").exists()


def test_a_git_that_cannot_run_is_said_not_taken_for_a_detached_head(repo, capsys, monkeypatch, tmp_path):
    """No git on PATH is an outage: the plan exits 2 naming it, not "no branch is checked out"."""
    _contract(repo)
    empty = tmp_path / "no-git"; empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert main(["check", "--plan"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "git could not run" in got.err and "no branch is checked out" not in got.err


def test_a_paged_review_with_a_contract_lists_every_lesson_once_contract_first(repo, capsys, monkeypatch):
    """The paged review, the path a long store takes: the contract on page 1, no page over the cap, each
    lesson on one page only, and a contract changed since page 1 refuses a later page."""
    monkeypatch.setattr(core, "REVIEW_PAGE_CHARS", 6000)
    store = Client()._local_store()
    for i in range(80):
        store.add_node(_n(f"n-more-{i:02}", title=f"another lesson number {i} with words to fill a line"))
    _contract(repo)
    assert main(["check", "--change"]) == 0
    first = capsys.readouterr().out
    assert "### The plan's contract (2)" in first
    fp = first.split("--of ")[1].split("`")[0]
    total = int(first.split(" pages,")[0].rsplit(" ", 1)[1])
    printed = [first]
    for n in range(2, total + 1):
        assert main(["check", "--change", "--page", str(n), "--of", fp]) == 0
        printed.append(capsys.readouterr().out)
    assert max(len(p) for p in printed) <= core.REVIEW_PAGE_CHARS
    ids = [line.split("]")[0][3:] for p in printed for line in p.splitlines() if line.startswith("- [")]
    assert len(ids) == len(set(ids)) == 84          # 83 in the store and the one it no longer holds
    _contract(repo, CONTRACT.replace("no deadline", "no deadline at all"))
    assert main(["check", "--change", "--page", "2", "--of", fp]) == 2


def test_the_plan_names_what_it_did_not_read_and_says_when_there_is_nothing_to_plan_against(repo, capsys):
    """Unread lines under Lessons are shown on the plan, and an empty scope says so instead of an empty list."""
    _contract(repo, CONTRACT + "A note under Lessons.\n")
    assert main(["check", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "1 line(s) under `## Lessons` were not read" in out and "A note under Lessons." in out
    assert "The contract so far: 2 lesson(s): n-retry, n-gone" in out
    result = {"repo": "r", "branch": "b", "contract": "c", "mechanisms": ["m"], "lessons": []}
    assert "nothing to plan against" in plan.pages(result)[0]


def test_a_contract_that_is_not_a_regular_file_is_refused_without_blocking(repo, capsys):
    """A FIFO at the contract's path passed the existence and link checks, and its read waited forever."""
    import os
    path = _contract(repo)
    path.unlink(); os.mkfifo(path)
    assert main(["check", "--plan"]) == 2
    got = capsys.readouterr()
    assert got.out == "" and "not a regular file" in got.err
    assert main(["check", "--change"]) == 0
    assert "not a regular file" in capsys.readouterr().err


def test_a_review_whose_okl_folder_is_a_link_says_it_read_no_contract(repo, tmp_path, capsys, monkeypatch):
    """The folder okl will not read through: quiet would look like a branch with no plan."""
    real = tmp_path / "real-okl"
    (repo / ".okl").rename(real)
    (repo / ".okl").symlink_to(real)
    assert main(["check", "--change"]) == 0
    got = capsys.readouterr()
    assert "the .okl/ folder is a link" in got.err and "plan's contract" not in got.out


def test_an_empty_of_is_an_of_everywhere(repo, capsys):
    """`--of=` was absent to the flag check and present to the plan: both read it as given."""
    _contract(repo)
    assert main(["check", "--plan", "--format", "json", "--of="]) == 2
    assert main(["check", "--change", "--format", "json", "--of="]) == 2
    assert capsys.readouterr().out == ""


def test_the_plan_asks_for_full_ids_and_a_later_page_follows_the_header(repo, capsys, monkeypatch):
    """A short id is shown with what it means now and the agent is asked for the full one; a page asked
    under another repo name, whose header is another length, is refused."""
    store = Client()._local_store()
    store.add_node(_n("seed:python-canon:py_contract_tests"))
    _contract(repo, CONTRACT.replace("[n-retry]", "[py_contract_tests]"))
    assert main(["check", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "py_contract_tests → seed:python-canon:py_contract_tests" in out and "Write each lesson's full id" in out
    assert "n-gone → no single lesson" in out
    result = {"repo": "r", "branch": "b", "contract": "c", "mechanisms": ["m"], "lessons": []}
    assert plan.fingerprint(result) != plan.fingerprint(dict(result, repo="a-longer-repo-name"))
    assert plan.fingerprint(result) != plan.fingerprint(result, "okl check --plan --repo r")


def test_where_the_push_review_runs_it_is_the_hooks_own_test():
    """OKL_REVIEW_BEFORE_PUSH, else the config's review_before_push (true or "hold"), and a reviewer named:
    the pre-push hook reviews only then, so the review after writing leaves the ten to it only then."""
    from okl.client import push_review_setting
    on = {"review_before_push": True, "review_cmd": "claude -p"}
    assert push_review_setting({}, on) and push_review_setting({}, {**on, "review_before_push": "hold"})
    assert not push_review_setting({}, {**on, "review_cmd": " "}) and not push_review_setting({}, {"review_cmd": "x"})
    assert not push_review_setting({"OKL_REVIEW_BEFORE_PUSH": "0"}, on)
    assert push_review_setting({"OKL_REVIEW_BEFORE_PUSH": "1", "REVIEW_CMD": "x"}, {})


def test_with_a_contract_and_the_push_review_on_the_session_checks_the_contract_only(repo, capsys):
    """The ten picked from the rest are the push review's: the session's review lists the contract and the
    lessons governing a changed file, says the rest are the push's, and asks for no pick of its own. With
    no contract, or the push review off, the review is as it was."""
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r", "review_before_push": True,
                                                            "review_cmd": "claude -p"}))
    assert main(["check", "--change"]) == 0
    plain = capsys.readouterr().out
    assert core.CONTRACT_ONLY_STEP not in plain and "Every lesson in scope (3)" in plain   # no contract
    _contract(repo)
    assert main(["check", "--change"]) == 0
    out = capsys.readouterr().out
    assert f"2. {core.CONTRACT_ONLY_STEP}" in out and core.CONTRACT_STEP not in out
    assert "### The plan's contract (2)" in out and "Every other lesson" not in out
    assert "> The other 2 lesson(s) in scope are the review before a push's" in out
    assert "This review lists 2 lesson(s)" in out and "[n-cache]" not in out
    (repo / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    assert main(["check", "--change"]) == 0
    off = capsys.readouterr().out
    assert f"2. {core.CONTRACT_STEP}" in off and "Every other lesson in scope (2)" in off and "[n-cache]" in off


def test_whether_the_push_picks_changes_the_reviews_fingerprint():
    """The page breaks move when the rest of the list goes: a page asked of the other review is refused."""
    contract = {"path": "p", "lessons": [{"id": "x", "title": "t", "break": "b", "check": ""}]}
    result = {"repo": "r", "files": ["a.py"], "governing": [], "lessons": [], "contract": contract}
    assert core.review_fingerprint(result) != core.review_fingerprint(dict(result, push_picks=True))
