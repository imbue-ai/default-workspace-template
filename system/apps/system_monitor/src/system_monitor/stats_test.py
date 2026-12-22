"""Tests for the snapshot every open window shares."""

from pathlib import Path
from typing import Any

import pytest
from oom_priority import owners
from oom_priority.testing import chat_app_agent

from system_monitor import stats


def test_a_shared_snapshot_is_reused_within_its_age_and_taken_again_after() -> None:
    computed: list[int] = []
    now = [100.0]

    def compute() -> dict[str, Any]:
        computed.append(1)
        return {"n": len(computed)}

    shared = stats.SharedSnapshot(compute, max_age=4.0, clock=lambda: now[0])

    assert shared.get() == {"n": 1}
    now[0] += 3.9
    assert shared.get() == {"n": 1}
    now[0] += 0.2
    assert shared.get() == {"n": 2}
    assert len(computed) == 2


def _write_registry(repo_root: Path, chat_url: str) -> None:
    registry = repo_root / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True)
    registry.write_text(
        f'[[apps]]\nname = "chat"\nprogram = "chat"\ncritical = true\nurl = "{chat_url}"\n'
    )


def test_the_agents_never_stopped_are_the_main_chat_with_its_earlier_agents_the_services_agent_and_a_rooms_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    _write_registry(tmp_path, "http://chat.test")
    listing = {
        "agents": [
            chat_app_agent("agent-main", chat_id="chat-main", is_main_chat=True),
            chat_app_agent("agent-services", kind="primary"),
            chat_app_agent("agent-room", kind="room"),
            chat_app_agent("agent-trip"),
            chat_app_agent("agent-busy", is_busy=True),
        ]
    }

    def fetch_json(url: str, timeout_seconds: float) -> Any:
        assert url == f"http://chat.test{owners.AGENTS_ROUTE}"
        return listing

    # The main chat's agent before a switch, whose background command may still be delivering its report.
    chat_ids = {"agent-main-retired": "chat-main", "agent-trip": "agent-trip"}

    assert stats.never_stopped_agents(tmp_path, chat_ids, fetch_json) == {
        "agent-main",
        "agent-main-retired",
        "agent-services",
        "agent-room",
    }


def test_without_the_chat_app_no_agent_is_taken_for_never_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    _write_registry(tmp_path, "http://chat.test")

    def fetch_json(url: str, timeout_seconds: float) -> Any:
        raise OSError("connection refused")

    assert stats.never_stopped_agents(tmp_path, {}, fetch_json) == frozenset()
