"""``newRecurrence``: the call a program makes to start the next fresh-context stretch of its recurring chat, and
the answers it gets (spec section 4.1).

The manager holds the state: its lock, the pointer file's copy, and the calls running in this process.
"""

from enum import auto

from imbue.imbue_common.enums import LowerCaseStrEnum


class RecurrenceRefusalReason(LowerCaseStrEnum):
    """Why a call was refused before anything was touched; the values are the codes a caller branches on (spec
    section 6.1)."""

    BUSY = auto()
    CONVERGING = auto()
    SIGNED_OUT = auto()
    ACCOUNT_UNAVAILABLE = auto()
    NO_ACCOUNT = auto()
    NOT_ADOPTABLE = auto()
    ROOM = auto()
    UNAVAILABLE = auto()
