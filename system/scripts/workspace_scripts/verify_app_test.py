"""Tests for verify_app.py."""

import http.server
import json
import socketserver
import threading
import time
from pathlib import Path

import pytest
from supervisord_client.data_types import SupervisorMethod
from supervisord_client.errors import SupervisorFaultError, SupervisorUnreachableError
from supervisord_client.testing import fake_supervisord
from workspace_layout.cli import LayoutCliContext
from workspace_layout.testing import LoopbackShell, write_registry

from workspace_scripts import verify_app

_SCRIPT = Path(__file__).parent / "verify_app.py"


def test_resolve_target_from_port(tmp_path: Path) -> None:
    port, name, runner = verify_app._resolve_target("8085", tmp_path)
    assert port == 8085
    assert name is None
    assert runner is None


def test_resolve_target_from_url(tmp_path: Path) -> None:
    port, name, runner = verify_app._resolve_target(
        "http://127.0.0.1:9090/test", tmp_path
    )
    assert port == 9090
    assert name is None
    assert runner is None


def test_resolve_target_from_apps_toml(tmp_path: Path) -> None:
    state_dir = tmp_path / "data/.state"
    state_dir.mkdir(parents=True)
    (state_dir / "apps.toml").write_text(
        '[[apps]]\nname = "my-app"\nurl = "http://localhost:8123"\n'
    )
    port, name, runner = verify_app._resolve_target("my-app", tmp_path)
    assert port == 8123
    assert name == "my-app"


def test_resolve_target_from_supervisord_conf(tmp_path: Path) -> None:
    conf = tmp_path / "system/supervisord.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text(
        "[program:custom-app]\n"
        "command=python3 system/services/oom_priority/bin/oom_tag_service.py user "
        'bash -c "python3 system/scripts/forward_port.py --url http://localhost:8456 && custom-app"\n'
    )
    port, name, runner = verify_app._resolve_target("custom-app", tmp_path)
    assert port == 8456
    assert name == "custom-app"


class _MockHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {"status": "ok", "pid": 1234, "started_at": time.time()}
                ).encode()
            )
        elif self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<!doctype html><html><body><h1>Welcome to My App</h1></body></html>"
            )
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


