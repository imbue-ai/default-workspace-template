"""What the survey finds, part by part."""

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field
from supervisord_client.data_types import ProcessState


class LineKind(StrEnum):
    """Which pattern set a log line matched: a hard error, or a soft failure."""

    ERROR = "error"
    SOFT = "soft"


class ExpectedReason(StrEnum):
    """Why a program's state, though not RUNNING, is normal for it."""

    NEVER_STARTED = "never started"
    STOPPED_ON_REQUEST = "stopped on request"
    EXPECTED_EXIT = "exited with a status its conf expects"


class SurveyPart(StrEnum):
    """One part of the survey, which can fail to run on its own."""

    SERVICES = "services"
    LOGS = "logs"
    ROUTINES = "routines"


class ProgramProblem(FrozenModel):
    """A supervised program that is not RUNNING."""

    name: str = Field(
        description="The program's name, `<group>:<name>` when it is in a group"
    )
    state: ProcessState = Field(description="Its state as supervisord reports it")
    exit_status: int = Field(description="The status it last exited with")
    seconds_in_state: int | None = Field(
        description="How long it has been in this state; None when supervisord has no time for the state (a "
        "program that never started, or one stopping now)"
    )
    spawn_error: str = Field(
        description="supervisord's description of a failed spawn, empty when none"
    )
    expected_reason: ExpectedReason | None = Field(
        description="Why the state is normal for it; None when the state is a finding"
    )


class ProgramSurvey(FrozenModel):
    """Every program supervisord knows that is not RUNNING."""

    program_count: int = Field(description="How many programs supervisord knows")
    problems: tuple[ProgramProblem, ...] = Field(
        description="The programs not RUNNING, in supervisord's order"
    )

    @property
    def unexpected_problems(self) -> tuple[ProgramProblem, ...]:
        """The programs whose state is a finding: not RUNNING, and not expected to be stopped or exited."""
        return tuple(
            problem for problem in self.problems if problem.expected_reason is None
        )


class ErrorLineGroup(FrozenModel):
    """Every occurrence in one log of one matching line, ignoring a leading timestamp."""

    kind: LineKind = Field(description="Which pattern set the line matched")
    text: str = Field(
        description="The newest occurrence, shortened; a traceback's is `Traceback ending in: <exception>`"
    )
    count: int = Field(description="How many times the line occurs in the log")
    first_line_number: int = Field(description="The oldest occurrence's line number")
    last_line_number: int = Field(description="The newest occurrence's line number")
    first_written_at: datetime | None = Field(
        description="When the oldest occurrence was written, read as ``newest_written_at`` is; None when it "
        "has no leading timestamp"
    )
    newest_written_at: datetime | None = Field(
        description="When the newest occurrence was written, from its leading timestamp (a traceback's header "
        "line's), in local time when the log names no offset; None when it has none"
    )


class LogPosition(FrozenModel):
    """How far a scan read one log: the file, told apart from a later one at the same path by its device and
    inode, and the byte offset the scan reached."""

    path: Path = Field(description="The log")
    device: int = Field(description="The file's device number when it was read")
    inode: int = Field(description="The file's inode number when it was read")
    offset: int = Field(ge=0, description="How many bytes of the file the scan read")


class LogErrors(FrozenModel):
    """The matching lines of one log, grouped; only the newest groups of each kind are kept."""

    path: Path = Field(description="The log")
    total_lines: int = Field(description="How many lines were scanned")
    groups: tuple[ErrorLineGroup, ...] = Field(
        description="The groups kept: hard errors first, each kind newest first"
    )
    hidden_group_count: int = Field(
        description="How many groups past each kind's cap were left out"
    )
    is_resumed: bool = Field(
        default=False,
        description="Whether the scan started where an earlier one stopped rather than at the start of the "
        "log; line numbers then count from that point",
    )


class LogTail(FrozenModel):
    """The last lines of a log that changed recently."""

    path: Path = Field(description="The log")
    seconds_since_change: int = Field(description="How long ago the log last changed")
    lines: tuple[str, ...] = Field(description="Its last lines, shortened")


