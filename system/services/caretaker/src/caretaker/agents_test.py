import os
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest

from caretaker.agents import ListedAgent
from caretaker.agents import read_agent_listing
from caretaker.testing import mngr_agent
from caretaker.testing import stand_in_mngr
from chat_background_tasks.markers import BackgroundTask
from chat_background_tasks.markers import MARKER_ROOT_ENV
from chat_background_tasks.markers import TaskSource
from chat_background_tasks.markers import write_marker
from imbue.imbue_common.primitives import NonEmptyStr
from oom_priority.app_registry import ENV_APPS_FILE
from oom_priority.owners import AGENTS_ROUTE
from oom_priority.testing import chat_app_agent
from routines.mock_http_server_test import FakeHttpServer


def test_the_chat_apps_listing_says_who_is_at_work(
    tmp_path: Path, http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    environ = stand_in_mngr(tmp_path / "bin", None)
    registry = tmp_path / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True)
    registry.write_text(f'[[apps]]\nname = "chat"\nurl = "{http_server.url}"\n')
    http_server.answer(
        "GET",
        AGENTS_ROUTE,
        (
            200,
            {
                "agents": [
                    chat_app_agent("agent-trip", name="trip", state="WAITING", is_busy=True),
                    chat_app_agent("agent-w1", name="crystallize-news", state="STOPPED", is_archived=True),
                ]
            },
        ),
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
            mngr_agent("agent-trip", "trip", "RUNNING", {}),
            mngr_agent("agent-inbox", "inbox", "RUNNING_BACKGROUND", {}),
            mngr_agent("agent-foreign", "foreign", "RUNNING_UNKNOWN_AGENT_TYPE", {}),
            # mngr could not observe it, so nothing says it is idle.
            mngr_agent("agent-unseen", "unseen", "UNKNOWN", {}),
            # A later agent of a chat whose run_in_background task is still going.
            mngr_agent("agent-later", "digest", "WAITING", {"chat_id": "agent-digest"}),
            mngr_agent("agent-w1", "crystallize-news", "STOPPED", {"archived_at": "2026-12-10T03:00:00+00:00"}),
            mngr_agent("agent-w2", "update-news", "STOPPED", {"archived_at": ""}),
        ],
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

    # No chat app is registered, which is why mngr was asked.
    assert listing.chat_app_problem is not None
    assert {agent.name: (agent.is_busy, agent.is_archived) for agent in listing.agents or ()} == {
        "trip": (True, False),
        "inbox": (True, False),
        "foreign": (True, False),
        "unseen": (True, False),
        "digest": (True, False),
        "crystallize-news": (False, True),
        "update-news": (False, False),
    }


def test_with_neither_the_chat_app_nor_mngr_nobody_is_known(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    listing = read_agent_listing(tmp_path, stand_in_mngr(tmp_path / "bin", None))

    assert listing.agents is None
    assert listing.chat_app_problem is not None
