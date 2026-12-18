import re
import threading
from pathlib import Path

from flask import Flask

from workspace_themes.fonts import (
    FONT_FILES,
    DesignFontFetcher,
    kept_font,
    register_design_fonts_route,
)

_WOFF2 = b"wOF2" + b"\x00" * 16


class _Fetcher:
    def __init__(self, body: bytes | Exception) -> None:
        self.body = body
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def test_every_file_is_fetched_once_and_kept(tmp_path: Path) -> None:
    fetch = _Fetcher(_WOFF2)
    assert DesignFontFetcher(tmp_path, fetch=fetch).fetch_missing()
    assert sorted(fetch.urls) == sorted(FONT_FILES.values())
    assert all((tmp_path / name).read_bytes() == _WOFF2 for name in FONT_FILES)
    assert DesignFontFetcher(tmp_path, fetch=fetch).fetch_missing()
    assert len(fetch.urls) == len(FONT_FILES)
    assert list(tmp_path.glob("*.partial")) == []


def test_only_the_files_not_kept_are_fetched(tmp_path: Path) -> None:
    (tmp_path / "diatype-400.woff2").write_bytes(_WOFF2)
    fetch = _Fetcher(_WOFF2)
    assert DesignFontFetcher(tmp_path, fetch=fetch).fetch_missing()
    assert FONT_FILES["diatype-400.woff2"] not in fetch.urls
    assert len(fetch.urls) == len(FONT_FILES) - 1


def test_a_failed_fetch_keeps_nothing_and_reports_files_missing(tmp_path: Path) -> None:
    fetcher = DesignFontFetcher(tmp_path, fetch=_Fetcher(OSError("offline")))
    assert not fetcher.fetch_missing()
    assert not tmp_path.exists() or list(tmp_path.iterdir()) == []


def test_a_body_that_is_not_woff2_is_not_kept(tmp_path: Path) -> None:
    fetcher = DesignFontFetcher(tmp_path, fetch=_Fetcher(b"<html>not found</html>"))
    assert not fetcher.fetch_missing()
    assert not (tmp_path / "diatype-mono-400.woff2").exists()


def test_the_background_fetch_asks_again_until_every_file_is_kept(tmp_path: Path) -> None:
    is_kept = threading.Event()

    class _OfflineThenOnline:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, url: str) -> bytes:
            self.calls += 1
            if self.calls <= len(FONT_FILES):
                raise OSError("offline")
            if self.calls == 2 * len(FONT_FILES):
                is_kept.set()
            return _WOFF2

    fetch = _OfflineThenOnline()
    fetcher = DesignFontFetcher(tmp_path, fetch=fetch, retry_after_seconds=0.01)
    fetcher.start()
    assert is_kept.wait(timeout=10)
    fetcher.stop()
    assert all((tmp_path / name).is_file() for name in FONT_FILES)
    assert fetch.calls == 2 * len(FONT_FILES)


def test_a_stopped_fetch_asks_no_more(tmp_path: Path) -> None:
    fetch = _Fetcher(OSError("offline"))
    fetcher = DesignFontFetcher(tmp_path, fetch=fetch, retry_after_seconds=3600.0)
    fetcher.start()
    fetcher.stop()
    assert len(fetch.urls) <= len(FONT_FILES)


def test_a_name_that_is_not_a_font_of_the_workspace_is_never_read(tmp_path: Path) -> None:
    (tmp_path / "fonts").mkdir()
    (tmp_path / "secret.woff2").write_bytes(_WOFF2)
    assert kept_font(tmp_path / "fonts", "../secret.woff2") is None


def test_the_route_serves_kept_files_and_404s_the_rest_without_fetching(tmp_path: Path) -> None:
    kept = tmp_path / "data/.state/fonts"
    kept.mkdir(parents=True)
    (kept / "diatype-400.woff2").write_bytes(_WOFF2)
    application = Flask(__name__)
    register_design_fonts_route(application, tmp_path)
    client = application.test_client()
    answer = client.get("/_static/fonts/diatype-400.woff2")
    assert answer.status_code == 200
    assert answer.mimetype == "font/woff2"
    assert answer.data == _WOFF2
    assert client.get("/_static/fonts/other.woff2").status_code == 404
    assert client.get("/_static/fonts/diatype-700.woff2").status_code == 404
    assert not (kept / "diatype-700.woff2").exists()


def test_the_display_face_is_fetched_and_served_with_diatype(tmp_path: Path) -> None:
    kept = tmp_path / "data/.state/fonts"
    assert DesignFontFetcher(kept, fetch=_Fetcher(_WOFF2)).fetch_missing()
    application = Flask(__name__)
    register_design_fonts_route(application, tmp_path)
    answer = application.test_client().get("/_static/fonts/caslon-ionic-400.woff2")
    assert answer.status_code == 200
    assert answer.data == _WOFF2


def test_the_stylesheet_asks_for_exactly_the_files_the_shell_fetches() -> None:
    stylesheet = Path(__file__).parents[3] / "workspace_ui/src/fonts.css"
    asked = re.findall(r'url\("/_static/fonts/([^"]+)"\)', stylesheet.read_text())
    assert sorted(asked) == sorted(FONT_FILES)
    assert all(url.startswith("https://imbue.com/fonts/") for url in FONT_FILES.values())
