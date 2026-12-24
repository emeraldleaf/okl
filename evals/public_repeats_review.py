#!/usr/bin/env python3
"""#413's second stage, its first part: the review's pick and the search, on each reviewed change a candidate pair
was left on. Pre-registered in REPORT §4cb.

A pair of §4ca's set (over ten repositories, three shown) is a lesson, the earlier comment that first made a point,
and a later comment the Opus judge said makes it again, left on a reviewed commit of a later pull request. No person
checked a pair, so every figure read from them is a candidate. For each such commit, the lessons it is shown are every
comment of its repository the filter passed, left before its pull request was created, on another pull request, each
as the filter's one line. Two arms read them:

- **The pick** (Sonnet 5.5, effort medium, no tools): the review after writing's own steps with today's default pick
  (core.pick_step("relevant")), in §4bt's prompt (uncapped_pick.PICK), shown the change, code first, and every
  lesson's line.
- **The search** (no model): the pull request's title and description as they were when it was opened (an edit made
  during review can echo the reviewer), its HTML comments left out, through okl's search, full text fused with the
  local embedding (linear, §4at's T), and full text alone, ranking every lesson on a store of the same lessons. It is
  §4at's ranked search, not today's default briefing, which shows lessons in tiers with the warm model and has no K.

A pair is reached by an arm when the arm's set holds a comment of the pair's point that is on the change's list: the
lesson, or another comment the judge tied to it. The search's set is its first K: 5, 10, and the size of the pick's set
on that change. The check of the right lesson is registered in §4cb too, and runs only on the user's word, in a later
change to this harness.

A descriptive extra, by §4cb's amendment of 2026-12-22: **today's briefing** (no paid model), `okl check` on the same
words with the warm model, on the change's store with every lesson embedded by the warm model running here, from a
directory with no okl config. What it showed in full and what it named at all are reported beside the pick's reach on
the same rows; no reading is made from them.

    python3 evals/public_repeats_review.py fetch          # each later PR's words, each reviewed change (gh, read-only)
    python3 evals/public_repeats_review.py dry-run        # every pick prompt built and sized, a receipt; no model
    python3 evals/public_repeats_review.py price          # three pick calls (seed 413), one past 200,000 tokens
    python3 evals/public_repeats_review.py pick [--limit N] [--past-price-stop]   # refused without a price check
    python3 evals/public_repeats_review.py search         # no model
    python3 evals/public_repeats_review.py briefing       # today's briefing; the warm model runs here, no paid model
    python3 evals/public_repeats_review.py score [--receipt]

It reads no repository argument: §4cb runs on §4ca's ten and no other set. What it fetches and every row stay in
evals/bench/private/public-repeats/ (reviewers' and authors' words); a receipt holds counts only.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import functools
import hashlib
import itertools
import json
import os
import random
import re
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "evals"), str(REPO / "src")]
import paid_calls as paid  # noqa: E402
import public_repeats as pr  # noqa: E402
import public_repeats_paid as pp  # noqa: E402
import run_guard  # noqa: E402
import sandbox as sb  # noqa: E402
import uncapped_pick as up  # noqa: E402
import whole_input as wi  # noqa: E402

from okl import core  # noqa: E402

Row = dict[str, Any]
Key = tuple[str, int, str]          # a reviewed change: repository, pull request, commit
SECTION = "4cb"
REPOS = (*pr.REPOS, *pr.MORE)       # §4ca's ten
# §4ca's receipt over the ten, read from the commit: the pairs this stage reads are derived again from the filter's and
# the judge's rows, and must be its counts. Not read from the pairs file a score writes: a score over the seven alone
# once wrote over it (#559).
STAGE_A = REPO / "evals" / "results" / "public-repeats-stage-a-20261221-2146.json"
# The review's model, named exactly: an alias can name a newer model between two sittings, and a run that spans a
# usage-limit stop would then be answered by two (§4ca's independent read). Not the filter's or the judge's model:
# a judge must not grade its own (qz_judge_self).
MODEL = "claude-sonnet-5-5"
EFFORT, WORKERS, TIMEOUT, STOP_AFTER_EMPTY, TRIES = "medium", 3, 900, 3, 2
# The pick §4cb registered, and today's default (core.REVIEW_PICK_DEFAULT): no set number. Written out, not read from
# core, so a change of default cannot change what the registered run measures, and a test fails when the two part:
# whoever changes the default then reruns §4cb or stops calling this today's (the lesson review on #636).
PICK = "relevant"
KS = (5, 10)                        # #413's reach at 5 and 10; the search is also read at the pick's own size
SEED = 413
BOOT = 2000                         # resamples of lessons for each interval (#413: clustered on lessons)
# The reading's low end must clear zero by this much, about four pairs of 373, not one step of the data (lesson
# reading-rule-not-on-the-smallest-step); SEEDS reruns of the interval say how often the reading holds.
MARGIN_PAIRS, SEEDS = 4, 20
MOST_UNANSWERED = pp.MOST_UNANSWERED
# Sonnet 5.5's training cutoff is not published (Anthropic's models page and Transparency Hub, read 2026-12-22); it
# was released in September 2026, so a pull request created from this day on cannot be in its training data.
UNSEEN_FROM = date(2026, 10, 1)
# The price check's draw holds one prompt past this many tokens: the largest Sonnet 5.5 call measured had 189,427
# (evals/results/check-context-20261220.json), and a longer prompt may be priced otherwise.
PRICE_CALLS, LONG_TOKENS = 3, 200_000
# The dry run's estimate, model-free: input at twice Sonnet 5.5's $2/M, since a one-shot claude -p call writes its
# whole prompt to the one-hour cache (lesson claude-p-one-shot-pays-cache-write), and output at $10/M. Characters a
# token: 2.11 to 2.7 measured on code (check-context-20261220.json) and 2.41 on review comments with their lines
# (§4ca's filter rows); a lesson line is prose, so 3.5 at the low end. Output tokens a call are a guess the price
# check replaces.
IN_USD, OUT_USD, OVERHEAD_TOKENS = 4e-6, 10e-6, wi.OVERHEAD_TOKENS
RATES = {"low": {"list": 3.5, "code": 2.7, "out": 2000}, "high": {"list": 2.4, "code": 2.1, "out": 8000}}
OVER_BY = 1.25                      # a price check past this times the dry run's high estimate stops for the user
ARGV = pp.ARGV
OUT = pr.PRIVATE / "review-pick.jsonl"
PRICE_OUT = pr.PRIVATE / "review-price.jsonl"
SEARCH_OUT = pr.PRIVATE / "review-search.json"
BRIEFING_OUT = pr.PRIVATE / "review-briefing.json"
# What `okl check` reads from the environment that would brief a change otherwise than okl briefs a prompt today.
BRIEFING_SETTINGS = ("OKL_HYBRID", "OKL_RERANK", "OKL_DECISION", "OKL_STANDING", "OKL_SERVICE_URL")
WORDS = pr.PRIVATE / "review-words.json"
CHANGES = pr.PRIVATE / "review-changes"
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)


class RefusedError(Exception):
    """A step that cannot run as registered: said, and nothing is called."""


def refuse(why: str) -> int:
    """Exit 2 with the reason on stderr: nothing was called."""
    print(f"public_repeats_review: {why}", file=sys.stderr)
    return 2


def lesson_id(url: str) -> str:
    """A lesson's id, in okl's form, made from its comment's link: the same on every run."""
    return "n_" + hashlib.sha256(url.encode()).hexdigest()[:12]


