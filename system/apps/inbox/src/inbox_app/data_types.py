from collections.abc import Mapping
from datetime import datetime
from datetime import timezone
from enum import auto
from typing import Annotated
from typing import Final

from pydantic import AwareDatetime
from pydantic import ConfigDict
from pydantic import Field
from pydantic import PlainSerializer

from imbue.app_sdk.api_schema import ErrorResponse
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

INBOX_ID_PATTERN: Final[str] = r"^[0-9a-f]{16}$"


@pure
def format_answered_time(time: datetime) -> str:
    """A time as the contract answers it: RFC 3339 in UTC, always with microseconds."""
    return time.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# A time in an answer, which serializes to JSON as the contract writes times.
AnsweredTime = Annotated[datetime, PlainSerializer(format_answered_time, return_type=str, when_used="json")]


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")
    sweeper_alive: bool | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Whether the thread that applies retention is running; absent when the app runs no sweeper",
    )


class RefusalCode(UpperCaseStrEnum):
    """Why the inbox refused a call, named in every refusal it answers."""

    # Not one JSON object, a member missing or of the wrong type, a value breaking its rule, a cursor or a limit
    # this app does not take.
    INVALID_REQUEST = auto()
    # A body over 256 KiB.
    TOO_LARGE = auto()
    # A title, message or destination over its size.
    OVER_LIMIT = auto()
    # The workspace added as many new entries in 24 hours as the daily cap allows.
    CAP_REACHED = auto()
    # A sender route called through a proxy.
    IN_WORKSPACE_ONLY = auto()
    # An owner route called by anyone but the owner.
    OWNER_ONLY = auto()
    # A version or an operation this app does not serve.
    NOT_FOUND = auto()
    # A file of the inbox could not be written; sending the call again finishes it.
    STORAGE_FAILED = auto()


class InboxRefusal(ErrorResponse):
    """What the inbox answers under a refusal: the detail for the caller to read, and the code to act on."""

    code: RefusalCode = Field(description="Why the call was refused")


class CapReachedRefusal(InboxRefusal):
    """The refusal of an add over the daily cap, which names the cap."""

    limit: int = Field(description="The most new entries the workspace may add in 24 hours")


# The bodies of the contract's version 1, as the API document describes them. The views read each body with the
# readers of inbox_app.values, which ignore members they do not know, so a sender or client written against a later
# revision of the version is still understood (D12); these models ignore them too, and check nothing themselves.


class AddRequest(FrozenModel):
    """What a sender adds."""

    model_config = ConfigDict(extra="ignore")

    notification_id: str = Field(
        description="1 to 128 characters of A-Za-z0-9._:-, led by a letter or digit; unique within the workspace"
    )
    chat_id: str = Field(description="The chat it came from: '' or of the notification id's rule")
    title: str = Field(description="0 to 200 characters")
    message: str = Field(description="1 to 2,000 characters")
    destination: dict[str, str] | None = Field(
        description="null, or at most 10 members, each key 1 to 100 characters and each value 0 to 1,000"
    )
    sent_at: str = Field(description="When it was sent: RFC 3339 with a UTC offset")
    is_watched: bool = Field(description="Whether the owner was watching its chat when it was sent")


class ChatReadRequest(FrozenModel):
    """What a sender reports when the owner looked at a chat."""

    model_config = ConfigDict(extra="ignore")

    chat_id: str = Field(description="The chat looked at; not empty")
    looked_at: str = Field(description="When the owner looked: RFC 3339 with a UTC offset")


class ViewRequest(FrozenModel):
    """What a sender reports when an entry was viewed inside the workspace."""

    model_config = ConfigDict(extra="ignore")

    notification_id: str = Field(description="The id viewed, held or not")


class DismissRequest(FrozenModel):
    """What the owner's client dismisses by id."""

    model_config = ConfigDict(extra="ignore")

    notification_ids: list[str] = Field(description="1 to 200 ids; one breaking the id rule refuses them all")


class DismissAllRequest(FrozenModel):
    """What the owner's client dismisses all through."""

    model_config = ConfigDict(extra="ignore")

    listed_through: str = Field(description="The next_cursor of the client's last listing; '' views nothing")


# The answers of the contract's version 1, whose fields are its members exactly.


class AddAnswer(FrozenModel):
    """What an add answers."""

    is_new: bool = Field(description="Whether this call stored the entry; false for an id already held")
    is_viewed: bool = Field(description="Whether the entry with this id is viewed")


class ViewedCountAnswer(FrozenModel):
    """What a chat read and a view answer."""

    viewed_count: int = Field(description="How many entries this call viewed")


class DismissAnswer(FrozenModel):
    """What a dismissal by id answers."""

    viewed_count: int = Field(description="How many entries this call viewed")
    dismissed_count: int = Field(description="How many ids with no entry this call remembered as dismissed")


class DismissAllAnswer(FrozenModel):
    """What a dismissal of everything listed answers."""

    viewed_count: int = Field(description="How many entries this call viewed")
    is_reset: bool = Field(description="Whether the cursor named another inbox or was ahead of this one")


