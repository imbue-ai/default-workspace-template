"""What a migration takes from the chat app: how it creates a room, where a room keeps its transcript, where it keeps
each chat's records, and which chat a chat window's path shows.

It loads the chat app, which an entry point may not pay for at import (``system/test_entry_point_import_cost.py``),
so only the subcommands that use it import it.
"""

from __future__ import annotations

import shlex
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from imbue.chat.agent_manager import ROOM_CREATE_SETTINGS
from imbue.chat.chat_handoffs import create_command_env
from imbue.chat.chat_intakes import CHAT_QUERY_KEY, chat_id_selected_by_window_path
from imbue.chat.chat_records import (
    CHAT_RECORDS_DIRNAME,
    ChatRecordError,
    FileChatRecordStore,
)
from imbue.chat.config import DEFAULT_CHAT_DATA_DIR
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.room.transcript import TRANSCRIPT_RELATIVE_PATH
from imbue.chat.primitives import CHAT_APP_NAME, ChatId
from imbue.mngr.primitives import AgentId

HARNESS_ROOM: Final[str] = str(HarnessType.ROOM)
ROOM_TRANSCRIPT_RELATIVE_PATH: Final[Path] = TRANSCRIPT_RELATIVE_PATH


def build_room_recreate_argv(
    name: str,
    agent_id: str,
    work_dir: str,
    transcript_file: str,
    labels: Sequence[str],
    mngr_binary: str = "mngr",
) -> list[str]:
    """Build the ``mngr create`` argv that recreates one room here, with its transcript.

    The create the chat app gives a room: its own type and no role template, run in place, up whenever the host
    is, and with the workspace's create defaults (the default account's label and environment) cleared, since a
    room runs on no account. A room has no session to adopt; its history is one file under its state dir, which a
    provision command copies in before the room's reader starts. ``transcript_file`` is ``""`` for a room with no
    transcript, which comes back empty. ``agent_id`` is minted by the caller, as the chat app mints its own, and
    names the room's chat in its environment.
    """
    argv = [
        mngr_binary,
        "create",
        name,
        "--id",
        agent_id,
        "--type",
        HARNESS_ROOM,
        "--transfer",
        "none",
        "--start-on-boot",
        *ROOM_CREATE_SETTINGS,
        "--env",
        f"MINDS_CHAT_ID={agent_id}",
        "--no-connect",
        "--from",
        f":{work_dir}",
    ]
    for label in labels:
        argv.extend(["--label", label])
    if transcript_file:
        destination = f'"$MNGR_AGENT_STATE_DIR"/{ROOM_TRANSCRIPT_RELATIVE_PATH}'
        argv.extend(
            [
                "--extra-provision-command",
                f'mkdir -p "$MNGR_AGENT_STATE_DIR"/{ROOM_TRANSCRIPT_RELATIVE_PATH.parent} && '
                f"cp {shlex.quote(transcript_file)} {destination}",
            ]
        )
    return argv


def mint_agent_id() -> str:
    """A new agent id for a recreated agent, never its source's: the source agent may still be live on the old host.

    Minted here rather than by mngr, as the chat app mints its own, so the chat's records can be put in place before
    the agent exists.
    """
    return str(AgentId())


def room_process_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a room's ``mngr create`` runs under: the chat app's, which lets it create with no account."""
    return create_command_env(HarnessType.ROOM, dict(environ))


_RECORD_NAMES_OLD_IDS: Final[str] = (
    "left in place: the source chat's record names its agents by their old ids"
)


def _chats_root(repo_root: Path) -> Path:
    return repo_root / DEFAULT_CHAT_DATA_DIR / CHAT_RECORDS_DIRNAME


def copy_chat_records(
    repo_root: Path, source_agent_id: str, created_agent_id: str
) -> str:
    """Give a recreated chat the records its source chat kept, and say what was done.

    The chat app keeps each chat's records (who wrote each message, its naming, autocompact and fast-mode
    settings) in a folder named by the chat's id, which is its first member's id: for a chat that only ever ran
    on one agent, that agent's. The data copy brings the source chat's folder over under the old id, so it is
    copied to the new agent's id, before the agent exists for the chat app to see. A copy rather than a move, so
    anything that names the old folder still finds it. A chat with a ``record.json`` (one that was handed off, a
    seeded chat, whose first member is its seed, or one whose account switch had not finished) keeps its records
    under its first member's id, in a record that names its agents by their old ids, so they are left alone.
    """
    chats_root = _chats_root(repo_root)
    store = FileChatRecordStore(root=chats_root)
    source = chats_root / source_agent_id
    if not source.is_dir():
        if any(
            source_agent_id in record.member_agent_ids
            for record in store.read_all().values()
        ):
            return _RECORD_NAMES_OLD_IDS
        return "none"
    try:
        record = store.read(ChatId(source_agent_id))
    except ChatRecordError as e:
        return f"left in place: its chat record is unreadable ({e})"
    if record is not None:
        return _RECORD_NAMES_OLD_IDS
    shutil.copytree(source, chats_root / created_agent_id)
    return "copied"


def discard_chat_records(repo_root: Path, created_agent_id: str) -> None:
    """Remove the records copied for an agent whose create then failed: its id is fresh, so the folder is only ours."""
    shutil.rmtree(_chats_root(repo_root) / created_agent_id, ignore_errors=True)


def is_chat_window_app(app: str) -> bool:
    """Whether a desktop window of ``app`` is one of the chat app's, whose path may name a chat."""
    return app == CHAT_APP_NAME


def chat_id_named_by_window_path(path: str) -> str | None:
    """The chat a chat window's path shows, by the chat app's own reading of it; None for one that names none."""
    chat_id = chat_id_selected_by_window_path(path)
    return str(chat_id) if chat_id is not None else None


def remap_chat_window_path(
    path: str, created_agent_id_by_source_id: Mapping[str, str]
) -> str | None:
    """A chat window's path with the chat it names pointed at the chat recreated from it; the path unchanged when it
    names none, and None when the chat it names was not recreated.

    The root's ``?chat=`` keeps its place in the query; a chat's own page or one of its subagent views becomes the
    recreated chat's page, since a subagent view names the old agent and session."""
    source_id = chat_id_named_by_window_path(path)
    if source_id is None:
        return path
    created_id = created_agent_id_by_source_id.get(source_id)
    if created_id is None:
        return None
    parts = urlsplit(path)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if not any(key == CHAT_QUERY_KEY for key, _ in query):
        return urlunsplit(parts._replace(path=f"/{created_id}"))
    remapped = [
        (key, created_id if key == CHAT_QUERY_KEY else value) for key, value in query
    ]
    return urlunsplit(parts._replace(query=urlencode(remapped)))
