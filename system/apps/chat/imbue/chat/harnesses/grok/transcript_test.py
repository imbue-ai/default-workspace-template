import json
from pathlib import Path
from typing import Any

import pytest
from workspace_bare_scripts import agent_grok_policy_guards

from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.grok.testing import SESSION_ID
from imbue.chat.harnesses.grok.testing import latest_events
from imbue.chat.harnesses.grok.testing import observation_record
from imbue.chat.harnesses.grok.testing import parse_records
from imbue.chat.harnesses.grok.testing import read_fixture_guard_refusals
from imbue.chat.harnesses.grok.testing import read_fixture_records
from imbue.chat.harnesses.grok.testing import step_record
from imbue.chat.harnesses.grok.testing import tool_call
from imbue.chat.harnesses.grok.transcript import GrokTranscriptParser
from imbue.chat.harnesses.grok.transcript import MAIN_LANE_ID
from imbue.chat.harnesses.grok.transcript import guard_refusals_path
from imbue.chat.harnesses.grok.transcript import lane_id_of_record
from imbue.chat.harnesses.grok.transcript import parse_event_detail
from imbue.chat.harnesses.grok.transcript import parse_guard_refusals


def _events_of(name: str) -> list[dict[str, Any]]:
    return parse_records(read_fixture_records(name))


