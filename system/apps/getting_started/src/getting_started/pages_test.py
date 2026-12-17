"""Tests for the routes: the page (built or not), the assets, the health probe, the catalog, and the contract module."""

from pathlib import Path

import pytest
from flask.testing import FlaskClient

from app_manifest.testing import assert_document_policy_admits_page
from getting_started.pages import build_pages_app
from getting_started.template_catalog import TemplateCatalogStore
from getting_started.testing import FakeTemplateCatalogFetcher
from getting_started.testing import catalog_app_document
from getting_started.testing import catalog_document
from getting_started.testing import catalog_template_document
from imbue.app_sdk.app_testing import assert_api_schema_describes_app
from imbue.app_sdk.app_testing import assert_request_guard_refuses_unknown_provenance

_CATALOG_URL = "https://example.test/catalog/new-tab-templates.json"
_MANIFEST_PATH = Path(__file__).resolve().parents[2] / "app.toml"


def _client(
    tmp_path: Path, catalog_url: str = _CATALOG_URL, fetcher: FakeTemplateCatalogFetcher | None = None
) -> FlaskClient:
    static_directory = tmp_path / "static"
    contract_path = tmp_path / "app_contract.js"
    store = TemplateCatalogStore(
        catalog_url=catalog_url,
        cache_path=tmp_path / "template_catalog.json",
        fetcher=fetcher if fetcher is not None else FakeTemplateCatalogFetcher(),
    )
    return build_pages_app(static_directory, store, contract_path).test_client()


def test_the_page_says_it_is_not_built_until_the_bundle_exists_and_then_serves_it(tmp_path: Path) -> None:
    client = _client(tmp_path)
    response = client.get("/")
    assert response.status_code == 200
    page = response.text
    assert "The Showcase page isn't available right now. It comes back on its own once it is rebuilt." in page
    assert 'id="reload">Reload</button>' in page and "Ask an agent to\nrebuild it" in page
    # A refused ask is the shell's to toast: the page holds no line or button for one.
    assert "Draft it in a chat" not in page and "ask-agent-failure" not in page
    # The build command is behind "See details", and the page asks its health probe whether it has been built since.
    assert page.index("<summary>See details</summary>") < page.index("<code>npm run build</code>")
    assert 'fetch("api/health"' in page and 'import("/_static/app_contract.js")' in page
    assert_document_policy_admits_page(response)
    assert client.get("/api/health").get_json() == {"status": "ok", "is_frontend_built": False}

    (tmp_path / "static" / "assets").mkdir(parents=True)
    # The build puts the theme boot inline in the head (workspace_ui's themeBoot), so the policy must admit it.
    built_page = "<!doctype html><title>Getting Started</title><script>wearRememberedTheme()</script>"
    (tmp_path / "static" / "index.html").write_text(built_page)
    (tmp_path / "static" / "assets" / "index.js").write_text("console.log(1)")
    built = client.get("/")
    assert built.get_data(as_text=True) == built_page
    assert built.headers["Cache-Control"] == "no-store"
    assert_document_policy_admits_page(built)
    assert client.get("/api/health").get_json() == {"status": "ok", "is_frontend_built": True}
    assert client.get("/assets/index.js").data == b"console.log(1)"
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/assets/../index.html").status_code == 404


def test_the_page_admits_images_from_the_catalogs_origin_and_the_showcase_media_and_video_from_the_media(tmp_path: Path) -> None:
    """A template's drawing is fetched from where the catalog is, and the Showcase media from the onboarding media
    bucket, so the page's policy names both for images and the bucket for video; with no catalog only the bucket
    is added."""
    policy = _client(tmp_path).get("/").headers["Content-Security-Policy"]
    assert "img-src 'self' data: blob: https://onboarding-media.imbueminds.com https://example.test;" in policy

    policy_without_catalog = (
        _client(tmp_path / "no-catalog", catalog_url="").get("/").headers["Content-Security-Policy"]
    )
    assert "img-src 'self' data: blob: https://onboarding-media.imbueminds.com;" in policy_without_catalog
    directives = [directive.strip() for directive in policy.split(";")]
    assert "media-src 'self' https://onboarding-media.imbueminds.com" in directives


def test_the_catalog_route_answers_the_catalog_with_resolved_thumbnails(tmp_path: Path) -> None:
    fetcher = FakeTemplateCatalogFetcher(
        body_by_url={
            _CATALOG_URL: catalog_document(
                catalog_template_document("inbox"),
                shelves=[{"key": "popular", "title": "Most popular", "slugs": ["inbox"]}],
            )
        }
    )
    response = _client(tmp_path, fetcher=fetcher).get("/api/templates-catalog")

    assert response.status_code == 200
    body = response.get_json()
    assert body["is_stale"] is False
    assert body["catalog"]["shelves"][0]["slugs"] == ["inbox"]
    (template,) = body["catalog"]["templates"]
    assert template["thumbnail_url"] == "https://example.test/catalog/thumbnails/someone--inbox.svg"
    assert "thumbnail" not in template
    # A catalog that lists no apps answers an empty list, so the page reads one shape.
    assert body["catalog"]["apps"] == []


