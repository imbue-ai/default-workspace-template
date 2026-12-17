"""The workspace's type, ABC Diatype, served by every app from its own origin (docs/system/design-system.md), and
Caslon Ionic, the brand's display face, for the first run's title.

The files are Imbue's, published at fixed addresses on imbue.com under ``/fonts/``. A page does not load them from
there itself, so that the type still draws when the workspace is offline and no page asks another origin for
anything. The shell fetches them into ``data/.state/fonts/`` (machine state, fetched again if lost) from the moment
it starts, and each app answers ``/_static/fonts/<name>`` from that directory. The shell alone fetches: its program runs whether or not anyone has
its page open, so an app opened by itself through its sharing URL finds the files kept. A file not kept yet (the
workspace is offline, imbue.com renamed it) answers 404, and the page falls back to the system's faces, which every
font stack in ``tokens.css`` ends with. No font file is in the template.
"""

import threading
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from flask import Blueprint, Flask, Response, abort
from imbue.app_sdk.api_schema import RouteTable, SchemalessRoute

FONT_ROUTE_PREFIX: Final[str] = "/_static/fonts/"
FONT_CACHE_DIRECTORY: Final[str] = "data/.state/fonts"
FONT_MIMETYPE: Final[str] = "font/woff2"
_ENDPOINT: Final[str] = "workspace_design_font"

# The route-table entry for ``register_design_fonts_route``'s route, which every app serving it merges into its own.
FONT_ROUTE_TABLE: Final[RouteTable] = {
    ("GET", f"{FONT_ROUTE_PREFIX}{{name}}"): SchemalessRoute(
        reason="one of the workspace's font files, which the shell fetches from imbue.com and keeps"
    ),
}

# imbue.com's fixed addresses for its font files, the ones it keeps for other sites to load: unlike the content-hashed
# names its own pages use, they do not move when a file is updated.
_IMBUE_FONTS: Final[str] = "https://imbue.com/fonts/"
# Each face the type roles use, by the name the stylesheet asks for, and where imbue.com keeps it. ABC Diatype is
# the reading face, Diatype Semi-Mono the words on controls, and Diatype Mono literal text.
DIATYPE_FILES: Final[Mapping[str, str]] = {
    "diatype-400.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-Regular.woff2",
    "diatype-400-italic.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-RegularItalic.woff2",
    "diatype-500.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-Medium.woff2",
    "diatype-500-italic.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-MediumItalic.woff2",
    "diatype-700.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-Bold.woff2",
    "diatype-700-italic.woff2": f"{_IMBUE_FONTS}ABCDiatype/ABCDiatype-BoldItalic.woff2",
    "diatype-mono-400.woff2": f"{_IMBUE_FONTS}ABCDiatypeMono/ABCDiatypeMono-Regular.woff2",
    "diatype-mono-500.woff2": f"{_IMBUE_FONTS}ABCDiatypeMono/ABCDiatypeMono-Medium.woff2",
    "diatype-semi-mono-400.woff2": f"{_IMBUE_FONTS}ABCDiatypeSemi-Mono/ABCDiatypeSemi-Mono-Regular.woff2",
    "diatype-semi-mono-500.woff2": f"{_IMBUE_FONTS}ABCDiatypeSemi-Mono/ABCDiatypeSemi-Mono-Medium.woff2",
    "diatype-semi-mono-700.woff2": f"{_IMBUE_FONTS}ABCDiatypeSemi-Mono/ABCDiatypeSemi-Mono-Bold.woff2",
}
# The brand's display face, which no type role uses: the first run's title is set in it (the chat app's
# ``.first-run-headline``), as the titles of Imbue Studio's own first-run pages are.
DISPLAY_FILES: Final[Mapping[str, str]] = {
    "caslon-ionic-400.woff2": f"{_IMBUE_FONTS}CaslonIonic/CaslonIonic-Regular.woff2",
}
# Every file the shell fetches and an app serves.
FONT_FILES: Final[Mapping[str, str]] = {**DIATYPE_FILES, **DISPLAY_FILES}

_WOFF2_SIGNATURE: Final[bytes] = b"wOF2"
_FETCH_TIMEOUT_SECONDS: Final[float] = 10.0
# How long the fetcher waits before asking again for the files it could not fetch.
_RETRY_AFTER_SECONDS: Final[float] = 300.0
# A week: a font file changes rarely, and a page that has one never needs to ask again soon.
_CACHE_CONTROL: Final[str] = "public, max-age=604800"


def fetch_url(url: str) -> bytes:
    """The body at ``url``; raises on a network failure or a non-200 answer."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "imbue-workspace-fonts"}
    )
    with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT_SECONDS) as answer:
        return answer.read()


def kept_font(directory: Path, name: str) -> bytes | None:
    """The named file's bytes as kept under ``directory``; None for a name that is not one of the workspace's fonts,
    or a file not kept yet."""
    if name not in FONT_FILES:
        return None
    try:
        return (directory / name).read_bytes()
    except OSError:
        return None


class DesignFontFetcher:
    """Fetches the font files from imbue.com into one directory, on a thread of its own, asking again every few
    minutes for as long as any is missing."""

    def __init__(
        self,
        directory: Path,
        fetch: Callable[[str], bytes] = fetch_url,
        retry_after_seconds: float = _RETRY_AFTER_SECONDS,
    ) -> None:
        self._directory = directory
        self._fetch = fetch
        self._retry_after_seconds = retry_after_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def fetch_missing(self) -> bool:
        """Fetch each file not kept yet; True once every file is kept."""
        is_complete = True
        for name, url in FONT_FILES.items():
            path = self._directory / name
            if path.is_file():
                continue
            try:
                body = self._fetch(url)
            except OSError:
                body = b""
            if not body.startswith(_WOFF2_SIGNATURE):
                is_complete = False
                continue
            self._directory.mkdir(parents=True, exist_ok=True)
            # Written beside the file and renamed, so an app never reads half a font.
            partial = path.with_suffix(".partial")
            partial.write_bytes(body)
            partial.replace(path)
        return is_complete

    def start(self) -> None:
        thread = threading.Thread(target=self._run, daemon=True, name="design-font-fetch")
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.fetch_missing():
                return
            if self._stop.wait(self._retry_after_seconds):
                return


def register_design_fonts_route(
    application: Flask | Blueprint, repo_root: Path
) -> None:
    """Serve ``/_static/fonts/<name>`` from this app's own origin: the font files the shell keeps under the repo
    root."""
    directory = repo_root / FONT_CACHE_DIRECTORY

    def design_font(name: str) -> Response:
        """One of the workspace's font files, as the shell keeps it."""
        body = kept_font(directory, name)
        if body is None:
            abort(404)
        response = Response(body, mimetype=FONT_MIMETYPE)
        response.headers["Cache-Control"] = _CACHE_CONTROL
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    application.add_url_rule(
        f"{FONT_ROUTE_PREFIX}<name>",
        endpoint=_ENDPOINT,
        view_func=design_font,
        methods=["GET"],
    )
