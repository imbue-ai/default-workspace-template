"""Copying the old workspace's ``data/`` into this checkout, and what the copy leaves behind.

Holds the ``copy-data`` subcommand.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from typing import Sequence

from migrate_workspace_skill.checkpoints import emit, local_repo_root_value
from migrate_workspace_skill.machine_state import (
    STATE_DIR_BY_LAYOUT,
    state_rsync_filter_args,
)
from migrate_workspace_skill.source_layout import (
    DATA_DIR_BY_LAYOUT,
    LAYOUT_CURRENT,
    LAYOUT_PRE_DECLUTTER,
)
from migrate_workspace_skill.source_ssh import (
    SshError,
    shell_quote,
    ssh_command_prefix,
    ssh_target,
)

# The files under the data tree's secrets directory that are identity minted
# for one workspace rather than user content, so the copy must leave them
# behind: a backup repository keyed by the old workspace's own random password
# (the credentials in use, those of a setup it had not finished, and every copy
# it kept aside, any of which this workspace's own backup setup would otherwise
# install as its own), a tunnel minted per agent id, and the published share's
# whole identity (its relay materials, auth label, gateway signing key, grants
# document, grantee identities, TLS material, and the visiting-agent registry).
# Copying any of the share files would make this workspace present the old
# one's hostname and certificate and have two machines claim one share.
DATA_SECRETS_EXCLUDED_FROM_COPY = (
    "restic.env",
    "restic.env.*",
    "cloudflare_tunnel.env",
    "share.env",
    "share_auth_label",
    "share_gateway_signing_key",
    "share_grants.toml",
    "share_grants.toml.lock",
    "share_identities.json",
    "share_tls/",
    "agent_access/",
)

# The secrets directory under each layout's data root (``data/`` here,
# ``runtime/`` on a pre-declutter source).
SECRETS_DIR_BY_LAYOUT = {LAYOUT_CURRENT: ".secrets", LAYOUT_PRE_DECLUTTER: "secrets"}


# What the source's agents kept of their own runs, relative to its data root: the scratch of
# the flows whose single-flight checks would find it here and take it for a run in flight
# (an update's, this migration's own), the task files and reports of its background workers
# and harden passes (each naming an agent and a branch of the old workspace), the worktrees
# of its careful app edits (a git worktree is bound to the repository it was made in), the
# background commands its chats started, and every
# step record -- the progress markers private to the chat turn that made them, which a
# recreated chat would be reminded of as its own open work. The owner's regular tickets come
# over.
_RUN_STATE_EXCLUDED_BY_LAYOUT = {
    LAYOUT_CURRENT: (
        ".tasks/update-self/",
        ".tasks/migrate-workspace/",
        ".tasks/launch-task/",
        ".tasks/harden/",
        ".tasks/critical-live/",
        ".tasks/run-in-background/",
        ".tickets/*-step-*",
    )
}


def data_rsync_filter_args(layout: str) -> list[str]:
    """The filter flags an rsync of the source's data root takes: one per excluded secret, one
    per piece of its agents' run state, and the ones that bring only ``STATE_CARRIED`` of its
    machine state.

    Anchored at the data root (the leading ``/``), so a user file that happens
    to share a name elsewhere in the tree still comes over.
    """
    secrets_dir = SECRETS_DIR_BY_LAYOUT[layout]
    return [
        *(
            f"--exclude=/{secrets_dir}/{name}"
            for name in DATA_SECRETS_EXCLUDED_FROM_COPY
        ),
        *(
            f"--exclude=/{path}"
            for path in _RUN_STATE_EXCLUDED_BY_LAYOUT.get(layout, ())
        ),
        *(
            state_rsync_filter_args(STATE_DIR_BY_LAYOUT[layout])
            if layout in STATE_DIR_BY_LAYOUT
            else []
        ),
    ]


class DataCopyError(Exception):
    """rsync could not copy the source's data tree."""


# rsync's exit status for a partial transfer due to vanished source files.
_RSYNC_EXIT_VANISHED = 24


def _run_data_rsync(arguments: Sequence[str], files_from: Sequence[str] = ()) -> str:
    """Run one rsync of the data copy and return its stdout.

    ``files_from`` narrows it to those paths, relative to the source's data root;
    one the source has removed since they were listed is skipped.
    """
    result = subprocess.run(
        [
            "rsync",
            *arguments,
            *(["--files-from=-", "--ignore-missing-args"] if files_from else []),
        ],
        input="".join(f"{path}\n" for path in files_from),
        capture_output=True,
        text=True,
        check=False,
    )
    # rsync passes on the 255 OpenSSH reserves for its own failures.
    if result.returncode == 255:
        raise SshError(
            result.stderr.strip() or "ssh failed to connect to the source workspace"
        )
    # The source is a live workspace, so a file vanishing mid-transfer is
    # expected; rsync still transferred everything else.
    if result.returncode == _RSYNC_EXIT_VANISHED:
        sys.stderr.write(result.stderr)
    elif result.returncode != 0:
        raise DataCopyError(
            f"rsync exited {result.returncode}: {result.stderr.strip()}"
        )
    return result.stdout


def _itemized_files_to_transfer(itemized: str) -> list[str]:
    """The regular files an ``--itemize-changes`` run transfers, or a dry run would."""
    return [
        line.split(" ", 1)[1]
        for line in itemized.splitlines()
        if line.startswith(">f") and " " in line
    ]


def cmd_copy_data(args: argparse.Namespace) -> int:
    from migrate_workspace_skill.routines_contract import (
        clear_runs_in_flight,
        routine_ticks_held_off,
    )

    target = ssh_target(args)
    data_dir = DATA_DIR_BY_LAYOUT[args.layout]
    source_data_root = f"{args.repo_root.rstrip('/')}/{data_dir}"
    source = f"{target.user}@{target.host}:{source_data_root}/"
    local_repo_root = local_repo_root_value(args)
    destination = local_repo_root / "data"
    destination.mkdir(parents=True, exist_ok=True)
    shared = [
        "--archive",
        "--rsh",
        " ".join(
            shell_quote(part)
            for part in ssh_command_prefix(target.port, target.key_path)
        ),
        *data_rsync_filter_args(args.layout),
        # The names a run prints are read back, so rsync must print them
        # unescaped in any locale.
        "--itemize-changes",
        "--8-bit-output",
    ]
    endpoints = [source, f"{destination}/"]
    with routine_ticks_held_off(local_repo_root):
        copied = _itemized_files_to_transfer(
            _run_data_rsync([*shared, "--ignore-existing", *endpoints])
        )
        clear_runs_in_flight(local_repo_root, copied)
    # A file kept here differs from the source's by more than its timestamp only
    # when its checksum does. The quick check narrows the files to checksum, so
    # the source is not read end to end. A file the copy just brought was not
    # kept, though it differs once the copy has cleared what it named of the old
    # machine.
    compare = [*shared, "--dry-run", "--existing"]
    brought = set(copied)
    candidates = [
        path
        for path in _itemized_files_to_transfer(_run_data_rsync([*compare, *endpoints]))
        if path not in brought
    ]
    kept_here = (
        _itemized_files_to_transfer(
            _run_data_rsync([*compare, "--checksum", *endpoints], candidates)
        )
        if candidates
        else []
    )
    return emit(
        args,
        "data-copy.json",
        {
            "destination": str(destination),
            "kept_here": sorted(kept_here),
            "caveat": (
                "Every file already here was kept. kept_here lists the ones whose contents "
                "differ on the source: decide each (keep this workspace's, take the "
                "source's, or merge the two)."
            ),
        },
    )
