"""``newRecurrence``: the call a program makes to start the next fresh-context stretch of its recurring chat, and
the answers it gets (spec section 4.1).

The manager holds the state: its lock, the pointer file's copy, and the calls running in this process.
"""

from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from enum import auto
from functools import cached_property
from typing import Any
from typing import Final
from typing import Self
from typing import assert_never

from loguru import logger as _loguru_logger
from pydantic import Field
from pydantic import computed_field
from pydantic import model_validator

from imbue.chat.accounts import Account
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.chat_handoffs import HandoffCancelledError
from imbue.chat.chat_handoffs import HeldSendDelivery
from imbue.chat.chat_handoffs import ReplacementDeps
from imbue.chat.chat_handoffs import ReplacementStepError
from imbue.chat.chat_handoffs import ReplacementSteps
from imbue.chat.chat_handoffs import SuccessorAccountError
from imbue.chat.chat_handoffs import SuccessorCreation
from imbue.chat.chat_handoffs import SuccessorModelError
from imbue.chat.chat_handoffs import SuccessorUntrackedError
from imbue.chat.chat_handoffs import deliver_held_send
from imbue.chat.chat_handoffs import is_genuine_user_turn
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatHandoffRecord
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_records import ChatRecordError
from imbue.chat.chat_transcript import agent_switch_event_id
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.errors import ChatAppError
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.message_display import split_background_task_reports
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentDestroyError
from imbue.chat.models import AgentStateItem
from imbue.chat.models import AgentStopError
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import HandoffPhase
from imbue.chat.models import HeldSend
from imbue.chat.models import HeldSendOrigin
from imbue.chat.models import ModelPick
from imbue.chat.models import RecurrenceMembership
from imbue.chat.models import SummaryOutcome
from imbue.chat.naming import canonical_agent_name
from imbue.chat.naming import first_free_title
from imbue.chat.naming import is_name_conflict
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatStatus
from imbue.chat.primitives import RecurrenceId
from imbue.chat.primitives import recurrence_id_of_first_agent
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import FinishedRecurrenceRequest
from imbue.chat.recurring_chats import MAX_ABANDONED_REQUEST_COUNT
from imbue.chat.recurring_chats import RecurrenceCallInFlight
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurrenceRefusalReason
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import RecurringChatsError
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure

logger = _loguru_logger

# What a failed answer says when the create that failed left no reason of its own.
_NO_REASON_GIVEN_DETAIL: Final[str] = "The chat could not be created."
_OPENING_MESSAGE_NOT_TAKEN_DETAIL: Final[str] = "The chat's agent did not take the opening message."
_CHAT_DELETED_DETAIL: Final[str] = "The chat was deleted while its recurrence was starting."
# How long a call waits, once mngr reports its opening message delivered, for the agent's transcript to show the
# message taken as a user turn: the agent has accepted it then, and not before (spec section 5.2, step 7). A real
# Claude shows it within a second; the margin is wide because the undo of a call that runs out destroys an agent
# that may have begun the work.
OPENING_ACCEPTANCE_SECONDS: Final[float] = 120.0
_OPENING_ACCEPTANCE_POLL_SECONDS: Final[float] = 0.25
# The name the previous agent is moved aside to while the next one is created under the chat's name.
_SWAP_NAME_PREFIX: Final[str] = "recurrence-swap-"
_SWAP_NAME_HANDOFF_ID_LENGTH: Final[int] = 8
_RECURRENCE_OPERATION: Final[str] = "Recurrence"
# A busy chat is refused, unless the call may interrupt it (spec section 6.1).
_BUSY_STATUSES: Final[frozenset[ChatStatus]] = frozenset(
    (ChatStatus.WORKING, ChatStatus.BACKGROUND, ChatStatus.ATTENTION)
)


class InvalidRecurrenceRequestError(ChatAppError, ValueError):
    """A request the chat app cannot read at all (spec section 4.3): nothing was looked at, and no answer is due."""


class RecurrenceInterruptedError(ChatAppError, RuntimeError):
    """The chat app's stop cut the call short: what it did was undone, and it has no answer. Its caller, whose
    connection drops with the chat app, repeats the request."""


class RecurrenceNotReadyError(ChatAppError, RuntimeError):
    """The chat app's view of mngr's agents is not ready for the call: it does not track the agent the key's chat runs
    on. Nothing was touched, and the caller asks again, as it does before mngr's agents are read."""

    def __init__(self, chat_id: ChatId) -> None:
        self.chat_id = chat_id
        super().__init__(f"The chat app does not track yet the agent chat {chat_id} runs on; try again shortly.")


class RunnersNotEndedError(ChatAppError, RuntimeError):
    """The chat's background tasks could not be ended, so one may still run and report into the next recurrence."""


class RecurrenceCall(FrozenModel):
    """One call of ``newRecurrence`` on a key: every argument but the key."""

    recipe: RecurrenceRecipe = Field(description="What the recurrence's agent is created from")
    opening_message: str = Field(min_length=1, description="The first message of the recurrence, delivered as written")
    request_id: str = Field(
        min_length=1, description="The caller's id for the call; a repeat of it gets the first answer"
    )
    interrupt: bool = Field(description="Whether the call may stop a busy recurrence")
    account: str | None = Field(description="The account the recurrence runs on, or None when the call names none")
    # CLEANUP: drop adopt_chat_id, and the take-up it asks for, once the oldest release the desktop app updates in
    # place carries newRecurrence (spec section 13.4): a routine that has not run once by then gets a new chat.
    adopt_chat_id: ChatId | None = Field(
        default=None,
        description="An ordinary chat to enter under the key when the key has no chat (spec section 5.3); else None",
    )


class UnnamedStartedAnswerError(ChatAppError, ValueError):
    """A ``started`` answer given under no name of the chat's."""


class RecurrenceStarted(FrozenModel):
    """The call started a recurrence, whose agent has accepted the opening message."""

    chat_id: ChatId = Field(description="The recurring chat")
    answer: StartedRecurrenceAnswer = Field(
        description="What the pointer file keeps of the answer, the chat's names it is given under included"
    )

    @model_validator(mode="after")
    def _check_the_answer_carries_the_chats_names(self) -> Self:
        if self.answer.name is None or self.answer.display_name is None:
            raise UnnamedStartedAnswerError(f"the started answer for chat {self.chat_id} carries no name")
        return self

    @property
    def name(self) -> str:
        """The chat's true (canonical) name."""
        assert self.answer.name is not None, "checked at construction"
        return self.answer.name

    @property
    def display_name(self) -> str:
        """The chat's human-readable name."""
        assert self.answer.display_name is not None, "checked at construction"
        return self.answer.display_name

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
def _first_agent_not_accepting_detail(reason: str) -> str:
    """Why a key's first call failed when its agent did not accept the opening message."""
    return f"The chat's agent did not accept the opening message: {reason}"


@pure
def _failed_first_call_detail(outcome: ChatCreationOutcome | None) -> str:
    """Why a call that would have created its key's chat failed, as its answer says it."""
    if outcome is None:
        return _NO_REASON_GIVEN_DETAIL
    if outcome.is_created:
        return _OPENING_MESSAGE_NOT_TAKEN_DETAIL
    return outcome.error or _NO_REASON_GIVEN_DETAIL


@pure
def opening_message_turn(events: Sequence[dict[str, Any]], opening_message: str) -> dict[str, Any] | None:
    """The turn in which an agent took the opening message: the first genuine user turn carrying it; None when it has
    not taken it. It is the one test of whether a recurrence has started, for a call that waits on its agent and for
    a call a restart settles, and ``opening_taken_at`` dates the recurrence by the turn (spec sections 5.2, step 7,
    and 6.3).

    The words are compared and not the spacing between them: Claude records a slash command as ``/name args``,
    dropping the blank line an update's opening message puts after the command."""
    words = opening_message.split()
    return next(
        (
            event
            for event in events
            if is_genuine_user_turn(event) and str(event.get("content") or "").split() == words
        ),
        None,
    )


