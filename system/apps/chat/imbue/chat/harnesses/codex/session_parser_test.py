"""Tests for :mod:`codex_session_parser` -- mapping raw codex rollout lines to the
web-UI event schema. Focused on the load-bearing invariants: stable, position-
independent event ids (so codex's re-serialised / re-read duplicates dedup), the
user-bubble / turn-abort sourcing, and the self-contained web-search expansion.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import pytest

from imbue.chat.harnesses.codex.session_parser import ImageGenerationCalls
from imbue.chat.harnesses.codex.session_parser import REPLY_USAGE_MARKER_TYPE
from imbue.chat.harnesses.codex.session_parser import THINKING_SOURCE_MARKER_TYPE
from imbue.chat.harnesses.codex.session_parser import USAGE_STATE_KEY
from imbue.chat.harnesses.codex.session_parser import _labelled_tool_call
from imbue.chat.harnesses.codex.session_parser import codex_user_turn_event_id
from imbue.chat.harnesses.codex.session_parser import parse_line_detail
from imbue.chat.harnesses.codex.session_parser import parse_line_image
from imbue.chat.harnesses.codex.session_parser import parse_lines
from imbue.chat.harnesses.codex.session_parser import parse_reasoning_detail
from imbue.chat.harnesses.codex.session_parser import reply_usage_of_token_count
from imbue.chat.harnesses.codex.session_parser import usage_state_of_token_count
from imbue.chat.harnesses.codex.tool_labels import CODE_MODE_TOOL_NAME
from imbue.chat.harnesses.codex.tool_labels import WAIT_TOOL_NAME
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.testing import ONE_PIXEL_PNG
from imbue.chat.testing import ONE_PIXEL_PNG_DATA_URL


def _user_line(text: str, timestamp: str = "2026-07-19T10:00:00.123Z") -> dict:
    return {"timestamp": timestamp, "type": "event_msg", "payload": {"type": "user_message", "message": text}}


def _item_user_line(text: str, timestamp: str = "2026-07-19T10:00:00.123Z") -> dict:
    """A new-schema user turn: ``event_msg`` / ``item_completed`` with a ``UserMessage``
    item. Shape taken from a real codex rollout after the item-model upgrade."""
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {"type": "UserMessage", "id": "u1", "content": [{"type": "text", "text": text}]},
        },
    }


def _item_line(item_type: str) -> dict:
    """A non-user item_completed line (a display duplicate of a response_item)."""
    return {
        "timestamp": "2026-07-19T10:00:00.123Z",
        "type": "event_msg",
        "payload": {"type": "item_completed", "item": {"type": item_type, "content": [{"type": "Text", "text": "x"}]}},
    }


def _code_mode_result_line(output: str | list[dict[str, str]]) -> dict[str, Any]:
    """A code-mode script's result line for call ``c1``."""
    return {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": output},
    }


def test_user_bubble_id_is_stable_across_rereads() -> None:
    """The same user message re-read (e.g. a rollout compressed then re-materialised,
    repointing the marker and forcing a re-read from byte 0) must yield the SAME event id so
    the watcher dedups it -- not a duplicate bubble. This is why the id is content-derived,
    never derived from the line's physical position."""
    line = _user_line("hello codex")
    first = parse_lines(line, {})
    reread = parse_lines(line, {})
    assert first == reread
    assert first[0]["event_id"] == reread[0]["event_id"]
    assert first[0]["type"] == "user_message"
    assert first[0]["content"] == "hello codex"


def test_user_bubble_id_differs_for_distinct_sends() -> None:
    """Distinct sends (different text, or same text at a different time) must NOT
    collide, or a genuine repeat would be swallowed as a duplicate."""
    a = parse_lines(_user_line("yes"), {})[0]["event_id"]
    b = parse_lines(_user_line("no"), {})[0]["event_id"]
    c = parse_lines(_user_line("yes", timestamp="2026-07-19T10:00:05.000Z"), {})[0]["event_id"]
    # different text
    assert a != b
    # same text, different timestamp
    assert a != c


def test_empty_user_message_is_skipped() -> None:
    assert parse_lines(_user_line(""), {}) == []


def test_new_schema_item_completed_user_message_renders() -> None:
    """After the codex item-model upgrade the human turn arrives as
    ``item_completed`` / ``UserMessage``; it must render as the same user bubble the
    old ``user_message`` form produced."""
    events = parse_lines(_item_user_line("how we doin'"), {})
    assert len(events) == 1
    assert events[0]["type"] == "user_message"
    assert events[0]["content"] == "how we doin'"


def test_old_and_new_user_forms_share_one_event_id() -> None:
    """Both user-turn shapes derive the same content-based id, so a rollout that
    somehow carried both dedups to a single bubble rather than showing it twice."""
    old = parse_lines(_user_line("how we doin'"), {})[0]["event_id"]
    new = parse_lines(_item_user_line("how we doin'"), {})[0]["event_id"]
    assert old == new


@pytest.mark.parametrize("item_format", [False, True], ids=["codex-0.147", "codex-0.154"])
def test_saved_user_message_keeps_the_live_commit_identity(item_format: bool) -> None:
    """Shapes verified by submitting the same tagged message to both stock binaries.

    The app-server uses clientId on both versions; both rollout formats use client_id.
    Identical text sent twice must remain two messages, while each live/file pair dedups.
    """
    ids = []
    for client_id in ["first-send", "second-send"]:
        line = _item_user_line("same text") if item_format else _user_line("same text")
        target = line["payload"]["item"] if item_format else line["payload"]
        target["client_id"] = client_id
        event = parse_lines(line, {})[0]
        assert event["content"] == "same text"
        assert event["event_id"] == codex_user_turn_event_id(client_id, None, "same text")
        assert parse_lines(line, {})[0] == event
        ids.append(event["event_id"])
    assert len(set(ids)) == 2


def test_empty_item_user_message_is_skipped() -> None:
    assert parse_lines(_item_user_line(""), {}) == []


def test_non_user_item_completed_is_dropped() -> None:
    """Agent/command/reasoning items are display duplicates of response_item lines we
    already parse, so they must not double-render."""
    assert parse_lines(_item_line("AgentMessage"), {}) == []
    assert parse_lines(_item_line("CommandExecution"), {}) == []
    assert parse_lines(_item_line("Reasoning"), {}) == []


def test_turn_aborted_emits_marker() -> None:
    """A user interrupt is surfaced as a lightweight turn_aborted marker (used to
    clear a stuck 'Running' dot), not dropped."""
    line = {"timestamp": "2026-07-19T10:00:01Z", "type": "event_msg", "payload": {"type": "turn_aborted"}}
    events = parse_lines(line, {})
    assert len(events) == 1
    assert events[0]["type"] == "special"
    assert events[0]["kind"] == "turn_aborted"


