"""Send a message to a chat, by chat id, through the chat app; or create a chat there; or start
a recurring chat's next recurrence there.

Usage, from the repo root (every skill's cwd)::

    python3 system/scripts/message_chat.py <chat-id> -m "text"
    python3 system/scripts/message_chat.py <chat-id> --message-file path/to/task.md
    some-command | python3 system/scripts/message_chat.py <chat-id>
    python3 system/scripts/message_chat.py <chat-id> --browser-fleet -m "a browser-fleet nudge"
    python3 system/scripts/message_chat.py <chat-id> --interrupt [-m "text to send once it is back"]
    python3 system/scripts/message_chat.py --create --name "assist-1a2b3c" --label auto_open=true -m "/assist ..."
    python3 system/scripts/message_chat.py --recurrence-key update --name Updates --request-id a1 -m "/update-self"
    python3 system/scripts/message_chat.py <chat-id> --is-stopped

This is the in-workspace replacement for ``mngr message <agent>``, for a chat with an
agent. A chat room (a chat among the people here, with no agent of its own) is answered
with ``mngr message --start <room>`` and never through this script: a send no proxy
vouched for is nobody's speech, so it would raise no bubble in anyone's tray and its
``@mentions`` would act on nothing. A chat is addressed by its chat id
(``$MINDS_CHAT_ID`` on an agent the chat app created; the id of its first agent, so
``$MNGR_AGENT_ID`` for an agent that is its own chat), never by its mngr name: a rename
changes the name mid-task, and once a chat can hand off between agents the chat app is
what knows which agent is currently taking its messages (mngr's labels only mirror its
record).
The message is POSTed to the chat app's own send route on loopback, and the
route's verdict is the script's exit status, in ``mngr message``'s vocabulary:

    0  delivered or queued
    1  refused, or the chat app could not be reached and the backoff failed too
    7  delivered, but the agent's input is blocked on a dialog (``mngr
       message``'s "delivered but blocked" code)
    8  the chat is gone: the chat app does not know it and mngr has no agent
       for it, so no later try can deliver it (``mngr``'s code for a target
       that does not exist)

``mngr message`` is used only as a BACKOFF, when the chat app cannot take the
message at all: the connection to it fails, or its route keeps answering 404
(an older chat app without the route, or an agent it does not know; a
just-created agent is unknown for a moment after its create, so a 404 is retried
briefly first). Any other answer is the chat app's decision and is never
second-guessed by pasting the text around it: a refusal during a handoff is
what keeps the message from landing on the wrong agent, and a blocked send has
already put the text in the pane. The backoff passes ``--start``: the chat app's
route revives a stopped agent on send, so the backoff does the same. Its verdict
is read from mngr's JSONL events as well as its exit status, because an id that
matches no agent exits 0 having sent nothing.

The backoff addresses the chat's active agent, which is not always the one the
chat's id names: once the chat has moved to another agent, that first agent is
archived, and ``--start`` on it would relaunch it into its old conversation. So
it first lists the chat's members with ``mngr list``, by the ``chat_id`` label
each carries, and takes the one with the highest ``chat_seq`` that is not
archived. A chat with no member listed never moved, and is addressed by its
id. When the listing names no one agent (there is no ``mngr``, ``mngr list``
fails, a line of it cannot be read, every member is archived, or two share the
highest ``chat_seq``), the backoff does nothing and the script exits 1.

A 503 means the chat app is up but not ready (it has not read its agent list
from mngr yet, or the agent's daemon is still starting), so it is retried for a
bounded window before it counts as a failure.

Once the chat app has accepted the request, the script waits for its answer with
no read timeout: the route blocks for as long as the harness takes to accept the
text, and giving up part-way would be the one way to deliver the message twice.
The connect timeout is short so an unreachable chat app is detected fast.

``--browser-fleet`` wraps the text in the browser fleet's sentinel, which the
chat transcript renders as a collapsed "Browser fleet" chip instead of a user
bubble; the browser app's wake-up nudges are wrapped the same way, calling
``wrap_browser_fleet_nudge`` and ``send`` in-process. The tag is pinned against
the chat app's copy by a test there.

``--is-stopped`` sends nothing: it exits 0 when the chat app lists the chat and every agent it
lists for it as ``STOPPED`` (stopped on purpose, so a message would start it again), and 1 when
any of them is not, the chat app does not list it, or the chat app cannot be asked. A sender that
must not start a stopped chat (``run_in_background.py``, holding a report) asks it first.

``--interrupt`` restarts the chat's agent first, through the chat app's
interrupt route (the process is replaced and resumes its own conversation, any
turn in progress ends, and messages queued for it are resent as one turn), then
sends the message, if one was given, the same way as any other. The restart
also rewrites the agent's mngr-written files with the workspace's mngr, unless
``upgrade_agents = false`` in ``system/config/updates.toml`` turns that off; a
restart that left them as they were says why on stderr and still exits 0. A refusal is
final there too, and so is a resend of the queue that failed after the restart
(1, nothing sent); a resend that landed behind a dialog is a blocked send (7
when no message follows; a message still follows it, and its send's code is
the exit). Only when the chat app cannot take the restart does
``mngr start --restart --no-resume`` do it, on the active agent the send's
backoff would address, and ``mngr message`` then carries the text to that same
agent. A restart with no message exits 0 once the agent is back.

``--create`` makes a new chat instead of messaging one, through the chat app's
create route, so the chat is what a launcher-started chat would be: the app mints its id,
binds it to the workspace's default account and harness, names it (``--name``,
else the next free "Chat N"), and sends the message as its first one. ``--label``
adds a label to the chat's agent (``auto_open=true`` has the workspace surface its
window). The script waits for the chat app to finish the create and exits 0 with one
JSON line on stdout, ``{"chat_id", "name", "display_name"}``, or 1 with the
create's own failure on stderr. The backoff is a plain ``mngr create --template
chat`` with the same name, labels, and message, taken on the same terms as the
send's: only when the chat app cannot be reached, has no create route, or has a
create route from before these fields (which refuses them by name).

``--recurrence-key`` starts the next recurrence of the recurring chat under that key
(``newRecurrence``) through the chat app's ``POST /api/recurring-chats/<key>/recurrences``,
and only there: this mode has no backoff and never runs ``mngr``. ``--name`` is the recipe's
title (empty when absent), ``--label`` its labels, ``--template`` its create template
(``chat`` when absent), and the message is the opening message, sent as written.
``--interrupt`` is the call's own: it stops
a busy recurrence and replaces it rather than being refused, and the interrupt route is not
called. ``--account`` and ``--adopt-chat`` are the call's account and the ordinary chat to
take up. ``--request-id`` is the call's id, minted once for the run when absent, and every
attempt carries the same body. Stdout is one line, the route's answer as it gave it, and
nothing else; the status is its outcome's:

    0  started
    9  refused
    1  failed, or ``invalid`` (a request the chat app cannot read); with nothing on
       stdout, also a key this script cannot accept, any other argument error beside
       the key, and a call left with no answer to print (a 503 past its window, or
       an answer with no outcome this script knows)
    2  nothing started and this chat app cannot take the call: it cannot be
       connected to, or has no such route (404).

A 503 is asked again within the same window as a send's. A connection dropped after the
request was sent is repeated after a pause: the dropped attempt may have started the
recurrence, and the request id makes the repeat get its answer. From then on only an answer
ends the call (a failed connect and a 503 are repeated too), so the caller's own limit bounds
it, and a 404 exits 1: the script never exits 2 once an attempt was dropped.

Standard library only: skills run this as ``python3 system/scripts/...`` and
cron runs it before any venv exists. The chat app is found through its row in
the app registry (``data/.state/apps.toml``, or ``$MINDS_APPS_FILE``), with the
chat app's fixed port as the fallback.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.parse
import uuid
from collections.abc import Callable, Mapping
from enum import Enum
from pathlib import Path
from typing import IO, NoReturn, assert_never

DEFAULT_APPS_FILE = "data/.state/apps.toml"
ENV_APPS_FILE = "MINDS_APPS_FILE"
CHAT_APP_NAME = "chat"
CHAT_APP_FALLBACK_URL = "http://127.0.0.1:8010"

# Mirrors ``BROWSER_FLEET_TAG`` in the chat app's ``harnesses/message_display.py``
# (and the frontend's copy); a test in the chat app pins the two equal.
BROWSER_FLEET_TAG = "use-browser"

# The header the proxy that admitted a request vouches for its sender in; mirrors ``imbue.app_sdk.identity``'s, and
# ``system/test_identity_header_contract.py`` pins the two equal. A send that passes it on is said by that person;
# one without it is the owner's.
IDENTITY_HEADER = "X-Imbue-Identity"

# ``mngr message``'s exit codes (``imbue/mngr/cli/exit_codes.py``).
EXIT_DELIVERED = 0
EXIT_FAILED = 1
EXIT_DELIVERED_BUT_BLOCKED = 7
EXIT_CHAT_GONE = 8
# The chat app's listing of every agent, ``--is-stopped``'s source, and the state it gives an agent stopped on
# purpose (oom_priority's ``owners.AGENTS_ROUTE`` and ``owners.STOPPED_STATE`` read the same).
AGENTS_LISTING_PATH = "/api/agents?tracked=true"
STOPPED_AGENT_STATE = "STOPPED"
# ``--is-stopped``'s statuses.
EXIT_CHAT_STOPPED = 0
EXIT_CHAT_NOT_STOPPED = 1
# ``--recurrence-key``'s own status, for a call the chat app refused.
EXIT_RECURRENCE_REFUSED = 9
# ``--recurrence-key``'s status when nothing started and this chat app cannot take the call: it
# cannot be reached, or has no such route.
EXIT_RECURRENCE_NOT_TAKEN = 2
# The exit status for each ``outcome`` of an answer from ``newRecurrence``'s route. ``invalid`` is a request the chat
# app cannot read at all (an unknown template, a label it owns).
EXIT_BY_RECURRENCE_OUTCOME: Mapping[str, int] = {
    "started": EXIT_DELIVERED,
    "refused": EXIT_RECURRENCE_REFUSED,
    "failed": EXIT_FAILED,
    "invalid": EXIT_FAILED,
}

# The events ``mngr message --format jsonl`` emits per agent the text reached, and per agent
# it did not (or reached behind a dialog), with the reason.
MESSAGE_SENT_EVENT = "message_sent"
MESSAGE_ERROR_EVENT = "message_error"
# The event ``mngr start --format jsonl`` ends with when it matched an agent; a start that
# matched none exits 0 without it.
START_RESULT_EVENT = "start_result"

# The route's ``kind`` for a send that landed behind a dialog
# (``SendFailureKind.INPUT_BLOCKED`` in mngr).
INPUT_BLOCKED_KIND = "input_blocked"

CREATE_CHAT_PATH = "/api/chats/create"
# The create route's field that asks it to answer once the create has finished; a route
# from before it rejects the field by name.
WAIT_FIELD = "should_wait"

# The interrupt route's request: the messages queued for the agent are resent after the restart
# rather than dropped with the process. The chat app's server tests pin it against the route.
INTERRUPT_REQUEST: Mapping[str, object] = {"keep_queue": True}
# The request field asking the restart to rewrite the agent's mngr-written files, and the answer's
# fields saying what it did with them; pinned against the route the same way.
UPGRADE_AGENT_FILES_FIELD = "upgrade_agent_files"
AGENT_FILES_FIELD = "agent_files"
AGENT_FILES_DETAIL_FIELD = "agent_files_detail"
# What the answer's ``agent_files`` reads for files the restart left as they were, and why, by value.
AGENT_FILES_LEFT: Mapping[str, str] = {
    "failed": "could not be updated",
    "unsupported": "cannot be updated for its kind of agent",
}

# The template's update settings, whose ``upgrade_agents = false`` turns the files' rewrite off.
UPDATES_CONFIG_PATH = "system/config/updates.toml"
UPGRADE_AGENTS_KEY = "upgrade_agents"

RECURRING_CHATS_PATH = "/api/recurring-chats"
DEFAULT_RECURRENCE_TEMPLATE = "chat"
# The rule of a recurring chat's key, the chat app's own: this script is standard library only and
# cannot import it.
MAX_RECURRENCE_KEY_LENGTH = 128
RECURRENCE_KEY_PATTERN = re.compile(rf"[a-z0-9:_.-]{{1,{MAX_RECURRENCE_KEY_LENGTH}}}")

CONNECT_TIMEOUT_SECONDS = 3.0
# How long a 503 (chat app up, not ready) is retried before it is a failure. The
# route's own revive-and-retry budget for a starting daemon is 15 seconds.
NOT_READY_RETRY_WINDOW_SECONDS = 30.0
NOT_READY_RETRY_INTERVAL_SECONDS = 1.0
# How long a 404 is retried before it means the chat app does not have the chat
# and the backoff takes over. The observe stream reports a new agent within a
# second or two of its create.
UNKNOWN_RETRY_WINDOW_SECONDS = 5.0
UNKNOWN_RETRY_INTERVAL_SECONDS = 0.5
# The pause before a recurrence's call is repeated after its connection dropped, and before
# each repeat that follows it.
DROPPED_RETRY_INTERVAL_SECONDS = 1.0


class Outcome(Enum):
    """How a request to the chat app ended."""

    DELIVERED = "delivered"
    BLOCKED = "blocked"
    REFUSED = "refused"
    UNREACHABLE = "unreachable"
    # Nothing here can take the request, so the backoff does: a 404 that outlasted its
    # window (a chat the app does not know, or a chat app from before the route), or a
    # create route from before the fields a create sends, which refuses them by name.
    NOT_FOUND = "not_found"


class ChatAppAnswer:
    """One HTTP answer from the chat app: a send's, a rename's, or a listing's."""

    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self.body = body

    @property
    def detail(self) -> str:
        if isinstance(self.body, dict) and isinstance(self.body.get("detail"), str):
            return self.body["detail"]
        return f"the chat app answered HTTP {self.status}"

    @property
    def kind(self) -> str:
        if isinstance(self.body, dict) and isinstance(self.body.get("kind"), str):
            return self.body["kind"]
        return ""


