"""Tiny static server that wraps a registered service in a labeled "preview" frame.

A pre-merge preview is just another registered service served raw at its own
browser origin, so by default it renders as a bare window -- visually
indistinguishable from the live interface. This server wraps that inner
service in a chrome page that frames it on all four sides: an accent border +
a header label marking the window as a *preview of a proposed change* (or, for
``--kind mock``, as an early *UI sketch* of an app that is not built yet, with
an optional ``--note`` saying what is not real yet), with the inner service held
in a bordered "stage" iframe inside that frame.

A sketch given ``--chat-id`` (the chat that made it) carries the user's two
answers as buttons in its banner. "Looks good, build it" POSTs to this server,
which sends that message to the chat as whoever clicked it (passing on the
``X-Imbue-Identity`` header the request came with); "Request changes" asks the
shell to bring that chat forward. A control of the sketch that is not built
posts ``sketch:not-built`` to this page, which says so in the banner.

It is deliberately service-agnostic. Given any inner service name already
registered via ``forward_port.py``, plus a human-readable title, it serves the
wrapper page -- so the same mechanism can wrap a preview of any service, not
just the system interface itself.

The wrapper itself is registered as its own service, so it is served at its
own origin too. Every service origin prefixes the service's registered origin
label (``<name>-<rand>``, minted by ``forward_port``) as one hostname label on
the workspace host, and the workspace host cannot be known server-side -- so
the wrapper looks the inner service's label up in the app registry on each
request, and the page's JavaScript derives the inner iframe's ``src`` from
``location.host`` by swapping the wrapper's own leading label for that label.
A share routes only registered labels, never a bare service name.

It needs only the standard library and ``workspace_bare_scripts`` (found under
``system/scripts`` when run by its path), so it runs under the system ``python3`` with no venv;
``serve_isolated_instance`` launches it by its path under its own interpreter. To run it
by hand:

    python3 .agents/shared/scripts/agents_shared/preview_wrapper_server.py --port 8200 \\
        --apps-file data/.state/apps.toml --inner-service chat-preview-app --title "my-change"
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
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

# Run by its path, the module puts the bare packages' directory on sys.path; imported as
# part of its package, the venv already has it.
if not __package__:
    # import-path: no-venv -- its only import beyond the standard library is `workspace_bare_scripts`
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "system" / "scripts"))

from workspace_bare_scripts import message_chat


class FrameKind(StrEnum):
    """What the framed page is; its value is the wrapper's ``--kind`` and what a frame's record stores."""

    # A proposed change to an app the user already has (update-app's previews).
    CHANGE = "change"
    # A new app's UI sketch (build-app): made-up content or a sample, up until the user
    # confirms its look and feel.
    MOCK = "mock"


class BannerCopy(NamedTuple):
    """What the banner says about the framed page, beside its title (HTML, not escaped)."""

    tag: str
    description: str
    hint: str


BANNER_COPY_BY_KIND: dict[FrameKind, BannerCopy] = {
    FrameKind.CHANGE: BannerCopy(
        tag="Preview",
        description="proposed change &mdash; not yet live",
        hint="Approve or request changes in chat",
    ),
    FrameKind.MOCK: BannerCopy(
        tag="UI Sketch",
        description="early UI sketch &mdash; not the finished app",
        hint="Ask for changes in chat",
    ),
}

# What "Looks good, build it" says in the chat that made the sketch: the user's explicit
# confirmation of the sketch, as build-app's mock gate asks for it.
BUILD_IT_MESSAGE = "Looks good, build it."
BUILD_IT_PATH = "/api/build-it"
# The message a sketch's page posts to this one when a control that is not built is used.
NOT_BUILT_MESSAGE_TYPE = "sketch:not-built"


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
                f"build it: chat {chat_id} took the message behind a dialog: {result.detail}\n"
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
    note: str | None = None,
    chat_id: str | None = None,
) -> str:
    """Build the wrapper chrome page embedding the service at origin label ``inner_label`` in an iframe.

    ``title`` is shown in the banner (HTML-escaped), beside what ``kind`` says the
    framed page is; ``note``, when given, is a line under the banner (HTML-escaped)
    saying what the user should know about it, such as which parts are not real yet.
    A sketch with a ``chat_id`` carries the "Request changes" and "Looks good, build
    it" buttons in place of the hint; both act on that chat.
    The inner iframe ``src`` is assigned from JavaScript because the inner service's
    origin is a sibling of the wrapper's own and can only be derived from
    ``location.host`` at render time (see the module docstring); ``inner_path`` is
    the path opened on it, so a preview can land on the page the user is looking at
    (a chat's conversation) rather than the app's root.
    """
    if not inner_path.startswith("/"):
        raise ValueError(f"inner path must start with '/', got {inner_path!r}")
    copy = BANNER_COPY_BY_KIND[kind]
    safe_title = html.escape(title)
    note_html = (
        f'\n  <div class="preview-note">{html.escape(note)}</div>' if note else ""
    )
    is_sketch = kind is FrameKind.MOCK
    has_answers = is_sketch and chat_id is not None
    if has_answers:
        answers_html = (
            '<span class="answers">'
            '<button type="button" class="request" id="request-changes">Request changes</button>'
            '<button type="button" class="build" id="build-it">Looks good, build it</button>'
            "</span>"
        )
    else:
        answers_html = f'<span class="hint">{copy.hint}</span>'
    status_html = (
        '\n  <div class="sketch-status" id="sketch-status" role="status" hidden></div>'
        if is_sketch
        else ""
    )
    label_literal = _script_literal(inner_label)
    path_literal = _script_literal(inner_path)
    chat_literal = _script_literal(chat_id if has_answers else None)
    sketch_literal = json.dumps(is_sketch)
    build_path_literal = json.dumps(BUILD_IT_PATH)
    not_built_literal = json.dumps(NOT_BUILT_MESSAGE_TYPE)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<title>{copy.tag}: {safe_title}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; height: 100%; }}
  /* The amber accent surrounds the previewed app on all four sides (a frame),
     with the label as a header inside it -- so the whole window reads as a
     contained preview, not just a page with a header strip. */
  body {{
    display: flex; flex-direction: column; gap: 8px;
    height: 100svh;
    padding: calc(10px + env(safe-area-inset-top)) calc(10px + env(safe-area-inset-right))
      calc(10px + env(safe-area-inset-bottom)) calc(10px + env(safe-area-inset-left));
    background: #2c2200;
    border: 2px solid #f5b301;
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  }}
  .preview-banner {{
    flex: 0 0 auto;
    display: flex; align-items: center; gap: 12px;
    padding: 2px 4px;
    color: #ffd76a;
    font-size: 13px; line-height: 1.3;
  }}
  .preview-banner .tag {{
    font-weight: 700; text-transform: uppercase; letter-spacing: .07em;
    font-size: 11px;
    background: #f5b301; color: #1a1500;
    padding: 2px 8px; border-radius: 3px;
    white-space: nowrap;
  }}
  .preview-banner .title {{ font-weight: 600; color: #ffffff; white-space: nowrap; }}
  .preview-banner .desc {{
    color: #d8c489; min-width: 0;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }}
  .preview-banner .hint {{
    margin-left: auto; color: #cdbb86;
    font-size: 12px; white-space: nowrap;
  }}
  .preview-note {{
    flex: 0 0 auto;
    padding: 0 4px;
    color: #d8c489;
    font-size: 12px; line-height: 1.4;
  }}
  .preview-banner .answers {{
    margin-left: auto; display: flex; gap: 8px; flex: 0 0 auto;
  }}
  .preview-banner button {{
    font: inherit; font-size: 12px; font-weight: 600;
    padding: 4px 12px; border-radius: 4px; cursor: pointer;
    white-space: nowrap;
  }}
  .preview-banner button.request {{
    background: transparent; color: #ffd76a; border: 1px solid #f5b301;
  }}
  .preview-banner button.build {{
    background: #f5b301; color: #1a1500; border: 1px solid #f5b301;
  }}
  .preview-banner button:disabled {{ opacity: .5; cursor: default; }}
  .sketch-status {{
    flex: 0 0 auto;
    padding: 4px 8px; border-radius: 4px;
    background: #f5b301; color: #1a1500;
    font-size: 12px; font-weight: 600; line-height: 1.4;
  }}
  .sketch-status[hidden] {{ display: none; }}
  /* The previewed app sits inside a bordered, rounded stage so it reads as an
     object held within the frame rather than the live UI itself. */
  .preview-stage {{
    flex: 1 1 auto; min-height: 0;
    border: 1px solid #f5b301; border-radius: 6px; overflow: hidden;
    background: #0f1115;
  }}
  .preview-frame {{
    display: block; width: 100%; height: 100%; border: none; background: #0f1115;
  }}
  /* A phone's width: the description gives way, and the answers take a row of their own. */
  @media (max-width: 500px) {{
    body {{
      gap: 6px;
      padding: calc(6px + env(safe-area-inset-top)) calc(6px + env(safe-area-inset-right))
        calc(6px + env(safe-area-inset-bottom)) calc(6px + env(safe-area-inset-left));
    }}
    .preview-banner {{ flex-wrap: wrap; gap: 6px 8px; }}
    .preview-banner .title {{ flex: 1 1 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; }}
    .preview-banner .desc {{ display: none; }}
    .preview-banner .hint {{ margin-left: 0; flex: 1 1 100%; white-space: normal; }}
    .preview-banner .answers {{ margin-left: 0; flex: 1 1 100%; }}
    .preview-banner .answers button {{ flex: 1 1 0; padding: 8px 12px; }}
  }}
</style>
</head>
<body>
  <div class="preview-banner">
    <span class="tag">{copy.tag}</span>
    <span class="title">{safe_title}</span>
    <span class="desc">{copy.description}</span>
    {answers_html}
  </div>{note_html}{status_html}
  <div class="preview-stage">
    <iframe class="preview-frame" id="preview-frame" title="{copy.tag} of {safe_title}"></iframe>
  </div>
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

    // A sketch's answers go to the chat that made it. Someone viewing another person's
    // desktop (the shell's handshake says so) cannot answer for them.
    var isSketch = {sketch_literal};
    var chatId = {chat_literal};
    var statusLine = document.getElementById("sketch-status");
    var requestButton = document.getElementById("request-changes");
    var buildButton = document.getElementById("build-it");
    var isViewing = false;
    var isSent = false;
    var statusTimer = null;
    // A passing message gives way to the last lasting one (the send's outcome), not to nothing.
    var lastingText = null;
    function say(text, isLasting) {{
      if (statusLine === null) return;
      clearTimeout(statusTimer);
      statusLine.textContent = text;
      statusLine.hidden = false;
      if (isLasting) {{
        lastingText = text;
        return;
      }}
      statusTimer = setTimeout(function () {{
        if (lastingText === null) {{
          statusLine.hidden = true;
        }} else {{
          statusLine.textContent = lastingText;
        }}
      }}, 4000);
    }}
    function settleButtons() {{
      if (buildButton === null || requestButton === null) return;
      var viewingTitle = isViewing ? "Only the person whose desktop this is can answer this sketch" : "";
      buildButton.disabled = isViewing || isSent;
      requestButton.disabled = isViewing || isSent;
      buildButton.title = viewingTitle;
      requestButton.title = viewingTitle;
    }}
    if (requestButton !== null) {{
      requestButton.addEventListener("click", function () {{
        window.parent.postMessage({{ type: "shell:message", message: {{ type: "minds:focus-chat", chatId: chatId }} }}, "*");
        say("Tell the chat what you'd like changed.", false);
      }});
    }}
    if (buildButton !== null) {{
      buildButton.addEventListener("click", function () {{
        isSent = true;
        settleButtons();
        say("Sending...", true);
        fetch({build_path_literal}, {{ method: "POST" }})
          .then(function (response) {{
            if (response.ok) {{
              say("Sent to the chat. Building the real app now.", true);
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


def make_handler(
    apps_file: Path,
    inner_service: str,
    title: str,
    inner_path: str = "/",
    kind: FrameKind = FrameKind.CHANGE,
    note: str | None = None,
    chat_id: str | None = None,
    send_to_chat: ChatSender | None = None,
) -> type[BaseHTTPRequestHandler]:
    """The request handler serving the wrapper page, and a sketch's "build it" answer.

    ``send_to_chat`` defaults to a send through the chat app registered in ``apps_file``.
    """
    sender = (
        send_to_chat
        if send_to_chat is not None
        else chat_sender_through_chat_app(apps_file)
    )
    answers_chat_id = chat_id if kind is FrameKind.MOCK else None

    class _WrapperHandler(BaseHTTPRequestHandler):
        # ``do_GET`` and ``do_POST`` are the method names ``http.server`` dispatches to.
        # A GET is only ever for the wrapper root, since the inner iframe is loaded by the
        # browser directly from the inner service's own origin and never reaches this
        # server; a POST is only ever the sketch's "build it" answer.
        def do_POST(self) -> None:
            raw_length = self.headers.get("Content-Length") or "0"
            try:
                length = int(raw_length)
            except ValueError:
                length = -1
            if length < 0:
                sys.stderr.write(
                    f"build it: refused a POST whose Content-Length is {raw_length!r}\n"
                )
                self._send_json(
                    400, {"detail": f"Content-Length {raw_length!r} is not a length."}
                )
                return
            if length:
                self.rfile.read(length)
            if self.path != BUILD_IT_PATH or answers_chat_id is None:
                self._send_json(404, {"detail": "This frame takes no answer here."})
                return
            # The wrapper page's own button is the only caller; a page of any other site
            # must not be able to answer the sketch for the user.
            if self.headers.get("Sec-Fetch-Site") != "same-origin":
                self._send_json(
                    403, {"detail": "Only the sketch's own page can answer it."}
                )
                return
            result = sender(
                answers_chat_id,
                BUILD_IT_MESSAGE,
                self.headers.get(message_chat.IDENTITY_HEADER),
            )
            if not result.is_delivered:
                sys.stderr.write(
                    f"build it: chat {answers_chat_id} did not take the message: {result.detail}\n"
                )
                self._send_json(502, {"detail": result.detail or "the chat refused it"})
                return
            self._send_json(200, {"detail": "sent"})

        def do_GET(self) -> None:
            try:
                inner_label = registered_origin_label(apps_file, inner_service)
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                self._refuse(f"The app registry {apps_file} could not be read: {exc}\n")
                return
            if inner_label is None:
                self._refuse(
                    f"The framed service {inner_service!r} has no valid origin label in {apps_file}.\n"
                )
                return
            page_html = build_wrapper_html(
                inner_label=inner_label,
                title=title,
                inner_path=inner_path,
                kind=kind,
                note=note,
                chat_id=answers_chat_id,
            )
            self._send(200, "text/html; charset=utf-8", page_html)

        def _refuse(self, message: str) -> None:
            # The detached server's stderr is its log file, where a broken frame is investigated.
            sys.stderr.write(message)
            self._send(503, "text/plain; charset=utf-8", message)

        def _send_json(self, status: int, body: dict[str, str]) -> None:
            self._send(status, "application/json", json.dumps(body))

        def _send(self, status: int, content_type: str, body: str) -> None:
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: object) -> None:
            # Silence the default stderr access log (signature matches the base
            # method); the detached server's stderr is captured to a log file and
            # per-request noise is not useful.
            pass

    return _WrapperHandler


def serve(
    port: int,
    apps_file: Path,
    inner_service: str,
    title: str,
    inner_path: str,
    kind: FrameKind = FrameKind.CHANGE,
    note: str | None = None,
    chat_id: str | None = None,
) -> None:
    handler = make_handler(
        apps_file=apps_file,
        inner_service=inner_service,
        title=title,
        inner_path=inner_path,
        kind=kind,
        note=note,
        chat_id=chat_id,
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.serve_forever()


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
        help="Human-readable label shown in the preview banner.",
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
        help="What the banner says the framed page is: a proposed change to an "
        "existing app (default), or an early UI sketch of a new app.",
    )
    parser.add_argument(
        "--note",
        default=None,
        help="A line under the banner telling the user what to know about the "
        "framed page, e.g. what is not real yet in a mock.",
    )
    parser.add_argument(
        "--chat-id",
        default=None,
        help="The chat a mock's answers go to (the chat that made it): its 'Looks good, "
        "build it' button sends that message there, and 'Request changes' brings it "
        "forward. Without it the banner says to answer in the chat.",
    )
    args = parser.parse_args(argv)
    serve(
        port=args.port,
        apps_file=args.apps_file,
        inner_service=args.inner_service,
        title=args.title,
        inner_path=args.inner_path,
        kind=args.kind,
        note=args.note,
        chat_id=args.chat_id,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
