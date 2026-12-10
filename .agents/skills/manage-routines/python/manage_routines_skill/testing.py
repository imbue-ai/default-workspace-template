"""A local server playing the latchkey gateway and Imbue Studio, a fixed primary agent, and a workspace's timezone
files under a temporary root."""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from manage_routines_skill.workspace_timezone import (
    PrimaryAgentFinderInterface,
    TimezonePaths,
)

GATEWAY_PASSWORD = "pw-gateway-58213"
ZONE = "America/Los_Angeles"
OTHER_ZONE = "Europe/Berlin"
COMPUTER_TIMEZONE_PATH = "/minds-api-proxy/api/v1/timezone"


def workspace_path(agent_id: str) -> str:
    """The path Imbue Studio's workspace record for ``agent_id`` is patched at, through the gateway."""
    return f"/minds-api-proxy/api/v1/workspaces/{agent_id}"


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: object


@dataclass
class FakeGateway:
    """Answers each (method, path) with a scripted (status, body) and keeps every request.

    A body that is a ``str`` is sent as it is; anything else as JSON.
    """

    url: str
    answers: dict[tuple[str, str], tuple[int, object]] = field(default_factory=dict)
    requests: list[RecordedRequest] = field(default_factory=list)

    def answer(self, method: str, path: str, status: int, body: object) -> None:
        self.answers[(method, path)] = (status, body)

    def environ(self) -> dict[str, str]:
        return {
            "LATCHKEY_GATEWAY": self.url,
            "LATCHKEY_GATEWAY_PASSWORD": GATEWAY_PASSWORD,
        }


@contextmanager
def serving_fake_gateway() -> Generator[FakeGateway]:
    holder: list[FakeGateway] = []

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b""
            gateway = holder[0]
            gateway.requests.append(
                RecordedRequest(
                    method=self.command,
                    path=self.path,
                    headers={key.lower(): value for key, value in self.headers.items()},
                    body=json.loads(raw) if raw else None,
                )
            )
            status, body = gateway.answers.get(
                (self.command, self.path),
                (404, {"error": f"nothing scripted for {self.command} {self.path}"}),
            )
            payload = (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._serve()

        def do_PATCH(self) -> None:
            self._serve()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    holder.append(FakeGateway(url=f"http://127.0.0.1:{server.server_port}/"))
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield holder[0]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def unreachable_gateway_environ() -> dict[str, str]:
    """A gateway environment naming a loopback port nothing listens on."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return {
        "LATCHKEY_GATEWAY": f"http://127.0.0.1:{port}",
        "LATCHKEY_GATEWAY_PASSWORD": GATEWAY_PASSWORD,
    }


@dataclass(frozen=True)
class FixedPrimaryAgentFinder(PrimaryAgentFinderInterface):
    agent_id: str | None

    def find_primary_agent_id(self) -> str | None:
        return self.agent_id


def install_fake_mngr(bin_dir: Path, stdout: str, exit_code: int) -> None:
    """A ``mngr`` in ``bin_dir`` that prints ``stdout`` and exits ``exit_code`` when asked for the primary agent's
    id, and exits 64 for any other command line."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "mngr"
    script.write_text(
        "\n".join(
            (
                "#!/usr/bin/env python3",
                "import sys",
                "if sys.argv[1:] != ['ls', '--include', 'has(labels.is_primary)', '--ids']:",
                "    sys.exit(64)",
                f"sys.stdout.write({stdout!r})",
                f"sys.exit({exit_code})",
            )
        )
        + "\n"
    )
    script.chmod(0o755)


def make_workspace_timezone_paths(
    root: Path, container_zone: str, recorded_zone: str
) -> TimezonePaths:
    """A container on ``container_zone`` with ``recorded_zone`` on file (not chosen by the user), and a zoneinfo
    database holding the test zones."""
    paths = TimezonePaths(
        localtime=root / "etc" / "localtime",
        timezone_name=root / "etc" / "timezone",
        zoneinfo_dir=root / "zoneinfo",
        user_timezone=root / "workspace" / "data" / ".state" / "user_timezone",
        user_timezone_source=root
        / "workspace"
        / "data"
        / ".state"
        / "user_timezone_source",
    )
    for zone in (ZONE, OTHER_ZONE):
        zone_file = paths.zoneinfo_dir / zone
        zone_file.parent.mkdir(parents=True, exist_ok=True)
        zone_file.write_bytes(b"TZif-" + zone.encode())
    paths.localtime.parent.mkdir(parents=True)
    paths.localtime.symlink_to(paths.zoneinfo_dir / container_zone)
    paths.timezone_name.write_text(container_zone + "\n")
    paths.user_timezone.parent.mkdir(parents=True)
    paths.user_timezone.write_text(recorded_zone + "\n")
    return paths
