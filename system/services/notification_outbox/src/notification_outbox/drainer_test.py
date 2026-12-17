import threading
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final

import httpx
import pytest

from notification_outbox.drainer import OutboxDrainer
from notification_outbox.errors import InvalidOutboxRequestError
from notification_outbox.errors import OutboxStoreError
from notification_outbox.outbox_requests import add_entry
from notification_outbox.outbox_requests import chat_read_entry
from notification_outbox.outbox_requests import new_chat_read_entry_id
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeConnector
from notification_outbox.testing import FillingOutboxStore
from notification_outbox.testing import ListingFailingOutboxStore
from notification_outbox.testing import RecordedConnectorCall
from notification_outbox.testing import TEST_NOON
from notification_outbox.testing import TEST_RELAY_TOKEN
from notification_outbox.testing import UnwritableOutboxStore
from notification_outbox.testing import add_body
from notification_outbox.testing import drop_box_writer_for
from notification_outbox.testing import write_share_env
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OUTBOX_DIR
from notification_sender.outbox_client import OutboxRoute
from notification_sender.sender import NotificationKind
from share_gateway.materials import MATERIALS_FILE

_ADDS = "/workspace-notifications"
_CHAT_READS = "/workspace-notifications/chat-read"


def _message(notification_id: str) -> dict[str, object]:
    return add_body(notification_id, kind=NotificationKind.AGENT_MESSAGE, chat_id="chat-7", sent_at=TEST_NOON)


def _permission_request(request_id: str) -> dict[str, object]:
    return add_body(request_id, kind=NotificationKind.PERMISSION_REQUEST, chat_id="chat-7", sent_at=TEST_NOON)


def _settled(*request_ids: str) -> dict[str, object]:
    return {"notification_ids": list(request_ids), "reported_at": TEST_NOON.isoformat()}


def _chat_read(chat_id: str, looked_at: datetime) -> dict[str, object]:
    return {"chat_id": chat_id, "looked_at": looked_at.isoformat()}


def test_an_add_the_connector_takes_is_accepted_sent_unchanged_and_not_kept(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    body = _message("msg-1a")

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.ACCEPTED

    assert fake_connector.calls == [RecordedConnectorCall(path=_ADDS, body=body, relay_token=TEST_RELAY_TOKEN)]
    assert outbox_store.list_pending() == []


def test_an_add_the_connector_answers_503_to_is_queued_and_tried_again_15_seconds_later(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = 503

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-2b")) is InboxOutcome.QUEUED
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-2b"]
    assert len(fake_connector.calls) == 1

    fake_clock.advance(timedelta(seconds=14))
    drainer.drain_due()
    assert len(fake_connector.calls) == 1

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()
    assert fake_connector.paths() == [_ADDS, _ADDS]


def test_a_chat_read_is_posted_to_the_chat_read_route_unchanged(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    body = _chat_read("chat-7", datetime(2026, 12, 16, 11, 59, 30, tzinfo=UTC))

    assert drainer.ingest(OutboxRoute.CHAT_READS, body) is InboxOutcome.ACCEPTED

    assert fake_connector.calls == [RecordedConnectorCall(path=_CHAT_READS, body=body, relay_token=TEST_RELAY_TOKEN)]
    assert outbox_store.list_pending() == []


def test_chat_reads_queued_for_one_chat_are_sent_as_one_with_the_latest_look_and_all_deleted(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 0, tzinfo=UTC)))
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 5, tzinfo=UTC)))
    assert len(outbox_store.list_pending()) == 2
    calls_while_down = len(fake_connector.calls)

    fake_connector.default_status = 200
    fake_clock.advance(timedelta(minutes=1))
    drainer.drain_due()

    assert fake_connector.calls[calls_while_down:] == [
        RecordedConnectorCall(
            path=_CHAT_READS,
            body=_chat_read("chat-7", datetime(2026, 12, 16, 11, 5, tzinfo=UTC)),
            relay_token=TEST_RELAY_TOKEN,
        )
    ]
    assert outbox_store.list_pending() == []


