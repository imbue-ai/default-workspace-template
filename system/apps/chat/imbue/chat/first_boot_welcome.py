"""A new workspace's welcome chat, opened by the workspace itself.

The bootstrap marks a workspace that is booting for the first time as owing its owner a welcome chat
(``OWES_WELCOME_CHAT_RELATIVE_PATH``). This app opens that chat once it has read its agent list: the same first-run
chat the seed route opens for a client (``POST /api/chats/seed`` with ``is_first_run``), so a workspace gets one
whichever client created it, and one created with no client watching gets one too.

A client from before this may still post its own first-run seed. Whichever comes second finds the chat there: the
seed route answers the chat that exists, and this module reads a taken name as the chat having been opened.

A program inside the workspace can leave something for that chat (``hand_over_to_first_chat``): one assistant turn
and a message the chat sends as the user's own when its first agent launches. The installer does, at the end of a
workspace created with an app. The chat takes both when it is open and nobody has sent to it. While it is still
owed they are kept in a file beside the debt (``HELD_HANDOVER_FILENAME``), so they outlive a restart of this app,
and the chat is opened on them.
"""

import threading
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import ValidationError

from imbue.chat.agent_manager import AgentManager
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentNameConflictError
from imbue.chat.models import FirstChatHandover
from imbue.chat.models import FirstChatHandoverOutcome
from imbue.chat.models import FirstChatHandoverResponse

# Written by the bootstrap (``OWE_WELCOME_CHAT_SIGNAL``) on a workspace's first boot, relative to the workspace's
# root, and removed here once the chat is open.
OWES_WELCOME_CHAT_RELATIVE_PATH: Final[Path] = Path("data/.state/chat/owes_welcome_chat")
# What a handover left for a welcome chat that is still owed, in the debt's own directory.
HELD_HANDOVER_FILENAME: Final[str] = "first_chat_handover.json"

_AGENT_LIST_WAIT_SECONDS: Final[float] = 0.25

# Held while the owed chat is opened and while a handover is decided, so a handover is never kept for a chat that
# has just been opened without it.
_FIRST_CHAT_LOCK: Final[threading.Lock] = threading.Lock()


def held_handover_path(owes_welcome_chat_path: Path) -> Path:
    return owes_welcome_chat_path.with_name(HELD_HANDOVER_FILENAME)


def _write_held_handover(path: Path, handover: FirstChatHandover) -> None:
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(handover.model_dump_json(), encoding="utf-8")
    temp_path.replace(path)


def _read_held_handover(path: Path) -> FirstChatHandover | None:
    """The handover kept for the owed chat; None when there is none, or the file cannot be read as one."""
    if not path.is_file():
        return None
    try:
        return FirstChatHandover.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as e:
        logger.warning("Ignored the handover kept for the welcome chat at {}, which cannot be read: {}", path, e)
        return None


def hand_over_to_first_chat(
    agent_manager: AgentManager, owes_welcome_chat_path: Path, handover: FirstChatHandover
) -> FirstChatHandoverResponse:
    """Leave ``handover`` for the workspace's first chat: taken by the chat when it is open and nobody has sent to
    it, kept for the chat while it is still owed, and otherwise not taken.

    Raises OSError when the handover is to be kept and cannot be written.
    """
    with _FIRST_CHAT_LOCK:
        taken_by = agent_manager.hand_over_to_first_run_chat(handover.turn_text, handover.first_message)
        if taken_by is not None:
            return FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.TAKEN, chat_id=taken_by.chat_id)
        if not owes_welcome_chat_path.exists():
            return FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.NOT_TAKEN, chat_id=None)
        _write_held_handover(held_handover_path(owes_welcome_chat_path), handover)
        return FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.KEPT, chat_id=None)


def open_welcome_chat_owed_from_first_boot(
    agent_manager: AgentManager,
    owes_welcome_chat_path: Path,
    # Set when the app is shutting down, so the wait for the agent list ends with it.
    is_stopping: threading.Event,
) -> None:
    """Open the first-run chat a first boot left owed, once the agent list is known, and settle the debt.

    The chat is opened on the handover kept for it, when there is one. The debt stays, and the handover with it,
    when the chat could not be opened, so the next start of this app tries again.
    """
    if not owes_welcome_chat_path.exists():
        return
    while not agent_manager.is_agent_list_known():
        if is_stopping.wait(_AGENT_LIST_WAIT_SECONDS):
            return
    held_path = held_handover_path(owes_welcome_chat_path)
    with _FIRST_CHAT_LOCK:
        held = _read_held_handover(held_path)
        held_turn = held.turn_text.strip() if held is not None else ""
        turns = (
            (*FIRST_RUN_WELCOME, SeedTurn(role=SeedRole.ASSISTANT, text=held_turn)) if held_turn else FIRST_RUN_WELCOME
        )
        try:
            created = agent_manager.seed_chat(
                MAIN_CHAT_NAME,
                turns,
                first_message=held.first_message if held is not None else "",
                first_run_context="",
                is_first_run=True,
            )
        except AgentNameConflictError:
            logger.info("The welcome chat is already open")
            if held is not None:
                taken_by = agent_manager.hand_over_to_first_run_chat(held.turn_text, held.first_message)
                if taken_by is None:
                    logger.warning(
                        "Dropped the handover kept for the welcome chat: the chat open is not one to take it"
                    )
        except (AgentCreationError, OSError) as e:
            logger.warning("Could not open the welcome chat a first boot owes: {}", e)
            return
        else:
            logger.info("Opened the welcome chat {} for a workspace booting for the first time", created.chat_id)
        held_path.unlink(missing_ok=True)
        owes_welcome_chat_path.unlink(missing_ok=True)


def start_opening_welcome_chat_owed_from_first_boot(
    agent_manager: AgentManager, workspace_root: Path, is_stopping: threading.Event
) -> None:
    """Open the owed welcome chat on a thread of its own, since the agent list is read after the app starts."""
    threading.Thread(
        target=open_welcome_chat_owed_from_first_boot,
        args=(agent_manager, workspace_root / OWES_WELCOME_CHAT_RELATIVE_PATH, is_stopping),
        name="first-boot-welcome-chat",
        daemon=True,
    ).start()
