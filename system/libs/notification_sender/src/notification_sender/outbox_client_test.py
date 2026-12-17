"""Tests for the hand-off to the outbox service over its socket, and the drop box it falls back to."""

import json
import logging
import os
import re
import resource
import signal
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

from notification_sender.outbox_client import (
    INCOMING_DIR_NAME,
    OUTBOX_DIR,
    InboxOutcome,
    OutboxRoute,
    SocketOutboxClient,
)
from notification_sender.testing import stub_outbox_service

_BODY = {
    "notification_id": "msg-1",
    "message": "The report is ready.",
}

_DROP_BOX_NAME = re.compile(r"[0-9]{20}-[0-9a-f]{32}\.json")


def test_the_outbox_lives_under_data_system_because_nothing_can_rebuild_it() -> None:
    assert OUTBOX_DIR == Path("data/system/notification_outbox")
    assert Path("data/.state") not in OUTBOX_DIR.parents


def test_the_outbox_has_no_route_for_settled_permission_requests() -> None:
    # Breaks: a sender still reports settled permission requests, which the inbox app has no route for.
    assert {route.value for route in OutboxRoute} == {"/notifications", "/chat-reads"}


def _incoming(workspace_root: Path) -> Path:
    return workspace_root / OUTBOX_DIR / INCOMING_DIR_NAME


def _drop_box_files(workspace_root: Path) -> list[Path]:
    incoming = _incoming(workspace_root)
    return sorted(incoming.iterdir()) if incoming.is_dir() else []


def _absent_socket(tmp_path: Path) -> Path:
    socket_path = tmp_path / "absent.sock"
    assert not socket_path.exists()
    return socket_path


