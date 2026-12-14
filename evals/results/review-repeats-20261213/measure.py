#!/usr/bin/env python3
"""#605's measuring pass: on a change reviewed against its lessons more than once, how often did a
later review report broken a lesson an earlier review had checked and found held? Calls no model.

Sources (all read-only):
  push  .git/okl-lesson-review/runs.jsonl: one line per review before a push, each lesson's verdict,
        with the branch, base and head it reviewed. Local to the clone that pushed.
  ci    the CI review's pull-request comment (job lesson-review-comment). The job replaces one comment
        per PR, so every earlier review is read from the comment's edit history; a comment names no
        commit, so each version is pinned to the head of the CI run whose comment job wrote it.
  log   the store's in-session review log (review_log, written by `okl recap --log-review`): which
        lessons each sub-agent checked, but no verdict and no commit. Joined by branch only, read from
        the session transcript's own gitBranch field at the review's tool call.

Same diff = same head commit. The push review diffs the head against its fork point from main; CI diffs
GitHub's merge of the same head into main, which carries the same changes. Output: counts as JSON on
stdout, lesson ids and commit ids only (no lesson text, no checker findings).

  python3 evals/results/review-repeats-20261213/measure.py [--repo OWNER/NAME] [--since YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

Review = dict[str, Any]

MARK = "<!-- okl-lesson-review -->"
# A table row: the lesson's id in backticks, then its verdict cell; a broken one is set in bold.
ROW = re.compile(r"^\| `([^`]+)`(?:[^|\\]|\\.)* \| \**([a-z][a-z ]{1,20}?)\** \| ")
# The summary line each report opens with, so a row the pattern misses shows as a mismatch, not a zero.
SUMMARY = re.compile(r"(\d+) broken, (\d+) held, (\d+) with no bearing")
# Every fetch below is one page of at most 100; a source with more is named here, never cut silently.
TRUNCATED: list[dict] = []

PRS_Q = """query($owner:String!,$name:String!,$endCursor:String){repository(owner:$owner,name:$name){
 pullRequests(first:50,after:$endCursor,orderBy:{field:CREATED_AT,direction:DESC}){
  pageInfo{hasNextPage endCursor}
  nodes{number headRefName createdAt closedAt comments(first:100){totalCount nodes{id createdAt
   author{login} md: body userContentEdits(first:1){totalCount}}}}}}}"""
EDITS_Q = """query($id:ID!){node(id:$id){... on IssueComment{userContentEdits(first:100){
 nodes{editedAt diff}}}}}"""


def sh(*cmd: str) -> str:
    """A command's stdout; list-form, so no value reaches a shell."""
    return subprocess.run(list(cmd), capture_output=True, text=True, check=True).stdout


def gh_json(*args: str) -> Any:
    """`gh api` with these arguments, parsed."""
    return json.loads(sh("gh", "api", *args))


def ts(s: str) -> float:
    """An ISO time as epoch seconds."""
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def iso(t: float) -> str:
    """Epoch seconds as a UTC minute."""
    return dt.datetime.fromtimestamp(t, dt.UTC).isoformat()[:16]


def norm(v: str) -> str:
    """One name per verdict across the two report formats."""
    return {"broken": "breaks"}.get(v, v)


def push_reviews() -> list[Review]:
    """Every review before a push this clone kept, with each lesson's verdict."""
    path = Path(sh("git", "rev-parse", "--git-common-dir").strip()) / "okl-lesson-review" / "runs.jsonl"
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            out.append({"kind": "push", "id": r.get("run") or "first", "t": ts(r["at"]), "branch": r.get("branch"),
                        "head": r.get("head"), "base": r.get("base"), "again": bool(r.get("again")),
                        "verdicts": {x["id"]: norm(x["verdict"]) for x in r["findings"]},
                        "unfinished": len(r.get("unfinished") or [])})
    return out


def ci_comments(repo: str, since: str) -> list[tuple[dict, dict]]:
    """(pull request, its lesson-review comment) for each PR opened on or after `since`."""
    owner, name = repo.split("/")
    found, cursor = [], None
    while True:
        args = ["graphql", "-f", "query=" + PRS_Q, "-f", "owner=" + owner, "-f", "name=" + name]
        if cursor:
            args += ["-f", "endCursor=" + cursor]
        page = gh_json(*args)["data"]["repository"]["pullRequests"]
        TRUNCATED.extend({"pr": p["number"], "comments": p["comments"]["totalCount"]}
                         for p in page["nodes"] if p["comments"]["totalCount"] > 100)
        old = any(p["createdAt"][:10] < since for p in page["nodes"])
        found += [(p, c) for p in page["nodes"] if p["createdAt"][:10] >= since for c in p["comments"]["nodes"]
                  if (c["author"] or {}).get("login") == "github-actions" and c["md"].startswith(MARK)]
        if old or not page["pageInfo"]["hasNextPage"]:
            return found
        cursor = page["pageInfo"]["endCursor"]


