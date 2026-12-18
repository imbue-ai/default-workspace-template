"""``caretaker``: the nightly check the routine runs, and the commands the Caretaker records its work through."""

import json
import os
import sys
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final
from typing import NoReturn

import click
from loguru import logger
from pydantic import Field

from app_error_scan.data_types import LogPosition
from app_manifest.errors import AppManifestError
from app_manifest.hardening import HardenPass
from app_manifest.hardening import HardeningStatus
from app_manifest.hardening import backfill_markers
from app_manifest.hardening import compute_hardening_status
from caretaker.agents import AgentListing
from caretaker.agents import read_agent_listing
from caretaker.agents import turn_standing_of
from caretaker.announce import announce_question
from caretaker.check import CheckDecision
from caretaker.check import decide
from caretaker.check import give_consent
from caretaker.check import restart_clock_at_handover
from caretaker.check import select_passes
from caretaker.errors import CaretakerError
from caretaker.errors import UnknownRecordError
from caretaker.findings import Finding
from caretaker.findings import GatheredFindings
from caretaker.findings import find_agent_listing_findings
from caretaker.findings import gather_findings
from caretaker.findings import read_process_findings
from caretaker.old_switch import reset_old_weekly_switch
from caretaker.quiet_hours import QuietHours
from caretaker.quiet_hours import close_of_current
from caretaker.quiet_hours import is_inside
from caretaker.quiet_hours import read_quiet_hours
from caretaker.quiet_hours import set_own_hours
from caretaker.state import CaretakerState
from caretaker.state import CaretakerStateStore
from caretaker.state import FindingStatus
from caretaker.state import PassRecord
from caretaker.state import PassStatus
from caretaker.state import PendingIssue
from caretaker.state import UpdateWait
from caretaker.state import write_atomically
from caretaker.tickets import StaleState
from caretaker.tickets import TICKETS_DIRECTORY
from caretaker.tickets import find_leftover_reports
from caretaker.tickets import find_stale_tickets
from caretaker.tickets import with_standings
from caretaker.updates import UpdateNight
from caretaker.updates import UpdateReading
from caretaker.updates import read_workspace_update
from caretaker.updates import start_workspace_update
from caretaker.updates import update_wait_to_go_on_with
from caretaker.updates import wait_out_update
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from oom_priority.owners import OwnerUnreadableError
from oom_priority.stopping import CleanupAction
from oom_priority.stopping import clean_up
from routines.cli import wake_routine_chat
from routines.data_types import RoutineRow
from routines.data_types import RunResult
from routines.errors import RoutinesError
from routines.paths import RESULT_FILENAME
from routines.paths import paths_from_environment
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.primitives import TimeOfDay
from routines.runner import RESUMES_RUN_ID_ENV
from routines.runner import ROUTINE_ID_ENV
from routines.runner import RUN_DIR_ENV
from routines.runner import RUN_ID_ENV
from routines.schedule import schedule_of
from routines.service import RoutinesService
from routines.service import build_service
from supervisord_client.rpc import SUPERVISOR_LOG_DIR
from supervisord_client.rpc import supervisor_socket_path
from workspace_update_control.dispatcher import PROC_ROOT
from workspace_update_control.protocol import LIVE_CRON_DIRECTORY
from workspace_update_control.protocol import OUTCOME_CREATED
from workspace_update_control.protocol import OUTCOME_STARTING

CARETAKER_ROUTINE_ID: Final[RoutineId] = RoutineId("caretaker")
CARETAKER_SKILL: Final[str] = "caretaker"
# The weekly note's first one looks back this far.
_FIRST_WEEKLY_NOTE_SPAN: Final[timedelta] = timedelta(days=7)
JSON_FORMAT: Final[str] = "json"
TEXT_FORMAT: Final[str] = "text"
_FINDING_STATUS_BY_OUTCOME: Final[Mapping[str, FindingStatus]] = {
    "resolved": FindingStatus.RESOLVED,
    "failed": FindingStatus.REPAIR_FAILED,
    "dismissed": FindingStatus.DISMISSED,
}


