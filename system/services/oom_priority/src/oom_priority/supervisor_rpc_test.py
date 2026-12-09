"""Tests for the supervisord reader: the programs running now, over a fake control socket."""

import configparser
from pathlib import Path

from oom_priority import supervisor_rpc
from oom_priority.testing import fake_supervisord


def test_running_programs_are_read_from_the_supervisor_socket() -> None:
    with fake_supervisord(
        getAllProcessInfo=lambda: [
            {"name": "budget", "statename": "RUNNING", "pid": 40},
            {"name": "notes", "statename": "STOPPED", "pid": 0},
            {"name": "chat", "statename": "RUNNING", "pid": 25},
        ]
    ) as sock:
        assert supervisor_rpc.supervised_pids(sock) == {"budget": 40, "chat": 25}
        # No supervisord to ask: no programs, and no error.
        assert supervisor_rpc.supervised_pids(sock.with_name("missing.sock")) == {}


def test_the_supervisor_socket_is_the_one_the_workspace_configures() -> None:
    conf = configparser.ConfigParser(interpolation=None, strict=False)
    conf.read(Path(__file__).parents[4] / "supervisord.conf")

    assert conf["unix_http_server"]["file"] == str(supervisor_rpc.SUPERVISOR_SOCKET)
