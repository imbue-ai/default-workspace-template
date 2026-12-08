"""Shared helpers for the tests of this package and of the programs that read through it.

The cgroup headroom publisher's policy (``cgroup_meminfo``) and the supervisord program that
runs it (``bin/publish_cgroup_meminfo.py``) are tested against the same fake cgroup v2 memory
controller; the supervisord socket reader (``supervisor_rpc``) against a stand-in for
supervisord's control socket; ``stopping`` and the System Monitor app's Stop actions against
the same stand-in for the routes that stop things; the agent-pid registry and its readers
against the same fake ``/proc`` processes.
"""

import json
import socketserver
import tempfile
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, NamedTuple
from xmlrpc.server import SimpleXMLRPCDispatcher, SimpleXMLRPCRequestHandler


def write_fake_cgroup(
    cgroup_dir: Path, limit: str, usage: str, stat_lines: dict[str, int]
) -> None:
    """Lay out a cgroup v2 memory controller: ``memory.max``, ``memory.current`` and ``memory.stat``.

    ``limit`` and ``usage`` are the files' raw text (``"max"`` for an uncapped cgroup).
    """
    cgroup_dir.mkdir(parents=True, exist_ok=True)
    (cgroup_dir / "memory.max").write_text(f"{limit}\n")
    (cgroup_dir / "memory.current").write_text(f"{usage}\n")
    (cgroup_dir / "memory.stat").write_text(
        "".join(f"{key} {value}\n" for key, value in stat_lines.items())
    )


FAKE_BOOT_ID = "fake-boot"


def fake_boot_id_path(proc_dir: Path) -> Path:
    return proc_dir / "sys" / "kernel" / "random" / "boot_id"


def write_fake_process(
    proc_dir: Path,
    pid: int,
    start_ticks: int,
    tgid: int | None = None,
    comm: str = "claude",
    environ: dict[str, str] | None = None,
) -> None:
    """Lay out ``/proc/<pid>`` with the ``stat``, ``status`` and ``environ`` a process's identity is
    read from, and the boot id every ``/proc`` has, unless the test already wrote one.

    ``tgid`` names the process ``pid`` is a thread of (default: itself). ``comm`` sits in
    parentheses in ``stat``, the way the kernel writes it, so it may hold spaces or parentheses.
    """
    boot_id = fake_boot_id_path(proc_dir)
    if not boot_id.exists():
        boot_id.parent.mkdir(parents=True, exist_ok=True)
        boot_id.write_text(f"{FAKE_BOOT_ID}\n")
    entry = proc_dir / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    after_comm = ["S", *(["0"] * 18), str(start_ticks), "0", "0"]
    (entry / "stat").write_text(f"{pid} ({comm}) {' '.join(after_comm)}\n")
    (entry / "status").write_text(
        f"Name:\t{comm}\nTgid:\t{tgid if tgid is not None else pid}\nPid:\t{pid}\n"
    )
    (entry / "environ").write_bytes(
        b"".join(f"{key}={value}\0".encode() for key, value in (environ or {}).items())
    )


class _UnixRequestHandler(SimpleXMLRPCRequestHandler):
    # The stock handler sets a TCP-only socket option, which a Unix socket refuses.
    disable_nagle_algorithm = False


class _UnixXMLRPCServer(socketserver.UnixStreamServer, SimpleXMLRPCDispatcher):
    def __init__(self, path: str) -> None:
        SimpleXMLRPCDispatcher.__init__(self, allow_none=True)
        socketserver.UnixStreamServer.__init__(self, path, _UnixRequestHandler)
        self.logRequests = False


@contextmanager
def fake_supervisord(**methods: Callable[..., Any]) -> Generator[Path, None, None]:
    """A stand-in for supervisord's control socket that answers the given XML-RPC methods, served on a
    thread for the duration of the block; yields the socket's path.

    Each keyword names a method of the ``supervisor`` namespace (``stopProcess=...`` answers
    ``supervisor.stopProcess``). The socket sits in a short directory under ``/tmp``, since a Unix
    socket path cannot be long; a sibling path there (``sock.with_name(...)``) is a socket nobody serves.
    """
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        sock = Path(short_dir) / "s.sock"
        server = _UnixXMLRPCServer(str(sock))
        for name, method in methods.items():
            server.register_function(method, f"supervisor.{name}")
        serving = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        serving.start()
        try:
            yield sock
        finally:
            server.shutdown()
            serving.join(timeout=5)
            server.server_close()


def chat_app_agent(
    agent_id: str,
    name: str | None = None,
    state: str = "WAITING",
    kind: str = "chat",
    chat_id: str | None = None,
    title: str | None = None,
    is_busy: bool = False,
    is_main_chat: bool = False,
    last_engaged_at: float | None = None,
) -> dict[str, Any]:
    """One agent as the chat app's ``GET /api/agents`` lists it (its ``AgentListItem``)."""
    return {
        "id": agent_id,
        "name": name or agent_id,
        "state": state,
        "chat_id": chat_id or agent_id,
        "is_busy": is_busy,
        "background_tasks": [],
        "kind": kind,
        "title": title or name or agent_id,
        "is_main_chat": is_main_chat,
        "last_engaged_at": last_engaged_at,
    }


def screen_state(
    controller: str = "nobody", agent_name: str | None = None
) -> dict[str, Any]:
    """The Screen service's ``GET /api/state``, as far as its control lease goes."""
    return {
        "lifecycle": "running",
        "control": {
            "controller": controller,
            "agent_name": agent_name,
            "agent_id": None if agent_name is None else f"agent-{agent_name}",
        },
    }


class FakeOwnerRoutes(NamedTuple):
    """The stand-in's base URL, the path of every POST it has answered, in order, and the documents it answers
    GETs with, by path, which a test may change between requests."""

    url: str
    asked: list[str]
    documents: dict[str, Any]


@contextmanager
def fake_owner_routes(
    refusals: Mapping[str, tuple[int, dict[str, Any]]] | None = None,
    documents: Mapping[str, Any] | None = None,
) -> Generator[FakeOwnerRoutes, None, None]:
    """A stand-in for the chat app, the shell and the Screen service, served on a thread for the duration of
    the block: it records the path of each POST and answers 200, or the status and JSON body ``refusals``
    gives for that path, and answers a GET with the JSON ``documents`` holds for its path (query included),
    else 404."""
    asked: list[str] = []
    answers = dict(refusals or {})
    served = dict(documents or {})

    class _Handler(BaseHTTPRequestHandler):
        def _answer(self, status: int, body: Any) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            asked.append(self.path)
            self._answer(*answers.get(self.path, (200, {"ok": True})))

        def do_GET(self) -> None:
            if self.path in served:
                self._answer(200, served[self.path])
            else:
                self._answer(404, {"detail": "not found"})

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    serving = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}
    )
    serving.start()
    try:
        yield FakeOwnerRoutes(f"http://127.0.0.1:{server.server_port}", asked, served)
    finally:
        server.shutdown()
        serving.join(timeout=5)
        server.server_close()
