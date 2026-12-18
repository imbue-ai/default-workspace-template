import socket
import threading
import time
import tomllib
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest
from pydantic import Field

from imbue.app_sdk.shell_client import SHELL_URL_ENVIRONMENT_VARIABLE
from imbue.imbue_common.mutable_model import MutableModel
from notification_outbox.drainer import OutboxDrainer
from notification_outbox.runner import build_drainer
from notification_outbox.runner import drain_until_stopped
from notification_outbox.runner import next_pass_waiter
from notification_outbox.runner import serving
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeInbox
from notification_outbox.testing import UnwritableOutboxStore
from notification_outbox.testing import add_body
from notification_outbox.testing import drop_box_writer_for
from notification_outbox.testing import loopback_inbox
from notification_outbox.testing import loopback_shell
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OUTBOX_DIR
from notification_sender.outbox_client import OutboxRoute
from notification_sender.outbox_client import SocketOutboxClient

# The inbox app's manifest, which names what it registers as in the shell's inventory.
_INBOX_APP_MANIFEST_PATH: Final[Path] = Path(__file__).resolve().parents[4] / "apps" / "inbox" / "app.toml"


def test_a_drop_box_request_is_ingested_before_the_socket_accepts_a_request(
    socket_path: Path,
    workspace_root: Path,
    drainer: OutboxDrainer,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
) -> None:
    notification_id = f"n-{uuid4().hex}"
    body = add_body(notification_id, chat_id="chat-5f1c", sent_at=fake_clock.now())
    assert drop_box_writer_for(workspace_root).deliver(OutboxRoute.NOTIFICATIONS, body) is InboxOutcome.QUEUED

    with serving(socket_path, drainer):
        incoming_when_serving = outbox_store.list_incoming()
        pending_when_serving = [entry.entry_id for entry in outbox_store.list_pending()]

    assert incoming_when_serving == []
    assert pending_when_serving == [notification_id]
    # Ingesting the drop box queues; only the drain sends.
    assert fake_inbox.calls == []


def test_a_start_up_ingest_that_fails_unexpectedly_is_logged_and_the_socket_is_served(
    socket_path: Path,
    workspace_root: Path,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    loguru_records: list[str],
) -> None:
    # On a full disk a drop box request is sent from its file, so the start-up ingest posts it.
    drainer = OutboxDrainer(
        store=UnwritableOutboxStore(root=workspace_root / OUTBOX_DIR),
        inbox=fake_inbox,
        clock=fake_clock.now,
    )
    drop_box_writer_for(workspace_root).deliver(
        OutboxRoute.NOTIFICATIONS,
        add_body("n-50d1aa", chat_id="chat-5f1c", sent_at=fake_clock.now()),
    )
    fake_inbox.error_for_next_request = RuntimeError("the inbox client broke")
    body = add_body("n-b3e962", chat_id="chat-5f1c", sent_at=fake_clock.now())

    with serving(socket_path, drainer):
        outcome = SocketOutboxClient(socket_path, workspace_root).deliver(OutboxRoute.NOTIFICATIONS, body)

    assert outcome is InboxOutcome.ACCEPTED
    errors = [record for record in loguru_records if record.startswith("ERROR ")]
    assert errors == ["ERROR Failed to ingest the drop box at start, which the next pass tries again"]


def test_a_socket_an_earlier_run_left_behind_is_replaced_and_served(
    socket_path: Path, workspace_root: Path, drainer: OutboxDrainer, fake_clock: FakeClock
) -> None:
    # A run that was killed leaves its socket file, which nothing listens on.
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(socket_path))
    stale.close()
    body = add_body("n-6a0f93", chat_id="chat-5f1c", sent_at=fake_clock.now())

    with serving(socket_path, drainer):
        outcome = SocketOutboxClient(socket_path, workspace_root).deliver(OutboxRoute.NOTIFICATIONS, body)

    assert outcome is InboxOutcome.ACCEPTED


class _PassCounter(MutableModel):
    """Answers that the next pass is due ``pass_count`` times, then that the service is stopping."""

    pass_count: int = Field(description="How many passes to allow")
    waits: int = Field(default=0, description="How often the loop has waited")

    def wait_for_next_pass(self) -> bool:
        self.waits += 1
        return self.waits <= self.pass_count


