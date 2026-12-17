"""Tests for :mod:`pi_coding.session_parser` -- mapping pi's native session records to
the web-UI event schema. Focused on the load-bearing invariants: stable event ids from
pi's own record id, thinking blocks dropped, the tool-call / result correlation, and the
tk input-truncation exemption.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.pi_coding.session_parser import parse_record
from imbue.chat.harnesses.pi_coding.session_parser import parse_record_detail
from imbue.chat.harnesses.pi_coding.session_parser import parse_record_in_chain

_TESTDATA = Path(__file__).parent / "testdata"


def _message_record(record_id: str, message: dict[str, Any], timestamp: str = "2026-08-07T11:50:00.000Z") -> dict:
    return {"type": "message", "id": record_id, "parentId": None, "timestamp": timestamp, "message": message}


def test_user_record_becomes_user_message() -> None:
    events = parse_record(_message_record("abc123", {"role": "user", "content": [{"type": "text", "text": "hey"}]}))
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "user_message"
    assert event["event_id"] == "pi-abc123"
    assert event["content"] == "hey"


def test_assistant_record_drops_thinking_and_splits_text_from_tool_calls() -> None:
    message = {
        "role": "assistant",
        "model": "claude-opus-4-8",
        "content": [
            {"type": "thinking", "thinking": "secret reasoning", "thinkingSignature": "sig"},
            {"type": "text", "text": "Doing it."},
            {"type": "toolCall", "id": "toolu_1", "name": "bash", "arguments": {"command": "ls"}},
        ],
        "stopReason": "toolUse",
        "usage": {"input": 5, "output": 7},
    }
    prose, work = parse_record(_message_record("asst1", message))
    assert (prose["type"], work["type"]) == ("assistant_message", "assistant_message")
    assert (prose["event_id"], work["event_id"]) == ("pi-asst1", "pi-asst1-tools")
    # Thinking is never rendered: its text must not leak into the assistant text.
    assert prose["text"] == "Doing it."
    assert prose["tool_calls"] == []
    assert prose["has_thinking"] is True
    assert (prose["stop_reason"], prose["usage"]) == (None, None)
    assert work["text"] == ""
    assert "has_thinking" not in work
    assert work["stop_reason"] == "toolUse"
    assert work["usage"]["output_tokens"] == 7
    assert len(work["tool_calls"]) == 1
    call = work["tool_calls"][0]
    assert call["tool_call_id"] == "toolu_1"
    assert call["tool_name"] == "bash"
    assert call["header_label"] == "Tool: Bash"
    assert call["caption_label"] == "Running ls"


def test_detail_of_a_split_message_follows_its_events() -> None:
    message = {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "why"},
            {"type": "text", "text": "Checking."},
            {"type": "toolCall", "id": "toolu_1", "name": "bash", "arguments": {"command": "ls"}},
        ],
    }
    detail = parse_record_detail(_message_record("asst1", message))
    assert detail["pi-asst1"] == {"inputs_by_tool_call_id": {}, "output": None, "thinking": "why"}
    assert set(detail["pi-asst1-tools"]["inputs_by_tool_call_id"]) == {"toolu_1"}
    assert detail["pi-asst1-tools"]["thinking"] is None


def test_parallel_tool_calls_all_captured() -> None:
    message = {
        "role": "assistant",
        "content": [
            {"type": "toolCall", "id": "t1", "name": "bash", "arguments": {"command": "echo a"}},
            {"type": "toolCall", "id": "t2", "name": "read", "arguments": {"path": "/x/y.py"}},
        ],
    }
    call_ids = [c["tool_call_id"] for c in parse_record(_message_record("m", message))[0]["tool_calls"]]
    assert call_ids == ["t1", "t2"]


def test_tool_result_correlates_by_toolcall_id() -> None:
    message = {
        "role": "toolResult",
        "toolCallId": "toolu_1",
        "toolName": "bash",
        "content": [{"type": "text", "text": "output here"}],
        "isError": False,
    }
    event = parse_record(_message_record("res1", message))[0]
    assert event["type"] == "tool_result"
    assert event["tool_call_id"] == "toolu_1"
    assert event["tool_name"] == "bash"
    assert event["output_chars"] == len("output here")
    assert "output" not in event
    assert event["is_error"] is False


def test_tool_result_error_flag() -> None:
    message = {"role": "toolResult", "toolCallId": "t", "toolName": "bash", "content": "boom", "isError": True}
    assert parse_record(_message_record("r", message))[0]["is_error"] is True


def test_meta_records_are_skipped() -> None:
    assert parse_record({"type": "session", "id": "s", "timestamp": "t", "cwd": "/x"}) == []
    assert parse_record({"type": "model_change", "id": "m", "provider": "anthropic", "modelId": "x"}) == []
    assert parse_record({"type": "thinking_level_change", "id": "t", "thinkingLevel": "medium"}) == []


def test_record_without_id_is_skipped() -> None:
    assert parse_record({"type": "message", "timestamp": "t", "message": {"role": "user", "content": "x"}}) == []


def test_tk_lifecycle_command_is_stamped_resident() -> None:
    long_summary = "x" * 400
    command = f'tk close wor-step-abcd "{long_summary}"'
    message = {
        "role": "assistant",
        "content": [{"type": "toolCall", "id": "t", "name": "bash", "arguments": {"command": command}}],
    }
    tool_call = parse_record(_message_record("m", message))[0]["tool_calls"][0]
    # The whole command (summary included) is resident, so the step view reads it
    # without fetching the input.
    assert tool_call["tk_command"] == command


def test_a_call_writing_a_memory_carries_its_file_name() -> None:
    arguments = {"path": "data/memories/tea.md", "content": "Likes tea"}
    message = {
        "role": "assistant",
        "content": [{"type": "toolCall", "id": "t", "name": "write", "arguments": arguments}],
    }
    tool_call = parse_record(_message_record("m", message))[0]["tool_calls"][0]
    assert tool_call["memory_files"] == ["tea.md"]


def test_reading_a_memory_does_not_name_it() -> None:
    content = [
        {"type": "toolCall", "id": "t1", "name": "read", "arguments": {"path": "data/memories/tea.md"}},
        {
            "type": "toolCall",
            "id": "t2",
            "name": "grep",
            "arguments": {"pattern": "tea", "path": "data/memories/tea.md"},
        },
        {"type": "toolCall", "id": "t3", "name": "find", "arguments": {"path": "data/memories/tea.md"}},
        {"type": "toolCall", "id": "t4", "name": "ls", "arguments": {"path": "data/memories/tea.md"}},
    ]
    tool_calls = parse_record(_message_record("m", {"role": "assistant", "content": content}))[0]["tool_calls"]
    assert [("memory_files" in call) for call in tool_calls] == [False, False, False, False]


def test_tool_input_stays_off_the_event() -> None:
    command = "echo " + "a" * 400
    message = {
        "role": "assistant",
        "content": [{"type": "toolCall", "id": "t", "name": "bash", "arguments": {"command": command}}],
    }
    tool_call = parse_record(_message_record("m", message))[0]["tool_calls"][0]
    # Payload-free wire: no input on the event, just its size (so the frontend knows an
    # expand has something to fetch) -- the full input comes from parse_record_detail.
    assert "input_preview" not in tool_call
    assert "tk_command" not in tool_call
    assert tool_call["input_chars"] > 400


def test_detail_reconstructs_full_input_output_and_thinking() -> None:
    assistant = {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "pondering"},
            {"type": "toolCall", "id": "t1", "name": "bash", "arguments": {"command": "echo " + "a" * 400}},
        ],
    }
    assistant_event = parse_record(_message_record("m1", assistant))[0]
    assert assistant_event["has_thinking"] is True
    detail = parse_record_detail(_message_record("m1", assistant))[assistant_event["event_id"]]
    assert "a" * 400 in detail["inputs_by_tool_call_id"]["t1"]
    assert detail["thinking"] == "pondering"

    result = {"role": "toolResult", "toolCallId": "t1", "toolName": "bash", "content": "big " * 999, "isError": False}
    result_event = parse_record(_message_record("m2", result))[0]
    detail = parse_record_detail(_message_record("m2", result))[result_event["event_id"]]
    assert detail["output"] == "big " * 999


def test_parses_captured_live_session_with_tools() -> None:
    records = [json.loads(line) for line in (_TESTDATA / "session_with_tools.jsonl").read_text().splitlines() if line]
    events = [event for record in records for event in parse_record(record)]
    kinds = {event["type"] for event in events}
    assert kinds == {"user_message", "assistant_message", "tool_result"}
    # Every tool_result's call id is produced by some assistant tool_call (correlation holds).
    call_ids = {c["tool_call_id"] for e in events if e["type"] == "assistant_message" for c in e["tool_calls"]}
    result_ids = {e["tool_call_id"] for e in events if e["type"] == "tool_result"}
    assert result_ids <= call_ids


_ANTHROPIC_401 = '401 {"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}'
_ANTHROPIC_529 = '529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'


def test_failed_turn_shows_its_error_instead_of_a_blank_bubble() -> None:
    """pi puts nothing in `content` when a turn fails and everything in `errorMessage`.

    Reading text from `content` alone emitted `text: ""`, so the transcript painted an empty
    bubble -- an agent stuck on a rejected key looked like one that had simply stopped.
    """
    message = {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": _ANTHROPIC_401}
    event = parse_record(_message_record("m", message))[0]
    assert event["text"] == _ANTHROPIC_401
    assert event["is_auth_error"] is True
    # Auth and API are exclusive: two subtexts would offer two contradictory next steps.
    assert event["is_api_error"] is False


def test_failed_turn_classifies_a_provider_fault() -> None:
    message = {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": _ANTHROPIC_529}
    event = parse_record(_message_record("m", message))[0]
    assert event["is_api_error"] is True
    assert event["api_error_kind"] == "overloaded"
    assert event["is_provider_fault"] is True
    assert event["is_auth_error"] is False


def test_a_spent_chatgpt_plan_is_a_usage_limit() -> None:
    """The message pi 0.87.1 composes for the ChatGPT backend's `usage_limit_reached`, which it
    throws in place of the provider's body."""
    text = "You have hit your ChatGPT usage limit (plus plan). Try again in ~42 min."
    message = {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": text}
    event = parse_record(_message_record("m", message))[0]
    assert (event["is_api_error"], event["api_error_kind"], event["is_auth_error"]) == (True, "usage_limit", False)
    assert event["is_provider_fault"] is False


def test_anthropic_refusing_a_conversation_too_long_for_the_model_is_its_own_kind() -> None:
    """Anthropic sends it as an ordinary 400 `invalid_request_error`, which retrying cannot get past, so pi reads its
    wording rather than leaving it to the status."""
    text = (
        '400 {"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 210000 tokens"}}'
    )
    message = {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": text}
    event = parse_record(_message_record("m", message))[0]
    assert (event["is_api_error"], event["api_error_kind"], event["is_auth_error"]) == (
        True,
        "context_too_long",
        False,
    )
    assert event["is_provider_fault"] is False
    assert event["api_error_message"] == "prompt is too long: 210000 tokens"


def test_a_reply_that_merely_quotes_an_error_is_not_one() -> None:
    """The gate is `stopReason`, not the presence of `errorMessage`.

    Asking the agent about a 401 gets a reply whose text contains one; styling that as a
    failure would put a sign-in button under an ordinary answer.
    """
    message = {
        "role": "assistant",
        "content": [{"type": "text", "text": f"You are seeing {_ANTHROPIC_401} because the key expired."}],
        "stopReason": "end_turn",
        "errorMessage": _ANTHROPIC_401,
    }
    event = parse_record(_message_record("m", message))[0]
    assert event["is_auth_error"] is False
    assert event["is_api_error"] is False
    assert "You are seeing" in event["text"]


def test_compaction_record_becomes_status_event_with_summary() -> None:
    record = {
        "type": "compaction",
        "id": "7fbf1163",
        "parentId": "856337c7",
        "timestamp": "2026-09-21T22:31:30.122Z",
        "summary": "## Goal\n- Write a small poem\n\n## Progress\n- Done",
        "firstKeptEntryId": "047bc953",
        "tokensBefore": 60654,
    }
    events = parse_record(record)
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "user_message"
    assert event["role"] == "system"
    assert event["event_id"] == "pi-7fbf1163"
    assert event["message_uuid"] == "pi-7fbf1163"
    assert event["content"] == "Context was compacted"
    assert event["display"] == DisplayKind.STATUS
    assert event["non_turn_tail"] is True
    assert event["timestamp"] == "2026-09-21T22:31:30.122Z"
    assert event["display_body"] == "## Goal\n- Write a small poem\n\n## Progress\n- Done"


def test_compaction_record_without_summary_or_blank_summary() -> None:
    record_no_summary = {
        "type": "compaction",
        "id": "c1",
        "timestamp": "2026-09-21T22:31:30.122Z",
    }
    events = parse_record(record_no_summary)
    assert len(events) == 1
    assert "display_body" not in events[0]
    assert events[0]["content"] == "Context was compacted"
    assert events[0]["display"] == DisplayKind.STATUS

    record_blank_summary = {
        "type": "compaction",
        "id": "c2",
        "timestamp": "2026-09-21T22:31:30.122Z",
        "summary": "   \n  ",
    }
    events2 = parse_record(record_blank_summary)
    assert len(events2) == 1
    assert "display_body" not in events2[0]


def test_compaction_record_without_valid_id_is_skipped() -> None:
    assert parse_record({"type": "compaction", "timestamp": "t", "summary": "hi"}) == []
    assert parse_record({"type": "compaction", "id": "", "timestamp": "t", "summary": "hi"}) == []


def _user_bubbles_in_chain(fixture: str) -> list[dict[str, Any]]:
    record_links: dict[str, tuple[str | None, str | None]] = {}
    events: list[dict[str, Any]] = []
    for line in (_TESTDATA / fixture).read_text().splitlines():
        events.extend(parse_record_in_chain(json.loads(line), record_links))
    return [event for event in events if event["type"] == "user_message"]


def test_a_real_steer_is_stamped_delivered_mid_turn() -> None:
    """pi 0.87.1 (scripted model): a steer sent while a tool ran lands right after its result."""
    opener, steer = _user_bubbles_in_chain("session_steer_M.jsonl")
    assert "delivered_mid_turn" not in opener
    assert steer["content"] == "which app folder in this workspace is the biggest on disk?"
    assert steer["delivered_mid_turn"] is True


def test_after_an_abort_the_parked_steer_is_stamped_and_the_resubmit_is_not() -> None:
    """A steer, then abort, then the same text sent again (a shoulder tap's flush): pi wrote the
    parked steer after the aborted tool's result, then the resubmit after the aborted reply."""
    opener, parked, resubmit = _user_bubbles_in_chain("session_steer_S.jsonl")
    assert "delivered_mid_turn" not in opener
    assert parked["delivered_mid_turn"] is True
    assert "delivered_mid_turn" not in resubmit


def test_a_message_sent_after_stop_is_not_stamped() -> None:
    bubbles = _user_bubbles_in_chain("session_steer_X.jsonl")
    assert [bubble["content"] for bubble in bubbles][1] == "keep going"
    assert not any("delivered_mid_turn" in bubble for bubble in bubbles)


def test_records_outside_the_conversation_are_skipped_when_placing_a_user_record() -> None:
    record_links: dict[str, tuple[str | None, str | None]] = {}
    records = [
        {**_message_record("r1", {"role": "toolResult", "toolCallId": "c", "content": []}), "parentId": None},
        {"type": "model_change", "id": "m1", "parentId": "r1", "provider": "p", "modelId": "x"},
        {**_message_record("s1", {"role": "system", "content": ""}), "parentId": "m1"},
        {**_message_record("u1", {"role": "user", "content": "hi"}), "parentId": "s1"},
        {**_message_record("u2", {"role": "user", "content": "orphan"}), "parentId": "missing"},
    ]
    events = [event for record in records for event in parse_record_in_chain(record, record_links)]
    bubbles = [event for event in events if event["type"] == "user_message"]
    assert [(event["content"], event.get("delivered_mid_turn")) for event in bubbles] == [
        ("hi", True),
        ("orphan", None),
    ]