class NextPass(FrozenModel):
    """What ``caretaker next-pass`` answers: the harden pass to start now, or why none may start."""

    next: HardenPass | None = Field(description="The pass to start; null when none may start now")
    reason: str = Field(description="Why this pass, or why none")


def _fail(message: str) -> NoReturn:
    click.echo(f"error: {message}", err=True)
    sys.exit(1)


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _repo_root() -> Path:
    return paths_from_environment().repo_root.resolve()


def _store() -> CaretakerStateStore:
    return CaretakerStateStore(repo_root=_repo_root())


def _service() -> RoutinesService:
    return build_service(paths_from_environment(), dict(os.environ))


def _own_routine_id() -> RoutineId:
    """The routine running the check, which the runner names in a run's environment; outside a run, the shipped one."""
    return RoutineId(os.environ.get(ROUTINE_ID_ENV) or CARETAKER_ROUTINE_ID)


def read_hardening(repo_root: Path) -> HardeningStatus | None:
    """The workspace's harden status; None, with a warning, when it cannot be read, so that a history the
    status cannot make sense of never stops the health checks."""
    try:
        return compute_hardening_status(repo_root)
    except AppManifestError as e:
        logger.warning("Could not read which creations are hardened, so no pass is considered tonight: {}", e)
        return None


# CLEANUP: remove with app_manifest.hardening.backfill_markers, whose comment says when.
def backfill_markers_once(repo_root: Path, state: CaretakerState, now: datetime) -> CaretakerState:
    """The state once the markers of harden passes from before markers existed are written, which the check does
    once in each workspace, whatever the user's answer; unchanged, with a warning, when they could not be written,
    so the next check tries again."""
    if state.markers_backfilled_at is not None:
        return state
    try:
        written = backfill_markers(repo_root, now)
    except AppManifestError as e:
        logger.warning("Could not write the markers of earlier harden passes; the next check tries again: {}", e)
        return state
    for path in written:
        logger.info("Wrote {} for a harden pass from before markers", path.relative_to(repo_root))
    return state.model_copy_update(to_update(state.field_ref().markers_backfilled_at, now))


def follow_quiet_hours(service: RoutinesService, routine_id: RoutineId, quiet_hours: QuietHours) -> bool:
    """Make the routine due when quiet hours open, keeping the time in the routine's state so its file and the
    workspace's history stay as they are; answers whether its time of day had to change."""
    definition = service.effective(routine_id).definition
    wanted = TimeOfDay(quiet_hours.start_text)
    if definition is None or definition.every is None or definition.at == wanted:
        return False
    schedule = schedule_of(definition)
    service.keep_schedule_in_state(routine_id, schedule.model_copy_update(to_update(schedule.field_ref().at, wanted)))
    return True


