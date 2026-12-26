"""Which pages does a code change make due? REPORT §4cc (#317). Reads git; no model call.

    python3 evals/page_links.py candidates     # the commits to read, by a fixed pattern
    python3 evals/page_links.py score          # each rule's reach on the cases, and the pages it names
    python3 evals/page_links.py explore        # wider rules, tried on the same cases after the result
"""
from __future__ import annotations

import collections
import functools
import itertools
import json
import random
import re
import statistics
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from okl.gitenv import git_env  # noqa: E402 - this checkout's okl

CASES = REPO / "evals" / "page_links_cases.jsonl"
UP_TO, SINCE = "ea6f126e", "2026-11-01T00:00:00Z"   # with its time: git reads a bare date as that day at the hour now
SAYS_BEHIND = re.compile(
    r"\bstale\b|out of date|out-of-date|outdated|still (?:said|says|say|called|calls|named|names|listed|lists|described"
    r"|describes|promised|promises|showed|shows|told|tells|claimed|claims|read|reads)|no longer (?:true|holds?|matche?s?)"
    r"|catch(?:es)? up|caught up|in line|drifted|match(?:es)? the code|contradict|had not followed|never updated"
    r"|left behind|fell behind|fallen behind|behind the code"
    r"|(?:docs?|page|guide|README|diagram|sheet)s? (?:said|says|say) ", re.I)
NOT_LIVING = ("docs/posts/", "docs/decisions/", "docs/research/", "evals/", "CHANGELOG", "seed/", "src/", ".claude/")
CODE = ("src/okl/", "hooks/", "ci/", "gates/")
RULES = ("R1", "R2", "R3", "R4")

_FILE = re.compile(r"(?:src/okl|hooks|ci|gates)/[\w./-]+\.(?:py|sh|yml)|\b[a-z_]+\.py\b|[a-z-]+\.sh\b")
_COMMAND = re.compile(r"\bokl ([a-z][a-z-]{2,})\b")
# Narrower than §4cc's words, and left as scored: `shown` keeps only names with an underscore and these flags.
_NAME = re.compile(r"--[a-z][a-z-]{3,}|[A-Za-z_]\w{4,}")


def git(*args: str) -> str:
    """What git prints about this repository."""
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, errors="replace",
                          check=True, env=git_env(REPO)).stdout


def living(file: str) -> bool:
    """A page meant to be true today: not a dated record, a receipt or a file okl ships."""
    return (file.endswith((".md", ".html", ".excalidraw")) and not file.startswith(NOT_LIVING)
            and "RECEIPT" not in file and "/receipts/" not in file)


def candidates() -> list[tuple[str, str, str]]:
    """(commit, date, message) for each commit that touches a living page and says one had fallen behind."""
    out = []
    log = git("log", "--no-merges", "--format=%x01%h%x02%cs%x02%B%x03", "--name-only", UP_TO)
    for record in log.split("\x01")[1:]:
        head, files = record.split("\x03")
        commit, date, message = head.split("\x02")
        if SAYS_BEHIND.search(message) and any(living(f) for f in files.split("\n") if f):
            out.append((commit, date, message.strip()))
    return out


@functools.lru_cache(None)
def shown(blob: str) -> tuple[collections.Counter, frozenset[str]]:
    """The code files a page names, with how often, and the names it shows as code."""
    text = git("cat-file", "blob", blob)
    files = collections.Counter(f.split("/")[-1] for f in _FILE.findall(text))
    code = re.findall(r"`([^`\n]+)`", text) + re.findall(r"<code>(.*?)</code>", text)
    code += re.findall(r"^```.*?^```", text, re.S | re.M) + ([text] if '"type": "excalidraw"' in text else [])
    return files, frozenset(n for n in _NAME.findall(" ".join(code)) if "_" in n or n.startswith("--"))


