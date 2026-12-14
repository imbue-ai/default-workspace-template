from typing import Any

import pytest

from imbue.chat.activity_state import ActivityState
from imbue.chat.activity_state import RunningToolCall
from imbue.chat.activity_state import parse_iso_timestamp_to_epoch
from imbue.chat.harnesses.activity import HarnessActivityTracker
from imbue.chat.harnesses.claude.activity import ClaudeActivityTracker
from imbue.chat.harnesses.codex.activity import CodexActivityTracker
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.chat.harnesses.harness_type import DEFAULT_HARNESS
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.harness_type import parse_harness
from imbue.chat.harnesses.pi_coding.activity import PiActivityTracker
from imbue.chat.harnesses.registry import build_tracker
from imbue.chat.harnesses.registry import get_harness_spec
from imbue.mngr_claude.claude_config import COMPACTING_MARKER_FILENAME
from imbue.mngr_claude.claude_config import LAST_COMPACTION_FILENAME

# Every parser here emits the same common event schema (tool calls nested in
# ``assistant_message``, results keyed by ``tool_call_id`` -- see ``harnesses/events.py``), so
# these harnesses run the shared tests. The fixtures open with a ``turn_started`` marker so
# codex's turn latch engages; claude/pi read the tail and ignore the marker.
#
# NOT ``tuple(HarnessType)``: every assertion below reads a state INFERRED FROM A TRANSCRIPT,
# which the launch-only harnesses (see ``_PLACEHOLDER_HARNESSES``) do not have. Their dot comes
# from mngr's ``active`` marker alone, so they can never report TOOL_RUNNING and cannot have a
# stale tail. Covering them here would mean weakening these assertions for the harnesses that
# CAN meet them; they get their own test instead. Move a harness up to this tuple when it lands
# a real transcript watcher.
_TRACKER_HARNESSES = (HarnessType.CLAUDE, HarnessType.CODEX, HarnessType.PI_CODING, HarnessType.ANTIGRAVITY)

# The harnesses on the shared placeholder watcher/tracker -- launchable, with no transcript
# behind them. Emptying this tuple is what retires ``harnesses/placeholder.py``. antigravity
# graduated out of it once its real watcher landed; it still uses the placeholder RESOLVER,
# which is why its catalog is asserted empty below rather than here.
_PLACEHOLDER_HARNESSES = (HarnessType.OPENCODE,)


def _turn_started_marker() -> dict[str, Any]:
    return {"type": SPECIAL_EVENT_TYPE, "kind": SpecialEventKind.TURN_STARTED.value}


@pytest.mark.parametrize(
    "harness, expected_type, expected_marker",
    [
        pytest.param(HarnessType.CLAUDE, ClaudeActivityTracker, "claude_process_started", id="claude"),
        pytest.param(HarnessType.PI_CODING, PiActivityTracker, "pi_process_started", id="pi"),
    ],
)
def test_build_tracker(harness: HarnessType, expected_type: type, expected_marker: str) -> None:
    tracker = build_tracker(harness)
    assert isinstance(tracker, expected_type)
    # Each harness reads the marker its own mngr plugin writes -- the pairing
    # that used to be a hardcoded claude filename in AgentManager.
    assert tracker.marker_filename == expected_marker


def test_codex_builds_a_turn_latch_activity_tracker() -> None:
    """Codex registers a transcript-derived tracker like claude/pi. Its dot is a latch on the
    transcript's turn markers (the mngr lifecycle is deliberately not consulted -- laggy for
    codex); the ledger stays for the queue only."""
    assert get_harness_spec(HarnessType.CODEX).tracker_class is CodexActivityTracker
    tracker = build_tracker(HarnessType.CODEX)
    assert isinstance(tracker, CodexActivityTracker)
    assert tracker.marker_filename == "codex_process_started"


def test_only_claudes_tracker_declares_the_compaction_files_its_mngr_hooks_write() -> None:
    """The ``compacting`` marker and the completion record come from mngr_claude's hooks alone."""
    compaction_files_by_harness = {
        harness: (spec.tracker_class.compacting_marker_filename, spec.tracker_class.last_compaction_filename)
        for harness, spec in ((harness, get_harness_spec(harness)) for harness in HarnessType)
    }
    assert compaction_files_by_harness.pop(HarnessType.CLAUDE) == (
        COMPACTING_MARKER_FILENAME,
        LAST_COMPACTION_FILENAME,
    )
    assert compaction_files_by_harness
    assert set(compaction_files_by_harness.values()) == {(None, None)}


