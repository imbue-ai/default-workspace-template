"""The runner: one run of a routine, the once-a-minute tick that starts the due ones, and the housekeeping."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final
from typing import assert_never
from uuid import uuid4

from loguru import logger
from pydantic import Field

from chat_background_tasks.markers import is_process_live
from chat_background_tasks.markers import process_start_time
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import format_nanosecond_iso_timestamp
from imbue.imbue_common.logging import generate_log_event_id
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.primitives import NonNegativeInt
from routines.data_types import CurrentRun
from routines.data_types import LastRun
from routines.data_types import LoadedRoutine
from routines.data_types import PausedRoutine
from routines.data_types import PausedRun
from routines.data_types import RUN_BLOCKED_EVENT
from routines.data_types import RUN_FINISHED_EVENT
from routines.data_types import RUN_STARTED_EVENT
from routines.data_types import RoutineDefinition
from routines.data_types import RoutineState
from routines.data_types import RunBlockedEvent
from routines.data_types import RunFinishedEvent
from routines.data_types import RunResult
from routines.data_types import RunStartedEvent
from routines.data_types import TickReport
from routines.data_types import UpdatePause
from routines.data_types import UpdatePauseReport
from routines.data_types import WakeInFlight
from routines.data_types import WakeOutcome
from routines.errors import DefinitionValidationError
from routines.errors import RoutinesPausedError
from routines.errors import UpdateNotInFlightError
from routines.interfaces import ChatAppInterface
from routines.interfaces import ClockInterface
from routines.interfaces import DefinitionStoreInterface
from routines.interfaces import LedgerInterface
from routines.interfaces import NotifierInterface
from routines.interfaces import StateStoreInterface
from routines.interfaces import UpdateWatchInterface
from routines.locks import held_lock
from routines.locks import tried_lock
from routines.locks import waited_lock
from routines.paths import RUNS_DIRNAME
from routines.paths import RoutinesPaths
from routines.primitives import LEDGER_DIRNAME
from routines.primitives import RUN_EVENTS_SOURCE
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunKind
from routines.primitives import RunOutcome
from routines.primitives import RunTrigger
from routines.primitives import RunWarning
from routines.run_results import clear_failure_report
from routines.run_results import read_result
from routines.run_results import take_failure_report
from routines.schedule import effective_routine
from routines.schedule import is_switched_on
from routines.schedule import next_due
from routines.tails import read_tail
from routines.wake import slash_command_of
from routines.wake import wake_skill

OUTPUT_TAIL_BYTES: Final[int] = 4096
# A run finding its lock held tries again this often before it counts as refused: a removal holds the lock for
# an instant, and two spawns of one routine must end with one run and one refusal, not two refusals.
RUN_LOCK_RETRY_PAUSES: Final[tuple[float, ...]] = (0.1,) * 5
# After the timeout the process group is asked to stop, then killed if it has not.
TERMINATE_GRACE_SECONDS: Final[float] = 5.0
_GROUP_DRAIN_POLL_SECONDS: Final[float] = 0.05
RUN_DIR_RETENTION: Final[timedelta] = timedelta(days=90)
# The furthest ahead a tick names its next work, so a change tick_gate.py cannot see waits no longer than this.
NEXT_DUE_CEILING: Final[timedelta] = timedelta(minutes=15)
INTERRUPTED_SUMMARY: Final[str] = "The run was cut off before it finished, most likely by a restart."
PAUSED_SUMMARY: Final[str] = "Paused while the workspace's update applied; it runs again once the update is done."
PAUSED_MESSAGE: Final[str] = "Routines are paused while the workspace's update applies; try again once it is done."
TIMED_OUT_SUMMARY: Final[str] = "The run was stopped because it took longer than its time limit."
RUNNER_FAILED_SUMMARY: Final[str] = "The runner itself failed before the run could finish; its log has the error."
RUN_DIR_ENV: Final[str] = "ROUTINES_RUN_DIR"
RUN_ID_ENV: Final[str] = "ROUTINES_RUN_ID"
ROUTINE_ID_ENV: Final[str] = "ROUTINES_ROUTINE_ID"
# What started the run, spelled as `routines run --trigger` spells it: `scheduled` or `manual`.
TRIGGER_ENV: Final[str] = "ROUTINES_TRIGGER"
# The run the pause for an update stopped, set only for the run that takes it over.
RESUMES_RUN_ID_ENV: Final[str] = "ROUTINES_RESUMES_RUN_ID"
# How long the pause gives a stopped runner to exit before it is killed.
PAUSE_STOP_GRACE_SECONDS: Final[float] = 5.0
_TIMED_OUT_EXIT_CODE: Final[int] = 124
# What a shell answers for a command it could not find, for a command whose executable is missing.
_MISSING_EXECUTABLE_EXIT_CODE: Final[int] = 127


class _Execution(FrozenModel):
    """What running the routine's work produced, before the books are closed."""

    outcome: RunOutcome = Field(description="How the work ended")
    exit_code: int | None = Field(description="The process's exit code; None for a skill run")
    summary: str = Field(description="One line about it, possibly empty")
    chat_id: str | None = Field(description="The chat a skill run, or a wake inside the run, used")
    warnings: tuple[RunWarning, ...] = Field(description="What was worth saying beside the outcome")


