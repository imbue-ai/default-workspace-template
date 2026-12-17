from datetime import datetime
from datetime import timedelta

from app_manifest.hardening import HardeningState
from app_manifest.hardening import HardeningStatus
from caretaker.check import ASK_AGAIN_AFTER
from caretaker.check import CheckDecision
from caretaker.check import LOOK_AGAIN_AFTER
from caretaker.check import WEEKLY_NOTE_EVERY
from caretaker.check import WakeReason
from caretaker.check import decide
from caretaker.check import restart_clock_at_handover
from caretaker.findings import Finding
from caretaker.state import CaretakerState
from caretaker.state import FindingKind
from caretaker.state import FindingStatus
from caretaker.state import PassRecord
from caretaker.state import PassStatus
from caretaker.testing import TEST_COMMIT
from caretaker.testing import TEST_NOW
from caretaker.testing import TEST_QUIET_HOURS
from caretaker.testing import make_creation
from caretaker.testing import make_finding
from caretaker.testing import make_hardening
from caretaker.tickets import AgentStanding
from caretaker.tickets import StaleState
from caretaker.tickets import StaleTicket
from caretaker.tickets import TicketKind
from caretaker.updates import NO_UPDATE
from caretaker.updates import UpdateNight
from caretaker.updates import UpdateReading
from caretaker.updates import UpdateStanding
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr

_BROKEN_ROUTINE = make_finding("routine:inbox-digest", FindingKind.ROUTINE, "FAILING")
_CRASHED_SERVICE = make_finding("service:notes", FindingKind.SERVICE, "FATAL")
_LOG_ERRORS = make_finding("log-errors", FindingKind.LOG_ERRORS, "notes-stderr.log")
_UNHARDENED_APP = make_hardening(make_creation("app:news", HardeningState.CHANGED, TEST_COMMIT))

_NOTHING_STALE = StaleState()


def _decide(
    state: CaretakerState,
    findings: tuple[Finding, ...] = (),
    hardening: HardeningStatus | None = None,
    is_inside_quiet_hours: bool = True,
    is_routine_enabled: bool = True,
    after: timedelta = timedelta(0),
    stale: StaleState = _NOTHING_STALE,
    update: UpdateNight = NO_UPDATE,
) -> CheckDecision:
    return decide(
        state,
        findings,
        hardening,
        TEST_QUIET_HOURS,
        is_inside_quiet_hours,
        is_routine_enabled,
        stale,
        update,
        TEST_NOW + after,
    )


def _started() -> CaretakerState:
    """The state the check's first run leaves: the clock is started, and nothing else has happened."""
    return _decide(CaretakerState()).state


def _introduced(findings: tuple[Finding, ...] = ()) -> CaretakerState:
    """The state the introduction leaves: the user has been asked, and told of what the check found."""
    return _decide(_started(), findings).state


def _consenting(findings: tuple[Finding, ...] = ()) -> CaretakerState:
    """The state of a user who said yes after the introduction, with ``findings`` already reported and still open."""
    introduced = _introduced(findings)
    return introduced.model_copy_update(to_update(introduced.field_ref().consent, True))


def _with_pass(state: CaretakerState, status: PassStatus, commits_at_failure: dict[str, str]) -> CaretakerState:
    record = PassRecord(
        slug=NonEmptyStr("news"),
        creations=(NonEmptyStr("app:news"),),
        worker_name=NonEmptyStr("update-news"),
        status=status,
        started_at=TEST_NOW,
        commits_at_failure=commits_at_failure,
    )
    return state.model_copy_update(to_update(state.field_ref().passes, (record,)))


def test_the_checks_first_run_only_starts_the_clock() -> None:
    # A routine that never ran is due the minute a workspace is created, which is no time for an introduction.
    first = _decide(CaretakerState(), (_BROKEN_ROUTINE,), _UNHARDENED_APP)

    assert not first.is_waking
    assert first.state.first_check_at == TEST_NOW
    assert first.state.introduced_at is None
    assert first.state.findings == ()
    assert _decide(first.state, after=timedelta(days=1)).briefing.reasons == (WakeReason.INTRODUCTION,)


def test_the_handover_starts_the_clock_again_once_and_never_undoes_an_introduction() -> None:
    handed_over = restart_clock_at_handover(_started(), TEST_NOW)
    restarted = _decide(handed_over, after=timedelta(days=2))

    assert not restarted.is_waking
    assert restarted.state.first_check_at == TEST_NOW + timedelta(days=2)
    # A boot that finds the creator's document again, one of whose parts could not be applied, is no second handover.
    assert restart_clock_at_handover(restarted.state, TEST_NOW + timedelta(days=2)) == restarted.state
    introduced = _introduced()
    assert restart_clock_at_handover(introduced, TEST_NOW).first_check_at == introduced.first_check_at


