"""What okl's hooks print, read the way an agent reads it. Shared by the tests that run the hooks."""
from __future__ import annotations

import json
import re
import subprocess


def blocked(r: subprocess.CompletedProcess) -> str:
    """The reason a hook run blocked the prompt or the stop with, or "" when it let it through.

    okl's hooks block with `{"decision": "block", "reason": ...}` on exit 0. GitHub Copilot CLI
    1.0.125 obeyed both blocks in a live run, and Claude Code 2.1.346 the Stop one; its docs say it
    obeys the prompt one, which was not run (evals/results/e2e-20261213-copilot-cli-583/). Copilot
    CLI only logged the exit 2 they used to block with, and let the prompt or the stop go on (#583).
    The reason is on stderr too, for a run by hand."""
    if r.returncode != 0:
        return ""
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return ""
    if not isinstance(out, dict) or out.get("decision") != "block" or not isinstance(out.get("reason"), str):
        return ""
    # Whitespace aside: without python3 the shell folds the reason onto one line.
    assert " ".join(out["reason"].split()) in " ".join(r.stderr.split()), "the reason goes to stderr as well"
    return out["reason"]


def let_through(r: subprocess.CompletedProcess) -> bool:
    """The hook let the prompt or the stop go on: exit 0, and no block anywhere on stdout.

    Exit 0 alone says nothing since okl's hooks block on exit 0 too (#583); and stdout is searched,
    not parsed, so a block printed after a briefing is still a block."""
    return r.returncode == 0 and not re.search(r'"decision"\s*:\s*"block"', r.stdout)
