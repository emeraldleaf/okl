"""Client resolution: talk to a REMOTE service if configured, else a LOCAL store.

`okl connect <url>` writes the service URL into .okl/config.json. When a remote
is configured every operation is an HTTP call; otherwise it falls back to a
local store file (single-machine mode). This is what lets the same CLI work
before you've deployed the shared service and after.
"""
from __future__ import annotations

import contextlib
import contextvars
import errno
import functools
import http.client
import json
import os
import queue
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib import request as _req
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode

from . import core, decide, drift, warm
from .gitenv import git_env
from .store import RETIRED_STATUSES, RETIREMENT_FIELDS, Edge, Node, Store

CONFIG_DIR = ".okl"
CONFIG_FILE = "config.json"
# Every key .okl/config.json holds, declared once (#455). tests/test_docs.py reads the code for
# the keys it reads or writes (where `config`, `cfg`, a `.config` attribute or load_config()
# holds the file, and the hooks) and fails on one missing here, or on one here the code no
# longer reads; it then fails on any key here that no living doc names. So a new key joins
# this set, and the docs, before it ships.
CONFIG_KEYS = frozenset({
    "repo", "interests", "okl_bin", "ci", "git_hook", "copilot", "review_after_writing",
    "owner", "owned",  # okl init
    "service_url", "token",                                    # okl connect
    "push_url", "push_token",                                  # okl push
    "standing", "on_edit",                                     # okl standing, okl on-edit
    "review_before_push", "review_cmd",                        # okl init --review-before-push; the pre-push hook reads them
    "review_pick",                                             # set by hand; okl check --change and ci/lesson-review.sh read it
    "decision", "warm", "hybrid", "rerank", "model_wait", "review_log",      # set by hand
    "review_status",                                           # set by hand; the pre-push hook reads it (#547)
})

# How long to wait on the shared service. It is not a limit on the whole call: urllib
# applies it to each connect and each read, and tries a connect once per address the host
# resolves to, so a dual-stack host that drops connections costs 10 s. The prompt hook
# bounds it: Claude Code cancels a UserPromptSubmit hook after 30 s and lets the prompt
# through unbriefed. At 10 s, three stalled tries took about 31 s (okl review R10); the
# hook now retries only a quick failure, and tests/test_remote_failures.py keeps its
# worst case, two stalled addresses included, under that limit.
_HTTP_TIMEOUT_S = 5
# The most one briefing waits for the shared service, over all its requests (the check, the retry an
# older service needs, one for each standing lesson): the two stalled addresses above. The timeout
# starts again at every read, so a service that sent its answer a byte every 2 s was still being
# waited for past the hook's limit, and the prompt went through unbriefed (#635). Only a
# briefing has it: a push or a drift reading of a large store may take longer and still move.
_CHECK_WAIT_S = 10.0
# When the briefing being made stops waiting (time.monotonic()); None outside one.
_UNTIL: contextvars.ContextVar[float | None] = contextvars.ContextVar("okl_check_until", default=None)
# Rows per request of a push: each request must finish inside the timeout above, on a service
# whose database is a network hop away, and stay under core.IMPORT_MAX_ROWS.
_PUSH_ROWS = 100
# The fields of a retirement, as the service answers them and as a push compares them.


def _same_row(mine: dict[str, Any], theirs: dict[str, Any] | None) -> bool:
    """Whether the service already holds this lesson as the local store does, by the fields both
    know. A service one release older or newer has a column more or fewer, and a comparison of
    whole rows then called every lesson changed and sent the whole store on every push."""
    return theirs is not None and all(theirs[k] == v for k, v in mine.items() if k in theirs)


REVIEW_UNREAD = "review-unread.md"


def unread_review() -> str | None:
    """The report of a review at a push that nobody has read, or None. It stays unread until
    `mark_review_read`, which the caller runs once the report is out.

    The review runs in the background (`ci/lesson-review.sh --before-push`) so a push does not
    wait for it, and it leaves a report with a broken lesson in it beside the config. The next
    briefing hands it to the agent, once: a report that only sat in a file was one no agent read."""
    cfg = _find_config()
    if cfg is None:
        return None
    unread = cfg.parent / REVIEW_UNREAD
    # A link is not a report: read through one a repo had committed, any file on the machine would
    # be handed to the agent as the review's findings.
    if unread.is_symlink() or cfg.parent.is_symlink():
        return None
    try:
        return unread.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def unread_review_path() -> Path | None:
    """Where the unread report is kept (unread_review), for a note that cannot carry it whole."""
    cfg = _find_config()
    return None if cfg is None else cfg.parent / REVIEW_UNREAD


def mark_review_read() -> None:
    """Mark the unread report read, after it was delivered: marked first, a briefing that then
    failed to print took the report with it."""
    cfg = _find_config()
    if cfg is None:
        return
    with contextlib.suppress(OSError):
        (cfg.parent / REVIEW_UNREAD).replace(cfg.parent / "review-last.md")


CONTRACTS = "contracts"


def contracts_dir() -> Path | None:
    """Where the planning contracts are kept (`okl check --plan`, #546): `contracts/` beside the config,
    the main checkout's in a linked worktree, so a branch's contract is found from any of them. None
    with no config, or where the config's folder is a link: a contract read through one could be any
    file on the machine, handed to the agent as the plan. `plan.read` refuses a `contracts/` that is one."""
    cfg = _find_config()
    try:
        linked = cfg is not None and cfg.parent.is_symlink()
    except OSError:
        linked = True
    return None if cfg is None or linked else cfg.parent / CONTRACTS


REVIEW_NOTE = ("## OKL: the lesson review of your last push reported this\n"
               "It ran in the background, so the push was not held. Read each lesson it reports broken; fix the "
               "ones that are right, and say which you leave and why.\n\n")


def store_url(start: Path | None = None) -> str | None:
    """Where the local store is: the one place okl resolves it (lesson n_02cc84da158d).

    OKL_DATABASE_URL when it is set and not empty, else the SQLite file beside the nearest
    .okl/config.json at or above `start`, else None: nothing names a store. Every reader goes
    through here; a second reader of the variable diverged on #37, #309 and #380 (an empty
    value counted as set in one place and unset in another), and tests/test_store_resolution.py
    fails on a new one."""
    url = os.environ.get("OKL_DATABASE_URL")
    if url:
        return url
    cfg = _find_config(start)
    return f"sqlite:///{cfg.parent / 'okl.db'}" if cfg else None


def _find_config(start: Path | None = None) -> Path | None:
    """Walk up from `start` looking for .okl/config.json.

    Ancestor search, not cwd-only, so okl works from a subdirectory of the repo the
    way git does. Returning None is meaningful: it is what `configured` reports on,
    and an unconfigured directory must refuse to answer rather than create an empty
    store and call it clean.

    The hooks make the same search in shell (`okl_config`), and tests/test_which_config.py holds the
    two to one answer.
    """
    p = (start or Path.cwd()).resolve()
    linked = _linked_worktree(p)
    own = _nearest_config(p)
    if linked is None:
        return own
    top, checkout = linked
    # A linked git worktree beside the checkout has no .okl/ of its own (git ignores it), so
    # nothing above it names a store: okl refused there, and `okl check --change` in the worktree,
    # the command the Stop hook names for work done in one, could never run. Its main checkout's
    # config, and so its store, is the one this repo set up. That holds where a folder above the
    # worktree is set up too: it is another project's, and the agent was briefed with that one's
    # lessons and recorded into its store (#651). A folder above that is inside the checkout is the
    # checkout's own, or one part of it.
    if own is None or not own.is_relative_to(top):
        inside = own is not None and own.is_relative_to(checkout)
        return own if inside else _config_in(checkout) or own
    # Where the repo commits its config, git writes the worktree a copy of it, and okl opened a new,
    # empty store beside the copy: the agent was briefed nothing, and what it recorded was lost with
    # the worktree (#649). A config git does not track was put there on purpose, and stays.
    try:
        theirs = _config_in(checkout / own.parent.parent.relative_to(top))
    except OKLConfigClosedError:
        if _tracked(top, own):
            raise
        return own      # set up here on purpose, so the checkout's closed folder is not needed
    return theirs if theirs is not None and _tracked(top, own) else own


def _nearest_config(p: Path) -> Path | None:
    """The first .okl/config.json at or above `p`. A `.okl` that cannot be opened is refused up to the
    top of the repository `p` is in, and passed over above it, where it is another project's. Outside
    any repository nothing says whose it is, so it is refused there too."""
    above_the_repo = False
    for d in [p, *p.parents]:
        try:
            cfg = _config_in(d)
        except OKLConfigClosedError:
            if not above_the_repo:
                raise
            cfg = None
        if cfg is not None:
            return cfg
        above_the_repo = above_the_repo or os.path.lexists(d / ".git")
    return None