def versions(c: dict) -> list[tuple[float, str]]:
    """Every version of the comment, oldest first: (time written, body)."""
    if c["userContentEdits"]["totalCount"] == 0:
        return [(ts(c["createdAt"]), c["md"])]
    if c["userContentEdits"]["totalCount"] > 100:
        TRUNCATED.append({"comment": c["id"], "edits": c["userContentEdits"]["totalCount"]})
    nodes = gh_json("graphql", "-f", "query=" + EDITS_Q, "-f", "id=" + c["id"])["data"]["node"]["userContentEdits"]["nodes"]
    return sorted((ts(n["editedAt"]), n["diff"]) for n in nodes if n.get("diff"))


def comment_windows(repo: str, p: dict) -> list[tuple[float, float, str, int]]:
    """(start, end, head sha, run id) of each lesson-review-comment job on the PR's branch."""
    lo, hi = p["createdAt"][:10], (p["closedAt"] or "9999")[:10]
    listed = gh_json(f"repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request"
                     f"&branch={quote(p['headRefName'], safe='')}&per_page=100")
    if listed["total_count"] > len(listed["workflow_runs"]):
        TRUNCATED.append({"pr": p["number"], "runs": listed["total_count"]})
    out = []
    for r in listed["workflow_runs"]:
        if not lo <= r["created_at"][:10] <= hi:
            continue
        jobs = gh_json(f"repos/{repo}/actions/runs/{r['id']}/jobs?filter=all&per_page=100")
        if jobs["total_count"] > len(jobs["jobs"]):
            TRUNCATED.append({"run": r["id"], "jobs": jobs["total_count"]})
        out += [(ts(j["started_at"]), ts(j["completed_at"]), r["head_sha"], r["id"]) for j in jobs["jobs"]
                if j["name"] == "lesson-review-comment" and j.get("started_at") and j.get("completed_at")]
    return out


def ci_reviews(repo: str, since: str) -> tuple[list[Review], list[dict], collections.Counter, list[dict]]:
    """Every CI review the comments kept, each pinned to the head its run reviewed."""
    out, unpinned, vocab, mismatched = [], [], collections.Counter(), []
    for p, c in ci_comments(repo, since):
        wins = comment_windows(repo, p)
        for t, body in versions(c):
            hit = [w for w in wins if w[0] - 5 <= t <= w[1] + 5]
            verdicts = {m[1]: norm(m[2]) for m in map(ROW.match, body.splitlines()) if m}
            vocab.update(verdicts.values())
            s = SUMMARY.search(body)
            got = collections.Counter(verdicts.values())
            if s and (int(s[1]), int(s[2]), int(s[3])) != (got["breaks"], got["holds"], got["no bearing"]):
                mismatched.append({"pr": p["number"], "t": iso(t), "says": s[0], "parsed": dict(got)})
            head = hit[0][2] if len(hit) == 1 else None
            if head is None:
                unpinned.append({"pr": p["number"], "t": iso(t), "windows": len(hit)})
            out.append({"kind": "ci", "id": f"pr{p['number']}@{iso(t)}", "t": t, "pr": p["number"],
                        "branch": p["headRefName"], "head": head, "verdicts": verdicts})
    return out, unpinned, vocab, mismatched


def compare(a: Review, b: Review) -> tuple[list[str], collections.Counter, list[str], list[str]]:
    """Lessons both reviews gave a verdict, and how the later (b) moved from the earlier (a)."""
    both = [k for k in a["verdicts"] if k in b["verdicts"]]
    moves = collections.Counter((a["verdicts"][k], b["verdicts"][k]) for k in both)
    flips = sorted(k for k in both if a["verdicts"][k] == "holds" and b["verdicts"][k] == "breaks")
    back = sorted(k for k in both if a["verdicts"][k] == "breaks" and b["verdicts"][k] == "holds")
    return both, moves, flips, back


def pairs(reviews: list[Review], key: Callable[[Review], Any]) -> Iterator[tuple[Any, Review, Review]]:
    """Every (earlier, later) pair of reviews that share a key, in time order."""
    groups = collections.defaultdict(list)
    for r in reviews:
        if key(r):
            groups[key(r)].append(r)
    for k, rs in groups.items():
        rs.sort(key=lambda r: r["t"])
        for i, a in enumerate(rs):
            for b in rs[i + 1:]:
                yield k, a, b