class SendResult:
    """The outcome of the chat-app attempt plus the text to tell the caller."""

    def __init__(self, outcome: Outcome, detail: str) -> None:
        self.outcome = outcome
        self.detail = detail


class CreatedChat:
    """The chat the create route made: its id and name pair."""

    def __init__(self, chat_id: str, name: str, display_name: str) -> None:
        self.chat_id = chat_id
        self.name = name
        self.display_name = display_name

    def as_json_line(self) -> str:
        return json.dumps(
            {
                "chat_id": self.chat_id,
                "name": self.name,
                "display_name": self.display_name,
            }
        )


class ChatAppUnreachableError(Exception):
    """The connection to the chat app could not be made at all.

    Its own class, not ``ConnectionError``: the stdlib raises ``ConnectionError`` subclasses
    for drops *after* the connect too (``http.client.RemoteDisconnected`` is a
    ``ConnectionResetError``), and those must never be read as "unreachable", because the
    request may already have been acted on.
    """


def wrap_browser_fleet_nudge(text: str) -> str:
    """Wrap a browser-fleet nudge in the sentinel; adds no newlines, so the wrapped text types into a pane like the bare text."""
    return f"<{BROWSER_FLEET_TAG}>{text}</{BROWSER_FLEET_TAG}>"


def chat_app_url(environ: Mapping[str, str], cwd: Path) -> str:
    """The chat app's base URL: its registry row, else the fixed fallback.

    A missing, unreadable, or rowless registry reads as "not registered yet", never as an
    error: the fallback is the port the chat app has always used. A registry that exists
    but does not parse takes the same fallback, noted on stderr.
    """
    apps_file = Path(environ.get(ENV_APPS_FILE) or DEFAULT_APPS_FILE)
    if not apps_file.is_absolute():
        apps_file = cwd / apps_file
    try:
        rows = tomllib.loads(apps_file.read_text(encoding="utf-8")).get("apps", [])
    except OSError:
        return CHAT_APP_FALLBACK_URL
    except tomllib.TOMLDecodeError as exc:
        print(
            f"The app registry at {apps_file} does not parse ({exc}); "
            f"using the chat app's fixed address {CHAT_APP_FALLBACK_URL}",
            file=sys.stderr,
        )
        return CHAT_APP_FALLBACK_URL
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("name") == CHAT_APP_NAME
            and isinstance(row.get("url"), str)
            and row["url"]
        ):
            return row["url"].rstrip("/")
    return CHAT_APP_FALLBACK_URL


