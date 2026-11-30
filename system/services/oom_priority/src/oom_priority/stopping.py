"""Stopping something that holds the workspace's memory, each kind through the one owner that stops it the
way the rest of the workspace expects:

- a chat: the chat app's ``POST /api/chats/<chat id>/stop``, the reversible ``mngr stop`` the chat's own Stop
  runs. The chat app refuses the workspace's services agent and a chat mid-change, and the chat's next message
  starts it again;
- a worker: ``create_worker.py stop``, which stops it and every worker under it with ``mngr stop --archive``.
  The archive label is what tells its lead the worker was stopped on purpose; a plain ``mngr stop`` reads as a
  crash, and the lead restarts it;
- a chat's code checkers: SIGTERM to each language server the chat's agent started, which starts them again
  when it needs them;
- an app, by its program: the shell's ``POST /api/apps/<app name>/quit`` for every app the program runs, which
  closes the app's windows and stops its program. An app stopped with its windows open starts again on the
  first request one of them makes, so stopping it without closing them frees nothing for long. Opening the app
  again starts it. Only a program ``app_registry.is_stoppable_app`` allows is quit;
- a browser: the Screen service's ``POST /browsers/<name>/stop``, which ends its Chromium and keeps its tabs for
  the next time it starts.

Each stop looks up its owner's address when it runs: the shell's from its env override, the chat app's and the
Screen's from the app registry under ``repo_root`` (the main checkout), the Screen's env override first.

Shared by ``bin/workspace_memory.py stop`` and the System Monitor app's Stop buttons. Stdlib-only (see
``paths``): the memory command imports it under a plain ``python3``.
"""

import enum
import http.client
import json
import os
import signal
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final
from urllib.parse import quote

from oom_priority import app_registry
from oom_priority.processes import Process, checker_pids_of_chat, read_processes
from oom_priority.registry import live_pids_by_agent_id

CHAT_APP_NAME: Final[str] = "chat"
# The Screen service's address, resolved as its commands (system/apps/screen/src/screen/cli.py) do: the browser
# runs on the Screen and its fleet API lives in the Screen service.
ENV_SCREEN_SERVICE_URL: Final[str] = "MINDS_SCREEN_SERVICE_URL"
DEFAULT_SCREEN_SERVICE_URL: Final[str] = "http://127.0.0.1:8090"
# The shell's address, as workspace_layout's shell_url reads it.
ENV_SHELL_URL: Final[str] = "MINDS_WORKSPACE_SERVER_URL"
DEFAULT_SHELL_URL: Final[str] = "http://127.0.0.1:8000"
# Run from the repo root, with the worker's name appended.
# own-process: other-tier -- this module is stdlib-only so workspace_memory.py can import it under a plain python3, and the worker stop is launch_task_skill's, which runs in the root venv
WORKER_STOP_ARGV: Final[tuple[str, ...]] = (
    "uv",
    "run",
    "--no-sync",
    ".agents/skills/launch-task/scripts/create_worker.py",
    "stop",
    "--name",
)
# Stopping an agent runs mngr, which can take a while; the shell and the Screen answer at once.
_AGENT_STOP_TIMEOUT_SECONDS: Final[float] = 120.0
# The chat app runs its mngr stop under a 120 s bound of its own; waiting past it relays the chat app's answer.
_CHAT_STOP_TIMEOUT_SECONDS: Final[float] = 150.0
_HTTP_TIMEOUT_SECONDS: Final[float] = 30.0
_FORBIDDEN: Final[int] = 403
_NOT_FOUND: Final[int] = 404
_BAD_GATEWAY: Final[int] = 502
_SERVICE_UNAVAILABLE: Final[int] = 503
# How much of a failed worker stop's output a refusal carries.
_OUTPUT_TAIL_CHARACTERS: Final[int] = 2000


class StopKind(enum.Enum):
    CHAT = "chat"
    WORKER = "worker"
    CHECKERS = "checkers"
    APP = "app"
    BROWSER = "browser"


class StopRefusedError(Exception):
    """A stop that could not be carried out: the HTTP status a route answers it with, and why, in words a user
    can read."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _registry(repo_root: Path) -> Path:
    registry = app_registry.registry_path()
    return registry if registry.is_absolute() else repo_root / registry


def resolve_screen_service_url(repo_root: Path, environ: Mapping[str, str]) -> str:
    """The Screen service's base URL: the env override, the app registry's row, then the default."""
    override = environ.get(ENV_SCREEN_SERVICE_URL, "")
    if override:
        return override.rstrip("/")
    return (
        app_registry.read_app_url(_registry(repo_root), app_registry.SCREEN_APP_NAME)
        or DEFAULT_SCREEN_SERVICE_URL
    )


def resolve_shell_url(environ: Mapping[str, str]) -> str:
    return environ.get(ENV_SHELL_URL, DEFAULT_SHELL_URL).rstrip("/")


def _detail_of(body: bytes) -> str:
    """The reason under ``detail`` in a refusal's JSON body, else its text."""
    text = body.decode("utf-8", errors="replace").strip()
    try:
        document = json.loads(text)
    except ValueError:
        return text
    return str(document.get("detail", "")) if isinstance(document, dict) else text


