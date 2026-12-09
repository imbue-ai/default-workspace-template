import posixpath
import re
from pathlib import Path

import pytest
from app_manifest.primitives import AppName
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from workspace_themes.catalog import default_theme_roots, read_theme_catalog
from workspace_themes.contract import (
    BUILTIN_THEMES_DIRECTORY,
    GENERATED_ICONS_DIRECTORY,
    THEME_MANIFEST_FILENAME,
)
from workspace_themes.data_types import ThemeCatalog
from workspace_themes.flask_routes import register_theme_static_route
from workspace_themes.testing import write_standard_theme, write_test_theme


def test_a_bundle_is_fetched_afresh_when_an_app_it_styles_appears_under_the_same_revision(
    tmp_path: Path,
) -> None:
    write_standard_theme(tmp_path)
    folder = write_test_theme(tmp_path / BUILTIN_THEMES_DIRECTORY, "paper", "")
    manifest = folder / THEME_MANIFEST_FILENAME
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            'files = ["parts.css"]\n', 'files = ["parts.css"]\napps = ["notes"]\n'
        ),
        encoding="utf-8",
    )
    (folder / "apps").mkdir()
    (folder / "apps" / "notes.css").write_text("", encoding="utf-8")

    def catalog_with(app_names: tuple[str, ...]) -> ThemeCatalog:
        return read_theme_catalog(
            default_theme_roots(tmp_path),
            {AppName(name): frozenset() for name in app_names},
            tmp_path / GENERATED_ICONS_DIRECTORY,
        )

    without_app = catalog_with(())
    with_app = catalog_with(("notes",))
    served = [without_app]
    application = Flask(__name__)
    register_theme_static_route(application, lambda: served[0])
    client = application.test_client()

    before = client.get("/_static/themes/paper/theme.css")
    served[0] = with_app
    after = client.get(
        "/_static/themes/paper/theme.css",
        headers={"If-None-Match": before.headers["ETag"]},
    )

    paper_without_app = without_app.find("paper")
    paper_with_app = with_app.find("paper")
    assert paper_without_app is not None and paper_with_app is not None
    assert paper_without_app.revision == paper_with_app.revision
    assert b"apps/notes.css" not in before.data
    assert after.status_code == 200 and b"apps/notes.css" in after.data


