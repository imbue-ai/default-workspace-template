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

from terminal_app.dispatch import (
    ENDED_MISSING_FOLDER,
    ENDED_NOT_STARTED,
    ENDED_WITH_ERROR,
)
from terminal_app.errors import (
    InvalidTerminalValueError,
    TerminalAppError,
    TerminalStoreError,
    TerminalStoreVersionError,
    TmuxCommandError,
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
    r"__(TITLE|CONFIG_ID|CONFIG|CONTRACT_PATH|PAGE_KIT_PATH|THEME|VIEWER_ARGUMENT"
    r"|ENDED_NOT_STARTED|ENDED_WITH_ERROR|ENDED_MISSING_FOLDER)__"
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
  body { display: flex; flex-direction: column; height: 100%; height: 100svh; margin: 0; background: var(--term-background, #2b2b2b); color: var(--color-content-inverse, #fffdfa); font-family: var(--font-sans, system-ui, sans-serif); }
  iframe { display: block; flex: 1 1 0; min-height: 0; width: 100%; border: 0; }
  #empty { display: flex; flex: 1 1 0; align-items: center; justify-content: center; color: var(--color-content-inverse-subtle); }
  /* Why the terminal ended, in place of the frame and ttyd's own "Connection Closed". */
  #ended { display: flex; flex: 1 1 0; flex-direction: column; align-items: center; justify-content: center; gap: 12px; padding: 24px; text-align: center; font-size: 14px; }
  #ended p { margin: 0; max-width: 36em; }
  #ended-cause { color: #aaa; }
  #ended .actions { display: flex; justify-content: center; gap: 8px; }
  #ended-ask-failure .actions { margin-top: 8px; }
  #ended button { padding: 6px 14px; border: 1px solid #444; border-radius: 6px; background: #1c1c1c; color: #ddd; font: 13px system-ui, sans-serif; cursor: pointer; }
  #ended details { max-width: 36em; font-size: 12px; color: #888; }
  #ended summary { cursor: pointer; }
  #ended pre { white-space: pre-wrap; word-break: break-word; text-align: left; }
  /* The phone's key strip: the keys a soft keyboard lacks, under the terminal and so above the keyboard. Each key is
     a touch target on the inverse surface. */
  #keys { display: none; flex: none; gap: 6px; padding: 6px; background: var(--color-surface-inverse); touch-action: manipulation; user-select: none; -webkit-user-select: none; -webkit-tap-highlight-color: transparent; }
  #keys button { flex: 1 1 0; min-width: 0; height: var(--control-touch); padding: 0; }
  /* A finger on a phone-sized page, by the shell's phone rule: a mouse-driven desktop window that small never gets it. */
  @media (pointer: coarse) and (max-width: 500px) and (max-height: 1000px), (pointer: coarse) and (max-height: 500px) and (max-width: 1000px) { #keys { display: flex; } }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<iframe id="pty" title="Terminal" hidden sandbox="allow-scripts allow-same-origin allow-forms allow-popups" allow="clipboard-read; clipboard-write"></iframe>
<div id="empty" class="type-body" hidden></div>
<div id="ended" hidden>
  <p id="ended-message"></p>
  <p id="ended-cause" hidden></p>
  <div class="actions">
    <button type="button" id="ended-retry" hidden>Try again</button>
    <button type="button" id="ended-new" hidden>Start a new terminal</button>
    <button type="button" id="ended-ask" hidden>Ask an agent to fix this</button>
  </div>
  <details id="ended-details" hidden><summary>See details</summary><pre id="ended-details-text"></pre></details>
  <div id="ended-ask-failure" role="alert" hidden>
    <p id="ended-ask-failure-message"></p>
    <details id="ended-ask-failure-details" hidden><summary>See details</summary><pre id="ended-ask-failure-details-text"></pre></details>
    <div class="actions">
      <button type="button" id="ended-draft" hidden>Draft it in a chat</button>
      <button type="button" id="ended-report" hidden>Report a bug</button>
    </div>
  </div>
</div>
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
  const ended = document.getElementById("ended");
  const endedRetry = document.getElementById("ended-retry");
  const endedAsk = document.getElementById("ended-ask");
  const endedNew = document.getElementById("ended-new");
  const endedDraft = document.getElementById("ended-draft");
  const endedReport = document.getElementById("ended-report");
  const keys = document.getElementById("keys");
  const ctrlKey = keys.querySelector("[data-ctrl]");
  let current = config.session;
  // The shell connection and the contract's askAgentToFix, once a framed page has loaded the contract; an unframed
  // page loads neither.
  let connection = null;
  let askAgentToFix = null;
  let withAskFailure = null;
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
    ended.hidden = true;
    empty.textContent = message;
    empty.hidden = false;
  }

  // What the pty page says the terminal ended for (dispatch.py's kinds), and what the person can do about it.
  // The user's own exit sends nothing, so ttyd's overlay, which reconnects, stays the answer to that. An ending that
  // owes the person more help than its own buttons give (``isHelpOwed``) offers an agent, told what failed
  // (``whatFailed``, read when the ending is shown).
  const NOT_STARTED = {
    message: "This terminal couldn't start. Try again.",
    cause: "",
    actions: ["retry"],
    isHelpOwed: true,
    whatFailed: () => `The terminal ${current} couldn't start`,
  };
  const ENDINGS = {
    "__ENDED_NOT_STARTED__": NOT_STARTED,
    "__ENDED_WITH_ERROR__": {
      message: "This terminal closed.",
      cause: "",
      actions: ["new"],
      isHelpOwed: true,
      whatFailed: () => `The terminal ${current} closed with an error`,
    },
    "__ENDED_MISSING_FOLDER__": {
      message: "This terminal closed.",
      cause: "This terminal's folder no longer exists, so it can't open.",
      actions: ["new"],
      isHelpOwed: false,
    },
  };
  let endedActions = [];
  let endedDetail = "";
  let endedSentence = "";
  let endedWhatFailed = null;
  // An ask belongs to the ending it was made about (counted by showEnding) and to its press: an answer for an
  // earlier ending or an earlier press changes nothing on screen.
  let endingCount = 0;
  let askPresses = 0;
  let askingAbout = null;
  let askFailure = null;

  function showEnding(ending, detail) {
    frame.hidden = true;
    keys.hidden = true;
    empty.hidden = true;
    endedActions = ending.actions;
    endedDetail = detail;
    endedSentence = ending.cause === "" ? ending.message : `${ending.message} ${ending.cause}`;
    endedWhatFailed = ending.isHelpOwed ? ending.whatFailed() : null;
    document.getElementById("ended-message").textContent = ending.message;
    const cause = document.getElementById("ended-cause");
    cause.textContent = ending.cause;
    cause.hidden = ending.cause === "";
    endedRetry.hidden = !endedActions.includes("retry");
    endedNew.hidden = !endedActions.includes("new");
    endingCount += 1;
    showAskFailure(null);
    syncAskButton();
    syncShellButtons();
    document.getElementById("ended-details-text").textContent = detail;
    document.getElementById("ended-details").hidden = detail === "";
    ended.hidden = false;
  }

  // The agent is what an ending that owes help offers, once the shell's handshake says one can be asked. An ask
  // refused with a failure that owes help offers the same request as a draft, and the bug report where the shell's
  // embedder opens one; an ask nothing answered is asked again. No shell means no bug report either, so there is
  // none to show in the agent's place.
  function syncShellButtons() {
    const isAskRefused = askFailure?.isHelpOwed === true;
    endedAsk.hidden = endedWhatFailed === null || connection === null || !connection.hasShell();
    endedDraft.hidden = !isAskRefused;
    endedReport.hidden = !isAskRefused || !connection.canReportBug();
  }

  function endedFix() {
    return { whatFailed: endedWhatFailed, details: endedDetail || null };
  }

  // The kind comes from the pty's output, so only ENDINGS' own keys count (not "constructor" and the like).
  function showEnded(kind, detail) {
    showEnding(Object.hasOwn(ENDINGS, kind) ? ENDINGS[kind] : ENDINGS["__ENDED_WITH_ERROR__"], detail);
  }

  endedRetry.addEventListener("click", () => {
    ended.hidden = true;
    frame.hidden = false;
    keys.hidden = false;
    // The same address again: a fresh connection runs the dispatch again.
    frame.src = frame.src;
  });
  function syncAskButton() {
    const isAsking = askingAbout === endingCount;
    endedAsk.disabled = isAsking;
    endedAsk.textContent = isAsking ? "Asking an agent…" : "Ask an agent to fix this";
  }

  // Under the ending when the shell says the chat could not open.
  function showAskFailure(failure) {
    askFailure = failure;
    document.getElementById("ended-ask-failure").hidden = failure === null;
    document.getElementById("ended-ask-failure-message").textContent = failure?.message ?? "";
    document.getElementById("ended-ask-failure-details").hidden = !failure?.details;
    document.getElementById("ended-ask-failure-details-text").textContent = failure?.details ?? "";
    syncShellButtons();
  }

  endedAsk.addEventListener("click", async () => {
    const askedAbout = endingCount;
    askPresses += 1;
    const press = askPresses;
    askingAbout = askedAbout;
    showAskFailure(null);
    syncAskButton();
    const showOutcome = (outcome) => {
      if (endingCount === askedAbout && askPresses === press) showAskFailure(outcome.isOpened ? null : outcome.failure);
    };
    const outcome = await askAgentToFix(connection, endedFix(), { showsOutcome: true, onLateAnswer: showOutcome });
    if (askingAbout === askedAbout && askPresses === press) askingAbout = null;
    syncAskButton();
    showOutcome(outcome);
  });
  // The shell tells a draft that could not be made itself.
  endedDraft.addEventListener("click", () => void askAgentToFix(connection, endedFix(), { showsOutcome: true }, "draft"));
  // One Report a bug files the ending and the refused ask's failure together.
  endedReport.addEventListener("click", () =>
    connection.reportBug(withAskFailure({ message: endedSentence, details: endedDetail || null }, askFailure)),
  );
  endedNew.addEventListener("click", async () => {
    endedNew.disabled = true;
    try {
      const response = await fetch("new", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      if (!response.ok) throw new Error(`HTTP ${response.status} ${(await response.text()).trim()}`);
      navigate((await response.json()).path);
    } catch (error) {
      showEnding(
        {
          message: "A new terminal couldn't be opened. Try again.",
          cause: "",
          actions: ["new"],
          isHelpOwed: true,
          whatFailed: () => "A new terminal couldn't be opened",
        },
        String(error?.message ?? error),
      );
    } finally {
      endedNew.disabled = false;
    }
  });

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
      ended.hidden = true;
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
      showEmpty("There is no terminal named " + session + ". Open a terminal from the launcher.");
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
    if (event.source === frame.contentWindow && data.type === "terminal:ended") {
      showEnded(String(data.kind), typeof data.detail === "string" ? data.detail : "");
    }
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
      .then((contract) => {
        askAgentToFix = contract.askAgentToFix;
        withAskFailure = contract.withAskFailure;
        connection = contract.connectToShell({
          capabilities: { navigation: true, closeChord: false },
          onHandshake: (handshake) => {
            takeViewing(handshake.isViewing);
            syncShellButtons();
          },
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

# A terminal's window whose page could not be served gets a page of ours in its place: the sentence, what can be done
# about it, and the raw reason behind "See details" (filled by ``render_failure_page``).
_FAILURE_PAGE_TEMPLATE: Final[str] = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Terminal</title>
<style>
  html { height: 100%; }
  body { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; box-sizing: border-box; height: 100%; height: 100dvh; margin: 0; padding: 24px; background: #000; color: #ddd; font: 14px system-ui, sans-serif; text-align: center; }
  p { margin: 0; max-width: 36em; }
  .actions { display: flex; justify-content: center; gap: 8px; }
  [data-ask-failure] .actions { margin-top: 8px; }
  button { padding: 6px 14px; border: 1px solid #444; border-radius: 6px; background: #1c1c1c; color: #ddd; font: 13px system-ui, sans-serif; cursor: pointer; }
  details { max-width: 36em; font-size: 12px; color: #888; }
  summary { cursor: pointer; }
  pre { white-space: pre-wrap; word-break: break-word; text-align: left; }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<p class="failure-message">__MESSAGE__</p>
<div class="actions" data-page-actions>
  <button type="button" data-action="retry"__RETRY_HIDDEN__>Try again</button>
  <button type="button" data-action="ask" hidden>Ask an agent to fix this</button>
  <button type="button" data-action="report" hidden>Report a bug</button>
</div>
<details><summary>See details</summary><pre>__DETAILS__</pre></details>
<div data-ask-failure role="alert" hidden>
  <p data-ask-failure-message></p>
  <details data-ask-failure-details hidden><summary>See details</summary><pre></pre></details>
  <div class="actions" data-ask-failure-actions>
    <button type="button" data-action="draft" hidden>Draft it in a chat</button>
  </div>
</div>
<script type="application/json" id="terminal-failure">__CONFIG__</script>
<script>
  document.querySelector('[data-action="retry"]').addEventListener("click", () => location.reload());
</script>
<script type="module">
  import { askAgentToFix, connectToShell, withAskFailure } from "__CONTRACT_PATH__";
  const config = JSON.parse(document.getElementById("terminal-failure").textContent);
  const ask = document.querySelector('[data-action="ask"]');
  const draft = document.querySelector('[data-action="draft"]');
  const report = document.querySelector('[data-action="report"]');
  let askPresses = 0;
  let shownFailure = null;
  const connection = connectToShell({ onHandshake: syncShellButtons });
  // A failure that owes help offers the agent, once the shell's handshake says one can be asked. The bug report
  // (where the shell's embedder opens one) stands in the agent's place when the page names nothing to ask one, and
  // beside the draft of the same request once an ask was refused with a failure that owes help; an ask nothing
  // answered is asked again.
  function syncShellButtons() {
    const isAgentOffered = config.is_help_owed && config.agent_fix !== null && connection.hasShell();
    const isAskRefused = shownFailure?.isHelpOwed === true;
    ask.hidden = !isAgentOffered;
    draft.hidden = !isAskRefused;
    const reportRow = isAskRefused ? "[data-ask-failure-actions]" : "[data-page-actions]";
    document.querySelector(reportRow).append(report);
    report.hidden = !config.is_help_owed || (isAgentOffered && !isAskRefused) || !connection.canReportBug();
  }
  function agentFix() {
    return { whatFailed: config.agent_fix.what_failed, details: config.agent_fix.details };
  }
  const askFailure = document.querySelector("[data-ask-failure]");
  const askFailureDetails = document.querySelector("[data-ask-failure-details]");
  function showAskFailure(failure) {
    shownFailure = failure;
    askFailure.hidden = failure === null;
    document.querySelector("[data-ask-failure-message]").textContent = failure?.message ?? "";
    askFailureDetails.hidden = !failure?.details;
    askFailureDetails.querySelector("pre").textContent = failure?.details ?? "";
    syncShellButtons();
  }
  // Pending until the shell says the chat opened; a failure comes back under the button, and an answer the shell
  // sends after a restart settled the ask replaces it unless the button was pressed again since.
  ask.addEventListener("click", async () => {
    askPresses += 1;
    const press = askPresses;
    ask.disabled = true;
    ask.textContent = "Asking an agent…";
    showAskFailure(null);
    const show = (outcome) => {
      if (askPresses === press) showAskFailure(outcome.isOpened ? null : outcome.failure);
    };
    const outcome = await askAgentToFix(connection, agentFix(), { showsOutcome: true, onLateAnswer: show });
    if (askPresses === press) {
      ask.disabled = false;
      ask.textContent = "Ask an agent to fix this";
    }
    show(outcome);
  });
  // The shell tells a draft that could not be made itself.
  draft.addEventListener("click", () => void askAgentToFix(connection, agentFix(), { showsOutcome: true }, "draft"));
  // The report carries what this page says and what its "See details" holds, and a refused ask's failure.
  report.addEventListener("click", () => {
    const details = document.querySelector("details pre").textContent;
    const page = { message: document.querySelector(".failure-message").textContent, details: details || null };
    connection.reportBug(withAskFailure(page, shownFailure));
  });
</script>
</body>
</html>
"""
_FAILURE_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(r"__(MESSAGE|RETRY_HIDDEN|DETAILS|CONFIG|CONTRACT_PATH)__")


class AgentFix(FrozenModel):
    """What "Ask an agent to fix this" hands an agent: the app contract's ``AgentFixRequest``."""

    what_failed: str = Field(description="A sentence stem saying what failed")
    details: str = Field(description="What went wrong underneath it, verbatim")


class PageFailure(FrozenModel):
    """What a terminal window is shown in place of a page that could not be served."""

    message: str = Field(description="Our sentence")
    details: str = Field(description="The raw reason, behind See details")
    is_retryable: bool = Field(description="Whether a Try again (a reload) can help")
    agent_fix: AgentFix | None = Field(description="What an agent is asked to fix; None where none can be asked")
    is_help_owed: bool = Field(
        description="Whether the failure owes the person more help than its sentence and Try again give: "
        "the agent, or a bug report where none can be asked"
    )
    status: int = Field(description="The HTTP status the page is answered with")


@pure
def page_failure(error: TerminalAppError, raw_session: str) -> PageFailure:
    """What a terminal window shows for ``error``, raised serving the page of the session named ``raw_session``."""
    details = str(error)
    match error:
        case UnknownSessionPageError():
            return PageFailure(
                message=f"There is no terminal named {raw_session}. Open a terminal from the launcher.",
                details=details,
                is_retryable=False,
                agent_fix=None,
                is_help_owed=False,
                status=HTTP_NOT_FOUND,
            )
        case TmuxCommandError():
            # Every agent runs in this same tmux server, so none could answer while it does not, and Try again is
            # the whole remedy the page offers.
            return PageFailure(
                message="Terminals aren't responding in this workspace right now. Try again in a moment.",
                details=details,
                is_retryable=True,
                agent_fix=None,
                is_help_owed=False,
                status=HTTP_INTERNAL_ERROR,
            )
        case TerminalStoreVersionError():
            return PageFailure(
                message="This workspace's saved terminals were written by a newer version of the workspace's "
                "software (for example before an update was rolled back), so terminals can't open.",
                details=details,
                is_retryable=False,
                agent_fix=AgentFix(
                    what_failed="The Terminal app can't open terminals: this workspace's saved terminals were "
                    "written by a newer version of the app",
                    details=details,
                ),
                is_help_owed=True,
                status=HTTP_INTERNAL_ERROR,
            )
        case TerminalStoreError():
            return PageFailure(
                message="This workspace's saved terminals can't be read, so terminals can't open.",
                details=details,
                is_retryable=False,
                agent_fix=AgentFix(
                    what_failed="The Terminal app can't open terminals: it can't read this workspace's saved "
                    "terminals",
                    details=details,
                ),
                is_help_owed=True,
                status=HTTP_INTERNAL_ERROR,
            )
        case _:
            return PageFailure(
                message="This terminal couldn't be opened. Try again.",
                details=details,
                is_retryable=True,
                agent_fix=AgentFix(
                    what_failed=f"The terminal {raw_session} couldn't be opened"
                    if raw_session != ""
                    else "A terminal couldn't be opened",
                    details=details,
                ),
                is_help_owed=True,
                status=HTTP_INTERNAL_ERROR,
            )


@pure
def render_failure_page(failure: PageFailure) -> str:
    config = {
        "agent_fix": None if failure.agent_fix is None else failure.agent_fix.model_dump(mode="json"),
        "is_help_owed": failure.is_help_owed,
    }
    # `</` cannot appear inside a script element's text, whatever the JSON quoting says.
    encoded = json.dumps(config).replace("</", "<\\/")
    values = {
        "MESSAGE": html.escape(failure.message),
        "RETRY_HIDDEN": "" if failure.is_retryable else " hidden",
        "DETAILS": html.escape(failure.details),
        "CONFIG": encoded,
        "CONTRACT_PATH": APP_CONTRACT_ROUTE,
    }
    return _FAILURE_PLACEHOLDER.sub(lambda match: values[match.group(1)], _FAILURE_PAGE_TEMPLATE)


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
        "ENDED_NOT_STARTED": ENDED_NOT_STARTED,
        "ENDED_WITH_ERROR": ENDED_WITH_ERROR,
        "ENDED_MISSING_FOLDER": ENDED_MISSING_FOLDER,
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

    def is_window_page_request() -> bool:
        return request.endpoint == f"{BLUEPRINT_NAME}.{wrapper_page.__name__}"

    def failure_page(error: TerminalAppError) -> ResponseReturnValue:
        """A page of ours for a window whose page could not be served: a JSON body would be the whole window."""
        failure = page_failure(error, request.args.get(SESSION_QUERY_KEY, ""))
        response = Response(render_failure_page(failure), status=failure.status, mimetype="text/html")
        response.headers["Cache-Control"] = "no-store"
        return response

    @blueprint.errorhandler(UnknownSessionPageError)
    def answer_unknown_session(error: UnknownSessionPageError) -> ResponseReturnValue:
        if is_window_page_request():
            return failure_page(error)
        return error_response(str(error), HTTP_NOT_FOUND)

    @blueprint.errorhandler(InvalidTerminalValueError)
    def answer_invalid_value(error: InvalidTerminalValueError) -> ResponseReturnValue:
        return error_response(str(error), HTTP_BAD_REQUEST)

    @blueprint.errorhandler(TerminalAppError)
    def answer_terminal_error(error: TerminalAppError) -> ResponseReturnValue:
        # The app's own failures (tmux refusing, the store unreadable) answer a detail body rather than Flask's bare 500.
        logger.opt(exception=error).error("Failed to serve a terminal page request")
        if is_window_page_request():
            return failure_page(error)
        return error_response(str(error), HTTP_INTERNAL_ERROR)

    return blueprint
