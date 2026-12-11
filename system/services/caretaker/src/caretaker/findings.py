"""The check's probes: what is wrong in the workspace right now, each as a finding.

Three kinds are problems the Caretaker acts on the night they are found: a routine that needs
attention or keeps succeeding while its log reports failures, a service supervisord gave up on,
keeps restarting or saw exit when it should not have, and a nearly full disk. Two are gathered
into a weekly note instead: fresh errors in the services' logs, and processes the memory guard
had to stop. The services and their logs are read through ``app_error_scan``, the survey the
``check-app-errors`` skill reports from.
"""

import math
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from app_error_scan.data_types import LineKind
from app_error_scan.data_types import LogPosition
from app_error_scan.data_types import LogSurvey
from app_error_scan.data_types import ProgramSurvey
from app_error_scan.errors import SurveyPartError
from app_error_scan.log_scan import survey_logs
from app_error_scan.program_states import SUPERVISOR_CONF_DIR
from app_error_scan.program_states import read_expected_exit_codes
from app_error_scan.program_states import survey_programs
from app_error_scan.routine_health import read_repeated_success_failures
from caretaker.agents import AgentListing
from caretaker.state import FindingKind
from disk_headroom.space import DiskSpace
from disk_headroom.space import read_disk_space
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from routines.data_types import RoutineRow
from routines.errors import RoutinesError
from routines.primitives import RoutineHealth
from routines.primitives import RoutineId
from routines.service import RoutinesService
from supervisord_client.data_types import ProcessState

DISK_THRESHOLD_PERCENT: Final[int] = 85
MEMORY_STOPS_LEDGER: Final[Path] = Path("data/.state/oom_priority/events/shed.jsonl")

_ROUTINE_HEALTH_NEEDING_ATTENTION: Final[frozenset[RoutineHealth]] = frozenset(
    (RoutineHealth.FAILING, RoutineHealth.OVERDUE, RoutineHealth.BROKEN, RoutineHealth.NEEDS_USER)
)
# FATAL: crashed and supervisord gave up; BACKOFF: crash-looping; EXITED: stopped with a status its program
# section does not allow. A program starting or stopping is on its way somewhere, so it is no problem yet.
_BAD_SERVICE_STATES: Final[frozenset[ProcessState]] = frozenset(
    (ProcessState.FATAL, ProcessState.BACKOFF, ProcessState.EXITED)
)
# The chat app's program, whose service finding already covers a chat app that cannot list the agents.
_CHAT_PROGRAM: Final[str] = "chat"
# How many of the error lines the weekly note's finding quotes.
_QUOTED_ERROR_LINES: Final[int] = 5
# A routine that succeeds while its log reports failures, told apart from its health's findings under the same key.
SUCCEEDS_WITH_FAILURES_FINGERPRINT: Final[str] = "SUCCEEDS_WITH_FAILURES"
# A fuller disk within the same band is the same problem; one that crosses into the next is a worse one.
_DISK_BAND_PERCENT: Final[int] = 5


class Finding(FrozenModel):
    """One thing the check found wrong."""

    key: NonEmptyStr = Field(description="What has the problem: routine:<id>, service:<program>, disk, ...")
    kind: FindingKind = Field(description="What sort of problem it is")
    summary: NonEmptyStr = Field(description="What is wrong, for the Caretaker to look into")
    fingerprint: str = Field(description="The problem's shape; a different one under the same key is a new problem")

    @property
    def is_for_weekly_note(self) -> bool:
        """Whether it is gathered into the weekly note instead of waking the chat the night it is found."""
        return self.kind in (FindingKind.LOG_ERRORS, FindingKind.MEMORY_STOPS)


@pure
def find_routine_findings(rows: Sequence[RoutineRow], own_routine_id: RoutineId) -> tuple[Finding, ...]:
    """The routines that are failing, overdue, broken or waiting on the user. The Caretaker's own is left
    out: a check that follows a failed run of its own would otherwise wake the chat about itself."""
    return tuple(
        Finding(
            key=NonEmptyStr(f"routine:{row.routine_id}"),
            kind=FindingKind.ROUTINE,
            summary=NonEmptyStr(f"The routine {row.title!r} ({row.routine_id}) needs attention: {row.health_text}"),
            fingerprint=row.health.value,
        )
        for row in rows
        if row.routine_id != own_routine_id and row.health in _ROUTINE_HEALTH_NEEDING_ATTENTION
    )


