"""Which sentences does a code change make due? REPORT §4cd (#317). Reads git; no model call.

    python3 evals/sentence_links.py build    # each rule on the changes the pilot had read, to choose between them
    python3 evals/sentence_links.py power    # what the unseen changes can show, simulated from the build set
    python3 evals/sentence_links.py sample   # 60 corrected pages of the unseen changes, to read before scoring
    python3 evals/sentence_links.py later    # every unread correction made in a change of its own, to read before scoring
    python3 evals/sentence_links.py score    # the result, once both readings are written down
    python3 evals/sentence_links.py checks   # added after the result: how far it rests on the draw, the ceiling and the coverage
"""
from __future__ import annotations

import collections
import concurrent.futures
import functools
import html
import itertools
import json
import math
import random
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from page_links import CASES, CODE, git, living

UP_TO = "caf49324"
# What a hook's text can hold and still be shown whole, okl's own limit (core.INLINE_LIMIT) as it was when this was
# registered: written here so that a later change of it cannot move a result already read. And how much of a long sentence is given.
ROOM, START = 9_500, 160
MARK, NEVER = 0.70, 10**6
READ = Path(__file__).with_name("sentence_links_cases.jsonl")
RULES = ("floor", "names", "words", "pairs")
RULE = "pairs"                  # the one the unseen changes test, chosen on the build set
_WORD = re.compile(r"[A-Za-z_][\w-]*[A-Za-z0-9]")
_SENTENCE = re.compile(r"(?<=[.!?:;])\s+(?=[A-Z`*\[(\"'])")
_STOP = frozenset(["the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "has", "have", "had", "not", "but", "its", "it's", "you", "your", "can", "will", "one", "two", "each", "any", "all", "into", "than", "then", "when", "which", "what", "who", "how", "where", "only", "also", "they", "them", "their", "there", "here", "be", "is", "it", "in", "on", "of", "to", "as", "at", "by", "or", "if", "so", "an", "no", "do", "does", "did", "self", "none", "true", "false", "return", "def", "import", "str", "int", "list", "dict", "assert"])


def _code(file: str) -> bool:
    """Code a change to can make a page due: §4cc's folders, less the copies okl ships."""
    return file.startswith(CODE) and "/scaffold/" not in file


def _flat(parts: list[str]) -> list[str]:
    """Each part with its spaces made one, kept when it has two words or more."""
    return [t for t in (" ".join(p.split()) for p in parts) if len(t.split()) >= 2]


@functools.lru_cache(None)
def sentences(blob: str, page: str) -> tuple[str, ...]:
    """A page's sentences: prose split at full stops, each table row, heading, code line and diagram label its own."""
    text = git("cat-file", "blob", blob)
    if page.endswith(".excalidraw"):
        return tuple(_flat([e.get("text") or "" for e in json.loads(text).get("elements", []) if not e.get("isDeleted")]))
    if page.endswith(".html"):
        text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"</?(?:a|b|i|em|strong|code|span|small|sup|sub|kbd|abbr)\b[^>]*>", "", text, flags=re.I)
        blocks = html.unescape(re.sub(r"<[^>]+>", "\x00", text)).split("\x00")
        return tuple(_flat([s for b in blocks for s in _SENTENCE.split(b)]))
    out, prose, fenced = [], [], False
    for line in [*text.splitlines(), ""]:
        bare = line.strip()
        alone = fenced or bare.startswith(("|", "#", "```"))
        if prose and (alone or not bare or re.match(r"(?:[-*+]|\d+\.)\s", bare)):
            out += _SENTENCE.split(" ".join(prose))
            prose = []
        if bare.startswith("```"):
            fenced = not fenced
        elif alone:
            out.append(bare)
        elif bare:
            prose.append(bare)
    return tuple(_flat(out))


@functools.lru_cache(200_000)
def words(text: str) -> frozenset[str]:
    """The words of a line of code or of prose, a name's own parts among them."""
    out = set()
    for word in _WORD.findall(text):
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", word)
        for w in {word.strip("-_").lower(), *(p.lower() for p in parts)}:
            if len(w) > 2 and w not in _STOP:
                out.add(w[:-1] if w.endswith("s") and len(w) > 4 and not w.endswith("ss") else w)
    return frozenset(out)


def names(text: str) -> frozenset[str]:
    """The flags and the names with an underscore in a line, whole."""
    return frozenset(n for n in re.findall(r"--[a-z][a-z-]+|[A-Za-z_]\w{2,}", text) if "_" in n or n.startswith("--"))


@functools.lru_cache(200_000)
def pairs(text: str) -> frozenset[str]:
    """The words of a line, and each two that stand side by side."""
    run = [w for w in (x.lower().strip("-_") for x in _WORD.findall(text)) if len(w) > 2 and w not in _STOP]
    return words(text) | {f"{a} {b}" for a, b in itertools.pairwise(run)}


def pages(commit: str) -> dict[str, str]:
    """The living pages at a commit, each with its blob."""
    rows = (line.split("\t") for line in git("ls-tree", "-r", commit).splitlines())
    return {page: meta.split()[2] for meta, page in rows if living(page)}


def changes() -> list[tuple[str, str, bool]]:
    """(change, the commit before it, whether the pilot had read it): every change to main that changes code and takes
    a line off a living page. A change is a merge, or a commit made straight on main."""
    rows = [json.loads(line) for line in CASES.read_text().splitlines()]
    seen = {r["commit"] for r in rows} | {r["change"] for r in rows if "change" in r}
    out = []
    for line in git("log", "--first-parent", "--format=%h %p", "--abbrev=8", UP_TO).splitlines():
        change, *parents = line.split()
        if not parents:
            continue
        stat = [x.split("\t") for x in git("diff", "--numstat", "--no-renames", parents[0], change).splitlines()]
        if (any(_code(f) for _, _, f in stat)
                and any(living(f) and gone not in "-0" for _, gone, f in stat)):
            inside = {c[:8] for c in git("rev-list", f"{parents[0]}..{change}").split()}
            out.append((change, parents[0], bool(inside & seen)))
    return out


def corrected(change: str, before: str) -> dict[str, set[str]]:
    """The sentences the change rewrote or took out, by page: there before it, and on no living page after it."""
    old, new = pages(before), pages(change)
    after = {s for page, blob in new.items() for s in sentences(blob, page)}
    out = {page: set(sentences(blob, page)) - after for page, blob in old.items() if new.get(page, blob) != blob}
    return {page: gone for page, gone in out.items() if gone}


def changed_lines(change: str, before: str) -> list[str]:
    """The lines of code the change took out or put in."""
    files = [f for f in git("diff", "--name-only", before, change).split("\n")
             if _code(f)]
    diff = git("diff", "-U0", before, change, "--", *files).splitlines()
    return [ln[1:] for ln in diff if ln[:1] in ("-", "+") and ln[:3] not in ("---", "+++")]


def ranked(change: str, before: str, rule: str) -> tuple[list[tuple[str, str]], float]:
    """The (page, sentence) pairs of every living page before the change, the likeliest to be due first, and the
    first one's score. A sentence scores the words it shares with the changed lines: rare ones more, and less in a
    long sentence."""
    where: dict[str, str] = {}
    for page, blob in pages(before).items():
        for s in sentences(blob, page):
            where.setdefault(s, page)                      # a sentence on two pages is named once
    if rule == "floor":
        return [(p, s) for s, p in random.Random(change).sample(sorted(where.items()), len(where))], 0.0  # noqa: S311
    read = {"names": names, "words": words, "pairs": pairs}[rule]
    count = collections.Counter(w for line in changed_lines(change, before) for w in read(line))
    has = {s: read(s) for s in where}
    spread = collections.Counter(w for ws in has.values() for w in ws)
    mean = statistics.fmean(len(ws) for ws in has.values()) or 1
    scores = {s: sum(math.log(len(where) / spread[w]) * math.log1p(count[w]) for w in ws if w in count)
              / (1 + len(ws) / mean) ** 0.5 for s, ws in has.items()}
    order = sorted((s for s in where if scores[s] > 0), key=lambda s: (-scores[s], s))
    return [(where[s], s) for s in order], scores[order[0]] if order else 0.0


def fits(order: list[tuple[str, str]]) -> int:
    """How many of them a hook can show whole, each page's name given once and a long sentence by its start."""
    room, told = ROOM, set()
    for n, (page, sentence) in enumerate(order):
        room -= min(len(sentence), START) + 4 + (0 if page in told else len(page) + 2)
        if room < 0:
            return n
        told.add(page)
    return len(order)


def place(change: str, before: str, due: dict[str, set[str]], rules: tuple[str, ...] = RULES) -> dict:
    """Where each rule puts the first of each page's due sentences, and how many it has room to show."""
    row = {"change": change, "due": {p: len(s) for p, s in due.items()}, "at": {}, "own": {}, "room": {}, "top": {}}
    for rule in rules:
        order, row["top"][rule] = ranked(change, before, rule)
        at = {s: i for i, (_, s) in enumerate(order, 1)}
        row["at"][rule] = {page: min((at.get(s, NEVER) for s in gone), default=NEVER) for page, gone in due.items()}
        under = {(page, s): i for i, (page, s) in enumerate(order, 1)}
        row["own"][rule] = {page: min((under.get((page, s), NEVER) for s in gone), default=NEVER) for page, gone in due.items()}
        row["room"][rule] = fits(order)
    return row


def one(change: str, before: str) -> dict:
    """`place`, for the sentences the change itself corrected."""
    return place(change, before, corrected(change, before))


def reached(row: dict, rule: str, shown: int | None = None) -> float:
    """The share of the change's corrected pages with a corrected sentence among those shown."""
    return statistics.fmean(at <= (shown or row["room"][rule]) for at in row["at"][rule].values())


def run(read_before: bool) -> list[dict]:
    """Every change of the build set, or of the unseen set, that corrected a sentence."""
    todo = [(c, b) for c, b, seen in changes() if seen == read_before]
    with concurrent.futures.ProcessPoolExecutor(6) as pool:
        return [r for r in pool.map(one, *zip(*todo, strict=True)) if r["due"]]


def table(rows: list[dict]) -> None:
    """Print each rule's reach: the mean over changes of the share of their corrected pages it reaches."""
    print(len(rows), "changes,", sum(len(r["due"]) for r in rows), "pages,", sum(sum(r["due"].values()) for r in rows),
          "corrected sentences")
    draw = random.Random(317)                                                    # noqa: S311 - a resample
    picks = [draw.choices(range(len(rows)), k=len(rows)) for _ in range(10_000)]
    for rule in RULES:
        each = [reached(r, rule) for r in rows]
        got = sorted(sum(each[i] for i in p) / len(p) for p in picks)
        at = " ".join(f"@{k} {statistics.fmean(reached(r, rule, k) for r in rows):.1%}" for k in (10, 20, 40))
        print(f"  {rule:6} {statistics.fmean(each):.1%} in the room, 95% {got[250]:.1%} to {got[9749]:.1%}; {at};"
              f" shown, median {statistics.median(r['room'][rule] for r in rows):g}")


def reading(each: list[float], draw: random.Random) -> str:
    """The registered reading of one set of changes, on its 95% interval."""
    got = sorted(statistics.fmean(draw.choices(each, k=len(each))) for _ in range(400))
    return "supported" if got[10] >= MARK else "contradicted" if got[389] < MARK else "inconclusive"


def pilots() -> None:
    """Print where the rule puts §4cc's cases: the sentences their correction rewrote that the change had left behind."""
    got = []
    for r in (json.loads(line) for line in CASES.read_text().splitlines()):
        if "was" in r:
            base, page = f"{r['change']}^1", r["page"]
            due = corrected(r["commit"], f"{r['commit']}^1").get(page, set()) & set(sentences(pages(base)[page], page))
            row = place(r["change"], base, {page: due}, (RULE,))
            got.append(row["at"][RULE][page] <= row["room"][RULE])
    print(f"The pilot's cases (§4cc): {RULE} reaches {sum(got)} of {len(got)}")


def power() -> None:
    """Print how often each reading comes up, for a rule whose true reach is each of several figures. The build set's
    changes are drawn again, and pages turned from missed to caught, or back, until their mean is that figure."""
    rows, draw = run(read_before=True), random.Random(317)                        # noqa: S311 - a simulation
    unseen = sum(not seen for _, _, seen in changes())
    base = [[at <= r["room"][RULE] for at in r["at"][RULE].values()] for r in rows]
    now = statistics.fmean(statistics.fmean(b) for b in base)
    print(f"{unseen} unseen changes; build set {now:.1%}; 400 simulated runs a line")
    for true in (0.60, 0.70, 0.75, 0.80, 0.85, 0.90):
        up, seen, means = true >= now, collections.Counter(), []
        flip = (true - now) / (1 - now) if up else (now - true) / now
        for _ in range(400):
            each = [statistics.fmean((hit or draw.random() < flip) if up else (hit and draw.random() >= flip) for hit in b)
                    for b in draw.choices(base, k=unseen)]
            means.append(statistics.fmean(each))
            seen[reading(each, draw)] += 1
        print(f"  true {true:.0%} (simulated {statistics.fmean(means):.1%}): "
              + ", ".join(f"{k} {seen[k] / 400:.0%}" for k in ("supported", "inconclusive", "contradicted")))


def unread_later() -> list[tuple[str, str]]:
    """(change, the commit before it) for each change to main the pilot had not read that corrects a living page and
    changes no code."""
    rows = [json.loads(line) for line in CASES.read_text().splitlines()]
    seen = {r["commit"] for r in rows} | {r["change"] for r in rows if "change" in r}
    out = []
    for line in git("log", "--first-parent", "--format=%h %p", "--abbrev=8", UP_TO).splitlines():
        change, *parents = line.split()
        if not parents:
            continue
        files = [f for f in git("diff", "--name-only", parents[0], change).split("\n") if f]
        inside = {c[:8] for c in git("rev-list", f"{parents[0]}..{change}").split()}
        if (any(map(living, files)) and not inside & seen
                and not any(_code(f) for f in files) and corrected(change, parents[0])):
            out.append((change, parents[0]))
    return out


def show(change: str, before: str, only: set[str] | None = None) -> None:
    """Print a change's message and each page's sentences before and after it. No rule is run."""
    print(f"\n=== {change} {git('log', '-1', '--format=%cs', change).strip()}")
    print("\n".join(git("log", "--no-merges", "--format=  * %s", f"{before}..{change}").splitlines()))
    old, new = pages(before), pages(change)
    for page, gone in corrected(change, before).items():
        if only is None or page in only:
            come = set(sentences(new[page], page)) - set(sentences(old[page], page)) if page in new else set()
            print(f"  {page}")
            for mark, some in (("-", gone), ("+", come)):
                for s in sorted(some):
                    print(f"    {mark} {s}")


def sampled() -> list[tuple[str, str]]:
    """60 (change, page) pairs drawn from the pages the unseen changes corrected."""
    every = sorted((c, page) for c, b, seen in changes() if not seen for page in corrected(c, b))
    return sorted(random.Random(4317).sample(every, 60))                         # noqa: S311 - a sample


def score() -> None:
    """Print the registered result, then what is reported beside it."""
    read = [json.loads(line) for line in READ.read_text().splitlines()]
    marks = {(r["change"], r["page"]): r["code"] for r in read if "code" in r}
    if set(marks) != set(sampled()) or {r["correction"] for r in read if "correction" in r} != {c for c, _ in unread_later()}:
        sys.exit(f"{READ.name} does not hold a reading of every sampled page and every later correction")
    print("The unseen changes")
    rows = run(read_before=False)
    table(rows)
    print(f"  {RULE}: {reading([reached(r, RULE) for r in rows], random.Random(317))}")  # noqa: S311 - a resample
    strict = statistics.fmean(statistics.fmean(i <= r["room"][RULE] for i in r["own"][RULE].values()) for r in rows)
    print(f"  {RULE}, a sentence on two pages counted only for the page it is named under: {strict:.1%}")
    kinds = collections.defaultdict(list)
    for r in rows:
        for page, at in r["at"][RULE].items():
            if (r["change"], page) in marks:
                kinds[marks[r["change"], page]].append(at <= r["room"][RULE])
    for code, hits in sorted(kinds.items(), reverse=True):
        print(f"  of {len(hits)} sampled pages the code {'made' if code else 'did not make'} due, {RULE} reaches {sum(hits)}")

    print("Left behind, and corrected by a later change")
    cases = collections.defaultdict(lambda: collections.defaultdict(set))
    for r in read:
        if "was" in r:
            base = f"{r['change']}^1"
            hit = {s for s in sentences(pages(base)[r["page"]], r["page"]) if s.startswith(r["was"])}
            if not hit:
                sys.exit(f"{r['change']}: {r['page']} did not say {r['was']!r} before it")
            cases[r["change"]][r["page"]] |= hit
    behind = [place(c, f"{c}^1", due) for c, due in cases.items()]
    if behind:
        table(behind)
    else:
        print("none was found")
    for r in behind:
        for page, at in r["at"][RULE].items():
            print(f"    {r['change']} {page}: {'none' if at == NEVER else at} of the {r['room'][RULE]} shown")

    quiet = []
    for line in git("log", "--first-parent", "--format=%h %p", "--abbrev=8", UP_TO).splitlines():
        c, *parents = line.split()
        files = git("diff", "--name-only", parents[0], c).split("\n") if parents else []
        if any(_code(f) for f in files) and not any(living(f) for f in files if f):
            quiet.append(ranked(c, parents[0], RULE)[1])
    tops = [r["top"][RULE] for r in rows]
    auc = statistics.fmean((a > b) + (a == b) / 2 for a in tops for b in quiet)
    print(f"Changes that touched no page: {len(quiet)}. The best sentence's score is higher in a change that corrected a "
          f"page {auc:.0%} of the time (50% is chance)")


def checks() -> None:
    """Print what the review of the result asked for: whether it rests on the seed or on a few changes, how much a rule
    that knew the answer would reach in the same room, how many listings were cut, and how much of the repo is read."""
    each = sorted(reached(r, RULE) for r in run(read_before=False))

    def upper(some: list[float], seed: int, draws: int) -> float:
        draw = random.Random(seed)                                               # noqa: S311 - a resample
        return sorted(statistics.fmean(draw.choices(some, k=len(some))) for _ in range(draws))[draws * 39 // 40 - 1]
    ends = [upper(each, seed, 2000) for seed in range(1000)]
    print(f"{RULE}, the 95% interval's upper end over 1,000 seeds: {min(ends):.1%} to {max(ends):.1%}")
    without = [(sum(each) - e) / (len(each) - 1) for e in each]
    print(f"with one change left out, any one: {min(without):.1%} to {max(without):.1%}")
    turned = 0
    while upper(each, 317, 10_000) < MARK:
        each, turned = sorted([*each[1:], 1.0]), turned + 1
    print(f"changes to reach in full, the worst first, before it no longer reads contradicted: {turned}")
    best = []
    for change, before, seen in changes():
        if not seen and (due := corrected(change, before)):
            order = [(page, sentence) for page, gone in due.items() for sentence in gone]
            best.append(len({page for page, _ in order[:fits(order)]}) / len(due))
    print(f"the ceiling, a list of the corrected sentences alone: {statistics.fmean(best):.1%} of the pages")
    cut = {c for c, b in {(c, f"{c}^1") for c, _ in sampled()} | set(unread_later())
           if len(git("log", "--no-merges", "--format=%h", f"{b}..{c}").split()) > 8}
    print(f"in changes of more than eight commits: {sum(c in cut for c, _ in sampled())} of the 60 sampled pages, "
          f"{sum(c in cut for c, _ in unread_later())} of the later corrections")
    files = git("ls-tree", "-r", "--name-only", UP_TO).splitlines()
    kinds = {"pages": (".md", ".html", ".excalidraw"), "code files": (".py", ".sh", ".yml", ".toml")}
    for kind, ends_in in kinds.items():
        some = [f for f in files if f.endswith(ends_in)]
        print(f"{kind} read: {sum(map(living if kind == 'pages' else _code, some))} of {len(some)}")


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        table(run(read_before=True))
        pilots()
    elif sys.argv[1:] == ["power"]:
        power()
    elif sys.argv[1:] == ["sample"]:
        want = collections.defaultdict(set)
        for c, page in sampled():
            want[c].add(page)
        for c, only in want.items():
            show(c, f"{c}^1", only)
    elif sys.argv[1:] == ["later"]:
        for c, b in unread_later():
            show(c, b)
    elif sys.argv[1:] == ["score"]:
        score()
    elif sys.argv[1:] == ["checks"]:
        checks()
    else:
        sys.exit(__doc__)
