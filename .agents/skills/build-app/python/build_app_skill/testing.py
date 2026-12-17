"""Test helpers for the scaffold: a stand-in for the workspace shell a scaffolded app fetches from, and what a test
reads off an icon a scaffolded app renders."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Generator
from contextlib import contextmanager
from threading import Thread

from flask import Flask, Response, abort, request
from werkzeug.serving import make_server


class ShellStandIn:
    """A local HTTP server standing in for the workspace shell: what it answers, and what it was asked."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.body_by_path: dict[str, bytes] = {}
        self.requested_paths: list[str] = []


@contextmanager
def running_shell_stand_in() -> Generator[ShellStandIn, None, None]:
    """Serve a stand-in for the workspace shell on a free loopback port for the length of the block."""
    app = Flask("shell-stand-in", static_folder=None)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    stand_in = ShellStandIn(f"http://127.0.0.1:{server.server_port}")

    def serve(requested_path: str) -> Response:
        stand_in.requested_paths.append(request.path)
        body = stand_in.body_by_path.get(request.path)
        if body is None:
            abort(404)
        return Response(body, mimetype="application/octet-stream")

    app.add_url_rule("/<path:requested_path>", view_func=serve)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield stand_in
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def manifest_without_internal(manifest: str) -> str:
    """A scaffolded manifest with no ``internal`` line: what go-real leaves, and what a scaffold older than
    ``internal`` wrote."""
    return "".join(
        line
        for line in manifest.splitlines(keepends=True)
        if not line.startswith("internal =")
    )


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_RGBA_COLOR_TYPE = 6


def png_size(png: bytes) -> tuple[int, int]:
    """A PNG's width and height, from its header."""
    assert png[:8] == _PNG_SIGNATURE and png[12:16] == b"IHDR"
    width, height = struct.unpack(">II", png[16:24])
    return width, height


def png_top_left_rgba(png: bytes) -> tuple[int, int, int, int]:
    """The top-left pixel of an 8-bit RGBA PNG. Every scanline filter leaves the first row's first pixel as stored
    (it has no neighbour to predict from), so it is the first four bytes after the first filter byte."""
    assert png[24] == 8 and png[25] == _RGBA_COLOR_TYPE
    offset = 8
    compressed = b""
    while offset < len(png):
        (length,) = struct.unpack(">I", png[offset : offset + 4])
        if png[offset + 4 : offset + 8] == b"IDAT":
            compressed += png[offset + 8 : offset + 8 + length]
        offset += 12 + length
    red, green, blue, alpha = zlib.decompress(compressed)[1:5]
    return red, green, blue, alpha