def test_a_workspace_the_caretaker_never_met_is_woken_for_the_introduction_with_what_the_check_found() -> None:
    decision = _decide(_started(), (_BROKEN_ROUTINE, _LOG_ERRORS), _UNHARDENED_APP)

    assert decision.is_waking
    assert decision.briefing.reasons == (WakeReason.INTRODUCTION,)
    assert decision.briefing.problems == (_BROKEN_ROUTINE,)
    assert decision.briefing.weekly_note == (_LOG_ERRORS,)
    # Nothing is hardened or resumed before the user has answered.
    assert decision.briefing.passes_to_harden == ()
    assert decision.state.introduced_at == TEST_NOW
    assert decision.state.asked_at == TEST_NOW
    # What the introduction told the user of is not a new problem the night after.
    assert not _decide(decision.state, (_BROKEN_ROUTINE,), after=timedelta(days=1)).is_waking


def test_an_unanswered_question_is_asked_again_only_after_a_week() -> None:
    introduced = _introduced()

    assert not _decide(introduced, after=ASK_AGAIN_AFTER - timedelta(hours=1)).is_waking

    reminder = _decide(introduced, hardening=_UNHARDENED_APP, after=ASK_AGAIN_AFTER)

    assert reminder.briefing.reasons == (WakeReason.UNANSWERED_REMINDER,)
    assert reminder.briefing.passes_to_harden == ()
    # Asking restarts the week.
    assert not _decide(reminder.state, after=ASK_AGAIN_AFTER + timedelta(days=6)).is_waking


def test_a_new_problem_before_an_answer_wakes_the_chat_that_night_and_restarts_the_week() -> None:
    introduced = _introduced()

    decision = _decide(introduced, (_CRASHED_SERVICE,), after=timedelta(days=2))

    assert decision.briefing.reasons == (WakeReason.UNANSWERED_PROBLEM,)
    assert decision.briefing.consent is None
    assert decision.briefing.problems == (_CRASHED_SERVICE,)
    assert decision.state.asked_at == TEST_NOW + timedelta(days=2)
    assert not _decide(decision.state, (_CRASHED_SERVICE,), after=timedelta(days=8)).is_waking


def test_a_user_who_said_no_is_left_alone_until_they_turn_the_routine_back_on() -> None:
    # The introduction told the user of the crashed service before they said no.
    introduced = _introduced((_CRASHED_SERVICE,))
    refused = introduced.model_copy_update(to_update(introduced.field_ref().consent, False))

    # A check run by hand while the routine is off finds a refusal and does nothing.
    left_alone = _decide(refused, (_CRASHED_SERVICE,), _UNHARDENED_APP, is_routine_enabled=False)
    assert not left_alone.is_waking
    assert left_alone.state.consent is False

    # Turning it back on is a yes, so what was only reported before the answer is now repaired.
    turned_back_on = _decide(refused, (_CRASHED_SERVICE,), _UNHARDENED_APP, is_routine_enabled=True)
    assert turned_back_on.state.consent is True
    assert turned_back_on.briefing.reasons == (WakeReason.PROBLEM, WakeReason.HARDEN)
    assert turned_back_on.briefing.problems == (_CRASHED_SERVICE,)


def test_a_problem_reported_once_wakes_the_chat_again_only_when_it_changes() -> None:
    first = _decide(_consenting(), (_BROKEN_ROUTINE,))
    assert first.briefing.reasons == (WakeReason.PROBLEM,)

    same = _decide(first.state, (_BROKEN_ROUTINE,), after=timedelta(days=1))
    assert not same.is_waking

    worse = _decide(
        same.state, (make_finding("routine:inbox-digest", FindingKind.ROUTINE, "BROKEN"),), after=timedelta(days=2)
    )
    assert worse.briefing.reasons == (WakeReason.PROBLEM,)

    # One that went away and came back is a new problem.
    gone = _decide(worse.state, (), after=timedelta(days=3))
    assert gone.state.findings == ()
    assert _decide(gone.state, (_BROKEN_ROUTINE,), after=timedelta(days=4)).is_waking


