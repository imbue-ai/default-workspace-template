"""The nightly check's decision: whether the Caretaker's chat is woken, and with what brief.

The check costs nothing on a night with nothing to do. Only a woken chat spends the user's usage,
so every reason to wake one is decided here, from what was found and what the state remembers.
"""

from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from enum import auto
from typing import Final

from pydantic import Field

from app_manifest.hardening import CreationHardening
from app_manifest.hardening import HardenPass
from app_manifest.hardening import HardeningState
from app_manifest.hardening import HardeningStatus
from caretaker.findings import Finding
from caretaker.quiet_hours import QuietHours
from caretaker.state import CaretakerState
from caretaker.state import FindingRecord
from caretaker.state import FindingStatus
from caretaker.state import PassRecord
from caretaker.state import PassStatus
from caretaker.state import PendingIssue
from caretaker.state import SeenRecord
from caretaker.tickets import LeftoverReport
from caretaker.tickets import StaleState
from caretaker.tickets import StaleTicket
from caretaker.tickets import TicketKind
from caretaker.tickets import leave_out_own_passes
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

# How long the Caretaker leaves an unanswered question, and the weekly note, before it comes back to either.
ASK_AGAIN_AFTER: Final[timedelta] = timedelta(days=7)
WEEKLY_NOTE_EVERY: Final[timedelta] = timedelta(days=7)
# How long a lease or pass ticket the chat was shown waits before it is shown again as it stands: the chat leaves
# one whose holder or worker is still at work, which may since have gone.
LOOK_AGAIN_AFTER: Final[timedelta] = timedelta(days=7)
_HELD_TICKET_KINDS: Final[frozenset[TicketKind]] = frozenset((TicketKind.EDITING_LEASE, TicketKind.PASS))


class WakeReason(UpperCaseStrEnum):
    """Why the chat is woken; a night may have several."""

    INTRODUCTION = auto()
    UNANSWERED_PROBLEM = auto()
    UNANSWERED_REMINDER = auto()
    PROBLEM = auto()
    RESUME_PASS = auto()
    AUDIT = auto()
    HARDEN = auto()
    WEEKLY_NOTE = auto()
    TIDY = auto()


# The reasons a night's run only asks the user something.
ASKING_REASONS: Final[frozenset[WakeReason]] = frozenset(
    (WakeReason.INTRODUCTION, WakeReason.UNANSWERED_PROBLEM, WakeReason.UNANSWERED_REMINDER)
)


class Briefing(FrozenModel):
    """What the woken chat reads first: ``data/.state/caretaker/briefing.json``."""

    written_at: datetime = Field(description="When the check wrote it")
    reasons: tuple[WakeReason, ...] = Field(description="Why the chat was woken")
    consent: bool | None = Field(description="The user's answer so far; null until they give one")
    quiet_hours: QuietHours = Field(description="The quiet hours in force")
    is_inside_quiet_hours: bool = Field(description="Whether the check ran inside them, so a harden pass may start")
    problems: tuple[Finding, ...] = Field(description="What the check found that the user has not been told of")
    known_problems: tuple[FindingRecord, ...] = Field(
        description="What is still wrong that the user was already told of, for context only"
    )
    weekly_note: tuple[Finding, ...] = Field(description="What was gathered for the weekly note, when it is due")
    passes_to_resume: tuple[PassRecord, ...] = Field(
        description="Harden passes started on an earlier night and not finished"
    )
    creations_to_audit: tuple[CreationHardening, ...] = Field(
        description="Creations with no marker whose earlier passes left records to judge them by"
    )
    passes_to_harden: tuple[HardenPass, ...] = Field(
        description="The harden passes owed, oldest unhardened work first; empty outside quiet hours"
    )
    tickets_to_tidy: tuple[StaleTicket, ...] = Field(
        default=(), description="Tickets left alone for a while that the chat has not been shown as they stand"
    )
    reports_to_tidy: tuple[LeftoverReport, ...] = Field(
        default=(), description="Report files in flows' scratch folders the chat has not been shown as they stand"
    )
    pending_report: tuple[PendingIssue, ...] = Field(
        default=(), description="The built-in issues gathered for imbue, waiting for the user to ask for the report"
    )

    @property
    def is_asking(self) -> bool:
        """Whether the run only asks the user something: the check then shows the chat and notifies them."""
        return any(reason in ASKING_REASONS for reason in self.reasons)


