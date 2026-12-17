"""Reading what senders and clients send into checked values, by the rules of the contract's version 1.

Each reader raises InvalidValueError: MALFORMED for a value not of the contract's form, OVER_LIMIT for one over a
size. A detail never quotes the value it refuses, since it may be logged, and a title or message never is.
Members a reader does not know are ignored, so a sender or client written against a later revision of the version
is still understood.
"""

import re
from collections.abc import Mapping
from datetime import datetime
from datetime import timezone
from typing import Final
from typing import TypeVar

from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from inbox_app.errors import InvalidValueError
from inbox_app.errors import InvalidValueKind

NOTIFICATION_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
MAX_TITLE_LENGTH: Final[int] = 200
MAX_MESSAGE_LENGTH: Final[int] = 2000
MAX_DESTINATION_MEMBERS: Final[int] = 10
MAX_DESTINATION_KEY_LENGTH: Final[int] = 100
MAX_DESTINATION_VALUE_LENGTH: Final[int] = 1000
# The most entries a listing answers and the most ids a dismissal names.
MAX_IDS_PER_CALL: Final[int] = 200

_REPLACEMENT_CHARACTER: Final[str] = "�"
# A NUL, or a surrogate, which in a decoded string is always one without its pair.
_UNSAFE_TEXT_CHARACTER_PATTERN: Final[re.Pattern[str]] = re.compile("[\x00\ud800-\udfff]")
_LIMIT_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,9}")


class AgentMessage(FrozenModel):
    """An agent message as a sender adds it, checked and repaired."""

    notification_id: str = Field(description="The id the sender gave it, unique within the workspace")
    chat_id: str = Field(description="The chat it came from, or '' for none")
    title: str = Field(description="Its title, at most 200 code points, possibly empty")
    message: str = Field(description="Its text, 1 to 2,000 code points")
    destination: Mapping[str, str] | None = Field(description="Where clicking it leads, or None")
    sent_at: datetime = Field(description="When the sender sent it, in UTC")
    is_watched: bool = Field(description="Whether the owner was watching its chat when it was sent")


class _AddBody(FrozenModel):
    """The form of an add's body, before its values are checked."""

    model_config = ConfigDict(extra="ignore", strict=True)

    notification_id: str = Field(description="See AgentMessage")
    chat_id: str = Field(description="See AgentMessage")
    title: str = Field(description="See AgentMessage")
    message: str = Field(description="See AgentMessage")
    destination: dict[str, str] | None = Field(description="See AgentMessage")
    sent_at: str = Field(description="See AgentMessage, as RFC 3339 with an offset")
    is_watched: bool = Field(description="See AgentMessage")


class _ChatReadBody(FrozenModel):
    """The form of a chat read's body."""

    model_config = ConfigDict(extra="ignore", strict=True)

    chat_id: str = Field(description="The chat the owner looked at")
    looked_at: str = Field(description="When the owner looked, as RFC 3339 with an offset")


class _NotificationIdsBody(FrozenModel):
    """The form of a dismissal's body."""

    model_config = ConfigDict(extra="ignore", strict=True)

    notification_ids: list[object] = Field(description="The ids to dismiss")


_BodyT = TypeVar("_BodyT", bound=FrozenModel)


def _read_form(body: object, form: type[_BodyT]) -> _BodyT:
    try:
        return form.model_validate(body)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'body'}: {error['msg']}"
            for error in e.errors(include_url=False, include_input=False)
        )
        raise InvalidValueError(
            InvalidValueKind.MALFORMED, f"the body is not of the contract's form ({problems})"
        ) from None


def read_notification_id(value: object) -> str:
    if not isinstance(value, str) or NOTIFICATION_ID_PATTERN.fullmatch(value) is None:
        raise InvalidValueError(
            InvalidValueKind.MALFORMED,
            "a notification id is 1 to 128 characters of A-Za-z0-9._:- led by one of A-Za-z0-9",
        )
    return value


def _read_chat_id(value: str) -> str:
    if value != "" and NOTIFICATION_ID_PATTERN.fullmatch(value) is None:
        raise InvalidValueError(InvalidValueKind.MALFORMED, "a chat id is empty or of the notification id's rule")
    return value


