"""Synced data: the person's accounts copied into the workspace, each source's size, and whether a sync runs now.

The page reads the store the datalib skill keeps (see ``library.py``) and only reads it; the word "datalib" never
reaches the person.

Services run from /home/user/workspace (the repo root). Conventions:

- Persistent state (anything written and read across runs -- cursors,
  caches, snapshots, user records): read and write it under ``DATA_DIR``
  (defined below), never a hardcoded ``data/.apps/synced-data/`` at the
  call site. ``DATA_DIR`` defaults to ``data/.apps/synced-data/`` but
  honors the ``SYNCED_DATA_DATA_DIR`` env var, so an editing agent can point a
  throwaway instance at a *copy* of the data instead of the live store
  (see the update-app skill). Do NOT use ``Path(__file__)``-based
  paths for state -- the bug to avoid is one process writing to
  ``/home/user/workspace/data/.apps/...`` while another reads from
  ``/home/user/workspace/system/apps/<pkg>/data/...``.
- Static assets shipped alongside this file (templates, default
  configs, bundled JSON): ``Path(__file__).parent / "assets/..."`` is
  fine and is the right pattern.
- Listen port: bind ``PORT`` (defined below), which defaults to this
  app's assigned port but honors the ``SYNCED_DATA_PORT`` env var, so
  an editing agent can boot a throwaway instance on a *spare* port
  alongside the live one (see the update-app skill). Never hardcode
  the port at the ``run_simple`` call.

This is a synchronous Flask app served by the threaded Werkzeug server.
The app owns its own browser origin (the forwarder routes
``http://synced-data.<workspace-host>/`` straight to this port), so it serves
at ``/`` and root-absolute URLs, cookies, and service workers all work
unmodified -- nothing rewrites anything.
"""

import base64
import hashlib
import os
from pathlib import Path

from app_schema.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    register_api_schema_route,
)
from app_schema.routes import error_response, model_response, parse_request_body
from flask import Flask, Response, abort, request, send_file
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from loguru import logger
from pydantic import Field
from werkzeug.serving import run_simple

from synced_data.library import (
    LibraryResponse,
    SyncLogResponse,
    SyncStartError,
    UnknownSourceError,
    UnknownSyncError,
    read_library,
    read_sync_log,
    start_sync,
    sync_log_text,
)
from synced_data.new_chat import NewChatError, start_new_chat

# Persistent state for this app lives under DATA_DIR. It defaults to
# ``data/.apps/synced-data/`` but is overridable via the ``SYNCED_DATA_DATA_DIR`` env var
# so a throwaway instance can run against a *copy* of the data while editing --
# see the update-app skill. Always read/write state through DATA_DIR;
# never hardcode ``data/.apps/synced-data/`` at a call site, or the override is
# bypassed. A writing call site should ``DATA_DIR.mkdir(parents=True,
# exist_ok=True)`` before writing.
DATA_DIR = Path(os.environ.get("SYNCED_DATA_DATA_DIR", "data/.apps/synced-data"))

# Listen port. Defaults to this app's assigned port but is overridable via
# the ``SYNCED_DATA_PORT`` env var so an editing agent can boot a throwaway
# instance on a spare port next to the live one (see the update-app skill).
# Never hardcode the port at the ``run_simple`` call, or the override is bypassed.
PORT = int(os.environ.get("SYNCED_DATA_PORT", "8081"))

# The browser-side modules the workspace shell builds and every app serves from
# its own origin: the app contract (how a page talks to the shell framing it) and
# the element context menu (the right-click menu whose last rows hand the
# clicked element to a chat). A module import is a fetch without cookies, which
# the forwarder refuses across origins, so they are served here rather than from
# the shell. Relative to the repo root the service runs from, like DATA_DIR.
SHELL_STATIC_MODULES_DIR = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static"
)
# The page kit's stylesheet rides the same route: it gives the plain page the workspace's standard look. The page
# deliberately does not load the kit's script, so it keeps that look whatever theme the workspace wears.
SHELL_STATIC_MODULE_TYPES = {
    "app_contract.js": "text/javascript",
    "context_menu.js": "text/javascript",
    "workspace_theme.css": "text/css",
}

# The page and its own script and stylesheet, shipped beside this module.
ASSETS_DIR = Path(__file__).parent / "assets"
PAGE_ASSET_TYPES = {"app.js": "text/javascript", "app.css": "text/css"}