def test_task_markers_become_turn_lifecycle_events() -> None:
    """task_started/task_complete are surfaced as turn_started/turn_completed markers
    (the codex activity latch), not dropped."""
    started = parse_lines(
        {"timestamp": "2026-07-19T10:00:00Z", "type": "event_msg", "payload": {"type": "task_started"}}, {}
    )
    assert len(started) == 1
    assert started[0]["type"] == "special"
    assert started[0]["kind"] == "turn_started"
    completed = parse_lines(
        {"timestamp": "2026-07-19T10:00:02Z", "type": "event_msg", "payload": {"type": "task_complete"}}, {}
    )
    assert len(completed) == 1
    assert completed[0]["type"] == "special"
    assert completed[0]["kind"] == "turn_completed"


def test_assistant_message_id_dedups_reserialised_copies() -> None:
    """Codex re-serialises history; each copy keeps the message id, so the event id
    keys on it (stable across the physical line it is re-read at)."""
    line = {
        "timestamp": "2026-07-19T10:00:02Z",
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "id": "msg_abc",
            "content": [{"type": "output_text", "text": "hi"}],
        },
    }
    first = parse_lines(line, {})
    reread = parse_lines(line, {})
    assert first[0]["event_id"] == reread[0]["event_id"] == "codex-msg_abc"
    assert first[0]["text"] == "hi"


def test_an_assistant_text_block_that_is_not_a_string_is_left_out() -> None:
    line = {
        "timestamp": "2026-07-19T10:00:02Z",
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "id": "msg_abc",
            "content": [{"type": "output_text", "text": {"a": 1}}, {"type": "output_text", "text": "hi"}],
        },
    }
    assert [event["text"] for event in parse_lines(line, {})] == ["hi"]


def test_response_item_user_role_is_dropped() -> None:
    """The model-facing role=user item carries injected AGENTS.md / environment
    context; user bubbles come from event_msg, so this is skipped."""
    line = {
        "timestamp": "2026-07-19T10:00:03Z",
        "type": "response_item",
        "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "prompt+injected"}]},
    }
    assert parse_lines(line, {}) == []


def test_function_call_and_output_link_by_call_id() -> None:
    """A function_call registers its name; the later output recovers it by call_id."""
    name_map: dict[str, str] = {}
    call_line = {
        "timestamp": "2026-07-19T10:00:05Z",
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": '{"cmd":"ls"}'},
    }
    out_line = {
        "timestamp": "2026-07-19T10:00:06Z",
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": "c1", "output": "file.txt"},
    }
    call = parse_lines(call_line, name_map)[0]
    out = parse_lines(out_line, name_map)[0]
    assert call["tool_calls"][0]["tool_call_id"] == "c1"
    assert out["tool_call_id"] == "c1"
    # recovered from the cross-line map
    assert out["tool_name"] == "shell"


def test_turn_markers_key_on_turn_id() -> None:
    """Turn-lifecycle marker ids derive from codex's stable turn_id, not the line index,
    so they survive a rollout re-materialisation (started/complete share the turn_id, kept
    distinct by the payload-type suffix)."""
    started = {"timestamp": "t", "type": "event_msg", "payload": {"type": "task_started", "turn_id": "tid1"}}
    complete = {"timestamp": "t", "type": "event_msg", "payload": {"type": "task_complete", "turn_id": "tid1"}}
    aborted = {"timestamp": "t", "type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": "tid1"}}
    assert parse_lines(started, {})[0]["event_id"] == "codex-turn-tid1-task_started"
    assert parse_lines(complete, {})[0]["event_id"] == "codex-turn-tid1-task_complete"
    assert parse_lines(aborted, {})[0]["event_id"] == "codex-turn-tid1-turn_aborted"


def test_turn_markers_expose_turn_id_field() -> None:
    """The turn_id rides in the event_id, but is also surfaced as an explicit field on the
    three turn-lifecycle markers so the atomic shoulder-tap can ABA-gate on the live turn."""
    started = {"timestamp": "t", "type": "event_msg", "payload": {"type": "task_started", "turn_id": "tid1"}}
    complete = {"timestamp": "t", "type": "event_msg", "payload": {"type": "task_complete", "turn_id": "tid1"}}
    aborted = {"timestamp": "t", "type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": "tid1"}}
    assert parse_lines(started, {})[0]["turn_id"] == "tid1"
    assert parse_lines(complete, {})[0]["turn_id"] == "tid1"
    assert parse_lines(aborted, {})[0]["turn_id"] == "tid1"


def test_marker_without_turn_id_falls_back_to_a_content_derived_id() -> None:
    """A marker codex gave no ``turn_id`` gets an id from its own content, so a re-read of the
    same line dedups and two codex agents of one chat can never mint one id from one line
    number; a marker at another time is another event."""
    started = {"timestamp": "t", "type": "event_msg", "payload": {"type": "task_started"}}
    event = parse_lines(started, {})[0]
    assert event["event_id"].startswith("codex-task_started-t-")
    assert parse_lines(started, {})[0]["event_id"] == event["event_id"]
    later = {"timestamp": "t2", "type": "event_msg", "payload": {"type": "task_started"}}
    assert parse_lines(later, {})[0]["event_id"] != event["event_id"]
    # No codex turn_id on the raw marker -> the explicit field is None (nothing to gate on).
    assert event["turn_id"] is None


def test_failed_script_output_sets_is_error() -> None:
    """A code-mode script failure (output starts with 'Script failed') flags is_error;
    a normal output does not."""
    name_map = {"c1": "exec"}
    failed = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call_output",
            "call_id": "c1",
            "output": "Script failed: ReferenceError: x is not defined",
        },
    }
    ok = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": "done"},
    }
    assert parse_lines(failed, name_map)[0]["is_error"] is True
    assert parse_lines(ok, name_map)[0]["is_error"] is False


def test_labels_read_the_full_input() -> None:
    """A patch whose apply_patch call sits deep in a long program still labels as the edit
    it is: labels always derive from the FULL input (which itself never rides the event)."""
    prefix = "// " + "x" * 250 + "\n"
    js = f"{prefix}await tools.apply_patch(`*** Begin Patch\n*** Add File: newfile.py\n+print(1)\n*** End Patch`);"
    call = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": js},
    }
    tc = parse_lines(call, {})[0]["tool_calls"][0]
    assert tc["header_label"] == "Tool: Write"
    assert tc["action_verb"] == "created"
    assert tc["action_target"] == "newfile.py"
    # Payload-free wire: the input never rides the event; its size drives the expand.
    assert "input_preview" not in tc
    assert tc["input_chars"] == len(js)


def test_tk_command_is_stamped_resident() -> None:
    """A tk lifecycle command is stamped whole so the step timeline reads the whole plan
    without fetching the input."""
    js = 'await tools.exec_command({"cmd":"tk start wor-step-abc"})' + "x" * 300
    call = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": js},
    }
    tc = parse_lines(call, {})[0]["tool_calls"][0]
    assert tc["tk_command"] == "tk start wor-step-abc"


