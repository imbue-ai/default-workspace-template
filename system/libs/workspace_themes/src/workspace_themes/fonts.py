"""The workspace's type, ABC Diatype, served by every app from its own origin (docs/system/design-system.md).

The files are Imbue's, hosted on imbue.com. A page cannot load them from there itself: imbue.com sends no
``Access-Control-Allow-Origin``, which a font from another origin needs. So each app answers
``/_static/fonts/<name>`` itself: the first time a file is asked for it is fetched from imbue.com and kept under
``data/.state/fonts/`` (machine state, fetched again if lost), and from then on it is served from there. A file that
cannot be fetched (the workspace is offline, imbue.com renamed it) answers 404, and the page falls back to the
system's faces, which every font stack in ``tokens.css`` ends with. No font file is in the template.
"""

import threading
import time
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
        reason="one of the workspace's Diatype font files, fetched from imbue.com and kept"
    ),
}

_IMBUE_FONTS: Final[str] = "https://imbue.com/_astro/fonts/"
# Each face the type roles use, by the name the stylesheet asks for, and where imbue.com keeps it. ABC Diatype is
# the reading face (imbue.com has it at 400 and 700, with italics), Diatype Semi-Mono the words on controls, and
# Diatype Mono literal text.
DIATYPE_FILES: Final[Mapping[str, str]] = {
    "diatype-400.woff2": f"{_IMBUE_FONTS}b5dfc622d55ea58a.woff2",
    "diatype-400-italic.woff2": f"{_IMBUE_FONTS}4190efadec8d0692.woff2",
    "diatype-700.woff2": f"{_IMBUE_FONTS}da1e780756448653.woff2",
    "diatype-700-italic.woff2": f"{_IMBUE_FONTS}7709c5074b6db0c9.woff2",
    "diatype-mono-400.woff2": f"{_IMBUE_FONTS}f3feb217ebdd7333.woff2",
    "diatype-mono-500.woff2": f"{_IMBUE_FONTS}a15e0b7817111bff.woff2",
    "diatype-semi-mono-400.woff2": f"{_IMBUE_FONTS}3cf5ee4503a54e6c.woff2",
    "diatype-semi-mono-500.woff2": f"{_IMBUE_FONTS}0c0ef9552f438986.woff2",
    "diatype-semi-mono-700.woff2": f"{_IMBUE_FONTS}a009603ac1991489.woff2",
}

_WOFF2_SIGNATURE: Final[bytes] = b"wOF2"
_FETCH_TIMEOUT_SECONDS: Final[float] = 10.0
# A file that could not be fetched is not asked for again for this long, so an offline workspace does not wait on
# imbue.com for every page it draws.
_RETRY_AFTER_SECONDS: Final[float] = 300.0
# A week: the files are named by content on imbue.com, and a page that has one never needs to ask again soon.
_CACHE_CONTROL: Final[str] = "public, max-age=604800"


def fetch_url(url: str) -> bytes:
    """The body at ``url``; raises on a network failure or a non-200 answer."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "imbue-workspace-fonts"}
    )
    with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT_SECONDS) as answer:
        return answer.read()


class FontCache:
    """The Diatype files kept under one directory, each fetched from imbue.com the first time it is asked for."""

    def __init__(
        self,
        directory: Path,
        fetch: Callable[[str], bytes] = fetch_url,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._directory = directory
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._failed_at: dict[str, float] = {}

    def file(self, name: str) -> bytes | None:
        """The named file's bytes, fetched and kept if this workspace does not have them yet; None for a name that is
        not one of Diatype's, or a file that cannot be fetched now."""
        url = DIATYPE_FILES.get(name)
        if url is None:
            return None
        path = self._directory / name
        if path.is_file():
            return path.read_bytes()
        with self._lock:
            if path.is_file():
                return path.read_bytes()
            failed_at = self._failed_at.get(name)
            if (
                failed_at is not None
                and self._clock() - failed_at < _RETRY_AFTER_SECONDS
            ):
                return None
            try:
                body = self._fetch(url)
            except OSError:
                body = b""
            if not body.startswith(_WOFF2_SIGNATURE):
                self._failed_at[name] = self._clock()
                return None
            self._directory.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".partial")
            partial.write_bytes(body)
            partial.replace(path)
            self._failed_at.pop(name, None)
            return body


def register_design_fonts_route(
    application: Flask | Blueprint, repo_root: Path
) -> None:
    """Serve ``/_static/fonts/<name>`` from this app's own origin: the Diatype files, kept under the repo root."""
    cache = FontCache(repo_root / FONT_CACHE_DIRECTORY)

    def design_font(name: str) -> Response:
        """One of the workspace's Diatype files, fetched from imbue.com the first time and kept."""
        body = cache.file(name)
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
