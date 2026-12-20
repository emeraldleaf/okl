"""#497, exploratory: does asking by mechanism reach the right lesson where the whole change does not?

`pick_prefilter.py` ranks every lesson against the whole diff, and by meaning the right lesson is in the
top ten on about one task in six of §4bj's 43. A lesson is prose about a mechanism ("a retry needs a
deadline") and a change is code, so their vectors rarely land close (lesson
`seed:rag-defects:relevant_by_mechanism`). This asks a cheap model to name the change's mechanisms, one
per line, in the review's own step 1, and ranks every lesson against each mechanism. A second source
asks the same of the issue the change was written for, as first filed: the text a planning step (#546)
would have before any code.

The arms, the merge and the bar were fixed on #497 before any call (comment 7447397784):

- **mech-words**: reciprocal rank fusion of each mechanism's BM25 ranking;
- **mech-meaning**: each lesson's highest cosine with a mechanism, as whole-diff meaning takes the
  highest over hunks;
- **mech-fused**: reciprocal rank fusion of the two.

The bar: mech-fused from the diff puts the right lesson in the top 30 on at least 7 more of the 43 tasks
than whole-diff fused, in the same run, and more tasks move up in rank than down. Reach only: it says
nothing of whether a check then recognises the break.

    python3 evals/mechanism_query.py [--receipt]   # again to give each unanswered call its one more try
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

import lesson_finding as lf
import paid_calls as pc
import pick_prefilter as pp
import realwork_tasks as rw
import review_graded as g
import run_guard
import sandbox as sb
import whole_input as wi

from okl import core, semantic

OUT = g.REPO / "evals" / "bench" / "private" / "realwork" / "mechanisms.jsonl"
MODEL, EFFORT, TIMEOUT, WORKERS, STOP_AFTER_FAILED, TRIES = "haiku", "medium", 300, 3, 3, 2
GH_REPO = "emeraldleaf/okl"
PREREGISTERED = "https://github.com/emeraldleaf/okl/issues/497#issuecomment-7447397784"
BAR_TOP, BAR_MORE = 30, 7
SHARED_WORDS = 5         # a sentence of the issue sharing this many content words with the defect note is listed
ARMS = ("mech-words", "mech-meaning", "mech-fused")
BASE_ARMS = ("words", "meaning", "fused")

# The review's step 1, word for word, for both sources: the issue arm asks the same question of the text
# written before the code, as #497 fixed it.
PROMPT = """{framing}

{step1}

Reply with STRICT JSON and nothing else: {{"mechanisms": ["one sentence per mechanism"]}}

--- {label} ---
{text}
--- END OF {label} ---
"""
FRAMING = {"diff": ("Below is a change to a repository, as a diff.", "THE CHANGE"),
           "issue": ("Below is the issue a change to a repository was written for, as it was filed before any of "
                     "its code existed. Say what the code it asks for does.", "THE ISSUE")}
STOP = frozenset(("that", "this", "with", "from", "what", "when", "then", "they", "them", "their", "there", "which",
                  "while", "into", "does", "have", "been", "will", "should", "would", "could", "each", "every", "only",
                  "also", "than", "more", "most", "some", "such", "other", "just", "like"))


def prompt(source: str, text: str) -> str:
    """The one prompt both sources get, the review's step 1 word for word."""
    framing, label = FRAMING[source]
    return PROMPT.format(framing=framing, step1=core.REVIEW_STEPS[0], label=label, text=text)


def last_mechanisms(reply: str) -> list[str] | None:
    """The last JSON object in a reply holding a list of mechanism sentences."""
    dec, found = json.JSONDecoder(), None
    for n, ch in enumerate(reply or ""):
        if ch != "{":
            continue
        try:
            obj, _end = dec.raw_decode(reply, n)
        except ValueError:
            continue
        got = obj.get("mechanisms") if isinstance(obj, dict) else None
        if isinstance(got, list) and got and all(isinstance(m, str) and m.strip() for m in got):
            found = [m.strip() for m in got]
    return found


