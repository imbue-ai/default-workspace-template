"""What the library's tests and the Routines app's tests both build: a workspace root the stores can commit to,
and a service over the real stores with the time, the chat app and the feed handed in."""

import json
import subprocess
import threading
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final

from app_manifest.primitives import AppName
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import write_record
from routines.data_types import LastRun
from routines.data_types import LoadedRoutine
from routines.data_types import RecurrenceStarted
from routines.data_types import RoutineDefinition
from routines.definitions import FileDefinitionStore
from routines.interfaces import ChatAppInterface
from routines.interfaces import ClockInterface
from routines.interfaces import NotifierInterface
from routines.interfaces import RepositoryInterface
from routines.interfaces import StateStoreInterface
from routines.ledger import FileLedger
from routines.migrate import LEGACY_ENV_WRAPPER_PATH
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.registry import registry_path_of
from routines.runner import Runner
from routines.service import RoutinesService
from routines.update_watch import WorkspaceUpdateWatch
from workspace_update_control.protocol import RUN_RECORD_PATH

# The tests' clock: a fixed zone eight hours behind UTC with no daylight saving, so the schedules read the
# same everywhere, and a moment that is 07:00 local on a Tuesday.
TEST_ZONE: Final[timezone] = timezone(timedelta(hours=-8))
TEST_NOW: Final[datetime] = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
# The routine most of the library's tests are about.
TEST_ROUTINE_ID: Final[RoutineId] = RoutineId("inbox-digest")
# Where every pre-routines cron line found the retired runner.
LEGACY_RUN_JOB_PATH: Final[str] = "/home/user/workspace/system/libs/automations/run_job.sh"


def legacy_runner_line(job_id: str, every: str, *command: str) -> str:
    """A cron line as the retired runner's jobs were written: every minute, through the env wrapper, run_job.sh
    with the job, its cadence and its command, logging to the supervisor directory."""
    return (
        f"* * * * * root {LEGACY_ENV_WRAPPER_PATH} {LEGACY_RUN_JOB_PATH} {job_id} --every {every} "
        f"{' '.join(command)} >> /var/log/supervisor/{job_id}.log 2>&1\n"
    )


def started_answer(chat_id: str, is_chat_created: bool, is_busy_replaced: bool = False) -> RecurrenceStarted:
    """``started`` for the chat: its first recurrence when the call created it, read from the transcript's start,
    else its second, read after the event that opens it."""
    return RecurrenceStarted(
        chat_id=chat_id,
        agent_id=f"{chat_id}-next",
        recurrence=1 if is_chat_created else 2,
        recurrence_id=f"recurrence-{chat_id}",
        is_chat_created=is_chat_created,
        is_busy_replaced=is_busy_replaced,
        opening_event_id=None if is_chat_created else f"{chat_id}:switch:1",
        name="digest",
        display_name="Digest",
    )


def make_workspace_paths(root: Path) -> RoutinesPaths:
    """A fresh workspace root with the definitions directory in place."""
    (root / "system" / "routines").mkdir(parents=True)
    return RoutinesPaths(repo_root=root)


def make_user_app(paths: RoutinesPaths, app_name: str, app_package: str | None = None) -> str:
    """A user app as an install leaves it: its directory under system/apps and the workspace's record of it.
    Answers the directory's name: ``app_package``, else the app's name with its hyphens as underscores."""
    app_package = app_package or app_name.replace("-", "_")
    paths.app_dir(app_package).mkdir(parents=True)
    write_record(
        paths.repo_root, AppRecord(name=AppName(app_name), package=app_package, port=8090, origin=AppOrigin.LOCAL)
    )
    return app_package


def write_app_definition(paths: RoutinesPaths, app_package: str, routine_id: RoutineId, text: str) -> Path:
    """A definition file an app ships in its own directory, written as the app's repository has it."""
    path = paths.app_definition_path(app_package, routine_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def loaded_routine(
    routine_id: RoutineId,
    definition: RoutineDefinition | None,
    error: str | None = None,
    app_package: str | None = None,
) -> LoadedRoutine:
    """A routine as the store loads it from the one file that has its id, the workspace's own or the app's, for
    a test that reads no file: the path is the one the file would have under the current directory."""
    paths = RoutinesPaths(repo_root=Path())
    path = (
        paths.app_definition_path(app_package, routine_id)
        if app_package is not None
        else paths.workspace_definition_path(routine_id)
    )
    return LoadedRoutine(
        routine_id=routine_id,
        definition=definition,
        error=error,
        path=path,
        app_package=app_package,
        is_duplicated=False,
    )


def init_git_workspace(paths: RoutinesPaths) -> RoutinesPaths:
    """Make the root a git repository with one commit, so the stores that commit can."""
    root = paths.repo_root
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("a workspace\n")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    return paths


def update_watch_of(paths: RoutinesPaths) -> WorkspaceUpdateWatch:
    """The real watch over the workspace's update run record, with an observer that lists no agents, so a run the
    record names with no verdict counts as under way."""
    return WorkspaceUpdateWatch(
        repo_root=paths.repo_root, environ={"MNGR_HOST_DIR": str(paths.repo_root / "no-observed-agents")}
    )


def write_update_run_record(
    paths: RoutinesPaths, chat_agent_name: str, started_at: float, verdict: str | None
) -> None:
    """The update's run record as its lead writes it: a run under way while it has no verdict."""
    path = paths.repo_root / RUN_RECORD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, object] = {"chat_agent_name": chat_agent_name, "started_at": started_at}
    if verdict is not None:
        record["verdict"] = verdict
    path.write_text(json.dumps(record))


def build_test_service(
    paths: RoutinesPaths,
    repository: RepositoryInterface,
    states: StateStoreInterface,
    clock: ClockInterface,
    chat_app: ChatAppInterface,
    notifier: NotifierInterface,
) -> RoutinesService:
    """The service over the real definition and ledger files at the paths, with everything else as given."""
    definitions = FileDefinitionStore(paths=paths, repository=repository)
    ledger = FileLedger(paths=paths)
    runner = Runner(
        paths=paths,
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        notifier=notifier,
        clock=clock,
        update_watch=update_watch_of(paths),
    )
    return RoutinesService(
        paths=paths,
        registry_path=registry_path_of(paths.repo_root, {}),
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        clock=clock,
        runner=runner,
    )


def wait_for_last_run(states: StateStoreInterface, routine_id: RoutineId, timeout_seconds: float) -> LastRun:
    """The routine's last run once a run spawned in a process of its own has closed its books; polled, since the
    spawning side never waits on a run. Fails when none lands within the time."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        last_run = states.read(routine_id).last_run
        if last_run is not None:
            return last_run
        threading.Event().wait(0.1)
    raise AssertionError(f"the spawned run of {routine_id} never finished within {timeout_seconds} seconds")