@pure
def opening_taken_at(events: Sequence[dict[str, Any]], opening_message: str, read_at: datetime) -> datetime | None:
    """When the agent took the opening message, which is when its recurrence began: the time the harness wrote on
    the turn ``opening_message_turn`` finds, or, for a turn with no time that can be read, ``read_at``, when the chat
    app read ``events`` from the transcript and found the turn. None when the agent has not taken it. A call that
    waits on its agent and a call a restart settles both date the recurrence by it."""
    turn = opening_message_turn(events, opening_message)
    if turn is None:
        return None
    epoch = parse_iso_timestamp_to_epoch(turn.get("timestamp"))
    return datetime.fromtimestamp(epoch, timezone.utc) if epoch is not None else read_at


class OpeningMissed(LowerCaseStrEnum):
    """How a call's wait for its agent to take the opening message ended, when it did not take it."""

    # The bound ran out, or the chat app is stopping.
    NOT_TAKEN = auto()
    # mngr no longer lists the agent: the chat was deleted under the call.
    AGENT_GONE = auto()


# How the wait for the opening ends: when the agent took it, by ``opening_taken_at``, or why it did not.
type OpeningWaitEnding = datetime | OpeningMissed


class ReplacementStep(LowerCaseStrEnum):
    """The step of a replacement that failed, which its failure's sentence names."""

    END_RUNNERS = auto()
    STOP = auto()
    ABANDONED_REQUESTS = auto()
    RENAME = auto()
    CREATE = auto()
    ACCOUNT = auto()
    TRACK = auto()
    MODEL = auto()
    OPENING_MESSAGE = auto()
    OPENING_ACCEPTANCE = auto()


@pure
def replacement_failure_detail(step: ReplacementStep, reason: str, model_pick: ModelPick | None) -> str:
    """The sentence a failed replacement answers with: which step failed and why, and for a setting the next agent
    refused, the setting (spec section 6.2)."""
    match step:
        case ReplacementStep.END_RUNNERS:
            return f"The chat's background tasks could not be ended: {reason}"
        case ReplacementStep.STOP:
            return f"The chat's previous agent could not be stopped: {reason}"
        case ReplacementStep.ABANDONED_REQUESTS:
            return f"The requests the chat's previous agent left pending could not be written down: {reason}"
        case ReplacementStep.RENAME:
            return f"The chat's previous agent could not be moved aside for the next one: {reason}"
        case ReplacementStep.CREATE:
            return f"The chat's next agent could not be created: {reason}"
        case ReplacementStep.ACCOUNT:
            return f"The account the chat's next agent was to run on is gone: {reason}"
        case ReplacementStep.TRACK:
            return f"The chat's next agent was not tracked: {reason}"
        case ReplacementStep.MODEL:
            setting = (
                "its model"
                if model_pick is None
                else f"the model {model_pick.model_id} (effort {model_pick.effort or 'default'}, "
                f"fast mode {'on' if model_pick.fast else 'off'})"
            )
            return f"The chat's next agent refused {setting}: {reason}"
        case ReplacementStep.OPENING_MESSAGE:
            return f"The chat's next agent did not take the opening message: {reason}"
        case ReplacementStep.OPENING_ACCEPTANCE:
            return f"The chat's next agent did not accept the opening message: {reason}"
        case _ as unreachable:
            assert_never(unreachable)


class ReplacementCheck(FrozenModel):
    """What the checks of a call that replaces a chat's agent read, taken in the hold of the lock that admits it."""

    is_room: bool = Field(description="Whether the chat's active agent is a room")
    converging_detail: str | None = Field(
        description="What the switch in flight on the chat tells a verb it refuses, or None when there is none"
    )
    status: ChatStatus = Field(description="The chat's status, as its snapshot reports it")
    interrupt: bool = Field(description="Whether the call may stop a busy recurrence")
    account_refusal: RecurrenceRefused | None = Field(
        description="Why the account the next agent would run on cannot run it, or None when it can"
    )


@pure
def is_busy_status(status: ChatStatus) -> bool:
    return status in _BUSY_STATUSES


@pure
def replacement_refusal(check: ReplacementCheck) -> RecurrenceRefused | None:
    """The refusal of a call that replaces a chat's agent, or None when it may go ahead (spec section 6.1).

    When several hold, the first wins: what the chat is, then what it is doing, then where the next agent would run.
    """
    if check.is_room:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.ROOM, detail="The chat is a room, which has no agent to replace"
        )
    if check.converging_detail is not None:
        return RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING, detail=check.converging_detail)
    if is_busy_status(check.status) and not check.interrupt:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.BUSY, detail=f"The chat is busy ({check.status.value})"
        )
    return check.account_refusal


class TakeUpCheck(FrozenModel):
    """What the check of a chat a call names to take up reads, in the hold of the lock that admits the call."""

    is_listed: bool = Field(
        description="Whether the chat app lists the chat as an agent's chat, which a chat being created, an archived "
        "member's id and the workspace's services agent are not"
    )
    is_room: bool = Field(description="Whether the chat's active agent is a room")
    is_main_chat: bool = Field(description="Whether the chat is the workspace's main chat")
    other_key: RecurringChatKey | None = Field(description="The key that points at the chat already, or None")


@pure
def take_up_refusal(chat_id: ChatId, check: TakeUpCheck) -> RecurrenceRefused | None:
    """The refusal of a chat a call names to take up that waiting would not cure, or None when the call may go on as
    one that replaces the chat's agent (spec section 5.3)."""
    if not check.is_listed:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.NOT_ADOPTABLE, detail=f"Chat {chat_id} is not a chat this chat app lists"
        )
    if check.is_room:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.NOT_ADOPTABLE, detail=f"Chat {chat_id} is a room, which has no agent"
        )
    if check.is_main_chat:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.NOT_ADOPTABLE, detail=f"Chat {chat_id} is the workspace's main chat"
        )
    if check.other_key is not None:
        return RecurrenceRefused(
            reason=RecurrenceRefusalReason.NOT_ADOPTABLE,
            detail=f"Chat {chat_id} is the recurring chat {check.other_key} already",
        )
    return None


@pure
def swap_name(handoff_id: str) -> str:
    """The temporary name of a replacement's previous agent, from which a restart can tell the replacement."""
    return f"{_SWAP_NAME_PREFIX}{handoff_id[:_SWAP_NAME_HANDOFF_ID_LENGTH]}"


@pure
def opening_message_id(request_id: str) -> str:
    """The send-time id a replacement's opening message is delivered under."""
    return f"recurrence-{request_id}"


@pure
def replacement_handoff_record(
    handoff_id: str,
    request_id: str,
    started_at: datetime,
    account: Account,
    harness: HarnessType,
    retiring: ChatAgentEntry,
    next_agent_id: str,
    chat_name: str,
    chat_title: str,
    project_label: str,
) -> ChatHandoffRecord:
    """The record's entry for a call in flight: a replacement that starts fresh, past the point a user can call it
    off, holding nothing: what an older build finishes cleanly after a rollback (spec section 6.4)."""
    return ChatHandoffRecord(
        handoff_id=handoff_id,
        phase=HandoffPhase.SWITCHING,
        started_at=started_at,
        target_lane=account.lane,
        target_account_id=account.id,
        target_harness=harness,
        trigger_message_id=opening_message_id(request_id),
        trigger_text="",
        retiring_seq=retiring.seq,
        next_agent_id=next_agent_id,
        next_seq=retiring.seq + 1,
        chat_name=chat_name,
        chat_title=chat_title,
        project_label=project_label,
        summary_outcome=SummaryOutcome.SKIPPED,
        is_fresh_start=True,
    )


