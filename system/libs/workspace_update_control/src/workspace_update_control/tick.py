"""The dispatcher's minute as a program: what the workspace's cron runs, from the workspace root, with no venv.

``main`` is the minute itself: the dispatcher's, then the workspace's own arming, after a schedule the workspace
armed for a release channel it has left is cancelled, which the dispatcher would otherwise start. It ends by
writing what its next minute needs for the gate cron's line runs first (``tick_gate``).
``install_cron_line_main`` writes the cron line that runs it, which the workspace's boot does so that the dispatcher
runs in a workspace no client has asked anything of.
"""

import os
import sys
import time
from typing import Final

from workspace_update_control.arming import tick_self_arming
from workspace_update_control.channel import fetch_channel_file
from workspace_update_control.control import (
    cancel_schedule_armed_for_a_channel_left,
    install_cron_entry,
)
from workspace_update_control.dispatcher import (
    PROC_ROOT,
    AgentEnvironment,
    run_tick,
    write_file_if_changed,
    write_log_line,
)
from workspace_update_control.protocol import (
    AGENT_PIDS_DIR,
    LIVE_CRON_DIRECTORY,
    TICK_GATE_STAMP_PATH,
)
from workspace_update_control.tick_gate import (
    is_settled,
    render_stamp,
    snapshot_watched,
)

# The longest the gate holds the tick back, whatever the stamp says, so a minute the stamp's reasoning missed
# comes within the hour.
MAX_GATED_SECONDS: Final[float] = 60 * 60


def main() -> None:
    now = time.time()
    # Only a minute that finishes says what the next one needs: until then the gate runs every minute.
    try:
        os.remove(TICK_GATE_STAMP_PATH)
    except FileNotFoundError:
        pass
    # Before anything is read, so that whatever is written while this minute works reads as changed.
    try:
        watched = snapshot_watched()
    except OSError as exc:
        # Left with no stamp, the gate runs every minute, and this minute's work goes on.
        write_log_line("could not read what the tick gate watches: %s" % exc)
        watched = None
    agent_environment = AgentEnvironment()
    # Before the dispatcher's minute, which starts whatever schedule stands inside its window.
    cancel_schedule_armed_for_a_channel_left(now)
    is_next_minute_needed = run_tick(
        now=now,
        proc_root=PROC_ROOT,
        agent_pids_dir=AGENT_PIDS_DIR,
        agent_environment=agent_environment,
    )
    # The dispatcher's minute may have taken minutes; what a client recorded meanwhile is not in the future.
    arming_due_at = tick_self_arming(
        now=time.time(),
        live_cron_dir=LIVE_CRON_DIRECTORY,
        agent_environment=agent_environment,
        fetch_channel_file=fetch_channel_file,
    )
    if watched is None:
        return
    if is_next_minute_needed or not is_settled(watched, now):
        due_at = now
    else:
        due_at = min(arming_due_at, now + MAX_GATED_SECONDS)
    write_file_if_changed(
        TICK_GATE_STAMP_PATH, render_stamp(now, due_at, watched).encode("utf-8"), None
    )


def install_cron_line(live_cron_dir: str) -> int:
    """Write the dispatcher's cron line for the workspace at the working directory, its durable copy and its copy
    in ``live_cron_dir``; the exit status says whether cron will run it (1 where the workspace has no cron)."""
    return 0 if install_cron_entry(live_cron_dir) else 1


def install_cron_line_main() -> None:
    """``<entry file> <the directory cron reads its drop-ins from>``."""
    sys.exit(install_cron_line(sys.argv[1]))
