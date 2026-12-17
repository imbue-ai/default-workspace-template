"""The workspace's update as routines see it: whether the run a pause belongs to is still under way."""

import os
import time
from collections.abc import Mapping
from pathlib import Path

from pydantic import Field

from routines.data_types import UpdateRunIdentity
from routines.interfaces import UpdateWatchInterface
from workspace_update_control.agents import agent_events_path
from workspace_update_control.agents import read_observed_agents
from workspace_update_control.dispatcher import is_run_in_flight
from workspace_update_control.dispatcher import read_json_object
from workspace_update_control.dispatcher import run_started_at
from workspace_update_control.protocol import DISPATCHER_CRON_NAME
from workspace_update_control.protocol import LIVE_CRON_DIRECTORY
from workspace_update_control.protocol import RUN_RECORD_PATH


def update_run_identity(run: Mapping[str, object] | None) -> UpdateRunIdentity | None:
    """Which run the record names, or None for a record that names none."""
    if run is None:
        return None
    chat_agent_name = run.get("chat_agent_name")
    started_at = run_started_at(run)
    if not isinstance(chat_agent_name, str) or not chat_agent_name or started_at is None:
        return None
    return UpdateRunIdentity(chat_agent_name=chat_agent_name, started_at=started_at)


class WorkspaceUpdateWatch(UpdateWatchInterface):
    """Reads the update's run record, and the observer's list of agents for whether the run's lead is there, as
    the shell's update routes do."""

    repo_root: Path = Field(frozen=True, description="The workspace checkout the run record is under")
    environ: dict[str, str] = Field(frozen=True, description="The process environment the observer is found by")

    def in_flight_run(self) -> UpdateRunIdentity | None:
        run = self._read_run_record()
        if not self._is_record_in_flight(run):
            return None
        return update_run_identity(run)

    def is_in_flight(self, update_run: UpdateRunIdentity) -> bool:
        run = self._read_run_record()
        return update_run_identity(run) == update_run and self._is_record_in_flight(run)

    def _read_run_record(self) -> dict[str, object] | None:
        return read_json_object(str(self.repo_root / RUN_RECORD_PATH))

    def _is_record_in_flight(self, run: Mapping[str, object] | None) -> bool:
        agents = read_observed_agents(agent_events_path(self.environ), time.time())
        # The update's watchdog brings a stopped lead back while its cron line is there.
        is_watchdog_installed = os.path.isfile(os.path.join(LIVE_CRON_DIRECTORY, DISPATCHER_CRON_NAME))
        return is_run_in_flight(run, agents, is_stopped_lead_revived=is_watchdog_installed)
