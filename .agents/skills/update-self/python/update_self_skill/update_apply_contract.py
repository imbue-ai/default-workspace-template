"""The machine-readable contract between an update apply and the things that read
it without importing this code: the Imbue Studio app (``run.json`` over ``mngr exec``),
the bootstrap package and the recovery cron (the apply marker), and the system
interface's staleness banner (the marker and the emergency record). Every path,
filename, phase, verdict and record shape lives here; a change to one is a
cross-repo contract change.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from update_self_skill.update_layout import PROVISIONER_SCRIPT

# The agent driving this apply -- recorded in the marker so recovery knows who
# to re-engage after an interruption.
ENV_DRI_AGENT = "MNGR_AGENT_NAME"

# A recurring chat's recurrence id, which tells one update from the next in the one Updates
# chat: the variable every agent of the recurrence carries it in, and the field the run record
# and the template's update dispatcher's last dispatch carry it under. The chat app keeps both names in
# system/apps/chat/imbue/chat/primitives.py, which this package cannot import, so a renaming
# changes both places.
ENV_RECURRENCE_ID = "MINDS_RECURRENCE_ID"

RECURRENCE_ID_FIELD = "recurrence_id"

# Machine state for an in-flight apply. The marker is what makes a hard kill
# detectable (boot-time recovery, the recovery cron, a concurrent apply's
# refusal); the snapshots directory holds the pre-apply copies the rollback
# restores from. Both under ``data/.state`` so they survive a container
# restart, which ``/tmp`` need not.
STATE_DIR_REL = "data/.state/update-apply"

MARKER_FILENAME = "marker.json"

SNAPSHOTS_DIRNAME = "snapshots"

# The run-status file: the whole machine-readable contract between an
# update-self pass and the Imbue Studio app. The lead records the run's start here
# (``run-status start``, once it holds the updating-workspace lease), the
# worker it hands the merge to (``run-status delegate``), each wait on the
# user and its clearing (``run-status hold`` / ``resume``), the chats and
# workers it paused for the apply (``run-status stop-chats`` / ``resume-chats``),
# and its one terminal verdict (``run-status verdict``); the apply mirrors its marker's
# phase and restamp in alongside. The app's poll reads this file over ``mngr
# exec`` together with the run's chat agent, and needs nothing else -- it never
# opens the marker, and a run recorded here is visible to it whoever launched
# the run. One file per workspace: a new run's ``start`` overwrites the
# previous run's record, which is exactly the app's model (the last run's
# outcome stands until a new run supersedes it). The lease is what keeps that
# single record honest, which is why the start waits for it -- and why a
# verdict is recorded against the agent recording it rather than against
# whatever name the file happens to carry.
RUN_STATUS_FILENAME = "run.json"

# The emergency record, written when a rollback could not put a healthy
# workspace back. The marker cannot carry this: it comes down on the emergency
# path (that exit is deliberate and fully reported, and re-running the same
# failed rollback from cron would not help), and the rollback has made the tree
# content match the pre-apply HEAD again -- so without a separate file the one
# state that most needs to speak is the one nothing can see.
EMERGENCY_FILENAME = "emergency.json"

# The provisioning-incomplete record, written when an update landed healthy
# but its provisioner run failed. A failed tool install leaves the tree and
# services consistent and re-running the provisioner is cheap and
# merge-independent, so it does not roll the whole release back -- but the
# gap must not be silent either: this record (the same durable shape as the
# emergency one) is what the skill reads to re-run the provisioner after the
# fix, and it comes down only when a provisioner run succeeds.
PROVISION_INCOMPLETE_FILENAME = "provision-incomplete.json"

# The kept rollback point of the last apply run with ``--keep-rollback-point``
# (the careful flow for a critical app): what it landed, what it touched, and the
# pre-apply copies it left in place. The shell reads it to raise the "recently
# updated" notice, and only a person closes it -- rolling back restores the
# copies; confirming drops the record, and the copies with it unless a rollback
# ran on the point (one that worked discarded them itself, one that failed kept
# them for an agent). Any later apply replaces it.
LAST_GOOD_FILENAME = "last-good.json"
# Held by a running ``rollback-last`` for its whole run and by ``confirm-last``, so
# a second rollback, or a confirm that would discard the copies, refuses.
ROLLBACK_LOCK_FILENAME = "rollback-last.lock"

# The apply's phases, recorded in the marker as each completes so an
# interrupted apply can be read (by recovery, and by the system interface's
# "an update was interrupted" banner) without guessing. The marker comes down
# at the apply's last rollback point -- once the live workspace is confirmed
# healthy on the merged tree -- so there is no phase past the restart: the
# post-success bookkeeping (ledger, env-converge) runs marker-free, because an
# interruption there must never read as an update worth rolling back.
#
# INVARIANT: the marker is on disk before anything that can disturb the live
# interface. The restart is the last phase, and every earlier phase works on
# the side (even the pre-flight boots the merged backend on its own port), so
# by the time the workspace's interface can stop answering, the marker has
# been present for the whole apply. The Imbue Studio app's misdiagnosis guard depends
# on exactly this ordering -- its stuck-edge probe reads the marker over
# ``mngr exec`` *after* an outage begins, and declines unattended recovery on
# finding it -- so a reordering that lets a service-disturbing step precede
# the marker write would silently break that guard.
PHASE_STARTED = "started"

PHASE_MERGED = "merged"

PHASE_SNAPSHOTTED = "snapshotted"

PHASE_REFRESHED = "environments_refreshed"

PHASE_PROVISIONED = "provisioned"

PHASE_BUILT = "frontend_built"

PHASE_RESTARTED = "restarted"


# ``recover --if-stale``'s default grace: how long a marker must have gone
# without an update (with its process dead) before the cron path rolls the
# apply back. Long enough that a DRI agent re-running the idempotent ``apply``
# right after a kill wins the race; short enough that a workspace does not sit
# half-applied for long when nobody is coming back.
DEFAULT_RECOVER_GRACE_SECONDS = 600.0


@dataclass
class SnapshotRecord:
    """One pre-apply copy: what was copied and where the copy lives.

    ``source`` is the original absolute path (the restore destination);
    ``copy`` the absolute path of the pre-apply copy. Restores are plain file
    copies back to ``source`` -- no network, no package manager.
    """

    name: str
    source: str
    copy: str


@dataclass
class VenvSwap:
    """The root venv's replacement: synced into a fresh target, then swapped in by link.

    ``previous`` is the target ``.venv`` linked to before the apply (``None`` when it was
    a real directory or missing), ``new`` the fresh target the merged tree is synced
    into, and ``aside`` where a real ``.venv`` directory is moved when the link replaces
    it. A rollback points the link back at ``previous`` (or moves ``aside`` back); a
    healthy apply deletes them.
    """

    previous: str | None
    new: str
    aside: str | None = None

    def to_payload(self) -> dict[str, str | None]:
        return {"previous": self.previous, "new": self.new, "aside": self.aside}

    @classmethod
    def from_payload(cls, raw: object) -> VenvSwap | None:
        if not isinstance(raw, dict) or not isinstance(raw.get("new"), str):
            return None
        previous = raw.get("previous")
        aside = raw.get("aside")
        return cls(
            previous=previous if isinstance(previous, str) else None,
            new=raw["new"],
            aside=aside if isinstance(aside, str) else None,
        )


@dataclass
class ApplyMarker:
    """The full-information record of an in-flight apply.

    Written before the merge lands and cleared on every exit path, so its
    presence *is* the interruption signal: boot-time recovery, the recovery
    cron, and the system interface's "an update was interrupted" banner all key
    off it, and a concurrent ``apply`` refuses to start while a live one
    exists. It carries everything a dependency-free rollback needs -- the
    rollback point, the snapshot manifest, whether the provisioner ran and
    whether the live service was restarted -- plus the DRI agent to re-engage
    afterwards.
    """

    dri_agent: str
    rollback_to: str
    merge_ref: str
    target_ref: str | None
    ff_only: bool
    # The worker's already-built bundles, by the app they belong to (every app's, or none).
    worker_bundles: dict[str, str] | None
    phase: str
    pid: int
    started_at: float
    updated_at: float
    provisioner_ran: bool = False
    live_service_restarted: bool = False
    # Whether a working frontend was being served when the apply began -- the
    # regression baseline the probes hold the apply to. Persisted so a resumed
    # apply keeps the original baseline rather than re-measuring a workspace
    # its own interrupted run may have broken. ``None`` = not yet measured.
    frontend_expected: bool | None = None
    snapshots: list[SnapshotRecord] = field(default_factory=list)
    # When each phase was reached (epoch seconds), so every apply yields
    # per-phase durations and an interrupted one names the phase it hung in.
    phase_timings: dict[str, float] = field(default_factory=dict)
    venv_swap: VenvSwap | None = None
    # The programs supervisord reported running just before the restart, which the
    # apply (or its rollback) starts again when the restart leaves them stopped.
    # ``None`` = not yet recorded.
    programs_started_before_restart: list[str] | None = None

    def to_json(self) -> str:
        payload = {
            "dri_agent": self.dri_agent,
            "rollback_to": self.rollback_to,
            "merge_ref": self.merge_ref,
            "target_ref": self.target_ref,
            "ff_only": self.ff_only,
            "worker_bundles": self.worker_bundles,
            "phase": self.phase,
            "pid": self.pid,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "provisioner_ran": self.provisioner_ran,
            "live_service_restarted": self.live_service_restarted,
            "frontend_expected": self.frontend_expected,
            "phase_timings": dict(self.phase_timings),
            "venv_swap": None
            if self.venv_swap is None
            else self.venv_swap.to_payload(),
            "programs_started_before_restart": self.programs_started_before_restart,
            "snapshots": [
                {"name": s.name, "source": s.source, "copy": s.copy}
                for s in self.snapshots
            ],
        }
        return json.dumps(payload, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "ApplyMarker":
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError(f"expected a JSON object, got {type(raw).__name__}")
        return cls(
            dri_agent=str(raw.get("dri_agent", "")),
            rollback_to=str(raw["rollback_to"]),
            merge_ref=str(raw["merge_ref"]),
            target_ref=raw.get("target_ref"),
            ff_only=bool(raw.get("ff_only", False)),
            worker_bundles=raw.get("worker_bundles"),
            phase=str(raw.get("phase", PHASE_STARTED)),
            pid=int(raw.get("pid", 0)),
            started_at=float(raw.get("started_at", 0.0)),
            updated_at=float(raw.get("updated_at", 0.0)),
            provisioner_ran=bool(raw.get("provisioner_ran", False)),
            live_service_restarted=bool(raw.get("live_service_restarted", False)),
            frontend_expected=raw.get("frontend_expected"),
            phase_timings={
                str(phase): float(at)
                for phase, at in (raw.get("phase_timings") or {}).items()
            },
            snapshots=[
                SnapshotRecord(
                    name=str(s["name"]), source=str(s["source"]), copy=str(s["copy"])
                )
                for s in raw.get("snapshots", [])
            ],
            venv_swap=VenvSwap.from_payload(raw.get("venv_swap")),
            programs_started_before_restart=_optional_names(
                raw.get("programs_started_before_restart")
            ),
        )


def _optional_names(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [str(name) for name in value]


@dataclass
class LastGoodRecord:
    """The rollback point an apply kept for the user to confirm or take back.

    ``merge_sha`` is the merge the apply landed and ``rollback_to`` the tree it
    landed on; ``programs`` are the supervisord programs a rollback restarts (the
    touched critical apps', the shell's included, and those the harden pass's scope
    names for its other apps and services, except one the merge added, which a
    rollback removes) and ``apps`` the app names the shell raises the notice on, an
    added app included. ``unrestarted`` names the pass's apps and services with no
    program to restart, which the rollback's outcome leaves to the agent.
    ``needs_system_services_restart`` says the diff reached the bootstrap or the
    services agent's own setup, which a program restart cannot undo. ``progress``
    is what a running rollback is doing right now and ``outcome`` how it ended, both
    for the notice to show.
    """

    merge_sha: str
    rollback_to: str
    applied_at: float
    driven_by: str
    snapshots: list[SnapshotRecord]
    programs: list[str]
    apps: list[str]
    needs_system_services_restart: bool
    progress: str | None = None
    outcome: str | None = None
    unrestarted: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(
            {
                "merge_sha": self.merge_sha,
                "rollback_to": self.rollback_to,
                "applied_at": self.applied_at,
                "driven_by": self.driven_by,
                "snapshots": [
                    {"name": s.name, "source": s.source, "copy": s.copy}
                    for s in self.snapshots
                ],
                "programs": list(self.programs),
                "apps": list(self.apps),
                "needs_system_services_restart": self.needs_system_services_restart,
                "progress": self.progress,
                "outcome": self.outcome,
                "unrestarted": list(self.unrestarted),
            },
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> "LastGoodRecord":
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError(f"expected a JSON object, got {type(raw).__name__}")
        progress = raw.get("progress")
        outcome = raw.get("outcome")
        return cls(
            merge_sha=str(raw["merge_sha"]),
            rollback_to=str(raw["rollback_to"]),
            applied_at=float(raw.get("applied_at", 0.0)),
            driven_by=str(raw.get("driven_by", "")),
            snapshots=[
                SnapshotRecord(
                    name=str(s["name"]), source=str(s["source"]), copy=str(s["copy"])
                )
                for s in raw.get("snapshots", [])
            ],
            programs=[str(p) for p in raw.get("programs", [])],
            apps=[str(a) for a in raw.get("apps", [])],
            needs_system_services_restart=bool(
                raw.get("needs_system_services_restart", False)
            ),
            progress=str(progress) if progress is not None else None,
            unrestarted=[str(name) for name in raw.get("unrestarted", [])],
            outcome=str(outcome) if outcome is not None else None,
        )


def last_good_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / LAST_GOOD_FILENAME


def rollback_lock_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / ROLLBACK_LOCK_FILENAME


def read_last_good(repo_root: Path) -> LastGoodRecord | None:
    """The kept rollback point, or ``None`` when there is none or it is unreadable.

    Lenient like :func:`read_marker`: the record is what a notice is raised from,
    and a corrupt one must not wedge the apply that would replace it.
    """
    path = last_good_path(repo_root)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        sys.stderr.write(f"warning: could not read {path} ({exc}); ignoring it.\n")
        return None
    try:
        return LastGoodRecord.from_json(text)
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"warning: {path} is not a valid rollback-point record ({exc}); ignoring it.\n"
        )
        return None


def write_last_good(record: LastGoodRecord, repo_root: Path) -> None:
    """Persist the kept rollback point atomically (write-then-rename)."""
    path = last_good_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".json.tmp")
    scratch.write_text(record.to_json() + "\n")
    scratch.replace(path)


def clear_last_good(repo_root: Path) -> None:
    try:
        last_good_path(repo_root).unlink()
    except FileNotFoundError:
        pass


def marker_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / MARKER_FILENAME


def snapshots_root(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / SNAPSHOTS_DIRNAME


def read_marker(repo_root: Path) -> ApplyMarker | None:
    """Read the in-flight apply marker, or ``None`` when there is none.

    An unreadable or unparseable marker file reads as ``None`` plus a warning:
    every caller of this is deciding whether recovery work exists, and a
    corrupt marker must not wedge that decision forever -- the clean-tree and
    ancestor checks still guard the actual mutations.
    """
    path = marker_path(repo_root)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        sys.stderr.write(f"warning: could not read {path} ({exc}); ignoring it.\n")
        return None
    try:
        return ApplyMarker.from_json(text)
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"warning: {path} is not a valid marker ({exc}); ignoring it.\n"
        )
        return None


def write_marker(
    marker: ApplyMarker, repo_root: Path, now: Callable[[], float]
) -> None:
    """Persist ``marker`` atomically (write-then-rename), stamping ``updated_at``.

    Atomic so a reader (the recovery cron, the banner) never sees a torn file,
    and so a kill between write and rename leaves the previous state rather
    than none.
    """
    marker.updated_at = now()
    path = marker_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".json.tmp")
    scratch.write_text(marker.to_json())
    scratch.replace(path)
    _mirror_apply_into_run_status(marker.phase, marker.updated_at, repo_root, now)


def clear_marker(repo_root: Path, *, landed_at: float | None = None) -> None:
    """Take the marker down; ``landed_at`` is when the apply went live, which the run record keeps."""
    marker_path(repo_root).unlink(missing_ok=True)
    _mirror_apply_into_run_status(None, None, repo_root, time.time, landed_at=landed_at)


def _mirror_apply_into_run_status(
    phase: str | None,
    apply_updated_at: float | None,
    repo_root: Path,
    now: Callable[[], float],
    *,
    landed_at: float | None = None,
) -> None:
    """Keep the run record's apply fields equal to the marker's presence and phase.

    The marker is the apply's own recovery record; the run record is what the
    Imbue Studio app reads. Stamping the two together at the marker's chokepoints is
    what lets the app size its apply window off this file alone -- the app
    stands back while ``apply_phase`` is set and for the recovery grace after
    its last restamp, exactly as it did off the marker. ``landed_at`` is
    stamped as ``applied_at``, which the app reads to say the update is finishing.
    A workspace with no run record (an apply run by hand outside a pass) has
    nothing to report to.
    """
    status = read_run_status(repo_root)
    if status is None:
        return
    if (
        status.apply_phase == phase
        and status.apply_updated_at == apply_updated_at
        and landed_at is None
    ):
        return
    status.apply_phase = phase
    status.apply_updated_at = apply_updated_at
    if landed_at is not None:
        status.applied_at = landed_at
    write_run_status(status, repo_root, now)


# The terminal verdicts a run may record, mirrored by the Imbue Studio app's
# ``UpdateVerdict`` enum. The app drops a verdict string it does not know, so
# adding one here is a contract change that needs the app taught first.
RUN_VERDICT_UPDATED = "UPDATED"

RUN_VERDICT_UPDATED_WITH_REBUILD_ITEMS = "UPDATED_WITH_REBUILD_ITEMS"

RUN_VERDICT_ALREADY_CURRENT = "ALREADY_CURRENT"

RUN_VERDICT_NEEDS_RECREATION = "NEEDS_RECREATION"

RUN_VERDICT_STUCK = "STUCK"

RUN_VERDICT_REFUSED = "REFUSED"

# The update cannot keep something the user built: the run ends with the worker
# stopped and its branch kept, and the user's answer in the lead chat re-lands it.
RUN_VERDICT_NEEDS_DECISION = "NEEDS_DECISION"

RUN_VERDICTS = (
    RUN_VERDICT_UPDATED,
    RUN_VERDICT_UPDATED_WITH_REBUILD_ITEMS,
    RUN_VERDICT_ALREADY_CURRENT,
    RUN_VERDICT_NEEDS_RECREATION,
    RUN_VERDICT_STUCK,
    RUN_VERDICT_REFUSED,
    RUN_VERDICT_NEEDS_DECISION,
)

# How a run was started, as the app's dispatcher records it in the last-dispatch
# file beside the run record: by the workspace's own schedule, or by the user's
# "Update now". The run record carries it so the app can tell the two apart.
STARTED_BY_SCHEDULED = "scheduled"

STARTED_BY_IMMEDIATE = "immediate"

STARTED_BY_VALUES = (STARTED_BY_SCHEDULED, STARTED_BY_IMMEDIATE)

# Written by the app's in-workspace command and dispatcher whenever they create an
# update chat; this side only reads it.
LAST_DISPATCH_FILENAME = "last-dispatch.json"


@dataclass
class StoppedAgent:
    """One chat or background worker ``run-status stop-chats`` paused for the apply.

    ``chat_id`` is the chat the agent belongs to (a worker's own id, since a worker
    is its own chat); a worker's ``lead_chat_id`` is the chat its lead runs in, which
    is told on resume, because a restarted worker does not pick its work back up.
    ``interrupted_tasks`` names the background commands that were stopped with it.
    ``is_restarted`` and ``is_told`` are ``resume-chats``'s progress, so a re-run
    restarts and tells only what is left. ``is_started_after_landing`` says the resume
    started it after the update landed, so it already runs what the update installed and
    ``restart-agents`` leaves it alone. ``is_idle_when_paused`` marks one paused only to
    free memory, with no turn or background command under way: the resume leaves it
    stopped and tells it nothing, since starting it takes the memory back and a note
    would start a turn with nothing to carry on; the next message to it starts it.
    """

    id: str
    name: str
    chat_id: str
    is_worker: bool = False
    lead_chat_id: str = ""
    interrupted_tasks: list[str] = field(default_factory=list)
    is_restarted: bool = False
    is_told: bool = False
    is_started_after_landing: bool = False
    is_idle_when_paused: bool = False

    @property
    def is_resume_done(self) -> bool:
        """Whether the resume owes this agent nothing more."""
        return self.is_idle_when_paused or (self.is_restarted and self.is_told)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "chat_id": self.chat_id,
            "is_worker": self.is_worker,
            "lead_chat_id": self.lead_chat_id,
            "interrupted_tasks": list(self.interrupted_tasks),
            "is_restarted": self.is_restarted,
            "is_told": self.is_told,
            "is_started_after_landing": self.is_started_after_landing,
            "is_idle_when_paused": self.is_idle_when_paused,
        }

    @classmethod
    def from_dict(cls, raw: object) -> "StoppedAgent | None":
        """The entry, or ``None`` for one without an id (nothing could restart it)."""
        if not isinstance(raw, dict) or not raw.get("id"):
            return None
        tasks = raw.get("interrupted_tasks")
        return cls(
            id=str(raw["id"]),
            name=str(raw.get("name", "")),
            chat_id=str(raw.get("chat_id", "")),
            is_worker=bool(raw.get("is_worker", False)),
            lead_chat_id=str(raw.get("lead_chat_id", "")),
            interrupted_tasks=[str(task) for task in tasks]
            if isinstance(tasks, list)
            else [],
            is_restarted=bool(raw.get("is_restarted", False)),
            is_told=bool(raw.get("is_told", False)),
            is_started_after_landing=bool(raw.get("is_started_after_landing", False)),
            is_idle_when_paused=bool(raw.get("is_idle_when_paused", False)),
        )


@dataclass
class RunStatus:
    """One update-self run's record for the Imbue Studio app: who is running, and how it ended.

    Every timestamp is epoch seconds. ``verdict`` is ``None`` while the run is
    going; the fields after it are only meaningful once it is set.

    Three in-flight facts ride alongside the start and the verdict, because
    they are the things a run does that the user can see, must answer, or
    would otherwise misread:

    * ``worker_agent_name`` -- the background worker the lead has handed the
      merge to (``run-status delegate``). The lead ends its turn while it waits
      on that worker, but its poll runs through ``run_in_background.py``, so
      its chat reads busy, not "waiting for the user"; naming the worker lets
      the app read the worker's liveness as well, which is all it has where the
      busy state cannot be read. Cleared by the verdict (and by the next run's
      ``start``).
    * ``is_holding``/``hold_detail`` -- the run has stopped to ask the user
      something (``run-status hold``), and what; cleared by ``run-status resume``.
    * ``apply_phase``/``apply_updated_at`` -- the apply is landing, and its last
      completed phase. Mirrored from the apply marker on its every restamp and
      cleared with it, so the app reads the apply's liveness from this one
      file and never has to know the marker exists.
    * ``applied_at`` -- when the apply went live. Between it and the verdict
      the update is in place while the run finishes its own checks, which the
      app says instead of "preparing". Cleared by the next run's ``start``.

    ``started_by`` is how the run was started (``STARTED_BY_VALUES``), or
    ``None`` when nothing recorded it, and is then left out of the file.
    ``recurrence_id`` is the recurrence of the Updates chat the run is, or
    ``None`` for a run outside a recurring chat, and is then left out too.
    ``stopped_agents`` is what ``run-status stop-chats`` paused, for
    ``resume-chats``; ``stopped_programs`` is what ``run-status stop-apps``
    stopped to free memory, for ``resume-apps``.
    """

    chat_agent_name: str
    started_at: float
    updated_at: float
    worker_agent_name: str | None = None
    is_holding: bool = False
    hold_detail: str = ""
    apply_phase: str | None = None
    apply_updated_at: float | None = None
    applied_at: float | None = None
    verdict: str | None = None
    detail: str = ""
    resulting_ref: str = ""
    in_place_compatible_ref: str = ""
    verdict_at: float | None = None
    started_by: str | None = None
    recurrence_id: str | None = None
    stopped_agents: list[StoppedAgent] = field(default_factory=list)
    stopped_programs: list[str] = field(default_factory=list)

    def is_run_of(self, chat_agent_name: str, recurrence_id: str | None) -> bool:
        """Whether this records the run of the chat ``chat_agent_name`` in the recurrence
        ``recurrence_id``.

        By the recurrence id when both sides have one, since every update in the one Updates
        chat runs under the same name.
        """
        if self.recurrence_id is not None and recurrence_id:
            return self.recurrence_id == recurrence_id
        # CLEANUP: once the oldest release the app updates in place writes recurrence_id, an id
        # on one side alone means another run, and the name decides only when neither side has
        # one (a run outside a recurring chat).
        return self.chat_agent_name == chat_agent_name

    def to_json(self) -> str:
        payload: dict[str, object] = {
            "chat_agent_name": self.chat_agent_name,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "worker_agent_name": self.worker_agent_name,
            "is_holding": self.is_holding,
            "hold_detail": self.hold_detail,
            "apply_phase": self.apply_phase,
            "apply_updated_at": self.apply_updated_at,
            "applied_at": self.applied_at,
            "verdict": self.verdict,
            "detail": self.detail,
            "resulting_ref": self.resulting_ref,
            "in_place_compatible_ref": self.in_place_compatible_ref,
            "verdict_at": self.verdict_at,
            "stopped_agents": [agent.to_dict() for agent in self.stopped_agents],
            "stopped_programs": list(self.stopped_programs),
        }
        if self.started_by is not None:
            payload["started_by"] = self.started_by
        if self.recurrence_id is not None:
            payload[RECURRENCE_ID_FIELD] = self.recurrence_id
        return json.dumps(payload, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "RunStatus":
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError(f"expected a JSON object, got {type(raw).__name__}")
        worker_agent_name = raw.get("worker_agent_name")
        apply_phase = raw.get("apply_phase")
        apply_updated_at = raw.get("apply_updated_at")
        applied_at = raw.get("applied_at")
        verdict = raw.get("verdict")
        verdict_at = raw.get("verdict_at")
        started_by = raw.get("started_by")
        recurrence_id = raw.get(RECURRENCE_ID_FIELD)
        programs = raw.get("stopped_programs")
        stopped = raw.get("stopped_agents")
        stopped_agents = [
            agent
            for agent in (
                StoppedAgent.from_dict(entry)
                for entry in (stopped if isinstance(stopped, list) else [])
            )
            if agent is not None
        ]
        return cls(
            chat_agent_name=str(raw.get("chat_agent_name", "")),
            started_at=float(raw.get("started_at", 0.0)),
            updated_at=float(raw.get("updated_at", 0.0)),
            worker_agent_name=str(worker_agent_name)
            if worker_agent_name is not None
            else None,
            is_holding=bool(raw.get("is_holding", False)),
            hold_detail=str(raw.get("hold_detail", "")),
            apply_phase=str(apply_phase) if apply_phase is not None else None,
            apply_updated_at=float(apply_updated_at)
            if apply_updated_at is not None
            else None,
            applied_at=float(applied_at) if applied_at is not None else None,
            verdict=str(verdict) if verdict is not None else None,
            detail=str(raw.get("detail", "")),
            resulting_ref=str(raw.get("resulting_ref", "")),
            in_place_compatible_ref=str(raw.get("in_place_compatible_ref", "")),
            verdict_at=float(verdict_at) if verdict_at is not None else None,
            started_by=str(started_by) if started_by in STARTED_BY_VALUES else None,
            recurrence_id=recurrence_id
            if isinstance(recurrence_id, str) and recurrence_id
            else None,
            stopped_agents=stopped_agents,
            stopped_programs=[
                program
                for program in (programs if isinstance(programs, list) else [])
                if isinstance(program, str) and program
            ],
        )


def describe_run(chat_agent_name: str, recurrence_id: str | None) -> str:
    """A run's chat, and its recurrence when it has one, for a message."""
    name = chat_agent_name or "<unnamed>"
    return f"{name} of {recurrence_id}" if recurrence_id else name


