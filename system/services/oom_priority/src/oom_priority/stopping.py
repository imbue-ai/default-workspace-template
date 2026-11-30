"""Stopping something that holds the workspace's memory, each kind through the one owner that stops it the
way the rest of the workspace expects:

- a chat: the chat app's ``POST /api/chats/<chat id>/stop``, the reversible ``mngr stop`` the chat's own Stop
  runs. The chat app refuses the workspace's services agent and a chat mid-change, and the chat's next message
  starts it again;
- a worker: ``create_worker.py stop``, which stops it and every worker under it with ``mngr stop --archive``.
  The archive label is what tells its lead the worker was stopped on purpose; a plain ``mngr stop`` reads as a
  crash, and the lead restarts it;
- an app: the shell's ``POST /api/apps/<app name>/quit``, which closes the app's windows and stops its program.
  An app stopped with its windows open starts again on the first request one of them makes, so stopping it
  without closing them frees nothing for long. Opening the app again starts it;
- a browser: the Screen service's ``POST /browsers/<name>/stop``, which ends its Chromium and keeps its tabs for
  the next time it starts.

Shared by ``bin/workspace_memory.py stop`` and the System Monitor app's Stop buttons. Stdlib-only (see
``paths``): the memory command imports it under a plain ``python3``.
"""

import enum
import http.client
import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple
from urllib.parse import quote

from oom_priority import app_registry

CHAT_APP_NAME: Final[str] = "chat"
# The Screen service's address, resolved as its commands (system/apps/screen/src/screen/cli.py) do: the browser
# runs on the Screen and its fleet API lives in the Screen service.
SCREEN_APP_NAME: Final[str] = "screen"
ENV_SCREEN_SERVICE_URL: Final[str] = "MINDS_SCREEN_SERVICE_URL"
DEFAULT_SCREEN_SERVICE_URL: Final[str] = "http://127.0.0.1:8090"
# The shell's address, as workspace_layout's shell_url reads it.
ENV_SHELL_URL: Final[str] = "MINDS_WORKSPACE_SERVER_URL"
DEFAULT_SHELL_URL: Final[str] = "http://127.0.0.1:8000"
# Run from the repo root, with the worker's name appended.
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
_BAD_GATEWAY: Final[int] = 502
_SERVICE_UNAVAILABLE: Final[int] = 503
# How much of a failed worker stop's output a refusal carries.
_OUTPUT_TAIL_CHARACTERS: Final[int] = 2000


class StopKind(enum.Enum):
    CHAT = "chat"
    WORKER = "worker"
    APP = "app"
    BROWSER = "browser"


class StopRefusedError(Exception):
    """A stop that could not be carried out: the HTTP status a route answers it with, and why, in words a user
    can read."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class StopEndpoints(NamedTuple):
    """Where each kind is stopped. ``chat_url`` is None when no chat app is registered."""

    repo_root: Path
    chat_url: str | None
    shell_url: str
    screen_url: str


def _registry(repo_root: Path) -> Path:
    registry = app_registry.registry_path()
    return registry if registry.is_absolute() else repo_root / registry


def resolve_screen_service_url(repo_root: Path, environ: Mapping[str, str]) -> str:
    """The Screen service's base URL: the env override, the app registry's row, then the default."""
    override = environ.get(ENV_SCREEN_SERVICE_URL, "")
    if override:
        return override.rstrip("/")
    return (
        app_registry.read_app_url(_registry(repo_root), SCREEN_APP_NAME)
        or DEFAULT_SCREEN_SERVICE_URL
    )


def resolve_shell_url(environ: Mapping[str, str]) -> str:
    return environ.get(ENV_SHELL_URL, DEFAULT_SHELL_URL).rstrip("/")


def resolve_endpoints(
    repo_root: Path, environ: Mapping[str, str] = os.environ
) -> StopEndpoints:
    return StopEndpoints(
        repo_root=repo_root,
        chat_url=app_registry.read_app_url(_registry(repo_root), CHAT_APP_NAME),
        shell_url=resolve_shell_url(environ),
        screen_url=resolve_screen_service_url(repo_root, environ),
    )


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


def stop_chat(chat_id: str, endpoints: StopEndpoints) -> None:
    if endpoints.chat_url is None:
        raise StopRefusedError(
            _SERVICE_UNAVAILABLE,
            "The chat app is not registered, so the chat cannot be stopped",
        )
    _post(
        f"{endpoints.chat_url}/api/chats/{quote(chat_id, safe='')}/stop",
        "the chat app",
        _CHAT_STOP_TIMEOUT_SECONDS,
    )


def stop_worker(
    name: str,
    endpoints: StopEndpoints,
    argv_prefix: Sequence[str] = WORKER_STOP_ARGV,
) -> None:
    try:
        finished = subprocess.run(
            [*argv_prefix, name],
            cwd=endpoints.repo_root,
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


def quit_app(app_name: str, endpoints: StopEndpoints) -> None:
    _post(
        f"{endpoints.shell_url}/api/apps/{quote(app_name, safe='')}/quit",
        "the workspace",
    )


def stop_browser(name: str, endpoints: StopEndpoints) -> None:
    _post(
        f"{endpoints.screen_url}/browsers/{quote(name, safe='')}/stop",
        "the Screen",
    )


def stop(kind: StopKind, target: str, endpoints: StopEndpoints) -> None:
    """Stop one thing of ``kind``: a chat by its chat id, a worker by its agent name, an app by its registry name, a
    browser by its name. Raises StopRefusedError when it cannot be."""
    match kind:
        case StopKind.CHAT:
            stop_chat(target, endpoints)
        case StopKind.WORKER:
            stop_worker(target, endpoints)
        case StopKind.APP:
            quit_app(target, endpoints)
        case StopKind.BROWSER:
            stop_browser(target, endpoints)
