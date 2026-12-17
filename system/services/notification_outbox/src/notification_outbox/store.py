"""The outbox on disk, under ``data/system/notification_outbox``: ``pending/<entry id>.json``, one file per entry,
which only the service writes; ``incoming/``, the drop box a sender writes to when it cannot reach the service; and
``permission_requests.json``, the ledger of the permission requests the outbox queued or delivered."""

import json
import os
import re
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import AwareDatetime
from pydantic import Field
from pydantic import TypeAdapter
from pydantic import ValidationError

from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from notification_outbox.errors import OutboxStoreError
from notification_sender.outbox_client import INCOMING_DIR_NAME
from notification_sender.outbox_client import OutboxRoute

PENDING_DIR_NAME: Final[str] = "pending"
LEDGER_FILE_NAME: Final[str] = "permission_requests.json"
_ENTRY_SUFFIX: Final[str] = ".json"
_ROUTE_VALUES: Final[frozenset[str]] = frozenset(route.value for route in OutboxRoute)
_LEDGER_ADAPTER: Final[TypeAdapter[dict[str, AwareDatetime]]] = TypeAdapter(dict[str, AwareDatetime])
# The id rule's characters, at any length: a view's entry id is its notification id behind a prefix. They keep an
# entry id a plain file name.
_ENTRY_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")


class EntryKind(UpperCaseStrEnum):
    """What an outbox entry asks of the connector."""

    ADD = auto()
    CHAT_READ = auto()
    VIEWED = auto()


class PendingEntry(FrozenModel):
    """One request waiting in the outbox for the connector to answer it."""

    entry_id: str = Field(description="The entry's file name in pending/, without .json")
    kind: EntryKind = Field(description="What it asks of the connector")
    created_at: AwareDatetime = Field(description="When its sender made it, which it is given up 72 hours after")
    body: dict[str, object] = Field(description="What is posted to the connector")


class IncomingRequest(FrozenModel):
    """A request a sender wrote to the drop box, and the file it is in."""

    file_name: str = Field(description="The drop box file, deleted once the outbox holds the request or drops it")
    route: OutboxRoute = Field(description="The service route it was meant for")
    body: dict[str, object] = Field(description="The body it was meant to carry")


