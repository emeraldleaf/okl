#!/usr/bin/env python3
"""#413's pilot, the part that calls no model: public repositories' review threads, mined, cleaned and paired with
the earlier comments each later one may repeat, and every prompt the paid steps would send built and measured.

#413 tests the review after writing on repositories okl did not write. A reviewer who makes the same point on a
later pull request as on an earlier one gives a lesson (the earlier comment, dated) and a human label (the later
comment says the later change broke it). The paid steps are a model filter that also writes each comment's
one-line lesson, a judge asking whether a later comment and an earlier one request the same change for the same
reason, and then the review's pick and check on each pair; the first two are evals/public_repeats_paid.py, and no
person checks the pairs the judge accepts (REPORT §4by).

This step reads GitHub through gh (GraphQL and REST, read-only) and calls no model. It answers only what the paid
steps cost and whether they are worth running: how many later comments were addressed and have an earlier
candidate, and how large each kind of prompt is, built with lesson_finding's own words and whole_input's room. It
reports no reach and no count of verified pairs, which need the judge and a person.

    python3 evals/public_repeats.py mine [OWNER/NAME ...]   # each repository's merged PRs and review threads
    python3 evals/public_repeats.py dry-run                 # clean, pair, build and size every prompt; a receipt

What it mines stays in evals/bench/private/public-repeats/ (never committed: reviewers' words and logins). The
receipt holds counts and sizes only.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import statistics
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "evals"))
sys.path.insert(0, str(REPO / "src"))
import review_graded as g  # noqa: E402
import run_guard  # noqa: E402
import whole_input as wi  # noqa: E402

PRIVATE = REPO / "evals" / "bench" / "private" / "public-repeats"
# Chosen on 2026-12-19: each has human inline review, and
# they differ in shape (Rust and strictly code; Go; Python with docs). Any other can be mined by name.
REPOS = ("tokio-rs/tokio", "prometheus/prometheus", "django/django")
# §4ca's repositories, as evals/public_repeats_screen.py picked them, in its order (receipt
# public-repeats-screen-20261221-0807.json): seven of the ten it sought, run at the user's choice (REPORT §4ca's third
# amendment). The paid steps run on no repository outside REPOS and these.
MORE: tuple[str, ...] = ("scala/scala3", "valkey-io/valkey", "swiftlang/swift-package-manager", "ktorio/ktor",
                         "apache/kafka", "dotnet/aspnetcore", "eslint/eslint")
# Twelve months back from the pricing pass; a later comment is one on a PR created in the last six. Fixed dates, so
# a second mine reads the same pull requests.
SINCE, SPLIT, UNTIL = date(2025, 12, 19), date(2026, 6, 19), date(2026, 12, 19)
JUDGE_READS = (1, 2, 3)        # how many earlier candidates the judge is shown: the paid pilot chooses, so all are sized
PAGE, TRIES = 50, 3
PAUSE = 5                      # seconds before a failed gh call is tried again, times the try it was
# Seconds a gh call may take before it is stopped and tried again. A dry run's call hung for eight minutes with no
# answer (2026-12-20) and held the run until it was killed; its retry answered at once. The calls only read, so a
# retry is safe; a call stopped TRIES times is raised, never skipped.
GH_DEADLINE = 120
NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")    # OWNER/NAME, as GitHub allows them

# Accounts that are not a person reviewing, matched whole: GitHub's bots (type Bot, or a login ending [bot]) and AI
# review services' own logins. Never a prefix: one names people too (`^claude` dropped a person, django's claudep).
AI = re.compile(r".*\[bot\]|copilot|copilot-pull-request-reviewer|copilot-swe-agent|coderabbitai|gemini-code-assist"
                r"|sourcery-ai|codecov|github-actions|greptile-apps|ellipsis-dev|qodo-merge-pro|chatgpt-codex-connector"
                r"|graphite-app|devin-ai-integration|deepsource-io|sonarqubecloud|github-advanced-security", re.I)
TRIVIAL = re.compile(r"^\s*(?:lgtm|thanks?(?: you)?|nice|\+1|done|same(?: here)?|ditto|good catch)[.! ]*$", re.I)
SUGGESTION = re.compile(r"```suggestion.*?```", re.S)
URL = re.compile(r"https?://[^\s)>\]\"'`]+")
WORD = re.compile(r"[a-z_][a-z0-9_]{2,}")
STOP = frozenset(WORD.findall("""the a an to of and or in on for is it this that be with as by at are we you i not if can should would
could but so do does from have has was will use used using here there just maybe also its im lets than then what which
why how think need needs like one more some any all into only other them they these those our your my me were been
being had did get got make made"""))  # a word under three letters is never one of WORD's
# Fewer content words than this and a comment asks for nothing a lesson could hold; what it drops is counted.
MIN_WORDS = 3

THREAD = """isOutdated path line comments(first:1){nodes{author{login __typename} body createdAt url diffHunk
 originalCommit{oid}}}"""
SEARCH = """query($q:String!,$after:String){search(query:$q,type:ISSUE,first:PAGE,after:$after){
 issueCount pageInfo{hasNextPage endCursor}
 nodes{... on PullRequest{number createdAt mergedAt baseRefOid author{login __typename}
  reviewThreads(first:100){pageInfo{hasNextPage endCursor} nodes{THREAD}}}}}}""".replace("PAGE", str(PAGE)).replace(
    "THREAD", THREAD)
MORE_THREADS = """query($owner:String!,$name:String!,$n:Int!,$after:String){repository(owner:$owner,name:$name){
 pullRequest(number:$n){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{THREAD}}}}}""".replace(
    "THREAD", THREAD)

# The words of the two paid steps this sizes and evals/public_repeats_paid.py sends, fixed by REPORT §4by.
FILTER = """Below is one comment a reviewer left on a pull request, with the lines it was left on. Is it a request
to change the code for a reason that could hold for other changes too (not a question that asks for no change,
praise, a typo in this change alone, or a note to the author)? If it is, write that reason as one line a later
reviewer could check a change against. Reply as JSON: {{"lesson": true or false, "line": "the one line, or empty"}}.

