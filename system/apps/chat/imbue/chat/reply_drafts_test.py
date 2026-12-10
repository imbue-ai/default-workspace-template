import time
from collections.abc import Callable
from typing import Any

from imbue.chat.harnesses.session_watcher import ReplyDraft
from imbue.chat.harnesses.session_watcher import ReplyDraftSources
from imbue.chat.harnesses.session_watcher import StreamedReply
from imbue.chat.reply_drafts import REPLY_DRAFT_EVENT_TYPE
from imbue.chat.reply_drafts import REPLY_DRAFT_IDLE_INTERVAL_SECONDS
from imbue.chat.reply_drafts import ReplyDraftPublisher
from imbue.chat.reply_drafts import ReplyDraftReader


class _ScriptedDraftReader:
    """Answers each read with the next draft of its script, reading both of its sources first."""

    def __init__(self, drafts: list[ReplyDraft | None]) -> None:
        self._drafts = drafts
        self.captured: list[str | None] = []
        self.streamed: list[StreamedReply | None] = []

    def read_reply_draft(self, sources: ReplyDraftSources) -> ReplyDraft | None:
        self.captured.append(sources.capture_pane())
        self.streamed.append(sources.read_streamed_reply())
        return self._drafts.pop(0)


def _publisher(
    watched: list[tuple[str, str, ReplyDraftReader]], sent: list[tuple[str, dict[str, Any]]]
) -> ReplyDraftPublisher:
    return ReplyDraftPublisher(
        list_watched_agents=lambda: list(watched),
        capture_agent_pane=lambda agent_id: f"pane of {agent_id}",
        read_agent_streamed_reply=lambda agent_id: StreamedReply(message_id=f"message of {agent_id}", text=""),
        broadcast_to_chat=lambda chat_id, frame: sent.append((chat_id, frame)),
    )


def test_a_changed_draft_is_sent_once_on_its_chats_stream_and_an_unchanged_one_not_again() -> None:
    first = ReplyDraft(after_event_id="event-1", text="Tides are")
    reader = _ScriptedDraftReader([first, first, ReplyDraft(after_event_id="event-1", text="Tides are the rise")])
    sent: list[tuple[str, dict[str, Any]]] = []
    publisher = _publisher([("chat-7", "agent-9", reader)], sent)

    for _ in range(3):
        publisher.publish_once()

    assert sent == [
        (
            "chat-7",
            {"type": REPLY_DRAFT_EVENT_TYPE, "agent_id": "agent-9", "after_event_id": "event-1", "text": "Tides are"},
        ),
        (
            "chat-7",
            {
                "type": REPLY_DRAFT_EVENT_TYPE,
                "agent_id": "agent-9",
                "after_event_id": "event-1",
                "text": "Tides are the rise",
            },
        ),
    ]
    assert reader.captured == ["pane of agent-9"] * 3
    assert reader.streamed == [StreamedReply(message_id="message of agent-9", text="")] * 3


def test_a_cleared_draft_is_sent_once_and_no_draft_from_the_start_sends_nothing() -> None:
    reader = _ScriptedDraftReader(
        [
            ReplyDraft(after_event_id="event-1", text=""),
            ReplyDraft(after_event_id="event-1", text="Hi"),
            ReplyDraft(after_event_id="event-1", text=""),
            # The turn ended: no draft, and no event to follow either.
            ReplyDraft(after_event_id="", text=""),
        ]
    )
    sent: list[tuple[str, dict[str, Any]]] = []
    publisher = _publisher([("chat-7", "agent-9", reader)], sent)

    for _ in range(4):
        publisher.publish_once()

    assert [frame["text"] for _, frame in sent] == ["Hi", ""]


def test_a_harness_without_drafts_sends_nothing() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    publisher = _publisher([("chat-7", "agent-9", _ScriptedDraftReader([None]))], sent)

    publisher.publish_once()

    assert sent == []


def test_a_chat_looked_away_from_starts_from_nothing_when_looked_at_again() -> None:
    draft = ReplyDraft(after_event_id="event-1", text="Same draft")
    reader = _ScriptedDraftReader([draft, draft])
    watched: list[tuple[str, str, ReplyDraftReader]] = [("chat-7", "agent-9", reader)]
    sent: list[tuple[str, dict[str, Any]]] = []
    publisher = _publisher(watched, sent)

    publisher.publish_once()
    watched.clear()
    publisher.publish_once()
    watched.append(("chat-7", "agent-9", reader))
    publisher.publish_once()

    # Looking away clears the draft on the page; looking back sends it again, though it did not change.
    assert [frame["text"] for _, frame in sent] == ["Same draft", "", "Same draft"]


def test_looking_away_from_a_chat_with_no_draft_sends_nothing() -> None:
    reader = _ScriptedDraftReader([ReplyDraft(after_event_id="event-1", text="")])
    watched: list[tuple[str, str, ReplyDraftReader]] = [("chat-7", "agent-9", reader)]
    sent: list[tuple[str, dict[str, Any]]] = []
    publisher = _publisher(watched, sent)

    publisher.publish_once()
    watched.clear()
    publisher.publish_once()

    assert sent == []


def test_with_no_chat_looked_at_the_publisher_idles_until_woken_and_then_reads_at_once() -> None:
    watched: list[tuple[str, str, ReplyDraftReader]] = []
    listings: list[int] = []
    sent: list[tuple[str, dict[str, Any]]] = []

    def list_watched_agents() -> list[tuple[str, str, ReplyDraftReader]]:
        listings.append(len(watched))
        return list(watched)

    publisher = ReplyDraftPublisher(
        list_watched_agents=list_watched_agents,
        capture_agent_pane=lambda agent_id: None,
        read_agent_streamed_reply=lambda agent_id: None,
        broadcast_to_chat=lambda chat_id, frame: sent.append((chat_id, frame)),
    )
    publisher.start()
    try:
        assert not _waits_for(lambda: len(listings) > 0, REPLY_DRAFT_IDLE_INTERVAL_SECONDS / 2)

        draft = ReplyDraft(after_event_id="event-1", text="Tides are")
        watched.append(("chat-7", "agent-9", _ScriptedDraftReader([draft] * 50)))
        publisher.wake()
        assert _waits_for(lambda: len(sent) == 1, REPLY_DRAFT_IDLE_INTERVAL_SECONDS / 2)
    finally:
        publisher.stop()
    assert sent[0] == (
        "chat-7",
        {"type": REPLY_DRAFT_EVENT_TYPE, "agent_id": "agent-9", "after_event_id": "event-1", "text": "Tides are"},
    )


def _waits_for(condition: Callable[[], bool], timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True