class EntryView(FrozenModel):
    """An agent message as a listing answers it."""

    notification_id: str = Field(description="The id the sender gave it")
    chat_id: str = Field(description="The chat it came from, or '' for none")
    title: str = Field(description="Its title, possibly empty")
    message: str = Field(description="Its text")
    destination: Mapping[str, str] | None = Field(description="Where clicking it leads, or null")
    sent_at: AnsweredTime = Field(description="When the sender sent it, at most when it was stored")
    stored_at: AnsweredTime = Field(description="When the inbox stored it")
    viewed_at: AnsweredTime | None = Field(description="When it was first viewed, or null while unviewed")


class DismissalView(FrozenModel):
    """A dismissal of an id the inbox holds no entry for, as a listing answers it."""

    notification_id: str = Field(description="The id the owner dismissed")
    dismissed_at: AnsweredTime = Field(description="When it was last dismissed")


class ListAnswer(FrozenModel):
    """What a listing answers: each id changed after the cursor once, as it now stands, oldest change first."""

    entries: tuple[EntryView, ...] = Field(description="Agent messages, as now held")
    dismissals: tuple[DismissalView, ...] = Field(description="Dismissed ids with no entry")
    removals: tuple[str, ...] = Field(description="Ids whose entry or dismissal the inbox deleted")
    next_cursor: str = Field(description="The cursor to list from next")
    has_more: bool = Field(description="Whether a listing from next_cursor would list more now")
    is_reset: bool = Field(description="Whether this lists from the start although a cursor was named")


# What the store keeps on disk under its data directory. Every time carries its offset, so a file holding one that
# does not reads as unreadable rather than failing later arithmetic with aware times.


class EntryMetadata(FrozenModel):
    """What the store keeps in memory of each entry: everything but its text."""

    notification_id: str = Field(description="The id the sender gave it")
    chat_id: str = Field(description="The chat it came from, or '' for none")
    sent_at: AwareDatetime = Field(description="When the sender sent it, at most when it was stored")
    stored_at: AwareDatetime = Field(description="When the inbox stored it")
    viewed_at: AwareDatetime | None = Field(description="When it was first viewed, or None while unviewed")
    arrival_change: int = Field(ge=1, description="The change number its arrival took")
    last_change: int = Field(ge=1, description="The change number of its latest change")


class EntryContent(FrozenModel):
    """An entry's text, read from its file only when a listing answers it."""

    title: str = Field(description="Its title, possibly empty")
    message: str = Field(description="Its text")
    destination: dict[str, str] | None = Field(description="Where clicking it leads, or None")


class StoredEntry(FrozenModel):
    """One entry's file, ``entries/<sha256 of its id, hex>.json``."""

    metadata: EntryMetadata = Field(description="Its id, times and change numbers")
    content: EntryContent = Field(description="Its text")


class ChatReadRecord(FrozenModel):
    """The latest look at one chat the owner reported."""

    chat_id: str = Field(description="The chat looked at")
    looked_at: AwareDatetime = Field(description="The latest time of a look reported")
    reported_at: AwareDatetime = Field(description="When that look was reported")


class ViewReportRecord(FrozenModel):
    """A view reported inside the workspace of an id the inbox held no entry for."""

    notification_id: str = Field(description="The id viewed")
    reported_at: AwareDatetime = Field(description="When it was last reported")


class DismissalRecord(FrozenModel):
    """A dismissal of an id the inbox holds no entry for, listed to clients."""

    notification_id: str = Field(description="The id dismissed")
    change: int = Field(ge=1, description="The change number of its latest dismissal")
    dismissed_at: AwareDatetime = Field(description="When it was last dismissed")


class RemovalRecord(FrozenModel):
    """An entry or dismissal the inbox deleted, listed to clients until the record is forgotten."""

    notification_id: str = Field(description="The id whose entry or dismissal was deleted")
    change: int = Field(ge=1, description="The change number of the removal")
    removed_at: AwareDatetime = Field(description="When it was deleted")


class InboxState(FrozenModel):
    """``state.json``: everything the inbox keeps besides its entries."""

    inbox_id: str = Field(pattern=INBOX_ID_PATTERN, description="Names this inbox in every cursor")
    counter: int = Field(ge=0, description="The highest change number taken when the file was written")
    removal_mark: int = Field(ge=0, description="The highest change number of a removal record forgotten")
    chat_read_by_chat_id: dict[str, ChatReadRecord] = Field(description="The latest reported look at each chat")
    view_report_by_id: dict[str, ViewReportRecord] = Field(description="Views of ids held no entry for")
    dismissal_by_id: dict[str, DismissalRecord] = Field(description="Dismissals of ids held no entry for")
    removal_by_id: dict[str, RemovalRecord] = Field(description="Removals not yet forgotten")
    add_times: tuple[AwareDatetime, ...] = Field(description="When each new entry of the last 24 hours was stored")
