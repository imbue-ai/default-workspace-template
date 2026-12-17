"""The memory routes of a chat's cards: the changes agents made to the memory notes in one chat, undoing one, and
the note routes the cards edit through (``agent_memory.note_routes``).

A change the app could not tie to one chat is in no chat's listing; the Memory app lists it. A visitor sees each
change's line with its title, but not its text, and changes nothing; a secondary chat changes nothing.
"""

from datetime import datetime
from typing import Final

from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangedFile
from agent_memory.data_types import MemoryChange
from agent_memory.errors import ChangeNotFoundError
from agent_memory.errors import ChangedSinceError
from agent_memory.errors import IndexBusyError
from agent_memory.errors import UndoNotOfferedError
from agent_memory.folder import MemoryFolder
from agent_memory.note_routes import HTTP_BAD_REQUEST
from agent_memory.note_routes import HTTP_CONFLICT
from agent_memory.note_routes import HTTP_FORBIDDEN
from agent_memory.note_routes import HTTP_NOT_FOUND
from agent_memory.note_routes import HTTP_SERVICE_UNAVAILABLE
from agent_memory.note_routes import NOTE_ROUTE_TABLE
from agent_memory.note_routes import register_note_routes
from agent_memory.paths import NOTE_SUFFIX
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from app_manifest.primitives import AppName
from app_manifest.registry import read_origin_label
from app_manifest.registry_location import registry_path
from flask import Flask
from flask import Response
from flask import request
from pydantic import Field

from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.chat.identity import forbid_unless_owner
from imbue.chat.identity import is_owner_identity
from imbue.chat.primitives import parse_chat_ref
from imbue.chat.state import ChatAppState
from imbue.chat.state import get_state
from imbue.imbue_common.frozen_model import FrozenModel

CHAT_MEMORY_CHANGES_ROUTE: Final[str] = "/api/chats/{chat_id}/memory-changes"
MEMORY_UNDO_ROUTE: Final[str] = "/api/memory-changes/{change_id}/undo"
# The Memory app's registered name: a card's "Open in Memory" goes to its origin.
MEMORY_APP_NAME: Final[AppName] = AppName("memory")
# What a secondary chat answers every change with.
PREVIEW_REFUSAL: Final[str] = "This is a preview; memories are changed from the live workspace."


class ChatMemoryChange(FrozenModel):
    """One change an agent made to the memory notes, as its card in the chat shows it."""

    change_id: MemoryChangeId = Field(description="The change record's id, which sorts by time")
    kind: ChangeKind = Field(description="What the change did: added, changed or deleted a note, or the index")
    title: str = Field(description="The note's title; empty once the user removed the note")
    changed_at: datetime = Field(description="When the change was first recorded")
    after_event_id: str = Field(description="The agent message the card is drawn after")
    note_id: NoteId | None = Field(
        description="The note to open and edit; None when it is gone, or for a requester who may not open it"
    )
    is_note_present: bool = Field(description="Whether the note the change belongs to is still there")
    can_undo: bool = Field(description="Whether the change can be undone: it did not add a note, and stands")
    undone_at: datetime | None = Field(description="When the change was undone; None while it stands")
    before_text: str | None = Field(
        description="The note's text, or the index lines, before the change; None when absent or not shown"
    )
    after_text: str | None = Field(
        description="The note's text, or the index lines, after the change; None when absent or not shown"
    )


class ChatMemoryChanges(FrozenModel):
    """The memory changes agents made in one chat, oldest first."""

    changes: tuple[ChatMemoryChange, ...] = Field(description="The chat's memory changes, oldest first")
    memory_app_label: str | None = Field(
        description="The Memory app's origin label, for opening a note in it; None when it is not registered"
    )
    is_read_only: bool = Field(
        description="Whether the requester changes nothing here: a visitor, or anyone in a secondary chat"
    )


def _shown_part(change: MemoryChange) -> ChangedFile | None:
    """The part of a change its card shows: the note's file, else the index lines."""
    note_parts = [item for item in change.files if not item.is_index_lines]
    parts = note_parts or list(change.files)
    return parts[0] if parts else None


