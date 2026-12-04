"""The chat transcript facade: one read API over a chat's segments and the switch chips between them."""

from datetime import datetime
from datetime import timezone
from typing import Any

import pytest

from imbue.chat.chat_transcript import AGENT_SWITCH_EVENT_TYPE
from imbue.chat.chat_transcript import ChatTranscript
from imbue.chat.chat_transcript import ChatTranscriptError
from imbue.chat.chat_transcript import RECURRENCE_START_FIELD
from imbue.chat.chat_transcript import TranscriptSegment
from imbue.chat.chat_transcript import agent_switch_event_id
from imbue.chat.chat_transcript import recurrence_membership_of_labels
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.mock_transcript_reader_test import ListTranscriptReader
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.models import RecurrenceMembership
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import recurrence_id_of_first_agent

_CHAT_ID = ChatId("agent-first")
_SWITCH_1 = agent_switch_event_id(_CHAT_ID, 1)
_SWITCH_2 = agent_switch_event_id(_CHAT_ID, 2)


def _ids(events: list[dict[str, Any]]) -> list[str]:
    return [event["event_id"] for event in events]


def _segment(
    agent_id: str,
    seq: int,
    recorded_event_count: int | None,
    harness: HarnessType,
    opening_message: tuple[str, str] | None = None,
    is_fresh_start: bool = False,
    recurrence: RecurrenceMembership | None = None,
    started_at: datetime | None = None,
) -> TranscriptSegment:
    is_archived = recorded_event_count is not None
    return TranscriptSegment(
        agent_id=agent_id,
        harness=harness,
        seq=seq,
        recorded_event_count=recorded_event_count,
        ended_at=datetime(2026, 9, 1, 12, seq, tzinfo=timezone.utc) if is_archived else None,
        opening_message_id=None if opening_message is None else opening_message[0],
        opening_message=None if opening_message is None else opening_message[1],
        is_fresh_start=is_fresh_start,
        recurrence=recurrence,
        started_at=started_at,
    )


class _LoadRecorder:
    """Hands out readers for archived segments and remembers which were asked for."""

    def __init__(self, reader_by_agent_id: dict[str, TranscriptReader]) -> None:
        self.reader_by_agent_id = reader_by_agent_id
        self.loaded: list[str] = []

    def __call__(self, segment: TranscriptSegment) -> TranscriptReader:
        self.loaded.append(segment.agent_id)
        return self.reader_by_agent_id[segment.agent_id]


def _three_segment_transcript() -> tuple[ChatTranscript, _LoadRecorder]:
    """first: a1 a2 a3 (archived, 3 recorded) | switch:1 (a fresh start) | second: b1 b2 (archived, 2 recorded) | switch:2 | third: c1 c2 c3 c4 (live)."""
    readers: dict[str, TranscriptReader] = {
        "agent-first": ListTranscriptReader(["a1", "a2", "a3"]),
        "agent-second": ListTranscriptReader(["b1", "b2"]),
    }
    loader = _LoadRecorder(readers)
    transcript = ChatTranscript.build(
        _CHAT_ID,
        (
            _segment("agent-first", 1, 3, HarnessType.CLAUDE),
            _segment("agent-second", 2, 2, HarnessType.CODEX, is_fresh_start=True),
            _segment("agent-third", 3, None, HarnessType.CLAUDE, opening_message=("m-3", "Carry on here")),
        ),
        {"agent-third": ListTranscriptReader(["c1", "c2", "c3", "c4"])},
        loader,
    )
    return transcript, loader


def test_a_single_segment_transcript_reads_as_its_one_agent_does() -> None:
    reader = ListTranscriptReader(["e1", "e2", "e3", "e4"])
    # The chat of one agent: its segment is the live one, and nothing is ever loaded (the
    # recorder holds no reader, so a load would raise).
    transcript = ChatTranscript.build(
        ChatId("agent-1"),
        (_segment("agent-1", 1, None, HarnessType.CLAUDE),),
        {"agent-1": reader},
        _LoadRecorder({}),
    )

    assert transcript.segments[0].agent_id == "agent-1"
    assert _ids(transcript.get_tail_events(2)) == ["e3", "e4"]
    assert _ids(transcript.get_backfill_events("e3", 5)) == ["e1", "e2"]
    assert _ids(transcript.get_forward_events("e2", 1)) == ["e3"]
    assert transcript.get_backfill_events("missing", 5) == []
    assert transcript.get_forward_events("missing", 5) == []
    assert _ids(transcript.get_events_at_offset(1, 2)) == ["e2", "e3"]
    assert transcript.get_event_offset("e4") == 3
    assert transcript.get_event_offset("missing") == -1
    assert transcript.get_total_event_count() == 4
    assert transcript.get_event_detail("e2") == {"tool_input": "e2"}
    assert transcript.get_event_detail("missing") is None


