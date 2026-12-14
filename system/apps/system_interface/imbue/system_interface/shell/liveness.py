"""Liveness probes behind ``AppInventoryEntry.is_running`` (see ``shell/data_types.py``).

The registry row is an app's identity; whether it is running is derived state,
never stored. A row carrying a ``program`` (see ``forward_port.py --program``)
is supervised, so supervisord's own process state -- read over the same RPC
socket ``supervisorctl`` uses -- is the only authority: while such an app is
stopped its port may be the shell's own parker (``shell/port_parking.py``),
whose first accepted connection starts the app, so a TCP connect would both
wake it and read it as running. A row without one is managed outside the
workspace, so the best available signal is whether anything answers a TCP
connect on the row's registered URL.
"""

import socket
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field
from supervisord_client.errors import SupervisorFaultError
from supervisord_client.errors import SupervisorUnreachableError
from supervisord_client.rpc import all_process_info
from supervisord_client.rpc import start_program
from supervisord_client.rpc import stop_program
from supervisord_client.rpc import supervisor_socket_path
from supervisord_client.rpc import tail_stderr_log

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.system_interface.shell.errors import SupervisorProgramActionError

# One probe (RPC call or TCP connect) must never stall the liveness sweep: both
# targets are loopback-local, so anything slower than this is effectively down.
_PROBE_TIMEOUT_SECONDS: Final[float] = 2.0

SUPERVISOR_RUNNING_STATENAME: Final[str] = "RUNNING"
SUPERVISOR_STARTING_STATENAME: Final[str] = "STARTING"
SUPERVISOR_BACKOFF_STATENAME: Final[str] = "BACKOFF"
SUPERVISOR_FATAL_STATENAME: Final[str] = "FATAL"
# Reached only through stopProcess (a start that fails ends in FATAL, an exit after running in EXITED).
SUPERVISOR_STOPPED_STATENAME: Final[str] = "STOPPED"
# The supervisord process states that mean "the program is up (or coming up)".
# STOPPED / STOPPING / EXITED / BACKOFF / FATAL / UNKNOWN all render as stopped.
_RUNNING_STATE_NAMES: Final[frozenset[str]] = frozenset({SUPERVISOR_RUNNING_STATENAME, SUPERVISOR_STARTING_STATENAME})
# The states in which a program is neither up nor about to bind its port again on its own: what the shell parks.
SUPERVISOR_DOWN_STATENAMES: Final[frozenset[str]] = frozenset(
    {SUPERVISOR_STOPPED_STATENAME, "EXITED", SUPERVISOR_FATAL_STATENAME, "UNKNOWN"}
)


class SupervisorProgramState(FrozenModel):
    """One supervised program as getAllProcessInfo reports it."""

    statename: str = Field(description="Supervisord's state name for the program (RUNNING, STARTING, STOPPED, ...)")
    pid: int = Field(
        description="The process supervisord last spawned for the program, so a new value means the program was "
        "started again; 0 when supervisord has none"
    )


def start_supervisor_program(program: str, socket_path: Path) -> None:
    """Ask supervisord to start ``program``. Idempotent: already-started is success.

    ``wait=False`` so the RPC answers immediately and the liveness sweep tracks
    the program through STARTING; waiting out a slow start would outlive the
    socket timeout. Raises SupervisorProgramActionError when supervisord
    refuses (an unknown program, a spawn error) or cannot be reached.
    """
    try:
        start_program(program, wait=False, socket_path=socket_path, timeout=_PROBE_TIMEOUT_SECONDS)
    except SupervisorFaultError as e:
        raise SupervisorProgramActionError(f"supervisord refused to start {program!r}: {e.fault_string}") from e
    except SupervisorUnreachableError as e:
        raise SupervisorProgramActionError(f"could not reach supervisord to start {program!r}: {e.reason}") from e


def stop_supervisor_program(program: str, socket_path: Path) -> None:
    """Ask supervisord to stop ``program``. Idempotent: not-running is success.

    ``wait=False`` for the same reason as the start: waiting out stopwaitsecs
    (10s by default) would outlive the socket timeout, and the liveness sweep
    tracks the program through STOPPING anyway.
    """
    try:
        stop_program(program, wait=False, socket_path=socket_path, timeout=_PROBE_TIMEOUT_SECONDS)
    except SupervisorFaultError as e:
        raise SupervisorProgramActionError(f"supervisord refused to stop {program!r}: {e.fault_string}") from e
    except SupervisorUnreachableError as e:
        raise SupervisorProgramActionError(f"could not reach supervisord to stop {program!r}: {e.reason}") from e


