"""Whether this minute's routines tick has anything to do, decided without starting the routines library.

Cron runs this ahead of ``routines tick`` every minute, with the system ``python3`` and the repo root as its
argument. The tick's Python start costs most of a second of CPU under gVisor; on a workspace whose routines are
all off, with no run in flight and the day's housekeeping done, it would do nothing. This script exits
``NOTHING_TO_DO_EXIT_CODE`` only when it is sure of that; any other exit, a crash included, runs the tick.

It imports only the standard library, so it starts in a few tens of milliseconds and keeps working while the
workspace's venv is being rebuilt. It mirrors what the tick reads (``routines.paths``, and ``Runner.tick`` in
``routines.runner``):

- a definition under ``system/routines/`` or ``system/apps/*/routines/`` is on when its state's ``is_enabled``
  says so, or, with no such switch, when its ``enabled`` is not false;
- a defined routine whose state names a ``current_run`` may need closing off (the tick never reaps the run of a
  routine with no definition file);
- the housekeeping stamp names the UTC day the house was last kept;
- a pause for the workspace's update (``update-pause.json``) is on file, which the tick lifts once its update run is
  no longer under way.
"""

import datetime
import glob
import json
import logging
import os
import sys
import tomllib

NOTHING_TO_DO_EXIT_CODE = 3

_DEFINITION_PATTERNS = ("system/routines/*.toml", "system/apps/*/routines/*.toml")
_STATE_DIR = "data/.state/routines"
_UPDATE_PAUSE_FILENAME = "update-pause.json"


def _read_json(path: str) -> object:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _routine_id_of(definition_path: str) -> str:
    return os.path.splitext(os.path.basename(definition_path))[0]


def is_tick_needed(repo_root: str) -> bool:
    """True unless every routine is off, none has a run in flight, no update pause is on file, and today's
    housekeeping is done."""
    state_dir = os.path.join(repo_root, _STATE_DIR)
    if os.path.lexists(os.path.join(state_dir, _UPDATE_PAUSE_FILENAME)):
        return True
    stamp_path = os.path.join(state_dir, "housekeeping.json")
    if not os.path.isfile(stamp_path):
        return True
    stamp = _read_json(stamp_path)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if not isinstance(stamp, dict) or stamp.get("date") != today:
        return True

    definition_paths = [
        definition_path
        for pattern in _DEFINITION_PATTERNS
        for definition_path in glob.glob(os.path.join(glob.escape(repo_root), pattern), include_hidden=True)
    ]
    defined_ids = {_routine_id_of(definition_path) for definition_path in definition_paths}

    states: dict[str, dict[str, object]] = {}
    for state_path in glob.glob(os.path.join(glob.escape(state_dir), "*", "state.json")):
        routine_id = os.path.basename(os.path.dirname(state_path))
        if routine_id not in defined_ids:
            continue
        state = _read_json(state_path)
        if not isinstance(state, dict):
            return True
        if state.get("current_run") is not None:
            return True
        states[routine_id] = state

    for definition_path in definition_paths:
        switch = states.get(_routine_id_of(definition_path), {}).get("is_enabled")
        if switch is not None and switch is not False:
            return True
        if switch is None:
            with open(definition_path, "rb") as handle:
                definition = tomllib.load(handle)
            if definition.get("enabled", True) is not False:
                return True
    return False


def main() -> int:
    # A broken file stays broken until someone fixes it, so it gets one line in the minute's log, not a traceback;
    # the tick reports the file in its own terms.
    try:
        is_needed = is_tick_needed(sys.argv[1])
    except (OSError, ValueError) as e:
        logging.warning("tick_gate.py: running the tick, a file could not be read (%s)", e)
        return 0
    return 0 if is_needed else NOTHING_TO_DO_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
