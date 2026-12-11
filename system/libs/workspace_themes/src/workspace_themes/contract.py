# The interface's side of the theme contract (docs/system/blueprint/workspace-themes/, section 4), as the validator
# checks a theme against it. The frontend's copy of the parts list is system/libs/workspace_ui/src/themes/parts.ts;
# the shell's theme_contract_test.py keeps the two, and the color tokens here and in tokens.css, equal.

from collections.abc import Mapping
from typing import Final

from workspace_themes.primitives import ChromeSlot, ThemeId, TitleAlign

# Contract 2 is the design system's (docs/system/design-system.md): its colour roles, keys, type, radii and shadows
# replaced contract 1's --c-* tokens (workspace_themes.token_renames holds the table, and migration moves a theme).
CONTRACT_VERSION: Final[int] = 2

STANDARD_THEME_ID: Final[ThemeId] = ThemeId("standard")

THEME_MANIFEST_FILENAME: Final[str] = "theme.toml"
# The generated bundle's name at the top of a theme's served folder (section 5.1), so no style file may take it.
BUNDLE_FILE_NAME: Final[str] = "theme.css"

# The roots a workspace's themes are found in, relative to the repo root, in the order they are scanned.
BUILTIN_THEMES_DIRECTORY: Final[str] = "system/themes"
WORKSPACE_THEMES_DIRECTORY: Final[str] = "themes"
# Where icons generated in a workspace for a built-in theme are kept, so the built-in folder stays as shipped.
GENERATED_ICONS_DIRECTORY: Final[str] = "data/.themes"
# Where the shell keeps the workspace colour it last read from Imbue Studio's label, for every app to serve.
WORKSPACE_COLOR_STATE_PATH: Final[str] = "data/.state/workspace_color.json"
# Where every app serves the colour keys that colour stands for, beside the theme bundles.
WORKSPACE_COLOR_ROUTE: Final[str] = "/_static/workspace_color.css"

# The most themes a base chain holds, counting standard and the theme itself.
MAX_BASE_CHAIN_DEPTH: Final[int] = 4
MAX_THEME_FOLDER_BYTES: Final[int] = 16 * 1024 * 1024
MAX_STYLE_FILES_BYTES: Final[int] = 2 * 1024 * 1024

STYLE_FILE_SUFFIX: Final[str] = ".css"
APP_STYLES_DIRECTORY: Final[str] = "apps"
ALLOWED_FILE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".toml",
        ".md",
        ".json",
        ".css",
        ".woff2",
        ".woff",
        ".ttf",
        ".otf",
        ".png",
        ".gif",
        ".bmp",
        ".webp",
        ".jpg",
        ".svg",
        ".txt",
    }
)
LICENSE_FILE_PREFIXES: Final[tuple[str, ...]] = ("LICENSE", "COPYING")
# The CSS functions whose string arguments are URLs: in image-set() a bare string is an image, as in url().
URL_FUNCTION_NAMES: Final[frozenset[str]] = frozenset(
    {"url", "src", "image-set", "-webkit-image-set"}
)
# What a page may load from a theme folder over the wire: style files and what they reference. The manifest, the
# guide, and vendoring maps stay on disk.
SERVED_FILE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".css",
        ".woff2",
        ".woff",
        ".ttf",
        ".otf",
        ".png",
        ".gif",
        ".bmp",
        ".webp",
        ".jpg",
        ".svg",
    }
)

CORE_PARTS: Final[tuple[str, ...]] = (
    "desktop",
    "window",
    "window-frame",
    "title-bar",
    "window-icon",
    "window-title",
    "window-control",
    "window-content",
    "taskbar",
    "taskbar-entry",
    "launcher-field",
    "shortcut",
    "shortcut-label",
    "app-icon",
    "button",
    "field",
    "select",
    "menu",
    "menu-item",
    "menu-separator",
    "dialog",
    "dialog-header",
    "dialog-title",
    "dialog-actions",
    "tooltip",
    "badge",
    "tile",
    "list-row",
    "avatar",
    "person-avatar",
    "checkbox",
    "switch",
)

