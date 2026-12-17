"""Shared test fakes for the system_interface package.

Houses the supervisord-shaped fake the liveness tests and the stop/start routes run
against, the loopback server the WebSocket tests need, and `build_test_state`, the
test-side composition root: it builds a `SystemInterfaceState` over a fresh state
directory, mirroring `main.build_production_state` without ever starting the shell.
"""

from __future__ import annotations

import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xmlrpc.client
from collections.abc import Generator
from collections.abc import Mapping
from contextlib import closing
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from xmlrpc.server import SimpleXMLRPCDispatcher
from xmlrpc.server import SimpleXMLRPCRequestHandler

import simple_websocket
from app_manifest.registry_location import registry_path
from flask import Flask
from pydantic import Field
from share_grants.agent_grants import AGENT_LAST_SEEN_FILE
from werkzeug.serving import LISTEN_QUEUE
from workspace_backups.exports import BackupExports

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.system_interface.app_context import DEFAULT_STATIC_DIRECTORY
from imbue.system_interface.app_context import SystemInterfaceState
from imbue.system_interface.config import Config
from imbue.system_interface.presence import PresenceStore
from imbue.system_interface.presence import build_presence_announcer
from imbue.system_interface.presence import utc_now
from imbue.system_interface.profiles import PROFILES_DIRECTORY_NAME
from imbue.system_interface.profiles import ProfileResolver
from imbue.system_interface.roster import RosterSource
from imbue.system_interface.roster import RosterWatch
from imbue.system_interface.roster import build_roster_announcer
from imbue.system_interface.shell.app_lifecycle import IDLE_SWEEP_INTERVAL_SECONDS
from imbue.system_interface.shell.app_lifecycle import NO_WINDOWS_GRACE_SECONDS
from imbue.system_interface.shell.inventory import AppInventory
from imbue.system_interface.shell.launches import LaunchPoster
from imbue.system_interface.shell.state import build_shell_state
from imbue.system_interface.workspace_name import workspace_name_source
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster
from imbue.system_interface.wsgi import make_threaded_server

# The workspace's browser engine is Fortress (a stealth-patched Chromium fork)
# provisioned by env-converge. Playwright's own browser-cache lookup only
# auto-discovers builds Playwright downloaded itself, so launches must name
# this binary explicitly via ``executable_path`` (see the
# ``browser_type_launch_args`` fixture override in ``conftest.py``).
FORTRESS_CHROMIUM_PATH = Path("/opt/fortress/tilion-fortress/tilion")


class _FakeSupervisorRequestHandler(SimpleXMLRPCRequestHandler):
    """XML-RPC request handler usable over a unix socket."""

    # TCP_NODELAY is meaningless (and an error) on a unix socket.
    disable_nagle_algorithm = False

    def address_string(self) -> str:
        # A unix socket has no peer address; the base implementation indexes
        # into an empty client_address and dies mid-request.
        return "unix-socket"


class _UnixSocketXmlRpcServer(socketserver.ThreadingUnixStreamServer, SimpleXMLRPCDispatcher):
    """A minimal XML-RPC server over a unix socket."""

    # Read by SimpleXMLRPCRequestHandler on every request.
    logRequests = False

    def __init__(self, socket_path: str) -> None:
        SimpleXMLRPCDispatcher.__init__(self, allow_none=False, encoding=None)
        socketserver.ThreadingUnixStreamServer.__init__(self, socket_path, _FakeSupervisorRequestHandler)


# supervisord's own fault codes (supervisor.xmlrpc.Faults), restated for the fake.
_SUPERVISOR_FAULT_BAD_NAME = 10
_SUPERVISOR_FAULT_ALREADY_STARTED = 60
_SUPERVISOR_FAULT_NOT_RUNNING = 70


