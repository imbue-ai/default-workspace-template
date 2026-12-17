"""Working out what changed in the memory folder since it was last seen, one note at a time, and keeping the record.

A change belongs to one note: its file, and its own lines of the index (``MEMORY.md``), so a note and its index
line are shown and undone together. The index's other lines (headings, notes written straight into it) are the
changes of no note. What a change is compared against is the last-seen copy of the folder, which moves past a
note's part once that part is recorded, or once the user's own edit wrote it, so another note's change stays
pending.

On disk, under the library's state (``data/.apps/memory/``): ``last_seen.json``, ``changes/<change id>.json`` (the
newest ``MAX_CHANGE_RECORDS``) and ``removals.json`` (those of the last ``REMOVAL_RETENTION``). ``ChangeHistory``
takes no lock: ``MemoryFolder`` holds the folder's lock around every call.
"""

import os
import re
import uuid
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field
from pydantic import ValidationError

from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangePlace
from agent_memory.data_types import ChangedFile
from agent_memory.data_types import ConversionLog
from agent_memory.data_types import ConvertedLine
from agent_memory.data_types import FolderCopy
from agent_memory.data_types import MemoryChange
from agent_memory.data_types import RemovalLog
from agent_memory.data_types import RemovedNote
from agent_memory.index_lines import INDEX_ONLY_KEY
from agent_memory.index_lines import index_lines_by_key
from agent_memory.index_lines import is_note_file_name
from agent_memory.index_lines import joined_lines
from agent_memory.index_lines import parse_pointer_line
from agent_memory.index_lines import replace_key_lines
from agent_memory.index_lines import retarget_pointer_lines
from agent_memory.index_lines import split_lines
from agent_memory.notes import file_note
from agent_memory.notes import loose_lines
from agent_memory.notes import note_title
from agent_memory.notes import write_atomically
from agent_memory.paths import INDEX_FILE_NAME
from agent_memory.paths import MemoryPaths
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

MAX_CHANGE_RECORDS: Final[int] = 1000
REMOVAL_RETENTION: Final[timedelta] = timedelta(days=90)
INDEX_CHANGE_TITLE: Final[str] = "Memory index"
_CHANGE_ID_TIME_FORMAT: Final[str] = "%Y%m%dT%H%M%S%f"
_CHANGE_ID_TIME_LENGTH: Final[int] = len("20261216T100000000000")
_CHANGE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d{8}T\d{12}-[0-9a-f]{32}$")
_JSON_SUFFIX: Final[str] = ".json"
_ONE_MICROSECOND: Final[timedelta] = timedelta(microseconds=1)


@pure
def _index_lines_without_final_newlines(index_text: str | None) -> dict[str, list[str]]:
    """The index's lines by key, read without the file's final newlines, so a new index's last line break is no
    change of its own."""
    return index_lines_by_key((index_text or "").rstrip("\n") or None)


@pure
def key_lines(index_text: str | None, key: str) -> list[str]:
    """The key's lines of the index (``_index_lines_without_final_newlines``)."""
    return _index_lines_without_final_newlines(index_text).get(key, [])


@pure
def note_part(last_seen: Mapping[str, str], current: Mapping[str, str], key: str) -> tuple[ChangedFile, ...]:
    """What changed in one note (its file and its index lines) since it was last seen; the index's other lines for
    the index-only key. Empty when nothing did."""
    files: list[ChangedFile] = []
    old_lines = key_lines(last_seen.get(INDEX_FILE_NAME), key)
    new_lines = key_lines(current.get(INDEX_FILE_NAME), key)
    if old_lines != new_lines:
        files.append(
            ChangedFile(
                name=INDEX_FILE_NAME,
                before=joined_lines(old_lines),
                after=joined_lines(new_lines),
                is_index_lines=True,
            )
        )
    if key != INDEX_ONLY_KEY and last_seen.get(key) != current.get(key):
        files.append(ChangedFile(name=key, before=last_seen.get(key), after=current.get(key), is_index_lines=False))
    return tuple(files)


@pure
def changed_keys(last_seen: Mapping[str, str], current: Mapping[str, str]) -> tuple[str, ...]:
    """Every note file (and the index-only key) whose part differs between the two copies, the note files sorted."""
    old_lines = _index_lines_without_final_newlines(last_seen.get(INDEX_FILE_NAME))
    new_lines = _index_lines_without_final_newlines(current.get(INDEX_FILE_NAME))
    candidates = {
        *(name for name in (*last_seen, *current) if is_note_file_name(name)),
        *old_lines,
        *new_lines,
        INDEX_ONLY_KEY,
    }
    # The index is read once for all keys rather than once per key through note_part; a key differs exactly when
    # note_part would find a part.
    differing = [
        key
        for key in candidates
        if old_lines.get(key, []) != new_lines.get(key, [])
        or (key != INDEX_ONLY_KEY and last_seen.get(key) != current.get(key))
    ]
    return tuple(sorted(key for key in differing if key != INDEX_ONLY_KEY)) + (
        (INDEX_ONLY_KEY,) if INDEX_ONLY_KEY in differing else ()
    )