# Contract 2's colour roles (system/libs/workspace_ui/src/tokens.css, docs/system/design-system.md). A theme sets
# roles to restyle what they colour; hover and pressed are computed from them and are not a theme's to set.
COLOR_TOKENS: Final[tuple[str, ...]] = (
    "--color-surface",
    "--color-surface-raised",
    "--color-surface-sunken",
    "--color-surface-overlay",
    "--color-surface-inverse",
    "--color-surface-selected",
    "--color-surface-primary-bold",
    "--color-surface-accent",
    "--color-surface-accent-bold",
    "--color-surface-success",
    "--color-surface-success-bold",
    "--color-surface-warning",
    "--color-surface-warning-bold",
    "--color-surface-danger",
    "--color-surface-danger-bold",
    "--color-surface-neutral",
    "--color-content",
    "--color-content-subtle",
    "--color-content-subtlest",
    "--color-content-inverse",
    "--color-content-inverse-subtle",
    "--color-content-on-primary",
    "--color-content-accent",
    "--color-content-on-accent",
    "--color-content-success",
    "--color-content-on-success",
    "--color-content-warning",
    "--color-content-on-warning",
    "--color-content-danger",
    "--color-content-on-danger",
    "--color-content-on-neutral",
    "--color-border",
    "--color-border-subtle",
    "--color-border-strong",
    "--color-border-selected",
    "--color-border-focused",
    "--color-border-danger",
    "--color-scrim",
)

# The six keys every colour family is derived from. A theme with a palette of its own sets them, so the families
# and the computed hover and pressed states take its hues; a theme that takes the workspace colour leaves them.
KEY_NAMES: Final[tuple[str, ...]] = (
    "neutral",
    "primary",
    "accent",
    "success",
    "warning",
    "danger",
)
KEY_TOKENS: Final[tuple[str, ...]] = (
    *(f"--color-key-{name}" for name in KEY_NAMES),
    *(f"--color-key-{name}-c" for name in KEY_NAMES),
    *(f"--color-key-{name}-h" for name in KEY_NAMES),
    "--color-key-primary-l",
)

TYPE_TOKENS: Final[tuple[str, ...]] = (
    "--font-sans",
    "--font-control",
    "--font-mono",
    "--font-weight-regular",
    "--font-weight-medium",
    "--font-weight-bold",
)

SHAPE_TOKENS: Final[tuple[str, ...]] = (
    "--radius-sm",
    "--radius-md",
    "--radius-lg",
    "--radius-xl",
    "--radius-squircle",
)

ELEVATION_TOKENS: Final[tuple[str, ...]] = (
    "--shadow-raised",
    "--shadow-overlay",
    "--shadow-legible",
)

# Where a piece's look is a theming decision, it has a hook of its own whose default is a system token (spec, "Theme
# hooks"). Behaviour and layout constants are not themeable.
DESKTOP_TOKENS: Final[tuple[str, ...]] = (
    "--desk-window-shadow",
    "--desk-title-bar-surface",
    "--desk-taskbar-surface",
    "--desk-taskbar-edge",
    "--desk-taskbar-entry-shadow",
    "--desk-taskbar-entry-radius",
    "--desk-backdrop",
    "--desk-default-wallpaper",
    "--desk-icon-size",
    "--desk-icon-radius",
    "--desk-icon-shadow",
    "--desk-icon-shadow-lifted",
    "--desk-shortcut-label-color",
    "--desk-shortcut-label-shadow",
    "--desk-shortcut-label-weight",
    "--desk-shortcut-lift-scale",
    "--desk-bubble-radius",
    "--desk-toast-radius",
    "--desk-overview-thumbnail-radius",
    "--desk-phone-sheet-radius",
    "--desk-phone-tile-radius",
    "--desk-avatar-color",
    "--desk-avatar-shadow-color",
)

