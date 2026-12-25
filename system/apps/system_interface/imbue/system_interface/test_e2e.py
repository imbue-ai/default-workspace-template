"""End-to-end tests for the desktop shell using Playwright.

These tests start a real Flask server (threaded Werkzeug) over a registry of stub apps served by
stand-in pages over loopback, then use Playwright to drive the shell exactly
as a user would: every open goes through a shortcut, a launcher row, a page's own ``shell:open``,
an agent op, or a deep link; every gesture through the pointer; and every assertion on state reads
the shell's own API or its files. The framed pages are static stand-ins that import the shell's
served ``app_contract.js`` and speak the contract, so titles, URL following, and ``shell:open``
are exercised for real. The shell knows no app by name, so a stub app is every app.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Generator

import pytest
from app_manifest.manifest import RESERVED_LAUNCH_PARAM_NAMES
from app_manifest.manifest import TitleBarStyle
from app_manifest.manifest import WindowOpensAt
from app_manifest.manifest import WindowSettings
from flask import Flask
from flask import Response
from flask import jsonify
from flask import request
from playwright.sync_api import BrowserContext
from playwright.sync_api import FloatRect
from playwright.sync_api import Frame
from playwright.sync_api import Locator
from playwright.sync_api import Page
from playwright.sync_api import Position
from playwright.sync_api import WebSocket
from playwright.sync_api import WebSocketRoute
from playwright.sync_api import expect
from pydantic import Field
from workspace_themes.contract import BUILTIN_THEMES_DIRECTORY

from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr.utils.polling import poll_until
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.config import Config
from imbue.system_interface.profiles import DEFAULT_SHARE_ENV_PATH
from imbue.system_interface.server import create_application
from imbue.system_interface.shell.desktop_document import OPEN_CORNER_INSET
from imbue.system_interface.shell.share_grants import DEFAULT_SHARE_GRANTS_PATH
from imbue.system_interface.shell.testing import files_registry_row
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import message_handling_app
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import running_files
from imbue.system_interface.shell.testing import write_registry
from imbue.system_interface.shell.testing import write_rollback_point
from imbue.system_interface.shell.testing import write_stub_update_self_script
from imbue.system_interface.shell.tour import OFFER_TOUR_FILENAME
from imbue.system_interface.shell.wallpapers import DEFAULT_WALLPAPER_FILES_DIRECTORY
from imbue.system_interface.shell.window_paths import WINDOW_PATHS_DIRNAME
from imbue.system_interface.testing import build_test_state
from imbue.system_interface.testing import is_e2e_browser_installed
from imbue.system_interface.testing import is_server_answering
from imbue.system_interface.testing import listening_loopback_socket
from imbue.system_interface.testing import serve_app
from imbue.system_interface.wsgi import make_threaded_server
from imbue.system_interface.wsgi import make_threaded_server_on


def _frontend_built() -> bool:
    """Whether the frontend has been built: without ``static/index.html`` the server answers a placeholder, and
    without ``static/_static/app_contract.js`` the stand-in pages cannot speak to the shell."""
    static = Path(__file__).parent / "static"
    return (static / "index.html").is_file() and (static / "_static" / "app_contract.js").is_file()


pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not is_e2e_browser_installed(), reason="Playwright browsers not installed"),
    pytest.mark.skipif(
        not _frontend_built(),
        reason="System interface frontend not built (run `cd system && npm run build`); skipping e2e.",
    ),
]

# The default desktop every shell starts with (desktops.py). Its backdrop draws the workspace owner's shortcuts, which
# are seeded from the registry (shortcuts.py).
_HOME_DESKTOP_ID = "home"

# How long a negative assertion ("nothing more opened") gives the shell before reading its state.
_NEGATIVE_SETTLE_MS = 1000

# Longer than the shell takes to post its focus grants to a window it has raised.
_FOCUS_GRANT_SCHEDULE_MS = 1500

# Longer than the shell goes on taking a focus landing in a page for that page's answer to a message it posted it.
_PROMPT_SETTLE_MS = 500

# The stub app the machine offers: an app with one launch path, ``new`` at ``/new``, and a
# focus-mode default shortcut for it. Its pages are the stand-ins the stub serves at every other path.
_STUB_APP_NAME = "docs"
_STUB_APP_DISPLAY_NAME = "Docs"
_STUB_LAUNCH_ID = "new"
_STUB_LAUNCH_LABEL = "New docs"
_STUB_LAUNCH_PATH = "/new"
_STUB_SHORTCUT_KEY = f"{_STUB_APP_NAME}:{_STUB_LAUNCH_ID}"

# A second stub app, offered when a test needs two apps (the launcher's filter, shortcut collisions).
_SECOND_APP_NAME = "notes"
_SECOND_APP_DISPLAY_NAME = "Notes"
_SECOND_SHORTCUT_KEY = f"{_SECOND_APP_NAME}:{_STUB_LAUNCH_ID}"

# A pinned stub app (pinned-taskbar-entries plan), offered when a test needs a pinned window: its root is the home
# path, and its pin is what the chat's manifest declares. Its two further launch paths take typed text
# (launcher-and-getting-started plan section 3.1), so it is what the launcher's free-text rows run.
_PINNED_APP_NAME = "buddy"
_PINNED_APP_DISPLAY_NAME = "Buddy"
_PINNED_HOME_PATH = "/"
_PINNED_NEW_LAUNCH_ID = "new"
_PINNED_SEND_LAUNCH_ID = "send"
_PINNED_DRAFT_LAUNCH_ID = "draft"
_PINNED_APP_CHAT_LAUNCH_ID = "app-chat"
_PINNED_APP_PARAM = "app"
_PINNED_APP_DISPLAY_NAME_PARAM = "app_display_name"
_PINNED_TEXT_PARAM = "message"

# The query parameter a stub's POST launch path names itself under in the page path it answers.
_LAUNCHED_VIA_PARAM = "via"

# The page's query that has the onboarding checklist come up as soon as the agent works; the frontend's unit tests
# pin the length of its wait.
_CHECKLIST_AT_ONCE_QUERY = "?checklist_wait_ms=0"

# The metrics of the default theme (frontend/src/theme/default.css), for driving gestures by pixel.
_CELL_WIDTH = 96
_CELL_HEIGHT = 112
_GRID_INSET = 16
_SNAP_THRESHOLD = 16
_GEOMETRY_TOLERANCE_PX = 4
# How far in from the backdrop's right and bottom edges a window moved off the shortcuts is left: more than a
# window's corner radius, so a maximized window in front covers all of its page.
_BACKDROP_CORNER_CLEARANCE_PX = 24
# The most the compact title bar's own padding sets its icon in from the bar's left edge.
_COMPACT_BAR_INSET_MAX_PX = 16
# The heights in CSS pixels a fitted window's page says its content needs: first, then after its content grows.
_FIRST_CONTENT_HEIGHT = 180
_GROWN_CONTENT_HEIGHT = 260
# How much taller than its page's content a person drags a fitted window.
_DRAGGED_EXTRA_HEIGHT = 60
# The size, in pixels, of the window the corner-panel test's stub app declares it first opens at.
_OPEN_WIDTH = 260
_OPEN_HEIGHT = 220
# The window settings of a small panel whose page sets its window's height.
_FITTED_WINDOW = WindowSettings(title_bar=TitleBarStyle.COMPACT, can_maximize=False, fits_content_height=True)
# imbue/system_interface/test_e2e.py -> the template's root, whose built-in theme folders a themed shell copies.
_TEMPLATE_ROOT = Path(__file__).resolve().parents[5]
_BUILTIN_THEMES = ("standard", "mac-classic", "windows-2000")
# The embed contract the frontends bundle, fetched from the pinned mngr (system/scripts/fetch_mngr_assets.sh).
_VENDORED_EMBED_CONTRACT = (
    _TEMPLATE_ROOT / "system/vendor/mngr-assets/apps/minds/imbue/minds/desktop_client/static/embed_contract.js"
)
# Where the theme test sets its window: clear of the shortcuts, with room past its every edge for the resizes.
_OPEN_SPOT = (260.0, 60.0)
# How far from a window control's centre, each way, a press must still land on it, however small a theme draws it.
_CONTROL_TARGET_REACH_PX = 6


class E2EServer(FrozenModel):
    """Handle to a running e2e server and its fixtures."""

    base_url: str = Field(description="The shell's loopback URL")
    state_dir: Path = Field(description="The shell's state directory")
    repo_root: Path = Field(description="The workspace root the update notice reads its record under")
    stub_url: str = Field(description="The stub app's loopback URL, where its pages are framed from")
    pinned_url: str = Field(default="", description="The pinned stub app's loopback URL; empty when none is offered")
    registry_path: Path = Field(description="The registry file the shell and ``workspace-layout`` read")
    agent_events_path: Path = Field(
        description="The agents event file the avatar's mood is read from, absent at first"
    )
    theme: str | None = Field(default=None, description="The built-in theme the workspace wears by default, if set")


def _get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def _json_post_request(url: str, payload: dict[str, Any]) -> urllib.request.Request:
    return urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )


def _post_json(url: str, payload: dict[str, Any]) -> Any:
    with urllib.request.urlopen(_json_post_request(url, payload), timeout=5) as response:
        return json.loads(response.read())


@contextlib.contextmanager
def _running_e2e_server(
    tmp_path: Path,
    is_second_app_offered: bool = False,
    # The pinned stub's ``[pin]`` as ``(style, scope, default_mode)``; None offers no pinned app.
    pin: tuple[str, str, str] | None = None,
    # Further registry rows, for apps a test serves itself.
    extra_rows: tuple[str, ...] = (),
    # Whether the second app's pages nest a frame that takes the focus when the shell grants it, as the terminal's do.
    is_second_app_terminal_like: bool = False,
    # The stub app's default shortcut mode. ``focus`` makes it a one-window app, whose every launch lands in the
    # window the desktop already holds; ``new`` lets each launch open a window of its own.
    stub_shortcut_mode: str = "focus",
    # A built-in theme the workspace wears by default; None leaves the standard look and no theme folders.
    theme: str | None = None,
    # The stub app's ``[window]`` table; None leaves it out of its row, which reads as the standard window.
    stub_window: WindowSettings | None = None,
    # Whether the stub app's manifest says its pages listen, so the shell hands their frames the microphone.
    does_stub_app_listen: bool = False,
) -> Generator[E2EServer, None, None]:
    """Run the shell on a free port over the stub app (and the second one when asked).

    With ``pin`` another stub app is registered with that pin, so every desktop holds its pinned window, and with
    POST launch paths taking typed and drafted text, so the launcher has its free-text rows and the avatar dialog
    its draft.
    """
    registry_path = tmp_path / "registry" / "apps.toml"
    # Held until the shell's server adopts it: the stubs below bind ports of their own first, and a port picked
    # and given back could be handed to one of them.
    with listening_loopback_socket() as shell_listener:
        port = shell_listener.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"

        # The stubs serve first, so the registry can name where their pages are framed from.
        second_serving = (
            serve_app(_stub_app(base_url, is_terminal_like=is_second_app_terminal_like))
            if is_second_app_offered
            else contextlib.nullcontext()
        )
        pinned_serving = serve_app(_stub_app(base_url)) if pin is not None else contextlib.nullcontext()
        with (
            pytest.MonkeyPatch.context() as monkeypatch,
            serve_app(_stub_app(base_url)) as stub_served,
            second_serving as second_served,
            pinned_serving as pinned_served,
        ):
            stub_url = stub_served.http_url
            rows = [
                registry_row_toml(
                    _STUB_APP_NAME,
                    stub_url,
                    default_shortcuts=[(_STUB_LAUNCH_ID, stub_shortcut_mode)],
                    display_name=_STUB_APP_DISPLAY_NAME,
                    launch_paths=((_STUB_LAUNCH_ID, _STUB_LAUNCH_LABEL, _STUB_LAUNCH_PATH),),
                    window=stub_window,
                    uses_microphone=does_stub_app_listen,
                )
            ]
            if second_served is not None:
                rows.append(
                    registry_row_toml(
                        _SECOND_APP_NAME,
                        second_served.http_url,
                        default_shortcuts=[(_STUB_LAUNCH_ID, "focus")],
                        display_name=_SECOND_APP_DISPLAY_NAME,
                        launch_paths=((_STUB_LAUNCH_ID, "New notes", _STUB_LAUNCH_PATH),),
                    )
                )
            if pinned_served is not None and pin is not None:
                rows.append(
                    registry_row_toml(
                        _PINNED_APP_NAME,
                        pinned_served.http_url,
                        display_name=_PINNED_APP_DISPLAY_NAME,
                        pin=(_PINNED_HOME_PATH, *pin),
                        # The pin's home path is a plain page, as the chat's root is; the other four are POST launch
                        # paths as the chat's, two taking typed text, one a draft, and one about an app, which takes an
                        # ask's text too.
                        launch_paths=(
                            ("root", _PINNED_APP_DISPLAY_NAME, _PINNED_HOME_PATH),
                            (_PINNED_NEW_LAUNCH_ID, f"New {_PINNED_APP_DISPLAY_NAME}", "/new"),
                            (_PINNED_SEND_LAUNCH_ID, f"Send to {_PINNED_APP_DISPLAY_NAME.lower()}...", "/send"),
                            (_PINNED_DRAFT_LAUNCH_ID, f"Draft into {_PINNED_APP_DISPLAY_NAME.lower()}", "/draft"),
                            (_PINNED_APP_CHAT_LAUNCH_ID, "Chat about this app", f"/{_PINNED_APP_CHAT_LAUNCH_ID}"),
                        ),
                        launch_params={
                            _PINNED_NEW_LAUNCH_ID: [_PINNED_TEXT_PARAM],
                            _PINNED_SEND_LAUNCH_ID: [_PINNED_TEXT_PARAM],
                            _PINNED_DRAFT_LAUNCH_ID: [_PINNED_TEXT_PARAM],
                            _PINNED_APP_CHAT_LAUNCH_ID: [
                                _PINNED_APP_PARAM,
                                _PINNED_APP_DISPLAY_NAME_PARAM,
                                _PINNED_TEXT_PARAM,
                            ],
                        },
                        launch_text_params={
                            _PINNED_NEW_LAUNCH_ID: _PINNED_TEXT_PARAM,
                            _PINNED_SEND_LAUNCH_ID: _PINNED_TEXT_PARAM,
                            _PINNED_APP_CHAT_LAUNCH_ID: _PINNED_TEXT_PARAM,
                        },
                        launch_draft_params={_PINNED_DRAFT_LAUNCH_ID: _PINNED_TEXT_PARAM},
                        launch_app_params={
                            _PINNED_APP_CHAT_LAUNCH_ID: (_PINNED_APP_PARAM, _PINNED_APP_DISPLAY_NAME_PARAM)
                        },
                        launch_methods={
                            _PINNED_NEW_LAUNCH_ID: "POST",
                            _PINNED_SEND_LAUNCH_ID: "POST",
                            _PINNED_DRAFT_LAUNCH_ID: "POST",
                            _PINNED_APP_CHAT_LAUNCH_ID: "POST",
                        },
                    )
                )
            write_registry(registry_path, *rows, *extra_rows)
            monkeypatch.setenv("MINDS_APPS_FILE", str(registry_path))
            monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", base_url)
            state_dir = tmp_path / "shell-state"
            config = Config(system_interface_host="127.0.0.1", system_interface_port=port)
            repo_root = tmp_path / "repo"
            if theme is not None:
                shutil.copytree(_TEMPLATE_ROOT / BUILTIN_THEMES_DIRECTORY, repo_root / BUILTIN_THEMES_DIRECTORY)
            agent_events_path = tmp_path / "mngr-events" / "events.jsonl"
            agent_events_path.parent.mkdir()
            state = build_test_state(
                config=config,
                shell_state_directory=state_dir,
                repo_root=repo_root,
                agent_events_path=agent_events_path,
                wallpaper_files_directory=repo_root / DEFAULT_WALLPAPER_FILES_DIRECTORY,
            )
            app = create_application(state)
            # Started here, inside the stubs' contexts, so the shutdown below owns it whatever fails first.
            server = make_threaded_server_on(shell_listener, app)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                wait_for(
                    lambda: is_server_answering(base_url),
                    timeout=10.0,
                    poll_interval=0.1,
                    error_message=f"workspace server did not come up at {base_url}",
                )
                # Started only once the apps are serving: the first liveness probe must find them answering.
                state.shell.start()
                if theme is not None:
                    _post_json(f"{base_url}/api/themes/default", {"theme": theme})
                try:
                    yield E2EServer(
                        base_url=base_url,
                        state_dir=state_dir,
                        repo_root=repo_root,
                        stub_url=stub_url,
                        pinned_url=pinned_served.http_url if pinned_served is not None else "",
                        registry_path=registry_path,
                        agent_events_path=agent_events_path,
                        theme=theme,
                    )
                finally:
                    state.shell.stop()
            finally:
                server.shutdown()
                thread.join(timeout=5.0)
                server.server_close()


@pytest.fixture
def e2e_server(tmp_path: Path) -> Generator[E2EServer, None, None]:
    """Start the shell over the one stub app."""
    with _running_e2e_server(tmp_path) as server:
        yield server


@pytest.fixture(params=_BUILTIN_THEMES)
def themed_e2e_server(tmp_path: Path, request: pytest.FixtureRequest) -> Generator[E2EServer, None, None]:
    """The shell over the one stub app, wearing each built-in theme as the workspace's default in turn."""
    with _running_e2e_server(tmp_path, theme=request.param) as server:
        yield server


# A page for a stub window's frame, served by the stub app itself on its loopback origin (a page a Playwright route
# fulfils has no network origin, and Chromium's local-network policy then refuses it the shell's contract module).
# It imports the shell's served contract module and connects: it reports its location (path and a title derived
# from it) once greeted, and exposes the verbs the tests drive (navigate in place, ask for an open, ask an agent
# about its app). A navigable
# page declares the capability and shows a pushed path in place; a plain one declares nothing, so the shell reloads
# its frame to move it. Its ``#held`` input is state no reload survives, it records each shown and hidden it is
# told, and each press and wheel it receives, and its body is taller than the frame so a wheel scrolls it. It
# installs the served element context menu as a scaffolded app's page does, so a right-click in the frame drafts
# through the shell. A terminal-like page nests a frame (``_PTY_PAGE``) and passes both its ``shell:shown`` and the
# shell's ``ttyd-focus`` on to it. ``__fitContentTo(height)`` makes a block at the top of the page that tall and has
# the shell told its size (``reportContentHeight``), as a page whose window fits its content does. Its ``#pic`` is a
# 3 by 2 image of the page's own, drawn larger in a corner, and its ``#task`` has rows of its own in the menu, of
# every kind, whose picks it records in ``__picked``; both sit on the right edge, clear of the links a test appends
# at the end of the body.
_STUB_PAGE_TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><title>Stub</title></head><body>
<div id="where"></div><input id="held" value="" /><div style="height: 4000px"></div>
<div id="task" style="position: fixed; right: 4px; bottom: 32px">task</div>
<img id="pic" alt="" style="position: fixed; right: 4px; bottom: 4px; width: 24px; height: 24px"
  src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAYAAACddGYaAAAAEUlEQVR4nGM4ISf3H4YZkDkAmxUME7OZWHkAAAAASUVORK5CYII=" />
<script type="module">
import { connectToShell } from "__BASE_URL__/_static/app_contract.js";
import { installElementContextMenu } from "__BASE_URL__/_static/context_menu.js";
const isNavigable = __NAVIGABLE__;
const isTerminalLike = __TERMINAL_LIKE__;
const where = document.getElementById("where");
const titleOf = (path) => "Stub " + path;
const here = () => location.pathname + location.search;
const show = (path) => { where.textContent = path; document.title = titleOf(path); };
show(here());
window.__navigations = [];
window.__presses = 0;
window.__wheels = 0;
window.__visibility = [];
window.addEventListener("pointerdown", () => { window.__presses += 1; });
window.addEventListener("wheel", () => { window.__wheels += 1; }, { passive: true });
const pty = isTerminalLike ? document.createElement("iframe") : null;
const focusPty = () => pty?.contentWindow?.postMessage({ type: "ttyd-focus" }, "*");
if (pty !== null) {
  pty.src = "/__pty";
  pty.style.cssText = "width: 100%; height: 120px; border: 0";
  document.body.prepend(pty);
  window.addEventListener("message", (event) => {
    if (event.source === window.parent && event.data?.type === "ttyd-focus") focusPty();
  });
}
const handlers = {
  onHandshake(handshake) {
    window.__handshake = handshake;
    connection.location(here(), titleOf(here()));
  },
  onShown: () => {
    window.__visibility.push("shown");
    focusPty();
  },
  onHidden: () => window.__visibility.push("hidden"),
};
if (isNavigable) {
  handlers.capabilities = { navigation: true, closeChord: false };
  handlers.onNavigate = (path) => {
    history.replaceState(null, "", path);
    show(path);
    window.__navigations.push(path);
  };
}
const connection = connectToShell(handlers);
window.__picked = [];
installElementContextMenu({
  connection,
  handshake: () => window.__handshake ?? null,
  extraRows: (target) =>
    target.element.id !== "task"
      ? []
      : [
          { kind: "check", key: "pinned", label: "Pinned", isChecked: true, onToggle: () => window.__picked.push("pinned") },
          {
            kind: "submenu",
            key: "move",
            label: "Move to",
            rows: () => [{ kind: "action", key: "move-inbox", label: "Inbox", onSelect: () => window.__picked.push("move-inbox") }],
          },
          { kind: "divider" },
          { kind: "action", key: "delete", label: "Delete", tone: "danger", icon: "trash", onSelect: () => window.__picked.push("delete") },
        ],
});
window.__navigateTo = (path) => {
  history.pushState(null, "", path);
  show(path);
  connection.location(path, titleOf(path));
};
window.__openPath = (path, ifPresent) => connection.openPath(path, ifPresent);
window.__askAgent = (text) => connection.askAgent(text);
let fittedContent = null;
window.__fitContentTo = (height) => {
  if (fittedContent === null) {
    fittedContent = document.createElement("div");
    document.body.prepend(fittedContent);
    connection.reportContentHeight(fittedContent);
  }
  fittedContent.style.height = `${height}px`;
};
</script></body></html>"""

# How long a terminal-like page's pty keeps the thread busy after it takes the focus, as a terminal client starting does.
_PTY_STALL_MS = 120

# The frame a terminal-like page nests: its input takes the focus when the page grants it, and each grant is counted.
_PTY_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Pty</title></head><body>
<input id="pty" value="" />
<script>
window.__grants = 0;
window.addEventListener("message", (event) => {
  if (event.data?.type !== "ttyd-focus") return;
  window.__grants += 1;
  document.getElementById("pty").focus();
  const busyUntil = performance.now() + __STALL_MS__;
  while (performance.now() < busyUntil);
});
</script></body></html>"""

# The cookie a browser context sets on a stub origin to be served the plain (non-navigable) page.
_PLAIN_PAGE_COOKIE = "stub-page"
_PLAIN_PAGE_COOKIE_VALUE = "plain"


def _stub_page_html(base_url: str, is_navigable: bool, is_terminal_like: bool = False) -> str:
    return (
        _STUB_PAGE_TEMPLATE.replace("__BASE_URL__", base_url)
        .replace("__NAVIGABLE__", "true" if is_navigable else "false")
        .replace("__TERMINAL_LIKE__", "true" if is_terminal_like else "false")
    )


def _stub_app(base_url: str, is_terminal_like: bool = False) -> Flask:
    """The stub app: the stand-in page at every GET path, and at every POST path a launch that answers the page it
    opens, the root with the launch path and the posted params (the shell's envelope aside) as its query. Every
    launch posted is kept for the tests to read at ``/__launches``."""
    app = Flask("stub")
    launches: list[dict[str, Any]] = []

    def _page(path: str = "") -> Response:
        is_navigable = request.cookies.get(_PLAIN_PAGE_COOKIE) != _PLAIN_PAGE_COOKIE_VALUE
        return Response(_stub_page_html(base_url, is_navigable, is_terminal_like), mimetype="text/html")

    def _serve_pty_page() -> Response:
        return Response(_PTY_PAGE.replace("__STALL_MS__", str(_PTY_STALL_MS)), mimetype="text/html")

    def _launch(path: str) -> Response:
        body = request.get_json()
        assert isinstance(body, dict), "a launch is posted as a JSON object"
        launches.append({"path": f"/{path}", "body": body})
        params = {name: value for name, value in body.items() if name not in RESERVED_LAUNCH_PARAM_NAMES}
        return jsonify({"path": _launched_page_path(path, params)})

    def _serve_posted_launches() -> Response:
        return jsonify(launches)

    app.add_url_rule("/", view_func=_page, endpoint="stub_page_root", methods=["GET"])
    app.add_url_rule("/__launches", view_func=_serve_posted_launches, endpoint="stub_launches", methods=["GET"])
    app.add_url_rule("/__pty", view_func=_serve_pty_page, endpoint="stub_pty", methods=["GET"])
    app.add_url_rule("/<path:path>", view_func=_page, endpoint="stub_page", methods=["GET"])
    app.add_url_rule("/<path:path>", view_func=_launch, endpoint="stub_launch", methods=["POST"])
    return app


def _launched_page_path(launch_path: str, params: dict[str, Any]) -> str:
    """The page a stub's POST launch path at ``/<launch_path>`` answers for ``params``."""
    return "/?" + urllib.parse.urlencode({_LAUNCHED_VIA_PARAM: launch_path, **params})


def _posted_launches(app_url: str) -> list[dict[str, Any]]:
    """Every launch the stub app at ``app_url`` was posted, as ``{"path", "body"}``, oldest first."""
    return list(_get_json(f"{app_url}/__launches"))


def _use_plain_pages(context: BrowserContext, server: E2EServer) -> None:
    """Have the stub app serve this context the plain page, the one without in-place navigation."""
    context.add_cookies([{"name": _PLAIN_PAGE_COOKIE, "value": _PLAIN_PAGE_COOKIE_VALUE, "url": server.stub_url}])


def _desktops(base_url: str) -> list[dict[str, Any]]:
    return list(_get_json(f"{base_url}/api/desktops")["desktops"])


def _desktop(base_url: str, desktop_id: str = _HOME_DESKTOP_ID) -> dict[str, Any]:
    return next(desktop for desktop in _desktops(base_url) if desktop["id"] == desktop_id)


def _windows(base_url: str, desktop_id: str = _HOME_DESKTOP_ID) -> list[dict[str, Any]]:
    return list(_desktop(base_url, desktop_id)["windows"])


def _own_shortcuts(base_url: str) -> list[dict[str, Any]]:
    """The workspace owner's shortcuts, which every desktop of theirs draws, off the API: a request with no
    identity is the owner's."""
    answer = _get_json(f"{base_url}/api/shortcuts/me")
    assert answer["person"] == "owner"
    return list(answer["shortcuts"])


def _shortcut_cells(base_url: str) -> dict[str, tuple[int, int]]:
    """Each of the owner's shortcuts' cell by its ``app:launch`` key, off the API."""
    return {
        f"{shortcut['target']['app']}:{shortcut['target']['launch']}": (
            shortcut["cell"]["column"],
            shortcut["cell"]["row"],
        )
        for shortcut in _own_shortcuts(base_url)
    }


def _placements(base_url: str, client_id: str, desktop_id: str = _HOME_DESKTOP_ID) -> dict[str, dict[str, Any]]:
    """The client's stored placements of the desktop by window id, straight off the API."""
    layout = _get_json(f"{base_url}/api/placements/{desktop_id}?client={urllib.parse.quote(client_id)}")
    return {placement["window_id"]: placement for placement in layout["placements"]}


def _placement_file(state_dir: Path, client_id: str, desktop_id: str = _HOME_DESKTOP_ID) -> Path:
    return state_dir / "placements" / desktop_id / f"{client_id}.json"


def _stored_placements(
    state_dir: Path, client_id: str, desktop_id: str = _HOME_DESKTOP_ID
) -> dict[str, dict[str, Any]]:
    path = _placement_file(state_dir, client_id, desktop_id)
    if not path.is_file():
        return {}
    return {placement["window_id"]: placement for placement in json.loads(path.read_text())["placements"]}


def _wait_for_stored_placement(
    server: E2EServer,
    client_id: str,
    window_id: str,
    predicate: Callable[[dict[str, Any]], bool],
    what: str,
    desktop_id: str = _HOME_DESKTOP_ID,
) -> dict[str, Any]:
    """Wait until the client's placement file holds a placement of ``window_id`` satisfying ``predicate``."""

    def _saved() -> bool:
        placement = _stored_placements(server.state_dir, client_id, desktop_id).get(window_id)
        return placement is not None and predicate(placement)

    wait_for(_saved, timeout=15.0, poll_interval=0.1, error_message=f"autosave never wrote {what} for {window_id}")
    return _stored_placements(server.state_dir, client_id, desktop_id)[window_id]


def _wait_for_reported_backdrop(server: E2EServer, client_id: str) -> None:
    """Wait until the shell knows the backdrop size the client's page reports once it has arrived, which the shell
    sizes a window's first frame by."""
    wait_for(
        lambda: any(
            client["id"] == client_id and client["viewport"] is not None
            for client in _get_json(f"{server.base_url}/api/clients")["clients"]
        ),
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the page of {client_id} never reported its backdrop size",
    )


def _assert_no_further_window(page: Page, server: E2EServer, expected_ids: list[str]) -> None:
    """The shell opened nothing beyond ``expected_ids``: a negative nothing announces, so this settles once and
    then reads the desktop's windows."""
    page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
    assert [window["id"] for window in _windows(server.base_url)] == expected_ids


def _wait_for_window_count(base_url: str, count: int, desktop_id: str = _HOME_DESKTOP_ID) -> list[dict[str, Any]]:
    wait_for(
        lambda: len(_windows(base_url, desktop_id)) == count,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"desktop {desktop_id} never held {count} window(s)",
    )
    return _windows(base_url, desktop_id)


def _broadcast_op(base_url: str, op: str, args: dict[str, Any]) -> dict[str, Any]:
    """POST an op to ``/api/layout/broadcast`` the way ``workspace-layout`` does, retrying while the shell
    has not yet registered the client the op names (a 404 or 412)."""
    answer: dict[str, Any] = {}

    def _attempt() -> bool:
        try:
            answer.update(_post_json(f"{base_url}/api/layout/broadcast", {"op": op, "args": args, "requester": None}))
            return True
        except urllib.error.HTTPError as e:
            if e.code in (404, 412):
                return False
            raise AssertionError(f"op {op!r} refused with HTTP {e.code}: {e.read().decode(errors='replace')}") from e
        except (TimeoutError, urllib.error.URLError):
            return False

    wait_for(_attempt, timeout=15.0, poll_interval=0.2, error_message=f"op {op!r} never succeeded")
    return answer


def _client_id(page: Page | Frame) -> str:
    """The client the page is: the one the shell names for the page's browser and whoever its requests come as."""
    answer = page.evaluate(
        """async () => {
            const browserId = encodeURIComponent(localStorage.getItem("si-client-id"));
            return (await fetch(`/api/browsers/${browserId}/client`)).json();
        }"""
    )
    client_id = answer["client_id"]
    assert isinstance(client_id, str) and client_id
    return client_id


def _land(page: Page, server: E2EServer, query: str = "", desktop_id: str = _HOME_DESKTOP_ID) -> None:
    """Open the shell and wait for the desktop's backdrop (home's unless said otherwise) and the seeded shortcut,
    which every desktop seeded from home carries too."""
    page.goto(f"{server.base_url}/{query}")
    expect(page.locator(f'[data-desktop-id="{desktop_id}"]')).to_be_visible(timeout=15000)
    expect(page.locator(f'[data-desktop-id="{desktop_id}"] [data-shortcut="{_STUB_SHORTCUT_KEY}"]')).to_be_visible(
        timeout=15000
    )


def _window(page: Page, window_id: str) -> Locator:
    return page.locator(f'[data-window-id="{window_id}"]')


def _shown_windows(page: Page) -> Locator:
    return page.locator("[data-window-id]")


def _taskbar_entry(page: Page, window_id: str) -> Locator:
    return page.locator(f'[data-taskbar-entry="{window_id}"]')


def _open_via_shortcut(page: Page, server: E2EServer, key: str = _STUB_SHORTCUT_KEY) -> str:
    """Run a shortcut by double click and wait for the one new window it opens; answers the window id."""
    before = {window["id"] for window in _windows(server.base_url)}

    def _opened() -> set[str]:
        return {window["id"] for window in _windows(server.base_url)} - before

    page.locator(f'[data-shortcut="{key}"]').dblclick()
    assert poll_until(lambda: len(_opened()) == 1, timeout=15.0, poll_interval=0.1), (
        f"the shortcut opened {len(_opened())} windows, not one"
    )
    (window_id,) = _opened()
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    return window_id


def _page_frame(page: Page | Frame, window_id: str) -> Frame:
    """The Playwright frame of the window's live page, once it has been greeted by the shell."""
    handle = page.locator(f'iframe[data-live-page="{window_id}"]').element_handle(timeout=15000)
    frame = handle.content_frame()
    assert frame is not None
    frame.wait_for_function("() => window.__handshake !== undefined", timeout=15000)
    return frame