class CheckDecision(FrozenModel):
    """What one run of the check decided."""

    is_waking: bool = Field(description="Whether the chat is woken")
    briefing: Briefing = Field(description="What the chat reads; written only when it is woken")
    state: CaretakerState = Field(description="The state to store")
    summary: str = Field(description="One line for the routine's run list")


class PassSelection(FrozenModel):
    """Which of the passes the workspace owes the Caretaker takes up now."""

    creations_to_audit: tuple[CreationHardening, ...] = Field(
        description="The unmarked creations to judge from what their earlier passes left"
    )
    runnable: tuple[HardenPass, ...] = Field(description="The passes that may start, in order")


@pure
def _has_evidence(creation: CreationHardening) -> bool:
    evidence = creation.evidence
    return evidence is not None and bool(evidence.closed_tickets or evidence.done_reports or evidence.merges)


@pure
def _is_unchanged_since_failure(harden_pass: HardenPass, failed: Sequence[PassRecord]) -> bool:
    """Whether every creation of the pass stands as it did when a pass over it failed."""
    commits_at_failure = {
        creation: commit for record in failed for creation, commit in record.commits_at_failure.items()
    }
    return all(
        creation.creation in commits_at_failure
        and commits_at_failure[creation.creation] == (creation.newest_unhardened_commit or "")
        and not creation.uncommitted_paths
        for creation in harden_pass.creations
    )


@pure
def select_passes(state: CaretakerState, hardening: HardeningStatus) -> PassSelection:
    """The creations to audit first, and the passes that may start.

    A pass waits while one of its creations awaits an audit, is left to the resume while one of them is in a
    pass still in flight, and is not tried again while all of them stand as they did when a pass over them failed.
    """
    in_flight = {
        creation for record in state.passes if record.status is PassStatus.IN_FLIGHT for creation in record.creations
    }
    failed = [record for record in state.passes if record.status is PassStatus.FAILED]
    to_audit = tuple(
        creation
        for harden_pass in hardening.passes
        for creation in harden_pass.creations
        if creation.state is HardeningState.UNMARKED
        and _has_evidence(creation)
        and creation.creation not in state.audited
        and creation.creation not in in_flight
    )
    awaiting_audit = {creation.creation for creation in to_audit}
    runnable = tuple(
        harden_pass
        for harden_pass in hardening.passes
        if not any(creation.creation in in_flight | awaiting_audit for creation in harden_pass.creations)
        and not _is_unchanged_since_failure(harden_pass, failed)
    )
    return PassSelection(creations_to_audit=to_audit, runnable=runnable)


@pure
def _is_new(finding: Finding, record: FindingRecord | None) -> bool:
    """Whether the user has yet to be told of the finding as it now is."""
    return (
        record is None
        or record.reported_at is None
        or record.fingerprint != finding.fingerprint
        or record.status is FindingStatus.RESOLVED
    )


@pure
def _record_findings(
    state: CaretakerState, problems: Sequence[Finding], is_reported: bool, now: datetime
) -> tuple[FindingRecord, ...]:
    """The records of the problems still there: one no longer found is dropped, so it counts as new if it
    returns, and a new one is recorded as reported when the chat is woken about it."""
    records: list[FindingRecord] = []
    for finding in problems:
        record = state.finding(finding.key)
        if not _is_new(finding, record):
            assert record is not None
            records.append(record)
            continue
        records.append(
            FindingRecord(
                key=finding.key,
                kind=finding.kind,
                fingerprint=finding.fingerprint,
                first_seen_at=record.first_seen_at
                if record is not None and record.fingerprint == finding.fingerprint
                else now,
                reported_at=now if is_reported else None,
                status=FindingStatus.OPEN,
            )
        )
    return tuple(records)


@pure
def give_consent(state: CaretakerState) -> CaretakerState:
    """The state of a user who says yes. What was only reported while waiting for the answer is acted on at
    the next check, so its record forgets that it was reported."""
    if state.consent is True:
        return state
    return state.model_copy_update(
        to_update(state.field_ref().consent, True),
        to_update(
            state.field_ref().findings,
            tuple(
                record.model_copy_update(to_update(record.field_ref().reported_at, None))
                if record.status is FindingStatus.OPEN
                else record
                for record in state.findings
            ),
        ),
    )


