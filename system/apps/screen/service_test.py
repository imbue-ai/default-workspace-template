"""The routes over fakes: the state document, start on demand, sessions and identity, the lease verbs and their
projection onto neko, the display routes, and the watcher's notification."""

import json
import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest
import yaml
from flask.testing import FlaskClient
from websockets.sync.client import connect as connect_websocket

from app_manifest.testing import assert_serves_the_not_built_page
from mock_broker_test import FakeBroker
from mock_display_modes_test import FakeDisplayModes
from mock_install_test import FakeInstall
from mock_neko_test import FakeNeko
from mock_supervisor_test import FakeSupervisor
from mock_window_tools_test import FakeWindowTools
from screen.data_types import DisplaySettings
from screen.data_types import IceServer
from screen.data_types import IceServersAnswer
from screen.data_types import Lifecycle
from screen.data_types import MediaCandidate
from screen.data_types import NekoSessionRecord
from screen.data_types import ScreenSize
from screen.data_types import StopCause
from screen.data_types import TransportProtocol
from screen.data_types import VideoCodec
from screen.data_types import XWindow
from screen.primitives import APP_DISPLAY_NAME
from screen.primitives import NekoSessionId
from screen.primitives import XWindowId
from screen.routes import HEALTH_PATH
from screen.service import ScreenService
from screen.service import is_session_reapable
from screen.serving import serve_in_background
from testing import ManualClock
from testing import start_service_stack
from testing import wait_until

_IDENTITY = {"X-Imbue-Identity": json.dumps({"owner": True, "user_id": "u1", "email": "josh@imbue.com"})}
_VISITOR = {"X-Imbue-Identity": json.dumps({"owner": False, "user_id": "u2", "email": "mia@example.com"})}
_AGENT_A = {"X-Mngr-Agent-Id": "chat-a", "X-Mngr-Agent-Name": "Alice"}
_AGENT_B = {"X-Mngr-Agent-Id": "chat-b", "X-Mngr-Agent-Name": "Bob"}
_FIXED_VP8 = DisplaySettings(video_codec=VideoCodec.VP8, fixed_size=ScreenSize(width=1288, height=806, rate=60))


def _session(client: FlaskClient, headers: dict[str, str]) -> dict:
    answer = client.post("/api/session", headers=headers)
    assert answer.status_code == 200, answer.get_json()
    return answer.get_json()


def _titled_window(window_id: str, window_class: str, title: str) -> XWindow:
    """A window for the title to follow: only its id, class and title are read."""
    return XWindow(
        id=XWindowId(window_id),
        desktop=0,
        pid=1,
        x=0,
        y=0,
        width=10,
        height=10,
        window_class=window_class,
        title=title,
    )


def test_state_document_before_any_start_is_stopped_and_free(client: FlaskClient) -> None:
    document = client.get("/api/state").get_json()
    assert document["lifecycle"] == "stopped"
    assert document["title"] == "Screen"
    assert document["video_id"] == "watch"
    assert document["control"]["controller"] == "nobody"
    assert document["screen_size"] is None
    assert document["chromium"] == {"state": "absent", "name": None, "pending_url": None}


def test_a_page_load_starts_the_stack(
    client: FlaskClient, service: ScreenService, fake_supervisor: FakeSupervisor
) -> None:
    assert_serves_the_not_built_page(client, "/", APP_DISPLAY_NAME, HEALTH_PATH)
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)
    assert ("start", "screen-neko") in fake_supervisor.calls


def test_the_browser_launch_path_starts_the_stack_and_answers_the_root(
    client: FlaskClient, service: ScreenService
) -> None:
    answer = client.post("/launch/browser", json={"url": "https://example.com", "client_id": "c1"})
    assert answer.status_code == 200
    assert answer.get_json() == {"path": "/"}
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)