# --- the issue, as first filed --------------------------------------------------------------------
def gh(*args: str) -> str:
    """gh's answer, list-form; a failure raises, since a missing issue must not pass as an empty one."""
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def titles_had(number: int) -> set[str]:
    """Every title an issue has had: now, and before and after each rename."""
    owner, name = GH_REPO.split("/")
    query = ("query($o:String!,$n:String!,$i:Int!){repository(owner:$o,name:$n){issue(number:$i){title "
             "timelineItems(itemTypes:[RENAMED_TITLE_EVENT],first:100){nodes{... on RenamedTitleEvent{"
             "previousTitle currentTitle}}}}}}")
    got = json.loads(gh("api", "graphql", "-f", f"query={query}", "-F", f"o={owner}", "-F", f"n={name}",
                        "-F", f"i={number}"))["data"]["repository"]["issue"]
    return {got["title"]} | {t for e in got["timelineItems"]["nodes"] for t in (e["previousTitle"], e["currentTitle"])}


def issue_numbers(task: dict[str, Any]) -> list[int]:
    """The issues the task's pull request closes that the task set kept: opened before the change was
    written. The task keeps each issue's title and not its number, so an issue is matched by any title it
    has had, a rename after the task set was built included; main reports a task whose count differs."""
    body = json.loads(gh("pr", "view", str(task["pr"]), "-R", GH_REPO, "--json", "body"))["body"] or ""
    titles = {i["title"] for i in task["issues"]}
    return [n for n in sorted({int(x) for x in rw.CLOSES.findall(body)}) if titles_had(n) & titles]


def first_filed(number: int) -> dict[str, Any] | None:
    """An issue's title and body as first filed (lesson case_text_from_the_time), or None when that text
    cannot be had. The body: where it was edited, the entry of its edit history dated at its creation; an
    edited issue with no such entry is left out, since its body now may hold what was learned while the
    code was written. The title: before its first rename, where it was renamed."""
    owner, name = GH_REPO.split("/")
    query = ("query($o:String!,$n:String!,$i:Int!){repository(owner:$o,name:$n){issue(number:$i){title createdAt "
             "body userContentEdits(first:100){nodes{editedAt diff}} "
             "timelineItems(itemTypes:[RENAMED_TITLE_EVENT],first:1){nodes{... on RenamedTitleEvent{previousTitle}}}}}}")
    got = json.loads(gh("api", "graphql", "-f", f"query={query}", "-F", f"o={owner}", "-F", f"n={name}",
                        "-F", f"i={number}"))["data"]["repository"]["issue"]
    edits = got["userContentEdits"]["nodes"]
    first = [e for e in edits if e["editedAt"] == got["createdAt"]]
    if (edits and not first) or (first and first[0]["diff"] is None):
        return None
    renames = got["timelineItems"]["nodes"]
    return {"number": number, "title": renames[0]["previousTitle"] if renames else got["title"],
            "created": got["createdAt"],
            "edited": bool(edits), "renamed": bool(renames), "body": first[0]["diff"] if first else got["body"] or ""}


def content_words(text: str) -> set[str]:
    """Words of four letters or more that are not glue."""
    return {w for w in pp.words(text) if len(w) >= 4 and w not in STOP}


def issue_text(task: dict[str, Any], issues: list[dict[str, Any]]) -> tuple[str | None, list[str], list[str]]:
    """The issues' text for the query, with every sentence naming the right lesson's id or title left
    out (lesson held-out-pair-checked-four-ways); the sentences left out, and those sharing
    SHARED_WORDS or more content words with the defect note, which are listed and kept. No text (None)
    when the name is still there once the lines are joined: it ran across a line break."""
    lid = task["lesson"].lower()
    head = task["lesson_text"].splitlines()[0]
    title = head.split(" · ", 1)[1].strip().lower() if " · " in head else ""
    defect = content_words(f"{task['defect']} {task['fix']}")
    lines, removed, near = [], [], []
    for issue in issues:
        for line in f"{issue['title']}\n{issue['body']}".splitlines():
            kept = []
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                low = sentence.lower()
                if lid in low or (title and title in low):
                    removed.append(sentence)
                    continue
                if len(content_words(sentence) & defect) >= SHARED_WORDS:
                    near.append(sentence)
                kept.append(sentence)
            lines.append(" ".join(kept))
    text = "\n".join(lines).strip()
    flat = " ".join(text.split()).lower()
    if lid in flat or (title and title in flat):     # named across a line break: no sentence held it whole
        removed.append("(the right lesson is named across a line break)")
        return None, removed, near
    return text, removed, near


