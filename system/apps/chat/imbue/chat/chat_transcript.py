"""A chat's transcript as the read routes see it: the segments of its agents, in order.

A chat is a sequence of agent transcripts (``docs/system/blueprint/chat-agent-split/`` 4.7).
The read routes (``/api/chats/<chat_id>/events`` and the event detail) read through this
facade rather than through one agent's watcher. Between two segments sits one synthesized
``agent_switch`` event, the chip that says which agent the chat moved to, carrying the message
the user switched with when the handoff folded it into the successor's prompt.

Offsets and totals are chat-global. An archived segment's length is the count recorded on the
chat record when its agent was archived, so the total and any offset are known without loading
anything; a segment's body loads on the first read that reaches into it (a backfill past the
live segment's start, a jump to an offset inside it, a cursor or detail fetch for an event the
live segment does not hold), through the loader the caller supplies, which caches it for the
chat's life. Once a segment is loaded its parsed count wins over the recorded one, so the two
never disagree within one transcript.
"""

from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field
from pydantic import ValidationError

from imbue.chat.harnesses.event_images import EventImage
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.session_watcher import TranscriptReader
from imbue.chat.models import RecurrenceMembership
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import RECURRENCE_ID_LABEL_KEY
from imbue.chat.primitives import RECURRENCE_SEQ_LABEL_KEY
from imbue.chat.primitives import RecurrenceId
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

logger = _loguru_logger

# The chat-level event between two segments: not a harness ``special`` kind, since no harness
# emits it. Its id is derived (never random) from the chat and the retiring agent's sequence
# number, the event-id rule of ``harnesses/events``, so it is stable across reloads.
AGENT_SWITCH_EVENT_TYPE: Final[str] = "agent_switch"
AGENT_SWITCH_SOURCE: Final[str] = "chat"
# The switch chip's field that marks where a recurrence begins, which the page draws as a divider (spec 10.1).
RECURRENCE_START_FIELD: Final[str] = "recurrence_start"


class ChatTranscriptError(RuntimeError):
    """A read the transcript cannot answer with the segments it has."""


class TranscriptSegment(FrozenModel):
    """One agent's part of a chat's transcript."""

    agent_id: str = Field(description="The agent whose transcript this segment is")
    harness: HarnessType = Field(description="The harness that agent runs")
    seq: int = Field(ge=1, description="The agent's 1-based position in the chat")
    recorded_event_count: int | None = Field(
        description="The segment's length as recorded when its agent was archived; None for the live segment"
    )
    ended_at: datetime | None = Field(description="When its agent was archived; None for the live segment")
    opening_message_id: str | None = Field(
        default=None,
        description="The send-time id of the message the user switched to this agent with, if one was folded into its prompt",
    )
    opening_message: str | None = Field(
        default=None, description="That message's text, which the switch marker before this segment carries"
    )
    is_fresh_start: bool = Field(
        default=False,
        description="Whether the switch to this segment was a fresh start: no summary asked for, no prompt delivered",
    )
    recurrence: RecurrenceMembership | None = Field(
        default=None, description="The recurrence the agent's labels name; None for an agent that carries none"
    )
    started_at: datetime | None = Field(
        default=None, description="When the agent's entry in the chat's record began; None for a chat with no record"
    )


class RecurrenceStart(FrozenModel):
    """The divider a switch carries into the first agent of a recurrence."""

    recurrence: int = Field(ge=1, description="The recurrence's number, its first agent's ``recurrence_seq`` label")
    started_at: datetime = Field(description="When that agent's entry in the chat's record began")


class _EventPosition(FrozenModel):
    """Where an event id sits in the chat: inside a segment, or as the switch marker after one."""

    segment_index: int = Field(ge=0, description="The segment holding the event, or the one the marker follows")
    local_offset: int | None = Field(
        description="The event's index within its segment; None for the switch marker after the segment"
    )


@pure
def agent_switch_event_id(chat_id: ChatId, retiring_seq: int) -> str:
    return f"{chat_id}:switch:{retiring_seq}"