def test_tk_commands_after_other_work_are_stamped_without_hiding_the_batch() -> None:
    js = (
        'text(await tools.exec_command({cmd: "cat README.md"}));\n'
        "text(await tools.exec_command({cmd: 'uv run tk start wor-step-abc'}));\n"
        'text(await tools.exec_command({cmd: "tk close wor-step-abc"}));'
    )
    tc = _labelled_tool_call("c1", CODE_MODE_TOOL_NAME, js)
    assert tc["tk_command"] == "uv run tk start wor-step-abc\ntk close wor-step-abc"
    assert "display" not in tc


@pytest.mark.parametrize("wrapped", [False, True])
def test_command_result_envelopes_preserve_task_titles_and_raw_detail(wrapped: bool) -> None:
    outputs = [
        "Created wor-step-abc: Inspect the messages\n",
        "Updated wor-step-abc -> in_progress\ntk-step wor-step-abc title: Inspect the messages\n",
        "Updated wor-step-abc -> closed\ntk-step wor-step-abc title: Inspect the messages\n"
        "tk-step wor-step-abc summary: Checked both chats\n",
    ]
    text = "".join(
        json.dumps({"chunk_id": str(i), "output": output}) if wrapped else output for i, output in enumerate(outputs)
    )
    raw = "Script completed\nWall time 0.2 seconds\nOutput:\n" + text
    line = _code_mode_result_line(raw)
    event = parse_lines(line, {"c1": "exec"})[0]
    assert event["tk_stamp"] == "".join(outputs).rstrip()
    assert event["output_chars"] == len(raw)
    assert parse_line_detail(line)["codex-result-c1"]["output"] == raw


@pytest.mark.parametrize("wrapped", [False, True])
def test_command_result_envelopes_preserve_the_filed_permission_request(wrapped: bool) -> None:
    echoed_request = {
        "request_id": uuid4().hex,
        "type": "file-sharing",
        "payload": {"path": "/Users/someone/.paseo", "access": "read"},
        "status": "pending",
    }
    stdout = "  % Total    % Received % Xferd  Average Speed\n" + json.dumps(echoed_request, indent=2) + "\n"
    text = json.dumps({"chunk_id": "0", "output": stdout}) if wrapped else stdout
    raw = "Script completed\nWall time 0.4 seconds\nOutput:\n" + text
    line = _code_mode_result_line(raw)
    event = parse_lines(line, {"c1": "exec"})[0]
    assert event["permission_request"] == echoed_request
    assert event["output_chars"] == len(raw)
    assert parse_line_detail(line)["codex-result-c1"]["output"] == raw


@pytest.mark.parametrize("wrapped", [False, True])
def test_command_result_envelopes_preserve_the_filed_secret_request(wrapped: bool) -> None:
    echoed_request = {
        "request_id": f"secret-{uuid4().hex}",
        "chat_id": "agent-1",
        "file": "widget",
        "variables": ["WIDGET_TOKEN"],
        "rationale": "to call the widget API",
        "status": "pending",
        "existing_variables": [],
        "overwrites": [],
    }
    stdout = json.dumps(echoed_request, indent=2) + "\n"
    text = json.dumps({"chunk_id": "0", "output": stdout}) if wrapped else stdout
    raw = "Script completed\nWall time 0.3 seconds\nOutput:\n" + text
    line = _code_mode_result_line(raw)
    event = parse_lines(line, {"c1": "exec"})[0]
    assert event["secret_request"] == echoed_request
    assert "permission_request" not in event
    assert parse_line_detail(line)["codex-result-c1"]["output"] == raw


_CODE_MODE_STEP_TRANSITIONS: Final[list[dict[str, Any]]] = json.loads(
    (Path(__file__).parent / "testdata" / "code_mode_step_transitions.json").read_text()
)


@pytest.mark.parametrize(
    "case", _CODE_MODE_STEP_TRANSITIONS, ids=[case["name"] for case in _CODE_MODE_STEP_TRANSITIONS]
)
def test_step_changes_batched_with_other_printed_values_reach_the_tk_stamp(case: dict[str, Any]) -> None:
    """Real Codex results of a program that ran a step change beside other work: each ``text(...)``
    is its own content item, and none of the values printed beside the command result may hide it."""
    line = _code_mode_result_line(case["output"])
    event = parse_lines(line, {"c1": "exec"})[0]
    assert event["tk_stamp"] == case["tk_stamp"]
    raw = "".join(item["text"] for item in case["output"])
    assert event["output_chars"] == len(raw)
    assert parse_line_detail(line)["codex-result-c1"]["output"] == raw


@pytest.mark.parametrize("printed_before", ["{}", "Closing the step"])
def test_plain_step_change_stdout_printed_after_another_value_reaches_the_tk_stamp(printed_before: str) -> None:
    """``text(result.output)`` prints no envelope, so its stdout must still start its own line."""
    stdout = "Updated wor-step-abc -> closed\ntk-step wor-step-abc title: Write the note\n"
    items = ["Script completed\nWall time 0.4 seconds\nOutput:\n", printed_before, stdout]
    line = _code_mode_result_line([{"type": "input_text", "text": text} for text in items])
    event = parse_lines(line, {"c1": "exec"})[0]
    assert event["tk_stamp"] == stdout.rstrip()
    assert parse_line_detail(line)["codex-result-c1"]["output"] == "".join(items)


@pytest.mark.parametrize(
    "raw",
    [
        '{"output":"Created wor-step-abc: Not a command result"}',
        '{"chunk_id":"c", "output":',
        '{"chunk_id":"c", "output":42}',
        '{"chunk_id":"c", "output":"Created wor-step-abc: Partial"} trailing prose',
    ],
)
def test_unrecognized_output_is_not_unwrapped_into_task_lines(raw: str) -> None:
    line = _code_mode_result_line(raw)
    event = parse_lines(line, {"c1": "exec"})[0]
    assert not event.get("tk_stamp", "").startswith("Created ")


def test_detail_reconstructs_the_full_input_and_output() -> None:
    """The detail parser hands back the whole payloads the resident events omit."""
    js = 'await tools.exec_command({"cmd":"echo ' + "a" * 500 + '"})'
    call = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": js},
    }
    tc = parse_lines(call, {})[0]["tool_calls"][0]
    assert "input_preview" not in tc
    detail = parse_line_detail(call)["codex-call-c1"]
    assert detail["inputs_by_tool_call_id"]["c1"] == js

    result = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": "c1", "output": "big " * 999},
    }
    detail = parse_line_detail(result)["codex-result-c1"]
    assert detail["output"] == "big " * 999


def test_reasoning_line_marks_the_next_assistant_event_thinking_source() -> None:
    """A reasoning item with readable summaries yields the internal thinking-source marker
    (never a transcript event); one with no readable text yields an unreadable marker."""
    readable = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "thought"}], "content": []},
    }
    assert parse_lines(readable, {}) == [{"type": THINKING_SOURCE_MARKER_TYPE, "readable": True}]
    assert parse_reasoning_detail(readable) == "thought"

    unreadable = {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "reasoning", "summary": [], "content": [{"type": "encrypted", "data": "x"}]},
    }
    assert parse_lines(unreadable, {}) == [{"type": THINKING_SOURCE_MARKER_TYPE, "readable": False}]
    assert parse_reasoning_detail(unreadable) is None