@pure
def replacement_of_committed_call(
    handoff_id: str,
    request_id: str,
    retiring: ChatAgentEntry,
    successor: ChatAgentEntry,
    chat_name: str,
    chat_title: str,
    project_label: str,
) -> ChatHandoffRecord:
    """The record's entry of a call whose commit moved the record onto the next agent and then cleared the entry, once
    the sends it held were delivered, while the pointer file could not be closed: rebuilt from the
    record's two agents and the names the next agent has, for a restart to finish the commit."""
    return ChatHandoffRecord(
        handoff_id=handoff_id,
        phase=HandoffPhase.SWITCHING,
        started_at=successor.started_at,
        target_lane=successor.lane,
        target_account_id=successor.account_id,
        target_harness=successor.harness,
        trigger_message_id=opening_message_id(request_id),
        trigger_text="",
        retiring_seq=retiring.seq,
        next_agent_id=successor.agent_id,
        next_seq=successor.seq,
        chat_name=chat_name,
        chat_title=chat_title,
        project_label=project_label,
        summary_outcome=SummaryOutcome.SKIPPED,
        is_fresh_start=True,
    )


class NextAgentNames(FrozenModel):
    """The names a replacement's next agent is created under, and whether its previous agent makes way first."""

    chat_name: str = Field(description="The mngr name the next agent is created under")
    chat_title: str = Field(description="The chat's title, which the next agent carries as its display name")
    is_previous_agent_renamed_aside: bool = Field(
        description="Whether the previous agent holds the next agent's name, and is renamed aside to free it"
    )


@pure
def next_agent_names(previous_name: str, title: str, taken_names: Sequence[str]) -> NextAgentNames:
    """The next agent takes the chat's name, which the previous agent holds when the chat app named it (spec section
    5.2, step 4). A chat taken up runs on an agent named otherwise, and its next agent is named after the chat's
    title, with the first free number when one of ``taken_names`` holds it (spec section 5.3)."""
    if is_name_conflict(canonical_agent_name(title), (previous_name,)):
        return NextAgentNames(chat_name=previous_name, chat_title=title, is_previous_agent_renamed_aside=True)
    free_title = first_free_title(title, taken_names)
    chat_name = canonical_agent_name(free_title)
    return NextAgentNames(
        chat_name=chat_name,
        chat_title=free_title,
        is_previous_agent_renamed_aside=is_name_conflict(chat_name, (previous_name,)),
    )


def recurrence_of_chat_taken_up(listed_agents: Sequence[AgentStateItem]) -> int:
    """The recurrence a chat taken up is entered as: the highest number among its agents that mngr still lists, which
    a chat whose key was removed carries, else 1 (spec section 5.3)."""
    numbers = [
        membership.recurrence_seq
        for agent in listed_agents
        if (membership := recurrence_membership_of_labels(agent.id, agent.labels)) is not None
    ]
    return max(numbers, default=1)


def current_recurrence_id(chat_id: ChatId, listed_members: Sequence[AgentStateItem]) -> RecurrenceId:
    """The id of a chat's current recurrence, carried forward through its agents that mngr still lists, in order: an
    agent with no id belongs to the recurrence of the agent before it (spec section 10.1). When none carries
    one, the chat is on its first recurrence, whose id is ``recurrence-<chat id>`` (spec section 3)."""
    carried: RecurrenceId | None = None
    for agent in listed_members:
        membership = recurrence_membership_of_labels(agent.id, agent.labels)
        if membership is not None:
            carried = membership.recurrence_id
    return carried if carried is not None else recurrence_id_of_first_agent(chat_id)


@pure
def chat_deleted_while_starting() -> RecurrenceFailed:
    """The answer of a call whose chat was deleted under it, which is never stored."""
    return _failed(_CHAT_DELETED_DETAIL)


@pure
def repeat_of_a_gone_chats_last_request(
    key: RecurringChatKey, gone: RecurringChatEntry, request_id: str
) -> RecurrenceFailed | None:
    """The answer to a call for a key whose chat is gone and whose entry was dropped for it, when the call repeats
    the key's last finished request: it starts nothing (spec section 4.4), and is told the chat is gone; the answer
    is not stored, so the next request creates a chat. None for any other call, which goes on as a key's first."""
    if gone.last_request is None or gone.last_request.request_id != request_id:
        return None
    return _failed(f"The chat {gone.chat_id} of the recurring chat {key} is gone")


class ActiveAgentSight(LowerCaseStrEnum):
    """What a fresh listing of mngr's agents shows of a key's chat whose active agent the chat app does not track."""

    # No agent of the chat: the chat is gone.
    CHAT_GONE = auto()
    # The chat's active agent: only the chat app's view lags mngr.
    LISTED = auto()
    # An agent of the chat, but not its active agent, which was destroyed from outside the chat app.
    DESTROYED = auto()


@pure
def sight_of_untracked_active_agent(
    chat_id: ChatId, active_agent_id: str | None, member_agent_ids: Sequence[str], listing: Sequence[AgentInfo]
) -> ActiveAgentSight:
    """What a listing of mngr's agents shows of a chat whose active agent the chat app does not track. An agent of the
    chat is its first agent, one its record names, or one labelled as the chat's, which every agent a chat moved to
    is."""
    if any(agent.id == active_agent_id for agent in listing):
        return ActiveAgentSight.LISTED
    member_ids = {str(chat_id), *member_agent_ids}
    if any(agent.id in member_ids or agent.labels.get("chat_id") == chat_id for agent in listing):
        return ActiveAgentSight.DESTROYED
    return ActiveAgentSight.CHAT_GONE


@pure
def entry_of_chat_taken_up(chat_id: ChatId, recurrence: int, started_at: datetime) -> RecurringChatEntry:
    """A key's entry for a chat it takes up, before the call that takes it up is written down: on the recurrence the
    chat is entered as, with no call yet."""
    return RecurringChatEntry(
        chat_id=chat_id,
        recurrence=recurrence,
        started_at=started_at,
        last_request=None,
        in_flight=None,
        abandoned_requests=(),
    )


@pure
def entry_with_call_in_flight(entry: RecurringChatEntry, in_flight: RecurrenceCallInFlight) -> RecurringChatEntry:
    return RecurringChatEntry(
        chat_id=entry.chat_id,
        recurrence=entry.recurrence,
        started_at=entry.started_at,
        last_request=entry.last_request,
        in_flight=in_flight,
        abandoned_requests=entry.abandoned_requests,
    )


@pure
def entry_without_abandoned_request(entry: RecurringChatEntry, request_id: str) -> RecurringChatEntry:
    """A key's entry once the late answer to one of its abandoned requests was dropped: the request leaves the
    list."""
    return RecurringChatEntry(
        chat_id=entry.chat_id,
        recurrence=entry.recurrence,
        started_at=entry.started_at,
        last_request=entry.last_request,
        in_flight=entry.in_flight,
        abandoned_requests=tuple(listed for listed in entry.abandoned_requests if listed != request_id),
    )


@pure
def entry_of_recurrence_started(
    entry: RecurringChatEntry,
    request_id: str,
    answer: StartedRecurrenceAnswer,
    started_at: datetime,
    # The requests the previous recurrence left pending, which join the entry's list.
    abandoned_requests: tuple[str, ...],
) -> RecurringChatEntry:
    """A key's entry once a call that replaced its chat's agent has been answered: on the new recurrence, nothing
    in flight, the answer kept for a repeat, and the requests the previous recurrence left pending noted."""
    return RecurringChatEntry(
        chat_id=entry.chat_id,
        recurrence=answer.recurrence,
        started_at=started_at,
        last_request=FinishedRecurrenceRequest(request_id=request_id, answer=answer),
        in_flight=None,
        abandoned_requests=_with_requests_abandoned(entry.abandoned_requests, abandoned_requests),
    )


@pure
def _with_requests_abandoned(listed: tuple[str, ...], abandoned: tuple[str, ...]) -> tuple[str, ...]:
    """The list with ``abandoned`` as its newest, each id once, keeping the newest 64 (spec section 11.1)."""
    newest = tuple(dict.fromkeys(abandoned))
    return (*(request_id for request_id in listed if request_id not in newest), *newest)[-MAX_ABANDONED_REQUEST_COUNT:]