# --- the model's mechanisms, kept so a second run calls nobody -------------------------------------
# Every call is written to OUT with what it cost, an answer or not (lesson paid-call-cost-and-answer-kept).
# A call with no mechanisms it can read uses a try (`unanswered`) and is run once more on the next start,
# and no more: "no retries beyond the harness's own" in the pre-registration is this number, held here
# (lesson prereg-rule-held-by-the-script). A call that failed (sandbox.ask's `error`: a timeout, a refusal,
# a usage limit) is held until one gets through; three failed in a row look like a usage limit, stop the
# run and use no try (`stopped`). A reply that came back and named no mechanism is no limit: it uses its
# try at once, so a model that keeps answering badly runs out of tries instead of stopping every run.
def key(row: dict[str, Any]) -> tuple[str, str, str]:
    """A call's identity: task, source and prompt, so a changed prompt is a new call."""
    return row["id"], row["source"], row.get("sha") or row["prompt_sha256"]


def lines() -> list[dict[str, Any]]:
    """Every call this model at this effort made, answered or not."""
    rows = [json.loads(x) for x in OUT.read_text().splitlines()] if OUT.exists() else []
    return [r for r in rows if r.get("model") == MODEL and r.get("effort") == EFFORT]


def cached() -> dict[tuple[str, str, str], dict[str, Any]]:
    """The answered calls, by task, source and prompt."""
    return {key(r): r for r in lines() if r.get("mechanisms") and not r.get("unanswered") and not r.get("stopped")}


def tries_used() -> Counter[tuple[str, str, str]]:
    """How many tries each call has used without an answer."""
    return Counter(key(r) for r in lines() if r.get("unanswered"))


def spent(row: dict[str, Any], kind: str) -> dict[str, Any]:
    """The line kept for a call with no mechanisms: what it cost, and whether it used a try (`unanswered`)
    or was part of a stop and used none (`stopped`)."""
    return {k: row.get(k) for k in ("id", "source", "prompt_sha256", "model", "effort", "models", "usd", "error",
                                    "said")} | {kind: True}


