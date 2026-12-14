"""Tonight's update, as the nightly check reads it.

The Caretaker and the workspace's update never work at the same time. The update's window opens with quiet hours,
when the check runs too, so the check first reads the update the way Imbue Studio does (``read_update_state``, the
read behind the shell's update routes) and waits while one is under way or about to start. What went wrong with an
update (a window that closed without one starting, a start that made no chat, a run that stalled, failed or waits
on the user, the dispatcher missing or the release channel unreadable) comes back as findings, which wake the
Caretaker like any other problem.
"""

import os
import time
from collections.abc import Callable
from collections.abc import Mapping
from datetime import datetime
from datetime import timedelta
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from caretaker.errors import UpdateNotWantedError
from caretaker.findings import Finding
from caretaker.state import FindingKind
from caretaker.state import UpdateWait
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from routines.interfaces import ClockInterface
from workspace_update_control.agents import agent_events_path
from workspace_update_control.agents import read_observed_agents
from workspace_update_control.channel import fetch_channel_file
from workspace_update_control.control import read_last_start
from workspace_update_control.control import start_update
from workspace_update_control.dispatcher import AgentEnvironment
from workspace_update_control.dispatcher import ScheduleAction
from workspace_update_control.dispatcher import busy_agents
from workspace_update_control.dispatcher import current_window
from workspace_update_control.dispatcher import decide_schedule_action
from workspace_update_control.dispatcher import epoch_or_none
from workspace_update_control.dispatcher import is_cron_available
from workspace_update_control.dispatcher import read_json_object
from workspace_update_control.dispatcher import schedule_window
from workspace_update_control.installed_version import read_installed_ref
from workspace_update_control.protocol import DISPATCHER_CRON_NAME
from workspace_update_control.protocol import OUTCOME_STARTING
from workspace_update_control.protocol import SCHEDULE_FILE_PATH
from workspace_update_control.protocol import SKIP_UPDATE_IN_FLIGHT
from workspace_update_control.settings import read_update_settings
from workspace_update_control.state import UpdateActivity
from workspace_update_control.state import UpdateState
from workspace_update_control.state import UpdateVerdict
from workspace_update_control.state import read_update_state

# How often the check reads the update again while it waits.
UPDATE_POLL_SECONDS: Final[float] = 60.0
# The dispatcher starts an armed update within a minute or two of its window opening; one that has not started by
# then is not going to.
DISPATCH_GRACE: Final[timedelta] = timedelta(minutes=15)
# The longest the check waits on a running update before it goes on without it, leaving passes for another night.
LONGEST_UPDATE_WAIT: Final[timedelta] = timedelta(hours=6)
# A release channel the workspace has not read for this long is a problem; one failed read is not.
_CHANNEL_UNREAD_FOR: Final[timedelta] = timedelta(days=1)

_UNDER_WAY_ACTIVITIES: Final[frozenset[UpdateActivity]] = frozenset(
    (UpdateActivity.STARTING, UpdateActivity.RUNNING, UpdateActivity.APPLYING, UpdateActivity.FINISHING)
)
_UNFINISHED_VERDICTS: Final[frozenset[UpdateVerdict]] = frozenset(
    (UpdateVerdict.STUCK, UpdateVerdict.REFUSED, UpdateVerdict.NEEDS_RECREATION, UpdateVerdict.NEEDS_DECISION)
)
_RUN_KEY: Final[str] = "update:run"
_START_KEY: Final[str] = "update:start"
_SCHEDULE_KEY: Final[str] = "update:schedule"
_DISPATCHER_KEY: Final[str] = "update:dispatcher"
_CHANNEL_KEY: Final[str] = "update:channel"


class UpdateStanding(UpperCaseStrEnum):
    """Where the workspace's update stands for the check."""

    # No update is running or about to start.
    NONE = auto()
    # An armed update's window is open and the dispatcher has yet to start it.
    DUE = auto()
    # An update is running.
    UNDER_WAY = auto()
    # An update's chat is alive and waiting on the user.
    WAITING_ON_USER = auto()