def _box(locator: Locator) -> FloatRect:
    box = locator.bounding_box()
    assert box is not None, "the element has no box"
    return box


def _travel_duration(window: Locator) -> str:
    """How long the window's chrome would take to travel to a new rectangle, as its computed style has it."""
    return window.evaluate("(element) => getComputedStyle(element).transitionDuration.split(',')[0].trim()")


def _center(box: FloatRect) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _drag(page: Page, start: tuple[float, float], end: tuple[float, float], is_released: bool = True) -> None:
    """A pointer drag from ``start`` to ``end`` in steps, so the threshold and every snap zone see the pointer."""
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(start[0] + 8, start[1] + 8, steps=2)
    page.mouse.move(*end, steps=12)
    if is_released:
        page.mouse.up()


def _drag_title_bar(page: Page, window_id: str, dx: float, dy: float) -> None:
    handle = _window(page, window_id).locator("[data-drag-handle]")
    start = _center(_box(handle))
    _drag(page, start, (start[0] + dx, start[1] + dy))


def _move_window_off_the_shortcuts(page: Page, window_id: str) -> None:
    """Drag the window toward the home backdrop's bottom-right corner, clear of the seeded shortcuts' cells and
    wholly inside the backdrop: a window stays where it is released, so one dragged further would hang off it."""
    window = _box(_window(page, window_id))
    backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
    room_right = backdrop["x"] + backdrop["width"] - (window["x"] + window["width"])
    room_below = backdrop["y"] + backdrop["height"] - (window["y"] + window["height"])
    _drag_title_bar(
        page, window_id, room_right - _BACKDROP_CORNER_CLEARANCE_PX, room_below - _BACKDROP_CORNER_CLEARANCE_PX
    )


def _open_a_second_window_over_the_first(page: Page, server: E2EServer) -> tuple[str, str]:
    """Open a window clear of the shortcuts, then a second from the shortcut's menu; answers (first, second) once
    the second is focused."""
    first = _open_via_shortcut(page, server)
    _move_window_off_the_shortcuts(page, first)
    page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]').click(button="right")
    page.locator('[data-menu-row="open-new"]').click()
    windows = _wait_for_window_count(server.base_url, 2)
    (second,) = [window["id"] for window in windows if window["id"] != first]
    expect(_window(page, second)).to_have_attribute("data-focused", "true", timeout=15000)
    return first, second


def _content_point(page: Page, window_id: str) -> tuple[float, float]:
    """A point over a lower window's page near its content's bottom-left corner, clear of the windows in front."""
    content_box = _box(_window(page, window_id).locator("[data-window-content]"))
    return content_box["x"] + 20, content_box["y"] + content_box["height"] - 20


def _pty_frame(page: Page, window_id: str) -> Frame:
    """The frame a terminal-like window's page nests now, past any frame its reload left detached."""
    frame = _page_frame(page, window_id)

    def _live_frames() -> list[Frame]:
        return [child for child in frame.child_frames if not child.is_detached()]

    wait_for(
        lambda: len(_live_frames()) == 1,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"window {window_id} never nested exactly one frame",
    )
    return _live_frames()[0]


def _wait_for_focused(page: Page, window_id: str) -> None:
    """Wait until the window is the focused one, polling every animation frame so the wait costs no more than a few."""
    page.wait_for_function(
        "(id) => document.querySelector(`[data-window-id=\"${id}\"]`)?.getAttribute('data-focused') === 'true'",
        arg=window_id,
        timeout=15000,
    )


def _now_ms(page: Page) -> float:
    """The page's clock, in epoch milliseconds."""
    return page.evaluate("() => performance.timeOrigin + performance.now()")


def _wait_until(page: Page, deadline: float) -> None:
    """Wait until the page's clock (``_now_ms``) is past ``deadline``."""
    page.wait_for_function(
        "(deadline) => performance.timeOrigin + performance.now() > deadline",
        arg=deadline,
        timeout=15000,
        polling=100,
    )


def _wait_out_the_focus_grants(page: Page, raised_at: float) -> None:
    """Wait until the grants the shell posts to a window it raised at ``raised_at`` (``_now_ms``) have all been posted."""
    _wait_until(page, raised_at + _FOCUS_GRANT_SCHEDULE_MS)


def _wait_out_the_prompt_settle(page: Page, prompted_by: float) -> None:
    """Wait until a press into a page the shell last posted a message by ``prompted_by`` (``_now_ms``) is a press to
    the shell, and no answer to that message."""
    _wait_until(page, prompted_by + _PROMPT_SETTLE_MS)


def _wait_for_focus_handed_back(page: Page) -> None:
    """Wait until the document's focus rests on the pages host, where the shell puts the focus it takes out of a page."""
    page.wait_for_function("() => document.activeElement?.classList.contains('live-pages') === true", timeout=15000)


def _is_focus_out_of_page(page: Page, window_id: str) -> bool:
    """Whether the document's focus is anywhere but in the window's page."""
    return page.evaluate("(id) => document.activeElement?.getAttribute('data-live-page') !== id", window_id)


def _wait_for_stored_top(server: E2EServer, client_id: str, window_id: str) -> None:
    """Wait until the client's placement file stacks ``window_id`` last, which is the top."""
    wait_for(
        lambda: list(_stored_placements(server.state_dir, client_id))[-1:] == [window_id],
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the placement file never stacked {window_id} on top",
    )


def _open_a_terminal_like_window_under_a_plain_one(page: Page, server: E2EServer) -> tuple[str, str]:
    """Open a terminal-like window clear of the shortcuts and wait out the focus grants its raise draws, then a plain
    window; answers (terminal, plain) once the plain one is focused and the terminal's window lies beneath it."""
    terminal = _open_via_shortcut(page, server, _SECOND_SHORTCUT_KEY)
    _move_window_off_the_shortcuts(page, terminal)
    _wait_out_the_focus_grants(page, _now_ms(page))
    plain = _open_via_shortcut(page, server)
    expect(_window(page, plain)).to_have_attribute("data-focused", "true", timeout=15000)
    return terminal, plain


def _assert_close(actual: float, expected: float, what: str) -> None:
    assert abs(actual - expected) <= _GEOMETRY_TOLERANCE_PX, f"{what}: {actual} is not within tolerance of {expected}"


def _fit_page_content(shell_page: Page, window_id: str, height: int) -> None:
    """Make the block the window's stub page reports ``height`` tall, and wait until the shell draws the page that
    tall."""
    _page_frame(shell_page, window_id).evaluate("(height) => window.__fitContentTo(height)", height)
    content = shell_page.locator(f'iframe[data-live-page="{window_id}"]')
    wait_for(
        lambda: abs(_box(content)["height"] - height) <= _GEOMETRY_TOLERANCE_PX,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the page of {window_id} was never drawn {height}px tall",
    )


def _assert_same_box(actual: FloatRect, expected: FloatRect, what: str) -> None:
    for key in ("x", "y", "width", "height"):
        _assert_close(actual[key], expected[key], f"{what} {key}")


def _cell_center(backdrop: FloatRect, column: int, row: int) -> tuple[float, float]:
    return (
        backdrop["x"] + _GRID_INSET + column * _CELL_WIDTH + _CELL_WIDTH / 2,
        backdrop["y"] + _GRID_INSET + row * _CELL_HEIGHT + _CELL_HEIGHT / 2,
    )


def _open_launcher(page: Page) -> Locator:
    """Focus the launcher's field, answering the menu it opens."""
    page.locator("[data-launcher-field] textarea").click()
    menu = page.locator("[data-launcher-overlay]")
    expect(menu).to_be_visible(timeout=10000)
    return menu


def _own_window_path(base_url: str, client_id: str, window_id: str) -> str | None:
    """The client's own stored path for an independent window, off the layout route; None while it has none."""
    layout = _get_json(f"{base_url}/api/placements/{_HOME_DESKTOP_ID}?client={client_id}")
    return layout["window_paths"].get(window_id, {}).get("path")


def _wait_for_own_window_path(base_url: str, client_id: str, window_id: str, path: str) -> None:
    wait_for(
        lambda: _own_window_path(base_url, client_id, window_id) == path,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the client's own path for {window_id} never became {path!r}",
    )


def _open_overview(page: Page) -> Locator:
    """Open the overview from the taskbar's button, answering it."""
    page.locator('[data-tray-widget="overview"]').click()
    overview = page.locator("[data-overview]")
    expect(overview).to_be_visible(timeout=5000)
    return overview


def _switch_to_desktop(page: Page, desktop_id: str) -> None:
    """Switch the page onto a desktop the way a person does: through the overview's thumbnail of it."""
    _open_overview(page).locator(f'[data-overview-desktop="{desktop_id}"]').click()


def _expect_on_desktop(page: Page, desktop_id: str) -> None:
    expect(page.locator(f'[data-desktop-id="{desktop_id}"]')).to_be_visible(timeout=15000)


def _open_entry_menu(page: Page, entry: Locator) -> Locator:
    """Right-click a taskbar or floating entry, answering its open menu."""
    entry.click(button="right")
    menu = page.locator(".entry-menu")
    expect(menu).to_be_visible(timeout=5000)
    return menu


def _second_context(page: Page, **context_args: Any) -> BrowserContext:
    """A second browser context: its own storage, so its own client id."""
    browser = page.context.browser
    assert browser is not None
    # Nothing of ``browser_context_args`` reaches here, so the suite's reduced motion is asked for again.
    context_args.setdefault("reduced_motion", "reduce")
    return browser.new_context(**context_args)


@contextlib.contextmanager
def _second_client(
    page: Page, e2e_server: E2EServer, desktop_id: str = _HOME_DESKTOP_ID, **context_args: Any
) -> Generator[Page, None, None]:
    """A page of a second browser context (its own client id), landed on the shell (on ``desktop_id``) and closed
    with the context."""
    context = _second_context(page, **context_args)
    try:
        other_page = context.new_page()
        _land(other_page, e2e_server, desktop_id=desktop_id)
        yield other_page
    finally:
        context.close()


@pytest.mark.timeout(60, func_only=False)
def test_fresh_browser_lands_on_home_with_the_seeded_shortcut_and_registers_as_a_client(
    e2e_server: E2EServer, page: Page
) -> None:
    """A fresh browser lands on the home desktop over the default wallpaper: the seeded shortcut sits in the first
    cell, nothing is open, the taskbar carries the launcher field and the overview button, and the shell soon
    knows the client with home as its active desktop."""
    _land(page, e2e_server)
    expect(page).to_have_title(_get_json(f"{e2e_server.base_url}/api/inventory")["workspace_name"])
    shortcut = page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]')
    expect(shortcut).to_have_attribute("data-cell", "0,0")
    expect(shortcut.locator(".shortcut-label")).to_have_text(_STUB_APP_DISPLAY_NAME)
    expect(_shown_windows(page)).to_have_count(0)
    expect(page.locator("[data-taskbar] [data-launcher-field]")).to_be_visible()
    expect(page.locator('[data-taskbar] [data-tray-widget="overview"]')).to_be_visible()
    expect(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible()
    # The wallpaper is the desktop's, above the taskbar, so the default's wordmark sits on its bottom edge.
    assert (
        page.locator(".backdrop-area")
        .evaluate("(el) => getComputedStyle(el).backgroundImage")
        .endswith('/_static/desktop_wallpaper.svg")')
    )
    client_id = _client_id(page)
    wait_for(
        lambda: any(
            client["id"] == client_id and client["active_desktop"] == _HOME_DESKTOP_ID
            for client in _get_json(f"{e2e_server.base_url}/api/clients")["clients"]
        ),
        timeout=15.0,
        poll_interval=0.2,
        error_message="the shell never registered the client on the home desktop",
    )


@pytest.mark.timeout(60, func_only=False)
def test_the_tray_stacks_four_people_and_opens_a_persons_card_on_hover(e2e_server: E2EServer, page: Page) -> None:
    """With three people granted the workspace, the tray's people are four (the three in grant order, then the
    viewer, the owner of an unshared workspace): stacked, with the viewer's own entry last; resting the pointer on
    one opens its card, named for the person; the agent's entry is drawn, and no share button is, since no Imbue
    Studio chrome frames the page (the multiplayer spec, section 6)."""
    # The grants are read while the workspace is shared, which the share materials beside them say.
    grants_path = e2e_server.repo_root / DEFAULT_SHARE_GRANTS_PATH
    grants_path.parent.mkdir(parents=True, exist_ok=True)
    (e2e_server.repo_root / DEFAULT_SHARE_ENV_PATH).write_text("SHARE_BROKER_URL=https://broker.example\n")
    grants_path.write_text('[workspace]\nusers = ["user-ann-0001", "user-bob-0002", "user-cal-0003"]\n')
    _land(page, e2e_server)

    people = page.locator('[data-tray-widget="people"]')
    expect(people).to_have_attribute("data-stacked", "true")
    entries = people.locator("[data-tray-person]")
    expect(entries).to_have_count(4)
    assert [entry.get_attribute("data-tray-person") for entry in entries.all()] == [
        "user:user-ann-0001",
        "user:user-bob-0002",
        "user:user-cal-0003",
        "owner",
    ]
    expect(entries.last).to_have_attribute("data-tray-self", "true")
    expect(page.locator("[data-tray-agent]")).to_be_visible()
    expect(page.locator("[data-tray-share]")).to_have_count(0)
    expect(page.locator(".tray-card-menu")).to_have_count(0)

    # The row spreads under the pointer, which slides the first entry out from under it (the row's right end stays
    # put); the second hover lands on the spread row.
    entries.first.hover()
    entries.first.hover()
    card = page.locator(".tray-card-menu")
    expect(card).to_be_visible(timeout=5000)
    expect(card.locator("[data-tray-card-name]")).to_have_text(entries.first.get_attribute("aria-label") or "")
    page.mouse.move(0, 0)
    expect(card).to_have_count(0, timeout=5000)


@pytest.mark.timeout(90, func_only=False)
def test_the_trays_agent_shows_the_pinned_window_on_the_page_it_holds(tmp_path: Path, page: Page) -> None:
    """A click on the agent's tray entry puts the avatar's pinned window on screen, minimized or closed for this
    client, on the page it was showing and launching nothing into it; already on top, the window stays (the
    multiplayer spec, section 6.2)."""
    with _running_e2e_server(tmp_path, pin=("avatar", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        agent = page.locator("[data-tray-agent]")

        agent.click()
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        _wait_for_stored_placement(
            server, client_id, pinned["id"], lambda placement: not placement["is_minimized"], "the click's restore"
        )
        frame = _page_frame(page, pinned["id"])
        expect(frame.locator("#where")).to_have_text(_PINNED_HOME_PATH)
        frame.evaluate("() => window.__navigateTo('/?doc=1')")
        wait_for(
            lambda: _own_window_path(server.base_url, client_id, pinned["id"]) == "/?doc=1",
            timeout=15.0,
            poll_interval=0.1,
            error_message="the page's own path never reached the window path file",
        )

        _window(page, pinned["id"]).locator('[data-window-control="close"]').click()
        _wait_for_stored_placement(
            server, client_id, pinned["id"], lambda placement: placement["is_minimized"], "the close"
        )
        agent.click()
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        _wait_for_stored_placement(
            server, client_id, pinned["id"], lambda placement: not placement["is_minimized"], "the second restore"
        )

        agent.click()
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        expect(_window(page, pinned["id"])).to_be_visible()
        assert _placements(server.base_url, client_id)[pinned["id"]]["is_minimized"] is False
        expect(_page_frame(page, pinned["id"]).locator("#where")).to_have_text("/?doc=1")
        assert _own_window_path(server.base_url, client_id, pinned["id"]) == "/?doc=1"


@pytest.mark.timeout(60, func_only=False)
def test_shortcut_opens_a_window_whose_page_speaks_the_contract(e2e_server: E2EServer, page: Page) -> None:
    """A double click on the shortcut opens a window at the launch path: the shell records the window and this
    client's shown placement, frames the page at the app's origin plus the path, greets it with the window, the
    desktop, and the path, and takes the title the page reports into the title bar and the taskbar."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)

    (window,) = _windows(e2e_server.base_url)
    assert window["app"] == _STUB_APP_NAME and window["path"] == _STUB_LAUNCH_PATH
    client_id = _client_id(page)
    placement = _placements(e2e_server.base_url, client_id)[window_id]
    assert placement["is_minimized"] is False and placement["state"] == "NORMAL"

    frame = _page_frame(page, window_id)
    assert frame.url == f"{e2e_server.stub_url}{_STUB_LAUNCH_PATH}"
    handshake = frame.evaluate("() => window.__handshake")
    assert handshake["clientId"] == client_id
    assert handshake["windowId"] == window_id
    assert handshake["desktopId"] == _HOME_DESKTOP_ID
    assert handshake["path"] == _STUB_LAUNCH_PATH
    expect(_window(page, window_id).locator(".window-title")).to_have_text(f"Stub {_STUB_LAUNCH_PATH}", timeout=10000)
    expect(_taskbar_entry(page, window_id)).to_contain_text(f"Stub {_STUB_LAUNCH_PATH}")
    expect(_taskbar_entry(page, window_id)).to_have_attribute("data-focused", "true")
    wait_for(
        lambda: _windows(e2e_server.base_url)[0]["title"] == f"Stub {_STUB_LAUNCH_PATH}",
        timeout=10.0,
        poll_interval=0.1,
        error_message="the reported title never reached the window record",
    )


@pytest.mark.timeout(60, func_only=False)
def test_focus_shortcut_raises_the_existing_window_and_its_menu_opens_another(
    e2e_server: E2EServer, page: Page
) -> None:
    """The seeded shortcut is in focus mode: run again it raises the app's window rather than opening a second;
    the launch path from its context menu always opens another."""
    _land(page, e2e_server)
    first = _open_via_shortcut(page, e2e_server)
    _move_window_off_the_shortcuts(page, first)
    _window(page, first).locator('[data-window-control="minimize"]').click()
    expect(_taskbar_entry(page, first)).to_have_attribute("data-minimized", "true")
    page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]').dblclick()
    expect(_window(page, first)).to_be_visible(timeout=10000)
    _assert_no_further_window(page, e2e_server, [first])

    page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]').click(button="right")
    expect(page.locator(".shortcut-menu")).to_be_visible(timeout=5000)
    page.locator('[data-menu-row="open-new"]').click()
    windows = _wait_for_window_count(e2e_server.base_url, 2)
    assert {window["path"] for window in windows} == {_STUB_LAUNCH_PATH}
    expect(_shown_windows(page)).to_have_count(2, timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_launcher_menu_lists_launch_paths_and_windows_and_runs_the_highlight(tmp_path: Path, page: Page) -> None:
    """The launcher opens from its field as a menu: one row per launch path with the first highlighted; the arrows
    move the highlight and Enter runs it; typing narrows the rows to matches and adds the windows across desktops,
    a window row brings its window forward, and with no match the menu says so; Escape clears, then closes."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True) as server:
        _land(page, server)
        menu = _open_launcher(page)
        docs_row = menu.locator(f'[data-launch="{_STUB_SHORTCUT_KEY}"]')
        notes_row = menu.locator(f'[data-launch="{_SECOND_SHORTCUT_KEY}"]')
        expect(docs_row).to_have_attribute("data-highlighted", "true")
        expect(notes_row).to_have_attribute("data-highlighted", "false")
        expect(menu.locator("[data-launcher-window]")).to_have_count(0)
        # No app takes typed text, so there is no free-text row and no key binding for one.
        expect(menu.locator("[data-text-action]")).to_have_count(0)

        page.keyboard.press("ArrowDown")
        expect(notes_row).to_have_attribute("data-highlighted", "true")
        page.keyboard.press("Enter")
        (window,) = _wait_for_window_count(server.base_url, 1)
        assert window["app"] == _SECOND_APP_NAME and window["path"] == _STUB_LAUNCH_PATH
        expect(_window(page, window["id"])).to_be_visible(timeout=15000)
        expect(menu).to_be_hidden()
        expect(page.locator("[data-launcher-field] textarea")).to_have_value("")

        _window(page, window["id"]).locator('[data-window-control="minimize"]').click()
        expect(_taskbar_entry(page, window["id"])).to_have_attribute("data-minimized", "true")
        menu = _open_launcher(page)
        expect(menu.locator("[data-launcher-window]")).to_have_count(0)
        page.locator("[data-launcher-field] textarea").fill("notes")
        expect(menu.locator("[data-launch]")).to_have_count(1)
        expect(menu.locator(f'[data-launcher-window="{window["id"]}"]')).to_have_attribute("data-minimized", "true")
        menu.locator(f'[data-launcher-window="{window["id"]}"]').click()
        expect(menu).to_be_hidden()
        expect(_window(page, window["id"])).to_be_visible(timeout=10000)
        expect(_window(page, window["id"])).to_have_attribute("data-focused", "true")

        menu = _open_launcher(page)
        page.locator("[data-launcher-field] textarea").fill("zzzz")
        expect(menu.locator(".launcher-no-matches")).to_be_visible()
        expect(menu.locator("[data-launch]")).to_have_count(0)
        # One Escape clears the text; the next, on an empty field, closes the menu.
        page.keyboard.press("Escape")
        expect(page.locator("[data-launcher-field] textarea")).to_have_value("")
        expect(menu.locator(".launcher-no-matches")).to_have_count(0)
        expect(menu.locator(f'[data-launch="{_STUB_SHORTCUT_KEY}"]')).to_have_attribute("data-highlighted", "true")
        page.keyboard.press("Escape")
        expect(menu).to_be_hidden()


@pytest.mark.timeout(90, func_only=False)
def test_launcher_free_text_rows_point_the_pinned_window_at_the_text(tmp_path: Path, page: Page) -> None:
    """The launch paths that take typed text are the menu's free-text rows: Enter with no match runs the primary
    one, Ctrl+Enter the secondary, each posting the launch path with the text (and this client's id and the
    window's path, the shell's envelope) and pointing this client's view of the app's independent pinned window at
    the page the app answers (no second window opens) and showing it; the row at the pin's home path is a focus row
    that raises the pinned window; an empty field offers no secondary row; and Shift+Enter breaks the line, after
    which the menu offers the free-text rows alone and the text goes with its line break."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        menu = _open_launcher(page)
        primary = menu.locator('[data-text-action="primary"]')
        secondary = menu.locator('[data-text-action="secondary"]')
        expect(primary).to_have_attribute("data-launch", f"{_PINNED_APP_NAME}:{_PINNED_NEW_LAUNCH_ID}")
        expect(secondary).to_have_count(0)
        # The first launch-path row is highlighted (the stub app's, in registry order) and wears the Enter caption;
        # the pinned app's home-path row is a launch-path row too, and its free-text rows are never launch-path rows.
        stub_row = menu.locator(f'[data-launch="{_STUB_SHORTCUT_KEY}"]')
        expect(stub_row).to_have_attribute("data-highlighted", "true")
        expect(stub_row.locator('[data-key="enter"]')).to_have_text("Enter")
        expect(menu.locator(f'[data-launch="{_PINNED_APP_NAME}:root"]')).to_have_attribute("data-highlighted", "false")
        expect(menu.locator("[data-launch]")).to_have_count(3)

        page.locator("[data-launcher-field] textarea").fill("hello there")
        expect(menu.locator(".launcher-no-matches")).to_be_visible()
        expect(primary).to_have_attribute("data-highlighted", "true")
        expect(primary.locator('[data-key="enter"]')).to_have_text("Enter")
        expect(stub_row).to_have_count(0)
        expect(secondary).to_have_attribute("data-launch", f"{_PINNED_APP_NAME}:{_PINNED_SEND_LAUNCH_ID}")
        expect(secondary).not_to_have_attribute("data-disabled", "true")
        page.keyboard.press("Enter")
        expect(menu).to_be_hidden()
        new_page_path = _launched_page_path(_PINNED_NEW_LAUNCH_ID, {_PINNED_TEXT_PARAM: "hello there"})
        _wait_for_own_window_path(server.base_url, client_id, pinned["id"], new_page_path)
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        frame = _page_frame(page, pinned["id"])
        expect(frame.locator("#where")).to_have_text(new_page_path, timeout=15000)
        # The text went in the post's body with the shell's envelope.
        (posted,) = _posted_launches(server.pinned_url)
        assert posted["path"] == f"/{_PINNED_NEW_LAUNCH_ID}"
        assert posted["body"] == {
            _PINNED_TEXT_PARAM: "hello there",
            "client_id": client_id,
            "desktop_id": _HOME_DESKTOP_ID,
            "window_path": _PINNED_HOME_PATH,
        }
        # The shared record keeps the home path, and nothing else opened.
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        assert _pinned_window(server.base_url)["path"] == _PINNED_HOME_PATH
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]

        menu = _open_launcher(page)
        field = page.locator("[data-launcher-field] textarea")
        field.fill("again")
        page.keyboard.press("Shift+Enter")
        page.keyboard.type("and more")
        expect(field).to_have_value("again\nand more")
        # A text with a line break is a message: the free-text rows (the draft row among them) stand alone,
        # without the no-match note.
        expect(menu.locator("[data-launch]")).to_have_count(3)
        expect(menu.locator(".launcher-no-matches")).to_have_count(0)
        page.keyboard.press("Control+Enter")
        send_page_path = _launched_page_path(_PINNED_SEND_LAUNCH_ID, {_PINNED_TEXT_PARAM: "again\nand more"})
        _wait_for_own_window_path(server.base_url, client_id, pinned["id"], send_page_path)
        expect(frame.locator("#where")).to_have_text(send_page_path, timeout=15000)
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]
        # The window's path in the envelope is where this client's view stood when the text was sent.
        assert [(launch["path"], launch["body"]["window_path"]) for launch in _posted_launches(server.pinned_url)] == [
            (f"/{_PINNED_NEW_LAUNCH_ID}", _PINNED_HOME_PATH),
            (f"/{_PINNED_SEND_LAUNCH_ID}", new_page_path),
        ]

        # The focus row raises the pinned window rather than opening a second root.
        _window(page, pinned["id"]).locator('[data-window-control="minimize"]').click()
        expect(_taskbar_entry(page, pinned["id"])).to_have_attribute("data-minimized", "true")
        menu = _open_launcher(page)
        menu.locator(f'[data-launch="{_PINNED_APP_NAME}:root"]').click()
        expect(_window(page, pinned["id"])).to_be_visible(timeout=10000)
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]


@pytest.mark.timeout(90, func_only=False)
def test_a_send_the_app_took_shows_its_page_once_though_the_window_s_place_could_not_be_saved(
    tmp_path: Path, page: Page
) -> None:
    """With this client's window paths unwritable (a file where their directory should be, which stops root too),
    text sent into the pinned window still goes to the app once, the window shows the page the app answered, the
    launcher lets go of the text, and a note says the place wasn't saved (the send is not offered again, which
    would ask the app a second time)."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        window_paths = server.state_dir / WINDOW_PATHS_DIRNAME
        shutil.rmtree(window_paths, ignore_errors=True)
        window_paths.write_text("a file where the window paths directory should be")

        _open_launcher(page)
        field = page.locator("[data-launcher-field] textarea")
        field.fill("free up some space")
        page.keyboard.press("Enter")

        new_page_path = _launched_page_path(_PINNED_NEW_LAUNCH_ID, {_PINNED_TEXT_PARAM: "free up some space"})
        frame = _page_frame(page, pinned["id"])
        expect(frame.locator("#where")).to_have_text(new_page_path, timeout=15000)
        expect(page.locator("[data-toast]")).to_contain_text(
            "Your message was sent to Buddy, but its window's position couldn't be saved, so it may move back after a "
            "reload.",
            timeout=10000,
        )
        expect(field).to_have_value("")
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        assert len(_posted_launches(server.pinned_url)) == 1
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]


@pytest.mark.timeout(60, func_only=False)
def test_a_pages_element_menu_drafts_the_reference_into_the_pinned_window(tmp_path: Path, page: Page) -> None:
    """A right-click in a framed page opens the page's own element menu (the served module, as a scaffolded app's
    page installs it); "Explain..." hands the shell a prompt over the element's reference through
    ``shell:draft-text``, and the shell posts the pinned app's draft launch path with it (the element-reference-menu
    plan sections 4.1 and 6), pointing this client's view of the pinned window at the page it answers. The reference
    carries the page's scope from the handshake and the element as the page has it. A right-click on the desktop's
    own backdrop opens the shell's element menu, whose rows are the reference rows."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        window_id = _open_via_shortcut(page, server)
        frame = _page_frame(page, window_id)

        # Beside its text: on macOS a right-click on the text itself is the browser's (section 11).
        where = frame.locator("#where")
        where.click(button="right", position={"x": _box(where)["width"] - 4, "y": 4})
        card = frame.locator("[data-context-menu]")
        expect(card).to_be_visible()
        expect(card.locator("[data-context-menu-row]")).to_have_count(3)
        card.locator('[data-context-menu-row="explain-element"]').click()
        expect(card).to_be_hidden()

        assert poll_until(lambda: len(_posted_launches(server.pinned_url)) == 1, timeout=15.0, poll_interval=0.1)
        (posted,) = _posted_launches(server.pinned_url)
        assert posted["path"] == f"/{_PINNED_DRAFT_LAUNCH_ID}"
        assert posted["body"]["client_id"] == client_id
        assert posted["body"]["desktop_id"] == _HOME_DESKTOP_ID
        assert posted["body"]["window_path"] == _PINNED_HOME_PATH
        text = posted["body"][_PINNED_TEXT_PARAM]
        prompt, blank, block_open, block_json, block_close = text.split("\n")
        reference = json.loads(block_json)["element_reference"]
        assert re.fullmatch(r"REF-[0-9a-z]{11}", reference["reference_id"])
        assert (prompt, blank) == (f"Explain what I attached in {reference['reference_id']}", "")
        assert (block_open, block_close) == ("```json", "```")
        assert reference["app"] == _STUB_APP_NAME
        assert reference["window_id"] == window_id
        assert reference["client_id"] == client_id
        assert reference["desktop_id"] == _HOME_DESKTOP_ID
        assert reference["tag"] == "div"
        assert reference["id"] == "where"
        assert reference["selector"] == "#where"
        assert reference["page_path"] == _STUB_LAUNCH_PATH
        assert "text" not in reference
        assert "ancestors" not in reference
        assert "outer_html" not in reference
        assert reference["viewport"]["width"] > 0

        draft_page_path = _launched_page_path(_PINNED_DRAFT_LAUNCH_ID, {_PINNED_TEXT_PARAM: text})
        _wait_for_own_window_path(server.base_url, client_id, pinned["id"], draft_page_path)
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)

        # The desktop's own chrome: a right-click on the empty backdrop opens the shell's backdrop menu, whose
        # desktop rows are followed by the reference rows.
        page.locator("[data-backdrop-area]").click(button="right", position={"x": 700, "y": 20})
        shell_menu = page.locator(".backdrop-menu")
        expect(shell_menu).to_be_visible()
        expect(shell_menu.locator('[data-menu-row="new-desktop"]')).to_be_visible()
        expect(shell_menu.locator('[data-menu-row="explain-element"]')).to_be_visible()
        page.keyboard.press("Escape")
        expect(shell_menu).to_be_hidden()


@pytest.mark.timeout(60, func_only=False)
def test_a_pages_element_menu_copies_an_image_to_the_clipboard(tmp_path: Path, page: Page) -> None:
    """A right-click on an image in a framed page offers "Copy image", which puts the image itself on the clipboard
    as a PNG of the image's own size, not the size it is drawn at (the element-reference-menu plan section 3.3). The
    page reads the pixels through a canvas and writes them under the clipboard grant the shell gives its frames."""
    with _running_e2e_server(tmp_path) as server:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        _land(page, server)
        frame = _page_frame(page, _open_via_shortcut(page, server))

        frame.locator("#pic").click(button="right")
        card = frame.locator("[data-context-menu]")
        expect(card).to_be_visible()
        card.locator('[data-context-menu-row="copy-image"]').click()
        expect(card).to_be_hidden()

        def _copied_image_size() -> list[int] | None:
            return frame.evaluate(
                """async () => {
                    const items = await navigator.clipboard.read();
                    const item = items.find((each) => each.types.includes("image/png"));
                    if (item === undefined) return null;
                    const bitmap = await createImageBitmap(await item.getType("image/png"));
                    return [bitmap.width, bitmap.height];
                }"""
            )

        assert poll_until(lambda: _copied_image_size() == [3, 2], timeout=10.0, poll_interval=0.1), (
            f"the clipboard holds {_copied_image_size()}, not the 3 by 2 image"
        )


_MAC_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 "
    "Safari/537.36"
)


def _character_offset(frame: Frame, element_id: str) -> Position:
    """The middle of the second character of the element's first text, from the element's top-left corner."""
    return frame.evaluate(
        """(id) => {
            const element = document.getElementById(id);
            const text = document.createTreeWalker(element, NodeFilter.SHOW_TEXT).nextNode();
            const range = document.createRange();
            range.setStart(text, 1);
            range.setEnd(text, 2);
            const character = range.getBoundingClientRect();
            const box = element.getBoundingClientRect();
            return {
                x: character.left + character.width / 2 - box.left,
                y: character.top + character.height / 2 - box.top,
            };
        }""",
        element_id,
    )


@pytest.mark.timeout(60, func_only=False)
def test_in_a_tab_of_its_own_a_page_leaves_fields_links_and_text_to_the_browsers_menu(
    e2e_server: E2EServer, page: Page
) -> None:
    """Opened at its sharing URL, the shell is the top of its tab, so the browser's own menu shows for any right-click
    a page leaves alone, and the shell's handshake says so (the element-reference-menu plan section 11). On macOS,
    where a right-click selects the word under it, a framed page leaves the browser a right-click on a field, on a
    plain link and on a character of text. It keeps its own menu for text it made unselectable, for the space beside
    a line of text, for an image, and for an element it has rows of its own for."""
    with _second_client(page, e2e_server, user_agent=_MAC_USER_AGENT) as mac_page:
        frame = _page_frame(mac_page, _open_via_shortcut(mac_page, e2e_server))
        wait_for(
            lambda: frame.evaluate("() => window.__handshake?.drawsContextMenus === true"),
            timeout=15.0,
            poll_interval=0.1,
            error_message="the shell never told its page that the browser draws a native menu",
        )
        frame.evaluate(
            """() => {
                document.body.insertAdjacentHTML(
                    "afterbegin",
                    '<p id="words" style="width: 400px">Some words</p>' +
                        '<a id="docs" href="https://example.com/docs">docs</a>' +
                        '<div style="user-select: none"><span id="label">Label</span></div>',
                );
                window.__rightClicks = [];
                window.addEventListener("contextmenu", (event) => {
                    window.__rightClicks.push([event.target.id, event.defaultPrevented]);
                });
            }"""
        )
        card = frame.locator("[data-context-menu]")

        def _right_click(element_id: str, position: Position | None = None) -> None:
            frame.locator(f"#{element_id}").click(button="right", position=position)
            if card.count() > 0:
                mac_page.keyboard.press("Escape")
                expect(card).to_have_count(0)

        _right_click("held")
        _right_click("docs")
        _right_click("words", _character_offset(frame, "words"))
        _right_click("label", _character_offset(frame, "label"))
        _right_click("words", {"x": 390, "y": _character_offset(frame, "words")["y"]})
        _right_click("pic")
        _right_click("task")

        assert frame.evaluate("() => window.__rightClicks") == [
            ["held", False],
            ["docs", False],
            ["words", False],
            ["label", True],
            ["words", True],
            ["pic", True],
            ["task", True],
        ]


@pytest.mark.timeout(60, func_only=False)
def test_a_page_without_a_framework_draws_its_own_rows_in_the_workspaces_colours(tmp_path: Path, page: Page) -> None:
    """A page built as plain HTML hands the element menu rows of every kind (a check row, a submenu, a danger row
    with one of the shared icons), and the served menu draws them all: in the theme's colours, the check mark and
    the icon in their columns, the submenu beside its row once the pointer rests there, and a pick inside it run
    (.agents/shared/references/right-click-menus.md)."""
    with _running_e2e_server(tmp_path) as server:
        _land(page, server)
        frame = _page_frame(page, _open_via_shortcut(page, server))
        frame.evaluate(
            """() => {
                document.documentElement.style.setProperty("--color-surface-overlay", "rgb(10, 20, 30)");
                document.documentElement.style.setProperty("--color-content-danger", "rgb(200, 0, 100)");
            }"""
        )

        frame.locator("#task").click(button="right")
        card = frame.locator("[data-context-menu]")
        expect(card).to_be_visible()
        expect(card).to_have_css("background-color", "rgb(10, 20, 30)")
        delete = card.locator('[data-context-menu-row="delete"]')
        expect(delete).to_have_css("color", "rgb(200, 0, 100)")
        expect(delete.locator("svg")).to_be_visible()
        expect(card.locator('[data-context-menu-row="pinned"]')).to_have_attribute("aria-checked", "true")
        expect(card.locator('[data-context-menu-row="pinned"]')).to_contain_text("✓")
        # The page's rows lead, and the rows every page gets follow them.
        expect(card.locator("[data-context-menu-row]").last).to_have_attribute(
            "data-context-menu-row", "modify-element"
        )

        submenu = frame.locator("[data-context-menu-submenu]")
        expect(submenu).to_have_count(0)
        card.locator('[data-context-menu-row="move"]').hover()
        expect(submenu).to_be_visible()
        submenu.locator('[data-context-menu-row="move-inbox"]').click()
        expect(card).to_be_hidden()
        expect(submenu).to_have_count(0)
        assert frame.evaluate("() => window.__picked") == ["move-inbox"]


@pytest.mark.timeout(60, func_only=False)
def test_the_launcher_field_grows_upward_out_of_its_row_and_lifts_the_menu(e2e_server: E2EServer, page: Page) -> None:
    """The field is one row in the taskbar until its text has lines (plan section 4.1): then it grows upward out of
    its one-row footprint over the backdrop, the taskbar and its entries hold their places, and the menu's foot
    rises with the field (section 4.2); a cleared field is one row again and the menu comes back down."""
    _land(page, e2e_server)
    menu = _open_launcher(page)
    taskbar_box = _box(page.locator("[data-taskbar]"))
    entries_box = _box(page.locator("[data-taskbar-entries]"))
    field = page.locator("[data-launcher-field]")
    one_row_box = _box(field)
    _assert_same_box(one_row_box, _box(page.locator(".launcher-field-slot")), "the one-row field in its slot")
    menu_box = _box(menu)
    _assert_close(menu_box["y"] + menu_box["height"], taskbar_box["y"], "the menu's foot over a one-row field")

    page.locator("[data-launcher-field] textarea").fill("one\ntwo\nthree\nfour")
    wait_for(
        lambda: _box(field)["y"] < taskbar_box["y"],
        timeout=10.0,
        poll_interval=0.1,
        error_message="the field never grew above the taskbar",
    )
    grown_box = _box(field)
    rise = grown_box["height"] - one_row_box["height"]
    assert rise > 0, (grown_box, one_row_box)
    # Grown upward out of its footprint: the foot holds, the top rises over the backdrop, and the taskbar and its
    # entries stay where they were.
    _assert_close(
        grown_box["y"] + grown_box["height"], one_row_box["y"] + one_row_box["height"], "the grown field's foot"
    )
    _assert_same_box(_box(page.locator("[data-taskbar]")), taskbar_box, "the taskbar under a grown field")
    _assert_same_box(_box(page.locator("[data-taskbar-entries]")), entries_box, "the entries beside a grown field")
    menu_box = _box(menu)
    _assert_close(menu_box["y"] + menu_box["height"], taskbar_box["y"] - rise, "the menu's foot over a grown field")

    # Escape clears the text: one row again, and the menu comes back down.
    page.keyboard.press("Escape")
    expect(page.locator("[data-launcher-field] textarea")).to_have_value("")
    wait_for(
        lambda: abs(_box(field)["height"] - one_row_box["height"]) <= _GEOMETRY_TOLERANCE_PX,
        timeout=10.0,
        poll_interval=0.1,
        error_message="the field never shrank back to one row",
    )
    _assert_same_box(_box(field), one_row_box, "the field cleared")
    menu_box = _box(menu)
    _assert_close(menu_box["y"] + menu_box["height"], taskbar_box["y"], "the menu's foot over a cleared field")


@pytest.mark.timeout(60, func_only=False)
def test_page_shell_open_opens_a_sibling_window_of_its_app(e2e_server: E2EServer, page: Page) -> None:
    """A page's ``shell:open`` opens another window of its own app at the path it names; with ``focus`` a window
    already at that path is raised instead."""
    _land(page, e2e_server)
    first = _open_via_shortcut(page, e2e_server)
    frame = _page_frame(page, first)
    frame.evaluate("() => window.__openPath('/?doc=2', 'focus')")
    windows = _wait_for_window_count(e2e_server.base_url, 2)
    (second,) = [window for window in windows if window["id"] != first]
    assert second["app"] == _STUB_APP_NAME and second["path"] == "/?doc=2"
    expect(_window(page, second["id"])).to_have_attribute("data-focused", "true", timeout=15000)
    second_frame = _page_frame(page, second["id"])
    assert second_frame.url == f"{e2e_server.stub_url}/?doc=2"

    frame.evaluate("() => window.__openPath('/?doc=2', 'focus')")
    _assert_no_further_window(page, e2e_server, [first, second["id"]])
    frame.evaluate("() => window.__openPath('/?doc=2', 'new')")
    (third,) = [
        window
        for window in _wait_for_window_count(e2e_server.base_url, 3)
        if window["id"] not in (first, second["id"])
    ]
    assert third["app"] == _STUB_APP_NAME and third["path"] == "/?doc=2"


@pytest.mark.timeout(60, func_only=False)
def test_agent_open_op_opens_a_window_for_the_named_client(e2e_server: E2EServer, page: Page) -> None:
    """An agent's ``open`` op naming an app, a path, and the client opens the window on that client's active
    desktop, shown and focused there, without a reload."""
    _land(page, e2e_server)
    client_id = _client_id(page)
    # A reload would drop this; the window has to arrive in the page as it stands.
    page.evaluate("() => { window.__e2eSamePage = true; }")
    answer = _broadcast_op(
        e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/?doc=7", "client": client_id}
    )
    window_id = answer["window_id"]
    assert answer["desktop_id"] == _HOME_DESKTOP_ID
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    expect(_window(page, window_id)).to_have_attribute("data-focused", "true")
    assert page.evaluate("() => window.__e2eSamePage === true"), "the shell reloaded to show the window"
    frame = _page_frame(page, window_id)
    assert frame.url == f"{e2e_server.stub_url}/?doc=7"
    assert _placements(e2e_server.base_url, client_id)[window_id]["is_minimized"] is False


@pytest.mark.timeout(60, func_only=False)
def test_deep_links_open_a_path_and_run_a_launch_path(e2e_server: E2EServer, page: Page) -> None:
    """``?open=<app>:<path>`` opens that page and ``?launch=<app>:<launch>`` runs the launch path, each once, and
    the shell strips the parameters from its URL so a reload opens nothing more."""
    _land(page, e2e_server, "?" + urllib.parse.urlencode({"open": f"{_STUB_APP_NAME}:/?doc=5"}))
    (window,) = _wait_for_window_count(e2e_server.base_url, 1)
    assert window["path"] == "/?doc=5"
    expect(_window(page, window["id"])).to_be_visible(timeout=15000)
    assert "open=" not in page.url

    _land(page, e2e_server, "?" + urllib.parse.urlencode({"launch": f"{_STUB_APP_NAME}:{_STUB_LAUNCH_ID}"}))
    windows = _wait_for_window_count(e2e_server.base_url, 2)
    assert {window["path"] for window in windows} == {"/?doc=5", _STUB_LAUNCH_PATH}
    assert "launch=" not in page.url
    page.reload()
    expect(_shown_windows(page)).to_have_count(2, timeout=15000)
    _assert_no_further_window(page, e2e_server, [window["id"] for window in windows])


@pytest.mark.timeout(90, func_only=False)
def test_move_and_resize_persist_across_reload(e2e_server: E2EServer, page: Page) -> None:
    """Dragging the title bar moves the window and dragging a corner resizes it; the placement file records both
    and a reload puts the window back where it was, at the size it was."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    client_id = _client_id(page)
    before = _box(_window(page, window_id))

    _drag_title_bar(page, window_id, 120, 60)
    moved = _box(_window(page, window_id))
    _assert_close(moved["x"], before["x"] + 120, "moved x")
    _assert_close(moved["y"], before["y"] + 60, "moved y")

    corner = _center(_box(_window(page, window_id).locator('[data-resize-edge="se"]')))
    _drag(page, corner, (corner[0] + 100, corner[1] + 80))
    resized = _box(_window(page, window_id))
    _assert_close(resized["width"], before["width"] + 100, "resized width")
    _assert_close(resized["height"], before["height"] + 80, "resized height")
    _assert_close(resized["x"], moved["x"], "resized x")

    backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
    stored = _wait_for_stored_placement(
        e2e_server,
        client_id,
        window_id,
        lambda placement: (
            abs(placement["frame"]["width"] * backdrop["width"] - resized["width"]) <= _GEOMETRY_TOLERANCE_PX
        ),
        "the resized frame",
    )
    assert stored["state"] == "NORMAL" and stored["is_minimized"] is False

    page.reload()
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    _assert_same_box(_box(_window(page, window_id)), resized, "after reload")
    # The page is back too, laid over the restored window, whatever order the loads landed in.
    expect(page.locator(f'iframe[data-live-page="{window_id}"]')).to_be_visible(timeout=15000)
    assert _page_frame(page, window_id).url == f"{e2e_server.stub_url}{_STUB_LAUNCH_PATH}"


@pytest.mark.timeout(90, func_only=False)
def test_a_window_released_hanging_off_the_backdrop_stays_where_it_was_released(
    e2e_server: E2EServer, page: Page
) -> None:
    """A window dragged partly off the backdrop's right edge, then resized past its bottom, is drawn after each
    release where the gesture drew it; the placement file records a frame that hangs off the backdrop, and a reload
    draws the window there again."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    client_id = _client_id(page)
    window = _window(page, window_id)
    backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
    backdrop_right = backdrop["x"] + backdrop["width"]
    backdrop_bottom = backdrop["y"] + backdrop["height"]

    # Held near the title bar's left end, so the pointer stays clear of the right edge's snap zone while most of
    # the window passes that edge.
    handle = _box(window.locator("[data-drag-handle]"))
    grab = (handle["x"] + handle["width"] / 4, handle["y"] + handle["height"] / 2)
    _drag(page, grab, (backdrop_right - 60, grab[1] + 40), is_released=False)
    dragged = _box(window)
    assert dragged["x"] + dragged["width"] > backdrop_right + 100
    page.mouse.up()
    _wait_for_stored_placement(
        e2e_server,
        client_id,
        window_id,
        lambda placement: placement["frame"]["x"] + placement["frame"]["width"] > 1.05,
        "the frame hanging off the right edge",
    )
    _assert_same_box(_box(window), dragged, "released off the right edge")

    # The bottom edge is held where the window is still on the backdrop, and taken into the taskbar's band below
    # it, which is as far past the backdrop's bottom as a pointer goes.
    edge = (dragged["x"] + 60, _center(_box(window.locator('[data-resize-edge="s"]')))[1])
    _drag(page, edge, (edge[0], backdrop_bottom + 30), is_released=False)
    resized = _box(window)
    assert resized["y"] + resized["height"] > backdrop_bottom + 20
    _assert_close(resized["y"], dragged["y"], "resized y")
    page.mouse.up()
    stored = _wait_for_stored_placement(
        e2e_server,
        client_id,
        window_id,
        lambda placement: placement["frame"]["y"] + placement["frame"]["height"] > 1.0,
        "the frame hanging off the bottom edge",
    )
    assert stored["state"] == "NORMAL"
    _assert_same_box(_box(window), resized, "released past the bottom edge")

    page.reload()
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    _assert_same_box(_box(_window(page, window_id)), resized, "after reload")


@pytest.mark.timeout(60, func_only=False)
def test_a_window_travels_only_where_the_platform_welcomes_motion(e2e_server: E2EServer, page: Page) -> None:
    """The travel is asked for, not taken away: a context saying motion is welcome transitions a window's
    rectangle, and one asking for less motion -- which every context of this suite does, so a box can be read
    the moment a state lands -- puts the window at its new rectangle outright."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    assert _travel_duration(_window(page, window_id)) == "0s"

    with _second_client(page, e2e_server, reduced_motion="no-preference") as other_page:
        # The window is shared but its placement is not, so it reaches a fresh client minimized.
        _taskbar_entry(other_page, window_id).click()
        expect(_window(other_page, window_id)).to_be_visible(timeout=15000)
        assert _travel_duration(_window(other_page, window_id)) != "0s"


@pytest.mark.timeout(90, func_only=False)
def test_snap_maximize_and_unsnap_by_dragging(e2e_server: E2EServer, page: Page) -> None:
    """Dragging a window's title to the left edge shows the snap preview and snaps it to the left half; to the top
    edge maximizes it; dragging a snapped window's title away un-snaps it back to a normal frame. Each state lands
    in the placement file and survives a reload."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    client_id = _client_id(page)
    backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
    window = _window(page, window_id)
    normal = _box(window)

    start = _center(_box(window.locator("[data-drag-handle]")))
    _drag(page, start, (backdrop["x"] + _SNAP_THRESHOLD / 2, start[1]), is_released=False)
    expect(page.locator("[data-snap-preview]")).to_be_visible()
    page.mouse.up()
    expect(window).to_have_attribute("data-window-state", "SNAPPED_LEFT")
    snapped = _box(window)
    _assert_close(snapped["x"], backdrop["x"], "snapped x")
    _assert_close(snapped["width"], backdrop["width"] / 2, "snapped width")
    _assert_close(snapped["height"], backdrop["height"], "snapped height")
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: placement["state"] == "SNAPPED_LEFT", "SNAPPED_LEFT"
    )
    page.reload()
    expect(window).to_have_attribute("data-window-state", "SNAPPED_LEFT", timeout=15000)

    start = _center(_box(window.locator("[data-drag-handle]")))
    _drag(page, start, (start[0] + 200, start[1] + 150))
    expect(window).to_have_attribute("data-window-state", "NORMAL")
    unsnapped = _box(window)
    _assert_close(unsnapped["width"], normal["width"], "unsnapped width")
    _assert_close(unsnapped["height"], normal["height"], "unsnapped height")
    assert unsnapped["x"] > snapped["x"] + _SNAP_THRESHOLD
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: placement["state"] == "NORMAL", "NORMAL"
    )

    start = _center(_box(window.locator("[data-drag-handle]")))
    _drag(page, start, (start[0], backdrop["y"] + _SNAP_THRESHOLD / 2))
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
    _assert_same_box(_box(window), backdrop, "maximized")
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: placement["state"] == "MAXIMIZED", "MAXIMIZED"
    )
    page.reload()
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED", timeout=15000)


@pytest.mark.timeout(90, func_only=False)
def test_title_bar_double_click_and_controls_toggle_maximize_and_minimize(e2e_server: E2EServer, page: Page) -> None:
    """A double click on the title bar maximizes and restores; the minimize control hides the window and its
    taskbar entry marks it, a click on the entry brings it back; the page's frame stays the same element across
    all of it (its typed state survives), and a second client sees the window minimized from the start."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    client_id = _client_id(page)
    window = _window(page, window_id)
    normal = _box(window)
    frame = _page_frame(page, window_id)
    frame.fill("#held", "typed before")

    window.locator("[data-drag-handle]").dblclick()
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
    expect(window.locator('[data-window-control="restore"]')).to_be_visible()
    window.locator("[data-drag-handle]").dblclick()
    expect(window).to_have_attribute("data-window-state", "NORMAL")
    _assert_same_box(_box(window), normal, "restored")

    window.locator('[data-window-control="minimize"]').click()
    expect(_shown_windows(page)).to_have_count(0)
    expect(_taskbar_entry(page, window_id)).to_have_attribute("data-minimized", "true")
    expect(page.locator(f'iframe[data-live-page="{window_id}"]')).to_be_hidden()
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: placement["is_minimized"] is True, "minimized"
    )

    with _second_client(page, e2e_server) as other_page:
        expect(_taskbar_entry(other_page, window_id)).to_have_attribute("data-minimized", "true", timeout=15000)
        expect(_shown_windows(other_page)).to_have_count(0)
        assert _client_id(other_page) != client_id

    _taskbar_entry(page, window_id).click()
    expect(window).to_be_visible()
    expect(_taskbar_entry(page, window_id)).to_have_attribute("data-minimized", "false")
    assert _page_frame(page, window_id).input_value("#held") == "typed before"
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: placement["is_minimized"] is False, "restored"
    )


