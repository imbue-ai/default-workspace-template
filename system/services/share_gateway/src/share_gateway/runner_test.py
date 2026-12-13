import errno
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import httpx
import pytest

from share_gateway.assignment import RelayAssignment
from share_gateway.assignment import write_cached_assignment
from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.materials import ASSIGNMENT_CACHE_PATH
from share_gateway.materials import CADDYFILE_PATH
from share_gateway.materials import GATEWAY_STATUS_FILE
from share_gateway.materials import SIGNING_SECRET_FILE
from share_gateway.materials import START_ATTEMPTS_FILE
from share_gateway.materials import STATE_DIR
from share_gateway.materials import ShareMaterials
from share_gateway.materials import TLS_CERT_FILE
from share_gateway.materials import frpc_config_path
from share_gateway.materials import relay_tls_cert_path
from share_gateway.retry_state import RETRY_DELAYS_SECONDS
from share_gateway.retry_state import StartAttempts
from share_gateway.retry_state import read_start_attempts
from share_gateway.retry_state import write_start_attempts
from share_gateway.runner import HEALTHY_UPTIME_SECONDS
from share_gateway.runner import POLL_INTERVAL_SECONDS
from share_gateway.runner import RunnerState
from share_gateway.runner import STATUS_HEARTBEAT_INTERVAL
from share_gateway.runner import ShareStack
from share_gateway.runner import _heartbeat_gateway_status
from share_gateway.runner import _is_status_heartbeat_due
from share_gateway.runner import _run_one_pass
from share_gateway.runner import _start_frpc_for_relay
from share_gateway.runner import _stop_stack
from share_gateway.runner import _tick_running_stack
from share_gateway.runner import _try_setup_inotify
from share_gateway.runner import _try_start_stack
from share_gateway.runner import _verify_relays_if_due
from share_gateway.runner import _wait_for_change_inotify
from share_gateway.testing import CERTIFICATE_PATH
from share_gateway.testing import FakeConnector
from share_gateway.testing import TURN_MINT_PATH
from share_gateway.testing import TURN_RATE_LIMITED_ANSWER
from share_gateway.testing import self_signed_dns_certificate
from share_gateway.testing import self_signed_ip_certificate
from share_gateway.testing import serve_connector
from share_gateway.testing import serve_json
from share_gateway.testing import serve_tls
from share_gateway.testing import turn_minted_answer
from share_gateway.turn import TurnCredentialCache


@pytest.mark.skipif(sys.platform != "linux", reason="inotify is a Linux facility")
def test_share_env_write_wakes_the_watcher_before_the_poll_interval(
    tmp_path: Path,
) -> None:
    share_env = tmp_path / "data" / ".secrets" / "share.env"
    inotify = _try_setup_inotify([share_env])
    assert inotify is not None, "inotify_simple is a declared dependency, so the watch must be set up on Linux"

    share_env.write_text("RELAY_TOKEN=x\n")

    # A write must wake the loop at once; a blind poll would sleep the whole interval.
    assert _wait_for_change_inotify(inotify, timeout_seconds=1.0) is True
    assert POLL_INTERVAL_SECONDS > 1.0


@pytest.mark.skipif(sys.platform != "linux", reason="inotify is a Linux facility")
def test_watcher_times_out_quietly_when_nothing_changes(tmp_path: Path) -> None:
    inotify = _try_setup_inotify([tmp_path / "share.env"])
    assert inotify is not None

    assert _wait_for_change_inotify(inotify, timeout_seconds=0.1) is False


def test_the_up_status_is_restamped_once_a_minute_and_well_inside_the_desktops_staleness_limit() -> None:
    last = datetime(2026, 11, 9, 0, 0, tzinfo=timezone.utc)
    assert _is_status_heartbeat_due(last, last + timedelta(seconds=59)) is False
    assert _is_status_heartbeat_due(last, last + STATUS_HEARTBEAT_INTERVAL) is True
    # Well inside the staleness limit the desktop applies to an "up".
    assert STATUS_HEARTBEAT_INTERVAL <= timedelta(minutes=5) / 4


_WORKSPACE_DOMAIN = "abc.def.us1.example.com"
# A stand-in for frpc: ``frpc reload`` succeeds at once, and anything else runs until it is stopped.
_FRPC_THAT_RUNS = '#!/bin/sh\n[ "$1" = reload ] && exit 0\nexec sleep 48213\n'


def _write_fake_child(tmp_path: Path, name: str, script: str) -> None:
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir(exist_ok=True)
    fake_child = fake_bin_dir / name
    fake_child.write_text(script)
    fake_child.chmod(0o755)


def _write_share_certificate(days_valid: int) -> None:
    """The share's certificate on disk, valid for ``days_valid`` more days."""
    TLS_CERT_FILE.parent.mkdir(parents=True, exist_ok=True)
    TLS_CERT_FILE.write_text(
        self_signed_dns_certificate([_WORKSPACE_DOMAIN, f"*.{_WORKSPACE_DOMAIN}"], days_valid=days_valid)
    )


# A start fetches the broker's keys ahead of the first login; a port nothing listens on refuses it at once.
_UNREACHABLE_BROKER_URL = "http://127.0.0.1:9"


