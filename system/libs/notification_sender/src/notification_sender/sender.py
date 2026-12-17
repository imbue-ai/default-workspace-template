"""The one sender of the workspace's notifications.

A notification gets an id when it is made. Sending it posts it to the desktop through the latchkey gateway's
``minds-api-proxy``, as each sender did before, and at the same time hands its inbox copy to the notification outbox
service, which delivers it to the connector's inbox and retries. It counts as sent when either took it.

Stdlib-only: the notify skill imports it under a bare ``python3`` with no venv.
"""

import http.client
import json
import logging
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, NamedTuple

from notification_sender.limits import (
    MAX_MESSAGE_LENGTH,
    MAX_TITLE_LENGTH,
    destination_for_inbox,
    is_valid_id,
    trim_text,
)
from notification_sender.outbox_client import (
    InboxOutcome,
    OutboxClientInterface,
    OutboxRoute,
)

# The latchkey gateway's contract, as latchkey_access spells it; that package needs pydantic, so it is spelled
# again here.
ENV_GATEWAY: Final = "LATCHKEY_GATEWAY"
ENV_GATEWAY_PASSWORD: Final = "LATCHKEY_GATEWAY_PASSWORD"
ENV_GATEWAY_PERMISSIONS_OVERRIDE: Final = "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"
_PASSWORD_HEADER: Final = "X-Latchkey-Gateway-Password"
_PERMISSIONS_OVERRIDE_HEADER: Final = "X-Latchkey-Gateway-Permissions-Override"

# One round trip to the desktop app; a wedged app must not stall the sender.
_DESKTOP_TIMEOUT_SECONDS: Final = 10.0
# How much of the desktop's answer a caller's log line carries.
_DESKTOP_DETAIL_LENGTH: Final = 200
# Why a request that never left was not sent, in words that name none of its values.
_UNSENDABLE_REQUEST_REASON: Final = (
    "the request could not be sent (a header or the URL is malformed)"
)

# With no handler configured (the notify skill's bare python3), a warning goes to stderr.
_logger = logging.getLogger(__name__)


