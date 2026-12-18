import re
import tomllib
from collections.abc import Sequence
from enum import auto
from pathlib import Path
from typing import Any
from typing import Final
from typing import Self

from loguru import logger
from pydantic import Field
from pydantic import ValidationError
from pydantic import field_validator
from pydantic import model_validator

from app_manifest.errors import InvalidManifestValueError
from app_manifest.errors import ManifestLoadError
from app_manifest.primitives import AppDescription
from app_manifest.primitives import AppName
from app_manifest.primitives import AppPartName
from app_manifest.primitives import ChatMessagePath
from app_manifest.primitives import DisplayName
from app_manifest.primitives import EnvVarName
from app_manifest.primitives import ExcludeGlob
from app_manifest.primitives import IconPath
from app_manifest.primitives import KeybindingActionId
from app_manifest.primitives import KeybindingActionLabel
from app_manifest.primitives import LaunchParamName
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from app_manifest.primitives import MessageType
from app_manifest.primitives import PageTemplate
from app_manifest.primitives import PreviewName
from app_manifest.primitives import PriorityName
from app_manifest.primitives import ProgramName
from app_manifest.primitives import ReferenceNote
from app_manifest.primitives import ReferencePath
from app_manifest.primitives import SecretFileName
from app_manifest.primitives import describe_app_name_problem
from app_manifest.primitives import is_path_covered_by
from app_manifest.records import HIGHEST_PORT
from app_manifest.records import LOWEST_PORT
from app_manifest.records import record_path
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr

MANIFEST_FILENAME: Final[str] = "app.toml"

# The directory every app package sits in, which the reference location rules key on.
APPS_DIRECTORY_PARTS: Final[tuple[str, str]] = ("system", "apps")

DEFAULT_PRIORITY: Final[PriorityName] = PriorityName("user")

# The one launch path an app that declares none has, at its root; the shell synthesizes it, so a
# manifest never declares it but may name it as its default shortcut.
OPEN_LAUNCH_PATH_ID: Final[LaunchPathId] = LaunchPathId("open")

# The body fields the shell adds to every POST launch beside the params (the post-launch-paths plan,
# section 3.2): the requesting client, its desktop, and the path of the window the launch is aimed at.
# A manifest may declare neither a param nor a preset by these names.
RESERVED_LAUNCH_PARAM_NAMES: Final[frozenset[str]] = frozenset({"client_id", "desktop_id", "window_path"})

# The placeholders a preview table's command, args, and env values may carry
# (desktop-interface contracts.md): ``{port:<name>}`` for a declared port,
# ``{copy:<key>}`` for a declared copy, and the bare ``{host}``, ``{scratch}``, and
# ``{registry}``. ``open_path`` alone may carry ``{key}``. The isolated-instance
# script fills the port, copy, host, and scratch ones once it has allocated them,
# so it mirrors this pattern; the preview script fills the registry.
PREVIEW_PLACEHOLDER_PATTERN: Final[re.Pattern[str]] = re.compile(r"\{(?P<kind>[a-z_]+)(?::(?P<name>[a-z0-9_-]+))?\}")
PREVIEW_PORT_PLACEHOLDER_KIND: Final[str] = "port"
PREVIEW_COPY_PLACEHOLDER_KIND: Final[str] = "copy"
PREVIEW_BARE_PLACEHOLDER_KINDS: Final[frozenset[str]] = frozenset({"host", "scratch", "registry"})
PREVIEW_KEY_PLACEHOLDER: Final[str] = "{key}"
MAIN_PORT_NAME: Final[PreviewName] = PreviewName("main")
PREVIEW_DATA_COPY_KEY: Final[PreviewName] = PreviewName("data")
DEFAULT_PREVIEW_HEALTH_PATH: Final[str] = "/health"
DEFAULT_PREVIEW_OPEN_PATH: Final[str] = "/"

# What a ``[run]`` or ``[[services]]`` command, argument, or environment value may carry: the app's main port, a
# port its ``[[ports]]`` declares, and the loopback host. A program has no scratch space and no copies, so the
# preview table's other placeholders have no meaning there.
RUN_PORT_PLACEHOLDER: Final[str] = "{port:main}"
RUN_HOST_PLACEHOLDER: Final[str] = "{host}"
_RUN_HOST_PLACEHOLDER_KIND: Final[str] = "host"
# A program's command, its arguments, and its environment are written onto one line of a supervisord file.
_LINE_BREAKS: Final[tuple[str, ...]] = ("\n", "\r")
# supervisord's config parser cuts a line at a ";" or "#" that follows whitespace, inside quotes too.
_INLINE_COMMENT_START_PATTERN: Final[re.Pattern[str]] = re.compile(r"\s[;#]")
# A service's role names the program ``<app>-<role>``.
SERVICE_ROLE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# A declared port's name, which follows the app's name in the registry row of a port a browser reaches.
PORT_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# An app's version: three dot-separated numbers, with an optional pre-release after a hyphen.
APP_VERSION_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
# A template version: a release tag of the default workspace template.
TEMPLATE_VERSION_PATTERN: Final[re.Pattern[str]] = re.compile(r"^minds-v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")

# The key a manifest declares its shortcuts under: one table, or an array of them.
_DEFAULT_SHORTCUT_KEY: Final[str] = "default_shortcut"

# The error type pydantic gives a key that a model forbidding extra keys does not declare.
_UNKNOWN_KEY_ERROR_TYPE: Final[str] = "extra_forbidden"


class ManifestReadMode(LowerCaseStrEnum):
    """What ``load_manifest`` does with a key the manifest models do not declare, and with a ``[[references]]``
    or ``[wiring]`` table in the manifest of an app that has a record."""

    # Warns about the key and ignores it: for a reader, which has to read a manifest written
    # for a newer template than this workspace's (an app installed from someone else's repository).
    TOLERANT = auto()
    # Refuses the manifest: for a check of a manifest this workspace is authoring.
    STRICT = auto()


class ShortcutMode(LowerCaseStrEnum):
    """How a desktop shortcut behaves: focus the app's most recent window, or always open a new one."""

    FOCUS = auto()
    NEW = auto()


class LaunchPathMethod(UpperCaseStrEnum):
    """How the shell runs a launch path: opens a window at the path (GET), or posts to it and opens a window at the
    path the app answers (POST)."""

    GET = auto()
    POST = auto()


class PinStyle(LowerCaseStrEnum):
    """How a pinned entry may be drawn: the plain icon-and-title entry, or the avatar the shell ships."""

    PLAIN = auto()
    AVATAR = auto()


class LocationScope(LowerCaseStrEnum):
    """Whether a window's path and title are followed by every client, or kept by each client for itself."""

    LINKED = auto()
    INDEPENDENT = auto()


class EntryMode(LowerCaseStrEnum):
    """Where one client shows a pinned entry: in the taskbar, or floating above the windows."""

    BAR = auto()
    FLOATING = auto()


