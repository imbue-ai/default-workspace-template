"""Spin up an isolated, throwaway instance of a service on a spare port.

This is the shared substrate under four service flows:

- ``update-app`` boots a copy of a service against a *copy* of its data
  (``DATA_DIR`` pointed at a scratch dir) so an edit can be exercised -- writes,
  deletes, migrations -- without ever touching the user's live store. The agent
  reaches the instance directly on its loopback port.
- ``update-app``'s careful flow for a critical app boots an already-built
  worktree (the lead's editing worktree during its live loop, or a worker's
  work_dir for a final pre-merge check) as a *preview* the user clicks around,
  through ``preview_app.py``, and ``refresh``-es it in place as the lead edits.
- ``build-app`` shows a new app that is still a mock inside the labeled frame,
  around the app's own live program, through ``mock_frame.py``.
- A hand-built page (a detached prototype, such as an HTML mock) is served by
  ``python3 -m http.server`` and shown in the same labeled frame, as
  ``.agents/shared/references/apps/mock-frame.md`` ("A hand-built page")
  gives it.

The two ``update-app`` flows are the same motion: launch the service on a free
port, with environment overrides that isolate its writable state, wait until it
is healthy, and (optionally) surface it to the user as a labeled "preview"
window. The only thing that differs is *what* is launched and *how* its state is
isolated -- so this script is deliberately unopinionated and takes all of that as
parameters. The calling skill supplies the specifics.

The shapes:

- **Bare instance (own testing).** Given just ``--name``, ``--cwd``,
  ``--port-env`` and the launch argv, it picks a free port, injects it into the
  named env var, boots the service, waits for health, and prints the loopback URL
  to stdout. Nothing is registered with the workspace UI; the agent curls /
  drives the port directly. ``down`` kills it.
- **Preview (surface to the user).** Add ``--service-name`` to also register the
  instance as a service (served raw at its own browser origin), and
  ``--preview-service-name`` + ``--preview-title`` to wrap it in a labeled
  "preview" frame (``preview_wrapper_server``) the user opens as a window. With
  a wrapper, the inner service registers ``--internal`` -- only the frame is an
  app to open, so one preview adds one app to the launcher and the window list
  rather than two -- and the frame registers ``--preview-title`` as its display
  name, prefixed by what kind of preview it is ("Preview: Inbox").
  ``--preview-kind mock`` makes the frame a UI sketch ("Sketch: Inbox")
  rather than a proposed change and registers the frame internal too, so a
  sketch adds no app to the launcher or any share surface and is opened only by
  name. The frame's answer buttons act on the chat that ran ``up``
  (``MINDS_CHAT_ID``, else ``MNGR_AGENT_ID``); run outside a chat, it has none.
  Registered names become hostname labels, so they must be DNS-safe: lowercase
  letters/digits with single hyphens (e.g. ``preview-1``, not ``preview_1``),
  not ``localhost``, and not starting with ``host-`` or ``agent-``. ``down``
  kills both servers and deregisters both services. A registration from a git
  worktree is refused: it would land in the worktree's own registry, which the
  workspace never reads.
- **Frame only** (``frame``, called by ``build-app``'s ``mock_frame.py``). The
  same labeled frame around a service something else already runs -- a new app's
  live program while it is still a mock -- with a kind of its own, and the chat
  its answer buttons act on; a sketch's frame is internal, as
  ``--preview-kind mock``'s is.
  Nothing else is booted or registered, and ``down`` removes only the frame.

The service must read its port (and, when relevant, its data dir) from the
environment -- that is what ``--port-env`` / ``--env`` inject. Scaffolded Flask
services do this out of the box (``<PKG>_PORT`` / ``<PKG>_DATA_DIR``); an older
service is retrofitted with the same one-liner when it is edited.

Usage:
    uv run --no-sync serve_isolated_instance.py up --name <slug> --cwd <dir> \\
        (--port-env <ENVVAR> | --port main) [--port-env <name>=<ENVVAR> | --port <name> ...] \\
        [--host-env <ENVVAR>] \\
        [--env NAME=VALUE ...] [--unset-env NAME ...] [--copy KEY=SOURCE ...] \\
        [--health-path /path] [--service-name <name>] \\
        [--preview-service-name <name> --preview-title <label> [--inner-path /path] \\
         [--preview-kind change|mock]] \\
        [--project system/<kind>/<package>] [--repo-root PATH] -- <launch argv...>
    uv run --no-sync serve_isolated_instance.py refresh --name <slug> [--repo-root PATH]
    uv run --no-sync serve_isolated_instance.py rebuilding --name <slug> [--repo-root PATH]
    uv run --no-sync serve_isolated_instance.py rebuilt --name <slug> [--repo-root PATH]
    uv run --no-sync serve_isolated_instance.py down --name <slug> [--close-windows] [--repo-root PATH]

``refresh`` re-boots the inner server (only) on its existing port so a rebuild or
edit is picked up in place -- the port, the wrapper frame, the service
registrations, and the user's window all stay put.

``rebuilding`` records that the agent is changing what a frame shows in answer to
the user's feedback, as the chat it runs in (``MINDS_CHAT_ID``, else
``MNGR_AGENT_ID``): the frame's window stays up, showing a loading animation
and "Rebuilding based on your feedback" in place of the framed page and its
answers, or that the rebuild stopped once that chat goes idle first. ``refresh``
leaves it showing, so the agent can check the rebuilt instance on its own port
first; ``rebuilt`` ends it, and the frame loads the framed page again in place.

``down`` refuses while a window on the user's desktops still shows one of the
instance's services, since the teardown would leave it on a dead server;
``--close-windows`` closes those windows first.

Ports, copies, and placeholders: every ``--port-env`` names a free port the
instance is given (a bare ``ENVVAR`` is the ``main`` port, the one probed for
health; ``sidecar=MYSVC_API_PORT`` adds a second), and ``--port <name>`` gives it
one that no env var carries, reachable only by placeholder (what a manifest's
``[preview]`` table declares). ``--copy KEY=SOURCE`` copies
a directory (absolute, or relative to the live checkout -- the user's, even when
``--repo-root`` is a git worktree, which has no ``data/`` of its own) into the
instance's scratch space on disk before boot, so the instance can write to it
freely, and ``down`` removes it. A
copy that would not leave the disk room to spare fails the boot before anything
runs. The launch argv and every ``--env``
value may carry ``{port:<name>}``, ``{copy:<key>}``, ``{scratch}`` (a fresh
directory of the instance's own), and ``{host}`` (the loopback host); they are
filled once the ports are allocated and the copies made. These are the
placeholders an app's manifest ``[preview]`` table uses (``app_manifest``'s
``PreviewSpec`` mirrors this pattern); the preview script resolves the ones only
it knows before calling here.

Exit codes:
    0  Success (instance is up and healthy / rebooted in place / torn down).
    1  Failure to boot (partial state torn down); or, for ``refresh``, there was
       no refreshable instance, the old server survived SIGKILL, or the
       rebooted server never became healthy; or, for ``down``, a window still
       shows the instance (without ``--close-windows``, or one could not be
       closed; nothing is torn down), or a recorded process survived SIGKILL (its
       state dir is kept so it stays findable); or, for ``up --service-name``,
       ``--repo-root`` is a git worktree (refused before anything boots); or, for
       ``rebuilding``, the instance has no frame; or a bad argument / unreadable
       state file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple, Sequence
from urllib.parse import quote

from app_registration import forward_port
from disk_headroom.space import read_disk_space
from workspace_bare_scripts import run_in_background, venv_links
from workspace_layout.agent_identity import chat_id_from_environment
from workspace_layout.cli import OP_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS
from workspace_layout.errors import ShellUnreachableError
from workspace_layout.shell_url import DESKTOPS_ROUTE, shell_base_url
from workspace_layout.transport import (
    HTTP_SUCCESS_RANGE,
    exchange_with_shell,
    quote_answer,
    refusal_detail,
)

from agents_shared.preview_frame import (
    FRAME_TITLE_BAR,
    PHASE_RECORD_FILENAME,
    FrameKind,
    PhaseRecord,
    RecordedPhase,
    frame_window_title,
    read_phase_record,
    write_phase_record,
)

# State (detached pids, ports, registered service names) lives under the caller's
# ``data/`` so it is gitignored and survives between the separate ``up`` and
# ``down`` invocations. One instance per ``--name``; ``up`` tears down any stale
# instance for the name first.
STATE_ROOT = "data/.state/isolated-instances"
STATE_FILENAME = "instance.json"
INNER_LOG_FILENAME = "instance.log"
WRAPPER_LOG_FILENAME = "wrapper.log"
# Where an instance's copies and its own scratch directory live, inside its state
# dir so ``down`` removes them with everything else.
COPIES_DIRNAME = "copies"
SCRATCH_DIRNAME = "scratch"
# What a ``--copy`` must leave the workspace able to write, for the live
# workspace's own writes.
COPY_RESERVE_BYTES = 2 * 1024**3
# The port the health probe reaches and the wrapper frames; every instance has it.
MAIN_PORT_NAME = "main"
LOOPBACK_HOST = "127.0.0.1"
# The placeholders this script fills in the launch argv and ``--env`` values. The
# same pattern as ``app_manifest.manifest.PREVIEW_PLACEHOLDER_PATTERN``: a kind,
# optionally a name. Only the kinds below are this script's; any other is left as
# written, for the caller that knows it.
_PLACEHOLDER_PATTERN = re.compile(r"\{(?P<kind>[a-z_]+)(?::(?P<name>[a-z0-9_-]+))?\}")
_PORT_PLACEHOLDER_KIND = "port"
_COPY_PLACEHOLDER_KIND = "copy"
_SCRATCH_PLACEHOLDER_KIND = "scratch"
_HOST_PLACEHOLDER_KIND = "host"
# A failed ``up`` deletes the whole state directory, taking the log its own
# failure message just pointed at with it. The log is copied here first -- outside
# the state dir, one per name, overwritten each time -- so the path in the message
# still exists when the agent goes to read more of it.
FAILED_LOG_SUFFIX = "-failed.log"

# How to spell this script in a message an agent will copy: repo-root-relative,
# like every other command it prints. The follow-up commands it names
# (``refresh`` / ``down``) are sub-commands of *this* script, and the flows that
# reach them arrive through an adapter (e.g. ``preview_app.py up``), so a bare
# verb would not be runnable.
_SELF_HINT = ".agents/shared/scripts/agents_shared/serve_isolated_instance.py"

# The wrapper server ships beside this module and runs by its path under the interpreter
# that runs this one, the root venv's.
# own-process: server -- the preview wrapper is the server an isolated instance runs behind
WRAPPER_SCRIPT = Path(__file__).resolve().with_name("preview_wrapper_server.py")

# Boot budget: a fresh instance (first import + startup) runs alongside whatever
# else is on the box, so give it a generous grace before declaring it dead.
_HEALTH_ATTEMPTS = 60
_HEALTH_INTERVAL_SECONDS = 1.0

# When ``refresh`` reboots the inner server, how long to wait for the old process
# to exit (and release its listening socket) before rebinding the same port. A
# teardown gives a process the same grace to exit on SIGTERM.
_STOP_ATTEMPTS = 30
_STOP_INTERVAL_SECONDS = 0.5

# How long to keep watching after SIGKILL before calling a process unkillable.
# SIGKILL cannot be caught, so anything still here is stuck in the kernel (an
# uninterruptible I/O wait) and no further wait would help.
_KILL_ATTEMPTS = 10
_KILL_INTERVAL_SECONDS = 0.5

# How much of a failed boot's log to quote back on stderr. Enough to carry the
# traceback or the refusal message that explains the failure, short enough not to
# bury it.
_LOG_EXCERPT_LINES = 40

# How much of a health response's body to keep: enough for the whole JSON document
# a health route answers with, which the probe reads for the app's own verdict on
# itself (``is_frontend_built``, contracts.md section 5).
_HEALTH_BODY_READ_BYTES = 4096
# How much of a failing health response's body to quote. The body is where the
# diagnosis lives -- a system interface answering 503 names in it exactly which
# precondition failed -- and that one sentence is the difference between an agent
# that knows what to fix and one reading a wall of discovery DEBUG chatter.
_HEALTH_BODY_EXCERPT_CHARS = 400
# The health route's own word on whether there is a page to serve. An app answering
# 200 with this false has booted, but a preview of it shows the "not built"
# placeholder: nothing the user could judge, so it is not a healthy preview.
_FRONTEND_BUILT_KEY = "is_frontend_built"

# Written into the (append-only, refresh-reused) inner log before every spawn, so
# an excerpt can be scoped to the boot that just failed. Without it, a boot that
# hangs at import and writes nothing shows the *previous* boot's traceback, and an
# agent reading that hunts a cause that no longer exists in the source.
_BOOT_MARKER_PREFIX = "===== boot "

# Where the shared service-band tagger lives, relative to the repo root. An
# isolated instance is launched directly rather than as a supervisord program, so
# nothing else bands it: it inherits the launching shell's band, and every Claude
# bash command self-tags AGENT_SUBPROCESS (900). That makes the surface the user is
# actually looking at the first non-browser thing shed under memory pressure, with
# nothing re-polling health afterwards to tell them their window went dead.
# own-process: wrapper -- it sets the instance's band and execs the instance in its place
_OOM_TAG_SCRIPT = "system/services/oom_priority/bin/oom_tag_service.py"
# The band every user-created service shares. A served instance is exactly that.
# The tradeoff is deliberate: at 200 the instance outlives every agent, including
# the lead driving it. The alternative kills the surface under the user's eyes
# first, which is the one loss that stays invisible until they stare at a dead window.
_OOM_SERVICE_KEY = "user"


class InstanceError(Exception):
    """A throwaway instance failed to boot (avoids raising built-in exceptions).

    Carries the log the failing server was writing, when there is one, so the
    handler can quote the right boot's tail and preserve the file before the
    state directory it lives in is removed.
    """

    def __init__(self, message: str, log_path: Path | None = None) -> None:
        super().__init__(message)
        self.log_path = log_path


def free_bytes(path: Path) -> int:
    """What the workspace can still write to the disk holding ``path``, which must exist.

    On a cloud machine that is the smaller of the filesystem's free space and
    the room left under the machine's disk quota, which statfs does not see.
    """
    return read_disk_space(path).free


def tree_size_bytes(root: Path) -> int:
    """The bytes a copy of ``root`` writes: every regular file's size, symlinks not followed."""
    total = 0
    for directory, _subdirectories, filenames in os.walk(root):
        for filename in filenames:
            stat_result = os.lstat(os.path.join(directory, filename))
            if stat.S_ISREG(stat_result.st_mode):
                total += stat_result.st_size
    return total


