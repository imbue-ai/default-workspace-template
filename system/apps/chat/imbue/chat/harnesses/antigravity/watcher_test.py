"""Unit tests for the antigravity watcher's SQLite row-offset tailing.

Drives ``_collect_new_events`` directly (synchronously) rather than the background poll
thread, so the scan/cursor/two-phase logic is tested without timing flakiness.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.activity_state import ACTIVE_MARKER_FILENAME
from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.harnesses.antigravity.model import AntigravityModelResolver
from imbue.chat.harnesses.antigravity.model_list import AgyModelListSnapshot
from imbue.chat.harnesses.antigravity.queue_tracker import MAX_DELIVERY_ATTEMPTS
from imbue.chat.harnesses.antigravity.queue_tracker import drop_tracker
from imbue.chat.harnesses.antigravity.testing import add_generator
from imbue.chat.harnesses.antigravity.testing import agy_models_output
from imbue.chat.harnesses.antigravity.testing import append_step
from imbue.chat.harnesses.antigravity.testing import build_agent_info
from imbue.chat.harnesses.antigravity.testing import build_generator
from imbue.chat.harnesses.antigravity.testing import build_metadata
from imbue.chat.harnesses.antigravity.testing import build_step_payload
from imbue.chat.harnesses.antigravity.testing import build_steps_db
from imbue.chat.harnesses.antigravity.testing import build_tool_body
from imbue.chat.harnesses.antigravity.testing import build_tool_metadata
from imbue.chat.harnesses.antigravity.testing import build_usage
from imbue.chat.harnesses.antigravity.testing import encode_varint
from imbue.chat.harnesses.antigravity.testing import generator_link
from imbue.chat.harnesses.antigravity.testing import len_field
from imbue.chat.harnesses.antigravity.testing import load_captured_model_call
from imbue.chat.harnesses.antigravity.testing import refuse_to_type
from imbue.chat.harnesses.antigravity.testing import set_step_status
from imbue.chat.harnesses.antigravity.testing import str_field
from imbue.chat.harnesses.antigravity.testing import write_agent_model_list
from imbue.chat.harnesses.antigravity.turn_state import drop_turn_state
from imbue.chat.harnesses.antigravity.watcher import AntigravitySessionWatcher
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.session_watcher import ReplyDraft
from imbue.chat.harnesses.session_watcher import ReplyDraftSources
from imbue.chat.harnesses.session_watcher import TRANSCRIPT_CLOCK_SLACK_SECONDS

_STATUS_RUNNING = 2
_STATUS_DONE = 3
_STATUS_GENERATING = 8
_TYPE_USER = 14
_TYPE_PLANNER = 15
# The live tool-step type on agy 1.1.20: every tool call arrives as 132, whatever the
# tool. The per-tool types (21 = RUN_COMMAND et al) are an older encoding never seen on
# either measured store.
_TYPE_RUN_COMMAND = 132


def _user_payload(text: str) -> bytes:
    return build_step_payload(build_metadata(source=4), body=len_field(19, str_field(1, text)))


def _planner_payload(text: str) -> bytes:
    return build_step_payload(build_metadata(source=2), body=len_field(20, str_field(1, text)))


def _tool_payload(result: str = "output", *, short: str = "Running ls") -> bytes:
    metadata = build_tool_metadata("run_command", '{"CommandLine":"ls"}')
    return build_step_payload(metadata, body=build_tool_body(result=result, tool_action=short))


def _make_watcher(tmp_path: Path, conv_ids: list[str]) -> AntigravitySessionWatcher:
    (tmp_path / "antigravity_conversation_ids").write_text("\n".join(conv_ids) + "\n")
    (tmp_path / "plugin" / "antigravity" / "home" / ".gemini" / "antigravity-cli" / "conversations").mkdir(
        parents=True, exist_ok=True
    )
    agent_info = build_agent_info(tmp_path)
    drop_tracker(agent_info.id)
    drop_turn_state(agent_info.id)
    return AntigravitySessionWatcher.build(agent_info, lambda _agent_id, _events: None)


def _conv_db_path(tmp_path: Path, conv_id: str) -> Path:
    return (
        tmp_path
        / "plugin"
        / "antigravity"
        / "home"
        / ".gemini"
        / "antigravity-cli"
        / "conversations"
        / f"{conv_id}.db"
    )


def test_scans_a_settled_conversation(tmp_path: Path) -> None:
    conv = "11111111-1111-1111-1111-111111111111"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("<USER_REQUEST>\nhi\n</USER_REQUEST>")),
            (1, _TYPE_RUN_COMMAND, _STATUS_DONE, _tool_payload("hello output")),
            (2, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("all done")),
        ],
    )
    events = watcher._collect_new_events()
    kinds = [e["type"] for e in events]
    assert kinds == ["user_message", "assistant_message", "tool_result", "assistant_message"]
    assert events[0]["content"] == "hi"
    assert events[1]["tool_calls"][0]["caption_label"] == "Running ls"
    assert events[2]["output_chars"] == len("hello output")
    assert events[3]["text"] == "all done"


def test_second_scan_after_no_change_yields_nothing(tmp_path: Path) -> None:
    conv = "22222222-2222-2222-2222-222222222222"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(_conv_db_path(tmp_path, conv), [(0, _TYPE_USER, _STATUS_DONE, _user_payload("hey"))])
    assert len(watcher._collect_new_events()) == 1
    assert watcher._collect_new_events() == []


def test_running_tool_emits_call_then_result_on_settle(tmp_path: Path) -> None:
    conv = "33333333-3333-3333-3333-333333333333"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(db, [(0, _TYPE_RUN_COMMAND, _STATUS_RUNNING, _tool_payload("", short="Running ls"))])

    first = watcher._collect_new_events()
    assert [e["type"] for e in first] == ["assistant_message"]
    assert first[0]["tool_calls"][0]["caption_label"] == "Running ls"

    # The step settles with its result.
    set_step_status(db, 0, _STATUS_DONE, _tool_payload("final output"))
    second = watcher._collect_new_events()
    # The call is not re-emitted; only the result is added.
    assert [e["type"] for e in second] == ["tool_result"]
    assert second[0]["output_chars"] == len("final output")
    # call and result share the id
    assert second[0]["tool_call_id"] == first[0]["tool_calls"][0]["tool_call_id"]


def test_cursor_does_not_block_later_rows_behind_a_running_one(tmp_path: Path) -> None:
    conv = "44444444-4444-4444-4444-444444444444"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    # A backgrounded run_command lingers at RUNNING while a later step settles after it.
    build_steps_db(db, [(0, _TYPE_RUN_COMMAND, _STATUS_RUNNING, _tool_payload("", short="Running server"))])
    watcher._collect_new_events()
    append_step(db, (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("moved on")))
    events = watcher._collect_new_events()
    # The later planner is emitted even though idx 0 is still running.
    assert any(e["type"] == "assistant_message" and e.get("text") == "moved on" for e in events)


def test_truncated_row_stops_scan_until_next_pass(tmp_path: Path) -> None:
    conv = "55555555-5555-5555-5555-555555555555"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    truncated = _tag_len_overrun()
    build_steps_db(
        db,
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("first")),
            # idx 1 is a mid-write row the decoder rejects as truncated.
            (1, _TYPE_PLANNER, _STATUS_DONE, truncated),
            (2, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("later")),
        ],
    )
    events = watcher._collect_new_events()
    # Only idx 0 emitted; the scan stops at the truncated idx 1 and never reaches idx 2.
    assert [e["type"] for e in events] == ["user_message"]
    # Once idx 1 is rewritten whole, the scan resumes through idx 2.
    set_step_status(db, 1, _STATUS_DONE, _planner_payload("fixed"))
    events2 = watcher._collect_new_events()
    assert [e.get("text") for e in events2] == ["fixed", "later"]


def test_multiple_conversations_concatenate_in_file_order(tmp_path: Path) -> None:
    conv_a = "aaaaaaaa-0000-0000-0000-000000000000"
    conv_b = "bbbbbbbb-0000-0000-0000-000000000000"
    watcher = _make_watcher(tmp_path, [conv_a, conv_b])
    build_steps_db(_conv_db_path(tmp_path, conv_a), [(0, _TYPE_USER, _STATUS_DONE, _user_payload("from A"))])
    build_steps_db(_conv_db_path(tmp_path, conv_b), [(0, _TYPE_USER, _STATUS_DONE, _user_payload("from B"))])
    events = watcher._collect_new_events()
    assert [e["content"] for e in events] == ["from A", "from B"]
    # ids are namespaced by conversation, so same-idx rows never collide
    assert events[0]["event_id"] == f"{conv_a}:0:user"
    assert events[1]["event_id"] == f"{conv_b}:0:user"


def test_paging_methods(tmp_path: Path) -> None:
    conv = "66666666-6666-6666-6666-666666666666"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [(i, _TYPE_PLANNER, _STATUS_DONE, _planner_payload(f"msg{i}")) for i in range(5)],
    )
    watcher._collect_new_events()
    assert watcher.get_total_event_count() == 5
    assert [e["text"] for e in watcher.get_tail_events(2)] == ["msg3", "msg4"]
    assert [e["text"] for e in watcher.get_events_at_offset(1, 2)] == ["msg1", "msg2"]
    third_id = watcher.get_all_events()[2]["event_id"]
    assert watcher.get_event_offset(third_id) == 2
    assert [e["text"] for e in watcher.get_backfill_events(third_id, 2)] == ["msg0", "msg1"]
    assert [e["text"] for e in watcher.get_forward_events(third_id, 1)] == ["msg3"]


def _tag_len_overrun() -> bytes:
    """A metadata (f5) length-delimited field that claims more bytes than are present -- the
    shape a row half-written by agy takes, which the decoder rejects as truncated."""
    return _tag(5, 2) + encode_varint(80) + b"too short"


def _tag(field: int, wire: int) -> bytes:
    return encode_varint((field << 3) | wire)


# The flush worker: the only typist
#
# This code path had NO tests, which is why an ungated flush -- one that typed the held queue
# into a live turn every 5 seconds -- shipped green.


def _flushing_watcher(
    tmp_path: Path,
    conv: str,
    sent: list[str],
    *,
    is_alive: bool = True,
    does_commit: bool = True,
    is_slash_command_delivered: bool = True,
) -> AntigravitySessionWatcher:
    """A watcher whose send records the text and, like agy, commits a message as a user turn.

    ``does_commit=False`` is the parked case: mngr reports the send accepted (its probe is the
    busy marker's mtime, which advances either way) but agy wrote no user row. agy runs a slash
    command such as ``/model`` without opening a turn, so one writes no row either way, and its
    send returns ``is_slash_command_delivered``.
    """
    watcher = _make_watcher(tmp_path, [conv])
    next_idx = [100]

    def _send(text: str) -> bool:
        sent.append(text)
        if text.startswith("/"):
            return is_slash_command_delivered
        if does_commit:
            append_step(_conv_db_path(tmp_path, conv), (next_idx[0], _TYPE_USER, _STATUS_DONE, _user_payload(text)))
            next_idx[0] += 1
        return True

    watcher.set_flush_hooks(_send, lambda: is_alive, lambda text, sent_after: None)
    return watcher


def test_the_flush_never_types_while_a_turn_is_open(tmp_path: Path) -> None:
    """THE bug. A message held mid-turn must not be typed into that turn: agy parks it
    invisibly, merges it into the running turn, and mngr's marker-mtime ack reports success."""
    conv = "conv-open"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent)
    # A tool_result tail: agy has run a tool and is about to speak again -- mid-turn.
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [(0, _TYPE_USER, _STATUS_DONE, _user_payload("go")), (1, _TYPE_RUN_COMMAND, _STATUS_DONE, _tool_payload())],
    )
    (tmp_path / ACTIVE_MARKER_FILENAME).write_text("")
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher.get_queued_messages()
    watcher._queue.enqueue("also fix the tests", "t0")

    watcher._attempt_flush()

    assert sent == [], "a held message must never be typed into a live turn"
    assert [e["content"] for e in watcher.get_queued_messages()] == ["also fix the tests"]