def find_quiet_routine_findings(
    service: RoutinesService, rows: Sequence[RoutineRow], own_routine_id: RoutineId
) -> tuple[Finding, ...]:
    """The routines whose health is fine but whose command runs keep succeeding while their logs report
    failures, as ``check-app-errors`` lists them. A routine whose logs cannot be read is left for the next night."""
    findings: list[Finding] = []
    for row in rows:
        if row.routine_id == own_routine_id or row.health in _ROUTINE_HEALTH_NEEDING_ATTENTION:
            continue
        try:
            failures = read_repeated_success_failures(service, row)
        except (OSError, RoutinesError) as e:
            logger.warning("Could not read the runs of the routine {}: {}", row.routine_id, e)
            continue
        if failures is None:
            continue
        quoted = "; ".join(group.text for group in failures.groups[:_QUOTED_ERROR_LINES])
        findings.append(
            Finding(
                key=NonEmptyStr(f"routine:{row.routine_id}"),
                kind=FindingKind.ROUTINE,
                summary=NonEmptyStr(
                    f"The routine {row.title!r} ({row.routine_id}) keeps succeeding while its log reports "
                    f"failures ({failures.path}): {quoted}"
                ),
                fingerprint=SUCCEEDS_WITH_FAILURES_FINGERPRINT,
            )
        )
    return tuple(findings)


@pure
def _service_key(program: str) -> NonEmptyStr:
    return NonEmptyStr(f"service:{program}")


@pure
def find_service_findings(survey: ProgramSurvey) -> tuple[Finding, ...]:
    """The programs supervisord gave up on, keeps restarting, or that exited as their section does not allow;
    a program stopped on request, never started, or that exited as it should is none."""
    return tuple(
        Finding(
            key=_service_key(problem.name),
            kind=FindingKind.SERVICE,
            summary=NonEmptyStr(
                f"The service {problem.name} is in a bad state: {problem.state.value}, exit status "
                f"{problem.exit_status}{f' ({problem.spawn_error})' if problem.spawn_error else ''}"
            ),
            fingerprint=problem.state.value,
        )
        for problem in survey.unexpected_problems
        if problem.state in _BAD_SERVICE_STATES
    )


@pure
def find_disk_findings(space: DiskSpace, threshold_percent: int) -> tuple[Finding, ...]:
    """The disk, once what the workspace can still write is this small a part of it."""
    capacity = space.used + space.free
    if capacity <= 0:
        return ()
    used_percent = math.ceil(space.used * 100 / capacity)
    if used_percent < threshold_percent:
        return ()
    return (
        Finding(
            key=NonEmptyStr("disk"),
            kind=FindingKind.DISK,
            summary=NonEmptyStr(f"The disk is {used_percent}% full"),
            fingerprint=str(used_percent // _DISK_BAND_PERCENT * _DISK_BAND_PERCENT),
        ),
    )


@pure
def find_agent_listing_findings(listing: AgentListing, findings: Sequence[Finding]) -> tuple[Finding, ...]:
    """The chat app, when it could not list the agents. A chat app whose program is down is already a service
    finding, which says more."""
    if listing.chat_app_problem is None or any(finding.key == _service_key(_CHAT_PROGRAM) for finding in findings):
        return ()
    return (
        Finding(
            key=NonEmptyStr("chat-app:agent-listing"),
            kind=FindingKind.AGENT_LISTING,
            summary=NonEmptyStr(f"The chat app could not list the agents: {listing.chat_app_problem}"),
            fingerprint="UNREADABLE",
        ),
    )


def _was_written_since(path: Path, since: datetime) -> bool:
    try:
        stat = path.stat()
    except OSError as e:
        logger.debug("Taking {} as not written since {}: {}", path, since, e)
        return False
    return stat.st_size > 0 and datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc) > since


