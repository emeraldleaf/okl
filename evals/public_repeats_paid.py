#!/usr/bin/env python3
"""#413's pilot, the paid first stage: a filter on every comment the dry run keeps, then a judge on each later
comment that passed it, shown the earlier comments most like it that passed it too. Pre-registered in REPORT §4by,
and run again under §4bz (more shown) and §4ca (more repositories).

The filter (Haiku) asks whether a comment requests a change for a reason that could hold for other changes, and
writes that reason as one line: the lesson a review's pick would list. The judge (Opus) asks whether a later comment
requests the same change for the same reason as one of the earlier comments it is shown. An accepted pair is a lesson
(the earlier comment) and a label (the later change broke it). No person and no second model checks the pairs: the
judge can accept a false pair and miss a real one, so the count bounds nothing and every figure read from it is a
candidate (docs/EVALUATION.md item 7). The review under
test runs on Sonnet in the stage after this one, so neither step does: a judge must not grade its own model
(qz_judge_self).

    python3 evals/public_repeats_paid.py price [repos ...] [--shown N]  # three calls of each kind (a rerun: its judge's)
    python3 evals/public_repeats_paid.py filter [repos ...] [--limit N]
    python3 evals/public_repeats_paid.py judge [repos ...] [--limit N] [--shown N]   # refused until the filter is answered
    python3 evals/public_repeats_paid.py score [repos ...] [--receipt] [--shown N]

The repositories default to the pilot's three. Give any flag after them: the parser refuses one placed before them
(§4ca's run script did, and both its scores were run again by hand).

--shown is how many earlier comments each judge call is shown. On the pilot's three repositories, 3 is §4by's run and
10 is §4bz's rerun of the judge on the same filter answers. On the seven the screen picked (pr.MORE), alone or scored
with the three, 3 is §4ca's run, and no other number runs. Each number has its own rows, pairs and receipt.

The rows stay in evals/bench/private/public-repeats/ (they quote reviewers' words); a receipt holds counts only.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import random
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "evals"))
import lesson_review as lr  # noqa: E402
import paid_calls as paid  # noqa: E402
import public_repeats as pr  # noqa: E402
import run_guard  # noqa: E402
import sandbox as sb  # noqa: E402
import whole_input as wi  # noqa: E402

Row = dict[str, Any]
# The models §4by's and §4bz's rows were answered by, named exactly. They were asked as `haiku` and `opus`, and an alias
# can name a newer model between two sittings: §4ca's run spans usage-limit stops, and the score's one-model rule
# would then void its receipt after the money was spent (§4ca's independent read). Named exactly, sandbox.ask fails
# any call another model answers.
FILTER_MODEL, JUDGE_MODEL = "claude-haiku-5-5", "claude-opus-5-5"
REVIEW_MODEL = lr.MODEL     # the review's pick and check, in the stage after this one: neither step may run on it
EFFORT, WORKERS, TIMEOUT, STOP_AFTER_EMPTY = "medium", 3, 600, 3
TRIES = 2                   # a call with no answer it can read is run again once, and no more (evals/paid_calls.py)
SHOWN = 3                   # earlier comments a judge call is shown in §4by (the user's choice, 2026-12-20)
# Each number shown that a pre-registration names, and its section. §4by's three left out 136,970 candidates (an
# earlier comment that passed the filter, counted once for each later comment it could have been shown to), and its
# yeses had not stopped at rank 3 (44, 18, 15), so §4bz shows ten (the user's choice, #413).
RUNS = {SHOWN: "4by", 10: "4bz"}
PER_LESSON = 3              # #413: at most three pairs a lesson, the earliest three later comments
TARGET_PAIRS, TARGET_LESSONS, TARGET_REPOS = 300, 100, 8     # #413's set
MOST_UNANSWERED = 0.01      # past this share of a step's calls with no answer after their tries, not usable
BANDS = (0.2, 0.4)          # word-score bands the judge's acceptances are counted in (docs/EVALUATION.md item 7)
GO_REPOS, COSTLY_REPOS = 12, 30                             # the bands of REPORT §4by's reading
PRICE_CALLS, PRICE_SEED = 3, 413
# Each call's prompt quotes reviewers, so no session is kept on disk: sandbox.ask keeps none unless asked to.
ARGV = ["claude", "-p", "--model", "{model}", "--output-format", "json", "--restricted", "--strict-mcp-config",
        "--tools", ""]
FILTER_OUT = pr.PRIVATE / "filter.jsonl"
JUDGE_OUT = pr.PRIVATE / "judge.jsonl"
PRICE_OUT = pr.PRIVATE / "price.jsonl"
PAIRS_OUT = pr.PRIVATE / "pairs-judged.json"


def section(repos: list[str], shown: int) -> str | None:
    """The pre-registration a run's repositories and number shown fall under, or None: §4by and §4bz ran on the
    pilot's three; §4ca runs §4by's number shown on the seven the screen picked (pr.MORE), and scores them with the
    three."""
    if set(repos) <= set(pr.REPOS):
        return RUNS[shown]
    if shown == SHOWN and set(repos) <= set(pr.REPOS) | set(pr.MORE):
        return "4ca"
    return None


def judge_out(shown: int) -> Path:
    """The judge's rows for a number shown: §4by's file for SHOWN, one of its own for any other, so a rerun's rows
    never mix with the run it is compared with."""
    return JUDGE_OUT if shown == SHOWN else JUDGE_OUT.with_name(f"judge-shown-{shown}.jsonl")


def suffix(shown: int) -> str:
    """What a receipt's name adds for a number shown other than §4by's."""
    return "" if shown == SHOWN else f"-shown-{shown}"


def pairs_out(shown: int) -> Path:
    """The accepted pairs for a number shown, kept apart as the rows are."""
    return PAIRS_OUT if shown == SHOWN else PAIRS_OUT.with_name(f"pairs-judged-shown-{shown}.json")


def sha(text: str) -> str:
    """A prompt's hash, as a row records it."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def kept(repo: str) -> list[Row]:
    """The comments the dry run keeps for `repo`, from what `mine` wrote."""
    return pr.clean(json.loads(pr.mined_file(repo).read_text()))[0]


