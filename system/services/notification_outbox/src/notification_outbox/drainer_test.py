import json
import threading
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final

import httpx
import pytest

from imbue.app_sdk.errors import AppNotRegisteredError
from notification_outbox.drainer import OutboxDrainer
from notification_outbox.errors import InvalidOutboxRequestError
from notification_outbox.errors import OutboxStoreError
from notification_outbox.inbox_client import HttpInboxClient
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.outbox_requests import add_entry
from notification_outbox.outbox_requests import chat_read_entry
from notification_outbox.outbox_requests import new_chat_read_entry_id
from notification_outbox.server import build_server
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeInbox
from notification_outbox.testing import ListingFailingOutboxStore
from notification_outbox.testing import SlowDropBoxOutboxStore
from notification_outbox.testing import StandInResolver
from notification_outbox.testing import TEST_NOON
from notification_outbox.testing import UnwritableOutboxStore
from notification_outbox.testing import add_body
from notification_outbox.testing import drop_box_writer_for
from notification_outbox.testing import post_to_outbox_socket
from notification_outbox.testing import served_on_a_thread
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OUTBOX_DIR
from notification_sender.outbox_client import OutboxRoute

_ADDS = InboxOperation.ENTRIES
_CHAT_READS = InboxOperation.CHAT_READS


def _message(notification_id: str) -> dict[str, object]:
    return add_body(notification_id, chat_id="chat-7", sent_at=TEST_NOON)


def _chat_read(chat_id: str, looked_at: datetime) -> dict[str, object]:
    return {"chat_id": chat_id, "looked_at": looked_at.isoformat()}


def test_an_add_the_inbox_app_takes_is_accepted_sent_unchanged_and_not_kept(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    body = _message("msg-1a")

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.ACCEPTED

    assert [(call.operation, call.body) for call in fake_inbox.calls] == [(_ADDS, body)]
    assert outbox_store.list_pending() == []


@pytest.mark.parametrize("route", [OutboxRoute.NOTIFICATIONS, OutboxRoute.CHAT_READS])
def test_a_request_ingested_with_no_inbox_is_not_sent_and_not_queued(
    drainer: OutboxDrainer,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    route: OutboxRoute,
) -> None:
    # Breaks: a workspace without the inbox app keeps every send in its outbox and retries it for 72 hours.
    fake_inbox.default_status = 404
    body = _message("msg-1b") if route is OutboxRoute.NOTIFICATIONS else _chat_read("chat-7", TEST_NOON)

    assert drainer.ingest(route, body) is InboxOutcome.NOT_SENT

    assert outbox_store.list_pending() == []
    fake_clock.advance(timedelta(minutes=20))
    drainer.drain_due()
    assert len(fake_inbox.calls) == 1


def test_an_ingest_answered_not_sent_for_want_of_an_inbox_is_logged_at_debug_only(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, loguru_records: list[str]
) -> None:
    # Breaks: a workspace without the inbox app logs an info line for every notification it sends.
    fake_inbox.default_status = 404

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-1d")) is InboxOutcome.NOT_SENT

    assert any(record.startswith("DEBUG ") and "msg-1d" in record and "404" in record for record in loguru_records)
    assert not any(record.startswith("INFO ") for record in loguru_records)


def test_a_queued_add_that_meets_no_inbox_later_is_deleted_and_never_tried_again(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    # Breaks: an add queued while the app was down stays and is retried for 72 hours once the app is gone.
    fake_inbox.default_status = None
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-1c")) is InboxOutcome.QUEUED
    fake_inbox.default_status = 404

    fake_clock.advance(timedelta(seconds=15))
    drainer.drain_due()
    assert outbox_store.list_pending() == []
    fake_clock.advance(timedelta(minutes=20))
    drainer.drain_due()

    assert len(fake_inbox.calls) == 2


def test_an_add_the_inbox_app_answers_409_to_is_queued_and_tried_again_15_seconds_later(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    fake_inbox.default_status = 409

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-2b")) is InboxOutcome.QUEUED
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-2b"]
    assert len(fake_inbox.calls) == 1

    fake_clock.advance(timedelta(seconds=14))
    drainer.drain_due()
    assert len(fake_inbox.calls) == 1

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()
    assert fake_inbox.operations() == [_ADDS, _ADDS]


def test_a_chat_read_is_posted_to_the_chat_read_route_unchanged(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    body = _chat_read("chat-7", datetime(2026, 12, 16, 11, 59, 30, tzinfo=UTC))

    assert drainer.ingest(OutboxRoute.CHAT_READS, body) is InboxOutcome.ACCEPTED

    assert [(call.operation, call.body) for call in fake_inbox.calls] == [(_CHAT_READS, body)]
    assert outbox_store.list_pending() == []


def test_chat_reads_queued_for_one_chat_are_sent_as_one_with_the_latest_look_and_all_deleted(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    fake_inbox.default_status = 409
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 0, tzinfo=UTC)))
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 5, tzinfo=UTC)))
    assert len(outbox_store.list_pending()) == 2
    calls_while_down = len(fake_inbox.calls)

    fake_inbox.default_status = 200
    fake_clock.advance(timedelta(minutes=1))
    drainer.drain_due()

    assert [(call.operation, call.body) for call in fake_inbox.calls[calls_while_down:]] == [
        (_CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 5, tzinfo=UTC)))
    ]
    assert outbox_store.list_pending() == []


