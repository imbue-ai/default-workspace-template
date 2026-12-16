import re
from enum import auto
from typing import Any
from typing import Final
from typing import Self

from imbue.app_sdk.primitives import FILENAME_SAFE_PATTERN as FILENAME_SAFE_PATTERN
from imbue.app_sdk.primitives import MAX_PARTICIPANT_NAME_LENGTH as MAX_PARTICIPANT_NAME_LENGTH
from imbue.app_sdk.primitives import OWNER_PARTICIPANT_KEY as OWNER_PARTICIPANT_KEY
from imbue.app_sdk.primitives import OWNER_PARTICIPANT_KEY_VALUE as OWNER_PARTICIPANT_KEY_VALUE
from imbue.app_sdk.primitives import WORKSPACE_AGENT_PARTICIPANT_KEY as WORKSPACE_AGENT_PARTICIPANT_KEY
from imbue.app_sdk.primitives import WORKSPACE_AGENT_PARTICIPANT_KEY_VALUE as WORKSPACE_AGENT_PARTICIPANT_KEY_VALUE
from imbue.app_sdk.primitives import ParticipantKey as ParticipantKey
from imbue.app_sdk.primitives import UserId as UserId
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.primitives import NonEmptyStr
from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema
from pydantic_core import core_schema

from workspace_layout.errors import InvalidLayoutValueError

# A desktop id is the slugified desktop name (desktop contracts.md section 1).
_DESKTOP_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")
_WINDOW_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^win-[0-9a-f]{16}$")
# A window's path and title (desktop contracts.md section 1).
MAX_WINDOW_PATH_LENGTH: Final[int] = 2048
MAX_WINDOW_TITLE_LENGTH: Final[int] = 256