def _chat_app_connection(base_url: str) -> http.client.HTTPConnection:
    """A connection to the chat app at ``base_url`` whose every socket operation gives up after the connect
    timeout, until the caller lifts it."""
    parsed = urllib.parse.urlsplit(base_url)
    return http.client.HTTPConnection(
        parsed.hostname or "127.0.0.1",
        parsed.port or 80,
        timeout=CONNECT_TIMEOUT_SECONDS,
    )


def _answer_of(status: int, raw: bytes) -> ChatAppAnswer:
    """The answer with ``raw`` as its JSON body, or no body when it is empty or not JSON."""
    try:
        parsed_body: object = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        parsed_body = None
    return ChatAppAnswer(status, parsed_body)


def get_json(base_url: str, path: str) -> ChatAppAnswer:
    """GET ``path`` and answer what came back, within the connect timeout.

    Raises ``ChatAppUnreachableError`` when the chat app cannot be connected to or does not
    answer in time; unlike a send, the whole exchange is bounded by the connect timeout, since
    a read changes no state (there is nothing acted on to be careful about) and a listing is
    quick.
    """
    connection = _chat_app_connection(base_url)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        raw = response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise ChatAppUnreachableError(
            f"could not read {path} from the chat app at {base_url}: {exc}"
        ) from exc
    finally:
        connection.close()
    return _answer_of(response.status, raw)


def is_chat_stopped(base_url: str, chat_id: str) -> bool:
    """Whether the chat app lists the chat and every agent it lists for it as stopped on purpose; False when it
    lists none of them, or cannot be asked."""
    try:
        answer = get_json(base_url, AGENTS_LISTING_PATH)
    except ChatAppUnreachableError:
        return False
    agents = answer.body.get("agents") if isinstance(answer.body, dict) else None
    if answer.status != 200 or not isinstance(agents, list):
        return False
    states = [
        agent.get("state")
        for agent in agents
        if isinstance(agent, dict) and agent.get("chat_id") == chat_id
    ]
    return bool(states) and all(state == STOPPED_AGENT_STATE for state in states)


