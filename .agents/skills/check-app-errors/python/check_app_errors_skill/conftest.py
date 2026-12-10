import socket
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from routines.mock_chat_app_test import ScriptedChatApp
from routines.mock_clock_test import FakeClock
from routines.mock_notifier_test import RecordingNotifier
from routines.mock_repository_test import RecordingRepository
from routines.paths import RoutinesPaths
from routines.service import RoutinesService
from routines.state import FileStateStore
from routines.testing import (
    TEST_NOW,
    TEST_ZONE,
    build_test_service,
    make_workspace_paths,
)


@pytest.fixture
def log_dir(tmp_path: Path) -> Path:
    """Stands in for /var/log/supervisor."""
    directory = tmp_path / "supervisor-logs"
    directory.mkdir()
    return directory


@pytest.fixture
def routines_paths(tmp_path: Path) -> RoutinesPaths:
    return make_workspace_paths(tmp_path / "workspace")


@pytest.fixture
def routines_service(routines_paths: RoutinesPaths) -> RoutinesService:
    """The service over the workspace's real definition, state and ledger files, which runs routines' commands
    for real, at a fixed time."""
    return build_test_service(
        routines_paths,
        RecordingRepository(repo_root=routines_paths.repo_root),
        FileStateStore(paths=routines_paths),
        FakeClock(current=TEST_NOW, zone=TEST_ZONE),
        ScriptedChatApp(),
        RecordingNotifier(),
    )


@pytest.fixture
def refused_supervisor_socket() -> Iterator[Path]:
    """A control socket's path where a socket file exists and nothing listens, as after supervisord died."""
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        path = Path(short_dir) / "s.sock"
        bound = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bound.bind(str(path))
        bound.close()
        yield path


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    """A repo root whose supervisord program files name a one-shot that may exit 0 or 3, a program supervisord
    never starts on its own, and a daemon."""
    conf_dir = tmp_path / "repo" / "system" / "supervisord.conf.d"
    conf_dir.mkdir(parents=True)
    (conf_dir / "env-converge.conf").write_text(
        "[program:env-converge]\ncommand=env-converge\nautorestart=false\nexitcodes=0,3 ; 3 is converged with packages missing\n"
    )
    (conf_dir / "screen-xorg.conf").write_text(
        "[program:screen-xorg]\ncommand=Xorg\nautostart=false\n"
    )
    (conf_dir / "budget.conf").write_text("[program:budget]\ncommand=budget\n")
    (tmp_path / "repo" / "system" / "routines").mkdir()
    return tmp_path / "repo"
