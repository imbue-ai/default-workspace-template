"""The workspace's one inbox, kept under the app's data directory (D14).

- ``entries/<sha256 of the id, hex>.json``: one agent message each, with its change numbers.
- ``state.json``: the inbox id, the change counter, the removal mark, the reports and records, and the times of the
  adds of the last 24 hours.

Every change takes the next change number, which a listing's cursor counts by. In memory the store keeps every
entry's metadata and the whole state; it reads an entry's text only to answer a listing. One lock guards every read
and change, since the server is threaded.

Within one commit every entry file it changes is written first, made durable together, then ``state.json`` once, and
memory moves only after both. A call is one commit, except that a dismissal of all and a chat read view a backlog in
commits of at most 200 entries, letting other calls take the lock between them. A call that fails partway reads back
the entries it touched, so memory matches what was written; sending the call again finishes it, since every call is
idempotent (D16).
"""

import hashlib
import heapq
import os
import re
import secrets
import threading
from collections.abc import Callable
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from datetime import timedelta
from enum import auto
from pathlib import Path
from typing import Final
from typing import TypeVar
from typing import assert_never

from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import ValidationError

from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from inbox_app.data_types import AddAnswer
from inbox_app.data_types import ChatReadRecord
from inbox_app.data_types import DismissAllAnswer
from inbox_app.data_types import DismissAnswer
from inbox_app.data_types import DismissalRecord
from inbox_app.data_types import DismissalView
from inbox_app.data_types import EntryContent
from inbox_app.data_types import EntryMetadata
from inbox_app.data_types import EntryView
from inbox_app.data_types import InboxState
from inbox_app.data_types import ListAnswer
from inbox_app.data_types import RemovalRecord
from inbox_app.data_types import StoredEntry
from inbox_app.data_types import ViewReportRecord
from inbox_app.data_types import ViewedCountAnswer
from inbox_app.errors import InboxError
from inbox_app.settings import InboxSettings
from inbox_app.settings import SettingsFile
from inbox_app.values import AgentMessage

ENTRIES_DIRECTORY_NAME: Final[str] = "entries"
STATE_FILE_NAME: Final[str] = "state.json"
# The sliding window the daily cap counts new entries over.
ADD_CAP_WINDOW: Final[timedelta] = timedelta(hours=24)
# The most entries a dismissal of all or a chat read views in one commit, under one hold of the lock, so a backlog
# never keeps the other calls waiting for long.
MAX_ENTRIES_PER_COMMIT: Final[int] = 200
# How long a removal is remembered and listed; a client that missed one after that is reset (D6).
REMOVAL_RECORD_RETENTION: Final[timedelta] = timedelta(days=7)

_CURSOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"([0-9a-f]{16})\.(0|[1-9][0-9]{0,17})\.(0|[1-9][0-9]{0,17})")
_INBOX_ID_BYTES: Final[int] = 8


class CapReachedError(InboxError):
    """The workspace added as many new entries in the last 24 hours as the daily cap allows."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"the daily cap of {limit} new entries in 24 hours is reached")


class StaleCursorError(InboxError, ValueError):
    """A cursor this app did not write: not of the cursor's form."""


class InboxStorageError(InboxError, OSError):
    """A file of the inbox could not be written; what was written stands, and sending the call again finishes it."""


class _ChangeKind(UpperCaseStrEnum):
    """Which of a listing's three lists a change belongs in."""

    ENTRY = auto()
    DISMISSAL = auto()
    REMOVAL = auto()


class _Cursor(FrozenModel):
    """A cursor read: the inbox it names, the change listed through, and the removal mark when it was answered."""

    inbox_id: str = Field(description="The inbox the cursor was answered by")
    change: int = Field(description="The change number listed through")
    mark: int = Field(description="The inbox's removal mark when the cursor was answered")


class FileToWrite(FrozenModel):
    """One file a commit writes whole."""

    path: Path = Field(description="Where the file goes, replacing any file there")
    text: str = Field(description="Everything the file holds")


def write_files_durably(files: Sequence[FileToWrite]) -> None:
    """Replace each file so a crash leaves its old version or its new one, then sync each directory once, so every
    file of the batch is durable when this returns."""
    write_files_then_sync_directories(files, replace_file_synced, sync_directory)


def write_files_then_sync_directories(
    files: Sequence[FileToWrite],
    replace_file: Callable[[Path, str], None],
    sync_directory_of_files: Callable[[Path], None],
) -> None:
    """Replace each file in turn, then sync once each directory a file was replaced in. When a file fails, the
    directories of the files already replaced are synced before the error leaves, since a reader may already see
    those files and their change numbers must survive a crash (D16)."""
    replaced_directories: dict[Path, None] = {}
    try:
        for file in files:
            replace_file(file.path, file.text)
            replaced_directories[file.path.parent] = None
    finally:
        for directory in replaced_directories:
            sync_directory_of_files(directory)