def test_a_repair_that_failed_stays_quiet_and_one_marked_resolved_that_is_still_there_does_not() -> None:
    reported = _decide(_consenting(), (_CRASHED_SERVICE,)).state
    (record,) = reported.findings

    def with_status(status: FindingStatus) -> CaretakerState:
        return reported.model_copy_update(
            to_update(
                reported.field_ref().findings,
                (record.model_copy_update(to_update(record.field_ref().status, status)),),
            )
        )

    failed = _decide(with_status(FindingStatus.REPAIR_FAILED), (_CRASHED_SERVICE,), after=timedelta(days=1))
    assert not failed.is_waking
    assert [known.key for known in failed.briefing.known_problems] == ["service:notes"]

    assert _decide(with_status(FindingStatus.RESOLVED), (_CRASHED_SERVICE,), after=timedelta(days=1)).is_waking


def test_a_disk_that_eases_is_the_problem_already_told_and_one_that_worsens_wakes_the_chat() -> None:
    low = make_finding("disk", FindingKind.DISK, "LOW")
    critical = make_finding("disk", FindingKind.DISK, "CRITICAL")

    told_critical = _decide(_consenting(), (critical,))
    assert told_critical.briefing.reasons == (WakeReason.PROBLEM,)
    eased = _decide(told_critical.state, (low,), after=timedelta(days=1))
    assert not eased.is_waking
    assert not _decide(eased.state, (critical,), after=timedelta(days=2)).is_waking

    told_low = _decide(_consenting(), (low,))
    worse = _decide(told_low.state, (critical,), after=timedelta(days=1))
    assert worse.briefing.reasons == (WakeReason.PROBLEM,)
    assert worse.briefing.problems == (critical,)


def _dismissed(state: CaretakerState) -> CaretakerState:
    """``state`` with every finding recorded as the user's to leave, as ``caretaker finding <key> dismissed`` does."""
    return state.model_copy_update(
        to_update(
            state.field_ref().findings,
            tuple(
                record.model_copy_update(to_update(record.field_ref().status, FindingStatus.DISMISSED))
                for record in state.findings
            ),
        )
    )


def test_a_dismissed_problem_that_goes_away_and_returns_no_worse_stays_quiet_and_a_worse_one_wakes_the_chat() -> None:
    low = make_finding("disk", FindingKind.DISK, "LOW")
    dismissed = _dismissed(_decide(_consenting(), (low,)).state)

    gone = _decide(dismissed, (), after=timedelta(days=1))
    assert [(record.key, record.status) for record in gone.state.findings] == [("disk", FindingStatus.DISMISSED)]
    assert not _decide(gone.state, (low,), after=timedelta(days=2)).is_waking

    critical = make_finding("disk", FindingKind.DISK, "CRITICAL")
    worse = _decide(gone.state, (critical,), after=timedelta(days=2))
    assert worse.briefing.reasons == (WakeReason.PROBLEM,)
    assert worse.briefing.problems == (critical,)


def test_dismissed_leftover_processes_stay_quiet_only_while_they_are_the_same_processes() -> None:
    leftovers = make_finding("processes:leftover", FindingKind.LEFTOVER_PROCESSES, "4123 4124")
    dismissed = _dismissed(_decide(_consenting(), (leftovers,)).state)
    gone = _decide(dismissed, (), after=timedelta(days=1)).state

    assert not _decide(gone, (leftovers,), after=timedelta(days=2)).is_waking
    others = make_finding("processes:leftover", FindingKind.LEFTOVER_PROCESSES, "5871")
    assert _decide(gone, (others,), after=timedelta(days=2)).briefing.problems == (others,)


def test_a_failed_repair_that_goes_away_and_returns_is_a_new_problem() -> None:
    reported = _decide(_consenting(), (_CRASHED_SERVICE,)).state
    (record,) = reported.findings
    failed = reported.model_copy_update(
        to_update(
            reported.field_ref().findings,
            (record.model_copy_update(to_update(record.field_ref().status, FindingStatus.REPAIR_FAILED)),),
        )
    )

    gone = _decide(failed, (), after=timedelta(days=1)).state

    assert gone.findings == ()
    assert _decide(gone, (_CRASHED_SERVICE,), after=timedelta(days=2)).is_waking


def test_a_creation_to_harden_wakes_the_chat_inside_quiet_hours_and_not_outside() -> None:
    inside = _decide(_consenting(), hardening=_UNHARDENED_APP, is_inside_quiet_hours=True)
    assert inside.briefing.reasons == (WakeReason.HARDEN,)
    assert [creation.creation for creation in inside.briefing.passes_to_harden[0].creations] == ["app:news"]

    outside = _decide(_consenting(), hardening=_UNHARDENED_APP, is_inside_quiet_hours=False)
    assert not outside.is_waking

    # A workspace that slept through quiet hours still gets its repairs on waking, and no pass.
    repair_only = _decide(_consenting(), (_CRASHED_SERVICE,), _UNHARDENED_APP, is_inside_quiet_hours=False)
    assert repair_only.briefing.reasons == (WakeReason.PROBLEM,)
    assert repair_only.briefing.passes_to_harden == ()