def test_non_conversation_lines_are_dropped() -> None:
    assert parse_lines({"timestamp": "t", "type": "session_meta", "payload": {"type": "x"}}, {}) == []
    assert parse_lines({"timestamp": "t", "type": "turn_context", "payload": {}}, {}) == []
    non_dict_payload: dict[str, Any] = {"type": "event_msg", "payload": "not-a-dict"}
    assert parse_lines(non_dict_payload, {}) == []


def _assistant_line(msg_id: str, text: str) -> dict[str, Any]:
    return {
        "timestamp": "t",
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "assistant",
            "id": msg_id,
            "content": [{"type": "output_text", "text": text}],
        },
    }


def test_turn_context_effective_model_stamps_assistant_messages() -> None:
    # §4b: the EFFECTIVE per-turn model is read from turn_context and stamped on the assistant
    # messages that follow it, replacing the "unknown" placeholder.
    turn_state: dict[str, Any] = {}
    before = parse_lines(_assistant_line("m1", "hi"), {}, turn_state)
    assert before[0]["model"] == "unknown"

    context = {"timestamp": "t", "type": "turn_context", "payload": {"model": "gpt-5.6-sol", "effort": "high"}}
    assert parse_lines(context, {}, turn_state) == []
    assert turn_state["model"] == "gpt-5.6-sol"
    assert turn_state["effort"] == "high"

    after = parse_lines(_assistant_line("m2", "yo"), {}, turn_state)
    assert after[0]["model"] == "gpt-5.6-sol"

    # A later turn's fallback model (differing from the first) is reflected on its assistant messages.
    fallback = {"timestamp": "t", "type": "turn_context", "payload": {"model": "gpt-5.2", "effort": "low"}}
    assert parse_lines(fallback, {}, turn_state) == []
    later = parse_lines(_assistant_line("m3", "z"), {}, turn_state)
    assert later[0]["model"] == "gpt-5.2"


# Code mode batches several delegated calls into ONE tool call
# Measured on codex-cli 0.147.0: one `custom_tool_call` holding three `tools.exec_command`
# calls produced three PreToolUse events with three unrelated `tool_use_id`s and no field
# naming the outer call. So "this call is ONLY an X" is unknowable for a batched program, and
# both structural verdicts are derived from the FIRST call in it.


def _display(js: str) -> str | None:
    return _labelled_tool_call("c1", CODE_MODE_TOOL_NAME, js).get("display")


def _exec(cmd: str) -> str:
    return f'const r = await tools.exec_command({{cmd:"{cmd}",workdir:"/w"}});'


def test_a_lone_tk_lifecycle_call_is_still_hidden() -> None:
    assert _display(_exec("tk start s1")) == "hidden"


def test_a_batched_program_containing_tk_is_not_hidden() -> None:
    """THE bug this guards. `tk start` first and real work second classified the whole call as a
    structural marker, so the real work vanished from the chat entirely -- the exact failure the
    standalone policies exist to prevent."""
    assert _display(_exec("tk start s1") + "\n" + _exec("sed -i s/a/b/ prod.py")) is None


def test_a_lone_permission_request_still_renders_its_card() -> None:
    post = "curl -XPOST http://latchkey-self.invalid/permission-requests -d @/tmp/r.json"
    assert _display(_exec(post)) == "permission_request"


def test_two_permission_requests_in_one_program_render_no_card() -> None:
    """The card is built from the first request object echoed in the result, so a second one is
    never shown -- a buttonless or wrong card. Rendering as ordinary work is honest."""
    post = "curl -XPOST http://latchkey-self.invalid/permission-requests -d @/tmp/{}.json"
    assert _display(_exec(post.format("a")) + "\n" + _exec(post.format("b"))) is None


def test_ordinary_work_is_unaffected() -> None:
    assert _display(_exec("pytest -q")) is None
    assert _display(_exec("pytest -q") + "\n" + _exec("ruff check .")) is None


_CODEX_401 = (
    "unexpected status 401 Unauthorized: Incorrect API key provided: sk-bogus000., "
    "auth error: 401, auth error code: invalid_api_key"
)


def _task_complete(error: dict[str, Any] | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": "task_complete", "turn_id": "tid1"}
    if error is not None:
        payload["error"] = error
    return {"timestamp": "2026-07-19T10:00:02Z", "type": "event_msg", "payload": payload}


def test_a_failed_turn_surfaces_its_reason_as_a_message() -> None:
    """`task_complete.error` is the ONLY durable copy of why a turn died.

    codex classes its live `EventMsg::Error` non-persistent, so it never reaches the rollout.
    Keeping the reason on the marker alone meant it existed and was never shown, and once the
    turn ended it was unrecoverable.
    """
    events = parse_lines(_task_complete({"message": _CODEX_401}), {})
    # The failure is ordered BEFORE the marker: it happened first.
    assert [event["type"] for event in events] == ["assistant_message", SPECIAL_EVENT_TYPE]
    failure = events[0]
    assert failure["text"] == _CODEX_401
    assert failure["is_auth_error"] is True
    assert failure["is_api_error"] is False
    # Two events out of one record need two ids, or the frontend dedupes one away.
    assert failure["event_id"] != events[1]["event_id"]


def test_a_failed_turn_classifies_off_the_structured_tag() -> None:
    """The tag survives codex rewording its prose; the prose does not. codex writes a tag
    without fields as a bare string."""
    events = parse_lines(_task_complete({"message": "the model is busy", "codex_error_info": "server_overloaded"}), {})
    failure = events[0]
    assert failure["api_error_kind"] == "overloaded"
    assert failure["is_provider_fault"] is True


def test_a_turn_past_the_context_window_is_a_conversation_too_long() -> None:
    events = parse_lines(
        _task_complete(
            {
                "message": "Codex ran out of room in the model's context window.",
                "codex_error_info": "context_window_exceeded",
            }
        ),
        {},
    )
    failure = events[0]
    assert failure["api_error_kind"] == "context_too_long"
    assert failure["is_provider_fault"] is False


def test_a_spent_plan_is_a_usage_limit_not_an_auth_failure() -> None:
    """codex's own wording for a spent ChatGPT plan (0.169.0), under its own tag: the plan lifts
    on its own, so it offers a switch of provider rather than a sign-in."""
    events = parse_lines(
        _task_complete(
            {
                "message": "You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
                "https://chatgpt.com/settings/usage to purchase more credits or try again at 5:00 PM.",
                "codex_error_info": "usage_limit_exceeded",
            }
        ),
        {},
    )
    failure = events[0]
    assert (failure["is_api_error"], failure["api_error_kind"], failure["is_auth_error"]) == (
        True,
        "usage_limit",
        False,
    )
    assert failure["is_provider_fault"] is False


def test_a_tag_with_fields_leaves_the_kind_to_the_prose() -> None:
    """codex writes a variant with fields as a one-key object, which names no kind of its own."""
    events = parse_lines(
        _task_complete(
            {
                "message": "You've hit your usage limit. Try again at 5:00 PM.",
                "codex_error_info": {"response_stream_disconnected": {"http_status_code": 429}},
            }
        ),
        {},
    )
    assert (events[0]["is_api_error"], events[0]["api_error_kind"]) == (True, "usage_limit")


def test_a_credential_codex_could_not_refresh_is_an_auth_failure() -> None:
    """The error a real codex rollout recorded when its sign-in could not be refreshed. The
    wording matches nothing in the auth vocabulary; the tag says it, and the turn's marker
    agrees with its failure."""
    failure, marker = parse_lines(
        _task_complete(
            {
                "message": "Your access token could not be refreshed. Please log out and sign in again.",
                "codex_error_info": "unauthorized",
            }
        ),
        {},
    )
    assert (failure["is_auth_error"], failure["is_api_error"], marker["is_auth_error"]) == (True, False, True)


def test_a_clean_turn_still_yields_only_its_marker() -> None:
    events = parse_lines(_task_complete(None), {})
    assert [event["type"] for event in events] == [SPECIAL_EVENT_TYPE]


def test_context_compaction_without_summary_yields_status_event() -> None:
    line = {
        "timestamp": "2026-09-21T19:30:50.404Z",
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "turn_id": "01a0c573-1b9d-7572-a35d-45f7a9ca8892",
            "item": {"type": "ContextCompaction"},
        },
    }
    events = parse_lines(line, {})
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "user_message"
    assert event["role"] == "system"
    assert event["content"] == "Context was compacted"
    assert event["display"] == DisplayKind.STATUS
    assert event["non_turn_tail"] is True
    assert event["event_id"] == "codex-turn-01a0c573-1b9d-7572-a35d-45f7a9ca8892-context_compacted"
    assert "display_body" not in event