class OutboxStore(MutableModel):
    """The outbox on disk: its pending entries, its drop box and its ledger of permission requests."""

    root: Path = Field(frozen=True, description="data/system/notification_outbox under the workspace root")

    @property
    def pending_dir(self) -> Path:
        return self.root / PENDING_DIR_NAME

    def list_pending(self) -> list[PendingEntry]:
        """Every pending entry, oldest created first; a file that holds no entry is deleted with a warning."""
        entries: list[PendingEntry] = []
        for path in self._pending_files():
            entry = _read_entry(path)
            if entry is None:
                logger.warning("Deleted the outbox file {}, which holds no entry", path.name)
                with suppress(OSError):
                    path.unlink(missing_ok=True)
                continue
            entries.append(entry)
        return sorted(entries, key=lambda entry: (entry.created_at, entry.entry_id))

    def has_pending(self, entry_id: str) -> bool:
        return self._entry_path(entry_id).exists()

    def put(self, entry: PendingEntry) -> None:
        """Write ``entry`` to its file in one step, replacing an entry of the same id; raises OutboxStoreError."""
        _write_atomically(self._entry_path(entry.entry_id), entry.model_dump_json())

    def remove(self, entry_id: str) -> None:
        """Delete the entry, if there is one; raises OutboxStoreError when it cannot be deleted."""
        path = self._entry_path(entry_id)
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            raise OutboxStoreError(f"cannot delete {path.name}: {e.strerror or type(e).__name__}") from e

    def list_incoming(self) -> list[IncomingRequest]:
        """Every request in the drop box, in the order its files were written, each file left in place until it is
        discarded; a file that holds no request is deleted with a warning naming it, and one still being written is
        left for its writer."""
        listed: list[IncomingRequest] = []
        for path in self._incoming_files():
            try:
                data = path.read_bytes()
            except OSError as e:
                logger.warning("Failed to read the drop box file {}, left for the next scan: {}", path.name, e)
                continue
            request = _parse_drop_box_request(path.name, data)
            if request is not None:
                listed.append(request)
                continue
            logger.warning("Deleted the drop box file {}, which holds no outbox request", path.name)
            with suppress(OSError):
                path.unlink(missing_ok=True)
        return listed

    def discard_incoming(self, file_name: str) -> None:
        """Delete a drop box file whose request the outbox holds or dropped; a failure leaves it for the next scan,
        which is harmless, since an ingest answers what the outbox already holds."""
        path = self.root / INCOMING_DIR_NAME / file_name
        if path.name != file_name:
            raise OutboxStoreError(f"a drop box file must be named plainly: {file_name!r}")
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Failed to delete the drop box file {}, left for the next scan: {}", file_name, e)

    @property
    def ledger_path(self) -> Path:
        return self.root / LEDGER_FILE_NAME

    def read_ledger(self) -> dict[str, datetime]:
        """Each permission request id the outbox queued or delivered, with when it was recorded; empty when there
        is no ledger, and empty with a warning when the file holds none."""
        try:
            text = self.ledger_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("Failed to read the outbox ledger {}, so it reads as empty: {}", LEDGER_FILE_NAME, e)
            return {}
        try:
            return dict(_LEDGER_ADAPTER.validate_json(text))
        except ValidationError:
            logger.warning("Read the outbox ledger {} as empty, since it holds no ledger", LEDGER_FILE_NAME)
            return {}

    def write_ledger(self, ledger: Mapping[str, datetime]) -> None:
        """Replace the ledger in one step; raises OutboxStoreError."""
        _write_atomically(self.ledger_path, _LEDGER_ADAPTER.dump_json(dict(ledger)).decode("utf-8"))

    def _entry_path(self, entry_id: str) -> Path:
        if _ENTRY_ID_PATTERN.fullmatch(entry_id) is None:
            raise OutboxStoreError(f"an entry id must be a plain file name: {entry_id!r}")
        return self.pending_dir / f"{entry_id}{_ENTRY_SUFFIX}"

    def _pending_files(self) -> list[Path]:
        return _sorted_json_files(self.pending_dir)

    def _incoming_files(self) -> list[Path]:
        # A drop box file is named for the time it was written, so the names sort in that order.
        return _sorted_json_files(self.root / INCOMING_DIR_NAME)


def _sorted_json_files(directory: Path) -> list[Path]:
    """The complete files in ``directory`` by name: a file still being written has another suffix."""
    try:
        return sorted(directory.glob(f"*{_ENTRY_SUFFIX}"))
    except OSError as e:
        logger.warning("Failed to list the outbox directory {}: {}", directory.name, e)
        return []


def _parse_drop_box_request(file_name: str, data: bytes) -> IncomingRequest | None:
    """The request a drop box file's bytes hold, or None when they hold none."""
    try:
        request = json.loads(data.decode("utf-8"))
    # JSON nested deeper than the parser goes raises RecursionError, which would otherwise fail every scan.
    except (ValueError, RecursionError):
        return None
    if not isinstance(request, dict):
        return None
    route_value, body = request.get("route"), request.get("body")
    if not isinstance(body, dict) or route_value not in _ROUTE_VALUES:
        return None
    return IncomingRequest(file_name=file_name, route=OutboxRoute(route_value), body=body)


def _read_entry(path: Path) -> PendingEntry | None:
    """The entry ``path`` holds, or None when it cannot be read as one or is filed under another id."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        entry = PendingEntry.model_validate_json(text)
    except ValidationError:
        return None
    return entry if f"{entry.entry_id}{_ENTRY_SUFFIX}" == path.name else None


def _write_atomically(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one step, so no reader sees part of it; raises OutboxStoreError."""
    scratch = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with scratch.open("x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        scratch.replace(path)
    except OSError as e:
        with suppress(OSError):
            scratch.unlink(missing_ok=True)
        raise OutboxStoreError(f"cannot write {path.name}: {e.strerror or type(e).__name__}") from e