def replace_file_synced(path: Path, text: str) -> None:
    """Write a scratch file beside ``path``, flush and sync it, and move it over ``path``."""
    if not path.parent.is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        sync_directory(path.parent.parent)
    scratch = path.with_name(f"{path.name}.tmp")
    try:
        with scratch.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(scratch, path)
    except OSError:
        with suppress(OSError):
            scratch.unlink(missing_ok=True)
        raise


def sync_directory(directory: Path) -> None:
    """Make a directory's entries durable, so a file moved into it survives a crash."""
    directory_descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(directory_descriptor)
    finally:
        os.close(directory_descriptor)


@pure
def entry_file_name(notification_id: str) -> str:
    """An entry's file name, a digest of its id, so any id is a safe name and ids differing in case never meet."""
    return f"{hashlib.sha256(notification_id.encode('utf-8')).hexdigest()}.json"


@pure
def format_cursor(inbox_id: str, change: int, mark: int) -> str:
    return f"{inbox_id}.{change}.{mark}"


def _read_cursor(cursor: str) -> _Cursor:
    match = _CURSOR_PATTERN.fullmatch(cursor)
    if match is None:
        raise StaleCursorError("the cursor is not one this inbox wrote")
    return _Cursor(inbox_id=match.group(1), change=int(match.group(2)), mark=int(match.group(3)))


_ValueT = TypeVar("_ValueT")


@pure
def _without(value_by_id: Mapping[str, _ValueT], notification_id: str) -> dict[str, _ValueT]:
    return {key: value for key, value in value_by_id.items() if key != notification_id}


def _new_state() -> InboxState:
    return InboxState(
        inbox_id=secrets.token_hex(_INBOX_ID_BYTES),
        counter=0,
        removal_mark=0,
        chat_read_by_chat_id={},
        view_report_by_id={},
        dismissal_by_id={},
        removal_by_id={},
        add_times=(),
    )


@pure
def _is_viewed_by_an_earlier_report(state: InboxState, notification_id: str, chat_id: str, sent_at: datetime) -> bool:
    """Whether a report held from before an entry arrived views it: a dismissal or a view of its id, or a look at
    its chat at or after it was sent."""
    if notification_id in state.dismissal_by_id or notification_id in state.view_report_by_id:
        return True
    chat_read = state.chat_read_by_chat_id.get(chat_id) if chat_id != "" else None
    return chat_read is not None and sent_at <= chat_read.looked_at


@pure
def _is_past_retention(metadata: EntryMetadata, now: datetime, settings: InboxSettings) -> bool:
    if metadata.viewed_at is None:
        return now - metadata.stored_at > timedelta(days=settings.unviewed_retention_days)
    return now - metadata.viewed_at > timedelta(days=settings.viewed_retention_days)


class _KeptEarlyReports(FrozenModel):
    """The remembered views and dismissals a sweep keeps."""

    view_report_by_id: dict[str, ViewReportRecord] = Field(description="The views kept")
    dismissal_by_id: dict[str, DismissalRecord] = Field(description="The dismissals kept")


@pure
def _keep_early_reports(state: InboxState, now: datetime, settings: InboxSettings) -> _KeptEarlyReports:
    """The views and dismissals reported within their days, and of those at most the cap, the most recently
    reported first; a dismissal's change number orders dismissals reported at the same time."""
    window = timedelta(days=settings.early_report_retention_days)
    recent_views = tuple(view for view in state.view_report_by_id.values() if now - view.reported_at <= window)
    recent_dismissals = tuple(
        dismissal for dismissal in state.dismissal_by_id.values() if now - dismissal.dismissed_at <= window
    )
    # Each report as (reported at, change number, whether a dismissal, id), the most recently reported first
    ranked = sorted(
        [(view.reported_at, 0, False, view.notification_id) for view in recent_views]
        + [
            (dismissal.dismissed_at, dismissal.change, True, dismissal.notification_id)
            for dismissal in recent_dismissals
        ],
        reverse=True,
    )
    kept = ranked[: settings.early_reports_kept]
    kept_view_ids = {notification_id for _, _, is_dismissal, notification_id in kept if not is_dismissal}
    kept_dismissal_ids = {notification_id for _, _, is_dismissal, notification_id in kept if is_dismissal}
    return _KeptEarlyReports(
        view_report_by_id={
            view.notification_id: view for view in recent_views if view.notification_id in kept_view_ids
        },
        dismissal_by_id={
            dismissal.notification_id: dismissal
            for dismissal in recent_dismissals
            if dismissal.notification_id in kept_dismissal_ids
        },
    )