class TitleBarStyle(LowerCaseStrEnum):
    """The title bar the shell draws over an app's windows: the standard one, a compact one for a small panel
    that sits beside the work, or a preview frame's, in the frame's own pale warning colour."""

    STANDARD = auto()
    COMPACT = auto()
    PREVIEW = auto()


class WindowOpensAt(LowerCaseStrEnum):
    """Where the shell puts a window of the app that a client has not placed yet."""

    CASCADE = auto()
    BOTTOM_LEFT = auto()


class WindowSettings(FrozenModel):
    """The manifest's ``[window]`` table: how the shell draws the app's windows and what a person may do with them.
    Each key stands on its own, and the defaults are the standard window's."""

    title_bar: TitleBarStyle = Field(
        default=TitleBarStyle.STANDARD,
        description="The title bar over the app's windows: the standard one, a compact one (the icon and title at "
        "the left, the window controls, no rule under it) that also lets a window be smaller, or a preview frame's "
        "(the standard one in the frame's pale warning colour, with a dashed outline for the icon)",
    )
    can_maximize: bool = Field(
        default=True,
        description="Whether a person may maximize, snap, or make fullscreen the app's windows; they move and "
        "resize either way",
    )
    fits_content_height: bool = Field(
        default=False,
        description="Whether the app's pages set the height of their windows: a page that says how tall its content "
        "is (shell:content-height) has its window drawn so the page is that tall under the title bar, the window's "
        "bottom edge kept where it is, until a person sets the window's height (a resize, or a size picked from the "
        "size menu), which is kept until the page's content changes",
    )
    opens_at: WindowOpensAt = Field(
        default=WindowOpensAt.CASCADE,
        description="Where a window of the app first shows for a client that has not placed it: along the "
        "cascade, or in the backdrop's bottom-left corner",
    )
    open_width: int | None = Field(
        default=None,
        ge=1,
        strict=True,
        description="The width in CSS pixels a window of the app first shows at, at most the backdrop's; absent, "
        "the cascade's",
    )
    open_height: int | None = Field(
        default=None,
        ge=1,
        strict=True,
        description="The height in CSS pixels a window of the app first shows at, at most the backdrop's; absent, "
        "the cascade's",
    )


class Pin(FrozenModel):
    """An app's pinned taskbar entry (pinned-taskbar-entries plan section 3.1): one window of the app on every
    desktop, never closed, drawn in the bar or floating."""

    path: LaunchPathValue = Field(
        description="The home path: where the pinned window opens, a page safe to open any number of times"
    )
    style: PinStyle = Field(
        default=PinStyle.PLAIN, description="How the entry is drawn by a client that chose nothing"
    )
    scope: LocationScope = Field(
        default=LocationScope.LINKED,
        description="Whether the pinned window keeps a path per client",
    )
    default_mode: EntryMode = Field(
        default=EntryMode.BAR,
        description="Where a client that chose nothing shows the entry",
    )


class LaunchParam(FrozenModel):
    """One documented parameter of a launch path: a GET launch path's query parameter, a POST launch path's body field."""

    name: LaunchParamName = Field(description="The parameter's name")
    label: NonEmptyStr = Field(description="What the parameter is called in prose")
    required: bool = Field(default=False, description="Whether the launch path refuses a request without it")


class AppParams(FrozenModel):
    """The declared params of a launch path about an app (the multiplayer spec, section 9.2): the shell fills them
    with the name and the display name of the app whose window's "Chat about this app" button was pressed."""

    name: LaunchParamName = Field(description="The param that takes the app's registered name")
    display_name: LaunchParamName = Field(description="The param that takes the app's display name")

    @model_validator(mode="after")
    def _check_the_two_params_differ(self) -> Self:
        if self.name == self.display_name:
            raise InvalidManifestValueError(
                f"app_params names one param {str(self.name)!r} for both the name and the display name"
            )
        return self


class LaunchPath(FrozenModel):
    """A way of starting something the desktop offers (desktop-interface contracts.md section 2): a page path the
    shell opens a window at (GET), or a route the shell posts to for the path of the page to open (POST)."""

    id: LaunchPathId = Field(description="The id shortcuts and workspace-layout refer to")
    label: NonEmptyStr = Field(description="The launch path's user-facing label")
    path: LaunchPathValue = Field(description="The path under the app origin, without a query string")
    method: LaunchPathMethod = Field(
        default=LaunchPathMethod.GET,
        description="GET opens a window at the path with the params as its query; POST posts the params to the path "
        "and opens a window at the path the app answers (post-launch-paths plan section 3.1)",
    )
    params: tuple[LaunchParam, ...] = Field(
        default=(),
        description="The parameters a caller may supply (the query for a GET, the body for a POST), documented",
    )
    presets: dict[LaunchParamName, str] = Field(
        default_factory=dict,
        description="Fixed name-value pairs the shell sends with every launch of the path, beside the caller's params",
    )
    text_param: LaunchParamName | None = Field(
        default=None,
        description="The declared param the launcher fills with typed text; a launch path with one is a free-text "
        "row of the launcher (launcher-and-getting-started plan section 3.1), unless it declares app_params too, when "
        "it is the param an ask from a page of that app fills with the ask's text",
    )
    draft_param: LaunchParamName | None = Field(
        default=None,
        description="The declared param the shell fills with text to be drafted rather than sent: a free-text row of "
        "the launcher too, and what the avatar dialog's draft goes through (post-launch-paths plan section 3.1)",
    )
    mention_param: LaunchParamName | None = Field(
        default=None,
        description="The declared param the shell fills with a mention of a person (``@<handle> ``) when their tray "
        "entry is clicked (the multiplayer spec, section 7.5); never a launcher row",
    )
    app_params: AppParams | None = Field(
        default=None,
        description="The declared params the shell fills with the name and display name of the app whose window's "
        '"Chat about this app" button was pressed (the multiplayer spec, section 9.2), or that a page asked an agent '
        "about, the ask's text then going in text_param; never a launcher row",
    )

    @model_validator(mode="after")
    def _check_params_presets_and_text_params(self) -> Self:
        param_names = [str(param.name) for param in self.params]
        chosen_params = (
            ("text_param", self.text_param),
            ("draft_param", self.draft_param),
            ("mention_param", self.mention_param),
            (
                "app_params.name",
                None if self.app_params is None else self.app_params.name,
            ),
            (
                "app_params.display_name",
                None if self.app_params is None else self.app_params.display_name,
            ),
        )
        for field_name, chosen in chosen_params:
            if chosen is not None and chosen not in param_names:
                raise InvalidManifestValueError(
                    f"{field_name} {str(chosen)!r} is not one of the launch path's params {param_names}"
                )
        # An app_params path may also name a text_param: the param an ask about the app carries its text in.
        chosen_fields = (
            self.text_param if self.app_params is None else None,
            self.draft_param,
            self.mention_param,
            self.app_params,
        )
        if sum(chosen is not None for chosen in chosen_fields) > 1:
            raise InvalidManifestValueError(
                "a launch path declares at most one of text_param, draft_param, mention_param, and app_params, "
                "though app_params may come with a text_param"
            )
        if self.app_params is not None and self.text_param in (self.app_params.name, self.app_params.display_name):
            raise InvalidManifestValueError(
                f"text_param {str(self.text_param)!r} is also one of app_params; an ask's text needs its own param"
            )
        for preset_name in self.presets:
            if preset_name in param_names:
                raise InvalidManifestValueError(
                    f"preset {str(preset_name)!r} is also one of the launch path's params; a name is one or the other"
                )
        reserved = sorted(RESERVED_LAUNCH_PARAM_NAMES.intersection([*param_names, *map(str, self.presets)]))
        if reserved:
            raise InvalidManifestValueError(
                f"{reserved[0]!r} is reserved for the shell's launch envelope and cannot be a param or a preset"
            )
        return self


