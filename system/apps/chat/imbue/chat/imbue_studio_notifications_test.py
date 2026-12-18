"""What the chat app tells the Imbue Studio app and the workspace's inbox app: chat reads, mentions, sign-in notices;
their shape and headers, and that every failure is dropped and logged at the
level it calls for."""

import re
from collections.abc import Generator
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone

from latchkey_access.gateway import GatewayAccess
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxRoute
from notification_sender.testing import RecordedDelivery
from notification_sender.testing import RecordingOutboxClient
from pydantic import SecretStr

from imbue.chat.imbue_studio_notifications import ImbueStudioNotificationsClient
from imbue.chat.primitives import ChatId
from imbue.chat.testing import RecordingGateway
from imbue.chat.testing import serve_app
from imbue.system_interface.testing import find_free_port

_FUTURE_TIMEOUT_SECONDS = 15.0
_LOOKED_AT = datetime(2026, 12, 16, 13, 5, 30, tzinfo=timezone.utc)
_MESSAGE_ID_PATTERN = re.compile(r"msg-[0-9a-f]{32}")


def _client(
    base_url: str | None,
    override: str | None,
    agent_by_chat: Mapping[str, str],
    outbox: RecordingOutboxClient,
) -> ImbueStudioNotificationsClient:
    return ImbueStudioNotificationsClient(
        gateway=None
        if base_url is None
        else GatewayAccess(
            base_url=base_url,
            password=SecretStr("gateway-password-7731"),
            permissions_override=SecretStr(override) if override is not None else None,
        ),
        resolve_agent_id=lambda chat_id: agent_by_chat.get(str(chat_id)),
        outbox=outbox,
    )


@contextmanager
def _served_client(
    status: int,
    agent_by_chat: Mapping[str, str],
    override: str | None = None,
    base_url_suffix: str = "",
) -> Generator[tuple[RecordingGateway, RecordingOutboxClient, ImbueStudioNotificationsClient], None, None]:
    """A client pointed at a served ``RecordingGateway`` answering ``status`` and a recording outbox; shut down on
    exit."""
    gateway = RecordingGateway(status=status)
    outbox = RecordingOutboxClient()
    with serve_app(gateway.application) as served:
        client = _client(served.http_url + base_url_suffix, override, agent_by_chat, outbox)
        try:
            yield gateway, outbox, client
        finally:
            client.shutdown()


def _without_sent_at(delivery: RecordedDelivery) -> dict[str, object]:
    """An inbox add's body without its send time, which is the clock's; that time must carry its timezone."""
    body = dict(delivery.body)
    sent_at = body.pop("sent_at")
    assert isinstance(sent_at, str)
    assert datetime.fromisoformat(sent_at).utcoffset() is not None
    return body


def test_mark_chat_read_posts_an_empty_body_as_the_chats_current_agent_with_the_gateway_headers() -> None:
    with _served_client(
        200, {"agent-chat1": "agent-successor2"}, override="override-jwt-4410", base_url_suffix="/"
    ) as (gateway, _outbox, client):
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)

    (received,) = gateway.received
    assert received.path == "/minds-api-proxy/api/v1/agents/agent-successor2/notifications/read"
    assert received.body == {}
    assert received.headers["X-Latchkey-Gateway-Password"] == "gateway-password-7731"
    assert received.headers["X-Latchkey-Gateway-Permissions-Override"] == "override-jwt-4410"


def test_mark_chat_read_tells_the_inbox_the_chat_and_when_it_was_looked_at() -> None:
    with _served_client(200, {"agent-chat1": "agent-successor2"}) as (_gateway, outbox, client):
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)

    # The chat's own id, not the agent it runs on now; the look's time in RFC 3339 UTC.
    assert outbox.deliveries == (
        RecordedDelivery(
            route=OutboxRoute.CHAT_READS,
            body={"chat_id": "agent-chat1", "looked_at": "2026-12-16T13:05:30+00:00"},
        ),
    )


def test_a_chat_read_both_sides_took_is_logged_at_debug_as_marked_and_reported(loguru_records: list[str]) -> None:
    # Breaks: every look at a chat warns that the app "answered 200", flooding the chat app's log.
    with _served_client(200, {"agent-chat1": "agent-chat1"}) as (_gateway, _outbox, client):
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)

    assert [record for record in loguru_records if record.startswith("WARNING")] == []
    assert "DEBUG Marked chat agent-chat1 read in the Imbue Studio app" in loguru_records
    assert "DEBUG Reported chat agent-chat1 read to the inbox (accepted)" in loguru_records


