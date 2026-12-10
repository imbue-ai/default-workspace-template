import os
import time
from collections.abc import Sequence
from pathlib import Path

from routines.data_types import RoutineDefinition
from routines.primitives import RoutineId, RunTrigger
from routines.service import RoutinesService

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