def _format_bytes(count: int) -> str:
    return (
        f"{count / 1024**3:.1f} GiB"
        if count >= 1024**3
        else f"{count / 1024**2:.1f} MiB"
    )


def _nearest_existing(path: Path) -> Path:
    while not path.exists():
        path = path.parent
    return path


def copy_tree_checked(
    source: Path, destination: Path, free_space: Callable[[Path], int]
) -> None:
    """Copy the directory ``source`` to ``destination`` (which must not exist yet).

    Refuses, writing nothing, when the copy would leave the workspace able to
    write less than ``COPY_RESERVE_BYTES`` more to the destination's disk (as
    ``free_space`` reports it); a copy that fails part way is removed.
    """
    if destination.exists():
        raise InstanceError(f"{destination} already exists; not copying over it")
    size = tree_size_bytes(source)
    available = free_space(_nearest_existing(destination.parent))
    if size + COPY_RESERVE_BYTES > available:
        raise InstanceError(
            f"copying {source} ({_format_bytes(size)}) would leave "
            f"the workspace able to write only {_format_bytes(max(available - size, 0))} "
            "more to its disk, under the "
            f"{_format_bytes(COPY_RESERVE_BYTES)} it needs for its own "
            "writes. Copy only what the test needs (a subdirectory, or a small store "
            "seeded for the test), or verify read-only against the live service."
        )
    try:
        shutil.copytree(source, destination, symlinks=True)
    except OSError as exc:
        shutil.rmtree(destination, ignore_errors=True)
        raise InstanceError(f"copying {source} to {destination} failed: {exc}") from exc


def _reap_if_exited_child(pid: int) -> None:
    """Reap ``pid`` if it is this process's own child and has exited.

    A failed ``up`` tears down servers it spawned itself, and ``Spawner`` never
    waits on them. Until reaped, an exited one is a zombie that still holds its
    process group: ``killpg`` then succeeds on Linux and raises EPERM on macOS,
    so a dead server would read as alive -- and as a survivor of SIGKILL. A pid
    that is not our child (``down`` and ``refresh`` act on an earlier run's
    servers) is simply not ours to reap.
    """
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass


