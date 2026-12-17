from enum import auto

from imbue.imbue_common.enums import UpperCaseStrEnum


class InboxError(Exception):
    """Base exception for the inbox app."""


class InvalidValueKind(UpperCaseStrEnum):
    """Why a value sent to the inbox was refused."""

    # Not of the form the contract names: a member missing or of the wrong type, an id breaking its rule.
    MALFORMED = auto()
    # Of the right form, but over one of the contract's sizes.
    OVER_LIMIT = auto()


class InvalidValueError(InboxError, ValueError):
    """A value sent to the inbox breaks the contract."""

    def __init__(self, kind: InvalidValueKind, detail: str) -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(f"{kind}: {detail}")
