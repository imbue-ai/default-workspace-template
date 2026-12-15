"""Bringing over which of the old workspace's creations a harden pass already covers.

A harden pass marks what it covered under ``data/.state/hardening/``, naming a
commit of its workspace's history, which this workspace does not share, so the
data copy leaves the markers behind. Instead, the old workspace's standing is
read from a scratch clone of its history, with its unsaved work and the records
the hardening library reads beside the history (its markers, and the tickets and
done reports the backfill of passes from before markers reads). Each creation
that was hardened there and came over is marked here at the commit the
migration landed. Anything else is left for a harden pass here.

Holds the ``carry-hardening`` subcommand.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from app_manifest.errors import AppManifestError

from migrate_workspace_skill.checkpoints import emit, local_repo_root_value
from migrate_workspace_skill.data_copy import DataCopyError, run_data_rsync
from migrate_workspace_skill.source_ssh import (
    SshTarget,
    run_remote,
    shell_quote,
    ssh_command_prefix,
    ssh_target,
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


def _list_unsaved_work(
    target: SshTarget, source_repo_root: str
) -> tuple[list[str], list[str]]:
    """The source's unsaved work: the paths it changed or added since its last commit, and the ones it deleted.

    The migration brings its working tree, unsaved work included, so its standing has to count that work too."""
    git = f"git -C {shell_quote(source_repo_root)}"
    changed = run_remote(
        target,
        f"{git} diff --name-only -z --no-renames --diff-filter=d HEAD"
        f" && {git} ls-files -z --others --exclude-standard",
        is_checked=True,
    )
    deleted = run_remote(
        target,
        f"{git} diff --name-only -z --no-renames --diff-filter=D HEAD",
        is_checked=True,
    )
    return (
        [path for path in changed.split("\0") if path],
        [path for path in deleted.split("\0") if path],
    )


def _copy_into_clone(
    target: SshTarget,
    source_repo_root: str,
    source_clone: Path,
    standing_records: Sequence[str],
) -> None:
    """Bring into the clone what the source's standing is read from beside its history: its unsaved work, and the
    directories of ``standing_records``."""
    changed, deleted = _list_unsaved_work(target, source_repo_root)
    try:
        run_data_rsync(
            target,
            [
                "--archive",
                # --files-from turns off the recursion --archive implies.
                "--recursive",
                # An unsaved file can match its checked-out copy in size and time to the second.
                "--ignore-times",
                "--rsh",
                " ".join(
                    shell_quote(part)
                    for part in ssh_command_prefix(target.port, target.key_path)
                ),
                f"{target.user}@{target.host}:{source_repo_root.rstrip('/')}/",
                f"{source_clone}/",
            ],
            [*standing_records, *changed],
        )
    except DataCopyError as e:
        raise HardeningCarryError(
            f"the unsaved work and harden records could not be copied: {e}"
        ) from e
    for path in deleted:
        (source_clone / path).unlink(missing_ok=True)


def cmd_carry_hardening(args: argparse.Namespace) -> int:
    from app_manifest.hardening import STANDING_RECORD_DIRECTORIES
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
        _copy_into_clone(
            target, args.repo_root, source_clone, STANDING_RECORD_DIRECTORIES
        )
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
    try:
        carried = mark_carried(local_repo_root, source_status, commit)
    except AppManifestError as e:
        raise HardeningCarryError(f"the markers could not be written here: {e}") from e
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