def ident(c: Row) -> tuple[str, str]:
    """What makes a call one: its kind and the comment it reads (a later comment, for the judge)."""
    return c["kind"], c["url"]


def bound(c: Row) -> tuple[str, str, str | None]:
    """A call and the prompt it reads: an answer answers a planned call only when the two prompts are the same."""
    return (*ident(c), c.get("prompt_sha256"))


def saved(out: Path) -> list[Row]:
    """Every row written, with an answer stamped when the commit could not be read read as a try used: it was paid
    for and counts in the cost, but cannot say what code it ran (#479)."""
    return [r if r.get("okl_commit") or r.get("unanswered") or r.get("stopped") else {**r, "unanswered": True}
            for r in paid.lines(out)]


def counted(out: Path, plan: list[Row]) -> tuple[dict[tuple[str, str], Row], int]:
    """The answer to each planned call read from the prompt it sends today, one a call; and how many answers in the
    file were left out, for a prompt since changed or a call no longer planned."""
    want = {bound(c) for c in plan}
    got: dict[tuple[str, str], Row] = {}
    left_out = 0
    for r in paid.answered(out, saved):
        if bound(r) in want and ident(r) not in got:
            got[ident(r)] = r
        else:
            left_out += 1
    return got, left_out


def settled(out: Path, plan: list[Row]) -> tuple[dict[tuple[str, str], Row], list[Row], list[Row]]:
    """Each planned call's answer to today's prompt; the calls that used every try with no answer it could read
    (REPORT §4by: a filter call so is not passed, a judge call so is no pair, and both are counted); and the calls
    with a try still left, which settle nothing yet."""
    got, _ = counted(out, plan)
    waiting = paid.left(plan, out, bound, TRIES, saved)
    pending = {ident(c) for c in waiting}
    return got, [c for c in plan if ident(c) not in got and ident(c) not in pending], waiting


def filter_plan(repos: list[str]) -> tuple[list[Row], dict[tuple[str, str], str]]:
    """Every filter call, one for each kept comment, and the prompt each sends."""
    calls, prompts = [], {}
    for repo in repos:
        for c in kept(repo):
            text = pr.filter_prompt(c)
            call = {"kind": "filter", "repo": repo, "url": c["url"], "prompt_sha256": sha(text)}
            calls.append(call)
            prompts[ident(call)] = text
    return calls, prompts