# What the check waits out, and what keeps harden passes from starting.
_WAITED_OUT: Final[frozenset[UpdateStanding]] = frozenset((UpdateStanding.DUE, UpdateStanding.UNDER_WAY))
_HOLDING_PASSES: Final[frozenset[UpdateStanding]] = frozenset(
    (UpdateStanding.UNDER_WAY, UpdateStanding.WAITING_ON_USER)
)


class UpdateReading(FrozenModel):
    """One read of the workspace's update."""

    standing: UpdateStanding = Field(description="Where the update stands")
    target_ref: str = Field(
        description="The version the due update, else the running or last run, aims at; '' when there is none"
    )
    chat_id: str = Field(
        description="The running or last run's chat; '' when there is none, it is gone, or the update is due"
    )
    run_started_at: float | None = Field(
        description="When the running or last run started, which tells it from the other runs of the Updates chat; "
        "None when there is none, its start is not recorded yet, or the update is due"
    )
    problems: tuple[Finding, ...] = Field(description="What is wrong with the update, as findings")

    @property
    def is_holding_passes(self) -> bool:
        """Whether no harden pass may start: an update is running or waits on the user."""
        return self.standing in _HOLDING_PASSES


class UpdateNight(FrozenModel):
    """What the check found of the night's update once it stopped waiting on it."""

    reading: UpdateReading = Field(description="The update as the last read found it")
    problems: tuple[Finding, ...] = Field(
        description="What is wrong with the update: the read's problems, and an update that never started or "
        "ran longer than the check waits"
    )
    waited_seconds: float = Field(description="How long the check waited on the update")
    harden_until: datetime | None = Field(
        description="When the check waited, the end of the night's quiet hours moved later by as long as it "
        "waited: passes may start until then. None when it did not wait, or the check began outside quiet hours"
    )

    @property
    def is_holding_passes(self) -> bool:
        return self.reading.is_holding_passes


NO_UPDATE: Final[UpdateNight] = UpdateNight(
    reading=UpdateReading(standing=UpdateStanding.NONE, target_ref="", chat_id="", run_started_at=None, problems=()),
    problems=(),
    waited_seconds=0.0,
    harden_until=None,
)


def _problem(key: str, fingerprint: str, summary: str) -> Finding:
    return Finding(
        key=NonEmptyStr(key), kind=FindingKind.UPDATE, summary=NonEmptyStr(summary), fingerprint=fingerprint
    )


def _version_text(target_ref: str) -> str:
    return target_ref or "a new version"


def _started_text(started_at: float | None) -> str:
    """A run's start as its problems' fingerprints name the run."""
    return f"{started_at:.0f}" if started_at is not None else "unknown"


@pure
def _run_problem(update: UpdateState) -> Finding | None:
    """The run that waits on the user, stalled, or ended without updating, until the user dismisses its outcome."""
    run = update.run
    if run is None:
        return None
    started = _started_text(run.started_at)
    version = _version_text(run.target_ref)
    chat = f" (chat {run.chat_id})" if run.chat_id else ""
    if update.activity is UpdateActivity.WAITING:
        held = f": {run.hold_detail}" if run.hold_detail else ""
        return _problem(
            _RUN_KEY,
            f"WAITING:{started}",
            f"The update to {version} is waiting on the user in its chat{chat}{held}",
        )
    if update.activity is UpdateActivity.STALLED:
        whose = "its chat is gone" if run.is_chat_gone else "its chat stopped and nothing restarts it"
        return _problem(
            _RUN_KEY, f"STALLED:{started}", f"The update to {version} stopped before it finished: {whose}{chat}"
        )
    if run.verdict in _UNFINISHED_VERDICTS:
        assert run.verdict is not None
        detail = f": {run.verdict_detail}" if run.verdict_detail else ""
        return _problem(
            _RUN_KEY,
            f"{run.verdict.value}:{started}",
            f"The update to {version} ended {run.verdict.value} without updating the workspace{detail}{chat}",
        )
    return None