@pytest.mark.parametrize("status", [400, 413, 422])
def test_an_add_the_inbox_app_refuses_is_deleted_after_one_request_and_logged_by_id_and_status_only(
    drainer: OutboxDrainer,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    loguru_records: list[str],
    status: int,
) -> None:
    # Breaks: an add the app can never take is retried, or its text reaches the log.
    fake_inbox.default_status = status

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-9a")) is InboxOutcome.NOT_SENT
    fake_clock.advance(timedelta(minutes=20))
    drainer.drain_due()

    assert len(fake_inbox.calls) == 1
    assert outbox_store.list_pending() == []
    assert any("WARNING" in record and "msg-9a" in record and str(status) in record for record in loguru_records)
    assert not any("Build finished" in record or "All 31 checks" in record for record in loguru_records)


def _message_sent_at(notification_id: str, sent_at: datetime) -> dict[str, object]:
    return add_body(notification_id, chat_id="chat-7", sent_at=sent_at)


def test_an_entry_72_hours_old_is_given_up_unsent_and_one_just_younger_is_sent(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    # A restored workspace's outbox, with entries made long before now.
    outbox_store.put(add_entry(_message_sent_at("msg-11a", TEST_NOON - timedelta(hours=72, seconds=1))))
    outbox_store.put(add_entry(_message_sent_at("msg-11b", TEST_NOON - timedelta(hours=71, minutes=59))))

    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-11b"]
    assert outbox_store.list_pending() == []


def test_an_add_ingested_72_hours_after_it_was_sent_is_not_sent_or_kept(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    body = _message_sent_at("msg-11c", TEST_NOON - timedelta(hours=72, seconds=1))

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.NOT_SENT

    assert fake_inbox.calls == []
    assert outbox_store.list_pending() == []


def test_beyond_2000_pending_entries_the_oldest_are_deleted_before_anything_is_sent(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    for idx in range(2001):
        outbox_store.put(
            add_entry(_message_sent_at(f"msg-12-{idx:04d}", TEST_NOON - timedelta(hours=1, seconds=2001 - idx)))
        )
    fake_inbox.default_status = None

    drainer.drain_due()

    remaining = [entry.entry_id for entry in outbox_store.list_pending()]
    assert len(remaining) == 2000
    assert remaining[0] == "msg-12-0001"
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-12-0001"]


def test_a_drop_box_request_is_ingested_and_sent_by_the_next_drain_and_its_file_deleted(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-14a"))

    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-14a"]
    assert list((outbox_store.root / "incoming").iterdir()) == []
    assert outbox_store.list_pending() == []


def test_a_malformed_drop_box_file_is_deleted_by_the_drain_with_a_warning_naming_it(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore, loguru_records: list[str]
) -> None:
    incoming = outbox_store.root / "incoming"
    incoming.mkdir(parents=True)
    (incoming / "00000000000000000003-torn.json").write_text('{"route": "/notifications", "bo')

    drainer.drain_due()

    assert list(incoming.iterdir()) == []
    assert fake_inbox.calls == []
    assert any("WARNING" in record and "00000000000000000003-torn.json" in record for record in loguru_records)


def test_a_drop_box_add_is_judged_by_when_it_was_sent_not_when_it_was_ingested(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    fake_inbox.default_status = 409
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-14b", datetime(2026, 12, 16, 11, 0, tzinfo=UTC)))
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-14c", TEST_NOON - timedelta(hours=72, seconds=1)))

    drainer.drain_due()

    assert [(entry.entry_id, entry.created_at) for entry in outbox_store.list_pending()] == [
        ("msg-14b", datetime(2026, 12, 16, 11, 0, tzinfo=UTC))
    ]
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-14b"]


_REFUSED_REQUESTS: Final[list[tuple[OutboxRoute, dict[str, object]]]] = [
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15a"), "notification_id": "../x"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15b"), "chat_id": "a/b"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15f"), "notification_id": "msg-15\udc80"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15c"), "chat_id": "chat-\ud800"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15d"), "sent_at": "2026-12-16T12:00:00"}),
    (OutboxRoute.NOTIFICATIONS, {key: value for key, value in _message("msg-15e").items() if key != "sent_at"}),
    (OutboxRoute.CHAT_READS, {"chat_id": "a/b", "looked_at": TEST_NOON.isoformat()}),
    (OutboxRoute.CHAT_READS, {"chat_id": "", "looked_at": TEST_NOON.isoformat()}),
    (OutboxRoute.CHAT_READS, {"chat_id": "chat-\udfff", "looked_at": TEST_NOON.isoformat()}),
    (OutboxRoute.CHAT_READS, {"chat_id": "chat-7", "looked_at": "noon"}),
]


@pytest.mark.parametrize(("route", "body"), _REFUSED_REQUESTS)
def test_a_request_with_an_unsafe_id_or_a_malformed_field_is_refused_over_the_socket_and_nothing_is_written(
    drainer: OutboxDrainer,
    fake_inbox: FakeInbox,
    outbox_store: OutboxStore,
    route: OutboxRoute,
    body: dict[str, object],
) -> None:
    with pytest.raises(InvalidOutboxRequestError):
        drainer.ingest(route, body)

    assert fake_inbox.calls == []
    assert not (outbox_store.root / "pending").exists() or list((outbox_store.root / "pending").iterdir()) == []
    assert not (outbox_store.root / "x.json").exists()


@pytest.mark.parametrize(("route", "body"), _REFUSED_REQUESTS)
def test_a_drop_box_request_with_an_unsafe_id_or_a_malformed_field_is_deleted_with_a_warning(
    drainer: OutboxDrainer,
    fake_inbox: FakeInbox,
    outbox_store: OutboxStore,
    workspace_root: Path,
    loguru_records: list[str],
    route: OutboxRoute,
    body: dict[str, object],
) -> None:
    drop_box_writer_for(workspace_root).deliver(route, body)

    drainer.drain_due()

    assert fake_inbox.calls == []
    assert list((outbox_store.root / "incoming").iterdir()) == []
    assert not (outbox_store.root / "pending").exists() or list((outbox_store.root / "pending").iterdir()) == []
    assert any("WARNING" in record and route.value in record for record in loguru_records)


def test_a_drop_box_add_holding_lone_surrogates_is_delivered_with_replacement_characters_and_the_drain_goes_on(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    # Breaks: the add is dropped as malformed, or reaches the store or the post, neither of which can encode it, so it
    # fails every drain pass until it is 72 hours old.
    writer = drop_box_writer_for(workspace_root)
    unencodable = {
        **_message("msg-15i"),
        "title": "R\udce9sum\udce9",
        "message": "Saved \ud800",
        "destination": {"kind": "chat", "chat\udfff": "v\udc80"},
    }
    writer.deliver(OutboxRoute.NOTIFICATIONS, unencodable)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-15j"))

    drainer.drain_due()

    assert [call.body for call in fake_inbox.calls] == [
        {
            **_message("msg-15i"),
            "title": "R\ufffdsum\ufffd",
            "message": "Saved \ufffd",
            "destination": {"kind": "chat", "chat\ufffd": "v\ufffd"},
        },
        _message("msg-15j"),
    ]
    assert outbox_store.list_pending() == []
    assert outbox_store.list_incoming() == []


@pytest.mark.parametrize(
    ("route", "body"),
    [
        pytest.param(OutboxRoute.NOTIFICATIONS, {**_message("msg-15k"), "title": float("nan")}, id="NaN as a title"),
        pytest.param(
            OutboxRoute.NOTIFICATIONS,
            {**_message("msg-15l"), "destination": {"page": [float("inf")]}},
            id="Infinity deep in a destination",
        ),
        pytest.param(
            OutboxRoute.CHAT_READS,
            {**_chat_read("chat-7", TEST_NOON), "weight": float("-inf")},
            id="-Infinity in a chat read",
        ),
    ],
)
def test_a_drop_box_request_holding_a_number_json_cannot_carry_is_deleted_unsent_and_the_drain_goes_on(
    drainer: OutboxDrainer,
    fake_inbox: FakeInbox,
    outbox_store: OutboxStore,
    workspace_root: Path,
    loguru_records: list[str],
    route: OutboxRoute,
    body: dict[str, object],
) -> None:
    # Breaks: the number reaches the inbox client, whose post raises on every pass, or is posted as null.
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(route, body)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-15m"))

    drainer.drain_due()

    assert [call.body for call in fake_inbox.calls] == [_message("msg-15m")]
    assert outbox_store.list_pending() == []
    assert outbox_store.list_incoming() == []
    assert any("WARNING" in record and route.value in record for record in loguru_records)


def test_an_add_nested_deeper_than_the_outbox_reads_is_refused_as_an_invalid_request(
    drainer: OutboxDrainer, fake_inbox: FakeInbox
) -> None:
    # Breaks: the walk that replaces surrogates raises RecursionError, which answers 500 and sends the request to the
    # drop box, where it fails every pass.
    nested: object = "deep"
    for _ in range(5000):
        nested = [nested]

    with pytest.raises(InvalidOutboxRequestError):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, {**_message("msg-15n"), "destination": nested})

    assert fake_inbox.calls == []


def test_an_add_with_no_chat_is_accepted_and_sent_with_its_empty_chat_id(
    drainer: OutboxDrainer, fake_inbox: FakeInbox
) -> None:
    body = add_body("msg-15h", chat_id="", sent_at=TEST_NOON)

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.ACCEPTED

    assert [call.body["chat_id"] for call in fake_inbox.calls] == [""]


def _drainer_over_a_full_disk(workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock) -> OutboxDrainer:
    return OutboxDrainer(
        store=UnwritableOutboxStore(root=workspace_root / OUTBOX_DIR), inbox=fake_inbox, clock=fake_clock.now
    )


def test_an_add_that_cannot_be_written_still_gets_its_one_attempt_and_the_failure_is_logged(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-16a")) is InboxOutcome.ACCEPTED

    assert fake_inbox.operations() == [_ADDS]
    assert any("WARNING" in record and "msg-16a" in record for record in loguru_records)


def test_an_add_that_cannot_be_written_and_is_not_taken_is_not_sent(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    fake_inbox.default_status = 409

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-16b")) is InboxOutcome.NOT_SENT

    fake_clock.advance(timedelta(minutes=1))
    drainer.drain_due()
    assert len(fake_inbox.calls) == 1


def _drop_box_files(workspace_root: Path) -> list[str]:
    return sorted(path.name for path in (workspace_root / OUTBOX_DIR / "incoming").iterdir())


@pytest.mark.parametrize(("status", "is_file_kept"), [(200, False), (422, False), (409, True), (None, True)])
def test_a_drop_box_request_that_cannot_be_written_gets_an_attempt_and_its_file_stays_until_taken_or_refused(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock, status: int | None, is_file_kept: bool
) -> None:
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16h"))
    written = _drop_box_files(workspace_root)
    fake_inbox.default_status = status

    drainer.drain_due()

    assert fake_inbox.operations() == [_ADDS]
    assert _drop_box_files(workspace_root) == (written if is_file_kept else [])


def test_a_drop_box_request_that_cannot_be_written_and_meets_no_inbox_is_discarded_and_never_tried_again(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    # Breaks: on a full disk, a drop box file the missing inbox can never take is tried for 72 hours, or is dropped
    # with nothing but a debug line.
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16o"))
    fake_inbox.default_status = 404

    drainer.drain_due()
    fake_clock.advance(timedelta(minutes=20))
    drainer.drain_due()

    assert fake_inbox.operations() == [_ADDS]
    assert _drop_box_files(workspace_root) == []
    assert any(record.startswith("INFO ") and "msg-16o" in record and "404" in record for record in loguru_records)


@pytest.mark.parametrize(
    ("route", "body", "operation"),
    [
        (OutboxRoute.NOTIFICATIONS, _message("msg-16i"), _ADDS),
        (OutboxRoute.CHAT_READS, _chat_read("chat-9", TEST_NOON), _CHAT_READS),
    ],
)
def test_a_drop_box_request_kept_after_a_failed_attempt_is_tried_again_on_its_schedule(
    workspace_root: Path,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    loguru_records: list[str],
    route: OutboxRoute,
    body: dict[str, object],
    operation: InboxOperation,
) -> None:
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    drop_box_writer_for(workspace_root).deliver(route, body)
    fake_inbox.default_status = 409
    drainer.drain_due()

    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=15)

    assert attempts == [(15, operation)]
    assert len(_drop_box_files(workspace_root)) == 1
    assert any("WARNING" in record and "drop box file is kept" in record for record in loguru_records)


def test_a_request_that_raises_during_the_drop_box_pass_leaves_no_later_file_in_flight(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16k"))
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16l"))
    fake_inbox.error_for_next_request = RuntimeError("the inbox client broke 80533")
    with pytest.raises(RuntimeError):
        drainer.drain_due()

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-16k", "msg-16k", "msg-16l"]
    assert _drop_box_files(workspace_root) == []


def test_a_drop_box_file_left_unwritten_is_queued_once_the_outbox_can_be_written(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    full_disk_drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16j"))
    fake_inbox.default_status = None
    full_disk_drainer.drain_due()

    # The service restarts with room on the disk, and the inbox app still down.
    OutboxDrainer(
        store=outbox_store,
        inbox=fake_inbox,
        clock=fake_clock.now,
    ).drain_due()

    assert _drop_box_files(workspace_root) == []
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-16j"]


def test_a_new_drainer_sends_every_entry_a_previous_one_left_on_its_first_drain(
    workspace_root: Path, outbox_store: OutboxStore, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    def new_drainer() -> OutboxDrainer:
        return OutboxDrainer(
            store=OutboxStore(root=outbox_store.root),
            inbox=fake_inbox,
            clock=fake_clock.now,
        )

    fake_inbox.default_status = 409
    stopped = new_drainer()
    stopped.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-17a"))
    stopped.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-8", TEST_NOON))
    fake_inbox.default_status = 200

    # Retry state is in memory, so after a restart both are due at once, a second after they failed.
    fake_clock.advance(timedelta(seconds=1))
    new_drainer().drain_due()

    assert fake_inbox.operations()[2:] == [_ADDS, _CHAT_READS]
    assert outbox_store.list_pending() == []


def _drain_each_second_until(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, until_seconds: int
) -> list[tuple[int, InboxOperation]]:
    """Drain once a second up to ``until_seconds`` past noon, answering each request it made as the seconds past
    noon its pass started at and its operation."""
    attempts: list[tuple[int, InboxOperation]] = []
    while fake_clock.now() < TEST_NOON + timedelta(seconds=until_seconds):
        fake_clock.advance(timedelta(seconds=1))
        before = len(fake_inbox.calls)
        seconds = int((fake_clock.now() - TEST_NOON).total_seconds())
        drainer.drain_due()
        attempts.extend((seconds, operation) for operation in fake_inbox.operations()[before:])
    return attempts


def test_an_entry_that_keeps_failing_is_tried_on_the_backoff_schedule_then_every_15_minutes(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    fake_inbox.default_status = 409
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-3c"))

    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=525 + 2 * 900)

    # +15 s, +45 s, +1 min 45 s, +3 min 45 s, +8 min 45 s, then 15 minutes apart.
    assert [seconds for seconds, _operation in attempts] == [15, 45, 105, 225, 525, 525 + 900, 525 + 2 * 900]


def test_a_429_holds_every_add_for_15_minutes_but_not_a_chat_read(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    fake_inbox.default_status = 409
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4d"))
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4e"))
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 58, tzinfo=UTC)))
    fake_inbox.default_status = 429
    fake_inbox.status_by_operation = {InboxOperation.CHAT_READS: 200}
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4f")) is InboxOutcome.QUEUED
    fake_inbox.default_status = 200

    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=15 * 60)

    # The chat read is due again 15 seconds after it failed; the adds wait out the 429's 15 minutes.
    assert attempts == [(15, _CHAT_READS), (900, _ADDS), (900, _ADDS), (900, _ADDS)]


def test_a_429_to_a_chat_read_retries_it_on_its_own_backoff_and_holds_no_add(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    # Breaks: a 429 the contract says a chat read never gets holds every add for 15 minutes.
    fake_inbox.default_status = 409
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4g"))
    fake_inbox.status_by_operation = {InboxOperation.CHAT_READS: 429}
    assert drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON)) is InboxOutcome.QUEUED
    fake_inbox.default_status = 200

    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=45)

    # The add is due again 15 seconds after its 409; the chat read 15 seconds after its 429, and again 30 seconds on.
    assert attempts == [(15, _ADDS), (15, _CHAT_READS), (45, _CHAT_READS)]


def test_an_unreachable_inbox_app_ends_the_pass_and_holds_the_whole_outbox_on_the_backoff_schedule(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    for idx in range(50):
        outbox_store.put(add_entry(_message(f"msg-5{idx:02d}")))
    # Each request times out after the 5 seconds the service gives it.
    fake_inbox.default_status = None
    fake_inbox.clock = fake_clock
    fake_inbox.seconds_per_request = 5.0

    drainer.drain_due()
    assert len(fake_inbox.calls) == 1
    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=120)

    # The first pass ended at 12:00:05, so the next is 15 seconds after that, at 12:00:20 (ending at 12:00:25); then
    # 30 seconds on, at 12:00:55 (ending at 12:01:00); then a minute on, at 12:02:00. One request each.
    assert attempts == [(20, _ADDS), (55, _ADDS), (120, _ADDS)]
    assert len(outbox_store.list_pending()) == 50


@pytest.mark.parametrize("status", [500, 503])
def test_a_failing_inbox_app_gets_one_request_a_pass_on_the_backoff_schedule(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore, status: int
) -> None:
    # Breaks: an app answering 5xx gets one request for every due entry on every pass.
    for idx in range(5):
        outbox_store.put(add_entry(_message(f"msg-5f{idx}")))
    fake_inbox.default_status = status

    drainer.drain_due()
    assert len(fake_inbox.calls) == 1
    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=45)

    # Held 15 seconds after the first pass, then 30 more.
    assert attempts == [(15, _ADDS), (45, _ADDS)]
    assert len(outbox_store.list_pending()) == 5


def test_an_entry_the_inbox_app_answers_500_waits_its_own_backoff_after_the_hold_so_the_next_entry_is_delivered(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    # Breaks: an entry the app always answers 5xx is first in every pass once the hold ends, so no entry behind it
    # is ever sent until they all age out.
    outbox_store.put(add_entry(_message_sent_at("msg-5j", TEST_NOON - timedelta(minutes=2))))
    outbox_store.put(add_entry(_message_sent_at("msg-5k", TEST_NOON - timedelta(minutes=1))))
    fake_inbox.status_by_notification_id = {"msg-5j": 500}

    drainer.drain_due()
    attempts = _drain_each_second_until(drainer, fake_inbox, fake_clock, until_seconds=75)

    # msg-5j fails at 0 s: the outbox is held until 15 s, and msg-5j waits its own 15 s after that, until 30 s. So
    # msg-5k goes at 15 s. msg-5j fails again at 30 s: held until 45 s, then its second wait of 30 s, until 75 s.
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["msg-5j", "msg-5k", "msg-5j", "msg-5j"]
    assert [seconds for seconds, _operation in attempts] == [15, 30, 75]
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-5j"]


def test_a_failing_inbox_app_is_logged_with_its_status_not_as_one_that_cannot_be_reached(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, loguru_records: list[str]
) -> None:
    # Breaks: an app whose disk is full looks in the log like one that is down.
    fake_inbox.default_status = 507

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-5g")) is InboxOutcome.QUEUED

    assert any("507" in record and "msg-5g" in record for record in loguru_records)
    assert not any("Failed to reach" in record for record in loguru_records)


def test_an_ingest_while_the_inbox_app_is_held_as_unreachable_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    fake_inbox.default_status = None
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6a"))
    fake_inbox.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6b")) is InboxOutcome.QUEUED
    assert drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON)) is InboxOutcome.QUEUED

    assert len(fake_inbox.calls) == 1
    assert len(outbox_store.list_pending()) == 3


def test_an_add_ingested_during_a_429_hold_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    fake_inbox.default_status = 429
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6c"))
    fake_inbox.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6d")) is InboxOutcome.QUEUED

    assert len(fake_inbox.calls) == 1
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-6c", "msg-6d"]


def test_an_add_ingested_while_the_drainer_is_sending_it_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    outbox_store.put(add_entry(_message("msg-7a")))
    fake_inbox.held_operation = InboxOperation.ENTRIES
    draining = threading.Thread(target=drainer.drain_due)
    draining.start()
    assert fake_inbox.wait_for_held_request()

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7a")) is InboxOutcome.QUEUED
    assert len(fake_inbox.calls) == 1

    fake_inbox.release()
    draining.join(timeout=5)
    assert outbox_store.list_pending() == []


def test_a_chat_read_another_request_delivered_during_a_pass_is_not_sent_again_by_that_pass(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    outbox_store.put(
        add_entry(
            add_body(
                "msg-7b",
                chat_id="chat-7",
                sent_at=datetime(2026, 12, 16, 11, 0, tzinfo=UTC),
            )
        )
    )
    outbox_store.put(
        chat_read_entry(_chat_read("chat-7", datetime(2026, 12, 16, 11, 30, tzinfo=UTC)), new_chat_read_entry_id())
    )
    fake_inbox.held_operation = InboxOperation.ENTRIES
    draining = threading.Thread(target=drainer.drain_due)
    draining.start()
    assert fake_inbox.wait_for_held_request()

    # While the pass holds the add, a later look at the chat carries the earlier one with it.
    assert (
        drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 45, tzinfo=UTC)))
        is InboxOutcome.ACCEPTED
    )
    fake_inbox.release()
    draining.join(timeout=5)

    assert fake_inbox.operations() == [_ADDS, _CHAT_READS]
    assert outbox_store.list_pending() == []


