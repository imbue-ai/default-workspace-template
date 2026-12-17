"""Tests for the sender: the notification's two bodies, what one send posts to the desktop and hands to the outbox,
what it counts as sent, and the read and settled reports."""

import logging
import re
import threading
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone

import pytest

from notification_sender.outbox_client import (
    InboxOutcome,
    OutboxClientInterface,
    OutboxRoute,
)
from notification_sender.sender import (
    DesktopAnswer,
    DesktopRoute,
    HttpClient,
    InvalidNotificationError,
    NaiveTimeError,
    Notification,
    NotificationKind,
    SendResult,
    file_permission_request,
    new_agent_message,
    new_message_id,
    report_chat_read,
    report_permission_requests_settled,
    send_notification,
)
from notification_sender.testing import (
    RecordedDelivery,
    RecordingHttpClient,
    RecordingOutboxClient,
)

_GATEWAY = "http://gateway.invalid:1234/"
_DESKTOP = DesktopRoute(
    gateway_url=_GATEWAY,
    password="pw",
    permissions_override=None,
    agent_id="agent-self",
)
_NOTIFICATIONS_URL = (
    "http://gateway.invalid:1234/minds-api-proxy/api/v1/agents/agent-self/notifications"
)
_LOOKED_AT = datetime(2026, 12, 16, 13, 0, 0, tzinfo=UTC)


def _message(
    *,
    chat_id: str = "agent-chat",
    title: str | None = "Report ready",
    watched_by: tuple[str, ...] = (),
    destination: Mapping[str, str] | None = None,
) -> Notification:
    return new_agent_message(
        chat_id=chat_id,
        title=title,
        message="The weekly report is in your files.",
        destination=destination,
        watched_by=watched_by,
    )


def _permission_request(notification_id: str) -> Notification:
    return Notification(
        notification_id=notification_id,
        kind=NotificationKind.PERMISSION_REQUEST,
        chat_id="agent-chat",
        title="Weekly report",
        message="Waiting for your permission.",
        destination=None,
        sent_at=_LOOKED_AT,
        watched_by=(),
    )


# Ids


def test_a_fresh_message_id_is_msg_and_32_lowercase_hex_and_never_repeats() -> None:
    first, second = new_message_id(), new_message_id()

    assert re.fullmatch(r"msg-[0-9a-f]{32}", first)
    assert re.fullmatch(r"msg-[0-9a-f]{32}", second)
    assert first != second


# Making an agent message


def test_a_whitespace_only_message_is_refused_before_anything_is_sent() -> None:
    with pytest.raises(InvalidNotificationError):
        new_agent_message(
            chat_id="agent-chat", title=None, message=" \n\t ", destination=None
        )


def test_an_agent_message_gets_a_fresh_id_and_the_clocks_time_in_utc() -> None:
    before = datetime.now(UTC)
    notification = _message()
    after = datetime.now(UTC)

    assert re.fullmatch(r"msg-[0-9a-f]{32}", notification.notification_id)
    assert notification.kind is NotificationKind.AGENT_MESSAGE
    assert notification.sent_at.utcoffset() == timedelta(0)
    assert before <= notification.sent_at <= after


def test_an_agent_message_keeps_the_id_its_sender_chose() -> None:
    # Breaks: a sender retrying a warning under its first id stores it twice in the inbox.
    notification = new_agent_message(
        chat_id="",
        title=None,
        message="Memory is low.",
        destination=None,
        notification_id="msg-0123456789abcdef0123456789abcdef",
    )

    assert notification.notification_id == "msg-0123456789abcdef0123456789abcdef"


def test_an_agent_message_refuses_an_id_the_connector_would_refuse() -> None:
    with pytest.raises(InvalidNotificationError):
        new_agent_message(
            chat_id="",
            title=None,
            message="Memory is low.",
            destination=None,
            notification_id="../approve/req-7",
        )


# The inbox body


