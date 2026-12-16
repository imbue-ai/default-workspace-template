"""Running a harness's CLI to completion in a process group of its own."""

import contextlib
import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from typing import Final

# How long a process group has to exit after SIGTERM before it is sent SIGKILL.
_PROCESS_GROUP_GRACE_SECONDS: Final = 2.0


def _end_process_group(process: subprocess.Popen[str]) -> None:
    """Signal ``process``'s whole group with SIGTERM, then SIGKILL, collecting what it printed."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        # macOS answers EPERM for a group whose members have all exited.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.communicate(timeout=_PROCESS_GROUP_GRACE_SECONDS)


def run_in_own_process_group(
    argv: Sequence[str],
    *,
    # written to stdin, which is then closed; None for a closed stdin from the start
    input_text: str | None,
    env: Mapping[str, str],
    cwd: str | None,
    timeout_seconds: float | None,
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` to completion in its own process group, decoding its output as UTF-8.

    On a timeout, or any other exception while it runs, the whole group is ended, so no
    process it started outlives the call; the timeout raises ``subprocess.TimeoutExpired``.
    """
    with subprocess.Popen(
        list(argv),
        # A service's inherited stdin never closes, and claude -p waits 3s for it.
        stdin=subprocess.DEVNULL if input_text is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=dict(env),
        cwd=cwd,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(input_text, timeout=timeout_seconds)
        except BaseException:
            _end_process_group(process)
            raise
    return subprocess.CompletedProcess(list(argv), process.returncode, stdout, stderr)
