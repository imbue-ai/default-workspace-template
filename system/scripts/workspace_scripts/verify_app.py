"""Restart, smoke-test, screenshot and surface a local workspace app in one call.

Performs active socket/HTTP readiness polling, reload verification, and
optional headless Playwright browser screenshot capture with optimized flags.
With ``--restart`` it first bounces the app's supervisord program without
waiting out its ``startsecs`` window: supervisord is asked to stop the program
and to start it again *without* waiting, and readiness is then read from the
port itself (usually well under a second) while the program's state is watched
so a crash on start fails the call at once with the stderr log. ``--open`` and
``--refresh`` surface the verified page to the user through ``workspace-layout``.
``--loads-cleanly`` renders the page and fails on a script error or on a request
to the app that fails while the page loads, which is how a page wired to routes
the app does not serve as the page expects is caught without a hand-written check.
``--graphics`` adds a report of how much of the browser's memory for drawing the
page takes as it loads (``graphics_report.py``); what the report says never fails
the call, and a page that could not be measured does.

Usage:
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name-or-port>
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name-or-port> --marker "Add a task"
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name-or-port> --screenshot /tmp/mock.png
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "Add a task" --screenshot /tmp/mock.png --open
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "Add a task" --refresh
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --restart --marker "Add a task" --loads-cleanly
    uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --marker "Add a task" --graphics
"""

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from supervisord_client.data_types import SupervisorMethod
from supervisord_client.errors import (
    SupervisorError,
    SupervisorFaultError,
    SupervisorUnreachableError,
)
from supervisord_client.rpc import (
    SUPERVISOR_LOG_DIR,
    process_info,
    restart_program,
    supervisor_socket_path,
)
from workspace_layout.cli import (
    LayoutCliContext,
    context_from_environment,
    run_layout_cli,
)

from workspace_scripts.headless_fortress import (
    HEADLESS_LAUNCH_ARGS,
    fortress_executable_path,
)

# Where a verified page is shown: opened beside the chat, or reloaded in the windows already showing it.
Surface = Literal["open", "refresh"]

LOCALHOST_PORT_RE = re.compile(r"http://(?:localhost|127\.0\.0\.1):(\d+)")
SUPERVISOR_URL_RE = re.compile(r"--url\s+http://(?:localhost|127\.0\.0\.1):(\d+)")
PORT_ASSIGN_RE = re.compile(r"PORT\s*=\s*(?:int\(.*,\s*)?(\d+)")
# After a start, any of these means the program died (or never ran) instead
# of settling: supervisord reports BACKOFF within a tenth of a second of a
# crash, long before the startsecs window would have made supervisorctl
# return.
_DEAD_AFTER_START_STATES = frozenset(
    {"BACKOFF", "FATAL", "EXITED", "STOPPED", "UNKNOWN"}
)
# --restart needs room for an interpreter to import the app and bind; the
# plain check keeps the short default.
RESTART_MIN_TIMEOUT = 15.0
DEFAULT_TIMEOUT = 5.0
# The graphics report's browser draws with no GPU, and a page heavy enough to need the report loads slowly in it.
_GRAPHICS_MIN_TIMEOUT = 30.0
DEFAULT_POLL_INTERVAL = 0.05


def _find_repo_root() -> Path:
    script_root = Path(__file__).resolve().parents[3]
    if (script_root / "pyproject.toml").exists() and (
        script_root / "system/supervisord.conf"
    ).exists():
        return script_root
    current = Path.cwd().resolve()
    for parent in [current, *current.parents]:
        if (parent / "pyproject.toml").exists() and (
            parent / "system/supervisord.conf"
        ).exists():
            return parent
    return current


