"""The terminal's pages on its own origin: the wrapper that frames the pty, and the ``new`` launch path.

The wrapper (desktop-interface plan section 9.2) is what a window of the terminal shows:
``/?session=<name>`` frames ``https://<pty origin>/?arg=...`` for that session, reports its path
and the session's title to the shell, and re-points the frame when the shell asks it to
navigate. ``POST /new`` allocates a terminal and answers the path of its page (a POST launch path,
docs/system/blueprint/post-launch-paths/). The pty's origin is derived
in the browser from the label this module reads out of the registry, the way every app page
derives another app's origin; the contract module the page speaks to the shell with is served
from this origin (``APP_CONTRACT_ROUTE``, the shell's build output).
"""

import html
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Final

from app_manifest.content_security_policy import attach_document_policy
from app_manifest.primitives import AppName
from app_manifest.registry import APP_CONTRACT_ROUTE, read_origin_label
from flask import Blueprint, Flask, Response, request, send_file
from flask.typing import ResponseReturnValue
from imbue.app_sdk.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    flask_rule_to_openapi_path,
    register_api_schema_route,
)
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import error_response, model_response, parse_request_body
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from loguru import logger
from pydantic import ConfigDict, Field, field_validator
from workspace_layout.windows import WindowClosedHint, window_query_value
from workspace_themes.contract import STANDARD_THEME_ID, TERMINAL_TOKENS
from workspace_themes.flask_routes import (
    THEME_STATIC_ROUTE_TABLE,
    register_workspace_theme_route,
)
from workspace_themes.primitives import THEME_ID_PATTERN
from workspace_themes.serving import THEME_STATIC_ROUTE_PREFIX

from terminal_app.errors import (
    InvalidTerminalValueError,
    TerminalAppError,
    UnknownSessionPageError,
)
from terminal_app.primitives import (
    SESSION_QUERY_KEY,
    VIEWER_ARGUMENT,
    TerminalTitle,
    TmuxSessionName,
    Workdir,
    derive_terminal_title,
    pty_path_for_session,
    session_page_path,
)
from terminal_app.sessions import TmuxSessionSource

BLUEPRINT_NAME: Final[str] = "terminal_pages"
NEW_PATH: Final[str] = "/new"
HEALTH_PATH: Final[str] = "/api/health"
APP_DISPLAY_NAME: Final[str] = "Terminal"
APP_DESCRIPTION: Final[str] = "Web terminals inside the workspace, one per window."
# Where the shell posts a closed window of the terminal (the manifest's ``window_closed_path``): a sweep runs at once.
WINDOW_CLOSED_PATH: Final[str] = "/api/window-closed"
HTTP_NO_CONTENT: Final[int] = 204
SESSION_API_PATH: Final[str] = "/api/sessions/<name>"

HTTP_BAD_REQUEST: Final[int] = 400
HTTP_NOT_FOUND: Final[int] = 404
HTTP_INTERNAL_ERROR: Final[int] = 500

# The origin the page frames: the pty's.
PTY_APP_NAME: Final[AppName] = AppName("terminal-pty")

# The JSON script element the page reads off itself: the session it frames (or none) and the
# origin label it derives the pty's origin from, as ``PageConfig`` dumps them.
_CONFIG_ELEMENT_ID: Final[str] = "terminal-config"

# The template's placeholders, filled in one pass so that a title or a config carrying a
# placeholder's text is not itself filled.
_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(
    r"__(TITLE|CONFIG_ID|CONFIG|CONTRACT_PATH|THEME|VIEWER_ARGUMENT)__"
)

# xterm's theme keys for the contract's terminal tokens, in TERMINAL_TOKENS' order.
_XTERM_THEME_KEYS: Final[tuple[str, ...]] = (
    "background",
    "foreground",
    "cursor",
    "selectionBackground",
    "black",
    "red",
    "green",
    "yellow",
    "blue",
    "magenta",
    "cyan",
    "white",
    "brightBlack",
    "brightRed",
    "brightGreen",
    "brightYellow",
    "brightBlue",
    "brightMagenta",
    "brightCyan",
    "brightWhite",
)
# The page kit's stylesheet (docs/system/design-system.md), which the shell builds beside the app contract and this
# app serves from its own origin.
PAGE_KIT_STYLESHEET_NAME: Final[str] = "workspace_theme.css"
PAGE_KIT_STYLESHEET_ROUTE: Final[str] = f"/_static/{PAGE_KIT_STYLESHEET_NAME}"

