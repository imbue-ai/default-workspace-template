import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.model_update import to_update

from check_app_errors_skill.data_types import LogSurvey
from check_app_errors_skill.log_scan import survey_logs
from routines.data_types import CurrentRun, RoutineDefinition
from routines.primitives import RoutineId, RunId, RunTrigger
from routines.service import RoutinesService
from routines.testing import TEST_NOW

# The time supervisord reports as "now" unless a test gives another.
SUPERVISOR_NOW: Final[int] = 1_800_000_000

TRACEBACK_LINES: tuple[str, ...] = (
    "Traceback (most recent call last):",
    '  File "/home/user/workspace/system/apps/budget/server.py", line 12, in <module>',
    "    main()",
    "KeyError: 'BUDGET_TOKEN'",
)


def write_log(
    log_dir: Path, name: str, lines: Sequence[str], age_seconds: float
) -> Path:
    """A log as supervisord leaves it, last changed ``age_seconds`` ago."""
    path = log_dir / name
    path.write_text("".join(f"{line}\n" for line in lines))
    changed_at = time.time() - age_seconds
    os.utime(path, (changed_at, changed_at))
    return path


def survey_live_logs(log_dir: Path) -> LogSurvey:
    """The log part of the survey over every live log in ``log_dir``, as of now."""
    return survey_logs(
        log_dir, is_rotated_included=False, program_name=None, now_epoch=time.time()
    )


def process_info(name: str, statename: str, **fields: object) -> dict[str, object]:
    """One program as supervisord's getProcessInfo reports it, outside any group and never started or stopped
    unless ``fields`` say otherwise."""
    return {
        "name": name,
        "group": name,
        "statename": statename,
        "start": 0,
        "stop": 0,
        "now": SUPERVISOR_NOW,
        "exitstatus": 0,
        "spawnerr": "",
        **fields,
    }


def add_command_routine(
    service: RoutinesService, routine_id: str, *command: str
) -> None:
    """A daily command routine, written as a real definition file."""
    service.add(
        RoutineId(routine_id),
        RoutineDefinition.model_validate(
            {
                "title": routine_id.replace("-", " ").capitalize(),
                "what": "Does a thing.",
                "every": "1d",
                "command": list(command),
            }
        ),
    )


def run_routine(service: RoutinesService, routine_id: str) -> None:
    """One scheduled run of the routine through the real runner, which runs its command."""
    service.runner.run(RoutineId(routine_id), RunTrigger.SCHEDULED, None)


def start_run_in_flight(
    service: RoutinesService, routine_id: str, is_blocked: bool
) -> CurrentRun:
    """A run of the routine recorded as going now, blocked on the user when ``is_blocked``, with no command behind it."""
    run = CurrentRun(
        run_id=RunId.generate(),
        pid=os.getpid(),
        trigger=RunTrigger.MANUAL,
        started_at=TEST_NOW,
        is_blocked=is_blocked,
    )
    service.states.update(
        RoutineId(routine_id),
        lambda state: state.model_copy_update(
            to_update(state.field_ref().current_run, run)
        ),
    )
    return run