def test_the_flush_delivers_once_the_turn_is_closed(tmp_path: Path) -> None:
    conv = "conv-closed"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent)
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.enqueue("next thing", "t0")

    watcher._attempt_flush()

    assert sent == ["next thing"]


def test_a_dead_agent_has_its_queue_held_not_destroyed(tmp_path: Path) -> None:
    """The messages the user sent and saw accepted must END UP somewhere.

    The flush worker is a background thread with no response, so it has no composer to hand
    them to -- taking them here would delete them (never Delivered, never Returned). They stay
    queued and on screen, recoverable through stop, which does have somewhere to put them.
    """
    conv = "conv-dead"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent, is_alive=False)
    build_steps_db(_conv_db_path(tmp_path, conv), [(0, _TYPE_USER, _STATUS_DONE, _user_payload("go"))])
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.enqueue("stranded", "t0")

    watcher._attempt_flush()

    assert sent == [], "a dead agent is never typed into -- mngr's send would auto-start it"
    assert [e["content"] for e in watcher.get_queued_messages()] == ["stranded"], "and it is not binned"
    block, taken = watcher.take_unclaimed_queue()
    assert (block, len(taken)) == ("stranded", 1), "stop can still return it to the composer"


def test_a_partial_commit_resolves_ENTRIES_not_lines(tmp_path: Path) -> None:
    """The prefix arm indexes the CLAIM, which is per-entry -- and an entry may hold newlines.

    Counting the block's lines instead resolved more entries than agy committed, and the
    surplus was destroyed: never sent, never returned, no test the wiser.
    """
    conv = "conv-partial"
    watcher = _make_watcher(tmp_path, [conv])
    watcher._delivery_witness_seconds = 0.1
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )

    def _send(_text: str) -> bool:
        # agy committed only the FIRST entry -- which is itself two lines.
        append_step(_conv_db_path(tmp_path, conv), (2, _TYPE_USER, _STATUS_DONE, _user_payload("foo\nbar")))
        return True

    watcher.set_flush_hooks(_send, lambda: True, lambda text, sent_after: None)
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.enqueue("foo\nbar", "t0")
    watcher._queue.enqueue("baz", "t1")

    watcher._attempt_flush()

    assert [e["content"] for e in watcher.get_queued_messages()] == ["baz"], "the uncommitted entry survives"