def named(change: str) -> dict[str, set[str]] | None:
    """The pages each rule names for one change to main, or None if it changes no code."""
    files = [f for f in git("diff", "--name-only", f"{change}^1", change).split("\n") if f]
    code = [f for f in files if f.startswith(CODE) and "/scaffold/" not in f]
    if not code:
        return None
    diff = git("diff", "-U0", f"{change}^1", change, "--", *code).splitlines()
    gone = set(_NAME.findall(" ".join(ln[1:] for ln in diff if ln.startswith("-") and not ln.startswith("---"))))
    new = set(_NAME.findall(" ".join(ln[1:] for ln in diff if ln.startswith("+") and not ln.startswith("+++"))))
    touched, out = {f.split("/")[-1] for f in code}, {r: set() for r in RULES}
    for line in git("ls-tree", "-r", f"{change}^1").splitlines():
        meta, page = line.split("\t")
        if not living(page) or page in files:
            continue
        names_files, names = shown(meta.split()[2])
        hit = touched & set(names_files)
        if hit:
            out["R1"].add(page)
        if hit and names & gone:
            out["R2"].add(page)
        if touched & {f for f, _ in names_files.most_common(3)}:
            out["R3"].add(page)
        if names & (gone | new):
            out["R4"].add(page)
    return out


def check_cases() -> None:
    """Stop if a row names a commit this history lacks, or a page not there before the change: every rule would
    count it as a miss, and the reach would read lower for a typing slip."""
    for n, line in enumerate(CASES.read_text().splitlines(), 1):
        row = json.loads(line)
        for sha in (row["commit"], row.get("change", row["commit"])):
            if not re.fullmatch("[0-9a-f]{8}", sha):      # also keeps git from reading it as an option
                sys.exit(f"{CASES.name}:{n}: {sha!r} is not a commit id of eight characters")
            git("cat-file", "-e", f"{sha}^{{commit}}")
        if "page" in row and not git("ls-tree", "--name-only", f"{row['change']}^1", "--", row["page"]).strip():
            sys.exit(f"{CASES.name}:{n}: {row['page']} is not a file before {row['change']}")


def intervals(rows: list[dict], hits: dict[str, list[bool]], volume: list[dict]) -> None:
    """Print a 95% interval for each rule's reach, drawing whole changes since cases of one change go together,
    and for its pages per pull request."""
    draw, groups = random.Random(317), collections.defaultdict(list)  # noqa: S311 - a resample, not a secret
    for i, row in enumerate(rows):
        groups[row["change"]].append(i)
    keys = list(groups)
    picks = [[i for k in draw.choices(keys, k=len(keys)) for i in groups[k]] for _ in range(10_000)]
    print(f"95% intervals, 10,000 draws: reach over {len(keys)} changes, pages over {len(volume)} pull requests")
    for rule in RULES:
        got = sorted(sum(hits[rule][i] for i in p) / len(p) for p in picks)
        n = [len(v[rule]) for v in volume]
        pages = sorted(statistics.fmean(draw.choices(n, k=len(n))) for _ in range(10_000))
        print(f"  {rule}: reach {got[250]:.0%} to {got[9749]:.0%}, pages {pages[250]:.1f} to {pages[9749]:.1f}")


def cases(kind: str) -> Iterator[dict]:
    """The rows of one kind: "was", a sentence the change made false, or "omits", a page that says nothing false and
    leaves out what the change added. A candidate that is neither carries "not", its reason."""
    for line in CASES.read_text().splitlines():
        row = json.loads(line)
        if kind in row:
            yield row


def reach(kind: str) -> tuple[list[dict], dict[str, list[bool]]]:
    """Print which rules name each case's page, and how many each catches; the cases, and each rule's hits."""
    rows = sorted(cases(kind), key=lambda r: git("log", "-1", "--format=%ct", r["commit"]))
    hits, edited = {r: [] for r in RULES}, 0
    for row in rows:
        found = named(row["change"]) or {r: set() for r in RULES}
        own = row["page"] in git("diff", "--name-only", f"{row['change']}^1", row["change"]).split("\n")
        edited += own
        for rule in RULES:
            hits[rule].append(row["page"] in found[rule])
        print(" ", row["commit"], row["change"], row["page"], " ".join(r for r in RULES if hits[r][-1]) or "-",
              "(the change edited this page)" if own else "")
    print(f"{len(rows)} cases, {edited} on a page the change itself edited: "
          + ", ".join(f"{r} {sum(got)} ({sum(got) / len(got):.0%})" for r, got in hits.items()) + "\n")
    return rows, hits