def test_a_permission_request_added_again_after_the_connector_took_it_answers_accepted_with_no_request(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-8a")) is InboxOutcome.ACCEPTED

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-8a")) is InboxOutcome.ACCEPTED

    assert fake_connector.paths() == [_ADDS]
    assert list(outbox_store.read_ledger()) == ["req-8a"]


def test_settling_a_delivered_permission_request_views_it_once_and_forgets_it_after_the_200(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-8b"))

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-8b")) is InboxOutcome.ACCEPTED

    assert fake_connector.calls[1:] == [
        RecordedConnectorCall(path=f"{_ADDS}/req-8b/viewed", body={}, relay_token=TEST_RELAY_TOKEN)
    ]
    assert outbox_store.read_ledger() == {}
    assert outbox_store.list_pending() == []
    # Settled again, as the chat app reports its backlog on every start, it sends nothing.
    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-8b")) is InboxOutcome.NOT_SENT
    assert len(fake_connector.calls) == 2


def test_a_report_settling_several_requests_tries_each_view_until_one_fails_and_queues_the_rest(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    for request_id in ("req-8d", "req-8e", "req-8f"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))
    fake_connector.status_by_path_part = {"/req-8e/viewed": 503}

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-8d", "req-8e", "req-8f")) is InboxOutcome.QUEUED

    assert fake_connector.paths()[3:] == [f"{_ADDS}/req-8d/viewed", f"{_ADDS}/req-8e/viewed"]
    assert sorted(entry.entry_id for entry in outbox_store.list_pending()) == ["viewed-req-8e", "viewed-req-8f"]
    assert sorted(outbox_store.read_ledger()) == ["req-8e", "req-8f"]

    # The views left queued wait for the drain, which sends both once the failed one is due again.
    fake_connector.status_by_path_part = {}
    fake_clock.advance(timedelta(seconds=15))
    drainer.drain_due()

    assert sorted(fake_connector.paths()[5:]) == [f"{_ADDS}/req-8e/viewed", f"{_ADDS}/req-8f/viewed"]
    assert outbox_store.read_ledger() == {}
    assert outbox_store.list_pending() == []


def test_a_report_settling_several_requests_is_accepted_when_every_view_is(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    for request_id in ("req-8g", "req-8h", "req-8i"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-8g", "req-8h", "req-8i")) is InboxOutcome.ACCEPTED

    assert fake_connector.paths()[3:] == [
        f"{_ADDS}/{request_id}/viewed" for request_id in ("req-8g", "req-8h", "req-8i")
    ]
    assert outbox_store.read_ledger() == {}


def test_a_drain_during_an_ingest_neither_sends_what_the_ingest_will_try_nor_lets_the_ingest_send_it_twice(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    for request_id in ("req-8j", "req-8k"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))
    fake_connector.held_path = f"{_ADDS}/req-8j/viewed"
    settled_outcomes: list[InboxOutcome] = []
    settling = threading.Thread(
        target=lambda: settled_outcomes.append(drainer.ingest(OutboxRoute.SETTLED, _settled("req-8j", "req-8k")))
    )
    settling.start()
    assert fake_connector.wait_for_held_request()

    # While the ingest's first view is in flight, a drain pass runs to completion.
    drainer.drain_due()
    fake_connector.release()
    settling.join(timeout=5)

    assert fake_connector.paths()[2:] == [f"{_ADDS}/req-8j/viewed", f"{_ADDS}/req-8k/viewed"]
    assert settled_outcomes == [InboxOutcome.ACCEPTED]
    assert outbox_store.list_pending() == []


def test_settling_a_request_the_outbox_never_queued_sends_and_queues_nothing(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-never-filed")) is InboxOutcome.NOT_SENT

    assert fake_connector.calls == []
    assert outbox_store.list_pending() == []


def test_settling_a_request_whose_add_still_waits_queues_its_view_too_and_both_are_sent(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-8c"))

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-8c")) is InboxOutcome.QUEUED
    assert sorted(entry.entry_id for entry in outbox_store.list_pending()) == ["req-8c", "viewed-req-8c"]

    fake_connector.default_status = 200
    fake_clock.advance(timedelta(seconds=15))
    drainer.drain_due()

    assert fake_connector.paths()[2:] == [_ADDS, f"{_ADDS}/req-8c/viewed"]
    assert outbox_store.list_pending() == []
    assert outbox_store.read_ledger() == {}


def test_an_add_the_connector_refuses_is_deleted_after_one_request_and_logged_by_id_and_status_only(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    loguru_records: list[str],
) -> None:
    fake_connector.default_status = 422

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-9a")) is InboxOutcome.NOT_SENT
    fake_clock.advance(timedelta(minutes=20))
    drainer.drain_due()

    assert len(fake_connector.calls) == 1
    assert outbox_store.list_pending() == []
    assert any("msg-9a" in record and "422" in record for record in loguru_records)
    assert not any("Build finished" in record or "All 31 checks" in record for record in loguru_records)
    assert not any(TEST_RELAY_TOKEN in record for record in loguru_records)


def test_with_web_access_off_nothing_is_sent_or_queued(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    (workspace_root / MATERIALS_FILE).unlink()

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-10a")) is InboxOutcome.NOT_SENT
    assert drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON)) is InboxOutcome.NOT_SENT
    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-10a")) is InboxOutcome.NOT_SENT

    assert fake_connector.calls == []
    assert outbox_store.list_pending() == []
    assert outbox_store.read_ledger() == {}


def test_an_entry_waiting_when_web_access_is_turned_off_is_deleted_with_no_request(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    workspace_root: Path,
) -> None:
    fake_connector.default_status = 401
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10b"))
    (workspace_root / MATERIALS_FILE).unlink()

    fake_clock.advance(timedelta(minutes=1))
    drainer.drain_due()

    assert len(fake_connector.calls) == 1
    assert outbox_store.list_pending() == []


def test_a_new_share_env_makes_a_waiting_entry_due_at_once_and_it_is_sent_with_the_new_token(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    workspace_root: Path,
) -> None:
    fake_connector.default_status = 401
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10c"))
    fake_connector.default_status = 200
    write_share_env(workspace_root, relay_token="relay-token-reshared-77120")

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()

    assert [call.relay_token for call in fake_connector.calls] == [TEST_RELAY_TOKEN, "relay-token-reshared-77120"]
    assert outbox_store.list_pending() == []


def _drop_a_required_key(path: Path) -> None:
    path.write_text(path.read_text().replace("SHARE_BROKER_URL", "SHARE_BROKEN_KEY"))


def _write_bytes_that_are_not_utf_8(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"# \xff\xfe 61733\n")


_SHARE_ENV_BREAKERS: Final = [_drop_a_required_key, _write_bytes_that_are_not_utf_8]


@pytest.mark.parametrize("break_share_env", _SHARE_ENV_BREAKERS)
def test_a_share_env_that_exists_but_cannot_be_used_keeps_every_entry_and_retries_on_its_schedule(
    break_share_env: Callable[[Path], None],
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    workspace_root: Path,
    loguru_records: list[str],
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10f"))
    fake_connector.default_status = 200
    intact_share_env = (workspace_root / MATERIALS_FILE).read_text()
    break_share_env(workspace_root / MATERIALS_FILE)

    # Due at 12:00:15, it is not sent and waits on its schedule, 30 seconds more.
    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=20)
    (workspace_root / MATERIALS_FILE).write_text(intact_share_env)
    attempts += _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=45)

    assert attempts == [(45, _ADDS)]
    assert outbox_store.list_pending() == []
    assert any("WARNING" in record and "share.env" in record for record in loguru_records)
    assert not any(TEST_RELAY_TOKEN in record or "SHARE_" in record for record in loguru_records)


@pytest.mark.parametrize("break_share_env", _SHARE_ENV_BREAKERS)
def test_while_share_env_cannot_be_used_an_ingest_and_the_drop_box_are_queued_with_no_request(
    break_share_env: Callable[[Path], None],
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    outbox_store: OutboxStore,
    workspace_root: Path,
) -> None:
    break_share_env(workspace_root / MATERIALS_FILE)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-10g"))

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10h")) is InboxOutcome.QUEUED

    assert fake_connector.calls == []
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-10g", "msg-10h"]


def test_a_new_share_env_ends_the_wait_after_an_unreachable_connector(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, workspace_root: Path
) -> None:
    fake_connector.default_status = None
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10d"))
    fake_connector.default_status = 200
    write_share_env(workspace_root, relay_token="relay-token-reshared-40916")

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()

    assert [call.relay_token for call in fake_connector.calls] == [TEST_RELAY_TOKEN, "relay-token-reshared-40916"]


def test_a_new_share_env_does_not_end_the_429_hold_on_adds_which_is_the_workspaces(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, workspace_root: Path
) -> None:
    fake_connector.default_status = 429
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-10e"))
    fake_connector.default_status = 200
    write_share_env(workspace_root, relay_token="relay-token-reshared-58302")

    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=15 * 60)

    assert attempts == [(900, _ADDS)]


def _message_sent_at(notification_id: str, sent_at: datetime) -> dict[str, object]:
    return add_body(notification_id, kind=NotificationKind.AGENT_MESSAGE, chat_id="chat-7", sent_at=sent_at)


def test_an_entry_72_hours_old_is_given_up_unsent_and_one_just_younger_is_sent(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    # A restored workspace's outbox, with entries made long before now.
    outbox_store.put(add_entry(_message_sent_at("msg-11a", TEST_NOON - timedelta(hours=72, seconds=1))))
    outbox_store.put(add_entry(_message_sent_at("msg-11b", TEST_NOON - timedelta(hours=71, minutes=59))))

    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_connector.calls] == ["msg-11b"]
    assert outbox_store.list_pending() == []


def test_an_add_ingested_72_hours_after_it_was_sent_is_not_sent_or_kept(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    body = _message_sent_at("msg-11c", TEST_NOON - timedelta(hours=72, seconds=1))

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.NOT_SENT

    assert fake_connector.calls == []
    assert outbox_store.list_pending() == []


def test_beyond_2000_pending_entries_the_oldest_are_deleted_before_anything_is_sent(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    for idx in range(2001):
        outbox_store.put(
            add_entry(_message_sent_at(f"msg-12-{idx:04d}", TEST_NOON - timedelta(hours=1, seconds=2001 - idx)))
        )
    fake_connector.default_status = None

    drainer.drain_due()

    remaining = [entry.entry_id for entry in outbox_store.list_pending()]
    assert len(remaining) == 2000
    assert remaining[0] == "msg-12-0001"
    assert [call.body["notification_id"] for call in fake_connector.calls] == ["msg-12-0001"]


def test_the_ledger_forgets_requests_after_30_days_and_keeps_only_the_5000_newest(
    drainer: OutboxDrainer, outbox_store: OutboxStore
) -> None:
    ledger = {f"req-13-{idx:04d}": TEST_NOON - timedelta(days=29, seconds=5001 - idx) for idx in range(5001)}
    ledger["req-13-stale"] = TEST_NOON - timedelta(days=30, seconds=1)
    outbox_store.write_ledger(ledger)

    drainer.drain_due()

    kept = outbox_store.read_ledger()
    assert len(kept) == 5000
    assert "req-13-stale" not in kept
    assert "req-13-0000" not in kept
    assert "req-13-5000" in kept


def test_a_drop_box_request_is_ingested_and_sent_by_the_next_drain_and_its_file_deleted(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-14a"))

    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_connector.calls] == ["msg-14a"]
    assert list((outbox_store.root / "incoming").iterdir()) == []
    assert outbox_store.list_pending() == []


def test_a_malformed_drop_box_file_is_deleted_by_the_drain_with_a_warning_naming_it(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore, loguru_records: list[str]
) -> None:
    incoming = outbox_store.root / "incoming"
    incoming.mkdir(parents=True)
    (incoming / "00000000000000000003-torn.json").write_text('{"route": "/notifications", "bo')

    drainer.drain_due()

    assert list(incoming.iterdir()) == []
    assert fake_connector.calls == []
    assert any("WARNING" in record and "00000000000000000003-torn.json" in record for record in loguru_records)


def test_a_drop_box_add_is_judged_by_when_it_was_sent_not_when_it_was_ingested(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    fake_connector.default_status = 503
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-14b", datetime(2026, 12, 16, 11, 0, tzinfo=UTC)))
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message_sent_at("msg-14c", TEST_NOON - timedelta(hours=72, seconds=1)))

    drainer.drain_due()

    assert [(entry.entry_id, entry.created_at) for entry in outbox_store.list_pending()] == [
        ("msg-14b", datetime(2026, 12, 16, 11, 0, tzinfo=UTC))
    ]
    assert [call.body["notification_id"] for call in fake_connector.calls] == ["msg-14b"]


def test_a_drop_box_holding_an_add_and_then_its_settled_report_sends_both(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore, workspace_root: Path
) -> None:
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _permission_request("req-14d"))
    writer.deliver(OutboxRoute.SETTLED, _settled("req-14d"))

    drainer.drain_due()

    assert fake_connector.paths() == [_ADDS, f"{_ADDS}/req-14d/viewed"]
    assert outbox_store.list_pending() == []
    assert outbox_store.read_ledger() == {}


def test_a_settled_report_over_the_socket_is_judged_after_the_add_the_drop_box_holds(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    outbox_store: OutboxStore,
    workspace_root: Path,
) -> None:
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _permission_request("req-14e"))

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-14e")) is InboxOutcome.ACCEPTED
    drainer.drain_due()

    assert sorted(fake_connector.paths()) == [_ADDS, f"{_ADDS}/req-14e/viewed"]
    assert outbox_store.list_pending() == []


_REFUSED_REQUESTS: Final[list[tuple[OutboxRoute, dict[str, object]]]] = [
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15a"), "notification_id": "../x"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15b"), "chat_id": "a/b"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15c"), "kind": "reminder"}),
    (OutboxRoute.NOTIFICATIONS, {**_message("msg-15d"), "sent_at": "2026-12-16T12:00:00"}),
    (OutboxRoute.NOTIFICATIONS, {key: value for key, value in _message("msg-15e").items() if key != "sent_at"}),
    (OutboxRoute.CHAT_READS, {"chat_id": "a/b", "looked_at": TEST_NOON.isoformat()}),
    (OutboxRoute.CHAT_READS, {"chat_id": "chat-7", "looked_at": "noon"}),
    (OutboxRoute.SETTLED, {"notification_ids": ["req-ok", "../approve/req-7"], "reported_at": TEST_NOON.isoformat()}),
    (OutboxRoute.SETTLED, {"notification_ids": "req-15f", "reported_at": TEST_NOON.isoformat()}),
    (OutboxRoute.SETTLED, {"notification_ids": ["req-15g"], "reported_at": 1765886400}),
]


@pytest.mark.parametrize(("route", "body"), _REFUSED_REQUESTS)
def test_a_request_with_an_unsafe_id_or_a_malformed_field_is_refused_over_the_socket_and_nothing_is_written(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    outbox_store: OutboxStore,
    route: OutboxRoute,
    body: dict[str, object],
) -> None:
    with pytest.raises(InvalidOutboxRequestError):
        drainer.ingest(route, body)

    assert fake_connector.calls == []
    assert not (outbox_store.root / "pending").exists() or list((outbox_store.root / "pending").iterdir()) == []
    assert not (outbox_store.root / "x.json").exists()


@pytest.mark.parametrize(("route", "body"), _REFUSED_REQUESTS)
def test_a_drop_box_request_with_an_unsafe_id_or_a_malformed_field_is_deleted_with_a_warning(
    drainer: OutboxDrainer,
    fake_connector: FakeConnector,
    outbox_store: OutboxStore,
    workspace_root: Path,
    loguru_records: list[str],
    route: OutboxRoute,
    body: dict[str, object],
) -> None:
    drop_box_writer_for(workspace_root).deliver(route, body)

    drainer.drain_due()

    assert fake_connector.calls == []
    assert list((outbox_store.root / "incoming").iterdir()) == []
    assert not (outbox_store.root / "pending").exists() or list((outbox_store.root / "pending").iterdir()) == []
    assert any("WARNING" in record and route.value in record for record in loguru_records)


def test_an_add_with_no_chat_is_accepted_and_sent_with_its_empty_chat_id(
    drainer: OutboxDrainer, fake_connector: FakeConnector
) -> None:
    body = add_body("msg-15h", kind=NotificationKind.AGENT_MESSAGE, chat_id="", sent_at=TEST_NOON)

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.ACCEPTED

    assert [call.body["chat_id"] for call in fake_connector.calls] == [""]


def _drainer_over_a_full_disk(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> tuple[OutboxDrainer, UnwritableOutboxStore]:
    store = UnwritableOutboxStore(root=workspace_root / OUTBOX_DIR)
    drainer = OutboxDrainer(
        store=store,
        connector=fake_connector,
        share_env_path=workspace_root / MATERIALS_FILE,
        clock=fake_clock.now,
    )
    return drainer, store


def test_an_add_that_cannot_be_written_still_gets_its_one_attempt_and_the_failure_is_logged(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    drainer, store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-16a")) is InboxOutcome.ACCEPTED

    assert fake_connector.paths() == [_ADDS]
    assert any("WARNING" in record and "req-16a" in record for record in loguru_records)
    # Delivered, so it is remembered for its settled report.
    assert list(store.read_ledger()) == ["req-16a"]


def test_an_add_that_cannot_be_written_and_is_not_taken_is_not_sent(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    drainer, store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    fake_connector.default_status = 503

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request("req-16b")) is InboxOutcome.NOT_SENT

    assert store.read_ledger() == {}
    fake_clock.advance(timedelta(minutes=1))
    drainer.drain_due()
    assert len(fake_connector.calls) == 1


def _drop_box_files(workspace_root: Path) -> list[str]:
    return sorted(path.name for path in (workspace_root / OUTBOX_DIR / "incoming").iterdir())


@pytest.mark.parametrize(("status", "is_file_kept"), [(200, False), (422, False), (503, True), (None, True)])
def test_a_drop_box_request_that_cannot_be_written_gets_an_attempt_and_its_file_stays_until_taken_or_refused(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock, status: int | None, is_file_kept: bool
) -> None:
    drainer, _store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16h"))
    written = _drop_box_files(workspace_root)
    fake_connector.default_status = status

    drainer.drain_due()

    assert fake_connector.paths() == [_ADDS]
    assert _drop_box_files(workspace_root) == (written if is_file_kept else [])


@pytest.mark.parametrize(
    ("route", "body", "path"),
    [
        (OutboxRoute.NOTIFICATIONS, _message("msg-16i"), _ADDS),
        (OutboxRoute.CHAT_READS, _chat_read("chat-9", TEST_NOON), _CHAT_READS),
    ],
)
def test_a_drop_box_request_kept_after_a_failed_attempt_is_tried_again_on_its_schedule(
    workspace_root: Path,
    fake_connector: FakeConnector,
    fake_clock: FakeClock,
    loguru_records: list[str],
    route: OutboxRoute,
    body: dict[str, object],
    path: str,
) -> None:
    drainer, _store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    drop_box_writer_for(workspace_root).deliver(route, body)
    fake_connector.default_status = 503
    drainer.drain_due()

    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=15)

    assert attempts == [(15, path)]
    assert len(_drop_box_files(workspace_root)) == 1
    assert any("WARNING" in record and "drop box file is kept" in record for record in loguru_records)


def test_a_request_that_raises_during_the_drop_box_pass_leaves_no_later_file_in_flight(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    drainer, _store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    writer = drop_box_writer_for(workspace_root)
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16k"))
    writer.deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16l"))
    fake_connector.error_for_next_request = httpx.DecodingError("corrupt gzip 80533")
    with pytest.raises(httpx.DecodingError):
        drainer.drain_due()

    fake_clock.advance(timedelta(seconds=1))
    drainer.drain_due()

    assert [call.body["notification_id"] for call in fake_connector.calls] == ["msg-16k", "msg-16k", "msg-16l"]
    assert _drop_box_files(workspace_root) == []


def test_a_drop_box_file_left_unwritten_is_queued_once_the_outbox_can_be_written(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    full_disk_drainer, _store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, _message("msg-16j"))
    fake_connector.default_status = None
    full_disk_drainer.drain_due()

    # The service restarts with room on the disk, and the connector still down.
    OutboxDrainer(
        store=outbox_store,
        connector=fake_connector,
        share_env_path=workspace_root / MATERIALS_FILE,
        clock=fake_clock.now,
    ).drain_due()

    assert _drop_box_files(workspace_root) == []
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-16j"]


def test_a_new_drainer_sends_every_entry_a_previous_one_left_on_its_first_drain(
    workspace_root: Path, outbox_store: OutboxStore, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    def new_drainer() -> OutboxDrainer:
        return OutboxDrainer(
            store=OutboxStore(root=outbox_store.root),
            connector=fake_connector,
            share_env_path=workspace_root / MATERIALS_FILE,
            clock=fake_clock.now,
        )

    fake_connector.default_status = 503
    stopped = new_drainer()
    stopped.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-17a"))
    stopped.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-8", TEST_NOON))
    fake_connector.default_status = 200

    # Retry state is in memory, so after a restart both are due at once, a second after they failed.
    fake_clock.advance(timedelta(seconds=1))
    new_drainer().drain_due()

    assert fake_connector.paths()[2:] == [_ADDS, _CHAT_READS]
    assert outbox_store.list_pending() == []


def test_two_senders_filing_and_settling_at_once_lose_no_ledger_record_and_every_add_and_view_is_sent(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    # Views fail at first, so every filed request must still be in the ledger once both senders are done.
    fake_connector.status_by_path_part = {"/viewed": 503}
    request_ids_by_sender = {sender: [f"req-18{sender}-{idx:03d}" for idx in range(100)] for sender in ("a", "b")}

    def file_and_settle(request_ids: list[str]) -> None:
        for request_id in request_ids:
            drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))
            drainer.ingest(OutboxRoute.SETTLED, _settled(request_id))

    senders = [threading.Thread(target=file_and_settle, args=(ids,)) for ids in request_ids_by_sender.values()]
    for sender in senders:
        sender.start()
    for sender in senders:
        sender.join(timeout=8)
    every_request_id = sorted(request_ids_by_sender["a"] + request_ids_by_sender["b"])
    assert sorted(outbox_store.read_ledger()) == every_request_id

    fake_connector.status_by_path_part = {}
    fake_clock.advance(timedelta(seconds=15))
    drainer.drain_due()

    added = sorted(str(call.body["notification_id"]) for call in fake_connector.calls if call.path == _ADDS)
    viewed = sorted({call.path for call in fake_connector.calls if call.path.endswith("/viewed")})
    assert added == every_request_id
    assert viewed == sorted(f"{_ADDS}/{request_id}/viewed" for request_id in every_request_id)
    assert outbox_store.read_ledger() == {}
    assert outbox_store.list_pending() == []


def test_on_a_full_disk_a_settled_report_tries_every_view_and_is_not_sent_unless_all_are_taken(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    drainer, store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    for request_id in ("req-16c", "req-16d", "req-16e"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))
    fake_connector.status_by_path_part = {"/req-16d/viewed": 503}

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-16c", "req-16d", "req-16e")) is InboxOutcome.NOT_SENT

    assert fake_connector.paths()[3:] == [
        f"{_ADDS}/{request_id}/viewed" for request_id in ("req-16c", "req-16d", "req-16e")
    ]
    assert sorted(store.read_ledger()) == ["req-16d"]


def test_a_view_that_cannot_be_written_is_tried_even_after_a_written_one_failed_and_the_report_is_not_sent(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    store = FillingOutboxStore(root=workspace_root / OUTBOX_DIR, unwritable_entry_ids=frozenset({"viewed-req-16n"}))
    drainer = OutboxDrainer(
        store=store, connector=fake_connector, share_env_path=workspace_root / MATERIALS_FILE, clock=fake_clock.now
    )
    for request_id in ("req-16m", "req-16n"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))
    fake_connector.status_by_path_part = {"/viewed": 503}

    # The first view is written and queued after its 503; nothing holds the second, so it gets its one attempt.
    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-16m", "req-16n")) is InboxOutcome.NOT_SENT

    assert fake_connector.paths()[2:] == [f"{_ADDS}/req-16m/viewed", f"{_ADDS}/req-16n/viewed"]
    assert [entry.entry_id for entry in store.list_pending()] == ["viewed-req-16m"]


def test_on_a_full_disk_a_settled_report_is_accepted_when_every_view_is_taken(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    drainer, store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    for request_id in ("req-16f", "req-16g"):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _permission_request(request_id))

    assert drainer.ingest(OutboxRoute.SETTLED, _settled("req-16f", "req-16g")) is InboxOutcome.ACCEPTED

    assert store.read_ledger() == {}


def _drain_each_second_until(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, until_seconds: int
) -> list[tuple[int, str]]:
    """Drain once a second up to ``until_seconds`` past noon, answering each request it made as the seconds past
    noon its pass started at and its path."""
    attempts: list[tuple[int, str]] = []
    while fake_clock.now() < TEST_NOON + timedelta(seconds=until_seconds):
        fake_clock.advance(timedelta(seconds=1))
        before = len(fake_connector.calls)
        seconds = int((fake_clock.now() - TEST_NOON).total_seconds())
        drainer.drain_due()
        attempts.extend((seconds, path) for path in fake_connector.paths()[before:])
    return attempts


def test_an_entry_that_keeps_failing_is_tried_on_the_backoff_schedule_then_every_15_minutes(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-3c"))

    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=525 + 2 * 900)

    # +15 s, +45 s, +1 min 45 s, +3 min 45 s, +8 min 45 s, then 15 minutes apart.
    assert [seconds for seconds, _path in attempts] == [15, 45, 105, 225, 525, 525 + 900, 525 + 2 * 900]


def test_a_429_holds_every_add_for_15_minutes_but_not_a_chat_read(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4d"))
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4e"))
    drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 58, tzinfo=UTC)))
    fake_connector.default_status = 429
    fake_connector.status_by_path_part = {"/chat-read": 200}
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-4f")) is InboxOutcome.QUEUED
    fake_connector.default_status = 200

    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=15 * 60)

    # The chat read is due again 15 seconds after it failed; the adds wait out the 429's 15 minutes.
    assert attempts == [(15, _CHAT_READS), (900, _ADDS), (900, _ADDS), (900, _ADDS)]


def test_an_unreachable_connector_ends_the_pass_and_holds_the_whole_outbox_on_the_backoff_schedule(
    drainer: OutboxDrainer, fake_connector: FakeConnector, fake_clock: FakeClock, outbox_store: OutboxStore
) -> None:
    for idx in range(50):
        outbox_store.put(add_entry(_message(f"msg-5{idx:02d}")))
    # Each request times out after the 5 seconds the service gives it.
    fake_connector.default_status = None
    fake_connector.clock = fake_clock
    fake_connector.seconds_per_request = 5.0

    drainer.drain_due()
    assert len(fake_connector.calls) == 1
    attempts = _drain_each_second_until(drainer, fake_connector, fake_clock, until_seconds=120)

    # The first pass ended at 12:00:05, so the next is 15 seconds after that, at 12:00:20 (ending at 12:00:25); then
    # 30 seconds on, at 12:00:55 (ending at 12:01:00); then a minute on, at 12:02:00. One request each.
    assert attempts == [(20, _ADDS), (55, _ADDS), (120, _ADDS)]
    assert len(outbox_store.list_pending()) == 50


def test_an_ingest_while_the_connector_is_held_as_unreachable_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = None
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6a"))
    fake_connector.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6b")) is InboxOutcome.QUEUED
    assert drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON)) is InboxOutcome.QUEUED

    assert len(fake_connector.calls) == 1
    assert len(outbox_store.list_pending()) == 3


