"""Tests for the grok loader and watcher, driven through the read API (which refreshes from disk) except where the
watch loop itself is under test."""

import json
import queue
from pathlib import Path
from typing import Any

from imbue.chat.harnesses.grok.testing import ScriptedGrokAgent
from imbue.chat.harnesses.grok.testing import append_guard_refusal_lines
from imbue.chat.harnesses.grok.testing import append_transcript_lines
from imbue.chat.harnesses.grok.testing import build_agent_info
from imbue.chat.harnesses.grok.testing import observation_record
from imbue.chat.harnesses.grok.testing import read_fixture_lines
from imbue.chat.harnesses.grok.testing import step_record
from imbue.chat.harnesses.grok.testing import tool_call
from imbue.chat.harnesses.grok.transcript import guard_refusals_path
from imbue.chat.harnesses.grok.watcher import GrokSessionWatcher
from imbue.chat.harnesses.grok.watcher import GrokTranscriptLoader
from imbue.chat.harnesses.session import SendOutcome

_FOREGROUND_SUBAGENT_SESSION_ID = "ceeaebff-d806-426d-b141-61d15892291e"


def _loader_over(tmp_path: Path, fixture_name: str) -> GrokTranscriptLoader:
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, read_fixture_lines(fixture_name))
    return GrokTranscriptLoader.build_loader(agent_info)


def _lines(records: list[dict[str, Any]]) -> list[str]:
    return [json.dumps(record) for record in records]


def test_the_loader_reads_the_agents_own_turns_and_stamps_them_with_the_agent(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "shell_call")

    events = loader.get_all_events()

    assert [event["type"] for event in events] == [
        "user_message",
        "assistant_message",
        "tool_result",
        "assistant_message",
    ]
    assert {event["agent_id"] for event in events} == {"agent-state"}
    assert loader.get_total_event_count() == 4
    assert [event["event_id"] for event in loader.get_tail_events(2)] == [event["event_id"] for event in events[2:]]


def test_a_loader_over_an_agent_with_no_transcript_yet_reads_nothing(tmp_path: Path) -> None:
    loader = GrokTranscriptLoader.build_loader(build_agent_info(tmp_path / "state"))

    assert loader.get_all_events() == []
    assert loader.get_subagent_metadata(_FOREGROUND_SUBAGENT_SESSION_ID) is None


def test_a_subagents_turns_are_read_by_its_session_and_kept_out_of_the_agents_own(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "foreground_subagent")

    main_events = loader.get_all_events()
    subagent_events = loader.get_all_events(session_id=_FOREGROUND_SUBAGENT_SESSION_ID)

    assert [event.get("content") or event.get("text") for event in subagent_events] == [
        "say hi from the subagent",
        "STUB_CHILD_REPLY k=3: w1 w2 w3 w4 w5 w6 w7 w8 w9 w10 w11 w12",
    ]
    assert [event["type"] for event in main_events] == [
        "user_message",
        "assistant_message",
        "tool_result",
        "assistant_message",
    ]
    assert not {event["event_id"] for event in main_events} & {event["event_id"] for event in subagent_events}
    assert loader.get_subagent_metadata(_FOREGROUND_SUBAGENT_SESSION_ID) == {
        "agent_type": "general-purpose",
        "description": "stub subagent fg",
    }
    assert loader.get_all_events(session_id="no-such-session") == []


def test_an_events_payloads_are_read_back_from_its_line_of_the_transcript(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "failed_call")
    events = loader.get_all_events()
    call_event, result_event = events[5], events[6]

    call_detail = loader.get_event_detail(call_event["event_id"])
    result_detail = loader.get_event_detail(result_event["event_id"])

    assert call_detail is not None and result_detail is not None
    assert json.loads(call_detail["inputs_by_tool_call_id"][result_event["tool_call_id"]])["command"] == (
        "echo failing-output; exit 3"
    )
    assert result_detail["output"] == "Exit code 3\nfailing-output\n"
    # The events themselves carry sizes and stamps, never the payloads.
    assert "output" not in result_event and "arguments" not in call_event["tool_calls"][0]
    assert loader.get_event_detail("no-such-event") is None


