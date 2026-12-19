"""The script the terminal adds to ttyd's page on the pty origin, so the wrapper's phone keys reach xterm.

The wrapper page (``pages.py``) is on another origin than ttyd, so its key strip can only ``postMessage`` into the
pty frame. The patched web client the imbue-mngr-ttyd package ships exposes its xterm terminal as ``window.term``;
this script, inserted into that client when it is installed, listens for the wrapper's messages and feeds xterm:

- ``{type: "terminal:key", key, ctrl}`` sends ``key`` (``Escape``, ``Tab``, or an arrow) as the escape sequence
  xterm itself sends for it, honoring the application cursor mode for arrows and ``ctrl`` as xterm's Ctrl modifier.
- ``{type: "terminal:theme", theme}`` sets xterm's colors to the workspace theme's palette (null puts back xterm's
  own), applied once ``window.term`` exists.
- ``{type: "terminal:ctrl", armed}`` arms (or disarms) a one-shot Ctrl for the next key typed on the keyboard.
  Every way xterm turns typing into input (keydown, keypress, the input event, IME composition, and the textarea
  diffing a soft keyboard's keyCode 229 goes through) ends in the core service's ``triggerDataEvent``, so the
  script wraps that one method while Ctrl is armed; the next single character typed is sent as its control
  character, and the script posts ``{type: "terminal:ctrl", armed: false}`` back to the wrapper so its Ctrl key
  releases. ``triggerDataEvent`` is xterm's internal API, not its public one, so a client whose xterm lacks it
  keeps the strip's own keys working and warns that typed keys will not take the Ctrl.

A dispatch script that ends the terminal for a reason the person should be told prints a private OSC sequence first
(``TERMINAL_ENDED_OSC``: a kind and a base64 detail); the script registers a handler for it with xterm's parser
and posts ``{type: "terminal:ended", kind, detail}`` to the wrapper, which shows the reason in place of ttyd's
"Connection Closed".

A tap on the terminal (a touch that ends where it started, quickly) focuses xterm from that touch's own handler.
iOS raises the soft keyboard only for a focus made inside a user gesture in the focused element's own frame, so
the wrapper's posted ``ttyd-focus`` (which the patched client already handles) cannot raise it; this can.

The textarea xterm types into gets ``autocomplete="off"`` as soon as xterm makes it, on every device and whoever
frames the page (the wrapper, or the chat's terminal back face), so a phone's keyboard sends each key as it is
pressed rather than holding a word back for its suggestions.

Typing happens here, on the pty's origin, and never reaches the wrapper's window, so the app contract the wrapper
binds cannot see it. This script reports it instead, as the contract does for a page's own input: a pointer press
or a key posts ``{type: "shell:input"}`` to the wrapper at most once per 20 seconds, and the wrapper hands it up to
the shell, whose presence heartbeat reads activity off it (the multiplayer spec, section 4.3).
"""

from typing import Final

from imbue.imbue_common.pure import pure

from terminal_app.errors import ClientHasNoBodyCloseError

# A terminal that ends for a reason the person should be told prints this private OSC sequence before its dispatch
# script exits (dispatch.py): ``ESC ] <code> ; <kind> ; <base64 of the detail> BEL``.
TERMINAL_ENDED_OSC: Final[int] = 7790