def test_a_request_that_raises_leaves_no_entry_in_flight_so_the_next_drain_sends_it(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    fake_inbox.error_for_next_request = RuntimeError("the inbox client broke 2291")
    with pytest.raises(RuntimeError):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7e"))

    drainer.drain_due()

    assert fake_inbox.operations() == [_ADDS, _ADDS]
    assert outbox_store.list_pending() == []


def test_an_attempt_that_raises_before_its_request_leaves_no_entry_in_flight_so_the_next_drain_sends_it(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    store = ListingFailingOutboxStore(root=workspace_root / OUTBOX_DIR)
    drainer = OutboxDrainer(store=store, inbox=fake_inbox, clock=fake_clock.now)
    # A chat read's attempt lists the outbox for the chat's other reads, after the entry is written and reserved.
    store.fail_next_listing()
    with pytest.raises(OutboxStoreError):
        drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON))
    assert fake_inbox.calls == []
    assert len(store.list_pending()) == 1

    drainer.drain_due()

    assert fake_inbox.operations() == [_CHAT_READS]
    assert store.list_pending() == []


def test_the_same_unwritten_add_ingested_by_two_requests_at_once_is_sent_once_and_free_again_after(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    # On a full disk nothing holds the add but the request carrying it, so only its reservation keeps a second
    # request from sending it too.
    drainer = _drainer_over_a_full_disk(workspace_root, fake_inbox, fake_clock)
    fake_inbox.held_operation = InboxOperation.ENTRIES
    first_outcomes: list[InboxOutcome] = []
    first = threading.Thread(
        target=lambda: first_outcomes.append(drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")))
    )
    first.start()
    assert fake_inbox.wait_for_held_request()

    # The second request ends while the first still sends, and its end must not free what the first holds.
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.QUEUED
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.QUEUED
    assert len(fake_inbox.calls) == 1
    fake_inbox.release()
    first.join(timeout=5)
    assert first_outcomes == [InboxOutcome.ACCEPTED]

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.ACCEPTED
    assert fake_inbox.operations() == [_ADDS, _ADDS]


def test_the_same_add_ingested_again_while_it_waits_keeps_one_file_and_sends_nothing(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore
) -> None:
    fake_inbox.default_status = 409
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6e"))
    fake_inbox.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6e")) is InboxOutcome.QUEUED

    assert len(fake_inbox.calls) == 1
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-6e"]


def _drainer_over_the_inbox_app(
    outbox_store: OutboxStore, fake_clock: FakeClock, resolver: StandInResolver, transport: httpx.BaseTransport
) -> OutboxDrainer:
    """The service's drainer with its real inbox client, started now on the test's clock."""
    inbox = HttpInboxClient(
        resolve_url=resolver.resolve,
        transport=transport,
        monotonic=fake_clock.monotonic,
        started_at=fake_clock.monotonic(),
    )
    return OutboxDrainer(store=outbox_store, inbox=inbox, clock=fake_clock.now)


def test_an_add_sent_before_the_inbox_app_has_registered_is_queued_and_delivered_once_it_is_found(
    outbox_store: OutboxStore, fake_clock: FakeClock
) -> None:
    # Breaks: a send made while the workspace boots is delivered desktop-only, since the app was not yet listed.
    posted: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        posted.append(json.loads(request.content)["notification_id"])
        return httpx.Response(200, json={"is_new": True, "is_viewed": False})

    resolver = StandInResolver(error=AppNotRegisteredError("no app named 'inbox'"))
    drainer = _drainer_over_the_inbox_app(outbox_store, fake_clock, resolver, httpx.MockTransport(answer))
    fake_clock.advance(timedelta(minutes=1))

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-19a", fake_clock.now())) is (
        InboxOutcome.QUEUED
    )
    assert posted == []

    resolver.error = None
    fake_clock.advance(timedelta(seconds=15))
    drainer.drain_due()

    assert posted == ["msg-19a"]
    assert outbox_store.list_pending() == []


@pytest.mark.parametrize(
    ("no_inbox_answer", "reason"),
    [
        pytest.param(
            httpx.Response(404, json={"detail": "no such route", "code": "NOT_FOUND"}), "answered 404", id="404"
        ),
        pytest.param(
            httpx.Response(403, json={"detail": "inside the workspace only", "code": "IN_WORKSPACE_ONLY"}),
            "answered 403",
            id="403 IN_WORKSPACE_ONLY",
        ),
        pytest.param(None, "no app named inbox is registered", id="no app registered"),
    ],
)
def test_a_queued_entry_deleted_for_want_of_an_inbox_is_logged_at_info_with_its_id_and_the_reason(
    outbox_store: OutboxStore,
    fake_clock: FakeClock,
    loguru_records: list[str],
    no_inbox_answer: httpx.Response | None,
    reason: str,
) -> None:
    # Breaks: queued inbox copies vanish with only a debug line, so nobody can tell why the inbox missed them.
    is_app_down = True

    def answer(request: httpx.Request) -> httpx.Response:
        if is_app_down:
            raise httpx.ConnectError("Connection refused", request=request)
        assert no_inbox_answer is not None
        return no_inbox_answer

    resolver = StandInResolver()
    drainer = _drainer_over_the_inbox_app(outbox_store, fake_clock, resolver, httpx.MockTransport(answer))
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-19c", fake_clock.now())) is (
        InboxOutcome.QUEUED
    )
    is_app_down = False
    if no_inbox_answer is None:
        resolver.error = AppNotRegisteredError("no app named 'inbox'")
    # Past the boot grace, so a missing app is no inbox.
    fake_clock.advance(timedelta(minutes=6))

    drainer.drain_due()

    assert outbox_store.list_pending() == []
    assert any(record.startswith("INFO ") and "msg-19c" in record and reason in record for record in loguru_records)