def test_theme_files_are_served_with_their_security_headers(tmp_path: Path) -> None:
    write_standard_theme(tmp_path)
    folder = write_test_theme(tmp_path / BUILTIN_THEMES_DIRECTORY, "paper", "")
    (folder / "assets").mkdir()
    (folder / "assets" / "mark.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"/>', encoding="utf-8"
    )
    catalog = read_theme_catalog(
        default_theme_roots(tmp_path), {}, tmp_path / GENERATED_ICONS_DIRECTORY
    )
    application = Flask(__name__)
    register_theme_static_route(application, lambda: catalog)
    client = application.test_client()

    bundle = client.get("/_static/themes/paper/theme.css")
    style = client.get("/_static/themes/paper/parts.css")
    svg = client.get("/_static/themes/paper/assets/mark.svg")

    assert bundle.status_code == style.status_code == svg.status_code == 200
    assert bundle.headers["X-Content-Type-Options"] == "nosniff"
    assert style.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" not in style.headers
    assert svg.headers["X-Content-Type-Options"] == "nosniff"
    assert svg.headers["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    )


def test_a_style_file_with_a_relative_url_in_a_token_is_sent_rewritten_as_css(
    tmp_path: Path,
) -> None:
    write_standard_theme(tmp_path)
    folder = write_test_theme(
        tmp_path / BUILTIN_THEMES_DIRECTORY,
        "paper",
        ':root { --desk-default-wallpaper: url("assets/mark.svg"); }\n',
    )
    (folder / "assets").mkdir()
    (folder / "assets" / "mark.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"/>', encoding="utf-8"
    )
    catalog = read_theme_catalog(
        default_theme_roots(tmp_path), {}, tmp_path / GENERATED_ICONS_DIRECTORY
    )
    application = Flask(__name__)
    register_theme_static_route(application, lambda: catalog)
    client = application.test_client()

    style = client.get("/_static/themes/paper/parts.css")
    again = client.get(
        "/_static/themes/paper/parts.css",
        headers={"If-None-Match": style.headers["ETag"]},
    )

    assert style.status_code == 200 and style.mimetype == "text/css"
    assert b'url("/_static/themes/paper/assets/mark.svg")' in style.data
    assert style.headers["X-Content-Type-Options"] == "nosniff"
    assert again.status_code == 304


_KEPT_ONLY_ONCE_FIXED = pytest.mark.xfail(
    strict=True,
    reason="every theme file is sent no-cache, so a page asks for all of them on every load (issue #1430)",
)
_RELATIVE_URL_TOKEN = ':root { --desk-default-wallpaper: url("assets/mark.svg"); }\n'


def _client_for_paper_on_ink(repo_root: Path) -> FlaskClient:
    """The theme route over ``ink`` (one style file, sent as written) and ``paper`` on top of it (one style file,
    sent rewritten, and an asset)."""
    write_standard_theme(repo_root)
    write_test_theme(repo_root / BUILTIN_THEMES_DIRECTORY, "ink", "")
    paper = write_test_theme(
        repo_root / BUILTIN_THEMES_DIRECTORY, "paper", _RELATIVE_URL_TOKEN, base="ink"
    )
    (paper / "assets").mkdir()
    (paper / "assets" / "mark.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"/>', encoding="utf-8"
    )
    application = Flask(__name__)
    register_theme_static_route(
        application,
        lambda: read_theme_catalog(
            default_theme_roots(repo_root), {}, repo_root / GENERATED_ICONS_DIRECTORY
        ),
    )
    return application.test_client()


def _addresses_imported_by(client: FlaskClient, theme_id: str) -> list[str]:
    """The address of every file the theme's bundle imports, as a browser resolves it against the bundle's own."""
    bundle_address = f"/_static/themes/{theme_id}/theme.css"
    bundle = client.get(bundle_address).get_data(as_text=True)
    return [
        posixpath.normpath(posixpath.join(posixpath.dirname(bundle_address), written))
        for written in re.findall(r'@import url\("([^"]+)"\);', bundle)
    ]


def _seconds_a_browser_may_keep(response: TestResponse) -> int:
    """How long a browser may reuse the answer without asking again; 0 when it has to ask on every use."""
    if response.cache_control.no_cache is not None or response.cache_control.no_store:
        return 0
    return response.cache_control.max_age or 0


def test_a_bundle_asked_for_by_its_bare_address_is_asked_for_again_on_every_load(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)

    bundle = client.get("/_static/themes/paper/theme.css")

    assert _seconds_a_browser_may_keep(bundle) == 0, (
        "a bundle says which revision is current, so a browser should ask for it on every load"
    )


def test_a_bundle_asked_for_by_revision_is_asked_for_again_on_every_load(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)

    bundle = client.get("/_static/themes/paper/theme.css?v=0123456789abcdef")

    assert _seconds_a_browser_may_keep(bundle) == 0, (
        "a page remembers a revision that may be old, so a bundle asked for by one should still be asked for on every load"
    )


def test_a_style_file_asked_for_by_its_bare_address_is_asked_for_again_on_every_load(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)

    style = client.get("/_static/themes/ink/parts.css")

    assert _seconds_a_browser_may_keep(style) == 0, (
        "a bare address names whatever the file holds now, so a browser should ask for it on every load"
    )


@_KEPT_ONLY_ONCE_FIXED
def test_a_style_file_asked_for_by_the_address_its_bundle_imports_is_kept_by_the_browser(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    [imported] = _addresses_imported_by(client, "ink")

    style = client.get(imported)

    assert style.status_code == 200
    assert _seconds_a_browser_may_keep(style) > 0, (
        "an address that carries the revision names one text for good, so a browser should not ask for it again"
    )


def test_a_rewritten_style_file_asked_for_by_its_bare_address_is_asked_for_again_on_every_load(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)

    style = client.get("/_static/themes/paper/parts.css")

    assert _seconds_a_browser_may_keep(style) == 0, (
        "a bare address names whatever the file holds now, so a browser should ask for it on every load"
    )


@_KEPT_ONLY_ONCE_FIXED
def test_a_rewritten_style_file_asked_for_by_the_address_its_bundle_imports_is_kept_by_the_browser(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    [_, imported] = _addresses_imported_by(client, "paper")

    style = client.get(imported)

    assert b'url("/_static/themes/paper/assets/mark.svg")' in style.data
    assert _seconds_a_browser_may_keep(style) > 0, (
        "a style file sent rewritten should be kept like one sent as written"
    )


@_KEPT_ONLY_ONCE_FIXED
def test_a_base_theme_s_style_file_asked_for_by_the_address_a_theme_above_it_imports_is_kept_by_the_browser(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    [imported_from_base, _] = _addresses_imported_by(client, "paper")

    style = client.get(imported_from_base)

    assert imported_from_base.startswith("/_static/themes/ink/parts.css?v=")
    assert _seconds_a_browser_may_keep(style) > 0, (
        "a base's file reached through the revision of the theme above it should be kept too"
    )


@_KEPT_ONLY_ONCE_FIXED
def test_every_file_a_bundle_over_two_themes_imports_is_kept_by_the_browser(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    imported = _addresses_imported_by(client, "paper")

    kept = [
        address
        for address in imported
        if _seconds_a_browser_may_keep(client.get(address)) > 0
    ]

    assert (len(imported), len(kept)) == (2, 2), (
        "a second load of a page should ask for the bundle alone: all 2 of its 2 imports kept"
    )


@_KEPT_ONLY_ONCE_FIXED
def test_a_kept_style_file_asked_for_again_with_its_tag_is_answered_unchanged_and_still_kept(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    [_, imported] = _addresses_imported_by(client, "paper")
    first = client.get(imported)

    again = client.get(imported, headers={"If-None-Match": first.headers["ETag"]})

    assert again.status_code == 304
    assert _seconds_a_browser_may_keep(again) > 0, (
        "an unchanged answer should renew how long the browser keeps the file"
    )


def test_an_asset_asked_for_by_its_bare_address_is_asked_for_again_on_every_load(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)

    asset = client.get("/_static/themes/paper/assets/mark.svg")

    assert _seconds_a_browser_may_keep(asset) == 0, (
        "a style file names an asset by its bare address, so a browser should ask for it on every load"
    )


def test_editing_a_style_file_changes_the_address_every_bundle_above_it_imports_it_by(
    tmp_path: Path,
) -> None:
    client = _client_for_paper_on_ink(tmp_path)
    [before, _] = _addresses_imported_by(client, "paper")
    (tmp_path / BUILTIN_THEMES_DIRECTORY / "ink" / "parts.css").write_text(
        "[data-part='window'] { color: red; }\n", encoding="utf-8"
    )

    [after, _] = _addresses_imported_by(client, "paper")

    assert before != after, (
        "an edit should give the file a new address, or a browser that kept the old text would never see the new one"
    )
    assert posixpath.dirname(before) == posixpath.dirname(after)
