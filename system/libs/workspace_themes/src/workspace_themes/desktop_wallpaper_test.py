import xml.etree.ElementTree as ElementTree

from flask import Flask

from workspace_themes.desktop_wallpaper import (
    render_desktop_wallpaper_svg,
    serve_desktop_wallpaper,
)
from workspace_themes.workspace_color import (
    WorkspaceColorRecord,
    render_workspace_color_css,
)


def test_with_no_colour_kept_the_desktop_is_drawn_in_imbue_s_own_wallpaper_family() -> (
    None
):
    svg = render_desktop_wallpaper_svg(WorkspaceColorRecord(hex=None))
    ElementTree.fromstring(svg)
    # tokens.css's default --color-key-wallpaper: chroma 0.1104 at hue 71.15; the field is step 3, the word step 2.
    assert "fill: oklch(0.9556 0.0296 71.15)" in svg
    assert "fill: oklch(0.9798 0.0164 71.15)" in svg


def test_the_desktop_follows_the_workspace_colour() -> None:
    teal = render_desktop_wallpaper_svg(WorkspaceColorRecord(hex="#0b292b"))
    assert teal != render_desktop_wallpaper_svg(WorkspaceColorRecord(hex=None))
    assert 'preserveAspectRatio="xMidYMax meet"' in teal


def test_the_colour_stylesheet_names_the_desktop_at_its_revision() -> None:
    css = render_workspace_color_css(WorkspaceColorRecord(hex="#0b292b"))
    assert (
        '--workspace-wallpaper-image: url("/_static/desktop_wallpaper.svg?v=3-0b292b");'
        in css
    )
    assert "workspace-wallpaper-image" not in render_workspace_color_css(
        WorkspaceColorRecord(hex=None)
    )


def test_the_answer_is_an_svg_that_is_revalidated() -> None:
    with Flask(__name__).test_request_context("/_static/desktop_wallpaper.svg"):
        answer = serve_desktop_wallpaper(WorkspaceColorRecord(hex=None))
    assert answer.mimetype == "image/svg+xml"
    assert answer.headers["Cache-Control"] == "no-cache"