def test_a_chat_read_the_inbox_was_not_sent_is_never_logged_as_reported(loguru_records: list[str]) -> None:
    # Breaks: the log claims the inbox was told of a read it never got.
    with _served_client(200, {"agent-chat1": "agent-chat1"}) as (_gateway, outbox, client):
        outbox.outcome = InboxOutcome.NOT_SENT
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)

    assert not any("Reported chat agent-chat1 read" in record for record in loguru_records)
    assert "DEBUG Chat agent-chat1's read was not reported to the inbox" in loguru_records


def test_mark_chat_read_sends_no_override_header_to_a_vps_gateway() -> None:
    with _served_client(200, {"agent-chat1": "agent-chat1"}) as (gateway, _outbox, client):
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)

    (received,) = gateway.received
    assert "X-Latchkey-Gateway-Permissions-Override" not in received.headers


def test_an_app_without_the_read_route_is_ignored_at_debug(loguru_records: list[str]) -> None:
    # Breaks: every chat read on an older desktop raises a warning, or claims the chat was marked read.
    with _served_client(404, {"agent-chat1": "agent-chat1"}) as (gateway, _outbox, client):
        assert client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS) is None
    assert len(gateway.received) == 1
    assert [record for record in loguru_records if record.startswith("WARNING")] == []
    assert any(record.startswith("DEBUG") and "no read route" in record for record in loguru_records)
    assert not any("Marked chat agent-chat1 read" in record for record in loguru_records)


def test_an_app_refusing_a_chat_read_is_a_warning_naming_its_answer(loguru_records: list[str]) -> None:
    # Breaks: a desktop refusing reads leaves the chat's notifications unread with no trace.
    with _served_client(500, {"agent-chat1": "agent-chat1"}) as (_gateway, _outbox, client):
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)
    # RecordingGateway answers every request with {"ok": true}.
    assert [record for record in loguru_records if record.startswith("WARNING")] == [
        'WARNING The Imbue Studio app answered 500 to marking chat agent-chat1 read: {"ok": true}'
    ]
    assert not any("Marked chat agent-chat1 read" in record for record in loguru_records)


def test_an_unreachable_gateway_is_ignored_at_debug_and_the_inbox_is_still_told(loguru_records: list[str]) -> None:
    outbox = RecordingOutboxClient()
    client = _client(f"http://127.0.0.1:{find_free_port()}", None, {"agent-chat1": "agent-chat1"}, outbox)
    try:
        assert client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS) is None
        client.notify_mention(ChatId("agent-chat1"), "title", "message").result(timeout=_FUTURE_TIMEOUT_SECONDS)
    finally:
        client.shutdown()
    assert [delivery.route for delivery in outbox.deliveries] == [OutboxRoute.CHAT_READS, OutboxRoute.NOTIFICATIONS]
    # Not a warning: a desktop that is away is no fault.
    assert [record for record in loguru_records if record.startswith("WARNING")] == []
    unreachable = [
        record for record in loguru_records if record.startswith("DEBUG Could not reach the Imbue Studio app")
    ]
    assert len(unreachable) == 2


def test_notify_mention_posts_the_title_the_message_a_focus_destination_and_an_id_as_the_chats_own_agent() -> None:
    with _served_client(200, {"agent-lounge": "agent-lounge"}) as (gateway, _outbox, client):
        client.notify_mention(ChatId("agent-lounge"), "Bob mentioned you in Lounge", "@Josh look").result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )

    (received,) = gateway.received
    assert received.path == "/minds-api-proxy/api/v1/agents/agent-lounge/notifications"
    assert isinstance(received.body, dict)
    body = dict(received.body)
    assert _MESSAGE_ID_PATTERN.fullmatch(body.pop("notification_id"))
    assert body == {
        "title": "Bob mentioned you in Lounge",
        "message": "@Josh look",
        "destination": {"type": "minds:focus-chat", "chatId": "agent-lounge"},
    }
    assert received.headers["X-Latchkey-Gateway-Password"] == "gateway-password-7731"


