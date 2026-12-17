"""The shell's notifications route against inboxes it really reaches: the inbox app's own program, run over a
temporary data directory with every case of its contract replayed through the route, and a stand-in that hangs past
the route's answer timeout. The route's behaviour against stand-ins answering at once is pinned by
``workspace_notifications_route_test.py``."""

import os
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import httpx
import pytest
from flask.testing import FlaskClient
from inbox_app.contract_cases import CallSide
from inbox_app.contract_cases import ContractAnswer
from inbox_app.contract_cases import ContractCases
from inbox_app.contract_cases import ContractRequest
from inbox_app.contract_cases import ContractSequence
from inbox_app.contract_cases import format_settings_toml
from inbox_app.contract_cases import load_contract_cases
from inbox_app.contract_cases import replay_sequence
from inbox_app.server import SETTINGS_FILE_NAME

from imbue.app_sdk.identity import RequestIdentity
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.shell.testing import hung_inbox_app
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import notifications_route_path
from imbue.system_interface.shell.testing import shell_over_inbox
from imbue.system_interface.testing import find_free_port
from imbue.system_interface.testing import serve_app
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

# How long the hung stand-in holds a call before it gives up, should a test fail before releasing it.
_HUNG_INBOX_LIMIT_SECONDS: Final[float] = 30.0
_OWNER: Final[RequestIdentity] = RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com")


@pytest.mark.timeout(30)
def test_the_route_gives_an_inbox_that_has_hung_ten_seconds_before_it_is_unavailable(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    released = threading.Event()
    with serve_app(hung_inbox_app(released, _HUNG_INBOX_LIMIT_SECONDS)) as served:
        client = shell_over_inbox(tmp_path, broadcaster, served.http_url).test_client()
        started = time.monotonic()
        try:
            response = client.get(notifications_route_path("v1", "entries"))
            elapsed = time.monotonic() - started
        finally:
            released.set()

    assert (response.status_code, response.get_json()["code"]) == (503, "INBOX_UNAVAILABLE")
    # Long enough for an inbox busy with a large listing, and well within a client's 15-second poll.
    assert 10.0 <= elapsed < 14.0


# The inbox's contract cases, replayed against the real inbox app with the owner's calls through the route.

_INBOX_APP_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[3] / "inbox"
_INBOX_APP_PROGRAM: Final[Path] = Path(sys.executable).parent / "inbox-app"
_INBOX_START_LIMIT_SECONDS: Final[float] = 15.0
_INBOX_STOP_LIMIT_SECONDS: Final[float] = 5.0
_SENDER_CALL_TIMEOUT_SECONDS: Final[float] = 5.0
# Above the app's start limit and both stop limits, so a slow start fails with its own message, not pytest's.
_RUNNING_INBOX_TEST_TIMEOUT_SECONDS: Final[float] = 30.0
_CONTRACT_CASES: Final[ContractCases] = load_contract_cases(_INBOX_APP_DIRECTORY / "contract" / "v1" / "cases.json")


def _is_inbox_healthy(inbox_url: str) -> bool:
    try:
        return httpx.get(f"{inbox_url}/api/health", timeout=0.5).status_code == 200
    except httpx.HTTPError:
        return False


@contextmanager
def _running_inbox_app(data_directory: Path, log_path: Path) -> Generator[str, None, None]:
    """Run the inbox app's own program over ``data_directory`` on a free loopback port until the block ends, its
    output in ``log_path``; yields its URL."""
    port = find_free_port()
    inbox_url = f"http://127.0.0.1:{port}"
    environment = {
        **os.environ,
        "INBOX_APP_HOST": "127.0.0.1",
        "INBOX_APP_PORT": str(port),
        "INBOX_DATA_DIR": str(data_directory),
    }
    with log_path.open("w") as log:
        process = subprocess.Popen([str(_INBOX_APP_PROGRAM)], env=environment, stdout=log, stderr=subprocess.STDOUT)
    try:
        wait_for(
            lambda: _is_inbox_healthy(inbox_url),
            timeout=_INBOX_START_LIMIT_SECONDS,
            poll_interval=0.05,
            error_message=f"The inbox app did not come up at {inbox_url}; its output is in {log_path}",
        )
        yield inbox_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=_INBOX_STOP_LIMIT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=_INBOX_STOP_LIMIT_SECONDS)