FILE: {path}
LINES:
{hunk}

COMMENT:
{body}
"""
JUDGE = """A reviewer left the LATER comment below. Each EARLIER comment was left on an earlier pull request in the
same repository. Does the later comment request the same change for the same reason as one of the earlier ones?
Not the same topic: the same requested change, for the same reason. If you cannot tell, say unsure. Reply as JSON:
{{"same": "<the earlier comment's number>", "none" or "unsure", "why": "one sentence"}}.

LATER, on {path}:
{hunk}
{body}

{earlier}"""


class GhError(RuntimeError):
    """gh could not read what it was asked for; `missing` when GitHub answered that it does not exist."""

    def __init__(self, said: str) -> None:
        super().__init__(said)
        self.missing = "HTTP 404" in said or "Not Found" in said


def gh(args: list[str]) -> str:
    """gh's stdout for read-only `args`. A failure, or a call with no answer in GH_DEADLINE seconds (stopped, never
    left running), is tried again after a pause, unless GitHub said the thing does not exist; the last failure is
    raised."""
    for attempt in range(TRIES):
        try:
            p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=GH_DEADLINE)
        except FileNotFoundError as e:
            raise GhError("gh is not installed, or not on PATH") from e
        except subprocess.TimeoutExpired:
            failed = GhError(f"gh {' '.join(args[:2])}: no answer in {GH_DEADLINE} s")
        else:
            if p.returncode == 0:
                return p.stdout
            failed = GhError(f"gh {' '.join(args[:2])}: {p.stderr.strip()}")
            if failed.missing:
                raise failed
        if attempt + 1 < TRIES:
            time.sleep(PAUSE * (attempt + 1))
    raise failed


def graphql(query: str, **variables: Any) -> dict[str, Any]:
    """A GraphQL query's data; a variable that is None is left out."""
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is not None:
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    said = gh(args)
    try:
        got = json.loads(said)
    except json.JSONDecodeError as e:
        raise GhError(f"gh api graphql answered with no JSON: {said[:120]!r}") from e
    if got.get("errors"):
        raise GhError(f"GraphQL: {got['errors']}")
    return got["data"]


