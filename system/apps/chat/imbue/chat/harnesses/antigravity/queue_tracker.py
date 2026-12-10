"""agy's queued-message store: the queue we hold on agy's behalf, and the only one that exists.

Unlike every other harness, this is NOT a mirror of a queue the harness keeps. agy parks
mid-turn input inside its TUI where it is invisible on disk, and merges all parked messages
into one turn -- so a mirror would have to reconstruct N messages from one committed turn by
matching text, which a byte-identical message typed into agy's own terminal can fool.

Instead agy is never allowed to park anything: EVERY message is held here, and one worker --
the only typist -- delivers the block once agy is idle. See
``system/apps/chat/imbue/chat/harnesses/core-contracts/messages-lifecycle-contract-state-of-things.md`` (E12).

LIFETIME (contract Part B). The queue must survive a chat app restart -- the
session is still alive, and "never silently dropped while the session lives" applies -- but
must NOT survive the agy session. Entries are journalled and stamped with the session's
identity. A new session never delivers them, because the contract forbids a queue being
revived or auto-sent on resume: they are RETURNED instead, held for the composer until a page
takes them back.

OWNERSHIP. Exactly one tracker per agent, for the agent's life, keyed by agent id alone. It is
the only object the watcher, the session and the tap can all reach, so it also owns the
snapshot publisher and the flush wake -- a mutation and the publish that announces it happen
under one lock, so a stale snapshot can never blank a live chip.
"""

import json
import threading
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from typing import ClassVar
from typing import Final
from uuid import uuid4

from loguru import logger

from imbue.chat.harnesses.queued_set import QueuedSet

# The journal, beside the other agy files in the agent state dir.
OUTBOX_FILENAME: Final[str] = "agy_outbox.jsonl"

# Trailing lines replayed on load. A queue deeper than this is not a real workflow, and
# the cap bounds the read of a file only ever appended to within one session.
_MAX_REPLAY_LINES: Final[int] = 100

# Deliveries attempted for one entry before we stop retyping it. Each retry is a FRESH paste
# of the whole block, and a delivery we cannot verify is a duplication generator, so this is
# the bound that turns "retry forever" into a terminal, visible failure.
MAX_DELIVERY_ATTEMPTS: Final[int] = 3

PublishCallback = Callable[[list[dict[str, Any]]], None]


def session_token(state_dir: Path) -> str:
    """An identity for the CURRENT agy session: the process-start marker's mtime.

    mngr stamps ``antigravity_process_started`` on every launch and resume, so its mtime
    changes exactly when a new session begins -- which is precisely when the contract says a
    queue must be returned rather than replayed.

    An absent marker yields "" and means NO SESSION, not "a session whose token is empty":
    a falsy token journals no live queue and replays none, since "" compared equal to "" would
    revive a queue into a fresh session, which Part B forbids.
    """
    try:
        return str((state_dir / "antigravity_process_started").stat().st_mtime_ns)
    except OSError:
        return ""


