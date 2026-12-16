"""The old workspace's agents, and the sessions each one resumes.

Holds the ``list-agents`` subcommand.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
from typing import Mapping, NamedTuple, Sequence

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.source_ssh import (
    read_remote_files,
    run_remote,
    shell_quote,
    split_sections,
    ssh_target,
)

# The one agent never brought over: it is the source workspace's primary agent
# (``is_primary=true``), and a second primary makes this workspace ambiguous to
# discovery. Its background services are provided here by our own primary.
EXCLUDED_AGENT_NAME = "system-services"


# The label the chat app stamps with the account a chat runs on; the recreated
# agent is bound to the same account here.
ACCOUNT_LABEL = "account"

# The label launch-custom-agent stamps on a custom coding agent: the folder it works on.
CUSTOM_SOURCE_LABEL = "custom_source"

# The labels a recreated agent does not copy from its source: the ones recreation
# sets itself (the title the chat app shows it under, the account it is bound to,
# and the template repository mngr derives from the checkout's git remote),
# the ones that tie it to the old workspace (its chat's membership and the
# recurrence its chat's runs belong to, the primary's
# mark, the workspace's id, the routine whose runs it held, whose runner makes its
# own agent here, the update dispatch that made it, the lead, launching agent and
# run folder of a background worker, and the archive mark mngr set when a stop or
# handoff there retired it, which mngr cannot take off again), and the ones the
# chat app opens a window for on first sight (``imbue.chat.auto_open``).
LABELS_NOT_CARRIED = frozenset(
    {
        "display_name",
        ACCOUNT_LABEL,
        "remote",
        "chat_id",
        "chat_seq",
        "recurrence_id",
        "recurrence_seq",
        "is_primary",
        "workspace",
        "routine",
        "automation",
        "update_dispatch_attempt",
        "lead_agent",
        "lead_agent_id",
        "runtime_dir",
        "archived_at",
        "auto_open",
        "assist",
    }
)

# The other labels the workspace's own chat creates set: the creation band, the
# project a chat is filed in, its idle compaction setting, the app a chat about an
# app is about, and the folder a custom coding agent works on.
CHAT_CREATE_LABELS = frozenset(
    {
        "user_created",
        "agent_created",
        "project",
        "autocompact",
        "app_chat",
        CUSTOM_SOURCE_LABEL,
    }
)


# The harnesses whose sessions this flow can enumerate and adopt.
HARNESS_CLAUDE = "claude"
HARNESS_CODEX = "codex"

# Where the chat app keeps one folder per signed-in provider account; a chat's
# transcripts sit under its account's folder, and a recreated chat is bound to
# the same folder here.
DEFAULT_ACCOUNTS_DIR = "/home/user/.minds/accounts"


class SourceAgent(NamedTuple):
    """One agent found on the source host, with the sessions it should resume."""

    name: str
    agent_id: str
    labels: dict[str, str]
    is_preserved: bool
    harness: str
    account_id: str
    work_dir: str
    session_files: tuple[str, ...]
    unresolved_session_ids: tuple[str, ...]
    excluded_because: str
    role_labels: dict[str, str]
    extra_templates: tuple[str, ...]


def role_labels(labels: Mapping[str, str], *, is_room: bool) -> dict[str, str]:
    """The labels a recreated agent carries that no chat create of the workspace's own sets.

    Something else made such an agent, most often an app of the user's that finds
    it by these labels and created it with a create template of its own, which
    mngr does not record: the worker names that template in ``extra_templates``.
    Empty for a room, whose create stacks no template.
    """
    if is_room:
        return {}
    return {
        key: value
        for key, value in labels.items()
        if key not in LABELS_NOT_CARRIED and key not in CHAT_CREATE_LABELS
    }


# What a deleted agent's archive records it as, in ``<host_dir>/preserved/<name>--<id>/``: mngr writes a
# preservation manifest there on destroy, whose ``identity`` names the agent. An archive from before the
# manifest carries the agent's own ``data.json`` instead, and the oldest carry neither: only the folder's name
# says which agent it was.
PRESERVATION_MANIFEST_NAME = "manifest.json"
AGENT_RECORD_NAME = "data.json"

# Why a deleted agent is not recreated: its whole archive comes over as it is, so the
# ``find-transcripts`` skill reads it here as it did there. One the owner asks for by name is
# recreated as a chat by clearing this reason in the inventory the worker is handed.
DELETED_AGENT_EXCLUSION = (
    "deleted on the source; its archive comes over with the other deleted chats' "
    "(readable as a past transcript), and it is recreated as a chat only if the user asks"
)


class AgentRecord(NamedTuple):
    """What a source agent's own record names: its name, id, harness, labels and folder."""

    name: str
    agent_id: str
    harness: str
    labels: dict[str, str]
    work_dir: str