def unknown(repo: str) -> str | None:
    """Why GitHub cannot be mined for `repo`, or None. A search for a repository GitHub does not have finds nothing and
    says nothing, so a mistyped name would mine as a repository with no pull requests: it is asked for first, and one
    that moved is named by where it went (lesson n_713b8c104f12)."""
    if not NAME.fullmatch(repo):
        return f"{repo!r} is not OWNER/NAME"
    try:
        named = gh(["api", f"repos/{repo}", "--jq", ".full_name"]).strip()
    except GhError as e:
        if e.missing:
            return f"GitHub has no repository {repo}"
        raise
    return None if named.lower() == repo.lower() else f"{repo} is now {named}: mine it by that name"


def months(since: date, until: date) -> list[tuple[date, date]]:
    """Calendar-month windows from `since` to `until`, each its first and last day, the first and last cut to fit:
    a search returns at most 1,000 pull requests, and a month of these repositories holds fewer."""
    out, start = [], since
    while start < until:
        nxt = date(start.year + start.month // 12, start.month % 12 + 1, 1)
        out.append((start, min(nxt, until) - timedelta(days=1)))
        start = nxt
    return out


def mine(repo: str) -> dict[str, Any]:
    """Every merged PR created in [SINCE, UNTIL) and the first comment of each of its review threads. A window the
    search holds more PRs for than it returns is recorded as read short, never cut silently."""
    owner, name = repo.split("/")
    prs, windows = [], []
    for a, b in months(SINCE, UNTIL):
        q, after, read, total = f"repo:{repo} is:pr is:merged created:{a}..{b}", None, 0, 0
        while True:
            found = graphql(SEARCH, q=q, after=after)["search"]
            total = found["issueCount"]
            for pr in (n for n in found["nodes"] if n):
                threads = pr["reviewThreads"]
                nodes, page = list(threads["nodes"]), threads["pageInfo"]
                while page["hasNextPage"]:
                    more = graphql(MORE_THREADS, owner=owner, name=name, n=pr["number"], after=page["endCursor"])
                    got = more["repository"]["pullRequest"]["reviewThreads"]
                    nodes += got["nodes"]
                    page = got["pageInfo"]
                prs.append({**{k: v for k, v in pr.items() if k != "reviewThreads"}, "threads": nodes})
                read += 1
            if not found["pageInfo"]["hasNextPage"]:
                break
            after = found["pageInfo"]["endCursor"]
        windows.append({"created": f"{a}..{b}", "found": total, "read": read})
    return {"repo": repo, "since": str(SINCE), "until": str(UNTIL), "windows": windows, "prs": prs}


def words(text: str) -> list[str]:
    """A comment's content words: lowercase, three letters or more, no stop words, suggested code left out."""
    return [w for w in WORD.findall(SUGGESTION.sub(" ", text).lower()) if w not in STOP]


def clean(mined: dict[str, Any]) -> tuple[list[dict[str, Any]], collections.Counter[str]]:
    """The first comment of every review thread a person left on another person's PR and that asks for something;
    and how many each rule dropped. A thread's first comment only: replies are the conversation, not the point."""
    kept, dropped = [], collections.Counter[str]()
    for pr in mined["prs"]:
        author = pr.get("author") or {}
        if author.get("__typename") == "Bot" or AI.fullmatch(author.get("login") or ""):
            dropped["a bot's or an AI's pull request"] += len(pr["threads"])
            continue
        for t in pr["threads"]:
            first = (t["comments"]["nodes"] or [None])[0]
            if first is None:
                dropped["a thread with no comment"] += 1
                continue
            who = first.get("author") or {}
            login, body = who.get("login") or "", first.get("body") or ""
            if who.get("__typename") == "Bot" or AI.fullmatch(login):
                dropped["a bot or an AI reviewer"] += 1
            elif login and login == author.get("login"):
                dropped["the PR's own author"] += 1
            elif TRIVIAL.match(body) or len(set(words(body))) < MIN_WORDS:
                dropped["asks for nothing (trivial or too few words)"] += 1
            else:
                kept.append({"repo": mined["repo"], "pr": pr["number"], "pr_created": pr["createdAt"],
                             "base": pr.get("baseRefOid"), "at": first["createdAt"], "login": login, "body": body,
                             "path": t.get("path") or "", "hunk": first.get("diffHunk") or "", "url": first["url"],
                             "addressed": bool(t.get("isOutdated")),
                             "commit": (first.get("originalCommit") or {}).get("oid")})
    return kept, dropped


def urls(body: str) -> set[str]:
    """The links in a comment, without trailing punctuation."""
    return {u.rstrip(".,;:") for u in URL.findall(body)}


def candidates(comments: list[dict[str, Any]], *, split: date = SPLIT, until: date = UNTIL,
               k: int = max(JUDGE_READS)) -> list[dict[str, Any]]:
    """Each later comment that was addressed (the lines it was left on changed afterwards), with the earlier comments
    it may repeat: first those that share a link with it, then the most alike by words (tf-idf cosine), `k` at most.
    Earlier means left strictly before the later PR was created, on another PR.

    Word weights are counted over every comment of the repository, later ones too: they weigh words and add no
    earlier comment, and no arm of the test reads them."""
    docs = [collections.Counter(words(c["body"])) for c in comments]
    df = collections.Counter(w for d in docs for w in d)
    n = len(docs)
    vec = []
    for d in docs:
        v = {w: (1 + math.log(c)) * math.log(n / df[w]) for w, c in d.items() if df[w] > 1}
        norm = math.sqrt(sum(x * x for x in v.values()))
        vec.append({w: x / norm for w, x in v.items()} if norm else {})
    postings: dict[str, list[int]] = collections.defaultdict(list)
    for i, v in enumerate(vec):
        for w in v:
            postings[w].append(i)
    out = []
    for i, c in enumerate(comments):
        if not (str(split) <= c["pr_created"][:10] < str(until) and c["addressed"]):
            continue
        before = lambda j, c=c: comments[j]["at"] < c["pr_created"] and comments[j]["pr"] != c["pr"]  # noqa: E731
        links = urls(c["body"])
        shared = [j for j, e in enumerate(comments) if links and before(j) and links & urls(e["body"])]
        score: dict[int, float] = collections.defaultdict(float)
        for w, x in vec[i].items():
            for j in postings[w]:
                if before(j):
                    score[j] += x * vec[j][w]
        alike = [(j, s) for j, s in sorted(score.items(), key=lambda js: (-js[1], js[0]))
                 if s > 0 and j not in shared]                  # a word in every comment weighs 0
        picked: list[dict[str, Any]] = [{"at": j, "by": "link", "score": None} for j in sorted(shared, key=lambda j: comments[j]["at"])]
        picked += [{"at": j, "by": "words", "score": round(s, 3)} for j, s in alike]
        # The best match by words over every earlier comment, those listed for a link too: a comment that shares a
        # link and every word is still a strong word match.
        out.append({"later": i, "earlier": picked[:k], "pool": sum(1 for j in range(n) if before(j)),
                    "best": round(max(score.values(), default=0.0), 3), "by_link": len(shared)})
    return out


def filter_prompt(c: dict[str, Any]) -> str:
    """The filter's prompt for one comment, whole."""
    return FILTER.format(path=c["path"], hunk=c["hunk"], body=c["body"])


def judge_prompt(later: dict[str, Any], earlier: list[dict[str, Any]]) -> str:
    """The judge's prompt for a later comment and the earlier ones it is shown, whole."""
    shown = "\n\n".join(f"EARLIER {n}, on {e['path']} (pull request #{e['pr']}):\n{e['hunk']}\n{e['body']}"
                        for n, e in enumerate(earlier, 1))
    return JUDGE.format(path=later["path"], hunk=later["hunk"], body=later["body"], earlier=shown)


def change(repo: str, base: str, commit: str) -> str | None:
    """The change as the reviewer saw it: the diff from where the PR's base and the reviewed commit meet to the
    reviewed commit. None when GitHub no longer has the commit (pushed over)."""
    try:
        return gh(["api", f"repos/{repo}/compare/{base}...{commit}", "-H", "Accept: application/vnd.github.diff"])
    except GhError as e:
        if e.missing:
            return None
        raise


def sizes_at(repo: str, commit: str, paths: list[str]) -> dict[str, int | None]:
    """Each path's size in bytes at `commit`, in one query; None for a path with no file there."""
    owner, name = repo.split("/")
    fields = " ".join(f'f{i}: object(expression: {json.dumps(f"{commit}:{p}")}) {{ ... on Blob {{ byteSize }} }}'
                      for i, p in enumerate(paths))
    got = graphql(f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{fields}}}}}",
                  owner=owner, name=name)["repository"]
    return {p: (got.get(f"f{i}") or {}).get("byteSize") for i, p in enumerate(paths)}


