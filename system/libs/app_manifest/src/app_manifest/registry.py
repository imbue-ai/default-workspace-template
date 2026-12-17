import threading
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Final

from app_registration import forward_port
from disk_headroom.full import is_disk_full_error
from loguru import logger
from pydantic import AliasChoices
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError
from pydantic import field_validator

from app_manifest.errors import AppRegistrationError
from app_manifest.errors import RegistryReadError
from app_manifest.manifest import AppParams
from app_manifest.manifest import DEFAULT_PRIORITY
from app_manifest.manifest import DefaultShortcut
from app_manifest.manifest import KeybindingAction
from app_manifest.manifest import LaunchPathMethod
from app_manifest.manifest import MessageHandler
from app_manifest.manifest import Pin
from app_manifest.manifest import ThemingMode
from app_manifest.manifest import WindowSettings
from app_manifest.manifest import as_default_shortcut_list
from app_manifest.manifest import describe_validation_error
from app_manifest.primitives import AppDescription
from app_manifest.primitives import AppName
from app_manifest.primitives import AppUrl
from app_manifest.primitives import ChatMessagePath
from app_manifest.primitives import DisplayName
from app_manifest.primitives import LaunchParamName
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from app_manifest.primitives import PriorityName
from app_manifest.registry_location import registry_path
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr

# The browser-side app contract module (desktop-interface contracts.md section 7), where the
# shell's frontend build writes it, relative to the repo root. The shell serves it at
# ``APP_CONTRACT_ROUTE``, and every app serves it from its own origin too, fetched from the shell
# by the app SDK's ``register_shell_module_routes``: a module import is a fetch without cookies,
# which the desktop client's forwarder and the share gateway refuse across origins.
SHELL_APP_CONTRACT_PATH: Final[Path] = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static/app_contract.js"
)
APP_CONTRACT_ROUTE: Final[str] = "/_static/app_contract.js"
# The element context menu module (the element-reference-menu plan, section 9), built beside the
# contract and served by every app the same way, at ``CONTEXT_MENU_ROUTE``.
SHELL_CONTEXT_MENU_PATH: Final[Path] = Path(
    "system/apps/system_interface/imbue/system_interface/static/_static/context_menu.js"
)
CONTEXT_MENU_ROUTE: Final[str] = "/_static/context_menu.js"
# Every shell module an app's pages import.
SHELL_MODULE_PATHS: Final[tuple[Path, ...]] = (
    SHELL_APP_CONTRACT_PATH,
    SHELL_CONTEXT_MENU_PATH,
)
# The page kit (docs/system/themeable-apps.md), built beside the modules and served the same way.
SHELL_PAGE_KIT_PATHS: Final[tuple[Path, ...]] = (
    SHELL_APP_CONTRACT_PATH.parent / "workspace_theme.js",
    SHELL_APP_CONTRACT_PATH.parent / "workspace_theme.css",
)
# Every file the shell builds for apps to serve: the modules and the page kit.
SHELL_STATIC_FILE_PATHS: Final[tuple[Path, ...]] = (*SHELL_MODULE_PATHS, *SHELL_PAGE_KIT_PATHS)

# Registration is one local file write; past this it is suspicious.
REGISTRATION_SLOW_SECONDS: Final[float] = 2.0
# How long a registration the full disk refused waits before its first retry, and the most it waits between two.
REGISTRATION_RETRY_FIRST_SECONDS: Final[float] = 2.0
REGISTRATION_RETRY_MAX_SECONDS: Final[float] = 30.0


class RegistryLaunchPath(FrozenModel):
    """A launch path as copied onto a registry row: the id, the label, the path and its method, the names of its
    params, its presets, and which param takes typed or drafted text, or a mention. A row an older release wrote
    lacks the method, the presets, the draft param, and the mention param, and reads as the GET launch path it
    was."""

    id: LaunchPathId = Field(description="The declared launch path id")
    label: NonEmptyStr = Field(description="The launch path's user-facing label")
    path: LaunchPathValue = Field(description="The path under the app origin")
    method: LaunchPathMethod = Field(
        default=LaunchPathMethod.GET,
        description="GET opens at the path; POST posts to it for the path to open",
    )
    params: tuple[LaunchParamName, ...] = Field(
        default=(),
        description="The names of the params a caller may supply, in manifest order",
    )
    presets: dict[LaunchParamName, str] = Field(
        default_factory=dict,
        description="The fixed name-value pairs sent with every launch of the path",
    )
    text_param: LaunchParamName | None = Field(
        default=None,
        description="The param the launcher fills with typed text, or, on a path with app_params, the one an ask "
        "about the app fills with its text; absent means the path takes none",
    )
    draft_param: LaunchParamName | None = Field(
        default=None,
        description="The param the shell fills with text to be drafted; absent means the path takes none",
    )
    mention_param: LaunchParamName | None = Field(
        default=None,
        description="The param the shell fills with a mention of a clicked person; absent means the path takes none",
    )
    app_params: AppParams | None = Field(
        default=None,
        description="The params the shell fills with an app's name and display name when its window's \"Chat about "
        'this app" button is pressed, or when a page of it asks an agent; absent means the path is about no app',
    )


