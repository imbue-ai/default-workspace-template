"""The routines' and Caretaker's notifications, sent through the shared notification sender: to the Imbue Studio
feed through the latchkey gateway, and to the workspace's inbox app."""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from loguru import logger
from notification_sender.outbox_client import DEFAULT_SOCKET_PATH
from notification_sender.outbox_client import OutboxClientInterface
from notification_sender.outbox_client import SocketOutboxClient
from notification_sender.sender import DesktopRoute
from notification_sender.sender import HttpClient
from notification_sender.sender import InvalidNotificationError
from notification_sender.sender import new_agent_message
from notification_sender.sender import send_notification
from pydantic import Field

from routines.interfaces import NotifierInterface
from routines.primitives import RoutineId

AGENT_ID_ENV: Final[str] = "MNGR_AGENT_ID"
# The workspace message the desktop delivers when the entry is opened; the Routines app's manifest handles it.
SHOW_ROUTINE_MESSAGE_TYPE: Final[str] = "minds:show-routine"


def post_agent_notification(
    environ: Mapping[str, str],
    agent_id: str,
    chat_id: str,
    title: str | None,
    message: str,
    destination: Mapping[str, str] | None,
    outbox: OutboxClientInterface | None = None,
) -> bool:
    """Send one notification as ``agent_id``, which may be any agent on this host, to the Imbue Studio feed and the
    workspace's inbox app. A chat agent's entry is filed under its chat (``chat_id``, empty when the sender is not a
    chat), and with no destination opening it shows that chat. Answers whether the desktop or the inbox took it; every
    failure is logged and swallowed, since a notification is never worth failing a run over."""
    try:
        notification = new_agent_message(chat_id=chat_id, title=title, message=message, destination=destination)
    except InvalidNotificationError as e:
        logger.warning("Skipped a notification: {}", e)
        return False
    desktop = DesktopRoute.from_environ(environ, agent_id)
    if desktop is None:
        logger.warning("Skipped the desktop copy of a notification: the gateway or the agent is not named")
    result = send_notification(
        notification,
        desktop=desktop,
        outbox=outbox if outbox is not None else SocketOutboxClient(DEFAULT_SOCKET_PATH, Path.cwd()),
        http=HttpClient(),
    )
    answer = result.desktop
    if answer is None or answer.is_accepted:
        if not result.is_sent:
            logger.warning(
                "Skipped a notification: neither the Imbue Studio app nor the inbox took it (inbox: {})", result.inbox
            )
    else:
        what_the_app_did = (
            f"could not be reached for a notification ({answer.detail})"
            if answer.status is None
            else f"answered {answer.status} to a notification"
        )
        what_became_of_it = "the inbox took it" if result.is_sent else f"it was skipped (inbox: {result.inbox})"
        logger.warning("The Imbue Studio app {}; {}", what_the_app_did, what_became_of_it)
    return result.is_sent


class GatewayNotifier(NotifierInterface):
    """Posts to the app's per-agent notifications route as the services agent, and hands the inbox copy to the
    notification outbox."""

    model_config = {"arbitrary_types_allowed": True}

    environ: dict[str, str] = Field(frozen=True, description="The process environment the gateway is named in")
    outbox: OutboxClientInterface | None = Field(
        default=None, frozen=True, description="Where the inbox copy goes; None for the workspace's outbox service"
    )

    def notify(self, routine_id: RoutineId, title: str, message: str) -> bool:
        return post_agent_notification(
            self.environ,
            self.environ.get(AGENT_ID_ENV, ""),
            "",
            title,
            message,
            {"type": SHOW_ROUTINE_MESSAGE_TYPE, "routine_id": str(routine_id)},
            self.outbox,
        )