def _resolve_target(
    target: str, repo_root: Path
) -> tuple[int, str | None, Path | None]:
    """Resolves target (name, port, or URL) to (port, app_name, runner_path)."""
    # 1. URL input
    if target.startswith("http://") or target.startswith("https://"):
        parsed = urllib.parse.urlparse(target)
        if parsed.port:
            return parsed.port, None, None
        return (443 if parsed.scheme == "https" else 80), None, None

    # 2. Port number input
    if target.isdigit():
        return int(target), None, None

    # 3. App name
    name = target
    package = name.replace("-", "_")
    runner_path = repo_root / f"system/apps/{package}/src/{package}/runner.py"
    if not runner_path.exists():
        runner_path = None

    # Check data/.state/apps.toml
    apps_toml = repo_root / "data/.state/apps.toml"
    if apps_toml.exists():
        try:
            import tomllib

            data = tomllib.loads(apps_toml.read_text())
            for app_entry in data.get("apps", []):
                if app_entry.get("name") == name and "url" in app_entry:
                    m = LOCALHOST_PORT_RE.search(app_entry["url"])
                    if m:
                        return int(m.group(1)), name, runner_path
        except Exception:
            pass

    # Check system/supervisord.conf
    sup_conf = repo_root / "system/supervisord.conf"
    if sup_conf.exists():
        text = sup_conf.read_text()
        section_start = text.find(f"[program:{name}]")
        if section_start != -1:
            next_section = text.find("[program:", section_start + 1)
            section = text[
                section_start : next_section if next_section != -1 else len(text)
            ]
            m = SUPERVISOR_URL_RE.search(section)
            if m:
                return int(m.group(1)), name, runner_path

    # Check runner.py default PORT
    if runner_path and runner_path.exists():
        content = runner_path.read_text()
        m = PORT_ASSIGN_RE.search(content)
        if m:
            return int(m.group(1)), name, runner_path

    sys.exit(
        f"error: could not resolve port for app '{target}' (checked apps.toml, supervisord.conf, runner.py)"
    )


def is_dead_after_start(statename: str) -> bool:
    """True when a program started a moment ago has already died or given up."""
    return statename in _DEAD_AFTER_START_STATES


def effective_timeout(timeout: float, restart: bool) -> float:
    return max(timeout, RESTART_MIN_TIMEOUT) if restart else timeout


def _stderr_tail(name: str, lines: int = 20) -> str:
    log_path = SUPERVISOR_LOG_DIR / f"{name}-stderr.log"
    try:
        tail = log_path.read_text(errors="replace").splitlines()[-lines:]
    except OSError:
        return f"(no stderr log at {log_path})"
    return f"--- last {len(tail)} lines of {log_path} ---\n" + "\n".join(tail)


def _restart_failure(
    name: str,
    socket_path: Path,
    error: SupervisorFaultError | SupervisorUnreachableError,
) -> str:
    """What to tell the agent when the restart failed, by the call that failed."""
    if isinstance(error, SupervisorFaultError):
        if error.method is SupervisorMethod.GET_PROCESS_INFO:
            return f"supervisord knows no program {name!r} ({error.fault_string}); is its .conf loaded (supervisorctl reread && supervisorctl update)?"
        if error.method is SupervisorMethod.STOP_PROCESS:
            return f"supervisord could not stop {name}: {error.fault_string}"
        # SPAWN_ERROR, ABNORMAL_TERMINATION, ...: a start that failed at once.
        return f"supervisord could not start {name}: {error.fault_string}\n{_stderr_tail(name)}"
    if error.method is SupervisorMethod.GET_PROCESS_INFO:
        return f"cannot reach supervisord at {socket_path} ({error.reason}); is it running?"
    if error.method is SupervisorMethod.STOP_PROCESS:
        return (
            f"lost supervisord at {socket_path} while stopping {name} ({error.reason})"
        )
    return f"lost supervisord at {socket_path} while starting {name} ({error.reason})"