def _config_in(folder: Path) -> Path | None:
    """`folder`'s own config, or None where it has none; OKLConfigClosedError where okl may not look.

    Asked with stat rather than exists(): on Python 3.11 to 3.13 that raises for a file in a folder it
    cannot open (lesson is-file-raises-in-unreadable-dir), which ended every command in a traceback, and
    on 3.14 it answers False, which sent okl on to an outer repo's store (#645)."""
    cfg = folder / CONFIG_DIR / CONFIG_FILE
    try:
        cfg.stat()
    except OSError as e:
        if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return None
        raise OKLConfigClosedError(
            f"okl cannot open {cfg.parent} ({e.strerror}), so it cannot tell which store and settings are "
            "this repo's, and uses no other in their place. Give yourself access to that folder, or run okl "
            "as the user who owns it.") from e
    return cfg


_TRACKED_WAIT_S = 2     # a prompt waits for this once at most: with no answer, okl stops there
# What that wait took, until a briefing takes it from the time git gets to date its lessons (_waited_for_git).
_TRACKED_TOOK: list[float] = []


def _waited_for_git() -> float:
    """The seconds spent asking git whose config this is, once: a wait beside the prompt hook's others, all
    of which must fit its timeout together (lesson waits-budgeted-together-not-apart)."""
    took = sum(_TRACKED_TOOK)
    _TRACKED_TOOK.clear()
    return took


@functools.lru_cache(maxsize=64)      # one command asks where its config is several times
def _tracked(top: Path, path: Path) -> bool:
    """Whether git tracks `path`, a file under the worktree `top`. Git is run only here, where the
    worktree and its main checkout both have a config, so an ordinary prompt never waits for it. Where
    git gives no answer okl refuses: a guess would be an empty store, or another's."""
    began = time.monotonic()
    try:
        done = subprocess.run(["git", "-C", str(top), "--literal-pathspecs", "ls-files", "--error-unmatch", "--",
                               path.relative_to(top).as_posix()],
                              capture_output=True, text=True, errors="replace", timeout=_TRACKED_WAIT_S, env=git_env(top))
        _TRACKED_TOOK.append(time.monotonic() - began)
        if done.returncode in (0, 1):
            return done.returncode == 0
        why = (done.stderr.strip().splitlines() or [f"exit {done.returncode}"])[0]
    except (OSError, subprocess.SubprocessError) as e:
        why = f"no answer in {_TRACKED_WAIT_S} s" if isinstance(e, subprocess.TimeoutExpired) else str(e)
    raise OKLNotConfiguredError(f"git could not say whether it tracks {path} ({why}), so okl cannot tell whether this "
                                "worktree uses a store of its own or its main checkout's, and uses neither.")


def left_store() -> tuple[Path, list[tuple[str, str]]] | None:
    """A linked worktree's own store, with the lessons in it, when okl uses its main checkout's instead;
    None when there is none, or it holds no lesson. Up to 0.25.0 okl kept one beside a committed config
    (#649), and lessons recorded there would now be out of sight with nothing to say so."""
    here = Path.cwd().resolve()
    linked = _linked_worktree(here)
    cfg = _find_config(here) if linked else None
    if linked is None or cfg is None or cfg.is_relative_to(linked[0]):
        return None
    if store_url(here) != f"sqlite:///{cfg.parent / 'okl.db'}":     # the environment names one, perhaps this
        return None
    path = project_root(here) / CONFIG_DIR / "okl.db"
    lessons = _own_lessons(path)
    return (path, lessons) if lessons else None


def _own_lessons(path: Path) -> list[tuple[str, str]]:
    """The id and title of each lesson in the SQLite file `path` that no seed pack brought and a briefing
    could show: a retracted one too, marked, since a briefing shows it as one to avoid. Read only, since
    opening it as a store would migrate it; [] where it cannot be read as one, or where another process
    holds it just now: a prompt asks this, and has no time of its own to wait for it."""
    try:
        if not path.is_file():
            return []
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0)) as db:
            return [(str(i), f"{t} ({status})" if status else str(t)) for i, t, status in db.execute(
                "SELECT id, title, status FROM node WHERE id NOT LIKE 'seed:%' ORDER BY id")
                if status not in core._UNBRIEFED]
    except (OSError, sqlite3.Error):
        return []


def project_root(start: Path | None = None) -> Path:
    """The repository okl works on from `start` (the current directory): where checks run, governed
    paths are read from and the drift snapshot is written. That is the folder holding the config,
    except in a linked git worktree whose config is its main checkout's, found beside it or above
    it: there it is the worktree's own top folder, since the code is the worktree's. Taking the
    config's folder there ran `okl reverify` in the main checkout, stamped the main checkout's
    commit, and rewrote its okl-drift.json. Where the config is one part of the repo's, a package's,
    it is that part of the worktree. With no config at all, the current directory."""
    p = (start or Path.cwd()).resolve()
    cfg = _find_config(p)
    if cfg is None:
        return Path.cwd()
    root = cfg.parent.parent
    linked = _linked_worktree(p)
    if linked is None or root.is_relative_to(linked[0]):
        return root
    top, checkout = linked
    part = top / root.relative_to(checkout) if root.is_relative_to(checkout) else top
    return part if p.is_relative_to(part) else top


def _linked_worktree(p: Path) -> tuple[Path, Path] | None:
    """(the top folder of the linked git worktree holding `p`, its main checkout), or None outside one.

    Read from git's own files rather than by running git, since the prompt hook resolves the
    store on every prompt: a linked worktree's `.git` is a file naming its git directory, which
    holds a `commondir` file pointing at the main checkout's `.git`. A submodule's `.git` file
    names a git directory with no `commondir`, and a main checkout's `.git` is a directory."""
    for d in [p, *p.parents]:
        marker = d / ".git"
        # Every probe inside the try: is_dir() and is_file() raise for a path in a folder they cannot
        # open on Python 3.11 to 3.13 (lesson is-file-raises-in-unreadable-dir), and a .git file that
        # is not UTF-8 raises a ValueError. Unreadable is not a worktree, so okl resolves as before.
        try:
            if marker.is_dir():
                return None
            if not marker.is_file():
                continue
            text = marker.read_text().strip()
            if not text.startswith("gitdir:"):
                return None
            gitdir = d / text[len("gitdir:"):].strip()      # an absolute path replaces d
            common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
        except (OSError, ValueError, RuntimeError):     # RuntimeError: a symlink loop, on 3.11
            return None
        return (d, common.parent) if common.name == ".git" else None
    return None


def load_config() -> dict[str, Any]:
    """Read the nearest config, or an empty dict when there is none."""
    cfg = _find_config()
    return read_config(cfg) if cfg else {}


def read_config(path: Path) -> dict[str, Any]:
    """The settings in the config at `path`; OKLConfigClosedError where okl may not read it. Unguarded, a
    config.json another user wrote ended every command in a traceback and exit 1, which says "findings"
    (found on #645)."""
    try:
        text = path.read_text()
    except OSError as e:
        raise OKLConfigClosedError(
            f"okl cannot read {path} ({e.strerror}), so it cannot tell this repo's settings, and goes on with "
            "no others in their place. Give yourself access to that file, or run okl as the user who owns it.") from e
    return json.loads(text)


def save_config(data: dict[str, Any], root: Path | None = None) -> Path:
    """Write .okl/config.json, creating the directory and its .gitignore.

    The .gitignore is written here rather than at init because this is the single
    place the directory is created — everything that lands in it is machine-local or
    secret, and a config written by any path must be protected the same way.
    """
    d = (root or Path.cwd()) / CONFIG_DIR
    d.mkdir(parents=True, exist_ok=True)
    # Ignore the whole directory, from inside it. Everything okl writes here is either
    # machine-local (`okl_bin`, an absolute interpreter path) or secret (`token`, the
    # service bearer credential that `okl connect --token` stores in cleartext), and the
    # local store lands here too. The code claimed ".okl/ is gitignored" while writing
    # nothing to make that true, so a `git add .` after `okl connect --token` committed
    # a shared secret. A .gitignore inside .okl/ needs no edit to the repo's own.
    gitignore = d / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("# okl: machine-local config, credentials and local store\n*\n")
    path = d / CONFIG_FILE
    text = json.dumps(data, indent=2) + "\n"
    if not (data.get("token") or data.get("push_token")):
        path.write_text(text)
        return path
    # A config holding a service's token (the one this repo reads, or the one `okl push` copies
    # to) is a credential file, so it is owner-only (#98):
    # written with default permissions, every local user could read it. The token goes
    # into a NEW file that replaces the old one, never into the old one: chmod does not
    # revoke a handle another user already opened on a world-readable config, and the
    # token written through that file would be read through it (CodeRabbit on #144).
    # mkstemp creates the file 0600; the replace swaps it in atomically. Windows has no
    # such bits; there the advice stays OKL_TOKEN from the environment.
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        Path(tmp).replace(path)
    finally:
        Path(tmp).unlink(missing_ok=True)   # gone after the replace; no stray copy if it failed
    return path


