"""Bootstrap: first-boot setup, then launch supervisord.

`bootstrap` runs once per container boot (from the `bootstrap`
extra_window). It performs first-boot setup -- global git config and creating
the initial chat agent -- and then `exec`s the system supervisord in the
foreground. supervisord (configured by system/supervisord.conf) owns every
background service from then on.

Running supervisord via exec keeps the bootstrap tmux window alive as
supervisord and lets the supervised services inherit this shell's already-
sourced agent environment (MNGR_AGENT_STATE_DIR, MNGR_HOST_DIR, etc.).
CLAUDE_CONFIG_DIR is deliberately absent from that environment: every claude
in the workspace uses claude's own default ~/.claude, so there is nothing to
resolve or export.
"""

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app_registration import forward_port
from loguru import logger
from oom_priority import first_page_hold

from bootstrap.claude_state_migration import (
    LEGACY_ROOT_HOME,
    migrate_legacy_claude_state,
)
from bootstrap.minds_state_migration import migrate_legacy_minds_state

# Path (relative to the repo root, which is bootstrap's cwd) of the supervisord
# config that defines every background service.
SUPERVISORD_CONF = Path("system/supervisord.conf")
# The workspace venv, relative to the repo root like the config above.
WORKSPACE_VENV = Path(".venv")
# Container-local directory for supervisord's own log + the per-service logs. Not
# under data/, so these are never backed up.
SUPERVISOR_LOG_DIR = Path("/var/log/supervisor")

STATE_DIR = Path("data/.state")

# The durable copies of the cron entries a workspace wrote before routines
# existed: what `routines migrate-cron` could not convert stays here, and the
# bootstrap installs it into /etc/cron.d (on the container rootfs, lost when
# the container is recreated) at each boot. Scheduled work is otherwise a
# routine; nothing new is written here but the update dispatcher's own line.
RUNTIME_CRON_DIR = STATE_DIR / "cron.d"
# cron silently ignores drop-ins with dots or other odd characters in their
# names; install only names it will accept and warn about the rest.
_CRON_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

# The workspace's timezone: written by the boot itself from the initial data the
# workspace was handed at create, or by a client's request to the shell, and
# again when the user changes it from Imbue Studio (the user-profile-state spec,
# section 8.4). /etc/localtime lives on the container rootfs and is lost when
# the container is recreated, so each boot re-applies this instead of leaving
# the container on UTC.
USER_TIMEZONE_FILE = STATE_DIR / "user_timezone"

# The in-flight update-apply marker and the script that rolls a stale one
# back (see the update-self skill's apply/recover). The marker persists with
# the container volume, so an apply the previous container run left mid-motion
# is visible here at the next boot.
UPDATE_APPLY_MARKER = STATE_DIR / "update-apply" / "marker.json"
# own-process: other-tier -- an interrupted update is recovered with no venv, which may be what it broke
UPDATE_APPLY_SCRIPT = Path(".agents/skills/update-self/scripts/update_self.py")
# The fixed workspace root every supervised service assumes. Needed in absolute
# form only for the recovery cron line below, which runs with cron's cwd rather
# than this process's.
WORKSPACE_ROOT_DIR = Path("/home/user/workspace")
UPDATE_RECOVER_CRON_NAME = "update-apply-recover"
# The routines tick: the one cron entry that runs every routine the workspace defines (the
# routines library, system/libs/routines). Code-owned like the recovery guard, so it is
# written straight into /etc/cron.d at every boot.
ROUTINES_TICK_CRON_NAME = "routines"
ROUTINES_ENV_WRAPPER = Path("system/libs/routines/with_agent_env.sh")
# Run ahead of the tick, which runs unless the gate exits ROUTINES_TICK_GATE_NOTHING_TO_DO_EXIT_CODE.
# own-process: outlives-caller -- cron runs it every minute, long after the boot that writes its line has exited
ROUTINES_TICK_GATE = Path("system/libs/routines/tick_gate.py")
ROUTINES_TICK_GATE_NOTHING_TO_DO_EXIT_CODE = 3
# A drop-in under /etc/cron.d gets cron's compiled-in /usr/bin:/bin, which misses the image's python3, uv and mngr.
_CRON_PATH_LINE = "PATH=/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# The entry that writes the update dispatcher's cron line (``update-self-dispatch``): its durable
# copy under RUNTIME_CRON_DIR and its live copy. The line is the update library's own
# (system/libs/workspace_update_control), which the shell's update routes write it through too.
# own-process: other-tier -- the boot re-syncs the venv after this process started, and the entry needs none
UPDATE_DISPATCHER_CRON_SCRIPT = Path("system/scripts/install_update_dispatcher_cron.py")
_UPDATE_DISPATCHER_CRON_TIMEOUT_SECONDS = 60.0
# The entry every writer of the app registry goes through; ``--remove --name <app>`` drops a row.
# own-process: other-tier -- the boot re-syncs the venv after this process started, and the entry needs none
APP_REGISTRATION_SCRIPT = Path("system/scripts/forward_port.py")
_APP_REGISTRATION_TIMEOUT_SECONDS = 60.0
# What the owner-exec daemon and the VM exec service kept in a workspace: a registry row each,
# registered with no program, so the update's pruning of rows whose program the tree dropped
# passes them by, and the daemon's rendered configuration.
# CLEANUP: remove these, ``_remove_retired_registrations`` and its call once every workspace has
# booted a release without the owner-exec daemon.
RETIRED_REGISTRY_ROWS = ("owner-exec", "vm-exec")
RETIRED_STATE_FILES = (STATE_DIR / "owner_exec_inner.toml",)
# The port the signed listener of a doorway answers on: a machine's, on the docker bridge, and the
# user's own computer's, on this container's loopback through a tunnel. The doorway's own name for
# it is ``SIGNED_LISTENER_PORT`` (``libs/doorway/src/signed/types.ts`` in the mngr repo).
SIGNED_LISTENER_PORT = 1990
# Directly under /run rather than in /var/lock: the image's /var/lock is a
# symlink to /run/lock, and a container whose /run is a fresh tmpfs has no
# /run/lock, so `flock` there fails and the guard never runs.
_UPDATE_RECOVER_LOCK_PATH = Path("/run") / f"{UPDATE_RECOVER_CRON_NAME}.lock"
# `recover`'s exit code for "the tree is rolled back, but the pre-apply state
# could not be put back" (the script's own emergency code; it has recorded an
# emergency.json beside the marker). Distinct from the exit 1 of a rollback
# that could not even restore the tree, which keeps the marker for a retry.
UPDATE_RECOVER_EXIT_EMERGENCY = 3
# Bound on the boot-time rollback: git restores, plain file copies of the
# pre-apply snapshots (the venv copy is the big one), and -- when the apply had
# reached its provisioner step -- a re-run of setup_system.sh, which does reach
# the network for the pinned toolchain.
_UPDATE_RECOVER_TIMEOUT_SECONDS = 900.0
# Bound on each of the two `mngr` calls that re-engage the DRI agent after a
# boot-time rollback. Nothing downstream depends on the wake, so a wake that
# takes longer than this is one that is already failing.
_DRI_WAKE_TIMEOUT_SECONDS = 120.0