@pure
def _keep_chat_reads(state: InboxState, now: datetime, settings: InboxSettings) -> dict[str, ChatReadRecord]:
    """The chat reads reported within their days, and of those at most the cap, the most recently reported first."""
    window = timedelta(days=settings.early_report_retention_days)
    recent_reads = sorted(
        (read for read in state.chat_read_by_chat_id.values() if now - read.reported_at <= window),
        key=lambda read: (read.reported_at, read.chat_id),
        reverse=True,
    )
    return {read.chat_id: read for read in recent_reads[: settings.chat_reads_kept]}


class _Reconciled(FrozenModel):
    """The entries and state after keeping per id only its record with the highest change number."""

    entry_by_id: dict[str, EntryMetadata] = Field(description="The entries kept, in arrival order")
    state: InboxState = Field(description="The state with every superseded record dropped")
    superseded_entry_ids: frozenset[str] = Field(description="Ids whose entry file a record superseded")


@pure
def _reconcile(entry_by_id: Mapping[str, EntryMetadata], state: InboxState) -> _Reconciled:
    """Keep per id only the record with the highest change number, whichever of an entry, a dismissal or a removal
    it is, so an id is in one list even after a call that failed between its writes (D16). A remembered view of an
    id held as an entry is dropped too, having served."""
    change_by_id: dict[str, int] = {}
    for notification_id, change in (
        *((notification_id, metadata.last_change) for notification_id, metadata in entry_by_id.items()),
        *((notification_id, dismissal.change) for notification_id, dismissal in state.dismissal_by_id.items()),
        *((notification_id, removal.change) for notification_id, removal in state.removal_by_id.items()),
    ):
        change_by_id[notification_id] = max(change, change_by_id.get(notification_id, 0))
    # On a tie, which only a damaged file could hold, an entry wins over a dismissal and a dismissal over a removal
    kept_entry_by_id = {
        notification_id: metadata
        for notification_id, metadata in entry_by_id.items()
        if metadata.last_change == change_by_id[notification_id]
    }
    kept_dismissal_by_id = {
        notification_id: dismissal
        for notification_id, dismissal in state.dismissal_by_id.items()
        if dismissal.change == change_by_id[notification_id] and notification_id not in kept_entry_by_id
    }
    reconciled_state = state.model_copy_update(
        to_update(state.field_ref().dismissal_by_id, kept_dismissal_by_id),
        to_update(
            state.field_ref().removal_by_id,
            {
                notification_id: removal
                for notification_id, removal in state.removal_by_id.items()
                if removal.change == change_by_id[notification_id]
                and notification_id not in kept_entry_by_id
                and notification_id not in kept_dismissal_by_id
            },
        ),
        to_update(
            state.field_ref().view_report_by_id,
            {
                notification_id: view
                for notification_id, view in state.view_report_by_id.items()
                if notification_id not in kept_entry_by_id
            },
        ),
    )
    return _Reconciled(
        entry_by_id=kept_entry_by_id,
        state=reconciled_state,
        superseded_entry_ids=frozenset(entry_by_id.keys() - kept_entry_by_id.keys()),
    )