def test_an_app_refusing_a_mention_is_a_warning_naming_its_answer_though_the_inbox_took_it(
    loguru_records: list[str],
) -> None:
    # Breaks: a desktop refusing every notification goes unlogged while the inbox takes the copies.
    with _served_client(403, {"agent-lounge": "agent-lounge"}) as (_gateway, outbox, client):
        client.notify_mention(ChatId("agent-lounge"), "Bob mentioned you in Lounge", "@Josh look").result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )
    assert outbox.outcome is InboxOutcome.ACCEPTED
    assert [record for record in loguru_records if record.startswith("WARNING")] == [
        'WARNING The Imbue Studio app answered 403 when notifying the owner of a mention in agent-lounge: {"ok": true}'
    ]


def test_a_mention_with_nothing_to_say_sends_nothing_and_is_a_warning(loguru_records: list[str]) -> None:
    # Breaks: the refusal is raised on the worker, into a future nobody reads, and the mention vanishes unlogged.
    with _served_client(200, {"agent-lounge": "agent-lounge"}) as (gateway, outbox, client):
        client.notify_mention(ChatId("agent-lounge"), "Bob mentioned you in Lounge", "  ").result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )
    assert gateway.received == []
    assert outbox.deliveries == ()
    assert [record for record in loguru_records if record.startswith("WARNING")] == [
        "WARNING Not notifying the owner of a mention in agent-lounge: the message is empty"
    ]


def test_notify_mention_adds_an_unwatched_agent_message_to_the_inbox_under_the_desktops_id() -> None:
    with _served_client(200, {"agent-lounge": "agent-lounge"}) as (gateway, outbox, client):
        client.notify_mention(ChatId("agent-lounge"), "Bob mentioned you in Lounge", "@Josh look").result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )

    (received,) = gateway.received
    assert isinstance(received.body, dict)
    (delivery,) = outbox.deliveries
    assert delivery.route is OutboxRoute.NOTIFICATIONS
    assert _without_sent_at(delivery) == {
        "notification_id": received.body["notification_id"],
        "chat_id": "agent-lounge",
        "title": "Bob mentioned you in Lounge",
        "message": "@Josh look",
        "destination": {"type": "minds:focus-chat", "chatId": "agent-lounge"},
        "is_watched": False,
    }


def test_a_sign_in_notice_for_a_watched_chat_is_watched_in_the_inbox_and_names_its_watchers_to_the_app() -> None:
    with _served_client(200, {"agent-trip": "agent-trip"}) as (gateway, outbox, client):
        client.notify_sign_in_needed(ChatId("agent-trip"), "Sign in needed", "Sign in to reply", ("p1",)).result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )

    (received,) = gateway.received
    assert isinstance(received.body, dict)
    assert received.body["watched_by"] == ["p1"]
    (delivery,) = outbox.deliveries
    assert delivery.body["is_watched"] is True
    assert delivery.body["chat_id"] == "agent-trip"


def test_a_chat_with_no_agent_posts_nothing_to_the_app_but_still_tells_the_inbox() -> None:
    with _served_client(200, {}) as (gateway, outbox, client):
        client.notify_mention(ChatId("agent-gone"), "title", "message").result(timeout=_FUTURE_TIMEOUT_SECONDS)
        client.mark_chat_read(ChatId("agent-provisional"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)
    assert gateway.received == []
    assert [(delivery.route, delivery.body["chat_id"]) for delivery in outbox.deliveries] == [
        (OutboxRoute.NOTIFICATIONS, "agent-gone"),
        (OutboxRoute.CHAT_READS, "agent-provisional"),
    ]


def test_without_a_gateway_nothing_is_sent_anywhere() -> None:
    outbox = RecordingOutboxClient()
    client = _client(None, None, {"agent-chat1": "agent-chat1"}, outbox)
    try:
        client.mark_chat_read(ChatId("agent-chat1"), _LOOKED_AT).result(timeout=_FUTURE_TIMEOUT_SECONDS)
        client.notify_mention(ChatId("agent-chat1"), "title", "message").result(timeout=_FUTURE_TIMEOUT_SECONDS)
        client.notify_sign_in_needed(ChatId("agent-chat1"), "title", "message", ("p1",)).result(
            timeout=_FUTURE_TIMEOUT_SECONDS
        )
    finally:
        client.shutdown()
    assert outbox.deliveries == ()