# Its own signal, separate from the chat's. `git add -A` + commit is a once-per-workspace
# operation: running it on a later boot would commit whatever the user had in flight.
MAIN_BRANCH_SIGNAL = STATE_DIR / "workspace_main_branch_initialized"
# The signal this one replaced. A workspace that booted under the old build has THIS and not
# the one above, and the work it gates is destructive to repeat: `git add -A`, a commit of
# whatever is in flight, then `git branch -D main` -- which on a work_dir sitting on any other
# branch force-deletes the user's main and renames their branch over it. So the old signal
# still counts as done. Kept as a bare path rather than a re-exported constant because nothing
# writes it any more; it exists only to be recognised.
_LEGACY_MAIN_BRANCH_SIGNAL = STATE_DIR / "initial_chat_created"
# Tells the system interface this workspace is new, so its onboarding checklist may come up by itself. A
# workspace that already existed never gets it. The directory is system_interface's
# ``DEFAULT_STATE_DIRECTORY``, spelled out rather than imported to keep this first-boot program's
# dependencies minimal.
OFFER_TOUR_SIGNAL = STATE_DIR / "system_interface" / "offer_tour"
# Tells the system interface this workspace began on a build that logs its owner's first arrival, so it may write
# ``owner_arrived``. ``offer_tour`` cannot say that: builds from before that event wrote it too. A workspace that
# already existed never gets it. The name is system_interface's ``LOG_OWNER_ARRIVAL_FILENAME``.
LOG_OWNER_ARRIVAL_SIGNAL = STATE_DIR / "system_interface" / "log_owner_arrival"
# Tells the chat app that this workspace owes its owner a welcome chat (its
# ``first_boot_welcome.OWES_WELCOME_CHAT_RELATIVE_PATH``), which that app opens and then removes this.
OWE_WELCOME_CHAT_SIGNAL = STATE_DIR / "chat" / "owes_welcome_chat"
# The view the first chat is filed in: the starter project the workspace seeds.
# Duplicated from system_interface's ``projects.DEFAULT_PROJECT_ID`` rather than
# imported, to keep this one-shot first-boot program's dependencies minimal (the
# same trade ``FAST_MODE_DECISION_FILE`` makes above).
_STARTER_PROJECT_ID = "project-1"

# Env var names used by the bootstrap's responsibilities.
_AGENT_ID_ENV_VAR = "MNGR_AGENT_ID"
_HOST_DIR_ENV_VAR = "MNGR_HOST_DIR"
_AGENT_STATE_DIR_ENV_VAR = "MNGR_AGENT_STATE_DIR"
_LATCHKEY_GATEWAY_ENV_VAR = "LATCHKEY_GATEWAY"

# Where the bootstrap announces each step it runs, one JSON line per event under
# the standard event envelope, so the desktop that created this workspace can
# show how far the boot has come while it waits for the system interface. The
# source name doubles as the folder name, as the envelope convention requires.
BOOTSTRAP_EVENTS_SOURCE = "bootstrap"
BOOTSTRAP_EVENTS_RELATIVE_PATH = (
    Path("events") / BOOTSTRAP_EVENTS_SOURCE / "events.jsonl"
)
BOOTSTRAP_STEP_STARTED_EVENT = "bootstrap_step_started"
BOOTSTRAP_STEP_COMPLETED_EVENT = "bootstrap_step_completed"
BOOTSTRAP_COMPLETED_EVENT = "bootstrap_completed"

# Global git config applied on every boot: rewrite git@ / ssh:// GitHub
# remotes to https (there are no SSH credentials in the container). Note that
# git applies at most one insteadOf rewrite per URL, so this rewrite's output
# is NOT further rewritten by github-sync's latchkey gateway wiring: only
# remotes stored as https://github.com/ URLs (the shape the github-sync skill
# always configures) route through the gateway.
# core.hooksPath is deliberately NOT set here -- the post-commit auto-push
# hook only becomes active when the github-sync skill wires it up.
_GIT_GLOBAL_CONFIG_ARGVS = (
    (
        "config",
        "--global",
        "--replace-all",
        "url.https://github.com/.insteadOf",
        "git@github.com:",
    ),
    (
        "config",
        "--global",
        "--add",
        "url.https://github.com/.insteadOf",
        "ssh://git@github.com/",
    ),
)


def _read_host_name() -> str | None:
    """Read host_name from $MNGR_HOST_DIR/data.json.

    Same source as system_interface._read_host_name. Returns None if any
    step fails so callers can decide whether to fall back.
    """
    host_dir = os.environ.get(_HOST_DIR_ENV_VAR, "")
    if not host_dir:
        return None
    data_path = Path(host_dir) / "data.json"
    if not data_path.exists():
        return None
    try:
        data = json.loads(data_path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to read {}: {}", data_path, e)
        return None
    name = data.get("host_name")
    if not isinstance(name, str) or not name:
        return None
    return name


def _touch(signal: Path) -> None:
    """Create a signal file (and its parent), marking a once-per-workspace step done."""
    signal.parent.mkdir(parents=True, exist_ok=True)
    signal.touch()


def _ensure_git_identity() -> None:
    """Give the workspace repo a committer identity if it has none. Every boot.

    Only-if-unset, so it costs two `git config` reads and never overwrites the user's own.

    Unconditional rather than gated by a signal, because it is the workspace's ONLY committer
    identity (nothing else in the repo sets `user.email` outside tests and vendored code) and
    `pool_bake` deliberately unsets it on finalize, expecting the adopted workspace's bootstrap
    to supply it again. Without an identity every non-agent commit fails -- the user's own
    terminal, github-sync, any script. Agent tool calls survive only because the bash wrapper
    exports GIT_AUTHOR_*/GIT_COMMITTER_*, which covers claude and codex and nothing else.
    """
    work_dir = os.environ.get("MNGR_AGENT_WORK_DIR", "")
    if not work_dir:
        return

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=work_dir, capture_output=True, text=True, check=False
        )

    if _git("config", "user.email").returncode != 0:
        _git("config", "user.email", "bootstrap@minds.local")
    if _git("config", "user.name").returncode != 0:
        _git("config", "user.name", "minds-bootstrap")


def _is_main_branch_initialized() -> bool:
    return MAIN_BRANCH_SIGNAL.exists() or _LEGACY_MAIN_BRANCH_SIGNAL.exists()


def _offer_tour_on_first_boot() -> None:
    """Mark a workspace booting for the first time as new, for the system interface's onboarding checklist.

    Must run before ``_initialize_workspace_main_branch``, whose signal is what tells a first boot apart.
    """
    if _is_main_branch_initialized():
        return
    _touch(OFFER_TOUR_SIGNAL)


def _log_owner_arrival_on_first_boot() -> None:
    """Mark a workspace booting for the first time as one whose owner's first arrival the system interface logs.

    Must run before ``_initialize_workspace_main_branch``, as the tour's signal must.
    """
    if _is_main_branch_initialized():
        return
    _touch(LOG_OWNER_ARRIVAL_SIGNAL)


