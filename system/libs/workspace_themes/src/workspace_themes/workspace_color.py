"""The workspace colour (docs/system/blueprint/design-system-rollout/): the one colour Imbue Studio lets a user pick
for a workspace, and the six colour keys tokens.css derives every other colour from (plus the desktop wallpaper's).

An exact port of the design spec's ``color.js``: the same OKLCH maths (Bjorn Ottosson's matrices), the same
readability rule for the primary, and the same recipe for the other five keys, written operation for operation so
the keys match what ``color.js`` computes in a browser. ``testdata/workspace_color_golden.json`` holds keys from the
real ``color.js`` (``testdata/generate_workspace_color_golden.mjs`` regenerates it), and the test compares against them.

Every app serves the keys as ``/_static/workspace_color.css``, from the colour the shell keeps in
``WORKSPACE_COLOR_STATE_PATH``; with none kept, the stylesheet sets nothing and tokens.css's defaults (Imbue's own
Courage) stand."""

import json
import math
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from pydantic import Field, ValidationError

from workspace_themes.primitives import HEX_COLOR_PATTERN

# Imbue's own primary, Courage: what tokens.css's default keys are computed from.
IMBUE_PRIMARY: Final[str] = "#492222"
# Bumped whenever the recipe changes, so a page holding the old keys fetches the new ones.
RECIPE_VERSION: Final[int] = 3

# color.js's RECIPE.
NEUTRAL_TURN: Final[float] = 65
NEUTRAL_CHROMA: Final[float] = 0.016
NEUTRAL_LIGHTNESS: Final[float] = 0.73
ACCENT_TURN: Final[float] = 155
ACCENT_MIN_CHROMA: Final[float] = 0.1
SUCCESS_HUE: Final[float] = 155
SUCCESS_CHROMA: Final[float] = 0.14
SUCCESS_GAP: Final[float] = 15
WARNING_HUE: Final[float] = 100
WARNING_CHROMA: Final[float] = 0.2
DANGER_HUE: Final[float] = 28
DANGER_CHROMA: Final[float] = 0.19
LEAN_DEGREES: Final[float] = 12
KEY_LIGHTNESS: Final[float] = 0.532
# The desktop's own colour (scenery, a theme hook): the primary's hue turned this far, at this chroma.
WALLPAPER_TURN: Final[float] = 50
WALLPAPER_CHROMA: Final[float] = 0.11
# A grey primary (chroma under this) has no hue to turn from: the neutral and wallpaper are grey, the statuses don't
# lean, and the accent is a fixed calm blue, clear of every status colour.
GREY_BELOW: Final[float] = 0.02
GREY_ACCENT_HUE: Final[float] = 244
# When the accent would read as a warning (an amber or orange hue), it and warning swap hues.
WARM_ACCENT_FROM: Final[float] = 35
WARM_ACCENT_TO: Final[float] = 100
# Otherwise the accent turns just far enough to keep this far from warning and danger; warning keeps this far from
# danger.
ACCENT_STATUS_GAP: Final[float] = 30
WARNING_DANGER_GAP: Final[float] = 25
_ACCENT_NUDGE_STEP: Final[int] = 5

# The primary's readability rule: text on it is white below CIE L* 67 and black at or above (tokens.css); a light
# primary must clear 68, a degree clear of the switch so rounding cannot flip its text.
TEXT_THRESHOLD: Final[float] = 67
LIGHT_FROM: Final[float] = 68
WHITE_TEXT_CONTRAST: Final[float] = 4.5

KEY_NAMES: Final[tuple[str, ...]] = (
    "neutral",
    "primary",
    "accent",
    "success",
    "warning",
    "danger",
    "wallpaper",
)

_BISECTION_STEPS: Final[int] = 24
_MAX_CHROMA_SEARCHED: Final[float] = 0.4
_GAMUT_EPSILON: Final[float] = 0.0005
_SHORT_HEX_LENGTH: Final[int] = 3

Rgb = tuple[float, float, float]


