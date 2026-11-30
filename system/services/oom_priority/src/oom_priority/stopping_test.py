"""Tests for stopping each kind through its owner: one stand-in HTTP server answers as the chat app, the shell
and the Screen service do, found the way a live stop finds them (the app registry under the repo root and the
shell's env override); a worker's stop is a real subprocess, and a chat's code checkers a real process."""

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from oom_priority import stopping
from oom_priority.processes import Process
from oom_priority.stopping import StopKind, StopRefusedError
from oom_priority.testing import FakeStopRoutes, fake_stop_routes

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


@pytest.fixture
def owners(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeStopRoutes]:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    monkeypatch.delenv("MINDS_SCREEN_SERVICE_URL", raising=False)
    with fake_stop_routes(_REFUSALS) as routes:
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
    for program in ("chat", "screen", "no-such-program"):
        with pytest.raises(StopRefusedError) as refused:
            stopping.stop(StopKind.APP, program, tmp_path)
        refusals.append((refused.value.status, refused.value.detail))

    assert refusals == [
        (403, "chat cannot be quit to free memory"),
        (403, "screen cannot be quit to free memory"),
        (404, "No app runs as no-such-program"),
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
        stopping.stop(StopKind.CHAT, "chat-1", tmp_path)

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

        stopped = stopping.stop_checkers("agent-abc", procs, {})

        assert stopped == 1
        assert checker.wait(timeout=10) == -15
    finally:
        if checker.poll() is None:
            checker.kill()
    with pytest.raises(StopRefusedError) as refused:
        stopping.stop_checkers("agent-nobody", procs, {})
    assert refused.value.status == 404


def test_the_screen_comes_from_the_registry_under_the_repo_root_unless_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MINDS_APPS_FILE", raising=False)
    _write_registry(tmp_path, "http://127.0.0.1:8091")

    assert (
        stopping.resolve_screen_service_url(tmp_path, {}),
        stopping.resolve_shell_url({}),
    ) == ("http://127.0.0.1:8091", "http://127.0.0.1:8000")
    overrides = {
        "MINDS_SCREEN_SERVICE_URL": "http://screen.test/",
        "MINDS_WORKSPACE_SERVER_URL": "http://shell.test/",
    }
    assert (
        stopping.resolve_screen_service_url(tmp_path, overrides),
        stopping.resolve_shell_url(overrides),
    ) == ("http://screen.test", "http://shell.test")
