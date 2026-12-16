from pathlib import Path

import pytest
from flask import Flask
from imbue.app_sdk.app_testing import assert_api_schema_describes_app

from usage.data_types import NO_ACCOUNTS
from usage.ingest import IngestStatus
from usage.prices import SavedPriceTable
from usage.runner import UsageAppContext, create_app
from usage.workspace import StaticWorkspace


def _app(tmp_path: Path) -> Flask:
    workspace = StaticWorkspace(
        fixed_accounts=NO_ACCOUNTS,
        fixed_app_names=frozenset(),
        fixed_links={},
        fixed_prices=SavedPriceTable(path=None),
    )
    built = tmp_path / "built"
    return create_app(
        UsageAppContext(
            store_path=tmp_path / "usage.db",
            workspace=workspace,
            ingest_status=IngestStatus(),
            page_kit_script=built / "workspace_theme.js",
            page_kit_stylesheet=built / "workspace_theme.css",
        )
    )


def test_the_app_describes_its_api_the_way_its_manifest_says(tmp_path: Path) -> None:
    assert_api_schema_describes_app(
        _app(tmp_path).test_client(), Path(__file__).resolve().parents[2] / "app.toml"
    )


@pytest.mark.parametrize(
    ("route", "mimetype", "body"),
    [
        ("/_static/workspace_theme.js", "text/javascript", "window.themed = true;"),
        ("/_static/workspace_theme.css", "text/css", ":root { --accent: teal; }"),
    ],
)
def test_the_page_kit_is_served_from_the_shells_build_and_is_a_404_without_it(
    tmp_path: Path, route: str, mimetype: str, body: str
) -> None:
    built = tmp_path / "built" / Path(route).name
    client = _app(tmp_path).test_client()

    assert client.get(route).status_code == 404
    built.parent.mkdir()
    built.write_text(body)
    response = client.get(route)
    assert (
        response.status_code,
        response.mimetype,
        response.headers["Cache-Control"],
    ) == (200, mimetype, "no-cache")
    assert response.get_data(as_text=True) == body


def test_the_page_links_the_page_kit(tmp_path: Path) -> None:
    page = _app(tmp_path).test_client().get("/").get_data(as_text=True)

    assert '<link rel="stylesheet" href="/_static/workspace_theme.css">' in page
    assert '<script src="/_static/workspace_theme.js"></script>' in page