def test_a_pass_left_in_flight_wakes_the_chat_at_any_hour_and_is_not_started_again() -> None:
    state = _with_pass(_consenting(), PassStatus.IN_FLIGHT, {})

    decision = _decide(state, hardening=_UNHARDENED_APP, is_inside_quiet_hours=False)

    assert decision.briefing.reasons == (WakeReason.RESUME_PASS,)
    assert [record.worker_name for record in decision.briefing.passes_to_resume] == ["update-news"]
    assert _decide(state, hardening=_UNHARDENED_APP, is_inside_quiet_hours=True).briefing.passes_to_harden == ()


def _update_night(standing: UpdateStanding, problems: tuple[Finding, ...] = ()) -> UpdateNight:
    reading = UpdateReading(
        standing=standing, target_ref="minds-v0.9.0", chat_id="chat-1", run_started_at=None, problems=problems
    )
    return UpdateNight(reading=reading, problems=problems, waited_seconds=0.0, harden_until=None)


def test_no_pass_starts_or_resumes_beside_an_update_and_what_went_wrong_with_it_wakes_the_chat() -> None:
    in_flight = _with_pass(_consenting(), PassStatus.IN_FLIGHT, {})
    waiting = make_finding("update:run", FindingKind.UPDATE, "WAITING:1")

    held = _decide(
        in_flight,
        (waiting,),
        _UNHARDENED_APP,
        update=_update_night(UpdateStanding.WAITING_ON_USER, (waiting,)),
    )

    assert held.briefing.reasons == (WakeReason.PROBLEM,)
    assert (held.briefing.passes_to_resume, held.briefing.passes_to_harden) == ((), ())
    assert held.briefing.update.reading.standing is UpdateStanding.WAITING_ON_USER

    # Once the update is over, the pass in flight is resumed.
    after = _decide(held.state, hardening=_UNHARDENED_APP, after=timedelta(days=1))
    assert after.briefing.reasons == (WakeReason.RESUME_PASS,)

    # With no pass in flight, inside quiet hours, the update alone keeps a new pass from being handed out.
    running = _update_night(UpdateStanding.UNDER_WAY)
    beside = _decide(_consenting(), hardening=_UNHARDENED_APP, update=running)
    assert (beside.briefing.reasons, beside.briefing.passes_to_harden) == ((), ())
    assert _decide(_consenting(), hardening=_UNHARDENED_APP).briefing.reasons == (WakeReason.HARDEN,)


def test_a_failed_pass_is_tried_again_only_once_its_creation_has_changed() -> None:
    state = _with_pass(_consenting(), PassStatus.FAILED, {"app:news": TEST_COMMIT})

    assert not _decide(state, hardening=_UNHARDENED_APP).is_waking

    changed = make_hardening(make_creation("app:news", HardeningState.CHANGED, "b" * 40))
    assert _decide(state, hardening=changed).briefing.reasons == (WakeReason.HARDEN,)


def test_the_weekly_note_wakes_the_chat_once_a_week_and_rides_along_when_it_is_awake_anyway() -> None:
    first = _decide(_consenting(), (_LOG_ERRORS,))
    assert first.briefing.reasons == (WakeReason.WEEKLY_NOTE,)
    assert first.state.last_digest_at == TEST_NOW

    assert not _decide(first.state, (_LOG_ERRORS,), after=WEEKLY_NOTE_EVERY - timedelta(hours=1)).is_waking
    assert _decide(first.state, (_LOG_ERRORS,), after=WEEKLY_NOTE_EVERY).is_waking

    riding_along = _decide(first.state, (_LOG_ERRORS, _CRASHED_SERVICE), after=timedelta(days=1))
    assert riding_along.briefing.reasons == (WakeReason.PROBLEM,)
    assert riding_along.briefing.weekly_note == (_LOG_ERRORS,)
    assert riding_along.state.last_digest_at == TEST_NOW + timedelta(days=1)

    # Before an answer the note is not sent on its own, and the week does not start.
    unanswered = _decide(_introduced(), (_LOG_ERRORS,), after=timedelta(days=1))
    assert not unanswered.is_waking
    assert unanswered.state.last_digest_at is None


def test_a_night_with_nothing_to_do_wakes_no_one() -> None:
    decision = _decide(_consenting(), hardening=make_hardening())

    assert not decision.is_waking
    assert decision.summary == "All clear: nothing to do."