def _send_owner_calls_through_the_shell(call: ContractRequest, inbox_url: str, shell: FlaskClient) -> ContractAnswer:
    """Send one contract call: a sender's to the inbox app itself, as a program inside the workspace sends it, and
    an owner's to the shell's route, as each client sends it."""
    content_type = None if call.body_text is None else "application/json"
    if call.side is CallSide.SENDER:
        response = httpx.request(
            call.method,
            f"{inbox_url}{call.app_path}",
            params=call.query,
            content=call.body_text,
            headers={**call.headers, **({} if content_type is None else {"Content-Type": content_type})},
            timeout=_SENDER_CALL_TIMEOUT_SECONDS,
        )
        is_json = response.headers.get("Content-Type", "").startswith("application/json")
        return ContractAnswer(status=response.status_code, body=response.json() if is_json else None)
    shell_response = shell.open(
        notifications_route_path(call.version, call.operation),
        method=call.method,
        query_string=call.query,
        data=call.body_text,
        content_type=content_type,
        headers=call.headers,
    )
    return ContractAnswer(status=shell_response.status_code, body=shell_response.get_json(silent=True))


@pytest.mark.timeout(_RUNNING_INBOX_TEST_TIMEOUT_SECONDS, func_only=False)
@pytest.mark.parametrize("sequence", _CONTRACT_CASES.sequences, ids=lambda sequence: sequence.name)
def test_the_inbox_app_answers_the_contract_case_with_the_owners_calls_through_the_route(
    sequence: ContractSequence, tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    data_directory = tmp_path / "inbox-data"
    data_directory.mkdir()
    if sequence.settings:
        (data_directory / SETTINGS_FILE_NAME).write_text(format_settings_toml(sequence.settings))
    with _running_inbox_app(data_directory, tmp_path / "inbox-app.log") as inbox_url:
        shell = shell_over_inbox(tmp_path / "shell", broadcaster, inbox_url).test_client()

        replay_sequence(
            sequence,
            lambda call: _send_owner_calls_through_the_shell(call, inbox_url, shell),
            is_through_shell=True,
        )


@pytest.mark.timeout(_RUNNING_INBOX_TEST_TIMEOUT_SECONDS, func_only=False)
def test_an_add_sent_through_the_route_is_refused_as_from_outside_the_workspace_and_adds_nothing(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    """Every call a client sends the shell carries the identity header its proxy stamped, so a sender's call sent
    through the route is refused: the route gives nobody outside the workspace a way to add a notification."""
    add = {
        "notification_id": "msg-through-the-shell",
        "chat_id": "chat-1",
        "title": "Build finished",
        "message": "The release build passed.",
        "destination": {"app": "chat", "chat_id": "chat-1"},
        "sent_at": "2025-06-01T10:00:00Z",
        "is_watched": False,
    }
    data_directory = tmp_path / "inbox-data"
    data_directory.mkdir()
    with _running_inbox_app(data_directory, tmp_path / "inbox-app.log") as inbox_url:
        shell = shell_over_inbox(tmp_path / "shell", broadcaster, inbox_url).test_client()

        refused = shell.post(notifications_route_path("v1", "entries"), json=add, headers=identity_headers(_OWNER))
        listing = shell.get(notifications_route_path("v1", "entries"), headers=identity_headers(_OWNER))
        # The same add from inside the workspace is taken, and as new: the refusal was the header's, and kept nothing.
        added_inside = httpx.post(f"{inbox_url}/api/notifications/v1/entries", json=add, timeout=5.0)

    assert refused.status_code == 403
    assert refused.get_json()["code"] == "IN_WORKSPACE_ONLY"
    assert (listing.status_code, listing.get_json()["entries"]) == (200, [])
    assert (added_inside.status_code, added_inside.json()["is_new"]) == (200, True)
