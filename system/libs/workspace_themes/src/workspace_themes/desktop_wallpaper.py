"""The shell's default desktop (the design spec's desktop): a field in the wallpaper family with the "studio"
wordmark along its bottom edge, both in the workspace colour's wallpaper key (``workspace_color``).

Served as ``/_static/desktop_wallpaper.svg``: a picture in CSS cannot take custom properties, so the shell draws the
colours into it. The SVG has no size of its own, so a page drawing it ``cover`` gets the field across the whole box
and the wordmark across the bottom at the box's full width, cropped as the spec's desktop crops it (the 1440x399
crop of Figma Design System WIP, node 268:5577): larger than the frame, so its first and last letters run off the
sides and its bottom runs off the bottom edge. The letterforms are the Studio wordmark from the Studio Branding file
in Figma (node 317:764), scaled to the spec's word width.
"""

from typing import Final

from flask import Response, request
from imbue.app_sdk.api_schema import RouteTable, SchemalessRoute
from imbue.imbue_common.pure import pure

from workspace_themes.workspace_color import (
    IMBUE_PRIMARY,
    MeasuredColor,
    WorkspaceColorRecord,
    to_fixed,
    workspace_keys,
)

DESKTOP_WALLPAPER_ROUTE: Final[str] = "/_static/desktop_wallpaper.svg"
SVG_MIMETYPE: Final[str] = "image/svg+xml"

DESKTOP_WALLPAPER_ROUTE_TABLE: Final[RouteTable] = {
    ("GET", DESKTOP_WALLPAPER_ROUTE): SchemalessRoute(
        reason="the default desktop's wallpaper, drawn in the workspace colour's wallpaper family"
    ),
}

# The wallpaper family's steps the desktop is drawn in (tokens.css's --color-wallpaper-3 and --color-wallpaper-2): the field,
# and the wordmark a step lighter. Each is (lightness, the key chroma's multiplier).
_FIELD_STEP: Final[tuple[float, float]] = (0.9556, 0.268)
_MARK_STEP: Final[tuple[float, float]] = (0.9798, 0.149)

