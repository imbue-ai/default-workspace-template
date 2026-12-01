"""Tests for the stop rule and for stopping each kind through its owner: one stand-in HTTP server answers as the
chat app, the shell and the Screen service do, found the way a live stop finds them (the app registry under the
repo root and the env overrides); a worker's stop is a real subprocess, and an agent's language servers a real
process."""

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from oom_priority import owners as owner_facts
from oom_priority import stopping
from oom_priority.processes import Process, ProcessRole
from oom_priority.stopping import StopKind, StopNeedsForceError, StopRefusedError
from oom_priority.testing import (
    FakeStopRoutes,
    chat_app_agent,
    fake_stop_routes,
    screen_state,
)

# Each path the stand-in refuses, with the status and reason it answers.
_REFUSALS = {
    "/api/chats/switching/stop": (409, {"detail": "This chat is switching to codex"}),
    "/api/apps/style-guide/quit": (409, {"detail": "Style guide is being updated"}),
    "/api/apps/archive/quit": (500, {"detail": "the shell failed"}),
    "/browsers/browser-2/stop": (500, {"detail": "Chromium did not exit"}),
}


def _write_registry(repo_root: Path, owners_url: str | None) -> None:
    """A registry with the chat app and the Screen at ``owners_url`` (none when it is None), a program two apps
    share, a built-in app, and a critical app."""
    registry = repo_root / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True, exist_ok=True)
    owners = (
        f'[[apps]]\nname = "chat"\nprogram = "chat"\ncritical = true\nurl = "{owners_url}/"\n\n'
        f'[[apps]]\nname = "screen"\nprogram = "screen"\nurl = "{owners_url}"\n\n'
        if owners_url is not None
        else ""
    )
    registry.write_text(
        owners
        + '[[apps]]\nname = "notes"\ndisplay_name = "Notes"\nprogram = "notes-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "archive"\nprogram = "notes-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "files"\nprogram = "files"\npriority = "files"\n\n'
        '[[apps]]\nname = "style-guide"\ndisplay_name = "Style guide"\nprogram = "style-guide"\n'
    )


_IDLE_AGENTS = {
    "agents": [
        chat_app_agent(agent_id) for agent_id in ("chat-1", "switching", "odd/id?")
    ]
}


@pytest.fixture
def owners(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeStopRoutes]:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.delenv("MINDS_SCREEN_SERVICE_URL", raising=False)
    documents = {
        owner_facts.AGENTS_ROUTE: _IDLE_AGENTS,
        owner_facts.SCREEN_STATE_ROUTE: screen_state(),
    }
    with fake_stop_routes(_REFUSALS, documents) as routes:
        monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", routes.url)
        _write_registry(tmp_path, routes.url)
        yield routes