def find_log_findings(survey: LogSurvey, since: datetime) -> tuple[Finding, ...]:
    """The hard errors in the services' logs the weekly note has not told. A log the survey resumed from the
    last note's position holds only lines written since, so every error in it counts. A log scanned from its
    start (the first note, or a log rotated since) counts a line it dates from ``since`` on, or one it leaves
    undated when the log was written since. Failure prose that is not an error is left out."""
    fresh = [
        (errors.path, group)
        for errors in survey.errors
        for group in errors.groups
        if group.kind is LineKind.ERROR
        and (
            errors.is_resumed
            or (
                group.newest_written_at >= since
                if group.newest_written_at is not None
                else _was_written_since(errors.path, since)
            )
        )
    ]
    if not fresh:
        return ()
    names = sorted({path.name for path, _ in fresh})
    quoted = "; ".join(
        f"{path.name}: {group.text} ({group.count} times in the log)" for path, group in fresh[:_QUOTED_ERROR_LINES]
    )
    return (
        Finding(
            key=NonEmptyStr("log-errors"),
            kind=FindingKind.LOG_ERRORS,
            summary=NonEmptyStr(f"Fresh errors in {', '.join(names)}: {quoted}"),
            fingerprint=" ".join(names),
        ),
    )


def find_memory_findings(ledger_path: Path, since: datetime) -> tuple[Finding, ...]:
    """The memory guard's record of the processes it stopped, when it has grown since ``since``."""
    if not _was_written_since(ledger_path, since):
        return ()
    return (
        Finding(
            key=NonEmptyStr("memory-stops"),
            kind=FindingKind.MEMORY_STOPS,
            summary=NonEmptyStr(f"The memory guard had to stop processes (see {ledger_path})"),
            fingerprint=str(ledger_path.stat().st_size),
        ),
    )


def _read_service_findings(repo_root: Path, supervisor_socket: Path) -> tuple[Finding, ...]:
    try:
        expected_exit_codes = read_expected_exit_codes(repo_root / SUPERVISOR_CONF_DIR)
    except SurveyPartError as e:
        # The programs are still judged, each held to supervisord's default exit code.
        logger.warning("Could not read the services' program files: {}", e)
        expected_exit_codes = {}
    try:
        survey = survey_programs(supervisor_socket, expected_exit_codes)
    except SurveyPartError as e:
        logger.warning("Could not ask supervisord for its programs: {}", e)
        return ()
    return find_service_findings(survey)


def _read_log_findings(
    supervisor_log_dir: Path, since: datetime, log_positions: Sequence[LogPosition]
) -> tuple[tuple[Finding, ...], tuple[LogPosition, ...]]:
    try:
        survey = survey_logs(supervisor_log_dir, False, None, datetime.now(tz=timezone.utc).timestamp(), log_positions)
    except SurveyPartError as e:
        logger.warning("Could not scan the services' logs: {}", e)
        return (), tuple(log_positions)
    for reason in survey.unreadable:
        logger.warning("Could not read a service log: {}", reason)
    return find_log_findings(survey, since), survey.positions


class GatheredFindings(FrozenModel):
    """What the probes found, and how far the log scan read, which the next weekly note's scan starts from
    once this one's note has gone out."""

    findings: tuple[Finding, ...] = Field(description="Everything wrong in the workspace right now")
    log_positions: tuple[LogPosition, ...] = Field(description="How far this scan read each service log")


def gather_findings(
    repo_root: Path,
    supervisor_socket: Path,
    supervisor_log_dir: Path,
    routines_service: RoutinesService,
    routine_rows: Sequence[RoutineRow],
    own_routine_id: RoutineId,
    weekly_note_since: datetime,
    log_positions: Sequence[LogPosition],
) -> GatheredFindings:
    """Everything wrong in the workspace right now: the three kinds acted on at once, then the two kept for
    the weekly note, which count from ``weekly_note_since`` and, for the logs, from ``log_positions``, where
    the last note's scan stopped. supervisord is asked over ``supervisor_socket`` and its programs' logs are
    read from ``supervisor_log_dir``."""
    try:
        disk_findings = find_disk_findings(read_disk_space(repo_root), DISK_THRESHOLD_PERCENT)
    except OSError as e:
        logger.warning("Could not read the disk holding {}: {}", repo_root, e)
        disk_findings = ()
    log_findings, scanned_to = _read_log_findings(supervisor_log_dir, weekly_note_since, log_positions)
    return GatheredFindings(
        findings=(
            *find_routine_findings(routine_rows, own_routine_id),
            *find_quiet_routine_findings(routines_service, routine_rows, own_routine_id),
            *_read_service_findings(repo_root, supervisor_socket),
            *disk_findings,
            *log_findings,
            *find_memory_findings(repo_root / MEMORY_STOPS_LEDGER, weekly_note_since),
        ),
        log_positions=scanned_to,
    )
