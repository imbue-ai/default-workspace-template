"""Bringing over which of the old workspace's creations a harden pass already covers.

A harden pass marks what it covered under ``data/.state/hardening/``, naming a
commit of its workspace's history, which this workspace does not share, so the
data copy leaves the markers behind. Instead, the old workspace's standing is
read from a scratch clone of its history (with its markers, and the tickets and
done reports the backfill of passes from before markers reads), and each
creation that was hardened there and came over is marked here at the commit the
migration landed. Anything else is left for a harden pass here.

Holds the ``carry-hardening`` subcommand.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from app_manifest.errors import AppManifestError

from migrate_workspace_skill.checkpoints import emit, local_repo_root_value
from migrate_workspace_skill.data_copy import DataCopyError, run_data_rsync
from migrate_workspace_skill.source_layout import SOURCE_DATA_DIR
from migrate_workspace_skill.source_ssh import (
    SshTarget,
    run_remote,
    shell_quote,
    ssh_command_prefix,
    ssh_target,
)

# What of the source's data tree its standing is read from, as rsync filter
# rules anchored at its data root: the markers, every ticket, and each harden
# pass's task file and done report.
_STANDING_RECORDS_FILTER = (
    "--include=/.state/",
    "--include=/.state/hardening/***",
    "--include=/.tickets/***",
    "--include=/.tasks/",
    "--include=/.tasks/harden/",
    "--include=/.tasks/harden/*/",
    "--include=/.tasks/harden/*/task.md",
    "--include=/.tasks/harden/*/reports/",
    "--include=/.tasks/harden/*/reports/consumed/",
    "--include=/.tasks/harden/*/reports/consumed/*-status-done.md",
    "--exclude=*",
)


class HardeningCarryError(Exception):
    """The source's history or its harden records could not be copied, or the commit to mark at is not in this
    checkout."""


def _clone_source(
    target: SshTarget, source_repo_root: str, local_repo_root: Path, destination: Path
) -> None:
    """Clone the source's checked-out branch, taking every object this checkout already holds from it, so only the
    old workspace's own history crosses the connection."""
    result = subprocess.run(
        [
            "git",
            "clone",
            "--quiet",
            "--single-branch",
            "--reference-if-able",
            str(local_repo_root),
            f"{target.user}@{target.host}:{source_repo_root}",
            str(destination),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "GIT_SSH_COMMAND": " ".join(
                shell_quote(part)
                for part in ssh_command_prefix(target.port, target.key_path)
            ),
        },
    )
    if result.returncode != 0:
        # A clone that failed to connect exits as any other failure, so ssh itself is asked.
        run_remote(target, "true")
        raise HardeningCarryError(
            f"git clone exited {result.returncode}: {result.stderr.strip()}"
        )


def _copy_standing_records(
    target: SshTarget, source_repo_root: str, source_clone: Path
) -> None:
    try:
        run_data_rsync(
            target,
            [
                "--archive",
                "--rsh",
                " ".join(
                    shell_quote(part)
                    for part in ssh_command_prefix(target.port, target.key_path)
                ),
                *_STANDING_RECORDS_FILTER,
                f"{target.user}@{target.host}:{source_repo_root.rstrip('/')}/{SOURCE_DATA_DIR}/",
                f"{source_clone / SOURCE_DATA_DIR}/",
            ],
        )
    except DataCopyError as e:
        raise HardeningCarryError(f"the harden records could not be copied: {e}") from e


def cmd_carry_hardening(args: argparse.Namespace) -> int:
    from app_manifest.scope import find_commit

    from migrate_workspace_skill.hardening_standing import (
        mark_carried,
        read_source_standing,
    )

    target = ssh_target(args)
    local_repo_root = local_repo_root_value(args)
    commit = find_commit(local_repo_root, args.commit)
    if commit is None:
        raise HardeningCarryError(
            f"{args.commit!r} names no commit in {local_repo_root}"
        )
    with tempfile.TemporaryDirectory(
        dir=args.scratch_dir, prefix="migrate-hardening-"
    ) as scratch:
        source_clone = Path(scratch) / "workspace"
        _clone_source(target, args.repo_root, local_repo_root, source_clone)
        _copy_standing_records(target, args.repo_root, source_clone)
        try:
            source_status = read_source_standing(source_clone)
        except AppManifestError as e:
            return emit(
                args,
                "hardening.json",
                {
                    "commit": commit,
                    "marked": [],
                    "unreadable": str(e),
                    "caveat": (
                        "The old workspace's hardening could not be read, so nothing was marked: each of its "
                        "creations gets a full harden pass here, as one built here would."
                    ),
                },
            )
    carried = mark_carried(local_repo_root, source_status, commit)
    return emit(
        args,
        "hardening.json",
        {
            "commit": commit,
            "marked": [f"{spec.type.value}:{spec.name}" for spec in carried.marked],
            "owed_on_source": list(carried.owed_on_source),
            "not_here": list(carried.not_here),
            "caveat": (
                "marked: hardened in the old workspace and unchanged since, so no harden pass is owed here. "
                "owed_on_source: never hardened there, or changed since their last pass; each of them that is a "
                "creation here gets a pass here. "
                "not_here: hardened there, but not a creation of this workspace's own (left behind, or the same "
                "as what this release came with)."
            ),
        },
    )