class InboxStore(MutableModel):
    """The workspace's inbox: its entries, its reports and records, and the change numbers listings count by."""

    directory: Path = Field(frozen=True, description="The inbox's data directory")
    settings: SettingsFile = Field(frozen=True, description="The tunable values, read again when the file changes")
    clock: Callable[[], datetime] = Field(frozen=True, description="Answers the time now, in UTC")
    write_files: Callable[[Sequence[FileToWrite]], None] = Field(
        frozen=True, description="Writes a batch of files whole and durably; write_files_durably outside tests"
    )
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _state: InboxState = PrivateAttr(default_factory=_new_state)
    # The highest change number taken, which moves the moment a number is taken whether or not its write succeeds.
    _counter: int = PrivateAttr(default=0)
    _entry_by_id: dict[str, EntryMetadata] = PrivateAttr(default_factory=dict)
    # Ids whose entry file a later record superseded, or whose file a sweep failed to delete: the next sweep
    # deletes each file unless its id is held again.
    _superseded_entry_ids: frozenset[str] = PrivateAttr(default_factory=frozenset)

    @classmethod
    def open(cls, directory: Path, settings: SettingsFile, clock: Callable[[], datetime]) -> "InboxStore":
        """Read the inbox kept in ``directory``, writing nothing; an absent directory is an empty inbox."""
        return cls.open_with_file_writer(directory, settings, clock, write_files_durably)

    @classmethod
    def open_with_file_writer(
        cls,
        directory: Path,
        settings: SettingsFile,
        clock: Callable[[], datetime],
        write_files: Callable[[Sequence[FileToWrite]], None],
    ) -> "InboxStore":
        """As open, with the function every batch of files is written through."""
        store = cls(directory=directory, settings=settings, clock=clock, write_files=write_files)
        store._load()
        return store

    def _load(self) -> None:
        """Read the state and every entry file, keep per id only the record with the highest change number, and
        take new numbers above every number any of them holds (D16)."""
        state = self._read_state_file()
        stored_entries = self._read_all_entry_files()
        self._counter = max(
            (
                state.counter,
                state.removal_mark,
                *(stored.metadata.last_change for stored in stored_entries),
                *(dismissal.change for dismissal in state.dismissal_by_id.values()),
                *(removal.change for removal in state.removal_by_id.values()),
            )
        )
        entry_by_id = {
            stored.metadata.notification_id: stored.metadata
            for stored in sorted(stored_entries, key=lambda stored: stored.metadata.arrival_change)
        }
        self._apply_reconciled(_reconcile(entry_by_id, state))
        logger.debug("Opened the inbox with {} entries at change {}", len(self._entry_by_id), self._counter)

    def _apply_reconciled(self, reconciled: _Reconciled) -> None:
        self._entry_by_id = dict(reconciled.entry_by_id)
        self._state = reconciled.state
        self._superseded_entry_ids = self._superseded_entry_ids | reconciled.superseded_entry_ids

    def _read_back_entries(self, notification_ids: Sequence[str]) -> None:
        """After a call failed partway, take the entries it touched as they now are on disk, and keep per id only
        the record with the highest change number, as loading does, so memory matches what was written (D16)."""
        entry_by_id = dict(self._entry_by_id)
        for notification_id in notification_ids:
            if not (self._entries_directory / entry_file_name(notification_id)).exists():
                entry_by_id.pop(notification_id, None)
                continue
            stored = self._read_entry_file(notification_id)
            if stored is not None:
                entry_by_id[notification_id] = stored.metadata
        self._apply_reconciled(_reconcile(entry_by_id, self._state))

    def _read_state_file(self) -> InboxState:
        """The state file, or a new state when there is none; one that cannot be read starts a new inbox, which
        resets every client (D17)."""
        try:
            text = self._state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _new_state()
        except OSError as e:
            logger.warning(
                "Started a new inbox: {} cannot be read ({}); every client will be reset", STATE_FILE_NAME, e.strerror
            )
            return _new_state()
        try:
            return InboxState.model_validate_json(text)
        except ValidationError:
            logger.warning(
                "Started a new inbox: {} is not an inbox state; its chat reads, remembered views and dismissals and "
                "the adds of the last day are lost, and every client will be reset",
                STATE_FILE_NAME,
            )
            return _new_state()

    def _read_all_entry_files(self) -> tuple[StoredEntry, ...]:
        if not self._entries_directory.is_dir():
            return ()
        stored_entries: list[StoredEntry] = []
        for path in sorted(self._entries_directory.glob("*.json")):
            stored = self._read_entry_path(path)
            if stored is not None:
                stored_entries.append(stored)
        return tuple(stored_entries)

    def add(self, message: AgentMessage) -> AddAnswer:
        """Store a new agent message; an id already held changes nothing. Raises CapReachedError."""
        with self._lock:
            now = self.clock()
            held = self._entry_by_id.get(message.notification_id)
            if held is not None:
                logger.info("Kept the first copy of a repeated add of {}", message.notification_id)
                return AddAnswer(is_new=False, is_viewed=held.viewed_at is not None)
            daily_add_cap = self.settings.current().daily_add_cap
            recent_add_times = tuple(time for time in self._state.add_times if now - time < ADD_CAP_WINDOW)
            if len(recent_add_times) >= daily_add_cap:
                logger.warning("Refused the add of {}: CAP_REACHED at {}", message.notification_id, daily_add_cap)
                raise CapReachedError(limit=daily_add_cap)
            sent_at = min(message.sent_at, now)
            is_viewed = message.is_watched or _is_viewed_by_an_earlier_report(
                self._state, message.notification_id, message.chat_id, sent_at
            )
            change = self._take_change_number()
            metadata = EntryMetadata(
                notification_id=message.notification_id,
                chat_id=message.chat_id,
                sent_at=sent_at,
                stored_at=now,
                viewed_at=now if is_viewed else None,
                arrival_change=change,
                last_change=change,
            )
            content = EntryContent(
                title=message.title,
                message=message.message,
                destination=None if message.destination is None else dict(message.destination),
            )
            # The entry supersedes any record of its id, so the id stays in one list.
            state = self._state
            next_state = state.model_copy_update(
                to_update(state.field_ref().dismissal_by_id, _without(state.dismissal_by_id, message.notification_id)),
                to_update(state.field_ref().removal_by_id, _without(state.removal_by_id, message.notification_id)),
                to_update(
                    state.field_ref().view_report_by_id, _without(state.view_report_by_id, message.notification_id)
                ),
                to_update(state.field_ref().add_times, recent_add_times + (now,)),
            )
            self._commit((StoredEntry(metadata=metadata, content=content),), next_state)
            logger.info("Stored {} as a new entry, {}", message.notification_id, "viewed" if is_viewed else "unviewed")
            return AddAnswer(is_new=True, is_viewed=is_viewed)

    def read_chat(self, chat_id: str, looked_at: datetime) -> ViewedCountAnswer:
        """View each unviewed entry of the chat sent at or before the look, and keep the latest look, so an entry
        arriving later that was sent at or before it is stored viewed. A chat id of '' names no chat."""
        if chat_id == "":
            logger.warning("Ignored a chat read that names no chat")
            return ViewedCountAnswer(viewed_count=0)
        with self._lock:
            # The time is read under the lock, so no add can store an entry after it and before the view.
            now = self.clock()
            look = min(looked_at, now)
            state = self._state
            held_read = state.chat_read_by_chat_id.get(chat_id)
            is_later_look = held_read is None or look > held_read.looked_at
            ids_to_view = tuple(
                notification_id
                for notification_id, metadata in self._entry_by_id.items()
                if metadata.chat_id == chat_id and metadata.viewed_at is None and metadata.sent_at <= look
            )
            if not is_later_look and len(ids_to_view) == 0:
                logger.info("Changed nothing for a chat read of {} no later than the one held", chat_id)
                return ViewedCountAnswer(viewed_count=0)
            # The first commit keeps the look with its first chunk, so an entry arriving between chunks that was
            # sent at or before the look is stored viewed.
            entry_writes = self._viewed_copies(ids_to_view[:MAX_ENTRIES_PER_COMMIT], now)
            chat_read_by_chat_id = (
                {
                    **state.chat_read_by_chat_id,
                    chat_id: ChatReadRecord(chat_id=chat_id, looked_at=look, reported_at=now),
                }
                if is_later_look
                else state.chat_read_by_chat_id
            )
            next_state = state.model_copy_update(
                to_update(state.field_ref().chat_read_by_chat_id, chat_read_by_chat_id)
            )
            self._commit(entry_writes, next_state)
        for stored in entry_writes:
            logger.info("Viewed {} by a chat read of {}", stored.metadata.notification_id, chat_id)
        viewed_count = len(entry_writes)
        for chunk_start in range(MAX_ENTRIES_PER_COMMIT, len(ids_to_view), MAX_ENTRIES_PER_COMMIT):
            chunk = ids_to_view[chunk_start : chunk_start + MAX_ENTRIES_PER_COMMIT]
            viewed_count = viewed_count + self._view_in_one_commit(chunk, f"a chat read of {chat_id}")
        return ViewedCountAnswer(viewed_count=viewed_count)

    def view_by_workspace(self, notification_id: str) -> ViewedCountAnswer:
        """View a held entry; remember an id not held, unlisted, so an entry arriving with it is stored viewed."""
        with self._lock:
            now = self.clock()
            held = self._entry_by_id.get(notification_id)
            if held is not None and held.viewed_at is not None:
                logger.info("Changed nothing for a view of {}, already viewed", notification_id)
                return ViewedCountAnswer(viewed_count=0)
            state = self._state
            if held is not None:
                entry_writes = self._viewed_copies((notification_id,), now)
                self._commit(entry_writes, state)
                logger.info("Viewed {} by a view inside the workspace", notification_id)
                return ViewedCountAnswer(viewed_count=len(entry_writes))
            view_report = ViewReportRecord(notification_id=notification_id, reported_at=now)
            next_state = state.model_copy_update(
                to_update(
                    state.field_ref().view_report_by_id, {**state.view_report_by_id, notification_id: view_report}
                )
            )
            self._commit((), next_state)
            logger.info("Remembered a view of {}, which is not held", notification_id)
            return ViewedCountAnswer(viewed_count=0)

    def dismiss(self, notification_ids: Sequence[str]) -> DismissAnswer:
        """View each named unviewed entry and remember each id with no entry as dismissed, each a change of its own
        in the order given; an id named twice counts once."""
        with self._lock:
            now = self.clock()
            state = self._state
            entry_writes: list[StoredEntry] = []
            dismissal_by_id = dict(state.dismissal_by_id)
            removal_by_id = dict(state.removal_by_id)
            dismissed_ids: list[str] = []
            for notification_id in dict.fromkeys(notification_ids):
                held = self._entry_by_id.get(notification_id)
                if held is None:
                    dismissal_by_id[notification_id] = DismissalRecord(
                        notification_id=notification_id, change=self._take_change_number(), dismissed_at=now
                    )
                    # The dismissal supersedes the removal of the id's earlier entry or dismissal.
                    removal_by_id.pop(notification_id, None)
                    dismissed_ids.append(notification_id)
                elif held.viewed_at is None:
                    entry_writes.extend(self._viewed_copies((notification_id,), now))
                else:
                    logger.info("Changed nothing for a dismissal of {}, already viewed", notification_id)
            next_state = state.model_copy_update(
                to_update(state.field_ref().dismissal_by_id, dismissal_by_id),
                to_update(state.field_ref().removal_by_id, removal_by_id),
            )
            self._commit(entry_writes, next_state)
            for stored in entry_writes:
                logger.info("Viewed {} by a dismissal", stored.metadata.notification_id)
            for notification_id in dismissed_ids:
                logger.info("Remembered a dismissal of {}, which is not held", notification_id)
            return DismissAnswer(viewed_count=len(entry_writes), dismissed_count=len(dismissed_ids))

    def dismiss_all(self, listed_through: str) -> DismissAllAnswer:
        """View each unviewed entry that arrived at or before the cursor's change, which the client was shown; ''
        views nothing. A cursor of another inbox, or ahead of this one, views nothing and answers a reset (D7).
        Raises StaleCursorError for a cursor this app did not write."""
        if listed_through == "":
            logger.info("Changed nothing for a dismissal of all listed from the start")
            return DismissAllAnswer(viewed_count=0, is_reset=False)
        cursor = _read_cursor(listed_through)
        with self._lock:
            if cursor.inbox_id != self._state.inbox_id or cursor.change > self._counter:
                logger.info("Changed nothing for a dismissal of all through a cursor of another inbox or ahead")
                return DismissAllAnswer(viewed_count=0, is_reset=True)
            # Fixed now: an entry arriving later takes a number above the counter, so above the cursor's.
            ids_to_view = tuple(
                metadata.notification_id
                for metadata in sorted(self._entry_by_id.values(), key=lambda metadata: metadata.arrival_change)
                if metadata.viewed_at is None and metadata.arrival_change <= cursor.change
            )
        if len(ids_to_view) == 0:
            logger.info("Changed nothing for a dismissal of all through change {}", cursor.change)
            return DismissAllAnswer(viewed_count=0, is_reset=False)
        viewed_count = 0
        for chunk_start in range(0, len(ids_to_view), MAX_ENTRIES_PER_COMMIT):
            chunk = ids_to_view[chunk_start : chunk_start + MAX_ENTRIES_PER_COMMIT]
            viewed_count = viewed_count + self._view_in_one_commit(chunk, "a dismissal of all")
        return DismissAllAnswer(viewed_count=viewed_count, is_reset=False)

    def _view_in_one_commit(self, notification_ids: Sequence[str], viewed_by: str) -> int:
        """View those of the ids still held and unviewed in one commit under one hold of the lock, answering how
        many it viewed. The time is read before the lock is taken, so a caller viewing in chunks lets other calls
        in between them."""
        now = self.clock()
        with self._lock:
            ids_to_view = tuple(
                notification_id
                for notification_id in notification_ids
                if (metadata := self._entry_by_id.get(notification_id)) is not None and metadata.viewed_at is None
            )
            if len(ids_to_view) == 0:
                return 0
            entry_writes = self._viewed_copies(ids_to_view, now)
            self._commit(entry_writes, self._state)
        for stored in entry_writes:
            logger.info("Viewed {} by {}", stored.metadata.notification_id, viewed_by)
        return len(entry_writes)

    def sweep(self) -> None:
        """Remove entries past retention, drop expired and excess reports (a dismissal becoming a removal), forget
        removal records past their 7 days (raising the mark) and prune the adds older than 24 hours (D30). The state
        is written before any entry file is deleted."""
        with self._lock:
            now = self.clock()
            settings = self.settings.current()
            state = self._state

            # Forget removal records past their days, raising the mark to the highest change forgotten
            kept_removal_by_id = {
                notification_id: removal
                for notification_id, removal in state.removal_by_id.items()
                if now - removal.removed_at <= REMOVAL_RECORD_RETENTION
            }
            removal_mark = max(
                (
                    state.removal_mark,
                    *(
                        removal.change
                        for notification_id, removal in state.removal_by_id.items()
                        if notification_id not in kept_removal_by_id
                    ),
                )
            )

            # Choose the entries past retention and the reports to drop; each dropped dismissal becomes a removal
            removed_entry_ids = tuple(
                notification_id
                for notification_id, metadata in self._entry_by_id.items()
                if _is_past_retention(metadata, now, settings)
            )
            kept_reports = _keep_early_reports(state, now, settings)
            removed_dismissal_ids = tuple(
                notification_id
                for notification_id in state.dismissal_by_id
                if notification_id not in kept_reports.dismissal_by_id
            )
            removal_by_id = dict(kept_removal_by_id)
            for notification_id in removed_entry_ids + removed_dismissal_ids:
                removal_by_id[notification_id] = RemovalRecord(
                    notification_id=notification_id, change=self._take_change_number(), removed_at=now
                )

            next_state = state.model_copy_update(
                to_update(state.field_ref().removal_mark, removal_mark),
                to_update(state.field_ref().removal_by_id, removal_by_id),
                to_update(state.field_ref().dismissal_by_id, kept_reports.dismissal_by_id),
                to_update(state.field_ref().view_report_by_id, kept_reports.view_report_by_id),
                to_update(state.field_ref().chat_read_by_chat_id, _keep_chat_reads(state, now, settings)),
                to_update(
                    state.field_ref().add_times, tuple(time for time in state.add_times if now - time < ADD_CAP_WINDOW)
                ),
            )
            if next_state != state:
                self._commit((), next_state)
            for notification_id in removed_entry_ids:
                del self._entry_by_id[notification_id]
                logger.info("Removed {} by retention", notification_id)
            for notification_id in removed_dismissal_ids:
                logger.info("Removed the dismissal of {}, past its days or the cap", notification_id)
            superseded_ids = tuple(
                notification_id
                for notification_id in self._superseded_entry_ids
                if notification_id not in self._entry_by_id
            )
            self._superseded_entry_ids = frozenset(self._delete_entry_files(removed_entry_ids + superseded_ids))
            logger.debug("Swept the inbox: the removal mark is {}", removal_mark)

    def _delete_entry_files(self, notification_ids: Sequence[str]) -> tuple[str, ...]:
        """Delete the entry file of each id, answering the ids whose file could not be deleted."""
        undeleted_ids: list[str] = []
        for notification_id in notification_ids:
            path = self._entries_directory / entry_file_name(notification_id)
            try:
                path.unlink(missing_ok=True)
            except OSError as e:
                logger.warning(
                    "Failed to delete the entry file {} ({}); the next sweep tries again", path.name, e.strerror
                )
                undeleted_ids.append(notification_id)
        return tuple(undeleted_ids)

    def list(self, after: str, limit: int) -> ListAnswer:
        """Each id changed after the cursor, once, as it now stands, oldest change first. Writes nothing. Raises
        StaleCursorError for a cursor this app did not write."""
        with self._lock:
            mark = self._state.removal_mark
            cursor = (
                _Cursor(inbox_id=self._state.inbox_id, change=0, mark=mark) if after == "" else _read_cursor(after)
            )
            is_reset = self._is_reset(cursor)
            listed_after = 0 if is_reset else cursor.change
            changes = heapq.nsmallest(limit + 1, self._changes_after(listed_after))
            listed = changes[:limit]
            entries: list[EntryView] = []
            dismissals: list[DismissalView] = []
            removals: list[str] = []
            for _, kind, notification_id in listed:
                match kind:
                    case _ChangeKind.ENTRY:
                        entry_view = self._read_entry_view(notification_id)
                        if entry_view is not None:
                            entries.append(entry_view)
                    case _ChangeKind.DISMISSAL:
                        dismissal = self._state.dismissal_by_id[notification_id]
                        dismissals.append(
                            DismissalView(notification_id=notification_id, dismissed_at=dismissal.dismissed_at)
                        )
                    case _ChangeKind.REMOVAL:
                        removals.append(notification_id)
                    case _ as unreachable:
                        assert_never(unreachable)
            next_change = listed[-1][0] if listed else listed_after
            if is_reset:
                logger.info("Listed from the start for a cursor of another inbox, ahead, or past a removal forgotten")
            return ListAnswer(
                entries=tuple(entries),
                dismissals=tuple(dismissals),
                removals=tuple(removals),
                next_cursor=format_cursor(self._state.inbox_id, next_change, mark),
                has_more=len(changes) > limit,
                is_reset=is_reset,
            )

    def _is_reset(self, cursor: _Cursor) -> bool:
        """Whether a cursor's holder must drop what it holds: it names another inbox, is ahead of this one, or missed
        a removal whose record was forgotten since it was answered (D6)."""
        mark = self._state.removal_mark
        return (
            cursor.inbox_id != self._state.inbox_id
            or cursor.change > self._counter
            or (mark > cursor.change and mark > cursor.mark)
        )

    def _changes_after(self, change: int) -> Iterator[tuple[int, _ChangeKind, str]]:
        for notification_id, metadata in self._entry_by_id.items():
            if metadata.last_change > change:
                yield (metadata.last_change, _ChangeKind.ENTRY, notification_id)
        for notification_id, dismissal in self._state.dismissal_by_id.items():
            if dismissal.change > change:
                yield (dismissal.change, _ChangeKind.DISMISSAL, notification_id)
        for notification_id, removal in self._state.removal_by_id.items():
            if removal.change > change:
                yield (removal.change, _ChangeKind.REMOVAL, notification_id)

    def _read_entry_view(self, notification_id: str) -> EntryView | None:
        stored = self._read_entry_file(notification_id)
        if stored is None:
            return None
        metadata = self._entry_by_id[notification_id]
        return EntryView(
            notification_id=notification_id,
            chat_id=metadata.chat_id,
            title=stored.content.title,
            message=stored.content.message,
            destination=stored.content.destination,
            sent_at=metadata.sent_at,
            stored_at=metadata.stored_at,
            viewed_at=metadata.viewed_at,
        )

    def _viewed_copies(self, notification_ids: Sequence[str], now: datetime) -> tuple[StoredEntry, ...]:
        """Each held entry viewed now, never before it was stored, each taking a change number of its own in the
        order given. An entry whose file cannot be read is passed over, and stays unviewed."""
        viewed: list[StoredEntry] = []
        for notification_id in notification_ids:
            stored = self._read_entry_file(notification_id)
            if stored is None:
                continue
            metadata = stored.metadata
            viewed_metadata = metadata.model_copy_update(
                # A clock read before the lock, or stepped back, could otherwise put the view before the store.
                to_update(metadata.field_ref().viewed_at, max(now, metadata.stored_at)),
                to_update(metadata.field_ref().last_change, self._take_change_number()),
            )
            viewed.append(stored.model_copy_update(to_update(stored.field_ref().metadata, viewed_metadata)))
        return tuple(viewed)

    def _take_change_number(self) -> int:
        self._counter = self._counter + 1
        return self._counter

    @property
    def _entries_directory(self) -> Path:
        return self.directory / ENTRIES_DIRECTORY_NAME

    @property
    def _state_path(self) -> Path:
        return self.directory / STATE_FILE_NAME

    def _read_entry_file(self, notification_id: str) -> StoredEntry | None:
        return self._read_entry_path(self._entries_directory / entry_file_name(notification_id))

    def _read_entry_path(self, path: Path) -> StoredEntry | None:
        """The entry a file holds, or None, logged by the file's name alone, for a file that cannot be read, is not
        an entry, or names an id whose file name is another (D17)."""
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            logger.warning("Passed over the entry file {}: it cannot be read ({})", path.name, e.strerror)
            return None
        try:
            stored = StoredEntry.model_validate_json(text)
        except ValidationError:
            logger.warning("Passed over the entry file {}: it is not an entry", path.name)
            return None
        if entry_file_name(stored.metadata.notification_id) != path.name:
            logger.warning("Passed over the entry file {}: the id it names has another file name", path.name)
            return None
        return stored

    def _commit(self, entry_writes: Sequence[StoredEntry], next_state: InboxState) -> None:
        """Write the entry files as one batch, durable before the state is written, then the state once, then move
        memory to match."""
        written_state = next_state.model_copy_update(to_update(next_state.field_ref().counter, self._counter))
        entry_files = tuple(
            FileToWrite(
                path=self._entries_directory / entry_file_name(stored.metadata.notification_id),
                text=stored.model_dump_json(),
            )
            for stored in entry_writes
        )
        try:
            if entry_files:
                self.write_files(entry_files)
            self.write_files((FileToWrite(path=self._state_path, text=written_state.model_dump_json()),))
        except OSError as e:
            logger.warning(
                "Failed to write the inbox's files ({}); reading back the entries the call changed", e.strerror
            )
            self._read_back_entries(tuple(stored.metadata.notification_id for stored in entry_writes))
            raise InboxStorageError(f"cannot write the inbox's files ({e.strerror})") from e
        self._state = written_state
        for stored in entry_writes:
            self._entry_by_id[stored.metadata.notification_id] = stored.metadata
        self._superseded_entry_ids = self._superseded_entry_ids - {
            stored.metadata.notification_id for stored in entry_writes
        }