def _string_schema(cls: type) -> CoreSchema:
    return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class ClientId(NonEmptyStr):
    """One person's view of the workspace in one browser context (desktop contracts.md section 1)."""

    def __new__(cls, value: str) -> Self:
        if not FILENAME_SAFE_PATTERN.fullmatch(value):
            raise InvalidLayoutValueError(f"invalid client id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


# The ids of the suggestions the chat app offers in a workspace's first conversation. An idea is named by its
# position in the list the agent gave, never its words. ``start-ideas`` and ``start-features`` are an older
# welcome's, still offered by a welcome seeded before the change and found in the logs written then.
_FIRST_CHAT_SUGGESTION_ID_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(start-describe|start-showcase|start-learn|start-ideas|start-features|show-ideas|more-ideas|something-else"
    r"|idea-[1-9][0-9]?)$"
)


class FirstChatSuggestionId(NonEmptyStr):
    """The id of a suggestion of a workspace's first conversation (a wire value): one of a fixed set, so it can
    carry nothing a person or an agent wrote."""

    def __new__(cls, value: str) -> Self:
        if not _FIRST_CHAT_SUGGESTION_ID_PATTERN.fullmatch(value):
            raise InvalidLayoutValueError(f"invalid first-chat suggestion id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class DesktopId(NonEmptyStr):
    """The slugified name of a desktop, stable across renames (desktop contracts.md section 1)."""

    def __new__(cls, value: str) -> Self:
        if not _DESKTOP_ID_PATTERN.fullmatch(value):
            raise InvalidLayoutValueError(f"invalid desktop id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class WindowId(NonEmptyStr):
    """A window id the shell minted: ``win-<16 hex>``, never reused."""

    def __new__(cls, value: str) -> Self:
        if not _WINDOW_ID_PATTERN.fullmatch(value):
            raise InvalidLayoutValueError(f"invalid window id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class ParticipantKind(LowerCaseStrEnum):
    """What a roster entry is (a wire value): a person with an account, an invited email, a visiting agent, or the
    workspace's own agent."""

    PERSON = auto()
    INVITED = auto()
    VISITING_AGENT = auto()
    WORKSPACE_AGENT = auto()


class WindowPath(str):
    """A path under an app's origin: one leading slash, at most 2048 characters, no control characters, query allowed."""

    def __new__(cls, value: str) -> Self:
        if not value.startswith("/") or value.startswith("//"):
            raise InvalidLayoutValueError(f"invalid window path {value!r}: a path starts with a single '/'")
        if len(value) > MAX_WINDOW_PATH_LENGTH:
            raise InvalidLayoutValueError(f"invalid window path: at most {MAX_WINDOW_PATH_LENGTH} characters")
        if any(character < " " or character == "\x7f" for character in value):
            raise InvalidLayoutValueError(f"invalid window path {value!r}: control characters are not allowed")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class WindowPage(WindowPath):
    """A page under an app's origin: a window path with no query string or fragment."""

    def __new__(cls, value: str) -> Self:
        if "?" in value or "#" in value:
            raise InvalidLayoutValueError(f"invalid page {value!r}: a page has no query string or fragment")
        return super().__new__(cls, value)


class WindowTitle(str):
    """What a page last reported as its title, trimmed, at most 256 characters; empty means the app's display name."""

    def __new__(cls, value: str) -> Self:
        trimmed = value.strip()
        if len(trimmed) > MAX_WINDOW_TITLE_LENGTH:
            raise InvalidLayoutValueError(f"invalid window title: at most {MAX_WINDOW_TITLE_LENGTH} characters")
        return super().__new__(cls, trimmed)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class WallpaperName(NonEmptyStr):
    """A wallpaper's file name without its extension (desktop contracts.md section 4.6)."""

    def __new__(cls, value: str) -> Self:
        if not FILENAME_SAFE_PATTERN.fullmatch(value):
            raise InvalidLayoutValueError(f"invalid wallpaper name {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls)


class WallpaperKind(LowerCaseStrEnum):
    """Where a wallpaper image comes from: the shell's bundled assets or the workspace's wallpapers directory."""

    BUNDLED = auto()
    FILE = auto()


class AppTheming(LowerCaseStrEnum):
    """Where an app's Theming submenu stands (a wire value): a themeable app's theming is on or off, and an unthemed
    app offers to be made themeable."""

    ON = auto()
    OFF = auto()
    UNTHEMED = auto()


class ClientActivityKind(LowerCaseStrEnum):
    """What a client-activity report records: a message a client sent to an app's page (a wire value)."""

    MESSAGE = auto()


class ProviderActivityKind(LowerCaseStrEnum):
    """What a provider-activity report records (a wire value, and the ``type`` of the event the shell writes): an AI
    provider's sign-in committed, a connected account removed, or the first run's provider page shown or left."""

    PROVIDER_CONNECTED = auto()
    PROVIDER_DISCONNECTED = auto()
    PROVIDER_STEP_SHOWN = auto()
    PROVIDER_STEP_DONE = auto()


class ProviderLane(LowerCaseStrEnum):
    """The kinds of AI provider account a workspace signs in to (a wire value): the ids of the account types
    ``ai_integration.account_types`` lists."""

    ANTHROPIC = auto()
    OPENAI = auto()
    GOOGLE = auto()
    GROK = auto()
    OPENCODE_GO = "opencode-go"
    OPENROUTER = auto()
    API_KEY = "api-key"


class ProviderCredentialKind(LowerCaseStrEnum):
    """What kind of credential an AI provider sign-in stored (a wire value): a subscription's sign-in or token, an
    API key, or one this build cannot tell."""

    SUBSCRIPTION = auto()
    API_KEY = auto()
    UNKNOWN = auto()


class ChatActivityStatus(LowerCaseStrEnum):
    """What a chat is doing, as the chat app reports it to the shell for the tray's agent card (a wire value): a turn
    in flight, a background task about to start one, nothing, a permission waiting on the user, the agent dead, or
    a failed switch."""

    WORKING = auto()
    BACKGROUND = auto()
    IDLE = auto()
    ATTENTION = auto()
    STOPPED = auto()
    ERROR = auto()


class ChatActivityKind(LowerCaseStrEnum):
    """What a reported chat is (a wire value): a conversation with an agent, or a room among the people here."""

    AGENT = auto()
    ROOM = auto()


class BubbleKind(LowerCaseStrEnum):
    """What a bubble post carries (a wire value): a message somebody sent, which hops their tray entry and raises a
    bubble only on the clients of the people it mentions, or a chat's notification to the user, which raises one on
    every client not looking at that chat."""

    MESSAGE = auto()
    NOTIFICATION = auto()


class IfPresent(LowerCaseStrEnum):
    """What an open does about a window of the app already at the path: focus it, or open another (a wire value)."""

    FOCUS = auto()
    NEW = auto()


class WindowState(UpperCaseStrEnum):
    """How one client shows a window: at its frame, snapped to a half, maximized over the backdrop, or fullscreen over
    the whole viewport, taskbar included (a wire value)."""

    NORMAL = auto()
    SNAPPED_LEFT = auto()
    SNAPPED_RIGHT = auto()
    MAXIMIZED = auto()
    FULLSCREEN = auto()


class ShowOutcome(LowerCaseStrEnum):
    """How a ``show`` op put the path on screen (a wire value): a window already showing it raised, a window on the
    same page navigated, the app's pinned window navigated, or a new window opened."""

    RAISED = auto()
    NAVIGATED = auto()
    PINNED = auto()
    OPENED = auto()


class ShortcutTargetKind(LowerCaseStrEnum):
    """What a desktop shortcut runs; V1 has one kind, a launch path (a wire value)."""

    LAUNCH = auto()


class SpecialWindow(LowerCaseStrEnum):
    """The window arguments that are not ids or app names: the requester's own window, which the op's ``requester``
    names, and the requester's app's pinned window on the target desktop (pinned-taskbar-entries plan section 4.8)."""

    SELF = auto()
    PINNED = auto()


class LayoutOp(LowerCaseStrEnum):
    """An op of the op route (desktop contracts.md section 8), as the body's ``op`` spells it."""

    CONTEXT = auto()
    # Read-only: answered with the inventory document (desktop contracts.md section 5.5).
    DESKTOPS = auto()
    LIST = auto()
    LOAD = auto()
    OPEN = auto()
    # Put a path of an app on the target client's screen, choosing the window itself.
    SHOW = auto()
    FOCUS = auto()
    MINIMIZE = auto()
    RESTORE = auto()
    MAXIMIZE = auto()
    PLACE = auto()
    CLOSE = auto()
    NAVIGATE = auto()
    SHORTCUTS = auto()
    SHORTCUT_SET = auto()
    SHORTCUT_MOVE = auto()
    SHORTCUT_REMOVE = auto()
    WALLPAPER = auto()
    # Change what is on screen without changing the files: they reach the browser as a ``layout_op`` message, as
    # does a ``show`` that lands on a pulled-out window.
    REFRESH = auto()
    RELOAD_SYSTEM_INTERFACE = auto()