class MeasuredColor(FrozenModel):
    """An sRGB colour and where it sits in OKLCH: color.js's ``{ hex, L, C, h }``."""

    hex: str = Field(description="#rrggbb")
    lightness: float = Field(description="OKLCH L, 0 to 1")
    chroma: float = Field(description="OKLCH C")
    hue: float = Field(description="OKLCH h, in degrees")


class ReadablePrimary(FrozenModel):
    """The primary a picked colour stands for: itself, or moved to the nearer lightness its text reads at."""

    primary: MeasuredColor = Field(description="The primary key")
    is_moved: bool = Field(
        description="Whether the pick was moved to make its text readable"
    )


class WorkspaceKeys(FrozenModel):
    """The keys for a primary: the six families' and the desktop wallpaper's. Each key's ``chroma`` is what tokens.css multiplies its family's steps by."""

    neutral: MeasuredColor = Field(description="The neutral family's key")
    primary: MeasuredColor = Field(description="The primary family's key")
    accent: MeasuredColor = Field(description="The accent family's key")
    success: MeasuredColor = Field(description="The success family's key")
    warning: MeasuredColor = Field(description="The warning family's key")
    danger: MeasuredColor = Field(description="The danger family's key")
    wallpaper: MeasuredColor = Field(description="The desktop wallpaper family's key")

    def by_name(self) -> tuple[tuple[str, MeasuredColor], ...]:
        """The keys in color.js's order, each with its name."""
        return tuple((name, getattr(self, name)) for name in KEY_NAMES)


class WorkspaceColorRecord(FrozenModel):
    """The workspace colour the shell last read, as kept in WORKSPACE_COLOR_STATE_PATH."""

    hex: str | None = Field(
        description="The colour as #rrggbb, or None when the workspace has none (tokens.css's defaults stand)"
    )


# ---- JavaScript's arithmetic, where Python's differs ----------------------------------------------------------


@pure
def _js_mod(value: float, divisor: float) -> float:
    """JavaScript's ``%``: the remainder takes the dividend's sign."""
    return math.fmod(value, divisor)


@pure
def _js_round(value: float) -> int:
    """JavaScript's ``Math.round``: halves round up."""
    return math.floor(value + 0.5)


@pure
def _js_sign(value: float) -> float:
    if value > 0:
        return 1.0
    if value < 0:
        return -1.0
    return value


@pure
def to_fixed(value: float, digits: int) -> str:
    """JavaScript's ``Number.prototype.toFixed`` for a non-negative number: the exact value, halves rounded up."""
    return str(
        Decimal(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    )


# ---- OKLCH (Bjorn Ottosson's matrices) ------------------------------------------------------------------------


@pure
def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


@pure
def _to_linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


@pure
def _from_linear(channel: float) -> float:
    return (
        12.92 * channel
        if channel <= 0.0031308
        else 1.055 * channel ** (1 / 2.4) - 0.055
    )


@pure
def _linear_from_hex(hex_color: str) -> Rgb:
    value = int(hex_color[1:], 16)
    return (
        _to_linear(((value >> 16) & 255) / 255),
        _to_linear(((value >> 8) & 255) / 255),
        _to_linear((value & 255) / 255),
    )


@pure
def _hex_from_linear(rgb: Rgb) -> str:
    red, green, blue = (
        _js_round(_clamp01(_from_linear(channel)) * 255) for channel in rgb
    )
    return f"#{red:02x}{green:02x}{blue:02x}"


@pure
def _oklab_from_linear(rgb: Rgb) -> Rgb:
    red, green, blue = rgb
    long = math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue)
    medium = math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue)
    short = math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue)
    return (
        0.2104542553 * long + 0.793617785 * medium - 0.0040720468 * short,
        1.9779984951 * long - 2.428592205 * medium + 0.4505937099 * short,
        0.0259040371 * long + 0.7827717662 * medium - 0.808675766 * short,
    )


