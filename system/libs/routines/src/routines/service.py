"""What the command and the app both do: the one place a routine is listed, changed, run, or removed."""

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Final

from loguru import logger
from notification_sender.outbox_client import DEFAULT_SOCKET_PATH
from notification_sender.outbox_client import SocketOutboxClient
from pydantic import Field

from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from routines.chat_app import HttpChatApp
from routines.clock import SystemClock
from routines.data_types import LoadedRoutine
from routines.data_types import RoutineDefinition
from routines.data_types import RoutineDetail
from routines.data_types import RoutineListing
from routines.data_types import RoutineRow
from routines.data_types import RunDetail
from routines.data_types import RunRecord
from routines.data_types import RunResult
from routines.data_types import RunStartReceipt
from routines.data_types import ScheduleChange
from routines.definitions import FileDefinitionStore
from routines.definitions import user_app_names_by_package
from routines.errors import AppOwnedRoutineError
from routines.errors import BrokenDefinitionError
from routines.errors import ChatAppError
from routines.errors import DefinitionValidationError
from routines.errors import DuplicateRoutineError
from routines.errors import RoutinesPausedError
from routines.errors import RunInFlightError
from routines.errors import RunNotFoundError
from routines.fix_brief import build_fix_brief
from routines.interfaces import ChatAppInterface
from routines.interfaces import ClockInterface
from routines.interfaces import DefinitionStoreInterface
from routines.interfaces import LedgerInterface
from routines.interfaces import NotifierInterface
from routines.interfaces import StateStoreInterface
from routines.ledger import FileLedger
from routines.locks import held_lock
from routines.notifications import GatewayNotifier
from routines.paths import RoutinesPaths
from routines.presentation import build_listing
from routines.presentation import build_row
from routines.presentation import fold_run_events
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunTrigger
from routines.registry import app_display_names
from routines.registry import registry_path_of
from routines.repository import GitRepository
from routines.run_results import read_result
from routines.runner import PAUSED_MESSAGE
from routines.runner import Runner
from routines.runner import is_run_process_alive
from routines.runner import spawn_run_process
from routines.schedule import apply_schedule
from routines.schedule import effective_routine
from routines.schedule import is_same_schedule
from routines.schedule import schedule_of
from routines.state import FileStateStore
from routines.tails import read_tail
from routines.update_watch import WorkspaceUpdateWatch

DEFAULT_RUN_LIMIT: Final[int] = 25
# How long a manual start waits for the spawned run to take hold (a fresh interpreter importing the library).
RUN_START_WAIT_SECONDS: Final[float] = 5.0
RUN_START_POLL_SECONDS: Final[float] = 0.05
LOG_TAIL_BYTES: Final[int] = 200_000