def test_the_scan_cursor_advances_when_indices_do_not_start_at_zero(tmp_path: Path) -> None:
    """agy's lowest surviving idx need not be 0, and the cursor must still move.

    Anchored to the absolute index space it only advanced when the first row's idx happened to
    equal ``scan_from``, so it stuck at 0 and re-decoded the whole conversation every poll.
    """
    conv = "conv-cursor"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (100, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (101, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )

    watcher._collect_new_events()

    assert watcher._scan_from[conv] == 102, "a settled prefix is never re-read"


def test_the_scan_cursor_stops_at_a_running_row(tmp_path: Path) -> None:
    """...but only through the unbroken terminal prefix: a running row is re-scanned."""
    conv = "conv-cursor-running"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (100, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (101, _TYPE_RUN_COMMAND, _STATUS_RUNNING, _tool_payload()),
            (102, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )

    watcher._collect_new_events()

    assert watcher._scan_from[conv] == 101, "the running row and everything after it is re-read"


def test_the_flush_still_drains_after_a_cancelled_tool_chain(tmp_path: Path) -> None:
    """Measured on agy 1.1.20: a cancelled tool call settles as CANCELED and the parser emits
    a tool_result, so the tail reads 'open' forever. An unbounded gate would make the first
    stop an agent receives wedge its queue permanently -- worse than the bug it replaced."""
    conv = "conv-cancelled"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent)
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [(0, _TYPE_USER, _STATUS_DONE, _user_payload("go")), (1, _TYPE_RUN_COMMAND, _STATUS_DONE, _tool_payload())],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.enqueue("after the stop", "t0")
    # We cancelled: the tail is abandoned, not live.
    watcher.turn_state().note_cancelled()

    watcher._attempt_flush()

    assert sent == ["after the stop"], "a cancelled turn must not hold the queue forever"


def test_a_claimed_queue_is_not_flushed_twice(tmp_path: Path) -> None:
    """The claim is the mutual exclusion between the worker and the tap."""
    conv = "conv-claimed"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent)
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.enqueue("once", "t0")
    watcher.claim_queue_for_tap()

    watcher._attempt_flush()

    assert sent == [], "the tap holds the claim; the worker must not send the same block"