def last_base_change(repo: str, numbers: list[int]) -> dict[int, str | None]:
    """When each PR's base branch was last changed, None for one never changed; PAGE PRs a query. Read from the event
    itself: timelineItems' totalCount counts every event of the PR whatever itemTypes asks for."""
    owner, name = repo.split("/")
    out: dict[int, str | None] = {}
    for i in range(0, len(numbers), PAGE):
        part = numbers[i:i + PAGE]
        fields = " ".join(f"p{n}: pullRequest(number: {n}) {{ timelineItems(last: 1, itemTypes: [BASE_REF_CHANGED_EVENT])"
                          " { nodes { ... on BaseRefChangedEvent { createdAt } } } }" for n in part)
        got = graphql(f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{fields}}}}}",
                      owner=owner, name=name)["repository"]
        out |= {n: next((e["createdAt"] for e in got[f"p{n}"]["timelineItems"]["nodes"]), None) for n in part}
    return out


def files_after(repo: str, commit: str, paths: list[str]) -> list[tuple[str, str]]:
    """Each changed file after the change, by path, as text of its length for the check's prompt to carry: its size
    in bytes stands in, which is its length for ASCII text. A path with no file at the commit (deleted) is left
    out, as lesson_finding leaves it out."""
    known = sizes_at(repo, commit, paths) if paths else {}
    return [(path, "x" * size) for path, size in known.items() if size is not None]


