"""Read a codex agent's rollout into UI events, and tail the live one.

Built on the shared :class:`~imbue.chat.harnesses.transcript_store` scaffolding
with a single lane: codex is one logical session to the UI, and the accumulated timeline
survives rollout rotation (a fresh file per session, and again on resume) because codex
re-serialises history into the new rollout with the same stable ids -- the store dedups the
copies and refreshes each event's source byte range to the newest serialisation, which is
exactly what the on-demand payload reads want. :class:`CodexTranscriptLoader` is the read
half, which an archived chat segment is read through with no thread and no watches;
:class:`CodexSessionWatcher` adds the live half.

We tail codex's LIVE rollout directly (the same real-time file codex writes), not the
stream_transcript.sh mirror -- the mirror lags codex by up to its 1s poll, long enough for
the "sending" bubble to visibly flip to "queued" before it reconciles. Which file is live
rotates, so we follow the ``codex_transcript_path`` marker (written by codex's
``UserPromptSubmit`` hook), falling back to the newest ``rollout-*.jsonl`` for web/CLI-only
agents whose hook never fires.

Codex-specific pieces kept here: the effective per-turn model read from ``turn_context``
lines and reflected into the model-bar state file (the watcher's alone: an archived agent's
bar is nobody's to update), live suppression of ``user_message`` events (the subscribed
ledger owns the live user-turn handoff -- the A3b chip-out-then-turn ordering -- so the file
reader must not broadcast a competing copy; the events stay in the store for the read
paths), each model call's token counts put on that call's last assistant event (the
``token_count`` after the call names them, so the event already in the store is replaced with
the counts on and re-broadcast), and synthetic "Interrupted." results for tool calls a user interrupt left open
(codex never persists one, so the card would spin forever).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loguru import logger as _loguru_logger

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.codex.ledger import write_codex_model_state
from imbue.chat.harnesses.codex.live_user_turns import was_live_user_turn_broadcast
from imbue.chat.harnesses.codex.model import CODEX_STATE_RELATIVE_PATH
from imbue.chat.harnesses.codex.session_parser import ImageGenerationCalls
from imbue.chat.harnesses.codex.session_parser import REPLY_USAGE_MARKER_TYPE
from imbue.chat.harnesses.codex.session_parser import SETTINGS_CHANGED_SINCE_TURN_KEY
from imbue.chat.harnesses.codex.session_parser import SOURCE as _SOURCE
from imbue.chat.harnesses.codex.session_parser import THINKING_SOURCE_MARKER_TYPE
from imbue.chat.harnesses.codex.session_parser import USAGE_STATE_KEY
from imbue.chat.harnesses.codex.session_parser import assistant_message_event_id
from imbue.chat.harnesses.codex.session_parser import parse_line_detail
from imbue.chat.harnesses.codex.session_parser import parse_line_image
from imbue.chat.harnesses.codex.session_parser import parse_lines
from imbue.chat.harnesses.codex.session_parser import parse_reasoning_detail
from imbue.chat.harnesses.event_images import EventImage
from imbue.chat.harnesses.events import SPECIAL_EVENT_TYPE
from imbue.chat.harnesses.events import SpecialEventKind
from imbue.chat.harnesses.model import model_state_path
from imbue.chat.harnesses.session_watcher import OnEventsCallback
from imbue.chat.harnesses.session_watcher import ReplyDraft
from imbue.chat.harnesses.session_watcher import ReplyDraftSources
from imbue.chat.harnesses.transcript_store import StoreBackedTranscriptLoader
from imbue.chat.harnesses.transcript_store import StoreBackedWatcher
from imbue.chat.harnesses.transcript_store import iter_line_spans
from imbue.chat.harnesses.transcript_store import split_at_last_complete_line
from imbue.chat.usage_state import USAGE_STATE_NAME
from imbue.mngr.utils.file_utils import atomic_write
from imbue.mngr.utils.file_utils import read_json_dict

logger = _loguru_logger

_MARKER_RELATIVE = Path("codex_transcript_path")
_SESSIONS_RELATIVE = Path("plugin") / "codex" / "home" / "sessions"

# The store's single lane: codex's whole timeline, across rollout rotations.
_LANE = "main"


def _is_live_suppressed(agent_id: str, event: dict[str, Any]) -> bool:
    """Whether a parsed event is suppressed from the LIVE broadcast (kept in the store).

    Only ``user_message`` events, and only ones the subscribed ledger has ALREADY
    broadcast: the ledger owns the live user-turn and emits it in the A3b ordered handoff
    (chip out, then turn), so the file reader must not broadcast a competing copy of a
    turn the ledger delivered. But a ledger deaf to the commit -- a connection built
    against a daemon still starting, the stopped-agent revive path -- never delivers it,
    and an unconditionally suppressed file copy would leave the turn invisible on the
    live stream forever (the frontend's "Sending..." bubble waits on exactly this
    arrival). The two copies share their event id (the rollout stores the
    clientUserMessageId the ledger keys by), so if the rare reversed race lets both
    through, the frontend dedups. The event stays in the store either way, so the read
    paths (page-load hydration, backfill) serve it.
    """
    if event.get("type") != "user_message":
        return False
    return was_live_user_turn_broadcast(agent_id, str(event.get("event_id", "")))


def read_marker_rollout_path(marker_path: Path) -> Path | None:
    """The absolute rollout path recorded in a codex marker file, or None when the
    marker is absent/empty (the agent has not taken a turn yet)."""
    try:
        raw = marker_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return Path(raw) if raw else None


def newest_rollout_under(sessions_dir: Path) -> Path | None:
    """The most-recently-modified ``rollout-*.jsonl`` under ``sessions_dir``, or None if none.

    The marker file (``codex_transcript_path``) is written by mngr when it creates the agent and
    by its ``UserPromptSubmit`` hook when a turn opens, so an agent for which neither has written
    it has no marker and its transcript would render empty. This is the marker-free fallback: with
    one thread per daemon the live rollout is simply the newest rollout file.
    """
    try:
        rollouts = list(sessions_dir.rglob("rollout-*.jsonl"))
    except OSError:
        return None
    if not rollouts:
        return None
    return max(rollouts, key=lambda path: path.stat().st_mtime)


def resolve_active_rollout_path(agent_state_dir: Path) -> Path | None:
    """The live rollout for a codex agent: the hook-written marker if present, else the
    newest rollout on disk. Shared by the watcher and the model resolver so the resolution
    lives in one place (they keep separate read cursors over the file itself, by design)."""
    marker_path = read_marker_rollout_path(agent_state_dir / _MARKER_RELATIVE)
    if marker_path is not None:
        return marker_path
    return newest_rollout_under(codex_sessions_dir(agent_state_dir))


def codex_sessions_dir(agent_state_dir: Path) -> Path:
    """The stable dir every rollout (across rotation) lives under -- what a recursive
    watch targets."""
    return agent_state_dir / _SESSIONS_RELATIVE


class CodexTranscriptLoader(StoreBackedTranscriptLoader):
    """Reads a codex agent's rollout (following rotation) into the store."""

    # Instance attributes declared at class level so a `build_loader()` classmethod (no
    # __init__) can assign them while the type checker still resolves every access.
    _marker_path: Path
    _sessions_dir: Path
    _current_path: Path | None
    _byte_offset: int
    _tool_name_by_call_id: dict[str, str]
    _image_generation: ImageGenerationCalls
    _turn_state: dict[str, Any]
    # The byte span of the most recent reasoning line with readable summaries, waiting to
    # attach to the NEXT assistant event (a reasoning item precedes its output in the
    # rollout). Cleared once attached, and on rotation.
    _pending_thinking_source: tuple[Path, int, int] | None
    # Each counted reply's token counts by event id, so a copy codex re-serialises later (which
    # carries none) keeps them.
    _reply_usage_by_event_id: dict[str, dict[str, int]]

    @classmethod
    def build_loader(cls, agent_info: AgentInfo) -> "CodexTranscriptLoader":
        loader = cls.__new__(cls)
        loader._init_loader(agent_info.id)
        loader._init_codex_state(agent_info.agent_state_dir)
        return loader

    def _init_codex_state(self, agent_state_dir: Path) -> None:
        self._marker_path = agent_state_dir / _MARKER_RELATIVE
        self._sessions_dir = codex_sessions_dir(agent_state_dir)
        # The rollout currently tailed (rotation = the marker points elsewhere) and the
        # bytes of it consumed through the last complete line.
        self._current_path = None
        self._byte_offset = 0
        # call_id -> tool_name, so a function_call_output can recover its tool name from
        # the earlier function_call. Persists across files (a resume re-serialises them).
        self._tool_name_by_call_id = {}
        # Which calls return generated images; persists across files like the tool names.
        self._image_generation = ImageGenerationCalls()
        # The EFFECTIVE per-turn model/effort, updated from each rollout ``turn_context``
        # line: the model the turn actually RAN on. The watcher reflects it into the
        # model-bar state file so a framework fallback shows in the bar rather than the
        # selected model lying.
        self._turn_state = {}
        self._pending_thinking_source = None
        self._reply_usage_by_event_id = {}

    # base hooks

    def _refresh_locked(self) -> None:
        """Bring the store up to date with the live rollout, following rotation."""
        target = self._resolve_active_rollout()
        if target is None:
            return
        if target != self._current_path:
            # First resolution or rotation (resume -> new rollout). Tail the new file from
            # its start. The tool-name map and store persist, so a resume's re-serialised
            # history (same codex ids) dedups against what we already hold -- with each
            # event's source range refreshed to the live file.
            self._current_path = target
            self._byte_offset = 0
            self._pending_thinking_source = None

        try:
            size = target.stat().st_size
        except OSError:
            # The marker points at a not-yet-created file; retry next cycle.
            return
        # Rollouts are append-only; a shrink is unexpected. Re-read from the start -- the
        # store's id-based dedup drops the re-read copies.
        if size < self._byte_offset:
            self._byte_offset = 0
        if size == self._byte_offset:
            return

        try:
            with target.open("rb") as f:
                f.seek(self._byte_offset)
                raw = f.read()
        except OSError:
            logger.debug("codex watcher: failed to read {}", target)
            return

        complete, _fragment = split_at_last_complete_line(raw)
        if not complete:
            return
        for byte_offset, byte_len, line_bytes in iter_line_spans(complete, self._byte_offset):
            stripped = line_bytes.decode("utf-8", errors="replace").strip()
            if not stripped:
                continue
            for event in self._adapt_line(stripped):
                # A reasoning line is not a transcript event: remember its span so the next
                # assistant event carries has_thinking and a thinking source for the
                # detail endpoint. Only readable summaries count.
                if event.get("type") == THINKING_SOURCE_MARKER_TYPE:
                    self._pending_thinking_source = (target, byte_offset, byte_len) if event.get("readable") else None
                    continue
                if event.get("type") == REPLY_USAGE_MARKER_TYPE:
                    self._apply_reply_usage_locked(event["event_id"], event["usage"])
                    continue
                if event.get("type") == "assistant_message" and self._pending_thinking_source is not None:
                    event["has_thinking"] = True
                if event.get("type") == "assistant_message" and event.get("usage") is None:
                    event["usage"] = self._reply_usage_by_event_id.get(event["event_id"])
                self._ingest_locked(_LANE, event, (target, byte_offset, byte_len))
                if event.get("type") == "assistant_message" and self._pending_thinking_source is not None:
                    self._store.set_thinking_source(event["event_id"], self._pending_thinking_source)
                    self._pending_thinking_source = None
                # A user interrupt (turn_aborted) leaves any in-flight tool call with no
                # result -- codex never persists one -- so its card would spin forever.
                # Synthesise a terminal "Interrupted." result for every open call, keyed on
                # the id a real result would use so a real one supersedes it.
                if (
                    event.get("type") == SPECIAL_EVENT_TYPE
                    and event.get("kind") == SpecialEventKind.TURN_ABORTED.value
                ):
                    for synthetic in self._interrupt_results(event.get("timestamp", "")):
                        self._ingest_locked(_LANE, synthetic)
        self._byte_offset += len(complete)

        # Reflect the effective per-turn model into the model-bar state file, so a
        # framework fallback (turn_context.model differing from the selected setting) shows
        # in the bar. Runs on every refresh that read new lines, gated on divergence, so the
        # write is rare and cheap enough to do under the lock -- no callback runs here.
        # Skipped while applied settings are newer than the last turn_context: that turn may
        # predate them, and the ledger writes what the agent is set to.
        if not self._turn_state.get(SETTINGS_CHANGED_SINCE_TURN_KEY):
            self._reflect_effective_model(self._turn_state.get("model"), self._turn_state.get("effort"))
        usage = self._turn_state.get(USAGE_STATE_KEY)
        if isinstance(usage, dict):
            self._reflect_usage(usage)

    def _apply_reply_usage_locked(self, event_id: str, usage: dict[str, int]) -> None:
        """Put a model call's token counts on its assistant event, which the store already holds.

        Replaced rather than edited in place, so the store sees the change and re-broadcasts an event
        it has already sent (the client upgrades its copy, keyed on the id).
        """
        self._reply_usage_by_event_id[event_id] = usage
        held = self._store.get_event(event_id)
        if held is None or held.get("usage") == usage:
            return
        self._ingest_locked(_LANE, {**held, "usage": usage})

    def _reflect_effective_model(self, model: Any, effort: Any) -> None:
        """Hand the effective per-turn model to the model bar. A loader has no bar to update."""

    def _reflect_usage(self, usage: dict[str, Any]) -> None:
        """Hand codex's latest usage report to the usage meter. A loader has no meter to update."""

    # codex plumbing

    def _resolve_active_rollout(self) -> Path | None:
        marker = read_marker_rollout_path(self._marker_path)
        if marker is not None:
            return marker
        return newest_rollout_under(self._sessions_dir)

    def _interrupt_results(self, timestamp: str) -> list[dict[str, Any]]:
        """Synthetic terminal tool_results for every tool call still open (no result) in
        the store -- what an interrupt leaves behind. Each is keyed on the same
        ``codex-result-<call_id>`` id a real result would carry, so a real result written
        later supersedes it rather than duplicating."""
        events = self._store.all_events([_LANE])
        matched = {e.get("tool_call_id") for e in events if e.get("type") == "tool_result"}
        results: list[dict[str, Any]] = []
        for event in events:
            if event.get("type") != "assistant_message":
                continue
            for tool_call in event.get("tool_calls") or ():
                call_id = tool_call.get("tool_call_id")
                if not call_id or call_id in matched:
                    continue
                matched.add(call_id)
                results.append(
                    {
                        "timestamp": timestamp,
                        "type": "tool_result",
                        "event_id": f"codex-result-{call_id}",
                        "source": _SOURCE,
                        "tool_call_id": call_id,
                        "tool_name": self._tool_name_by_call_id.get(call_id, ""),
                        # Payload-free like every wire event; the snippet carries the whole
                        # story, and there is no on-disk source to fetch more from.
                        "output_chars": 0,
                        "error_snippet": "Interrupted.",
                        "is_error": True,
                        "message_uuid": f"codex-result-{call_id}",
                    }
                )
        return results

    def _adapt_line(self, line: str) -> list[dict[str, Any]]:
        try:
            record = json.loads(line)
        except (json.JSONDecodeError, RecursionError) as exc:
            # The rollout is codex-owned state, so a line we cannot parse is real
            # corruption rather than a shape to tolerate quietly: warn so it is visible,
            # and skip the line so the rest of the transcript still renders. A line nested
            # deeper than the decoder recurses raises RecursionError rather than a decode error.
            logger.warning("codex watcher: skipping malformed rollout line: {}", exc)
            return []
        if not isinstance(record, dict):
            return []
        return parse_lines(record, self._tool_name_by_call_id, self._turn_state, self._image_generation)

    # on-demand payload detail

    def _parse_detail(
        self, event: dict[str, Any], source_line: str | None, thinking_line: str | None
    ) -> dict[str, Any] | None:
        if source_line is None:
            return None
        try:
            record = json.loads(source_line.strip())
        except (json.JSONDecodeError, RecursionError) as e:
            # A recorded byte range no longer decodes: a stale range or real corruption,
            # rare either way and worth surfacing (the fallback scan runs next).
            logger.warning("codex watcher: undecodable rollout line during a payload read: {}", e)
            return None
        if not isinstance(record, dict):
            return None
        detail = parse_line_detail(record).get(event["event_id"])
        thinking = None
        if thinking_line is not None:
            try:
                thinking_record = json.loads(thinking_line.strip())
            except (json.JSONDecodeError, RecursionError) as e:
                logger.warning("codex watcher: undecodable reasoning line during a payload read: {}", e)
                thinking_record = None
            if isinstance(thinking_record, dict):
                thinking = parse_reasoning_detail(thinking_record)
        if detail is None and thinking is None:
            # An assistant text event with attached thinking has no input/output payloads
            # of its own; hand back thinking alone when that is all there is.
            return None
        if detail is None:
            detail = {"inputs_by_tool_call_id": {}, "output": None, "thinking": None}
        if thinking is not None:
            detail = {**detail, "thinking": thinking}
        return detail

    def _parse_image(self, event: dict[str, Any], source_line: str, index: int) -> EventImage | None:
        try:
            record = json.loads(source_line.strip())
        except (json.JSONDecodeError, RecursionError) as e:
            logger.warning("codex watcher: undecodable rollout line during an image read: {}", e)
            return None
        if not isinstance(record, dict):
            return None
        return parse_line_image(record, event["event_id"], index)

    def _find_detail_source_fallback(self, event: dict[str, Any]) -> str | None:
        """Scan the active rollout for the line that carries this event's payloads."""
        target = self._resolve_active_rollout()
        if target is None:
            return None
        event_id = event["event_id"]
        try:
            with target.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        record = json.loads(stripped)
                    except (json.JSONDecodeError, RecursionError) as e:
                        # A complete line failing to decode mid-scan is corruption; the
                        # trailing partial line (mid-write) is the routine near-miss.
                        logger.warning("codex watcher: undecodable line in a payload fallback scan: {}", e)
                        continue
                    if isinstance(record, dict) and event_id in parse_line_detail(record):
                        return line
        except OSError:
            return None
        return None


