from collections.abc import Generator
from pathlib import Path

import pytest

from caretaker.testing import init_caretaker_workspace
from routines.mock_http_server_test import FakeHttpServer
from routines.mock_http_server_test import serving_fake_http_server
from workspace_update_control.testing import StagedUpdateWorkspace
from workspace_update_control.testing import stage_update_workspace


@pytest.fixture
def caretaker_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace holding the Caretaker's routine, as the current directory: the update settings and the
    routines both act on the workspace the process stands in."""
    init_caretaker_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ROUTINES_REPO_ROOT", raising=False)
    monkeypatch.delenv("ROUTINES_ROUTINE_ID", raising=False)
    monkeypatch.delenv("ROUTINES_RUN_DIR", raising=False)
    return tmp_path


@pytest.fixture
def http_server() -> Generator[FakeHttpServer, None, None]:
    """A local server standing in for the workspace shell and the Imbue Studio gateway."""
    with serving_fake_http_server() as server:
        yield server


@pytest.fixture
def staged_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StagedUpdateWorkspace:
    """A workspace an update can run in, as the current directory: the update-self skill, a signed-in account,
    cron, and the chat messenger, with stub tools on PATH."""
    return stage_update_workspace(tmp_path, monkeypatch)