def left_out(diff: str, left: list[str]) -> set[str]:
    """The files a cut of `diff` left out, by their paths before and after the change: whole_input names them by the
    path before, and a review comment names its file by the path after."""
    names = set(left)
    return names | {wi.path_of(part, after=True) for path, part in wi.files_of(diff) if path in names}


def line_length() -> tuple[int | None, str]:
    """A lesson's line in the pick's list, in characters: the median of the lines §4bj's built reviews list, okl's own
    format, which the paid filter's one-line lessons stand in for. Read through review_graded's check that they are
    the reviews its manifest records (#542); None when they are not, or are not on this machine."""
    if g.built_as_recorded():
        return None, "not measured: §4bj's built reviews are not the ones its manifest records, or not here"
    lines = [len(x) for t in g.tasks() for x in (g.built(t["id"]) / "REVIEW.md").read_text().splitlines()
             if x.startswith("- ")]
    return (round(statistics.median(lines)), f"median of {len(lines)} lesson lines in §4bj's built reviews") \
        if lines else (None, "not measured: §4bj's built reviews list no lesson")


def spread(xs: list[int]) -> dict[str, int]:
    """How many, their total, median, 90th percentile and largest."""
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    return {"n": len(s), "total": sum(s), "median": round(statistics.median(s)), "p90": s[int(0.9 * (len(s) - 1))],
            "max": s[-1]}