class Runner:
    """Indirection over signalling process groups, so tests can intercept it."""

    def kill_process_group(self, pid: int, sig: int = signal.SIGTERM) -> None:
        """Send ``sig`` to the whole process group led by ``pid``; a no-op if the
        group is already gone.

        Uses ``os.killpg`` directly rather than shelling out to ``kill -<sig>
        -<pid>``: the external procps-ng ``kill`` mis-parses a bare negative-pid
        argument and can signal PID 1 / unrelated groups (procps-ng issue #65),
        which inside a container whose PID 1 traps SIGTERM restarts the whole
        container. ``os.killpg`` targets exactly the intended group.
        """
        _reap_if_exited_child(pid)
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            pass

    def process_group_alive(self, pid: int) -> bool:
        """Whether the process group led by ``pid`` still exists.

        Used by ``refresh`` to wait for a just-killed inner server to actually
        exit before rebinding its port: a live listening socket cannot be
        rebound (even with SO_REUSEADDR), so we must not respawn until the old
        process is gone. Signal 0 probes existence without delivering a signal.
        """
        _reap_if_exited_child(pid)
        try:
            os.killpg(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # The group exists but is not ours to signal -- still "alive".
            return True

    def process_start_time(self, pid: int) -> str:
        """When ``pid`` started, in clock ticks since boot (``/proc/<pid>/stat`` field 22),
        or '' where ``/proc`` does not have it (macOS, or a process already gone)."""
        return run_in_background.process_start_time(pid)


class Registry:
    """Indirection over the workspace's app registry, so tests can record what is registered."""

    def register(
        self,
        repo_root: Path,
        service_name: str,
        url: str,
        *,
        internal: bool,
        display_name: str | None,
        theming_mode: str | None = None,
        title_bar: str | None = None,
    ) -> None:
        forward_port.register(
            forward_port.apps_file(repo_root),
            service_name,
            url,
            # Short-lived preview windows; the generic monogram is fine.
            is_icon_declined=True,
            internal=internal,
            display_name=display_name,
            theming_mode=theming_mode,
            title_bar=title_bar,
        )

    def remove(self, repo_root: Path, service_name: str) -> None:
        forward_port.remove(forward_port.apps_file(repo_root), service_name)


class OpenWindow(NamedTuple):
    """A window on the user's desktops showing one of an instance's services."""

    window_id: str
    app: str
    desktop_id: str


def _windows_in(listing: dict[str, Any] | str, apps: Sequence[str]) -> list[OpenWindow]:
    """The windows of ``apps`` a ``GET /api/desktops`` answer lists; raises InstanceError when it is not a listing."""
    if not isinstance(listing, dict):
        raise InstanceError(
            f"the shell's desktops are not a desktops listing: {quote_answer(listing)}"
        )
    try:
        return [
            OpenWindow(str(window["id"]), str(window["app"]), str(desktop["id"]))
            for desktop in listing["desktops"]
            for window in desktop["windows"]
            if window["app"] in apps
        ]
    except (KeyError, TypeError) as exc:
        raise InstanceError(
            f"the shell's desktops are not a desktops listing ({exc!r}): {quote_answer(listing)}"
        ) from exc


@dataclass
class Desktops:
    """Indirection over the shell's desktops at ``shell_url``, so tests can record which windows a teardown closes.

    It closes a window through the shell's own close route, which closes it for every
    client and names none, so no one's view moves to another desktop.
    """

    shell_url: str = field(default_factory=shell_base_url)

    def windows_of(self, apps: Sequence[str]) -> list[OpenWindow]:
        """Every window showing one of ``apps``, on any desktop; raises InstanceError when the shell cannot be read."""
        listing = self._exchange(
            "GET", DESKTOPS_ROUTE, "read the desktops", READ_TIMEOUT_SECONDS
        )
        return _windows_in(listing, apps)

    def close(self, window: OpenWindow) -> None:
        """Close ``window``; raises InstanceError when it cannot be closed (a pinned window is refused)."""
        self._exchange(
            "POST",
            f"{DESKTOPS_ROUTE}/{quote(window.desktop_id, safe='')}/windows/"
            f"{quote(window.window_id, safe='')}/close",
            f"close window {window.window_id} ({window.app})",
            OP_TIMEOUT_SECONDS,
        )

    def _exchange(
        self, method: str, route: str, what: str, timeout_seconds: float
    ) -> dict[str, Any] | str:
        try:
            status, answer = exchange_with_shell(
                method,
                f"{self.shell_url}{route}",
                None if method == "GET" else {},
                timeout_seconds,
            )
        except ShellUnreachableError as exc:
            raise InstanceError(f"could not {what}: {exc}") from exc
        if status not in HTTP_SUCCESS_RANGE:
            raise InstanceError(
                f"could not {what}: the shell answered {status}: {refusal_detail(answer)}"
            )
        return answer


class ProbeResult(NamedTuple):
    """One health probe: the status (None when unreachable) and the response body."""

    status: int | None
    body: str

    @property
    def declares_frontend_unbuilt(self) -> bool:
        """Whether the body is a health document saying ``is_frontend_built`` is false."""
        try:
            document = json.loads(self.body)
        except ValueError:
            return False
        return isinstance(document, dict) and document.get(_FRONTEND_BUILT_KEY) is False

    @property
    def is_healthy(self) -> bool:
        return self.status == 200 and not self.declares_frontend_unbuilt

    def describe(self) -> str:
        """One unterminated stderr line saying what the probe actually got back.

        The whole point of keeping the body: a health endpoint that refuses states
        *why* in it, and discarding that leaves the caller with a bare status code
        and a log to go read.
        """
        if self.status is None:
            return "  last probe: no response (connection refused, or timed out)"
        if not self.body:
            return f"  last probe: HTTP {self.status}, empty body"
        if self.declares_frontend_unbuilt:
            return (
                f"  last probe: HTTP {self.status}, but the app reports "
                f"{_FRONTEND_BUILT_KEY}: false -- it serves the 'not built' placeholder, "
                "so there is nothing to preview (was the bundle built in this worktree?)"
            )
        excerpt = self.body[:_HEALTH_BODY_EXCERPT_CHARS]
        if len(self.body) > _HEALTH_BODY_EXCERPT_CHARS:
            excerpt += "..."
        return f"  last probe: HTTP {self.status} {excerpt}"


def _read_body_excerpt(response) -> str:
    """Read at most ``_HEALTH_BODY_READ_BYTES`` of a response body, as text."""
    try:
        raw = response.read(_HEALTH_BODY_READ_BYTES + 1)
    except OSError:
        return ""
    # Truncation is judged on the raw bytes, before decoding: the read cap is in
    # bytes, and a multi-byte body can be over the byte budget while under it in
    # characters -- which would silently drop the "..." marker and pass off a
    # partial body as the whole diagnosis. Stripping bytes is UTF-8-safe (no
    # multi-byte sequence contains an ASCII whitespace byte), and slicing may
    # split a trailing multi-byte character, which ``errors="replace"`` absorbs.
    stripped = raw.strip()
    is_truncated = len(stripped) > _HEALTH_BODY_READ_BYTES
    text = stripped[:_HEALTH_BODY_READ_BYTES].decode("utf-8", errors="replace")
    return text + "..." if is_truncated else text


class HttpClient:
    """Indirection over the loopback health probe."""

    def get(self, url: str, timeout: float) -> ProbeResult:
        """GET ``url``, returning its status and a truncated body."""
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return ProbeResult(int(response.status), _read_body_excerpt(response))
        except urllib.error.HTTPError as exc:
            # An HTTPError *is* the response, so the refusal's body is readable
            # here -- and a refusal is exactly the case whose body is worth having.
            return ProbeResult(int(exc.code), _read_body_excerpt(exc))
        except (urllib.error.URLError, OSError):
            return ProbeResult(None, "")


class VenvLinker:
    """Indirection over linking a standalone project's venv beside the uv cache, so tests can intercept it."""

    def link_project(self, project_dir: Path) -> None:
        """Make ``project_dir``'s ``.venv`` a link to a target beside the uv cache, as its
        program's start does; raises OSError or RuntimeError when it cannot."""
        venv_links.ensure(None, [project_dir.resolve()])


def _link_project_venv(
    linker: VenvLinker, cwd: str, project: str | None, verb: str
) -> bool:
    """Link the standalone ``project``'s venv (relative to ``cwd``) when there is one; False
    after saying why on stderr when it could not be linked."""
    if project is None:
        return True
    try:
        linker.link_project(Path(cwd) / project)
    except (OSError, RuntimeError) as exc:
        sys.stderr.write(f"{verb}: could not link the venv of {project}: {exc}\n")
        return False
    return True


class Spawner:
    """Indirection over ``subprocess.Popen`` for detached servers.

    Every server this script starts must outlive the ``up`` invocation (so the
    user can explore the window / the agent can drive the port), so all spawns are
    detached and later killed by ``down`` via the recorded pid.
    """

    def spawn_detached(
        self, argv: Sequence[str], cwd: str, env: dict, log_path: str
    ) -> int:
        """Start a long-lived process in its own session; return its pid.

        ``start_new_session=True`` makes the child a session/process-group leader
        so it survives this script exiting and so ``down`` can signal the whole
        group, reaping any grandchildren ``uv run`` spawns. Output is appended to
        ``log_path`` so a failed boot is diagnosable.
        """
        with open(log_path, "ab") as log_file:
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        return int(process.pid)


# How a standalone project (a user package under system/, with its own uv.lock and
# .venv) is booted: like its supervisord program, its venv is linked beside the uv cache
# (``VenvLinker``, before each boot) and synced from the project's own lock; the command is
# then exec'd with that venv first on PATH, so a bare console-script name in the launch
# argv resolves to the project's own install.
def project_launcher(project: str) -> list[str]:
    """The argv prefix that boots a command from the standalone ``project``'s own venv,
    ``project`` relative to the instance's working directory, once ``VenvLinker`` has linked it."""
    quoted = shlex.quote(project)
    return [
        "bash",
        "-c",
        f"uv sync --locked --project {quoted}"
        f' && export VIRTUAL_ENV="$PWD/"{quoted}/.venv PATH="$PWD/"{quoted}/.venv/bin:"$PATH"'
        ' && exec "$@"',
        "bash",
    ]


def find_free_port() -> int:
    """Bind to an ephemeral port, then release it for the server to take."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((LOOPBACK_HOST, 0))
        return int(sock.getsockname()[1])


def _port_is_free(port: int) -> bool:
    """Whether a server can listen on ``port`` on the loopback host now, binding as the
    wrapper's server does (address reuse on, so a just-closed server's lingering
    connections do not hold it)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((LOOPBACK_HOST, port))
        except OSError:
            return False
    return True


def wait_healthy(
    http: HttpClient,
    url: str,
    attempts: int,
    interval: float,
    sleeper: Callable[[float], None],
) -> ProbeResult:
    """Poll ``url`` until it returns HTTP 200, up to ``attempts`` times.

    Returns the *last* probe rather than a bare bool, so a caller reporting the
    failure can say what the final attempt actually got back.
    """
    result = ProbeResult(None, "")
    for index in range(attempts):
        result = http.get(url, timeout=5.0)
        if result.is_healthy:
            return result
        if index < attempts - 1:
            sleeper(interval)
    return result


def _wait_process_gone(
    runner: Runner,
    pid: int,
    attempts: int,
    interval: float,
    sleeper: Callable[[float], None],
) -> bool:
    """Poll until the process group led by ``pid`` is gone, up to ``attempts``."""
    for index in range(attempts):
        if not runner.process_group_alive(pid):
            return True
        if index < attempts - 1:
            sleeper(interval)
    return False


def substitute_placeholders(
    text: str,
    port_by_name: dict[str, int],
    copy_by_key: dict[str, str],
    scratch_dir: str,
) -> str:
    """Fill this script's placeholders in one argv element or env value.

    A ``{port:<name>}`` or ``{copy:<key>}`` naming something the instance was not
    given is an error rather than a literal left in a command line: it would boot
    the instance against a path that does not exist and fail somewhere far less
    legible. Other placeholders are left as written.
    """

    def fill(match: re.Match[str]) -> str:
        kind = match.group("kind")
        name = match.group("name")
        if kind == _PORT_PLACEHOLDER_KIND:
            if name not in port_by_name:
                raise InstanceError(
                    f"{match.group(0)} names a port this instance was not given "
                    f"(have: {', '.join(sorted(port_by_name)) or 'none'})"
                )
            return str(port_by_name[name])
        if kind == _COPY_PLACEHOLDER_KIND:
            if name not in copy_by_key:
                raise InstanceError(
                    f"{match.group(0)} names a copy this instance was not given "
                    f"(have: {', '.join(sorted(copy_by_key)) or 'none'})"
                )
            return copy_by_key[name]
        if kind == _SCRATCH_PLACEHOLDER_KIND and name is None:
            return scratch_dir
        if kind == _HOST_PLACEHOLDER_KIND and name is None:
            return LOOPBACK_HOST
        return match.group(0)

    return _PLACEHOLDER_PATTERN.sub(fill, text)


def _inner_env(
    port_env_by_name: dict[str, str | None],
    port_by_name: dict[str, int],
    host_env: str | None,
    env_overrides: dict[str, str] | None,
    unset_env: Sequence[str],
    copy_by_key: dict[str, str],
    scratch_dir: str,
) -> dict[str, str]:
    """Build the child environment for the inner server: the ambient env with the
    isolating overrides applied (placeholders filled) and every named port
    injected. Shared by ``up`` (fresh boot) and ``refresh`` (re-boot on the same
    ports)."""
    env = dict(os.environ)
    for key in unset_env:
        env.pop(key, None)
    for key, value in (env_overrides or {}).items():
        env[key] = substitute_placeholders(
            value, port_by_name, copy_by_key, scratch_dir
        )
    for name, port_env in port_env_by_name.items():
        if port_env is not None:
            env[port_env] = str(port_by_name[name])
    if host_env is not None:
        env[host_env] = LOOPBACK_HOST
    return env


def parse_env_assignments(assignments: Sequence[str]) -> dict[str, str]:
    """Parse ``NAME=VALUE`` strings into a dict. Raises on a missing ``=``."""
    parsed: dict[str, str] = {}
    for item in assignments:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise InstanceError(f"--env expects NAME=VALUE, got {item!r}")
        parsed[name] = value
    return parsed


def parse_port_envs(
    port_envs: Sequence[str], port_names: Sequence[str] = ()
) -> dict[str, str | None]:
    """Parse the ``--port-env`` and ``--port`` values into port name -> env var (None for a bare port).

    A bare ``ENVVAR`` is the ``main`` port; ``<name>=ENVVAR`` names another; a ``--port``
    name is a port carried by no env var. There must be exactly one ``main``: it is the
    port the health probe reaches.
    """
    parsed: dict[str, str | None] = {}
    for item in port_envs:
        name, sep, env_var = item.partition("=")
        if not sep:
            name, env_var = MAIN_PORT_NAME, item
        if not name or not env_var:
            raise InstanceError(
                f"--port-env expects ENVVAR or <name>=ENVVAR, got {item!r}"
            )
        if name in parsed:
            raise InstanceError(f"--port-env names the port {name!r} twice")
        parsed[name] = env_var
    for name in port_names:
        if not name:
            raise InstanceError("--port expects a port name")
        if name in parsed:
            raise InstanceError(f"--port names the port {name!r} twice")
        parsed[name] = None
    if MAIN_PORT_NAME not in parsed:
        raise InstanceError(
            f"--port-env or --port must name the {MAIN_PORT_NAME!r} port"
        )
    return parsed


