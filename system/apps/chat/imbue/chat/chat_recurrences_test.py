"""The call of ``newRecurrence``, its answers, and the runner that orders a call's steps."""

import json
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import pytest
from pydantic import ValidationError

from imbue.chat.accounts import Account
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.chat_autocompact import ChatAutocompactState
from imbue.chat.chat_records import ChatAgentEntry
from imbue.chat.chat_records import ChatRecord
from imbue.chat.chat_recurrences import LeftInFlightFindings
from imbue.chat.chat_recurrences import LeftInFlightSettlement
from imbue.chat.chat_recurrences import NextAgentFinding
from imbue.chat.chat_recurrences import OPENING_ACCEPTANCE_SECONDS
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceDeps
from imbue.chat.chat_recurrences import RecurrenceFailed
from imbue.chat.chat_recurrences import RecurrenceInterruptedError
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.chat_recurrences import RecurrenceRefused
from imbue.chat.chat_recurrences import RecurrenceReplacement
from imbue.chat.chat_recurrences import RecurrenceRunner
from imbue.chat.chat_recurrences import ReplacementCheck
from imbue.chat.chat_recurrences import UndoneReplacementClose
from imbue.chat.chat_recurrences import current_recurrence_id
from imbue.chat.chat_recurrences import entry_of_recurrence_started
from imbue.chat.chat_recurrences import opening_message_turn
from imbue.chat.chat_recurrences import replacement_handoff_record
from imbue.chat.chat_recurrences import replacement_refusal
from imbue.chat.chat_recurrences import settlement_of_call_left_in_flight
from imbue.chat.chat_transcript import agent_switch_event_id
from imbue.chat.errors import ChatAppError
from imbue.chat.harnesses.claude.session_parser import parse_lines
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.models import AgentCreationError
from imbue.chat.models import AgentStateItem
from imbue.chat.models import ChatCreationOutcome
from imbue.chat.models import ModelPick
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatStatus
from imbue.chat.primitives import CreateTemplate
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.recurring_chats import FailedRecurrenceAnswer
from imbue.chat.recurring_chats import MAX_ABANDONED_REQUEST_COUNT
from imbue.chat.recurring_chats import RecurrenceOutcome
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatEntry
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.recurring_chats import StartedRecurrenceAnswer
from imbue.chat.testing import EventsReader
from imbue.chat.testing import FakeHandoffWorkspace
from imbue.chat.testing import genuine_user_turn
from imbue.chat.testing import write_failing_mngr_binary
from imbue.concurrency_group.event_utils import ShutdownEvent
from imbue.imbue_common.frozen_model import FrozenModel


def test_the_refusal_reasons_are_exactly_the_codes_of_the_spec() -> None:
    """A caller branches on these strings, so none may be added, dropped or respelled unnoticed."""
    assert sorted(reason.value for reason in RecurrenceRefusalReason) == [
        "account_unavailable",
        "busy",
        "converging",
        "no_account",
        "not_adoptable",
        "room",
        "signed_out",
        "unavailable",
    ]


@pytest.mark.parametrize("empty_field", ["opening_message", "request_id"])
def test_a_call_with_no_opening_message_or_no_request_id_is_not_a_call(empty_field: str) -> None:
    """The opening message is required, and a repeat is known only by its request id."""
    arguments: dict[str, Any] = {
        "recipe": RecurrenceRecipe(title="Updates", template=CreateTemplate.CHAT, labels={}),
        "opening_message": "/update-self",
        "request_id": "attempt-1",
        "interrupt": False,
        "account": None,
    }
    assert RecurrenceCall(**arguments).request_id == "attempt-1"

    arguments_with_one_empty: dict[str, Any] = {**arguments, empty_field: ""}
    with pytest.raises(ValidationError, match=empty_field):
        RecurrenceCall(**arguments_with_one_empty)


def _updates_call() -> RecurrenceCall:
    return RecurrenceCall(
        recipe=RecurrenceRecipe(title="Updates", template=CreateTemplate.CHAT, labels={}),
        opening_message="/update-self",
        request_id="attempt-1",
        interrupt=False,
        account=None,
    )


_CLOSED: Final[UndoneReplacementClose] = UndoneReplacementClose(held_sends=(), is_closed=True)