def test_the_drain_sends_what_the_drop_box_holds_on_each_pass_until_the_service_stops(
    workspace_root: Path,
    drainer: OutboxDrainer,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
) -> None:
    writer = drop_box_writer_for(workspace_root)
    passes = _PassCounter(pass_count=1)
    writer.deliver(
        OutboxRoute.NOTIFICATIONS,
        add_body("n-1c7e40", chat_id="chat-5f1c", sent_at=fake_clock.now()),
    )

    drain_until_stopped(drainer, passes.wait_for_next_pass)

    assert passes.waits == 2
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["n-1c7e40"]
    assert outbox_store.list_pending() == []
    assert outbox_store.list_incoming() == []


def test_a_pass_that_fails_unexpectedly_is_logged_and_the_next_pass_delivers(
    workspace_root: Path,
    drainer: OutboxDrainer,
    outbox_store: OutboxStore,
    fake_inbox: FakeInbox,
    fake_clock: FakeClock,
    loguru_records: list[str],
) -> None:
    drop_box_writer_for(workspace_root).deliver(
        OutboxRoute.NOTIFICATIONS,
        add_body("n-8d52b9", chat_id="chat-5f1c", sent_at=fake_clock.now()),
    )
    fake_inbox.error_for_next_request = RuntimeError("the inbox client broke")
    passes = _PassCounter(pass_count=2)

    drain_until_stopped(drainer, passes.wait_for_next_pass)

    assert passes.waits == 3
    assert [call.body["notification_id"] for call in fake_inbox.calls] == ["n-8d52b9", "n-8d52b9"]
    assert outbox_store.list_pending() == []
    errors = [record for record in loguru_records if record.startswith("ERROR ")]
    assert errors == ["ERROR Failed to drain the outbox, which the next pass tries again"]


def test_the_service_drainer_keeps_the_outbox_under_the_workspace_root(
    workspace_root: Path, outbox_store: OutboxStore
) -> None:
    # Breaks: the service reads and writes an outbox the library's drop box writer does not use.
    drop_box_writer_for(workspace_root).deliver(
        OutboxRoute.NOTIFICATIONS,
        add_body("n-c61f08", chat_id="chat-5f1c", sent_at=datetime.now(UTC)),
    )

    build_drainer(workspace_root).ingest_drop_box()

    assert [entry.entry_id for entry in outbox_store.list_pending()] == ["n-c61f08"]
    assert outbox_store.list_incoming() == []


def test_the_service_drainer_finds_the_inbox_app_by_the_name_it_registers_and_delivers_to_it(
    workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Breaks: the name the service looks the app up by drifts from the one the app registers, or the service is
    # built without the shell's inventory, so once the boot grace is over every send is delivered desktop-only.
    registered_name = tomllib.loads(_INBOX_APP_MANIFEST_PATH.read_text())["name"]
    # The shell is on loopback, as the inbox app is, so no proxy in the environment may carry the inventory read.
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    with loopback_inbox() as inbox, loopback_shell([{"name": registered_name, "url": inbox.url}]) as shell_url:
        monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, shell_url)

        outcome = build_drainer(workspace_root).ingest(
            OutboxRoute.NOTIFICATIONS, add_body("n-2e7a90", chat_id="chat-5f1c", sent_at=datetime.now(UTC))
        )

    assert outcome is InboxOutcome.ACCEPTED
    assert inbox.paths == ["/api/notifications/v1/entries"]


def test_the_next_pass_comes_once_the_interval_has_passed_while_the_service_runs() -> None:
    wait_for_next_pass = next_pass_waiter(threading.Event(), interval_seconds=0.05)

    started_at = time.monotonic()
    is_due = wait_for_next_pass()

    assert is_due is True
    assert time.monotonic() - started_at >= 0.05


def test_no_pass_comes_once_the_service_is_stopping_however_long_the_interval() -> None:
    is_stopping = threading.Event()
    wait_for_next_pass = next_pass_waiter(is_stopping, interval_seconds=60.0)
    is_stopping.set()

    started_at = time.monotonic()
    is_due = wait_for_next_pass()

    assert is_due is False
    assert time.monotonic() - started_at < 5
