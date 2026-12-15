"""Recreating the old workspace's agents here, each from its sessions.

Holds the ``recreate-agents`` subcommand.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Mapping, Sequence

from migrate_workspace_skill.checkpoints import checkpoint_path, local_repo_root_value
from migrate_workspace_skill.source_agents import (
    ACCOUNT_LABEL,
    CUSTOM_SOURCE_LABEL,
    HARNESS_CLAUDE,
    HARNESS_CODEX,
    LABELS_NOT_CARRIED,
)
from migrate_workspace_skill.source_ssh import shell_quote

# The ledger of the agents recreated so far, one JSON record per line, under the checkpoint dir.
RECREATE_LEDGER = "recreated-agents.jsonl"

# The creation labels, which drive the OOM shedding bands.
_USER_CREATED_LABEL = "user_created"
_AGENT_CREATED_LABEL = "agent_created"


# The label the chat app titles a chat by.
DISPLAY_NAME_LABEL = "display_name"

# How launch-custom-agent creates a custom coding agent: on the ``custom`` role template
# rather than ``chat``. That template deliberately replaces agent-type settings, which
# mngr's narrowing guard admits only with this setting on.
_CHAT_TEMPLATE = "chat"
_CUSTOM_TEMPLATE = "custom"
_CUSTOM_CREATE_ENV = {"MNGR__ALLOW_SETTINGS_KEY_ASSIGNMENT_NARROWING": "true"}


def plan_agent_names(
    existing: Sequence[str], desired: Sequence[tuple[str, str]]
) -> dict[str, str]:
    """Assign each source agent a free name here, auto-suffixing collisions.

    ``desired`` is ``(agent_id, name)`` pairs and the result is keyed by
    **agent id**, not name: the inventory can legitimately hold two agents with
    the same name (a destroyed agent preserved under a name a later one reused),
    and a name-keyed result would collapse them into one.

    An agent-name collision is cosmetic -- the agent carries no wiring another
    agent could conflict with -- so it is resolved automatically as ``<name>-2``,
    ``<name>-3``, ... and reported. (Apps, skills, and ports collide for real and
    are never auto-resolved; the skill stops and asks for those.) Later entries
    also avoid names taken by earlier ones.
    """
    taken = set(existing)
    resolved: dict[str, str] = {}
    for agent_id, name in desired:
        candidate = name
        suffix = 2
        while candidate in taken:
            candidate = f"{name}-{suffix}"
            suffix += 1
        taken.add(candidate)
        resolved[agent_id] = candidate
    return resolved


def derive_recreate_labels(
    source_labels: Mapping[str, str], display_name: str = ""
) -> list[str]:
    """Return the ``KEY=VALUE`` labels a recreated agent keeps.

    Carries every source label but :data:`LABELS_NOT_CARRIED`: the creation
    label, so the recreated agent lands in the same OOM shedding band, and the
    labels an app finds its chats by. When the source carried neither creation
    label (an early workspace, or a hand-made agent), defaults to
    ``user_created=true``: a migrated chat is the user's content, and an
    unbanded agent would otherwise be shed ahead of workers. ``display_name``
    (see :func:`recreated_display_name`) is the title the chat app shows.
    """
    labels = [
        f"{key}={value}"
        for key, value in source_labels.items()
        if key not in LABELS_NOT_CARRIED
    ]
    if not any(
        key in source_labels for key in (_USER_CREATED_LABEL, _AGENT_CREATED_LABEL)
    ):
        labels.insert(0, f"{_USER_CREATED_LABEL}=true")
    if display_name:
        labels.append(f"{DISPLAY_NAME_LABEL}={display_name}")
    return labels


def recreated_display_name(
    source_labels: Mapping[str, str], source_name: str, created_name: str
) -> str:
    """The title a recreated chat is shown under: its source's, numbered like its name when that was taken here.

    The chat app titles a chat by its ``display_name`` label and names the agent
    after the title's canonical form ("Chat 2" -> "Chat-2"), so a chat renamed
    from ``Main`` to ``Main-2`` on a collision is titled "Main 2". ``""`` for a
    source with no title, which the chat app then shows by its agent name.
    """
    title = source_labels.get(DISPLAY_NAME_LABEL, "")
    if not title or created_name == source_name:
        return title
    return f"{title} {created_name.removeprefix(source_name).lstrip('-')}"


def account_binding_args(harness: str, account_dir: str) -> list[str]:
    """The ``mngr create`` arguments that bind a new agent of ``harness`` to the account folder.

    The same binding the chat app gives a chat it creates
    (``system/apps/chat/imbue/chat/harnesses/account_binding.py``), which has
    to ride the create: mngr starts the agent and waits for readiness before
    returning, so a binding applied afterwards would land after the first turn
    ran on the wrong credential. Claude binds through its config dir, which
    mngr sources from the agent's env file; codex binds by repointing the
    ``auth.json`` link that provisioning writes under the agent's own codex
    home at the account's, through a provision command that runs after
    provisioning and before the start (the state dir is only known then, so
    the shell expands it). Another harness gets no binding here and so runs
    on the workspace's default account.
    """
    if harness == HARNESS_CLAUDE:
        return ["--env", f"CLAUDE_CONFIG_DIR={account_dir}"]
    if harness == HARNESS_CODEX:
        codex_home = '"$MNGR_AGENT_STATE_DIR"/plugin/codex/home'
        source = shell_quote(f"{account_dir}/auth.json")
        return [
            "--extra-provision-command",
            f"mkdir -p {codex_home} && ln -sfn {source} {codex_home}/auth.json",
        ]
    return []


def account_process_env(harness: str, account_dir: str) -> dict[str, str]:
    """The environment the ``mngr create`` process itself runs under to bind a new agent to the account folder.

    The create's own environment, on top of :func:`account_binding_args`: the
    workspace runs claude without a per-agent config dir
    (``isolate_local_config_dir = false``), and in that mode mngr files an
    adopted session under the ``CLAUDE_CONFIG_DIR`` of the process running the
    create -- never under the ``--env`` value, which only reaches the agent's
    env file. A migrating chat runs with its own account folder in that
    variable, so without this every adopted claude session would land in the
    migrating chat's account while the recreated chat read from its own, and
    come back empty. The same scoping the chat app gives its own CLI calls
    (``AccountBinding.account_env``). Codex copies a rollout into the agent's
    own codex home, which the process env plays no part in, so it and any other
    harness get nothing here.
    """
    if harness == HARNESS_CLAUDE and account_dir:
        return {"CLAUDE_CONFIG_DIR": account_dir}
    return {}


def create_process_env(
    harness: str, account_dir: str, source_labels: Mapping[str, str]
) -> dict[str, str]:
    """The environment a recreating ``mngr create`` runs under, on top of the migrator's own.

    The account scoping of :func:`account_process_env`, plus, for a custom coding
    agent, the narrowing setting its ``custom`` template needs.
    """
    return {
        **account_process_env(harness, account_dir),
        **(_CUSTOM_CREATE_ENV if CUSTOM_SOURCE_LABEL in source_labels else {}),
    }


def build_recreate_argv(
    name: str,
    harness: str,
    session_files: Sequence[str],
    source_labels: Mapping[str, str],
    work_dir: str,
    agent_id: str,
    account_dir: str = "",
    display_name: str = "",
    extra_templates: Sequence[str] = (),
    mngr_binary: str = "mngr",
) -> list[str]:
    """Build the ``mngr create`` argv that recreates one agent here, dormant.

    ``--type`` selects the harness the way the chat app does (there is no
    per-harness create template); ``--template chat`` matches how the chat app
    creates a chat agent, so the recreated agent gets a tab, and that template
    runs it in place (``transfer = none``) rather than cutting a worktree.
    A custom coding agent (one carrying ``custom_source``) gets the ``custom``
    template in its place, as launch-custom-agent creates it, and runs in place
    by ``--transfer none``: that template points each harness's launch command at
    this workspace's checkout, which the agent's own folder is not.
    ``extra_templates`` are stacked after it: the create templates something
    other than the chat app made the source agent with.
    ``--from :<work_dir>`` names that place: this workspace's checkout for an
    agent that worked in the source's, or the folder a project-folder agent
    worked in, which the data step brought over at the same path. It is always
    passed, because without it mngr runs the agent in the git root of the
    create's cwd, and the migrator runs from its own worktree. Each ``--adopt``
    copies one session in, and the last one listed is the session it resumes.
    ``account_dir`` binds the agent to the account it ran on (see
    :func:`account_binding_args`) and stamps the chat app's account label, so
    the app shows which account the chat is on.
    ``--no-connect`` keeps the create from attaching a terminal. ``agent_id``
    is a fresh one (see ``chat_app_contract.mint_agent_id``), and names the
    agent's chat in its environment, as the chat app's own creates do.
    """
    is_custom = CUSTOM_SOURCE_LABEL in source_labels
    argv = [
        mngr_binary,
        "create",
        name,
        "--id",
        agent_id,
        "--type",
        harness,
        "--template",
        _CUSTOM_TEMPLATE if is_custom else _CHAT_TEMPLATE,
        *(["--transfer", "none"] if is_custom else []),
        *(arg for template in extra_templates for arg in ("--template", template)),
        "--env",
        f"MINDS_CHAT_ID={agent_id}",
        "--no-connect",
        "--from",
        f":{work_dir}",
    ]
    for session_file in session_files:
        argv.extend(["--adopt", session_file])
    for label in derive_recreate_labels(source_labels, display_name):
        argv.extend(["--label", label])
    if account_dir:
        argv.extend(account_binding_args(harness, account_dir))
        argv.extend(["--label", f"{ACCOUNT_LABEL}={Path(account_dir).name}"])
    return argv


def _skipped_result(agent: Mapping[str, object], reason: str) -> dict[str, object]:
    """The recreate-agents result for an agent left alone this run, with why."""
    return {
        "source_agent_id": agent["agent_id"],
        "name": agent["name"],
        "status": "skipped",
        "reason": reason,
    }


def cmd_recreate_agents(args: argparse.Namespace) -> int:
    from migrate_workspace_skill.chat_app_contract import (
        HARNESS_ROOM,
        build_room_recreate_argv,
        copy_chat_records,
        discard_chat_records,
        mint_agent_id,
        room_process_env,
    )

    inventory = json.loads(Path(args.agents_json).read_text(encoding="utf-8"))
    ledger_path = checkpoint_path(args, RECREATE_LEDGER)
    already: dict[str, str] = {}
    if ledger_path.is_file():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                already[record["source_agent_id"]] = record["created_name"]

    candidates = [
        agent for agent in inventory["agents"] if not agent["excluded_because"]
    ]
    pending = [agent for agent in candidates if agent["agent_id"] not in already]
    existing_names = _local_agent_names(args.mngr_binary)
    name_plan = plan_agent_names(
        [*existing_names, *already.values()],
        [(agent["agent_id"], agent["name"]) for agent in pending],
    )

    # Staged sessions are looked up by file name anywhere under the staging
    # dir: session ids are UUIDs, so names cannot collide, and keeping the
    # source's tree is what lets codex's adopt find the ``sessions/`` root
    # above a rollout. Every room's transcript has the same name, so a room's
    # is found at its place in that tree instead.
    sessions_dir = Path(args.sessions_dir)
    staged_by_name = {path.name: path for path in sessions_dir.rglob("*.jsonl")}
    results: list[dict[str, object]] = []
    for agent in pending:
        created_name = name_plan[agent["agent_id"]]
        is_room = agent["harness"] == HARNESS_ROOM
        if is_room:
            staged = [
                sessions_dir / Path(remote).relative_to(inventory["host_dir"])
                for remote in agent["session_files"]
            ]
            missing = [str(path) for path in staged if not path.is_file()]
        else:
            session_names = [Path(remote).name for remote in agent["session_files"]]
            missing = [name for name in session_names if name not in staged_by_name]
            staged = [staged_by_name[name] for name in session_names if not missing]
        if missing:
            results.append(
                _skipped_result(agent, f"session files not staged locally: {missing}")
            )
            continue
        work_dir = (
            str(local_repo_root_value(args))
            if agent["work_dir"] in ("", args.source_repo_root)
            else agent["work_dir"]
        )
        if not Path(work_dir).is_dir():
            results.append(
                _skipped_result(
                    agent,
                    f"its work dir {work_dir} is not present here; bring it over first",
                )
            )
            continue
        # A room runs on no account, whatever account label an older create stamped on it.
        account_dir = (
            str(Path(args.accounts_dir) / agent["account_id"])
            if agent["account_id"] and not is_room
            else ""
        )
        if account_dir and not Path(account_dir).is_dir():
            results.append(
                _skipped_result(
                    agent,
                    f"its account folder {account_dir} is not present here; bring the accounts over first",
                )
            )
            continue
        # The worker writes these into the inventory by hand.
        extra_templates = [] if is_room else agent["extra_templates"]
        if not isinstance(extra_templates, list) or not all(
            isinstance(template, str) and template for template in extra_templates
        ):
            results.append(
                _skipped_result(
                    agent,
                    f"its extra_templates must be a list of template names, not {extra_templates!r}",
                )
            )
            continue
        session_files = [str(path) for path in staged]
        display_name = recreated_display_name(
            agent["labels"], agent["name"], created_name
        )
        created_agent_id = mint_agent_id()
        local_repo_root = local_repo_root_value(args)
        chat_records = copy_chat_records(
            local_repo_root, agent["agent_id"], created_agent_id
        )
        if is_room:
            argv = build_room_recreate_argv(
                created_name,
                created_agent_id,
                work_dir,
                session_files[0] if session_files else "",
                derive_recreate_labels(agent["labels"], display_name),
                mngr_binary=args.mngr_binary,
            )
            create_env = room_process_env(os.environ)
        else:
            argv = build_recreate_argv(
                created_name,
                agent["harness"],
                session_files,
                agent["labels"],
                work_dir,
                created_agent_id,
                account_dir=account_dir,
                display_name=display_name,
                extra_templates=extra_templates,
                mngr_binary=args.mngr_binary,
            )
            create_env = {
                **os.environ,
                **create_process_env(agent["harness"], account_dir, agent["labels"]),
            }
        create = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            env=create_env,
        )
        if create.returncode != 0:
            discard_chat_records(local_repo_root, created_agent_id)
            results.append(
                {
                    "source_agent_id": agent["agent_id"],
                    "name": agent["name"],
                    "status": "failed",
                    "argv": argv,
                    "stderr": create.stderr.strip()[:2000],
                }
            )
            continue
        # Leave a chat dormant: the tab renders from the adopted JSONL regardless
        # of process state, and a message revives the agent. Recreating every old
        # agent *running* would flood the workspace with live processes. A room
        # stays up: a message does not revive a stopped one, and its process only
        # reads its pane.
        is_stopped = (
            not is_room
            and subprocess.run(
                [args.mngr_binary, "stop", created_name],
                capture_output=True,
                text=True,
                check=False,
            ).returncode
            == 0
        )
        record = {
            "source_agent_id": agent["agent_id"],
            "source_name": agent["name"],
            "created_name": created_name,
            "created_agent_id": created_agent_id,
            "renamed": created_name != agent["name"],
            "adopted_sessions": session_files,
            "stopped": is_stopped,
            "chat_records": chat_records,
        }
        with ledger_path.open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(record) + "\n")
        results.append({**record, "status": "created"})

    print(
        json.dumps(
            {
                "already_recreated": already,
                "excluded": [
                    {"name": agent["name"], "reason": agent["excluded_because"]}
                    for agent in inventory["agents"]
                    if agent["excluded_because"]
                ],
                "results": results,
                "ledger": str(ledger_path),
            },
            indent=2,
        )
    )
    return 0 if all(result["status"] != "failed" for result in results) else 1


def _local_agent_names(mngr_binary: str) -> list[str]:
    """The agent names already in use on this host."""
    result = subprocess.run(
        [mngr_binary, "ls", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    return [
        str(agent.get("name", ""))
        for agent in json.loads(result.stdout).get("agents", [])
    ]
