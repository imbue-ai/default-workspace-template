"""Tests for where the owners answer, and for reading their facts against the documents the chat app's and the Screen
service's own response models write, so a field either renames is caught here rather than on a live workspace."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from imbue.chat.models import AgentListItem, AgentListResponse
from imbue.chat.primitives import AgentKind as ChatAppAgentKind
from imbue.chat.primitives import ChatId
from screen.api_models import ControlDocument

from oom_priority import owners
from oom_priority.owners import (
    AgentFacts,
    AgentKind,
    OwnerUnreadableError,
    ScreenControl,
)

_CHAT_URL = "http://chat.test"
_SCREEN_URL = "http://screen.test"


def _answering(url: str, document: Any) -> owners.FetchJson:
    def fetch(asked: str, timeout_seconds: float) -> Any:
        assert asked == url
        return document

    return fetch


def test_the_chat_apps_agent_listing_reads_as_each_agents_facts() -> None:
    listing = AgentListResponse(
        agents=[
            AgentListItem(
                id="agent-new",
                name="trip",
                state="WAITING",
                chat_id=ChatId("agent-first"),
                is_busy=True,
                background_tasks=(),
                kind=ChatAppAgentKind.CHAT,
                title="Trip plan",
                is_archived=False,
                is_main_chat=False,
                last_engaged_at=1_790_000_000.5,
            ),
            AgentListItem(
                id="agent-services",
                name="services",
                state="RUNNING",
                chat_id=ChatId("agent-services"),
                is_busy=False,
                background_tasks=(),
                kind=ChatAppAgentKind.PRIMARY,
                title="services",
                is_archived=True,
                is_main_chat=False,
                last_engaged_at=None,
            ),
        ]
    ).model_dump(mode="json")

    agents = owners.read_agents(
        _CHAT_URL, _answering(f"{_CHAT_URL}{owners.AGENTS_ROUTE}", listing)
    )

    assert agents == [
        AgentFacts(
            agent_id="agent-new",
            name="trip",
            state="WAITING",
            chat_id="agent-first",
            kind=AgentKind.CHAT,
            title="Trip plan",
            is_busy=True,
            is_archived=False,
            is_main_chat=False,
            last_engaged_at=datetime.fromtimestamp(1_790_000_000.5, timezone.utc),
        ),
        AgentFacts(
            agent_id="agent-services",
            name="services",
            state="RUNNING",
            chat_id="agent-services",
            kind=AgentKind.PRIMARY,
            title="services",
            is_busy=False,
            is_archived=True,
            is_main_chat=False,
            last_engaged_at=None,
        ),
    ]
    # Every kind the chat app can say is one this package reads.
    assert {kind.value for kind in ChatAppAgentKind} == {
        kind.value for kind in AgentKind
    }


@pytest.mark.parametrize(
    "document",
    [
        # An older chat app, whose listing has no kind or engagement yet.
        {
            "agents": [
                {
                    "id": "agent-a",
                    "name": "a",
                    "state": "WAITING",
                    "chat_id": "agent-a",
                    "is_busy": False,
                }
            ]
        },
        {"detail": "The agent list has not been read yet"},
        [],
    ],
)
def test_a_listing_that_is_not_the_chat_apps_is_unreadable_rather_than_empty(
    document: Any,
) -> None:
    with pytest.raises(OwnerUnreadableError):
        owners.read_agents(
            _CHAT_URL, _answering(f"{_CHAT_URL}{owners.AGENTS_ROUTE}", document)
        )


def test_an_unregistered_or_unreachable_chat_app_is_unreadable() -> None:
    def refuse(url: str, timeout_seconds: float) -> Any:
        raise ConnectionRefusedError(61, "Connection refused")

    with pytest.raises(OwnerUnreadableError, match="not registered"):
        owners.read_agents(None)
    with pytest.raises(OwnerUnreadableError, match="Connection refused"):
        owners.read_agents(_CHAT_URL, refuse)


def test_the_screens_lease_reads_as_who_drives_it() -> None:
    control = ControlDocument(
        controller="agent",
        human_pinned=False,
        human_session_id=None,
        human_name=None,
        agent_id="agent-researcher",
        agent_name="researcher",
        waiting=[],
        idle_seconds=4,
        idle_release_seconds=56,
    ).model_dump(mode="json")
    url = f"{_SCREEN_URL}{owners.SCREEN_STATE_ROUTE}"

    assert owners.read_screen_control(
        _SCREEN_URL, _answering(url, {"control": control})
    ) == ScreenControl("agent", "researcher")
    with pytest.raises(OwnerUnreadableError):
        owners.read_screen_control(
            _SCREEN_URL, _answering(url, {"lifecycle": "running"})
        )


def test_the_screen_comes_from_the_registry_under_the_repo_root_unless_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    registry = tmp_path / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True)
    registry.write_text(
        '[[apps]]\nname = "screen"\nprogram = "screen"\nurl = "http://127.0.0.1:8091"\n'
    )

    assert (
        owners.resolve_screen_service_url(tmp_path, {}),
        owners.resolve_shell_url({}),
    ) == ("http://127.0.0.1:8091", "http://127.0.0.1:8000")
    overrides = {
        "MINDS_SCREEN_SERVICE_URL": "http://screen.test/",
        "MINDS_WORKSPACE_SERVER_URL": "http://shell.test/",
    }
    assert (
        owners.resolve_screen_service_url(tmp_path, overrides),
        owners.resolve_shell_url(overrides),
    ) == ("http://screen.test", "http://shell.test")