def _owe_welcome_chat_on_first_boot() -> None:
    """Mark a workspace booting for the first time as owing its owner a welcome chat, which the chat app opens.

    The workspace opens it for itself, so it does not depend on which client created the workspace, or on any
    client being there. Must run before ``_initialize_workspace_main_branch``, as the tour's signal must.
    """
    if _is_main_branch_initialized():
        return
    _touch(OWE_WELCOME_CHAT_SIGNAL)


def _initialize_workspace_main_branch() -> None:
    """Commit any rsync-staged content and rename the work_dir branch to `main`.

    On first boot the work_dir (the services agent's $MNGR_AGENT_WORK_DIR,
    which the chat agent will share via `--transfer none`) is on whatever
    branch the desktop client's create flow assigned (typically
    `mngr/<host_name>` from agent_creator's `--branch :mngr/{host_name}`),
    with the desktop client's `_rsync_worktree_over_clone` content sitting
    as uncommitted changes on top of the shallow clone's tip.

    We want every new Imbue Studio workspace to start out on a single clean
    `main` branch the user can git-log / push from without having to
    reason about the per-host mngr/* branch. So before the chat agent
    is created, we:
      1. `git add -A` + `git commit` everything currently uncommitted
      2. `git branch -D main` (drop the stale shallow-clone main, if any)
      3. `git checkout -b main` (rename the working tree's branch to main)

    The committer identity is NOT set here -- see `_ensure_git_identity`, which runs on every
    boot. It used to live in this function, which meant it was gated behind the same one-shot
    signal, and `pool_bake` unsets identity on finalize expecting the adopted workspace's
    bootstrap to put it back. Anything that made this function run less often would have left
    an adopted workspace unable to commit at all.

    Each step is best-effort: a failure here should not prevent the
    chat-agent create from running. We log a warning and continue. Hooks
    are skipped with `--no-verify` because the user hasn't seen the
    workspace yet and a misbehaving pre-commit hook on the rsynced
    template shouldn't gate boot.
    """
    if _is_main_branch_initialized():
        logger.debug(
            "Signal file {} present; work_dir is already on main", MAIN_BRANCH_SIGNAL
        )
        return
    work_dir = os.environ.get("MNGR_AGENT_WORK_DIR", "")
    if not work_dir:
        logger.warning(
            "MNGR_AGENT_WORK_DIR is unset; skipping initial commit / main rename"
        )
        return

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )

    _git("add", "-A")
    # --allow-empty so we end up with a commit even when the work_dir is
    # already clean (e.g. on second boot after a re-Create-from-snapshot,
    # though that path isn't wired up today). --no-verify skips any
    # pre-commit hooks the template repo may have configured.
    commit = _git(
        "commit", "--allow-empty", "--no-verify", "-m", "Initial workspace commit"
    )
    if commit.returncode != 0:
        logger.warning(
            "Initial workspace commit failed (rc={}): {}",
            commit.returncode,
            commit.stderr.strip() or commit.stdout.strip(),
        )

    # Drop any local `main` (the shallow clone's tip) so the rename
    # below has somewhere to land. `-D` is force-delete; harmless when
    # `main` doesn't exist.
    _git("branch", "-D", "main")
    # Rename / move the current branch to `main`. -M is force-rename
    # (move-over). On the very first boot the current branch is
    # `mngr/<host_name>`; on subsequent boots we may already be on `main`,
    # in which case `-M main` is a no-op.
    rename = _git("branch", "-M", "main")
    if rename.returncode != 0:
        logger.warning(
            "git branch -M main failed (rc={}): {}",
            rename.returncode,
            rename.stderr.strip() or rename.stdout.strip(),
        )
    else:
        logger.info("work_dir {} is now on branch main", work_dir)
    # Written whichever way the rename went: a failed rename is not worth re-committing the
    # user's working tree over on every subsequent boot.
    _touch(MAIN_BRANCH_SIGNAL)


def _configure_git_global() -> None:
    """Apply the boot-time global git config.

    Rewrites git@ / ssh:// GitHub remotes to https (see
    _GIT_GLOBAL_CONFIG_ARGVS). Best-effort: a failure here should not block
    the supervisord launch.
    """
    for argv in _GIT_GLOBAL_CONFIG_ARGVS:
        result = subprocess.run(
            ["git", *argv], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            logger.warning(
                "git {} failed (rc={}): {}",
                " ".join(argv),
                result.returncode,
                result.stderr.strip(),
            )


def _apply_container_timezone(
    tz_name: str,
    zoneinfo_dir: Path = Path("/usr/share/zoneinfo"),
    localtime_path: Path = Path("/etc/localtime"),
    timezone_path: Path = Path("/etc/timezone"),
) -> bool:
    """Point /etc/localtime and /etc/timezone at the named IANA zone.

    The name is validated by loading it with ``ZoneInfo`` -- the same check the
    Imbue Studio desktop client applies before serving the value -- which by spec
    rejects absolute paths and ``..`` components (so a malicious response
    cannot traverse out of the zoneinfo dir) and proves the zone is real. The
    ``is_file`` check below still matters: ZoneInfo may resolve a zone from
    elsewhere on TZPATH, but the symlink must point into ``zoneinfo_dir``
    specifically. The localtime swap is a temp symlink + os.replace so a
    concurrent reader never sees the file missing. Must run before supervisord
    starts cron: cron reads the timezone once at daemon start. Best-effort:
    returns False with a warning on any failure.
    """
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError, OSError):
        logger.warning("Ignoring invalid timezone name {!r}", tz_name)
        return False
    zone_file = zoneinfo_dir / tz_name
    if not zone_file.is_file():
        logger.warning("Timezone {!r} has no zoneinfo file at {}", tz_name, zone_file)
        return False
    try:
        tmp_link = localtime_path.with_name(localtime_path.name + ".minds-tmp")
        tmp_link.unlink(missing_ok=True)
        tmp_link.symlink_to(zone_file)
        os.replace(tmp_link, localtime_path)
        timezone_path.write_text(tz_name + "\n")
    except OSError as e:
        logger.warning("Failed to apply timezone {!r}: {}", tz_name, e)
        return False
    logger.info("Container timezone set to {}", tz_name)
    return True


def _set_container_timezone(
    timezone_file_path: Path = USER_TIMEZONE_FILE,
    zoneinfo_dir: Path = Path("/usr/share/zoneinfo"),
    localtime_path: Path = Path("/etc/localtime"),
    timezone_path: Path = Path("/etc/timezone"),
) -> None:
    """Apply the user timezone the file under ``data/.state`` names, when there is one.

    The file is written when the workspace is made: by this boot's
    ``_apply_initial_data`` from the document the creator left, or by a client's
    request (the user-profile-state spec, section 8.4); Imbue Studio rewrites it
    when the user changes the workspace's timezone. A workspace created by an
    older client holds whatever the old boot-time fetch last cached there. Best-effort
    throughout: an absent or unreadable file leaves the container on its
    current zone, never raises.
    """
    try:
        timezone_name = timezone_file_path.read_text().strip()
    except FileNotFoundError:
        timezone_name = ""
    except (OSError, UnicodeDecodeError) as e:
        logger.warning(
            "Could not read the user timezone at {}: {}", timezone_file_path, e
        )
        return
    if not timezone_name:
        logger.info("No user timezone on file; container keeps its current zone")
        return
    _apply_container_timezone(
        timezone_name,
        zoneinfo_dir=zoneinfo_dir,
        localtime_path=localtime_path,
        timezone_path=timezone_path,
    )


