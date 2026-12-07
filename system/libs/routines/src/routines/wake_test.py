from datetime import timedelta

from routines.chat_app import HttpChatApp
from routines.data_types import RecurrenceFailed
from routines.data_types import RecurrenceRefused
from routines.data_types import WakeOutcome
from routines.interfaces import ChatAppInterface
from routines.mock_chat_app_test import RecurrenceCall
from routines.mock_chat_app_test import ScriptedChatApp
from routines.mock_clock_test import FakeClock
from routines.mock_http_server_test import FakeHttpServer
from routines.primitives import ChatStatusWord
from routines.primitives import RecurrenceRefusalReason
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.primitives import RunWarning
from routines.testing import TEST_NOW
from routines.testing import started_answer
from routines.wake import NEVER_LISTED_SUMMARY
from routines.wake import NEVER_STARTED_SUMMARY
from routines.wake import NO_ANSWER_SUMMARY
from routines.wake import summary_of_message
from routines.wake import wake_skill

DIGEST = RoutineId("digest")
REQUEST_ID = RecurrenceRequestId("run-1")


def _wake(
    chat_app: ChatAppInterface, clock: FakeClock, known_chat_id: str | None, timeout: timedelta = timedelta(hours=1)
) -> tuple[WakeOutcome, list[bool], list[str]]:
    blocked: list[bool] = []
    known: list[str] = []
    outcome = wake_skill(
        routine_id=DIGEST,
        title="Digest",
        skill="digest",
        known_chat_id=known_chat_id,
        request_id=REQUEST_ID,
        timeout=timeout,
        chat_app=chat_app,
        clock=clock,
        on_blocked=lambda: blocked.append(True),
        on_chat_known=known.append,
    )
    return outcome, blocked, known


def _call(adopt_chat_id: str | None, wait: timedelta = timedelta(seconds=330)) -> RecurrenceCall:
    return RecurrenceCall(
        routine_id=DIGEST,
        title="Digest",
        opening_message="/digest",
        request_id=REQUEST_ID,
        adopt_chat_id=adopt_chat_id,
        wait=wait,
    )


def test_a_wake_with_no_chat_makes_one_call_and_started_ends_it_with_the_agents_reply(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "All set.")

    outcome, _, known = _wake(chat_app, clock, None)

    assert outcome == WakeOutcome(
        outcome=RunOutcome.SUCCEEDED, summary="All set.", chat_id="agent-created", warnings=()
    )
    assert chat_app.calls == [_call(None)]
    assert known == ["agent-created"]


