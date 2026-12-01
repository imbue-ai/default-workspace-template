"""Ending a process with everything it started: a sign-in program, or the browser a page is shown in."""

import os
import signal
import subprocess

import psutil


def terminate_process_tree(
    process: subprocess.Popen[bytes], grace_seconds: float
) -> None:
    """End a process that leads a process group of its own, its group, and everything it started.

    Playwright starts the browser in a process group of its own, so the process's group alone would leave the
    browser running: every descendant is signalled itself as well. Each gets a SIGTERM and ``grace_seconds`` to close,
    and what is left then is killed.
    """
    try:
        leader = psutil.Process(process.pid)
        processes = [leader, *leader.children(recursive=True)]
    except psutil.NoSuchProcess:
        processes = []
    _signal_group(process.pid, signal.SIGTERM)
    for descendant in processes:
        try:
            descendant.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(processes, timeout=grace_seconds)
    for survivor in alive:
        try:
            survivor.kill()
        except psutil.NoSuchProcess:
            pass
    _signal_group(process.pid, signal.SIGKILL)
    process.wait()


def _signal_group(group_id: int, signal_number: signal.Signals) -> None:
    try:
        os.killpg(group_id, signal_number)
    except ProcessLookupError:
        pass
