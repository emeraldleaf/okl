#!/usr/bin/env python3
"""How good okl's drift is at its job (REPORT §4ae): replay this repo's own history and re-run
each watched lesson's check where drift was red, and on a sample of commits where it was green.

    PYTHONPATH=$PWD/src python3 evals/drift_replay.py --dry-run   # counts only; runs no check
    PYTHONPATH=$PWD/src python3 evals/drift_replay.py             # writes evals/results/drift-replay-<stamp>.json
    python3 evals/drift_replay.py --judge evals/results/drift-replay-<stamp>.json

The history is the committed snapshot's (okl-drift.json): every commit reachable from --until.
At a commit, drift is red for a lesson when the lesson's governed files differ from the commit
its stamp in that commit's own snapshot was verified at, which is what CI's gate read there. An
event is a snapshot commit that replaced a lesson's stamp: the stamp in its first parent's
snapshot (the check last passed at P) gave way to one verified at V.

Each check runs as `okl verify` runs it (a shell; a pass is exit 0 with the expected text in the
output), in one scratch worktree checked out at the commit under test, with that commit's src
first on PYTHONPATH and no OKL_ or git-location variable set, so no check reaches a real store or
another repository. A verdict counts only when the same check also passes, here and now, at the
commits history says it passed at; one that does not is not reproducible and is counted apart.

The judge (--judge) asks Sonnet through evals/sandbox.ask, in evals/paid_calls.py's loop. Each call's
row, kept in `JUDGE_ROWS`, says what it cost and which model answered; a usage limit stops the run,
and running it again judges only the rest.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import re
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import paid_calls as paid
import run_guard
import sandbox as sb
import whole_input as wi

if TYPE_CHECKING:
    from okl.store import Node, Store

T = TypeVar("T")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
RESULTS = REPO / "evals" / "results"
# The pins the section fixes before any check runs (REPORT §4ae).
UNTIL = "485f0ed"
SEED = 264
SAMPLE = 300
JUDGED = 40
TIMEOUT = 300
# The second judge (step 3), through evals/sandbox.ask: the effort is pinned, and each call's row says what it cost
# and which model answered. Its calls went straight to the CLI until 2026-12-18, at the CLI's default effort, so
# the judge receipts before then say neither. Medium is what every harness that pins an effort uses.
JUDGE_ARGV = ["claude", "-p", "--model", "sonnet", "--output-format", "json", "--restricted", "--strict-mcp-config",
              "--tools", ""]
JUDGE_MODEL, JUDGE_EFFORT, JUDGE_WORKERS, JUDGE_TRIES, JUDGE_STOP_AFTER = "sonnet", "medium", 3, 2, 3
JUDGE_PIN = f"{JUDGE_MODEL}@{JUDGE_EFFORT}"   # the judge each planned call names, and so each row it writes
JUDGE_ROWS = REPO / "evals" / "bench" / "private" / "drift-replay"   # each judged receipt's call rows, kept to resume
# The check as a stamp records it; older stamps end "@ <date>" instead of "on commit <sha>".
CHECK = re.compile(r"`(.*)` exit (\d+), matched '(.*?)' (?:on commit|@)", re.S)
# Checks whose answer comes from outside the commit under test, so a replay would ask today.
OUTSIDE = (("gh ", "reads live GitHub settings"),
           ("evals/preflight.py", "runs the preflight, which reads the lesson store"))


def git(*a: str, repo: Path = REPO) -> str:
    """git's stdout for `a`, run in `repo`."""
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout


def git_ok(*a: str, repo: Path = REPO) -> bool:
    """Whether git `a`, run in `repo`, exits 0."""
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True).returncode == 0


def snapshot(rev: str, repo: Path = REPO) -> dict[str, dict]:
    """The committed snapshot's lessons at `rev`, by id; {} where it has none."""
    try:
        return {r["id"]: r for r in json.loads(git("show", f"{rev}:okl-drift.json", repo=repo)).get("rules", [])}
    except ValueError:
        return {}


def parse_check(verified_by: str | None) -> tuple[str, str] | None:
    """The command and expected text a stamp records, or None when it records neither."""
    m = CHECK.match(verified_by or "")
    return (m.group(1), m.group(3)) if m else None