def test_context_compaction_with_summary_yields_display_body() -> None:
    line = {
        "timestamp": "2026-09-21T19:30:50.404Z",
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "turn_id": "turn-123",
            "item": {
                "type": "ContextCompaction",
                "id": "cc-456",
                "summary": "Compacted conversation history into a concise briefing.",
            },
        },
    }
    events = parse_lines(line, {})
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "user_message"
    assert event["role"] == "system"
    assert event["content"] == "Context was compacted"
    assert event["display"] == DisplayKind.STATUS
    assert event["non_turn_tail"] is True
    assert event["event_id"] == "codex-compaction-cc-456"
    assert event["display_body"] == "Compacted conversation history into a concise briefing."


def test_context_compaction_extracts_content_text_blocks() -> None:
    line = {
        "timestamp": "2026-09-21T19:30:50.404Z",
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "turn_id": "turn-xyz",
            "item": {
                "type": "ContextCompaction",
                "content": [{"type": "text", "text": "Compacted 10 previous turns."}],
            },
        },
    }
    events = parse_lines(line, {})
    assert len(events) == 1
    event = events[0]
    assert event["display_body"] == "Compacted 10 previous turns."


def test_context_compaction_synthetic_id_when_no_turn_or_item_id() -> None:
    line = {
        "timestamp": "2026-09-21T19:30:50.404Z",
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {"type": "ContextCompaction"},
        },
    }
    events = parse_lines(line, {})
    assert len(events) == 1
    event = events[0]
    assert event["event_id"].startswith("codex-context_compacted-2026-09-21T19:30:50.404Z-")


def _exec_call_line(call_id: str, program: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-11-25T22:00:10.589Z",
        "type": "response_item",
        "payload": {"type": "custom_tool_call", "call_id": call_id, "name": CODE_MODE_TOOL_NAME, "input": program},
    }


def _wait_call_line(call_id: str, cell_id: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-11-25T22:00:11.000Z",
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "call_id": call_id,
            "name": WAIT_TOOL_NAME,
            "arguments": json.dumps({"cell_id": cell_id, "yield_time_ms": 120000}),
        },
    }


def _result_line(call_id: str, output: list[dict[str, Any]], payload_type: str = "custom_tool_call_output") -> dict:
    """A code-mode result as codex 0.169.0 writes it: content items, an image among them."""
    return {
        "timestamp": "2026-11-25T22:00:23.225Z",
        "type": "response_item",
        "payload": {"type": payload_type, "call_id": call_id, "output": output},
    }


def _generated_image_output(
    status: str = "Script completed\nWall time 12.5 seconds\nOutput:\n",
) -> list[dict[str, Any]]:
    return [
        {"type": "input_text", "text": status},
        {"type": "input_image", "image_url": ONE_PIXEL_PNG_DATA_URL, "detail": "original"},
        {"type": "input_text", "text": "Generated images are saved to /tmp/generated_images/x.png by default."},
    ]


def _yielded_output(cell_id: str) -> list[dict[str, Any]]:
    """An ``exec`` result whose program is still running in cell ``cell_id``."""
    return [
        {"type": "input_text", "text": f"Script running with cell ID {cell_id}\nWall time 120.0 seconds\nOutput:\n"}
    ]


def _viewed_image_output() -> list[dict[str, Any]]:
    return [{"type": "input_image", "image_url": ONE_PIXEL_PNG_DATA_URL}]


_IMAGEGEN_PROGRAM = (
    '// @exec: {"yield_time_ms": 120000}\n'
    'const result = await tools.image_gen__imagegen({prompt:"a red bicycle"}); generatedImage(result);\n'
)
_VIEW_IMAGE_PROGRAM = 'image(await tools.view_image({path:"/home/user/workspace/shot.png"}));\n'


