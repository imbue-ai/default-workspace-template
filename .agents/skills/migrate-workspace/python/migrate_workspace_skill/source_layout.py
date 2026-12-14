"""Telling which layout the old workspace's tree has, and where its roots are.

Holds the ``detect-layout`` subcommand.
"""

from __future__ import annotations

import argparse
from typing import NamedTuple, Sequence

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.source_ssh import run_remote, shell_quote, ssh_target

LAYOUT_CURRENT = "current"
LAYOUT_UNKNOWN = "unknown"

# The source's data root, under its repo root.
SOURCE_DATA_DIR = "data"


class SourceRoots(NamedTuple):
    """Where the source workspace keeps its checkout, mngr state, and worktrees.

    ``layout`` is :data:`LAYOUT_CURRENT` or :data:`LAYOUT_UNKNOWN`; ``reason``
    names the evidence, so an unknown verdict is explainable rather than just
    unhelpful.
    """

    layout: str
    repo_root: str
    host_dir: str
    worktrees_dir: str
    reason: str


_CURRENT_ROOTS = SourceRoots(
    layout=LAYOUT_CURRENT,
    repo_root="/home/user/workspace",
    host_dir="/home/user/.mngr",
    worktrees_dir="/home/user/worktrees",
    reason="",
)

_LAYOUT_MARKER = "/home/user/workspace/system"


def detect_layout(existing_paths: Sequence[str]) -> SourceRoots:
    """Classify the source layout from which of a probe set of paths exist.

    ``existing_paths`` is the subset of :data:`LAYOUT_PROBE_PATHS` that the
    source actually has. The test is the tree itself, never a version string.
    Unrecognized evidence returns :data:`LAYOUT_UNKNOWN` -- the flow stops and
    asks rather than migrating from a tree it cannot describe.
    """
    if _LAYOUT_MARKER in existing_paths:
        return _CURRENT_ROOTS._replace(
            reason=f"{_LAYOUT_MARKER} exists: the current three-way system/ layout"
        )
    return _CURRENT_ROOTS._replace(
        layout=LAYOUT_UNKNOWN,
        reason=f"{_LAYOUT_MARKER} is absent; this may not be an Imbue Studio workspace checkout",
    )


# The paths whose existence is reported. Probed in one batched remote call
# (see ``cmd_detect_layout``) rather than one round trip each.
LAYOUT_PROBE_PATHS: tuple[str, ...] = (
    _LAYOUT_MARKER,
    "/home/user/workspace/data",
)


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
