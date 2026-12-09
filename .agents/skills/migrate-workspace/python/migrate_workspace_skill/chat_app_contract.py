"""What recreating agents takes from the chat app: how it creates a room, where a room keeps its transcript, and where
it keeps each chat's records.

It loads the chat app, which an entry point may not pay for at import (``system/test_entry_point_import_cost.py``),
so only the subcommands that use it import it.
"""

from __future__ import annotations

import shlex
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from imbue.chat.agent_manager import ROOM_CREATE_SETTINGS
from imbue.chat.chat_handoffs import create_command_env
from imbue.chat.chat_records import (
    CHAT_RECORDS_DIRNAME,
    ChatRecordError,
    FileChatRecordStore,
)
from imbue.chat.config import DEFAULT_CHAT_DATA_DIR
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.room.transcript import TRANSCRIPT_RELATIVE_PATH
from imbue.chat.primitives import ChatId

HARNESS_ROOM: Final[str] = str(HarnessType.ROOM)
ROOM_TRANSCRIPT_RELATIVE_PATH: Final[Path] = TRANSCRIPT_RELATIVE_PATH


def build_room_recreate_argv(
    name: str,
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
    transcript, which comes back empty.
    """
    argv = [
        mngr_binary,
        "create",
        name,
        "--type",
        HARNESS_ROOM,
        "--transfer",
        "none",
        "--start-on-boot",
        *ROOM_CREATE_SETTINGS,
        "--no-connect",
        "--format",
        "json",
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


def room_process_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a room's ``mngr create`` runs under: the chat app's, which lets it create with no account."""
    return create_command_env(HarnessType.ROOM, dict(environ))


def copy_chat_records(repo_root: Path, source_agent_id: str, created_agent_id: str) -> str:
    """Give a recreated chat the records its source chat kept, and say what was done.

    The chat app keeps each chat's records (who wrote each message, its naming, autocompact and fast-mode
    settings) in a folder named by the chat's id, which for a chat with no handoff is its agent's id. The data
    copy brings the source chat's folder over under the old id, and the recreated agent has a new one, so the
    folder is copied to the new id. A copy rather than a move, so anything that names the old folder still finds
    it. A folder holding a handoff's record belongs to a chat that ran on several agents, whose record names agents
    that are not here, so it is left alone.
    """
    chats_root = repo_root / DEFAULT_CHAT_DATA_DIR / CHAT_RECORDS_DIRNAME
    source = chats_root / source_agent_id
    if not source.is_dir():
        return "none"
    try:
        record = FileChatRecordStore(root=chats_root).read(ChatId(source_agent_id))
    except ChatRecordError as e:
        return f"left in place: its handoff record is unreadable ({e})"
    if record is not None:
        return "left in place: the source chat ran on several agents"
    shutil.copytree(source, chats_root / created_agent_id, dirs_exist_ok=True)
    return "copied"
