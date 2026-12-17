#!/usr/bin/env python3
"""SessionStart hook: tell a revived agent it was stopped for memory pressure.

When earlyoom sheds an agent's own main process, the kill hook records it in the
shed ledger; when the user stops an agent to free memory (the workspace memory
command, or a Stop in the System Monitor), ``stopping`` records a ``memory_stop``
there. The agent stays down until the user (or its lead) next messages it,
which restarts the claude process and fires this hook. The hook looks for those
records naming this agent that have not yet been acknowledged, prints a notice
(SessionStart stdout becomes session context), and appends a delivery marker so
the same notice is not injected again.

Self-contained beyond the stdlib-only ``oom_priority`` package (imported via a
``sys.path`` insert), since claude runs SessionStart hooks under a plain
``python3``.
"""

import os
import sys
from pathlib import Path

# import-path: no-venv -- its only import beyond the standard library is the stdlib-only `oom_priority`
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from oom_priority.ledger import (
    NoticedMemoryStop,
    append_notice_delivered,
    pending_memory_stop_notices,
    pending_shed_timestamps,
    read_records,
)


def memory_stop_notice(stops: list[NoticedMemoryStop]) -> str:
    """What the agent is told of the stops the user made to free memory, naming the background commands they
    ended."""
    tasks = [task or "a command with no description" for stop in stops for task in stop.background_tasks]
    ended = (
        " The commands you had running in the background were ended with you, and none of them will report: "
        + "; ".join(tasks)
        + ". Do not start them again unless the user asks: memory may still be short."
        if tasks
        else ""
    )
    return (
        "Note: you were stopped on purpose to free memory in this workspace; the user chose to stop you, so "
        "this was not a crash." + ended + " If you were in the middle of multi-step work, re-check the current "
        "state before continuing rather than assuming your last action completed."
    )


SHED_NOTICE = (
    "Note: you were previously stopped to relieve a memory-pressure "
    "(out-of-memory) situation in this workspace. Any background tasks you "
    "had running -- for example polling loops waiting on another agent or an "
    "external event -- were cancelled and were NOT automatically restarted. "
    "If you were in the middle of multi-step work, re-check the current state "
    "before continuing rather than assuming your last action completed. If you "
    "were running a memory-intensive task, do not simply re-run it as-is -- it "
    "will likely be stopped again; first find a way to do it using less memory "
    "(smaller batches, streaming instead of loading everything at once, "
    "releasing data you no longer need), and only retry if you can."
)


def main() -> None:
    agent_name = os.environ.get("MNGR_AGENT_NAME", "")
    if not agent_name:
        return
    records = read_records()
    stops = pending_memory_stop_notices(records, agent_name)
    sheds = pending_shed_timestamps(records, agent_name)
    notices = [
        *([memory_stop_notice(stops)] if stops else []),
        *([SHED_NOTICE] if sheds else []),
    ]
    if not notices:
        return
    print("\n\n".join(notices))
    append_notice_delivered(
        agent_name, max([*sheds, *(stop.timestamp for stop in stops)])
    )


if __name__ == "__main__":
    main()