def test_connect_info_answers_the_brokers_union_and_asks_for_ice_servers_only_with_relay(
    client: FlaskClient, fake_brokers: tuple[FakeBroker, FakeBroker]
) -> None:
    desktop, gateway = fake_brokers
    desktop.candidates = (
        MediaCandidate(host="127.0.0.1", port=32771, protocol=TransportProtocol.UDP, guest_port=59000),
        MediaCandidate(host="127.0.0.1", port=32770, protocol=TransportProtocol.TCP, guest_port=22),
    )
    desktop.ice_servers = IceServersAnswer(
        ice_servers=(IceServer(urls="stun:stun.cloudflare.com:3478"),), expires_at="2026-10-17T13:00:00Z"
    )
    gateway.candidates = (MediaCandidate(host="203.0.113.7", port=40123, protocol=TransportProtocol.TCP),)
    direct = client.get("/api/connect-info").get_json()
    assert direct == {
        "ice_servers": [],
        "candidates": [
            {"host": "127.0.0.1", "port": 32771, "protocol": "udp"},
            {"host": "203.0.113.7", "port": 40123, "protocol": "tcp"},
        ],
        "expires_at": None,
    }
    relay = client.get("/api/connect-info?relay=1").get_json()
    assert relay["ice_servers"] == [{"urls": "stun:stun.cloudflare.com:3478"}]
    assert relay["expires_at"] == "2026-10-17T13:00:00Z"
    assert desktop.calls == ["candidates", "candidates", "ice_servers"]


def test_session_is_logged_in_with_the_identitys_name(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    owner = _session(client, _IDENTITY)
    assert owner["name"] == "josh"
    assert owner["is_owner"] is True
    assert owner["token"].startswith("tok-")
    visitor = _session(client, _VISITOR)
    assert visitor["name"] == "mia"
    assert visitor["is_owner"] is False
    anonymous = _session(client, {})
    assert anonymous["name"] == "Owner"
    assert fake_neko.calls.count("login:josh") == 1
    assert fake_neko.sessions[visitor["session_id"]].is_admin is False


def test_session_before_the_stack_runs_is_refused_and_starts_it(client: FlaskClient, service: ScreenService) -> None:
    answer = client.post("/api/session", headers=_IDENTITY)
    assert answer.status_code == 503
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)