def judge_plan(repos: list[str], passed: set[str] | None, shown: int | None = None) -> tuple[
        list[Row], dict[tuple[str, str], str], dict[str, dict[str, int]]]:
    """Every judge call: each later comment that was addressed and that the filter passed, shown the `shown` (SHOWN
    when None) earlier comments most like it that the filter passed too; the prompt each sends; and, by repository,
    how many later comments were addressed, how many of them passed, how many of those had an earlier comment to be
    shown, and how many earlier comments that passed the judge was shown and how many it was not.

    Earlier comments are ranked as the dry run ranks them, with word weights over every kept comment, so the
    filter's answers move no weight, and those that did not pass are skipped. They are shown in an order drawn for
    each later comment from its own link, and each keeps its rank and score: shown best first, the place the judge
    picked could not be told from the rank (the independent read of §4by). `passed` None passes every comment: the
    dry run's plan, which the price check reads before any filter answer exists."""
    k = SHOWN if shown is None else shown
    calls, prompts, counts = [], {}, {}
    for repo in repos:
        cs = kept(repo)

        def ok(c: Row) -> bool:
            return passed is None or c["url"] in passed
        n = collections.Counter[str]()
        for p in pr.candidates(cs, k=len(cs)):
            later = cs[p["later"]]
            n["later_addressed"] += 1
            if not ok(later):
                continue
            n["later_passed"] += 1
            fits = [e for e in p["earlier"] if ok(cs[e["at"]])]
            top = fits[:k]
            if not top:
                continue
            n["judged"] += 1
            n["candidates_shown"] += len(top)
            n["candidates_left_out"] += len(fits) - len(top)    # said, not dropped (no-arbitrary-cap-on-decision-data)
            ranked = [{**e, "rank": r} for r, e in enumerate(top, 1)]
            random.Random(sha(later["url"])).shuffle(ranked)   # noqa: S311 - a seeded order, reproducible on purpose
            text = pr.judge_prompt(later, [cs[e["at"]] for e in ranked])
            call = {"kind": "judge", "repo": repo, "url": later["url"], "at": later["at"],
                    "shown": [cs[e["at"]]["url"] for e in ranked], "by": [e["by"] for e in ranked],
                    "rank": [e["rank"] for e in ranked], "score": [e["score"] for e in ranked],
                    "prompt_sha256": sha(text)}
            calls.append(call)
            prompts[ident(call)] = text
        counts[repo] = {f: n[f] for f in ("later_addressed", "later_passed", "judged", "candidates_shown",
                                          "candidates_left_out")}
    return calls, prompts, counts


def last_object(text: str, key: str) -> dict[str, Any] | None:
    """The last JSON object in `text` that carries `key`."""
    decoder, found = json.JSONDecoder(), None
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = decoder.raw_decode(text, i)
            except ValueError:
                continue
            if isinstance(obj, dict) and key in obj:
                found = obj
    return found


def read_filter(reply: str) -> tuple[bool | None, str]:
    """The filter's answer: whether the comment holds a lesson, and its one line. None when it cannot be read, a
    lesson with no line included: the line is what the review's pick would list."""
    obj = last_object(reply, "lesson")
    if obj is None or not isinstance(obj["lesson"], bool):
        return None, ""
    line = obj.get("line") if isinstance(obj.get("line"), str) else ""
    line = " ".join(line.split())
    if obj["lesson"] and not line:
        return None, ""
    return obj["lesson"], line if obj["lesson"] else ""


def read_judge(reply: str, shown: int) -> tuple[int | str | None, str]:
    """The judge's answer: which earlier comment the later one repeats, 1 to `shown`, or "none" or "unsure"; None when
    it cannot be read. Unsure counts against the pair (docs/EVALUATION.md item 7)."""
    obj = last_object(reply, "same")
    if obj is None:
        return None, ""
    v, why = obj["same"], obj.get("why") if isinstance(obj.get("why"), str) else ""
    if isinstance(v, str) and v.strip().lower() in ("none", "unsure"):
        return v.strip().lower(), why
    number = (v if isinstance(v, int) and not isinstance(v, bool)
              else int(v) if isinstance(v, str) and v.strip().isdecimal() else None)
    return (number, why) if number is not None and 1 <= number <= shown else (None, "")