class MessageHandler(FrozenModel):
    """A message an app takes, and how the shell delivers it (desktop-interface contracts.md section 2): posted to a
    route under the app's origin (``path``), or as a page of the app the shell puts on screen (``show``)."""

    type: MessageType = Field(description="The message type the app handles")
    path: LaunchPathValue | None = Field(
        default=None,
        description="The route under the app origin the shell POSTs the message to",
    )
    show: PageTemplate | None = Field(
        default=None,
        description="The page of the app the shell shows for the message, built from its fields",
    )
    showing: tuple[PageTemplate, ...] = Field(
        default=(),
        description="The app's other pages, built the same way, that count as already showing it",
    )
    reload_when_raised: bool = Field(
        default=False,
        description="Whether a window the message raises at the ``show`` page itself (not at a ``showing`` page) has "
        "its page reloaded",
    )

    @model_validator(mode="after")
    def _check_one_delivery(self) -> Self:
        if (self.path is None) == (self.show is None):
            raise InvalidManifestValueError(
                f"message handler {str(self.type)!r} gives exactly one of 'path' (a route to post to) or 'show' "
                "(a page to show)"
            )
        if self.showing and self.show is None:
            raise InvalidManifestValueError(f"message handler {str(self.type)!r} gives 'showing' only beside 'show'")
        if self.reload_when_raised and self.show is None:
            raise InvalidManifestValueError(
                f"message handler {str(self.type)!r} gives 'reload_when_raised' only beside 'show'"
            )
        return self


class KeybindingAction(FrozenModel):
    """An action the keyboard can trigger in an app, and the chords that do so out of the box (desktop-interface
    contracts.md section 2). The chord spelling is the ``workspace_profile`` grammar, checked where chords are read."""

    id: KeybindingActionId = Field(description="The action id, stable across releases")
    label: KeybindingActionLabel = Field(description="What the action does, as the Keyboard shortcuts dialog shows it")
    default_chords: tuple[NonEmptyStr, ...] = Field(
        default=(), description="The canonical chords that trigger it by default; none leaves it unbound"
    )


class AppReference(FrozenModel):
    """An artifact outside the app's own directory that belongs to the app."""

    path: ReferencePath = Field(description="The literal repo-root-relative file or directory")
    note: ReferenceNote | None = Field(
        default=None,
        description="One line: why it belongs to the app and which surface it uses",
    )


class ScopeRules(FrozenModel):
    """What an app's footprint leaves out on top of the built-in exclusions."""

    exclude: tuple[ExcludeGlob, ...] = Field(
        default=(),
        description="gitignore-style globs no pass ever considers: relative to the repo root, or to the app's "
        "own directory for an app with a record",
    )


class WiringRules(FrozenModel):
    """The supervisord programs an app owns beyond its own and its ``<name>-<role>`` sidecars."""

    programs: tuple[ProgramName, ...] = Field(
        default=(),
        description="Program names whose [program:<name>] blocks belong to the app, such as a "
        "display server that exists only for it",
    )


class SecretDeclaration(FrozenModel):
    """One data/.secrets/<file>.env the app runs under (through with_secrets.py), so a
    published template can ask an adopter for exactly those variables."""

    file: SecretFileName = Field(description="The <file> of data/.secrets/<file>.env")
    variables: tuple[EnvVarName, ...] = Field(description="The variables the file must set; at least one")
    note: ReferenceNote | None = Field(
        default=None,
        description="One line for the adopter: what the value is and where to get it",
    )

    @model_validator(mode="after")
    def _check_variables(self) -> Self:
        if not self.variables:
            raise InvalidManifestValueError(f"secret {str(self.file)!r} must list at least one variable")
        if len(set(self.variables)) != len(self.variables):
            raise InvalidManifestValueError(f"secret {str(self.file)!r} lists a variable twice")
        return self


class ThemingMode(LowerCaseStrEnum):
    """How far an app takes part in workspace themes (the workspace-themes plan, section 7)."""

    # Built only from the shared components and the design tokens: every theme styles it.
    TOKENS = auto()
    # Also marks elements with a look of its own as declared parts, which a theme may style.
    PARTS = auto()
    # Shows content whose look is not the workspace's; only the window around it is themed.
    NONE = auto()
    # Has a look of its own, written on the design tokens with that look as their fallbacks, and loads the page kit; the
    # user turns its theming on and off from its window menu (docs/system/themeable-apps.md).
    OUTSIDE = auto()


class AppPart(FrozenModel):
    """An element of the app a theme may style, marked ``data-part="<app>.<name>"`` in its pages."""

    name: AppPartName = Field(description="The part's name within the app")
    description: NonEmptyStr = Field(description="One line: what the element is")

    @model_validator(mode="after")
    def _check_description_is_one_line(self) -> Self:
        if len(self.description.splitlines()) > 1:
            raise InvalidManifestValueError(f"theming part {str(self.name)!r} must be described in one line")
        return self


class AppTheming(FrozenModel):
    """The manifest's ``[theming]`` table."""

    mode: ThemingMode = Field(default=ThemingMode.TOKENS, description="How far the app takes part in themes")
    parts: tuple[AppPart, ...] = Field(default=(), description="The elements a theme may style, for mode parts")

    @model_validator(mode="after")
    def _check_parts_match_mode(self) -> Self:
        names = [part.name for part in self.parts]
        if len(set(names)) != len(names):
            raise InvalidManifestValueError(f"theming part names must be unique, got {names}")
        if self.parts and self.mode != ThemingMode.PARTS:
            raise InvalidManifestValueError(
                f'theming parts are declared only with mode = "parts", not {str(self.mode)!r}'
            )
        return self


class DefaultShortcut(FrozenModel):
    """One shortcut a new desktop is seeded with for this app."""

    launch: LaunchPathId = Field(description="A declared launch path id, or 'open' when the app declares none")
    mode: ShortcutMode = Field(description="focus or new")


def as_default_shortcut_list(value: object) -> object:
    """A ``default_shortcut`` value as the list it stands for: one table is a list of one; anything else is left for
    validation to judge."""
    return [value] if isinstance(value, dict) else value


def _preview_placeholders(text: str) -> list[tuple[str, str | None]]:
    return [(match.group("kind"), match.group("name")) for match in PREVIEW_PLACEHOLDER_PATTERN.finditer(text)]