def test_human_take_and_return_project_onto_neko(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    session = _session(client, _IDENTITY)
    taken = client.post("/api/control/take", json={"session_id": session["session_id"]})
    assert taken.status_code == 200
    assert taken.get_json()["controller"] == "human"
    assert taken.get_json()["human_name"] == "josh"
    # The verbs answer only once neko agrees, so the next session's first input is never a non-host's.
    assert fake_neko.host_id == session["session_id"]
    assert fake_neko.is_locked is False
    returned = client.post("/api/control/return", json={"session_id": session["session_id"]})
    assert returned.get_json()["ok"] is True
    assert returned.get_json()["controller"] == "nobody"
    assert "reset" in fake_neko.calls
    assert fake_neko.host_id is None


def test_take_control_needs_a_known_session(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    assert client.post("/api/control/take", json={"session_id": "nope"}).status_code == 404
    assert client.post("/api/control/take", json={}).status_code == 400


def test_take_control_while_stopped_is_refused(client: FlaskClient) -> None:
    assert client.post("/api/control/take", json={"session_id": "s1"}).status_code == 409


def test_agent_acquire_locks_neko_and_a_human_take_queues_the_agent(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    acquired = client.post("/api/control/acquire", json={}, headers=_AGENT_A).get_json()
    assert acquired["ok"] is True
    assert acquired["status"] == "acquired"
    assert wait_until(lambda: fake_neko.is_locked is True)
    busy = client.post("/api/control/acquire", json={}, headers=_AGENT_B).get_json()
    assert busy == {**busy, "ok": False, "status": "busy_agent", "enqueued": True}
    assert busy["waiting"] == ["Bob"]
    session = _session(client, _IDENTITY)
    client.post("/api/control/take", json={"session_id": session["session_id"]})
    state = client.get("/api/state").get_json()["control"]
    assert state["controller"] == "human"
    assert state["waiting"] == ["Alice", "Bob"]
    assert wait_until(lambda: fake_neko.is_locked is False and fake_neko.host_id == session["session_id"])
    refused = client.post("/api/control/acquire", json={}, headers=_AGENT_A).get_json()
    assert refused["status"] == "busy_human"
    reclaimed = client.post("/api/control/acquire", json={"reclaim": True}, headers=_AGENT_A).get_json()
    assert reclaimed["ok"] is True


def test_agent_release_and_handoff(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    assert client.post("/api/control/release", json={}, headers=_AGENT_A).get_json()["released"] is False
    client.post("/api/control/acquire", json={}, headers=_AGENT_A)
    handed = client.post("/api/control/handoff", json={"reason": "solve the CAPTCHA"}, headers=_AGENT_A).get_json()
    assert handed["ok"] is True
    assert handed["status"] == "handed_off"
    assert handed["controller"] == "human"
    assert handed["human_pinned"] is True
    assert handed["human_session_id"] is None
    assert handed["waiting"] == ["Alice"]
    assert client.post("/api/control/acquire", json={}, headers=_AGENT_B).get_json()["status"] == "busy_human"
    assert client.post("/api/control/handoff", json={}, headers=_AGENT_B).get_json()["status"] == "not_owner"


def test_agent_verbs_need_the_agent_header(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    for path in ("/api/control/acquire", "/api/control/release", "/api/control/handoff"):
        assert client.post(path, json={}).status_code == 400, path


def test_agent_acquire_while_stopped_starts_the_stack_and_says_starting(
    client: FlaskClient, service: ScreenService
) -> None:
    answer = client.post("/api/control/acquire", json={}, headers=_AGENT_A).get_json()
    assert answer["ok"] is False
    assert answer["status"] == "starting"
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)


def test_screenshot_is_png_by_default_and_jpeg_on_request(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    assert client.get("/api/screenshot").status_code == 409
    start_service_stack(service)
    png = client.get("/api/screenshot?quality=70")
    assert png.status_code == 200
    assert png.mimetype == "image/png"
    assert png.data.startswith(b"\x89PNG")
    assert "shot:70" in fake_neko.calls
    jpeg = client.get("/api/screenshot?format=jpeg")
    assert jpeg.mimetype == "image/jpeg"
    assert jpeg.data == fake_neko.screenshot_bytes
    assert client.get("/api/screenshot?quality=0").status_code == 400
    assert client.get("/api/screenshot?format=gif").status_code == 400


def test_windows_are_listed_and_activated(client: FlaskClient, service: ScreenService) -> None:
    tools = service.window_tools
    assert isinstance(tools, FakeWindowTools)
    tools.windows.append(
        XWindow(
            id=XWindowId("0x03600001"),
            desktop=0,
            pid=1,
            x=1,
            y=2,
            width=3,
            height=4,
            window_class="xeyes.XEyes",
            title="xeyes",
        )
    )
    assert client.get("/api/windows").status_code == 409
    start_service_stack(service)
    listed = client.get("/api/windows").get_json()["windows"]
    assert [window["title"] for window in listed] == ["xeyes"]
    assert client.post("/api/windows/0x03600001/activate").get_json() == {"activated": True}
    assert tools.activated == ["0x03600001"]
    assert client.post("/api/windows/nonsense/activate").status_code == 400


def test_run_starts_the_stack_and_launches_the_command(client: FlaskClient, service: ScreenService) -> None:
    answer = client.post("/api/run", json={"command": ["xeyes", "-geometry", "200x100"]})
    assert answer.status_code == 200
    assert answer.get_json()["pid"] == 4243
    assert client.post("/api/run", json={"command": []}).status_code == 400
    assert client.post("/api/run", json={"command": "xeyes"}).status_code == 400


def test_title_follows_the_active_window_and_reads_browser_for_chromium(
    client: FlaskClient, service: ScreenService
) -> None:
    start_service_stack(service)
    tools = service.window_tools
    assert isinstance(tools, FakeWindowTools)
    tools.windows = [
        _titled_window("0x0000001", "firefox.Firefox", "Firefox"),
        _titled_window("0x0000002", "tilion.Tilion", "Example Domain - Chromium"),
    ]
    tools.active_window_id = "0x0000001"
    service.poll_title()
    assert client.get("/api/state").get_json()["title"] == "Firefox"
    tools.active_window_id = "0x0000002"
    service.poll_title()
    assert client.get("/api/state").get_json()["title"] == "Browser"
    tools.active_window_id = None
    service.poll_title()
    assert client.get("/api/state").get_json()["title"] == "Screen"


def test_a_failed_read_of_the_active_window_leaves_the_title_as_it_was(
    client: FlaskClient, service: ScreenService
) -> None:
    start_service_stack(service)
    tools = service.window_tools
    assert isinstance(tools, FakeWindowTools)
    tools.windows = [_titled_window("0x0000001", "xeyes.XEyes", "xeyes")]
    tools.active_window_id = "0x0000001"
    service.poll_title()
    tools.failing_calls = {"active_window"}
    tools.active_window_id = None
    service.poll_title()
    assert client.get("/api/state").get_json()["title"] == "xeyes"
    tools.failing_calls = set()
    service.poll_title()
    assert client.get("/api/state").get_json()["title"] == "Screen"


def test_the_stack_ending_lets_go_of_the_display_connection(service: ScreenService) -> None:
    tools = service.window_tools
    assert isinstance(tools, FakeWindowTools)
    start_service_stack(service)
    service.poll_title()
    assert tools.connection_drop_count == 0
    service.stack.stop("the test ended it")
    assert tools.connection_drop_count == 1


def test_watcher_notification_stops_the_lifecycle_and_frees_the_lease(
    client: FlaskClient, service: ScreenService, fake_supervisor: FakeSupervisor
) -> None:
    start_service_stack(service)
    client.post("/api/control/acquire", json={}, headers=_AGENT_A)
    # A notification while the group still runs is not believed.
    assert client.post("/api/internal/stopped", json={"member": "screen-xorg", "reason": "x"}).status_code == 409
    assert client.get("/api/state").get_json()["lifecycle"] == "running"
    for member in ("screen-xorg", "screen-pulse", "screen-session", "screen-neko"):
        fake_supervisor.stop_program(member)
    answer = client.post(
        "/api/internal/stopped", json={"member": "screen-xorg", "reason": "screen-xorg exited unexpectedly"}
    )
    assert answer.status_code == 204
    document = client.get("/api/state").get_json()
    assert document["lifecycle"] == "stopped"
    assert document["stop_reason"] == "screen-xorg exited unexpectedly"
    assert document["control"]["controller"] == "nobody"
    # A member that left as the group ended does not rename the reason.
    assert (
        client.post(
            "/api/internal/stopped", json={"member": "screen-session", "reason": "screen-session exited"}
        ).status_code
        == 204
    )
    assert client.get("/api/state").get_json()["stop_reason"] == "screen-xorg exited unexpectedly"
    assert client.post("/api/session", headers=_IDENTITY).status_code == 503


def _stop_every_member(fake_supervisor: FakeSupervisor) -> None:
    for member in ("screen-xorg", "screen-pulse", "screen-session", "screen-neko"):
        fake_supervisor.stop_program(member)


def test_the_stopped_state_says_what_kind_of_end_it_was(
    client: FlaskClient, service: ScreenService, fake_supervisor: FakeSupervisor, fake_install: FakeInstall
) -> None:
    start_service_stack(service)
    service.stack.stop("Quit from the window menu")
    assert client.get("/api/state").get_json()["stop_cause"] == "requested"

    start_service_stack(service)
    _stop_every_member(fake_supervisor)
    client.post("/api/internal/stopped", json={"member": "screen-neko", "reason": "screen-neko exited", "pid": 51})
    assert client.get("/api/state").get_json()["stop_cause"] == "crashed"

    # The memory guard's ledger names the pid that left: the stop was a shed, not a crash.
    fake_install.shed_pids.add(52)
    start_service_stack(service)
    _stop_every_member(fake_supervisor)
    client.post("/api/internal/stopped", json={"member": "screen-neko", "reason": "screen-neko exited", "pid": 52})
    stopped = client.get("/api/state").get_json()
    assert (stopped["stop_cause"], stopped["stop_reason"]) == ("out_of_memory", "screen-neko exited")

    # earlyoom records a shed only once it has seen the process gone, so its record can land after the watcher's
    # notice: still a shed.
    fake_install.ledger_reads_before_shed[53] = 3
    start_service_stack(service)
    _stop_every_member(fake_supervisor)
    client.post("/api/internal/stopped", json={"member": "screen-neko", "reason": "screen-neko exited", "pid": 53})
    assert client.get("/api/state").get_json()["stop_cause"] == "out_of_memory"

    fake_supervisor.failing_programs.add("screen-neko")
    service.ensure_started()
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.STOPPED)
    assert client.get("/api/state").get_json()["stop_cause"] == "start_failed"


def test_a_stop_notice_never_overrides_what_happened_while_it_waited_for_the_shed_record(
    client: FlaskClient, service: ScreenService, fake_supervisor: FakeSupervisor, fake_install: FakeInstall
) -> None:
    # A Quit while the notice waits on the memory guard's ledger: the stop stays the one asked for.
    start_service_stack(service)
    _stop_every_member(fake_supervisor)
    fake_install.on_next_ledger_read = lambda: service.stack.stop("Quit from the window menu")
    client.post("/api/internal/stopped", json={"member": "screen-neko", "reason": "screen-neko exited", "pid": 61})
    assert (service.stack.stop_cause, service.stack.stop_reason) == (StopCause.REQUESTED, "Quit from the window menu")

    # A start begun while the notice waits is not the notice's to abort.
    start_service_stack(service)
    _stop_every_member(fake_supervisor)

    def quit_and_start_again() -> None:
        service.stack.stop("Quit from the window menu")
        service.ensure_started()

    fake_install.on_next_ledger_read = quit_and_start_again
    client.post("/api/internal/stopped", json={"member": "screen-neko", "reason": "screen-neko exited", "pid": 62})
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)
    assert service.stack.stop_cause is None


def test_a_member_that_leaves_before_the_stack_runs_ended_the_start_rather_than_crashed(
    service: ScreenService, fake_supervisor: FakeSupervisor, fake_neko: FakeNeko
) -> None:
    def a_member_leaves_while_the_start_waits_for_neko() -> None:
        _stop_every_member(fake_supervisor)
        assert service.notify_stopped("screen-neko", "screen-neko could not be started", None)

    fake_neko.on_next_health_check = a_member_leaves_while_the_start_waits_for_neko
    service.ensure_started()

    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.STOPPED)
    assert (service.stack.stop_cause, service.stack.stop_reason) == (
        StopCause.START_FAILED,
        "screen-neko could not be started",
    )


def test_an_install_that_failed_this_boot_is_reported_while_the_stack_waits_for_it(
    client: FlaskClient, service: ScreenService, fake_install: FakeInstall
) -> None:
    fake_install.missing_stack = "waiting for env-converge to install neko"
    fake_install.failure = (
        "env-converge ran system/scripts/env.d/2000-screen.sh in this boot and it failed (exit code 1)"
    )
    service.ensure_started()
    assert wait_until(lambda: service.stack.install_failure is not None)
    installing = client.get("/api/state").get_json()
    assert installing["lifecycle"] == "installing"
    assert installing["install_reason"] == "waiting for env-converge to install neko"
    assert "exit code 1" in installing["install_failure"]
    # A later run of the unit installs it after all: the stack comes up and the failure is gone.
    fake_install.missing_stack = None
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING)
    assert client.get("/api/state").get_json()["install_failure"] is None


def test_watcher_notification_is_loopback_only(client: FlaskClient) -> None:
    answer = client.post("/api/internal/stopped", json={"member": "x"}, environ_base={"REMOTE_ADDR": "10.0.0.9"})
    assert answer.status_code == 403


def test_neko_host_events_record_an_implicit_human_and_its_leaving(
    client: FlaskClient, service: ScreenService
) -> None:
    start_service_stack(service)
    session = _session(client, _IDENTITY)
    service.handle_neko_event(
        "control/host", {"id": session["session_id"], "has_host": True, "host_id": session["session_id"]}
    )
    control = client.get("/api/state").get_json()["control"]
    assert control["controller"] == "human"
    assert control["human_pinned"] is False
    assert control["human_name"] == "josh"
    service.handle_neko_event("control/host", {"id": session["session_id"], "has_host": False})
    assert client.get("/api/state").get_json()["control"]["controller"] == "nobody"


def test_the_services_own_host_changes_echoed_by_neko_do_not_move_the_lease(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    """neko reports the host changes the service makes (give, reset) on the same socket as a human's, naming its
    API session as the initiator; one that arrives after the lease has moved on must not re-grant a session that
    has already returned control, which would make the next human's first input a non-host's and drop it."""
    start_service_stack(service)
    session = _session(client, _IDENTITY)
    assert client.post("/api/control/take", json={"session_id": session["session_id"]}).status_code == 200
    assert fake_neko.host_id == session["session_id"]
    assert client.post("/api/control/return", json={"session_id": session["session_id"]}).get_json()["ok"] is True
    assert fake_neko.host_id is None
    calls_before = list(fake_neko.calls)
    # The echo of the give, delivered late, then the echo of the reset.
    service.handle_neko_event("control/host", {"id": "API", "has_host": True, "host_id": session["session_id"]})
    assert client.get("/api/state").get_json()["control"]["controller"] == "nobody"
    service.handle_neko_event("control/host", {"id": "API", "has_host": False})
    assert client.get("/api/state").get_json()["control"]["controller"] == "nobody"
    assert fake_neko.calls == calls_before
    # The next human's first input still takes the uncontrolled Screen.
    other = _session(client, _IDENTITY)
    service.handle_neko_event(
        "control/host", {"id": other["session_id"], "has_host": True, "host_id": other["session_id"]}
    )
    control = client.get("/api/state").get_json()["control"]
    assert control["controller"] == "human"
    assert control["human_session_id"] == other["session_id"]


def test_the_services_own_session_becoming_host_is_ignored(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    own = next(record for record in fake_neko.sessions.values() if record.is_admin)
    service.handle_neko_event("control/host", {"id": own.session_id, "has_host": True, "host_id": own.session_id})
    assert client.get("/api/state").get_json()["control"]["controller"] == "nobody"


def test_screen_size_follows_nekos_events(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    service.handle_neko_event("system/init", {"screen_size": {"width": 1280, "height": 720, "rate": 60}})
    assert client.get("/api/state").get_json()["screen_size"] == {"width": 1280, "height": 720, "rate": 60}
    service.handle_neko_event("screen/updated", {"id": "x", "width": 1600, "height": 900, "rate": 60})
    assert client.get("/api/state").get_json()["screen_size"]["width"] == 1600


def test_disconnected_sessions_are_reaped_after_ten_minutes(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    session = _session(client, _IDENTITY)
    now = datetime.now(timezone.utc)
    old = (now - timedelta(minutes=11)).isoformat()
    recent = (now - timedelta(minutes=2)).isoformat()
    fake_neko.sessions[session["session_id"]] = fake_neko.sessions[session["session_id"]].model_copy(
        update={"is_connected": False, "not_connected_since": old}
    )
    fake_neko.sessions["fresh"] = NekoSessionRecord(
        session_id=NekoSessionId("fresh"), name="x", is_admin=False, is_connected=False, not_connected_since=recent
    )
    assert service.reap_disconnected_sessions(now) == 1
    assert session["session_id"] not in fake_neko.sessions
    assert "fresh" in fake_neko.sessions
    assert is_session_reapable(None, False, now) is False
    assert is_session_reapable(old, True, now) is False


def test_the_events_socket_sends_the_state_first_and_then_changes(app, service: ScreenService) -> None:
    with serve_in_background("127.0.0.1", 0, app) as server:
        port = server.socket.getsockname()[1]
        with connect_websocket(f"ws://127.0.0.1:{port}/api/ws", open_timeout=5) as socket_client:
            first = json.loads(socket_client.recv(timeout=5))
            assert first["type"] == "state"
            assert first["lifecycle"] == "stopped"
            start_service_stack(service)
            seen: list[str] = []
            deadline_reached = False
            while not deadline_reached:
                document = json.loads(socket_client.recv(timeout=5))
                seen.append(document["lifecycle"])
                if document["lifecycle"] == "running":
                    deadline_reached = True
            assert "starting" in seen


def test_state_broadcasts_do_not_block_when_no_viewer_listens(service: ScreenService) -> None:
    start_service_stack(service)
    done = threading.Event()

    def poll_many() -> None:
        for _ in range(50):
            service.poll_title()
        done.set()

    threading.Thread(target=poll_many).start()
    assert done.wait(timeout=5.0)


def test_lease_checkpoint_is_written_under_the_state_dir(
    client: FlaskClient, service: ScreenService, tmp_path: Path
) -> None:
    start_service_stack(service)
    client.post("/api/control/acquire", json={}, headers=_AGENT_A)
    record = json.loads((tmp_path / "state" / "control.json").read_text())
    assert record["controller"] == "AGENT"
    assert record["owner_agent_id"] == "chat-a"


def _controlling_session(client: FlaskClient, service: ScreenService) -> dict:
    session = _session(client, _IDENTITY)
    assert client.post("/api/control/take", json={"session_id": session["session_id"]}).status_code == 200
    return session


def test_the_controllers_size_report_adds_a_mode_and_resizes_through_neko(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko, fake_display_modes: FakeDisplayModes
) -> None:
    start_service_stack(service)
    session = _controlling_session(client, service)
    answer = client.post("/api/screen-size", json={"width": 1437, "height": 791, "session_id": session["session_id"]})
    assert answer.status_code == 200
    assert answer.get_json() == {
        "applied": True,
        "reason": None,
        "screen_size": {"width": 1424, "height": 784, "rate": 60},
    }
    assert [addition.modeline.name for addition in fake_display_modes.added] == ["1424x784_60"]
    assert fake_display_modes.added[0].output == "DUMMY0"
    assert "size:1424x784" in fake_neko.calls
    assert client.get("/api/state").get_json()["screen_size"] == {"width": 1424, "height": 784, "rate": 60}
    recorded = json.loads((service.state_dir / "modes.json").read_text())
    assert recorded["modes"] == [{"name": "1424x784_60", "width": 1424, "height": 784}]


def test_a_seeded_size_adds_no_mode_and_the_same_size_again_is_a_no_op(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko, fake_display_modes: FakeDisplayModes
) -> None:
    start_service_stack(service)
    session = _controlling_session(client, service)
    body = {"width": 1280, "height": 720, "session_id": session["session_id"]}
    assert client.post("/api/screen-size", json=body).get_json()["applied"] is True
    assert fake_display_modes.added == []
    assert fake_neko.calls.count("size:1280x720") == 1
    assert client.post("/api/screen-size", json=body).get_json()["applied"] is True
    assert fake_neko.calls.count("size:1280x720") == 1


def test_a_non_controllers_size_report_is_ignored(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    _controlling_session(client, service)
    watcher = _session(client, _VISITOR)
    answer = client.post("/api/screen-size", json={"width": 1280, "height": 720, "session_id": watcher["session_id"]})
    assert answer.status_code == 200
    assert answer.get_json()["applied"] is False
    assert answer.get_json()["reason"] == "not the controller"
    assert not any(call.startswith("size:") for call in fake_neko.calls)


@pytest.mark.parametrize("display_settings", [_FIXED_VP8])
def test_a_fixed_size_is_rendered_at_start_and_no_report_resizes_it(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko, fake_display_modes: FakeDisplayModes
) -> None:
    start_service_stack(service)
    neko_yaml = yaml.safe_load((service.state_dir / "neko.yaml").read_text())
    assert neko_yaml["desktop"]["screen"] == "1288x806@60"
    assert neko_yaml["capture"]["video"]["codec"] == "vp8"
    assert '    Modes "1288x806_60" ' in (service.state_dir / "xorg.conf").read_text()
    session = _controlling_session(client, service)
    for body in ({"width": 704, "height": 480, "session_id": session["session_id"]}, {"width": 1024, "height": 768}):
        answer = client.post("/api/screen-size", json=body)
        assert answer.status_code == 200
        assert answer.get_json()["applied"] is False
        assert answer.get_json()["reason"] == "fixed size"
    assert not any(call.startswith("size:") for call in fake_neko.calls)
    assert fake_display_modes.added == []


def test_a_size_request_with_no_session_is_the_commands_and_is_applied(
    client: FlaskClient, service: ScreenService, fake_neko: FakeNeko
) -> None:
    start_service_stack(service)
    answer = client.post("/api/screen-size", json={"width": 1024, "height": 768})
    assert answer.get_json()["screen_size"] == {"width": 1024, "height": 768, "rate": 60}
    assert "size:1024x768" in fake_neko.calls


def test_size_requests_are_validated_and_need_a_running_stack(client: FlaskClient, service: ScreenService) -> None:
    assert client.post("/api/screen-size", json={"width": "wide", "height": 720}).status_code == 400
    assert client.post("/api/screen-size", json={"width": 0, "height": 720}).status_code == 400
    assert client.post("/api/screen-size", json={"width": 1280, "height": 720}).status_code == 409
    start_service_stack(service)
    assert client.post("/api/screen-size", json={"width": 1280, "height": 720}).status_code == 200


def test_the_modes_record_is_cleared_when_the_stack_ends(
    client: FlaskClient, service: ScreenService, fake_display_modes: FakeDisplayModes
) -> None:
    start_service_stack(service)
    client.post("/api/screen-size", json={"width": 1024, "height": 768})
    assert (service.state_dir / "modes.json").exists()
    service.stack.stop("the test ended it")
    assert not (service.state_dir / "modes.json").exists()


def test_the_profile_follows_input_and_the_lease(
    client: FlaskClient, service: ScreenService, manual_clock: ManualClock
) -> None:
    start_service_stack(service)
    # A start counts as activity, so a fresh Screen streams at watch.
    assert client.get("/api/state").get_json()["video_id"] == "watch"
    session = _controlling_session(client, service)
    assert client.post("/api/input-seen", json={"session_id": session["session_id"]}).status_code == 204
    assert client.get("/api/state").get_json()["video_id"] == "control"
    manual_clock.advance(11)
    assert service.refresh_profile() == "watch"
    manual_clock.advance(50)
    assert service.refresh_profile() == "idle"
    assert client.post("/api/input-seen", json={"session_id": session["session_id"]}).status_code == 204
    assert client.get("/api/state").get_json()["video_id"] == "control"
    # An agent's lease is never idle, and its commands count as input.
    client.post("/api/control/return", json={"session_id": session["session_id"]})
    acquired = client.post("/api/control/acquire", headers=_AGENT_A, json={})
    assert acquired.get_json()["ok"] is True
    manual_clock.advance(600)
    assert service.refresh_profile() == "watch"
    client.post("/api/control/release", headers=_AGENT_A)
    manual_clock.advance(61)
    assert service.refresh_profile() == "idle"


@pytest.mark.parametrize("display_settings", [DisplaySettings(pinned_video_id="control")])
def test_a_pinned_profile_is_streamed_from_the_start_whatever_the_lease_and_input(
    client: FlaskClient, service: ScreenService, manual_clock: ManualClock
) -> None:
    assert client.get("/api/state").get_json()["video_id"] == "control"
    start_service_stack(service)
    assert client.get("/api/state").get_json()["video_id"] == "control"
    manual_clock.advance(61)
    assert service.refresh_profile() == "control"
    acquired = client.post("/api/control/acquire", headers=_AGENT_A, json={})
    assert acquired.get_json()["ok"] is True
    assert service.refresh_profile() == "control"
    client.post("/api/control/release", headers=_AGENT_A)
    session = _controlling_session(client, service)
    assert client.post("/api/input-seen", json={"session_id": session["session_id"]}).status_code == 204
    manual_clock.advance(600)
    assert service.refresh_profile() == "control"
    service.stack.stop("the test ended it")
    assert client.get("/api/state").get_json()["video_id"] == "control"


def test_input_seen_needs_a_known_session(client: FlaskClient, service: ScreenService) -> None:
    start_service_stack(service)
    assert client.post("/api/input-seen", json={}).status_code == 400
    assert client.post("/api/input-seen", json={"session_id": "nope"}).status_code == 404


def test_a_profile_change_is_announced_on_the_events_socket(
    app, service: ScreenService, client: FlaskClient, manual_clock: ManualClock
) -> None:
    start_service_stack(service)
    with serve_in_background("127.0.0.1", 0, app) as server:
        port = server.socket.getsockname()[1]
        with connect_websocket(f"ws://127.0.0.1:{port}/api/ws", open_timeout=5) as socket_client:
            assert json.loads(socket_client.recv(timeout=5))["type"] == "state"
            manual_clock.advance(61)
            assert service.refresh_profile() == "idle"
            seen: list[dict] = []
            while not any(document.get("type") == "profile" for document in seen):
                seen.append(json.loads(socket_client.recv(timeout=5)))
            profile = next(document for document in seen if document["type"] == "profile")
            assert profile["video_id"] == "idle"