def one(call: Row, text: str, room: Path) -> Row:
    """One call, and its row: the filter's lesson and line, or the judge's choice."""
    model = FILTER_MODEL if call["kind"] == "filter" else JUDGE_MODEL
    argv = [a.replace("{model}", model) for a in ARGV]
    commit = run_guard.commit()   # before the call, so the row names the code its prompt came from
    got = sb.ask(argv, text, model=model, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    reply = got.get("result") or ""
    row = {**call, "model": model, "effort": EFFORT, "prompt_sha256": sha(text), "chars": len(text),
           "models": got.get("models"), "usd": got.get("cost_usd") or 0.0, "error": got.get("error"),
           "okl_commit": commit, "input_tokens": got.get("input_tokens"), "context_window": got.get("context_window"),
           "output_tokens": got.get("output_tokens"), "said": reply[-400:]}
    if call["kind"] == "filter":
        lesson, line = read_filter(reply)
        row.update(lesson=lesson, line=line, ok=lesson is not None)
    else:
        same, why = read_judge(reply, len(call["shown"]))
        row.update(same=same, why=why, ok=same is not None)
    return row


def refuse(why: str) -> int:
    """Exit 2 with the reason on stderr: nothing was called."""
    print(f"public_repeats_paid: {why}", file=sys.stderr)
    return 2


def blocked(plan: list[Row], prompts: dict[tuple[str, str], str]) -> str | None:
    """Why a plan must not be sent, or None: a step on the review's model, two calls that are one, a prompt past the
    room, or code no row could name: a commit that cannot be read (#479), or one with uncommitted changes, whose
    answers the score would not count."""
    if REVIEW_MODEL in (FILTER_MODEL, JUDGE_MODEL):
        return f"a step runs on {REVIEW_MODEL}, the review's model: it must not grade its own (qz_judge_self)"
    if len({ident(c) for c in plan}) != len(plan):
        return "two planned calls read the same comment"
    long = [c["url"] for c in plan if len(prompts[ident(c)]) > wi.ROOM]
    if long:
        return f"{len(long)} prompts are longer than the room ({long[:2]})"
    commit = run_guard.commit()
    if not commit:
        return "the commit this code runs at cannot be read, so no row could say what it ran (#479)"
    if "dirty" in commit:
        return f"the code has uncommitted changes ({commit}): commit first, or the score counts no answer"
    return None


def send(plan: list[Row], prompts: dict[tuple[str, str], str], out: Path, limit: int | None,
         say: Callable[[str], None] = print) -> int:
    """Every planned call with no answer to today's prompt and a try left, in evals/paid_calls.py's loop, each run
    outside the checkout; refused, with nothing called, when the plan is `blocked`."""
    why = blocked(plan, prompts)
    if why:
        return refuse(f"{why}; no call made")
    commit = run_guard.commit()
    # paid_calls writes a call that raised from its planned fields alone: with the commit among them, its row is a
    # try used and not one from before rows had one.
    stamped = [{**c, "okl_commit": commit} for c in plan]
    # paid_calls gives a call that failed its try its next one only in a later run: run again, while a call has a
    # try left, so one run settles every call it can (the independent read of §4by: `filter` exited 0 with a call
    # still unsettled).
    code = 0
    with tempfile.TemporaryDirectory(prefix="okl-413-") as room:
        for _ in range(TRIES if limit is None else 1):
            code = paid.run(stamped, lambda c: one(c, prompts[ident(c)], Path(room)), out, bound, workers=WORKERS,
                            tries=TRIES, stop_after=STOP_AFTER_EMPTY, limit=limit, say=say, read=saved)
            if code or not paid.left(stamped, out, bound, TRIES, saved):
                break
    return code


def filter_passed(repos: list[str]) -> tuple[set[str] | None, str]:
    """The comments the filter passed, once every filter call is settled: answered to today's prompt, or out of
    tries, and then not passed. Else None and why."""
    plan, _ = filter_plan(repos)
    got, _, waiting = settled(FILTER_OUT, plan)
    if waiting:
        return None, f"{len(waiting)} of {len(plan)} filter calls have no answer to today's prompt and a try left"
    return {r["url"] for r in got.values() if r["lesson"]}, ""


def run(kind: str, repos: list[str], limit: int | None, shown: int | None = None) -> int:
    """The filter's calls, or the judge's once the filter is done, each shown `shown` earlier comments."""
    k = SHOWN if shown is None else shown
    if kind == "filter":
        plan, prompts = filter_plan(repos)
        return send(plan, prompts, FILTER_OUT, limit, lambda s: print(s, flush=True))
    passed, why = filter_passed(repos)
    if passed is None:
        return refuse(f"{why}: the judge's calls depend on every filter answer; run `filter` first")
    plan, prompts, _ = judge_plan(repos, passed, k)
    return send(plan, prompts, judge_out(k), limit, lambda s: print(s, flush=True))


def per_call(rows: list[Row], n: int, chars: int) -> dict[str, Any]:
    """What the price check's answered calls of one kind cost, and two estimates for `n` calls of `chars` characters
    in all: their mean cost a call, and their cost a character. The larger is the estimate: the first misses size,
    the second the cost every call pays whatever its size."""
    usd = [r["usd"] for r in rows]
    if not usd:
        return {"answered": 0}
    by_call = sum(usd) / len(usd) * n
    by_char = sum(usd) / sum(r["chars"] for r in rows) * chars
    return {"answered": len(usd), "usd": [round(u, 4) for u in usd], "chars": [r["chars"] for r in rows],
            "output_tokens": [sum(v or 0 for v in (r.get("output_tokens") or {}).values()) for r in rows],
            "planned_calls": n, "planned_chars": chars, "by_call": round(by_call, 2), "by_char": round(by_char, 2),
            "estimate": round(max(by_call, by_char), 2)}


def price(repos: list[str], shown: int | None = None) -> int:
    """Three filter calls and three judge calls drawn at random (a fixed seed), into a file of their own that no
    run reads, and a receipt of what they cost and what the whole stage would at that rate. The judge's are drawn
    from the dry run's plan, every comment passing: no filter answer exists yet, so its count is an upper bound.
    A rerun with another number shown prices its judge alone, on the calls it will make: the filter has run."""
    k = SHOWN if shown is None else shown
    guard = run_guard.start()
    rng = random.Random(PRICE_SEED)   # noqa: S311 - a seeded draw, reproducible on purpose
    if k == SHOWN:
        fplan, fprompts = filter_plan(repos)
        jplan, jprompts, _ = judge_plan(repos, None)
        steps = [("filter", fplan), ("judge", jplan)]
    else:
        passed, unsettled = filter_passed(repos)
        if passed is None:
            return refuse(f"{unsettled}: a rerun prices the judge on the filter's answers; no call made")
        fprompts = {}
        jplan, jprompts, _ = judge_plan(repos, passed, k)
        steps = [("judge", jplan)]
    picks = [c for _, plan in steps for c in rng.sample(plan, min(PRICE_CALLS, len(plan)))]
    prompts = {**fprompts, **jprompts}
    why = blocked(picks, prompts)
    if why:
        return refuse(f"{why}; no call made, no receipt written")
    code = send(picks, prompts, PRICE_OUT, None, lambda s: print(s, flush=True))
    got, _ = counted(PRICE_OUT, picks)
    rows = [got[ident(c)] for c in picks if ident(c) in got]
    kinds = {kind: per_call([r for r in rows if r["kind"] == kind], len(plan),
                            sum(len(prompts[ident(c)]) for c in plan)) for kind, plan in steps}
    receipt = guard.stamp({
        "issue": 413, "section": section(repos, k), "step": "price check", "made": datetime.now(UTC).isoformat(),
        "usable": len(rows) == len(picks), "repos": repos, "effort": EFFORT,
        "asked": {"filter": FILTER_MODEL, "judge": JUDGE_MODEL}, "shown": k,
        "models": sorted({m for r in rows for m in r.get("models") or []}),
        "run_commits": sorted({r["okl_commit"] for r in rows}), "calls": len(picks), "answered": len(rows),
        "api_priced_usd": paid.cost(PRICE_OUT, picks, bound, saved), **kinds,
        "stage_a_estimate_usd": round(sum(v.get("estimate", 0) for v in kinds.values()), 2)})
    path = REPO / "evals" / "results" / f"public-repeats-price{suffix(k)}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(receipt, indent=1) + "\n")
    print(json.dumps({k: {f: v.get(f) for f in ("answered", "usd", "estimate")} for k, v in kinds.items()}, indent=1))
    print(f"receipt: {path.relative_to(REPO)}")
    return code or (0 if receipt.get("usable") is not False else 2)


def rooted(accepted: list[Row]) -> list[Row]:
    """Each accepted pair with its lesson: the comment that first made the point. A later comment the judge paired
    can be the earlier one of another pair, and #413 dates a lesson from when it was first said; counted by the
    comment each pair names, one point said three times made two lessons, each with a cap of its own (the
    independent read of §4by: 323 of 910 judge calls show such a comment)."""
    repeats = {a["later"]: a["earlier"] for a in accepted}

    def first(url: str) -> str:
        seen = {url}
        while url in repeats and repeats[url] not in seen:   # earlier is always older, so no loop; held anyway
            url = repeats[url]
            seen.add(url)
        return url
    return [{**a, "lesson": first(a["earlier"])} for a in accepted]


def capped(accepted: list[Row]) -> list[Row]:
    """The accepted pairs, at most PER_LESSON a lesson (see `rooted`): each lesson's earliest later comments, by when
    they were left."""
    per, out = collections.Counter[str](), []
    for a in sorted(rooted(accepted), key=lambda a: (a["later_at"], a["later"])):
        if per[a["lesson"]] < PER_LESSON:
            per[a["lesson"]] += 1
            out.append(a)
    return out


def band(score: float | None) -> str:
    """The word-score band a shown comment falls in: by link (no score), or below, between or above BANDS."""
    if score is None:
        return "link"
    low, high = BANDS
    return f"under {low}" if score < low else f"{low} to {high}" if score < high else f"{high} or more"


def reading(pairs: int, lessons: int, repos: int, usd: float) -> dict[str, Any]:
    """REPORT §4by's reading. #413's set needs TARGET_PAIRS pairs and TARGET_LESSONS lessons over TARGET_REPOS
    repositories at least. At this run's yield a repository, the repositories that takes, what this stage would cost
    over them at this run's cost a repository, and the band: go (GO_REPOS or fewer), costly (COSTLY_REPOS or fewer),
    stop (more, or no pair). A candidate: no pair the judge accepted or turned down was checked."""
    need = [TARGET_REPOS] + [math.ceil(want * repos / got) if got else math.inf
                             for got, want in ((pairs, TARGET_PAIRS), (lessons, TARGET_LESSONS))]
    r = max(need)
    band = "go" if r <= GO_REPOS else "costly" if r <= COSTLY_REPOS else "stop"
    return {"pairs_per_repo": round(pairs / repos, 1), "lessons_per_repo": round(lessons / repos, 1),
            "repos_needed": None if math.isinf(r) else r,
            "stage_a_usd_over_them": None if math.isinf(r) else round(usd / repos * r, 2), "band": band}


def accepted_pairs(jplan: list[Row], jgot: dict[tuple[str, str], Row]) -> list[Row]:
    """Each pair the judge accepted, with the place, rank and score of the earlier comment it named."""
    out = []
    for c in jplan:
        r = jgot.get(ident(c))
        if r and isinstance(r["same"], int):
            i = r["same"] - 1
            out.append({"repo": c["repo"], "later": c["url"], "later_at": c["at"], "earlier": c["shown"][i],
                        "by": c["by"][i], "position": r["same"], "rank": c["rank"][i], "score": c["score"][i]})
    return out


COMPARED = ("same_pair", "other_earlier_within", "other_earlier_past", "only_4by", "only_now_within",
            "only_now_past", "no_pair_in_both")


def compare(base_plan: list[Row], base_got: dict[tuple[str, str], Row], plan: list[Row],
            got: dict[tuple[str, str], Row]) -> dict[str, int]:
    """A rerun's answers beside §4by's, on the later comments both answered: a call with no answer in either run is
    counted apart, never as a turned-down pair. Each such comment is one of COMPARED: the same pair; paired with another
    earlier comment, within §4by's SHOWN or past them; paired by §4by only; paired by the rerun only, within or past;
    or paired by neither. The kinds within §4by's SHOWN are the judge answering otherwise when shown more; the kinds
    past them are what more shown found (the independent read of §4bz)."""
    answered = ({c["url"] for c in base_plan if ident(c) in base_got}
                & {c["url"] for c in plan if ident(c) in got})
    base = {a["later"]: a for a in accepted_pairs(base_plan, base_got)}
    now = {a["later"]: a for a in accepted_pairs(plan, got)}
    n = collections.Counter[str]()
    for url in answered:
        b, a = base.get(url), now.get(url)
        where = "past" if a and a["rank"] > SHOWN else "within"
        if b and a:
            n["same_pair" if a["earlier"] == b["earlier"] else f"other_earlier_{where}"] += 1
        elif b:
            n["only_4by"] += 1
        else:
            n[f"only_now_{where}" if a else "no_pair_in_both"] += 1
    # A later comment with no more candidates than §4by showed sends §4by's prompt again: its two answers are the
    # judge answering one prompt twice (REPORT §4bz).
    sha = {c["url"]: c.get("prompt_sha256") for c in base_plan}
    said = {c["url"]: base_got[ident(c)]["same"] for c in base_plan if ident(c) in base_got}
    again = [c for c in plan if c["url"] in answered and c.get("prompt_sha256") and c["prompt_sha256"] == sha[c["url"]]]
    return {"answered_in_both": len(answered), **{k: n[k] for k in COMPARED},
            "4by_pairs_with_no_answer_now": sum(1 for url in base if url not in answered),
            "same_prompt": len(again),
            "same_prompt_same_answer": sum(1 for c in again if got[ident(c)]["same"] == said[c["url"]])}


def against(repos: list[str], passed: set[str], plan: list[Row], got: dict[tuple[str, str], Row],
            filter_usd: float) -> dict[str, Any]:
    """§4by beside a rerun: whether its judge is usable on §4by's own rule, its models, its reading on its own cost
    (§4by's receipt's, scored again), and `compare` on the later comments both answered. Not settled while a §4by call
    has a try left; a §4by that is not usable makes the rerun's comparison and cost choice void (CodeRabbit)."""
    base_plan, _, _ = judge_plan(repos, passed, SHOWN)
    base_got, base_out, waiting = settled(JUDGE_OUT, base_plan)
    if waiting:
        return {"settled": False}
    models = sorted({m for r in base_got.values() for m in r.get("models") or []})
    why = [w for w, bad in (
        (f"{len(base_out)} of {len(base_plan)} calls have no answer after their tries",
         len(base_out) > MOST_UNANSWERED * len(base_plan)),
        ("rows ran on uncommitted code", any("dirty" in r["okl_commit"] for r in base_got.values())),
        (f"answered by more than one model {models}", len(models) > 1)) if bad]
    pairs = capped(accepted_pairs(base_plan, base_got))
    usd = filter_usd + paid.cost(JUDGE_OUT, base_plan, bound, saved)
    return {"settled": True, "usable": not why, "not_usable_because": why, "judge_models": models,
            "reading": reading(len(pairs), len({a["lesson"] for a in pairs}), len(repos), usd),
            **compare(base_plan, base_got, plan, got)}


def for_less(now: dict[str, Any], base: dict[str, Any], shown: int) -> int | None:
    """Which number shown reaches #413's set for less, over the repositories each needs at its own cost a repository
    (REPORT §4bz); the smaller number on a tie, and None when neither reaches it."""
    costs = {n: r["stage_a_usd_over_them"] for n, r in ((shown, now), (SHOWN, base))
             if r["stage_a_usd_over_them"] is not None}
    return min(costs, key=lambda n: (costs[n], n)) if costs else None


def tally(xs: list[Any]) -> dict[str, int]:
    """How many of each, in order."""
    return {str(k): n for k, n in sorted(collections.Counter(xs).items(), key=lambda kn: str(kn[0]))}


def per_repo(repos: list[str], *, fplan: list[Row], fgot: dict[tuple[str, str], Row], f_out: list[Row],
             jgot: dict[tuple[str, str], Row], j_out: list[Row], counts: dict[str, dict[str, int]],
             accepted: list[Row], pairs: list[Row]) -> dict[str, dict[str, Any]]:
    """Each repository's counts, from the filter's calls to the pairs under the cap and their lessons."""
    passed = {r["url"] for r in fgot.values() if r["lesson"]}
    out = {}
    for repo in repos:
        mine = [a for a in pairs if a["repo"] == repo]
        n_passed = sum(1 for c in fplan if c["repo"] == repo and c["url"] in passed)
        said = [r["same"] for r in jgot.values() if r["repo"] == repo]
        out[repo] = {
            "kept": sum(1 for c in fplan if c["repo"] == repo),
            "filter_answered": sum(1 for r in fgot.values() if r["repo"] == repo),
            "filter_out_of_tries": sum(1 for c in f_out if c["repo"] == repo), "passed": n_passed,
            **counts.get(repo, {}),
            "judge_answered": len(said), "judge_out_of_tries": sum(1 for c in j_out if c["repo"] == repo),
            "none": said.count("none"), "unsure": said.count("unsure"),
            "accepted": sum(1 for a in accepted if a["repo"] == repo), "pairs": len(mine),
            "lessons": len({a["lesson"] for a in mine}),
            "pairs_per_1000_passed": round(1000 * len(mine) / n_passed, 1) if n_passed else None}
    return out


def score(repos: list[str], write: bool, shown: int | None = None) -> int:
    """Counts only: the filter's pass rate, the judge's calls and answers, accepted pairs by place, rank and word
    score, lessons and pairs under #413's cap, and the reading; the accepted pairs themselves go to PAIRS_OUT,
    private. Usable once every planned call is settled (answered to the prompt it sends today, or out of tries), no
    more than MOST_UNANSWERED of either step's calls are out of tries, every answer came from committed code, and
    each step's answers came from one model: a series that changed its judge part way compares nothing
    (n_473aec369b25), and an alias such as `opus` can name a newer model between two sittings."""
    k = SHOWN if shown is None else shown
    guard = run_guard.start()
    fplan, _ = filter_plan(repos)
    fgot, f_out, f_wait = settled(FILTER_OUT, fplan)
    passed = {r["url"] for r in fgot.values() if r["lesson"]}
    jplan, _, counts = judge_plan(repos, passed, k) if not f_wait else ([], {}, {})
    j_file = judge_out(k)
    jgot, j_out, j_wait = settled(j_file, jplan)
    commits = sorted({r["okl_commit"] for r in [*fgot.values(), *jgot.values()]})
    models = {step: sorted({m for r in got.values() for m in r.get("models") or []})
              for step, got in (("filter", fgot), ("judge", jgot))}
    f_usd = paid.cost(FILTER_OUT, fplan, bound, saved)
    base = against(repos, passed, jplan, jgot, f_usd) if k != SHOWN and not f_wait else None
    why = [w for w, bad in (
        (f"{len(f_wait)} filter calls have a try left", f_wait),
        (f"{len(j_wait)} judge calls have a try left", j_wait),
        (f"{len(f_out)} of {len(fplan)} filter calls and {len(j_out)} of {len(jplan)} judge calls have no answer "
         f"after their tries (at most {MOST_UNANSWERED:.0%} of each)",
         len(f_out) > MOST_UNANSWERED * len(fplan) or len(j_out) > MOST_UNANSWERED * len(jplan)),
        (f"rows ran on uncommitted code {commits}", any("dirty" in c for c in commits)),
        (f"a step was answered by more than one model {models}", any(len(m) > 1 for m in models.values())),
        ("§4by's judge, which this run is set beside, has calls with a try left", base and not base["settled"]),
        (f"§4by's judge is not usable: {base and base.get('not_usable_because')}",
         base and base["settled"] and not base["usable"]),
        (f"this judge's model {models['judge']} is not §4by's {base and base.get('judge_models')}",
         base and base["settled"] and jgot and models["judge"] != base["judge_models"])) if bad]
    if why:
        # Said before any figure: a rate over the calls that happened to answer is not the run's rate.
        print(f"RESULTS NOT USABLE: {'; '.join(why)}", file=sys.stderr)
    accepted = accepted_pairs(jplan, jgot)
    pairs = capped(accepted)
    usd = {"filter": f_usd, "judge": paid.cost(j_file, jplan, bound, saved)}
    repo_counts = per_repo(repos, fplan=fplan, fgot=fgot, f_out=f_out, jgot=jgot, j_out=j_out, counts=counts,
                           accepted=accepted, pairs=pairs)
    total = {k: sum(v.get(k) or 0 for v in repo_counts.values()) for k in next(iter(repo_counts.values()))
             if k != "pairs_per_1000_passed"}
    out = {
        "issue": 413, "section": section(repos, k), "step": "filter and judge", "made": datetime.now(UTC).isoformat(),
        "usable": not why, "repos": repos, "effort": EFFORT, "shown": k, "per_lesson": PER_LESSON,
        "asked": {"filter": FILTER_MODEL, "judge": JUDGE_MODEL},
        "models": models,
        "run_commits": commits,
        "calls": {"filter": {"planned": len(fplan), "answered": len(fgot), "out_of_tries": len(f_out),
                             "try_left": len(f_wait), "answers_left_out": counted(FILTER_OUT, fplan)[1]},
                  "judge": {"planned": None if f_wait else len(jplan), "answered": len(jgot),
                            "out_of_tries": len(j_out), "try_left": len(j_wait),
                            "answers_left_out": counted(j_file, jplan)[1]}},
        "api_priced_usd": usd,
        "api_priced_usd_beside": round(paid.cost_beside(FILTER_OUT, fplan, bound, saved)
                                       + paid.cost_beside(j_file, jplan, bound, saved), 2),
        # Where the judge's yes fell: by the place it was shown at, by rank, by word score, and every judged call by
        # its best shown score. A judge that says yes to shared words shows it here (docs/EVALUATION.md item 7).
        "accepted_at_position": tally([a["position"] for a in accepted]),
        "accepted_at_rank": tally([a["rank"] for a in accepted]),
        "accepted_by_score": tally([band(a["score"]) for a in accepted]),
        # A yes past §4by's SHOWN names a comment the ranking put lower, so with fewer shared words: whether the yeses
        # more shown adds are repeats or yeses to weaker candidates shows here (REPORT §4bz).
        "accepted_by_rank_and_score": tally([f"rank {'up to' if a['rank'] <= SHOWN else 'past'} {SHOWN}, "
                                             f"{band(a['score'])}" for a in accepted]),
        "judged_by_best_score": tally([band(max((s for s in c["score"] if s is not None), default=None))
                                       for c in jplan]),
        "accepted_by_link": sum(1 for a in accepted if a["by"] == "link"),
        "per_repo": repo_counts, "total": total,
        "reading": (now := reading(total["pairs"], total["lessons"], len(repos), sum(usd.values()))),
        # A rerun with more shown, beside §4by's answers on the same later comments, and which of the two reaches the
        # set for less: the next repositories run at that number (REPORT §4bz).
        "against_4by": base,
    }
    if base and base["settled"] and base["usable"]:
        out["reaches_the_set_for_less"] = for_less(now, base["reading"], k)
    receipt = guard.stamp(out)
    if why:
        receipt["usable"] = False
    pairs_out(k).parent.mkdir(parents=True, exist_ok=True)
    pairs_out(k).write_text(json.dumps({"accepted": rooted(accepted), "capped": pairs}, indent=1))
    print(json.dumps({"total": total, "reading": out["reading"], "usd": usd}, indent=1))
    if write:
        path = REPO / "evals" / "results" / f"public-repeats-stage-a{suffix(k)}-{datetime.now(UTC):%Y%m%d-%H%M}.json"
        path.write_text(json.dumps(receipt, indent=1) + "\n")
        print(f"receipt: {path.relative_to(REPO)}")
    return 0 if receipt.get("usable") is not False else 2

def main(argv: list[str] | None = None) -> int:
    """price, filter, judge or score: 0 when done, 2 when refused, stopped or not usable."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("price", "filter", "judge", "score"))
    ap.add_argument("repos", nargs="*", default=list(pr.REPOS))
    ap.add_argument("--limit", type=int, help="filter, judge: run at most this many calls")
    ap.add_argument("--receipt", action="store_true", help="score: write the receipt")
    ap.add_argument("--shown", type=int, choices=sorted(RUNS), default=SHOWN,
                    help="price, judge, score: earlier comments each judge call is shown, as a pre-registration names")
    a = ap.parse_args(argv)
    if section(a.repos, a.shown) is None:
        return refuse(f"no pre-registration names {', '.join(a.repos)} at {a.shown} shown; no call made")
    unmined = [f"{r} ({why})" for r in a.repos if (why := pr.not_mined(r))]
    if unmined:
        return refuse(f"{', '.join(unmined)}: run `public_repeats.py mine` on each first; no call made")
    if a.step == "score":
        return score(a.repos, a.receipt, a.shown)
    if a.step == "price":
        return price(a.repos, a.shown)
    return run(a.step, a.repos, a.limit, a.shown)


if __name__ == "__main__":
    raise SystemExit(main())