def _replacement_deps(workspace: FakeHandoffWorkspace) -> dict[str, Any]:
    """The replacement steps' callables, bound to the workspace stand-in, as a handoff's runner is."""
    return dict(
        mngr_binary=str(workspace.tmp_path / "fake-mngr"),
        work_dir=workspace.tmp_path,
        update_record=workspace.update_record,
        take_next_held_send=workspace.take_next_held_send,
        get_agent_state=workspace.get_agent_state,
        get_agent_info=workspace.get_agent_info,
        resolve_account=lambda account_id: None,
        deliver=workspace.deliver,
        report_undelivered=workspace.report_undelivered,
        apply_model=workspace.apply_model,
        apply_launch_fast_mode=workspace.apply_launch_fast_mode,
        ensure_watcher=workspace.ensure_watcher,
        stop_agent=workspace.stop_agent,
        destroy_agent=workspace.destroy_agent,
        note_agent_renamed=workspace.note_agent_renamed,
        note_agent_created=workspace.note_agent_created,
        build_create_command=workspace.build_create_command,
        get_autocompact_state=lambda chat_id: None,
        publish_switch=workspace.publish_switch,
        now=lambda: None,
        sleep=workspace.sleep,
        read_record=workspace.read_record,
        # The stand-in's read holds the marker of every switch.
        opening_event_id_of_switch=agent_switch_event_id,
        read_model_pick=lambda agent_id: None,
        wait_for_sends_to_land=lambda agent_id: None,
        monotonic=workspace.monotonic,
        end_runners=lambda chat_id: None,
        remove_agent=lambda agent_id: None,
        deliver_to_agent=lambda chat_id, agent_id, held_sends: None,
        close_replacement_started=lambda key, request_id, started, started_at: None,
        pending_permission_requests_before=lambda chat_id, next_agent_id: (),
        pending_secret_requests=lambda chat_id: (),
        note_abandoned_requests=lambda key, handoff_id, abandoned_requests: None,
        leave_commit_unfinished=lambda key, started: None,
        request_window=lambda chat_id: None,
        stop_workers=lambda chat_id: None,
        prune=lambda chat_id: None,
        close_undone_replacement=lambda key, undo: _CLOSED,
        end_call=lambda key, ending: None,
        leave_undo_stuck=lambda key, undo, ending: None,
        close_call_of_deleted_chat=lambda key, ending: None,
    )


def _runner_recording_its_steps(
    tmp_path: Path, steps: list[tuple[Any, ...]], create_chat: Callable[[RecurrenceCall, ChatId], None]
) -> RecurrenceRunner:
    """A runner over a manager that only writes down what it is asked to do, whose every create settles as one
    that made nothing, and whose every undo finds nothing it cannot remove."""

    def discard_created_chat(chat_id: ChatId) -> bool:
        steps.append(("discard_created_chat", chat_id))
        return True

    log, fail_dir = write_failing_mngr_binary(tmp_path)
    workspace = FakeHandoffWorkspace(tmp_path=tmp_path, chat_id=ChatId("agent-1f0e"), mngr_log=log, fail_dir=fail_dir)
    return RecurrenceRunner.build(
        RecurrenceDeps(
            **_replacement_deps(workspace),
            shutdown_event=ShutdownEvent.build_root(),
            create_chat=create_chat,
            wait_for_chat_creation=lambda chat_id: ChatCreationOutcome(is_created=False, error="mngr said no"),
            record_message_sent=lambda chat_id: steps.append(("record_message_sent", chat_id)),
            close_started=lambda key, request_id, chat_id, started_at: steps.append(
                ("close_started", key, request_id, chat_id)
            ),
            discard_created_chat=discard_created_chat,
            close_undone_first_call=lambda key, ending: steps.append(("close_undone_first_call", key, ending)),
            remove_first_call_entry=lambda key: steps.append(("remove_first_call_entry", key)),
        )
    )


def test_a_create_that_cannot_start_is_undone_and_answered_failed_with_its_reason(tmp_path: Path) -> None:
    """A title no agent can be named after, or a folder that cannot be written, refuses the create before any
    ``mngr create`` runs. The key's entry is on disk by then, so the call is undone as a failed create is."""
    steps: list[tuple[Any, ...]] = []
    key = RecurringChatKey("update")
    chat_id = ChatId("agent-1f0e")

    def refuse_the_create(call: RecurrenceCall, chat_id: ChatId) -> None:
        raise AgentCreationError("Chat name '!!!' contains no usable characters")

    _runner_recording_its_steps(tmp_path, steps, refuse_the_create).create_recurring_chat(
        key, _updates_call(), chat_id
    )

    assert steps == [
        ("discard_created_chat", chat_id),
        (
            "close_undone_first_call",
            key,
            RecurrenceFailed(
                answer=FailedRecurrenceAnswer(
                    outcome=RecurrenceOutcome.FAILED, detail="Chat name '!!!' contains no usable characters"
                )
            ),
        ),
    ]