def outside_commit(cmd: str) -> str:
    """Why a check's answer does not come from the commit under test, or ""."""
    return next((why for token, why in OUTSIDE if token in cmd), "")


def dirty(repo: Path = REPO) -> bool:
    """Whether tracked files differ from HEAD, so a receipt that names HEAD says when its script
    was not HEAD's (local review on #312)."""
    return bool(git("status", "--porcelain", "--untracked-files=no", repo=repo).strip())


def governs(rule: dict) -> list[str]:
    """The path globs a snapshot rule governs."""
    return [g.strip() for g in rule.get("files", "").split(",") if g.strip()]


def differs(a: str, b: str, files: list[str], repo: Path = REPO) -> bool:
    """Whether `files` differ between commits `a` and `b`: drift's test (src/okl/drift.py). No
    files is no change: git with no pathspec would diff the whole tree, and drift skips a rule
    that governs nothing (review on #312)."""
    if not files:
        return False
    return subprocess.run(["git", "-C", str(repo), "diff", "--quiet", a, b, "--", *files],
                          capture_output=True).returncode == 1


def changed_commits(span: str, files: list[str], repo: Path = REPO) -> list[str]:
    """The commits in `span`, oldest first, whose `files` differ from their first parent's. Not
    `git rev-list <span> -- <files>`: its history simplification leaves out a merge whose files
    match one parent, though the merged tree can fail a check that reads other files. The first
    §4ae run used it, and its census missed 563 such merges."""
    out = []
    for x in git("rev-list", "--reverse", span, repo=repo).split():
        parent = git("rev-parse", "--verify", "-q", f"{x}^1", repo=repo).strip()
        if parent and differs(parent, x, files, repo):
            out.append(x)
    return out


@dataclass
class Event:
    """One replaced stamp: the check last passed at `p`, was re-verified at `v`, and the
    snapshot commit `c` recorded it. `touched` are the commits in p..v, oldest first, that
    changed the lesson's governed files: the changes drift reacted to."""
    lesson: str
    p: str
    v: str
    c: str
    kind: str
    cmd: str = ""
    expect: str = ""
    touched: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)   # the paths the gate read across p..v
    outcome: str = ""
    first_fail: str = ""


def events(watched: dict[str, dict], until: str, repo: Path = REPO) -> list[Event]:
    """Every replaced stamp of a watched lesson in the snapshot history reachable from `until`,
    classified; only kind "drift-red" is replayed.

    Each side is read by the snapshot the gate read there, never by the lesson's final paths:
    four watched lessons changed theirs in §4ae's window, three CLI lessons from `cli.py` to
    `cli/` and one widened to a second doc (review on #312). Paths that change between two
    stamps would mean the gate read two sets across one span, which one replay cannot
    reproduce, so that event is set apart; none did in that window."""
    out = []
    shifts: dict[str, list[str]] = {}   # snapshot commits that moved a lesson's paths, no new stamp
    for c in changed_commits(until, ["okl-drift.json"], repo):
        parent = git("rev-parse", "--verify", "-q", f"{c}^1", repo=repo).strip()
        now, before = snapshot(c, repo), snapshot(parent, repo)
        for lid in watched:
            if lid not in now:
                continue
            v, p = now[lid].get("verified_commit"), (before.get(lid) or {}).get("verified_commit")
            if lid in before and v == p:
                if governs(now[lid]) != governs(before[lid]):
                    shifts.setdefault(lid, []).append(c)
                continue
            e = Event(lid, p or "", v or "", c, "")
            e.files = governs(before[lid]) if lid in before else []
            check = parse_check((before.get(lid) or {}).get("verified_by"))
            if lid not in before:
                e.kind = "first stamp"
            elif not e.files:
                e.kind = "no governed paths"
            elif not v or not p:
                e.kind = "no commit recorded"
            elif not git_ok("merge-base", "--is-ancestor", p, v, repo=repo):
                e.kind = "previous stamp not an ancestor"
            elif not differs(p, v, e.files, repo):
                e.kind = "re-verified, governed content unchanged"
            elif differs(v, c, governs(now[lid]), repo):
                e.kind = "verified before its code commit"
            elif check is None:
                e.kind = "check not recorded"
            elif outside_commit(check[0]):
                e.kind = outside_commit(check[0])
            else:
                e.kind = "drift-red"
                e.cmd, e.expect = check
                e.touched = changed_commits(f"{p}..{v}", e.files, repo)
            out.append(e)
    # After every snapshot is read, so a move on any line of history between p and c counts,
    # whatever order rev-list walked the branches in (local review on #312).
    for e in out:
        if e.p and e.kind not in _PATHLESS and any(
                x != e.c and git_ok("merge-base", "--is-ancestor", e.p, x, repo=repo)
                and git_ok("merge-base", "--is-ancestor", x, e.c, repo=repo) for x in shifts.get(e.lesson, ())):
            e.kind, e.cmd, e.expect, e.touched = "governed paths changed between stamps", "", "", []
    return out