def _shape(events: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each event's type and its text: a message's words, a tool result's tool."""
    return [
        (event["type"], event.get("content") or event.get("text") or event.get("tool_name", "")) for event in events
    ]


def _only(events: list[dict[str, Any]], event_type: str) -> dict[str, Any]:
    (event,) = [event for event in events if event["type"] == event_type]
    return event


def test_a_shell_call_reads_as_the_prompt_the_call_its_output_and_the_reply() -> None:
    events = _events_of("shell_call")

    assert _shape(events) == [
        ("user_message", "TOOLTEST run the tool"),
        ("assistant_message", ""),
        ("tool_result", "Shell"),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    prompt, call_event, result, reply = events
    (call,) = call_event["tool_calls"]
    assert (call["tool_name"], call["header_label"], call["caption_label"]) == (
        "Shell",
        "Tool: Shell",
        "Running write marker file",
    )
    assert (call["action_verb"], call["action_target"], call["action_note"]) == (
        "ran",
        "echo stub-tool-ran > tool_ran.txt && echo done",
        "write marker file",
    )
    assert result["tool_call_id"] == call["tool_call_id"]
    # The output is the command's own text, not grok's `{"output": ..., "exitCode": 0}` wrapper around it.
    assert (result["output_chars"], result["is_error"]) == (len("done\n"), False)
    assert "error_snippet" not in result
    # The prompt is timed when it was submitted, which is before grok's first reply to it.
    assert prompt["timestamp"] < call_event["timestamp"]
    assert (reply["stop_reason"], reply["model"]) == ("end_turn", "stub")
    assert reply["usage"] == {"input_tokens": 12, "output_tokens": 5, "cache_read_tokens": 0, "cache_write_tokens": 0}
    assert (call_event["stop_reason"], call_event["usage"]) == (None, None)


def test_every_event_names_its_grok_session() -> None:
    events = _events_of("shell_call")

    assert {event["session_id"] for event in events} == {"6beca998-0d26-4291-8f19-1c1acf702aa2"}


def test_a_call_grok_could_not_run_and_a_command_that_exited_non_zero_both_read_as_failed() -> None:
    events = _events_of("failed_call")

    undispatched, failed_command = [event for event in events if event["type"] == "tool_result"]
    assert (undispatched["is_error"], undispatched["error_snippet"]) == (True, "Invalid arguments:")
    # Grok reports a command's own failure as a result with an exit code, not as an error.
    assert (failed_command["is_error"], failed_command["error_snippet"]) == (True, "Exit code 3")
    assert failed_command["output_chars"] == len("Exit code 3\nfailing-output\n")


def test_a_foreground_subagent_reads_as_a_card_with_no_result_while_it_runs() -> None:
    events = _events_of("foreground_subagent_running")

    assert _shape(events) == [
        ("user_message", "SUBAGENTFG delegate to a subagent"),
        ("assistant_message", ""),
        ("user_message", "say hi from the subagent"),
    ]
    (call,) = events[1]["tool_calls"]
    assert (call["tool_name"], call["caption_label"], call["description"]) == (
        "Task",
        "Delegating to sub-agent…",
        "stub subagent fg",
    )
    assert "subagent_metadata" not in call
    assert events[2]["session_id"] != events[1]["session_id"]


def test_a_foreground_subagents_result_links_its_card_to_its_own_lane() -> None:
    records = read_fixture_records("foreground_subagent")
    parser = GrokTranscriptParser()
    events_by_lane: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        events_by_lane.setdefault(lane_id_of_record(record), []).extend(parser.parse_record(record))

    subagent_session_id = "ceeaebff-d806-426d-b141-61d15892291e"
    assert set(events_by_lane) == {MAIN_LANE_ID, subagent_session_id}
    assert _shape(events_by_lane[subagent_session_id]) == [
        ("user_message", "say hi from the subagent"),
        ("assistant_message", "STUB_CHILD_REPLY k=3: w1 w2 w3 w4 w5 w6 w7 w8 w9 w10 w11 w12"),
    ]
    assert {event["session_id"] for event in events_by_lane[subagent_session_id]} == {subagent_session_id}
    # The subagent's last message closes its turn, which is what a subagent view reads as finished.
    assert events_by_lane[subagent_session_id][-1]["stop_reason"] == "success"
    main_events = events_by_lane[MAIN_LANE_ID]
    assert _shape(main_events) == [
        ("user_message", "SUBAGENTFG delegate to a subagent"),
        ("assistant_message", ""),
        ("assistant_message", ""),
        ("tool_result", "Task"),
        ("assistant_message", "STUB_REPLY k=4: tool finished"),
    ]
    running_call_event, linked_call_event = main_events[1], main_events[2]
    assert linked_call_event["event_id"] == running_call_event["event_id"]
    (running_call,) = running_call_event["tool_calls"]
    (linked_call,) = linked_call_event["tool_calls"]
    assert linked_call == {
        **running_call,
        "subagent_metadata": {
            "agent_type": "general-purpose",
            "description": "stub subagent fg",
            "session_id": subagent_session_id,
        },
    }
    assert parser.subagent_metadata_by_session_id == {
        subagent_session_id: {"agent_type": "general-purpose", "description": "stub subagent fg"}
    }


def test_the_turn_grok_starts_itself_after_a_background_subagent_opens_on_a_notice() -> None:
    main_events = parse_records(
        [record for record in read_fixture_records("background_subagent") if lane_id_of_record(record) == MAIN_LANE_ID]
    )

    assert [event["type"] for event in main_events] == [
        "user_message",
        "assistant_message",
        "assistant_message",
        "tool_result",
        "assistant_message",
        "user_message",
        "assistant_message",
    ]
    notice = main_events[5]
    assert (notice["role"], notice["display"], notice["display_label"]) == ("system", DisplayKind.NOTICE, "Grok Build")
    assert notice["content"].startswith("Perform any necessary follow-up actions in response to the subagent")
    assert main_events[6]["text"] == "STUB_WAKE_REPLY k=6: acknowledged background completion"
    # The spawn returned at once, so its call has a result, linked to the subagent, while the subagent still runs.
    # Grok named the subagent's type only after that result, so the link has none.
    assert main_events[3]["is_error"] is False
    (linked_call,) = main_events[2]["tool_calls"]
    assert linked_call["subagent_metadata"] == {
        "agent_type": "",
        "description": "stub subagent bg",
        "session_id": "23023312-1258-4800-96c3-b4af041ab403",
    }


def test_a_tool_reads_as_its_call_while_it_runs_and_gets_its_output_under_the_same_call() -> None:
    running = _events_of("slow_tool_running")
    finished = _events_of("slow_tool")

    assert _shape(running) == [("user_message", "SLOWTOOL run the slow tool"), ("assistant_message", "")]
    assert _shape(finished) == [
        *_shape(running),
        ("tool_result", "Shell"),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    assert finished[:2] == running
    call_event, result = finished[1], finished[2]
    (call,) = call_event["tool_calls"]
    assert (call["caption_label"], result["tool_call_id"]) == ("Running slow foreground sleep", call["tool_call_id"])
    assert (result["is_error"], result["output_chars"]) == (False, len("slowtool-done\n"))


def test_the_text_grok_writes_as_a_tool_ends_goes_ahead_of_the_calls_it_leads() -> None:
    events = _events_of("narrated_tool")

    held = latest_events(events)

    assert _shape(held) == [
        ("user_message", "SLOWTOOL NARRATETEST narrate the slow tool"),
        ("assistant_message", "STUB_NARRATION before the tool"),
        ("tool_result", "Shell"),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    first_read_calls, narrated_calls = [event for event in events if event["event_id"] == held[1]["event_id"]]
    assert (first_read_calls["text"], narrated_calls["text"]) == ("", "STUB_NARRATION before the tool")
    assert narrated_calls["tool_calls"] == first_read_calls["tool_calls"]
    assert held[2]["tool_call_id"] == narrated_calls["tool_calls"][0]["tool_call_id"]


def test_text_naming_calls_never_read_reads_as_a_message_of_its_own() -> None:
    record = step_record("line-2-agent", "agent", "Running it now.", extra={"tool_call_ids": ["call-unseen"]})

    (event,) = parse_records([record])

    assert (event["text"], event["tool_calls"]) == ("Running it now.", [])


def test_a_call_a_workspace_guard_refused_says_so_with_the_reason_the_guard_recorded() -> None:
    records = read_fixture_records("guard_refused_call")
    refusals = read_fixture_guard_refusals("guard_refused_call")

    events = parse_records(records, refusals)

    assert _shape(events) == [
        ("user_message", "SLOWTOOL wait in the foreground"),
        ("assistant_message", ""),
        ("tool_result", "Shell"),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    result, result_record = events[2], records[3]
    (((session_id, call_id), reason),) = refusals.items()
    assert (result["session_id"], result["tool_call_id"]) == (session_id, call_id)
    assert reason.startswith("Do not wait with a foreground `sleep`")
    expected_output = f"Blocked by a workspace guard: {reason}"
    # The workspace steered the agent, so, as for any refused call, no snippet reads it as a failure.
    assert (result["is_error"], result["output_chars"], "error_snippet" in result) == (
        True,
        len(expected_output),
        False,
    )
    assert parse_event_detail(result, result_record, refusals) == {
        "inputs_by_tool_call_id": {},
        "output": expected_output,
        "thinking": None,
    }


def test_a_guard_reason_that_says_blocked_itself_is_led_by_blocked_once() -> None:
    records = read_fixture_records("guard_refused_secret_read")
    refusals = read_fixture_guard_refusals("guard_refused_secret_read")

    events = parse_records(records, refusals)

    result = _only(events, "tool_result")
    (reason,) = refusals.values()
    reason_lead = "Blocked: a secret file is read only by with_secrets.py"
    assert reason.startswith(reason_lead)
    (result_record,) = [record for record in records if record["type"] == "observation"]
    detail = parse_event_detail(result, result_record, refusals)
    assert detail is not None
    assert detail["output"] == "Blocked by a workspace guard: a secret file is read only by with_secrets.py" + (
        reason.removeprefix(reason_lead)
    )


def test_a_call_grok_gave_no_result_for_and_no_guard_recorded_says_only_that_it_has_none() -> None:
    records = read_fixture_records("guard_refused_call")

    result = parse_records(records)[2]

    assert (result["is_error"], result["output_chars"]) == (True, len("Grok gave no result for this call."))
    detail = parse_event_detail(result, records[3], {})
    assert detail is not None and detail["output"] == "Grok gave no result for this call."


def test_a_call_a_permission_rule_denied_says_a_workspace_rule_denied_it() -> None:
    records = read_fixture_records("denied_read")

    events = parse_records(records)

    assert _shape(events) == [
        ("user_message", "READTEST read the file"),
        ("assistant_message", ""),
        ("tool_result", "Read"),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    result = events[2]
    assert (result["is_error"], result["output_chars"], "error_snippet" in result) == (
        True,
        len("Denied by a workspace rule."),
        False,
    )
    detail = parse_event_detail(result, records[3], {})
    assert detail is not None and detail["output"] == "Denied by a workspace rule."


def test_a_turn_cancelled_while_its_tool_ran_reads_that_call_as_interrupted() -> None:
    """The step with the call is out before the cancel; the turn's end comes on an empty step of its own."""
    events = _events_of("cancelled_tool")

    assert _shape(events) == [
        ("user_message", "SLOWTOOL run the slow tool"),
        ("assistant_message", ""),
        ("tool_result", "Shell"),
        ("user_message", "reply after the cancel"),
        ("assistant_message", "STUB_REPLY k=3: OK"),
    ]
    call_event, interrupted = events[1], events[2]
    assert interrupted["tool_call_id"] == call_event["tool_calls"][0]["tool_call_id"]
    assert (interrupted["is_error"], interrupted["error_snippet"], interrupted["output_chars"]) == (
        True,
        "Interrupted.",
        0,
    )


def test_a_refusal_is_read_by_its_session_and_call_and_a_partial_line_is_skipped() -> None:
    text = "\n".join(
        [
            json.dumps({"session_id": "s-1", "tool_use_id": "call-1", "reason": "first"}),
            json.dumps({"session_id": "s-2", "tool_use_id": "call-1", "reason": "second"}),
            json.dumps({"session_id": "s-1", "tool_use_id": "call-2"}),
            '{"session_id": "s-1", "tool_use',
        ]
    )

    assert parse_guard_refusals(text) == {("s-1", "call-1"): "first", ("s-2", "call-1"): "second"}


def test_a_refusal_the_guards_record_in_the_agents_state_dir_is_read_back_by_its_session_and_call(
    tmp_path: Path,
) -> None:
    """The guards' dispatcher is standard-library only and cannot import this package, so its file and line are
    pinned here."""
    context = agent_grok_policy_guards.DispatchContext(scripts_dir=tmp_path, state_dir=tmp_path, environ={})
    payload = {"session_id": "s-1", "tool_use_id": "call-1"}

    agent_grok_policy_guards.record_refusal(payload, "Blocked: not here.\nSecond line.", context)

    assert parse_guard_refusals(guard_refusals_path(tmp_path).read_text()) == {
        ("s-1", "call-1"): "Blocked: not here.\nSecond line."
    }


def test_a_message_sent_during_a_turn_reads_as_the_next_turn_after_that_turns_reply() -> None:
    events = _events_of("queued_message")

    assert [(event["type"], (event.get("content") or event["text"]).split(":")[0]) for event in events] == [
        ("user_message", "SLOWTEST keep busy"),
        ("assistant_message", "STUB_SLOW_REPLY k=2"),
        ("user_message", "queued while busy"),
        ("assistant_message", "STUB_REPLY k=3"),
    ]
    assert "display" not in events[2]
    assert [event["timestamp"] for event in events] == sorted(event["timestamp"] for event in events)


def test_a_compaction_reads_as_the_compacted_status_and_groks_own_text_after_it_as_a_notice() -> None:
    events = _events_of("compact")

    assert [(event["type"], event.get("display"), event.get("content") or event.get("text")) for event in events] == [
        ("user_message", None, "reply before the compaction"),
        ("assistant_message", None, "STUB_REPLY k=2: OK"),
        ("user_message", DisplayKind.STATUS, "Context was compacted"),
        ("user_message", DisplayKind.NOTICE, "reply before the compaction"),
        ("user_message", None, "reply after the compaction"),
        ("assistant_message", None, "STUB_REPLY k=5: OK"),
    ]
    assert (events[2]["role"], events[2]["non_turn_tail"]) == ("system", True)


def test_a_failed_turn_reads_as_an_error_message_with_groks_details() -> None:
    events = _events_of("failed_turn")

    assert [event["type"] for event in events] == [
        "user_message",
        "assistant_message",
        "user_message",
        "assistant_message",
    ]
    failure = events[1]
    assert (
        failure["text"] == "API error (status 400 Bad Request): invalid_request_error: STUB_ERROR_400 scripted failure"
    )
    assert (failure["is_api_error"], failure["api_error_kind"], failure["is_auth_error"], failure["stop_reason"]) == (
        True,
        "invalid_request",
        False,
        "invalid_request",
    )
    assert failure["is_provider_fault"] is False
    assert events[3]["is_api_error"] is False


def test_a_turn_that_failed_because_the_credential_was_rejected_reads_as_an_auth_error() -> None:
    events = _events_of("auth_failed_turn")

    failure = _only(events, "assistant_message")
    assert failure["text"] == "Private inference gateway rejected the credential (HTTP 401)"
    assert (failure["is_auth_error"], failure["is_api_error"], failure["api_error_kind"]) == (True, False, None)
    assert failure["stop_reason"] == "authentication_failed"


def test_a_turn_that_hit_the_usage_limit_reads_as_a_usage_limit_error_with_groks_message() -> None:
    """The shape a real Grok Build 2.0.13 account wrote once its usage ran out: no user line and no reply, only
    the turn's end. Grok calls it `rate_limit`, as it does a throttle; its details say the plan ran out."""
    usage_limit_text = "You've hit your usage limit Get Cursor Pro for more Agent usage, unlimited Tab, and more."
    record = step_record(
        "prompt-1-turn-end",
        "agent",
        extra={"prompt_id": "prompt-1", "finish_reason": "rate_limit", "error_details": usage_limit_text},
    )

    (failure,) = parse_records([record])

    assert (failure["type"], failure["text"]) == ("assistant_message", usage_limit_text)
    assert (failure["is_api_error"], failure["api_error_kind"], failure["is_auth_error"]) == (
        True,
        "usage_limit",
        False,
    )
    assert failure["is_provider_fault"] is False


def test_a_throttled_turn_stays_a_rate_limit_error() -> None:
    """A 429 whose details say nothing of the plan, as grok wrote against mngr's stub model."""
    record = step_record(
        "prompt-1-turn-end",
        "agent",
        extra={"prompt_id": "prompt-1", "finish_reason": "rate_limit", "error_details": "STUB_ERROR_429"},
    )

    (failure,) = parse_records([record])

    assert (failure["is_api_error"], failure["api_error_kind"]) == (True, "rate_limit")


def test_a_failure_grok_gave_no_details_for_reads_as_groks_name_for_the_error() -> None:
    record = step_record("prompt-1-turn-end", "agent", extra={"prompt_id": "prompt-1", "finish_reason": "rate_limit"})

    (failure,) = parse_records([record])

    assert (failure["text"], failure["api_error_kind"]) == ("rate_limit", "rate_limit")


@pytest.mark.parametrize("finish_reason", ["end_turn", "user_interrupt"])
def test_a_turn_that_ended_with_no_message_and_no_failure_adds_nothing(finish_reason: str) -> None:
    record = step_record("prompt-1-turn-end", "agent", extra={"prompt_id": "prompt-1", "finish_reason": finish_reason})

    assert parse_records([record]) == []


def test_a_failure_after_the_model_spoke_keeps_its_words_and_adds_the_error() -> None:
    record = step_record(
        "line-1-agent",
        "agent",
        "partial reply",
        extra={"prompt_id": "prompt-1", "finish_reason": "invalid_request", "error_details": "the request failed"},
    )

    reply, failure = parse_records([record])

    assert (reply["text"], reply["is_api_error"], reply["stop_reason"]) == ("partial reply", False, None)
    assert (failure["text"], failure["is_api_error"], failure["stop_reason"]) == (
        "the request failed",
        True,
        "invalid_request",
    )
    assert failure["event_id"] == f"{reply['event_id']}-error"


def test_a_step_with_words_and_calls_reads_as_the_words_then_the_calls() -> None:
    """Grok's models write a line of text beside their tool calls; the chat groups a call as work and lone text
    as a line the user reads."""
    record = step_record(
        "line-3-agent",
        "agent",
        "Listing the files.",
        tool_calls=[tool_call("call-1", "Shell", {"command": "ls -a", "description": "list the files"})],
    )

    words, calls = parse_records([record])

    assert (words["text"], words["tool_calls"]) == ("Listing the files.", [])
    assert (calls["text"], [call["tool_call_id"] for call in calls["tool_calls"]]) == ("", ["call-1"])
    assert calls["event_id"] == f"{words['event_id']}-tools"


def test_a_call_made_through_call_dynamic_tool_reads_as_the_tool_it_names() -> None:
    call = {
        **tool_call("call-7", "AwaitShell", {"shell_id": "1234", "block_until_ms": 50000}),
        "extra": {"called_through": {"function_name": "CallDynamicTool", "namespace": "cursor"}},
    }

    (event,) = parse_records([step_record("line-18-agent", "agent", tool_calls=[call])])

    (labelled,) = event["tool_calls"]
    assert (labelled["tool_name"], labelled["header_label"], labelled["action_verb"]) == (
        "AwaitShell",
        "Tool: AwaitShell",
        "AwaitShell",
    )


def test_only_a_task_call_carries_the_description_a_sub_agent_card_is_drawn_from() -> None:
    """The page draws a card for any call with a description or a subagent link, and a Shell call states a
    description too. A Task call's link and type come with its result."""
    record = step_record(
        "line-1-agent",
        "agent",
        tool_calls=[
            tool_call("call-1", "Shell", {"command": "ls -a", "description": "list the files"}),
            tool_call("call-2", "Task", {"description": "run the checks", "subagent_type": "generalPurpose"}),
        ],
    )

    (event,) = parse_records([record])

    shell_call, unlinked_task_call = event["tool_calls"]
    assert not {"description", "subagent_type", "subagent_metadata"} & shell_call.keys()
    assert unlinked_task_call["description"] == "run the checks"
    assert not {"subagent_type", "subagent_metadata"} & unlinked_task_call.keys()


def test_a_result_written_after_its_cancelled_turn_ended_takes_the_place_of_the_interrupted_one() -> None:
    """Grok ends a cancelled turn on the step with its calls, and mngr writes the results those calls already had
    right after that step."""
    records = [
        step_record(
            "line-1-agent",
            "agent",
            tool_calls=[
                tool_call("call-done", "Shell", {"command": "echo done"}),
                tool_call("call-cut", "Shell", {"command": "sleep 60"}),
            ],
            extra={"prompt_id": "prompt-1", "finish_reason": "user_interrupt"},
        ),
        observation_record(
            "result-1", "call-done", "Shell", '{"output":"done\\n","exitCode":0}', extra={"exit_code": 0}
        ),
    ]

    _calls, interrupted_done, interrupted_cut, real_done = parse_records(records)

    assert (interrupted_done["tool_call_id"], interrupted_done["error_snippet"]) == ("call-done", "Interrupted.")
    assert (interrupted_cut["tool_call_id"], interrupted_cut["error_snippet"]) == ("call-cut", "Interrupted.")
    assert real_done["event_id"] == interrupted_done["event_id"]
    assert (real_done["is_error"], real_done["output_chars"]) == (False, len("done\n"))
    assert interrupted_cut["event_id"] != interrupted_done["event_id"]


def test_a_call_with_no_result_in_a_turn_that_ran_to_its_end_gets_none() -> None:
    """Grok runs no result hook for a call a guard refused or a tool it does not know."""
    records = [
        step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "sleep 30"})]),
        step_record(
            "line-2-agent", "agent", "I was told not to sleep.", extra={"prompt_id": "p", "finish_reason": "end_turn"}
        ),
    ]

    events = parse_records(records)

    assert [event["type"] for event in events] == ["assistant_message", "assistant_message"]


def test_a_call_that_had_its_result_before_its_turn_was_cancelled_keeps_it() -> None:
    records = [
        step_record("line-1-agent", "agent", tool_calls=[tool_call("call-done", "Shell", {"command": "echo done"})]),
        observation_record(
            "result-1", "call-done", "Shell", '{"output":"done\\n","exitCode":0}', extra={"exit_code": 0}
        ),
        step_record(
            "line-2-agent",
            "agent",
            tool_calls=[tool_call("call-cut", "Shell", {"command": "sleep 60"})],
            extra={"prompt_id": "prompt-1", "finish_reason": "user_interrupt"},
        ),
    ]

    results = [event for event in parse_records(records) if event["type"] == "tool_result"]

    assert [(result["tool_call_id"], result.get("error_snippet")) for result in results] == [
        ("call-done", None),
        ("call-cut", "Interrupted."),
    ]


def test_a_subagents_turn_end_marks_no_call_interrupted() -> None:
    """A subagent that ran to its end closes on ``success``, so only a top-level turn's end is read."""
    parent_call = step_record(
        "line-1-agent", "agent", tool_calls=[tool_call("call-1", "Task", {"description": "delegate"})]
    )
    child_end = step_record(
        "line-1-agent-child",
        "agent",
        tool_calls=[tool_call("call-2", "Shell", {"command": "ls"})],
        extra={"session_id": "child-session", "parent_session_id": SESSION_ID, "finish_reason": "success"},
    )

    events = parse_records([parent_call, child_end])

    assert [event["type"] for event in events] == ["assistant_message", "assistant_message"]


def test_a_call_writing_a_memory_carries_its_file_name() -> None:
    command = "cd data/memories && printf 'Likes tea' > tea.md"
    records = [step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": command})])]

    (calls,) = parse_records(records)

    (call,) = calls["tool_calls"]
    assert call["memory_files"] == ["tea.md"]


def test_reading_a_memory_does_not_name_it() -> None:
    memory = "data/memories/tea.md"
    calls = [
        tool_call("call-1", "Read", {"path": memory}),
        tool_call("call-2", "Grep", {"pattern": "tea", "path": memory}),
        tool_call("call-3", "Glob", {"glob_pattern": memory}),
    ]

    (event,) = parse_records([step_record("line-1-agent", "agent", tool_calls=calls)])

    assert [("memory_files" in call) for call in event["tool_calls"]] == [False, False, False]


def test_a_tk_step_command_is_a_hidden_marker_and_its_output_is_stamped_for_the_progress_view() -> None:
    command = 'tk create --step "Look into it"'
    records = [
        step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": command})]),
        observation_record(
            "result-1",
            "call-1",
            "Shell",
            json.dumps({"output": "Created wor-step-ab12: Look into it\n", "exitCode": 0}),
            extra={"exit_code": 0},
        ),
    ]

    calls, result = parse_records(records)

    (call,) = calls["tool_calls"]
    assert (call["display"], call["tk_command"]) == (DisplayKind.HIDDEN, command)
    assert result["tk_stamp"] == "Created wor-step-ab12: Look into it"


def test_a_shell_result_that_is_not_groks_output_wrapper_is_shown_as_it_is() -> None:
    """A command grok moved to the background has a result with no ``output`` text."""
    content = '{"type":"BackgroundTaskStarted","task_id":"1234","status":"running"}'
    records = [
        step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "sleep 40"})]),
        observation_record("result-1", "call-1", "Shell", content),
    ]

    _calls, result = parse_records(records)

    assert (result["output_chars"], result["is_error"]) == (len(content), False)


