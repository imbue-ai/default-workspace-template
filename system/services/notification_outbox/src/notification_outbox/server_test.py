import json
import socket
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from loguru import logger

from notification_outbox.drainer import OutboxDrainer
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.server import build_server
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeInbox
from notification_outbox.testing import add_body
from notification_outbox.testing import post_to_outbox_socket
from notification_outbox.testing import served_on_a_thread
from notification_sender.outbox_client import INCOMING_DIR_NAME
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OUTBOX_DIR
from notification_sender.outbox_client import OutboxRoute
from notification_sender.outbox_client import SocketOutboxClient


def _encoded_add_body(notification_id: str, fake_clock: FakeClock) -> bytes:
    body = add_body(notification_id, chat_id="chat-5f1c", sent_at=fake_clock.now())
    return json.dumps(body).encode("utf-8")


def test_a_notification_the_inbox_app_takes_is_answered_accepted(
    served_socket_path: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    notification_id = f"n-{uuid4().hex}"

    answer = post_to_outbox_socket(
        served_socket_path, "/notifications", _encoded_add_body(notification_id, fake_clock)
    )

    assert answer.status == 200
    assert json.loads(answer.body) == {"inbox": "accepted"}
    assert [(call.operation, call.body["notification_id"]) for call in fake_inbox.calls] == [
        (InboxOperation.ENTRIES, notification_id)
    ]


def test_a_message_holding_a_lone_surrogate_is_delivered_with_a_replacement_character_in_its_place(
    served_socket_path: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    # Breaks: a message with a lone surrogate (from argv holding bytes that are not UTF-8) is refused, or reaches the
    # store or the post, neither of which can encode it.
    body = {**add_body("n-0c4d1e", chat_id="chat-5f1c", sent_at=fake_clock.now()), "message": "Saved r\udce9sum\udce9"}

    answer = post_to_outbox_socket(served_socket_path, "/notifications", json.dumps(body).encode("utf-8"))

    assert (answer.status, json.loads(answer.body)) == (200, {"inbox": "accepted"})
    assert [call.body["message"] for call in fake_inbox.calls] == ["Saved r\ufffdsum\ufffd"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param(
            "/notifications",
            b'{"notification_id": "n-71b0aa", "chat_id": "", "title": NaN, "message": "Done", '
            b'"destination": null, "sent_at": "2026-12-16T12:00:00+00:00", "is_watched": false}',
            id="NaN as a title",
        ),
        pytest.param(
            "/notifications",
            b'{"notification_id": "n-71b0ab", "chat_id": "", "title": "", "message": "Done", '
            b'"destination": {"page": [Infinity]}, "sent_at": "2026-12-16T12:00:00+00:00", "is_watched": false}',
            id="Infinity deep in a destination",
        ),
        pytest.param(
            "/chat-reads",
            b'{"chat_id": "chat-5f1c", "looked_at": "2026-12-16T12:00:00+00:00", "weight": -Infinity}',
            id="-Infinity in a chat read",
        ),
    ],
)
def test_a_body_holding_a_number_json_cannot_carry_is_refused_and_nothing_is_sent(
    served_socket_path: Path, fake_inbox: FakeInbox, outbox_store: OutboxStore, path: str, body: bytes
) -> None:
    # Breaks: the number reaches the inbox client, whose post raises, or is stored as null and posted as such.
    answer = post_to_outbox_socket(served_socket_path, path, body)

    assert answer.status == 400
    assert fake_inbox.calls == []
    assert outbox_store.list_pending() == []


def test_the_librarys_client_is_answered_accepted_on_every_route(
    served_socket_path: Path, workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    client = SocketOutboxClient(served_socket_path, workspace_root)
    sent_at = fake_clock.now()
    message_id = f"n-{uuid4().hex}"

    outcomes = [
        client.deliver(OutboxRoute.NOTIFICATIONS, add_body(message_id, chat_id="chat-5f1c", sent_at=sent_at)),
        client.deliver(OutboxRoute.CHAT_READS, {"chat_id": "chat-5f1c", "looked_at": sent_at.isoformat()}),
    ]

    assert outcomes == [InboxOutcome.ACCEPTED] * 2
    assert fake_inbox.operations() == [InboxOperation.ENTRIES, InboxOperation.CHAT_READS]
    assert not (workspace_root / OUTBOX_DIR / INCOMING_DIR_NAME).exists()


def test_each_answered_request_is_logged_through_loguru_with_its_route_and_status(
    served_socket_path: Path, fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    post_to_outbox_socket(served_socket_path, "/notifications", _encoded_add_body("n-2f9a61", fake_clock))
    post_to_outbox_socket(served_socket_path, "/other", b"{}")

    answered = [record for record in loguru_records if record.startswith("DEBUG Answered ")]
    assert answered == [
        'DEBUG Answered "POST /notifications HTTP/1.1" 200 -',
        'DEBUG Answered "POST /other HTTP/1.1" 404 -',
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"title=Build finished", id="not JSON"),
        # No byte order mark, which would have the bytes read as UTF-16.
        pytest.param(b'{"title": "Build \xc3\x28finished"}', id="not UTF-8"),
        pytest.param(b'["n-20c4a1"]', id="not an object"),
        pytest.param(b'{"title": ' + b"[" * 100_000 + b"]" * 100_000 + b"}", id="nested beyond the parser's depth"),
        pytest.param(b"", id="empty"),
    ],
)
def test_a_body_that_is_not_a_json_object_is_refused_and_nothing_is_queued(
    served_socket_path: Path, outbox_store: OutboxStore, fake_inbox: FakeInbox, body: bytes
) -> None:
    answer = post_to_outbox_socket(served_socket_path, "/notifications", body)

    assert answer.status == 400
    assert outbox_store.list_pending() == []
    assert fake_inbox.calls == []


@pytest.mark.parametrize(
    "declared_length",
    [
        pytest.param("twelve", id="not a number"),
        pytest.param("-12", id="negative"),
        pytest.param(str(2 * 1024 * 1024), id="beyond the cap"),
    ],
)
def test_a_body_whose_declared_length_cannot_be_read_is_refused_and_nothing_is_queued(
    served_socket_path: Path,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    declared_length: str,
) -> None:
    answer = post_to_outbox_socket(
        served_socket_path,
        "/notifications",
        _encoded_add_body(f"n-{uuid4().hex}", fake_clock),
        declared_length=declared_length,
    )

    assert answer.status == 400
    assert outbox_store.list_pending() == []
    assert fake_inbox.calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/other",
        "/notifications/extra",
        "/notifications?kind=agent_message",
        # Breaks: a sender still reports settled permission requests, which nothing holds any more.
        "/permission-requests/settled",
    ],
)
def test_a_path_that_is_no_route_is_not_found_and_nothing_is_queued(
    served_socket_path: Path,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    path: str,
) -> None:
    answer = post_to_outbox_socket(served_socket_path, path, _encoded_add_body(f"n-{uuid4().hex}", fake_clock))

    assert answer.status == 404
    assert outbox_store.list_pending() == []
    assert fake_inbox.calls == []


