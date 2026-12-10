"""The supervisord client against a stand-in for supervisord's control socket."""

import configparser
import xmlrpc.client
from pathlib import Path

import pytest

from supervisord_client import rpc
from supervisord_client.data_types import SupervisorMethod
from supervisord_client.errors import SupervisorFaultError, SupervisorUnreachableError
from supervisord_client.testing import fake_supervisord, refused_supervisord

_BAD_NAME_FAULT = 10
_SPAWN_ERROR_FAULT = 50


def test_running_programs_are_read_from_the_supervisor_socket() -> None:
    with fake_supervisord(
        getAllProcessInfo=lambda: [
            {"name": "budget", "statename": "RUNNING", "pid": 40},
            {"name": "notes", "statename": "STOPPED", "pid": 0},
            {"name": "chat", "statename": "RUNNING", "pid": 25},
        ]
    ) as sock:
        assert rpc.supervised_pids(sock) == {"budget": 40, "chat": 25}
        # No supervisord to ask: no programs, and no error.
        assert rpc.supervised_pids(sock.with_name("missing.sock")) == {}


def test_every_programs_info_is_read_and_an_unreachable_supervisord_raises() -> None:
    programs = [
        {"name": "budget", "statename": "FATAL", "exitstatus": 1, "spawnerr": ""},
        {"name": "chat", "statename": "RUNNING", "exitstatus": 0, "spawnerr": ""},
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        assert rpc.all_process_info(sock) == programs
        with pytest.raises(SupervisorUnreachableError, match="missing.sock") as missing:
            rpc.all_process_info(sock.with_name("missing.sock"))
    assert missing.value.method is SupervisorMethod.GET_ALL_PROCESS_INFO
    with refused_supervisord() as refused:
        with pytest.raises(SupervisorUnreachableError) as unreachable:
            rpc.all_process_info(refused)
    assert str(unreachable.value).startswith(f"cannot reach supervisord at {refused}: ")


def test_the_supervisor_socket_is_the_one_the_workspace_configures() -> None:
    conf = configparser.ConfigParser(interpolation=None, strict=False)
    conf.read(Path(__file__).parents[4] / "supervisord.conf")

    assert conf["unix_http_server"]["file"] == str(rpc.SUPERVISOR_SOCKET)


def test_the_socket_env_var_names_another_socket_and_an_empty_one_is_unset() -> None:
    assert rpc.supervisor_socket_path({}) == rpc.SUPERVISOR_SOCKET
    assert rpc.supervisor_socket_path({rpc.SUPERVISOR_SOCKET_ENV: ""}) == (
        rpc.SUPERVISOR_SOCKET
    )
    assert rpc.supervisor_socket_path(
        {rpc.SUPERVISOR_SOCKET_ENV: "/tmp/other.sock"}
    ) == Path("/tmp/other.sock")


def test_a_stop_tolerates_a_program_not_running_and_reports_any_other_fault() -> None:
    asked: list[tuple[object, object]] = []

    def stop_process(name: object, wait: object) -> bool:
        asked.append((name, wait))
        if name == "notes":
            raise xmlrpc.client.Fault(rpc.NOT_RUNNING_FAULT, "NOT_RUNNING: notes")
        if name == "ghost":
            raise xmlrpc.client.Fault(_BAD_NAME_FAULT, "BAD_NAME: ghost")
        return True

    with fake_supervisord(stopProcess=stop_process) as sock:
        rpc.stop_program("budget", wait=False, socket_path=sock)
        # A program that is not running is already what a stop asks for.
        rpc.stop_program("notes", wait=True, socket_path=sock)
        with pytest.raises(SupervisorFaultError) as refused:
            rpc.stop_program("ghost", wait=False, socket_path=sock)
        with pytest.raises(SupervisorUnreachableError):
            rpc.stop_program(
                "budget", wait=False, socket_path=sock.with_name("missing.sock")
            )
    assert asked == [("budget", False), ("notes", True), ("ghost", False)]
    assert refused.value.method is SupervisorMethod.STOP_PROCESS
    assert refused.value.fault_code == _BAD_NAME_FAULT
    assert refused.value.fault_string == "BAD_NAME: ghost"


def test_a_start_tolerates_a_program_already_started_and_reports_any_other_fault() -> (
    None
):
    def start_process(name: object, wait: object) -> bool:
        if name == "chat":
            raise xmlrpc.client.Fault(rpc.ALREADY_STARTED_FAULT, "ALREADY_STARTED")
        if name == "budget":
            raise xmlrpc.client.Fault(_SPAWN_ERROR_FAULT, "SPAWN_ERROR: budget")
        return True

    with fake_supervisord(startProcess=start_process) as sock:
        rpc.start_program("notes", wait=False, socket_path=sock)
        rpc.start_program("chat", wait=False, socket_path=sock)
        with pytest.raises(SupervisorFaultError, match="SPAWN_ERROR") as refused:
            rpc.start_program("budget", wait=False, socket_path=sock)
    assert refused.value.method is SupervisorMethod.START_PROCESS


class _RecordingSupervisord:
    """The three methods a restart calls, recording each call and raising the faults it is given."""

    def __init__(self, statename: str) -> None:
        self.statename = statename
        self.info_fault: int | None = None
        self.stop_fault: int | None = None
        self.start_fault: int | None = None
        self.calls: list[tuple[str, object]] = []

    def get_process_info(self, name: str) -> dict[str, object]:
        if self.info_fault is not None:
            raise xmlrpc.client.Fault(self.info_fault, f"fault: {name}")
        return {"name": name, "statename": self.statename}

    def stop_process(self, name: str, wait: bool) -> bool:
        self.calls.append(("stop", wait))
        if self.stop_fault is not None:
            raise xmlrpc.client.Fault(self.stop_fault, "fault")
        return True

    def start_process(self, name: str, wait: bool) -> bool:
        self.calls.append(("start", wait))
        if self.start_fault is not None:
            raise xmlrpc.client.Fault(self.start_fault, "fault")
        return True


def _restart(supervisord: _RecordingSupervisord) -> None:
    with fake_supervisord(
        getProcessInfo=supervisord.get_process_info,
        stopProcess=supervisord.stop_process,
        startProcess=supervisord.start_process,
    ) as sock:
        rpc.restart_program("app", sock)


def test_a_restart_stops_only_a_program_supervisord_counts_as_running() -> None:
    for statename in ("RUNNING", "STARTING", "BACKOFF"):
        running = _RecordingSupervisord(statename)
        _restart(running)
        # The stop waits for the program to exit, so the start is not refused; the start does not wait.
        assert running.calls == [("stop", True), ("start", False)], statename
    for statename in ("STOPPED", "EXITED", "FATAL", "UNKNOWN"):
        down = _RecordingSupervisord(statename)
        _restart(down)
        assert down.calls == [("start", False)], statename


def test_a_restart_tolerates_the_races_with_the_program_exiting_and_autorestart() -> (
    None
):
    exited_before_the_stop = _RecordingSupervisord("RUNNING")
    exited_before_the_stop.stop_fault = rpc.NOT_RUNNING_FAULT
    _restart(exited_before_the_stop)
    autorestart_won_the_start = _RecordingSupervisord("EXITED")
    autorestart_won_the_start.start_fault = rpc.ALREADY_STARTED_FAULT
    _restart(autorestart_won_the_start)

    assert exited_before_the_stop.calls == [("stop", True), ("start", False)]
    assert autorestart_won_the_start.calls == [("start", False)]


def test_a_restart_names_the_call_that_failed_and_goes_no_further() -> None:
    unknown = _RecordingSupervisord("RUNNING")
    unknown.info_fault = _BAD_NAME_FAULT
    with pytest.raises(SupervisorFaultError) as unknown_raised:
        _restart(unknown)
    unstoppable = _RecordingSupervisord("RUNNING")
    unstoppable.stop_fault = rpc.ALREADY_STARTED_FAULT
    with pytest.raises(SupervisorFaultError) as unstoppable_raised:
        _restart(unstoppable)

    assert unknown_raised.value.method is SupervisorMethod.GET_PROCESS_INFO
    assert unknown.calls == []
    assert unstoppable_raised.value.method is SupervisorMethod.STOP_PROCESS
    assert unstoppable.calls == [("stop", True)]