@pure
def entry_of_replacement_undone(
    entry: RecurringChatEntry, finished: FinishedRecurrenceRequest | None
) -> RecurringChatEntry:
    """A key's entry once a call that did not start has been undone: nothing in flight, and the failure kept for a
    repeat, or the last answer as it was when the chat app's own stop caused the undo."""
    return RecurringChatEntry(
        chat_id=entry.chat_id,
        recurrence=entry.recurrence,
        started_at=entry.started_at,
        last_request=finished if finished is not None else entry.last_request,
        in_flight=None,
        abandoned_requests=entry.abandoned_requests,
    )


class NextAgentFinding(LowerCaseStrEnum):
    """What mngr shows of the agent a call left in flight was creating."""

    ABSENT = auto()
    # Its transcript holds no user turn carrying the opening message: the model and effort commands the chat app
    # sends first, and any other turn, are not one.
    WITHOUT_TURN = auto()
    WITH_TURN = auto()


class LeftInFlightFindings(FrozenModel):
    """What the pointer file, the chat's record and mngr show of a call in flight that no call of this process runs."""

    is_chat_being_created: bool = Field(description="Whether the call was creating the key's chat (spec section 5.1)")
    is_call_on_record: bool = Field(description="Whether the chat's record carries the replacement the file names")
    is_next_agent_on_record: bool = Field(description="Whether the record lists the next agent as the chat's last")
    next_agent: NextAgentFinding = Field(description="What mngr shows of the next agent")
    is_previous_agent_archived: bool = Field(description="Whether the previous agent carries its archival name")
    is_answered_failed: bool = Field(
        description="Whether the call was answered failed before the restart, its undo left stuck"
    )


class LeftInFlightSettlement(LowerCaseStrEnum):
    """How a call left in flight is settled (spec section 6.3)."""

    # Only the file names the call: nothing was done that needs undoing.
    CLEAR_CALL = auto()
    UNDO = auto()
    COMMIT = auto()
    DISCARD_CHAT = auto()
    START_FIRST_RECURRENCE = auto()


@pure
def settlement_of_call_left_in_flight(findings: LeftInFlightFindings) -> LeftInFlightSettlement:
    """The row of spec section 6.3 that what is found matches. The recurrence has started once the next agent has
    taken its opening message; a record that lists it, or a previous agent under its archival name, means the commit
    had begun. A call answered ``failed`` is undone whatever its next agent has taken since, since its callers were
    told it failed (spec sections 4.4 and 6.2)."""
    if findings.is_chat_being_created:
        if findings.next_agent is NextAgentFinding.WITH_TURN:
            return LeftInFlightSettlement.START_FIRST_RECURRENCE
        return LeftInFlightSettlement.DISCARD_CHAT
    if findings.is_answered_failed:
        return LeftInFlightSettlement.UNDO if findings.is_call_on_record else LeftInFlightSettlement.CLEAR_CALL
    if findings.is_next_agent_on_record:
        return LeftInFlightSettlement.COMMIT
    if not findings.is_call_on_record:
        return LeftInFlightSettlement.CLEAR_CALL
    if findings.is_previous_agent_archived or findings.next_agent is NextAgentFinding.WITH_TURN:
        return LeftInFlightSettlement.COMMIT
    return LeftInFlightSettlement.UNDO


class RecurrenceReplacement(FrozenModel):
    """A call admitted to replace its chat's agent: what the runner needs to run it."""

    key: RecurringChatKey = Field(description="The key the call is for")
    call: RecurrenceCall = Field(description="The call")
    chat_id: ChatId = Field(description="The key's chat")
    handoff: ChatHandoffRecord = Field(description="The record's entry the call wrote")
    retiring: ChatAgentEntry = Field(description="The previous agent's entry on the record")
    recurrence: int = Field(ge=2, description="The number of the recurrence the call starts")
    is_busy_replaced: bool = Field(description="Whether the call stops a busy recurrence")
    is_previous_agent_renamed_aside: bool = Field(
        description="Whether the previous agent holds the name the next agent is created under, and is renamed aside"
    )


class RecurrenceUndo(FrozenModel):
    """What is left to undo of a replacement that did not start, kept to try again when its undo fails."""

    chat_id: ChatId = Field(description="The key's chat")
    handoff_id: str = Field(description="The record's entry the call wrote")
    request_id: str = Field(description="The caller's id for the call")
    previous_agent_id: str = Field(description="The agent the chat stays on")
    chat_name: str = Field(description="The name the previous agent had, which it is renamed back to")
    failure: FailedRecurrenceAnswer | None = Field(
        description=(
            "The answer the key keeps for the call once its undo is done; None when none is kept: the chat app's "
            "stop caused the undo, or the call was refused"
        )
    )
    next_agent_id: str | None = Field(description="The next agent, once its create was reached; else None")
    is_renamed_aside: bool = Field(description="Whether the previous agent was renamed aside")
    is_chat_deleted: bool = Field(
        default=False, description="Whether the chat was deleted under the call, which then takes the key's entry"
    )


class UndoneReplacementClose(FrozenModel):
    """What clearing an undone call off the chat's record and the key's entry did."""

    held_sends: tuple[HeldSend, ...] = Field(description="The sends the call held, taken off the record")
    is_closed: bool = Field(description="Whether the record and the key's entry are both clear of the call")


class UnfinishedCommit(FrozenModel):
    """A started recurrence whose commit could not write the record, for the key's next call to finish."""

    replacement: RecurrenceReplacement = Field(description="The call that started the recurrence")
    started: RecurrenceStarted = Field(description="The answer the call got")
    started_at: datetime = Field(description="When the recurrence began: when its agent took the opening message")


class OwedArchival(FrozenModel):
    """A previous agent whose archival failed at a commit, for the key's next call to archive first."""

    chat_id: ChatId = Field(description="The key's chat")
    retiring: ChatAgentEntry = Field(description="The previous agent's entry")
    chat_name: str = Field(description="The chat's name at the commit")
    chat_title: str = Field(description="The chat's title at the commit")