class FakeSupervisorServer:
    """A supervisord-shaped XML-RPC server over a unix socket.

    Implements exactly the slice of the supervisor RPC namespace the liveness
    module uses -- ``getAllProcessInfo`` / ``startProcess`` / ``stopProcess`` /
    ``tailProcessStderrLog`` -- over ``statename_by_program`` and
    ``stderr_by_program``, with the same answers and fault codes supervisord
    gives, so both the probes and the stop/start actions are tested against
    the real transport rather than a faked-out client.
    """

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self.statename_by_program: dict[str, str] = {}
        self.pid_by_program: dict[str, int] = {}
        # Each program's stderr log, as the file supervisord keeps it.
        self.stderr_by_program: dict[str, str] = {}
        # Lets tests assert on the sweep's RPC economy (e.g. that a registry
        # with no supervised rows makes no supervisord call at all).
        self.get_all_process_info_call_count = 0
        self._server = _UnixSocketXmlRpcServer(str(socket_path))
        self._server.register_function(self._get_all_process_info, "supervisor.getAllProcessInfo")
        self._server.register_function(self._start_process, "supervisor.startProcess")
        self._server.register_function(self._stop_process, "supervisor.stopProcess")
        self._server.register_function(self._tail_process_stderr_log, "supervisor.tailProcessStderrLog")
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    # The dispatch protocol hands every RPC argument over as a marshallable
    # value, so the handlers take ``object`` and stringify -- exactly what the
    # wire delivers.
    def _get_all_process_info(self) -> list[dict[str, str | int]]:
        self.get_all_process_info_call_count += 1
        return [
            {"name": program, "statename": statename, "pid": self.pid_by_program.get(program, 0)}
            for program, statename in self.statename_by_program.items()
        ]

    def _start_process(self, name: object, _wait: object) -> bool:
        program = str(name)
        if program not in self.statename_by_program:
            raise xmlrpc.client.Fault(_SUPERVISOR_FAULT_BAD_NAME, f"BAD_NAME: {program}")
        if self.statename_by_program[program] in ("RUNNING", "STARTING"):
            raise xmlrpc.client.Fault(_SUPERVISOR_FAULT_ALREADY_STARTED, f"ALREADY_STARTED: {program}")
        self.statename_by_program[program] = "RUNNING"
        return True

    def _stop_process(self, name: object, _wait: object) -> bool:
        program = str(name)
        if program not in self.statename_by_program:
            raise xmlrpc.client.Fault(_SUPERVISOR_FAULT_BAD_NAME, f"BAD_NAME: {program}")
        if self.statename_by_program[program] not in ("RUNNING", "STARTING"):
            raise xmlrpc.client.Fault(_SUPERVISOR_FAULT_NOT_RUNNING, f"NOT_RUNNING: {program}")
        self.statename_by_program[program] = "STOPPED"
        return True

    def _tail_process_stderr_log(self, name: object, offset: object, length: object) -> list[str | int | bool]:
        """``[bytes, offset, overflow]`` as supervisord's ``tailFile`` answers: at most ``length`` bytes ending at the
        end of the log once the log is longer than ``offset + length`` (overflow set), the log's size as the offset."""
        program = str(name)
        if program not in self.statename_by_program:
            raise xmlrpc.client.Fault(_SUPERVISOR_FAULT_BAD_NAME, f"BAD_NAME: {program}")
        log = self.stderr_by_program.get(program, "")
        start = int(str(offset))
        count = int(str(length))
        is_overflow = len(log) > start + count
        if is_overflow:
            start = len(log) - 1
        if start + count > len(log):
            if start > len(log) - 1:
                count = 0
            start = len(log) - count
        start = max(start, 0)
        return [log[start : start + max(count, 0)], len(log), is_overflow]


def is_e2e_browser_installed() -> bool:
    """True when a Chromium the e2e suite can launch is present on this host.

    Either the workspace-provisioned Fortress build (which the
    ``browser_type_launch_args`` fixture prefers) or a browser in Playwright's
    own download cache satisfies the check; with neither present the e2e tests
    skip instead of erroring at browser launch.
    """
    if FORTRESS_CHROMIUM_PATH.exists():
        return True
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_path:
        cache_dir = Path(env_path)
    elif sys.platform == "darwin":
        cache_dir = Path.home() / "Library" / "Caches" / "ms-playwright"
    else:
        cache_dir = Path.home() / ".cache" / "ms-playwright"
    return cache_dir.exists() and any(cache_dir.iterdir())