def _materials(connector_url: str, relay_token: str = "tok") -> ShareMaterials:
    return ShareMaterials(
        workspace_domain=_WORKSPACE_DOMAIN,
        relay_token=relay_token,
        connector_url=connector_url,
        broker_url=_UNREACHABLE_BROKER_URL,
        chrome_origin="",
        is_chrome_origin_refused=False,
    )


def _assignment_tunneling_to(relay_port: int, pinned_cert_pem: str) -> RelayAssignment:
    return RelayAssignment(
        endpoint_by_relay_id={"relay-1": ("127.0.0.1", relay_port)},
        tls_cert_pem_by_relay_id={"relay-1": pinned_cert_pem},
        poll_seconds=60,
        media_port=None,
        published_endpoints=[],
    )


def _stack_tunneling_to(relay_port: int, pinned_cert_pem: str, connector_url: str | None = None) -> ShareStack:
    materials = _materials(connector_url or f"https://connector.{_WORKSPACE_DOMAIN}")
    return ShareStack(
        materials,
        "auth-label",
        _assignment_tunneling_to(relay_port, pinned_cert_pem),
        TurnCredentialCache(materials.connector_url, materials.relay_token),
    )


def test_a_relay_presenting_another_certificate_is_reported_until_it_presents_the_pinned_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    relay_cert, relay_key = self_signed_ip_certificate("127.0.0.1")
    impostor_cert, impostor_key = self_signed_ip_certificate("127.0.0.1")

    with serve_tls(impostor_cert, impostor_key) as impostor_port:
        stack = _stack_tunneling_to(impostor_port, relay_cert)
        _verify_relays_if_due(stack)
    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["state"] == "up"
    assert status["is_support_needed"] is True
    assert "relay-1" in status["last_error"]

    # The once-a-minute restamp of the "up" status keeps reporting it.
    stack.last_status_heartbeat = datetime.now(timezone.utc) - STATUS_HEARTBEAT_INTERVAL
    _heartbeat_gateway_status(stack, datetime.now(timezone.utc))
    assert json.loads(GATEWAY_STATUS_FILE.read_text())["is_support_needed"] is True

    with serve_tls(relay_cert, relay_key) as relay_port:
        stack.assignment = _assignment_tunneling_to(relay_port, relay_cert)
        stack.last_relay_verification = None
        _verify_relays_if_due(stack)
    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["is_support_needed"] is False
    assert status["last_error"] == ""


def test_a_relay_re_pinned_by_the_connector_is_verified_again_on_the_tick_that_adopts_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    # Stands in for frpc, which the adopted pin restarts.
    _write_fake_child(tmp_path, "frpc", _FRPC_THAT_RUNS)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    STATE_DIR.mkdir(parents=True)
    stale_pin, _ = self_signed_ip_certificate("127.0.0.1")
    presented_cert, presented_key = self_signed_ip_certificate("127.0.0.1")

    with serve_tls(presented_cert, presented_key) as relay_port:
        re_pinned = {
            "relay_endpoints": [
                {"relay_id": "relay-1", "endpoint": f"127.0.0.1:{relay_port}", "tls_cert_pem": presented_cert}
            ],
            "poll_seconds": 60,
        }
        with serve_json(re_pinned) as connector_url:
            stack = _stack_tunneling_to(relay_port, stale_pin, connector_url=connector_url)
            _verify_relays_if_due(stack)
            assert json.loads(GATEWAY_STATUS_FILE.read_text())["is_support_needed"] is True
            stack.last_caddyfile_text = stack.render_current_caddyfile()
            stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
            try:
                _start_frpc_for_relay(stack, "relay-1")
                stale_frpc = stack.frpc_process_by_relay_id["relay-1"]
                assert _tick_running_stack(stack) is None
                re_pinned_frpc = stack.frpc_process_by_relay_id["relay-1"]
                assert stale_frpc.poll() is not None
                assert re_pinned_frpc is not stale_frpc and re_pinned_frpc.poll() is None
                assert relay_tls_cert_path("relay-1").read_text() == presented_cert
            finally:
                _stop_stack(stack)

    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["is_support_needed"] is False
    assert status["last_error"] == ""


def test_a_running_stacks_ticks_fetch_no_relay_credential_which_waits_for_a_relay_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    relay_cert, relay_key = self_signed_ip_certificate("127.0.0.1")
    connector = FakeConnector({TURN_MINT_PATH: [_minted()]})

    with serve_tls(relay_cert, relay_key) as relay_port, serve_connector(connector) as connector_url:
        stack = _stack_tunneling_to(relay_port, relay_cert, connector_url=connector_url)
        stack.last_caddyfile_text = stack.render_current_caddyfile()

        assert _tick_running_stack(stack) is None
        assert _tick_running_stack(stack) is None
        assert stack.connect_info(is_relay=False)["ice_servers"] == []
        assert connector.requests == []

        assert stack.connect_info(is_relay=True)["ice_servers"] == _ICE_SERVERS
    assert connector.requested_paths() == [TURN_MINT_PATH]


