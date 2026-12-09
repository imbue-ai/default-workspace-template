import hashlib
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Final, assert_never

from flask import Blueprint, Flask, Response, abort, request, send_file
from imbue.app_sdk.api_schema import RouteTable, SchemalessRoute
from loguru import logger

from workspace_themes.catalog import CachingThemeCatalogLoader
from workspace_themes.contract import BUNDLE_FILE_NAME
from workspace_themes.data_types import ThemeCatalog
from workspace_themes.errors import ThemeFileNotFoundError
from workspace_themes.serving import (
    CSS_MIMETYPE,
    REVISION_QUERY_PARAMETER,
    THEME_STATIC_ROUTE_PREFIX,
    ThemeBundle,
    ThemeFile,
    ThemeStyleFile,
    resolve_theme_asset,
    theme_file_security_headers,
)

# A bundle, and a file asked for by its bare address, are revalidated on each use, so an edited theme shows on the
# next load (section 5.1).
_CACHE_CONTROL: Final[str] = "no-cache"
# A file a bundle imports is asked for by the theme's revision, and an edit anywhere in the theme's chain changes the
# revision and so the address. A browser may keep that answer instead of asking for every style file of the chain on
# every page load. For an hour rather than for good: the text sent also depends on how this code rewrites a style
# file (serving.style_text_to_serve), which the revision does not cover.
_REVISIONED_CACHE_CONTROL: Final[str] = "private, max-age=3600"
_ENDPOINT: Final[str] = "workspace_theme_static"

# The route-table entry for ``register_theme_static_route``'s route, which every app serving it merges into its own.
THEME_STATIC_ROUTE_TABLE: Final[RouteTable] = {
    ("GET", f"{THEME_STATIC_ROUTE_PREFIX}{{asset_path}}"): SchemalessRoute(
        reason="a workspace theme's bundle, or a file the bundle loads"
    ),
}
_ETAG_LENGTH: Final[int] = 16


def _etag_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_ETAG_LENGTH]


def serve_theme_static(
    load_catalog: Callable[[], ThemeCatalog], asset_path: str
) -> Response:
    """The answer to ``GET /_static/themes/<asset_path>``: the file, or 404."""
    try:
        asset = resolve_theme_asset(load_catalog(), asset_path)
    except ThemeFileNotFoundError as error:
        logger.debug("No theme file for {}: {}", asset_path, error)
        abort(404)
    match asset:
        case ThemeFile(path=path):
            response = send_file(path, conditional=True, max_age=0)
            response.headers.update(theme_file_security_headers(path))
        case ThemeBundle(css=css):
            response = Response(css, mimetype=CSS_MIMETYPE)
            response.headers.update(
                theme_file_security_headers(PurePosixPath(BUNDLE_FILE_NAME))
            )
            # Tagged by its own text: which app overlays it imports follows the apps the workspace has, which the
            # theme's revision does not cover.
            response.set_etag(_etag_of(css))
            response.make_conditional(request)
        case ThemeStyleFile(path=path, css=css):
            response = Response(css, mimetype=CSS_MIMETYPE)
            response.headers.update(theme_file_security_headers(path))
            response.set_etag(_etag_of(css))
            response.make_conditional(request)
        case _ as unreachable:
            assert_never(unreachable)
    is_asked_for_by_revision = not isinstance(asset, ThemeBundle) and bool(
        request.args.get(REVISION_QUERY_PARAMETER)
    )
    response.headers["Cache-Control"] = (
        _REVISIONED_CACHE_CONTROL if is_asked_for_by_revision else _CACHE_CONTROL
    )
    return response


def register_theme_static_route(
    application: Flask | Blueprint, load_catalog: Callable[[], ThemeCatalog]
) -> None:
    """Serve ``/_static/themes/<path>`` from this app's own origin: the theme bundles and the files they load."""

    def theme_static(asset_path: str) -> Response:
        """A workspace theme's bundle, or a file the bundle loads, served from this app's own origin."""
        return serve_theme_static(load_catalog, asset_path)

    application.add_url_rule(
        f"{THEME_STATIC_ROUTE_PREFIX}<path:asset_path>",
        endpoint=_ENDPOINT,
        view_func=theme_static,
        methods=["GET"],
    )


def register_workspace_theme_route(application: Flask | Blueprint) -> None:
    """Serve the workspace's themes from this app's origin, reading them from the working directory, which is the
    repo root every supervised app runs from."""
    loader = CachingThemeCatalogLoader(repo_root=Path.cwd())
    register_theme_static_route(application, loader.load)