def test_the_inbox_body_carries_the_connectors_fields_and_a_watched_message_is_watched() -> (
    None
):
    body = _message(watched_by=("p1",)).inbox_body()

    assert set(body) == {
        "notification_id",
        "kind",
        "chat_id",
        "title",
        "message",
        "destination",
        "sent_at",
        "is_watched",
    }
    assert body["kind"] == "agent_message"
    assert body["chat_id"] == "agent-chat"
    assert body["title"] == "Report ready"
    assert body["message"] == "The weekly report is in your files."
    assert body["is_watched"] is True
    assert isinstance(body["sent_at"], str)
    assert body["sent_at"].endswith("+00:00")


def test_an_unwatched_message_without_a_title_is_unwatched_with_an_empty_title() -> (
    None
):
    body = _message(title=None).inbox_body()

    assert body["is_watched"] is False
    assert body["title"] == ""


def test_the_inbox_body_gives_sent_at_in_utc_whatever_zone_it_was_made_in() -> None:
    notification = Notification(
        notification_id="msg-1",
        kind=NotificationKind.AGENT_MESSAGE,
        chat_id="",
        title="",
        message="m",
        destination=None,
        sent_at=datetime(2026, 12, 16, 14, 30, tzinfo=timezone(timedelta(hours=1))),
        watched_by=(),
    )

    assert notification.inbox_body()["sent_at"] == "2026-12-16T13:30:00+00:00"


def test_a_naive_sent_at_is_refused_rather_than_read_as_local_time() -> None:
    notification = Notification(
        notification_id="msg-1",
        kind=NotificationKind.AGENT_MESSAGE,
        chat_id="",
        title="",
        message="m",
        destination=None,
        sent_at=datetime(2026, 12, 16, 14, 30),
        watched_by=(),
    )

    with pytest.raises(NaiveTimeError):
        notification.inbox_body()


def test_a_chat_id_the_connector_would_refuse_is_sent_to_the_inbox_as_empty_only() -> (
    None
):
    notification = _message(chat_id="bad/id")

    assert notification.inbox_body()["chat_id"] == ""
    assert notification.chat_id == "bad/id"


def test_the_inbox_body_trims_the_text_and_drops_a_destination_over_the_limits() -> (
    None
):
    notification = new_agent_message(
        chat_id="agent-chat",
        title="t" * 201,
        message="m" * 2001,
        destination={"type": "v" * 1001},
    )

    body = notification.inbox_body()

    assert body["title"] == "t" * 199 + "…"
    assert body["message"] == "m" * 1999 + "…"
    assert body["destination"] is None
    desktop_body = notification.desktop_body()
    assert desktop_body["title"] == "t" * 201
    assert desktop_body["message"] == "m" * 2001
    assert desktop_body["destination"] == {"type": "v" * 1001}


# The desktop body


def test_the_desktop_body_is_todays_body_plus_the_notification_id() -> None:
    notification = new_agent_message(
        chat_id="agent-chat",
        title="  Report ready ",
        message=" The weekly report is in your files. ",
        destination={"type": "minds:focus-chat", "chatId": "agent-chat"},
        watched_by=("p1", "p2"),
    )

    assert notification.desktop_body() == {
        "message": "The weekly report is in your files.",
        "title": "Report ready",
        "destination": {"type": "minds:focus-chat", "chatId": "agent-chat"},
        "watched_by": ["p1", "p2"],
        "notification_id": notification.notification_id,
    }


def test_the_desktop_body_leaves_out_what_was_not_given() -> None:
    notification = _message(title=None)

    assert notification.desktop_body() == {
        "message": "The weekly report is in your files.",
        "notification_id": notification.notification_id,
    }


# The desktop route


def test_the_desktop_route_is_read_from_the_gateway_env() -> None:
    environ = {
        "LATCHKEY_GATEWAY": _GATEWAY,
        "LATCHKEY_GATEWAY_PASSWORD": "pw",
        "LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE": "jwt",
    }

    assert DesktopRoute.from_environ(environ, "agent-self") == DesktopRoute(
        gateway_url=_GATEWAY,
        password="pw",
        permissions_override="jwt",
        agent_id="agent-self",
    )