class RecurrenceDeps(ReplacementDeps):
    """What the runner needs from the manager, bound once: what the replacement steps take, and what only a
    recurrence does."""

    read_record: Callable[[ChatId], ChatRecord | None]
    # The previous agent's model, on all three axes, as it last recorded it; None when it recorded none.
    read_model_pick: Callable[[str], ModelPick | None]
    # Wait, bounded, while a send is on its way to the agent.
    wait_for_sends_to_land: Callable[[str], None]
    monotonic: Callable[[], float]
    # How long a call waits, once its opening message is delivered, for the agent to take it.
    opening_acceptance_seconds: float = OPENING_ACCEPTANCE_SECONDS
    # End the chat's ``run_in_background.py`` runners and remove their markers; raises ``OSError`` when they may
    # still run.
    end_runners: Callable[[ChatId], None]
    # Forget an agent that has been destroyed.
    remove_agent: Callable[[str], None]
    # Hand sends a call held to the agent the chat stays on, in order.
    deliver_to_agent: Callable[[ChatId, str, tuple[HeldSend, ...]], None]
    # Close a call that replaced its chat's agent as started: the key's entry on the new recurrence, begun at the
    # given time, with the answer kept for a repeat and the requests its call in flight holds as abandoned noted;
    # then answer its callers.
    close_replacement_started: Callable[[RecurringChatKey, str, RecurrenceStarted, datetime], None]
    # The permission requests every agent of the recurrence before the given next agent left pending, each agent's
    # transcript read first.
    pending_permission_requests_before: Callable[[ChatId, str], tuple[str, ...]]
    # The ids of the chat's pending secret requests.
    pending_secret_requests: Callable[[ChatId], tuple[str, ...]]
    # Write the requests the previous recurrence left pending into the key's call in flight, the one of the given
    # replacement; raises ``RecurringChatsError`` when the file cannot be written, and ``HandoffCancelledError``
    # when the key's entry no longer names the call.
    note_abandoned_requests: Callable[[RecurringChatKey, str, tuple[str, ...]], None]
    # Answer a started call whose commit could not write the record, and keep the commit for the key's next call.
    keep_commit_unfinished: Callable[[RecurringChatKey, UnfinishedCommit], None]
    # Keep a previous agent whose archival failed at the commit, for the key's next call to archive first.
    note_archival_owed: Callable[[RecurringChatKey, OwedArchival], None]
    # Ask for the chat's window again, a step of every recurrence's commit (spec section 10.2).
    request_window: Callable[[ChatId], None]
    # Stop the workers the chat's archived agents launched, deepest first; a stop that fails is logged.
    stop_workers: Callable[[ChatId], None]
    # Destroy the agents of the chat's recurrences older than the ended ones it keeps; a failure is logged.
    prune: Callable[[ChatId], None]
    # Clear an undone call off the record and the key's entry, keeping the undo's failure for a repeat; each is
    # written only while it still names the call.
    close_undone_replacement: Callable[[RecurringChatKey, RecurrenceUndo], UndoneReplacementClose]
    # End a call for its callers and let go of it.
    end_call: Callable[[RecurringChatKey, UnstartedRecurrenceEnding], None]
    # End a call whose undo failed for its callers, and keep what is left to undo for the key's next call; the
    # key's entry stays in flight.
    leave_undo_stuck: Callable[[RecurringChatKey, RecurrenceUndo, UnstartedRecurrenceEnding], None]
    # Keep what is left to undo of a call whose undo failed for the key's next call, leaving the call to its thread's
    # handler; the key's entry stays in flight.
    keep_undo_stuck: Callable[[RecurringChatKey, RecurrenceUndo], None]
    # End a call whose chat was deleted under it: the key has no entry, and no answer is kept.
    close_call_of_deleted_chat: Callable[[RecurringChatKey, UnstartedRecurrenceEnding], None]
    # The manager's chat create, from the call's recipe and under the id minted for the chat.
    create_chat: Callable[[RecurrenceCall, ChatId], None]
    # Wait, with no bound, until the chat's create has settled.
    wait_for_chat_creation: Callable[[ChatId], ChatCreationOutcome | None]
    # Stamp the chat as just messaged, as a send to it does: the opening message is one.
    record_message_sent: Callable[[ChatId], None]
    # Close the call of the given request id as started, and answer it under the names the chat then has: the key's
    # entry on its new recurrence, begun at the given time, with the answer kept for a repeat.
    close_started: Callable[[RecurringChatKey, str, ChatId, StartedRecurrenceAnswer, datetime], None]
    # Remove what the create of a key's first chat left: its agent, its provisional chat and its folder. False
    # when the agent could not be destroyed, and so lives on.
    discard_created_chat: Callable[[ChatId], bool]
    # Remove the entry of a key whose first call was undone, leaving the call to its thread's handler.
    remove_first_call_entry: Callable[[RecurringChatKey], None]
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
    _replacement: ReplacementSteps

    @classmethod
    def build(cls, deps: RecurrenceDeps) -> "RecurrenceRunner":
        runner = cls.__new__(cls)
        runner._deps = deps
        runner._replacement = ReplacementSteps.build(deps, _RECURRENCE_OPERATION)
        return runner

    def replace_chat_agent(self, replacement: RecurrenceReplacement) -> None:
        """Replace the chat's agent with the next recurrence's (spec section 5.2, steps 3 to 8), and answer the call.

        The recurrence has started once the next agent has taken the opening message. Anything less is undone in
        reverse, and the chat stays on its previous recurrence (spec section 6.2). A failure a step names is answered
        ``failed``; an error no step names is undone on its way to the thread's handler, which gives the call's
        callers that error.
        """
        handoff = replacement.handoff
        chat_id = replacement.chat_id
        previous_id = replacement.retiring.agent_id
        is_renamed_aside = False
        next_agent_id: str | None = None
        step = ReplacementStep.STOP
        # Set where the steps end, at the commit or at a failure a step names; an error no step names passes it.
        is_steps_ended = False
        try:
            model_pick = (
                self._deps.read_model_pick(previous_id)
                if handoff.target_harness is replacement.retiring.harness
                else None
            )
            try:
                secret_requests = self._stop_previous_agent(chat_id, previous_id)
                self._raise_unless_current(replacement)
                step = ReplacementStep.ABANDONED_REQUESTS
                self._note_abandoned_requests(replacement, secret_requests)
                if replacement.is_previous_agent_renamed_aside:
                    step = ReplacementStep.RENAME
                    # Marked first: a rename mngr reports as failed, one that ran out of time, may have happened.
                    is_renamed_aside = True
                    self._replacement.rename_agent(chat_id, previous_id, swap_name(handoff.handoff_id))
                    self._raise_unless_current(replacement)
                step = ReplacementStep.CREATE
                next_agent_id = handoff.next_agent_id
                successor_state = self._replacement.create_successor(
                    chat_id, _successor_creation(replacement), lambda: self._raise_unless_current(replacement)
                )
                self._replacement.track_successor_and_apply_model(chat_id, successor_state, model_pick)
                self._raise_unless_current(replacement)
                step = ReplacementStep.OPENING_MESSAGE
                self._deliver_opening_message(replacement)
                step = ReplacementStep.OPENING_ACCEPTANCE
                opening_taken = self._wait_for_opening_message_taken(
                    handoff.next_agent_id,
                    replacement.call.opening_message,
                    lambda: self._raise_unless_current(replacement),
                )
                if not isinstance(opening_taken, datetime):
                    raise ReplacementStepError(self._opening_not_taken_reason())
            except HandoffCancelledError as e:
                is_steps_ended = True
                logger.info("Recurring chat {}: chat {} was deleted during the call: {}", replacement.key, chat_id, e)
                self._end_call_of_deleted_chat(replacement, next_agent_id)
                return
            except RunnersNotEndedError as e:
                detail = replacement_failure_detail(ReplacementStep.END_RUNNERS, str(e), None)
            except SuccessorAccountError as e:
                detail = replacement_failure_detail(ReplacementStep.ACCOUNT, str(e), None)
            except SuccessorUntrackedError as e:
                detail = replacement_failure_detail(ReplacementStep.TRACK, str(e), None)
            except SuccessorModelError as e:
                detail = replacement_failure_detail(ReplacementStep.MODEL, str(e), model_pick)
            except (ReplacementStepError, AgentStopError) as e:
                detail = replacement_failure_detail(step, str(e), model_pick)
            else:
                is_steps_ended = True
                self._commit(replacement, opening_taken)
                return
            is_steps_ended = True
            logger.warning("Recurring chat {}: {}", replacement.key, detail)
            self._undo(replacement, next_agent_id, is_renamed_aside, detail)
        finally:
            if not is_steps_ended:
                self._undo_after_unnamed_error(replacement, next_agent_id, is_renamed_aside)

    def _stop_previous_agent(self, chat_id: ChatId, agent_id: str) -> tuple[str, ...]:
        """End the chat's background tasks, then stop the previous agent, once a send already on its way to it has
        landed: that message belongs to the previous recurrence. The tasks are ended again after the stop, for one
        the agent started in between.

        Returns the chat's secret requests pending once the agent is stopped, which are abandoned: a request filed
        after that is the next agent's.
        """
        self._deps.wait_for_sends_to_land(agent_id)
        self._end_runners(chat_id)
        self._replacement.stop_retiring_agent(chat_id, agent_id)
        secret_requests = self._deps.pending_secret_requests(chat_id)
        self._end_runners(chat_id)
        return secret_requests

    def _note_abandoned_requests(self, replacement: RecurrenceReplacement, secret_requests: tuple[str, ...]) -> None:
        """Write what the previous recurrence left pending into the call in flight, which is what its commit notes as
        abandoned, wherever the commit runs (spec section 7.3): every permission request its agents left pending, and
        ``secret_requests``, those pending once it was stopped. Raises ``ReplacementStepError`` when the file cannot be
        written."""
        permission_requests = self._deps.pending_permission_requests_before(
            replacement.chat_id, replacement.handoff.next_agent_id
        )
        try:
            self._deps.note_abandoned_requests(
                replacement.key, replacement.handoff.handoff_id, (*permission_requests, *secret_requests)
            )
        except RecurringChatsError as e:
            raise ReplacementStepError(str(e)) from e

    def _end_runners(self, chat_id: ChatId) -> None:
        """End the chat's background tasks; raises ``RunnersNotEndedError`` when they may still run."""
        try:
            self._deps.end_runners(chat_id)
        except OSError as e:
            raise RunnersNotEndedError(str(e)) from e

    def _raise_unless_current(self, replacement: RecurrenceReplacement) -> None:
        """Raise ``HandoffCancelledError`` once the record no longer carries the call, and ``ReplacementStepError``
        once the chat app is stopping."""
        if self._deps.shutdown_event.is_set():
            raise ReplacementStepError("the chat app is stopping")
        record = self._deps.read_record(replacement.chat_id)
        if record is None or record.handoff is None or record.handoff.handoff_id != replacement.handoff.handoff_id:
            raise HandoffCancelledError(f"chat {replacement.chat_id} no longer carries the recurrence's replacement")

    def _deliver_opening_message(self, replacement: RecurrenceReplacement) -> None:
        """Hand the next agent the opening message; raises ``ReplacementStepError`` when it does not land."""
        next_id = replacement.handoff.next_agent_id
        next_info = self._deps.get_agent_info(next_id)
        if next_info is None:
            raise SuccessorUntrackedError(f"agent {next_id} of chat {replacement.chat_id} is untracked")
        self._deps.ensure_watcher(next_info)
        opening = HeldSend(
            message_id=opening_message_id(replacement.call.request_id),
            text=replacement.call.opening_message,
            origin=HeldSendOrigin.SCRIPT,
            received_at=self._deps.now(),
        )
        delivery = HeldSendDelivery(
            deliver=self._deps.deliver,
            sleep=self._deps.sleep,
            is_stopping=self._deps.shutdown_event.is_set,
            report_undelivered=_tell_no_page,
        )
        if not deliver_held_send(delivery, next_info, opening, replacement.chat_id):
            raise ReplacementStepError(f"agent {next_id} did not take it")

    def _wait_for_opening_message_taken(
        self, agent_id: str, opening_message: str, raise_unless_current: Callable[[], None]
    ) -> OpeningWaitEnding:
        """Wait for the agent's transcript to show it took its opening message, until the bound runs out, the chat
        app stops, or the agent is gone: mngr's delivery is no proof, since an agent can reject a message mngr typed
        into it. ``raise_unless_current`` runs before every look."""
        delivered_at = self._deps.monotonic()
        ending = self._look_for_opening_message(agent_id, opening_message, raise_unless_current)
        while ending is None and self._deps.monotonic() - delivered_at < self._deps.opening_acceptance_seconds:
            self._deps.sleep(_OPENING_ACCEPTANCE_POLL_SECONDS)
            ending = self._look_for_opening_message(agent_id, opening_message, raise_unless_current)
        if isinstance(ending, datetime):
            logger.info(
                "Agent {} took its opening message {:.2f}s after its delivery",
                agent_id,
                self._deps.monotonic() - delivered_at,
            )
        return ending if ending is not None else OpeningMissed.NOT_TAKEN

    def _look_for_opening_message(
        self, agent_id: str, opening_message: str, raise_unless_current: Callable[[], None]
    ) -> OpeningWaitEnding | None:
        """One look at whether the agent took its opening message, and when; None when it has not yet, and may
        still."""
        raise_unless_current()
        if self._deps.shutdown_event.is_set():
            return OpeningMissed.NOT_TAKEN
        agent_info = self._deps.get_agent_info(agent_id)
        if agent_info is None:
            return OpeningMissed.AGENT_GONE
        events = self._deps.ensure_watcher(agent_info).get_all_events()
        return opening_taken_at(events, opening_message, self._deps.now())

    def _opening_not_taken_reason(self) -> str:
        return (
            f"no turn carrying it reached its transcript within {self._deps.opening_acceptance_seconds:g}s of its "
            "delivery"
        )

    def _commit(self, replacement: RecurrenceReplacement, started_at: datetime) -> None:
        """Archive the previous agent, move the record onto the next, close the key's entry noting the requests the
        call wrote down as abandoned, and answer; then the work after the commit, which cannot fail the call. The
        recurrence began at ``started_at``, when its agent took the opening message."""
        handoff = replacement.handoff
        chat_id = replacement.chat_id
        self._archive_or_owe(replacement)
        self._deps.record_message_sent(chat_id)
        started = _started_of_replacement(replacement)
        try:
            recorded_start = self._move_record_onto_next(replacement, started_at)
        except HandoffCancelledError as e:
            logger.info("Recurring chat {}: chat {} was deleted during the commit: {}", replacement.key, chat_id, e)
            self._end_call_of_deleted_chat(replacement, handoff.next_agent_id)
            return
        except (ChatRecordError, OSError) as e:
            logger.error(
                "Recurring chat {}: the recurrence started, but the record could not be moved on: {}",
                replacement.key,
                e,
            )
            self._deps.keep_commit_unfinished(
                replacement.key, UnfinishedCommit(replacement=replacement, started=started, started_at=started_at)
            )
            return
        self._deps.close_replacement_started(replacement.key, replacement.call.request_id, started, recorded_start)
        self._after_commit(replacement)

    def _archive_or_owe(self, replacement: RecurrenceReplacement) -> None:
        """Archive the previous agent; one that cannot be archived is owed, for the key's next call to archive first:
        the recurrence has started all the same."""
        handoff = replacement.handoff
        try:
            self._replacement.archive_retiring_agent(
                replacement.chat_id, replacement.retiring, handoff.chat_name, handoff.chat_title
            )
        except ReplacementStepError as e:
            logger.warning(
                "Recurring chat {}: the recurrence started, but its previous agent was not archived: {}",
                replacement.key,
                e,
            )
            self._deps.note_archival_owed(
                replacement.key,
                OwedArchival(
                    chat_id=replacement.chat_id,
                    retiring=replacement.retiring,
                    chat_name=handoff.chat_name,
                    chat_title=handoff.chat_title,
                ),
            )

    def commit_left_in_flight(self, replacement: RecurrenceReplacement, started_at: datetime) -> bool:
        """Commit a replacement whose recurrence started at ``started_at``, before its call was cut short by a restart
        of the chat app or by its thread's end (spec section 6.3), from wherever its commit stopped: archive the
        previous agent, which one that has its archival name already skips, stamp the chat as messaged, then finish
        the commit, noting the requests the call wrote down as abandoned when it stopped the previous agent. False
        when the record cannot be written, which keeps the commit for the key's next call to finish."""
        self._archive_or_owe(replacement)
        self._deps.record_message_sent(replacement.chat_id)
        unfinished = UnfinishedCommit(
            replacement=replacement, started=_started_of_replacement(replacement), started_at=started_at
        )
        if self.finish_commit(unfinished):
            return True
        self._deps.keep_commit_unfinished(replacement.key, unfinished)
        return False

    def finish_commit(self, unfinished: UnfinishedCommit) -> bool:
        """Finish a commit that could not write the record, then the key's entry and the work after the commit;
        False when the record still cannot be written."""
        replacement = unfinished.replacement
        try:
            recorded_start = self._move_record_onto_next(replacement, unfinished.started_at)
        except HandoffCancelledError as e:
            logger.info(
                "Recurring chat {}: chat {} was deleted before its commit was finished: {}",
                replacement.key,
                replacement.chat_id,
                e,
            )
            self._end_call_of_deleted_chat(replacement, replacement.handoff.next_agent_id)
            return True
        except (ChatRecordError, OSError) as e:
            logger.error("Recurring chat {}: the record still cannot be moved on: {}", replacement.key, e)
            return False
        self._deps.close_replacement_started(
            replacement.key, replacement.call.request_id, unfinished.started, recorded_start
        )
        self._after_commit(replacement)
        return True

    def _move_record_onto_next(self, replacement: RecurrenceReplacement, started_at: datetime) -> datetime:
        """Close the previous agent's entry on the record and append the next agent's, begun at ``started_at``,
        finishing what an earlier try left. Returns when the record says the next agent began, which an earlier try
        may have written. Raises ``HandoffCancelledError`` when the record no longer carries the call."""
        handoff = replacement.handoff
        record = self._deps.read_record(replacement.chat_id)
        if record is not None and record.agents[-1].agent_id == handoff.next_agent_id:
            return record.agents[-1].started_at
        retiring = (
            next((entry for entry in record.agents if entry.seq == replacement.retiring.seq), replacement.retiring)
            if record is not None
            else replacement.retiring
        )
        closed = self._replacement.close_retiring_entry(
            replacement.chat_id, handoff.handoff_id, retiring, handoff.chat_name
        )
        self._replacement.adopt_successor(
            replacement.chat_id, handoff.handoff_id, closed, _next_entry(handoff, started_at)
        )
        return started_at

    def _after_commit(self, replacement: RecurrenceReplacement) -> None:
        """The work after the commit (spec section 5.2, step 8), in its order: the held sends, the window, the
        workers, pruning. It runs once the call is answered, and nothing in it can fail the call."""
        handoff = replacement.handoff
        if not _is_cleared_after_its_held_sends(self._deps.read_record(replacement.chat_id), handoff.handoff_id):
            try:
                self._deps.update_record(
                    replacement.chat_id, handoff.handoff_id, _without_held_background_task_reports
                )
                self._replacement.deliver_held_sends(replacement.chat_id, handoff.handoff_id, handoff.next_agent_id)
            except (HandoffCancelledError, ReplacementStepError, ChatRecordError, OSError) as e:
                logger.warning(
                    "Recurring chat {}: the sends held during the call were not all delivered: {}", replacement.key, e
                )
        self._deps.request_window(replacement.chat_id)
        self._deps.stop_workers(replacement.chat_id)
        self._deps.prune(replacement.chat_id)

    def _undo(
        self, replacement: RecurrenceReplacement, next_agent_id: str | None, is_renamed_aside: bool, detail: str
    ) -> None:
        """Undo a replacement that did not start, in reverse, and answer it ``failed``; or give its callers no answer,
        when it is the chat app's stop that cut the call short. An undo that fails leaves the call in flight."""
        ending: UnstartedRecurrenceEnding = (
            RecurrenceInterruptedError("The chat app stopped while the recurrence was starting")
            if self._deps.shutdown_event.is_set()
            else _failed(detail)
        )
        undo = _undo_of_replacement(
            replacement,
            ending.answer if isinstance(ending, RecurrenceFailed) else None,
            next_agent_id,
            is_renamed_aside,
        )
        if not self._undo_in_mngr(undo) or not self._close_undone(replacement.key, undo):
            self._deps.leave_undo_stuck(replacement.key, undo, ending)
            return
        self._deps.end_call(replacement.key, ending)

    def _undo_after_unnamed_error(
        self, replacement: RecurrenceReplacement, next_agent_id: str | None, is_renamed_aside: bool
    ) -> None:
        """Undo a replacement whose steps ended on an error none of them names, as that error goes on to the thread's
        handler, which gives it to the call's callers. No answer is kept for the call, so a repeat of it starts the
        call again. An undo that fails is left stuck, for the key's next call to run again."""
        logger.warning(
            "Recurring chat {}: a step raised an error no step names, and the call is undone", replacement.key
        )
        undo = _undo_of_replacement(replacement, None, next_agent_id, is_renamed_aside)
        if not self._undo_in_mngr(undo) or not self._close_undone(replacement.key, undo):
            self._deps.keep_undo_stuck(replacement.key, undo)

    def _close_undone(self, key: RecurringChatKey, undo: RecurrenceUndo) -> bool:
        """Clear the undone call off the record and the key's entry, and hand the sends it held to the agent the chat
        stays on; False when a write failed, which leaves the rest for the undo's next try."""
        closed = self._deps.close_undone_replacement(key, undo)
        if closed.held_sends:
            self._deps.deliver_to_agent(undo.chat_id, undo.previous_agent_id, closed.held_sends)
        return closed.is_closed

    def retry_undo(self, key: RecurringChatKey, undo: RecurrenceUndo) -> bool:
        """Run a stuck undo again (spec section 6.2's warning); when it succeeds, keep ``failed`` for its call. False
        when it failed again, which leaves it stuck."""
        return self._undo_in_mngr(undo) and self._close_undone(key, undo)

    def archive_owed(self, owed: OwedArchival) -> bool:
        """Archive a previous agent whose archival failed at its commit; False when it fails again."""
        try:
            self._replacement.archive_retiring_agent(owed.chat_id, owed.retiring, owed.chat_name, owed.chat_title)
        except ReplacementStepError as e:
            logger.warning("Chat {}: agent {} is still not archived: {}", owed.chat_id, owed.retiring.agent_id, e)
            return False
        return True

    def _undo_in_mngr(self, undo: RecurrenceUndo) -> bool:
        """Destroy the next agent, then rename the previous one back, which the next one's name would block (spec
        section 6.2). False at the first that fails."""
        if undo.next_agent_id is not None:
            try:
                self._deps.destroy_agent(undo.next_agent_id)
            except AgentDestroyError as e:
                logger.error(
                    "Chat {}: the next agent {} could not be destroyed: {}", undo.chat_id, undo.next_agent_id, e
                )
                return False
            self._deps.remove_agent(undo.next_agent_id)
        if undo.is_renamed_aside:
            try:
                self._replacement.rename_agent(undo.chat_id, undo.previous_agent_id, undo.chat_name)
            except ReplacementStepError as e:
                logger.error("Chat {}: the previous agent could not be renamed back: {}", undo.chat_id, e)
                return False
        return True

    def _end_call_of_deleted_chat(self, replacement: RecurrenceReplacement, next_agent_id: str | None) -> None:
        """The chat was deleted under the call: its next agent goes too, and the key's entry with it. A next agent
        that cannot be destroyed leaves the call stuck, with nothing more removed."""
        ending = _failed(_CHAT_DELETED_DETAIL)
        undo = RecurrenceUndo(
            chat_id=replacement.chat_id,
            handoff_id=replacement.handoff.handoff_id,
            request_id=replacement.call.request_id,
            previous_agent_id=replacement.retiring.agent_id,
            chat_name=replacement.handoff.chat_name,
            failure=None,
            next_agent_id=next_agent_id,
            is_renamed_aside=False,
            is_chat_deleted=True,
        )
        if not self._undo_in_mngr(undo):
            self._deps.leave_undo_stuck(replacement.key, undo, ending)
            return
        self._deps.close_call_of_deleted_chat(replacement.key, ending)

    def create_recurring_chat(self, key: RecurringChatKey, call: RecurrenceCall, chat_id: ChatId) -> None:
        """Create the chat of a key that has none, which is its recurrence 1 (spec section 5.1), and answer the call.

        The recurrence has started once the agent exists and has taken the opening message. Anything less is
        undone: no chat exists, the key has no entry, and no answer is kept, so a repeat of the request tries
        again. An undo the chat app's own stop caused is not answered as a failure. An error no step names is undone
        on its way to the thread's handler, which gives the call's callers that error.
        """
        # Set where the steps end, at the commit or at a failure a step names; an error no step names passes it.
        is_steps_ended = False
        try:
            try:
                self._deps.create_chat(call, chat_id)
            except (AgentCreationError, OSError) as e:
                is_steps_ended = True
                logger.warning("Recurring chat {}: the create of its chat {} could not start: {}", key, chat_id, e)
                self._undo_first_call(key, chat_id, str(e))
                return
            outcome = self._deps.wait_for_chat_creation(chat_id)
            if outcome is None or not outcome.is_created or not outcome.is_first_message_delivered:
                is_steps_ended = True
                self._undo_first_call(key, chat_id, _failed_first_call_detail(outcome))
                return
            opening = self._wait_for_opening_message_taken(str(chat_id), call.opening_message, _nothing_to_check)
            is_steps_ended = True
        finally:
            if not is_steps_ended:
                self._discard_after_unnamed_error(key, chat_id)
        match opening:
            case datetime() as started_at:
                self._deps.record_message_sent(chat_id)
                self._deps.close_started(key, call.request_id, chat_id, _first_recurrence_answer(chat_id), started_at)
            case OpeningMissed.AGENT_GONE:
                logger.info("Recurring chat {}: chat {} was deleted before its agent took its opening", key, chat_id)
                self._deps.close_call_of_deleted_chat(key, chat_deleted_while_starting())
            case OpeningMissed.NOT_TAKEN:
                self._undo_first_call(
                    key, chat_id, _first_agent_not_accepting_detail(self._opening_not_taken_reason())
                )
            case _ as unreachable:
                assert_never(unreachable)

    def _discard_after_unnamed_error(self, key: RecurringChatKey, chat_id: ChatId) -> None:
        """Undo a call that would have created its key's chat, whose steps ended on an error none of them names, as
        that error goes on to the thread's handler, which gives it to the call's callers. A chat that cannot be
        discarded leaves the key's entry in flight, naming the agent that lives on."""
        logger.warning("Recurring chat {}: the create of its chat raised an error no step names, and is undone", key)
        if self._deps.discard_created_chat(chat_id):
            self._deps.remove_first_call_entry(key)

    def _undo_first_call(self, key: RecurringChatKey, chat_id: ChatId, detail: str) -> None:
        """Undo a call that would have created its key's chat, and answer it ``failed`` with ``detail``; or give its
        callers no answer, when it is the chat app's stop that cut the call short.

        An undo that could not destroy the agent leaves the call in flight (spec section 6.2): the key goes on
        naming the agent, and refuses every call until that agent is settled.
        """
        ending: UnstartedRecurrenceEnding = (
            RecurrenceInterruptedError("The chat app stopped while the recurrence was starting")
            if self._deps.shutdown_event.is_set()
            else _failed(detail)
        )
        if self._deps.discard_created_chat(chat_id):
            self._deps.close_undone_first_call(key, ending)
        else:
            self._deps.leave_first_call_in_flight(key, ending)