def parse_copy_assignments(assignments: Sequence[str]) -> dict[str, str]:
    """Parse ``KEY=SOURCE`` strings into copy key -> source directory."""
    parsed: dict[str, str] = {}
    for item in assignments:
        key, sep, source = item.partition("=")
        if not sep or not key or not source:
            raise InstanceError(f"--copy expects KEY=SOURCE, got {item!r}")
        if key in parsed:
            raise InstanceError(f"--copy names the key {key!r} twice")
        parsed[key] = source
    return parsed


def main_checkout_of_linked_worktree(repo_root: Path) -> Path | None:
    """The checkout the linked git worktree at ``repo_root`` was added from, or None when
    ``repo_root`` is not a linked worktree.

    The user's data, secrets, and app registry live only in that main checkout: a
    worktree has its own ``data/``, which nothing in the workspace reads.
    """
    main_checkout = run_in_background.main_checkout(repo_root)
    return None if main_checkout == repo_root else main_checkout


def refuses_registering_from_a_worktree(
    repo_root: Path, verb: str, alternative: str
) -> bool:
    """Whether ``repo_root`` is in a linked worktree, saying why a registration from it is refused."""
    main_checkout = main_checkout_of_linked_worktree(repo_root)
    if main_checkout is None:
        return False
    sys.stderr.write(
        f"{verb}: {repo_root} is a git worktree of {main_checkout}, so a window registered "
        f"from here would go into {forward_port.apps_file(repo_root)}, which the workspace "
        f"never reads, and nobody could open it. Pass --repo-root {main_checkout} to "
        f"show it to the user{alternative}.\n"
    )
    return True


def _make_copies(
    repo_root: Path,
    state_dir: Path,
    copy_sources: dict[str, str],
    free_space: Callable[[Path], int],
) -> dict[str, str]:
    """Copy each source directory into the instance's scratch space; return key -> copy path.

    A relative source is the live checkout's, even when ``repo_root`` is a worktree:
    an instance booted to exercise a worktree's code still runs over the user's data.
    A source that does not exist yet (an app that has never written its store) becomes
    an empty directory rather than an error: the instance creates what it needs there,
    exactly as the live app would on its first run. A copy that would not fit on the
    disk is refused before it is written.
    """
    copy_root = run_in_background.main_checkout(repo_root)
    copy_by_key: dict[str, str] = {}
    for key, source in copy_sources.items():
        source_path = Path(source)
        if not source_path.is_absolute():
            source_path = copy_root / source_path
        destination = state_dir / COPIES_DIRNAME / key
        if source_path.is_dir():
            try:
                copy_tree_checked(source_path, destination, free_space)
            except InstanceError as exc:
                raise InstanceError(f"--copy {key}={source}: {exc}") from exc
        else:
            sys.stderr.write(
                f"note: --copy {key}={source}: {source_path} is not a directory; "
                f"the instance gets an empty {destination} instead.\n"
            )
            destination.mkdir(parents=True, exist_ok=True)
        copy_by_key[key] = str(destination)
    return copy_by_key


def _append_boot_marker(log_path: Path, name: str) -> None:
    """Record a boot boundary in the shared log, immediately before a spawn.

    Best-effort: an unwritable log must not stop the instance from booting; the
    excerpt then simply falls back to the whole file, as it did before.
    """
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as handle:
            handle.write(f"{_BOOT_MARKER_PREFIX}{name} {stamp} =====\n")
    except OSError:
        pass


def _lines_since_last_boot(lines: Sequence[str]) -> list[str]:
    """Only the lines written since the most recent boot marker.

    Every line before it belongs to a process that has already exited, and quoting
    those is worse than quoting nothing: an agent cannot tell the two apart, so it
    reads a stale traceback as the current failure.
    """
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith(_BOOT_MARKER_PREFIX):
            return list(lines[index + 1 :])
    return list(lines)


def _log_excerpt(
    log_path: Path,
    display_path: Path | None = None,
    max_lines: int = _LOG_EXCERPT_LINES,
) -> str:
    """Return the last ``max_lines`` this boot wrote, formatted for stderr.

    A failed boot's cause is usually in this log, and the caller is an agent
    reading our stderr -- quoting the tail inline turns "it did not become
    healthy" into an actionable message instead of a pointer to a file it has to
    remember to go read. An empty excerpt is itself the diagnosis when the boot
    hung: the new process wrote nothing at all.

    ``display_path`` is what the message points the reader at, which is not always
    where the lines came from: a failed ``up`` deletes the instance's state
    directory, so it names the copy kept outside it. Best-effort: an unreadable
    log just yields a note.
    """
    named = display_path if display_path is not None else log_path
    try:
        lines = log_path.read_text(errors="replace").splitlines()
    except OSError as exc:
        return f"  (could not read {log_path}: {exc})\n"
    tail = _lines_since_last_boot(lines)[-max_lines:]
    if not tail:
        return f"  ({named} holds no output from this boot)\n"
    body = "".join(f"  | {line}\n" for line in tail)
    return f"  last {len(tail)} line(s) of {named}:\n{body}"


def _preserve_failed_log(repo_root: Path, name: str, log_path: Path) -> Path | None:
    """Copy a failed boot's log out of the state dir before that dir is removed.

    Returns where it landed, or None if there was nothing to copy -- in which case
    the caller falls back to naming the original path, which is all it ever had.
    """
    destination = repo_root / STATE_ROOT / f"{name}{FAILED_LOG_SUFFIX}"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(log_path, destination)
    except OSError:
        return None
    return destination


def _banded(repo_root: Path, command: Sequence[str]) -> list[str]:
    """Prefix ``command`` with the service-band tagger, when the repo ships one.

    The tagger sets its own ``oom_score_adj`` and then ``exec``s, so the band is
    inherited by everything the command spawns and the argv is otherwise
    untouched. When the tagger is not there (a caller whose ``--repo-root`` is not
    a workspace checkout), the command launches exactly as it did before -- an
    untagged instance is a far smaller problem than one that cannot start.
    """
    tagger = repo_root / _OOM_TAG_SCRIPT
    if not tagger.is_file():
        return list(command)
    return [sys.executable, str(tagger), _OOM_SERVICE_KEY, *command]


def _state_dir(repo_root: Path, name: str) -> Path:
    return repo_root / STATE_ROOT / name


def _state_path(repo_root: Path, name: str) -> Path:
    return _state_dir(repo_root, name) / STATE_FILENAME


def _register_service(
    registry: Registry,
    repo_root: Path,
    service_name: str,
    port: int,
    what: str,
    *,
    internal: bool = False,
    display_name: str | None = None,
    theming_mode: str | None = None,
    title_bar: str | None = None,
) -> None:
    try:
        registry.register(
            repo_root,
            service_name,
            f"http://localhost:{port}",
            internal=internal,
            display_name=display_name,
            theming_mode=theming_mode,
            title_bar=title_bar,
        )
    except forward_port.RegistryError as exc:
        raise InstanceError(f"{what} failed: {exc}") from exc


def _kill_process_group_and_wait(
    runner: Runner, pid: int, sleeper: Callable[[float], None]
) -> bool:
    """SIGTERM, wait, then SIGKILL and wait again. True once the group is gone.

    The situation a teardown is reached in is often precisely a wedged instance, so
    "asked it to stop" is not the same as "it stopped": a server that traps SIGTERM
    keeps its port bound and keeps serving, and the state file naming its pid is
    about to be deleted. Only a process that survives SIGKILL is genuinely beyond
    reach (stuck in an uninterruptible kernel wait), and that is what False means.
    """
    runner.kill_process_group(pid, signal.SIGTERM)
    if _wait_process_gone(runner, pid, _STOP_ATTEMPTS, _STOP_INTERVAL_SECONDS, sleeper):
        return True
    runner.kill_process_group(pid, signal.SIGKILL)
    return _wait_process_gone(
        runner, pid, _KILL_ATTEMPTS, _KILL_INTERVAL_SECONDS, sleeper
    )


def _teardown(
    repo_root: Path,
    runner: Runner,
    registry: Registry,
    *,
    pids: Sequence[int],
    services: Sequence[str],
    sleeper: Callable[[float], None] = time.sleep,
) -> list[int]:
    """Tear down whatever ``up`` set up; return the pids that would not die.

    Order: kill every detached server (by process group, escalating to SIGKILL),
    then deregister every registered service so the workspace stops routing at a
    dead port. Deregistration runs for every service regardless, a failure only
    warning, so partial state still fully unwinds and re-runs are no-ops -- but a surviving
    process is reported rather than swallowed, because the caller must not delete
    the record of a pid and port that are still in use.
    """
    survivors = [
        pid for pid in pids if not _kill_process_group_and_wait(runner, pid, sleeper)
    ]
    for service in services:
        try:
            registry.remove(repo_root, service)
        except (forward_port.RegistryError, OSError) as exc:
            sys.stderr.write(
                f"warning: could not deregister service '{service}': {exc}\n"
            )
    return survivors


def _pids_still_ours(state: dict, runner: Runner) -> list[int]:
    """The pids ``state`` records, less any no longer the process it started.

    A state that records ``pid_starts`` (a frame's, which outlives restarts) can name a
    pid a reboot or a restore into a new container has handed to an unrelated process
    group; signalling that group would kill it. So a pid whose recorded start time is
    known and no longer matches is dropped; a pid with none recorded is kept.
    """
    pids = state.get("pids") or []
    starts = state.get("pid_starts") or []
    ours: list[int] = []
    for index, pid in enumerate(pids):
        recorded = starts[index] if index < len(starts) else ""
        if recorded and runner.process_start_time(pid) != recorded:
            sys.stderr.write(
                f"note: pid {pid} is no longer the process this instance started (it "
                "exited, or the workspace restarted); leaving it alone.\n"
            )
            continue
        ours.append(pid)
    return ours


