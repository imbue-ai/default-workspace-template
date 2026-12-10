#!/usr/bin/env python3
"""Entry point for :mod:`workspace_update_control.tick_gate`.

Kept as a stub: the workspace's cron runs this path with ``python3`` every minute, ahead of
``update_dispatcher_tick.py``, which it starts unless this exits with the gate's nothing-to-do code. It puts
workspace_update_control's source on sys.path, which only an entry file may do. ``os.path`` rather than
``pathlib``, whose imports would cost this every-minute start more than the rest of it.
"""

import os
import sys

# import-path: no-venv -- cron runs the gate while an update may have broken the venv, and it imports only the stdlib-only workspace_update_control
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
        "libs",
        "workspace_update_control",
        "src",
    ),
)

from workspace_update_control.tick_gate import main

if __name__ == "__main__":
    sys.exit(main())
