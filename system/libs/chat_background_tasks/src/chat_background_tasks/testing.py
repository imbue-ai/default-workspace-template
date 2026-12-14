"""Shared helpers for the tests of the background-task markers and of their readers and writers."""

import os
import select
import signal
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from typing import NamedTuple

from chat_background_tasks.markers import BackgroundTask, TaskSource

# The runner hands its command the pipe's write end and closes its own, so the pipe reads EOF only
# once the command has exited, whether or not anything has reaped it yet.
_STAND_IN_RUNNER_CODE = """
import os, signal, subprocess, sys
command_end = int(sys.argv[1])
subprocess.Popen(["sleep", "36284"], pass_fds=(command_end,), stdin=subprocess.DEVNULL)
os.write(command_end, b"started")
os.close(command_end)
signal.pause()
"""

_STAND_IN_START_SECONDS = 10.0


def runner_task(
    task_id: str, started_at: str, pid: int | None = None
) -> BackgroundTask:
    """A ``run_in_background`` task, kept live by this test process unless ``pid`` names another."""
    return BackgroundTask(
        source=TaskSource.RUN_IN_BACKGROUND,
        id=task_id,
        description=f"Task {task_id}",
        started_at=started_at,
        pid=os.getpid() if pid is None else pid,
    )


class StandInRunner(NamedTuple):
    """A live stand-in for ``run_in_background.py``'s runner, and a way to see its command end."""

    process: subprocess.Popen[bytes]
    command_pipe: int

    def has_command_exited(self, timeout_seconds: float) -> bool:
        """Whether the runner's command exits within the timeout."""
        readable, _, _ = select.select([self.command_pipe], [], [], timeout_seconds)
        return bool(readable) and os.read(self.command_pipe, 1) == b""


@contextmanager
def stand_in_runner() -> Generator[StandInRunner, None, None]:
    """A process shaped as ``run_in_background.py`` starts its runner: the leader of a session of
    its own, whose command, a sleep, is a plain child in its process group. Whatever of the two is
    still running when the block ends is killed."""
    read_end, write_end = os.pipe()
    process = subprocess.Popen(
        [sys.executable, "-c", _STAND_IN_RUNNER_CODE, str(write_end)],
        pass_fds=(write_end,),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    os.close(write_end)
    try:
        readable, _, _ = select.select([read_end], [], [], _STAND_IN_START_SECONDS)
        assert readable and os.read(read_end, 7) == b"started", (
            "the stand-in runner never started its command"
        )
        yield StandInRunner(process=process, command_pipe=read_end)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        # macOS answers EPERM, not ESRCH, for a group whose members have all exited but not been reaped.
        except (ProcessLookupError, PermissionError):
            pass
        process.wait()
        os.close(read_end)