# The desktop's metrics a theme may set, each to a pixel length within its range: the shell's geometry reads them.
PIXEL_RANGE_BY_METRIC_TOKEN: Final[dict[str, tuple[int, int]]] = {
    "--desk-title-bar-height": (16, 64),
    "--desk-window-radius": (0, 32),
    "--desk-taskbar-height": (24, 96),
    "--desk-window-control-size": (12, 48),
    "--desk-taskbar-entry-size": (16, 64),
}

TERMINAL_TOKENS: Final[tuple[str, ...]] = (
    "--term-background",
    "--term-foreground",
    "--term-cursor",
    "--term-selection",
    *(f"--term-ansi-{index}" for index in range(16)),
)

CONTRACT_TOKENS: Final[frozenset[str]] = frozenset(
    (
        *COLOR_TOKENS,
        *KEY_TOKENS,
        *TYPE_TOKENS,
        *SHAPE_TOKENS,
        *ELEVATION_TOKENS,
        *DESKTOP_TOKENS,
        *PIXEL_RANGE_BY_METRIC_TOKEN,
        *TERMINAL_TOKENS,
    )
)

# A theme's own helper properties (a bevel it reuses, a stripe pattern) carry this prefix.
PRIVATE_TOKEN_PREFIX: Final[str] = "--theme-"

# Attribute selectors a theme may not use: they reach into an app's private markup.
FORBIDDEN_SELECTOR_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {"class", "id", "style"}
)

# The at-rules a style file may contain. @import and @layer are the bundle's business (section 5.1).
ALLOWED_AT_RULES: Final[frozenset[str]] = frozenset(
    {"media", "supports", "container", "font-face", "keyframes", "-webkit-keyframes"}
)
# The at-rules whose block holds further rules rather than declarations or keyframes.
GROUPING_AT_RULES: Final[frozenset[str]] = frozenset({"media", "supports", "container"})

# The attribute the page kit's script sets on <html>: a page built as plain HTML, whose bare controls take their
# parts' styles (section 5.3).
PAGE_KIT_ROOT_ATTRIBUTE: Final[str] = "data-page-kit"
# The bare elements on a page-kit page that take each part's styles, as selectors of zero specificity beyond the
# element itself: an app's own class rules still win over the theme's, and a widget's own controls keep their look
# wherever its stylesheet says otherwise.
_TEXT_INPUT_TYPES: Final[str] = (
    '[type="text"], [type="search"], [type="email"], [type="url"], [type="password"], [type="number"], '
    '[type="tel"], :not([type])'
)
BARE_CONTROLS_BY_PART: Final[Mapping[str, tuple[str, ...]]] = {
    "button": (":is(button)",),
    "field": (f":is(input):where({_TEXT_INPUT_TYPES})", ":is(textarea)"),
    "select": (":is(select)",),
}

# The standard title bar (section 4.3; the multiplayer spec, section 9.1): the window menu and Refresh lead, the
# icon and title sit centred over the bar.
STANDARD_TITLE_ALIGN: Final[TitleAlign] = TitleAlign.CENTER
STANDARD_LEADING_SLOTS: Final[tuple[ChromeSlot, ...]] = (
    ChromeSlot.MENU,
    ChromeSlot.REFRESH,
    ChromeSlot.ICON,
    ChromeSlot.TITLE,
)
STANDARD_TRAILING_SLOTS: Final[tuple[ChromeSlot, ...]] = (
    ChromeSlot.MINIMIZE,
    ChromeSlot.MAXIMIZE,
    ChromeSlot.CLOSE,
)
OPTIONAL_CHROME_SLOTS: Final[frozenset[ChromeSlot]] = frozenset({ChromeSlot.ICON})

# The generic program icon's file name, without its suffix.
FALLBACK_ICON_STEM: Final[str] = "app"
ICONS_DIRECTORY: Final[str] = "icons"
