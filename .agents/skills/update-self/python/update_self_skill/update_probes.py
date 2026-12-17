"""Liveness and frontend probes: the pre-flight boots of the merged shell and chat app,
the settled verdict over the shell's health and the health of every critical app the
user can open, the served-bundle check, and the view refresh that follows a change.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence, TypeGuard

from update_self_skill.update_banding import ExpendWrapper, as_expendable
from update_self_skill.update_layout import (
    APPS_DIR,
    APPS_REGISTRY_PATH,
    CHAT_DIR,
    CHAT_EXECUTABLE,
    FORWARD_PORT_SCRIPT,
    MANIFEST_FILENAME,
    SUPERVISORD_CONF,
    SUPERVISORD_DROPIN_DIR,
    SYSTEM_INTERFACE_DIR,
    SYSTEM_INTERFACE_EXECUTABLE,
)
from update_self_skill.update_runtime import (
    FetchedPage,
    FrontendProbe,
    HttpClient,
    Runner,
    Spawner,
    find_free_port,
    tail,
)

# The shared post-change refresh motion, repo-relative. It owns *how* a changed
# interface is pushed to whoever is looking; this script only decides *when*.
# own-process: other-tree -- update-self runs the refresh of whichever tree it lands on, an older release's after a rollback
_REFRESH_SCRIPT = "system/scripts/refresh_workspace_view.py"

_REFRESH_TIMEOUT_SECONDS = 120.0

# Header the backend stamps on the app shell: ``false`` on the "not built"
# placeholder, ``true`` on the real app.
FRONTEND_BUILT_HEADER = "x-frontend-built"

# The hashed module script the built index.html loads -- what distinguishes the
# real app shell from the placeholder even on a backend too old for the header.
_ASSET_REFERENCE_PATTERN = re.compile(r"/assets/([A-Za-z0-9._-]+\.js)")

# The probe route the shell and every critical app serve: 200 with a JSON body once
# the app is bound and answering. The body is what tells the app itself from the
# shell's SPA catch-all, which a stale registry row would land the probe on.
HEALTH_PATH = "/api/health"

# The chat program's entry point; a tree without it has no chat program to pre-flight.
CHAT_PROGRAM_ENTRY = f"{CHAT_DIR}/imbue/chat/main.py"

SERVE_PATH = "/"

# Poll budgets. The health and pre-flight budgets are deliberately generous: a
# loaded workspace boots a healthy backend well past the 30s the old reveal
# allowed, and a budget that is too short reads as "your change was bad" over a
# change that was fine -- with the whole release as blast radius and a retry
# that is correctly refused. A budget that is too long costs seconds only on a
# genuinely broken change (the pre-flight also stops early when the boot
# process dies). Tune these down against the per-phase timings the apply
# marker records, not by guesswork.
HEALTH_ATTEMPTS = 240

HEALTH_INTERVAL_SECONDS = 1.0

_PREFLIGHT_ATTEMPTS = 240

# Where the memory guard (earlyoom) records each process it stops: the override and layout of
# ``oom_priority.paths.shed_ledger_path``, with the repo root for its work dir, since update-self
# is standard library only.
_OOM_PRIORITY_RUNTIME_DIR_ENV = "OOM_PRIORITY_RUNTIME_DIR"
_OOM_PRIORITY_RUNTIME_SUBDIR = Path("runtime") / "oom_priority"
_SHED_RECORD_TYPE = "process_shed"
_SHED_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
# The guard's after-kill hook appends its record only once the process is gone, so a boot seen
# exiting can be read before its record lands.
_SHED_RECORD_ATTEMPTS = 5
_SHED_RECORD_INTERVAL_SECONDS = 1.0

_PREFLIGHT_INTERVAL_SECONDS = 1.0

_FRONTEND_PROBE_ATTEMPTS = 5

_FRONTEND_PROBE_INTERVAL_SECONDS = 1.0

_PREFLIGHT_OUTPUT_TAIL_LINES = 40


def wait_healthy(
    http: HttpClient,
    url: str,
    attempts: int,
    interval: float,
    sleeper: Callable[[float], None],
    should_stop: Callable[[], bool] | None = None,
) -> bool:
    """Poll ``url`` until it returns HTTP 200, up to ``attempts`` times."""
    for index in range(attempts):
        if http.get_status(url, timeout=5.0) == 200:
            return True
        if should_stop is not None and should_stop():
            return False
        if index < attempts - 1:
            sleeper(interval)
    return False


def has_chat_program(repo_root: Path) -> bool:
    """Whether the tree runs the chat as its own program, so it can be pre-flighted."""
    return (repo_root / CHAT_PROGRAM_ENTRY).is_file()


def read_critical_apps(repo_root: Path) -> tuple[str, ...]:
    """The name of every critical app the user can open in the tree at ``repo_root``,
    in directory order: the manifests that say ``critical = true`` and not
    ``internal = true``. The shell is internal and has its own probe; an internal
    sidecar such as ``terminal-pty`` is covered by the app that fronts it.

    Read off the tree being applied (the merged tree, or the restored one on
    rollback) rather than the registry: right after the restart the registry
    still holds whatever rows the programs wrote before it, so the manifests are
    what say which apps the tree runs. A tree with no manifests probes nothing
    but the shell.
    """
    return tuple(
        manifest["name"]
        for manifest in _read_app_manifests(repo_root)
        if manifest.get("critical") is True and manifest.get("internal") is not True
    )


def read_critical_programs(repo_root: Path) -> tuple[str, ...]:
    """The supervisord program of every critical manifest in the tree at ``repo_root``,
    the shell's and the internal sidecars' (``terminal-pty``) included, each once in
    directory order: what the settled verdict holds on steady pids after a restart.
    A manifest that names no program is run by the program named after it."""
    programs: list[str] = []
    for manifest in _read_app_manifests(repo_root):
        if manifest.get("critical") is not True:
            continue
        program = manifest.get("program")
        resolved = program if isinstance(program, str) and program else manifest["name"]
        if resolved not in programs:
            programs.append(resolved)
    return tuple(programs)


def read_on_demand_programs(repo_root: Path) -> frozenset[str]:
    """The supervisord programs an app's manifest owns under ``[wiring]``: ones the app's
    own service starts and stops (the Screen's stack), never supervisord at boot."""
    programs: set[str] = set()
    for manifest in _read_app_manifests(repo_root):
        wiring = manifest.get("wiring")
        listed = wiring.get("programs") if isinstance(wiring, dict) else None
        if isinstance(listed, list):
            programs.update(name for name in listed if isinstance(name, str))
    return frozenset(programs)


def _read_app_manifests(repo_root: Path) -> list[dict]:
    """Every app manifest in the tree at ``repo_root`` that parses and names its app,
    in directory order. A manifest that will not parse or names no app is skipped
    with a note: this runs on the rollback path too, where an exception would
    escape the apply's last line of defense."""
    apps_dir = repo_root / APPS_DIR
    if not apps_dir.is_dir():
        return []
    manifests: list[dict] = []
    for directory in sorted(apps_dir.iterdir()):
        manifest_path = directory / MANIFEST_FILENAME
        if not manifest_path.is_file():
            continue
        try:
            manifest = tomllib.loads(manifest_path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            sys.stderr.write(
                f"note: skipping the app at {directory} for the post-restart probes: "
                f"its {MANIFEST_FILENAME} could not be read ({exc}).\n"
            )
            continue
        name = manifest.get("name")
        if not isinstance(name, str) or not name:
            sys.stderr.write(
                f"note: skipping the app at {directory} for the post-restart probes: "
                f"its {MANIFEST_FILENAME} names no app.\n"
            )
            continue
        manifests.append(manifest)
    return manifests


# The supervisord program that runs the live shell, and the client used to ask
# whether a program has settled.
SHELL_PROGRAM = "system_interface"
_SUPERVISORCTL = "supervisorctl"
# How many consecutive healthy answers (one poll interval apart) make a verdict.
# One 200 is a point-in-time probe, not settled state: it reads green in a gap
# between two restarts and red on a change that was never broken. Since this
# verdict is what arms the automatic rollback, both directions are expensive --
# green ships a stack that is still turning over, red reverts a good change.
SETTLED_HEALTHY_PROBES = 3


def parse_supervisor_pid(status_line: str) -> str | None:
    """The pid one ``supervisorctl status`` line reports, or None if it is not RUNNING.

    The line reads ``chat   RUNNING   pid 1234, uptime 0:00:05``. Every other
    state (STARTING, BACKOFF, FATAL, STOPPED) names no settled process, so it
    answers None -- the same answer a supervisorctl that could not be reached
    gets, because neither is evidence the program has settled.
    """
    if "RUNNING" not in status_line:
        return None
    marker = "pid "
    index = status_line.find(marker)
    if index == -1:
        return None
    return status_line[index + len(marker) :].split(",")[0].strip() or None


def read_supervisor_pids(
    repo_root: Path, runner: Runner, programs: Sequence[str]
) -> dict[str, str | None]:
    """Ask supervisord for each program's pid in one call (None where not RUNNING)."""
    result = runner.run(
        [_SUPERVISORCTL, "status", *programs],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    pids: dict[str, str | None] = {program: None for program in programs}
    for line in (getattr(result, "stdout", "") or "").splitlines():
        fields = line.split()
        if fields and fields[0] in pids:
            pids[fields[0]] = parse_supervisor_pid(line)
    return pids


def wait_settled(
    http: HttpClient,
    repo_root: Path,
    runner: Runner,
    sleeper: Callable[[float], None],
    *,
    shell_url: str,
    programs: Sequence[str],
    app_names: Sequence[str],
    require_stable_pid: bool,
    attempts: int = HEALTH_ATTEMPTS,
) -> str | None:
    """Whether the live workspace reaches -- and holds -- a healthy state; None when it does.

    Healthy is the shell's health answering together with every ``app_names``
    entry's health route answering (re-reading the registry each time, as the
    apps re-register). It takes ``SETTLED_HEALTHY_PROBES`` consecutive healthy
    answers rather than one, and, when the caller has just restarted programs,
    supervisord reporting every one of ``programs`` RUNNING on the same pids
    throughout. A pid that turns over mid-run restarts the confirmation instead
    of failing it: the stack is still settling (the services agent is
    supervisord's parent, so a restart turns every program over), which is the
    situation this exists to wait out rather than to judge.

    Returns what the last attempt found when the budget runs out, so the caller
    can say which app or program never settled.
    """
    healthy_streak = 0
    streak_pids: dict[str, str | None] | None = None
    last_finding = "the budget ran out before the first probe"
    for index in range(attempts):
        finding: str | None = None
        if http.get_status(shell_url, timeout=5.0) != 200:
            finding = f"the shell's health at {shell_url} did not answer 200"
        for app_name in app_names:
            if finding is not None:
                break
            url = health_probe_url(repo_root, app_name)
            if url is None:
                finding = _describe_missing_registry_url(repo_root, app_name)
            else:
                page = http.get_page(url, timeout=5.0)
                if not is_health_answer(page):
                    finding = f"the {app_name} app's health at {_describe_health_non_answer(url, page)}"
        pids: dict[str, str | None] | None = None
        if finding is None and require_stable_pid:
            pids = read_supervisor_pids(repo_root, runner, programs)
            not_running = sorted(
                program for program, pid in pids.items() if pid is None
            )
            if not_running:
                finding = (
                    f"supervisord does not report {', '.join(not_running)} RUNNING"
                )
        if finding is None:
            if healthy_streak == 0 or pids != streak_pids:
                healthy_streak = 1
                streak_pids = pids
            else:
                healthy_streak += 1
            if healthy_streak >= SETTLED_HEALTHY_PROBES:
                return None
            last_finding = "the workspace answered healthy but had not yet held it"
        else:
            healthy_streak = 0
            streak_pids = None
            last_finding = finding
        if index < attempts - 1:
            sleeper(HEALTH_INTERVAL_SECONDS)
    return last_finding


def _read_registry_rows(repo_root: Path) -> list:
    """The registry's ``apps`` rows; raises whatever reading or parsing it raised."""
    return tomllib.loads((repo_root / APPS_REGISTRY_PATH).read_text()).get("apps", [])


# A supervisord program or event-listener section header, as the daemon's config and its drop-ins declare them.
_SUPERVISORD_SECTION_PATTERN = re.compile(
    r"^\[(?:program|eventlistener):([^\]]+)\]", re.MULTILINE
)


def read_supervisord_programs(repo_root: Path) -> frozenset[str] | None:
    """Every program and event listener the tree's supervisord table declares, or
    ``None`` for a tree with no readable table at all (nothing can be judged against it)."""
    paths = [
        repo_root / SUPERVISORD_CONF,
        *sorted((repo_root / SUPERVISORD_DROPIN_DIR).glob("*.conf")),
    ]
    names: set[str] = set()
    is_any_read = False
    for path in paths:
        try:
            text = path.read_text()
        except OSError:
            continue
        is_any_read = True
        names.update(
            match.group(1).strip()
            for match in _SUPERVISORD_SECTION_PATTERN.finditer(text)
        )
    return frozenset(names) if is_any_read else None


def prune_registry_rows_of_removed_programs(
    repo_root: Path, runner: Runner
) -> list[str]:
    """Remove every registry row whose supervisord program the tree at ``repo_root`` no
    longer declares, through the registration script's ``--remove``; returns the names
    removed.

    Nothing else retires a row: an app re-registers on every start, but an app the
    release removed never starts again, so its row would offer a dead tile in the
    launcher and a dead origin to the share gateway for the life of the workspace. A
    row with no program (an unsupervised instance owning its own teardown) is never
    touched, and a registry or a supervisord table that cannot be read prunes nothing
    (a registry that is there but unreadable or not TOML is reported, a missing one is
    the tree that never registered an app). A row removed in error costs one restart:
    the program registers itself again.
    """
    try:
        rows = _read_registry_rows(repo_root)
    except FileNotFoundError:
        return []
    except (OSError, tomllib.TOMLDecodeError) as exc:
        sys.stderr.write(
            f"warning: could not read the app registry {APPS_REGISTRY_PATH} ({exc}); "
            "no registry row is pruned.\n"
        )
        return []
    programs = read_supervisord_programs(repo_root)
    if programs is None:
        return []
    removed: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        program = row.get("program")
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(program, str)
            or not program
        ):
            continue
        if program in programs:
            continue
        result = runner.run(
            [sys.executable, FORWARD_PORT_SCRIPT, "--remove", "--name", name],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if getattr(result, "returncode", 0) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            sys.stderr.write(
                f"warning: could not remove the registry row of '{name}', whose program '{program}' the tree "
                f"no longer declares ({stderr or 'forward_port.py --remove failed'}).\n"
            )
            continue
        removed.append(name)
    return removed


def registry_app_url(repo_root: Path, app_name: str) -> str | None:
    """The ``url`` of the registry row named ``app_name``, or ``None`` when the
    registry is missing, unreadable, or has no such row -- all of which read as
    "the app has not registered yet" to a poll, never as a failure (the registry
    is rewritten under the poll as apps register). What a poll that gave up saw
    is :func:`_describe_missing_registry_url`'s to tell."""
    try:
        rows = _read_registry_rows(repo_root)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    for row in rows:
        if (
            isinstance(row, dict)
            and row.get("name") == app_name
            and isinstance(row.get("url"), str)
            and row["url"]
        ):
            return row["url"]
    return None


def health_probe_url(repo_root: Path, app_name: str) -> str | None:
    """Where ``app_name``'s health route is reached right now: under the URL its
    registry row names; ``None`` while the app has no row yet."""
    base = registry_app_url(repo_root, app_name)
    if base is None:
        return None
    return f"{base.rstrip('/')}{HEALTH_PATH}"


def is_health_answer(page: FetchedPage | None) -> TypeGuard[FetchedPage]:
    """Whether a response is the app's health route answering: 200 with a JSON body.

    The body's type is what tells the app from a stale registry row: until the
    restarted app re-registers at the end of its boot, its row can still name
    another server, and the shell's SPA catch-all, for one, answers 200 on any
    path -- as HTML.
    """
    return (
        page is not None and page.status == 200 and "json" in page.content_type.lower()
    )


def _describe_missing_registry_url(repo_root: Path, app_name: str) -> str:
    """Why the registry names no URL for ``app_name``: a registry that does not
    exist or has no row for it means the app never registered, while one that is
    there but will not read or parse is named as such, so the failure points at
    the broken file rather than at a registration that was never the problem."""
    try:
        _read_registry_rows(repo_root)
    except FileNotFoundError:
        pass
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return (
            f"the app registry at {APPS_REGISTRY_PATH} could not be read "
            f"({type(exc).__name__}: {exc})"
        )
    return f"the app registry at {APPS_REGISTRY_PATH} never listed '{app_name}'"


def _describe_health_non_answer(url: str, page: FetchedPage | None) -> str:
    if page is None:
        return f"{url} did not answer"
    if page.status != 200:
        return f"{url} answered HTTP {page.status}"
    return (
        f"{url} answered 200 but as '{page.content_type}' rather than JSON, so it is "
        "not the app's health route (a registry row that still names another server)"
    )


@dataclass(frozen=True)
class MemoryShed:
    """The memory guard's record of stopping a process."""

    at: datetime
    resident_mib: int | None


@dataclass(frozen=True)
class PreflightFailure:
    """Why a pre-flight boot did not come up healthy."""

    # The tail of what the boot wrote, or a line saying it could not be launched; '' when it wrote nothing.
    output: str
    shed: MemoryShed | None = None

    @property
    def cause(self) -> str:
        """A clause naming the cause for the failure's headline, or '' when only the output says it."""
        if self.shed is None:
            return ""
        held = (
            f" (it held {self.shed.resident_mib} MiB)"
            if self.shed.resident_mib is not None
            else ""
        )
        return (
            f": the memory guard stopped it for lack of memory at {self.shed.at:%H:%M:%S} UTC{held}, "
            "so free memory before a retry"
        )


def shed_ledger_path(repo_root: Path) -> Path:
    override = os.environ.get(_OOM_PRIORITY_RUNTIME_DIR_ENV, "")
    runtime_dir = (
        Path(override) if override else repo_root / _OOM_PRIORITY_RUNTIME_SUBDIR
    )
    return runtime_dir / "events" / "shed.jsonl"


def find_memory_shed(ledger_path: Path, pid: int, since: datetime) -> MemoryShed | None:
    """The guard's record of stopping ``pid`` at or after ``since``, or None; a pid it stopped
    earlier belonged to some other process."""
    try:
        lines = ledger_path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            not isinstance(record, dict)
            or record.get("type") != _SHED_RECORD_TYPE
            or record.get("pid") != pid
        ):
            continue
        try:
            at = datetime.strptime(
                str(record.get("timestamp")), _SHED_TIMESTAMP_FORMAT
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if at < since:
            continue
        resident_kib = record.get("vm_rss_kib")
        return MemoryShed(
            at=at,
            resident_mib=resident_kib // 1024
            if isinstance(resident_kib, int)
            else None,
        )
    return None


def _await_memory_shed(
    ledger_path: Path,
    pid: int,
    since: datetime,
    sleeper: Callable[[float], None],
    attempts: int,
) -> MemoryShed | None:
    """:func:`find_memory_shed`, read up to ``attempts`` times until the record appears."""
    for index in range(attempts):
        shed = find_memory_shed(ledger_path, pid, since)
        if shed is not None:
            return shed
        if index < attempts - 1:
            sleeper(_SHED_RECORD_INTERVAL_SECONDS)
    return None


def preflight(
    repo_root: Path,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None],
    expend: ExpendWrapper = as_expendable,
    venv: Path | None = None,
) -> PreflightFailure | None:
    """Boot the merged shell backend on a throwaway port and probe it, without
    touching the live service. Returns ``None`` iff it serves a healthy
    response; otherwise what went wrong -- the tail of what the throwaway boot
    wrote, or, for a boot that could not be spawned at all, a line saying so --
    and whether the memory guard stopped it.

    It boots the entry point the shell's supervisord program execs, from the
    workspace venv or, when the apply synced the merged tree into a fresh target,
    from ``venv``: the venv the services run once the link is switched to it. What
    passes here is the install the restart then runs.

    The boot keeps its state and presence folders in a scratch directory of its own:
    the shell resolves its default ones against its working directory, the app's
    folder here, and writes into them as it starts, which would leave files in the
    tree for the next apply to refuse as uncommitted changes.

    It boots as a preview, the shell's mode for running beside the live one. A shell
    that is not a preview registers itself as it starts: here that would put the
    throwaway port in the live registry, and it reads its manifest from the repo
    root, which this boot does not run from, so the boot would fail."""
    port = find_free_port()
    with tempfile.TemporaryDirectory(prefix="shell-preflight-") as scratch:
        return _preflight_boot(
            argv=[
                _entry_point(repo_root, SYSTEM_INTERFACE_EXECUTABLE, venv),
                "--state-dir",
                str(Path(scratch) / "state"),
                "--presence-dir",
                str(Path(scratch) / "presence"),
                "--preview",
            ],
            cwd=repo_root / SYSTEM_INTERFACE_DIR,
            env_overrides={
                "SYSTEM_INTERFACE_HOST": "127.0.0.1",
                "SYSTEM_INTERFACE_PORT": str(port),
            },
            health_url=f"http://127.0.0.1:{port}{HEALTH_PATH}",
            what="the merged backend",
            http=http,
            spawner=spawner,
            sleeper=sleeper,
            expend=expend,
            shed_ledger=shed_ledger_path(repo_root),
        )


def preflight_chat(
    repo_root: Path,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None],
    expend: ExpendWrapper = as_expendable,
    venv: Path | None = None,
) -> PreflightFailure | None:
    """Boot the merged chat app on a throwaway port in its side-effect-free mode and
    probe it, the way :func:`preflight` boots the shell. The chat is the process that
    imports mngr and the harness plugins, so a missing plugin or dependency in the
    workspace venv it runs from shows up here, before the live restart, rather
    than in the post-restart probe and its rollback. ``--preflight`` keeps the boot
    from reconciling the live account store, starting ``mngr observe``, or registering."""
    port = find_free_port()
    return _preflight_boot(
        argv=[_entry_point(repo_root, CHAT_EXECUTABLE, venv), "--preflight"],
        # The repo root, where supervisord runs the chat from (its paths are relative to it).
        cwd=repo_root,
        env_overrides={"CHAT_HOST": "127.0.0.1", "CHAT_PORT": str(port)},
        # The chat's pre-flight boot answers the same probe route: ``--preflight`` runs no agent
        # manager, and health is the boot having imported mngr and the harness plugins and
        # bound its socket.
        health_url=f"http://127.0.0.1:{port}{HEALTH_PATH}",
        what="the merged chat app",
        http=http,
        spawner=spawner,
        sleeper=sleeper,
        expend=expend,
        shed_ledger=shed_ledger_path(repo_root),
    )


def _entry_point(repo_root: Path, executable: str, venv: Path | None) -> str:
    if venv is None:
        return str(repo_root / executable)
    return str(venv / "bin" / Path(executable).name)


def _preflight_boot(
    argv: list[str],
    cwd: Path,
    env_overrides: dict[str, str],
    health_url: str,
    what: str,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None],
    expend: ExpendWrapper,
    shed_ledger: Path,
) -> PreflightFailure | None:
    """Spawn a throwaway boot, wait for its health route, and always terminate it."""
    env = dict(os.environ)
    env.update(env_overrides)
    # The caller is an agent, so its environment carries MNGR_AGENT_ID, which
    # the chat app reads as its own primary agent's id; a throwaway boot must
    # never act as the calling agent.
    env.pop("MNGR_AGENT_ID", None)
    with tempfile.TemporaryDirectory() as scratch:
        output_path = Path(scratch) / "preflight-boot.log"
        spawned_at = datetime.now(timezone.utc)
        try:
            spawned = spawner.spawn(
                expend(argv),
                cwd=str(cwd),
                env=env,
                output_path=output_path,
            )
        except OSError as exc:
            # Not booting and failing is the same verdict as failing to boot,
            # and reaching this with the console script missing is exactly what
            # a venv sync that half-succeeded leaves behind.
            return PreflightFailure(
                output=f"{what} could not be launched ({type(exc).__name__}: {exc})"
            )
        try:
            if wait_healthy(
                http,
                health_url,
                _PREFLIGHT_ATTEMPTS,
                _PREFLIGHT_INTERVAL_SECONDS,
                sleeper,
                should_stop=spawned.has_exited,
            ):
                return None
            is_exited = spawned.has_exited()
        finally:
            spawned.terminate()
        return PreflightFailure(
            output=tail(spawned.read_output(), _PREFLIGHT_OUTPUT_TAIL_LINES),
            shed=_await_memory_shed(
                shed_ledger,
                spawned.pid,
                spawned_at,
                sleeper,
                attempts=_SHED_RECORD_ATTEMPTS if is_exited else 1,
            ),
        )


