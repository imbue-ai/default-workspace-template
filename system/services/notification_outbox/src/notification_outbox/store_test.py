from datetime import UTC
from datetime import datetime
from pathlib import Path

import pytest

from notification_outbox.errors import OutboxStoreError
from notification_outbox.store import EntryKind
from notification_outbox.store import IncomingRequest
from notification_outbox.store import OutboxStore
from notification_outbox.store import PendingEntry
from notification_outbox.testing import drop_box_writer_for
from notification_sender.outbox_client import OutboxRoute

_NOON = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)


def _entry(entry_id: str, created_at: datetime) -> PendingEntry:
    return PendingEntry(
        entry_id=entry_id,
        kind=EntryKind.ADD,
        created_at=created_at,
        body={"notification_id": entry_id, "title": "Build finished", "destination": None},
    )


def test_put_entries_are_listed_oldest_created_first_whatever_the_order_they_were_put_in(
    outbox_store: OutboxStore,
) -> None:
    newer = _entry("msg-b7", datetime(2026, 12, 16, 11, 30, tzinfo=UTC))
    older = _entry("msg-c3", datetime(2026, 12, 16, 9, 15, tzinfo=UTC))
    outbox_store.put(newer)
    outbox_store.put(older)

    assert outbox_store.list_pending() == [older, newer]
    assert sorted(path.name for path in (outbox_store.root / "pending").iterdir()) == ["msg-b7.json", "msg-c3.json"]


def test_remove_deletes_only_the_named_entry_and_a_missing_one_is_no_error(outbox_store: OutboxStore) -> None:
    kept = _entry("msg-d1", _NOON)
    outbox_store.put(kept)
    outbox_store.put(_entry("msg-e2", _NOON))

    outbox_store.remove("msg-e2")
    outbox_store.remove("msg-never-put")

    assert outbox_store.list_pending() == [kept]


def test_a_pending_file_that_holds_no_entry_is_deleted_with_a_warning_naming_it(
    outbox_store: OutboxStore, loguru_records: list[str]
) -> None:
    kept = _entry("msg-f4", _NOON)
    outbox_store.put(kept)
    garbled = outbox_store.root / "pending" / "msg-garbled.json"
    garbled.write_text("{not json")
    # A file named for another entry than the one it holds is not trusted either.
    misfiled = outbox_store.root / "pending" / "msg-misfiled.json"
    misfiled.write_text(_entry("msg-other", _NOON).model_dump_json())

    assert outbox_store.list_pending() == [kept]
    assert not garbled.exists()
    assert not misfiled.exists()
    assert any("WARNING" in record and "msg-garbled.json" in record for record in loguru_records)


@pytest.mark.parametrize("entry_id", ["../x", "a/b", ".hidden", ""])
def test_an_entry_id_that_is_no_plain_file_name_is_never_written(outbox_store: OutboxStore, entry_id: str) -> None:
    with pytest.raises(OutboxStoreError):
        outbox_store.put(_entry(entry_id, _NOON))

    assert not (outbox_store.root / "x.json").exists()
    assert outbox_store.list_pending() == []


def test_a_write_that_fails_raises_the_store_error_and_leaves_no_partial_file(outbox_store: OutboxStore) -> None:
    # A directory where the entry's file belongs fails the write after the scratch file is written.
    (outbox_store.root / "pending" / "msg-g5.json").mkdir(parents=True)
    (outbox_store.root / "pending" / "msg-g5.json" / "occupant").write_text("")

    with pytest.raises(OutboxStoreError):
        outbox_store.put(_entry("msg-g5", _NOON))

    assert sorted(path.name for path in (outbox_store.root / "pending").iterdir()) == ["msg-g5.json"]


