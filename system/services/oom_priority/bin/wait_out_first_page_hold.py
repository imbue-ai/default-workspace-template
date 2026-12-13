#!/usr/bin/env python3
"""Wait out the first-page hold of a creation's boot, for a program that does not start through the service launch
wrapper.

Used in front of a program's own command in its ``system/supervisord.conf.d/<name>.conf``, with the program's name
as its one argument, and joined to that command with ``;`` so that the command runs whatever happened here. It
returns at once on any boot but a creation's (``oom_priority.first_page_hold``).
"""

import sys
from pathlib import Path

# import-path: no-venv -- a program line runs it as `python3 <path>`, before the line's own `uv sync`
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from oom_priority import first_page_hold


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: wait_out_first_page_hold.py <program-name>")
    first_page_hold.wait_out_first_page_hold(sys.argv[1])


if __name__ == "__main__":
    main()
