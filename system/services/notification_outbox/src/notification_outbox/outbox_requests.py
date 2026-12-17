"""The requests the outbox takes, read into the entries it keeps, and the connector route each entry goes to.

Anything in the workspace can write to the service's socket and its drop box, so every id a request carries is held
to the connector's id rule before it names a file or a route, and every time the service reads must carry its zone.
"""

import json
import re
import uuid
from collections.abc import Mapping
from datetime import datetime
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
from notification_outbox.store import EntryKind
from notification_outbox.store import PendingEntry
from notification_sender.limits import is_valid_id
from notification_sender.outbox_client import OutboxRoute
from notification_sender.sender import NotificationKind

ADD_PATH: Final[str] = "/workspace-notifications"
CHAT_READ_PATH: Final[str] = "/workspace-notifications/chat-read"
_CHAT_READ_ENTRY_PREFIX: Final[str] = "read-"
_VIEWED_ENTRY_PREFIX: Final[str] = "viewed-"
# What may follow an entry id's prefix and still name a plain file.
_ENTRY_ID_SUFFIX_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._:-]+")


def _checked_id(value: str) -> str:
    if not is_valid_id(value):
        raise InvalidOutboxRequestError("an id breaks the connector's id rule")
    return value


def _checked_chat_id(value: str) -> str:
    # A sender that is no chat (the routines runner, the resource gauge) names none.
    return value if value == "" else _checked_id(value)


_NotificationId = Annotated[str, AfterValidator(_checked_id)]
_ChatId = Annotated[str, AfterValidator(_checked_chat_id)]


class _RequestFields(FrozenModel):
    """The fields of a request the service reads; the rest of an add goes to the connector as the sender sent it."""

    # A body arrives as JSON, so it is read as JSON is: a time is an RFC 3339 string, an id a string.
    model_config = ConfigDict(frozen=True, extra="ignore", strict=True)


class _AddFields(_RequestFields):
    """What the service reads of an add."""

    notification_id: _NotificationId = Field(description="The notification's id, which names its entry")
    kind: NotificationKind = Field(description="An agent message or a permission request")
    chat_id: _ChatId = Field(description="The chat it is about, or empty")
    sent_at: AwareDatetime = Field(description="When it was sent, which it is given up 72 hours after")


class _ChatReadFields(_RequestFields):
    """What the service reads of a chat read."""

    chat_id: _ChatId = Field(description="The chat that was looked at")
    looked_at: AwareDatetime = Field(description="When it was looked at")


class SettledReport(_RequestFields):
    """A report that permission requests were settled."""

    notification_ids: tuple[_NotificationId, ...] = Field(description="The settled requests' ids")
    reported_at: AwareDatetime = Field(description="When the client made the report")


_FieldsT = TypeVar("_FieldsT", bound=_RequestFields)


def _read_fields(fields_type: type[_FieldsT], body: Mapping[str, object]) -> _FieldsT:
    """Raises InvalidOutboxRequestError naming the fields that are missing or malformed, never their values."""
    try:
        return fields_type.model_validate_json(json.dumps(dict(body)))
    except ValidationError as e:
        fields = ", ".join(sorted({".".join(str(part) for part in error["loc"]) or "body" for error in e.errors()}))
        raise InvalidOutboxRequestError(f"the request's {fields} cannot be accepted") from None


def parse_request(
    route: OutboxRoute, body: Mapping[str, object], chat_read_entry_id: str
) -> PendingEntry | SettledReport:
    """The entry an add or a chat read makes, a chat read's under ``chat_read_entry_id``, or the report a settled
    report is; raises InvalidOutboxRequestError."""
    match route:
        case OutboxRoute.NOTIFICATIONS:
            return add_entry(body)
        case OutboxRoute.CHAT_READS:
            return chat_read_entry(body, chat_read_entry_id)
        case OutboxRoute.SETTLED:
            return _read_fields(SettledReport, body)
        case _ as unreachable:
            assert_never(unreachable)


def add_entry(body: Mapping[str, object]) -> PendingEntry:
    """The entry of an add, under the notification's own id, made when the notification was sent."""
    fields = _read_fields(_AddFields, body)
    return PendingEntry(
        entry_id=fields.notification_id, kind=EntryKind.ADD, created_at=fields.sent_at, body=dict(body)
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
    """The entry of a chat read, under an id of its own, made when the chat was looked at."""
    fields = _read_fields(_ChatReadFields, body)
    return PendingEntry(
        entry_id=entry_id,
        kind=EntryKind.CHAT_READ,
        created_at=fields.looked_at,
        body=dict(body),
    )


@pure
def view_entry(notification_id: str, reported_at: datetime) -> PendingEntry:
    """The entry of the view a settled report makes of one request, made when the report was."""
    return PendingEntry(
        entry_id=f"{_VIEWED_ENTRY_PREFIX}{notification_id}",
        kind=EntryKind.VIEWED,
        created_at=reported_at,
        body={"notification_id": notification_id},
    )


@pure
def is_permission_request(entry: PendingEntry) -> bool:
    return entry.kind is EntryKind.ADD and entry.body.get("kind") == NotificationKind.PERMISSION_REQUEST.value


@pure
def connector_body_for(entry: PendingEntry) -> dict[str, object]:
    """What is posted for an entry: the sender's body, or nothing for a view, which names its request in the path."""
    return {} if entry.kind is EntryKind.VIEWED else entry.body


@pure
def connector_path_for(entry: PendingEntry) -> str:
    match entry.kind:
        case EntryKind.ADD:
            return ADD_PATH
        case EntryKind.CHAT_READ:
            return CHAT_READ_PATH
        case EntryKind.VIEWED:
            return f"{ADD_PATH}/{entry.body['notification_id']}/viewed"
        case _ as unreachable:
            assert_never(unreachable)