@pytest.mark.timeout(90, func_only=False)
def test_a_compact_window_that_cannot_maximize_moves_and_shrinks_but_is_never_maximized_or_snapped(
    tmp_path: Path, page: Page
) -> None:
    """An app whose manifest asks for the compact title bar and says its windows cannot maximize (the onboarding
    checklist's settings) opens under a bar with its icon and title at the left, only minimize and close, and no
    rule under it. A double click on the bar does nothing, a drag to the top edge offers no snap and lands as a move,
    its entry's menu offers no Maximize, and a resize takes it below the standard minimum size, down to the compact
    bar's."""
    compact = WindowSettings(title_bar=TitleBarStyle.COMPACT, can_maximize=False)
    with _running_e2e_server(tmp_path, stub_window=compact) as server:
        _land(page, server)
        window_id = _open_via_shortcut(page, server)
        client_id = _client_id(page)
        window = _window(page, window_id)
        title_bar = window.locator("[data-drag-handle]")
        expect(window).to_have_attribute("data-title-bar", "compact")
        expect(window.locator("[data-window-control]")).to_have_count(2)
        assert window.locator("[data-window-control]").evaluate_all(
            "(controls) => controls.map((control) => control.dataset.windowControl)"
        ) == ["minimize", "close"]
        bar_box = _box(title_bar)
        icon_box = _box(title_bar.locator('[data-part="window-icon"]'))
        title_box = _box(title_bar.locator('[data-part="window-title"]'))
        assert icon_box["x"] - bar_box["x"] < _COMPACT_BAR_INSET_MAX_PX, "the icon is not at the bar's left edge"
        assert icon_box["x"] < title_box["x"] < bar_box["x"] + bar_box["width"] / 4, "the title is not at the left"
        assert title_bar.evaluate("(bar) => getComputedStyle(bar).borderBottomWidth") == "0px"

        normal = _box(window)
        title_bar.dblclick(position={"x": bar_box["width"] / 2, "y": bar_box["height"] / 2})
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        expect(window).to_have_attribute("data-window-state", "NORMAL")
        _assert_same_box(_box(window), normal, "after a double click")

        backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
        start = _center(_box(title_bar))
        _drag(page, start, (start[0] + 100, backdrop["y"] + _SNAP_THRESHOLD / 2), is_released=False)
        expect(page.locator("[data-snap-preview]")).to_be_hidden()
        page.mouse.up()
        expect(window).to_have_attribute("data-window-state", "NORMAL")
        moved = _box(window)
        _assert_close(moved["x"], normal["x"] + 100, "moved x")
        _assert_close(moved["width"], normal["width"], "moved width")

        menu = _open_entry_menu(page, _taskbar_entry(page, window_id))
        expect(menu.locator('[data-menu-row="minimize"]')).to_be_visible()
        expect(menu.locator('[data-menu-row="maximize"]')).to_have_count(0)
        page.keyboard.press("Escape")
        expect(menu).to_be_hidden()

        corner = _center(_box(window.locator('[data-resize-edge="se"]')))
        _drag(page, corner, (corner[0] - moved["width"], corner[1] - moved["height"]))
        shrunk = _box(window)
        _assert_close(shrunk["width"], 200, "the compact minimum width")
        _assert_close(shrunk["height"], 120, "the compact minimum height")
        _wait_for_stored_placement(
            server,
            client_id,
            window_id,
            lambda placement: (
                placement["state"] == "NORMAL"
                and abs(placement["frame"]["width"] * backdrop["width"] - 200) <= _GEOMETRY_TOLERANCE_PX
            ),
            "the shrunk frame",
        )


@pytest.mark.timeout(120, func_only=False)
def test_a_window_whose_app_fits_its_height_is_as_tall_as_its_page_says_in_every_window_of_the_client(
    tmp_path: Path, page: Page
) -> None:
    """An app whose manifest declares ``fits_content_height`` has its window drawn as tall as its page says its
    content is (``reportContentHeight``): the page gets exactly that height and the window's bottom edge stays where
    it was, in each of the client's shell windows whatever its height, and when the content grows the window follows
    it. The fit is drawn, never saved: the window's stored frame is the one it opened at."""
    with _running_e2e_server(tmp_path, stub_window=_FITTED_WINDOW) as server:
        _land(page, server)
        window_id = _open_via_shortcut(page, server)
        client_id = _client_id(page)
        opened_frame = _wait_for_stored_placement(server, client_id, window_id, lambda _: True, "the opened frame")[
            "frame"
        ]
        shorter = page.context.new_page()
        shorter.set_viewport_size({"width": 1280, "height": 600})
        _land(shorter, server)
        expect(_window(shorter, window_id)).to_be_visible(timeout=15000)
        bottoms: dict[Page, float] = {}
        for shell_page in (page, shorter):
            opened = _box(_window(shell_page, window_id))
            assert opened["height"] > _GROWN_CONTENT_HEIGHT * 1.2, "the window opened too short to show a fit"
            bottoms[shell_page] = opened["y"] + opened["height"]

        for height in (_FIRST_CONTENT_HEIGHT, _GROWN_CONTENT_HEIGHT):
            for shell_page in (page, shorter):
                _fit_page_content(shell_page, window_id, height)
                fitted_box = _box(_window(shell_page, window_id))
                _assert_close(
                    fitted_box["y"] + fitted_box["height"], bottoms[shell_page], f"the bottom edge fitted to {height}"
                )

        # A save of the fit would land within the autosave's debounce.
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        assert _stored_placements(server.state_dir, client_id)[window_id]["frame"] == opened_frame


@pytest.mark.timeout(90, func_only=False)
def test_a_fitted_window_keeps_the_height_a_person_drags_it_to_until_its_content_changes(
    tmp_path: Path, page: Page
) -> None:
    """A person may drag a fitted window taller than its page's content: the window keeps that height once the drag
    ends, and fits its page again when the page's content changes (a new height at the width it measured the last
    one at)."""
    with _running_e2e_server(tmp_path, stub_window=_FITTED_WINDOW) as server:
        _land(page, server)
        window_id = _open_via_shortcut(page, server)
        window = _window(page, window_id)
        _fit_page_content(page, window_id, _FIRST_CONTENT_HEIGHT)
        fitted_box = _box(window)

        top = _edge_rim(_box(window.locator('[data-resize-edge="n"]')), "n")
        _drag(page, top, (top[0], top[1] - _DRAGGED_EXTRA_HEIGHT))
        # A refit the drag's end set off would be drawn on the next redraw: the height is read once one had time to.
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)

        dragged = _box(window)
        _assert_close(dragged["height"], fitted_box["height"] + _DRAGGED_EXTRA_HEIGHT, "the dragged height")
        _fit_page_content(page, window_id, _GROWN_CONTENT_HEIGHT)
        refitted = _box(window)
        _assert_close(refitted["y"] + refitted["height"], dragged["y"] + dragged["height"], "the bottom edge")


def _is_corner_panel_frame(frame: dict[str, float], backdrop: FloatRect) -> bool:
    """Whether a stored frame is the corner panel's: ``_OPEN_WIDTH`` by ``_OPEN_HEIGHT`` pixels of ``backdrop``, in its
    bottom-left corner, ``OPEN_CORNER_INSET`` of its width in from its left edge and of its height in from its bottom."""
    pixels = (
        frame["x"] * backdrop["width"],
        (1 - frame["y"] - frame["height"]) * backdrop["height"],
        frame["width"] * backdrop["width"],
        frame["height"] * backdrop["height"],
    )
    expected = (
        OPEN_CORNER_INSET * backdrop["width"],
        OPEN_CORNER_INSET * backdrop["height"],
        _OPEN_WIDTH,
        _OPEN_HEIGHT,
    )
    return all(abs(actual - wanted) <= _GEOMETRY_TOLERANCE_PX for actual, wanted in zip(pixels, expected, strict=True))


def _assert_shows_as_the_corner_panel(page: Page, window_id: str, what: str) -> FloatRect:
    """The window is drawn as the corner panel on the page's backdrop; answers the backdrop's box."""
    backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
    shown = _box(_window(page, window_id))
    _assert_close(shown["x"] - backdrop["x"], OPEN_CORNER_INSET * backdrop["width"], f"{what}: left inset")
    _assert_close(
        backdrop["y"] + backdrop["height"] - (shown["y"] + shown["height"]),
        OPEN_CORNER_INSET * backdrop["height"],
        f"{what}: bottom inset",
    )
    _assert_close(shown["width"], _OPEN_WIDTH, f"{what}: width")
    _assert_close(shown["height"], _OPEN_HEIGHT, f"{what}: height")
    return backdrop


@pytest.mark.timeout(120, func_only=False)
def test_a_window_whose_app_declares_its_open_frame_opens_there_and_restores_there_for_another_client(
    tmp_path: Path, page: Page
) -> None:
    """An app whose manifest declares where and at what size its windows first open (``opens_at``, ``open_width``,
    ``open_height``: the onboarding checklist's corner panel) opens in the backdrop's bottom-left corner at that
    size, inset from its edges, and the shell stores it there. Another client, which never placed the window,
    restores it from its taskbar to the same corner of its own backdrop."""
    corner_panel = WindowSettings(
        title_bar=TitleBarStyle.COMPACT,
        can_maximize=False,
        opens_at=WindowOpensAt.BOTTOM_LEFT,
        open_width=_OPEN_WIDTH,
        open_height=_OPEN_HEIGHT,
    )
    with _running_e2e_server(tmp_path, stub_window=corner_panel) as server:
        _land(page, server)
        client_id = _client_id(page)
        _wait_for_reported_backdrop(server, client_id)
        window_id = _open_via_shortcut(page, server)
        backdrop = _assert_shows_as_the_corner_panel(page, window_id, "the opening client's window")
        # The frame the page drew at once is the one the shell stored, so reading the layout back moves nothing.
        _wait_for_stored_placement(
            server,
            client_id,
            window_id,
            lambda placement: not placement["is_minimized"] and _is_corner_panel_frame(placement["frame"], backdrop),
            "the corner panel's frame",
        )
        _assert_shows_as_the_corner_panel(page, window_id, "the opening client's window once stored")

        with _second_client(page, server) as other_page:
            other_client_id = _client_id(other_page)
            _wait_for_reported_backdrop(server, other_client_id)
            _taskbar_entry(other_page, window_id).click()
            expect(_window(other_page, window_id)).to_be_visible(timeout=15000)
            other_backdrop = _assert_shows_as_the_corner_panel(other_page, window_id, "the other client's window")
            _wait_for_stored_placement(
                server,
                other_client_id,
                window_id,
                lambda placement: (
                    not placement["is_minimized"] and _is_corner_panel_frame(placement["frame"], other_backdrop)
                ),
                "the other client's restored corner panel",
            )


# Each resize edge, and which sides of the window it moves: (left, top, right, bottom) as -1, 0, or +1 of the drag.
_EDGE_SIDES: dict[str, tuple[int, int, int, int]] = {
    "n": (0, 1, 0, 0),
    "s": (0, 0, 0, 1),
    "e": (0, 0, 1, 0),
    "w": (1, 0, 0, 0),
    "ne": (0, 1, 1, 0),
    "nw": (1, 1, 0, 0),
    "se": (0, 0, 1, 1),
    "sw": (1, 0, 0, 1),
}


def _hit_at(page: Page, point: tuple[float, float], selector: str) -> str | None:
    """What the pointer would land on at ``point``: the ``selector`` match it is in, by its outer HTML's opening tag,
    or None when something else takes the point."""
    return page.evaluate(
        """([x, y, selector]) => {
            const hit = document.elementFromPoint(x, y)?.closest(selector);
            return hit === null || hit === undefined ? null : hit.outerHTML.slice(0, hit.outerHTML.indexOf(">") + 1);
        }""",
        [point[0], point[1], selector],
    )


def _edge_rim(handle: FloatRect, edge: str) -> tuple[float, float]:
    """A point on a resize handle's outermost pixels: its outer side for an edge, its outer corner for a corner."""
    x, y = _center(handle)
    if "n" in edge:
        y = handle["y"] + 1
    if "s" in edge:
        y = handle["y"] + handle["height"] - 1
    if "w" in edge:
        x = handle["x"] + 1
    if "e" in edge:
        x = handle["x"] + handle["width"] - 1
    return x, y


def _bare_bar_point(page: Page, bar: Locator) -> tuple[float, float]:
    """A point on the title bar's own surface, clear of its title and its controls, scanned across its middle row."""
    point = bar.evaluate(
        """(bar) => {
            const box = bar.getBoundingClientRect();
            const y = box.top + box.height / 2;
            for (let x = box.left + box.width / 2; x < box.right - 4; x += 2) {
                const hit = document.elementFromPoint(x, y);
                if (hit !== null && bar.contains(hit) && hit.closest("[data-window-control], [data-part='window-title']") === null) {
                    return [x, y];
                }
            }
            return null;
        }"""
    )
    assert point is not None, "the title bar has no bare surface between its title and its controls"
    return point[0], point[1]


