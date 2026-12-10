"""Tests for the datalib skill's install_datalib.sh: how it adds the Datalib app's program to supervisord,
and how it moves a workspace from an older release to the pinned one.

The script runs for real against a release that is already installed (stub binaries and docs, so nothing
is downloaded), a fake supervisorctl that records its calls, a fake verify_app.py that records the
restart it is asked for, and, for the older release, a fake datalib-pipeline whose `status` prints what
a test says.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

_SKILL_DIR = Path(__file__).resolve().parents[2]
_SCRIPT = _SKILL_DIR / "scripts" / "install_datalib.sh"
_REPO_ROOT = _SKILL_DIR.parents[2]
_PROGRAM_SOURCE = _REPO_ROOT / "system/apps/datalib/datalib.conf"
_DOCS = (
    "agent_user.md",
    "user/getting_your_data.md",
    "user/config_examples/all_sources.toml",
)

_OLD_VERSION = "v0.1.0"
_IDLE_STATUS = "idle: no open requests, no steps turned off, nothing owed"
_SYNCING_STATUS = "request r1  by claude  roots slack/ingest\nrunning slack/ingest  since 12:00  invocation i1"
_RESTART_ARGUMENTS = "datalib --restart --path /agent.md --timeout 60"

_FAKE_PIPELINE = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_PIPELINE_LOG"
printf '%b\\n' "$FAKE_STATUS_OUTPUT"
"""

_FAKE_VERIFY_APP = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_VERIFY_APP_LOG"
exit "${FAKE_VERIFY_APP_EXIT:-0}"
"""

_FAKE_SUPERVISORCTL = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_SUPERVISORCTL_LOG"
case "$1" in
    reread) exit "${FAKE_REREAD_EXIT:-0}" ;;
    status)
        printf 'datalib                          %s\\n' "$FAKE_DATALIB_STATE"
        [ "$FAKE_DATALIB_STATE" = RUNNING ] || exit 3
        ;;
esac
"""


def _pinned_version() -> str:
    match = re.search(
        r'^readonly PINNED_VERSION="(v[0-9.]+)"$', _SCRIPT.read_text(), re.MULTILINE
    )
    assert match is not None
    return match.group(1)


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    release = tmp_path / "install" / _pinned_version()
    _executable(release / "datalib-http", "#!/bin/sh\n")
    _executable(release / "datalib-step", "#!/bin/sh\nexit 0\n")
    for doc in _DOCS:
        (release / "docs" / doc).parent.mkdir(parents=True, exist_ok=True)
        (release / "docs" / doc).write_text("stub\n")
    (tmp_path / "conf.d").mkdir()
    _executable(tmp_path / "supervisorctl", _FAKE_SUPERVISORCTL)
    _executable(tmp_path / "verify_app", _FAKE_VERIFY_APP)
    return tmp_path


def _use_older_release(workspace: Path) -> Path:
    """Make the workspace one that has used datalib on an older release: that release installed and
    linked, the program installed and recorded as running it, and a store with a config."""
    old = workspace / "install" / _OLD_VERSION
    _executable(old / "datalib-http", "#!/bin/sh\n")
    _executable(old / "datalib-step", "#!/bin/sh\nexit 0\n")
    _executable(old / "datalib-pipeline", _FAKE_PIPELINE)
    (workspace / "bin").mkdir()
    for binary in old.iterdir():
        (workspace / "bin" / binary.name).symlink_to(binary)
    (workspace / "conf.d" / "datalib.conf").write_text(_PROGRAM_SOURCE.read_text())
    (workspace / "install" / "serving").write_text(f"{_OLD_VERSION}\n")
    (workspace / "data-root").mkdir()
    (workspace / "data-root" / "config.toml").write_text("")
    return old


