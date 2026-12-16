"""Tests for the codex session watcher's read paths.

The regression these exist for: the read methods used to serve only what the background
thread had already parsed, so the first request after a system-interface restart could
answer "no transcript" for a rollout sitting on disk -- and the client caches that answer
and never refetches, leaving an empty chat until a page reload. Claude's watcher cannot
lose that race because its read paths re-read from disk on every call; these assert codex
now does the same, without the thread ever running.
"""

import json
import os
import threading
import time
from pathlib import Path
from typing import Any
from typing import Callable

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.codex.live_user_turns import drop_live_user_turns
from imbue.chat.harnesses.codex.live_user_turns import note_live_user_turn
from imbue.chat.harnesses.codex.model import CODEX_STATE_RELATIVE_PATH
from imbue.chat.harnesses.codex.watcher import CodexSessionWatcher
from imbue.chat.harnesses.codex.watcher import CodexTranscriptLoader
from imbue.chat.harnesses.codex.watcher import codex_sessions_dir
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import model_state_path
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.registry import get_usage_state_path
from imbue.chat.harnesses.session_watcher import ReplyDraft
from imbue.chat.harnesses.session_watcher import ReplyDraftSources
from imbue.chat.harnesses.session_watcher import StreamedReply
from imbue.chat.testing import ONE_PIXEL_PNG
from imbue.chat.testing import codex_image_generation_rollout_lines
from imbue.chat.testing import write_codex_rollout
from imbue.chat.testing import write_codex_rollout_without_marker
from imbue.chat.usage_state import USAGE_STATE_NAME
from imbue.chat.usage_state import read_usage_state

_TESTDATA = Path(__file__).parent / "testdata"


def _user_line(text: str, timestamp: str) -> dict[str, Any]:
    return {"timestamp": timestamp, "type": "event_msg", "payload": {"type": "user_message", "message": text}}


def _build_watcher(
    agent_state_dir: Path, on_broadcast: threading.Event | None = None
) -> tuple[CodexSessionWatcher, list[dict[str, Any]]]:
    """A watcher over ``agent_state_dir``, never started, plus the events it broadcasts.

    ``on_broadcast`` (optional) is set on every broadcast, so a started-watcher test can
    wait on the real fan-out signal instead of polling with a sleep."""
    broadcast: list[dict[str, Any]] = []

    def on_events(_agent_id: str, events: list[dict[str, Any]]) -> None:
        broadcast.extend(events)
        if on_broadcast is not None:
            on_broadcast.set()

    agent_info = AgentInfo(
        id="agent-test",
        name="test",
        state="RUNNING",
        agent_state_dir=agent_state_dir,
        claude_config_dir=agent_state_dir / "unused",
        harness=HarnessType.CODEX,
    )
    watcher = CodexSessionWatcher.build(agent_info, on_events)
    return watcher, broadcast


def test_reads_serve_history_without_the_thread_having_run(tmp_path: Path) -> None:
    """The bug: a read before the loop's first pass answered empty.

    ``start()`` is deliberately never called, which is the whole point -- this is the
    state the very first request after a restart sees.
    """
    write_codex_rollout(
        tmp_path, [_user_line("first", "2026-08-03T00:00:01Z"), _user_line("second", "2026-08-03T00:00:02Z")]
    )
    watcher, _ = _build_watcher(tmp_path)

    assert watcher.get_total_event_count() == 2
    assert [event["content"] for event in watcher.get_tail_events(50)] == ["first", "second"]
    assert len(watcher.get_all_events()) == 2


def _turn_context_line(model: str, effort: str, timestamp: str) -> dict[str, Any]:
    return {"timestamp": timestamp, "type": "turn_context", "payload": {"model": model, "effort": effort}}


def _write_model_state(agent_state_dir: Path, model: str, effort: str) -> Path:
    """Write the model-bar state file with fast on, as the ledger mirrors the selected settings."""
    state_path = model_state_path(agent_state_dir, CODEX_STATE_RELATIVE_PATH)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"model": model, "effort": effort, "fast": True}))
    return state_path