@pytest.mark.timeout(180, func_only=False)
def test_every_theme_keeps_a_window_movable_resizable_from_every_edge_and_its_controls_on_target(
    themed_e2e_server: E2EServer, page: Page
) -> None:
    """Under every built-in theme a window moves by its title bar, from its title and from its bare bar; resizes
    from each of its four edges and four corners, moving only the sides that edge holds; and each control is what
    the pointer lands on across a square around its centre, and does its job: maximize and restore, minimize and
    back from the taskbar, the window menu, reload, and close. The launcher field and a shortcut still answer."""
    _land(page, themed_e2e_server)
    window_id = _open_via_shortcut(page, themed_e2e_server)
    window = _window(page, window_id)
    # In open desktop, with room past every edge: a handle's rim against the taskbar or the viewport is theirs.
    opened = _box(window)
    _drag_title_bar(page, window_id, _OPEN_SPOT[0] - opened["x"], _OPEN_SPOT[1] - opened["y"])
    page.mouse.move(0, 0)

    _wait_for_worn_theme(page, themed_e2e_server)
    bar = window.locator("[data-drag-handle]")

    # Every control takes the pointer across a square around its centre, however small a theme draws it.
    for control in window.locator("[data-window-control]").all():
        name = control.get_attribute("data-window-control")
        x, y = _center(_box(control))
        reach = _CONTROL_TARGET_REACH_PX
        for point in ((x, y), (x - reach, y), (x + reach, y), (x, y - reach), (x, y + reach)):
            hit = _hit_at(page, point, "[data-window-control]")
            assert hit is not None and f'data-window-control="{name}"' in hit, (name, point, hit)

    # Every resize edge takes the pointer at its outer rim, just outside the window, where nothing of the theme's
    # chrome lies over it (inside, a control near a corner is the press's, above the handle).
    for edge in _EDGE_SIDES:
        rim = _edge_rim(_box(window.locator(f'[data-resize-edge="{edge}"]')), edge)
        hit = _hit_at(page, rim, "[data-resize-edge]")
        assert hit is not None and f'data-resize-edge="{edge}"' in hit, (
            edge,
            rim,
            _box(window),
            page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.outerHTML.slice(0, 200)", list(rim)),
        )

    # The title bar drags from its title and from bare bar between the title and the controls.
    title = window.locator("[data-part='window-title']")
    for start_at in (lambda: _center(_box(title)), lambda: _bare_bar_point(page, bar)):
        start = start_at()
        assert _hit_at(page, start, "[data-drag-handle]") is not None, start
        before = _box(window)
        _drag(page, start, (start[0] + 40, start[1] + 30))
        after = _box(window)
        _assert_close(after["x"], before["x"] + 40, f"moved x from {start}")
        _assert_close(after["y"], before["y"] + 30, f"moved y from {start}")

    # Each edge and corner resizes outward by its drag, moving only its own sides.
    for edge, (left, top, right, bottom) in _EDGE_SIDES.items():
        before = _box(window)
        start = _edge_rim(_box(window.locator(f'[data-resize-edge="{edge}"]')), edge)
        dx = 30 * (right - left)
        dy = 24 * (bottom - top)
        _drag(page, start, (start[0] + dx, start[1] + dy))
        after = _box(window)
        _assert_close(after["x"], before["x"] - 30 * left, f"{edge} left")
        _assert_close(after["y"], before["y"] - 24 * top, f"{edge} top")
        _assert_close(after["x"] + after["width"], before["x"] + before["width"] + 30 * right, f"{edge} right")
        _assert_close(after["y"] + after["height"], before["y"] + before["height"] + 24 * bottom, f"{edge} bottom")

    normal = _box(window)
    window.locator('[data-window-control="maximize"]').click()
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
    window.locator('[data-window-control="restore"]').click()
    expect(window).to_have_attribute("data-window-state", "NORMAL")
    _assert_same_box(_box(window), normal, "restored")

    window.locator('[data-window-control="minimize"]').click()
    expect(_shown_windows(page)).to_have_count(0)
    _taskbar_entry(page, window_id).click()
    expect(window).to_be_visible()

    window.locator('[data-window-control="menu"]').click()
    expect(page.locator('[data-menu-row="close"]')).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator('[data-menu-row="close"]')).to_have_count(0)

    # Reload reloads the page: what was typed into it is gone.
    _page_frame(page, window_id).fill("#held", "typed before")
    window.locator('[data-window-control="refresh"]').click()
    wait_for(
        lambda: _page_frame(page, window_id).input_value("#held") == "",
        timeout=15.0,
        poll_interval=0.2,
        error_message="the reload control never reloaded the page",
    )

    window.locator('[data-window-control="close"]').click()
    expect(_shown_windows(page)).to_have_count(0)
    _wait_for_window_count(themed_e2e_server.base_url, 0)

    # The taskbar's launcher field opens the launcher, and the shortcut opens its app again, under the theme's look.
    _open_launcher(page)
    page.keyboard.press("Escape")
    expect(page.locator("[data-launcher-overlay]")).to_have_count(0)
    _open_via_shortcut(page, themed_e2e_server)


# Each window setting on its own, with the controls a focused bar of the stub app draws under it.
_WINDOW_SETTING_CASES: dict[str, tuple[WindowSettings, frozenset[str]]] = {
    "compact": (WindowSettings(title_bar=TitleBarStyle.COMPACT), frozenset({"minimize", "maximize", "close"})),
    "no-maximize": (WindowSettings(can_maximize=False), frozenset({"menu", "refresh", "minimize", "close"})),
}


@pytest.mark.timeout(90, func_only=False)
@pytest.mark.parametrize(
    ("theme", "case"),
    [
        *(pytest.param(theme, "compact", id=f"{theme}-compact") for theme in _BUILTIN_THEMES),
        pytest.param("standard", "no-maximize", id="standard-no-maximize"),
    ],
)
def test_each_window_setting_holds_on_its_own_and_the_compact_bar_under_every_theme(
    tmp_path: Path, page: Page, theme: str, case: str
) -> None:
    """Each window setting holds without the other, and the compact bar under every built-in theme: it draws its
    title in the bar's own run and only the window controls, the maximize control among them exactly when the app
    can maximize, in the theme's order; each control is what the pointer lands on; the bar still drags; and a double
    click maximizes and restores the window exactly when the app can maximize, as the maximize control does."""
    settings, drawn = _WINDOW_SETTING_CASES[case]
    with _running_e2e_server(tmp_path, theme=theme, stub_window=settings) as server:
        _land(page, server)
        window_id = _open_via_shortcut(page, server)
        window = _window(page, window_id)
        _wait_for_worn_theme(page, server)
        bar = window.locator("[data-drag-handle]")
        expect(window).to_have_attribute("data-title-bar", str(settings.title_bar))

        controls = window.locator("[data-window-control]")
        assert controls.evaluate_all("(controls) => controls.map((control) => control.dataset.windowControl)") == [
            slot for slot in _worn_theme_slots(server) if slot in drawn
        ]
        for control in controls.all():
            name = control.get_attribute("data-window-control")
            hit = _hit_at(page, _center(_box(control)), "[data-window-control]")
            assert hit is not None and f'data-window-control="{name}"' in hit, (name, hit)
        if settings.title_bar is TitleBarStyle.COMPACT:
            title = bar.locator("[data-part='window-title']")
            assert title.evaluate("(title) => getComputedStyle(title).position") != "absolute"

        before = _box(window)
        start = _center(_box(bar.locator("[data-part='window-title']")))
        _drag(page, start, (start[0] + 40, start[1] + 30))
        moved = _box(window)
        _assert_close(moved["x"], before["x"] + 40, "moved x")
        _assert_close(moved["y"], before["y"] + 30, "moved y")

        bar.dblclick(position=_bare_bar_offset(page, bar))
        if settings.can_maximize:
            expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
            window.locator('[data-window-control="restore"]').click()
            expect(window).to_have_attribute("data-window-state", "NORMAL")
            window.locator('[data-window-control="maximize"]').click()
            expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
            bar.dblclick(position=_bare_bar_offset(page, bar))
            expect(window).to_have_attribute("data-window-state", "NORMAL")
        else:
            page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
            expect(window).to_have_attribute("data-window-state", "NORMAL")
        _assert_same_box(_box(window), moved, "after the double clicks")


def _wait_for_worn_theme(page: Page, server: E2EServer) -> None:
    """Wait until the page wears the theme the server made the default, its bundle and every file it imports loaded:
    the bundle's own sheet parses before the files it imports arrive, and nothing measures right until they have."""
    page.wait_for_function(
        "(theme) => document.documentElement.getAttribute('data-ui-theme') === theme", arg=server.theme
    )
    page.wait_for_function(
        """() => [...document.querySelectorAll('link[data-workspace-theme]')].every(
            (link) => link.sheet !== null
                && [...link.sheet.cssRules].every((rule) => !(rule instanceof CSSImportRule) || rule.styleSheet !== null)
        )"""
    )


def _worn_theme_slots(server: E2EServer) -> list[str]:
    """The title bar slots of the theme the server made the default, leading then trailing, as the shell serves
    them."""
    themes = _get_json(f"{server.base_url}/api/themes")["themes"]
    (chrome,) = [theme["chrome"] for theme in themes if theme["id"] == server.theme]
    return [*chrome["leading"], *chrome["trailing"]]


def _bare_bar_offset(page: Page, bar: Locator) -> Position:
    """A point on the title bar's own surface, as an offset from the bar's top-left corner."""
    x, y = _bare_bar_point(page, bar)
    box = _box(bar)
    return {"x": x - box["x"], "y": y - box["y"]}


@pytest.mark.timeout(60, func_only=False)
def test_pressing_a_lower_window_reaches_its_page_and_raises_it(e2e_server: E2EServer, page: Page) -> None:
    """Two windows: the later one is focused. No shield lies over the earlier one's content, so a real press there
    reaches its page, and the shell raises the window the press gave the document's focus to, in the stack the
    placement file stores."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    expect(_window(page, first)).to_have_attribute("data-focused", "false")
    expect(_window(page, first).locator("[data-window-shield]")).to_have_count(0)
    expect(_window(page, second).locator("[data-window-shield]")).to_have_count(0)

    first_frame = _page_frame(page, first)
    assert first_frame.evaluate("() => window.__presses") == 0
    _wait_out_the_prompt_settle(page, _now_ms(page))
    page.mouse.click(*_content_point(page, first))
    first_frame.wait_for_function("() => window.__presses === 1", timeout=15000)
    expect(_window(page, first)).to_have_attribute("data-focused", "true", timeout=15000)
    expect(_window(page, second)).to_have_attribute("data-focused", "false")
    client_id = _client_id(page)

    def _first_on_top() -> bool:
        return list(_stored_placements(e2e_server.state_dir, client_id))[-1:] == [first]

    wait_for(_first_on_top, timeout=15.0, poll_interval=0.1, error_message="the raise never reached the file")


@pytest.mark.timeout(60, func_only=False)
def test_a_right_click_on_an_unfocused_window_opens_its_pages_own_menu_and_raises_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """A right-click on a lower window's content reaches its page, which opens its own element menu, and the focus
    the press gave the page raises the window."""
    _land(page, e2e_server)
    first, _second = _open_a_second_window_over_the_first(page, e2e_server)
    first_frame = _page_frame(page, first)

    _wait_out_the_prompt_settle(page, _now_ms(page))
    page.mouse.click(*_content_point(page, first), button="right")
    expect(first_frame.locator("[data-context-menu]")).to_be_visible(timeout=15000)
    expect(_window(page, first)).to_have_attribute("data-focused", "true", timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_on_a_touch_client_the_first_tap_on_an_unfocused_window_only_raises_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """A touch client keeps its shield over every window but the focused one: the first tap on a lower window lands on
    the shield, which raises the window and takes the tap; the next tap reaches the page."""
    with _second_client(page, e2e_server, has_touch=True) as touch_page:
        expect(touch_page.locator("html")).to_have_attribute("data-touch", "")
        # Opened by the agent's op: a touch client opens a shortcut on one tap, so a double click would open two.
        client_id = _client_id(touch_page)
        first = _broadcast_op(
            e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/?w=first", "client": client_id}
        )["window_id"]
        expect(_window(touch_page, first)).to_be_visible(timeout=15000)
        _move_window_off_the_shortcuts(touch_page, first)
        second = _broadcast_op(
            e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/?w=second", "client": client_id}
        )["window_id"]
        expect(_window(touch_page, second)).to_have_attribute("data-focused", "true", timeout=15000)
        expect(_window(touch_page, first).locator("[data-window-shield]")).to_have_count(1)
        expect(_window(touch_page, second).locator("[data-window-shield]")).to_have_count(0)
        first_frame = _page_frame(touch_page, first)
        point = _content_point(touch_page, first)

        touch_page.touchscreen.tap(*point)
        expect(_window(touch_page, first)).to_have_attribute("data-focused", "true", timeout=15000)
        expect(_window(touch_page, first).locator("[data-window-shield]")).to_have_count(0)
        assert first_frame.evaluate("() => window.__presses") == 0

        touch_page.touchscreen.tap(*point)
        first_frame.wait_for_function("() => window.__presses === 1", timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_resting_the_mouse_on_the_maximize_control_opens_the_size_menu_and_leaving_closes_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """The mouse resting on a window's maximize control opens the window's size menu under it, the menu stays up
    while the mouse crosses onto it and straight back onto the control, and the mouse leaving both takes it down."""
    _land(page, e2e_server)
    window = _window(page, _open_via_shortcut(page, e2e_server))
    maximize = window.locator('[data-window-control="maximize"]')
    size_menu = page.locator(".size-menu")
    expect(size_menu).to_have_count(0)

    maximize.hover()
    zone = size_menu.locator("[data-window-zone]").first
    expect(zone).to_be_visible(timeout=15000)

    zone.hover()
    maximize.hover()
    page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
    expect(size_menu).to_have_count(1)

    page.mouse.move(0, 0)
    expect(size_menu).to_have_count(0, timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_on_a_touch_client_a_tap_on_the_maximize_or_restore_control_opens_no_size_menu(
    e2e_server: E2EServer, page: Page
) -> None:
    """A tap on a window's maximize control maximizes it and a tap on its restore control restores it, and neither
    leaves the size menu open: a finger does not rest on a control, so a tap is only the press."""
    with _second_client(page, e2e_server, has_touch=True) as touch_page:
        expect(touch_page.locator("html")).to_have_attribute("data-touch", "")
        window_id = _broadcast_op(
            e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": _client_id(touch_page)}
        )["window_id"]
        window = _window(touch_page, window_id)
        expect(window).to_be_visible(timeout=15000)
        size_menu = touch_page.locator(".size-menu")

        window.locator('[data-window-control="maximize"]').tap()
        expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
        touch_page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        expect(size_menu).to_have_count(0)

        window.locator('[data-window-control="restore"]').tap()
        expect(window).to_have_attribute("data-window-state", "NORMAL")
        touch_page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        expect(size_menu).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_a_touch_client_leaves_fullscreen_by_the_button_over_the_page_and_a_mouse_client_has_none(
    e2e_server: E2EServer, page: Page
) -> None:
    """A client with a mouse leaves fullscreen by the strip it hovers into view, and sees no other control. A finger
    cannot hover, so a touch client's fullscreen window shows the words Exit fullscreen over its page, small but with
    a finger's target around them, and a tap there brings the window and its title bar back."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    window = _window(page, window_id)
    window.locator("[data-drag-handle]").dblclick()
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
    window.locator('[data-window-control="fullscreen"]').click()
    expect(window).to_have_attribute("data-window-state", "FULLSCREEN")
    expect(window.locator("[data-fullscreen-touch-exit]")).to_be_hidden()
    window.locator("[data-fullscreen-strip]").hover()
    window.locator('[data-fullscreen-control="exit-fullscreen"]').click()
    expect(window).to_have_attribute("data-window-state", "NORMAL")

    with _second_client(page, e2e_server, viewport={"width": 980, "height": 816}, has_touch=True) as tablet:
        expect(tablet.locator("html")).to_have_attribute("data-touch", "")
        # The stub is a one-window app: the tap lands on the window the desktop already holds.
        tablet.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]').tap()
        window = _window(tablet, window_id)
        expect(window).to_be_visible(timeout=15000)
        exit_button = window.locator("[data-fullscreen-touch-exit]")
        window.locator('[data-window-control="maximize"]').tap()
        expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
        expect(exit_button).to_have_count(0)

        window.locator('[data-window-control="fullscreen"]').tap()
        expect(window).to_have_attribute("data-window-state", "FULLSCREEN")
        expect(window.locator("[data-drag-handle]")).to_have_count(0)
        expect(window.locator("[data-fullscreen-strip-controls]")).to_be_hidden()
        # The one control a screen reader finds: the strip's own is not displayed.
        expect(window.get_by_role("button", name="Exit fullscreen")).to_have_count(1)
        expect(exit_button).to_be_visible()
        expect(exit_button).to_have_text("Exit fullscreen")
        button, filled = _box(exit_button), _box(window)
        _assert_close(filled["height"], 816, "the fullscreen window's height against the viewport's")
        assert button["y"] < filled["height"] / 4, f"the button is not at the top: {button}"
        assert button["x"] + button["width"] > filled["width"] * 3 / 4, f"the button is not at the right: {button}"

        # Just under the words' own box, which is smaller than a finger: the target around it still takes the tap.
        tablet.touchscreen.tap(button["x"] + button["width"] / 2, button["y"] + button["height"] + 5)
        expect(window).to_have_attribute("data-window-state", "NORMAL")
        expect(window.locator("[data-drag-handle]")).to_be_visible()
        expect(exit_button).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_the_wheel_over_an_unfocused_window_scrolls_its_page_without_raising_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """Hovering an unfocused window and scrolling reaches its page, with no press first, and leaves the stack alone."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    expect(_window(page, first)).to_have_attribute("data-focused", "false")
    first_frame = _page_frame(page, first)
    assert first_frame.evaluate("() => [window.__wheels, window.scrollY]") == [0, 0]

    page.mouse.move(*_content_point(page, first))
    page.mouse.wheel(0, 300)
    first_frame.wait_for_function("() => window.__wheels > 0 && window.scrollY > 0", timeout=15000)
    assert _is_focus_out_of_page(page, first)
    page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
    expect(_window(page, first)).to_have_attribute("data-focused", "false")
    expect(_window(page, second)).to_have_attribute("data-focused", "true")


@pytest.mark.timeout(60, func_only=False)
def test_the_launcher_shields_every_window_and_its_dismissing_press_does_not_reach_a_page(
    e2e_server: E2EServer, page: Page
) -> None:
    """While the launcher is open every window, the focused one too, has a shield over its content, so the press that
    dismisses the launcher reaches the shell and not the page under it; the shields go with the launcher."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    first_frame = _page_frame(page, first)

    _open_launcher(page)
    expect(_window(page, first).locator("[data-window-shield]")).to_have_count(1)
    expect(_window(page, second).locator("[data-window-shield]")).to_have_count(1)
    page.mouse.click(*_content_point(page, first))
    expect(page.locator("[data-launcher-overlay]")).to_have_count(0)
    expect(_window(page, first).locator("[data-window-shield]")).to_have_count(0)
    expect(_window(page, second).locator("[data-window-shield]")).to_have_count(0)
    # The page counts a press as it arrives, so a press once the shields are gone is the one the counter shows.
    page.mouse.click(*_content_point(page, first))
    first_frame.wait_for_function("() => window.__presses > 0", timeout=15000)
    assert first_frame.evaluate("() => window.__presses") == 1


# The animation frames a page runs in half a second: none while the browser is not rendering it.
_FRAMES_IN_HALF_A_SECOND = """() => new Promise((resolve) => {
  let frames = 0;
  const count = () => { frames += 1; requestAnimationFrame(count); };
  requestAnimationFrame(count);
  setTimeout(() => resolve(frames), 500);
})"""


@pytest.mark.timeout(60, func_only=False)
def test_a_page_a_window_in_front_wholly_covers_stops_rendering_until_uncovered(
    e2e_server: E2EServer, page: Page
) -> None:
    """Maximizing the front of two windows covers the other's page: once the window has landed the browser stops
    rendering that page, which its app is still told is shown, and restoring the front window brings it back."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    first_frame = _page_frame(page, first)
    second_frame = _page_frame(page, second)
    first_page = page.locator(f'iframe[data-live-page="{first}"]')
    assert first_frame.evaluate(_FRAMES_IN_HALF_A_SECOND) > 0

    _window(page, second).locator("[data-drag-handle]").dblclick()
    expect(_window(page, second)).to_have_attribute("data-window-state", "MAXIMIZED")
    expect(first_page).to_be_hidden()
    assert first_frame.evaluate(_FRAMES_IN_HALF_A_SECOND) == 0
    assert second_frame.evaluate(_FRAMES_IN_HALF_A_SECOND) > 0
    assert first_frame.evaluate("() => window.__visibility") == ["shown"]

    _window(page, second).locator("[data-drag-handle]").dblclick()
    expect(first_page).to_be_visible()
    assert first_frame.evaluate(_FRAMES_IN_HALF_A_SECOND) > 0


@pytest.mark.timeout(60, func_only=False)
def test_pressing_a_lower_window_moves_the_keyboard_to_its_page(e2e_server: E2EServer, page: Page) -> None:
    """A press on a lower window's content gives its page the keyboard along with the raise: keys typed after it go
    to that page, and the page that held the keyboard (the one typed in last) loses it."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    first_frame = _page_frame(page, first)
    second_frame = _page_frame(page, second)
    first_frame.evaluate(
        "() => { window.__keys = []; window.addEventListener('keydown', (e) => window.__keys.push(e.key)); }"
    )
    second_frame.click("#held")
    page.keyboard.type("typed")
    assert second_frame.input_value("#held") == "typed"

    _wait_out_the_prompt_settle(page, _now_ms(page))
    page.mouse.click(*_content_point(page, first))
    expect(_window(page, first)).to_have_attribute("data-focused", "true", timeout=15000)
    page.keyboard.type("ab")

    first_frame.wait_for_function("() => window.__keys.join('') === 'ab'", timeout=15000)
    assert second_frame.input_value("#held") == "typed"
    assert page.evaluate(f"() => document.activeElement?.getAttribute('data-live-page') === {json.dumps(first)}")


# Lays a link to ``href`` over the spot a lower window's page is pressed at (``_content_point``).
_ADD_LINK_UNDER_THE_PRESS = """(href) => {
  const link = document.createElement("a");
  link.href = href;
  link.style.cssText = "position: fixed; left: 0; bottom: 0; width: 80px; height: 80px";
  document.body.appendChild(link);
}"""

# The presses the test below makes, each falling somewhere else between two reads of the shell's focus timer.
_NAVIGATING_PRESSES = 3


@pytest.mark.timeout(90, func_only=False)
def test_a_press_that_takes_a_lower_windows_page_to_another_page_raises_the_window(
    e2e_server: E2EServer, page: Page
) -> None:
    """With the focus in the top window's page, a press on a link in a lower window's page moves the focus there and
    takes that page to another page of its app. The shell tells the page that loads that it is shown, and the focus
    that was in the frame before that is the press and no answer to it: the window is raised and keeps the focus."""
    _land(page, e2e_server)
    first, second = _open_a_second_window_over_the_first(page, e2e_server)
    point = _content_point(page, first)
    first_frame = _page_frame(page, first)
    second_frame = _page_frame(page, second)
    for press in range(_NAVIGATING_PRESSES):
        path = f"/?pressed={press}"
        first_frame.evaluate(_ADD_LINK_UNDER_THE_PRESS, path)
        second_frame.click("#held")
        page.wait_for_function(
            "(id) => document.activeElement?.getAttribute('data-live-page') === id", arg=second, timeout=15000
        )
        _wait_out_the_prompt_settle(page, _now_ms(page))

        page.mouse.click(*point)
        expect(_window(page, first)).to_have_attribute("data-focused", "true", timeout=15000)
        first_frame.wait_for_function(
            "(path) => location.pathname + location.search === path && window.__handshake !== undefined",
            arg=path,
            timeout=15000,
        )
        assert page.evaluate("(id) => document.activeElement?.getAttribute('data-live-page') === id", first)

        _taskbar_entry(page, second).click()
        expect(_window(page, second)).to_have_attribute("data-focused", "true", timeout=15000)


@pytest.mark.timeout(90, func_only=False)
@pytest.mark.parametrize("how", ["press", "taskbar", "op"])
def test_a_late_focus_grant_to_a_raised_terminal_does_not_undo_a_later_raise_of_another_window(
    tmp_path: Path, page: Page, how: str
) -> None:
    """The shell grants a window it raises the focus three times over a second, which a terminal-like page takes into
    its nested frame. Raising another window inside that second, by a press on it, its taskbar entry or an agent's
    focus op (once the shell has saved the first raise, which the op would otherwise race), leaves that window on
    top: a late grant never lands the focus in the buried window and brings it back."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, is_second_app_terminal_like=True) as server:
        _land(page, server)
        terminal, plain = _open_a_terminal_like_window_under_a_plain_one(page, server)
        client_id = _client_id(page)
        # The plain window's own grants are over, so a press on it afterwards answers none of them.
        _wait_out_the_focus_grants(page, _now_ms(page))

        raised_at = _now_ms(page)
        page.mouse.click(*_content_point(page, terminal))
        _wait_for_focused(page, terminal)
        if how == "press":
            page.mouse.click(*_content_point(page, plain))
        elif how == "taskbar":
            _taskbar_entry(page, plain).click()
        else:
            _wait_for_stored_top(server, client_id, terminal)
            _broadcast_op(server.base_url, "focus", {"window": plain, "client": client_id})
        expect(_window(page, plain)).to_have_attribute("data-focused", "true", timeout=15000)

        _wait_out_the_focus_grants(page, raised_at)
        assert _is_focus_out_of_page(page, terminal)
        expect(_window(page, plain)).to_have_attribute("data-focused", "true")
        expect(_window(page, terminal)).to_have_attribute("data-focused", "false")
        _wait_for_stored_top(server, client_id, plain)


@pytest.mark.timeout(90, func_only=False)
def test_reloading_the_shell_leaves_the_top_window_on_top_over_a_terminal_like_window(
    tmp_path: Path, page: Page
) -> None:
    """A terminal-like page focuses its nested frame when the shell tells it it is shown, which after a reload it does
    in a window beneath the top one. That focus is the shell's doing and no press: the top window stays on top, and
    a press in the terminal's window afterwards still raises it."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, is_second_app_terminal_like=True) as server:
        _land(page, server)
        terminal, plain = _open_a_terminal_like_window_under_a_plain_one(page, server)
        client_id = _client_id(page)
        _wait_for_stored_top(server, client_id, plain)

        page.reload()
        _land(page, server)
        _pty_frame(page, terminal).wait_for_function("() => window.__grants > 0", timeout=15000)
        _wait_for_focus_handed_back(page)
        expect(_window(page, plain)).to_have_attribute("data-focused", "true")
        expect(_window(page, terminal)).to_have_attribute("data-focused", "false")
        _wait_for_stored_top(server, client_id, plain)

        _wait_out_the_prompt_settle(page, _now_ms(page))
        page.mouse.click(*_content_point(page, terminal))
        expect(_window(page, terminal)).to_have_attribute("data-focused", "true", timeout=15000)
        _wait_for_stored_top(server, client_id, terminal)


@pytest.mark.flaky
@pytest.mark.timeout(90, func_only=False)
def test_a_round_trip_through_another_desktop_leaves_the_top_window_on_top_over_a_terminal_like_window(
    tmp_path: Path, page: Page
) -> None:
    """Switching to another desktop and back shows the home desktop's pages again, and a terminal-like page beneath the
    top window focuses its nested frame as it is told so: the top window stays on top."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, is_second_app_terminal_like=True) as server:
        _land(page, server)
        terminal, plain = _open_a_terminal_like_window_under_a_plain_one(page, server)
        client_id = _client_id(page)
        other_desktop = _create_desktop_shown_on(server, [page])
        _wait_for_stored_top(server, client_id, plain)
        grants_before = _pty_frame(page, terminal).evaluate("() => window.__grants")

        _switch_to_desktop(page, other_desktop)
        _expect_on_desktop(page, other_desktop)
        _switch_to_desktop(page, _HOME_DESKTOP_ID)
        _expect_on_desktop(page, _HOME_DESKTOP_ID)
        _pty_frame(page, terminal).wait_for_function(
            "(before) => window.__grants > before", arg=grants_before, timeout=15000
        )
        _wait_for_focus_handed_back(page)
        expect(_window(page, plain)).to_have_attribute("data-focused", "true")
        expect(_window(page, terminal)).to_have_attribute("data-focused", "false")
        _wait_for_stored_top(server, client_id, plain)


@pytest.mark.timeout(90, func_only=False)
def test_an_agent_reloading_a_terminal_like_window_beneath_the_top_one_leaves_the_stack_alone(
    tmp_path: Path, page: Page
) -> None:
    """With the focus in the top window's page, where the user is typing, an agent refreshes a terminal-like window
    beneath it: the reloaded page focuses its nested frame as it is told it is shown, and keeps the thread busy as
    it starts. That focus is the shell's doing and no press, however late the shell next looks at it: the top window
    stays on top."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, is_second_app_terminal_like=True) as server:
        _land(page, server)
        terminal, plain = _open_a_terminal_like_window_under_a_plain_one(page, server)
        client_id = _client_id(page)
        page.mouse.click(*_content_point(page, plain))
        page.wait_for_function(
            "(id) => document.activeElement?.getAttribute('data-live-page') === id", arg=plain, timeout=15000
        )
        _wait_for_stored_top(server, client_id, plain)

        terminal_frame = _page_frame(page, terminal)
        terminal_frame.evaluate("() => { window.__beforeRefresh = true; }")
        _broadcast_op(server.base_url, "refresh", {"window": terminal, "client": client_id})
        terminal_frame.wait_for_function(
            "() => window.__beforeRefresh === undefined && window.__handshake !== undefined", timeout=15000
        )
        _pty_frame(page, terminal).wait_for_function("() => window.__grants > 0", timeout=15000)
        _wait_for_focus_handed_back(page)
        expect(_window(page, plain)).to_have_attribute("data-focused", "true")
        expect(_window(page, terminal)).to_have_attribute("data-focused", "false")
        _wait_for_stored_top(server, client_id, plain)


@pytest.mark.timeout(90, func_only=False)
def test_url_following_across_two_clients_in_place_and_by_reload(e2e_server: E2EServer, page: Page) -> None:
    """A page navigating in one client reports its location; the window's path changes for everyone, and the
    other client's page follows: a navigable page is told to move in place (its frame keeps its element and
    state), a plain page is reloaded at the new path."""
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    frame = _page_frame(page, window_id)

    navigable = _second_context(page)
    plain = _second_context(page)
    try:
        _use_plain_pages(plain, e2e_server)
        navigable_page = navigable.new_page()
        plain_page = plain.new_page()
        for other in (navigable_page, plain_page):
            _land(other, e2e_server)
            expect(_taskbar_entry(other, window_id)).to_be_visible(timeout=15000)
            _taskbar_entry(other, window_id).click()
            expect(_window(other, window_id)).to_be_visible(timeout=15000)
        navigable_frame = _page_frame(navigable_page, window_id)
        navigable_frame.fill("#held", "kept in place")
        plain_frame = _page_frame(plain_page, window_id)
        plain_frame.fill("#held", "lost on reload")

        frame.evaluate("() => window.__navigateTo('/?doc=2')")
        wait_for(
            lambda: _windows(e2e_server.base_url)[0]["path"] == "/?doc=2",
            timeout=15.0,
            poll_interval=0.1,
            error_message="the location report never changed the window's path",
        )
        expect(navigable_frame.locator("#where")).to_have_text("/?doc=2", timeout=15000)
        assert navigable_frame.evaluate("() => window.__navigations") == ["/?doc=2"]
        assert navigable_frame.input_value("#held") == "kept in place"

        plain_frame = _page_frame(plain_page, window_id)
        expect(plain_frame.locator("#where")).to_have_text("/?doc=2", timeout=15000)
        assert plain_frame.url == f"{e2e_server.stub_url}/?doc=2"
        assert plain_frame.input_value("#held") == ""
        # The reporting page itself was never moved: the report came from it.
        assert frame.evaluate("() => window.__navigations") == []
        for other in (page, navigable_page, plain_page):
            expect(_window(other, window_id).locator(".window-title")).to_have_text("Stub /?doc=2", timeout=15000)
    finally:
        navigable.close()
        plain.close()


