"""ci/lesson-review.sh: the review after writing, run on a pull request with any model's CLI.

A stand-in reviewer records each prompt it is given and the folder it ran in, and answers as the
test tells it: a pick, then a verdict per lesson, or a failure."""
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from okl.scaffold_cmd import scaffold

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ci" / "lesson-review.sh"

FAKE = r'''
import json, os, sys, tempfile, time
prompt = sys.stdin.read()
if any(k.startswith("OKL_") for k in os.environ):
    open(os.path.join(os.environ["CALLS_DIR"], "okl-env-seen"), "w").write(" ".join(sorted(os.environ)))
fd, path = tempfile.mkstemp(dir=os.environ["CALLS_DIR"], prefix="call-", suffix=".txt")
with os.fdopen(fd, "w") as f:
    f.write(os.getcwd() + "\n" + prompt)
if "--- THE LESSONS, ONE LINE EACH ---" in prompt:
    print(os.environ.get("PICK_REPLY") or json.dumps({"explanation": ["it adds a line to a.py"],
                                                      "picked": json.loads(os.environ["PICKED"])}))
    sys.exit(0)
lesson = prompt.split("--- END OF THE LESSON ---")[0]
for lid, verdict in json.loads(os.environ.get("VERDICTS", "{}")).items():
    if "[%s]" % lid in lesson:
        if verdict == "FAIL":
            sys.stderr.write("Error: connection reset\n")
            sys.exit(3)
        if verdict == "LIMIT":
            print(os.environ.get("LIMIT_TEXT", "Claude AI usage limit reached"))
            sys.exit(1)
        if verdict == "SLEEP":
            time.sleep(float(os.environ.get("SLEEP_SECONDS", "60")))
        if verdict.startswith("UNLINK:"):      # takes away the file UNLINK names (okl, say), then answers
            os.remove(os.environ["UNLINK"])
            verdict = verdict.partition(":")[2]
        if verdict.startswith("WAIT"):      # until the test lets it go, by making the file WAIT_FOR names
            end = time.time() + 60
            while time.time() < end and not os.path.exists(os.path.join(os.environ["CALLS_DIR"], os.environ["WAIT_FOR"])):
                time.sleep(0.05)
            verdict = verdict.partition(":")[2] or verdict     # "WAIT:holds" answers once let go
        quoted = 'Asked to reply as {"verdict": "breaks or holds or no bearing"}; {not json} either.'
        if verdict == "QUOTE_ONLY":
            print(quoted)
            sys.exit(0)
        if os.environ.get("NOISE"):
            print(quoted)
        print("My answer:\n```json\n" + json.dumps({"paths": [{"path": "a.py", "holds": verdict != "breaks", "why": "w"}],
              "verdict": verdict, "file": "a.py", "line": 2,
              "finding": "finding for %s | cc @someone" % lid}) + "\n```")
        sys.exit(0)
print("I could not decide.")
'''


def _git(repo: Path, *args: str) -> str:
    # The identity per command, never `git config`, and always run in `repo` (lesson
    # probe-cd-fails-into-real-repo: a probe's git writes once landed in the real checkout).
    return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                          cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def setup(tmp_path):
    """A repository with one committed change, a store of three lessons, okl on PATH as this checkout's
    code, and the stand-in reviewer as REVIEW_CMD."""
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    (repo / "ci").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "ci" / "lesson-review.sh")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\n")
    _git(repo, "commit", "-qam", "change")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "okl"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m okl "$@"\n')
    shim.chmod(0o755)
    fake = tmp_path / "fake_reviewer.py"
    fake.write_text(FAKE)
    calls = tmp_path / "calls"
    calls.mkdir()
    env = {"PATH": f"{bin_dir}:{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path),
           "PYTHONPATH": str(ROOT / "src"), "OKL_DATABASE_URL": f"sqlite:///{tmp_path / 'store.db'}",
           "OKL_BRIEFING_LOG": "0", "CALLS_DIR": str(calls), "REVIEW_BASE_REF": base,
           "REVIEW_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(fake))}", "LESSON_REVIEW_PARALLEL": "1"}
    def record(lid: str, title: str) -> None:
        subprocess.run([sys.executable, "-m", "okl", "record", "--type", "Rule", "--scope", "org", "--tags", "method",
                        "--id", lid, "--title", title, "--fix", f"the fix for {lid}", "--body", "cause: c"],
                       cwd=repo, env=env, check=True, capture_output=True, text=True)

    for lid, title in (("l-alpha", "ALPHA-TITLE: retries need a deadline"),
                       ("l-beta", "BETA-TITLE: a cache key names every input"),
                       ("l-gamma", "GAMMA-TITLE: exit codes are public API")):
        record(lid, title)

    def run(*args: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(repo / "ci" / "lesson-review.sh"), *args], cwd=repo,
                              env={**env, **extra}, capture_output=True, text=True)

    def prompts() -> list[tuple[str, str]]:
        out = []
        for f in sorted(calls.glob("call-*.txt")):
            cwd, _, prompt = f.read_text().partition("\n")
            out.append((cwd, prompt))
        return out

    return {"repo": repo, "run": run, "prompts": prompts, "tmp": tmp_path, "record": record, "calls": calls,
            "env": env}


