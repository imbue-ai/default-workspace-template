"""Shared helpers for the Screen's tests."""

import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from typing import Final

from flask.testing import FlaskClient
from pydantic import Field
from pydantic import PrivateAttr
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import Server
from websockets.sync.server import ServerConnection
from websockets.sync.server import serve

from imbue.imbue_common.mutable_model import MutableModel
from mock_chromium_test import FakeCdpClient
from mock_chromium_test import FakeCdpConnector
from mock_chromium_test import FakeChromiumLauncher
from mock_messenger_test import RecordingMessenger
from screen.browser_fleet import Browser
from screen.browser_fleet import BrowserFleet
from screen.browser_manifest import BrowserManifest
from screen.browser_manifest import ManifestStore
from screen.cdp_proxy import ProxyServer
from screen.control import ScreenControl
from screen.data_types import Lifecycle
from screen.errors import SupervisorError
from screen.interfaces import ProgramState
from screen.interfaces import SupervisorInterface
from screen.neko_config import PULSE_SOCKET_PATH
from screen.primitives import DISPLAY
from screen.primitives import NEKO_PROGRAM
from screen.primitives import PULSE_PROGRAM
from screen.primitives import RUNTIME_DIR
from screen.primitives import SESSION_PROGRAM
from screen.primitives import STACK_PROGRAMS
from screen.primitives import XORG_PROGRAM
from screen.service import ScreenService
from screen.stack import NEKO_BINARY_PATH
from screen.stack import NEKO_YAML_FILENAME
from screen.stack import PULSE_SCRIPT_FILENAME
from screen.stack import SESSION_BUS_CONF_FILENAME
from screen.stack import XORG_CONF_FILENAME

_DEFAULT_WAIT_SECONDS: Final[float] = 10.0
_POLL_SECONDS: Final[float] = 0.02
# What the fleet's launch and restore threads and the service's window-fit threads are all named with.
_BROWSER_THREAD_NAME_PREFIX: Final[str] = "screen-browser-"


class ManualClock:
    """A monotonic clock a test advances by hand, standing in for ``time.monotonic``."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def wait_until(predicate: Callable[[], bool], timeout_seconds: float = _DEFAULT_WAIT_SECONDS) -> bool:
    """Poll ``predicate`` until it holds or the deadline passes."""
    deadline = time.monotonic() + timeout_seconds
    pause = threading.Event()
    while time.monotonic() < deadline:
        if predicate():
            return True
        pause.wait(_POLL_SECONDS)
    return predicate()


def wait_for_browser_threads() -> None:
    """Wait until every launch, restore and window-fit thread has ended, so that whatever a launch does to the
    browser's windows has happened (a launch thread starts its fit thread before it ends)."""
    assert wait_until(
        lambda: not any(thread.name.startswith(_BROWSER_THREAD_NAME_PREFIX) for thread in threading.enumerate())
    )


def start_service_stack(service: ScreenService) -> None:
    """Start the stack through its on-demand path and wait until it runs."""
    service.ensure_started()
    assert wait_until(lambda: service.stack.lifecycle == Lifecycle.RUNNING), service.stack.stop_reason


def start_browser(client: FlaskClient, service: ScreenService) -> str:
    """Start the stack and the one browser through the launch path and wait until Chromium runs; its name."""
    answer = client.post("/launch/browser", json={"client_id": "c1"})
    assert answer.status_code == 200, answer.get_json()
    browser = service.fleet.the_browser()
    assert browser is not None
    assert wait_until(lambda: browser.is_running), browser.lifecycle
    return str(browser.name)