@pure
def _start_problem(update: UpdateState) -> Finding | None:
    """The last start that made no chat, until the user dismisses it or an update starts."""
    failure = update.start_failure
    if failure is None:
        return None
    detail = f": {failure.detail}" if failure.detail else ""
    return _problem(
        _START_KEY,
        f"{failure.code.value}:{failure.attempt_id}",
        f"An update was started but its chat was never made ({failure.code.value}){detail}",
    )


@pure
def _held_back_reason(schedule: Mapping[str, object]) -> str:
    """Why the dispatcher is holding the armed update back in its open window; '' when it is not. Another update
    in flight is not a hold-back: that run's end lets the next tick start or retire the schedule."""
    pending = schedule.get("pending_skip_reason")
    return pending if isinstance(pending, str) and pending != SKIP_UPDATE_IN_FLIGHT else ""


@pure
def _schedule_problem(update: UpdateState, schedule: Mapping[str, object] | None) -> Finding | None:
    """The armed update the dispatcher is holding back in its window, or that did not start in its last one. A
    window lost to another update in flight is none: that run's own problem says why."""
    if schedule is None or update.activity in _UNDER_WAY_ACTIVITIES:
        return None
    pending = _held_back_reason(schedule)
    reason = pending or schedule.get("last_skip_reason")
    if not isinstance(reason, str) or not reason or reason == SKIP_UPDATE_IN_FLIGHT:
        return None
    version = _version_text(update.schedule.target_ref if update.schedule is not None else "")
    when = "is being held back in its window" if reason == pending else "did not start in its last window"
    return _problem(_SCHEDULE_KEY, reason, f"The scheduled update to {version} {when}: {reason}")


@pure
def _channel_problem(channel_version: Mapping[str, object] | None, now: float) -> Finding | None:
    """The release channel, once no read of it has succeeded for a day."""
    if channel_version is None or not channel_version.get("error"):
        return None
    read_at = epoch_or_none(channel_version.get("read_at"))
    if read_at is not None and now - read_at < _CHANNEL_UNREAD_FOR.total_seconds():
        return None
    return _problem(
        _CHANNEL_KEY,
        "UNREADABLE",
        f"The workspace cannot read which version its release channel is on: {channel_version.get('error')}",
    )


@pure
def _is_due(
    update: UpdateState, schedule: Mapping[str, object] | None, is_inside_quiet_hours: bool, now: float
) -> bool:
    """Whether the dispatcher's next minutes start an update: an armed one inside its window that it has not tried
    yet, or, with nothing armed, one the workspace arms for itself inside quiet hours, which are its window."""
    if schedule is None:
        return update.will_self_arm and is_inside_quiet_hours
    window = schedule_window(schedule)
    if window is None or current_window(now, *window) is None or _held_back_reason(schedule):
        return False
    action = decide_schedule_action(schedule, update.run_record, now, lambda: False)
    return action in (ScheduleAction.DISPATCH, ScheduleAction.WAIT)


@pure
def read_update(
    update: UpdateState,
    schedule: Mapping[str, object] | None,
    is_inside_quiet_hours: bool,
    is_updating_itself: bool,
    is_dispatcher_line_missing: bool,
) -> UpdateReading:
    """Where the update stands and what is wrong with it, from the workspace's update state and its raw schedule
    file (which holds the skip reason of a window still open). The dispatcher and the release channel are a
    problem only in a workspace that updates itself."""
    if update.activity in _UNDER_WAY_ACTIVITIES:
        standing = UpdateStanding.UNDER_WAY
    elif update.activity is UpdateActivity.WAITING:
        standing = UpdateStanding.WAITING_ON_USER
    elif _is_due(update, schedule, is_inside_quiet_hours, update.as_of):
        standing = UpdateStanding.DUE
    else:
        standing = UpdateStanding.NONE
    machinery = (
        (
            _problem(
                _DISPATCHER_KEY,
                "NO_CRON_LINE",
                f"The update dispatcher's cron line ({DISPATCHER_CRON_NAME}) is missing, so no update starts by itself",
            )
            if is_dispatcher_line_missing
            else None,
            _channel_problem(update.channel_version, update.as_of),
        )
        if is_updating_itself
        else ()
    )
    problems = tuple(
        problem
        for problem in (_run_problem(update), _start_problem(update), _schedule_problem(update, schedule), *machinery)
        if problem is not None
    )
    run = update.run
    if standing is UpdateStanding.DUE:
        # The run on record is an earlier one: the due update is the armed one, whose chat is not made yet.
        target_ref = update.schedule.target_ref if update.schedule is not None else ""
        chat_id = ""
        run_started_at: float | None = None
    else:
        target_ref = run.target_ref if run is not None else ""
        chat_id = run.chat_id if run is not None else ""
        run_started_at = run.started_at if run is not None else None
    return UpdateReading(
        standing=standing, target_ref=target_ref, chat_id=chat_id, run_started_at=run_started_at, problems=problems
    )


