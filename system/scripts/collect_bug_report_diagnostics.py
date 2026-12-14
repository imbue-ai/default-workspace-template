#!/usr/bin/env python3
"""Entry point for :mod:`workspace_bare_scripts.collect_bug_report_diagnostics`.

Kept as a stub: Imbue Studio's bug report runs this path in templates of every version, and it
puts supervisord_client's source on sys.path, which only an entry file may do.

The system python3 finds workspace_bare_scripts only because this file's directory is first
on sys.path, so run it as ``python3 <path>``, never with -I, -P or PYTHONSAFEPATH set.
"""

import sys
from pathlib import Path

# import-path: no-venv -- beyond the standard library it imports only `workspace_bare_scripts` and, through it, the stdlib-only `supervisord_client`
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "libs" / "supervisord_client" / "src")
)

from workspace_bare_scripts.collect_bug_report_diagnostics import main

if __name__ == "__main__":
    main(sys.argv[1:])
