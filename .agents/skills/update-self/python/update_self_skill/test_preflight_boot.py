"""The shell's pre-flight boot against the real entry point, which ``update_self_test.py`` replaces with a fake."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from update_self_skill import update_probes
from update_self_skill.update_runtime import HttpClient, Spawner

_WORKSPACE_ROOT = Path(__file__).resolve().parents[5]


def _read_tree_status() -> str:
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=_WORKSPACE_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_the_shell_preflight_boots_the_real_shell_and_leaves_the_tree_as_it_was() -> (
    None
):
    # An update that fails this boot is refused, so a shell that cannot start the way the
    # pre-flight starts it refuses every update.
    status_before = _read_tree_status()

    failure = update_probes.preflight(
        _WORKSPACE_ROOT, HttpClient(), Spawner(), time.sleep, expend=list
    )

    assert failure is None, failure.output
    assert _read_tree_status() == status_before