def recurrence_id_from_environ() -> str | None:
    """The recurrence this process's agent belongs to, or ``None`` outside a recurring chat."""
    return os.environ.get(ENV_RECURRENCE_ID) or None


def run_status_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / RUN_STATUS_FILENAME


def last_dispatch_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / LAST_DISPATCH_FILENAME


def dispatched_started_by(
    repo_root: Path,
    chat_agent_name: str,
    chat_id: str = "",
    recurrence_id: str | None = None,
) -> str | None:
    """How the app's last dispatch started this chat's run, or ``None``.

    ``None`` unless the last-dispatch file names this very run: a run started by
    hand, or an older run's chat, was not started by that dispatch. A missing or
    unreadable file is the same ``None``; the field is the app's to show, never a
    reason to fail a run's start.

    The recurrence id settles it when the dispatch and the run both have one: every
    update in the one Updates chat has the same name and chat id. Otherwise either
    identifier of the chat settles it. The name is what the app knows it created, but a
    rename renames the agent and the name goes stale under a live chat, which is
    why the dispatch also carries the chat id. An empty identifier never matches:
    the file omitting a field and the caller lacking it must not read as the same
    chat.
    """
    try:
        raw = json.loads(last_dispatch_path(repo_root).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    dispatched_recurrence_id = raw.get(RECURRENCE_ID_FIELD)
    if (
        isinstance(dispatched_recurrence_id, str)
        and dispatched_recurrence_id
        and recurrence_id
    ):
        is_this_runs = dispatched_recurrence_id == recurrence_id
    else:
        # CLEANUP: once the oldest release the app updates in place records recurrence_id in the
        # last dispatch, an id on one side alone means another run, and the chat's name or id
        # decides only when neither side has one (a run outside a recurring chat).
        is_this_runs = bool(
            (chat_agent_name and raw.get("chat_agent_name") == chat_agent_name)
            or (chat_id and raw.get("chat_id") == chat_id)
        )
    if not is_this_runs:
        return None
    started_by = raw.get("started_by")
    return started_by if started_by in STARTED_BY_VALUES else None


def read_run_status(repo_root: Path) -> RunStatus | None:
    """Read the run-status file, or ``None`` when absent or unreadable.

    Same lenience as :func:`read_marker`, for the same reason: this is status
    reporting, and a corrupt file must not wedge the pass that would overwrite
    it.
    """
    path = run_status_path(repo_root)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        sys.stderr.write(f"warning: could not read {path} ({exc}); ignoring it.\n")
        return None
    try:
        return RunStatus.from_json(text)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        sys.stderr.write(
            f"warning: {path} is not a valid run status ({exc}); ignoring it.\n"
        )
        return None


def write_run_status(
    status: RunStatus, repo_root: Path, now: Callable[[], float]
) -> None:
    """Persist ``status`` atomically (write-then-rename), stamping ``updated_at``.

    A record with no recurrence id takes the writing process's when that process is the run's
    own agent, which puts it back after a writer older than the field dropped it mid-run. Any
    other writer, the apply's mirror from another chat included, leaves it as it finds it, and a
    record that has an id keeps it.
    """
    status.updated_at = now()
    if status.recurrence_id is None and status.chat_agent_name == os.environ.get(
        ENV_DRI_AGENT, ""
    ):
        status.recurrence_id = recurrence_id_from_environ()
    path = run_status_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".json.tmp")
    # Newline-terminated so a reader that `cat`s the file and then echoes a
    # sentinel (the Imbue Studio app's probe) sees the sentinel on its own line.
    scratch.write_text(status.to_json() + "\n")
    scratch.replace(path)