# The script's text inside a <script> element: it must never contain a closing script tag.
PTY_PAGE_SCRIPT: Final[str] = r"""
(() => {
  "use strict";
  const TERMINAL_ENDED_OSC = __TERMINAL_ENDED_OSC__;
  const ARROW_FINALS = new Map([["ArrowUp", "A"], ["ArrowDown", "B"], ["ArrowRight", "C"], ["ArrowLeft", "D"]]);
  const PLAIN_KEYS = new Map([["Escape", "\x1b"], ["Tab", "\t"]]);
  // xterm's own Ctrl mapping (its keyboard evaluator) for the keys that are not letters.
  const CTRL_CODES = new Map([
    ["@", 0], [" ", 0], ["2", 0], ["[", 27], ["3", 27], ["\\", 28], ["4", 28], ["]", 29], ["5", 29],
    ["^", 30], ["6", 30], ["_", 31], ["7", 31], ["/", 31], ["?", 127], ["8", 127],
  ]);
  // A touch that moves further or lasts longer is a scroll or a selection, not a tap.
  const TAP_SLOP_PX = 10;
  const TAP_MAX_MS = 500;
  // How often at most this frame reports input to the wrapper: the app contract's own interval.
  const INPUT_REPORT_INTERVAL_MS = 20000;
  const isFramed = window.parent !== window;
  let lastInputReportAt = 0;

  function reportInput() {
    const now = Date.now();
    if (now - lastInputReportAt < INPUT_REPORT_INTERVAL_MS) return;
    lastInputReportAt = now;
    window.parent.postMessage({ type: "shell:input" }, "*");
  }
  let isCtrlArmed = false;
  let wrappedService = null;
  let isCtrlUnsupportedWarned = false;
  let touchStart = null;

  function withCtrl(char) {
    const upper = char.toUpperCase();
    if (upper.length === 1 && upper >= "A" && upper <= "Z") return String.fromCharCode(upper.charCodeAt(0) - 64);
    const code = CTRL_CODES.get(char);
    return code === undefined ? char : String.fromCharCode(code);
  }

  function sequenceFor(term, key, isCtrl) {
    const plain = PLAIN_KEYS.get(key);
    if (plain !== undefined) return plain;
    const final = ARROW_FINALS.get(key);
    if (final === undefined) return null;
    if (isCtrl) return "\x1b[1;5" + final;
    return (term.modes.applicationCursorKeysMode ? "\x1bO" : "\x1b[") + final;
  }

  function releaseCtrl() {
    isCtrlArmed = false;
    if (isFramed) window.parent.postMessage({ type: "terminal:ctrl", armed: false }, "*");
  }

  function applyCtrlToTypedKeys(term) {
    const service = term._core?.coreService;
    if (service !== undefined && service === wrappedService) return;
    if (typeof service?.triggerDataEvent !== "function") {
      if (!isCtrlUnsupportedWarned) {
        console.warn("[terminal] this xterm has no triggerDataEvent: Ctrl applies to the key strip only");
      }
      isCtrlUnsupportedWarned = true;
      return;
    }
    const send = service.triggerDataEvent.bind(service);
    service.triggerDataEvent = (data, wasUserInput) => {
      if (isCtrlArmed && wasUserInput === true && typeof data === "string" && [...data].length === 1) {
        releaseCtrl();
        return send(withCtrl(data), wasUserInput);
      }
      return send(data, wasUserInput);
    };
    wrappedService = service;
  }

  // The workspace theme's palette (``{type: "terminal:theme", theme}``, null for xterm's own colors). xterm may
  // not exist yet when the wrapper sends it, so it is kept and applied once ``window.term`` appears.
  const THEME_RETRY_MS = 200;
  const THEME_RETRY_LIMIT = 50;
  let ownTheme = null;
  // The newest palette asked for; one retry chain at a time applies it, so an older one never lands after it.
  let pendingTheme = null;
  let themeTimer = null;
  let themeRetries = 0;
  function applyTheme(theme) {
    pendingTheme = theme;
    if (themeTimer !== null) return;
    themeRetries = 0;
    applyPendingTheme();
  }
  function applyPendingTheme() {
    themeTimer = null;
    const term = window.term;
    if (term === undefined) {
      if (themeRetries >= THEME_RETRY_LIMIT) {
        console.warn("[terminal] gave up waiting for the terminal to apply the workspace theme's palette");
        return;
      }
      themeRetries += 1;
      themeTimer = setTimeout(applyPendingTheme, THEME_RETRY_MS);
      return;
    }
    if (ownTheme === null) ownTheme = { ...(term.options.theme ?? {}) };
    term.options.theme = pendingTheme === null ? ownTheme : { ...ownTheme, ...pendingTheme };
  }

  // A phone's keyboard holds each word back to offer suggestions unless told not to, and a terminal needs every
  // key at once. Of the attributes that could say so, Chromium on Android reads only autocomplete="off" as the
  // keyboard's no-suggestions flag (TYPE_TEXT_FLAG_NO_SUGGESTIONS); the autocorrect, autocapitalize and spellcheck
  // xterm already sets on its textarea do not reach it. xterm has no event for its textarea appearing, so the page
  // is watched for added nodes: that covers a terminal that opens after this script runs and one opened again later.
  let quietTextarea = null;
  function turnOffKeyboardSuggestions() {
    const textarea = window.term?.textarea;
    if (textarea === undefined || textarea === quietTextarea) return;
    textarea.setAttribute("autocomplete", "off");
    quietTextarea = textarea;
  }
  new MutationObserver(turnOffKeyboardSuggestions).observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
  turnOffKeyboardSuggestions();

  window.addEventListener("message", (event) => {
    if (!isFramed || event.source !== window.parent) return;
    const data = event.data;
    if (data !== null && typeof data === "object" && data.type === "terminal:theme") {
      applyTheme(data.theme !== null && typeof data.theme === "object" ? data.theme : null);
      return;
    }
    const term = window.term;
    if (data === null || typeof data !== "object" || term === undefined) return;
    if (data.type === "terminal:ctrl") {
      isCtrlArmed = data.armed === true;
      if (isCtrlArmed) applyCtrlToTypedKeys(term);
    } else if (data.type === "terminal:key") {
      const sequence = sequenceFor(term, data.key, data.ctrl === true);
      if (sequence === null) return;
      isCtrlArmed = false;
      term.input(sequence, true);
    }
  });

  if (isFramed) {
    for (const type of ["pointerdown", "keydown"]) {
      window.addEventListener(type, reportInput, { capture: true, passive: true });
    }
  }

  function decodeDetail(encoded) {
    try {
      return new TextDecoder().decode(Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0)));
    } catch (_) {
      return "";
    }
  }

  function reportEndsTo(term) {
    if (term?.parser?.registerOscHandler === undefined) {
      console.warn("[terminal] this xterm has no OSC handlers: a terminal's end is not told to the wrapper");
      return;
    }
    term.parser.registerOscHandler(TERMINAL_ENDED_OSC, (data) => {
      const separator = data.indexOf(";");
      const kind = separator < 0 ? data : data.slice(0, separator);
      const detail = separator < 0 ? "" : decodeDetail(data.slice(separator + 1));
      if (isFramed) window.parent.postMessage({ type: "terminal:ended", kind, detail }, "*");
      return true;
    });
  }

  // The client may create its terminal after this script runs: the handler is registered the moment it is set, so
  // nothing the pty prints first can miss it.
  if (window.term !== undefined) {
    reportEndsTo(window.term);
  } else {
    let created;
    Object.defineProperty(window, "term", {
      configurable: true,
      get: () => created,
      set: (term) => {
        created = term;
        reportEndsTo(term);
      },
    });
  }

  window.addEventListener("touchstart", (event) => {
    const touch = event.touches[0];
    touchStart = event.touches.length === 1 ? { x: touch.clientX, y: touch.clientY, at: event.timeStamp } : null;
  }, { capture: true, passive: true });

  window.addEventListener("touchend", (event) => {
    const start = touchStart;
    touchStart = null;
    const touch = event.changedTouches[0];
    if (start === null || touch === undefined || event.touches.length !== 0) return;
    const isTap = Math.hypot(touch.clientX - start.x, touch.clientY - start.y) <= TAP_SLOP_PX
      && event.timeStamp - start.at <= TAP_MAX_MS;
    if (isTap) window.term?.focus();
  }, { capture: true, passive: true });
})();
""".replace("__TERMINAL_ENDED_OSC__", str(TERMINAL_ENDED_OSC))

_SCRIPT_TAG: Final[bytes] = f"<script>{PTY_PAGE_SCRIPT}</script>".encode()
_BODY_CLOSE: Final[bytes] = b"</body>"


@pure
def add_pty_page_script(client_html: bytes) -> bytes:
    """The web client with the script inserted before its closing body tag; raises ClientHasNoBodyCloseError for a
    client with none."""
    index = client_html.rfind(_BODY_CLOSE)
    if index < 0:
        raise ClientHasNoBodyCloseError("The ttyd web client has no closing body tag")
    return client_html[:index] + _SCRIPT_TAG + client_html[index:]