# The spec's crop: a frame 1440 wide showing the word's top 399, the word 1705 wide from 132 left of the frame.
_CROP_WIDTH: Final[float] = 1440
_CROP_HEIGHT: Final[float] = 399
_WORD_LEFT: Final[float] = -132
_WORD_WIDTH: Final[float] = 1705
# The Figma path's own width.
_PATH_WIDTH: Final[float] = 1920
_WORDMARK_PATH: Final[str] = (
    "M255.954 298.088C255.335 322.256 312.965 343.325 340.231 391.041C345.188 399.716 349.526 399.096 351.385 389.182C361.92 348.283 386.087 311.102 387.327 276.4C387.946 257.19 376.172 243.557 363.159 229.304C360.68 225.586 356.343 227.445 354.484 231.163C332.795 268.344 257.813 255.95 255.954 298.088ZM1518.86 459.825C1505.85 513.737 1456.9 552.158 1403.6 548.44C1365.18 545.961 1323.05 518.695 1312.51 464.163C1307.55 441.854 1299.5 441.854 1290.2 462.304C1259.84 534.807 1169.36 547.82 1134.04 548.44C1042.95 547.82 966.109 513.737 943.181 454.248C938.223 439.995 933.885 439.995 927.689 453.628C917.154 478.416 906 490.19 884.311 506.921C814.287 561.453 653.79 571.368 597.399 498.865C541.627 425.743 568.893 276.4 577.569 236.74C579.428 225.586 570.133 221.868 560.837 228.065C544.106 240.458 523.656 262.767 523.037 290.033C521.797 327.214 548.444 368.732 546.585 426.982C544.726 487.091 534.191 547.82 434.422 547.82C381.749 547.82 364.398 496.386 358.821 467.881C356.962 456.727 350.146 457.346 345.808 467.881C327.218 516.216 239.223 547.82 158.045 547.82C96.6962 547.82 -1.83311 529.849 0.0259303 475.937C1.88497 423.264 113.428 431.32 114.667 391.041C115.906 355.099 58.8956 285.695 60.7547 227.445C63.2334 167.336 116.526 123.958 198.944 123.958C253.476 123.958 300.571 146.886 332.175 169.195C335.273 171.674 338.372 170.434 340.231 167.336C358.821 138.211 424.507 155.562 453.013 64.4687C473.462 -3.07653 498.869 0.0218799 513.122 0.0218799C527.994 0.0218799 550.303 6.21869 554.641 57.0325C558.359 102.889 580.047 145.647 646.973 142.549C666.183 141.309 705.843 140.689 713.279 209.474C720.715 272.062 715.138 369.971 745.502 373.69C774.008 376.788 777.726 326.594 784.542 292.511C790.739 257.19 788.26 149.365 840.933 145.027C913.436 138.83 932.646 200.799 938.223 270.823C940.082 283.216 948.758 283.836 951.856 273.301C977.263 187.785 1029.94 154.322 1147.68 141.929C1247.44 131.394 1180.52 0.641561 1280.91 0.641561C1374.48 0.641561 1329.24 209.474 1326.76 265.245C1326.14 281.357 1334.82 281.357 1338.54 268.963C1349.07 233.642 1380.06 198.32 1401.74 179.11C1414.76 167.955 1420.33 154.322 1402.98 138.211C1385.63 123.958 1368.28 97.3118 1378.2 62.6097C1393.07 16.1336 1476.73 -16.0898 1514.53 19.8517C1550.47 54.5538 1524.44 104.748 1494.7 130.775C1463.71 158.041 1487.26 172.913 1501.51 189.644C1518.24 209.474 1526.3 223.107 1531.26 266.485C1532.5 278.878 1536.84 280.118 1541.17 268.344C1572.78 183.447 1652.72 131.394 1741.95 131.394C1858.45 131.394 1924.14 203.897 1919.8 316.059C1914.84 459.206 1828.09 547.82 1706.01 547.82C1632.27 547.82 1559.76 509.4 1540.55 459.825C1533.12 440.615 1525.68 436.897 1518.86 459.825ZM1134.66 294.99C1109.87 294.99 1093.14 316.059 1092.52 335.889C1091.9 353.86 1103.68 377.408 1126.61 377.408C1149.53 377.408 1168.12 357.578 1169.36 331.551C1169.98 312.961 1160.07 294.99 1134.66 294.99ZM1732.03 294.99C1707.25 294.99 1690.52 316.059 1689.9 335.889C1689.28 353.86 1701.05 377.408 1723.98 377.408C1746.91 377.408 1765.5 357.578 1766.74 331.551C1767.36 312.961 1757.44 294.99 1732.03 294.99Z"
)


@pure
def _step_colour(key: MeasuredColor, step: tuple[float, float]) -> str:
    lightness, multiplier = step
    return f"oklch({lightness} {to_fixed(key.chroma * multiplier, 4)} {to_fixed(key.hue, 2)})"


@pure
def render_desktop_wallpaper_svg(record: WorkspaceColorRecord) -> str:
    """The default desktop for the kept workspace colour, or for Imbue's own when none is kept."""
    key = workspace_keys(record.hex or IMBUE_PRIMARY).wallpaper
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">'
        f'<rect width="100%" height="100%" style="fill: {_step_colour(key, _FIELD_STEP)}"/>'
        f'<svg width="100%" height="100%" viewBox="0 0 {_CROP_WIDTH} {_CROP_HEIGHT}" '
        'preserveAspectRatio="xMidYMax meet">'
        f'<path transform="translate({_WORD_LEFT} 0) scale({_WORD_WIDTH / _PATH_WIDTH:.5f})" d="{_WORDMARK_PATH}" '
        f'style="fill: {_step_colour(key, _MARK_STEP)}"/>'
        "</svg></svg>\n"
    )


def serve_desktop_wallpaper(record: WorkspaceColorRecord) -> Response:
    """The answer to ``GET /_static/desktop_wallpaper.svg``. A page asks for it at the colour's revision
    (``--workspace-wallpaper-image`` in workspace_color.css), so a new colour is a new URL."""
    response = Response(render_desktop_wallpaper_svg(record), mimetype=SVG_MIMETYPE)
    response.add_etag()
    response.make_conditional(request)
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