def test_the_queue_entry_departs_before_its_turn_arrives(tmp_path: Path) -> None:
    """Contract A3b: for a real->real transition, remove the old state BEFORE showing the new.

    The witness loop used to emit transcript events as it found them, so the committed turn
    landed on screen while the entry was still rendered "Sending..." -- one message in two
    states at once, seen live as "chat, then still queued, then it disappears".
    """
    conv = "conv-order"
    sent: list[str] = []
    order: list[str] = []

    watcher = _make_watcher(tmp_path, [conv])
    next_idx = [100]

    def _send(text: str) -> bool:
        sent.append(text)
        append_step(_conv_db_path(tmp_path, conv), (next_idx[0], _TYPE_USER, _STATUS_DONE, _user_payload(text)))
        next_idx[0] += 1
        return True

    watcher.set_flush_hooks(_send, lambda: True, lambda text, sent_after: None)
    watcher.set_queue_snapshot_callback(lambda snap: order.append("queue-empty" if not snap else "queue-present"))
    watcher._on_events = lambda _agent_id, events: order.append("transcript")

    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.attach(publish=watcher._publish_snapshot, wake=lambda: None)
    watcher._queue.enqueue("deliver me", "t0")
    order.clear()

    watcher._attempt_flush()

    assert sent == ["deliver me"]
    assert "transcript" in order, "the committed turn must still be emitted"
    assert order.index("queue-empty") < order.index("transcript"), (
        f"the entry must leave the queue BEFORE its turn appears; got {order}"
    )


def test_the_poll_loop_cannot_emit_the_turn_before_its_chip_departs(tmp_path: Path) -> None:
    """Contract A3b, against the OTHER thread -- the half the ordering test could not see.

    ``test_the_queue_entry_departs_before_its_turn_arrives`` drives ``_attempt_flush`` on a
    watcher whose poll thread was never started, so the flush worker is the only collector and
    its careful ordering always holds. Live there are two: ``_collect_new_events`` is
    destructive, so whichever thread scans the delivered row first is the one that emits it --
    and the poll thread wakes on agy's own sqlite write, so it wins essentially every time and
    ships the committed turn while the chip is still on screen. That is the "chat, then still
    queued, then the queue disappears" blip, and it survived the fix that was supposed to kill
    it.

    Interleaving is forced rather than raced: the poll tick fires from INSIDE the send, which
    is exactly when agy has written the row and the watchdog would have woken it.
    """
    conv = "conv-race"
    sent: list[str] = []
    order: list[str] = []
    emitted: list[dict[str, Any]] = []

    watcher = _make_watcher(tmp_path, [conv])
    next_idx = [100]

    def _send(text: str) -> bool:
        sent.append(text)
        append_step(_conv_db_path(tmp_path, conv), (next_idx[0], _TYPE_USER, _STATUS_DONE, _user_payload(text)))
        next_idx[0] += 1
        # The poll thread, waking on agy's write mid-send. Without the embargo this emits the
        # user turn here -- before finish_flush has removed the entry.
        watcher._poll_once()
        return True

    def _on_events(_agent_id: str, events: list[dict[str, Any]]) -> None:
        order.append("transcript")
        emitted.extend(events)

    watcher.set_flush_hooks(_send, lambda: True, lambda text, sent_after: None)
    watcher.set_queue_snapshot_callback(lambda snap: order.append("queue-empty" if not snap else "queue-present"))
    watcher._on_events = _on_events

    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.attach(publish=watcher._publish_snapshot, wake=lambda: None)
    watcher._queue.enqueue("deliver me", "t0")
    order.clear()

    watcher._attempt_flush()

    assert sent == ["deliver me"]
    assert "transcript" in order, "the committed turn must still be emitted"
    assert order.index("queue-empty") < order.index("transcript"), (
        f"the entry must leave the queue BEFORE its turn appears, whichever thread scanned it; got {order}"
    )
    # Conservation: the embargo must DELAY the row, never drop it or double it. A fix that
    # simply swallowed the poll thread's copy would satisfy the ordering assert above.
    delivered_rows = [e for e in emitted if e.get("type") == "user_message" and e.get("content") == "deliver me"]
    assert len(delivered_rows) == 1, f"the delivered turn must be emitted exactly once; got {len(delivered_rows)}"


def test_the_embargo_is_released_when_a_flush_never_witnesses_its_block(tmp_path: Path) -> None:
    """The embargo must not be able to wedge the transcript.

    It is a deadline, not a flag, precisely so a flush thread that dies mid-send cannot mute
    the poll thread forever -- but the ordinary no-delivery path must clear it immediately
    rather than leaving the transcript muted for the full ceiling.
    """
    conv = "conv-embargo"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent, does_commit=False)
    # This test is about what happens AFTER the window expires; the real 15s is dead wait.
    watcher._delivery_witness_seconds = 0.1
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.attach(publish=watcher._publish_snapshot, wake=lambda: None)
    watcher._queue.enqueue("never lands", "t0")

    watcher._attempt_flush()

    assert sent == ["never lands"], "the send was attempted"
    assert watcher._emit_embargo_until == 0.0, "a flush that witnessed nothing must still lift the embargo"

    # And the poll thread emits again straight away.
    emitted: list[str] = []
    watcher._on_events = lambda _agent_id, events: emitted.append("transcript")
    append_step(_conv_db_path(tmp_path, conv), (200, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("later")))
    watcher._poll_once()
    assert emitted == ["transcript"], "the transcript must not stay muted after a failed flush"


