"""Unit tests for the chat OOM prioritizer.

The engine is exercised with injected collaborators: a fixed chat-id list, a pid
resolver backed by a dict, a manually-advanced clock, a presence tracker on that
clock, a dict of process-start times, and a capturing ``set_adj`` so the exact
``oom_score_adj`` written per pid is asserted against the band policy.
"""

import threading
import time
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Sequence

from oom_priority import bands

from imbue.chat.oom_prioritizer import ChatOomPrioritizer
from imbue.chat.presence import PresenceReport
from imbue.chat.presence import PresenceState
from imbue.chat.presence import PresenceTracker
from imbue.chat.primitives import ChatId
from imbue.mngr.utils.polling import poll_until

_HOUR = 3600.0
_AGED = bands.CHAT_STAGES["aged"]


class _Harness:
    """Wires a prioritizer to in-memory fakes and records every band write."""

    def __init__(
        self,
        chat_ids: list[str],
        pids: dict[str, int | list[int]],
        sweep_interval_seconds: float = 3600.0,
        min_pass_interval_seconds: float = 0.0,
        # The chats the prioritizer is told are idle recurring ones; None builds it without that collaborator.
        idle_recurring_chat_ids: list[str] | None = None,
    ) -> None:
        self.chat_ids = [ChatId(chat_id) for chat_id in chat_ids]
        self.idle_recurring_chat_ids = [ChatId(chat_id) for chat_id in idle_recurring_chat_ids or []]
        self.pids = pids
        self.writes: list[tuple[int, int]] = []
        # Wall-clock epoch seconds, advanced explicitly by tests. Starts at a
        # plausible epoch rather than 0 so idle arithmetic never goes negative.
        self.now = 1_700_000_000.0
        self.process_started_at: dict[ChatId, float] = {}
        self.reports_sent = 0
        self.registry_reads = 0
        # While set, every registry read raises it, as an unreadable registry directory would.
        self.registry_error: OSError | None = None
        # ``time.monotonic()`` at each pass's registry read, for asserting how far apart passes are.
        self.pass_started_at: list[float] = []
        # A band write blocks here while a test holds the gate closed, so the test can act mid-pass.
        self.write_gate = threading.Event()
        self.write_gate.set()

        def build_prioritizer(
            **idle_recurring_collaborator: Callable[[], Iterable[ChatId]],
        ) -> ChatOomPrioritizer:
            return ChatOomPrioritizer(
                list_chat_ids=lambda: list(self.chat_ids),
                resolve_pids_by_chat_id=self._resolve_pids_by_chat_id,
                set_adj=self._set_adj,
                resolve_process_started_at=self.process_started_at.get,
                clock=lambda: self.now,
                sweep_interval_seconds=sweep_interval_seconds,
                # Tests drive passes by hand or wait for them with ``poll_until``; pacing would only slow them.
                min_pass_interval_seconds=min_pass_interval_seconds,
                presence=PresenceTracker(clock=lambda: self.now),
                **idle_recurring_collaborator,
            )

        self.prioritizer = (
            build_prioritizer()
            if idle_recurring_chat_ids is None
            else build_prioritizer(list_idle_recurring_chat_ids=lambda: list(self.idle_recurring_chat_ids))
        )

    def report(self, chat_id: str, state: PresenceState, instance_id: str = "page-1", is_input: bool = False) -> None:
        self.reports_sent += 1
        self.prioritizer.record_presence(
            ChatId(chat_id),
            PresenceReport(
                instance_id=instance_id,
                client_id="client-1",
                state=state,
                is_focused=False,
                is_input=is_input,
                sequence=self.reports_sent,
            ),
        )

    def _resolve_pids_by_chat_id(self, chat_ids: Sequence[ChatId]) -> dict[ChatId, list[int]]:
        self.registry_reads += 1
        self.pass_started_at.append(time.monotonic())
        if self.registry_error is not None:
            raise self.registry_error
        return {chat_id: self._pids_of(chat_id) for chat_id in chat_ids}

    def _pids_of(self, chat_id: ChatId) -> list[int]:
        pids = self.pids.get(chat_id, [])
        return [pids] if isinstance(pids, int) else pids

    def _set_adj(self, pid: int, adj: int) -> bool:
        self.write_gate.wait(timeout=5.0)
        self.writes.append((pid, adj))
        return True

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def latest_adj_by_pid(self) -> dict[int, int]:
        """The last band written per pid (a reapply rewrites all managed pids)."""
        result: dict[int, int] = {}
        for pid, adj in self.writes:
            result[pid] = adj
        return result