# Event kinds decided before any governed path is read.
_PATHLESS = ("first stamp", "no commit recorded", "previous stamp not an ancestor")


@dataclass
class Pair:
    """A lesson at a commit: drift red or green there, by the commit's own snapshot."""
    lesson: str
    x: str
    stamp: str
    red: bool
    cmd: str
    expect: str
    outcome: str = ""


def unusable(stamp: dict) -> str:
    """Why a stamp's check cannot be replayed, or ""."""
    check = parse_check(stamp.get("verified_by"))
    if not stamp.get("verified_commit"):
        return "no commit recorded"
    if check is None:
        return "check not recorded"
    return outside_commit(check[0])


def left_out(stamp: dict | None, x: str, repo: Path = REPO) -> str:
    """Why a lesson at commit `x` is not a pair to replay, given the stamp in x's snapshot; ""
    when it is one."""
    if stamp is None:
        return "not in this commit's snapshot"
    if unusable(stamp):
        return unusable(stamp)
    if not governs(stamp):   # git with no pathspec would read the whole tree (review on #312)
        return "no governed paths"
    if stamp["verified_commit"] == x:
        return "the verified commit itself"
    if not git_ok("merge-base", "--is-ancestor", stamp["verified_commit"], x, repo=repo):
        return "stamp not an ancestor"
    return ""


def pairs(watched: dict[str, dict], until: str, repo: Path = REPO) -> tuple[list[Pair], dict[str, int]]:
    """Every (watched lesson, commit) whose snapshot holds a usable stamp from this history,
    red or green; and the counts of those left out, by reason. Commits before the snapshot
    existed are not counted."""
    out: list[Pair] = []
    left: dict[str, int] = {}
    for x in git("rev-list", until, repo=repo).split():
        snap = snapshot(x, repo)
        if not snap:
            continue
        for lid in watched:
            stamp = snap.get(lid)
            why = left_out(stamp, x, repo)
            check = parse_check((stamp or {}).get("verified_by"))
            if why or stamp is None or check is None:
                left[why] = left.get(why, 0) + 1
                continue
            out.append(Pair(lid, x, stamp["verified_commit"],
                            differs(stamp["verified_commit"], x, governs(stamp), repo), *check))
    return out, left


def git_location_vars() -> set[str]:
    """The variables that point git at a repository; a check must not inherit them."""
    return set(subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True,
                              text=True).stdout.split())


class Replayer:
    """Runs a check at a commit in one scratch worktree; each verdict is cached."""

    def __init__(self, scratch: Path, repo: Path = REPO) -> None:
        self.repo, self.wt = repo, scratch / "replay"
        git("worktree", "add", "-q", "--detach", str(self.wt), "HEAD", repo=repo)
        # No OKL_, git or launching-session variable (#446); git_location_vars() names the git ones
        # this git knows, and clean_env drops every GIT_ variable besides.
        self.env = {k: v for k, v in sb.clean_env(tree=self.wt, OKL_WARM_SOCKET=str(scratch / "no-warm.sock")).items()
                    if k not in git_location_vars()}
        self.cache: dict[tuple[str, str, str], str] = {}
        self.runs = 0

    def verdict(self, commit: str, cmd: str, expect: str) -> str:
        """"pass", "fail" or "timed out", by `okl verify`'s rule."""
        key = (commit, cmd, expect)
        if key not in self.cache:
            git("checkout", "-q", "-f", "--detach", commit, repo=self.wt)
            git("clean", "-fdxq", repo=self.wt)
            self.runs += 1
            try:
                r = subprocess.run(cmd, shell=True, cwd=self.wt, env=self.env, capture_output=True,
                                   text=True, timeout=TIMEOUT)
                out = (r.stdout or "") + (r.stderr or "")
                self.cache[key] = "pass" if r.returncode == 0 and expect in out else "fail"
            except subprocess.TimeoutExpired:
                self.cache[key] = "timed out"
        return self.cache[key]

    def close(self) -> None:
        """Remove the scratch worktree."""
        git("worktree", "remove", "--force", str(self.wt), repo=self.repo)