def probe_frontend(http: HttpClient, base_url: str) -> FrontendProbe:
    """Ask the live UI whether it is serving a working frontend.

    Asks the two questions a browser would -- is this the real app shell, and
    does its module script actually load as JavaScript -- which together cover
    both the missing-bundle state and the blank screen an unserved ``/assets``
    path produces.
    """
    shell = http.get_page(f"{base_url}{SERVE_PATH}", timeout=10.0)
    if shell is None:
        return FrontendProbe(
            "the live service did not answer a request for the app shell",
            is_answered=False,
        )
    if shell.status != 200:
        return FrontendProbe(
            f"the app shell returned HTTP {shell.status}", is_answered=True
        )
    if shell.headers.get(FRONTEND_BUILT_HEADER) == "false":
        return FrontendProbe(
            "the live service is serving the 'frontend not built' placeholder -- the compiled bundle is missing",
            is_answered=True,
        )
    match = _ASSET_REFERENCE_PATTERN.search(shell.body)
    if match is None:
        return FrontendProbe(
            "the app shell loads no bundled script, so it is not the built app",
            is_answered=True,
        )
    asset_url = f"{base_url}/assets/{match.group(1)}"
    asset = http.get_page(asset_url, timeout=10.0)
    if asset is None:
        return FrontendProbe(
            f"the live service did not answer a request for the bundled script {asset_url}",
            is_answered=False,
        )
    if asset.status != 200:
        return FrontendProbe(
            f"the bundled script {asset_url} returned HTTP {asset.status}",
            is_answered=True,
        )
    if "javascript" not in asset.content_type:
        return FrontendProbe(
            f"the bundled script {asset_url} came back as '{asset.content_type}' rather than JavaScript, "
            "so the browser will refuse it and render a blank page",
            is_answered=True,
        )
    return FrontendProbe(None, is_answered=True)


