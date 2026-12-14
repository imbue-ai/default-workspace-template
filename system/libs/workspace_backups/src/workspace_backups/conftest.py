import os
from pathlib import Path

import pytest

from workspace_backups.testing import (
    REAL_RESTIC_ENV,
    RESTIC_WRAPPER_CONTROL_DIR_ENV,
    find_real_restic,
    install_restic_wrapper,
)


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    return root


@pytest.fixture
def restic_wrapper_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``restic`` first on PATH that logs each run and then runs the real one; the directory its log lives in.

    Skips the test where the real restic is not installed.
    """
    real_restic = find_real_restic()
    if real_restic is None:
        pytest.skip(
            "restic binary not on PATH (install via apt-get install restic to enable)"
        )
    control_directory = tmp_path / "restic-control"
    install_restic_wrapper(tmp_path / "bin", control_directory)
    monkeypatch.setenv(REAL_RESTIC_ENV, real_restic)
    monkeypatch.setenv(RESTIC_WRAPPER_CONTROL_DIR_ENV, str(control_directory))
    monkeypatch.setenv(
        "PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"
    )
    return control_directory