# The directories minted for states built without a ``shell_state_directory``; each is removed
# by its finalizer when the test process exits, so a run leaves nothing under the temp root.
_MINTED_SHELL_STATE_DIRECTORIES: Final[list[tempfile.TemporaryDirectory[str]]] = []


def _fresh_shell_state_directory() -> Path:
    directory = tempfile.TemporaryDirectory(prefix="si-shell-state-")
    _MINTED_SHELL_STATE_DIRECTORIES.append(directory)
    return Path(directory.name)


def build_test_state(
    *,
    config: Config | None = None,
    broadcaster: WebSocketBroadcaster | None = None,
    shell_state_directory: Path | None = None,
    inventory: AppInventory | None = None,
    is_preview: bool = False,
    repo_root: Path | None = None,
    static_directory: Path | None = None,
    presence_directory: Path | None = None,
    agent_events_path: Path | None = None,
    background_tasks_root: Path | None = None,
    profiles: ProfileResolver | None = None,
    wallpaper_files_directory: Path | None = None,
    launch_poster: LaunchPoster | None = None,
    is_lifecycle_enabled: bool = False,
    no_windows_grace_seconds: float = NO_WINDOWS_GRACE_SECONDS,
    idle_sweep_interval_seconds: float = IDLE_SWEEP_INTERVAL_SECONDS,
    workspace_environ: Mapping[str, str] | None = None,
) -> SystemInterfaceState:
    """Build a `SystemInterfaceState` for tests, injecting fakes where provided.

    The shell state is built but never started, so no registry watch or inventory sweep
    runs. ``shell_state_directory`` is where the shell's state files go (a fresh temp
    directory by default); ``inventory`` substitutes an inventory built over a fake fetcher,
    and ``broadcaster`` the fan-out the inventory and the routes share. ``is_preview`` builds
    the preview shell, which refuses the verbs that would reach the live workspace. ``repo_root`` is
    where the update notice reads its record and finds the update-self script, and where the
    workspace's themes are read from (a fresh temp directory by default, so no test reads the
    real workspace's). ``static_directory`` replaces the
    package's built bundle directory (the frontend bundle and the bundled wallpapers) with one the
    test fills itself, and ``wallpaper_files_directory`` the directory the workspace's own wallpaper
    files are read from (one under the state directory by default). The avatar's catalog lives under
    the state directory, and its mood is read from ``agent_events_path`` (a file under the state
    directory by default, absent until a test writes it) and the background task markers under
    ``background_tasks_root`` (a directory under the state directory by default, so no test reads the real chats').
    ``presence_directory`` is where the presence files go (a fresh temp directory by default), and ``profiles``
    the resolver that names and pictures each account (one that can reach no connector by default, so no test
    fetches anything unless it says so). ``launch_poster`` answers the POST launches the shell would otherwise make
    over loopback. ``is_lifecycle_enabled`` makes the lifecycle manager own the apps: its sweep runs once the shell
    is started, and a POST launch wakes a stopped app (off by default, so no test parks a port or starts a
    program by accident), with the grace period and idle sweep interval given. ``workspace_environ`` is the
    environment the workspace's name is read from (none by default, so no test reads the machine's mngr records).
    The backup lease is kept under the state directory, so no test reads the machine's ``/run``.
    """
    state_directory = shell_state_directory if shell_state_directory is not None else _fresh_shell_state_directory()
    resolved_presence_directory = (
        presence_directory if presence_directory is not None else _fresh_shell_state_directory() / "presence"
    )
    resolved_config = config if config is not None else Config()
    resolved_broadcaster = broadcaster if broadcaster is not None else WebSocketBroadcaster()
    resolved_profiles = (
        profiles
        if profiles is not None
        else ProfileResolver(
            cache_directory=resolved_presence_directory / PROFILES_DIRECTORY_NAME,
            share_env_path=resolved_presence_directory / "share.env",
        )
    )
    presence = PresenceStore(directory=resolved_presence_directory)
    resolved_repo_root = repo_root if repo_root is not None else _fresh_shell_state_directory()
    shell = build_shell_state(
        state_directory=state_directory,
        registry_path=registry_path(),
        broadcaster=resolved_broadcaster,
        inventory=inventory,
        wallpaper_files_directory=wallpaper_files_directory
        if wallpaper_files_directory is not None
        else state_directory / "wallpapers",
        avatar_catalog_directory=state_directory / "avatars",
        agent_events_path=agent_events_path
        if agent_events_path is not None
        else state_directory / "agent-events.jsonl",
        background_tasks_root=background_tasks_root
        if background_tasks_root is not None
        else state_directory / "background-tasks",
        repo_root=resolved_repo_root,
        profiles=resolved_profiles,
        launch_poster=launch_poster,
        is_lifecycle_enabled=is_lifecycle_enabled,
        no_windows_grace_seconds=no_windows_grace_seconds,
        idle_sweep_interval_seconds=idle_sweep_interval_seconds,
    )
    resolved_static_directory = static_directory if static_directory is not None else DEFAULT_STATIC_DIRECTORY
    workspace_name = workspace_name_source(
        resolved_config.system_interface_workspace_name,
        workspace_environ if workspace_environ is not None else {},
    )
    roster = RosterSource(
        presence=presence,
        profiles=resolved_profiles,
        users=shell.users,
        share_grants=shell.share_grants,
        share_identities=shell.share_identities,
        agent_grants=shell.agent_grants,
        agent_last_seen_path=resolved_repo_root / AGENT_LAST_SEEN_FILE,
        workspace_name=workspace_name,
        avatar_selection=shell.avatar_selection,
        workspace_color_path=shell.workspace_color.state_path,
    )
    roster_announcer = build_roster_announcer(roster, resolved_broadcaster, utc_now)
    presence_announcer = build_presence_announcer(
        presence, resolved_profiles, resolved_broadcaster, roster_announcer.announce
    )
    resolved_profiles.add_refresh_listener(presence_announcer.announce_connected)
    return SystemInterfaceState(
        config=resolved_config,
        shell=shell,
        is_preview=is_preview,
        static_directory=resolved_static_directory,
        presence=presence,
        presence_announcer=presence_announcer,
        profiles=resolved_profiles,
        roster=roster,
        roster_announcer=roster_announcer,
        roster_watch=RosterWatch(watched_paths=(), announce=roster_announcer.announce),
        workspace_name=workspace_name,
        backup_lease_path=state_directory / "backup-operation.lease",
        # The scratch root is under the temp root, which in a workspace has less free space than an export needs.
        backup_exports=BackupExports(scratch_root=state_directory / "backup-export", needed_free_bytes=1),
    )


