"""Find the error lines in the supervisord logs, grouped so a line repeated a quarter of a million times prints
once, and read the end of each log that changed recently."""

import os
import re
import shlex
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from imbue.imbue_common.mutable_model import MutableModel
from pydantic import Field

from app_error_scan.data_types import (
    ErrorLineGroup,
    LineKind,
    LogErrors,
    LogPosition,
    LogSurvey,
    LogTail,
)
from app_error_scan.errors import SurveyPartError

# A line's leading timestamp, written for ``grep -E`` as well as Python (no ``\d``).
_TIMESTAMP: Final[str] = (
    r"\[?([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})([.,][0-9]+)?(Z|[+-][0-9]{2}:?[0-9]{2})?\]?"
)
# Hard errors: the capitalized and upper-case words anywhere, "Error" only with a colon after it ("Error: ...",
# "TypeError: ...", so "Errors: 0", "Error=None" and a desktop warning's "Error retrieving ... DBus.Error.X" do
# not match), and the lower-case ones only where they name a level or lead a message, after
# any leading timestamp ("error: ...", "[error]", "level=error"), so "error=None", '"error": null' and
# "no error" do not match. A soft failure, matched in any case, is a step
# that reports failing in prose, exits 0 and carries on (a pipeline keeping its last good copy looks exactly
# like "nothing changed"). The error pattern must stay valid for ``grep -E`` and the soft one for ``grep -iE``.
ERROR_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"Traceback|Exception|ERROR|Error:|CRITICAL|FATAL|Fatal"
    rf"|\b(error|fatal|critical):|^({_TIMESTAMP})?\s*\[?(error|fatal|critical)([^=A-Za-z0-9_]|$)"
    r"|\[(error|fatal|critical)\]"
    r'|level"?[=:] ?"?(error|fatal|critical)\b'
)
# A soft-failure word that can name a count is not a failure where it names one that is zero ('"failed": 0',
# "failed_uploads=0", "failures: 0", "0 failed", "failed 0"). With no lookaround in grep -E, the field name is
# read whole (every ending starts with a character that cannot continue it). A separator binds a value to the
# word, so with one the word matches unless that value is a lone 0, whatever comes before it ("sent=0
# failed=3"); without one, what comes before the word is anything but a lone 0 and spaces, and the ending is
# anything but spaces before a lone 0.
_COUNTABLE_SOFT_FAILURE_WORD: Final[str] = (
    r"(fail(ed|ure)|refused|skipp(ed|ing))[A-Za-z0-9_]*"
)
_COUNTABLE_SOFT_FAILURE: Final[str] = (
    rf"""{_COUNTABLE_SOFT_FAILURE_WORD}["']? *[:=] *([^ 0]|0[A-Za-z0-9_.]|$)"""
    rf"|(^ *|[^ ]|[^ 0] +|[0-9A-Za-z_.]0 +){_COUNTABLE_SOFT_FAILURE_WORD}"
    r"""( *$|[^A-Za-z0-9_"' :=]|["'] *([^ :=]|$)| +([^ :=0]|0[A-Za-z0-9_.]))"""
)
SOFT_FAILURE_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"{_COUNTABLE_SOFT_FAILURE}"
    r"|no such file or directory|command not found|permission denied|timed out"
    r"|falling back|keep(ing)? last",
    re.IGNORECASE,
)
# Lines that differ only in the time they were written are one group.
_LEADING_TIMESTAMP: Final[re.Pattern[str]] = re.compile(rf"^{_TIMESTAMP}\s*")
_ROTATED_SUFFIX: Final[re.Pattern[str]] = re.compile(r"\.log\.\d+$")
# Python's traceback header; the exception that ends the traceback names what went wrong.
TRACEBACK_HEADER: Final[str] = "Traceback (most recent call last)"
TRACEBACK_ENDING_PREFIX: Final[str] = "Traceback ending in: "
# An exception group's traceback is boxed and indented throughout: its exception is the first line with a word
# right after the box's "| " (its frames are "|   File ..."), not the line after the box.
_EXCEPTION_GROUP_HEADER: Final[str] = (
    "Exception Group Traceback (most recent call last)"
)
_BOXED_EXCEPTION_START: Final[re.Pattern[str]] = re.compile(r"^\s*\| (?=\S)")
# loguru's traceback puts a blank line after the header and marks the frame that caught the exception with an
# unindented "> File".
_LOGURU_MARKED_FRAME_PREFIX: Final[str] = "> File "
# Per kind, so a log full of errors cannot hide its soft failures.
MAX_GROUPS_PER_KIND: Final[int] = 8
MAX_LINE_CHARS: Final[int] = 300
TAIL_LINE_COUNT: Final[int] = 5
TAIL_WINDOW_SECONDS: Final[int] = 24 * 60 * 60
# Enough to hold the last few lines of any log without reading all of it.
_TAIL_READ_BYTES: Final[int] = 64 * 1024


