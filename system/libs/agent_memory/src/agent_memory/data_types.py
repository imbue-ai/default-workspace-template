from datetime import datetime
from enum import auto

from pydantic import Field

from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion
from imbue.app_sdk.api_schema import ErrorResponse
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel


class NoteKind(LowerCaseStrEnum):
    """The kinds of note Claude Code names in a note's ``metadata.type``.

    Lowercase, unlike the codebase's other enums: the values are Claude Code's own on-disk words, which the files
    and the editor share as they are. A file may name a kind of its own, which a note keeps as text.
    """

    USER = auto()
    FEEDBACK = auto()
    PROJECT = auto()
    REFERENCE = auto()


class Note(FrozenModel):
    """One remembered note, as the editor shows it."""

    id: NoteId = Field(
        description="Stable id: the note's file stem, or 'index-<hash>' for a note written straight into the index"
    )
    name: str = Field(
        description="The note's short link name (other notes link it as [[name]]); empty for an index-only note"
    )
    file_name: str = Field(description="The note's file in the memory folder; empty for an index-only note")
    title: str = Field(description="The note's title, as the index lists it")
    summary: str = Field(
        description="The one-line summary the agent reads to judge relevance: the frontmatter's description, else "
        "the index line's"
    )
    kind: str = Field(description="One of user, feedback, project, reference, or whatever kind the file names")
    body: str = Field(description="What the agent should remember, without the Why and How to apply parts")
    why: str = Field(description="Why the note holds (feedback and project notes)")
    how: str = Field(description="How the agent should apply it (feedback and project notes)")
    links: tuple[str, ...] = Field(description="Names of the notes this one links to with [[name]]")
    raw: str = Field(description="The note exactly as saved: the file's text, or the index line")
    version: NoteVersion = Field(
        description="A hash of the saved text; changes name it so a note edited elsewhere is not overwritten"
    )
    is_index_only: bool = Field(description="Whether the note is a line in the index with no file of its own yet")


class NoteDraft(FrozenModel):
    """A note's content as the editor submits it."""

    title: str = Field(description="The note's title")
    summary: str = Field(description="The one-line summary")
    kind: str = Field(description="One of user, feedback, project, reference, or a kind the note already had")
    body: str = Field(description="What the agent should remember")
    why: str = Field(default="", description="Why the note holds")
    how: str = Field(default="", description="How the agent should apply it")


class PointerLine(FrozenModel):
    """An index line pointing at a note file: ``- [Title](file.md) — summary``."""

    title: str = Field(description="The link text: the note's title as the index lists it")
    file_name: str = Field(description="The file the line points at, without any folder")
    hook: str = Field(description="The summary after the link; empty when the line has none")


class ChangeKind(LowerCaseStrEnum):
    """What a change did, as the card says it. Lowercase: the values are served to the pages as they are."""

    ADDED = auto()
    CHANGED = auto()
    DELETED = auto()
    INDEX = auto()


class ChangedFile(FrozenModel):
    """One file a change touched: its text before and after (None: absent, or its text was removed)."""

    name: str = Field(description="The file's name in the memory folder; empty for a note file whose note was removed")
    before: str | None = Field(description="The text before the change")
    after: str | None = Field(description="The text after the change")
    is_index_lines: bool = Field(
        description="Whether this is the index's part of the change: only the change's own lines of MEMORY.md, joined"
    )


class ChangePlace(FrozenModel):
    """Where in a chat a change goes: the chat, the message the card follows, and the turn it happened in."""

    chat_id: str = Field(description="The chat whose agent made the change")
    after_event_id: str = Field(description="The agent message the card is drawn after")
    turn_event_id: str | None = Field(description="The event that opened the turn; None when it is not known")


class MemoryChange(FrozenModel):
    """What an agent changed in one note (with its index lines), or in the index's other lines."""

    change_id: MemoryChangeId = Field(description="The record's id, which sorts by time")
    changed_at: datetime = Field(description="When the change was first recorded")
    kind: ChangeKind = Field(description="What the change did")
    title: str = Field(description="The note's title, as the card names it; empty once the user removed the note")
    note_file: str | None = Field(
        description="The note file the change belongs to; None for the index's other lines, and once the user removed "
        "the note"
    )
    place: ChangePlace | None = Field(description="Where in a chat the change goes; None when no chat made it")
    files: tuple[ChangedFile, ...] = Field(description="The note's file and its index lines, as before and after")
    undone_at: datetime | None = Field(description="When the change was undone; None while it stands")
    is_text_removed: bool = Field(
        description="Whether the user removed the note, clearing its text, title and file names from the record"
    )
    adopted_by_note_files: tuple[str, ...] = Field(
        default=(),
        description="The note files that lines of the record's index part became when a note written straight into "
        "the index was saved or converted, so removing that note clears this record too",
    )


class RemovedNote(FrozenModel):
    """A note the user removed, which open chats are told about."""

    title: str = Field(description="The note's title when it was removed")
    note_file: str = Field(description="The note's file; MEMORY.md for a note written straight into the index")
    removed_at: datetime = Field(description="When the user removed it")


class FolderCopy(FrozenModel):
    """The memory folder's files as last seen: what a change is worked out against."""

    text_by_file_name: dict[str, str] = Field(description="Each note file's and the index's text, by file name")


class ConvertedLine(FrozenModel):
    """A note written straight into the index that was given a file of its own, so the id it was listed under still
    finds it."""

    line_note_id: NoteId = Field(description="The id the note was listed under as a line of the index")
    note_id: NoteId = Field(description="The note it became, under its present file name")
    converted_at: datetime = Field(description="When it was given its file")


class ConversionLog(FrozenModel):
    """The conversions of the retention window whose notes are still there, oldest first."""

    conversions: tuple[ConvertedLine, ...] = Field(description="The conversions, oldest first")


class RemovalLog(FrozenModel):
    """Every note the user removed in the retention window, oldest first."""

    removals: tuple[RemovedNote, ...] = Field(description="The removals, oldest first")


class NoteUpdate(FrozenModel):
    """A save of a note from an editor: the version it opened, and what it holds now."""

    version: NoteVersion = Field(description="The note's version when the editor opened it")
    draft: NoteDraft = Field(description="The note's content as the editor holds it")


class NoteRemoval(FrozenModel):
    """A removal of a note from an editor, naming the version it showed."""

    version: NoteVersion = Field(description="The note's version when the editor showed it")


class NoteChangedResponse(ErrorResponse):
    """A save or removal refused because the note changed since the editor opened it, with the note as it is now."""

    note: Note = Field(description="The note as it is now")
