"""The Usage app: where the workspace's AI use goes -- plan limits over time, tokens per day, and which chats,
helpers, routines and apps used them.

Services run from /home/user/workspace (the repo root). A background thread samples the plan-limit files and reads
new transcript and call-log lines every few seconds into one SQLite store under ``DATA_DIR``; the page's requests
only read it.

- Persistent state lives under ``DATA_DIR`` (defined below), which defaults to ``data/.apps/usage/`` but honors the
  ``USAGE_DATA_DIR`` env var, so a preview can run against a *copy* of the store (see the update-app skill).
- Listen address: bind ``HOST`` and ``PORT`` (defined below), which default to the loopback address and this app's
  assigned port but honor the ``USAGE_HOST`` and ``USAGE_PORT`` env vars, so a preview can boot on a *spare* port
  alongside the live one. Never hardcode them at the ``run_simple`` call.

This is a synchronous Flask app served by the threaded Werkzeug server.
The app owns its own browser origin (the forwarder routes
``http://usage.<workspace-host>/`` straight to this port), so it serves
at ``/`` and root-absolute URLs, cookies, and service workers all work
unmodified -- nothing rewrites anything. Use ``flask_sock`` if you need
WebSockets.
"""

import base64
import hashlib
import json
import os
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from functools import cache, partial
from pathlib import Path
from typing import Final
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import resvg_py
from flask import Blueprint, Flask, Response, current_app, request, send_from_directory
from imbue.app_sdk.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    register_api_schema_route,
)
from imbue.app_sdk.errors import InvalidIdentityHeaderError
from imbue.app_sdk.identity import (
    IDENTITY_HEADER,
    is_owner_participant,
    parse_identity_header,
)
from imbue.app_sdk.routes import error_response, model_response
from imbue.app_sdk.shell_modules import (
    SHELL_MODULE_ROUTE_KEY,
    register_shell_module_routes,
)
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from loguru import logger
from pydantic import Field
from werkzeug.serving import run_simple
from workspace_themes.flask_routes import (
    THEME_STATIC_ROUTE_TABLE,
    register_workspace_theme_route,
)

from usage import store
from usage.agents import mngr_dir
from usage.api_models import EntityDetail, SummaryResponse
from usage.calls import call_log_dir
from usage.ingest import (
    MAX_RETRY_SECONDS,
    TICK_SECONDS,
    Ingestor,
    IngestStatus,
    open_ingestor_or_record_failure,
    run_ingest_thread,
)
from usage.interfaces import IngestStatusInterface, WorkspaceInterface
from usage.queries import entity_detail, summary
from usage.workspace import LiveWorkspace

DATA_DIR = Path(os.environ.get("USAGE_DATA_DIR", "data/.apps/usage"))

# The store: one SQLite file in WAL mode, which only the ingest thread writes; requests open it read-only.
DB_FILENAME = "usage.db"
# The furthest a time zone is from UTC, in minutes: a page's offset past it is cut to it.
MAX_OFFSET_MINUTES: Final = 14 * 60
ASSETS_DIR = Path(__file__).parent / "assets"


def db_path() -> Path:
    return DATA_DIR / DB_FILENAME