def _assignment_body_with_no_certificate_for(relay_id: str) -> dict[str, object]:
    return {
        "relay_endpoints": [{"relay_id": relay_id, "endpoint": "127.0.0.1:7000", "tls_cert_pem": None}],
        "poll_seconds": 60,
    }


def test_a_running_stack_is_taken_down_when_no_relay_has_a_certificate_to_pin_any_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")

    with serve_json(_assignment_body_with_no_certificate_for("relay-1")) as connector_url:
        stack = _stack_tunneling_to(7000, relay_cert, connector_url=connector_url)
        stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
        assert _tick_running_stack(stack) == "no relay has a certificate to pin any more"


def test_a_stack_does_not_start_from_a_cached_pin_the_connector_has_withdrawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_share_certificate(days_valid=60)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    write_cached_assignment(ASSIGNMENT_CACHE_PATH, _assignment_tunneling_to(7000, relay_cert))

    state = RunnerState()
    with serve_json(_assignment_body_with_no_certificate_for("relay-1")) as connector_url:
        _try_start_stack(state, _materials(connector_url))
    assert state.stack is None

    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["state"] == "retrying"
    assert "no relay has a certificate to pin" in status["last_error"]


_ASSIGNMENT_PATH = "/shares/assignment"
_ICE_SERVERS: list[object] = [
    {"urls": ["turn:turn.cloudflare.com:3478?transport=udp"], "username": "u", "credential": "c"}
]
# Stand-ins for caddy: one that runs until it is stopped, and one that exits as soon as it is started.
_CADDY_THAT_RUNS = "#!/bin/sh\nexec sleep 48217\n"
_CADDY_THAT_EXITS = "#!/bin/sh\nexit 7\n"
# How long the Screen service waits for the gateway's candidates (``BROKER_TIMEOUT_SECONDS`` in its ``brokers.py``).
_SCREEN_CANDIDATES_TIMEOUT_SECONDS = 2.0
_HTTP_TIMEOUT_SECONDS = 10.0
_NO_SPACE = "No space left on device"

_needs_dev_full = pytest.mark.skipif(not Path("/dev/full").exists(), reason="/dev/full is how the disk is filled")


def _make_shareable_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caddy_script: str) -> None:
    """A workspace directory a stack can be brought up in: the share's certificate on disk, and stand-ins for
    caddy and frpc on PATH."""
    monkeypatch.chdir(tmp_path)
    # The runner's own environment, when the tests run inside a workspace, names that workspace's records.
    monkeypatch.delenv("MNGR_AGENT_STATE_DIR", raising=False)
    monkeypatch.delenv("MNGR_HOST_DIR", raising=False)
    _write_fake_child(tmp_path, "caddy", caddy_script)
    _write_fake_child(tmp_path, "frpc", _FRPC_THAT_RUNS)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    _write_share_certificate(days_valid=60)


def _one_relay_assignment_answer() -> tuple[int, object]:
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    assignment_body = {
        "relay_endpoints": [{"relay_id": "relay-1", "endpoint": "127.0.0.1:9", "tls_cert_pem": relay_cert}],
        "poll_seconds": 60,
    }
    return (200, assignment_body)


def _connector_assigning_one_relay(
    mint_answers: list[tuple[int, object]], held_path: str | None = None
) -> FakeConnector:
    return FakeConnector({_ASSIGNMENT_PATH: [_one_relay_assignment_answer()], TURN_MINT_PATH: mint_answers}, held_path)


def _connector_refusing_the_assignment() -> FakeConnector:
    return FakeConnector({_ASSIGNMENT_PATH: [(503, {"detail": "the connector is restarting"})]})


# The connector's answer to a relay token that names no active share of its, and what the status says of it.
_RELAY_TOKEN_REFUSAL: tuple[int, object] = (401, {"detail": "Unknown or inactive relay token"})
_UNRECOGNIZED_RELAY_TOKEN_ERROR = "the connector no longer recognizes this share's relay token"


def _minted() -> tuple[int, object]:
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    return turn_minted_answer(_ICE_SERVERS, expires_at.isoformat())


@contextmanager
def _runner_state(gateway_port: int = 0) -> Generator[RunnerState, None, None]:
    """A runner's state whose gateway listens on ``gateway_port``, by default one the system picks; its stack is
    stopped at the end."""
    state = RunnerState(gateway_port=gateway_port)
    try:
        yield state
    finally:
        _stop_stack(state.stack)


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _running_stack(state: RunnerState) -> ShareStack:
    assert state.stack is not None, "the stack did not come up"
    return state.stack


def _get_connect_info(state: RunnerState, query: str, timeout_seconds: float) -> dict[str, object]:
    gateway_server = _running_stack(state).gateway_server
    assert gateway_server is not None
    response = httpx.get(f"http://127.0.0.1:{gateway_server.port}/connect-info{query}", timeout=timeout_seconds)
    assert response.status_code == 200
    return response.json()


def _status() -> dict[str, object]:
    return json.loads(GATEWAY_STATUS_FILE.read_text())


def _seconds_until_next_retry(status: dict[str, object]) -> float:
    next_retry_at = datetime.fromisoformat(str(status["next_retry_at"]))
    return (next_retry_at - datetime.fromisoformat(str(status["updated_at"]))).total_seconds()