def sha(text: str) -> str:
    """A prompt's hash, as a row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@functools.cache
def stage_a() -> tuple[dict[str, dict[str, str]], tuple[Row, ...], tuple[Row, ...]]:
    """§4ca's set, from its rows: each repository's lessons (the filter's line, by the link of each comment it passed),
    every accepted pair with the lesson it roots in, and the pairs under #413's cap. RefusedError while a call has a try
    left, or when the counts are not §4ca's receipt's, or when two lessons would share an id."""
    fplan, _ = pp.filter_plan(list(REPOS))
    fgot, _, f_wait = pp.settled(pp.FILTER_OUT, fplan)
    if f_wait:
        raise RefusedError(f"{len(f_wait)} of §4ca's filter calls have a try left")
    lines: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for r in fgot.values():
        if r["lesson"]:
            lines[r["repo"]][r["url"]] = r["line"]
    urls = [u for v in lines.values() for u in v]
    if len({lesson_id(u) for u in urls}) != len(urls):
        raise RefusedError("two lessons share an id: lengthen lesson_id's digest")
    jplan, _, _ = pp.judge_plan(list(REPOS), set(urls), pp.SHOWN)
    jgot, _, j_wait = pp.settled(pp.judge_out(pp.SHOWN), jplan)
    if j_wait:
        raise RefusedError(f"{len(j_wait)} of §4ca's judge calls have a try left")
    accepted = pp.accepted_pairs(jplan, jgot)
    capped = pp.capped(accepted)
    want = json.loads(run_guard.committed(STAGE_A, REPO))["total"]
    have = {"pairs": len(capped), "lessons": len({a["lesson"] for a in capped})}
    if have != {k: want[k] for k in have}:
        raise RefusedError(f"§4ca's rows give {have}, its receipt {STAGE_A.name} {want['pairs']} pairs and "
                      f"{want['lessons']} lessons")
    return dict(lines), tuple(pp.rooted(accepted)), tuple(capped)


def points(accepted: Iterable[Row]) -> dict[str, set[str]]:
    """Each lesson's point: its own link and every comment the judge tied to it, on either side of a pair."""
    out: dict[str, set[str]] = collections.defaultdict(set)
    for a in accepted:
        out[a["lesson"]] |= {a["lesson"], a["earlier"], a["later"]}
    return out


def units(kept: dict[str, list[Row]], lines: dict[str, dict[str, str]], capped: Iterable[Row]) -> list[Row]:
    """Each reviewed change a capped pair's later comment was left on: its repository, pull request, commit and base,
    when the pull request was created and when the first comment on that commit was left, its pairs, and the links of
    the lessons it is shown, in an order drawn for it from its commit."""
    at = {repo: {c["url"]: c for c in cs} for repo, cs in kept.items()}
    out: dict[Key, Row] = {}
    for a in capped:
        c = at[a["repo"]][a["later"]]
        key = (a["repo"], c["pr"], c["commit"] or "")
        if key not in out:
            listed = sorted((e["url"] for e in kept[a["repo"]] if e["url"] in lines[a["repo"]]
                             and e["at"] < c["pr_created"] and e["pr"] != c["pr"]), key=lesson_id)
            random.Random(f"{SEED}-{a['repo']}-{c['commit']}").shuffle(listed)  # noqa: S311 - seeded on purpose
            first = min(e["at"] for e in kept[a["repo"]] if e["pr"] == c["pr"] and e["commit"] == c["commit"])
            out[key] = {"repo": a["repo"], "pr": c["pr"], "commit": c["commit"], "base": c["base"],
                        "created": c["pr_created"], "first": first, "listed": listed, "pairs": []}
        out[key]["pairs"].append({"later": a["later"], "lesson": a["lesson"], "created": c["pr_created"],
                                  "path": c["path"]})
    # change_file keeps a change by its repository and commit: two pull requests at one commit, each on its own
    # base, would read one diff (review on #636). None of §4cb's 321 shares one; a run that would is refused.
    shared = collections.Counter((u["repo"], u["commit"]) for u in out.values() if u["commit"])
    if twice := sorted(f"{repo}@{commit}" for (repo, commit), n in shared.items() if n > 1):
        raise RefusedError(f"{len(twice)} commits are the change of more than one pull request ({', '.join(twice[:3])}): "
                           "change_file would read one diff for each")
    return list(out.values())


def key_of(u: Row) -> Key:
    """A unit's or a call's key."""
    return u["repo"], u["pr"], u["commit"] or ""


def change_file(u: Row) -> Path:
    """Where a reviewed change is kept once fetched."""
    return CHANGES / f"{u['repo'].replace('/', '__')}__{u['commit']}.diff"


def words_of(fetched: dict[str, Any], u: Row) -> dict[str, Any] | None:
    """What was fetched for a unit's pull request: its title, description and when its base last changed."""
    return fetched.get(u["repo"], {}).get(str(u["pr"]))


def left_out(u: Row, fetched: dict[str, Any]) -> str | None:
    """Why a unit cannot run, or None: no commit or base to rebuild the change from, a change GitHub no longer has,
    or a base changed after the first comment on that commit, when the reviewer saw the change against another."""
    if not (u["commit"] and u["base"]):
        return "no reviewed commit or base"
    w = words_of(fetched, u)
    if w is None or not (change_file(u).exists() or change_file(u).with_suffix(".gone").exists()):
        return "not fetched"
    if change_file(u).with_suffix(".gone").exists():
        return "the commit is gone from GitHub"
    if (w.get("base_changed") or "") > u["first"]:
        return "the base changed after the first comment"
    return None


def fetched_words() -> dict[str, Any]:
    """What `fetch` wrote, by repository and pull request."""
    return json.loads(WORDS.read_text()) if WORDS.exists() else {}


# A pull request's words as it was opened: GitHub lists a description's versions newest first, the oldest stamped with
# the pull request's creation (`last: 1`, its whole text in `diff`), and a title's renames in time order. Checked on
# apache/kafka's last 40 merged pull requests on 2026-12-22, where descriptions were often edited days into review.
WORDS_FIELDS = ("title body createdAt userContentEdits(last: 1) { totalCount nodes { editedAt diff } } "
                "timelineItems(first: 1, itemTypes: [RENAMED_TITLE_EVENT]) { nodes { ... on RenamedTitleEvent "
                "{ previousTitle } } }")
KEPT_WITHIN = 60      # seconds between a pull request's creation and its oldest kept version, for that to be the first


def words_at_creation(node: dict[str, Any]) -> dict[str, Any]:
    """A pull request's title and description as it was opened, from WORDS_FIELDS' answer, and whether each was
    changed since; `first_kept` is False when the oldest version GitHub keeps is not the one it was opened with, and
    then that oldest version stands in."""
    renames = (node.get("timelineItems") or {}).get("nodes") or []
    edits = node.get("userContentEdits") or {}
    oldest = (edits.get("nodes") or [None])[0]
    body, first_kept = node.get("body") or "", True
    if edits.get("totalCount") and oldest is not None:
        body = oldest.get("diff") or ""
        gap = datetime.fromisoformat(oldest["editedAt"]) - datetime.fromisoformat(node["createdAt"])
        first_kept = abs(gap.total_seconds()) <= KEPT_WITHIN
    return {"title": renames[0]["previousTitle"] if renames else node.get("title") or "", "body": body,
            "renamed": bool(renames), "edited": bool(edits.get("totalCount")), "first_kept": first_kept}


def fetch() -> int:
    """Each later pull request's title and description as it was opened and when its base last changed, and each
    reviewed change, read with gh into PRIVATE; what is there already is kept. Reads no label and calls no model."""
    lines, _, capped = stage_a()
    kept = {repo: pp.kept(repo) for repo in REPOS}
    us = units(kept, lines, capped)
    got = fetched_words()
    for repo in REPOS:
        want = sorted({u["pr"] for u in us if u["repo"] == repo} - {int(n) for n in got.get(repo, {})})
        if not want:
            continue
        owner, name = repo.split("/")
        moved = pr.last_base_change(repo, want)
        for i in range(0, len(want), pr.PAGE):
            part = want[i:i + pr.PAGE]
            fields = " ".join(f"p{n}: pullRequest(number: {n}) {{ {WORDS_FIELDS} }}" for n in part)
            data = pr.graphql(f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{fields}}}}}",
                              owner=owner, name=name)["repository"]
            got.setdefault(repo, {}).update({str(n): {**words_at_creation(data[f"p{n}"]), "base_changed": moved.get(n)}
                                             for n in part})
        pr.write_whole(WORDS, json.dumps(got, indent=1))
        print(f"{repo}: {len(want)} pull requests' words", flush=True)
    CHANGES.mkdir(parents=True, exist_ok=True)
    for n, u in enumerate(us, 1):
        path = change_file(u)
        if not (u["commit"] and u["base"]) or path.exists() or path.with_suffix(".gone").exists():
            continue
        diff = pr.change(u["repo"], u["base"], u["commit"])
        if diff is None:
            path.with_suffix(".gone").write_text("")
        else:
            pr.write_whole(path, diff)
        if n % 25 == 0:
            print(f"{n} of {len(us)} changes", flush=True)
    return 0