HOST = os.environ.get("USAGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("USAGE_PORT", "8020"))

# What the app is called and what it is for: its manifest's display_name and description.
DISPLAY_NAME = "Usage"
DESCRIPTION = "Where the workspace's AI use goes: plan limits over time, tokens per day, and which chats, helpers, routines and apps used them"

# The script every page serves (keep it on every page): it connects the page to
# the shell, reports where the page is on the handshake so the shell can reopen
# this app's window at the same place, and installs the element context menu.
# A page visited outside the shell runs it harmlessly: nothing arrives, and the
# menu's Explain and Modify rows grey out. While the app is a UI sketch, a control
# marked ``data-not-built`` does nothing when used except make the sketch's frame
# say it is not built yet, where it was used; the frame also labels it while the
# pointer or keyboard focus is on it.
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
  const notBuiltControl = (target) => target instanceof Element ? target.closest("[data-not-built]") : null;
  let labelled = null;
  const label = (control) => {
    if (control === labelled) return;
    labelled = control;
    const box = control === null ? null : control.getBoundingClientRect();
    window.parent.postMessage({
      type: "sketch:not-built-hover",
      box: box === null ? null : { left: box.left, top: box.top, width: box.width },
    }, "*");
  };
  document.addEventListener("pointerover", (event) => label(notBuiltControl(event.target)), true);
  document.documentElement.addEventListener("pointerleave", () => label(null));
  document.addEventListener("focusin", (event) => {
    if (event.target instanceof Element && event.target.matches(":focus-visible")) label(notBuiltControl(event.target));
  }, true);
  document.addEventListener("focusout", () => label(null), true);
  window.addEventListener("scroll", () => label(null), true);
  document.addEventListener("click", (event) => {
    const control = notBuiltControl(event.target);
    if (control === null) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    // A press from the keyboard has no pointer position: say it at the control instead.
    const box = control.getBoundingClientRect();
    const isFromPointer = event.detail > 0;
    window.parent.postMessage({
      type: "sketch:not-built",
      x: isFromPointer ? event.clientX : box.left,
      y: isFromPointer ? event.clientY : box.bottom,
    }, "*");
  }, true);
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
# inline blocks listed here by hash, fetches, sockets, images and the web app
# manifest (``default-src``) only from this origin, inline styles, frames of any http(s) page, no plugins. Anything else a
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


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(
        description="Always 'ok': the app is up, whether or not its ingest is reading"
    )
    ingest_stopped: str | None = Field(
        description="Why the ingest is not reading its sources while it retries; None while it reads"
    )


# What every route exchanges, which the app's API document publishes and every parse and answer
# is checked against (build-app skill, "The app describes its own API"): a route that reads or
# answers JSON names its pydantic models here and uses ``parse_request_body`` and
# ``model_response``; a page, a file or a stream is declared schemaless with the reason.
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the app's page"),
    ("GET", "/assets/{name}"): SchemalessRoute(
        reason="the page's script and stylesheet"
    ),
    ("GET", "/api/summary"): RouteModels(response_model=SummaryResponse),
    ("GET", "/api/entity"): RouteModels(response_model=EntityDetail),
    ("GET", "/health"): RouteModels(response_model=HealthResponse),
    ("GET", "/manifest.webmanifest"): SchemalessRoute(
        reason="the web app manifest a phone installs the app from"
    ),
    ("GET", "/icons/{name}"): SchemalessRoute(
        reason="a PNG home-screen icon the web app manifest names"
    ),
    SHELL_MODULE_ROUTE_KEY: SchemalessRoute(
        reason="a browser-side module the shell builds"
    ),
    ("GET", "/_static/workspace_theme.js"): SchemalessRoute(
        reason="the page kit's script, which the shell's build writes"
    ),
    ("GET", "/_static/workspace_theme.css"): SchemalessRoute(
        reason="the page kit's stylesheet (the design system's tokens), which the shell's build writes"
    ),
    **THEME_STATIC_ROUTE_TABLE,
    ("POST", "/_csp-report"): SchemalessRoute(
        reason="the browser's report of what the page's policy blocked"
    ),
}

# The app's own routes. ``create_app`` mounts them on an app together with what they read: the store's path and the
# workspace lookups, which each app holds (tests make one over fixtures; ``main`` makes the live one).
routes = Blueprint("usage", __name__)


# The page kit's script (docs/system/themeable-apps.md), which the shell's build writes. Relative to the repo root,
# where the supervised app runs.
PAGE_KIT_SCRIPT = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static/workspace_theme.js"
)
# The page kit's stylesheet beside it: the design system's tokens and its look for plain controls, which the page's
# own stylesheet reads and overrides (docs/system/themeable-apps.md).
PAGE_KIT_STYLESHEET = PAGE_KIT_SCRIPT.with_suffix(".css")


