"""Tail an antigravity (agy) agent's own conversation store and emit UI events.

Like the claude/codex watchers, this reads agy's OWN transcript -- never mngr's mirror.
agy stores each conversation as a protobuf SQLite ``.db`` (``steps`` table), so tailing is
SQLite row-offset polling rather than byte-offset file reading: each poll queries rows past
a per-conversation cursor, decodes them (:mod:`agy_transcript`), and maps them to events
(:mod:`session_parser`).

Two-phase emission gives a live activity caption: a tool step's ``tool_call`` is emitted as
soon as its row appears (even ``RUNNING``), its ``tool_result`` only once the row settles.
The cursor advances only through the leading run of terminal rows, so a row seen while
running is re-read (and its result added) once it settles; dedup by ``event_id`` keeps the
already-emitted call from repeating. A row still mid-write decodes to ``TruncatedError`` and
stops the scan for that conversation until the next pass.

agy writes a planner step's text into its row while the step is still generating, and the
transcript takes the text only once the row settles. While a conversation's newest row is such
a step, its text so far is the reply draft the chat shows (``read_reply_draft``); the scan that
sees the row settle emits the reply and drops the draft under the same lock.

Each assistant event names the model it ran on and carries its model call's tokens. The tokens are
on the planner step's own row; the model is on the ``gen_metadata`` row of the model call that
produced the step, which agy commits in a later transaction. So an event emitted before its model
call's row is seen goes out as ``unknown`` and is replaced, under the same id, once the row lands
(the store and the live stream both carry the replacement; the client upgrades its copy in place).
A planner step that shows nothing (no text, no readable thinking) still made a model call, so its
tokens move onto the first tool call that call produced.

No subagents in this cut: agy's ``invoke_subagent`` opens a separate conversation, which we
do not follow yet (``get_subagent_metadata`` -> None, ``is_main_session_event`` -> True).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Final

from loguru import logger
from pydantic import Field

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.agy_transcript import DecodedStep
from imbue.chat.harnesses.antigravity.agy_transcript import TruncatedError
from imbue.chat.harnesses.antigravity.agy_transcript import decode_generator_model
from imbue.chat.harnesses.antigravity.agy_transcript import decode_step
from imbue.chat.harnesses.antigravity.queue_tracker import AntigravityQueueTracker
from imbue.chat.harnesses.antigravity.queue_tracker import drop_tracker
from imbue.chat.harnesses.antigravity.queue_tracker import get_agent_tracker
from imbue.chat.harnesses.antigravity.queue_tracker import session_token
from imbue.chat.harnesses.antigravity.session_parser import UNKNOWN_MODEL
from imbue.chat.harnesses.antigravity.session_parser import parse_step
from imbue.chat.harnesses.antigravity.session_parser import parse_step_detail
from imbue.chat.harnesses.antigravity.session_parser import planner_draft_text
from imbue.chat.harnesses.antigravity.turn_state import TurnState
from imbue.chat.harnesses.antigravity.turn_state import drop_turn_state
from imbue.chat.harnesses.antigravity.turn_state import get_turn_state
from imbue.chat.harnesses.path_watch import SharedWatchObserver
from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.harnesses.session_watcher import OnEventsCallback
from imbue.chat.harnesses.session_watcher import QueueSnapshotCallback
from imbue.chat.harnesses.session_watcher import ReplyDraft
from imbue.chat.harnesses.session_watcher import ReplyDraftSources
from imbue.chat.harnesses.session_watcher import TRANSCRIPT_CLOCK_SLACK_SECONDS
from imbue.chat.harnesses.session_watcher import TranscriptLoader
from imbue.chat.watcher_common import POLL_INTERVAL_SECONDS
from imbue.chat.watcher_common import WakeOnChangeHandler
from imbue.imbue_common.mutable_model import MutableModel

# agy's per-agent conversation store + the capture-hook file listing this agent's
# conversation ids, both relative to the mngr agent state dir.
_CONVERSATIONS_RELATIVE = Path("plugin") / "antigravity" / "home" / ".gemini" / "antigravity-cli" / "conversations"
_CONVERSATION_IDS_RELATIVE = Path("antigravity_conversation_ids")

_STEPS_QUERY = "SELECT idx, step_type, status, step_payload FROM steps WHERE idx >= ? ORDER BY idx"
# One row per model call. Older agy stores have no such table; the query then fails and the
# events keep the placeholder model.
_GENERATORS_QUERY = "SELECT idx, data FROM gen_metadata WHERE idx >= ? ORDER BY idx"


class _ConversationModels(MutableModel):
    """What one conversation's model calls say: which model each ran on, and the events still waiting
    to learn theirs. Guarded by the watcher's lock."""

    scan_from: int = Field(default=0, description="The lowest gen_metadata idx not yet read with a model")
    model_by_generator: dict[int, str] = Field(default_factory=dict)
    model_by_step: dict[int, str] = Field(default_factory=dict)
    unresolved: dict[str, tuple[int, int | None]] = Field(
        default_factory=dict,
        description="event_id -> (step idx, generator idx) of an emitted event whose model is not known yet",
    )
    event_by_generator: dict[int, str] = Field(
        default_factory=dict,
        description="generator idx -> the first assistant event its steps produced, where a silent planner's tokens go",
    )
    usage_by_generator: dict[int, dict[str, int]] = Field(
        default_factory=dict, description="generator idx -> a silent planner's tokens, waiting for its first tool call"
    )
    usage_moved_steps: set[int] = Field(
        default_factory=set, description="Silent planner steps whose tokens are placed, so a re-read moves them once"
    )

    def model_of(self, step: DecodedStep) -> str | None:
        if step.generator_index is not None:
            model = self.model_by_generator.get(step.generator_index)
            if model is not None:
                return model
        return self.model_by_step.get(step.idx) or step.model_name