def test_a_path_that_is_no_route_is_answered_after_its_whole_body_is_read(served_socket_path: Path) -> None:
    # A body larger than the socket's buffer is still being sent when the answer comes, unless the service reads it
    # first; a sender whose answer comes early has its connection closed under it.
    large_body = json.dumps({"message": "x" * 600_000}).encode("utf-8")

    answer = post_to_outbox_socket(served_socket_path, "/other", large_body)

    assert answer.status == 404


@pytest.mark.parametrize(
    "replaced_fields",
    [
        pytest.param({"notification_id": "../../pending/n-4b0e7f"}, id="an id that breaks the id rule"),
        pytest.param({"chat_id": "chat 5f1c"}, id="a chat id that breaks the id rule"),
        pytest.param({"sent_at": "yesterday"}, id="a malformed time"),
    ],
)
def test_a_request_the_service_would_never_accept_is_refused_and_nothing_is_queued(
    served_socket_path: Path,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    loguru_records: list[str],
    replaced_fields: dict[str, str],
) -> None:
    body = add_body(f"n-{uuid4().hex}", chat_id="chat-5f1c", sent_at=fake_clock.now())

    answer = post_to_outbox_socket(
        served_socket_path, "/notifications", json.dumps({**body, **replaced_fields}).encode("utf-8")
    )

    assert answer.status == 400
    assert outbox_store.list_pending() == []
    assert fake_inbox.calls == []
    assert any(record.startswith("WARNING Refused a /notifications request") for record in loguru_records)


