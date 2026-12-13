"""Start the workspace .mcp.json okl entry as VS Code does (cwd = workspace root) and talk MCP to it.

Usage: python3 mcp_smoke.py <repository root>. As run for this receipt, the okl_check call
passes `paths`, which okl_check does not take (its argument is `path`), so the briefing comes
from the task words alone; README.md says so.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

root = sys.argv[1]
entry = json.loads((Path(root) / ".mcp.json").read_text())["mcpServers"]["okl"]
dropped = ("CLAUDE_PROJECT_DIR", "OKL_DATABASE_URL", "OKL_SERVICE_URL", "OKL_BIN")
env = {k: v for k, v in os.environ.items() if k not in dropped}
# A smoke's briefing reaches no agent, so it is not exposure: okl must not log it. Added after
# the runs, which logged their smoke calls into the scratch repositories' own stores only.
env["OKL_BRIEFING_LOG"] = "0"
p = subprocess.Popen([entry["command"], *entry["args"]], cwd=root, env=env, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def send(obj: dict) -> None:
    """Write one JSON-RPC message to the server."""
    p.stdin.write(json.dumps(obj) + "\n")
    p.stdin.flush()


def recv() -> dict:
    """Read the server's next reply that carries an id, skipping notifications."""
    while True:
        line = p.stdout.readline()
        if not line:
            raise SystemExit("server closed: " + p.stderr.read()[-2000:])
        msg = json.loads(line)
        if "id" in msg:
            return msg


send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}})
init = recv()["result"]; print("serverInfo:", init["serverInfo"])
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
tools = recv()["result"]["tools"]; print("tools:", [t["name"] for t in tools])
check = next(t for t in tools if t["name"] == "okl_check"); print("okl_check params:", list(check["inputSchema"].get("properties", {})))
print("okl_check annotations:", check.get("annotations"))
send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "okl_check", "arguments": {"task": "Add a 10% discount option to total() in calc.py", "paths": ["calc.py"]}}})
r = recv(); text = "".join(c.get("text", "") for c in r.get("result", {}).get("content", []))
print("okl_check isError:", r.get("result", {}).get("isError"), "| names the cents lesson:", "integer cents" in text)
print(text[:600])
p.stdin.close(); p.terminate()
