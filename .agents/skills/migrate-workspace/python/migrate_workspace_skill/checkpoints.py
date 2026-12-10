"""Where each subcommand records its result, so a re-run after an interruption reuses it."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# This workspace's checkout.
CURRENT_REPO_ROOT = "/home/user/workspace"

# Where a pass keeps its cached scans and its agent-recreation ledger, relative
# to this workspace's checkout. Under ``data/.tasks/`` with the other
# flow-internal scratch.
DEFAULT_CHECKPOINT_DIR = "data/.tasks/migrate-workspace"


def local_repo_root_value(args: argparse.Namespace) -> Path:
    """This workspace's checkout: the ``--local-repo-root`` value, or the default.

    The migrator runs in a worktree of its own, and everything under a
    worktree's ``data/`` is ignored by git, so a merge of the migrator's branch
    never carries it. What the script writes under ``data/`` therefore goes to
    the checkout, never to the directory it was run from.
    """
    return Path(getattr(args, "local_repo_root", CURRENT_REPO_ROOT))


def checkpoint_dir_value(args: argparse.Namespace) -> Path:
    """The ``--checkpoint-dir`` value, whether given before or after the subcommand.

    The attribute is absent (not defaulted) when the flag was never passed -- see
    the ``SUPPRESS`` note in :func:`migrate_workspace.build_parser` -- so the
    default lives here.
    """
    if hasattr(args, "checkpoint_dir"):
        return Path(args.checkpoint_dir)
    return local_repo_root_value(args) / DEFAULT_CHECKPOINT_DIR


def checkpoint_path(args: argparse.Namespace, name: str) -> Path:
    directory = checkpoint_dir_value(args)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def emit(args: argparse.Namespace, checkpoint_name: str, payload: object) -> int:
    """Print ``payload`` as JSON and checkpoint it under the flow's task dir.

    The checkpoint is what makes an interrupted pass resumable without
    re-scanning the source: a re-run with the same arguments serves the cached
    result unless ``--refresh`` is passed.
    """
    path = checkpoint_path(args, checkpoint_name)
    text = json.dumps(payload, indent=2)
    path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def cached(args: argparse.Namespace, checkpoint_name: str) -> bool:
    """Serve a previous run's checkpoint, if one exists and ``--refresh`` was not passed."""
    if getattr(args, "refresh", False):
        return False
    path = checkpoint_dir_value(args) / checkpoint_name
    if not path.is_file():
        return False
    sys.stdout.write(path.read_text(encoding="utf-8"))
    return True