def _fresh(*, is_open: bool, is_visible: bool, recency_rank: int | None) -> int:
    return bands.chat_agent_oom_score_adj(
        is_open=is_open,
        is_visible=is_visible,
        recency_rank=recency_rank,
        idle_seconds=0.0,
        is_mid_turn=False,
    )


def test_open_and_visible_chat_is_more_protected_than_a_closed_one() -> None:
    h = _Harness(chat_ids=["a", "b"], pids={"a": 10, "b": 20})
    h.report("a", PresenceState.VISIBLE)
    latest = h.latest_adj_by_pid()
    # ``a`` is open+visible; ``b`` is closed. Neither messaged, so no recency bonus.
    assert latest[10] == _fresh(is_open=True, is_visible=True, recency_rank=None)
    assert latest[20] == _fresh(is_open=False, is_visible=False, recency_rank=None)
    assert latest[10] < latest[20]


def test_more_recently_messaged_chat_ranks_more_protected() -> None:
    h = _Harness(chat_ids=["a", "b"], pids={"a": 10, "b": 20})
    # Message ``a`` first, then ``b``. Neither has an open tab, so only recency
    # differentiates them and ``b`` (newer) must end up more protected than ``a``.
    h.prioritizer.record_message(ChatId("a"))
    h.advance(60.0)
    h.prioritizer.record_message(ChatId("b"))
    latest = h.latest_adj_by_pid()
    assert latest[20] < latest[10]
    assert latest[20] == _fresh(is_open=False, is_visible=False, recency_rank=0)


def test_a_hidden_page_counts_as_open_but_not_visible() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.HIDDEN)
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=False, recency_rank=None)


def test_visible_in_any_client_makes_the_chat_visible() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.HIDDEN, instance_id="desktop")
    h.report("a", PresenceState.VISIBLE, instance_id="phone")
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=True, recency_rank=None)
    # The phone puts it away; the desktop still has it open.
    h.report("a", PresenceState.CLOSED, instance_id="phone")
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=False, recency_rank=None)


def test_an_unrefreshed_report_expires() -> None:
    # A page that vanished without its pagehide (a crashed tab) stops counting once
    # its heartbeat has been missing for the expiry window.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.VISIBLE)
    h.advance(11 * 60.0)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=False, is_visible=False, recency_rank=None)


def test_a_heartbeat_keeps_the_report_alive() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.VISIBLE)
    for _ in range(12):
        h.advance(60.0)
        h.report("a", PresenceState.VISIBLE)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=True, recency_rank=None)


def test_every_process_of_a_chat_gets_its_band() -> None:
    # A codex chat runs a TUI and an app-server daemon; a shed picks either, so both must
    # carry the chat's current band rather than one keeping its launch band.
    h = _Harness(chat_ids=["a", "b"], pids={"a": [10, 11], "b": 20})
    h.report("a", PresenceState.VISIBLE)
    latest = h.latest_adj_by_pid()
    assert latest[10] == latest[11] == _fresh(is_open=True, is_visible=True, recency_rank=None)
    assert latest[20] == _fresh(is_open=False, is_visible=False, recency_rank=None)


def test_dormant_chat_without_a_live_pid_is_skipped() -> None:
    # ``b`` has no live pid, so it is skipped while ``a`` is tagged.
    h = _Harness(chat_ids=["a", "b"], pids={"a": 10})
    h.report("a", PresenceState.HIDDEN)
    h.report("b", PresenceState.HIDDEN)
    assert set(h.latest_adj_by_pid()) == {10}


def test_revived_chat_is_tagged_on_the_next_reapply() -> None:
    # Dormant: no pid yet, so the first report tags nothing.
    h = _Harness(chat_ids=["a"], pids={})
    h.report("a", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("a"))
    assert h.writes == []
    # A later activity report (e.g. the user messages the now-revived chat) finds
    # its live process and re-tags it -- the re-resolution is idempotent per report.
    h.pids["a"] = 10
    h.prioritizer.reapply()
    # ``a`` was messaged (rank 0), so it earns the recency bonus on top of open+visible.
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=True, recency_rank=0)


