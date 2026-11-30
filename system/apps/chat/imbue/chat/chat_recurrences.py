"""``newRecurrence``: the call a program makes to start the next fresh-context stretch of its recurring chat, and
the answers it gets (spec section 4.1).

The manager holds the state: its lock, the pointer file's copy, and the calls running in this process.
"""

from collections.abc import Callable
from enum import auto

from pydantic import Field

from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import CreatedChat
from imbue.chat.primitives import ChatId
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel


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


class RecurrenceCall(FrozenModel):
    """One call of ``newRecurrence`` on a key: every argument but the key."""

    recipe: RecurrenceRecipe = Field(description="What the recurrence's agent is created from")
    opening_message: str = Field(description="The first message of the recurrence, delivered as written")
    request_id: str = Field(description="The caller's id for the call; a repeat of it gets the first answer")
    interrupt: bool = Field(description="Whether the call may stop a busy recurrence")
    account: str | None = Field(description="The account the recurrence runs on, or None when the call names none")


class RecurrenceStarted(FrozenModel):
    """The call started a recurrence, whose agent has accepted the opening message."""

    chat_id: ChatId = Field(description="The recurring chat")
    name: str = Field(description="The chat's true (canonical) name")
    display_name: str = Field(description="The chat's human-readable name")
    answer: StartedRecurrenceAnswer = Field(description="What the pointer file keeps of the answer")


class RecurrenceDeps(FrozenModel):
    """What the runner needs from the manager, bound once."""

    model_config = {"arbitrary_types_allowed": True}

    # The manager's chat create, from the call's recipe and under the id minted for the chat.
    create_chat: Callable[[RecurrenceCall, ChatId], CreatedChat]
    # Wait, with no bound, until the chat's create has settled.
    wait_for_chat_creation: Callable[[ChatId], ChatCreationOutcome | None]
    # Close the call of the given request id as started: the key's entry on its new recurrence, the answer kept.
    close_started: Callable[[RecurringChatKey, str, RecurrenceStarted], None]


class RecurrenceRunner:
    """Orders the steps of one call. The manager's callables take the manager's lock, so no step may be called with
    that lock held."""

    _deps: RecurrenceDeps

    @classmethod
    def build(cls, deps: RecurrenceDeps) -> "RecurrenceRunner":
        runner = cls.__new__(cls)
        runner._deps = deps
        return runner

    def create_recurring_chat(self, key: RecurringChatKey, call: RecurrenceCall, chat_id: ChatId) -> RecurrenceStarted:
        """Create the chat of a key that has none, which is its recurrence 1 (spec section 5.1)."""
        created = self._deps.create_chat(call, chat_id)
        self._deps.wait_for_chat_creation(chat_id)
        started = RecurrenceStarted(
            chat_id=created.chat_id,
            name=created.name,
            display_name=created.display_name,
            answer=StartedRecurrenceAnswer(
                outcome=RecurrenceOutcome.STARTED,
                agent_id=str(created.chat_id),
                recurrence=1,
                is_chat_created=True,
                is_busy_replaced=False,
                opening_event_id=None,
            ),
        )
        self._deps.close_started(key, call.request_id, started)
        return started