def tally(pair_iter: Iterator[tuple[Any, Review, Review]], same_head: bool) -> tuple[dict, list[dict]]:
    """Counts over the pairs that share a lesson, and a row for each such pair."""
    rows, changes, tot = [], set(), collections.Counter()
    for k, a, b in pair_iter:
        if not same_head and a["head"] == b["head"]:
            continue
        both, moves, flips, back = compare(a, b)
        if not both:
            continue
        tot["pairs"] += 1
        tot["lessons_both_checked"] += len(both)
        tot["held_then_broken"] += len(flips)
        tot["broken_then_held"] += len(back)
        tot["verdict_changed"] += sum(n for (x, y), n in moves.items() if x != y)
        changes.add(k)
        rows.append({"group": k, "earlier": f"{a['kind']}:{a['id']}", "later": f"{b['kind']}:{b['id']}",
                     "earlier_head": (a["head"] or "")[:10], "later_head": (b["head"] or "")[:10],
                     "both_checked": len(both), "held_then_broken": flips, "broken_then_held": back})
    tot["changes"] = len(changes)
    return dict(tot), rows


def transcript_branch(path: Path, key: str) -> str | None:
    """The git branch the session's transcript records at the review's tool call."""
    if not (path.exists() and key.startswith("toolu_")):
        return None
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if key in line and '"gitBranch"' in line:
                return json.loads(line).get("gitBranch")
    return None


def session_log(store: str, reviews: list[Review]) -> dict:
    """How far the in-session log joins the others: by branch, with no verdict on its side."""
    proj = Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd()))
    with contextlib.closing(sqlite3.connect(f"file:{store}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT session_id, review, at, checks FROM review_log WHERE repo = 'okl' AND ran").fetchall()
    out: dict[str, Any] = {"rows_ran": len(rows), "rows_with_lessons": 0, "lessons_checked": 0, "branch_found": 0,
                           "later_review_same_branch": 0, "later_broken": 0, "later_held": 0, "detail": []}
    for sid, key, at, checks in rows:
        lessons = sorted({x for c in json.loads(checks) for x in c.get("lessons") or []})
        if not lessons:
            continue
        t = at / 1000 if at > 1e11 else at
        branch = transcript_branch(proj / f"{sid}.jsonl", key)
        later = [r for r in reviews if branch and r["branch"] == branch and r["t"] > t]
        broken = sorted({k for r in later for k, v in r["verdicts"].items() if k in lessons and v == "breaks"})
        held = {k for r in later for k, v in r["verdicts"].items() if k in lessons and v == "holds"} - set(broken)
        out["rows_with_lessons"] += 1
        out["lessons_checked"] += len(lessons)
        out["branch_found"] += bool(branch)
        out["later_review_same_branch"] += bool(later)
        out["later_broken"] += len(broken)
        out["later_held"] += len(held)
        out["detail"].append({"session": sid[:8], "at": iso(t), "branch": branch, "lessons": len(lessons),
                              "later_reviews": len(later), "later_broken": broken, "later_held": len(held)})
    return out


def main() -> None:
    """Read the three sources, join them, and print the counts."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="emeraldleaf/okl")
    ap.add_argument("--since", default="2026-11-01")
    ap.add_argument("--store", default=".okl/okl.db")
    a = ap.parse_args()
    push = push_reviews()
    ci, unpinned, vocab, mismatched = ci_reviews(a.repo, a.since)
    allr = push + ci
    same, same_rows = tally(pairs(allr, lambda r: r["head"]), same_head=True)
    # Every pair on one head, sharing a lesson or not: how much of each review the other also checked.
    by_kind, reach = collections.Counter(), collections.Counter()
    for _, x, y in pairs(allr, lambda r: r["head"]):
        shared = compare(x, y)[0]
        by_kind[f"{x['kind']}->{y['kind']}{'' if shared else ' (no lesson shared)'}"] += 1
        reach["earlier_lessons"] += len(x["verdicts"])
        reach["later_lessons"] += len(y["verdicts"])
        reach["shared"] += len(shared)
    same["all_same_head_pairs"] = sum(by_kind.values())
    same["lessons_checked"] = dict(reach)
    grown, grown_rows = tally(pairs(allr, lambda r: r["branch"]), same_head=False)
    report = {
        "generated": iso(dt.datetime.now(dt.UTC).timestamp()),
        "sources": {"push_runs": len(push), "push_window": [iso(min(r["t"] for r in push)), iso(max(r["t"] for r in push))],
                    "ci_reviews": len(ci), "ci_prs": len({r["pr"] for r in ci}), "ci_unpinned": unpinned,
                    "ci_verdict_vocabulary": dict(vocab), "ci_summary_mismatches": mismatched,
                    "truncated": TRUNCATED},
        "same_diff": {**same, "pairs_by_kind": dict(by_kind), "rows": same_rows},
        "grown_diff_same_branch": {**grown, "rows": [r for r in grown_rows if r["held_then_broken"]]},
        "session_log": session_log(a.store, allr),
    }
    json.dump(report, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
