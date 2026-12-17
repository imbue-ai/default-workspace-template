"""What the Memory app's own routes exchange; the note routes' models are the agent_memory library's."""

from datetime import datetime

from pydantic import Field

from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangedFile
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from imbue.imbue_common.frozen_model import FrozenModel


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")
    is_frontend_built: bool = Field(description="Whether the pages' bundle has been built, so a page can be served")


class NoteRow(FrozenModel):
    """One memory as the list shows it."""

    note_id: NoteId = Field(description="The note's id, which its page's path and the note routes take")
    title: str = Field(description="The note's title, as the index lists it")
    summary: str = Field(description="The one-line summary the agent reads to judge relevance")
    kind: str = Field(description="One of user, feedback, project, reference, or whatever kind the file names")
    updated_at: datetime = Field(description="When the note's file last changed (the index's, for a line of it)")
    saved_by_chat_id: str | None = Field(
        description="The chat whose agent added the note; None when no chat is known to have added it"
    )


class MemoryListing(FrozenModel):
    """Every memory, and whether this boot may change them."""

    notes: tuple[NoteRow, ...] = Field(description="The memories, in the index's order")
    is_read_only: bool = Field(description="Whether this is a preview, which refuses every change")


class MemoryChangeRow(FrozenModel):
    """One change an agent made, as the recent changes list it."""

    change_id: MemoryChangeId = Field(description="The change's id, which its undo route takes")
    changed_at: datetime = Field(description="When the change was first recorded")
    kind: ChangeKind = Field(description="What the change did")
    title: str = Field(description="The note's title; empty once the user removed the note")
    chat_id: str | None = Field(description="The chat whose agent made the change; None when no chat could be tied")
    note_id: NoteId | None = Field(description="The note the change belongs to, while it is there; None otherwise")
    can_undo: bool = Field(description="Whether Undo (or Restore, for a deleted note) is offered")
    undone_at: datetime | None = Field(description="When the change was undone; None while it stands")
    is_text_removed: bool = Field(description="Whether the user removed the note, clearing its text from the change")
    files: tuple[ChangedFile, ...] = Field(description="The note's file and its index lines, as before and after")


class MemoryChangeListing(FrozenModel):
    """Every recorded change, newest first."""

    changes: tuple[MemoryChangeRow, ...] = Field(description="The changes, newest first")


class UndoRequest(FrozenModel):
    """The body of the undo route."""

    is_forced: bool = Field(description="Whether to undo even though the note changed since")