def test_the_desktop_route_has_no_override_when_the_env_has_none() -> None:
    route = DesktopRoute.from_environ(
        {"LATCHKEY_GATEWAY": _GATEWAY, "LATCHKEY_GATEWAY_PASSWORD": "pw"}, "agent-self"
    )

    assert route is not None
    assert route.permissions_override is None


@pytest.mark.parametrize(
    ("environ", "agent_id"),
    [
        pytest.param(
            {"LATCHKEY_GATEWAY_PASSWORD": "pw"}, "agent-self", id="no gateway"
        ),
        pytest.param({"LATCHKEY_GATEWAY": _GATEWAY}, "agent-self", id="no password"),
        pytest.param(
            {"LATCHKEY_GATEWAY": _GATEWAY, "LATCHKEY_GATEWAY_PASSWORD": "pw"},
            "",
            id="no agent id",
        ),
    ],
)
def test_there_is_no_desktop_route_without_the_gateway_env_or_an_agent(
    environ: dict[str, str], agent_id: str
) -> None:
    assert DesktopRoute.from_environ(environ, agent_id) is None


def test_the_desktop_route_never_shows_its_secrets_in_its_repr() -> None:
    route = DesktopRoute(
        gateway_url=_GATEWAY,
        password="secret-password",
        permissions_override="secret-jwt",
        agent_id="agent-self",
    )

    assert "secret-password" not in repr(route)
    assert "secret-jwt" not in repr(route)


# Sending


def test_a_send_both_take_posts_to_the_agents_route_with_the_password() -> None:
    http = RecordingHttpClient(post_answer=(200, "{}"))
    notification = _message()

    result = send_notification(
        notification,
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=http,
    )

    assert result == SendResult(
        desktop=DesktopAnswer(status=200, detail="{}"), inbox=InboxOutcome.ACCEPTED
    )
    assert result.is_desktop_accepted is True
    assert result.is_sent is True
    assert len(http.posts) == 1
    post = http.posts[0]
    assert post.url == _NOTIFICATIONS_URL
    assert post.payload == notification.desktop_body()
    assert post.headers == {
        "Content-Type": "application/json",
        "X-Latchkey-Gateway-Password": "pw",
    }
    assert post.timeout == 10.0


def test_a_send_forwards_the_permissions_override_when_it_is_set() -> None:
    http = RecordingHttpClient()
    desktop = DesktopRoute(
        gateway_url=_GATEWAY,
        password="pw",
        permissions_override="jwt",
        agent_id="agent-self",
    )

    send_notification(
        _message(), desktop=desktop, outbox=RecordingOutboxClient(), http=http
    )

    assert http.posts[0].headers == {
        "Content-Type": "application/json",
        "X-Latchkey-Gateway-Password": "pw",
        "X-Latchkey-Gateway-Permissions-Override": "jwt",
    }


@pytest.mark.parametrize(
    ("desktop_answer", "inbox", "is_desktop_accepted", "is_sent"),
    [
        pytest.param(
            (502, "bad gateway"), InboxOutcome.ACCEPTED, False, True, id="inbox only"
        ),
        pytest.param((200, "{}"), InboxOutcome.QUEUED, True, True, id="desktop only"),
        pytest.param(
            (None, "refused"),
            InboxOutcome.QUEUED,
            False,
            False,
            id="desktop unreachable, queued",
        ),
        pytest.param((500, "oops"), InboxOutcome.NOT_SENT, False, False, id="neither"),
    ],
)
def test_a_send_counts_as_sent_when_the_desktop_or_the_inbox_took_it(
    desktop_answer: tuple[int | None, str],
    inbox: InboxOutcome,
    is_desktop_accepted: bool,
    is_sent: bool,
) -> None:
    # Breaks: a notification the inbox holds is reported as failed, or one only queued is reported as sent.
    result = send_notification(
        _message(),
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(inbox),
        http=RecordingHttpClient(post_answer=desktop_answer),
    )

    assert result.inbox is inbox
    assert result.is_desktop_accepted is is_desktop_accepted
    assert result.is_sent is is_sent


