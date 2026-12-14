"""The app's env.d unit runs the datalib skill's install script at boot only in a workspace that uses
datalib and whose Datalib app is not recorded as running the pinned release.

The unit runs for real against a fake workspace: an install script that records its calls, with or
without the installed program file and the record the real script writes.
"""

import os
import re
import subprocess
from pathlib import Path
from typing import Final

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
_UNIT: Final[Path] = Path(__file__).parent / "env.d" / "2100-datalib-pin.sh"
_REAL_INSTALL_SCRIPT: Final[Path] = (
    _REPO_ROOT / ".agents/skills/datalib/scripts/install_datalib.sh"
)
_INSTALL_SCRIPT_PATH: Final[str] = ".agents/skills/datalib/scripts/install_datalib.sh"
_PROGRAM_PATH: Final[str] = "system/supervisord.conf.d/datalib.conf"
_PINNED_VERSION: Final[re.Pattern[str]] = re.compile(
    r'^readonly PINNED_VERSION="(v[0-9.]+)"$', re.MULTILINE
)
_FAKE_PIN: Final[str] = "v9.9.9"
_FAKE_INSTALL_SCRIPT: Final[str] = f"""#!/usr/bin/env bash
readonly PINNED_VERSION="{_FAKE_PIN}"
printf 'ran\\n' >> "$FAKE_INSTALL_LOG"
"""


def _write_workspace(tmp_path: Path, install_script: str) -> Path:
    workspace = tmp_path / "home" / "workspace"
    script = workspace / _INSTALL_SCRIPT_PATH
    script.parent.mkdir(parents=True)
    script.write_text(install_script)
    script.chmod(0o755)
    (workspace / _PROGRAM_PATH).parent.mkdir(parents=True)
    return workspace


def _run(workspace: Path, install_root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_UNIT)],
        env={
            **os.environ,
            "ENV_CONVERGE_WORKSPACE_DIR": str(workspace),
            "DATALIB_INSTALL_ROOT": str(install_root),
            "FAKE_INSTALL_LOG": str(install_root / "install.log"),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _install_runs(install_root: Path) -> int:
    log = install_root / "install.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_a_workspace_that_never_used_datalib_installs_nothing(tmp_path: Path) -> None:
    """The unit runs in every workspace at every boot; without the installed program there is no datalib
    to move, and the download stays for the skill's first use."""
    workspace = _write_workspace(tmp_path, _FAKE_INSTALL_SCRIPT)

    result = _run(workspace, tmp_path / "install")

    assert result.returncode == 0, result.stderr
    assert "not used" in result.stdout
    assert _install_runs(tmp_path / "install") == 0


def test_an_app_recorded_on_the_pinned_release_is_left_alone(tmp_path: Path) -> None:
    workspace = _write_workspace(tmp_path, _FAKE_INSTALL_SCRIPT)
    (workspace / _PROGRAM_PATH).write_text("[program:datalib]\n")
    install_root = tmp_path / "install"
    install_root.mkdir()
    (install_root / "serving").write_text(f"{_FAKE_PIN}\n")

    result = _run(workspace, install_root)

    assert result.returncode == 0, result.stderr
    assert "satisfied" in result.stdout
    assert _install_runs(install_root) == 0


def test_an_app_on_another_or_an_unrecorded_release_is_moved(tmp_path: Path) -> None:
    workspace = _write_workspace(tmp_path, _FAKE_INSTALL_SCRIPT)
    (workspace / _PROGRAM_PATH).write_text("[program:datalib]\n")
    install_root = tmp_path / "install"
    install_root.mkdir()

    result = _run(workspace, install_root)
    assert result.returncode == 0, result.stderr
    assert _install_runs(install_root) == 1

    (install_root / "serving").write_text("v0.1.0\n")
    result = _run(workspace, install_root)
    assert result.returncode == 0, result.stderr
    assert _install_runs(install_root) == 2


def test_the_unit_reads_the_pin_the_real_install_script_declares(tmp_path: Path) -> None:
    """The unit parses the pin out of the script's text; this holds its pattern to the script's spelling."""
    pinned = _PINNED_VERSION.search(_REAL_INSTALL_SCRIPT.read_text())
    assert pinned is not None, f"{_REAL_INSTALL_SCRIPT} declares no PINNED_VERSION"
    workspace = _write_workspace(tmp_path, _REAL_INSTALL_SCRIPT.read_text())
    (workspace / _PROGRAM_PATH).write_text("[program:datalib]\n")
    install_root = tmp_path / "install"
    install_root.mkdir()
    (install_root / "serving").write_text(f"{pinned.group(1)}\n")

    result = _run(workspace, install_root)

    assert result.returncode == 0, result.stderr
    assert f"runs datalib {pinned.group(1)}, satisfied" in result.stdout
