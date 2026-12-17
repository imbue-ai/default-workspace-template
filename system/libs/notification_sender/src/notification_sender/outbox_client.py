"""The hand-off of a notification's inbox copy, a chat read or a settled report to the notification outbox service.

The service listens for HTTP on a Unix socket and answers ``{"inbox": "accepted" | "queued" | "not_sent"}``, or 400
for a body it refuses. When the socket cannot be reached, does not answer in time, or answers anything else, the
request is written to the outbox's drop box instead, which the service ingests on its next scan, so the service
stays the only writer of the outbox proper.
"""

import contextlib
import http.client
import json
import logging
import os
import socket
import threading
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

DEFAULT_SOCKET_PATH: Final = Path("/tmp/imbue-notification-outbox.sock")
# Relative to the workspace root, the working directory supervised programs get.
OUTBOX_DIR: Final = Path("data/system/notification_outbox")
INCOMING_DIR_NAME: Final = "incoming"

# With no handler configured (the notify skill's bare python3), a warning goes to stderr.
_logger = logging.getLogger(__name__)

# What the service answers a body it will never accept; writing that body to the drop box would only have it
# refused again.
_REFUSED_STATUS: Final = 400


class InboxOutcome(StrEnum):
    """What became of a hand-off: the connector took it during the call, it waits in the outbox, or nothing holds
    it."""

    ACCEPTED = "accepted"
    QUEUED = "queued"
    NOT_SENT = "not_sent"


class OutboxRoute(StrEnum):
    """A route of the outbox service, by its path."""

    NOTIFICATIONS = "/notifications"
    CHAT_READS = "/chat-reads"
    SETTLED = "/permission-requests/settled"


class OutboxClientInterface(ABC):
    @abstractmethod
    def deliver(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        """Hand ``body`` to the outbox's ``route``; never raises."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    """An HTTP connection to a server on a Unix socket."""

    def __init__(self, socket_path: Path, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        unix_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        unix_socket.settimeout(self.timeout)
        try:
            unix_socket.connect(str(self._socket_path))
        except OSError:
            unix_socket.close()
            raise
        self.sock = unix_socket


class _StrictlyIncreasingNanoseconds:
    """The UTC time in nanoseconds, moved on by one where the clock has not moved since the last reading, so drop
    box files written one after the other by this process sort in that order."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last = 0

    def next(self) -> int:
        with self._lock:
            self._last = max(time.time_ns(), self._last + 1)
            return self._last


_DROP_BOX_CLOCK: Final = _StrictlyIncreasingNanoseconds()


def _outcome_from_answer(text: bytes) -> InboxOutcome | None:
    """The outcome a 200 names, or None when the answer names none."""
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    value = answer.get("inbox") if isinstance(answer, dict) else None
    if not isinstance(value, str):
        return None
    try:
        return InboxOutcome(value)
    except ValueError:
        return None


def _write_atomically(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` under another name first, so no reader sees ``path`` until it is complete."""
    partial = path.with_suffix(".partial")
    try:
        with partial.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(partial, path)
    except OSError:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        raise


class SocketOutboxClient(OutboxClientInterface):
    """Hands requests to the outbox service on ``socket_path``, waiting up to ``timeout_seconds`` for its answer
    (which includes the service's one connector attempt), and falls back to the drop box under ``workspace_root``."""

    def __init__(
        self, socket_path: Path, workspace_root: Path, timeout_seconds: float = 8.0
    ) -> None:
        self._socket_path = socket_path
        self._workspace_root = workspace_root
        self._timeout_seconds = timeout_seconds

    def deliver(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        outcome = self._ask_service(route, json.dumps(dict(body)).encode("utf-8"))
        if outcome is not None:
            return outcome
        return self._write_to_drop_box(route, body)

    def _ask_service(
        self, route: OutboxRoute, encoded_body: bytes
    ) -> InboxOutcome | None:
        """The service's answer, or None when it could not be reached in time or its answer could not be read."""
        connection = _UnixHTTPConnection(self._socket_path, self._timeout_seconds)
        with contextlib.closing(connection):
            try:
                connection.request(
                    "POST",
                    route.value,
                    body=encoded_body,
                    headers={"Content-Type": "application/json"},
                )
                response = connection.getresponse()
                status, text = response.status, response.read()
            except (OSError, http.client.HTTPException):
                return None
        if status == _REFUSED_STATUS:
            return InboxOutcome.NOT_SENT
        if status != 200:
            return None
        return _outcome_from_answer(text)

    def _write_to_drop_box(
        self, route: OutboxRoute, body: Mapping[str, object]
    ) -> InboxOutcome:
        incoming = self._workspace_root / OUTBOX_DIR / INCOMING_DIR_NAME
        name = f"{_DROP_BOX_CLOCK.next():020d}-{uuid.uuid4().hex}.json"
        request = {"route": route.value, "body": dict(body)}
        try:
            incoming.mkdir(parents=True, exist_ok=True)
            _write_atomically(incoming / name, json.dumps(request).encode("utf-8"))
        except OSError as exc:
            # Names the route and the reason only, never the request's text.
            _logger.warning(
                "Could not hand a %s request to the notification outbox or write it to the outbox's drop box (%s), "
                "so it was not sent",
                route.value,
                exc.strerror or type(exc).__name__,
            )
            return InboxOutcome.NOT_SENT
        return InboxOutcome.QUEUED