def emergency_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / EMERGENCY_FILENAME


def write_emergency(
    repo_root: Path, reason: str, dri_agent: str, now: Callable[[], float]
) -> None:
    """Record that a rollback left the workspace unhealthy, atomically.

    ``dri_agent`` comes from the marker being cleared, never from this
    process's environment: the paths that reach here unattended (the recovery
    cron, bootstrap) carry no ``MNGR_AGENT_NAME`` at all, and an agent-driven
    ``recover`` carries the *recovering* agent rather than the one whose apply
    failed. The marker is the only other place that name lives and it comes
    down on this same path.

    Best-effort: this runs on the way out of a failure that has already been
    written to stderr in full, so a filesystem that will not take the record
    must not turn a reported emergency into a traceback.
    """
    path = emergency_path(repo_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".json.tmp")
        scratch.write_text(
            json.dumps(
                {
                    "reason": reason,
                    "recorded_at": now(),
                    "dri_agent": dri_agent,
                    "snapshots_dir": str(snapshots_root(repo_root)),
                },
                indent=2,
            )
        )
        scratch.replace(path)
    except OSError as exc:
        sys.stderr.write(
            f"warning: could not record the emergency at {path} ({exc}).\n"
        )


def clear_emergency(repo_root: Path) -> None:
    """Drop the emergency record; the live workspace is confirmed healthy again.

    Call only from an outcome that actually confirmed that -- the frontend
    included. A backend answering over a UI that is still down is not it: a
    broken UI is the usual aftermath of the failure that wrote the record, so
    clearing on the backend alone would take the banner away from the one
    workspace that still needs it.
    """
    emergency_path(repo_root).unlink(missing_ok=True)