@pytest.mark.timeout(90, func_only=False)
def test_close_removes_the_window_for_every_client_and_the_close_chord_closes_the_focused_one(
    e2e_server: E2EServer, page: Page
) -> None:
    """The close control removes the window from the desktop: the other client loses it too, and neither client's
    placement file keeps it. The embedder's close chord closes the focused window the same way."""
    _land(page, e2e_server)
    first = _open_via_shortcut(page, e2e_server)
    client_id = _client_id(page)
    with _second_client(page, e2e_server) as other_page:
        expect(_taskbar_entry(other_page, first)).to_be_visible(timeout=15000)

        _window(page, first).locator('[data-window-control="close"]').click()
        _wait_for_window_count(e2e_server.base_url, 0)
        expect(_taskbar_entry(page, first)).to_have_count(0, timeout=15000)
        expect(_taskbar_entry(other_page, first)).to_have_count(0, timeout=15000)
        wait_for(
            lambda: first not in _stored_placements(e2e_server.state_dir, client_id),
            timeout=15.0,
            poll_interval=0.1,
            error_message="the closed window stayed in the placement file",
        )

    second = _open_via_shortcut(page, e2e_server)
    page.evaluate("() => window.postMessage({ type: 'minds:close-active-tab' }, '*')")
    _wait_for_window_count(e2e_server.base_url, 0)
    expect(_window(page, second)).to_have_count(0, timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_shortcut_drag_lifts_the_icon_and_sends_the_shortcut_in_its_way_aside(tmp_path: Path, page: Page) -> None:
    """Dragging a shortcut to an empty cell moves it there for everyone and moves nothing else; held over an
    occupied cell the occupant steps aside under the hand, before the drop, and the drop keeps it there."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True) as server:
        _land(page, server)
        assert _shortcut_cells(server.base_url) == {_STUB_SHORTCUT_KEY: (0, 0), _SECOND_SHORTCUT_KEY: (1, 0)}
        backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))

        docs = page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]')
        notes = page.locator(f'[data-shortcut="{_SECOND_SHORTCUT_KEY}"]')
        _drag(page, _center(_box(docs)), _cell_center(backdrop, 2, 2))
        wait_for(
            lambda: _shortcut_cells(server.base_url)[_STUB_SHORTCUT_KEY] == (2, 2),
            timeout=15.0,
            poll_interval=0.1,
            error_message="the shortcut never moved to (2, 2)",
        )
        expect(docs).to_have_attribute("data-cell", "2,2")
        # An empty cell needs nothing stepping aside: the other shortcut stayed where it was.
        assert _shortcut_cells(server.base_url)[_SECOND_SHORTCUT_KEY] == (1, 0)

        # Held over the cell docs is in, without releasing: docs has already stepped aside to (1, 2), the
        # nearest free cell to the one it is being displaced from, and notes is the icon in the hand.
        _drag(page, _center(_box(notes)), _cell_center(backdrop, 2, 2), is_released=False)
        expect(notes).to_have_attribute("data-lifted", "true")
        expect(notes).to_have_attribute("data-cell", "2,2")
        expect(docs).to_have_attribute("data-cell", "1,2")
        # Nothing is written until the drop: the step aside is the desktop showing where the icon would land.
        assert _shortcut_cells(server.base_url) == {_STUB_SHORTCUT_KEY: (2, 2), _SECOND_SHORTCUT_KEY: (1, 0)}

        page.mouse.up()
        wait_for(
            lambda: _shortcut_cells(server.base_url) == {_STUB_SHORTCUT_KEY: (1, 2), _SECOND_SHORTCUT_KEY: (2, 2)},
            timeout=15.0,
            poll_interval=0.1,
            error_message="the drop did not keep the room that was made for it",
        )
        expect(notes).to_have_attribute("data-cell", "2,2")
        expect(notes).not_to_have_attribute("data-lifted", "true")
        expect(docs).to_have_attribute("data-cell", "1,2")


@pytest.mark.timeout(60, func_only=False)
def test_shortcut_menu_changes_mode_and_removes(e2e_server: E2EServer, page: Page) -> None:
    """The shortcut's menu states its default mode, changes it from its submenu, and removes the shortcut."""
    _land(page, e2e_server)
    shortcut = page.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]')
    shortcut.click(button="right")
    default_mode = page.locator('[data-menu-row="default-mode"]')
    expect(default_mode).to_contain_text("Default")
    expect(default_mode).to_contain_text("Open last used")
    default_mode.click()
    expect(page.locator('[data-menu-part="submenu"]')).to_be_visible()
    page.locator('[data-menu-row="default-mode-new"]').click()
    wait_for(
        lambda: _own_shortcuts(e2e_server.base_url)[0]["mode"] == "new",
        timeout=10.0,
        poll_interval=0.1,
        error_message="the mode never flipped",
    )
    expect(shortcut.locator(".shortcut-label")).to_have_text(_STUB_APP_DISPLAY_NAME)

    shortcut.click(button="right")
    page.locator('[data-menu-row="remove-from-desktop"]').click()
    expect(shortcut).to_have_count(0, timeout=10000)
    wait_for(
        lambda: _own_shortcuts(e2e_server.base_url) == [],
        timeout=10.0,
        poll_interval=0.1,
        error_message="the shortcut stayed in the owner's list",
    )


@pytest.mark.timeout(90, func_only=False)
def test_desktops_are_created_renamed_switched_and_deleted_through_the_overview(
    e2e_server: E2EServer, page: Page
) -> None:
    """The overview (the multiplayer spec, section 8.2) tiles the active desktop's windows and lists the viewer's
    desktops: its plus creates one (the client switches to it, and it shows the owner's shortcuts), a double-click
    on a name renames it, the thumbnails switch back and forth (each desktop keeps its own windows, and a tile raises
    one), and the thumbnail's menu deletes it after a confirmation in place, moving the client home."""
    _land(page, e2e_server)
    home_window = _open_via_shortcut(page, e2e_server)

    overview = _open_overview(page)
    expect(overview.locator(f'[data-overview-window="{home_window}"]')).to_be_visible()
    expect(overview.locator('[data-overview-desktop="home"]')).to_have_attribute("data-active", "true")
    overview.locator("[data-overview-new-desktop]").click()
    wait_for(
        lambda: len(_desktops(e2e_server.base_url)) == 2,
        timeout=10.0,
        poll_interval=0.1,
        error_message="no second desktop was created",
    )
    (created,) = [desktop for desktop in _desktops(e2e_server.base_url) if desktop["id"] != _HOME_DESKTOP_ID]
    assert created["name"] == "Desktop 1" and created["owner"] is None
    _expect_on_desktop(page, created["id"])
    expect(page.locator("[data-overview]")).to_have_count(0)
    expect(page.locator(f'[data-desktop-id="{created["id"]}"] [data-shortcut="{_STUB_SHORTCUT_KEY}"]')).to_be_visible()
    expect(_taskbar_entry(page, home_window)).to_have_count(0)

    overview = _open_overview(page)
    expect(overview.locator("[data-overview-no-windows]")).to_have_text(f"No windows open on {created['name']}")
    overview.locator(f'[data-overview-desktop-name="{created["id"]}"]').dblclick()
    rename = overview.locator(f'[data-overview-rename="{created["id"]}"]')
    expect(rename).to_be_visible(timeout=5000)
    rename.fill("Research")
    rename.press("Enter")
    wait_for(
        lambda: _desktop(e2e_server.base_url, created["id"])["name"] == "Research",
        timeout=10.0,
        poll_interval=0.1,
        error_message="the rename never landed",
    )
    expect(overview.locator(f'[data-overview-desktop-name="{created["id"]}"]')).to_have_text("Research")

    overview.locator(f'[data-overview-desktop="{_HOME_DESKTOP_ID}"]').click()
    _expect_on_desktop(page, _HOME_DESKTOP_ID)
    expect(_taskbar_entry(page, home_window)).to_be_visible(timeout=15000)
    expect(_window(page, home_window)).to_be_visible()
    # A tile raises its window and closes the overview; the window's page is laid over the tile meanwhile.
    page.locator('[data-window-control="minimize"]').first.click()
    expect(_taskbar_entry(page, home_window)).to_have_attribute("data-minimized", "true")
    overview = _open_overview(page)
    tile = overview.locator(f'[data-overview-window="{home_window}"]')
    expect(tile).to_have_attribute("data-minimized", "true")
    live_page = page.locator(f'iframe[data-live-page="{home_window}"]')
    expect(live_page).to_be_visible()
    # A delete confirmation hangs up into the grid: the tiles' pages step aside so it is not covered, and come back
    # once it is answered.
    overview.locator(f'[data-overview-desktop="{_HOME_DESKTOP_ID}"]').click(button="right")
    page.locator('[data-menu-row="delete"]').click()
    confirmation = overview.locator(f'[data-overview-delete-confirmation="{_HOME_DESKTOP_ID}"]')
    expect(confirmation).to_be_visible()
    expect(live_page).to_be_hidden()
    confirmation.locator("[data-overview-keep]").click()
    expect(confirmation).to_have_count(0)
    expect(live_page).to_be_visible()
    tile.click()
    expect(page.locator("[data-overview]")).to_have_count(0)
    expect(_taskbar_entry(page, home_window)).to_have_attribute("data-minimized", "false", timeout=15000)
    _switch_to_desktop(page, created["id"])
    expect(_taskbar_entry(page, home_window)).to_have_count(0, timeout=15000)

    overview = _open_overview(page)
    overview.locator(f'[data-overview-desktop="{created["id"]}"]').click(button="right")
    page.locator('[data-menu-row="delete"]').click()
    overview.locator(f'[data-overview-confirm-delete="{created["id"]}"]').click()
    wait_for(
        lambda: [desktop["id"] for desktop in _desktops(e2e_server.base_url)] == [_HOME_DESKTOP_ID],
        timeout=10.0,
        poll_interval=0.1,
        error_message="the desktop was never deleted",
    )
    _expect_on_desktop(page, _HOME_DESKTOP_ID)
    expect(_window(page, home_window)).to_be_visible(timeout=15000)


@pytest.mark.timeout(90, func_only=False)
def test_the_overview_reorders_the_viewers_desktops_and_the_backdrop_menu_changes_the_wallpaper(
    e2e_server: E2EServer, page: Page
) -> None:
    """Dragging a thumbnail sideways reorders the viewer's desktops, which every listing then lists that way (the
    multiplayer spec, section 8.2); the backdrop's context menu opens the overview, makes a desktop, and offers the
    wallpaper chooser, which sets the desktop's wallpaper."""
    _land(page, e2e_server)
    page.locator(".shortcut-grid").click(button="right", position={"x": 400, "y": 300})
    page.locator('[data-menu-row="new-desktop"]').click()
    wait_for(lambda: len(_desktops(e2e_server.base_url)) == 2, timeout=10.0, poll_interval=0.1)
    (created,) = [desktop for desktop in _desktops(e2e_server.base_url) if desktop["id"] != _HOME_DESKTOP_ID]
    _expect_on_desktop(page, created["id"])

    page.locator(".shortcut-grid").click(button="right", position={"x": 400, "y": 300})
    page.locator('[data-menu-row="show-all-desktops"]').click()
    overview = page.locator("[data-overview]")
    expect(overview).to_be_visible(timeout=5000)
    thumbnails = overview.locator("[data-overview-desktop]")
    assert [thumbnail.get_attribute("data-overview-desktop") for thumbnail in thumbnails.all()] == [
        _HOME_DESKTOP_ID,
        created["id"],
    ]
    overview.locator(f'[data-overview-desktop-slot="{created["id"]}"]').drag_to(
        overview.locator(f'[data-overview-desktop-slot="{_HOME_DESKTOP_ID}"]'), target_position={"x": 10, "y": 10}
    )
    wait_for(
        lambda: [desktop["id"] for desktop in _desktops(e2e_server.base_url)] == [created["id"], _HOME_DESKTOP_ID],
        timeout=10.0,
        poll_interval=0.1,
        error_message="the reorder never landed",
    )
    expect(thumbnails.first).to_have_attribute("data-overview-desktop", created["id"])
    page.keyboard.press("Escape")
    expect(overview).to_have_count(0)

    wallpaper_files = e2e_server.repo_root / DEFAULT_WALLPAPER_FILES_DIRECTORY
    wallpaper_files.mkdir(parents=True, exist_ok=True)
    (wallpaper_files / "harbour.png").write_bytes(b"png")
    page.locator(".shortcut-grid").click(button="right", position={"x": 400, "y": 300})
    page.locator('[data-menu-row="change-wallpaper"]').click()
    chooser = page.locator(f'[data-wallpaper-chooser="{created["id"]}"]')
    expect(chooser).to_be_visible(timeout=5000)
    chooser.locator('[data-wallpaper="file:harbour"]').click()
    wait_for(
        lambda: _desktop(e2e_server.base_url, created["id"])["wallpaper"] == {"kind": "file", "name": "harbour"},
        timeout=10.0,
        poll_interval=0.1,
        error_message="the wallpaper never landed",
    )
    chooser.locator(".wallpaper-chooser-done").click()
    expect(chooser).to_be_hidden(timeout=5000)


# Rapid desktop switches (desktop contracts.md section 6)

# How long a window that has settled after rapid switches is watched: the shell reads a socket's reports once a
# second at most, so a client whose windows and shell were still answering each other's desktop news would send
# reports and redraw its windows several times in this.
_SETTLED_WATCH_MS = 3000
# How many tenths of a second ``_pump_until`` gives its condition to come true.
_PUMP_POLLS = 150

# Records, in the page, every change of whether a window is drawn and how its taskbar entry reads.
_WINDOW_STATE_RECORDER = """(id) => {
  window.__windowStates = [];
  const record = () => {
    const drawn = document.querySelector(`[data-window-id="${id}"]`) !== null;
    const entry = document.querySelector(`[data-taskbar-entry="${id}"]`);
    const state = `${drawn ? "drawn" : "gone"}/${entry === null ? "no-entry" : entry.getAttribute("data-minimized")}`;
    const last = window.__windowStates[window.__windowStates.length - 1];
    if (last !== state) window.__windowStates.push(state);
  };
  new MutationObserver(record).observe(document.body, { subtree: true, childList: true, attributes: true });
  record();
}"""


class _DesktopTraffic(MutableModel):
    """What one page said and heard about its client's desktop over the socket, appended as it happens."""

    reports: list[dict[str, Any]] = Field(description="Every ``client_state`` the page sent")
    moves: list[dict[str, Any]] = Field(description="Every ``active_desktop_changed`` the page received")


def _take_sent(traffic: _DesktopTraffic, payload: str | bytes) -> None:
    message = json.loads(payload)
    if message.get("type") == "client_state":
        traffic.reports.append(message)


def _take_received(traffic: _DesktopTraffic, payload: str | bytes) -> None:
    message = json.loads(payload)
    if message.get("type") == "active_desktop_changed":
        traffic.moves.append(message)


def _record_desktop_traffic(page: Page) -> _DesktopTraffic:
    """Record the page's desktop traffic from here on; call before the page loads."""
    traffic = _DesktopTraffic(reports=[], moves=[])

    def _watch(websocket: WebSocket) -> None:
        websocket.on("framesent", lambda payload: _take_sent(traffic, payload))
        websocket.on("framereceived", lambda payload: _take_received(traffic, payload))

    page.on("websocket", _watch)
    return traffic


def _create_desktop_shown_on(server: E2EServer, pages: list[Page]) -> str:
    """Create a second desktop and wait until every page lists it in its overview; answers its id."""
    desktop_id = _post_json(f"{server.base_url}/api/desktops", {"name": "Other"})["id"]
    for page in pages:
        expect(_open_overview(page).locator(f'[data-overview-desktop="{desktop_id}"]')).to_be_visible(timeout=15000)
        page.keyboard.press("Escape")
        expect(page.locator("[data-overview]")).to_have_count(0)
    return desktop_id


def _pump_until(page: Page, condition: Callable[[], bool], what: str) -> None:
    """Wait through the sync API, which hands the pages' socket events over only while it is called."""
    for _ in range(_PUMP_POLLS):
        if condition():
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"never saw {what}")


def _switch_rapidly(page: Page, desktop_ids: list[str], traffics: list[_DesktopTraffic]) -> None:
    """Switch to the desktops in turn as fast as the overview opens and its thumbnail can be clicked, waiting on
    nothing else between switches, then wait until every page has heard the move of each switch."""
    heard_before = [len(traffic.moves) for traffic in traffics]
    for desktop_id in desktop_ids:
        _switch_to_desktop(page, desktop_id)
    _pump_until(
        page,
        lambda: all(
            len(traffic.moves) >= before + len(desktop_ids)
            for traffic, before in zip(traffics, heard_before, strict=True)
        ),
        "every page hear every switch",
    )


def _expect_settled_on(page: Page, desktop_id: str, window_id: str) -> None:
    _expect_on_desktop(page, desktop_id)
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    expect(_taskbar_entry(page, window_id)).to_have_attribute("data-minimized", "false")


def _watch_settled(pages: list[Page], window_id: str, traffics: list[_DesktopTraffic]) -> None:
    """Watch settled pages for ``_SETTLED_WATCH_MS``: none of them sends a report or hears another move, and the
    window stays drawn and shown on each the whole time."""
    for page in pages:
        page.evaluate(_WINDOW_STATE_RECORDER, window_id)
    before = [(len(traffic.reports), len(traffic.moves)) for traffic in traffics]
    pages[0].wait_for_timeout(_SETTLED_WATCH_MS)
    assert [(len(traffic.reports), len(traffic.moves)) for traffic in traffics] == before, (
        "the client's windows and the shell kept answering each other's desktop moves"
    )
    for page in pages:
        assert page.evaluate("() => window.__windowStates") == ["drawn/false"]


@pytest.mark.timeout(60, func_only=False)
def test_rapid_desktop_switches_settle_on_the_last_one_chosen(e2e_server: E2EServer, page: Page) -> None:
    """Switching back and forth faster than the shell answers puts several moves in flight at once, whose echoes
    reach the window after it has moved on. The window ends on the desktop chosen last and stays there: it neither
    follows those echoes back nor sends anything more, and its windows are never taken down."""
    traffic = _record_desktop_traffic(page)
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    other = _create_desktop_shown_on(e2e_server, [page])

    _switch_rapidly(page, [other, _HOME_DESKTOP_ID, other, _HOME_DESKTOP_ID], [traffic])
    _expect_settled_on(page, _HOME_DESKTOP_ID, window_id)
    _watch_settled([page], window_id, [traffic])


@pytest.mark.timeout(60, func_only=False)
def test_two_windows_of_one_client_settle_together_after_rapid_switches(e2e_server: E2EServer, page: Page) -> None:
    """Two windows of one browser are one client: the other window follows every move of the one switching. A
    window that only follows moves nothing, so the two never answer each other's news back and forth, and both
    end on the desktop chosen last."""
    second = page.context.new_page()
    traffics = [_record_desktop_traffic(page), _record_desktop_traffic(second)]
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    _land(second, e2e_server)
    other = _create_desktop_shown_on(e2e_server, [page, second])

    _switch_rapidly(page, [other, _HOME_DESKTOP_ID, other, _HOME_DESKTOP_ID], traffics)
    for shown in (page, second):
        _expect_settled_on(shown, _HOME_DESKTOP_ID, window_id)
    _watch_settled([page, second], window_id, traffics)
    clients = _get_json(f"{e2e_server.base_url}/api/clients")["clients"]
    assert [client["active_desktop"] for client in clients] == [_HOME_DESKTOP_ID]


class _HeldSocket(_DesktopTraffic):
    """A page's shell socket with what the page sends held back from the shell until released."""

    is_holding: bool = Field(description="Whether what the page sends is held rather than passed on")
    held: list[str | bytes] = Field(description="What the page sent while held, oldest first")


def _hold_page_socket(page: Page) -> tuple[_HeldSocket, Callable[[], None]]:
    """Route the page's shell socket through the test, holding what the page sends; call before the page loads.
    Answers the socket's record and the release, which passes the held messages on in order and stops holding."""
    socket = _HeldSocket(is_holding=True, held=[], reports=[], moves=[])
    shell_sides: list[WebSocketRoute] = []

    def _route(page_side: WebSocketRoute) -> None:
        shell_side = page_side.connect_to_server()
        shell_sides.append(shell_side)

        def _from_page(payload: str | bytes) -> None:
            _take_sent(socket, payload)
            if socket.is_holding:
                socket.held.append(payload)
            else:
                shell_side.send(payload)

        def _from_shell(payload: str | bytes) -> None:
            _take_received(socket, payload)
            page_side.send(payload)

        page_side.on_message(_from_page)
        shell_side.on_message(_from_shell)

    def _release() -> None:
        socket.is_holding = False
        for payload in socket.held:
            shell_sides[-1].send(payload)
        socket.held.clear()

    page.route_web_socket("**/api/ws", _route)
    return socket, _release


@pytest.mark.timeout(60, func_only=False)
def test_an_op_move_wins_over_a_report_the_page_made_before_hearing_it(e2e_server: E2EServer, page: Page) -> None:
    """An agent's op moves the client while the page's own report of where it landed is still on its way to the
    shell (held here; a socket read late or a slow network in real use). The report was made before the page heard
    of the op's move, so the shell does not record it but tells the page the op's move again: the client and the page
    end on the op's desktop, and the page hears of no move but the op's."""
    socket, release = _hold_page_socket(page)
    _land(page, e2e_server)
    _pump_until(page, lambda: any(not report["is_following"] for report in socket.reports), "the landing's report")
    client_id = _client_id(page)
    other = _create_desktop_shown_on(e2e_server, [page])

    _broadcast_op(e2e_server.base_url, "load", {"desktop": other, "client": client_id})
    _expect_on_desktop(page, other)
    _pump_until(page, lambda: any(report["is_following"] for report in socket.reports), "the page follow the op")
    op_move = (other, socket.moves[0]["revision"])
    assert [(move["desktop_id"], move["revision"]) for move in socket.moves] == [op_move]

    release()

    def _is_registered() -> bool:
        clients = _get_json(f"{e2e_server.base_url}/api/clients")["clients"]
        return any(client["id"] == client_id and client["is_connected"] for client in clients)

    _pump_until(page, _is_registered, "the shell register the page's reports")
    page.wait_for_timeout(_SETTLED_WATCH_MS)
    heard = [(move["desktop_id"], move["revision"]) for move in socket.moves]
    assert len(heard) > 1 and set(heard) == {op_move}
    _expect_on_desktop(page, other)
    clients = _get_json(f"{e2e_server.base_url}/api/clients")["clients"]
    assert [client["active_desktop"] for client in clients if client["id"] == client_id] == [other]


# Pinned windows (pinned-taskbar-entries plan sections 3.2, 4.1, 4.3, 4.4)


@pytest.mark.timeout(90, func_only=False)
def test_the_title_bars_balloon_opens_the_chat_about_the_app_beside_its_window(tmp_path: Path, page: Page) -> None:
    """A window's "Chat about this app" (the multiplayer spec, section 9): a focused title bar is the window menu,
    Refresh, and the balloon, then the controls; the balloon runs the pinned app's launch path about the window's
    app (no window path in the envelope), this client's pinned window is pointed at the page it answers, and the two
    windows are snapped side by side, the chat on the right (where a pinned window never shown counts as being) and
    on top. The pinned app's own windows carry the balloon too."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        window_id = _open_via_shortcut(page, server)
        window = _window(page, window_id)
        controls = window.locator("[data-window-control]")
        expect(controls).to_have_count(6)
        assert [control.get_attribute("data-window-control") for control in controls.all()] == [
            "menu",
            "refresh",
            "app-chat",
            "minimize",
            "maximize",
            "close",
        ]

        window.locator('[data-window-control="app-chat"]').click()

        about = {_PINNED_APP_PARAM: _STUB_APP_NAME, _PINNED_APP_DISPLAY_NAME_PARAM: _STUB_APP_DISPLAY_NAME}
        _wait_for_own_window_path(
            server.base_url, client_id, pinned["id"], _launched_page_path(_PINNED_APP_CHAT_LAUNCH_ID, about)
        )
        (posted,) = _posted_launches(server.pinned_url)
        assert posted["path"] == f"/{_PINNED_APP_CHAT_LAUNCH_ID}"
        assert posted["body"] == {**about, "client_id": client_id, "desktop_id": _HOME_DESKTOP_ID}
        chat = _window(page, pinned["id"])
        expect(chat).to_be_visible(timeout=15000)
        expect(chat).to_have_attribute("data-window-state", "SNAPPED_RIGHT")
        expect(chat).to_have_attribute("data-focused", "true")
        expect(window).to_have_attribute("data-window-state", "SNAPPED_LEFT")
        placements = _placements(server.base_url, client_id)
        assert (placements[pinned["id"]]["state"], placements[window_id]["state"]) == ("SNAPPED_RIGHT", "SNAPPED_LEFT")
        assert placements[pinned["id"]]["is_minimized"] is False
        expect(chat.locator('[data-window-control="app-chat"]')).to_be_visible()


@pytest.mark.timeout(90, func_only=False)
def test_a_pages_ask_reaches_the_launch_path_about_its_app_and_opens_the_answer_beside_its_window(
    tmp_path: Path, page: Page
) -> None:
    """A page's ``shell:ask-agent`` (a failure's "Ask an agent to fix this"): the shell runs the pinned app's launch
    path about an app, the one the balloon runs, with the asking window's app and, in its text param, the message it
    wrote from the text (the assist command, the app and the window, then the text); the page is told the ask went
    through, this client's pinned window is pointed at the page the launch answers, and the two windows are snapped
    side by side, the pinned one on the right and on top."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        window_id = _open_via_shortcut(page, server)
        window = _window(page, window_id)

        outcome = _page_frame(page, window_id).evaluate("() => window.__askAgent('The preview is blank. Fix it.')")

        assert outcome == {"isOpened": True}
        asked = {
            _PINNED_APP_PARAM: _STUB_APP_NAME,
            _PINNED_APP_DISPLAY_NAME_PARAM: _STUB_APP_DISPLAY_NAME,
            _PINNED_TEXT_PARAM: (
                f"/assist This is about the {_STUB_APP_DISPLAY_NAME} app (`{_STUB_APP_NAME}`, window `{window_id}`)."
                "\n\nThe preview is blank. Fix it."
            ),
        }
        (posted,) = _posted_launches(server.pinned_url)
        assert posted["path"] == f"/{_PINNED_APP_CHAT_LAUNCH_ID}"
        assert posted["body"] == {**asked, "client_id": client_id, "desktop_id": _HOME_DESKTOP_ID}
        _wait_for_own_window_path(
            server.base_url, client_id, pinned["id"], _launched_page_path(_PINNED_APP_CHAT_LAUNCH_ID, asked)
        )
        chat = _window(page, pinned["id"])
        expect(chat).to_be_visible(timeout=15000)
        expect(chat).to_have_attribute("data-window-state", "SNAPPED_RIGHT")
        expect(chat).to_have_attribute("data-focused", "true")
        expect(window).to_have_attribute("data-window-state", "SNAPPED_LEFT")
        expect(page.locator("[data-toast]")).to_have_count(0)


def _pinned_window(base_url: str, desktop_id: str = _HOME_DESKTOP_ID) -> dict[str, Any]:
    """The pinned stub's window on the desktop, off the API; the desktop holds exactly one."""
    (pinned,) = [window for window in _windows(base_url, desktop_id) if window["app"] == _PINNED_APP_NAME]
    assert pinned["is_pinned"] is True
    return pinned


def _pinned_entry(page: Page) -> Locator:
    """The pinned app's floating creature; the window's own bar entry is ``_taskbar_entry`` like any window's."""
    return page.locator(f'[data-floating-entries] [data-pinned-entry="{_PINNED_APP_NAME}"]')


def _resting_box(page: Page, entry: Locator) -> FloatRect:
    """A floating entry's box with the pointer off it and its tile at rest. Under the pointer the tile grows by a
    tenth about its centre, through a transition reduced motion leaves on, so a box read there is anywhere between
    its place and its place grown."""
    page.mouse.move(0, 0)
    page.wait_for_function("(element) => element.getAnimations().length === 0", arg=entry.element_handle())
    return _box(entry)


@pytest.mark.timeout(90, func_only=False)
def test_a_pinned_app_has_one_window_on_every_desktop_whose_entry_restores_minimizes_and_never_closes(
    tmp_path: Path, page: Page
) -> None:
    """A pinned app's window is on the home desktop from the first read and on a desktop created later; its
    taskbar entry is there with nothing open, a click restores the window at the pinned frame, another
    minimizes it; the window's close control, both menus' Close, and the close chord close it for this client
    alone (minimized, the entry out of this client's bar until a show lists it back), and an agent's close is
    refused."""
    with _running_e2e_server(tmp_path, pin=("plain", "linked", "bar")) as server:
        _land(page, server)
        client_id = _client_id(page)
        pinned = _pinned_window(server.base_url)

        def _reopen_pinned_from_launcher() -> None:
            """The user's way back to a pinned window whose entry a close hid: the launcher's window row."""
            menu = _open_launcher(page)
            page.locator("[data-launcher-field] textarea").fill(_PINNED_APP_NAME)
            menu.locator(f'[data-launcher-window="{pinned["id"]}"]').click()

        assert pinned["path"] == _PINNED_HOME_PATH
        assert pinned["scope"] == "linked"
        entry = _taskbar_entry(page, pinned["id"])
        expect(entry).to_be_visible(timeout=15000)
        expect(entry).to_have_attribute("data-pinned", "true")
        expect(entry).to_have_attribute("data-minimized", "true")
        expect(_shown_windows(page)).to_have_count(0)
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]

        entry.click()
        window = _window(page, pinned["id"])
        expect(window).to_be_visible(timeout=15000)
        expect(window).to_have_attribute("data-pinned", "true")
        # The first restore lands at the pinned frame: most of the backdrop, a margin in on every side.
        backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
        shown = _box(window)
        _assert_close(shown["x"], backdrop["x"] + 0.05 * backdrop["width"], "pinned frame x")
        _assert_close(shown["width"], 0.9 * backdrop["width"], "pinned frame width")
        _assert_close(shown["height"], 0.9 * backdrop["height"], "pinned frame height")
        expect(window.locator('[data-window-control="minimize"]')).to_be_visible()
        assert _page_frame(page, pinned["id"]).url == f"{server.pinned_url}{_PINNED_HOME_PATH}"
        # The close control stays, out of habit's way: on a pinned window it closes for this client alone --
        # the window is minimized (never closed for everyone) and its entry leaves this client's bar.
        window.locator('[data-window-control="close"]').click()
        expect(_shown_windows(page)).to_have_count(0)
        expect(_taskbar_entry(page, pinned["id"])).to_have_count(0)
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]
        _wait_for_client_entry(
            server.base_url,
            client_id,
            lambda entry: entry.get("is_window_shown") is False,
            "the close never reached the client record",
        )
        # Reopening from the launcher's window row lists the entry back; the two menus' Close put it away again.
        _reopen_pinned_from_launcher()
        expect(window).to_be_visible(timeout=15000)
        expect(entry).to_be_visible(timeout=15000)
        window.locator('[data-window-control="menu"]').click()
        expect(page.locator(".window-menu")).to_be_visible(timeout=5000)
        page.locator('.window-menu [data-menu-row="close"]').click()
        expect(_shown_windows(page)).to_have_count(0)
        expect(_taskbar_entry(page, pinned["id"])).to_have_count(0)
        _reopen_pinned_from_launcher()
        expect(entry).to_be_visible(timeout=15000)
        _open_entry_menu(page, entry).locator('[data-menu-row="close"]').click()
        expect(_shown_windows(page)).to_have_count(0)
        expect(_taskbar_entry(page, pinned["id"])).to_have_count(0)
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]
        _reopen_pinned_from_launcher()
        expect(window).to_be_visible(timeout=15000)

        # The close chord closes the pinned window for this client too; the launcher brings it back.
        page.evaluate("() => window.postMessage({ type: 'minds:close-active-tab' }, '*')")
        expect(_taskbar_entry(page, pinned["id"])).to_have_count(0, timeout=15000)
        _assert_no_further_window(page, server, [pinned["id"]])
        _reopen_pinned_from_launcher()
        expect(window).to_be_visible(timeout=15000)

        # An agent's close is refused with the fix, and the window stays.
        payload = json.dumps(
            {"op": "close", "args": {"window": pinned["id"], "client": client_id}, "requester": None}
        ).encode()
        request = urllib.request.Request(
            f"{server.base_url}/api/layout/broadcast",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=5)
        assert refused.value.code == 400
        assert "minimize" in refused.value.read().decode()
        assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]

        # A new desktop is born with its own pinned window, and an open at the home path finds it.
        _open_overview(page).locator("[data-overview-new-desktop]").click()
        wait_for(
            lambda: len(_desktops(server.base_url)) == 2,
            timeout=10.0,
            poll_interval=0.1,
            error_message="no second desktop was created",
        )
        (created,) = [desktop for desktop in _desktops(server.base_url) if desktop["id"] != _HOME_DESKTOP_ID]
        born = _pinned_window(server.base_url, created["id"])
        assert born["id"] != pinned["id"]
        expect(_taskbar_entry(page, born["id"])).to_have_attribute("data-pinned", "true", timeout=15000)
        answer = _broadcast_op(
            server.base_url,
            "open",
            {"app": _PINNED_APP_NAME, "path": _PINNED_HOME_PATH, "client": client_id, "desktop": created["id"]},
        )
        assert answer["window_id"] == born["id"]
        _assert_no_further_window(page, server, [pinned["id"]])
        assert [window["id"] for window in _windows(server.base_url, created["id"])] == [born["id"]]


@pytest.mark.timeout(90, func_only=False)
def test_a_pinned_window_first_shows_centred_at_its_largest_size_on_a_large_screen(tmp_path: Path, page: Page) -> None:
    """On a screen with room to spare, the first show of the pinned window for a client (an agent's ``show`` of a
    chat, as a new workspace's welcome chat is shown) lands centred over the backdrop at 1400 by 1000 pixels, not
    at most of the backdrop."""
    page.set_viewport_size({"width": 2400, "height": 1500})
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
        _wait_for_reported_backdrop(server, client_id)

        _broadcast_op(
            server.base_url, "show", {"app": _PINNED_APP_NAME, "path": "/?chat=welcome", "client": client_id}
        )
        window = _window(page, pinned["id"])
        expect(window).to_be_visible(timeout=15000)
        shown = _box(window)
        _assert_close(shown["width"], 1400, "pinned window width")
        _assert_close(shown["height"], 1000, "pinned window height")
        _assert_close(_center(shown)[0], _center(backdrop)[0], "pinned window centre x")
        _assert_close(_center(shown)[1], _center(backdrop)[1], "pinned window centre y")


