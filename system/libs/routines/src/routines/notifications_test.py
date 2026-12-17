from collections.abc import Generator
from contextlib import contextmanager

from loguru import logger
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxRoute
from notification_sender.testing import RecordingOutboxClient

from routines.mock_http_server_test import FakeHttpServer
from routines.notifications import GatewayNotifier
from routines.primitives import RoutineId

DIGEST = RoutineId("digest")
_PATH = "/minds-api-proxy/api/v1/agents/agent-services/notifications"
_DESTINATION = {"type": "minds:show-routine", "routine_id": "digest"}


def _environ(http_server: FakeHttpServer) -> dict[str, str]:
    return {
        "LATCHKEY_GATEWAY": http_server.url + "/",
        "LATCHKEY_GATEWAY_PASSWORD": "secret",
        "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE": "jwt",
        "MNGR_AGENT_ID": "agent-services",
    }


def test_a_notification_is_posted_as_the_services_agent_with_its_title_and_the_routines_page(
    http_server: FakeHttpServer,
) -> None:
    http_server.answer("POST", _PATH, (200, {}))
    outbox = RecordingOutboxClient()

    is_taken = GatewayNotifier(environ=_environ(http_server), outbox=outbox).notify(
        DIGEST, "Morning digest", "Morning digest needs you."
    )

    assert is_taken
    request = http_server.requests[0]
    assert request.path == _PATH
    assert request.headers["x-latchkey-gateway-password"] == "secret"
    assert request.headers["x-latchkey-gateway-permissions-override"] == "jwt"
    assert request.body is not None
    notification_id = request.body["notification_id"]
    assert request.body == {
        "title": "Morning digest",
        "message": "Morning digest needs you.",
        "destination": _DESTINATION,
        "notification_id": notification_id,
    }


def test_the_inbox_gets_the_same_notification_as_an_agent_message_with_no_chat(http_server: FakeHttpServer) -> None:
    http_server.answer("POST", _PATH, (200, {}))
    outbox = RecordingOutboxClient()

    GatewayNotifier(environ=_environ(http_server), outbox=outbox).notify(DIGEST, "Morning digest", "Needs you.")

    (delivery,) = outbox.deliveries
    assert delivery.route == OutboxRoute.NOTIFICATIONS
    assert http_server.requests[0].body is not None
    assert delivery.body["notification_id"] == http_server.requests[0].body["notification_id"]
    assert delivery.body["kind"] == "agent_message"
    assert delivery.body["chat_id"] == ""
    assert delivery.body["title"] == "Morning digest"
    assert delivery.body["message"] == "Needs you."
    assert delivery.body["destination"] == _DESTINATION
    assert delivery.body["is_watched"] is False


@contextmanager
def _captured_warnings() -> Generator[list[str], None, None]:
    """The messages of the warnings loguru logs in the block."""
    messages: list[str] = []
    handler_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        yield messages
    finally:
        logger.remove(handler_id)


def test_an_unreachable_or_refusing_app_still_counts_as_sent_when_the_inbox_took_it_with_a_warning_naming_why(
    http_server: FakeHttpServer,
) -> None:
    # Breaks: a desktop refusing every notification goes unlogged while the inbox takes them.
    http_server.answer("POST", _PATH, (403, {}))
    outbox = RecordingOutboxClient(InboxOutcome.ACCEPTED)
    with _captured_warnings() as refused_warnings:
        assert GatewayNotifier(environ=_environ(http_server), outbox=outbox).notify(DIGEST, "Digest", "x")
    assert refused_warnings == ["The Imbue Studio app answered 403 to a notification; the inbox took it"]
    unreachable = {**_environ(http_server), "LATCHKEY_GATEWAY": "http://127.0.0.1:9"}
    with _captured_warnings() as unreachable_warnings:
        assert GatewayNotifier(environ=unreachable, outbox=outbox).notify(DIGEST, "Digest", "x")
    (warning,) = unreachable_warnings
    assert warning.startswith("The Imbue Studio app could not be reached for a notification (")
    assert warning.endswith("); the inbox took it")


def test_a_notification_neither_the_app_nor_the_inbox_took_is_not_sent(http_server: FakeHttpServer) -> None:
    http_server.answer("POST", _PATH, (403, {}))
    for outcome in (InboxOutcome.QUEUED, InboxOutcome.NOT_SENT):
        outbox = RecordingOutboxClient(outcome)
        with _captured_warnings() as warnings:
            assert not GatewayNotifier(environ=_environ(http_server), outbox=outbox).notify(DIGEST, "Digest", "x")
        assert warnings == [
            f"The Imbue Studio app answered 403 to a notification; it was skipped (inbox: {outcome.value})"
        ]
        unreachable = {**_environ(http_server), "LATCHKEY_GATEWAY": "http://127.0.0.1:9"}
        assert not GatewayNotifier(environ=unreachable, outbox=outbox).notify(DIGEST, "Digest", "x")


def test_without_the_gateway_environment_only_the_inbox_is_told(http_server: FakeHttpServer) -> None:
    outbox = RecordingOutboxClient(InboxOutcome.ACCEPTED)
    assert GatewayNotifier(environ={}, outbox=outbox).notify(DIGEST, "Digest", "x")
    assert http_server.requests == []
    assert len(outbox.deliveries) == 1
    assert not GatewayNotifier(environ={}, outbox=RecordingOutboxClient(InboxOutcome.NOT_SENT)).notify(
        DIGEST, "Digest", "x"
    )