def test_a_transcript_needs_at_least_one_segment() -> None:
    with pytest.raises(ChatTranscriptError):
        ChatTranscript.build(_CHAT_ID, (), {}, lambda _segment: ListTranscriptReader([]))


def test_totals_and_offsets_come_from_the_recorded_counts_without_loading() -> None:
    transcript, loader = _three_segment_transcript()

    # 3 + 1 (switch) + 2 + 1 (switch) + 4.
    assert transcript.get_total_event_count() == 11
    assert transcript.get_event_offset("c1") == 7
    assert transcript.get_event_offset(_SWITCH_2) == 6
    assert transcript.get_event_offset(_SWITCH_1) == 3
    assert loader.loaded == []


def test_the_tail_crosses_into_earlier_segments_with_the_switch_chips_between() -> None:
    transcript, loader = _three_segment_transcript()

    assert _ids(transcript.get_tail_events(3)) == ["c2", "c3", "c4"]
    assert loader.loaded == []

    tail = transcript.get_tail_events(8)
    assert _ids(tail) == [_SWITCH_1, "b1", "b2", _SWITCH_2, "c1", "c2", "c3", "c4"]
    # The eighth event is the first chip, which needs no segment behind it.
    assert loader.loaded == ["agent-second"]
    assert _ids(transcript.get_tail_events(9)) == ["a3", _SWITCH_1, "b1", "b2", _SWITCH_2, "c1", "c2", "c3", "c4"]
    assert loader.loaded == ["agent-second", "agent-first"]
    switch = next(event for event in tail if event["event_id"] == _SWITCH_2)
    assert switch["type"] == AGENT_SWITCH_EVENT_TYPE
    assert (switch["from_agent_id"], switch["to_agent_id"]) == ("agent-second", "agent-third")
    assert (switch["from_harness"], switch["to_harness"]) == ("codex", "claude")
    assert switch["agent_id"] == "agent-third"
    assert switch["seq"] == 2
    assert switch["timestamp"] == "2026-09-01T12:02:00+00:00"
    # The chip before a segment carries the message the user switched to it with; the earlier
    # switch delivered its message as a turn, so its chip has none.
    assert (switch["message_id"], switch["message"], switch["is_fresh_start"]) == ("m-3", "Carry on here", False)
    first_switch = next(event for event in tail if event["event_id"] == _SWITCH_1)
    assert (first_switch["message_id"], first_switch["message"], first_switch["is_fresh_start"]) == (None, None, True)


def test_a_backfill_pages_across_segments_and_from_a_switch_chip() -> None:
    transcript, _loader = _three_segment_transcript()

    assert _ids(transcript.get_backfill_events("c2", 2)) == [_SWITCH_2, "c1"]
    assert _ids(transcript.get_backfill_events("c1", 3)) == ["b1", "b2", _SWITCH_2]
    assert _ids(transcript.get_backfill_events(_SWITCH_2, 3)) == [_SWITCH_1, "b1", "b2"]
    assert _ids(transcript.get_backfill_events("b1", 10)) == ["a1", "a2", "a3", _SWITCH_1]
    assert transcript.get_backfill_events("a1", 5) == []
    assert transcript.get_backfill_events("missing", 5) == []


def test_a_forward_read_pages_across_segments_and_from_a_switch_chip() -> None:
    transcript, _loader = _three_segment_transcript()

    assert _ids(transcript.get_forward_events("a2", 3)) == ["a3", _SWITCH_1, "b1"]
    assert _ids(transcript.get_forward_events(_SWITCH_1, 4)) == ["b1", "b2", _SWITCH_2, "c1"]
    assert _ids(transcript.get_forward_events("b2", 10)) == [_SWITCH_2, "c1", "c2", "c3", "c4"]
    assert transcript.get_forward_events("c4", 5) == []
    assert transcript.get_forward_events("missing", 5) == []


