"""The environment okl asks git in, when the question is about one folder's own repository.

Git takes the repository from GIT_DIR and its like before it looks at the folder `-C` names. Another
repository's git hook sets them, and okl started from one answered about that repository: a config
that was not this repo's (#649), or a drift snapshot compared with another project's (#651). gh asks git which
repository it is in, and a lesson's own check may ask git anything, so both run in this environment too.
"""
from __future__ import annotations

import os
from pathlib import Path

# What git calls local to a repository (`git rev-parse --local-env-vars`), without the three that hold
# settings: a container passes safe.directory in those, and git refuses the repository without it. Listed
# here, not asked for, since a prompt waits for it; tests/test_which_config.py holds it to git's own list
# and the hooks to this one.
REPOSITORY_VARS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_INTERNAL_SUPER_PREFIX", "GIT_SHALLOW_FILE")


def git_env(folder: str | Path) -> dict[str, str]:
    """This environment, for asking git about the repository `folder` is in: without the variables that
    would name another one. Kept where no `.git` is at or above `folder`: there they are how git finds
    the repository at all (a bare one with its files elsewhere), not a leftover of someone's hook."""
    here = Path(folder).resolve()
    if not any(os.path.lexists(d / ".git") for d in (here, *here.parents)):
        return dict(os.environ)
    return {k: v for k, v in os.environ.items() if k not in REPOSITORY_VARS}