def _parse_all(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tool_names: dict[str, str] = {}
    image_generation = ImageGenerationCalls()
    return [event for line in lines for event in parse_lines(line, tool_names, {}, image_generation)]


def _tool_results(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {event["tool_call_id"]: event for event in events if event["type"] == "tool_result"}


def test_an_image_generation_result_counts_its_image_and_is_marked_generated() -> None:
    """The bicycle reproduction's shape: the chat must know the result carries a generated image."""
    results = _tool_results(
        _parse_all([_exec_call_line("c1", _IMAGEGEN_PROGRAM), _result_line("c1", _generated_image_output())])
    )
    assert results["c1"]["image_count"] == 1
    assert results["c1"]["is_generated_image"] is True
    # The image itself stays off the wire.
    assert "data:image" not in json.dumps(results["c1"])


def test_a_viewed_image_is_counted_but_not_marked_generated() -> None:
    output = [
        {"type": "input_text", "text": "Script completed\n"},
        {"type": "input_image", "image_url": ONE_PIXEL_PNG_DATA_URL},
    ]
    results = _tool_results(_parse_all([_exec_call_line("c1", _VIEW_IMAGE_PROGRAM), _result_line("c1", output)]))
    assert results["c1"]["image_count"] == 1
    assert "is_generated_image" not in results["c1"]


def test_a_generation_that_outlives_its_yield_window_is_marked_on_the_wait_that_returns_it() -> None:
    """The exec yields with no image; the image arrives on the ``wait`` for that cell."""
    results = _tool_results(
        _parse_all(
            [
                _exec_call_line("c1", _IMAGEGEN_PROGRAM),
                _result_line("c1", _yielded_output("7")),
                _wait_call_line("w1", "7"),
                _result_line("w1", _generated_image_output(), payload_type="function_call_output"),
            ]
        )
    )
    assert "image_count" not in results["c1"]
    assert results["w1"]["image_count"] == 1
    assert results["w1"]["is_generated_image"] is True


def test_a_wait_whose_arguments_nest_deeper_than_the_json_decoder_recurses_still_parses() -> None:
    line = _wait_call_line("w1", "7")
    line["payload"]["arguments"] = '{"cell_id": ' + "[" * 100_000 + "]" * 100_000 + "}"
    events = _parse_all([_exec_call_line("c1", _IMAGEGEN_PROGRAM), _result_line("c1", _yielded_output("7")), line])
    assert events[-1]["tool_calls"][0]["tool_call_id"] == "w1"


def test_a_wait_on_a_cell_that_only_viewed_an_image_is_not_marked_generated() -> None:
    results = _tool_results(
        _parse_all(
            [
                _exec_call_line("c1", _VIEW_IMAGE_PROGRAM),
                _result_line("c1", _yielded_output("8")),
                _wait_call_line("w1", "8"),
                _result_line("w1", _viewed_image_output(), payload_type="function_call_output"),
            ]
        )
    )
    assert results["w1"]["image_count"] == 1
    assert "is_generated_image" not in results["w1"]


@pytest.mark.parametrize(
    "image_url",
    [
        "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode(),
        "https://example.com/picture.png",
        "data:image/png,not-base64",
    ],
)
def test_an_image_the_chat_cannot_serve_is_not_counted(image_url: str) -> None:
    output = [{"type": "input_text", "text": "Script completed\n"}, {"type": "input_image", "image_url": image_url}]
    results = _tool_results(_parse_all([_exec_call_line("c1", _IMAGEGEN_PROGRAM), _result_line("c1", output)]))
    assert "image_count" not in results["c1"]
    assert "is_generated_image" not in results["c1"]


def test_parse_line_image_decodes_the_indexed_image_of_its_own_result_only() -> None:
    line = _result_line("c1", _generated_image_output())
    image = parse_line_image(line, "codex-result-c1", 0)
    assert image is not None
    assert image.media_type == "image/png"
    assert image.data == ONE_PIXEL_PNG
    assert parse_line_image(line, "codex-result-c1", 1) is None
    assert parse_line_image(line, "codex-result-other", 0) is None
    assert parse_line_image(_exec_call_line("c1", _IMAGEGEN_PROGRAM), "codex-result-c1", 0) is None
    # A PNG whose payload is not base64 is counted on the event, but there is nothing to serve.
    corrupt = _result_line("c1", [{"type": "input_image", "image_url": "data:image/png;base64,not base64!"}])
    assert _tool_results(_parse_all([corrupt]))["c1"]["image_count"] == 1
    assert parse_line_image(corrupt, "codex-result-c1", 0) is None


def test_a_finished_generation_cell_does_not_mark_a_later_program_that_reuses_its_number() -> None:
    """codex numbers cells afresh after a restart, so cell 3 can return for a program that only views an image."""
    results = _tool_results(
        _parse_all(
            [
                _exec_call_line("c1", _IMAGEGEN_PROGRAM),
                _result_line("c1", _yielded_output("3")),
                _wait_call_line("w1", "3"),
                _result_line("w1", _generated_image_output(), payload_type="function_call_output"),
                _exec_call_line("c2", _VIEW_IMAGE_PROGRAM),
                _result_line("c2", _yielded_output("3")),
                _wait_call_line("w2", "3"),
                _result_line("w2", _viewed_image_output(), payload_type="function_call_output"),
            ]
        )
    )
    assert results["w1"]["is_generated_image"] is True
    assert results["w2"]["image_count"] == 1
    assert "is_generated_image" not in results["w2"]


def test_a_generation_cut_off_by_a_restart_does_not_mark_a_later_program_that_reuses_its_cell() -> None:
    """The generating program never ends on the record, so its cell is forgotten when another program yields it."""
    results = _tool_results(
        _parse_all(
            [
                _exec_call_line("c1", _IMAGEGEN_PROGRAM),
                _result_line("c1", _yielded_output("3")),
                _exec_call_line("c2", _VIEW_IMAGE_PROGRAM),
                _result_line("c2", _yielded_output("3")),
                _wait_call_line("w2", "3"),
                _result_line("w2", _viewed_image_output(), payload_type="function_call_output"),
            ]
        )
    )
    assert results["w2"]["image_count"] == 1
    assert "is_generated_image" not in results["w2"]


_TESTDATA = Path(__file__).parent / "testdata"


def _user_bubbles_of_rollout(path: Path) -> list[dict[str, Any]]:
    tool_name_by_call_id: dict[str, str] = {}
    turn_state: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    for line in path.read_text().splitlines():
        events.extend(parse_lines(json.loads(line), tool_name_by_call_id, turn_state))
    return [event for event in events if event["type"] == "user_message" and event["role"] == "user"]


@pytest.mark.parametrize(
    ("fixture", "steered_text"),
    [
        ("rollout_steered_question_cxQ1.jsonl", "what is a harness?"),
        ("rollout_steered_question_cxL1.jsonl", "which app folder in this workspace is the biggest on disk?"),
    ],
)
def test_a_real_steer_is_stamped_delivered_mid_turn(fixture: str, steered_text: str) -> None:
    """Real codex-cli 0.166.0 rollouts: a message sent while codex worked was committed inside the
    running turn, after the message that opened it."""
    opener, steer = _user_bubbles_of_rollout(_TESTDATA / fixture)
    assert "delivered_mid_turn" not in opener
    assert steer["content"] == steered_text
    assert steer["delivered_mid_turn"] is True


def _turn_marker(payload_type: str, turn_id: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-07-19T10:00:00.000Z",
        "type": "event_msg",
        "payload": {"type": payload_type, "turn_id": turn_id},
    }


def _bubbles(lines: list[dict[str, Any]], turn_state: dict[str, Any] | None) -> list[dict[str, Any]]:
    events = [event for line in lines for event in parse_lines(line, {}, turn_state)]
    return [event for event in events if event["type"] == "user_message"]


@pytest.mark.parametrize("ending", ["task_complete", "turn_aborted"])
def test_a_message_that_opens_the_next_turn_is_not_stamped(ending: str) -> None:
    lines = [
        _turn_marker("task_started", "t1"),
        _item_user_line("first", "2026-07-19T10:00:01.000Z"),
        _turn_marker(ending, "t1"),
        _turn_marker("task_started", "t2"),
        _item_user_line("second", "2026-07-19T10:00:02.000Z"),
    ]
    assert ["delivered_mid_turn" in bubble for bubble in _bubbles(lines, {})] == [False, False]


def test_a_reserialised_copy_of_the_opener_is_not_taken_for_a_steer() -> None:
    lines = [
        _turn_marker("task_started", "t1"),
        _item_user_line("first", "2026-07-19T10:00:01.000Z"),
        _item_user_line("first", "2026-07-19T10:00:01.000Z"),
        _item_user_line("steer", "2026-07-19T10:00:03.000Z"),
    ]
    assert ["delivered_mid_turn" in bubble for bubble in _bubbles(lines, {})] == [False, False, True]


def test_without_turn_tracking_or_a_turn_marker_nothing_is_stamped() -> None:
    lines = [
        _item_user_line("first", "2026-07-19T10:00:01.000Z"),
        _item_user_line("second", "2026-07-19T10:00:02.000Z"),
    ]
    assert not any("delivered_mid_turn" in bubble for bubble in _bubbles(lines, {}))
    with_marker = [_turn_marker("task_started", "t1"), *lines]
    assert not any("delivered_mid_turn" in bubble for bubble in _bubbles(with_marker, None))


def test_a_real_message_sent_after_stop_opens_its_own_turn_unstamped() -> None:
    """Real codex-cli 0.166.0 rollout: Stop aborted the turn, and the next message started a new one."""
    opener, after_stop = _user_bubbles_of_rollout(_TESTDATA / "rollout_stop_then_ask_cxX1.jsonl")
    assert after_stop["content"] == "which app folder in this workspace is the biggest on disk?"
    assert "delivered_mid_turn" not in opener
    assert "delivered_mid_turn" not in after_stop


# When the shared token_count line below was reported, in epoch seconds (2026-12-15T03:54:47.934Z).
_REPORTED_AT: Final[float] = 1797306887.934
# When the last token_count line of the real free-plan fixture was reported (2026-12-15T04:03:29.433Z).
_LAST_REPORT_AT: Final[float] = 1797307409.433


def _token_count_line(info: dict[str, Any] | None, rate_limits: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "timestamp": "2026-12-15T03:54:47.934Z",
        "type": "event_msg",
        "payload": {"type": "token_count", "info": info, "rate_limits": rate_limits},
    }


def test_token_count_records_the_context_fill_and_plan_limits() -> None:
    """A token_count line is no transcript event, but its context fill and limits go to turn_state."""
    turn_state: dict[str, Any] = {}
    info = {"last_token_usage": {"total_tokens": 25840}, "model_context_window": 258400}
    rate_limits = {
        "primary": {"used_percent": 12.0, "window_minutes": 43200, "resets_at": 1799898886},
        "secondary": {"used_percent": 3.5, "window_minutes": 300, "resets_at": None},
    }
    assert parse_lines(_token_count_line(info, rate_limits), {}, turn_state) == []
    assert turn_state[USAGE_STATE_KEY] == {
        "context_used_pct": 10.0,
        "session_cost_usd": None,
        "limits": [
            {"key": "30_day", "used_pct": 12.0, "resets_at": 1799898886.0},
            {"key": "five_hour", "used_pct": 3.5, "resets_at": None},
        ],
        "observed_at": _REPORTED_AT,
    }


def test_token_count_without_info_keeps_the_fill_and_without_limits_has_none() -> None:
    """A report with no ``info`` keeps the last fill; an API-key account reports no rate limits."""
    turn_state: dict[str, Any] = {}
    info = {"last_token_usage": {"total_tokens": 5000}, "model_context_window": 100000}
    parse_lines(_token_count_line(info, None), {}, turn_state)
    parse_lines(_token_count_line(None, None), {}, turn_state)
    assert turn_state[USAGE_STATE_KEY] == {
        "context_used_pct": 5.0,
        "session_cost_usd": None,
        "limits": [],
        "observed_at": _REPORTED_AT,
    }


def test_token_count_with_nothing_to_report_records_nothing() -> None:
    turn_state: dict[str, Any] = {}
    parse_lines(_token_count_line(None, None), {}, turn_state)
    assert USAGE_STATE_KEY not in turn_state


def test_a_real_free_plan_rollout_reads_as_its_last_report() -> None:
    """The token_count lines of a real free-plan codex chat: the last one sets the fill and the 30-day limit."""
    turn_state: dict[str, Any] = {}
    for line in (_TESTDATA / "rollout_token_counts_free_plan.jsonl").read_text().splitlines():
        assert parse_lines(json.loads(line), {}, turn_state) == []
    assert turn_state[USAGE_STATE_KEY] == {
        "context_used_pct": 10.0,
        "session_cost_usd": None,
        "limits": [{"key": "30_day", "used_pct": 0.0, "resets_at": 1799898887.0}],
        "observed_at": _LAST_REPORT_AT,
    }


@pytest.mark.parametrize(
    ("window_minutes", "key"),
    [
        (300, "five_hour"),
        (10080, "seven_day"),
        (43200, "30_day"),
        (1440, "1_day"),
        (60, "1_hour"),
        (90, "90_minute"),
        (0, "limit"),
        (None, "limit"),
        (True, "limit"),
        ("300", "limit"),
    ],
)
def test_a_rate_limit_is_keyed_by_its_window_length(window_minutes: Any, key: str) -> None:
    payload = {"rate_limits": {"primary": {"used_percent": 1.0, "window_minutes": window_minutes}}}
    usage = usage_state_of_token_count(payload, None)
    assert usage is not None
    assert [limit["key"] for limit in usage["limits"]] == [key]


def test_a_malformed_report_keeps_what_it_can() -> None:
    """A fill past the window is capped at 100; a limit without a usable percentage is dropped."""
    payload = {
        "info": {"last_token_usage": {"total_tokens": 300}, "model_context_window": 200},
        "rate_limits": {
            "primary": {"used_percent": "12", "window_minutes": 300},
            "secondary": {"used_percent": 40, "window_minutes": 10080, "resets_at": "soon"},
        },
    }
    assert usage_state_of_token_count(payload, None) == {
        "context_used_pct": 100.0,
        "session_cost_usd": None,
        "limits": [{"key": "seven_day", "used_pct": 40.0, "resets_at": None}],
        "observed_at": None,
    }
    zero_window = {"info": {"last_token_usage": {"total_tokens": 10}, "model_context_window": 0}}
    assert usage_state_of_token_count(zero_window, {"context_used_pct": 7.0}) == {
        "context_used_pct": 7.0,
        "session_cost_usd": None,
        "limits": [],
        "observed_at": None,
    }


def _realistic_report(rate_limits: dict[str, Any] | None) -> dict[str, Any]:
    """A token_count line in the full shape codex 0.169 writes, with the given ``rate_limits``."""
    usage = {
        "input_tokens": 41200,
        "cached_input_tokens": 38000,
        "cache_write_input_tokens": 0,
        "output_tokens": 310,
        "reasoning_output_tokens": 120,
        "total_tokens": 41510,
    }
    return {
        "timestamp": "2026-12-15T03:54:47.934Z",
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": usage,
                "last_token_usage": usage,
                "last_usage_includes_reasoning": True,
                "model_context_window": 258400,
            },
            "rate_limits": rate_limits,
        },
    }