def _make_next_attempt_due(state: RunnerState) -> None:
    state.retry_state.next_attempt_at = time.monotonic()


def _wait_for_caddy_to_exit(state: RunnerState) -> None:
    caddy_process = _running_stack(state).caddy_process
    assert caddy_process is not None
    caddy_process.wait(timeout=_HTTP_TIMEOUT_SECONDS)


def test_a_stack_is_brought_up_and_kept_up_without_a_relay_credential_which_a_relay_request_mints_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        stack = _running_stack(state)
        stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
        _run_one_pass(state, materials)
        assert _status()["state"] == "up"

        direct = _get_connect_info(state, "", _SCREEN_CANDIDATES_TIMEOUT_SECONDS)
        assert direct["ice_servers"] == []
        assert connector.requested_paths() == [_ASSIGNMENT_PATH, _ASSIGNMENT_PATH]

        assert _get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS)["ice_servers"] == _ICE_SERVERS
        assert _get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS)["ice_servers"] == _ICE_SERVERS
        assert connector.requested_paths().count(TURN_MINT_PATH) == 1


def test_a_candidates_request_is_answered_at_once_while_a_relay_request_waits_on_its_mint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_assigning_one_relay([_minted()], held_path=TURN_MINT_PATH)
    relay_answers: list[dict[str, object]] = []

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))
        relay_request = threading.Thread(
            target=lambda: relay_answers.append(_get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS))
        )
        relay_request.start()
        try:
            assert connector.is_held_request_received.wait(timeout=_HTTP_TIMEOUT_SECONDS)
            direct = _get_connect_info(state, "", _SCREEN_CANDIDATES_TIMEOUT_SECONDS)
        finally:
            connector.release.set()
            relay_request.join(timeout=_HTTP_TIMEOUT_SECONDS)

    assert direct["ice_servers"] == []
    assert relay_answers[0]["ice_servers"] == _ICE_SERVERS
    assert connector.requested_paths().count(TURN_MINT_PATH) == 1


def test_a_refusal_is_waited_out_by_the_rebuilt_stack_and_forgotten_for_the_next_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_assigning_one_relay([TURN_RATE_LIMITED_ANSWER])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        first_stack = _running_stack(state)
        assert _get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS)["ice_servers"] == []

        # caddy dies, the stack is taken down and, once the retry is due, built again.
        assert first_stack.caddy_process is not None
        first_stack.caddy_process.kill()
        _wait_for_caddy_to_exit(state)
        _run_one_pass(state, materials)
        assert state.stack is None
        _make_next_attempt_due(state)
        _run_one_pass(state, materials)
        assert _running_stack(state) is not first_stack
        assert _get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS)["ice_servers"] == []
        assert connector.requested_paths().count(TURN_MINT_PATH) == 1

        # Another share (every share carries a new relay token) owes the refusal nothing.
        _run_one_pass(state, _materials(connector_url, relay_token="tok-of-the-next-share"))
        assert _get_connect_info(state, "?relay=1", _HTTP_TIMEOUT_SECONDS)["ice_servers"] == []
        assert [authorization for path, authorization in connector.requests if path == TURN_MINT_PATH] == [
            "Bearer tok",
            "Bearer tok-of-the-next-share",
        ]


@_needs_dev_full
def test_an_attempt_the_full_disk_cannot_record_asks_the_connector_for_nothing_and_is_retried_on_the_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    START_ATTEMPTS_FILE.with_name(START_ATTEMPTS_FILE.name + ".tmp").symlink_to("/dev/full")
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
        assert state.retry_state.is_attempt_due(time.monotonic()) is False
    assert connector.requests == []
    status = _status()
    assert status["state"] == "retrying"
    assert _NO_SPACE in str(status["last_error"])
    assert _seconds_until_next_retry(status) == RETRY_DELAYS_SECONDS[0]


@_needs_dev_full
def test_a_full_disk_while_writing_the_caddyfile_is_a_failed_start_that_starts_nothing_and_mints_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    CADDYFILE_PATH.symlink_to("/dev/full")
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
    # One attempt asked for the assignment once; the pass after it waited.
    assert connector.requested_paths() == [_ASSIGNMENT_PATH]
    status = _status()
    assert status["state"] == "retrying"
    assert _NO_SPACE in str(status["last_error"])
    assert read_start_attempts(START_ATTEMPTS_FILE) is not None


@_needs_dev_full
def test_a_status_the_full_disk_refuses_is_removed_rather_than_left_saying_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    CADDYFILE_PATH.symlink_to("/dev/full")
    GATEWAY_STATUS_FILE.write_text(json.dumps({"state": "up", "updated_at": "2026-12-12T00:00:00+00:00"}))
    GATEWAY_STATUS_FILE.with_name(GATEWAY_STATUS_FILE.name + ".tmp").symlink_to("/dev/full")
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
    assert not GATEWAY_STATUS_FILE.exists()


def test_a_state_directory_that_cannot_be_written_asks_the_connector_for_nothing_and_stops_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    # A file where the directory belongs refuses every write under it, for any user.
    STATE_DIR.parent.mkdir(parents=True)
    STATE_DIR.write_text("")
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
        assert state.retry_state.is_attempt_due(time.monotonic()) is False
    assert connector.requests == []


