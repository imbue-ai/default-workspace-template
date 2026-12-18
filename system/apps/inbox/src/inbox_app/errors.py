from enum import auto

from imbue.imbue_common.enums import UpperCaseStrEnum
from inbox_app.data_types import RefusalCode


class InboxError(Exception):
    """Base exception for the inbox app."""


class InvalidValueKind(UpperCaseStrEnum):
    """Why a value sent to the inbox was refused."""

    # Not of the form the contract names: a member missing or of the wrong type, an id breaking its rule.
    MALFORMED = auto()
    # Of the right form, but over one of the contract's sizes.
    OVER_LIMIT = auto()


class CallerRefusedError(InboxError):
    """A call the inbox refuses for who made it or how it reached the app, answered under its code."""

    def __init__(self, code: RefusalCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


class InvalidValueError(InboxError, ValueError):
    """A value sent to the inbox breaks the contract."""

    def __init__(self, kind: InvalidValueKind, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(f"{kind}: {detail}")