# What the script needs to know of workspace themes, from the theme library rather than copied into the script.
_THEME_SCRIPT_CONFIG: Final[str] = json.dumps(
    {
        "standard": STANDARD_THEME_ID,
        "idPattern": THEME_ID_PATTERN.pattern,
        "bundlePrefix": THEME_STATIC_ROUTE_PREFIX,
        "paletteTokens": dict(zip(_XTERM_THEME_KEYS, TERMINAL_TOKENS, strict=True)),
    }
)

_PAGE_TEMPLATE: Final[str] = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__TITLE__</title>
<link rel="stylesheet" href="__PAGE_KIT_PATH__" />
<style>
  html { height: 100%; }
  /* The terminal's own surround: ttyd's default background (the terminal palette, outside the design system), so
     the moment before it draws its terminal reads as the terminal. The rest is the design system's dark surface. */
  body { display: flex; flex-direction: column; height: 100%; height: 100dvh; margin: 0; background: var(--term-background, #2b2b2b); color: var(--color-content-inverse, #fffdfa); font-family: var(--font-sans, system-ui, sans-serif); }
  iframe { display: block; flex: 1 1 0; min-height: 0; width: 100%; border: 0; }
  #empty { display: flex; flex: 1 1 0; align-items: center; justify-content: center; color: var(--color-content-inverse-subtle); }
  /* The phone's key strip: the keys a soft keyboard lacks, under the terminal and so above the keyboard. Each key is
     a touch target on the inverse surface. */
  #keys { display: none; flex: none; gap: 6px; padding: 6px; background: var(--color-surface-inverse); touch-action: manipulation; user-select: none; -webkit-user-select: none; -webkit-tap-highlight-color: transparent; }
  #keys button { flex: 1 1 0; min-width: 0; height: var(--control-touch); padding: 0; }
  #keys button[aria-pressed="true"] { background: var(--_state-pressed-inverse); color: var(--color-content-inverse); }
  /* A finger on a phone-sized page, by the shell's phone rule: a mouse-driven desktop window that small never gets it. */
  @media (pointer: coarse) and (max-width: 500px) and (max-height: 1000px), (pointer: coarse) and (max-height: 500px) and (max-width: 1000px) { #keys { display: flex; } }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<iframe id="pty" title="Terminal" hidden sandbox="allow-scripts allow-same-origin allow-forms allow-popups" allow="clipboard-read; clipboard-write"></iframe>
<div id="empty" class="type-body" hidden></div>
<div id="keys" role="toolbar" aria-label="Terminal keys" hidden>
  <button type="button" data-variant="ghost-inverse" data-key="Escape">Esc</button>
  <button type="button" data-variant="ghost-inverse" data-key="Tab">Tab</button>
  <button type="button" data-variant="ghost-inverse" data-ctrl aria-pressed="false">Ctrl</button>
  <button type="button" data-variant="ghost-inverse" data-key="ArrowLeft" aria-label="Left">&larr;</button>
  <button type="button" data-variant="ghost-inverse" data-key="ArrowUp" aria-label="Up">&uarr;</button>
  <button type="button" data-variant="ghost-inverse" data-key="ArrowDown" aria-label="Down">&darr;</button>
  <button type="button" data-variant="ghost-inverse" data-key="ArrowRight" aria-label="Right">&rarr;</button>
</div>
<script type="application/json" id="__CONFIG_ID__">__CONFIG__</script>
<script type="module">
  // The page is plain HTML served by the terminal app: the contract module comes from this
  // same origin (contracts.md section 7) and the pty's origin is derived the way
  // system/libs/workspace_ui/src/origin.ts derives every app's: the app's label prefixed onto
  // the workspace coordinate of this page's own host.
  const config = JSON.parse(document.getElementById("__CONFIG_ID__").textContent);
  const COORDINATE_LABEL = /^(?:(?:host|agent)-[a-f0-9]+|[a-f0-9]{32})$/i;
  const RETRY_MS = 2000;
  const frame = document.getElementById("pty");
  const empty = document.getElementById("empty");
  const keys = document.getElementById("keys");
  const ctrlKey = keys.querySelector("[data-ctrl]");
  let current = config.session;
  let connection = null;
  // Whether the shell says this window is being looked at on somebody else's desktop: the pty then attaches as a
  // viewer (read-only, and never the client tmux sizes the window by), through the path's viewer argument.
  let isViewing = false;
  let shownPage = null;
  // A framed page points the pty at nothing until the shell's handshake has said whether the window is viewed:
  // attached before that word, a viewed terminal would join as a full client and size its owner's window for a
  // moment (the window-size rule follows the latest client). A handshake that never comes (the shell's page
  // died) is given up on after the grace, and the pty attached as it would be unframed.
  const HANDSHAKE_GRACE_MS = 2000;
  let isHandshakeAwaited = window.parent !== window;

  function coordinate(host) {
    const labels = host.split(".");
    const index = labels.findIndex((label) => COORDINATE_LABEL.test(label));
    return index < 0 ? host : labels.slice(index).join(".");
  }

  function originFor(label) {
    return `${location.protocol}//${label}.${coordinate(location.host)}`;
  }

  function pathFor(session) {
    const params = new URLSearchParams();
    params.set("session", session);
    return `/?${params}`;
  }

  function showEmpty(message) {
    frame.hidden = true;
    keys.hidden = true;
    empty.textContent = message;
    empty.hidden = false;
  }

  // ttyd fits its grid once at mount, with the DOM renderer's whole-pixel cell width, then
  // switches to its WebGL renderer, whose narrower cell leaves that column count short of the
  // pane; it only refits on a resize, and only listens for one once its socket is open. A
  // one-pixel nudge of the frame after it loads is such a resize; the second covers a slow
  // socket.
  const NUDGE_DELAYS_MS = [500, 2000];
  let nudgeTimers = [];
  function nudgeFrameSize() {
    frame.style.marginBottom = "1px";
    // Lay the shrunk frame out now: restored before the next layout, the frame never changes size.
    void frame.offsetHeight;
    requestAnimationFrame(() => { frame.style.marginBottom = ""; });
  }
  function scheduleRefitNudges() {
    nudgeTimers.forEach(clearTimeout);
    nudgeTimers = NUDGE_DELAYS_MS.map((delay) => setTimeout(nudgeFrameSize, delay));
  }
  frame.addEventListener("load", scheduleRefitNudges);

  // A soft keyboard opening or closing resizes the visual viewport; once it settles, nudge the
  // frame so ttyd refits its grid to whatever the page now gives it.
  const VIEWPORT_SETTLE_MS = 150;
  let viewportNudgeTimer = null;
  window.visualViewport?.addEventListener("resize", () => {
    clearTimeout(viewportNudgeTimer);
    viewportNudgeTimer = setTimeout(nudgeFrameSize, VIEWPORT_SETTLE_MS);
  });

  function pointFrameAt(src) {
    if (frame.src !== src) frame.src = src;
  }

  function show(page) {
    current = page.name;
    document.title = page.title;
    if (page.pty_label === "") {
      showEmpty("The terminal is starting...");
      setTimeout(() => void refresh(page.name), RETRY_MS);
    } else {
      empty.hidden = true;
      frame.hidden = false;
      keys.hidden = false;
      // A navigate to the session already framed re-points at the same target: assigning the
      // same src again would reload the frame and drop the live ttyd connection.
      if (!isHandshakeAwaited) {
        pointFrameAt(originFor(page.pty_label) + page.pty_path + (isViewing ? "&arg=__VIEWER_ARGUMENT__" : ""));
      }
    }
    shownPage = page;
    connection?.location(pathFor(page.name), page.title);
  }

  function pointHeldFrame() {
    if (shownPage !== null && shownPage.pty_label !== "") show(shownPage);
  }

  // The shell's word on whether the window is viewed: the first one points the held frame, a changed one attaches
  // the pty again the other way.
  function takeViewing(next) {
    const isFirstWord = isHandshakeAwaited;
    isHandshakeAwaited = false;
    if (next === isViewing && !isFirstWord) return;
    isViewing = next;
    pointHeldFrame();
  }

  if (isHandshakeAwaited) {
    setTimeout(() => {
      if (!isHandshakeAwaited) return;
      isHandshakeAwaited = false;
      pointHeldFrame();
    }, HANDSHAKE_GRACE_MS);
  }

  async function refresh(session) {
    if (session !== current) return;
    let response;
    try {
      response = await fetch(`api/sessions/${encodeURIComponent(session)}`);
    } catch (error) {
      // The app is unreachable for the moment (a restart, a dropped connection): keep asking,
      // as the page does while it waits for the pty to register.
      console.warn("[terminal] could not refresh the session page", error);
      setTimeout(() => void refresh(session), RETRY_MS);
      return;
    }
    if (response.status === 404) {
      showEmpty("There is no terminal named " + session + ".");
      return;
    }
    if (!response.ok) {
      // A gateway answering for an app that is restarting behind it, or the app itself failing:
      // neither says the terminal is gone, so keep asking as an unreachable app is kept asked.
      console.warn("[terminal] the session page answered " + response.status);
      setTimeout(() => void refresh(session), RETRY_MS);
      return;
    }
    show(await response.json());
  }

  function navigate(path) {
    const session = new URL(path, location.origin).searchParams.get("session");
    if (session === null || session === "") {
      current = null;
      document.title = "Terminal";
      showEmpty("Open a terminal from the launcher.");
      return;
    }
    history.replaceState(null, "", pathFor(session));
    current = session;
    void refresh(session);
  }

  function postToPty(message) {
    frame.contentWindow?.postMessage(message, "*");
  }

  function focusPty() {
    postToPty({ type: "ttyd-focus" });
  }

  // The strip's keys go to the script dwt adds to ttyd's page (terminal_app/pty_page.py). Ctrl
  // is one-shot: it rides on the next strip key, or the pty page applies it to the next key
  // typed and posts back that it was used.
  let isCtrlArmed = false;
  function setCtrlArmed(armed) {
    isCtrlArmed = armed;
    ctrlKey.setAttribute("aria-pressed", String(armed));
  }
  function pressKey(button) {
    if (button === ctrlKey) {
      setCtrlArmed(!isCtrlArmed);
      postToPty({ type: "terminal:ctrl", armed: isCtrlArmed });
    } else {
      postToPty({ type: "terminal:key", key: button.dataset.key, ctrl: isCtrlArmed });
      setCtrlArmed(false);
    }
  }
  // A key acts on press and never takes focus, so the terminal keeps it and the soft keyboard
  // stays up; a press anywhere else on the strip just hands focus back to the terminal.
  for (const type of ["touchstart", "mousedown"]) {
    keys.addEventListener(type, (event) => event.preventDefault(), { passive: false });
  }
  keys.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    if (event.button !== 0) return;
    const button = event.target.closest("button");
    if (button !== null) pressKey(button);
    focusPty();
  });
  frame.addEventListener("load", () => {
    setCtrlArmed(false);
    if (palette !== undefined) postToPty({ type: "terminal:theme", theme: palette });
  });

  // The workspace's theme reaches the terminal as a palette (docs/system/blueprint/workspace-themes/, section
  // 4.1). The terminal takes no other part in themes ([theming] mode = "none"), so the theme's bundle is loaded
  // into a blank frame of this origin that nobody sees, never into this page: the --term-* tokens are read there
  // once it has loaded and handed to the pty page's xterm, and the theme's rules style nothing here. The standard
  // theme sets none, which leaves xterm its own colors.
  // The standard theme's id, the pattern a theme id matches, where a theme's bundle is served, and each xterm color's
  // --term-* token.
  const THEME = __THEME__;
  const THEME_ID = new RegExp(THEME.idPattern);
  let palette = undefined;
  let paletteFrame = null;
  // The theme and revision worn or loading, so a repeated shell:theme reloads nothing.
  let wornTheme = null;

  function readPalette(probe) {
    const style = probe.contentWindow.getComputedStyle(probe.contentDocument.documentElement);
    const read = {};
    for (const [key, token] of Object.entries(THEME.paletteTokens)) {
      const value = style.getPropertyValue(token).trim();
      if (value !== "") read[key] = value;
    }
    return Object.keys(read).length === 0 ? null : read;
  }

  function wearTheme(theme, revision) {
    if (!THEME_ID.test(theme)) return;
    const key = `${theme}@${revision}`;
    if (key === wornTheme) return;
    wornTheme = key;
    paletteFrame?.remove();
    paletteFrame = null;
    if (theme === THEME.standard) {
      palette = null;
      postToPty({ type: "terminal:theme", theme: null });
      return;
    }
    // Laid out (not display: none), so every engine resolves the frame's styles, but with no size and unseen.
    const probe = document.createElement("iframe");
    probe.setAttribute("aria-hidden", "true");
    probe.tabIndex = -1;
    probe.style.cssText = "position: absolute; width: 0; height: 0; border: 0; visibility: hidden;";
    document.body.appendChild(probe);
    paletteFrame = probe;
    const probeDocument = probe.contentDocument;
    probeDocument.documentElement.dataset.uiTheme = theme;
    const link = probeDocument.createElement("link");
    link.rel = "stylesheet";
    const bundlePath = `${THEME.bundlePrefix}${theme}/theme.css` + (revision ? `?v=${encodeURIComponent(revision)}` : "");
    link.href = new URL(bundlePath, location.href).href;
    link.addEventListener("load", () => {
      if (paletteFrame !== probe) return;
      palette = readPalette(probe);
      postToPty({ type: "terminal:theme", theme: palette });
    });
    // A theme that cannot be loaded (gone, or unavailable) leaves xterm its own colors, not the last theme's.
    link.addEventListener("error", () => {
      if (paletteFrame !== probe) return;
      probe.remove();
      paletteFrame = null;
      wornTheme = null;
      palette = null;
      postToPty({ type: "terminal:theme", theme: null });
    });
    probeDocument.head.appendChild(link);
  }

  window.addEventListener("message", (event) => {
    const data = event.data;
    if (data === null || typeof data !== "object") return;
    // The shell grants focus to the frame it created, which is this page: pass it on to ttyd.
    if (event.source === window.parent && data.type === "ttyd-focus") focusPty();
    if (event.source === frame.contentWindow && data.type === "terminal:ctrl") setCtrlArmed(data.armed === true);
    // Typing happens in the pty frame, out of this page's sight: its input reports go up to the shell as this
    // page's own would (the multiplayer spec, section 4.3), the way the chat root hands up its nested pages'.
    if (event.source === frame.contentWindow && data.type === "shell:input" && window.parent !== window) {
      window.parent.postMessage({ type: "shell:input" }, "*");
    }
  });
  window.addEventListener("focus", () => connection?.focused());

  if (config.session === null) {
    showEmpty("Open a terminal from the launcher.");
  } else {
    show(config.page);
  }

  if (window.parent !== window) {
    import("__CONTRACT_PATH__")
      .then(({ connectToShell }) => {
        connection = connectToShell({
          capabilities: { navigation: true, closeChord: false },
          onHandshake: (handshake) => takeViewing(handshake.isViewing),
          onNavigate: navigate,
          onShown: focusPty,
          onTheme: wearTheme,
        });
        if (current !== null) connection.location(pathFor(current), document.title);
      })
      .catch((error) => console.warn("[terminal] could not load the shell contract", error));
  }
</script>
</body>
</html>
"""

_EMPTY_TITLE: Final[str] = "Terminal"


class SessionPage(FrozenModel):
    """What the wrapper needs to frame one session; ``model_dump`` is what the page and its API read."""

    name: TmuxSessionName = Field(
        description="The session, which is the terminal's name"
    )
    title: TerminalTitle = Field(description="What the window is called")
    pty_path: str = Field(
        description="The path on the pty origin that attaches to the session"
    )
    pty_label: str = Field(
        description='The pty\'s origin label, or "" while it is not registered'
    )


class PageConfig(FrozenModel):
    """Everything the wrapper's script reads off the document."""

    session: TmuxSessionName | None = Field(
        description="The session the page opened on; None for the bare root"
    )
    page: SessionPage | None = Field(
        description="The session's page, when there is a session"
    )


class NewTerminalRequest(FrozenModel):
    """What a ``new`` launch posts: the one parameter the launch path declares (system/apps/terminal/app.toml)."""

    # The shell posts its envelope fields (client_id, desktop_id, window_path) beside the param; they are ignored here.
    model_config = ConfigDict(extra="ignore")

    workdir: Workdir | None = Field(
        default=None,
        description='The directory the terminal\'s shell starts in; absent or "" for the default',
    )

    @field_validator("workdir", mode="before")
    @classmethod
    def _empty_means_default(cls, value: object) -> object:
        return None if value == "" else value


class NewTerminalResponse(FrozenModel):
    """What a ``new`` launch answers: where the new terminal's page is."""

    path: str = Field(
        description="The path of the new terminal's page on this origin, which a window shows"
    )


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")


# What every route exchanges, which the app's API document publishes and every parse and answer is checked against.
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the page framing one terminal"),
    ("POST", NEW_PATH): RouteModels(
        request_model=NewTerminalRequest, response_model=NewTerminalResponse
    ),
    ("GET", flask_rule_to_openapi_path(SESSION_API_PATH)): RouteModels(
        response_model=SessionPage
    ),
    ("GET", HEALTH_PATH): RouteModels(response_model=HealthResponse),
    ("POST", WINDOW_CLOSED_PATH): RouteModels(
        request_model=WindowClosedHint, success_status=HTTP_NO_CONTENT
    ),
    ("GET", APP_CONTRACT_ROUTE): SchemalessRoute(
        reason="the app contract module, a JavaScript file"
    ),
    ("GET", PAGE_KIT_STYLESHEET_ROUTE): SchemalessRoute(
        reason="the page kit's stylesheet: the design system's tokens and controls, a CSS file"
    ),
    **THEME_STATIC_ROUTE_TABLE,
}