def test_scans_hold_one_connection_and_stop_closes_it(tmp_path: Path) -> None:
    """The read path must be side-effect-free: a per-scan open/close writes to the
    watched conversations dir (wal-index build, WAL reset), so every scan would wake the
    next one -- a self-sustaining poll loop that pegs a core. The watcher instead holds
    one read-only connection per db, still sees rows agy commits later through it, and
    closes it on stop."""
    conv = "77777777-7777-7777-7777-777777777777"
    watcher = _make_watcher(tmp_path, [conv])
    db_path = _conv_db_path(tmp_path, conv)
    build_steps_db(db_path, [(0, _TYPE_USER, _STATUS_DONE, _user_payload("first"))])

    assert len(watcher._collect_new_events()) == 1
    assert list(watcher._connections) == [db_path]
    held = watcher._connections[db_path]

    # A later commit from agy's own connection is visible through the held one.
    append_step(db_path, (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("later")))
    assert len(watcher._collect_new_events()) == 1
    assert watcher._connections[db_path] is held

    watcher.stop()
    assert watcher._connections == {}


def test_a_loader_reads_a_settled_conversation_with_no_thread_and_releases_what_it_held(tmp_path: Path) -> None:
    """An archived agy agent's segment reads through the loader: built unstarted and primed once,
    every event naming its agent, and ``close`` drops the held connections and the per-agent
    registries a build claims."""
    conv = "44444444-4444-4444-4444-444444444444"
    (tmp_path / "antigravity_conversation_ids").write_text(conv + "\n")
    db = _conv_db_path(tmp_path, conv)
    db.parent.mkdir(parents=True, exist_ok=True)
    build_steps_db(
        db,
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("<USER_REQUEST>\nhi\n</USER_REQUEST>")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("all done")),
        ],
    )
    agent_id = f"agent-loader-{tmp_path.name}"
    agent_info = AgentInfo(
        id=agent_id, name="agy-archived", state="STOPPED", agent_state_dir=tmp_path, claude_config_dir=tmp_path
    )

    loader = AntigravitySessionWatcher.build_loader(agent_info)

    events = loader.get_all_events()
    assert [event["type"] for event in events] == ["user_message", "assistant_message"]
    assert {event["agent_id"] for event in events} == {agent_id}
    assert loader.get_total_event_count() == 2
    assert loader._thread is None and loader._active_watch_observer is None
    assert loader._connections != {}
    loader.close()
    assert loader._connections == {}


_NO_SOURCES = ReplyDraftSources(capture_pane=lambda: None, read_streamed_reply=lambda: None)


def test_reply_draft_is_the_planner_step_agy_is_writing(tmp_path: Path) -> None:
    conv = "dddddddd-0000-0000-0000-000000000001"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("tell me about tides")),
            (1, _TYPE_PLANNER, _STATUS_GENERATING, _planner_payload("Tides rise ")),
        ],
    )
    events = watcher._collect_new_events()

    assert [e["type"] for e in events] == ["user_message"]
    assert watcher.read_reply_draft(_NO_SOURCES) == ReplyDraft(after_event_id=f"{conv}:0:user", text="Tides rise")


def test_reply_draft_follows_the_row_and_is_dropped_when_the_reply_lands(tmp_path: Path) -> None:
    conv = "dddddddd-0000-0000-0000-000000000002"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("tell me about tides")),
            (1, _TYPE_PLANNER, _STATUS_GENERATING, _planner_payload("Tides")),
        ],
    )
    watcher._collect_new_events()
    set_step_status(db, 1, _STATUS_GENERATING, _planner_payload("Tides rise twice"))
    watcher._collect_new_events()
    assert watcher.read_reply_draft(_NO_SOURCES) == ReplyDraft(
        after_event_id=f"{conv}:0:user", text="Tides rise twice"
    )

    set_step_status(db, 1, _STATUS_DONE, _planner_payload("Tides rise twice a day."))
    events = watcher._collect_new_events()

    assert [e.get("text") for e in events] == ["Tides rise twice a day."]
    assert watcher.read_reply_draft(_NO_SOURCES) == ReplyDraft(after_event_id=f"{conv}:1:assistant", text="")


def test_reply_draft_is_kept_while_a_later_row_is_mid_write(tmp_path: Path) -> None:
    conv = "dddddddd-0000-0000-0000-000000000003"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("tell me about tides")),
            (1, _TYPE_PLANNER, _STATUS_GENERATING, _planner_payload("Tides rise")),
        ],
    )
    watcher._collect_new_events()
    set_step_status(db, 1, _STATUS_GENERATING, _tag_len_overrun())
    watcher._collect_new_events()

    assert watcher.read_reply_draft(_NO_SOURCES) == ReplyDraft(after_event_id=f"{conv}:0:user", text="Tides rise")


def test_reply_draft_is_empty_once_the_newest_row_is_not_a_planner_step_being_written(tmp_path: Path) -> None:
    conv = "dddddddd-0000-0000-0000-000000000004"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("list files")),
            (1, _TYPE_PLANNER, _STATUS_GENERATING, _planner_payload("Let me look")),
        ],
    )
    watcher._collect_new_events()
    append_step(db, (2, _TYPE_RUN_COMMAND, _STATUS_RUNNING, _tool_payload("", short="Running ls")))
    watcher._collect_new_events()

    draft = watcher.read_reply_draft(_NO_SOURCES)
    assert draft is not None and draft.text == ""


# Model switches: typed by the same worker, alone, between turns


# The models the picks below name, as the agent's last fetch listed them.
_LISTED_MODELS = AgyModelListSnapshot(
    models_output=agy_models_output(
        (
            ("gemini-3.8-flash-high", "Gemini 3.8 Flash (High)"),
            ("gemini-3.8-flash-medium", "Gemini 3.8 Flash (Medium)"),
            ("gemini-3.8-flash-low", "Gemini 3.8 Flash (Low)"),
            ("claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)"),
            ("claude-opus-4-6-thinking", "Claude Opus 4.6 (Thinking)"),
        )
    ),
    effort_output_by_slug={},
    fetched_at=datetime(2026, 11, 13, tzinfo=timezone.utc),
)