class SwitchInRead(FrozenModel):
    """Where a chat's read holds a switch: its successor's segment, and the marker that begins that segment."""

    successor_index: int = Field(ge=0, description="The index of the successor's segment in the read")
    marker_event_id: str | None = Field(
        description="The id of the marker before the successor's segment; None when that segment begins the read, "
        "which then holds no event of the switch"
    )


@pure
def switch_event_id(chat_id: ChatId, segment_seqs: Sequence[int], retiring_seq: int) -> str | None:
    """The id of the marker that begins the segment of the agent after ``retiring_seq`` in a read whose segments carry
    ``segment_seqs``, whether or not the read holds that agent's segment yet; None when no segment comes before it,
    which then begins the read. A marker needs a segment before it, whether or not that segment is the retiring
    entry's (spec section 10.1)."""
    if not any(seq <= retiring_seq for seq in segment_seqs):
        return None
    return agent_switch_event_id(chat_id, retiring_seq)


@pure
def switch_in_read(chat_id: ChatId, segment_seqs: Sequence[int], retiring_seq: int) -> SwitchInRead | None:
    """Where a read whose segments carry ``segment_seqs``, in order, holds the switch that retired ``retiring_seq``;
    None when no segment is its successor's."""
    for index, seq in enumerate(segment_seqs):
        if seq == retiring_seq + 1:
            return SwitchInRead(
                successor_index=index, marker_event_id=switch_event_id(chat_id, segment_seqs, retiring_seq)
            )
    return None


@pure
def _switch_into_event_id(chat_id: ChatId, successor: TranscriptSegment) -> str:
    """The id of the marker that begins ``successor``'s segment: that of the switch into it, which retired the entry
    before it on the record (a record's seqs count up from 1), whether or not mngr still lists that entry's agent."""
    return agent_switch_event_id(chat_id, successor.seq - 1)


def recurrence_membership_of_labels(agent_id: str, labels: Mapping[str, str]) -> RecurrenceMembership | None:
    """The recurrence an agent's ``recurrence_id`` and ``recurrence_seq`` labels name; None for an agent without
    ``recurrence_id``.

    Labels that name no recurrence, or no number for it, are logged and read as none: a label must never fail a read.
    """
    if RECURRENCE_ID_LABEL_KEY not in labels:
        return None
    try:
        return RecurrenceMembership.model_validate(
            {
                "recurrence_id": labels[RECURRENCE_ID_LABEL_KEY],
                "recurrence_seq": labels.get(RECURRENCE_SEQ_LABEL_KEY),
            }
        )
    except ValidationError as e:
        logger.warning("Agent {}'s recurrence labels do not read, so it is taken as in no recurrence: {}", agent_id, e)
        return None


@pure
def carried_recurrence_ids(memberships: Sequence[RecurrenceMembership | None]) -> tuple[RecurrenceId | None, ...]:
    """The recurrence each of a chat's agents belongs to, given the agents' memberships in the chat's order: an
    agent's own id, or, for an agent that carries none, the id carried forward from the agents before it, which is
    None until one of them carries an id (spec 10.1).

    A recurrence begins at an agent whose id here differs from that of the agent before it, a "none" before it
    included. Everything that asks where a recurrence begins, or which one a chat is on, reads it from here.
    """
    carried: RecurrenceId | None = None
    carried_ids: list[RecurrenceId | None] = []
    for membership in memberships:
        if membership is not None:
            carried = membership.recurrence_id
        carried_ids.append(carried)
    return tuple(carried_ids)


@pure
def recurrence_start_of_switch(segments: Sequence[TranscriptSegment], retiring_index: int) -> RecurrenceStart | None:
    """The divider of the switch after ``segments[retiring_index]``, or None where no recurrence begins: the
    successor begins one when the recurrence it belongs to is not the retiring agent's (``carried_recurrence_ids``).
    """
    carried = carried_recurrence_ids([segment.recurrence for segment in segments[: retiring_index + 2]])
    successor = segments[retiring_index + 1]
    if successor.recurrence is None or carried[-1] == carried[-2]:
        return None
    if successor.started_at is None:
        raise ChatTranscriptError(f"agent {successor.agent_id} begins a recurrence but has no start time")
    return RecurrenceStart(recurrence=successor.recurrence.recurrence_seq, started_at=successor.started_at)