def test_an_add_whose_app_is_slow_to_find_and_never_answers_is_answered_queued_within_7_seconds(
    socket_path: Path, outbox_store: OutboxStore, fake_clock: FakeClock
) -> None:
    # Breaks: the attempt outlasts the 8 s the library waits, so the library writes the add to the drop box too and
    # reports a copy the app may have taken as queued.
    def never_answering(request: httpx.Request) -> httpx.Response:
        fake_clock.advance(timedelta(seconds=request.extensions["timeout"]["read"]))
        raise httpx.ReadTimeout("timed out", request=request)

    resolver = StandInResolver(clock=fake_clock, seconds_per_call=5.0)
    drainer = _drainer_over_the_inbox_app(outbox_store, fake_clock, resolver, httpx.MockTransport(never_answering))
    body = json.dumps(_message_sent_at("msg-19b", fake_clock.now())).encode("utf-8")
    requested_at = fake_clock.now()

    with served_on_a_thread(build_server(socket_path, drainer)):
        answer = post_to_outbox_socket(socket_path, "/notifications", body)

    assert (answer.status, json.loads(answer.body)) == (200, {"inbox": "queued"})
    assert fake_clock.now() - requested_at <= timedelta(seconds=7)
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-19b"]


def test_an_add_carrying_members_the_contract_does_not_name_is_posted_with_its_seven_members_only(
    drainer: OutboxDrainer, fake_inbox: FakeInbox
) -> None:
    # Breaks: a script writing the socket directly sends the inbox app members its contract does not name.
    body = {**_message("msg-20a"), "kind": "agent_message", "priority": "high"}

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.ACCEPTED

    assert [call.body for call in fake_inbox.calls] == [_message("msg-20a")]
    assert set(fake_inbox.calls[0].body) == {
        "notification_id",
        "chat_id",
        "title",
        "message",
        "destination",
        "sent_at",
        "is_watched",
    }