# The agent-driven desktop pipeline (``test_layout_pipeline.py``): the two stand-in apps its registry holds
# (one declaring launch paths), and the one connected client most of its tests target, on the default desktop.
PIPELINE_SEEDED_APP_NAME: Final[str] = "chat"
PIPELINE_STUB_APP_NAME: Final[str] = "docs"
PIPELINE_CLIENT_ID: Final[str] = "client-1"
PIPELINE_DEFAULT_DESKTOP_ID: Final[str] = "home"


class PipelineHarness(FrozenModel):
    """What one pipeline test gets: the shell's URL, its broadcaster, and the registry file."""

    model_config = {"arbitrary_types_allowed": True}

    base_url: str = Field(description="The shell's loopback URL")
    broadcaster: WebSocketBroadcaster = Field(description="The shell's broadcaster, for fake clients")
    registry_path: Path = Field(description="The registry file the shell and the script read")


def stand_in_app() -> Flask:
    """An app that answers every path, so the liveness probe finds it running."""
    app = Flask("stand-in")
    app.add_url_rule("/", view_func=lambda: "ok", endpoint="root")
    app.add_url_rule("/<path:path>", view_func=lambda path: "ok", endpoint="page")
    return app


def words_a_shell_splits(line: str, working_directory: Path) -> list[str]:
    """The words a real ``sh`` builds from ``line``, run from ``working_directory``. ``set --`` keeps the line's first
    word from being run as a command, but every word is still expanded on the way in, as a reader's shell would."""
    printed_words = subprocess.run(
        ["sh", "-c", f'set -- {line}\nprintf "%s\\0" "$@"'],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        cwd=working_directory,
    )
    return printed_words.stdout.split("\0")[:-1]