def test_non_chat_ids_in_the_report_are_ignored() -> None:
    # The frontend reports every tab; a worker/primary id that slips into the sets
    # must never be written, because it is not among the managed chat ids.
    h = _Harness(chat_ids=["chat"], pids={"chat": 10, "worker": 99})
    h.report("chat", PresenceState.HIDDEN)
    h.report("worker", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("worker"))
    assert set(h.latest_adj_by_pid()) == {10}


def test_a_closed_report_releases_the_chat() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.VISIBLE)
    protected = h.latest_adj_by_pid()[10]
    # The tab is closed; after the page's closed report ``a`` is neither open nor visible
    # and becomes the most-expendable (base) chat again.
    h.report("a", PresenceState.CLOSED)
    reverted = h.latest_adj_by_pid()[10]
    assert reverted > protected
    assert reverted == _fresh(is_open=False, is_visible=False, recency_rank=None)


def test_a_chat_left_alone_is_shed_before_a_freshly_spawned_worker() -> None:
    """The whole point of the staleness ramp, end to end.

    ``left`` was last messaged long enough ago to have aged, and its tab is still
    open; ``live`` was just messaged and spawned the worker the user actually cares
    about. The chat left alone must end up more expendable than the worker band,
    and the live one less.
    """
    h = _Harness(chat_ids=["left", "live"], pids={"left": 10, "live": 20})
    h.report("left", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("left"))
    ten_minutes = 10 * 60.0
    for _ in range(int(_AGED.idle_seconds // ten_minutes)):
        h.advance(ten_minutes)
        h.report("left", PresenceState.HIDDEN)
    h.report("live", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("live"))

    latest = h.latest_adj_by_pid()
    assert latest[10] > bands.WORKER_AGENT
    assert latest[20] < bands.WORKER_AGENT
    # By then it is shed before a browser tab too.
    assert latest[10] > bands.SHARED_BROWSER


def test_idle_time_alone_re_tags_a_chat_with_no_new_reports() -> None:
    # Nothing happens except time passing: the sweep's job. The same chat, same
    # presence, gets progressively more expendable on each reapply.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.prioritizer.record_message(ChatId("a"))
    fresh = h.latest_adj_by_pid()[10]
    h.advance(_AGED.idle_seconds / 2)
    h.prioritizer.reapply()
    halfway = h.latest_adj_by_pid()[10]
    h.advance(_AGED.idle_seconds / 2)
    h.prioritizer.reapply()
    aged = h.latest_adj_by_pid()[10]
    h.advance(_AGED.idle_seconds)
    h.prioritizer.reapply()
    long_after = h.latest_adj_by_pid()[10]
    assert fresh < halfway < aged
    assert aged == long_after == _AGED.adj


def test_a_mid_turn_chat_does_not_age_out() -> None:
    # ``a`` was messaged days ago and has been running ever since (e.g. a long
    # autonomous task another agent kicked off). Shedding it would destroy that
    # work, so it must stay below the worker band until the turn ends.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.prioritizer.record_message(ChatId("a"))
    h.prioritizer.record_running_chats([ChatId("a")])
    h.advance(3 * 24 * _HOUR)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] < bands.WORKER_AGENT

    # The turn ends. The chat is no longer exempt, and having been running counts
    # as engagement, so it starts aging from the end of the turn rather than
    # jumping straight to the ceiling.
    h.prioritizer.record_running_chats([])
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=False, is_visible=False, recency_rank=0)
    h.advance(_AGED.idle_seconds)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _AGED.adj


def test_entering_a_running_state_counts_as_engagement() -> None:
    # A chat messaged outside the UI (by mngr or another agent) never passes through
    # the send route; the lifecycle transition into RUNNING is the only evidence it
    # is still in use, and it must reset the staleness clock.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.advance(3 * 24 * _HOUR)
    h.prioritizer.reapply()
    # No engagement evidence at all (and no process-start marker) reads as fresh.
    assert h.latest_adj_by_pid()[10] == bands.CHAT_AGENT_BASE

    h.prioritizer.record_running_chats([ChatId("a")])
    h.prioritizer.record_running_chats([])
    fresh = bands.CHAT_STAGES["fresh"]
    h.advance(fresh.idle_seconds + (_AGED.idle_seconds - fresh.idle_seconds) / 20)
    h.prioritizer.reapply()
    # A little past the fresh stage since the turn ended: aging has started but not gone far.
    assert bands.CHAT_AGENT_BASE < h.latest_adj_by_pid()[10] < bands.WORKER_AGENT