# How long the flush worker waits for agy to be reachable before giving up on one attempt.
# A failed attempt leaves the queue intact and re-arms, so this bounds a try, not the queue.
# mngr stamps this on every launch and resume, so its mtime is the current agy process's
# start boundary. Named here rather than imported from the activity tracker to keep the
# watcher independent of it (they are wired together only through the registry).
_PROCESS_STARTED_MARKER_FILENAME: Final[str] = "antigravity_process_started"

_FLUSH_RETRY_SECONDS: Final[float] = 5.0

# How long to wait, after mngr reports a send accepted, for agy's store to show the turn our
# block opened. mngr's ack fires at the BUSY edge -- before agy has written the user row -- so
# sampling at the ack would call every real delivery a failure and re-paste the block.
_DELIVERY_WITNESS_SECONDS: Final[float] = 15.0
_DELIVERY_POLL_SECONDS: Final[float] = 0.25

# Wedge-breaker for the emit embargo (see ``_attempt_flush``), NOT its functional bound -- the
# ``finally`` clears the embargo on every path a flush can leave by. This only decides how long
# the transcript stays muted if the flush THREAD itself dies mid-send, so it has to outlast a
# real send (mngr's message.lock wait + TUI-ready + confirm) plus the full witness window.
# A timestamp rather than a bool for exactly that reason: a bool left set by a lost thread mutes
# the transcript permanently, which is far worse than the ordering bug it exists to fix.
# ponytail: one fixed ceiling; derive it from mngr's own send timeout if that ever moves.
_EMIT_EMBARGO_CEILING_SECONDS: Final[float] = 120.0