@pytest.mark.parametrize("agent_type", ["wait", "main", "", None], ids=["wait", "main", "empty", "none"])
def test_parse_harness_narrows_a_non_harness_agent_type(agent_type: str | None) -> None:
    """mngr agent types that are not harnesses keep the claude derivation rather than
    losing the indicator -- and they are narrowed HERE, so every lookup downstream is total."""
    assert parse_harness(agent_type) is DEFAULT_HARNESS
    assert isinstance(build_tracker(parse_harness(agent_type)), ClaudeActivityTracker)


def test_every_harness_has_a_spec() -> None:
    """A new HarnessType member with no spec is a KeyError at lookup time; catch it here."""
    for harness in HarnessType:
        assert get_harness_spec(harness) is not None


def test_each_tracker_is_independent() -> None:
    """Trackers are per-agent, so one agent's signals never leak into another's."""
    first = build_tracker(HarnessType.CLAUDE)
    second = build_tracker(HarnessType.CLAUDE)
    assert first.observe([{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z"}]) is True
    assert (
        first.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.THINKING
    )
    assert (
        second.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_fresh_tracker_is_idle(harness: HarnessType) -> None:
    tracker = build_tracker(harness)
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_observe_reports_no_change_on_repeat(harness: HarnessType) -> None:
    """A repeated event list must short-circuit, so streamed lines stay cheap."""
    events: list[dict[str, Any]] = [
        _turn_started_marker(),
        {"type": "user_message", "timestamp": "2026-07-28T00:00:00Z"},
    ]
    tracker = build_tracker(harness)
    assert tracker.observe(events) is True, f"{harness} should register the first event"
    assert tracker.observe(events) is False, f"{harness} should short-circuit an unchanged list"


def test_claude_honors_the_mngr_lifecycle() -> None:
    """A stopped claude agent is IDLE regardless of a mid-turn transcript tail."""
    tracker = build_tracker(HarnessType.CLAUDE)
    tracker.observe([{"type": "user_message", "timestamp": "2026-07-28T00:00:00Z"}])
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.THINKING
    )
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_stale_transcript_tail_reads_idle(harness: HarnessType) -> None:
    """A turn abandoned by a prior process must not pin the indicator.

    The tail predates the current process's marker mtime, so the staleness
    override fires. An absent marker yields process_started_at=None, which
    disables the override entirely.
    """
    tracker = build_tracker(harness)
    tracker.observe(
        [
            _turn_started_marker(),
            {"type": "user_message", "timestamp": "2026-07-28T00:00:00Z"},
        ]
    )
    stale_tail_is_live = tracker.derive(
        lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None
    )
    assert stale_tail_is_live != ActivityState.IDLE

    # Marker touched after the tail -> the turn belongs to a dead process.
    # 2100-01-01, comfortably after the tail above.
    restarted_at = 4102444800.0
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=restarted_at)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_reset_settles_on_idle(harness: HarnessType) -> None:
    tracker = build_tracker(harness)
    tracker.observe(
        [
            _turn_started_marker(),
            {"type": "user_message", "timestamp": "2026-07-28T00:00:00Z"},
        ]
    )
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        != ActivityState.IDLE
    )
    tracker.reset()
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_pending_tool_use_reads_tool_running(harness: HarnessType) -> None:
    tracker = build_tracker(harness)
    tracker.observe(
        [
            _turn_started_marker(),
            {
                "type": "assistant_message",
                "timestamp": "2026-07-28T00:00:01Z",
                "tool_calls": [{"tool_call_id": "call-1", "tool_name": "Bash"}],
            },
        ]
    )
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.TOOL_RUNNING
    )


def _tool_call(call_id: str, timestamp: str, caption: str | None = None) -> dict[str, Any]:
    return {
        "type": "assistant_message",
        "timestamp": timestamp,
        "tool_calls": [{"tool_call_id": call_id, "tool_name": "Bash", "caption_label": caption}],
    }


def _user_turn(timestamp: str, **fields: Any) -> dict[str, Any]:
    return {"type": "user_message", "role": "user", "timestamp": timestamp, **fields}