def perform_check(
    repo_root: Path,
    service: RoutinesService,
    store: CaretakerStateStore,
    routine_id: RoutineId,
    read_findings: Callable[[Sequence[RoutineRow], datetime, Sequence[LogPosition]], GatheredFindings],
    read_listing: Callable[[], AgentListing],
    read_processes: Callable[[], tuple[Finding, ...]],
    now: datetime,
    update: UpdateNight,
) -> tuple[CheckDecision, CaretakerState]:
    """Run the check once: read what is wrong and what is owed, decide, and store the state and, when the
    chat is to be woken, its briefing. The routine's time of day is kept at the start of quiet hours.

    ``read_findings`` is given the routines as listed, the moment the weekly note counts from and where the
    last note's log scan stopped. A weekly note that goes out moves that point to where this scan stopped.
    ``read_listing`` says who is at work, for the stale tickets' holders and workers, and whether the chat app
    could say it, which is a finding when it could not. ``read_processes`` finds the processes left behind.
    Answers the decision with the state as it was before, which a wake that never reaches the chat is put
    back to. ``update`` is the night's update, once the check has waited for it: its problems are found with the
    rest, and a check that waited may start passes until ``harden_until`` even once quiet hours have closed.
    """
    quiet_hours = read_quiet_hours()
    is_harden_time_now = is_harden_time(quiet_hours, update.harden_until, now)
    rows = service.listing().routines
    is_routine_enabled = any(row.routine_id == routine_id and row.is_enabled for row in rows)
    listing = read_listing()
    with store.locked():
        state = backfill_markers_once(repo_root, store.read(), now)
        gathered = read_findings(rows, state.last_digest_at or now - _FIRST_WEEKLY_NOTE_SPAN, state.log_positions)
        # Only a user who said yes, or who turned the routine back on after a no, is owed harden passes.
        is_looking_after = state.consent is True or (state.consent is False and is_routine_enabled)
        hardening = read_hardening(repo_root) if is_looking_after else None
        findings = (*gathered.findings, *find_agent_listing_findings(listing, gathered.findings), *read_processes())
        decision = record_note_scan(
            decide(
                state,
                (*findings, *update.problems),
                hardening,
                quiet_hours,
                is_harden_time_now,
                is_routine_enabled,
                read_stale_state(repo_root, now, listing),
                update,
                now,
            ),
            state,
            gathered.log_positions,
        )
        store.write(decision.state)
        state_before = state
    if decision.is_waking:
        write_atomically(store.briefing_path, decision.briefing.model_dump_json(indent=2) + "\n")
    try:
        follow_quiet_hours(service, routine_id, quiet_hours)
    except RoutinesError as e:
        logger.warning("Could not move {} to the start of quiet hours: {}", routine_id, e)
    return decision, state_before


def is_harden_time(quiet_hours: QuietHours, harden_until: datetime | None, now: datetime) -> bool:
    """Whether a harden pass may start: inside quiet hours, or before the end a night that waited for its update
    moved them to."""
    return is_inside(quiet_hours, now) or (harden_until is not None and now < harden_until)


def read_tonights_update(repo_root: Path, quiet_hours: QuietHours, now: datetime) -> UpdateReading:
    """The workspace's update at ``now``, as the check and ``next-pass`` both read it."""
    return read_workspace_update(
        repo_root, LIVE_CRON_DIRECTORY, PROC_ROOT, is_inside(quiet_hours, now), quiet_hours.is_updating_itself, now
    )


def wait_for_tonights_update(
    repo_root: Path, service: RoutinesService, store: CaretakerStateStore, environ: Mapping[str, str]
) -> UpdateNight:
    """Wait while the workspace's update runs or is about to start, so the Caretaker never works beside it.

    The update pauses routines around its apply, which stops a check that is waiting on it; the check that takes
    over goes on with the stopped one's wait, so the time the update took is counted from when the night's wait
    began and the night's quiet hours are the ones it began in.
    """
    quiet_hours = read_quiet_hours()
    clock = service.clock
    now = clock.now()
    run_id = environ.get(RUN_ID_ENV, "")
    continued = update_wait_to_go_on_with(store.read().update_wait, environ.get(RESUMES_RUN_ID_ENV, ""))
    started_at = continued.started_at if continued is not None else now
    quiet_hours_close = continued.quiet_hours_close if continued is not None else close_of_current(quiet_hours, now)
    if run_id:
        begun = UpdateWait(run_id=NonEmptyStr(run_id), started_at=started_at, quiet_hours_close=quiet_hours_close)
        store.update(lambda state: state.model_copy_update(to_update(state.field_ref().update_wait, begun)))
    return wait_out_update(
        lambda: read_tonights_update(repo_root, quiet_hours, clock.now()),
        clock,
        quiet_hours_close,
        started_at,
        continued is not None,
    )


