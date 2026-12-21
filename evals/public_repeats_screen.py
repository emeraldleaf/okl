#!/usr/bin/env python3
"""#413's next repositories, chosen by a rule fixed before any was sized (REPORT §4ca). §4by's reading at three
earlier comments shown needs 13 repositories, and the pilot mined three, so this picks ten more.

The pool is a fixed list, three repositories for each of twelve languages the pilot has none of, written down before
any was looked up. Each is screened against #413's sources rule and against the pilot's size, so §4by's cost and yield
a repository carry over. Then one repository is taken for each language, in an order drawn from a seed: neither the
languages' order nor a language's candidates' order is the agent's.

    python3 evals/public_repeats_screen.py              # screen the whole pool and pick; a receipt, names and counts

It reads GitHub through gh (read-only) and calls no model. A repository that passes every other rule is mined whole
(public_repeats.mine, into the private folder, as the run needs it), and its review is measured over the year as the
pilot's was; the receipt holds counts and public repository names only.

Amended before any mining or paid call (REPORT §4ca): the review measure as first registered sampled the 50 merged pull
requests created last in the window, which were merged fast with little review. It passed 1 of 36, and it failed two
of the pilot's own three.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "evals"))
import public_repeats as pr  # noqa: E402
import run_guard  # noqa: E402

Row = dict[str, Any]
# Written down before any repository was sized (2026-12-21): long-lived projects reviewed on GitHub, three a language,
# in languages the pilot (Rust, Go, Python) has none of. The agent chose them, as it chose the pilot's three.
POOL: dict[str, tuple[str, ...]] = {
    "TypeScript": ("microsoft/TypeScript", "angular/angular", "vitejs/vite"),
    "JavaScript": ("facebook/react", "webpack/webpack", "eslint/eslint"),
    "Java": ("apache/kafka", "netty/netty", "spring-projects/spring-framework"),
    "C#": ("dotnet/efcore", "PowerShell/PowerShell", "dotnet/aspnetcore"),
    "C++": ("grpc/grpc", "duckdb/duckdb", "electron/electron"),
    "C": ("openssl/openssl", "valkey-io/valkey", "libuv/libuv"),
    "Ruby": ("rails/rails", "rubocop/rubocop", "Homebrew/brew"),
    "PHP": ("symfony/symfony", "laravel/framework", "composer/composer"),
    "Kotlin": ("square/okhttp", "Kotlin/kotlinx.coroutines", "ktorio/ktor"),
    "Swift": ("swiftlang/swift-package-manager", "vapor/vapor", "realm/SwiftLint"),
    "Scala": ("scala/scala3", "apache/pekko", "playframework/playframework"),
    "Elixir": ("elixir-lang/elixir", "phoenixframework/phoenix", "elixir-ecto/ecto"),
}
NEED = 10                   # §4by's reading: 13 repositories (receipt public-repeats-stage-a-20261220-2031.json), less the pilot's 3
SEED = 413
# #413's sources rule: a permissive licence (as GitHub names it), at least 1,500 pull requests, not a fork; and not
# archived, since an archived repository takes no more review.
PERMISSIVE = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD"})
MIN_PRS = 1_500
# Merged pull requests in the window. First registered as the pilot's size, 500 to 1,500 (its three merged 579, 1,496
# and 754, §4bx), so that §4by's cost and yield a repository would carry over. At that size at most 7 of the pool could
# pass, most of the rest too big, and the user widened it to 3,000 (§4ca's second amendment): a bigger repository costs
# more a repository, and its yield is read beside the pilot's rather than assumed.
MERGED = (500, 3_000)
# Human inline review, measured as the pilot's was (§4bx): over the whole window, the review threads the dry run keeps
# (a person's first comment on another person's pull request that asks for something, pr.clean) per merged pull
# request, at least KEPT_PER_PR. The pilot kept 0.98 to 1.79; this is half its lowest.
KEPT_PER_PR = 0.5
# The measure first registered, kept to show why it was replaced: the same count over one page (SAMPLE) of the merged
# pull requests created last in the window. Run on the pilot's three only.
SAMPLE = pr.PAGE
# GitHub's GraphQL points left before a mine starts. Measured on this screen's mines (2026-12-21), three and part of a
# fourth took about 780 points, so about 200 each: 1,000 holds one with room. A query a limit stops waits and is asked
# again, at most LIMIT_TRIES times.
BUDGET, LIMIT_TRIES = 1_000, 3
# A limit waits for the hour's reset, never less than LIMIT_PAUSE. A limit can be GitHub's short one, with points
# left, and waits of one and two minutes did not clear it: on 2026-12-21 it refused every large mine for over 40
# minutes at 2,891 of 5,000 points, stopping two runs (pekko, then webpack), and the user chose to wait for the reset.
LIMIT_PAUSE = 60
# A wait is slept in steps of at most STEP seconds against the clock: on macOS one long sleep pauses while the
# machine sleeps, so a wait for the reset could run hours past it.
STEP = 30
COUNT = "query($q:String!){search(query:$q,type:ISSUE,first:1){issueCount}}"


def seeded(names: list[str]) -> list[str]:
    """`names` in an order drawn from SEED alone: the same on every run, and nobody's preference."""
    return sorted(names, key=lambda n: hashlib.sha256(f"{SEED}:{n}".encode()).hexdigest())