def replay_event(r: Replayer, e: Event) -> None:
    """needed: the check failed at a commit that changed the governed files; unneeded: it
    passed at every one; not reproducible: it does not pass here at P or V, where it passed."""
    if any(r.verdict(c, e.cmd, e.expect) != "pass" for c in (e.p, e.v)):
        e.outcome = "not reproducible"
        return
    for x in e.touched:
        got = r.verdict(x, e.cmd, e.expect)
        if got != "pass":
            e.outcome, e.first_fail = ("needed" if got == "fail" else "timed out"), x
            return
    e.outcome = "unneeded"


def replay_pair(r: Replayer, q: Pair) -> None:
    """broken or intact at the commit; not reproducible when the check fails at its stamp."""
    if r.verdict(q.stamp, q.cmd, q.expect) != "pass":
        q.outcome = "not reproducible"
        return
    got = r.verdict(q.x, q.cmd, q.expect)
    q.outcome = {"pass": "intact", "fail": "broken"}.get(got, "timed out")


def draw(items: list[T], n: int, key: Callable[[T], str]) -> list[T]:
    """The first `n` of `items` in the order of a seeded hash of each one's key: a sample anyone
    can redraw from the receipt, as evals/bench/assemble_queries.py splits its lessons."""
    return sorted(items, key=lambda i: hashlib.sha256(f"{SEED}:{key(i)}".encode()).hexdigest())[:n]


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    """The 95% Wilson interval for k of n."""
    if n == 0:
        return [0.0, 1.0]
    p, d = k / n, 1 + z * z / n
    c, h = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - h) / d, 4), round((c + h) / d, 4)]


def main_store() -> Path:
    """The main checkout's store. A worktree has none of its own, and the first §4ae run read
    its check log from the worktree's path, so it recorded none."""
    common = git("rev-parse", "--git-common-dir").strip()
    return (REPO / common).resolve().parent / ".okl" / "okl.db"


@contextlib.contextmanager
def store_copy(db: Path) -> Iterator[Store]:
    """The lesson store at `db`, opened from a copy, so nothing this run does can touch it."""
    from okl.store import Store
    with tempfile.TemporaryDirectory() as d:
        copy = Path(d) / "okl.db"
        sb.copy_sqlite(db, copy)   # with its write-ahead log (#446)
        store = Store(f"sqlite:///{copy}")
        try:
            yield store
        finally:
            store.close()   # closing twice does nothing, so a caller's own close is harmless


# The lesson fields a judge reads. Each run records their hash per lesson, and a judge run later
# checks it: given today's text beside the run's code, a judge can call a lesson stale, or a break
# intact, for a change made since (review on #312).
JUDGED_FIELDS = ("title", "symptom", "fix", "body")