class _GroupTally(MutableModel):
    count: int = Field(description="Occurrences so far")
    first_line_number: int = Field(description="The first occurrence's line number")
    first_dated_line: str = Field(
        description="The line whose leading timestamp dates the first occurrence"
    )
    last_line_number: int = Field(description="The latest occurrence's line number")
    last_text: str = Field(description="The latest occurrence")
    last_dated_line: str = Field(
        description="The line whose leading timestamp dates the latest occurrence"
    )


class _LogTally(MutableModel):
    """The groups of one log, built line by line."""

    tally_by_key: dict[tuple[LineKind, str], _GroupTally] = Field(
        description="Each group by its kind and its text less a leading timestamp"
    )

    def add(self, kind: LineKind, line_number: int, text: str, dated_line: str) -> None:
        key = (kind, _shortened(_LEADING_TIMESTAMP.sub("", text)))
        tally = self.tally_by_key.get(key)
        if tally is None:
            self.tally_by_key[key] = _GroupTally(
                count=1,
                first_line_number=line_number,
                first_dated_line=dated_line,
                last_line_number=line_number,
                last_text=text,
                last_dated_line=dated_line,
            )
        else:
            tally.count += 1
            tally.last_line_number = line_number
            tally.last_text = text
            tally.last_dated_line = dated_line


class _OpenTraceback(MutableModel):
    """A traceback whose header has been read and which has not ended yet."""

    header_line_number: int = Field(description="The header's line number")
    header_line: str = Field(description="The header line, which may carry a timestamp")
    is_exception_group: bool = Field(
        description="Whether it is a boxed exception group"
    )
    header_indent: str = Field(
        description="A plain traceback's frames are indented past its header, and its exception line is not"
    )
    exception_line: str | None = Field(
        default=None, description="The exception that ends it, once read"
    )

    def is_body(self, line: str) -> bool:
        return not line.strip() or (
            line.startswith(self.header_indent)
            and line[len(self.header_indent) :].startswith(
                (" ", "\t", _LOGURU_MARKED_FRAME_PREFIX)
            )
        )

    def entry_text(self) -> str:
        if self.exception_line is None:
            return TRACEBACK_HEADER
        return f"{TRACEBACK_ENDING_PREFIX}{self.exception_line}"


def _shortened(text: str) -> str:
    return text if len(text) <= MAX_LINE_CHARS else f"{text[:MAX_LINE_CHARS]}..."


def written_at(line: str) -> datetime | None:
    """When the line was written, from its leading timestamp, in local time when it names no offset (the
    programs and this scan share the machine's zone); None when it has none."""
    match = _LEADING_TIMESTAMP.match(line)
    if match is None:
        return None
    date, time_of_day, fraction, offset = match.groups()
    iso_text = f"{date}T{time_of_day}{(fraction or '').replace(',', '.')}{offset or ''}"
    try:
        moment = datetime.fromisoformat(iso_text)
    except ValueError:
        # A date that matched the shape but does not exist, such as month 13.
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


def classify_line(line: str) -> LineKind | None:
    if ERROR_PATTERN.search(line):
        return LineKind.ERROR
    if SOFT_FAILURE_PATTERN.search(line):
        return LineKind.SOFT
    return None