def test_a_chat_the_state_names_that_the_chat_app_lists_is_the_chat_to_take_up(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.IDLE, ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    chat_app.findable[DIGEST] = "agent-labelled"

    outcome, _, _ = _wake(chat_app, clock, "agent-1")

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert chat_app.calls == [_call("agent-1")]


def test_a_chat_the_state_names_that_is_not_listed_gives_way_to_the_labelled_chat_and_then_to_none(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-labelled", is_chat_created=False)]
    chat_app.script("agent-labelled", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    chat_app.findable[DIGEST] = "agent-labelled"
    _wake(chat_app, clock, "agent-gone")

    chat_app.findable.clear()
    _wake(chat_app, clock, "agent-gone")

    assert [call.adopt_chat_id for call in chat_app.calls] == ["agent-labelled", None]


def test_a_call_that_replaced_a_busy_recurrence_warns_and_one_that_did_not_says_nothing(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        started_answer("agent-1", is_chat_created=False, is_busy_replaced=True),
        started_answer("agent-1", is_chat_created=False),
    ]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    replaced, _, _ = _wake(chat_app, clock, None)
    not_replaced, _, _ = _wake(chat_app, clock, None)

    assert replaced.outcome is RunOutcome.SUCCEEDED
    assert replaced.warnings == (RunWarning.RESTARTED_PREVIOUS_RUN,)
    assert not_replaced.outcome is RunOutcome.SUCCEEDED
    assert not_replaced.warnings == ()


def test_a_converging_chat_is_asked_again_with_the_same_request_id_until_it_starts(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING, detail="A handoff is in flight."),
        started_answer("agent-1", is_chat_created=False),
    ]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert chat_app.calls == [_call(None), _call(None)]
    assert clock.pauses, "the second call waits a moment after the first"


def test_a_chat_converging_until_the_deadline_is_a_timed_out_run_in_the_chat_apps_words(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING, detail="A handoff is in flight.")
    ]
    chat_app.script("agent-1", (ChatStatusWord.IDLE,), None)

    outcome, _, known = _wake(chat_app, clock, "agent-1", timeout=timedelta(minutes=2))

    assert outcome == WakeOutcome(
        outcome=RunOutcome.TIMED_OUT, summary="A handoff is in flight.", chat_id="agent-1", warnings=()
    )
    assert clock.now() - TEST_NOW >= timedelta(minutes=2)
    assert len(chat_app.calls) > 2
    assert chat_app.verbs == []
    assert known == []


def test_a_chat_that_may_not_be_taken_up_gives_way_at_once_and_for_good_to_a_new_chat(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        RecurrenceRefused(reason=RecurrenceRefusalReason.NOT_ADOPTABLE, detail="The chat is a room."),
        RecurrenceRefused(reason=RecurrenceRefusalReason.CONVERGING, detail="A call is in flight."),
        started_answer("agent-created", is_chat_created=True),
    ]
    chat_app.script("agent-room", (ChatStatusWord.IDLE,), None)
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    outcome, _, known = _wake(chat_app, clock, "agent-room", timeout=timedelta(seconds=200))

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.chat_id == "agent-created"
    # The second call goes at once; the third waits out the converging chat, and still names none.
    assert chat_app.calls == [
        _call("agent-room", wait=timedelta(seconds=200)),
        _call(None, wait=timedelta(seconds=200)),
        _call(None, wait=timedelta(seconds=195)),
    ]
    assert known == ["agent-created"]


def test_a_refusal_for_any_other_reason_is_a_failed_run_in_the_chat_apps_words(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        RecurrenceRefused(reason=RecurrenceRefusalReason.SIGNED_OUT, detail="The chat's account was signed out.")
    ]
    chat_app.script("agent-1", (ChatStatusWord.IDLE,), None)

    outcome, _, known = _wake(chat_app, clock, "agent-1")

    assert outcome == WakeOutcome(
        outcome=RunOutcome.FAILED, summary="The chat's account was signed out.", chat_id="agent-1", warnings=()
    )
    assert chat_app.calls == [_call("agent-1")]
    assert known == []


def test_a_recurrence_that_failed_to_start_is_a_failed_run_in_the_chat_apps_words(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [RecurrenceFailed(detail="The next agent could not be created.")]

    outcome, _, known = _wake(chat_app, clock, None)

    assert outcome == WakeOutcome(
        outcome=RunOutcome.FAILED, summary="The next agent could not be created.", chat_id=None, warnings=()
    )
    assert chat_app.calls == [_call(None)]
    assert known == []


def test_a_call_that_got_no_answer_is_repeated_with_the_same_request_id(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.unanswered_call_attempts = {0, 1}
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert [call.request_id for call in chat_app.calls] == [REQUEST_ID, REQUEST_ID, REQUEST_ID]


def test_a_chat_app_that_gives_no_answer_until_the_deadline_times_the_run_out_and_interrupts_nothing(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.unanswered_call_attempts = set(range(10_000))
    chat_app.script("agent-1", (ChatStatusWord.WORKING,), None)

    outcome, _, known = _wake(chat_app, clock, "agent-1", timeout=timedelta(minutes=2))

    assert outcome == WakeOutcome(
        outcome=RunOutcome.TIMED_OUT,
        summary="The chat app could not be reached (the connection dropped).",
        chat_id="agent-1",
        warnings=(),
    )
    assert clock.now() - TEST_NOW >= timedelta(minutes=2)
    assert chat_app.verbs == []
    assert known == []


def test_a_chat_app_with_no_recurrence_route_until_the_deadline_is_a_failed_run_naming_the_route(
    http_chat_app: HttpChatApp, http_server: FakeHttpServer, clock: FakeClock
) -> None:
    """A 404 is asked again, as a chat app older than the route still running during an update would clear it; one
    that never clears is a failure in words that name the route, not a bare time-out."""
    http_server.answer("GET", "/api/chats", (200, {"chats": [{"chat_id": "agent-1", "status": "idle"}]}))
    http_server.answer("POST", "/api/recurring-chats/routine:digest/recurrences", (404, {"detail": "Not Found"}))

    outcome, _, known = _wake(http_chat_app, clock, "agent-1", timeout=timedelta(minutes=2))

    assert outcome == WakeOutcome(
        outcome=RunOutcome.FAILED,
        summary="The chat app has no route for /api/recurring-chats/routine:digest/recurrences.",
        chat_id="agent-1",
        warnings=(),
    )
    assert clock.now() - TEST_NOW >= timedelta(minutes=2)
    assert len([request for request in http_server.requests if request.method == "POST"]) > 1
    assert known == []


def test_a_chat_app_that_gives_no_answer_to_the_lookup_is_waited_for_too(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.unanswered_poll_attempts = {0, 1}
    chat_app.script("agent-1", (ChatStatusWord.IDLE, ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    outcome, _, _ = _wake(chat_app, clock, "agent-1")

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert chat_app.calls == [_call("agent-1")]


def test_the_reply_is_read_after_the_event_that_opens_the_recurrence_or_from_the_start_of_a_new_chat(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [
        started_answer("agent-1", is_chat_created=False),
        started_answer("agent-created", is_chat_created=True),
    ]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")

    _wake(chat_app, clock, None)
    _wake(chat_app, clock, None)

    assert chat_app.cursors == ["agent-1:switch:1", None]


def test_a_fresh_chat_the_app_has_not_listed_yet_is_waited_for(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    """The chat app lists a just-created agent a moment after mngr made it; that moment is not a stopped agent."""
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    chat_app.unlisted_polls_by_chat["agent-created"] = 2

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.summary == "Done."


def test_a_fresh_chat_listed_as_stopped_before_its_harness_is_up_is_waited_for(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    """The chat app reads a just-created agent whose harness has not started yet as stopped; that is not a stop."""
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script(
        "agent-created",
        (ChatStatusWord.STOPPED, ChatStatusWord.STOPPED, ChatStatusWord.WORKING, ChatStatusWord.IDLE),
        "Done.",
    )

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.summary == "Done."


def test_a_fresh_chat_still_stopped_after_the_start_grace_is_a_failed_run(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.STOPPED,), None)

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == "The agent stopped before it finished."
    assert sum(clock.pauses) > 60


def test_a_fresh_chat_that_was_up_and_then_stops_fails_at_once(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    chat_app.script("agent-created", (ChatStatusWord.WORKING, ChatStatusWord.STOPPED), None)

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == "The agent stopped before it finished."
    assert sum(clock.pauses) < 5


def test_a_replaced_chat_the_app_has_not_listed_yet_is_waited_for(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    """A repeat of a call that started is answered from what the chat app stored, while its own view may not yet
    track the agent mngr lists for the chat: the chat app does not list the chat for that moment."""
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    chat_app.unlisted_polls_by_chat["agent-1"] = 2

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.summary == "Done."


def test_a_replaced_chat_listed_as_stopped_before_its_new_agent_is_up_is_waited_for(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    """A replaced chat runs on a new agent too, which the chat app may read as stopped while it starts."""
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script(
        "agent-1",
        (ChatStatusWord.STOPPED, ChatStatusWord.STOPPED, ChatStatusWord.WORKING, ChatStatusWord.IDLE),
        "Done.",
    )

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.summary == "Done."


def test_a_chat_the_app_listed_and_then_no_longer_lists_fails_at_once(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    """The minute is for a chat the chat app does not list yet; one it listed and then dropped is gone."""
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, None), None)

    outcome, _, _ = _wake(chat_app, clock, None)

    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == NEVER_LISTED_SUMMARY
    assert sum(clock.pauses) < 5


def test_a_fresh_chat_still_unlisted_after_the_start_grace_is_a_failed_run(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-created", is_chat_created=True)]
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == NEVER_LISTED_SUMMARY
    assert sum(clock.pauses) > 60


def test_a_chat_list_that_cannot_be_read_fails_the_run_but_keeps_the_known_chat(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.is_list_refused = True
    outcome, _, known = _wake(chat_app, clock, "agent-1")
    assert outcome.outcome is RunOutcome.FAILED
    assert "chat list" in outcome.summary
    assert outcome.chat_id == "agent-1"
    assert known == []
    assert chat_app.calls == []


def test_a_chat_app_unreachable_for_a_while_mid_turn_does_not_end_the_run(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    """A bounce of the chat app is not the agent's turn ending: the poll waits for it and the run still succeeds."""
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), "Done.")
    # The first poll finds the agent working; the next three, mid-turn, cannot be answered.
    chat_app.refused_poll_attempts = {1, 2, 3}
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert outcome.summary == "Done."


def test_a_chat_app_unreachable_past_the_grace_is_a_failed_run(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING,), None)
    chat_app.refused_poll_attempts = set(range(1, 10_000))
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.FAILED
    assert "chat list" in outcome.summary
    assert clock.now() - TEST_NOW < timedelta(minutes=3)


def test_a_stopped_agent_is_a_failed_run(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.STOPPED), None)
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == "The agent stopped before it finished."


def test_an_agent_whose_process_died_mid_turn_is_a_failed_run_not_a_timeout(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.IDLE, ChatStatusWord.WORKING, ChatStatusWord.INTERRUPTED), None)
    outcome, _, _ = _wake(chat_app, clock, "agent-1", timeout=timedelta(hours=2))
    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == "The agent stopped before it finished."
    assert sum(clock.pauses) < 600, "the run ends when the agent stops, not at its deadline"


def test_an_agent_waiting_on_the_user_is_reported_once_and_the_run_can_still_succeed(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script(
        "agent-1",
        (ChatStatusWord.ATTENTION, ChatStatusWord.ATTENTION, ChatStatusWord.WORKING, ChatStatusWord.IDLE),
        "Thanks, done.",
    )
    outcome, blocked, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.SUCCEEDED
    assert blocked == [True]


def test_a_chat_that_never_starts_is_a_failed_run_after_a_minute(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.IDLE,), None)
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == NEVER_STARTED_SUMMARY
    assert sum(clock.pauses) > 60


def test_a_chat_that_worked_and_went_idle_without_answering_is_a_failed_run_not_a_timeout(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING, ChatStatusWord.IDLE), None)
    outcome, _, _ = _wake(chat_app, clock, None)
    assert outcome.outcome is RunOutcome.FAILED
    assert outcome.summary == NO_ANSWER_SUMMARY
    assert 60 <= sum(clock.pauses) < 600, "the grace after the chat went idle, not the whole timeout"
    assert chat_app.verbs == []


def test_a_turn_past_the_timeout_is_interrupted(chat_app: ScriptedChatApp, clock: FakeClock) -> None:
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING,), None)
    outcome, _, _ = _wake(chat_app, clock, None, timeout=timedelta(minutes=2))
    assert outcome.outcome is RunOutcome.TIMED_OUT
    assert chat_app.verbs == [("agent-1", "interrupt")]


def test_an_interrupt_the_chat_app_refuses_leaves_the_run_timed_out(
    chat_app: ScriptedChatApp, clock: FakeClock
) -> None:
    """The turn may end between the last poll and the interrupt; the run still took longer than its time."""
    chat_app.recurrence_answers = [started_answer("agent-1", is_chat_created=False)]
    chat_app.script("agent-1", (ChatStatusWord.WORKING,), None)
    chat_app.is_interrupt_refused = True
    outcome, _, _ = _wake(chat_app, clock, None, timeout=timedelta(minutes=2))
    assert outcome.outcome is RunOutcome.TIMED_OUT
    assert chat_app.verbs == [("agent-1", "interrupt")]


def test_the_summary_is_the_first_real_line_of_the_message_without_its_heading_marks() -> None:
    assert summary_of_message("\n## Done\nThe rest.") == "Done"
    assert summary_of_message("x" * 300) == "x" * 200
    assert summary_of_message(None) == ""