@pure
def closed_window_terminal(hint: WindowClosedHint) -> TmuxSessionName | None:
    """The terminal a closed window showed, from the ``path`` of the shell's hint.

    None for a path with no session (the root, or one naming something that is not a session name).
    """
    raw_name = window_query_value(hint.path, SESSION_QUERY_KEY)
    if raw_name is None:
        return None
    try:
        return TmuxSessionName(raw_name)
    except InvalidTerminalValueError:
        return None


def _session_name(raw: str) -> TmuxSessionName:
    try:
        return TmuxSessionName(raw)
    except InvalidTerminalValueError as e:
        raise UnknownSessionPageError(f"no terminal has the name {raw!r}") from e


@pure
def render_page(config: PageConfig) -> str:
    title = config.page.title if config.page is not None else _EMPTY_TITLE
    # `</` cannot appear inside a script element's text, whatever the JSON quoting says.
    encoded = json.dumps(config.model_dump(mode="json")).replace("</", "<\\/")
    values = {
        "TITLE": html.escape(title),
        "CONFIG_ID": _CONFIG_ELEMENT_ID,
        "CONFIG": encoded,
        "CONTRACT_PATH": APP_CONTRACT_ROUTE,
        "PAGE_KIT_PATH": PAGE_KIT_STYLESHEET_ROUTE,
        "THEME": _THEME_SCRIPT_CONFIG,
        "VIEWER_ARGUMENT": VIEWER_ARGUMENT,
    }
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], _PAGE_TEMPLATE)