def score() -> None:
    """Print each rule's reach on the cases and the pages it names per pull request."""
    check_cases()
    print("A sentence the change made false")
    rows, hits = reach("was")
    print("Nothing false, something left out")
    reach("omits")
    merges = git("log", "--first-parent", "--merges", f"--since={SINCE}", "--format=%H", UP_TO).split()
    volume = [v for v in map(named, merges) if v is not None]
    print(f"Pages named per pull request, over {len(volume)} that change code")
    for rule in RULES:
        n = [len(v[rule]) for v in volume]
        print(f"  {rule}: mean {statistics.mean(n):.1f}, median {statistics.median(n):g}, most {max(n)}, none in {n.count(0)}")
    print()
    intervals(rows, hits, volume)


def wider(change: str, commands: bool = False, removed_only: bool = False) -> set[str] | None:
    """The pages R4 names when a page the change edited counts too; with `commands`, also a page that names an okl
    command the changed lines name; with `removed_only`, reading only the lines the change removed or rewrote."""
    code = [f for f in git("diff", "--name-only", f"{change}^1", change).split("\n")
            if f.startswith(CODE) and "/scaffold/" not in f]
    if not code:
        return None
    diff = git("diff", "-U0", f"{change}^1", change, "--", *code).splitlines()
    lines = [ln for ln in diff if ln[:1] in ("-", "" if removed_only else "+") and ln[:3] not in ("---", "+++") and ln]
    names, said = set(_NAME.findall(" ".join(ln[1:] for ln in lines))), set()
    if commands:
        # A hunk's heading names the function it is in: with `removed_only`, only a hunk that removed something.
        heads = [ln for ln, after in itertools.pairwise(diff)
                 if ln.startswith("@@") and (after.startswith("-") or not removed_only)]
        near = " ".join(heads + lines)
        said = {m for ln in lines for m in _COMMAND.findall(ln)} | {m.replace("_", "-") for m in re.findall(r"\bcmd_(\w+)", near)}
    out = set()
    for line in git("ls-tree", "-r", f"{change}^1").splitlines():
        meta, page = line.split("\t")
        if living(page) and (shown(meta.split()[2])[1] & names or said & named_commands(meta.split()[2])):
            out.add(page)
    return out


@functools.lru_cache(None)
def named_commands(blob: str) -> frozenset[str]:
    """The okl commands a page names."""
    return frozenset(_COMMAND.findall(git("cat-file", "blob", blob)))


def explore() -> None:
    """Print the wider rules' reach and pages. They were tried after the result, so they only say what to test next."""
    check_cases()
    rows = list(cases("was"))
    merges = git("log", "--first-parent", "--merges", f"--since={SINCE}", "--format=%H", UP_TO).split()
    for name, how in (("R4, edited pages too", {}), ("and okl's command names", {"commands": True}),
                      ("and removed lines only", {"commands": True, "removed_only": True})):
        hits = sum(row["page"] in (wider(row["change"], **how) or ()) for row in rows)
        n = [len(v) for v in (wider(m, **how) for m in merges) if v is not None]
        print(f"  {name}: {hits} of {len(rows)}, pages mean {statistics.mean(n):.1f}, median {statistics.median(n):g}, "
              f"most {max(n)}")


if __name__ == "__main__":
    if sys.argv[1:] == ["candidates"]:
        found = candidates()
        for commit, date, message in found:
            print(f"{commit} {date} {message.splitlines()[0]}")
        print(len(found))
    elif sys.argv[1:] == ["score"]:
        score()
    elif sys.argv[1:] == ["explore"]:
        explore()
    else:
        sys.exit(__doc__)