def test_a_call_cut_short_by_the_stop_raises_an_error_of_the_chat_apps_own() -> None:
    """Every error the chat app raises has its base, so that a caller can tell the chat app's errors from any other."""
    with pytest.raises(ChatAppError):
        raise RecurrenceInterruptedError("The chat app stopped while the recurrence was starting")


_NOW: Final[datetime] = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
_ANTHROPIC_ACCOUNT: Final[Account] = Account(id="acct-anthropic", lane="anthropic", seq=1, display="Anthropic")
_OPENAI_ACCOUNT: Final[Account] = Account(id="acct-openai", lane="openai", seq=2, display="OpenAI")
_PREVIOUS_MODEL: Final[ModelPick] = ModelPick(model_id="claude-opus-4-1", effort="high", fast=False)


class _ReplacementInFlight(FrozenModel):
    """A replacement a call wrote down, over the workspace stand-in, and what the runner told the manager."""

    model_config = {"arbitrary_types_allowed": True}

    workspace: FakeHandoffWorkspace
    replacement: RecurrenceReplacement
    told: list[tuple[Any, ...]]


def _replacement_in_flight(tmp_path: Path, account: Account, harness: HarnessType) -> _ReplacementInFlight:
    """A claude chat of one agent whose key's call is in flight, moving to ``account`` on ``harness``."""
    log, fail_dir = write_failing_mngr_binary(tmp_path)
    (tmp_path / "work").mkdir()
    chat_id = ChatId(f"agent-{uuid4().hex}")
    workspace = FakeHandoffWorkspace(tmp_path=tmp_path, chat_id=chat_id, mngr_log=log, fail_dir=fail_dir)
    workspace.agents[chat_id] = AgentStateItem(
        id=chat_id,
        name="Morning-digest",
        state="RUNNING",
        labels={"display_name": "Morning digest", "account": _ANTHROPIC_ACCOUNT.id},
        work_dir=str(tmp_path / "work"),
        harness=HarnessType.CLAUDE,
    )
    retiring = ChatAgentEntry(
        seq=1,
        agent_id=chat_id,
        lane="anthropic",
        account_id=_ANTHROPIC_ACCOUNT.id,
        harness=HarnessType.CLAUDE,
        started_at=_NOW,
    )
    call = _updates_call()
    handoff = replacement_handoff_record(
        handoff_id=uuid4().hex,
        request_id=call.request_id,
        started_at=_NOW,
        account=account,
        harness=harness,
        retiring=retiring,
        next_agent_id=f"agent-{uuid4().hex}",
        chat_name="Morning-digest",
        chat_title="Morning digest",
        project_label="",
    )
    workspace.store.write(ChatRecord(chat_id=chat_id, agents=(retiring,), handoff=handoff))
    replacement = RecurrenceReplacement(
        key=RecurringChatKey("update"),
        request_id=call.request_id,
        opening_message=call.opening_message,
        recipe=call.recipe,
        chat_id=chat_id,
        handoff=handoff,
        retiring=retiring,
        recurrence=2,
        is_busy_replaced=False,
        is_previous_agent_renamed_aside=True,
    )
    return _ReplacementInFlight(workspace=workspace, replacement=replacement, told=[])