# Flaky: failed once in CI on a navigate the page never followed (the window showed no "Stub /?doc=1"), and
# passes locally; likely the same shell navigation race as the chat app's send-picker test (livePages.ts follow()).
@pytest.mark.flaky
@pytest.mark.timeout(90, func_only=False)
def test_an_independent_pinned_window_keeps_a_path_per_client_and_an_agent_navigates_one_client(
    tmp_path: Path, page: Page
) -> None:
    """Two clients restore the same independent pinned window: each page moves on its own and reports its own
    path, the shared record keeps the home path, neither client follows the other, and an agent's ``navigate``
    for one client moves that client's page alone."""
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        assert pinned["scope"] == "independent"
        with _second_client(page, server) as other_page:
            client_id = _client_id(page)
            other_client_id = _client_id(other_page)
            for client_page, this_client_id in ((page, client_id), (other_page, other_client_id)):
                _taskbar_entry(client_page, pinned["id"]).click()
                expect(_window(client_page, pinned["id"])).to_be_visible(timeout=15000)
                # Wait for the restore to be durable server-side before navigating. The taskbar click shows the
                # window optimistically, but a concurrent layout refetch can re-apply the pre-restore (minimized)
                # placement and drop the window from the DOM, so the later .window-title assertion finds nothing.
                _wait_for_stored_placement(
                    server,
                    this_client_id,
                    pinned["id"],
                    lambda placement: not placement["is_minimized"],
                    "the pinned-window restore",
                )
            frame = _page_frame(page, pinned["id"])
            other_frame = _page_frame(other_page, pinned["id"])

            frame.evaluate("() => window.__navigateTo('/?doc=1')")
            other_frame.evaluate("() => window.__navigateTo('/?doc=2')")
            wait_for(
                lambda: (
                    _own_window_path(server.base_url, client_id, pinned["id"]) == "/?doc=1"
                    and _own_window_path(server.base_url, other_client_id, pinned["id"]) == "/?doc=2"
                ),
                timeout=15.0,
                poll_interval=0.1,
                error_message="the two clients' own paths never reached their window path files",
            )
            page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
            assert _pinned_window(server.base_url)["path"] == _PINNED_HOME_PATH
            assert _pinned_window(server.base_url)["title"] == ""
            expect(frame.locator("#where")).to_have_text("/?doc=1")
            expect(other_frame.locator("#where")).to_have_text("/?doc=2")
            assert frame.evaluate("() => window.__navigations") == []
            assert other_frame.evaluate("() => window.__navigations") == []
            expect(_window(page, pinned["id"]).locator(".window-title")).to_have_text("Stub /?doc=1", timeout=15000)
            expect(_window(other_page, pinned["id"]).locator(".window-title")).to_have_text("Stub /?doc=2")
            expect(_taskbar_entry(page, pinned["id"])).to_contain_text("Stub /?doc=1")

            answer = _broadcast_op(
                server.base_url, "navigate", {"window": pinned["id"], "path": "/?doc=3", "client": client_id}
            )
            assert answer["layout"]["window_paths"][pinned["id"]]["path"] == "/?doc=3"
            expect(frame.locator("#where")).to_have_text("/?doc=3", timeout=15000)
            assert frame.evaluate("() => window.__navigations") == ["/?doc=3"]
            page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
            expect(other_frame.locator("#where")).to_have_text("/?doc=2")
            assert other_frame.evaluate("() => window.__navigations") == []
            assert _pinned_window(server.base_url)["path"] == _PINNED_HOME_PATH

            # A reload of the first client lands its page at its own path again.
            page.reload()
            expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
            assert _page_frame(page, pinned["id"]).url == f"{server.pinned_url}/?doc=3"


def _client_entries(base_url: str, client_id: str) -> dict[str, Any]:
    (record,) = [client for client in _get_json(f"{base_url}/api/clients")["clients"] if client["id"] == client_id]
    return record["entries"]


def _wait_for_client_entry(
    base_url: str, client_id: str, is_expected: Callable[[dict[str, Any]], bool], what: str
) -> dict[str, Any]:
    """Poll the client's presentation of the pinned entry until ``is_expected`` holds of it, answering it."""
    wait_for(
        lambda: is_expected(_client_entries(base_url, client_id).get(_PINNED_APP_NAME, {})),
        timeout=10.0,
        poll_interval=0.1,
        error_message=what,
    )
    return _client_entries(base_url, client_id)[_PINNED_APP_NAME]