def _run(
    workspace: Path,
    state: str = "RUNNING",
    reread_exit: int = 0,
    status_output: str = _IDLE_STATUS,
    verify_app_exit: int = 0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_SCRIPT)],
        env={
            **os.environ,
            "DATALIB_INSTALL_ROOT": str(workspace / "install"),
            "DATALIB_BIN_DIR": str(workspace / "bin"),
            "DATALIB_DATA_ROOT": str(workspace / "data-root"),
            "DATALIB_PROGRAM_DIR": str(workspace / "conf.d"),
            "DATALIB_SUPERVISORCTL": str(workspace / "supervisorctl"),
            "DATALIB_VERIFY_APP": str(workspace / "verify_app"),
            "FAKE_SUPERVISORCTL_LOG": str(workspace / "supervisorctl.log"),
            "FAKE_DATALIB_STATE": state,
            "FAKE_REREAD_EXIT": str(reread_exit),
            "FAKE_PIPELINE_LOG": str(workspace / "pipeline.log"),
            "FAKE_STATUS_OUTPUT": status_output,
            "FAKE_VERIFY_APP_LOG": str(workspace / "verify_app.log"),
            "FAKE_VERIFY_APP_EXIT": str(verify_app_exit),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _calls(workspace: Path) -> list[str]:
    return (workspace / "supervisorctl.log").read_text().splitlines()


def _restarts(workspace: Path) -> list[str]:
    log = workspace / "verify_app.log"
    return log.read_text().splitlines() if log.exists() else []


def _linked_release(workspace: Path) -> str:
    return (workspace / "bin" / "datalib-http").resolve().parent.name


def _serving(workspace: Path) -> str | None:
    serving = workspace / "install" / "serving"
    return serving.read_text().strip() if serving.exists() else None


def test_the_program_is_copied_in_and_loaded(workspace: Path) -> None:
    """Also guards the script's repository-root path: a wrong one finds no datalib.conf to copy."""
    result = _run(workspace)

    assert result.returncode == 0, result.stderr
    assert (
        workspace / "conf.d" / "datalib.conf"
    ).read_text() == _PROGRAM_SOURCE.read_text()
    assert _calls(workspace) == ["reread", "update datalib", "status datalib"]
    assert _linked_release(workspace) == _pinned_version()
    assert _serving(workspace) == _pinned_version()
    assert _restarts(workspace) == []


def test_a_stopped_program_is_started(workspace: Path) -> None:
    """`update` leaves a program it already has alone, so one stopped since must be started explicitly."""
    result = _run(workspace, state="STOPPED")

    assert result.returncode == 0, result.stderr
    assert _calls(workspace)[-1] == "start datalib"


def test_a_second_run_keeps_the_installed_copy(workspace: Path) -> None:
    assert _run(workspace).returncode == 0
    installed = workspace / "conf.d" / "datalib.conf"
    first_mtime = installed.stat().st_mtime_ns

    result = _run(workspace)

    assert result.returncode == 0, result.stderr
    assert "added the Datalib app's program" not in result.stdout
    assert installed.stat().st_mtime_ns == first_mtime


def test_a_supervisord_that_cannot_reread_fails_the_install(workspace: Path) -> None:
    result = _run(workspace, reread_exit=2)

    assert result.returncode != 0
    assert _calls(workspace) == ["reread"]


def test_a_pin_bump_relinks_restarts_the_app_and_removes_the_old_release(
    workspace: Path,
) -> None:
    """The app's datalib-http is the old release until it restarts, and a newer datalib upgrades the store
    on its first open, so the restart comes before anything runs the new binaries against the store, and
    the old release goes only once nothing runs it."""
    old = _use_older_release(workspace)

    result = _run(workspace)

    assert result.returncode == 0, result.stderr
    assert _linked_release(workspace) == _pinned_version()
    assert _restarts(workspace) == [_RESTART_ARGUMENTS]
    assert _calls(workspace) == [
        "status datalib",
        "reread",
        "update datalib",
        "status datalib",
    ]
    assert _serving(workspace) == _pinned_version()
    assert not old.exists()
    assert (workspace / "pipeline.log").read_text().splitlines() == [
        f"status {workspace / 'data-root' / 'config.toml'}"
    ]


def test_a_pin_bump_waits_while_a_sync_runs(workspace: Path) -> None:
    """A restart would interrupt the sync, and relinking alone would have the skill's tools and the UI on
    two releases, so nothing moves; the run says so and the next run switches."""
    old = _use_older_release(workspace)

    result = _run(workspace, status_output=_SYNCING_STATUS)

    assert result.returncode == 0, result.stderr
    assert "is syncing" in result.stdout
    assert _linked_release(workspace) == _OLD_VERSION
    assert _restarts(workspace) == []
    assert _calls(workspace) == ["status datalib"]
    assert _serving(workspace) == _OLD_VERSION
    assert old.exists()

    # The sync is over: this run switches.
    result = _run(workspace)

    assert result.returncode == 0, result.stderr
    assert _linked_release(workspace) == _pinned_version()
    assert _restarts(workspace) == [_RESTART_ARGUMENTS]
    assert not old.exists()


def test_a_pin_bump_with_the_app_stopped_starts_it_on_the_new_release(
    workspace: Path,
) -> None:
    """Nothing runs the old release, so there is nothing to wait for or to restart."""
    old = _use_older_release(workspace)

    result = _run(workspace, state="STOPPED")

    assert result.returncode == 0, result.stderr
    assert _linked_release(workspace) == _pinned_version()
    assert _restarts(workspace) == []
    assert _calls(workspace)[-1] == "start datalib"
    assert _serving(workspace) == _pinned_version()
    assert not old.exists()


def test_an_app_whose_release_was_never_recorded_is_restarted_once(
    workspace: Path,
) -> None:
    """A workspace relinked by an earlier install script runs the pinned binaries from the shell while its
    app is still on the release it started on; the first run restarts the app, and the next leaves it."""
    (workspace / "conf.d" / "datalib.conf").write_text(_PROGRAM_SOURCE.read_text())
    assert _run(workspace).returncode == 0
    assert _restarts(workspace) == [_RESTART_ARGUMENTS]

    result = _run(workspace)

    assert result.returncode == 0, result.stderr
    assert _restarts(workspace) == [_RESTART_ARGUMENTS]
    assert _calls(workspace)[-3:] == ["reread", "update datalib", "status datalib"]


def test_a_restart_that_fails_keeps_the_old_release_for_the_next_run(
    workspace: Path,
) -> None:
    """verify_app.py exits non-zero when the program dies on start; the old release and the record of it
    stay, so the failure is visible and the next run tries again."""
    old = _use_older_release(workspace)

    result = _run(workspace, verify_app_exit=1)

    assert result.returncode != 0
    assert _restarts(workspace) == [_RESTART_ARGUMENTS]
    assert _serving(workspace) == _OLD_VERSION
    assert old.exists()
