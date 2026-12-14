"""The chat app over HTTP, and ``mngr list`` for the chat a routine had before it had a key."""

import json
import os
import subprocess
import urllib.parse
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import Final

import httpx
from loguru import logger
from pydantic import Field
from pydantic import ValidationError

from routines.data_types import RecurrenceAnswer
from routines.data_types import RecurrenceFailed
from routines.data_types import RecurrenceRefused
from routines.data_types import RecurrenceStarted
from routines.errors import ChatAppError
from routines.errors import ChatAppNoAnswerError
from routines.errors import ChatAppNoRouteError
from routines.interfaces import ChatAppInterface
from routines.interfaces import ClockInterface
from routines.primitives import ChatStatusWord
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.registry import chat_app_url

# The create template every routine's chat is made from: the one the automation runner used.
AUTOMATION_TEMPLATE: Final[str] = "automation"
CONNECT_TIMEOUT_SECONDS: Final[float] = 3.0
READ_TIMEOUT_SECONDS: Final[float] = 30.0
# A 503 is the chat app up but not ready; it is retried for this long before it counts as a refusal.
NOT_READY_RETRY_WINDOW_SECONDS: Final[float] = 30.0
NOT_READY_RETRY_PAUSE_SECONDS: Final[float] = 1.0
LIST_TIMEOUT_SECONDS: Final[float] = 60.0
# The label a routine's chat carries, and the one the retired automation runner gave its agent.
ROUTINE_LABEL: Final[str] = "routine"
LEGACY_AUTOMATION_LABEL: Final[str] = "automation"
# A routine's chat is the recurring chat under this key.
ROUTINE_KEY_PREFIX: Final[str] = "routine:"
_RECURRENCE_ANSWER_MODEL_BY_STATUS: Final[
    dict[int, type[RecurrenceStarted] | type[RecurrenceRefused] | type[RecurrenceFailed]]
] = {200: RecurrenceStarted, 409: RecurrenceRefused, 502: RecurrenceFailed}
# One line per agent: its id, and the chat_id label every agent a chat moved to carries (empty on a chat's first).
_AGENT_CHAT_FORMAT: Final[str] = "{id}|{labels.chat_id}"
_EVENTS_PAGE_LIMIT: Final[int] = 200
_ASSISTANT_MESSAGE_TYPE: Final[str] = "assistant_message"


def workspace_label(environ: dict[str, str]) -> str:
    """The workspace the services agent belongs to, so the routine's chat groups with the user's other chats."""
    host_dir = environ.get("MNGR_HOST_DIR", "")
    agent_id = environ.get("MNGR_AGENT_ID", "")
    if host_dir and agent_id:
        agent_record = Path(host_dir) / "agents" / agent_id / "data.json"
        try:
            labels = json.loads(agent_record.read_text()).get("labels", {})
        except (OSError, ValueError) as e:
            logger.debug("No workspace label from {}: {}", agent_record, e)
            labels = {}
        if isinstance(labels, dict) and isinstance(labels.get("workspace"), str) and labels["workspace"]:
            return labels["workspace"]
    if host_dir:
        host_record = Path(host_dir) / "data.json"
        try:
            host_name = json.loads(host_record.read_text()).get("host_name", "")
        except (OSError, ValueError) as e:
            logger.debug("No host name from {}: {}", host_record, e)
            host_name = ""
        if isinstance(host_name, str):
            return host_name
    return ""


def _routine_key_path(routine_id: RoutineId) -> str:
    key = f"{ROUTINE_KEY_PREFIX}{routine_id}"
    return f"/api/recurring-chats/{urllib.parse.quote(key, safe=':')}"


def _page_after(cursor_event_id: str) -> str:
    return f"after={urllib.parse.quote(cursor_event_id)}&limit={_EVENTS_PAGE_LIMIT}"


def _newest_assistant_text(events: list[dict[str, Any]]) -> str | None:
    for event in reversed(events):
        if event.get("type") == _ASSISTANT_MESSAGE_TYPE and isinstance(event.get("text"), str):
            return event["text"]
    return None