def test_each_kind_is_stopped_through_its_own_owner(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    stopping.stop(StopKind.CHAT, "chat-1", tmp_path)
    stopping.stop(StopKind.APP, "files", tmp_path)
    stopping.stop(StopKind.BROWSER, "browser-1", tmp_path)
    # A name is one path segment however it is spelled.
    stopping.stop(StopKind.CHAT, "odd/id?", tmp_path)

    assert owners.asked == [
        "/api/chats/chat-1/stop",
        "/api/apps/files/quit",
        "/browsers/browser-1/stop",
        "/api/chats/odd%2Fid%3F/stop",
    ]


def test_an_owners_refusal_is_relayed_with_its_reason_and_a_server_error_as_bad_gateway(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    refusals = []
    for kind, target in (
        (StopKind.CHAT, "switching"),
        (StopKind.APP, "style-guide"),
        (StopKind.BROWSER, "browser-2"),
    ):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(kind, target, tmp_path)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (409, "This chat is switching to codex"),
        (409, "Style guide is being updated"),
        (502, "Chromium did not exit"),
    ]


def test_a_program_two_apps_share_quits_both_and_says_which_quit_when_one_will_not(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop(StopKind.APP, "notes-app", tmp_path)

    # Each app by its name, not its program: quitting closes its windows, which would otherwise start it again.
    assert owners.asked == ["/api/apps/notes/quit", "/api/apps/archive/quit"]
    assert (refused.value.status, refused.value.detail) == (
        502,
        "the shell failed (Notes already quit)",
    )


def test_a_program_no_app_may_be_quit_on_is_refused_before_the_shell_is_asked(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    refusals = []
    for program in ("chat", "no-such-program"):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(StopKind.APP, program, tmp_path)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (403, "chat cannot be quit to free memory"),
        (404, "No app runs as no-such-program"),
    ]
    assert owners.asked == []


def test_a_busy_chat_or_worker_stops_only_when_forced_and_the_main_chat_and_services_agent_never(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    owners.documents[owner_facts.AGENTS_ROUTE] = {
        "agents": [
            # A chat that handed off: its earlier agent is stopped, its live one mid-turn.
            chat_app_agent("agent-old", state="STOPPED", chat_id="busy-chat"),
            chat_app_agent("agent-new", chat_id="busy-chat", is_busy=True),
            chat_app_agent(
                "agent-worker", name="fix-login", kind="worker", is_busy=True
            ),
            chat_app_agent("main", is_main_chat=True),
            chat_app_agent("agent-services", name="services", kind="primary"),
        ]
    }

    refusals = []
    for kind, target in (
        (StopKind.CHAT, "busy-chat"),
        (StopKind.WORKER, "fix-login"),
        (StopKind.CHAT, "main"),
        (StopKind.WORKER, "services"),
    ):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(kind, target, tmp_path)
        refusals.append(
            (type(refused.value), refused.value.status, refused.value.detail)
        )
    with pytest.raises(StopRefusedError) as main_forced:
        stopping.stop(StopKind.CHAT, "main", tmp_path, is_forced=True)
    stopping.stop(StopKind.CHAT, "busy-chat", tmp_path, is_forced=True)

    in_use = "In use: mid-turn or waiting on a background task: stopping it interrupts that work"
    assert refusals == [
        (StopNeedsForceError, 409, in_use),
        (StopNeedsForceError, 409, in_use),
        (
            StopRefusedError,
            403,
            "Cannot be stopped: the main chat: the chat app starts it again as soon as it stops",
        ),
        (
            StopRefusedError,
            403,
            "Cannot be stopped: the workspace's own services agent",
        ),
    ]
    assert main_forced.value.status == 403
    assert owners.asked == ["/api/chats/busy-chat/stop"]


def test_while_an_agent_drives_the_screen_it_and_its_browser_stop_only_when_forced(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    # Nobody driving: the Screen quits like any app, through the shell.
    stopping.stop(StopKind.APP, "screen", tmp_path)
    owners.documents[owner_facts.SCREEN_STATE_ROUTE] = screen_state(
        "agent", "researcher"
    )

    for kind, target in ((StopKind.APP, "screen"), (StopKind.BROWSER, "browser-1")):
        with pytest.raises(StopNeedsForceError) as refused:
            stopping.stop(kind, target, tmp_path)
        assert refused.value.detail == "In use: agent researcher is using the Screen"
    stopping.stop(StopKind.BROWSER, "browser-1", tmp_path, is_forced=True)

    assert owners.asked == ["/api/apps/screen/quit", "/browsers/browser-1/stop"]


def test_an_owner_that_cannot_be_read_leaves_its_stop_needing_force(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    del owners.documents[owner_facts.AGENTS_ROUTE]
    del owners.documents[owner_facts.SCREEN_STATE_ROUTE]

    details = []
    for kind, target in ((StopKind.CHAT, "chat-1"), (StopKind.BROWSER, "browser-1")):
        with pytest.raises(StopNeedsForceError) as refused:
            stopping.stop(kind, target, tmp_path)
        details.append(refused.value.detail)

    assert details == [
        "In use: the chat app could not be read, so whether it is mid-turn is unknown",
        "In use: the Screen could not be read, so whether an agent is using it is unknown",
    ]
    assert owners.asked == []


def test_an_unreachable_owner_or_an_unregistered_chat_app_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:1")
    _write_registry(tmp_path, None)

    with pytest.raises(StopRefusedError) as unreachable:
        stopping.stop(StopKind.APP, "files", tmp_path)
    with pytest.raises(StopRefusedError) as no_chat_app:
        stopping.stop(StopKind.CHAT, "chat-1", tmp_path, is_forced=True)

    assert unreachable.value.status == 502
    assert unreachable.value.detail.startswith("Could not reach the workspace")
    assert no_chat_app.value.status == 503


def _fake_worker_stop(tmp_path: Path, exit_code: int) -> list[str]:
    """A stand-in for ``create_worker.py stop --name``: records the name it was given and the directory it ran
    in, says why when it fails, and exits ``exit_code``."""
    script = tmp_path / "create_worker.py"
    script.write_text(
        "import os, sys\n"
        f"open({str(tmp_path / 'asked')!r}, 'a').write(sys.argv[-1] + ' ' + os.getcwd() + '\\n')\n"
        f"if {exit_code}:\n"
        "    print('create_worker: no agent named ' + sys.argv[-1], file=sys.stderr)\n"
        f"sys.exit({exit_code})\n"
    )
    return [sys.executable, str(script), "stop", "--name"]


def test_a_worker_is_stopped_by_create_worker_from_the_repo_root(
    tmp_path: Path,
) -> None:
    stopping.stop_worker("fix-tests", tmp_path, _fake_worker_stop(tmp_path, 0))

    assert (tmp_path / "asked").read_text() == f"fix-tests {tmp_path}\n"


def test_a_worker_stop_that_fails_is_refused_with_what_create_worker_said(
    tmp_path: Path,
) -> None:
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_worker("gone", tmp_path, _fake_worker_stop(tmp_path, 1))

    assert (refused.value.status, refused.value.detail) == (
        502,
        "Could not stop the worker gone: create_worker: no agent named gone",
    )


def test_an_agents_language_servers_are_told_to_stop_and_an_agent_without_any_is_refused() -> (
    None
):
    # A real process to signal, under a made-up chat whose pid exists only in the walk.
    server = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal; signal.pause()  # fake pyright-langserver",
        ]
    )
    try:
        procs = {
            99901: Process(
                99901,
                1,
                0,
                ["claude", "--settings", "/home/user/.mngr/agents/agent-abc/x"],
            ),
            server.pid: Process(
                server.pid, 99901, 0, ["node", "pyright-langserver", "--stdio"]
            ),
        }

        stopped = stopping.stop_agent_role(
            "agent-abc", ProcessRole.LANGUAGE_SERVER, procs, {}
        )

        assert stopped == 1
        assert server.wait(timeout=10) == -15
    finally:
        if server.poll() is None:
            server.kill()
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_agent_role("agent-abc", ProcessRole.CHECK, procs, {})
    assert (refused.value.status, refused.value.detail) == (
        404,
        "That agent has no checks running",
    )


def test_language_servers_stop_as_asked_and_a_test_run_only_when_forced(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    assert (
        stopping.verdict_for(StopKind.LANGUAGE_SERVERS, "agent-abc", tmp_path)
        == stopping.STOPPABLE
    )
    with pytest.raises(StopNeedsForceError) as refused:
        stopping.stop(StopKind.CHECKS, "agent-abc", tmp_path)
    assert refused.value.detail == (
        "In use: a test run or code check in progress: the agent that started it sees it fail"
    )


def test_the_screen_comes_from_the_registry_under_the_repo_root_unless_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    _write_registry(tmp_path, "http://127.0.0.1:8091")

    assert (
        owner_facts.resolve_screen_service_url(tmp_path, {}),
        owner_facts.resolve_shell_url({}),
    ) == ("http://127.0.0.1:8091", "http://127.0.0.1:8000")
    overrides = {
        "MINDS_SCREEN_SERVICE_URL": "http://screen.test/",
        "MINDS_WORKSPACE_SERVER_URL": "http://shell.test/",
    }
    assert (
        owner_facts.resolve_screen_service_url(tmp_path, overrides),
        owner_facts.resolve_shell_url(overrides),
    ) == ("http://screen.test", "http://shell.test")