def test_an_interrupted_call_has_no_payload_of_its_own(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "cancelled_tool")
    interrupted = loader.get_all_events()[2]

    assert interrupted["error_snippet"] == "Interrupted."
    assert loader.get_event_detail(interrupted["event_id"]) is None


def test_records_appended_after_a_read_add_their_events_and_nothing_is_read_twice(tmp_path: Path) -> None:
    lines = read_fixture_lines("failed_call")
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, lines[:5])
    loader = GrokTranscriptLoader.build_loader(agent_info)

    first_read = loader.get_all_events()
    append_transcript_lines(agent_info.agent_state_dir, lines[5:])
    second_read = loader.get_all_events()

    assert len(first_read) == 4 and len(second_read) == 8
    assert [event["event_id"] for event in second_read[:4]] == [event["event_id"] for event in first_read]
    assert len({event["event_id"] for event in second_read}) == 8


def test_a_line_mngr_is_still_writing_is_read_once_it_is_whole(tmp_path: Path) -> None:
    lines = read_fixture_lines("shell_call")
    agent_info = build_agent_info(tmp_path / "state")
    path = agent_info.agent_state_dir / "events" / "grok" / "common_transcript" / "events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(lines[0] + "\n" + lines[1][:40])
    loader = GrokTranscriptLoader.build_loader(agent_info)

    assert loader.get_all_events() == []
    with path.open("a") as transcript:
        transcript.write(lines[1][40:] + "\n")

    assert [event["content"] for event in loader.get_all_events()] == ["TOOLTEST run the tool"]


def test_a_line_that_is_not_a_record_is_skipped(tmp_path: Path) -> None:
    lines = read_fixture_lines("shell_call")
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, [lines[0], "{not json", "[1, 2]", "", *lines[1:]])

    loader = GrokTranscriptLoader.build_loader(agent_info)

    assert len(loader.get_all_events()) == 4


def test_a_result_written_after_its_cancelled_turn_ended_replaces_the_interrupted_one_in_place(tmp_path: Path) -> None:
    agent_info = build_agent_info(tmp_path / "state")
    cancelled_step = step_record(
        "line-1-agent",
        "agent",
        tool_calls=[tool_call("call-done", "Shell", {"command": "echo done"})],
        extra={"prompt_id": "prompt-1", "finish_reason": "user_interrupt"},
    )
    append_transcript_lines(agent_info.agent_state_dir, _lines([cancelled_step]))
    loader = GrokTranscriptLoader.build_loader(agent_info)

    interrupted = dict(loader.get_all_events()[1])
    late_result = observation_record(
        "result-1", "call-done", "Shell", '{"output":"done\\n","exitCode":0}', extra={"exit_code": 0}
    )
    append_transcript_lines(agent_info.agent_state_dir, _lines([late_result]))
    events = loader.get_all_events()

    assert interrupted["error_snippet"] == "Interrupted."
    assert [event["type"] for event in events] == ["assistant_message", "tool_result"]
    assert (events[1]["event_id"], events[1]["is_error"]) == (interrupted["event_id"], False)
    detail = loader.get_event_detail(events[1]["event_id"])
    assert detail is not None and detail["output"] == "done\n"


def test_a_running_calls_event_keeps_its_place_and_its_inputs_when_the_text_grok_writes_later_joins_it(
    tmp_path: Path,
) -> None:
    lines = read_fixture_lines("narrated_tool")
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, lines[:3])
    loader = GrokTranscriptLoader.build_loader(agent_info)

    running_call = dict(loader.get_all_events()[1])
    append_transcript_lines(agent_info.agent_state_dir, lines[3:])
    events = loader.get_all_events()

    assert (running_call["text"], len(running_call["tool_calls"])) == ("", 1)
    assert [(event["type"], event.get("text")) for event in events] == [
        ("user_message", None),
        ("assistant_message", "STUB_NARRATION before the tool"),
        ("tool_result", None),
        ("assistant_message", "STUB_REPLY k=3: tool finished"),
    ]
    assert (events[1]["event_id"], events[1]["tool_calls"]) == (running_call["event_id"], running_call["tool_calls"])
    detail = loader.get_event_detail(events[1]["event_id"])
    assert detail is not None
    assert json.loads(detail["inputs_by_tool_call_id"]["call_stub_2"])["command"] == "sleep 8; echo slowtool-done"