def test_a_gateway_port_that_is_still_taken_is_a_failed_start_and_the_stack_comes_up_once_the_port_is_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_assigning_one_relay([_minted()])

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as port_holder:
        port_holder.bind(("127.0.0.1", 0))
        port_holder.listen()
        taken_port = port_holder.getsockname()[1]
        with serve_connector(connector) as connector_url, _runner_state(gateway_port=taken_port) as state:
            materials = _materials(connector_url)
            _run_one_pass(state, materials)
            _run_one_pass(state, materials)

            assert state.stack is None
            assert state.retry_state.failed_attempt_count == 1
            status = _status()
            assert status["state"] == "retrying"
            assert os.strerror(errno.EADDRINUSE) in str(status["last_error"])
            assert connector.requested_paths() == [_ASSIGNMENT_PATH]

            port_holder.close()
            _make_next_attempt_due(state)
            _run_one_pass(state, materials)
            assert _get_connect_info(state, "", _SCREEN_CANDIDATES_TIMEOUT_SECONDS)["ice_servers"] == []
            assert _status()["state"] == "up"


@pytest.mark.parametrize("missing_child", ["caddy", "frpc"])
def test_a_start_that_finds_no_caddy_or_frpc_stops_what_it_started_and_leaves_its_port_to_the_next_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_child: str
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    path_with_the_stand_ins = os.environ["PATH"]
    child_path = tmp_path / "bin" / missing_child
    set_aside_path = child_path.with_name(f"{missing_child}.set-aside")
    child_path.rename(set_aside_path)
    # Only the stand-ins' directory, so that a caddy or frpc installed on this machine is not found either.
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    connector = _connector_assigning_one_relay([_minted()])

    with (
        serve_connector(connector) as connector_url,
        _runner_state(gateway_port=_free_loopback_port()) as state,
    ):
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
        status = _status()
        assert status["state"] == "retrying"
        assert f"No such file or directory: '{missing_child}'" in str(status["last_error"])
        assert connector.requested_paths() == [_ASSIGNMENT_PATH]

        # The gateway's HTTP service was listening when the child could not be started: the next attempt can only
        # take the same port when the failed one closed it.
        set_aside_path.rename(child_path)
        monkeypatch.setenv("PATH", path_with_the_stand_ins)
        _make_next_attempt_due(state)
        _run_one_pass(state, materials)
        assert _get_connect_info(state, "", _SCREEN_CANDIDATES_TIMEOUT_SECONDS)["ice_servers"] == []
        assert _status()["state"] == "up"


def test_a_stack_whose_caddy_keeps_exiting_is_rebuilt_on_the_retry_schedule_and_not_on_every_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_EXITS)
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _wait_for_caddy_to_exit(state)
        _run_one_pass(state, materials)

        assert state.stack is None
        first_status = _status()
        assert first_status["state"] == "retrying"
        assert "caddy exited with 7" in str(first_status["last_error"])
        assert _seconds_until_next_retry(first_status) == RETRY_DELAYS_SECONDS[0]
        # The passes that follow wait: nothing is built and the connector is not asked.
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)
        assert state.stack is None
        assert connector.requested_paths() == [_ASSIGNMENT_PATH]

        _make_next_attempt_due(state)
        _run_one_pass(state, materials)
        _wait_for_caddy_to_exit(state)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 2
        assert _seconds_until_next_retry(_status()) == RETRY_DELAYS_SECONDS[1]
        assert connector.requested_paths() == [_ASSIGNMENT_PATH, _ASSIGNMENT_PATH]


def test_the_retry_schedule_starts_over_only_once_a_stack_has_stayed_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_EXITS)
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _wait_for_caddy_to_exit(state)
        _run_one_pass(state, materials)
        assert state.retry_state.failed_attempt_count == 1

        # caddy is repaired, and the next attempt's stack comes up and stays.
        _write_fake_child(tmp_path, "caddy", _CADDY_THAT_RUNS)
        _make_next_attempt_due(state)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)
        stack = _running_stack(state)
        assert state.retry_state.failed_attempt_count == 1
        assert read_start_attempts(START_ATTEMPTS_FILE) is not None

        stack.started_at = time.monotonic() - HEALTHY_UPTIME_SECONDS
        _run_one_pass(state, materials)
        assert state.stack is stack
        assert state.retry_state.failed_attempt_count == 0
        assert read_start_attempts(START_ATTEMPTS_FILE) is None