def test_a_paid_plan_report_reads_as_its_5_hour_and_weekly_limits() -> None:
    """A Plus/Pro-style report: a 5-hour primary and a weekly secondary, named like claude's."""
    rate_limits = {
        "limit_id": "codex",
        "limit_name": None,
        "primary": {"used_percent": 42.0, "window_minutes": 300, "resets_at": 1797318000},
        "secondary": {"used_percent": 77.5, "window_minutes": 10080, "resets_at": 1797800000},
        "credits": {"has_credits": True, "unlimited": False, "balance": "12.50"},
        "individual_limit": None,
        "spend_control_reached": None,
        "plan_type": "plus",
        "rate_limit_reached_type": None,
    }
    turn_state: dict[str, Any] = {}
    assert parse_lines(_realistic_report(rate_limits), {}, turn_state) == []
    assert turn_state[USAGE_STATE_KEY] == {
        "context_used_pct": 16.1,
        "session_cost_usd": None,
        "limits": [
            {"key": "five_hour", "used_pct": 42.0, "resets_at": 1797318000.0},
            {"key": "seven_day", "used_pct": 77.5, "resets_at": 1797800000.0},
        ],
        "observed_at": _REPORTED_AT,
    }


@pytest.mark.parametrize(
    "rate_limits",
    [None, {"limit_id": "codex", "primary": None, "secondary": None, "credits": None, "plan_type": None}],
)
def test_an_api_key_report_has_the_context_fill_and_no_limits(rate_limits: dict[str, Any] | None) -> None:
    """An API-key account has no plan limits: the report carries the context fill alone, so no plan ring shows."""
    turn_state: dict[str, Any] = {}
    parse_lines(_realistic_report(rate_limits), {}, turn_state)
    assert turn_state[USAGE_STATE_KEY] == {
        "context_used_pct": 16.1,
        "session_cost_usd": None,
        "limits": [],
        "observed_at": _REPORTED_AT,
    }