def _read_time(value: str, member_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidValueError(InvalidValueKind.MALFORMED, f"{member_name} is not an RFC 3339 time") from None
    if parsed.utcoffset() is None:
        raise InvalidValueError(InvalidValueKind.MALFORMED, f"{member_name} has no UTC offset")
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        raise InvalidValueError(
            InvalidValueKind.MALFORMED, f"{member_name} is outside the range of times once in UTC"
        ) from None


@pure
def _repair_text(text: str) -> str:
    return _UNSAFE_TEXT_CHARACTER_PATTERN.sub(_REPLACEMENT_CHARACTER, text)


def _check_length_at_most(text: str, max_length: int, what: str) -> None:
    if len(text) > max_length:
        raise InvalidValueError(InvalidValueKind.OVER_LIMIT, f"{what} is over {max_length} characters")


def _read_destination(destination: Mapping[str, str] | None) -> dict[str, str] | None:
    if destination is None:
        return None
    if len(destination) > MAX_DESTINATION_MEMBERS:
        raise InvalidValueError(
            InvalidValueKind.OVER_LIMIT, f"a destination holds at most {MAX_DESTINATION_MEMBERS} members"
        )
    repaired: dict[str, str] = {}
    for key, value in destination.items():
        if key == "":
            raise InvalidValueError(InvalidValueKind.MALFORMED, "a destination's key is not empty")
        _check_length_at_most(key, MAX_DESTINATION_KEY_LENGTH, "a destination's key")
        _check_length_at_most(value, MAX_DESTINATION_VALUE_LENGTH, "a destination's value")
        repaired[_repair_text(key)] = _repair_text(value)
    return repaired


def read_agent_message(body: object) -> AgentMessage:
    form = _read_form(body, _AddBody)
    notification_id = read_notification_id(form.notification_id)
    chat_id = _read_chat_id(form.chat_id)
    sent_at = _read_time(form.sent_at, "sent_at")
    if form.message == "":
        raise InvalidValueError(InvalidValueKind.MALFORMED, "a message is not empty")
    _check_length_at_most(form.title, MAX_TITLE_LENGTH, "a title")
    _check_length_at_most(form.message, MAX_MESSAGE_LENGTH, "a message")
    return AgentMessage(
        notification_id=notification_id,
        chat_id=chat_id,
        title=_repair_text(form.title),
        message=_repair_text(form.message),
        destination=_read_destination(form.destination),
        sent_at=sent_at,
        is_watched=form.is_watched,
    )


def read_chat_read(body: object) -> tuple[str, datetime]:
    """The chat a chat read names, which is never empty, and the time of the look."""
    form = _read_form(body, _ChatReadBody)
    if form.chat_id == "":
        raise InvalidValueError(InvalidValueKind.MALFORMED, "a chat read names a chat")
    return (_read_chat_id(form.chat_id), _read_time(form.looked_at, "looked_at"))


def read_notification_ids(body: object) -> tuple[str, ...]:
    """The 1 to 200 ids a dismissal names, each once, in the order first named. One bad id refuses them all."""
    form = _read_form(body, _NotificationIdsBody)
    if not 1 <= len(form.notification_ids) <= MAX_IDS_PER_CALL:
        raise InvalidValueError(InvalidValueKind.MALFORMED, f"a dismissal names 1 to {MAX_IDS_PER_CALL} ids")
    notification_ids = tuple(read_notification_id(value) for value in form.notification_ids)
    return tuple(dict.fromkeys(notification_ids))


def read_list_query(after: str | None, limit: str | None) -> tuple[str, int]:
    """A listing's cursor ('' for the start) and its limit (200 when not given). The cursor's form is the store's."""
    if limit is None:
        return (after or "", MAX_IDS_PER_CALL)
    if _LIMIT_PATTERN.fullmatch(limit) is None or not 1 <= int(limit) <= MAX_IDS_PER_CALL:
        raise InvalidValueError(InvalidValueKind.MALFORMED, f"limit is a whole number from 1 to {MAX_IDS_PER_CALL}")
    return (after or "", int(limit))