def test_process_start_time_keeps_a_revived_chat_fresh() -> None:
    # ``a``'s last recorded message is ancient, but its process started a minute
    # ago (it was revived), so it must not be treated as abandoned.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.prioritizer.seed_last_message_times({ChatId("a"): h.now - 30 * 24 * _HOUR})
    h.process_started_at[ChatId("a")] = h.now - 60.0
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] < bands.WORKER_AGENT


def test_an_untouched_long_running_process_ages_out() -> None:
    # The converse: no reported engagement and a process that started long enough
    # ago to have aged is positive evidence of abandonment, not missing evidence.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.process_started_at[ChatId("a")] = h.now - _AGED.idle_seconds
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _AGED.adj


def test_seeded_message_times_restore_recency_across_a_restart() -> None:
    # Rebuilt-from-scratch prioritizer (a system-interface restart): seeding from
    # the durable client-activity log must rank the chats as it did before, rather
    # than treating both as never-messaged.
    h = _Harness(chat_ids=["a", "b"], pids={"a": 10, "b": 20})
    h.prioritizer.seed_last_message_times({ChatId("a"): h.now - 10 * 60, ChatId("b"): h.now - 60})
    h.prioritizer.reapply()
    latest = h.latest_adj_by_pid()
    assert latest[20] < latest[10]
    assert latest[20] == _fresh(is_open=False, is_visible=False, recency_rank=0)


def test_seeding_never_moves_an_engagement_stamp_backwards() -> None:
    # A seed carrying an older timestamp than a live report must not un-engage the
    # chat (ordering between startup seeding and the first report is not fixed).
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.prioritizer.record_message(ChatId("a"))
    h.prioritizer.seed_last_message_times({ChatId("a"): h.now - 30 * 24 * _HOUR})
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=False, is_visible=False, recency_rank=0)


def test_a_visible_page_whose_heartbeat_returns_after_expiring_keeps_aging() -> None:
    # A sleeping laptop's frontmost chat: its heartbeats stop, its report expires, and when they
    # resume the chat reads as newly visible. Nobody used it, so it must not count as engagement.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.process_started_at[ChatId("a")] = h.now
    h.report("a", PresenceState.VISIBLE)
    h.advance(_AGED.idle_seconds)
    h.report("a", PresenceState.VISIBLE)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _AGED.adj


def test_input_in_the_page_counts_as_use_and_showing_it_does_not() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.process_started_at[ChatId("a")] = h.now
    h.report("a", PresenceState.VISIBLE)
    h.advance(_AGED.idle_seconds)
    h.report("a", PresenceState.HIDDEN)
    h.report("a", PresenceState.VISIBLE)
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid()[10] == _AGED.adj

    h.report("a", PresenceState.VISIBLE, is_input=True)
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=True, recency_rank=None)


def test_unchanged_running_set_does_not_re_tag() -> None:
    # Lifecycle events fire for reasons unrelated to the running set; a repeat of
    # the same set must not cost a round of /proc writes.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.prioritizer.record_running_chats([ChatId("a")])
    before = len(h.writes)
    h.prioritizer.record_running_chats([ChatId("a")])
    assert len(h.writes) == before


def test_the_sweep_re_tags_as_time_passes_and_stops_cleanly() -> None:
    # Staleness is the one signal with no event to announce it, so the sweep has
    # to be what notices. Nothing is reported here after the initial message; only
    # the clock moves.
    h = _Harness(chat_ids=["a"], pids={"a": 10}, sweep_interval_seconds=0.01)
    h.prioritizer.record_message(ChatId("a"))
    h.advance(_AGED.idle_seconds)
    try:
        h.prioritizer.start()
        swept = poll_until(lambda: h.latest_adj_by_pid()[10] == _AGED.adj)
    finally:
        h.prioritizer.stop()
    assert swept

    # Stopped means stopped: no further writes land after ``stop`` returns, and a pass asked
    # for now runs on the asking thread, as before ``start``.
    settled = len(h.writes)
    assert not poll_until(lambda: len(h.writes) != settled, timeout=0.2)
    h.prioritizer.reapply()
    assert len(h.writes) == settled + 1