def test_a_refused_call_reads_the_reason_the_guards_recorded_in_the_agents_state_dir(tmp_path: Path) -> None:
    lines = read_fixture_lines("guard_refused_call")
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, lines[:3])
    loader = GrokTranscriptLoader.build_loader(agent_info)
    assert len(loader.get_all_events()) == 2

    append_guard_refusal_lines(agent_info.agent_state_dir, read_fixture_lines("guard_refused_call_refusals"))
    append_transcript_lines(agent_info.agent_state_dir, lines[3:])
    result = loader.get_all_events()[2]

    detail = loader.get_event_detail(result["event_id"])
    assert detail is not None
    assert detail["output"].startswith("Blocked by a workspace guard: Do not wait with a foreground `sleep`")
    assert result["output_chars"] == len(detail["output"])


def test_a_refusal_file_with_no_line_for_the_call_leaves_it_with_no_result_and_no_reason(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "guard_refused_call")
    append_guard_refusal_lines(
        tmp_path / "state",
        [json.dumps({"session_id": "another-session", "tool_use_id": "call_stub_2", "reason": "not this call"})],
    )

    result = loader.get_all_events()[2]

    detail = loader.get_event_detail(result["event_id"])
    assert detail is not None and detail["output"] == "Grok gave no result for this call."


def test_a_refusal_file_that_cannot_be_read_leaves_the_transcript_read_as_it_is(tmp_path: Path) -> None:
    loader = _loader_over(tmp_path, "guard_refused_call")
    guard_refusals_path(tmp_path / "state").mkdir()

    events = loader.get_all_events()

    assert len(events) == 4
    detail = loader.get_event_detail(events[2]["event_id"])
    assert detail is not None and detail["output"] == "Grok gave no result for this call."


def test_the_watcher_emits_a_running_subagents_call_then_the_call_again_linked_once_its_result_lands(
    tmp_path: Path,
) -> None:
    running_lines = read_fixture_lines("foreground_subagent_running")
    lines = read_fixture_lines("foreground_subagent")
    assert lines[: len(running_lines)] == running_lines
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, lines[:1])
    emitted: queue.Queue[list[dict[str, Any]]] = queue.Queue()
    watcher = GrokSessionWatcher.build(agent_info, lambda _agent_id, events: emitted.put(events))
    watcher.start()
    try:
        append_transcript_lines(agent_info.agent_state_dir, running_lines[1:])
        running_events = emitted.get(timeout=10.0)
        append_transcript_lines(agent_info.agent_state_dir, lines[len(running_lines) :])
        ended_events = emitted.get(timeout=10.0)
    finally:
        watcher.stop()

    assert [(event["type"], watcher.is_main_session_event(event)) for event in running_events] == [
        ("user_message", True),
        ("assistant_message", True),
        ("user_message", False),
    ]
    running_call_event = running_events[1]
    assert "subagent_metadata" not in running_call_event["tool_calls"][0]
    # The linked call comes again under its own id, for the page to upgrade the card it holds.
    linked_call_event = ended_events[0]
    assert linked_call_event["event_id"] == running_call_event["event_id"]
    assert linked_call_event["tool_calls"][0]["subagent_metadata"]["session_id"] == _FOREGROUND_SUBAGENT_SESSION_ID
    assert [(event["type"], watcher.is_main_session_event(event)) for event in ended_events[1:]] == [
        ("tool_result", True),
        ("assistant_message", True),
        ("assistant_message", False),
    ]
    assert all(event["agent_id"] == agent_info.id for event in [*running_events, *ended_events])
    # The linked call's inputs are still read from the line that made the call.
    detail = watcher.get_event_detail(running_call_event["event_id"])
    assert detail is not None and json.loads(detail["inputs_by_tool_call_id"]["call_stub_2"])["description"] == (
        "stub subagent fg"
    )