def grep_commands(path: Path) -> tuple[str, str]:
    """The grep commands that list every line of the log matching the error and the soft-failure patterns."""
    quoted_path = shlex.quote(str(path))
    return (
        f"grep -nE {shlex.quote(ERROR_PATTERN.pattern)} {quoted_path}",
        f"grep -niE {shlex.quote(SOFT_FAILURE_PATTERN.pattern)} {quoted_path}",
    )


def _is_rotated(path: Path) -> bool:
    return _ROTATED_SUFFIX.search(path.name) is not None


def _live_name(path: Path) -> str:
    return _ROTATED_SUFFIX.sub(".log", path.name)


def _is_program_log(path: Path, program_name: str) -> bool:
    # supervisorctl names a program in a group `<group>:<program>`; its logs carry the program's name alone.
    bare_program_name = program_name.rpartition(":")[2]
    return _live_name(path) in {
        f"{bare_program_name}-stdout.log",
        f"{bare_program_name}-stderr.log",
        f"{bare_program_name}.log",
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


def _visible_groups(tally: _LogTally) -> tuple[list[ErrorLineGroup], int]:
    """The groups to print, errors first and each kind newest first, and how many were left out."""
    shown: list[ErrorLineGroup] = []
    hidden_count = 0
    for kind in (LineKind.ERROR, LineKind.SOFT):
        groups = sorted(
            (
                ErrorLineGroup(
                    kind=kind,
                    text=_shortened(group.last_text),
                    count=group.count,
                    first_line_number=group.first_line_number,
                    last_line_number=group.last_line_number,
                    first_written_at=written_at(group.first_dated_line),
                    newest_written_at=written_at(group.last_dated_line),
                )
                for (group_kind, _text), group in tally.tally_by_key.items()
                if group_kind is kind
            ),
            key=lambda group: -group.last_line_number,
        )
        shown.extend(groups[:MAX_GROUPS_PER_KIND])
        hidden_count += max(0, len(groups) - MAX_GROUPS_PER_KIND)
    return shown, hidden_count


def scan_log_for_errors(path: Path) -> LogErrors | None:
    """The matching lines of a log nothing writes any more, grouped, its last line counted with or without a
    newline; None when it has none. Raises OSError when it cannot be read.

    A traceback is one entry, at its header's line, named by its exception line: so different exceptions stay
    apart, and the frames between are not scanned on their own."""
    return _scan_log(path, None, is_still_written=False)[0]


def resume_offset(stat: os.stat_result, earlier: LogPosition | None) -> int:
    """Where a scan of an open log (``stat`` is the open file's) picks up from an earlier one: where it
    stopped, when the file is still the one it read and has not shrunk below that point; otherwise the start
    (the log was rotated or truncated, or there was no earlier scan)."""
    if earlier is None:
        return 0
    if (stat.st_dev, stat.st_ino) != (
        earlier.device,
        earlier.inode,
    ) or stat.st_size < earlier.offset:
        return 0
    return earlier.offset


def scan_log_from(
    path: Path, earlier: LogPosition | None
) -> tuple[LogErrors | None, LogPosition]:
    """The log's matching lines grouped, from where ``earlier`` stopped (``resume_offset``), or None when it
    has none; and how far this scan read, for the next one. A last line still being written is left for the
    next scan, which reads it whole. Raises OSError when the log cannot be read."""
    return _scan_log(path, earlier, is_still_written=True)


def _scan_log(
    path: Path, earlier: LogPosition | None, is_still_written: bool
) -> tuple[LogErrors | None, LogPosition]:
    tally = _LogTally(tally_by_key={})
    open_traceback: _OpenTraceback | None = None
    line_count = 0
    with path.open("rb") as log:
        # The open file's identity, so a rotation between a look at the path and the open cannot pair one
        # file's offset with another.
        stat = os.fstat(log.fileno())
        start_offset = resume_offset(stat, earlier)
        log.seek(start_offset)
        end_offset = start_offset
        for line_number, raw_line in enumerate(log, start=1):
            if is_still_written and not raw_line.endswith(b"\n"):
                break
            line_count = line_number
            end_offset += len(raw_line)
            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
            if open_traceback is not None:
                if open_traceback.is_body(line):
                    boxed_exception = _BOXED_EXCEPTION_START.match(line)
                    if (
                        open_traceback.is_exception_group
                        and open_traceback.exception_line is None
                        and boxed_exception is not None
                    ):
                        open_traceback.exception_line = line[boxed_exception.end() :]
                    continue
                # A plain traceback ends at its exception line; a boxed one ends before a line it does not hold.
                is_exception_line = (
                    not open_traceback.is_exception_group
                    and TRACEBACK_HEADER not in line
                )
                if is_exception_line:
                    open_traceback.exception_line = line.removeprefix(
                        open_traceback.header_indent
                    )
                tally.add(
                    LineKind.ERROR,
                    open_traceback.header_line_number,
                    open_traceback.entry_text(),
                    open_traceback.header_line,
                )
                open_traceback = None
                if is_exception_line:
                    continue
            if TRACEBACK_HEADER in line:
                is_exception_group = _EXCEPTION_GROUP_HEADER in line
                open_traceback = _OpenTraceback(
                    header_line_number=line_count,
                    header_line=line,
                    is_exception_group=is_exception_group,
                    # An exception group's box lines share its header's indent.
                    header_indent=""
                    if is_exception_group
                    else line[: len(line) - len(line.lstrip())],
                )
                continue
            kind = classify_line(line)
            if kind is not None:
                tally.add(kind, line_count, line, line)
    if open_traceback is not None:
        tally.add(
            LineKind.ERROR,
            open_traceback.header_line_number,
            open_traceback.entry_text(),
            open_traceback.header_line,
        )
    position = LogPosition(
        path=path, device=stat.st_dev, inode=stat.st_ino, offset=end_offset
    )
    if not tally.tally_by_key:
        return None, position
    groups, hidden_count = _visible_groups(tally)
    return (
        LogErrors(
            path=path,
            total_lines=line_count,
            groups=tuple(groups),
            hidden_group_count=hidden_count,
            is_resumed=start_offset > 0,
        ),
        position,
    )


def read_log_tail(path: Path, line_count: int) -> tuple[str, ...]:
    """The last lines of the log; raises OSError when it cannot be read."""
    with path.open("rb") as log:
        size = log.seek(0, 2)
        start = max(0, size - _TAIL_READ_BYTES)
        # From the byte before the window, so its first piece is the cut line, or empty when the window starts
        # a line.
        log.seek(max(0, start - 1))
        lines = log.read().decode("utf-8", "replace").splitlines()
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
    log_dir: Path,
    is_rotated_included: bool,
    program_name: str | None,
    now_epoch: float,
    resume_from: Sequence[LogPosition] = (),
) -> LogSurvey:
    """Scan the logs for error lines and read the recent ones' tails; raises SurveyPartError when the directory
    cannot be listed, or holds no log of the program asked for.

    A live log ``resume_from`` has a position for is scanned only from where that scan stopped, so what it
    read then is not read again; the survey's ``positions`` are where this one stopped. A rotated backup is
    always scanned whole."""
    try:
        logs = select_logs(log_dir, is_rotated_included, program_name)
    except OSError as error:
        raise SurveyPartError(f"cannot list {log_dir}: {error}") from error
    if program_name is not None and not logs:
        raise SurveyPartError(
            f"{log_dir} holds no log of a program named {program_name!r}"
        )
    earlier_by_path = {position.path: position for position in resume_from}
    unreadable: list[str] = []
    errors: list[LogErrors] = []
    positions: list[LogPosition] = []
    for path in logs:
        try:
            found, position = scan_log_from(
                path, None if _is_rotated(path) else earlier_by_path.get(path)
            )
        except OSError as error:
            unreadable.append(f"{path}: {error}")
            continue
        if not _is_rotated(path):
            positions.append(position)
        if found is not None:
            errors.append(found)
    tails = _recent_tails(logs, now_epoch, unreadable)
    return LogSurvey(
        scanned_log_count=len(logs),
        errors=tuple(errors),
        tails=tuple(tails),
        unreadable=tuple(dict.fromkeys(unreadable)),
        positions=tuple(positions),
    )