def _derive_live(tracker: HarnessActivityTracker) -> ActivityState:
    return tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_a_call_left_unanswered_in_an_earlier_turn_does_not_run_through_later_turns(harness: HarnessType) -> None:
    """A tool call whose result never reached the transcript (a lost line, a process killed mid-call) is over once
    a new turn opens: the later turn reads as thinking until it makes a call of its own."""
    tracker = build_tracker(harness)
    abandoned_call = _tool_call("call-abandoned", "2026-12-02T21:32:02Z", "Running Read the release notes")
    tracker.observe([_turn_started_marker(), _user_turn("2026-12-02T21:31:00Z"), abandoned_call])
    assert _derive_live(tracker) == ActivityState.TOOL_RUNNING

    tracker.observe([_turn_started_marker(), _user_turn("2026-12-03T23:40:00Z")])
    assert _derive_live(tracker) == ActivityState.THINKING
    assert tracker.running_tool_call is None

    # A re-broadcast of the old call (a late enrichment) does not bring it back.
    tracker.observe([abandoned_call])
    assert _derive_live(tracker) == ActivityState.THINKING

    tracker.observe([_tool_call("call-current", "2026-12-03T23:40:05Z", "Reading a.ts")])
    assert _derive_live(tracker) == ActivityState.TOOL_RUNNING
    assert tracker.running_tool_call == RunningToolCall(tool_call_id="call-current", caption_label="Reading a.ts")


def test_a_turn_marker_alone_ends_a_call_left_unanswered_in_an_earlier_turn() -> None:
    """A live codex user turn reaches the page from its ledger, never the tracker, so the later turn opens for the
    tracker at its ``turn_started`` marker alone."""
    tracker = build_tracker(HarnessType.CODEX)
    turn_started = SpecialEventKind.TURN_STARTED.value
    tracker.observe(
        [
            {"type": SPECIAL_EVENT_TYPE, "kind": turn_started, "timestamp": "2026-12-02T21:31:00Z"},
            _user_turn("2026-12-02T21:31:00Z"),
            _tool_call("call-abandoned", "2026-12-02T21:32:02Z", "Running Read the release notes"),
        ]
    )
    assert _derive_live(tracker) == ActivityState.TOOL_RUNNING

    tracker.observe([{"type": SPECIAL_EVENT_TYPE, "kind": turn_started, "timestamp": "2026-12-03T23:40:00Z"}])
    assert _derive_live(tracker) == ActivityState.THINKING
    assert tracker.running_tool_call is None


@pytest.mark.parametrize(
    "display",
    [DisplayKind.CHIP, DisplayKind.NOTICE, DisplayKind.PERMISSION_RESOLUTION, DisplayKind.PROMPT_WITH_CONTEXT],
)
def test_a_message_that_opens_a_turn_ends_an_unanswered_call_whoever_sent_it(display: DisplayKind) -> None:
    """A turn the agent resumes after a chip, a notice or a verdict is a new turn as much as one the user typed."""
    tracker = build_tracker(HarnessType.CLAUDE)
    tracker.observe([_user_turn("2026-12-03T10:00:00Z"), _tool_call("call-1", "2026-12-03T10:00:05Z")])
    tracker.observe([_user_turn("2026-12-03T11:00:00Z", display=display.value)])
    assert _derive_live(tracker) == ActivityState.THINKING


@pytest.mark.parametrize(
    "fields",
    [
        {"delivered_mid_turn": True},
        {"display": DisplayKind.SKILL_EXPANSION.value},
        {"display": DisplayKind.STATUS.value},
        {"display": DisplayKind.HIDDEN.value},
    ],
    ids=["taken-into-the-turn", "skill-expansion", "status", "hidden"],
)
def test_a_message_inside_the_running_turn_leaves_its_call_running(fields: dict[str, Any]) -> None:
    """A message the user queued while the agent worked, and the framework's own lines inside a turn, open none."""
    tracker = build_tracker(HarnessType.CLAUDE)
    tracker.observe(
        [
            _user_turn("2026-12-03T10:00:00Z"),
            _tool_call("call-1", "2026-12-03T10:00:05Z", "Running npm test"),
            _user_turn("2026-12-03T10:00:09Z", **fields),
        ]
    )
    assert _derive_live(tracker) == ActivityState.TOOL_RUNNING
    assert tracker.running_tool_call == RunningToolCall(tool_call_id="call-1", caption_label="Running npm test")


def test_the_running_call_is_the_latest_unanswered_one_and_moves_with_the_calls() -> None:
    """Of the turn's unanswered calls the latest is the one running; another starting is a change of its own."""
    tracker = build_tracker(HarnessType.CLAUDE)
    tracker.observe([_user_turn("2026-12-03T10:00:00Z"), _tool_call("call-1", "2026-12-03T10:00:01Z", "Reading a.ts")])
    assert tracker.observe([_tool_call("call-2", "2026-12-03T10:00:02Z", "Reading b.ts")]) is True
    assert tracker.running_tool_call == RunningToolCall(tool_call_id="call-2", caption_label="Reading b.ts")

    tracker.observe([{"type": "tool_result", "timestamp": "2026-12-03T10:00:03Z", "tool_call_id": "call-2"}])
    assert tracker.running_tool_call == RunningToolCall(tool_call_id="call-1", caption_label="Reading a.ts")