def lessons_section(u: Row, lines: dict[str, dict[str, str]]) -> str:
    """The lessons a change is shown, as okl's review lists them (core._review_body): none governs a file, since none
    was recorded with one, so all are under one heading, `- [id] line` each."""
    rows = [f"- [{lesson_id(url)}] {lines[u['repo']][url]}" for url in u["listed"]]
    return f"### Every lesson in scope ({len(rows)}), one line each\n" + "\n".join(rows)


def pick_prompt(u: Row, lines: dict[str, dict[str, str]], diff: str) -> tuple[str, list[str]]:
    """The pick's one prompt: §4bt's words with today's default pick, the change in what the list leaves of the room,
    code first and every file whole while it fits (whole_input), and the list; and the files left out for room."""
    fields = {"step1": core.REVIEW_STEPS[0], "step2": core.pick_step(PICK), "how": up.HOW[PICK],
              "lessons": lessons_section(u, lines)}
    change, left = wi.change(diff, wi.room(up.PICK.format(diff="", **fields)))
    return up.PICK.format(diff=change, **fields), left


def plan() -> tuple[list[Row], dict[Key, str], dict[Key, tuple[str, ...]], list[Row], collections.Counter[str]]:
    """Every pick call, the prompt each sends and the ids on its list; the units; and the units left out, by why.
    RefusedError until `fetch` has run."""
    lines, _, capped = stage_a()
    fetched = fetched_words()
    if not fetched:
        raise RefusedError("nothing fetched: run `fetch` first")
    us = units({repo: pp.kept(repo) for repo in REPOS}, lines, capped)
    calls, prompts, menus, why = [], {}, {}, collections.Counter[str]()
    for u in us:
        reason = left_out(u, fetched)
        if reason == "not fetched":
            raise RefusedError(f"{u['repo']}#{u['pr']} at {u['commit']} is not fetched: run `fetch` first")
        if reason:
            why[reason] += 1
            continue
        diff = change_file(u).read_text()
        text, left = pick_prompt(u, lines, diff)
        gone = pr.left_out(diff, left)
        # A pick shown a change without the file the reviewer commented on can still name the lesson, but the
        # receipt says how often that happened (lesson cut-diff-keeps-the-file-under-test).
        call = {"kind": "pick", "repo": u["repo"], "pr": u["pr"], "commit": u["commit"], "prompt_sha256": sha(text),
                "listed": len(u["listed"]), "change_files_left_out": len(left),
                "pairs_commented_file_left_out": sum(1 for pair in u["pairs"] if pair["path"] in gone)}
        calls.append(call)
        prompts[key_of(call)] = text
        menus[key_of(call)] = tuple(lesson_id(url) for url in u["listed"])
    return calls, prompts, menus, us, why


def ident(c: Row) -> Key:
    """What makes a call one: the change it reads."""
    return key_of(c)


def bound(c: Row) -> tuple[Any, ...]:
    """A call and the prompt it reads: an answer answers a planned call only when the two prompts are the same."""
    return (*ident(c), c.get("prompt_sha256"))


def read_pick(reply: str, menu: tuple[str, ...]) -> tuple[list[str] | None, list[str]]:
    """The ids a pick names that are on its list, each once, and those that fit none (uncapped_pick.on_list); None
    when no answer can be read."""
    return up.on_list(up.lf.picked(reply), menu)