def build_pages_app(
    source: TmuxSessionSource,
    registry_path: Path,
    contract_path: Path,
    on_window_closed: Callable[[TmuxSessionName | None], None],
) -> Flask:
    """The pages as the one Flask app the terminal serves: the request guard every app installs ahead of its routes
    (``imbue.app_sdk.request_guard``), then the blueprint ``build_pages_blueprint`` builds from the same arguments."""
    app = Flask(__name__, static_folder=None)
    install_request_guard(app, exempt_rules=frozenset())
    app.register_blueprint(
        build_pages_blueprint(
            source=source,
            registry_path=registry_path,
            contract_path=contract_path,
            on_window_closed=on_window_closed,
        )
    )
    return app


def build_pages_blueprint(
    source: TmuxSessionSource,
    registry_path: Path,
    contract_path: Path,
    # Called for every closed window the shell posts with the terminal the window's path named (None when it
    # named none); the sweeper's ``request_sweep``.
    on_window_closed: Callable[[TmuxSessionName | None], None],
) -> Blueprint:
    """The wrapper page, the ``new`` launch path (a POST answering the new session's page path), the per-session JSON
    the page refreshes from, the health probe, and
    the app contract module at ``contract_path`` (the shell's build output, served from this origin)."""
    blueprint = Blueprint(BLUEPRINT_NAME, __name__)
    register_api_schema_route(
        blueprint,
        DEFAULT_API_SCHEMA_PATH,
        title=APP_DISPLAY_NAME,
        description=APP_DESCRIPTION,
        route_table=ROUTE_TABLE,
    )
    register_workspace_theme_route(blueprint)
    attach_document_policy(blueprint)

    def session_page(name: TmuxSessionName) -> SessionPage:
        listed = next(
            (terminal for terminal in source.list_terminals() if terminal.name == name),
            None,
        )
        record = source.remembered_record(name)
        return SessionPage(
            name=name,
            title=listed.title if listed is not None else derive_terminal_title(name),
            pty_path=pty_path_for_session(
                name, record.workdir if record is not None else None
            ),
            pty_label=read_origin_label(registry_path, PTY_APP_NAME),
        )

    @blueprint.get("/")
    def wrapper_page() -> ResponseReturnValue:
        """The page framing one terminal (``?session=<name>``), or the bare page when no session is named."""
        raw_session = request.args.get(SESSION_QUERY_KEY, "")
        session = _session_name(raw_session) if raw_session != "" else None
        config = PageConfig(
            session=session, page=session_page(session) if session is not None else None
        )
        response = Response(render_page(config), mimetype="text/html")
        response.headers["Cache-Control"] = "no-store"
        return response

    @blueprint.post(NEW_PATH)
    def new_terminal() -> ResponseReturnValue:
        """Open a new terminal (its tmux session, in ``workdir`` when given) and answer the path of its page."""
        created = source.create_terminal(parse_request_body(NewTerminalRequest).workdir)
        return model_response(NewTerminalResponse(path=session_page_path(created.name)))

    @blueprint.get(SESSION_API_PATH)
    def session_json(name: str) -> ResponseReturnValue:
        """One terminal as its page frames it: its title and where on the pty origin it attaches."""
        return model_response(session_page(_session_name(name)))

    @blueprint.get(HEALTH_PATH)
    def health() -> ResponseReturnValue:
        """Whether the app is up."""
        return model_response(HealthResponse(status="ok"))

    @blueprint.post(WINDOW_CLOSED_PATH)
    def window_closed() -> ResponseReturnValue:
        """The shell says a terminal window closed; the terminals no window shows any more are swept now."""
        # The body says which window closed, which is proof a window showed its terminal; what is shown now
        # is still read from the shell.
        on_window_closed(closed_window_terminal(parse_request_body(WindowClosedHint)))
        return "", HTTP_NO_CONTENT

    @blueprint.get(APP_CONTRACT_ROUTE)
    def app_contract() -> ResponseReturnValue:
        """The app contract module: how the page talks to the shell framing it."""
        if not contract_path.is_file():
            return error_response(
                f"the workspace shell's frontend is not built: {contract_path} is missing",
                HTTP_NOT_FOUND,
            )
        # Flask resolves a relative path against the app's own directory, not the cwd the path names.
        return send_file(contract_path.absolute(), mimetype="text/javascript")

    @blueprint.get(PAGE_KIT_STYLESHEET_ROUTE)
    def page_kit_stylesheet() -> ResponseReturnValue:
        """The page kit's stylesheet, which the shell builds beside the app contract: the design system's tokens and
        controls for this plain page."""
        stylesheet_path = contract_path.parent / PAGE_KIT_STYLESHEET_NAME
        if not stylesheet_path.is_file():
            return error_response(
                f"the workspace shell's frontend is not built: {stylesheet_path} is missing",
                HTTP_NOT_FOUND,
            )
        return send_file(stylesheet_path.absolute(), mimetype="text/css")

    @blueprint.errorhandler(UnknownSessionPageError)
    def answer_unknown_session(error: UnknownSessionPageError) -> ResponseReturnValue:
        return error_response(str(error), HTTP_NOT_FOUND)

    @blueprint.errorhandler(InvalidTerminalValueError)
    def answer_invalid_value(error: InvalidTerminalValueError) -> ResponseReturnValue:
        return error_response(str(error), HTTP_BAD_REQUEST)

    @blueprint.errorhandler(TerminalAppError)
    def answer_terminal_error(error: TerminalAppError) -> ResponseReturnValue:
        # The app's own failures (tmux refusing, the store unreadable) answer a detail body rather than Flask's bare 500.
        logger.opt(exception=error).error("Failed to serve a terminal page request")
        return error_response(str(error), HTTP_INTERNAL_ERROR)

    return blueprint