@pure
def finish_wait(reading: UpdateReading, waited: timedelta, harden_until: datetime | None) -> UpdateNight:
    """The night's update once the check stopped waiting: an update still due never started, and one still
    running ran longer than the check waits. Either replaces what the read found under the same key, which tells
    of an earlier window or of the run before it was overdue."""
    extra: tuple[Finding, ...] = ()
    version = _version_text(reading.target_ref)
    if reading.standing is UpdateStanding.DUE:
        extra = (
            _problem(
                _SCHEDULE_KEY,
                "NOT_STARTED",
                f"An update was due to start, but after the check waited {int(waited.total_seconds() // 60)} "
                "minutes it had not: the update dispatcher may not be running",
            ),
        )
    elif reading.standing is UpdateStanding.UNDER_WAY:
        extra = (
            _problem(
                _RUN_KEY,
                f"STILL_RUNNING:{_started_text(reading.run_started_at)}",
                f"The update to {version} was still running after {int(waited.total_seconds() // 3600)} hours",
            ),
        )
    replaced_keys = {problem.key for problem in extra}
    return UpdateNight(
        reading=reading,
        problems=(*(problem for problem in reading.problems if problem.key not in replaced_keys), *extra),
        waited_seconds=waited.total_seconds(),
        harden_until=harden_until,
    )


@pure
def is_still_worth_waiting(reading: UpdateReading, waited: timedelta, due_for: timedelta) -> bool:
    """Whether the check waits another minute: while the update runs, up to the longest wait, and while it is due,
    up to the dispatcher's grace."""
    if reading.standing is UpdateStanding.UNDER_WAY:
        return waited < LONGEST_UPDATE_WAIT
    if reading.standing is UpdateStanding.DUE:
        return due_for < DISPATCH_GRACE
    return False


@pure
def update_wait_to_go_on_with(recorded: UpdateWait | None, resumes_run_id: str) -> UpdateWait | None:
    """The wait a check goes on with: the one the check it takes over recorded, when it takes one over (the routine
    names that run in ``ROUTINES_RESUMES_RUN_ID``, empty otherwise); None for a check that waits afresh."""
    if recorded is None or not resumes_run_id or recorded.run_id != resumes_run_id:
        return None
    return recorded


def wait_out_update(
    read: Callable[[], UpdateReading],
    clock: ClockInterface,
    quiet_hours_close: datetime | None,
    # When the night's wait began: now, or for a check that takes over one the update's pause stopped, when that
    # check began waiting, so the wait goes on rather than starting over.
    started_at: datetime,
    # Whether this check takes over one the update's pause stopped: the update ran in its wait, so it counts as waited.
    is_continued: bool,
) -> UpdateNight:
    """Read the update, and while it is running or about to start, wait and read again.

    ``quiet_hours_close`` is when the night's quiet hours close, or None when the check began outside them: a check
    that waited moves that close later by as long as it waited, so the update does not take the night's passes.
    """
    due_since: datetime | None = None
    reading = read()
    standing: UpdateStanding | None = None
    is_waited = is_continued
    while reading.standing in _WAITED_OUT:
        now = clock.now()
        due_since = (due_since or now) if reading.standing is UpdateStanding.DUE else None
        if not is_still_worth_waiting(reading, now - started_at, now - due_since if due_since else timedelta(0)):
            break
        if reading.standing is not standing:
            standing = reading.standing
            logger.info(
                "Waiting for the update to {} ({}) before the check goes on",
                _version_text(reading.target_ref),
                standing.value.lower().replace("_", " "),
            )
        clock.pause(UPDATE_POLL_SECONDS)
        is_waited = True
        reading = read()
    waited = clock.now() - started_at
    harden_until = quiet_hours_close + waited if quiet_hours_close is not None and is_waited else None
    return finish_wait(reading, waited, harden_until)


