"""The Files server: the workspace's files and the files shared from the user's computers, answered the same way.

- ``/<path>`` is the workspace's own file or folder (``local_files``), ``/__remote/<device>/<path>`` one read live from
  the computer it is on (``device_files``). Either way a folder or a file's ``?view`` / ``?edit`` page is the
  frontend's ``index.html`` with the path's page data filled in, ``?json`` is that data alone, a file's plain GET is
  its bytes (``?download`` to save them under the file's name), ``?zip`` a folder as a zip, and PUT, MKCOL, MOVE, and
  DELETE change it.
- ``/__files/assets/`` is the frontend's build, ``/__files/api/connections`` what the user has shared with the
  workspace from their computers (``connections_cache``).
- ``/__files/api/schema`` is the OpenAPI document of these routes, built from the url map (``imbue.app_sdk``); the
  manifest's ``api_schema_path``, which the visiting-agent primer links.
"""

import base64
import json
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from pathlib import PurePosixPath
from typing import Final

import httpx
from flask import Flask
from flask import Response
from flask import request
from flask import send_from_directory
from loguru import logger
from workspace_profile.manifest import KEYBINDINGS_ME_SUBPATH
from workspace_profile.manifest import KeybindingsMeResponse
from workspace_profile.manifest import resolve_keybindings_me_response
from workspace_profile.snapshot import load_workspace_profile_snapshot
from workspace_themes.flask_routes import THEME_STATIC_ROUTE_TABLE
from workspace_themes.flask_routes import register_workspace_theme_route

from app_manifest.built_assets import send_built_asset
from files_app.connections import Connections
from files_app.connections import SYNCED_FOLDERS
from files_app.connections_cache import ConnectionsCache
from files_app.device_files import DeviceFiles
from files_app.gateway import Gateway
from files_app.keybindings import FILES_APP_NAME
from files_app.keybindings import files_keybinding_actions
from files_app.local_files import LocalFiles
from files_app.local_files import content_disposition
from files_app.os_refusals import FailureKind
from files_app.os_refusals import MOVE_REFUSAL_BY_SIDE
from files_app.os_refusals import WRITE_REFUSAL_KINDS
from files_app.os_refusals import refusal_for_os_error
from files_app.sources import FileSource
from files_app.sources import FilesError
from files_app.sources import FolderStamps
from files_app.sources import PageData
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import SchemalessRoute
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import parse_identity_header
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.app_sdk.shell_modules import SHELL_MODULE_ROUTE_KEY
from imbue.app_sdk.shell_modules import register_shell_module_routes

API_PREFIX: Final[str] = "/__files/api"
APP_DISPLAY_NAME: Final[str] = "Files"
APP_DESCRIPTION: Final[str] = (
    "The workspace's file browser: the files here and on the person's connected computers, to open, upload and share."
)
ASSETS_PREFIX: Final[str] = "/__files/assets"
REMOTE_PREFIX: Final[str] = "/__remote"

_METHODS: Final[list[str]] = ["GET", "HEAD", "PUT", "DELETE", "MKCOL", "MOVE"]
_CHUNK: Final[int] = 64 * 1024
_NO_MOVE_TO_COMPUTER: Final[str] = "Moving isn't supported on files shared from your computer."
_NO_GATEWAY: Final[str] = "This workspace isn't connected to Imbue Studio, so it can't reach your computers."
# Queries that ask for data or a download rather than a page, so a failure is never answered with Files' own pages.
_NON_PAGE_QUERIES: Final[frozenset[str]] = frozenset({"json", "zip", "download"})
# Queries that load in the hidden frame a download goes through, which can read only a plain-text refusal.
_DOWNLOAD_QUERIES: Final[frozenset[str]] = frozenset({"zip", "download"})