def _pick(tmp_path: Path, model_id: str, effort: str | None) -> None:
    """Make a pick the way the model bar's route does: through the agent's resolver."""
    agent_info = build_agent_info(tmp_path)
    write_agent_model_list(agent_info, _LISTED_MODELS)
    result = AntigravityModelResolver.build(agent_info).switch(
        ModelIdentity(model_id=model_id, effort=effort, fast=False),
        frozenset({ModelAxis.MODEL, ModelAxis.EFFORT}),
        refuse_to_type,
    )
    assert result.ok


def _repick_while_typing(tmp_path: Path, watcher: AntigravitySessionWatcher) -> None:
    """Make the user pick `gemini-3.8-flash` at `low` while the worker is typing `/model claude-sonnet-4-6`."""
    send = watcher._flush_send
    assert send is not None

    def _send_while_the_user_picks_again(text: str) -> bool:
        if text == "/model claude-sonnet-4-6":
            _pick(tmp_path, "gemini-3.8-flash", "low")
        return send(text)

    watcher.set_flush_hooks(_send_while_the_user_picks_again, lambda: True, lambda text, sent_after: None)


def _parked_then_committed_watcher(
    tmp_path: Path, conv: str, sent: list[str], resent: list[tuple[str, float]]
) -> AntigravitySessionWatcher:
    """A watcher whose first send of a block parks and whose later ones commit, recording what it notes as resent."""
    watcher = _flushing_watcher(tmp_path, conv, sent, does_commit=False)
    watcher._delivery_witness_seconds = 0.1
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [
            (0, _TYPE_USER, _STATUS_DONE, _user_payload("go")),
            (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")),
        ],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    watcher._queue.attach(publish=watcher._publish_snapshot, wake=lambda: None)

    def _send(text: str) -> bool:
        sent.append(text)
        if len(sent) > 1:
            append_step(_conv_db_path(tmp_path, conv), (100, _TYPE_USER, _STATUS_DONE, _user_payload(text)))
        return True

    watcher.set_flush_hooks(_send, lambda: True, lambda text, sent_after: resent.append((text, sent_after)))
    return watcher


def test_a_block_that_lands_on_a_later_pass_is_noted_as_sent_again(tmp_path: Path) -> None:
    sent: list[str] = []
    resent: list[tuple[str, float]] = []
    watcher = _parked_then_committed_watcher(tmp_path, "conv-repeat", sent, resent)
    watcher._queue.enqueue("hello", "t0")

    watcher._attempt_flush()
    first_pass_ended_at = time.time()
    assert (sent, resent) == (["hello"], [])

    watcher._attempt_flush()
    assert sent == ["hello", "hello"]
    ((text, sent_after),) = resent
    assert text == "hello"
    # A first copy that landed during the first pass still counts as this message.
    assert sent_after < first_pass_ended_at - TRANSCRIPT_CLOCK_SLACK_SECONDS


def _raise_on_slash_commands(watcher: AntigravitySessionWatcher, sent: list[str]) -> None:
    """Make the watcher's send record and then raise for a slash command, as when the agent cannot be found."""
    send = watcher._flush_send
    assert send is not None

    def _send_raising_for_slash_commands(text: str) -> bool:
        if text.startswith("/"):
            sent.append(text)
            raise SendFailedError("the agent could not be found")
        return send(text)

    watcher.set_flush_hooks(_send_raising_for_slash_commands, lambda: True, lambda text, sent_after: None)


def _close_turn(tmp_path: Path, conv: str, watcher: AntigravitySessionWatcher) -> None:
    append_step(_conv_db_path(tmp_path, conv), (2, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("done")))
    (tmp_path / ACTIVE_MARKER_FILENAME).unlink(missing_ok=True)
    watcher._collect_new_events()
    watcher._publish_turn_state()


def _idle_flushing_watcher(
    tmp_path: Path, conv: str, sent: list[str], *, is_slash_command_delivered: bool = True
) -> AntigravitySessionWatcher:
    """A ``_flushing_watcher`` whose agent has just finished a turn, so nothing holds the flush."""
    watcher = _flushing_watcher(tmp_path, conv, sent, is_slash_command_delivered=is_slash_command_delivered)
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [(0, _TYPE_USER, _STATUS_DONE, _user_payload("go")), (1, _TYPE_PLANNER, _STATUS_DONE, _planner_payload("ok"))],
    )
    watcher._collect_new_events()
    watcher._publish_turn_state()
    return watcher


def test_a_model_switch_waits_for_the_turn_to_close(tmp_path: Path) -> None:
    """A pick made mid-turn is not typed into it: agy may be showing a dialog the keys would answer."""
    conv = "conv-switch-open"
    sent: list[str] = []
    watcher = _flushing_watcher(tmp_path, conv, sent)
    build_steps_db(
        _conv_db_path(tmp_path, conv),
        [(0, _TYPE_USER, _STATUS_DONE, _user_payload("go")), (1, _TYPE_RUN_COMMAND, _STATUS_DONE, _tool_payload())],
    )
    (tmp_path / ACTIVE_MARKER_FILENAME).write_text("")
    watcher._collect_new_events()
    watcher._publish_turn_state()
    _pick(tmp_path, "gemini-3.8-flash", "low")

    watcher._attempt_flush()
    assert sent == []

    _close_turn(tmp_path, conv, watcher)
    watcher._attempt_flush()
    assert sent == ["/model gemini-3.8-flash-low"]

    watcher._attempt_flush()
    assert sent == ["/model gemini-3.8-flash-low"], "a delivered switch is typed once"