@pytest.mark.timeout(90, func_only=False)
def test_a_floating_entry_toggles_its_window_drags_to_a_position_that_survives_a_reload_and_returns_to_the_bar(
    tmp_path: Path, page: Page
) -> None:
    """A pin whose default mode is floating draws its creature above the windows beside the window's own bar entry
    (which stays whatever the mode): a click restores the window and another minimizes it, a drag moves the
    creature and writes the position once to the client record so a reload puts it back, and its menu moves it
    into the taskbar (and out again)."""
    with _running_e2e_server(tmp_path, pin=("plain", "linked", "floating")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        entry = _pinned_entry(page)
        expect(entry).to_be_visible(timeout=15000)
        expect(entry).to_have_attribute("data-entry-mode", "floating")
        expect(entry).to_have_attribute("data-entry-style", "plain")
        # The floating creature does not take the window's entry out of the bar.
        expect(_taskbar_entry(page, pinned["id"])).to_be_visible()
        expect(_taskbar_entry(page, pinned["id"])).to_have_attribute("data-entry-mode", "bar")
        expect(page.locator("[data-floating-entries]")).to_have_count(1)

        entry.click()
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        expect(entry).to_have_attribute("aria-pressed", "true")
        entry.click()
        expect(_shown_windows(page)).to_have_count(0)
        expect(entry).to_have_attribute("data-minimized", "true")

        backdrop = _box(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]'))
        before = _resting_box(page, entry)
        # The default corner: bottom right of the backdrop, inset by the theme's tokens.
        _assert_close(before["x"] + before["width"], backdrop["x"] + backdrop["width"] - 16, "default x")
        _assert_close(before["y"] + before["height"], backdrop["y"] + backdrop["height"] - 12, "default y")
        _drag(page, _center(before), (_center(before)[0] - 300, _center(before)[1] - 200))
        moved = _resting_box(page, entry)
        _assert_close(moved["x"], before["x"] - 300, "dragged x")
        _assert_close(moved["y"], before["y"] - 200, "dragged y")
        stored = _wait_for_client_entry(
            server.base_url,
            client_id,
            lambda entry: entry.get("position") is not None,
            "the drag never wrote the position",
        )
        assert stored["mode"] == "floating"
        assert stored["style"] == "plain"
        _assert_close(stored["position"]["x"] * backdrop["width"], moved["x"] - backdrop["x"], "stored x")
        _assert_close(stored["position"]["y"] * backdrop["height"], moved["y"] - backdrop["y"], "stored y")
        # The drag fired no click: the window stayed minimized.
        expect(_shown_windows(page)).to_have_count(0)

        page.reload()
        expect(_pinned_entry(page)).to_be_visible(timeout=15000)
        _assert_same_box(_resting_box(page, _pinned_entry(page)), moved, "after reload")

        menu = _open_entry_menu(page, _pinned_entry(page))
        expect(menu.locator('[data-menu-row="close"]')).to_have_count(1)
        menu.locator('[data-menu-row="move-to-taskbar"]').click()
        expect(_taskbar_entry(page, pinned["id"])).to_be_visible(timeout=10000)
        expect(_taskbar_entry(page, pinned["id"])).to_have_attribute("data-entry-mode", "bar")
        expect(page.locator("[data-floating-entries] [data-pinned-entry]")).to_have_count(0)
        _wait_for_client_entry(
            server.base_url,
            client_id,
            lambda entry: entry.get("mode") == "bar",
            "the mode never reached the client record",
        )
        _open_entry_menu(page, _taskbar_entry(page, pinned["id"])).locator('[data-menu-row="float"]').click()
        expect(page.locator("[data-floating-entries] [data-pinned-entry]")).to_have_count(1, timeout=10000)
        # The position it was dragged to is kept across the trip through the bar.
        _assert_same_box(_resting_box(page, _pinned_entry(page)), moved, "back afloat")

        # Closing the pinned window takes its entry out of this client's bar (the window itself is only
        # minimized); the floating creature stays, and a click on it shows the window and lists the entry back.
        _open_entry_menu(page, _pinned_entry(page)).locator('[data-menu-row="close"]').click()
        expect(_taskbar_entry(page, pinned["id"])).to_have_count(0)
        _wait_for_client_entry(
            server.base_url,
            client_id,
            lambda entry: entry.get("is_window_shown") is False,
            "the close never reached the client record",
        )
        _pinned_entry(page).click()
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        expect(_taskbar_entry(page, pinned["id"])).to_be_visible(timeout=10000)


def _avatar_image_source(entry: Locator) -> str:
    return str(entry.locator("img").get_attribute("src"))


def _write_agent_events(path: Path, state: str) -> None:
    """One ``AGENT_STATE`` line stamped now, for an agent in ``state``, beside the services agent (always running)."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f000Z")
    lines = [
        {
            "timestamp": now,
            "type": "AGENT_STATE",
            "agent": {"id": "services", "state": "RUNNING", "labels": {"is_primary": "true"}},
        },
        {"timestamp": now, "type": "AGENT_STATE", "agent": {"id": "worker", "state": state, "labels": {}}},
    ]
    with path.open("a") as stream:
        stream.writelines(json.dumps(line) + "\n" for line in lines)


@pytest.mark.timeout(90, func_only=False)
def test_the_avatar_wears_the_mood_of_the_agents_file_and_the_chooser_changes_every_window(
    tmp_path: Path, page: Page
) -> None:
    """An ``avatar`` pin's floating creature draws the workspace's design wearing the mood the agents event file
    folds to (stale and idle until the file exists, working once an agent runs), "Change avatar..." opens the
    chooser, choosing a design changes every open window, and "Design your own..." drafts the design prompt into
    this client's pinned window, which declares a launch path that takes a draft, rather than opening a chat."""
    with _running_e2e_server(tmp_path, pin=("avatar", "independent", "floating")) as server:
        # A new workspace: the bootstrap marked it on its first boot, so the onboarding checklist may come up by
        # itself.
        server.state_dir.mkdir(parents=True, exist_ok=True)
        (server.state_dir / OFFER_TOUR_FILENAME).touch()
        _land(page, server, _CHECKLIST_AT_ONCE_QUERY)
        entry = _pinned_entry(page)
        expect(entry).to_be_visible(timeout=15000)
        expect(entry).to_have_attribute("data-entry-style", "avatar")
        expect(entry).to_have_attribute("data-mood", "idle")
        expect(entry).to_have_attribute("data-stale", "true")
        # The default design is the character, which the page draws itself rather than loading as an image.
        expect(entry.locator("[data-character-body]")).to_have_count(1)
        expect(entry.locator("img")).to_have_count(0)

        _write_agent_events(server.agent_events_path, "RUNNING")
        expect(entry).to_have_attribute("data-mood", "working", timeout=15000)
        expect(entry).to_have_attribute("data-stale", "false")
        # The agent's first stretch of work has the shell put the onboarding checklist up, not start the tour. No app
        # here registers the checklist's message, so the workspace only records that it was put up, and no page here
        # speaks of a first conversation, so the shell first waits out the time it gives one to.
        wait_for(
            lambda: _get_json(f"{server.base_url}/api/tour")["is_checklist_offered"] is True,
            timeout=25.0,
            poll_interval=0.1,
            error_message="the shell never recorded that it put the checklist up",
        )
        expect(page.locator("[data-tour-card]")).to_have_count(0)
        assert _get_json(f"{server.base_url}/api/tour")["is_seen"] is False
        _write_agent_events(server.agent_events_path, "STOPPED")
        expect(entry).to_have_attribute("data-mood", "idle", timeout=15000)

        with _second_client(page, server) as other:
            other_entry = _pinned_entry(other)
            expect(other_entry).to_be_visible(timeout=15000)
            # The pinned window is shown first, so the draft below has a live page to move rather than a page to
            # create at the answered path: the case a user with the chat open is in.
            entry.click()
            expect(_window(page, _pinned_window(server.base_url)["id"])).to_be_visible(timeout=15000)
            _open_entry_menu(page, entry).locator('[data-menu-row="change-avatar"]').click()
            chooser = page.locator("[data-avatar-chooser]")
            expect(chooser).to_be_visible(timeout=5000)
            expect(chooser.locator('[data-avatar-design="imbue-character"]')).to_have_attribute("aria-pressed", "true")
            chooser.locator('[data-avatar-design="jelly-cat"]').click()
            expect(chooser.locator('[data-avatar-design="jelly-cat"]')).to_have_attribute(
                "aria-pressed", "true", timeout=10000
            )
            assert _get_json(f"{server.base_url}/api/avatars")["selected"] == "jelly-cat"
            wait_for(
                lambda: (
                    _avatar_image_source(entry).endswith("/api/avatars/jelly-cat/image.svg?mood=idle")
                    and _avatar_image_source(other_entry).endswith("/api/avatars/jelly-cat/image.svg?mood=idle")
                ),
                timeout=10.0,
                poll_interval=0.1,
                error_message="the windows never drew the chosen design",
            )
            # "Design your own..." drafts into this client's pinned window rather than opening a chat: the app's
            # draft launch path is posted the prompt with no ``window_path`` (the text is not about the page the
            # window shows, so it goes to the main chat), the window is pointed at the page it answers and shown,
            # and no window is opened.
            chooser.locator(".avatar-design-own").click()
            expect(chooser).to_have_count(0)
            pinned_id = _pinned_window(server.base_url)["id"]
            client_id = _client_id(page)
            drafted_prefix = _launched_page_path(_PINNED_DRAFT_LAUNCH_ID, {}) + f"&{_PINNED_TEXT_PARAM}="

            def _drafted_path() -> str:
                return _own_window_path(server.base_url, client_id, pinned_id) or ""

            wait_for(
                lambda: _drafted_path().startswith(drafted_prefix),
                timeout=10.0,
                poll_interval=0.1,
                error_message="this client's view of the pinned window was never pointed at the draft's page",
            )
            drafted = _drafted_path()
            (draft,) = urllib.parse.parse_qs(urllib.parse.urlsplit(drafted).query)[_PINNED_TEXT_PARAM]
            assert "design my own desktop avatar" in draft
            (posted,) = _posted_launches(server.pinned_url)
            assert posted["path"] == f"/{_PINNED_DRAFT_LAUNCH_ID}"
            assert posted["body"] == {
                _PINNED_TEXT_PARAM: draft,
                "client_id": client_id,
                "desktop_id": _HOME_DESKTOP_ID,
            }
            expect(_window(page, pinned_id)).to_be_visible(timeout=15000)
            # The page itself is moved there (the following step, as for an agent's navigate), and only here: the
            # shared record keeps the home path, the other client's view is untouched, and no window is opened.
            wait_for(
                lambda: drafted in _page_frame(page, pinned_id).evaluate("() => window.__navigations"),
                timeout=10.0,
                poll_interval=0.1,
                error_message="the pinned window's page was never navigated to the draft's page",
            )
            assert _pinned_window(server.base_url)["path"] == _PINNED_HOME_PATH
            assert [window["app"] for window in _windows(server.base_url)] == [_PINNED_APP_NAME]
            # The page takes the draft and reports its selection alone, as the chat root does; a second identical
            # draft must reach it again rather than being mistaken for a stale snapshot of the path it left.
            _page_frame(page, pinned_id).evaluate("() => window.__navigateTo('/?doc=1')")
            wait_for(
                lambda: _drafted_path() == "/?doc=1",
                timeout=10.0,
                poll_interval=0.1,
                error_message="the page's own report never replaced the draft's page path",
            )
            _open_entry_menu(page, entry).locator('[data-menu-row="change-avatar"]').click()
            expect(chooser).to_be_visible(timeout=5000)
            chooser.locator(".avatar-design-own").click()
            wait_for(
                lambda: _page_frame(page, pinned_id).evaluate("() => window.__navigations").count(drafted) == 2,
                timeout=10.0,
                poll_interval=0.1,
                error_message="the second draft never reached the page",
            )


# A phone-shaped browser context, inlined so the emulated UA is pinned rather than drifting with the Playwright
# version. The shell reads the phone layout off the viewport's size and touch off the coarse pointer.
_MOBILE_CONTEXT_ARGS: dict[str, Any] = {
    "user_agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
    "viewport": {"width": 393, "height": 852},
    "device_scale_factor": 2.625,
    "is_mobile": True,
    "has_touch": True,
}


@contextlib.contextmanager
def _phone_client(
    page: Page, server: E2EServer, viewport: dict[str, int] | None = None
) -> Generator[Page, None, None]:
    """A phone of its own (a second browser context, so its own client id), landed in the phone layout."""
    context = _second_context(
        page, **{**_MOBILE_CONTEXT_ARGS, "viewport": viewport or _MOBILE_CONTEXT_ARGS["viewport"]}
    )
    try:
        phone = context.new_page()
        phone.goto(f"{server.base_url}/")
        expect(phone.locator("[data-phone-bar]")).to_be_visible(timeout=15000)
        yield phone
    finally:
        context.close()


def _phone_pill(phone: Page) -> Locator:
    return phone.locator("[data-phone-pill]")


def _phone_shows(phone: Page, window_id: str) -> None:
    """Wait until the phone shows the window: the pill names it and its page is laid over the page host."""
    expect(_phone_pill(phone)).to_have_attribute("data-phone-pill", window_id, timeout=15000)
    expect(phone.locator(f'iframe[data-live-page="{window_id}"]')).to_be_visible(timeout=15000)


def _phone_sheet_rows(phone: Page) -> list[str]:
    """The windows sheet's rows, in order, by window id."""
    return [row.get_attribute("data-phone-window-row") or "" for row in phone.locator("[data-phone-window-row]").all()]


def _long_press(target: Locator) -> None:
    """A touch press held still past the long-press time."""
    target.dispatch_event(
        "pointerdown", {"pointerType": "touch", "button": 0, "buttons": 1, "pointerId": 7, "bubbles": True}
    )


def _shown_history(base_url: str, client_id: str) -> list[str]:
    (client,) = [client for client in _get_json(f"{base_url}/api/clients")["clients"] if client["id"] == client_id]
    return list(client["shown_history"])


def _resize_and_settle(page: Page, width: int, height: int) -> None:
    """Resize the page and wait until the shell has drawn for the new size. The size shows before the page's resize
    event, so a check that nothing changed would otherwise pass on what the last size left."""
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_function(f"() => window.innerWidth === {width} && window.innerHeight === {height}")
    # The next frame dispatches the resize and the media queries' changes ahead of its callbacks, and a redraw they
    # asked for lands within two frames.
    page.evaluate("() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")


@pytest.mark.timeout(120, func_only=False)
def test_only_a_phone_sized_viewport_gets_the_phone_layout(e2e_server: E2EServer, page: Page) -> None:
    """Phones either way round get the phone layout; a tablet, the Studio's smallest window, and a desktop window
    that is short but wide keep the desktop. The layout follows the viewport live, without a reload."""
    _land(page, e2e_server)
    # Each size flips the layout, so every assertion waits for the media query's change rather than passing on the
    # state the previous size left.
    sizes_and_phone = [
        ((393, 852), True),
        ((800, 562), False),
        ((852, 393), True),
        ((1255, 561), False),
        ((440, 956), True),
        ((1200, 480), False),
        ((956, 440), True),
        ((744, 1133), False),
    ]
    for (width, height), is_phone in sizes_and_phone:
        page.set_viewport_size({"width": width, "height": height})
        if is_phone:
            expect(page.locator("html"), f"{width}x{height}").to_have_attribute("data-phone", "")
        else:
            expect(page.locator("html"), f"{width}x{height}").not_to_have_attribute("data-phone", "")


@pytest.mark.timeout(120, func_only=False)
def test_a_soft_keyboard_on_a_desktop_sized_touchscreen_keeps_the_desktop_and_its_pages(
    e2e_server: E2EServer, page: Page
) -> None:
    """An unfolded foldable in desktop-site mode: a touchscreen just under the phone's long side wide, whose browser
    shrinks the page for the soft keyboard to under the phone's short side tall. The keyboard keeps the desktop and
    the open window's page (the phone layout would unmount it, dropping the focus that raised the keyboard), and so
    does its going away; turning the page phone-sized still makes it the phone."""
    with _second_client(page, e2e_server, viewport={"width": 980, "height": 816}, has_touch=True) as tablet:
        expect(tablet.locator("html")).to_have_attribute("data-touch", "")
        # A touchscreen opens a shortcut on one tap, so a double click would open two.
        tablet.locator(f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]').tap()
        expect(_shown_windows(tablet)).to_have_count(1, timeout=15000)
        window_id = _shown_windows(tablet).get_attribute("data-window-id")
        assert window_id is not None
        live_page = tablet.locator(f'iframe[data-live-page="{window_id}"]')
        expect(live_page).to_be_visible(timeout=15000)
        live_page.evaluate("(frame) => { frame.dataset.keptAcrossKeyboard = 'yes'; }")
        field = tablet.locator("[data-taskbar] [data-launcher-field] textarea")
        field.tap()
        expect(field).to_be_focused()

        _resize_and_settle(tablet, 980, 440)
        _resize_and_settle(tablet, 980, 816)
        _resize_and_settle(tablet, 980, 400)
        expect(tablet.locator("html")).not_to_have_attribute("data-phone", "")
        expect(tablet.locator("[data-phone-bar]")).to_have_count(0)
        expect(live_page).to_have_attribute("data-kept-across-keyboard", "yes")
        expect(field).to_be_focused()

        tablet.set_viewport_size({"width": 440, "height": 980})
        expect(tablet.locator("html")).to_have_attribute("data-phone", "")
        expect(tablet.locator("[data-phone-bar]")).to_be_visible(timeout=15000)


@pytest.mark.timeout(120, func_only=False)
@pytest.mark.parametrize("viewport", [{"width": 393, "height": 852}, {"width": 852, "height": 393}])
def test_a_phone_in_either_orientation_lands_on_the_pinned_window(
    tmp_path: Path, page: Page, viewport: dict[str, int]
) -> None:
    """Upright or on its side, a phone gets the phone layout (the bar, no taskbar, no window chrome) and lands on the
    pinned window, its page filling the space above the bar and the pill wearing the avatar; a reload lands on what
    it showed last, home included."""
    with _running_e2e_server(tmp_path, pin=("avatar", "linked", "bar")) as server:
        pinned = _pinned_window(server.base_url)
        with _phone_client(page, server, viewport) as phone:
            expect(phone.locator("html")).to_have_attribute("data-phone", "")
            expect(phone.locator("[data-taskbar]")).to_have_count(0)
            expect(phone.locator("[data-window-id] .title-bar")).to_have_count(0)
            _phone_shows(phone, pinned["id"])
            expect(_phone_pill(phone).locator("[data-character-body]")).to_be_visible()
            host = _box(phone.locator("[data-phone-page-host]"))
            _assert_same_box(_box(phone.locator(f'iframe[data-live-page="{pinned["id"]}"]')), host, "phone page")
            bar = _box(phone.locator("[data-phone-bar]"))
            _assert_close(host["y"] + host["height"], bar["y"], "the page's foot against the bar")
            _assert_close(bar["y"] + bar["height"], viewport["height"], "the bar's foot against the screen's")

            phone.locator("[data-phone-home]").tap()
            expect(phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]')).to_be_visible()
            expect(phone.locator("[data-phone-home]")).to_be_disabled()
            wait_for(
                lambda: _shown_history(server.base_url, _client_id(phone))[-1:] == ["home"],
                timeout=10.0,
                poll_interval=0.1,
                error_message="the phone never recorded going home",
            )
            phone.reload()
            expect(phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]')).to_be_visible(timeout=15000)
            expect(_phone_pill(phone)).to_have_attribute("data-phone-pill", "home")


# A soft keyboard as iOS Safari and Android Chrome show one: the visual viewport loses height and keeps its width,
# the layout viewport stays. Null puts the real visual viewport back.
_SET_KEYBOARD_JS = """(heightPx) => {
  const viewport = window.visualViewport;
  if (heightPx === null) delete viewport.height;
  else Object.defineProperty(viewport, "height", { configurable: true, get: () => heightPx });
  viewport.dispatchEvent(new Event("resize"));
}"""


@pytest.mark.timeout(120, func_only=False)
def test_the_bar_steps_aside_for_a_soft_keyboard_on_a_touch_phone_only(tmp_path: Path, page: Page) -> None:
    """With an app's page focused, a keyboard over the bottom of a touch phone takes the bar away and the page
    reaches down to the keyboard; the bar comes back when the keyboard goes. A phone-sized window under a mouse
    keeps its bar through the same viewports."""
    phone_size = _MOBILE_CONTEXT_ARGS["viewport"]
    keyboard_top = phone_size["height"] - 400
    with _running_e2e_server(tmp_path, pin=("avatar", "linked", "bar")) as server:
        pinned = _pinned_window(server.base_url)
        with _phone_client(page, server) as phone:
            _phone_shows(phone, pinned["id"])
            phone.locator(f'iframe[data-live-page="{pinned["id"]}"]').focus()

            phone.evaluate(_SET_KEYBOARD_JS, keyboard_top)
            expect(phone.locator("[data-phone-bar]")).to_have_count(0)
            host = _box(phone.locator("[data-phone-page-host]"))
            _assert_close(host["y"] + host["height"], keyboard_top, "the page's foot against the keyboard")

            phone.evaluate(_SET_KEYBOARD_JS, None)
            expect(phone.locator("[data-phone-bar]")).to_be_visible()
            bar = _box(phone.locator("[data-phone-bar]"))
            _assert_close(bar["y"] + bar["height"], phone_size["height"], "the bar's foot against the screen's")

        desktop = _second_context(page, viewport=phone_size)
        try:
            narrow = desktop.new_page()
            narrow.goto(f"{server.base_url}/")
            expect(narrow.locator("[data-phone-bar]")).to_be_visible(timeout=15000)
            _phone_shows(narrow, pinned["id"])
            narrow.locator(f'iframe[data-live-page="{pinned["id"]}"]').focus()
            narrow.evaluate(_SET_KEYBOARD_JS, keyboard_top)
            # The resize is handled by the time evaluate returns, and a redraw it asked for lands within two frames.
            narrow.evaluate("() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
            assert narrow.locator("[data-phone-bar]").is_visible()
        finally:
            desktop.close()


@pytest.mark.timeout(120, func_only=False)
def test_a_phone_and_a_laptop_share_the_windows_but_the_phone_moves_nothing(tmp_path: Path, page: Page) -> None:
    """A window the laptop opens is in the phone's windows sheet, and showing it on the phone writes no placement
    anywhere; a window the phone opens from the start sheet lands on the first desktop, shown on the phone and
    minimized on the laptop; and when the laptop closes the window the phone shows, the phone goes home.

    The stub opens a new window per launch here: with a focusing default shortcut it would be a one-window app,
    whose phone launch lands in the laptop's window instead."""
    with _running_e2e_server(tmp_path, stub_shortcut_mode="new") as e2e_server:
        _check_a_phone_and_a_laptop_share_the_windows(e2e_server, page)


def _check_a_phone_and_a_laptop_share_the_windows(e2e_server: E2EServer, page: Page) -> None:
    _land(page, e2e_server)
    laptop_window = _open_via_shortcut(page, e2e_server)
    laptop_client = _client_id(page)
    laptop_placements = _placements(e2e_server.base_url, laptop_client)
    with _phone_client(page, e2e_server) as phone:
        phone_client = _client_id(phone)
        _phone_pill(phone).tap()
        expect(phone.locator(f'[data-phone-window-row="{laptop_window}"]')).to_be_visible(timeout=15000)
        phone.locator(f'[data-phone-window-row="{laptop_window}"]').tap()
        _phone_shows(phone, laptop_window)
        expect(phone.locator('[data-phone-sheet="windows"]')).to_have_count(0)
        phone.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        assert _placements(e2e_server.base_url, laptop_client) == laptop_placements
        assert laptop_window not in _placements(e2e_server.base_url, phone_client)

        # This workspace has no chat app, so the bar's avatar has only the start sheet to open.
        phone.locator("[data-phone-chat]").tap()
        field = phone.locator("[data-phone-start-field]")
        expect(field).to_have_attribute("placeholder", "Open an app or send a message")
        expect(field).not_to_be_focused()
        field.fill(_STUB_LAUNCH_LABEL)
        field.press("Enter")
        (opened,) = [
            window["id"] for window in _wait_for_window_count(e2e_server.base_url, 2) if window["id"] != laptop_window
        ]
        _phone_shows(phone, opened)
        assert _placements(e2e_server.base_url, phone_client)[opened]["is_minimized"] is True
        expect(_taskbar_entry(page, opened)).to_have_attribute("data-minimized", "true", timeout=15000)
        assert opened not in _placements(e2e_server.base_url, laptop_client)

        _taskbar_entry(page, opened).click()
        expect(_window(page, opened)).to_be_visible(timeout=15000)
        _window(page, opened).locator('[data-window-control="close"]').click()
        expect(phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]')).to_be_visible(timeout=15000)
        expect(_phone_pill(phone)).to_have_attribute("data-phone-pill", "home")


@pytest.mark.timeout(120, func_only=False)
def test_the_phone_home_grid_and_windows_sheet(tmp_path: Path, page: Page) -> None:
    """A home tile shows the app's window when it has one and launches it when it has none; the windows sheet puts
    what the phone showed first and has no X on the pinned window; an X closes a window, and Close all, once
    confirmed, closes every window but the pinned one."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, pin=("avatar", "linked", "bar")) as server:
        pinned = _pinned_window(server.base_url)
        with _phone_client(page, server) as phone:
            phone.locator("[data-phone-home]").tap()
            phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]').tap()
            (docs,) = [
                window["id"] for window in _wait_for_window_count(server.base_url, 2) if not window["is_pinned"]
            ]
            _phone_shows(phone, docs)
            phone.locator("[data-phone-home]").tap()
            phone.locator(f'[data-phone-app="{_SECOND_APP_NAME}"]').tap()
            (notes,) = [
                window["id"]
                for window in _wait_for_window_count(server.base_url, 3)
                if not window["is_pinned"] and window["id"] != docs
            ]
            _phone_shows(phone, notes)
            # Docs has a window: its tile shows that window rather than opening another.
            phone.locator("[data-phone-home]").tap()
            phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]').tap()
            _phone_shows(phone, docs)
            assert len(_windows(server.base_url)) == 3
            expect(phone.locator("[data-phone-count]")).to_have_text("2")

            _phone_pill(phone).tap()
            expect(phone.locator('[data-phone-sheet="windows"]')).to_be_visible()
            assert _phone_sheet_rows(phone) == [docs, notes, pinned["id"]]
            expect(phone.locator(f'[data-phone-window-close="{pinned["id"]}"]')).to_have_count(0)
            phone.locator(f'[data-phone-window-close="{notes}"]').tap()
            _wait_for_window_count(server.base_url, 2)
            expect(phone.locator(f'[data-phone-window-row="{notes}"]')).to_have_count(0)
            # The sheet covers the bar; a tap on the scrim above it takes it down.
            phone.locator('[data-phone-sheet-scrim="windows"]').click(position={"x": 200, "y": 20})
            expect(phone.locator('[data-phone-sheet="windows"]')).to_have_count(0)

            phone.locator("[data-phone-home]").tap()
            phone.locator(f'[data-phone-app="{_SECOND_APP_NAME}"]').tap()
            _wait_for_window_count(server.base_url, 3)
            _phone_pill(phone).tap()
            browser_dialogs: list[str] = []

            def _dismiss(dialog: Any) -> None:
                browser_dialogs.append(dialog.message)
                dialog.dismiss()

            phone.on("dialog", _dismiss)
            phone.locator("[data-phone-close-all]").tap()
            question = phone.locator(".modal-card")
            expect(question).to_contain_text("Close 2 windows?")
            question.get_by_role("button", name="Close all").tap()
            _wait_for_window_count(server.base_url, 1)
            assert browser_dialogs == []
            assert [window["id"] for window in _windows(server.base_url)] == [pinned["id"]]


@pytest.mark.timeout(120, func_only=False)
def test_the_phone_pill_menu_start_sheet_message_and_a_refused_open(tmp_path: Path, page: Page) -> None:
    """A long press on the pill offers the shown window's menu without the desktop's placement verbs; the bar's chat
    control leaves the pinned window and brings it back; a message typed into the start sheet, opened from the
    windows sheet, goes to the pinned window's app and the phone shows that window; and an open the shell refuses
    says so in a toast rather than an alert."""
    with _running_e2e_server(tmp_path, pin=("avatar", "linked", "bar")) as server:
        pinned = _pinned_window(server.base_url)
        with _phone_client(page, server) as phone:
            _phone_shows(phone, pinned["id"])
            _long_press(_phone_pill(phone))
            menu = phone.locator(".phone-window-menu")
            expect(menu).to_be_visible(timeout=5000)
            expect(menu.locator('[data-menu-row="refresh"]')).to_have_count(1)
            for absent in ("minimize", "close", "size", "pop-out"):
                expect(menu.locator(f'[data-menu-row="{absent}"]')).to_have_count(0)
            phone.keyboard.press("Escape")

            chat = phone.locator("[data-phone-chat]")
            expect(chat).to_have_attribute("data-phone-chat", "shown")
            chat.tap()
            expect(_phone_pill(phone)).to_have_attribute("data-phone-pill", "home")
            expect(chat).to_have_attribute("data-phone-chat", "hidden")
            chat.tap()
            _phone_shows(phone, pinned["id"])

            # The start sheet opens from the windows sheet.
            phone.locator("[data-phone-home]").tap()
            _phone_pill(phone).tap()
            phone.locator("[data-phone-open-something]").tap()
            field = phone.locator("[data-phone-start-field]")
            field.fill("plan the trip")
            field.press("Enter")
            wait_for(
                lambda: any(
                    launch["body"].get(_PINNED_TEXT_PARAM) == "plan the trip"
                    for launch in _posted_launches(server.pinned_url)
                ),
                timeout=15.0,
                poll_interval=0.1,
                error_message="the message never reached the pinned app",
            )
            _phone_shows(phone, pinned["id"])

            phone.route(
                re.compile(r".*/api/desktops/[^/]+/launch$"),
                lambda route: route.fulfill(status=503, json={"detail": "the shell is restarting"}),
            )
            phone.locator("[data-phone-home]").tap()
            phone.locator(f'[data-phone-app="{_STUB_APP_NAME}"]').tap()
            expect(phone.locator("[data-toast]")).to_contain_text("the shell is restarting", timeout=10000)


def _report_chats_activity(base_url: str, statuses: list[str]) -> None:
    """Report one chat per status, as the chat app posts what every chat is doing."""
    chats = [
        {"chat_id": f"agent-{index}", "title": f"Chat {index}", "status": status, "kind": "agent"}
        for index, status in enumerate(statuses)
    ]
    request = _json_post_request(f"{base_url}/api/chats-activity", {"chats": chats})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 204


def _assert_on_the_avatars_top_right(dot: Locator, avatar: Locator) -> None:
    """The dot's centre is in the avatar box's top-right quarter, so the dot sits on the avatar's edge."""
    dot_box = dot.bounding_box()
    avatar_box = avatar.bounding_box()
    assert dot_box is not None and avatar_box is not None
    dot_x = dot_box["x"] + dot_box["width"] / 2
    dot_y = dot_box["y"] + dot_box["height"] / 2
    assert avatar_box["x"] + avatar_box["width"] / 2 < dot_x <= avatar_box["x"] + avatar_box["width"]
    assert avatar_box["y"] <= dot_y < avatar_box["y"] + avatar_box["height"] / 2


@pytest.mark.timeout(120, func_only=False)
def test_the_phone_chat_control_marks_a_chat_that_needs_you_or_failed(tmp_path: Path, page: Page) -> None:
    """The bar's chat control carries a dot on the avatar while a chat waits on the user (outranking one that stopped
    on an error), or while one stopped on an error, and its label says which; the dot stays on the avatar with the
    chat on screen and off it, and goes when no chat needs the user."""
    with _running_e2e_server(tmp_path, pin=("avatar", "linked", "bar")) as server:
        pinned = _pinned_window(server.base_url)
        with _phone_client(page, server) as phone:
            _phone_shows(phone, pinned["id"])
            chat = phone.locator("[data-phone-chat]")
            dot = chat.locator("[data-phone-chat-alert]")
            expect(dot).to_have_count(0)

            _report_chats_activity(server.base_url, ["error", "attention", "working"])
            expect(dot).to_have_attribute("data-phone-chat-alert", "needs-you", timeout=10000)
            expect(chat).to_have_attribute("aria-label", f"Leave {_PINNED_APP_DISPLAY_NAME}: the agent needs you")
            _assert_on_the_avatars_top_right(dot, chat.locator(".phone-chat-icon"))
            chat.tap()
            expect(_phone_pill(phone)).to_have_attribute("data-phone-pill", "home")
            expect(dot).to_have_attribute("data-phone-chat-alert", "needs-you")
            _assert_on_the_avatars_top_right(dot, chat.locator(".phone-chat-icon"))
            expect(chat).to_have_attribute("aria-label", f"Show {_PINNED_APP_DISPLAY_NAME}: the agent needs you")

            _report_chats_activity(server.base_url, ["error", "idle"])
            expect(dot).to_have_attribute("data-phone-chat-alert", "error", timeout=10000)
            expect(chat).to_have_attribute("aria-label", f"Show {_PINNED_APP_DISPLAY_NAME}: a chat hit an error")

            _report_chats_activity(server.base_url, ["working", "idle", "stopped"])
            expect(dot).to_have_count(0, timeout=10000)
            expect(chat).to_have_attribute("aria-label", f"Show {_PINNED_APP_DISPLAY_NAME}")


def _visiting_client(
    page: Page, e2e_server: E2EServer, user_id: str, email_local_part: str, desktop_id: str
) -> contextlib.AbstractContextManager[Page]:
    """A second client whose every request carries a visitor's identity, landed on the visitor's own desktop
    rather than on Home (the shell makes one for a first-time visitor, named after their email here: the e2e
    shell can reach no connector for a profile)."""
    visitor = RequestIdentity(owner=False, user_id=user_id, email=f"{email_local_part}@example.com")
    return _second_client(page, e2e_server, desktop_id, extra_http_headers=identity_headers(visitor))


@pytest.mark.timeout(90, func_only=False)
def test_a_visiting_user_lands_on_a_desktop_of_their_own_seeded_from_home(e2e_server: E2EServer, page: Page) -> None:
    """A signed-in visitor's first page load gets a desktop named after them, holding a window at each of Home's
    windows, and leaves Home as it was; a second client of theirs lands there too; and when that desktop is deleted,
    their next load seeds another and says so."""
    _land(page, e2e_server)
    home_window = _open_via_shortcut(page, e2e_server)
    expect(_window(page, home_window)).to_be_visible(timeout=15000)

    with _visiting_client(page, e2e_server, "user-alice", "alice", "alice") as visitor:
        desktops = _get_json(f"{e2e_server.base_url}/api/desktops")["desktops"]
        (alice,) = [desktop for desktop in desktops if desktop["id"] == "alice"]
        assert alice["name"] == "alice"
        (copied,) = alice["windows"]
        assert copied["id"] != home_window and copied["app"] == _STUB_APP_NAME
        # The copy is hers to arrange: it starts minimized in her taskbar, and Home's window is untouched.
        expect(_taskbar_entry(visitor, copied["id"])).to_be_visible(timeout=15000)
        assert [window["id"] for window in _windows(e2e_server.base_url)] == [home_window]
        # Hers alone (the multiplayer spec, section 8.1): she is not in the roster here (no grants), so the owner's
        # overview lists it as left behind rather than among the owner's own, and her overview lists it alone.
        assert alice["owner"] == "user:user-alice"
        owner_overview = _open_overview(page)
        expect(owner_overview.locator('[data-overview-left-behind] [data-overview-desktop="alice"]')).to_be_visible(
            timeout=15000
        )
        expect(owner_overview.locator('[data-overview-desktop-slot="alice"]')).not_to_have_attribute(
            "draggable", "true"
        )
        page.keyboard.press("Escape")
        visitor_overview = _open_overview(visitor)
        assert [
            thumbnail.get_attribute("data-overview-desktop")
            for thumbnail in visitor_overview.locator("[data-overview-desktop]").all()
        ] == ["alice"]
        visitor.keyboard.press("Escape")
        expect(visitor.locator("[data-replaced-desktop-notice]")).to_have_count(0)

        with _visiting_client(page, e2e_server, "user-alice", "alice", "alice"):
            pass
        assert [desktop["id"] for desktop in _get_json(f"{e2e_server.base_url}/api/desktops")["desktops"]] == [
            _HOME_DESKTOP_ID,
            "alice",
        ]

        _post_json(f"{e2e_server.base_url}/api/desktops/alice/delete", {})
        visitor.reload()
        expect(visitor.locator('[data-replaced-desktop-notice="alice"]')).to_be_visible(timeout=15000)
        expect(visitor.locator('[data-desktop-id="alice"]')).to_be_visible()
        visitor.locator(".replaced-desktop-dismiss").click()
        expect(visitor.locator("[data-replaced-desktop-notice]")).to_have_count(0)


@pytest.mark.timeout(90, func_only=False)
def test_switching_accounts_in_one_browser_lands_each_person_where_they_left_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """One browser keeps one id whoever is signed in. The owner loads the shell, a visitor signs in there and loads
    it, and the owner signs back in: each lands on a desktop of their own, the owner is not left viewing the
    visitor's, and the visitor coming back finds the window she had shown still shown."""
    alice = identity_headers(RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com"))
    # She is granted the workspace, so the owner's page knows whose her desktop is and would show it as a viewed one.
    grants_path = e2e_server.repo_root / DEFAULT_SHARE_GRANTS_PATH
    grants_path.parent.mkdir(parents=True, exist_ok=True)
    (e2e_server.repo_root / DEFAULT_SHARE_ENV_PATH).write_text("SHARE_BROKER_URL=https://broker.example\n")
    grants_path.write_text('[workspace]\nusers = ["user-alice"]\n')
    _land(page, e2e_server)
    _open_via_shortcut(page, e2e_server)

    page.context.set_extra_http_headers(alice)
    _land(page, e2e_server, desktop_id="alice")
    (copied,) = _windows(e2e_server.base_url, "alice")
    _taskbar_entry(page, copied["id"]).click()
    expect(_window(page, copied["id"])).to_be_visible(timeout=15000)
    _wait_for_stored_placement(
        e2e_server,
        _client_id(page),
        copied["id"],
        lambda placement: not placement["is_minimized"],
        "alice's copied-window restore",
        desktop_id="alice",
    )

    page.context.set_extra_http_headers({})
    _land(page, e2e_server)
    expect(page.locator('[data-tray-widget="viewing"]')).to_have_count(0)
    expect(page.locator('[data-tray-widget="overview"]')).to_be_visible()

    page.context.set_extra_http_headers(alice)
    _land(page, e2e_server, desktop_id="alice")
    expect(_window(page, copied["id"])).to_be_visible(timeout=15000)
    expect(page.locator('[data-tray-widget="viewing"]')).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_a_page_the_shell_does_not_name_a_client_for_says_so_and_boots_once_it_does(
    e2e_server: E2EServer, page: Page
) -> None:
    """A page draws nothing until the shell says which client it is. While the shell answers neither its arrival
    nor its lookup the page says the workspace is not responding, and it boots as soon as the lookup answers."""
    browser_routes = re.compile(r".*/api/browsers/.*")
    page.route(browser_routes, lambda route: route.fulfill(status=503, json={"detail": "the shell is restarting"}))
    page.goto(f"{e2e_server.base_url}/")
    notice = page.locator("[data-boot-notice]")
    expect(notice).to_be_visible(timeout=15000)
    expect(page.locator("[data-desktop-id]")).to_have_count(0)

    page.unroute(browser_routes)
    expect(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible(timeout=40000)
    expect(notice).to_have_count(0)


def _css_rgb(hex_color: str) -> str:
    """A ``#rrggbb`` colour as a computed style spells it."""
    red, green, blue = (int(hex_color[index : index + 2], 16) for index in (1, 3, 5))
    return f"rgb({red}, {green}, {blue})"


# Flaky: a multi-client viewing race -- the owner reads alice's stored layout while the visitor's window
# restore is still landing there, so the viewed window can read as minimized and not render. The
# durable-restore wait below is the root-cause attempt; retried on offload like the sibling pinned-window test.
@pytest.mark.flaky
@pytest.mark.timeout(90, func_only=False)
def test_a_persons_card_lists_their_desktops_and_a_click_views_one_with_the_chrome_on(
    e2e_server: E2EServer, page: Page
) -> None:
    """With a visitor granted the workspace and arrived (so a desktop of theirs exists), the owner's card of them
    lists it (the multiplayer spec, section 6.3); a click switches the owner onto it with the viewing chrome on
    (section 8.3): the outline in the visitor's colour, the chip naming them and the desktop in place of the tray,
    and no overview button. The viewed desktop is read-only from the keyboard too: Tab reaches nothing on it, so
    Tab-and-Enter aimed at their window's Close changes nothing for them. On the visitor's own client their picture
    is ringed in their colour while the owner looks at their desktop. Stop viewing goes back to Home, and the ring
    goes with it."""
    grants_path = e2e_server.repo_root / DEFAULT_SHARE_GRANTS_PATH
    grants_path.parent.mkdir(parents=True, exist_ok=True)
    (e2e_server.repo_root / DEFAULT_SHARE_ENV_PATH).write_text("SHARE_BROKER_URL=https://broker.example\n")
    grants_path.write_text('[workspace]\nusers = ["user-alice"]\n')
    _land(page, e2e_server)
    # A window on Home before the visitor arrives, so their seeded desktop carries a copy for them to show.
    _open_via_shortcut(page, e2e_server)
    with _visiting_client(page, e2e_server, "user-alice", "alice", "alice") as visitor:
        (copied,) = _windows(e2e_server.base_url, "alice")
        _taskbar_entry(visitor, copied["id"]).click()
        expect(_window(visitor, copied["id"])).to_be_visible(timeout=15000)
        # Wait for the visitor's restore to be durable in alice's placements before the owner views the desktop:
        # the taskbar click shows the window optimistically for the visitor, but the owner reads alice's stored
        # layout, and if the restore has not landed there yet the owner sees the window as minimized and it never
        # renders (so viewed_window below finds nothing).
        _wait_for_stored_placement(
            e2e_server,
            _client_id(visitor),
            copied["id"],
            lambda placement: not placement["is_minimized"],
            "alice's copied-window restore",
            desktop_id="alice",
        )
        entry = page.locator('[data-tray-person="user:user-alice"]')
        expect(entry).to_be_visible(timeout=15000)
        entry.hover()
        card = page.locator(".tray-card-menu")
        expect(card).to_be_visible(timeout=5000)
        expect(card.locator('[data-menu-part="section"]')).to_contain_text("desktops")
        card.locator('[data-menu-row="desktop:alice"] button').click()
        _expect_on_desktop(page, "alice")
        expect(page.locator("[data-overview]")).to_have_count(0)
        expect(page.locator('[data-tray-widget="overview"]')).to_have_count(0)
        chip = page.locator('[data-tray-widget="viewing"]')
        expect(chip).to_be_visible(timeout=5000)
        expect(chip.locator("[data-viewing-owner]")).to_have_text("alice")
        expect(chip).to_have_attribute("data-viewing-desktop", "alice")
        outline = page.locator('[data-viewing-outline="alice"]')
        expect(outline).to_be_visible()
        participants = _get_json(f"{e2e_server.base_url}/api/roster")["participants"]
        (alice_entry,) = [participant for participant in participants if participant["key"] == "user:user-alice"]
        assert outline.evaluate("(el) => getComputedStyle(el).borderTopColor") == _css_rgb(alice_entry["color"])
        # Their window is shown as they have it, on an inert stage: focus never lands on it, so Enter, aimed at its
        # Close, closes nothing; and Tab never reaches it (nor anything else of the desktop) either. Enter goes
        # straight after the refused focus: a Tab cycle ends on whichever chrome control the launcher's rows put
        # there, and Enter on that one (Stop viewing, a launch) would end the viewing rather than test the stage.
        viewed_window = _window(page, copied["id"])
        expect(viewed_window).to_be_visible(timeout=15000)
        expect(page.locator(".desktop-stage[inert]")).to_have_count(1)
        close_control = viewed_window.locator('[data-window-control="close"]')
        close_control.focus()
        assert not page.evaluate("() => document.activeElement?.closest('.desktop-stage') !== null")
        page.keyboard.press("Enter")
        for _ in range(12):
            page.keyboard.press("Tab")
            assert not page.evaluate("() => document.activeElement?.closest('.desktop-stage') !== null"), (
                "Tab reached something on the viewed desktop"
            )
        assert [window["id"] for window in _windows(e2e_server.base_url, "alice")] == [copied["id"]]
        expect(_window(visitor, copied["id"])).to_be_visible()
        expect(viewed_window).to_be_visible()
        # The visitor's own client sees their picture ringed while the owner looks at their desktop.
        expect(visitor.locator('[data-tray-person="user:user-alice"][data-tray-ringed="true"]')).to_be_visible(
            timeout=15000
        )
        chip.locator("[data-stop-viewing]").click()
        _expect_on_desktop(page, _HOME_DESKTOP_ID)
        expect(page.locator('[data-tray-widget="viewing"]')).to_have_count(0)
        expect(page.locator('[data-tray-widget="overview"]')).to_be_visible()
        expect(visitor.locator('[data-tray-person="user:user-alice"][data-tray-ringed="true"]')).to_have_count(
            0, timeout=15000
        )


def _request_as(identity: RequestIdentity, url: str, payload: dict[str, Any] | None = None) -> Any:
    """A request a share gateway stamped as ``identity``'s: a GET, or a POST of ``payload`` when one is given."""
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **identity_headers(identity)},
        method="GET" if payload is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


@pytest.mark.timeout(120, func_only=False)
def test_a_persons_shortcuts_are_the_same_on_their_desktops_and_only_theirs_to_change(
    e2e_server: E2EServer, page: Page
) -> None:
    """Shortcuts are a person's (the per-person desktop icons plan). A visitor is shown the owner's until she changes
    hers, and taking hers off leaves the owner's alone; a second desktop of the owner's draws the owner's shortcuts
    with nothing copied to it; and the owner viewing the visitor's desktop sees her shortcuts, not their own, and
    follows her changes as she makes them."""
    grants_path = e2e_server.repo_root / DEFAULT_SHARE_GRANTS_PATH
    grants_path.parent.mkdir(parents=True, exist_ok=True)
    (e2e_server.repo_root / DEFAULT_SHARE_ENV_PATH).write_text("SHARE_BROKER_URL=https://broker.example\n")
    grants_path.write_text('[workspace]\nusers = ["user-alice"]\n')
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    own_shortcuts_url = f"{e2e_server.base_url}/api/shortcuts/me"
    shortcut_selector = f'[data-shortcut="{_STUB_SHORTCUT_KEY}"]'
    _land(page, e2e_server)
    owners = _own_shortcuts(e2e_server.base_url)
    # Landing waits for the shortcut on her new desktop: she is shown the owner's until she changes hers, and is
    # answered it under her own key.
    with _visiting_client(page, e2e_server, "user-alice", "alice", "alice") as visitor:
        assert _request_as(alice, own_shortcuts_url) == {"person": "user:user-alice", "shortcuts": owners}

        visitor.locator(shortcut_selector).click(button="right")
        visitor.locator('[data-menu-row="remove-from-desktop"]').click()
        expect(visitor.locator(shortcut_selector)).to_have_count(0, timeout=10000)
        wait_for(
            lambda: _request_as(alice, own_shortcuts_url)["shortcuts"] == [],
            timeout=10.0,
            poll_interval=0.1,
            error_message="the shortcut stayed in the visitor's list",
        )
        assert _own_shortcuts(e2e_server.base_url) == owners
        expect(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"] {shortcut_selector}')).to_be_visible()

        # A second desktop of the owner's holds nothing of its own and draws the same shortcuts.
        other = _create_desktop_shown_on(e2e_server, [page])
        _switch_to_desktop(page, other)
        expect(page.locator(f'[data-desktop-id="{other}"] {shortcut_selector}')).to_be_visible(timeout=15000)

        # Viewing her desktop draws her shortcuts: none, then the one she puts back, as she does.
        entry = page.locator('[data-tray-person="user:user-alice"]')
        expect(entry).to_be_visible(timeout=15000)
        entry.hover()
        page.locator('.tray-card-menu [data-menu-row="desktop:alice"] button').click()
        _expect_on_desktop(page, "alice")
        expect(page.locator('[data-tray-widget="viewing"]')).to_be_visible(timeout=5000)
        viewed_shortcut = page.locator(f'[data-desktop-id="alice"] {shortcut_selector}')
        expect(viewed_shortcut).to_have_count(0)
        put_back = {
            "target": {"kind": "launch", "app": _STUB_APP_NAME, "launch": _STUB_LAUNCH_ID},
            "mode": "new",
            "cell": {"column": 1, "row": 1},
        }
        assert _request_as(alice, own_shortcuts_url, put_back) == {
            "person": "user:user-alice",
            "shortcuts": [
                {**put_back, "app_display_name": _STUB_APP_DISPLAY_NAME, "launch_label": _STUB_LAUNCH_LABEL}
            ],
        }
        expect(viewed_shortcut).to_be_visible(timeout=15000)
        expect(visitor.locator(shortcut_selector)).to_be_visible(timeout=15000)
        assert _own_shortcuts(e2e_server.base_url) == owners


@pytest.mark.timeout(90, func_only=False)
def test_the_wallpaper_choosers_add_wallpaper_drafts_the_request_into_the_pinned_window(
    tmp_path: Path, page: Page
) -> None:
    """The wallpaper chooser's "Add wallpaper" tile, after the wallpapers, closes the chooser, opens a picker for one picture,
    and drafts the request into this client's pinned window, whose app declares a launch path that takes a draft;
    the desktop's wallpaper is left as it was."""
    with _running_e2e_server(tmp_path, pin=("avatar", "independent", "floating")) as server:
        _land(page, server)
        expect(_pinned_entry(page)).to_be_visible(timeout=15000)
        page.locator(".shortcut-grid").click(button="right", position={"x": 400, "y": 300})
        page.locator('[data-menu-row="change-wallpaper"]').click()
        chooser = page.locator(f'[data-wallpaper-chooser="{_HOME_DESKTOP_ID}"]')
        expect(chooser).to_be_visible(timeout=5000)
        with page.expect_file_chooser(timeout=5000) as picker:
            chooser.locator("[data-add-wallpaper]").click()
        assert picker.value.element.get_attribute("accept") == "image/*"
        assert not picker.value.is_multiple()
        expect(chooser).to_have_count(0)
        pinned_id = _pinned_window(server.base_url)["id"]
        client_id = _client_id(page)
        drafted_prefix = _launched_page_path(_PINNED_DRAFT_LAUNCH_ID, {}) + f"&{_PINNED_TEXT_PARAM}="

        def _drafted_path() -> str:
            return _own_window_path(server.base_url, client_id, pinned_id) or ""

        wait_for(
            lambda: _drafted_path().startswith(drafted_prefix),
            timeout=10.0,
            poll_interval=0.1,
            error_message="this client's view of the pinned window was never pointed at the draft's page",
        )
        (draft,) = urllib.parse.parse_qs(urllib.parse.urlsplit(_drafted_path()).query)[_PINNED_TEXT_PARAM]
        assert draft == "Add the attached picture to my wallpapers."
        assert _desktop(server.base_url)["wallpaper"] is None


@pytest.mark.timeout(90, func_only=False)
def test_the_wallpaper_choosers_generate_wallpaper_drafts_the_request_into_the_pinned_window(
    tmp_path: Path, page: Page
) -> None:
    """The wallpaper chooser's last tile, "Generate wallpaper", closes the chooser and drafts the request to make one,
    unfinished, into this client's pinned window for the user to say what it shows; no picker opens."""
    with _running_e2e_server(tmp_path, pin=("avatar", "independent", "floating")) as server:
        _land(page, server)
        expect(_pinned_entry(page)).to_be_visible(timeout=15000)
        page.locator(".shortcut-grid").click(button="right", position={"x": 400, "y": 300})
        page.locator('[data-menu-row="change-wallpaper"]').click()
        chooser = page.locator(f'[data-wallpaper-chooser="{_HOME_DESKTOP_ID}"]')
        expect(chooser).to_be_visible(timeout=5000)
        chooser.locator("[data-generate-wallpaper]").click()
        expect(chooser).to_have_count(0)
        expect(page.locator("[data-add-wallpaper-picker]")).to_have_count(0)
        pinned_id = _pinned_window(server.base_url)["id"]
        client_id = _client_id(page)
        drafted_prefix = _launched_page_path(_PINNED_DRAFT_LAUNCH_ID, {}) + f"&{_PINNED_TEXT_PARAM}="

        def _drafted_path() -> str:
            return _own_window_path(server.base_url, client_id, pinned_id) or ""

        wait_for(
            lambda: _drafted_path().startswith(drafted_prefix),
            timeout=10.0,
            poll_interval=0.1,
            error_message="this client's view of the pinned window was never pointed at the draft's page",
        )
        (draft,) = urllib.parse.parse_qs(urllib.parse.urlsplit(_drafted_path()).query)[_PINNED_TEXT_PARAM]
        assert draft == "Generate a wallpaper and add it to my wallpapers. Make it a picture of "
        assert _desktop(server.base_url)["wallpaper"] is None


def _flat_png(red: int, green: int, blue: int) -> bytes:
    """A 16 by 16 PNG of one colour."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes((red, green, blue)) * 16
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * 16))
        + chunk(b"IEND", b"")
    )


@pytest.mark.timeout(120, func_only=False)
def test_the_names_on_a_viewed_desktop_are_read_against_its_own_wallpaper(e2e_server: E2EServer, page: Page) -> None:
    """The names under the icons take their ink from the wallpaper they sit on. The owner's Home has a pale wallpaper
    and a visitor's desktop a dark one: on Home the names are dark, while the owner views the visitor's desktop they
    are light, as the visitor sees them, and they are dark again once the owner stops viewing."""
    grants_path = e2e_server.repo_root / DEFAULT_SHARE_GRANTS_PATH
    grants_path.parent.mkdir(parents=True, exist_ok=True)
    (e2e_server.repo_root / DEFAULT_SHARE_ENV_PATH).write_text("SHARE_BROKER_URL=https://broker.example\n")
    grants_path.write_text('[workspace]\nusers = ["user-alice"]\n')
    wallpaper_files = e2e_server.repo_root / DEFAULT_WALLPAPER_FILES_DIRECTORY
    wallpaper_files.mkdir(parents=True, exist_ok=True)
    (wallpaper_files / "paper.png").write_bytes(_flat_png(240, 236, 224))
    (wallpaper_files / "night.png").write_bytes(_flat_png(12, 14, 24))
    _land(page, e2e_server)
    _post_json(
        f"{e2e_server.base_url}/api/desktops/{_HOME_DESKTOP_ID}/wallpaper",
        {"wallpaper": {"kind": "file", "name": "paper"}},
    )
    root = page.locator("html")
    expect(root).to_have_attribute("data-wallpaper-ink", "dark", timeout=15000)
    with _visiting_client(page, e2e_server, "user-alice", "alice", "alice") as visitor:
        visitor.evaluate(
            """() => fetch("/api/desktops/alice/wallpaper", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ wallpaper: { kind: "file", name: "night" } }),
            }).then((response) => { if (!response.ok) throw new Error(String(response.status)); })"""
        )
        expect(visitor.locator("html")).to_have_attribute("data-wallpaper-ink", "light", timeout=15000)
        expect(root).to_have_attribute("data-wallpaper-ink", "dark")
        entry = page.locator('[data-tray-person="user:user-alice"]')
        expect(entry).to_be_visible(timeout=15000)
        entry.hover()
        card = page.locator(".tray-card-menu")
        expect(card).to_be_visible(timeout=5000)
        card.locator('[data-menu-row="desktop:alice"] button').click()
        _expect_on_desktop(page, "alice")
        expect(root).to_have_attribute("data-wallpaper-ink", "light", timeout=15000)
        page.locator('[data-tray-widget="viewing"] [data-stop-viewing]').click()
        _expect_on_desktop(page, _HOME_DESKTOP_ID)
        expect(root).to_have_attribute("data-wallpaper-ink", "dark", timeout=15000)


@pytest.mark.timeout(120, func_only=False)
def test_a_kept_rollback_point_raises_one_banner_naming_its_apps_and_everything_seems_good_clears_it(
    e2e_server: E2EServer, page: Page
) -> None:
    """The record an apply kept names the apps it touched; the shell carries one banner naming them all (a
    rollback takes them back together) and no window carries a notice of its own, "Everything seems good" runs
    the script's confirm, and the cleared record reaches every window through the watch, so the banner goes
    without a reload."""
    write_stub_update_self_script(e2e_server.repo_root)
    _land(page, e2e_server)
    window_id = _open_via_shortcut(page, e2e_server)
    frame = _page_frame(page, window_id)
    expect(page.locator(".update-notice-banner")).to_have_count(0)

    write_rollback_point(e2e_server.repo_root, apps=[_STUB_APP_NAME, "system_interface"], applied_at=time.time())

    banner = page.locator(".update-notice-banner")
    expect(banner).to_be_visible(timeout=15000)
    expect(banner).to_contain_text(f"{_STUB_APP_DISPLAY_NAME} and the workspace interface were updated a moment ago")
    expect(page.locator(".update-notice-rollback")).to_have_count(1)
    # The window of a touched app is still the same page: the notice's arrival reloaded nothing.
    assert frame.evaluate("() => window.__handshake") is not None
    expect(_window(page, window_id).locator(".update-notice-banner")).to_have_count(0)

    banner.locator(".update-notice-confirm").click()

    expect(page.locator(".update-notice-banner")).to_have_count(0, timeout=15000)
    assert _get_json(f"{e2e_server.base_url}/api/updates/pending") == {"notice": None}


# Past the grace a freshly torn-out pop-out gives the desktop's detach save before writing the detach itself
# (``SOLO_HEAL_GRACE_MS`` in DesktopStore.ts): long enough for a pop-out that was going to write it to have.
_PAST_SOLO_HEAL_GRACE_MS = 2000

# Records, in the page it is added to, every ``minds:detached-windows`` report and ``minds:pop-out-window`` ask the
# page's shell sends its embedder: a top-level page is its own parent, so it hears its own messages.
_RECORD_DETACHED_REPORTS_SCRIPT = """
window.__detachedReports = [];
window.__popOutAsks = [];
window.addEventListener("message", (event) => {
  if (event.data?.type === "minds:detached-windows") window.__detachedReports.push(event.data.windows);
  if (event.data?.type === "minds:pop-out-window") window.__popOutAsks.push(event.data.windowId);
});
"""


def _pop_out(page: Page, server: E2EServer, window_id: str, is_reopened: bool = False) -> Page:
    """A pulled-out window's own page as the chrome's desktop window loads it: a second page of ``page``'s browser
    context (so the same client) at ``/?solo=<window_id>``, marked reopened when asked, showing the window's page."""
    pop_out = page.context.new_page()
    pop_out.add_init_script(_RECORD_DETACHED_REPORTS_SCRIPT)
    query = f"?solo={window_id}" + ("&reopened=1" if is_reopened else "")
    pop_out.goto(f"{server.base_url}/{query}")
    _page_frame(pop_out, window_id)
    return pop_out


@pytest.mark.timeout(90, func_only=False)
def test_a_pop_out_is_reached_by_a_refresh_of_its_window_and_stays_a_pop_out_over_the_interface_reload(
    e2e_server: E2EServer, page: Page
) -> None:
    """A pulled-out window's own page registers with the shell under its client, so ``refresh <window>`` reloads
    it (and the main window's hidden copy of it), and it keeps ``?solo=`` in its URL, so the interface reload
    brings it back as the pop-out rather than as a whole desktop."""
    _land(page, e2e_server)
    client_id = _client_id(page)
    window_id = _broadcast_op(e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id})[
        "window_id"
    ]
    main_copy = _page_frame(page, window_id)
    pop_out = _pop_out(page, e2e_server, window_id)
    # No drag wrote the detach, so the fresh pop-out writes it itself once its grace is over.
    _wait_for_stored_placement(e2e_server, client_id, window_id, lambda placement: placement["is_detached"], "detach")
    expect(_window(page, window_id)).to_have_count(0, timeout=15000)

    pop_out_page = _page_frame(pop_out, window_id)
    for frame in (pop_out_page, main_copy):
        frame.evaluate("() => { window.__beforeRefresh = true; }")
    _broadcast_op(e2e_server.base_url, "refresh", {"window": window_id, "client": client_id})
    for frame in (pop_out_page, main_copy):
        frame.wait_for_function(
            "() => window.__beforeRefresh === undefined && window.__handshake !== undefined", timeout=15000
        )

    with pop_out.expect_navigation(timeout=15000):
        _broadcast_op(e2e_server.base_url, "reload_system_interface", {})
    assert urllib.parse.parse_qs(urllib.parse.urlparse(pop_out.url).query)["solo"] == [window_id]
    _page_frame(pop_out, window_id)
    expect(pop_out.locator("[data-taskbar]")).to_have_count(0)
    assert _stored_placements(e2e_server.state_dir, client_id)[window_id]["is_detached"] is True


@pytest.mark.timeout(60, func_only=False)
def test_a_pop_out_reopened_at_launch_over_a_window_brought_back_closes_rather_than_pulling_it_out_again(
    e2e_server: E2EServer, page: Page
) -> None:
    """A pop-out the chrome reopened (a relaunch) whose window was brought back while it was away reports the
    window back at once, which is what closes it, and never writes the window out again after the grace."""
    _land(page, e2e_server)
    client_id = _client_id(page)
    window_id = _broadcast_op(e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id})[
        "window_id"
    ]
    _wait_for_stored_placement(
        e2e_server, client_id, window_id, lambda placement: not placement["is_detached"], "the open"
    )
    pop_out = _pop_out(page, e2e_server, window_id, is_reopened=True)

    pop_out.wait_for_function("() => window.__detachedReports.length > 0", timeout=15000)
    pop_out.wait_for_timeout(_PAST_SOLO_HEAL_GRACE_MS)
    assert pop_out.evaluate("() => window.__detachedReports") == [[]]
    assert _stored_placements(e2e_server.state_dir, client_id)[window_id]["is_detached"] is False
    expect(_window(page, window_id)).to_be_visible()