def sleep_until(when: float) -> None:
    """Sleep until the clock reads `when`, in steps of at most STEP seconds."""
    while (left := when - time.time()) > 0:
        time.sleep(min(STEP, left))


def graphql_left() -> dict[str, int]:
    """The hour's GraphQL points left and when they reset (epoch seconds), as GitHub reports them."""
    got: dict[str, int] = json.loads(pr.gh(["api", "rate_limit", "--jq", ".resources.graphql | {remaining, reset}"]))
    return got


def after_limit() -> None:
    """Wait out a limit: until the hour's reset, and at least LIMIT_PAUSE seconds."""
    left = graphql_left()
    until = max(time.time() + LIMIT_PAUSE, left["reset"] + 5)
    print(f"  waiting {(until - time.time()) / 60:.0f} min for GitHub's hourly reset "
          f"({left['remaining']} points left)", flush=True)
    sleep_until(until)


def limited(e: Exception) -> bool:
    """Whether a gh failure is GitHub's hourly limit, which a wait for the reset answers."""
    return isinstance(e, pr.GhError) and "rate limit" in str(e).lower()


def ask(query: str, **variables: Any) -> dict[str, Any]:
    """pr.graphql, waiting for the hour's reset when a GitHub limit stops it, at most LIMIT_TRIES times: the screen's
    own queries meet the same limits as its mines (a second run was stopped by one, 2026-12-21)."""
    for attempt in range(LIMIT_TRIES):
        try:
            return pr.graphql(query, **variables)
        except pr.GhError as e:
            if not limited(e) or attempt + 1 == LIMIT_TRIES:
                raise
            after_limit()
    raise AssertionError("unreachable")


def count(q: str) -> int:
    """How many issues or pull requests GitHub's search finds for `q`."""
    return int(ask(COUNT, q=q)["search"]["issueCount"])


def window() -> str:
    """The pilot's window, as a search qualifier: created from SINCE to the day before UNTIL."""
    return f"created:{pr.SINCE}..{pr.UNTIL - timedelta(days=1)}"


def screen(repo: str) -> Row:
    """What #413's sources rule and the pilot's size ask of `repo`, each answer kept, and whether it passes and why not;
    review is measured after, on the repositories that pass these (`reviewed`)."""
    why = pr.unknown(repo)
    if why:
        return {"repo": repo, "passes": False, "why_not": [why]}
    info = json.loads(pr.gh(["api", f"repos/{repo}", "--jq", "{fork, archived, licence: .license.spdx_id}"]))
    prs = count(f"repo:{repo} is:pr")
    merged = count(f"repo:{repo} is:pr is:merged {window()}")
    why_not = [w for w, bad in (
        ("a fork", info["fork"]), ("archived", info["archived"]),
        (f"licence {info['licence']} is not permissive", info["licence"] not in PERMISSIVE),
        (f"{prs} pull requests, under {MIN_PRS}", prs < MIN_PRS),
        (f"{merged} merged in the window, outside {MERGED[0]} to {MERGED[1]}", not MERGED[0] <= merged <= MERGED[1]))
        if bad]
    return {"repo": repo, **info, "prs": prs, "merged_in_window": merged, "passes": not why_not, "why_not": why_not}


def wait_for_budget(points: int = BUDGET) -> None:
    """Sleep until the hour's GraphQL budget holds `points`, if it does not now."""
    left = graphql_left()
    if left["remaining"] < points:
        until = max(time.time(), left["reset"]) + 5
        print(f"  waiting {(until - time.time()) / 60:.0f} min for GitHub's GraphQL budget "
              f"({left['remaining']} points left)", flush=True)
        sleep_until(until)


def mined(repo: str) -> dict[str, Any]:
    """`repo`'s mined threads over the window: the private file, mined whole first when there is none."""
    path = pr.mined_file(repo)
    for attempt in range(LIMIT_TRIES):
        if not pr.not_mined(repo):
            break
        wait_for_budget()
        try:
            got = pr.mine(repo)
        except pr.GhError as e:
            if not limited(e) or attempt + 1 == LIMIT_TRIES:
                raise
            print(f"  {repo}: GitHub's limit; mining it again after the hourly reset", flush=True)
            after_limit()
            continue
        pr.PRIVATE.mkdir(parents=True, exist_ok=True)
        pr.write_whole(path, json.dumps(got))
    loaded: dict[str, Any] = json.loads(path.read_text())
    return loaded