class PreviewSpec(FrozenModel):
    """How a throwaway instance of the app boots for a preview: the manifest's ``[preview]`` table."""

    command: tuple[NonEmptyStr, ...] = Field(
        default=(), description="The launch argv; empty runs the app's program as its console script"
    )
    ports: tuple[PreviewName, ...] = Field(
        default=(MAIN_PORT_NAME,), description="The named free ports the instance is given; main is always one"
    )
    env: dict[str, str] = Field(
        default_factory=dict, description="Environment for the instance; values may carry placeholders"
    )
    args: tuple[str, ...] = Field(default=(), description="Arguments appended to the command; may carry placeholders")
    copies: dict[PreviewName, str] = Field(
        default_factory=dict, description="Repo-relative directories copied into the instance's scratch space, by key"
    )
    health_path: str = Field(default=DEFAULT_PREVIEW_HEALTH_PATH, description="The path probed for a 200 once booted")
    open_path: str = Field(default=DEFAULT_PREVIEW_OPEN_PATH, description="The path the preview window opens on")
    open_path_takes_key: bool = Field(default=False, description="Whether open_path carries {key}, an instance key")

    @model_validator(mode="after")
    def _check_placeholders_and_names(self) -> Self:
        if MAIN_PORT_NAME not in self.ports:
            raise InvalidManifestValueError(f"preview.ports must include {str(MAIN_PORT_NAME)!r}")
        if len(set(self.ports)) != len(self.ports):
            raise InvalidManifestValueError(f"preview.ports must be unique, got {list(self.ports)}")
        for key, source in self.copies.items():
            path = Path(source)
            if not source or path.is_absolute() or ".." in path.parts:
                raise InvalidManifestValueError(
                    f"preview.copies[{str(key)!r}] must be a repo-relative directory, got {source!r}"
                )
        for field_name, text in self._placeholder_bearing_texts():
            for kind, name in _preview_placeholders(text):
                self._check_placeholder(field_name, kind, name)
        if not self.health_path.startswith("/") or not self.open_path.startswith("/"):
            raise InvalidManifestValueError("preview.health_path and preview.open_path must start with '/'")
        if _preview_placeholders(self.health_path):
            raise InvalidManifestValueError("preview.health_path takes no placeholders")
        open_path_without_key = self.open_path.replace(PREVIEW_KEY_PLACEHOLDER, "")
        if _preview_placeholders(open_path_without_key):
            raise InvalidManifestValueError(f"preview.open_path may carry only {PREVIEW_KEY_PLACEHOLDER}")
        has_key = PREVIEW_KEY_PLACEHOLDER in self.open_path
        if has_key != self.open_path_takes_key:
            raise InvalidManifestValueError(
                f"preview.open_path carries {PREVIEW_KEY_PLACEHOLDER} exactly when open_path_takes_key is true"
            )
        return self

    def _placeholder_bearing_texts(self) -> list[tuple[str, str]]:
        texts = [("command", part) for part in self.command] + [("args", part) for part in self.args]
        texts.extend(("env", value) for value in self.env.values())
        return texts

    def _check_placeholder(self, field_name: str, kind: str, name: str | None) -> None:
        if kind == PREVIEW_PORT_PLACEHOLDER_KIND:
            if name is None or name not in self.ports:
                raise InvalidManifestValueError(
                    f"preview.{field_name} refers to port {name!r}, which preview.ports does not declare"
                )
        elif kind == PREVIEW_COPY_PLACEHOLDER_KIND:
            if name is None or name not in self.copies:
                raise InvalidManifestValueError(
                    f"preview.{field_name} refers to copy {name!r}, which preview.copies does not declare"
                )
        elif kind in PREVIEW_BARE_PLACEHOLDER_KINDS:
            if name is not None:
                raise InvalidManifestValueError(f"preview.{field_name}: {{{kind}}} takes no name, got {name!r}")
        else:
            raise InvalidManifestValueError(f"preview.{field_name} carries an unknown placeholder {{{kind}}}")


def scaffold_env_prefix(name: AppName) -> str:
    """The ``<PACKAGE_UPPER>`` prefix the build-app scaffold gives an app's env vars."""
    return name.replace("-", "_").upper()


def scaffold_preview_spec(name: AppName) -> PreviewSpec:
    """The preview table an app gets by saying nothing: the build-app scaffold's convention.

    The scaffold binds ``<PACKAGE_UPPER>_PORT`` and ``<PACKAGE_UPPER>_HOST`` and reads its
    store from ``<PACKAGE_UPPER>_DATA_DIR``, so a scaffolded app previews by construction
    over a scratch copy of its data.
    """
    prefix = scaffold_env_prefix(name)
    return PreviewSpec(
        env={
            f"{prefix}_PORT": f"{{{PREVIEW_PORT_PLACEHOLDER_KIND}:{MAIN_PORT_NAME}}}",
            f"{prefix}_HOST": "{host}",
            f"{prefix}_DATA_DIR": f"{{{PREVIEW_COPY_PLACEHOLDER_KIND}:{PREVIEW_DATA_COPY_KEY}}}",
        },
        copies={PREVIEW_DATA_COPY_KEY: f"data/.apps/{name}"},
    )


def _program_port_names(text: str) -> list[str]:
    """The port each ``{port:<name>}`` placeholder of a program's text names."""
    return [
        name
        for kind, name in _preview_placeholders(text)
        if kind == PREVIEW_PORT_PLACEHOLDER_KIND and name is not None
    ]


def _check_program_text(table: str, field_name: str, text: str) -> None:
    """Raises InvalidManifestValueError for a placeholder a program has no value for, or a line break. Whether
    a port a placeholder names is one the app declares is the manifest's to check, which holds the ports."""
    if any(line_break in text for line_break in _LINE_BREAKS):
        raise InvalidManifestValueError(f"{table}.{field_name} must be a single line, got {text!r}")
    for kind, name in _preview_placeholders(text):
        is_port = kind == PREVIEW_PORT_PLACEHOLDER_KIND and name is not None
        is_host = kind == _RUN_HOST_PLACEHOLDER_KIND and name is None
        if not (is_port or is_host):
            placeholder = f"{{{kind}}}" if name is None else f"{{{kind}:{name}}}"
            raise InvalidManifestValueError(
                f"{table}.{field_name} carries {placeholder}; a program takes only {RUN_PORT_PLACEHOLDER}, "
                f"{{port:<name>}} for a port the app declares, and {RUN_HOST_PLACEHOLDER}"
            )


def _check_program_command(table: str, command: str) -> None:
    """Raises InvalidManifestValueError for a command that is not one word: it is run as the program itself, never
    split, so one that carries its arguments names a program that does not exist."""
    _check_program_text(table, "command", command)
    if any(character.isspace() for character in command):
        raise InvalidManifestValueError(
            f"{table}.command must be one word, the program to run, got {command!r}; its arguments go in {table}.args"
        )


