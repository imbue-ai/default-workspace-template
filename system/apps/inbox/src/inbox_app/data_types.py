from collections.abc import Mapping
from datetime import datetime
from datetime import timezone
from typing import Annotated
from typing import Final

from pydantic import Field
from pydantic import PlainSerializer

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


# What the store keeps on disk under its data directory.


class EntryMetadata(FrozenModel):
    """What the store keeps in memory of each entry: everything but its text."""

    notification_id: str = Field(description="The id the sender gave it")
    chat_id: str = Field(description="The chat it came from, or '' for none")
    sent_at: datetime = Field(description="When the sender sent it, at most when it was stored")
    stored_at: datetime = Field(description="When the inbox stored it")
    viewed_at: datetime | None = Field(description="When it was first viewed, or None while unviewed")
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
    looked_at: datetime = Field(description="The latest time of a look reported")
    reported_at: datetime = Field(description="When that look was reported")


class ViewReportRecord(FrozenModel):
    """A view reported inside the workspace of an id the inbox held no entry for."""

    notification_id: str = Field(description="The id viewed")
    reported_at: datetime = Field(description="When it was last reported")


class DismissalRecord(FrozenModel):
    """A dismissal of an id the inbox holds no entry for, listed to clients."""

    notification_id: str = Field(description="The id dismissed")
    change: int = Field(ge=1, description="The change number of its latest dismissal")
    dismissed_at: datetime = Field(description="When it was last dismissed")


class RemovalRecord(FrozenModel):
    """An entry or dismissal the inbox deleted, listed to clients until the record is forgotten."""

    notification_id: str = Field(description="The id whose entry or dismissal was deleted")
    change: int = Field(ge=1, description="The change number of the removal")
    removed_at: datetime = Field(description="When it was deleted")


class InboxState(FrozenModel):
    """``state.json``: everything the inbox keeps besides its entries."""

    inbox_id: str = Field(pattern=INBOX_ID_PATTERN, description="Names this inbox in every cursor")
    counter: int = Field(ge=0, description="The highest change number taken when the file was written")
    removal_mark: int = Field(ge=0, description="The highest change number of a removal record forgotten")
    chat_read_by_chat_id: dict[str, ChatReadRecord] = Field(description="The latest reported look at each chat")
    view_report_by_id: dict[str, ViewReportRecord] = Field(description="Views of ids held no entry for")
    dismissal_by_id: dict[str, DismissalRecord] = Field(description="Dismissals of ids held no entry for")
    removal_by_id: dict[str, RemovalRecord] = Field(description="Removals not yet forgotten")
    add_times: tuple[datetime, ...] = Field(description="When each new entry of the last 24 hours was stored")
