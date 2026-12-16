"""Whether this minute's routines tick has anything to do, decided without starting the routines library.

Cron runs this ahead of ``routines tick`` every minute, with the system ``python3`` and the repo root as its
argument. The tick's Python start costs most of a second of CPU under gVisor, and on most minutes it would do
nothing. This script exits ``NOTHING_TO_DO_EXIT_CODE`` only when it is sure of that; any other exit, a crash
included, runs the tick.

It imports only the standard library, so it starts in a few tens of milliseconds and keeps working while the
workspace's venv is being rebuilt. It does not read the schedules itself: each tick writes ``next-due.json``, the
moment it next has work by the library's own schedule code (``Runner._record_next_due``), and this script skips the
minutes before that moment. It runs the tick anyway when:

- that moment is more than ``NEXT_DUE_CEILING`` ahead, which only a clock set back since the tick can make it;

- something the tick reads is newer than that file: a definition under ``system/routines/`` or
  ``system/apps/*/routines/``, a directory that lists them, a routine's state, or the zone files the schedules'
  local time comes from;
- the housekeeping stamp does not name today's UTC date;
- a pause for the workspace's update is on file, which the tick lifts once its update run is no longer under way.
"""

import datetime
import glob
import json
import logging
import os
import sys
from collections.abc import Sequence

NOTHING_TO_DO_EXIT_CODE = 3
# The runner's own ceiling on how far ahead it records its next work (``routines.runner.NEXT_DUE_CEILING``).
NEXT_DUE_CEILING = datetime.timedelta(minutes=15)
ZONE_PATHS = ("/etc/timezone", "/etc/localtime")

_STATE_DIR = "data/.state/routines"
_NEXT_DUE_FILENAME = "next-due.json"
_UPDATE_PAUSE_FILENAME = "update-pause.json"
_HOUSEKEEPING_FILENAME = "housekeeping.json"
_WATCHED_PATTERNS = (
    "system",
    "system/routines",
    "system/routines/*.toml",
    "system/apps",
    "system/apps/*/routines",
    "system/apps/*/routines/*.toml",
    _STATE_DIR + "/*/state.json",
)


def _read_json(path: str) -> object:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _modified_ns(path: str) -> int:
    """The later of the path's own modification time and its target's, so a moved symlink counts; 0 when absent."""
    times = [0]
    for is_followed in (False, True):
        try:
            times.append(os.stat(path, follow_symlinks=is_followed).st_mtime_ns)
        except FileNotFoundError:
            pass
    return max(times)


def _watched_paths(repo_root: str, zone_paths: Sequence[str]) -> list[str]:
    root = glob.escape(repo_root)
    found = [
        path for pattern in _WATCHED_PATTERNS for path in glob.glob(os.path.join(root, pattern), include_hidden=True)
    ]
    return found + list(zone_paths)


def is_tick_needed(repo_root: str, now: datetime.datetime, zone_paths: Sequence[str] = ZONE_PATHS) -> bool:
    """True unless the last tick's next due moment is still ahead, by no more than the ceiling, nothing it read has
    changed since, today's housekeeping is done and no update pause is on file."""
    state_dir = os.path.join(repo_root, _STATE_DIR)
    if os.path.lexists(os.path.join(state_dir, _UPDATE_PAUSE_FILENAME)):
        return True
    stamp_path = os.path.join(state_dir, _HOUSEKEEPING_FILENAME)
    if not os.path.isfile(stamp_path):
        return True
    stamp = _read_json(stamp_path)
    if not isinstance(stamp, dict) or stamp.get("date") != now.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d"):
        return True

    next_due_path = os.path.join(state_dir, _NEXT_DUE_FILENAME)
    if not os.path.isfile(next_due_path):
        return True
    # Taken before the read: a tick that rewrites the file in between makes the comparison below only stricter.
    written_ns = os.stat(next_due_path).st_mtime_ns
    record = _read_json(next_due_path)
    next_due = record.get("next_due") if isinstance(record, dict) else None
    if not isinstance(next_due, str):
        return True
    moment = datetime.datetime.fromisoformat(next_due)
    if now >= moment or moment - now > NEXT_DUE_CEILING:
        return True
    return any(_modified_ns(path) > written_ns for path in _watched_paths(repo_root, zone_paths))


def main() -> int:
    # A broken file stays broken until someone fixes it, so it gets one line in the minute's log, not a traceback;
    # the tick reports the file in its own terms.
    try:
        is_needed = is_tick_needed(sys.argv[1], datetime.datetime.now(datetime.timezone.utc))
    except (OSError, ValueError, TypeError) as e:
        logging.warning("tick_gate.py: running the tick, a file could not be read (%s)", e)
        return 0
    return 0 if is_needed else NOTHING_TO_DO_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
