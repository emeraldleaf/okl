#!/usr/bin/env python3
"""Every file and folder of this repository that a living doc names is there (#314).

`ci/check-doc-commands.py` holds the commands the docs write and `ci/check-diagram-names.py` the names
a diagram draws; a doc's own file names were held by nothing, so a module moved or a script renamed
left the page pointing at the old one. This reads the code in README.md, CLAUDE.md, CONTRIBUTING.md,
evals/README.md and the living pages of docs/ (inline code, fenced blocks and `<code>`), and takes as a
name of this repository, unless it is on a list below:

  - a file, by its extension: any that a file git tracks has (`src/okl/drift.py`, `hooks/*.sh`, `server.json`).
    One named with no folder is looked for in all of them,
  - a folder, or a file without an extension, that starts with one of this repository's folders (`src/okl/cli/`),
  - the name after `::` in a Python file, which that file must define.

A page also names files that are not here. Those okl writes in the reader's repository are in WRITTEN,
each with the source here that writes it, which must still be here and name the file: that much is
checked, not that okl still installs it. The reader's own, in an example, are in EXAMPLES. An entry no
page names any more, or that names a file now here, fails too. A folder named without a file in it, once
its top folder is gone, reads as the reader's and is not caught.

Dated records are left out, as check-doc-commands leaves them: a moved file is history there. So are
the files okl ships and docs/FROM-SCRATCH.md, which builds the reader's repository: their paths are the
reader's. Link targets are gates/check-links.sh's. Which files there are is git's answer; what is in them
is read as this checkout has it, so a page corrected with its code is held before the commit.

Exit codes: 0 every name is there, 1 one is not or a list is out of date, 2 the check did not run.
"""
from __future__ import annotations

import ast
import fnmatch
import importlib
import re
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":   # a crash is "did not run": exit 2, never 1 (ci/_ran.py)
    import _ran
    _ran.install()

REPO = Path(__file__).resolve().parent.parent
if str(REPO / "ci") not in sys.path:
    sys.path.insert(0, str(REPO / "ci"))
_doc_commands = importlib.import_module("check-doc-commands")   # the code a doc shows is read one way
from okl.gitenv import git_env  # noqa: E402 - check-doc-commands makes this checkout's okl importable

OUTSIDE_DOCS = ("README.md", "CLAUDE.md", "CONTRIBUTING.md", "evals/README.md")
LEFT_OUT = ("docs/research/", "docs/FROM-SCRATCH.md")     # beside what check-doc-commands calls dated

# What a page names that okl writes in the reader's repository, and the source here that writes it: the file
# okl copies, or the module that names it.
WRITTEN = {
    ".claude/commands/seed-from-codebase.md": "src/okl/scaffold/claude/commands/seed-from-codebase.md",
    ".claude/skills/RECOMMENDED-COMPANIONS.md": "src/okl/scaffold/claude/skills/RECOMMENDED-COMPANIONS.md",
    ".github/CODEOWNERS": "src/okl/codeowners.py",
    ".github/copilot-instructions.md": "src/okl/scaffold/copilot/copilot-instructions.md",
    ".github/okl-version": "src/okl/cli/install.py",
    ".github/workflows/method-gates.yml": "src/okl/scaffold/ci/method-gates.yml",
    ".okl/config.json": "src/okl/client.py",
    ".okl/review-last.md": "src/okl/client.py",
    ".okl/review-unread.md": "src/okl/client.py",
    ".vscode/mcp.json": "src/okl/cli/install.py",
    "config.json": "src/okl/client.py",
    "evals/run_evals.py": "src/okl/scaffold/evals/run_evals.py",
    "last-report.md": "ci/lesson-review.sh",
    "okl-bootstrap.json": "src/okl/bootstrap.py",
    "okl-from-docs.json": "src/okl/scaffold/claude/commands/seed-from-docs.md",
    "runs.jsonl": "ci/lesson-review.sh",
    "status.log": "ci/lesson-review.sh",
}
# The reader's own files, in an example: the file, or a folder (ending in /) and everything in it.
EXAMPLES = {
    ".claude/rules/", ".github/instructions/", "GEMINI.md", "app/", "docs/adr/", "docs/specs/", "okl-lessons.json",
    "package.json", "requirements.txt", "scripts/okl-setup.sh", "src/orders.py",
    "tests/test_checkout.py", "tests/test_errors.py", "tests/test_orders.py", "tests/test_ownership.py",
    "tests/test_readme_claims.py",
}

_PATH = re.compile(r"\.{0,2}[\w*][\w.*-]*(?:/[\w.*-]+)*/?")


def tracked() -> list[str]:
    """What git tracks: an untracked file is not the repo's (CLAUDE.md: audits read the repo). In this
    repository, whatever GIT_DIR a git hook of another one handed down."""
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, text=True, check=True,
                         env=git_env(REPO)).stdout
    return [f for f in out.split("\0") if f]