def test_a_send_keeps_the_status_and_text_of_a_desktop_refusal() -> None:
    # Breaks: a desktop refusing every notification leaves no trace once the inbox takes the copy.
    result = send_notification(
        _message(),
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=RecordingHttpClient(post_answer=(403, '{"detail": "forbidden"}\n')),
    )

    assert result.desktop == DesktopAnswer(status=403, detail='{"detail": "forbidden"}')


def test_a_send_keeps_why_the_desktop_could_not_be_reached() -> None:
    result = send_notification(
        _message(),
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(InboxOutcome.QUEUED),
        http=RecordingHttpClient(
            post_answer=(None, "<urlopen error [Errno 61] Connection refused>")
        ),
    )

    assert result.desktop == DesktopAnswer(
        status=None, detail="<urlopen error [Errno 61] Connection refused>"
    )


@pytest.mark.parametrize(
    ("password", "permissions_override", "secret"),
    [
        pytest.param("secret-pw-123\n", None, "secret-pw-123", id="password"),
        pytest.param("pw", "jwt.secret\ntoken", "jwt.secret", id="override"),
    ],
)
def test_a_gateway_secret_http_cannot_send_never_reaches_the_desktop_answer(
    password: str, permissions_override: str | None, secret: str
) -> None:
    # Breaks: a password read with its trailing newline lands in the callers' warning logs, as http.client's
    # "Invalid header value b'...'" names it. The real client refuses the header before it connects anywhere.
    desktop = DesktopRoute(
        gateway_url="http://127.0.0.1:9/",
        password=password,
        permissions_override=permissions_override,
        agent_id="agent-self",
    )

    result = send_notification(
        _message(),
        desktop=desktop,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=HttpClient(),
    )

    assert result.desktop is not None
    assert result.desktop.status is None
    assert secret not in result.desktop.detail
    assert result.desktop.detail != ""


def test_a_gateway_address_no_request_can_be_built_for_is_unreachable_rather_than_raised() -> (
    None
):
    # Breaks: a malformed LATCHKEY_GATEWAY crashes the notify skill, a routine run or the gauge.
    desktop = DesktopRoute(
        gateway_url="gateway.invalid",
        password="pw",
        permissions_override=None,
        agent_id="agent-self",
    )

    result = send_notification(
        _message(),
        desktop=desktop,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=HttpClient(),
    )

    assert result.desktop == DesktopAnswer(
        status=None,
        detail="the request could not be sent (a header or the URL is malformed)",
    )


def test_a_long_desktop_answer_is_cut_to_its_first_200_characters() -> None:
    # Breaks: a desktop's HTML error page fills the caller's log line.
    result = send_notification(
        _message(),
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=RecordingHttpClient(post_answer=(500, "a" * 200 + "b" * 100)),
    )

    assert result.desktop == DesktopAnswer(status=500, detail="a" * 200)


def test_a_send_without_a_desktop_route_posts_nothing_and_the_inbox_decides() -> None:
    http = RecordingHttpClient()

    result = send_notification(
        _message(),
        desktop=None,
        outbox=RecordingOutboxClient(InboxOutcome.ACCEPTED),
        http=http,
    )

    assert http.posts == []
    assert result == SendResult(desktop=None, inbox=InboxOutcome.ACCEPTED)
    assert result.is_desktop_accepted is False
    assert result.is_sent is True


def test_a_send_hands_the_inbox_body_to_the_outbox_once() -> None:
    outbox = RecordingOutboxClient()
    notification = _message(watched_by=("p1",))

    send_notification(
        notification, desktop=_DESKTOP, outbox=outbox, http=RecordingHttpClient()
    )

    assert outbox.deliveries == (
        RecordedDelivery(
            route=OutboxRoute.NOTIFICATIONS, body=notification.inbox_body()
        ),
    )