@pure
def _linear_from_oklch(lightness: float, chroma: float, hue: float) -> Rgb:
    a = chroma * math.cos((hue * math.pi) / 180)
    b = chroma * math.sin((hue * math.pi) / 180)
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3
    return (
        4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
        -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
        -0.0041960863 * long - 0.7034186147 * medium + 1.707614701 * short,
    )


@pure
def _is_in_gamut(rgb: Rgb) -> bool:
    return all(-_GAMUT_EPSILON <= channel <= 1 + _GAMUT_EPSILON for channel in rgb)


@pure
def measure(hex_color: str) -> MeasuredColor:
    """A #rrggbb colour as OKLCH (L 0 to 1, C, h in degrees)."""
    lightness, a, b = _oklab_from_linear(_linear_from_hex(hex_color))
    return MeasuredColor(
        hex=hex_color,
        lightness=lightness,
        chroma=math.hypot(a, b),
        hue=_js_mod((math.atan2(b, a) * 180) / math.pi + 360, 360),
    )


@pure
def _max_chroma(lightness: float, hue: float) -> float:
    low = 0.0
    high = _MAX_CHROMA_SEARCHED
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2
        if _is_in_gamut(_linear_from_oklch(lightness, middle, hue)):
            low = middle
        else:
            high = middle
    return low


@pure
def fit(lightness: float, chroma: float, hue: float) -> MeasuredColor:
    """The colour at ``lightness`` and ``hue`` with as much of ``chroma`` as sRGB allows (only chroma is lowered)."""
    clamped = _clamp01(lightness)
    fitted_chroma = min(chroma, _max_chroma(clamped, hue))
    return measure(_hex_from_linear(_linear_from_oklch(clamped, fitted_chroma, hue)))


@pure
def _relative_luminance(hex_color: str) -> float:
    red, green, blue = _linear_from_hex(hex_color)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


@pure
def contrast(first: str, second: str) -> float:
    """WCAG 2's contrast ratio between two #rrggbb colours."""
    high, low = sorted(
        (_relative_luminance(first), _relative_luminance(second)), reverse=True
    )
    return (high + 0.05) / (low + 0.05)


@pure
def _lstar(hex_color: str) -> float:
    luminance = _relative_luminance(hex_color)
    return (
        116 * math.cbrt(luminance) - 16 if luminance > 0.008856 else 903.3 * luminance
    )


@pure
def _turn(hue: float, degrees: float) -> float:
    return _js_mod(_js_mod(hue + degrees, 360) + 360, 360)


@pure
def _hue_gap(first: float, second: float) -> float:
    return abs(_js_mod(first - second + 540, 360) - 180)


@pure
def _lean(hue: float, toward: float, max_degrees: float) -> float:
    """``hue`` nudged toward ``toward`` by half the gap between them, at most ``max_degrees``."""
    difference = _js_mod(toward - hue + 540, 360) - 180
    return _turn(hue, _js_sign(difference) * min(abs(difference) / 2, max_degrees))


# ---- The primary's readability rule -------------------------------------------------------------------------


@pure
def _tinted_white(color: MeasuredColor) -> str:
    return fit(0.96 + 0.04 * color.lightness, 0.04 * color.chroma, color.hue).hex


@pure
def _is_white_readable(color: MeasuredColor) -> bool:
    return contrast(_tinted_white(color), color.hex) >= WHITE_TEXT_CONTRAST


@pure
def _is_light_enough(color: MeasuredColor) -> bool:
    return _lstar(color.hex) >= LIGHT_FROM


@pure
def _is_readable(color: MeasuredColor) -> bool:
    if _lstar(color.hex) >= TEXT_THRESHOLD:
        return _is_light_enough(color)
    return _is_white_readable(color)


@pure
def _search_readable(color: MeasuredColor, is_good_darker: bool) -> MeasuredColor:
    """The colour at ``color``'s hue and chroma nearest its lightness that reads: walking toward black when
    ``is_good_darker`` (white text must read), toward white otherwise (it must be light enough for black text)."""
    good = 0.0 if is_good_darker else 1.0
    bad = color.lightness
    for _ in range(_BISECTION_STEPS):
        middle = (good + bad) / 2
        candidate = fit(middle, color.chroma, color.hue)
        is_ok = (
            _is_white_readable(candidate)
            if is_good_darker
            else _is_light_enough(candidate)
        )
        if is_ok:
            good = middle
        else:
            bad = middle
    return fit(good, color.chroma, color.hue)