class LogSurvey(FrozenModel):
    """The logs' matching lines and the recently changed logs' tails."""

    scanned_log_count: int = Field(description="How many logs were scanned")
    errors: tuple[LogErrors, ...] = Field(
        description="The logs with matching lines, most recently changed first"
    )
    tails: tuple[LogTail, ...] = Field(
        description="The tails of the logs changed recently, newest first"
    )
    unreadable: tuple[str, ...] = Field(
        description="The logs that could not be read, each with why"
    )
    positions: tuple[LogPosition, ...] = Field(
        default=(),
        description="How far each live log was scanned, for a later survey to resume from",
    )


class RunTally(FrozenModel):
    """How a routine's recent finished runs ended, so a few failures among many successes read apart from a
    routine that fails every time, and one that succeeds every time while logging failures."""

    finished_count: int = Field(description="How many recent runs have finished")
    succeeded_count: int = Field(description="How many of them succeeded")
    read_success_count: int = Field(
        description="How many of the successes had their logs read: those of command runs whose logs the runner "
        "has not pruned yet (a skill run's log is only the agent's summary of its own outcome)"
    )
    succeeded_with_failures_count: int = Field(
        description="How many of the successes read logged an error or failure line"
    )

    @property
    def is_logging_failures_in_most_successes(self) -> bool:
        """Whether more than half of the successes read logged failures: a routine that keeps succeeding without
        doing its work, not one that glitched once."""
        return self.succeeded_with_failures_count * 2 > self.read_success_count


class RoutineProblem(FrozenModel):
    """A routine whose health needs attention, or one whose runs keep succeeding while their logs report
    failures."""

    routine_id: str = Field(description="The routine's id")
    title: str = Field(description="The routine's title")
    health_text: str = Field(
        description="Its health as `routines list` names it: Failing, Overdue, Broken or Needs you, or Working "
        "for one listed for ``latest_success_failures`` alone"
    )
    health_detail: str = Field(description="Why it has that health")
    last_run_text: str = Field(description="When it last ran, as `routines list` says")
    is_never_worked: bool = Field(
        description="It has run, and no run of it has ever succeeded"
    )
    latest_run_id: str | None = Field(
        description="The run whose log is shown; None when it has never run"
    )
    is_latest_run_finished: bool = Field(
        description="False when the run shown is the one in flight: it waits on the user, or no run has finished"
    )
    latest_run_log_lines: tuple[str, ...] = Field(
        description="The end of that run's log"
    )
    recent_runs: RunTally = Field(description="How its recent finished runs ended")
    latest_success_failures: LogErrors | None = Field(
        description="The error and failure lines of its latest finished run's log when that run was a command "
        "run that succeeded; None when it was not, or its log is gone or has none"
    )


class RoutineSurvey(FrozenModel):
    """The routines needing attention or succeeding while their logs report failures."""

    routine_count: int = Field(description="How many routines there are")
    problems: tuple[RoutineProblem, ...] = Field(
        description="The routines that are Failing, Overdue, Broken or waiting on the user, and those whose "
        "latest command run succeeded while its log reports failures, as most of their recent successes did"
    )


class SurveyFailure(FrozenModel):
    """A part of the survey, or one log, that could not be read."""

    part: SurveyPart = Field(description="The part it belongs to")
    reason: str = Field(description="What could not be read, and why")


class Survey(FrozenModel):
    """What each part found; a part that could not run is None, and why is among ``failures``."""

    programs: ProgramSurvey | None = Field(description="The programs not RUNNING")
    logs: LogSurvey | None = Field(
        description="The logs' matching lines and recent tails"
    )
    routines: RoutineSurvey | None = Field(
        description="The routines needing attention or succeeding while their logs report failures"
    )
    failures: tuple[SurveyFailure, ...] = Field(
        description="What could not be read, in the order the parts ran"
    )
