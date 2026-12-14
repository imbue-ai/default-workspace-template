"""supervisord's programs, asked and driven over its control socket.

Asked directly over XML-RPC, as ``supervisorctl`` itself does: starting a ``supervisorctl``
process each time costs about 80 ms of CPU, and its ``start`` and ``restart`` block until the
program has been up ``startsecs``. Stdlib-only: the memory guard's programs import this under a
plain ``python3``.

Every call raises SupervisorUnreachableError when supervisord cannot be asked (or its answer
cannot be read) and SupervisorFaultError when it answers with a fault, except the faults a call
names as already being what it asked for.
"""

import http.client
import logging
import os
import socket
import xml.parsers.expat
import xmlrpc.client
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, cast

from supervisord_client.data_types import (
    ProcessState,
    ProgramsUpdate,
    SupervisorMethod,
)
from supervisord_client.errors import (
    SupervisorError,
    SupervisorFaultError,
    SupervisorUnreachableError,
)

# supervisord's control socket (system/supervisord.conf's [unix_http_server]); the env var names another.
SUPERVISOR_SOCKET: Final[Path] = Path("/var/run/supervisor.sock")
SUPERVISOR_SOCKET_ENV: Final[str] = "MINDS_SUPERVISOR_SOCKET"
# Where supervisord writes each program's `<name>-stdout.log` and `<name>-stderr.log` (childlogdir).
SUPERVISOR_LOG_DIR: Final[Path] = Path("/var/log/supervisor")
# Both ends are on this machine, so a call slower than this is a supervisord that is effectively down.
DEFAULT_TIMEOUT_SECONDS: Final[float] = 2.0
# supervisord's fault codes (supervisor.xmlrpc.Faults), pinned because the supervisor package is not a
# dependency: the RPC protocol is the contract.
FAILED_FAULT: Final[int] = 30
ALREADY_STARTED_FAULT: Final[int] = 60
NOT_RUNNING_FAULT: Final[int] = 70
# The states in which supervisord counts a program as running: it refuses a start (ALREADY_STARTED) until the
# program is stopped.
STOPPABLE_STATES: Final[frozenset[ProcessState]] = frozenset(
    {ProcessState.RUNNING, ProcessState.STARTING, ProcessState.BACKOFF}
)
_logger = logging.getLogger(__name__)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: Path, timeout: float | None) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._socket_path))


class _UnixTransport(xmlrpc.client.Transport):
    """XML-RPC over a unix socket (the stdlib transport only speaks TCP)."""

    def __init__(self, socket_path: Path, timeout: float | None) -> None:
        super().__init__()
        self._socket_path = socket_path
        self._timeout = timeout

    def make_connection(
        self, host: str | tuple[str, dict[str, str]]
    ) -> http.client.HTTPConnection:
        return _UnixHTTPConnection(self._socket_path, self._timeout)


def supervisor_socket_path(environ: Mapping[str, str] = os.environ) -> Path:
    """The socket to reach supervisord on: the one ``MINDS_SUPERVISOR_SOCKET`` names, else the default."""
    return Path(environ.get(SUPERVISOR_SOCKET_ENV) or SUPERVISOR_SOCKET)


def _call(
    method: SupervisorMethod,
    *args: object,
    socket_path: Path,
    timeout: float | None,
) -> object:
    proxy = xmlrpc.client.ServerProxy(
        "http://localhost/RPC2", transport=_UnixTransport(socket_path, timeout)
    )
    remote_method = getattr(proxy.supervisor, method.value)
    try:
        return remote_method(*args)
    except xmlrpc.client.Fault as fault:
        raise SupervisorFaultError(
            method, fault.faultCode, fault.faultString
        ) from fault
    except (
        OSError,
        xmlrpc.client.Error,
        http.client.HTTPException,
        xml.parsers.expat.ExpatError,
    ) as error:
        raise SupervisorUnreachableError(method, socket_path, str(error)) from error


