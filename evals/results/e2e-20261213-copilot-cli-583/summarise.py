"""Summarise a Copilot CLI session's events.jsonl: each hook's input and output, what reached the
model (system reminders, tool-result guidance), and the tool calls. Paths shortened."""
import json, os, re, sys
home = os.path.expanduser("~"); scratch = "<scratch>"
def short(s): return s.replace(scratch, "<scratch>").replace(home, "~")
def clip(s, n=220):
    s = " ".join(str(s).split()); return s if len(s) <= n else s[:n] + f"… [{len(s)} chars]"
path = sys.argv[1]; sid = os.path.basename(os.path.dirname(path))
print(f"== session {sid}")
for line in open(path):
    e = json.loads(line); t = e.get("type"); d = e.get("data") or {}
    if t == "session.start":
        print("copilotVersion:", d.get("copilotVersion"), "| model:", (d.get("selectedModel") or d.get("model")), "| cwd:", short(str((d.get("context") or {}).get("cwd") or d.get("cwd"))))
    elif t == "hook.start":
        inp = d.get("input") or {}
        what = inp.get("prompt") or inp.get("toolName") or inp.get("stopReason") or inp.get("source") or ""
        extra = f" stop_hook_active={inp.get('stop_hook_active')}" if "stop_hook_active" in inp else ""
        print(f"  hook.start {d.get('hookType')}: {clip(short(what), 120)}{extra}")
    elif t == "hook.end":
        out = d.get("output")
        if out is None: print(f"  hook.end   {d.get('hookType')}: success={d.get('success')} output=none")
        else:
            keys = sorted(out) if isinstance(out, dict) else type(out).__name__
            body = out.get("additionalContext") or out.get("reason") or "" if isinstance(out, dict) else out
            dec = f" decision={out.get('decision')}" if isinstance(out, dict) and out.get("decision") else ""
            print(f"  hook.end   {d.get('hookType')}: success={d.get('success')} keys={keys}{dec} | {clip(short(body), 160)}")
    elif t == "user.message":
        tc = d.get("transformedContent") or ""
        rem = re.findall(r"<system_reminder>(.*?)</system_reminder>", tc, re.S)
        print(f"  user.message: {clip(short(d.get('content')), 100)}")
        print(f"    system_reminder blocks: {len(rem)}" + (f" | first: {clip(short(rem[0]), 160)}" if rem else ""))
    elif t == "tool.execution_complete":
        res = (d.get("result") or {}).get("content") or ""
        g = res.split("Additional guidance from postToolUse hooks:", 1)
        tail = f" | postToolUse guidance: {clip(short(g[1]), 160)}" if len(g) == 2 else ""
        print(f"  tool done: success={d.get('success')}{tail}")
    elif t == "tool.execution_start":
        print(f"  tool call: {d.get('toolName')} {clip(short(json.dumps(d.get('arguments') or {})), 100)}")
    elif t == "assistant.message" and d.get("content"):
        print(f"  assistant: {clip(short(d.get('content')), 140)}")