def _stale_ticket(ticket_id: str, worker_name: str | None, changed_at: datetime) -> StaleTicket:
    return StaleTicket(
        ticket_id=NonEmptyStr(ticket_id),
        title="pr-review tests fail",
        status=NonEmptyStr("open"),
        kind=TicketKind.PASS if worker_name else TicketKind.OTHER,
        holder="",
        creator="chat-1",
        worker_name=worker_name,
        changed_at=changed_at,
    )


def test_stale_tickets_wake_the_chat_after_a_yes_once_as_they_stand() -> None:
    filed = TEST_NOW - timedelta(days=30)
    stale = StaleState(tickets=(_stale_ticket("wor-1", None, filed),))

    # Before a yes they wake nothing, and are not shown.
    assert not _decide(_introduced(), after=timedelta(days=1), stale=stale).is_waking

    first = _decide(_consenting(), stale=stale)
    assert first.briefing.reasons == (WakeReason.TIDY,)
    assert [ticket.ticket_id for ticket in first.briefing.tickets_to_tidy] == ["wor-1"]

    # Shown once: as it stands, it wakes nothing again.
    assert not _decide(first.state, after=timedelta(days=1), stale=stale).is_waking

    # Changed, it is shown again.
    changed = StaleState(tickets=(_stale_ticket("wor-1", None, TEST_NOW),))
    assert _decide(first.state, after=timedelta(days=2), stale=changed).briefing.reasons == (WakeReason.TIDY,)


def test_a_pass_ticket_left_for_its_worker_is_shown_again_after_a_while_and_others_are_not() -> None:
    filed = TEST_NOW - timedelta(days=30)
    stale = StaleState(
        tickets=(_stale_ticket("wor-pass", "update-news", filed), _stale_ticket("wor-other", None, filed))
    )

    first = _decide(_consenting(), stale=stale)
    assert [ticket.ticket_id for ticket in first.briefing.tickets_to_tidy] == ["wor-pass", "wor-other"]
    assert not _decide(first.state, after=LOOK_AGAIN_AFTER - timedelta(hours=1), stale=stale).is_waking

    # Its worker may have gone since: the pass ticket comes back as it stands, and the other does not.
    again = _decide(first.state, after=LOOK_AGAIN_AFTER, stale=stale)
    assert again.briefing.reasons == (WakeReason.TIDY,)
    assert [ticket.ticket_id for ticket in again.briefing.tickets_to_tidy] == ["wor-pass"]
    assert not _decide(again.state, after=LOOK_AGAIN_AFTER + timedelta(days=1), stale=stale).is_waking


def test_a_ticket_shown_while_nobody_could_be_looked_up_comes_up_again_the_next_night() -> None:
    filed = TEST_NOW - timedelta(days=30)
    pass_ticket = _stale_ticket("wor-pass", "update-news", filed)
    unknown = StaleState(
        tickets=(
            pass_ticket.model_copy_update(
                to_update(pass_ticket.field_ref().holder_standing, AgentStanding.UNKNOWN),
                to_update(pass_ticket.field_ref().worker_standing, AgentStanding.UNKNOWN),
            ),
        )
    )
    known = StaleState(
        tickets=(
            pass_ticket.model_copy_update(
                to_update(pass_ticket.field_ref().holder_standing, AgentStanding.IDLE),
                to_update(pass_ticket.field_ref().worker_standing, AgentStanding.BUSY),
            ),
        )
    )

    first = _decide(_consenting(), stale=unknown)
    assert [ticket.ticket_id for ticket in first.briefing.tickets_to_tidy] == ["wor-pass"]

    # Nothing was learned about its holder or worker, so it is not left for a week.
    again = _decide(first.state, after=timedelta(days=1), stale=unknown)
    assert again.briefing.reasons == (WakeReason.TIDY,)

    # Shown once with them looked up, it waits the week as any lease or pass ticket does.
    looked_up = _decide(again.state, after=timedelta(days=2), stale=known)
    assert [ticket.ticket_id for ticket in looked_up.briefing.tickets_to_tidy] == ["wor-pass"]
    assert not _decide(looked_up.state, after=timedelta(days=3), stale=known).is_waking


def test_a_pass_ticket_of_the_caretakers_own_is_not_stale_state() -> None:
    state = _with_pass(_consenting(), PassStatus.IN_FLIGHT, {})
    own_worker = state.passes[0].worker_name
    stale = StaleState(tickets=(_stale_ticket("wor-2", own_worker, TEST_NOW - timedelta(days=3)),))

    decision = _decide(state, stale=stale)

    assert decision.briefing.tickets_to_tidy == ()
    assert WakeReason.TIDY not in decision.briefing.reasons
