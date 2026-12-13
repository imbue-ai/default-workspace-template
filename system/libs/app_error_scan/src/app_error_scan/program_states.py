"""The supervised programs that are not RUNNING, and which of those states are normal for the program.

A program that never started (``autostart=false``), that was stopped on request, or that exited
with a status its ``[program:]`` section's ``exitcodes`` allows (0 when it names none) is expected
to be in that state; any other program not RUNNING is a finding.
"""

import configparser
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from supervisord_client.data_types import ProcessState
from supervisord_client.errors import SupervisorError
from supervisord_client.rpc import all_process_info

from app_error_scan.data_types import ExpectedReason, ProgramProblem, ProgramSurvey
from app_error_scan.errors import SurveyPartError

# The program files supervisord's [include] reads, under the repo root.
SUPERVISOR_CONF_DIR: Final[Path] = Path("system/supervisord.conf.d")
# supervisord's own default for a program that names no exitcodes.
_DEFAULT_EXIT_CODES: Final[frozenset[int]] = frozenset({0})
# The states whose time is counted from the last start. STOPPING has no time: supervisord's `stop` is the last
# exit, and nothing records when a stop began. Every other state counts from the last stop.
_STATES_SINCE_START: Final[frozenset[ProcessState]] = frozenset(
    {ProcessState.STARTING, ProcessState.RUNNING, ProcessState.BACKOFF}
)


def _seconds_in_state(info: Mapping[str, Any], state: ProcessState) -> int | None:
    if state is ProcessState.STOPPING:
        return None
    since = info.get("start") if state in _STATES_SINCE_START else info.get("stop")
    now = info.get("now")
    if not isinstance(since, int) or not isinstance(now, int) or since <= 0:
        return None
    return max(0, now - since)


def _program_name(info: Mapping[str, Any]) -> str:
    name, group = str(info.get("name", "")), str(info.get("group", ""))
    return name if group in ("", name) else f"{group}:{name}"


def read_expected_exit_codes(conf_dir: Path) -> dict[str, frozenset[int]]:
    """The ``exitcodes`` of each ``[program:<name>]`` section that names them; raises SurveyPartError when a
    program file cannot be read or parsed, names exit codes that are not integers, or the directory is missing."""
    if not conf_dir.is_dir():
        raise SurveyPartError(
            f"cannot read the program files: {conf_dir} is not a directory"
        )
    codes_by_program: dict[str, frozenset[int]] = {}
    for path in sorted(conf_dir.glob("*.conf")):
        # The inline comments supervisord's own parser strips (supervisor.options.UnhosedConfigParser).
        parser = configparser.ConfigParser(
            interpolation=None, strict=False, inline_comment_prefixes=(";", "#")
        )
        try:
            with path.open(encoding="utf-8") as conf:
                parser.read_file(conf)
        except (OSError, UnicodeDecodeError, configparser.Error) as error:
            raise SurveyPartError(
                f"cannot read the program file {path}: {error}"
            ) from error
        for section in parser.sections():
            value = parser[section].get("exitcodes")
            if not section.startswith("program:") or value is None:
                continue
            words = value.replace(",", " ").split()
            if not all(word.isdigit() for word in words):
                raise SurveyPartError(
                    f"{path} [{section}] names exitcodes={value!r}, not a list of integers"
                )
            codes_by_program[section.removeprefix("program:")] = frozenset(
                int(word) for word in words
            )
    return codes_by_program


def _expected_reason(
    info: Mapping[str, Any],
    state: ProcessState,
    expected_exit_codes: Mapping[str, frozenset[int]],
) -> ExpectedReason | None:
    match state:
        # Only a stop request leads to STOPPED: the shell parking an app with no window, the screen ending, or
        # supervisorctl stop.
        case ProcessState.STOPPED:
            return (
                ExpectedReason.STOPPED_ON_REQUEST
                if info.get("start")
                else ExpectedReason.NEVER_STARTED
            )
        case ProcessState.EXITED:
            codes = expected_exit_codes.get(
                str(info.get("name", "")), _DEFAULT_EXIT_CODES
            )
            if info.get("exitstatus") in codes:
                return ExpectedReason.EXPECTED_EXIT
            return None
        case _:
            return None


def survey_programs(
    socket_path: Path, expected_exit_codes: Mapping[str, frozenset[int]]
) -> ProgramSurvey:
    """Every program that is not RUNNING, each with why its state is normal for it, if it is; raises
    SurveyPartError when supervisord cannot be asked."""
    try:
        infos = all_process_info(socket_path)
    except SupervisorError as error:
        raise SurveyPartError(str(error)) from error
    problems = tuple(
        ProgramProblem(
            name=_program_name(info),
            state=state,
            exit_status=int(info.get("exitstatus", 0)),
            seconds_in_state=_seconds_in_state(info, state),
            spawn_error=str(info.get("spawnerr", "")),
            expected_reason=_expected_reason(info, state, expected_exit_codes),
        )
        for info, state in (
            (info, ProcessState(info.get("statename"))) for info in infos
        )
        if state is not ProcessState.RUNNING
    )
    return ProgramSurvey(program_count=len(infos), problems=problems)
