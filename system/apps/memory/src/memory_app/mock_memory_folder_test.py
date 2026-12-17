from pydantic import Field

from agent_memory.data_types import Note
from agent_memory.folder import MemoryFolder


class NoteGoneWhileListedMemoryFolder(MemoryFolder):
    """A folder in which ``gone_file_name`` is deleted (an agent's removal, say) right after the notes are listed."""

    gone_file_name: str = Field(frozen=True, description="The note file that goes right after the listing")

    def list_notes(self) -> tuple[Note, ...]:
        notes = super().list_notes()
        (self.paths.memory_dir / self.gone_file_name).unlink(missing_ok=True)
        return notes