def test_list_incoming_answers_the_drop_box_in_the_order_it_was_written_and_leaves_its_files(
    outbox_store: OutboxStore, tmp_path: Path
) -> None:
    drop_box_writer = drop_box_writer_for(tmp_path)
    drop_box_writer.deliver(OutboxRoute.NOTIFICATIONS, {"notification_id": "req-1"})
    drop_box_writer.deliver(OutboxRoute.SETTLED, {"notification_ids": ["req-1"]})
    drop_box_writer.deliver(OutboxRoute.CHAT_READS, {"chat_id": "chat-9"})
    file_names = sorted(path.name for path in (outbox_store.root / "incoming").iterdir())

    listed = outbox_store.list_incoming()

    assert listed == [
        IncomingRequest(file_name=file_names[0], route=OutboxRoute.NOTIFICATIONS, body={"notification_id": "req-1"}),
        IncomingRequest(file_name=file_names[1], route=OutboxRoute.SETTLED, body={"notification_ids": ["req-1"]}),
        IncomingRequest(file_name=file_names[2], route=OutboxRoute.CHAT_READS, body={"chat_id": "chat-9"}),
    ]
    assert outbox_store.list_incoming() == listed


def test_discard_incoming_deletes_only_the_named_drop_box_file(outbox_store: OutboxStore, tmp_path: Path) -> None:
    drop_box_writer = drop_box_writer_for(tmp_path)
    drop_box_writer.deliver(OutboxRoute.NOTIFICATIONS, {"notification_id": "req-2"})
    drop_box_writer.deliver(OutboxRoute.NOTIFICATIONS, {"notification_id": "req-3"})
    first, second = outbox_store.list_incoming()

    outbox_store.discard_incoming(first.file_name)
    outbox_store.discard_incoming(first.file_name)

    assert outbox_store.list_incoming() == [second]


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        '{"route": "/elsewhere", "body": {}}',
        '{"route": "/notifications", "body": ["not", "an", "object"]}',
        '["/notifications", {}]',
        pytest.param(
            '{"route": "/notifications", "body": {"title": ' + "[" * 100_000 + "]" * 100_000 + "}}",
            id="nested beyond the parser's depth",
        ),
    ],
)
def test_a_drop_box_file_that_holds_no_request_is_deleted_with_a_warning_naming_it(
    outbox_store: OutboxStore, loguru_records: list[str], text: str
) -> None:
    incoming = outbox_store.root / "incoming"
    incoming.mkdir(parents=True)
    malformed = incoming / "00000000000000000001-bad.json"
    malformed.write_text(text)

    assert outbox_store.list_incoming() == []
    assert not malformed.exists()
    assert any("WARNING" in record and "00000000000000000001-bad.json" in record for record in loguru_records)


def test_a_drop_box_file_still_being_written_is_left_for_its_writer(outbox_store: OutboxStore) -> None:
    incoming = outbox_store.root / "incoming"
    incoming.mkdir(parents=True)
    partial = incoming / "00000000000000000002-c0ffee.partial"
    partial.write_text('{"route": "/notifications"')

    assert outbox_store.list_incoming() == []
    assert partial.exists()


def test_the_ledger_reads_back_what_was_written_and_is_empty_before_any_write(outbox_store: OutboxStore) -> None:
    assert outbox_store.read_ledger() == {}
    ledger = {"req-a1": _NOON, "req-b2": datetime(2026, 11, 20, 8, 30, 15, 250000, tzinfo=UTC)}

    outbox_store.write_ledger(ledger)

    assert outbox_store.read_ledger() == ledger
    assert (outbox_store.root / "permission_requests.json").exists()


@pytest.mark.parametrize(
    "text", ["{not json", '["req-a1"]', '{"req-a1": "yesterday"}', '{"req-a1": "2026-12-16T12:00:00"}']
)
def test_a_ledger_that_cannot_be_read_as_one_reads_as_empty_with_a_warning(
    outbox_store: OutboxStore, loguru_records: list[str], text: str
) -> None:
    outbox_store.root.mkdir(parents=True)
    (outbox_store.root / "permission_requests.json").write_text(text)

    assert outbox_store.read_ledger() == {}
    assert any("WARNING" in record and "permission_requests.json" in record for record in loguru_records)


def test_a_write_where_the_outbox_cannot_be_made_raises_the_store_error(outbox_store: OutboxStore) -> None:
    # A file where the pending directory belongs fails every write, as a full disk would.
    outbox_store.root.mkdir(parents=True)
    (outbox_store.root / "pending").write_text("")

    with pytest.raises(OutboxStoreError):
        outbox_store.put(_entry("msg-h6", _NOON))