@pure
def with_key_moved(last_seen: Mapping[str, str], current: Mapping[str, str], key: str) -> dict[str, str]:
    """The last-seen copy with one note's part (its file and its index lines) as it is in ``current``."""
    moved = {name: text for name, text in last_seen.items() if name != key or key == INDEX_ONLY_KEY}
    if key != INDEX_ONLY_KEY and key in current:
        moved[key] = current[key]
    old_index = last_seen.get(INDEX_FILE_NAME)
    new_index = current.get(INDEX_FILE_NAME)
    rewritten = replace_key_lines(
        old_index, key, index_lines_by_key(old_index).get(key, []), index_lines_by_key(new_index).get(key, [])
    )
    if rewritten is None:
        moved.pop(INDEX_FILE_NAME, None)
    else:
        moved[INDEX_FILE_NAME] = rewritten
    return moved


@pure
def merge_files(earlier: Sequence[ChangedFile], later: Sequence[ChangedFile]) -> tuple[ChangedFile, ...]:
    """Two changes to one note as one: each file's text before the first and after the last; a file put back as it
    was drops out."""
    merged = {(item.name, item.is_index_lines): item for item in earlier}
    for item in later:
        previous = merged.get((item.name, item.is_index_lines))
        merged[(item.name, item.is_index_lines)] = (
            item
            if previous is None
            else ChangedFile(
                name=item.name, before=previous.before, after=item.after, is_index_lines=item.is_index_lines
            )
        )
    return tuple(item for _, item in sorted(merged.items()) if item.before != item.after)


@pure
def change_kind(files: Sequence[ChangedFile], note_file: str | None) -> ChangeKind:
    if note_file is None:
        return ChangeKind.INDEX
    note_part_of_file = next((item for item in files if not item.is_index_lines), None)
    if note_part_of_file is None:
        return ChangeKind.CHANGED
    if note_part_of_file.before is None:
        return ChangeKind.ADDED
    if note_part_of_file.after is None:
        return ChangeKind.DELETED
    return ChangeKind.CHANGED


@pure
def change_title(note_file: str | None, last_seen: Mapping[str, str], current: Mapping[str, str]) -> str:
    """The note's title as the card names it: as the folder has it now, else as it was last seen."""
    if note_file is None:
        return INDEX_CHANGE_TITLE
    for folder in (current, last_seen):
        pointer = next(
            (
                pointer
                for line in split_lines(folder.get(INDEX_FILE_NAME))
                if (pointer := parse_pointer_line(line)) is not None and pointer.file_name == note_file
            ),
            None,
        )
        text = folder.get(note_file)
        if text is not None:
            return file_note(note_file, text, pointer).title
        if pointer is not None and pointer.title:
            return pointer.title
    return note_title(note_file)


@pure
def is_folded_into(change: MemoryChange, place: ChangePlace | None) -> bool:
    """Whether a new change to the same note joins ``change``: the same chat and turn, and ``change`` still stands."""
    if place is None or change.place is None or change.undone_at is not None or change.is_text_removed:
        return False
    return (
        change.place.chat_id == place.chat_id
        and place.turn_event_id is not None
        and change.place.turn_event_id == place.turn_event_id
    )


@pure
def _part_holds_now(item: ChangedFile, key: str, current: Mapping[str, str]) -> bool:
    """Whether the folder still holds what one file of a change left there (for the index, the note's lines)."""
    if item.is_index_lines:
        return key_lines(current.get(INDEX_FILE_NAME), key) == split_lines(item.after)
    return current.get(item.name) == item.after


@pure
def changed_since(change: MemoryChange, current: Mapping[str, str]) -> tuple[str, ...]:
    """What the change touched that was changed again since, as a person names it; empty when nothing was."""
    key = INDEX_ONLY_KEY if change.note_file is None else change.note_file
    return tuple(
        "the memory index" if item.is_index_lines else change.title
        for item in change.files
        if not _part_holds_now(item, key, current)
    )


@pure
def renamed_change(change: MemoryChange, old_file_name: str, new_file_name: str) -> MemoryChange:
    """The change as a record of the note under its new file name: its file and the target of its index lines."""
    files = tuple(
        ChangedFile(
            name=item.name,
            before=retarget_pointer_lines(item.before, old_file_name, new_file_name),
            after=retarget_pointer_lines(item.after, old_file_name, new_file_name),
            is_index_lines=True,
        )
        if item.is_index_lines
        else ChangedFile(name=new_file_name, before=item.before, after=item.after, is_index_lines=False)
        for item in change.files
    )
    return change.model_copy_update(
        to_update(change.field_ref().note_file, new_file_name),
        to_update(change.field_ref().files, files),
    )