def test_a_prioritizer_with_no_writer_accepts_every_report_and_touches_no_process() -> None:
    # A secondary chat keeps one of these: its reports arrive through the same routes
    # as the live chat's, but they describe its own windows, so none may reach a process.
    consulted: list[ChatId] = []
    chat_id = ChatId("a")

    def resolve_pids_by_chat_id(cids: Sequence[ChatId]) -> dict[ChatId, list[int]]:
        consulted.extend(cids)
        return {cid: [10] for cid in cids}

    def resolve_process_started_at(cid: ChatId) -> float:
        consulted.append(cid)
        return 1_700_000_000.0

    prioritizer = ChatOomPrioritizer(
        list_chat_ids=lambda: [chat_id],
        resolve_pids_by_chat_id=resolve_pids_by_chat_id,
        set_adj=None,
        resolve_process_started_at=resolve_process_started_at,
        sweep_interval_seconds=0.01,
    )
    prioritizer.seed_last_message_times({chat_id: 1_700_000_000.0})
    prioritizer.record_presence(
        chat_id,
        PresenceReport(
            instance_id="page-1", client_id="client-1", state=PresenceState.VISIBLE, is_focused=False, sequence=1
        ),
    )
    prioritizer.record_message(chat_id)
    prioritizer.record_running_chats([chat_id])
    prioritizer.reapply()
    try:
        prioritizer.start()
        assert not poll_until(lambda: bool(consulted), timeout=0.2)
    finally:
        prioritizer.stop()


def test_a_pass_reads_the_pid_registry_once_however_many_chats_it_manages() -> None:
    # Reading the registry costs a read of /proc per registered process; once per chat
    # made a pass cost chats times processes reads, seconds on a busy workspace.
    h = _Harness(chat_ids=["a", "b", "c", "d", "e"], pids={"a": 10, "b": 20, "c": 30, "d": 40, "e": 50})
    h.prioritizer.reapply()
    assert h.registry_reads == 1
    assert {pid for pid, _adj in h.writes} == {10, 20, 30, 40, 50}


def test_a_heartbeat_that_changes_nothing_asks_for_no_pass() -> None:
    # Every open page heartbeats every thirty seconds; with dozens of chats that is the
    # bulk of the reports, and each used to cost a full pass over /proc.
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    h.report("a", PresenceState.VISIBLE)
    passes_after_opening = h.registry_reads
    h.report("a", PresenceState.VISIBLE)
    h.report("a", PresenceState.VISIBLE)
    assert h.registry_reads == passes_after_opening
    # A report that changes whether the chat is open or visible still re-tags it at once.
    h.report("a", PresenceState.HIDDEN)
    assert h.registry_reads == passes_after_opening + 1
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=True, is_visible=False, recency_rank=None)
    h.report("a", PresenceState.CLOSED)
    assert h.registry_reads == passes_after_opening + 2
    assert h.latest_adj_by_pid()[10] == _fresh(is_open=False, is_visible=False, recency_rank=None)


def test_once_started_a_report_returns_without_waiting_on_the_pass_that_writes_its_band() -> None:
    h = _Harness(chat_ids=["a", "b"], pids={"a": 10, "b": 20})
    try:
        h.prioritizer.start()
        writes_at_start = len(h.writes)
        # Hold the pass thread inside its next write, then make requests while it is stuck there.
        h.write_gate.clear()
        h.prioritizer.record_message(ChatId("a"))
        assert poll_until(lambda: h.registry_reads == 2)
        h.advance(1.0)
        h.prioritizer.record_message(ChatId("b"))
        h.advance(1.0)
        h.prioritizer.record_message(ChatId("a"))
        assert len(h.writes) == writes_at_start
        # Released, the stuck pass finishes and one more pass covers the requests made meanwhile.
        h.write_gate.set()
        assert poll_until(lambda: h.registry_reads == 3)
        # ``b``'s band is that pass's last write; the stuck pass already wrote ``a`` the same rank-0 band.
        assert poll_until(lambda: h.latest_adj_by_pid()[20] == _fresh(is_open=False, is_visible=False, recency_rank=1))
        assert h.latest_adj_by_pid()[10] == _fresh(is_open=False, is_visible=False, recency_rank=0)
    finally:
        h.prioritizer.stop()