def _unwind_failed_boot(
    verb: str,
    exc: Exception,
    repo_root: Path,
    name: str,
    runner: Runner,
    registry: Registry,
    *,
    pids: Sequence[int],
    services: Sequence[str],
    sleeper: Callable[[float], None],
) -> None:
    """Report a failed ``verb``, tear down what it stood up, and remove its state directory.

    The log is copied out and quoted *before* the teardown removes the state
    directory it lives in, so the path the message names still exists when the
    agent goes to read the rest of it.
    """
    failed_log = getattr(exc, "log_path", None)
    excerpt = ""
    if failed_log is not None:
        preserved = _preserve_failed_log(repo_root, name, failed_log)
        excerpt = _log_excerpt(failed_log, preserved)
    sys.stderr.write(
        f"{verb} failed: {exc}\n{excerpt}tearing down partial instance...\n"
    )
    survivors = _teardown(
        repo_root, runner, registry, pids=pids, services=services, sleeper=sleeper
    )
    if survivors:
        sys.stderr.write(
            f"warning: pid(s) {', '.join(str(pid) for pid in survivors)} survived "
            "SIGKILL and may still hold their port.\n"
        )
    shutil.rmtree(_state_dir(repo_root, name), ignore_errors=True)


def phase_record_path(repo_root: Path, name: str) -> Path:
    """Where the phase of the frame of instance ``name`` is recorded, while it shows anything but its page and
    answers."""
    return _state_dir(repo_root, name) / PHASE_RECORD_FILENAME


def _wrapper_args(
    repo_root: Path,
    name: str,
    inner_service: str,
    title: str,
    inner_path: str,
    kind: FrameKind,
    chat_id: str | None,
) -> list[str]:
    """The preview wrapper's argv for framing ``inner_service`` (read from ``repo_root``'s app registry) as ``title``,
    a frame of ``kind`` whose answers act on ``chat_id`` (none without one), for the instance ``name``."""
    return [
        "--phase-record",
        str(phase_record_path(repo_root, name)),
        "--apps-file",
        str(forward_port.apps_file(repo_root)),
        "--inner-service",
        inner_service,
        "--title",
        title,
        "--inner-path",
        inner_path,
        "--kind",
        kind,
        *(["--chat-id", chat_id] if chat_id else []),
    ]


def _boot_wrapper(
    repo_root: Path,
    name: str,
    log_path: Path,
    wrapper_args: Sequence[str],
    pids: list[int],
    *,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None],
    port: int | None = None,
) -> int:
    """Boot the preview frame with ``wrapper_args`` and wait for it; return its port.

    It takes ``port`` when given (a frame re-booted where it was), else a free one. Its
    pid is appended to ``pids`` as soon as it is spawned, so a caller's teardown
    reaches it when the health wait fails.
    """
    wrapper_port = port if port is not None else find_free_port()
    _append_boot_marker(log_path, name)
    pids.append(
        spawner.spawn_detached(
            _banded(
                repo_root,
                [
                    sys.executable,
                    str(WRAPPER_SCRIPT),
                    "--port",
                    str(wrapper_port),
                    *wrapper_args,
                ],
            ),
            cwd=str(repo_root),
            env=dict(os.environ),
            log_path=str(log_path),
        )
    )
    wrapper_probe = wait_healthy(
        http,
        f"http://{LOOPBACK_HOST}:{wrapper_port}/",
        _HEALTH_ATTEMPTS,
        _HEALTH_INTERVAL_SECONDS,
        sleeper,
    )
    if not wrapper_probe.is_healthy:
        raise InstanceError(
            f"preview wrapper did not become healthy on port {wrapper_port}\n"
            f"{wrapper_probe.describe()}",
            log_path=log_path,
        )
    return wrapper_port


def up(
    name: str,
    command: Sequence[str],
    cwd: str,
    repo_root: Path,
    *,
    port_env_by_name: dict[str, str | None],
    host_env: str | None = None,
    env_overrides: dict[str, str] | None = None,
    unset_env: Sequence[str] = (),
    copy_sources: dict[str, str] | None = None,
    health_path: str = "/",
    service_name: str | None = None,
    preview_service_name: str | None = None,
    preview_title: str | None = None,
    preview_kind: FrameKind = FrameKind.CHANGE,
    preview_chat_id: str | None = None,
    inner_path: str = "/",
    theming_mode: str | None = None,
    project: str | None = None,
    runner: Runner,
    registry: Registry,
    http: HttpClient,
    spawner: Spawner,
    venv_linker: VenvLinker,
    sleeper: Callable[[float], None] = time.sleep,
    free_space: Callable[[Path], int] = free_bytes,
) -> int:
    """Boot an isolated instance of a service; optionally register + wrap it.

    Picks a free port per name in ``port_env_by_name`` and injects each into its
    env var (and ``host_env`` when given) on top of ``env_overrides`` /
    ``unset_env``, copies every ``copy_sources`` directory into the instance's
    scratch space, fills the placeholders in ``command`` and the env values,
    launches ``command`` from ``cwd`` detached, and waits for ``health_path`` on
    the ``main`` port to serve 200. With ``service_name`` it also registers the
    instance as a service (served at its own origin); with the preview names +
    title it additionally boots the labeled wrapper frame, opening the inner
    service at ``inner_path``, as a frame of ``preview_kind`` whose answers act on
    ``preview_chat_id``, registered under the window title for ``preview_title``;
    a UI sketch's wrapper registers internal, as ``frame``'s does. ``theming_mode`` is the served app's ``[theming]``
    mode, recorded on the inner service's row so the workspace themes it as it
    would the app. ``project`` names a standalone project, relative to ``cwd``, that
    ``command`` boots from: its venv is linked before each boot and ``command`` runs
    behind ``project_launcher``. A ``service_name`` from a ``repo_root`` that is a
    linked git worktree is refused before anything boots.

    On any failure the partial state is torn down and 1 is returned. On success a
    state file records the servers + services so ``down`` can find them later.
    """
    if not command:
        sys.stderr.write("up: no launch command given (pass it after `--`).\n")
        return 1
    if not Path(cwd).is_dir():
        sys.stderr.write(f"up: --cwd {cwd} is not a directory.\n")
        return 1
    preview_requested = preview_title is not None or preview_service_name is not None
    if preview_requested and not (
        preview_title and preview_service_name and service_name
    ):
        sys.stderr.write(
            "up: a preview needs --service-name, --preview-service-name, and "
            "--preview-title together.\n"
        )
        return 1
    if preview_requested and not inner_path.startswith("/"):
        # The wrapper refuses such a path at once, and the health wait would
        # spend its whole budget on the dead wrapper before saying so.
        sys.stderr.write(f"up: --inner-path must start with '/', got {inner_path!r}.\n")
        return 1
    if not preview_requested and preview_kind is not FrameKind.CHANGE:
        sys.stderr.write(
            "up: --preview-kind labels a preview frame, which needs "
            "--preview-service-name and --preview-title.\n"
        )
        return 1
    if service_name is not None and refuses_registering_from_a_worktree(
        repo_root,
        "up",
        ", keeping --cwd on the code to run, or drop --service-name for an instance "
        "only you reach on its loopback port",
    ):
        return 1
    if not _link_project_venv(venv_linker, cwd, project, "up"):
        return 1
    if project is not None:
        command = [*project_launcher(project), *command]

    # Clear any stale instance for this name first so a re-run is clean. Booting
    # over one that could not be cleared would leave the old server holding its
    # port with nothing left recording its pid, so refuse instead. Its windows stay
    # open: the new instance registers the same names, so they show it.
    if (
        _tear_down_instance(
            name, repo_root, runner=runner, registry=registry, sleeper=sleeper
        )
        != 0
    ):
        sys.stderr.write(
            f"up: refusing to boot '{name}' over an instance that could not be "
            f"cleared (see above). Resolve it, or remove "
            f"{_state_dir(repo_root, name)} to start fresh.\n"
        )
        return 1

    state_dir = _state_dir(repo_root, name)
    inner_log_path = state_dir / INNER_LOG_FILENAME
    wrapper_log_path = state_dir / WRAPPER_LOG_FILENAME
    state_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = state_dir / SCRATCH_DIRNAME
    scratch_dir.mkdir(parents=True, exist_ok=True)

    # Track what has been stood up so teardown unwinds exactly the partial state
    # on any failure (each server/service is appended right after it is created).
    pids: list[int] = []
    services: list[str] = []
    try:
        # 1. Give the instance its ports and copies, fill the placeholders, and boot
        #    it with the isolating env overrides.
        port_by_name = {port_name: find_free_port() for port_name in port_env_by_name}
        inner_port = port_by_name[MAIN_PORT_NAME]
        copy_by_key = _make_copies(repo_root, state_dir, copy_sources or {}, free_space)
        resolved_command = [
            substitute_placeholders(part, port_by_name, copy_by_key, str(scratch_dir))
            for part in command
        ]
        env = _inner_env(
            port_env_by_name,
            port_by_name,
            host_env,
            env_overrides,
            unset_env,
            copy_by_key,
            str(scratch_dir),
        )
        _append_boot_marker(inner_log_path, name)
        pids.append(
            spawner.spawn_detached(
                _banded(repo_root, resolved_command),
                cwd=cwd,
                env=env,
                log_path=str(inner_log_path),
            )
        )
        inner_url = f"http://{LOOPBACK_HOST}:{inner_port}"
        probe = wait_healthy(
            http,
            f"{inner_url}{health_path}",
            _HEALTH_ATTEMPTS,
            _HEALTH_INTERVAL_SECONDS,
            sleeper,
        )
        if not probe.is_healthy:
            raise InstanceError(
                f"instance did not become healthy on port {inner_port}\n"
                f"{probe.describe()}",
                log_path=inner_log_path,
            )

        # 2. Register it as a service (own browser origin), if asked.
        if service_name is not None:
            _register_service(
                registry,
                repo_root,
                service_name,
                inner_port,
                "forward_port register",
                # Wrapped, the frame is the surface and the inner origin serves the
                # same page unmarked; unwrapped, the inner origin is the surface.
                internal=preview_requested,
                theming_mode=theming_mode,
            )
            services.append(service_name)

        # 3. Wrap it in a labeled preview frame, if asked.
        wrapper_port: int | None = None
        if preview_requested:
            # Validated up front: a preview implies all three names are set. Re-assert
            # so the invariant is explicit (and the types narrow from ``str | None``).
            assert (
                service_name is not None
                and preview_service_name is not None
                and preview_title is not None
            )
            wrapper_port = _boot_wrapper(
                repo_root,
                name,
                wrapper_log_path,
                _wrapper_args(
                    repo_root,
                    name,
                    service_name,
                    preview_title,
                    inner_path,
                    preview_kind,
                    preview_chat_id,
                ),
                pids,
                http=http,
                spawner=spawner,
                sleeper=sleeper,
            )
            _register_service(
                registry,
                repo_root,
                preview_service_name,
                wrapper_port,
                "forward_port register (wrapper)",
                internal=preview_kind is FrameKind.MOCK,
                display_name=frame_window_title(preview_kind, preview_title),
                title_bar=FRAME_TITLE_BAR,
            )
            services.append(preview_service_name)

        state = {
            "name": name,
            "cwd": str(cwd),
            "inner_port": inner_port,
            "ports": port_by_name,
            "copies": copy_by_key,
            "scratch": str(scratch_dir),
            "wrapper_port": wrapper_port,
            "inner_path": inner_path if preview_requested else None,
            "pids": pids,
            "services": services,
            "inner_log": str(inner_log_path),
            "wrapper_log": str(wrapper_log_path) if preview_requested else None,
            # The rest of the recipe to re-boot the inner server (pids[0]) on the
            # same ports, so ``refresh`` can replay it without re-passing any of
            # it. Only what the keys above do not already record -- refresh reads
            # ``cwd`` / ``ports`` / ``copies`` / ``scratch`` / ``inner_log`` from
            # the top level, so there is one spelling of each fact. The command
            # is recorded as resolved: the ports and copies it names do not move
            # between boots. The inner server is always the first spawn, so
            # pids[0] is the one refresh cycles; the wrapper (pids[1], if any) is
            # left running.
            "inner": {
                "command": resolved_command,
                "port_env_by_name": dict(port_env_by_name),
                "host_env": host_env,
                "env_overrides": dict(env_overrides or {}),
                "unset_env": list(unset_env),
                "health_path": health_path,
                "project": project,
            },
        }
        _state_path(repo_root, name).write_text(json.dumps(state, indent=2))
    except (InstanceError, OSError) as exc:
        # OSError too: a boot can fail by raising rather than exiting non-zero -- a
        # missing ``uv`` binary surfaces as FileNotFoundError, and find_free_port
        # can raise a socket OSError. Either way a server may already be running,
        # so teardown must run.
        _unwind_failed_boot(
            "up",
            exc,
            repo_root,
            name,
            runner,
            registry,
            pids=pids,
            services=services,
            sleeper=sleeper,
        )
        return 1

    # What the caller needs on stdout: the preview's service name when
    # previewing (its browser origin is derived from the workspace host, which
    # is not knowable server-side -- open the window by service name, e.g. via
    # workspace-layout open), else the instance's own loopback URL.
    if preview_requested:
        sys.stdout.write(f"{preview_service_name}\n")
        sys.stderr.write(
            f"preview up: open the '{preview_service_name}' service window, e.g. "
            f"`uv run --no-sync workspace-layout open "
            f"{preview_service_name}` (serving {cwd} "
            f"on port {inner_port}, wrapped on port {wrapper_port}). Opening it "
            "puts it on the user's screen. Run "
            f"`uv run --no-sync {_SELF_HINT} refresh --name {name}` to pick up a later "
            f"edit on this same port, and `uv run --no-sync {_SELF_HINT} down --name "
            f"{name} --close-windows` to close its window and tear it down.\n"
        )
    else:
        sys.stdout.write(f"{inner_url}\n")
        sys.stderr.write(
            f"instance up: reach it at {inner_url} (serving {cwd}). Run "
            f"`uv run --no-sync {_SELF_HINT} down --name {name}` to tear it down.\n"
        )
    return 0