def hybrid_setting(env: str | None, configured: Any) -> str | None:
    """The fusion `check` runs, or None for full-text only: OKL_HYBRID wins over the
    config's `hybrid`; off/0/empty turn it off, on/1/true/linear mean the convex
    combination (the measured configuration, REPORT §4q), rrf reciprocal-rank fusion (#258)."""
    raw = env if env is not None else configured
    if raw in (None, False, "", "0", "off", "false", "none"):
        return None
    if raw in (True, "1", "on", "true", "linear"):
        return "linear"
    if raw == "rrf":
        return "rrf"
    raise ValueError(f"hybrid must be rrf, linear or off, not {raw!r}")


def rerank_setting(env: str | None, configured: Any) -> bool:
    """Whether `check` runs the cross-encoder second stage (REPORT §4t): OKL_RERANK wins over the
    config's `rerank`; off/0/empty mean no, on/1/true mean yes."""
    raw = env if env is not None else configured
    if raw in (None, False, "", "0", "off", "false", "none", "no"):
        return False
    if raw in (True, "1", "on", "true", "yes"):
        return True
    raise ValueError(f"rerank must be on or off, not {raw!r}")


def warm_setting(env: str | None, configured: Any) -> bool | None:
    """Whether `check` asks the warm model (REPORT §4z): OKL_WARM wins over the config's `warm`;
    on/1/true mean yes, off/0/false mean no, and unset (or empty) means None, the default: on
    for a store `okl warm index` has embedded, where the model can load (§4z's decision)."""
    raw = env if env not in (None, "") else configured
    if raw in (None, ""):
        return None
    if raw in (False, "0", "off", "false", "none", "no"):
        return False
    if raw in (True, "1", "on", "true", "yes"):
        return True
    raise ValueError(f"warm must be on or off, not {raw!r}")


def model_wait_setting(env: str | None, configured: Any) -> float | None:
    """How many seconds the local models may add to one briefing (core.check's `model_wait`):
    OKL_MODEL_WAIT wins over the config's `model_wait`; None, for core.MODEL_WAIT_S, when neither is set.
    Any other value than a number above zero is refused: turning a model off is its own setting's job."""
    raw = env if env not in (None, "") else configured
    if raw in (None, ""):
        return None
    try:
        seconds = float("nan") if isinstance(raw, bool) else float(raw)
    except (TypeError, ValueError, OverflowError):   # OverflowError: a whole number past a float's range
        seconds = float("nan")
    if not 0 < seconds < float("inf"):
        raise ValueError(f"model_wait must be a number of seconds above zero, not {raw!r}")
    return seconds


def review_setting(env: str | None, configured: Any, set_up: bool = True) -> bool:
    """Whether the Stop hook asks for the review after writing (`okl check --change`; REPORT
    §4at): OKL_REVIEW_AFTER_WRITING wins over the config's `review_after_writing`, read as warm
    is (on/1/true or off/0/false); unset is on. On by default since 0.17.0. On 43 graded past
    defects (§4bj) it gained 0.244 over no review, just under the 0.25 bar it was read against, so
    the default rests on the maintainer's judgement that a missed lesson costs more than the
    review's sessions. Unset is on only where the repo was set up for okl (`set_up`: a
    .okl/config.json found): a session with only a store URL exported, in a repo that never ran
    `okl init`, did not opt in to anything (review of 0.17.0). Any other value is refused: a mistyped
    "of" silently leaving it on would look the same as on."""
    raw = env if env not in (None, "") else configured
    if raw in (None, ""):
        return set_up
    if raw in (True, "1", "on", "true", "yes"):
        return True
    if raw in (False, "0", "off", "false", "no"):
        return False
    raise ValueError(f"review_after_writing must be on or off, not {raw!r}")


def pick_setting(env: str | None, configured: Any) -> int | str:
    """How many lessons the review after writing checks (core.pick_step): OKL_REVIEW_PICK wins over the
    config's `review_pick`. A whole number above zero picks that many; `relevant` picks every lesson that
    bears on the change, however many; `all` picks none out and checks every lesson in scope. Unset is
    core.REVIEW_PICK_DEFAULT. Any other value is refused: a mistyped one quietly read as the default would
    hide the setting it was meant to make."""
    raw = env if env not in (None, "") else configured
    if raw in (None, ""):
        return core.REVIEW_PICK_DEFAULT
    word = str(raw).strip().lower()
    # isdecimal, not isdigit: "²" is a digit int() refuses, and its error hid this setting's own (#584).
    if not isinstance(raw, bool) and word.isdecimal() and int(word) > 0:
        return int(word)
    if word in core.REVIEW_PICK_WORDS:
        return word
    raise ValueError(f"review_pick must be a whole number above zero, relevant or all, not {raw!r}")


def review_log_setting(env: str | None, configured: Any) -> bool:
    """Whether the Stop hook's log of the review after writing may write its row
    (`okl recap --log-review`, #464): on unless OKL_REVIEW_LOG is 0/off/false or the config's
    `review_log` is false; the environment wins over the config. Any other value is refused, as
    review_setting refuses one: a mistyped "of" silently leaving the log on would look the same as on."""
    raw = env if env not in (None, "") else configured
    if raw in (None, "") or raw in (True, "1", "on", "true", "yes"):
        return True
    if raw in (False, "0", "off", "false", "no"):
        return False
    raise ValueError(f"review_log must be on or off, not {raw!r}")


def _revive_warm(note: str) -> str:
    """What the person is told after a prompt found no warm server, having started one for the
    next prompt when it should; this one does not wait for a model to load (REPORT §4z). A
    stopped server stays stopped, one loading or failing is not started again, and a start that
    fails is said, never raised: the briefing is already made (review on #300)."""
    if warm.stopped():
        return "stopped with `okl warm stop`; `okl warm start` resumes it"
    if not warm.installed():
        return f"it needs its extra: pip install '{warm.EXTRA}'"
    try:
        state = warm.revive()
    except (OSError, warm.WarmUnavailableError) as e:
        return f"{note}; starting it failed: {e}"
    return {"started": "it was not running, and is starting now for the next prompt",
            "loading": "it is still loading (the first start downloads it); the next prompt uses it",
            "failed": f"it did not come up after its last start; see {warm.log_path()}, "
                      "or run `okl warm start --wait 60`"}[state]


def warm_gap(config: dict[str, Any], env: str | None) -> tuple[str, bool]:
    """What `okl doctor` and `okl init` say about the warm model here, and whether it is a fault.

    A fault is a repo that turned the model on (`"warm": true`, or OKL_WARM) while the okl its
    hooks run cannot load it and no server is answering: the briefing the repo asked for is not
    the one it gets (#522, the pack lesson measured_default_not_running). A repo briefed by a
    shared service is not asked, since the local model is not used there. The line and the flag
    are a finding to print, not an error: a setting that is neither on nor off raises ValueError,
    which the command line turns into its exit 2 as it does wherever that setting is read. Left to its default the model is used only where
    it can load, so nothing is said. An empty line means there is nothing to say."""
    wanted = warm_setting(env, config.get("warm"))   # a setting that is neither raises, as it does for every command
    # A shared service briefs the repo that names one, and the local model is not asked there.
    served_elsewhere = bool(os.environ.get("OKL_SERVICE_URL") or config.get("service_url"))
    if wanted is not True or served_elsewhere:
        return "", False
    return _warm_gap_of(warm.hooks_okl(config.get("okl_bin")))


def _warm_gap_of(pinned: str) -> tuple[str, bool]:
    """warm_gap's answer for a repo that turned the local model on, given the okl its hooks run
    ("" where none of the places the hooks look holds one: then the running okl is asked)."""
    can = warm.installed_for(pinned) if pinned else warm.installed()
    who = f"the okl this repo's hooks run ({pinned})" if pinned else "this okl"
    install = f"pip install '{warm.EXTRA}' (for a uv or pipx tool, reinstall the tool with that extra)"
    if can is False and warm.ping(warm.COMMAND_TIMEOUT_S):
        # The model is served by one process for the whole user account, so a server some other
        # okl started answers this one too: briefings use it now, and stop when it exits.
        return (f"• the warm model is on here and a server is answering, but {who} cannot start one: once that "
                f"server stops, every briefing uses word search alone. Install the extra there: {install}"), False
    if can is False:
        return (f"! the warm model is on here and {who} cannot load it: its environment lacks the warm extra, so "
                f"every briefing uses word search alone. Install it there: {install}"), True
    if can is None:
        return f"• the warm model is on here; okl could not tell whether {who} can load it", False
    if warm.stopped():
        return "• the warm model is on here and stopped with `okl warm stop`; `okl warm start` resumes it", False
    return "", False


def decision_setting(env: str | None, configured: Any) -> str:
    """How `check` turns candidates into a briefing (#291, REPORT §4w, §4y): OKL_DECISION wins
    over the config's `decision`; decide.DEFAULT ("tiered": the calibrated line's lessons in
    full and the rest of what matched one line each) unless one names another setting."""
    raw = env if env not in (None, "") else configured
    if raw in (None, ""):
        return decide.DEFAULT
    raw = str(raw).strip().lower()
    decide.check_setting(raw)
    return raw