def test_the_watcher_does_not_emit_the_backlog_it_started_on(tmp_path: Path) -> None:
    agent_info = build_agent_info(tmp_path / "state")
    append_transcript_lines(agent_info.agent_state_dir, read_fixture_lines("shell_call"))
    emitted: queue.Queue[list[dict[str, Any]]] = queue.Queue()
    watcher = GrokSessionWatcher.build(agent_info, lambda _agent_id, events: emitted.put(events))
    watcher.start()
    try:
        assert len(watcher.get_all_events()) == 4
        append_transcript_lines(agent_info.agent_state_dir, _lines([step_record("line-9-user", "user", "one more")]))
        events = emitted.get(timeout=10.0)
    finally:
        watcher.stop()

    assert [event["content"] for event in events] == ["one more"]


def test_the_watchers_queue_is_the_agents_outbox_which_types_it_once_the_agent_is_idle(tmp_path: Path) -> None:
    agent = ScriptedGrokAgent.build(tmp_path / "state")
    agent.start_turn()
    agent.outbox().send_or_hold("first", True)
    agent.outbox().send_or_hold("second", True)
    watcher = GrokSessionWatcher.build(build_agent_info(agent.state_dir), lambda _agent_id, _events: None)

    assert [entry["content"] for entry in watcher.get_queued_messages()] == ["first", "second"]
    assert watcher.get_queued_block() == "first\nsecond"

    typed = queue.Queue[str]()
    agent.on_typed = typed.put
    agent.start_turn()
    agent.outbox().start()
    try:
        agent.end_turn()
        assert [entry["content"] for entry in watcher.notify_idle()] in (["first", "second"], [])
        assert typed.get(timeout=10.0) == "first\nsecond"
    finally:
        agent.outbox().close()

    agent.start_turn()
    agent.outbox().send_or_hold("third", True)
    assert [entry["content"] for entry in watcher.get_queued_messages()] == ["third"]
    watcher.clear_queue()
    assert watcher.get_queued_messages() == []


def test_the_watcher_hands_the_sent_again_note_to_the_outbox(tmp_path: Path) -> None:
    agent = ScriptedGrokAgent.build(tmp_path / "state")
    agent.start_turn()
    agent.outbox().send_or_hold("held", True)
    agent.end_turn()
    agent.send_outcome = SendOutcome.RESENT
    watcher = GrokSessionWatcher.build(build_agent_info(agent.state_dir), lambda _agent_id, _events: None)
    noted: list[str] = []
    watcher.set_flush_hooks(lambda _text: True, lambda: True, lambda text, _sent_after: noted.append(text))

    agent.outbox().flush_automatically()

    assert noted == ["held"]


def test_the_turn_a_held_message_opens_is_emitted_only_once_the_message_has_left_the_queue(tmp_path: Path) -> None:
    agent = ScriptedGrokAgent.build(tmp_path / "state")
    agent_info = build_agent_info(agent.state_dir)
    emitted: list[tuple[list[str], list[dict[str, Any]]]] = []
    watcher = GrokSessionWatcher.build(
        agent_info,
        lambda _agent_id, events: emitted.append(([event["content"] for event in events], agent.published[-1])),
    )
    watcher.start()
    try:
        agent.start_turn()
        agent.outbox().send_or_hold("held", True)
        agent.end_turn()
        emitted_while_typing: list[int] = []

        def write_the_turn_as_grok_does(text: str) -> None:
            append_transcript_lines(agent.state_dir, _lines([step_record("line-1-user", "user", text)]))
            watcher._emit_cycle()
            emitted_while_typing.append(len(emitted))

        agent.on_typed = write_the_turn_as_grok_does

        agent.outbox().flush_automatically()
    finally:
        watcher.stop()

    assert emitted_while_typing == [0]
    assert emitted == [(["held"], [])]
