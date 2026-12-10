"""The old workspace's desktops: staging their files here, and laying them out again.

Holds the ``restore-desktops`` subcommand.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from workspace_layout.state_names import (
    DESKTOP_STATE_FILE_GLOBS,
    DESKTOP_STATE_FILENAMES,
)

from migrate_workspace_skill.checkpoints import cached, checkpoint_path, emit
from migrate_workspace_skill.source_layout import DATA_DIR_BY_LAYOUT, LAYOUT_CURRENT
from migrate_workspace_skill.source_ssh import (
    SshTarget,
    read_remote_files,
    run_remote,
    shell_quote,
    ssh_target,
)

# The shell's state, relative to a data root. Its desktop state is machine state the data copy leaves behind: the
# live shell here would read copied files behind its back, and they name clients and chats that do not exist here,
# so ``restore-desktops`` imports it through the shell instead.
SHELL_STATE_DIR = ".state/system_interface"


def desktop_state_listing_command(state_dir: str) -> str:
    """Shell that prints, one per line and relative to ``state_dir``, every desktop-state file the source has.

    A builder rather than an inline argument so it can be run against a real shell without an SSH target; a source
    with no state directory prints nothing.
    """
    names = " ".join(shell_quote(name) for name in DESKTOP_STATE_FILENAMES)
    globs = " ".join(DESKTOP_STATE_FILE_GLOBS)
    return (
        f"cd {shell_quote(state_dir)} 2>/dev/null || exit 0; "
        f'for path in {names} {globs}; do [ -f "$path" ] && printf \'%s\\n\' "$path"; done; exit 0'
    )


def _stage_source_desktop_state(
    target: SshTarget, source_state_dir: str, staging_dir: Path
) -> None:
    """Copy the source's desktop-state files under ``staging_dir`` at their places relative to its shell's state
    directory."""
    relative_paths = [
        line.strip()
        for line in run_remote(
            target, desktop_state_listing_command(source_state_dir)
        ).splitlines()
        if line.strip()
    ]
    contents = read_remote_files(
        target, [f"{source_state_dir}/{relative}" for relative in relative_paths]
    )
    for relative in relative_paths:
        text = contents.get(f"{source_state_dir}/{relative}")
        if text is None:
            continue
        destination = staging_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")


def _staged_source_desktops(args: argparse.Namespace) -> tuple[Path, list[str]]:
    """The checkpoint directory holding the source's desktop-state files, and the files it holds.

    A first pass, or ``--refresh``, stages them afresh into a directory of its own and only then puts it in place of
    the old one, so a later pass never reads a staging that was cut short or files the source no longer has."""
    staging_dir = checkpoint_path(args, "source-desktops")
    if getattr(args, "refresh", False) or not staging_dir.is_dir():
        incoming = staging_dir.with_name(f"{staging_dir.name}.incoming")
        if incoming.exists():
            shutil.rmtree(incoming)
        incoming.mkdir()
        _stage_source_desktop_state(
            ssh_target(args),
            f"{args.repo_root}/{DATA_DIR_BY_LAYOUT[LAYOUT_CURRENT]}/{SHELL_STATE_DIR}",
            incoming,
        )
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        incoming.rename(staging_dir)
    staged = sorted(
        str(path.relative_to(staging_dir))
        for path in staging_dir.rglob("*")
        if path.is_file()
    )
    return staging_dir, staged


def _created_agent_id_by_source_id(ledger_path: Path) -> dict[str, str]:
    """The recreated agents' ids by their source's, from the recreate-agents ledger; empty with no ledger."""
    if not ledger_path.is_file():
        return {}
    created: dict[str, str] = {}
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            if record.get("created_agent_id"):
                created[record["source_agent_id"]] = record["created_agent_id"]
    return created


def cmd_restore_desktops(args: argparse.Namespace) -> int:
    from imbue.system_interface.shell.desktop_export import export_desktops
    from workspace_layout.client import ShellLayoutClient
    from workspace_layout.errors import ShellRefusedOpError, ShellUnreachableError
    from workspace_layout.shell_url import shell_base_url

    from migrate_workspace_skill.desktop_restore import (
        chat_ids_named_by,
        plan_desktop_import,
        themes_left_behind,
    )

    if args.layout != LAYOUT_CURRENT:
        print(
            json.dumps(
                {
                    "status": "not_carried",
                    "reason": "a pre-declutter workspace kept its windows in a layout this one cannot read",
                }
            )
        )
        return 0
    if cached(args, "desktops-restored.json"):
        return 0

    staging_dir, staged = _staged_source_desktops(args)
    export = export_desktops(staging_dir)
    if export is None:
        print(
            json.dumps(
                {
                    "status": "not_carried",
                    "reason": "the old workspace kept no desktops",
                    "staged": staged,
                }
            )
        )
        return 0
    ledger_path = checkpoint_path(args, "recreated-agents.jsonl")
    if chat_ids_named_by(export) and not ledger_path.is_file():
        print(
            json.dumps(
                {
                    "status": "chats_not_recreated",
                    "detail": f"the old desktops show chats, and no chat has been recreated yet ({ledger_path} "
                    "is missing): run recreate-agents first, so each chat window can follow its chat",
                }
            )
        )
        return 1

    shell = ShellLayoutClient(
        shell_url=shell_base_url(), requester=None, timeout_seconds=30.0
    )
    try:
        inventory = shell.inventory()
        plan = plan_desktop_import(
            export,
            {
                str(app.name): frozenset(
                    str(launch_path.id) for launch_path in app.launch_paths
                )
                for app in inventory.apps
            },
            _created_agent_id_by_source_id(ledger_path),
        )
        left_behind = [entry.model_dump(mode="json") for entry in plan.left_behind]
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "status": "planned",
                        "body": plan.body.model_dump(mode="json"),
                        "left_behind": left_behind,
                    },
                    indent=2,
                )
            )
            return 0
        answer = shell.import_desktops(plan.body)
    except (ShellUnreachableError, ShellRefusedOpError) as e:
        print(json.dumps({"status": "failed", "detail": str(e)}))
        return 1
    name_by_desktop_id = {desktop.id: desktop.name for desktop in plan.body.desktops}
    return emit(
        args,
        "desktops-restored.json",
        {
            "status": "restored",
            "desktops": [
                name_by_desktop_id[desktop_id] for desktop_id in answer.desktop_ids
            ],
            "visitors": [
                visitor.email or str(visitor.user_id) for visitor in plan.body.visitors
            ],
            "arrangements_for": [
                str(arrangement.participant) for arrangement in plan.body.arrangements
            ],
            "rearranged_clients": [
                str(client_id) for client_id in answer.rearranged_client_ids
            ],
            "carried_until": answer.carried_until.isoformat(),
            "left_behind": [
                *left_behind,
                *(
                    entry.model_dump(mode="json")
                    for entry in themes_left_behind(answer, plan.body)
                ),
            ],
        },
    )
