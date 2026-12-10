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
the shell to bring that chat forward. A control of a sketch that is not built
posts ``sketch:not-built`` to this page, which says so in a toast over the
stage, as it says how a send went.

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
its own interpreter. To run it by hand:

    uv run --no-sync .agents/shared/scripts/agents_shared/preview_wrapper_server.py --port 8200 \\
        --apps-file data/.state/apps.toml --inner-service chat-preview-app --title "Chat"
"""

import argparse
import html
import json
import logging
import re
import sys
import time
import tomllib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final, NamedTuple

from flask import Flask, Response, abort, request, send_file
from werkzeug.serving import run_simple
from workspace_bare_scripts import message_chat
from workspace_themes.flask_routes import register_workspace_theme_route

from agents_shared.preview_frame import (
    FRAME_COPY_BY_KIND,
    FrameKind,
    frame_window_title,
)

CONFIRM_PATH: Final[str] = "/api/confirm"
# The message a sketch's page posts to this one when a control that is not built is used.
NOT_BUILT_MESSAGE_TYPE: Final[str] = "sketch:not-built"
# The page kit (docs/system/design-system.md, "Plain-HTML apps"), where the shell's build writes it, relative to
# the repo root this server runs from.
PAGE_KIT_DIRECTORY: Final[Path] = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static"
)
PAGE_KIT_MIMETYPES: Final[dict[str, str]] = {
    "workspace_theme.css": "text/css",
    "workspace_theme.js": "text/javascript",
}
HTTP_NOT_FOUND: Final[int] = 404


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
        f'<button type="button" data-variant="primary" id="confirm">{html.escape(copy.confirm_label)}</button>'
        '<button type="button" data-variant="ghost" id="request-changes">Request changes</button>'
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
    /* The pale frame holds the previewed app on all four sides, so the whole window reads as a preview. */
    body {{
      box-sizing: border-box;
      display: flex; flex-direction: column;
      height: 100%; height: 100svh;
      padding: calc(12px + env(safe-area-inset-top)) calc(12px + env(safe-area-inset-right))
        calc(12px + env(safe-area-inset-bottom)) calc(12px + env(safe-area-inset-left));
      background: var(--color-surface-warning);
      color: var(--color-content-on-warning);
    }}
    .stage {{
      position: relative;
      flex: 1 1 auto; min-height: 0;
      border-radius: var(--radius-lg); overflow: hidden;
      background: var(--color-surface);
    }}
    .stage-frame {{ display: block; width: 100%; height: 100%; border: 0; }}
    .toast {{
      position: absolute; left: 50%; bottom: 12px; translate: -50% 0;
      box-sizing: border-box; width: max-content; max-width: calc(100% - 24px);
    }}
    .toast[hidden] {{ display: none; }}
    .answers {{ flex: none; display: flex; flex-wrap: wrap; gap: 8px; padding-top: 12px; }}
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
      if (isSketch && event.source === previewFrame.contentWindow && event.origin === innerOrigin
          && data.type === {not_built_literal}) {{
        say("Not built yet: this sketch only shows how the app will look.", false);
      }}
    }});
    previewFrame.addEventListener("load", handOnTheme);
    previewFrame.setAttribute("src", previewTarget);
  </script>
</body>
</html>"""


def create_app(
    apps_file: Path,
    inner_service: str,
    title: str,
    inner_path: str = "/",
    kind: FrameKind = FrameKind.CHANGE,
    chat_id: str | None = None,
    send_to_chat: ChatSender | None = None,
) -> Flask:
    """The frame's server: its page, its confirming answer, and the design system's files from its own origin.

    ``send_to_chat`` defaults to a send through the chat app registered in ``apps_file``.
    The page kit and the themes are read relative to the working directory, the repo root.
    """
    sender = (
        send_to_chat
        if send_to_chat is not None
        else chat_sender_through_chat_app(apps_file)
    )
    confirm_message = FRAME_COPY_BY_KIND[kind].confirm_message
    app = Flask("preview_wrapper_server", static_folder=None)
    register_workspace_theme_route(app)

    def refuse(message: str) -> Response:
        # The detached server's stderr is its log file, where a broken frame is investigated.
        sys.stderr.write(message)
        return Response(message, status=503, mimetype="text/plain")

    @app.get("/")
    def page() -> Response:
        """The frame page. The inner iframe is loaded by the browser directly from the inner service's own
        origin and never reaches this server."""
        try:
            inner_label = registered_origin_label(apps_file, inner_service)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            return refuse(f"The app registry {apps_file} could not be read: {exc}\n")
        if inner_label is None:
            return refuse(
                f"The framed service {inner_service!r} has no valid origin label in {apps_file}.\n"
            )
        page_html = build_wrapper_html(
            inner_label=inner_label,
            title=title,
            inner_path=inner_path,
            kind=kind,
            chat_id=chat_id,
        )
        return Response(page_html, mimetype="text/html")

    @app.post(CONFIRM_PATH)
    def confirm() -> tuple[dict[str, str], int]:
        """The frame's confirming answer, sent to the chat that put the frame up."""
        if chat_id is None:
            return {"detail": "This frame takes no answer here."}, 404
        # The frame page's own button is the only caller; a page of any other site, or an
        # agent's request with no browser behind it, must not answer for the user.
        if request.headers.get("Sec-Fetch-Site") != "same-origin":
            return {"detail": "Only the frame's own page can answer it."}, 403
        result = sender(
            chat_id, confirm_message, request.headers.get(message_chat.IDENTITY_HEADER)
        )
        if not result.is_delivered:
            sys.stderr.write(
                f"confirm: chat {chat_id} did not take the message: {result.detail}\n"
            )
            return {"detail": result.detail or "the chat refused it"}, 502
        return {"detail": "sent"}, 200

    @app.get("/_static/<filename>")
    def page_kit_file(filename: str) -> Response:
        """The page kit's script or stylesheet, as the shell's build wrote it."""
        mimetype = PAGE_KIT_MIMETYPES.get(filename)
        path = PAGE_KIT_DIRECTORY / filename
        if mimetype is None or not path.is_file():
            abort(HTTP_NOT_FOUND)
        response = send_file(path.absolute(), mimetype=mimetype)
        response.headers["Cache-Control"] = "no-cache"
        return response

    return app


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
    # The detached server's stderr is its log file; a line per request is noise there.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app = create_app(
        apps_file=args.apps_file,
        inner_service=args.inner_service,
        title=args.title,
        inner_path=args.inner_path,
        kind=args.kind,
        chat_id=args.chat_id,
    )
    run_simple(
        "127.0.0.1",
        args.port,
        app,
        threaded=True,
        use_reloader=False,
        use_debugger=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
