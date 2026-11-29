"""A stand-in for the agent side of a machine's doorway, for the machine update tests.

It answers the read and the start of the machine's update (``GET`` and ``POST
/machine/update``) over loopback from scripts a test sets, and records each request sent
to it. Every other path answers 404, as a gateway that does not serve the route answers
this one.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple

MACHINE_UPDATE_ROUTE = "/machine/update"

# One scripted answer: a status and a JSON body, or None for a request that gets no answer at
# all (the connection is closed on it, as a doorway that is restarting closes it).
ScriptedAnswer = tuple[int, object] | None


class RecordedRequest(NamedTuple):
    """One request the stand-in received."""

    method: str
    path: str
    # Header names in lower case.
    headers: dict[str, str]
    # The JSON body of a start; None for a read.
    body: object


def machine_run(
    target_version: str,
    outcome: str | None = None,
    reason: str | None = None,
    *,
    started_at: str = "2026-11-30T09:00:00Z",
    log_tail: str = "",
) -> dict[str, object]:
    """One ``last_run`` of the machine's answer."""
    return {
        "target_version": target_version,
        "from_version": "0.2.0",
        "channel": "stable",
        "started_at": started_at,
        "finished_at": None if outcome is None else "2026-11-30T09:01:10Z",
        "outcome": outcome,
        "reason": reason,
        "is_way_back_kept": True,
        "log_tail": log_tail,
    }


def machine_state(
    installed_version: str,
    activity: str = "IDLE",
    last_run: dict[str, object] | None = None,
) -> tuple[int, object]:
    """A scripted 200 that answers how the machine's update stands."""
    return (
        200,
        {
            "installed_version": installed_version,
            "activity": activity,
            "last_run": last_run,
        },
    )


class FakeMachineGateway(ThreadingHTTPServer):
    """The stand-in's server, and the scripts and records its handler shares with a test.

    ``reads`` and ``starts`` are the answers the read and the start give in turn, the last one
    repeating. With none scripted the route is not served.
    """

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _FakeMachineGatewayHandler)
        self.reads: list[ScriptedAnswer] = [(404, {"error": "not found"})]
        self.starts: list[ScriptedAnswer] = [(404, {"error": "not found"})]
        self.requests: list[RecordedRequest] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def requests_of(self, method: str) -> list[RecordedRequest]:
        return [request for request in self.requests if request.method == method]


class _FakeMachineGatewayHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _answer(self, script: list[ScriptedAnswer], body: object) -> None:
        server = self.server
        assert isinstance(server, FakeMachineGateway)
        server.requests.append(
            RecordedRequest(
                method=self.command,
                path=self.path,
                headers={key.lower(): value for key, value in self.headers.items()},
                body=body,
            )
        )
        if self.path != MACHINE_UPDATE_ROUTE:
            self._respond(404, {"error": f"unknown path {self.path}"})
            return
        # The last scripted answer repeats, so a test scripts only the transitions it is about.
        answer = script.pop(0) if len(script) > 1 else script[0]
        if answer is not None:
            self._respond(*answer)

    def _respond(self, status: int, body: object) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, FakeMachineGateway)
        self._answer(server.reads, None)

    def do_POST(self) -> None:
        server = self.server
        assert isinstance(server, FakeMachineGateway)
        body_length = int(self.headers.get("Content-Length", "0"))
        self._answer(server.starts, json.loads(self.rfile.read(body_length) or b"null"))