def test_a_model_switch_is_typed_alone_ahead_of_held_messages(tmp_path: Path) -> None:
    """The command never rides in the block: agy would read it as part of the message."""
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-block", sent)
    watcher._queue.enqueue("next thing", "t0")
    watcher._queue.enqueue("and another", "t1")
    _pick(tmp_path, "claude-opus-4-6-thinking", None)

    watcher._attempt_flush()

    assert sent == ["/model claude-opus-4-6-thinking", "next thing\nand another"]
    assert watcher.get_queued_messages() == []


def test_only_the_newest_model_pick_is_typed(tmp_path: Path) -> None:
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-newest", sent)
    _pick(tmp_path, "claude-sonnet-4-6", None)
    _pick(tmp_path, "gemini-3.8-flash", "medium")

    watcher._attempt_flush()

    assert sent == ["/model gemini-3.8-flash-medium"]


def test_an_undelivered_model_switch_is_retried_then_dropped(tmp_path: Path) -> None:
    """A failed send is retried on later passes, but not forever, and held messages wait behind it."""
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-retry", sent, is_slash_command_delivered=False)
    watcher._queue.enqueue("next thing", "t0")
    _pick(tmp_path, "gemini-3.8-flash", "high")

    for _ in range(MAX_DELIVERY_ATTEMPTS + 2):
        watcher._attempt_flush()

    assert sent == ["/model gemini-3.8-flash-high"] * MAX_DELIVERY_ATTEMPTS + ["next thing"]


def test_a_model_switch_whose_send_raises_is_still_dropped_after_its_attempts(tmp_path: Path) -> None:
    """A send that raises counts as an attempt, so the held messages are not stuck behind the switch."""
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-raises", sent)
    _raise_on_slash_commands(watcher, sent)
    watcher._queue.enqueue("next thing", "t0")
    _pick(tmp_path, "gemini-3.8-flash", "high")

    for _ in range(MAX_DELIVERY_ATTEMPTS):
        with pytest.raises(SendFailedError):
            watcher._attempt_flush()
    watcher._attempt_flush()

    assert sent == ["/model gemini-3.8-flash-high"] * MAX_DELIVERY_ATTEMPTS + ["next thing"]
    assert watcher.get_queued_messages() == []


@pytest.mark.parametrize("does_send_raise", [False, True])
def test_a_message_waiting_behind_a_failed_model_switch_reads_as_queued(tmp_path: Path, does_send_raise: bool) -> None:
    """Accepted against an idle agy, a message reads Sending; once the switch ahead of it fails, it is waiting."""
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-demote", sent, is_slash_command_delivered=False)
    if does_send_raise:
        _raise_on_slash_commands(watcher, sent)
    watcher._queue.enqueue("next thing", "t0", is_turn_open=False)
    _pick(tmp_path, "gemini-3.8-flash", "low")
    assert [entry["is_sending"] for entry in watcher.get_queued_messages()] == [True]

    if does_send_raise:
        with pytest.raises(SendFailedError):
            watcher._attempt_flush()
    else:
        watcher._attempt_flush()

    assert sent == ["/model gemini-3.8-flash-low"]
    assert [entry["is_sending"] for entry in watcher.get_queued_messages()] == [False]


def test_a_message_behind_a_failed_switch_a_newer_pick_replaced_still_reads_sending(tmp_path: Path) -> None:
    """The newer pick is typed on the very next pass, so the message is still on its way."""
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-failed-superseded", sent, is_slash_command_delivered=False)
    _repick_while_typing(tmp_path, watcher)
    watcher._queue.enqueue("next thing", "t0", is_turn_open=False)
    _pick(tmp_path, "claude-sonnet-4-6", None)

    watcher._attempt_flush()

    assert sent == ["/model claude-sonnet-4-6"]
    assert [entry["is_sending"] for entry in watcher.get_queued_messages()] == [True]


def test_a_pick_made_while_a_switch_is_typed_goes_next_and_the_block_runs_on_it(tmp_path: Path) -> None:
    sent: list[str] = []
    watcher = _idle_flushing_watcher(tmp_path, "conv-switch-superseded", sent)
    _repick_while_typing(tmp_path, watcher)
    watcher._queue.enqueue("next thing", "t0")
    _pick(tmp_path, "claude-sonnet-4-6", None)

    watcher._attempt_flush()

    assert sent == ["/model claude-sonnet-4-6"]
    assert [entry["content"] for entry in watcher.get_queued_messages()] == ["next thing"]

    watcher._attempt_flush()

    assert sent == ["/model claude-sonnet-4-6", "/model gemini-3.8-flash-low", "next thing"]
    assert watcher.get_queued_messages() == []


# A reply's model and tokens


_USAGE = {"input_tokens": 900, "cache_write_tokens": 0, "cache_read_tokens": 4000, "output_tokens": 60}


def _counted_planner_payload(text: str, generator_idx: int, *, thinking: str = "") -> bytes:
    usage = build_usage(input_tokens=900, cache_read_tokens=4000, output_tokens=60)
    metadata = build_metadata(source=2, extra=usage + generator_link(generator_idx))
    planner = (str_field(1, text) if text else b"") + (str_field(3, thinking) if thinking else b"")
    return build_step_payload(metadata, body=len_field(20, planner))


def _linked_tool_payload(generator_idx: int, call_id: str = "abc123") -> bytes:
    metadata = build_tool_metadata(
        "run_command", '{"CommandLine":"ls"}', call_id=call_id, extra=generator_link(generator_idx)
    )
    return build_step_payload(metadata, body=build_tool_body(result="ok", tool_action="Running ls"))


def _replies(events: list[dict[str, Any]]) -> list[tuple[str, str, Any]]:
    return [(e["event_id"], e["model"], e["usage"]) for e in events if e["type"] == "assistant_message"]