# The script every page serves (keep it on every page): it connects the page to
# the shell, reports where the page is on the handshake so the shell can reopen
# this app's window at the same place, and installs the element context menu.
# A page visited outside the shell runs it harmlessly: nothing arrives, and the
# menu's Explain and Modify rows grey out.
SHELL_PAGE_SCRIPT_BODY = """
  import { connectToShell } from "/_static/app_contract.js";
  import { installElementContextMenu } from "/_static/context_menu.js";
  let handshake = null;
  const connection = connectToShell({
    onHandshake: (received) => {
      handshake = received;
      connection.location(location.pathname + location.search, document.title);
    },
  });
  installElementContextMenu({ connection, handshake: () => handshake });
  // The page's own script starts a chat about a failed sync through it ("Debug in a chat" in a sync's log).
  window.shellConnection = connection;
  // Which screen this page is on, so a chat it starts opens there.
  window.shellClientId = () => (handshake ? handshake.clientId : null);
"""
SHELL_PAGE_SCRIPT = f'<script type="module">{SHELL_PAGE_SCRIPT_BODY}</script>'


def inline_script_source(body: str) -> str:
    """The Content-Security-Policy source admitting one inline <script> whose body is exactly ``body``."""
    return (
        "'sha256-"
        + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        + "'"
    )


# Every HTML page is served under this policy (the app is reachable from the
# internet once the workspace is shared): scripts only from this origin plus the
# inline blocks listed here by hash, fetches, sockets and images only from this
# origin, inline styles, frames of any http(s) page, no plugins. Anything else a
# page pulls in (a CDN script, Google Fonts, an image hosted elsewhere, a
# third-party API called from the browser) is blocked until its origin is added
# to the matching directive; a new inline <script> needs its
# ``inline_script_source`` added.
# The browser posts every block to ``/_csp-report`` below, which logs it on
# stderr (the supervisor log), so a blocked resource is never silent; the
# ``'report-sample'`` makes the browser include where a blocked inline script
# is and how it starts, since the report otherwise names it only as "inline".
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    f"script-src 'self' 'report-sample' {inline_script_source(SHELL_PAGE_SCRIPT_BODY)}; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src http: https:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "report-uri /_csp-report"
)
BROWSER_EXTENSION_SCHEMES = (
    "chrome-extension:",
    "moz-extension:",
    "safari-web-extension:",
)


class SyncRequest(FrozenModel):
    """Which source to sync."""

    source_id: str | None = Field(
        default=None, description="The source to sync, or null to sync every source"
    )


class SyncResponse(FrozenModel):
    """The syncs that were started."""

    request_ids: list[str] = Field(
        description="One sync request id per source being synced"
    )


class NewChatRequest(FrozenModel):
    """A new chat to start."""

    text: str = Field(min_length=1, description="The new chat's first message")
    client_id: str | None = Field(
        default=None,
        description="The screen to open it on (the page's shell client); null lets the shell pick",
    )


class NewChatResponse(FrozenModel):
    """The new chat was asked for."""

    is_started: bool = Field(
        description="Always true: a failure answers an error instead"
    )


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")


# What every route exchanges, which the app's API document publishes and every parse and answer
# is checked against (build-app skill, "The app describes its own API"): a route that reads or
# answers JSON names its pydantic models here and uses ``parse_request_body`` and
# ``model_response``; a page, a file or a stream is declared schemaless with the reason.
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the app's page"),
    ("GET", "/_static/{basename}"): SchemalessRoute(
        reason="a browser-side module the shell builds"
    ),
    ("GET", "/health"): RouteModels(response_model=HealthResponse),
    ("GET", "/api/library"): RouteModels(response_model=LibraryResponse),
    ("GET", "/api/syncs/{request_id}/log"): RouteModels(response_model=SyncLogResponse),
    ("GET", "/api/syncs/{request_id}/log.txt"): SchemalessRoute(
        reason="one sync's whole log as a plain-text file to download"
    ),
    ("POST", "/api/chats"): RouteModels(
        request_model=NewChatRequest, response_model=NewChatResponse, success_status=201
    ),
    ("POST", "/api/sync"): RouteModels(
        request_model=SyncRequest, response_model=SyncResponse, success_status=202
    ),
    ("GET", "/app.js"): SchemalessRoute(reason="the page's own script"),
    ("GET", "/app.css"): SchemalessRoute(reason="the page's own stylesheet"),
    ("POST", "/_csp-report"): SchemalessRoute(
        reason="the browser's report of what the page's policy blocked"
    ),
}

app = Flask("synced_data", static_folder=None)
# The app describes its own API: an OpenAPI document of every route below, served at the
# manifest's api_schema_path.
register_api_schema_route(
    app,
    DEFAULT_API_SCHEMA_PATH,
    title="Synced data",
    description="The person's accounts copied into the workspace: each source, how much space it takes, and whether a sync is running now.",
    route_table=ROUTE_TABLE,
)


@app.after_request
def add_content_security_policy(response: Response) -> Response:
    if response.mimetype == "text/html":
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


@app.route("/")
def index() -> Response:
    """The app's page: each source, its size, and whether it is syncing."""
    page = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    return Response(
        page.replace("<!--SHELL_PAGE_SCRIPT-->", SHELL_PAGE_SCRIPT),
        mimetype="text/html",
        headers={"Cache-Control": "no-cache"},
    )


