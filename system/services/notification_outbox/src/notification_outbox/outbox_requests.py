"""The requests the outbox takes, read into the entries it keeps, and the inbox app's route each entry goes to.

Anything in the workspace can write to the service's socket and its drop box, so every id a request carries is held
to the inbox's id rule before it names a file, and every time the service reads must carry its zone.
"""

import json
import math
import re
import uuid
from collections.abc import Mapping
from typing import Annotated
from typing import Final
from typing import TypeVar
from typing import assert_never

from pydantic import AfterValidator
from pydantic import AwareDatetime
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from notification_outbox.errors import InvalidOutboxRequestError
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.store import EntryKind
from notification_outbox.store import PendingEntry
from notification_sender.limits import is_valid_id
from notification_sender.outbox_client import OutboxRoute

_CHAT_READ_ENTRY_PREFIX: Final[str] = "read-"
# The members of an add the inbox app's contract names; an add is posted with these alone.
_ADD_MEMBERS: Final[tuple[str, ...]] = (
    "notification_id",
    "chat_id",
    "title",
    "message",
    "destination",
    "sent_at",
    "is_watched",
)
# The members of a chat read the inbox app's contract names; a chat read is posted with these alone.
_CHAT_READ_MEMBERS: Final[tuple[str, ...]] = ("chat_id", "looked_at")
# A surrogate, which in a decoded string is always one without its pair: it can be neither stored nor posted.
_LONE_SURROGATE_PATTERN: Final[re.Pattern[str]] = re.compile("[\ud800-\udfff]")
_REPLACEMENT_CHARACTER: Final[str] = "\ufffd"
# What may follow an entry id's prefix and still name a plain file.
_ENTRY_ID_SUFFIX_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._:-]+")


def _checked_id(value: str) -> str:
    if not is_valid_id(value):
        raise InvalidOutboxRequestError("an id breaks the inbox's id rule")
    return value


def _checked_chat_id(value: str) -> str:
    # A sender that is no chat names none.
    return value if value == "" else _checked_id(value)


_NotificationId = Annotated[str, AfterValidator(_checked_id)]
_ChatId = Annotated[str, AfterValidator(_checked_chat_id)]
# A chat read always names its chat: the inbox app refuses one that names none.
_ReadChatId = Annotated[str, AfterValidator(_checked_id)]


class _RequestFields(FrozenModel):
    """The fields of a request the service reads; the add's other members go to the inbox app as the sender sent
    them."""

    # A body arrives as JSON, so it is read as JSON is: a time is an RFC 3339 string, an id a string.
    model_config = ConfigDict(frozen=True, extra="ignore", strict=True)


class _AddFields(_RequestFields):
    """What the service reads of an add."""

    notification_id: _NotificationId = Field(description="The notification's id, which names its entry")
    chat_id: _ChatId = Field(description="The chat it is about, or empty")
    sent_at: AwareDatetime = Field(description="When it was sent, which it is given up 72 hours after")


class _ChatReadFields(_RequestFields):
    """What the service reads of a chat read."""

    chat_id: _ReadChatId = Field(description="The chat that was looked at")
    looked_at: AwareDatetime = Field(description="When it was looked at")


_FieldsT = TypeVar("_FieldsT", bound=_RequestFields)


def _encodable(value: object) -> object:
    """``value`` with each lone surrogate in its text, keys included, replaced by U+FFFD, as the inbox app replaces
    one; raises InvalidOutboxRequestError for a number JSON cannot carry (NaN or an infinity), anywhere in it."""
    if isinstance(value, str):
        return _LONE_SURROGATE_PATTERN.sub(_REPLACEMENT_CHARACTER, value)
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidOutboxRequestError("the request holds a number JSON cannot carry")
    if isinstance(value, dict):
        return {_encodable(key): _encodable(member) for key, member in value.items()}
    if isinstance(value, list):
        return [_encodable(item) for item in value]
    return value


def _encodable_body(body: Mapping[str, object]) -> dict[str, object]:
    """``body`` as the outbox can store and post it; raises InvalidOutboxRequestError when it cannot be."""
    try:
        return {
            _LONE_SURROGATE_PATTERN.sub(_REPLACEMENT_CHARACTER, key): _encodable(member)
            for key, member in body.items()
        }
    # A body nested deeper than the walk goes.
    except RecursionError:
        raise InvalidOutboxRequestError("the request is nested too deeply") from None


def _read_fields(fields_type: type[_FieldsT], body: Mapping[str, object]) -> _FieldsT:
    """Raises InvalidOutboxRequestError naming the fields that are missing or malformed, never their values."""
    try:
        return fields_type.model_validate_json(json.dumps(dict(body)))
    except ValidationError as e:
        fields = ", ".join(sorted({".".join(str(part) for part in error["loc"]) or "body" for error in e.errors()}))
        raise InvalidOutboxRequestError(f"the request's {fields} cannot be accepted") from None


def parse_request(route: OutboxRoute, body: Mapping[str, object], chat_read_entry_id: str) -> PendingEntry:
    """The entry an add or a chat read makes, a chat read's under ``chat_read_entry_id``; raises
    InvalidOutboxRequestError."""
    match route:
        case OutboxRoute.NOTIFICATIONS:
            return add_entry(body)
        case OutboxRoute.CHAT_READS:
            return chat_read_entry(body, chat_read_entry_id)
        case _ as unreachable:
            assert_never(unreachable)


def add_entry(body: Mapping[str, object]) -> PendingEntry:
    """The entry of an add, under the notification's own id, made when the notification was sent, holding the members
    of ``body`` the contract names and no others, with each lone surrogate replaced; raises
    InvalidOutboxRequestError."""
    body = _encodable_body(body)
    fields = _read_fields(_AddFields, body)
    return PendingEntry(
        entry_id=fields.notification_id,
        kind=EntryKind.ADD,
        created_at=fields.sent_at,
        body={member: body[member] for member in _ADD_MEMBERS if member in body},
    )


def new_chat_read_entry_id() -> str:
    """An id of its own for a chat read handed over the socket."""
    return f"{_CHAT_READ_ENTRY_PREFIX}{uuid.uuid4().hex}"


def drop_box_chat_read_entry_id(file_name: str) -> str:
    """The id of a chat read in a drop box file, the same on every scan, so one whose write fails keeps its retry
    schedule; a file whose name could not name an entry gets one of its own."""
    stem = file_name.removesuffix(".json")
    return f"{_CHAT_READ_ENTRY_PREFIX}{stem}" if _ENTRY_ID_SUFFIX_PATTERN.fullmatch(stem) else new_chat_read_entry_id()


def chat_read_entry(body: Mapping[str, object], entry_id: str) -> PendingEntry:
    """The entry of a chat read, under an id of its own, made when the chat was looked at, holding the members of
    ``body`` the contract names and no others, with each lone surrogate replaced; raises InvalidOutboxRequestError."""
    body = _encodable_body(body)
    fields = _read_fields(_ChatReadFields, body)
    return PendingEntry(
        entry_id=entry_id,
        kind=EntryKind.CHAT_READ,
        created_at=fields.looked_at,
        body={member: body[member] for member in _CHAT_READ_MEMBERS},
    )


@pure
def inbox_operation_for(entry: PendingEntry) -> InboxOperation:
    """The inbox app's route an entry is posted to."""
    match entry.kind:
        case EntryKind.ADD:
            return InboxOperation.ENTRIES
        case EntryKind.CHAT_READ:
            return InboxOperation.CHAT_READS
        case _ as unreachable:
            assert_never(unreachable)