@pytest.mark.parametrize("timestamp", ["", "not a time"])
def test_a_report_without_a_readable_time_has_no_observed_at(timestamp: str) -> None:
    """With no usable line time the report carries ``observed_at: None``, so the file's mtime orders it."""
    line = _realistic_report(None)
    line["timestamp"] = timestamp
    turn_state: dict[str, Any] = {}
    parse_lines(line, {}, turn_state)
    assert turn_state[USAGE_STATE_KEY]["observed_at"] is None


def test_a_naive_line_time_is_read_as_utc() -> None:
    line = _realistic_report(None)
    line["timestamp"] = "2026-12-15T03:54:47.934"
    turn_state: dict[str, Any] = {}
    parse_lines(line, {}, turn_state)
    assert turn_state[USAGE_STATE_KEY]["observed_at"] == _REPORTED_AT


# A reply's usage: each token_count names the tokens of the model call just before it.


def _call_usage(input_tokens: int, cached: int, output_tokens: int, cache_write: int = 0) -> dict[str, Any]:
    return {
        "last_token_usage": {
            "input_tokens": input_tokens,
            "cached_input_tokens": cached,
            "cache_write_input_tokens": cache_write,
            "output_tokens": output_tokens,
            "reasoning_output_tokens": 0,
            "total_tokens": input_tokens + output_tokens,
        },
        "last_usage_includes_reasoning": True,
        "model_context_window": 258400,
    }


def _function_call_line(call_id: str) -> dict[str, Any]:
    return {
        "timestamp": "t",
        "type": "response_item",
        "payload": {"type": "function_call", "call_id": call_id, "name": "exec", "arguments": "{}"},
    }


def test_reply_usage_splits_the_cached_input_out_of_openais_input() -> None:
    """OpenAI's input_tokens include the cached and cache-written input; the chat's input_tokens are the fresh rest."""
    usage = reply_usage_of_token_count({"info": _call_usage(25818, 25794, 13, cache_write=4)})
    assert usage == {"input_tokens": 20, "cache_write_tokens": 4, "cache_read_tokens": 25794, "output_tokens": 13}


def test_reply_usage_is_none_without_a_call_and_never_negative() -> None:
    assert reply_usage_of_token_count({"info": None}) is None
    assert reply_usage_of_token_count({"info": {"model_context_window": 258400}}) is None
    usage = reply_usage_of_token_count({"info": _call_usage(10, 25, 3)})
    assert usage is not None
    assert usage["input_tokens"] == 0


def test_a_token_count_names_the_last_assistant_event_of_its_call_once() -> None:
    """A call that wrote a message and then a tool call is counted once, on the tool call; the next
    report finds nothing waiting until another call writes something."""
    turn_state: dict[str, Any] = {}
    parse_lines(_assistant_line("m1", "checking"), {}, turn_state)
    parse_lines(_function_call_line("c1"), {}, turn_state)
    markers = parse_lines(_token_count_line(_call_usage(100, 60, 7), None), {}, turn_state)
    assert markers == [
        {
            "type": REPLY_USAGE_MARKER_TYPE,
            "event_id": "codex-call-c1",
            "usage": {"input_tokens": 40, "cache_write_tokens": 0, "cache_read_tokens": 60, "output_tokens": 7},
        }
    ]
    assert parse_lines(_token_count_line(_call_usage(5, 0, 1), None), {}, turn_state) == []


def test_a_token_count_with_no_call_leaves_the_reply_waiting() -> None:
    turn_state: dict[str, Any] = {}
    parse_lines(_assistant_line("m1", "hi"), {}, turn_state)
    assert parse_lines(_token_count_line(None, None), {}, turn_state) == []
    markers = parse_lines(_token_count_line(_call_usage(9, 0, 2), None), {}, turn_state)
    assert [marker["event_id"] for marker in markers] == ["codex-m1"]


def test_a_real_rollout_names_each_reply_its_own_tokens() -> None:
    """Two turns of a real codex chat: each reply gets its call's report, the second mostly cached."""
    turn_state: dict[str, Any] = {}
    markers: list[dict[str, Any]] = []
    for line in (_TESTDATA / "rollout_reply_usage_free_plan.jsonl").read_text().splitlines():
        markers.extend(
            e for e in parse_lines(json.loads(line), {}, turn_state) if e["type"] == REPLY_USAGE_MARKER_TYPE
        )
    assert [(marker["event_id"][:20], marker["usage"]) for marker in markers] == [
        (
            "codex-msg_08ff0eb8f3",
            {"input_tokens": 25797, "cache_write_tokens": 0, "cache_read_tokens": 0, "output_tokens": 12},
        ),
        (
            "codex-msg_08ff0eb8f3",
            {"input_tokens": 24, "cache_write_tokens": 0, "cache_read_tokens": 25794, "output_tokens": 13},
        ),
    ]
    assert markers[0]["event_id"] != markers[1]["event_id"]