class HttpClient:
    """Indirection over the outbound HTTP so tests can intercept it."""

    def post_json(
        self, url: str, payload: dict, headers: dict, timeout: float
    ) -> tuple[int | None, str]:
        """POST a JSON body; return ``(status, response text)``, status ``None`` if unreachable, too slow, or
        garbled, or if the request could not be sent at all, with a reason that never names a header's value."""
        body = json.dumps(payload).encode("utf-8")
        try:
            request = urllib.request.Request(
                url, data=body, headers=headers, method="POST"
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return int(response.status), response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read().decode("utf-8", "replace")
        except ValueError:
            # http.client's text quotes the offending header value, which may be the gateway's password.
            return None, _UNSENDABLE_REQUEST_REASON
        except (
            urllib.error.URLError,
            OSError,
            http.client.HTTPException,
        ) as exc:
            return None, str(exc)

    def get(self, url: str, timeout: float) -> tuple[int | None, str]:
        """GET a URL; return ``(status, response text)``, status ``None`` if unreachable, too slow, or garbled."""
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return int(response.status), response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read().decode("utf-8", "replace")
        except (
            urllib.error.URLError,
            OSError,
            http.client.HTTPException,
            ValueError,
        ) as exc:
            return None, str(exc)


class NotificationKind(StrEnum):
    """The inbox's two kinds: everything a sender sends is an agent message, except the chat app's filed permission
    requests."""

    AGENT_MESSAGE = "agent_message"
    PERMISSION_REQUEST = "permission_request"


class InvalidNotificationError(ValueError):
    """A notification that must not be sent: an empty message, an id the connector would refuse, or the wrong kind
    for the call."""


class NaiveTimeError(ValueError):
    """A time without a timezone, which the connector refuses and which could only be guessed at here."""


def _utc_rfc3339(moment: datetime) -> str:
    if moment.utcoffset() is None:
        raise NaiveTimeError("a notification time must carry its timezone")
    return moment.astimezone(UTC).isoformat()


class Notification(NamedTuple):
    """One notification, as made by its sender. ``watched_by`` names the pages watching its chat when it was sent."""

    notification_id: str
    kind: NotificationKind
    chat_id: str
    title: str
    message: str
    destination: Mapping[str, str] | None
    sent_at: datetime
    watched_by: tuple[str, ...]

    def inbox_body(self) -> dict[str, object]:
        """The body the connector's ``POST /workspace-notifications`` takes, fitted to its limits."""
        return {
            "notification_id": self.notification_id,
            "kind": self.kind.value,
            "chat_id": self.chat_id if is_valid_id(self.chat_id) else "",
            "title": trim_text(self.title, MAX_TITLE_LENGTH),
            "message": trim_text(self.message, MAX_MESSAGE_LENGTH),
            "destination": destination_for_inbox(self.destination),
            "sent_at": _utc_rfc3339(self.sent_at),
            "is_watched": bool(self.watched_by),
        }

    def desktop_body(self) -> dict[str, object]:
        """The body the desktop's per-agent notifications route takes; an older desktop ignores the id."""
        body: dict[str, object] = {"message": self.message}
        if self.title:
            body["title"] = self.title
        if self.destination is not None:
            body["destination"] = dict(self.destination)
        if self.watched_by:
            body["watched_by"] = list(self.watched_by)
        body["notification_id"] = self.notification_id
        return body


class DesktopRoute(NamedTuple):
    """How a sender reaches the desktop: the latchkey gateway and its credentials, and the runtime agent the desktop
    authorizes the call as."""

    gateway_url: str
    password: str
    permissions_override: str | None
    agent_id: str

    def __repr__(self) -> str:
        # The password and the override are secrets, so a logged route never shows them.
        return f"DesktopRoute(gateway_url={self.gateway_url!r}, agent_id={self.agent_id!r})"

    @classmethod
    def from_environ(
        cls, environ: Mapping[str, str], agent_id: str
    ) -> "DesktopRoute | None":
        """The route the environment mngr injects gives, or None without the gateway's address, its password or an
        agent to send as."""
        gateway_url = environ.get(ENV_GATEWAY, "")
        password = environ.get(ENV_GATEWAY_PASSWORD, "")
        if not gateway_url or not password or not agent_id:
            return None
        return cls(
            gateway_url=gateway_url,
            password=password,
            permissions_override=environ.get(ENV_GATEWAY_PERMISSIONS_OVERRIDE) or None,
            agent_id=agent_id,
        )

    def agent_url(self, path: str) -> str:
        """The URL of the desktop's ``/api/v1/agents/<agent id><path>`` route through the gateway."""
        return f"{self.gateway_url.rstrip('/')}/minds-api-proxy/api/v1/agents/{self.agent_id}{path}"

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", _PASSWORD_HEADER: self.password}
        # A desktop-hosted gateway needs the override as the per-agent authorization JWT; a VPS-hosted one never
        # injects it.
        if self.permissions_override:
            headers[_PERMISSIONS_OVERRIDE_HEADER] = self.permissions_override
        return headers


class DesktopAnswer(NamedTuple):
    """What the desktop answered a post: its HTTP status, or None when it could not be reached, and its answer's
    text or the reason it could not be reached, cut to fit a log line. A post that could not be sent at all gets a
    fixed reason, so it never holds the post's headers: never the gateway's password or the permissions override.
    ``detail`` may echo what the desktop returned, which for a body it refused can include part of that body."""

    status: int | None
    detail: str

    @property
    def is_accepted(self) -> bool:
        return self.status == 200


class SendResult(NamedTuple):
    """What became of a send on each side: the desktop's answer (None when there was no route to it) and the inbox
    copy's outcome. The callers log a desktop that refused or could not be reached; this library does not."""

    desktop: DesktopAnswer | None
    inbox: InboxOutcome

    @property
    def is_desktop_accepted(self) -> bool:
        return self.desktop is not None and self.desktop.is_accepted

    @property
    def is_sent(self) -> bool:
        """Whether the desktop or the inbox took the notification; an inbox copy only queued does not count."""
        return self.is_desktop_accepted or self.inbox is InboxOutcome.ACCEPTED


def new_message_id() -> str:
    """A fresh agent message id, in the format the desktop mints its own in."""
    return f"msg-{uuid.uuid4().hex}"


def new_agent_message(
    *,
    chat_id: str,
    title: str | None,
    message: str,
    destination: Mapping[str, str] | None,
    watched_by: Sequence[str] = (),
    notification_id: str | None = None,
) -> Notification:
    """An agent message sent now, under a fresh id unless the sender gives the one it sent it under before; raises
    InvalidNotificationError for an empty message or an id the connector would refuse."""
    if not message.strip():
        raise InvalidNotificationError("the message is empty")
    if notification_id is None:
        notification_id = new_message_id()
    elif not is_valid_id(notification_id):
        raise InvalidNotificationError(
            "the notification id breaks the connector's id rule"
        )
    return Notification(
        notification_id=notification_id,
        kind=NotificationKind.AGENT_MESSAGE,
        chat_id=chat_id,
        title=(title or "").strip(),
        message=message.strip(),
        destination=destination,
        sent_at=datetime.now(UTC),
        watched_by=tuple(watched_by),
    )


def _post_to_desktop(
    http: HttpClient, desktop: DesktopRoute, path: str, payload: dict[str, object]
) -> DesktopAnswer:
    status, text = http.post_json(
        desktop.agent_url(path),
        payload,
        desktop.headers(),
        timeout=_DESKTOP_TIMEOUT_SECONDS,
    )
    return DesktopAnswer(status=status, detail=text.strip()[:_DESKTOP_DETAIL_LENGTH])


def _deliver_beside_desktop_post(
    outbox: OutboxClientInterface,
    route: OutboxRoute,
    body: Mapping[str, object],
    *,
    http: HttpClient,
    desktop: DesktopRoute | None,
    desktop_path: str,
    desktop_payload: dict[str, object],
) -> SendResult:
    """Hand ``body`` to the outbox on a second thread while posting to the desktop on this one, so the wait is the
    longer of the two rather than their sum."""
    with ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="notification-outbox"
    ) as executor:
        inbox_future = executor.submit(outbox.deliver, route, body)
        desktop_answer = (
            None
            if desktop is None
            else _post_to_desktop(http, desktop, desktop_path, desktop_payload)
        )
        return SendResult(desktop=desktop_answer, inbox=inbox_future.result())