class Client:
    """Uniform surface over local-store and remote-service modes."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        set_up = config is not None or _find_config() is not None
        self.config = config if config is not None else load_config()
        self.service_url = os.environ.get("OKL_SERVICE_URL") or self.config.get("service_url")
        self.repo = self.config.get("repo") or Path.cwd().name
        self.interests = self.config.get("interests") or []
        self.hybrid = hybrid_setting(os.environ.get("OKL_HYBRID"), self.config.get("hybrid"))
        self.index = False   # the index arm (REPORT §4r): set per call by `okl check --index`
        self.near_misses = False   # the near-miss arm (REPORT §4s): `okl check --near-misses`
        self.rerank = rerank_setting(os.environ.get("OKL_RERANK"), self.config.get("rerank"))
        self.decision = decision_setting(os.environ.get("OKL_DECISION"), self.config.get("decision"))
        # This repo's standing lessons, named on every task briefing (REPORT §4am; `okl standing`).
        # OKL_STANDING=0 leaves them out, for a measurement of the briefing without them.
        self.standing: list[str] = ([] if os.environ.get("OKL_STANDING") == "0" else
                                    [str(i).strip() for i in self.config.get("standing") or [] if str(i).strip()])
        self.warm = warm_setting(os.environ.get("OKL_WARM"), self.config.get("warm"))
        # The review after writing (`okl check --change`; REPORT §4at): the Stop hook asks for it
        # unless the config's `review_after_writing` turns it off; OKL_REVIEW_AFTER_WRITING=1 or 0
        # overrides the config for one session.
        self.review_after_writing = review_setting(os.environ.get("OKL_REVIEW_AFTER_WRITING"),
                                                   self.config.get("review_after_writing"), set_up)
        self._store: Store | None = None
        self._named_target = False   # see for_service

    @classmethod
    def for_service(cls, url: str, token: str | None = None) -> Client:
        """A client of the service at `url`, with `token`, whatever the environment names:
        the target `okl push` copies to. OKL_SERVICE_URL and OKL_TOKEN belong to the service a
        repo reads, and a push that honoured them would send one service's token to another."""
        client = cls({"service_url": url, **({"token": token} if token else {})})
        client.service_url = url
        client._named_target = True
        return client

    @property
    def review_pick(self) -> int | str:
        """How many lessons the review after writing checks (`pick_setting`): `review_pick`, or
        OKL_REVIEW_PICK for one session. Read when a review asks, not when the client is built: a
        mistyped one stopped every command, `okl check --task` and `okl init` too (#584)."""
        return pick_setting(os.environ.get("OKL_REVIEW_PICK"), self.config.get("review_pick"))

    @property
    def model_wait(self) -> float | None:
        """How long the local models may take over a briefing (`model_wait_setting`), read when a
        briefing asks, as review_pick is: a mistyped one must not stop every command."""
        return model_wait_setting(os.environ.get("OKL_MODEL_WAIT"), self.config.get("model_wait"))

    @property
    def review_log(self) -> bool:
        """Whether the review log may write (`review_log_setting`). Read when asked, not when the
        client is built: a setting okl cannot read must stop the log, not every command."""
        return review_log_setting(os.environ.get("OKL_REVIEW_LOG"), self.config.get("review_log"))

    @property
    def mode(self) -> str:
        """Where operations go: "remote" when a service URL is set, else "local"."""
        return "remote" if self.service_url else "local"

    @property
    def configured(self) -> bool:
        """True when a store has been named: by `okl init`, a service URL, or
        OKL_DATABASE_URL.

        Naming the database counts as configuring one. Leaving it out made the commands
        disagree — `record` honoured the variable and wrote, while `check` refused as
        unconfigured, so you could write to a store you were denied a read from.

        Safe because the thing this guard was written for is caught downstream anyway:
        `core.check` reports an empty store as EMPTY / "proves nothing" rather than clean.
        What it still protects is the bare directory where nothing has been named at all,
        where `_local_store` refuses rather than invent a database.
        """
        return bool(self.service_url) or store_url() is not None

    def _local_store(self) -> Store:
        if self._store is None:
            # OKL_DATABASE_URL wins when set. Store has honoured it since v0.1 and the
            # service passes it through, but this method used to build a config-adjacent
            # sqlite URL unconditionally — so every CLI command ignored it. Pointing the
            # variable at Postgres and running `okl record` wrote to a local file instead,
            # silently, which is the worst shape a storage bug can take: you are told the
            # record landed, and it landed somewhere else.
            # Otherwise the local store lives next to the config (store_url). With no config
            # there is no store, and this used to invent one as ./okl.db: `okl record` and
            # `okl seed` then exited 0 having written lessons where no hook, check or CI job
            # ever looks (#117). Refusing here covers every command at once.
            url = store_url()
            if url is None:
                raise OKLNotConfiguredError(
                    "not configured: no .okl/config.json here or in any parent directory, "
                    "and neither OKL_SERVICE_URL nor OKL_DATABASE_URL is set, so there is "
                    "no store to use. Run `okl init` here, or `okl connect <url>`.")
            self._store = Store(url)
        return self._store

    def _remote_url(self, path: str) -> str:
        """Absolute URL for `path` on the configured service.

        Every remote call reaches here, so the "a service is configured" invariant is
        asserted once instead of being assumed at four call sites. Reaching it without a
        service_url is a programming error — the caller checked `mode` wrongly — not a
        user-facing condition, so it raises rather than degrading to a local read.
        """
        if not self.service_url:
            raise RuntimeError("no service configured; this path is only valid in remote mode")
        # The URL comes from .okl/config.json or an env var, so its scheme is input.
        # urlopen honours file:// and ftp://, which would turn "read from the shared
        # service" into "read a local file the caller chose" — checked here, once, rather
        # than trusted at four call sites.
        if not self.service_url.startswith(("http://", "https://")):
            raise ValueError(
                f"service_url must be http:// or https://, got {self.service_url!r}")
        return self.service_url.rstrip("/") + path

    def _authorize(self, req: _req.Request) -> None:
        """Attach the bearer token, if one is configured.

        One place, because both verbs need it: the token used to go on POSTs only, which
        was survivable only while the service left reads open. When reads were gated,
        every GET started 401-ing and surfaced as "unreachable" — an outage, for a
        credential problem.
        """
        token = self.config.get("token") if self._named_target else \
            os.environ.get("OKL_TOKEN") or self.config.get("token")
        if token:
            # Unredirected: urllib copies ordinary headers onto a redirect, to any host and over
            # plain http, so a service answering 302 to another place would hand that place the
            # token (found by the CodeRabbit CLI review of okl push, #505).
            req.add_unredirected_header("Authorization", f"Bearer {token}")

    # -- HTTP helper (stdlib only; fails CLOSED — raises, never returns empty) --
    def _post(self, path: str, payload: dict) -> dict:
        return _bounded(self._remote_url(path), lambda: self._post_now(path, payload))

    def _post_now(self, path: str, payload: dict) -> dict:
        url = self._remote_url(path)
        data = json.dumps(payload).encode()
        # _remote_url has already rejected any scheme but http/https
        req = _req.Request(url, data=data,  # noqa: S310
                           headers={"Content-Type": "application/json"})
        self._authorize(req)
        try:
            with _req.urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp:  # noqa: S310
                body = _body(resp)
        except HTTPError as e:
            # The service answered — so this is NOT "unreachable". A 4xx is the caller's
            # error and must surface its detail (found by E2E: an unknown-tag 400 was
            # reported to the agent as an outage). An HTTPError owns the response, socket
            # and all, so it is closed here: R1 made 400s and 404s routine, and the leak
            # failed the 3.14 suite on ResourceWarning.
            with e:
                try:
                    detail = json.loads(_body(e)).get("detail", "")
                except Exception:  # noqa: BLE001
                    detail = ""
            if 400 <= e.code < 500:
                raise OKLRejectedError(f"OKL service rejected the request ({e.code}): {detail or e.reason}",
                                       status=e.code, detail=detail) from e
            raise OKLUnreachableError(f"OKL service error at {url}: {e.code} {detail or e.reason}") from e
        except URLError as e:
            raise OKLUnreachableError(f"OKL service unreachable at {url}: {e}") from e
        except (OSError, http.client.HTTPException) as e:   # after URLError, an OSError too
            raise _no_answer(url, e) from e
        return _json_reply(url, body)

    # -- operations ---------------------------------------------------------
    def _post_check(self, payload: dict[str, Any]) -> dict:
        """POST /check, once more with the previous default when a service that knows `decision`
        but not "tiered" refuses it (a 422 naming both): a briefing must not fail on what the
        service cannot run, and the answer then says which decision ran (review on #299). Any
        other refusal stands."""
        try:
            return self._post("/check", payload)
        except OKLRejectedError as e:
            if payload.get("decision") != "tiered" or e.status != 422 or "decision" not in str(e) \
                    or "tiered" not in str(e):
                raise
            return self._post("/check", {**payload, "decision": "calibrated"})

    def check(self, task: str, repo: str | None = None, limit: int | None = None,
              paths: list[str] | None = None, *, log: bool = True) -> dict:
        """The briefing for starting `task` in `repo` (default: this repo), as core.check returns it.

        With `paths`, the lessons that govern those files instead, as core.check_paths returns
        them (#94): the question an agent asks before it reads or edits one. Each path is taken
        as git takes it, relative to the working directory unless absolute, and made relative to
        this repo's root; one outside the repo is left out, since none of its lessons governs
        it, and listed under `outside_repo`.

        The briefing is logged as exposure (`okl metric`); `log=False` asks for it unlogged, for
        a caller that briefs no agent (okl intake). An older service ignores that and logs.

        Lessons whose governed code changed since their last check come back marked.
        Over a shared service, raises ValueError when the service rejects the request (any
        4xx, such as a 401 for a missing token) and OKLUnreachableError when it cannot be
        reached, fails on its side (a network error or any 5xx) or has not answered in
        _CHECK_WAIT_S, for the whole briefing.
        """
        waiting = _UNTIL.set(time.monotonic() + _CHECK_WAIT_S)
        try:
            return self._check(task, repo, limit, paths, log=log)
        finally:
            _UNTIL.reset(waiting)

    def _check(self, task: str, repo: str | None, limit: int | None, paths: list[str] | None, *, log: bool) -> dict:
        """check(), inside the time it may wait for a shared service."""
        repo = repo or self.repo
        root = project_root()
        if paths is not None:
            return self._check_files(repo, paths, root, log=log)
        payload = {"repo": repo, "task": task, "interests": self.interests or None,
                   "hybrid": self.hybrid, "index": self.index, "near_misses": self.near_misses,
                   "rerank": self.rerank, "decision": self.decision}
        if limit is not None:
            payload["limit"] = limit
        if not log:
            payload["log"] = False
        if self.mode == "remote":
            result = self._post_check(payload)
            # An older service drops a request field it does not know and answers an ordinary
            # briefing; a caller who asked for the index or the near misses must not read
            # that as "none" (review on #270).
            for wanted, key in ((self.index, "index"), (self.near_misses, "near_misses")):
                # A missing key and a null are the same answer: not the list that was asked for.
                if wanted and not isinstance(result.get(key), list):
                    raise OKLRejectedError(_TOO_OLD.format(what=f"answers `{key}` on /check"), status=404)
            # An older service drops `decision` too, and answers by the floor. Every client sends
            # a decision, so refusing as above would refuse every check in every repo until the
            # service is upgraded; a briefing must not fail on what the service cannot run (the
            # hybrid arm's rule), so the result says which decision answered (review on #292).
            answered = result.get("decision") or "floor"
            if answered != self.decision:
                result["decision_unavailable"] = (f"the service answered by the {answered} decision, not "
                                                  f"{self.decision}: it predates it; upgrade the service")
            result["decision"] = answered
            if self.warm:
                # The warm model is this machine's process; a shared service has none and its
                # request has no such field, so say so rather than brief as if it ran (review on #300).
                result.update(warm=False, warm_unavailable="a shared service does not run the warm model")
        else:
            kw: dict[str, Any] = {"interests": self.interests, "hybrid": self.hybrid, "index": self.index,
                                  "near_misses": self.near_misses, "rerank": self.rerank,
                                  "decision": self.decision, "warm": self.warm, "model_wait": self.model_wait}
            if limit is not None:
                kw["limit"] = limit
            store = self._local_store()
            result = core.check(store, repo, task, **kw)
            if result.get("warm_reason") == "not_running":
                result["warm_unavailable"] = _revive_warm(result["warm_unavailable"])
        self._add_standing(result, repo)
        spent = os.environ.get("OKL_HOOK_SPENT_S", "")   # set by the prompt hook, in whole seconds
        # Mark briefed lessons whose code changed since their last check (#93). Done here,
        # not in core, because only the client has this repo's checkout: a shared service
        # answering /check has no git history to compare against.
        drift.annotate_briefing(result, repo, str(root), spent_s=_waited_for_git()
                                + (float(spent) if re.fullmatch("[0-9]{1,6}", spent) else 0.0))
        if self.mode != "remote" and log:
            # Over a shared service the service logs the briefing it answers; locally, the
            # client is the only one who sees it (#129). Logged after the drift marks, so
            # the log keeps which briefed lessons were stale at the time (#252).
            core.record_briefing(store, repo, result)
        return result

    def _add_standing(self, result: dict, repo: str) -> None:
        """Name this repo's standing lessons in a task briefing (core.add_standing). Read by id,
        locally or from the service; one that cannot be read is skipped, and a service too old to
        answer by id is said, since a briefing must not fail on what the service cannot do."""
        if not self.standing:
            return
        lessons: list[Node] = []
        built: dict[str, Any] = {}      # which were built on a retired lesson (#230)
        for node_id in self.standing:
            try:
                if self.mode == "remote":
                    found = self.get(node_id, repo)
                    built[node_id] = (found or {}).get("built_on_retired")
                    node = Node(**{k: v for k, v in found.items() if k in Node.__dataclass_fields__}) if found else None
                else:
                    node = self._local_store().get_node(node_id)
            except (OKLRejectedError, OKLUnreachableError) as e:
                result["standing_unavailable"] = f"the standing lessons could not be read ({e})"
                return
            if node is not None:
                lessons.append(node)
        core.add_standing(result, lessons, repo)
        if self.mode != "remote" and lessons:
            built = core.built_on_retired(self._local_store(), [n.id for n in lessons], f"repo:{repo}")
        for entry in result.get("standing") or []:
            entry.update({"built_on_retired": built[entry["id"]]} if built.get(entry["id"]) else {})

    def _check_files(self, repo: str, paths: list[str], root: Path, *, log: bool = True) -> dict:
        """check() with `paths`: the governing lessons, marked by drift, and logged as a briefing
        unless `log` is False."""
        if not paths:
            raise ValueError("no paths given: nothing was checked")
        result = self._check_paths(repo, paths, root, log=log)
        drift.annotate_briefing(result, repo, str(root), spent_s=_waited_for_git())
        if self.mode != "remote" and log:
            core.record_briefing(self._local_store(), repo, result)
        return result

    def _check_paths(self, repo: str, paths: list[str], root: Path, *, log: bool = True) -> dict:
        """core.check_paths over this repo's view, locally or from the service, with the paths
        made repo-relative and those outside the repo listed apart."""
        inside, outside = _repo_relative(paths, root)
        if self.mode == "remote" and not inside:
            # The service refuses an empty list, and nothing outside the repo can be governed:
            # answer as a local store would, rather than report a refusal (CodeRabbit sweep 6).
            result = core.no_paths_answer(repo)
        elif self.mode == "remote":
            result = self._post("/check", {"repo": repo, "task": "", "paths": inside,
                                           **({} if log else {"log": False})})
            # An older service drops a field it does not know and briefs an empty task: never
            # read that as "nothing governs this file".
            if not isinstance(result.get("paths"), list):
                raise OKLRejectedError(_TOO_OLD.format(what="answers `paths` on /check"), status=404)
        else:
            result = core.check_paths(self._local_store(), repo, inside)
        if outside:
            result["outside_repo"] = outside
        return result

    def record(self, **kwargs: Any) -> str:
        """Record a lesson and return its id; takes core.record's keyword fields.

        `repo` defaults to this repo. Raises ValueError when the lesson is rejected,
        e.g. for an unknown tag or a bad scope.
        """
        # Default the repo in BOTH modes: `--scope repo` needs it to become repo:<name>,
        # and the remote path used to skip this (found by E2E: 400 on every repo-scoped record).
        # `setdefault` is not enough: callers that pass every field explicitly (the MCP
        # tools do) send repo=None, so the key EXISTS and setdefault leaves the None in
        # place. Found by live-testing the MCP server: every scope="repo" record failed.
        if kwargs.get("repo") is None:
            kwargs["repo"] = self.repo
        if self.mode == "remote":
            # None means "not given": the service has defaults for every optional field,
            # and a null where it expects a boolean (replace) is a 422 (review of okl R1).
            body = {k: v for k, v in kwargs.items() if v is not None}
            if body.get("id") and not (body.get("replace") or body.get("keep_verification")):
                self._require_refusing_service()
            try:
                return self._post("/record", body)["id"]
            except OKLRejectedError as e:
                # The same refusal as in local mode, so every caller can tell it apart
                # from any other rejected write.
                if e.status == 400 and "already exists" in str(e):
                    raise core.LessonExistsError(str(e)) from e
                raise
        return core.record(self._local_store(), **kwargs)

    def _require_refusing_service(self) -> None:
        """Refuse to record an id against a service that would silently overwrite it.

        A service older than okl's refusal (R1) ignores `replace` and replaces the lesson,
        proof and all, which is the defect R1 fixed. It also lacks GET /node, so asking for
        any lesson tells the two apart: a 404 is the old service.
        """
        try:
            self._get("/node/-")
        except OKLRejectedError as e:
            if e.status == 404:
                raise OKLRejectedError(_TOO_OLD.format(what="refuses to overwrite an "
                                                            "existing id"), status=404) from e
            raise

    def update(self, node_id: str, **fields: Any) -> dict:
        """Change the given fields of a lesson, keep the rest and its proof, and return it.

        Takes core.update's fields: None leaves one alone, "" clears an optional one. The
        proof is cleared only when the governed files change. Raises ValueError for an
        unknown id or a rejected value.
        """
        if self.mode == "remote":
            try:
                return self._post("/update", {"id": node_id, "repo": self.repo,
                                              "fields": {k: v for k, v in fields.items()
                                                         if v is not None}})
            except OKLRejectedError as e:
                if e.status == 404:
                    raise OKLRejectedError(_TOO_OLD.format(what="has okl update"),
                                           status=404) from e
                raise
        return core.update(self._local_store(), node_id, repo=self.repo, **fields)

    def retire(self, node_id: str, reason: str, by: str | None = None,
               obsolete: bool = False) -> dict:
        """Retire a lesson with a reason: wrong (the default), replaced `by` another, or
        `obsolete`. Returns the lesson; raises ValueError for anything core.retire refuses."""
        if self.mode == "remote":
            try:
                return self._post("/retire", {"id": node_id, "reason": reason, "by": by,
                                              "obsolete": obsolete})
            except OKLRejectedError as e:
                if e.status == 404:
                    raise OKLRejectedError(_TOO_OLD.format(what="has okl retire"),
                                           status=404) from e
                raise
        return core.retire(self._local_store(), node_id, reason, by=by, obsolete=obsolete)

    def log_check(self, node_id: str, *, passed: bool, command: str, outcome: str,
                  expect: str | None = None, commit: str | None = None,
                  seconds: float | None = None, covers: str | None = None) -> None:
        """Keep one run of a lesson's check, pass or fail, how long it took, and what the check
        is claimed to cover (core.log_check). Raises ValueError for a run it refuses, or for a
        service too old to keep them, or too old to keep the claim."""
        if self.mode == "remote":
            run = {"id": node_id, "passed": passed, "command": command, "outcome": outcome,
                   "expect": expect, "commit": commit}
            if covers is not None:
                run["covers"] = covers   # sent only when claimed, so an older service is not sent a field it refuses
            try:
                self._post_check_run(run, seconds)
            except OKLRejectedError as e:
                if e.status == 404:
                    raise OKLRejectedError(_TOO_OLD.format(what="keeps check runs"),
                                           status=404) from e
                raise
            return
        core.log_check(self._local_store(), node_id, passed=passed, command=command,
                       outcome=outcome, expect=expect, commit=commit, seconds=seconds, covers=covers)

    def _post_check_run(self, run: dict[str, Any], seconds: float | None) -> None:
        """POST /check-run with the run's time, and once more without it when a service from
        before #467 refuses the field (its request model is closed: a 422 naming `seconds`). The
        run is the record; its time only lets `okl on-edit add --quick` offer it, so a run kept
        untimed is kept as one never timed, which --quick never approves. Any other refusal
        stands. Which field was refused is read from the 422's structured detail, never its
        message: a reworded or translated message must not turn a kept run into a lost one."""
        try:
            self._post("/check-run", run if seconds is None else {**run, "seconds": seconds})
        except OKLRejectedError as e:
            # A claim the person made is never dropped to get the run kept: a service from before
            # #524 refuses the field, and the run then reaches it with no claim only if they ask
            # again without one.
            if e.status == 422 and _refuses_field(e.detail, "covers"):
                raise OKLRejectedError(_TOO_OLD.format(what="keeps what a check covers"), status=422) from e
            if seconds is None or e.status != 422 or not _refuses_field(e.detail, "seconds"):
                raise
            self._post("/check-run", run)

    def get(self, node_id: str, repo: str | None = None) -> dict | None:
        """One lesson by id, or None if there is none, as `repo` may read it (core.get)."""
        if self.mode == "remote":
            # A missing lesson is {"node": null}, never a 404: a service too old to have
            # this route answers 404, and that must not read as "no such lesson".
            try:
                return self._get(f"/node/{quote(node_id, safe='')}" + (f"?repo={quote(repo, safe='')}" if repo else ""))["node"]
            except OKLRejectedError as e:
                if e.status == 404:
                    raise OKLRejectedError(_TOO_OLD.format(what="has okl show"),
                                           status=404) from e
                raise
        return core.get(self._local_store(), node_id, repo)

    def search(self, query: str, scope: str | None = None,
               node_types: list[str] | None = None, limit: int = 25) -> list[dict]:
        """Lessons matching `query`, best first, optionally limited to a scope and node types."""
        if self.mode == "remote":
            return self._post("/search", {"query": query, "scope": scope,
                                          "node_types": node_types, "limit": limit})["results"]
        return core.search(self._local_store(), query, scope, node_types, limit)

    def link(self, src: str, rel: str, dst: str) -> None:
        """Join two lessons with a typed edge, `src -rel-> dst`.

        An unknown relation raises ValueError, locally or over a shared service.
        """
        if self.mode == "remote":
            self._post("/link", {"src": src, "rel": rel, "dst": dst})
            return
        core.link(self._local_store(), src, rel, dst)

    def unlink(self, src: str, rel: str, dst: str) -> None:
        """Remove the typed edge `src -rel-> dst`. ValueError when there is none."""
        if self.mode == "remote":
            try:
                self._post("/unlink", {"src": src, "rel": rel, "dst": dst})
            except OKLRejectedError as e:
                if e.status == 404:
                    raise OKLRejectedError(_TOO_OLD.format(what="removes a link"), status=404) from e
                raise
            return
        core.unlink(self._local_store(), src, rel, dst)

    def verify(self, node_id: str, evidence: str, commit: str | None = None) -> dict:
        """Mark a lesson verified and return it as a dict.

        `evidence` names the check that passed; `commit` is the git HEAD it passed at,
        which drift compares against. Raises ValueError for an unknown id, empty evidence or
        a commit that is not a git object name.
        """
        if self.mode == "remote":
            # A service older than #102 drops `commit` (pydantic ignores unknown fields),
            # and drift then falls back to comparing times: degraded, never wrong.
            return self._post("/verify", {"id": node_id, "evidence": evidence, "commit": commit})
        return core.verify(self._local_store(), node_id, evidence, commit)

    def recurrence_report(self) -> dict | None:
        """The coverage-aware report, or None from a service too old to compute one --
        in which case the caller must say coverage is unknown, not assume it is fine."""
        if self.mode == "remote":
            return self._get("/metric/recurrence").get("report")
        return core.recurrence_report(self._local_store())

    def exposure_report(self) -> dict | None:
        """Which lessons this repo's briefings have shown (#129), or None from a service
        too old to report it, in which case the caller says exposure is unknown."""
        if self.mode == "remote":
            query = urlencode({"repo": self.repo, "interests": ",".join(self.interests or [])})
            try:
                return self._get(f"/metric/exposure?{query}").get("report")
            except OKLRejectedError as e:
                if e.status == 404:
                    return None
                raise
        return core.exposure_report(self._local_store(), self.repo, self.interests)

    def hygiene_report(self) -> dict | None:
        """Stale-use and over-scope rates for this repo (#252), or None from a service too
        old to report them, in which case the caller says hygiene is unknown."""
        if self.mode == "remote":
            try:
                return self._get(f"/metric/hygiene?{urlencode({'repo': self.repo})}").get("report")
            except OKLRejectedError as e:
                if e.status == 404:
                    return None
                raise
        return core.hygiene_report(self._local_store(), self.repo)

    def recurrence(self) -> list[dict]:
        """The v0.5 flat rows, kept for callers written against that release. Both modes
        read the one report: remote through the legacy keys the service derives from it,
        local through the same derivation."""
        if self.mode == "remote":
            return self._get("/metric/recurrence")["recurrence_after_arming"]
        return core.recurrence_rows(core.recurrence_report(self._local_store()))

    def push_to(self, target: Client, *, dry_run: bool = False) -> dict[str, int]:
        """Copy this repo's local lessons and edges to the service `target` names, one way, and
        say how many were sent and how many were already there unchanged (`okl push`).

        The local store stays the source of truth: nothing is read back into it, and nothing on
        the service is deleted: a retired lesson's status is copied, and a link removed here with
        `okl link --remove` stays on the service.
        Only rows that differ from the service's are sent, so a push with nothing new writes
        nothing: it reads the lessons, the edges, and the record of each retired lesson. With
        `dry_run` nothing is sent. Raises ValueError where this repo has no local
        store, and OKLRejectedError where the service is too old to take a push."""
        if self.mode == "remote":
            raise ValueError("this repo reads a shared service (OKL_SERVICE_URL or `okl connect`), so it has "
                             "no local store to push")
        store = self._local_store()      # before any request: with no store there is nothing to send
        try:
            there = {r["id"]: r for r in _okl_rows(target._get("/nodes"), "nodes", ("id",), "GET /nodes")}
            edges_there = {(e["src"], e["rel"], e["dst"], e["created_at"]) for e in target._all_edges()}
        except OKLRejectedError as e:
            if e.status != 404:
                raise
            raise OKLRejectedError(_TOO_OLD.format(what="takes a push (/edges and /sync)"), status=404) from e
        mine = [asdict(n) for n in store.all_nodes()]
        nodes = _lessons_to_push(store, target, mine, there)
        edges, skipped = _edges_to_push(store, edges_there)
        if not dry_run:
            _send(target, _batches(store, nodes, edges), len(nodes) + len(edges))
        lessons = len({n["id"] for n in nodes})      # a declaration sent live first, then retired, is one
        return {"nodes": lessons, "edges": len(edges), "unchanged": len(mine) - lessons, "skipped_edges": skipped}

    def _all_edges(self) -> list[dict[str, Any]]:  # the rows are checked by _okl_rows
        """Every edge the service holds, read a page at a time: the service caps a page."""
        out: list[dict[str, Any]] = []
        while True:
            page = self._get(f"/edges?{urlencode({'offset': len(out)})}")
            rows = _okl_rows(page, "edges", ("src", "rel", "dst", "created_at"), "GET /edges")
            count = page.get("count")
            if isinstance(count, bool) or not isinstance(count, int):    # compared below: a text died as a TypeError
                raise OKLRejectedError("the push target answered GET /edges with something that is not an okl "
                                       f"service's (count is {count!r}, not a whole number): is the URL an okl service?")
            out += rows
            if not rows or len(out) >= count:
                return out

    def all_nodes(self) -> list[Node]:
        """Return every node in the store, unfiltered (local store, or /nodes on a remote service).

        Used by the drift detector, which needs the node set locally but runs its
        git lookups against the working tree.
        """
        if self.mode == "remote":
            rows = self._get("/nodes")["nodes"]
            return [Node(**{k: v for k, v in r.items()
                            if k in Node.__dataclass_fields__}) for r in rows]
        return self._local_store().all_nodes()

    def _get(self, path: str) -> dict:
        return _bounded(self._remote_url(path), lambda: self._get_now(path))

    def _get_now(self, path: str) -> dict:
        # The token goes on GETs too. It used to go only on POSTs, which was survivable
        # only because the service left reads open; once reads are gated, an unauthenticated
        # GET makes drift detection (/nodes) and the recurrence metric fail against every
        # private deployment — and a 401 here surfaces as "unreachable", i.e. as an outage.
        url = self._remote_url(path)
        # _remote_url has already rejected any scheme but http/https
        req = _req.Request(url)  # noqa: S310
        self._authorize(req)
        try:
            with _req.urlopen(req, timeout=_HTTP_TIMEOUT_S) as resp:  # noqa: S310
                body = _body(resp)
        except HTTPError as e:
            e.close()   # it owns the response and its socket; see _post
            if 400 <= e.code < 500:
                # A push target takes only the token named for it (for_service), never OKL_TOKEN,
                # so its 401 advice names --token (review of #505: the hint sent people to a
                # variable the push ignores).
                hint = ("If this is 401, give the push its token: okl push --token <token>."
                        if self._named_target else
                        "If this is 401, set OKL_TOKEN or add \"token\" to .okl/config.json.")
                raise OKLRejectedError(
                    f"OKL service rejected the request ({e.code} {e.reason}). {hint}",
                    status=e.code) from e
            raise OKLUnreachableError(f"OKL service error at {url}: {e.code} {e.reason}") from e
        except URLError as e:
            raise OKLUnreachableError(f"OKL service unreachable at {url}: {e}") from e
        except (OSError, http.client.HTTPException) as e:   # after URLError, an OSError too
            raise _no_answer(url, e) from e
        return _json_reply(url, body)


