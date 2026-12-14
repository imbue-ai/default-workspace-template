import xmlrpc.client

import pytest

from screen.errors import SupervisorError
from screen.interfaces import ProgramState
from screen.primitives import SESSION_PROGRAM
from screen.primitives import XORG_PROGRAM
from screen.supervisor import SupervisordSocketClient
from screen.supervisor import group_member
from supervisord_client.rpc import ALREADY_STARTED_FAULT
from supervisord_client.rpc import NOT_RUNNING_FAULT
from supervisord_client.testing import fake_supervisord
from supervisord_client.testing import refused_supervisord

_SPAWN_ERROR_FAULT = 50


def test_starts_and_stops_wait_and_tolerate_a_program_already_in_that_state() -> None:
    asked: list[tuple[str, str, bool]] = []

    def start_process(name: str, wait: bool) -> bool:
        asked.append(("start", name, wait))
        if name == group_member(XORG_PROGRAM):
            raise xmlrpc.client.Fault(ALREADY_STARTED_FAULT, "ALREADY_STARTED")
        raise xmlrpc.client.Fault(_SPAWN_ERROR_FAULT, "SPAWN_ERROR: screen-session")

    def stop_process(name: str, wait: bool) -> bool:
        asked.append(("stop", name, wait))
        raise xmlrpc.client.Fault(NOT_RUNNING_FAULT, "NOT_RUNNING")

    with fake_supervisord(startProcess=start_process, stopProcess=stop_process) as sock:
        client = SupervisordSocketClient(socket_path=sock)
        client.start_program(XORG_PROGRAM)
        client.stop_program(XORG_PROGRAM)
        with pytest.raises(SupervisorError, match="could not start .*SPAWN_ERROR"):
            client.start_program(SESSION_PROGRAM)

    assert asked == [
        ("start", group_member(XORG_PROGRAM), True),
        ("stop", group_member(XORG_PROGRAM), True),
        ("start", group_member(SESSION_PROGRAM), True),
    ]


def test_a_programs_state_and_pid_come_from_supervisord_and_are_unknown_when_it_cannot_be_asked() -> None:
    infos = {
        group_member(XORG_PROGRAM): {"statename": "RUNNING", "pid": 412},
        group_member(SESSION_PROGRAM): {"statename": "EXITED", "pid": 0},
    }
    with fake_supervisord(getProcessInfo=lambda name: infos[name]) as sock:
        client = SupervisordSocketClient(socket_path=sock)
        assert client.program_state(XORG_PROGRAM) is ProgramState.RUNNING
        assert client.program_pid(XORG_PROGRAM) == 412
        assert client.program_state(SESSION_PROGRAM) is ProgramState.EXITED
        assert client.program_pid(SESSION_PROGRAM) is None
    with refused_supervisord() as refused:
        unreachable = SupervisordSocketClient(socket_path=refused)
        assert unreachable.program_state(XORG_PROGRAM) is ProgramState.UNKNOWN
        assert unreachable.program_pid(XORG_PROGRAM) is None
