import json
import sys
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from share_gateway.assignment import RelayAssignment
from share_gateway.materials import GATEWAY_STATUS_FILE
from share_gateway.materials import ShareMaterials
from share_gateway.runner import POLL_INTERVAL_SECONDS
from share_gateway.runner import STATUS_HEARTBEAT_INTERVAL
from share_gateway.runner import ShareStack
from share_gateway.runner import _heartbeat_gateway_status
from share_gateway.runner import _is_status_heartbeat_due
from share_gateway.runner import _try_setup_inotify
from share_gateway.runner import _verify_relays_if_due
from share_gateway.runner import _wait_for_change_inotify
from share_gateway.testing import self_signed_ip_certificate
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


def _stack_tunneling_to(relay_port: int, pinned_cert_pem: str) -> ShareStack:
    workspace_domain = "abc.def.us1.example.com"
    materials = ShareMaterials(
        workspace_domain=workspace_domain,
        relay_token="tok",
        connector_url=f"https://connector.{workspace_domain}",
        broker_url=f"https://accounts.{workspace_domain}",
        chrome_origin="",
        is_chrome_origin_refused=False,
    )
    assignment = RelayAssignment(
        endpoint_by_relay_id={"relay-1": ("127.0.0.1", relay_port)},
        tls_cert_pem_by_relay_id={"relay-1": pinned_cert_pem},
        poll_seconds=60,
        media_port=None,
        published_endpoints=[],
    )
    return ShareStack(materials, "auth-label", assignment)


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
    assert status["error_kind"] == "relay_certificate_mismatch"
    assert "relay-1" in status["last_error"]

    # The once-a-minute restamp of the "up" status keeps reporting it.
    stack.last_status_heartbeat = datetime.now(timezone.utc) - STATUS_HEARTBEAT_INTERVAL
    _heartbeat_gateway_status(stack, datetime.now(timezone.utc))
    assert json.loads(GATEWAY_STATUS_FILE.read_text())["error_kind"] == "relay_certificate_mismatch"

    with serve_tls(relay_cert, relay_key) as relay_port:
        stack.assignment = _stack_tunneling_to(relay_port, relay_cert).assignment
        stack.last_relay_verification = None
        _verify_relays_if_due(stack)
    status = json.loads(GATEWAY_STATUS_FILE.read_text())
    assert status["error_kind"] is None
    assert status["last_error"] == ""
