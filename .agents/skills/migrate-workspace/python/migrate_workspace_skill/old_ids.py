"""Finding what the copied data still says about the old workspace's chats, by their ids.

A recreated chat has a new id, so a file a program reads that points at an old
chat by id points at nothing here. Which of the files naming one matter is the
worker's judgement: this only finds them, and changes nothing.

Holds the ``scan-old-ids`` subcommand.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from migrate_workspace_skill.agent_recreation import RECREATE_LEDGER
from migrate_workspace_skill.checkpoints import (
    checkpoint_dir_value,
    emit,
    local_repo_root_value,
)


class OldIdFile(NamedTuple):
    """A file of the data tree that names old ids, with how often it names each."""

    path: str
    counts: dict[str, int]


def read_old_ids(
    agent_ids: Sequence[str], ledger_lines: Sequence[str], source_workspace_id: str
) -> dict[str, str | None]:
    """Each id of the old workspace, mapped to the id it has here: a chat's to the chat recreated from it, None for
    one that was not recreated, and the old workspace's own to None."""
    recreated: dict[str, str] = {}
    for line in ledger_lines:
        if line.strip():
            record = json.loads(line)
            recreated[record["source_agent_id"]] = record["created_agent_id"]
    old_ids: dict[str, str | None] = {
        agent_id: recreated.get(agent_id) for agent_id in agent_ids
    }
    old_ids[source_workspace_id] = None
    return old_ids


def find_files_naming(
    data_root: Path, ids: Sequence[str], skipped: Path
) -> list[OldIdFile]:
    """Every text file under ``data_root`` (outside ``skipped``) that names any of ``ids``, with its counts."""
    listing = subprocess.run(
        [
            "grep",
            "-rlIF",
            *(argument for old_id in ids for argument in ("-e", old_id)),
            "--",
            str(data_root),
        ],
        capture_output=True,
        check=False,
    )
    # grep exits 1 when nothing matches, and 2 when some file could not be read: what it listed holds either way,
    # and the files it could not read are passed on, since the scan did not cover them.
    if listing.returncode == 2:
        sys.stderr.write(listing.stderr.decode("utf-8", "replace"))
    elif listing.returncode not in (0, 1):
        raise OSError(listing.stderr.decode("utf-8", "replace").strip())
    found: list[OldIdFile] = []
    for raw in listing.stdout.decode("utf-8", "surrogateescape").splitlines():
        path = Path(raw)
        if path.is_relative_to(skipped):
            continue
        content = path.read_bytes()
        counts = {
            old_id: count
            for old_id in ids
            if (count := content.count(old_id.encode("utf-8")))
        }
        if counts:
            found.append(
                OldIdFile(path=str(path.relative_to(data_root.parent)), counts=counts)
            )
    return sorted(found, key=lambda entry: entry.path)


def cmd_scan_old_ids(args: argparse.Namespace) -> int:
    checkpoint_dir = checkpoint_dir_value(args)
    inventory = json.loads((checkpoint_dir / "agents.json").read_text(encoding="utf-8"))
    ledger = checkpoint_dir / RECREATE_LEDGER
    old_ids = read_old_ids(
        [agent["agent_id"] for agent in inventory["agents"]],
        ledger.read_text(encoding="utf-8").splitlines() if ledger.is_file() else (),
        args.source_workspace_id,
    )
    files = find_files_naming(
        local_repo_root_value(args) / "data", sorted(old_ids), checkpoint_dir
    )
    return emit(
        args,
        "old-ids.json",
        {
            "old_ids": old_ids,
            "files": [entry._asdict() for entry in files],
            "caveat": (
                "Each file names the old workspace, or one of its chats, by id; nothing was changed. "
                "old_ids maps a chat's old id to the chat recreated from it (null: not recreated, or the old "
                "workspace itself). Text that only mentions an id (a note, a ticket, a transcript, a copy of a "
                "repository) needs nothing. Read each file a program reads (an app's stored data, a desktop's "
                "layout, a routine's state) and decide whether its id has to point at something here."
            ),
        },
    )