def test_effective_model_from_turn_context_is_reflected_in_the_state_file(tmp_path: Path) -> None:
    """§4b: the watcher writes the EFFECTIVE per-turn model (from turn_context) into the model-bar
    state file, preserving the ledger-owned fast bit, so a framework fallback shows in the bar."""
    # The ledger already mirrored the SELECTED settings (fast on).
    state_path = _write_model_state(tmp_path, "gpt-5.6-sol", "high")
    # The turn actually RAN on a fallback model/effort (over-quota downgrade).
    write_codex_rollout(
        tmp_path,
        [
            _turn_context_line("gpt-5.2", "low", "2026-08-03T00:00:01Z"),
            _assistant_line("m-done", "done", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    # A read drives _refresh -> the effective-model reflection.
    watcher.get_all_events()

    identity = read_model_identity(state_path)
    assert identity is not None
    assert identity.model_id == "gpt-5.2"
    assert identity.effort == "low"
    # Fast is preserved from the ledger's selected-settings write (turn_context carries no tier).
    assert identity.fast is True


def test_effective_model_matching_the_file_writes_nothing_new(tmp_path: Path) -> None:
    """When the effective model equals what the file already holds (selected == effective), the
    watcher does not rewrite it (no churn), leaving the existing content untouched."""
    state_path = _write_model_state(tmp_path, "gpt-5.6-sol", "high")
    before = state_path.read_text()
    write_codex_rollout(
        tmp_path,
        [
            _turn_context_line("gpt-5.6-sol", "high", "2026-08-03T00:00:01Z"),
            _assistant_line("m-done", "done", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()
    assert state_path.read_text() == before


def _settings_applied_line(model: str, effort: str, timestamp: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "thread_settings_applied",
            "thread_id": "thread-test",
            "thread_settings": {"model": model, "reasoning_effort": effort, "service_tier": "priority"},
        },
    }


def test_an_effort_picked_between_turns_is_not_reverted_to_the_previous_turn(tmp_path: Path) -> None:
    """Codex logs a settings change to the rollout before any turn runs on it. That append must not
    make the watcher write the previous turn's effort over the pick the ledger just recorded."""
    state_path = _write_model_state(tmp_path, "gpt-5.6-sol", "high")
    rollout = write_codex_rollout(
        tmp_path,
        [
            _turn_context_line("gpt-5.6-sol", "high", "2026-08-03T00:00:01Z"),
            _assistant_line("m-done", "done", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()

    # The user picks a new effort between turns: the ledger records it, and codex appends the
    # change to the rollout.
    _write_model_state(tmp_path, "gpt-5.6-sol", "max")
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_settings_applied_line("gpt-5.6-sol", "max", "2026-08-03T00:00:03Z")) + "\n")
    watcher.get_all_events()

    identity = read_model_identity(state_path)
    assert identity is not None
    assert identity.effort == "max"


def test_a_fallback_turn_after_an_effort_change_is_still_reflected(tmp_path: Path) -> None:
    """A settings change holds off the reflection only until the next turn: a turn that then runs on
    a fallback still shows in the bar."""
    state_path = _write_model_state(tmp_path, "gpt-5.6-sol", "max")
    write_codex_rollout(
        tmp_path,
        [
            _turn_context_line("gpt-5.6-sol", "high", "2026-08-03T00:00:01Z"),
            _settings_applied_line("gpt-5.6-sol", "max", "2026-08-03T00:00:02Z"),
            _turn_context_line("gpt-5.2", "low", "2026-08-03T00:00:03Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()

    identity = read_model_identity(state_path)
    assert identity is not None
    assert identity.model_id == "gpt-5.2"
    assert identity.effort == "low"


def test_resolves_newest_rollout_when_no_marker(tmp_path: Path) -> None:
    """A web-only codex agent never gets a UserPromptSubmit marker; the newest rollout is tailed anyway.

    This is the transcript fix: the app-server does not fire the ``UserPromptSubmit`` hook (which
    writes ``codex_transcript_path``) on a programmatic turn, so without the fallback the web chat
    renders empty. With one thread per daemon the newest rollout IS the live conversation.
    """
    write_codex_rollout_without_marker(tmp_path, [_user_line("web-first", "2026-08-03T00:00:01Z")])
    assert not (tmp_path / "codex_transcript_path").exists()
    watcher, _ = _build_watcher(tmp_path)

    assert watcher.get_total_event_count() == 1
    assert [event["content"] for event in watcher.get_tail_events(50)] == ["web-first"]


def test_marker_takes_precedence_over_newest_rollout(tmp_path: Path) -> None:
    """When the marker IS present it wins -- the deterministic TUI path is preserved."""
    marked = write_codex_rollout(tmp_path, [_user_line("marked", "2026-08-03T00:00:01Z")])
    # A second, newer rollout with no bearing on the marker must NOT be picked while the marker points elsewhere.
    other = write_codex_rollout_without_marker(
        tmp_path,
        [_user_line("unmarked-newer", "2026-08-03T00:00:09Z")],
        name="rollout-2026-08-03T00-00-09-other.jsonl",
    )
    # Force it newest by mtime.
    os.utime(other, (10**10, 10**10))
    assert (tmp_path / "codex_transcript_path").read_text().strip() == str(marked)
    watcher, _ = _build_watcher(tmp_path)

    assert [event["content"] for event in watcher.get_tail_events(50)] == ["marked"]


def test_a_read_does_not_stop_the_loop_broadcasting_those_events(tmp_path: Path) -> None:
    """Reads advance the read cursor; the emit bookmark is separate.

    Without the split, a read would consume the bytes and the loop would then have
    nothing to broadcast -- so the live stream would silently lose exactly the events a
    reader happened to pull in first. Uses an assistant line (agent output the file reader
    still owns live) rather than a user line (now suppressed live -- see the suppression test).
    """
    write_codex_rollout(tmp_path, [_assistant_line("m1", "only", "2026-08-03T00:00:01Z")])
    watcher, broadcast = _build_watcher(tmp_path)

    assert len(watcher.get_tail_events(50)) == 1
    assert broadcast == []

    watcher._emit_cycle()
    assert [event["text"] for event in broadcast] == ["only"]

    # Idempotent: a second pass re-broadcasts nothing.
    watcher._emit_cycle()
    assert len(broadcast) == 1


def test_user_turns_the_ledger_already_broadcast_are_suppressed_from_the_file_broadcast(tmp_path: Path) -> None:
    """Fix 1: the subscribed ledger owns the LIVE user-turn, so once it has broadcast a turn
    the file reader must NOT broadcast a competing copy (the unordered second channel A3b
    forbids). The user-turn still lives in the store, so the read paths -- the hydration a
    page load rebuilds from -- serve it; only the live broadcast omits it. Agent output on
    the same pass is still broadcast."""
    drop_live_user_turns("agent-test")
    write_codex_rollout(
        tmp_path,
        [
            _user_line("hi there", "2026-08-03T00:00:01Z"),
            _assistant_line("m1", "reply", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, broadcast = _build_watcher(tmp_path)
    # The ledger heard the commit and broadcast its copy first (the healthy ordering the
    # manager guarantees by recording before its broadcast).
    user_turn_id = watcher.get_all_events()[0]["event_id"]
    note_live_user_turn("agent-test", user_turn_id)
    watcher._emit_cycle()

    # The broadcast carries the agent message but NOT the user turn.
    assert [event["type"] for event in broadcast] == ["assistant_message"]
    # The reads (hydration/backfill) DO include the user turn.
    all_types = [event["type"] for event in watcher.get_all_events()]
    assert all_types == ["user_message", "assistant_message"]
    # Suppressed events are still counted-as-sent: a later pass never leaks them into the broadcast.
    watcher._emit_cycle()
    assert [event["type"] for event in broadcast] == ["assistant_message"]


def test_a_user_turn_the_ledger_never_broadcast_flows_from_the_file(tmp_path: Path) -> None:
    """The suppression is conditional on the ledger having actually delivered the turn: a
    ledger deaf to the commit (a connection built against a daemon still starting -- the
    stopped-agent revive path) never broadcasts it, and an unconditionally suppressed file
    copy would leave the turn invisible on the live stream forever, with the frontend's
    "Sending..." bubble waiting on exactly that arrival."""
    drop_live_user_turns("agent-test")
    write_codex_rollout(
        tmp_path,
        [
            _user_line("revived send", "2026-08-03T00:00:01Z"),
            _assistant_line("m1", "reply", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, broadcast = _build_watcher(tmp_path)
    watcher._emit_cycle()

    assert [event["type"] for event in broadcast] == ["user_message", "assistant_message"]
    assert broadcast[0]["content"] == "revived send"


def test_reads_pick_up_lines_appended_after_the_first_read(tmp_path: Path) -> None:
    """Refresh is incremental, so a later read sees appended turns without a restart."""
    rollout = write_codex_rollout(tmp_path, [_user_line("first", "2026-08-03T00:00:01Z")])
    watcher, _ = _build_watcher(tmp_path)
    assert watcher.get_total_event_count() == 1

    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_user_line("second", "2026-08-03T00:00:02Z")) + "\n")

    assert watcher.get_total_event_count() == 2
    assert [event["content"] for event in watcher.get_tail_events(50)] == ["first", "second"]


def test_a_line_nested_deeper_than_the_json_decoder_recurses_is_skipped(tmp_path: Path) -> None:
    rollout = write_codex_rollout(tmp_path, [_user_line("first", "2026-08-03T00:00:01Z")])
    with rollout.open("a", encoding="utf-8") as rollout_file:
        rollout_file.write("[" * 100_000 + "]" * 100_000 + "\n")
        rollout_file.write(json.dumps(_user_line("second", "2026-08-03T00:00:02Z")) + "\n")
    watcher, _ = _build_watcher(tmp_path)

    events = watcher.get_all_events()
    assert [event["content"] for event in events] == ["first", "second"]
    # A user message carries no payload, so its detail read scans the whole rollout, past the deep line.
    assert watcher.get_event_detail(events[0]["event_id"]) is None


def test_an_unfinished_last_line_nested_deeper_than_the_json_decoder_recurses_is_held_back(tmp_path: Path) -> None:
    rollout = write_codex_rollout(tmp_path, [_user_line("first", "2026-08-03T00:00:01Z")])
    with rollout.open("a", encoding="utf-8") as rollout_file:
        rollout_file.write("[" * 100_000)
    watcher, _ = _build_watcher(tmp_path)

    assert [event["content"] for event in watcher.get_all_events()] == ["first"]
    with rollout.open("a", encoding="utf-8") as rollout_file:
        rollout_file.write("]" * 100_000 + "\n")
        rollout_file.write(json.dumps(_user_line("second", "2026-08-03T00:00:02Z")) + "\n")
    assert [event["content"] for event in watcher.get_all_events()] == ["first", "second"]


def test_missing_marker_reads_empty_rather_than_raising(tmp_path: Path) -> None:
    """An agent that has not taken a turn yet has no marker; that is normal, not an error."""
    watcher, _ = _build_watcher(tmp_path)
    assert watcher.get_total_event_count() == 0
    assert watcher.get_tail_events(50) == []


def _wait_for(broadcast_signal: threading.Event, predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Wait until ``predicate`` holds, woken by the watcher's own broadcast signal.

    Uses the fan-out ``Event`` rather than a sleep-poll: each broadcast sets it, we
    re-check the predicate, and clear. The watch loop wakes on a watchdog event or its
    poll safety-net, so the end state is reached within a few seconds regardless."""
    deadline = time.monotonic() + timeout
    while not predicate():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        broadcast_signal.wait(timeout=remaining)
        broadcast_signal.clear()


def test_start_tails_the_rollout_via_the_shared_watcher(tmp_path: Path) -> None:
    """``start`` primes the backlog without broadcasting it, then picks up appends live.

    This is the path the shared ``PathWatcher`` drives: the pre-existing transcript is
    served over the REST read paths (broadcasting it would flood the bounded SSE queues on
    long histories), while a line appended after start reaches the broadcast via the watch
    loop. Uses assistant lines -- agent output the file reader still broadcasts live (user
    turns are ledger-owned now)."""
    broadcast_signal = threading.Event()
    rollout = write_codex_rollout(tmp_path, [_assistant_line("m1", "first", "2026-08-03T00:00:01Z")])
    watcher, broadcast = _build_watcher(tmp_path, broadcast_signal)
    watcher.start()
    try:
        # The backlog is resident (served by reads) but was never broadcast.
        assert [event["text"] for event in watcher.get_all_events()] == ["first"]
        assert broadcast == []

        with rollout.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_assistant_line("m2", "second", "2026-08-03T00:00:02Z")) + "\n")

        _wait_for(broadcast_signal, lambda: [event["text"] for event in broadcast] == ["second"])
        assert [event["text"] for event in broadcast] == ["second"]
        assert [event["text"] for event in watcher.get_all_events()] == ["first", "second"]
    finally:
        watcher.stop()


def test_multibyte_char_split_across_reads_is_preserved(tmp_path: Path) -> None:
    """A UTF-8 character straddling a read boundary is completed (buffered as bytes)
    before decoding, so it is not corrupted into a replacement char."""
    watcher, _ = _build_watcher(tmp_path)
    # ensure_ascii=False so the emoji is raw UTF-8 in the file, as codex writes it
    # (serde_json does not escape non-ASCII -- real rollouts carry raw multi-byte bytes).
    data = (json.dumps(_user_line("hi\U0001f389", "2026-08-03T00:00:01Z"), ensure_ascii=False) + "\n").encode("utf-8")
    # Split in the middle of the four-byte emoji, straddling the read boundary.
    split = data.index("\U0001f389".encode("utf-8")) + 2
    sessions_dir = codex_sessions_dir(tmp_path) / "2026" / "08" / "03"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    rollout = sessions_dir / "rollout-2026-08-03T00-00-00-test.jsonl"
    (tmp_path / "codex_transcript_path").write_text(str(rollout), encoding="utf-8")
    # First chunk ends mid-character with no newline: the line is incomplete, nothing yet.
    rollout.write_bytes(data[:split])
    assert watcher.get_total_event_count() == 0
    # The rest completes the character and the line.
    with rollout.open("ab") as handle:
        handle.write(data[split:])
    assert [event["content"] for event in watcher.get_tail_events(10)] == ["hi\U0001f389"]


def _assistant_line(msg_id: str, text: str, timestamp: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "id": msg_id,
            "content": [{"type": "output_text", "text": text}],
        },
    }


def test_supersession_replaces_and_rebroadcasts(tmp_path: Path) -> None:
    """A re-serialised assistant message with UPDATED content (same id) replaces the
    stored copy -- not kept stale, not duplicated -- and is re-broadcast so the client
    upgrades its held copy."""
    watcher, broadcast = _build_watcher(tmp_path)
    rollout = write_codex_rollout(tmp_path, [_assistant_line("m1", "first", "2026-08-03T00:00:01Z")])
    watcher._emit_cycle()
    assert [e["text"] for e in broadcast if e["type"] == "assistant_message"] == ["first"]

    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_assistant_line("m1", "first, corrected", "2026-08-03T00:00:02Z")) + "\n")
    watcher._emit_cycle()

    assistants = [e for e in watcher.get_all_events() if e["type"] == "assistant_message"]
    assert [e["text"] for e in assistants] == ["first, corrected"]
    rebroadcast = [e for e in broadcast if e["type"] == "assistant_message"]
    assert rebroadcast[-1]["text"] == "first, corrected"


def _tool_call_line(call_id: str, name: str, args: str, timestamp: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": call_id, "name": name, "arguments": args},
    }


def _abort_line(turn_id: str, timestamp: str) -> dict[str, Any]:
    return {"timestamp": timestamp, "type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": turn_id}}


def test_interrupt_synthesizes_results_for_open_calls(tmp_path: Path) -> None:
    """A turn_aborted with an in-flight tool call (no result) gets a synthetic
    'Interrupted.' result, keyed on the id a real result would use, so the card resolves
    instead of spinning forever."""
    watcher, _ = _build_watcher(tmp_path)
    write_codex_rollout(
        tmp_path,
        [
            _tool_call_line("c1", "exec", '{"cmd":"sleep 999"}', "2026-08-03T00:00:01Z"),
            _abort_line("t1", "2026-08-03T00:00:02Z"),
        ],
    )
    results = [e for e in watcher.get_all_events() if e["type"] == "tool_result"]
    assert len(results) == 1
    assert results[0]["tool_call_id"] == "c1"
    assert results[0]["error_snippet"] == "Interrupted."
    assert results[0]["is_error"] is True
    assert results[0]["event_id"] == "codex-result-c1"


def test_interrupt_leaves_already_completed_calls_alone(tmp_path: Path) -> None:
    """A call that already has a real result is not given a synthetic Interrupted one."""
    watcher, _ = _build_watcher(tmp_path)
    write_codex_rollout(
        tmp_path,
        [
            _tool_call_line("c1", "exec", '{"cmd":"ls"}', "2026-08-03T00:00:01Z"),
            {
                "timestamp": "2026-08-03T00:00:02Z",
                "type": "response_item",
                "payload": {"type": "function_call_output", "call_id": "c1", "output": "ok"},
            },
            _abort_line("t1", "2026-08-03T00:00:03Z"),
        ],
    )
    results = [e for e in watcher.get_all_events() if e["type"] == "tool_result"]
    assert [r["output_chars"] for r in results] == [len("ok")]


def test_identical_reserialisation_is_dropped(tmp_path: Path) -> None:
    """An exact re-serialisation (same id, same content) is a pure duplicate: not
    re-broadcast and not duplicated in the store."""
    watcher, broadcast = _build_watcher(tmp_path)
    rollout = write_codex_rollout(tmp_path, [_assistant_line("m1", "hello", "2026-08-03T00:00:01Z")])
    watcher._emit_cycle()
    before = len(broadcast)

    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_assistant_line("m1", "hello", "2026-08-03T00:00:01Z")) + "\n")
    watcher._emit_cycle()

    assert len(broadcast) == before
    assert len([e for e in watcher.get_all_events() if e["type"] == "assistant_message"]) == 1


# Readable thinking + on-demand payload detail


def test_reasoning_summary_marks_the_next_assistant_event_and_serves_its_text(tmp_path: Path) -> None:
    """A reasoning line with readable summaries stamps ``has_thinking`` on the assistant
    event that follows it, and the detail read serves the summary text; a reasoning line
    with only encrypted content stamps nothing."""
    write_codex_rollout(
        tmp_path,
        [
            {
                "timestamp": "2026-08-03T00:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": "planning the fix"}],
                    "content": [],
                },
            },
            _assistant_line("m1", "here is the fix", "2026-08-03T00:00:02Z"),
            {
                "timestamp": "2026-08-03T00:00:03Z",
                "type": "response_item",
                "payload": {"type": "reasoning", "summary": [], "content": [{"type": "encrypted", "data": "x"}]},
            },
            _assistant_line("m2", "and another thing", "2026-08-03T00:00:04Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    events = [e for e in watcher.get_all_events() if e["type"] == "assistant_message"]
    assert events[0].get("has_thinking") is True
    assert "has_thinking" not in events[1]

    detail = watcher.get_event_detail(events[0]["event_id"])
    assert detail is not None
    assert detail["thinking"] == "planning the fix"


def test_get_event_detail_serves_the_full_tool_payloads(tmp_path: Path) -> None:
    big_args = '{"cmd":"echo ' + "x" * 4000 + '"}'
    write_codex_rollout(
        tmp_path,
        [
            {
                "timestamp": "2026-08-03T00:00:01Z",
                "type": "response_item",
                "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": big_args},
            },
            {
                "timestamp": "2026-08-03T00:00:02Z",
                "type": "response_item",
                "payload": {"type": "function_call_output", "call_id": "c1", "output": "y" * 6000},
            },
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    events = watcher.get_all_events()
    call = next(e for e in events if e["type"] == "assistant_message")
    result = next(e for e in events if e["type"] == "tool_result")
    assert call["tool_calls"][0]["input_chars"] == len(big_args)
    assert result["output_chars"] == 6000

    call_detail = watcher.get_event_detail(call["event_id"])
    assert call_detail is not None
    assert call_detail["inputs_by_tool_call_id"]["c1"] == big_args
    result_detail = watcher.get_event_detail(result["event_id"])
    assert result_detail is not None
    assert result_detail["output"] == "y" * 6000


def test_get_event_image_reads_a_generated_image_back_from_the_rollout(tmp_path: Path) -> None:
    """The image stays in the rollout; the event names how many there are and the read decodes one."""
    write_codex_rollout(tmp_path, codex_image_generation_rollout_lines())
    watcher, _ = _build_watcher(tmp_path)
    result = next(e for e in watcher.get_all_events() if e["type"] == "tool_result")
    assert result["image_count"] == 1
    assert result["is_generated_image"] is True

    image = watcher.get_event_image(result["event_id"], 0)
    assert image is not None
    assert (image.media_type, image.data) == ("image/png", ONE_PIXEL_PNG)
    assert watcher.get_event_image(result["event_id"], 1) is None
    assert watcher.get_event_image("codex-result-unknown", 0) is None


def test_a_loader_reads_the_rollout_without_watching_or_touching_the_model_bar(tmp_path: Path) -> None:
    """An archived codex agent's segment reads through the loader: the same events as the watcher,
    each naming its agent, and no write to the model-bar state file even when the rollout names
    the model the turns ran on (an archived agent has no bar to update)."""
    write_codex_rollout(
        tmp_path,
        [
            {"timestamp": "2026-08-03T00:00:00Z", "type": "turn_context", "payload": {"model": "gpt-5.2-codex"}},
            _user_line("first", "2026-08-03T00:00:01Z"),
            _user_line("second", "2026-08-03T00:00:02Z"),
        ],
    )
    agent_info = AgentInfo(
        id="agent-archived",
        name="archived",
        state="STOPPED",
        agent_state_dir=tmp_path,
        claude_config_dir=tmp_path / "unused",
        harness=HarnessType.CODEX,
    )
    loader = CodexTranscriptLoader.build_loader(agent_info)

    events = loader.get_all_events()
    assert [event["content"] for event in events] == ["first", "second"]
    assert {event["agent_id"] for event in events} == {"agent-archived"}
    assert not model_state_path(tmp_path, CODEX_STATE_RELATIVE_PATH).exists()
    # The watcher over the same rollout reads the same events, and it is the one that writes the bar.
    watcher, _broadcast = _build_watcher(tmp_path)
    assert [event["event_id"] for event in watcher.get_all_events()] == [event["event_id"] for event in events]
    assert model_state_path(tmp_path, CODEX_STATE_RELATIVE_PATH).exists()


def _streamed_sources(streamed: StreamedReply | None) -> ReplyDraftSources:
    return ReplyDraftSources(capture_pane=lambda: None, read_streamed_reply=lambda: streamed)


def test_reply_draft_is_the_message_codex_streams_after_the_last_event(tmp_path: Path) -> None:
    write_codex_rollout(tmp_path, [_user_line("tell me about tides", "2026-08-03T00:00:01Z")])
    watcher, _ = _build_watcher(tmp_path)
    last_event_id = watcher.get_all_events()[-1]["event_id"]

    draft = watcher.read_reply_draft(_streamed_sources(StreamedReply(message_id="msg-1", text="Tides rise ")))

    assert draft == ReplyDraft(after_event_id=last_event_id, text="Tides rise")


def test_reply_draft_is_dropped_once_the_rollout_records_the_streamed_message(tmp_path: Path) -> None:
    write_codex_rollout(
        tmp_path,
        [
            _user_line("tell me about tides", "2026-08-03T00:00:01Z"),
            _assistant_line("msg-1", "Tides rise twice a day.", "2026-08-03T00:00:02Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()

    draft = watcher.read_reply_draft(
        _streamed_sources(StreamedReply(message_id="msg-1", text="Tides rise twice a day."))
    )

    assert draft is not None and draft.text == "" and draft.after_event_id == "codex-msg-1"


def test_reply_draft_is_empty_without_a_live_stream(tmp_path: Path) -> None:
    write_codex_rollout(tmp_path, [_user_line("tell me about tides", "2026-08-03T00:00:01Z")])
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()

    draft = watcher.read_reply_draft(_streamed_sources(None))

    assert draft is not None and draft.text == ""


def _token_count_line(used_tokens: int, used_pct: float, timestamp: str) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"last_token_usage": {"total_tokens": used_tokens}, "model_context_window": 200000},
            "rate_limits": {"primary": {"used_percent": used_pct, "window_minutes": 10080, "resets_at": 1799898886}},
        },
    }


def test_token_count_is_written_as_the_usage_state_file(tmp_path: Path) -> None:
    """Codex has no status line, so the watcher writes the usage meter's file from the rollout."""
    write_codex_rollout(
        tmp_path,
        [
            _assistant_line("m-done", "done", "2026-08-03T00:00:02Z"),
            _token_count_line(50000, 80.0, "2026-08-03T00:00:03Z"),
        ],
    )
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()

    usage_path = model_state_path(tmp_path, CODEX_STATE_RELATIVE_PATH).with_name(USAGE_STATE_NAME)
    usage = read_usage_state(usage_path)
    assert usage is not None
    assert usage.context_used_pct == 25.0
    assert usage.session_cost_usd is None
    assert [(limit.key, limit.used_pct) for limit in usage.limits] == [("seven_day", 80.0)]


def test_unchanged_usage_does_not_rewrite_the_file(tmp_path: Path) -> None:
    """Re-reading a rollout whose figures are already in the file leaves the file alone."""
    write_codex_rollout(tmp_path, [_token_count_line(50000, 80.0, "2026-08-03T00:00:03Z")])
    usage_path = model_state_path(tmp_path, CODEX_STATE_RELATIVE_PATH).with_name(USAGE_STATE_NAME)
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()
    os.utime(usage_path, (1000.0, 1000.0))
    fresh_watcher, _ = _build_watcher(tmp_path)
    fresh_watcher.get_all_events()
    assert usage_path.stat().st_mtime == 1000.0


def test_a_rollout_re_read_after_a_restart_keeps_the_time_codex_made_its_report(tmp_path: Path) -> None:
    """The usage file is written now, but carries the report's own time, which orders the account's limits."""
    write_codex_rollout(
        tmp_path,
        [
            _token_count_line(20000, 30.0, "2026-08-03T00:00:03Z"),
            _token_count_line(50000, 40.0, "2026-08-03T00:00:09Z"),
        ],
    )
    usage_path = model_state_path(tmp_path, CODEX_STATE_RELATIVE_PATH).with_name(USAGE_STATE_NAME)
    # Chat-app start: a fresh watcher reads the whole old rollout and writes the file from its last report.
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()
    usage = read_usage_state(usage_path)
    assert usage is not None
    assert [(limit.key, limit.used_pct) for limit in usage.limits] == [("seven_day", 40.0)]
    assert usage.observed_at == 1785715209.0
    assert usage.observed_at is not None and usage_path.stat().st_mtime > usage.observed_at


def test_a_loader_does_not_write_the_usage_state_file(tmp_path: Path) -> None:
    """An archived codex agent has no usage meter, so reading its rollout writes no usage file."""
    write_codex_rollout(tmp_path, [_token_count_line(50000, 80.0, "2026-08-03T00:00:03Z")])
    agent_info = AgentInfo(
        id="agent-archived",
        name="archived",
        state="STOPPED",
        agent_state_dir=tmp_path,
        claude_config_dir=tmp_path / "unused",
        harness=HarnessType.CODEX,
    )
    CodexTranscriptLoader.build_loader(agent_info).get_all_events()
    assert not get_usage_state_path(HarnessType.CODEX, tmp_path).exists()


def test_new_figures_rewrite_the_usage_state_file(tmp_path: Path) -> None:
    """A later report with other figures replaces the file, at the path the usage meter reads."""
    rollout = write_codex_rollout(tmp_path, [_token_count_line(50000, 80.0, "2026-08-03T00:00:03Z")])
    watcher, _ = _build_watcher(tmp_path)
    watcher.get_all_events()
    with rollout.open("a") as handle:
        handle.write(json.dumps(_token_count_line(100000, 85.0, "2026-08-03T00:00:09Z")) + "\n")
    fresh_watcher, _ = _build_watcher(tmp_path)
    fresh_watcher.get_all_events()
    usage = read_usage_state(get_usage_state_path(HarnessType.CODEX, tmp_path))
    assert usage is not None
    assert usage.context_used_pct == 50.0
    assert [(limit.key, limit.used_pct) for limit in usage.limits] == [("seven_day", 85.0)]


# A reply's usage, from the token_count codex writes after the call


def _call_report_line(input_tokens: int, cached: int, output_tokens: int, timestamp: str) -> dict[str, Any]:
    last = {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "cache_write_input_tokens": 0,
        "output_tokens": output_tokens,
        "reasoning_output_tokens": 0,
        "total_tokens": input_tokens + output_tokens,
    }
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {"last_token_usage": last, "total_token_usage": last, "model_context_window": 258400},
            "rate_limits": None,
        },
    }


def test_a_token_count_read_later_puts_the_usage_on_the_reply_and_rebroadcasts_it(tmp_path: Path) -> None:
    """The reply is already out when its call's report is read: the stored copy gains the usage and goes out again."""
    watcher, broadcast = _build_watcher(tmp_path)
    rollout = write_codex_rollout(
        tmp_path,
        [
            _turn_context_line("gpt-6-luna", "high", "2026-08-03T00:00:00Z"),
            _assistant_line("m1", "hi", "2026-08-03T00:00:01Z"),
        ],
    )
    watcher._emit_cycle()
    assert [e["usage"] for e in broadcast if e["type"] == "assistant_message"] == [None]

    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_call_report_line(29354, 29000, 13, "2026-08-03T00:00:02Z")) + "\n")
    watcher._emit_cycle()

    expected = {"input_tokens": 354, "cache_write_tokens": 0, "cache_read_tokens": 29000, "output_tokens": 13}
    replies = [e for e in broadcast if e["type"] == "assistant_message"]
    assert [(e["event_id"], e["model"], e["usage"]) for e in replies] == [
        ("codex-m1", "gpt-6-luna", None),
        ("codex-m1", "gpt-6-luna", expected),
    ]
    assert [e["usage"] for e in watcher.get_all_events() if e["type"] == "assistant_message"] == [expected]


def test_a_reserialised_reply_keeps_its_usage(tmp_path: Path) -> None:
    """Codex writes a reply again on resume, with no usage on it: the counted copy's usage stays."""
    watcher, broadcast = _build_watcher(tmp_path)
    rollout = write_codex_rollout(
        tmp_path,
        [_assistant_line("m1", "hi", "2026-08-03T00:00:01Z"), _call_report_line(100, 0, 5, "2026-08-03T00:00:02Z")],
    )
    watcher._emit_cycle()
    before = len(broadcast)
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_assistant_line("m1", "hi", "2026-08-03T00:00:01Z")) + "\n")
    watcher._emit_cycle()

    assert len(broadcast) == before
    assert [e["usage"] for e in watcher.get_all_events() if e["type"] == "assistant_message"] == [
        {"input_tokens": 100, "cache_write_tokens": 0, "cache_read_tokens": 0, "output_tokens": 5}
    ]


def test_a_loader_reads_a_real_rollouts_replies_with_their_tokens(tmp_path: Path) -> None:
    lines = [json.loads(line) for line in (_TESTDATA / "rollout_reply_usage_free_plan.jsonl").read_text().splitlines()]
    write_codex_rollout(tmp_path, lines)
    agent_info = AgentInfo(
        id="agent-test",
        name="test",
        state="STOPPED",
        agent_state_dir=tmp_path,
        claude_config_dir=tmp_path / "unused",
        harness=HarnessType.CODEX,
    )
    loader = CodexTranscriptLoader.build_loader(agent_info)
    replies = [e for e in loader.get_all_events() if e["type"] == "assistant_message"]
    assert [(e["model"], e["usage"]) for e in replies] == [
        ("gpt-6-luna", {"input_tokens": 25797, "cache_write_tokens": 0, "cache_read_tokens": 0, "output_tokens": 12}),
        ("gpt-6-luna", {"input_tokens": 24, "cache_write_tokens": 0, "cache_read_tokens": 25794, "output_tokens": 13}),
    ]
