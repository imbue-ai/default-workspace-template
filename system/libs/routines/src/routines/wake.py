"""A skill run: start a new recurrence of the routine's chat with its slash command and wait for the agent's turn
to end."""

from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import assert_never

from loguru import logger

from imbue.imbue_common.pure import pure
from routines.data_types import RecurrenceFailed
from routines.data_types import RecurrenceRefused
from routines.data_types import RecurrenceStarted
from routines.data_types import WakeInFlight
from routines.data_types import WakeOutcome
from routines.errors import ChatAppError
from routines.errors import ChatAppNoAnswerError
from routines.errors import ChatAppNoRouteError
from routines.interfaces import ChatAppInterface
from routines.interfaces import ClockInterface
from routines.primitives import ChatStatusWord
from routines.primitives import RecurrenceRefusalReason
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.primitives import RunWarning

POLL_PAUSE_SECONDS: Final[float] = 1.0
# A chat that neither works nor answers this long after the recurrence started never started; one that worked
# and has been idle this long with no answer has nothing to say; a chat the app does not list yet this long after
# the call started it is gone rather than still being registered.
START_DEADLINE: Final[timedelta] = timedelta(seconds=60)
# How long the chat app may go unreachable mid-turn before the run is given up as failed.
CHAT_APP_OUTAGE_GRACE: Final[timedelta] = timedelta(minutes=2)
# How long one call waits for its answer: somewhat longer than the chat app gives a replacement.
CALL_WAIT: Final[timedelta] = timedelta(seconds=330)
# How long a wake waits before it asks again, of a chat in the middle of a change or a chat app that gave no answer.
RETRY_PAUSE_SECONDS: Final[float] = 5.0
SUMMARY_MAX_CHARS: Final[int] = 200
NEVER_STARTED_SUMMARY: Final[str] = "The agent never started on the message."
NO_ANSWER_SUMMARY: Final[str] = "The agent finished without answering."
STOPPED_SUMMARY: Final[str] = "The agent stopped before it finished."
NEVER_LISTED_SUMMARY: Final[str] = "The chat app never listed the agent's chat."
NOT_STARTED_IN_TIME_SUMMARY: Final[str] = "The time ran out before the chat app could start the run."
_BUSY_STATUSES: Final[frozenset[ChatStatusWord]] = frozenset(
    (ChatStatusWord.WORKING, ChatStatusWord.BACKGROUND, ChatStatusWord.ATTENTION)
)
_GONE_STATUSES: Final[frozenset[ChatStatusWord | None]] = frozenset(
    (None, ChatStatusWord.STOPPED, ChatStatusWord.INTERRUPTED, ChatStatusWord.ERROR)
)
# How the chat app may list a chat whose new agent is not up yet: not at all until it tracks the agent (a repeat of
# the call can be answered before then), or as stopped. Every started chat, created or replaced, runs on a new
# agent, so every wait allows for this until the chat has read otherwise.
_NOT_YET_UP_STATUSES: Final[frozenset[ChatStatusWord | None]] = frozenset((None, ChatStatusWord.STOPPED))


@pure
def summary_of_message(text: str | None) -> str:
    """The first non-empty line of the agent's message, cut to fit a row."""
    if text is None:
        return ""
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:SUMMARY_MAX_CHARS]
    return ""


@pure
def slash_command_of(skill: str) -> str:
    return f"/{skill}"


# CLEANUP: drop the chat to take up, and the lookup by label behind it, once the oldest release the desktop app
# updates in place carries newRecurrence.
def _chat_to_take_up(chat_app: ChatAppInterface, routine_id: RoutineId, known_chat_id: str | None) -> str | None:
    """The chat a routine had before it had a key: the one its state names, when the chat app lists it, else the
    one an agent carrying the routine's label belongs to; None for neither."""
    if known_chat_id is not None and chat_app.chat_status(known_chat_id) is not None:
        return known_chat_id
    return chat_app.find_chat(routine_id)