def _replacement_runner(in_flight: _ReplacementInFlight, **overrides: Any) -> RecurrenceRunner:
    """A runner over the stand-in, whose previous agent recorded ``_PREVIOUS_MODEL`` and whose agents write every send
    to their transcripts as a user turn carrying it; every close it asks of the manager is written down in
    ``in_flight.told``."""
    told = in_flight.told
    workspace = in_flight.workspace

    def deliver_taken_as_a_turn(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        outcome = workspace.deliver(agent_info, text, message_id)
        workspace.events_by_agent.setdefault(agent_info.id, []).append(genuine_user_turn(text, f"turn-{message_id}"))
        return outcome

    bound: dict[str, Any] = {
        **_replacement_deps(workspace),
        "deliver": deliver_taken_as_a_turn,
        "resolve_account": lambda account_id: _OPENAI_ACCOUNT
        if account_id == _OPENAI_ACCOUNT.id
        else _ANTHROPIC_ACCOUNT,
        "get_autocompact_state": lambda chat_id: ChatAutocompactState(is_enabled=False),
        "now": lambda: _NOW,
        "read_model_pick": lambda agent_id: _PREVIOUS_MODEL,
        "close_replacement_started": lambda key, request_id, started, started_at: told.append(("started", started)),
        "close_undone_replacement": lambda key, undo: told.append(("undone", undo.failure)) or _CLOSED,
        "end_call": lambda key, ending: told.append(("ended", ending)),
        "shutdown_event": ShutdownEvent.build_root(),
        "create_chat": lambda call, chat_id: None,
        "wait_for_chat_creation": lambda chat_id: None,
        "record_message_sent": lambda chat_id: None,
        "close_started": lambda key, request_id, chat_id, started_at: None,
        "discard_created_chat": lambda chat_id: True,
        "close_undone_first_call": lambda key, ending: None,
        "remove_first_call_entry": lambda key: None,
    }
    return RecurrenceRunner.build(RecurrenceDeps(**{**bound, **overrides}))


def test_the_next_agent_on_the_same_harness_takes_the_previous_agents_model_before_its_opening_message(
    tmp_path: Path,
) -> None:
    """The model and the effort carry, and are in force before the first turn."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    _replacement_runner(in_flight).replace_chat_agent(in_flight.replacement)

    next_id = in_flight.replacement.handoff.next_agent_id
    assert in_flight.workspace.applied == [(next_id, _PREVIOUS_MODEL)]
    assert in_flight.workspace.steps == ["apply", f"deliver:recurrence-{in_flight.replacement.request_id}"]
    assert [told[0] for told in in_flight.told] == ["started"]


def test_the_next_agent_on_another_harness_starts_on_that_harnesss_default_model(tmp_path: Path) -> None:
    """A model is the harness's own, so an account on another harness resets it."""
    in_flight = _replacement_in_flight(tmp_path, _OPENAI_ACCOUNT, HarnessType.CODEX)
    _replacement_runner(in_flight).replace_chat_agent(in_flight.replacement)

    next_id = in_flight.replacement.handoff.next_agent_id
    assert in_flight.workspace.applied == []
    assert in_flight.workspace.launch_fast_applied == [(in_flight.replacement.chat_id, next_id)]
    assert in_flight.workspace.steps == [f"deliver:recurrence-{in_flight.replacement.request_id}"]


def test_a_model_the_next_agent_refuses_fails_the_call_with_a_sentence_that_names_the_model(tmp_path: Path) -> None:
    """A setting the next agent refuses fails the call, which falls back to nothing and says which setting was
    refused."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    in_flight.workspace.is_model_apply_refused = True
    _replacement_runner(in_flight).replace_chat_agent(in_flight.replacement)

    (undone, ended) = in_flight.told
    match ended:
        case ("ended", RecurrenceFailed() as failed):
            assert "claude-opus-4-1" in failed.answer.detail and "effort high" in failed.answer.detail
        case _:
            raise AssertionError(f"the call did not fail: {in_flight.told}")
    assert undone[0] == "undone"
    assert in_flight.workspace.steps == []


def test_a_read_of_the_previous_agents_model_that_raises_is_undone_and_its_error_goes_on(tmp_path: Path) -> None:
    """The read of the previous agent's model comes after the call is written in flight, so an error it raises, which
    no step names, is undone, keeping no answer, and goes on to the thread's handler."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)

    def read_model_pick(agent_id: str) -> ModelPick | None:
        raise OSError("the previous agent's model state cannot be read")

    with pytest.raises(OSError, match="the previous agent's model state cannot be read"):
        _replacement_runner(in_flight, read_model_pick=read_model_pick).replace_chat_agent(in_flight.replacement)

    assert in_flight.told == [("undone", None)]


def test_a_next_agent_that_is_not_tracked_fails_the_call_with_a_sentence_that_names_no_model(tmp_path: Path) -> None:
    """The sentence names the step that failed, and a model only when the model was refused."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    _replacement_runner(in_flight, note_agent_created=lambda agent_state: None).replace_chat_agent(
        in_flight.replacement
    )

    match in_flight.told[-1]:
        case ("ended", RecurrenceFailed() as failed):
            assert failed.answer.detail.startswith("The chat's next agent was not tracked: ")
            assert "claude-opus-4-1" not in failed.answer.detail
        case _:
            raise AssertionError(f"the call did not fail: {in_flight.told}")


@pytest.mark.parametrize("display", [DisplayKind.HIDDEN, DisplayKind.CHIP])
def test_a_message_carrying_the_opening_words_that_is_no_user_turn_is_not_the_opening_taken(
    tmp_path: Path, display: DisplayKind
) -> None:
    """The next agent has accepted the opening message once a genuine user turn carries it. A hidden line or a chip
    carrying the same words is not one, so the call waits out the bound and fails as a call whose opening message was
    not taken."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    workspace = in_flight.workspace

    def deliver_shown_as_no_turn(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        outcome = workspace.deliver(agent_info, text, message_id)
        workspace.events_by_agent.setdefault(agent_info.id, []).append(
            {**genuine_user_turn(text, f"turn-{message_id}"), "display": display.value, "display_label": "Framework"}
        )
        return outcome

    _replacement_runner(in_flight, deliver=deliver_shown_as_no_turn).replace_chat_agent(in_flight.replacement)

    not_taken = RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED,
            detail="The chat's next agent did not accept the opening message: no turn carrying it reached its "
            f"transcript within {OPENING_ACCEPTANCE_SECONDS:g}s of its delivery",
        )
    )
    assert in_flight.told == [("undone", not_taken.answer), ("ended", not_taken)]
    assert workspace.clock >= OPENING_ACCEPTANCE_SECONDS