def test_a_shell_result_with_an_exit_code_that_is_not_json_is_shown_as_it_is() -> None:
    records = [
        step_record("line-1-agent", "agent", tool_calls=[tool_call("call-1", "Shell", {"command": "ls"})]),
        observation_record("result-1", "call-1", "Shell", "plain text", extra={"exit_code": 0}),
    ]

    _calls, result = parse_records(records)

    assert (result["output_chars"], result["is_error"]) == (len("plain text"), False)


def test_an_events_detail_is_the_inputs_of_its_calls_or_the_output_of_its_result() -> None:
    records = read_fixture_records("failed_call")
    events = parse_records(records)
    call_event, result_event = events[5], events[6]
    call_record, result_record = records[6], records[7]

    call_detail = parse_event_detail(call_event, call_record, {})
    result_detail = parse_event_detail(result_event, result_record, {})

    assert call_detail is not None and result_detail is not None
    assert json.loads(call_detail["inputs_by_tool_call_id"]["call_stub_5"]) == {
        "command": "echo failing-output; exit 3",
        "description": "exit with status three",
    }
    assert (call_detail["output"], call_detail["thinking"]) == (None, None)
    assert result_detail == {
        "inputs_by_tool_call_id": {},
        "output": "Exit code 3\nfailing-output\n",
        "thinking": None,
    }
    # A record that is not the event's own holds nothing for it.
    assert parse_event_detail(result_event, call_record, {}) is None
    assert parse_event_detail(events[4], records[5], {}) is None


def test_the_header_and_a_record_with_no_id_add_nothing() -> None:
    header = read_fixture_records("shell_call")[0]
    nameless = {key: value for key, value in step_record("line-0-user", "user", "hi").items() if key != "event_id"}

    assert header["type"] == "header"
    assert parse_records([header, nameless]) == []