def test_poll_http_success_and_marker() -> None:
    server = socketserver.TCPServer(("127.0.0.1", 0), _MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()
    try:
        url = f"http://127.0.0.1:{port}/"
        code, body = verify_app._poll_http(
            url, marker="Welcome to My App", timeout=2.0, interval=0.05
        )
        assert code == 200
        assert "Welcome to My App" in body
    finally:
        server.shutdown()
        server.server_close()


def test_poll_http_missing_marker_raises() -> None:
    server = socketserver.TCPServer(("127.0.0.1", 0), _MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()
    try:
        url = f"http://127.0.0.1:{port}/"
        with pytest.raises(SystemExit) as exc_info:
            verify_app._poll_http(
                url, marker="NonExistentText", timeout=0.2, interval=0.05
            )
        assert "marker 'NonExistentText' was not found" in str(exc_info.value)
    finally:
        server.shutdown()
        server.server_close()


# --restart bounces a program through supervisord's RPC without waiting out its
# startsecs window and reads readiness from the port; these pin the decisions
# that make that safe and the messages a failure ends the call with.
def test_a_fresh_start_is_dead_in_every_state_but_starting_and_running() -> None:
    for state in ("BACKOFF", "FATAL", "EXITED", "STOPPED", "UNKNOWN"):
        assert verify_app.is_dead_after_start(state), state
    for state in ("STARTING", "RUNNING"):
        assert not verify_app.is_dead_after_start(state), state


def test_restart_raises_a_short_timeout_and_keeps_a_long_one() -> None:
    assert verify_app.effective_timeout(5.0, restart=False) == 5.0
    assert (
        verify_app.effective_timeout(5.0, restart=True)
        == verify_app.RESTART_MIN_TIMEOUT
    )
    assert verify_app.effective_timeout(60.0, restart=True) == 60.0


def test_a_failed_restart_says_which_call_failed_and_what_to_do() -> None:
    sock = Path("/run/s.sock")
    bad_name = 10
    spawn_error = 50
    messages = {
        method: (
            verify_app._restart_failure(
                "app", sock, SupervisorFaultError(method, bad_name, "BAD_NAME: app")
            ),
            verify_app._restart_failure(
                "app", sock, SupervisorUnreachableError(method, sock, "refused")
            ),
        )
        for method in (
            SupervisorMethod.GET_PROCESS_INFO,
            SupervisorMethod.STOP_PROCESS,
        )
    }
    start_fault = verify_app._restart_failure(
        "app",
        sock,
        SupervisorFaultError(
            SupervisorMethod.START_PROCESS, spawn_error, "SPAWN_ERROR"
        ),
    )
    start_lost = verify_app._restart_failure(
        "app",
        sock,
        SupervisorUnreachableError(SupervisorMethod.START_PROCESS, sock, "refused"),
    )

    assert messages[SupervisorMethod.GET_PROCESS_INFO] == (
        "supervisord knows no program 'app' (BAD_NAME: app); is its .conf loaded "
        "(supervisorctl reread && supervisorctl update)?",
        f"cannot reach supervisord at {sock} (refused); is it running?",
    )
    assert messages[SupervisorMethod.STOP_PROCESS] == (
        "supervisord could not stop app: BAD_NAME: app",
        f"lost supervisord at {sock} while stopping app (refused)",
    )
    assert start_fault.startswith("supervisord could not start app: SPAWN_ERROR\n")
    assert "app-stderr.log" in start_fault
    assert start_lost == f"lost supervisord at {sock} while starting app (refused)"


def test_restart_fails_before_any_change_when_supervisord_is_unreachable(
    tmp_path: Path,
) -> None:
    with pytest.raises(SystemExit, match="cannot reach supervisord"):
        verify_app._restart_program("app", tmp_path / "missing.sock")


def test_early_death_reports_a_crash_after_the_start_and_supervisord_going_away() -> (
    None
):
    states = {"app": "RUNNING"}

    def start_process(name: str, wait: bool) -> bool:
        states[name] = "STARTING"
        return True

    with fake_supervisord(
        getProcessInfo=lambda name: {"name": name, "statename": states[name]},
        stopProcess=lambda name, wait: True,
        startProcess=start_process,
    ) as sock:
        early_death = verify_app._restart_program("app", sock)
        assert early_death() is None
        states["app"] = "BACKOFF"
        crashed = early_death()
    gone = early_death()

    assert crashed is not None
    assert "app is BACKOFF after the restart" in crashed
    assert "app-stderr.log" in crashed
    assert gone is not None
    assert "lost track of app" in gone


def test_poll_http_ends_at_once_when_the_abort_check_reports_a_failure() -> None:
    with socketserver.TCPServer(("127.0.0.1", 0), _MockHandler) as server:
        port = server.server_address[1]
    started = time.monotonic()
    with pytest.raises(SystemExit, match="error: app died"):
        verify_app._poll_http(
            f"http://127.0.0.1:{port}/",
            marker=None,
            timeout=10.0,
            interval=0.05,
            abort_check=lambda: "app died",
        )
    assert time.monotonic() - started < 5.0


def _layout_context(shell: LoopbackShell, tmp_path: Path) -> LayoutCliContext:
    return LayoutCliContext(
        shell_url=shell.url,
        apps_file=write_registry(tmp_path / "apps.toml", ["notes"]),
        requester_chat_id=None,
        registration_timeout_seconds=0.0,
        read_timeout_seconds=5.0,
        op_timeout_seconds=5.0,
    )


def test_surface_opens_the_app_beside_the_chat_or_refreshes_its_windows(
    tmp_path: Path,
) -> None:
    with LoopbackShell() as shell:
        context = _layout_context(shell, tmp_path)
        verify_app._surface("notes", "open", context)
        verify_app._surface("notes", "refresh", context)

        assert shell.posted_ops() == [
            ("open", {"app": "notes", "beside": "self"}),
            ("refresh", {"app": "notes"}),
        ]


def test_surface_fails_the_call_when_the_shell_refuses(tmp_path: Path) -> None:
    with LoopbackShell(op_refusal=(409, {"detail": "no desktop"})) as shell:
        with pytest.raises(SystemExit) as raised:
            verify_app._surface("notes", "open", _layout_context(shell, tmp_path))

    assert str(raised.value.code).startswith(
        "error: workspace-layout open notes --beside exited "
    )


# A page as an app's real one is written: its script asks the app's own routes as it loads, and draws what they answer.
_PAGE_ASKING_ITS_ROUTES = b"""<!doctype html><html><body><h1 id="title"></h1>
<script type="module">
const response = await fetch("/api/books");
const answer = response.ok ? await response.json() : { title: "could not load" };
document.getElementById("title").textContent = answer.title;
if (answer.is_broken) throw new Error("the page cannot draw this");
</script></body></html>"""


def _serving_books(status: int, answer: dict[str, object]) -> socketserver.TCPServer:
    """A server whose page asks ``GET /api/books``, which answers ``status`` and ``answer``."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            is_page = self.path == "/"
            self.send_response(200 if is_page else status)
            self.send_header(
                "Content-Type", "text/html" if is_page else "application/json"
            )
            self.end_headers()
            self.wfile.write(
                _PAGE_ASKING_ITS_ROUTES if is_page else json.dumps(answer).encode()
            )

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _check_loads_cleanly(server: socketserver.TCPServer, marker: str) -> None:
    try:
        verify_app._run_playwright_check(
            f"http://127.0.0.1:{server.server_address[1]}/",
            marker,
            None,
            5.0,
            is_checking_load=True,
        )
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.browser
def test_a_page_whose_routes_answer_loads_cleanly_and_is_searched_for_what_its_script_drew() -> (
    None
):
    _check_loads_cleanly(_serving_books(200, {"title": "Dune"}), marker="Dune")


@pytest.mark.browser
def test_a_page_whose_route_fails_as_it_loads_does_not_load_cleanly() -> None:
    with pytest.raises(SystemExit, match=r"GET /api/books answered 500"):
        _check_loads_cleanly(
            _serving_books(500, {"detail": "no"}), marker="could not load"
        )


@pytest.mark.browser
def test_a_page_whose_script_raises_as_it_loads_does_not_load_cleanly() -> None:
    with pytest.raises(
        SystemExit, match=r"a script raised: .*the page cannot draw this"
    ):
        _check_loads_cleanly(
            _serving_books(200, {"title": "Dune", "is_broken": True}), marker="Dune"
        )


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_checking_an_app_with_graphics_prints_the_report_after_the_page_checks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = socketserver.TCPServer(("127.0.0.1", 0), _MockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        verify_app.check_app(
            url, marker="Welcome to My App", is_reporting_graphics=True
        )
    finally:
        server.shutdown()
        server.server_close()

    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith(f"OK: {url} responding (HTTP 200)")
    assert printed[-1].startswith("Graphics: fits the tile-memory budget, using ")


@pytest.mark.browser
@pytest.mark.timeout(120, func_only=False)
def test_a_page_whose_graphics_cannot_be_measured_fails_the_call() -> None:
    server = socketserver.TCPServer(("127.0.0.1", 0), _MockHandler)
    url_nothing_answers = f"http://127.0.0.1:{server.server_address[1]}/"
    server.server_close()

    with pytest.raises(
        SystemExit, match=r"^error: the page's graphics could not be measured: "
    ):
        verify_app._graphics_report(url_nothing_answers, timeout=5.0)
