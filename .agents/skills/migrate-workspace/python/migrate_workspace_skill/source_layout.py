"""Telling which layout the old workspace's tree has, and where its roots are.

Holds the ``detect-layout`` subcommand.
"""

from __future__ import annotations

import argparse
from typing import NamedTuple, Sequence

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.source_ssh import run_remote, shell_quote, ssh_target

LAYOUT_PRE_DECLUTTER = "pre-declutter"
LAYOUT_CURRENT = "current"
LAYOUT_UNKNOWN = "unknown"


class SourceRoots(NamedTuple):
    """Where the source workspace keeps its checkout, mngr state, and worktrees.

    ``layout`` is one of :data:`LAYOUT_PRE_DECLUTTER`, :data:`LAYOUT_CURRENT`, or
    :data:`LAYOUT_UNKNOWN`; ``reason`` names the evidence, so an unknown verdict
    is explainable rather than just unhelpful.
    """

    layout: str
    repo_root: str
    host_dir: str
    worktrees_dir: str
    reason: str


_PRE_DECLUTTER_ROOTS = SourceRoots(
    layout=LAYOUT_PRE_DECLUTTER,
    repo_root="/mngr/code",
    host_dir="/mngr",
    worktrees_dir="/mngr/worktree",
    reason="",
)
_CURRENT_ROOTS = SourceRoots(
    layout=LAYOUT_CURRENT,
    repo_root="/home/user/workspace",
    host_dir="/home/user/.mngr",
    worktrees_dir="/home/user/worktrees",
    reason="",
)


def detect_layout(existing_paths: Sequence[str]) -> SourceRoots:
    """Classify the source layout from which of a probe set of paths exist.

    ``existing_paths`` is the subset of :data:`LAYOUT_PROBE_PATHS` that the
    source actually has. The test is the tree itself, never a version string: the
    reorganization shipped in no ``minds-v*`` tag, and a 0.3.8 workspace carries
    no version marker on disk (``VERSION_HISTORY.md`` only appeared between 0.3.8
    and 0.3.9). Ambiguous or unrecognized evidence returns
    :data:`LAYOUT_UNKNOWN` -- the flow stops and asks rather than migrating from
    a tree it cannot describe.
    """
    present = set(existing_paths)
    is_current = "/home/user/workspace/system" in present
    is_pre = "/mngr/code/runtime" in present or "/mngr/code/supervisord.conf" in present
    if is_current and not is_pre:
        return _CURRENT_ROOTS._replace(
            reason="/home/user/workspace/system exists: the current three-way system/ layout"
        )
    if is_pre and not is_current:
        return _PRE_DECLUTTER_ROOTS._replace(
            reason="the repo root is /mngr/code with a runtime/ directory and a root supervisord.conf"
        )
    if is_current and is_pre:
        return _CURRENT_ROOTS._replace(
            layout=LAYOUT_UNKNOWN,
            reason="both layouts' markers are present; the source tree is mid-migration or hand-edited",
        )
    return _CURRENT_ROOTS._replace(
        layout=LAYOUT_UNKNOWN,
        reason="neither layout's markers are present; this may not be an Imbue Studio workspace checkout",
    )


# The paths whose existence decides the layout. Probed in one batched remote
# call (see ``cmd_detect_layout``) rather than one round trip each.
LAYOUT_PROBE_PATHS: tuple[str, ...] = (
    "/home/user/workspace/system",
    "/home/user/workspace/data",
    "/mngr/code/runtime",
    "/mngr/code/supervisord.conf",
)


# The data root under each layout's repo root.
DATA_DIR_BY_LAYOUT = {LAYOUT_CURRENT: "data", LAYOUT_PRE_DECLUTTER: "runtime"}


def cmd_detect_layout(args: argparse.Namespace) -> int:
    if cached(args, "layout.json"):
        return 0
    target = ssh_target(args)
    probe = "; ".join(
        f"[ -e {shell_quote(path)} ] && echo {shell_quote(path)}"
        for path in LAYOUT_PROBE_PATHS
    )
    existing = [
        line.strip() for line in run_remote(target, probe).splitlines() if line.strip()
    ]
    roots = detect_layout(existing)
    return emit(
        args,
        "layout.json",
        {
            "layout": roots.layout,
            "repo_root": roots.repo_root,
            "host_dir": roots.host_dir,
            "worktrees_dir": roots.worktrees_dir,
            "reason": roots.reason,
            "probed_present": existing,
        },
    )