def test_a_next_agent_gone_before_it_takes_the_opening_message_fails_the_call_with_a_sentence_that_says_so(
    tmp_path: Path,
) -> None:
    """The sentence says why the call failed. A next agent mngr stops listing before a turn carrying the opening
    message reaches its transcript ends the wait at once, with no bound run out."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    workspace = in_flight.workspace

    def deliver_then_go(agent_info: AgentInfo, text: str, message_id: str) -> SendOutcome:
        outcome = workspace.deliver(agent_info, text, message_id)
        del workspace.agents[agent_info.id]
        return outcome

    _replacement_runner(in_flight, deliver=deliver_then_go).replace_chat_agent(in_flight.replacement)

    gone = RecurrenceFailed(
        answer=FailedRecurrenceAnswer(
            outcome=RecurrenceOutcome.FAILED,
            detail="The chat's next agent did not accept the opening message: mngr no longer lists it",
        )
    )
    assert in_flight.told == [("undone", gone.answer), ("ended", gone)]
    assert workspace.clock < OPENING_ACCEPTANCE_SECONDS


def test_a_turn_with_no_time_it_can_read_begins_the_recurrence_when_the_look_that_found_it_read_the_transcript(
    tmp_path: Path,
) -> None:
    """A recurrence begins when its agent takes the opening message, which is the time the harness wrote on the turn.
    For a turn that carries none, it is the time of the look at the transcript that found the turn: later than the
    delivery, and earlier than the commit, which here takes five seconds."""
    in_flight = _replacement_in_flight(tmp_path, _ANTHROPIC_ACCOUNT, HarnessType.CLAUDE)
    workspace = in_flight.workspace
    opening_turn = {
        key: value
        for key, value in genuine_user_turn(in_flight.replacement.opening_message, "turn-opening").items()
        if key != "timestamp"
    }
    turn_shown_after_seconds = 1.0
    begun_at: list[datetime] = []

    def transcript_showing_the_turn_late(agent_info: AgentInfo) -> EventsReader:
        is_shown = agent_info.id == in_flight.replacement.handoff.next_agent_id
        return EventsReader([opening_turn] if is_shown and workspace.clock >= turn_shown_after_seconds else [])

    _replacement_runner(
        in_flight,
        deliver=workspace.deliver,
        ensure_watcher=transcript_showing_the_turn_late,
        now=lambda: _NOW + timedelta(seconds=workspace.clock),
        record_message_sent=lambda chat_id: workspace.sleep(5.0),
        close_replacement_started=lambda key, request_id, started, started_at: begun_at.append(started_at),
    ).replace_chat_agent(in_flight.replacement)

    assert begun_at == [_NOW + timedelta(seconds=turn_shown_after_seconds)]


_SIGNED_OUT: Final[RecurrenceRefused] = RecurrenceRefused(
    reason=RecurrenceRefusalReason.SIGNED_OUT, detail="no such account: acct-gone"
)


@pytest.mark.parametrize(
    ("is_room", "is_converging", "status", "interrupt", "account_refusal", "expected"),
    [
        (True, True, ChatStatus.WORKING, False, _SIGNED_OUT, RecurrenceRefusalReason.ROOM),
        (False, True, ChatStatus.WORKING, False, _SIGNED_OUT, RecurrenceRefusalReason.CONVERGING),
        (False, True, ChatStatus.IDLE, True, None, RecurrenceRefusalReason.CONVERGING),
        (False, False, ChatStatus.ATTENTION, False, _SIGNED_OUT, RecurrenceRefusalReason.BUSY),
        (False, False, ChatStatus.WORKING, True, _SIGNED_OUT, RecurrenceRefusalReason.SIGNED_OUT),
        (False, False, ChatStatus.IDLE, False, _SIGNED_OUT, RecurrenceRefusalReason.SIGNED_OUT),
        (False, False, ChatStatus.STOPPED, False, None, None),
        (False, False, ChatStatus.INTERRUPTED, False, None, None),
        (False, False, ChatStatus.BACKGROUND, True, None, None),
    ],
    ids=[
        "room-first",
        "converging-before-busy",
        "converging-whatever-interrupt",
        "busy-before-the-account",
        "the-account-when-interrupting-a-busy-chat",
        "the-account-of-an-idle-chat",
        "a-stopped-chat-goes-ahead",
        "a-chat-whose-turn-was-cut-off-goes-ahead",
        "a-busy-chat-the-call-may-interrupt-goes-ahead",
    ],
)
def test_a_replacement_is_refused_for_what_the_chat_is_then_what_it_is_doing_then_where_it_would_run(
    is_room: bool,
    is_converging: bool,
    status: ChatStatus,
    interrupt: bool,
    account_refusal: RecurrenceRefused | None,
    expected: RecurrenceRefusalReason | None,
) -> None:
    """When several refusals hold, the call is refused for the first in that order."""
    refusal = replacement_refusal(
        ReplacementCheck(
            is_room=is_room,
            converging_detail="This chat is switching to Codex and is summarizing" if is_converging else None,
            status=status,
            interrupt=interrupt,
            account_refusal=account_refusal,
        )
    )

    assert (refusal.reason if refusal is not None else None) is expected


def test_the_abandoned_requests_a_commit_notes_keep_the_newest_64() -> None:
    """The list keeps the newest 64, so the oldest leave it first."""
    noted_before = tuple(f"perm-{uuid4().hex}" for _ in range(MAX_ABANDONED_REQUEST_COUNT - 1))
    newly_abandoned = tuple(f"perm-{uuid4().hex}" for _ in range(3))
    entry = RecurringChatEntry(
        chat_id=ChatId("agent-5d0c"),
        recurrence=7,
        started_at=_NOW,
        last_request=None,
        in_flight=None,
        abandoned_requests=noted_before,
    )
    answer = StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id="agent-9e41",
        recurrence=8,
        is_chat_created=False,
        is_busy_replaced=False,
        opening_event_id="agent-5d0c:switch:7",
    )

    started = entry_of_recurrence_started(entry, "run-8", answer, _NOW, newly_abandoned)

    assert started.abandoned_requests == (*noted_before[2:], *newly_abandoned)


def test_a_request_a_later_commit_notes_again_is_listed_once_among_the_newest() -> None:
    """A secret request nobody answers is still pending at the next commit, which notes it again: it is listed once,
    where the newest are, so that repeats cannot push other requests out of the 64."""
    still_pending, answered_since = f"secret-{uuid4().hex}", f"perm-{uuid4().hex}"
    newly_abandoned = f"perm-{uuid4().hex}"
    entry = RecurringChatEntry(
        chat_id=ChatId("agent-5d0c"),
        recurrence=7,
        started_at=_NOW,
        last_request=None,
        in_flight=None,
        abandoned_requests=(still_pending, answered_since),
    )
    answer = StartedRecurrenceAnswer(
        outcome=RecurrenceOutcome.STARTED,
        agent_id="agent-9e41",
        recurrence=8,
        is_chat_created=False,
        is_busy_replaced=False,
        opening_event_id="agent-5d0c:switch:7",
    )

    started = entry_of_recurrence_started(entry, "run-8", answer, _NOW, (newly_abandoned, still_pending))

    assert started.abandoned_requests == (answered_since, newly_abandoned, still_pending)


_ABSENT: Final[NextAgentFinding] = NextAgentFinding.ABSENT
_NO_TURN: Final[NextAgentFinding] = NextAgentFinding.WITHOUT_TURN
_TURN: Final[NextAgentFinding] = NextAgentFinding.WITH_TURN


@pytest.mark.parametrize(
    (
        "is_chat_being_created",
        "is_call_on_record",
        "is_next_on_record",
        "next_agent",
        "is_archived",
        "is_answered_failed",
        "is_chat_deleted",
        "expected",
    ),
    [
        (True, False, False, _ABSENT, False, False, False, LeftInFlightSettlement.DISCARD_CHAT),
        (True, False, False, _NO_TURN, False, False, False, LeftInFlightSettlement.DISCARD_CHAT),
        (True, False, False, _TURN, False, False, False, LeftInFlightSettlement.START_FIRST_RECURRENCE),
        (False, False, False, _ABSENT, False, False, False, LeftInFlightSettlement.CLEAR_CALL),
        (False, True, False, _ABSENT, False, False, False, LeftInFlightSettlement.UNDO),
        (False, True, False, _NO_TURN, False, False, False, LeftInFlightSettlement.UNDO),
        (False, True, False, _TURN, False, False, False, LeftInFlightSettlement.COMMIT),
        (False, True, False, _ABSENT, True, False, False, LeftInFlightSettlement.COMMIT),
        (False, True, False, _NO_TURN, True, False, False, LeftInFlightSettlement.COMMIT),
        (False, True, True, _NO_TURN, True, False, False, LeftInFlightSettlement.COMMIT),
        (False, False, True, _TURN, True, False, False, LeftInFlightSettlement.COMMIT),
        (False, True, False, _TURN, False, True, False, LeftInFlightSettlement.UNDO),
        (False, False, False, _ABSENT, False, True, False, LeftInFlightSettlement.CLEAR_CALL),
        (False, False, False, _NO_TURN, False, False, True, LeftInFlightSettlement.DROP_KEY),
        (False, False, False, _TURN, False, True, True, LeftInFlightSettlement.DROP_KEY),
    ],
    ids=[
        "first-call-no-agent",
        "first-call-agent-without-a-turn",
        "first-call-agent-took-its-opening-message",
        "only-the-file-names-the-call",
        "no-next-agent",
        "next-agent-without-a-turn",
        "next-agent-took-its-opening-message",
        "previous-agent-archived-no-next-agent",
        "previous-agent-archived-next-agent-without-a-turn",
        "record-lists-the-next-agent",
        "record-lists-the-next-agent-and-its-held-sends-were-delivered",
        "answered-failed-next-agent-took-its-opening-message-since",
        "answered-failed-and-cleared-off-the-record",
        "chat-deleted-next-agent-without-a-turn",
        "chat-deleted-after-the-call-was-answered-failed",
    ],
)
def test_a_call_left_in_flight_is_settled_by_the_row_of_spec_6_3_that_what_is_found_matches(
    is_chat_being_created: bool,
    is_call_on_record: bool,
    is_next_on_record: bool,
    next_agent: NextAgentFinding,
    is_archived: bool,
    is_answered_failed: bool,
    is_chat_deleted: bool,
    expected: LeftInFlightSettlement,
) -> None:
    """What settles a call left in flight, case by case, among them: only the file names the call (nothing to undo);
    the previous agent carries its archival name (the commit had begun, so it is finished whatever the next agent's
    transcript holds); the call was answered ``failed``, its undo stuck (undone whatever the next agent has taken
    since); and the chat was deleted under the call (its key goes with it)."""
    findings = LeftInFlightFindings(
        is_chat_being_created=is_chat_being_created,
        is_call_on_record=is_call_on_record,
        is_next_agent_on_record=is_next_on_record,
        next_agent=next_agent,
        is_previous_agent_archived=is_archived,
        is_answered_failed=is_answered_failed,
        is_chat_deleted=is_chat_deleted,
    )

    assert settlement_of_call_left_in_flight(findings) is expected


# What Claude 2.1.323 wrote to its session file for a skill command whose arguments followed a blank line.
_RECORDED_SKILL_COMMAND: Final[str] = (
    "<command-message>word-probe</command-message>\n<command-name>/word-probe</command-name>\n"
    "<command-args>What made-up word were you asked to remember?\nAnswer with the word alone.</command-args>"
)


def test_a_skill_command_claude_recorded_with_its_arguments_is_the_opening_message_that_carried_them() -> None:
    """Claude records a slash command as its expansion, which the transcript gives back as ``/name args``, without
    the blank line an update's opening message puts between the command and its notes. The words are the opening
    message's, so the agent took it; other arguments are another message."""
    events = parse_lines(
        [
            json.dumps(
                {
                    "type": "user",
                    "uuid": "u-1",
                    "timestamp": "2026-12-01T02:38:07.641Z",
                    "message": {"role": "user", "content": _RECORDED_SKILL_COMMAND},
                }
            )
        ]
    )

    assert (
        opening_message_turn(
            events, "/word-probe\n\nWhat made-up word were you asked to remember?\nAnswer with the word alone."
        )
        == events[0]
    )
    assert opening_message_turn(events, "/word-probe\n\nWhat made-up word were you asked to forget?") is None