# For a 404 from a route a service older than R1 lacks: say so, rather than leave the
# person reading "404 Not Found" as a missing lesson or an outage.
def _repo_relative(paths: list[str], root: Path) -> tuple[list[str], list[str]]:
    """Each path as the repo names it from its root (`src/a.py`), and the ones outside it. A
    relative path is taken from the working directory, as git takes it."""
    base, inside, outside = root.resolve(), [], []
    for p in paths:
        # `..` and `.` are folded and the directory resolved, but the file is not followed: a
        # tracked symlink is governed by its own name, as git tracks it.
        full = Path(os.path.normpath(Path(p) if Path(p).is_absolute() else Path.cwd() / p))
        try:
            inside.append((full.parent.resolve() / full.name).relative_to(base).as_posix())
        except ValueError:
            outside.append(p)
    return inside, outside


_TOO_OLD = ("the OKL service is older than this okl client and nothing was changed: it "
            "predates the version that {what}. Upgrade the service to match.")


def _bounded(url: str, ask: Callable[[], Any]) -> Any:
    """What `ask` returns or raises, waited for no longer than the briefing being made may take
    (_UNTIL); outside a briefing, `ask` itself.

    On a thread, since nothing else bounds all of a request: urllib's timeout is for each connect and
    each read, and a name lookup has none. A request given up on ends at its next read (_body), or
    where its headers do, and never keeps the process from exiting."""
    until = _UNTIL.get()
    if until is None:
        return ask()
    given_up = OKLNoAnswerError(f"OKL service unreachable at {url}: no full reply came within the "
                                f"{_CHECK_WAIT_S:g} s a briefing waits for it")
    left = until - time.monotonic()
    if left <= 0:   # an earlier request of the briefing took it all: this one is not sent
        raise given_up
    answer: queue.SimpleQueue[tuple[Any, BaseException | None]] = queue.SimpleQueue()

    def run() -> None:
        try:
            answer.put((ask(), None))
        except BaseException as e:  # noqa: BLE001 - raised again by the caller, whatever it is
            answer.put((None, e))
    # in a copy of this context, so that _body, over there, knows when to stop
    threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True, name="okl-request").start()
    try:
        value, error = answer.get(timeout=left)
    except queue.Empty:
        raise given_up from None
    if error is not None:
        raise error
    return value