def reviewed(repo: str) -> Row:
    """The pilot's review measure over the window: kept threads per merged pull request, and any month read short."""
    got = mined(repo)
    kept, _ = pr.clean(got)
    short = [w["created"] for w in got["windows"] if w["read"] < w["found"]]
    per_pr = round(len(kept) / len(got["prs"]), 2) if got["prs"] else 0.0
    return {"merged_read": len(got["prs"]), "kept": len(kept), "kept_per_pr": per_pr, "read_short": short}


def review_why_not(r: Row) -> list[str]:
    """Why a repository fails the review measure, or nothing. The bar is held on the counts, not on the ratio shown,
    which is rounded: 249 threads over 500 merged shows 0.5 and is under it. A month read short fails, since the
    measure would count only the pull requests read. CodeRabbit found both open on §4ca's screen; neither happened in
    its receipt (no month short, the nearest ratio 0.54)."""
    why = [f"months read short ({', '.join(r['read_short'])}): the window's review is not known"] if r["read_short"] else []
    if not r["merged_read"] or r["kept"] < KEPT_PER_PR * r["merged_read"]:
        why.append(f"{r['kept']} review threads kept over {r['merged_read']} merged pull requests in the window, under "
                   f"{KEPT_PER_PR} a pull request")
    return why


def sampled(repo: str) -> float:
    """The measure first registered: kept threads per pull request over the SAMPLE merged in the window created last."""
    page = ask(pr.SEARCH, q=f"repo:{repo} is:pr is:merged {window()} sort:created-desc")["search"]
    got = [{**{k: v for k, v in p.items() if k != "reviewThreads"}, "threads": p["reviewThreads"]["nodes"]}
           for p in page["nodes"] if p]
    kept, _ = pr.clean({"repo": repo, "prs": got})
    return round(len(kept) / len(got), 2) if got else 0.0


def pick(screened: dict[str, Row]) -> list[str]:
    """NEED repositories: in the seeded order of languages, each language's first passing candidate in its seeded
    order; if fewer than NEED languages have one, each language's next passing candidate, in the same order."""
    passing = {lang: [r for r in seeded(list(repos)) if screened[r]["passes"]] for lang, repos in POOL.items()}
    out: list[str] = []
    for turn in range(max(len(v) for v in POOL.values())):
        for lang in seeded(list(POOL)):
            if len(out) < NEED and turn < len(passing[lang]):
                out.append(passing[lang][turn])
    return out


def main(argv: list[str] | None = None) -> int:
    """Screen every repository in the pool, pick, and write the receipt: 0 when NEED were picked, 2 when fewer."""
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    guard = run_guard.start()
    screened: dict[str, Row] = {}
    try:
        for lang in POOL:
            for repo in POOL[lang]:
                r = {**screen(repo), "language": lang}
                if r["passes"]:
                    r |= reviewed(repo)
                    if why := review_why_not(r):
                        r.update(passes=False, why_not=why)
                screened[repo] = r
                print(f"{repo:40} {'passes' if r['passes'] else 'fails: ' + '; '.join(r['why_not'])}", flush=True)
        # Why the measure first registered was replaced, on the pilot's own three: it beside the pilot's measure.
        pilot = {repo: {"sampled": sampled(repo), **reviewed(repo)} for repo in pr.REPOS}
    except pr.GhError as e:
        return pr.refuse(f"{e}; no receipt written (a repository mined whole is kept and not mined again)")
    picked = pick(screened)
    receipt = guard.stamp({
        "issue": 413, "section": "4ca", "step": "screen and pick, amended twice", "made": datetime.now(UTC).isoformat(),
        "usable": len(picked) == NEED, "need": NEED, "seed": SEED, "window": window(),
        "rule": {"permissive": sorted(PERMISSIVE), "min_prs": MIN_PRS, "merged": list(MERGED),
                 "kept_per_pr_over_the_window": KEPT_PER_PR},
        "languages_in_order": seeded(list(POOL)), "screened": screened, "picked": picked,
        "pilot_first_measure_beside_the_window": pilot})
    path = REPO / "evals" / "results" / f"public-repeats-screen-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(f"picked {len(picked)} of {NEED}: {', '.join(picked)}\nreceipt: {path.relative_to(REPO)}")
    return 0 if len(picked) == NEED else 2


if __name__ == "__main__":
    raise SystemExit(main())