def write(rows: list[dict[str, Any]]) -> None:
    """Append rows to OUT."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("a") as out:
        for r in rows:
            out.write(json.dumps(r) + "\n")


def ask(job: dict[str, Any], room: Path) -> dict[str, Any]:
    """One call, from an empty folder outside the checkout, and its row."""
    argv = [a.replace("{model}", MODEL) for a in lf.ARGV]
    got = sb.ask(argv, job["prompt"], model=MODEL, effort=EFFORT, timeout=TIMEOUT, cwd=room)
    return {"id": job["id"], "source": job["source"], "prompt_sha256": job["sha"], "model": MODEL, "effort": EFFORT,
            "models": got.get("models"), "usd": got.get("cost_usd"), "error": got.get("error"),
            "mechanisms": last_mechanisms(got.get("result") or ""), "said": (got.get("result") or "")[-300:],
            **{k: job[k] for k in ("left_out", "defect_whole") if k in job}}


def call_all(jobs: list[dict[str, Any]]) -> int:
    """Every job not yet answered that has a try left, at most WORKERS running at once. A call refused for a
    usage limit (paid_calls.limited, read from its error) stops the run at once and uses no try, nor does
    any call held then: three in a row is only a backstop, and a refusal that falls between answers was
    otherwise written as a try used (lesson limit-between-answers-counts-as-tries). Another failed call is
    held until one gets through, then written as a try used; STOP_AFTER_FAILED in a row stop the run and
    use no try. A reply with no mechanisms uses its try at once. A call starts only after the results
    before it were read: with the whole queue submitted, a freed worker started the next paid call before
    the third failure was read, and no cancel stops a call already running. At a stop, the calls still
    running are waited for and kept."""
    have, used = cached(), tries_used()
    todo = deque(j for j in jobs if key(j) not in have and used[key(j)] < TRIES)
    total = len(todo)
    print(f"{total} of {len(jobs)} calls to run", flush=True)
    failed, held, n = 0, [], 0
    running: set[Future[dict[str, Any]]] = set()
    with tempfile.TemporaryDirectory(prefix="okl-497-") as room, ThreadPoolExecutor(WORKERS) as pool:
        while todo or running:
            while todo and len(running) < WORKERS:
                running.add(pool.submit(ask, todo.popleft(), Path(room)))
            done, running = wait(running, return_when=FIRST_COMPLETED)
            finished = list(done)
            for i, f in enumerate(finished):
                n += 1
                row = f.result()
                if pc.limited(row):          # the account's limit, read from the call's error: the first one stops
                    print(f"  [{n}/{total}] {row['id']} {row['source']}: USAGE LIMIT {str(row['error'])[:80]}\n"
                          "a usage limit was hit: stopping, and no call uses a try for it")
                    late = [o.result() for o in finished[i + 1:]] + [o.result() for o in running]
                    write([r if r["mechanisms"] else spent(r, "stopped" if r["error"] else "unanswered") for r in late]
                          + [spent(r, "stopped") for r in [*held, row]])
                    return 2
                if row["error"] and not row["mechanisms"]:
                    held.append(row)
                    failed += 1
                else:                                   # it got through: what was held used its try
                    write([spent(lost, "unanswered") for lost in held]
                          + [row if row["mechanisms"] else spent(row, "unanswered")])
                    held, failed = [], 0
                print(f"  [{n}/{total}] {row['id']} {row['source']}: "
                      f"{len(row['mechanisms'] or [])} mechanisms{' ERROR ' + str(row['error'])[:80] if row['error'] else ''}"
                      + ("" if row["mechanisms"] else f"\n      said: {' '.join(row['said'].split())[-240:]}"), flush=True)
                if failed >= STOP_AFTER_FAILED:
                    print("three calls in a row failed: stopping (a usage limit looks like this)")
                    late = [o.result() for o in finished[i + 1:]] + [o.result() for o in running]
                    write([r if r["mechanisms"] else spent(r, "stopped" if r["error"] else "unanswered") for r in late]
                          + [spent(r, "stopped") for r in held])
                    return 2
    write([spent(lost, "unanswered") for lost in held])
    return 0


def last_place(task: dict[str, Any]) -> dict[str, int]:
    """The mechanism arms' places for a call out of tries: it named no mechanism, so it reached nothing,
    and the task counts against the claim. The place is past every real one and every cutoff, so it is a
    miss at each K even on a list shorter than the largest K."""
    ids, _governing, _text = pp.listed(task)
    return {a + s: max(len(ids), *pp.KS) + 1 for a in ARMS for s in ("", "+governing")}


# --- ranking ---------------------------------------------------------------------------------------
def by_mechanism(task: dict[str, Any], mechanisms: list[str], model: Any) -> dict[str, int]:
    """The right lesson's place under each mechanism arm, with and without governing lessons first."""
    ids, governing, text = pp.listed(task)
    docs = {i: pp.words(text[i]) for i in ids}
    by_words = pp.fuse([pp.ranked(pp.bm25(pp.words(m), docs), ids) for m in mechanisms], ids)
    mech = semantic.encode(model, mechanisms)
    lessons = semantic.encode(model, [text[i] for i in ids])
    cosine = {i: max(sum(a * b for a, b in zip(v, c, strict=True)) for c in mech)
              for i, v in zip(ids, lessons, strict=True)}
    by_meaning = pp.ranked(cosine, ids)
    orders = {"mech-words": by_words, "mech-meaning": by_meaning, "mech-fused": pp.fuse([by_words, by_meaning], ids)}
    right = task["lesson"]
    out = {}
    for name, order in orders.items():
        out[name] = order.index(right) + 1
        out[name + "+governing"] = pp.with_governing(order, governing).index(right) + 1
    return out


def rates(rows: list[dict[str, Any]], arm: str) -> dict[str, Any]:
    """How often the right lesson is in the top K under `arm`, as a rate and a count, and its median rank."""
    return {f"top{k}": round(sum(r[arm] <= k for r in rows) / len(rows), 3) for k in pp.KS} | {
        f"n_top{k}": sum(r[arm] <= k for r in rows) for k in pp.KS} | {"median_rank": median(r[arm] for r in rows),
                                                                       "tasks": len(rows)}


def moved(rows: list[dict[str, Any]], arm: str, base: str) -> dict[str, int]:
    """On how many tasks `arm` puts the right lesson higher than `base`, lower, or at the same place."""
    return {"up": sum(r[arm] < r[base] for r in rows), "down": sum(r[arm] > r[base] for r in rows),
            "same": sum(r[arm] == r[base] for r in rows)}


