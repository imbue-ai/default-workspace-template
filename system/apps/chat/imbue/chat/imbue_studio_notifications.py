"""What the chat app tells the Imbue Studio app's notification feed and the workspace's inbox app: that the user has
just read a chat, that they were mentioned in one, and that a chat could not reply because its AI account is signed
out.

Everything goes through ``notification_sender``, the workspace's one sender: it posts to the desktop through the
latchkey gateway's ``minds-api-proxy`` as the chat's current agent (the app files a chat's notifications by the
agent's ``chat_id`` label, so any agent of the chat names it) and hands the inbox copy to the notification outbox
service. A chat that runs on no agent posts nothing to the desktop, but its inbox copy is still sent, since the inbox
needs only the chat's id.

When a chat goes from unwatched to watched (``presence.py``), the user is reading it now, so the app's unread
notifications from it are read too, and the inbox views what it was sent before the look. Permission requests are
not the inbox's: they stay the doorway's pending requests, so nothing here files or settles one.

Best-effort and off the request thread: the calls run one at a time on a single worker, so a presence report never
waits on the gateway or the outbox. A chat app without a gateway (a secondary chat, a test) sends nothing anywhere.
"""

from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from latchkey_access.gateway import GatewayAccess
from loguru import logger
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxClientInterface
from notification_sender.sender import DesktopRoute
from notification_sender.sender import HttpClient
from notification_sender.sender import InvalidNotificationError
from notification_sender.sender import new_agent_message
from notification_sender.sender import report_chat_read
from notification_sender.sender import send_notification
from pydantic import Field
from pydantic import PrivateAttr

from imbue.chat.primitives import ChatId
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure


@pure
def _focus_chat_destination(chat_id: ChatId) -> dict[str, str]:
    """The destination that opens ``chat_id`` when the notification is clicked."""
    return {"type": "minds:focus-chat", "chatId": str(chat_id)}


class ImbueStudioNotificationsClient(MutableModel):
    """Sends the chat app's notifications and reports to the Imbue Studio app and the inbox, one at a time, off the
    caller's thread."""

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    gateway: GatewayAccess | None = Field(
        frozen=True,
        description="How to reach the app; None when the gateway env is absent (a secondary chat, a test), which "
        "drops every call, the inbox's included",
    )
    resolve_agent_id: Callable[[ChatId], str | None] = Field(
        frozen=True, description="The agent a chat runs on now; None for a chat with no agent yet"
    )
    outbox: OutboxClientInterface = Field(frozen=True, description="Where the inbox copies and chat reads are handed")

    _executor: ThreadPoolExecutor = PrivateAttr(
        default_factory=lambda: ThreadPoolExecutor(max_workers=1, thread_name_prefix="imbue-studio-notifications")
    )
    _http: HttpClient = PrivateAttr(default_factory=HttpClient)

    def mark_chat_read(self, chat_id: ChatId, looked_at: datetime) -> Future[None]:
        """Queue the read report for ``chat_id``, looked at at ``looked_at``; the future settles once it has been
        sent, or dropped."""
        return self._executor.submit(self._report_chat_read, chat_id, looked_at)

    def notify_mention(self, mentioned_in: ChatId, title: str, message: str) -> Future[None]:
        """Queue a notification that the owner was mentioned in ``mentioned_in`` (the multiplayer spec, section
        7.4), posted as that chat's own agent, so a click opens that chat."""
        return self._executor.submit(
            self._send_agent_message,
            mentioned_in,
            title,
            message,
            (),
            f"notifying the owner of a mention in {mentioned_in}",
        )

    def notify_sign_in_needed(
        self, chat_id: ChatId, title: str, message: str, watched_by: tuple[str, ...]
    ) -> Future[None]:
        """Queue a notification that ``chat_id`` could not reply for want of a signed-in AI account, posted as
        that chat's own agent so a click opens the chat, where the reply offers the sign-in. ``watched_by`` names
        the pages showing the chat to the user, for whom the app and the inbox record it already read."""
        return self._executor.submit(
            self._send_agent_message, chat_id, title, message, watched_by, f"notifying a sign-in failure in {chat_id}"
        )

    def shutdown(self) -> None:
        """Drop the calls not yet started and let the one in flight finish on its own. Idempotent."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _send_agent_message(
        self, chat_id: ChatId, title: str, message: str, watched_by: tuple[str, ...], purpose: str
    ) -> None:
        if self.gateway is None:
            logger.debug("Not {}: no latchkey gateway", purpose)
            return
        try:
            notification = new_agent_message(
                chat_id=str(chat_id),
                title=title,
                message=message,
                destination=_focus_chat_destination(chat_id),
                watched_by=watched_by,
            )
        except InvalidNotificationError as e:
            logger.warning("Not {}: {}", purpose, e)
            return
        result = send_notification(
            notification, desktop=self._desktop_route_of(chat_id, self.gateway), outbox=self.outbox, http=self._http
        )
        if result.desktop is not None and not result.desktop.is_accepted:
            if result.desktop.status is None:
                logger.debug("Could not reach the Imbue Studio app when {}: {}", purpose, result.desktop.detail)
            else:
                logger.warning(
                    "The Imbue Studio app answered {} when {}: {}",
                    result.desktop.status,
                    purpose,
                    result.desktop.detail,
                )
        if not result.is_desktop_accepted and result.inbox is InboxOutcome.NOT_SENT:
            logger.warning("Neither the Imbue Studio app nor the inbox took it when {}", purpose)
        else:
            logger.debug(
                "Sent when {} (app accepted: {}, inbox: {})", purpose, result.is_desktop_accepted, result.inbox.value
            )

    def _report_chat_read(self, chat_id: ChatId, looked_at: datetime) -> None:
        if self.gateway is None:
            logger.debug("Not marking chat {} read: no latchkey gateway", chat_id)
            return
        result = report_chat_read(
            str(chat_id),
            looked_at,
            desktop=self._desktop_route_of(chat_id, self.gateway),
            outbox=self.outbox,
            http=self._http,
        )
        if result.desktop is not None:
            match result.desktop.status:
                case 200:
                    logger.debug("Marked chat {} read in the Imbue Studio app", chat_id)
                case 404:
                    logger.debug("The Imbue Studio app has no read route; chat {} stays unread there", chat_id)
                case None:
                    logger.debug(
                        "Could not reach the Imbue Studio app to mark chat {} read: {}", chat_id, result.desktop.detail
                    )
                case status:
                    logger.warning(
                        "The Imbue Studio app answered {} to marking chat {} read: {}",
                        status,
                        chat_id,
                        result.desktop.detail,
                    )
        if result.inbox is InboxOutcome.NOT_SENT:
            logger.debug("Chat {}'s read was not reported to the inbox", chat_id)
        else:
            logger.debug("Reported chat {} read to the inbox ({})", chat_id, result.inbox.value)

    def _desktop_route_of(self, chat_id: ChatId, gateway: GatewayAccess) -> DesktopRoute | None:
        """The route to the app as the agent ``chat_id`` runs on now; None, logged at debug, for a chat with no
        agent, which then tells only the inbox."""
        agent_id = self.resolve_agent_id(chat_id)
        if agent_id is None:
            logger.debug("Chat {} runs on no agent, so only the inbox is told", chat_id)
            return None
        return DesktopRoute(
            gateway_url=gateway.base_url,
            password=gateway.password.get_secret_value(),
            permissions_override=None
            if gateway.permissions_override is None
            else gateway.permissions_override.get_secret_value(),
            agent_id=agent_id,
        )
