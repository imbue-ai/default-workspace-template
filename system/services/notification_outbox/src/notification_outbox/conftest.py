import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from flask import Flask
from loguru import logger

from notification_outbox.drainer import OutboxDrainer
from notification_outbox.server import build_server
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeInbox
from notification_outbox.testing import InboxAppTransport
from notification_outbox.testing import TEST_NOON
from notification_outbox.testing import inbox_client_over
from notification_outbox.testing import real_inbox_app
from notification_outbox.testing import served_on_a_thread
from notification_sender.outbox_client import OUTBOX_DIR


@pytest.fixture
def loguru_records() -> Iterator[list[str]]:
    """Every loguru message logged while the test runs, as ``"<LEVEL> <message>"``."""
    messages: list[str] = []
    handler_id = logger.add(
        lambda message: messages.append(f"{message.record['level'].name} {message.record['message']}"),
        level="DEBUG",
        format="{message}",
    )
    try:
        yield messages
    finally:
        logger.remove(handler_id)


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    """The root of a test's workspace."""
    return tmp_path


@pytest.fixture
def outbox_store(tmp_path: Path) -> OutboxStore:
    """The outbox of a workspace rooted at ``tmp_path``."""
    return OutboxStore(root=tmp_path / OUTBOX_DIR)


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(current=TEST_NOON)


@pytest.fixture
def fake_inbox() -> FakeInbox:
    """An inbox app that answers 200 to everything until the test says otherwise."""
    return FakeInbox()


@pytest.fixture
def drainer(outbox_store: OutboxStore, fake_inbox: FakeInbox, fake_clock: FakeClock) -> OutboxDrainer:
    """The outbox service's rules over the workspace's outbox, the fake inbox app and the fake clock."""
    return OutboxDrainer(store=outbox_store, inbox=fake_inbox, clock=fake_clock.now)


@pytest.fixture
def socket_path() -> Iterator[Path]:
    """Where a test's outbox service listens: a short directory under ``/tmp``, since a Unix socket path cannot be
    long (104 bytes on macOS), which ``tmp_path`` breaks."""
    short_dir = Path(tempfile.mkdtemp(dir="/tmp"))
    try:
        yield short_dir / "outbox.sock"
    finally:
        shutil.rmtree(short_dir, ignore_errors=True)


@pytest.fixture
def served_socket_path(socket_path: Path, drainer: OutboxDrainer) -> Iterator[Path]:
    """The outbox service's socket, served on a thread for the test over the ``drainer`` fixture."""
    with served_on_a_thread(build_server(socket_path, drainer)):
        yield socket_path


@pytest.fixture
def inbox_app(tmp_path: Path) -> Flask:
    """The workspace's inbox app itself, on an empty inbox with its shipped settings."""
    return real_inbox_app(tmp_path / "inbox", settings={})


@pytest.fixture
def inbox_app_transport(inbox_app: Flask) -> InboxAppTransport:
    """The way to the ``inbox_app`` fixture, which reaches it until the test refuses connections."""
    return InboxAppTransport(inbox_app)


@pytest.fixture
def real_inbox_drainer(
    outbox_store: OutboxStore, inbox_app_transport: InboxAppTransport, fake_clock: FakeClock
) -> OutboxDrainer:
    """The outbox service's rules over the workspace's outbox and the fake clock, delivering through its own inbox
    client to the ``inbox_app`` fixture."""
    return OutboxDrainer(
        store=outbox_store, inbox=inbox_client_over(inbox_app_transport, fake_clock), clock=fake_clock.now
    )


@pytest.fixture
def real_inbox_socket_path(socket_path: Path, real_inbox_drainer: OutboxDrainer) -> Iterator[Path]:
    """The outbox service's socket, served on a thread for the test over the ``real_inbox_drainer`` fixture."""
    with served_on_a_thread(build_server(socket_path, real_inbox_drainer)):
        yield socket_path
