"""Where the owners of the workspace's memory answer, and what they say about what they run: the chat app's
agents and the Screen's control lease.

The stop rules (``stopping``) and the workspace memory command read these facts through here and decide
nothing about them themselves; the chat app and the Screen service are the authority on their own state.
Stdlib-only (see ``paths``): the memory command imports it under a plain ``python3``.
"""

import enum
import http.client
import json
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final, NamedTuple

from oom_priority import app_registry

CHAT_APP_NAME: Final[str] = "chat"
# The chat app's listing of every agent it follows, with no fresh discovery (system/apps/chat/README.md).
AGENTS_ROUTE: Final[str] = "/api/agents?tracked=true"
# The Screen service's address, resolved as its commands (system/apps/screen/src/screen/cli.py) do.
ENV_SCREEN_SERVICE_URL: Final[str] = "MINDS_SCREEN_SERVICE_URL"
DEFAULT_SCREEN_SERVICE_URL: Final[str] = "http://127.0.0.1:8090"
# The Screen's state document, which carries its control lease.
SCREEN_STATE_ROUTE: Final[str] = "/api/state"
# The shell's address, as workspace_layout's shell_url reads it.
ENV_SHELL_URL: Final[str] = "MINDS_WORKSPACE_SERVER_URL"
DEFAULT_SHELL_URL: Final[str] = "http://127.0.0.1:8000"
HTTP_TIMEOUT_SECONDS: Final[float] = 10.0
# The lifecycle state of an agent something stopped, and of one whose process ended without a stop.
STOPPED_STATE: Final[str] = "STOPPED"
ENDED_STATE: Final[str] = "DONE"
# The lifecycle states in which an agent runs no process.
NOT_RUNNING_STATES: Final[frozenset[str]] = frozenset({STOPPED_STATE, ENDED_STATE})
# The lifecycle state of an agent a ``mngr create`` is still bringing up.
STARTING_STATE: Final[str] = "STARTING"
_AGENT_CONTROLLER: Final[str] = "agent"

FetchJson = Callable[[str, float], Any]


class OwnerUnreadableError(Exception):
    """An owner that could not be asked, or answered with something that is not its document."""


class AgentKind(enum.Enum):
    """What an agent is, as the chat app's listing says (its ``AgentKind``)."""

    CHAT = "chat"
    WORKER = "worker"
    ROOM = "room"
    PRIMARY = "primary"


class AgentFacts(NamedTuple):
    """One agent as the chat app reports it."""

    agent_id: str
    name: str
    state: str
    chat_id: str
    kind: AgentKind
    title: str
    is_busy: bool
    is_archived: bool
    is_main_chat: bool
    last_engaged_at: datetime | None

    @property
    def may_hold_memory(self) -> bool:
        return self.state not in NOT_RUNNING_STATES

    @property
    def has_ended(self) -> bool:
        """Whether its process ended without a stop (a crash, or the memory guard)."""
        return self.state == ENDED_STATE

    @property
    def is_being_created(self) -> bool:
        return self.state == STARTING_STATE


class ScreenControl(NamedTuple):
    """Who drives the Screen: ``human``, ``agent`` or ``nobody``, and the agent's name while one does."""

    controller: str
    agent_name: str | None

    @property
    def is_agent_driving(self) -> bool:
        return self.controller == _AGENT_CONTROLLER


def get_json(url: str, timeout_seconds: float) -> Any:
    """GET ``url`` and parse its JSON body. Raises ``OSError`` (a ``URLError`` for an unreachable server or an
    error status), ``http.client.HTTPException``, or ``ValueError`` for a non-JSON body."""
    with urllib.request.urlopen(url, timeout=timeout_seconds) as response:
        return json.loads(response.read())


def _fetch(fetch_json: FetchJson, url: str, what: str) -> Any:
    try:
        return fetch_json(url, HTTP_TIMEOUT_SECONDS)
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise OwnerUnreadableError(
            f"could not read {what} at {url}: {error}"
        ) from error


