"""The check's probes: what is wrong in the workspace right now, each as a finding.

Three kinds are problems the Caretaker acts on the night they are found: a routine that needs
attention, a service supervisord gave up on or keeps restarting, and a nearly full disk. Two are
gathered into a weekly note instead: service logs with fresh error output, and processes the memory
guard had to stop.
"""

import math
import re
import subprocess
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from caretaker.state import FindingKind
from disk_headroom.space import DiskSpace
from disk_headroom.space import read_disk_space
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from routines.data_types import RoutineRow
from routines.primitives import RoutineHealth
from routines.primitives import RoutineId

DISK_THRESHOLD_PERCENT: Final[int] = 85
SUPERVISOR_LOG_DIRECTORY: Final[Path] = Path("/var/log/supervisor")
MEMORY_STOPS_LEDGER: Final[Path] = Path("data/.state/oom_priority/events/shed.jsonl")

_ROUTINE_HEALTH_NEEDING_ATTENTION: Final[frozenset[RoutineHealth]] = frozenset(
    (RoutineHealth.FAILING, RoutineHealth.OVERDUE, RoutineHealth.BROKEN, RoutineHealth.NEEDS_USER)
)
# FATAL: crashed and supervisord gave up; BACKOFF: crash-looping.
_BAD_SERVICE_STATES: Final[frozenset[str]] = frozenset(("FATAL", "BACKOFF"))
_ERROR_OUTPUT: Final[re.Pattern[str]] = re.compile(r"error|traceback|exception", re.IGNORECASE)
# A fuller disk within the same band is the same problem; one that crosses into the next is a worse one.
_DISK_BAND_PERCENT: Final[int] = 5
_SUPERVISORCTL_TIMEOUT_SECONDS: Final[float] = 30.0
# How much of a log is read for error output: the fresh part is at its end.
_LOG_TAIL_BYTES: Final[int] = 1_000_000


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


@pure
def find_service_findings(supervisor_status: str) -> tuple[Finding, ...]:
    """The programs ``supervisorctl status`` lists as FATAL or BACKOFF."""
    findings: list[Finding] = []
    for line in supervisor_status.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[1] not in _BAD_SERVICE_STATES:
            continue
        findings.append(
            Finding(
                key=NonEmptyStr(f"service:{fields[0]}"),
                kind=FindingKind.SERVICE,
                summary=NonEmptyStr(f"The service {fields[0]} is in a bad state: {' '.join(fields[1:])}"),
                fingerprint=fields[1],
            )
        )
    return tuple(findings)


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


def _was_written_since(path: Path, since: datetime) -> bool:
    try:
        stat = path.stat()
    except OSError as e:
        logger.debug("Taking {} as not written since {}: {}", path, since, e)
        return False
    return stat.st_size > 0 and datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc) > since


def _read_tail(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - _LOG_TAIL_BYTES))
            return handle.read().decode("utf-8", errors="replace")
    except OSError as e:
        logger.debug("Could not read {} for error output: {}", path, e)
        return ""


def find_log_findings(log_directory: Path, since: datetime) -> tuple[Finding, ...]:
    """The services' error logs written since ``since`` that hold error output."""
    if not log_directory.is_dir():
        return ()
    names = sorted(
        path.name
        for path in log_directory.glob("*stderr*")
        if _was_written_since(path, since) and _ERROR_OUTPUT.search(_read_tail(path)) is not None
    )
    if not names:
        return ()
    return (
        Finding(
            key=NonEmptyStr("log-errors"),
            kind=FindingKind.LOG_ERRORS,
            summary=NonEmptyStr(f"Fresh error output in {log_directory}: {', '.join(names)}"),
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


def read_supervisor_status() -> str:
    """What ``supervisorctl status`` prints; empty when supervisord cannot be asked. The command exits
    non-zero whenever a program is not running, which is the very thing being looked for."""
    try:
        completed = subprocess.run(
            ["supervisorctl", "status"],
            capture_output=True,
            text=True,
            timeout=_SUPERVISORCTL_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Could not ask supervisord for its programs: {}", e)
        return ""
    return completed.stdout


def gather_findings(
    repo_root: Path, routine_rows: Sequence[RoutineRow], own_routine_id: RoutineId, weekly_note_since: datetime
) -> tuple[Finding, ...]:
    """Everything wrong in the workspace right now: the three kinds acted on at once, then the two kept for
    the weekly note, which count from ``weekly_note_since``."""
    try:
        disk_findings = find_disk_findings(read_disk_space(repo_root), DISK_THRESHOLD_PERCENT)
    except OSError as e:
        logger.warning("Could not read the disk holding {}: {}", repo_root, e)
        disk_findings = ()
    return (
        *find_routine_findings(routine_rows, own_routine_id),
        *find_service_findings(read_supervisor_status()),
        *disk_findings,
        *find_log_findings(SUPERVISOR_LOG_DIRECTORY, weekly_note_since),
        *find_memory_findings(repo_root / MEMORY_STOPS_LEDGER, weekly_note_since),
    )