def _write_update_recovery_cron_entry(target_dir: Path = Path("/etc/cron.d")) -> None:
    """Install the permanent update-apply recovery guard into /etc/cron.d.

    Written here, at every boot, rather than once by ``setup_system.sh``:
    /etc/cron.d lives on the container rootfs, so an entry laid down at
    provision time is gone the moment the container is recreated -- and this
    guard is the only thing that recovers an apply killed hard WITHOUT a
    restart, whose driving agent is also gone. Writing it from the one place
    that already knows where the script lives also keeps the path from being
    spelled out a second time.

    Code-owned, so it goes straight to ``target_dir`` rather than into the
    user-editable ``RUNTIME_CRON_DIR``. It is written before those entries are
    installed, so a deliberate same-named entry there still wins.

    Two details are load-bearing rather than boilerplate. cron does NOT inherit
    the image's PATH; a drop-in gets cron's compiled-in ``/usr/bin:/bin``, and
    when this guard acts it takes ``recover``'s live path, which shells out to
    ``mngr`` and ``uv`` (/root/.local/bin) and ``npm`` (/usr/local/bin) -- a
    FileNotFoundError there is swallowed, so without the PATH line the tree
    would be rolled back and the live workspace silently left broken. And
    ``flock -n`` keeps two ticks off one git index: an acting tick rebuilds
    environments, re-runs the provisioner and waits out health probes,
    routinely longer than the five minutes until the next one, and ``--if-stale``
    reads the dead apply's pid from a marker ``recover`` never restamps, so
    nothing else would stop them overlapping.

    This is also the one cron entry that deliberately does NOT go through
    ``system/libs/routines/with_agent_env.sh`` (which the routines tick
    goes through, and which would supply that PATH and cwd for free). The
    wrapper reconstructs the agent environment by sourcing the host dir's
    ``env`` file and parsing the host dir with ``jq``, and
    exits non-zero when either is missing -- and a workspace left mid-apply is
    exactly where that assumption is least safe. The guard needs no agent
    environment beyond PATH: everything it shells out to resolves from ``$HOME``
    (which is ``/home/user`` for root here, so mngr finds its host dir), so it
    carries its own two lines instead and keeps working when the wrapper would
    not.
    """
    command = (
        f"cd {WORKSPACE_ROOT_DIR} && python3 {UPDATE_APPLY_SCRIPT} recover --if-stale"
    )
    entry = (
        f"{_CRON_PATH_LINE}\n"
        f"*/5 * * * * root flock -n {_UPDATE_RECOVER_LOCK_PATH} "
        f"-c '{command}' "
        f">> {SUPERVISOR_LOG_DIR}/{UPDATE_RECOVER_CRON_NAME}.log 2>&1\n"
    )
    target = target_dir / UPDATE_RECOVER_CRON_NAME
    try:
        target.write_text(entry)
        target.chmod(0o644)
    except OSError as e:
        # Never fatal: this runs on the path to supervisord, and a boot that
        # reaches the services is worth more than the recovery guard.
        logger.warning("Failed to install the update-recovery cron entry: {}", e)
        return
    logger.info("Installed the update-recovery cron entry at {}", target)


def _write_routines_tick_cron_entry(target_dir: Path = Path("/etc/cron.d")) -> None:
    """Install the routines tick into /etc/cron.d, at every boot like the recovery guard.

    One entry for the whole workspace: every minute it runs ``routines tick`` through the
    env wrapper, which restores the services agent's environment cron scrubs and runs from
    the repo root, unless the tick gate says the tick has nothing to do. Any other answer
    from the gate, a failure included, runs the tick. The routines themselves are definition
    files, never cron entries.

    The wrapper reads that environment from files inside mngr's host dir, whose path differs
    between hosts and which cron scrubs like everything else. This boot knows it, so the entry
    states it ahead of the line; without it the wrapper looks in a container's path, and on a
    host that keeps the dir elsewhere every tick would fail.
    """
    host_dir = os.environ.get(_HOST_DIR_ENV_VAR, "")
    gate = f"python3 {WORKSPACE_ROOT_DIR / ROUTINES_TICK_GATE} {WORKSPACE_ROOT_DIR}"
    tick = f"{WORKSPACE_ROOT_DIR / ROUTINES_ENV_WRAPPER} uv run --no-sync routines tick"
    entry = (
        (f"{_HOST_DIR_ENV_VAR}={host_dir}\n" if host_dir else "")
        + f"{_CRON_PATH_LINE}\n"
        + f"* * * * * root {{ {gate}; [ $? -eq {ROUTINES_TICK_GATE_NOTHING_TO_DO_EXIT_CODE} ] || {tick}; }} "
        f">> {SUPERVISOR_LOG_DIR}/{ROUTINES_TICK_CRON_NAME}-tick.log 2>&1\n"
    )
    target = target_dir / ROUTINES_TICK_CRON_NAME
    try:
        target.write_text(entry)
        target.chmod(0o644)
    except OSError as e:
        logger.warning("Failed to install the routines tick cron entry: {}", e)
        return
    logger.info("Installed the routines tick cron entry at {}", target)


def _migrate_cron_entries_to_routines() -> None:
    """Convert the cron entries a workspace wrote before routines existed; a no-op once there are none.

    CLEANUP: remove with ``routines.migrate`` once every workspace has booted a release with routines.
    """
    # own-process: other-tree -- the boot re-syncs the venv after this process started, so an import would load the venv as it was at start
    command = ["uv", "run", "--no-sync", "routines", "migrate-cron"]
    _run_workspace_migration(
        command, "ROUTINES_LOG_LEVEL", "cron-to-routines migration"
    )


def _reset_old_caretaker_switch() -> None:
    """Turn the Caretaker's routine back on where it was switched off while it was the old weekly
    check-up; a no-op after the first time.

    CLEANUP: remove with ``caretaker.old_switch`` once every workspace has booted a release with it.
    """
    # own-process: other-tree -- the boot re-syncs the venv after this process started, so an import would load the venv as it was at start
    command = ["uv", "run", "--no-sync", "caretaker", "reset-old-switch"]
    _run_workspace_migration(command, "CARETAKER_LOG_LEVEL", "Caretaker switch reset")


def _restart_caretaker_clock_at_handover() -> None:
    """Start the Caretaker's clock again on the boot that hands the workspace to whoever created it, since a
    pool host's routines ran while it was baked; a no-op after the first time."""
    # own-process: other-tree -- the boot re-syncs the venv after this process started, so an import would load the venv as it was at start
    command = ["uv", "run", "--no-sync", "caretaker", "handed-over"]
    _run_workspace_migration(command, "CARETAKER_LOG_LEVEL", "Caretaker clock restart")