@pure
def readable_primary(hex_color: str) -> ReadablePrimary:
    """The primary to use for a picked colour: itself if its text reads, else moved to the nearer readable
    lightness."""
    color = measure(hex_color)
    if _is_readable(color):
        return ReadablePrimary(primary=color, is_moved=False)
    darker = _search_readable(color, is_good_darker=True)
    lighter = _search_readable(color, is_good_darker=False)
    is_darker_nearer = abs(darker.lightness - color.lightness) <= abs(
        lighter.lightness - color.lightness
    )
    return ReadablePrimary(
        primary=darker if is_darker_nearer else lighter, is_moved=True
    )


# ---- The keys ------------------------------------------------------------------------------------------------


@pure
def _is_warm(hue: float) -> bool:
    return WARM_ACCENT_FROM <= hue <= WARM_ACCENT_TO


@pure
def _keep_clear(hue: float, of: float, gap: float) -> float:
    """``hue`` moved to stand ``gap`` from ``of``, on the side it is on, when it is closer than that."""
    if _hue_gap(hue, of) >= gap:
        return hue
    side = -1 if _js_mod(hue - of + 540, 360) - 180 < 0 else 1
    return _turn(of, side * gap)


@pure
def keys_for(primary: MeasuredColor) -> WorkspaceKeys:
    """The keys for a primary."""
    is_grey = primary.chroma < GREY_BELOW

    def lean_to(hue: float) -> float:
        return hue if is_grey else _lean(hue, primary.hue, LEAN_DEGREES)

    accent_hue = GREY_ACCENT_HUE if is_grey else _turn(primary.hue, ACCENT_TURN)
    warning_hue = lean_to(WARNING_HUE)
    danger_hue = lean_to(DANGER_HUE)
    # The flip: the accent reads as a warning (amber, orange) and warning has leaned toward green, so they swap.
    if _is_warm(accent_hue) and warning_hue > WARNING_HUE:
        accent_hue, warning_hue = warning_hue, accent_hue
    warning_hue = _keep_clear(warning_hue, danger_hue, WARNING_DANGER_GAP)

    # The accent stays clear of warning and danger, and out of the warm band: the smallest turn from where it landed.
    def is_clear(hue: float) -> bool:
        return (
            not _is_warm(hue)
            and _hue_gap(hue, warning_hue) >= ACCENT_STATUS_GAP
            and _hue_gap(hue, danger_hue) >= ACCENT_STATUS_GAP
        )

    if not is_grey and not is_clear(accent_hue):
        for degrees in range(_ACCENT_NUDGE_STEP, 181, _ACCENT_NUDGE_STEP):
            up, down = _turn(accent_hue, degrees), _turn(accent_hue, -degrees)
            if is_clear(up):
                accent_hue = up
                break
            if is_clear(down):
                accent_hue = down
                break
    success_hue = lean_to(SUCCESS_HUE)
    if _hue_gap(success_hue, accent_hue) < SUCCESS_GAP:
        side = -1 if _js_mod(success_hue - accent_hue + 540, 360) - 180 < 0 else 1
        success_hue = _turn(accent_hue, side * SUCCESS_GAP)
    warning = fit(KEY_LIGHTNESS, WARNING_CHROMA, warning_hue)
    return WorkspaceKeys(
        neutral=fit(
            NEUTRAL_LIGHTNESS,
            0 if is_grey else NEUTRAL_CHROMA,
            _turn(primary.hue, NEUTRAL_TURN),
        ),
        primary=primary,
        accent=fit(KEY_LIGHTNESS, max(primary.chroma, ACCENT_MIN_CHROMA), accent_hue),
        success=fit(KEY_LIGHTNESS, SUCCESS_CHROMA, success_hue),
        # Warning asks for more chroma than its mid-lightness key can show, so its light steps are yellow, not
        # beige; the browser keeps the darker steps in gamut.
        warning=warning.model_copy_update(
            to_update(warning.field_ref().chroma, max(warning.chroma, WARNING_CHROMA))
        ),
        danger=fit(KEY_LIGHTNESS, DANGER_CHROMA, danger_hue),
        wallpaper=fit(KEY_LIGHTNESS, 0, 0)
        if is_grey
        else fit(KEY_LIGHTNESS, WALLPAPER_CHROMA, _turn(primary.hue, WALLPAPER_TURN)),
    )


