"""Tests for the script a program that starts through no wrapper waits out the first-page hold with.

``env-converge``'s program line joins the script to its own command with ``;``, so a script that fails is
skipped without a trace on every boot. These run it as that line does: by its path, under a python that has
none of the workspace's packages. They also read the line, for the name it passes and for that join.
"""

import subprocess
import sys
from pathlib import Path

from oom_priority.first_page_hold import HOLD_SECONDS
from oom_priority.supervisord_testing import supervisord_commands

_SCRIPT = Path(__file__).parent / "wait_out_first_page_hold.py"
_REPO_ROOT = Path(__file__).resolve().parents[4]
_SUPERVISORD_CONF = _REPO_ROOT / "system" / "supervisord.conf"
# A machine that holds a fresh mark of its own keeps the script for as long as the mark lasts.
_TIMEOUT_SECONDS = HOLD_SECONDS + 30.0


def _run(*script_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-S", "-s", str(_SCRIPT), *script_args],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_SECONDS,
        check=False,
    )


def test_it_returns_for_the_program_whose_line_runs_it() -> None:
    result = _run("env-converge")

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_a_call_that_names_no_program_is_refused_with_its_usage() -> None:
    result = _run()

    assert result.returncode != 0
    assert "usage:" in result.stderr


def test_env_converge_runs_it_first_under_its_own_name_and_goes_on_whatever_it_did() -> (
    None
):
    command = supervisord_commands(_SUPERVISORD_CONF, ("program",))["env-converge"]
    script_from_the_repo_root = _SCRIPT.resolve().relative_to(_REPO_ROOT)

    # Joined with ``;``, not ``&&``: a wait that failed must not keep the program from starting.
    assert command.startswith(
        f'bash -c "python3 {script_from_the_repo_root} env-converge; '
    )