def pick_and_check(repo: str, comments: list[dict[str, Any]], pairs: list[dict[str, Any]],
                   per_line: int | None) -> dict[str, Any]:
    """The pick's and the right lesson's check's prompt sizes for each reviewed commit a later comment with a
    candidate was left on, built with lesson_finding's words and whole_input's room. The change is fetched whole;
    the files after it are counted by size, their text not fetched. The pick's change shares the room with its
    lesson list, and the check's change with the lesson and the files after it.

    The PR's base is the one it had when merged, so a commit whose PR's base branch was changed after its first
    comment was reviewed against another base: it is counted and left out, as the paid pilot must leave it out.

    A prompt whose parts outgrow the room leaves files out, and each cut is counted, with the cuts that left out a
    file a comment on that commit was left on (any of them: many of these commits have comments on more than one
    file). The check cannot find a lesson broken in a file it was not shown. `check_any` counts the commits whose
    check left out any file, which reads no label, so the paid pilot can report them apart from the rest; the
    commented count reads the label and is for this receipt alone (lesson check-room-set-by-context)."""
    import lesson_finding as lf  # its import reads the graded set's modules; only this step needs it

    from okl import core
    first: dict[tuple[int, str], dict[str, Any]] = {}
    reviewed: dict[tuple[int, str], str] = {}
    commented: dict[tuple[int, str], set[str]] = collections.defaultdict(set)   # every file a comment was left on
    for p in pairs:
        c = comments[p["later"]]
        if p["earlier"] and c["commit"] and c["base"]:
            key = (c["pr"], c["commit"])
            first.setdefault(key, p)
            reviewed[key] = min(reviewed.get(key, c["at"]), c["at"])
            commented[key].add(c["path"])
    moved = last_base_change(repo, sorted({key[0] for key in first})) if first else {}
    picks, checks, lessons, gone, retargeted = [], [], [], 0, 0
    cut = dict.fromkeys(("pick", "check", "files_after", "check_any"), 0)
    commented_cut = dict.fromkeys(("pick", "check", "files_after", "check_any"), 0)
    pick_rest = lf.PICK.format(step1=core.REVIEW_STEPS[0], n=10, diff="", lessons="")
    for key, p in first.items():
        c = comments[p["later"]]
        if (moved.get(c["pr"]) or "") > reviewed[key]:
            retargeted += 1
            continue
        diff = change(repo, c["base"], c["commit"])
        if diff is None:
            gone += 1
            continue
        lessons.append(p["pool"])
        listed = (per_line or 0) * p["pool"]                    # the lesson list, at a line's length a lesson
        pick_diff, pick_left = wi.change(diff, max(wi.room(pick_rest) - listed, 0))
        picks.append(len(lf.PICK.format(step1=core.REVIEW_STEPS[0], n=10, diff=pick_diff, lessons="")) + listed)
        earlier = comments[p["earlier"][0]["at"]]
        lesson = f"{earlier['hunk']}\n{earlier['body']}"
        check_rest = lf.CHECK.format(paths=lf.PATHS, lesson=lesson, diff="", files="(none)")
        check_diff, files, check_left, files_left = wi.check(diff, files_after(repo, c["commit"], wi.kept(diff)),
                                                             wi.room(check_rest))
        checks.append(len(lf.CHECK.format(paths=lf.PATHS, lesson=lesson, diff=check_diff, files=files or "(none)")))
        for step, left in (("pick", left_out(diff, pick_left)), ("check", left_out(diff, check_left)),
                           ("files_after", set(files_left)), ("check_any", left_out(diff, check_left) | set(files_left))):
            cut[step] += bool(left)
            commented_cut[step] += bool(commented[key] & left)
    return {"pick": spread(picks), "check": spread(checks), "lessons_listed": spread(lessons),
            "commits_gone": gone, "base_changed_after_review": retargeted, "cut": cut,
            "commented_file_cut": commented_cut, "pick_includes_lesson_lines": per_line is not None}


def dry_run(repos: list[str], *, fetch: bool = True) -> dict[str, Any]:
    """Clean and pair each mined repository, and size every prompt the paid steps would send: the filter's for every
    kept comment, the judge's for every later addressed comment with a candidate at each number of candidates it may
    be shown, and, with `fetch`, the pick's and the check's from each reviewed change."""
    per_line, per_line_from = line_length()
    out: dict[str, Any] = {"since": str(SINCE), "split": str(SPLIT), "until": str(UNTIL), "read_through": wi.VERSION,
                           "room_chars": wi.ROOM, "room_from": {"context_tokens": wi.CONTEXT_TOKENS,
                                                                "answer_tokens": wi.ANSWER_TOKENS,
                                                                "overhead_tokens": wi.OVERHEAD_TOKENS,
                                                                "chars_per_token": wi.CHARS_PER_TOKEN},
                           "lesson_line": per_line,
                           "lesson_line_from": per_line_from, "repos": {}}
    for repo in repos:
        mined = json.loads(mined_file(repo).read_text())
        comments, dropped = clean(mined)
        pairs = candidates(comments)
        later = [p for p in pairs if p["earlier"]]
        r: dict[str, Any] = {
            "windows_read_short": [w for w in mined["windows"] if w["read"] < w["found"]],
            "prs": len(mined["prs"]), "threads": sum(len(p["threads"]) for p in mined["prs"]),
            "dropped": dict(dropped), "kept": len(comments),
            "later_prs_comments": sum(1 for c in comments if str(SPLIT) <= c["pr_created"][:10] < str(UNTIL)),
            "later_addressed": len(pairs), "with_a_candidate": len(later),
            "by_link": sum(1 for p in pairs if p["by_link"]),
            "best_words_at_least": {t: sum(1 for p in pairs if p["best"] >= t) for t in (0.3, 0.4, 0.5, 0.6)},
            "filter": spread([len(filter_prompt(c)) for c in comments]),
            "judge": {k: spread([len(judge_prompt(comments[p["later"]], [comments[e["at"]] for e in p["earlier"][:k]]))
                                 for p in later]) for k in JUDGE_READS},
        }
        if fetch:
            r |= pick_and_check(repo, comments, pairs, per_line)
        (PRIVATE / f"{repo.replace('/', '__')}.pairs.json").write_text(json.dumps(
            [{"later": comments[p["later"]]["url"], "earlier": [{**e, "url": comments[e["at"]]["url"]}
                                                                for e in p["earlier"]]} for p in later], indent=1))
        out["repos"][repo] = r
    return out