def one(call: Row, text: str, menu: tuple[str, ...], room: Path) -> Row:
    """One pick call, and its row."""
    argv = [a.replace("{model}", MODEL) for a in ARGV]
    commit = run_guard.commit()   # before the call, so the row names the code its prompt came from
    got = sb.ask(argv, text, model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    picked, unknown = read_pick(reply, menu)
    return {**call, "model": MODEL, "effort": EFFORT, "prompt_sha256": sha(text), "chars": len(text),
            "models": got.get("models"), "usd": got.get("cost_usd") or 0.0, "error": got.get("error"),
            "okl_commit": commit, "input_tokens": got.get("input_tokens"), "context_window": got.get("context_window"),
            "output_tokens": got.get("output_tokens"), "picked": picked, "unknown": unknown,
            "ok": picked is not None, "said": reply[-400:]}


def blocked(calls: list[Row], prompts: dict[Key, str]) -> str | None:
    """Why calls must not be sent, or None: the review on the filter's or the judge's model, two calls that are one, a
    prompt past the room, or code no row could name or the score would not count (pp.blocked's rules)."""
    if MODEL in (pp.FILTER_MODEL, pp.JUDGE_MODEL):
        return f"the review runs on {MODEL}, which labelled its pairs: a judge must not grade its own (qz_judge_self)"
    if len({ident(c) for c in calls}) != len(calls):
        return "two planned calls read the same change"
    long = [c for c in calls if len(prompts[ident(c)]) > wi.ROOM]
    if long:
        return f"{len(long)} prompts are longer than the room"
    commit = run_guard.commit()
    if not commit:
        return "the commit this code runs at cannot be read, so no row could say what it ran (#479)"
    if "dirty" in commit:
        return f"the code has uncommitted changes ({commit}): commit first, or the score counts no answer"
    return None


def send(calls: list[Row], prompts: dict[Key, str], menus: dict[Key, tuple[str, ...]], out: Path, *,
         limit: int | None, say: Callable[[str], None] = print) -> int:
    """Every call with no answer to today's prompt and a try left, in paid_calls' loop, outside the checkout; refused
    with nothing called when `blocked`. A usage limit stops the run and uses no try; run again to resume."""
    why = blocked(calls, prompts)
    if why:
        return refuse(f"{why}; no call made")
    commit = run_guard.commit()
    stamped = [{**c, "okl_commit": commit} for c in calls]
    code = 0
    with tempfile.TemporaryDirectory(prefix="okl-413b-") as room:
        for _ in range(TRIES if limit is None else 1):
            code = paid.run(stamped, lambda c: one(c, prompts[ident(c)], menus[ident(c)], Path(room)), out, bound,
                            workers=WORKERS, tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit, say=say,
                            read=pp.saved)
            if code or not paid.left(stamped, out, bound, TRIES, pp.saved):
                break
    return code


def answers(out: Path, calls: list[Row]) -> tuple[dict[Key, Row], list[Row], list[Row]]:
    """Each call's answer to the prompt it sends today; the calls out of tries; and those with a try left."""
    want = {bound(c) for c in calls}
    got: dict[Key, Row] = {}
    for r in paid.answered(out, pp.saved):
        if bound(r) in want and ident(r) not in got:
            got[ident(r)] = r
    waiting = paid.left(calls, out, bound, TRIES, pp.saved)
    pending = {ident(c) for c in waiting}
    return got, [c for c in calls if ident(c) not in got and ident(c) not in pending], waiting


def spread(xs: list[int | float]) -> dict[str, Any]:
    """How many, the median, 90th percentile, largest and total. A median of counts is rounded to a whole one, of
    fractions to three places: rounded whole, the place of the point's best-placed comment on its list, from 0 to 1,
    read 0 for the reached and the missed alike in §4cb's first score."""
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    mid = statistics.median(s)
    return {"n": len(s), "median": round(mid) if all(isinstance(x, int) for x in s) else round(mid, 3),
            "p90": s[int(0.9 * (len(s) - 1))], "max": s[-1], "total": round(sum(s), 3)}


def tokens(prompt_chars: int, list_chars: int, rate: dict[str, float]) -> float:
    """One pick prompt's input tokens at a rate of RATES, model-free: its list, prose, and the rest of it, mostly
    code, at their own characters a token (the independent read of §4cb: one code rate for both counted 140 prompts
    past LONG_TOKENS where the two rates count 37 to 122)."""
    return list_chars / rate["list"] + (prompt_chars - list_chars) / rate["code"] + OVERHEAD_TOKENS


def estimate(prompt_chars: int, list_chars: int, rate: dict[str, float]) -> float:
    """One pick call's API price at a rate of RATES, model-free."""
    return tokens(prompt_chars, list_chars, rate) * IN_USD + rate["out"] * OUT_USD


def sized(calls: list[Row], prompts: dict[Key, str], us: list[Row]) -> dict[str, Any]:
    """The plan's sizes and the dry run's estimate: counts and characters only."""
    lines = stage_a()[0]
    list_chars = {key_of(u): len(lessons_section(u, lines)) for u in us}
    chars = [len(prompts[ident(c)]) for c in calls]
    usd = {name: round(sum(estimate(len(prompts[ident(c)]), list_chars[ident(c)], rate) for c in calls), 2)
           for name, rate in RATES.items()}
    by_repo = collections.defaultdict(float)
    for c in calls:
        by_repo[c["repo"]] += estimate(len(prompts[ident(c)]), list_chars[ident(c)], RATES["high"])
    return {"pick_calls": len(calls), "prompt_chars": spread(chars), "lessons_listed": spread([c["listed"] for c in calls]),
            "list_chars": spread([list_chars[ident(c)] for c in calls]),
            "changes_cut": sum(1 for c in calls if c["change_files_left_out"]),
            "pairs_commented_file_left_out": sum(c["pairs_commented_file_left_out"] for c in calls),
            "past_long_tokens": {name: sum(1 for c in calls if tokens(len(prompts[ident(c)]), list_chars[ident(c)], rate)
                                           > LONG_TOKENS) for name, rate in RATES.items()},
            "estimate_usd": usd, "estimate_usd_high_by_repo": {r: round(v, 2) for r, v in sorted(by_repo.items())},
            "prompts_sha256": sha("".join(sorted(c["prompt_sha256"] for c in calls)))}


def dry_run() -> int:
    """Every pick prompt built and sized, and a receipt of counts and sizes; no model is called and no label read
    beyond the units' pairs, which §4ca's receipt already counts."""
    guard = run_guard.start()
    calls, prompts, _, us, why = plan()
    fetched = fetched_words()
    shown = [u for u in us if not left_out(u, fetched)]
    words = [search_words(words_of(fetched, u)) for u in shown]
    receipt = guard.stamp({
        "issue": 413, "section": SECTION, "step": "dry run", "made": datetime.now(UTC).isoformat(), "usable": True,
        "stage_a": STAGE_A.name, "units": len(us), "left_out": dict(why),
        "pairs": sum(len(u["pairs"]) for u in shown), "pairs_left_out": sum(len(u["pairs"]) for u in us) - sum(
            len(u["pairs"]) for u in shown),
        "pairs_unseen": sum(1 for u in shown for p in u["pairs"] if p["created"][:10] >= str(UNSEEN_FROM)),
        "search_words_chars": spread([len(w) for w in words]),
        "rows": sum(len({q["lesson"] for q in u["pairs"]}) for u in shown),
        "rows_unseen": sum(len({q["lesson"] for q in u["pairs"] if q["created"][:10] >= str(UNSEEN_FROM)}) for u in shown),
        "lessons_listed_by_split": {name: spread([len(u["listed"]) for u in shown for lesson in {
            q["lesson"] for q in u["pairs"] if (q["created"][:10] >= str(UNSEEN_FROM)) == unseen}])
            for name, unseen in (("unseen", True), ("earlier", False))},
        "search_words_title_only": sum(1 for u in shown if not search_words(words_of(fetched, u), title=False)),
        "search_pieces": spread([len(core.task_pieces(w)) for w in words]),
        "search_words_past_one_piece": sum(1 for w in words if len(core.task_pieces(w)) > 1),
        "later_prs": len(prs := {(u["repo"], u["pr"]): words_of(fetched, u) or {} for u in shown}),
        "later_prs_words": {k: sum(1 for w in prs.values() if w.get(k)) for k in ("renamed", "edited")}
        | {"first_version_not_kept": sum(1 for w in prs.values() if w.get("first_kept") is False)},
        **sized(calls, prompts, us), "rates": RATES, "room_chars": wi.ROOM, "model": MODEL, "effort": EFFORT})
    path = REPO / "evals" / "results" / f"public-repeats-review-dryrun-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(json.dumps({k: receipt[k] for k in ("units", "left_out", "pairs", "pick_calls", "estimate_usd")}, indent=1))
    print(f"receipt: {path.relative_to(REPO)}")
    return 0


def price_draw(calls: list[Row], prompts: dict[Key, str]) -> list[Row]:
    """The price check's calls: the largest prompt, past LONG_TOKENS at any rate and the call most likely to fail or
    run out of time, and the rest drawn with seed 413 from the others. A draw from the prompts past LONG_TOKENS at one
    code rate gave a list-heavy prompt likely under the largest call measured (the independent read of §4cb)."""
    if not calls:
        return []
    rng = random.Random(SEED)   # noqa: S311 - a seeded draw, reproducible on purpose
    largest = max(calls, key=lambda c: (len(prompts[ident(c)]), ident(c)))
    rest = [c for c in calls if c is not largest]
    return [largest, *rng.sample(rest, min(PRICE_CALLS - 1, len(rest)))]


def price() -> int:
    """Three pick calls (price_draw: the largest prompt and two drawn with seed 413) into a file no run reads; a receipt
    of what they cost and the stage's estimate two ways: at their cost a character, as §4cb registered, and the dry
    run's high estimate scaled by what these calls cost against their own model-free estimate, since the largest
    prompt is mostly code and dearer a character than most. Not at their mean a call: the draw holds the largest on
    purpose. When either is past OVER_BY times the dry run's high estimate, the receipt says stop and ask the user.
    No receipt when a call was refused or stopped: one built from rows another run left would price no call of this
    one (the independent read of §4cb)."""
    guard = run_guard.start()
    calls, prompts, menus, us, _ = plan()
    draw = price_draw(calls, prompts)
    code = send(draw, prompts, menus, PRICE_OUT, limit=None, say=lambda s: print(s, flush=True))
    if code:
        return refuse("the price check did not finish its calls; no receipt written")
    got, _, _ = answers(PRICE_OUT, draw)
    rows = [got[ident(c)] for c in draw if ident(c) in got]
    total_chars = sum(len(t) for t in prompts.values())
    by_char = sum(r["usd"] for r in rows) / sum(r["chars"] for r in rows) * total_chars if rows else None
    size = sized(calls, prompts, us)
    high = size["estimate_usd"]["high"]
    lines, by_key = stage_a()[0], {key_of(u): u for u in us}
    own = sum(estimate(len(prompts[ident(c)]), len(lessons_section(by_key[ident(c)], lines)), RATES["high"])
              for c in draw if ident(c) in got)
    scaled = sum(r["usd"] for r in rows) / own * high if rows and own else None
    receipt = guard.stamp({
        "issue": 413, "section": SECTION, "step": "price check", "made": datetime.now(UTC).isoformat(),
        "usable": len(rows) == len(draw), "asked": MODEL, "effort": EFFORT,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        "run_commits": sorted({r["okl_commit"] for r in rows}), "calls": len(draw), "answered": len(rows),
        "usd": [round(r["usd"], 4) for r in rows], "chars": [r["chars"] for r in rows],
        "input_tokens": [sum((r.get("input_tokens") or {}).values()) for r in rows],
        "output_tokens": [sum((r.get("output_tokens") or {}).values()) for r in rows],
        "picked": [len(r["picked"] or []) for r in rows],
        "api_priced_usd": paid.cost(PRICE_OUT, draw, bound, pp.saved), "planned_calls": len(calls),
        "planned_chars": total_chars, "estimate_usd": round(by_char, 2) if by_char is not None else None,
        "estimate_usd_scaled": round(scaled, 2) if scaled is not None else None,
        "dry_run_high_usd": high, "stop_above_usd": round(OVER_BY * high, 2), "prompts_sha256": size["prompts_sha256"],
        "stop": by_char is None or scaled is None or max(by_char, scaled) > OVER_BY * high})
    path = REPO / "evals" / "results" / f"public-repeats-review-price-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(json.dumps({k: receipt[k] for k in ("usd", "chars", "estimate_usd", "estimate_usd_scaled", "stop_above_usd",
                                               "stop")}, indent=1))
    print(f"receipt: {path.relative_to(REPO)}")
    return code or (0 if receipt["usable"] else 2)