def _check_program_environment_value(table: str, name: str, value: str) -> None:
    """Raises InvalidManifestValueError for a value supervisord's environment line cannot carry: it wraps a value
    in one kind of quote, has no escape for the other, strips every quote from both ends of what it reads, and
    reads a ``;`` or ``#`` that follows whitespace as the start of a comment."""
    _check_program_text(table, "env", value)
    has_both_quotes = '"' in value and "'" in value
    if has_both_quotes or value.startswith(("'", '"')) or value.endswith(("'", '"')):
        raise InvalidManifestValueError(
            f"{table}.env.{name} cannot be carried in a program's environment: a value may hold one kind of "
            "quote, and not at either end"
        )
    if _INLINE_COMMENT_START_PATTERN.search(value):
        raise InvalidManifestValueError(
            f"{table}.env.{name} cannot be carried in a program's environment: supervisord reads a ';' or '#' "
            "that follows a space as the start of a comment"
        )


class RunSpec(FrozenModel):
    """How the app's main program starts: the manifest's ``[run]`` table.

    Absent, the app starts the scaffold's way: the console script named after the app, with
    ``<PACKAGE_UPPER>_PORT`` set to the app's port.
    """

    command: NonEmptyStr | None = Field(
        default=None,
        description="What runs: a script of a Python app's own project, or a command as given for an app with "
        "no project; absent, the app's name",
    )
    args: tuple[str, ...] = Field(default=(), description="Arguments appended to the command; may carry placeholders")
    env: dict[EnvVarName, str] = Field(
        default_factory=dict, description="Environment for the program; values may carry placeholders"
    )

    @model_validator(mode="after")
    def _check_texts(self) -> Self:
        if self.command is not None:
            _check_program_command("run", self.command)
        for argument in self.args:
            _check_program_text("run", "args", argument)
        for name, value in self.env.items():
            _check_program_environment_value("run", name, value)
        return self


class ServiceSpec(FrozenModel):
    """A background program the app owns: one entry of the manifest's ``[[services]]``, run as ``<app>-<role>``."""

    role: str = Field(description="What the service is for, in one lowercase word or a few joined by hyphens")
    command: NonEmptyStr = Field(
        description="What runs: a script of a Python app's own project, or a command as given"
    )
    args: tuple[str, ...] = Field(default=(), description="Arguments appended to the command; may carry placeholders")
    env: dict[EnvVarName, str] = Field(
        default_factory=dict, description="Environment for the program; values may carry placeholders"
    )

    @model_validator(mode="after")
    def _check_role_and_texts(self) -> Self:
        if not SERVICE_ROLE_PATTERN.fullmatch(self.role):
            raise InvalidManifestValueError(
                f"invalid service role {self.role!r}: lowercase letters and digits, joined by single hyphens"
            )
        _check_program_command("services", self.command)
        for argument in self.args:
            _check_program_text("services", "args", argument)
        for name, value in self.env.items():
            _check_program_environment_value("services", name, value)
        return self


def port_row_name(name: str, port_name: str) -> str:
    """The name a port a browser reaches is registered under: the app's, then the port's."""
    return f"{name}-{port_name}"