class _HttpWaitingForTheOutbox(RecordingHttpClient):
    """Answers the desktop post only once the outbox hand-off has begun, so a send that runs the two one after the
    other times out here instead."""

    def __init__(
        self, is_outbox_started: threading.Event, is_desktop_started: threading.Event
    ) -> None:
        super().__init__()
        self._is_outbox_started = is_outbox_started
        self._is_desktop_started = is_desktop_started
        self.did_outbox_start_first = False

    def post_json(
        self, url: str, payload: dict, headers: dict, timeout: float
    ) -> tuple[int | None, str]:
        self._is_desktop_started.set()
        self.did_outbox_start_first = self._is_outbox_started.wait(timeout=5)
        return super().post_json(url, payload, headers, timeout)


class _OutboxWaitingForTheDesktop(OutboxClientInterface):
    def __init__(
        self, is_outbox_started: threading.Event, is_desktop_started: threading.Event
    ) -> None:
        self._is_outbox_started = is_outbox_started
        self._is_desktop_started = is_desktop_started
        self.did_desktop_start_first = False

    def deliver(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        self._is_outbox_started.set()
        self.did_desktop_start_first = self._is_desktop_started.wait(timeout=5)
        return InboxOutcome.ACCEPTED


def test_a_send_runs_the_desktop_post_and_the_outbox_hand_off_at_once() -> None:
    # Breaks: a slow outbox adds its 8 seconds to the desktop's 10 rather than overlapping them.
    is_outbox_started, is_desktop_started = threading.Event(), threading.Event()
    http = _HttpWaitingForTheOutbox(is_outbox_started, is_desktop_started)
    outbox = _OutboxWaitingForTheDesktop(is_outbox_started, is_desktop_started)

    send_notification(_message(), desktop=_DESKTOP, outbox=outbox, http=http)

    assert http.did_outbox_start_first is True
    assert outbox.did_desktop_start_first is True


def test_a_permission_request_is_not_sent_as_an_agent_message() -> None:
    with pytest.raises(InvalidNotificationError):
        send_notification(
            _permission_request("885711ec07bf47239d71294e1534330b"),
            desktop=_DESKTOP,
            outbox=RecordingOutboxClient(),
            http=RecordingHttpClient(),
        )


# Permission requests


def test_a_filed_permission_request_goes_to_the_inbox_only() -> None:
    outbox = RecordingOutboxClient(InboxOutcome.QUEUED)
    notification = _permission_request("885711ec07bf47239d71294e1534330b")

    outcome = file_permission_request(notification, outbox=outbox)

    assert outcome is InboxOutcome.QUEUED
    assert len(outbox.deliveries) == 1
    delivery = outbox.deliveries[0]
    assert delivery.route is OutboxRoute.NOTIFICATIONS
    assert delivery.body["kind"] == "permission_request"
    assert delivery.body["notification_id"] == "885711ec07bf47239d71294e1534330b"


def test_a_permission_request_whose_id_breaks_the_rule_gets_no_inbox_entry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Breaks: a forged request id reaches the outbox as a file name or the connector as a 422.
    outbox = RecordingOutboxClient()

    with caplog.at_level(logging.WARNING, logger="notification_sender"):
        outcome = file_permission_request(
            _permission_request("../approve/req-7"), outbox=outbox
        )

    assert outcome is InboxOutcome.NOT_SENT
    assert outbox.deliveries == ()
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_an_agent_message_is_not_filed_as_a_permission_request() -> None:
    with pytest.raises(InvalidNotificationError):
        file_permission_request(_message(), outbox=RecordingOutboxClient())


def test_no_settled_requests_send_nothing() -> None:
    outbox = RecordingOutboxClient()

    report_permission_requests_settled([], outbox=outbox)

    assert outbox.deliveries == ()


def test_settled_requests_are_reported_together_with_the_time_of_the_report() -> None:
    outbox = RecordingOutboxClient(InboxOutcome.QUEUED)

    before = datetime.now(UTC)
    outcome = report_permission_requests_settled(["r1", "r2"], outbox=outbox)
    after = datetime.now(UTC)

    assert outcome is InboxOutcome.QUEUED
    assert len(outbox.deliveries) == 1
    delivery = outbox.deliveries[0]
    assert delivery.route is OutboxRoute.SETTLED
    assert set(delivery.body) == {"notification_ids", "reported_at"}
    assert delivery.body["notification_ids"] == ["r1", "r2"]
    reported_at = delivery.body["reported_at"]
    assert isinstance(reported_at, str)
    assert reported_at.endswith("+00:00")
    assert before <= datetime.fromisoformat(reported_at) <= after


def test_a_settled_id_that_breaks_the_rule_is_dropped_and_the_rest_reported(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Breaks: one forged id has the service refuse the whole batch, so no valid request in it is marked viewed.
    outbox = RecordingOutboxClient()

    with caplog.at_level(logging.WARNING, logger="notification_sender"):
        report_permission_requests_settled(
            ["885711ec07bf47239d71294e1534330b", "../approve/req-7"], outbox=outbox
        )

    assert len(outbox.deliveries) == 1
    assert outbox.deliveries[0].body["notification_ids"] == [
        "885711ec07bf47239d71294e1534330b"
    ]
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert "../approve/req-7" not in caplog.text


def test_settled_ids_that_all_break_the_rule_send_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    outbox = RecordingOutboxClient()

    with caplog.at_level(logging.WARNING, logger="notification_sender"):
        outcome = report_permission_requests_settled(
            ["../approve/req-7", "a/b"], outbox=outbox
        )

    assert outcome is None
    assert outbox.deliveries == ()
    assert [record.levelno for record in caplog.records] == [
        logging.WARNING,
        logging.WARNING,
    ]


# Chat reads


def test_a_chat_read_marks_the_desktop_read_and_tells_the_inbox_when_it_was_looked_at() -> (
    None
):
    http = RecordingHttpClient()
    outbox = RecordingOutboxClient()

    report_chat_read(
        "agent-chat", _LOOKED_AT, desktop=_DESKTOP, outbox=outbox, http=http
    )

    assert len(http.posts) == 1
    post = http.posts[0]
    assert post.url == f"{_NOTIFICATIONS_URL}/read"
    assert post.payload == {}
    assert post.headers == {
        "Content-Type": "application/json",
        "X-Latchkey-Gateway-Password": "pw",
    }
    assert outbox.deliveries == (
        RecordedDelivery(
            route=OutboxRoute.CHAT_READS,
            body={"chat_id": "agent-chat", "looked_at": "2026-12-16T13:00:00+00:00"},
        ),
    )


def test_a_chat_read_says_what_the_desktop_answered_and_what_became_of_the_inbox_copy() -> (
    None
):
    # Breaks: a desktop without the read route, or one refusing it, leaves the chat unread with no trace.
    result = report_chat_read(
        "agent-chat",
        _LOOKED_AT,
        desktop=_DESKTOP,
        outbox=RecordingOutboxClient(InboxOutcome.QUEUED),
        http=RecordingHttpClient(post_answer=(404, '{"detail": "Not Found"}')),
    )

    assert result == SendResult(
        desktop=DesktopAnswer(status=404, detail='{"detail": "Not Found"}'),
        inbox=InboxOutcome.QUEUED,
    )


def test_a_chat_read_without_a_desktop_route_tells_only_the_inbox() -> None:
    http = RecordingHttpClient()
    outbox = RecordingOutboxClient()

    report_chat_read("agent-chat", _LOOKED_AT, desktop=None, outbox=outbox, http=http)

    assert http.posts == []
    assert len(outbox.deliveries) == 1


def test_a_chat_read_at_a_naive_time_is_refused() -> None:
    with pytest.raises(NaiveTimeError):
        report_chat_read(
            "agent-chat",
            datetime(2026, 12, 16, 13, 0),
            desktop=None,
            outbox=RecordingOutboxClient(),
            http=RecordingHttpClient(),
        )