def test_a_chat_read_carrying_members_the_contract_does_not_name_is_posted_with_its_two_members_only(
    drainer: OutboxDrainer, fake_inbox: FakeInbox
) -> None:
    # Breaks: a script writing the socket directly sends the inbox app members its contract does not name, which can
    # have the app refuse the chat's reads.
    read = _chat_read("chat-7", datetime(2026, 12, 16, 11, 59, 30, tzinfo=UTC))
    body = {**read, "padding": "x" * 300_000}

    assert drainer.ingest(OutboxRoute.CHAT_READS, body) is InboxOutcome.ACCEPTED

    assert [call.body for call in fake_inbox.calls] == [read]


def test_a_drop_box_add_without_a_title_is_posted_with_the_members_it_has_and_the_drain_goes_on(
    drainer: OutboxDrainer, fake_inbox: FakeInbox, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    # Breaks: one drop box file whose add leaves out a member fails every drain pass and every later ingest.
    writer = drop_box_writer_for(workspace_root)
    untitled = _message("msg-21a")
    del untitled["title"]
    writer.deliver(OutboxRoute.NOTIFICATIONS, untitled)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-21b"))

    drainer.drain_due()

    assert [call.body for call in fake_inbox.calls] == [untitled, _message("msg-21b")]
    assert outbox_store.list_pending() == []
    assert outbox_store.list_incoming() == []


def test_an_ingests_attempt_is_given_what_is_left_of_6_seconds_after_the_time_spent_before_it(
    workspace_root: Path, fake_inbox: FakeInbox, fake_clock: FakeClock
) -> None:
    # Breaks: time spent before the attempt is not counted, so a slow drop box and a slow app together outlast the
    # 8 seconds the library waits.
    store = SlowDropBoxOutboxStore(root=workspace_root / OUTBOX_DIR, clock=fake_clock, seconds_per_listing=2.0)
    drainer = OutboxDrainer(store=store, inbox=fake_inbox, clock=fake_clock.now)

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-22a")) is InboxOutcome.ACCEPTED

    # 6 seconds from the request's arrival, 2 of them spent listing the drop box.
    assert [call.deadline_seconds for call in fake_inbox.calls] == [4.0]


def test_an_ingest_admits_a_waiting_drop_box_request_without_attempting_it_and_answers_within_6_seconds(
    workspace_root: Path, fake_clock: FakeClock
) -> None:
    # Breaks: an ingest first attempts each drop box request a full disk left unwritten, each with a drain's
    # deadline, so the socket's answer outlasts the 8 seconds the library waits.
    posted: list[str] = []

    def never_answering(request: httpx.Request) -> httpx.Response:
        posted.append(json.loads(request.content)["notification_id"])
        fake_clock.advance(timedelta(seconds=request.extensions["timeout"]["read"]))
        raise httpx.ReadTimeout("timed out", request=request)

    # Each read of the shell's inventory takes 4 seconds.
    resolver = StandInResolver(clock=fake_clock, seconds_per_call=4.0)
    store = UnwritableOutboxStore(root=workspace_root / OUTBOX_DIR)
    drainer = _drainer_over_the_inbox_app(store, fake_clock, resolver, httpx.MockTransport(never_answering))
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-23a"))
    assert len(_drop_box_files(workspace_root)) == 1
    requested_at = fake_clock.now()

    outcome = drainer.ingest(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-23b", fake_clock.now()))

    # 4 seconds finding the app, then what is left of 6, which is 2.
    assert fake_clock.now() - requested_at == timedelta(seconds=6)
    assert posted == ["msg-23b"]
    assert outcome is InboxOutcome.NOT_SENT
    assert len(_drop_box_files(workspace_root)) == 1
