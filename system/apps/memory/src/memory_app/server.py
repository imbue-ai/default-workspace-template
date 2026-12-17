"""The Memory app: the pages at ``/``, ``/notes/<note id>`` and ``/changes``, and the API they read.

Services run from /home/user/workspace (the repo root). The app keeps nothing of its own: the memories are the notes
in ``data/memories/`` and the change history is the agent_memory library's state under ``data/.apps/memory/``, both
read and written only through the library's ``MemoryFolder``, which the chat app uses too. The chat app records the
agents' changes; this app runs no recorder.

- Listen address: bind ``HOST`` and ``PORT``, which default to the loopback address and this app's assigned port but
  honor ``MEMORY_APP_HOST`` and ``MEMORY_APP_PORT``, so a preview can boot on a spare port beside the live one.
  ``MEMORY_APP_PREVIEW`` makes that boot read-only: its folder creates nothing, not even the library's lock file, and
  every change answers 403 as the shell's preview does.
- Memories are about the workspace's owner: every ``/api/memory`` route, reads included, answers anyone else 403.

This is a synchronous Flask app served by the threaded Werkzeug server. The app owns its own browser origin (the
forwarder routes ``http://memory.<workspace-host>/`` straight to this port), so root-absolute URLs work unmodified.
"""

import os
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from flask import Flask
from flask import Response
from flask import request
from flask.typing import ResponseReturnValue
from loguru import logger
from werkzeug.serving import run_simple
from workspace_themes.fonts import FONT_ROUTE_TABLE
from workspace_themes.fonts import register_design_fonts_route

from agent_memory.data_types import ChangeKind
from agent_memory.data_types import MemoryChange
from agent_memory.data_types import Note
from agent_memory.data_types import NoteDraft
from agent_memory.errors import ChangeNotFoundError
from agent_memory.errors import ChangedSinceError
from agent_memory.errors import IndexBusyError
from agent_memory.errors import InvalidNoteError
from agent_memory.errors import UndoNotOfferedError
from agent_memory.folder import MemoryFolder
from agent_memory.note_routes import HTTP_BAD_REQUEST
from agent_memory.note_routes import HTTP_CONFLICT
from agent_memory.note_routes import HTTP_FORBIDDEN
from agent_memory.note_routes import HTTP_NOT_FOUND
from agent_memory.note_routes import HTTP_SERVICE_UNAVAILABLE
from agent_memory.note_routes import NOTE_ROUTE_TABLE
from agent_memory.note_routes import OWNER_ONLY_REFUSAL
from agent_memory.note_routes import is_owner_request
from agent_memory.note_routes import register_note_routes
from agent_memory.paths import INDEX_FILE_NAME
from agent_memory.paths import NOTE_SUFFIX
from agent_memory.paths import paths_from_environment
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from app_manifest.built_assets import send_built_asset
from app_manifest.content_security_policy import attach_document_policy
from app_manifest.primitives import AppName
from app_manifest.registry import read_origin_label
from app_manifest.registry_location import registry_path as registry_path_from_environment
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import SchemalessRoute
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.logging import setup_logging
from memory_app.data_types import HealthResponse
from memory_app.data_types import MemoryChangeListing
from memory_app.data_types import MemoryChangeRow
from memory_app.data_types import MemoryListing
from memory_app.data_types import NoteRow
from memory_app.data_types import UndoRequest
from memory_app.documents import inject_chat_label_meta_tag

HOST: Final[str] = os.environ.get("MEMORY_APP_HOST", "127.0.0.1")
PORT: Final[int] = int(os.environ.get("MEMORY_APP_PORT", "8020"))
IS_PREVIEW: Final[bool] = os.environ.get("MEMORY_APP_PREVIEW", "") not in ("", "0", "false")

APP_DISPLAY_NAME: Final[str] = "Memory"
APP_DESCRIPTION: Final[str] = (
    "Everything the agents remember about you across chats: browse, search, add, edit and remove memories, and see "
    "and undo the changes the agents made."
)
STATIC_DIR: Final[Path] = Path(__file__).parent / "static"
PAGE_DOCUMENT_FILENAME: Final[str] = "index.html"
HEALTH_PATH: Final[str] = "/api/health"
MEMORY_API_PATH: Final[str] = "/api/memory"
# The app whose origin the page links a chat on.
CHAT_APP_NAME: Final[str] = "chat"

HTTP_CREATED: Final[int] = 201

PREVIEW_REFUSAL: Final[str] = "This is a preview of the Memory app; memories are changed from the live one."

