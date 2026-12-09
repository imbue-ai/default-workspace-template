"""The messages the chat holds for one grok agent, the model bar's held `/model` and `/effort`, and the one routine
that types them.

grok keeps a message sent during a turn in a queue that only its screen shows, and a Ctrl+C runs what is queued
there at once, so the chat holds such a message itself.
"""

import threading
import time
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from enum import auto
from pathlib import Path
from typing import Any
from typing import ClassVar
from typing import Final
from typing import assert_never

from loguru import logger

from imbue.chat.activity_state import ACTIVE_MARKER_FILENAME
from imbue.chat.activity_state import BACKGROUND_LIFECYCLE_STATE
from imbue.chat.activity_state import UNKNOWN_LIFECYCLE_STATE
from imbue.chat.activity_state import is_lifecycle_dead
from imbue.chat.activity_state import resolve_is_turn_in_flight
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.harnesses.antigravity.queue_tracker import AntigravityQueueTracker
from imbue.chat.harnesses.antigravity.queue_tracker import MAX_DELIVERY_ATTEMPTS
from imbue.chat.harnesses.grok.activity import GrokActivityTracker
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session_watcher import FlushResentCallback
from imbue.chat.harnesses.session_watcher import TRANSCRIPT_CLOCK_SLACK_SECONDS
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr.errors import MngrError
from imbue.mngr.errors import SendFailureKind
from imbue.mngr_grok.resources.grok_statusline import MODEL_STATE_FILENAME

OUTBOX_FILENAME: Final[str] = "grok_outbox.jsonl"

_WORKER_TICK_SECONDS: Final[float] = 1.0
_REPUBLISH_SECONDS: Final[float] = 5.0
_WORKER_JOIN_SECONDS: Final[float] = 10.0

# The failures after which grok may hold the typed text, in its input box or as a submitted prompt.
_POSSIBLY_TYPED_FAILURE_KINDS: Final[frozenset[str]] = frozenset(
    {str(SendFailureKind.SUBMISSION_UNCONFIRMED), str(SendFailureKind.UNKNOWN)}
)

# Type one message through mngr: (text, whether an unconfirmed send is sent once more). Raises ``SendFailedError``.
Deliver = Callable[[str, bool], SendOutcome]


def session_token(state_dir: Path) -> str:
    """An identity for the running grok process: when mngr last started it ('' before its first start)."""
    try:
        return str((state_dir / GrokActivityTracker.marker_filename).stat().st_mtime_ns)
    except OSError:
        return ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GrokControlCommandKind(UpperCaseStrEnum):
    """Which grok slash command a model-bar pick is held as; the typist types them in this order."""

    MODEL = auto()
    EFFORT = auto()


class GrokControlCommand(FrozenModel):
    """A `/model <id>` or `/effort <level>` the model bar holds for the typist."""

    kind: GrokControlCommandKind
    value: str

    @property
    def text(self) -> str:
        match self.kind:
            case GrokControlCommandKind.MODEL:
                return f"/model {self.value}"
            case GrokControlCommandKind.EFFORT:
                return f"/effort {self.value}"
            case _ as unreachable:
                assert_never(unreachable)

    def is_in_force(self, identity: ModelIdentity | None) -> bool:
        """Whether grok already runs what this command asks for, by the identity its model_state.json records."""
        if identity is None:
            return False
        match self.kind:
            case GrokControlCommandKind.MODEL:
                return identity.model_id == self.value
            case GrokControlCommandKind.EFFORT:
                return identity.effort == self.value
            case _ as unreachable:
                assert_never(unreachable)


class GrokQueueTracker(AntigravityQueueTracker):
    """The held-message queue antigravity's chats use, holding a grok agent's messages."""

    harness_label: ClassVar[str] = "grok"
    queued_id_prefix: ClassVar[str] = "grok"


