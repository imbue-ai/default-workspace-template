"""Re-tag chat agents' memory-shedding priority from live workspace activity.

The launch wrapper tags every agent's ``oom_score_adj`` once at startup (see
``system/services/oom_priority``). This engine keeps *chat* agents' scores current: a chat
the user is engaged with is protected from an out-of-memory shed, a chat left
untouched long enough climbs past the worker band so that it is shed before
the worker a live chat just spawned, and one left for hours more climbs on to
the top of the scale.

Signals, and where each comes from:

- **open** / **visible** -- the chat page's presence in each page instance, reported by
  the page itself through the chat app's presence route and aggregated by the
  ``PresenceTracker`` (open while any instance has an unexpired visible or hidden
  report, visible while any instance's last report says so),
- **input** -- a person pressing a key or the pointer in the chat's page, reported on the
  same route,
- **messaged** -- a message sent through the chat app's send route; drives a
  recency ranking across all chats, newest-first,
- **running** -- the chat's mngr lifecycle state, pushed in from the observe
  stream via ``record_running_chats``. Entering a running state counts as
  engagement (it is the only evidence of a message sent outside the UI -- by
  ``mngr message`` or by another agent), and staying in one marks the chat
  mid-turn, which suspends its staleness climb until the turn ends. The chat app
  also reports a chat waiting on one of its harness's own background tasks as
  mid-turn, but not one waiting only on ``run_in_background`` commands,
- **idle recurring** -- a chat a key points at whose status is ``idle``, named by the
  caller's ``list_idle_recurring_chat_ids`` on every pass. The workspace's own
  programs start a recurring chat, never a user directly, so while it is idle it is
  placed at ``bands.IDLE_RECURRING_CHAT`` and none of the signals above protects it.

Idle time is measured against the most recent message, input, or running edge, wall-clock, with
the agent's own process-start time as a floor so a freshly revived chat counts as
fresh. Across a system-interface restart the message stamps are re-seeded from
the durable client-activity log (``seed_last_message_times``), so a restart does
not hand every chat a fresh grace period.

Only chats are managed. Workers and the primary (services) agent are
excluded by the caller's ``list_chat_ids`` (they keep their launch bands --
workers stay maximally expendable, the primary stays pinned), so opening,
switching to, or messaging one of them never moves its score. A chat with no live
process (dormant, revives on its next message) is simply skipped until its
process exists.

Re-tagging is event-driven plus a slow sweep, and once started, every pass runs
on one background thread. The events (a presence report that changes whether a chat is
open or visible or carries input, a send, a lifecycle change) cover everything that *raises* a
chat's protection; each only asks the pass thread for a pass, so no request waits
on one and a burst of them costs one pass. The sweep exists because staleness is
the one signal that changes with no event to announce it -- a chat crosses a ramp
threshold simply by sitting there, and a page that vanished without its closing
report stops counting only by expiry. A pass reads the pid registry once for every
chat and ``/proc`` once per registered process, which is why it must never run on
request threads: with dozens of chats, one pass per heartbeat piled request
threads up until the chat app stopped answering. The messaged-revive path is
race-free: the send blocks until the revived process is ready (and the launch
wrapper registers its pid before that), and the send route records the message
only after the send returns, so the pass's pid lookup finds the live process.

The band arithmetic lives in ``oom_priority.bands`` (the stdlib-only, testable
policy); this engine only holds the activity state and drives the writes. All
collaborators are injected so the engine is unit-testable without ``/proc``, the
agent manager, or the pid registry.
"""

import threading
import time
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from typing import Final

from loguru import logger
from oom_priority import bands

from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceTracker
from imbue.chat.presence import PresenceTransition
from imbue.chat.primitives import ChatId

# How often the sweep re-evaluates staleness. The ramp is measured in hours, so
# minute-granularity is ample, and a pass costs a read of the whole pid registry.
SWEEP_INTERVAL_SECONDS: Final[float] = 60.0

# The least time between two passes. A burst of events (the lifecycle changes of a
# workspace discovering dozens of agents at once, say) collapses into one pass per
# interval; a band written this much later changes nothing about which chat a shed picks.
MIN_PASS_INTERVAL_SECONDS: Final[float] = 2.0

# A pass that takes this long is logged: it reads ``/proc`` for every registered process,
# and a slow one is the first sign of the workspace being too busy for it.
_SLOW_PASS_WARN_SECONDS: Final[float] = 5.0


def _no_idle_recurring_chats() -> tuple[ChatId, ...]:
    return ()


