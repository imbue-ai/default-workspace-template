"""The per-agent transcript watcher interface every harness implements.

One watcher instance tails ONE agent's transcript, whatever form that takes -- claude's
rotating session JSONL files, codex's single rollout -- parses new lines into the common
event schema (see :mod:`harnesses.events`), and hands them to ``on_events``. Everything
downstream of that callback is harness-blind: the server's read endpoints and the
activity tracker both work against this interface, never a concrete watcher.

``build`` takes the whole :class:`AgentInfo` rather than individual paths on purpose.
Harnesses need different pieces of it -- claude reads ``claude_config_dir``, codex does
not -- so passing individual arguments would force the CALLER to know which harness needs
what, which is exactly the knowledge this interface removes. Handing over the record lets
each implementation take what it needs and leaves ``ChatAppState`` free of harness names.

Adding a harness is a new subclass plus one entry in ``harnesses.registry``; no edits
here and none in the caller.
"""

from abc import ABC
from abc import abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from typing import Final

from pydantic import Field

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.event_images import EventImage
from imbue.chat.harnesses.path_watch import SharedWatchObserver
from imbue.imbue_common.frozen_model import FrozenModel

# Called with (agent_id, newly parsed events) each time the watcher reads new lines.
# Fanned out to the event queues (and so to the browser) and to the activity tracker.
OnEventsCallback = Callable[[str, list[dict[str, Any]]], None]

# How far a transcript's timestamp may lag the chat app's clock (the harness rounds, and writes it from its own process).
TRANSCRIPT_CLOCK_SLACK_SECONDS: Final[float] = 2.0

# Sends one message to the harness, returning whether it was accepted. Bound by the
# composition root to the manager's send path (which resolves the agent's location).
FlushSendCallback = Callable[[str], bool]

# Record a block that landed on a later pass after an earlier one was not seen to, with the time a first copy of it
# could have been stamped from at the earliest (``ResentSendSnapshot.sent_after``).
FlushResentCallback = Callable[[str, float], None]

# Whether the agent's process is currently alive -- see ``set_flush_hooks``.
IsAliveCallback = Callable[[], bool]

# Called with the full queued-message snapshot each time it changes. Harness-
# agnostic wire shape (a list of ``{queued_id, content, timestamp}`` dicts); the
# only harness-specific code is the populator that produces it (see
# ``harnesses.claude.queue_tracker``).
QueueSnapshotCallback = Callable[[list[dict[str, Any]]], None]

# Called with the ids of the agent's own background tasks its harness has reported as over.
FinishedTasksCallback = Callable[[tuple[str, ...]], None]

# Captures the agent's terminal pane (with its colour codes), or None when it cannot be read.
CapturePaneCallback = Callable[[], str | None]


class ReplyDraft(FrozenModel):
    """The reply an agent is writing that its transcript does not hold yet."""

    after_event_id: str = Field(
        description="The id of the transcript's last main-session event when the draft was read ('' for none): "
        "the draft follows it, and a page whose transcript has moved past it drops the draft"
    )
    text: str = Field(description="The draft's markdown; '' when there is no draft to show")


class StreamedReply(FrozenModel):
    """A reply as the agent's live connection has streamed it so far."""

    message_id: str = Field(description="The harness's own id for the message, which its transcript records too")
    text: str = Field(description="The message's text so far")


# The reply the agent's live connection is streaming (its harness session's ``read_streamed_reply``),
# or None when it streams none.
ReadStreamedReplyCallback = Callable[[], StreamedReply | None]


class ReplyDraftSources(FrozenModel):
    """Where a watcher can read a reply that its transcript does not hold yet; each read is the watcher's to make."""

    capture_pane: CapturePaneCallback = Field(description="Captures the agent's terminal pane")
    read_streamed_reply: ReadStreamedReplyCallback = Field(
        description="Reads the reply the agent's live connection has streamed so far"
    )


