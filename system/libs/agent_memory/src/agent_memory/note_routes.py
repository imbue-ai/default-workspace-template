"""The routes that read, save and remove one note, which the chat app's cards and the Memory app share.

Each app registers them on its own Flask app with ``register_note_routes`` and merges ``NOTE_ROUTE_TABLE`` into
the route table it publishes. Memories are about the workspace's owner, so every route, reads included, answers
anyone else 403; a preview's app passes a ``refusal`` sentence, which every change answers with 403.
"""

from collections.abc import Callable
from typing import Final

from flask import Flask
from flask import request
from flask.typing import ResponseReturnValue
from loguru import logger

from agent_memory.data_types import Note
from agent_memory.data_types import NoteChangedResponse
from agent_memory.data_types import NoteRemoval
from agent_memory.data_types import NoteUpdate
from agent_memory.errors import IndexBusyError
from agent_memory.errors import InvalidNoteError
from agent_memory.errors import NoteChangedError
from agent_memory.errors import NoteNotFoundError
from agent_memory.errors import NoteUnreadableError
from agent_memory.folder import MemoryFolder
from agent_memory.primitives import NoteId
from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.errors import InvalidIdentityHeaderError
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import parse_identity_header
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.primitives import InvalidPrimitiveValueError

NOTE_ROUTE_PATH: Final[str] = "/api/memory/notes/{note_id}"
HTTP_BAD_REQUEST: Final[int] = 400
HTTP_FORBIDDEN: Final[int] = 403
HTTP_NOT_FOUND: Final[int] = 404
HTTP_CONFLICT: Final[int] = 409
HTTP_NO_CONTENT: Final[int] = 204
HTTP_SERVICE_UNAVAILABLE: Final[int] = 503
OWNER_ONLY_REFUSAL: Final[str] = "Only this workspace's owner can see its memories."
_NOTE_CHANGED_DETAIL: Final[str] = "This memory changed since it was opened."
_FLASK_RULE: Final[str] = "/api/memory/notes/<note_id>"

NOTE_ROUTE_TABLE: Final[RouteTable] = {
    ("GET", NOTE_ROUTE_PATH): RouteModels(response_model=Note),
    ("PUT", NOTE_ROUTE_PATH): RouteModels(
        request_model=NoteUpdate,
        response_model=Note,
        alternate_responses=(AlternateResponse(status=HTTP_CONFLICT, model=NoteChangedResponse),),
    ),
    ("DELETE", NOTE_ROUTE_PATH): RouteModels(
        request_model=NoteRemoval,
        response_model=None,
        success_status=HTTP_NO_CONTENT,
        alternate_responses=(AlternateResponse(status=HTTP_CONFLICT, model=NoteChangedResponse),),
    ),
}


def is_owner_request() -> bool:
    """Whether the request in hand is the workspace owner's, as its identity header says; one whose header does not
    parse is not."""
    try:
        identity = parse_identity_header(request.headers.get(IDENTITY_HEADER))
    except InvalidIdentityHeaderError as error:
        logger.warning("Refused a memory request whose identity header does not parse: {}", error)
        return False
    return is_owner_participant(identity)


def _note_id_of(raw: str) -> NoteId | None:
    try:
        return NoteId(raw)
    except InvalidPrimitiveValueError:
        return None


def _not_found(raw_note_id: str) -> ResponseReturnValue:
    return error_response(str(NoteNotFoundError(raw_note_id)), HTTP_NOT_FOUND)


def _note_changed_response(folder: MemoryFolder, note_id: NoteId) -> ResponseReturnValue:
    """The 409 for a change from an old version, carrying the note as it is now so the editor keeps what was typed
    beside it; a 404 when the note is gone meanwhile."""
    try:
        current = folder.get_note(note_id)
    except NoteNotFoundError as error:
        return error_response(str(error), HTTP_NOT_FOUND)
    return model_response(NoteChangedResponse(detail=_NOTE_CHANGED_DETAIL, note=current), HTTP_CONFLICT)


def register_note_routes(
    application: Flask, folder: MemoryFolder, refusal: str | None, on_changed: Callable[[], None]
) -> None:
    """Serve GET, PUT and DELETE ``/api/memory/notes/<note_id>`` over ``folder``; ``on_changed`` runs once after
    each save or removal that wrote anything, a partial one included."""

    def read_note(note_id: str) -> ResponseReturnValue:
        """One memory with the version a save or removal names."""
        if not is_owner_request():
            return error_response(OWNER_ONLY_REFUSAL, HTTP_FORBIDDEN)
        wanted = _note_id_of(note_id)
        if wanted is None:
            return _not_found(note_id)
        try:
            return model_response(folder.get_note(wanted))
        except NoteNotFoundError as error:
            return error_response(str(error), HTTP_NOT_FOUND)

    def save_note(note_id: str) -> ResponseReturnValue:
        """Save a memory from the version the editor opened: 409 with the note as it is now when it changed since,
        or when its file is not UTF-8; 404 when it is gone; 503 when an agent kept writing the index meanwhile."""
        if not is_owner_request():
            return error_response(OWNER_ONLY_REFUSAL, HTTP_FORBIDDEN)
        if refusal is not None:
            return error_response(refusal, HTTP_FORBIDDEN)
        body = parse_request_body(NoteUpdate)
        wanted = _note_id_of(note_id)
        if wanted is None:
            return _not_found(note_id)
        try:
            saved = folder.update_note(wanted, body.version, body.draft)
        except NoteNotFoundError as error:
            return error_response(str(error), HTTP_NOT_FOUND)
        except NoteChangedError:
            return _note_changed_response(folder, wanted)
        except IndexBusyError as error:
            on_changed()
            return error_response(str(error), HTTP_SERVICE_UNAVAILABLE)
        except NoteUnreadableError as error:
            return error_response(str(error), HTTP_CONFLICT)
        except InvalidNoteError as error:
            return error_response(str(error), HTTP_BAD_REQUEST)
        on_changed()
        return model_response(saved)

    def remove_note(note_id: str) -> ResponseReturnValue:
        """Remove a memory for good from the version the editor showed: 409 with the note as it is now when it
        changed since; 404 when it is already gone; 503 when an agent kept writing the index meanwhile."""
        if not is_owner_request():
            return error_response(OWNER_ONLY_REFUSAL, HTTP_FORBIDDEN)
        if refusal is not None:
            return error_response(refusal, HTTP_FORBIDDEN)
        body = parse_request_body(NoteRemoval)
        wanted = _note_id_of(note_id)
        if wanted is None:
            return _not_found(note_id)
        try:
            folder.remove_note(wanted, body.version)
        except NoteNotFoundError as error:
            return error_response(str(error), HTTP_NOT_FOUND)
        except NoteChangedError:
            return _note_changed_response(folder, wanted)
        except IndexBusyError as error:
            on_changed()
            return error_response(str(error), HTTP_SERVICE_UNAVAILABLE)
        on_changed()
        return "", HTTP_NO_CONTENT

    application.add_url_rule(_FLASK_RULE, endpoint="memory_note_read", view_func=read_note, methods=["GET"])
    application.add_url_rule(_FLASK_RULE, endpoint="memory_note_save", view_func=save_note, methods=["PUT"])
    application.add_url_rule(_FLASK_RULE, endpoint="memory_note_remove", view_func=remove_note, methods=["DELETE"])
