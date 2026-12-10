"""Find the error lines in the supervisord logs, grouped so a line repeated a quarter of a million times prints
once, and read the end of each log that changed recently."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from check_app_errors_skill.data_types import (
    ErrorLineGroup,
    LineKind,
    LogErrors,
    LogSurvey,
    LogTail,
)
from check_app_errors_skill.errors import SurveyPartError

# Hard errors, matched case-sensitively, and soft failures: a step that reports failing in lowercase prose,
# exits 0 and carries on (a pipeline keeping its last good copy looks exactly like "nothing changed").
ERROR_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"Traceback|ERROR|Exception|CRITICAL|Fatal"
)
SOFT_FAILURE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"failed|failure|no such file or directory|command not found|refused|timed out|keep(ing)? last|skipp(ed|ing)",
    re.IGNORECASE,
)
# Lines that differ only in the time they were written are one group.
_LEADING_TIMESTAMP: Final[re.Pattern[str]] = re.compile(
    r"^\[?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\]?\s*"
)
_ROTATED_SUFFIX: Final[re.Pattern[str]] = re.compile(r"\.log\.\d+$")
MAX_GROUPS_PER_LOG: Final[int] = 12
MAX_LINE_CHARS: Final[int] = 300
TAIL_LINE_COUNT: Final[int] = 5
TAIL_WINDOW_SECONDS: Final[int] = 24 * 60 * 60
# Enough to hold the last few lines of any log without reading all of it.
_TAIL_READ_BYTES: Final[int] = 64 * 1024


@dataclass
class _GroupTally:
    count: int
    first_line_number: int
    last_line_number: int
    last_text: str


def _shortened(text: str) -> str:
    return text if len(text) <= MAX_LINE_CHARS else f"{text[:MAX_LINE_CHARS]}..."


def classify_line(line: str) -> LineKind | None:
    if ERROR_PATTERN.search(line):
        return LineKind.ERROR
    if SOFT_FAILURE_PATTERN.search(line):
        return LineKind.SOFT
    return None


def _is_rotated(path: Path) -> bool:
    return _ROTATED_SUFFIX.search(path.name) is not None


def _live_name(path: Path) -> str:
    return _ROTATED_SUFFIX.sub(".log", path.name)


def _is_program_log(path: Path, program_name: str) -> bool:
    return _live_name(path) in {
        f"{program_name}-stdout.log",
        f"{program_name}-stderr.log",
        f"{program_name}.log",
    }


def select_logs(
    log_dir: Path, is_rotated_included: bool, program_name: str | None
) -> list[Path]:
    """The logs to scan, most recently changed first; raises OSError when the directory cannot be listed."""
    selected: list[tuple[float, Path]] = []
    for path in log_dir.iterdir():
        is_log = path.name.endswith(".log") or (
            is_rotated_included and _is_rotated(path)
        )
        if not is_log or (
            program_name is not None and not _is_program_log(path, program_name)
        ):
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            # Rotated away between the listing and the stat.
            continue
        selected.append((stat.st_mtime, path))
    return [
        path
        for _mtime, path in sorted(selected, key=lambda pair: pair[0], reverse=True)
    ]


def scan_log_for_errors(path: Path) -> LogErrors | None:
    """The log's matching lines grouped, or None when it has none; raises OSError when it cannot be read."""
    tally_by_key: dict[tuple[LineKind, str], _GroupTally] = {}
    line_count = 0
    with path.open("rb") as log:
        for line_count, raw_line in enumerate(log, start=1):
            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
            kind = classify_line(line)
            if kind is None:
                continue
            key = (kind, _shortened(_LEADING_TIMESTAMP.sub("", line)))
            tally = tally_by_key.get(key)
            if tally is None:
                tally_by_key[key] = _GroupTally(1, line_count, line_count, line)
            else:
                tally.count += 1
                tally.last_line_number = line_count
                tally.last_text = line
    if not tally_by_key:
        return None
    groups = sorted(
        (
            ErrorLineGroup(
                kind=kind,
                text=_shortened(tally.last_text),
                count=tally.count,
                first_line_number=tally.first_line_number,
                last_line_number=tally.last_line_number,
            )
            for (kind, _text), tally in tally_by_key.items()
        ),
        key=lambda group: (group.kind is not LineKind.ERROR, -group.last_line_number),
    )
    return LogErrors(
        path=path,
        total_lines=line_count,
        groups=tuple(groups[:MAX_GROUPS_PER_LOG]),
        hidden_group_count=max(0, len(groups) - MAX_GROUPS_PER_LOG),
    )


def read_log_tail(path: Path, line_count: int) -> tuple[str, ...]:
    """The last lines of the log; raises OSError when it cannot be read."""
    with path.open("rb") as log:
        size = log.seek(0, 2)
        start = max(0, size - _TAIL_READ_BYTES)
        log.seek(start)
        lines = log.read().decode("utf-8", "replace").splitlines()
    # A read that starts mid-file starts mid-line.
    whole_lines = lines[1:] if start > 0 else lines
    return tuple(_shortened(line) for line in whole_lines[-line_count:])


def _recent_tails(
    logs: Sequence[Path], now_epoch: float, unreadable: list[str]
) -> list[LogTail]:
    tails: list[LogTail] = []
    for path in logs:
        if _is_rotated(path):
            continue
        try:
            stat = path.stat()
            is_recent = (
                stat.st_size > 0 and now_epoch - stat.st_mtime <= TAIL_WINDOW_SECONDS
            )
            lines = read_log_tail(path, TAIL_LINE_COUNT) if is_recent else ()
        except OSError as error:
            unreadable.append(f"{path}: {error}")
            continue
        if is_recent:
            tails.append(
                LogTail(
                    path=path,
                    seconds_since_change=max(0, int(now_epoch - stat.st_mtime)),
                    lines=lines,
                )
            )
    return tails


def survey_logs(
    log_dir: Path, is_rotated_included: bool, program_name: str | None, now_epoch: float
) -> LogSurvey:
    """Scan the logs for error lines and read the recent ones' tails; raises SurveyPartError when the directory
    cannot be listed, or holds no log of the program asked for."""
    try:
        logs = select_logs(log_dir, is_rotated_included, program_name)
    except OSError as error:
        raise SurveyPartError(f"cannot list {log_dir}: {error}") from error
    if program_name is not None and not logs:
        raise SurveyPartError(
            f"{log_dir} holds no log of a program named {program_name!r}"
        )
    unreadable: list[str] = []
    errors: list[LogErrors] = []
    for path in logs:
        try:
            found = scan_log_for_errors(path)
        except OSError as error:
            unreadable.append(f"{path}: {error}")
            continue
        if found is not None:
            errors.append(found)
    tails = _recent_tails(logs, now_epoch, unreadable)
    return LogSurvey(
        scanned_log_count=len(logs),
        errors=tuple(errors),
        tails=tuple(tails),
        unreadable=tuple(dict.fromkeys(unreadable)),
    )
