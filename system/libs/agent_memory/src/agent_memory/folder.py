"""The one way in to the memory folder: its notes, the changes agents made to them, and the user's own edits.

Every method holds the folder's file lock while it works, reads included, so the chat app and the Memory app (two
processes) never see one another's write halfway. Agents write the folder without the lock; what they changed is
worked out again under the lock each time it is recorded, and every edit the user makes through this class moves
the last-seen copy past what it wrote, so a user's edit is never taken for an agent's.
"""

import fcntl
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from typing import Final

from pydantic import Field

from agent_memory.changes import ChangeHistory
from agent_memory.changes import adopted_by_notes_of_held_lines
from agent_memory.changes import change_kind
from agent_memory.changes import change_title
from agent_memory.changes import changed_keys
from agent_memory.changes import changed_since
from agent_memory.changes import converted_note_id
from agent_memory.changes import is_folded_into
from agent_memory.changes import kept_conversions
from agent_memory.changes import kept_removals
from agent_memory.changes import merge_files
from agent_memory.changes import next_change_id
from agent_memory.changes import note_part
from agent_memory.changes import records_holding_index_line
from agent_memory.changes import renamed_change
from agent_memory.changes import text_removed_change
from agent_memory.changes import with_adopter_renamed
from agent_memory.changes import with_converted_note_renamed
from agent_memory.changes import with_key_moved
from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangePlace
from agent_memory.data_types import ChangedFile
from agent_memory.data_types import ConvertedLine
from agent_memory.data_types import MemoryChange
from agent_memory.data_types import Note
from agent_memory.data_types import NoteDraft
from agent_memory.data_types import RemovedNote
from agent_memory.errors import ChangeNotFoundError
from agent_memory.errors import ChangedSinceError
from agent_memory.errors import IndexBusyError
from agent_memory.errors import MemoryReadOnlyError
from agent_memory.errors import NoteNotFoundError
from agent_memory.errors import UndoNotOfferedError
from agent_memory.index_lines import INDEX_ONLY_KEY
from agent_memory.index_lines import index_text_lines
from agent_memory.index_lines import split_lines
from agent_memory.notes import NoteFiles
from agent_memory.notes import check_draft
from agent_memory.notes import check_version
from agent_memory.notes import loose_lines
from agent_memory.notes import loose_note_id
from agent_memory.paths import INDEX_FILE_NAME
from agent_memory.paths import MemoryPaths
from agent_memory.paths import NOTE_SUFFIX
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel

_READ_ONLY_REFUSAL: Final[str] = "This is a preview; memories are changed from the live workspace."
_INDEX_BUSY_REFUSAL: Final[str] = "The memory index kept changing, so nothing was saved. Try again."
# How many times a call converts and reads again when an agent keeps writing new lines into the index meanwhile.
_MAX_CONVERSION_ATTEMPTS: Final[int] = 5


def _key_of(note_file: str | None) -> str:
    return INDEX_ONLY_KEY if note_file is None else note_file


def _note_file_of(key: str) -> str | None:
    return None if key == INDEX_ONLY_KEY else key


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _line_of(note: Note) -> str | None:
    """The index line a note written straight into the index is; None for a note in a file."""
    return note.raw if note.is_index_only else None


