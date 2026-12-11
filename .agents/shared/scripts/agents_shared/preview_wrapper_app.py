"""The preview frame's Flask server: the frame page, its state, its answers, and the design system's files.

Its own module because it loads Flask and the workspace's theme library; ``preview_wrapper_server`` (the entry
point, which builds the page) imports it only to serve.
"""

import logging
import sys
import tomllib
from pathlib import Path
from typing import Final

from flask import Flask, Response, abort, jsonify, request, send_file
from werkzeug.serving import run_simple
from workspace_bare_scripts import message_chat
from workspace_themes.flask_routes import register_workspace_theme_route

from agents_shared.preview_frame import (
    FRAME_COPY_BY_KIND,
    SWITCH_MESSAGE,
    FrameKind,
)
from agents_shared.preview_wrapper_server import (
    AVATAR_PATH_PREFIX,
    CONFIRM_PATH,
    FRAME_STATE_PATH,
    SWITCH_PATH,
    ChatBusyReader,
    ChatSender,
    ShellAvatars,
    build_wrapper_html,
    chat_busy_reader_through_chat_app,
    chat_sender_through_chat_app,
    is_design_id,
    read_frame_state,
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
    # Not part of the kit, but built beside it: the character the page draws during a rebuild.
    "workspace_character.js": "text/javascript",
}
AVATAR_MOODS: Final[frozenset[str]] = frozenset({"idle", "working"})
# What the shell sends an avatar image with: an image that can reach nothing and run nothing.
AVATAR_CONTENT_SECURITY_POLICY: Final[str] = (
    "default-src 'none'; style-src 'unsafe-inline'; sandbox"
)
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
    phase_record: Path | None = None,
    is_chat_busy: ChatBusyReader | None = None,
    avatars: ShellAvatars | None = None,
) -> Flask:
    """The frame's server: its page, its state, its answers, and the design system's files from its own origin.

    ``send_to_chat`` defaults to a send through the chat app registered in ``apps_file``, and
    ``is_chat_busy`` to a question to it; ``avatars`` to the shell's. ``phase_record`` is
    where the frame's phase is recorded (None: the frame only ever shows its page and answers).
    The page kit and the themes are read relative to the working directory, the repo root.
    """
    sender = (
        send_to_chat
        if send_to_chat is not None
        else chat_sender_through_chat_app(apps_file)
    )
    busy_reader = (
        is_chat_busy
        if is_chat_busy is not None
        else chat_busy_reader_through_chat_app(apps_file)
    )
    shell_avatars = avatars if avatars is not None else ShellAvatars()
    confirm_message = FRAME_COPY_BY_KIND[kind].confirm_message
    app = Flask("preview_wrapper_app", static_folder=None)
    register_workspace_theme_route(app)

    def refuse(message: str) -> Response:
        # The detached server's stderr is its log file, where a broken frame is investigated.
        sys.stderr.write(message)
        return Response(message, status=HTTP_SERVICE_UNAVAILABLE, mimetype="text/plain")

    def inner_label_or_refusal() -> str | Response:
        try:
            inner_label = registered_origin_label(apps_file, inner_service)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            return refuse(f"The app registry {apps_file} could not be read: {exc}\n")
        if inner_label is None:
            return refuse(
                f"The framed service {inner_service!r} has no valid origin label in {apps_file}.\n"
            )
        return inner_label

    @app.get("/")
    def page() -> Response:
        """The frame page. The inner iframe is loaded by the browser directly from the inner service's own
        origin and never reaches this server."""
        inner_label = inner_label_or_refusal()
        if isinstance(inner_label, Response):
            return inner_label
        page_html = build_wrapper_html(
            inner_label=inner_label,
            title=title,
            inner_path=inner_path,
            kind=kind,
            chat_id=chat_id,
            state=read_frame_state(phase_record, busy_reader, shell_avatars),
        )
        return Response(page_html, mimetype="text/html")

    @app.get(FRAME_STATE_PATH)
    def frame_state() -> Response:
        """What the frame shows now, which its page asks every second: its phase, and where the framed page
        is."""
        inner_label = inner_label_or_refusal()
        if isinstance(inner_label, Response):
            return inner_label
        state = read_frame_state(phase_record, busy_reader, shell_avatars)
        response = jsonify(
            **state.to_json(), inner_label=inner_label, inner_path=inner_path
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get(f"{AVATAR_PATH_PREFIX}<design_id>.svg")
    def avatar_image(design_id: str) -> Response:
        """An avatar design's image wearing the asked mood, as the shell serves it, from this page's own origin."""
        mood = request.args.get("mood", "working")
        if not is_design_id(design_id) or mood not in AVATAR_MOODS:
            abort(HTTP_NOT_FOUND)
        image = shell_avatars.design_image(design_id, mood)
        if image is None:
            abort(HTTP_BAD_GATEWAY)
        response = Response(image, mimetype="image/svg+xml")
        response.headers["Content-Security-Policy"] = AVATAR_CONTENT_SECURITY_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache"
        return response

    def answer_chat(message: str) -> tuple[dict[str, str], int]:
        """Send one of the frame's answers to the chat that put the frame up, as whoever pressed it."""
        if chat_id is None:
            return {"detail": "This frame takes no answer here."}, HTTP_NOT_FOUND
        # The frame page's own button is the only caller; a page of any other site, or an
        # agent's request with no browser behind it, must not answer for the user.
        if request.headers.get("Sec-Fetch-Site") != "same-origin":
            return {
                "detail": "Only the frame's own page can answer it."
            }, HTTP_FORBIDDEN
        result = sender(
            chat_id, message, request.headers.get(message_chat.IDENTITY_HEADER)
        )
        if not result.is_delivered:
            sys.stderr.write(
                f"confirm: chat {chat_id} did not take the message: {result.detail}\n"
            )
            return {"detail": result.detail or "the chat refused it"}, HTTP_BAD_GATEWAY
        return {"detail": "sent"}, HTTP_OK

    @app.post(CONFIRM_PATH)
    def confirm() -> tuple[dict[str, str], int]:
        """The frame's confirming answer."""
        return answer_chat(confirm_message)

    @app.post(SWITCH_PATH)
    def switch() -> tuple[dict[str, str], int]:
        """The answer of a sketch whose real app is ready behind it: swap the real app in."""
        return answer_chat(SWITCH_MESSAGE)

    @app.get("/_static/<filename>")
    def page_kit_file(filename: str) -> Response:
        """The page kit's script or stylesheet, or the character script, as the shell's build wrote it."""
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
    phase_record: Path | None,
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
        phase_record=phase_record,
    )
    run_simple(
        "127.0.0.1",
        port,
        app,
        threaded=True,
        use_reloader=False,
        use_debugger=False,
    )