@pytest.mark.parametrize("harness", _TRACKER_HARNESSES)
def test_dead_lifecycle_settles_idle_for_every_harness(harness: HarnessType) -> None:
    """The dead gate is the BASE's own first step, structurally applied to every harness.

    This matters most for codex, whose working derivation deliberately ignores the mngr
    lifecycle (the turn latch is authoritative): without the base gate, a mid-turn daemon
    kill would leave its open turn pinning the dot forever.
    """
    tracker = build_tracker(harness)
    tracker.observe(
        [
            _turn_started_marker(),
            {
                "type": "assistant_message",
                "timestamp": "2026-07-28T00:00:01Z",
                "tool_calls": [{"tool_call_id": "call-1", "tool_name": "Bash"}],
            },
        ]
    )
    live = tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
    assert live == ActivityState.TOOL_RUNNING
    dead = tracker.derive(lifecycle_state="STOPPED", is_active_marker_present=False, process_started_at=None)
    assert dead == ActivityState.IDLE


@pytest.mark.parametrize("harness", tuple(HarnessType))
def test_every_tracker_reads_the_active_marker_mngr_writes(harness: HarnessType) -> None:
    assert build_tracker(harness).active_marker_filename == "active"


def test_only_codexs_marker_is_polled() -> None:
    """mngr_codex reports no activity event for a turn, so nothing but the marker says one started or ended."""
    polled = {harness for harness in HarnessType if build_tracker(harness).is_active_marker_polled}
    assert polled == {HarnessType.CODEX}


def _codex_turn_marker(kind: SpecialEventKind, turn_id: str, timestamp: str) -> dict[str, Any]:
    return {"type": SPECIAL_EVENT_TYPE, "kind": kind.value, "turn_id": turn_id, "timestamp": timestamp}


def test_codex_reads_a_turn_its_transcript_has_not_shown_it_from_the_active_marker() -> None:
    """A tracker nothing has fed (a chat nobody read, streamed or sent to) follows the marker alone."""
    tracker = build_tracker(HarnessType.CODEX)
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=True, process_started_at=None)
        == ActivityState.THINKING
    )
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )


def test_codex_marker_names_no_open_turn_once_the_transcript_ended_it() -> None:
    """The marker outlasts the rollout's end of the turn by up to a second; the transcript's reading stands."""
    tracker = build_tracker(HarnessType.CODEX)
    assert tracker.is_marked_turn_open("turn-1")
    tracker.observe([_codex_turn_marker(SpecialEventKind.TURN_STARTED, "turn-1", "2026-07-28T00:00:00Z")])
    assert tracker.is_marked_turn_open("turn-1")

    tracker.observe([_codex_turn_marker(SpecialEventKind.TURN_COMPLETED, "turn-1", "2026-07-28T00:00:05Z")])
    assert not tracker.is_marked_turn_open("turn-1")
    assert tracker.is_marked_turn_open("turn-2")

    tracker.observe([_codex_turn_marker(SpecialEventKind.TURN_ABORTED, "turn-2", "2026-07-28T00:00:09Z")])
    assert not tracker.is_marked_turn_open("turn-2")


@pytest.mark.parametrize("harness", (HarnessType.CLAUDE, HarnessType.PI_CODING))
def test_a_marker_reads_open_whatever_the_transcript_says_where_the_marker_ends_the_turn(harness: HarnessType) -> None:
    tracker = build_tracker(harness)
    tracker.observe([_codex_turn_marker(SpecialEventKind.TURN_COMPLETED, "turn-1", "2026-07-28T00:00:05Z")])
    assert tracker.is_marked_turn_open("turn-1")


def test_codex_marker_beside_a_transcript_an_earlier_process_wrote_reads_thinking() -> None:
    """A chat read once, whose agent then restarted and took a turn nothing fed the tracker: the cached tail is the
    dead process's, and the marker, which the launch removed and only the new process can have written, stands."""
    tracker = build_tracker(HarnessType.CODEX)
    tracker.observe(
        [
            _codex_turn_marker(SpecialEventKind.TURN_STARTED, "turn-1", "2026-07-28T00:00:00Z"),
            _codex_turn_marker(SpecialEventKind.TURN_COMPLETED, "turn-1", "2026-07-28T00:00:05Z"),
        ]
    )
    # 2100-01-01, comfortably after the tail above.
    restarted_at = 4102444800.0
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=True, process_started_at=restarted_at)
        == ActivityState.THINKING
    )
    assert (
        tracker.derive(lifecycle_state="WAITING", is_active_marker_present=False, process_started_at=restarted_at)
        == ActivityState.IDLE
    )