class PortSpec(FrozenModel):
    """A port the app listens on beside its main one: one entry of the manifest's ``[[ports]]``.

    The workspace gives the port of an app with a record its number, keeps it in the record, and passes it to
    the app's programs as ``{port:<name>}``. An app with no record (a built-in app) states the ``number`` it
    holds instead, so that no other app is given it; for such an app that may be its main port, when its own
    code registers the port and no program file names it.
    """

    name: str = Field(description="What the port is for, in one lowercase word or a few joined by hyphens")
    browser: bool = Field(
        default=False,
        description="Whether a browser reaches the port, in which case the app's main program registers it with "
        "the workspace as <app name>-<port name>",
    )
    number: int | None = Field(
        default=None,
        ge=LOWEST_PORT,
        le=HIGHEST_PORT,
        description="The fixed port number, for an app with no record; absent, the workspace allocates one",
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not PORT_NAME_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(
                f"invalid port name {value!r}: lowercase letters and digits, joined by single hyphens"
            )
        if value == MAIN_PORT_NAME:
            raise InvalidManifestValueError(
                f"the port {str(MAIN_PORT_NAME)!r} is the app's own and is not declared: [[ports]] names the others"
            )
        return value


class PermissionNote(FrozenModel):
    """A latchkey permission an adopter will probably need to grant: guidance written when the app is published."""

    scope: NonEmptyStr = Field(description="The latchkey scope, such as slack-api")
    permission: NonEmptyStr = Field(description="The permission within the scope, such as slack-read-all")
    note: str = Field(default="", description="One line saying what the app uses it for")


class LlmNote(FrozenModel):
    """That the app calls a model, and how: guidance written when the app is published."""

    method: NonEmptyStr = Field(
        description="'keyed' for an API key through the workspace's proxy, 'keyless' for a subscription-backed CLI"
    )
    note: str = Field(default="", description="One line saying what the app uses the model for")


class EnvironmentNote(FrozenModel):
    """The system packages and global tools the app needs beyond its own project: written when the app is
    published. Environment units are not listed: the files under the app's ``env.d/`` are the list."""

    apt: tuple[NonEmptyStr, ...] = Field(default=(), description="apt packages, by name")
    npm_global: dict[str, str] = Field(default_factory=dict, description="Global npm packages, name to version")
    uv_tools: dict[str, str] = Field(default_factory=dict, description="uv tools, name to version")
    cargo_crates: dict[str, str] = Field(default_factory=dict, description="cargo crates, name to version")
    cargo_default_toolchain: NonEmptyStr | None = Field(
        default=None, description="The rustup default toolchain the crates need"
    )


class AppDependency(FrozenModel):
    """Another app this app expects to find in the workspace. Advisory: nothing installs it."""

    name: AppName = Field(description="The other app's name")
    repo_url: NonEmptyStr | None = Field(
        default=None, description="The other app's published repository, when it has one"
    )


class AdaptationNote(FrozenModel):
    """Something an adopter must decide or rewire before the app fits their workspace."""

    summary: NonEmptyStr = Field(description="What does not carry over as it is")
    resolution: str = Field(default="", description="What to ask or change")


class PublishRules(FrozenModel):
    """What the app leaves out of the snapshot it publishes."""

    exclude: tuple[NonEmptyStr, ...] = Field(
        default=(),
        description="gitignore-style globs, relative to the app's directory, left out of the published snapshot",
    )

    @field_validator("exclude")
    @classmethod
    def _check_exclude(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for glob in value:
            if glob.startswith(("/", "!")) or "\\" in glob or ".." in glob.split("/"):
                raise InvalidManifestValueError(
                    f"invalid publish exclude {glob!r}: a glob relative to the app's directory, with no leading "
                    "'/' or '!', no backslash, and no '..' segment"
                )
        return value


class AppManifest(FrozenModel):
    """An app's static declarations, read from its app.toml (desktop-interface contracts.md section 2)."""

    name: AppName = Field(description="The registered app name")
    display_name: DisplayName = Field(description="What users see")
    description: AppDescription | None = Field(
        default=None,
        description="One line saying what the app is for, shown wherever the app is described to an agent",
    )
    api_schema_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin that answers an OpenAPI document describing its HTTP API; "
        "absent when the app describes none",
    )
    icon: IconPath | None = Field(
        default=None, description="The icon file, relative to the manifest; required unless internal"
    )
    critical: bool = Field(
        default=False,
        description="No Quit verb; never stopped or parked by the shell; snapshot-and-rollback target in the "
        "update apply",
    )
    stop_when_no_windows: bool = Field(
        default=False,
        description="Whether the shell may stop the app's program once no window on any desktop shows it "
        "(docs/system/specs/stop-when-no-windows.md); a critical app never is",
    )
    uses_microphone: bool = Field(
        default=False,
        description="Whether the app's pages listen to the microphone; the shell delegates it to the frames of "
        "an app that declares this, and to no other",
    )
    priority: PriorityName = Field(default=DEFAULT_PRIORITY, description="The memory-shedding band name")
    program: ProgramName = Field(description="The supervisord program that runs the app (defaults to the name)")
    internal: bool = Field(default=False, description="Hidden from every open surface")
    system: bool = Field(
        default=False,
        description="Part of the workspace itself rather than an app built on it: the minds Share tab lists it under "
        "its System group instead of offering it up front",
    )
    default_shortcuts: tuple[DefaultShortcut, ...] = Field(
        default=(),
        validation_alias=_DEFAULT_SHORTCUT_KEY,
        description="The shortcuts a new desktop is seeded with, in order: the ``default_shortcut`` table, or an "
        "array of them; none declared leaves the choice to the shell",
    )
    seeds_shortcuts: bool = Field(
        default=True,
        description="Whether a desktop is given the app's shortcuts by itself; false keeps them off every desktop "
        "until the user adds one from the launcher, which lists the app either way",
    )
    launch_paths: tuple[LaunchPath, ...] = Field(
        default=(),
        description="The paths the desktop interface opens windows at, with their labels and params",
    )
    launcher_rank: int | None = Field(
        default=None,
        ge=1,
        description="The app's place among the launcher's leading tiles (lower first); "
        "an app without one follows every ranked app",
    )
    pin: Pin | None = Field(default=None, description="The app's pinned taskbar entry, when it declares one")
    window: WindowSettings = Field(
        default_factory=WindowSettings,
        description="How the shell draws the app's windows and what a person may do with them",
    )
    window_closed_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin the shell posts to when a window of the app closes; "
        "an app whose resources live as long as their windows sweeps on it",
    )
    suggestion_settings_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin that reads (GET) and changes (PUT) the workspace's "
        "suggestion switches, for the app that holds them; the shell's workspace routes pass a client's read "
        "and write there",
    )
    cloud_connections_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin that reads (GET) and changes (PUT) whether the workspace's "
        "agents load their provider accounts' cloud connections, for the app that holds that setting; the "
        "shell's workspace routes pass the owner's read and write there",
    )
    chat_message_path: ChatMessagePath | None = Field(
        default=None,
        description="The path under the app's origin that takes (POST) a message for one of the workspace's "
        "chats, with the placeholder {chat_id} for the chat, for the app that holds the chats; the shell's "
        "workspace route passes the owner's message there",
    )
    first_run_provider_step_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin that answers (GET) whether the workspace still owes its "
        "owner the first run's provider page, for the app that serves that page; the shell asks there as it "
        "serves its own page, and covers the desktop with the app's page from the start while it is owed",
    )
    message_handlers: tuple[MessageHandler, ...] = Field(
        default=(),
        description="The messages the app takes, each posted by the shell to a route under the app's origin",
    )
    keybindings: tuple[KeybindingAction, ...] = Field(
        default=(),
        description="The actions a person may re-bind in the Keyboard shortcuts dialog, in display order",
    )
    references: tuple[AppReference, ...] = Field(
        default=(),
        description="The artifacts outside the app's directory that belong to it",
    )
    scope: ScopeRules = Field(default_factory=ScopeRules, description="The app's own exclusions from its footprint")
    wiring: WiringRules = Field(default_factory=WiringRules, description="The extra supervisord programs the app owns")
    secrets: tuple[SecretDeclaration, ...] = Field(
        default=(),
        description="The secret files the app runs under, for publish-template to aggregate",
    )
    preview: PreviewSpec = Field(
        description="How a throwaway instance boots for a preview (the scaffold convention by default)"
    )
    theming: AppTheming = Field(
        default_factory=AppTheming,
        description="How far the app takes part in workspace themes",
    )
    version: str | None = Field(
        default=None, description="The app's semantic version; absent until the app is first published"
    )
    verified_template: str | None = Field(
        default=None,
        description="The template version the publisher's workspace ran when this version was published: guidance "
        "for an adopter, never a requirement",
    )
    run: RunSpec | None = Field(
        default=None, description="How the app's main program starts (the scaffold convention when absent)"
    )
    services: tuple[ServiceSpec, ...] = Field(
        default=(), description="The background programs the app owns, each run as <name>-<role>"
    )
    ports: tuple[PortSpec, ...] = Field(
        default=(), description="The ports the app listens on beside its main one, each reached as {port:<name>}"
    )
    permissions: tuple[PermissionNote, ...] = Field(
        default=(), description="The latchkey permissions an adopter will probably need to grant"
    )
    llm: LlmNote | None = Field(default=None, description="Present when the app calls a model, and how")
    environment: EnvironmentNote = Field(
        default_factory=EnvironmentNote, description="The system packages and global tools the app needs"
    )
    dependencies: tuple[AppDependency, ...] = Field(
        default=(), description="The other apps this app expects to find in the workspace"
    )
    adaptation: tuple[AdaptationNote, ...] = Field(default=(), description="What an adopter must decide or rewire")
    publish: PublishRules = Field(
        default_factory=PublishRules, description="What the app leaves out of the snapshot it publishes"
    )

    @model_validator(mode="before")
    @classmethod
    def _default_program_to_name(cls, data: Any) -> Any:
        if isinstance(data, dict) and "program" not in data and "name" in data:
            return {**data, "program": data["name"]}
        return data

    @model_validator(mode="before")
    @classmethod
    def _default_preview_to_scaffold_convention(cls, data: Any) -> Any:
        if isinstance(data, dict) and "preview" not in data and isinstance(data.get("name"), str):
            try:
                name = AppName(data["name"])
            except InvalidManifestValueError:
                return data
            return {**data, "preview": scaffold_preview_spec(name)}
        return data

    @field_validator("default_shortcuts", mode="before")
    @classmethod
    def _read_one_default_shortcut_as_a_list(cls, value: object) -> object:
        listed = as_default_shortcut_list(value)
        if isinstance(listed, list) and not listed:
            raise InvalidManifestValueError("default_shortcut, when declared, names at least one shortcut")
        return listed

    @model_validator(mode="after")
    def _check_cross_field_rules(self) -> Self:
        if self.icon is None and not self.internal:
            raise InvalidManifestValueError("icon is required unless internal = true")
        if self.critical and self.stop_when_no_windows:
            raise InvalidManifestValueError("a critical app cannot declare stop_when_no_windows = true")
        if self.api_schema_path is not None and self.description is None:
            raise InvalidManifestValueError(
                "an app that declares api_schema_path also declares description: the API document carries it"
            )
        reference_paths = [reference.path for reference in self.references]
        if len(set(reference_paths)) != len(reference_paths):
            raise InvalidManifestValueError(f"reference paths must be unique, got {reference_paths}")
        wiring_programs = list(self.wiring.programs)
        if len(set(wiring_programs)) != len(wiring_programs):
            raise InvalidManifestValueError(f"wiring programs must be unique, got {wiring_programs}")
        if self.program in wiring_programs:
            raise InvalidManifestValueError(
                f"wiring programs must not repeat the app's own program {str(self.program)!r}"
            )
        service_roles = [service.role for service in self.services]
        if len(set(service_roles)) != len(service_roles):
            raise InvalidManifestValueError(f"service roles must be unique, got {service_roles}")
        self._check_ports(service_roles)
        if self.version is not None and not APP_VERSION_PATTERN.fullmatch(self.version):
            raise InvalidManifestValueError(f"invalid version {self.version!r}: expected a semantic version, 1.2.3")
        if self.verified_template is not None and not TEMPLATE_VERSION_PATTERN.fullmatch(self.verified_template):
            raise InvalidManifestValueError(
                f"invalid verified_template {self.verified_template!r}: expected a template release, minds-v1.2.3"
            )
        dependency_names = [dependency.name for dependency in self.dependencies]
        if len(set(dependency_names)) != len(dependency_names):
            raise InvalidManifestValueError(f"dependency names must be unique, got {dependency_names}")
        message_types = [handler.type for handler in self.message_handlers]
        if len(set(message_types)) != len(message_types):
            raise InvalidManifestValueError(f"message handler types must be unique, got {message_types}")
        keybinding_ids = [action.id for action in self.keybindings]
        if len(set(keybinding_ids)) != len(keybinding_ids):
            raise InvalidManifestValueError(f"keybinding action ids must be unique, got {keybinding_ids}")
        launch_path_ids = [launch_path.id for launch_path in self.launch_paths]
        if len(set(launch_path_ids)) != len(launch_path_ids):
            raise InvalidManifestValueError(f"launch path ids must be unique, got {launch_path_ids}")
        if OPEN_LAUNCH_PATH_ID in launch_path_ids:
            raise InvalidManifestValueError(
                f"launch path id {str(OPEN_LAUNCH_PATH_ID)!r} is reserved for the synthesized root launch path"
            )
        secret_files = [secret.file for secret in self.secrets]
        if len(set(secret_files)) != len(secret_files):
            raise InvalidManifestValueError(f"secret files must be unique, got {secret_files}")
        allowed_launch_ids = set(launch_path_ids) if launch_path_ids else {OPEN_LAUNCH_PATH_ID}
        for shortcut in self.default_shortcuts:
            if shortcut.launch not in allowed_launch_ids:
                raise InvalidManifestValueError(
                    f"default_shortcut.launch {shortcut.launch!r} is not one of {sorted(allowed_launch_ids)}"
                )
        shortcut_launch_ids = [shortcut.launch for shortcut in self.default_shortcuts]
        if len(set(shortcut_launch_ids)) != len(shortcut_launch_ids):
            raise InvalidManifestValueError(f"default_shortcut launches must be unique, got {shortcut_launch_ids}")
        return self

    def _check_ports(self, service_roles: Sequence[str]) -> None:
        """Raises InvalidManifestValueError for two ports of one name, a port named as a service is (both follow
        the app's name, one in a registry row and one in a program), a port a browser reaches whose registry row
        would have a name the registry refuses, and a program that names a port the app does not declare."""
        port_names = [port.name for port in self.ports]
        if len(set(port_names)) != len(port_names):
            raise InvalidManifestValueError(f"port names must be unique, got {port_names}")
        shared_names = sorted(set(port_names) & set(service_roles))
        if shared_names:
            raise InvalidManifestValueError(f"a port may not have the name of a service role, got {shared_names}")
        for row_name in (port_row_name(self.name, port.name) for port in self.ports if port.browser):
            # The app's main program registers the row before it starts the app, so a name the registry refuses
            # would keep the app from starting.
            row_name_problem = describe_app_name_problem(row_name)
            if row_name_problem is not None:
                raise InvalidManifestValueError(
                    f"a port a browser reaches is registered as {row_name!r}, the app's name and then the "
                    f"port's, which the registry refuses: {row_name_problem}"
                )
        known_names = {str(MAIN_PORT_NAME), *port_names}
        program_texts: list[tuple[str, str]] = []
        if self.run is not None:
            program_texts.extend(("run", text) for text in (*self.run.args, *self.run.env.values()))
        for service in self.services:
            program_texts.extend(("services", text) for text in (*service.args, *service.env.values()))
        for table, text in program_texts:
            undeclared = sorted(set(_program_port_names(text)) - known_names)
            if undeclared:
                raise InvalidManifestValueError(
                    f"{table} refers to the port {undeclared[0]!r}, which [[ports]] does not declare"
                )