def test_a_jump_to_an_offset_lands_in_the_right_segment_and_pages_onward() -> None:
    transcript, loader = _three_segment_transcript()

    assert _ids(transcript.get_events_at_offset(7, 2)) == ["c1", "c2"]
    assert loader.loaded == []
    assert _ids(transcript.get_events_at_offset(2, 5)) == ["a3", _SWITCH_1, "b1", "b2", _SWITCH_2]
    assert _ids(transcript.get_events_at_offset(3, 2)) == [_SWITCH_1, "b1"]
    assert _ids(transcript.get_events_at_offset(0, 20)) == [
        "a1",
        "a2",
        "a3",
        _SWITCH_1,
        "b1",
        "b2",
        _SWITCH_2,
        "c1",
        "c2",
        "c3",
        "c4",
    ]
    assert transcript.get_events_at_offset(11, 3) == []


def test_offsets_and_details_resolve_by_segment_and_a_chip_has_no_detail() -> None:
    transcript, loader = _three_segment_transcript()

    assert transcript.get_event_offset("b2") == 5
    assert loader.loaded == ["agent-second"]
    assert transcript.get_event_offset("a1") == 0
    assert transcript.get_event_detail("a2") == {"tool_input": "a2"}
    assert transcript.get_event_detail("c3") == {"tool_input": "c3"}
    assert transcript.get_event_detail(_SWITCH_1) is None
    assert transcript.get_event_detail("missing") is None
    # A miss loads every segment once and no more.
    assert loader.loaded == ["agent-second", "agent-first"]


def test_a_loaded_segments_parsed_count_wins_over_a_stale_recorded_one() -> None:
    readers: dict[str, TranscriptReader] = {"agent-first": ListTranscriptReader(["a1", "a2"])}
    transcript = ChatTranscript.build(
        _CHAT_ID,
        (_segment("agent-first", 1, 5, HarnessType.CLAUDE), _segment("agent-second", 2, None, HarnessType.CODEX)),
        {"agent-second": ListTranscriptReader(["b1"])},
        _LoadRecorder(readers),
    )
    assert transcript.get_total_event_count() == 7
    # Loading the segment (a backfill past the live one) corrects the total to the parsed length.
    assert _ids(transcript.get_backfill_events("b1", 5)) == ["a1", "a2", _SWITCH_1]
    assert transcript.get_total_event_count() == 4


_RECURRENCE_A = RecurrenceMembership(recurrence_id=recurrence_id_of_first_agent("agent-first"), recurrence_seq=1)
_RECURRENCE_B = RecurrenceMembership(recurrence_id=recurrence_id_of_first_agent("agent-second"), recurrence_seq=2)


def _started_at(seq: int) -> datetime:
    return datetime(2026, 9, 1, 11, seq, tzinfo=timezone.utc)


def _switches(segments: tuple[TranscriptSegment, ...]) -> list[dict[str, Any]]:
    """Every switch chip of a chat of these segments, each segment one event long, read from its tail."""
    readers: dict[str, TranscriptReader] = {
        segment.agent_id: ListTranscriptReader([f"{segment.agent_id}-event"]) for segment in segments
    }
    transcript = ChatTranscript.build(_CHAT_ID, segments, readers, _LoadRecorder({}))
    return [
        event
        for event in transcript.get_tail_events(2 * len(segments))
        if event.get("type") == AGENT_SWITCH_EVENT_TYPE
    ]


def test_a_switch_into_another_recurrence_carries_its_number_and_start_time() -> None:
    switch_1, switch_2 = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment("agent-a2", 2, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(2)),
            _segment(
                "agent-second",
                3,
                None,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=_RECURRENCE_B,
                started_at=_started_at(3),
            ),
        )
    )

    assert RECURRENCE_START_FIELD not in switch_1
    assert switch_2[RECURRENCE_START_FIELD] == {"recurrence": 2, "started_at": "2026-09-01T11:03:00+00:00"}