# The key under which a frame's state records what it was booted with.
FRAME_STATE_KEY = "frame"
# The key under which a frame's state records its wrapper's argv, which a re-frame compares to tell
# an unchanged frame from a changed one.
WRAPPER_ARGS_STATE_KEY = "wrapper_args"


def _unchanged_live_wrapper_port(
    previous: dict,
    ours: Sequence[int],
    wrapper_args: Sequence[str],
    record: FrameRecord,
    runner: Runner,
    http: HttpClient,
) -> int | None:
    """The port of the wrapper ``previous`` records when it was booted with ``wrapper_args`` as ``record`` and is
    still up and answering; None when the frame must be booted again.

    ``ours`` is what ``_pids_still_ours`` keeps of ``previous``'s pids. A state from before the argv
    was recorded, a pid a restart handed to another process, or a wrapper that does not answer all
    read as changed.
    """
    port = previous.get("wrapper_port")
    pids = previous.get("pids") or []
    if (
        previous.get(WRAPPER_ARGS_STATE_KEY) != list(wrapper_args)
        or previous.get(FRAME_STATE_KEY) != record._asdict()
        or port is None
        or not pids
    ):
        return None
    if list(ours) != pids or not all(runner.process_group_alive(pid) for pid in ours):
        return None
    probe = http.get(f"http://{LOOPBACK_HOST}:{int(port)}/", timeout=5.0)
    return int(port) if probe.is_healthy else None


class FrameRecord(NamedTuple):
    """What a frame was booted with, as ``frame()`` takes it: enough to boot it again unchanged."""

    inner_service: str
    frame_service_name: str
    title: str
    kind: FrameKind
    inner_path: str
    # The chat the frame's answer buttons act on; None for a frame booted without one.
    # Its default reads a record that has none (``read_frame``'s CLEANUP).
    chat_id: str | None = None


def read_frame(name: str, repo_root: Path) -> FrameRecord | None:
    """What the frame ``name`` was last booted with, or None when no frame by that name is recorded.

    Raises InstanceError when the state file is unreadable, or records an instance
    that is not a frame.
    """
    state_path = _state_path(repo_root, name)
    if not state_path.exists():
        return None
    try:
        recorded = json.loads(state_path.read_text())[FRAME_STATE_KEY]
        # CLEANUP: read the record whole, and drop ``chat_id``'s default, once update-self's
        # floor (the oldest release the app updates from) records every frame's ``chat_id``
        # and no ``note`` or ``display_name``: a frame left up across an update from an older
        # release holds those two keys and lacks ``chat_id``.
        fields = {key: recorded[key] for key in FrameRecord._fields if key in recorded}
        return FrameRecord(**{**fields, "kind": FrameKind(recorded["kind"])})
    except (json.JSONDecodeError, OSError, KeyError, TypeError, ValueError) as exc:
        raise InstanceError(f"{state_path} records no frame to read: {exc!r}") from exc


def _keep_frame_record(repo_root: Path, name: str, record: FrameRecord) -> None:
    """Leave a state for ``name`` holding only its frame record: nothing running, nothing registered."""
    state_path = _state_path(repo_root, name)
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(
                {
                    "name": name,
                    "pids": [],
                    "services": [],
                    FRAME_STATE_KEY: record._asdict(),
                },
                indent=2,
            )
        )
    except OSError as exc:
        sys.stderr.write(
            f"warning: could not keep the frame's record at {state_path}: {exc}; the "
            "next frame needs its page and chat passed again.\n"
        )