def _dotted_location(location: Sequence[int | str]) -> str:
    return ".".join(str(part) for part in location)


def describe_validation_error(error: ValidationError) -> str:
    """One line naming the first failing field and why, for logs and CLI output."""
    first = error.errors()[0]
    location = _dotted_location(first["loc"]) or "<root>"
    return f"field {location!r}: {first['msg']}"


def repo_root_for_manifest(manifest_path: Path) -> Path | None:
    """The repo root a manifest at ``system/apps/<package>/app.toml`` sits in, or None off that layout."""
    resolved = manifest_path.resolve()
    if len(resolved.parents) < 4:
        return None
    system_directory_name, apps_directory_name = APPS_DIRECTORY_PARTS
    if resolved.parents[1].name != apps_directory_name:
        return None
    if resolved.parents[2].name != system_directory_name:
        return None
    return resolved.parents[3]


def app_package_directory(repo_root: Path, manifest_path: Path) -> str | None:
    """The manifest's own app directory as a repo-relative path with a trailing slash, when it is inside the root."""
    app_directory = manifest_path.resolve().parent
    if not app_directory.is_relative_to(repo_root):
        return None
    return f"{app_directory.relative_to(repo_root).as_posix()}/"


def is_inside_an_app_directory(repo_root: Path, reference_path: ReferencePath) -> bool:
    """Whether a reference reaches into some app package under system/apps/."""
    parts = reference_path.split("/")
    # A file that sits directly in system/apps/ (its README) is not an app; only a
    # reference into an app's directory is.
    return (
        tuple(parts[:2]) == APPS_DIRECTORY_PARTS
        and len(parts) > 2
        and repo_root.joinpath(*APPS_DIRECTORY_PARTS, parts[2]).is_dir()
    )