class RoutinesService(MutableModel):
    """The library's front door, over the stores and the runner."""

    paths: RoutinesPaths = Field(frozen=True, description="Where everything lives")
    registry_path: Path = Field(frozen=True, description="The app registry, for the apps' display names")
    definitions: DefinitionStoreInterface = Field(frozen=True, description="The definition files")
    states: StateStoreInterface = Field(frozen=True, description="The state files")
    ledger: LedgerInterface = Field(frozen=True, description="The run events")
    chat_app: ChatAppInterface = Field(frozen=True, description="The chat app")
    clock: ClockInterface = Field(frozen=True, description="The time")
    runner: Runner = Field(frozen=True, description="What runs routines")

    def listing(self) -> RoutineListing:
        now = self.clock.now()
        zone = self.clock.local_zone()
        routines = self.definitions.list_routines()
        app_names_by_package = self._app_names_by_package(routines)
        rows = [
            build_row(loaded, self.states.read(loaded.routine_id), now, zone, app_names_by_package)
            for loaded in routines
        ]
        return build_listing(rows, app_display_names(self.registry_path), now, zone)

    def row(self, routine_id: RoutineId) -> RoutineRow:
        loaded = self.definitions.load(routine_id)
        return build_row(
            loaded,
            self.states.read(routine_id),
            self.clock.now(),
            self.clock.local_zone(),
            self._app_names_by_package((loaded,)),
        )

    def _app_names_by_package(self, routines: Sequence[LoadedRoutine]) -> dict[str, str]:
        """The names of the apps that own any of ``routines``, by directory; the records are read only when one
        of them is an app's."""
        if all(loaded.app_package is None for loaded in routines):
            return {}
        return user_app_names_by_package(self.paths)

    def effective(self, routine_id: RoutineId) -> LoadedRoutine:
        """The routine as it runs: its definition, with the schedule its state keeps in place of the file's."""
        return effective_routine(self.definitions.load(routine_id), self.states.read(routine_id))

    def detail(self, routine_id: RoutineId, run_limit: int = DEFAULT_RUN_LIMIT) -> RoutineDetail:
        loaded = self.definitions.load(routine_id)
        state = self.states.read(routine_id)
        now = self.clock.now()
        row = build_row(loaded, state, now, self.clock.local_zone(), self._app_names_by_package((loaded,)))
        runs = fold_run_events(self.ledger.recent_events(routine_id, run_limit), now)
        return RoutineDetail(
            row=row,
            definition=effective_routine(loaded, state).definition,
            definition_path=str(loaded.path),
            runs=tuple(runs),
        )

    def fix_brief(self, routine_id: RoutineId) -> str:
        """The brief a chat that is to fix the routine opens on: what it is, what is wrong, where to look, its
        recent runs and the last finished run's output. Raises RoutineNotFoundError for a routine that is not there."""
        detail = self.detail(routine_id)
        last_finished = next((run for run in detail.runs if run.outcome is not None), None)
        last_run_log = self.log_tail(routine_id, last_finished.run_id)[0] if last_finished is not None else ""
        # The routine's page in the Routines app is at its id.
        return build_fix_brief(detail, f"/{routine_id}", last_run_log)

    def runs(self, routine_id: RoutineId, run_limit: int = DEFAULT_RUN_LIMIT) -> list[RunRecord]:
        self.definitions.load(routine_id)
        return fold_run_events(self.ledger.recent_events(routine_id, run_limit), self.clock.now())

    def run_detail(self, routine_id: RoutineId, run_id: RunId) -> RunDetail:
        self.definitions.load(routine_id)
        records = fold_run_events(self.ledger.events_of_run(routine_id, run_id), self.clock.now())
        if not records:
            raise RunNotFoundError(run_id)
        log, is_truncated = self.log_tail(routine_id, run_id)
        result: RunResult = read_result(self.paths.result_path(routine_id, run_id))
        return RunDetail(run=records[0], log=log, is_log_truncated=is_truncated, links=result.links)

    def run_exists(self, routine_id: RoutineId, run_id: RunId) -> bool:
        """Whether the ledger knows the run; raises RoutineNotFoundError for a routine there is none of."""
        self.definitions.load(routine_id)
        return len(self.ledger.events_of_run(routine_id, run_id)) > 0

    def log_tail(self, routine_id: RoutineId, run_id: RunId) -> tuple[str, bool]:
        """The run's log, or its last part when it is long; whether it was cut."""
        path = self.paths.run_log_path(routine_id, run_id)
        if not path.is_file():
            return "", False
        return read_tail(path, LOG_TAIL_BYTES)

    def last_run_id(self, routine_id: RoutineId) -> RunId | None:
        state = self.states.read(routine_id)
        if state.current_run is not None:
            return state.current_run.run_id
        return state.last_run.run_id if state.last_run is not None else None

    def set_enabled(self, routine_id: RoutineId, is_enabled: bool) -> None:
        self.definitions.load(routine_id)
        self.states.update(
            routine_id,
            lambda state: state.model_copy_update(to_update(state.field_ref().is_enabled, is_enabled)),
        )

    def add(self, routine_id: RoutineId, definition: RoutineDefinition) -> Path:
        """Add the routine; a schedule an earlier routine of the id left in the state is dropped, so the new one
        runs on its own file."""
        written_to = self.definitions.add(routine_id, definition)
        self._drop_kept_schedule(routine_id)
        return written_to

    def replace(
        self,
        routine_id: RoutineId,
        definition: RoutineDefinition,
        change_description: str,
    ) -> Path:
        """Make the routine the definition given; answers the file the change went to. The workspace's own file
        is rewritten and committed, and a schedule its state kept in place of the file's is dropped, so the file
        is what runs. An app's file is never rewritten: a definition that differs from it in the schedule alone
        is kept as the user's schedule in the state, any other raises AppOwnedRoutineError, and a file that does
        not load raises BrokenDefinitionError."""
        loaded = self.definitions.load(routine_id)
        if loaded.is_duplicated or loaded.app_package is None:
            written_to = self.definitions.replace(routine_id, definition, change_description)
            self._drop_kept_schedule(routine_id)
            return written_to
        if loaded.definition is None:
            raise BrokenDefinitionError(routine_id, loaded.error)
        if apply_schedule(loaded.definition, schedule_of(definition)) != definition:
            raise AppOwnedRoutineError(routine_id, loaded.app_package)
        self._keep_user_schedule(routine_id, loaded.definition, definition)
        return self.paths.state_path(routine_id)

    def change_schedule(self, routine_id: RoutineId, change: ScheduleChange) -> RoutineDefinition:
        """Reschedule the routine; answers the definition it now runs as. The workspace's own file is rewritten
        and committed, dropping any schedule its state kept; for a routine an app owns the schedule goes to the
        state and the file stays as it is."""
        loaded = self.definitions.load(routine_id)
        if loaded.definition is None:
            raise BrokenDefinitionError(routine_id, loaded.error)
        rescheduled = apply_schedule(loaded.definition, change)
        if loaded.app_package is None:
            self.definitions.replace(routine_id, rescheduled, "change the schedule")
            self._drop_kept_schedule(routine_id)
        else:
            self._keep_user_schedule(routine_id, loaded.definition, rescheduled)
        return rescheduled

    def keep_schedule_in_state(self, routine_id: RoutineId, change: ScheduleChange) -> RoutineDefinition:
        """Run the routine on the schedule given without rewriting its file, the workspace's own included: the
        schedule is kept in its state, with no commit; answers the definition it now runs as. A schedule that is
        the file's own clears the record instead. A user's reschedule of a workspace routine later rewrites its
        file and drops what is kept here. Raises BrokenDefinitionError for a file that does not load."""
        loaded = self.definitions.load(routine_id)
        if loaded.definition is None:
            raise BrokenDefinitionError(routine_id, loaded.error)
        rescheduled = apply_schedule(loaded.definition, change)
        self._keep_user_schedule(routine_id, loaded.definition, rescheduled)
        return rescheduled

    def _drop_kept_schedule(self, routine_id: RoutineId) -> None:
        if self.states.read(routine_id).schedule_override is None:
            return
        self.states.update(
            routine_id,
            lambda state: state.model_copy_update(to_update(state.field_ref().schedule_override, None)),
        )

    def _keep_user_schedule(
        self, routine_id: RoutineId, definition: RoutineDefinition, rescheduled: RoutineDefinition
    ) -> None:
        """Record the schedule of the rescheduled definition in the routine's state, in place of its file's; a
        schedule that is the file's own again clears the record instead, so the routine follows its file once
        more."""
        override = None if is_same_schedule(rescheduled, definition) else schedule_of(rescheduled)
        self.states.update(
            routine_id,
            lambda state: state.model_copy_update(to_update(state.field_ref().schedule_override, override)),
        )

    def remove(self, routine_id: RoutineId) -> None:
        """Delete the definition and the state; raises RunInFlightError while a run is going, since the run writes
        the state it would pull away. The run lock is held for the removal, so no run starts under it. The chat is
        stopped and the routine's key removed, each tried once, so its chat stays as an ordinary chat. The chat
        and the state go first: a definition removal whose commit is refused still unlinks the file, and a
        retry would then find no routine to clean up after. A routine whose file the library may not delete (an
        app's, or one of several with the id) is refused before anything goes, with the store's own error."""
        loaded = self.definitions.load(routine_id)
        if loaded.is_duplicated:
            raise DuplicateRoutineError(f"{routine_id} is {loaded.error}.")
        if loaded.app_package is not None:
            raise AppOwnedRoutineError(routine_id, loaded.app_package)
        with held_lock(self.paths.run_lock_path(routine_id), f"A run of {routine_id}"):
            state = self.states.read(routine_id)
            if state.current_run is not None and is_run_process_alive(state.current_run):
                raise RunInFlightError(f"A run of {routine_id} is going; wait for it to finish or stop it first.")
            if state.chat_id is not None:
                try:
                    self.chat_app.stop_chat(state.chat_id)
                except ChatAppError as e:
                    logger.warning(
                        "Removing {} but could not stop its chat {}: {}",
                        routine_id,
                        state.chat_id,
                        e,
                    )
            try:
                self.chat_app.remove_recurrence_key(routine_id)
            except ChatAppError as e:
                logger.warning("Removing {} but could not remove its key from the chat app: {}", routine_id, e)
            self.states.remove(routine_id)
            self.definitions.remove(routine_id)

    def is_running(self, routine_id: RoutineId) -> bool:
        """Whether a run is going: the state records a run whose process still runs (the record a killed runner
        left behind is the tick's to reap, not a run). The run lock is never probed: a probe takes it for an
        instant, which would refuse a run starting at that very moment."""
        current = self.states.read(routine_id).current_run
        return current is not None and is_run_process_alive(current)

    def start_run_detached(self, routine_id: RoutineId, requesting_chat_id: str | None) -> RunStartReceipt:
        """A manual run in a process of its own, started by ``requesting_chat_id``'s agent when one asked; raises
        RunInFlightError when one is already going, including one that took the routine between this check and the
        spawn (the spawned run then stops at the lock), and RoutinesPausedError while the workspace's update has
        routines paused."""
        loaded = self.definitions.load(routine_id)
        if loaded.definition is None:
            raise DefinitionValidationError(f"{routine_id} cannot run: {loaded.error}")
        if self.is_running(routine_id):
            raise RunInFlightError(f"A run of {routine_id} is already going.")
        if self.runner.is_paused_for_update():
            raise RoutinesPausedError(PAUSED_MESSAGE)
        run_id = RunId.generate()
        spawn_run_process(self.paths, routine_id, RunTrigger.MANUAL, run_id, requesting_chat_id)
        self._wait_for_run_to_take_hold(routine_id, run_id)
        return RunStartReceipt(routine_id=routine_id, run_id=run_id)

    def _wait_for_run_to_take_hold(self, routine_id: RoutineId, run_id: RunId) -> None:
        """Wait, for a bounded time, until the spawned run has its books: the receipt then means a run is going,
        so a page that reads the routine right after it sees the run rather than a gap. Raises RunInFlightError
        when another run took the routine instead, whose lock the spawned run stops at."""
        deadline = self.clock.now() + timedelta(seconds=RUN_START_WAIT_SECONDS)
        while self.clock.now() < deadline:
            state = self.states.read(routine_id)
            current = state.current_run
            if current is not None and current.run_id == run_id:
                return
            if state.last_run is not None and state.last_run.run_id == run_id:
                return
            if current is not None and is_run_process_alive(current):
                raise RunInFlightError(f"A run of {routine_id} is already going.")
            self.clock.pause(RUN_START_POLL_SECONDS)
        logger.warning(
            "The run {} of {} had not taken hold after {} seconds", run_id, routine_id, RUN_START_WAIT_SECONDS
        )


def build_service(paths: RoutinesPaths, environ: dict[str, str]) -> RoutinesService:
    """The service over the real stores, the chat app on loopback, the gateway, and the machine's clock."""
    clock = SystemClock()
    registry_path = registry_path_of(paths.repo_root, environ)
    repository = GitRepository(repo_root=paths.repo_root, clock=clock)
    definitions = FileDefinitionStore(paths=paths, repository=repository)
    states = FileStateStore(paths=paths)
    ledger = FileLedger(paths=paths)
    chat_app = HttpChatApp(repo_root=paths.repo_root, registry_path=registry_path, environ=environ, clock=clock)
    notifier: NotifierInterface = GatewayNotifier(
        environ=environ, outbox=SocketOutboxClient(DEFAULT_SOCKET_PATH, paths.repo_root)
    )
    runner = Runner(
        paths=paths,
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        notifier=notifier,
        clock=clock,
        update_watch=WorkspaceUpdateWatch(repo_root=paths.repo_root, environ=environ),
    )
    return RoutinesService(
        paths=paths,
        registry_path=registry_path,
        definitions=definitions,
        states=states,
        ledger=ledger,
        chat_app=chat_app,
        clock=clock,
        runner=runner,
    )