def test_the_catalog_route_answers_the_apps_with_resolved_icons_and_the_shelf_entries_naming_them(
    tmp_path: Path,
) -> None:
    fetcher = FakeTemplateCatalogFetcher(
        body_by_url={
            _CATALOG_URL: catalog_document(
                catalog_template_document("inbox"),
                apps=[
                    catalog_app_document(
                        "weather-desk",
                        description="Forecasts.",
                        version="1.2.0",
                        required_accounts=[{"scope": "slack-api", "permission": "slack-read-all"}],
                        required_secrets=["OPENWEATHER_API_KEY"],
                        needs_ai=True,
                        apt_packages=["ffmpeg"],
                    )
                ],
                shelves=[{"key": "popular", "title": "Most popular", "slugs": ["app:weather-desk", "inbox"]}],
            )
        }
    )
    response = _client(tmp_path, fetcher=fetcher).get("/api/templates-catalog")

    assert response.status_code == 200
    body = response.get_json()
    assert body["catalog"]["shelves"][0]["slugs"] == ["app:weather-desk", "inbox"]
    (app,) = body["catalog"]["apps"]
    assert app["name"] == "weather-desk"
    assert app["repository_url"] == "https://github.com/someone/weather-desk"
    assert app["icon_url"] == "https://example.test/catalog/app-icons/someone--weather-desk.svg"
    assert "icon" not in app
    assert app["version"] == "1.2.0"
    assert app["required_accounts"] == [{"scope": "slack-api", "permission": "slack-read-all"}]
    assert app["required_secrets"] == ["OPENWEATHER_API_KEY"]
    assert app["needs_ai"] is True
    assert app["apt_packages"] == ["ffmpeg"]


def test_the_catalog_route_says_when_nothing_could_be_loaded_and_answers_null_when_disabled(tmp_path: Path) -> None:
    unavailable = _client(tmp_path).get("/api/templates-catalog")
    assert unavailable.status_code == 503
    assert unavailable.get_json() == {"detail": "failed to load templates"}

    disabled = _client(tmp_path / "disabled", catalog_url="").get("/api/templates-catalog")
    assert disabled.status_code == 200
    assert disabled.get_json() == {"catalog": None, "is_stale": False}


def test_a_try_again_fetches_the_catalog_past_the_hold_after_a_failed_fetch(tmp_path: Path) -> None:
    fetcher = FakeTemplateCatalogFetcher()
    client = _client(tmp_path, fetcher=fetcher)
    assert client.get("/api/templates-catalog").status_code == 503
    fetcher.body_by_url[_CATALOG_URL] = catalog_document(catalog_template_document("inbox"))

    # An ordinary read waits out the hold that follows a failure; a person's Try again does not.
    assert client.get("/api/templates-catalog").status_code == 503
    retried = client.get("/api/templates-catalog?retry=1")

    assert retried.status_code == 200 and retried.get_json()["catalog"]["templates"][0]["slug"] == "inbox"
    assert fetcher.fetched_urls == [_CATALOG_URL, _CATALOG_URL]


@pytest.mark.parametrize("is_built", [False, True])
def test_the_contract_module_is_served_from_this_origin_once_the_shell_has_built_it(
    tmp_path: Path, is_built: bool
) -> None:
    client = _client(tmp_path)
    if is_built:
        (tmp_path / "app_contract.js").write_text("export function connectToShell() {}\n")
    response = client.get("/_static/app_contract.js")
    if is_built:
        assert response.status_code == 200
        assert response.mimetype == "text/javascript"
        assert b"connectToShell" in response.data
    else:
        assert response.status_code == 404


def test_the_app_describes_its_api_the_way_its_manifest_says(tmp_path: Path) -> None:
    assert_api_schema_describes_app(_client(tmp_path), _MANIFEST_PATH)


def test_a_page_of_another_origin_and_a_header_less_request_off_loopback_are_refused(tmp_path: Path) -> None:
    """The workspace's own browser is on loopback too, so the app reads a header-less request as the owner's only
    from loopback under a loopback Host, and never one its browser marks as another origin's (the request guard,
    imbue.app_sdk.request_guard)."""
    assert_request_guard_refuses_unknown_provenance(_client(tmp_path), "GET", "/api/health")