@contextmanager
def _files_capped_at(byte_count: int) -> Generator[None, None, None]:
    """Make every write past ``byte_count`` bytes into a file fail, as a full disk would, for the block."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    previous_handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (byte_count, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
        signal.signal(signal.SIGXFSZ, previous_handler)


def test_the_services_answer_is_the_outcome_and_the_request_is_a_json_post_to_the_route(
    tmp_path: Path,
) -> None:
    with stub_outbox_service(200, b'{"inbox": "accepted"}') as stub:
        outcome = SocketOutboxClient(stub.socket_path, tmp_path).deliver(
            OutboxRoute.NOTIFICATIONS, _BODY
        )

    assert outcome is InboxOutcome.ACCEPTED
    assert len(stub.requests) == 1
    request = stub.requests[0]
    assert request.method == "POST"
    assert request.path == "/notifications"
    assert request.content_type == "application/json"
    assert json.loads(request.body) == _BODY
    assert _drop_box_files(tmp_path) == []


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (b'{"inbox": "queued"}', InboxOutcome.QUEUED),
        (b'{"inbox": "not_sent"}', InboxOutcome.NOT_SENT),
    ],
)
def test_a_queued_or_not_sent_answer_is_passed_on_without_a_drop_box_file(
    tmp_path: Path, answer: bytes, outcome: InboxOutcome
) -> None:
    # Breaks: an entry the service already holds is written to the drop box a second time.
    with stub_outbox_service(200, answer) as stub:
        result = SocketOutboxClient(stub.socket_path, tmp_path).deliver(
            OutboxRoute.CHAT_READS, _BODY
        )

    assert result is outcome
    assert _drop_box_files(tmp_path) == []


def test_with_no_service_the_request_is_queued_in_the_drop_box(tmp_path: Path) -> None:
    client = SocketOutboxClient(_absent_socket(tmp_path), tmp_path)

    outcome = client.deliver(OutboxRoute.NOTIFICATIONS, _BODY)

    assert outcome is InboxOutcome.QUEUED
    files = _drop_box_files(tmp_path)
    assert len(files) == 1
    assert _DROP_BOX_NAME.fullmatch(files[0].name)
    assert json.loads(files[0].read_text()) == {
        "route": "/notifications",
        "body": _BODY,
    }


def test_drop_box_files_sort_in_the_order_they_were_written(tmp_path: Path) -> None:
    # Breaks: the service ingests a sender's requests in another order than the sender wrote them.
    client = SocketOutboxClient(_absent_socket(tmp_path), tmp_path)

    client.deliver(OutboxRoute.CHAT_READS, {"chat_id": "first"})
    client.deliver(OutboxRoute.NOTIFICATIONS, {"notification_id": "second"})
    client.deliver(OutboxRoute.CHAT_READS, {"chat_id": "third"})

    files = _drop_box_files(tmp_path)
    assert [json.loads(path.read_text())["route"] for path in files] == [
        "/chat-reads",
        "/notifications",
        "/chat-reads",
    ]


def test_a_service_that_never_answers_is_given_up_on_at_the_timeout_and_the_request_queued(
    tmp_path: Path,
) -> None:
    with stub_outbox_service(is_silent=True) as stub:
        client = SocketOutboxClient(stub.socket_path, tmp_path, timeout_seconds=0.2)
        started = time.monotonic()
        outcome = client.deliver(OutboxRoute.NOTIFICATIONS, _BODY)
        elapsed = time.monotonic() - started

    assert outcome is InboxOutcome.QUEUED
    assert elapsed < 1.5
    assert len(_drop_box_files(tmp_path)) == 1


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        # A failed answer is not trusted even when its body names an outcome.
        pytest.param(500, b'{"inbox": "accepted"}', id="a 500 naming an outcome"),
        pytest.param(500, b"Internal Server Error", id="a 500 that is not JSON"),
        pytest.param(200, b"not json", id="a body that is not JSON"),
        pytest.param(200, b'{"inbox": "maybe"}', id="an outcome it does not name"),
        pytest.param(200, b'["accepted"]', id="JSON that is not an object"),
    ],
)
def test_a_garbled_or_failed_answer_queues_the_request_in_the_drop_box(
    tmp_path: Path, status: int, answer: bytes
) -> None:
    with stub_outbox_service(status, answer) as stub:
        outcome = SocketOutboxClient(stub.socket_path, tmp_path).deliver(
            OutboxRoute.NOTIFICATIONS, _BODY
        )

    assert outcome is InboxOutcome.QUEUED
    assert len(_drop_box_files(tmp_path)) == 1


def test_a_request_the_service_refuses_is_not_sent_and_not_queued(
    tmp_path: Path,
) -> None:
    # Breaks: a body the service refused is written to the drop box, where it is refused again on every scan.
    with stub_outbox_service(400, b'{"error": "bad id"}') as stub:
        outcome = SocketOutboxClient(stub.socket_path, tmp_path).deliver(
            OutboxRoute.NOTIFICATIONS, _BODY
        )

    assert outcome is InboxOutcome.NOT_SENT
    assert _drop_box_files(tmp_path) == []


def test_a_drop_box_write_that_fails_part_way_is_not_sent_and_leaves_no_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Breaks: a full disk leaves half a request in the drop box, or the caller is told it was queued.
    client = SocketOutboxClient(_absent_socket(tmp_path), tmp_path)
    _incoming(tmp_path).mkdir(parents=True)
    body = {"message": "x" * 10_000}

    with (
        caplog.at_level(logging.WARNING, logger="notification_sender"),
        _files_capped_at(1000),
    ):
        outcome = client.deliver(OutboxRoute.NOTIFICATIONS, body)

    assert outcome is InboxOutcome.NOT_SENT
    assert _drop_box_files(tmp_path) == []
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_a_drop_box_write_cut_off_part_way_leaves_no_json_file(tmp_path: Path) -> None:
    # Breaks: a writer killed mid-write leaves a half request under the name the service ingests.
    client = SocketOutboxClient(_absent_socket(tmp_path), tmp_path)
    _incoming(tmp_path).mkdir(parents=True)

    child = os.fork()
    if child == 0:
        # The child must never return into pytest, whatever happens in it.
        try:
            # Python ignores SIGXFSZ; by default it kills the process, as a crash would, at the first write past
            # the cap.
            signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
            resource.setrlimit(
                resource.RLIMIT_FSIZE,
                (1000, resource.getrlimit(resource.RLIMIT_FSIZE)[1]),
            )
            client.deliver(OutboxRoute.NOTIFICATIONS, {"message": "x" * 10_000})
        finally:
            os._exit(0)
    _, wait_status = os.waitpid(child, 0)

    assert os.WIFSIGNALED(wait_status) and os.WTERMSIG(wait_status) == signal.SIGXFSZ
    left_behind = _drop_box_files(tmp_path)
    assert left_behind, "the writer was cut off before it made any file"
    assert [path for path in left_behind if path.name.endswith(".json")] == []


def test_with_no_service_and_no_writable_data_dir_nothing_is_sent_and_the_warning_names_no_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A file where the data directory should be: no directory can be made under it, even as root.
    (tmp_path / "data").write_text("")
    client = SocketOutboxClient(_absent_socket(tmp_path), tmp_path)

    with caplog.at_level(logging.WARNING, logger="notification_sender"):
        outcome = client.deliver(OutboxRoute.NOTIFICATIONS, _BODY)

    assert outcome is InboxOutcome.NOT_SENT
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert "/notifications" in caplog.text
    assert "The report is ready." not in caplog.text
