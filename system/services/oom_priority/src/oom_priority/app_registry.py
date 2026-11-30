"""The app registry as this package reads it: each registered app's
``priority`` band name, keyed by the supervisord program that runs it (the
memory backstop), an app's ``url`` (the workspace memory command, which
finds the browser service there), and which apps the workspace may stop to
free memory (the memory command, ``stopping``, and the System Monitor's Quit).

``data/.state/apps.toml`` is written by ``system/scripts/forward_port.py``,
which copies ``priority`` and ``program`` from the app's manifest
(``system/apps/<package>/app.toml``; see ``system/libs/app_manifest``). Only
those few keys matter here, so this is a deliberately narrow, stdlib-only
reader rather than the library's full row model: like every module in this
package it is imported under a plain ``python3``.
"""

import logging
import os
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

# The registry's location, exactly as forward_port.py and workspace-layout resolve it:
# relative to the cwd (the repo root under supervisord) unless MINDS_APPS_FILE
# points elsewhere.
DEFAULT_APPS_FILE: Final[str] = "data/.state/apps.toml"
ENV_APPS_FILE: Final[str] = "MINDS_APPS_FILE"

# What a row without ``priority`` (a manifest-less registration, or a manifest
# that omitted it) resolves to: the user-service band's key.
DEFAULT_PRIORITY: Final[str] = "user"

# The Screen's app: its service holds almost no memory, and the browsers it starts are stopped on their own.
SCREEN_APP_NAME: Final[str] = "screen"

# Diagnostics go through the stdlib logger: with no handler configured (the
# backstop runs under a plain python3), Python's last-resort handler prints
# warnings to stderr, which supervisord captures in the listener's stderr log.
_logger = logging.getLogger(__name__)


def registry_path() -> Path:
    return Path(os.environ.get(ENV_APPS_FILE, DEFAULT_APPS_FILE))


def read_app_rows(path: Path) -> list[dict]:
    """The registry's ``[[apps]]`` rows.

    A missing registry is empty (nothing has registered yet). An unreadable or
    unparseable one is logged as a warning and also reads as empty.
    """
    if not path.exists():
        return []
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        _logger.warning(
            "Skipped the app registry at %s: it cannot be read (%s)", path, error
        )
        return []
    apps = doc.get("apps", [])
    if not isinstance(apps, list):
        _logger.warning(
            "Skipped the app registry at %s: it has no [[apps]] array", path
        )
        return []
    return [app for app in apps if isinstance(app, dict)]


def read_app_url(path: Path, app_name: str) -> str | None:
    """The ``url`` the registry row named ``app_name`` serves at, or None when no row has one."""
    for app in read_app_rows(path):
        url = app.get("url")
        if app.get("name") == app_name and isinstance(url, str) and url:
            return url.rstrip("/")
    return None


def read_priority_by_program(path: Path) -> dict[str, str]:
    """The ``priority`` of every registry row that names a ``program``, by that program.

    A missing, unreadable or unparseable registry reads as empty, so a corrupt
    file demotes an app to the by-name and user-service fallbacks rather than
    taking the listener down.
    """
    priority_by_program: dict[str, str] = {}
    for app in read_app_rows(path):
        program = app.get("program")
        if not isinstance(program, str) or not program:
            continue
        priority = app.get("priority", DEFAULT_PRIORITY)
        priority_by_program[program] = (
            priority if isinstance(priority, str) else DEFAULT_PRIORITY
        )
    return priority_by_program


def app_title(app: Mapping[str, Any]) -> str:
    """The app's display name, else its name."""
    display_name = app.get("display_name")
    return (
        display_name
        if isinstance(display_name, str) and display_name
        else str(app.get("name", ""))
    )


def is_stoppable_app(app: Mapping[str, Any], apps: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the workspace may stop ``app`` to free memory, among the registry's (or the shell
    inventory's) ``apps``.

    The shell's own ``stoppable_program_of``
    (``system/apps/system_interface/imbue/system_interface/shell/data_types.py``) decides what the
    workspace may stop at all: an app with a program, not critical (the shell, the chat and the
    terminal are what the workspace is reached and talked to through), and not sharing a critical
    app's program, since stopping that program would take the critical app down with it. An internal
    app the user cannot open is left out as well, and so is the Screen."""
    program = app.get("program")
    if not isinstance(program, str) or not program:
        return False
    if app.get("critical") or app.get("internal") or app.get("name") == SCREEN_APP_NAME:
        return False
    return not any(
        other.get("critical") and other.get("program") == program for other in apps
    )


def stoppable_programs(apps: Sequence[Mapping[str, Any]]) -> set[str]:
    """The programs of every app ``is_stoppable_app`` allows."""
    return {str(app["program"]) for app in apps if is_stoppable_app(app, apps)}