def read_stale_state(repo_root: Path, now: datetime, listing: AgentListing) -> StaleState:
    """The tickets left alone for a while, with where each one's holder and worker stand in ``listing``, and the
    leftover report files in the workspace."""
    return StaleState(
        tickets=with_standings(find_stale_tickets(repo_root / TICKETS_DIRECTORY, now), listing),
        reports=find_leftover_reports(repo_root),
    )


@pure
def record_note_scan(
    decision: CheckDecision, state_before: CaretakerState, log_positions: Sequence[LogPosition]
) -> CheckDecision:
    """The decision with how far its log scan read kept in the state, when the decision sends the weekly note:
    the next note's scan starts there. Otherwise the point stays where the last note left it."""
    if decision.state.last_digest_at == state_before.last_digest_at:
        return decision
    return decision.model_copy_update(
        to_update(
            decision.field_ref().state,
            decision.state.model_copy_update(
                to_update(decision.state.field_ref().log_positions, tuple(log_positions))
            ),
        )
    )


def forget_unheard_wake(store: CaretakerStateStore, decision: CheckDecision, state_before: CaretakerState) -> bool:
    """Put the state back to what it was before a check whose wake never reached the chat, so the next check
    decides the same again and what it had to say is not lost; answers whether it did. A state the chat has
    changed since is left alone: the chat was there to hear it."""
    with store.locked():
        is_unheard = store.read() == decision.state
        if is_unheard:
            store.write(state_before)
    return is_unheard


@click.group()
def caretaker() -> None:
    """The Caretaker's nightly check, and the record of what it did."""


@caretaker.command("check")
def check_command() -> None:
    """Look over the workspace, and wake the Caretaker's chat only when there is something for it to do."""
    repo_root = _repo_root()
    routine_id = _own_routine_id()
    service = _service()
    store = _store()
    try:
        update = wait_for_tonights_update(repo_root, service, store, os.environ)
        decision, state_before = perform_check(
            repo_root,
            service,
            store,
            routine_id,
            lambda rows, weekly_note_since, log_positions: gather_findings(
                repo_root,
                supervisor_socket_path(),
                SUPERVISOR_LOG_DIR,
                service,
                rows,
                routine_id,
                weekly_note_since,
                log_positions,
            ),
            lambda: read_agent_listing(repo_root, os.environ),
            lambda: read_process_findings(repo_root),
            _now(),
            update,
        )
    except (CaretakerError, RoutinesError) as e:
        _fail(str(e))
    # After the check, which reads the processes an agent left behind while it was still listed as ended.
    cleaned = clean_up_stopped_agents(repo_root) if decision.state.consent is True else ""
    summary = f"{decision.summary} {cleaned}".strip()
    click.echo(summary)
    if not decision.is_waking:
        run_dir = os.environ.get(RUN_DIR_ENV, "")
        if run_dir:
            result = RunResult(summary=summary)
            (Path(run_dir) / RESULT_FILENAME).write_text(result.model_dump_json(), encoding="utf-8")
        return
    # The wake's outcome is the run's: it writes the run's result, and its failure is this command's.
    try:
        outcome = wake_routine_chat(service, CARETAKER_SKILL, None, None, None, os.environ)
    except RoutinesError as e:
        _put_back_unheard_wake(store, decision, state_before)
        _fail(str(e))
    click.echo(f"{outcome.outcome.lower()}: {outcome.summary}")
    if outcome.outcome is RunOutcome.SUCCEEDED:
        if decision.briefing.is_asking and outcome.chat_id is not None:
            announce_question(outcome.chat_id, os.environ)
        return
    _put_back_unheard_wake(store, decision, state_before)
    sys.exit(1)