def _chat_memory_change(
    change: MemoryChange, after_event_id: str, present_note_files: frozenset[str], is_text_shown: bool
) -> ChatMemoryChange:
    """A recorded change as its card shows it; without the note's text, or a way to open it, unless shown."""
    is_note_present = change.note_file is not None and change.note_file in present_note_files
    part = _shown_part(change) if is_text_shown else None
    return ChatMemoryChange(
        change_id=change.change_id,
        kind=change.kind,
        title=change.title,
        changed_at=change.changed_at,
        after_event_id=after_event_id,
        note_id=NoteId(change.note_file.removesuffix(NOTE_SUFFIX))
        if is_note_present and is_text_shown and change.note_file is not None
        else None,
        is_note_present=is_note_present,
        can_undo=change.kind is not ChangeKind.ADDED and not change.is_text_removed and change.undone_at is None,
        undone_at=change.undone_at,
        before_text=None if part is None else part.before,
        after_text=None if part is None else part.after,
    )


def _present_note_files(folder: MemoryFolder) -> frozenset[str]:
    return frozenset(note.file_name for note in folder.list_notes() if not note.is_index_only)


def _memory_app_label() -> str | None:
    label = read_origin_label(registry_path(), MEMORY_APP_NAME)
    return label or None


def _chat_memory_changes(chat_id: str) -> Response:
    """``GET /api/chats/<chat_id>/memory-changes``: the memory changes agents made in the chat, oldest first; a chat
    with none, or no chat by that id, answers an empty list."""
    state = get_state()
    is_owner = is_owner_identity(request.headers.get(IDENTITY_HEADER))
    parsed = parse_chat_ref(chat_id)
    folder = state.memory_folder
    present_note_files = _present_note_files(folder)
    changes = tuple(
        _chat_memory_change(change, change.place.after_event_id, present_note_files, is_text_shown=is_owner)
        for change in folder.list_changes()
        if change.place is not None and parsed is not None and change.place.chat_id == parsed
    )
    return model_response(
        ChatMemoryChanges(
            changes=changes,
            memory_app_label=_memory_app_label(),
            is_read_only=state.is_secondary or not is_owner,
        )
    )


class MemoryUndoRequest(FrozenModel):
    """An undo of one change from its card."""

    is_forced: bool = Field(
        default=False, description="Undo even though the note changed since, losing those later edits"
    )


def _undo_memory_change(change_id: str) -> Response:
    """``POST /api/memory-changes/<change_id>/undo``: put the note back as it was before the change. 409 with the
    reason when the note changed since (unless forced); 400 for a change that cannot be undone (it added a note, or
    its text was removed); 404 for a change no chat holds; 503 when an agent kept writing the index meanwhile."""
    refused = forbid_unless_owner()
    if refused is not None:
        return refused
    state = get_state()
    if state.is_secondary:
        return error_response(PREVIEW_REFUSAL, HTTP_FORBIDDEN)
    body = parse_request_body(MemoryUndoRequest)
    folder = state.memory_folder
    try:
        wanted = folder.get_change(MemoryChangeId(change_id))
    except ChangeNotFoundError as error:
        return error_response(str(error), HTTP_NOT_FOUND)
    if wanted.place is None:
        return error_response(str(ChangeNotFoundError(change_id)), HTTP_NOT_FOUND)
    try:
        undone = folder.undo(wanted.change_id, body.is_forced)
    except ChangedSinceError as error:
        return error_response(str(error), HTTP_CONFLICT)
    except UndoNotOfferedError as error:
        return error_response(str(error), HTTP_BAD_REQUEST)
    except ChangeNotFoundError as error:
        return error_response(str(error), HTTP_NOT_FOUND)
    except IndexBusyError as error:
        state.broadcaster.broadcast_memory_changes_updated()
        return error_response(str(error), HTTP_SERVICE_UNAVAILABLE)
    state.broadcaster.broadcast_memory_changes_updated()
    return model_response(
        _chat_memory_change(undone, wanted.place.after_event_id, _present_note_files(folder), is_text_shown=True)
    )


ROUTE_TABLE: Final[RouteTable] = {
    ("GET", CHAT_MEMORY_CHANGES_ROUTE): RouteModels(response_model=ChatMemoryChanges),
    ("POST", MEMORY_UNDO_ROUTE): RouteModels(request_model=MemoryUndoRequest, response_model=ChatMemoryChange),
    **NOTE_ROUTE_TABLE,
}


def register_routes(application: Flask, state: ChatAppState) -> None:
    application.add_url_rule("/api/chats/<chat_id>/memory-changes", view_func=_chat_memory_changes, methods=["GET"])
    application.add_url_rule("/api/memory-changes/<change_id>/undo", view_func=_undo_memory_change, methods=["POST"])
    register_note_routes(
        application,
        state.memory_folder,
        PREVIEW_REFUSAL if state.is_secondary else None,
        state.broadcaster.broadcast_memory_changes_updated,
    )
