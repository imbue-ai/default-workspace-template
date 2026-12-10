"""Small server that holds a registered service in a labeled "preview" frame.

A pre-merge preview is just another registered service served raw at its own
browser origin, so by default it renders as a bare window -- visually
indistinguishable from the live interface. This server wraps that inner
service in a page that holds it on a stage inside a pale frame, so the window
reads as a preview: of a *proposed change* (``--kind change``), or of an early
*UI sketch* of an app that is not built yet (``--kind mock``). The window's
title says which (``preview_frame.frame_window_title``); the frame itself
carries no text.

A frame given ``--chat-id`` (the chat that put it up) carries the user's two
answers as buttons in a bar under the stage. The confirming one ("Looks good,
build it" for a sketch, "Looks good, apply it" for a change) POSTs to this
server, which sends that message to the chat as whoever clicked it (passing on
the ``X-Imbue-Identity`` header the request came with); "Request changes" asks
the shell to bring that chat forward. A sketch's page reports its controls that
are not built: the one the pointer or keyboard focus is on, which this page
labels "Not built yet" in a tooltip above it, and one that was used, which it
answers with a callout by the click. How a send went is a toast over the stage.

The page wears the workspace's design system as any plain-HTML app page does:
it loads the page kit the shell builds, and this server serves the kit, the
workspace's themes, the workspace colour's keys and the design fonts from its
own origin.

It is deliberately service-agnostic. Given any inner service name already
registered via ``forward_port.py``, plus what it shows, it serves the frame
page -- so the same mechanism can wrap a preview of any service, not just the
system interface itself.

The wrapper itself is registered as its own service, so it is served at its
own origin too. Every service origin prefixes the service's registered origin
label (``<name>-<rand>``, minted by ``forward_port``) as one hostname label on
the workspace host, and the workspace host cannot be known server-side -- so
the wrapper looks the inner service's label up in the app registry on each
request, and the page's JavaScript derives the inner iframe's ``src`` from
``location.host`` by swapping the wrapper's own leading label for that label.
A share routes only registered labels, never a bare service name.

It runs from the root venv, from the repo root (where the page kit and the
themes are read from); ``serve_isolated_instance`` launches it by its path under
its own interpreter. The Flask server itself is ``preview_wrapper_app``. To run
it by hand:

    uv run --no-sync .agents/shared/scripts/agents_shared/preview_wrapper_server.py --port 8200 \\
        --apps-file data/.state/apps.toml --inner-service chat-preview-app --title "Chat"
"""

import argparse
import html
import json
import re
import sys
import time
import tomllib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final, NamedTuple

from workspace_bare_scripts import message_chat

from agents_shared.preview_frame import (
    FRAME_COPY_BY_KIND,
    NOT_BUILT_HOVER_MESSAGE_TYPE,
    NOT_BUILT_MESSAGE_TYPE,
    FrameKind,
    frame_window_title,
)

CONFIRM_PATH: Final[str] = "/api/confirm"


class ChatSendResult(NamedTuple):
    """How a send to the chat ended: whether the chat took it, and the chat app's reason when it did not."""

    is_delivered: bool
    detail: str


# Sends ``text`` to the chat ``chat_id`` as the sender the identity header names (None: the owner).
ChatSender = Callable[[str, str, str | None], ChatSendResult]


def chat_sender_through_chat_app(apps_file: Path) -> ChatSender:
    """The sender that posts to the chat app registered in ``apps_file``, as ``message_chat`` does."""

    def send(chat_id: str, text: str, identity_header: str | None) -> ChatSendResult:
        base_url = message_chat.chat_app_url(
            {message_chat.ENV_APPS_FILE: str(apps_file)}, Path.cwd()
        )
        result = message_chat.send_through_chat_app(
            base_url,
            chat_id,
            text,
            uuid.uuid4().hex,
            time.monotonic,
            time.sleep,
            identity_header,
        )
        if result.outcome is message_chat.Outcome.BLOCKED:
            sys.stderr.write(
                f"confirm: chat {chat_id} took the message behind a dialog: {result.detail}\n"
            )
        is_delivered = result.outcome in (
            message_chat.Outcome.DELIVERED,
            message_chat.Outcome.BLOCKED,
        )
        return ChatSendResult(is_delivered=is_delivered, detail=result.detail)

    return send


# A single hostname label; the registry is a file other programs write, and the
# label is written into the page's script. Underscores are admitted because a
# label minted before ``forward_port`` turned them into hyphens keeps its own.
_ORIGIN_LABEL_PATTERN = re.compile(
    r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", re.IGNORECASE
)