class UsageAppContext(FrozenModel):
    """What one app's routes read: where the store is and how the workspace is looked up."""

    store_path: Path = Field(
        description="The store file, which requests open read-only"
    )
    workspace: WorkspaceInterface = Field(
        description="The cached workspace lookups: accounts, app names and links, prices"
    )
    ingest_status: IngestStatusInterface = Field(
        description="Whether the ingest is reading its sources, which the page and the health probe show"
    )
    clock: Callable[[], datetime] = Field(
        default=lambda: datetime.now(UTC),
        description="What time it is, which decides today and the ranges (tests fix it)",
    )
    page_kit_script: Path = Field(
        default=PAGE_KIT_SCRIPT,
        description="The page kit's script, which the shell's build writes",
    )
    page_kit_stylesheet: Path = Field(
        default=PAGE_KIT_STYLESHEET, description="The page kit's stylesheet beside it"
    )


_CONTEXT_KEY: Final = "usage"


def create_app(context: UsageAppContext) -> Flask:
    """The Usage web app over ``context``'s store and workspace lookups."""
    flask_app = Flask("usage", static_folder=None)
    flask_app.extensions[_CONTEXT_KEY] = context
    flask_app.register_blueprint(routes)
    # The app describes its own API: an OpenAPI document of every route below, served at the
    # manifest's api_schema_path.
    register_api_schema_route(
        flask_app,
        DEFAULT_API_SCHEMA_PATH,
        title=DISPLAY_NAME,
        description=DESCRIPTION,
        route_table=ROUTE_TABLE,
    )
    # The browser-side modules the workspace shell builds, served from this app's
    # own origin at ``/_static/``: the app contract (how a page talks to the shell
    # framing it) and the element context menu. A module import is a fetch without
    # cookies, which the forwarder refuses across origins, so the page cannot load
    # them from the shell. The SDK fetches each from the running shell once; with no
    # shell (the app run on its own) they are a 404 and the page runs without the
    # shell's features.
    register_shell_module_routes(flask_app)
    # The workspace's themes and colour, from this app's own origin, so the page wears the one the shell names.
    register_workspace_theme_route(flask_app)
    return flask_app


def _context() -> UsageAppContext:
    return current_app.extensions[_CONTEXT_KEY]


@routes.route("/_static/workspace_theme.js")
def page_kit_script() -> Response:
    """The page kit's script: it puts the theme's stylesheet on the page and follows the theme the shell names."""
    script = _context().page_kit_script
    if not script.is_file():
        return Response(status=404)
    response = Response(script.read_bytes(), mimetype="text/javascript")
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.route("/_static/workspace_theme.css")
def page_kit_stylesheet() -> Response:
    """The page kit's stylesheet: the design system's tokens, which every colour on the page reads."""
    stylesheet = _context().page_kit_stylesheet
    if not stylesheet.is_file():
        return Response(status=404)
    response = Response(stylesheet.read_bytes(), mimetype="text/css")
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.after_app_request
def add_content_security_policy(response: Response) -> Response:
    if response.mimetype == "text/html":
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


# Keep this viewport tag on every page: it is what lays the page out at a phone's width, lets it draw
# under the status bar (pad with env(safe-area-inset-*)), and shrinks the page above the soft keyboard.
# Size a full-height layout with 100svh, never 100vh or 100dvh (.agents/shared/references/phone-layout.md).
VIEWPORT_TAG = (
    '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, '
    'interactive-widget=resizes-content">'
)

# Keep these links on every page as well. The manifest link is what lets a phone install the app to its home screen
# (served by ``web_manifest`` below), and its ``crossorigin="use-credentials"`` sends the cookie with the fetch, without
# which a shared workspace's gateway refuses it. iOS takes its home-screen icon from the touch icon link.
INSTALL_LINK_TAGS = (
    '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">'
    '<link rel="icon" type="image/png" href="/icons/icon-192.png">'
    '<link rel="apple-touch-icon" href="/icons/maskable-192.png">'
)