def provision_incomplete_path(repo_root: Path) -> Path:
    return repo_root / STATE_DIR_REL / PROVISION_INCOMPLETE_FILENAME


def write_provision_incomplete(
    repo_root: Path,
    reason: str,
    dri_agent: str,
    merge_ref: str,
    now: Callable[[], float],
) -> None:
    """Record that an update landed with its provisioner run failed, atomically.

    Best-effort like the emergency record: the failure is already on stderr in
    full, and a filesystem that will not take the record must not turn a
    landed update into a traceback.
    """
    path = provision_incomplete_path(repo_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".json.tmp")
        scratch.write_text(
            json.dumps(
                {
                    "reason": reason,
                    "recorded_at": now(),
                    "dri_agent": dri_agent,
                    "merge_ref": merge_ref,
                    "provisioner": PROVISIONER_SCRIPT,
                },
                indent=2,
            )
        )
        scratch.replace(path)
    except OSError as exc:
        sys.stderr.write(
            f"warning: could not record the incomplete provisioning at {path} ({exc}).\n"
        )


def clear_provision_incomplete(repo_root: Path) -> None:
    """Drop the record; a provisioner run has completed cleanly."""
    provision_incomplete_path(repo_root).unlink(missing_ok=True)


def default_is_pid_a_live_apply(pid: int) -> bool:
    """Whether ``pid`` is alive and is an ``update_self.py`` process.

    The cmdline check (Linux ``/proc``; on hosts without it, liveness alone)
    guards against PID reuse: a recycled PID must not make a dead apply read as
    live forever.
    """
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # Alive, but owned by someone else.
    except OSError:
        return False
    cmdline_path = Path("/proc") / str(pid) / "cmdline"
    try:
        cmdline = (
            cmdline_path.read_bytes().replace(b"\0", b" ").decode(errors="replace")
        )
    except OSError:
        return True  # No /proc (macOS): liveness is the best answer available.
    return "update_self" in cmdline