def parse_agent_record(
    raw: str, is_preserved: bool, fallback_name: str
) -> AgentRecord | None:
    """Parse a live agent's ``data.json``, or a deleted one's preservation manifest or legacy ``data.json``.

    ``None`` for a record that is not JSON or not an object. A manifest names
    no folder: a deleted agent's work dir is ``""``.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    identity = data.get("identity")
    if is_preserved and isinstance(identity, dict):
        labels = {str(k): str(v) for k, v in (identity.get("labels") or {}).items()}
        return AgentRecord(
            name=str(identity.get("agent_name") or fallback_name),
            agent_id=str(identity.get("agent_id") or fallback_name),
            harness=str(identity.get("agent_type") or HARNESS_CLAUDE),
            labels=labels,
            work_dir="",
        )
    labels = {str(k): str(v) for k, v in (data.get("labels") or {}).items()}
    return AgentRecord(
        name=str(data.get("name") or fallback_name),
        agent_id=str(data.get("id") or fallback_name),
        harness=str(data.get("type") or HARNESS_CLAUDE),
        labels=labels,
        work_dir=str(data.get("work_dir") or ""),
    )


# What divides an archive folder's name into the agent's name and id: mngr names it ``<name>--<agent id>``.
_ARCHIVE_NAME_SEPARATOR = "--agent-"


def agent_record_from_archive_name(
    archive_name: str, is_codex: bool
) -> AgentRecord | None:
    """What an archive with no record of its own says of its agent: the name and id in its folder's name.

    ``None`` for a folder name that is not ``<name>--agent-<hex>``. Such an archive names no labels and no
    folder.
    """
    name, separator, agent_hex = archive_name.rpartition(_ARCHIVE_NAME_SEPARATOR)
    if not separator or not name or not agent_hex:
        return None
    return AgentRecord(
        name=name,
        agent_id=f"agent-{agent_hex}",
        harness=HARNESS_CODEX if is_codex else HARNESS_CLAUDE,
        labels={},
        work_dir="",
    )


def is_excluded_agent(name: str, labels: Mapping[str, str]) -> str:
    """Return why an agent must not be recreated here, or ``""`` to bring it over.

    Only the source's primary agent is excluded, matched by its
    ``is_primary=true`` label and by name (a hand-made or partially-written
    ``data.json`` can be missing the label).
    """
    if labels.get("is_primary") == "true":
        return (
            "the source workspace's primary services agent; this workspace has its own"
        )
    if name == EXCLUDED_AGENT_NAME:
        return f"named {EXCLUDED_AGENT_NAME}: the source's primary services agent"
    return ""


def resolve_agent_sessions(
    history_text: str, session_paths: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve an agent's ``claude_session_id_history`` to session JSONL paths.

    ``history_text`` is that file's contents -- an append-only log of
    ``"<session_id> <source>"`` lines, oldest first. ``session_paths`` is the
    flat listing of ``<session_id>.jsonl`` files in a ``projects/`` tree; this
    file is what makes the mapping possible at all, since every chat created on
    the same provider account shares that account's ``CLAUDE_CONFIG_DIR`` and so
    their sessions sit in one tree with nothing but the id to tell them apart.

    Returns ``(session_files, unresolved_ids)`` with the files in history order
    and duplicates dropped, so passing them to ``--adopt`` in order resumes the
    agent's most recent session. ``unresolved_ids`` are history entries with no
    file on disk (an aborted session, or one whose transcript was pruned); they
    are reported rather than silently dropped.
    """
    by_stem = {Path(path).stem: path for path in session_paths}
    session_files: list[str] = []
    unresolved: list[str] = []
    seen: set[str] = set()
    for line in history_text.splitlines():
        session_id = line.strip().split(" ")[0] if line.strip() else ""
        if not session_id or session_id in seen:
            continue
        seen.add(session_id)
        resolved = by_stem.get(session_id)
        if resolved is None:
            unresolved.append(session_id)
        else:
            session_files.append(resolved)
    return tuple(session_files), tuple(unresolved)


