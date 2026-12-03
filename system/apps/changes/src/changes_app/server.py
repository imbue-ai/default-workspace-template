"""The Changes app: one page at ``/`` and the API it reads (the Changes spec).

Services run from /home/user/workspace (the repo root). The app reads the notes agents write on their commits
(``user_changes``) over the checkout's current branch, and keeps only each viewer's seen markers, under
``CHANGES_DATA_DIR`` (default ``data/.apps/changes``), keyed by their participant key.

- Listen address: ``CHANGES_HOST`` and ``CHANGES_PORT`` (default the loopback address and 8080).
- What it reads: ``CHANGES_REPO`` (default the working directory) at ``CHANGES_BRANCH`` (default ``HEAD``, the
  primary checkout's current branch), notes on ``USER_CHANGES_NOTES_REF`` (default ``refs/notes/user-changes``).

Who is looking comes from the request's identity (``imbue.app_sdk.identity``), behind the request guard. Only the
owner may edit a note (``is_owner_participant``); the server refuses anyone else's edit, not just the page.
"""

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Final

from flask import Flask
from flask import Response
from flask import request
from flask.typing import ResponseReturnValue
from loguru import logger
from werkzeug.serving import run_simple

from app_manifest.built_assets import send_built_asset
from app_manifest.content_security_policy import attach_document_policy
from changes_app.data_types import ChangesListing
from changes_app.data_types import CommitDetail
from changes_app.data_types import HealthResponse
from changes_app.data_types import NoteEdit
from changes_app.data_types import SeenMarker
from changes_app.data_types import SeenRequest
from changes_app.data_types import Viewer
from changes_app.feed import build_apps
from changes_app.feed import build_rows
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import SchemalessRoute
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import parse_identity_header
from imbue.app_sdk.identity import participant_key_of
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.logging import setup_logging
from user_changes.apps import load_catalog
from user_changes.errors import UserChangesError
from user_changes.git import run_git
from user_changes.git import run_git_status
from user_changes.history import ListedCommit
from user_changes.history import current_host_id
from user_changes.history import listed_commits
from user_changes.notes import ChangeNote
from user_changes.notes import NoteEntry
from user_changes.notes import NoteSource
from user_changes.notes import OWNER_KEY
from user_changes.notes import notes_ref_from_environment
from user_changes.notes import owner_account_key
from user_changes.notes import owner_requester
from user_changes.notes import primary_checkout_of
from user_changes.notes import write_note

HOST: Final[str] = os.environ.get("CHANGES_HOST", "127.0.0.1")
PORT: Final[int] = int(os.environ.get("CHANGES_PORT", "8080"))
APP_DISPLAY_NAME: Final[str] = "Changes"
APP_DESCRIPTION: Final[str] = "What changed in each of your apps and skills, in plain words, and who asked for it."
STATIC_DIR: Final[Path] = Path(__file__).parent / "static"
PAGE_DOCUMENT_FILENAME: Final[str] = "index.html"
HEALTH_PATH: Final[str] = "/api/health"
HTTP_BAD_REQUEST: Final[int] = 400
HTTP_FORBIDDEN: Final[int] = 403
HTTP_NOT_FOUND: Final[int] = 404
HTTP_CONFLICT: Final[int] = 409
HTTP_NO_CONTENT: Final[int] = 204
OWNER_ONLY: Final[str] = "Only the owner of this workspace can edit changes."
_UNSAFE_KEY: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]")

_NOT_BUILT_PAGE: Final[str] = (
    '<!doctype html><html><head><meta charset="utf-8"><title>Changes</title></head>'
    "<body><p>The Changes app has not been built yet (run <code>npm run build</code> in <code>system/</code>).</p>"
    "</body></html>"
)

ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the Changes page"),
    ("GET", "/assets/{filename}"): SchemalessRoute(reason="one file of the page's built bundle"),
    ("GET", "/api/icons/{app_id}"): SchemalessRoute(reason="an app's icon, an SVG file"),
    ("GET", HEALTH_PATH): RouteModels(response_model=HealthResponse),
    ("GET", "/api/changes"): RouteModels(response_model=ChangesListing),
    ("POST", "/api/seen"): RouteModels(request_model=SeenRequest, response_model=None, success_status=HTTP_NO_CONTENT),
    ("GET", "/api/commits/{commit}"): RouteModels(response_model=CommitDetail),
    ("PUT", "/api/notes/{commit}"): RouteModels(
        request_model=NoteEdit, response_model=None, success_status=HTTP_NO_CONTENT
    ),
}