# What every route exchanges, which the API document publishes. The connections listing is the one JSON route; a
# path's routes serve files of any kind (its page, its bytes, a zip, and ``?json`` the page data its view describes),
# so they are declared schemaless with what they answer.
_WORKSPACE_PATHS: Final[tuple[str, ...]] = ("/", "/{path}")
_REMOTE_PATHS: Final[tuple[str, ...]] = (f"{REMOTE_PREFIX}/{{device}}/", f"{REMOTE_PREFIX}/{{device}}/{{path}}")
_FILE_VERBS: Final[dict[str, str]] = {
    "GET": (
        "a folder's page or a file's bytes; ``?json`` the path's page data, ``?download`` a file's bytes as an "
        "attachment, ``?zip`` a folder as a zip"
    ),
    "PUT": "the file's new bytes, as the body; answers no body",
    "DELETE": "removes the path; answers no body",
}
ROUTE_TABLE: RouteTable = {
    ("GET", f"{API_PREFIX}/connections"): RouteModels(response_model=Connections),
    ("GET", f"{API_PREFIX}/stamps"): RouteModels(response_model=FolderStamps),
    ("GET", f"{API_PREFIX}{KEYBINDINGS_ME_SUBPATH}"): RouteModels(response_model=KeybindingsMeResponse),
    ("GET", f"{ASSETS_PREFIX}/{{name}}"): SchemalessRoute(reason="a file of the frontend's build"),
    **{
        (method, path): SchemalessRoute(reason=reason)
        for path in _WORKSPACE_PATHS
        for method, reason in _FILE_VERBS.items()
    },
    **{
        (method, path): SchemalessRoute(reason=f"{reason}, read live from the computer the path is on")
        for path in _REMOTE_PATHS
        for method, reason in _FILE_VERBS.items()
    },
    **THEME_STATIC_ROUTE_TABLE,
    SHELL_MODULE_ROUTE_KEY: SchemalessRoute(
        reason="a browser-side file the shell builds: the app contract and page kit the error pages load"
    ),
}


def _text(message: str, status: int) -> Response:
    return Response(message, status=status, mimetype="text/plain")


def _is_page_asked() -> bool:
    """Whether the browser is loading a page (a window opening on a path), not the frontend asking for data."""
    return "text/html" in request.headers.get("Accept", "") and not _NON_PAGE_QUERIES & request.args.keys()


def _is_plain_text_asked() -> bool:
    """Whether a refusal is read as plain text: a download, of a file or a folder's zip, loads in a hidden frame that
    can read only that (workspace_ui's ``startDownload``). The frontend asking again why a download was refused
    accepts JSON, and is answered in full."""
    if "application/json" in request.headers.get("Accept", ""):
        return False
    return bool(_DOWNLOAD_QUERIES & request.args.keys())


def _refusal(
    sentence: str, status: int, kind: FailureKind | None = None, detail: str | None = None, is_routine: bool = False
) -> Response:
    """A refusal as the ``ErrorResponse`` the page reads: ``sentence`` for the person (naming only the cause, as the
    page's own words name what failed), ``kind`` for a page that reads the case, ``detail`` for a script (the
    sentence when there is nothing more to say), and ``is_routine`` for a refusal that is ordinary operation the
    sentence fully explains. A download is answered with the sentence in plain text instead."""
    if _is_plain_text_asked():
        return _text(sentence, status)
    return error_response(
        detail or sentence, status, user_facing_message=sentence, routine=True if is_routine else None, kind=kind
    )


def _unexplained_failure(detail: str) -> Response:
    """A failure no sentence explains, which the page can only say to try again: ``detail`` only."""
    if _is_plain_text_asked():
        return _text(detail, 500)
    return error_response(detail, 500)


def _request_body() -> Iterator[bytes]:
    if request.content_length in (None, 0) and "chunked" not in request.headers.get("Transfer-Encoding", ""):
        return iter(())
    stream = request.stream
    return iter(lambda: stream.read(_CHUNK), b"")


def _destination_path() -> str:
    """A MOVE's ``Destination`` as a path, decoded."""
    return urllib.parse.unquote(urllib.parse.urlsplit(request.headers.get("Destination", "")).path)


def _requested_path() -> str:
    """The path as the browser sent it, decoded: the server's own decoding may have merged or dropped segments."""
    return urllib.parse.unquote(urllib.parse.urlsplit(request.environ.get("REQUEST_URI", request.path)).path)