def test_a_reply_carries_its_calls_model_and_tokens(tmp_path: Path) -> None:
    conv = "a1111111-1111-1111-1111-111111111111"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(db, [(0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("hi", 0))])
    add_generator(db, 0, build_generator("gemini-4-hydrogen", [0]))
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "gemini-4-hydrogen", _USAGE)]


def test_a_model_call_row_that_lands_after_the_reply_replaces_it_with_the_model(tmp_path: Path) -> None:
    """agy commits the model call after the step: the reply goes out as unknown and is then replaced, once."""
    conv = "a2222222-2222-2222-2222-222222222222"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(db, [(0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("hi", 0))])
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "unknown", _USAGE)]

    add_generator(db, 0, build_generator("gemini-4-hydrogen", [0]))
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "gemini-4-hydrogen", _USAGE)]
    assert _replies(watcher.get_all_events()) == [(f"{conv}:0:assistant", "gemini-4-hydrogen", _USAGE)]
    assert watcher._collect_new_events() == []


def test_a_late_model_call_row_is_read_on_the_next_pass(tmp_path: Path) -> None:
    conv = "a3333333-3333-3333-3333-333333333333"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(db, [(0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("hi", 0))])
    add_generator(db, 0, build_generator("", [0]))
    assert _replies(watcher._collect_new_events())[0][1] == "unknown"
    # agy fills the row in (a model call row without a model is read again until it names one).
    connection = sqlite3.connect(db)
    connection.execute("UPDATE gen_metadata SET data = ? WHERE idx = 0", (build_generator("gemini-4-hydrogen", [0]),))
    connection.commit()
    connection.close()
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "gemini-4-hydrogen", _USAGE)]


def test_an_unnamed_model_call_row_behind_a_named_one_is_still_read_again(tmp_path: Path) -> None:
    """A later model call naming its model does not move the cursor past an earlier one still unnamed."""
    conv = "a7777777-7777-7777-7777-777777777777"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("first", 0)),
            (1, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("second", 1)),
        ],
    )
    add_generator(db, 0, build_generator("", [0]))
    add_generator(db, 1, build_generator("gemini-4-carbon", [1]))
    assert [reply[1] for reply in _replies(watcher._collect_new_events())] == ["unknown", "gemini-4-carbon"]

    connection = sqlite3.connect(db)
    connection.execute("UPDATE gen_metadata SET data = ? WHERE idx = 0", (build_generator("gemini-4-hydrogen", [0]),))
    connection.commit()
    connection.close()
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "gemini-4-hydrogen", _USAGE)]
    assert watcher._models[conv].scan_from == 2
    assert watcher._collect_new_events() == []


def test_a_store_without_model_calls_keeps_the_placeholder(tmp_path: Path) -> None:
    conv = "a4444444-4444-4444-4444-444444444444"
    watcher = _make_watcher(tmp_path, [conv])
    build_steps_db(
        _conv_db_path(tmp_path, conv), [(0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("hi", 0))]
    )
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:0:assistant", "unknown", _USAGE)]


def test_a_silent_planners_tokens_go_on_its_calls_tool_call_once(tmp_path: Path) -> None:
    """A planner step that shows nothing still made the call: its tokens count on the tool call it produced."""
    conv = "a5555555-5555-5555-5555-555555555555"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_PLANNER, _STATUS_DONE, _counted_planner_payload("", 3)),
            (1, _TYPE_RUN_COMMAND, _STATUS_DONE, _linked_tool_payload(3, "first")),
            (2, _TYPE_RUN_COMMAND, _STATUS_DONE, _linked_tool_payload(3, "second")),
        ],
    )
    add_generator(db, 3, build_generator("gemini-4-hydrogen", [0, 1, 2]))
    assert _replies(watcher._collect_new_events()) == [
        (f"{conv}:1:toolcall", "gemini-4-hydrogen", _USAGE),
        (f"{conv}:2:toolcall", "gemini-4-hydrogen", None),
    ]


def test_a_silent_planner_settling_after_its_tool_call_puts_its_tokens_on_it(tmp_path: Path) -> None:
    conv = "a6666666-6666-6666-6666-666666666666"
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(
        db,
        [
            (0, _TYPE_PLANNER, _STATUS_GENERATING, _counted_planner_payload("", 0)),
            (1, _TYPE_RUN_COMMAND, _STATUS_RUNNING, _linked_tool_payload(0)),
        ],
    )
    add_generator(db, 0, build_generator("gemini-4-hydrogen", [0, 1]))
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:1:toolcall", "gemini-4-hydrogen", None)]

    set_step_status(db, 0, _STATUS_DONE, _counted_planner_payload("", 0))
    assert _replies(watcher._collect_new_events()) == [(f"{conv}:1:toolcall", "gemini-4-hydrogen", _USAGE)]
    # Re-reading the settled planner (the running tool row holds the cursor) moves nothing again.
    assert _replies(watcher._collect_new_events()) == []


def test_a_loader_reads_a_real_model_calls_reply_as_mngr_counts_it(tmp_path: Path) -> None:
    """The same numbers mngr's own common transcript has for this real reply."""
    conv, step_row, (generator_idx, data) = load_captured_model_call()
    watcher = _make_watcher(tmp_path, [conv])
    db = _conv_db_path(tmp_path, conv)
    build_steps_db(db, [step_row])
    add_generator(db, generator_idx, data)
    loader = AntigravitySessionWatcher.build_loader(build_agent_info(tmp_path))
    try:
        assert _replies(loader.get_all_events()) == [
            (
                f"{conv}:1:assistant",
                "gemini-4-hydrogen",
                {"input_tokens": 26913, "cache_write_tokens": 0, "cache_read_tokens": 0, "output_tokens": 142},
            )
        ]
    finally:
        loader.close()
    watcher.stop()
