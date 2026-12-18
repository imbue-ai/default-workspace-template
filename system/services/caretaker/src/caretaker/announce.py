"""Putting the Caretaker's question in front of the user, which the check does once the chat's turn is over.

A night the Caretaker asks something (its introduction, or the question again) the chat window is shown and a
notification sent by the check, not by the agent: the agent's whole turn is then its one message, with no command
around it to write a line beside. Both are best-effort; a user who is away sees the notification later, and a
workspace with no screen connected has no window to show.
"""

from collections.abc import Mapping
from typing import Final

from loguru import logger

from app_manifest.primitives import AppName
from notification_sender.outbox_client import OutboxClientInterface
from routines.notifications import post_agent_notification
from workspace_layout.agent_identity import AGENT_REQUESTER_APP_NAME
from workspace_layout.client import ShellLayoutClient
from workspace_layout.errors import WorkspaceLayoutError
from workspace_layout.ops import OpRequester
from workspace_layout.ops import ShowArgs
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath
from workspace_layout.shell_url import shell_base_url

QUESTION_NOTIFICATION: Final[str] = "The Caretaker has a question for you."
_CHAT_APP: Final[AppName] = AppName("chat")
# One loopback request the shell answers without work.
_SHELL_TIMEOUT_SECONDS: Final[float] = 5.0


def show_chat(chat_id: str) -> bool:
    """Put the chat on the user's screen, as its own agent would; answers whether the shell did."""
    shell = ShellLayoutClient(
        shell_url=shell_base_url(),
        requester=OpRequester(app=AGENT_REQUESTER_APP_NAME, marker=chat_id),
        timeout_seconds=_SHELL_TIMEOUT_SECONDS,
    )
    try:
        shell.show(
            ShowArgs(
                app=_CHAT_APP,
                path=WindowPath(f"/?chat={chat_id}"),
                showing=(WindowPath(f"/{chat_id}"),),
                repoint=(WindowPage("/"),),
            )
        )
    except WorkspaceLayoutError as e:
        logger.info("Did not show the Caretaker's chat: {}", e)
        return False
    return True


def announce_question(chat_id: str, environ: Mapping[str, str], outbox: OutboxClientInterface | None = None) -> None:
    """Show the chat and notify the user, filed under the chat, that the Caretaker has a question for them.
    ``outbox`` is where the inbox copy goes; None for the workspace's outbox service."""
    show_chat(chat_id)
    post_agent_notification(environ, chat_id, chat_id, None, QUESTION_NOTIFICATION, None, outbox)