def test_an_add_ingested_during_a_429_hold_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = 429
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6c"))
    fake_connector.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6d")) is InboxOutcome.QUEUED

    assert len(fake_connector.calls) == 1
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-6c", "msg-6d"]


def test_an_add_ingested_while_the_drainer_is_sending_it_is_queued_at_once_with_no_request(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    outbox_store.put(add_entry(_message("msg-7a")))
    fake_connector.held_path = _ADDS
    draining = threading.Thread(target=drainer.drain_due)
    draining.start()
    assert fake_connector.wait_for_held_request()

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7a")) is InboxOutcome.QUEUED
    assert len(fake_connector.calls) == 1

    fake_connector.release()
    draining.join(timeout=5)
    assert outbox_store.list_pending() == []


def test_a_chat_read_another_request_delivered_during_a_pass_is_not_sent_again_by_that_pass(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    outbox_store.put(
        add_entry(
            add_body(
                "msg-7b",
                kind=NotificationKind.AGENT_MESSAGE,
                chat_id="chat-7",
                sent_at=datetime(2026, 12, 16, 11, 0, tzinfo=UTC),
            )
        )
    )
    outbox_store.put(
        chat_read_entry(_chat_read("chat-7", datetime(2026, 12, 16, 11, 30, tzinfo=UTC)), new_chat_read_entry_id())
    )
    fake_connector.held_path = _ADDS
    draining = threading.Thread(target=drainer.drain_due)
    draining.start()
    assert fake_connector.wait_for_held_request()

    # While the pass holds the add, a later look at the chat carries the earlier one with it.
    assert (
        drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", datetime(2026, 12, 16, 11, 45, tzinfo=UTC)))
        is InboxOutcome.ACCEPTED
    )
    fake_connector.release()
    draining.join(timeout=5)

    assert fake_connector.paths() == [_ADDS, _CHAT_READS]
    assert outbox_store.list_pending() == []


def test_a_request_that_raises_leaves_no_entry_in_flight_so_the_next_drain_sends_it(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    fake_connector.error_for_next_request = httpx.DecodingError("corrupt gzip 2291")
    with pytest.raises(httpx.DecodingError):
        drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7e"))

    drainer.drain_due()

    assert fake_connector.paths() == [_ADDS, _ADDS]
    assert outbox_store.list_pending() == []


def test_an_attempt_that_raises_before_its_request_leaves_no_entry_in_flight_so_the_next_drain_sends_it(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    store = ListingFailingOutboxStore(root=workspace_root / OUTBOX_DIR)
    drainer = OutboxDrainer(
        store=store, connector=fake_connector, share_env_path=workspace_root / MATERIALS_FILE, clock=fake_clock.now
    )
    # A chat read's attempt lists the outbox for the chat's other reads, after the entry is written and reserved.
    store.fail_next_listing()
    with pytest.raises(OutboxStoreError):
        drainer.ingest(OutboxRoute.CHAT_READS, _chat_read("chat-7", TEST_NOON))
    assert fake_connector.calls == []
    assert len(store.list_pending()) == 1

    drainer.drain_due()

    assert fake_connector.paths() == [_CHAT_READS]
    assert store.list_pending() == []


def test_the_same_unwritten_add_ingested_by_two_requests_at_once_is_sent_once_and_free_again_after(
    workspace_root: Path, fake_connector: FakeConnector, fake_clock: FakeClock
) -> None:
    # On a full disk nothing holds the add but the request carrying it, so only its reservation keeps a second
    # request from sending it too.
    drainer, _store = _drainer_over_a_full_disk(workspace_root, fake_connector, fake_clock)
    fake_connector.held_path = _ADDS
    first_outcomes: list[InboxOutcome] = []
    first = threading.Thread(
        target=lambda: first_outcomes.append(drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")))
    )
    first.start()
    assert fake_connector.wait_for_held_request()

    # The second request ends while the first still sends, and its end must not free what the first holds.
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.QUEUED
    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.QUEUED
    assert len(fake_connector.calls) == 1
    fake_connector.release()
    first.join(timeout=5)
    assert first_outcomes == [InboxOutcome.ACCEPTED]

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-7f")) is InboxOutcome.ACCEPTED
    assert fake_connector.paths() == [_ADDS, _ADDS]


def test_the_same_add_ingested_again_while_it_waits_keeps_one_file_and_sends_nothing(
    drainer: OutboxDrainer, fake_connector: FakeConnector, outbox_store: OutboxStore
) -> None:
    fake_connector.default_status = 503
    drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6e"))
    fake_connector.default_status = 200

    assert drainer.ingest(OutboxRoute.NOTIFICATIONS, _message("msg-6e")) is InboxOutcome.QUEUED

    assert len(fake_connector.calls) == 1
    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["msg-6e"]