class AntigravitySessionWatcher(AgentSessionWatcher, TranscriptLoader):
    """Watches an agy agent's conversation ``.db``(s) and emits parsed UI events.

    Also the loader an archived agy segment is read through: built unstarted and primed
    once (``build_loader``), it holds the conversation store's rows resident with no poll
    thread, no observer, and no flush worker.
    """

    _agent_id: str
    _state_dir: Path
    _on_events: Callable[[str, list[dict[str, Any]]], None]
    _lock: threading.Lock
    _events: list[dict[str, Any]]
    _index_by_id: dict[str, int]
    _emitted_ids: set[str]
    _scan_from: dict[str, int]
    _models: dict[str, _ConversationModels]
    # (conversation id, text) of the planner step agy is writing, or None.
    _reply_draft: tuple[str, str] | None
    _wake: threading.Event
    _stopping: threading.Event
    _thread: threading.Thread | None
    # The queue we hold on agy's behalf, its delivery capabilities, and the worker that
    # performs the delivery. See system/apps/chat/imbue/chat/harnesses/core-contracts/messages-lifecycle-contract-state-of-things.md.
    _queue: AntigravityQueueTracker
    _turn_state: TurnState
    _queue_snapshot_callback: Any
    _flush_send: Any
    _flush_is_alive: Any
    _flush_note_resent: Any
    _flush_wake: threading.Event
    _flush_thread: threading.Thread | None
    _emit_embargo_until: float
    # Instance-level so a test can shorten it by assignment. A module constant would have to be
    # monkeypatched, which the ratchets forbid (and rightly -- it leaks across tests).
    _delivery_witness_seconds: float
    # The app's observer once ``set_watch_observer`` hands it over; without it ``start`` watches through one of
    # its own.
    _watch_observer: SharedWatchObserver | None
    # The observer ``start`` watches through, and whether it is this watcher's own, for ``stop`` to release.
    _active_watch_observer: SharedWatchObserver | None
    _is_active_watch_observer_owned: bool
    _wake_handler: WakeOnChangeHandler
    _watched_dirs: list[Path]
    # One held read-only connection per conversation db, guarded by ``self._lock``. Held
    # rather than opened per read because open/close is what WRITES to the watched
    # directory (open builds the wal-index in ``-shm``, close resets the ``-wal``), and
    # the observer above watches that directory -- a per-poll open/close makes every scan
    # wake the next one, a self-sustaining ~500Hz loop that pegs a core. A held WAL
    # reader running short queries reads through the mmap'd ``-shm`` with no write
    # syscalls, so our own scans generate no events; agy's real commits still do.
    _connections: dict[Path, sqlite3.Connection]

    @classmethod
    def build(cls, agent_info: AgentInfo, on_events: OnEventsCallback) -> "AntigravitySessionWatcher":
        self = cls.__new__(cls)
        self._agent_id = agent_info.id
        self._state_dir = agent_info.agent_state_dir
        self._on_events = on_events
        self._lock = threading.Lock()
        self._events = []
        self._index_by_id = {}
        self._emitted_ids = set()
        # Per-conversation cursor: the lowest idx not yet known-terminal (re-read until it is).
        self._scan_from = {}
        self._models = {}
        self._reply_draft = None
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._emit_embargo_until = 0.0
        self._delivery_witness_seconds = _DELIVERY_WITNESS_SECONDS
        self._thread = None
        # The session's identity: the marker mngr stamps on every launch/resume. A journal
        # written under a different token belongs to a session that has since restarted, and
        # the contract says such a queue is gone -- never replayed, never delivered.
        self._queue = get_agent_tracker(self._agent_id, self._state_dir)
        self._turn_state = get_turn_state(self._agent_id)
        self._queue_snapshot_callback = None
        self._flush_send = None
        self._flush_is_alive = None
        self._flush_note_resent = None
        self._flush_wake = threading.Event()
        self._flush_thread = None
        self._watch_observer = None
        self._active_watch_observer = None
        self._is_active_watch_observer_owned = False
        self._wake_handler = WakeOnChangeHandler(self._wake)
        self._watched_dirs = []
        self._connections = {}
        return self

    @classmethod
    def build_loader(cls, agent_info: AgentInfo) -> "AntigravitySessionWatcher":
        """An unstarted watcher primed once: an archived agent's store no longer changes, so one
        collect is the whole transcript, and nothing needs to watch or deliver anything."""
        loader = cls.build(agent_info, lambda _agent_id, _events: None)
        with loader._lock:
            loader._collect_new_events()
        return loader

    def close(self) -> None:
        """Release what a loader holds: ``stop`` (which, unstarted, has only the connections and the
        turn state to release) plus the tracker, which ``stop`` keeps for a watcher's restart but
        an archived agent will never need again."""
        self.stop()
        drop_tracker(self._agent_id)

    # Paths

    def _conversations_dir(self) -> Path:
        return self._state_dir / _CONVERSATIONS_RELATIVE

    def _conversation_ids_file(self) -> Path:
        return self._state_dir / _CONVERSATION_IDS_RELATIVE

    def _conversation_ids(self) -> list[str]:
        """This agent's conversation ids in order, from the capture-hook file (deduped)."""
        path = self._conversation_ids_file()
        if not path.is_file():
            return []
        seen: list[str] = []
        try:
            lines = path.read_text().splitlines()
        except OSError:
            return []
        for line in lines:
            candidate = line.strip()
            if candidate and candidate not in seen:
                seen.append(candidate)
        return seen

    # Lifecycle

    def start(self) -> None:
        if self._thread is not None:
            return
        # Prime the backlog WITHOUT broadcasting it -- it is delivered via the REST tail path,
        # not the live stream (mirrors claude's prime-vs-poll split).
        self._stopping.clear()
        # Bind the publisher and the wake BEFORE anything can enqueue, so the very first
        # message is announced and delivered rather than sitting until the next tick.
        self._queue.attach(publish=self._publish_snapshot, wake=self._flush_wake.set)
        with self._lock:
            self._collect_new_events()
            # Publish during priming, not one poll later: an unpublished turn state makes the
            # first send after every backend restart fall back to the marker alone.
            self._publish_turn_state()
        self._is_active_watch_observer_owned = self._watch_observer is None
        watch_observer = SharedWatchObserver.build() if self._watch_observer is None else self._watch_observer
        self._active_watch_observer = watch_observer
        # Watch whatever exists now; the 1s poll safety net covers a dir/file created later.
        for directory in (self._state_dir, self._conversations_dir()):
            if directory.is_dir() and watch_observer.subscribe(directory, False, self._wake_handler):
                self._watched_dirs.append(directory)
        self._thread = threading.Thread(target=self._run, name=f"agy-watcher-{self._agent_id}", daemon=True)
        self._thread.start()
        # Its own thread: a flush runs mngr's send, which blocks on a lock and a bounded
        # confirmation, and must never sit on the transcript thread.
        self._flush_thread = threading.Thread(
            target=self._run_flush_worker, name=f"agy-flush-{self._agent_id}", daemon=True
        )
        self._flush_thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        self._flush_wake.set()
        watch_observer = self._active_watch_observer
        self._active_watch_observer = None
        if watch_observer is not None:
            for directory in self._watched_dirs:
                watch_observer.unsubscribe(directory, False, self._wake_handler)
            if self._is_active_watch_observer_owned:
                watch_observer.close()
        self._watched_dirs = []
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._flush_thread is not None:
            # Longer than the transcript thread's: a flush may be inside mngr's send, and
            # abandoning it mid-keystroke would leave a half-typed message in agy's composer.
            self._flush_thread.join(timeout=10.0)
            if self._flush_thread.is_alive():
                # It is inside mngr's send (bounded at 90s), so it will outlive us. Detaching
                # stops it publishing into a dead callback; its settle carries a generation
                # this tracker has since moved past, so it cannot resurrect anything either.
                logger.warning("antigravity: {}'s flush outlived teardown; detaching it", self._agent_id)
            self._flush_thread = None
        # The tracker is NOT dropped: it is the agent's for the agent's life, and a queue held
        # across a watcher restart is still the same live session's. Only detach the wiring.
        self._queue.detach()
        with self._lock:
            for db_path in list(self._connections):
                self._drop_connection_locked(db_path)
        drop_turn_state(self._agent_id)

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._wake.wait(timeout=POLL_INTERVAL_SECONDS)
            self._wake.clear()
            if self._stopping.is_set():
                return
            self._poll_once()

    def _poll_once(self) -> None:
        """One poll tick: adopt the session, collect, publish, emit.

        Extracted from the loop so a test can drive a tick deterministically -- the A3b
        ordering guarantee is between THIS and the flush worker, so a test that cannot
        interleave them cannot see the bug (the original depart-before-arrive test ran on a
        watcher whose poll thread was never started, which is why the race shipped green).
        """
        # The ONLY caller of set_session. Adopting a new agy session discards the old
        # one's queue, so it must never happen as a side effect of a read -- a broadcast
        # asking "is the tap available?" used to be able to trigger exactly that.
        self._queue.set_session(session_token(self._state_dir))
        with self._lock:
            # THE EMBARGO (contract A3b). While a flush holds the claim, this thread must not
            # emit: `_collect_new_events` is destructive, so whichever thread sees the
            # delivered row first is the one that emits it, and this one wakes on agy's own
            # sqlite write (the watchdog handler) -- so it wins essentially every time and
            # puts the committed turn on screen while its chip is still showing. The flush
            # worker is already collecting on its own cadence inside the witness window and
            # releases what it saw only AFTER finish_flush, so skipping the collect here
            # loses nothing; it just stops this thread overtaking that ordering.
            is_embargoed = time.monotonic() < self._emit_embargo_until
            pending = [] if is_embargoed else self._collect_new_events()
            # Published unconditionally, embargo or not: the hold decision and the activity
            # dot must never read a staler transcript than the flush worker is acting on.
            self._publish_turn_state()
        if pending:
            self._on_events(self._agent_id, pending)

    # Scanning

    def _collect_new_events(self) -> list[dict[str, Any]]:
        """Scan every conversation for new/settled rows; append + return newly-emitted events.
        Caller holds ``self._lock``."""
        pending: list[dict[str, Any]] = []
        for conv_id in self._conversation_ids():
            db_path = self._conversations_dir() / f"{conv_id}.db"
            if db_path.is_file():
                self._scan_conversation(conv_id, db_path, pending)
        return pending

    def _scan_conversation(self, conv_id: str, db_path: Path, pending: list[dict[str, Any]]) -> None:
        models = self._models.setdefault(conv_id, _ConversationModels())
        # Model calls first, so a step whose call is already recorded is emitted with its model.
        self._read_generator_models(db_path, models, pending)
        scan_from = self._scan_from.get(conv_id, 0)
        rows = self._read_rows(db_path, scan_from)
        # Advanced over the rows we actually READ, not over the absolute index space. Anchoring
        # it to `scan_from - 1` meant the cursor moved only when the lowest surviving idx was
        # exactly `scan_from`; agy's indices need not start there, so it stuck at 0 and every
        # poll re-read and re-decoded the whole conversation.
        next_scan_from = scan_from
        is_prefix_terminal = True
        is_scan_whole = True
        # The newest row's text when it is a planner step agy is still writing.
        draft_text: str | None = None
        for idx, step_type, status, payload in rows:
            try:
                decoded = decode_step(conv_id, idx, step_type, status, bytes(payload))
            except TruncatedError:
                # This row is mid-write; stop here so it is re-read whole next pass.
                is_scan_whole = False
                break
            draft_text = planner_draft_text(decoded)
            model = models.model_of(decoded)
            for event in parse_step(decoded, model):
                event_id = event["event_id"]
                if event_id in self._emitted_ids:
                    continue
                # Every event on the wire names its agent (the chat it belongs to may span several).
                event["agent_id"] = self._agent_id
                if event["type"] == "assistant_message":
                    self._note_assistant_event(decoded, event, models)
                self._emitted_ids.add(event_id)
                self._index_by_id[event_id] = len(self._events)
                self._events.append(event)
                pending.append(event)
            self._place_silent_planner_usage(decoded, models, pending)
            # Advance only through the unbroken leading run of terminal rows, so a
            # still-running row (and anything after it) is re-scanned until it settles.
            if is_prefix_terminal and decoded.is_terminal:
                next_scan_from = idx + 1
            else:
                is_prefix_terminal = False
        self._scan_from[conv_id] = next_scan_from
        if models.unresolved:
            # agy commits a model call's row just after the step it produced, so this pass may have
            # emitted a step whose call has landed since the read above.
            self._read_generator_models(db_path, models, pending)
        # A scan cut short says nothing about the newest row, so the draft stays as it was.
        if is_scan_whole:
            if draft_text is not None:
                self._reply_draft = (conv_id, draft_text)
            elif self._reply_draft is not None and self._reply_draft[0] == conv_id:
                self._reply_draft = None
            else:
                # The draft, if any, is another conversation's, which this scan says nothing about.
                pass

    def _note_assistant_event(self, step: DecodedStep, event: dict[str, Any], models: _ConversationModels) -> None:
        """Remember a new assistant event against its model call, and give it a silent planner's tokens."""
        if event["model"] == UNKNOWN_MODEL:
            models.unresolved[event["event_id"]] = (step.idx, step.generator_index)
        generator = step.generator_index
        if generator is None:
            return
        models.event_by_generator.setdefault(generator, event["event_id"])
        if event.get("usage") is None:
            moved = models.usage_by_generator.pop(generator, None)
            if moved is not None:
                event["usage"] = moved

    def _place_silent_planner_usage(
        self, step: DecodedStep, models: _ConversationModels, pending: list[dict[str, Any]]
    ) -> None:
        """Count the tokens of a settled planner step that showed nothing, on its model call's tool call.

        The call's first tool call may already be out (it is emitted while it runs), in which case it
        is replaced with the tokens on; otherwise the tokens wait for it.
        """
        if (
            step.step_type_name != "PLANNER_RESPONSE"
            or not step.is_terminal
            or step.usage is None
            or step.generator_index is None
            or step.idx in models.usage_moved_steps
            or f"{step.conv_id}:{step.idx}:assistant" in self._index_by_id
        ):
            return
        models.usage_moved_steps.add(step.idx)
        target = models.event_by_generator.get(step.generator_index)
        if target is None:
            models.usage_by_generator[step.generator_index] = step.usage
            return
        index = self._index_by_id.get(target)
        if index is not None and self._events[index].get("usage") is None:
            self._replace_event_locked(target, {"usage": step.usage}, pending)

    def _read_generator_models(
        self, db_path: Path, models: _ConversationModels, pending: list[dict[str, Any]]
    ) -> None:
        """Read the conversation's new model calls, and give the events waiting on them their model.

        Each row is read once it names a model; a row that names none yet is read again
        next pass. Caller holds ``self._lock``.
        """
        connection = self._connection_locked(db_path)
        if connection is None:
            return
        try:
            rows = connection.execute(_GENERATORS_QUERY, (models.scan_from,)).fetchall()
        except sqlite3.Error:
            # No such table (an older agy), or a transient lock: the steps read decides about the
            # connection, and the events keep the placeholder until a later pass reads the calls.
            return
        is_new_model = False
        # The cursor moves only through the unbroken leading run of rows that name a model, so a row
        # agy has not filled in yet is read again even once a later row names one.
        is_prefix_named = True
        for generator_idx, data in rows:
            if not isinstance(generator_idx, int) or not isinstance(data, (bytes, bytearray, memoryview)):
                continue
            if generator_idx in models.model_by_generator:
                # Read on an earlier pass, behind a row that named no model then.
                if is_prefix_named:
                    models.scan_from = generator_idx + 1
                continue
            try:
                generator = decode_generator_model(bytes(data))
            except TruncatedError:
                generator = None
            if generator is None:
                is_prefix_named = False
                continue
            if is_prefix_named:
                models.scan_from = generator_idx + 1
            models.model_by_generator[generator_idx] = generator.model
            for step_idx in generator.step_indices:
                models.model_by_step[step_idx] = generator.model
            is_new_model = True
        if not is_new_model or not models.unresolved:
            return
        for event_id, (step_idx, generator_idx) in list(models.unresolved.items()):
            model = models.model_by_generator.get(generator_idx) if generator_idx is not None else None
            model = model or models.model_by_step.get(step_idx)
            if model is None:
                continue
            del models.unresolved[event_id]
            self._replace_event_locked(event_id, {"model": model}, pending)

    def _replace_event_locked(self, event_id: str, changes: dict[str, Any], pending: list[dict[str, Any]]) -> None:
        """Replace an emitted event with a copy carrying ``changes``, and send the copy out again.

        A copy rather than an edit in place, since the old dict may already be with a consumer. The
        copy goes out in this pass's batch (taking the old one's place if it is still in it), and the
        client replaces the copy it holds, keyed on the id.
        """
        index = self._index_by_id.get(event_id)
        if index is None:
            return
        previous = self._events[index]
        replacement = {**previous, **changes}
        if replacement == previous:
            return
        self._events[index] = replacement
        for position, queued in enumerate(pending):
            if queued is previous:
                pending[position] = replacement
                return
        pending.append(replacement)

    def _read_rows(self, db_path: Path, scan_from: int) -> list[tuple[int, int, int, bytes]]:
        """Read the steps at/after ``scan_from`` via the held connection. Caller must hold
        ``self._lock`` (the connections are shared across the poll, flush, and detail
        threads, so the lock is what serializes them)."""
        # Read-only + WAL-aware; agy is concurrently writing. A transient lock/checkpoint
        # surfaces as sqlite3.Error -> drop the connection, skip this pass, retry next
        # (dropping also covers a deleted/replaced db file). The query's implicit read
        # transaction ends at fetchall, so the held connection never pins the WAL or
        # blocks agy's checkpoints.
        connection = self._connection_locked(db_path)
        if connection is None:
            return []
        try:
            return connection.execute(_STEPS_QUERY, (scan_from,)).fetchall()
        except sqlite3.Error:
            self._drop_connection_locked(db_path)
            return []

    def _connection_locked(self, db_path: Path) -> sqlite3.Connection | None:
        """The held read-only connection to ``db_path``, opened on first use; None when it will not open."""
        connection = self._connections.get(db_path)
        if connection is None:
            try:
                connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
            except sqlite3.Error:
                return None
            self._connections[db_path] = connection
        return connection

    def _drop_connection_locked(self, db_path: Path) -> None:
        connection = self._connections.pop(db_path, None)
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error as e:
                logger.debug("antigravity: closing the {} connection failed: {}", db_path, e)

    # Read interface (single flat session; subagents not surfaced)

    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def get_tail_events(self, limit: int, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events[-limit:]) if limit > 0 else []

    def get_backfill_events(
        self, before_event_id: str, limit: int, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            index = self._index_by_id.get(before_event_id)
            if index is None:
                return []
            return list(self._events[max(0, index - limit) : index])

    def get_forward_events(
        self, after_event_id: str, limit: int, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            index = self._index_by_id.get(after_event_id)
            if index is None:
                return []
            return list(self._events[index + 1 : index + 1 + limit])

    def get_events_at_offset(self, offset: int, limit: int, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if offset < 0 or limit <= 0:
                return []
            return list(self._events[offset : offset + limit])

    def get_event_offset(self, event_id: str, session_id: str | None = None) -> int:
        with self._lock:
            return self._index_by_id.get(event_id, -1)

    def get_total_event_count(self, session_id: str | None = None) -> int:
        with self._lock:
            return len(self._events)

    def get_event_detail(self, event_id: str) -> dict[str, Any] | None:
        """Full deferred payloads for one event, re-queried from agy's conversation store.

        agy's transcript is a SQLite store rather than a byte-addressable file, so the
        detail read is a single row re-query: the event id embeds its own coordinates
        (``<conv_id>:<idx>:<suffix>``). Stateless -- nothing read here is cached.
        """
        parts = event_id.rsplit(":", 2)
        if len(parts) != 3:
            return None
        conv_id, idx_text, _suffix = parts
        try:
            idx = int(idx_text)
        except ValueError:
            return None
        db_path = self._conversations_dir() / f"{conv_id}.db"
        if not db_path.is_file():
            return None
        with self._lock:
            rows = [row for row in self._read_rows(db_path, idx) if row[0] == idx]
        if not rows:
            return None
        row_idx, step_type, status, payload = rows[0]
        try:
            decoded = decode_step(conv_id, row_idx, step_type, status, bytes(payload))
        except TruncatedError:
            return None
        return parse_step_detail(decoded).get(event_id)

    def read_reply_draft(self, sources: ReplyDraftSources) -> ReplyDraft | None:
        """The planner step agy is writing, as the last scan read it."""
        with self._lock:
            after_event_id = self._events[-1]["event_id"] if self._events else ""
            text = "" if self._reply_draft is None else self._reply_draft[1].strip()
        return ReplyDraft(after_event_id=after_event_id, text=text)

    def get_subagent_metadata(self, subagent_session_id: str) -> dict[str, str] | None:
        return None

    def is_main_session_event(self, event: dict[str, Any]) -> bool:
        return True

    # Queued messages: the queue we hold on agy's behalf
    #
    # Every other harness mirrors a queue its harness keeps. agy parks mid-turn input
    # invisibly inside its TUI, so instead we hold the messages and deliver them ourselves
    # once agy goes idle. These overrides are what make the shared consumers -- the WS
    # snapshot, stop's return block, the tap's availability gate -- see a real queue.

    def set_watch_observer(self, watch_observer: SharedWatchObserver) -> None:
        self._watch_observer = watch_observer

    def set_queue_snapshot_callback(self, callback: QueueSnapshotCallback) -> None:
        self._queue_snapshot_callback = callback

    def set_flush_hooks(self, send: Any, is_alive: Any, note_resent: Any) -> None:
        """Receive the ability to deliver, to tell whether the agent is still alive, and to record a repeat."""
        self._flush_send = send
        self._flush_is_alive = is_alive
        self._flush_note_resent = note_resent

    def get_queued_messages(self) -> list[dict[str, Any]]:
        return self._queue.snapshot()

    def get_queued_block(self) -> str:
        return self._queue.concatenated_block()

    def clear_queue(self) -> None:
        """Drop the queue without delivering it.

        Only for a session that no longer exists. Stop and the tap must NOT use this: it
        cannot distinguish the entries they accounted for from ones the user sent while they
        were working, and wiping the latter leaves them in no state at all.
        """
        self._queue.clear()

    def take_unclaimed_queue(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return the unclaimed queue as one block -- stop's return path."""
        return self._queue.take_unclaimed()

    def take_whole_queue(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return EVERY entry -- stop's restart path, where the send dies too."""
        return self._queue.take_all()

    def claim_queue_for_tap(self) -> tuple[str, tuple[str, ...], int]:
        """Claim the queue on the tap's behalf, so the button greys for its whole run.

        Same primitive the flush worker claims with, which is what makes the two mutually
        exclusive: whichever gets there first, the other is refused.
        """
        return self._queue.begin_flush()

    def release_tap_claim(self, claimed: tuple[str, ...], generation: int) -> None:
        """Hand a tap's claim back unsettled -- the worker delivers, not the tap."""
        self._queue.release_claim(claimed, generation)

    def is_turn_open(self) -> bool:
        """Whether a turn is open, per the bounded predicate (see turn_state)."""
        return self._turn_state.is_hold_required(self._state_dir)

    def turn_state(self) -> TurnState:
        """The shared reading, for the tap/stop executors' cancel interlock."""
        return self._turn_state

    def notify_idle(self) -> list[dict[str, Any]]:
        """The working->IDLE backstop. For agy this ARMS the flush; it never delivers here.

        Delivering on this call would run mngr's send -- a blocking lock, a TUI-ready wait,
        and a confirmation bounded at 90s -- on whichever thread drove the recompute, which
        is normally this watcher's own. That would stall transcript parsing and the activity
        indicator for the duration. So this only wakes the worker and returns the snapshot
        unchanged; the worker checks liveness and does the sending off-thread.
        """
        self._flush_wake.set()
        return self._queue.snapshot()

    def _publish_snapshot(self, snapshot: list[dict[str, Any]]) -> None:
        """The tracker's publisher: it calls this from inside its own lock."""
        callback = self._queue_snapshot_callback
        if callback is not None:
            callback(snapshot)

    def _publish_turn_state(self) -> None:
        """Hand the transcript to the shared reading. Caller holds ``self._lock``."""
        self._turn_state.publish(self._events, self._process_started_at())

    def _process_started_at(self) -> float | None:
        try:
            return (self._state_dir / _PROCESS_STARTED_MARKER_FILENAME).stat().st_mtime
        except OSError:
            return None

    # The flush worker: the ONLY typist

    def _run_flush_worker(self) -> None:
        """Deliver the held queue when no turn is open. Own thread, so a slow send stalls nothing.

        This is the only code in the system that types into agy. ``session.send`` enqueues and
        wakes this loop; a model pick holds its ``/model`` command and wakes this loop; the tap
        cancels and wakes this loop; nothing else delivers. One typist is what removes the
        check-then-act window that let a message land in a live turn.
        """
        while not self._stopping.is_set():
            self._flush_wake.wait(timeout=_FLUSH_RETRY_SECONDS)
            self._flush_wake.clear()
            if self._stopping.is_set():
                return
            try:
                self._attempt_flush()
            # Never let one bad attempt kill the worker.
            except Exception as error:
                logger.opt(exception=error).warning("antigravity: flush attempt failed for {}", self._agent_id)

    def _attempt_flush(self) -> None:
        """One delivery attempt. The gate, the send, and the verdict.

        Order is load-bearing:

        1. **Republish**, always. Level-triggered visibility: an untrack/re-track cycle drops
           the manager's cached queue, and without this nothing restores the chips until the
           next mutation -- A1a's forbidden "resurfaces later".
        2. **Liveness.** mngr's send auto-starts a stopped agent, so delivering to a dead one
           would resurrect it. The queue is RETURNED, never cleared: a message the user sent
           and saw accepted must end up somewhere, and silently deleting it is the swallow
           wearing a different hat.
        3. **Is a turn open?** The whole bug was that this question was never asked. Bounded on
           every rung, so a cancelled or abandoned turn cannot wedge the queue forever.
        4. **Type a held model switch**, alone and ahead of the block. agy runs ``/model``
           without opening a turn, so it cannot ride in the block, whose delivery is witnessed
           by the turn it opens. While a switch stays held, the block waits for a later pass.
        5. **Claim.** The tracker refuses a second claim while one is open, which is the mutual
           exclusion between every typist.
        6. **Send, then look.** mngr's ack is the busy marker's mtime, which advances even for
           a message that merely parked -- so the ack is not evidence. The evidence is agy's
           own store gaining a user turn whose text is ours.
        7. **Embargo the poll thread** for the span of the send, so the turn our block becomes
           departs the queue before it arrives in the transcript (A3b) no matter which thread
           happened to scan the row first.
        """
        send, is_alive = self._flush_send, self._flush_is_alive
        if send is None or is_alive is None:
            return
        self._queue.republish()
        if not self._queue.has_entries() and self._queue.model_command() is None:
            return
        if not is_alive():
            # HELD, not taken. "Returned to the composer" is the RESPONSE to a stop request;
            # this is a background thread with no response, so taking the entries here would
            # not return them anywhere -- it would destroy them (never Delivered, never
            # Returned), which is the swallow rung 2 above exists to forbid. They stay queued
            # and on screen instead: deliverable if the agent comes back, and recoverable
            # through stop, which does have somewhere to put them.
            logger.debug("antigravity: holding the queue for {} -- it is not alive", self._agent_id)
            return
        if self.is_turn_open():
            # A turn opened before we got here, so anything presented as "about to be typed"
            # is genuinely parked now and must read as queued rather than Sending.
            self._queue.demote_pending()
            return
        if not self._type_held_model_command(send):
            return
        block, claimed, generation = self._queue.begin_flush()
        if not claimed:
            return
        before = self._turn_state.user_turn_texts()
        first_flushed_at = self._queue.note_flush_began(claimed, time.time())
        delivered: tuple[str, ...] = ()
        witnessed: list[dict[str, Any]] = []
        try:
            # Mute the poll thread for the span of this flush, so the turn our block becomes
            # cannot be emitted by it before the entry departs below. Set INSIDE the try, so
            # every path out of here runs the finally that clears it.
            self._emit_embargo_until = time.monotonic() + _EMIT_EMBARGO_CEILING_SECONDS
            if send(block):
                delivered, witnessed = self._observe_delivery(before, block, claimed)
                if first_flushed_at is not None and delivered and self._flush_note_resent is not None:
                    self._flush_note_resent(block, first_flushed_at - TRANSCRIPT_CLOCK_SLACK_SECONDS)
        finally:
            # DEPART BEFORE ARRIVE (contract A3b). The queue entry is removed FIRST, and only
            # then are the transcript events it turned into released. Emitting as we found them
            # -- which is what the witness loop used to do -- put the committed turn on screen
            # while the entry was still showing as Sending: one message in two states at once,
            # and the "chat, then still queued, then gone" blip.
            self._queue.finish_flush(claimed, generation, delivered=delivered)
            if not delivered:
                # No immediate re-arm: the retry cadence is this loop's own timeout. Re-arming
                # here turned a persistently failing send into a hot loop that re-pasted the
                # whole block, re-ran discovery and re-broadcast on every iteration.
                logger.info("antigravity: {} did not witness a turn for its block", self._agent_id)
            if witnessed:
                self._on_events(self._agent_id, witnessed)
            # Cleared LAST, after the witnessed batch has gone out. Clearing it before that
            # emit would let the poll thread wake in between and ship a later row first,
            # inverting the transcript -- the ordering this whole embargo exists to protect.
            self._emit_embargo_until = 0.0

    def _type_held_model_command(self, send: Callable[[str], bool]) -> bool:
        """Type a held model switch, if any; returns whether the held block may follow on this pass.

        Typed here rather than by the switch request, so it never lands in a live turn. While a
        switch stays held (a failed send, or a newer pick), the block waits so it runs on the pick.
        """
        model_command = self._queue.model_command()
        if model_command is None:
            return True
        # Settled even when the send raises, so the attempt counts toward the switch's bound and
        # the block behind it is not held forever.
        is_delivered = False
        try:
            is_delivered = send(model_command)
        finally:
            self._queue.settle_model_command(model_command, is_delivered=is_delivered)
            held_command = self._queue.model_command()
            if held_command == model_command:
                # Waiting a retry cadence behind the failed switch, the block is parked, not on
                # its way. A newer pick has already woken the worker, so its block stays Sending.
                self._queue.demote_pending()
        return held_command is None

    def _observe_delivery(
        self, before: tuple[str, ...], block: str, claimed: tuple[str, ...]
    ) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
        """Which claimed ids agy committed, plus the events seen while looking.

        Returns ``(delivered_ids, witnessed_events)``. It deliberately does NOT emit those
        events itself: the caller releases them only after the queue entry has been removed,
        so the turn never appears while its entry is still on screen (contract A3b).

        NOT "did a turn open": a turn opened by the human at the tmux pane, or by ``mngr
        message`` from cron, would resolve our entries while our block sat parked. The text is
        the only thing that identifies the block as ours.

        Measured on agy 1.1.20, a newline-joined block commits as exactly one turn (an embedded
        newline is inserted in the composer, not submitted), so the whole-block arm is the live
        path. The prefix arm is defence in depth for a block that only partly committed.
        """
        deadline = time.monotonic() + self._delivery_witness_seconds
        # ENTRIES, not the block's lines. The prefix arm's count indexes `claimed`, which is
        # per-entry, and an entry may itself contain newlines -- counting lines resolved MORE
        # entries than agy had committed, and the surplus was destroyed: never sent, never
        # returned. Resolved here once; a claim's contents cannot change under it.
        contents = self._claimed_contents(claimed)
        witnessed: list[dict[str, Any]] = []
        is_deadline_passed = False
        while not is_deadline_passed:
            # Rescan here rather than waiting on the transcript thread's cadence: the verdict
            # must not depend on another thread having ticked, and a row agy has already
            # written should be seen the moment we look.
            with self._lock:
                witnessed.extend(self._collect_new_events())
                self._publish_turn_state()
            for text in self._turn_state.user_turn_texts()[len(before) :]:
                cleaned = text.strip()
                if cleaned == block.strip():
                    return claimed, witnessed
                covered = _covered_prefix(contents, cleaned)
                if covered:
                    return claimed[:covered], witnessed
            is_deadline_passed = time.monotonic() >= deadline
            if not is_deadline_passed:
                # Waiting on the stop event rather than sleeping: teardown interrupts the
                # witness window immediately instead of after the full deadline, and the
                # worker cannot sit blind while its watcher is being shut down.
                if self._stopping.wait(_DELIVERY_POLL_SECONDS):
                    return (), witnessed
        return (), witnessed

    def _claimed_contents(self, claimed: tuple[str, ...]) -> tuple[str, ...]:
        """The claimed entries' texts in claim order, or () if any of them has gone.

        ``begin_flush`` deliberately leaves claimed entries in the queue, so this is a lookup
        rather than something the caller has to carry. Empty on ANY miss: a short tuple would
        silently shift the prefix arm onto the wrong entries, which is the bug it fixes.
        """
        by_id = {str(entry["queued_id"]): str(entry["content"]) for entry in self._queue.snapshot()}
        if not all(queued_id in by_id for queued_id in claimed):
            return ()
        return tuple(by_id[queued_id] for queued_id in claimed)


def _covered_prefix(contents: tuple[str, ...], committed: str) -> int:
    """How many leading ENTRIES of the block ``committed`` accounts for (0 = none).

    The count indexes the claim, so it must be entries rather than lines: entries are joined
    with newlines to form the block but may contain newlines of their own.

    Whole-block equality is handled by the caller; this is only the partial arm.
    """
    if not committed:
        return 0
    for count in range(len(contents) - 1, 0, -1):
        if committed == "\n".join(contents[:count]).strip():
            return count
    return 0
