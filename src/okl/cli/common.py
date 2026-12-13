"""Helpers more than one command group uses."""
from __future__ import annotations

import json
import sys
from typing import Any


def hook_context(event: str, text: str) -> dict[str, Any]:
    """The JSON a hook prints to put `text` into the agent's context, in both agents' shapes.

    Claude Code reads `hookSpecificOutput.additionalContext`. GitHub Copilot CLI runs the same hooks
    from `.claude/settings.json` but reads only a top-level `additionalContext`, and dropped every
    briefing okl gave it (#583; evals/results/e2e-20261212-copilot-cli/). Each agent ignores the
    other's key (Claude Code 2.1.346 checked in a session of its own:
    evals/results/e2e-20261213-copilot-cli-583/README.md), so the text arrives once."""
    return {"additionalContext": text,
            "hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def _print_json(obj: object) -> None:
    """Dump a result as indented JSON.

    The `--format json` path exists so other tools can consume a check without
    parsing the human briefing, which is markdown and free to change wording.
    """
    json.dump(obj, sys.stdout, indent=2)
    sys.stdout.write("\n")