def test_codex_marker_left_by_a_dead_process_reads_idle() -> None:
    """The marker outlives a process that died mid-turn until the next launch removes it."""
    tracker = build_tracker(HarnessType.CODEX)
    assert (
        tracker.derive(lifecycle_state="DONE", is_active_marker_present=True, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _PLACEHOLDER_HARNESSES)
def test_placeholder_harness_dot_follows_the_active_marker(harness: HarnessType) -> None:
    """A launch-only harness derives its dot from mngr's ``active`` marker and nothing else.

    Both plugins behind these harnesses maintain that marker already, so the dot is live even
    with no transcript. The states it can reach are exactly two: THINKING while a turn is in
    flight, IDLE otherwise -- never TOOL_RUNNING, which needs an unmatched tool call from a
    transcript. Pinned here so swapping in a real tracker is a deliberate, visible change.
    """
    tracker = build_tracker(harness)
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=False, process_started_at=None)
        == ActivityState.IDLE
    )
    assert (
        tracker.derive(lifecycle_state="RUNNING", is_active_marker_present=True, process_started_at=None)
        == ActivityState.THINKING
    )
    # The base class's dead-lifecycle gate still applies, exactly as it does for every harness.
    assert (
        tracker.derive(lifecycle_state="STOPPED", is_active_marker_present=True, process_started_at=None)
        == ActivityState.IDLE
    )


@pytest.mark.parametrize("harness", _PLACEHOLDER_HARNESSES)
def test_placeholder_harness_reports_an_empty_transcript(harness: HarnessType) -> None:
    """The placeholder watcher/catalog answer empty rather than raising, so a launch-only
    harness renders a blank chat instead of erroring, and its model bar shows nothing."""
    spec = get_harness_spec(harness)
    assert spec.catalog_factory().options == ()
    assert spec.special_kinds == frozenset()


def test_a_room_transcript_never_ends_mid_turn() -> None:
    """Every line of a room is a ``user_message`` and a room has no turns, so a room whose reader died is never a
    turn cut off."""
    tracker = build_tracker(HarnessType.ROOM)
    tracker.observe([{"type": "user_message", "timestamp": "2026-01-01T00:00:00Z", "content": "hi"}])
    assert tracker.is_tail_mid_turn(None) is False
    claude = build_tracker(HarnessType.CLAUDE)
    claude.observe([{"type": "user_message", "timestamp": "2026-01-01T00:00:00Z", "content": "hi"}])
    assert claude.is_tail_mid_turn(None) is True


def test_a_tail_older_than_the_process_is_never_mid_turn() -> None:
    """A prompt left unanswered by an earlier process is a turn that process abandoned, not one the current one ran."""
    tracker = build_tracker(HarnessType.CLAUDE)
    tracker.observe([{"type": "user_message", "timestamp": "2026-01-01T00:00:00Z", "content": "hi"}])
    tail_at = parse_iso_timestamp_to_epoch("2026-01-01T00:00:00Z")
    assert tail_at is not None
    assert tracker.is_tail_mid_turn(tail_at - 1) is True
    assert tracker.is_tail_mid_turn(tail_at + 1) is False


@pytest.mark.parametrize(
    ("harness", "expected"),
    [
        (HarnessType.CLAUDE, "claude_process_started"),
        (HarnessType.CODEX, "codex_process_started"),
        (HarnessType.PI_CODING, "pi_process_started"),
    ],
)
def test_process_started_marker_is_declared_on_the_spec(harness: HarnessType, expected: str) -> None:
    """The OOM prioritizer resolves this filename knowing only an agent id, so it must come
    from harness IDENTITY -- available the moment the agent is known -- and not from a live
    tracker instance, which ``_ensure_activity_tracking`` only registers for agents with a
    local state dir. Pinned to the literal mngr touches, since a drift here silently costs
    the prioritizer its aging rather than raising."""
    assert get_harness_spec(harness).process_started_marker_filename == expected


def test_spec_process_started_marker_matches_its_tracker() -> None:
    """The spec field and the tracker ClassVar name the same file for every harness: the
    tracker still uses it to bound transcript staleness, so the two must not drift."""
    for harness in HarnessType:
        spec = get_harness_spec(harness)
        assert spec.process_started_marker_filename == spec.tracker_class.marker_filename