class RegistryRow(FrozenModel):
    """One ``[[apps]]`` row of data/.state/apps.toml, with the defaults absent keys read as (contracts.md section 3).

    Unknown keys, on the row and in its ``window`` table, are ignored rather than rejected: the registry
    outlives any one release of the reader, and a key a newer registration script added must not hide an
    app from an older shell.
    """

    model_config = ConfigDict(frozen=True, extra="ignore", arbitrary_types_allowed=False)

    name: AppName = Field(description="The registered app name")
    url: AppUrl = Field(description="Where the app is reachable from inside the workspace")
    label: str = Field(default="", description="The unguessable origin label; never an identifier")
    icon: str | None = Field(default=None, description="The registered SVG markup, verbatim")
    internal: bool = Field(default=False, description="Hidden from every open surface")
    system: bool = Field(
        default=False,
        description="Part of the workspace itself rather than an app built on it: the minds Share tab lists it under "
        "its System group instead of offering it up front",
    )
    program: str | None = Field(
        default=None,
        description="The supervisord program that runs the app, when supervised",
    )
    display_name: DisplayName | None = Field(default=None, description="What users see; absent on manifest-less rows")
    description: AppDescription | None = Field(
        default=None,
        description="One line saying what the app is for, when its manifest declares one",
    )
    api_schema_path: LaunchPathValue | None = Field(
        default=None,
        description="The path under the app's origin answering its OpenAPI document, when it declares one",
    )
    critical: bool = Field(
        default=False,
        description="No Quit verb; never stopped or parked by the shell; snapshot-and-rollback target in the "
        "update apply",
    )
    stop_when_no_windows: bool = Field(
        default=False,
        description="Whether the shell may stop the app's program once no window shows it",
    )
    uses_microphone: bool = Field(
        default=False,
        description="Whether the shell delegates the microphone to the app's frames",
    )
    priority: PriorityName = Field(default=DEFAULT_PRIORITY, description="The memory-shedding band name")
    # CLEANUP: drop the ``default_shortcut`` alias and ``_read_one_default_shortcut_as_a_list`` once no registry row
    # predates the ``default_shortcuts`` key; every app rewrites its row when it next starts.
    default_shortcuts: tuple[DefaultShortcut, ...] = Field(
        default=(),
        validation_alias=AliasChoices("default_shortcuts", "default_shortcut"),
        description="The shortcuts a new desktop is seeded with, in order; an older row's one ``default_shortcut`` "
        "reads as a list of one",
    )
    seeds_shortcuts: bool = Field(
        default=True,
        description="Whether a desktop is given the app's shortcuts by itself; absent reads as true",
    )
    launch_paths: tuple[RegistryLaunchPath, ...] = Field(
        default=(), description="The paths the desktop interface opens windows at"
    )
    launcher_rank: int | None = Field(
        default=None,
        description="The app's place among the launcher's leading tiles; absent reads as none",
    )
    pin: Pin | None = Field(
        default=None,
        description="The app's pinned taskbar entry, when its manifest declares one",
    )
    window: WindowSettings = Field(
        default_factory=WindowSettings,
        description="How the shell draws the app's windows and what a person may do with them; an absent table, or "
        "an absent key in it, reads as the standard window's",
    )
    window_closed_path: LaunchPathValue | None = Field(
        default=None,
        description="Where the shell posts a closed window of the app; absent means no post",
    )
    suggestion_settings_path: LaunchPathValue | None = Field(
        default=None,
        description="Where the app reads and changes the workspace's suggestion switches; absent on every app "
        "but the one that holds them",
    )
    cloud_connections_path: LaunchPathValue | None = Field(
        default=None,
        description="Where the app reads and changes whether the workspace's agents load their provider accounts' "
        "cloud connections; absent on every app but the one that holds that setting",
    )
    chat_message_path: ChatMessagePath | None = Field(
        default=None,
        description="Where the app takes a message for one of the workspace's chats, with {chat_id} for the chat; "
        "absent on every app but the one that holds the chats",
    )
    first_run_provider_step_path: LaunchPathValue | None = Field(
        default=None,
        description="Where the app answers whether the first run's provider page is still owed; absent on every "
        "app but the one that serves that page",
    )
    message_handlers: tuple[MessageHandler, ...] = Field(
        default=(),
        description="The messages the app takes and where the shell posts each; absent means none",
    )
    keybindings: tuple[KeybindingAction, ...] = Field(
        default=(),
        description="The actions a person may re-bind, with their default chords; absent means none",
    )
    theming_mode: ThemingMode | None = Field(
        default=None,
        description="How the app takes part in workspace themes, when its manifest declares [theming]; absent means "
        "the app does not wear them yet and can be made themeable",
    )

    @field_validator("default_shortcuts", mode="before")
    @classmethod
    def _read_one_default_shortcut_as_a_list(cls, value: object) -> object:
        return as_default_shortcut_list(value)

    @field_validator("window", mode="before")
    @classmethod
    def _drop_unknown_window_keys(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        return {key: setting for key, setting in value.items() if key in WindowSettings.model_fields}


def read_registry(path: Path) -> list[RegistryRow]:
    """Every valid row of the registry at ``path``, in file order; a row that fails validation is logged and skipped,
    and the machine origin's row is left out, since it is no app.

    Raises RegistryReadError when the file itself cannot be read or parsed. A missing file is an empty registry.
    """
    if not path.exists():
        return []
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RegistryReadError(f"cannot read registry {path}: {e}") from e
    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as e:
        raise RegistryReadError(f"registry {path} is not valid TOML: {e}") from e
    raw_rows = data.get("apps", [])
    if not isinstance(raw_rows, list):
        raise RegistryReadError(f"registry {path} has an 'apps' key that is not an array of tables")
    rows: list[RegistryRow] = []
    for row_idx, raw_row in enumerate(raw_rows):
        # The machine origin's row names an origin of the share and no app, under a name no app may take.
        if isinstance(raw_row, dict) and raw_row.get("name") == forward_port.MACHINE_ORIGIN_NAME:
            continue
        try:
            rows.append(RegistryRow.model_validate(raw_row))
        except ValidationError as e:
            logger.warning(
                "Skipped registry row {} ({}) in {}: {}",
                row_idx,
                raw_row.get("name", "<unnamed>") if isinstance(raw_row, dict) else "<not a table>",
                path,
                describe_validation_error(e),
            )
    return rows


def read_origin_label(path: Path, name: AppName) -> str:
    """The origin label of the app registered as ``name``, or "" when none is, or the registry cannot be read.

    Read per page load rather than watched: a label is minted once per workspace and the
    registry is one small file, and an unreadable registry costs the page the origin it wanted
    to derive, never the page.
    """
    try:
        rows = read_registry(path)
    except RegistryReadError as e:
        logger.warning("Could not read the app registry for the origin label of {}: {}", name, e)
        return ""
    for row in rows:
        if row.name == name:
            return row.label
    return ""


def register_app(manifest_path: Path, app_url: AppUrl) -> None:
    """Upsert the app's registry row from its manifest, as ``forward_port.py --manifest`` does; raises
    AppRegistrationError when the manifest or the registration is refused.

    Every app's entry point calls this at startup, from the repo root (the supervisord program lines
    of apps with no entry point run the script directly). A disk too full to write the row is not a
    refusal: the app starts with its row as it was, and a thread writes the row once there is room.
    """
    register_or_retry_while_disk_full(lambda: register_app_now(manifest_path, app_url), str(manifest_path))


def register_app_now(manifest_path: Path, app_url: AppUrl) -> None:
    """``register_app`` without the retry: a full disk raises AppRegistrationError like any refusal.

    For an entry point that replaces itself with another program once registered (``os.exec*``), which
    would discard a retry thread; its failed start is retried by supervisord instead.
    """
    started_at = time.monotonic()
    try:
        forward_port.register_manifest(registry_path(), manifest_path, app_url)
    except (forward_port.RegistryError, OSError, ValueError) as e:
        raise AppRegistrationError(f"registration of {manifest_path} failed: {e}") from e
    elapsed = time.monotonic() - started_at
    if elapsed > REGISTRATION_SLOW_SECONDS:
        logger.warning("Registered {} slowly, in {:.1f}s", manifest_path, elapsed)


def register_or_retry_while_disk_full(
    register: Callable[[], None],
    description: str,
    stop: threading.Event | None = None,
    first_delay_seconds: float = REGISTRATION_RETRY_FIRST_SECONDS,
    max_delay_seconds: float = REGISTRATION_RETRY_MAX_SECONDS,
) -> threading.Thread | None:
    """Run ``register`` now; when the disk is full, retry it on a daemon thread (returned) until it lands.

    Any other AppRegistrationError raises at once. The thread backs off from ``first_delay_seconds`` to
    ``max_delay_seconds`` and ends when the registration lands, fails some other way (logged), or
    ``stop`` is set.
    """
    try:
        register()
    except AppRegistrationError as e:
        if not is_disk_full_error(e):
            raise
        logger.warning("Could not register {}: the disk is full. Retrying until there is room.", description)
        retry = threading.Thread(
            target=_retry_registration,
            args=(register, description, stop or threading.Event(), first_delay_seconds, max_delay_seconds),
            name=f"register-retry-{description}",
            daemon=True,
        )
        retry.start()
        return retry
    return None


def _retry_registration(
    register: Callable[[], None],
    description: str,
    stop: threading.Event,
    first_delay_seconds: float,
    max_delay_seconds: float,
) -> None:
    delay_seconds = first_delay_seconds
    while not stop.wait(delay_seconds):
        try:
            register()
        except AppRegistrationError as e:
            if is_disk_full_error(e):
                delay_seconds = min(delay_seconds * 2, max_delay_seconds)
                continue
            logger.opt(exception=e).error("Gave up registering {}", description)
            return
        logger.info("Registered {} once the disk had room", description)
        return