def clean_up_stopped_agents(repo_root: Path) -> str:
    """Finish the chat and worker stops made to free memory, and stop the chats and workers whose process ended by
    itself (``oom_priority.stopping.clean_up``); one sentence for the run's summary, empty when there was nothing
    to do. What could not be finished stays for the next night, and its reason goes to the log."""
    try:
        outcomes = clean_up(repo_root)
    except OwnerUnreadableError as e:
        logger.warning("Could not clean up stopped agents: {}", e)
        return ""
    for outcome in outcomes:
        if outcome.action is CleanupAction.FAILED:
            logger.warning("Could not clean up {} {}: {}", outcome.kind, outcome.name, outcome.detail)
    done = sum(1 for outcome in outcomes if outcome.action is not CleanupAction.FAILED)
    failed = len(outcomes) - done
    parts = [
        f"Cleaned up {done} stopped {'agent' if done == 1 else 'agents'}." if done else "",
        f"{failed} could not be." if failed else "",
    ]
    return " ".join(part for part in parts if part)


def _put_back_unheard_wake(store: CaretakerStateStore, decision: CheckDecision, state_before: CaretakerState) -> None:
    """``forget_unheard_wake``, with a state that cannot be put back only logged: the wake's own failure is the
    one the run reports."""
    try:
        forget_unheard_wake(store, decision, state_before)
    except CaretakerError as e:
        logger.warning("Could not put the state back after a wake that failed: {}", e)


@caretaker.command("consent")
@click.argument("answer", type=click.Choice(["yes", "no"]))
def consent_command(answer: str) -> None:
    """Record the user's answer to whether the Caretaker looks after this workspace. A no also turns the
    routine off; turning it back on, here or in the Routines app, is a yes."""
    is_given = answer == "yes"

    def change(state: CaretakerState) -> CaretakerState:
        if is_given:
            return give_consent(state)
        return state.model_copy_update(to_update(state.field_ref().consent, False))

    try:
        _store().update(change)
        _service().set_enabled(_own_routine_id(), is_given)
    except (CaretakerError, RoutinesError) as e:
        _fail(str(e))
    click.echo(
        "Recorded yes: the Caretaker looks after this workspace from now on."
        if is_given
        else "Recorded no, and turned the routine off. It can be turned back on in the Routines app."
    )


@caretaker.command("reset-old-switch")
def reset_old_switch_command() -> None:
    """Turn the routine back on where it was switched off while it was the old weekly check-up; what the boot
    runs, and a no-op after the first time in each workspace."""
    try:
        is_reset = reset_old_weekly_switch(_store(), _service().states, CARETAKER_ROUTINE_ID)
    except (RoutinesError, OSError) as e:
        _fail(str(e))
    if is_reset:
        click.echo("turned the caretaker back on: it was switched off while it was the old weekly check-up")


@caretaker.command("handed-over")
def handed_over_command() -> None:
    """Start the check's clock again, so a check from before the workspace had its owner does not bring the
    introduction; what the boot that finds the creator's document runs, and a no-op after the first time."""
    store = _store()
    try:
        with store.locked():
            before = store.read()
            after = restart_clock_at_handover(before, _now())
            store.write(after)
    except CaretakerError as e:
        _fail(str(e))
    if before.first_check_at is not None and after.first_check_at is None:
        click.echo("started the caretaker's clock again: its first check ran before the workspace was handed over")


@caretaker.group("quiet-hours")
def quiet_hours_group() -> None:
    """The hours the workspace does things on its own, which its updates share."""


def _describe_quiet_hours(quiet_hours: QuietHours) -> str:
    whose = "this workspace's own" if quiet_hours.is_own else "the account's"
    return (
        f"{quiet_hours.start_hour:02d}:00 to {quiet_hours.end_hour:02d}:00 "
        f"({quiet_hours.timezone_name}; {whose} hours)"
    )


@quiet_hours_group.command("show")
def quiet_hours_show_command() -> None:
    """Print the quiet hours in force."""
    click.echo(_describe_quiet_hours(read_quiet_hours()))