def resolve_codex_session(
    root_session_id: str, rollout_paths: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve a codex agent's session to the one rollout file to adopt.

    Codex keeps its transcripts as date-nested ``rollout-<timestamp>-<id>.jsonl``
    files under the agent's own codex home, and mngr records the id it resumes
    in the agent's ``codex_root_session``. That rollout is the one to adopt;
    an agent with no recorded root falls back to its newest rollout (the
    timestamp in the name sorts), and one with no rollout at all has nothing
    to adopt. A recorded id with no file on disk is reported, not dropped.

    ``rollout_paths`` are the rollouts under this one agent's state directory.
    Returns ``(session_files, unresolved_ids)`` in the shape of
    :func:`resolve_agent_sessions`.
    """
    if root_session_id:
        for path in rollout_paths:
            if Path(path).stem.endswith(f"-{root_session_id}"):
                return (path,), ()
        return (), (root_session_id,)
    if rollout_paths:
        return (max(rollout_paths, key=lambda path: Path(path).name),), ()
    return (), ()


# ``--accounts-dir`` is ``<home>/.minds/accounts``, so it names the source's home.
_ACCOUNTS_DIR_UNDER_HOME = (".minds", "accounts")


def _source_home(accounts_dir: str) -> str:
    """The source's home, from its accounts folder; ``""`` for one not at ``<home>/.minds/accounts``."""
    path = PurePosixPath(accounts_dir)
    if path.parts[-2:] != _ACCOUNTS_DIR_UNDER_HOME:
        return ""
    return str(path.parent.parent)


def _work_dir_under_home(work_dir: str, home: str, resolved_home: str) -> str:
    """``work_dir`` under ``home`` where mngr recorded it under the path ``home`` resolves to.

    A workspace's home is a link to its volume (``/home/user`` to ``/mngr-vol/home``), and mngr records the
    folder an agent worked in by its resolved path. Under the home, it reads as the checkout's path the rest of
    the pass uses.
    """
    if not home or not resolved_home or resolved_home == home:
        return work_dir
    if work_dir == resolved_home or work_dir.startswith(resolved_home + "/"):
        return home + work_dir[len(resolved_home) :]
    return work_dir


def cmd_list_agents(args: argparse.Namespace) -> int:
    if cached(args, "agents.json"):
        return 0
    from migrate_workspace_skill.chat_app_contract import (
        HARNESS_ROOM,
        ROOM_TRANSCRIPT_RELATIVE_PATH,
    )

    target = ssh_target(args)
    host_dir = args.host_dir
    accounts_dir = args.accounts_dir
    home = _source_home(accounts_dir)
    # Claude files a chat's sessions under the config dir it runs with: the
    # account's folder on a current source, the primary agent's state dir on an
    # older one, so both trees are walked. Codex keeps each agent's rollouts
    # under that agent's own codex home, and a room its one transcript under its
    # state dir.
    listing = run_remote(
        target,
        f"ls -1 {shell_quote(host_dir + '/agents')} 2>/dev/null; "
        f"echo '---'; ls -1 {shell_quote(host_dir + '/preserved')} 2>/dev/null; "
        f"echo '---'; find {shell_quote(host_dir)} {shell_quote(accounts_dir)} "
        "-path '*/projects/*' -name '*.jsonl' 2>/dev/null; "
        f"echo '---'; find {shell_quote(host_dir)} -path '*/plugin/codex/home/sessions/*' "
        "-name 'rollout-*.jsonl' 2>/dev/null; "
        f"echo '---'; find {shell_quote(host_dir)} "
        f"-path {shell_quote('*/' + str(ROOM_TRANSCRIPT_RELATIVE_PATH))} 2>/dev/null; "
        "echo '---'; "
        + (f"readlink -f {shell_quote(home)} 2>/dev/null" if home else "true"),
    )
    (
        live_names,
        preserved_names,
        session_paths,
        rollout_paths,
        room_paths,
        resolved_home_lines,
    ) = split_sections(listing, 6)
    resolved_home = resolved_home_lines[0] if resolved_home_lines else ""
    read_targets: list[str] = []
    for parent, entries in (("agents", live_names), ("preserved", preserved_names)):
        for entry in entries:
            read_targets.append(f"{host_dir}/{parent}/{entry}/{AGENT_RECORD_NAME}")
            if parent == "preserved":
                read_targets.append(
                    f"{host_dir}/{parent}/{entry}/{PRESERVATION_MANIFEST_NAME}"
                )
            read_targets.append(
                f"{host_dir}/{parent}/{entry}/claude_session_id_history"
            )
            read_targets.append(f"{host_dir}/{parent}/{entry}/codex_root_session")
    files = read_remote_files(target, read_targets)

    agents: list[SourceAgent] = []
    unreadable: list[str] = []
    for parent, entries in (("agents", live_names), ("preserved", preserved_names)):
        for entry in entries:
            agent_dir = f"{host_dir}/{parent}/{entry}"
            is_preserved = parent == "preserved"
            record_path = f"{agent_dir}/{AGENT_RECORD_NAME}"
            if is_preserved and f"{agent_dir}/{PRESERVATION_MANIFEST_NAME}" in files:
                record_path = f"{agent_dir}/{PRESERVATION_MANIFEST_NAME}"
            raw = files.get(record_path)
            if raw is not None:
                record = parse_agent_record(raw, is_preserved, fallback_name=entry)
            elif is_preserved:
                record = agent_record_from_archive_name(
                    entry, is_codex=f"{agent_dir}/codex_root_session" in files
                )
            else:
                record = None
            if record is None:
                unreadable.append(record_path)
                continue
            if record.harness == HARNESS_ROOM:
                room_transcript = f"{agent_dir}/{ROOM_TRANSCRIPT_RELATIVE_PATH}"
                session_files = (
                    (room_transcript,) if room_transcript in room_paths else ()
                )
                unresolved: tuple[str, ...] = ()
            elif record.harness == HARNESS_CODEX:
                session_files, unresolved = resolve_codex_session(
                    files.get(f"{agent_dir}/codex_root_session", "").strip(),
                    [
                        path
                        for path in rollout_paths
                        if path.startswith(agent_dir + "/")
                    ],
                )
            else:
                session_files, unresolved = resolve_agent_sessions(
                    files.get(f"{agent_dir}/claude_session_id_history", ""),
                    session_paths,
                )
            excluded_because = is_excluded_agent(record.name, record.labels)
            if is_preserved and not excluded_because:
                excluded_because = DELETED_AGENT_EXCLUSION
            agents.append(
                SourceAgent(
                    name=record.name,
                    agent_id=record.agent_id,
                    labels=record.labels,
                    is_preserved=is_preserved,
                    harness=record.harness,
                    account_id=record.labels.get(ACCOUNT_LABEL, ""),
                    work_dir=_work_dir_under_home(record.work_dir, home, resolved_home),
                    session_files=session_files,
                    unresolved_session_ids=unresolved,
                    excluded_because=excluded_because,
                    role_labels=role_labels(
                        record.labels, is_room=record.harness == HARNESS_ROOM
                    ),
                    extra_templates=(),
                )
            )
    return emit(
        args,
        "agents.json",
        {
            "host_dir": host_dir,
            "accounts_dir": accounts_dir,
            "agents": [
                agent._asdict() for agent in sorted(agents, key=lambda a: a.name)
            ],
            "unreadable": unreadable,
            "deleted_count": sum(1 for agent in agents if agent.is_preserved),
            "caveat": (
                "Deleted agents (is_preserved) are listed but not recreated: their archives "
                "come over whole and stay readable as past transcripts; clear one's "
                "excluded_because to recreate it as a chat. "
                "An agent with no session file has no transcript to adopt -- it can be "
                "recreated empty or skipped, which is a question for the user. Sessions are "
                "enumerated for claude and codex agents, and a room's one transcript file is "
                "its session; another harness's agent is listed with none. An agent with no "
                "account label is recreated on this workspace's default account. An agent with "
                "role_labels was made by something other than the chat app, most often an app "
                "of the user's with a create template of its own: for each one to be recreated "
                "(no excluded_because), find the template its creator passes and list it in "
                "that agent's extra_templates before recreating."
            ),
        },
    )