def registry_file(repo_root: Path) -> Path:
    """The app registry under ``repo_root`` (the main checkout), unless its env override points elsewhere."""
    registry = app_registry.registry_path()
    return registry if registry.is_absolute() else repo_root / registry


def resolve_chat_app_url(repo_root: Path) -> str | None:
    """The chat app's base URL from the app registry; None while it is not registered."""
    return app_registry.read_app_url(registry_file(repo_root), CHAT_APP_NAME)


def resolve_screen_service_url(repo_root: Path, environ: Mapping[str, str]) -> str:
    """The Screen service's base URL: the env override, the app registry's row, then the default."""
    override = environ.get(ENV_SCREEN_SERVICE_URL, "")
    if override:
        return override.rstrip("/")
    return (
        app_registry.read_app_url(
            registry_file(repo_root), app_registry.SCREEN_APP_NAME
        )
        or DEFAULT_SCREEN_SERVICE_URL
    )


def resolve_shell_url(environ: Mapping[str, str]) -> str:
    return environ.get(ENV_SHELL_URL, DEFAULT_SHELL_URL).rstrip("/")


def _agent_facts(entry: Any) -> AgentFacts | None:
    """One entry of the listing, or None when it is not shaped as one."""
    if not isinstance(entry, dict):
        return None
    texts = [entry.get(key) for key in ("id", "name", "state", "chat_id", "title")]
    kind = entry.get("kind")
    engaged = entry.get("last_engaged_at")
    if not all(isinstance(text, str) and text for text in texts):
        return None
    if kind not in {member.value for member in AgentKind}:
        return None
    if not all(
        isinstance(entry.get(key), bool)
        for key in ("is_busy", "is_archived", "is_main_chat")
    ):
        return None
    if engaged is not None and not isinstance(engaged, (int, float)):
        return None
    agent_id, name, state, chat_id, title = texts
    return AgentFacts(
        agent_id=agent_id,
        name=name,
        state=state,
        chat_id=chat_id,
        kind=AgentKind(kind),
        title=title,
        is_busy=entry["is_busy"],
        is_archived=entry["is_archived"],
        is_main_chat=entry["is_main_chat"],
        last_engaged_at=None
        if engaged is None
        else datetime.fromtimestamp(engaged, timezone.utc),
    )


def read_agents(
    chat_url: str | None, fetch_json: FetchJson = get_json
) -> list[AgentFacts]:
    """Every agent the chat app follows. Raises OwnerUnreadableError when it is not registered, cannot be asked,
    or answers with an entry that is not an agent (an older chat app's listing lacks the fields read here)."""
    if chat_url is None:
        raise OwnerUnreadableError("the chat app is not registered")
    url = f"{chat_url}{AGENTS_ROUTE}"
    document = _fetch(fetch_json, url, "the chat app's agents")
    entries = document.get("agents") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise OwnerUnreadableError(
            f"the chat app at {url} answered without an agents list"
        )
    agents = [_agent_facts(entry) for entry in entries]
    if any(agent is None for agent in agents):
        raise OwnerUnreadableError(
            f"the chat app at {url} answered with an entry that is not an agent"
        )
    return [agent for agent in agents if agent is not None]


def read_screen_control(
    screen_url: str, fetch_json: FetchJson = get_json
) -> ScreenControl:
    """Who drives the Screen. Raises OwnerUnreadableError when the Screen service cannot be asked or answers
    without its lease."""
    url = f"{screen_url}{SCREEN_STATE_ROUTE}"
    document = _fetch(fetch_json, url, "the Screen's state")
    control = document.get("control") if isinstance(document, dict) else None
    controller = control.get("controller") if isinstance(control, dict) else None
    if not isinstance(controller, str):
        raise OwnerUnreadableError(
            f"the Screen service at {url} answered without its control lease"
        )
    agent_name = control.get("agent_name") if isinstance(control, dict) else None
    return ScreenControl(
        controller, agent_name if isinstance(agent_name, str) and agent_name else None
    )