def test_a_divider_shows_its_agents_label_number_however_many_recurrences_the_chat_lists() -> None:
    """The kept recurrences of a pruned chat are numbered 5, 6 and 9: each divider keeps its label's number."""
    into_6, into_9 = _switches(
        tuple(
            _segment(
                f"agent-{number}",
                seq,
                1 if seq < 3 else None,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=RecurrenceMembership(
                    recurrence_id=recurrence_id_of_first_agent(f"agent-{number}"), recurrence_seq=number
                ),
                started_at=_started_at(seq),
            )
            for seq, number in ((1, 5), (2, 6), (3, 9))
        )
    )

    assert into_6[RECURRENCE_START_FIELD] == {"recurrence": 6, "started_at": "2026-09-01T11:02:00+00:00"}
    assert into_9[RECURRENCE_START_FIELD] == {"recurrence": 9, "started_at": "2026-09-01T11:03:00+00:00"}


def test_a_switch_inside_a_recurrence_carries_no_divider_whatever_its_kind() -> None:
    handoff, fresh_start, into_a_room = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment(
                "agent-handoff",
                2,
                1,
                HarnessType.CODEX,
                opening_message=("m-2", "Carry on"),
                recurrence=_RECURRENCE_A,
                started_at=_started_at(2),
            ),
            _segment(
                "agent-fresh",
                3,
                1,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=_RECURRENCE_A,
                started_at=_started_at(3),
            ),
            _segment(
                "agent-room",
                4,
                None,
                HarnessType.ROOM,
                is_fresh_start=True,
                recurrence=_RECURRENCE_A,
                started_at=_started_at(4),
            ),
        )
    )

    assert (handoff["message"], fresh_start["is_fresh_start"], into_a_room["to_harness"]) == ("Carry on", True, "room")
    assert [RECURRENCE_START_FIELD in switch for switch in (handoff, fresh_start, into_a_room)] == [
        False,
        False,
        False,
    ]


def test_an_agent_with_no_recurrence_draws_nothing_and_the_next_recurrence_still_draws() -> None:
    into_no_id, into_b = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment("agent-unlabelled", 2, 1, HarnessType.CLAUDE, is_fresh_start=True, started_at=_started_at(2)),
            _segment(
                "agent-second",
                3,
                None,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=_RECURRENCE_B,
                started_at=_started_at(3),
            ),
        )
    )

    assert RECURRENCE_START_FIELD not in into_no_id
    assert into_b[RECURRENCE_START_FIELD] == {"recurrence": 2, "started_at": "2026-09-01T11:03:00+00:00"}


def test_an_agent_with_no_recurrence_belongs_to_the_one_before_it() -> None:
    into_no_id, back_into_a = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment("agent-unlabelled", 2, 1, HarnessType.CODEX, started_at=_started_at(2)),
            _segment("agent-a3", 3, None, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(3)),
        )
    )

    assert RECURRENCE_START_FIELD not in into_no_id
    assert RECURRENCE_START_FIELD not in back_into_a


def test_a_chat_with_no_recurrence_ids_has_exactly_todays_switches() -> None:
    handoff, fresh_start = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, started_at=_started_at(1)),
            _segment(
                "agent-second", 2, 1, HarnessType.CODEX, opening_message=("m-2", "Carry on"), started_at=_started_at(2)
            ),
            _segment("agent-third", 3, None, HarnessType.CLAUDE, is_fresh_start=True, started_at=_started_at(3)),
        )
    )

    assert handoff == {
        "type": "agent_switch",
        "event_id": "agent-first:switch:1",
        "timestamp": "2026-09-01T12:01:00+00:00",
        "source": "chat",
        "agent_id": "agent-second",
        "from_agent_id": "agent-first",
        "to_agent_id": "agent-second",
        "from_harness": "claude",
        "to_harness": "codex",
        "seq": 1,
        "message_id": "m-2",
        "message": "Carry on",
        "is_fresh_start": False,
    }
    assert fresh_start == {
        "type": "agent_switch",
        "event_id": "agent-first:switch:2",
        "timestamp": "2026-09-01T12:02:00+00:00",
        "source": "chat",
        "agent_id": "agent-third",
        "from_agent_id": "agent-second",
        "to_agent_id": "agent-third",
        "from_harness": "codex",
        "to_harness": "claude",
        "seq": 2,
        "message_id": None,
        "message": None,
        "is_fresh_start": True,
    }