def _restart_program(name: str, socket_path: Path) -> Callable[[], str | None]:
    """Bounce ``name`` without waiting out ``startsecs``; return a check that reports an early death.

    supervisorctl's ``restart`` blocks until the program has been up ``startsecs``
    (30 s for a scaffolded app), although the port answers within a second. The
    restart starts it without waiting, and the caller reads readiness from the
    port instead; the returned callable is polled meanwhile so a program that
    dies on start fails the call immediately, stderr log attached.
    """
    try:
        restart_program(name, wait_for_start=False, socket_path=socket_path)
    except (SupervisorFaultError, SupervisorUnreachableError) as error:
        sys.exit(f"error: {_restart_failure(name, socket_path, error)}")

    def early_death() -> str | None:
        try:
            statename = process_info(name, socket_path, timeout=None)["statename"]
        except SupervisorError as error:
            return f"lost track of {name} in supervisord after the restart: {error}"
        if is_dead_after_start(statename):
            return f"{name} is {statename} after the restart: it died before answering.\n{_stderr_tail(name)}"
        return None

    return early_death


def _surface(name: str, mode: Surface, context: LayoutCliContext) -> None:
    """Open the app's window beside the chat, or refresh its open windows, through workspace-layout."""
    args = ["open", name, "--beside"] if mode == "open" else ["refresh", "--app", name]
    returncode = run_layout_cli(args, context)
    if returncode != 0:
        sys.exit(f"error: workspace-layout {' '.join(args)} exited {returncode}")


def _poll_health_for_reload(
    port: int, runner_path: Path | None, timeout: float, interval: float
) -> None:
    """If runner_path was recently modified, ensure the server has reloaded with started_at >= mtime."""
    if not runner_path or not runner_path.exists():
        return

    mtime = runner_path.stat().st_mtime
    now = time.time()
    # If the file was modified in the last 15 seconds, verify reload
    if (now - mtime) > 15.0:
        return

    health_url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            req = urllib.request.Request(
                health_url, headers={"User-Agent": "smoketest"}
            )
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    body = resp.read().decode("utf-8", errors="replace")
                    try:
                        data = json.loads(body)
                        started_at = data.get("started_at")
                        if started_at is not None and float(started_at) >= (
                            mtime - 0.1
                        ):
                            return
                    except Exception:
                        return
        except Exception:
            pass
        time.sleep(interval)


