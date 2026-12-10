"""What the survey finds, part by part."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class ProcessState(StrEnum):
    """A supervised program's state, as supervisord names it (supervisor.states.ProcessStates)."""

    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    BACKOFF = "BACKOFF"
    STOPPING = "STOPPING"
    EXITED = "EXITED"
    FATAL = "FATAL"
    UNKNOWN = "UNKNOWN"


class LineKind(StrEnum):
    """Which pattern set a log line matched."""

    ERROR = "error"
    SOFT = "soft"


class ExpectedReason(StrEnum):
    """Why a program's state, though not RUNNING, is normal for it."""

    NEVER_STARTED = "never started"
    STOPPED_ON_REQUEST = "stopped on request"
    EXPECTED_EXIT = "exited with a status its conf expects"


@dataclass(frozen=True)
class ProgramProblem:
    """A supervised program that is not RUNNING."""

    name: str
    state: ProcessState
    exit_status: int
    # None when supervisord has no time for the state (a program that never started, or one stopping now).
    seconds_in_state: int | None
    spawn_error: str
    # None when the state is a finding.
    expected_reason: ExpectedReason | None


@dataclass(frozen=True)
class ProgramSurvey:
    program_count: int
    problems: tuple[ProgramProblem, ...]


@dataclass(frozen=True)
class ErrorLineGroup:
    """Every occurrence in one log of one matching line, ignoring a leading timestamp; ``text`` is the newest."""

    kind: LineKind
    text: str
    count: int
    first_line_number: int
    last_line_number: int


@dataclass(frozen=True)
class LogErrors:
    """The matching lines of one log, grouped; only the first groups of a long list are kept."""

    path: Path
    total_lines: int
    groups: tuple[ErrorLineGroup, ...]
    hidden_group_count: int


@dataclass(frozen=True)
class LogTail:
    path: Path
    seconds_since_change: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class LogSurvey:
    scanned_log_count: int
    errors: tuple[LogErrors, ...]
    tails: tuple[LogTail, ...]
    # The logs that could not be read, each with why.
    unreadable: tuple[str, ...]


@dataclass(frozen=True)
class RoutineProblem:
    """A routine whose health needs attention."""

    routine_id: str
    title: str
    health_text: str
    health_detail: str
    last_run_text: str
    # It has run, and no run of it has ever succeeded.
    is_never_worked: bool
    latest_run_id: str | None
    # False when the run shown is the one in flight: it waits on the user, or no run has finished.
    is_latest_run_finished: bool
    latest_run_log_lines: tuple[str, ...]


@dataclass(frozen=True)
class RoutineSurvey:
    routine_count: int
    problems: tuple[RoutineProblem, ...]
