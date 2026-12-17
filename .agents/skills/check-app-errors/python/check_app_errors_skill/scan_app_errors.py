"""Survey the supervised programs, their logs and the routines for errors, in one call.

Four parts, each printed as a section of one report:

1. Services: every supervisord program that is not RUNNING, with its state, exit
   status and how long it has been in that state, asked over supervisord's control
   socket (``/var/run/supervisor.sock``; ``MINDS_SUPERVISOR_SOCKET`` names another).
   A program that never started (``autostart=false``), that was stopped on request,
   or that exited with a status its ``[program:]`` section's ``exitcodes`` allows
   (read from ``system/supervisord.conf.d/``; 0 when it names none), is marked as
   expected and is not a finding.
2. Error lines: every ``/var/log/supervisor/*.log`` scanned for hard errors
   (``Traceback``, ``Exception``, ``ERROR``, ``Error:`` (not ``Errors: 0`` or
   ``Error retrieving``), ``CRITICAL``, ``FATAL`` or ``Fatal`` anywhere, and lower-case
   ``error``, ``fatal`` or ``critical`` as a level or a message's lead: ``error:``,
   ``[error]``, ``level=error``) and soft failures, in any case (``failed``,
   ``refused``, ``timed out``, ``permission denied``, ``falling back``, ``keeping last``,
   ``skipped``, ...; not ``failed``, ``failure``, ``refused``, ``skipped`` or
   ``skipping`` as a zero count such as ``"failed": 0`` or ``failed=0``). Identical
   lines, ignoring a leading timestamp, are one entry with their count, their first and
   last line numbers out of the log's total and when the first was written, showing the
   newest occurrence. A Python traceback is one entry at its header's line, named by the
   exception line that ends it. Each kind is capped per log.
3. Recent tails: the last lines of every log changed in the last day, newest first,
   for the failures no word list catches.
4. Routines: each Failing, Overdue, Broken or Needs-you routine, through the routines
   library (the data ``routines list`` prints), with its health detail, how many of its
   recent runs succeeded, and the end of its last finished run's log (the run in
   flight's when it waits on the user or none has finished); one that has run and never
   succeeded is flagged. So is a command routine still scheduled whose latest finished
   run succeeded while its log reports errors or failures, as most of its recent
   successes did, with those lines.

Usage:

    uv run --no-sync .agents/skills/check-app-errors/python/check_app_errors_skill/scan_app_errors.py [--rotated] [--service <name>]

``--rotated`` also scans the rotated backups (``<name>-stderr.log.1``, ...).
``--service <name>`` narrows the error lines and tails to that program's logs
(``<group>:<name>`` works too); the services and routines are still surveyed whole.
The routines are this checkout's, unless ``ROUTINES_REPO_ROOT`` names another.

Exit codes:
    0  nothing found
    1  findings: a program not RUNNING and not expected to be, an error line, or a
       routine needing attention or succeeding while its log reports failures
    2  usage error
    3  part of the survey could not run (supervisord unreachable, a program file
       unreadable, the log directory or one log unreadable, no log of the program
       asked for, the routines unreadable); it wins over 1, and the report says
       which part and still prints what the other parts found

The survey itself is the ``app_error_scan`` library's (``system/libs/app_error_scan``); this
script prints its report.
"""

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from supervisord_client.rpc import SUPERVISOR_LOG_DIR

# This module sits five directories below the repo root
# (.agents/skills/check-app-errors/python/check_app_errors_skill/).
_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]


def main(
    argv: Sequence[str], environ: Mapping[str, str], log_dir: Path, repo_root: Path
) -> int:
    parser = argparse.ArgumentParser(
        description="Survey the supervised programs, their logs and the routines for errors."
    )
    parser.add_argument(
        "--rotated", action="store_true", help="also scan the rotated .log.N backups"
    )
    parser.add_argument(
        "--service",
        metavar="NAME",
        help="narrow the error lines and tails to this program's logs",
    )
    args = parser.parse_args(argv)
    # The scan's library loads pydantic, which an entry point imports only where it is used.
    from check_app_errors_skill.report import run_scan

    return run_scan(environ, log_dir, repo_root, args.rotated, args.service)


def run() -> int:
    # The log sink is set here, in the process entry point, and never in main(): a test that calls main() would
    # otherwise leave the sink on the stream pytest captures for that test alone and closes after it.
    from imbue.imbue_common.logging import setup_logging

    # At the `routines` command's level, so the library's debug lines stay out of the report.
    setup_logging(level="INFO")
    return main(sys.argv[1:], os.environ, SUPERVISOR_LOG_DIR, _REPO_ROOT)


if __name__ == "__main__":
    sys.exit(run())