def test_the_lesson_review_ships_with_the_kit_and_soft_passes_until_it_is_configured(tmp_path):
    """Installing the kit calls nobody's model: with no REVIEW_CMD, with one not installed, or with no
    okl to read the lessons, the step passes and says why."""
    scaffold(target=str(tmp_path), repo="r", claude_dir="dotclaude")
    script = tmp_path / "ci" / "lesson-review.sh"
    assert script.read_bytes() == SCRIPT.read_bytes(), "the kit must ship the script this repo runs"

    def run(extra: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(script)], capture_output=True, text=True, cwd=str(tmp_path),
                              env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **extra})

    r = run({})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "soft pass" in r.stdout
    assert "REVIEW_CMD" in r.stdout
    r = run({"REVIEW_CMD": "definitely-not-installed -p"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "not on PATH" in r.stderr
    r = run({"REVIEW_CMD": "cat"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "okl is not on PATH" in r.stderr
    # Asked to block, a review that could not run has not passed: each of these is "did not run" (2).
    # With no python3 a blocking job exited 0, green (found by this change's own review at a push).
    for extra in ({}, {"REVIEW_CMD": "definitely-not-installed -p"}, {"REVIEW_CMD": "cat"}):
        r = run({**extra, "LESSON_REVIEW_BLOCKING": "1"})
        assert r.returncode == 2 and "the review did not run (above): exit 2" in r.stderr, r.stdout + r.stderr
    bare = tmp_path / "no-python3"
    bare.mkdir()
    (bare / "dirname").symlink_to(shutil.which("dirname"))

    def without_python(*args: str, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run([shutil.which("bash"), str(script), *args], capture_output=True, text=True, cwd=str(tmp_path),
                              env={"PATH": str(bare), "HOME": str(tmp_path), "REVIEW_CMD": "cat", **extra})

    soft, blocking, pushing = without_python(), without_python(LESSON_REVIEW_BLOCKING="1"), without_python("--before-push")
    assert (soft.returncode, blocking.returncode, pushing.returncode) == (0, 2, 2), soft.stderr + blocking.stderr
    assert all("python3 is not on PATH" in r.stderr and r.stdout == "" for r in (soft, blocking, pushing))
    assert "LESSONS NOT REVIEWED" in pushing.stderr and "did not run" in blocking.stderr


def test_one_call_picks_and_one_fresh_call_checks_each_picked_lesson(setup):
    """The steps `okl check --change` prints, as a script makes them: the pick sees every lesson and
    the change; each check sees one lesson's full text and the path question, from an empty folder;
    an id the pick invented is left out and named."""
    r = setup["run"](PICKED=json.dumps(["l-alpha", "[l-beta]", "n_invented", "l-alpha"]),
                     VERDICTS=json.dumps({"l-alpha": "breaks", "l-beta": "holds"}),
                     REVIEW_PR_TITLE="TITLE-MARKER", GITHUB_ACTIONS="true", **{"OKL_TOKEN": "stand-in"},
                     REVIEW_REPO_DIR=str(setup["repo"]), GIT_DIR=str(setup["repo"] / ".git"),
                     LESSON_REVIEW_REPORT=str(setup["tmp"] / "report.md"))
    assert r.returncode == 0, r.stdout + r.stderr
    # The model reads PR text, so none of okl's settings or credentials reach it.
    assert not (setup["calls"] / "okl-env-seen").exists()
    calls = setup["prompts"]()
    assert all("git already points at the checkout" in p for _c, p in calls)
    assert len(calls) == 3, [p[:80] for _c, p in calls]           # one pick, two checks
    pick = [p for _c, p in calls if "--- THE LESSONS, ONE LINE EACH ---" in p]
    assert len(pick) == 1
    for marker in ("[l-alpha]", "[l-beta]", "[l-gamma]", "CHANGE-MARKER", "TITLE-MARKER", "a.py"):
        assert marker in pick[0], marker
    checks = [p for _c, p in calls if "--- THE LESSON ---" in p]
    assert len(checks) == 2
    for p in checks:
        lesson = p.split("--- END OF THE LESSON ---")[0]
        assert sum(t in lesson for t in ("ALPHA-TITLE", "BETA-TITLE", "GAMMA-TITLE")) == 1, lesson
        assert "list every path the lesson's rule covers" in p
        assert "CHANGE-MARKER" in p
    for cwd, _p in calls:
        assert not Path(cwd).resolve().is_relative_to(setup["repo"].resolve()), cwd
    report = (setup["tmp"] / "report.md").read_text()
    assert report.startswith("<!-- okl-lesson-review -->")
    assert "2 of the 2 lessons picked from 3 in scope were checked" in report
    assert "| `l-alpha` ALPHA-TITLE: retries need a deadline | **breaks** |" in report
    assert "finding for l-alpha \\| cc @\u200bsomeone (`a.py:2`)" in report     # no column break, no mention
    assert "| `l-beta` BETA-TITLE: a cache key names every input | holds |" in report
    assert "`n_invented`" in report
    assert "GAMMA" not in report.split("<details>")[0]
    assert "::warning file=a.py,line=2,title=lesson review%3A l-alpha::finding for l-alpha" in r.stdout


def test_the_pick_takes_a_number_relevant_or_all_and_refuses_anything_else(setup):
    """Ten was a cap chosen for cost, and the lesson a change broke was among the ten 0.43 of the time
    (REPORT §4bj; lesson no-arbitrary-cap-on-decision-data). `relevant`, the default since §4bt, asks for
    every lesson that bears on the change with no number and keeps all it names; `all` makes no pick call
    and checks every lesson in scope; a number still cuts the pick to that many; a value it cannot read is
    no review, said, not the default."""
    three = json.dumps(["l-alpha", "l-beta", "l-gamma"])
    holds = json.dumps({"l-alpha": "holds", "l-beta": "holds", "l-gamma": "holds"})
    one = setup["run"](PICKED=three, VERDICTS=holds, LESSON_REVIEW_PICK="1")
    assert one.returncode == 0 and "1 of the 1 lessons picked from 3 in scope were checked" in one.stdout, one.stdout
    pick = [p for _c, p in setup["prompts"]() if "--- THE LESSONS, ONE LINE EACH ---" in p]
    assert "pick the 1 this change is most likely to break" in pick[-1]
    for f in setup["calls"].glob("call-*.txt"):
        f.unlink()
    rel = setup["run"](PICKED=three, VERDICTS=holds, LESSON_REVIEW_PICK="relevant")
    assert rel.returncode == 0 and "3 of the 3 lessons picked from 3 in scope were checked" in rel.stdout, rel.stdout
    pick = [p for _c, p in setup["prompts"]() if "--- THE LESSONS, ONE LINE EACH ---" in p]
    assert len(pick) == 1 and "There is no set number" in pick[0] and "pick the " not in pick[0]
    for f in setup["calls"].glob("call-*.txt"):
        f.unlink()
    every = setup["run"](PICKED="[]", VERDICTS=holds, LESSON_REVIEW_PICK="all")
    assert every.returncode == 0 and "3 of the 3 lessons picked from 3 in scope were checked" in every.stdout, every.stdout
    calls = setup["prompts"]()
    assert len(calls) == 3 and not any("--- THE LESSONS, ONE LINE EACH ---" in p for _c, p in calls)
    for bad in ("ten", "0", "-3"):
        r = setup["run"]("--before-push", **HOLD, PICKED=three, VERDICTS=holds, LESSON_REVIEW_PICK=bad)
        assert r.returncode == 2 and "LESSONS NOT REVIEWED" in r.stderr, (bad, r.stdout + r.stderr)
        assert "must be a whole number above zero, relevant or all" in r.stdout + r.stderr, bad


def test_a_usage_limit_starts_no_more_calls_and_leaves_the_rest_for_the_next_push(setup):
    """`all` is some 307 calls on a person's own subscription, and the run kept starting them after a usage
    limit refused one (lesson eval-run-stop-at-usage-limit, the push review of #574). The first failure that
    says it hit a limit starts no further call; a check answered before it stands, and the lessons after it
    are named not checked, so the next push checks them. An ordinary failure still lets the rest run."""
    r = setup["run"](PICKED=json.dumps(["l-alpha", "l-beta", "l-gamma"]),
                     VERDICTS=json.dumps({"l-alpha": "holds", "l-beta": "LIMIT", "l-gamma": "holds"}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 of the 3 lessons picked from 3 in scope were checked" in r.stdout, r.stdout
    assert "- `l-beta`: it exited 1" in r.stdout
    assert "- `l-gamma`: not started: an earlier call hit the model's usage limit (Claude AI usage limit reached)" in r.stdout
    checked = [p for _c, p in setup["prompts"]() if "--- THE LESSON ---" in p]
    assert len(checked) == 2 and not any("[l-gamma]" in p.split("--- END OF THE LESSON ---")[0] for p in checked)
    credit = setup["run"](PICKED=json.dumps(["l-beta", "l-gamma"]), LIMIT_TEXT="Error: credit limit reached",
                          VERDICTS=json.dumps({"l-beta": "LIMIT", "l-gamma": "holds"}))
    assert "- `l-gamma`: not started: an earlier call hit the model's usage limit (Error: credit limit reached)" in (
        credit.stdout), credit.stdout


def test_the_repos_review_pick_reaches_the_review_before_a_push(setup):
    """`review_pick` in .okl/config.json is the one setting for both reviews: okl check --change reports it,
    and the script reads it there unless LESSON_REVIEW_PICK says otherwise."""
    (setup["repo"] / ".okl").mkdir(exist_ok=True)
    (setup["repo"] / ".okl" / "config.json").write_text(json.dumps({"repo": "repo", "review_pick": "all"}))
    holds = json.dumps({"l-alpha": "holds", "l-beta": "holds", "l-gamma": "holds"})
    r = setup["run"](PICKED="[]", VERDICTS=holds)
    assert r.returncode == 0 and "3 of the 3 lessons picked from 3 in scope were checked" in r.stdout, r.stdout + r.stderr
    assert not any("--- THE LESSONS, ONE LINE EACH ---" in p for _c, p in setup["prompts"]())
    # A setting okl cannot read stops okl, and LESSON_REVIEW_PICK still overrides it: it reaches okl as well.
    (setup["repo"] / ".okl" / "config.json").write_text(json.dumps({"repo": "repo", "review_pick": "ten"}))
    stopped = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=holds)
    assert "no lesson review" in stopped.stderr and "relevant or all, not 'ten'" in stopped.stderr, stopped.stderr
    over = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=holds, LESSON_REVIEW_PICK="1")
    assert over.returncode == 0 and "1 of the 1 lessons picked from 3 in scope were checked" in over.stdout, (
        over.stdout + over.stderr)
    # "²" is a digit to isdigit and not to int(): the script ended in a traceback, not its own refusal (#584).
    odd = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=holds, LESSON_REVIEW_PICK="1", REVIEW_MAX_LINES="²")
    assert odd.returncode == 0 and "Traceback" not in odd.stderr, odd.stderr     # read as the default
    odd = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=holds, LESSON_REVIEW_PICK="²")
    assert "Traceback" not in odd.stderr and "no lesson review" in odd.stderr and "relevant or all" in odd.stderr, (
        odd.stderr)


def test_a_long_change_is_cut_after_its_code_not_in_gits_path_order(setup):
    """In git's path order a change to docs/ comes before one to src/, so a long change was cut in the
    prose and the code went unseen (REPORT §4bo, #533). The cut now keeps code first, then prose, then
    drawings and data such as receipts, in git's order within each. Each file is named by git's grammar:
    a path git writes in quotes (one holding a quote) and a bare one holding ' b/' both rank by what
    they are and are named whole past the cut (lesson free-text-line-split-by-grammar)."""
    repo = setup["repo"]
    for path, text in (("art/flow.svg", "<svg>SVG-MARKER</svg>\n"),
                       ("data/receipt.json", "".join(f'{{"row": {i}, "RECEIPT": true}}\n' for i in range(40))),
                       ("docs/guide.md", "".join(f"DOC-LINE {i}\n" for i in range(40))),
                       ("docs/notes a b/more.md", "".join(f"SPLIT-DOC {i}\n" for i in range(40))),
                       ('docs/say "hi".md', "".join(f"QUOTED-DOC {i}\n" for i in range(40))),
                       ("src/app.py", "def run():\n    return 'CODE-MARKER'\n")):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "docs, a drawing and code")
    # The defect this guards: in git's own order the code is last, behind 40 lines of prose.
    names = _git(repo, "diff", "--name-only", setup["env"]["REVIEW_BASE_REF"]).splitlines()
    assert names.index("art/flow.svg") < names.index("data/receipt.json") < names.index("docs/guide.md") < names.index("src/app.py"), names
    r = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=json.dumps({"l-alpha": "holds"}), REVIEW_MAX_LINES="20")
    assert r.returncode == 0, r.stdout + r.stderr
    pick = next(p for _c, p in setup["prompts"]() if "--- THE LESSONS, ONE LINE EACH ---" in p)
    shown = pick.split("--- THE CHANGE (a diff against where it started) ---")[1].split("--- THE LESSONS")[0]
    for marker in ("CHANGE-MARKER", "CODE-MARKER"):                 # both code files, whole, inside the cut
        assert marker in shown, shown
    headers = re.findall(r"^diff --git a/\S+ b/(\S+)$", shown, re.M)
    assert headers[:3] == ["a.py", "src/app.py", "docs/guide.md"], headers
    for marker in ("DOC-LINE 39", "SPLIT-DOC", "QUOTED-DOC", "SVG-MARKER", "RECEIPT"):   # all past the cut
        assert marker not in shown, marker
    named = 'docs/notes a b/more.md, docs/say "hi".md, art/flow.svg, data/receipt.json: read them in the repository]'
    assert re.search(r"\[\.\.\. \d+ more lines are not shown, in " + re.escape(named), shown), shown


def test_a_quoted_name_keeps_its_non_ascii_bytes_when_git_writes_them_as_they_are(setup):
    """With core.quotePath false git writes café as it is inside the quotes it still uses for a quote in
    the name. Read through ASCII, the name past the cut came back with ? for its é, a file that does not
    exist (the CodeRabbit sweep before 0.24.1)."""
    repo = setup["repo"]
    _git(repo, "config", "core.quotePath", "false")
    for path, text in (("docs/guide.md", "".join(f"DOC-LINE {i}\n" for i in range(40))),
                       ('data/café "q".json', "".join(f'{{"row": {i}}}\n' for i in range(40)))):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a quoted name with a byte past ASCII")
    assert '"b/data/café \\"q\\".json"' in _git(repo, "diff", setup["env"]["REVIEW_BASE_REF"])
    r = setup["run"](PICKED=json.dumps(["l-alpha"]), VERDICTS=json.dumps({"l-alpha": "holds"}), REVIEW_MAX_LINES="20")
    assert r.returncode == 0, r.stdout + r.stderr
    pick = next(p for _c, p in setup["prompts"]() if "--- THE LESSONS, ONE LINE EACH ---" in p)
    shown = pick.split("--- THE CHANGE (a diff against where it started) ---")[1].split("--- THE LESSONS")[0]
    assert re.search(r"\[\.\.\. \d+ more lines are not shown, in "
                     + re.escape('data/café "q".json: read them in the repository]'), shown), shown


def test_a_broken_lesson_fails_the_job_only_when_told_to_block(setup):
    """A check in CI has no measured false-alarm rate, so a broken lesson blocks only with
    LESSON_REVIEW_BLOCKING=1, and a lesson with no bearing never does."""
    picks = {"PICKED": json.dumps(["l-alpha"]), "VERDICTS": json.dumps({"l-alpha": "breaks"}), "GITHUB_ACTIONS": "true"}
    r = setup["run"](**picks, LESSON_REVIEW_BLOCKING="1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "::error file=a.py,line=2,title=lesson review%3A l-alpha::" in r.stdout
    r = setup["run"](**{**picks, "VERDICTS": json.dumps({"l-alpha": "no bearing"})}, LESSON_REVIEW_BLOCKING="1")
    assert r.returncode == 0, r.stdout + r.stderr
    # Blocking, a run that checked none of its lessons did not run: 2, never a pass.
    r = setup["run"](**{**picks, "VERDICTS": json.dumps({"l-alpha": "FAIL"})}, LESSON_REVIEW_BLOCKING="1")
    assert r.returncode == 2, r.stdout + r.stderr


def test_a_check_that_fails_is_named_with_why_and_the_rest_still_report(setup):
    """A failed call and a reply with no verdict each leave a lesson unchecked, named with why: the
    failed call's exit status and last error line, as ci/review-agent.sh keeps them."""
    r = setup["run"](PICKED=json.dumps(["l-alpha", "l-beta", "l-gamma"]),
                     VERDICTS=json.dumps({"l-alpha": "FAIL", "l-beta": "holds"}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 of the 3 lessons picked from 3 in scope were checked" in r.stdout
    assert "- `l-alpha`: it exited 3: Error: connection reset" in r.stdout
    assert "- `l-gamma`: its reply held no verdict" in r.stdout
    assert "| `l-beta`" in r.stdout


@pytest.mark.parametrize("extra,says", [
    ({"PICK_REPLY": "I could not pick."}, "gave no pick"),
    ({"PICKED": json.dumps(["n_invented"])}, "named no lesson in scope"),
])
def test_no_pick_is_no_review_and_says_so(setup, extra, says):
    """A run with no pick has checked nothing: the report and an annotation say so, rather than an
    empty report a reader takes for a clean one."""
    report = setup["tmp"] / "report.md"
    r = setup["run"](**extra, GITHUB_ACTIONS="true", LESSON_REVIEW_REPORT=str(report))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "No review" in r.stdout
    assert says in r.stdout
    assert "::warning title=lesson review::no lesson review" in r.stdout
    assert len(setup["prompts"]()) == 1
    # The report is written, so a comment from an earlier run does not stand as this one's.
    assert says in report.read_text()
    assert setup["run"](**extra, LESSON_REVIEW_BLOCKING="1").returncode == 2


def test_it_reviews_uncommitted_work_as_okl_lists_it_and_nothing_when_nothing_changed(setup):
    """Run on a machine, the change is what okl lists, committed or not; with nothing changed no
    model is called."""
    head = _git(setup["repo"], "rev-parse", "HEAD")
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2\nz = 3  # UNCOMMITTED-MARKER\n")
    (setup["repo"] / "new.py").write_text("NEW-FILE-MARKER = 1\n")          # not added to git yet
    (setup["repo"] / "deps.lock").write_text("LOCKFILE-MARKER\n")          # data: left out
    r = setup["run"](PICKED=json.dumps(["l-gamma"]), VERDICTS=json.dumps({"l-gamma": "holds"}))
    assert r.returncode == 0, r.stdout + r.stderr
    for _c, p in setup["prompts"]():
        assert "UNCOMMITTED-MARKER" in p
        assert "+NEW-FILE-MARKER = 1" in p
        assert "LOCKFILE-MARKER" not in p
    _git(setup["repo"], "checkout", "--", "a.py")
    (setup["repo"] / "new.py").unlink()
    (setup["repo"] / "deps.lock").unlink()
    for f in (setup["tmp"] / "calls").glob("call-*"):
        f.unlink()
    r = setup["run"](REVIEW_BASE_REF=head)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Nothing changed since" in r.stdout
    assert setup["prompts"]() == []


def test_a_store_okl_cannot_read_is_a_warning_and_no_call(setup):
    """With no store okl can read, nothing is reviewed and the run says so, with no model call."""
    report = setup["tmp"] / "report.md"
    r = setup["run"](OKL_DATABASE_URL="", GITHUB_ACTIONS="true", LESSON_REVIEW_REPORT=str(report))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "okl could not list the change and its lessons" in r.stderr
    assert "::warning title=lesson review::no lesson review: okl could not list" in r.stdout
    assert "No review: okl could not list" in report.read_text()
    assert setup["prompts"]() == []
    assert setup["run"](OKL_DATABASE_URL="", LESSON_REVIEW_BLOCKING="1").returncode == 2


def test_a_shortened_id_resolves_to_the_one_lesson_it_ends_and_an_ambiguous_one_is_left_out(setup):
    """A model echoing `seed:pack:key` back often drops the namespace (lesson
    model-echoed-ids-get-shortened): the one id in scope that ends in it is checked, and one that
    several end in is left out and named, never guessed."""
    setup["record"]("seed:pack:l-delta", "DELTA-TITLE: a lesson from a pack")
    setup["record"]("a:l-dup", "DUP-A-TITLE")
    setup["record"]("b:l-dup", "DUP-B-TITLE")
    r = setup["run"](PICKED=json.dumps(["l-delta", "pack:l-delta", "l-dup"]),
                     VERDICTS=json.dumps({"seed:pack:l-delta": "holds"}))
    assert r.returncode == 0, r.stdout + r.stderr
    checks = [p for _c, p in setup["prompts"]() if "--- THE LESSON ---" in p]
    assert len(checks) == 1
    assert "DELTA-TITLE" in checks[0]
    assert "| `seed:pack:l-delta` DELTA-TITLE: a lesson from a pack | holds |" in r.stdout
    assert "left out: `l-dup`" in r.stdout


def test_a_verdict_is_found_past_prose_stray_braces_and_a_quoted_format_and_a_reply_without_one_is_flagged(setup):
    """The last object with a verdict is the verdict; the format quoted back is not one. A lesson whose
    reply holds none is an annotation on the pull request, not only a line in the report (lesson
    model-reply-parse-fails-open-loudly)."""
    r = setup["run"](PICKED=json.dumps(["l-alpha", "l-beta"]), NOISE="1", GITHUB_ACTIONS="true",
                     VERDICTS=json.dumps({"l-alpha": "breaks", "l-beta": "QUOTE_ONLY"}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "| `l-alpha` ALPHA-TITLE: retries need a deadline | **breaks** |" in r.stdout
    assert "- `l-beta`: its reply held no verdict" in r.stdout
    assert "::warning title=lesson review%3A l-beta not checked::its reply held no verdict" in r.stdout


def test_the_run_deadline_stops_a_slow_call_and_the_report_is_still_written(setup):
    """Each call's own timeout does not bound the run, and a CI step stopped by its host writes no
    report (lesson remote-timeout-not-a-deadline): past LESSON_REVIEW_DEADLINE the running call is
    stopped and none starts, and the report says which lessons that left unchecked."""
    report = setup["tmp"] / "report.md"
    began = time.monotonic()
    r = setup["run"](PICKED=json.dumps(["l-alpha", "l-beta"]), LESSON_REVIEW_DEADLINE="8",
                     VERDICTS=json.dumps({"l-alpha": "SLEEP", "l-beta": "holds"}), LESSON_REVIEW_REPORT=str(report))
    assert r.returncode == 0, r.stdout + r.stderr
    assert time.monotonic() - began < 40, "the slow call ran past the run's deadline"
    text = report.read_text()
    assert re.search(r"- `l-alpha`: it ran past \d+s, the run's deadline", text), text
    assert "- `l-beta`: the run's deadline (LESSON_REVIEW_DEADLINE, 8s) passed before it started" in text


def test_the_documented_defaults_and_the_ci_deadline_match_the_script():
    """The numbers the docs give for the lesson review are the script's defaults, and okl's CI sets
    the run's deadline under its step's timeout (lesson doc-claim-governs-doc-and-code)."""
    script = SCRIPT.read_text()
    default = {name: int(v) for name, v in re.findall(r'number\("([A-Z_]+)", (\d+)\)', script)}
    pick_default = re.search(
        r'PICK = pick_setting\(ENV\.get\("LESSON_REVIEW_PICK"\) or change\.get\("pick"\) or "(\w+)"\)', script)[1]
    assert pick_default == "relevant"
    words = {4: "four"}
    # What a relevant pick costs in calls is measured, not set: REPORT §4bt's median, one pick and 19 checks.
    assert "| calls a review | 11 | 20 | 307 |" in (ROOT / "evals" / "REPORT.md").read_text()
    pick, calls = "every lesson the change could break", "twenty"

    def flat(path: str) -> str:
        return " ".join((ROOT / path).read_text().replace("*", "").split())

    rows = {m[0]: m[1] for m in re.findall(r"^\| `([A-Z_]+)` \| `ci/lesson-review\.sh` \| (.*)$",
                                           (ROOT / "docs" / "SCAFFOLD.md").read_text(), re.M)}
    assert f"`{pick_default}` unless set" in rows["LESSON_REVIEW_PICK"], rows.get("LESSON_REVIEW_PICK")
    for name in ("LESSON_REVIEW_PARALLEL", "LESSON_REVIEW_TIMEOUT", "REVIEW_MAX_LINES", "LESSON_REVIEW_STATUS_WAIT"):
        assert f"{default[name]:,} unless set" in rows[name], (name, rows.get(name))
    before_push = int(re.search(r'LESSON_REVIEW_DEADLINE="\$\{LESSON_REVIEW_DEADLINE:-(\d+)\}"', script)[1])
    assert default["LESSON_REVIEW_DEADLINE"] == 0 and "none unless set" in rows["LESSON_REVIEW_DEADLINE"]
    assert f"{before_push} with `--before-push`" in rows["LESSON_REVIEW_DEADLINE"], rows["LESSON_REVIEW_DEADLINE"]
    parallel = words[default["LESSON_REVIEW_PARALLEL"]]
    costs = flat("docs/COSTS-AND-KNOBS.md")
    section = costs.split("## Lesson review before a push")[1].split("## ")[0]
    assert f"stops after {before_push} seconds" in section and f"{pick} unless `LESSON_REVIEW_PICK`" in section
    assert f"up to {default['LESSON_REVIEW_STATUS_WAIT']} seconds (`LESSON_REVIEW_STATUS_WAIT`)" in section
    assert f"about {calls} calls" in section
    assert f"picks {pick}" in costs and f"about {calls} model calls a run, {parallel} at a time" in costs
    manifest = flat("src/okl/scaffold/MANIFEST.md")
    assert f"picks {pick}" in manifest and f"About {calls} calls a run" in manifest
    assert f"pick {pick}" in flat("README.md")
    # Every other place that states what a run costs in calls: the push review of #574 found four still saying
    # eleven after the default moved, since no check read them (lesson doc-claim-governs-doc-and-code).
    for path in ("src/okl/cli/parser.py", "src/okl/cli/install.py", ".github/workflows/ci.yml",
                 "src/okl/scaffold/ci/method-gates.yml", "src/okl/scaffold/git-hooks/pre-push",
                 "docs/architecture/okl-lesson-paths.excalidraw"):
        text = flat(path).lower()
        assert f"about {calls}" in text and "eleven" not in text, path
    step = (ROOT / ".github" / "workflows" / "ci.yml").read_text().split("      - name: Lesson review\n", 1)[1]
    step = step.split("\n      - ", 1)[0]
    minutes = int(re.search(r"timeout-minutes: (\d+)", step)[1])
    deadline = int(re.search(r'LESSON_REVIEW_DEADLINE: "(\d+)"', step)[1])
    assert deadline <= minutes * 60 - 120, "the run's deadline must leave the step time to write the report"


# --- before a push ---------------------------------------------------------------------------------
BREAKS = {"PICKED": '["l-alpha", "l-beta"]', "VERDICTS": '{"l-alpha": "breaks", "l-beta": "holds"}'}
CLEAN = {"PICKED": '["l-alpha", "l-beta"]', "VERDICTS": '{"l-alpha": "holds", "l-beta": "no bearing"}'}
HOLD = {"LESSON_REVIEW_HOLD": "1"}      # in the foreground, holding the push: what "review_before_push": "hold" asks for


def _state(setup) -> Path:
    return setup["repo"] / ".git" / "okl-lesson-review"


def _forget(setup) -> None:
    """Drop what the review remembers, so the next push is a branch's first again."""
    shutil.rmtree(_state(setup), ignore_errors=True)


def _commit(setup, line: str) -> None:
    path = setup["repo"] / "a.py"
    path.write_text(path.read_text() + line + "\n")
    _git(setup["repo"], "commit", "-qam", f"add {line}")


def _wait(what, seconds: float = 30.0):
    """The first truthy answer of `what()`, asked until `seconds` pass: a review in the background
    ends on its own time."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError("the background review did not finish in time")


def _okl_set_up(setup) -> Path:
    """Give the repo an okl config, as `okl init` does, ignored by git: where a report nobody has
    read is left."""
    folder = setup["repo"] / ".okl"
    folder.mkdir(exist_ok=True)
    (folder / "config.json").write_text(json.dumps({"repo": "repo"}))
    (folder / ".gitignore").write_text("*\n")
    return folder


def test_before_a_push_a_broken_lesson_holds_the_change_once(setup):
    """The review where the work is. A session's Stop hook asks for it once, and a session that opened
    five pull requests ran it for none; a push is once per change. `--before-push` reviews the change,
    exits 1 when a lesson is reported broken, and remembers the change: pushed again as it is, it is
    not reviewed or held a second time, so a false alarm costs one push and no flag."""
    held = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert held.returncode == 1, held.stdout + held.stderr
    assert "**breaks**" in held.stdout and "1 lesson(s) reported broken (above), so this push is held" in held.stderr
    assert "push again as it is" in held.stderr and "--no-verify" in held.stderr
    assert "stops after 480 seconds" in held.stderr, "bounded by default, so the push returns"
    calls = len(setup["prompts"]())
    assert calls == 3, "one pick and one call per picked lesson"
    again = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert again.returncode == 0 and len(setup["prompts"]()) == calls, again.stdout + again.stderr
    assert "This change was reviewed" in again.stdout and "1 broken" in again.stdout and "`l-alpha`" in again.stdout
    assert "reviewed once" in again.stdout
    # What it remembers is in the repository's own git directory, never the work tree: the change, and its branch.
    assert _git(setup["repo"], "status", "--porcelain") == ""
    assert sorted(f.name[:7] for f in _state(setup).glob("*.json") if f.name.startswith("branch-")) == ["branch-"]
    assert len([f for f in _state(setup).glob("*.json") if not f.name.startswith("branch-")]) == 1
    assert not list(_state(setup).glob("*.running")), "nothing is left saying a review is under way"


def test_a_branch_is_reviewed_in_full_once_and_then_only_what_was_broken(setup):
    """A full review on every push was eleven calls a push, and a branch pushed five times paid for
    five. The first push of a branch is reviewed in full. A later push of it checks again only the
    lessons that review reported broken, with no call to pick: one call while a lesson is still
    broken, none once nothing is. Another branch starts again with a full review."""
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1
    assert len(setup["prompts"]()) == 3, "the first push: one pick and one call per picked lesson"
    # The same change in a worktree of the repo is the same change: what was remembered is shared.
    wt = setup["tmp"] / "wt"
    _git(setup["repo"], "worktree", "add", "-q", "--detach", str(wt))
    r = subprocess.run(["bash", str(wt / "ci" / "lesson-review.sh"), "--before-push"], cwd=wt,
                       env={**setup["env"], **HOLD, **BREAKS}, capture_output=True, text=True)
    assert r.returncode == 0 and "This change was reviewed" in r.stdout and len(setup["prompts"]()) == 3, r.stdout + r.stderr
    _commit(setup, "z = 3")
    earlier = {prompt for _, prompt in setup["prompts"]()}
    still = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert still.returncode == 1 and len(setup["prompts"]()) == 4, still.stdout + still.stderr
    assert "THE LESSONS, ONE LINE EACH" not in _new_prompts(setup, earlier), "no pick on a later push"
    assert "[l-alpha]" in _new_prompts(setup, earlier) and "[l-beta]" not in _new_prompts(setup, earlier)
    assert "1 of the 1 lessons this branch's first review reported broken were checked again" in still.stdout
    _commit(setup, "fixed = True")
    fixed = setup["run"]("--before-push", **HOLD, **CLEAN)
    assert fixed.returncode == 0 and len(setup["prompts"]()) == 5 and "0 broken, 1 held" in fixed.stdout, fixed.stdout
    _commit(setup, "later = 1")
    nothing = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert nothing.returncode == 0 and len(setup["prompts"]()) == 5, "nothing left broken: no call at all"
    assert "nothing is left that it reported broken, so this push adds no review" in nothing.stdout
    # Another branch is another piece of work: its first push is reviewed in full.
    _git(setup["repo"], "checkout", "-q", "-b", "another-branch")
    _commit(setup, "other = 2")
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1 and len(setup["prompts"]()) == 8


def test_before_a_push_the_review_runs_in_the_background_and_holds_nothing(setup):
    """Held for the review, every push of a new change waited about five minutes. By default the
    push goes at once and the review goes on without it. A report with a broken lesson in it is
    left where it will be read: okl adds it to the agent's next briefing, once, since a report that
    only sat in a file was one no agent read. A clean review leaves nothing to read."""
    inbox = _okl_set_up(setup) / "review-unread.md"
    started = time.monotonic()
    r = setup["run"]("--before-push", **BREAKS)
    assert r.returncode == 0 and "in the background. This push is not held" in r.stderr, r.stdout + r.stderr
    assert time.monotonic() - started < 10, "the push does not wait for the review"
    report = _wait(lambda: (_state(setup) / "last-report.md").is_file() and (_state(setup) / "last-report.md").read_text())
    assert "**breaks**" in report and "l-alpha" in report
    _wait(lambda: inbox.is_file() and not list(_state(setup).glob("*.running")))
    assert len(setup["prompts"]()) == 3
    again = setup["run"]("--before-push", **BREAKS)
    assert again.returncode == 0 and "This change was reviewed" in again.stdout and len(setup["prompts"]()) == 3

    def briefing(*args: str) -> str:
        return subprocess.run([sys.executable, "-m", "okl", "check", *args, "--format", "hook"], cwd=setup["repo"],
                              env=setup["env"], capture_output=True, text=True, check=True).stdout

    assert "lesson review of your last push" not in briefing("--path", "a.py"), "a file's briefing is about the file"
    assert inbox.is_file()
    # The hook's output is one JSON object, and the report is in the context it hands the agent.
    # Printed after the object, it made the output unparseable, and the briefing was lost with it.
    context = json.loads(briefing("--task", "add a retry to the fetch call"))["hookSpecificOutput"]["additionalContext"]
    assert "the lesson review of your last push reported this" in context and "l-alpha" in context and "**breaks**" in context
    again_context = json.loads(briefing("--task", "add a retry to the fetch call"))["hookSpecificOutput"]["additionalContext"]
    assert "lesson review of your last push" not in again_context, "once"
    assert not inbox.exists() and (inbox.parent / "review-last.md").is_file()
    # As plain text, for a person or another agent's hook, it follows the briefing the same way.
    inbox.write_text("a report nobody has read\n")
    plain = subprocess.run([sys.executable, "-m", "okl", "check", "--task", "add a retry"], cwd=setup["repo"],
                           env=setup["env"], capture_output=True, text=True, check=True).stdout
    assert "the lesson review of your last push reported this" in plain and "a report nobody has read" in plain
    assert not inbox.exists()
    # A file's briefing shows no report, in either format, and leaves it for the task briefing that will:
    # it marked the report read all the same, and the report was lost unshown (found by CI's review).
    inbox.write_text("a report nobody has read\n")
    for form in ([], ["--format", "hook"]):
        shown = subprocess.run([sys.executable, "-m", "okl", "check", "--path", "a.py", *form], cwd=setup["repo"],
                               env=setup["env"], capture_output=True, text=True, check=True).stdout
        assert "lesson review of your last push" not in shown and inbox.is_file(), form
    inbox.unlink()
    # Read without marking, and marked only when told: a briefing that fails to print keeps the report.
    from okl.client import mark_review_read, unread_review
    inbox.write_text("a report nobody has read\n")
    old_dir = Path.cwd()
    os.chdir(setup["repo"])
    try:
        assert unread_review() == "a report nobody has read" and unread_review() == "a report nobody has read"
        mark_review_read()
        assert unread_review() is None
    finally:
        os.chdir(old_dir)
    # A clean review has nothing a person or an agent must be told.
    _forget(setup)
    _commit(setup, "clean = 1")
    assert setup["run"]("--before-push", **CLEAN).returncode == 0
    _wait(lambda: any(not f.name.startswith("branch-") for f in _state(setup).glob("*.json"))
          and not list(_state(setup).glob("*.running")))
    assert not inbox.exists()


def test_a_second_push_does_not_start_a_second_review_of_the_same_change(setup):
    """In the background a push returns before its review ends, so the next push can come while it
    runs. It is told so, and starts nothing."""
    slow = {"PICKED": '["l-alpha"]', "VERDICTS": '{"l-alpha": "SLEEP"}', "SLEEP_SECONDS": "3"}
    assert setup["run"]("--before-push", **slow).returncode == 0
    second = setup["run"]("--before-push", **slow)
    assert second.returncode == 0 and "already running" in second.stdout, second.stdout + second.stderr
    _wait(lambda: not list(_state(setup).glob("*.running")) and (_state(setup) / "last-report.md").is_file())
    assert len(setup["prompts"]()) == 2, "one pick and one check: the second push called nobody"
    # A review that was killed is not one under way: the file it left names a process that is gone,
    # and the next push reviews. Counted by the file's age alone, it held every push off for minutes.
    import signal
    _forget(setup)
    _commit(setup, "killed = 1")
    assert setup["run"]("--before-push", **slow).returncode == 0
    (marker,) = _wait(lambda: list(_state(setup).glob("*.running")))
    pid = int(_wait(lambda: marker.read_text().strip()))
    os.kill(pid, signal.SIGKILL)
    _wait(lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0)
    assert marker.exists(), "killed outright, it removed nothing"
    after = setup["run"]("--before-push", **HOLD, **CLEAN)
    assert after.returncode == 0 and "already running" not in after.stdout and "0 broken" in after.stdout, after.stdout


def test_before_a_push_a_review_that_could_not_run_never_holds_it(setup, tmp_path):
    """An outage of the model must not stop work. No pick, no verdict, no reviewer, or a fault in the
    script itself ends as "did not run" (exit 2, as everywhere in okl), which the hook lets through;
    it says LESSONS NOT REVIEWED so it is not read as clean, and remembers nothing, so the next push
    tries again. Python exits 1 on its own error, which a hook would read as a hold."""
    no_pick = setup["run"]("--before-push", **HOLD, PICK_REPLY="I would rather not say.", PICKED="[]")
    assert no_pick.returncode == 2 and "LESSONS NOT REVIEWED" in no_pick.stderr, no_pick.stdout + no_pick.stderr
    failed = setup["run"]("--before-push", **HOLD, PICKED='["l-alpha"]', VERDICTS='{"l-alpha": "FAIL"}')
    assert failed.returncode == 2 and "LESSONS NOT REVIEWED" in failed.stderr, failed.stdout + failed.stderr
    assert not list(_state(setup).glob("*.json")), "nothing checked, nothing remembered"
    nowhere = str(tmp_path / "no-such-folder" / "report.md")
    fault = setup["run"]("--before-push", **HOLD, LESSON_REVIEW_REPORT=nowhere, **BREAKS)
    assert fault.returncode == 2 and "Traceback" in fault.stderr and "LESSONS NOT REVIEWED" in fault.stderr
    # A reviewer command that is not a command line fails on the line that reads it, the script's first.
    quote = setup["run"]("--before-push", **HOLD, REVIEW_CMD="python3 'unbalanced", **BREAKS)
    assert quote.returncode == 2 and "LESSONS NOT REVIEWED" in quote.stderr, quote.stdout + quote.stderr
    unset = setup["run"]("--before-push", **HOLD, REVIEW_CMD="", **BREAKS)
    assert unset.returncode == 2 and "LESSONS NOT REVIEWED" in unset.stderr and "REVIEW_CMD not set" in unset.stdout
    # The same fault outside a push is the error it is.
    assert setup["run"](LESSON_REVIEW_REPORT=nowhere, **CLEAN).returncode == 1
    # A change whose report was never kept is not remembered as reviewed: it is reviewed, and held, next time.
    assert not list(_state(setup).glob("*.json"))
    assert not list(_state(setup).glob("*.running")), "a review that died is not one under way"
    before = len(setup["prompts"]())
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1 and len(setup["prompts"]()) > before


def _runs(setup) -> list[dict]:
    path = _state(setup) / "runs.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def test_every_run_that_called_a_model_keeps_each_verdict_and_finding(setup):
    """The records keep the ids of the lessons reported broken and nothing of why, so nothing could later
    say whether a verdict was a real break, or which lesson a check judged held that a fix later showed
    broken (#129). Each run that called a model adds one line to runs.jsonl in the git directory, with
    every verdict and finding, whether it finished, held the push or ended with no verdict: its answers
    were paid for (lesson paid-call-cost-and-answer-kept). A run that called nothing adds no line."""
    repo = setup["repo"]
    held = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert held.returncode == 1, held.stdout + held.stderr
    (line,) = _runs(setup)
    assert (line["head"], line["base"]) == (_git(repo, "rev-parse", "HEAD"), setup["env"]["REVIEW_BASE_REF"])
    assert (line["branch"], line["again"], line["in_scope"], line["picked"]) == (
        _git(repo, "rev-parse", "--abbrev-ref", "HEAD"), False, 3, ["l-alpha", "l-beta"])
    assert [(f["id"], f["verdict"], f["file"], f["line"]) for f in line["findings"]] == [
        ("l-alpha", "breaks", "a.py", 2), ("l-beta", "holds", "a.py", 2)]
    assert line["findings"][0]["finding"] == "finding for l-alpha | cc @someone", "kept as the checker said it"
    assert line["unfinished"] == [] and isinstance(line["seconds"], int) and "ended" not in line
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", line["at"])
    (made,) = [json.loads(p.read_text()) for p in _state(setup).glob("*.json") if not p.name.startswith("branch-")]
    assert re.fullmatch(r"[0-9a-f]{16}", line["run"]) and made["run"] == line["run"], "the record names its line"
    assert _git(repo, "status", "--porcelain") == "", "kept in the git directory, never the work tree"
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 0 and len(_runs(setup)) == 1, \
        "the same change again calls no model and adds no line"
    _commit(setup, "z = 3")
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1
    again = _runs(setup)[-1]
    assert again["again"] and again["picked"] == ["l-alpha"] and [f["id"] for f in again["findings"]] == ["l-alpha"]
    # A run left unfinished keeps what it got, and says what it did not.
    _forget(setup)
    _commit(setup, "w = 4")
    partly = setup["run"]("--before-push", **HOLD, PICKED='["l-alpha", "l-beta"]',
                          VERDICTS='{"l-alpha": "FAIL", "l-beta": "holds"}')
    assert partly.returncode == 0, partly.stdout + partly.stderr
    (line,) = _runs(setup)
    assert [(f["id"], f["verdict"]) for f in line["findings"]] == [("l-beta", "holds")]
    assert [u["id"] for u in line["unfinished"]] == ["l-alpha"] and "exited 3" in line["unfinished"][0]["why"]
    # No verdict at all, and no pick: the calls were made, so each run has its line, saying how it ended.
    _forget(setup)
    none = setup["run"]("--before-push", **HOLD, PICKED='["l-alpha"]', VERDICTS='{"l-alpha": "FAIL"}')
    assert none.returncode == 2 and _runs(setup)[-1]["findings"] == [] and len(_runs(setup)[-1]["unfinished"]) == 1
    _forget(setup)
    no_pick = setup["run"]("--before-push", **HOLD, PICK_REPLY="I would rather not say.", PICKED="[]")
    assert no_pick.returncode == 2 and len(_runs(setup)) == 1
    assert _runs(setup)[0]["picked"] == [] and _runs(setup)[0]["ended"] == "the call that picks the lessons to check gave no pick"
    # A fault in the script after the calls keeps their line too.
    _forget(setup)
    nowhere = str(setup["tmp"] / "no-such-folder" / "report.md")
    fault = setup["run"]("--before-push", **HOLD, LESSON_REVIEW_REPORT=nowhere, **BREAKS)
    assert fault.returncode == 2 and [f["verdict"] for f in _runs(setup)[0]["findings"]] == ["breaks", "holds"]


def test_a_run_stopped_by_a_fault_or_a_signal_keeps_each_answer_it_had(setup):
    """Each check is kept in the run's line as it answers, so a run that stops partway keeps what its
    calls answered (lesson paid-call-cost-and-answer-kept): a check that fails leaves its own lesson
    unchecked and the others' answers stand; a line left without its end by an earlier write does not
    swallow the next. Signals are tested below."""
    state = _state(setup)
    state.mkdir(parents=True)
    (state / "runs.jsonl").write_text('{"at": "2026-12-01T00:00:00Z", "cut')     # a write cut short
    okl = setup["tmp"] / "bin" / "okl-gone"
    shutil.copy(setup["tmp"] / "bin" / "okl", okl)
    failed = setup["run"]("--before-push", **HOLD, PICKED='["l-alpha", "l-beta"]', LESSON_REVIEW_OKL=str(okl),
                          UNLINK=str(okl), VERDICTS='{"l-alpha": "UNLINK:holds", "l-beta": "holds"}')
    cut, kept = (state / "runs.jsonl").read_text().splitlines()
    assert cut.endswith('"cut'), "the cut line is left as it was, and the run's line is one of its own"
    line = json.loads(kept)
    assert [(f["id"], f["verdict"]) for f in line["findings"]] == [("l-alpha", "holds")], failed.stdout + failed.stderr
    assert [u["id"] for u in line["unfinished"]] == ["l-beta"] and "its check failed" in line["unfinished"][0]["why"]
    assert line["explanation"] == ["it adds a line to a.py"] and line["named_out_of_scope"] == []


def _review(setup, **env) -> tuple[subprocess.Popen, Path]:
    """The review before a push, held in the foreground, started and left running; and the file its
    stderr goes to, read while it runs."""
    err = setup["tmp"] / "review-stderr.txt"
    with err.open("w") as f:
        p = subprocess.Popen(["bash", str(setup["repo"] / "ci" / "lesson-review.sh"), "--before-push"],
                             cwd=setup["repo"], env={**setup["env"], **HOLD, **env},
                             stdout=subprocess.DEVNULL, stderr=f)
    return p, err


def _signalled(p: subprocess.Popen, err: Path, signum: int) -> None:
    """Signal the run, and return once its handler has said it took the signal: a test that went on
    sooner raced the handler, which runs in the run's main thread only."""
    p.send_signal(signum)
    _wait(lambda: f"stopped by signal {int(signum)}:" in err.read_text())


def _asked(setup, lesson_id: str) -> bool:
    """Whether the review has called the model to check `lesson_id`."""
    return any(f"[{lesson_id}]" in prompt.split("--- END OF THE LESSON ---")[0] for _, prompt in setup["prompts"]()
               if "--- THE LESSONS, ONE LINE EACH ---" not in prompt)        # the pick names every lesson


ONE_AT_A_TIME = {"LESSON_REVIEW_PARALLEL": "1", "PICKED": '["l-alpha", "l-beta", "l-gamma"]',
                 "VERDICTS": '{"l-alpha": "holds", "l-beta": "WAIT:holds", "l-gamma": "holds"}'}


def test_a_signal_starts_no_call_and_keeps_the_answers_of_the_calls_under_way(setup):
    """A signal used to end the run at once: a call under way was paid for and its answer thrown away, and
    the next push paid for it again (lesson paid-call-cost-and-answer-kept, push review on #562). Now the
    first starts no more calls, lets the one under way answer, and the run ends with the signal's code, its
    line saying so and no review left marked as under way."""
    p, err = _review(setup, **ONE_AT_A_TIME, WAIT_FOR="go")
    with _ended_if_it_fails(p):
        _wait(lambda: _asked(setup, "l-beta"))
        _signalled(p, err, signal.SIGTERM)
        (setup["calls"] / "go").write_text("")            # l-beta answers once the signal is in
        assert p.wait(timeout=30) == 2, err.read_text()
    (line,) = _runs(setup)
    assert [(f["id"], f["verdict"]) for f in line["findings"]] == [("l-alpha", "holds"), ("l-beta", "holds")]
    assert [(u["id"], u["why"]) for u in line["unfinished"]] == [
        ("l-gamma", f"the run was stopped by signal {int(signal.SIGTERM)} before this call")]
    assert line["ended"] == f"stopped by signal {int(signal.SIGTERM)}: no call started after it"
    assert not _asked(setup, "l-gamma"), "no call after the signal"
    assert not list(_state(setup).glob("*.running")), "a review stopped is no longer under way"


def test_a_second_signal_ends_the_run_now_with_what_it_had(setup):
    """Asked twice, the run does not wait for the call under way: it keeps what had answered and ends."""
    p, err = _review(setup, **ONE_AT_A_TIME, WAIT_FOR="go")
    with _ended_if_it_fails(p):
        try:
            _wait(lambda: _asked(setup, "l-beta"))
            _signalled(p, err, signal.SIGTERM)
            p.send_signal(signal.SIGTERM)
            code = p.wait(timeout=30)
        finally:
            (setup["calls"] / "go").write_text("")         # the call left behind answers and ends
    assert code == 2, err.read_text()
    (line,) = _runs(setup)
    assert [(f["id"], f["verdict"]) for f in line["findings"]] == [("l-alpha", "holds")]
    assert line["ended"].startswith("stopped by a second signal "), line["ended"]
    assert not list(_state(setup).glob("*.running"))


def test_a_signal_the_caller_ignores_stays_ignored(setup):
    """`nohup` leaves SIGHUP ignored so a run outlives its terminal; a handler put in its place ended it
    (lesson process-group-kill-costs-interrupts, push review on #562). Ignored, it ends nothing."""
    p = subprocess.Popen(["bash", str(setup["repo"] / "ci" / "lesson-review.sh"), "--before-push"],
                         cwd=setup["repo"], env={**setup["env"], **HOLD, **ONE_AT_A_TIME, "WAIT_FOR": "go"},
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))     # what nohup does
    with _ended_if_it_fails(p):
        _wait(lambda: _asked(setup, "l-beta"))
        p.send_signal(signal.SIGHUP)
        (setup["calls"] / "go").write_text("")
        out, err = p.communicate(timeout=30)
    assert p.returncode == 0, out + err
    (line,) = _runs(setup)
    assert [f["id"] for f in line["findings"]] == ["l-alpha", "l-beta", "l-gamma"] and "ended" not in line


def _holds_open(pid: int, path: Path, proc: Path = Path("/proc")) -> bool:
    """Whether process `pid` has `path` open: /proc where there is one, lsof elsewhere. A descriptor the
    process closes while its list is read, or a process that ends meanwhile, holds nothing. On CI for #618
    os.path.realpath found /proc/<pid>/fd/3 a link, then found it gone, raised FileNotFoundError, and failed
    the signal test below on a run that had done nothing wrong."""
    fds = proc / str(pid) / "fd"
    if fds.is_dir():
        want = os.path.realpath(path)
        return any(_resolved(fd) == want for fd in _listed(fds))
    return str(pid) in subprocess.run(["lsof", "-t", "--", str(path)], capture_output=True, text=True).stdout.split()


def _listed(fds: Path) -> list[Path]:
    """The descriptors in a process's fd folder; none when the process ended while they were listed."""
    try:
        return list(fds.iterdir())
    except OSError:
        return []


def _resolved(fd: Path) -> str | None:
    """The file a descriptor's link names, read in one call (realpath reads it twice, and CI's race came
    between the two); None when the descriptor closed after it was listed."""
    try:
        return str(fd.readlink())
    except OSError:
        return None


@contextlib.contextmanager
def _ended_if_it_fails(p: subprocess.Popen):
    """End and reap `p` when the block raises. On CI for #618 the signal test below gave up on its run and
    left it going with its pipes open; collected later, they failed the next test that worker ran
    (test_init_wires_the_review_before_a_push_itself), which had nothing to do with it."""
    try:
        yield p
    except BaseException:
        p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=30)
        raise


def test_a_descriptor_closed_after_it_was_listed_reads_as_none_and_an_open_one_as_its_file(tmp_path):
    """The race CI hit, through the real call: a descriptor listed and then closed is a link that is no
    longer there, and reading it is a FileNotFoundError, which now reads as nothing rather than failing."""
    target = tmp_path / "runs.jsonl.lock"
    target.write_text("")
    (tmp_path / "4").symlink_to(target)
    assert _resolved(tmp_path / "3") is None
    assert _resolved(tmp_path / "4") == str(target)


def test_a_process_that_ends_while_its_descriptors_are_listed_has_none(tmp_path):
    """The same race one level up, through the real call: its fd folder gone between the check and the listing."""
    assert _listed(tmp_path / "proc" / "41" / "fd") == []


def test_a_process_holds_the_file_one_of_its_descriptors_names(tmp_path):
    """A made /proc: the descriptor that names the file answers, past ones that name others."""
    target, fds = tmp_path / "runs.jsonl.lock", tmp_path / "proc" / "41" / "fd"
    target.write_text("")
    fds.mkdir(parents=True)
    (fds / "3").symlink_to(tmp_path / "another")
    assert _holds_open(41, target, tmp_path / "proc") is False
    (fds / "4").symlink_to(os.path.realpath(target))
    assert _holds_open(41, target, tmp_path / "proc") is True


def test_a_run_the_test_gives_up_on_is_ended_and_its_pipes_closed():
    """What the signal test does when its wait fails: no run left going, no pipe left open for the next
    test to be blamed for."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with pytest.raises(AssertionError, match="gave up"), _ended_if_it_fails(p):
        raise AssertionError("gave up")
    assert p.returncode is not None and p.stdout.closed and p.stderr.closed


def test_a_signal_that_comes_while_the_line_is_written_waits_for_it(setup):
    """A signal that came while the runs log's line was being written stopped the run part way: the line
    had already been taken to be written, so the handler found nothing to keep, and every answer was lost
    (review on #562). Now the signal waits for the line. The test holds the log's lock, so the run stops
    inside the write, signals it there, then lets it go."""
    fcntl = pytest.importorskip("fcntl")
    if not Path("/proc/self/fd").is_dir() and shutil.which("lsof") is None:
        pytest.skip("no /proc and no lsof to see the run reach the write")
    state = _state(setup)
    state.mkdir(parents=True, exist_ok=True)
    lock_path = state / "runs.jsonl.lock"
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = subprocess.Popen(["bash", str(setup["repo"] / "ci" / "lesson-review.sh"), "--before-push"],
                             cwd=setup["repo"], env={**setup["env"], **HOLD, "PICKED": '["l-alpha"]',
                                                     "VERDICTS": '{"l-alpha": "holds"}'},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        with _ended_if_it_fails(p):
            try:
                assert _wait(lambda: p.poll() is None and _holds_open(p.pid, lock_path)), "never reached the write"
                p.send_signal(signal.SIGTERM)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            out, err = p.communicate(timeout=30)
    assert p.returncode == 2, out + err
    (line,) = _runs(setup)
    assert [(f["id"], f["verdict"]) for f in line["findings"]] == [("l-alpha", "holds")]
    assert not list(state.glob("*.running")), "a review stopped is no longer under way"


def test_the_runs_log_is_not_written_through_a_link_and_a_write_that_fails_changes_nothing(setup):
    """The log is opened without following a link, so a link put in its place is not written through;
    the run says it could not keep its line, and ends as it would have."""
    state = _state(setup)
    state.mkdir(parents=True)
    target = setup["tmp"] / "elsewhere.txt"
    target.write_text("")
    (state / "runs.jsonl").symlink_to(target)
    r = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert r.returncode == 1 and "findings could not be kept" in r.stderr, r.stdout + r.stderr
    assert target.read_text() == ""


def test_a_review_run_by_hand_counts_for_the_push_and_is_otherwise_unchanged(setup):
    """Without the flag nothing is remembered: CI reviews every push it is given, as before. Asked to
    remember (LESSON_REVIEW_ONCE=1), a review run by hand before the push counts for it, which is how
    an agent whose tool gives a command two minutes gets the review done outside the push."""
    assert setup["run"](**BREAKS).returncode == 0 and setup["run"](**BREAKS).returncode == 0
    assert len(setup["prompts"]()) == 6, "no memory without the flag"
    by_hand = setup["run"](LESSON_REVIEW_ONCE="1", **BREAKS)
    assert by_hand.returncode == 0 and "**breaks**" in by_hand.stdout, "it reports, and holds nothing"
    pushed = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert pushed.returncode == 0 and "This change was reviewed" in pushed.stdout and len(setup["prompts"]()) == 9
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nw = 4\n")
    _git(setup["repo"], "commit", "-qam", "another change")
    timed = setup["run"]("--before-push", **HOLD, LESSON_REVIEW_DEADLINE="60", **CLEAN)
    assert timed.returncode == 0 and "stops after 60 seconds" in timed.stderr, timed.stdout + timed.stderr


def _path_without_okl(tmp: Path) -> str:
    """A PATH with python3 and the system's tools and no `okl`, whatever this machine's holds: pip puts
    okl beside python, so python's own folder cannot be on it."""
    bare = tmp / "bare-bin"
    bare.mkdir(exist_ok=True)
    (bare / "python3").write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    (bare / "python3").chmod(0o755)
    path = f"{bare}:/usr/bin:/bin"
    assert shutil.which("okl", path=path) is None and shutil.which("git", path=path), "needs git and no okl"
    return path


def _new_prompts(setup, before: set) -> str:
    """The text of the prompts made since `before` (a set of earlier ones): they are kept in files
    with random names, so their order says nothing about when they were made."""
    return "\n".join(prompt for _, prompt in setup["prompts"]() if prompt not in before)


def test_before_a_push_only_what_is_committed_is_reviewed(setup):
    """A push carries commits. The review after writing reads the work in progress, and read that way
    before a push an uncommitted edit or a scratch file decided whether the push was held and what
    counted as the same change (found by the first real run of this mode, against the lesson that a
    verdict on what ships reads what is committed)."""
    repo = setup["repo"]
    assert setup["run"]("--before-push", **HOLD, **CLEAN).returncode == 0
    calls = len(setup["prompts"]())
    (repo / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nNOT_COMMITTED = True\n")
    (repo / "scratch.py").write_text("SCRATCH_FILE = 1\n")
    again = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert again.returncode == 0 and "This change was reviewed" in again.stdout and len(setup["prompts"]()) == calls
    _git(repo, "commit", "-qam", "commit the edit, not the scratch file")
    _forget(setup)
    earlier = {prompt for _, prompt in setup["prompts"]()}
    held = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert held.returncode == 1, held.stdout + held.stderr
    seen = _new_prompts(setup, earlier)
    assert "NOT_COMMITTED" in seen and "SCRATCH_FILE" not in seen and "scratch.py" not in seen
    # Outside a push, the same script still reads the work in progress, as the review after writing does.
    earlier = {prompt for _, prompt in setup["prompts"]()}
    assert setup["run"](**CLEAN).returncode == 0
    assert "SCRATCH_FILE" in _new_prompts(setup, earlier)
    # A lesson that governs the scratch file is not put at the head of what the pick reads either: which
    # lessons govern the change is asked of the committed files (found by the mode's third real run).
    setup["record"]("l-scratch", "SCRATCH-TITLE: governs a scratch file")
    subprocess.run([sys.executable, "-m", "okl", "update", "l-scratch", "--files", "scratch.py"], cwd=repo,
                   env=setup["env"], check=True, capture_output=True, text=True)
    (repo / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nNOT_COMMITTED = True\nmore = 1\n")
    _git(repo, "commit", "-qam", "one more commit")
    _forget(setup)
    earlier = {prompt for _, prompt in setup["prompts"]()}
    setup["run"]("--before-push", **HOLD, **CLEAN)
    pick = next(p for p in _new_prompts(setup, earlier).split("--- END OF THE LESSON ---") if "THE LESSONS, ONE LINE EACH" in p)
    listed = pick.split("THE LESSONS, ONE LINE EACH")[1]
    assert listed.index("[l-alpha]") < listed.index("[l-scratch]"), "id order: the scratch file moved nothing forward"
    earlier = {prompt for _, prompt in setup["prompts"]()}
    setup["run"](**CLEAN)
    listed = next(p for _, p in setup["prompts"]() if p not in earlier and "THE LESSONS, ONE LINE EACH" in p)
    listed = listed.split("THE LESSONS, ONE LINE EACH")[1]
    assert listed.index("[l-scratch]") < listed.index("[l-alpha]"), "outside a push the work in progress counts, as before"
    # Nothing committed since the base: nothing to review, and no model is called.
    before = len(setup["prompts"]())
    nothing = setup["run"]("--before-push", **HOLD, REVIEW_BASE_REF="HEAD", **BREAKS)
    assert nothing.returncode == 0 and "Nothing is committed since" in nothing.stdout and len(setup["prompts"]()) == before


def test_the_reviewer_and_okl_are_read_as_command_lines(setup, tmp_path):
    """A hook runs without the shell's PATH: a GUI git client, an IDE, an agent. The script asked for
    a bare `okl`, so there the review was skipped while the same hook's drift gate, which resolves
    okl in layers, ran (found by the first real run, against the lesson on resolving a CLI from a
    hook). okl is taken as the command line the hook resolved, and a reviewer in a folder with a
    space in its name is no longer "not on PATH", the cut at the first space that #140 was."""
    no_okl = {"PATH": _path_without_okl(tmp_path)}
    skipped = setup["run"]("--before-push", **HOLD, **no_okl, **BREAKS)
    assert skipped.returncode == 2 and "okl is not on PATH" in skipped.stderr and "LESSONS NOT REVIEWED" in skipped.stderr
    assert setup["run"](**no_okl, **BREAKS).returncode == 0, "outside a push it passes softly, as before"
    assert setup["prompts"]() == []
    resolved = setup["run"]("--before-push", **HOLD, LESSON_REVIEW_OKL=f"{shlex.quote(sys.executable)} -m okl", **no_okl, **BREAKS)
    assert resolved.returncode == 1 and len(setup["prompts"]()) == 3, resolved.stdout + resolved.stderr
    spaced = tmp_path / "my tools"; spaced.mkdir()
    reviewer = spaced / "reviewer"
    reviewer.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(setup['tmp'] / 'fake_reviewer.py'))}\n")
    reviewer.chmod(0o755)
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nq = 9\n")
    _git(setup["repo"], "commit", "-qam", "another change")
    _forget(setup)
    r = setup["run"]("--before-push", **HOLD, REVIEW_CMD=shlex.quote(str(reviewer)), **BREAKS)
    assert r.returncode == 1 and len(setup["prompts"]()) == 6, r.stdout + r.stderr


def _older_git(tmp: Path) -> str:
    """A PATH whose git answers as git 2.30 does: it prints an option it does not know, here
    --path-format, back as a line of its answer, then answers the rest."""
    folder = tmp / "older-git"
    folder.mkdir(exist_ok=True)
    (folder / "git").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do case "$a" in --path-format=*) echo "$a";; esac; done\n'
        'n=$#; i=0\n'
        'while [ $i -lt $n ]; do a=$1; shift; i=$((i+1)); case "$a" in --path-format=*) ;; *) set -- "$@" "$a";; esac; done\n'
        f'exec {shlex.quote(shutil.which("git"))} "$@"\n')
    (folder / "git").chmod(0o755)
    return f"{folder}:{os.environ['PATH']}"


def test_the_review_keeps_its_state_in_the_git_directory_under_an_older_git(setup):
    """Found by running it for real: the first git on the machine was 2.30, which does not know
    `--path-format` and prints it back, so three real reviews kept what they remembered in a folder
    named after the option, in the work tree, and none was ever found again. The suite's git was
    newer, so it passed. Under a git that answers the old way, the state is in the git directory, a
    change is remembered, and a worktree's push finds the repo's settings."""
    path = _older_git(setup["tmp"])
    probe = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=setup["repo"],
                           env={**setup["env"], "PATH": path}, capture_output=True, text=True).stdout
    assert probe.startswith("--path-format=absolute\n"), "the stand-in must answer as the older git does"
    held = setup["run"]("--before-push", **HOLD, **BREAKS, PATH=f"{setup['tmp'] / 'bin'}:{path}")
    assert held.returncode == 1, held.stdout + held.stderr
    assert len([f for f in _state(setup).glob("*.json")]) == 2, "the change and its branch, in .git"
    assert not [f for f in setup["repo"].iterdir() if f.name.startswith("--path-format")], "nothing in the work tree"
    again = setup["run"]("--before-push", **HOLD, **BREAKS, PATH=f"{setup['tmp'] / 'bin'}:{path}")
    assert again.returncode == 0 and "This change was reviewed" in again.stdout
    # git's hook, in a worktree of the repo: the settings are the main checkout's, found without the option.
    push, pushed = _hooked(setup)
    _forget(setup)
    wt = setup["tmp"] / "pushed-from-a-worktree"
    _git(setup["repo"], "worktree", "add", "-q", "-b", "in-a-worktree", str(wt))
    (wt / "a.py").write_text((wt / "a.py").read_text() + "from_worktree = 1\n")
    _git(wt, "commit", "-qam", "a change made in a worktree")
    env = {**setup["env"], **BREAKS, "OKL_BIN": f"{sys.executable} -m okl", "PATH": f"{setup['tmp'] / 'bin'}:{path}"}
    env.pop("REVIEW_CMD")
    r = subprocess.run(["git", "push", "-q", "origin", "HEAD:refs/heads/from-worktree"], cwd=wt, env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "so this push is held" in r.stdout + r.stderr, r.stdout + r.stderr


def _hooked(setup, review: bool | str = "hold", cmd: bool = True):
    """The setup's repo with a remote to push to, okl's pre-push hook where git runs it, and the
    repo's config asking for the review: "hold" to hold the push for it, True for the default, in
    the background. Returns a `push` that goes through git."""
    repo, env = setup["repo"], dict(setup["env"])
    remote = setup["tmp"] / "remote.git"
    if not remote.exists():
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
        _git(repo, "remote", "add", "origin", str(remote))
        hook = repo / ".git" / "hooks" / "pre-push"
        shutil.copy(ROOT / "src" / "okl" / "scaffold" / "git-hooks" / "pre-push", hook)
        hook.chmod(0o755)
    config = {"repo": "r", "review_before_push": review}
    if cmd:
        config["review_cmd"] = env["REVIEW_CMD"]
    (repo / ".okl").mkdir(exist_ok=True)
    (repo / ".okl" / "config.json").write_text(json.dumps(config))
    (repo / ".okl" / ".gitignore").write_text("*\n")
    env.pop("REVIEW_CMD")          # the hook reads the reviewer from the config
    env["OKL_BIN"] = f"{sys.executable} -m okl"

    def push(**extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "push", "-q",
                               "origin", "HEAD:main"], cwd=repo, env={**env, **extra}, capture_output=True, text=True)

    def pushed() -> bool:
        there = subprocess.run(["git", "--git-dir", str(remote), "rev-parse", "-q", "--verify", "refs/heads/main"],
                               capture_output=True, text=True).stdout.strip()
        return there == _git(repo, "rev-parse", "HEAD")

    return push, pushed


def test_gits_pre_push_hook_runs_the_review_where_the_repo_asks_for_it(setup):
    """Through git itself, asked to hold ("review_before_push": "hold"): a push whose change breaks a
    lesson is refused and nothing reaches the remote; pushed again it goes, without a second review.
    A commit on top checks that lesson again, and goes when it holds. The hook reads the reviewer
    from the config."""
    push, pushed = _hooked(setup)
    held = push(**BREAKS)
    said = held.stdout + held.stderr
    assert held.returncode != 0 and "so this push is held" in said and "**breaks**" in said, said
    assert not pushed() and len(setup["prompts"]()) == 3
    again = push(**BREAKS)
    assert again.returncode == 0 and pushed() and len(setup["prompts"]()) == 3, again.stdout + again.stderr
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nz = 3\n")
    _git(setup["repo"], "commit", "-qam", "more")
    clean = push(**CLEAN)
    assert clean.returncode == 0 and pushed() and len(setup["prompts"]()) == 4, clean.stdout + clean.stderr
    # The hook hands the script the okl it resolved (OKL_BIN here), so the review runs where no `okl` is on PATH.
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nz = 3\nk = 5\n")
    _git(setup["repo"], "commit", "-qam", "more again")
    _forget(setup)
    bare = push(PATH=_path_without_okl(setup["tmp"]), **BREAKS)
    assert bare.returncode != 0 and not pushed() and len(setup["prompts"]()) == 7, bare.stdout + bare.stderr


def test_gits_pre_push_hook_reviews_in_the_background_and_shows_the_report_at_the_next_push(setup):
    """The default ("review_before_push": true). The push reaches the remote at once, whatever the
    review will say. The report with the broken lesson is printed at the next push, once, for a
    person at a terminal; an agent gets it from okl's next briefing when that comes first."""
    push, pushed = _hooked(setup, review=True)
    inbox = setup["repo"] / ".okl" / "review-unread.md"
    first = push(**BREAKS)
    assert first.returncode == 0 and pushed(), first.stdout + first.stderr
    assert "in the background. This push is not held" in first.stderr
    _wait(lambda: inbox.is_file() and not list(_state(setup).glob("*.running")))
    assert len(setup["prompts"]()) == 3
    _commit(setup, "next = 1")
    second = push(**CLEAN)
    assert second.returncode == 0 and pushed(), second.stdout + second.stderr
    assert "the lesson review of your last push reported:" in second.stderr and "**breaks**" in second.stderr
    assert "l-alpha" in second.stderr and not inbox.exists() and (inbox.parent / "review-last.md").is_file()
    _wait(lambda: not list(_state(setup).glob("*.running")) and len(setup["prompts"]()) == 4)
    _commit(setup, "third = 1")
    third = push(**CLEAN)
    assert third.returncode == 0 and "of your last push reported" not in third.stderr, "shown once"


def test_gits_pre_push_hook_reviews_nothing_unless_asked_and_never_blocks_on_setup(setup):
    """Off by default: it calls a model about eleven times and takes minutes. One push can turn it on
    or off (OKL_REVIEW_BEFORE_PUSH). Asked for with no reviewer named, or with the script not in the
    repo, it says LESSONS NOT REVIEWED and the push goes."""
    push, pushed = _hooked(setup, review=False)
    assert push(**BREAKS).returncode == 0 and pushed() and setup["prompts"]() == [], "off: no model is called"

    def commit(n: int) -> None:
        (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\n" + "".join(f"v{i} = {i}\n" for i in range(n)))
        _git(setup["repo"], "commit", "-qam", f"change {n}")

    commit(1)
    forced = push(OKL_REVIEW_BEFORE_PUSH="hold", **BREAKS)
    assert forced.returncode != 0 and not pushed() and len(setup["prompts"]()) == 3, forced.stdout + forced.stderr
    push, pushed = _hooked(setup)
    commit(2)
    assert push(OKL_REVIEW_BEFORE_PUSH="0", **BREAKS).returncode == 0 and pushed() and len(setup["prompts"]()) == 3
    push, pushed = _hooked(setup, cmd=False)
    commit(3)
    unnamed = push(**BREAKS)
    assert unnamed.returncode == 0 and pushed() and "LESSONS NOT REVIEWED" in unnamed.stderr and "review_cmd" in unnamed.stderr
    # A copy of the script from before this mode would run a plain review, with nothing remembered,
    # held or timed: the kit never replaces a copy the repo has. The hook says so and pushes.
    push, pushed = _hooked(setup)
    real = (setup["repo"] / "ci" / "lesson-review.sh").read_text()
    (setup["repo"] / "ci" / "lesson-review.sh").write_text(real.replace("--before-push", "--some-older-flag"))
    _git(setup["repo"], "commit", "-qam", "an older review script")
    older = push(**BREAKS)
    assert older.returncode == 0 and pushed() and "from before the review" in older.stderr and "okl scaffold --force" in older.stderr
    assert len(setup["prompts"]()) == 3
    (setup["repo"] / "ci" / "lesson-review.sh").write_text(real)
    _git(setup["repo"], "commit", "-qam", "the current review script")
    # A push of some other commit than the checked-out one is not this change: not reviewed, and pushed.
    side = _git(setup["repo"], "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "another branch's commit")
    other = subprocess.run(["git", "push", "-q", "origin", f"{side}:refs/heads/side"], cwd=setup["repo"],
                           env={**setup["env"], **BREAKS, "OKL_BIN": f"{sys.executable} -m okl"}, capture_output=True, text=True)
    assert other.returncode == 0 and "not of the checked-out commit" in other.stderr and len(setup["prompts"]()) == 3
    # A git client's PATH with no python3: the setting is still read, and the review, which needs
    # python3, says it did not run. Read with python3 alone, the setting was silently off there.
    bare = setup["tmp"] / "no-python"; bare.mkdir()
    for tool in ("bash", "git", "sed", "grep", "awk", "cat", "dirname"):
        (bare / tool).symlink_to(shutil.which(tool))
    config = setup["repo"] / ".okl" / "config.json"
    config.write_text(json.dumps(json.loads(config.read_text()), indent=2) + "\n")      # a key a line, as okl writes it
    (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\nno_python = 1\n")
    _git(setup["repo"], "commit", "-qam", "pushed from a client with no python3")
    quiet = push(PATH=str(bare), **BREAKS)
    assert quiet.returncode == 0 and pushed(), quiet.stdout + quiet.stderr
    assert "python3 is not on PATH" in quiet.stderr and "LESSONS NOT REVIEWED" in quiet.stderr, quiet.stderr
    # A review script that dies of something else (exit 3 here) is not a held push: only its exit 1 is.
    push, pushed = _hooked(setup, review=True)
    (setup["repo"] / "ci" / "lesson-review.sh").write_text("#!/usr/bin/env bash\n# --before-push\nexit 3\n")
    _git(setup["repo"], "commit", "-qam", "a review script that dies")
    assert push(**BREAKS).returncode == 0 and pushed()
    (setup["repo"] / "ci" / "lesson-review.sh").write_text(real)
    _git(setup["repo"], "commit", "-qam", "the review script again")
    push, pushed = _hooked(setup)
    (setup["repo"] / "ci" / "lesson-review.sh").rename(setup["repo"] / "ci" / "moved.sh")
    _git(setup["repo"], "add", "-A"); _git(setup["repo"], "commit", "-qm", "the script is gone")
    gone = push(**BREAKS)
    assert gone.returncode == 0 and pushed() and "LESSONS NOT REVIEWED" in gone.stderr and "okl scaffold" in gone.stderr
    assert len(setup["prompts"]()) == 3


def test_init_says_when_the_review_before_a_push_is_on_and_cannot_run(tmp_path, monkeypatch, capsys):
    """The setting is two lines in a config; what runs it is a hook and a script, each of which okl
    keeps when it is another tool's or an older copy. Each case left the setting on and doing nothing
    until a push went unreviewed (found by the first real run, against the lesson that a feature in an
    okl-owned file must check the copy that is there). init says which, and nothing when all is well
    or the setting is off."""
    from okl.cli import install
    _git(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    on = {"review_before_push": True}
    install._say_review_before_push({"review_before_push": "hold"})
    assert "no pre-push hook here runs it" in capsys.readouterr().out, "asked to hold, it is on as well"
    install._say_review_before_push({})
    install._say_review_before_push({"review_before_push": False})
    assert capsys.readouterr().out == "", "off: nothing to say"
    install._say_review_before_push(on)
    said = capsys.readouterr().out
    assert "no pre-push hook here runs it (none is installed" in said
    assert "ci/lesson-review.sh is not in this repo" in said
    hook = tmp_path / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\n# another tool's hook\n")
    (tmp_path / "ci").mkdir()
    (tmp_path / "ci" / "lesson-review.sh").write_text("#!/usr/bin/env bash\n# a copy from before the mode\n")
    install._say_review_before_push(on)
    said = capsys.readouterr().out
    assert "add this line" in said and "bash ci/lesson-review.sh --before-push || [ $? -ne 1 ] || exit 1" in said
    assert "is from before it" in said and "okl scaffold --force" in said
    shutil.copy(ROOT / "src" / "okl" / "scaffold" / "git-hooks" / "pre-push", hook)
    shutil.copy(SCRIPT, tmp_path / "ci" / "lesson-review.sh")
    install._say_review_before_push(on)
    assert capsys.readouterr().out == "", "okl's hook and the current script: nothing to say"
    # The commit status the review sets (#547) leans on newer content in both files. Asked for with
    # the review off, or with a hook or script kept from before it, it would never be set.
    status = {**on, "review_status": True}
    install._say_review_before_push(status)
    assert capsys.readouterr().out == "", "okl's hook and the current script set it: nothing to say"
    install._say_review_before_push({"review_status": True})
    assert "the review before a push that sets it is off" in capsys.readouterr().out
    current_hook, current_script = hook.read_text(), (tmp_path / "ci" / "lesson-review.sh").read_text()
    hook.write_text(current_hook.replace("LESSON_REVIEW_STATUS", "LESSON_REVIEW_OTHER"))
    (tmp_path / "ci" / "lesson-review.sh").write_text(current_script.replace("LESSON_REVIEW_STATUS", "LESSON_REVIEW_OTHER"))
    install._say_review_before_push(on)
    assert capsys.readouterr().out == "", "older copies are enough while the status is not asked for"
    install._say_review_before_push(status)
    said = capsys.readouterr().out
    assert ".git/hooks/pre-push is from before it, so no status is set" in said and "okl init --force" in said, said
    assert 'LESSON_REVIEW_STATUS=1 LESSON_REVIEW_REMOTE="$2"' in said
    assert "ci/lesson-review.sh here is from before it, so no status is set" in said and "okl scaffold --force" in said
    # The line it gives another tool's hook is the one the docs give.
    costs = " ".join((ROOT / "docs" / "COSTS-AND-KNOBS.md").read_text().split())
    assert install._REVIEW_LINE.replace('"<your reviewer>"', '"..."') in costs


def test_init_wires_the_review_before_a_push_itself(tmp_path, capsys, monkeypatch):
    """`okl init --review-before-push <reviewer>` is the whole setup: it records the setting and the
    reviewer, installs the pre-push hook even where an earlier init chose none, and puts the review
    script in the repo. An init that printed those as steps to take was the lesson it broke on its
    second real run ("init must wire, not instruct"). The dry run lists both files and writes
    neither; a script already in the repo is never replaced; --no-review-before-push turns it off and
    keeps the reviewer."""
    from okl.cli import main
    _git(tmp_path, "init", "-q")
    monkeypatch.chdir(tmp_path)
    base = ["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci"]
    assert main([*base, "--no-git-hook"]) == 0
    hook, script, config = tmp_path / ".git" / "hooks" / "pre-push", tmp_path / "ci" / "lesson-review.sh", tmp_path / ".okl" / "config.json"
    assert not hook.exists() and json.loads(config.read_text())["git_hook"] is False
    capsys.readouterr()
    assert main([*base, "--review-before-push", "claude -p --model sonnet", "--dry-run"]) == 0
    listed = capsys.readouterr().out
    assert "ci/lesson-review.sh" in listed and "and the review before a push" in listed
    assert not hook.exists() and not script.exists(), "a dry run writes nothing"
    assert main([*base, "--review-before-push", "claude -p --model sonnet"]) == 0
    said = capsys.readouterr().out
    cfg = json.loads(config.read_text())
    assert (cfg["review_before_push"], cfg["review_cmd"], cfg["git_hook"]) == (True, "claude -p --model sonnet", True)
    assert "--before-push" in hook.read_text() and script.read_bytes() == SCRIPT.read_bytes()
    assert script.stat().st_mode & 0o111, "git runs it with bash, and a person runs it by name"
    assert "installed the review script" in said and "review before a push: on, with `claude -p --model sonnet`" in said
    assert "in the background, so no push waits" in said and "--review-holds-push" in said
    assert "! review before a push" not in said, "nothing is left for the person to do"
    script.write_text(script.read_text() + "# edited here\n")
    assert main(base) == 0
    assert script.read_text().endswith("# edited here\n"), "a script already in the repo is kept"
    assert "installed the review script" not in capsys.readouterr().out
    assert main([*base, "--review-holds-push"]) == 0
    assert json.loads(config.read_text())["review_before_push"] == "hold"
    assert "the push waits a few minutes, and a lesson reported broken holds it once" in capsys.readouterr().out
    assert main(base) == 0 and json.loads(config.read_text())["review_before_push"] == "hold", "a plain init keeps it"
    capsys.readouterr()
    assert main([*base, "--no-review-before-push"]) == 0
    cfg = json.loads(config.read_text())
    assert cfg["review_before_push"] is False and cfg["review_cmd"] == "claude -p --model sonnet"
    assert "review before a push: on" not in capsys.readouterr().out


def test_no_doc_says_the_pre_push_hook_holds_a_push_only_for_drift():
    """The hook holds a push for drift and, where turned on, for a lesson the review reports broken.
    Three places kept saying "only when lessons have drifted" after the hook changed, and no check
    tied them to it (found by the mode's second real run). The sentence is gone from every shipped
    text, and the places that say what the hook does name the review."""
    shipped = subprocess.run(["git", "ls-files", "*.md", "src/okl/cli/*.py", "src/okl/scaffold"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split()
    assert len(shipped) > 40
    stale = [f for f in shipped if f != "CHANGELOG.md" and (ROOT / f).is_file() and
             re.search(r"only when (?:okl ran and found drift|lessons (?:have )?drifted)|blocks only on drift",
                       " ".join((ROOT / f).read_text(errors="replace").split()), re.I)]
    assert stale == [], f"these still say drift is the only thing that holds a push: {stale}"
    for path in ("README.md", "docs/GETTING-STARTED.md", "docs/WHAT-INIT-WRITES.md", "docs/COSTS-AND-KNOBS.md",
                 "src/okl/scaffold/MANIFEST.md", "src/okl/scaffold/git-hooks/pre-push", "docs/ARCHITECTURE.md"):
        text = " ".join((ROOT / path).read_text().split())
        assert re.search(r"review before a push|--review-before-push|--before-push|reviews the push", text), path


def test_an_agent_that_asks_over_mcp_is_handed_the_report_once(tmp_path, monkeypatch):
    """An agent with no hooks asks for its briefing with okl_check. A task's briefing carries the
    last push's review, once; a path's carries none and leaves the report unread for the task
    briefing that will show it."""
    pytest.importorskip("mcp")
    import asyncio

    from okl.client import Client
    from okl.mcp_server import _build
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".okl").mkdir()
    (tmp_path / ".okl" / "config.json").write_text(json.dumps({"repo": "r"}))
    Client().record(type="Rule", title="retries need a deadline", scope="org", fix="give each retry a deadline")
    inbox = tmp_path / ".okl" / "review-unread.md"
    inbox.write_text("| `l-alpha` | **breaks** | the report nobody has read |\n")

    def text(res) -> str:
        res = res[0] if isinstance(res, tuple) else res        # mcp 1.x: (content blocks, structured result)
        c = getattr(res, "content", res)
        c = c[0] if isinstance(c, list | tuple) else c
        return getattr(c, "text", str(c))

    async def ask() -> tuple[str, str, str]:
        mcp = _build()
        by_path = text(await mcp.call_tool("okl_check", {"path": ["a.py"]}))
        still_unread = inbox.is_file()
        first = text(await mcp.call_tool("okl_check", {"task": "add a retry to the fetch call"}))
        second = text(await mcp.call_tool("okl_check", {"task": "add a retry to the fetch call"}))
        assert still_unread, "a path's briefing must leave the report unread"
        return by_path, first, second

    by_path, first, second = asyncio.run(ask())
    assert "lesson review of your last push" not in by_path
    assert "the lesson review of your last push reported this" in first and "the report nobody has read" in first
    assert "lesson review of your last push" not in second and not inbox.exists()


def _markers(setup) -> list[Path]:
    """The changes remembered as reviewed (the branch records beside them are not changes)."""
    return [f for f in _state(setup).glob("*.json") if not f.name.startswith("branch-")]


def _branch_record(setup) -> dict:
    (record,) = _state(setup).glob("branch-*.json")
    return json.loads(record.read_text())


def test_a_lesson_left_with_no_verdict_is_checked_at_the_next_push(setup):
    """A change was remembered as reviewed when one picked lesson got a verdict, and a branch kept
    only the lessons reported broken: a lesson whose check failed or timed out was never checked
    again (found by the review before the pull request). A change counts as reviewed only when every
    lesson picked for it has a verdict, and what got none is left for the next push. Pushed again as
    it is, the change is checked for what is left alone: what was reported does not hold it twice."""
    partly = {"PICKED": '["l-alpha", "l-beta"]', "VERDICTS": '{"l-alpha": "breaks", "l-beta": "FAIL"}'}
    held = setup["run"]("--before-push", **HOLD, **partly)
    assert held.returncode == 1 and len(setup["prompts"]()) == 3, held.stdout + held.stderr
    assert "- `l-beta`:" in held.stdout and "The lessons not checked are checked at the next push of this branch" in held.stdout
    assert "does not hold it twice, and the 1 lesson(s) not checked are checked then" in held.stderr
    assert _markers(setup) == [], "one lesson has no verdict, so the change is not remembered as reviewed"
    assert (_branch_record(setup)["broken"], _branch_record(setup)["unfinished"]) == (["l-alpha"], ["l-beta"])
    # The same push again: one call, for the lesson left, and no pick. l-alpha was reported, and is not asked twice.
    again = setup["run"]("--before-push", **HOLD, PICKED="[]", VERDICTS='{"l-alpha": "breaks", "l-beta": "holds"}')
    assert again.returncode == 0 and len(setup["prompts"]()) == 4, again.stdout + again.stderr
    assert "1 of the 1 lessons this branch's last review reported broken or did not check were checked again" in again.stdout
    assert "reported broken or did not check" in again.stderr
    checks = [p.split("--- END OF THE LESSON ---")[0] for _, p in setup["prompts"]() if "--- END OF THE LESSON ---" in p]
    assert (sum("[l-beta]" in c for c in checks), sum("[l-alpha]" in c for c in checks)) == (2, 1)
    # Now every picked lesson has a verdict: the change is remembered whole, with what the first try found.
    assert len(_markers(setup)) == 1 and _branch_record(setup)["broken"] == ["l-alpha"] and not _branch_record(setup)["unfinished"]
    seen = setup["run"]("--before-push", **HOLD, **partly)
    assert seen.returncode == 0 and len(setup["prompts"]()) == 4, seen.stdout
    assert "This change was reviewed" in seen.stdout and "1 broken, 1 held" in seen.stdout and "`l-alpha`" in seen.stdout
    # On a later push, a lesson checked again that gets no verdict stays on the branch's list.
    _forget(setup)
    both = {"PICKED": '["l-alpha", "l-beta"]', "VERDICTS": '{"l-alpha": "breaks", "l-beta": "breaks"}'}
    assert setup["run"]("--before-push", **HOLD, **both).returncode == 1
    _commit(setup, "z = 3")
    calls = len(setup["prompts"]())
    lost = setup["run"]("--before-push", **HOLD, PICKED="[]", VERDICTS='{"l-alpha": "holds", "l-beta": "FAIL"}')
    assert lost.returncode == 0 and len(setup["prompts"]()) == calls + 2, lost.stdout + lost.stderr
    assert (_branch_record(setup)["broken"], _branch_record(setup)["unfinished"]) == ([], ["l-beta"])
    _commit(setup, "w = 4")
    found = setup["run"]("--before-push", **HOLD, PICKED="[]", VERDICTS='{"l-beta": "breaks"}')
    assert found.returncode == 1 and len(setup["prompts"]()) == calls + 3, "l-beta is checked again, and only it"
    assert "nothing is left" not in found.stdout and "`l-beta`" in found.stdout and "**breaks**" in found.stdout
    # The limit on one run's checks leaves a lesson for the next push, where it goes first: never out twice.
    _forget(setup)
    _commit(setup, "v = 5")
    assert setup["run"]("--before-push", **HOLD, **both).returncode == 1
    _commit(setup, "u = 6")
    one = setup["run"]("--before-push", **HOLD, **both, LESSON_REVIEW_PICK="1")
    assert "- `l-beta`: over the 1 lessons one run checks" in one.stdout, one.stdout
    assert (_branch_record(setup)["broken"], _branch_record(setup)["unfinished"]) == (["l-alpha"], ["l-beta"])
    _commit(setup, "t = 7")
    two = setup["run"]("--before-push", **HOLD, **both, LESSON_REVIEW_PICK="1")
    assert "| `l-beta` " in two.stdout and "- `l-alpha`: over the 1 lessons" in two.stdout, two.stdout


def test_the_branch_is_remembered_at_the_commit_that_was_reviewed(setup):
    """The branch's head was read when the review ended. A review runs for minutes in the
    background, and a commit made meanwhile was remembered as the one reviewed, though no check had
    seen it. The commit is read once, before the diff, and that one is remembered."""
    reviewed = _git(setup["repo"], "rev-parse", "HEAD")
    slow = {"PICKED": '["l-alpha", "l-beta"]', "VERDICTS": '{"l-alpha": "SLEEP", "l-beta": "breaks"}', "SLEEP_SECONDS": "3"}
    review = subprocess.Popen(["bash", str(setup["repo"] / "ci" / "lesson-review.sh"), "--before-push"], cwd=setup["repo"],
                              env={**setup["env"], **HOLD, **slow}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with _ended_if_it_fails(review):
        _wait(lambda: len(setup["prompts"]()) >= 2)      # the pick is over and a check is under way
        _commit(setup, "meanwhile = 1")
        out, err = review.communicate(timeout=60)
    assert review.returncode == 1, out + err
    assert _git(setup["repo"], "rev-parse", "HEAD") != reviewed
    assert _branch_record(setup)["head"] == reviewed, "the commit the checks read, not the one made meanwhile"
    assert "meanwhile" not in "\n".join(p for _, p in setup["prompts"]())


def test_a_review_whose_report_could_not_be_kept_is_not_remembered(setup):
    """In the background the report is read from a file at the next push. Where that file could not
    be written, the change was remembered as reviewed all the same, and its findings were never
    shown to anyone. Held in the foreground, the report was printed to the person, and counts."""
    (_state(setup) / "last-report.md").mkdir(parents=True)      # a folder where the report goes: it cannot be written
    assert setup["run"]("--before-push", **BREAKS).returncode == 0
    _wait(lambda: len(setup["prompts"]()) == 3)
    _wait(lambda: not list(_state(setup).glob("*.running")))
    time.sleep(0.5)
    assert list(_state(setup).glob("*.json")) == [], "nothing is remembered of a review nobody was shown"
    shown = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert shown.returncode == 1 and len(setup["prompts"]()) == 6 and "**breaks**" in shown.stdout, "reviewed again"
    assert "could not be kept" in shown.stderr
    assert len(_markers(setup)) == 1, "printed to the person, it was delivered"


def test_a_second_unread_report_is_added_to_the_first(setup):
    """Two branches reviewed before either report is read: the second report was written over the
    first, whose change stayed remembered as reviewed, so its findings were gone. Each unread report
    is kept, under its branch's name, until it is shown."""
    inbox = _okl_set_up(setup) / "review-unread.md"
    first = _git(setup["repo"], "rev-parse", "--abbrev-ref", "HEAD")
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1
    assert inbox.read_text().startswith(f"Branch `{first}`\n\n") and "---" not in inbox.read_text().split("|---|")[0]
    _git(setup["repo"], "checkout", "-q", "-b", "second-branch")
    _commit(setup, "other = 2")
    assert setup["run"]("--before-push", **HOLD, PICKED='["l-gamma"]', VERDICTS='{"l-gamma": "breaks"}').returncode == 1
    unread = inbox.read_text()
    one, two = unread.split("\n---\n\n")
    assert one.startswith(f"Branch `{first}`") and "`l-alpha`" in one and "l-gamma" not in one
    assert two.startswith("Branch `second-branch`") and "`l-gamma`" in two and "l-alpha" not in two
    # last-report.md is the last review alone: it is where one report is looked up, not the unread ones.
    assert "l-alpha" not in (_state(setup) / "last-report.md").read_text()


def test_init_copies_the_review_script_byte_for_byte_and_the_dry_run_lists_it_wherever_it_is_written(tmp_path, capsys, monkeypatch):
    """Copied as text, the script got CRLF line endings on Windows and bash could not run it: it is
    copied as bytes. And the dry run named the script only beside the pre-push hook, so with
    --no-git-hook, or outside a git repository, it listed nothing where init writes the file."""
    from okl.cli import install, main
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    base = ["init", "--repo", "r", "--no-claude", "--no-seed", "--no-ci", "--review-before-push", "claude -p"]
    for extra in (["--no-git-hook"], []):       # in no git repository both times
        assert main([*base, *extra, "--dry-run"]) == 0
        listed = capsys.readouterr().out
        assert "ci/lesson-review.sh" in listed and "the review the pre-push hook runs" in listed, extra
        assert not (repo / "ci").exists(), "a dry run writes nothing"
    # A shipped script with a carriage return in it shows a copy made as text on any system: read as
    # text, the line ending is rewritten, as written as text it is on Windows.
    shipped = tmp_path / "shipped.sh"
    shipped.write_bytes(b"#!/usr/bin/env bash\n# --before-push\necho 'one\r\ntwo'\n")
    monkeypatch.setattr(install, "REVIEW_SCRIPT_SRC", shipped)
    assert main([*base, "--no-git-hook"]) == 0
    script = repo / "ci" / "lesson-review.sh"
    assert script.read_bytes() == shipped.read_bytes(), "byte for byte"
    capsys.readouterr()
    assert main([*base, "--dry-run"]) == 0
    assert "ci/lesson-review.sh" not in capsys.readouterr().out, "it is there now, and a script in the repo is kept"


def test_the_unread_report_is_never_written_read_or_shown_through_a_link(setup):
    """The unread report is a file in the repo's .okl folder, and a repo can commit a link there.
    Written through, a push from a clone adds the report to a file outside the repo; read through,
    okl hands the agent any file on the machine as the review's findings, and the hook prints it
    (found by this change's own review at a push: the installer refused links, and this did not)."""
    folder = _okl_set_up(setup)
    inbox, outside = folder / "review-unread.md", setup["tmp"] / "outside.txt"
    outside.write_text("OUTSIDE-FILE\n")
    inbox.symlink_to(outside)
    held = setup["run"]("--before-push", **HOLD, **BREAKS)
    assert held.returncode == 1 and "okl does not write through links" in held.stderr, held.stdout + held.stderr
    assert outside.read_text() == "OUTSIDE-FILE\n" and inbox.is_symlink(), "nothing was added to the file it points at"
    assert "**breaks**" in (_state(setup) / "last-report.md").read_text(), "the report is kept where no link reaches"
    # A link to nothing is not a place to start a file either.
    inbox.unlink()
    inbox.symlink_to(setup["tmp"] / "nowhere.md")
    _forget(setup)
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1
    assert not (setup["tmp"] / "nowhere.md").exists()
    # Nor through a linked .okl folder.
    inbox.unlink()
    elsewhere = setup["tmp"] / "elsewhere"
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere, target_is_directory=True)
    _forget(setup)
    assert setup["run"]("--before-push", **HOLD, **BREAKS).returncode == 1
    assert not (elsewhere / "review-unread.md").exists()
    (elsewhere / "review-unread.md").write_text("OUTSIDE-FILE\n")

    def briefing() -> str:
        return subprocess.run([sys.executable, "-m", "okl", "check", "--task", "add a retry"], cwd=setup["repo"],
                              env=setup["env"], capture_output=True, text=True, check=True).stdout

    assert "OUTSIDE-FILE" not in briefing(), "a file in a linked .okl is not a report"
    folder.unlink()
    elsewhere.rename(folder)
    (folder / "review-unread.md").unlink()
    # okl does not hand a linked file to the agent, and git's hook does not print it or move it.
    inbox.symlink_to(outside)
    assert "OUTSIDE-FILE" not in briefing() and inbox.is_symlink()
    push, pushed = _hooked(setup, review=False)
    went = push()
    assert went.returncode == 0 and pushed() and "OUTSIDE-FILE" not in went.stdout + went.stderr, went.stderr
    assert inbox.is_symlink() and outside.read_text() == "OUTSIDE-FILE\n"
    # A real report is shown, and never moved into a folder that a linked review-last.md points at.
    inbox.unlink()
    inbox.write_text("A REAL REPORT\n")
    into = setup["tmp"] / "into"
    into.mkdir()
    (folder / "review-last.md").symlink_to(into, target_is_directory=True)
    _commit(setup, "more = 1")
    shown = push()
    assert shown.returncode == 0 and "A REAL REPORT" in shown.stderr, shown.stdout + shown.stderr
    assert not inbox.exists() and list(into.iterdir()) == [], "shown once, and nothing left outside the repo"
    # Nor does the hook show a file in a linked .okl folder.
    (folder / "review-last.md").unlink()
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere, target_is_directory=True)
    (elsewhere / "review-unread.md").write_text("OUTSIDE-FILE\n")
    _commit(setup, "last = 1")
    linked = push()
    assert linked.returncode == 0 and "OUTSIDE-FILE" not in linked.stdout + linked.stderr, linked.stderr
    assert (elsewhere / "review-unread.md").read_text() == "OUTSIDE-FILE\n"


def test_the_review_reads_the_commit_git_is_pushing(setup):
    """git's hook matched the pushed commit to the checked-out one, and the script then read the
    checked-out one again: a commit made in between was reviewed and remembered while git pushed
    the other (found by the review sweep after the review at a push merged). The hook names the
    commit and the branch it is pushing, and the script reviews and remembers those."""
    pushed = _git(setup["repo"], "rev-parse", "HEAD")
    _commit(setup, "made_in_between = 1")
    r = setup["run"]("--before-push", **HOLD, **BREAKS, LESSON_REVIEW_TIP=pushed, LESSON_REVIEW_BRANCH="named-by-git")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "made_in_between" not in "\n".join(p for _, p in setup["prompts"]()), "the later commit is not in the review"
    (record,) = _state(setup).glob("branch-*.json")
    assert record.name == f"branch-{hashlib.sha256(b'named-by-git').hexdigest()[:16]}.json"
    assert json.loads(record.read_text())["head"] == pushed
    # A name that is no commit is not used: the checked-out commit is reviewed, as when run by hand.
    for no_commit in ("--not-a-commit", "0" * 40):
        _forget(setup)
        r = setup["run"]("--before-push", **HOLD, **BREAKS, LESSON_REVIEW_TIP=no_commit)
        assert r.returncode == 1 and _branch_record(setup)["head"] == _git(setup["repo"], "rev-parse", "HEAD"), r.stderr
    assert "made_in_between" in "\n".join(p for _, p in setup["prompts"]())


def test_gits_pre_push_hook_names_the_commit_and_branch_it_pushes(setup):
    """The hook hands the script the commit it matched and the branch git pushes it from. Pushed as
    HEAD, git names no branch, and the hook names the one checked out when it read the commit: read
    by the script later, a branch switched to in between got the record of a commit it does not hold."""
    push, pushed = _hooked(setup)
    repo = setup["repo"]
    (repo / "ci" / "lesson-review.sh").write_text(
        '#!/usr/bin/env bash\n# stands in for the review: --before-push\n'
        'printf "%s %s\\n" "$LESSON_REVIEW_TIP" "$LESSON_REVIEW_BRANCH" > "$CALLS_DIR/named"\n')
    head, branch = _git(repo, "rev-parse", "HEAD"), _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    env = {**setup["env"], "OKL_BIN": f"{sys.executable} -m okl"}
    by_name = subprocess.run(["git", "push", "-q", "origin", f"{branch}:main"], cwd=repo, env=env, capture_output=True, text=True)
    assert by_name.returncode == 0 and pushed(), by_name.stdout + by_name.stderr
    assert (setup["calls"] / "named").read_text() == f"{head} {branch}\n"
    _git(repo, "commit", "-q", "--allow-empty", "-m", "another")
    assert push().returncode == 0
    assert (setup["calls"] / "named").read_text() == f"{_git(repo, 'rev-parse', 'HEAD')} {branch}\n"


def _review_in_the_background(setup, **env: str) -> subprocess.Popen:
    return subprocess.Popen(["bash", str(setup["repo"] / "ci" / "lesson-review.sh"), "--before-push"], cwd=setup["repo"],
                            env={**setup["env"], **HOLD, **env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@pytest.mark.parametrize("newer_commit", ["on top", "amended"])
def test_an_older_review_that_ends_last_does_not_write_over_a_newer_one(setup, newer_commit):
    """Two commits of one branch can be under review at once: a review under way holds off only a
    second review of the same change. The older one ended last and wrote its record over the
    newer one's, so the next push checked the older list and never the lesson only the newer
    review had reported broken. The record of the review that began later keeps its head and
    gains what the older one found. Amended, the newer commit is not on top of the older one, so
    which is newer is not asked of the commits."""
    older = _review_in_the_background(setup, PICKED='["l-alpha", "l-beta"]', WAIT_FOR="release-older",
                                      VERDICTS='{"l-alpha": "WAIT", "l-beta": "breaks"}')
    with _ended_if_it_fails(older):
        try:
            _wait(lambda: len(setup["prompts"]()) >= 2)      # its pick is over and its first check waits
            if newer_commit == "amended":
                (setup["repo"] / "a.py").write_text("x = 1\ny = 2  # CHANGE-MARKER\namended = 1\n")
                _git(setup["repo"], "commit", "-qa", "--amend", "-m", "the change, amended")
            else:
                _commit(setup, "newer = 1")
            second = _git(setup["repo"], "rev-parse", "HEAD")
            newer = setup["run"]("--before-push", **HOLD, PICKED='["l-gamma"]', VERDICTS='{"l-gamma": "breaks"}')
            assert newer.returncode == 1 and "already running" not in newer.stdout, newer.stdout + newer.stderr
            assert (_branch_record(setup)["head"], _branch_record(setup)["broken"]) == (second, ["l-gamma"])
            (setup["calls"] / "release-older").write_text("")
            out, err = older.communicate(timeout=60)
        finally:
            (setup["calls"] / "release-older").write_text("")
    assert older.returncode == 1, out + err
    record = _branch_record(setup)
    assert record["head"] == second, "the newer commit's review is still the branch's"
    assert sorted(record["broken"]) == ["l-beta", "l-gamma"] and record["unfinished"] == ["l-alpha"], record


def test_a_newer_review_that_ends_last_keeps_what_an_older_one_left_unchecked(setup):
    """The other order. The older review ends first and leaves a lesson with no verdict; the newer
    one, begun before that, ends after it and wrote its own record over it, so that lesson was
    never checked again. Its record now holds the lessons of both."""
    older = _review_in_the_background(setup, PICKED='["l-alpha", "l-beta"]', WAIT_FOR="release-older",
                                      VERDICTS='{"l-alpha": "WAIT", "l-beta": "breaks"}')
    newer = None
    try:
        _wait(lambda: len(setup["prompts"]()) >= 2)
        _commit(setup, "newer = 1")
        second = _git(setup["repo"], "rev-parse", "HEAD")
        newer = _review_in_the_background(setup, PICKED='["l-beta", "l-gamma"]', WAIT_FOR="release-newer",
                                          VERDICTS='{"l-beta": "WAIT", "l-gamma": "breaks"}')
        _wait(lambda: len(setup["prompts"]()) >= 4)      # both have picked, and each waits on its first check
        (setup["calls"] / "release-older").write_text("")
        assert older.wait(timeout=60) == 1
        assert _branch_record(setup)["unfinished"] == ["l-alpha"] and _branch_record(setup)["head"] != second
        (setup["calls"] / "release-newer").write_text("")
        assert newer.wait(timeout=60) == 1
    finally:
        for name in ("release-older", "release-newer"):
            (setup["calls"] / name).write_text("")
        for p in (older, newer):
            if p is not None:
                p.kill()
                p.communicate()
    record = _branch_record(setup)
    assert record["head"] == second
    assert sorted(record["broken"]) == ["l-beta", "l-gamma"] and sorted(record["unfinished"]) == ["l-alpha", "l-beta"], record


# --- the outcome as a commit status (#547) ---------------------------------------------------------
GH = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if "-X" not in args:                      # asked for the commit: there, unless the test says not yet
    if os.environ.get("GH_NO_COMMIT"):
        sys.stderr.write("gh: No commit found for SHA (HTTP 422)\n")
        sys.exit(1)
    print([a for a in args if a.startswith("repos/")][0].rsplit("/", 1)[1])
    sys.exit(0)
if os.environ.get("GH_REFUSES"):
    sys.stderr.write("gh: Resource not accessible by integration (HTTP 403)\n")
    sys.exit(1)
print("{}")
'''


def _gh(setup) -> tuple[dict[str, str], Path]:
    """A stand-in gh on PATH that records each call it gets, and the settings that ask the review for
    a commit status on a repository on GitHub."""
    gh = setup["tmp"] / "bin" / "gh"
    # Run through sh, not a #! line: a #! line cannot hold an interpreter path with a space in it (#579).
    script = setup["tmp"] / "gh.py"; script.write_text(GH)
    gh.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n')
    gh.chmod(0o755)
    log = setup["tmp"] / "gh.log"
    return {"GH_LOG": str(log), "LESSON_REVIEW_STATUS": "1", "LESSON_REVIEW_REMOTE": "git@github.com:o/r.git"}, log


def _gh_calls(log: Path) -> list[list[str]]:
    return [json.loads(x) for x in log.read_text().splitlines()] if log.is_file() else []


def _statuses(setup) -> list[str]:
    """status.log's lines: what became of each status, written by a process nobody waits for."""
    path = _state(setup) / "status.log"
    return path.read_text().splitlines() if path.is_file() else []


def _set(call: list[str]) -> dict[str, str]:
    """The fields a POST of a status sends."""
    return dict(call[i + 1].split("=", 1) for i, a in enumerate(call) if a == "-f")


def test_before_a_push_the_outcome_is_set_as_a_commit_status_on_the_commit_pushed(setup):
    """The review that reads the whole store runs only on the author's machine, and its report never
    reached the pull request. Asked to, it sets the `okl/lessons` status of the commit pushed, once
    GitHub has that commit: the review ran, and what it found. A broken lesson does not fail it. A
    push held here sends no commit, so it sets none; pushed again, the change already reviewed sets one."""
    env, log = _gh(setup)
    tip = _git(setup["repo"], "rev-parse", "HEAD")
    assert setup["run"]("--before-push", **HOLD, **CLEAN, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 1)
    asked, post = _gh_calls(log)
    assert asked == ["api", "--hostname", "github.com", f"repos/o/r/commits/{tip}", "--jq", ".sha"], "the commit first"
    assert post[:6] == ["api", "--hostname", "github.com", "-X", "POST", f"repos/o/r/statuses/{tip}"]
    assert _set(post) == {"state": "success", "context": "okl/lessons",
                          "description": "2 lessons checked, picked from 3: 0 broken, 1 held, 1 with no bearing"}
    assert _statuses(setup)[0].endswith(f"{tip[:12]} success: 2 lessons checked, picked from 3: 0 broken, 1 held, "
                                        "1 with no bearing")
    # The same change again: not reviewed again, and its commit gets the status of the review it had.
    assert setup["run"]("--before-push", **HOLD, **CLEAN, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 2)
    assert _set(_gh_calls(log)[-1])["description"].startswith("The same change was reviewed ")
    # Held for a broken lesson: no commit reaches GitHub, so no status. Pushed again as it is, it goes,
    # and its commit gets the status of that review, broken lesson and all, as a success.
    _forget(setup)
    _commit(setup, "breaks = 1")
    held_tip = _git(setup["repo"], "rev-parse", "HEAD")
    assert setup["run"]("--before-push", **HOLD, **BREAKS, **env).returncode == 1
    assert setup["run"]("--before-push", **HOLD, **BREAKS, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 1)          # forgetting the branch started a new log
    on_held = [c for c in _gh_calls(log) if "-X" in c and c[5].endswith(held_tip)]
    assert len(on_held) == 1 and _set(on_held[0])["state"] == "success", on_held
    assert "1 broken, 1 held, 0 with no bearing" in _set(on_held[0])["description"]
    # A later push of the branch checks again only what was broken, and its status says so.
    _commit(setup, "fixed = 1")
    assert setup["run"]("--before-push", **HOLD, **CLEAN, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 2)
    assert _set(_gh_calls(log)[-1])["description"] == ("Checked again 1 lesson reported broken earlier: "
                                                       "0 broken, 1 held, 0 with no bearing")
    # Pushed again as it is, the status says that review was a second look, not the whole review.
    assert setup["run"]("--before-push", **HOLD, **CLEAN, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 3)
    again = _set(_gh_calls(log)[-1])["description"]
    assert again.startswith("The same change was checked again ") and again.endswith(
        ", for the lessons reported broken earlier: 0 broken, 1 held, 0 with no bearing"), again
    # In the background, as by default: the push returns, and the status is set when the review ends.
    _forget(setup)
    _commit(setup, "background = 1")
    later = _git(setup["repo"], "rev-parse", "HEAD")
    assert setup["run"]("--before-push", **BREAKS, **env).returncode == 0
    _wait(lambda: len(_statuses(setup)) == 1)
    (last,) = [c for c in _gh_calls(log) if "-X" in c and c[5].endswith(later)]
    assert _set(last)["state"] == "success" and "1 broken" in _set(last)["description"]


def test_a_review_that_did_not_run_sets_an_error_and_a_status_that_cannot_be_set_is_logged(setup):
    """A review that could not run is "did not run" on the pull request too, never a pass. A status
    that cannot be set (no such commit on GitHub when the wait ends, gh refused, not a GitHub remote)
    is said in status.log, and in the foreground on stderr. Off unless asked: no gh call at all."""
    env, log = _gh(setup)
    tip = _git(setup["repo"], "rev-parse", "HEAD")
    assert setup["run"]("--before-push", **HOLD, **CLEAN).returncode == 0
    assert not log.exists(), "off unless asked"
    _forget(setup)
    no_pick = setup["run"]("--before-push", **HOLD, PICK_REPLY="I would rather not say.", PICKED="[]", **env)
    assert no_pick.returncode == 2
    _wait(lambda: len(_statuses(setup)) == 1)
    error = _set(_gh_calls(log)[-1])
    # Fixed text, never the reason the report gives: that can hold a model's reply or a lesson's id,
    # and a status is read by anyone who can read the pull request.
    assert error == {"state": "error", "context": "okl/lessons",
                     "description": "Not reviewed: the call that picks the lessons to check gave no pick"}, error
    picks = setup["run"]("--before-push", **HOLD, PICKED='["n_private_lesson_id"]', **env)
    assert picks.returncode == 2 and "n_private_lesson_id" in picks.stdout, "the report names what it was given"
    _wait(lambda: len(_statuses(setup)) == 2)
    assert _set(_gh_calls(log)[-1])["description"] == ("Not reviewed: the call that picks the lessons to check "
                                                       "named no lesson in scope")
    assert "n_private_lesson_id" not in "".join(_statuses(setup))
    # The commit is not on GitHub when the wait ends: nothing is set, and the log says why.
    posts = len([c for c in _gh_calls(log) if "-X" in c])
    assert setup["run"]("--before-push", **HOLD, **CLEAN, **env, GH_NO_COMMIT="1",
                        LESSON_REVIEW_STATUS_WAIT="1").returncode == 0
    _wait(lambda: len(_statuses(setup)) == 3)
    assert _statuses(setup)[2].endswith(f"not set: o/r had no commit {tip[:12]} when the wait ended "
                                        "(gh: No commit found for SHA (HTTP 422))")
    assert len([c for c in _gh_calls(log) if "-X" in c]) == posts, "never set on a commit GitHub does not have"
    refused = setup["run"]("--before-push", **HOLD, **CLEAN, **env, GH_REFUSES="1")
    assert refused.returncode == 0
    _wait(lambda: len(_statuses(setup)) == 4)
    assert _statuses(setup)[3].endswith("not set (success): gh: Resource not accessible by integration (HTTP 403)")
    elsewhere = setup["run"]("--before-push", **HOLD, **CLEAN, **{**env, "LESSON_REVIEW_REMOTE": "/srv/git/r.git"})
    assert elsewhere.returncode == 0
    assert "no commit status: the push is not to a repository on GitHub (/srv/git/r.git)" in elsewhere.stderr
    assert _statuses(setup)[4].endswith("not set: the push is not to a repository on GitHub (/srv/git/r.git)")
    # No gh: said, and the push is not held for it. Named by LESSON_REVIEW_GH, since a host can have a
    # gh of its own on any PATH: GitHub's runners keep one in /usr/bin.
    bare = setup["run"]("--before-push", **HOLD, **CLEAN, **env, LESSON_REVIEW_GH="no-such-gh-anywhere --flag")
    assert bare.returncode == 0 and "no commit status: no-such-gh-anywhere is not on PATH" in bare.stderr, bare.stderr
    # GitHub refuses a description over 140 characters: one that would be longer is cut to fit.
    long_base = "b" * 150
    _git(setup["repo"], "branch", long_base, _git(setup["repo"], "rev-parse", "HEAD~1"))
    _git(setup["repo"], "checkout", "-q", "--detach", "HEAD~1")
    nothing = setup["run"]("--before-push", **HOLD, **CLEAN, **env, REVIEW_BASE_REF=long_base)
    assert nothing.returncode == 0 and "nothing to review" in nothing.stdout, nothing.stdout + nothing.stderr
    assert _statuses(setup)[5].endswith("not set: no-such-gh-anywhere is not on PATH")
    _wait(lambda: len(_statuses(setup)) == 7)
    cut = _set(_gh_calls(log)[-1])["description"]
    assert len(cut) == 140 and cut.startswith("Nothing is committed since bbb") and cut.endswith("…"), cut


def test_a_commit_pushed_while_a_review_of_the_same_change_runs_gets_its_status_when_it_ends(setup):
    """A commit amended while its review runs is the same change: its push starts no second review.
    The review under way set the status of its own commit alone, and the amended one, the commit the
    pull request shows, got none. Its status is set once that review ends, from what it remembered."""
    env, log = _gh(setup)

    def amended_while_it_runs(verdict: str, release: str) -> tuple[dict, dict]:
        """Start a review in the background, amend the commit while its check waits, push that, and let
        the check answer: the statuses set on the first commit and on the amended one."""
        first = _git(setup["repo"], "rev-parse", "HEAD")
        slow = {"PICKED": '["l-alpha"]', "VERDICTS": json.dumps({"l-alpha": verdict}), "WAIT_FOR": release}
        calls, logged = len(setup["prompts"]()), len(_statuses(setup))
        try:
            assert setup["run"]("--before-push", **slow, **env).returncode == 0
            _wait(lambda: len(setup["prompts"]()) >= calls + 2)            # it has picked, and its check waits
            _git(setup["repo"], "commit", "-q", "--amend", "-m", f"the same change, said again ({release})")
            amended = _git(setup["repo"], "rev-parse", "HEAD")
            second = setup["run"]("--before-push", **slow, **env)
            assert second.returncode == 0 and "already running" in second.stdout, second.stdout + second.stderr
        finally:
            (setup["calls"] / release).write_text("")
        _wait(lambda: len(_statuses(setup)) == logged + 2, seconds=60)
        assert len(setup["prompts"]()) == calls + 2, "one review for the two commits"
        posts = {c[5].rsplit("/", 1)[1]: _set(c) for c in _gh_calls(log) if "-X" in c}
        return posts[first], posts[amended]

    first, amended = amended_while_it_runs("WAIT:holds", "release-1")
    assert first == {"state": "success", "context": "okl/lessons",
                     "description": "1 lesson checked, picked from 3: 0 broken, 1 held, 0 with no bearing"}, first
    assert amended["state"] == "success" and amended["description"].startswith("The same change was reviewed"), amended
    assert amended["description"].endswith(": 0 broken, 1 held, 0 with no bearing"), amended
    # The review under way ends with no verdict: nothing was reviewed, for either commit.
    _forget(setup)
    _commit(setup, "unfinished = 1")
    first, amended = amended_while_it_runs("WAIT", "release-2")
    assert first["state"] == amended["state"] == "error", (first, amended)
    assert amended["description"] == ("Not reviewed: the review of this change for another commit ended unfinished; "
                                      "push again"), amended


def test_the_repository_a_status_is_set_on_is_read_from_the_url_git_pushes_to():
    """Each form git hands its pre-push hook: https, ssh, scp-like, with a user, a port, `.git` or a
    trailing slash. A path or another host is no repository on GitHub; GitHub Enterprise counts where
    gh is pointed at it (GH_HOST)."""
    block = re.search(r"^def github_repo\(url\):.*?(?=^def )", SCRIPT.read_text(), re.S | re.M)[0]

    def read(url: str, **env: str):
        space = {"re": re, "ENV": env}
        exec(block, space)  # noqa: S102 - the script's own function, run as written: its Python lives in a heredoc
        return space["github_repo"](url)

    for url in ("https://github.com/o/r.git", "https://github.com/o/r", "https://user@github.com/o/r/",
                "ssh://git@github.com/o/r.git", "ssh://git@github.com:22/o/r", "git@github.com:o/r.git",
                "github.com:o/r", "git://github.com/o/r.git", "https://GitHub.com/o/r.git"):
        assert read(url) in (("github.com", "o/r"), ("GitHub.com", "o/r")), url
    for url in ("/srv/git/r.git", "../r.git", "file:///srv/git/r.git", "https://gitlab.com/o/r.git",
                "git@gitlab.com:o/r.git", "https://github.com/o", "C:/repos/r.git", ""):
        assert read(url) is None, url
    assert read("git@ghe.example.com:o/r.git", GH_HOST="ghe.example.com") == ("ghe.example.com", "o/r")
    assert read("git@ghe.example.com:o/r.git") is None


def test_gits_pre_push_hook_asks_for_the_status_where_the_repo_does(setup):
    """The hook reads "review_status" from the repo's config (OKL_REVIEW_STATUS decides one push) and
    names the URL git is pushing to, so the status goes to the repository pushed to. A push to a
    path is not one on GitHub: said, and pushed."""
    push, pushed = _hooked(setup)
    env, _log = _gh(setup)
    config = setup["repo"] / ".okl" / "config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "review_status": True}))
    remote = str(setup["tmp"] / "remote.git")
    asked = push(**CLEAN, GH_LOG=env["GH_LOG"])
    assert asked.returncode == 0 and pushed(), asked.stdout + asked.stderr
    assert f"no commit status: the push is not to a repository on GitHub ({remote})" in asked.stderr
    _commit(setup, "one push = 1")
    off = push(**CLEAN, GH_LOG=env["GH_LOG"], OKL_REVIEW_STATUS="0")
    assert off.returncode == 0 and pushed() and "commit status" not in off.stderr, off.stderr
    config.write_text(json.dumps({**json.loads(config.read_text()), "review_status": False}))
    _commit(setup, "config off = 1")
    quiet = push(**CLEAN, GH_LOG=env["GH_LOG"])
    assert quiet.returncode == 0 and pushed() and "commit status" not in quiet.stderr, quiet.stderr
    _commit(setup, "one push on = 1")
    on = push(**CLEAN, GH_LOG=env["GH_LOG"], OKL_REVIEW_STATUS="1")
    assert on.returncode == 0 and "no commit status: the push is not to a repository on GitHub" in on.stderr
    # A script kept from before the status ignores the setting, and the hook says so.
    script = setup["repo"] / "ci" / "lesson-review.sh"
    script.write_text(script.read_text().replace("LESSON_REVIEW_STATUS", "LESSON_REVIEW_OTHER"))
    _git(setup["repo"], "commit", "-qam", "a review script from before the status")
    older = push(**CLEAN, GH_LOG=env["GH_LOG"], OKL_REVIEW_STATUS="1")
    assert older.returncode == 0 and pushed(), older.stdout + older.stderr
    assert "no commit status -- ci/lesson-review.sh in this repo is from before it" in older.stderr, older.stderr


def test_before_a_push_a_commit_the_working_tree_reverted_is_still_reviewed(setup):
    """The work in progress showed nothing changed where the working tree had undone a committed change,
    and the review reported the commit pushed as reviewed with nothing checked (the CodeRabbit sweep before
    0.21.0). Before a push the commits decide: the change is reviewed."""
    repo = setup["repo"]
    (repo / "a.py").write_text("x = 1\n")                         # the working tree undoes the committed change
    got = setup["run"]("--before-push", **HOLD, **CLEAN)
    assert got.returncode == 0, got.stdout + got.stderr
    assert "Nothing changed since" not in got.stdout and "nothing to check the change against" not in got.stdout
    pick = [p for _c, p in setup["prompts"]() if "--- THE LESSONS, ONE LINE EACH ---" in p]
    assert pick and "CHANGE-MARKER" in pick[0], "the committed change was not what the pick read"


def test_before_a_push_a_tree_naming_a_path_outside_the_repository_writes_nothing_there(setup):
    """The review copies each .gitattributes the pushed commit holds into a temporary work tree, by the path its
    tree names. A malformed tree can name an absolute path, and os.path.join drops the temporary tree before
    one, so the commit's bytes were written wherever it said (the review of the follow-ups to #555). Only
    paths inside the temporary tree are written now."""
    repo, escape = setup["repo"], setup["tmp"] / "ESCAPE"

    def git(*args: str, data: bytes | None = None) -> bytes:
        return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args], cwd=repo,
                              input=data, check=True, capture_output=True).stdout

    blob = git("hash-object", "-w", "--stdin", data=b"*.py -diff\n").strip().decode()
    hostile = b"100644 " + str(escape / ".gitattributes").encode() + b"\0" + bytes.fromhex(blob)
    tree = git("hash-object", "-t", "tree", "-w", "--literally", "--stdin",
               data=git("cat-file", "tree", "HEAD^{tree}") + hostile).strip().decode()
    git("update-ref", "HEAD", git("commit-tree", tree, "-p", "HEAD", "-m", "a tree naming a path outside").strip().decode())
    setup["run"]("--before-push", **HOLD, **CLEAN)
    assert not escape.exists(), "a path the commit's tree named outside the temporary tree was written"


@pytest.mark.parametrize("older_git", [False, True], ids=["git", "a git older than 2.41"])
def test_before_a_push_an_uncommitted_gitattributes_never_hides_the_committed_change(setup, older_git):
    """git reads .gitattributes from the working tree even to diff two commits, so an uncommitted `*.py -diff`
    turned the diff the review reads before a push into "Binary files differ", and the committed change never
    reached the reviewer (the review round on #556). The attributes are the commit's now, so one the commit
    holds still applies: from a work tree holding only the commit's .gitattributes files, on any git, and
    named by GIT_ATTR_SOURCE to git 2.41 or later, which an older git ignores (a stand-in here)."""
    repo, extra = setup["repo"], {}
    (repo / "gen").mkdir()
    (repo / "gen" / ".gitattributes").write_text("* -diff\n")
    (repo / "gen" / "out.py").write_text("z = 3  # GENERATED-MARKER\n")
    _git(repo, "add", "gen"); _git(repo, "commit", "-qm", "generated code, committed as not for diffs")
    (repo / ".gitattributes").write_text("*.py -diff\n")                  # in the working tree alone
    if older_git:
        shim = setup["tmp"] / "older-git"; shim.mkdir()
        real = shutil.which("git", path=setup["env"]["PATH"])
        (shim / "git").write_text(f'#!/bin/sh\nunset GIT_ATTR_SOURCE\nexec "{real}" "$@"\n'); (shim / "git").chmod(0o755)
        extra["PATH"] = f"{shim}:{setup['env']['PATH']}"
    got = setup["run"]("--before-push", **HOLD, **CLEAN, **extra)
    assert got.returncode == 0, got.stdout + got.stderr
    prompts = [p for _c, p in setup["prompts"]()]
    pick = [p for p in prompts if "--- THE LESSONS, ONE LINE EACH ---" in p]
    assert pick and "CHANGE-MARKER" in pick[0], "the committed change did not reach the reviewer"
    assert not any("GENERATED-MARKER" in p for p in prompts), "an attribute the commit holds was not read"
    assert _git(repo, "status", "--porcelain") == "?? .gitattributes"      # nothing written to the repository