def price_cleared(prompts_sha256: str, past_stop: bool) -> str | None:
    """Why the pick must not run on these prompts, or None: no usable price check of them, or one that said stop and
    no word from the user to run past it (`past_stop`). The plan's stop is held here, not by how the run is started
    (lesson prereg-rule-held-by-the-script), and only a committed check counts: they are read from HEAD, so a receipt
    written by hand or left uncommitted clears nothing (audits read the repo, not the working tree)."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout
    names = sorted(n for n in git("ls-tree", "-r", "--name-only", "HEAD", "--", "evals/results").splitlines()
                   if fnmatch.fnmatch(Path(n).name, "public-repeats-review-price-*.json"))
    checks = [json.loads(git("show", f"HEAD:{n}")) for n in names]
    mine = [c for c in checks if c.get("prompts_sha256") == prompts_sha256 and c.get("usable")
            and c.get("models") == [MODEL] and not any("dirty" in x for x in c.get("run_commits") or [])]
    if not mine:
        return (f"no usable price check of these prompts, answered by {MODEL} alone from committed code: run `price` "
                "first")
    last = mine[-1]
    if last["stop"] and not past_stop:
        return (f"the price check estimates ${last['estimate_usd']}, past ${last['stop_above_usd']}: the user decides, "
                "and --past-price-stop runs it on their word")
    return None


def pick(limit: int | None, past_stop: bool = False) -> int:
    """The pick's calls, once a price check of these prompts has cleared them."""
    calls, prompts, menus, us, _ = plan()
    why = price_cleared(sized(calls, prompts, us)["prompts_sha256"], past_stop)
    if why:
        return refuse(f"{why}; no call made")
    calls = [{**c, "past_price_stop": past_stop} for c in calls]
    return send(calls, prompts, menus, OUT, limit=limit, say=lambda s: print(s, flush=True))


def search_words(w: dict[str, Any] | None, *, title: bool = True) -> str:
    """The search's words for a pull request: its title and its description with HTML comments left out (a template's
    hidden text, not the author's words); `title` False gives the description alone."""
    if not w:
        return ""
    body = HTML_COMMENT.sub(" ", w.get("body") or "").strip()
    return "\n\n".join(x for x in ((w.get("title") or "").strip() if title else "", body) if x)


def repo_store(repo: str, lines: dict[str, str], room: Path, *, warm_vectors: bool = False) -> Path:
    """A store of every lesson of `repo`, each a Rule titled with its line, embedded with the local model, and with
    `warm_vectors` by the warm model's server too (`okl warm index`'s step); closed and checkpointed into one file, so
    a copy of it holds every write."""
    from okl import semantic, warm
    from okl.store import Node, Store
    db = room / f"{repo.replace('/', '__')}.db"
    store = Store(f"sqlite:///{db}")
    for url, line in lines.items():
        store.add_node(Node(type="Rule", title=line, scope=f"repo:{repo}", id=lesson_id(url)))
    semantic.build_index(store, offline=True)
    if warm_vectors:
        warm.index(store)
    store.close()
    con = sqlite3.connect(db)
    con.execute("pragma wal_checkpoint(truncate)")
    con.execute("pragma journal_mode=delete")
    con.close()
    return db


def ranked(db: Path, words: str, fetch: int) -> dict[str, list[str]]:
    """The search's ids for `words`, best first, every lesson on the store when `fetch` is its size: fused with the
    local embedding (linear, §4at's T) and full text alone, which returns only lessons sharing a word. As okl's check
    reads a long task: each piece (core.task_pieces, at most MAX_BRIEFING_TERMS subject words) searched alone and the
    pieces' orders interleaved (core._interleave), since one search reads only a task's first MAX_BRIEFING_TERMS
    subject words and 229 of the 320 changes' words have more (the independent read of §4cb).
    RefusedError when the fused search fell back to full text: an arm that did not run must not be read as one that did
    (lesson n_b578addf6269)."""
    from okl.store import Store
    store = Store(f"sqlite:///{db}")
    try:
        out = {}
        for name, hybrid in (("fused", "linear"), ("full_text", None)):
            orders = []
            for piece in core.task_pieces(words):
                cand = core.ranked_candidates(store, piece, fetch, hybrid)
                if hybrid and cand.note is not None:
                    raise RefusedError(f"the fused search fell back to full text: {cand.note}")
                orders.append([n.id for n in cand.nodes])
            out[name] = core._interleave(orders)   # okl's own merge of a long task's pieces
        return out
    finally:
        store.close()


def search_inputs(u: Row, words: str, lines: dict[str, dict[str, str]]) -> str:
    """What one change's search read, hashed: its words, its list, and each listed lesson's text, which the store it
    searched holds (repo_store). The score reads no search made from others; before review on #636 it hashed the
    list's links alone, and a search from another lesson text passed for this one."""
    return sha(words + "\n" + "\n".join(f"{url}\t{lines[u['repo']][url]}" for url in u["listed"]))


def search() -> int:
    """Each unit's ranked lessons, both ways, on a store holding only the lessons it is shown: no model, no label."""
    import realwork_reach as rr
    if (commit := run_guard.commit()) is None or "dirty" in commit:
        return refuse(f"the code is not committed ({commit}): the score counts no search from uncommitted code")
    lines, _, capped = stage_a()
    fetched = fetched_words()
    us = [u for u in units({repo: pp.kept(repo) for repo in REPOS}, lines, capped) if not left_out(u, fetched)]
    out: dict[str, Any] = {"okl_commit": commit, "units": {}}
    with tempfile.TemporaryDirectory(prefix="okl-413b-search-") as tmp:
        room = Path(tmp)
        stores = {repo: repo_store(repo, lines[repo], room) for repo in REPOS}
        for n, u in enumerate(us, 1):
            db = rr.store_as_of({"pr": f"{u['pr']}-{u['commit']}", "lessons": [lesson_id(x) for x in u["listed"]]},
                                room, snapshot=stores[u["repo"]])
            words = search_words(words_of(fetched, u))
            out["units"]["|".join(map(str, key_of(u)))] = {"words_chars": len(words),
                                                           "pieces": len(core.task_pieces(words)),
                                                           "inputs_sha256": search_inputs(u, words, lines),
                                                           **ranked(db, words, len(u["listed"]))}
            db.unlink()
            if n % 50 == 0:
                print(f"{n} of {len(us)}", flush=True)
    pr.write_whole(SEARCH_OUT, json.dumps(out))
    print(f"searched {len(us)} changes: {SEARCH_OUT.relative_to(REPO)}")
    return 0