def registered_origin_label(apps_file: Path, service_name: str) -> str | None:
    """The origin label ``service_name`` is registered under in ``apps_file``; None when it has no valid one.

    Read on every request rather than once at startup: a service removed and
    registered again while its frame is up is given a fresh label.
    """
    with apps_file.open("rb") as registry_file:
        registry = tomllib.load(registry_file)
    for app in registry.get("apps", []):
        if isinstance(app, dict) and app.get("name") == service_name:
            label = app.get("label")
            if isinstance(label, str) and _ORIGIN_LABEL_PATTERN.fullmatch(label):
                return label
            return None
    return None


def _script_literal(value: str | None) -> str:
    """``value`` as a JS literal safe inside an inline script: with no raw ``<``, it can neither close the element
    nor open a ``<!--`` that would keep the page's own ``</script>`` from closing it."""
    return json.dumps(value).replace("<", "\\u003c")


def build_wrapper_html(
    inner_label: str,
    title: str,
    inner_path: str = "/",
    kind: FrameKind = FrameKind.CHANGE,
    chat_id: str | None = None,
) -> str:
    """Build the frame page embedding the service at origin label ``inner_label`` in an iframe.

    ``title`` is what the frame shows; the page's title is the frame's window title
    for it (HTML-escaped). A frame with a ``chat_id`` carries ``kind``'s confirming
    answer and "Request changes" in a bar under the stage; both act on that chat.
    The inner iframe ``src`` is assigned from JavaScript because the inner service's
    origin is a sibling of the wrapper's own and can only be derived from
    ``location.host`` at render time (see the module docstring); ``inner_path`` is
    the path opened on it, so a preview can land on the page the user is looking at
    (a chat's conversation) rather than the app's root.
    """
    if not inner_path.startswith("/"):
        raise ValueError(f"inner path must start with '/', got {inner_path!r}")
    copy = FRAME_COPY_BY_KIND[kind]
    safe_window_title = html.escape(frame_window_title(kind, title))
    has_answers = chat_id is not None
    answers_html = (
        '\n  <div class="answers">'
        f'<button type="button" data-variant="primary" data-size="sm" id="confirm">{html.escape(copy.confirm_label)}</button>'
        '<button type="button" data-variant="ghost" data-size="sm" id="request-changes">Request changes</button>'
        "</div>"
        if has_answers
        else ""
    )
    label_literal = _script_literal(inner_label)
    path_literal = _script_literal(inner_path)
    chat_literal = _script_literal(chat_id)
    confirmed_literal = _script_literal(copy.confirmed_status)
    sketch_literal = json.dumps(kind is FrameKind.MOCK)
    confirm_path_literal = json.dumps(CONFIRM_PATH)
    not_built_literal = json.dumps(NOT_BUILT_MESSAGE_TYPE)
    not_built_hover_literal = json.dumps(NOT_BUILT_HOVER_MESSAGE_TYPE)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<title>{safe_window_title}</title>