def find_symlinked_component(repo_root: Path, reference_path: ReferencePath) -> str | None:
    """The first component of a reference that is itself a symlink, or None when none is.

    Git reports a changed file under the real directory and never under a symlink to it
    (``.claude/skills`` is a tracked symlink to ``.agents/skills``), so a reference that
    goes through one covers nothing at all.
    """
    walked = repo_root
    for segment in reference_path.split("/"):
        walked = walked / segment
        if walked.is_symlink():
            return walked.relative_to(repo_root).as_posix()
    return None


def _check_references_against_repo_root(path: Path, manifest: AppManifest, repo_root: Path) -> None:
    """Raises ManifestLoadError when a reference sits where it may not, or names nothing that exists."""
    own_app_directory = app_package_directory(repo_root, path)
    for reference in manifest.references:
        if own_app_directory is not None and is_path_covered_by(own_app_directory, reference.path):
            raise ManifestLoadError(
                f"manifest {path} is invalid: reference {str(reference.path)!r} is inside the app's "
                f"own directory {own_app_directory!r}, which is already implicit"
            )
        if is_inside_an_app_directory(repo_root, reference.path):
            raise ManifestLoadError(
                f"manifest {path} is invalid: reference {str(reference.path)!r} names another app's "
                "directory; an app-to-app dependency belongs in pyproject.toml, where it is already "
                "derivable"
            )
        if not (repo_root / reference.path).exists():
            raise ManifestLoadError(
                f"manifest {path} references {str(reference.path)!r}, which does not exist under {repo_root}"
            )
        symlinked_component = find_symlinked_component(repo_root, reference.path)
        if symlinked_component is not None:
            raise ManifestLoadError(
                f"manifest {path} references {str(reference.path)!r}, which goes through the symlink "
                f"{symlinked_component!r}; git never reports a changed file through a symlink, so the "
                "reference would cover nothing -- name the real path instead"
            )


def _without_key(node: Any, location: Sequence[int | str]) -> Any:
    """``node`` without the key ``location`` leads to, through table keys and array indices."""
    head, *rest = location
    if not rest:
        return {key: value for key, value in node.items() if key != head}
    if isinstance(node, list):
        return [_without_key(item, rest) if index == head else item for index, item in enumerate(node)]
    return {**node, head: _without_key(node[head], rest)}


def _without_unknown_keys(data: dict[str, Any], locations: Sequence[Sequence[int | str]]) -> dict[str, Any]:
    stripped = dict(data)
    # A location follows the shape the models validate, in which one shortcut table is already a list of one.
    if _DEFAULT_SHORTCUT_KEY in stripped:
        stripped[_DEFAULT_SHORTCUT_KEY] = as_default_shortcut_list(stripped[_DEFAULT_SHORTCUT_KEY])
    for location in locations:
        stripped = _without_key(stripped, location)
    return stripped


def _validate_manifest_data(path: Path, data: dict[str, Any], mode: ManifestReadMode) -> AppManifest:
    try:
        return AppManifest.model_validate(data)
    except ValidationError as e:
        unknown_key_locations = (
            [details["loc"] for details in e.errors() if details["type"] == _UNKNOWN_KEY_ERROR_TYPE]
            if mode == ManifestReadMode.TOLERANT
            else []
        )
        if not unknown_key_locations:
            raise ManifestLoadError(f"manifest {path} is invalid: {describe_validation_error(e)}") from e
    for location in unknown_key_locations:
        logger.warning("Ignoring the unknown key {!r} in manifest {}", _dotted_location(location), path)
    # The models still forbid unknown keys here, so the only keys ignored are the ones just warned about.
    return _validate_manifest_data(path, _without_unknown_keys(data, unknown_key_locations), ManifestReadMode.STRICT)


def check_declares_no_record_tables(path: Path, manifest: AppManifest) -> None:
    """Raises ManifestLoadError for a manifest that carries ``[[references]]`` or ``[wiring]``, which an app
    with a record does not declare: what else uses the app is listed in its record, and its background
    programs are ``[[services]]``."""
    if manifest.references or manifest.wiring.programs:
        raise ManifestLoadError(
            f"manifest {path} is invalid: an app with a record declares no [[references]] and no [wiring]; "
            "what else uses the app is listed in its record, and its background programs are [[services]]"
        )


def check_fixes_no_port_number(path: Path, manifest: AppManifest) -> None:
    """Raises ManifestLoadError for a manifest that gives a port a ``number``, which an app with a record does
    not: the workspace allocates its ports, so that the app can be installed where that number is taken."""
    fixed_names = [port.name for port in manifest.ports if port.number is not None]
    if fixed_names:
        raise ManifestLoadError(
            f"manifest {path} is invalid: an app with a record gives no port a number, got one for {fixed_names}; "
            "the workspace allocates each port and passes it to the app's programs as {port:<name>}"
        )


def load_manifest(
    path: Path, *, repo_root: Path | None = None, mode: ManifestReadMode = ManifestReadMode.TOLERANT
) -> AppManifest:
    """Read and validate an app.toml, also checking that the icon it names exists beside it.

    A key the models do not declare, at any depth, is logged as a warning and ignored in the
    tolerant mode, and fails the load in the strict one.

    The reference rules that need the manifest's place in the tree (every reference exists, and
    none names this app's own directory or another app's) are checked against ``repo_root`` when
    it is given, and otherwise against the root derived from a manifest that sits at
    ``system/apps/<package>/app.toml``. A manifest anywhere else (a temp directory in a test)
    with no explicit root skips those checks; the value rules still apply.

    An app with a record under that root keeps what uses it in the record, so its manifest's
    ``[[references]]`` and ``[wiring]`` are not read: the tolerant mode loads them without those
    checks, and the strict mode refuses a manifest that still carries either. Its ports are
    allocated by the workspace, so the strict mode also refuses a port with a ``number``, which
    the tolerant mode leaves unused. Every other rule holds in both modes.
    """
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ManifestLoadError(f"cannot read manifest {path}: {e}") from e
    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as e:
        raise ManifestLoadError(f"manifest {path} is not valid TOML: {e}") from e
    manifest = _validate_manifest_data(path, data, mode)
    if manifest.icon is not None and not (path.parent / manifest.icon).is_file():
        raise ManifestLoadError(f"manifest {path} names icon {str(manifest.icon)!r}, which does not exist beside it")
    resolved_repo_root = repo_root.resolve() if repo_root is not None else repo_root_for_manifest(path)
    if resolved_repo_root is None:
        return manifest
    if not record_path(resolved_repo_root, manifest.name).is_file():
        _check_references_against_repo_root(path, manifest, resolved_repo_root)
        return manifest
    # An app with a record lists what else uses it in the record, and names its programs as services. Tables
    # its manifest still carries are not read, so an installed app's is not held to this workspace's tree; the
    # authoring check refuses them, since a workspace that still writes them means something else by them.
    if mode is ManifestReadMode.STRICT:
        check_declares_no_record_tables(path, manifest)
        check_fixes_no_port_number(path, manifest)
    return manifest


def manifest_icon_path(manifest_path: Path, manifest: AppManifest) -> Path | None:
    """The icon file a manifest names, resolved against the manifest's own directory."""
    if manifest.icon is None:
        return None
    return manifest_path.parent / manifest.icon