def docs(files: list[str]) -> dict[str, str]:
    """The living docs, listed from git: a page not committed is not the repo's (CLAUDE.md)."""
    keep = [f for f in files if f in OUTSIDE_DOCS or (f.startswith("docs/") and f.endswith((".md", ".html"))
            and not f.startswith(LEFT_OUT) and not _doc_commands.dated(f))]
    return {f: (REPO / f).read_text() for f in keep}


def names(text: str, files: list[str]) -> set[tuple[str, str]]:
    """Each (path, name after `::`) in a doc's code that reads as a file or folder."""
    folders = {f.split("/")[0] for f in files if "/" in f}
    kinds = {Path(f).suffix for f in files} - {""}
    found = set()
    for code in _doc_commands.code_in(text):
        for word in re.split(r"[\s\"'=,;()\[\]|]+", code):
            word, _, member = word.partition("::")
            word = re.sub(r":\d+(?:-\d+)?$", "", word).rstrip(":").removeprefix("./")
            word = word.rstrip(".") if not word.endswith("..") else word
            if not _PATH.fullmatch(word):
                continue                                  # a placeholder, a URL, an option
            first, slash, _ = word.partition("/")
            if (slash and first in folders) or (Path(word).suffix in kinds and Path(word).stem.strip("*")):
                found.add((word, re.match(r"\w*(?:::\w+)*", member)[0]))
    return found


def _here(path: str, files: list[str]) -> list[str]:
    """The tracked files `path` names: that file, what is in that folder, what a pattern matches, or, for a
    file named alone or by its last folders (`cli/__init__.py`), each one that ends so. Not for a path that
    starts at one of this repository's folders: `hooks/x.sh` gone from here is not okl's scaffold copy of it."""
    if "/" not in path:
        return [f for f in files if fnmatch.fnmatchcase(f.rsplit("/", 1)[-1], path)]
    whole = path.rstrip("/")
    if "*" in whole:
        return [f for f in files if fnmatch.fnmatchcase(f, whole)]
    return ([f for f in files if f == whole or f.startswith(whole + "/")]
            or [f for f in files if f.endswith("/" + path)
                and not any(g.startswith(path.split("/")[0] + "/") for g in files)])


def _defines(file: str, name: str) -> bool:
    """Whether a Python file defines `name`, each part of `Class::method` inside the one before."""
    inside: list[ast.AST] = [ast.parse((REPO / file).read_text())]
    for part in name.split("::"):
        inside = [n for scope in inside for n in ast.walk(scope) if n is not scope
                  and isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.name == part]
    return bool(inside)


def _writes(source: str, path: str, files: list[str]) -> bool:
    """Whether `source` is here and is the file okl copies to `path`, or a module that names it."""
    name = path.rsplit("/", 1)[-1]
    return source in files and (source.endswith("/" + name) or name in (REPO / source).read_text())


def problems(pages: dict[str, str], files: list[str], written: dict[str, str],
             examples: set[str]) -> tuple[list[str], int]:
    """Every name with nothing behind it, every entry of the two lists that no longer holds, and how many
    names were read."""
    bad, used, checked = [], set(), 0
    for page, text in pages.items():
        for path, member in sorted(names(text, files)):
            checked += 1
            here = _here(path, files)
            if here:
                if member and not any(f.endswith(".py") and _defines(f, member) for f in here):
                    bad.append(f"{page}: `{path}` has no {member}")
                continue
            entry = next((e for e in [*written, *examples]
                          if path == e or (e.endswith("/") and (path + "/").startswith(e))), None)
            if entry is None:
                bad.append(f"{page}: `{path}` is not in this repository")
            used.add(entry)
    for entry in [*written, *sorted(examples)]:
        if _here(entry, files):
            bad.append(f"{entry} is in this repository now: take it off the list")
        elif entry not in used:
            bad.append(f"no page names {entry} any more: take it off the list")
    bad += [f"{source} does not write {path} any more: correct the pages that name it"
            for path, source in written.items() if not _writes(source, path, files)]
    return bad, checked


if __name__ == "__main__":
    all_files = tracked()
    found, checked = problems(docs(all_files), all_files, WRITTEN, EXAMPLES)
    if not checked:   # found no name to check: did not run, never a finding (lesson n_5ddb0776a863)
        print("DOC PATHS NOT CHECKED: no file name found in the docs", file=sys.stderr)  # noqa: T201
        sys.exit(2)
    if found:
        sys.exit("DOC PATHS THAT ARE NOT THERE:\n  " + "\n  ".join(found)
                 + "\nCorrect the page. A file okl writes in the reader's repository goes in WRITTEN, and the "
                 "reader's own, in an example, in EXAMPLES.")
    print("DOC PATHS EXIST", checked, "names")  # noqa: T201 - a check script reports on stdout
