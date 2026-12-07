from pathlib import Path

from flask import Flask

from workspace_themes.fonts import DIATYPE_FILES, FontCache, register_design_fonts_route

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


def test_a_name_that_is_not_diatypes_is_never_fetched(tmp_path: Path) -> None:
    fetch = _Fetcher(_WOFF2)
    assert FontCache(tmp_path, fetch=fetch).file("../secret.woff2") is None
    assert fetch.urls == []


def test_a_file_is_fetched_once_and_kept(tmp_path: Path) -> None:
    fetch = _Fetcher(_WOFF2)
    cache = FontCache(tmp_path, fetch=fetch)
    assert cache.file("diatype-400.woff2") == _WOFF2
    assert FontCache(tmp_path, fetch=fetch).file("diatype-400.woff2") == _WOFF2
    assert fetch.urls == [DIATYPE_FILES["diatype-400.woff2"]]
    assert (tmp_path / "diatype-400.woff2").read_bytes() == _WOFF2


def test_a_failed_fetch_is_not_retried_until_the_backoff_passes(tmp_path: Path) -> None:
    now = [0.0]
    fetch = _Fetcher(OSError("offline"))
    cache = FontCache(tmp_path, fetch=fetch, clock=lambda: now[0])
    assert cache.file("diatype-700.woff2") is None
    now[0] = 100.0
    assert cache.file("diatype-700.woff2") is None
    assert len(fetch.urls) == 1
    now[0] = 400.0
    fetch.body = _WOFF2
    assert cache.file("diatype-700.woff2") == _WOFF2
    assert len(fetch.urls) == 2


def test_a_body_that_is_not_woff2_is_not_kept(tmp_path: Path) -> None:
    cache = FontCache(tmp_path, fetch=_Fetcher(b"<html>not found</html>"))
    assert cache.file("diatype-mono-400.woff2") is None
    assert not (tmp_path / "diatype-mono-400.woff2").exists()


def test_the_route_serves_kept_files_and_404s_the_rest(tmp_path: Path) -> None:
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