def test_a_request_whose_ingest_fails_unexpectedly_is_answered_500_and_the_next_is_served(
    served_socket_path: Path, fake_inbox: FakeInbox, fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    fake_inbox.error_for_next_request = RuntimeError("the inbox client broke")

    failed = post_to_outbox_socket(served_socket_path, "/notifications", _encoded_add_body("n-4b0e7f", fake_clock))
    served = post_to_outbox_socket(served_socket_path, "/notifications", _encoded_add_body("n-9c21d3", fake_clock))

    assert failed.status == 500
    assert (served.status, json.loads(served.body)) == (200, {"inbox": "accepted"})
    errors = [record for record in loguru_records if record.startswith("ERROR ")]
    assert errors == ["ERROR Failed to ingest a /notifications request, so it was answered 500"]


def test_a_sender_that_stalls_mid_body_is_let_go_and_the_next_is_served(
    socket_path: Path, drainer: OutboxDrainer, outbox_store: OutboxStore, fake_clock: FakeClock
) -> None:
    with served_on_a_thread(build_server(socket_path, drainer, read_timeout_seconds=0.2)):
        stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stalled.settimeout(5)
        try:
            stalled.connect(str(socket_path))
            stalled.sendall(b'POST /notifications HTTP/1.1\r\nContent-Length: 9000\r\n\r\n{"notification_id"')
            try:
                answer_before_closing: bytes | None = stalled.recv(1024)
            except TimeoutError:
                answer_before_closing = None
        finally:
            stalled.close()
        served = post_to_outbox_socket(socket_path, "/notifications", _encoded_add_body("n-e05a7c", fake_clock))

    assert answer_before_closing == b""
    assert outbox_store.list_pending() == []
    assert (served.status, json.loads(served.body)) == (200, {"inbox": "accepted"})


def test_a_sender_that_gave_up_before_the_answer_is_logged_and_the_next_is_served(
    served_socket_path: Path, workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    fake_inbox.held_operation = InboxOperation.ENTRIES
    gone_answered = threading.Event()
    sink_id = logger.add(
        lambda message: gone_answered.set() if "its sender had gone" in message.record["message"] else None,
        level="DEBUG",
    )
    impatient_client = SocketOutboxClient(served_socket_path, workspace_root, timeout_seconds=0.2)
    try:
        body = add_body("n-71ea05", chat_id="chat-5f1c", sent_at=fake_clock.now())
        outcome = impatient_client.deliver(OutboxRoute.NOTIFICATIONS, body)
        fake_inbox.release()
        is_gone_answered = gone_answered.wait(timeout=5)
    finally:
        logger.remove(sink_id)
    served = post_to_outbox_socket(served_socket_path, "/notifications", _encoded_add_body("n-3d88b2", fake_clock))

    assert outcome is InboxOutcome.QUEUED
    assert is_gone_answered
    assert (served.status, json.loads(served.body)) == (200, {"inbox": "accepted"})


def test_an_add_without_a_title_is_posted_with_the_members_it_has_and_the_next_request_is_served(
    served_socket_path: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    # Breaks: a script's add that leaves out a member crashes its ingest, which the inbox app would refuse instead.
    body = add_body("n-61c0d2", chat_id="chat-5f1c", sent_at=fake_clock.now())
    del body["title"]

    answer = post_to_outbox_socket(served_socket_path, "/notifications", json.dumps(body).encode("utf-8"))
    served = post_to_outbox_socket(served_socket_path, "/notifications", _encoded_add_body("n-0b7e44", fake_clock))

    assert (answer.status, json.loads(answer.body)) == (200, {"inbox": "accepted"})
    assert (served.status, json.loads(served.body)) == (200, {"inbox": "accepted"})
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["n-61c0d2", "n-0b7e44"]
    assert fake_inbox.calls[0].body == body