def create_app(
    gateway: Gateway | None,
    static_directory: Path,
    agent_id: str,
    local: LocalFiles,
    synced_root: Path = SYNCED_FOLDERS,
) -> Flask:
    app = Flask(__name__, static_folder=None)
    install_request_guard(app, exempt_rules=frozenset())
    register_workspace_theme_route(app)
    register_shell_module_routes(app)
    register_api_schema_route(
        app, f"{API_PREFIX}/schema", title=APP_DISPLAY_NAME, description=APP_DESCRIPTION, route_table=ROUTE_TABLE
    )
    # Absolute, as Flask would read a relative one from its own package rather than the working directory.
    static_directory = static_directory.resolve()
    # Whether each device's file server is reached under its id, as the last listing of the shares found.
    device_paths: dict[str, bool] = {}
    cache = ConnectionsCache(gateway, agent_id, synced_root)

    def page(data: PageData) -> Response:
        encoded = base64.b64encode(json.dumps(data.model_dump()).encode()).decode()
        html = (static_directory / "index.html").read_text().replace("__INDEX_DATA__", encoded)
        response = Response(html, mimetype="text/html")
        response.headers["Cache-Control"] = "no-cache"
        return response

    def refused_page(sentence: str | None, status: int, detail: str | None, is_routine: bool) -> Response:
        """Files' page for a window opened on a path it refuses (``refused.html``): what could not be opened and why
        (``sentence``, when there is one), what was tried and the status behind "See details", Try again, and the
        remedies of a refusal that is not routine."""
        path = _requested_path()
        noun = "folder" if path.endswith("/") else "file"
        stem = "Couldn't open this folder" if noun == "folder" else "This file couldn't be opened"
        shown = {
            "title": PurePosixPath(path).name or path,
            "message": f"{stem}. {sentence}" if sentence else f"{stem}.",
            "details": "\n".join(
                part
                for part in (f"Tried to open the {noun} {path}", f"HTTP {status}", detail)
                if part and part != sentence
            ),
            "isHelpOwed": not is_routine,
        }
        encoded = base64.b64encode(json.dumps(shown).encode()).decode()
        html = (static_directory / "refused.html").read_text().replace("__REFUSAL_DATA__", encoded)
        response = Response(html, status=status, mimetype="text/html")
        response.headers["Cache-Control"] = "no-cache"
        return response

    def refuse(
        sentence: str,
        status: int,
        kind: FailureKind | None = None,
        detail: str | None = None,
        is_routine: bool = False,
    ) -> Response:
        """A refusal (``_refusal``), or Files' refusal page for a window opened on the path."""
        if _is_page_asked():
            return refused_page(sentence, status, detail, is_routine)
        return _refusal(sentence, status, kind=kind, detail=detail, is_routine=is_routine)

    def fail_unexplained(detail: str) -> Response:
        """A failure no sentence explains (``_unexplained_failure``), or the refusal page for a window."""
        if _is_page_asked():
            return refused_page(None, 500, detail, is_routine=False)
        return _unexplained_failure(detail)

    def failure(error: FilesError) -> Response:
        """The refusal ``error`` is; a page asked for that isn't there is Files' own "not found" page."""
        if error.status == 404 and _is_page_asked():
            response = send_from_directory(static_directory, "404.html", max_age=None)
            response.status_code = 404
            return response
        return refuse(error.message, error.status, kind=error.kind, detail=error.detail, is_routine=error.is_routine)

    def answer(source: FileSource, prefix: str, path: str) -> Response:
        # A gateway client drops dot segments, so `..` would climb out of a computer's file server to the gateway's
        # own API; nothing is reached that way in the workspace either.
        if any(segment in (".", "..") for segment in path.split("/")):
            return refuse(
                "That isn't a path to a file or folder.", 400, detail=f"{path} isn't a path to a file or folder."
            )
        query = request.args
        try:
            if request.method in ("GET", "HEAD"):
                if "zip" in query:
                    return source.zip(path)
                if "json" in query:
                    return Response(source.describe(path).model_dump_json(), mimetype="application/json")
                if "view" in query or "edit" in query or path.endswith("/"):
                    return page(source.describe(path))
                read = source.read(path, request.headers)
                if read is None:
                    return page(source.describe(path))
                # Only a file's bytes become a download: a computer's refusal stays a page the frontend can read. A
                # 304 carries it too, since the browser takes its headers over onto the copy it saved before.
                if "download" in query and (200 <= read.status_code < 300 or read.status_code == 304):
                    read.headers["Content-Disposition"] = content_disposition("attachment", PurePosixPath(path).name)
                return read
            if request.method == "PUT":
                source.write(path, _request_body(), request.content_length)
                return _text("", 201)
            if request.method == "MKCOL":
                source.make_folder(path)
                return _text("", 201)
            if request.method == "DELETE":
                source.delete(path)
                return _text("", 204)
            destination = _destination_path()
            if prefix == "" and destination.startswith(f"{REMOTE_PREFIX}/"):
                return refuse(_NO_MOVE_TO_COMPUTER, 501)
            source.move(path, destination[len(prefix) :])
            return _text("", 201)
        except FilesError as error:
            return failure(error)
        except OSError as error:
            detail = f"{request.method} {path}: {error}"
            refusal = refusal_for_os_error(error, is_read=request.method in ("GET", "HEAD"))
            if refusal is None:
                logger.warning("{} {} failed: {}", request.method, path, error)
                return fail_unexplained(detail)
            if request.method == "MOVE" and isinstance(source, LocalFiles) and refusal.kind in WRITE_REFUSAL_KINDS:
                side = source.unwritable_side(path, _destination_path()[len(prefix) :])
                if side is not None:
                    refusal = MOVE_REFUSAL_BY_SIDE[side]
            logger.debug("{} {} refused as {}: {}", request.method, path, refusal.kind, error)
            return refuse(
                refusal.sentence, refusal.status, kind=refusal.kind, detail=detail, is_routine=refusal.is_routine
            )

    @app.get(f"{ASSETS_PREFIX}/<path:name>")
    def asset(name: str) -> Response:
        """A file of the frontend's build; one named from its content is cached for good."""
        return send_built_asset(static_directory, name)

    @app.get(f"{API_PREFIX}/connections")
    def connections() -> Response:
        """The computers connected to this workspace and what each shares with it.

        Each share says how it reaches the workspace (live, or a synced copy and how Imbue Studio says its sync
        stands). Pages ask every few seconds, so a read answers every ask for a couple of seconds after it. Nothing is
        listed while the workspace is not connected to Imbue Studio; a 502 says when Imbue Studio could not be read.
        """
        try:
            listed = cache.current()
        except (httpx.HTTPError, ValueError) as error:
            # ValueError: an answer from the gateway that is not the JSON it should be.
            logger.warning("Couldn't read the shares through the gateway: {}", error)
            return error_response(f"Couldn't read your shares: {error}", 502)
        device_paths.update({device.id: device.has_device_paths for device in listed.devices})
        return model_response(listed)

    @app.get(f"{API_PREFIX}{KEYBINDINGS_ME_SUBPATH}")
    def keybindings_me() -> Response:
        """The requesting user's resolved chords for the Files actions."""
        workspace_root = Path.cwd()
        return model_response(
            resolve_keybindings_me_response(
                FILES_APP_NAME,
                files_keybinding_actions(),
                snapshot=load_workspace_profile_snapshot(workspace_root),
                identity=parse_identity_header(request.headers.get(IDENTITY_HEADER)),
                workspace_root=workspace_root,
            )
        )

    @app.get(f"{API_PREFIX}/stamps")
    def stamps() -> Response:
        """Where each workspace folder named by a ``path`` param stands: a stamp that moves when anything in it is
        added, removed or renamed. A page asks every couple of seconds for the folders it shows and lists one again
        only when its stamp moved, so a file that lands in it shows at once; one stat a folder, nothing held."""
        return model_response(local.stamps(request.args.getlist("path")))

    @app.route(f"{REMOTE_PREFIX}/<device>/", defaults={"path": ""}, methods=_METHODS)
    @app.route(f"{REMOTE_PREFIX}/<device>/<path:path>", methods=_METHODS)
    def remote(device: str, path: str) -> Response:
        """A file or folder shared from one of the person's computers, read and changed live on it.

        The same verbs and answers as a workspace path (``?json`` the page data: a folder's entries, each with
        ``name``, ``is_folder``, ``is_symlink``, ``size`` and ``mtime``, or a file's ``is_text`` and ``size``); a 503
        while the workspace is not connected to Imbue Studio, and moving onto or off a computer is not supported.
        """
        if gateway is None:
            return refuse(_NO_GATEWAY, 503)
        prefix = f"{REMOTE_PREFIX}/{device}"
        source = DeviceFiles(gateway, device, device_paths.get(device))
        try:
            return answer(source, prefix, _requested_path()[len(prefix) :])
        finally:
            if source.known_device_paths is not None:
                device_paths[device] = source.known_device_paths

    @app.route("/", defaults={"path": ""}, methods=_METHODS)
    @app.route("/<path:path>", methods=_METHODS)
    def workspace(path: str) -> Response:
        """A file or folder of the workspace.

        GET answers a folder's page (or ``?json`` its page data: ``{"kind": "folder", "entries": [...]}``, each entry
        with ``name``, ``is_folder``, ``is_symlink``, ``size`` and ``mtime``), a file's bytes (``?view`` or ``?edit``
        its page, ``?json`` ``{"kind": "file", "is_text": ..., "size": ...}``, the size in bytes), or ``?zip`` a
        folder as a zip. PUT writes a file from the body, MKCOL makes a folder, MOVE (to the ``Destination`` header)
        renames, DELETE removes. A refusal is an ``ErrorResponse`` under its status: ``detail``, with
        ``user_facing_message`` when the cause is one a person can act on, a ``kind`` (``os_refusals.FailureKind``) for
        the cases the page tells apart, and ``routine`` when it is ordinary operation the sentence fully explains. A
        refused ``?download`` or ``?zip`` is answered with the sentence as plain text instead, unless the request
        accepts JSON, and a refused page the browser loads is Files' refusal page, which says why with Try again.
        """
        return answer(local, "", _requested_path())

    return app