class TranscriptReader(ABC):
    """The read side of one agent's transcript: what a chat transcript's segments are made of.

    A watcher is a reader that also tails the files live; a reader on its own is what a
    chat's earlier segments become once a chat can span several agents.
    """

    @abstractmethod
    def get_all_events(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """Every event parsed so far, in chronological order."""

    @abstractmethod
    def get_tail_events(self, limit: int, session_id: str | None = None) -> list[dict[str, Any]]:
        """The newest ``limit`` events."""

    @abstractmethod
    def get_backfill_events(
        self, before_event_id: str, limit: int, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Up to ``limit`` events immediately preceding ``before_event_id``."""

    @abstractmethod
    def get_forward_events(
        self, after_event_id: str, limit: int, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Up to ``limit`` events immediately following ``after_event_id``."""

    @abstractmethod
    def get_events_at_offset(self, offset: int, limit: int, session_id: str | None = None) -> list[dict[str, Any]]:
        """``limit`` events starting at ``offset`` from the beginning."""

    @abstractmethod
    def get_event_offset(self, event_id: str, session_id: str | None = None) -> int:
        """The index of ``event_id``, or -1 when it is not present."""

    @abstractmethod
    def get_total_event_count(self, session_id: str | None = None) -> int:
        """How many events have been parsed."""

    def is_history_missing(self) -> bool:
        """Whether part of this transcript is known to have existed and to be gone from the files the
        reader reads. Default: never, for a harness whose transcript nothing deletes."""
        return False

    def get_event_detail(self, event_id: str) -> dict[str, Any] | None:
        """The full deferred payloads for one event -- tool input(s), tool output, readable
        thinking -- re-read statelessly from the harness's own transcript, or None when the
        event is unknown or its source is gone. Never cached backend-side. Default: no
        deferred payloads (a harness that has not adopted deferral).
        """
        return None

    def get_event_image(self, event_id: str, index: int) -> EventImage | None:
        """Image ``index`` of a tool result's output, re-read from the harness's own transcript
        like :meth:`get_event_detail`, or None when there is no such image. Default: none (a
        harness whose results carry no ``image_count``).
        """
        return None

    @abstractmethod
    def get_subagent_metadata(self, subagent_session_id: str) -> dict[str, str] | None:
        """Metadata for a subagent's session, or None when the harness has no subagents."""


class TranscriptLoader(TranscriptReader, ABC):
    """A reader over one agent's transcript files with nothing watching them.

    What an archived segment of a chat is read through: the same discovery and parsing the
    agent's watcher runs, without the thread or the filesystem watches, since the files no
    longer change. ``build_loader`` is named apart from the watcher's ``build`` so one class
    can be both (the watchers subclass their harness's loader).
    """

    @classmethod
    @abstractmethod
    def build_loader(cls, agent_info: AgentInfo) -> "TranscriptLoader":
        """Construct a loader for ``agent_info``, ready to answer reads.

        Whether it reads the files here or on the first read is the harness's choice: a
        store-backed loader refreshes on every read, while one whose reads never refresh
        (antigravity) primes itself at build.
        """

    def close(self) -> None:
        """Release whatever the loader holds open. Idempotent; a no-op for a loader that holds nothing."""


class AgentSessionWatcher(TranscriptReader, ABC):
    """Watches one agent's transcript and emits parsed events."""

    @classmethod
    @abstractmethod
    def build(cls, agent_info: AgentInfo, on_events: OnEventsCallback) -> "AgentSessionWatcher":
        """Construct a watcher for ``agent_info``, not yet started."""

    @abstractmethod
    def start(self) -> None:
        """Begin watching. Idempotent."""

    @abstractmethod
    def stop(self) -> None:
        """Stop watching and release the observer. Idempotent."""

    @abstractmethod
    def is_main_session_event(self, event: dict[str, Any]) -> bool:
        """True when ``event`` belongs to the agent's own session rather than a subagent's."""

    # The queued-message (shoulder-tap) surface has concrete no-op defaults so a harness
    # without a queued-message populator needs no changes. Everything downstream
    # (the WS snapshot field and the two common actions) is harness-agnostic.

    def set_watch_observer(self, watch_observer: SharedWatchObserver) -> None:
        """Watch the transcript's files through ``watch_observer``, the app's one observer, rather than one of the
        watcher's own. Set before ``start``. No-op by default, for a harness that watches no files."""

    def set_queue_snapshot_callback(self, callback: QueueSnapshotCallback) -> None:
        """Register the sink that receives each new queued-message snapshot. No-op by default."""

    def set_finished_tasks_callback(self, callback: FinishedTasksCallback) -> None:
        """Register the sink that receives the ids of harness-native background tasks as they end.

        No-op by default: only a harness whose transcript records the end of its own background
        tasks (Claude's ``<task-notification>``) calls it.
        """

    def get_queued_messages(self) -> list[dict[str, Any]]:
        """The current queued-message snapshot; empty for a harness with no populator."""
        return []

    def read_reply_draft(self, sources: ReplyDraftSources) -> ReplyDraft | None:
        """The reply the agent is writing now, which its transcript does not hold yet.

        For a harness that records a reply only once it is finished, while its terminal or its live
        connection shows it as it streams. Called by one poller at a time, and only while a page
        streams the chat and shows it focused.
        None by default: the harness has no drafts to offer (its transcript already streams, or
        nothing it shows can be read back).
        """
        return None

    def get_latest_main_session_file(self) -> Path | None:
        """The live process's (latest main) session file, for the native tap's byte baseline.

        None by default (a harness whose tap needs no on-disk session anchor -- codex writes a
        control line, pi an inbox sentinel). The Claude watcher overrides it: its tap cancels
        the live turn and reads the raw post-chord tail from this file.
        """
        return None

    def get_queued_block(self) -> str:
        """The queued messages as one concatenated turn; empty for a harness with no populator."""
        return ""

    def clear_queue(self) -> None:
        """Drop the queued set (after a flush restart). No-op for a harness with no populator."""

    def holding_queue_for_restart(self) -> AbstractContextManager[None]:
        """Hold the queue in place while the restart drain restarts the agent. No-op for a harness that holds no
        queue of its own."""
        return nullcontext()

    def notify_idle(self) -> list[dict[str, Any]]:
        """Apply the working->IDLE backstop and return the resulting snapshot (empty by default)."""
        return []

    def notify_busy(self) -> list[dict[str, Any]] | None:
        """Undo the idle backstop's marks on an IDLE->working transition, returning the resulting
        snapshot, or None when the harness keeps no such marks (the default)."""
        return None

    def take_unclaimed_queue(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return the queue entries no delivery has claimed, as one block.

        Stop's return path, for a harness that holds the queue itself. It exists instead of
        ``clear_queue`` because clearing cannot distinguish the entries stop accounted for from
        ones the user sent while the cancel was settling, and wiping the latter leaves them in
        no state at all (contract A1). Entries a delivery HAS claimed are deliberately left:
        that send may still land, and returning them too would make one message both Delivered
        and Returned. Empty by default.
        """
        return "", ()

    def take_whole_queue(self) -> tuple[str, tuple[str, ...]]:
        """Remove and return every queue entry, claimed included -- the restart path.

        A restart kills the agent process, so an in-flight send dies with it and its entries
        can be returned without risking a double. Taking them is mandatory: the shared restart
        drain clears the queue as it goes, so anything left is destroyed unaccounted. Empty by
        default.
        """
        return "", ()

    def claim_queue_for_tap(self) -> tuple[str, tuple[str, ...], int]:
        """Claim the queue on a shoulder-tap's behalf: returns (block, claimed ids, generation).

        Claiming is what greys the tap button for the duration of the tap's own run, so a
        second tap cannot arrive and deliver a second cancel key. Empty by default.
        """
        return "", (), 0

    def release_tap_claim(self, claimed: tuple[str, ...], generation: int) -> None:
        """Hand a tap's claim back unsettled, without charging a delivery attempt. No-op by default."""

    def set_flush_hooks(
        self, send: "FlushSendCallback", is_alive: "IsAliveCallback", note_resent: "FlushResentCallback"
    ) -> None:
        """Give a watcher the capabilities it needs to DELIVER its own queue. No-op by default.

        Only a harness that holds the queue on the agent's behalf needs these -- antigravity,
        whose parked messages live invisibly inside its TUI, so nothing else can deliver them.
        Every other harness's queue is consumed by the harness itself and needs no sender.

        ``is_alive`` is not optional politeness: mngr's text send AUTO-STARTS a stopped agent,
        and the working->IDLE signal cannot distinguish "turn finished" from "process died". A
        flush that skipped this check would resurrect a stopped agent and deliver its queue,
        which the contract forbids outright ("NEVER auto-sent on resume"; "the queue is empty
        whenever the agent is stopped").

        ``note_resent`` records a block that landed on a later pass, whose first copy may have
        landed too, for the chat's "Sent again" line.
        """