def test_passes_asked_for_in_quick_succession_are_at_least_the_minimum_interval_apart() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10}, min_pass_interval_seconds=0.3)
    try:
        h.prioritizer.start()
        # Hold the pass thread inside its next write, so the second request is made while the
        # pass serving the first is still running; the pacing wait only begins once it finishes.
        h.write_gate.clear()
        h.prioritizer.record_message(ChatId("a"))
        assert poll_until(lambda: h.registry_reads == 2)
        h.prioritizer.record_message(ChatId("a"))
        released_at = time.monotonic()
        h.write_gate.set()
        assert poll_until(lambda: h.registry_reads == 3, timeout=5.0)
        assert h.pass_started_at[2] - released_at >= 0.3
    finally:
        h.prioritizer.stop()


def test_a_pass_that_cannot_read_the_registry_is_retried_by_the_next_one() -> None:
    h = _Harness(chat_ids=["a"], pids={"a": 10})
    try:
        # ``start`` runs its first pass on this thread; the failure is made to land on the pass thread.
        h.prioritizer.start()
        h.registry_error = OSError("registry unreadable")
        h.prioritizer.record_message(ChatId("a"))
        assert poll_until(lambda: h.registry_reads == 2)
        assert len(h.writes) == 1
        h.registry_error = None
        h.prioritizer.record_message(ChatId("a"))
        assert poll_until(lambda: len(h.writes) == 2)
        assert h.writes[-1] == (10, _fresh(is_open=False, is_visible=False, recency_rank=0))
    finally:
        h.prioritizer.stop()


def test_a_chat_not_among_the_idle_recurring_ones_keeps_its_band_beside_one_that_is() -> None:
    h = _Harness(
        chat_ids=["recurring", "ordinary"],
        pids={"recurring": 10, "ordinary": 20},
        idle_recurring_chat_ids=["recurring"],
    )
    h.report("recurring", PresenceState.VISIBLE)
    h.report("ordinary", PresenceState.VISIBLE)
    assert h.latest_adj_by_pid()[20] == _fresh(is_open=True, is_visible=True, recency_rank=None)


def test_an_idle_recurring_chat_is_written_the_top_band_though_open_visible_and_just_messaged() -> None:
    h = _Harness(chat_ids=["recurring"], pids={"recurring": 10}, idle_recurring_chat_ids=["recurring"])
    h.report("recurring", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("recurring"))
    assert h.latest_adj_by_pid()[10] == bands.IDLE_RECURRING_CHAT == 1000


def test_the_idle_recurring_chats_are_read_again_on_every_pass() -> None:
    h = _Harness(
        chat_ids=["leaving", "joining"],
        pids={"leaving": 10, "joining": 20},
        idle_recurring_chat_ids=["leaving"],
    )
    h.prioritizer.reapply()
    assert h.latest_adj_by_pid() == {10: bands.IDLE_RECURRING_CHAT, 20: bands.CHAT_AGENT_BASE}

    # ``leaving`` begins a turn, so it is no longer idle, and ``joining`` has become an idle recurring chat.
    h.idle_recurring_chat_ids = [ChatId("joining")]
    h.prioritizer.record_running_chats([ChatId("leaving")])
    mid_turn = bands.chat_agent_oom_score_adj(
        is_open=False, is_visible=False, recency_rank=None, idle_seconds=0.0, is_mid_turn=True
    )
    assert h.latest_adj_by_pid() == {10: mid_turn, 20: bands.IDLE_RECURRING_CHAT}


def test_a_prioritizer_built_without_the_idle_recurring_chats_writes_every_chat_its_ordinary_band() -> None:
    h = _Harness(chat_ids=["engaged", "aging", "running"], pids={"engaged": 10, "aging": 20, "running": 30})
    h.process_started_at[ChatId("aging")] = h.now - 4.5 * _HOUR
    h.report("engaged", PresenceState.VISIBLE)
    h.prioritizer.record_message(ChatId("engaged"))
    h.prioritizer.record_running_chats([ChatId("running")])

    def ordinary(*, is_open: bool, recency_rank: int | None, idle_seconds: float, is_mid_turn: bool) -> int:
        return bands.chat_agent_oom_score_adj(
            is_open=is_open,
            is_visible=is_open,
            recency_rank=recency_rank,
            idle_seconds=idle_seconds,
            is_mid_turn=is_mid_turn,
        )

    assert h.latest_adj_by_pid() == {
        10: ordinary(is_open=True, recency_rank=0, idle_seconds=0.0, is_mid_turn=False),
        20: ordinary(is_open=False, recency_rank=None, idle_seconds=4.5 * _HOUR, is_mid_turn=False),
        30: ordinary(is_open=False, recency_rank=None, idle_seconds=0.0, is_mid_turn=True),
    }
