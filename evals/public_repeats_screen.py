#!/usr/bin/env python3
"""#413's next repositories, chosen by a rule fixed before any was sized (REPORT §4ca). §4by's reading at three
earlier comments shown needs 13 repositories, and the pilot mined three, so this picks ten more.

The pool is a fixed list, three repositories for each of twelve languages the pilot has none of, written down before
any was looked up. Each is screened against #413's sources rule and against the pilot's size, so §4by's cost and yield
a repository carry over. Then one repository is taken for each language, in an order drawn from a seed: neither the
languages' order nor a language's candidates' order is the agent's.

    python3 evals/public_repeats_screen.py              # screen the whole pool and pick; a receipt, names and counts

It reads GitHub through gh (read-only) and calls no model. The sample's comments are read and thrown away: the
receipt holds counts and public repository names only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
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
# The pilot's size, so §4by's cost and yield a repository carry over: its three merged 579, 1,496 and 754 pull
# requests in the window (§4bx), so a repository merged 500 to 1,500.
MERGED = (500, 1_500)
# Human inline review: of the SAMPLE pull requests merged in the window most recently created, the review threads the
# dry run keeps (a person's first comment on another person's pull request that asks for something, pr.clean), at
# least KEPT_PER_PR a pull request. The pilot kept 0.98 to 1.79 over its year (§4bx); this is half its lowest.
SAMPLE, KEPT_PER_PR = pr.PAGE, 0.5     # one page of the dry run's own search
COUNT = "query($q:String!){search(query:$q,type:ISSUE,first:1){issueCount}}"


def seeded(names: list[str]) -> list[str]:
    """`names` in an order drawn from SEED alone: the same on every run, and nobody's preference."""
    return sorted(names, key=lambda n: hashlib.sha256(f"{SEED}:{n}".encode()).hexdigest())


def count(q: str) -> int:
    """How many issues or pull requests GitHub's search finds for `q`."""
    return int(pr.graphql(COUNT, q=q)["search"]["issueCount"])


def window() -> str:
    """The pilot's window, as a search qualifier: created from SINCE to the day before UNTIL."""
    return f"created:{pr.SINCE}..{pr.UNTIL - timedelta(days=1)}"


def screen(repo: str) -> Row:
    """What #413's rule and the pilot's size ask of `repo`, each answer kept, and whether it passes and why not."""
    why = pr.unknown(repo)
    if why:
        return {"repo": repo, "passes": False, "why_not": [why]}
    info = json.loads(pr.gh(["api", f"repos/{repo}", "--jq", "{fork, archived, licence: .license.spdx_id}"]))
    prs = count(f"repo:{repo} is:pr")
    merged = count(f"repo:{repo} is:pr is:merged {window()}")
    sample = pr.graphql(pr.SEARCH, q=f"repo:{repo} is:pr is:merged {window()} sort:created-desc")["search"]
    got = [{**{k: v for k, v in p.items() if k != "reviewThreads"}, "threads": p["reviewThreads"]["nodes"]}
           for p in sample["nodes"] if p]
    kept, _ = pr.clean({"repo": repo, "prs": got})
    per_pr = round(len(kept) / len(got), 2) if got else 0.0
    why_not = [w for w, bad in (
        ("a fork", info["fork"]), ("archived", info["archived"]),
        (f"licence {info['licence']} is not permissive", info["licence"] not in PERMISSIVE),
        (f"{prs} pull requests, under {MIN_PRS}", prs < MIN_PRS),
        (f"{merged} merged in the window, outside {MERGED[0]} to {MERGED[1]}", not MERGED[0] <= merged <= MERGED[1]),
        (f"{per_pr} review threads kept a pull request, under {KEPT_PER_PR}", per_pr < KEPT_PER_PR)) if bad]
    return {"repo": repo, **info, "prs": prs, "merged_in_window": merged, "sample": len(got), "sample_kept": len(kept),
            "kept_per_pr": per_pr, "passes": not why_not, "why_not": why_not}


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
    for lang in POOL:
        for repo in POOL[lang]:
            try:
                screened[repo] = {**screen(repo), "language": lang}
            except pr.GhError as e:
                return pr.refuse(f"{repo}: {e}; no receipt written")
            r = screened[repo]
            print(f"{repo:40} {'passes' if r['passes'] else 'fails: ' + '; '.join(r['why_not'])}", flush=True)
    picked = pick(screened)
    receipt = guard.stamp({
        "issue": 413, "section": "4ca", "step": "screen and pick", "made": datetime.now(UTC).isoformat(),
        "usable": len(picked) == NEED, "need": NEED, "seed": SEED, "window": window(),
        "rule": {"permissive": sorted(PERMISSIVE), "min_prs": MIN_PRS, "merged": list(MERGED), "sample": SAMPLE,
                 "kept_per_pr": KEPT_PER_PR},
        "languages_in_order": seeded(list(POOL)), "screened": screened, "picked": picked})
    path = REPO / "evals" / "results" / f"public-repeats-screen-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(f"picked {len(picked)} of {NEED}: {', '.join(picked)}\nreceipt: {path.relative_to(REPO)}")
    return 0 if len(picked) == NEED else 2


if __name__ == "__main__":
    raise SystemExit(main())