def _body(resp: Any) -> bytes:
    """All of a reply. In a briefing, read as it comes, and dropped once the briefing has stopped
    waiting (_bounded): each reply still trickling in would keep a thread and a socket of a process
    that briefs for hours, as okl's MCP server does (CodeRabbit on the pull request for #635)."""
    until = _UNTIL.get()
    if until is None:
        return resp.read()
    parts = []
    while chunk := resp.read1(1 << 16):
        parts.append(chunk)
        if time.monotonic() >= until:
            raise TimeoutError
    whole, promised = b"".join(parts), resp.headers.get("Content-Length") or ""
    if promised.isdecimal() and len(whole) < int(promised):   # read() raises this; read1 does not
        raise http.client.IncompleteRead(whole, int(promised) - len(whole))
    return whole


def _no_answer(url: str, e: OSError | http.client.HTTPException) -> OKLNoAnswerError:
    """The service took the request and no usable answer came back: it stalled past the
    timeout, dropped the connection, or replied with something that is not HTTP.

    urllib wraps a failure to connect or to send in URLError; these come later, from
    reading the reply, as a bare TimeoutError, ConnectionResetError, RemoteDisconnected,
    BadStatusLine or IncompleteRead. They escaped `okl check` as a traceback and exit 1
    (okl review R10). They are an outage like any other, so the callers that fail closed
    on OKLUnreachableError fail closed on them too.
    """
    if isinstance(e, TimeoutError):
        cause = f"no full reply came within {_HTTP_TIMEOUT_S} s"
    elif isinstance(e, OSError):   # RemoteDisconnected is an HTTPException as well
        cause = f"the connection was dropped before a full reply ({str(e) or type(e).__name__})"
    else:
        # repr, and cut short: a banner from whatever answered on that port carries its own
        # line breaks and can run to 64 KB, and the CLI prints this as one line.
        cause = f"the reply was not HTTP or was cut short ({repr(e)[:200]})"
    return OKLNoAnswerError(f"OKL service unreachable at {url}: the request was sent, and {cause}")