# The colour the manifest gives the phone for the installed app's launch screen and the icon tile's fallback: a
# literal, which neither can read from a token. The page's body itself is painted with the theme's var(--surface),
# of which this is the default theme's near-white.
PAGE_BACKGROUND_COLOR = "#ffffff"
# The colour an installed app's status bar (and, in Android Chrome, its navigation bar) is painted: the colour of the
# page's top edge, so the bar reads as part of the app. Change it with the top bar's or the background's colour.
THEME_COLOR = PAGE_BACKGROUND_COLOR
# How the installed app opens. "standalone" keeps the phone's status bar and navigation bar, which suits most apps.
# "fullscreen" hides both, for a reader, a game or a kiosk screen; read "Installed apps" in
# .agents/shared/references/phone-layout.md first.
DISPLAY_MODE = "standalone"

# The viewport tag's viewport-fit=cover lets the page draw under system UI, so assets/style.css pads the body by the
# safe-area insets.

# The app's icon (the manifest's ``icon``), which the home-screen icons are rendered from.
ICON_SVG_PATH = Path(__file__).resolve().parents[2] / "icon.svg"
# The PNG icons the web app manifest lists, by file name: each one's size and purpose. Android Chrome installs the app
# as a real Android app only with a 192 and a 512, and a launcher crops a maskable icon to its own shape, which the
# tile's rounded corners would otherwise show inside.
MANIFEST_ICONS: dict[str, tuple[int, str]] = {
    "icon-192.png": (192, "any"),
    "icon-512.png": (512, "any"),
    "maskable-192.png": (192, "maskable"),
    "maskable-512.png": (512, "maskable"),
}
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
# Every launcher's crop keeps at least the centred circle of 80 percent of a maskable icon's width, so its tile is
# shrunk to 80 percent on a square of the tile's background colour, which keeps the glyph inside that circle.
MASKABLE_TILE_SCALE = 0.8


def maskable_icon_svg(markup: str) -> str:
    """The icon ``markup`` shrunk onto a square of its background colour: the house style's first <rect>, else the page's."""
    tile = ElementTree.fromstring(markup)
    left, top, width, height = (
        float(part)
        for part in tile.get("viewBox", "0 0 216 216").replace(",", " ").split()
    )
    background = (
        next((rect.get("fill") for rect in tile.iter(f"{{{SVG_NAMESPACE}}}rect")), None)
        or PAGE_BACKGROUND_COLOR
    )
    margin = (1 - MASKABLE_TILE_SCALE) / 2
    tile.attrib.update(
        {
            "x": str(left + width * margin),
            "y": str(top + height * margin),
            "width": str(width * MASKABLE_TILE_SCALE),
            "height": str(height * MASKABLE_TILE_SCALE),
        }
    )
    square = ElementTree.Element(
        f"{{{SVG_NAMESPACE}}}svg", {"viewBox": f"{left} {top} {width} {height}"}
    )
    ElementTree.SubElement(
        square,
        f"{{{SVG_NAMESPACE}}}rect",
        {
            "x": str(left),
            "y": str(top),
            "width": str(width),
            "height": str(height),
            "fill": background,
        },
    )
    square.append(tile)
    return ElementTree.tostring(square, encoding="unicode")


@cache
def manifest_icon_png(file_name: str) -> bytes:
    """One of ``MANIFEST_ICONS``, rendered from the app's icon.svg once per run of the app."""
    size, purpose = MANIFEST_ICONS[file_name]
    markup = ICON_SVG_PATH.read_text()
    svg = maskable_icon_svg(markup) if purpose == "maskable" else markup
    return resvg_py.svg_to_bytes(svg_string=svg, width=size, height=size)


PAGE_BODY = (Path(__file__).parent / "assets" / "index.html").read_text(
    encoding="utf-8"
)


