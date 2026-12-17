from collections.abc import Mapping

from pydantic import Field

from agent_memory.data_types import Note
from agent_memory.data_types import NoteDraft
from agent_memory.errors import IndexBusyError
from agent_memory.folder import MemoryFolder
from agent_memory.mock_note_files_test import AgentWritingNoteFiles
from agent_memory.notes import NoteFiles
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion

_BUSY_INDEX_MESSAGE = "The memory index kept changing while this was saved, so the memory may be only partly saved."


class BusyIndexMemoryFolder(MemoryFolder):
    """A folder whose index an agent writes without pause, so every save and removal runs out of tries on it."""

    def update_note(self, note_id: NoteId, version: NoteVersion, draft: NoteDraft) -> Note:
        raise IndexBusyError(_BUSY_INDEX_MESSAGE)

    def remove_note(self, note_id: NoteId, version: NoteVersion) -> None:
        raise IndexBusyError(_BUSY_INDEX_MESSAGE)


class AgentWritingMemoryFolder(MemoryFolder):
    """A folder whose index an agent writes while the library works on it: right after the n-th conversion of the
    notes written straight into the index, and before the folder is read again, the agent writes the n-th of
    ``index_texts_written``."""

    index_texts_written: tuple[str, ...] = Field(
        frozen=True, description="What the agent writes the index to, one after each conversion, in order"
    )
    conversions: int = Field(default=0, description="How many conversions ran")

    def _convert_loose_lines(self, kept_line: str | None) -> tuple[str, ...]:
        converted = super()._convert_loose_lines(kept_line)
        if self.conversions < len(self.index_texts_written):
            self.paths.index_path.write_text(self.index_texts_written[self.conversions])
        self.conversions = self.conversions + 1
        return converted


class AgentAppendingAfterAWriteMemoryFolder(MemoryFolder):
    """A folder whose index an agent appends ``appended_line`` to once: after a user's write, and before the folder
    is read again to move the last-seen copy past it."""

    appended_line: str = Field(frozen=True, description="The line the agent appends")
    is_appended: bool = Field(default=False, description="Whether the agent appended it yet")

    def _record_and_move_past(
        self, last_seen: Mapping[str, str], before: Mapping[str, str], renamed: tuple[str, str] | None
    ) -> None:
        if not self.is_appended:
            self.is_appended = True
            with self.paths.index_path.open("a") as handle:
                handle.write(f"{self.appended_line}\n")
        super()._record_and_move_past(last_seen, before, renamed)


class IndexOutrunByAnAgentMemoryFolder(MemoryFolder):
    """A folder whose every rewrite of the index an agent outruns, writing the n-th of ``index_texts_written`` after
    the n-th attempt reads it, so a rewrite runs out of tries."""

    index_texts_written: tuple[str, ...] = Field(
        frozen=True, description="What the agent writes the index to, one per rewrite attempt, in order"
    )

    @property
    def _notes(self) -> NoteFiles:
        return AgentWritingNoteFiles(memory_dir=self.paths.memory_dir, index_texts_written=self.index_texts_written)