@pure
def decide(
    state: CaretakerState,
    findings: Sequence[Finding],
    hardening: HardeningStatus | None,
    quiet_hours: QuietHours,
    is_inside_quiet_hours: bool,
    is_routine_enabled: bool,
    stale: StaleState,
    now: datetime,
) -> CheckDecision:
    """Whether to wake the chat, the brief it reads, and the state to store.

    ``hardening`` is the workspace's harden status, or None when it could not be read; it is only looked at
    once the user has said yes. ``stale`` is what the check found left alone: after a yes, what the chat has
    not been shown as it now stands wakes it, and is recorded as shown.
    """
    # A routine that never ran is due at once, which for a new workspace is the minute it is created and for
    # an updated one the minute the update lands. That run only starts the clock, so the Caretaker's first
    # message comes with a nightly check and not in the middle of whatever the user is doing.
    if state.first_check_at is None:
        return CheckDecision(
            is_waking=False,
            briefing=_empty_briefing(state, quiet_hours, is_inside_quiet_hours, now),
            state=state.model_copy_update(to_update(state.field_ref().first_check_at, now)),
            summary="First run: the Caretaker starts with the next nightly check.",
        )

    # A user who said no turned the routine off; one who has since turned it back on has changed their answer.
    if state.consent is False and is_routine_enabled:
        state = give_consent(state)

    problems = tuple(finding for finding in findings if not finding.is_for_weekly_note)
    gathered = tuple(finding for finding in findings if finding.is_for_weekly_note)
    new_problems = tuple(finding for finding in problems if _is_new(finding, state.finding(finding.key)))
    known_problems = tuple(
        record
        for finding in problems
        if (record := state.finding(finding.key)) is not None and not _is_new(finding, record)
    )

    reasons: list[WakeReason] = []
    selection = PassSelection(creations_to_audit=(), runnable=())
    passes_to_resume: tuple[PassRecord, ...] = ()
    if state.consent is False:
        pass
    elif state.introduced_at is None:
        reasons.append(WakeReason.INTRODUCTION)
    elif state.consent is None:
        if new_problems:
            reasons.append(WakeReason.UNANSWERED_PROBLEM)
        elif state.asked_at is None or now - state.asked_at >= ASK_AGAIN_AFTER:
            reasons.append(WakeReason.UNANSWERED_REMINDER)
    else:
        if new_problems:
            reasons.append(WakeReason.PROBLEM)
        passes_to_resume = tuple(record for record in state.passes if record.status is PassStatus.IN_FLIGHT)
        if passes_to_resume:
            reasons.append(WakeReason.RESUME_PASS)
        if hardening is not None:
            selection = select_passes(state, hardening)
        if selection.creations_to_audit:
            reasons.append(WakeReason.AUDIT)
        if is_inside_quiet_hours and selection.runnable:
            reasons.append(WakeReason.HARDEN)
        is_weekly_note_due = state.last_digest_at is None or now - state.last_digest_at >= WEEKLY_NOTE_EVERY
        if gathered and is_weekly_note_due:
            reasons.append(WakeReason.WEEKLY_NOTE)
        own_workers = tuple(record.worker_name for record in state.passes)
        stale = stale.model_copy_update(
            to_update(stale.field_ref().tickets, leave_out_own_passes(stale.tickets, own_workers))
        )
        unseen = _unseen(stale, state.seen, now)
        if unseen.tickets or unseen.reports:
            reasons.append(WakeReason.TIDY)

    is_waking = bool(reasons)
    is_asking = any(reason in ASKING_REASONS for reason in reasons)
    # The weekly note rides along whenever the chat is awake for a user who said yes, and on the introduction,
    # which says what the check found.
    weekly_note = gathered if is_waking and (state.consent is True or WakeReason.INTRODUCTION in reasons) else ()
    # What the chat is shown of the stale state is what it has not seen; it rides along with any wake after a yes.
    tidy = _unseen(stale, state.seen, now) if is_waking and state.consent is True else StaleState()
    changed_state = state.model_copy_update(
        to_update(
            state.field_ref().seen,
            _seen_after(stale, tidy, state.seen, now) if tidy.tickets or tidy.reports else state.seen,
        ),
        to_update(state.field_ref().findings, _record_findings(state, problems, is_waking, now)),
        to_update(state.field_ref().introduced_at, now if WakeReason.INTRODUCTION in reasons else state.introduced_at),
        to_update(state.field_ref().asked_at, now if is_asking else state.asked_at),
        to_update(
            state.field_ref().last_digest_at, now if weekly_note and state.consent is True else state.last_digest_at
        ),
    )
    briefing = Briefing(
        written_at=now,
        reasons=tuple(reasons),
        consent=state.consent,
        quiet_hours=quiet_hours,
        is_inside_quiet_hours=is_inside_quiet_hours,
        # The introduction says everything the check found; after it, only what is new.
        problems=problems if WakeReason.INTRODUCTION in reasons else new_problems,
        known_problems=() if WakeReason.INTRODUCTION in reasons else known_problems,
        weekly_note=weekly_note,
        passes_to_resume=passes_to_resume,
        creations_to_audit=selection.creations_to_audit,
        passes_to_harden=selection.runnable if is_inside_quiet_hours else (),
        tickets_to_tidy=tidy.tickets,
        reports_to_tidy=tidy.reports,
        pending_report=state.pending_report,
    )
    return CheckDecision(
        is_waking=is_waking,
        briefing=briefing,
        state=changed_state,
        summary=_describe(reasons, state.consent, problems),
    )