_NOT_BUILT_PAGE: Final[str] = (
    '<!doctype html><html><head><meta charset="utf-8"><title>Memory</title></head>'
    "<body><p>The Memory app has not been built yet (run <code>npm run build</code> in <code>system/</code>).</p>"
    "</body></html>"
)

ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the list of memories"),
    ("GET", "/notes/{note_id}"): SchemalessRoute(reason="a memory's page"),
    ("GET", "/changes"): SchemalessRoute(reason="the recent changes page"),
    ("GET", "/assets/{filename}"): SchemalessRoute(reason="one file of the pages' built bundle"),
    ("GET", HEALTH_PATH): RouteModels(response_model=HealthResponse),
    ("GET", MEMORY_API_PATH): RouteModels(response_model=MemoryListing),
    ("POST", "/api/memory/notes"): RouteModels(
        request_model=NoteDraft, response_model=Note, success_status=HTTP_CREATED
    ),
    ("GET", "/api/memory/changes"): RouteModels(response_model=MemoryChangeListing),
    ("POST", "/api/memory/changes/{change_id}/undo"): RouteModels(
        request_model=UndoRequest, response_model=MemoryChangeRow
    ),
    **NOTE_ROUTE_TABLE,
    **FONT_ROUTE_TABLE,
}


def _refuse_anyone_but_the_owner() -> ResponseReturnValue | None:
    """Memories are about the owner: every memory route, reads included, answers anyone else 403."""
    if request.path != MEMORY_API_PATH and not request.path.startswith(f"{MEMORY_API_PATH}/"):
        return None
    if is_owner_request():
        return None
    return error_response(OWNER_ONLY_REFUSAL, HTTP_FORBIDDEN)


def _nothing_to_tell() -> None:
    """What the note routes call after a save or removal: nothing here, since the page reads the list again itself
    and the chat app watches the folder."""


def _adding_chat_by_note_file(changes: Sequence[MemoryChange]) -> dict[str, str | None]:
    """The chat whose agent added each note file: the one of its newest ADDED record when no deletion of the file
    comes after it, None for an ADDED record no chat was tied to. Any later deletion, undone or not, drops the entry:
    the user's own new note there leaves no record, and an undo may put back a note other than the one the chat added,
    so a known chat is lost rather than the wrong one named. A note the user removed has no records naming its file
    any more. ``changes`` are oldest first."""
    adding_chat_by_note_file: dict[str, str | None] = {}
    for change in changes:
        if change.note_file is None:
            continue
        if change.kind is ChangeKind.ADDED:
            adding_chat_by_note_file[change.note_file] = None if change.place is None else change.place.chat_id
        elif change.kind is ChangeKind.DELETED:
            adding_chat_by_note_file.pop(change.note_file, None)
    return adding_chat_by_note_file


def _note_rows(folder: MemoryFolder, notes: Sequence[Note], changes: Sequence[MemoryChange]) -> tuple[NoteRow, ...]:
    """The list's row of each note, with when its file last changed; a note whose file went between the listing and
    this read is gone, and has no row."""
    adding_chat_by_note_file = _adding_chat_by_note_file(changes)
    rows: list[NoteRow] = []
    for note in notes:
        try:
            modified = (folder.paths.memory_dir / (note.file_name or INDEX_FILE_NAME)).stat().st_mtime
        except FileNotFoundError:
            continue
        rows.append(
            NoteRow(
                note_id=note.id,
                title=note.title,
                summary=note.summary,
                kind=note.kind,
                updated_at=datetime.fromtimestamp(modified, timezone.utc),
                saved_by_chat_id=adding_chat_by_note_file.get(note.file_name),
            )
        )
    return tuple(rows)


def _change_row(change: MemoryChange, present_note_ids: AbstractSet[NoteId]) -> MemoryChangeRow:
    note_id = None if change.note_file is None else NoteId(change.note_file.removesuffix(NOTE_SUFFIX))
    return MemoryChangeRow(
        change_id=change.change_id,
        changed_at=change.changed_at,
        kind=change.kind,
        title=change.title,
        chat_id=None if change.place is None else change.place.chat_id,
        note_id=note_id if note_id in present_note_ids else None,
        # The library's own rule (MemoryFolder.undo): an added note is removed instead, and a removed one is gone.
        can_undo=change.kind is not ChangeKind.ADDED and not change.is_text_removed and change.undone_at is None,
        undone_at=change.undone_at,
        is_text_removed=change.is_text_removed,
        files=change.files,
    )