class CodexSessionWatcher(CodexTranscriptLoader, StoreBackedWatcher):
    """Watches a codex agent's raw rollout file and emits parsed UI events."""

    _model_state_path: Path

    @classmethod
    def build(cls, agent_info: AgentInfo, on_events: OnEventsCallback) -> "CodexSessionWatcher":
        """Build from the agent record. Codex needs only the state dir: its rollout lives
        under the per-agent CODEX_HOME there, so ``claude_config_dir`` is never read."""
        agent_state_dir = agent_info.agent_state_dir
        self = cls.__new__(cls)
        self._init_store_watcher(agent_info.id, on_events)
        self._init_codex_state(agent_state_dir)
        self._model_state_path = model_state_path(agent_state_dir, CODEX_STATE_RELATIVE_PATH)
        return self

    # base hooks

    def _watch_paths(self) -> tuple[Path, ...]:
        # CODEX_HOME (the parent of ``sessions/``), recursively, so an append to whichever
        # rollout is live wakes the loop immediately, with the poll as the safety net.
        return (self._sessions_dir.parent,)

    def _filter_broadcast(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [event for event in events if not _is_live_suppressed(self._agent_id, event)]

    def read_reply_draft(self, sources: ReplyDraftSources) -> ReplyDraft | None:
        """The agent message codex's app-server is streaming, until the rollout records it.

        Codex writes an agent message to the rollout only once it is finished; the live
        connection hears it as it streams. The rollout keys the message by the id it streams
        under, so the draft is dropped exactly when the transcript holds that message.
        """
        streamed = sources.read_streamed_reply()
        baseline = self._reply_draft_baseline()
        if streamed is None:
            return ReplyDraft(after_event_id=baseline.after_event_id, text="")
        with self._lock:
            is_landed = (
                self._store.offset_of(
                    self._selected_lane_ids_locked(None), assistant_message_event_id(streamed.message_id)
                )
                >= 0
            )
        return ReplyDraft(after_event_id=baseline.after_event_id, text="" if is_landed else streamed.text.strip())

    def _reflect_effective_model(self, model: Any, effort: Any) -> None:
        """Write the effective per-turn model into ``model_state.json`` when it DIVERGES
        from what the file already holds.

        The file is the harness-neutral model-bar read path; the ledger writes the SELECTED
        settings to it on ``thread/settings/updated``. This writer reflects the EFFECTIVE
        model the rollout records per turn -- so a per-turn framework fallback (over-quota /
        tier downgrade) shows in the bar instead of the selected model lying. It writes only
        on divergence, preserving the file's ``fast`` bit (``turn_context`` carries no
        service tier, so fast is owned by the ledger's selected-settings write).
        """
        if not isinstance(model, str) or not model:
            return
        effective_effort = effort if isinstance(effort, str) and effort else None
        current = read_json_dict(self._model_state_path)
        if current.get("model") == model and current.get("effort") == effective_effort:
            return
        write_codex_model_state(self._model_state_path, model, effective_effort, current.get("fast") is True)

    def _reflect_usage(self, usage: dict[str, Any]) -> None:
        """Write codex's latest usage report as the harness-neutral ``usage_state.json`` when it changed.

        Codex has no status line to write the file, so the watcher does, from the rollout's
        ``token_count`` lines. The account's plan limits are ordered by the ``observed_at`` each report
        carries (when codex made it), so re-reading an old rollout after a restart cannot pass its old
        limits off as the newest. Writing only on a change avoids churning the file.
        """
        usage_path = self._model_state_path.with_name(USAGE_STATE_NAME)
        if read_json_dict(usage_path) == usage:
            return
        try:
            atomic_write(usage_path, json.dumps(usage))
        except OSError as exc:
            logger.opt(exception=exc).warning("codex: failed to write usage state to {}", usage_path)
