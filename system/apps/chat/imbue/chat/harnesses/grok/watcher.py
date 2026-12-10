"""Read a grok agent's common transcript into UI events, and tail it for new ones.

The transcript is one append-only file that mngr writes, consumed incrementally by byte offset. Every
top-level grok session's events share the main lane, in the order mngr wrote them, and each subagent
session has a lane of its own. The reasons the workspace's guards recorded for the calls they refused are
read from their own file, each time it grows, before the transcript lines they explain.
:class:`GrokTranscriptLoader` is the read half, which an archived chat segment is read through;
:class:`GrokSessionWatcher` adds the live half.
"""

from __future__ import annotations

import json
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from loguru import logger

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.grok.outbox import GrokOutbox
from imbue.chat.harnesses.grok.outbox import get_outbox
from imbue.chat.harnesses.grok.transcript import GrokTranscriptParser
from imbue.chat.harnesses.grok.transcript import MAIN_LANE_ID
from imbue.chat.harnesses.grok.transcript import guard_refusals_path
from imbue.chat.harnesses.grok.transcript import lane_id_of_record
from imbue.chat.harnesses.grok.transcript import parse_event_detail
from imbue.chat.harnesses.grok.transcript import parse_guard_refusals
from imbue.chat.harnesses.grok.transcript import transcript_path
from imbue.chat.harnesses.session_watcher import FlushResentCallback
from imbue.chat.harnesses.session_watcher import FlushSendCallback
from imbue.chat.harnesses.session_watcher import IsAliveCallback
from imbue.chat.harnesses.session_watcher import OnEventsCallback
from imbue.chat.harnesses.transcript_store import StoreBackedTranscriptLoader
from imbue.chat.harnesses.transcript_store import StoreBackedWatcher
from imbue.chat.harnesses.transcript_store import iter_line_spans
from imbue.chat.harnesses.transcript_store import split_at_last_complete_line


class GrokTranscriptLoader(StoreBackedTranscriptLoader):
    """Reads a grok agent's common transcript into the store, incrementally."""

    _path: Path
    _byte_offset: int
    _parser: GrokTranscriptParser
    _guard_refusals_path: Path
    _guard_refusals_size: int

    @classmethod
    def build_loader(cls, agent_info: AgentInfo) -> GrokTranscriptLoader:
        loader = cls.__new__(cls)
        loader._init_loader(agent_info.id)
        loader._init_grok_state(agent_info.agent_state_dir)
        return loader

    def _init_grok_state(self, agent_state_dir: Path) -> None:
        self._path = transcript_path(agent_state_dir)
        self._byte_offset = 0
        self._parser = GrokTranscriptParser()
        self._guard_refusals_path = guard_refusals_path(agent_state_dir)
        self._guard_refusals_size = 0

    def _refresh_guard_refusals_locked(self) -> None:
        try:
            size = self._guard_refusals_path.stat().st_size
        except OSError:
            return
        if size == self._guard_refusals_size:
            return
        try:
            text = self._guard_refusals_path.read_text(errors="replace")
        except OSError:
            logger.debug("grok watcher: failed to read {}", self._guard_refusals_path)
            return
        self._guard_refusals_size = size
        self._parser.guard_refusal_reasons = parse_guard_refusals(text)

    def _refresh_locked(self) -> None:
        self._refresh_guard_refusals_locked()
        try:
            size = self._path.stat().st_size
        except OSError:
            return
        # A shrink is a rewrite: re-read from the start.
        if size < self._byte_offset:
            self._byte_offset = 0
            self._parser = GrokTranscriptParser(guard_refusal_reasons=self._parser.guard_refusal_reasons)
        if size == self._byte_offset:
            return
        try:
            with self._path.open("rb") as transcript:
                transcript.seek(self._byte_offset)
                raw = transcript.read()
        except OSError:
            logger.debug("grok watcher: failed to read {}", self._path)
            return
        complete, _fragment = split_at_last_complete_line(raw)
        if not complete:
            return
        for byte_offset, byte_len, line_bytes in iter_line_spans(complete, self._byte_offset):
            record = _decode_record(line_bytes.decode("utf-8", errors="replace"))
            if record is None:
                continue
            lane_id = lane_id_of_record(record)
            for event in self._parser.parse_record(record):
                # A call's inputs stay in the line that made it when a later line adds the message's text to it.
                is_holding_calls_of_an_earlier_line = bool(event.get("tool_calls")) and not record.get("tool_calls")
                source = None if is_holding_calls_of_an_earlier_line else (self._path, byte_offset, byte_len)
                self._ingest_locked(lane_id, event, source)
        self._byte_offset += len(complete)

    def _selected_lane_ids_locked(self, session_id: str | None) -> list[str]:
        lane_id = MAIN_LANE_ID if session_id is None else session_id
        return [lane_id] if self._store.has_lane(lane_id) else []

    def get_subagent_metadata(self, subagent_session_id: str) -> dict[str, str] | None:
        with self._lock:
            self._refresh_locked()
            return self._parser.subagent_metadata_by_session_id.get(subagent_session_id)

    def _parse_detail(
        self, event: dict[str, Any], source_line: str | None, thinking_line: str | None
    ) -> dict[str, Any] | None:
        record = _decode_record(source_line) if source_line is not None else None
        return parse_event_detail(event, record, self._parser.guard_refusal_reasons) if record is not None else None