@pure
def agent_switch_event(
    chat_id: ChatId,
    retiring: TranscriptSegment,
    successor: TranscriptSegment,
    recurrence_start: RecurrenceStart | None = None,
) -> dict[str, Any]:
    """The chip between two segments: the chat moved from one agent to the next.

    It carries the message the user switched with, when the handoff folded that message into
    the successor's prompt: the page shows it as the successor's opening turn, since no event of
    the successor's own holds it. It also says whether the switch was a fresh start, which asked
    for no summary and delivered no prompt, and, only where a recurrence begins, its divider.
    """
    event: dict[str, Any] = {
        "type": AGENT_SWITCH_EVENT_TYPE,
        "event_id": _switch_into_event_id(chat_id, successor),
        "timestamp": retiring.ended_at.isoformat() if retiring.ended_at is not None else "",
        "source": AGENT_SWITCH_SOURCE,
        "agent_id": successor.agent_id,
        "from_agent_id": retiring.agent_id,
        "to_agent_id": successor.agent_id,
        "from_harness": retiring.harness.value,
        "to_harness": successor.harness.value,
        "seq": retiring.seq,
        "message_id": successor.opening_message_id,
        "message": successor.opening_message,
        "is_fresh_start": successor.is_fresh_start,
    }
    if recurrence_start is not None:
        event[RECURRENCE_START_FIELD] = {
            "recurrence": recurrence_start.recurrence,
            "started_at": recurrence_start.started_at.isoformat(),
        }
    return event