# The update's opening is a skill command and notes after a blank line; with a version the user chose and no backup
# configured it runs to 1105 characters.
_LONG_OPENING: Final[str] = "/update-self\n\n" + "\n".join(
    f"Note {number}: carry on with the run as the skill says, and do not stop to ask about it." for number in range(14)
)


def test_a_long_opening_claude_recorded_as_a_paste_is_the_opening_message_taken() -> None:
    """mngr delivers a message of 1024 characters or more as a paste, and Claude Code 2.1.331 records a whole message
    pasted while it is idle between a pair of ``<pasted_content>`` tags (the form main's
    ``harnesses/claude/session_parser_test.py`` pins in ``_pasted_while_idle``). The transcript gives the opening back
    as it was sent, so the agent took it."""
    assert len(_LONG_OPENING) >= 1105
    recorded = f'\n\n<pasted_content id="2f88">\n{_LONG_OPENING}\n</pasted_content id="2f88">\n'
    events = parse_lines(
        [
            json.dumps(
                {
                    "type": "user",
                    "uuid": "u-1",
                    "timestamp": "2026-12-07T10:00:00.000Z",
                    "message": {"role": "user", "content": recorded},
                }
            )
        ]
    )

    assert opening_message_turn(events, _LONG_OPENING) == events[0]