def _wait_for_turn(
    chat_app: ChatAppInterface,
    clock: ClockInterface,
    chat_id: str,
    cursor: str | None,
    deadline: datetime,
    warnings: tuple[RunWarning, ...],
    on_blocked: Callable[[], None],
) -> WakeOutcome:
    """Wait for the turn: poll the chat until the agent has answered, never started (within START_DEADLINE of
    the wait's start), stopped, finished without answering, or the deadline passes, telling on_blocked once when the
    agent waits on the user."""
    is_blocked_told = False
    has_worked = False
    has_been_up = False
    idle_without_answer_since: datetime | None = None
    unreachable_since: datetime | None = None
    now = clock.now()
    wait_began_at = now
    while now <= deadline:
        try:
            status = chat_app.chat_status(chat_id)
        except ChatAppError as e:
            # The chat app restarting (an update, a bounce) is not the agent's turn ending; it is given a while.
            if unreachable_since is None:
                unreachable_since = now
                logger.warning("The chat app could not say how the chat {} is; waiting for it: {}", chat_id, e)
            if now - unreachable_since > CHAT_APP_OUTAGE_GRACE:
                raise
            clock.pause(POLL_PAUSE_SECONDS)
            now = clock.now()
            continue
        unreachable_since = None
        if not has_been_up and status in _NOT_YET_UP_STATUSES and now - wait_began_at <= START_DEADLINE:
            clock.pause(POLL_PAUSE_SECONDS)
            now = clock.now()
            continue
        if status in _GONE_STATUSES:
            return WakeOutcome(
                outcome=RunOutcome.FAILED,
                summary=NEVER_LISTED_SUMMARY if status is None else STOPPED_SUMMARY,
                chat_id=chat_id,
                warnings=warnings,
            )
        has_been_up = True
        if status is ChatStatusWord.ATTENTION and not is_blocked_told:
            is_blocked_told = True
            on_blocked()
        if status in _BUSY_STATUSES:
            has_worked = True
            idle_without_answer_since = None
        if status is ChatStatusWord.IDLE:
            text = chat_app.assistant_text_after(chat_id, cursor)
            if text is not None:
                return WakeOutcome(
                    outcome=RunOutcome.SUCCEEDED,
                    summary=summary_of_message(text),
                    chat_id=chat_id,
                    warnings=warnings,
                )
            if not has_worked and now - wait_began_at > START_DEADLINE:
                return WakeOutcome(
                    outcome=RunOutcome.FAILED, summary=NEVER_STARTED_SUMMARY, chat_id=chat_id, warnings=warnings
                )
            if has_worked:
                if idle_without_answer_since is None:
                    idle_without_answer_since = now
                if now - idle_without_answer_since > START_DEADLINE:
                    return WakeOutcome(
                        outcome=RunOutcome.FAILED, summary=NO_ANSWER_SUMMARY, chat_id=chat_id, warnings=warnings
                    )
        clock.pause(POLL_PAUSE_SECONDS)
        now = clock.now()
    try:
        chat_app.interrupt_chat(chat_id)
    except ChatAppError as e:
        # The turn may have ended between the last poll and the interrupt; the run still took too long.
        logger.warning("The chat {} could not be interrupted after the deadline: {}", chat_id, e)
    return WakeOutcome(
        outcome=RunOutcome.TIMED_OUT,
        summary="The agent was still going when the time ran out.",
        chat_id=chat_id,
        warnings=warnings,
    )


def _is_turn_still_there(chat_app: ChatAppInterface, waited_on: WakeInFlight) -> bool:
    """Whether the chat is still at the turn a paused run waited on, or has answered it since; a chat that is
    neither (stopped, gone, or idle with no answer) gets a new recurrence instead."""
    try:
        status = chat_app.chat_status(waited_on.chat_id)
    except ChatAppError as e:
        logger.warning("Could not read the chat {} a paused run waited on; starting afresh: {}", waited_on.chat_id, e)
        return False
    if status in _BUSY_STATUSES:
        return True
    if status is not ChatStatusWord.IDLE:
        return False
    try:
        answer = chat_app.assistant_text_after(waited_on.chat_id, waited_on.opening_event_id)
    except ChatAppError as e:
        logger.warning("Could not read the chat {} a paused run waited on; starting afresh: {}", waited_on.chat_id, e)
        return False
    return answer is not None


def _wait_for_started_turn(
    chat_app: ChatAppInterface,
    clock: ClockInterface,
    started: RecurrenceStarted,
    deadline: datetime,
    on_blocked: Callable[[], None],
    on_chat_known: Callable[[str], None],
    on_turn_waited_on: Callable[[str, str | None], None],
) -> WakeOutcome:
    """Tell the run the chat and the turn, and wait for the turn of the recurrence the call started, whose reply
    follows the event that opens it."""
    on_chat_known(started.chat_id)
    on_turn_waited_on(started.chat_id, started.opening_event_id)
    warnings = (RunWarning.RESTARTED_PREVIOUS_RUN,) if started.is_busy_replaced else ()
    try:
        return _wait_for_turn(
            chat_app,
            clock,
            started.chat_id,
            started.opening_event_id,
            deadline,
            warnings,
            on_blocked,
        )
    except ChatAppError as e:
        return WakeOutcome(outcome=RunOutcome.FAILED, summary=str(e), chat_id=started.chat_id, warnings=warnings)