@pure
def key_properties(keys: WorkspaceKeys) -> tuple[tuple[str, str], ...]:
    """The custom properties color.js's ``applyPrimary`` sets, in its order and with its number formatting."""
    properties: list[tuple[str, str]] = []
    for name, key in keys.by_name():
        properties.append((f"--color-key-{name}", key.hex))
        properties.append((f"--color-key-{name}-c", to_fixed(key.chroma, 4)))
        properties.append((f"--color-key-{name}-h", to_fixed(key.hue, 2)))
    properties.append(("--color-key-primary-l", to_fixed(keys.primary.lightness, 4)))
    return tuple(properties)


@pure
def normalize_hex(value: str) -> str | None:
    """The canonical lowercase #rrggbb for a 3- or 6-digit hex colour (the # optional), or None when it is not one."""
    body = value.strip().removeprefix("#")
    if len(body) == _SHORT_HEX_LENGTH:
        body = "".join(character * 2 for character in body)
    candidate = f"#{body}"
    if HEX_COLOR_PATTERN.fullmatch(candidate) is None:
        return None
    return candidate.lower()


@pure
def workspace_keys(hex_color: str) -> WorkspaceKeys:
    """The keys a picked colour stands for: its readable primary, and the keys around it."""
    return keys_for(readable_primary(hex_color).primary)


@pure
def render_workspace_color_css(record: WorkspaceColorRecord) -> str:
    """The stylesheet every app serves as /_static/workspace_color.css: the keys on ``:root``, over tokens.css's
    defaults; nothing set when no colour is kept, so the defaults (Imbue's own Courage) stand."""
    if record.hex is None:
        return "/* No workspace colour is kept: tokens.css's default keys (Imbue's Courage) stand. */\n"
    declarations = "".join(
        f"  {name}: {value};\n"
        for name, value in key_properties(workspace_keys(record.hex))
    )
    # The shell's default desktop is a picture drawn in this colour (desktop_wallpaper.py), named at the revision so a
    # new colour is a new picture.
    declarations += f'  --workspace-wallpaper-image: url("/_static/desktop_wallpaper.svg?v={workspace_color_revision(record)}");\n'
    return f"/* The keys for the workspace colour {record.hex}. */\n:root {{\n{declarations}}}\n"


@pure
def workspace_color_revision(record: WorkspaceColorRecord) -> str:
    """What changes exactly when the served stylesheet does: the colour (or none), and the recipe's version."""
    colour = "default" if record.hex is None else record.hex.removeprefix("#")
    return f"{RECIPE_VERSION}-{colour}"


def read_workspace_color(state_path: Path) -> WorkspaceColorRecord:
    """The kept workspace colour; none when nothing is kept or the file cannot be read."""
    try:
        record = WorkspaceColorRecord.model_validate(
            json.loads(state_path.read_text(encoding="utf-8"))
        )
    except (OSError, ValueError, ValidationError):
        return WorkspaceColorRecord(hex=None)
    return WorkspaceColorRecord(
        hex=None if record.hex is None else normalize_hex(record.hex)
    )


def write_workspace_color(state_path: Path, record: WorkspaceColorRecord) -> None:
    """Keep a workspace colour, replacing the file whole so a reader never sees half of one."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = state_path.with_suffix(".partial")
    partial_path.write_text(record.model_dump_json(), encoding="utf-8")
    partial_path.replace(state_path)