@quiet_hours_group.command("set")
@click.argument("start_hour", type=click.IntRange(0, 23))
@click.argument("end_hour", type=click.IntRange(0, 23))
def quiet_hours_set_command(start_hour: int, end_hour: int) -> None:
    """Give this workspace quiet hours of its own, START_HOUR to END_HOUR on a 24 hour clock, and move the
    nightly check to their start. The workspace's automatic updates, when it has them on, follow them too."""
    try:
        quiet_hours = set_own_hours(start_hour, end_hour)
        follow_quiet_hours(_service(), _own_routine_id(), quiet_hours)
    except (CaretakerError, RoutinesError) as e:
        _fail(str(e))
    updates = (
        "this workspace's automatic updates start in them too"
        if quiet_hours.is_updating_itself
        else "this workspace does not update itself automatically"
    )
    click.echo(
        f"Quiet hours are now {_describe_quiet_hours(quiet_hours)}; the nightly check runs when they open, and "
        f"{updates}."
    )


@caretaker.command("finding")
@click.argument("key")
@click.argument("outcome", type=click.Choice(sorted(_FINDING_STATUS_BY_OUTCOME)))
def finding_command(key: str, outcome: str) -> None:
    """Record what came of a problem the check found: resolved, a repair that could not be completed, or one the
    user explained or said to leave. A failed or dismissed one does not wake the chat again while the problem stays
    as it is or eases, and a yes leaves it be; a dismissed one also stays quiet when it goes away and returns no
    worse. A resolved one that the next check still finds wakes it as a new problem."""
    status = _FINDING_STATUS_BY_OUTCOME[outcome]
    now = _now()

    def change(state: CaretakerState) -> CaretakerState:
        if state.finding(key) is None:
            known = ", ".join(record.key for record in state.findings) or "none"
            raise UnknownRecordError(f"no finding {key!r} is recorded (recorded: {known})")
        # The chat that records an outcome has told the user of the problem, including one a yes had left to
        # be acted on at the next check and that the chat repaired in the same turn.
        return state.model_copy_update(
            to_update(
                state.field_ref().findings,
                tuple(
                    record.model_copy_update(
                        to_update(record.field_ref().status, status),
                        to_update(record.field_ref().reported_at, record.reported_at or now),
                    )
                    if record.key == key
                    else record
                    for record in state.findings
                ),
            )
        )

    try:
        _store().update(change)
    except CaretakerError as e:
        _fail(str(e))
    click.echo(f"Recorded {key} as {status.value}")


def _commits_now(repo_root: Path, creations: tuple[NonEmptyStr, ...]) -> dict[str, str]:
    """Each creation's newest unhardened commit as it stands now; '' for one with none, or when the status cannot be read."""
    hardening = read_hardening(repo_root)
    standing = (
        {}
        if hardening is None
        else {
            creation.creation: creation.newest_unhardened_commit or ""
            for harden_pass in hardening.passes
            for creation in harden_pass.creations
        }
    )
    return {creation: standing.get(creation, "") for creation in creations}