@pure
def _undo_of_replacement(
    replacement: RecurrenceReplacement,
    failure: FailedRecurrenceAnswer | None,
    next_agent_id: str | None,
    is_renamed_aside: bool,
) -> RecurrenceUndo:
    """What there is to undo of a replacement that did not start, keeping ``failure`` for its call once it is done."""
    return RecurrenceUndo(
        chat_id=replacement.chat_id,
        handoff_id=replacement.handoff.handoff_id,
        request_id=replacement.call.request_id,
        previous_agent_id=replacement.retiring.agent_id,
        chat_name=replacement.handoff.chat_name,
        failure=failure,
        next_agent_id=next_agent_id,
        is_renamed_aside=is_renamed_aside,
    )


@pure
def _started_of_replacement(replacement: RecurrenceReplacement) -> RecurrenceStarted:
    """The answer of a replacement whose recurrence started: under the names the next agent was created with, opening
    on the switch after the previous agent's segment."""
    handoff = replacement.handoff
    answer = replacement_started_answer(
        replacement.chat_id,
        handoff.next_agent_id,
        replacement.recurrence,
        replacement.retiring.seq,
        replacement.is_busy_replaced,
    )
    return RecurrenceStarted(
        chat_id=replacement.chat_id,
        answer=answer.model_copy_update(
            to_update(answer.field_ref().name, handoff.chat_name),
            to_update(answer.field_ref().display_name, handoff.chat_title),
        ),
    )