@pure
def text_removed_change(change: MemoryChange) -> MemoryChange:
    """The change after the user removed its note: every text it holds cleared, and its title and every file name
    it held with them (a note's file name is made from its title), so only the removals list still names the note."""
    files = tuple(
        ChangedFile(
            name=item.name if item.is_index_lines else "", before=None, after=None, is_index_lines=item.is_index_lines
        )
        for item in change.files
    )
    return change.model_copy_update(
        to_update(change.field_ref().title, ""),
        to_update(change.field_ref().note_file, None),
        to_update(change.field_ref().files, files),
        to_update(change.field_ref().adopted_by_note_files, ()),
        to_update(change.field_ref().is_text_removed, True),
    )


@pure
def _index_part_held_lines(change: MemoryChange) -> set[str]:
    """Every line the change's index part held, before or after."""
    part = next((item for item in change.files if item.is_index_lines), None)
    if part is None:
        return set()
    return {*split_lines(part.before), *split_lines(part.after)}


@pure
def records_holding_index_line(changes: Sequence[MemoryChange], line: str) -> tuple[MemoryChange, ...]:
    """Every record whose index lines held ``line`` exactly, before or after: the records of a note written straight
    into the index, which reads ``line``."""
    return tuple(change for change in changes if line in _index_part_held_lines(change))


@pure
def adopted_by_notes_of_held_lines(change: MemoryChange, note_file_by_line: Mapping[str, str]) -> MemoryChange:
    """The change, adopted by the note file of every line in ``note_file_by_line`` that its index lines held."""
    held = _index_part_held_lines(change)
    new_adopters = tuple(
        dict.fromkeys(
            note_file
            for line, note_file in note_file_by_line.items()
            if line in held and note_file not in change.adopted_by_note_files
        )
    )
    if not new_adopters:
        return change
    return change.model_copy_update(
        to_update(change.field_ref().adopted_by_note_files, (*change.adopted_by_note_files, *new_adopters))
    )


@pure
def without_index_lines(text_by_file_name: Mapping[str, str], lines: AbstractSet[str]) -> dict[str, str]:
    """A copy of the folder with every line of its index that is one of ``lines`` taken out."""
    copy = dict(text_by_file_name)
    index = copy.get(INDEX_FILE_NAME)
    if index is not None:
        copy[INDEX_FILE_NAME] = "\n".join(line for line in split_lines(index) if line not in lines)
    return copy


@pure
def with_adopter_renamed(change: MemoryChange, old_file_name: str, new_file_name: str) -> MemoryChange:
    return change.model_copy_update(
        to_update(
            change.field_ref().adopted_by_note_files,
            tuple(new_file_name if name == old_file_name else name for name in change.adopted_by_note_files),
        )
    )


@pure
def next_change_id(newest_change_id: str | None, now: datetime) -> str:
    """A new change id from ``now`` (UTC), after the newest id there is even when the clock gives the same moment."""
    stamp = now.strftime(_CHANGE_ID_TIME_FORMAT)
    newest_stamp = None if newest_change_id is None else newest_change_id[:_CHANGE_ID_TIME_LENGTH]
    if newest_stamp is not None and newest_stamp >= stamp:
        stamp = (datetime.strptime(newest_stamp, _CHANGE_ID_TIME_FORMAT) + _ONE_MICROSECOND).strftime(
            _CHANGE_ID_TIME_FORMAT
        )
    return f"{stamp}-{uuid.uuid4().hex}"


@pure
def kept_removals(removals: Sequence[RemovedNote], now: datetime) -> tuple[RemovedNote, ...]:
    return tuple(removal for removal in removals if now - removal.removed_at <= REMOVAL_RETENTION)


@pure
def kept_conversions(
    conversions: Sequence[ConvertedLine], now: datetime, note_ids: AbstractSet[str]
) -> tuple[ConvertedLine, ...]:
    """The conversions to keep: those of the retention window whose note is one of ``note_ids``, the notes there now
    (a note's id is its file name's stem, so a removed or deleted note's name is not kept)."""
    return tuple(
        conversion
        for conversion in conversions
        if now - conversion.converted_at <= REMOVAL_RETENTION and conversion.note_id in note_ids
    )