class HttpChatApp(ChatAppInterface):
    """The chat app reached on loopback, found through the app registry."""

    repo_root: Path = Field(frozen=True, description="The workspace checkout, which a create runs from")
    registry_path: Path = Field(frozen=True, description="The app registry, where the chat app's address is")
    environ: dict[str, str] = Field(frozen=True, description="The process environment")
    clock: ClockInterface = Field(frozen=True, description="For the pauses between not-ready retries")

    def _base_url(self) -> str:
        return chat_app_url(self.registry_path)

    def _request(self, method: str, path: str, body: dict[str, Any] | None, read_timeout: float) -> httpx.Response:
        url = f"{self._base_url()}{path}"
        timeout = httpx.Timeout(connect=CONNECT_TIMEOUT_SECONDS, read=read_timeout, write=10.0, pool=10.0)
        try:
            return httpx.request(method, url, json=body, timeout=timeout)
        except httpx.HTTPError as e:
            raise ChatAppNoAnswerError(f"The chat app could not be reached ({e}).") from e

    def _request_until_ready(
        self, method: str, path: str, body: dict[str, Any] | None, read_timeout: float
    ) -> httpx.Response:
        """Request, retrying a 503 (the chat app up but not ready) for a bounded window, past which it is no answer."""
        deadline = self.clock.now().timestamp() + NOT_READY_RETRY_WINDOW_SECONDS
        response = self._request(method, path, body, read_timeout)
        while response.status_code == 503 and self.clock.now().timestamp() < deadline:
            self.clock.pause(NOT_READY_RETRY_PAUSE_SECONDS)
            response = self._request(method, path, body, read_timeout)
        if response.status_code == 503:
            raise ChatAppNoAnswerError(f"The chat app was not ready for {path}: {self._detail(response)}")
        return response

    def _recurring_chats_request(
        self, method: str, path: str, body: dict[str, Any] | None, read_timeout: float
    ) -> httpx.Response:
        response = self._request_until_ready(method, path, body, read_timeout)
        # CLEANUP: a 404 is a chat app older than these routes, still running while an update replaces its files;
        # drop this, ChatAppNoRouteError and the wake's failure for it once the oldest release the desktop app
        # updates in place carries the routes.
        if response.status_code == 404:
            raise ChatAppNoRouteError(f"The chat app has no route for {path}.")
        return response

    def _detail(self, response: httpx.Response) -> str:
        try:
            parsed = response.json()
        except ValueError:
            return response.text.strip()[:200]
        if isinstance(parsed, dict):
            for key in ("detail", "error", "message"):
                if isinstance(parsed.get(key), str):
                    return parsed[key]
        return response.text.strip()[:200]

    def chat_status(self, chat_id: str) -> ChatStatusWord | None:
        response = self._request_until_ready("GET", "/api/chats", None, READ_TIMEOUT_SECONDS)
        if response.status_code != 200:
            raise ChatAppError(f"The chat app answered {response.status_code} for the chat list.")
        try:
            chats = response.json().get("chats", [])
        except (ValueError, AttributeError) as e:
            raise ChatAppError("The chat app's chat list is not JSON.") from e
        for chat in chats:
            if isinstance(chat, dict) and chat.get("chat_id") == chat_id:
                status = str(chat.get("status", "")).upper()
                return ChatStatusWord(status) if status in ChatStatusWord.__members__ else ChatStatusWord.UNKNOWN
        return None

    def _post_verb(self, chat_id: str, verb: str) -> None:
        response = self._request_until_ready(
            "POST", f"/api/chats/{urllib.parse.quote(chat_id)}/{verb}", {}, READ_TIMEOUT_SECONDS
        )
        if response.status_code >= 300:
            raise ChatAppError(f"The chat app refused to {verb} the chat: {self._detail(response)}")

    def stop_chat(self, chat_id: str) -> None:
        self._post_verb(chat_id, "stop")

    def interrupt_chat(self, chat_id: str) -> None:
        self._post_verb(chat_id, "interrupt")

    def _events(self, chat_id: str, query: str) -> list[dict[str, Any]]:
        response = self._request_until_ready(
            "GET",
            f"/api/chats/{urllib.parse.quote(chat_id)}/events?{query}",
            None,
            READ_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise ChatAppError(f"The chat app answered {response.status_code} for the chat's transcript.")
        try:
            events = response.json().get("events", [])
        except (ValueError, AttributeError) as e:
            raise ChatAppError("The chat app's transcript is not JSON.") from e
        return [event for event in events if isinstance(event, dict)]

    def assistant_text_after(self, chat_id: str, cursor_event_id: str | None) -> str | None:
        # The transcript answers an empty page for a cursor it cannot place, never a refusal: a cleared chat
        # keeps its earlier events readable, so the cursor taken before the send stays good. A page after a
        # cursor holds the events that immediately follow it, so a long turn is read page by page to its end;
        # without a cursor the reading begins at the transcript's first event.
        newest: str | None = None
        cursor = cursor_event_id
        query: str | None = f"offset=0&limit={_EVENTS_PAGE_LIMIT}" if cursor is None else _page_after(cursor)
        while query is not None:
            events = self._events(chat_id, query)
            text = _newest_assistant_text(events)
            if text is not None:
                newest = text
            last_event_id = events[-1].get("event_id") if events else None
            is_last_page = (
                len(events) < _EVENTS_PAGE_LIMIT or not isinstance(last_event_id, str) or last_event_id == cursor
            )
            cursor = None if is_last_page else last_event_id
            query = None if cursor is None else _page_after(cursor)
        return newest

    def new_recurrence(
        self,
        routine_id: RoutineId,
        title: str,
        opening_message: str,
        request_id: RecurrenceRequestId,
        adopt_chat_id: str | None,
        wait: timedelta,
    ) -> RecurrenceAnswer:
        labels = {ROUTINE_LABEL: str(routine_id)}
        workspace = workspace_label(self.environ)
        if workspace:
            labels["workspace"] = workspace
        body = {
            "recipe": {"title": title, "template": AUTOMATION_TEMPLATE, "labels": labels},
            "opening_message": opening_message,
            "request_id": str(request_id),
            "interrupt": True,
            "adopt_chat_id": adopt_chat_id,
        }
        response = self._recurring_chats_request(
            "POST", f"{_routine_key_path(routine_id)}/recurrences", body, wait.total_seconds()
        )
        answer_model = _RECURRENCE_ANSWER_MODEL_BY_STATUS.get(response.status_code)
        if answer_model is None:
            raise ChatAppError(f"The chat app refused the call: {self._detail(response)}")
        try:
            return answer_model.model_validate_json(response.content)
        except ValidationError as e:
            raise ChatAppError(f"The chat app's answer to the call cannot be read: {self._detail(response)}") from e

    def remove_recurrence_key(self, routine_id: RoutineId) -> None:
        response = self._recurring_chats_request("DELETE", _routine_key_path(routine_id), None, READ_TIMEOUT_SECONDS)
        if response.status_code != 200:
            raise ChatAppError(f"The chat app refused to remove the routine's key: {self._detail(response)}")

    def _run_mngr(self, argv: list[str], timeout_seconds: float) -> subprocess.CompletedProcess[str]:
        """Run ``uv run --no-sync mngr <argv>`` from the repo root; raises OSError or TimeoutExpired as they come."""
        return subprocess.run(
            ["uv", "run", "--no-sync", "mngr", *argv],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env={**os.environ, **self.environ},
        )

    # CLEANUP: drop this lookup with the chat a call names to take up, once the oldest release the desktop app
    # updates in place carries newRecurrence.
    def find_chat(self, routine_id: RoutineId) -> str | None:
        """The chat of an agent labelled for the routine, or of the retired runner's for the same skill: the agent's
        chat_id label, else its own id, since a chat that changed agents is named by its first."""
        condition = f'labels.{ROUTINE_LABEL} == "{routine_id}" || labels.{LEGACY_AUTOMATION_LABEL} == "{routine_id}"'
        try:
            completed = self._run_mngr(
                ["list", "--include", condition, "--format", _AGENT_CHAT_FORMAT, "--on-error", "continue"],
                LIST_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            logger.warning("Could not look for an agent of the routine {}: {}", routine_id, e)
            return None
        if completed.returncode != 0:
            logger.warning(
                "Could not look for an agent of the routine {}: mngr list exited {}", routine_id, completed.returncode
            )
            return None
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        if not lines:
            return None
        agent_id, _, chat_id_label = lines[0].partition("|")
        return chat_id_label.strip() or agent_id.strip()