def frame(
    name: str,
    repo_root: Path,
    *,
    inner_service: str,
    frame_service_name: str,
    title: str,
    kind: FrameKind,
    inner_path: str = "/",
    chat_id: str | None = None,
    runner: Runner,
    registry: Registry,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Frame the already-registered ``inner_service`` in the labeled wrapper, booting nothing else.

    The motion ``up`` makes for a preview's frame, around a service something else
    runs (a live app's own supervisord program): the wrapper is booted as a frame of
    ``kind`` showing ``title`` (with ``chat_id``, the chat its answer buttons act on)
    and registered as ``frame_service_name`` under its window title (internal for a
    UI sketch, as ``up``'s sketch wrapper is: kept off the launcher, the desktop and
    every share surface, and opened only by name), and the inner service's
    registration is left alone. Re-running it with nothing changed (after the framed
    app restarts) leaves a wrapper that is still up and answering as it is, since a
    restart of it would show an open window the shell's "not running" placeholder
    until the shell next probes it. Re-running it with something changed (a changed
    page, say) re-boots the wrapper on the port it had, so its registration -- and the
    origin an open window shows it at -- stays put; when another process has taken
    that port, the wrapper boots on a fresh one and its row is re-pointed there.
    ``down`` with the same ``name`` kills the wrapper and deregisters it, and never
    touches the inner service.

    Returns 1 on failure. A failed boot is torn down, a re-frame's row deregistered
    with it; a failed re-frame keeps only its record (``read_frame``), so a later
    call can boot it again on a fresh port without being told its page. An inner
    path without a leading ``/``, a ``repo_root`` that is a linked git worktree, an
    unreadable state file, or a previous wrapper that survives SIGKILL is refused
    before anything changes, leaving a previous frame as it was; so is an unchanged
    frame left running whose row could not be registered again.
    """
    if not inner_path.startswith("/"):
        sys.stderr.write(
            f"frame: the inner path must start with '/', got {inner_path!r}.\n"
        )
        return 1
    if refuses_registering_from_a_worktree(repo_root, "frame", ""):
        return 1
    state_path = _state_path(repo_root, name)
    wrapper_args = _wrapper_args(
        repo_root, name, inner_service, title, inner_path, kind, chat_id
    )
    record = FrameRecord(
        inner_service=inner_service,
        frame_service_name=frame_service_name,
        title=title,
        kind=kind,
        inner_path=inner_path,
        chat_id=chat_id,
    )
    previous_port: int | None = None
    has_row = False
    is_reframe = state_path.exists()
    if is_reframe:
        try:
            previous = json.loads(state_path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            sys.stderr.write(f"error: could not read frame state {state_path}: {exc}\n")
            return 1
        ours = _pids_still_ours(previous, runner)
        live_port = _unchanged_live_wrapper_port(
            previous, ours, wrapper_args, record, runner, http
        )
        if live_port is not None:
            try:
                _register_service(
                    registry,
                    repo_root,
                    frame_service_name,
                    live_port,
                    "forward_port register (frame)",
                    internal=kind is FrameKind.MOCK,
                    display_name=frame_window_title(kind, title),
                    title_bar=FRAME_TITLE_BAR,
                )
            except InstanceError as exc:
                sys.stderr.write(f"frame: {exc}\n")
                return 1
            sys.stderr.write(
                f"frame up: '{frame_service_name}' already frames '{inner_service}' "
                f"unchanged (wrapper on port {live_port}); left it running.\n"
            )
            return 0
        survivors = _teardown(
            repo_root,
            runner,
            registry,
            pids=ours,
            services=[],
            sleeper=sleeper,
        )
        if survivors:
            sys.stderr.write(
                f"frame: the previous wrapper (pid(s) "
                f"{', '.join(str(pid) for pid in survivors)}) survived SIGKILL; keeping "
                f"{state_path} so it stays findable.\n"
            )
            return 1
        previous_port = previous.get("wrapper_port")
        has_row = previous_port is not None
        # After a reboot the port can be another server's, which would answer the
        # health probe in place of a wrapper that could not bind it.
        if previous_port is not None and not _port_is_free(previous_port):
            sys.stderr.write(
                f"note: the frame's port {previous_port} is held by another process; "
                "booting the frame on a fresh port.\n"
            )
            previous_port = None

    state_dir = _state_dir(repo_root, name)
    wrapper_log_path = state_dir / WRAPPER_LOG_FILENAME
    state_dir.mkdir(parents=True, exist_ok=True)
    pids: list[int] = []
    # Counted as registered from the start when re-framing a frame that had a port: its
    # row is already there, and a failed re-boot must not leave it routing at a dead port.
    services: list[str] = [frame_service_name] if has_row else []
    try:
        wrapper_port = _boot_wrapper(
            repo_root,
            name,
            wrapper_log_path,
            wrapper_args,
            pids,
            http=http,
            spawner=spawner,
            sleeper=sleeper,
            port=previous_port,
        )
        _register_service(
            registry,
            repo_root,
            frame_service_name,
            wrapper_port,
            "forward_port register (frame)",
            internal=kind is FrameKind.MOCK,
            display_name=frame_window_title(kind, title),
            title_bar=FRAME_TITLE_BAR,
        )
        if frame_service_name not in services:
            services.append(frame_service_name)
        state = {
            "name": name,
            "wrapper_port": wrapper_port,
            "pids": pids,
            "pid_starts": [runner.process_start_time(pid) for pid in pids],
            "services": services,
            "wrapper_log": str(wrapper_log_path),
            WRAPPER_ARGS_STATE_KEY: wrapper_args,
            FRAME_STATE_KEY: record._asdict(),
        }
        state_path.write_text(json.dumps(state, indent=2))
    except (InstanceError, OSError) as exc:
        _unwind_failed_boot(
            "frame",
            exc,
            repo_root,
            name,
            runner,
            registry,
            pids=pids,
            services=services,
            sleeper=sleeper,
        )
        if is_reframe:
            _keep_frame_record(repo_root, name, record)
        return 1
    sys.stderr.write(
        f"frame up: '{frame_service_name}' frames '{inner_service}' (wrapper on port "
        f"{wrapper_port}).\n"
    )
    return 0


def down(
    name: str,
    repo_root: Path,
    *,
    runner: Runner,
    registry: Registry,
    desktops: Desktops,
    close_windows: bool = False,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Tear down the instance for ``name`` as ``_tear_down_instance`` does, unless a window still shows it.

    A window on the user's desktops showing one of its services would be left on a
    dead server, so with one open this refuses and changes nothing, unless
    ``close_windows``, which closes them first; a window that cannot be closed
    refuses the same way. When the desktops cannot be read, no window is known to
    show it, and the teardown goes ahead with a warning.
    """
    shown_apps = _apps_its_windows_show(repo_root, name)
    if shown_apps and _close_windows_or_refuse(
        name, shown_apps, desktops, close_windows=close_windows
    ):
        return 1
    return _tear_down_instance(
        name, repo_root, runner=runner, registry=registry, sleeper=sleeper
    )


def _apps_its_windows_show(repo_root: Path, name: str) -> list[str]:
    """The apps a window of the instance ``name`` shows: the services its state records, and a recorded frame's own.

    A frame whose re-frame failed is kept as a record alone, registered as nothing,
    while a window opened on it can still be up. Empty without a readable state, which
    ``_tear_down_instance`` reports.
    """
    try:
        state = json.loads(_state_path(repo_root, name).read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(state, dict):
        return []
    apps = [str(service) for service in state.get("services") or []]
    frame_record = state.get(FRAME_STATE_KEY)
    if isinstance(frame_record, dict):
        frame_service_name = frame_record.get("frame_service_name")
        if isinstance(frame_service_name, str) and frame_service_name not in apps:
            apps.append(frame_service_name)
    return apps


def _close_windows_or_refuse(
    name: str, apps: Sequence[str], desktops: Desktops, *, close_windows: bool
) -> bool:
    """Close the windows showing ``apps`` when ``close_windows``; True while one stays open."""
    try:
        windows = desktops.windows_of(apps)
    except InstanceError as exc:
        sys.stderr.write(
            f"warning: could not check for windows showing '{name}' ({exc}); tearing "
            "it down regardless.\n"
        )
        return False
    if not windows:
        return False
    if not close_windows:
        listed = ", ".join(
            f"{window.window_id} ({window.app}, desktop {window.desktop_id})"
            for window in windows
        )
        sys.stderr.write(
            f"error: instance '{name}' is NOT torn down: window(s) {listed} still show "
            "it, and would be left on a dead server. Re-run with --close-windows to "
            "close them first (the user sees them close).\n"
        )
        return True
    for window in windows:
        try:
            desktops.close(window)
        except InstanceError as exc:
            sys.stderr.write(f"error: instance '{name}' is NOT torn down: {exc}\n")
            return True
    sys.stderr.write(f"closed {len(windows)} window(s) showing '{name}'.\n")
    return False


def _tear_down_instance(
    name: str,
    repo_root: Path,
    *,
    runner: Runner,
    registry: Registry,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Tear down the instance for ``name``: kill the server(s), deregister the
    service(s), delete the state directory.

    Idempotent: a missing state file is a no-op success, so this is safe to run to
    clean up after a successful test, a rejected preview, or a half-set-up
    instance.

    Returns 1 -- and keeps the state directory -- when the state file is
    unreadable, or when a recorded process is still alive after SIGKILL. Deleting
    the state on a survivor would be the worst outcome available: the file naming
    its pid and port is the only way anything could find it again, and the port
    stays bound either way, so the next ``up`` would silently take a different one.
    """
    state_path = _state_path(repo_root, name)
    if not state_path.exists():
        sys.stderr.write(f"no active instance for '{name}'; nothing to tear down.\n")
        return 0
    try:
        state = json.loads(state_path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        sys.stderr.write(f"error: could not read instance state {state_path}: {exc}\n")
        return 1
    pids = _pids_still_ours(state, runner)
    services = state.get("services") or []
    survivors = _teardown(
        repo_root, runner, registry, pids=pids, services=services, sleeper=sleeper
    )
    if survivors:
        sys.stderr.write(
            f"error: instance '{name}' is NOT torn down: pid(s) "
            f"{', '.join(str(pid) for pid in survivors)} are still alive after "
            f"SIGKILL and their port(s) are still bound. Keeping {state_path} so "
            "they stay findable; investigate those pids before re-running.\n"
        )
        return 1
    shutil.rmtree(_state_dir(repo_root, name), ignore_errors=True)
    sys.stderr.write(f"instance for '{name}' torn down.\n")
    return 0


def refresh(
    name: str,
    repo_root: Path,
    *,
    runner: Runner,
    http: HttpClient,
    spawner: Spawner,
    venv_linker: VenvLinker,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Re-boot the inner server of instance ``name`` on its existing port.

    This is the in-place update motion: the caller has rebuilt/edited the code the
    inner server runs from, and wants the live instance to pick it up *without*
    changing its port, tearing down the wrapper, or moving the user's window. We stop
    the inner server (``pids[0]``), wait for it to release its port, relaunch the
    exact command recorded at ``up`` time on the same port, and re-probe health.
    The wrapper (``pids[1]``, if any) and both service registrations are left
    untouched -- since the port is unchanged, they keep routing to the new
    process. The caller reloads the window's iframe itself (this never touches it),
    or, while a rebuild shows, ends the rebuild, which loads it in place.

    An instance booted from a standalone project has the project's venv linked
    again first.

    Returns 0 once the rebooted inner server is healthy; 1 if there is no
    refreshable instance, the project's venv could not be linked (the running
    server is left as it was), the old server survived SIGKILL, or the new one did
    not come up (in which case the preview window shows an error until the
    underlying build is fixed and refresh is retried -- but nothing else was
    disturbed).
    """
    state_path = _state_path(repo_root, name)
    if not state_path.exists():
        sys.stderr.write(
            f"no active instance for '{name}'; nothing to refresh (run `up` first).\n"
        )
        return 1
    try:
        state = json.loads(state_path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        sys.stderr.write(f"error: could not read instance state {state_path}: {exc}\n")
        return 1
    inner = state.get("inner")
    pids = list(state.get("pids") or [])
    if not inner or not pids:
        sys.stderr.write(
            f"instance '{name}' has no recorded inner-boot recipe; cannot refresh "
            "(tear it down and re-create it with `up`).\n"
        )
        return 1

    old_pid = int(pids[0])
    port = int(state["inner_port"])
    port_by_name = {
        str(port_name): int(value)
        for port_name, value in (state.get("ports") or {}).items()
    }
    copy_by_key = {
        str(key): str(value) for key, value in (state.get("copies") or {}).items()
    }
    scratch_dir = str(
        state.get("scratch") or _state_dir(repo_root, name) / SCRATCH_DIRNAME
    )
    inner_log = str(state["inner_log"])
    if not _link_project_venv(
        venv_linker, str(state["cwd"]), inner.get("project"), "refresh"
    ):
        return 1
    # 1. Stop the old inner server and wait for it to release the port. A live
    #    listening socket cannot be rebound, so we must not respawn until it is
    #    gone -- otherwise the new process fails to bind.
    if not _kill_process_group_and_wait(runner, old_pid, sleeper):
        sys.stderr.write(
            f"refresh: inner server pid {old_pid} survived SIGKILL; its port "
            f"{port} may still be held. Aborting rather than risk a bind clash.\n"
        )
        return 1

    # 2. Relaunch the recorded inner command on the SAME ports.
    try:
        env = _inner_env(
            inner["port_env_by_name"],
            port_by_name,
            inner.get("host_env"),
            inner.get("env_overrides") or {},
            inner.get("unset_env") or [],
            copy_by_key,
            scratch_dir,
        )
    except InstanceError as exc:
        sys.stderr.write(
            f"refresh: the recorded recipe for '{name}' cannot be replayed: {exc}\n"
        )
        return 1
    _append_boot_marker(Path(inner_log), name)
    try:
        new_pid = spawner.spawn_detached(
            _banded(repo_root, inner["command"]),
            cwd=str(state["cwd"]),
            env=env,
            log_path=inner_log,
        )
    except OSError as exc:
        sys.stderr.write(f"refresh: failed to relaunch the inner server: {exc}\n")
        return 1
    # Record the new pid *before* the health wait so ``down`` can still kill it
    # even if it never becomes healthy (no leaked server).
    pids[0] = new_pid
    state["pids"] = pids
    state_path.write_text(json.dumps(state, indent=2))

    probe = wait_healthy(
        http,
        f"http://{LOOPBACK_HOST}:{port}{inner['health_path']}",
        _HEALTH_ATTEMPTS,
        _HEALTH_INTERVAL_SECONDS,
        sleeper,
    )
    if not probe.is_healthy:
        sys.stderr.write(
            f"refresh: inner server did not become healthy on port {port} after "
            "reboot. The preview window will show an error until the underlying "
            "build boots; fix it and refresh again.\n"
            f"{probe.describe()}\n"
            f"{_log_excerpt(Path(inner_log))}"
        )
        return 1
    if recorded_phase(name, repo_root) is RecordedPhase.REBUILDING:
        sys.stderr.write(
            f"refresh: inner server for '{name}' rebooted on port {port}; the frame "
            "still shows the rebuild, so check the round on that port, then end the "
            "rebuild ('rebuilt') and the window loads it in place.\n"
        )
        return 0
    sys.stderr.write(
        f"refresh: inner server for '{name}' rebooted on port {port}; reload the "
        "window to see the current build.\n"
    )
    return 0


def record_phase(name: str, repo_root: Path, record: PhaseRecord) -> int:
    """Record the phase the frame of instance ``name`` shows from now until ``clear_phase``.

    Returns 1 when the instance has no frame up, or its state cannot be read.
    """
    state_path = _state_path(repo_root, name)
    try:
        state = json.loads(state_path.read_text())
    except FileNotFoundError:
        state = None
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"error: could not read instance state {state_path}: {exc}\n")
        return 1
    if not isinstance(state, dict) or state.get("wrapper_port") is None:
        sys.stderr.write(
            f"{record.phase.value}: '{name}' has no frame up to show it in.\n"
        )
        return 1
    write_phase_record(phase_record_path(repo_root, name), record)
    sys.stderr.write(
        f"{record.phase.value}: the '{name}' frame shows it until its phase is cleared.\n"
    )
    return 0


def mark_rebuilding(name: str, repo_root: Path, chat_id: str | None) -> int:
    """Record that what the frame of instance ``name`` shows is being rebuilt by the chat ``chat_id``.

    The frame's page puts a loading animation and "Rebuilding based on your feedback" in place of
    the framed page and its answers until ``clear_phase``, and shows the rebuild as
    stopped once ``chat_id`` goes idle before then. Returns as ``record_phase`` does.
    """
    return record_phase(
        name, repo_root, PhaseRecord(RecordedPhase.REBUILDING, chat_id=chat_id)
    )


def recorded_phase(name: str, repo_root: Path) -> RecordedPhase | None:
    """The phase recorded for the frame of instance ``name``; None while it shows its page and answers."""
    record = read_phase_record(phase_record_path(repo_root, name))
    return record.phase if record is not None else None


def clear_phase(name: str, repo_root: Path) -> bool:
    """Put the frame of instance ``name`` back to its page and answers, its page loading again in place after a
    rebuild or a finalizing; whether a phase was recorded."""
    try:
        phase_record_path(repo_root, name).unlink()
    except FileNotFoundError:
        return False
    return True


def _add_repo_root_arg(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--repo-root",
        default=".",
        help="Path to the repository root (default: current directory).",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Spin up an isolated, throwaway instance of a service on a spare port "
            "-- for the agent's own testing, or surfaced to the user as a preview."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    up_parser = subparsers.add_parser(
        "up", help="Boot an isolated instance (optionally as a previewable window)."
    )
    up_parser.add_argument(
        "--name",
        required=True,
        help="Short slug identifying this instance (names the state dir).",
    )
    up_parser.add_argument(
        "--cwd", required=True, help="Directory to launch the service from."
    )
    up_parser.add_argument(
        "--port-env",
        action="append",
        default=[],
        metavar="[NAME=]ENVVAR",
        help="Env var the service reads its port from; a free port is chosen and "
        "injected into it (e.g. SYSTEM_INTERFACE_PORT, MYSVC_PORT). A bare env var "
        "is the 'main' port (the one probed for health); repeat with NAME=ENVVAR "
        "for another named port, reachable as {port:NAME} in --env values and the "
        "launch argv.",
    )
    up_parser.add_argument(
        "--port",
        action="append",
        default=[],
        metavar="NAME",
        help="A named free port carried by no env var, reachable as {port:NAME} "
        "(repeatable); 'main' when no --port-env names it.",
    )
    up_parser.add_argument(
        "--host-env",
        default=None,
        help="Optional env var to set to 127.0.0.1 (for services that bind a "
        "configurable host, e.g. SYSTEM_INTERFACE_HOST).",
    )
    up_parser.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Env override for the instance (repeatable); e.g. point a *_DATA_DIR "
        "at a copy of the data made with --copy: --env MYSVC_DATA_DIR={copy:data}.",
    )
    up_parser.add_argument(
        "--unset-env",
        action="append",
        default=[],
        metavar="NAME",
        help="Env var to remove for the instance (repeatable).",
    )
    up_parser.add_argument(
        "--copy",
        action="append",
        default=[],
        metavar="KEY=SOURCE",
        help="Copy a directory (absolute, or relative to the live checkout, even from "
        "a git worktree) into the instance's "
        "scratch space on disk before boot (repeatable), refused if it would not fit; "
        "reachable as {copy:KEY} in --env values and the launch argv, and removed "
        "by 'down'. {scratch} names a fresh directory of the instance's own, and "
        "{host} the loopback host.",
    )
    up_parser.add_argument(
        "--health-path",
        default="/",
        help="Path polled for a 200 to decide the instance is up (default: /).",
    )
    up_parser.add_argument(
        "--service-name",
        default=None,
        help="Register the instance as a service under this name (needed to "
        "surface it as a window; the name becomes a hostname label, so it must be "
        "DNS-safe: lowercase letters/digits and single hyphens, no underscores, "
        "not starting with 'host-' or 'agent-'). Refused from a git worktree, whose "
        "registry the workspace never reads. Omit for a bare instance "
        "reached directly on its port.",
    )
    up_parser.add_argument(
        "--preview-service-name",
        default=None,
        help="Register the labeled preview-frame wrapper as this service (the window "
        "the user opens). Requires --service-name and --preview-title.",
    )
    up_parser.add_argument(
        "--preview-title",
        default=None,
        help="What the preview shows, named in its window title (e.g. 'Inbox' for "
        "'Preview: Inbox').",
    )
    up_parser.add_argument(
        "--theming-mode",
        default=None,
        help="The served app's [theming] mode, recorded on the inner service's registry row.",
    )
    up_parser.add_argument(
        "--inner-path",
        default="/",
        help="The path the preview frame opens the inner service on (default: /).",
    )
    up_parser.add_argument(
        "--preview-kind",
        type=FrameKind,
        choices=list(FrameKind),
        default=FrameKind.CHANGE,
        help="What the preview frame shows: 'change' (a proposed change to an app, "
        "the default; its confirming button says 'Looks good, apply it') or 'mock' (a UI "
        "sketch, not a finished app: 'Looks good', and its frame registers "
        "internal, on no launcher or share surface).",
    )
    up_parser.add_argument(
        "--project",
        default=None,
        help="Boot the launch argv from this standalone project's own venv (a user "
        "app, service or lib under system/, relative to --cwd): link it and sync it "
        "--locked, as its program does, then put its .venv/bin first on PATH so a "
        "bare script name in the launch argv resolves to its install.",
    )
    _add_repo_root_arg(up_parser)
    up_parser.add_argument(
        "launch",
        nargs=argparse.REMAINDER,
        help="The launch argv, after `--` (e.g. `-- .venv/bin/my-service`).",
    )

    down_parser = subparsers.add_parser(
        "down",
        help="Tear down an instance (kill the server(s), deregister service(s)). "
        "Idempotent.",
    )
    down_parser.add_argument("--name", required=True, help="The name passed to 'up'.")
    down_parser.add_argument(
        "--close-windows",
        action="store_true",
        help="Close the windows on the user's desktops that still show the instance "
        "first; without it, an open one refuses the teardown.",
    )
    _add_repo_root_arg(down_parser)

    refresh_parser = subparsers.add_parser(
        "refresh",
        help="Re-boot the inner server on its existing port (to pick up a rebuild "
        "/ edit) without changing the port, wrapper, or the user's window.",
    )
    refresh_parser.add_argument(
        "--name", required=True, help="The name passed to 'up'."
    )
    _add_repo_root_arg(refresh_parser)

    rebuilding_parser = subparsers.add_parser(
        "rebuilding",
        help="Show the instance's frame as being rebuilt (a loading animation and "
        "'Rebuilding based on your feedback' in place of the page and its answers) until 'rebuilt'.",
    )
    rebuilding_parser.add_argument(
        "--name", required=True, help="The name passed to 'up'."
    )
    _add_repo_root_arg(rebuilding_parser)

    rebuilt_parser = subparsers.add_parser(
        "rebuilt",
        help="End the rebuild: the frame loads its page again in place, with its answers.",
    )
    rebuilt_parser.add_argument(
        "--name", required=True, help="The name passed to 'up'."
    )
    _add_repo_root_arg(rebuilt_parser)

    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    if args.command == "up":
        # argparse.REMAINDER keeps a leading `--`; drop it so ``command`` is the
        # bare launch argv.
        launch = list(args.launch)
        if launch and launch[0] == "--":
            launch = launch[1:]
        try:
            env_overrides = parse_env_assignments(args.env)
            port_env_by_name = parse_port_envs(args.port_env, args.port)
            copy_sources = parse_copy_assignments(args.copy)
        except InstanceError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 1
        return up(
            args.name,
            launch,
            args.cwd,
            repo_root,
            port_env_by_name=port_env_by_name,
            host_env=args.host_env,
            env_overrides=env_overrides,
            unset_env=args.unset_env,
            copy_sources=copy_sources,
            health_path=args.health_path,
            service_name=args.service_name,
            preview_service_name=args.preview_service_name,
            preview_title=args.preview_title,
            preview_kind=args.preview_kind,
            preview_chat_id=chat_id_from_environment(),
            inner_path=args.inner_path,
            theming_mode=args.theming_mode,
            project=args.project,
            runner=Runner(),
            registry=Registry(),
            http=HttpClient(),
            spawner=Spawner(),
            venv_linker=VenvLinker(),
        )
    if args.command == "down":
        return down(
            args.name,
            repo_root,
            runner=Runner(),
            registry=Registry(),
            desktops=Desktops(),
            close_windows=args.close_windows,
        )
    if args.command == "refresh":
        return refresh(
            args.name,
            repo_root,
            runner=Runner(),
            http=HttpClient(),
            spawner=Spawner(),
            venv_linker=VenvLinker(),
        )
    if args.command == "rebuilding":
        return mark_rebuilding(args.name, repo_root, chat_id_from_environment())
    if args.command == "rebuilt":
        if not clear_phase(args.name, repo_root):
            sys.stderr.write(f"rebuilt: no rebuild of '{args.name}' was in progress.\n")
        return 0
    parser.error(f"unknown command: {args.command}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