def test_the_first_recurrence_after_agents_with_no_id_draws_its_divider() -> None:
    between_unlabelled, into_b = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, started_at=_started_at(1)),
            _segment("agent-unlabelled", 2, 1, HarnessType.CLAUDE, is_fresh_start=True, started_at=_started_at(2)),
            _segment(
                "agent-second",
                3,
                None,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=_RECURRENCE_B,
                started_at=_started_at(3),
            ),
        )
    )

    assert RECURRENCE_START_FIELD not in between_unlabelled
    assert into_b[RECURRENCE_START_FIELD] == {"recurrence": 2, "started_at": "2026-09-01T11:03:00+00:00"}


@pytest.mark.parametrize(
    "labels",
    [
        {"recurrence_id": "agent-not-a-recurrence", "recurrence_seq": "2"},
        {"recurrence_id": "recurrence-", "recurrence_seq": "2"},
        {"recurrence_id": "recurrence-agent-second", "recurrence_seq": "0"},
        {"recurrence_id": "recurrence-agent-second", "recurrence_seq": "two"},
        {"recurrence_id": "recurrence-agent-second"},
    ],
)
def test_recurrence_labels_that_do_not_read_are_read_as_none_and_logged(
    labels: dict[str, str], loguru_records: list[str]
) -> None:
    unreadable = recurrence_membership_of_labels("agent-unreadable", labels)
    readable = recurrence_membership_of_labels(
        "agent-second", {"recurrence_id": "recurrence-agent-second", "recurrence_seq": "2"}
    )
    into_unreadable, into_b = _switches(
        (
            _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment("agent-unreadable", 2, 1, HarnessType.CLAUDE, recurrence=unreadable, started_at=_started_at(2)),
            _segment("agent-second", 3, None, HarnessType.CLAUDE, recurrence=readable, started_at=_started_at(3)),
        )
    )

    assert (unreadable, readable) == (None, _RECURRENCE_B)
    assert [record for record in loguru_records if record.startswith("WARNING") and "agent-unreadable" in record]
    assert RECURRENCE_START_FIELD not in into_unreadable
    assert into_b[RECURRENCE_START_FIELD] == {"recurrence": 2, "started_at": "2026-09-01T11:03:00+00:00"}


def test_an_agent_with_no_recurrence_label_is_in_no_recurrence_and_logs_nothing(loguru_records: list[str]) -> None:
    assert recurrence_membership_of_labels("agent-plain", {"chat_id": "agent-first"}) is None
    assert not [record for record in loguru_records if "agent-plain" in record]


def test_every_read_returns_the_same_switch_with_its_divider() -> None:
    transcript = ChatTranscript.build(
        _CHAT_ID,
        (
            _segment("agent-first", 1, 3, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
            _segment(
                "agent-second",
                2,
                None,
                HarnessType.CLAUDE,
                is_fresh_start=True,
                recurrence=_RECURRENCE_B,
                started_at=_started_at(2),
            ),
        ),
        {"agent-second": ListTranscriptReader(["b1", "b2"])},
        _LoadRecorder({"agent-first": ListTranscriptReader(["a1", "a2", "a3"])}),
    )

    reads = [
        transcript.get_tail_events(3)[0],
        transcript.get_backfill_events("b1", 1)[0],
        transcript.get_forward_events("a3", 1)[0],
        transcript.get_events_at_offset(3, 1)[0],
    ]

    assert [read["event_id"] for read in reads] == [_SWITCH_1] * 4
    assert reads[0][RECURRENCE_START_FIELD] == {"recurrence": 2, "started_at": "2026-09-01T11:02:00+00:00"}
    assert all(read == reads[0] for read in reads)


def test_an_agent_that_begins_a_recurrence_with_no_start_time_cannot_be_read() -> None:
    with pytest.raises(ChatTranscriptError, match="agent-second"):
        _switches(
            (
                _segment("agent-first", 1, 1, HarnessType.CLAUDE, recurrence=_RECURRENCE_A, started_at=_started_at(1)),
                _segment("agent-second", 2, None, HarnessType.CLAUDE, recurrence=_RECURRENCE_B),
            )
        )