def _envelope(event_type: str, now: datetime) -> dict[str, str]:
    return {
        "timestamp": format_nanosecond_iso_timestamp(now),
        "type": event_type,
        "event_id": generate_log_event_id(),
        "source": RUN_EVENTS_SOURCE,
    }


def _read_output_tail(log_path: Path) -> str:
    """The log's last part for the finish event; empty for a run that wrote no log, or one whose log cannot be read."""
    try:
        text, _ = read_tail(log_path, OUTPUT_TAIL_BYTES)
    except FileNotFoundError:
        return ""
    except OSError as e:
        logger.warning("Recording the run without its output: the log {} could not be read ({})", log_path, e)
        return ""
    return text


def is_run_process_alive(current: CurrentRun) -> bool:
    """Whether the run's process still runs: the process the run recorded, not a later one given its pid."""
    return is_process_live(current.pid, current.pid_start)


def spawn_run_process(
    paths: RoutinesPaths, routine_id: RoutineId, trigger: RunTrigger, run_id: RunId, requesting_chat_id: str | None
) -> None:
    """A detached runner process for one run, its own output going to the run's log: a caller never waits on a run."""
    log_path = paths.run_log_path(routine_id, run_id)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # own-process: outlives-caller -- a run is detached, and its caller never waits on it
    argv = [
        sys.executable,
        "-m",
        "routines.cli",
        "run",
        str(routine_id),
        "--trigger",
        trigger.lower(),
        "--run-id",
        str(run_id),
        # Always given, so a run nobody's chat asked for never takes the chat id from the inherited environment.
        "--requesting-chat-id",
        requesting_chat_id or "",
    ]
    with log_path.open("ab") as log_handle:
        process = subprocess.Popen(
            argv,
            cwd=paths.repo_root,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    reap_in_background(process)


def reap_in_background(process: subprocess.Popen[bytes]) -> None:
    """Collect the process's exit from a thread of its own, so a spawner that lives on (the Routines app) leaves
    no zombie behind, whose pid the tick would keep reading as a run still going."""
    threading.Thread(target=process.wait, name=f"reap-{process.pid}", daemon=True).start()


class Runner(MutableModel):
    """Runs routines and ticks the schedule, over the stores and services it is given."""

    paths: RoutinesPaths = Field(frozen=True, description="Where everything lives")
    definitions: DefinitionStoreInterface = Field(frozen=True, description="The definition files")
    states: StateStoreInterface = Field(frozen=True, description="The state files")
    ledger: LedgerInterface = Field(frozen=True, description="The run events")
    chat_app: ChatAppInterface = Field(frozen=True, description="The chat app, for skill runs")
    notifier: NotifierInterface = Field(frozen=True, description="The feed")
    clock: ClockInterface = Field(frozen=True, description="The time")
    update_watch: UpdateWatchInterface = Field(frozen=True, description="The workspace's update, which pauses runs")

    def run(
        self, routine_id: RoutineId, trigger: RunTrigger, run_id: RunId | None, requesting_chat_id: str | None
    ) -> RunFinishedEvent:
        """One run, start to finish, recorded as started by ``requesting_chat_id``'s agent when one asked for it;
        raises RunInFlightError when one is already going, and RoutinesPausedError while the workspace's update has
        routines paused."""
        loaded = self.definitions.load(routine_id)
        if loaded.definition is None:
            raise DefinitionValidationError(f"{routine_id} cannot run: {loaded.error}")
        definition = loaded.definition
        if self.is_paused_for_update():
            raise RoutinesPausedError(PAUSED_MESSAGE)
        with held_lock(
            self.paths.run_lock_path(routine_id), f"A run of {routine_id}", RUN_LOCK_RETRY_PAUSES, self.clock.pause
        ):
            effective_run_id = run_id if run_id is not None else RunId.generate()
            run_dir = self.paths.run_dir(routine_id, effective_run_id)
            run_dir.mkdir(parents=True, exist_ok=True)
            started_at = self.clock.now()
            resumes = self._record_start(
                routine_id, effective_run_id, definition, trigger, requesting_chat_id, started_at
            )
            execution: _Execution | None = None
            try:
                # A pause that began between the check above and the start being recorded found no run to stop;
                # the run stops itself, so that no run is ever left going beside the update.
                execution = (
                    _paused_execution()
                    if self.is_paused_for_update()
                    else self._execute(routine_id, effective_run_id, trigger, definition, run_dir, resumes)
                )
            finally:
                # An error in the runner itself goes on to the caller (and the run's log, which is this process's
                # stderr); the books are closed first so the run is not later taken for one a restart cut off.
                if execution is None:
                    self._record_finish(
                        routine_id,
                        effective_run_id,
                        definition,
                        trigger,
                        requesting_chat_id,
                        started_at,
                        self.clock.now(),
                        _Execution(
                            outcome=RunOutcome.FAILED,
                            exit_code=None,
                            summary=RUNNER_FAILED_SUMMARY,
                            chat_id=None,
                            warnings=(),
                        ),
                    )
            finished_at = self.clock.now()
            return self._record_finish(
                routine_id,
                effective_run_id,
                definition,
                trigger,
                requesting_chat_id,
                started_at,
                finished_at,
                execution,
            )

    def _record_start(
        self,
        routine_id: RoutineId,
        run_id: RunId,
        definition: RoutineDefinition,
        trigger: RunTrigger,
        requesting_chat_id: str | None,
        now: datetime,
    ) -> PausedRun | None:
        """Record the run as the one in flight, taking over the run a pause stopped, which it answers."""
        command = shlex.join(definition.command) if definition.command else slash_command_of(str(definition.skill))

        def start(state: RoutineState) -> RoutineState:
            current = CurrentRun(
                run_id=run_id,
                pid=os.getpid(),
                pid_start=process_start_time(os.getpid()),
                trigger=trigger,
                requesting_chat_id=requesting_chat_id,
                started_at=now,
                resumes=state.paused_run,
            )
            return state.model_copy_update(
                to_update(state.field_ref().current_run, current),
                to_update(state.field_ref().last_started_at, now),
                to_update(state.field_ref().paused_run, None),
            )

        # The state first: it is what the reaper reads, so a runner that dies between the two writes leaves a
        # run the tick can close off rather than a ledger start nothing ever finishes.
        started = self.states.update(routine_id, start)
        resumes = started.current_run.resumes if started.current_run is not None else None
        self.ledger.append(
            RunStartedEvent(
                **_envelope(RUN_STARTED_EVENT, now),
                routine_id=routine_id,
                run_id=run_id,
                trigger=trigger,
                requesting_chat_id=requesting_chat_id,
                kind=definition.kind,
                command=command,
                resumes_run_id=resumes.run_id if resumes is not None else None,
            )
        )
        return resumes

    def _execute(
        self,
        routine_id: RoutineId,
        run_id: RunId,
        trigger: RunTrigger,
        definition: RoutineDefinition,
        run_dir: Path,
        resumes: PausedRun | None,
    ) -> _Execution:
        if definition.skill is not None:
            return self._execute_skill(routine_id, run_id, definition, resumes)
        assert definition.command is not None
        return self._execute_command(
            routine_id,
            run_id,
            trigger,
            definition.command,
            definition.timeout.timedelta,
            run_dir,
            resumes,
        )

    def _execute_command(
        self,
        routine_id: RoutineId,
        run_id: RunId,
        trigger: RunTrigger,
        command: tuple[str, ...],
        timeout: timedelta,
        run_dir: Path,
        resumes: PausedRun | None,
    ) -> _Execution:
        log_path = self.paths.run_log_path(routine_id, run_id)
        environment = {
            **{name: value for name, value in os.environ.items() if name != RESUMES_RUN_ID_ENV},
            RUN_DIR_ENV: str(run_dir),
            RUN_ID_ENV: str(run_id),
            ROUTINE_ID_ENV: str(routine_id),
            TRIGGER_ENV: trigger.lower(),
            **({RESUMES_RUN_ID_ENV: str(resumes.run_id)} if resumes is not None else {}),
        }
        with log_path.open("ab") as log_handle:
            try:
                process = subprocess.Popen(
                    list(command),
                    cwd=self.paths.repo_root,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                    env=environment,
                )
            except OSError as e:
                log_handle.write(f"could not start the command: {e}\n".encode())
                return _Execution(
                    outcome=RunOutcome.FAILED,
                    exit_code=_MISSING_EXECUTABLE_EXIT_CODE,
                    summary=str(e),
                    chat_id=None,
                    warnings=(),
                )
            self.states.update(routine_id, _recording_command_group(run_id, process.pid))
            try:
                exit_code = process.wait(timeout=timeout.total_seconds())
            except subprocess.TimeoutExpired:
                _stop_process_group(process)
                log_handle.write(f"\n{TIMED_OUT_SUMMARY}\n".encode())
                return _Execution(
                    outcome=RunOutcome.TIMED_OUT,
                    exit_code=_TIMED_OUT_EXIT_CODE,
                    summary=TIMED_OUT_SUMMARY,
                    chat_id=None,
                    warnings=(),
                )
        result = read_result(self.paths.result_path(routine_id, run_id))
        return _Execution(
            outcome=_command_outcome(exit_code, result),
            exit_code=exit_code,
            summary=result.summary or "",
            chat_id=result.chat_id,
            warnings=result.warnings,
        )

    def _execute_skill(
        self, routine_id: RoutineId, run_id: RunId, definition: RoutineDefinition, resumes: PausedRun | None
    ) -> _Execution:
        assert definition.skill is not None
        wake = self.wake(
            routine_id,
            wake_request_id(run_id),
            run_id,
            routine_id,
            str(definition.title),
            str(definition.skill),
            definition.timeout.timedelta,
            resumes.wake if resumes is not None else None,
        )
        self._append_to_log(routine_id, run_id, f"{wake.outcome.lower()}: {wake.summary}\n")
        return _Execution(
            outcome=wake.outcome,
            exit_code=None,
            summary=wake.summary,
            chat_id=wake.chat_id,
            warnings=wake.warnings,
        )

    def wake(
        self,
        routine_id: RoutineId,
        request_id: RecurrenceRequestId,
        run_id: RunId | None,
        run_routine_id: RoutineId | None,
        title: str,
        skill: str,
        timeout: timedelta,
        # The turn the run a pause stopped was waiting on, which this wake waits on instead of starting another
        # while the chat is still at it; None for a wake that takes over no such turn.
        resumed_wake: WakeInFlight | None,
    ) -> WakeOutcome:
        """Start a new recurrence of the routine's chat with the skill, every attempt carrying the request id, and
        wait for the turn, keeping the chat on the routine's state. An agent that answers after reporting its work
        failed (``routines report-failure``) ends the wake FAILED, with its report as the summary.

        Given the run this happens inside (``run_id`` of ``run_routine_id``: a skill run's own, or the run of a
        command that calls ``routines wake``, possibly for another routine's chat), an agent that stops to wait
        on the user is recorded on that run and announced to the feed, and the turn waited on is recorded on it,
        so a pause can hand it to the next run.
        """

        def on_blocked() -> None:
            if run_id is None or run_routine_id is None:
                return
            self.ledger.append(
                RunBlockedEvent(
                    **_envelope(RUN_BLOCKED_EVENT, self.clock.now()),
                    routine_id=run_routine_id,
                    run_id=run_id,
                )
            )
            self.states.update(run_routine_id, _mark_current_run_blocked)
            if not self.notifier.notify(run_routine_id, title, f"{title} needs you."):
                self._append_to_log(
                    run_routine_id, run_id, "The notification that the agent is waiting did not go out.\n"
                )

        def on_chat_known(chat_id: str) -> None:
            self.states.update(
                routine_id,
                lambda current: current.model_copy_update(to_update(current.field_ref().chat_id, chat_id)),
            )

        def on_turn_waited_on(chat_id: str, opening_event_id: str | None) -> None:
            if run_id is None or run_routine_id is None:
                return
            waited_on = WakeInFlight(routine_id=routine_id, chat_id=chat_id, opening_event_id=opening_event_id)
            self.states.update(run_routine_id, _recording_wake(run_id, waited_on))

        def on_new_turn() -> None:
            # A report left by an earlier turn says nothing about a new one; a turn taken over from a paused run
            # is still the one waited on, so its report is kept for this wake.
            clear_failure_report(self.paths, routine_id)

        outcome = wake_skill(
            routine_id=routine_id,
            title=title,
            skill=skill,
            known_chat_id=self.states.read(routine_id).chat_id,
            request_id=request_id,
            timeout=timeout,
            chat_app=self.chat_app,
            clock=self.clock,
            on_blocked=on_blocked,
            on_chat_known=on_chat_known,
            on_turn_waited_on=on_turn_waited_on,
            resumed_wake=resumed_wake if resumed_wake is not None and resumed_wake.routine_id == routine_id else None,
            on_new_turn=on_new_turn,
        )
        if outcome.outcome is not RunOutcome.SUCCEEDED:
            return outcome
        report = take_failure_report(self.paths, routine_id)
        if report is None:
            return outcome
        return outcome.model_copy_update(
            to_update(outcome.field_ref().outcome, RunOutcome.FAILED),
            to_update(outcome.field_ref().summary, report.summary or outcome.summary),
        )

    def _append_to_log(self, routine_id: RoutineId, run_id: RunId, text: str) -> None:
        log_path = self.paths.run_log_path(routine_id, run_id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log_handle:
            log_handle.write(text)

    def _record_finish(
        self,
        routine_id: RoutineId,
        run_id: RunId,
        definition: RoutineDefinition,
        trigger: RunTrigger,
        requesting_chat_id: str | None,
        started_at: datetime,
        finished_at: datetime,
        execution: _Execution,
    ) -> RunFinishedEvent:
        duration = (finished_at - started_at).total_seconds()
        event = RunFinishedEvent(
            **_envelope(RUN_FINISHED_EVENT, finished_at),
            routine_id=routine_id,
            run_id=run_id,
            outcome=execution.outcome,
            exit_code=execution.exit_code,
            duration_seconds=duration,
            summary=execution.summary,
            chat_id=execution.chat_id,
            warnings=execution.warnings,
            output_tail=_read_output_tail(self.paths.run_log_path(routine_id, run_id)),
        )
        self.ledger.append(event)
        last_run = LastRun(
            run_id=run_id,
            trigger=trigger,
            requesting_chat_id=requesting_chat_id,
            kind=definition.kind,
            outcome=execution.outcome,
            summary=execution.summary,
            started_at=started_at,
            finished_at=finished_at,
            warnings=execution.warnings,
        )
        state = self.states.update(
            routine_id,
            lambda current: _close_books(current, last_run, execution.chat_id, finished_at),
        )
        if execution.outcome is not RunOutcome.PAUSED:
            self._notify_after_run(routine_id, run_id, definition, state)
        return event

    def _notify_after_run(
        self, routine_id: RoutineId, run_id: RunId, definition: RoutineDefinition, state: RoutineState
    ) -> None:
        failures = int(state.consecutive_failures)
        threshold = int(definition.notify_after_failures)
        if failures == 0:
            if state.is_failure_notified:
                self._announce(routine_id, run_id, definition, f"{definition.title} is working again.", False)
            return
        if threshold > 0 and failures >= threshold and not state.is_failure_notified:
            times = "once" if failures == 1 else f"{failures} times in a row"
            self._announce(routine_id, run_id, definition, f"{definition.title} has failed {times}.", True)

    def _announce(
        self, routine_id: RoutineId, run_id: RunId, definition: RoutineDefinition, message: str, is_notified: bool
    ) -> None:
        """Tell the feed, and only then record that the streak's state has been told; a post that did not go out
        is noted in the run's log and tried again after the next run."""
        if not self.notifier.notify(routine_id, str(definition.title), message):
            self._append_to_log(routine_id, run_id, f"The notification {message!r} did not go out.\n")
            return
        self.states.update(
            routine_id,
            lambda current: current.model_copy_update(to_update(current.field_ref().is_failure_notified, is_notified)),
        )

    def tick(self) -> TickReport:
        """Section 6.1 of the spec: reap, start what is due, keep house once a day."""
        with tried_lock(self.paths.tick_lock_path) as is_held:
            if not is_held:
                return TickReport(started=(), reaped=(), is_skipped=True, is_paused=False)
            read_from_ns = self._touch_next_due_draft()
            routines = self.definitions.list_routines()
            reaped = self._reap_dead_runs(routines)
            is_paused = self.is_paused_for_update()
            started = [] if is_paused else self._start_due_runs(routines)
            self._housekeep()
            self._record_next_due(routines, read_from_ns)
            return TickReport(started=tuple(started), reaped=tuple(reaped), is_skipped=False, is_paused=is_paused)

    def is_paused_for_update(self) -> bool:
        """Whether routines are paused for the workspace's update. A pause outlives its update only by mistake (the
        update ended without lifting it, or its lead is gone), so a pause whose update run is no longer under way is
        removed rather than obeyed."""
        pause = self.states.read_update_pause()
        if pause is None:
            return False
        if self.update_watch.is_in_flight(pause.update_run):
            return True
        logger.warning(
            "Lifting the pause for the update run of {} that started at {}: that run is no longer under way",
            pause.update_run.chat_agent_name,
            pause.update_run.started_at,
        )
        self.states.clear_update_pause()
        return False

    def pause_for_update(self) -> UpdatePauseReport:
        """Pause routines while the workspace's update applies: no run starts until ``resume_after_update`` (or the
        update run ending), and every run in flight is stopped and kept as paused, to run again after. Raises
        UpdateNotInFlightError when no update run is under way to pause for."""
        update_run = self.update_watch.in_flight_run()
        if update_run is None:
            raise UpdateNotInFlightError("No update is under way, so there is nothing to pause routines for.")
        # The pause is written before any run is looked at: a run that starts after it stops itself, and one that
        # started before it is found below.
        self.states.write_update_pause(UpdatePause(paused_at=self.clock.now(), update_run=update_run))
        paused: list[PausedRoutine] = []
        unstopped: list[PausedRoutine] = []
        # Under the tick's lock: a tick would otherwise reap a run whose runner this has stopped and close it as
        # interrupted before it is closed as paused.
        with waited_lock(self.paths.tick_lock_path):
            for loaded in self.definitions.list_routines():
                state = self._state_or_none(loaded.routine_id)
                if state is None or state.current_run is None:
                    continue
                current = state.current_run
                title = str(loaded.definition.title) if loaded.definition is not None else loaded.routine_id.as_title
                stopped = PausedRoutine(routine_id=loaded.routine_id, title=title, run_id=current.run_id)
                if not self._stop_run(loaded.routine_id, current):
                    unstopped.append(stopped)
                    continue
                if self._close_off_paused(loaded, current):
                    paused.append(stopped)
        return UpdatePauseReport(paused=tuple(paused), unstopped=tuple(unstopped))

    def resume_after_update(self) -> bool:
        """Lift the pause, so the next tick runs what the pause stopped and what fell due meanwhile; answers
        whether there was a pause to lift."""
        is_paused = self.states.read_update_pause() is not None
        self.states.clear_update_pause()
        return is_paused

    def _stop_run(self, routine_id: RoutineId, current: CurrentRun) -> bool:
        """Stop a run in flight for the pause: its runner first, so it records no ending of its own, then whatever of
        its command is left. Answers whether nothing of the run still runs."""
        if is_run_process_alive(current):
            if not _signal_and_wait_gone(current, signal.SIGTERM) and not _signal_and_wait_gone(
                current, signal.SIGKILL
            ):
                logger.warning("The runner {} of the run {} is still alive after SIGKILL", current.pid, current.run_id)
                return False
        # Read again now that the runner is gone: it may have started its command after ``current`` was read.
        state = self._state_or_none(routine_id)
        recorded = state.current_run if state is not None else None
        pgid = (
            recorded.command_pgid
            if recorded is not None and recorded.run_id == current.run_id
            else current.command_pgid
        )
        if pgid:
            _kill_process_group(pgid)
            return not _is_process_group_alive(pgid)
        return True

    def _close_off_paused(self, loaded: LoadedRoutine, current: CurrentRun) -> bool:
        """Close the books on a run the pause stopped, unless it finished on its own meanwhile; answers whether
        it closed them."""
        routine_id = loaded.routine_id
        now = self.clock.now()
        last_run = LastRun(
            run_id=current.run_id,
            trigger=current.trigger,
            requesting_chat_id=current.requesting_chat_id,
            kind=loaded.definition.kind if loaded.definition is not None else RunKind.COMMAND,
            outcome=RunOutcome.PAUSED,
            summary=PAUSED_SUMMARY,
            started_at=current.started_at,
            finished_at=now,
        )
        closed = self.states.update(routine_id, _closing_off(current.run_id, last_run))
        if closed.last_run != last_run:
            return False
        logger.info("Paused the run {} of {} for the workspace's update", current.run_id, routine_id)
        self.ledger.append(
            RunFinishedEvent(
                **_envelope(RUN_FINISHED_EVENT, now),
                routine_id=routine_id,
                run_id=current.run_id,
                outcome=RunOutcome.PAUSED,
                exit_code=None,
                duration_seconds=(now - current.started_at).total_seconds(),
                summary=PAUSED_SUMMARY,
                chat_id=closed.chat_id,
                warnings=(),
                output_tail=_read_output_tail(self.paths.run_log_path(routine_id, current.run_id)),
            )
        )
        return True

    def _state_or_none(self, routine_id: RoutineId) -> RoutineState | None:
        """The routine's state, or None (logged) for a state file that cannot be opened: the tick serves every
        routine, so one broken file keeps the rest from running only if it is let to."""
        try:
            return self.states.read(routine_id)
        except OSError as e:
            logger.warning("Skipping {} this tick: its state cannot be read ({})", routine_id, e)
            return None

    def _reap_dead_runs(self, routines: list[LoadedRoutine]) -> list[RoutineId]:
        reaped: list[RoutineId] = []
        for loaded in routines:
            routine_id = loaded.routine_id
            state = self._state_or_none(routine_id)
            if state is None:
                continue
            current = state.current_run
            if current is None or is_run_process_alive(current):
                continue
            if current.command_pgid:
                # The runner is gone but its command may not be: a run is closed only once nothing of it still
                # runs, or the next run of the routine would go beside it.
                _kill_process_group(current.command_pgid)
            now = self.clock.now()
            kind = loaded.definition.kind if loaded.definition is not None else RunKind.COMMAND
            last_run = LastRun(
                run_id=current.run_id,
                trigger=current.trigger,
                requesting_chat_id=current.requesting_chat_id,
                kind=kind,
                outcome=RunOutcome.INTERRUPTED,
                summary=INTERRUPTED_SUMMARY,
                started_at=current.started_at,
                finished_at=now,
            )
            # The state is closed under its lock and only while it still names the run: a run that finished
            # between the read above and here closed its own books, and gets no second finish.
            closed = self.states.update(routine_id, _closing_off(current.run_id, last_run))
            if closed.last_run != last_run:
                continue
            logger.warning(
                "Closing off the run {} of {}: its process is gone",
                current.run_id,
                routine_id,
            )
            self.ledger.append(
                RunFinishedEvent(
                    **_envelope(RUN_FINISHED_EVENT, now),
                    routine_id=routine_id,
                    run_id=current.run_id,
                    outcome=RunOutcome.INTERRUPTED,
                    exit_code=None,
                    duration_seconds=None,
                    summary=INTERRUPTED_SUMMARY,
                    chat_id=state.chat_id,
                    warnings=(),
                    output_tail=_read_output_tail(self.paths.run_log_path(routine_id, current.run_id)),
                )
            )
            # An interruption is a failed attempt: a runner that keeps dying is as broken as a command that
            # keeps failing, and the user is told the same way.
            if loaded.definition is not None:
                self._notify_after_run(routine_id, current.run_id, loaded.definition, closed)
            reaped.append(routine_id)
        return reaped

    def _start_due_runs(self, routines: list[LoadedRoutine]) -> list[RoutineId]:
        # The state says whether a run is in flight; the lock is never probed here, since a probe takes it for
        # an instant and would refuse a run starting at that very moment. A spawn that finds the lock held
        # (a run started between the read and the spawn) exits silently, as a scheduled run does.
        now = self.clock.now()
        zone = self.clock.local_zone()
        started: list[RoutineId] = []
        for loaded in routines:
            if loaded.definition is None:
                continue
            state = self._state_or_none(loaded.routine_id)
            if state is None or not is_switched_on(loaded, state) or state.current_run is not None:
                continue
            definition = effective_routine(loaded, state).definition
            assert definition is not None
            due = next_due(definition, state, now, zone)
            if due is None or due > now:
                continue
            self._spawn_run(loaded.routine_id)
            started.append(loaded.routine_id)
        return started

    def _next_due_draft_path(self) -> Path:
        return self.paths.next_due_path.with_suffix(".json.tmp")

    def _touch_next_due_draft(self) -> int:
        """The present by the filesystem's clock, which also dates the files ``tick_gate.py`` compares the record to."""
        draft = self._next_due_draft_path()
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.touch()
        return draft.stat().st_mtime_ns

    def _record_next_due(self, routines: list[LoadedRoutine], read_from_ns: int) -> None:
        """Write when the tick next has work, which ``tick_gate.py`` reads to skip the minutes before it: the soonest
        due moment of a switched-on routine, now while a run is in flight or a state cannot be read, and never later
        than ``NEXT_DUE_CEILING``. Dated ``read_from_ns``, from before the tick read anything, so a file changed after
        the tick read it is newer than the record."""
        now = self.clock.now()
        zone = self.clock.local_zone()
        soonest = now + NEXT_DUE_CEILING
        for loaded in routines:
            state = self._state_or_none(loaded.routine_id)
            if state is None or state.current_run is not None:
                soonest = now
                break
            if loaded.definition is None or not is_switched_on(loaded, state):
                continue
            definition = effective_routine(loaded, state).definition
            assert definition is not None
            due = next_due(definition, state, now, zone)
            if due is not None:
                soonest = min(soonest, due)
        draft = self._next_due_draft_path()
        draft.write_text(json.dumps({"next_due": soonest.isoformat()}) + "\n")
        os.utime(draft, ns=(read_from_ns, read_from_ns))
        draft.replace(self.paths.next_due_path)

    def _spawn_run(self, routine_id: RoutineId) -> None:
        logger.info("Starting a scheduled run of {}", routine_id)
        spawn_run_process(self.paths, routine_id, RunTrigger.SCHEDULED, RunId.generate(), None)

    def _housekeep(self) -> None:
        now = self.clock.now()
        today = now.strftime("%Y-%m-%d")
        stamp_path = self.paths.housekeeping_path
        if _read_housekeeping_date(stamp_path) == today:
            return
        self.ledger.rotate_if_large(now)
        self._prune_old_run_dirs(now)
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        stamp_path.write_text(json.dumps({"date": today}) + "\n")

    def _prune_old_run_dirs(self, now: datetime) -> None:
        # Every routine directory under the state, not only the defined routines': the runs of a routine whose
        # definition is gone are the ones nothing else cleans up.
        cutoff = now.timestamp() - RUN_DIR_RETENTION.total_seconds()
        if not self.paths.state_dir.is_dir():
            return
        for routine_dir in self.paths.state_dir.iterdir():
            if routine_dir.name == LEDGER_DIRNAME:
                continue
            runs_dir = routine_dir / RUNS_DIRNAME
            if not runs_dir.is_dir():
                continue
            for run_dir in runs_dir.iterdir():
                try:
                    if run_dir.is_dir() and run_dir.stat().st_mtime < cutoff:
                        shutil.rmtree(run_dir)
                except OSError as e:
                    logger.warning("Could not prune the run directory {}: {}", run_dir, e)


def _read_housekeeping_date(stamp_path: Path) -> str | None:
    """The day the house was last kept, from the stamp; None, with a warning, for a stamp that cannot be read."""
    if not stamp_path.is_file():
        return None
    try:
        stamp = json.loads(stamp_path.read_text())
    except (OSError, ValueError) as e:
        logger.warning("Keeping house again: the stamp {} could not be read ({})", stamp_path, e)
        return None
    date = stamp.get("date") if isinstance(stamp, dict) else None
    if not isinstance(date, str):
        logger.warning("Keeping house again: the stamp {} names no date", stamp_path)
        return None
    return date


def wake_request_id(skill_run_id: RunId | None) -> RecurrenceRequestId:
    """The id every attempt of one wake's call carries: a skill run's own id, else one minted for the wake, so that
    two ``routines wake`` inside one command run are two calls and not a repeat of one."""
    return RecurrenceRequestId(str(skill_run_id) if skill_run_id is not None else f"wake-{uuid4().hex}")


def _recording_command_group(run_id: RunId, pgid: int) -> Callable[[RoutineState], RoutineState]:
    """Note the command's process group on the run in flight, so a reaper can stop it if this runner dies."""

    def record(state: RoutineState) -> RoutineState:
        if state.current_run is None or state.current_run.run_id != run_id:
            return state
        current = state.current_run.model_copy_update(to_update(state.current_run.field_ref().command_pgid, pgid))
        return state.model_copy_update(to_update(state.field_ref().current_run, current))

    return record


def _closing_off(run_id: RunId, last_run: LastRun) -> Callable[[RoutineState], RoutineState]:
    """Close the books on the run as its last run says it ended, unless the state no longer names it as the one in
    flight."""

    def close(state: RoutineState) -> RoutineState:
        if state.current_run is None or state.current_run.run_id != run_id:
            return state
        return _close_books(state, last_run, chat_id=None, finished_at=last_run.finished_at)

    return close


def _close_books(state: RoutineState, last_run: LastRun, chat_id: str | None, finished_at: datetime) -> RoutineState:
    """The state after a run: no run in flight, the last run recorded, the chat kept, and the streak counted; a
    paused run counts toward no streak and is kept for the next run to take over."""
    updates = [
        to_update(state.field_ref().current_run, None),
        to_update(state.field_ref().last_run, last_run),
    ]
    match last_run.outcome:
        case RunOutcome.SUCCEEDED:
            updates.append(to_update(state.field_ref().consecutive_failures, NonNegativeInt(0)))
            updates.append(to_update(state.field_ref().last_succeeded_at, finished_at))
            updates.append(to_update(state.field_ref().last_success_started_at, last_run.started_at))
        case RunOutcome.PAUSED:
            updates.append(to_update(state.field_ref().paused_run, _paused_run_of(state.current_run, last_run.run_id)))
        case RunOutcome.FAILED | RunOutcome.TIMED_OUT | RunOutcome.INTERRUPTED:
            updates.append(
                to_update(state.field_ref().consecutive_failures, NonNegativeInt(int(state.consecutive_failures) + 1))
            )
            # A new streak: a recovery the feed never took is moot now, and this streak is told at its threshold.
            # A streak already going keeps whether it has been told.
            if int(state.consecutive_failures) == 0:
                updates.append(to_update(state.field_ref().is_failure_notified, False))
        case _ as unreachable:
            assert_never(unreachable)
    if chat_id is not None:
        updates.append(to_update(state.field_ref().chat_id, chat_id))
    return state.model_copy_update(*updates)


def _paused_run_of(current: CurrentRun | None, run_id: RunId) -> PausedRun:
    """What a paused run leaves for the next run to take over: the run it took over itself, unchanged, while it had
    not started its work (no command begun, no turn waited on); else itself, waiting on its own turn or the one it
    took over."""
    if current is None:
        return PausedRun(run_id=run_id)
    taken_over = current.resumes
    if taken_over is not None and current.wake is None and not current.command_pgid:
        return taken_over
    wake = current.wake if current.wake is not None or taken_over is None else taken_over.wake
    return PausedRun(run_id=run_id, wake=wake)


def _recording_wake(run_id: RunId, waited_on: WakeInFlight) -> Callable[[RoutineState], RoutineState]:
    """Note the chat's turn the run in flight waits on, so a pause can hand it to the next run; once the run has
    waited on a turn of the chat whose turn the paused run it took over left, that turn is no longer its to take."""

    def record(state: RoutineState) -> RoutineState:
        if state.current_run is None or state.current_run.run_id != run_id:
            return state
        current = state.current_run.model_copy_update(to_update(state.current_run.field_ref().wake, waited_on))
        resumes = current.resumes
        if resumes is not None and resumes.wake is not None and resumes.wake.routine_id == waited_on.routine_id:
            consumed = resumes.model_copy_update(to_update(resumes.field_ref().wake, None))
            current = current.model_copy_update(to_update(current.field_ref().resumes, consumed))
        return state.model_copy_update(to_update(state.field_ref().current_run, current))

    return record


def _paused_execution() -> _Execution:
    return _Execution(outcome=RunOutcome.PAUSED, exit_code=None, summary=PAUSED_SUMMARY, chat_id=None, warnings=())


def _signal_and_wait_gone(current: CurrentRun, signal_number: signal.Signals) -> bool:
    """Send the signal to the run's runner and wait up to the grace for it to be gone; whether it is."""
    try:
        os.kill(current.pid, signal_number)
    except ProcessLookupError:
        return True
    except OSError as e:
        logger.warning("Could not send {} to the runner {}: {}", signal_number.name, current.pid, e)
        return False
    sleeper = threading.Event()
    for _ in range(int(PAUSE_STOP_GRACE_SECONDS / _GROUP_DRAIN_POLL_SECONDS)):
        if not is_run_process_alive(current):
            return True
        sleeper.wait(_GROUP_DRAIN_POLL_SECONDS)
    return not is_run_process_alive(current)


def _mark_current_run_blocked(state: RoutineState) -> RoutineState:
    if state.current_run is None:
        return state
    blocked = state.current_run.model_copy_update(to_update(state.current_run.field_ref().is_blocked, True))
    return state.model_copy_update(to_update(state.field_ref().current_run, blocked))


def _command_outcome(exit_code: int, result: RunResult) -> RunOutcome:
    """Exit 0 is a success unless the result reports the work FAILED; otherwise the failure kind the result
    names (a wake's TIMED_OUT), else FAILED. Only the runner pauses a run, so a result naming PAUSED is a failure
    like any other."""
    if exit_code == 0:
        return RunOutcome.FAILED if result.outcome is RunOutcome.FAILED else RunOutcome.SUCCEEDED
    match result.outcome:
        case RunOutcome.TIMED_OUT | RunOutcome.INTERRUPTED:
            return result.outcome
        case None | RunOutcome.SUCCEEDED | RunOutcome.FAILED | RunOutcome.PAUSED:
            return RunOutcome.FAILED
        case _ as unreachable:
            assert_never(unreachable)


def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Ask the process group to stop, then kill what is left, each drained for a bounded time; a member that
    outlives the kill is logged, not waited for.

    The direct child is reaped here; its descendants are reaped by whoever inherits them, so the group is
    polled for every member to be gone (a run is closed only once nothing of it still runs).
    """
    if _signal_group_and_drain(process.pid, signal.SIGTERM, process):
        return
    if not _signal_group_and_drain(process.pid, signal.SIGKILL, process):
        logger.warning("The process group {} of the timed-out run is still alive after SIGKILL", process.pid)


def _kill_process_group(pgid: int) -> None:
    """Stop a command's process group whose runner is gone, as the timeout does, with nobody to reap its leader."""
    if not _is_process_group_alive(pgid):
        return
    logger.warning("Stopping the process group {} a dead runner left behind", pgid)
    if _signal_group_and_drain(pgid, signal.SIGTERM, None):
        return
    if not _signal_group_and_drain(pgid, signal.SIGKILL, None):
        logger.warning("The process group {} a dead runner left behind is still alive after SIGKILL", pgid)


def _signal_group_and_drain(pgid: int, signal_number: signal.Signals, process: subprocess.Popen[bytes] | None) -> bool:
    """Send the signal to the group and wait up to the grace for it to empty; whether it did. The leader is
    reaped through its handle when this process is its parent."""
    try:
        os.killpg(pgid, signal_number)
    except ProcessLookupError:
        return True
    except OSError as e:
        logger.warning("Could not send {} to the process group {}: {}", signal_number.name, pgid, e)
        return False
    if process is not None:
        try:
            process.wait(timeout=TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            return False
    sleeper = threading.Event()
    for _ in range(int(TERMINATE_GRACE_SECONDS / _GROUP_DRAIN_POLL_SECONDS)):
        if not _is_process_group_alive(pgid):
            return True
        sleeper.wait(_GROUP_DRAIN_POLL_SECONDS)
    return not _is_process_group_alive(pgid)


def _is_process_group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