def _run_workspace_migration(
    command: list[str], log_level_variable: str, description: str
) -> None:
    """Run a workspace command that migrates state, best-effort: the boot must reach supervisord
    either way.

    Callers run it as a subprocess from the root venv rather than importing its library, so a
    workspace whose venv is mid-rebuild still boots; the migration then happens on the next boot.
    """
    try:
        completed = subprocess.run(
            command,
            cwd=WORKSPACE_ROOT_DIR if WORKSPACE_ROOT_DIR.is_dir() else None,
            # The CLI logs to stderr at INFO by default; only its warnings belong in the boot log.
            env={**os.environ, log_level_variable: "WARNING"},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Skipped the {}: {}", description, e)
        return
    if completed.returncode != 0:
        logger.warning(
            "The {} failed: {}",
            description,
            (completed.stderr or completed.stdout).strip(),
        )
        return
    for line in completed.stdout.splitlines():
        logger.info("{}: {}", description, line)
    for line in completed.stderr.splitlines():
        if line.strip():
            logger.warning("{}: {}", description, line)


def _write_update_dispatcher_cron_entry(target_dir: Path = Path("/etc/cron.d")) -> None:
    """Have the update library write its dispatcher's cron line, at every boot.

    The dispatcher's minute is what arms a workspace's own updates and starts a scheduled one. The
    shell's update routes write the line only when a client arms or starts an update, and the boot
    writes it for a workspace no client has asked anything of. It is the same line under the same
    name, written by the same code, so there is one of it either way.

    Best-effort like every entry here: the boot must reach supervisord.
    """
    try:
        completed = subprocess.run(
            ["python3", str(UPDATE_DISPATCHER_CRON_SCRIPT), str(target_dir)],
            capture_output=True,
            text=True,
            timeout=_UPDATE_DISPATCHER_CRON_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Skipped the update dispatcher's cron entry: {}", e)
        return
    if completed.returncode != 0:
        logger.warning(
            "The update dispatcher's cron entry was not installed (exit {}): {}",
            completed.returncode,
            (completed.stderr or completed.stdout).strip(),
        )
        return
    logger.info("Installed the update dispatcher's cron entry into {}", target_dir)


def _install_runtime_cron_entries(target_dir: Path = Path("/etc/cron.d")) -> None:
    """Install data/.state/cron.d/* into /etc/cron.d (mode 0644).

    Best-effort per file: a bad name or an OSError is logged and skipped so
    one broken entry cannot block the rest (or the boot). Runs before
    supervisord starts cron, though cron would also pick the files up on its
    minute-level rescan.
    """
    if not RUNTIME_CRON_DIR.is_dir():
        return
    for entry in sorted(RUNTIME_CRON_DIR.iterdir()):
        if not entry.is_file():
            continue
        if not _CRON_NAME_PATTERN.fullmatch(entry.name):
            logger.warning(
                "Skipping cron entry with a name cron would ignore: {}", entry.name
            )
            continue
        try:
            target = target_dir / entry.name
            target.write_text(entry.read_text())
            target.chmod(0o644)
        except OSError as e:
            logger.warning("Failed to install cron entry {}: {}", entry.name, e)
            continue
        logger.info("Installed cron entry {} into {}", entry.name, target_dir)


def _remove_retired_registrations() -> None:
    """Drop the registry rows and the state files of programs this release does not run.

    Nothing starts those programs, so nothing else would ever take their rows out, and a row keeps
    an origin on the share with nothing behind it. Runs before supervisord starts, so the share
    gateway and the shell first read a registry without them. A name with no row is a no-op for
    the registration entry, which makes this safe at every boot.

    Best-effort like the cron entries: the boot must reach supervisord.
    """
    for name in RETIRED_REGISTRY_ROWS:
        try:
            completed = subprocess.run(
                ["python3", str(APP_REGISTRATION_SCRIPT), "--remove", "--name", name],
                capture_output=True,
                text=True,
                timeout=_APP_REGISTRATION_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            logger.warning("Could not remove the registry row of {}: {}", name, e)
            continue
        if completed.returncode != 0:
            logger.warning(
                "Could not remove the registry row of {} (exit {}): {}",
                name,
                completed.returncode,
                (completed.stderr or completed.stdout).strip(),
            )
    for state_file in RETIRED_STATE_FILES:
        try:
            state_file.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Could not remove {}: {}", state_file, e)


def machine_origin_url(environ: Mapping[str, str]) -> str | None:
    """Where the signed listener of the doorway that serves this workspace answers, or None when the
    environment names no latchkey gateway.

    The listener and the gateway are two ports of the one doorway, so the listener is on the gateway's
    host: the machine's (``host.docker.internal``), or this container's loopback when the user's own
    computer serves the workspace.
    """
    gateway = environ.get(_LATCHKEY_GATEWAY_ENV_VAR, "").strip()
    if not gateway:
        return None
    try:
        host = urlsplit(gateway).hostname
    except ValueError:
        host = None
    if not host:
        # The value is not logged: nothing says a URL that does not parse holds no credential.
        logger.warning(
            "{} names no host, so this workspace gets no machine origin",
            _LATCHKEY_GATEWAY_ENV_VAR,
        )
        return None
    bracketed_host = f"[{host}]" if ":" in host else host
    return f"http://{bracketed_host}:{SIGNED_LISTENER_PORT}"


def _converge_machine_origin_registration() -> None:
    """Write the registry's row for the machine origin when the environment names a latchkey gateway,
    and remove the row when it names none.

    The row is what gives the workspace's owner an origin on the share that reaches the doorway's signed
    listener (the share gateway README, "The machine origin"). Written at every boot, since a workspace
    can come to be served from another place. Runs before supervisord starts, so the share gateway
    first reads a registry that already holds it.

    Best-effort like the retired rows: the boot must reach supervisord.
    """
    url = machine_origin_url(os.environ)
    registry = forward_port.apps_file()
    try:
        if url is None:
            forward_port.remove_machine_origin(registry)
        else:
            forward_port.register_machine_origin(registry, url)
    except (forward_port.RegistryError, OSError, ValueError) as e:
        logger.warning("Could not write the registry row of the machine origin: {}", e)


def _ensure_supervisor_log_dir() -> None:
    """Create supervisord's log directory if missing.

    supervisord and its child programs write into SUPERVISOR_LOG_DIR but do not
    create it, so it must exist before we exec supervisord. Best-effort.
    """
    try:
        SUPERVISOR_LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        logger.warning(
            "Failed to create supervisor log dir {}: {}", SUPERVISOR_LOG_DIR, e
        )


# Bound on the boot-time venv converge. A venv that already matches the
# lockfile no-ops in well under a second; a genuinely drifted one (image bake
# older than the landed branch tip) reinstalls from uv's baked warm cache,
# which stays comfortably inside this bound.
_UV_SYNC_TIMEOUT_SECONDS = 600.0


def _sync_workspace_venv() -> None:
    """Converge the workspace .venv to the lockfile of the tree boot will run.

    The bootstrap window syncs ``--frozen`` before this program starts, but
    against the tree as the container came up. ``_recover_interrupted_update``
    can then roll a half-applied update back, restoring an older ``uv.lock``,
    and supervisord's programs and every agent's one-offs
    (``uv run --no-sync``) run from the venv as it is, without a sync of their own.
    Converging here, before supervisord starts anything and before the chat
    agent exists, is what puts the venv on the restored lock. ``--frozen``
    takes the committed lockfile as canonical, matching build_workspace.sh.
    Best-effort: a failure is logged loudly but never blocks boot.
    """
    try:
        result = subprocess.run(
            ["uv", "sync", "--all-packages", "--frozen"],
            capture_output=True,
            text=True,
            check=False,
            timeout=_UV_SYNC_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        logger.error(
            "uv sync --all-packages timed out after {}s; continuing boot",
            _UV_SYNC_TIMEOUT_SECONDS,
        )
        return
    if result.returncode != 0:
        logger.error(
            "uv sync --all-packages failed (rc={}): {}",
            result.returncode,
            (result.stderr or result.stdout).strip()[-500:],
        )
        return
    logger.info("Workspace venv converged (uv sync --all-packages --frozen)")


# Bound on applying the initial data: a handful of small files written from one document.
_INITIAL_DATA_TIMEOUT_SECONDS = 120.0
# The document whoever creates a workspace leaves in the host directory. ``workspace_initial_data.apply`` names
# it, and the boot runs that package as a process of its own and does not import it, so the name is written here too.
INITIAL_DATA_FILE_NAME = "initial_data.json"


def _is_creation_boot() -> bool:
    """Whether this boot finds the initial data whoever created the workspace left, which makes it the boot
    they are waiting on. ``_apply_initial_data`` deletes the document, so this is read before it runs. A
    document that could not be applied is still there at the next boot, which is then one too.
    """
    host_dir = os.environ.get(_HOST_DIR_ENV_VAR, "")
    return bool(host_dir) and (Path(host_dir) / INITIAL_DATA_FILE_NAME).is_file()


def _hold_other_programs_on_a_creations_boot(
    hold_path: Path, is_creation_boot: bool
) -> None:
    """Mark the boot that finds the creator's initial data as one a first page is waited on, and any other as not.

    Whoever created the workspace is waiting for its first page, so on that boot the programs the page does not
    need start after it (``oom_priority.first_page_hold``). Best-effort: a mark that cannot be written or removed
    must not stop the boot.
    """
    try:
        if is_creation_boot:
            first_page_hold.begin_hold(hold_path)
        else:
            first_page_hold.end_hold(hold_path)
    except OSError as e:
        logger.warning(
            "The first page's hold at {} could not be {}: {}",
            hold_path,
            "set" if is_creation_boot else "cleared",
            e,
        )


def _apply_initial_data(timeout_seconds: float = _INITIAL_DATA_TIMEOUT_SECONDS) -> None:
    """Apply the document whoever created the workspace left in the host dir, when there is one.

    The entry (``apply-initial-data``, system/libs/workspace_initial_data) writes the profile snapshot,
    the timezone, the update settings and the backup destination the document carries, records how
    that went under ``data/.state/initial_data/``, and deletes the document once it is applied.

    Every start, not the first boot: a pool host's first boot is over when it is baked, before it
    has an owner, and its document is written when it is adopted, before its services are started
    again. The document being there is the whole trigger, so a boot with none costs one process.

    Runs after the venv converge, since the entry needs the workspace's packages, and before
    ``_set_container_timezone``, so a timezone the document carries is in force from this very boot.
    Best-effort: the entry records why a document could not be applied and leaves it for the next
    boot, and the shell's status route says so to whoever is waiting on the create.
    """
    try:
        # own-process: other-tree -- the boot re-syncs the venv after this process started, so an import would load the venv as it was at start
        completed = subprocess.run(
            ["uv", "run", "--no-sync", "apply-initial-data"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.error("The initial data could not be applied ({}); continuing boot", e)
        return
    if completed.returncode != 0:
        logger.error(
            "Applying the initial data failed (rc={}); continuing boot: {}",
            completed.returncode,
            (completed.stderr or completed.stdout).strip()[-500:],
        )
        return
    for line in completed.stderr.splitlines():
        if line.strip():
            logger.info("apply-initial-data: {}", line)


def _supervisord_environment(environ: Mapping[str, str], venv: Path) -> dict[str, str]:
    """``environ`` with ``venv`` activated the way ``uv run`` activates it.

    supervisord's programs inherit this environment, so a command a program runs by
    bare name (the agent observer's ``mngr``, a ``python`` a service shells out to)
    resolves to the venv's copy first, as it would under ``uv run``. The built-in
    apps' and services' lines name their entry points by path (``.venv/bin/<name>``),
    and a user package's line execs its own project's ``.venv/bin``, so neither
    depends on this. The bootstrap window starts this program from ``.venv/bin``
    rather than under ``uv run``, so nothing else has put the venv there.
    """
    path = os.pathsep.join(
        entry for entry in (str(venv / "bin"), environ.get("PATH", "")) if entry
    )
    return {**environ, "VIRTUAL_ENV": str(venv), "PATH": path}


def _exec_supervisord() -> None:
    """Replace this process with supervisord running in the foreground.

    Uses the system supervisord (installed via system/scripts/setup_system.sh) and the
    repo-root system/supervisord.conf. `-n` keeps it in the foreground (so the
    bootstrap tmux window stays alive as supervisord) while still creating the
    [unix_http_server] socket that `supervisorctl` talks to.
    """
    logger.info("Launching supervisord with config {}", SUPERVISORD_CONF)
    os.execvpe(
        "supervisord",
        ["supervisord", "-n", "-c", str(SUPERVISORD_CONF)],
        _supervisord_environment(os.environ, WORKSPACE_VENV.resolve()),
    )


def _run_env_converge_fast_phase() -> None:
    """Apply the overlay symlinks BEFORE any service starts.

    A service that writes to a rootfs path declared in overlay-paths.json must
    find the symlink already in place, or its data would be orphaned on the
    rootfs -- so the fast phase (instant, no network) runs synchronously here,
    pre-supervisord. Best-effort: a failure must not block boot (the slow-phase
    one-shot logs the environment's real problems).
    """
    # own-process: other-tree -- the boot re-syncs the venv after this process started, so an import would load the venv as it was at start
    result = subprocess.run(
        ["uv", "run", "--no-sync", "env-converge", "run", "--phase", "fast"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        logger.warning(
            "env-converge fast phase failed (rc={}): {}",
            result.returncode,
            result.stderr.strip()[-500:],
        )


def _read_update_marker_dri_agent() -> str:
    """The DRI agent recorded in the update-apply marker, or "" when unreadable.

    ``ValueError`` rather than ``json.JSONDecodeError`` alone: a torn write is
    the failure mode being defended against here (an interrupted apply is why
    the marker is read at all), and a file flushed mid-multibyte makes
    ``read_text`` raise ``UnicodeDecodeError``, which is a ``ValueError``.
    """
    try:
        raw = json.loads(UPDATE_APPLY_MARKER.read_text())
    except (OSError, ValueError) as e:
        logger.warning(
            "The update-apply marker at {} could not be read ({}); the rollback still "
            "runs, but nobody will be re-engaged afterwards",
            UPDATE_APPLY_MARKER,
            e,
        )
        return ""
    dri_agent = raw.get("dri_agent") if isinstance(raw, dict) else None
    if isinstance(dri_agent, str):
        # "" is ordinary, not corruption: an apply driven outside an agent
        # records no name. _recover_interrupted_update reports that case.
        return dri_agent
    logger.warning(
        "The update-apply marker at {} carries no usable dri_agent ({!r}); the "
        "rollback still runs, but nobody will be re-engaged afterwards",
        UPDATE_APPLY_MARKER,
        dri_agent,
    )
    return ""


def _wake_update_dri_agent(agent_name: str) -> None:
    """Re-engage the agent that was driving the rolled-back update. Best-effort.

    The recovered workspace is back on its pre-update revision, but only an
    agent can verify state and talk to the user about retrying -- so start the
    DRI agent the marker named and hand it the finding. Failures are logged and
    swallowed: the rollback already restored the workspace, so the cost of a
    failed wake is that nobody tells the user about it. There is no other
    channel on this path -- the system interface's interrupted-update banner
    keys off the marker, which a successful rollback has already cleared -- so
    the warning below is what a human has to find in the boot log.
    """
    message = (
        "A workspace update you were applying was interrupted (the container "
        "restarted mid-apply), and the boot-time recovery rolled it back to the "
        "pre-update state. Verify the workspace is healthy, then follow the "
        "update-self skill's post-rollback guidance to tell the user and offer "
        "the retry (the worker branch and report are kept)."
    )
    for argv in (
        ["mngr", "start", agent_name],
        ["mngr", "message", agent_name, "-m", message],
    ):
        try:
            result = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=_DRI_WAKE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            # `mngr` missing is a live possibility here -- an apply interrupted
            # mid `uv tool install` of the mngr tool is exactly why this
            # runs -- and boot must survive it.
            logger.warning("{} could not run ({})", " ".join(argv[:2]), e)
            return
        if result.returncode != 0:
            logger.warning(
                "{} failed (rc={}): {}",
                " ".join(argv[:2]),
                result.returncode,
                (result.stderr or result.stdout).strip()[-300:],
            )
            return
    logger.info("Re-engaged update DRI agent {}", agent_name)


def _recover_interrupted_update() -> str:
    """Roll back an update apply the previous container run left mid-motion.

    Returns the DRI agent to re-engage afterwards, or ``""`` when there is
    nobody to wake (no marker, the guard declined, the rollback failed, or the
    marker named no agent). A rollback that restored the tree but not the
    pre-apply state (exit ``UPDATE_RECOVER_EXIT_EMERGENCY``) still names the
    agent: the marker is gone and the workspace is booting over that mismatch,
    which is precisely the state that wants a person. Waking is the caller's
    job and deliberately not done here: it starts a live agent, which must not
    happen until the workspace venv has been converged.

    The apply's marker persisting across a boot means the container stopped (or
    died) between the merge landing and the apply finishing -- the half-applied
    state the update flow exists to prevent. The rollback itself needs no
    network, no package manager and no working ``mngr`` (git restores plus
    plain copies of the pre-apply snapshots) -- with one exception: an apply
    that had reached its provisioner step is rolled back by re-running
    ``setup_system.sh``, which does reach the network. The script forces that
    re-run past the content-addressed provision guard (``PROVISION_FORCE=1``):
    the restored tree is the very tree the guard's marker was written for, so
    an unforced run would skip and leave the global toolchain at the
    rolled-back-away versions. It runs right here,
    before the venv converge (which must converge against the *restored* tree,
    not the half-applied one) and before any service or agent starts.
    ``--no-restart`` because nothing is running yet -- services boot fresh from
    the restored state -- and ``--if-stale --grace-seconds 0`` so the script's
    own dead-process guard still applies. Best-effort: a failure is logged
    loudly but never blocks boot.
    """
    if not UPDATE_APPLY_MARKER.exists():
        return ""
    dri_agent = _read_update_marker_dri_agent()
    logger.warning(
        "An interrupted update apply left a marker at {}; asking the recovery "
        "guard to roll it back",
        UPDATE_APPLY_MARKER,
    )
    try:
        result = subprocess.run(
            [
                "python3",
                str(UPDATE_APPLY_SCRIPT),
                "recover",
                "--if-stale",
                "--grace-seconds",
                "0",
                "--no-restart",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=_UPDATE_RECOVER_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.error("update-apply recovery could not run ({}); continuing boot", e)
        return ""
    recovery_output = result.stderr.strip()[-1000:]
    if result.returncode == UPDATE_RECOVER_EXIT_EMERGENCY:
        logger.error(
            "update-apply recovery rolled the tree back but could not put the "
            "pre-apply state back; the services are booting over that mismatch and "
            "the emergency record beside {} names what is left to repair: {}",
            UPDATE_APPLY_MARKER,
            recovery_output,
        )
        return dri_agent
    if result.returncode != 0:
        logger.error(
            "update-apply recovery failed (rc={}); continuing boot with the "
            "workspace as the rollback left it: {}",
            result.returncode,
            recovery_output,
        )
        return ""
    # A cleared marker is what distinguishes "rolled back" from the guard's
    # silent no-op; only a real rollback warrants re-engaging the DRI agent.
    if UPDATE_APPLY_MARKER.exists():
        logger.warning(
            "The recovery guard declined to roll the apply back (the marker at {} is "
            "still there); continuing boot with the workspace as it was left",
            UPDATE_APPLY_MARKER,
        )
        return ""
    # A rollback really happened, so the whole of what it did belongs in the boot
    # log at a level someone scanning for trouble will see: a partial restore is
    # reported in that output and nowhere else.
    logger.warning("Rolled back an interrupted update apply: {}", recovery_output)
    if not dri_agent:
        logger.warning(
            "That apply's marker named no agent to re-engage, so nothing will tell "
            "the user the update was undone"
        )
    return dri_agent


def _migrate_legacy_claude_state_best_effort() -> None:
    """Heal pre-/home/user-layout workspaces whose claude state is root-homed.

    Must run before supervisord starts (the services would otherwise create
    fresh state at the new location) and before the initial chat agent could
    exist. Best-effort: a failure is logged loudly but never blocks boot --
    the state stays where it was, and the next boot retries.
    """
    try:
        migrate_legacy_claude_state(LEGACY_ROOT_HOME, Path.home())
    except (OSError, shutil.Error) as e:
        logger.opt(exception=e).error(
            "Failed to migrate legacy claude state; continuing boot"
        )


def _migrate_legacy_minds_state_best_effort() -> None:
    """Carry the account store of a workspace whose services ran root-homed into the current home.

    Must run before supervisord starts: the chat would otherwise open an empty
    store at the new location. Best-effort: a failure is logged loudly but
    never blocks boot -- the store stays where it was, and the next boot retries.
    """
    try:
        migrate_legacy_minds_state(LEGACY_ROOT_HOME, Path.home())
    except (OSError, shutil.Error) as e:
        logger.opt(exception=e).error(
            "Failed to migrate the legacy account store; continuing boot"
        )


def _bootstrap_events_path() -> Path | None:
    """Where this boot's step events go, or None outside an agent (a bare dev run)."""
    state_dir = os.environ.get(_AGENT_STATE_DIR_ENV_VAR, "")
    if not state_dir:
        return None
    return Path(state_dir) / BOOTSTRAP_EVENTS_RELATIVE_PATH


def _event_timestamp() -> str:
    """The envelope's nanosecond-precision UTC form (``2026-02-28T00:00:00.123456789Z``), as other writers pad it."""
    now = datetime.now(timezone.utc)
    return f"{now.strftime('%Y-%m-%dT%H:%M:%S')}.{now.microsecond:06d}000Z"


def _emit_bootstrap_event(
    event_type: str, step: str, label: str, duration_seconds: float | None
) -> None:
    """Append one step event. Best effort: the boot must never fail over its own progress log.

    The envelope is spelled out by hand rather than through ``imbue_common``'s
    ``EventEnvelope``: beyond loguru this package deliberately depends only on
    workspace packages that need nothing beyond the standard library (see its
    pyproject), so the first boot has nothing more to import.
    """
    events_path = _bootstrap_events_path()
    if events_path is None:
        return
    event: dict[str, object] = {
        "timestamp": _event_timestamp(),
        "type": event_type,
        "event_id": f"boot-{uuid.uuid4().hex}",
        "source": BOOTSTRAP_EVENTS_SOURCE,
        "step": step,
        "label": label,
    }
    if duration_seconds is not None:
        event["duration_seconds"] = round(duration_seconds, 3)
    try:
        events_path.parent.mkdir(parents=True, exist_ok=True)
        with events_path.open("a") as events_file:
            events_file.write(json.dumps(event) + "\n")
    except OSError as exc:
        logger.warning(
            "Could not record bootstrap event {} for step {}: {}", event_type, step, exc
        )


@contextmanager
def _bootstrap_step(step: str, label: str) -> Generator[None, None, None]:
    """Announce a boot step starting and, once the block exits normally, completing with its duration."""
    _emit_bootstrap_event(BOOTSTRAP_STEP_STARTED_EVENT, step, label, None)
    started_at = time.monotonic()
    yield
    _emit_bootstrap_event(
        BOOTSTRAP_STEP_COMPLETED_EVENT, step, label, time.monotonic() - started_at
    )


def main() -> None:
    logger.info("Bootstrap starting: first-boot setup, then supervisord")

    # Move any root-homed claude state (pre-/home/user-layout workspaces) and
    # any root-homed account store into the current home BEFORE anything that
    # reads them starts, so an updated workspace keeps its chat history and
    # sign-ins.
    with _bootstrap_step("migrate_claude_state", "Carrying over earlier chat state"):
        _migrate_legacy_claude_state_best_effort()
        _migrate_legacy_minds_state_best_effort()

    # Apply the global git config (https rewrites) before any service or
    # agent runs git.
    with _bootstrap_step("configure_git", "Configuring git"):
        _configure_git_global()

    # Roll back any update apply the previous container run left mid-motion,
    # BEFORE the venv converge (which must run against the restored tree) and
    # before any service or agent starts from half-applied state. The agent to
    # re-engage afterwards is woken further down, once the venv is converged.
    with _bootstrap_step("recover_update", "Checking for an interrupted update"):
        update_dri_agent = _recover_interrupted_update()

    # Every boot, not once: `pool_bake` unsets the repo identity on finalize and expects the
    # adopted workspace to supply it again. Only-if-unset, so it never overwrites the user's.
    # Then, on a first boot only, mark the workspace new so the shell offers its tour and logs
    # its owner's first arrival, and the chat app opens its welcome chat.
    # Then commit the rsynced template and put the work_dir on `main`. Its OWN one-shot
    # signal: "does this workspace have a main branch" and "does it have a chat" are
    # different questions with different answers, so they cannot share one.
    with _bootstrap_step(
        "initialize_main_branch", "Setting up the workspace's main branch"
    ):
        _ensure_git_identity()
        _offer_tour_on_first_boot()
        _log_owner_arrival_on_first_boot()
        _owe_welcome_chat_on_first_boot()
        _initialize_workspace_main_branch()

    # Converge the workspace venv BEFORE the initial chat agent is created
    # (below) and before supervisord's services start, so nothing
    # races the reconcile or runs against a bake-stale venv.
    with _bootstrap_step("sync_venv", "Installing the workspace's Python packages"):
        _sync_workspace_venv()

    # Apply what the workspace was handed when it was created, on whichever boot
    # finds it. After the venv converge, which the entry needs, and before the
    # clock is set, so the timezone it carries is the one this boot applies.
    with _bootstrap_step("apply_initial_data", "Applying the workspace's settings"):
        is_creation_boot = _is_creation_boot()
        _hold_other_programs_on_a_creations_boot(
            first_page_hold.HOLD_PATH, is_creation_boot
        )
        _apply_initial_data()

    # Set the container clock to the user's timezone so cron schedules run in
    # their local time. Must precede _exec_supervisord: cron reads the
    # timezone once at daemon start.
    with _bootstrap_step("set_timezone", "Setting the clock to your timezone"):
        _set_container_timezone()

    # Overlay symlinks must exist before services start writing.
    with _bootstrap_step("converge_environment", "Preparing the environment"):
        _run_env_converge_fast_phase()

    # Re-engage the agent whose update the boot-time rollback undid. Held until
    # here on purpose: waking it starts a live agent running `uv run`, which
    # must not race _sync_workspace_venv's rewrite of the venv above.
    if update_dri_agent:
        _wake_update_dri_agent(update_dri_agent)

    # Lay down the update-recovery guard, convert any cron entries left from
    # before routines existed, put back the Caretaker's switch from its weekly
    # days, start its clock again on the boot that hands the workspace over,
    # lay down the routines tick, then reinstall what the migration left
    # under data/.state/cron.d so it survives container recreation. All must
    # precede _exec_supervisord so the entries exist before cron starts, and the
    # switch and the clock are settled before the tick can run the routine; the
    # guard goes first so a deliberate same-named runtime entry still overrides it.
    with _bootstrap_step("install_cron", "Installing scheduled jobs"):
        _write_update_recovery_cron_entry()
        _migrate_cron_entries_to_routines()
        _reset_old_caretaker_switch()
        if is_creation_boot:
            _restart_caretaker_clock_at_handover()
        _write_routines_tick_cron_entry()
        _write_update_dispatcher_cron_entry()
        _install_runtime_cron_entries()

    # The share gateway and the shell read the registry as soon as supervisord starts them.
    _remove_retired_registrations()
    _converge_machine_origin_registration()

    # Make sure supervisord's log directory exists, then hand off: replace this
    # process with supervisord in the foreground. supervisord owns every
    # background service from here on (see system/supervisord.conf).
    _ensure_supervisor_log_dir()
    _emit_bootstrap_event(
        BOOTSTRAP_COMPLETED_EVENT,
        "supervisord",
        "Starting the workspace's services",
        None,
    )
    _exec_supervisord()


if __name__ == "__main__":
    main()