class ChatTranscript:
    """The transcript of one chat, read segment by segment with the switch chips between them.

    Built per request over the segments the manager names; the readers it loads are the
    caller's to cache (``load_segment`` is expected to return the same reader for the same
    segment on a later request), so this holds nothing across requests.
    """

    _chat_id: ChatId
    _segments: tuple[TranscriptSegment, ...]
    _reader_by_index: dict[int, TranscriptReader]
    _load_segment: Callable[[TranscriptSegment], TranscriptReader]

    @classmethod
    def build(
        cls,
        chat_id: ChatId,
        segments: tuple[TranscriptSegment, ...],
        # The readers already resident, by agent id: the live segment's watcher, and any
        # archived segment an earlier read loaded.
        reader_by_agent_id: Mapping[str, TranscriptReader],
        load_segment: Callable[[TranscriptSegment], TranscriptReader],
    ) -> "ChatTranscript":
        if not segments:
            raise ChatTranscriptError("a chat transcript needs at least one segment")
        transcript = cls.__new__(cls)
        transcript._chat_id = chat_id
        transcript._segments = segments
        transcript._reader_by_index = {
            index: reader_by_agent_id[segment.agent_id]
            for index, segment in enumerate(segments)
            if segment.agent_id in reader_by_agent_id
        }
        transcript._load_segment = load_segment
        return transcript

    @property
    def segments(self) -> tuple[TranscriptSegment, ...]:
        return self._segments

    # Segments and their lengths.

    def _reader(self, index: int) -> TranscriptReader:
        """The segment's reader, loading it on first use."""
        existing = self._reader_by_index.get(index)
        if existing is not None:
            return existing
        segment = self._segments[index]
        reader = self._load_segment(segment)
        self._reader_by_index[index] = reader
        if segment.recorded_event_count is not None:
            parsed = reader.get_total_event_count()
            if parsed != segment.recorded_event_count:
                logger.warning(
                    "Chat {}: agent {}'s segment holds {} events but its record says {}; the parsed count wins",
                    self._chat_id,
                    segment.agent_id,
                    parsed,
                    segment.recorded_event_count,
                )
        self._warn_on_repeated_event_ids(index, reader)
        return reader

    def _warn_on_repeated_event_ids(self, index: int, reader: TranscriptReader) -> None:
        """Event ids are stable per harness but only unique per agent; a repeat across segments
        would make a cursor ambiguous, so it is worth a line in the log (the earlier segment's
        event wins in every lookup)."""
        own_ids = {event["event_id"] for event in reader.get_all_events()}
        for other_index, other in self._reader_by_index.items():
            if other_index == index:
                continue
            repeated = own_ids.intersection(event["event_id"] for event in other.get_all_events())
            if repeated:
                logger.warning(
                    "Chat {}: agents {} and {} share {} event id(s), e.g. {}",
                    self._chat_id,
                    self._segments[min(index, other_index)].agent_id,
                    self._segments[max(index, other_index)].agent_id,
                    len(repeated),
                    sorted(repeated)[0],
                )

    def _count(self, index: int) -> int:
        """The segment's length: parsed once loaded, else as recorded, else loaded to find out."""
        reader = self._reader_by_index.get(index)
        if reader is not None:
            return reader.get_total_event_count()
        recorded = self._segments[index].recorded_event_count
        if recorded is not None:
            return recorded
        return self._reader(index).get_total_event_count()

    def _segment_start(self, index: int) -> int:
        """The chat-global offset of the segment's first event: every earlier segment plus the marker after each."""
        return sum(self._count(earlier) + 1 for earlier in range(index))

    def _marker(self, index: int) -> dict[str, Any]:
        return agent_switch_event(
            self._chat_id,
            self._segments[index],
            self._segments[index + 1],
            recurrence_start_of_switch(self._segments, index),
        )

    def _locate(self, event_id: str) -> _EventPosition | None:
        """Where an event id sits, or None when no segment holds it.

        The markers first (they need no loading), then the loaded segments oldest first (so
        a repeated id resolves to the earlier segment), then the unloaded ones newest first
        (a cursor is most often near the tail, and each miss costs a load).
        """
        for index in range(len(self._segments) - 1):
            if event_id == _switch_into_event_id(self._chat_id, self._segments[index + 1]):
                return _EventPosition(segment_index=index, local_offset=None)
        for index in sorted(self._reader_by_index):
            local_offset = self._reader_by_index[index].get_event_offset(event_id)
            if local_offset >= 0:
                return _EventPosition(segment_index=index, local_offset=local_offset)
        for index in reversed(range(len(self._segments))):
            if index in self._reader_by_index:
                continue
            local_offset = self._reader(index).get_event_offset(event_id)
            if local_offset >= 0:
                return _EventPosition(segment_index=index, local_offset=local_offset)
        return None

    # The read API.

    def get_tail_events(self, limit: int) -> list[dict[str, Any]]:
        """The newest ``limit`` events of the chat, crossing into earlier segments when the live one is short."""
        collected: list[dict[str, Any]] = []
        remaining = limit
        for index in reversed(range(len(self._segments))):
            if remaining <= 0:
                break
            events = self._reader(index).get_tail_events(remaining)
            collected = events + collected
            remaining -= len(events)
            if remaining > 0 and index > 0:
                collected = [self._marker(index - 1)] + collected
                remaining -= 1
        return collected

    def get_backfill_events(self, before_event_id: str, limit: int) -> list[dict[str, Any]]:
        """Up to ``limit`` events immediately preceding ``before_event_id``, crossing segment boundaries."""
        position = self._locate(before_event_id)
        if position is None:
            return []
        collected: list[dict[str, Any]] = []
        remaining = limit
        if position.local_offset is None:
            # The cursor is the marker after the segment: everything before it is that
            # segment's tail onward.
            index = position.segment_index
        else:
            events = self._reader(position.segment_index).get_backfill_events(before_event_id, remaining)
            collected = events
            remaining -= len(events)
            if remaining > 0 and position.segment_index > 0:
                collected = [self._marker(position.segment_index - 1)] + collected
                remaining -= 1
            index = position.segment_index - 1
        while remaining > 0 and index >= 0:
            events = self._reader(index).get_tail_events(remaining)
            collected = events + collected
            remaining -= len(events)
            if remaining > 0 and index > 0:
                collected = [self._marker(index - 1)] + collected
                remaining -= 1
            index -= 1
        return collected

    def get_forward_events(self, after_event_id: str, limit: int) -> list[dict[str, Any]]:
        """Up to ``limit`` events immediately following ``after_event_id``, crossing segment boundaries."""
        position = self._locate(after_event_id)
        if position is None:
            return []
        collected: list[dict[str, Any]] = []
        remaining = limit
        if position.local_offset is None:
            # The cursor is the marker after the segment: what follows is the next segment.
            index = position.segment_index + 1
        else:
            events = self._reader(position.segment_index).get_forward_events(after_event_id, remaining)
            collected.extend(events)
            remaining -= len(events)
            if remaining > 0 and position.segment_index + 1 < len(self._segments):
                collected.append(self._marker(position.segment_index))
                remaining -= 1
            index = position.segment_index + 1
        while remaining > 0 and index < len(self._segments):
            events = self._reader(index).get_events_at_offset(0, remaining)
            collected.extend(events)
            remaining -= len(events)
            if remaining > 0 and index + 1 < len(self._segments):
                collected.append(self._marker(index))
                remaining -= 1
            index += 1
        return collected

    def get_events_at_offset(self, offset: int, limit: int) -> list[dict[str, Any]]:
        """``limit`` events starting at ``offset`` from the chat's beginning, crossing segment boundaries."""
        collected: list[dict[str, Any]] = []
        remaining = limit
        position = max(0, offset)
        for index in range(len(self._segments)):
            if remaining <= 0:
                break
            count = self._count(index)
            if position < count:
                events = self._reader(index).get_events_at_offset(position, remaining)
                collected.extend(events)
                remaining -= len(events)
                position = 0
            else:
                position -= count
            if remaining <= 0 or index + 1 >= len(self._segments):
                continue
            # The marker slot between this segment and the next.
            if position == 0:
                collected.append(self._marker(index))
                remaining -= 1
            else:
                position -= 1
        return collected

    def get_event_offset(self, event_id: str) -> int:
        """The index of ``event_id`` in the whole chat, or -1 when it is not present."""
        position = self._locate(event_id)
        if position is None:
            return -1
        if position.local_offset is None:
            return self._segment_start(position.segment_index) + self._count(position.segment_index)
        return self._segment_start(position.segment_index) + position.local_offset

    def is_history_missing(self) -> bool:
        """Whether a segment read so far reports history that existed and is gone; unread segments are not loaded to ask."""
        return any(reader.is_history_missing() for reader in self._reader_by_index.values())

    def get_switch_offset(self, retiring_seq: int) -> int:
        """Where the switch that retired ``retiring_seq`` begins in the whole chat: at the marker that begins its
        successor's segment, or at that segment's first event when no segment comes before it to make a marker; -1
        when no segment is the successor's."""
        found = switch_in_read(self._chat_id, tuple(segment.seq for segment in self._segments), retiring_seq)
        if found is None:
            return -1
        if found.marker_event_id is None:
            return 0
        return self._segment_start(found.successor_index) - 1

    def get_total_event_count(self) -> int:
        """How many events the whole chat holds, the switch markers included."""
        last = len(self._segments) - 1
        return self._segment_start(last) + self._count(last)

    def get_event_detail(self, event_id: str) -> dict[str, Any] | None:
        """The full deferred payloads for one event, from the segment that holds it; a switch marker has none."""
        position = self._locate(event_id)
        if position is None or position.local_offset is None:
            return None
        return self._reader(position.segment_index).get_event_detail(event_id)

    def get_event_image(self, event_id: str, index: int) -> EventImage | None:
        """Image ``index`` of a tool result, from the segment that holds it; a switch marker has none."""
        position = self._locate(event_id)
        if position is None or position.local_offset is None:
            return None
        return self._reader(position.segment_index).get_event_image(event_id, index)