def wake_skill(
    routine_id: RoutineId,
    title: str,
    skill: str,
    # The chat the routine's state names: offered to be taken up, and what a wake that starts nothing reports.
    known_chat_id: str | None,
    # Carried by every attempt, so that a repeat of a call that did start gets that call's answer.
    request_id: RecurrenceRequestId,
    timeout: timedelta,
    chat_app: ChatAppInterface,
    clock: ClockInterface,
    # Told once the first time the agent waits on the user, so the run can be recorded as blocked.
    on_blocked: Callable[[], None],
    # Told the chat id as soon as one is known, so the state keeps it even if the run is cut short.
    on_chat_known: Callable[[str], None],
    # Told the chat and the event that opens the turn waited on, so a pause can hand the turn to the next run.
    on_turn_waited_on: Callable[[str, str | None], None],
    # The turn of this routine's chat the run a pause stopped was waiting on; None for none.
    resumed_wake: WakeInFlight | None,
    # Told before a new recurrence is asked for, and not by a wake that waits on the turn a paused run left, so what
    # an earlier turn left for its wake (a failure report) is dropped only when the turn waited on is a new one.
    on_new_turn: Callable[[], None],
) -> WakeOutcome:
    """Call newRecurrence under the routine's key with its slash command, asking again while the chat is converging
    or the chat app gives no answer, until the deadline; then wait for the turn and summarize. A wake that takes
    over the turn a paused run waited on waits on that turn instead, while the chat is still at it or has answered
    it: starting another would interrupt the agent the update brought back."""
    deadline = clock.now() + timeout
    if resumed_wake is not None and _is_turn_still_there(chat_app, resumed_wake):
        on_chat_known(resumed_wake.chat_id)
        on_turn_waited_on(resumed_wake.chat_id, resumed_wake.opening_event_id)
        try:
            return _wait_for_turn(
                chat_app, clock, resumed_wake.chat_id, resumed_wake.opening_event_id, deadline, (), on_blocked
            )
        except ChatAppError as e:
            return WakeOutcome(outcome=RunOutcome.FAILED, summary=str(e), chat_id=resumed_wake.chat_id, warnings=())
    on_new_turn()
    # What kept the recurrence from starting, which a wake that runs out of time reports, and how such a wake ends.
    hold_up = NOT_STARTED_IN_TIME_SUMMARY
    hold_up_outcome = RunOutcome.TIMED_OUT
    # Once the chat app says the chat may not be taken up, the routine gets a new chat, and the old one stays.
    is_taking_up = True
    while clock.now() < deadline:
        try:
            adopt_chat_id = _chat_to_take_up(chat_app, routine_id, known_chat_id) if is_taking_up else None
            answer = chat_app.new_recurrence(
                routine_id,
                title,
                slash_command_of(skill),
                request_id,
                adopt_chat_id,
                min(CALL_WAIT, deadline - clock.now()),
            )
        except ChatAppNoAnswerError as e:
            # The attempt may have started the recurrence; the same request id makes the repeat safe either way.
            logger.warning("No answer from the chat app for {}; asking again: {}", routine_id, e)
            hold_up = str(e)
            # A route still missing when the time runs out was never coming, so the run failed.
            hold_up_outcome = RunOutcome.FAILED if isinstance(e, ChatAppNoRouteError) else RunOutcome.TIMED_OUT
            clock.pause(RETRY_PAUSE_SECONDS)
            continue
        except ChatAppError as e:
            return WakeOutcome(outcome=RunOutcome.FAILED, summary=str(e), chat_id=known_chat_id, warnings=())
        match answer:
            case RecurrenceStarted():
                return _wait_for_started_turn(
                    chat_app, clock, answer, deadline, on_blocked, on_chat_known, on_turn_waited_on
                )
            case RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING):
                hold_up = answer.detail
                hold_up_outcome = RunOutcome.TIMED_OUT
                clock.pause(RETRY_PAUSE_SECONDS)
            case RecurrenceRefused(reason=RecurrenceRefusalReason.NOT_ADOPTABLE) if adopt_chat_id is not None:
                logger.info(
                    "The chat {} of {} may not be taken up; the routine gets a new chat", adopt_chat_id, routine_id
                )
                is_taking_up = False
            case RecurrenceRefused() | RecurrenceFailed():
                return WakeOutcome(
                    outcome=RunOutcome.FAILED, summary=answer.detail, chat_id=known_chat_id, warnings=()
                )
            case _ as unreachable:
                assert_never(unreachable)
    return WakeOutcome(outcome=hold_up_outcome, summary=hold_up, chat_id=known_chat_id, warnings=())