def begun_briefing(commit: str, inputs: dict[str, str]) -> dict[str, Any]:
    """The briefing run to go on with: the one on disk when it ran at `commit`, holding its answers to the words and
    list each change has now (`inputs`), else a new one. A run at another commit is moved beside, never written over,
    and the new one names it with what its warm model missed.

    Each start asked every change again and wrote over the file, so a run whose warm model missed, started again until
    it did not, left no record of the miss, and okl_check's four tries held for a start, not for the run (#559). The
    new run is on disk, naming the earlier one, before anything is asked: a start stopped before its first answer
    would otherwise leave no run that names it."""
    from okl import warm
    old = json.loads(BRIEFING_OUT.read_text()) if BRIEFING_OUT.exists() else None
    new: dict[str, Any] = {"okl_commit": commit, "model": warm.MODEL_ID, "units": {}, "warm_missed": [],
                           "warm_fallback": [], "warm_retries": 0, "asks": {}, "misses": {},
                           "earlier": []}
    if old is None:
        return new
    if old.get("okl_commit") == commit and old.get("model") == warm.MODEL_ID:
        # A change that got no answer, or was briefed at another commit, is asked again; one the model missed is not:
        # it had its four tries, and the run stays not usable.
        old["units"] = {k: u for k, u in old["units"].items() if u["answered"] and u.get("okl_commit") == commit
                        and u.get("inputs_sha256") == inputs.get(k)}
        return {**new, **old}
    named = re.sub(r"[^0-9A-Za-z]+", "-", str(old.get("okl_commit")))
    beside = next(b for i in itertools.count(1)
                  if not (b := BRIEFING_OUT.with_name(f"{BRIEFING_OUT.stem}.{named}.{i}.json")).exists())
    beside.hardlink_to(BRIEFING_OUT)     # both names until the new run takes this one, so a stop here loses neither
    new["earlier"] = [*old.get("earlier", []), {"file": beside.name, "okl_commit": old.get("okl_commit"),
                                                "changes": len(old["units"]),
                                                "warm_missed": len(old.get("warm_missed", []))}]
    pr.write_whole(BRIEFING_OUT, json.dumps(new))
    print(f"the earlier run, at {old.get('okl_commit')}, is kept as {beside.name}")
    return new


def briefing() -> int:
    """Each change briefed as okl briefs a prompt today (§4cb's amendment of 2026-12-22): `okl check` on the words the
    search read, with the warm model, on a store holding only the lessons the change is shown, each embedded first by
    the warm model running here, from a directory with no okl config (okl's own repository name, interests and standing
    lessons stay out). No paid model. What it showed in full and what it named at all; descriptive, read by no rule.

    Each `okl check` is a new process that loads okl's code as the checkout holds it then, so each change names the
    commit read before it and after it, both when they differ, and the run names it again at its end (lesson
    harness-reads-a-moving-working-tree): one read at the start could not see a commit or a branch switch mid-run.
    Each answer is written as it comes, and a start at the same commit goes on with the run (begun_briefing). Each ask
    is written before it is made, and a change is asked at most TRIES times a run, however often the run is started
    (lesson prereg-rule-held-by-the-script): one with no answer by then leaves the run not usable. The warm model's
    misses on a change are added up over its asks too, so one that answers only past okl_check's WARM_TRIES counts as
    missed, as it would in one ask. A setting in the environment that changes the arms
    (BRIEFING_SETTINGS) refuses the run, since the children read it and "as okl briefs a prompt today" would not hold."""
    import realwork_reach as rr

    from okl import warm
    from okl.client import _find_config
    if (commit := run_guard.commit()) is None or "dirty" in commit:
        return refuse(f"the code is not committed ({commit}): the score counts no briefing from uncommitted code")
    if set_here := [k for k in BRIEFING_SETTINGS if os.environ.get(k)]:
        return refuse(f"{', '.join(set_here)} would change how each change is briefed: unset, then run this again")
    if warm.ping(timeout=warm.COMMAND_TIMEOUT_S) is None:
        return refuse("the warm model does not answer here: `okl warm start`, then run this again")
    lines, _, capped = stage_a()
    fetched = fetched_words()
    us = [u for u in units({repo: pp.kept(repo) for repo in REPOS}, lines, capped) if not left_out(u, fetched)]
    said = {"|".join(map(str, key_of(u))): search_words(words_of(fetched, u)) for u in us}
    inputs = {k: search_inputs(u, said[k], lines) for u in us if (k := "|".join(map(str, key_of(u))))}
    out = begun_briefing(commit, inputs)
    waiting = [u for u in us if "|".join(map(str, key_of(u))) not in out["units"]]
    if len(waiting) < len(us):
        print(f"{len(us) - len(waiting)} of {len(us)} changes already briefed at {commit}: {len(waiting)} to go")
    asks = {k: f"{k}|{inputs[k]}" for k in inputs}      # a change whose words or list moved is another question
    todo = [u for u in waiting if out["asks"].get(asks["|".join(map(str, key_of(u)))], 0) < TRIES]
    if len(todo) < len(waiting):
        print(f"{len(waiting) - len(todo)} changes have no answer after {TRIES} asks and are not asked again: this run "
              "is not usable")
    if todo:
        out.pop("okl_commit_at_end", None)              # it goes on, so it has not ended
    with tempfile.TemporaryDirectory(prefix="okl-413b-briefing-") as tmp:
        room = Path(tmp)
        bare = room / "no-config"
        bare.mkdir()
        if (cfg := _find_config(bare)) is not None:
            return refuse(f"{bare} reads the okl config at {cfg}: run with TMPDIR outside any okl repository")
        stores = {repo: repo_store(repo, lines[repo], room, warm_vectors=True)
                  for repo in REPOS if any(u["repo"] == repo for u in todo)}
        for n, u in enumerate(todo, 1):
            key = "|".join(map(str, key_of(u)))
            for kept in (rr.WARM_MISSED, rr.WARM_FALLBACK, rr.WARM_RETRIES):
                kept.clear()
            db = rr.store_as_of({"pr": f"{u['pr']}-{u['commit']}", "lessons": [lesson_id(x) for x in u["listed"]]},
                                room, snapshot=stores[u["repo"]])
            out["asks"][asks[key]] = out["asks"].get(asks[key], 0) + 1
            pr.write_whole(BRIEFING_OUT, json.dumps(out))   # before the ask: one that is stopped was still made
            at = run_guard.commit()
            try:
                result = rr.okl_check(db, "--task", said[key], "--repo", u["repo"], "--warm", "on", cwd=bare)
            except BaseException:       # stopped: the misses so far were still tries
                out["misses"][asks[key]] = out["misses"].get(asks[key], 0) + len(rr.WARM_RETRIES)
                pr.write_whole(BRIEFING_OUT, json.dumps(out))
                raise
            missed = out["misses"][asks[key]] = out["misses"].get(asks[key], 0) + len(rr.WARM_RETRIES)
            if result.get("warm") and missed >= rr.WARM_TRIES:
                (rr.WARM_FALLBACK if len(said[key]) >= rr.LONG_TEXT else rr.WARM_MISSED).append(
                    f"{db.name}: {len(said[key])} characters, answered after {missed} misses")
            if (after := run_guard.commit()) != at:         # it loaded the code of one or the other, or of both
                at = f"{at} to {after}"
            full, named = rr.reached(result)
            # A long text is briefed in pieces, and `warm` is true when any piece had the model: the pieces it
            # missed are only in `warm_unavailable`, kept so the score can count a change the model partly missed.
            out["units"][key] = {"inputs_sha256": inputs[key], "okl_commit": at,
                                 "answered": bool(result), "warm": bool(result.get("warm")),
                                 "warm_unavailable": result.get("warm_unavailable"),
                                 "full": sorted(full), "named": sorted(named)}
            out["warm_missed"] += rr.WARM_MISSED
            out["warm_fallback"] += rr.WARM_FALLBACK
            out["warm_retries"] += len(rr.WARM_RETRIES)
            pr.write_whole(BRIEFING_OUT, json.dumps(out))   # each answer as it comes: a stopped run goes on from here
            db.unlink()
            if n % 50 == 0:
                print(f"{n} of {len(todo)}", flush=True)
    if todo or "okl_commit_at_end" not in out:   # a finished run keeps the commit it ended at
        out["okl_commit_at_end"] = run_guard.commit()
        pr.write_whole(BRIEFING_OUT, json.dumps(out))
    answered = sum(1 for u in out["units"].values() if u["answered"])
    print(f"briefed {answered} of {len(us)} changes: {BRIEFING_OUT.relative_to(REPO)}; the warm model missed {len(out['warm_missed'])}, "
          f"fell back on {len(out['warm_fallback'])} long texts")
    return 0