def send_notification(
    notification: Notification,
    *,
    desktop: DesktopRoute | None,
    outbox: OutboxClientInterface,
    http: HttpClient,
) -> SendResult:
    """Post an agent message to the desktop (when there is a route to it) and hand it to the inbox, at once."""
    if notification.kind is not NotificationKind.AGENT_MESSAGE:
        raise InvalidNotificationError("only an agent message is sent to the desktop")
    return _deliver_beside_desktop_post(
        outbox,
        OutboxRoute.NOTIFICATIONS,
        notification.inbox_body(),
        http=http,
        desktop=desktop,
        desktop_path="/notifications",
        desktop_payload=notification.desktop_body(),
    )


def file_permission_request(
    notification: Notification, *, outbox: OutboxClientInterface
) -> InboxOutcome:
    """Hand a filed permission request to the inbox; the desktop has it from the gateway already. A request id that
    breaks the connector's id rule gets no inbox entry, with a warning."""
    if notification.kind is not NotificationKind.PERMISSION_REQUEST:
        raise InvalidNotificationError("only a permission request is filed")
    if not is_valid_id(notification.notification_id):
        _logger.warning(
            "A permission request's id breaks the connector's id rule, so it gets no inbox entry"
        )
        return InboxOutcome.NOT_SENT
    return outbox.deliver(OutboxRoute.NOTIFICATIONS, notification.inbox_body())


def report_chat_read(
    chat_id: str,
    looked_at: datetime,
    *,
    desktop: DesktopRoute | None,
    outbox: OutboxClientInterface,
    http: HttpClient,
) -> SendResult:
    """Tell the desktop (when there is a route to it) and the inbox that somebody looked at a chat at ``looked_at``,
    which views what it was sent before then; answer what became of the report on each side."""
    return _deliver_beside_desktop_post(
        outbox,
        OutboxRoute.CHAT_READS,
        {"chat_id": chat_id, "looked_at": _utc_rfc3339(looked_at)},
        http=http,
        desktop=desktop,
        desktop_path="/notifications/read",
        desktop_payload={},
    )


def report_permission_requests_settled(
    notification_ids: Sequence[str], *, outbox: OutboxClientInterface
) -> InboxOutcome | None:
    """Tell the inbox that these permission requests were settled, as of now, and answer what became of the report;
    nothing, and None, for no requests. An id that breaks the connector's id rule is dropped with a warning, since
    the service would refuse the whole batch for it."""
    valid_ids: list[str] = []
    for notification_id in notification_ids:
        if is_valid_id(notification_id):
            valid_ids.append(notification_id)
        else:
            _logger.warning(
                "A settled permission request's id breaks the connector's id rule, so it is not reported"
            )
    if not valid_ids:
        return None
    return outbox.deliver(
        OutboxRoute.SETTLED,
        {
            "notification_ids": valid_ids,
            "reported_at": _utc_rfc3339(datetime.now(UTC)),
        },
    )