class ChangesReader:
    """The listed commits of the branch, recomputed only when the branch or the notes ref moves."""

    def __init__(self, repo: Path, branch: str, notes_ref: str) -> None:
        self.repo = repo
        self.branch = branch
        self.notes_ref = notes_ref
        self._lock = threading.Lock()
        self._cache_key: tuple[str, str] | None = None
        self._cache: list[ListedCommit] = []

    def _tips(self) -> tuple[str, str]:
        branch_tip = run_git(self.repo, ["rev-parse", self.branch]).strip()
        code, notes_tip, _err = run_git_status(self.repo, ["rev-parse", "--verify", "--quiet", self.notes_ref])
        return branch_tip, notes_tip.strip() if code == 0 else ""

    def listed(self) -> list[ListedCommit]:
        with self._lock:
            key = self._tips()
            if key != self._cache_key:
                started = time.monotonic()
                self._cache = listed_commits(
                    self.repo, self.branch, self.notes_ref, load_catalog(self.repo), current_host_id()
                )
                self._cache_key = key
                logger.info("Read {} listed commits in {:.2f}s", len(self._cache), time.monotonic() - started)
            return self._cache


class SeenStore:
    """Each viewer's seen marker per app, one small JSON file per viewer."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "seen"
        self._lock = threading.Lock()

    def _path(self, viewer_key: str) -> Path:
        return self.directory / f"{_UNSAFE_KEY.sub('_', viewer_key)}.json"

    def read(self, viewer_key: str) -> dict[str, SeenMarker]:
        try:
            raw = json.loads(self._path(viewer_key).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        markers: dict[str, SeenMarker] = {}
        for app_id, value in raw.items() if isinstance(raw, dict) else ():
            try:
                markers[app_id] = SeenMarker.model_validate(value)
            except ValueError:
                continue
        return markers

    def mark(self, viewer_key: str, app_id: str, marker: SeenMarker) -> None:
        with self._lock:
            markers = self.read(viewer_key)
            markers[app_id] = marker
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self._path(viewer_key)
            scratch = path.with_suffix(".tmp")
            scratch.write_text(
                json.dumps({key: value.model_dump() for key, value in markers.items()}, indent=1), encoding="utf-8"
            )
            scratch.replace(path)


def _viewer() -> Viewer:
    identity = parse_identity_header(request.headers.get(IDENTITY_HEADER))
    is_owner = is_owner_participant(identity)
    # The owner has two keys (``owner``, and their account once signed in); one key keeps their seen markers whole.
    return Viewer(key=OWNER_KEY if is_owner else str(participant_key_of(identity)), is_owner=is_owner)


def create_app(reader: ChangesReader, seen: SeenStore, static_directory: Path) -> Flask:
    app = Flask("changes_app", static_folder=None)
    install_request_guard(app, exempt_rules=frozenset())
    register_api_schema_route(
        app, DEFAULT_API_SCHEMA_PATH, title=APP_DISPLAY_NAME, description=APP_DESCRIPTION, route_table=ROUTE_TABLE
    )
    attach_document_policy(app, None)
    static_directory = static_directory.resolve()

    @app.get("/")
    def page() -> ResponseReturnValue:
        """The one page."""
        document = static_directory / PAGE_DOCUMENT_FILENAME
        if not document.is_file():
            return Response(_NOT_BUILT_PAGE, mimetype="text/html", headers={"Cache-Control": "no-store"})
        return Response(
            document.read_text(encoding="utf-8"), mimetype="text/html", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/icons/<app_id>")
    def icon(app_id: str) -> ResponseReturnValue:
        """An app's icon, as its manifest names it; 404 for an app with none."""
        info = load_catalog(reader.repo).apps.get(app_id)
        if info is None or info.icon_path is None:
            return Response("No icon", status=404, mimetype="text/plain")
        return Response(
            (reader.repo / info.icon_path).read_bytes(),
            mimetype="image/svg+xml",
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            },
        )

    @app.get("/assets/<path:filename>")
    def asset(filename: str) -> ResponseReturnValue:
        """One file of the page's built bundle."""
        return send_built_asset((static_directory / "assets").absolute(), filename)

    @app.get(HEALTH_PATH)
    def health() -> ResponseReturnValue:
        """Whether the app is up, and whether its page has been built."""
        return model_response(
            HealthResponse(status="ok", is_frontend_built=(static_directory / PAGE_DOCUMENT_FILENAME).is_file())
        )

    @app.get("/api/changes")
    def changes() -> ResponseReturnValue:
        """Every listed change, the app list, and the viewer's seen markers."""
        viewer = _viewer()
        listed = reader.listed()
        rows = build_rows(listed, viewer.key, viewer.is_owner, owner_account_key(primary_checkout_of(reader.repo)))
        apps = build_apps(listed, rows, load_catalog(reader.repo))
        response = model_response(
            ChangesListing(
                viewer=viewer,
                apps=tuple(apps),
                changes=tuple(rows),
                seen=seen.read(viewer.key),
                now=int(time.time()),
            )
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/seen")
    def mark_seen() -> ResponseReturnValue:
        """The viewer left an app: its marker moves to its newest shown change."""
        body = parse_request_body(SeenRequest)
        viewer = _viewer()
        rows = build_rows(
            reader.listed(), viewer.key, viewer.is_owner, owner_account_key(primary_checkout_of(reader.repo))
        )
        shown = [row for row in rows if row.app_id == body.app_id and not row.is_hidden]
        if shown:
            newest = max(shown, key=lambda row: row.at)
            seen.mark(viewer.key, body.app_id, SeenMarker(commit=newest.commit, at=newest.at))
        return Response(status=HTTP_NO_CONTENT)

    def listed_commit(commit: str) -> ListedCommit | None:
        return next((item for item in reader.listed() if item.facts.commit == commit), None)

    @app.get("/api/commits/<commit>")
    def commit_detail(commit: str) -> ResponseReturnValue:
        """The commit's original message and short id, for the owner's Edit dialog."""
        if not _viewer().is_owner:
            return error_response(OWNER_ONLY, HTTP_FORBIDDEN)
        item = listed_commit(commit)
        if item is None:
            return error_response("There is no such change.", HTTP_NOT_FOUND)
        message = run_git(reader.repo, ["log", "-1", "--format=%B", item.facts.commit]).rstrip("\n")
        return model_response(
            CommitDetail(commit=item.facts.commit, short_commit=item.facts.commit[:7], message=message)
        )

    @app.put("/api/notes/<commit>")
    def edit_note(commit: str) -> ResponseReturnValue:
        """Reword, hide or show one change: the whole note is written back as a person's."""
        if not _viewer().is_owner:
            logger.warning("Refused a visitor's edit of {}", commit)
            return error_response(OWNER_ONLY, HTTP_FORBIDDEN)
        edit = parse_request_body(NoteEdit)
        text = edit.text.strip()
        if edit.show and not text:
            return error_response("Write a sentence first, so people know what changed.", HTTP_BAD_REQUEST)
        item = listed_commit(commit)
        if item is None:
            return error_response("There is no such change.", HTTP_NOT_FOUND)
        catalog = load_catalog(reader.repo)
        if item.note is not None:
            entries = list(item.note.entries)
            requester = item.note.requested_by
        else:
            entries = [
                NoteEntry(app=app_id, app_name=catalog.info(app_id).name, show=False, text="")
                for app_id in item.path_app_ids
            ]
            requester = owner_requester()
        index = next((i for i, entry in enumerate(entries) if entry.app == edit.app_id), None)
        if index is None:
            return error_response("That change is not listed under this app.", HTTP_NOT_FOUND)
        entries[index] = NoteEntry(app=edit.app_id, app_name=entries[index].app_name, show=edit.show, text=text)
        note = ChangeNote(entries=tuple(entries), requested_by=requester, source=NoteSource.HUMAN)
        try:
            write_note(reader.repo, reader.notes_ref, item.facts.commit, note)
        except UserChangesError as e:
            return error_response(str(e), HTTP_CONFLICT)
        return Response(status=HTTP_NO_CONTENT)

    return app


def main() -> None:
    setup_logging(level=os.environ.get("CHANGES_LOG_LEVEL", "INFO"))
    repo = Path(os.environ.get("CHANGES_REPO") or Path.cwd()).resolve()
    reader = ChangesReader(repo, os.environ.get("CHANGES_BRANCH", "HEAD"), notes_ref_from_environment())
    seen = SeenStore(Path(os.environ.get("CHANGES_DATA_DIR", "data/.apps/changes")))
    app = create_app(reader, seen, STATIC_DIR)
    logger.info("Serving Changes for {} ({}, {}) at http://{}:{}/", repo, reader.branch, reader.notes_ref, HOST, PORT)
    run_simple(HOST, PORT, app, threaded=True, use_reloader=False, use_debugger=False)


if __name__ == "__main__":
    main()