def _post(url: str, what: str, timeout_seconds: float = _HTTP_TIMEOUT_SECONDS) -> None:
    """POST to ``url`` with no body. Raises StopRefusedError with ``what``'s own refusal (a 5xx as 502), or 502
    when it cannot be reached."""
    request = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds):
            return
    except urllib.error.HTTPError as error:
        detail = _detail_of(error.read())
        raise StopRefusedError(
            error.code if error.code < 500 else _BAD_GATEWAY,
            detail or f"{what} answered {error.code}",
        ) from error
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        raise StopRefusedError(
            _BAD_GATEWAY, f"Could not reach {what}: {reason}"
        ) from error


def stop_chat(chat_id: str, repo_root: Path) -> None:
    chat_url = app_registry.read_app_url(_registry(repo_root), CHAT_APP_NAME)
    if chat_url is None:
        raise StopRefusedError(
            _SERVICE_UNAVAILABLE,
            "The chat app is not registered, so the chat cannot be stopped",
        )
    _post(
        f"{chat_url}/api/chats/{quote(chat_id, safe='')}/stop",
        "the chat app",
        _CHAT_STOP_TIMEOUT_SECONDS,
    )


def stop_worker(
    name: str,
    repo_root: Path,
    argv_prefix: Sequence[str] = WORKER_STOP_ARGV,
) -> None:
    try:
        finished = subprocess.run(
            [*argv_prefix, name],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=_AGENT_STOP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StopRefusedError(
            _BAD_GATEWAY, f"Could not stop the worker {name}: {error}"
        ) from error
    if finished.returncode != 0:
        output = (finished.stderr.strip() or finished.stdout.strip())[
            -_OUTPUT_TAIL_CHARACTERS:
        ]
        raise StopRefusedError(
            _BAD_GATEWAY,
            f"Could not stop the worker {name}"
            + (f": {output}" if output else f" (exit {finished.returncode})"),
        )


def stop_checkers(
    agent_id: str,
    procs: Mapping[int, Process] | None = None,
    agents: Mapping[int, str] | None = None,
) -> int:
    """Stop the code checkers a chat's agent started; how many were told to stop.

    Raises StopRefusedError when the chat has none running, or one is not ours to stop.
    """
    live = procs if procs is not None else read_processes()
    registered = (
        agents
        if agents is not None
        else {
            pid: owner
            for owner, pids in live_pids_by_agent_id().items()
            for pid in pids
        }
    )
    pids = checker_pids_of_chat(live, registered, agent_id)
    if not pids:
        raise StopRefusedError(_NOT_FOUND, "That chat has no code checkers running")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue  # gone on its own between the walk and now
        except PermissionError as error:
            raise StopRefusedError(
                _FORBIDDEN, f"Process {pid} is not ours to stop"
            ) from error
    return len(pids)


def quit_program(program: str, repo_root: Path) -> None:
    """Quit every app ``program`` runs, which closes their windows and stops it. Raises StopRefusedError for a
    program no app may be stopped on, and when one of its apps will not quit, naming those already quit."""
    apps = app_registry.read_app_rows(_registry(repo_root))
    on_program = [
        app for app in apps if app.get("program") == program and app.get("name")
    ]
    if not on_program:
        raise StopRefusedError(_NOT_FOUND, f"No app runs as {program}")
    titles = ", ".join(app_registry.app_title(app) for app in on_program)
    if not any(app_registry.is_stoppable_app(app, apps) for app in on_program):
        raise StopRefusedError(_FORBIDDEN, f"{titles} cannot be quit to free memory")
    shell_url = resolve_shell_url(os.environ)
    quit_so_far: list[str] = []
    for app in on_program:
        try:
            _post(
                f"{shell_url}/api/apps/{quote(str(app['name']), safe='')}/quit",
                "the workspace",
            )
        except StopRefusedError as refused:
            if not quit_so_far:
                raise
            raise StopRefusedError(
                refused.status,
                f"Quit only {', '.join(quit_so_far)}: {refused.detail}",
            ) from refused
        quit_so_far.append(app_registry.app_title(app))


def stop_browser(name: str, repo_root: Path) -> None:
    screen_url = resolve_screen_service_url(repo_root, os.environ)
    _post(f"{screen_url}/browsers/{quote(name, safe='')}/stop", "the Screen")


def stop(kind: StopKind, target: str, repo_root: Path) -> None:
    """Stop one thing of ``kind``: a chat by its chat id, a worker by its agent name, a chat's code checkers by
    its agent id, an app by its program, a browser by its name. ``repo_root`` is the main checkout, whose app
    registry is the live one. Raises StopRefusedError when it cannot be."""
    match kind:
        case StopKind.CHAT:
            stop_chat(target, repo_root)
        case StopKind.WORKER:
            stop_worker(target, repo_root)
        case StopKind.CHECKERS:
            stop_checkers(target)
        case StopKind.APP:
            quit_program(target, repo_root)
        case StopKind.BROWSER:
            stop_browser(target, repo_root)
