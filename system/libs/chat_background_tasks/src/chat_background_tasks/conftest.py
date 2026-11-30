import os
import subprocess
import sys
from collections.abc import Callable, Generator
from pathlib import Path

import pytest


@pytest.fixture
def marker_root(tmp_path: Path) -> Path:
    return tmp_path / "background_tasks"


@pytest.fixture
def exited_pid() -> int:
    """The pid of a process that has already exited, which a marker naming it is stale by."""
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


@pytest.fixture
def revoke_access() -> Generator[Callable[[Path], None], None, None]:
    """Take every permission away from a path, so that listing or reading it fails; teardown gives them back."""
    if os.geteuid() == 0:
        pytest.skip("root lists and reads a path whatever its mode")
    modes: dict[Path, int] = {}

    def revoke(path: Path) -> None:
        modes[path] = path.stat().st_mode
        path.chmod(0)

    yield revoke
    for path, mode in modes.items():
        path.chmod(mode)
