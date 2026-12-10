from pathlib import Path

import pytest

from caretaker.testing import init_caretaker_workspace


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
