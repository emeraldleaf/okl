"""A receipt names the code that made it, at the start of the run and at the end.

Lesson harness-reads-a-moving-working-tree: a script that runs okl from this checkout reads
whatever the checkout holds while it runs. A branch switch mid-run changes the code behind half
the samples, and a commit read once at the end names code the run may never have used. Past work
broke it five times in scripts that read HEAD once (#300, #307, #309, #312, #363); ab_harness.py
had the fix, and this lends it to every script that writes a receipt. tests/test_eval_guard.py
fails a new receipt writer that does not use it.

    run = run_guard.start()        # before the first sample
    ...
    receipt = run.stamp(receipt)   # just before the receipt is written

What a run reads from a committed file, an earlier run's receipt or the lines a pick is shown, it reads from
the commit with `committed`, never from the working tree (lesson n_57cc4b427f05, audits read the repo).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

import ab_harness as ab

# okl's code, the eval scripts, and what a replay reads mid-run: the graders copied into each room and
# the replay task files (#446). Not the receipts a run writes.
READS = ("src/okl", "evals/*.py", "tests/replay_graders_*.py", "evals/replay-*.json", "evals/replay-alternatives-*")


class Run:
    """One run's view of the code: read at its start, compared at its end."""

    def __init__(self) -> None:
        self.started = ab.tree_state(READS)

    def stamp(self, receipt: dict[str, Any]) -> dict[str, Any]:
        """Add the commit at the start and at the end; a run whose code moved is not usable, and says so."""
        now = ab.tree_state(READS)
        receipt["okl_commit_at_start"], receipt["okl_commit"] = self.started[0], now[0]
        # Receipts from before #446 ran their children in the launching session's environment; this marks
        # one whose run built them with sandbox.clean_env, so the two are never pooled. Only when it did:
        # a blanket default named a run whose child got os.environ (review on #451).
        sb = sys.modules.get("sandbox")
        if sb is not None and getattr(sb, "USED", False):
            receipt.setdefault("model_env", sb.MODEL_ENV)
        moved = ab.head_moved(self.started, now)
        if moved:
            receipt["usable"] = False
            receipt["working_tree_moved"] = True
            print(ab.moved_banner(moved), file=sys.stderr)
        return receipt


def start() -> Run:
    """Read the code at the start of a run."""
    return Run()


def commit() -> str:
    """The commit the code runs at now, marked dirty when the tree it reads has uncommitted changes. Stamp it
    on each row a run writes: a receipt's own commit stamps cover only the process that writes it, so a run
    scored later in another process cannot say what its sessions ran without one on every row (#479)."""
    return ab.tree_state(READS)[0]


def refuse(reason: str) -> NoReturn:
    """Say why the step cannot run and exit 2, okl's code for that. A SystemExit given its text exits 1, the code
    of a step that ran and found something (the review of the follow-ups to #555)."""
    print(reason, file=sys.stderr)
    raise SystemExit(2)


def committed(path: Path, repo: Path) -> bytes:
    """`path`, a file of `repo`, as HEAD holds it, once the working tree holds it as committed; otherwise it says
    why and exits 2. The bytes come from the commit, not the file: read from the file, bytes an editor saved after
    `git status` returned clean were hashed and sent though no commit held them (the CodeRabbit sweep before
    0.21.0, in evals/lesson_rule.py). Every path follows `--`: without it `ls-files` read a path that starts with a
    dash as an option and refused a committed file (CodeRabbit on the follow-ups to #555)."""
    def git(*args: str, check: bool = False) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=check)
    head = git("rev-parse", "HEAD", check=True).stdout.decode().strip()
    tracked = git("ls-files", "--error-unmatch", "--", str(path))
    dirty = git("status", "--porcelain", "--", str(path))
    if tracked.returncode:
        refuse(f"{path.name} is not committed as it stands: commit it before it is read")
    if dirty.returncode:     # a status that failed said nothing, and read as clean (CodeRabbit's review of #558)
        refuse(f"git status could not tell whether {path.name} is committed as it stands")
    if dirty.stdout.strip():
        refuse(f"{path.name} is not committed as it stands: commit it before it is read")
    return git("show", f"{head}:{path.relative_to(repo).as_posix()}", check=True).stdout
