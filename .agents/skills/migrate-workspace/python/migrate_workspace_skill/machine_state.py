"""The old workspace's machine state (``data/.state/``): what comes over, what stays, and what nobody has sorted.

Holds the ``state-entries`` subcommand.
"""

from __future__ import annotations

import argparse
from typing import NamedTuple, Sequence

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.source_layout import DATA_DIR_BY_LAYOUT, LAYOUT_CURRENT
from migrate_workspace_skill.source_ssh import run_remote, shell_quote, ssh_target

# The machine state under each layout's data root (``data/.state/`` here; a
# pre-declutter source has none).
STATE_DIR_BY_LAYOUT = {LAYOUT_CURRENT: ".state"}

# What comes over of the source's machine state, relative to that directory; a
# trailing slash names a directory brought whole. The directory holds what a
# program keeps about its machine and can rebuild, or must not outlive it, so
# nothing else in it is copied, whichever program wrote it: this workspace's
# programs would read the source's record of its backup setup, its initial
# data, its update runs or its share as their own. The exceptions are what the
# user chose and what their routines have run: the timezone and whether the
# owner chose it, the update settings, the version they skipped and the update
# rows they dismissed, each routine's switch and schedule with its run history,
# the history of the scheduled jobs routines were made from (``routines
# migrate-cron`` reads it), what the owner allowed the caretaker to do, with
# its logs, and the picture, tour and gauge they chose in the shell.
STATE_CARRIED = (
    "user_timezone",
    "user_timezone_source",
    "update-apply/settings.json",
    "update-apply/skipped-target.json",
    "update-apply/dismissals.json",
    "routines/",
    "jobs/",
    "caretaker/",
    "system_interface/avatar_selection.json",
    "system_interface/tour.json",
    "system_interface/resource_gauge_state.json",
)

# The top-level entries of the machine state known to be the old machine's own. An entry in neither list is
# one nobody has sorted: the copy leaves it behind too, and ``state-entries`` hands it to the user to decide.
STATE_LEFT_BEHIND = frozenset(
    {
        "README.md",
        "agent_access",
        "app_install",
        "app_sync",
        "apps.toml",
        "backup_setup",
        "browser-fleet.json",
        "chat",
        "cron.d",
        "datalib-app",
        "disk_ballast",
        "getting-started",
        "initial_chat_created",
        "initial_data",
        "isolated-instances",
        "last-restic-prune",
        "last-slow-backup-notice",
        "onboarding_activity",
        "oom_priority",
        "owner_exec_inner.toml",
        "presence",
        "profile",
        "screen",
        "share",
        "share_domain",
        "share_gateway",
        "system-monitor",
        "system_interface",
        "terminal",
        "update-apply",
        "update-self",
        "welcome",
        "workspace_main_branch_initialized",
    }
)

# What of a carried directory is the machine's all the same: the routines'
# locks, and the day their housekeeping last ran.
_STATE_CARRIED_EXCEPT = ("routines/**.lock", "routines/housekeeping.json")


def state_rsync_filter_args(state_dir: str) -> list[str]:
    """The flags that bring ``STATE_CARRIED`` and nothing else of ``state_dir``.

    rsync takes the first rule that matches a path, so each carried name is
    included ahead of the rule that excludes its siblings.
    """
    flags = [f"--exclude=/{state_dir}/{path}" for path in _STATE_CARRIED_EXCEPT]
    partly_carried: list[str] = []
    for path in STATE_CARRIED:
        parent, is_nested, _ = path.rstrip("/").partition("/")
        if is_nested and parent not in partly_carried:
            partly_carried.append(parent)
            flags.append(f"--include=/{state_dir}/{parent}/")
        flags.append(f"--include=/{state_dir}/{path}")
    flags.extend(f"--exclude=/{state_dir}/{parent}/*" for parent in partly_carried)
    flags.append(f"--exclude=/{state_dir}/*")
    return flags


class StateEntries(NamedTuple):
    """The source's machine-state entries, sorted: what comes over, what stays, and what the user decides."""

    carried: tuple[str, ...]
    left_behind: tuple[str, ...]
    unclassified: tuple[str, ...]


def _top_level(path: str) -> str:
    return path.split("/", 1)[0]


def classify_state_entries(names: Sequence[str]) -> StateEntries:
    """Sort the top-level entries of the source's machine-state directory.

    A lock file is the old machine's. An entry only some of whose contents come over (``update-apply``) is
    both: the carried paths under it are listed as carried, and the entry as left behind.
    """
    present = {name.rstrip("/") for name in names if name.strip()}
    carried = tuple(path for path in STATE_CARRIED if _top_level(path) in present)
    carried_tops = {_top_level(path) for path in carried}
    left_behind = tuple(
        sorted(
            name
            for name in present
            if name in STATE_LEFT_BEHIND or name.endswith(".lock")
        )
    )
    unclassified = tuple(
        sorted(name for name in present - set(left_behind) - carried_tops)
    )
    return StateEntries(
        carried=carried, left_behind=left_behind, unclassified=unclassified
    )


def cmd_state_entries(args: argparse.Namespace) -> int:
    if cached(args, "state-entries.json"):
        return 0
    state_dir = STATE_DIR_BY_LAYOUT.get(args.layout)
    listing = (
        run_remote(
            ssh_target(args),
            "ls -1A "
            + shell_quote(
                f"{args.repo_root.rstrip('/')}/{DATA_DIR_BY_LAYOUT[args.layout]}/{state_dir}"
            )
            + " 2>/dev/null",
        )
        if state_dir is not None
        else ""
    )
    entries = classify_state_entries(listing.splitlines())
    return emit(
        args,
        "state-entries.json",
        {
            "carried": list(entries.carried),
            "left_behind": list(entries.left_behind),
            "unclassified": list(entries.unclassified),
            "caveat": (
                "The data copy brings the carried paths and leaves every other entry of .state/ "
                "behind, unclassified ones included. Read each unclassified entry on the source, "
                "then tell the user what it holds and whether you would bring it (only when it "
                "records something the owner chose or made rather than what a program keeps about "
                "that machine), and record their answer: the worker copies each one they chose "
                "over after the data copy."
            ),
        },
    )
