"""Shared helpers for the tests of this package and of the check-app-errors skill's scan built on it."""

import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.model_update import to_update

from app_error_scan.data_types import LogSurvey
from app_error_scan.log_scan import survey_logs
from app_error_scan.program_states import SUPERVISOR_CONF_DIR
from routines.data_types import CurrentRun, RoutineDefinition
from routines.mock_chat_app_test import ScriptedChatApp
from routines.mock_clock_test import FakeClock
from routines.mock_notifier_test import RecordingNotifier
from routines.mock_repository_test import RecordingRepository
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId, RunId, RunTrigger
from routines.service import RoutinesService
from routines.state import FileStateStore
from routines.testing import TEST_NOW, TEST_ZONE, build_test_service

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
    service.runner.run(RoutineId(routine_id), RunTrigger.SCHEDULED, None, None)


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


def write_workspace_program_files(repo_root: Path) -> Path:
    """A repo root whose supervisord program files name a one-shot that may exit 0 or 3, a program supervisord
    never starts on its own, and a daemon, and which holds no routines; returns ``repo_root``."""
    conf_dir = repo_root / SUPERVISOR_CONF_DIR
    conf_dir.mkdir(parents=True)
    (conf_dir / "env-converge.conf").write_text(
        "[program:env-converge]\ncommand=env-converge\nautorestart=false\nexitcodes=0,3 ; 3 is converged with packages missing\n"
    )
    (conf_dir / "screen-xorg.conf").write_text(
        "[program:screen-xorg]\ncommand=Xorg\nautostart=false\n"
    )
    (conf_dir / "budget.conf").write_text("[program:budget]\ncommand=budget\n")
    (repo_root / "system" / "routines").mkdir()
    return repo_root


def build_routines_service(
    paths: RoutinesPaths, chat_app: ScriptedChatApp
) -> RoutinesService:
    """The service over the workspace's real definition, state and ledger files, which runs routines' commands
    for real and their skills through ``chat_app``, at a fixed time."""
    return build_test_service(
        paths,
        RecordingRepository(repo_root=paths.repo_root),
        FileStateStore(paths=paths),
        FakeClock(current=TEST_NOW, zone=TEST_ZONE),
        chat_app,
        RecordingNotifier(),
    )