@pure
def converted_note_id(conversions: Sequence[ConvertedLine], line_note_id: str) -> NoteId | None:
    """The note a note written straight into the index, listed as ``line_note_id``, became; None when it was not
    converted."""
    return next(
        (conversion.note_id for conversion in reversed(conversions) if conversion.line_note_id == line_note_id), None
    )


@pure
def with_converted_note_renamed(
    conversions: Sequence[ConvertedLine], old_note_id: str, new_note_id: NoteId
) -> tuple[ConvertedLine, ...]:
    return tuple(
        conversion.model_copy_update(to_update(conversion.field_ref().note_id, new_note_id))
        if conversion.note_id == old_note_id
        else conversion
        for conversion in conversions
    )


def _read_model_file[Model: ConversionLog | FolderCopy | MemoryChange | RemovalLog](
    path: Path, model: type[Model], what: str
) -> Model | None:
    """The model a state file holds; None when it is missing, or (with a warning) when it does not parse."""
    if not path.is_file():
        return None
    try:
        return model.model_validate_json(path.read_bytes())
    except ValidationError as error:
        logger.warning("Ignored the memory {} file {} that does not parse: {}", what, path, error)
        return None


class ChangeHistory(MutableModel):
    """The library's state files: the last-seen copy of the folder, the change records and the removals."""

    paths: MemoryPaths = Field(frozen=True, description="Where the state files live")

    def read_last_seen(self) -> dict[str, str] | None:
        copy = _read_model_file(self.paths.last_seen_path, FolderCopy, "last-seen")
        return None if copy is None else dict(copy.text_by_file_name)

    def write_last_seen(self, text_by_file_name: Mapping[str, str]) -> None:
        """Store the last-seen copy without any note written straight into the index, whatever wrote it: such a line
        is never seen, so it stays pending until a conversion gives it a file, and no record ever takes it from here."""
        seen = without_index_lines(text_by_file_name, loose_lines(text_by_file_name.get(INDEX_FILE_NAME)))
        write_atomically(self.paths.last_seen_path, FolderCopy(text_by_file_name=seen).model_dump_json())

    def change_ids(self) -> list[MemoryChangeId]:
        """Every record's id, oldest first."""
        if not self.paths.changes_dir.is_dir():
            return []
        stems = (name.removesuffix(_JSON_SUFFIX) for name in os.listdir(self.paths.changes_dir))
        return sorted(MemoryChangeId(stem) for stem in stems if _CHANGE_ID_PATTERN.match(stem))

    def _change_path(self, change_id: str) -> Path:
        return self.paths.changes_dir / f"{change_id}{_JSON_SUFFIX}"

    def read_change(self, change_id: MemoryChangeId) -> MemoryChange | None:
        if not _CHANGE_ID_PATTERN.match(change_id):
            return None
        return _read_model_file(self._change_path(change_id), MemoryChange, "change")

    def list_changes(self) -> tuple[MemoryChange, ...]:
        read = (self.read_change(change_id) for change_id in self.change_ids())
        return tuple(change for change in read if change is not None)

    def newest_change_of(self, note_file: str | None, change_ids: Sequence[MemoryChangeId]) -> MemoryChange | None:
        """The newest record of the note (None: of the index's other lines). A removed note's record names no file
        any more, and is no one's."""
        for change_id in reversed(change_ids):
            change = self.read_change(change_id)
            if change is not None and not change.is_text_removed and change.note_file == note_file:
                return change
        return None

    def write_change(self, change: MemoryChange) -> None:
        write_atomically(self._change_path(change.change_id), change.model_dump_json(indent=2))

    def delete_change(self, change_id: MemoryChangeId) -> None:
        self._change_path(change_id).unlink(missing_ok=True)

    def drop_oldest_changes(self, change_ids: Sequence[MemoryChangeId]) -> None:
        """Keep the newest ``MAX_CHANGE_RECORDS`` of ``change_ids`` (every record's id, oldest first)."""
        for change_id in change_ids[: max(0, len(change_ids) - MAX_CHANGE_RECORDS)]:
            self.delete_change(change_id)

    def read_removals(self) -> tuple[RemovedNote, ...]:
        log = _read_model_file(self.paths.removals_path, RemovalLog, "removals")
        return () if log is None else log.removals

    def write_removals(self, removals: Sequence[RemovedNote]) -> None:
        write_atomically(self.paths.removals_path, RemovalLog(removals=tuple(removals)).model_dump_json(indent=2))

    def read_conversions(self) -> tuple[ConvertedLine, ...]:
        log = _read_model_file(self.paths.conversions_path, ConversionLog, "conversions")
        return () if log is None else log.conversions

    def write_conversions(self, conversions: Sequence[ConvertedLine]) -> None:
        write_atomically(
            self.paths.conversions_path, ConversionLog(conversions=tuple(conversions)).model_dump_json(indent=2)
        )