def main() -> int:
    """Ask, rank, count, print; with --receipt, write the rows, rates and the bar to evals/results/."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--receipt", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="build the prompts and show the issue texts; call nobody")
    args = ap.parse_args()
    run = run_guard.start()
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews are not the ones the manifest records: {wrong[:3]}", file=sys.stderr)
        return 2
    tasks = lf.tasks()
    issues: dict[str, dict[str, Any]] = {}
    queries: dict[str, str] = {}
    jobs = []
    for t in tasks:
        room = wi.room(prompt("diff", ""))          # the change shares the room with the prompt's own words
        jobs.append({"id": t["id"], "source": "diff", "prompt": prompt("diff", lf.diff(t, room)), **lf.seen(t, room=room)})
        if t["issues"]:
            numbers = issue_numbers(t)
            found = {n: first_filed(n) for n in numbers}
            # The task set's own rule, held here and not taken on a title's word: an issue counts only if it
            # was opened before the change was written (realwork_tasks.freeze_task, the frozen commit's time).
            at = int(g.o.git("show", "-s", "--format=%ct", t["frozen"]).strip())
            late = [n for n, i in found.items() if i is not None
                    and datetime.fromisoformat(i["created"].replace("Z", "+00:00")).timestamp() >= at]
            filed = [i for n, i in found.items() if i is not None and n not in late]
            unknown = [n for n, i in found.items() if i is None]
            issues[t["id"]] = {"numbers": numbers, "held_by_task": len(t["issues"]),
                               "edited": [i["number"] for i in filed if i["edited"]],
                               "renamed": [i["number"] for i in filed if i["renamed"]], "left_out": unknown,
                               "opened_after_the_change": late, "removed": [], "near_defect": []}
            if len(numbers) != len(t["issues"]):
                print(f"{t['id']}: the task holds {len(t['issues'])} issue(s), matched {numbers}", file=sys.stderr)
            if not filed:          # no issue whose text as filed is known: reported, not queried
                continue
            query, removed, near = issue_text(t, filed)
            issues[t["id"]] |= {"removed": removed, "near_defect": near}
            if not query:          # the right lesson's name could not be taken out, or nothing is left: not queried
                issues[t["id"]]["not_queried"] = "named across a line break" if query is None else "no text left"
                continue
            queries[t["id"]] = query
            jobs.append({"id": t["id"], "source": "issue", "prompt": prompt("issue", query)})
    for j in jobs:
        j["sha"] = hashlib.sha256(j["prompt"].encode()).hexdigest()[:16]
    if args.dry_run:
        have = cached()
        print(f"{len(jobs)} calls ({sum(j['source'] == 'issue' for j in jobs)} from issues), "
              f"{sum((j['id'], j['source'], j['sha']) in have for j in jobs)} already answered")
        for tid, info in issues.items():
            print(f"{tid} #{info['numbers']} edited {info['edited']}: removed {len(info['removed'])}, "
                  f"near the defect {len(info['near_defect'])}"
                  + (f", left out (no text as filed) {info['left_out']}" if info["left_out"] else ""))
            for s in info["removed"]:
                print(f"   removed: {s[:160]}")
            for s in info["near_defect"]:
                print(f"   near:    {s[:160]}")
            if info.get("opened_after_the_change") or info.get("not_queried"):
                print(f"   left out: opened after the change {info.get('opened_after_the_change')}, "
                      f"not queried: {info.get('not_queried')}")
            if tid in queries:
                print("   the text the call is given:\n" + "\n".join("      " + x for x in queries[tid].splitlines()))
        return 0
    asked_before = len(lines())
    if call_all(jobs) != 0:
        return 2
    asked_now = len(lines()) - asked_before
    have, used = cached(), tries_used()
    answers = {(j["id"], j["source"]): have.get(key(j)) for j in jobs}
    left = [(j["id"], j["source"]) for j in jobs if key(j) not in have and used[key(j)] < TRIES]
    if left:
        print(f"no mechanisms yet for {left}, which have a try left: run again before reading a result",
              file=sys.stderr)
        return 2
    out_of_tries = sorted(f"{k[0]}:{k[1]}" for k, v in answers.items() if v is None)
    if out_of_tries:
        print(f"out of tries, counted last: {out_of_tries}", file=sys.stderr)
    mine = {key(j) for j in jobs}
    tries = [r for r in lines() if key(r) in mine]
    model = semantic.load_model()
    rows = []
    for t in tasks:
        row = pp.one(t, model)
        for source in ("diff", "issue"):
            if (t["id"], source) not in answers:
                continue
            said = (answers[(t["id"], source)] or {}).get("mechanisms") or []
            got = by_mechanism(t, said, model) if said else last_place(t)
            row |= got if source == "diff" else {"issue:" + k: v for k, v in got.items()}
            row[f"mechanisms_{source}"] = len(said)
        rows.append(row)
        print(f"{t['id']} fused {row['fused']} mech-fused {row['mech-fused']}"
              + (f" issue {row['issue:mech-fused']}" if "issue:mech-fused" in row else ""), file=sys.stderr, flush=True)
    wrong = g.built_as_recorded()
    if wrong:
        print(f"the reviews changed during the run: {wrong[:3]}", file=sys.stderr)
        return 2
    all_rates = {a: rates(rows, a) for a in (*BASE_ARMS, *ARMS)}
    with_issue = [r for r in rows if "issue:mech-fused" in r]
    # Descriptive only, and outside the bar: no task with an issue leaves it empty, not the run.
    subset = {f"diff:{a}": rates(with_issue, a) for a in ("fused", "mech-fused")} | {
        f"issue:{a}": rates(with_issue, "issue:" + a) for a in ARMS} if with_issue else {}
    gain = all_rates["mech-fused"][f"n_top{BAR_TOP}"] - all_rates["fused"][f"n_top{BAR_TOP}"]
    move = moved(rows, "mech-fused", "fused")
    bar = {"gain_top30_tasks": gain, "needed": BAR_MORE, "moved": move,
           "met": gain >= BAR_MORE and move["up"] > move["down"]}
    print(f"\n{len(rows)} tasks, {len(with_issue)} with an issue filed before the change")
    print(f"{'arm':<26}" + "".join(f"top{k:<6}" for k in pp.KS) + "median")
    for a, r in all_rates.items():
        print(f"{a:<26}" + "".join(f"{r[f'top{k}']:<9}" for k in pp.KS) + str(r["median_rank"]))
    print(f"\non the {len(with_issue)} tasks with an issue:")
    for a, r in subset.items():
        print(f"{a:<26}" + "".join(f"{r[f'top{k}']:<9}" for k in pp.KS) + str(r["median_rank"]))
    print(f"\nbar: mech-fused top {BAR_TOP} {'+' if gain >= 0 else ''}{gain} tasks (needed +{BAR_MORE}); "
          f"moved up {move['up']}, down {move['down']}, same {move['same']}: {'MET' if bar['met'] else 'NOT MET'}")
    # Every try's cost, the ones with no answer too. A try written before the harness kept failed ones
    # carries no cost (usd null) and is counted apart, so the total is what is known, said to be so.
    usd = sum(r.get("usd") or 0.0 for r in tries)
    unknown = sum(r.get("usd") is None for r in tries)
    print(f"model calls: {len(tries)} for {len(answers)} prompts, API-priced ${usd:.2f}"
          + (f" ({unknown} with no cost kept)" if unknown else ""))
    # The mechanisms are kept by prompt (OUT), so a receipt written later reuses the calls an earlier run
    # made for the same prompts: calls.this_run says how many this one made.
    return 0 if not args.receipt else write_receipt(run.stamp({
            "written_by": "evals/mechanism_query.py", "at": g.o.git("rev-parse", "HEAD").strip(),
            "preregistered": PREREGISTERED, "embedding_model": semantic.MODEL_ID, "mechanism_model": MODEL,
            "effort": EFFORT, "models_seen": sorted({m for r in tries for m in r.get("models") or []}),
            "api_priced_usd": round(usd, 2), "run_commits": sorted({r["okl_commit"] for r in rows}),
            "prompts": len(answers), "tries": TRIES,
            "calls": {"all": len(tries), "answered": sum(bool(v) for v in answers.values()),
                      "unanswered": sum(bool(r.get("unanswered")) for r in tries),
                      "in_a_stop": sum(bool(r.get("stopped")) for r in tries), "cost_not_kept": unknown,
                      "this_run": asked_now},
            "out_of_tries": out_of_tries,
            "prompts_sha256": {f"{j['id']}:{j['source']}": j["sha"] for j in jobs},
            "bar": bar, "rates": all_rates, "rates_on_issue_tasks": subset, "issues": issues, "rows": rows}))


def write_receipt(receipt: dict[str, Any]) -> int:
    """Write the receipt to evals/results/, refusing (2) a path a run in the same minute already wrote: the
    second would replace the record of which calls the first one paid for."""
    out = g.REPO / "evals" / "results" / f"mechanism-query-{datetime.now(UTC):%Y%m%d-%H%M}.json"
    if out.exists():
        print(f"{out.relative_to(g.REPO)} exists; run again in a minute", file=sys.stderr)
        return 2
    out.write_text(json.dumps(receipt, indent=1) + "\n")
    print(f"wrote {out.relative_to(g.REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