class ChatOomPrioritizer:
    """Holds chat activity state and re-tags each chat's ``oom_score_adj``.

    ``list_chat_ids`` returns the ids of the chats to manage (the caller excludes workers and
    the primary agent). ``resolve_pids_by_chat_id`` maps the given chats to their active
    agents' live main-process pids (codex runs two) in one call, so a pass reads the pid
    registry once rather than once per chat; a chat with no running process may be absent
    or map to an empty list. ``set_adj`` writes ``oom_score_adj`` for a pid (best-effort;
    its return value is ignored); None makes an inert prioritizer that still accepts every
    report but computes nothing, writes nothing, and runs no sweep.
    ``resolve_process_started_at`` returns the epoch time at which a
    chat's claude process last started, or None when unknown; it floors the
    engagement clock so a revived chat is never treated as stale. ``clock``
    supplies wall-clock epoch seconds -- absolute, not monotonic, because idle
    time is compared against filesystem mtimes and seeded log timestamps.
    ``presence`` holds the per-instance presence reports the open and visible
    signals are read from; one on the same clock is built when none is given.
    ``list_idle_recurring_chat_ids`` returns the chats a key points at whose status
    word is ``idle``, as the chat app answers every chat's status, and trusted as it is.
    Each pass places those chats at ``bands.IDLE_RECURRING_CHAT`` whatever their other
    signals, and every other chat by its signals; a chat that turns idle with no event to ask
    for a pass gets there at the next sweep. The default names no chat.
    """

    def __init__(
        self,
        *,
        list_chat_ids: Callable[[], Iterable[ChatId]],
        resolve_pids_by_chat_id: Callable[[Sequence[ChatId]], Mapping[ChatId, Sequence[int]]],
        set_adj: Callable[[int, int], bool] | None,
        resolve_process_started_at: Callable[[ChatId], float | None],
        clock: Callable[[], float] = time.time,
        sweep_interval_seconds: float = SWEEP_INTERVAL_SECONDS,
        min_pass_interval_seconds: float = MIN_PASS_INTERVAL_SECONDS,
        presence: PresenceTracker | None = None,
        list_idle_recurring_chat_ids: Callable[[], Iterable[ChatId]] = _no_idle_recurring_chats,
    ) -> None:
        self._list_chat_ids = list_chat_ids
        self._list_idle_recurring_chat_ids = list_idle_recurring_chat_ids
        self._resolve_pids_by_chat_id = resolve_pids_by_chat_id
        self._set_adj = set_adj
        self._resolve_process_started_at = resolve_process_started_at
        self._clock = clock
        self._sweep_interval_seconds = sweep_interval_seconds
        self._min_pass_interval_seconds = min_pass_interval_seconds
        self._lock = threading.Lock()
        self._presence = presence if presence is not None else PresenceTracker(clock=clock)
        # chat_id -> time of its most recent message, for recency ranking.
        self._last_message_at: dict[ChatId, float] = {}
        # chat_id -> time of its most recent engagement of *any* kind (messaged,
        # input in its page, or either edge of a turn), for the staleness clock.
        self._last_engaged_at: dict[ChatId, float] = {}
        # Chats whose active agent is in a running lifecycle state, i.e. mid-turn.
        self._running: set[ChatId] = set()
        # Set by every ``reapply`` once the pass thread runs; the thread clears it as it
        # takes a pass. A set event is never lost: a pass recomputes everything.
        self._pass_wanted = threading.Event()
        self._pass_stop = threading.Event()
        self._pass_thread: threading.Thread | None = None

    def start(self) -> None:
        """Apply the current state once on this thread, then start the pass thread.

        Separate from construction so tests (and any caller that only wants the
        event-driven behaviour) can drive ``record_*``/``reapply`` directly
        without a background thread. Does nothing without a ``set_adj``.
        """
        if self._set_adj is None:
            return
        self.reapply()
        self._pass_stop.clear()
        self._pass_wanted.clear()
        thread = threading.Thread(target=self._run_passes, daemon=True, name="oom-chat-passes")
        self._pass_thread = thread
        thread.start()

    def stop(self) -> None:
        """Stop the pass thread; a pass already running finishes. Idempotent; safe if ``start`` never ran."""
        self._pass_stop.set()
        self._pass_wanted.set()
        thread = self._pass_thread
        if thread is not None:
            thread.join(timeout=5)
            self._pass_thread = None

    def seed_last_message_times(self, last_message_at_by_chat_id: dict[ChatId, float]) -> None:
        """Seed per-chat last-message times from a durable record, at startup.

        Without this, a system-interface restart would leave every chat with no
        message history and so no recency ranking, and would reset the staleness
        clock to each chat's process-start time -- handing a chat that has been up
        and untouched for days a fresh grace period. Only ever moves a stamp
        forward, so seeding cannot un-engage a chat that was already reported.
        """
        with self._lock:
            for chat_id, messaged_at in last_message_at_by_chat_id.items():
                self._stamp_message_locked(chat_id, messaged_at)

    def record_presence(self, chat_id: ChatId, report: PresenceReport, is_owner_page: bool) -> PresenceTransition:
        """Apply one page instance's presence report about one chat, re-tag if it changed anything, and say what.

        The report replaces that instance's standing one unless it is numbered at or
        below it (self-healing: the page's heartbeat corrects any missed one). Non-chat
        ids are accepted and ignored by the pass, which only iterates the managed chats.
        A visitor's page counts here as the owner's does: ``is_owner_page`` decides only
        who watches the chat for notifications (``presence.py``).

        Engagement is stamped on a person's input in the page, never on visibility: a page
        becomes visible again without anyone there (a heartbeat returning after its report
        expired, a reload, a desktop switch), and a window left visible and untouched is not
        continuing engagement. A report that leaves the chat as open and as visible as
        it was (the heartbeat, almost always) asks for no pass unless it stamped: every band it
        would write is already written, and a page that vanished unannounced stops counting by
        expiry, which the sweep notices.
        """
        transition = self._presence.record(chat_id, report, is_owner_page)
        if report.is_input:
            now = self._clock()
            with self._lock:
                self._stamp_engagement_locked(chat_id, now, "input in its page")
            self.reapply()
            return transition
        if transition.is_open_changed or transition.is_visible_changed:
            self.reapply()
        return transition

    def record_message(self, chat_id: ChatId) -> None:
        """Stamp a chat as just-messaged so it ranks newest, then re-tag every chat."""
        now = self._clock()
        with self._lock:
            self._stamp_message_locked(chat_id, now, "a message")
        self.reapply()

    def forget_chat(self, chat_id: ChatId) -> None:
        """Drop a destroyed chat's presence so its reports never count again."""
        self._presence.forget_chat(chat_id)

    def record_running_chats(self, running_ids: Iterable[ChatId]) -> None:
        """Record which chats are currently mid-turn, then re-tag if it changed.

        A chat waiting on one of its harness's own background tasks counts as mid-turn:
        a shed would end the task unreported. One waiting only on ``run_in_background``
        commands does not, since the runner outlives a shed and its report revives the
        chat. Called on every lifecycle change and whenever a chat's pending background
        tasks change. Both edges of a turn stamp engagement: entering a running state
        means something addressed the chat (for one driven from outside the UI this is
        the only evidence it is still in use), and leaving one means it was active up
        to that moment -- without the second stamp a chat that ran for three days would
        read as three days idle the instant its turn ended, and jump straight to the
        top of the scale. Between the two edges the chat is exempt from the climb entirely.

        The ids may include workers and the primary agent (own chats under the own-chat
        rule); they are ignored by the pass, which only iterates the managed chats.
        """
        now = self._clock()
        with self._lock:
            new_running = set(running_ids)
            if new_running == self._running:
                return
            for chat_id in new_running ^ self._running:
                cause = "its turn started" if chat_id in new_running else "its turn ended"
                self._stamp_engagement_locked(chat_id, now, cause)
            self._running = new_running
        self.reapply()

    def reapply(self) -> None:
        """Have every managed chat's ``oom_score_adj`` recomputed and written.

        Once ``start`` has run this only asks the pass thread for a pass and returns, so
        ``record_*`` returning means the activity was accepted, not that its band is
        written; the thread writes it moments later. Before ``start`` (and after
        ``stop``, or should the thread have died) the pass runs on the caller's thread.
        Does nothing without a ``set_adj``.
        """
        if self._set_adj is None:
            return
        thread = self._pass_thread
        if thread is None or not thread.is_alive():
            self._reapply_once()
            return
        self._pass_wanted.set()

    def _run_passes(self) -> None:
        """Run a pass whenever one is asked for, and at least once every sweep interval, until stopped.

        Every pass recomputes every chat, so one an event asked for also serves as the
        sweep. A pass that cannot read the registry or ``/proc`` is logged and the next
        one retries; any other error ends the thread (its traceback reaches the
        supervisor log), after which passes run on the requesting threads again, as
        they did before the thread existed.
        """
        while not self._pass_stop.is_set():
            self._pass_wanted.wait(timeout=self._sweep_interval_seconds)
            self._pass_wanted.clear()
            if self._pass_stop.is_set():
                return
            self._run_one_pass_logging_failures()
            # Pace the passes, so a burst of events costs one pass per interval.
            self._pass_stop.wait(timeout=self._min_pass_interval_seconds)

    def _run_one_pass_logging_failures(self) -> None:
        started_at = time.monotonic()
        try:
            self._reapply_once()
        except OSError as e:
            logger.opt(exception=e).warning("Re-tagging chats' memory priority failed; the next pass retries")
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_PASS_WARN_SECONDS:
            logger.warning("Re-tagging chats' memory priority took {:.1f}s", elapsed_seconds)

    def _reapply_once(self) -> None:
        """One pass: recompute and write every managed chat's ``oom_score_adj``.

        Snapshots the activity state under the lock, then classifies, ranks by
        recency, resolves every chat's pids in one registry read, and writes its band to
        each -- all outside the lock, so a write (or a call into the agent manager / pid
        registry) never blocks a concurrent activity report. Chats with no live process
        are skipped. Idempotent: two passes over the same state write the same bands.
        """
        set_adj = self._set_adj
        if set_adj is None:
            return
        with self._lock:
            running_ids = set(self._running)
            last_message_at = dict(self._last_message_at)
            last_engaged_at = dict(self._last_engaged_at)

        now = self._clock()
        open_ids = self._presence.open_chat_ids()
        visible_ids = self._presence.visible_chat_ids()
        chat_ids = list(self._list_chat_ids())
        idle_recurring_ids = set(self._list_idle_recurring_chat_ids())

        # Rank the chats that have been messaged, newest first (rank 0 = most
        # recent). A chat never messaged this session is absent from this map, so
        # ``rank_by_id.get`` returns None and it gets no recency bonus -- it must
        # not be treated as if it were the most recently messaged.
        messaged_newest_first = sorted(
            (cid for cid in chat_ids if cid in last_message_at),
            key=lambda cid: last_message_at[cid],
            reverse=True,
        )
        rank_by_id = {cid: rank for rank, cid in enumerate(messaged_newest_first)}

        pids_by_chat_id = self._resolve_pids_by_chat_id(chat_ids)
        for chat_id in chat_ids:
            pids = pids_by_chat_id.get(chat_id, ())
            if not pids:
                continue
            is_visible = chat_id in visible_ids
            is_open = chat_id in open_ids
            adj = bands.chat_agent_oom_score_adj(
                is_open=is_open,
                is_visible=is_visible,
                recency_rank=rank_by_id.get(chat_id),
                idle_seconds=self._idle_seconds(chat_id, last_engaged_at, now),
                is_mid_turn=chat_id in running_ids,
                is_idle_recurring=chat_id in idle_recurring_ids,
            )
            for pid in pids:
                set_adj(pid, adj)

    def last_engaged_at(self, chat_id: ChatId) -> float | None:
        """When ``chat_id`` was last engaged with, the clock its staleness is measured on, or None if unknown.

        Any chat id is answered, a worker's included: its turns' edges are stamped like a chat's."""
        with self._lock:
            stamped = self._last_engaged_at.get(chat_id)
        return self._latest_engagement(chat_id, stamped)

    def _latest_engagement(self, chat_id: ChatId, stamped: float | None) -> float | None:
        """The later of a chat's engagement stamp and its process's start, or None when neither is known.

        The process-start time floors the answer: a chat revived a minute ago is fresh whatever its
        message history says, and for a chat we have no recorded engagement for at all it is the only
        evidence available -- an untouched process that started days ago is genuinely abandoned.
        """
        candidates = [at for at in (stamped, self._resolve_process_started_at(chat_id)) if at is not None]
        return max(candidates) if candidates else None

    def _idle_seconds(self, chat_id: ChatId, last_engaged_at: dict[ChatId, float], now: float) -> float | None:
        """How long ``chat_id`` has gone without engagement, or None if unknown."""
        latest = self._latest_engagement(chat_id, last_engaged_at.get(chat_id))
        return None if latest is None else max(0.0, now - latest)

    def _stamp_engagement_locked(self, chat_id: ChatId, at: float, cause: str | None = None) -> None:
        """Record engagement with ``chat_id``, never moving the stamp backwards; a ``cause`` is logged."""
        previous = self._last_engaged_at.get(chat_id)
        if previous is None or at > previous:
            self._last_engaged_at[chat_id] = at
        if cause is not None:
            logger.debug("Chat {} counts as in use: {}", chat_id, cause)

    def _stamp_message_locked(self, chat_id: ChatId, at: float, cause: str | None = None) -> None:
        """Record a message to ``chat_id`` (which is also engagement with it); a ``cause`` is logged."""
        previous = self._last_message_at.get(chat_id)
        if previous is None or at > previous:
            self._last_message_at[chat_id] = at
        self._stamp_engagement_locked(chat_id, at, cause)