def test_a_restarted_runner_takes_up_the_retry_schedule_the_last_one_left_for_the_same_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_refusing_the_assignment()

    with serve_connector(connector) as connector_url:
        materials = _materials(connector_url)
        with _runner_state() as first_runner:
            _run_one_pass(first_runner, materials)
            assert first_runner.retry_state.failed_attempt_count == 1
        assert connector.requested_paths() == [_ASSIGNMENT_PATH]

        # The runner dies and supervisord starts another: it waits as the first would have.
        with _runner_state() as restarted_runner:
            _run_one_pass(restarted_runner, materials)
            _run_one_pass(restarted_runner, materials)
            assert restarted_runner.retry_state.failed_attempt_count == 1
            assert restarted_runner.retry_state.is_attempt_due(time.monotonic()) is False
        assert connector.requested_paths() == [_ASSIGNMENT_PATH]
        status = _status()
        assert status["state"] == "retrying"
        assert "restarted" in str(status["last_error"])
        assert 0 < _seconds_until_next_retry(status) <= RETRY_DELAYS_SECONDS[0]

        # Once the recorded attempt is as old as the schedule's delay, a restarted runner makes the next one.
        recorded = read_start_attempts(START_ATTEMPTS_FILE)
        assert recorded is not None
        write_start_attempts(
            START_ATTEMPTS_FILE,
            StartAttempts(
                materials_digest=recorded.materials_digest,
                attempt_count=recorded.attempt_count,
                attempted_at=recorded.attempted_at - timedelta(seconds=RETRY_DELAYS_SECONDS[0]),
            ),
        )
        with _runner_state() as later_runner:
            _run_one_pass(later_runner, materials)
            assert later_runner.retry_state.failed_attempt_count == 2
        assert connector.requested_paths() == [_ASSIGNMENT_PATH, _ASSIGNMENT_PATH]

        # Another share owes the recorded schedule nothing.
        with _runner_state() as runner_of_the_next_share:
            _run_one_pass(runner_of_the_next_share, _materials(connector_url, relay_token="tok-of-the-next-share"))
            assert runner_of_the_next_share.retry_state.failed_attempt_count == 1
        assert len(connector.requests) == 3


def test_unsharing_removes_the_status_the_recorded_attempts_and_the_relay_credential_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_refusing_the_assignment()

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))
        assert GATEWAY_STATUS_FILE.exists() and START_ATTEMPTS_FILE.exists()
        assert state.turn is not None

        _run_one_pass(state, None)

        assert not GATEWAY_STATUS_FILE.exists() and not START_ATTEMPTS_FILE.exists()
        assert state.turn is None
        assert state.retried_materials is None


def test_unsharing_stops_a_running_stack_and_discards_the_session_signing_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = _connector_assigning_one_relay([_minted()])

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))
        stack = _running_stack(state)
        caddy_process = stack.caddy_process
        frpc_process = stack.frpc_process_by_relay_id["relay-1"]
        assert caddy_process is not None and caddy_process.poll() is None and frpc_process.poll() is None
        assert SIGNING_SECRET_FILE.exists()

        _run_one_pass(state, None)

        assert state.stack is None
        assert caddy_process.poll() is not None and frpc_process.poll() is not None
        assert not SIGNING_SECRET_FILE.exists()
        assert not GATEWAY_STATUS_FILE.exists()


def test_a_start_the_connector_refuses_the_relay_token_for_ignores_the_cached_assignment_and_is_retried_on_the_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    write_cached_assignment(ASSIGNMENT_CACHE_PATH, _assignment_tunneling_to(9, relay_cert))
    connector = FakeConnector({_ASSIGNMENT_PATH: [_RELAY_TOKEN_REFUSAL]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
        assert state.retry_state.is_halted is False
    # One attempt asked once; the pass after it waited.
    assert connector.requested_paths() == [_ASSIGNMENT_PATH]
    status = _status()
    assert status["state"] == "retrying"
    assert _UNRECOGNIZED_RELAY_TOKEN_ERROR in str(status["last_error"])
    assert status["is_support_needed"] is False
    assert _seconds_until_next_retry(status) == RETRY_DELAYS_SECONDS[0]
    assert read_start_attempts(START_ATTEMPTS_FILE) is not None


def test_a_start_falls_back_to_the_cached_assignment_when_the_connector_fails_to_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    write_cached_assignment(ASSIGNMENT_CACHE_PATH, _assignment_tunneling_to(9, relay_cert))
    connector = _connector_refusing_the_assignment()

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))

        assert sorted(_running_stack(state).frpc_process_by_relay_id) == ["relay-1"]
        assert _status()["state"] == "up"
    assert connector.requested_paths() == [_ASSIGNMENT_PATH]


def test_an_unrecognized_relay_token_is_asked_about_on_the_existing_schedule_and_never_halts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = FakeConnector({_ASSIGNMENT_PATH: [_RELAY_TOKEN_REFUSAL]})
    attempt_count = len(RETRY_DELAYS_SECONDS) + 3
    delays: list[float] = []

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        for _ in range(attempt_count):
            _run_one_pass(state, materials)
            # The pass after an attempt waits.
            _run_one_pass(state, materials)
            status = _status()
            assert status["state"] == "retrying"
            delays.append(_seconds_until_next_retry(status))
            _make_next_attempt_due(state)

        assert state.stack is None
        assert state.retry_state.is_halted is False
    assert delays == [*RETRY_DELAYS_SECONDS, *[RETRY_DELAYS_SECONDS[-1]] * 3]
    assert connector.requested_paths() == [_ASSIGNMENT_PATH] * attempt_count


