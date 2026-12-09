"""The shell's theme routes (docs/system/blueprint/workspace-themes/, section 5.2): the catalog of the workspace's
themes with the default it wears, the default's route, each theme's icons, and the theme files every app serves
from its own origin, which the shell serves for its own pages too."""

from pathlib import Path

from flask import Flask
from flask import abort
from flask import send_file
from flask.typing import ResponseReturnValue
from loguru import logger
from pydantic import Field
from workspace_themes.contract import WORKSPACE_COLOR_ROUTE
from workspace_themes.data_types import ThemeCatalog
from workspace_themes.desktop_wallpaper import DESKTOP_WALLPAPER_ROUTE
from workspace_themes.desktop_wallpaper import serve_desktop_wallpaper
from workspace_themes.errors import ThemeFileNotFoundError
from workspace_themes.flask_routes import register_theme_static_route
from workspace_themes.flask_routes import serve_workspace_color
from workspace_themes.fonts import register_design_fonts_route
from workspace_themes.primitives import ThemeId
from workspace_themes.serving import resolve_theme_icon
from workspace_themes.serving import theme_file_security_headers

from imbue.app_sdk.routes import model_response
from imbue.app_sdk.routes import parse_request_body
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.system_interface.app_context import get_state
from imbue.system_interface.shell.app_theming import is_themeable
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.state import ShellState
from imbue.system_interface.shell.theme_wire import THEME_ICON_ROUTE
from imbue.system_interface.shell.theme_wire import theme_catalog_wire


class AppThemingRequest(FrozenModel):
    """The body of the app theming route."""

    is_on: bool = Field(description="Whether the app wears the workspace's theme")


class AppThemingResponse(FrozenModel):
    """What turning an app's theming on or off answers."""

    app: str = Field(description="The app")
    is_on: bool = Field(description="Whether its theming is on now")


class ThemeChoiceRequest(FrozenModel):
    """The body of the default theme route and the desktop theme route: a theme id, or null."""

    theme: ThemeId | None = Field(
        description="The theme to wear; null wears the default (or, for the default, standard)"
    )


def _shell() -> ShellState:
    return get_state().shell


def require_available_theme(catalog: ThemeCatalog, theme: ThemeId | None) -> ThemeId | None:
    """The theme id as asked for; raises InvalidShellValueError (a 400) for one that is not available."""
    if theme is not None and catalog.find_available(theme) is None:
        found = catalog.find(theme)
        reason = "there is no such theme" if found is None else "; ".join(found.problems)
        raise InvalidShellValueError(f"theme {str(theme)!r} is not available: {reason}")
    return theme


class WorkspaceColorRefreshRequest(FrozenModel):
    """The body of the workspace colour reread: the colour Imbue Studio announced, if it named one."""

    hex: str | None = Field(
        default=None, description="The colour to wait for the label to say, as a six-digit hex colour with its hash"
    )


class WorkspaceColorRefreshResponse(FrozenModel):
    """What asking for the workspace colour to be reread answers."""

    is_started: bool = Field(description="Whether the reread was started")


class DefaultThemeResponse(FrozenModel):
    """What setting the workspace's default theme answers."""

    default: str | None = Field(description="The workspace's default theme now; null wears the standard one")


def list_themes() -> ResponseReturnValue:
    """The workspace's themes, each with what the picker shows and where its icons are, and the default it wears."""
    shell = _shell()
    return model_response(
        theme_catalog_wire(shell.themes.load(), shell.desktops.read_theme_choices(), shell.workspace_color.read())
    )


def set_default_theme() -> ResponseReturnValue:
    """Set the theme every desktop that chose none wears; null wears the standard one."""
    body = parse_request_body(ThemeChoiceRequest)
    shell = _shell()
    catalog = shell.themes.load()
    choices = shell.desktops.set_default_theme(require_available_theme(catalog, body.theme))
    shell.broadcast_themes_changed()
    return model_response(DefaultThemeResponse(default=None if choices.default is None else str(choices.default)))


def set_app_theming(app_name: str) -> ResponseReturnValue:
    """Turn a themeable app's theming on or off."""
    body = parse_request_body(AppThemingRequest)
    shell = _shell()
    entry = shell.inventory.entry(app_name)
    if entry is None:
        raise InvalidShellValueError(f"there is no app {app_name!r}")
    if not is_themeable(entry.row):
        raise InvalidShellValueError(f"{app_name!r} is not written to wear the workspace's theme over its own look")
    shell.app_theming.set(entry.row.name, body.is_on)
    shell.inventory.broadcast_if_changed()
    return model_response(AppThemingResponse(app=app_name, is_on=body.is_on))


def refresh_workspace_color() -> ResponseReturnValue:
    """Reread the workspace colour label, which Imbue Studio said changed, until it says the colour Studio named; a
    change reaches every window as ``themes_changed``. Answers at once: the rereads run on a thread of their own."""
    body = parse_request_body(WorkspaceColorRefreshRequest)
    _shell().workspace_color.refresh_in_background(body.hex)
    return model_response(WorkspaceColorRefreshResponse(is_started=True))


def serve_shell_workspace_color() -> ResponseReturnValue:
    """The colour keys the workspace colour stands for, as every app serves them (workspace_themes.flask_routes)."""
    return serve_workspace_color(_shell().workspace_color.state_path)


def serve_shell_desktop_wallpaper() -> ResponseReturnValue:
    """The default desktop's wallpaper, drawn in the workspace colour's wallpaper family."""
    return serve_desktop_wallpaper(_shell().workspace_color.read())


def serve_theme_icon(theme_id: str, file_name: str) -> ResponseReturnValue:
    """One of a theme's icons, by the URL the theme catalog gives it."""
    try:
        path = resolve_theme_icon(_shell().themes.load(), theme_id, file_name)
    except ThemeFileNotFoundError as error:
        logger.debug("No theme icon {} of {}: {}", file_name, theme_id, error)
        abort(404)
    response = send_file(path, conditional=True, max_age=0)
    response.headers["Cache-Control"] = "no-cache"
    response.headers.update(theme_file_security_headers(path))
    return response


def register_theme_routes(application: Flask) -> None:
    application.add_url_rule("/api/themes", view_func=list_themes, methods=["GET"], endpoint="list_themes")
    application.add_url_rule(
        "/api/themes/default", view_func=set_default_theme, methods=["POST"], endpoint="set_default_theme"
    )
    application.add_url_rule(
        THEME_ICON_ROUTE.format(theme_id="<theme_id>", file_name="<file_name>"),
        view_func=serve_theme_icon,
        methods=["GET"],
        endpoint="serve_theme_icon",
    )
    register_theme_static_route(application, lambda: _shell().themes.load())
    register_design_fonts_route(application, Path.cwd())
    application.add_url_rule(
        WORKSPACE_COLOR_ROUTE,
        view_func=serve_shell_workspace_color,
        methods=["GET"],
        endpoint="serve_shell_workspace_color",
    )
    application.add_url_rule(
        DESKTOP_WALLPAPER_ROUTE,
        view_func=serve_shell_desktop_wallpaper,
        methods=["GET"],
        endpoint="serve_shell_desktop_wallpaper",
    )
    application.add_url_rule(
        "/api/workspace-color/refresh",
        view_func=refresh_workspace_color,
        methods=["POST"],
        endpoint="refresh_workspace_color",
    )
    application.add_url_rule(
        "/api/apps/<app_name>/theming", view_func=set_app_theming, methods=["POST"], endpoint="set_app_theming"
    )
