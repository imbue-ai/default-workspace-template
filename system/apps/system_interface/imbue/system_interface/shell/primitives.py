import re
import secrets
import uuid
from enum import auto
from typing import Any
from typing import Final
from typing import Self

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema
from pydantic_core import core_schema
from workspace_layout.primitives import FILENAME_SAFE_PATTERN
from workspace_layout.primitives import WindowId

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.errors import InvalidShellValueError

_SAVE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^save-[0-9a-f]{16}$")
_REPORT_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^report-[0-9a-f]{16}$")
_PAGE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^page-[0-9a-f]{16}$")
_MINTED_ID_BYTES: Final[int] = 8
# The UUID version of the client ids the shell derives for a browser's clients (``clients.client_id_of_participant``).
_DERIVED_ID_UUID_VERSION: Final[int] = 5

# How many glyphs a desktop's ``glyph`` may index: the record keeps the field (the multiplayer spec, S7), though
# nothing draws it any more.
GLYPH_COUNT: Final[int] = 10


def _string_schema(cls: type, handler: GetCoreSchemaHandler) -> CoreSchema:
    return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class SaveId(NonEmptyStr):
    """A layout save's id: ``save-<16 hex>``, minted by the window that saved."""

    def __new__(cls, value: str) -> Self:
        if not _SAVE_ID_PATTERN.fullmatch(value):
            raise InvalidShellValueError(f"invalid save id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls, handler)


class ReportId(NonEmptyStr):
    """A ``client_state`` report's id: ``report-<16 hex>``, minted by the window whose report moves its client."""

    def __new__(cls, value: str) -> Self:
        if not _REPORT_ID_PATTERN.fullmatch(value):
            raise InvalidShellValueError(f"invalid report id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls, handler)


class PageId(NonEmptyStr):
    """A shell page's id: ``page-<16 hex>``, minted once by each window as its page loads, so the shell can tell a
    page's own desktop moves from the others'."""

    def __new__(cls, value: str) -> Self:
        if not _PAGE_ID_PATTERN.fullmatch(value):
            raise InvalidShellValueError(f"invalid page id {value!r}")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls, handler)


@pure
def _is_version_5_uuid(value: str) -> bool:
    try:
        return uuid.UUID(value).version == _DERIVED_ID_UUID_VERSION
    except ValueError:
        return False


class BrowserId(NonEmptyStr):
    """The id a browser keeps for itself in the shell's local storage, which a shell page names itself by to learn
    which client it is (desktop contracts.md section 1). Never a version-5 UUID: those are the client ids the shell
    derives from a browser id, and one taken for a browser's would hand that client's record to whoever sent it."""

    def __new__(cls, value: str) -> Self:
        if not FILENAME_SAFE_PATTERN.fullmatch(value):
            raise InvalidShellValueError(f"invalid browser id {value!r}")
        if _is_version_5_uuid(value):
            raise InvalidShellValueError(f"{value!r} is a client id the shell derived, not a browser id")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return _string_schema(cls, handler)


def mint_save_id() -> SaveId:
    """A save id for a write the shell makes itself (a window mints its own)."""
    return SaveId(f"save-{secrets.token_hex(_MINTED_ID_BYTES)}")


class AppLifecycleAction(LowerCaseStrEnum):
    """The two verbs the workspace has for an app's supervised program (a wire value: the route's last path segment)."""

    STOP = auto()
    START = auto()


def mint_window_id() -> WindowId:
    return WindowId(f"win-{secrets.token_hex(_MINTED_ID_BYTES)}")


class WindowInputKind(LowerCaseStrEnum):
    """What a ``window_input`` records: the page's own input report, or focus landing in a page that reports none
    (a wire value: the heartbeat's report and the client-activity event alike)."""

    INPUT = auto()
    FOCUS = auto()


class LaunchTargetKind(LowerCaseStrEnum):
    """Where a launch's page goes (post-launch-paths plan section 3.3): a new window, a window already at that path
    (else a new one), a named window this client points at it, or wherever the ``show`` op's rule puts it (a wire
    value)."""

    NEW = auto()
    FOCUS = auto()
    WINDOW = auto()
    SHOW = auto()
