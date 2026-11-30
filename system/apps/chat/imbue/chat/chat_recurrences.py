"""``newRecurrence``: the call a program makes to start the next fresh-context stretch of its recurring chat, and
the answers it gets (spec section 4.1).

The manager holds the state: its lock, the pointer file's copy, and the calls running in this process.
"""

from collections.abc import Callable
from datetime import datetime
from enum import auto
from functools import cached_property
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field
from pydantic import computed_field

from imbue.chat.errors import ChatAppError
from imbue.chat.models import AgentCreationError
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import RecurrenceId
from imbue.chat.primitives import recurrence_id_of_first_agent
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import FinishedRecurrenceRequest
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

logger = _loguru_logger

# What a failed answer says when the create that failed left no reason of its own.
_NO_REASON_GIVEN_DETAIL: Final[str] = "The chat could not be created."
_OPENING_MESSAGE_NOT_TAKEN_DETAIL: Final[str] = "The chat's agent did not take the opening message."


class InvalidRecurrenceRequestError(ChatAppError, ValueError):
    """A request the chat app cannot read at all (spec section 4.3): nothing was looked at, and no answer is due."""


class RecurrenceInterruptedError(ChatAppError, RuntimeError):
    """The chat app's stop cut the call short: what it did was undone, and it has no answer. Its caller, whose
    connection drops with the chat app, repeats the request."""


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
    opening_message: str = Field(min_length=1, description="The first message of the recurrence, delivered as written")
    request_id: str = Field(
        min_length=1, description="The caller's id for the call; a repeat of it gets the first answer"
    )
    interrupt: bool = Field(description="Whether the call may stop a busy recurrence")
    account: str | None = Field(description="The account the recurrence runs on, or None when the call names none")


class RecurrenceStarted(FrozenModel):
    """The call started a recurrence, whose agent has accepted the opening message."""

    chat_id: ChatId = Field(description="The recurring chat")
    name: str = Field(description="The chat's true (canonical) name")
    display_name: str = Field(description="The chat's human-readable name")
    answer: StartedRecurrenceAnswer = Field(description="What the pointer file keeps of the answer")

    @computed_field
    @cached_property
    def recurrence_id(self) -> RecurrenceId:
        """The recurrence's id, from its agent's: the pointer file keeps no more than the agent's id."""
        return recurrence_id_of_first_agent(self.answer.agent_id)


class RecurrenceFailed(FrozenModel):
    """The recurrence did not start, and what the call did has been undone."""

    answer: FailedRecurrenceAnswer = Field(description="What the pointer file keeps of the answer")


class RecurrenceRefused(FrozenModel):
    """The call was refused before anything was touched: the chat, if there is one, is exactly as it was."""

    reason: RecurrenceRefusalReason = Field(description="The code a caller branches on")
    detail: str = Field(description="A sentence for a log")


type RecurrenceAnswer = RecurrenceStarted | RecurrenceRefused | RecurrenceFailed

# How a call that started no recurrence ends for its callers: answered ``failed``, or, when it is the chat app's stop
# that cut it short, given the error and no answer.
type UnstartedRecurrenceEnding = RecurrenceFailed | RecurrenceInterruptedError


@pure
def entry_of_first_call_in_flight(call: RecurrenceCall, chat_id: ChatId) -> RecurringChatEntry:
    """A key's entry while its first call creates the chat: no recurrence has started, and the chat's first agent,
    which carries the chat's id, is the one the call creates."""
    return RecurringChatEntry(
        chat_id=chat_id,
        recurrence=0,
        started_at=None,
        last_request=None,
        in_flight=RecurrenceCallInFlight(
            request_id=call.request_id,
            handoff_id=None,
            next_agent_id=str(chat_id),
            recipe=call.recipe,
            opening_message=call.opening_message,
            account=call.account,
            interrupt=call.interrupt,
            is_busy_replaced=False,
        ),
        abandoned_requests=(),
    )


@pure
def entry_of_first_recurrence_started(
    request_id: str, started: RecurrenceStarted, started_at: datetime
) -> RecurringChatEntry:
    """A key's entry once the call that created its chat has been answered: recurrence 1, nothing in flight."""
    return RecurringChatEntry(
        chat_id=started.chat_id,
        recurrence=started.answer.recurrence,
        started_at=started_at,
        last_request=FinishedRecurrenceRequest(request_id=request_id, answer=started.answer),
        in_flight=None,
        abandoned_requests=(),
    )