@pure
def replacement_started_answer(
    chat_id: ChatId, next_agent_id: str, recurrence: int, retiring_seq: int, is_busy_replaced: bool
) -> StartedRecurrenceAnswer:
    """The answer of a call that replaced its chat's agent, as the key keeps it for a repeat: the recurrence opens on
    the switch after the previous agent's segment."""
    return StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=next_agent_id,
        recurrence=recurrence,
        is_chat_created=False,
        is_busy_replaced=is_busy_replaced,
        opening_event_id=agent_switch_event_id(chat_id, retiring_seq),
    )


@pure
def _first_recurrence_answer(chat_id: ChatId) -> StartedRecurrenceAnswer:
    """The answer of a call that created its key's chat: recurrence 1, on the chat's first agent, opening on no
    event."""
    return StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id=str(chat_id),
        recurrence=1,
        is_chat_created=True,
        is_busy_replaced=False,
        opening_event_id=None,
    )


@pure
def _failed(detail: str) -> RecurrenceFailed:
    return RecurrenceFailed(answer=FailedRecurrenceAnswer(outcome=RecurrenceOutcome.FAILED, detail=detail))


def _nothing_to_check() -> None:
    """A first call has no record to lose: its wait ends early only when the chat app stops or its agent is gone."""


def _tell_no_page(chat_id: ChatId, message_id: str, detail: str, kind: str) -> None:
    """No page sent the opening message, so none is told it did not land."""


