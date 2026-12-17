"""The notification outbox service's process, the supervisord entrypoint.

At start it ingests the outbox's drop box, so a report waiting there is queued before any request on the socket is
judged, then serves the socket at ``DEFAULT_SOCKET_PATH`` on a thread, replacing a socket a killed run left behind.
Its main thread drains the outbox every few seconds until supervisord stops it. Paths are relative to the workspace
root, which supervisord gives it as its working directory.
"""

import signal
import sys
import threading
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final

from loguru import logger

from notification_outbox.connector import HttpConnectorClient
from notification_outbox.drainer import OutboxDrainer
from notification_outbox.server import build_server
from notification_outbox.store import OutboxStore
from notification_sender.outbox_client import DEFAULT_SOCKET_PATH
from notification_sender.outbox_client import OUTBOX_DIR
from share_gateway.materials import MATERIALS_FILE

DRAIN_INTERVAL_SECONDS: Final[float] = 5.0


@contextmanager
def serving(socket_path: Path, drainer: OutboxDrainer) -> Generator[None, None, None]:
    """Ingest the drop box, then serve ``socket_path`` on a thread for the block, replacing a socket file an earlier
    run left behind."""
    _run_logging_any_failure(
        drainer.ingest_drop_box, "Failed to ingest the drop box at start, which the next pass tries again"
    )
    # Only this service uses the path, so a file there is a socket a killed run left behind.
    socket_path.unlink(missing_ok=True)
    server = build_server(socket_path, drainer)
    thread = threading.Thread(target=server.serve_forever, name="notification-outbox-socket", daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def drain_until_stopped(drainer: OutboxDrainer, wait_for_next_pass: Callable[[], bool]) -> None:
    """Drain the outbox each time ``wait_for_next_pass`` answers that a pass is due, until it answers that the
    service is stopping."""
    while wait_for_next_pass():
        _run_logging_any_failure(drainer.drain_due, "Failed to drain the outbox, which the next pass tries again")


def _run_logging_any_failure(action: Callable[[], None], failure_message: str) -> None:
    """Run ``action``, logging any failure with ``failure_message`` rather than raising it."""
    try:
        action()
    # The service must outlive whatever one pass meets: the outbox is on disk, and the next pass takes it up.
    except Exception as e:
        logger.opt(exception=e).error(failure_message)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _configure_logging() -> None:
    logger.remove()
    # A traceback names ids, kinds and routes only: ``diagnose`` would also print the values of its variables, a
    # notification's text and the relay token among them.
    logger.add(sys.stderr, level="DEBUG", diagnose=False)


def build_drainer(workspace_root: Path) -> OutboxDrainer:
    """The service's drainer: the outbox and the share's materials under ``workspace_root``, the real connector and
    the UTC clock."""
    return OutboxDrainer(
        store=OutboxStore(root=workspace_root / OUTBOX_DIR),
        connector=HttpConnectorClient(),
        share_env_path=workspace_root / MATERIALS_FILE,
        clock=_utc_now,
    )


def next_pass_waiter(is_stopping: threading.Event, interval_seconds: float) -> Callable[[], bool]:
    """What ``drain_until_stopped`` waits on: it answers that a pass is due once ``interval_seconds`` have passed,
    and that the service is stopping as soon as ``is_stopping`` is set."""

    def wait_for_next_pass() -> bool:
        return not is_stopping.wait(interval_seconds)

    return wait_for_next_pass


def main() -> None:
    _configure_logging()
    drainer = build_drainer(Path.cwd())
    is_stopping = threading.Event()

    def _stop(signum: int, frame: object) -> None:
        is_stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    with serving(DEFAULT_SOCKET_PATH, drainer):
        logger.info("Started serving the notification outbox on {}", DEFAULT_SOCKET_PATH)
        drain_until_stopped(drainer, next_pass_waiter(is_stopping, DRAIN_INTERVAL_SECONDS))
    logger.info("Stopped the notification outbox")


if __name__ == "__main__":
    main()