def _observed_agents_reader() -> Callable[[], list[dict[str, str]] | None]:
    events_path = agent_events_path(os.environ)
    return lambda: read_observed_agents(events_path, time.time())


def read_workspace_update(
    repo_root: Path,
    live_cron_dir: str,
    proc_root: str,
    is_inside_quiet_hours: bool,
    is_updating_itself: bool,
    now: datetime,
) -> UpdateReading:
    """The update of the workspace at the working directory, read as the shell's update routes read it, with cron
    reading its lines from ``live_cron_dir`` and processes listed under ``proc_root``. One that cannot be read is
    taken as none, with a warning: the check never stops for it."""
    agent_environment = AgentEnvironment()
    try:
        update = read_update_state(
            now=now.timestamp(),
            proc_root=proc_root,
            live_cron_dir=live_cron_dir,
            agent_environment=agent_environment,
            read_agents=_observed_agents_reader(),
            read_busy_agents=lambda: busy_agents(agent_environment),
            read_installed_ref=lambda: read_installed_ref(str(repo_root)) or "",
        )
    except OSError as e:
        logger.warning("Could not read the workspace's update, so the check does not wait for one: {}", e)
        return NO_UPDATE.reading
    is_dispatcher_line_missing = is_cron_available(live_cron_dir) and not os.path.isfile(
        os.path.join(live_cron_dir, DISPATCHER_CRON_NAME)
    )
    return read_update(
        update,
        read_json_object(SCHEDULE_FILE_PATH),
        is_inside_quiet_hours,
        is_updating_itself,
        is_dispatcher_line_missing,
    )


class StartedUpdate(FrozenModel):
    """What ``caretaker start-update`` answers."""

    outcome: str = Field(description="STARTING when the update's chat is being made, else why it was refused")
    detail: str = Field(description="What the start said")
    attempt: dict[str, object] | None = Field(
        description="The start attempt as recorded once the chat was made or failed to be: its outcome, chat and "
        "detail"
    )


def start_workspace_update(live_cron_dir: str, proc_root: str) -> StartedUpdate:
    """Start the workspace's update now, as Imbue Studio's update button does, and wait while its chat is made: to
    the version the armed schedule names, else the version its release channel is on.

    Raises UpdateNotWantedError in a workspace that neither updates itself nor has an update scheduled: the user
    has not asked for one.
    """
    settings = read_update_settings()
    schedule = read_json_object(SCHEDULE_FILE_PATH)
    if schedule is None and (settings is None or not settings.is_arming_enabled):
        raise UpdateNotWantedError(
            "This workspace neither updates itself nor has an update scheduled, so no update is started for it."
        )
    override_ref = schedule.get("override_ref") if schedule is not None else ""
    answer = start_update(
        ceiling=None,
        override_ref=override_ref if isinstance(override_ref, str) else "",
        is_backup_configured=None,
        now=time.time(),
        live_cron_dir=live_cron_dir,
        proc_root=proc_root,
        agent_environment=AgentEnvironment(),
        read_agents=_observed_agents_reader(),
        # The command waits while the chat is made, so what it prints says how the start went.
        run_in_background=lambda work: work(),
        clock=time.time,
        fetch_channel_file=fetch_channel_file,
    )
    outcome = str(answer.get("outcome") or "")
    return StartedUpdate(
        outcome=outcome,
        detail=str(answer.get("detail") or ""),
        attempt=read_last_start(proc_root) if outcome == OUTCOME_STARTING else None,
    )