class GrokSessionWatcher(GrokTranscriptLoader, StoreBackedWatcher):
    """Watches a grok agent's common transcript and emits each new event as it lands.

    The queue it reports is the agent's outbox: the messages the chat holds while a grok turn runs.
    """

    _outbox: GrokOutbox

    @classmethod
    def build(cls, agent_info: AgentInfo, on_events: OnEventsCallback) -> GrokSessionWatcher:
        watcher = cls.__new__(cls)
        watcher._init_store_watcher(agent_info.id, on_events)
        watcher._init_grok_state(agent_info.agent_state_dir)
        watcher._outbox = get_outbox(agent_info.agent_state_dir)
        return watcher

    def start(self) -> None:
        self._outbox.set_held_events_emitter(self._emit_held_events)
        super().start()

    def stop(self) -> None:
        self._outbox.set_held_events_emitter(None)
        super().stop()

    def _watch_paths(self) -> tuple[Path, ...]:
        return (self._path,)

    def _emit_cycle(self) -> None:
        """Emit what the transcript gained, unless held messages are being typed: the turn they open is emitted
        once they have left the queue, so a message never shows as queued and as delivered at once."""
        if self._outbox.is_emit_held:
            return
        super()._emit_cycle()

    def _emit_held_events(self) -> None:
        super()._emit_cycle()

    def set_flush_hooks(
        self, send: FlushSendCallback, is_alive: IsAliveCallback, note_resent: FlushResentCallback
    ) -> None:
        self._outbox.set_resent_note(note_resent)

    def get_queued_messages(self) -> list[dict[str, Any]]:
        return self._outbox.queue.snapshot()

    def get_queued_block(self) -> str:
        return self._outbox.queue.concatenated_block()

    def clear_queue(self) -> None:
        self._outbox.queue.clear()

    def holding_queue_for_restart(self) -> AbstractContextManager[None]:
        return self._outbox.queue.holding_for_restart()

    def notify_idle(self) -> list[dict[str, Any]]:
        """Wake the outbox's worker, which types on its own thread."""
        self._outbox.wake()
        return self._outbox.queue.snapshot()

    def is_main_session_event(self, event: dict[str, Any]) -> bool:
        # A subagent session's lane is its session id; every top-level session's events share the main lane.
        session_id = event.get("session_id")
        with self._lock:
            return not isinstance(session_id, str) or not self._store.has_lane(session_id)


def _decode_record(line: str) -> dict[str, Any] | None:
    """One transcript line as a record, or None for a blank line or one that is not a JSON object (logged)."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        record = json.loads(stripped)
    except json.JSONDecodeError as e:
        logger.warning("grok watcher: skipping a malformed transcript line: {}", e)
        return None
    return record if isinstance(record, dict) else None
