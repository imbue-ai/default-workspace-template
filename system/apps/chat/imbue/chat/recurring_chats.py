"""The recurring chats' pointer file: which chat each key names, and the call in flight on it (spec section 11.1).

A recurring chat is an ordinary chat that a key in this file points at; everything about it that an ordinary chat
does not have lives here, in ``data/.apps/chat/recurring_chats.json`` beside the main chat's pointer.
"""

import json
import os
import re
from abc import ABC
from abc import abstractmethod
from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Any
from typing import Final
from typing import Literal
from typing import Self
from uuid import uuid4

from pydantic import Field
from pydantic import GetCoreSchemaHandler
from pydantic import ValidationError
from pydantic import model_validator
from pydantic_core import CoreSchema
from pydantic_core import core_schema

from imbue.chat.errors import ChatAppError
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel

RECURRING_CHATS_FILENAME: Final[str] = "recurring_chats.json"
RECURRING_CHATS_VERSION: Final[int] = 1
MAX_RECURRING_CHAT_KEY_LENGTH: Final[int] = 128
MAX_ABANDONED_REQUEST_COUNT: Final[int] = 64
RECURRING_CHAT_KEY_PATTERN: Final[re.Pattern[str]] = re.compile(rf"[a-z0-9:_.-]{{1,{MAX_RECURRING_CHAT_KEY_LENGTH}}}")


class InvalidRecurringChatKeyError(ChatAppError, ValueError):
    """A string that is not a key of a recurring chat."""