def test_a_refused_relay_token_heals_once_the_connector_recognizes_it_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = FakeConnector({_ASSIGNMENT_PATH: [_RELAY_TOKEN_REFUSAL, _one_relay_assignment_answer()]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        assert state.stack is None

        _make_next_attempt_due(state)
        _run_one_pass(state, materials)

        assert sorted(_running_stack(state).frpc_process_by_relay_id) == ["relay-1"]
        status = _status()
        assert (status["state"], status["last_error"]) == ("up", "")


def test_a_re_share_after_a_refused_relay_token_is_tried_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = FakeConnector({_ASSIGNMENT_PATH: [_RELAY_TOKEN_REFUSAL, _one_relay_assignment_answer()]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        _run_one_pass(state, _materials(connector_url))
        _run_one_pass(state, _materials(connector_url))
        assert state.retry_state.is_attempt_due(time.monotonic()) is False
        assert connector.requests == [(_ASSIGNMENT_PATH, "Bearer tok")]

        # A re-share writes a new relay token into share.env: no wait is owed for the old one.
        re_shared = _materials(connector_url, relay_token="tok-of-the-re-share")
        _run_one_pass(state, re_shared)

        assert _running_stack(state).materials == re_shared
        assert state.retry_state.failed_attempt_count == 0
        assert _status()["state"] == "up"
    assert connector.requests == [(_ASSIGNMENT_PATH, "Bearer tok"), (_ASSIGNMENT_PATH, "Bearer tok-of-the-re-share")]


def test_a_running_stack_is_taken_down_and_its_tunnels_stopped_when_a_repoll_finds_the_relay_token_unrecognized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = FakeConnector({_ASSIGNMENT_PATH: [_one_relay_assignment_answer(), _RELAY_TOKEN_REFUSAL]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        stack = _running_stack(state)
        caddy_process = stack.caddy_process
        frpc_process = stack.frpc_process_by_relay_id["relay-1"]
        assert caddy_process is not None and caddy_process.poll() is None and frpc_process.poll() is None

        stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
        _run_one_pass(state, materials)

        # frpc logs in to its relay again every 10 seconds for as long as it runs: stopping it is what ends that.
        assert state.stack is None
        assert caddy_process.poll() is not None and frpc_process.poll() is not None
        status = _status()
        assert status["state"] == "retrying"
        assert _UNRECOGNIZED_RELAY_TOKEN_ERROR in str(status["last_error"])
        assert "after the stack came up" in str(status["last_error"])
        assert status["is_support_needed"] is False
        assert _seconds_until_next_retry(status) == RETRY_DELAYS_SECONDS[0]

        # The passes that follow wait, and the next attempt, refused as well, is the second failure on the schedule.
        _run_one_pass(state, materials)
        assert connector.requested_paths() == [_ASSIGNMENT_PATH] * 2
        _make_next_attempt_due(state)
        _run_one_pass(state, materials)
        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 2
        assert state.retry_state.is_halted is False
        assert _seconds_until_next_retry(_status()) == RETRY_DELAYS_SECONDS[1]
    assert connector.requested_paths() == [_ASSIGNMENT_PATH] * 3


@pytest.mark.parametrize(
    "repoll_answer",
    [
        (500, {"detail": "internal error"}),
        (503, {"detail": "the connector is restarting"}),
        (429, {"detail": "slow down"}),
        (408, {"detail": "request timeout"}),
        (200, {"detail": "not an assignment"}),
    ],
)
def test_a_running_stack_stays_up_when_a_repoll_brings_no_assignment_and_no_refusal_of_the_relay_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repoll_answer: tuple[int, object]
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    connector = FakeConnector({_ASSIGNMENT_PATH: [_one_relay_assignment_answer(), repoll_answer]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        stack = _running_stack(state)
        frpc_process = stack.frpc_process_by_relay_id["relay-1"]

        stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
        _run_one_pass(state, materials)

        assert state.stack is stack
        assert stack.frpc_process_by_relay_id == {"relay-1": frpc_process}
        assert frpc_process.poll() is None
        assert state.retry_state.failed_attempt_count == 0
        assert _status()["state"] == "up"
    assert connector.requested_paths() == [_ASSIGNMENT_PATH] * 2


def test_a_running_stack_stays_up_when_the_connector_cannot_be_reached_for_a_repoll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    # Nothing listens on the connector's port, so the repoll is refused at once.
    stack = _stack_tunneling_to(9, relay_cert, connector_url="http://127.0.0.1:9")
    stack.last_caddyfile_text = stack.render_current_caddyfile()

    try:
        _start_frpc_for_relay(stack, "relay-1")
        frpc_process = stack.frpc_process_by_relay_id["relay-1"]
        stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds

        assert _tick_running_stack(stack) is None
        assert stack.frpc_process_by_relay_id == {"relay-1": frpc_process}
        assert frpc_process.poll() is None
    finally:
        _stop_stack(stack)


def test_a_certificate_request_refused_for_an_unrecognized_relay_token_is_retried_on_the_schedule_and_never_halts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    # Inside the renewal threshold, so the start asks for a certificate before it asks for the assignment.
    _write_share_certificate(days_valid=10)
    connector = FakeConnector({CERTIFICATE_PATH: [_RELAY_TOKEN_REFUSAL]})

    with serve_connector(connector) as connector_url, _runner_state() as state:
        materials = _materials(connector_url)
        _run_one_pass(state, materials)
        _run_one_pass(state, materials)

        assert state.stack is None
        assert state.retry_state.failed_attempt_count == 1
        assert state.retry_state.is_halted is False
    assert connector.requested_paths() == [CERTIFICATE_PATH]
    status = _status()
    assert status["state"] == "retrying"
    assert "Unknown or inactive relay token" in str(status["last_error"])
    assert _seconds_until_next_retry(status) == RETRY_DELAYS_SECONDS[0]


@_needs_dev_full
def test_a_tunnel_the_full_disk_refuses_during_upkeep_leaves_the_stack_up_and_is_started_on_a_later_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    stack = _stack_tunneling_to(9, relay_cert)
    stack.last_caddyfile_text = stack.render_current_caddyfile()
    config_path = frpc_config_path("relay-1")
    config_path.symlink_to("/dev/full")

    try:
        assert _tick_running_stack(stack) is None
        assert stack.frpc_process_by_relay_id == {}

        config_path.unlink()
        assert _tick_running_stack(stack) is None
        assert stack.frpc_process_by_relay_id["relay-1"].poll() is None
    finally:
        _stop_stack(stack)


@_needs_dev_full
def test_a_tunnel_config_the_full_disk_refuses_during_upkeep_leaves_the_stack_up_and_is_reloaded_on_a_later_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    stack = _stack_tunneling_to(9, relay_cert)
    config_path = frpc_config_path("relay-1")

    try:
        _start_frpc_for_relay(stack, "relay-1")
        config_before = config_path.read_text()
        # A service registers, which gives the tunnel one more label to claim, and the disk refuses the new config.
        APPS_TOML_PATH.write_text('[[apps]]\nname = "notes"\nurl = "http://127.0.0.1:8123"\nlabel = "notes-4f7c"\n')
        stack.last_caddyfile_text = stack.render_current_caddyfile()
        config_path.unlink()
        config_path.symlink_to("/dev/full")
        assert _tick_running_stack(stack) is None
        assert stack.frpc_config_text_by_relay_id["relay-1"] == config_before
        assert stack.frpc_process_by_relay_id["relay-1"].poll() is None

        config_path.unlink()
        assert _tick_running_stack(stack) is None
        assert "notes-4f7c" in config_path.read_text()
        assert stack.frpc_config_text_by_relay_id["relay-1"] == config_path.read_text()
    finally:
        _stop_stack(stack)


@_needs_dev_full
def test_a_tunnel_of_a_changed_assignment_the_full_disk_refuses_leaves_the_stack_up_and_is_started_on_a_later_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    # The connector assigns a second relay, and the disk refuses that relay's config.
    assignment_with_a_second_relay = {
        "relay_endpoints": [
            {"relay_id": relay_id, "endpoint": "127.0.0.1:9", "tls_cert_pem": relay_cert}
            for relay_id in ("relay-1", "relay-2")
        ],
        "poll_seconds": 60,
    }
    connector = FakeConnector({_ASSIGNMENT_PATH: [(200, assignment_with_a_second_relay)]})
    added_config_path = frpc_config_path("relay-2")
    added_config_path.symlink_to("/dev/full")

    with serve_connector(connector) as connector_url:
        stack = _stack_tunneling_to(9, relay_cert, connector_url=connector_url)
        stack.last_caddyfile_text = stack.render_current_caddyfile()
        try:
            _start_frpc_for_relay(stack, "relay-1")
            first_frpc = stack.frpc_process_by_relay_id["relay-1"]
            stack.last_assignment_fetch = time.monotonic() - stack.assignment.poll_seconds
            assert _tick_running_stack(stack) is None
            assert sorted(stack.assignment.endpoint_by_relay_id) == ["relay-1", "relay-2"]
            assert stack.frpc_process_by_relay_id == {"relay-1": first_frpc}
            assert first_frpc.poll() is None

            added_config_path.unlink()
            assert _tick_running_stack(stack) is None
            assert stack.frpc_process_by_relay_id["relay-2"].poll() is None
            assert stack.frpc_process_by_relay_id["relay-1"] is first_frpc
        finally:
            _stop_stack(stack)
    assert connector.requested_paths() == [_ASSIGNMENT_PATH]


def test_a_renewal_the_certificate_directory_cannot_keep_leaves_the_stack_up_and_asks_the_connector_for_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_shareable_workspace(tmp_path, monkeypatch, _CADDY_THAT_RUNS)
    STATE_DIR.mkdir(parents=True)
    # The certificate is inside the renewal threshold, and a directory where the write probe belongs refuses it.
    _write_share_certificate(days_valid=10)
    (TLS_CERT_FILE.parent / ".write-probe").mkdir()
    connector = FakeConnector({CERTIFICATE_PATH: [(200, {"cert_chain_pem": "never stored"})]})
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")

    with serve_connector(connector) as connector_url:
        stack = _stack_tunneling_to(9, relay_cert, connector_url=connector_url)
        stack.last_caddyfile_text = stack.render_current_caddyfile()
        stack.last_renewal_check = datetime.now(timezone.utc) - timedelta(days=1)
        try:
            assert _tick_running_stack(stack) is None
        finally:
            _stop_stack(stack)

    assert connector.requests == []