def _probe_frontend_until_answered(
    http: HttpClient, base_url: str, sleeper: Callable[[float], None]
) -> FrontendProbe:
    """:func:`probe_frontend`, retrying until the service actually answers.

    Only a *non-answer* is retried: a verdict -- the placeholder, a bad status,
    a script served as HTML -- is the service telling us the frontend really is
    broken, and asking again reaches the same conclusion more slowly.
    """
    probe = probe_frontend(http, base_url)
    for _ in range(_FRONTEND_PROBE_ATTEMPTS - 1):
        if probe.is_answered:
            return probe
        sleeper(_FRONTEND_PROBE_INTERVAL_SECONDS)
        probe = probe_frontend(http, base_url)
    return probe


def describe_frontend_failure(
    http: HttpClient, base_url: str, sleeper: Callable[[float], None]
) -> str | None:
    """Return why the live UI is not serving a working frontend, or ``None``."""
    return _probe_frontend_until_answered(http, base_url, sleeper).failure


def refresh_workspace_view(repo_root: Path, runner: Runner) -> None:
    """Ask every open view of this workspace to reload the changed interface.

    Best-effort and never fatal: the change is already on disk and will load on
    the next visit regardless. Runs from the workspace venv, which every caller
    has just brought in line with the tree it refreshes.
    """
    try:
        completed = runner.run(
            ["uv", "run", "--no-sync", str(repo_root / _REFRESH_SCRIPT)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=_REFRESH_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as exc:
        sys.stderr.write(
            f"refresh: could not run {_REFRESH_SCRIPT} ({type(exc).__name__}: {exc}); "
            "an open view may still be showing the previous build until reloaded.\n"
        )
        return
    if completed.stderr:
        sys.stderr.write(completed.stderr)


# The field on the health route (desktop contracts.md section 5) that says whether
# the app's page is the built bundle or the "not built" placeholder.
FRONTEND_BUILT_KEY = "is_frontend_built"


def describe_app_frontend_failure(
    http: HttpClient, repo_root: Path, app_name: str
) -> str | None:
    """Why ``app_name`` serves no built frontend by its own account, or ``None``.

    Asks the app's health route on its registry URL and reads ``is_frontend_built``.
    An app that answers no JSON there, or JSON without the field, has no verdict to
    give and is not failed on it: this is the check that a restored copy of a bundle
    actually restored a page, on top of the health route answering, which it does
    whether or not the bundle is there.
    """
    url = health_probe_url(repo_root, app_name)
    if url is None:
        return None
    page = http.get_page(url, timeout=5.0)
    if not is_health_answer(page):
        return None
    try:
        document = json.loads(page.body)
    except ValueError:
        return None
    if not isinstance(document, dict) or document.get(FRONTEND_BUILT_KEY) is not False:
        return None
    return (
        f"the {app_name} app reports {FRONTEND_BUILT_KEY}: false on its health route, so "
        "it is serving the 'not built' placeholder rather than its page"
    )
