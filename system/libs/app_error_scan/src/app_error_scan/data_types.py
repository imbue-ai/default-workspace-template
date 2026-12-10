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
    newest_written_at: datetime | None = Field(
        description="When the newest occurrence was written, from its leading timestamp (a traceback's header "
        "line's), in local time when the log names no offset; None when it has none"
    )


class LogErrors(FrozenModel):
    """The matching lines of one log, grouped; only the newest groups of each kind are kept."""

    path: Path = Field(description="The log")
    total_lines: int = Field(description="How many lines the log has")
    groups: tuple[ErrorLineGroup, ...] = Field(
        description="The groups kept: hard errors first, each kind newest first"
    )
    hidden_group_count: int = Field(
        description="How many groups past each kind's cap were left out"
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


class RoutineProblem(FrozenModel):
    """A routine whose health needs attention."""

    routine_id: str = Field(description="The routine's id")
    title: str = Field(description="The routine's title")
    health_text: str = Field(
        description="Its health as `routines list` names it (Failing, Overdue, Broken, Needs you)"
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


class RoutineSurvey(FrozenModel):
    """The routines that need attention."""

    routine_count: int = Field(description="How many routines there are")
    problems: tuple[RoutineProblem, ...] = Field(
        description="The routines that are Failing, Overdue, Broken or waiting on the user"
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
    routines: RoutineSurvey | None = Field(description="The routines needing attention")
    failures: tuple[SurveyFailure, ...] = Field(
        description="What could not be read, in the order the parts ran"
    )
