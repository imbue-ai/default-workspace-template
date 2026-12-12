"""The programs a restart of the services agent leaves stopped, and starting them again.

A restart replaces supervisord, and a new supervisord starts only the programs marked
``autostart=true``. One that does not start at boot but was running (started by hand,
or by a script) would stay stopped with nothing saying so. So the apply records what was
running just before it restarts, and once the workspace has settled starts each such
program again: one the merged tree still declares with ``autostart=false``, that an
app's manifest does not list as started on demand by its own service (the Screen's
stack, which the Screen starts when it is next shown). A boot-time rollback runs before
supervisord does, so it leaves the list in the state dir for the recovery guard instead.
Stdlib-only, like its siblings.
"""

from __future__ import annotations

import configparser
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple, Sequence

from update_self_skill.update_app_pause import START_TIMEOUT_SECONDS
from update_self_skill.update_apply_contract import STATE_DIR_REL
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
# A start supervisorctl answered with an error can still be on its way up: a program whose
# first spawn exits early is in BACKOFF, and supervisord spawns it again.
_RETRYING_STATES = frozenset({"STARTING", "BACKOFF"})

# The values supervisord's own boolean parser reads as false (supervisor.datatypes.boolean).
_FALSE_VALUES = frozenset({"false", "no", "off", "0"})

_STATUS_TIMEOUT_SECONDS = 30.0

# How long a program supervisorctl could not start has to come up while supervisord retries it:
# the retry follows a backoff and stays STARTING for the program's startsecs (30 for a user
# program), so a minute covers that with room for a second spawn.
_RETRY_POLL_SECONDS = 1.0
_RETRY_POLLS = 60

# The programs a boot-time rollback found on the apply's marker. Nothing runs while it rolls
# back, so it leaves them here, and the recovery guard starts them once supervisord is up.
_PROGRAMS_TO_START_AGAIN_FILENAME = "programs-to-start-again.json"


class ProgramRestore(NamedTuple):
    started: tuple[str, ...]
    # One line per program that was running before the restart and could not be started again.
    problems: tuple[str, ...]


def _read_states(
    repo_root: Path, runner: Runner, programs: Sequence[str] = ()
) -> dict[str, str] | None:
    """The state supervisord reports for each of ``programs`` (every program when none is
    named), or None when it gave no status at all (supervisorctl missing, or supervisord
    not answering)."""
    try:
        result = runner.run(
            ["supervisorctl", "status", *programs],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
            timeout=_STATUS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    states: dict[str, str] = {}
    for line in (getattr(result, "stdout", "") or "").splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] in _PROCESS_STATES:
            states[fields[0]] = fields[1]
    return states or None


def read_started_programs(repo_root: Path, runner: Runner) -> tuple[str, ...] | None:
    """Every program supervisord reports RUNNING or STARTING, or None when it gave no
    status at all (supervisorctl missing, or supervisord not answering)."""
    states = _read_states(repo_root, runner)
    if states is None:
        return None
    return tuple(
        sorted(name for name, state in states.items() if state in _STARTED_STATES)
    )


def _wait_out_retries(
    repo_root: Path, runner: Runner, program: str, sleeper: Callable[[float], None]
) -> str | None:
    """The state ``program`` settles in once supervisord stops retrying its start (RUNNING,
    or the state it gave up in), the state it is still retrying in after the polls run out,
    or None when supervisord does not report it."""
    state: str | None = None
    for _ in range(_RETRY_POLLS):
        state = (_read_states(repo_root, runner, [program]) or {}).get(program)
        if state not in _RETRYING_STATES:
            return state
        sleeper(_RETRY_POLL_SECONDS)
    return state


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
    repo_root: Path,
    runner: Runner,
    started_before: Sequence[str],
    sleeper: Callable[[float], None],
) -> ProgramRestore:
    """Start again each program of ``started_before`` the restart left stopped and
    nothing else will start. Never raises: the workspace has already settled healthy,
    and a program that does not come back is reported, not a reason to roll back. A
    start supervisorctl answers with an error counts once supervisord's own retries
    bring the program up."""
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
            continue
        state = _wait_out_retries(repo_root, runner, program, sleeper)
        if state == "RUNNING":
            started.append(program)
            continue
        output = (
            getattr(result, "stdout", "") or getattr(result, "stderr", "") or ""
        ).strip()
        reported = (
            "supervisord does not report it"
            if state is None
            else f"supervisord reports it {state}"
        )
        problems.append(
            f"could not start {program}: {output or 'supervisorctl failed'} ({reported})"
        )
    return ProgramRestore(started=tuple(started), problems=tuple(problems))


def _programs_to_start_again_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / _PROGRAMS_TO_START_AGAIN_FILENAME


def record_programs_to_start_again(repo_root: Path, programs: Sequence[str]) -> None:
    """Leave ``programs`` for the recovery guard to start once supervisord is up.
    Write-then-rename, so the guard never reads a torn list."""
    path = _programs_to_start_again_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".json.tmp")
    scratch.write_text(json.dumps(sorted(programs)))
    scratch.replace(path)


def read_programs_to_start_again(repo_root: Path) -> tuple[str, ...] | None:
    """The programs a boot-time rollback left to start, or None when it left none. A list
    that cannot be read is removed with a note, so the guard does not trip on it forever."""
    path = _programs_to_start_again_path(repo_root)
    try:
        listed = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        sys.stderr.write(
            f"note: could not read {path} ({exc}), so the programs a boot-time rollback "
            "left to start again are not started; removing it\n"
        )
        clear_programs_to_start_again(repo_root)
        return None
    if not isinstance(listed, list):
        sys.stderr.write(f"note: {path} holds no list of programs; removing it\n")
        clear_programs_to_start_again(repo_root)
        return None
    return tuple(str(name) for name in listed)


def clear_programs_to_start_again(repo_root: Path) -> None:
    _programs_to_start_again_path(repo_root).unlink(missing_ok=True)