@caretaker.command("pass")
@click.argument("slug")
@click.argument("outcome", type=click.Choice(["started", "done", "failed"]))
@click.option(
    "--creation",
    "creations",
    multiple=True,
    help="A creation the pass covers, as <type>:<name> (repeatable); required with started.",
)
@click.option(
    "--worker",
    "worker_name",
    default=None,
    help="The worker that runs the pass; required with started.",
)
def pass_command(slug: str, outcome: str, creations: tuple[str, ...], worker_name: str | None) -> None:
    """Record a harden pass the Caretaker leads: started, done (its markers are written), or failed. A failed
    pass is not started again until one of its creations changes. With its --creation values and --worker,
    failed also records a pass the Caretaker never started, which is how one another chat is leading is left
    alone."""
    repo_root = _repo_root()
    is_described = bool(creations) and bool(worker_name)
    if outcome == "started" and not is_described:
        raise click.UsageError("started needs the pass's --creation values and its --worker")
    now = _now()

    def change(state: CaretakerState) -> CaretakerState:
        others = tuple(record for record in state.passes if record.slug != slug)
        existing = state.harden_pass(slug)
        if outcome == "started" or (outcome == "failed" and existing is None and is_described):
            assert worker_name is not None
            existing = PassRecord(
                slug=NonEmptyStr(slug),
                creations=tuple(NonEmptyStr(creation) for creation in creations),
                worker_name=NonEmptyStr(worker_name),
                status=PassStatus.IN_FLIGHT,
                started_at=now,
            )
        if outcome == "started":
            assert existing is not None
            return state.model_copy_update(to_update(state.field_ref().passes, (*others, existing)))
        if existing is None:
            known = ", ".join(record.slug for record in state.passes) or "none"
            raise UnknownRecordError(f"no pass {slug!r} is recorded (recorded: {known})")
        if outcome == "done":
            return state.model_copy_update(to_update(state.field_ref().passes, others))
        failed = existing.model_copy_update(
            to_update(existing.field_ref().status, PassStatus.FAILED),
            to_update(existing.field_ref().commits_at_failure, _commits_now(repo_root, existing.creations)),
        )
        return state.model_copy_update(to_update(state.field_ref().passes, (*others, failed)))

    try:
        _store().update(change)
    except CaretakerError as e:
        _fail(str(e))
    click.echo(f"Recorded the pass {slug} as {outcome}")


@caretaker.command("in-turn")
@click.argument("name")
def in_turn_command(name: str) -> None:
    """Print IN_TURN while the agent called NAME has a turn in flight, NOT_IN_TURN when it does not, and UNKNOWN
    when neither the chat app nor mngr could list the agents, mngr's incomplete listing left it out, or its state
    could not be observed. A chat only waiting on its own worker is between turns."""
    click.echo(turn_standing_of(name, read_agent_listing(_repo_root(), os.environ)))


@caretaker.group("report")
def report_group() -> None:
    """The built-in issues gathered for one report to imbue, which goes out only when the user asks."""


@report_group.command("add")
@click.option("--title", required=True, help="A short title for the issue.")
@click.option("--details", required=True, help="Its root cause, classification and fix, as the report gives each.")
@click.option("--ticket", "ticket_ids", multiple=True, help="A ticket it came from (repeatable).")
@click.option("--file", "files", multiple=True, help="A leftover report file it came from (repeatable).")
def report_add_command(title: str, details: str, ticket_ids: tuple[str, ...], files: tuple[str, ...]) -> None:
    """Add a built-in issue to the pending report. One with the same title is replaced, so an issue found again
    is not listed twice."""
    if not title.strip() or not details.strip():
        raise click.UsageError("--title and --details must not be empty")
    issue = PendingIssue(
        title=NonEmptyStr(title.strip()),
        details=NonEmptyStr(details.strip()),
        ticket_ids=tuple(NonEmptyStr(ticket_id) for ticket_id in ticket_ids),
        files=tuple(NonEmptyStr(path) for path in files),
    )

    def change(state: CaretakerState) -> CaretakerState:
        others = tuple(pending for pending in state.pending_report if pending.title != issue.title)
        return state.model_copy_update(to_update(state.field_ref().pending_report, (*others, issue)))

    try:
        state = _store().update(change)
    except CaretakerError as e:
        _fail(str(e))
    click.echo(f"The pending report holds {len(state.pending_report)} issue(s).")


@report_group.command("show")
def report_show_command() -> None:
    """Print the pending report's issues as JSON."""
    try:
        state = _store().read()
    except CaretakerError as e:
        _fail(str(e))
    click.echo(json.dumps([issue.model_dump(mode="json") for issue in state.pending_report], indent=2))