def find_free_port() -> int:
    """A loopback port nothing listens on. Free only until something else binds it: a server that must serve on a
    port picked before it starts adopts a ``listening_loopback_socket`` instead."""
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def listening_loopback_socket() -> Generator[socket.socket, None, None]:
    """A socket listening on a loopback port the OS picks, held for the block.

    For a server whose port must be known before it is built: the URLs of the apps it serves beside, its own
    config. A port picked and given back (``find_free_port``) can be handed to any bind or connect in the process
    before the server binds it, which then fails with "Address already in use"; this one is never free until the
    block ends. The server adopts it through ``make_threaded_server_on``.
    """
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(LISTEN_QUEUE)
        yield listener


def can_bind_loopback_port(port: int) -> bool:
    """Whether nothing listens on the loopback port, probed by a bind rather than a connect: a connect to a port
    the shell parks is itself the wake."""
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def send_raw_get_over_socket(port: int) -> bytes:
    """One GET to the loopback port over a bare socket, read until the server closes: what a parked port answers."""
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as connection:
        connection.sendall(b"GET /some/page HTTP/1.1\r\nHost: docs.localhost\r\n\r\n")
        return b"".join(iter(lambda: connection.recv(65536), b""))


def is_server_answering(base_url: str) -> bool:
    """Whether the shell at ``base_url`` answers HTTP at all: any response to ``/api/desktops``, an error included."""
    try:
        with urllib.request.urlopen(f"{base_url}/api/desktops", timeout=0.5):
            return True
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False


def _wait_until_serving(host: str, port: int, timeout: float = 10.0) -> None:
    """Poll a TCP connect until the server accepts, or raise on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with closing(socket.create_connection((host, port), timeout=0.5)):
                return
        except OSError:
            time.sleep(0.02)
    raise TimeoutError(f"server at {host}:{port} did not start within {timeout}s")


class ServedApp:
    """Handle to a Flask app served by a real Werkzeug listener in a background thread."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port

    @property
    def http_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}"


@contextmanager
def serve_app(app: Flask) -> Generator[ServedApp, None, None]:
    """Serve ``app`` on an ephemeral loopback port via a real threaded Werkzeug server.

    Used by the WebSocket tests, which the Flask test client cannot drive
    (flask-sock needs a real listener). The server runs in a daemon thread and
    is shut down on exit.
    """
    host = "127.0.0.1"
    # Bound to port 0 by the server itself: a port picked first and given back could be taken before the bind.
    server = make_threaded_server(host, 0, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _wait_until_serving(host, server.port)
        yield ServedApp(host, server.port)
    finally:
        server.shutdown()
        thread.join(timeout=5.0)


class HandshakeDrainingWebSocketClient(simple_websocket.Client):
    """A ``simple_websocket`` client that also delivers frames read together with the handshake response.

    ``simple_websocket.Client.handshake`` (1.1.0) stops at the first protocol event, the accept. Frames the
    server sent right after accepting that arrive in the same socket read stay buffered in the protocol
    state, and the reader thread only processes buffered events once more bytes arrive, so a server that
    then goes quiet leaves them unread until ``receive`` times out.
    """

    def handshake(self) -> None:
        super().handshake()
        self.connected = self._handle_events()


def open_ws(served: ServedApp, path: str, subprotocols: list[str] | None = None) -> simple_websocket.Client:
    """Open a WebSocket client against a ``ServedApp`` at ``path``."""
    return HandshakeDrainingWebSocketClient(f"{served.ws_url}{path}", subprotocols=subprotocols)


def close_ws(ws: simple_websocket.Client) -> None:
    """Close a WebSocket client, tolerating an already-closed connection.

    A handler that finishes first (the ``/api/ws`` loop exiting on the broadcaster's
    shutdown sentinel) closes the socket server-side, so the client-side close races the client's
    background thread processing that server close. Depending on how far that
    thread has gotten, ``ws.close()`` raises either ``ConnectionClosed`` (the
    close was fully processed and ``connected`` is already False) or ``OSError``
    (EBADF: the thread tore down the socket fd between ``close()``'s
    ``connected`` check and its send of the close frame).
    """
    try:
        ws.close()
    except (simple_websocket.ConnectionClosed, OSError):
        pass