@app.route("/app.js")
@app.route("/app.css")
def page_asset() -> Response:
    """The page's own script or stylesheet."""
    basename = request.path.lstrip("/")
    response = send_file(
        (ASSETS_DIR / basename).absolute(), mimetype=PAGE_ASSET_TYPES[basename]
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/api/library")
def library() -> Response:
    """Every source of synced data, how much space each takes, and whether any is syncing now."""
    return model_response(read_library())


@app.route("/api/syncs/<request_id>/log")
def sync_log(request_id: str) -> Response:
    """What one sync did: how each stage ended and the lines it wrote at ``?level=`` (error, warn, info, debug or
    trace; error when not given) and above, or at exactly the levels ``?levels=`` lists (comma-separated)."""
    levels = request.args.get("levels")
    try:
        log = read_sync_log(
            request_id,
            min_level=request.args.get("level", "error"),
            only_levels=tuple(levels.split(",")) if levels else None,
        )
    except UnknownSyncError as error:
        return error_response(str(error), 404)
    return model_response(log)


@app.route("/api/syncs/<request_id>/log.txt")
def sync_log_download(request_id: str) -> Response:
    """One sync's whole log, detailed lines included, as a plain-text file to download."""
    try:
        text = sync_log_text(request_id)
    except UnknownSyncError as error:
        return Response(str(error), status=404, mimetype="text/plain")
    response = Response(text, mimetype="text/plain")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="sync-{request_id}.log"'
    )
    return response


@app.route("/api/chats", methods=["POST"])
def new_chat() -> Response:
    """Start a new chat with a first message, on the screen of the person who asked, through the workspace shell."""
    body = parse_request_body(NewChatRequest)
    try:
        start_new_chat(body.text, body.client_id)
    except NewChatError as error:
        return error_response(str(error), 503)
    return model_response(NewChatResponse(is_started=True), 201)


@app.route("/api/sync", methods=["POST"])
def sync() -> Response:
    """Start syncing one source, or every source when none is named; a sync already running is not started twice."""
    body = parse_request_body(SyncRequest)
    try:
        request_ids = start_sync(body.source_id)
    except UnknownSourceError as error:
        return error_response(str(error), 404)
    except SyncStartError as error:
        return error_response(str(error), 503)
    logger.info("Started sync of {}: {}", body.source_id or "every source", request_ids)
    return model_response(SyncResponse(request_ids=request_ids), 202)


@app.route("/_csp-report", methods=["POST"])
def content_security_policy_report() -> Response:
    """Where the browser reports what the page's security policy blocked."""
    body = request.get_json(force=True, silent=True)
    report = body.get("csp-report") if isinstance(body, dict) else None
    if not isinstance(report, dict):
        return Response(status=204)
    blocked, page, source, directive, line, sample = (
        str(report.get(key, ""))[:500]
        for key in (
            "blocked-uri",
            "document-uri",
            "source-file",
            "effective-directive",
            "line-number",
            "script-sample",
        )
    )
    # A block caused by a browser extension is the policy doing its job and is not logged.
    if blocked.startswith(BROWSER_EXTENSION_SCHEMES) or source.startswith(
        BROWSER_EXTENSION_SCHEMES
    ):
        return Response(status=204)
    # An inline script or style is reported as "inline": say where it is and how it starts instead.
    where = f" at {source}:{line}" if source and line else ""
    starting = f" starting {sample!r}" if sample else ""
    remedy = (
        "add its inline_script_source to CONTENT_SECURITY_POLICY if the page needs it"
        if blocked == "inline"
        else "add its origin to CONTENT_SECURITY_POLICY if the page needs it"
    )
    logger.error(
        "Content-Security-Policy blocked {!r} on {!r} ({}){}{}; {}",
        blocked,
        page,
        directive,
        where,
        starting,
        remedy,
    )
    return Response(status=204)


@app.route("/_static/<basename>")
def shell_module(basename: str) -> Response:
    """One of the browser-side files the workspace shell builds and every app serves from its own origin."""
    # The shell-built files and nothing else: a name that is not one of
    # them is a 404, so this route can never read outside that directory.
    mimetype = SHELL_STATIC_MODULE_TYPES.get(basename)
    if mimetype is None:
        abort(404)
    module_path = SHELL_STATIC_MODULES_DIR / basename
    if not module_path.is_file():
        abort(404)
    # Flask resolves a relative path against the app's own directory, not the cwd.
    response = send_file(module_path.absolute(), mimetype=mimetype)
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/health")
def health() -> Response:
    """Whether the app is up."""
    return model_response(HealthResponse(status="ok"))


def main() -> None:
    setup_logging()
    run_simple(
        "127.0.0.1", PORT, app, threaded=True, use_reloader=False, use_debugger=False
    )


if __name__ == "__main__":
    main()