@pure
def _unseen(stale: StaleState, seen: Sequence[SeenRecord], now: datetime) -> StaleState:
    """What of ``stale`` the chat has not been shown as it now stands, or, for a lease or pass ticket, not within
    ``LOOK_AGAIN_AFTER``."""
    shown_at: dict[tuple[str, datetime], datetime] = {
        (record.key, record.changed_at): record.shown_at for record in seen
    }

    def is_unseen(key: str, changed_at: datetime, is_held: bool) -> bool:
        when = shown_at.get((key, changed_at))
        return when is None or (is_held and now - when >= LOOK_AGAIN_AFTER)

    return StaleState(
        tickets=tuple(
            ticket
            for ticket in stale.tickets
            if is_unseen(ticket.seen_key, ticket.changed_at, ticket.kind in _HELD_TICKET_KINDS)
        ),
        reports=tuple(report for report in stale.reports if is_unseen(report.seen_key, report.changed_at, False)),
    )


@pure
def _seen_after(
    stale: StaleState, shown_now: StaleState, seen: Sequence[SeenRecord], now: datetime
) -> tuple[SeenRecord, ...]:
    """The seen records once the chat is shown ``shown_now``: one for everything in ``stale``, what it is shown now
    as shown now, the rest as the record it was last shown under."""
    shown_now_keys = {key for key, _ in shown_now.keyed}
    earlier: dict[tuple[str, datetime], SeenRecord] = {(record.key, record.changed_at): record for record in seen}
    return tuple(
        SeenRecord(key=NonEmptyStr(key), changed_at=changed_at, shown_at=now)
        if key in shown_now_keys
        else earlier[(key, changed_at)]
        for key, changed_at in stale.keyed
    )


@pure
def _empty_briefing(
    state: CaretakerState, quiet_hours: QuietHours, is_inside_quiet_hours: bool, now: datetime
) -> Briefing:
    return Briefing(
        written_at=now,
        reasons=(),
        consent=state.consent,
        quiet_hours=quiet_hours,
        is_inside_quiet_hours=is_inside_quiet_hours,
        problems=(),
        known_problems=(),
        weekly_note=(),
        passes_to_resume=(),
        creations_to_audit=(),
        passes_to_harden=(),
    )


@pure
def _describe(reasons: Sequence[WakeReason], consent: bool | None, problems: Sequence[Finding]) -> str:
    if reasons:
        return "Woke the Caretaker: " + ", ".join(reason.value.lower().replace("_", " ") for reason in reasons)
    if consent is False:
        return "The Caretaker is turned off."
    if consent is None:
        return "Waiting for an answer on whether to look after this workspace."
    if problems:
        return "Nothing new: what is wrong was already reported."
    return "All clear: nothing to do."
