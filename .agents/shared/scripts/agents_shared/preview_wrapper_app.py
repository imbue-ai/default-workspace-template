"""The preview frame's Flask server: the frame page, its confirming answer, and the design system's files.

Its own module because it loads Flask and the workspace's theme library; ``preview_wrapper_server`` (the entry
point, which builds the page) imports it only to serve.
"""

import logging
import sys
import tomllib
from pathlib import Path
from typing import Final

from flask import Flask, Response, abort, request, send_file
from werkzeug.serving import run_simple
from workspace_bare_scripts import message_chat
from workspace_themes.flask_routes import register_workspace_theme_route

from agents_shared.preview_frame import FRAME_COPY_BY_KIND, FrameKind
from agents_shared.preview_wrapper_server import (
    CONFIRM_PATH,
    ChatSender,
    build_wrapper_html,
    chat_sender_through_chat_app,
    registered_origin_label,
)

# The page kit (docs/system/design-system.md, "Plain-HTML apps"), where the shell's build writes it, relative to
# the repo root this server runs from.
PAGE_KIT_DIRECTORY: Final[Path] = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static"
)
PAGE_KIT_MIMETYPES: Final[dict[str, str]] = {
    "workspace_theme.css": "text/css",
    "workspace_theme.js": "text/javascript",
}
HTTP_OK: Final[int] = 200
HTTP_FORBIDDEN: Final[int] = 403
HTTP_NOT_FOUND: Final[int] = 404
HTTP_BAD_GATEWAY: Final[int] = 502
HTTP_SERVICE_UNAVAILABLE: Final[int] = 503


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
    app = Flask("preview_wrapper_app", static_folder=None)
    register_workspace_theme_route(app)

    def refuse(message: str) -> Response:
        # The detached server's stderr is its log file, where a broken frame is investigated.
        sys.stderr.write(message)
        return Response(message, status=HTTP_SERVICE_UNAVAILABLE, mimetype="text/plain")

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
            return {"detail": "This frame takes no answer here."}, HTTP_NOT_FOUND
        # The frame page's own button is the only caller; a page of any other site, or an
        # agent's request with no browser behind it, must not answer for the user.
        if request.headers.get("Sec-Fetch-Site") != "same-origin":
            return {
                "detail": "Only the frame's own page can answer it."
            }, HTTP_FORBIDDEN
        result = sender(
            chat_id, confirm_message, request.headers.get(message_chat.IDENTITY_HEADER)
        )
        if not result.is_delivered:
            sys.stderr.write(
                f"confirm: chat {chat_id} did not take the message: {result.detail}\n"
            )
            return {"detail": result.detail or "the chat refused it"}, HTTP_BAD_GATEWAY
        return {"detail": "sent"}, HTTP_OK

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


def serve(
    port: int,
    apps_file: Path,
    inner_service: str,
    title: str,
    inner_path: str,
    kind: FrameKind,
    chat_id: str | None,
) -> None:
    """Serve the frame on ``port`` (127.0.0.1) until the process is stopped."""
    # The detached server's stderr is its log file; a line per request is noise there.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app = create_app(
        apps_file=apps_file,
        inner_service=inner_service,
        title=title,
        inner_path=inner_path,
        kind=kind,
        chat_id=chat_id,
    )
    run_simple(
        "127.0.0.1",
        port,
        app,
        threaded=True,
        use_reloader=False,
        use_debugger=False,
    )