def mined_file(repo: str) -> Path:
    """Where `mine` keeps a repository's threads."""
    return PRIVATE / f"{repo.replace('/', '__')}.json"


def write_whole(path: Path, text: str) -> None:
    """Write `text` to `path` whole or not at all: beside it first, then moved into place, so an interrupted write
    leaves the file that was there, or none, and never half of one for the dry run to read (review of #624)."""
    part = path.with_name(path.name + ".part")
    try:
        part.write_text(text)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def not_mined(repo: str) -> str | None:
    """Why a dry run has nothing whole to read for `repo`, or None."""
    if not NAME.fullmatch(repo):
        return "not OWNER/NAME"
    if not mined_file(repo).is_file():
        return "not mined"
    try:
        json.loads(mined_file(repo).read_text())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return "its mined file is not whole JSON"
    return None


def refuse(why: str) -> int:
    """Exit 2 with the reason on stderr and nothing on stdout: the step did not run (lesson n_e7988ff536fb)."""
    print(f"public_repeats: {why}", file=sys.stderr)
    return 2


def mine_step(repos: list[str]) -> int:
    """Mine each repository into PRIVATE, every name checked with GitHub before the first is mined."""
    try:
        why = next((w for w in map(unknown, repos) if w), None)
    except GhError as e:
        return refuse(str(e))
    if why:
        return refuse(f"{why}; nothing mined")
    PRIVATE.mkdir(parents=True, exist_ok=True)
    for repo in repos:
        try:
            got = mine(repo)
        except GhError as e:
            return refuse(f"{repo}: {e}")
        write_whole(mined_file(repo), json.dumps(got))
        short = [w for w in got["windows"] if w["read"] < w["found"]]
        print(f"{repo}: {len(got['prs'])} merged PRs, {sum(len(p['threads']) for p in got['prs'])} review threads"
              + (f"; read short in {short}" if short else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    """mine, or dry-run: 0 when done, 2 when refused or GitHub could not be read."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("mine", "dry-run"))
    ap.add_argument("repos", nargs="*", default=list(REPOS))
    ap.add_argument("--no-fetch", action="store_true", help="dry-run: skip the pick's and check's sizes (no GitHub)")
    a = ap.parse_args(argv)
    if a.step == "mine":
        return mine_step(a.repos)
    unmined = [f"{r} ({why})" for r in a.repos if (why := not_mined(r))]
    if unmined:
        return refuse(f"cannot size {', '.join(unmined)}; run `mine` on each first. No receipt written")
    guard = run_guard.start()
    try:
        sized = dry_run(a.repos, fetch=not a.no_fetch)
    except GhError as e:
        return refuse(f"{e}; no receipt written")
    receipt = guard.stamp({"issue": 413, "step": "dry-run, no model called", "made": datetime.now(UTC).isoformat(),
                           **sized})
    path = REPO / "evals" / "results" / f"public-repeats-dryrun-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(json.dumps({r: {k: v[k] for k in ("kept", "later_addressed", "with_a_candidate", "by_link")}
                      for r, v in receipt["repos"].items()}, indent=1))
    print(f"receipt: {path.relative_to(REPO)}")
    return 0 if receipt.get("usable") is not False else 2


if __name__ == "__main__":
    raise SystemExit(main())