def create_app(folder: MemoryFolder, static_directory: Path, registry_path: Path) -> Flask:
    """The app over ``folder``; a read-only folder (a preview's) makes every change answer 403."""
    app = Flask("memory_app", static_folder=None)
    install_request_guard(app, exempt_rules=frozenset())
    app.before_request(_refuse_anyone_but_the_owner)
    register_api_schema_route(
        app, DEFAULT_API_SCHEMA_PATH, title=APP_DISPLAY_NAME, description=APP_DESCRIPTION, route_table=ROUTE_TABLE
    )
    attach_document_policy(app, None)
    register_design_fonts_route(app, Path.cwd())
    refusal = PREVIEW_REFUSAL if folder.is_read_only else None
    register_note_routes(app, folder, refusal, _nothing_to_tell)
    static_directory = static_directory.resolve()

    def page() -> ResponseReturnValue:
        """The one document, carrying the chat app's origin label (read per load: the registry is one small file)."""
        document = static_directory / PAGE_DOCUMENT_FILENAME
        if not document.is_file():
            return Response(_NOT_BUILT_PAGE, mimetype="text/html", headers={"Cache-Control": "no-store"})
        chat_label = read_origin_label(registry_path, AppName(CHAT_APP_NAME))
        html_content = inject_chat_label_meta_tag(document.read_text(encoding="utf-8"), chat_label)
        return Response(html_content, mimetype="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/")
    def list_page() -> ResponseReturnValue:
        """The list of memories."""
        return page()

    @app.get("/notes/<note_id>")
    def note_page(note_id: str) -> ResponseReturnValue:
        """A memory's page: the same document, which reads its path."""
        return page()

    @app.get("/changes")
    def changes_page() -> ResponseReturnValue:
        """The recent changes: the same document, which reads its path."""
        return page()

    @app.get("/assets/<path:filename>")
    def asset(filename: str) -> ResponseReturnValue:
        """One file of the pages' built bundle, by name; one named from its content is cached for good."""
        return send_built_asset((static_directory / "assets").absolute(), filename)

    @app.get(HEALTH_PATH)
    def health() -> ResponseReturnValue:
        """Whether the app is up, and whether its pages have been built."""
        return model_response(
            HealthResponse(status="ok", is_frontend_built=(static_directory / PAGE_DOCUMENT_FILENAME).is_file())
        )

    @app.get(MEMORY_API_PATH)
    def listing() -> ResponseReturnValue:
        """Every memory with its title, summary, type, when its file last changed and the chat that added it, and
        whether this boot may change them."""
        rows = _note_rows(folder, folder.list_notes(), folder.list_changes())
        response = model_response(MemoryListing(notes=rows, is_read_only=folder.is_read_only))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/memory/notes")
    def add_note() -> ResponseReturnValue:
        """Add a memory: its file and its index line. 400 with the editor's sentence for a draft that cannot be
        saved; 503 when an agent kept writing the index meanwhile."""
        if refusal is not None:
            return error_response(refusal, HTTP_FORBIDDEN)
        draft = parse_request_body(NoteDraft)
        try:
            created = folder.create_note(draft)
        except InvalidNoteError as error:
            return error_response(str(error), HTTP_BAD_REQUEST)
        except IndexBusyError as error:
            return error_response(str(error), HTTP_SERVICE_UNAVAILABLE)
        return model_response(created, HTTP_CREATED)

    @app.get("/api/memory/changes")
    def changes() -> ResponseReturnValue:
        """Every change an agent made, newest first, with the chat that made it (none when no chat could be tied)."""
        present_note_ids = {note.id for note in folder.list_notes()}
        rows = tuple(_change_row(change, present_note_ids) for change in reversed(folder.list_changes()))
        response = model_response(MemoryChangeListing(changes=rows))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/memory/changes/<change_id>/undo")
    def undo(change_id: str) -> ResponseReturnValue:
        """Put the note back as it was before the change; answers the change. 409 with the reason when the note
        changed since (``is_forced`` undoes it anyway), 400 for a change that cannot be undone, 404 for an unknown
        one, 503 when an agent kept writing the index meanwhile."""
        if refusal is not None:
            return error_response(refusal, HTTP_FORBIDDEN)
        body = parse_request_body(UndoRequest)
        try:
            undone = folder.undo(MemoryChangeId(change_id), body.is_forced)
        except ChangeNotFoundError as error:
            return error_response(str(error), HTTP_NOT_FOUND)
        except ChangedSinceError as error:
            return error_response(str(error), HTTP_CONFLICT)
        except UndoNotOfferedError as error:
            return error_response(str(error), HTTP_BAD_REQUEST)
        except IndexBusyError as error:
            return error_response(str(error), HTTP_SERVICE_UNAVAILABLE)
        present_note_ids = {note.id for note in folder.list_notes()}
        return model_response(_change_row(undone, present_note_ids))

    return app


def main() -> None:
    setup_logging(level=os.environ.get("MEMORY_APP_LOG_LEVEL", "INFO"))
    folder = MemoryFolder(paths=paths_from_environment(), is_read_only=IS_PREVIEW)
    app = create_app(folder, STATIC_DIR, registry_path_from_environment())
    logger.info("Serving the Memory app at http://{}:{}/", HOST, PORT)
    run_simple(HOST, PORT, app, threaded=True, use_reloader=False, use_debugger=False)


if __name__ == "__main__":
    main()
