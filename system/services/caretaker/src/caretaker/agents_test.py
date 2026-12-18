import os
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from mngr_cli_contract.contract import assert_mngr_argv_valid

from caretaker.agents import ListedAgent
from caretaker.agents import TurnStanding
from caretaker.agents import read_agent_listing
from caretaker.agents import turn_standing_of
from caretaker.testing import mngr_agent
from caretaker.testing import recorded_mngr_argv
from caretaker.testing import serve_chat_app
from caretaker.testing import services_agent
from caretaker.testing import stand_in_mngr
from chat_background_tasks.markers import BackgroundTask
from chat_background_tasks.markers import MARKER_ROOT_ENV
from chat_background_tasks.markers import TaskSource
from chat_background_tasks.markers import write_marker
from imbue.imbue_common.primitives import NonEmptyStr
from oom_priority.app_registry import ENV_APPS_FILE
from oom_priority.testing import chat_app_agent
from routines.mock_http_server_test import FakeHttpServer


def test_the_chat_apps_listing_says_who_is_at_work(
    tmp_path: Path, http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    environ = stand_in_mngr(tmp_path / "bin", [], 1)
    serve_chat_app(
        tmp_path,
        http_server,
        [
            chat_app_agent("agent-trip", name="trip", state="WAITING", is_busy=True),
            chat_app_agent("agent-w1", name="crystallize-news", state="STOPPED", is_archived=True),
        ],
    )

    listing = read_agent_listing(tmp_path, environ)

    assert listing.chat_app_problem is None
    assert listing.agents == (
        ListedAgent(name=NonEmptyStr("trip"), state="WAITING", is_busy=True, is_archived=False),
        ListedAgent(name=NonEmptyStr("crystallize-news"), state="STOPPED", is_archived=True, is_busy=False),
    )


def test_without_the_chat_app_mngr_and_the_markers_say_who_is_at_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    environ = stand_in_mngr(
        tmp_path / "bin",
        [
            services_agent(),
            mngr_agent("agent-trip", "trip", "RUNNING", {}),
            mngr_agent("agent-inbox", "inbox", "RUNNING_BACKGROUND", {}),
            mngr_agent("agent-foreign", "foreign", "RUNNING_UNKNOWN_AGENT_TYPE", {}),
            # mngr could not observe it, so nothing says it is idle.
            mngr_agent("agent-unseen", "unseen", "UNKNOWN", {}),
            # mngr is still creating it.
            mngr_agent("agent-new", "new", "STARTING", {}),
            # A later agent of a chat whose run_in_background task is still going.
            mngr_agent("agent-later", "digest", "WAITING", {"chat_id": "agent-digest"}),
            mngr_agent("agent-w1", "crystallize-news", "STOPPED", {"archived_at": "2026-12-10T03:00:00+00:00"}),
            mngr_agent("agent-w2", "update-news", "STOPPED", {"archived_at": ""}),
        ],
        0,
    )
    write_marker(
        Path(environ[MARKER_ROOT_ENV]),
        "agent-digest",
        BackgroundTask(
            source=TaskSource.RUN_IN_BACKGROUND,
            id="task-1",
            description="Rebuild the digest",
            started_at=datetime.now(tz=timezone.utc).isoformat(),
            pid=os.getpid(),
        ),
    )

    listing = read_agent_listing(tmp_path, environ)

    # The listing it asked for is one the live mngr accepts.
    assert_mngr_argv_valid(recorded_mngr_argv(tmp_path / "bin"))
    # No chat app is registered, which is why mngr was asked.
    assert listing.chat_app_problem is not None
    assert listing.is_complete
    assert {agent.name: (agent.is_busy, agent.is_archived) for agent in listing.agents or ()} == {
        "services": (True, False),
        "trip": (True, False),
        "inbox": (True, False),
        "foreign": (True, False),
        "unseen": (True, False),
        "new": (True, False),
        "digest": (True, False),
        "crystallize-news": (False, True),
        "update-news": (False, False),
    }


def test_with_neither_the_chat_app_nor_mngr_nobody_is_known(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    listing = read_agent_listing(tmp_path, stand_in_mngr(tmp_path / "bin", [], 1))

    assert listing.agents is None
    assert listing.chat_app_problem is not None

    # A listing without the workspace's services agent read another host dir: it says nothing of who is at work,
    # though mngr exited 0.
    elsewhere = stand_in_mngr(tmp_path / "elsewhere", [mngr_agent("agent-inbox", "inbox", "WAITING", {})], 0)
    assert turn_standing_of("inbox", read_agent_listing(tmp_path, elsewhere)) == TurnStanding.UNKNOWN


def test_a_listing_mngr_could_not_finish_says_nothing_of_the_agents_it_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    environ = stand_in_mngr(tmp_path / "bin", [services_agent(), mngr_agent("agent-inbox", "inbox", "WAITING", {})], 1)

    listing = read_agent_listing(tmp_path, environ)

    assert not listing.is_complete
    assert turn_standing_of("inbox", listing) == TurnStanding.NOT_IN_TURN
    assert turn_standing_of("trip", listing) == TurnStanding.UNKNOWN