class GrokOutbox:
    """One grok agent's held messages and model-bar commands, and the typing of them."""

    queue: AntigravityQueueTracker
    _state_dir: Path
    _flush_lock: threading.Lock
    # Read without a lock: a queue's publish reads it for every agent while holding that queue's own lock.
    _is_flushing: bool
    _is_emit_held: bool
    _hold_lock: threading.Lock
    _hold_count: int
    # The held messages an automatic pass failed to deliver; a pass with nothing else to type is skipped.
    _automatically_failed_ids: set[str]
    _republished_at: float
    _wake: threading.Event
    _stopping: threading.Event
    _thread: threading.Thread | None
    _deliver: Deliver | None
    _read_lifecycle_state: Callable[[], str | None] | None
    _is_tracked: Callable[[], bool] | None
    _notify_changed: Callable[[], None] | None
    _note_resent: FlushResentCallback | None
    _emit_held_events: Callable[[], None] | None
    _control_lock: threading.Lock
    # The newest held value of each command kind, and the sends each has spent. Not journalled, and kept across a
    # grok relaunch and a stop: a pick still applies to the grok that comes up.
    _control_values: dict[GrokControlCommandKind, str]
    _control_attempts: dict[GrokControlCommandKind, int]

    @classmethod
    def build(cls, state_dir: Path) -> "GrokOutbox":
        self = cls.__new__(cls)
        self.queue = GrokQueueTracker.build(state_dir / OUTBOX_FILENAME, session_token(state_dir))
        self._state_dir = state_dir
        self._flush_lock = threading.Lock()
        self._is_flushing = False
        self._is_emit_held = False
        self._hold_lock = threading.Lock()
        self._hold_count = 0
        self._automatically_failed_ids = set()
        self._republished_at = 0.0
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = None
        self._deliver = None
        self._read_lifecycle_state = None
        self._is_tracked = None
        self._notify_changed = None
        self._note_resent = None
        self._emit_held_events = None
        self._control_lock = threading.Lock()
        self._control_values = {}
        self._control_attempts = {}
        return self

    # Wiring

    def bind(
        self,
        deliver: Deliver,
        read_lifecycle_state: Callable[[], str | None],
        is_tracked: Callable[[], bool],
        publish: Callable[[list[dict[str, Any]]], None],
        notify_changed: Callable[[], None],
    ) -> None:
        """Receive the session's capabilities. Idempotent."""
        self._deliver = deliver
        self._read_lifecycle_state = read_lifecycle_state
        self._is_tracked = is_tracked
        self._notify_changed = notify_changed
        self.queue.attach(publish=publish, wake=self._wake.set)

    def set_resent_note(self, note_resent: FlushResentCallback) -> None:
        self._note_resent = note_resent

    def set_held_events_emitter(self, emit: Callable[[], None] | None) -> None:
        """Receive the watcher's emit of the transcript events held back during a flush (None once it stops)."""
        self._emit_held_events = emit

    @property
    def is_worker_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the worker thread unless one is running. Idempotent."""
        if self.is_worker_running:
            return
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run_worker, name=f"grok-outbox-{self._agent_id}", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the worker and stop publishing."""
        self._stopping.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_WORKER_JOIN_SECONDS)
            if self._thread.is_alive():
                logger.warning("grok: the outbox worker of {} outlived its close", self._agent_id)
            self._thread = None
        self.queue.detach()

    def wake(self) -> None:
        self._wake.set()

    # What mngr reports

    def is_run_marker_present(self) -> bool:
        """Whether mngr's ``active`` marker is on disk: a top-level turn or a foreground subagent is running."""
        return (self._state_dir / ACTIVE_MARKER_FILENAME).exists()

    def is_turn_running(self) -> bool:
        lifecycle_state = self._lifecycle_state()
        return lifecycle_state is not None and self._is_turn_in_flight(lifecycle_state)

    def is_free(self) -> bool:
        """Whether mngr reports grok alive with no turn running; an untracked or unobservable agent is not."""
        lifecycle_state = self._lifecycle_state()
        return (
            lifecycle_state is not None
            and lifecycle_state != UNKNOWN_LIFECYCLE_STATE
            and not is_lifecycle_dead(lifecycle_state)
            and not self._is_turn_in_flight(lifecycle_state)
        )

    def _is_turn_in_flight(self, lifecycle_state: str) -> bool:
        """``resolve_is_turn_in_flight``, also trusting the marker under RUNNING_BACKGROUND, which mngr reports only
        while the marker is absent."""
        is_marker_present = self.is_run_marker_present()
        return resolve_is_turn_in_flight(lifecycle_state, is_marker_present) or (
            is_marker_present and lifecycle_state == BACKGROUND_LIFECYCLE_STATE
        )

    def _lifecycle_state(self) -> str | None:
        read_lifecycle_state = self._read_lifecycle_state
        return None if read_lifecycle_state is None else read_lifecycle_state()

    # Typing

    @property
    def _agent_id(self) -> str:
        """The agent's id, which is its state dir's name."""
        return self._state_dir.name

    @property
    def is_flushing(self) -> bool:
        """Whether a typist is at work: typing, or ending the turn in its way."""
        return self._is_flushing

    @property
    def is_emit_held(self) -> bool:
        """Whether the watcher holds new transcript events back until the held messages being typed leave the queue."""
        return self._is_emit_held

    @contextmanager
    def exclusive_flush(self) -> Generator[bool, None, None]:
        """Become the typist for the block unless another one is at work; yields whether this caller is it."""
        is_typist = self._flush_lock.acquire(blocking=False)
        if is_typist:
            self._is_flushing = True
        try:
            yield is_typist
        finally:
            if is_typist:
                self._is_flushing = False
                self._flush_lock.release()

    def adopt_session(self) -> None:
        """Drop what was held for an earlier grok process: a new one starts with nothing queued."""
        self.queue.set_session(session_token(self._state_dir))

    def send_or_hold(self, text: str, is_resent_when_unsure: bool) -> SendOutcome:
        """Type ``text`` now, behind anything still held, when mngr reports grok free; hold it otherwise.

        Raises ``SendFailedError`` when mngr did not deliver what was typed: nothing of ``text`` is held then.
        """
        self.adopt_session()
        with self.exclusive_flush() as is_typist:
            if is_typist and self.is_free():
                outcome = self.type_held(text, is_resent_when_unsure)
                if outcome is not None:
                    return outcome
        self.queue.enqueue(text, _now_iso(), is_turn_open=True)
        return SendOutcome.OK

    def type_held(self, text: str = "", is_resent_when_unsure: bool = True) -> SendOutcome | None:
        """Type the held model-bar commands, then the held block and ``text`` as one message; None when there is
        nothing to type, a command stays held, grok is no longer free after a command, or no session has bound its
        send yet.

        The caller is the typist (``exclusive_flush``) and has found grok free. Raises ``SendFailedError`` when mngr
        did not deliver the message: held messages stay held, and count a try only when grok may have taken the text.
        """
        deliver = self._deliver
        if deliver is None or not self.type_control_commands():
            return None
        block, claimed, generation = self.queue.begin_flush()
        message = "\n".join(part for part in (block, text) if part)
        if not message:
            return None
        began_at = time.time()
        self._is_emit_held = bool(claimed)
        delivered: tuple[str, ...] = ()
        is_possibly_typed = True
        try:
            outcome = deliver(message, is_resent_when_unsure)
            delivered = claimed
            earlier_began_at = self.queue.note_flush_began(claimed, began_at)
            if claimed and (outcome is SendOutcome.RESENT or earlier_began_at is not None):
                self._note_resent_block(message, began_at if earlier_began_at is None else earlier_began_at)
            return outcome
        except SendFailedError as failure:
            if failure.is_delivered:
                delivered = claimed
            is_possibly_typed = failure.kind in _POSSIBLY_TYPED_FAILURE_KINDS
            raise
        finally:
            try:
                if claimed:
                    if delivered:
                        self.queue.finish_flush(claimed, generation, delivered=delivered)
                    elif is_possibly_typed:
                        self.queue.note_flush_began(claimed, began_at)
                        self.queue.finish_flush(claimed, generation, delivered=())
                    else:
                        self.queue.release_claim(claimed, generation)
            finally:
                self._release_held_events()

    def hold_control_command(self, command: GrokControlCommand) -> None:
        """Hold ``command`` for the typist, replacing a held one of its kind, and wake the worker."""
        with self._control_lock:
            self._control_values[command.kind] = command.value
            self._control_attempts.pop(command.kind, None)
        self._wake.set()

    def has_control_commands(self) -> bool:
        with self._control_lock:
            return bool(self._control_values)

    def type_control_commands(self) -> bool:
        """Type each held model-bar command alone, `/model` first, and return whether the held messages may follow:
        no command stays held and mngr still reports grok free.

        A command grok's model_state.json already records is dropped untyped. One mngr did not deliver stays held
        until it has spent ``MAX_DELIVERY_ATTEMPTS``. The caller is the typist and has found grok free; a turn can
        start while a command is typed, so grok is checked again after each one.
        """
        deliver = self._deliver
        if deliver is None:
            return False
        is_any_typed = False
        while (command := self._next_control_command()) is not None:
            if command.is_in_force(read_model_identity(self._state_dir / MODEL_STATE_FILENAME)):
                self._settle_control_command(command, is_delivered=True)
                continue
            if is_any_typed and not self.is_free():
                return False
            is_any_typed = True
            is_delivered = False
            try:
                deliver(command.text, False)
                is_delivered = True
            except SendFailedError as failure:
                is_delivered = failure.is_delivered
                logger.info(
                    "grok: mngr did not deliver {!r} to {} ({}): {}",
                    command.text,
                    self._agent_id,
                    failure.kind,
                    failure.detail,
                )
            finally:
                self._settle_control_command(command, is_delivered=is_delivered)
            if not is_delivered:
                return False
        return not is_any_typed or self.is_free()

    def _next_control_command(self) -> GrokControlCommand | None:
        with self._control_lock:
            return next(
                (
                    GrokControlCommand(kind=kind, value=self._control_values[kind])
                    for kind in GrokControlCommandKind
                    if kind in self._control_values
                ),
                None,
            )

    def _settle_control_command(self, command: GrokControlCommand, *, is_delivered: bool) -> None:
        """Drop a delivered command, or one whose attempts are spent; a newer pick of its kind stays held."""
        with self._control_lock:
            if self._control_values.get(command.kind) != command.value:
                return
            if not is_delivered:
                attempts = self._control_attempts.get(command.kind, 0) + 1
                if attempts < MAX_DELIVERY_ATTEMPTS:
                    self._control_attempts[command.kind] = attempts
                    return
                logger.warning(
                    "grok: giving up on {!r} for {} after {} attempts", command.text, self._agent_id, attempts
                )
            del self._control_values[command.kind]
            self._control_attempts.pop(command.kind, None)

    def _note_resent_block(self, message: str, first_typed_at: float) -> None:
        note_resent = self._note_resent
        if note_resent is not None:
            note_resent(message, first_typed_at - TRANSCRIPT_CLOCK_SLACK_SECONDS)

    def _release_held_events(self) -> None:
        """Emit the transcript events held back during the flush, then let the watcher emit again."""
        emit = self._emit_held_events
        try:
            if self._is_emit_held and emit is not None:
                emit()
        finally:
            self._is_emit_held = False

    def allow_automatic_retry(self) -> None:
        """Let the worker type again the held messages it failed to deliver."""
        self._automatically_failed_ids = set()
        self._wake.set()

    @contextmanager
    def holding_automatic_flushes(self) -> Generator[None, None, None]:
        """Keep the worker from starting to type while a stop takes back what is held."""
        with self._hold_lock:
            self._hold_count += 1
        try:
            yield
        finally:
            with self._hold_lock:
                self._hold_count -= 1
            self._wake.set()

    def notify_changed(self) -> None:
        notify_changed = self._notify_changed
        if notify_changed is not None:
            notify_changed()

    # The worker

    def _run_worker(self) -> None:
        """Run a pass on every wake and tick, until the outbox closes or the chat app no longer tracks the agent."""
        while not self._stopping.is_set():
            self._wake.wait(timeout=_WORKER_TICK_SECONDS)
            self._wake.clear()
            is_tracked = self._is_tracked
            if self._stopping.is_set() or (is_tracked is not None and not is_tracked()):
                return
            try:
                self.flush_automatically()
            except (MngrError, OSError) as error:
                logger.opt(exception=error).warning("grok: a pass of the outbox worker failed for {}", self._agent_id)

    def flush_automatically(self) -> None:
        """One pass of the worker: type the held model-bar commands and the held block once mngr reports grok free.

        Held messages a pass already failed to deliver are typed again only with a newer one, or when the user sends
        them now.
        """
        self.adopt_session()
        now = time.monotonic()
        if now - self._republished_at >= _REPUBLISH_SECONDS:
            self._republished_at = now
            self.queue.republish()
        held_ids = {
            str(entry["queued_id"])
            for entry in self.queue.snapshot()
            if not self.queue.is_exhausted(str(entry["queued_id"]))
        }
        self._automatically_failed_ids &= held_ids
        is_block_due = bool(held_ids) and not held_ids <= self._automatically_failed_ids
        if not (is_block_due or self.has_control_commands()) or self._hold_count > 0:
            return
        is_typed = False
        with self.exclusive_flush() as is_typist:
            if is_typist and self._hold_count == 0 and self.is_free():
                is_typed = True
                try:
                    if is_block_due:
                        self.type_held()
                    else:
                        self.type_control_commands()
                except SendFailedError as failure:
                    self._automatically_failed_ids |= held_ids
                    logger.info(
                        "grok: mngr did not deliver the held messages of {} ({}): {}",
                        self._agent_id,
                        failure.kind,
                        failure.detail,
                    )
        if is_typed:
            self.notify_changed()


_OUTBOXES: Final[dict[Path, GrokOutbox]] = {}
_OUTBOXES_LOCK: Final[threading.Lock] = threading.Lock()


def get_outbox(state_dir: Path) -> GrokOutbox:
    """The outbox of the agent whose state dir is ``state_dir``, built on first use."""
    with _OUTBOXES_LOCK:
        existing = _OUTBOXES.get(state_dir)
        if existing is not None:
            return existing
        created = GrokOutbox.build(state_dir)
        _OUTBOXES[state_dir] = created
        return created


def drop_outbox(state_dir: Path) -> None:
    """Forget an agent's outbox, closing it. Safe to call for an agent that has none."""
    with _OUTBOXES_LOCK:
        dropped = _OUTBOXES.pop(state_dir, None)
    if dropped is not None:
        dropped.close()