def text_sha(node: Node | None) -> str | None:
    """A hash of the fields a judge reads, or None for a lesson the store no longer holds."""
    if node is None:
        return None
    text = json.dumps({f: getattr(node, f) or "" for f in JUDGED_FIELDS}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def as_recorded(nodes: dict[str, Node | None], recorded: dict[str, str | None] | None) -> None:
    """Abort unless each lesson reads as the receipt recorded it."""
    if recorded is None:
        sys.exit("ABORT: this receipt records no lesson hashes, so its lessons cannot be read as "
                 "they were; run it again to judge it")
    # A lesson the store did not hold, then or now, has no text to judge: None matching None is
    # not the lesson read as it was (review on #312).
    missing = sorted(i for i, n in nodes.items() if n is None or recorded.get(i) is None)
    if missing:
        sys.exit(f"ABORT: {len(missing)} lesson(s) missing from the store or the receipt: "
                 + ", ".join(missing[:5]))
    moved = sorted(i for i, n in nodes.items() if text_sha(n) != recorded.get(i))
    if moved:
        sys.exit(f"ABORT: {len(moved)} lesson(s) changed since the receipt was written: "
                 + ", ".join(moved[:5]))


def last_object(text: str, ok: Callable[[dict], bool]) -> dict | None:
    """The last JSON object in `text` that `ok` accepts. A judge may write braces before its
    verdict, and a greedy match from the first brace to the last then reads invalid JSON and
    loses the verdict (review on #312)."""
    dec, found = json.JSONDecoder(), None
    for m in re.finditer(r"\{", text):
        try:
            obj, _end = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and ok(obj):
            found = obj
    return found


def lesson_sha(watched: dict[str, dict], db: Path) -> dict[str, str | None]:
    """Each watched lesson's text hash, as the judge will need it read."""
    if not db.exists():
        return {}
    with store_copy(db) as s:
        return {lid: text_sha(s.get_node(lid)) for lid in watched}


def check_log(watched: dict[str, dict], db: Path) -> dict[str, dict[str, int]]:
    """Each lesson's logged check runs on this machine (okl review R3), passed and failed. A
    failure is a catch that may never have reached a commit."""
    if not db.exists():
        return {}
    with store_copy(db) as s:
        return {lid: {"passed": sum(r.passed for r in s.checks(lid)),
                      "failed": sum(not r.passed for r in s.checks(lid))} for lid in watched}


def summary(evs: list[Event], red: list[Pair], green: list[Pair], n_red: int, n_green: int) -> dict:
    """The rates the section registers, each with its count and Wilson interval."""
    needed = sum(e.outcome == "needed" for e in evs)
    decided = sum(e.outcome in ("needed", "unneeded") for e in evs)
    # A PR's merge replaces main's stamp with the one its branch already recorded, so one
    # verification can be two events. Counted once per (lesson, V), needed if any event was:
    # declared before the corrected run, as §4ae's threat on the unit asks.
    per_v: dict[tuple[str, str], bool] = {}
    for e in evs:
        if e.outcome in ("needed", "unneeded"):
            per_v[(e.lesson, e.v)] = per_v.get((e.lesson, e.v), False) or e.outcome == "needed"
    v_needed = sum(per_v.values())
    br = [q for q in red if q.outcome in ("broken", "intact")]
    bg = [q for q in green if q.outcome in ("broken", "intact")]
    kr, kg = sum(q.outcome == "broken" for q in br), sum(q.outcome == "broken" for q in bg)
    b_red, b_green = (kr / len(br) if br else 0.0), (kg / len(bg) if bg else 0.0)
    broken_red, broken_green = n_red * b_red, n_green * b_green
    return {
        "event_precision": {"needed": needed, "decided": decided,
                            "rate": round(needed / decided, 4) if decided else None,
                            "wilson95": wilson(needed, decided)},
        "verification_precision": {"needed": v_needed, "decided": len(per_v),
                                   "rate": round(v_needed / len(per_v), 4) if per_v else None,
                                   "wilson95": wilson(v_needed, len(per_v))},
        "red_break_rate": {"broken": kr, "decided": len(br), "rate": round(b_red, 4), "wilson95": wilson(kr, len(br))},
        "green_miss_rate": {"broken": kg, "decided": len(bg), "rate": round(b_green, 4), "wilson95": wilson(kg, len(bg))},
        "recall_estimate": (round(broken_red / (broken_red + broken_green), 4)
                            if broken_red + broken_green else None),
        "not_reproducible": {"events": sum(e.outcome == "not reproducible" for e in evs),
                             "pairs": sum(q.outcome == "not reproducible" for q in red + green)},
    }


def main() -> int:
    """Count, and unless --dry-run replay, the events and samples; or judge a receipt."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--until", default=UNTIL)
    ap.add_argument("--store", type=Path, default=main_store(),
                    help="the store whose check log and lesson text are read, from a copy")
    ap.add_argument("--dry-run", action="store_true", help="count events and pairs; run no check")
    ap.add_argument("--judge", metavar="RECEIPT", help="judge a sample of a receipt's events (§4ae step 3)")
    args = ap.parse_args()
    if args.judge:
        return judge(Path(args.judge), args.store)
    until = git("rev-parse", "--verify", "-q", args.until).strip()
    if not until:
        sys.exit(f"ABORT: {args.until} is not a commit here")
    watched = snapshot(until)
    evs = events(watched, until)
    kinds: dict[str, int] = {}
    for e in evs:
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    replayed = [e for e in evs if e.kind == "drift-red"]
    lessons = sorted({e.lesson for e in replayed})
    all_pairs, left = pairs(watched, until)
    red_pool = [q for q in all_pairs if q.red]
    green_pool = [q for q in all_pairs if not q.red]
    red = draw(red_pool, SAMPLE, lambda q: f"{q.lesson}:{q.x}")
    green = draw(green_pool, SAMPLE, lambda q: f"{q.lesson}:{q.x}")
    print(f"until {until[:7]}: {len(watched)} watched lessons, {len(lessons)} with replayable events")
    print("replaced stamps by kind: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    print(f"drift-red events {len(replayed)}, governed-file commits in them {sum(len(e.touched) for e in replayed)}")
    print(f"(lesson, commit) pairs: red {len(red_pool)}, green {len(green_pool)}; left out: "
          + ", ".join(f"{k} {n}" for k, n in sorted(left.items())))
    print(f"sampled: red {len(red)}, green {len(green)} (seed {SEED})")
    if args.dry_run:
        return 0
    guard = run_guard.start()
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="okl-drift-replay-") as d:
        r = Replayer(Path(d))
        try:
            for i, e in enumerate(replayed, 1):
                replay_event(r, e)
                if i % 50 == 0:
                    print(f"  events {i}/{len(replayed)}, {r.runs} check runs", file=sys.stderr)
            for q in red + green:
                replay_pair(r, q)
        finally:
            r.close()
    result = {
        "section": "§4ae", "until": until, "harness_commit": git("rev-parse", "HEAD").strip(), "dirty": dirty(),
        "seed": SEED, "sample": SAMPLE, "timeout_s": TIMEOUT, "check_runs": r.runs,
        "minutes": round((time.time() - started) / 60, 1),
        "watched": sorted(watched), "replayed_lessons": lessons, "kinds": kinds,
        "pairs": {"red": len(red_pool), "green": len(green_pool), "left_out": left},
        "summary": summary(replayed, red, green, len(red_pool), len(green_pool)),
        "by_lesson": {lid: {o: sum(e.lesson == lid and e.outcome == o for e in replayed)
                            for o in ("needed", "unneeded", "not reproducible", "timed out")}
                      for lid in lessons},
        "check_log": check_log(watched, args.store),
        "lesson_sha": lesson_sha(watched, args.store),
        "events": [asdict(e) for e in evs],
        "red_sample": [asdict(q) for q in red], "green_sample": [asdict(q) for q in green],
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"drift-replay-{datetime.now(UTC).strftime('%Y%m%d-%H%M')}.json"
    path.write_text(json.dumps(guard.stamp(result), indent=1) + "\n")
    print(json.dumps(result["summary"], indent=1))
    print(f"receipt: {path.relative_to(REPO)}")
    return 0


JUDGE_PROMPT = """You are judging whether code changes broke a rule a project keeps.

The rule:
  title: {title}
  when it applies: {symptom}
  what to do: {fix}

The changes, commit by commit, to the files the rule governs:
{diff}

Did any of these changes, at any point, make the project break this rule, or make the rule's
advice wrong for the project? Answer with JSON only: {{"broken": true or false, "why": "<one sentence>"}}"""


def judge_ident(call: dict[str, Any]) -> tuple[str, str, str, str, str | None, str]:
    """What makes a judge call one: its event, the judge it asks and the prompt it sends. The event is its lesson
    and the snapshot commit c, not p..v alone: a verification is an event on its branch and again at its merge,
    with the same p..v and the same prompt, and each is judged (13 of run 3's 40 share their p..v with another).
    A row read from another prompt (the diff read through another input, or the lesson as it was then), or
    answered by a judge since changed (another model or effort), answers no call planned today (lesson
    n_473aec369b25)."""
    return call["lesson"], call["c"], call["p"], call["v"], call.get("judge_pin"), call["prompt_sha256"]


def event_paths(e: dict, before_c: dict[str, dict]) -> list[str]:
    """The paths the gate read across p..v, as the event recorded them. A receipt from before events
    recorded them gets them from the snapshot before c, as events() reads them, never from the lesson's
    final paths, which differ for four lessons in §4ae's window (review on #312)."""
    if "files" in e:
        return list(e["files"])
    if e["c"] not in before_c:
        before_c[e["c"]] = snapshot(f"{e['c']}^1")
    return governs(before_c[e["c"]].get(e["lesson"]) or {})


def judge_calls(chosen: list[dict], nodes: dict[str, Node | None]) -> tuple[list[dict[str, Any]], dict[tuple, str]]:
    """Each chosen event's call, with what its prompt left out, and the prompt each sends."""
    calls, prompts, before_c = [], {}, {}
    for e in chosen:
        node = nodes[e["lesson"]]
        paths = event_paths(e, before_c)
        fields = {"title": node.title if node else e["lesson"], "symptom": (node and node.symptom) or "-",
                  "fix": (node and node.fix) or "-"}
        diff, left = wi.history(git("log", "-p", "--reverse", "--format=commit %h %s", f"{e['p']}..{e['v']}", "--",
                                    *paths), wi.room(JUDGE_PROMPT.format(diff="", **fields))) if paths else ("", [])
        prompt = JUDGE_PROMPT.format(diff=diff, **fields)
        # The input goes in the call, so a row a stop writes, which keeps only the call's own fields, says it too.
        call = {"lesson": e["lesson"], "c": e["c"], "p": e["p"], "v": e["v"], "check": e["outcome"], "left_out": left,
                "input": wi.VERSION, "judge_pin": JUDGE_PIN,
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16]}
        calls.append(call)
        prompts[judge_ident(call)] = prompt
    return calls, prompts


def judged(call: dict[str, Any], prompt: str, room: Path) -> dict[str, Any]:
    """One event's call, and its row: the verdict if it gave one, what it cost, and which model answered. A call
    the sandbox calls failed (a time-out, a usage limit, another model) gives no verdict."""
    got = sb.ask(JUDGE_ARGV, prompt, model=JUDGE_MODEL, effort=JUDGE_EFFORT, timeout=TIMEOUT, cwd=room)
    said = {} if got.get("error") else (last_object(got.get("result") or "", lambda o: "broken" in o) or {})
    ok = isinstance(said.get("broken"), bool)
    return {**call, "judge": said["broken"] if ok else None, "why": str(said.get("why", "")), "ok": ok,
            "error": got.get("error") or (None if ok else "no verdict it could read in the reply"),
            "usd": got.get("cost_usd") or 0.0, "models": got.get("models") or [], "effort": got.get("effort"),
            "okl_commit": run_guard.commit()}


def judge(receipt: Path, db: Path) -> int:
    """§4ae step 3: a second judge, not the check, on a seeded sample of the replayed events,
    half needed and half unneeded where there are enough, blind to the check's verdict.

    Its calls run in evals/paid_calls.py's loop, from an empty directory: in the checkout, a session reads its
    git status (the branch, the last commit subjects, untracked file names), and the judge must see only the
    lesson and the diffs. A call with no verdict gets one more try, and one still without is no verdict while the
    rest still count (review on #312), but the run is not usable until every event has one: an agreement over
    the events that happened to answer is not the sample's (lesson qz_judge_crash). A usage limit stops the run
    with no receipt; run it again to judge the rest. 0 with a usable receipt written, 2 when it stopped or an
    event has no verdict; a judge unlike an earlier run's on the same receipt is said, and kept in the receipt."""
    receipt = receipt.resolve()
    data = json.loads(receipt.read_text())
    evs = [e for e in data["events"] if e["outcome"] in ("needed", "unneeded")]
    def key(e: dict) -> str:
        return f"{e['lesson']}:{e['p']}:{e['v']}"
    need = draw([e for e in evs if e["outcome"] == "needed"], JUDGED // 2, key)
    unneed = draw([e for e in evs if e["outcome"] == "unneeded"], JUDGED - len(need), key)
    chosen = draw(need + unneed, JUDGED, key)
    with store_copy(db) as s:
        nodes = {e["lesson"]: s.get_node(e["lesson"]) for e in chosen}
    as_recorded(nodes, data.get("lesson_sha"))
    guard = run_guard.start()
    calls, prompts = judge_calls(chosen, nodes)
    rows_path = JUDGE_ROWS / f"{receipt.stem}-judge.jsonl"
    if paid.left(calls, rows_path, judge_ident, JUDGE_TRIES):
        wi.same_input(paid.lines(rows_path), rows_path)
    with sb.empty_room() as room:
        for _ in range(JUDGE_TRIES):   # paid_calls makes each call once a pass: a call with no verdict tries again here
            code = paid.run(calls, lambda c: judged(c, prompts[judge_ident(c)], room), rows_path, judge_ident,
                            workers=JUDGE_WORKERS, tries=JUDGE_TRIES, stop_after=JUDGE_STOP_AFTER,
                            say=lambda s: print(s, file=sys.stderr, flush=True))
            if code or not paid.left(calls, rows_path, judge_ident, JUDGE_TRIES):
                break
    if code:
        print(f"stopped before every event was judged, and no receipt is written: run it again to judge the rest "
              f"({rows_path.relative_to(REPO) if rows_path.is_relative_to(REPO) else rows_path})", file=sys.stderr)
        return code
    want = {judge_ident(c) for c in calls}
    mine = [r for r in paid.lines(rows_path) if judge_ident(r) in want]
    got = {judge_ident(r): r for r in paid.answered(rows_path) if judge_ident(r) in want}
    out = []
    for c in calls:
        r = got.get(judge_ident(c), {})
        out.append({"lesson": c["lesson"], "p": c["p"], "v": c["v"], "check": c["check"], "judge": r.get("judge"),
                    "why": r.get("why", ""), "left_out": c["left_out"], "models": r.get("models"),
                    "okl_commit": r.get("okl_commit")})
    agree = sum((o["judge"] is True) == (o["check"] == "needed") for o in out if o["judge"] is not None)
    answered = sum(o["judge"] is not None for o in out)
    usable = answered == len(out)
    this_judge = shlex.join(sb.with_effort(JUDGE_ARGV, JUDGE_EFFORT))
    # Runs on one receipt form a series: say when this judge is not the one an earlier run used, as the first
    # two (at the CLI's default effort, unrecorded) are not (lesson n_473aec369b25).
    earlier = sorted(receipt.parent.glob(f"{receipt.stem}-judge*.json"))
    differs = {p.name: j for p in earlier if (j := json.loads(p.read_text()).get("judge")) != this_judge}
    if differs:
        print(f"this judge is not the one {', '.join(differs)} used: compare its agreement with theirs only as a "
              f"change of judge", file=sys.stderr)
    path, n = receipt.with_name(receipt.stem + "-judge.json"), 2
    while path.exists():   # a judge run never overwrites an earlier one's receipt
        path, n = receipt.with_name(f"{receipt.stem}-judge-{n}.json"), n + 1
    result = {"receipt": receipt.name, "code": git("rev-parse", "--short=12", "HEAD").strip(), "dirty": dirty(),
              "usable": usable, "judge_differs_from": differs, "judge": this_judge, "effort": JUDGE_EFFORT,
              "models": sorted({m for r in mine for m in r.get("models") or []}), "read_through": wi.VERSION,
              "api_priced_usd": round(sum(r.get("usd") or 0.0 for r in mine), 2),
              "events_with_no_verdict": len(out) - answered,
              "tries_with_no_answer": sum(bool(r.get("unanswered")) for r in mine),
              "agree": agree, "answered": answered, "wilson95": wilson(agree, answered), "judged": out}
    path.write_text(json.dumps(guard.stamp(result), indent=1) + "\n")
    if not usable:
        # Said before any figure (lesson qz_judge_crash): run it again to give each its try.
        print(f"RESULTS NOT USABLE: {len(out) - answered} of {len(out)} events have no verdict", file=sys.stderr)
    print(f"{answered} of {len(out)} events judged; the judge agrees with the check on {agree} of them; "
          f"receipt: {path.relative_to(REPO)}")
    # The stamp also marks a run whose checkout moved not usable: the exit says what the receipt says, where the
    # count of verdicts alone gave 0 beside a receipt marked not usable (the CodeRabbit sweep before 0.24.1).
    return 0 if result["usable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