class AntigravityQueueTracker:
    """The messages we are holding for one agy agent: their journal, claims and publisher.

    Every mutation rewrites the journal, so the file is always the current queue rather than a
    log to be replayed forward. Journal failures are logged and swallowed: losing durability
    degrades to an in-memory queue, which is worse than the contract wants but far better than
    failing the user's send.
    """

    # The harness whose messages are held, as log lines name it and as queued ids are prefixed.
    harness_label: ClassVar[str] = "antigravity"
    queued_id_prefix: ClassVar[str] = "agy"

    _queued: QueuedSet
    # Held for a session that ended before it took them: never typed, shown until a page takes them back for its
    # composer.
    _returned: QueuedSet
    _outbox_path: Path
    _session_token: str
    # The session token a restart drain's hold began under; None while no drain holds the entries in place.
    _restart_hold_token: str | None
    # Reentrant because a mutation publishes while still holding it, and a publish callback
    # can re-enter through the manager's own bookkeeping.
    _lock: threading.RLock
    # Ids currently being flushed. They stay in the snapshot but render as "Sending...", so
    # they are never blanked mid-flush (contract A1a / E1).
    _sending_ids: set[str]
    # Bumped whenever the claimed work becomes void: a restart took the entries, or they were
    # cleared. A ``finish_flush`` carrying a stale generation is a no-op, which is what makes
    # a detached worker (one that outlived its join) harmless instead of corrupting.
    _generation: int
    # Accepted with no turn to wait behind, so the worker takes them immediately. They are
    # *Sending*, not *Queued*: nothing is parked, and rendering them as a queued chip reports
    # a message as waiting when it is already on its way. Demoted the moment that stops being
    # true -- a turn opened first, or an attempt failed.
    _pending_send: set[str]
    _attempts: dict[str, int]
    # When each entry of the latest flush first went out, in epoch seconds.
    _first_flushed_at: dict[str, float]
    _publish: PublishCallback | None
    _wake: Callable[[], None] | None
    # The model switch waiting for agy to be idle: the slash command the worker types ahead of
    # the held block. One slot, because only the newest pick matters. Not journalled and not
    # cleared by a session change: a pick the user made still applies to the agy that comes up.
    _model_command: str | None
    _model_command_attempts: int
    # ``is_sending``'s answer, read without the lock, since another tracker's publish reads it while holding its own.
    _is_sending_now: bool

    @classmethod
    def build(cls, outbox_path: Path, session_token: str) -> "AntigravityQueueTracker":
        self = cls.__new__(cls)
        self._queued = QueuedSet.build()
        self._returned = QueuedSet.build()
        self._outbox_path = outbox_path
        self._session_token = session_token
        self._restart_hold_token = None
        self._lock = threading.RLock()
        self._sending_ids = set()
        self._generation = 0
        self._pending_send = set()
        self._attempts = {}
        self._first_flushed_at = {}
        self._publish = None
        self._wake = None
        self._model_command = None
        self._model_command_attempts = 0
        self._is_sending_now = False
        self._replay()
        return self

    # Wiring

    def attach(self, *, publish: PublishCallback, wake: Callable[[], None]) -> None:
        """Bind the watcher's snapshot publisher and flush wake. Idempotent."""
        with self._lock:
            self._publish = publish
            self._wake = wake

    def detach(self) -> None:
        """Unbind on watcher teardown, so a mutation cannot publish into a dead callback."""
        with self._lock:
            self._publish = None
            self._wake = None

    # Journal

    def _replay(self) -> None:
        """Restore the entries THIS session's queue holds, and return the ones an ended session held.

        A torn final line (killed mid-write) is skipped, not fatal. A falsy token means no
        session, so every entry is returned -- see :func:`session_token`.
        """
        try:
            lines = self._outbox_path.read_text().splitlines()
        except OSError:
            return
        for line in lines[-_MAX_REPLAY_LINES:]:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as error:
                # A torn last line is expected after a crash mid-append; anything else is
                # corruption worth seeing. Either way the remaining lines still replay.
                logger.opt(exception=error).warning(
                    "{}: skipping unparsable outbox line in {}", self.harness_label, self._outbox_path
                )
                continue
            if not isinstance(entry, dict):
                continue
            queued_id = entry.get("queued_id")
            content = entry.get("content")
            timestamp = entry.get("timestamp")
            if not (isinstance(queued_id, str) and isinstance(content, str) and isinstance(timestamp, str)):
                continue
            is_held_for_this_session = bool(self._session_token) and entry.get("session") == self._session_token
            if is_held_for_this_session and not entry.get("is_returned"):
                self._queued.add(queued_id, content, timestamp, False)
            else:
                self._returned.add(queued_id, content, timestamp, False)

    def _write_journal(self) -> None:
        """Rewrite the journal from the returned entries and the live queue. Caller holds ``self._lock``.

        The live queue is written only under a session: with no session, nothing may be revived later.
        """
        lines = [{"is_returned": True, **entry} for entry in self._returned.snapshot()]
        if self._session_token:
            lines.extend({"session": self._session_token, **entry} for entry in self._queued.snapshot())
        if not lines:
            # Nothing to restore, so leave no file to restore it from.
            self._outbox_path.unlink(missing_ok=True)
            return
        payload = "".join(json.dumps(line) + "\n" for line in lines)
        try:
            tmp_path = self._outbox_path.with_suffix(self._outbox_path.suffix + ".tmp")
            tmp_path.write_text(payload)
            tmp_path.replace(self._outbox_path)
        except OSError as error:
            logger.opt(exception=error).warning(
                "{}: could not journal the queue to {}", self.harness_label, self._outbox_path
            )

    def _settled(self) -> None:
        """Journal and publish, under the lock, so the announcement cannot lag the change."""
        self._is_sending_now = bool(self._sending_ids or self._pending_send)
        self._write_journal()
        if self._publish is not None:
            self._publish(self._snapshot_locked())

    def _snapshot_locked(self) -> list[dict[str, Any]]:
        return [{**entry, "is_sending": False, "is_returned": True} for entry in self._returned.snapshot()] + [
            {
                **entry,
                "is_sending": entry["queued_id"] in self._sending_ids or entry["queued_id"] in self._pending_send,
                "is_returned": False,
            }
            for entry in self._queued.snapshot()
        ]

    # Session identity

    def set_session(self, token: str) -> bool:
        """Adopt ``token``; on a CHANGE, return every unclaimed held message. Returns True if it changed.

        Returned rather than carried over: keeping the entries live under the new token would
        deliver a dead session's queue into a fresh agy, which Part B forbids in as many words
        ("NEVER revived, NEVER auto-sent on resume"). A claimed entry is left to its flush: that
        send is what starts a stopped agent. A held model switch is kept: the pick
        still applies to the agy that comes up. Under a restart drain's hold nothing is returned
        (:meth:`holding_for_restart`).
        """
        with self._lock:
            if token == self._session_token:
                return False
            self._session_token = token
            if self._restart_hold_token is None:
                self._return_unclaimed_locked()
            self._settled()
            return True

    def _return_unclaimed_locked(self) -> None:
        """Move every held entry no flush has claimed to the returned set. Caller holds ``self._lock``."""
        returned = [entry for entry in self._queued.pending if entry.queued_id not in self._sending_ids]
        if returned:
            logger.info(
                "{}: returning {} held message(s) for the composer -- a new {} process started",
                self.harness_label,
                len(returned),
                self.queued_id_prefix,
            )
        for entry in returned:
            self._queued.resolve(entry.queued_id)
            self._returned.add(entry.queued_id, entry.content, entry.enqueue_ts, False)
            self._pending_send.discard(entry.queued_id)
            self._attempts.pop(entry.queued_id, None)

    @contextmanager
    def holding_for_restart(self) -> Generator[None, None, None]:
        """Hold every entry in place while a restart drain restarts the agent and resends what it captured.

        Meanwhile a session change returns nothing and no flush claims anything. When the hold ends after the
        session changed, whatever the drain did not clear is returned.
        """
        with self._lock:
            self._restart_hold_token = self._session_token
        try:
            yield
        finally:
            with self._lock:
                is_session_changed = self._restart_hold_token != self._session_token
                self._restart_hold_token = None
                if is_session_changed:
                    self._return_unclaimed_locked()
                self._settled()
                wake = self._wake
            if wake is not None:
                wake()

    # Mutations

    def enqueue(self, content: str, timestamp: str, *, is_turn_open: bool = True) -> str:
        """Hold ``content`` for the next flush; returns its queued id.

        Publishes and wakes the worker inside the lock: the entry is on screen before the POST
        returns (contract A2's handoff), and the only typist starts immediately.

        ``is_turn_open`` decides how it is PRESENTED, not how it is stored. False means there
        is nothing to wait behind, so the worker will type it immediately and the honest state
        is Sending -- the contract's "submitted, in flight, not yet confirmed". True means it
        really is parked behind a live turn, which is Queued.
        """
        queued_id = f"{self.queued_id_prefix}-{uuid4().hex}"
        with self._lock:
            self._queued.add(queued_id, content, timestamp, False)
            if not is_turn_open:
                self._pending_send.add(queued_id)
            self._settled()
            wake = self._wake
        if wake is not None:
            wake()
        return queued_id

    def request_model_command(self, command: str) -> None:
        """Hold ``command`` for the worker to type once agy is idle, replacing any older one."""
        with self._lock:
            self._model_command = command
            self._model_command_attempts = 0
            wake = self._wake
        if wake is not None:
            wake()

    def model_command(self) -> str | None:
        with self._lock:
            return self._model_command

    def settle_model_command(self, command: str, *, is_delivered: bool) -> None:
        """Record the outcome of typing ``command``. A newer pick that arrived meanwhile is kept.

        An undelivered command stays held for the next attempt until it has used
        :data:`MAX_DELIVERY_ATTEMPTS`, then is dropped: the chip's optimistic pick then times out
        back to the model agy actually reports.
        """
        with self._lock:
            if self._model_command != command:
                return
            if is_delivered:
                self._model_command = None
                self._model_command_attempts = 0
                return
            self._model_command_attempts += 1
            if self._model_command_attempts >= MAX_DELIVERY_ATTEMPTS:
                logger.warning("antigravity: giving up on {!r} after {} attempts", command, MAX_DELIVERY_ATTEMPTS)
                self._model_command = None
                self._model_command_attempts = 0

    def note_flush_began(self, claimed: tuple[str, ...], began_at: float) -> float | None:
        """Record a flush of these entries, and return when an earlier one first tried any of them, or None.

        A block an earlier flush tried may have landed unseen, and that copy is stamped from then.
        """
        with self._lock:
            earlier = [self._first_flushed_at[entry_id] for entry_id in claimed if entry_id in self._first_flushed_at]
            self._first_flushed_at = {entry_id: self._first_flushed_at.get(entry_id, began_at) for entry_id in claimed}
            return min(earlier, default=None)

    def begin_flush(self) -> tuple[str, tuple[str, ...], int]:
        """Claim the current queue for a flush: returns (block, claimed ids, generation).

        The entries are NOT removed -- they stay visible, marked sending, until the flush
        resolves. Removing them here and re-showing the turn later is exactly the blink
        contract E1 describes.

        Returns an empty claim when there is nothing to flush, a claim is already open, or a restart
        drain holds the entries. That single check is the mutual exclusion between EVERY typist --
        the worker, the tap and stop all claim through here -- so no two of them can be acting on the
        same block.
        """
        with self._lock:
            if self._sending_ids or self._restart_hold_token is not None:
                return "", (), self._generation
            entries = [
                entry
                for entry in self._queued.snapshot()
                if self._attempts.get(str(entry["queued_id"]), 0) < MAX_DELIVERY_ATTEMPTS
            ]
            if not entries:
                # Everything left has exhausted its attempts. It stays visible as a failed
                # entry rather than being retyped: a delivery we cannot witness, retried
                # without bound, is a duplication generator.
                return "", (), self._generation
            claimed = tuple(str(entry["queued_id"]) for entry in entries)
            self._sending_ids = set(claimed)
            self._settled()
            block = "\n".join(str(entry["content"]) for entry in entries)
            return block, claimed, self._generation

    def release_claim(self, claimed: tuple[str, ...], generation: int) -> None:
        """Un-claim without settling and without counting an attempt.

        The tap uses this: it claimed only to grey the button while it cancelled, and never
        tried to deliver, so charging those entries a delivery attempt would burn their
        budget for work that was never attempted.
        """
        with self._lock:
            if generation != self._generation:
                return
            for queued_id in claimed:
                self._sending_ids.discard(queued_id)
            self._settled()

    def finish_flush(self, claimed: tuple[str, ...], generation: int, *, delivered: tuple[str, ...] | None) -> None:
        """Settle a claimed flush.

        ``delivered`` lists the ids agy actually committed (all of ``claimed`` on a clean
        delivery, a prefix on a partial one, empty when nothing landed). Undelivered entries
        return to the queue with their attempt count incremented; at
        :data:`MAX_DELIVERY_ATTEMPTS` they stop being retried and stay visible as failed,
        because an unverifiable delivery retried forever duplicates the user's message.

        A stale ``generation`` means :meth:`take_all` or :meth:`clear` already took these entries;
        the settle is dropped so a detached worker cannot resurrect or double-resolve them.
        """
        with self._lock:
            if generation != self._generation:
                logger.info("{}: dropping a stale flush settle for {} message(s)", self.harness_label, len(claimed))
                return
            settled = set(delivered or ())
            for queued_id in claimed:
                self._sending_ids.discard(queued_id)
                # Either way it stops being "about to be typed": delivered entries leave, and
                # an entry whose attempt failed is genuinely waiting now, so it reads Queued.
                self._pending_send.discard(queued_id)
                if queued_id in settled:
                    self._queued.resolve(queued_id)
                    self._attempts.pop(queued_id, None)
                else:
                    self._attempts[queued_id] = self._attempts.get(queued_id, 0) + 1
            self._settled()

    def take_unclaimed(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return every UNCLAIMED entry as one block, for stop.

        Claimed entries are left alone: a flush is mid-send with them, and returning them to
        the composer while that send may still land is how one message becomes both Delivered
        and Returned. The generation is bumped so that flush's settle is discarded.
        """
        with self._lock:
            entries = self._returned.snapshot() + [
                e for e in self._queued.snapshot() if str(e["queued_id"]) not in self._sending_ids
            ]
            taken = tuple(str(entry["queued_id"]) for entry in entries)
            block = "\n".join(str(entry["content"]) for entry in entries)
            self._returned.clear()
            for queued_id in taken:
                self._queued.resolve(queued_id)
                self._pending_send.discard(queued_id)
                self._attempts.pop(queued_id, None)
            # The generation is deliberately NOT bumped, and claims are deliberately NOT
            # cleared. This call leaves an in-flight flush alone, so voiding it would be
            # exactly wrong: its settle would be refused as stale, its entries would return to
            # the queue, and a block agy had already committed would be delivered a second
            # time. Only work this call SUPERSEDES may be voided -- see take_all.
            self._settled()
            return block, taken

    def take_all(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return EVERY entry, claimed included -- the restart path.

        A restart SIGKILLs agy, so an in-flight send dies with it: its entries never committed
        and never will, which makes returning them correct rather than merely safe. This is
        the one case where taking a claimed entry does not risk a double, and taking it is
        mandatory -- the shared restart drain clears the queue on its way through, so anything
        left behind here is destroyed with no accounting.
        """
        with self._lock:
            entries = self._returned.snapshot() + self._queued.snapshot()
            taken = tuple(str(entry["queued_id"]) for entry in entries)
            block = "\n".join(str(entry["content"]) for entry in entries)
            self._returned.clear()
            self._queued.clear()
            self._sending_ids.clear()
            self._pending_send.clear()
            self._attempts.clear()
            self._generation += 1
            self._settled()
            return block, taken

    def demote_pending(self) -> bool:
        """Stop presenting the not-yet-claimed entries as Sending; they are parked after all.

        Called when the worker declines to take them after all: a turn turned out to be open,
        or a failed model switch holds them back until its retry. Returns True when anything
        changed, so the caller can skip a pointless publish.
        """
        with self._lock:
            pending = self._pending_send - self._sending_ids
            if not pending:
                return False
            self._pending_send -= pending
            self._settled()
            return True

    def clear(self) -> None:
        """Drop every held entry. Only for a session that no longer exists; returned entries stay for a page."""
        with self._lock:
            self._queued.clear()
            self._sending_ids.clear()
            self._pending_send.clear()
            self._attempts.clear()
            self._generation += 1
            self._settled()

    def republish(self) -> None:
        """Re-announce the current queue unchanged (level-triggered visibility).

        The worker calls this every tick. Without it, an untrack/re-track cycle drops the
        manager's cached queue and nothing republishes until the next mutation, so live
        entries have no chips until something else happens -- A1a's forbidden "resurfaces
        later". The manager de-dupes, so repeating an unchanged snapshot is free.
        """
        with self._lock:
            self._settled()

    # Reads

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._snapshot_locked()

    def concatenated_block(self) -> str:
        """The held entries as one block, returned ones excluded: what a restart drain resends."""
        with self._lock:
            return self._queued.concatenated_block()

    def take_returned(self) -> str:
        """Remove and return the returned entries as one block, for a page's composer ('' = none)."""
        with self._lock:
            block = self._returned.concatenated_block()
            if not block:
                return ""
            self._returned.clear()
            self._settled()
            return block

    def has_entries(self) -> bool:
        """Whether anything is held for delivery; returned entries are not."""
        with self._lock:
            return bool(self._queued.snapshot())

    def is_sending(self) -> bool:
        """Whether a flush has entries claimed and in flight (contract Shoulder-tap).

        The tap is offered only when nothing is Sending: tapping mid-flush would press ctrl+c
        through the very turn the flush is committing our block into.

        Entries merely PENDING a send count too. They are about to be typed, so the tap has
        nothing useful to do -- and offering the button in that window made it flash on every
        ordinary send while the worker got to the message.
        """
        return self._is_sending_now

    def is_exhausted(self, queued_id: str) -> bool:
        with self._lock:
            return self._attempts.get(queued_id, 0) >= MAX_DELIVERY_ATTEMPTS

    def deliverable_block(self) -> str:
        """The block to send: entries that have not exhausted their attempts."""
        with self._lock:
            return "\n".join(
                str(entry["content"])
                for entry in self._queued.snapshot()
                if self._attempts.get(str(entry["queued_id"]), 0) < MAX_DELIVERY_ATTEMPTS
            )


# The one tracker per agent, for the agent's life.
#
# agy's queue is reached by three components that cannot reach each other: the WATCHER (built
# by the app's composition root, owns the worker thread and the publisher), the SESSION (built
# lazily by the agent manager, accepts the user's sends) and the TAP/STOP executors (built per
# request from the harness registry). Rather than thread a new capability through SessionDeps,
# the composition root and the manager, this keyed registry hands all three the same instance.
#
# Keyed by AGENT ID ALONE, deliberately. Keying by (id, session token) meant a token change
# silently REPLACED the entry, so the watcher kept using the object it bound at build time
# while the session enqueued into a new one -- messages that were never delivered, never
# returned and not recoverable. Session changes are now handled IN PLACE by ``set_session``,
# and only the watcher's poll and a send call it, so a read can never mutate the queue as a side effect.
_TRACKERS: dict[str, AntigravityQueueTracker] = {}
_TRACKERS_LOCK: Final[threading.Lock] = threading.Lock()


def get_tracker(agent_id: str, outbox_path: Path, session_token: str) -> AntigravityQueueTracker:
    """The agent's tracker, built once and kept for the agent's life.

    ``session_token`` seeds a tracker that does not exist yet; it never re-keys or rebuilds an
    existing one. Adopting a NEW session is :meth:`AntigravityQueueTracker.set_session`, which
    only the watcher's poll and a send call.
    """
    with _TRACKERS_LOCK:
        existing = _TRACKERS.get(agent_id)
        if existing is not None:
            return existing
        tracker = AntigravityQueueTracker.build(outbox_path, session_token)
        _TRACKERS[agent_id] = tracker
        return tracker


def get_agent_tracker(agent_id: str, state_dir: Path) -> AntigravityQueueTracker:
    """The tracker of the agent whose state dir is ``state_dir``, journalling beside its other agy files."""
    return get_tracker(agent_id, state_dir / OUTBOX_FILENAME, session_token(state_dir))


def drop_tracker(agent_id: str) -> None:
    """Forget an agent's tracker entirely (the agent is gone, not merely restarted)."""
    with _TRACKERS_LOCK:
        _TRACKERS.pop(agent_id, None)
