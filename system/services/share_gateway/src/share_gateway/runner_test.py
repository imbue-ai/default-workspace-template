import json
import os
import sys
import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from share_gateway.assignment import RelayAssignment
from share_gateway.assignment import write_cached_assignment
from share_gateway.materials import ASSIGNMENT_CACHE_PATH
from share_gateway.materials import GATEWAY_STATUS_FILE
from share_gateway.materials import STATE_DIR
from share_gateway.materials import ShareMaterials
from share_gateway.materials import TLS_CERT_FILE
from share_gateway.materials import relay_tls_cert_path
from share_gateway.retry_state import ProvisioningRetryState
from share_gateway.runner import POLL_INTERVAL_SECONDS
from share_gateway.runner import STATUS_HEARTBEAT_INTERVAL
from share_gateway.runner import ShareStack
from share_gateway.runner import _heartbeat_gateway_status
from share_gateway.runner import _is_status_heartbeat_due
from share_gateway.runner import _start_frpc_for_relay
from share_gateway.runner import _stop_stack
from share_gateway.runner import _tick_running_stack
from share_gateway.runner import _try_setup_inotify
from share_gateway.runner import _try_start_stack
from share_gateway.runner import _verify_relays_if_due
from share_gateway.runner import _wait_for_change_inotify
from share_gateway.testing import self_signed_dns_certificate
from share_gateway.testing import self_signed_ip_certificate
from share_gateway.testing import serve_json
from share_gateway.testing import serve_tls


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


def _materials(connector_url: str) -> ShareMaterials:
    return ShareMaterials(
        workspace_domain=_WORKSPACE_DOMAIN,
        relay_token="tok",
        connector_url=connector_url,
        broker_url=f"https://accounts.{_WORKSPACE_DOMAIN}",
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
    return ShareStack(materials, "auth-label", _assignment_tunneling_to(relay_port, pinned_cert_pem))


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
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir()
    fake_frpc = fake_bin_dir / "frpc"
    fake_frpc.write_text("#!/bin/sh\nexec sleep 60\n")
    fake_frpc.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin_dir}{os.pathsep}{os.environ['PATH']}")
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
                assert _tick_running_stack(stack) is stack
                re_pinned_frpc = stack.frpc_process_by_relay_id["relay-1"]
                assert stale_frpc.poll() is not None
                assert re_pinned_frpc is not stale_frpc and re_pinned_frpc.poll() is None
                assert relay_tls_cert_path("relay-1").read_text() == presented_cert
            finally:
                _stop_stack(stack)

    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["is_support_needed"] is False
    assert status["last_error"] == ""


def test_a_running_stacks_first_tick_fetches_the_relay_credential_its_start_did_not_wait_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    STATE_DIR.mkdir(parents=True)
    relay_cert, relay_key = self_signed_ip_certificate("127.0.0.1")
    ice_servers = [{"urls": "turns:turn.example.com:443?transport=tcp", "username": "user", "credential": "secret"}]
    credential = {
        "ice_servers": ice_servers,
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }

    with serve_tls(relay_cert, relay_key) as relay_port, serve_json(credential) as connector_url:
        stack = _stack_tunneling_to(relay_port, relay_cert, connector_url=connector_url)
        stack.last_caddyfile_text = stack.render_current_caddyfile()
        assert stack.connect_info()["ice_servers"] == []

        assert _tick_running_stack(stack) is stack

    assert stack.connect_info()["ice_servers"] == ice_servers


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
        assert _tick_running_stack(stack) is None


def test_a_stack_does_not_start_from_a_cached_pin_the_connector_has_withdrawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    TLS_CERT_FILE.parent.mkdir(parents=True)
    TLS_CERT_FILE.write_text(self_signed_dns_certificate([_WORKSPACE_DOMAIN, f"*.{_WORKSPACE_DOMAIN}"], days_valid=60))
    relay_cert, _ = self_signed_ip_certificate("127.0.0.1")
    write_cached_assignment(ASSIGNMENT_CACHE_PATH, _assignment_tunneling_to(7000, relay_cert))

    with serve_json(_assignment_body_with_no_certificate_for("relay-1")) as connector_url:
        assert _try_start_stack(_materials(connector_url), ProvisioningRetryState()) is None

    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["state"] == "retrying"
    assert "no relay has a certificate to pin" in status["last_error"]