@pytest.mark.timeout(90, func_only=False)
def test_agent_ops_raise_a_pop_out_in_its_own_window_refuse_to_move_it_and_bring_it_back_when_forced(
    e2e_server: E2EServer, page: Page
) -> None:
    """``focus``, and an ``open`` that finds the window, ask the pop-out's own page to raise its window and leave it
    popped out; ``restore`` is refused without ``force``; with it the window is back on the desktop, and the
    pop-out's page reports it back, which is what closes its window."""
    _land(page, e2e_server)
    client_id = _client_id(page)
    window_id = _broadcast_op(e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id})[
        "window_id"
    ]
    pop_out = _pop_out(page, e2e_server, window_id)
    _wait_for_stored_placement(e2e_server, client_id, window_id, lambda placement: placement["is_detached"], "detach")

    focused = _broadcast_op(e2e_server.base_url, "focus", {"window": window_id, "client": client_id})
    assert focused["is_raised_in_own_window"] is True
    pop_out.wait_for_function(f"() => window.__popOutAsks.includes({json.dumps(window_id)})", timeout=15000)
    found = _broadcast_op(e2e_server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id})
    assert (found["window_id"], found["is_raised_in_own_window"]) == (window_id, True)
    pop_out.wait_for_function("() => window.__popOutAsks.length >= 2", timeout=15000)
    assert _stored_placements(e2e_server.state_dir, client_id)[window_id]["is_detached"] is True
    expect(_window(page, window_id)).to_have_count(0)

    with pytest.raises(urllib.error.HTTPError) as refused:
        _post_json(
            f"{e2e_server.base_url}/api/layout/broadcast",
            {"op": "restore", "args": {"window": window_id, "client": client_id}, "requester": None},
        )
    assert refused.value.code == 423
    assert _stored_placements(e2e_server.state_dir, client_id)[window_id]["is_detached"] is True

    restored = _broadcast_op(e2e_server.base_url, "restore", {"window": window_id, "client": client_id, "force": True})
    assert restored["is_brought_back"] is True
    expect(_window(page, window_id)).to_be_visible(timeout=15000)
    pop_out.wait_for_function(
        "() => { const last = window.__detachedReports.at(-1); return last !== undefined && last.length === 0; }",
        timeout=15000,
    )


# The page turned into one an app lays out to its frame's height, as a chat or a message list does: the stand-in's
# own content goes, so the document itself has nothing to scroll; a list of the page's own sits at the foot of the
# frame, with a button that scrolls one of its rows to the centre the way an app's click handler does. Centring a
# row at the frame's foot asks every scrollable box around the frame to scroll down. Absolute, not fixed: the
# browser stops a scroll into view at a fixed box.
_ADD_A_SCROLL_TO_ROW_BUTTON_JS = """() => {
  for (const child of document.body.children) child.style.display = 'none';
  const list = document.createElement('div');
  list.id = 'scroll-list';
  list.style.cssText = 'position:absolute;left:8px;bottom:8px;width:200px;height:120px;overflow-y:auto';
  for (let i = 0; i < 60; i++) {
    const row = document.createElement('div');
    row.id = 'row-' + i;
    row.textContent = 'row ' + i;
    row.style.height = '30px';
    list.appendChild(row);
  }
  const button = document.createElement('button');
  button.id = 'scroll-to-row';
  button.textContent = 'Jump';
  button.onclick = () => document.getElementById('row-50').scrollIntoView({ block: 'center' });
  document.body.prepend(button);
  document.body.append(list);
}"""

# A box far taller than the viewport, parked out of sight the way the pages' layer parks a hidden page, laid beside
# the page's frame: something that overflows every box around the frame.
_ADD_AN_OVERFLOWING_PARKED_BOX_JS = """(windowId) => {
  const host = document.querySelector(`iframe[data-live-page="${windowId}"]`).closest('.live-page').parentElement;
  const box = document.createElement('div');
  box.style.cssText = 'position:absolute;top:0;left:0;width:10px;height:300vh;' +
    'transform:translateX(-100000px);visibility:hidden';
  host.appendChild(box);
}"""

# Where the page's frame is on screen, and every box from the frame up to the document that is scrolled at all.
_SCROLLED_AROUND_A_PAGE_JS = """(windowId) => {
  const frame = document.querySelector(`iframe[data-live-page="${windowId}"]`);
  const scrolled = [];
  for (let box = frame.parentElement; box !== null; box = box.parentElement) {
    if (box.scrollTop !== 0 || box.scrollLeft !== 0) {
      scrolled.push(`${box.tagName.toLowerCase()}.${box.classList[0] ?? ''} at ${box.scrollLeft},${box.scrollTop}`);
    }
  }
  const { x, y, width, height } = frame.getBoundingClientRect();
  return { frame: { x, y, width, height }, scrolled };
}"""


@contextlib.contextmanager
def _a_stub_page_shown_in(page: Page, server: E2EServer, layout: str) -> Generator[tuple[Page, str], None, None]:
    """A stub page on screen in ``layout``: a maximized or a fullscreen window on the desktop, a pulled-out window's
    own page, or the pinned window on a phone. Answers the shell page showing it and the window's id."""
    if layout == "phone":
        with _phone_client(page, server) as phone:
            pinned_id = _pinned_window(server.base_url)["id"]
            _phone_shows(phone, pinned_id)
            yield phone, pinned_id
        return
    _land(page, server)
    if layout == "pop-out":
        window_id = _broadcast_op(
            server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": _client_id(page)}
        )["window_id"]
        yield _pop_out(page, server, window_id), window_id
        return
    window_id = _open_via_shortcut(page, server)
    window = _window(page, window_id)
    window.locator("[data-drag-handle]").dblclick()
    expect(window).to_have_attribute("data-window-state", "MAXIMIZED")
    if layout == "fullscreen":
        window.locator('[data-window-control="fullscreen"]').click()
        expect(window).to_have_attribute("data-window-state", "FULLSCREEN")
        # The click leaves the pointer where the title bar's fullscreen control was, inside the box the strip's
        # controls drop into over the top of the page: a brush of the strip's hot zone shows them, and the pointer
        # resting there holds them up over whatever the page has at its top. The middle of the window is clear of both.
        filled = _box(window)
        page.mouse.move(filled["x"] + filled["width"] / 2, filled["y"] + filled["height"] / 2)
        expect(window.locator("[data-fullscreen-strip-controls]")).to_be_hidden(timeout=15000)
    yield page, window_id


@pytest.mark.timeout(120, func_only=False)
@pytest.mark.parametrize("layout", ["desktop", "fullscreen", "pop-out", "phone"])
def test_a_pages_scroll_into_view_scrolls_nothing_of_the_shell_around_it(
    tmp_path: Path, page: Page, layout: str
) -> None:
    """A click in an app's page that scrolls one of the page's own rows into view scrolls the page's list and no box
    around the page, in every layout, even with something overflowing the box the page is laid in."""
    with (
        _running_e2e_server(tmp_path, pin=("avatar", "linked", "floating")) as server,
        _a_stub_page_shown_in(page, server, layout) as (shell, window_id),
    ):
        frame = _page_frame(shell, window_id)
        frame.evaluate(_ADD_A_SCROLL_TO_ROW_BUTTON_JS)
        shell.evaluate(_ADD_AN_OVERFLOWING_PARKED_BOX_JS, window_id)
        before = shell.evaluate(_SCROLLED_AROUND_A_PAGE_JS, window_id)
        assert before["scrolled"] == [], f"scrolled before the click: {before['scrolled']}"

        frame.locator("#scroll-to-row").click()
        frame.wait_for_function("() => document.getElementById('scroll-list').scrollTop > 0", timeout=5000)
        shell.wait_for_timeout(_NEGATIVE_SETTLE_MS)

        after = shell.evaluate(_SCROLLED_AROUND_A_PAGE_JS, window_id)
        assert after["scrolled"] == [], f"the page's scroll into view scrolled the shell: {after['scrolled']}"
        assert after["frame"] == before["frame"], "the page moved on screen"


# The Imbue Studio chrome, played by a page on its own origin: it frames the shell, waits for the shell's
# ``minds:workspace-ready``, and then posts the chat notification's ask down to it, as the Imbue Studio app does.
_CHROME_PAGE_TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><title>Chrome</title></head><body>
<iframe id="workspace" src="__SHELL_URL__/" style="width: 1200px; height: 800px"></iframe>
<script>
window.__readyCount = 0;
window.__readyAnnouncement = null;
window.addEventListener("message", (event) => {
  const frame = document.getElementById("workspace");
  if (event.source !== frame.contentWindow || event.data?.type !== "minds:workspace-ready") return;
  window.__readyCount += 1;
  window.__readyAnnouncement = event.data;
  frame.contentWindow.postMessage({ type: "minds:focus-chat", chatId: "__CHAT_ID__" }, "*");
});
</script></body></html>"""

_FOCUS_CHAT_TYPE = "minds:focus-chat"
_FOCUS_CHAT_HANDLER_PATH = "/api/focus-chat"
_FOCUSED_CHAT_ID = "agent-5f0c2e7a"


def _chrome_app(shell_url: str) -> Flask:
    app = Flask("chrome")
    page = _CHROME_PAGE_TEMPLATE.replace("__SHELL_URL__", shell_url).replace("__CHAT_ID__", _FOCUSED_CHAT_ID)
    app.add_url_rule("/", view_func=lambda: Response(page, mimetype="text/html"), endpoint="chrome")
    return app


@pytest.mark.timeout(90, func_only=False)
def test_a_message_from_the_minds_chrome_reaches_the_app_that_registered_its_type_once_with_the_client(
    tmp_path: Path, page: Page
) -> None:
    """The shell framed by the Imbue Studio chrome relays ``minds:focus-chat`` to the app whose registry row registers the
    type: the app's handler route is posted the message once, with the client id of the shell page that received
    it, and the shell reads nothing of it itself. The readiness the chrome waits for says what the workspace's pages
    report and handle."""
    received: list[dict[str, Any]] = []
    with serve_app(message_handling_app(received, _FOCUS_CHAT_HANDLER_PATH, 200)) as handler_app:
        handler_row = registry_row_toml(
            "helper",
            handler_app.http_url,
            display_name="Helper",
            message_handlers=[(_FOCUS_CHAT_TYPE, _FOCUS_CHAT_HANDLER_PATH)],
        )
        with _running_e2e_server(tmp_path, extra_rows=(handler_row,)) as server:
            chrome_server = make_threaded_server("127.0.0.1", 0, _chrome_app(server.base_url))
            port = chrome_server.port
            chrome_thread = threading.Thread(target=chrome_server.serve_forever, daemon=True)
            chrome_thread.start()
            try:
                page.goto(f"http://127.0.0.1:{port}/")
                shell_frame = page.frame_locator("#workspace")
                expect(shell_frame.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible(timeout=15000)
                page.wait_for_function("() => window.__readyCount === 1", timeout=15000)
                announcement = page.evaluate("() => window.__readyAnnouncement")
                wait_for(
                    lambda: len(received) >= 1,
                    timeout=15.0,
                    poll_interval=0.1,
                    error_message="the app registered for minds:focus-chat was never posted the message",
                )
                page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
                shell = next(frame for frame in page.frames if frame.url.startswith(f"{server.base_url}/"))
                client_id = shell.evaluate("() => localStorage.getItem('si-client-id')")
            finally:
                chrome_server.shutdown()
                chrome_thread.join(timeout=5.0)
                chrome_server.server_close()
    assert isinstance(client_id, str) and client_id
    assert received == [{"type": _FOCUS_CHAT_TYPE, "client_id": client_id, "chatId": _FOCUSED_CHAT_ID}]
    assert announcement == {
        "type": "minds:workspace-ready",
        "opensLinks": True,
        "opensCustomSchemeLinks": True,
        "reportsChatOnScreen": True,
        # Promised only on a contract whose validator lets a focus-chat with no chat through to the shell.
        "reportsProviderChooserOnScreen": "PROVIDER_CHOOSER_ON_SCREEN" in _VENDORED_EMBED_CONTRACT.read_text(),
    }


# What the Imbue Studio chrome lets a workspace's frame do while it holds the microphone back from it.
_HELD_BACK_FRAME_ALLOW = "clipboard-read *; clipboard-write *; fullscreen *"

# The Imbue Studio chrome in a browser, played by a page on its own origin: it frames the shell without the
# microphone and, each time the shell says it is ready, tells it whether it held the microphone back from the frame
# (``grantsMicrophoneOnRequest``). It counts the asks for the microphone the shell passes up, and
# ``__giveMicrophone()`` loads the shell again with the microphone, as the chrome does once the person allows it.
_MICROPHONE_CHROME_PAGE_TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><title>Chrome</title></head><body>
<iframe id="workspace" allow="__HELD_BACK_ALLOW__" src="__SHELL_URL__/" style="width: 1200px; height: 800px"></iframe>
<script>
const frame = document.getElementById("workspace");
window.__readyCount = 0;
window.__microphoneAsks = 0;
window.__isMicrophoneGiven = false;
window.addEventListener("message", (event) => {
  if (event.source !== frame.contentWindow) return;
  if (event.data?.type === "minds:request-microphone") window.__microphoneAsks += 1;
  if (event.data?.type !== "minds:workspace-ready") return;
  window.__readyCount += 1;
  frame.contentWindow.postMessage(
    { type: "minds:embedder-capabilities", canPopOut: false, grantsMicrophoneOnRequest: !window.__isMicrophoneGiven },
    "*",
  );
});
window.__giveMicrophone = () => {
  window.__isMicrophoneGiven = true;
  frame.setAttribute("allow", "__HELD_BACK_ALLOW__; microphone *");
  frame.src = "__SHELL_URL__/";
};
</script></body></html>"""

# Asks the browser for the microphone as a page that listens does: answers "open" when it got one, which it lets go
# of at once, and the failure's name when it did not.
_LISTEN_JS = """async () => {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    for (const track of stream.getTracks()) track.stop();
    return "open";
  } catch (error) {
    return error.name;
  }
}"""


def _microphone_chrome_app(shell_url: str) -> Flask:
    app = Flask("microphone-chrome")
    page = _MICROPHONE_CHROME_PAGE_TEMPLATE.replace("__SHELL_URL__", shell_url).replace(
        "__HELD_BACK_ALLOW__", _HELD_BACK_FRAME_ALLOW
    )
    app.add_url_rule("/", view_func=lambda: Response(page, mimetype="text/html"), endpoint="chrome")
    return app


def _framed_shell(chrome: Page, server: E2EServer, ready_count: int) -> Frame:
    """The shell the chrome page frames, once it has told the chrome it is ready ``ready_count`` times."""
    chrome.wait_for_function("(count) => window.__readyCount === count", arg=ready_count, timeout=15000)
    shell = next(frame for frame in chrome.frames if frame.url.startswith(f"{server.base_url}/"))
    expect(shell.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible(timeout=15000)
    return shell


def _wait_for_microphone_word(frame: Frame, is_granted_on_request: bool) -> None:
    """Wait until the page's handshake says whether the chrome grants the microphone on request."""
    frame.wait_for_function(
        "(expected) => window.__handshake?.grantsMicrophoneOnRequest === expected",
        arg=is_granted_on_request,
        timeout=15000,
    )


@pytest.mark.fake_microphone
@pytest.mark.timeout(90, func_only=False)
def test_a_listening_page_asks_the_chrome_for_a_microphone_held_back_from_its_frame_and_listens_once_given(
    tmp_path: Path, page: Page
) -> None:
    """Under a chrome that frames the shell without the microphone and says it grants it on request, the browser
    refuses a page's request for the microphone. The refusal of a page whose app listens reaches the chrome as one
    ``minds:request-microphone``, sent by the page's shell connection with no code of the page's own; the refusal of
    a page whose app does not listen reaches it as nothing. Once the chrome loads the shell again with the
    microphone, the listening page opens it and asks the chrome for nothing more."""
    with _running_e2e_server(tmp_path, is_second_app_offered=True, does_stub_app_listen=True) as server:
        chrome_server = make_threaded_server("127.0.0.1", 0, _microphone_chrome_app(server.base_url))
        chrome_thread = threading.Thread(target=chrome_server.serve_forever, daemon=True)
        chrome_thread.start()
        try:
            page.goto(f"http://127.0.0.1:{chrome_server.port}/")
            shell = _framed_shell(page, server, ready_count=1)
            client_id = _client_id(shell)
            listening_id = _broadcast_op(
                server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id}
            )["window_id"]
            deaf_id = _broadcast_op(
                server.base_url, "open", {"app": _SECOND_APP_NAME, "path": "/", "client": client_id}
            )["window_id"]

            listening = _page_frame(shell, listening_id)
            _wait_for_microphone_word(listening, True)
            assert listening.evaluate(_LISTEN_JS) == "NotAllowedError"
            page.wait_for_function("() => window.__microphoneAsks === 1", timeout=15000)

            deaf = _page_frame(shell, deaf_id)
            _wait_for_microphone_word(deaf, False)
            assert deaf.evaluate(_LISTEN_JS) == "NotAllowedError"
            page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
            assert page.evaluate("() => window.__microphoneAsks") == 1

            page.evaluate("() => window.__giveMicrophone()")
            shell = _framed_shell(page, server, ready_count=2)
            listening = _page_frame(shell, listening_id)
            _wait_for_microphone_word(listening, False)
            assert listening.evaluate(_LISTEN_JS) == "open"
            page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
            assert page.evaluate("() => window.__microphoneAsks") == 1
        finally:
            chrome_server.shutdown()
            chrome_thread.join(timeout=5.0)
            chrome_server.server_close()


_OPEN_URL_HANDLER_PATH = "/api/open-url"
_OPEN_FILE_HANDLER_PATH = "/api/open-file"
# Links an app's page holds, none of which the page does anything about itself: a service running in the workspace,
# a file of the workspace, and a page of its own app.
_APP_PAGE_LINKS = (
    '<a id="local" href="http://localhost:3999/preview?x=1">preview</a>'
    '<a id="file" href="file:///home/user/plan%201.md">plan</a>'
    '<a id="own" href="/elsewhere">elsewhere</a>'
)


@pytest.mark.timeout(90, func_only=False)
def test_an_apps_links_open_by_the_app_contract_with_no_link_code_of_its_own(tmp_path: Path, page: Page) -> None:
    """A page that only connects to the shell has its link clicks followed by the app contract: a local URL reaches
    the app registered for ``open:url`` and a ``file:`` URL the one registered for ``open:file``, each with the client,
    while the page stays where it is; a plain click on a page of its own app moves its window there. No click opens a
    window or a browser window of its own."""
    opened_urls: list[dict[str, Any]] = []
    opened_files: list[dict[str, Any]] = []
    with (
        serve_app(message_handling_app(opened_urls, _OPEN_URL_HANDLER_PATH, 200)) as url_opener,
        serve_app(message_handling_app(opened_files, _OPEN_FILE_HANDLER_PATH, 200)) as file_opener,
    ):
        rows = (
            registry_row_toml(
                "browser",
                url_opener.http_url,
                display_name="Browser",
                message_handlers=[("open:url", _OPEN_URL_HANDLER_PATH)],
            ),
            registry_row_toml(
                "viewer",
                file_opener.http_url,
                display_name="Viewer",
                message_handlers=[("open:file", _OPEN_FILE_HANDLER_PATH)],
            ),
        )
        with _running_e2e_server(tmp_path, extra_rows=rows) as server:
            _land(page, server)
            client_id = _client_id(page)
            window_id = _broadcast_op(
                server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id}
            )["window_id"]
            frame = _page_frame(page, window_id)
            frame.evaluate(f"() => document.body.insertAdjacentHTML('beforeend', {json.dumps(_APP_PAGE_LINKS)})")

            frame.locator("#local").click()
            wait_for(
                lambda: len(opened_urls) == 1,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the app registered for open:url was never posted the local link",
            )
            frame.locator("#file").click()
            wait_for(
                lambda: len(opened_files) == 1,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the app registered for open:file was never posted the file link",
            )
            assert frame.evaluate("() => location.pathname") == "/"

            frame.locator("#own").click()
            _wait_for_window_at(server.base_url, window_id, "/elsewhere")
            assert [window["id"] for window in _windows(server.base_url)] == [window_id]
    assert opened_urls == [{"type": "open:url", "client_id": client_id, "url": "http://localhost:3999/preview?x=1"}]
    assert opened_files == [{"type": "open:file", "client_id": client_id, "path": "/home/user/plan 1.md"}]
    assert page.context.pages == [page]


# The console script the workspace-layout library installs beside this interpreter.
_LAYOUT_COMMAND = Path(sys.executable).parent / "workspace-layout"


def _run_layout_command(server: E2EServer, args: list[str], agent_id: str, cwd: Path) -> str:
    """Run ``workspace-layout`` as a chat's agent runs it, against the shell; answers its stdout."""
    result = subprocess.run(
        [str(_LAYOUT_COMMAND), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env={
            "PATH": sys.exec_prefix + "/bin:/usr/bin:/bin",
            "PYTHONPATH": "",
            "MINDS_WORKSPACE_SERVER_URL": server.base_url,
            "MINDS_APPS_FILE": str(server.registry_path),
            "MNGR_AGENT_ID": agent_id,
        },
        timeout=15,
    )
    assert result.returncode == 0, f"stderr={result.stderr!r}"
    return result.stdout


@pytest.mark.timeout(90, func_only=False)
def test_an_agents_show_of_its_own_chat_lands_in_the_pinned_window(tmp_path: Path, page: Page) -> None:
    """The command the caretaker and manage-desktop give an agent for surfacing its own chat
    (``show`` at the chat root on the chat, the chat's own page counting as showing it, the root page repointable)
    points the user's pinned window at the chat and brings it on screen; a second agent's moves that same window. No
    second window of the app opens, as an ``open`` at the path would."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        expect(_window(page, pinned["id"])).to_be_hidden()
        # The command targets the one connected client, so the page's socket has to be registered first.
        wait_for(
            lambda: any(
                client["id"] == client_id and client["is_connected"]
                for client in _get_json(f"{server.base_url}/api/clients")["clients"]
            ),
            timeout=15.0,
            poll_interval=0.1,
            error_message="the shell never registered the page's socket",
        )

        for agent_id in ("agent-1", "agent-2"):
            shown = _run_layout_command(
                server,
                [
                    "show",
                    _PINNED_APP_NAME,
                    "--path",
                    f"/?chat={agent_id}",
                    "--showing",
                    f"/{agent_id}",
                    "--repoint",
                    "/",
                ],
                agent_id,
                sandbox,
            )
            assert shown.strip() == pinned["id"]
            _wait_for_own_window_path(server.base_url, client_id, pinned["id"], f"/?chat={agent_id}")
            expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
            expect(_page_frame(page, pinned["id"]).locator("#where")).to_have_text(f"/?chat={agent_id}", timeout=15000)
        assert [window["id"] for window in _windows(server.base_url) if window["app"] == _PINNED_APP_NAME] == [
            pinned["id"]
        ]


@pytest.mark.timeout(90, func_only=False)
def test_an_apps_links_to_the_pinned_page_in_a_state_of_its_own_land_in_the_pinned_window(
    tmp_path: Path, page: Page
) -> None:
    """An app's page linking to the pinned app's home page with a query (as an app embedding the chat links a chat,
    ``/?chat=<id>``) has the link shown in the pinned window, pointed there for this client and brought on screen; a
    second such link moves that same window. No second window of the pinned app opens."""
    first_path = f"{_PINNED_HOME_PATH}?chat=agent-1"
    second_path = f"{_PINNED_HOME_PATH}?chat=agent-2"
    with _running_e2e_server(tmp_path, pin=("plain", "independent", "bar")) as server:
        _land(page, server)
        pinned = _pinned_window(server.base_url)
        client_id = _client_id(page)
        window_id = _broadcast_op(server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id})[
            "window_id"
        ]
        frame = _page_frame(page, window_id)
        links = (
            f'<a id="first" href="{server.pinned_url}{first_path}">first</a>'
            f'<a id="second" href="{server.pinned_url}{second_path}">second</a>'
        )
        frame.evaluate(f"() => document.body.insertAdjacentHTML('beforeend', {json.dumps(links)})")
        expect(_window(page, pinned["id"])).to_be_hidden()

        frame.locator("#first").click()
        _wait_for_own_window_path(server.base_url, client_id, pinned["id"], first_path)
        expect(_window(page, pinned["id"])).to_be_visible(timeout=15000)
        pinned_frame = _page_frame(page, pinned["id"])
        expect(pinned_frame.locator("#where")).to_have_text(first_path, timeout=15000)

        # The pinned window may now cover the link, so it is clicked as the page itself would be.
        frame.locator("#second").evaluate("(link) => link.click()")
        _wait_for_own_window_path(server.base_url, client_id, pinned["id"], second_path)
        expect(pinned_frame.locator("#where")).to_have_text(second_path, timeout=15000)
        page.wait_for_timeout(_NEGATIVE_SETTLE_MS)
        assert [window["id"] for window in _windows(server.base_url) if window["app"] == _PINNED_APP_NAME] == [
            pinned["id"]
        ]
        assert frame.evaluate("() => location.pathname") == "/"


@pytest.mark.timeout(90, func_only=False)
def test_an_apps_script_popups_open_where_its_links_would(tmp_path: Path, page: Page) -> None:
    """A page that only connects to the shell has its ``window.open`` calls routed by the app contract, in a plain
    browser as in Imbue Studio: a local URL reaches the app registered for ``open:url`` with the client, a page of its
    own app opens as a second window of the app, and the calls answer null. No browser tab opens."""
    opened_urls: list[dict[str, Any]] = []
    with serve_app(message_handling_app(opened_urls, _OPEN_URL_HANDLER_PATH, 200)) as url_opener:
        rows = (
            registry_row_toml(
                "browser",
                url_opener.http_url,
                display_name="Browser",
                message_handlers=[("open:url", _OPEN_URL_HANDLER_PATH)],
            ),
        )
        with _running_e2e_server(tmp_path, extra_rows=rows) as server:
            _land(page, server)
            client_id = _client_id(page)
            window_id = _broadcast_op(
                server.base_url, "open", {"app": _STUB_APP_NAME, "path": "/", "client": client_id}
            )["window_id"]
            frame = _page_frame(page, window_id)

            answer = frame.evaluate("() => window.open('http://localhost:3999/scripted?x=1', '_blank')")
            wait_for(
                lambda: len(opened_urls) == 1,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the app registered for open:url was never posted the scripted popup",
            )
            frame.evaluate("() => window.open('/scripted-own')")
            wait_for(
                lambda: len(_windows(server.base_url)) == 2,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the scripted popup to the app's own page never opened a window of the app",
            )
            other = next(window for window in _windows(server.base_url) if window["id"] != window_id)
    assert answer is None
    assert opened_urls == [{"type": "open:url", "client_id": client_id, "url": "http://localhost:3999/scripted?x=1"}]
    assert (other["app"], other["path"]) == (_STUB_APP_NAME, "/scripted-own")
    assert page.context.pages == [page]


# Files (``system/apps/files``): its server over a folder of the test's own, with the Files frontend's build,
# registered as the ``files`` app.
_FILES_APP_NAME = "files"


@contextlib.contextmanager
def _running_e2e_server_with_files(tmp_path: Path, root: Path) -> Generator[tuple[E2EServer, str], None, None]:
    """The shell over the stub app and Files serving ``root``; yields the shell and Files' URL."""
    with running_files(root) as files_url:
        with _running_e2e_server(tmp_path, extra_rows=(files_registry_row(files_url),)) as server:
            yield server, files_url


def _files_frame(page: Page, window_id: str) -> Frame:
    """The frame of a Files window."""
    handle = page.locator(f'iframe[data-live-page="{window_id}"]').element_handle(timeout=15000)
    frame = handle.content_frame()
    assert frame is not None
    return frame


def _raise_window(page: Page, server: E2EServer, client_id: str, window_id: str) -> None:
    """Bring a window covered by a newer one back on top, as an agent's ``focus`` op does."""
    _broadcast_op(server.base_url, "focus", {"window": window_id, "client": client_id})
    expect(_window(page, window_id)).to_have_attribute("data-focused", "true", timeout=15000)


def _window_record(base_url: str, window_id: str) -> dict[str, Any]:
    return next(window for window in _windows(base_url) if window["id"] == window_id)


def _wait_for_window_at(base_url: str, window_id: str, path: str) -> dict[str, Any]:
    wait_for(
        lambda: _window_record(base_url, window_id)["path"] == path,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"window {window_id} never reached {path!r}",
    )
    return _window_record(base_url, window_id)


@pytest.mark.timeout(120, func_only=False)
def test_files_opens_files_in_workspace_windows_and_raises_one_already_on_the_page(tmp_path: Path, page: Page) -> None:
    """In a Files window, a folder opens in place; a double-clicked file opens its view page in a new Files window,
    titled after the file, and a second double-click raises that window; the view page's Edit takes the same window to
    the edit page; the entry menu's Edit then raises that window, and its Open opens a view page again, as no window
    is on it any more. Nothing opens a browser window of its own."""
    root = tmp_path / "viewer-root"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "plan 1.txt").write_text("the plan\n")
    view_path = "/notes/plan%201.txt?view"
    edit_path = "/notes/plan%201.txt?edit"
    with _running_e2e_server_with_files(tmp_path, root) as (server, _):
        _land(page, server)
        client_id = _client_id(page)
        listing_id = _broadcast_op(
            server.base_url, "open", {"app": _FILES_APP_NAME, "path": "/", "client": client_id}
        )["window_id"]
        listing = _files_frame(page, listing_id)
        plan = listing.locator('[data-entry-path="/notes/plan 1.txt"]')

        listing.locator('[data-entry-path="/notes/"]').dblclick()
        _wait_for_window_at(server.base_url, listing_id, "/notes/")
        assert [window["id"] for window in _windows(server.base_url)] == [listing_id]

        plan.dblclick()
        (viewer,) = [window for window in _wait_for_window_count(server.base_url, 2) if window["id"] != listing_id]
        assert viewer["app"] == _FILES_APP_NAME and viewer["path"] == view_path
        wait_for(
            lambda: _window_record(server.base_url, viewer["id"])["title"] == "plan 1.txt",
            timeout=15.0,
            poll_interval=0.1,
            error_message="the view page's window was never titled after the file",
        )
        expect(_window(page, viewer["id"])).to_have_attribute("data-focused", "true", timeout=15000)

        _raise_window(page, server, client_id, listing_id)
        plan.dblclick()
        expect(_window(page, viewer["id"])).to_have_attribute("data-focused", "true", timeout=15000)
        _assert_no_further_window(page, server, [listing_id, viewer["id"]])

        viewer_frame = _files_frame(page, viewer["id"])
        viewer_frame.locator(".edit-file").click()
        _wait_for_window_at(server.base_url, viewer["id"], edit_path)
        assert [window["id"] for window in _windows(server.base_url)] == [listing_id, viewer["id"]]

        _raise_window(page, server, client_id, listing_id)
        plan.click(button="right")
        listing.locator('[data-menu-row="edit"]').click()
        expect(_window(page, viewer["id"])).to_have_attribute("data-focused", "true", timeout=15000)
        _assert_no_further_window(page, server, [listing_id, viewer["id"]])

        _raise_window(page, server, client_id, listing_id)
        plan.click(button="right")
        listing.locator('[data-menu-row="open"]').click()
        (second_viewer,) = [
            window
            for window in _wait_for_window_count(server.base_url, 3)
            if window["id"] not in (listing_id, viewer["id"])
        ]
        assert second_viewer["path"] == view_path
        assert page.context.pages == [page], "a Files window opened a browser window of its own"


@pytest.mark.timeout(90, func_only=False)
def test_files_answers_a_missing_path_with_its_own_page_naming_it_and_the_nearest_folder(
    tmp_path: Path, page: Page
) -> None:
    """A path that does not exist answers 404 with Files' own page, which, in a window, names the path
    asked for, links the nearest folder above it that exists, and titles the window after the missing name."""
    root = tmp_path / "viewer-root"
    (root / "notes").mkdir(parents=True)
    missing = "/notes/gone/missing.txt"
    with _running_e2e_server_with_files(tmp_path, root) as (server, files_url):
        # Files answers its own page to a request that asks for a page, as a browser's does.
        request = urllib.request.Request(f"{files_url}{missing}?view", headers={"Accept": "text/html"})
        with pytest.raises(urllib.error.HTTPError) as answered:
            urllib.request.urlopen(request, timeout=5)
        assert answered.value.code == 404
        assert "<h1>Not found</h1>" in answered.value.read().decode()

        _land(page, server)
        client_id = _client_id(page)
        window_id = _broadcast_op(
            server.base_url, "open", {"app": _FILES_APP_NAME, "path": f"{missing}?view", "client": client_id}
        )["window_id"]
        frame = _files_frame(page, window_id)
        expect(frame.locator(".asked-path")).to_have_text(missing, timeout=15000)
        nearest = frame.locator(".nearest-folder")
        expect(nearest).to_have_text("/notes/", timeout=15000)
        assert nearest.get_attribute("href") == "/notes/"
        wait_for(
            lambda: _window_record(server.base_url, window_id)["title"] == "missing.txt",
            timeout=15.0,
            poll_interval=0.1,
            error_message="the not-found page's window was never titled after the missing name",
        )