@pure
def _failed_first_call_detail(outcome: ChatCreationOutcome | None) -> str:
    """Why a call that would have created its key's chat failed, as its answer says it."""
    if outcome is None:
        return _NO_REASON_GIVEN_DETAIL
    if outcome.is_created:
        return _OPENING_MESSAGE_NOT_TAKEN_DETAIL
    return outcome.error or _NO_REASON_GIVEN_DETAIL


class RecurrenceDeps(FrozenModel):
    """What the runner needs from the manager, bound once."""

    model_config = {"arbitrary_types_allowed": True}

    shutdown_event: ShutdownEvent
    # The manager's chat create, from the call's recipe and under the id minted for the chat.
    create_chat: Callable[[RecurrenceCall, ChatId], None]
    # Wait, with no bound, until the chat's create has settled.
    wait_for_chat_creation: Callable[[ChatId], ChatCreationOutcome | None]
    # Stamp the chat as just messaged, as a send to it does: the opening message is one.
    record_message_sent: Callable[[ChatId], None]
    # Close the call of the given request id as started, and answer it under the names the chat then has: the key's
    # entry on its new recurrence, with the answer kept for a repeat.
    close_started: Callable[[RecurringChatKey, str, ChatId, StartedRecurrenceAnswer], None]
    # Remove what the create of a key's first chat left: its agent, its provisional chat and its folder. False
    # when the agent could not be destroyed, and so lives on.
    discard_created_chat: Callable[[ChatId], bool]
    # Close a call whose create was undone, and end it for its callers: the key has no entry again, and no answer
    # is stored.
    close_undone_first_call: Callable[[RecurringChatKey, UnstartedRecurrenceEnding], None]
    # End a call whose undo failed for its callers, and leave its entry in flight, which keeps the key naming the
    # agent that lives on.
    leave_first_call_in_flight: Callable[[RecurringChatKey, UnstartedRecurrenceEnding], None]


class RecurrenceRunner:
    """Orders the steps of one call and answers it, each through the manager's callables. Those take the manager's
    lock, so no step may be called with that lock held."""

    _deps: RecurrenceDeps

    @classmethod
    def build(cls, deps: RecurrenceDeps) -> "RecurrenceRunner":
        runner = cls.__new__(cls)
        runner._deps = deps
        return runner

    def create_recurring_chat(self, key: RecurringChatKey, call: RecurrenceCall, chat_id: ChatId) -> None:
        """Create the chat of a key that has none, which is its recurrence 1 (spec section 5.1), and answer the call.

        The recurrence has started once the agent exists and has taken the opening message. Anything less is
        undone: no chat exists, the key has no entry, and no answer is kept, so a repeat of the request tries
        again. An undo the chat app's own stop caused is not answered as a failure.
        """
        try:
            self._deps.create_chat(call, chat_id)
        except (AgentCreationError, OSError) as e:
            logger.warning("Recurring chat {}: the create of its chat {} could not start: {}", key, chat_id, e)
            self._undo_first_call(key, chat_id, str(e))
            return
        outcome = self._deps.wait_for_chat_creation(chat_id)
        if outcome is None or not outcome.is_created or not outcome.is_first_message_delivered:
            self._undo_first_call(key, chat_id, _failed_first_call_detail(outcome))
            return
        answer = StartedRecurrenceAnswer(
            outcome=RecurrenceOutcome.STARTED,
            agent_id=str(chat_id),
            recurrence=1,
            is_chat_created=True,
            is_busy_replaced=False,
            opening_event_id=None,
        )
        self._deps.record_message_sent(chat_id)
        self._deps.close_started(key, call.request_id, chat_id, answer)

    def _undo_first_call(self, key: RecurringChatKey, chat_id: ChatId, detail: str) -> None:
        """Undo a call that would have created its key's chat, and answer it ``failed`` with ``detail``; or give its
        callers no answer, when it is the chat app's stop that cut the call short.

        An undo that could not destroy the agent leaves the call in flight (spec section 6.2): the key goes on
        naming the agent, and refuses every call until that agent is settled.
        """
        ending: UnstartedRecurrenceEnding = (
            RecurrenceInterruptedError("The chat app stopped while the recurrence was starting")
            if self._deps.shutdown_event.is_set()
            else RecurrenceFailed(answer=FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail=detail))
        )
        if self._deps.discard_created_chat(chat_id):
            self._deps.close_undone_first_call(key, ending)
        else:
            self._deps.leave_first_call_in_flight(key, ending)