def all_process_info(
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Every program supervisord knows, one dict each: name, group, statename, start, stop, now, exitstatus,
    spawnerr, pid, and more (supervisor's getProcessInfo). An answer that is not a list cannot be read."""
    infos = _call(
        SupervisorMethod.GET_ALL_PROCESS_INFO, socket_path=socket_path, timeout=timeout
    )
    if not isinstance(infos, list):
        raise SupervisorUnreachableError(
            SupervisorMethod.GET_ALL_PROCESS_INFO,
            socket_path,
            f"answered a {type(infos).__name__}, not a list of programs",
        )
    return [cast(dict[str, Any], info) for info in infos if isinstance(info, dict)]


def process_info(
    name: str,
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """One program's info, as ``all_process_info`` lists it; a program supervisord does not know is a fault."""
    info = _call(
        SupervisorMethod.GET_PROCESS_INFO,
        name,
        socket_path=socket_path,
        timeout=timeout,
    )
    return cast(dict[str, Any], info)


def supervised_pids(
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, int]:
    """supervisord program -> pid, for the programs running now; empty when supervisord cannot be asked."""
    try:
        infos = all_process_info(socket_path, timeout)
    except SupervisorError as error:
        _logger.debug("Could not ask supervisord for its programs: %s", error)
        return {}
    pids: dict[str, int] = {}
    for entry in infos:
        name, pid = entry.get("name"), entry.get("pid")
        if (
            entry.get("statename") == ProcessState.RUNNING
            and isinstance(name, str)
            and isinstance(pid, int)
            and pid
        ):
            pids[name] = pid
    return pids


def start_program(
    name: str,
    *,
    wait: bool,
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """Ask supervisord to start ``name``; a program already started is what was asked for.

    With ``wait`` supervisord answers once the program has been up ``startsecs``, longer than the
    default timeout allows; without it, at once, and the caller follows the program's state itself.
    """
    try:
        _call(
            SupervisorMethod.START_PROCESS,
            name,
            wait,
            socket_path=socket_path,
            timeout=timeout,
        )
    except SupervisorFaultError as fault:
        if fault.fault_code != ALREADY_STARTED_FAULT:
            raise


def stop_program(
    name: str,
    *,
    wait: bool,
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """Ask supervisord to stop ``name``; a program that is not running is what was asked for.

    With ``wait`` supervisord answers once the program has exited, up to its ``stopwaitsecs``
    (10 s by default), longer than the default timeout allows.
    """
    try:
        _call(
            SupervisorMethod.STOP_PROCESS,
            name,
            wait,
            socket_path=socket_path,
            timeout=timeout,
        )
    except SupervisorFaultError as fault:
        if fault.fault_code != NOT_RUNNING_FAULT:
            raise


def tail_stderr_log(
    name: str,
    length: int,
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """The last ``length`` bytes of ``name``'s stderr log (supervisor's ``tailProcessStderrLog``, asked from the
    start so a longer log answers its end); a program supervisord does not know is a fault, and an answer that is
    not ``[text, offset, overflow]`` cannot be read."""
    answer = _call(
        SupervisorMethod.TAIL_PROCESS_STDERR_LOG,
        name,
        0,
        length,
        socket_path=socket_path,
        timeout=timeout,
    )
    if not isinstance(answer, list) or not answer or not isinstance(answer[0], str):
        raise SupervisorUnreachableError(
            SupervisorMethod.TAIL_PROCESS_STDERR_LOG,
            socket_path,
            f"answered {answer!r} where [text, offset, overflow] was expected",
        )
    return answer[0]


def needs_stop(statename: str) -> bool:
    """Whether supervisord must stop a program in this state before it can be started again."""
    return statename in STOPPABLE_STATES


def restart_program(
    name: str,
    *,
    wait_for_start: bool,
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = None,
) -> None:
    """Stop ``name`` if supervisord counts it as running, waiting for it to exit, then start it. The stop
    waits, so the default timeout is none.

    With ``wait_for_start`` the start answers once the program has been up ``startsecs``, and a program that
    dies first is a fault, as with ``supervisorctl restart``; without it the start answers at once and the
    caller reads readiness from the program itself (``startsecs`` is 30 s for a scaffolded app).

    An error's ``method`` says which call failed: reading the program's state (a fault there is an unknown
    program), stopping it, or starting it."""
    statename = process_info(name, socket_path, timeout)["statename"]
    if needs_stop(statename):
        stop_program(name, wait=True, socket_path=socket_path, timeout=timeout)
    start_program(name, wait=wait_for_start, socket_path=socket_path, timeout=timeout)


def _group_names(
    method: SupervisorMethod, value: object, socket_path: Path
) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise SupervisorUnreachableError(
            method,
            socket_path,
            f"answered {value!r} where a list of group names was expected",
        )
    return tuple(cast(list[str], value))


def update_programs(
    socket_path: Path = SUPERVISOR_SOCKET,
    timeout: float | None = None,
) -> ProgramsUpdate:
    """Have supervisord reread its config files and act on what changed, as ``supervisorctl update`` does:
    a group gone from the config is stopped and removed (left in place when a stop fails), a changed one is
    stopped, removed and added again, and a new one is added, which starts its autostart programs. The
    stops wait for the programs to exit, so the default timeout is none."""
    answer = _call(
        SupervisorMethod.RELOAD_CONFIG, socket_path=socket_path, timeout=timeout
    )
    if not (
        isinstance(answer, list)
        and len(answer) == 1
        and isinstance(answer[0], list)
        and len(answer[0]) == 3
    ):
        raise SupervisorUnreachableError(
            SupervisorMethod.RELOAD_CONFIG,
            socket_path,
            f"answered {answer!r} where [[added, changed, removed]] was expected",
        )
    added, changed, removed = (
        _group_names(SupervisorMethod.RELOAD_CONFIG, names, socket_path)
        for names in answer[0]
    )
    not_removed: list[str] = []
    for group in removed:
        results = _call(
            SupervisorMethod.STOP_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
        if isinstance(results, list) and any(
            isinstance(result, dict) and result.get("status") == FAILED_FAULT
            for result in results
        ):
            not_removed.append(group)
            continue
        _call(
            SupervisorMethod.REMOVE_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
    for group in changed:
        _call(
            SupervisorMethod.STOP_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
        _call(
            SupervisorMethod.REMOVE_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
        _call(
            SupervisorMethod.ADD_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
    for group in added:
        _call(
            SupervisorMethod.ADD_PROCESS_GROUP,
            group,
            socket_path=socket_path,
            timeout=timeout,
        )
    return ProgramsUpdate(
        added=added,
        changed=changed,
        removed=tuple(group for group in removed if group not in not_removed),
        not_removed=tuple(not_removed),
    )