class MemoryFolder(MutableModel):
    """The memory folder's notes and change history, behind the folder's file lock."""

    is_read_only: bool = Field(
        default=False,
        frozen=True,
        description="A preview's folder: reads work and create nothing, the lock file included; every change refuses",
    )
    paths: MemoryPaths = Field(frozen=True, description="Where the notes and the library's state live")

    @property
    def _notes(self) -> NoteFiles:
        return NoteFiles(memory_dir=self.paths.memory_dir)

    @property
    def _history(self) -> ChangeHistory:
        return ChangeHistory(paths=self.paths)

    @contextmanager
    def _locked(self) -> Generator[None, None, None]:
        """Hold the folder's lock for the block. A read-only folder locks the file if it is there and reads without
        it if not, since it may create nothing."""
        lock_path = self.paths.lock_path
        if self.is_read_only and not lock_path.is_file():
            yield
            return
        if not self.is_read_only:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("r" if self.is_read_only else "a") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield

    def _refuse_if_read_only(self) -> None:
        if self.is_read_only:
            raise MemoryReadOnlyError(_READ_ONLY_REFUSAL)

    # Finding and recording the agents' changes

    def has_last_seen(self) -> bool:
        with self._locked():
            return self._history.read_last_seen() is not None

    def adopt(self) -> None:
        """Take the folder as it is as last seen, recording nothing, once every note written straight into the index
        has a file of its own."""
        self._refuse_if_read_only()
        with self._locked():
            self._history.write_last_seen(self._folder_converted(kept_line=None))

    def _folder_converted(self, kept_line: str | None) -> dict[str, str]:
        """Convert every note written straight into the index but ``kept_line`` (the one a user's edit acts on),
        then read the folder; again while the read still holds such a line (an agent wrote one meanwhile), at most
        ``_MAX_CONVERSION_ATTEMPTS`` times, then IndexBusyError. Answers the read."""
        for _ in range(_MAX_CONVERSION_ATTEMPTS):
            self._convert_loose_lines(kept_line=kept_line)
            current = self._notes.read_folder()
            if not any(line != kept_line for line in loose_lines(current.get(INDEX_FILE_NAME))):
                return current
        raise IndexBusyError(_INDEX_BUSY_REFUSAL)

    def _last_seen_and_folder_converted(self, kept_line: str | None) -> tuple[dict[str, str], dict[str, str]]:
        """The last-seen copy (the converted read itself when there is none yet) and the converted read of
        ``_folder_converted``, the only one a caller records from or takes as its ``before``."""
        current = self._folder_converted(kept_line=kept_line)
        last_seen = self._history.read_last_seen()
        if last_seen is None:
            self._history.write_last_seen(current)
            return dict(current), current
        return last_seen, current

    def convert_loose_lines(self) -> tuple[str, ...]:
        """Give every note written straight into the index a file of its own; answers the note files written.

        ``adopt``, ``record`` and every user's write convert first themselves, and take only a read that holds no
        such line but the one a user's edit acts on (which that edit clears or hands to its new file). Whatever is
        stored as the last-seen copy leaves such lines out (``ChangeHistory.write_last_seen``), so one an agent writes
        meanwhile stays pending until a conversion takes it.
        """
        self._refuse_if_read_only()
        with self._locked():
            return self._convert_loose_lines(kept_line=None)

    def _convert_loose_lines(self, kept_line: str | None) -> tuple[str, ...]:
        """Convert every note written straight into the index but ``kept_line`` (one a user's edit acts on), under
        the lock the caller holds; answers the note files written.

        The records already holding a converted line (a user's edit that acted on it, and failed, recorded it) become
        its new note's, so removing the note clears every record of the line. The last-seen copy never held the line,
        so each new file is then pending, and recorded as an agent's new note. Each conversion is logged, so the id the
        line was listed under still finds the note it became.
        """
        note_file_by_line = self._notes.convert_loose_lines(kept_line=kept_line)
        if not note_file_by_line:
            return ()
        self._let_notes_adopt_the_records_of_their_lines(note_file_by_line)
        now = _now()
        converted = tuple(
            ConvertedLine(
                line_note_id=loose_note_id(line), note_id=NoteId(file_name.removesuffix(NOTE_SUFFIX)), converted_at=now
            )
            for line, file_name in note_file_by_line.items()
        )
        self._write_kept_conversions((*self._history.read_conversions(), *converted))
        return tuple(note_file_by_line.values())

    def _write_kept_conversions(self, conversions: Sequence[ConvertedLine]) -> None:
        """Write the conversions of the retention window whose notes are still there."""
        note_ids = {note.id for note in self._notes.list_notes() if not note.is_index_only}
        self._history.write_conversions(kept_conversions(conversions, _now(), note_ids))

    def _found(self, note_id: NoteId) -> Note:
        """The note listed as ``note_id``, or, for a note written straight into the index and given a file of its own
        since it was listed, the note it became."""
        notes = self._notes.list_notes()
        wanted = (
            note_id
            if any(note.id == note_id for note in notes)
            else converted_note_id(self._history.read_conversions(), note_id)
        )
        found = next((note for note in notes if note.id == wanted), None)
        if found is None:
            raise NoteNotFoundError(note_id)
        return found

    def pending(self) -> tuple[str | None, ...]:
        """The note files that differ from the last-seen copy, None for the index's other lines; empty before the
        folder was first taken as it is."""
        with self._locked():
            last_seen = self._history.read_last_seen()
            if last_seen is None:
                return ()
            return tuple(_note_file_of(key) for key in changed_keys(last_seen, self._notes.read_folder()))

    def record(self, note_file: str | None, place: ChangePlace | None) -> MemoryChange | None:
        """Record what changed in the note since it was last seen, worked out again under the lock; None when
        nothing differs any more, or when the change folded into one it put back as it was."""
        self._refuse_if_read_only()
        with self._locked():
            last_seen, current = self._last_seen_and_folder_converted(kept_line=None)
            change, moved = self._record_part(_key_of(note_file), place, last_seen, current)
            self._history.write_last_seen(moved)
            return change

    def _record_part(
        self, key: str, place: ChangePlace | None, last_seen: Mapping[str, str], current: Mapping[str, str]
    ) -> tuple[MemoryChange | None, dict[str, str]]:
        """Record one note's part of the difference between ``last_seen`` and ``current``; answers the record (None
        when there is none) and the last-seen copy moved past that part."""
        part = note_part(last_seen, current, key)
        if not part:
            return None, dict(last_seen)
        note_file = _note_file_of(key)
        change_ids = self._history.change_ids()
        newest = self._history.newest_change_of(note_file, change_ids)
        title = change_title(note_file, last_seen, current)
        if newest is not None and is_folded_into(newest, place):
            change = self._fold(newest, part, title)
        else:
            change = self._new_change(note_file, place, part, title, change_ids)
        return change, with_key_moved(last_seen, current, key)

    def _fold(self, newest: MemoryChange, part: tuple[ChangedFile, ...], title: str) -> MemoryChange | None:
        files = merge_files(newest.files, part)
        if not files:
            self._history.delete_change(newest.change_id)
            return None
        folded = newest.model_copy_update(
            to_update(newest.field_ref().files, files),
            to_update(newest.field_ref().kind, change_kind(files, newest.note_file)),
            to_update(newest.field_ref().title, title),
        )
        self._history.write_change(folded)
        return folded

    def _new_change(
        self,
        note_file: str | None,
        place: ChangePlace | None,
        part: tuple[ChangedFile, ...],
        title: str,
        change_ids: Sequence[MemoryChangeId],
    ) -> MemoryChange:
        now = _now()
        change = MemoryChange(
            change_id=MemoryChangeId(next_change_id(change_ids[-1] if change_ids else None, now)),
            changed_at=now,
            kind=change_kind(part, note_file),
            title=title,
            note_file=note_file,
            place=place,
            files=part,
            undone_at=None,
            is_text_removed=False,
        )
        self._history.write_change(change)
        self._history.drop_oldest_changes([*change_ids, change.change_id])
        return change

    def list_changes(self) -> tuple[MemoryChange, ...]:
        """Every recorded change, oldest first."""
        with self._locked():
            return self._history.list_changes()

    def get_change(self, change_id: MemoryChangeId) -> MemoryChange:
        """The change recorded as ``change_id``, read alone; ChangeNotFoundError when there is none."""
        with self._locked():
            change = self._history.read_change(change_id)
        if change is None:
            raise ChangeNotFoundError(change_id)
        return change

    # The user's own edits

    def _record_and_move_past(
        self, last_seen: Mapping[str, str], before: Mapping[str, str], renamed: tuple[str, str] | None
    ) -> None:
        """After a user's write that turned the folder from ``before`` into what it is now: record, with no chat, any
        agent's change to a note the write touched that was not recorded yet; let the records and the conversion of a
        renamed note follow it; and move the last-seen copy past what the write did."""
        after = self._notes.read_folder()
        touched = changed_keys(before, after)
        seen = dict(last_seen)
        for key in touched:
            _, seen = self._record_part(key, None, seen, before)
        if renamed is not None:
            old_file_name, new_file_name = renamed
            for change in self._history.list_changes():
                if change.note_file == old_file_name:
                    self._history.write_change(renamed_change(change, old_file_name, new_file_name))
                elif old_file_name in change.adopted_by_note_files:
                    self._history.write_change(with_adopter_renamed(change, old_file_name, new_file_name))
            conversions = self._history.read_conversions()
            if conversions:
                self._history.write_conversions(
                    with_converted_note_renamed(
                        conversions,
                        old_file_name.removesuffix(NOTE_SUFFIX),
                        NoteId(new_file_name.removesuffix(NOTE_SUFFIX)),
                    )
                )
        for key in touched:
            seen = with_key_moved(seen, after, key)
        self._history.write_last_seen(seen)

    def undo(self, change_id: MemoryChangeId, is_forced: bool) -> MemoryChange:
        """Put back the note's file and index lines as they were before the change.

        Refused (UndoNotOfferedError) for a change that added a note or whose text was removed; refused
        (ChangedSinceError) when the note changed again since, unless ``is_forced``.
        """
        self._refuse_if_read_only()
        with self._locked():
            change = self._history.read_change(change_id)
            if change is None:
                raise ChangeNotFoundError(change_id)
            if change.kind is ChangeKind.ADDED or change.is_text_removed:
                raise UndoNotOfferedError(f"The change to {change.title!r} cannot be undone.")
            if change.undone_at is not None:
                return change
            last_seen, before = self._last_seen_and_folder_converted(kept_line=None)
            moved_on = changed_since(change, before)
            if moved_on and not is_forced:
                raise ChangedSinceError(moved_on)
            # The note's file goes back first, as every other write does, then its index lines. Whatever the undo
            # left on disk is the user's, even when it failed partway.
            try:
                for item in sorted(change.files, key=_is_index_part):
                    if item.is_index_lines:
                        self._notes.put_index_lines_back(_key_of(change.note_file), split_lines(item.before))
                    else:
                        self._notes.put_file_back(item.name, item.before)
            finally:
                self._record_and_move_past(last_seen, before, renamed=None)
            undone = change.model_copy_update(to_update(change.field_ref().undone_at, _now()))
            self._history.write_change(undone)
            return undone

    def list_notes(self) -> tuple[Note, ...]:
        with self._locked():
            return self._notes.list_notes()

    def get_note(self, note_id: NoteId) -> Note:
        """The note listed as ``note_id``, or the note it became if it was a line of the index given a file since."""
        with self._locked():
            return self._found(note_id)

    def create_note(self, draft: NoteDraft) -> Note:
        self._refuse_if_read_only()
        # A refused draft writes nothing, so it is refused before any line of the index is converted.
        check_draft(draft)
        with self._locked():
            last_seen, before = self._last_seen_and_folder_converted(kept_line=None)
            # Whatever the write left on disk is the user's, even when it failed partway.
            try:
                return self._notes.create(draft)
            finally:
                self._record_and_move_past(last_seen, before, renamed=None)

    def update_note(self, note_id: NoteId, version: NoteVersion, draft: NoteDraft) -> Note:
        """Save the user's draft over the note at ``version``; a new title renames its file, and its records follow."""
        self._refuse_if_read_only()
        check_draft(draft)
        with self._locked():
            note = self._found(note_id)
            # A refused save writes nothing, so it is refused before any line of the index is converted.
            check_version(note, version)
            self._notes.check_readable(note)
            last_seen, before = self._last_seen_and_folder_converted(kept_line=_line_of(note))
            saved: Note | None = None
            # Whatever the write left on disk is the user's, even when it failed partway.
            try:
                saved = self._notes.update(note.id, version, draft)
            finally:
                is_renamed = saved is not None and bool(note.file_name) and saved.file_name != note.file_name
                self._record_and_move_past(
                    last_seen, before, renamed=(note.file_name, saved.file_name) if saved and is_renamed else None
                )
            if note.is_index_only:
                self._let_notes_adopt_the_records_of_their_lines({note.raw: saved.file_name})
            return saved

    def _let_notes_adopt_the_records_of_their_lines(self, note_file_by_line: Mapping[str, str]) -> None:
        """Mark every record whose index lines held a line written straight into the index, now the note file
        ``note_file_by_line`` names for it, as that note's, so removing the note clears them too."""
        for change in self._history.list_changes():
            adopted = adopted_by_notes_of_held_lines(change, note_file_by_line)
            if adopted != change:
                self._history.write_change(adopted)

    def remove_note(self, note_id: NoteId, version: NoteVersion) -> None:
        """Remove the note and its index line for good, clearing its text from every record of it."""
        self._refuse_if_read_only()
        with self._locked():
            note = self._found(note_id)
            # A refused removal writes nothing, so it is refused before any line of the index is converted.
            check_version(note, version)
            last_seen, before = self._last_seen_and_folder_converted(kept_line=_line_of(note))
            # The index line goes before the file, so a removal that fails keeps the note; once its file (or, for a
            # note written straight into the index, its line) is gone, the note is removed even if the call raised.
            try:
                self._notes.remove(note.id, version)
            finally:
                self._record_and_move_past(last_seen, before, renamed=None)
                if self._is_gone(note):
                    self._forget(note)

    def _is_gone(self, note: Note) -> bool:
        if note.is_index_only:
            return note.raw not in index_text_lines(self._notes.read_folder().get(INDEX_FILE_NAME, ""))
        return not (self.paths.memory_dir / note.file_name).exists()

    def _forget(self, note: Note) -> None:
        """Clear a removed note's text from every record of it, and its name from the conversions, and list its
        removal."""
        changes = self._history.list_changes()
        records = (
            records_holding_index_line(changes, note.raw)
            if note.is_index_only
            else tuple(
                change
                for change in changes
                if change.note_file == note.file_name or note.file_name in change.adopted_by_note_files
            )
        )
        for change in records:
            if not change.is_text_removed:
                self._history.write_change(text_removed_change(change))
        conversions = self._history.read_conversions()
        if conversions:
            self._write_kept_conversions(conversions)
        now = _now()
        removal = RemovedNote(title=note.title, note_file=note.file_name or INDEX_FILE_NAME, removed_at=now)
        self._history.write_removals(kept_removals((*self._history.read_removals(), removal), now))

    def removed_since(self, moment: datetime) -> tuple[RemovedNote, ...]:
        """The notes the user removed after ``moment``, newest first."""
        with self._locked():
            removals = self._history.read_removals()
        return tuple(
            sorted((removal for removal in removals if removal.removed_at > moment), key=_removal_time, reverse=True)
        )


def _is_index_part(item: ChangedFile) -> bool:
    return item.is_index_lines


def _removal_time(removal: RemovedNote) -> datetime:
    return removal.removed_at