def wilson(k: int, n: int) -> list[float]:
    """The Wilson 95% interval for k of n, rounded."""
    import realwork_reach as rr
    return [round(x, 3) for x in rr.wilson(k, n)]


def clustered(rows: list[Row], value: Callable[[Row], float], seed: str, unit: str = "lesson") -> dict[str, Any]:
    """The mean of `value` over `rows` and its 95% interval from BOOT resamples of `unit`, its pairs together: the
    lesson (#413), or the change, which several pairs can share."""
    if not rows:
        return {"n": 0}
    by: dict[str, list[Row]] = collections.defaultdict(list)
    for r in rows:
        by[r[unit]].append(r)
    groups = list(by.values())
    rng = random.Random(f"{SEED}-{seed}")   # noqa: S311 - a seeded bootstrap, reproducible on purpose
    means = []
    for _ in range(BOOT):
        drawn = [r for _ in groups for r in groups[rng.randrange(len(groups))]]  # NOSONAR - seeded on purpose
        means.append(sum(value(r) for r in drawn) / len(drawn))
    means.sort()
    return {"n": len(rows), unit + "s": len(groups), "mean": round(sum(value(r) for r in rows) / len(rows), 3),
            "ci95": [round(means[int(0.025 * BOOT)], 3), round(means[int(0.975 * BOOT) - 1], 3)]}


def reach_rows(us: list[Row], picks: dict[Key, Row], found: dict[str, Any],
               accepted: Iterable[Row], briefed: dict[str, Any] | None = None) -> list[Row]:
    """One row a lesson a change was picked and searched for: whether each arm reached a comment of its point on the
    change's list, the pick's set size, and the place of the point's best-placed comment on the list (any comment the
    judge tied to the point, as reach counts them, not the lesson's own: the independent recount of 2026-12-22 found
    the REPORT calling it the right lesson's place); with `briefed`, whether today's
    briefing of the change showed one in full and named one at all. Two later comments on one change
    making one lesson's point are one row: they are the same row in every arm, and counted twice they would weigh
    that change twice (the independent read of §4cb: 14 of 372)."""
    point = points(accepted)
    rows = []
    for u in us:
        p, s = picks.get(key_of(u)), found.get("|".join(map(str, key_of(u))))
        if p is None or s is None:
            continue
        chosen = set(p["picked"] or [])
        size = len(chosen)
        place = {lesson_id(url): i for i, url in enumerate(u["listed"])}
        for pair in {q["lesson"]: q for q in u["pairs"]}.values():
            members = {lesson_id(x) for x in point[pair["lesson"]]} & set(place)
            row = {"repo": u["repo"], "lesson": pair["lesson"], "change": "|".join(map(str, key_of(u))),
                   "unseen": pair["created"][:10] >= str(UNSEEN_FROM),
                   "set_size": size, "listed": len(u["listed"]), "pick": bool(chosen & members),
                   "place": round(min(place[m] for m in members) / len(place), 3) if members else None}
            for arm in ("fused", "full_text"):
                for k in (*KS, "matched"):
                    top = s[arm][:size if k == "matched" else k]
                    row[f"{arm}@{k}"] = bool(set(top) & members)
            b = (briefed or {}).get(row["change"])
            if b is not None:
                row["briefing_full"], row["briefing_named"] = bool(set(b["full"]) & members), bool(set(b["named"]) & members)
            rows.append(row)
    return rows


def reach_of(rows: list[Row]) -> dict[str, Any]:
    """Each arm's reach over `rows`, with Wilson intervals, and the pick's paired gains over the search."""
    n = len(rows)
    arms = ["pick", *(f"{a}@{k}" for a in ("fused", "full_text") for k in (*KS, "matched"))]
    out: dict[str, Any] = {"pairs": n, "lessons": len({r["lesson"] for r in rows})}
    out["reach"] = {a: {"reached": sum(r[a] for r in rows), "rate": round(sum(r[a] for r in rows) / n, 3) if n else None,
                        "wilson95": wilson(sum(r[a] for r in rows), n)} for a in arms}
    out["gain"] = {f"pick - {a}": clustered(rows, lambda r, a=a: float(r["pick"]) - float(r[a]), a)
                   for a in ("fused@matched", "fused@10", "full_text@matched")}
    return out


BRIEFING_ARMS = ("pick", "briefing_full", "briefing_named", "pick_or_briefing_named")


def briefing_of(rows: list[Row], briefed: dict[str, Any], runs: set[str], stale: list[str]) -> dict[str, Any]:
    """§4cb's amendment: today's briefing beside the pick on the rows it ran on, descriptive. Not usable when the warm
    model missed a short text, a change that runs was not briefed or got no answer, a briefing read other words or
    another list than the change has now (`stale`), or it ran on uncommitted code or on code other than the run's
    (a change's own commit, or the run's at its end, is not the run's)."""
    on = [{**r, "pick_or_briefing_named": r["pick"] or r["briefing_named"]} for r in rows if "briefing_full" in r]
    got = briefed["units"]
    commit = briefed.get("okl_commit")
    moved = sorted(k for k in runs & set(got) if got[k].get("okl_commit") != commit)
    why = [w for w, bad in (
        (f"the briefing ran on uncommitted code ({commit})", "dirty" in str(commit)),
        (f"{len(moved)} changes were briefed at another commit than the run's ({commit})", moved),
        (f"the run ended at {briefed.get('okl_commit_at_end')}, not at {commit}",
         briefed.get("okl_commit_at_end") != commit),
        (f"the warm model missed {len(briefed['warm_missed'])} short texts after its tries", briefed["warm_missed"]),
        (f"{len(runs - set(got))} changes were not briefed", runs - set(got)),
        (f"{sum(1 for k in runs & set(got) if not got[k]['answered'])} briefings gave no answer",
         any(not got[k]["answered"] for k in runs & set(got))),
        (f"{len(stale)} changes' briefing read other words or another list than they have now", stale)) if bad]

    def reach(rs: list[Row]) -> dict[str, Any]:
        n = len(rs)
        return {"rows": n, "lessons": len({r["lesson"] for r in rs}),
                **{a: {"reached": sum(r[a] for r in rs), "rate": round(sum(r[a] for r in rs) / n, 3) if n else None,
                       "wilson95": wilson(sum(r[a] for r in rs), n)} for a in BRIEFING_ARMS}}
    ran = sorted(runs & set(got))
    return {"usable": not why, "why_not": why, "descriptive": "no reading: §4cb's amendment of 2026-12-22",
            "okl_commit": briefed.get("okl_commit"), "model": briefed.get("model"),
            "unseen": reach([r for r in on if r["unseen"]]), "all": reach(on),
            "shown_in_full": spread([len(got[k]["full"]) for k in ran]),
            "named_at_all": spread([len(got[k]["named"]) for k in ran]),
            "warm_used": sum(1 for k in ran if got[k]["warm"]), "changes": len(ran),
            "warm_missed_some_pieces": sum(1 for k in ran if got[k]["warm"] and got[k].get("warm_unavailable")),
            "warm_fell_back_on_long_texts": len(briefed["warm_fallback"]), "warm_retries": briefed["warm_retries"],
            "asked_again": sum(1 for n in briefed.get("asks", {}).values() if n > 1),
            "earlier_runs": briefed.get("earlier", [])}