def post_json(
    base_url: str,
    path: str,
    body: Mapping[str, object],
    identity_header: str | None = None,
) -> ChatAppAnswer:
    """POST ``body`` and wait for the answer, however long it takes.

    Raises ``ChatAppUnreachableError`` only when the connection itself cannot be made;
    anything after the connect is either an answer or an ``OSError`` /
    ``http.client.HTTPException``, which the caller treats as a failure rather than a
    reason to back off, because the request may have been acted on.
    """
    connection = _chat_app_connection(base_url)
    try:
        connection.connect()
    except OSError as exc:
        raise ChatAppUnreachableError(
            f"could not connect to the chat app at {base_url}: {exc}"
        ) from exc
    try:
        # The connect timeout has done its job; the send itself blocks for as long as the
        # harness takes to accept the text.
        if connection.sock is not None:
            connection.sock.settimeout(None)
        payload = json.dumps(body).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(payload)),
        }
        if identity_header is not None:
            headers[IDENTITY_HEADER] = identity_header
        connection.request("POST", path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
    finally:
        connection.close()
    return _answer_of(response.status, raw)


def _post_until_answered(
    base_url: str,
    path: str,
    body: Mapping[str, object],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    identity_header: str | None = None,
) -> ChatAppAnswer | SendResult:
    """POST until the chat app gives an answer that is not a not-ready or not-found one.

    The 503 and 404 answers are retried within their windows; a connection that cannot be
    made, a request dropped after the connect, and a window that ran out come back as the
    ``SendResult`` they mean. Anything else is the chat app's answer, the caller's to read.
    """
    started_at = clock()
    unknown_since: float | None = None
    while True:
        try:
            answer = post_json(base_url, path, body, identity_header)
        except ChatAppUnreachableError as exc:
            return SendResult(Outcome.UNREACHABLE, str(exc))
        except (OSError, http.client.HTTPException) as exc:
            return SendResult(
                Outcome.REFUSED, f"the chat app dropped the request: {exc}"
            )
        if answer.status == 503:
            if clock() - started_at >= NOT_READY_RETRY_WINDOW_SECONDS:
                return SendResult(Outcome.REFUSED, answer.detail)
            sleep(NOT_READY_RETRY_INTERVAL_SECONDS)
            continue
        if answer.status == 404:
            if unknown_since is None:
                unknown_since = clock()
            if clock() - unknown_since >= UNKNOWN_RETRY_WINDOW_SECONDS:
                return SendResult(Outcome.NOT_FOUND, answer.detail)
            sleep(UNKNOWN_RETRY_INTERVAL_SECONDS)
            continue
        return answer


def send_through_chat_app(
    base_url: str,
    chat_id: str,
    text: str,
    message_id: str,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    identity_header: str | None = None,
) -> SendResult:
    """Post the message to the chat app's send route, retrying the not-ready answers, and report how it ended.

    ``identity_header`` is the ``X-Imbue-Identity`` value of the request this send passes on, so the message is
    said by whoever made that request; None sends it as the owner's.
    """
    path = f"/api/chats/{urllib.parse.quote(chat_id, safe='')}/message"
    body = {"message": text, "message_id": message_id}
    answer = _post_until_answered(base_url, path, body, clock, sleep, identity_header)
    if isinstance(answer, SendResult):
        return answer
    if 200 <= answer.status < 300:
        return SendResult(Outcome.DELIVERED, "")
    if answer.kind == INPUT_BLOCKED_KIND:
        return SendResult(Outcome.BLOCKED, answer.detail)
    return SendResult(Outcome.REFUSED, answer.detail)


def is_agent_upgrade_on(cwd: Path) -> bool:
    """Whether the template's update settings under ``cwd`` leave the rewrite of agents' files on, as it is
    unless ``upgrade_agents`` is false; a file that cannot be read leaves it on, noted on stderr."""
    path = cwd / UPDATES_CONFIG_PATH
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        print(
            f"Could not read {path} ({exc}); updating the agent's files",
            file=sys.stderr,
        )
        return True
    is_on = settings.get(UPGRADE_AGENTS_KEY, True)
    if not isinstance(is_on, bool):
        print(
            f"{UPGRADE_AGENTS_KEY} in {path} is neither true nor false; updating the agent's files",
            file=sys.stderr,
        )
        return True
    return is_on


def interrupt_request(cwd: Path) -> dict[str, object]:
    """The interrupt route's request: ``INTERRUPT_REQUEST``, asking it to rewrite the agent's files unless the
    template's update settings under ``cwd`` turn that off."""
    if is_agent_upgrade_on(cwd):
        return {**INTERRUPT_REQUEST, UPGRADE_AGENT_FILES_FIELD: True}
    return dict(INTERRUPT_REQUEST)


def interrupt_through_chat_app(
    base_url: str,
    chat_id: str,
    request_body: Mapping[str, object],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> SendResult:
    """Post ``request_body`` to the chat app's interrupt route, which restarts the chat's agent, and report how
    it ended; a restart that left the agent's files as they were says why in the delivered result's detail."""
    path = f"/api/chats/{urllib.parse.quote(chat_id, safe='')}/interrupt"
    answer = _post_until_answered(base_url, path, request_body, clock, sleep)
    if isinstance(answer, SendResult):
        return answer
    if 200 <= answer.status < 300:
        return SendResult(Outcome.DELIVERED, _agent_files_left(answer))
    # Only the route's resend of the queue fails with a ``kind``, and it runs after the restart.
    if answer.kind == INPUT_BLOCKED_KIND:
        return SendResult(Outcome.BLOCKED, answer.detail)
    if answer.kind:
        return SendResult(
            Outcome.REFUSED,
            f"the chat was restarted, but resending what was queued for it failed: {answer.detail}",
        )
    return SendResult(Outcome.REFUSED, answer.detail)


def _agent_files_left(answer: ChatAppAnswer) -> str:
    """Why a restart left the agent's files as they were, from its answer; empty when it did not."""
    if not isinstance(answer.body, dict):
        return ""
    left = AGENT_FILES_LEFT.get(str(answer.body.get(AGENT_FILES_FIELD)))
    if left is None:
        return ""
    detail = str(answer.body.get(AGENT_FILES_DETAIL_FIELD) or "")
    return f"its agent files {left}" + (f": {detail}" if detail else "")


def create_request_body(request: CreateRequest) -> dict[str, object]:
    """The JSON the create route is posted: the chat app's ``CreateChatRequest``, which forbids
    unknown fields, so a test there pins these keys against it."""
    return {
        "name": request.name,
        "message": request.message,
        "labels": dict(request.labels),
        WAIT_FIELD: True,
    }


def create_through_chat_app(
    base_url: str,
    request: CreateRequest,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> CreatedChat | SendResult:
    """Post the create to the chat app and wait for its verdict: the chat, or how it was not made.

    The route is asked to answer only once the create has finished, so the read blocks for
    as long as ``mngr create`` takes (the connect timeout alone bounds an unreachable app),
    and a 2xx means the chat runs.
    """
    answer = _post_until_answered(
        base_url, CREATE_CHAT_PATH, create_request_body(request), clock, sleep
    )
    if isinstance(answer, SendResult):
        return answer
    if answer.status == 400 and WAIT_FIELD in answer.detail:
        # The route predates these fields (a chat app not yet restarted after an update):
        # its refusal names the field it does not know, and mngr makes the chat instead.
        return SendResult(Outcome.NOT_FOUND, answer.detail)
    if not 200 <= answer.status < 300:
        return SendResult(Outcome.REFUSED, answer.detail)
    if not isinstance(answer.body, dict) or not isinstance(
        answer.body.get("chat_id"), str
    ):
        return SendResult(
            Outcome.REFUSED, "the chat app created the chat but named no chat id"
        )
    return CreatedChat(
        chat_id=answer.body["chat_id"],
        name=str(answer.body.get("name") or ""),
        display_name=str(answer.body.get("display_name") or ""),
    )


class CreateRequest:
    """What ``--create`` asks for: the chat's name, labels, and message."""

    def __init__(self, name: str, message: str, labels: Mapping[str, str]) -> None:
        self.name = name
        self.message = message
        self.labels = dict(labels)


class RecurrenceRequest:
    """What ``--recurrence-key`` asks of ``newRecurrence``: the key, the recipe, the opening message, and the call's terms."""

    def __init__(
        self,
        key: str,
        title: str,
        template: str,
        labels: Mapping[str, str],
        opening_message: str,
        request_id: str,
        is_interrupting: bool,
        account: str | None,
        adopt_chat_id: str | None,
    ) -> None:
        self.key = key
        self.title = title
        self.template = template
        self.labels = dict(labels)
        self.opening_message = opening_message
        self.request_id = request_id
        self.is_interrupting = is_interrupting
        self.account = account
        self.adopt_chat_id = adopt_chat_id


def recurrence_request_path(key: str) -> str:
    """The route of ``newRecurrence`` for the key, which goes into the path as it is: no character a key may
    hold needs escaping there."""
    return f"{RECURRING_CHATS_PATH}/{key}/recurrences"


def recurrence_request_body(request: RecurrenceRequest) -> dict[str, object]:
    """The JSON ``newRecurrence``'s route is posted; a test in the chat app pins these keys against the route's
    model."""
    return {
        "recipe": {
            "title": request.title,
            "template": request.template,
            "labels": dict(request.labels),
        },
        "opening_message": request.opening_message,
        "request_id": request.request_id,
        "interrupt": request.is_interrupting,
        "account": request.account,
        "adopt_chat_id": request.adopt_chat_id,
    }


def _start_recurrence(
    base_url: str,
    request: RecurrenceRequest,
    post: Callable[[str, str, Mapping[str, object]], ChatAppAnswer],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    """Make the call of ``newRecurrence``, every attempt with the same body, and print its answer.

    Once an attempt was dropped after its request was sent, the call may have
    started, and a 2 would tell the caller that nothing started, which it would then start another
    way; so from then on only an answer ends the call. A failed connect and a 503 are repeated too, with no bound but the
    caller's own, and a 404 leaves the call with no answer to print.
    """
    path = recurrence_request_path(request.key)
    body = recurrence_request_body(request)
    started_at = clock()
    is_any_attempt_dropped = False
    while True:
        try:
            answer = post(base_url, path, body)
        except ChatAppUnreachableError as exc:
            if not is_any_attempt_dropped:
                print(
                    f"The chat app cannot take the recurrence: {exc}", file=sys.stderr
                )
                return EXIT_RECURRENCE_NOT_TAKEN
            print(
                f"The chat app is not back since it dropped the recurrence's request: {exc}",
                file=sys.stderr,
            )
            sleep(DROPPED_RETRY_INTERVAL_SECONDS)
            continue
        except (OSError, http.client.HTTPException) as exc:
            is_any_attempt_dropped = True
            print(
                f"The chat app dropped the recurrence's request, which is repeated: {exc}",
                file=sys.stderr,
            )
            sleep(DROPPED_RETRY_INTERVAL_SECONDS)
            continue
        if answer.status == 404:
            if is_any_attempt_dropped:
                return _end_a_recurrence_with_no_answer_to_print(answer.detail)
            print(
                f"The chat app has no route for recurrences: {answer.detail}",
                file=sys.stderr,
            )
            return EXIT_RECURRENCE_NOT_TAKEN
        if answer.status == 503:
            if (
                not is_any_attempt_dropped
                and clock() - started_at >= NOT_READY_RETRY_WINDOW_SECONDS
            ):
                return _end_a_recurrence_with_no_answer_to_print(answer.detail)
            sleep(NOT_READY_RETRY_INTERVAL_SECONDS)
            continue
        return _print_recurrence_answer(answer)


def _print_recurrence_answer(answer: ChatAppAnswer) -> int:
    """Print the answer as the route gave it, on one line, and exit with its outcome's status; an answer with no
    ``outcome`` this script knows is no answer to print."""
    outcome = answer.body.get("outcome") if isinstance(answer.body, dict) else None
    status = (
        EXIT_BY_RECURRENCE_OUTCOME.get(outcome) if isinstance(outcome, str) else None
    )
    if status is None:
        return _end_a_recurrence_with_no_answer_to_print(answer.detail)
    print(json.dumps(answer.body))
    return status


def _end_a_recurrence_with_no_answer_to_print(detail: str) -> int:
    """With no answer to print, the script exits 1 with nothing on stdout, never 2,
    which would tell the caller that nothing started, behind a call that may yet start."""
    print(f"The chat app gave the recurrence no answer: {detail}", file=sys.stderr)
    return EXIT_FAILED


def _run_mngr(
    argv_before_file: list[str],
    text: str | None,
    argv_after_file: list[str],
    capture_stdout: bool,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str] | None:
    """Run ``mngr``, with ``text`` in a file named by ``--message-file``; None when there is no ``mngr`` to run.

    ``text`` of None runs mngr with no message at all, for a create that seeds none.
    """
    message_path: str | None = None
    if text is not None:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".md", delete=False
        ) as message_file:
            message_file.write(text)
            message_path = message_file.name
    message_argv = [] if message_path is None else ["--message-file", message_path]
    try:
        return subprocess.run(
            [*argv_before_file, *message_argv, *argv_after_file],
            check=False,
            cwd=cwd,
            stdout=subprocess.PIPE if capture_stdout else None,
            text=True,
        )
    except FileNotFoundError as exc:
        print(f"The backoff could not run `mngr`: {exc}", file=sys.stderr)
        return None
    finally:
        if message_path is not None:
            os.unlink(message_path)


def _script_exit_for_mngr_exit(returncode: int) -> int:
    """A backoff ``mngr`` run's status in THIS script's vocabulary: 0 landed, 7 landed behind a
    dialog, 1 for every other way it did not.

    mngr has statuses this script's does not, and one of them collides: mngr exits 2 on a
    timeout, while 2 from this script means it never ran or never understood the request
    (python's on a missing file, argparse's on an argument an older copy lacks). A caller
    reads that 2 as "this template has no such script" and runs its own ``mngr`` instead --
    so passing mngr's own 2 through would answer a timed-out create with a second create.
    mngr's account of the failure still reaches the caller on stderr either way.
    """
    if returncode in (EXIT_DELIVERED, EXIT_DELIVERED_BUT_BLOCKED):
        return returncode
    return EXIT_FAILED


def _members_listing_argv(chat_id: str) -> list[str]:
    """The ``mngr list`` of the chat's members, one ``id|chat_seq|archived_at`` line each.

    The template format, not ``--format json``, and the local provider: inside a workspace
    every agent is the local provider's, and a label an agent lacks renders empty.
    """
    return [
        "mngr",
        "list",
        "--provider",
        "local",
        "--include",
        f"labels.chat_id == {json.dumps(chat_id)}",
        "--format",
        "{id}|{labels.chat_seq}|{labels.archived_at}",
    ]


class _ActiveAgentUnknownError(Exception):
    """mngr's listing of a chat's members cannot say which agent is taking its messages."""


def _find_active_agent_id(chat_id: str, cwd: Path | None) -> str:
    """The id of the agent taking the chat's messages, for the backoffs to address.

    Every agent a chat moved to carries the chat's id as its ``chat_id`` label, and so does
    each agent it archived; the active one is the member with the highest ``chat_seq`` that
    is not archived. No member at all is a chat that never moved, whose agent is the one its
    id names. Raises ``_ActiveAgentUnknownError`` when the listing names no one agent: it
    could not be run or read, every member it shows is archived, or two unarchived members
    share the highest ``chat_seq``.
    """
    completed = _run_mngr(
        _members_listing_argv(chat_id), None, [], capture_stdout=True, cwd=cwd
    )
    if completed is None:
        raise _ActiveAgentUnknownError("there is no `mngr` to list the chat's agents")
    if completed.returncode != 0:
        raise _ActiveAgentUnknownError(
            f"`mngr list` exited with code {completed.returncode}"
        )
    lines = completed.stdout.splitlines()
    if not lines:
        # No agent carries the chat's label, so it never changed agent and is its own first.
        return chat_id
    unarchived_by_seq: dict[int, list[str]] = {}
    for line in lines:
        fields = [field.strip() for field in line.split("|")]
        if len(fields) != 3 or not fields[0]:
            raise _ActiveAgentUnknownError(
                f"`mngr list` printed a line that is not an agent's id|chat_seq|archived_at: {line!r}"
            )
        agent_id, seq, archived_at = fields
        if archived_at:
            continue
        if not seq.isdecimal():
            raise _ActiveAgentUnknownError(
                f"agent {agent_id} has no readable chat_seq ({seq!r}) and is not archived"
            )
        unarchived_by_seq.setdefault(int(seq), []).append(agent_id)
    if not unarchived_by_seq:
        raise _ActiveAgentUnknownError(
            "every agent `mngr list` shows for the chat is archived"
        )
    highest_seq = max(unarchived_by_seq)
    match unarchived_by_seq[highest_seq]:
        case [active_agent_id]:
            return active_agent_id
        case tied_agent_ids:
            raise _ActiveAgentUnknownError(
                f"agents {', '.join(tied_agent_ids)} share chat_seq {highest_seq}, "
                "and none of them is archived"
            )


def _backoff_agent_id(chat_id: str, cwd: Path | None) -> str | None:
    """The agent a backoff addresses for the chat; None, said on stderr, when there is none to name."""
    try:
        return _find_active_agent_id(chat_id, cwd)
    except _ActiveAgentUnknownError as exc:
        print(
            f"The backoff cannot tell which agent is taking chat {chat_id}'s messages, "
            f"so it did nothing: {exc}",
            file=sys.stderr,
        )
        return None


def send_through_mngr(agent_id: str, text: str, cwd: Path | None = None) -> int:
    """The backoff: ``mngr message --start`` to the chat's active agent, its verdict in this script's codes.

    ``EXIT_CHAT_GONE`` when mngr has no agent by that id: it then exits 0 having sent nothing
    (its ``--on-error`` default is ``continue``), and only the missing ``message_sent`` event
    tells that apart from a delivery. mngr's reason for a failed or blocked send is a
    ``message_error`` event in that output, so it is passed on to stderr.
    """
    completed = _run_mngr(
        ["mngr", "message", agent_id, "--start"],
        text,
        ["--format", "jsonl"],
        capture_stdout=True,
        cwd=cwd,
    )
    if completed is None:
        return EXIT_FAILED
    for error in _jsonl_events(completed.stdout, MESSAGE_ERROR_EVENT):
        print(
            f"`mngr message` to {error.get('agent')}: {error.get('error')}",
            file=sys.stderr,
        )
    if completed.returncode == EXIT_DELIVERED and not _jsonl_events(
        completed.stdout, MESSAGE_SENT_EVENT
    ):
        print(f"`mngr message` found no agent with id {agent_id}", file=sys.stderr)
        return EXIT_CHAT_GONE
    return _script_exit_for_mngr_exit(completed.returncode)


def restart_through_mngr(agent_id: str) -> int:
    """The backoff: ``mngr start --restart --no-resume`` on the chat's active agent, its verdict in this script's codes.

    ``EXIT_CHAT_GONE`` when mngr matched no agent by that id, which it answers with exit 0
    and no ``start_result`` event.
    """
    completed = _run_mngr(
        ["mngr", "start", agent_id, "--restart", "--no-resume", "--format", "jsonl"],
        None,
        [],
        capture_stdout=True,
    )
    if completed is None:
        return EXIT_FAILED
    if completed.returncode == EXIT_DELIVERED and not _jsonl_events(
        completed.stdout, START_RESULT_EVENT
    ):
        print(f"`mngr start` found no agent with id {agent_id}", file=sys.stderr)
        return EXIT_CHAT_GONE
    return _script_exit_for_mngr_exit(completed.returncode)


def _jsonl_events(stdout: str, event_type: str) -> list[dict[str, object]]:
    """The events of one type in an ``mngr --format jsonl`` run's stdout, skipping lines that are not JSON objects."""
    events: list[dict[str, object]] = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("event") == event_type:
            events.append(event)
    return events


def _created_agent_id(create_stdout: str) -> str:
    """The agent id from ``mngr create --format jsonl``'s ``created`` event; '' when it named none."""
    for event in _jsonl_events(create_stdout, "created"):
        agent_id = event.get("agent_id")
        if isinstance(agent_id, str):
            return agent_id
    return ""


def create_through_mngr(request: CreateRequest) -> int:
    """The backoff: a plain ``mngr create --template chat`` in the workspace, printing the same JSON line.

    The workspace's own create defaults bind the chat to the default account and harness,
    as they do for every create here that names neither. ``user_created`` puts the chat in
    the OOM band the chat app's own creates get.
    """
    argv = ["mngr", "create", *([request.name] if request.name else [])]
    argv += ["--template", "chat", "--no-connect", "--label", "user_created=true"]
    for key, value in request.labels.items():
        argv += ["--label", f"{key}={value}"]
    completed = _run_mngr(
        argv, request.message or None, ["--format", "jsonl"], capture_stdout=True
    )
    if completed is None:
        return EXIT_FAILED
    if completed.returncode != 0:
        return _script_exit_for_mngr_exit(completed.returncode)
    chat_id = _created_agent_id(completed.stdout)
    if not chat_id:
        # The chat is made -- mngr exited 0 -- so this is not a failure, but the JSON line
        # below is the caller's only handle on it and it is about to carry an empty id.
        print(
            "`mngr create` named no chat in its output; the chat exists but its id is unknown",
            file=sys.stderr,
        )
    created = CreatedChat(chat_id=chat_id, name=request.name, display_name=request.name)
    print(created.as_json_line())
    return EXIT_DELIVERED


def _read_message(
    parser: argparse.ArgumentParser, args: argparse.Namespace, stdin: IO[str]
) -> str:
    if args.message is not None:
        return args.message
    if args.message_file is not None:
        return Path(args.message_file).read_text(encoding="utf-8")
    if stdin.isatty():
        if args.recurrence_key is None and (args.create or args.interrupt):
            # A create needs no first message (the chat then just opens), nor a restart a
            # message to follow it; a recurrence's opening message is required.
            return ""
        parser.error(
            "no message given (use -m, --message-file, or pipe the text on stdin)"
        )
    return stdin.read()


def _parse_labels(
    parser: argparse.ArgumentParser, raw_labels: list[str]
) -> dict[str, str]:
    labels: dict[str, str] = {}
    for raw in raw_labels:
        key, separator, value = raw.partition("=")
        if not separator or not key:
            parser.error(f"--label takes NAME=VALUE, not {raw!r}")
        labels[key] = value
    return labels


class _Parser(argparse.ArgumentParser):
    """argparse's parser, with the status its usage errors exit with held in ``usage_error_status``: argparse's
    own 2, which ``main`` sets to 1 before it parses arguments that name ``--recurrence-key``. For a recurrence 2
    means the chat app cannot take the call, and the caller gives the update a chat of its own."""

    usage_error_status: int = 2

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(self.usage_error_status, f"{self.prog}: error: {message}\n")


def _names_a_recurrence_key(arguments: list[str]) -> bool:
    """Whether ``--recurrence-key`` is among the arguments, spelled out or cut short as argparse allows, with or
    without its value."""
    finder = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    finder.add_argument("--recurrence-key")
    try:
        found, _others = finder.parse_known_args(arguments)
    except argparse.ArgumentError:
        return True
    return found.recurrence_key is not None


def _build_parser() -> _Parser:
    parser = _Parser(
        description=(
            "Send a message to a chat through the chat app, falling back to `mngr message` only when the "
            "chat app cannot take it; or, with --create, make a new chat there; or, with --recurrence-key, "
            "start a recurring chat's next recurrence there."
        ),
    )
    parser.add_argument(
        "chat_id",
        nargs="?",
        help="The chat's id ($MINDS_CHAT_ID, or the id of an agent that is its own chat); never a name.",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "-m",
        "--message",
        help="The message text; with --recurrence-key, the recurrence's opening message, sent as written.",
    )
    source.add_argument("--message-file", help="A file whose contents are the message.")
    parser.add_argument(
        "--browser-fleet",
        action="store_true",
        help="Mark the message as a browser-fleet nudge, rendered as a collapsed 'Browser fleet' chip in the chat.",
    )
    # CLEANUP: drop this alias once update-self's floor, the oldest release the app updates from,
    # passes --browser-fleet itself: an update from an older release runs this script while the
    # browser app, until the update restarts it, still passes --system.
    parser.add_argument(
        "--system", dest="browser_fleet", action="store_true", help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--is-stopped",
        action="store_true",
        help="Send nothing: exit 0 when the chat app lists the chat and all its agents as stopped on purpose, "
        "else 1.",
    )
    parser.add_argument(
        "--interrupt",
        action="store_true",
        help="Restart the chat's agent first (ending any turn in progress; its conversation carries over), "
        "rewriting its mngr-written files with the workspace's mngr, then send the message, if one is given. "
        "With --recurrence-key: stop a busy recurrence and replace it, rather than be refused.",
    )
    create = parser.add_argument_group("creating a chat")
    create.add_argument(
        "--create",
        action="store_true",
        help="Create a new chat (no chat id) whose first message is the one given, and print its id as JSON.",
    )
    create.add_argument(
        "--name",
        default="",
        help="The new chat's name; the chat app mints one when absent. With --recurrence-key: the recipe's "
        "title.",
    )
    create.add_argument(
        "--label",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="A label for the new chat's agent (auto_open=true surfaces its window); with --recurrence-key, "
        "one of the recipe's labels; repeatable.",
    )
    recurrence = parser.add_argument_group(
        "starting a recurring chat's next recurrence"
    )
    recurrence.add_argument(
        "--recurrence-key",
        metavar="KEY",
        help="Start the next recurrence of the recurring chat under this key, through the chat app, "
        "and print its answer as JSON.",
    )
    recurrence.add_argument(
        "--template",
        metavar="NAME",
        help=f"The create template of the recurrence's agent; {DEFAULT_RECURRENCE_TEMPLATE} when absent.",
    )
    recurrence.add_argument(
        "--account",
        metavar="ID",
        help="The account the recurrence runs on; the chat's own when absent.",
    )
    recurrence.add_argument(
        "--adopt-chat",
        metavar="CHAT_ID",
        help="An existing ordinary chat to enter under the key, when the key has no chat yet.",
    )
    recurrence.add_argument(
        "--request-id",
        metavar="ID",
        help="The call's own id, which makes a repeat of it get the first one's answer; minted once for "
        "this run when absent.",
    )
    return parser


def _validate_mode(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.recurrence_key is not None:
        if args.chat_id is not None:
            parser.error(
                "--recurrence-key names its chat by the key; it takes no chat id"
            )
        if args.create or args.is_stopped:
            parser.error("--recurrence-key is a mode of its own; give no --create or --is-stopped")
        if args.browser_fleet:
            parser.error(
                "--browser-fleet marks a message to an existing chat; it does not apply to "
                "--recurrence-key"
            )
        return
    if (
        args.template is not None
        or args.account is not None
        or args.adopt_chat is not None
        or args.request_id is not None
    ):
        parser.error(
            "--template, --account, --adopt-chat and --request-id apply only with --recurrence-key"
        )
    if args.create:
        if args.is_stopped:
            parser.error("--create and --is-stopped are two modes; give one")
        if args.chat_id is not None:
            parser.error("--create makes a new chat; it takes no chat id")
        if args.browser_fleet or args.interrupt:
            parser.error(
                "--browser-fleet and --interrupt act on an existing chat; they do not apply to --create"
            )
        return
    if args.chat_id is None:
        parser.error(
            "a chat id is required (or --create to make a new chat, or --recurrence-key)"
        )
    if args.name or args.label:
        parser.error("--name and --label apply only with --create or --recurrence-key")
    if args.is_stopped and (
        args.message is not None
        or args.message_file is not None
        or args.browser_fleet
        or args.interrupt
    ):
        parser.error("--is-stopped sends nothing; it takes only a chat id")


def send(
    chat_id: str,
    text: str,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    cwd: Path | None = None,
) -> int:
    """Send ``text`` to the chat, through the chat app or else ``mngr message``; returns the exit code.

    The codes are this script's: delivered, delivered but blocked on a dialog, failed, or
    the chat is gone. What happened is printed, as the script prints it. ``cwd`` is the repo
    root the app registry is read from and ``mngr`` runs in, the current directory by default.
    """
    resolved_environ = os.environ if environ is None else environ
    resolved_cwd = Path.cwd() if cwd is None else cwd
    base_url = chat_app_url(resolved_environ, resolved_cwd)
    result = send_through_chat_app(
        base_url, chat_id, text, uuid.uuid4().hex, clock, sleep
    )
    match result.outcome:
        case Outcome.DELIVERED:
            print(f"Sent to chat {chat_id} through the chat app")
            return EXIT_DELIVERED
        case Outcome.BLOCKED:
            print(
                f"Delivered to chat {chat_id}, but its input is blocked: {result.detail}",
                file=sys.stderr,
            )
            return EXIT_DELIVERED_BUT_BLOCKED
        case Outcome.REFUSED:
            print(
                f"The chat app refused the message for chat {chat_id}: {result.detail}",
                file=sys.stderr,
            )
            return EXIT_FAILED
        case Outcome.UNREACHABLE | Outcome.NOT_FOUND:
            # The chat app cannot take this message, so mngr delivers it.
            print(
                f"Falling back to `mngr message` for chat {chat_id}: {result.detail}",
                file=sys.stderr,
            )
            agent_id = _backoff_agent_id(chat_id, resolved_cwd)
            if agent_id is None:
                return EXIT_FAILED
            return _backoff_verdict(
                send_through_mngr(agent_id, text, resolved_cwd), result.outcome
            )
        case _ as unreachable:
            assert_never(unreachable)


def _backoff_verdict(returncode: int, chat_app_outcome: Outcome) -> int:
    """A backoff ``mngr`` run's status, except that a missing agent is a gone chat only when the
    chat app said it does not know the chat either.

    Only the chat app knows which chats exist: the agent addressed was chosen from mngr's
    labels, which only mirror the chat's record, so mngr not having it says nothing about the
    chat itself.
    """
    if returncode == EXIT_CHAT_GONE and chat_app_outcome is Outcome.UNREACHABLE:
        return EXIT_FAILED
    return returncode


def _interrupt(
    chat_id: str,
    text: str,
    environ: Mapping[str, str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    cwd = Path.cwd()
    base_url = chat_app_url(environ, cwd)
    result = interrupt_through_chat_app(
        base_url, chat_id, interrupt_request(cwd), clock, sleep
    )
    match result.outcome:
        case Outcome.DELIVERED:
            print(f"Restarted chat {chat_id} through the chat app")
            if result.detail:
                print(f"Chat {chat_id} restarted, but {result.detail}", file=sys.stderr)
            return (
                send(chat_id, text, environ, clock, sleep) if text else EXIT_DELIVERED
            )
        case Outcome.BLOCKED:
            print(
                f"Restarted chat {chat_id} through the chat app and resent what was queued for it, "
                f"but its input is blocked: {result.detail}",
                file=sys.stderr,
            )
            return (
                send(chat_id, text, environ, clock, sleep)
                if text
                else EXIT_DELIVERED_BUT_BLOCKED
            )
        case Outcome.REFUSED:
            print(
                f"Restarting chat {chat_id} through the chat app did not finish: {result.detail}",
                file=sys.stderr,
            )
            return EXIT_FAILED
        case Outcome.UNREACHABLE | Outcome.NOT_FOUND:
            # The chat app cannot take the restart, so mngr does it and carries the message too.
            print(
                f"Falling back to `mngr start --restart` for chat {chat_id}: {result.detail}",
                file=sys.stderr,
            )
            agent_id = _backoff_agent_id(chat_id, None)
            if agent_id is None:
                return EXIT_FAILED
            returncode = _backoff_verdict(
                restart_through_mngr(agent_id), result.outcome
            )
            if returncode != EXIT_DELIVERED or not text:
                return returncode
            return _backoff_verdict(send_through_mngr(agent_id, text), result.outcome)
        case _ as unreachable:
            assert_never(unreachable)


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    stdin: IO[str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    post: Callable[[str, str, Mapping[str, object]], ChatAppAnswer] = post_json,
) -> int:
    parser = _build_parser()
    arguments = sys.argv[1:] if argv is None else argv
    if _names_a_recurrence_key(arguments):
        parser.usage_error_status = EXIT_FAILED
    args = parser.parse_args(arguments)
    _validate_mode(parser, args)
    resolved_environ = os.environ if environ is None else environ
    resolved_stdin = sys.stdin if stdin is None else stdin
    if args.is_stopped:
        return (
            EXIT_CHAT_STOPPED
            if is_chat_stopped(chat_app_url(resolved_environ, Path.cwd()), args.chat_id)
            else EXIT_CHAT_NOT_STOPPED
        )
    if args.recurrence_key is not None:
        return _run_recurrence_mode(
            parser, args, resolved_environ, resolved_stdin, post, clock, sleep
        )
    text = _read_message(parser, args, resolved_stdin)
    if args.browser_fleet:
        text = wrap_browser_fleet_nudge(text)
    if args.create:
        request = CreateRequest(
            name=args.name,
            message=text,
            labels=_parse_labels(parser, args.label),
        )
        return _create(
            chat_app_url(resolved_environ, Path.cwd()), request, clock, sleep
        )
    if args.interrupt:
        return _interrupt(args.chat_id, text, resolved_environ, clock, sleep)
    return send(args.chat_id, text, resolved_environ, clock, sleep)


def _run_recurrence_mode(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    environ: Mapping[str, str],
    stdin: IO[str],
    post: Callable[[str, str, Mapping[str, object]], ChatAppAnswer],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    if not RECURRENCE_KEY_PATTERN.fullmatch(args.recurrence_key):
        print(
            f"--recurrence-key {args.recurrence_key!r} is not a key: a key is 1 to "
            f"{MAX_RECURRENCE_KEY_LENGTH} lower-case letters, digits, and the characters "
            "':', '-', '_' and '.'",
            file=sys.stderr,
        )
        return EXIT_FAILED
    request = RecurrenceRequest(
        key=args.recurrence_key,
        title=args.name,
        template=DEFAULT_RECURRENCE_TEMPLATE
        if args.template is None
        else args.template,
        labels=_parse_labels(parser, args.label),
        opening_message=_read_message(parser, args, stdin),
        request_id=uuid.uuid4().hex if args.request_id is None else args.request_id,
        is_interrupting=args.interrupt,
        account=args.account,
        adopt_chat_id=args.adopt_chat,
    )
    return _start_recurrence(
        chat_app_url(environ, Path.cwd()), request, post, clock, sleep
    )


def _create(
    base_url: str,
    request: CreateRequest,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    result = create_through_chat_app(base_url, request, clock, sleep)
    if isinstance(result, CreatedChat):
        print(result.as_json_line())
        return EXIT_DELIVERED
    match result.outcome:
        case Outcome.REFUSED | Outcome.BLOCKED | Outcome.DELIVERED:
            print(
                f"The chat app did not create the chat: {result.detail}",
                file=sys.stderr,
            )
            return EXIT_FAILED
        case Outcome.UNREACHABLE | Outcome.NOT_FOUND:
            # No chat app to make the chat, or one from before the route: mngr makes it.
            print(f"Falling back to `mngr create`: {result.detail}", file=sys.stderr)
            return create_through_mngr(request)
        case _ as unreachable:
            assert_never(unreachable)