def _json_reply(url: str, body: bytes) -> Any:
    """The service's 2xx reply, parsed.

    Something that is not okl can answer 200: a proxy's sign-in page, or a web app on the
    port OKL_SERVICE_URL names. json.loads raised a ValueError, which every caller reads
    as the service refusing the request ("OKL REFUSED THE CHECK"); nothing refused it, and
    after a write the service behind the page may have stored it (okl review R10). So it
    is no answer: an outage to every caller that fails closed, a "maybe" to a writer.
    """
    try:
        return json.loads(body)
    except ValueError as e:   # JSONDecodeError, and UnicodeDecodeError for bytes that are not text
        # One line, cut short: the CLI prints it under its refusal.
        shown = " ".join(body[:120].decode("utf-8", "replace").split())
        raise OKLNoAnswerError(
            f"OKL service unreachable at {url}: the request was sent, and the reply was not "
            f"JSON ({shown!r}); is something other than okl answering at this address?") from e


def _refuses_field(detail: Any, field: str) -> bool:
    """Whether a 422's structured detail, pydantic's list of errors, refused the input `field`:
    an error whose `loc` ends with it."""
    return isinstance(detail, list) and any(
        isinstance(d, dict) and isinstance(d.get("loc"), list) and d["loc"][-1:] == [field] for d in detail)