def is_share_guest(identity_header: str | None) -> bool:
    """Whether a request comes from someone other than the owner: a share's guest or a visiting agent, as the share
    gateway's ``X-Imbue-Identity`` header says. No header is the owner (an in-container caller, or the local
    forward); a header that does not parse is no proxy's, so it is taken as a guest's."""
    try:
        identity = parse_identity_header(identity_header)
    except InvalidIdentityHeaderError:
        return True
    return not is_owner_participant(identity)


def _reader() -> sqlite3.Connection:
    return store.connect_reader(_context().store_path)


def _range_args() -> tuple[str, tzinfo]:
    """The range the page asks for, and its time zone: ``tz_name`` (the browser's IANA zone), else the fixed offset
    ``tz`` (minutes east of UTC) that a page from before the zone was sent still names."""
    range_key = request.args.get("range", "7d")
    return range_key, browser_zone(request.args.get("tz_name"), request.args.get("tz"))


def browser_zone(zone_name: str | None, offset_minutes: str | None) -> tzinfo:
    """The browser's time zone: its IANA name when this machine knows it, else its offset from UTC, else UTC."""
    if zone_name:
        try:
            return ZoneInfo(zone_name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.debug(
                "Unknown time zone {!r} from the page; using its offset", zone_name
            )
    try:
        minutes = max(
            -MAX_OFFSET_MINUTES, min(MAX_OFFSET_MINUTES, int(offset_minutes or "0"))
        )
    except ValueError:
        minutes = 0
    return timezone(timedelta(minutes=minutes))


@routes.route("/")
def index() -> Response:
    """The app's page."""
    return Response(
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Usage</title>'
        + VIEWPORT_TAG
        + INSTALL_LINK_TAGS
        + '<link rel="stylesheet" href="/_static/workspace_theme.css">'
        + '<link rel="stylesheet" href="/assets/style.css">'
        + '<script src="/_static/workspace_theme.js"></script>'
        + "</head><body>"
        + PAGE_BODY
        + '<script type="module" src="/assets/app.js"></script>'
        + SHELL_PAGE_SCRIPT
        + "</body></html>",
        mimetype="text/html",
    )


@routes.route("/assets/<name>")
def asset(name: str) -> Response:
    """The page's script or stylesheet."""
    if name not in ("app.js", "style.css"):
        return Response(status=404)
    response = send_from_directory(ASSETS_DIR, name)
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.route("/api/summary")
def api_summary() -> Response:
    """Everything the page shows for a range.

    Query: ``range`` (``today``, ``7d`` or ``30d``), and ``tz_name``, the browser's IANA time zone, which decides
    where each day begins (``tz``, its offset from UTC in minutes, east positive, when the name is unknown). Answers the plan-limit cards, the pay-per-use spend,
    the last 30 days of tokens by source, every chat, agent, routine and app with use in the range, and the
    split per account.
    """
    range_key, zone = _range_args()
    context = _context()
    workspace = context.workspace
    stopped = context.ingest_status.stopped_reason()
    try:
        connection = _reader()
    except sqlite3.Error as e:
        return _store_unreadable(e, stopped)
    try:
        payload = summary(
            connection,
            range_key=range_key,
            zone=zone,
            now=_context().clock(),
            accounts=workspace.accounts(),
            app_names=workspace.app_names(),
            links=workspace.links(),
            prices=workspace.prices(),
            ingest_stopped=stopped,
        )
    except sqlite3.Error as e:
        return _store_unreadable(e, stopped)
    finally:
        connection.close()
    return model_response(payload)


def _store_unreadable(error: sqlite3.Error, stopped: str | None) -> Response:
    """The answer when the store cannot be read (not created yet, or from a newer version): why, for the page."""
    logger.warning("Failed to read the usage store: {}", error)
    reason = (
        f"Ingest stopped: {stopped}"
        if stopped
        else f"The usage store cannot be read: {error}"
    )
    return error_response(reason, 503)


@routes.route("/api/entity")
def api_entity() -> Response:
    """One row of "Where it went" in detail.

    Query: ``key`` (a row's ``key`` from the summary), ``range``, ``tz_name`` and ``tz`` as for the summary. Answers what
    opens it, the agents behind it, its calls from code, and its latest stored rows with their raw records.
    """
    range_key, zone = _range_args()
    key = request.args.get("key", "")
    workspace = _context().workspace
    try:
        connection = _reader()
    except sqlite3.Error as e:
        return _store_unreadable(e, _context().ingest_status.stopped_reason())
    try:
        payload = entity_detail(
            connection,
            key=key,
            range_key=range_key,
            zone=zone,
            now=_context().clock(),
            accounts=workspace.accounts(),
            app_names=workspace.app_names(),
            links=workspace.links(),
            prices=workspace.prices(),
            is_guest=is_share_guest(request.headers.get(IDENTITY_HEADER)),
        )
    except sqlite3.Error as e:
        return _store_unreadable(e, _context().ingest_status.stopped_reason())
    finally:
        connection.close()
    if payload is None:
        return error_response(f"nothing used AI as {key!r}", 404)
    return model_response(payload)


@routes.route("/_csp-report", methods=["POST"])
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


@routes.route("/health")
def health() -> Response:
    """Whether the app is up, and why its ingest is not reading if it is not."""
    return model_response(
        HealthResponse(
            status="ok", ingest_stopped=_context().ingest_status.stopped_reason()
        )
    )


@routes.route("/manifest.webmanifest")
def web_manifest() -> Response:
    """The web app manifest: what a phone installs the app to its home screen from."""
    manifest = {
        "id": "/",
        "name": DISPLAY_NAME,
        "short_name": DISPLAY_NAME,
        "description": DESCRIPTION,
        "start_url": "/",
        "scope": "/",
        "display": DISPLAY_MODE,
        "background_color": PAGE_BACKGROUND_COLOR,
        "theme_color": THEME_COLOR,
        "icons": [
            {
                "src": f"/icons/{file_name}",
                "sizes": f"{size}x{size}",
                "type": "image/png",
                "purpose": purpose,
            }
            for file_name, (size, purpose) in MANIFEST_ICONS.items()
        ],
    }
    response = Response(json.dumps(manifest), mimetype="application/manifest+json")
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.route("/icons/<name>")
def manifest_icon(name: str) -> Response:
    """A PNG home-screen icon the web app manifest names, rendered from the app's icon.svg."""
    if name not in MANIFEST_ICONS:
        return Response(status=404)
    response = Response(manifest_icon_png(name), mimetype="image/png")
    response.headers["Cache-Control"] = "no-cache"
    return response


def open_live_ingestor(store_path: Path) -> Ingestor:
    """The ingest over the live sources, writing the store at ``store_path`` (which it creates or migrates)."""
    return Ingestor(
        connection=store.connect_writer(store_path),
        mngr_root=mngr_dir(),
        call_dir=call_log_dir(),
    )


def start_ingest(store_path: Path, status: IngestStatusInterface) -> threading.Event:
    """Open (creating or migrating) the store and start the ingest thread over the live sources; set the returned
    event to stop it.

    A store that fails to open (one from a newer version of the app, say) does not stop the app: the reason is kept in
    ``status`` for the page, and the thread tries again after a wait.
    """
    stop = threading.Event()
    open_ingestor = partial(open_live_ingestor, store_path)
    threading.Thread(
        target=run_ingest_thread,
        args=(
            open_ingestor_or_record_failure(open_ingestor, status),
            open_ingestor,
            stop,
            TICK_SECONDS,
            MAX_RETRY_SECONDS,
            status,
        ),
        name="usage-ingest",
        daemon=True,
    ).start()
    return stop


def main() -> None:
    setup_logging()
    status = IngestStatus()
    # The ingest opens the store first: requests open it read-only, and only the ingest creates or migrates it.
    start_ingest(db_path(), status)
    app = create_app(
        UsageAppContext(
            store_path=db_path(), workspace=LiveWorkspace(), ingest_status=status
        )
    )
    run_simple(HOST, PORT, app, threaded=True, use_reloader=False, use_debugger=False)


if __name__ == "__main__":
    main()
