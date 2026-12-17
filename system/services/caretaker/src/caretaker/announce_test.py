import pytest

from caretaker.announce import QUESTION_NOTIFICATION
from caretaker.announce import announce_question
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxRoute
from notification_sender.testing import RecordingOutboxClient
from routines.mock_http_server_test import FakeHttpServer
from workspace_layout.shell_url import ENV_SHELL_URL
from workspace_layout.shell_url import LAYOUT_OP_ROUTE
from workspace_layout.testing import desktop_answer
from workspace_layout.testing import fake_desktop

_CHAT_ID = "agent-0123456789abcdef0123456789abcdef"
_NOTIFICATIONS = f"/minds-api-proxy/api/v1/agents/{_CHAT_ID}/notifications"


def _environ(http_server: FakeHttpServer) -> dict[str, str]:
    """The services agent's environment, which runs the check: its own agent id is not the chat's."""
    return {
        "LATCHKEY_GATEWAY": http_server.url + "/",
        "LATCHKEY_GATEWAY_PASSWORD": "secret",
        "MNGR_AGENT_ID": "agent-services",
    }


def test_the_question_is_shown_and_notified_as_the_chats_own(
    http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_SHELL_URL, http_server.url)
    http_server.answer(
        "POST",
        LAYOUT_OP_ROUTE,
        (200, {**desktop_answer(fake_desktop("home"), "client-1", "win-0123456789abcdef"), "shown": "raised"}),
    )
    http_server.answer("POST", _NOTIFICATIONS, (200, {}))

    outbox = RecordingOutboxClient()
    announce_question(_CHAT_ID, _environ(http_server), outbox)

    show, notification = http_server.requests
    assert show.body == {
        "op": "show",
        "args": {
            "app": "chat",
            "path": f"/?chat={_CHAT_ID}",
            "showing": [f"/{_CHAT_ID}"],
            "repoint": ["/"],
        },
        "requester": {"app": "chat", "marker": _CHAT_ID},
    }
    # Filed under the chat, with no destination, so opening it shows the chat.
    assert notification.path == _NOTIFICATIONS
    assert notification.body is not None
    notification_id = notification.body["notification_id"]
    assert notification.body == {"message": QUESTION_NOTIFICATION, "notification_id": notification_id}
    # The inbox gets the same notification, filed under the same chat.
    (delivery,) = outbox.deliveries
    assert delivery.route == OutboxRoute.NOTIFICATIONS
    assert delivery.body["notification_id"] == notification_id
    assert delivery.body["chat_id"] == _CHAT_ID
    assert delivery.body["kind"] == "agent_message"
    assert delivery.body["message"] == QUESTION_NOTIFICATION


def test_a_shell_with_no_screen_still_lets_the_notification_go(
    http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_SHELL_URL, http_server.url)
    http_server.answer("POST", LAYOUT_OP_ROUTE, (409, {"detail": "no client is connected"}))
    http_server.answer("POST", _NOTIFICATIONS, (200, {}))

    announce_question(_CHAT_ID, _environ(http_server), RecordingOutboxClient(InboxOutcome.NOT_SENT))

    assert [request.path for request in http_server.requests] == [LAYOUT_OP_ROUTE, _NOTIFICATIONS]