@pure
def _successor_creation(replacement: RecurrenceReplacement) -> SuccessorCreation:
    """The next agent's create: under the chat's name, from the recipe, as the first agent of a new recurrence."""
    handoff = replacement.handoff
    return SuccessorCreation(
        agent_id=handoff.next_agent_id,
        seq=handoff.next_seq,
        chat_name=handoff.chat_name,
        chat_title=handoff.chat_title,
        harness=handoff.target_harness,
        account_id=handoff.target_account_id,
        project_label=handoff.project_label,
        create_template=replacement.call.recipe.template,
        labels=tuple(f"{key}={value}" for key, value in replacement.call.recipe.labels.items()),
        recurrence=RecurrenceMembership(
            recurrence_id=recurrence_id_of_first_agent(handoff.next_agent_id), recurrence_seq=replacement.recurrence
        ),
    )


@pure
def _is_cleared_after_its_held_sends(record: ChatRecord | None, handoff_id: str) -> bool:
    """Whether a record that remains no longer carries the replacement: one is cleared off its record only once
    every send it held was delivered (``ReplacementSteps.deliver_held_sends``). A record that is gone took the sends
    with it."""
    return record is not None and (record.handoff is None or record.handoff.handoff_id != handoff_id)


@pure
def _is_background_task_report(text: str) -> bool:
    """Whether a message is wholly a background task's report, with no person's words beside it."""
    words, reports = split_background_task_reports(text)
    return bool(reports) and not words


@pure
def _without_held_background_task_reports(record: ChatRecord) -> ChatRecord:
    """The record with the background tasks' reports off its call's held sends: each was held during the call, so
    it is a task of the previous recurrence's, and reaches no agent (spec section 7.3)."""
    handoff = record.handoff
    assert handoff is not None, "update_record only applies to the record carrying the call"
    kept = tuple(held for held in handoff.held_sends if not _is_background_task_report(held.text))
    return record.with_converging(handoff.model_copy_update(to_update(handoff.field_ref().held_sends, kept)))


@pure
def _next_entry(handoff: ChatHandoffRecord, started_at: datetime) -> ChatAgentEntry:
    """The next agent's entry on the record, which starts fresh."""
    return ChatAgentEntry(
        seq=handoff.next_seq,
        agent_id=handoff.next_agent_id,
        lane=handoff.target_lane,
        account_id=handoff.target_account_id,
        harness=handoff.target_harness,
        started_at=started_at,
        is_fresh_start=True,
    )
