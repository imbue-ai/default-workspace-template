"""The old workspace's scheduled jobs.

Holds the ``list-jobs`` subcommand.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import NamedTuple

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.legacy_paths import rewrite_legacy_references
from migrate_workspace_skill.source_ssh import (
    read_remote_files,
    run_remote,
    shell_quote,
    split_sections,
    ssh_target,
)


class CronEntry(NamedTuple):
    """One scheduled-job drop-in from the source, with its command path-rewritten."""

    job_name: str
    original: str
    rewritten: str
    is_commented: bool


def parse_cron_entries(job_name: str, text: str) -> list[CronEntry]:
    """Parse one ``/etc/cron.d``-style drop-in into its schedule lines, rewritten.

    Comment lines are carried through as ``is_commented`` entries rather than
    dropped: a commented-out line is a paused job the user may want back, and
    silently losing it would be indistinguishable from never having had it.
    Environment-assignment lines (``PATH=...``) are not schedule lines and are
    skipped.
    """
    entries: list[CronEntry] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        is_commented = line.startswith("#")
        payload = line.lstrip("#").strip() if is_commented else line
        if not payload or re.match(r"^[A-Z_]+\s*=", payload):
            continue
        rewritten, _ = rewrite_legacy_references(payload)
        entries.append(
            CronEntry(
                job_name=job_name,
                original=payload,
                rewritten=rewritten,
                is_commented=is_commented,
            )
        )
    return entries


def cmd_list_jobs(args: argparse.Namespace) -> int:
    if cached(args, "jobs.json"):
        return 0
    target = ssh_target(args)
    # The durable copies under the repo are the definition; /etc/cron.d is the
    # live installation of them. Read both -- a job installed live but never
    # written durably would otherwise be invisible.
    listing = run_remote(
        target,
        f"ls -1 {shell_quote(args.repo_root + '/data/.state/cron.d')} 2>/dev/null; "
        "echo '---'; ls -1 /etc/cron.d 2>/dev/null",
    )
    durable_names, live_names = split_sections(listing, 2)
    durable_dir = f"{args.repo_root}/data/.state/cron.d"
    files = read_remote_files(
        target,
        [f"{durable_dir}/{name}" for name in durable_names]
        + [f"/etc/cron.d/{name}" for name in live_names],
    )
    entries: list[CronEntry] = []
    for path, text in sorted(files.items()):
        entries.extend(parse_cron_entries(Path(path).name, text))
    return emit(
        args,
        "jobs.json",
        {
            "durable": durable_names,
            "live": live_names,
            "entries": [entry._asdict() for entry in entries],
            "caveat": (
                "Each rewritten command must be verified to actually resolve in this workspace "
                "before the job is reported as scheduled -- a rewritten path can still name a "
                "script that was never migrated."
            ),
        },
    )
