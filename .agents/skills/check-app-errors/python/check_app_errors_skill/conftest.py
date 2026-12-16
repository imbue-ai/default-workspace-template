from collections.abc import Iterator
from pathlib import Path

import pytest
from app_error_scan.testing import build_routines_service, write_workspace_program_files
from supervisord_client.testing import refused_supervisord

from routines.mock_chat_app_test import ScriptedChatApp
from routines.paths import RoutinesPaths
from routines.service import RoutinesService
from routines.testing import make_workspace_paths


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
def routines_chat_app() -> ScriptedChatApp:
    return ScriptedChatApp()


@pytest.fixture
def routines_service(
    routines_paths: RoutinesPaths, routines_chat_app: ScriptedChatApp
) -> RoutinesService:
    return build_routines_service(routines_paths, routines_chat_app)


@pytest.fixture
def refused_supervisor_socket() -> Iterator[Path]:
    with refused_supervisord() as path:
        yield path


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    return write_workspace_program_files(tmp_path / "repo")
