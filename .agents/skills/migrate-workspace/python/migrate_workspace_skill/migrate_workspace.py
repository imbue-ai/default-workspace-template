"""Deterministic helpers for pulling an old Imbue Studio workspace into this one.

The migration is mostly agent judgement -- deciding what a user-authored file
*means* in the new tree, whether a migrated app actually shows the user's own
data, which of two colliding ports to keep. This script owns the parts that are
mechanical, and therefore belong in tested code rather than agent prose. Every
subcommand prints JSON on stdout.

Source inspection (each reaches the old workspace over the brokered SSH session,
so all of these take the ``--ssh-*`` options):

``detect-layout``
    Classify the source tree as pre-declutter or current-layout by inspecting it,
    and report the roots (repo checkout, mngr host dir, worktrees) that follow
    from that. The version range is context, not the test: a pre-0.3.9 workspace
    has no version marker on disk at all.

``baseline-diff``
    Resolve the source's own template base -- named by the NEWEST first-parent
    template-state marker (an ``update-self:`` merge's upstream parent, or the
    ``Initial workspace commit``) -- and diff the source's checked-out tree
    against it. That yields what the user authored in that workspace and
    excludes template-version drift by construction. No resolvable base means no
    automation.

``list-agents``
    Enumerate the source's agents from ``<host_dir>/agents/*/data.json`` and
    ``<host_dir>/preserved/`` with each one's harness, account and work dir,
    and map each to the sessions it resumes: a claude agent's JSONLs via
    ``claude_session_id_history``, a codex agent's rollout via
    ``codex_root_session``. A deleted agent is read from its archive's
    preservation manifest (an older archive's ``data.json``; the oldest carry
    neither, and are read from the archive's ``<name>--<agent id>`` folder
    name), counted in ``deleted_count``, and listed with a reason it is not
    recreated. Neither names a folder, so such an agent's work dir is empty.

``classify-branches``
    Split the source's ``mngr/*`` branches into merged (tip already reachable
    from the checked-out branch) and unmerged (carrying work the migrated tree
    does not contain).

``list-ports`` / ``list-jobs``
    The source's registered app ports (registry file + supervisord program
    blocks) and its scheduled-job entries, with each job command path-rewritten
    for this workspace.

``state-entries``
    Sort the top-level entries of the source's ``data/.state/``: the owner's
    choices the data copy brings over, the old machine's own state it leaves
    behind, and any other entry, which the copy leaves behind too and the
    user decides on.

``audit-scan``
    Grep named source files for latchkey call sites, AI-integration call sites,
    hard-coded legacy paths, and references to retired skills.

Copying from the source (over the same SSH session, so it takes the
``--ssh-*`` options too):

``copy-data``
    Copy the source's data tree into this workspace's checkout, leaving out its
    per-workspace secrets (its backup, tunnel and published-share identity), its
    agents' run state, and all of its machine state but what the user chose and
    what their routines have run (``state-entries`` sorts it). Keeps every file
    already here, and reports the ones it kept whose contents differ on the
    source.

Local (no SSH):

``map-paths``
    Map legacy repo-relative paths onto their current-layout counterparts,
    flagging the ones that are genuinely ambiguous rather than guessing.

``rewrite-refs``
    Rewrite legacy path references inside already-migrated files, reporting every
    substitution it made.

``recreate-agents``
    Recreate each enumerated agent here via ``mngr create --type <harness>
    --template chat --adopt <session.jsonl>``, bound to the account it ran on
    and in the folder it worked in, and stop it, so its full history renders in
    a tab and a message revives it. Idempotent: already-recreated agents are
    skipped.

``restore-desktops``
    Read the source's desktops off it (the shell's own state files, staged under
    the checkpoint dir) and import them into this workspace's shell: every
    desktop with its shortcuts and windows, each visitor's own desktop, and each
    person's arrangement, which every browser of theirs takes up on its first
    arrival here. A chat's window follows the chat recreated from it (the
    recreate-agents ledger); a window or shortcut of something not here is left
    behind and named.

Deliberately NOT scripted: deciding an ambiguous path mapping, judging whether a
rewritten skill still means what it meant, semantic porting of template-file
edits, and the verification checklist. Those need open-ended reading, and a
helper that pretended to cover them would give the agent false confidence -- so
an incomplete or ambiguous result is reported as such and handed back to prose.

This file is the command line: the parser and ``main``. Each subcommand lives in
the module for its subject, as a thin wrapper over the pure functions beside it,
which carry all the logic and are covered by that module's ``_test.py``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from migrate_workspace_skill.agent_recreation import cmd_recreate_agents
from migrate_workspace_skill.app_ports import cmd_list_ports
from migrate_workspace_skill.audit_scan import AUDIT_PATTERNS, cmd_audit_scan
from migrate_workspace_skill.checkpoints import DEFAULT_CHECKPOINT_DIR
from migrate_workspace_skill.data_copy import DataCopyError, cmd_copy_data
from migrate_workspace_skill.legacy_paths import (
    CURRENT_REPO_ROOT,
    cmd_map_paths,
    cmd_rewrite_refs,
)
from migrate_workspace_skill.machine_state import cmd_state_entries
from migrate_workspace_skill.package_conversion import cmd_convert_packages
from migrate_workspace_skill.scheduled_jobs import cmd_list_jobs
from migrate_workspace_skill.source_agents import DEFAULT_ACCOUNTS_DIR, cmd_list_agents
from migrate_workspace_skill.source_desktops import cmd_restore_desktops
from migrate_workspace_skill.source_git import cmd_baseline_diff, cmd_classify_branches
from migrate_workspace_skill.source_layout import (
    DATA_DIR_BY_LAYOUT,
    LAYOUT_CURRENT,
    LAYOUT_PRE_DECLUTTER,
    cmd_detect_layout,
)
from migrate_workspace_skill.source_ssh import EXIT_SSH_UNREACHABLE, SshError


def _add_ssh_options(parser: argparse.ArgumentParser, required: bool) -> None:
    parser.add_argument(
        "--ssh-host", required=required, help="Source workspace SSH host."
    )
    parser.add_argument("--ssh-user", default="root", help="Source workspace SSH user.")
    parser.add_argument(
        "--ssh-port", type=int, default=22, help="Source workspace SSH port."
    )
    parser.add_argument(
        "--ssh-key",
        default="/tmp/mind_key",
        help="Private key of the brokered SSH grant.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI. Separate from :func:`main` so the wiring is exercisable."""
    # ``--checkpoint-dir`` and ``--refresh`` live on a shared parent parser so
    # they are accepted both before and after the subcommand (an option defined
    # only on the top-level parser would reject
    # ``migrate_workspace.py <subcommand> --refresh``). Both defaults must be
    # ``SUPPRESS``, not values: a subparser re-applies its own defaults over the
    # namespace the top-level parser already filled in, so a concrete default
    # here would SILENTLY discard a flag given *before* the subcommand -- writing
    # checkpoints to the wrong directory with no error. With ``SUPPRESS`` the
    # attribute is only set when the flag is actually passed, and
    # ``checkpoints``' ``checkpoint_dir_value`` / ``cached`` supply the fallbacks. (Same reason
    # ``update_self.py`` suppresses its ``--repo-root``.)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--checkpoint-dir",
        default=argparse.SUPPRESS,
        help=f"Where progress and cached scans are checkpointed (default: {DEFAULT_CHECKPOINT_DIR} under --local-repo-root).",
    )
    common.add_argument(
        "--local-repo-root",
        default=argparse.SUPPRESS,
        help=f"This workspace's checkout (default: {CURRENT_REPO_ROOT}).",
    )
    common.add_argument(
        "--refresh",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Re-run instead of serving this pass's cached checkpoint.",
    )
    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    layout_parser = sub.add_parser(
        "detect-layout",
        help="Classify the source tree as pre-declutter or current, and report its roots.",
        parents=[common],
    )
    _add_ssh_options(layout_parser, required=True)
    layout_parser.set_defaults(func=cmd_detect_layout)

    baseline_parser = sub.add_parser(
        "baseline-diff",
        help="Diff the source's tree against its own template base to find the user's own work.",
        parents=[common],
    )
    _add_ssh_options(baseline_parser, required=True)
    baseline_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo checkout (from detect-layout).",
    )
    baseline_parser.add_argument(
        "--layout",
        required=True,
        choices=[LAYOUT_PRE_DECLUTTER, LAYOUT_CURRENT],
        help="The source's layout (from detect-layout); selects whether paths are mapped.",
    )
    baseline_parser.set_defaults(func=cmd_baseline_diff)

    agents_parser = sub.add_parser(
        "list-agents",
        help="Enumerate the source's agents and the session files each should adopt.",
        parents=[common],
    )
    _add_ssh_options(agents_parser, required=True)
    agents_parser.add_argument(
        "--host-dir",
        required=True,
        help="The source's mngr host dir (from detect-layout).",
    )
    agents_parser.add_argument(
        "--accounts-dir",
        default=DEFAULT_ACCOUNTS_DIR,
        help="The source's chat accounts dir, where a claude chat's sessions are filed.",
    )
    agents_parser.set_defaults(func=cmd_list_agents)

    copy_data_parser = sub.add_parser(
        "copy-data",
        help="Copy the source's data tree into this workspace's checkout, keeping every file already here.",
        parents=[common],
    )
    _add_ssh_options(copy_data_parser, required=True)
    copy_data_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo root (from detect-layout).",
    )
    copy_data_parser.add_argument(
        "--layout",
        required=True,
        choices=sorted(DATA_DIR_BY_LAYOUT),
        help="The source layout (from detect-layout).",
    )
    copy_data_parser.set_defaults(func=cmd_copy_data)

    branches_parser = sub.add_parser(
        "classify-branches",
        help="Split the source's mngr/* branches into merged and unmerged.",
        parents=[common],
    )
    _add_ssh_options(branches_parser, required=True)
    branches_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    branches_parser.set_defaults(func=cmd_classify_branches)

    ports_parser = sub.add_parser(
        "list-ports",
        help="List the source's registered app ports and reconcile them against this workspace.",
        parents=[common],
    )
    _add_ssh_options(ports_parser, required=True)
    ports_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    ports_parser.set_defaults(func=cmd_list_ports)

    jobs_parser = sub.add_parser(
        "list-jobs",
        help="List the source's scheduled-job entries with their commands path-rewritten.",
        parents=[common],
    )
    _add_ssh_options(jobs_parser, required=True)
    jobs_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    jobs_parser.set_defaults(func=cmd_list_jobs)

    state_parser = sub.add_parser(
        "state-entries",
        help="Sort the source's data/.state/ entries into brought over, left behind, and ones to decide on.",
        parents=[common],
    )
    _add_ssh_options(state_parser, required=True)
    state_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo root (from detect-layout).",
    )
    state_parser.add_argument(
        "--layout",
        required=True,
        choices=sorted(DATA_DIR_BY_LAYOUT),
        help="The source layout (from detect-layout).",
    )
    state_parser.set_defaults(func=cmd_state_entries)

    audit_parser = sub.add_parser(
        "audit-scan",
        help="Scan files for latchkey, AI-integration, legacy-path, and retired-skill references.",
        parents=[common],
    )
    _add_ssh_options(audit_parser, required=False)
    audit_parser.add_argument(
        "--kind",
        action="append",
        choices=sorted(AUDIT_PATTERNS),
        help="Restrict to one audit kind [repeatable]; default: all.",
    )
    audit_parser.add_argument(
        "--paths-from", help="File listing paths to scan, one per line ('-' for stdin)."
    )
    audit_parser.add_argument("paths", nargs="*", help="Paths to scan.")
    audit_parser.set_defaults(func=cmd_audit_scan)

    map_parser = sub.add_parser(
        "map-paths",
        help="Map legacy repo-relative paths onto the current layout, flagging ambiguous ones.",
        parents=[common],
    )
    map_parser.add_argument(
        "--paths-from", help="File listing paths to map, one per line ('-' for stdin)."
    )
    map_parser.add_argument("paths", nargs="*", help="Legacy paths to map.")
    map_parser.set_defaults(func=cmd_map_paths)

    rewrite_parser = sub.add_parser(
        "rewrite-refs",
        help="Rewrite legacy path references inside migrated files, reporting every substitution.",
        parents=[common],
    )
    rewrite_parser.add_argument(
        "--paths-from",
        help="File listing paths to rewrite, one per line ('-' for stdin).",
    )
    rewrite_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report the substitutions without writing.",
    )
    rewrite_parser.add_argument("paths", nargs="*", help="Files to rewrite in place.")
    rewrite_parser.set_defaults(func=cmd_rewrite_refs)

    recreate_parser = sub.add_parser(
        "recreate-agents",
        help="Recreate the source's agents here as dormant chats with their sessions adopted.",
        parents=[common],
    )
    recreate_parser.add_argument(
        "--agents-json", required=True, help="The list-agents output to recreate from."
    )
    recreate_parser.add_argument(
        "--sessions-dir",
        required=True,
        help="Local directory holding the session JSONLs copied off the source, searched recursively.",
    )
    recreate_parser.add_argument(
        "--source-repo-root",
        required=True,
        help="The source's repo root (from detect-layout); an agent that worked elsewhere is recreated in that folder.",
    )
    recreate_parser.add_argument(
        "--accounts-dir",
        default=DEFAULT_ACCOUNTS_DIR,
        help="This workspace's chat accounts dir, holding the account folders the chats are bound to.",
    )
    recreate_parser.add_argument(
        "--mngr-binary", default="mngr", help="The mngr binary to call."
    )
    recreate_parser.set_defaults(func=cmd_recreate_agents)

    desktops_parser = sub.add_parser(
        "restore-desktops",
        help="Bring the source's desktops, their visitors, and each person's arrangement of them into this workspace's shell.",
        parents=[common],
    )
    _add_ssh_options(desktops_parser, required=True)
    desktops_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo checkout (from detect-layout).",
    )
    desktops_parser.add_argument(
        "--layout",
        required=True,
        choices=[LAYOUT_PRE_DECLUTTER, LAYOUT_CURRENT],
        help="The source's layout (from detect-layout); a pre-declutter source's windows are not carried.",
    )
    desktops_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the import and what it leaves behind; change nothing.",
    )
    desktops_parser.set_defaults(func=cmd_restore_desktops)

    convert_parser = sub.add_parser(
        "convert-packages",
        help="Convert every landed user app, service and lib to a standalone uv project.",
    )
    convert_parser.add_argument(
        "--shared-lock",
        type=Path,
        default=None,
        help="The source workspace's uv.lock, the versions its packages ran on.",
    )
    convert_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print each package's changes; make none.",
    )
    convert_parser.set_defaults(func=cmd_convert_packages)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DataCopyError as exc:
        print(
            json.dumps({"error": "data_copy_failed", "detail": str(exc)}),
            file=sys.stderr,
        )
        return 1
    except SshError as exc:
        print(
            json.dumps(
                {
                    "error": "ssh_unreachable",
                    "detail": str(exc),
                    "hint": (
                        "The source workspace could not be reached. The brokered SSH grant is "
                        "time-limited -- re-request it and retry; if that fails, the old host is "
                        "offline and must be started first."
                    ),
                }
            ),
            file=sys.stderr,
        )
        return EXIT_SSH_UNREACHABLE


if __name__ == "__main__":
    sys.exit(main())
