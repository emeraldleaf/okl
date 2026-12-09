"""The drawn diagrams under docs/architecture/ stay true to the code.

okl retired its last hand-drawn architecture diagram (93933d7) after a review found it wrong in
four places that nothing had checked. The six diagrams now (the five docs/ARCHITECTURE.md shows,
and the development workflow docs/DEVELOPING.md links) are drawn too, so each must name
only commands, flags, MCP tools, hook events, files, folders, functions and briefing marks the
code still has, and its render must name the same ones as its source.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "ci" / "check-diagram-names.py"


def test_the_drawn_diagrams_name_only_what_the_code_has():
    """Every drawn diagram passes the name check CI runs on it."""
    diagrams = sorted(str(p) for p in (ROOT / "docs" / "architecture").glob("*.excalidraw"))
    assert len(diagrams) == 6, diagrams
    r = subprocess.run([sys.executable, str(CHECK), *diagrams], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_name_check_fails_on_each_kind_of_name_the_code_lacks(tmp_path):
    """Each kind it checks, given a name the code does not have, is reported; real names and
    prose beside them are not. Without this, a check that matched nothing would pass every
    diagram."""
    def diagram(*texts: str) -> Path:
        p = tmp_path / f"d{len(list(tmp_path.iterdir()))}.excalidraw"
        p.write_text(json.dumps({"type": "excalidraw", "elements": [
            {"type": "text", "text": t} for t in texts]}))
        return p

    def run(p: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(CHECK), str(p)], capture_output=True,
                              text=True, cwd=ROOT)

    # ARRANGE / ACT — real names, and prose that only looks like a command
    good = run(diagram("okl check --task x --format hook", "okl_record", "UserPromptSubmit",
                       "stop-okl-encode.sh", ".github/workflows/okl-verify.yml", "STALE",
                       "okl runs it", "git push --no-verify",
                       # files, folders and functions, as the code map and command paths name them
                       "src/okl/cli/ lessons.py cmd_check() core.check() Client.check()",
                       "drift.scan_drift() pyproject.toml THESIS.md",
                       # runtime and example paths, deliberately exempt
                       ".okl/config.json app/orders.py"))
    # ASSERT (1)
    assert good.returncode == 0, good.stdout + good.stderr

    # ACT / ASSERT (2) — one unknown of each kind, each named in the report
    bad = run(diagram("okl frobnicate", "okl check --no-such-flag", "okl_teleport", "PreCompact",
                      "UserPromptSubmitted", "stop-okl-encode2.sh", "gates/ghost.yml", "UNVANISHED",
                      "src/okl/nowhere.py", "src/okl/ghost/", "core.frobnicate()", "store.check()",
                      "cmd_vanish()", "storex.check()"))
    assert bad.returncode == 1, bad.stdout
    # A misspelt hook event fails as well as an unregistered one (CodeRabbit on #383), and a
    # function qualified with a module must be defined in that module: store.py has no check(),
    # and no module is called storex, though core defines check() (CodeRabbit on #385).
    for name in ("okl frobnicate", "--no-such-flag", "okl_teleport", "PreCompact",
                 "UserPromptSubmitted", "stop-okl-encode2.sh", "gates/ghost.yml", "UNVANISHED",
                 "src/okl/nowhere.py", "src/okl/ghost/", "core.frobnicate", "store.check",
                 "cmd_vanish", "storex.check"):
        assert f"FAIL: {name}" in bad.stdout, (name, bad.stdout)


def test_a_render_that_disagrees_with_its_source_fails(tmp_path):
    """The .svg is what people read. One whose names or words differ from its .excalidraw (a
    source edited and never re-exported) fails, and so does a name only the render shows that the
    code lacks (CodeRabbit on #383). A render that agrees passes."""
    src = tmp_path / "d.excalidraw"
    src.write_text(json.dumps({"type": "excalidraw", "elements": [
        {"type": "text", "text": "okl check --task x <y>\nlessons cite  their source"}]}))
    svg = tmp_path / "d.svg"

    def run(render: str) -> subprocess.CompletedProcess[str]:
        svg.write_text("<svg>" + "".join(f'<text x="0">{line}</text>' for line in render.split("\n")) + "</svg>")
        return subprocess.run([sys.executable, str(CHECK), str(src)], capture_output=True,
                              text=True, cwd=ROOT)

    # ASSERT (1) — agrees, with the escaping Excalidraw writes and a line per <text>
    agrees = run("okl check --task x &lt;y&gt;\nlessons cite their source")
    assert agrees.returncode == 0, agrees.stdout
    # (1b) — prose changed and no name did: the render still shows the old words (#415)
    prose = run("okl check --task x &lt;y&gt;\nlessons cite nothing")
    assert prose.returncode == 1, prose.stdout
    assert "only the .excalidraw says 'lessons cite their source'" in prose.stdout, prose.stdout
    assert "only the .svg says 'lessons cite nothing'" in prose.stdout, prose.stdout
    # (2) — a stale render: real names, but not the source's
    stale = run("okl record --task x")
    assert stale.returncode == 1 and "the render does not match its source" in stale.stdout, stale.stdout
    assert "only the .excalidraw names check" in stale.stdout and "only the .svg names record" in stale.stdout
    # (3) — a name only the render shows, which the code lacks
    ghost = run("okl check --task x okl_teleport")
    assert ghost.returncode == 1 and "FAIL: okl_teleport: no such MCP tool" in ghost.stdout, ghost.stdout