def _listed_agent(agent_id: str, labels: dict[str, str]) -> AgentStateItem:
    return AgentStateItem(
        id=agent_id, name=agent_id, state="STOPPED", labels=labels, work_dir="", harness=HarnessType.CLAUDE
    )


def _recurrence_labels(first_agent_id: str, number: int) -> dict[str, str]:
    return {RECURRENCE_ID_LABEL_KEY: f"recurrence-{first_agent_id}", RECURRENCE_SEQ_LABEL_KEY: str(number)}


def test_a_chats_current_recurrence_is_the_id_carried_forward_through_its_listed_agents() -> None:
    """An agent with no id belongs to the recurrence of the agent before it, and a chat none of whose listed agents
    carries one is on its first, whose id is the prefix followed by the chat's id."""
    chat_id = ChatId(f"agent-{uuid4().hex}")
    second_first, third_first = f"agent-{uuid4().hex}", f"agent-{uuid4().hex}"
    taken_up = _listed_agent(chat_id, {"routine": "morning-digest"})
    second = _listed_agent(second_first, _recurrence_labels(second_first, 2))
    switched_to_by_an_older_build = _listed_agent(f"agent-{uuid4().hex}", {})
    third = _listed_agent(third_first, _recurrence_labels(third_first, 3))

    assert current_recurrence_id(chat_id, ()) == f"recurrence-{chat_id}"
    assert current_recurrence_id(chat_id, (taken_up,)) == f"recurrence-{chat_id}"
    assert current_recurrence_id(chat_id, (taken_up, second)) == f"recurrence-{second_first}"
    assert (
        current_recurrence_id(chat_id, (taken_up, second, switched_to_by_an_older_build))
        == f"recurrence-{second_first}"
    )
    assert (
        current_recurrence_id(chat_id, (taken_up, second, switched_to_by_an_older_build, third))
        == f"recurrence-{third_first}"
    )
