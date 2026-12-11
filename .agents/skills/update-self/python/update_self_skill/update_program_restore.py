"""The programs a restart of the services agent leaves stopped, and starting them again.

A restart replaces supervisord, and a new supervisord starts only the programs marked
``autostart=true``. One that does not start at boot but was running (started by hand,
or by a script) would stay stopped with nothing saying so. So the apply records what was
running just before it restarts, and once the workspace has settled starts each such
program again: one the merged tree still declares with ``autostart=false``, that an
app's manifest does not list as started on demand by its own service (the Screen's
stack, which the Screen starts when it is next shown). Stdlib-only, like its siblings.
"""

from __future__ import annotations

import configparser
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

from update_self_skill.update_app_pause import START_TIMEOUT_SECONDS
from update_self_skill.update_layout import SUPERVISORD_CONF, SUPERVISORD_DROPIN_DIR
from update_self_skill.update_probes import read_on_demand_programs
from update_self_skill.update_runtime import Runner

# Every state ``supervisorctl status`` prints, and the ones that count as running.
_PROCESS_STATES = frozenset(
    {
        "STOPPED",
        "STARTING",
        "RUNNING",
        "BACKOFF",
        "STOPPING",
        "EXITED",
        "FATAL",
        "UNKNOWN",
    }
)
_STARTED_STATES = frozenset({"RUNNING", "STARTING"})

# The values supervisord's own boolean parser reads as false (supervisor.datatypes.boolean).
_FALSE_VALUES = frozenset({"false", "no", "off", "0"})

_STATUS_TIMEOUT_SECONDS = 30.0


class ProgramRestore(NamedTuple):
    started: tuple[str, ...]
    # One line per program that was running before the restart and could not be started again.
    problems: tuple[str, ...]


def read_started_programs(repo_root: Path, runner: Runner) -> tuple[str, ...] | None:
    """Every program supervisord reports RUNNING or STARTING, or None when it gave no
    status at all (supervisorctl missing, or supervisord not answering)."""
    try:
        result = runner.run(
            ["supervisorctl", "status"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
            timeout=_STATUS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    started: list[str] = []
    is_any_status = False
    for line in (getattr(result, "stdout", "") or "").splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[1] not in _PROCESS_STATES:
            continue
        is_any_status = True
        if fields[1] in _STARTED_STATES:
            started.append(fields[0])
    return tuple(sorted(started)) if is_any_status else None


def read_programs_not_started_at_boot(repo_root: Path) -> frozenset[str]:
    """Every program the tree's supervisord table declares with ``autostart=false``. A
    file that is there but cannot be read or parsed is skipped with a note: this runs on
    the rollback path too."""
    paths = [
        repo_root / SUPERVISORD_CONF,
        *sorted((repo_root / SUPERVISORD_DROPIN_DIR).glob("*.conf")),
    ]
    names: set[str] = set()
    for path in paths:
        parser = configparser.ConfigParser(
            interpolation=None, strict=False, inline_comment_prefixes=(";", "#")
        )
        try:
            with path.open(encoding="utf-8") as conf:
                parser.read_file(conf)
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError, configparser.Error) as exc:
            sys.stderr.write(
                f"note: could not read {path} for the programs that do not start at boot, "
                f"so none of its programs is started again ({exc})\n"
            )
            continue
        for section in parser.sections():
            if not section.startswith("program:"):
                continue
            autostart = parser.get(section, "autostart", fallback="true")
            if autostart.strip().lower() in _FALSE_VALUES:
                names.add(section.removeprefix("program:").strip())
    return frozenset(names)


def restore_stopped_programs(
    repo_root: Path, runner: Runner, started_before: Sequence[str]
) -> ProgramRestore:
    """Start again each program of ``started_before`` the restart left stopped and
    nothing else will start. Never raises: the workspace has already settled healthy,
    and a program that does not come back is reported, not a reason to roll back."""
    restorable = read_programs_not_started_at_boot(repo_root) - read_on_demand_programs(
        repo_root
    )
    # Status names a program in a ``[group:...]`` ``<group>:<program>``; start takes that name too.
    candidates = {
        name for name in started_before if name.rpartition(":")[2] in restorable
    }
    if not candidates:
        return ProgramRestore(started=(), problems=())
    started_now = read_started_programs(repo_root, runner)
    if started_now is None:
        return ProgramRestore(
            started=(),
            problems=tuple(
                f"could not ask supervisord whether {program} came back, so it was not started"
                for program in sorted(candidates)
            ),
        )
    started: list[str] = []
    problems: list[str] = []
    for program in sorted(candidates - set(started_now)):
        try:
            result = runner.run(
                ["supervisorctl", "start", program],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
                timeout=START_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            problems.append(
                f"could not start {program}: it did not answer within {START_TIMEOUT_SECONDS:g}s"
            )
            continue
        except OSError as exc:
            problems.append(f"could not start {program}: {exc}")
            continue
        if getattr(result, "returncode", 0) == 0:
            started.append(program)
        else:
            output = (
                getattr(result, "stdout", "") or getattr(result, "stderr", "") or ""
            ).strip()
            problems.append(
                f"could not start {program}: {output or 'supervisorctl failed'}"
            )
    return ProgramRestore(started=tuple(started), problems=tuple(problems))