class RecurringChatKey(str):
    """The name by which a program knows its recurring chat (spec section 4.3); it goes unescaped in a route's path."""

    def __new__(cls, value: str) -> Self:
        if not RECURRING_CHAT_KEY_PATTERN.fullmatch(value):
            raise InvalidRecurringChatKeyError(
                f"key {value!r} must be 1 to {MAX_RECURRING_CHAT_KEY_LENGTH} lower-case letters, digits, "
                "and the characters ':', '-', '_' and '.'"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class RecurringChatsError(RuntimeError):
    """The pointer file could not be read or written."""


class InvalidRecurringChatsError(RecurringChatsError, ValueError):
    """A pointer file whose entries contradict what they say; raised inside validation, so pydantic reports it as a
    ``ValidationError`` and the store's read turns it into an ``UnreadableRecurringChatsError``."""


class UnknownRecurringChatsVersionError(RecurringChatsError):
    """The pointer file is of a version this build does not know, so it is neither read nor overwritten."""


class UnreadableRecurringChatsError(RecurringChatsError):
    """The pointer file cannot be parsed or does not fit the models, so it is neither read nor overwritten."""


class RecurringChatsWriteError(RecurringChatsError, OSError):
    """The pointer file could not be written; the file on disk is as it was."""


class RecurrenceOutcome(LowerCaseStrEnum):
    """How a call of ``newRecurrence`` ended (spec section 4.1), the ``outcome`` of its answer."""

    STARTED = auto()
    REFUSED = auto()
    FAILED = auto()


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


class RecurrenceRecipe(FrozenModel):
    """What the chat app needs to create a recurrence's agent."""

    title: str = Field(description="The chat's title")
    template: CreateTemplate = Field(description="The create template the agent is built from")
    labels: dict[str, str] = Field(description="The labels the agent carries beside the ones the chat app sets")


# What a call in flight carried in builds of this branch before its release, and nothing read.
_FIELDS_NOTHING_READS: Final[frozenset[str]] = frozenset(("interrupt", "account"))


class FailedRecurrenceAnswer(FrozenModel):
    """The answer to a call that failed."""

    outcome: Literal[RecurrenceOutcome.FAILED] = Field(description="Always failed")
    detail: str = Field(description="Why the call failed")


class RecurrenceCallInFlight(FrozenModel):
    """The call now running on a key: what a restart needs to finish or undo it (spec section 6.3)."""

    request_id: str = Field(description="The caller's id for the call")
    handoff_id: str | None = Field(
        description=(
            "The id of the replacement the call wrote into the chat's record; None while the call creates the chat, "
            "which has no record yet"
        )
    )
    next_agent_id: str = Field(description="The id minted for the agent the call creates")
    recipe: RecurrenceRecipe = Field(description="What the call creates the agent from")
    opening_message: str = Field(description="The first message of the recurrence")
    is_busy_replaced: bool = Field(
        description=(
            "Whether the call stopped a busy recurrence, so that a call committed after a restart can still say so "
            "in its answer"
        )
    )
    abandoned_requests: tuple[str, ...] = Field(
        default=(),
        description=(
            "The permission and secret requests pending when the call stopped the previous agent, which its commit "
            "notes as abandoned, and nothing else; empty before the stop, and for a call that creates the chat"
        ),
    )
    failure: FailedRecurrenceAnswer | None = Field(
        default=None,
        description=(
            "The answer of a call answered failed whose undo was left stuck, which the key keeps as its last answer "
            "once the undo is done, whichever process finishes it; None for every other call"
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _drop_the_fields_nothing_reads(cls, data: Any) -> Any:
        """A call written down with ``interrupt`` and ``account`` reads without them."""
        # CLEANUP: drop this once no development workspace holds a pointer file written before the two fields
        # went; no release wrote them.
        if not isinstance(data, dict):
            return data
        return {name: value for name, value in data.items() if name not in _FIELDS_NOTHING_READS}


class StartedRecurrenceAnswer(FrozenModel):
    """The answer to a call that started a recurrence."""

    outcome: Literal[RecurrenceOutcome.STARTED] = Field(description="Always started")
    agent_id: str = Field(description="The recurrence's agent")
    recurrence: int = Field(ge=1, description="The recurrence's number")
    is_chat_created: bool = Field(description="Whether the call created the chat")
    is_busy_replaced: bool = Field(description="Whether the call stopped a busy recurrence")
    opening_event_id: str | None = Field(
        description="The id of the switch event that opens the recurrence, which the chat's transcript holds, or will "
        "hold once the record has moved; None when no agent mngr lists precedes the recurrence's agent: always when "
        "the call created the chat"
    )
    name: str | None = Field(
        default=None,
        description=(
            "The chat's true (canonical) name the answer was given under, so that a repeat can be answered while the "
            "chat app does not track the chat's agent; None in an answer kept with no agent to read it from"
        ),
    )
    display_name: str | None = Field(
        default=None,
        description="The chat's human-readable name the answer was given under; None where the name is",
    )

    @model_validator(mode="after")
    def _check_a_created_chat_agrees_with_the_rest_of_the_answer(self) -> Self:
        if self.is_chat_created and self.opening_event_id is not None:
            raise InvalidRecurringChatsError(
                f"a started answer that created the chat has opening_event_id {self.opening_event_id!r}: only a "
                "recurrence of a chat that already existed opens on an event"
            )
        if self.is_chat_created and self.recurrence != 1:
            raise InvalidRecurringChatsError(
                f"a started answer that created the chat has recurrence {self.recurrence}"
            )
        if self.is_chat_created and self.is_busy_replaced:
            raise InvalidRecurringChatsError("a started answer that created the chat has is_busy_replaced true")
        return self


class FinishedRecurrenceRequest(FrozenModel):
    """The last finished call on a key and its answer, so that a repeat of it gets the same answer."""

    request_id: str = Field(description="The caller's id for the call")
    answer: StartedRecurrenceAnswer | FailedRecurrenceAnswer = Field(
        discriminator="outcome", description="The answer the call got; a refusal is never stored"
    )


class RecurringChatEntry(FrozenModel):
    """What the pointer file keeps for one key."""

    chat_id: ChatId = Field(description="The chat the key points at")
    recurrence: int = Field(
        ge=0, description="The number of the chat's current recurrence; 0 while the key's first call creates the chat"
    )
    started_at: datetime | None = Field(description="When the current recurrence began")
    last_request: FinishedRecurrenceRequest | None = Field(description="The last finished call, or None")
    in_flight: RecurrenceCallInFlight | None = Field(description="The call now running, or None")
    abandoned_requests: tuple[str, ...] = Field(
        max_length=MAX_ABANDONED_REQUEST_COUNT,
        description="The permission requests still pending when the recurrence that made them was replaced",
    )

    @model_validator(mode="after")
    def _check_the_recurrence_agrees_with_its_start_and_its_call(self) -> Self:
        """Recurrence 0 is the key's first call, still creating the chat: it has no start yet."""
        if self.recurrence == 0 and self.started_at is not None:
            raise InvalidRecurringChatsError(
                f"chat {self.chat_id}: recurrence 0 has not started, but started_at is {self.started_at}"
            )
        if self.recurrence == 0 and self.in_flight is None:
            raise InvalidRecurringChatsError(f"chat {self.chat_id}: recurrence 0 has no call in flight to create it")
        if self.recurrence >= 1 and self.started_at is None:
            raise InvalidRecurringChatsError(f"chat {self.chat_id}: recurrence {self.recurrence} has no started_at")
        if self.in_flight is not None and (self.in_flight.handoff_id is None) != (self.recurrence == 0):
            raise InvalidRecurringChatsError(
                f"chat {self.chat_id}: the call in flight on recurrence {self.recurrence} has handoff_id "
                f"{self.in_flight.handoff_id!r}, but a call names a replacement exactly when the chat exists"
            )
        return self


class RecurringChatsFile(FrozenModel):
    """The whole pointer file."""

    version: int = Field(
        default=RECURRING_CHATS_VERSION,
        ge=RECURRING_CHATS_VERSION,
        le=RECURRING_CHATS_VERSION,
        description="The on-disk shape the file was written with",
    )
    chats: dict[RecurringChatKey, RecurringChatEntry] = Field(default_factory=dict, description="Each key's entry")

    @model_validator(mode="after")
    def _check_no_two_keys_point_at_one_chat(self) -> Self:
        """Everything that asks whether a chat is recurring, and under which key, assumes one key per chat."""
        key_by_chat_id: dict[ChatId, RecurringChatKey] = {}
        for key, entry in self.chats.items():
            other_key = key_by_chat_id.setdefault(entry.chat_id, key)
            if other_key != key:
                raise InvalidRecurringChatsError(f"keys {other_key!r} and {key!r} both point at chat {entry.chat_id}")
        return self

    def key_for_chat(self, chat_id: ChatId) -> RecurringChatKey | None:
        """The key that points at the chat, or None for a chat that is not recurring."""
        return next((key for key, entry in self.chats.items() if entry.chat_id == chat_id), None)

    def with_entry(self, key: RecurringChatKey, entry: RecurringChatEntry) -> "RecurringChatsFile":
        """The file with the key's entry set; raises ``ValidationError`` when another key points at its chat."""
        # Built anew rather than copied, because a copy skips the validators.
        return RecurringChatsFile(version=self.version, chats={**self.chats, key: entry})

    def without_key(self, key: RecurringChatKey) -> "RecurringChatsFile":
        """The file with no entry for the key; the same file when it had none."""
        return RecurringChatsFile(
            version=self.version, chats={other: entry for other, entry in self.chats.items() if other != key}
        )


class RecurringChatsStore(MutableModel, ABC):
    """Where the chat app keeps the pointer file; its caller holds the manager's lock."""

    @abstractmethod
    def read(self) -> RecurringChatsFile:
        """The whole file, a missing one being version 1 with no chats; raises ``RecurringChatsError`` for one this
        build cannot read."""

    @abstractmethod
    def write(self, recurring_chats: RecurringChatsFile) -> None:
        """Replace the whole file; raises ``RecurringChatsError``, and changes nothing, when the file there cannot be
        read or the new one cannot be written."""


class InMemoryRecurringChatsStore(RecurringChatsStore):
    """The pointer file held in memory, for tests."""

    recurring_chats: RecurringChatsFile = Field(default_factory=RecurringChatsFile, description="The file")

    def read(self) -> RecurringChatsFile:
        return self.recurring_chats

    def write(self, recurring_chats: RecurringChatsFile) -> None:
        self.recurring_chats = recurring_chats


def _parse_recurring_chats(payload: str, path: Path) -> RecurringChatsFile:
    """Raises ``UnknownRecurringChatsVersionError`` for a file of a newer version, and
    ``UnreadableRecurringChatsError`` for one that is not JSON or does not fit the models."""
    try:
        raw = json.loads(payload)
    except json.JSONDecodeError as e:
        raise UnreadableRecurringChatsError(f"the recurring chats file at {path} is not valid JSON: {e}") from e
    if not isinstance(raw, dict):
        raise UnreadableRecurringChatsError(f"the recurring chats file at {path} is not an object")
    version = raw.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise UnreadableRecurringChatsError(f"the recurring chats file at {path} has no numeric version: {version!r}")
    if version > RECURRING_CHATS_VERSION:
        raise UnknownRecurringChatsVersionError(
            f"the recurring chats file at {path} is version {version}, but this build knows {RECURRING_CHATS_VERSION}"
        )
    try:
        return RecurringChatsFile.model_validate(raw)
    except ValidationError as e:
        raise UnreadableRecurringChatsError(f"the recurring chats file at {path} does not fit: {e}") from e


class FileRecurringChatsStore(RecurringChatsStore):
    """The pointer file on disk."""

    path: Path = Field(frozen=True, description="The file")

    def read(self) -> RecurringChatsFile:
        if not self.path.exists():
            return RecurringChatsFile()
        try:
            payload = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise UnreadableRecurringChatsError(f"the recurring chats file at {self.path} cannot be read: {e}") from e
        return _parse_recurring_chats(payload, self.path)

    def write(self, recurring_chats: RecurringChatsFile) -> None:
        # A file this build cannot read is never replaced: another build, or the user, may still need what it holds.
        self.read()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise RecurringChatsWriteError(f"the recurring chats file at {self.path} could not be written: {e}") from e
        payload = json.dumps(recurring_chats.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
        temp_path = self.path.with_name(f"{self.path.name}.tmp-{uuid4().hex}")
        try:
            temp_path.write_text(payload, encoding="utf-8")
            os.replace(temp_path, self.path)
        except OSError as e:
            temp_path.unlink(missing_ok=True)
            raise RecurringChatsWriteError(f"the recurring chats file at {self.path} could not be written: {e}") from e