<link rel="stylesheet" href="/_static/workspace_theme.css">
<style>
  /* In a layer, so a theme's unlayered rules reach the frame wherever they set something. */
  @layer frame {{
    html {{ height: 100%; }}
    /* The pale frame holds the previewed app on three sides and runs on into the window's title bar, which the
       shell draws in the same colour, so the whole window reads as a preview. */
    body {{
      box-sizing: border-box;
      display: flex; flex-direction: column; gap: 8px;
      height: 100%; height: 100svh;
      padding: env(safe-area-inset-top) calc(8px + env(safe-area-inset-right))
        calc(8px + env(safe-area-inset-bottom)) calc(8px + env(safe-area-inset-left));
      background: var(--color-surface-warning);
      color: var(--color-content-on-warning);
    }}
    .stage {{
      position: relative;
      flex: 1 1 auto; min-height: 0;
      border: 1px solid var(--color-border); border-radius: var(--radius-lg); overflow: hidden;
      background: var(--color-surface);
    }}
    .stage-frame {{ display: block; width: 100%; height: 100%; border: 0; }}
    .toast {{
      position: absolute; left: 50%; bottom: 12px; translate: -50% 0;
      box-sizing: border-box; width: max-content; max-width: calc(100% - 24px);
    }}
    .toast[hidden] {{ display: none; }}
    /* What the frame says over a control of the sketch that is not built, placed from the box or
       click point the sketch's page reports. Neither takes the pointer, so the sketch keeps it. */
    .not-built-tip, .not-built-callout {{ position: fixed; pointer-events: none; z-index: var(--layer-tooltip); }}
    .not-built-tip {{ white-space: nowrap; translate: -50% -100%; }}
    .not-built-callout {{
      box-sizing: border-box; max-width: 280px;
      box-shadow: var(--shadow-overlay);
      transform-origin: top left;
      animation: not-built-callout-in var(--duration-slow) var(--ease-out) both;
    }}
    .not-built-tip[hidden], .not-built-callout[hidden] {{ display: none; }}
    @keyframes not-built-callout-in {{
      from {{ opacity: 0; transform: translateY(-4px) scale(0.96); }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .not-built-callout {{ animation: none; }}
    }}
    .answers {{ flex: none; display: flex; flex-wrap: wrap; gap: 8px; padding: 8px; }}
    /* A phone's width: the answers grow to touch size and share the row, or take a row each. */
    @media (max-width: 479px) {{
      .answers button {{ flex: 1 1 auto; height: var(--control-touch); }}
    }}
  }}
</style>
<script src="/_static/workspace_theme.js"></script>
</head>
<body>
  <div class="stage">
    <iframe class="stage-frame" id="preview-frame" title="{safe_window_title}"></iframe>
    <div class="toast" id="frame-toast" role="status" aria-live="polite" hidden></div>
  </div>{answers_html}
  <div class="not-built-tip" data-part="tooltip" id="not-built-tip" role="tooltip" hidden>Not built yet</div>
  <div class="not-built-callout banner" data-tone="warning" id="not-built-callout" role="status" hidden>Not built yet: this sketch only shows how the app will look.</div>
  <script>
    // Derive the inner service's sibling origin from this page's own host.
    // Every service origin is <label>.<workspace-host> (the same prefix rule
    // locally and on shares), so the wrapper at <wrapper-label>.<workspace-host>
    // reaches the inner service by swapping its own leading label.
    // The origin scheme is owned by deriveAppOrigin in
    // system/libs/workspace_ui/src/origin.ts; if it changes, this sibling-swap
    // must change too.
    var previewLabel = {label_literal};
    var previewPath = {path_literal};
    var host = location.host;
    var innerHost = previewLabel + host.slice(host.indexOf("."));
    var previewTarget = location.protocol + "//" + innerHost + previewPath;
    var previewFrame = document.getElementById("preview-frame");
    var innerOrigin = location.protocol + "//" + innerHost;
    // The shell tells this page, not the one it frames, which theme to wear (shell:theme). Hand the last one on to
    // the framed page whenever it arrives and whenever that page loads, so the preview follows the workspace's theme.
    var lastTheme = null;
    function handOnTheme() {{
      if (lastTheme !== null && previewFrame.contentWindow) {{
        previewFrame.contentWindow.postMessage(lastTheme, innerOrigin);
      }}
    }}

    // The answers go to the chat that put the frame up. Someone viewing another person's
    // desktop (the shell's handshake says so) cannot answer for them.
    var isSketch = {sketch_literal};
    var chatId = {chat_literal};
    var confirmedStatus = {confirmed_literal};
    var toast = document.getElementById("frame-toast");
    var requestButton = document.getElementById("request-changes");
    var confirmButton = document.getElementById("confirm");
    var isViewing = false;
    var isSent = false;
    var toastTimer = null;
    // A passing message gives way to the last lasting one (a send in flight, or one that failed), not to nothing.
    var lastingText = null;
    function say(text, isLasting) {{
      clearTimeout(toastTimer);
      toast.textContent = text;
      toast.hidden = false;
      if (isLasting) {{
        lastingText = text;
        return;
      }}
      toastTimer = setTimeout(function () {{
        if (lastingText === null) {{
          toast.hidden = true;
        }} else {{
          toast.textContent = lastingText;
        }}
      }}, 4000);
    }}
    function settleButtons() {{
      if (confirmButton === null || requestButton === null) return;
      var viewingTitle = isViewing ? "Only the person whose desktop this is can answer this preview" : "";
      confirmButton.disabled = isViewing || isSent;
      requestButton.disabled = isViewing || isSent;
      confirmButton.title = viewingTitle;
      requestButton.title = viewingTitle;
    }}
    if (requestButton !== null) {{
      requestButton.addEventListener("click", function () {{
        window.parent.postMessage({{ type: "shell:message", message: {{ type: "minds:focus-chat", chatId: chatId }} }}, "*");
        lastingText = null;
        say("Tell the chat what you'd like changed.", false);
      }});
    }}
    if (confirmButton !== null) {{
      confirmButton.addEventListener("click", function () {{
        isSent = true;
        settleButtons();
        say("Sending...", true);
        fetch({confirm_path_literal}, {{ method: "POST" }})
          .then(function (response) {{
            if (response.ok) {{
              lastingText = null;
              say(confirmedStatus, false);
              return;
            }}
            return response.json().catch(function () {{ return {{}}; }}).then(function (body) {{
              throw new Error(body.detail || ("the chat answered " + response.status));
            }});
          }})
          .catch(function (error) {{
            isSent = false;
            settleButtons();
            say("Could not reach the chat (" + error.message + "). Say it in the chat instead.", true);
          }});
      }});
    }}

    // A control of the sketch that is not built: labelled once the pointer or keyboard focus has
    // rested on it for 250 ms (the page reports both the same way), and answered by a callout by the
    // click. Both are placed in this page from the sketch's own viewport, kept inside the window.
    var tip = document.getElementById("not-built-tip");
    var callout = document.getElementById("not-built-callout");
    var tipTimer = null;
    var calloutTimer = null;
    var EDGE = 8;
    function stageOffset() {{
      var box = previewFrame.getBoundingClientRect();
      return {{ left: box.left + previewFrame.clientLeft, top: box.top + previewFrame.clientTop }};
    }}
    function isFiniteNumber(value) {{ return typeof value === "number" && isFinite(value); }}
    function hideTip() {{
      clearTimeout(tipTimer);
      tip.hidden = true;
    }}
    function labelNotBuilt(box) {{
      hideTip();
      if (!box || !isFiniteNumber(box.left) || !isFiniteNumber(box.top) || !isFiniteNumber(box.width)) return;
      tipTimer = setTimeout(function () {{
        if (!callout.hidden) return;
        var offset = stageOffset();
        tip.hidden = false;
        var half = tip.offsetWidth / 2;
        var centre = offset.left + box.left + box.width / 2;
        tip.style.left = Math.min(Math.max(centre, EDGE + half), innerWidth - EDGE - half) + "px";
        tip.style.top = Math.max(offset.top + box.top - 6, EDGE + tip.offsetHeight) + "px";
      }}, 250);
    }}
    function sayNotBuiltAt(x, y) {{
      if (!isFiniteNumber(x) || !isFiniteNumber(y)) return;
      hideTip();
      clearTimeout(calloutTimer);
      var offset = stageOffset();
      // Shown afresh, so its entrance plays again on every click.
      callout.hidden = true;
      void callout.offsetWidth;
      callout.hidden = false;
      var left = Math.min(offset.left + x + 12, innerWidth - EDGE - callout.offsetWidth);
      var top = Math.min(offset.top + y + 12, innerHeight - EDGE - callout.offsetHeight);
      callout.style.left = Math.max(left, EDGE) + "px";
      callout.style.top = Math.max(top, EDGE) + "px";
      calloutTimer = setTimeout(function () {{ callout.hidden = true; }}, 2500);
    }}
    // A pointer that leaves the stage in one move can skip the sketch page's leave events, so the page
    // never says it left the control. This page sees the pointer only while it is outside the stage,
    // where it is on no control of the sketch.
    document.addEventListener("pointermove", function (event) {{
      if (event.target !== previewFrame) hideTip();
    }});

    window.addEventListener("message", function (event) {{
      var data = event.data;
      if (!data || typeof data.type !== "string") return;
      if (event.source === window.parent) {{
        if (data.type === "shell:theme") {{
          lastTheme = data;
          handOnTheme();
        }} else if (data.type === "shell:handshake") {{
          isViewing = data.isViewing === true;
          settleButtons();
        }}
        return;
      }}
      if (!isSketch || isSent || event.source !== previewFrame.contentWindow || event.origin !== innerOrigin) return;
      if (data.type === {not_built_hover_literal}) {{
        labelNotBuilt(data.box);
      }} else if (data.type === {not_built_literal}) {{
        sayNotBuiltAt(data.x, data.y);
      }}
    }});
    previewFrame.addEventListener("load", handOnTheme);
    previewFrame.setAttribute("src", previewTarget);
  </script>
</body>
</html>"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, required=True, help="Port to listen on (127.0.0.1)."
    )
    parser.add_argument(
        "--apps-file",
        type=Path,
        required=True,
        help="The app registry the inner service is registered in; its origin "
        "label is read from here on each request.",
    )
    parser.add_argument(
        "--inner-service",
        required=True,
        help="Name of the already-registered service to embed (reached at its "
        "registered label's sibling origin, derived in the page from location.host).",
    )
    parser.add_argument(
        "--title",
        required=True,
        help="What the frame shows, named in its window title.",
    )
    parser.add_argument(
        "--inner-path",
        default="/",
        help="The path the frame opens on the inner service (default: /).",
    )
    parser.add_argument(
        "--kind",
        type=FrameKind,
        choices=list(FrameKind),
        default=FrameKind.CHANGE,
        help="What the framed page is: a proposed change to an existing app "
        "(default), or an early UI sketch of a new app.",
    )
    parser.add_argument(
        "--chat-id",
        default=None,
        help="The chat the frame's answers go to (the chat that put it up): the "
        "confirming button sends its message there, and 'Request changes' brings it "
        "forward. Without it the frame carries no answers.",
    )
    args = parser.parse_args(argv)
    # The server's own module loads Flask and the theme library, which a caller that only
    # builds the page or names a constant here does not need.
    from agents_shared.preview_wrapper_app import serve

    serve(
        args.port,
        apps_file=args.apps_file,
        inner_service=args.inner_service,
        title=args.title,
        inner_path=args.inner_path,
        kind=args.kind,
        chat_id=args.chat_id,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