@report_group.command("sent")
def report_sent_command() -> None:
    """Record that the pending report went to imbue: empty it, and print what it held as JSON, for the tickets
    to note and the files to remove."""

    store = _store()
    try:
        with store.locked():
            state = store.read()
            store.write(state.model_copy_update(to_update(state.field_ref().pending_report, ())))
    except CaretakerError as e:
        _fail(str(e))
    click.echo(json.dumps([issue.model_dump(mode="json") for issue in state.pending_report], indent=2))


def find_next_pass(
    state: CaretakerState, hardening: HardeningStatus | None, is_harden_time_now: bool, is_update_holding: bool
) -> NextPass:
    """The harden pass to start now, or why none may start."""
    if state.consent is not True:
        return NextPass(next=None, reason="The user has not said yes, so no pass starts.")
    in_flight = [record.slug for record in state.passes if record.status is PassStatus.IN_FLIGHT]
    if in_flight and is_update_holding:
        return NextPass(
            next=None,
            reason=f"A pass is in flight ({', '.join(in_flight)}), but the workspace's update is running or waiting "
            "on the user, so it is not carried on beside it.",
        )
    if in_flight:
        return NextPass(next=None, reason=f"A pass is in flight ({', '.join(in_flight)}); finish it first.")
    if not is_harden_time_now:
        return NextPass(next=None, reason="It is outside quiet hours, so no pass starts until they next open.")
    if is_update_holding:
        return NextPass(
            next=None, reason="The workspace's update is running or waiting on the user, so no pass starts beside it."
        )
    if hardening is None:
        return NextPass(next=None, reason="The harden status could not be read.")
    runnable = select_passes(state, hardening)
    if runnable:
        return NextPass(next=runnable[0], reason="The oldest unhardened work a pass may start on.")
    return NextPass(next=None, reason="No pass is owed that may start.")


@caretaker.command("next-pass")
@click.option(
    "--format",
    "output_format",
    type=click.Choice([TEXT_FORMAT, JSON_FORMAT]),
    default=JSON_FORMAT,
    show_default=True,
    help="The pass as JSON, or one line for a reader.",
)
def next_pass_command(output_format: str) -> None:
    """Print the harden pass to start now, or why none may start: one at a time, oldest unhardened work
    first, only inside quiet hours (or until the end a night that waited for its update moved them to), never
    while the workspace's update runs, and never a pass that failed and whose creations have not changed."""
    repo_root = _repo_root()
    try:
        state = _store().read()
    except CaretakerError as e:
        _fail(str(e))
    quiet_hours = read_quiet_hours()
    now = _now()
    is_harden_time_now = is_harden_time(quiet_hours, state.harden_until, now)
    update = read_tonights_update(repo_root, quiet_hours, now)
    answer = find_next_pass(state, read_hardening(repo_root), is_harden_time_now, update.is_holding_passes)
    if output_format == JSON_FORMAT:
        click.echo(json.dumps(answer.model_dump(mode="json"), indent=2))
        return
    names = "none" if answer.next is None else " ".join(creation.creation for creation in answer.next.creations)
    click.echo(f"{names}: {answer.reason}")


@caretaker.command("start-update")
def start_update_command() -> None:
    """Start the workspace's update now, as Imbue Studio's update button does: to the version its armed schedule
    names, else the version its release channel is on. Only in a workspace that updates itself or has an update
    scheduled. Prints how the start went as JSON, once the update's chat is made or failed to be."""
    try:
        started = start_workspace_update(LIVE_CRON_DIRECTORY, PROC_ROOT)
    except CaretakerError as e:
        _fail(str(e))
    except OSError as e:
        _fail(f"The workspace's update could not be started: {e}")
    click.echo(json.dumps(started.model_dump(mode="json"), indent=2))
    attempt_outcome = (started.attempt or {}).get("outcome")
    if started.outcome != OUTCOME_STARTING or attempt_outcome != OUTCOME_CREATED:
        sys.exit(1)


def main() -> None:
    setup_logging(level=os.environ.get("CARETAKER_LOG_LEVEL", "INFO"))
    caretaker()


if __name__ == "__main__":
    main()
