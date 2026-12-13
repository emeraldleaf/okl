"""Summarise a Copilot CLI session's events.jsonl: each hook's input and output, what reached the
model (system reminders, tool-result guidance), and the tool calls. Paths shortened.

    python summarise.py <events.jsonl> [<scratch dir>]

The scratch dir, when given, is printed as <scratch>; the home folder as ~.
"""

import json
import re
import sys
from pathlib import Path

HOME = str(Path("~").expanduser())
SCRATCH = sys.argv[2] if len(sys.argv) > 2 else None


def short(s: str) -> str:
    """The text with the scratch dir and the home folder shortened."""
    if SCRATCH:
        s = s.replace(SCRATCH, "<scratch>")
    return s.replace(HOME, "~")


def clip(s: object, n: int = 220) -> str:
    """The text on one line, cut at n characters with its full length said."""
    text = " ".join(str(s).split())
    return text if len(text) <= n else text[:n] + f"… [{len(text)} chars]"


def hook_end(d: dict) -> str:
    """One line for a hook's answer: its keys, any decision, and its text."""
    out = d.get("output")
    if out is None:
        return f"  hook.end   {d.get('hookType')}: success={d.get('success')} output=none"
    if isinstance(out, dict):
        keys: object = sorted(out)
        body = out.get("additionalContext") or out.get("reason") or ""
        dec = f" decision={out.get('decision')}" if out.get("decision") else ""
    else:
        keys, body, dec = type(out).__name__, out, ""
    return (f"  hook.end   {d.get('hookType')}: success={d.get('success')} keys={keys}{dec}"
            f" | {clip(short(str(body)), 160)}")


def session_start(d: dict) -> list[str]:
    """The Copilot version, the model and the folder it started in."""
    cwd = str((d.get("context") or {}).get("cwd") or d.get("cwd"))
    model = d.get("selectedModel") or d.get("model")
    return [f"copilotVersion: {d.get('copilotVersion')} | model: {model} | cwd: {short(cwd)}"]


def hook_start(d: dict) -> list[str]:
    """Which hook ran, and on what."""
    inp = d.get("input") or {}
    what = (inp.get("prompt") or inp.get("toolName") or inp.get("stopReason")
            or inp.get("source") or "")
    extra = (f" stop_hook_active={inp.get('stop_hook_active')}"
             if "stop_hook_active" in inp else "")
    return [f"  hook.start {d.get('hookType')}: {clip(short(what), 120)}{extra}"]


def user_message(d: dict) -> list[str]:
    """The prompt, and the hook context the model got with it."""
    tc = d.get("transformedContent") or ""
    rem = re.findall(r"<system_reminder>(.*?)</system_reminder>", tc, re.S)
    first = f" | first: {clip(short(rem[0]), 160)}" if rem else ""
    return [f"  user.message: {clip(short(str(d.get('content'))), 100)}",
            f"    system_reminder blocks: {len(rem)}{first}"]


def tool_done(d: dict) -> list[str]:
    """A tool's end, with any postToolUse hook's guidance in its result."""
    res = (d.get("result") or {}).get("content") or ""
    g = res.split("Additional guidance from postToolUse hooks:", 1)
    tail = f" | postToolUse guidance: {clip(short(g[1]), 160)}" if len(g) == 2 else ""
    return [f"  tool done: success={d.get('success')}{tail}"]


def tool_call(d: dict) -> list[str]:
    """A tool call and its arguments."""
    args = clip(short(json.dumps(d.get("arguments") or {})), 100)
    return [f"  tool call: {d.get('toolName')} {args}"]


def assistant(d: dict) -> list[str]:
    """What the agent said, when it said anything."""
    return [f"  assistant: {clip(short(d['content']), 140)}"] if d.get("content") else []


LINES = {
    "session.start": session_start,
    "hook.start": hook_start,
    "hook.end": lambda d: [hook_end(d)],
    "user.message": user_message,
    "tool.execution_complete": tool_done,
    "tool.execution_start": tool_call,
    "assistant.message": assistant,
}


def main() -> None:
    """Print the summary of the events file named first."""
    path = Path(sys.argv[1])
    print(f"== session {path.parent.name}")
    with path.open() as f:
        for line in f:
            e = json.loads(line)
            lines = LINES.get(e.get("type"), lambda _d: [])
            for out in lines(e.get("data") or {}):
                print(out)


if __name__ == "__main__":
    main()