def _poll_http(
    url: str,
    marker: str | None,
    timeout: float,
    interval: float,
    abort_check: Callable[[], str | None] | None = None,
) -> tuple[int, str]:
    """Actively polls the target URL until 200 OK and optional marker is found.

    ``abort_check`` is asked between attempts; a message from it ends the poll
    with that error instead of waiting for the deadline.
    """
    deadline = time.time() + timeout
    last_error = None
    last_body = ""
    last_code = 0

    while time.time() < deadline:
        if abort_check is not None:
            failure = abort_check()
            if failure is not None:
                sys.exit(f"error: {failure}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "smoketest"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                last_code = resp.status
                last_body = resp.read().decode("utf-8", errors="replace")
                if 200 <= last_code < 400:
                    if marker is None or marker in last_body:
                        return last_code, last_body
        except urllib.error.HTTPError as e:
            last_code = e.code
            try:
                last_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                last_body = ""
            last_error = f"HTTP {e.code}"
        except Exception as e:
            last_error = str(e)

        time.sleep(interval)

    if marker and (200 <= last_code < 400) and marker not in last_body:
        snippet = (last_body[:300] + "...") if len(last_body) > 300 else last_body
        sys.exit(
            f"error: HTTP responded {last_code} within {timeout}s, but marker {marker!r} was not found.\n"
            f"Response snippet:\n{snippet}"
        )

    sys.exit(
        f"error: failed to connect to {url} within {timeout}s (last error: {last_error})"
    )


# How long a page is given to go quiet once it has loaded. A page that keeps a connection open (a stream, a
# socket, a poll) never does, and is judged on what it had asked for by then.
_SETTLE_TIMEOUT_SECONDS = 5.0


def _run_playwright_check(
    url: str,
    marker: str | None,
    screenshot_path: Path | None,
    timeout: float,
    is_checking_load: bool = False,
) -> None:
    """Render the page in a headless browser and check the marker is in it.

    Without ``is_checking_load`` the page is read as soon as its markup is parsed. With it, the page is
    given until its requests have gone quiet, and the call fails when a script raised or a request to the
    app's own origin was answered with an error meanwhile.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import Response as PageResponse
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit(
            "error: playwright is not installed in the workspace venv. Run `uv sync --all-packages`, then "
            "`uv run --no-sync system/scripts/workspace_scripts/verify_app.py ...`."
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=fortress_executable_path(),
            args=list(HEADLESS_LAUNCH_ARGS),
            headless=True,
        )
        page = browser.new_page()
        problems: list[str] = []
        origin = urllib.parse.urlsplit(url).netloc

        def note_script_error(error: PlaywrightError) -> None:
            problems.append(f"a script raised: {error}")

        def note_failed_request(response: PageResponse) -> None:
            asked = urllib.parse.urlsplit(response.url)
            if asked.netloc == origin and response.status >= 400:
                problems.append(
                    f"{response.request.method} {asked.path} answered {response.status}"
                )

        if is_checking_load:
            page.on("pageerror", note_script_error)
            page.on("response", note_failed_request)
        page.goto(
            url,
            wait_until="load" if is_checking_load else "domcontentloaded",
            timeout=int(timeout * 1000),
        )
        if is_checking_load:
            try:
                page.wait_for_load_state(
                    "networkidle", timeout=int(_SETTLE_TIMEOUT_SECONDS * 1000)
                )
            except PlaywrightTimeoutError:
                pass
            if problems:
                browser.close()
                sys.exit(
                    "error: the page did not load cleanly:\n"
                    + "\n".join(f"  {problem}" for problem in problems)
                )

        content = page.content()
        if marker and marker not in content:
            snippet = (content[:300] + "...") if len(content) > 300 else content
            browser.close()
            sys.exit(
                f"error: browser loaded page, but marker {marker!r} was missing in DOM.\nSnippet:\n{snippet}"
            )

        if screenshot_path:
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot_path))
            print(f"Screenshot: {screenshot_path}")

        browser.close()


def _graphics_report(url: str, timeout: float) -> str:
    """What the page at ``url`` takes of the browser's tile-memory budget as it loads, as text."""
    # Imported here because it brings Playwright with it, which the checks that render nothing never load.
    from workspace_scripts.graphics_report import (
        GraphicsMeasurementError,
        measuring_graphics,
        render_graphics_report,
    )

    try:
        with measuring_graphics(url, timeout_seconds=timeout) as measurement:
            return render_graphics_report(measurement.report())
    except GraphicsMeasurementError as error:
        sys.exit(f"error: the page's graphics could not be measured: {error}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument(
        "target", help="app name (e.g. todo), port (e.g. 8080), or full URL"
    )
    parser.add_argument(
        "--marker", default=None, help="expected string in the response or DOM"
    )
    parser.add_argument(
        "--screenshot", default=None, help="path to write page screenshot (PNG)"
    )
    parser.add_argument(
        "--path", default="/", help="URL path to test (defaults to '/')"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"timeout in seconds (default: {DEFAULT_TIMEOUT:g}; at least {RESTART_MIN_TIMEOUT:g} with --restart, "
        f"and at least {_GRAPHICS_MIN_TIMEOUT:g} for the page load --graphics measures)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help=f"retry interval in seconds (default: {DEFAULT_POLL_INTERVAL:g})",
    )
    parser.add_argument(
        "--wait-reload",
        action="store_true",
        help="verify /health reload timestamp against runner mtime",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="restart the app's supervisord program first, without waiting out its startsecs window (app name only)",
    )
    parser.add_argument(
        "--loads-cleanly",
        action="store_true",
        help="render the page in a browser and fail on a script error, or a request to the app that "
        "fails, while it loads; the marker is then looked for in the page as rendered",
    )
    parser.add_argument(
        "--graphics",
        action="store_true",
        help="after the checks pass, report how much of the browser's memory for drawing the page takes "
        "as it loads and, when the page is close to it or over it, which of its layers take it; what the "
        "report says never fails the call, and a page that could not be measured does",
    )
    surface = parser.add_mutually_exclusive_group()
    surface.add_argument(
        "--open",
        action="store_true",
        help="after the checks pass, open the app's window beside the chat",
    )
    surface.add_argument(
        "--refresh",
        action="store_true",
        help="after the checks pass, reload the app's open windows",
    )
    args = parser.parse_args(argv)
    check_app(
        args.target,
        marker=args.marker,
        screenshot=Path(args.screenshot) if args.screenshot else None,
        path=args.path,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        is_waiting_for_reload=args.wait_reload,
        is_restarting=args.restart,
        is_checking_load=args.loads_cleanly,
        is_reporting_graphics=args.graphics,
        surface="open" if args.open else "refresh" if args.refresh else None,
    )


def check_app(
    target: str,
    *,
    marker: str | None = None,
    screenshot: Path | None = None,
    path: str = "/",
    timeout: float = DEFAULT_TIMEOUT,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    is_waiting_for_reload: bool = False,
    is_restarting: bool = False,
    is_checking_load: bool = False,
    is_reporting_graphics: bool = False,
    surface: Surface | None = None,
) -> None:
    """Check the app ``target`` names (a name, a port or a URL) as the command line describes, optionally
    restarting it first and showing it after (``surface`` is ``"open"`` or ``"refresh"``). Exits, with the
    reason, when a check fails."""
    repo_root = _find_repo_root()
    port, app_name, runner_path = _resolve_target(target, repo_root)
    if (is_restarting or surface is not None) and app_name is None:
        sys.exit(
            "error: --restart, --open and --refresh need the app's name, not a port or URL"
        )
    timeout = effective_timeout(timeout, is_restarting)

    t0 = time.time()

    # 0. Restart without the startsecs wait; the port poll below is the readiness check.
    abort_check = None
    if is_restarting:
        assert app_name is not None
        abort_check = _restart_program(app_name, supervisor_socket_path())

    # 1. Reload verification if applicable (a fresh restart needs none)
    if (is_waiting_for_reload or runner_path) and not is_restarting:
        _poll_health_for_reload(
            port, runner_path, timeout=min(timeout, 3.0), interval=poll_interval
        )

    # 2. HTTP polling & marker check. A page checked as it loads is searched for the marker once rendered,
    # where text its script draws is too.
    url = f"http://127.0.0.1:{port}{path}"
    status_code, body = _poll_http(
        url,
        None if is_checking_load else marker,
        timeout=timeout,
        interval=poll_interval,
        abort_check=abort_check,
    )
    t_http = time.time()
    if abort_check is not None:
        failure = abort_check()
        if failure is not None:
            sys.exit(f"error: {failure}")

    screenshot_path = screenshot.resolve() if screenshot else None

    # 3. Playwright render & screenshot if requested
    restarted = "restarted and " if is_restarting else ""
    if screenshot_path or is_checking_load:
        _run_playwright_check(
            url, marker, screenshot_path, timeout, is_checking_load=is_checking_load
        )
        t_shot = time.time()
        rendered = "full render + screenshot" if screenshot_path else "loaded cleanly"
        print(
            f"OK: {url} {restarted}responding (HTTP {status_code}) in {t_http - t0:.2f}s ({rendered} in {t_shot - t0:.2f}s)"
        )
    else:
        print(
            f"OK: {url} {restarted}responding (HTTP {status_code}) in {t_http - t0:.2f}s"
        )

    if marker:
        print(f"Marker confirmed: {marker!r}")

    # 4. Surface the verified page
    if surface is not None:
        assert app_name is not None
        context = context_from_environment()
        _surface(
            app_name,
            surface,
            context._replace(apps_file=repo_root / context.apps_file),
        )

    # 5. The graphics report, last: it is advice about a page that passed, so it never holds the page back.
    if is_reporting_graphics:
        print(_graphics_report(url, max(timeout, _GRAPHICS_MIN_TIMEOUT)))


if __name__ == "__main__":
    main()