def tail_supervisor_program_stderr(program: str, length: int, socket_path: Path) -> str | None:
    """The last ``length`` bytes of ``program``'s stderr log, as supervisord's ``tailProcessStderrLog`` answers them
    (``[bytes, offset, overflow]``; an offset of 0 with a log longer than ``length`` moves to the log's end); None
    when supervisord refuses (an unknown program) or cannot be reached."""
    try:
        return tail_stderr_log(program, length, socket_path, _PROBE_TIMEOUT_SECONDS)
    except SupervisorFaultError as e:
        _loguru_logger.debug("Supervisord refused the stderr tail of {!r}: {}", program, e.fault_string)
        return None
    except SupervisorUnreachableError as e:
        _loguru_logger.debug("Failed to reach supervisord for the stderr tail of {!r}: {}", program, e.reason)
        return None


def fetch_supervisor_program_states(socket_path: Path) -> dict[str, bool] | None:
    """Every supervised program's up/down state in one getAllProcessInfo RPC; None when supervisord cannot be
    reached, so the caller keeps what it last knew rather than presenting a guess as supervisord's answer."""
    state_by_program = fetch_supervisor_programs(socket_path)
    if state_by_program is None:
        return None
    return {program: state.statename in _RUNNING_STATE_NAMES for program, state in state_by_program.items()}


def fetch_supervisor_programs(socket_path: Path) -> dict[str, SupervisorProgramState] | None:
    """Every supervised program's ``statename`` and ``pid`` in one getAllProcessInfo RPC.

    Returns None when supervisord cannot be reached (or answers with something
    unmarshallable). Keys are bare program names --
    the same names ``forward_port.py --program`` registers and the per-program
    RPCs use (this config defines no supervisord groups).
    """
    try:
        process_infos = all_process_info(socket_path, _PROBE_TIMEOUT_SECONDS)
    except SupervisorFaultError as e:
        _loguru_logger.debug("Supervisord refused getAllProcessInfo: {}", e.fault_string)
        return None
    except SupervisorUnreachableError as e:
        _loguru_logger.debug("Failed to reach supervisord for getAllProcessInfo: {}", e.reason)
        return None
    state_by_program: dict[str, SupervisorProgramState] = {}
    for process_info in process_infos:
        program_name = str(process_info.get("name", ""))
        pid = process_info.get("pid")
        if program_name:
            state_by_program[program_name] = SupervisorProgramState(
                statename=str(process_info.get("statename", "")), pid=pid if isinstance(pid, int) else 0
            )
    return state_by_program


def probe_all_app_liveness(probe_targets: Sequence[tuple[str, str, str]]) -> dict[str, bool]:
    """Derive ``is_running`` for the registry rows in one sweep; a row the answer leaves out keeps its last liveness.

    At most one batched supervisord RPC answers for all supervised rows,
    instead of one unix-socket round trip per row per sweep (and none at all
    when no row is supervised -- the sweep runs on a timer regardless of
    registry contents, so an idle registry must not cost an RPC per pass).
    A supervised row is answered by supervisord alone and is left out when
    supervisord cannot answer at all or does not know the program: its port may
    be the shell's parker, which a TCP connect would wake. An unsupervised row
    (no program) is answered by the TCP probe.
    """
    is_any_row_supervised = any(program for _name, program, _url in probe_targets)
    is_running_by_program = (
        fetch_supervisor_program_states(supervisor_socket_path()) if is_any_row_supervised else None
    )
    is_running_by_name: dict[str, bool] = {}
    for name, program, url in probe_targets:
        if not program:
            is_running_by_name[name] = probe_tcp_url(url)
            continue
        supervised_state = is_running_by_program.get(program) if is_running_by_program is not None else None
        if supervised_state is not None:
            is_running_by_name[name] = supervised_state
    return is_running_by_name


def probe_tcp_url(url: str) -> bool:
    """Whether anything accepts a TCP connect on ``url``'s host and port."""
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname
    if host is None:
        return False
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT_SECONDS):
            return True
    except OSError:
        return False
