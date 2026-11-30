"""Tests for what the Stop buttons do: a chat's code checkers by signal, one of the user's apps by quitting it
through the shell, and a chat or a browser through its owner, as ``oom_priority.stopping`` stops them."""

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from oom_priority.processes import Process
from oom_priority.stopping import StopEndpoints
from oom_priority.testing import FakeStopRoutes, fake_stop_routes

from system_monitor import actions


@pytest.fixture
def owners() -> Iterator[FakeStopRoutes]:
    with fake_stop_routes() as routes:
        yield routes


def _endpoints(tmp_path: Path, owners: FakeStopRoutes) -> StopEndpoints:
    return StopEndpoints(tmp_path, owners.url, owners.url, owners.url)


def _registry(tmp_path: Path) -> Path:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "budget"\nprogram = "budget-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "files"\nprogram = "files"\npriority = "files"\n'
    )
    return registry


def test_only_the_users_own_apps_are_quit_and_through_the_shell_which_closes_their_windows(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    registry = _registry(tmp_path)
    endpoints = _endpoints(tmp_path, owners)

    actions.stop_app("budget-app", registry=registry, endpoints=endpoints)
    with pytest.raises(actions.StopRefusedError) as built_in:
        actions.stop_app("files", registry=registry, endpoints=endpoints)

    assert built_in.value.status == 403
    # The app is quit by its name, not its program; the built-in one was never asked about.
    assert owners.asked == ["/api/apps/budget/quit"]


def test_a_program_two_apps_share_quits_both_and_says_which_quit_when_one_will_not(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "apps.toml"
    registry.write_text(
        '[[apps]]\nname = "notes"\ndisplay_name = "Notes"\nprogram = "notes-app"\npriority = "user"\n\n'
        '[[apps]]\nname = "archive"\nprogram = "notes-app"\npriority = "user"\n'
    )
    refusals = {"/api/apps/archive/quit": (500, {"detail": "the shell failed"})}

    with fake_stop_routes(refusals) as routes:
        with pytest.raises(actions.StopRefusedError) as refused:
            actions.stop_app(
                "notes-app", registry=registry, endpoints=_endpoints(tmp_path, routes)
            )

    assert routes.asked == ["/api/apps/notes/quit", "/api/apps/archive/quit"]
    assert (refused.value.status, refused.value.detail) == (
        502,
        "Quit only Notes: the shell failed",
    )


def test_a_chat_and_a_browser_are_stopped_through_their_owners(
    tmp_path: Path, owners: FakeStopRoutes
) -> None:
    endpoints = _endpoints(tmp_path, owners)
    actions.stop("chat", "chat-123", endpoints)
    actions.stop("browser", "browser-1", endpoints)

    assert owners.asked == ["/api/chats/chat-123/stop", "/browsers/browser-1/stop"]


def test_a_chats_code_checkers_are_told_to_stop_and_a_chat_without_any_is_refused() -> (
    None
):
    # A real process to signal, under a made-up chat whose pid exists only in the walk.
    checker = subprocess.Popen(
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
            checker.pid: Process(
                checker.pid, 99901, 0, ["node", "pyright-langserver", "--stdio"]
            ),
        }

        stopped = actions.stop_checkers("agent-abc", procs, {})

        assert stopped == 1
        assert checker.wait(timeout=10) == -15
    finally:
        if checker.poll() is None:
            checker.kill()
    with pytest.raises(actions.StopRefusedError) as refused:
        actions.stop_checkers("agent-nobody", procs, {})
    assert refused.value.status == 404


def test_an_unknown_kind_is_refused_before_anything_runs() -> None:
    with pytest.raises(actions.StopRefusedError) as refused:
        actions.stop("service", "sshd")
    assert refused.value.status == 400
