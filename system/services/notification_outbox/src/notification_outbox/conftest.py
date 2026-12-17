import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from loguru import logger

from notification_outbox.drainer import OutboxDrainer
from notification_outbox.server import build_server
from notification_outbox.store import OutboxStore
from notification_outbox.testing import FakeClock
from notification_outbox.testing import FakeConnector
from notification_outbox.testing import TEST_NOON
from notification_outbox.testing import TEST_RELAY_TOKEN
from notification_outbox.testing import served_on_a_thread
from notification_outbox.testing import write_share_env
from notification_sender.outbox_client import OUTBOX_DIR
from share_gateway.materials import MATERIALS_FILE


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
    """A workspace with web access on: its ``share.env`` is written."""
    write_share_env(tmp_path, relay_token=TEST_RELAY_TOKEN)
    return tmp_path


@pytest.fixture
def outbox_store(tmp_path: Path) -> OutboxStore:
    """The outbox of a workspace rooted at ``tmp_path``."""
    return OutboxStore(root=tmp_path / OUTBOX_DIR)


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(current=TEST_NOON)


@pytest.fixture
def fake_connector() -> FakeConnector:
    """A connector that answers 200 to everything until the test says otherwise."""
    return FakeConnector()


@pytest.fixture
def drainer(
    workspace_root: Path, outbox_store: OutboxStore, fake_connector: FakeConnector, fake_clock: FakeClock
) -> OutboxDrainer:
    """The outbox service's rules over the workspace's outbox, the fake connector and the fake clock."""
    return OutboxDrainer(
        store=outbox_store,
        connector=fake_connector,
        share_env_path=workspace_root / MATERIALS_FILE,
        clock=fake_clock.now,
    )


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