def gain(r: Row) -> float:
    """A pair's paired difference: the pick reached it and the fused search at the pick's own size did not, or the
    reverse."""
    return float(r["pick"]) - float(r["fused@matched"])


def read_gain(low: float | None, n: int) -> str | None:
    """§4cb's reading of the low end of the pick's gain over the fused search at its own size, over `n` pairs: the
    margin is MARGIN_PAIRS of them, so one pair above zero is no pass (lesson reading-rule-not-on-the-smallest-step)."""
    if low is None or not n:
        return None
    if low > MARGIN_PAIRS / n:
        return "the review finds more"
    if low <= 0:
        return "§4at's condition: the low end is at or below zero"
    return "neither: the low end clears zero by less than the margin"


def held(rows: list[Row]) -> dict[str, Any]:
    """The reading and how firm it is: of SEEDS reruns of its interval, how many read the same; the reading with each
    repository left out; and the reading when changes, not lessons, are resampled. It is firm when every one of them
    reads the same as the reading; §4cb fixed that a reading that is not firm is told to the user as not firm."""
    def read(rs: list[Row], seed: str, unit: str = "lesson") -> str | None:
        return read_gain(clustered(rs, gain, seed, unit).get("ci95", [None])[0], len(rs))
    reading = read(rows, "fused@matched")
    seeds = sum(read(rows, f"fused@matched-{i}") == reading for i in range(SEEDS))
    left_out = {repo: read([r for r in rows if r["repo"] != repo], "fused@matched") for repo in REPOS}
    by_change = read(rows, "fused@matched", "change")
    return {"reading": reading, "margin": round(MARGIN_PAIRS / len(rows), 4) if rows else None,
            "seeds_reading_the_same": seeds, "seeds": SEEDS, "without_each_repo": left_out,
            "by_change": by_change,
            "firm": reading is not None and seeds == SEEDS and by_change == reading
                    and all(v == reading for v in left_out.values() if v is not None)}


def score(write: bool) -> int:
    """Reach of the pick and the search over the pairs, and the reading §4cb fixed: its headline on the pairs whose
    later pull request was created from UNSEEN_FROM (#413's method: the headline uses pull requests created after the
    tested model's training), all pairs beside it. Usable once every pick call is settled, at most MOST_UNANSWERED of
    them out of tries, every answer from committed code and from MODEL, and the search done from committed code on
    every unit that runs, from the words, list and lesson texts that unit has now."""
    guard = run_guard.start()
    calls, prompts, _, us, why_left = plan()
    lines, accepted, _ = stage_a()
    got, out_of_tries, waiting = answers(OUT, calls)
    found = json.loads(SEARCH_OUT.read_text()) if SEARCH_OUT.exists() else {"units": {}}
    briefed = json.loads(BRIEFING_OUT.read_text()) if BRIEFING_OUT.exists() else None
    runs = {"|".join(map(str, ident(c))) for c in calls}
    fetched = fetched_words()

    def stale_in(made: dict[str, Any]) -> list[str]:
        return [k for u in us if (k := "|".join(map(str, key_of(u)))) in runs and k in made
                and made[k].get("inputs_sha256") != search_inputs(u, search_words(words_of(fetched, u)), lines)]
    stale = stale_in(found["units"])
    commits = sorted({r["okl_commit"] for r in got.values()} | ({found["okl_commit"]} if found.get("okl_commit") else set()))
    models = sorted({m for r in got.values() for m in r.get("models") or []})
    why = [w for w, bad in (
        (f"{len(waiting)} pick calls have a try left", waiting),
        (f"{len(out_of_tries)} of {len(calls)} pick calls have no answer after their tries (at most "
         f"{MOST_UNANSWERED:.0%})", len(out_of_tries) > MOST_UNANSWERED * len(calls)),
        (f"rows ran on uncommitted code {commits}", any("dirty" in c for c in commits)),
        (f"the pick was answered by {models}, not {MODEL} alone", got and models != [MODEL]),
        (f"{len(runs - set(found['units']))} changes were not searched", runs - set(found["units"])),
        (f"{len(stale)} changes' search read other words or another list than they have now", stale)) if bad]
    if why:
        print(f"RESULTS NOT USABLE: {'; '.join(why)}", file=sys.stderr)
    rows = reach_rows(us, got, found["units"], accepted, briefed["units"] if briefed else None)
    unseen = [r for r in rows if r["unseen"]]
    sizes = [len(r["picked"] or []) for r in got.values()]
    overall = reach_of(rows)
    out = {
        "issue": 413, "section": SECTION, "step": "pick and search", "made": datetime.now(UTC).isoformat(),
        "usable": not why, "stage_a": STAGE_A.name, "asked": MODEL, "effort": EFFORT, "models": models,
        "run_commits": commits, "units_left_out": dict(why_left),
        "pairs_left_out": sum(len(u["pairs"]) for u in us if "|".join(map(str, key_of(u))) not in runs),
        "rows": len(rows), "rows_unseen": len(unseen),
        "calls": {"planned": len(calls), "answered": len(got), "out_of_tries": len(out_of_tries),
                  "try_left": len(waiting)},
        "api_priced_usd": paid.cost(OUT, calls, bound, pp.saved),
        "set_size": spread(sizes), "ids_fitting_no_lesson": sum(len(r.get("unknown") or []) for r in got.values()),
        "all": overall, "unseen": reach_of([r for r in rows if r["unseen"]]),
        "per_repo": {repo: reach_of([r for r in rows if r["repo"] == repo])["reach"] for repo in REPOS},
        "place_on_list": {"reached": spread([r["place"] for r in rows if r["pick"] and r["place"] is not None]),
                          "missed": spread([r["place"] for r in rows if not r["pick"] and r["place"] is not None])},
        "reading": held(unseen), "reading_all": held(rows),
        # The unseen pairs' lists are longer, so the split is not of the model's training alone.
        "lessons_listed_by_split": {"unseen": spread([r["listed"] for r in unseen]),
                                    "earlier": spread([r["listed"] for r in rows if not r["unseen"]])},
        "ran_past_price_stop": sum(1 for r in got.values() if r.get("past_price_stop")),
    }
    if briefed is not None:   # §4cb's amendment: descriptive, and its own usability, not the reading's
        out["briefing"] = briefing_of(rows, briefed, runs, stale_in(briefed["units"]))
    receipt = guard.stamp(out)
    if why:
        receipt["usable"] = False
    print(json.dumps({k: out[k] for k in ("calls", "reading")} | {"reach": overall.get("reach", {}).get("pick")},
                     indent=1))
    if write:
        path = REPO / "evals" / "results" / f"public-repeats-review-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        path.write_text(json.dumps(receipt, indent=1) + "\n")
        print(f"receipt: {path.relative_to(REPO)}")
    return 0 if receipt.get("usable") is not False else 2


def main(argv: list[str] | None = None) -> int:
    """fetch, dry-run, price, pick, search, briefing or score: 0 when done, 2 when refused, stopped or not usable."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("fetch", "dry-run", "price", "pick", "search", "briefing", "score"))
    ap.add_argument("--limit", type=int, help="pick: run at most this many calls")
    ap.add_argument("--receipt", action="store_true", help="score: write the receipt")
    ap.add_argument("--past-price-stop", action="store_true",
                    help="pick: run although the price check said stop, on the user's word")
    a = ap.parse_args(argv)
    unmined = [f"{r} ({why})" for r in REPOS if (why := pr.not_mined(r))]
    if unmined:
        return refuse(f"{', '.join(unmined)}: §4ca's repositories are not all mined here; no call made")
    steps: dict[str, Callable[[], int]] = {"fetch": fetch, "dry-run": dry_run, "price": price,
                                           "pick": lambda: pick(a.limit, a.past_price_stop), "search": search,
                                           "briefing": briefing, "score": lambda: score(a.receipt)}
    try:
        return steps[a.step]()
    except RefusedError as e:
        return refuse(f"{e}; no call made")


if __name__ == "__main__":
    raise SystemExit(main())
