"""The supervisord client against a stand-in for supervisord's control socket."""

import configparser
import socketserver
import tempfile
import threading
import xmlrpc.client
from collections.abc import Callable
from pathlib import Path

import pytest

from supervisord_client import rpc
from supervisord_client.data_types import ProgramsUpdate, SupervisorMethod
from supervisord_client.errors import SupervisorFaultError, SupervisorUnreachableError
from supervisord_client.testing import fake_supervisord, refused_supervisord

_BAD_NAME_FAULT = 10
_SPAWN_ERROR_FAULT = 50
_SUCCESS = 80
_CANT_REREAD_FAULT = 92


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


class _HtmlAnswer(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.rfile.read1(65536)
        body = b"<html><body>not supervisord"
        self.wfile.write(
            b"HTTP/1.0 200 OK\r\nContent-Type: text/xml\r\nContent-Length: %d\r\n\r\n%s"
            % (len(body), body)
        )


def test_an_answer_that_is_not_xml_rpc_counts_as_unreachable() -> None:
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        sock = Path(short_dir) / "s.sock"
        server = socketserver.UnixStreamServer(str(sock), _HtmlAnswer)
        serving = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        serving.start()
        try:
            with pytest.raises(SupervisorUnreachableError):
                rpc.all_process_info(sock)
        finally:
            server.shutdown()
            serving.join(timeout=5)
            server.server_close()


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


def _restart(supervisord: _RecordingSupervisord, wait_for_start: bool = False) -> None:
    with fake_supervisord(
        getProcessInfo=supervisord.get_process_info,
        stopProcess=supervisord.stop_process,
        startProcess=supervisord.start_process,
    ) as sock:
        rpc.restart_program("app", wait_for_start=wait_for_start, socket_path=sock)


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


def test_a_restart_that_waits_for_the_start_reports_a_program_that_dies_on_start() -> (
    None
):
    dies = _RecordingSupervisord("RUNNING")
    dies.start_fault = _SPAWN_ERROR_FAULT
    with pytest.raises(SupervisorFaultError) as raised:
        _restart(dies, wait_for_start=True)

    assert dies.calls == [("stop", True), ("start", True)]
    assert raised.value.method is SupervisorMethod.START_PROCESS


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


class _ReloadingSupervisord:
    """supervisord's side of an update: the groups its reread finds, and every group call in order."""

    def __init__(
        self,
        added: list[str],
        changed: list[str],
        removed: list[str],
        unstoppable: frozenset[str] = frozenset(),
    ) -> None:
        self.diff = [[added, changed, removed]]
        self.unstoppable = unstoppable
        self.calls: list[tuple[str, str]] = []

    def reload_config(self) -> list[list[list[str]]]:
        return self.diff

    def stop_process_group(self, name: str) -> list[dict[str, object]]:
        self.calls.append(("stop", name))
        status = rpc.FAILED_FAULT if name in self.unstoppable else _SUCCESS
        return [{"name": name, "group": name, "status": status, "description": ""}]

    def remove_process_group(self, name: str) -> bool:
        self.calls.append(("remove", name))
        return True

    def add_process_group(self, name: str) -> bool:
        self.calls.append(("add", name))
        return True

    def methods(self) -> dict[str, Callable[..., object]]:
        return {
            "reloadConfig": self.reload_config,
            "stopProcessGroup": self.stop_process_group,
            "removeProcessGroup": self.remove_process_group,
            "addProcessGroup": self.add_process_group,
        }


def test_an_update_drops_gone_groups_replaces_changed_ones_and_adds_new_ones() -> None:
    supervisord = _ReloadingSupervisord(
        added=["notes"],
        changed=["chat"],
        removed=["old", "stuck"],
        unstoppable=frozenset({"stuck"}),
    )
    with fake_supervisord(**supervisord.methods()) as sock:
        update = rpc.update_programs(sock)

    assert update == ProgramsUpdate(
        added=("notes",), changed=("chat",), removed=("old",), not_removed=("stuck",)
    )
    # A group whose stop failed is left in place, as supervisorctl's update leaves it.
    assert supervisord.calls == [
        ("stop", "old"),
        ("remove", "old"),
        ("stop", "stuck"),
        ("stop", "chat"),
        ("remove", "chat"),
        ("add", "chat"),
        ("add", "notes"),
    ]


def test_an_update_reports_a_config_supervisord_cannot_reread_and_an_answer_it_cannot_read() -> (
    None
):
    def cannot_reread() -> object:
        raise xmlrpc.client.Fault(_CANT_REREAD_FAULT, "CANT_REREAD: bad section")

    with fake_supervisord(reloadConfig=cannot_reread) as sock:
        with pytest.raises(SupervisorFaultError, match="CANT_REREAD") as refused:
            rpc.update_programs(sock)
    with fake_supervisord(reloadConfig=lambda: [["notes"]]) as sock:
        with pytest.raises(SupervisorUnreachableError, match="added, changed, removed"):
            rpc.update_programs(sock)

    assert refused.value.method is SupervisorMethod.RELOAD_CONFIG


def test_a_programs_stderr_tail_is_read_and_an_unknown_program_or_a_bad_answer_raises() -> (
    None
):
    logs = {"files": "starting\nTraceback: boom\n"}

    def tail(name: str, offset: int, length: int) -> list[object]:
        if name not in logs:
            raise xmlrpc.client.Fault(_BAD_NAME_FAULT, f"BAD_NAME: {name}")
        assert offset == 0
        return [logs[name][-length:], len(logs[name]), False]

    with fake_supervisord(tailProcessStderrLog=tail) as sock:
        assert rpc.tail_stderr_log("files", 10, sock) == logs["files"][-10:]
        with pytest.raises(SupervisorFaultError) as unknown:
            rpc.tail_stderr_log("absent", 10, sock)
    assert unknown.value.method is SupervisorMethod.TAIL_PROCESS_STDERR_LOG
    with fake_supervisord(
        tailProcessStderrLog=lambda name, offset, length: "not a list"
    ) as sock:
        with pytest.raises(
            SupervisorUnreachableError,
            match="where \\[text, offset, overflow\\] was expected",
        ):
            rpc.tail_stderr_log("files", 10, sock)