class FakeChromiumServer(MutableModel):
    """A stand-in for Chromium's debug endpoint: ``/json/version`` and ``/json/list`` over HTTP, and a browser
    WebSocket that answers the target domain's calls over a tab list in memory (``Target.getTargets`` in reverse
    order, as Chromium's arbitrary order would have it; ``Target.setDiscoverTargets`` replays ``targetCreated`` in
    creation order), records every frame, and echoes anything else with an empty result."""

    model_config = {"arbitrary_types_allowed": True}

    targets: list[dict[str, Any]] = Field(default_factory=list, description="The targets, in creation order")
    frames: list[dict[str, Any]] = Field(default_factory=list, description="Every frame received, in order")
    unanswered_methods: set[str] = Field(default_factory=set, description="Methods whose reply is never sent")
    _http: ThreadingHTTPServer | None = PrivateAttr(default=None)
    _socket_server: Server | None = PrivateAttr(default=None)
    _threads: list[threading.Thread] = PrivateAttr(default_factory=list)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    @property
    def http_endpoint(self) -> str:
        assert self._http is not None
        return f"http://127.0.0.1:{self._http.server_address[1]}"

    @property
    def websocket_url(self) -> str:
        assert self._socket_server is not None
        return f"ws://127.0.0.1:{self._socket_server.socket.getsockname()[1]}/devtools/browser/fake"

    def __enter__(self) -> "FakeChromiumServer":
        self._socket_server = serve(self._handle, "127.0.0.1", 0, max_size=None)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.rstrip("/").endswith("/json/version"):
                    body = json.dumps({"Browser": "Chrome/153", "webSocketDebuggerUrl": server.websocket_url})
                elif self.path.rstrip("/").endswith("/json/list"):
                    body = json.dumps(
                        [
                            {**target, "webSocketDebuggerUrl": server.websocket_url, "devtoolsFrontendUrl": "/x"}
                            for target in server.targets
                        ]
                    )
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                encoded = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._threads = [
            threading.Thread(target=self._socket_server.serve_forever, daemon=True),
            threading.Thread(target=self._http.serve_forever, daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        if self._http is not None:
            self._http.shutdown()
            self._http.server_close()
        if self._socket_server is not None:
            self._socket_server.shutdown()
        for thread in self._threads:
            thread.join(timeout=5)

    def _handle(self, connection: ServerConnection) -> None:
        try:
            for raw in connection:
                frame = json.loads(raw)
                with self._lock:
                    self.frames.append(frame)
                for reply in self._answer(frame):
                    connection.send(json.dumps(reply))
        except ConnectionClosed:
            pass

    def _answer(self, frame: dict[str, Any]) -> list[dict[str, Any]]:
        method = frame.get("method")
        params = frame.get("params") or {}
        if method in self.unanswered_methods:
            return []
        if method == "Target.setDiscoverTargets":
            events = [
                {"method": "Target.targetCreated", "params": {"targetInfo": dict(target)}} for target in self.targets
            ]
            return [*events, {"id": frame["id"], "result": {}}]
        if method == "Target.getTargets":
            return [
                {"id": frame["id"], "result": {"targetInfos": [dict(target) for target in reversed(self.targets)]}}
            ]
        if method == "Target.createTarget":
            target = {"targetId": f"t{len(self.targets) + 1}", "type": "page", "url": params["url"], "title": ""}
            self.targets.append(target)
            return [
                {"method": "Target.targetCreated", "params": {"targetInfo": dict(target)}},
                {"id": frame["id"], "result": {"targetId": target["targetId"]}},
            ]
        if method == "Target.closeTarget":
            self.targets = [target for target in self.targets if target["targetId"] != params["targetId"]]
            return [
                {"method": "Target.targetDestroyed", "params": {"targetId": params["targetId"]}},
                {"id": frame["id"], "result": {"success": True}},
            ]
        if method == "Target.attachToTarget":
            return [{"id": frame["id"], "result": {"sessionId": f"session-{params['targetId']}"}}]
        if method == "Runtime.evaluate":
            is_first = frame.get("sessionId") == f"session-{self.targets[0]['targetId']}" if self.targets else False
            return [{"id": frame["id"], "result": {"result": {"type": "boolean", "value": is_first}}}]
        if method == "Browser.getVersion":
            return [{"id": frame["id"], "result": {"product": "Chrome/153"}}]
        if method == "Browser.close":
            return [{"id": frame["id"], "error": {"code": -32000, "message": "never reached"}}]
        return [{"id": frame["id"], "result": {}}]


def display_bus_groups() -> dict[int, int]:
    """Every D-Bus daemon running for the Screen's display, by pid, with its process group."""
    groups: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
            environment = (entry / "environ").read_bytes().split(b"\0")
            group = os.getpgid(int(entry.name))
        except OSError:
            continue
        if (
            Path(argv[0].decode(errors="replace")).name == "dbus-daemon"
            and f"DISPLAY={DISPLAY}".encode() in environment
        ):
            groups[int(entry.name)] = group
    return groups


class SubprocessSupervisor(SupervisorInterface):
    """The group's programs as plain subprocesses with the drop-ins' commands, each in a process group of its own
    that a stop signals whole, as the drop-ins' ``stopasgroup`` and ``killasgroup`` have supervisord do, for a test
    that runs the real stack where no supervisord does (the workspace image's CI run)."""

    model_config = {"arbitrary_types_allowed": True}

    state_dir: Path = Field(frozen=True, description="Where the rendered configuration is")
    log_dir: Path = Field(frozen=True, description="Where each program's output goes")
    processes: dict[str, subprocess.Popen[bytes]] = Field(default_factory=dict, description="Live processes")

    def _command(self, program: str) -> list[str]:
        if program == XORG_PROGRAM:
            return [
                "Xorg",
                DISPLAY,
                "-config",
                str(self.state_dir / XORG_CONF_FILENAME),
                "-noreset",
                "-nolisten",
                "tcp",
                "-novtswitch",
                "-logfile",
                str(self.log_dir / "Xorg.log"),
            ]
        if program == PULSE_PROGRAM:
            return [
                "pulseaudio",
                "--daemonize=no",
                "--exit-idle-time=-1",
                "--disallow-exit",
                "--disallow-module-loading",
                "-nF",
                str(self.state_dir / PULSE_SCRIPT_FILENAME),
            ]
        if program == SESSION_PROGRAM:
            return [
                "dbus-run-session",
                f"--config-file={self.state_dir / SESSION_BUS_CONF_FILENAME}",
                "--",
                "startxfce4",
            ]
        if program == NEKO_PROGRAM:
            return [str(NEKO_BINARY_PATH), "serve", "--config", str(self.state_dir / NEKO_YAML_FILENAME)]
        raise SupervisorError(f"no command for {program}")

    def start_program(self, program: str) -> None:
        if program in self.processes and self.processes[program].poll() is None:
            return
        self.log_dir.mkdir(parents=True, exist_ok=True)
        environment = {
            **os.environ,
            "DISPLAY": DISPLAY,
            "XDG_RUNTIME_DIR": RUNTIME_DIR,
            "PULSE_SERVER": f"unix:{PULSE_SOCKET_PATH}",
        }
        with (self.log_dir / f"{program}.log").open("ab") as log:
            self.processes[program] = subprocess.Popen(
                self._command(program), env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
            )

    def stop_program(self, program: str) -> None:
        process = self.processes.get(program)
        if process is None or process.poll() is not None:
            return
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)

    def program_state(self, program: str) -> ProgramState:
        process = self.processes.get(program)
        if process is None:
            return ProgramState.STOPPED
        if process.poll() is None:
            return ProgramState.RUNNING
        return ProgramState.EXITED if process.returncode != 0 or program in self.processes else ProgramState.STOPPED

    def program_pid(self, program: str) -> int | None:
        process = self.processes.get(program)
        if process is None or process.poll() is not None:
            return None
        return process.pid

    def kill_program(self, program: str) -> None:
        """End a program the way memory pressure would."""
        process = self.processes[program]
        process.kill()
        process.wait(timeout=10)

    def stop_everything(self) -> None:
        for program in reversed(STACK_PROGRAMS):
            self.stop_program(program)


class FleetHarness:
    """A fleet over fakes, with the Screen's lease and every event it raised."""

    def __init__(self, tmp_path: Path, max_browsers: int = 1) -> None:
        self.clock = ManualClock()
        self.messenger = RecordingMessenger()
        self.control = ScreenControl(
            messenger=self.messenger,
            on_changed=lambda view: None,
            on_handoff_request=lambda name, reason: None,
            record_path=None,
            clock=self.clock,
        )
        self.launcher = FakeChromiumLauncher()
        self.connector = FakeCdpConnector()
        self.proxy_server = ProxyServer(requested_port=0)
        self.store = ManifestStore(path=tmp_path / "apps" / "browser" / "instances.json")
        self.profile_root = tmp_path / "profiles"
        self.changes = 0
        self.kicks = 0
        self.running: list[str] = []
        self.touched: list[str] = []
        self.install_reason: str | None = None

        def changed() -> None:
            self.changes += 1

        def kicked() -> None:
            self.kicks += 1

        self.fleet = BrowserFleet(
            launcher=self.launcher,
            cdp_connector=self.connector,
            proxy_server=self.proxy_server,
            manifest_store=self.store,
            profile_root=self.profile_root,
            executable=tmp_path / "tilion",
            install_check=lambda: self.install_reason,
            environment=lambda: {"DISPLAY": ":4242"},
            is_sandbox_disabled=True,
            control=self.control,
            on_changed=changed,
            on_agent_activity=lambda agent_id: self.touched.append(str(agent_id)),
            on_chromium_processes_expected=kicked,
            on_browser_running=lambda name: self.running.append(str(name)),
            max_browsers=max_browsers,
            clock=self.clock,
        )

    def stack_up(self) -> None:
        self.fleet.on_stack_running()
        assert wait_until(lambda: self.store.path.exists() or not self.fleet.browsers())

    def running_browser(self, start_url: str | None = None) -> Browser:
        browser = self.fleet.ensure_browser(start_url)
        assert wait_until(lambda: browser.is_running), browser.lifecycle
        return browser

    def manifest(self) -> BrowserManifest:
        loaded = self.store.read()
        assert loaded is not None
        return loaded

    def cdp(self) -> FakeCdpClient:
        return self.connector.clients[-1]