def _lessons_to_push(store: Store, target: Client, mine: list[dict[str, Any]],
                     there: dict[str, Any]) -> list[dict[str, Any]]:
    """The local lessons the copy lacks or holds otherwise, in the order the copy can take them."""
    # A lesson goes after the replacement its retirement names: the copy refuses a superseded
    # lesson whose replacement it does not hold, as `okl retire` does (core.import_rows).
    named = {r["id"]: past[-1].by for r in mine if r.get("status") == "superseded"
             and (past := store.retirements(r["id"])) and past[-1].by}

    def lacks_why(row: dict[str, Any]) -> bool:
        # `okl retire` again on a lesson already retired, with another reason or replacement, logs a
        # new retirement and leaves the lesson's own row as it was: the comparison of rows calls it
        # unchanged, and the copy kept the old record for good. The lesson goes again, with its
        # retirements; the copy logs each once (core.import_rows, Store.copy_retirement).
        if row["status"] not in RETIRED_STATUSES or not (ours := store.retirements(row["id"])):
            return False
        answer: Any = target._get(f"/node/{quote(row['id'], safe='')}")      # not necessarily okl's
        held = _okl_rows(answer.get("node") if isinstance(answer, dict) else None, "retirements",
                         RETIREMENT_FIELDS, "GET /node")
        kept = {tuple(r[f] for f in RETIREMENT_FIELDS) for r in held}
        return any(tuple(getattr(r, f) for f in RETIREMENT_FIELDS) not in kept for r in ours)
    changed = sorted((row for row in mine if not _same_row(row, there.get(row["id"])) or lacks_why(row)),
                     key=lambda r: r["id"])
    # Each after the declarations of its tags, live or retired, and a replacement before what it replaces
    # (core.import_order; CodeRabbit CLI review of #505, and the sweep before 0.21.0). A declaration that
    # waits for a lesson carrying its tag is in the list twice: live first, and retired after that lesson.
    declared = {str(r.get("title") or "") for r in there.values() if r.get("type") == "Vocabulary"}
    return core.import_order(changed, named, declared - {""})


def _edges_to_push(store: Store, edges_there: set[tuple[Any, ...]]) -> tuple[list[dict[str, Any]], int]:
    """The local edges the copy lacks, and how many were left out as ones the copy would refuse."""
    edges, skipped = [], 0
    for e in core.all_edges(store):
        if (e["src"], e["rel"], e["dst"], e["created_at"]) in edges_there:
            continue
        try:
            Edge(**e).validate()
        except ValueError:
            skipped += 1      # an edge an older okl kept (an empty end) that the copy would refuse, every
            continue          # push again: it is left out and counted, not allowed to block the rest
        edges.append(e)
    return edges, skipped


def _batches(store: Store, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The /sync requests: at most _PUSH_ROWS lessons each, with the retirements of the retired ones
    (the copy refuses a lesson it holds live arriving retired without one) under the copy's cap on a
    request, then the edges."""
    batches: list[dict[str, Any]] = []
    older: list[dict[str, Any]] = []
    for row in nodes:
        reasons = ([asdict(r) for r in store.retirements(row["id"])]
                   if row.get("status") in RETIRED_STATUSES else [])
        # More than one request holds: the newest go with the lesson, since they say its status, and the
        # rest follow in requests of their own once the copy holds it. One lesson's whole history in one
        # request was refused for good, and every push stopped there (the sweep before 0.21.0). The copy
        # reads retirements by time, then arrival, so the cut never parts two of one millisecond: the
        # older, arriving later, would read as the newer. Only more than a request of one millisecond can.
        cut = max(len(reasons) - core.IMPORT_MAX_ROWS, 0)
        while 0 < cut < len(reasons) and reasons[cut]["at"] == reasons[cut - 1]["at"]:
            cut += 1
        if cut == len(reasons):
            cut = len(reasons) - core.IMPORT_MAX_ROWS
        reasons, rest = reasons[cut:], reasons[:cut]
        older += rest
        last = batches[-1] if batches else None
        if (last is None or len(last["nodes"]) >= _PUSH_ROWS
                or len(last["retirements"]) + len(reasons) > core.IMPORT_MAX_ROWS):
            last = {"nodes": [], "edges": [], "retirements": []}
            batches.append(last)
        last["nodes"].append(row)
        last["retirements"] += reasons
    cap = core.IMPORT_MAX_ROWS
    batches += [{"nodes": [], "edges": [], "retirements": older[i:i + cap]} for i in range(0, len(older), cap)]
    return batches + [{"nodes": [], "edges": edges[i:i + _PUSH_ROWS]} for i in range(0, len(edges), _PUSH_ROWS)]


def _send(target: Client, batches: list[dict[str, Any]], total: int) -> None:
    """POST each batch to the copy's /sync, saying how far a push got when one is refused."""
    done = 0
    for batch in batches:
        try:
            _okl_synced(target._post("/sync", batch), batch)
        except (OKLRejectedError, OKLUnreachableError) as e:
            # A push that stops part-way has written the batches before this one. Say so: exit 2
            # alone read as "nothing was pushed", and the copy was half new. "At least": a refused
            # batch writes its rows before the bad one (core.import_rows).
            partly = (f"{e} (at least {done} of {total} row(s) were written before this; "
                      "`okl push` again sends only the rest)")
            if isinstance(e, OKLRejectedError):
                raise OKLRejectedError(partly, status=e.status, detail=e.detail) from e
            raise type(e)(partly) from e
        done += len(batch["nodes"]) + len(batch["edges"])


def _okl_rows(answer: Any, key: str, fields: tuple[str, ...], what: str) -> list[dict[str, Any]]:
    """The rows under `key` in a service's answer to `what`, each a dict holding `fields`, or
    OKLRejectedError when the answer is not an okl service's. A target answering 200 with other JSON
    (a gateway's {"status": "ok"}, a list) failed `okl push` with a traceback, exit 1, where it
    could not run, which is 2 (lesson n_e7988ff536fb, review of #505)."""
    rows = answer.get(key) if isinstance(answer, dict) else None
    # Each named field a plain value: the push keys sets and dicts by them, and a list there died
    # as "unhashable type", a traceback and exit 1 (lesson n_e7988ff536fb).
    if not isinstance(rows, list) or not all(
            isinstance(r, dict) and all(f in r and isinstance(r[f], (str, int, float, type(None))) for f in fields)
            for r in rows):
        raise OKLRejectedError(f"the push target answered {what} with something that is not an okl service's "
                               f"(no list of {key}, each with {', '.join(fields)}): is the URL an okl service?")
    return rows


def _okl_synced(answer: Any, batch: dict[str, Any]) -> None:
    """Raise OKLRejectedError unless `answer` is an okl service's count of the rows of `batch` it took.
    A 200 with other JSON (a gateway's {"status": "ok"}) said nothing of the rows, and the push
    went on to print "pushed" and exit 0 for a copy that may hold none of them (lesson n_e7988ff536fb)."""
    if not (isinstance(answer, dict) and answer.get("nodes") == len(batch["nodes"])
            and answer.get("edges") == len(batch["edges"])):
        raise OKLRejectedError("the push target answered POST /sync with something that is not an okl service's "
                               f"count of the rows it took ({answer!r}): is the URL an okl service?")


class OKLRejectedError(ValueError):
    """Raised when a shared service answered and refused the request (any 4xx, such as a
    401 for a missing token or a 400 for an unknown tag). The caller's mistake, not an
    outage; a ValueError, so the CLI's backstop still turns it into exit 2.

    `status` is the HTTP code, so a caller can tell a 404 from an older service that
    lacks a route apart from a 401 it must not paper over. `detail` is the service's
    structured answer (for a 422, pydantic's list of errors, each with the `loc` of the
    input it refused), so a caller can branch on what was refused rather than on the
    message's words.
    """

    def __init__(self, message: str, status: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


class OKLNotConfiguredError(ValueError):
    """Raised when a command needs a store and nothing names one: no .okl/config.json, no
    OKL_SERVICE_URL, no OKL_DATABASE_URL. A ValueError, so the CLI's backstop turns it
    into exit 2 ("could not run") with this message, never a write to a stray file."""


class OKLConfigClosedError(OKLNotConfiguredError):
    """Raised when this repo's .okl folder, or the config in it, is there and okl may not open it (#645).
    Exit 2, naming it: going on without it would use another repo's store and settings, or none."""


class OKLUnreachableError(RuntimeError):
    """Raised when a configured remote service can't be reached. Callers that
    gate work on OKL (the pre-task hook) must FAIL CLOSED on this — the
    merge-gate lesson: a check that silently returns 'nothing' is worse than
    no check."""


class OKLNoAnswerError(OKLUnreachableError):
    """Raised when a request reached the shared service and no usable answer came back.

    The request was sent before the answer was lost, so the service may have acted on it.
    Still an outage to every caller that fails closed; a caller that wrote (record, verify)
    must not tell the person the write was lost, or a retry stores it twice.
    """


# The pre-0.4 name. Kept as an alias because it is importable from a published
# release and appears in consumers' except clauses; the class is the same object,
# so `except OKLUnreachable` still catches what `raise OKLUnreachableError` throws.
OKLUnreachable = OKLUnreachableError
