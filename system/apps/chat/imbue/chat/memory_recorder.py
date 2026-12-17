"""Recording each change agents make to the memory notes in the chat that made it.

The recorder watches ``data/memories/`` and works out each note's change from the folder itself, through the
``agent_memory`` library, so it works the same for every harness and needs no hook in any. Which chat a change goes
to comes from the transcripts: every parser stamps a tool call with the memory files it names (``memory_files``),
and the change goes to the one chat mid-turn whose current turn names the file, else, while it waits for the
transcripts to catch up, to the only chat mid-turn, else to no chat. A change with no chat is shown in no
chat; the Memory app lists it.
"""

import os
import time
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from enum import auto
from pathlib import Path
from typing import Any
from typing import Final

from agent_memory.data_types import ChangePlace
from agent_memory.errors import IndexBusyError
from agent_memory.folder import MemoryFolder
from agent_memory.paths import INDEX_FILE_NAME
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.chat.agent_manager import is_turn_in_flight
from imbue.chat.harnesses.harness_type import chat_kind_of
from imbue.chat.harnesses.path_watch import PathWatcher
from imbue.chat.harnesses.path_watch import SharedWatchObserver
from imbue.chat.models import AgentStateItem
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import ChatKind
from imbue.chat.suggestion_generation import is_turn_of_the_conversation
from imbue.chat.worker_labels import AGENT_CREATED_LABEL_KEY
from imbue.chat.worker_labels import LEAD_AGENT_LABEL
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel

# How long a change waits for a chat's transcript to name it, and how long a chat counts as mid-turn after its turn
# ends, since a change is found up to a second after it is made.
MEMORY_PLACE_WAIT_SECONDS: Final[float] = 10.0
# How far back a chat's transcript is read for its current turn.
_TURN_TAIL_EVENT_COUNT: Final[int] = 400
# The fewest seconds between two looks, so a burst of writes costs one.
_LOOK_INTERVAL_SECONDS: Final[float] = 0.5


class TurnEvidence(FrozenModel):
    """What one chat's current turn says about a memory change."""

    chat_id: ChatId = Field(description="The chat")
    after_event_id: str | None = Field(
        description="The newest agent message of the turn, which a card follows; None while the turn has none"
    )
    turn_event_id: str | None = Field(
        description="The event that opened the turn, or the oldest one read; None for a transcript with no events"
    )
    named_files: frozenset[str] = Field(description="The memory files the turn's tool calls name")


class PlaceVerdict(UpperCaseStrEnum):
    """What becomes of a change for now."""

    # Recorded in a chat.
    PLACED = auto()
    # Waits for a transcript to name it.
    WAIT = auto()
    # Recorded with no chat.
    NO_CHAT = auto()


class PlaceDecision(FrozenModel):
    """Where a change goes, as far as can be told now."""

    verdict: PlaceVerdict = Field(description="Whether it goes to a chat, waits, or goes to no chat")
    place: ChangePlace | None = Field(description="The chat and the message the card follows; None unless placed")


def _is_agent_mid_turn(agent: AgentStateItem) -> bool:
    return is_turn_in_flight(agent.activity_state) or agent.is_turn_closing


def _is_launched_by_an_agent(agent: AgentStateItem) -> bool:
    return agent.labels.get(AGENT_CREATED_LABEL_KEY) == "true"


def _chat_at_the_top(
    agent: AgentStateItem,
    agent_by_id: Mapping[str, AgentStateItem],
    agent_by_chat_id: Mapping[ChatId, AgentStateItem],
    chat_of_agent: Callable[[str], ChatId],
) -> ChatId | None:
    """The chat of the agent at the top of ``agent``'s chain of leads: its own chat unless another agent
    launched it; None when the chain reaches an agent the app does not list, or loops."""
    current = agent
    seen_ids = {agent.id}
    while _is_launched_by_an_agent(current):
        # A worker names its lead's chat; one from before that stamp names the agent that launched it.
        lead_ref = current.labels.get(LEAD_AGENT_LABEL)
        lead = None if lead_ref is None else agent_by_id.get(lead_ref) or agent_by_chat_id.get(ChatId(lead_ref))
        if lead is None or lead.id in seen_ids:
            return None
        seen_ids.add(lead.id)
        current = lead
    # A room's transcript holds no tool calls of its own agent, so a change is never a room's.
    if chat_kind_of(current.harness) is ChatKind.ROOM:
        return None
    return chat_of_agent(current.id)


def chats_mid_turn(agents: Sequence[AgentStateItem], chat_of_agent: Callable[[str], ChatId]) -> frozenset[ChatId]:
    """The chats whose agent, or a worker below it, has a turn in flight; a worker's is the chat at the top of its
    chain of leads."""
    agent_by_id = {agent.id: agent for agent in agents}
    agent_by_chat_id: dict[ChatId, AgentStateItem] = {}
    for agent in agents:
        agent_by_chat_id.setdefault(chat_of_agent(agent.id), agent)
    chat_ids = (
        _chat_at_the_top(agent, agent_by_id, agent_by_chat_id, chat_of_agent)
        for agent in agents
        if _is_agent_mid_turn(agent)
    )
    return frozenset(chat_id for chat_id in chat_ids if chat_id is not None)


def _event_id_of(event: Mapping[str, Any]) -> str | None:
    event_id = event.get("event_id")
    return event_id if isinstance(event_id, str) and event_id else None


def _memory_files_of(agent_message: Mapping[str, Any]) -> tuple[str, ...]:
    tool_calls = agent_message.get("tool_calls")
    if not isinstance(tool_calls, list):
        return ()
    return tuple(
        name
        for tool_call in tool_calls
        if isinstance(tool_call, dict)
        for name in tool_call.get("memory_files", ())
        if isinstance(name, str)
    )


def read_turn_evidence(chat_id: ChatId, tail_events: Sequence[Mapping[str, Any]]) -> TurnEvidence:
    """What the chat's current turn says about a memory change: its newest agent message, the event that opened it,
    and the memory files its tool calls name.

    The turn opens at the newest user message the page draws as a turn of the conversation; one that opened before
    ``tail_events`` begin is taken to open at the oldest of them.
    """
    opener_index = next(
        (
            index
            for index in range(len(tail_events) - 1, -1, -1)
            if tail_events[index].get("type") == "user_message" and is_turn_of_the_conversation(tail_events[index])
        ),
        0,
    )
    turn = tail_events[opener_index:]
    agent_messages = [event for event in turn if event.get("type") == "assistant_message" and _event_id_of(event)]
    return TurnEvidence(
        chat_id=chat_id,
        after_event_id=_event_id_of(agent_messages[-1]) if agent_messages else None,
        turn_event_id=_event_id_of(turn[0]) if turn else None,
        named_files=frozenset(name for event in agent_messages for name in _memory_files_of(event)),
    )


def decide_place(
    note_file: str | None, evidence: Sequence[TurnEvidence], is_wait_over: bool, is_converted: bool
) -> PlaceDecision:
    """Which chat a change to ``note_file`` (None: the index's other lines) goes to, from the current turns of the
    chats mid-turn: the one chat whose turn names the file; else, for a note ``is_converted`` from a line an agent
    wrote straight into the index, the one chat whose turn names the index; else, while the wait for a transcript to
    name it lasts, the only chat mid-turn; else none. Two chats naming the file (or, for a converted note naming
    none, the index), or no chat mid-turn, give no chat at once (S4); the chosen chat's turn must hold an agent
    message for the card to follow.

    Only a converted note falls back to the index: nearly every save names the index for its own pointer line, so
    any other note no chat names may be another writer's (a worker's, whose transcript is not read). Once the wait
    is over, a change nothing names gets no chat even when one chat is left mid-turn: the others may have dropped out
    while their transcripts could not be read."""
    named_file = INDEX_FILE_NAME if note_file is None else note_file
    naming = [turn for turn in evidence if named_file in turn.named_files]
    if not naming and is_converted:
        naming = [turn for turn in evidence if INDEX_FILE_NAME in turn.named_files]
    if len(naming) > 1 or not evidence or (is_wait_over and not naming):
        return PlaceDecision(verdict=PlaceVerdict.NO_CHAT, place=None)
    candidates = naming if naming else list(evidence)
    anchor = candidates[0].after_event_id if len(candidates) == 1 else None
    if anchor is not None:
        chosen = candidates[0]
        return PlaceDecision(
            verdict=PlaceVerdict.PLACED,
            place=ChangePlace(chat_id=chosen.chat_id, after_event_id=anchor, turn_event_id=chosen.turn_event_id),
        )
    if is_wait_over:
        return PlaceDecision(verdict=PlaceVerdict.NO_CHAT, place=None)
    return PlaceDecision(verdict=PlaceVerdict.WAIT, place=None)


class _PendingNote(FrozenModel):
    """A note whose change waits for a chat."""

    first_found_at: float = Field(description="When a look first found it changed, on the recorder's clock")
    is_unwatched: bool = Field(
        description="Whether it was found when the recorder started, so made while nobody watched: no chat's"
    )
    is_converted: bool = Field(
        description="Whether the recorder's own conversion wrote it, from a line an agent wrote straight into the index"
    )


def fingerprint_of_entries(entries: Iterable[os.DirEntry[str]]) -> frozenset[tuple[str, int, int]]:
    """Each listed file's name, size and modification time. A hidden file (a save's temp file) is never a note nor the
    index, and one gone since it was listed (a note an agent deleted) is not in the folder any more: both are left
    out."""
    fingerprint: set[tuple[str, int, int]] = set()
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            stat = entry.stat()
        except FileNotFoundError:
            continue
        fingerprint.add((entry.name, stat.st_size, stat.st_mtime_ns))
    return frozenset(fingerprint)


def _folder_fingerprint(memory_dir: Path) -> frozenset[tuple[str, int, int]]:
    """What tells a look whether anything in the folder changed since the last one, without reading a note
    (``fingerprint_of_entries``). A folder not made yet has none."""
    if not memory_dir.exists():
        return frozenset()
    with os.scandir(memory_dir) as entries:
        return fingerprint_of_entries(entries)


class MemoryRecorder(MutableModel):
    """Records the changes agents make to the memory folder, each in the chat that made it, as a watcher wakes it."""

    model_config = {"arbitrary_types_allowed": True}

    folder: MemoryFolder = Field(frozen=True, description="The memory folder, and the change history it keeps")
    list_agents: Callable[[], Sequence[AgentStateItem]] = Field(
        frozen=True, description="Every agent the app tracks, as it stands"
    )
    chat_of_agent: Callable[[str], ChatId] = Field(frozen=True, description="The chat an agent belongs to")
    read_tail_events: Callable[[ChatId, int], list[dict[str, Any]] | None] = Field(
        frozen=True, description="The newest events of a chat's transcript; None for a chat with none to read"
    )
    broadcast_memory_changes_updated: Callable[[], None] = Field(
        frozen=True, description="Tells every page that the recorded changes or the notes changed"
    )
    clock: Callable[[], float] = Field(default=time.monotonic, frozen=True, description="Seconds, for the waits")
    watch_observer: SharedWatchObserver | None = Field(
        default=None, frozen=True, description="The app's one filesystem observer; None watches through one of its own"
    )

    _watcher: PathWatcher | None = PrivateAttr(default=None)
    _is_started: bool = PrivateAttr(default=False)
    _fingerprint: frozenset[tuple[str, int, int]] | None = PrivateAttr(default=None)
    # The changed notes not recorded yet, by file name (None: the index's other lines).
    _pending_by_note_file: dict[str | None, _PendingNote] = PrivateAttr(default_factory=dict)
    _last_mid_turn_at_by_chat: dict[ChatId, float] = PrivateAttr(default_factory=dict)

    def start(self) -> None:
        """Look at the folder on every change to it, and at least once a second, on a thread of the watcher's."""
        if self._watcher is not None:
            return
        self._watcher = PathWatcher.build(
            (self.folder.paths.memory_dir,), self.look, _LOOK_INTERVAL_SECONDS, self.watch_observer
        )
        self._watcher.start()

    def stop(self) -> None:
        """Stop watching. Idempotent."""
        if self._watcher is not None:
            self._watcher.stop()

    def look(self) -> None:
        """One pass: note the chats mid-turn, then find and record the folder's changes."""
        try:
            self._look_once()
        except OSError as error:
            logger.warning("Could not read the memory folder; the next look tries again: {}", error)
        except IndexBusyError as error:
            logger.warning(
                "Recorded nothing while an agent kept writing the memory index; the next look tries again: {}", error
            )
        # The thread boundary: an escaping error would end the watcher's thread, and all recording, until a restart.
        except Exception as error:
            logger.opt(exception=error).error("A look at the memory folder failed; the next look tries again")

    def _look_once(self) -> None:
        now = self.clock()
        self._note_chats_mid_turn(now)
        self._look_at_folder(now)

    def _note_chats_mid_turn(self, now: float) -> None:
        """Remember when each chat was last mid-turn, forgetting those that ended longer ago than the wait."""
        for chat_id in chats_mid_turn(self.list_agents(), self.chat_of_agent):
            self._last_mid_turn_at_by_chat[chat_id] = now
        self._last_mid_turn_at_by_chat = {
            chat_id: seen_at
            for chat_id, seen_at in self._last_mid_turn_at_by_chat.items()
            if now - seen_at <= MEMORY_PLACE_WAIT_SECONDS
        }

    def _look_at_folder(self, now: float) -> None:
        """Give the index's bare lines files, take the folder as it is on a first start, find the changed
        notes when the folder changed since the last look, and record each one whose chat is decided. The pages are
        told when the folder or a record changed."""
        converted = frozenset(self.folder.convert_loose_lines())
        # Until a first pass completes, every change found was made while nobody watched.
        is_starting = not self._is_started
        if is_starting and not self.folder.has_last_seen():
            self.folder.adopt()
        fingerprint = _folder_fingerprint(self.folder.paths.memory_dir)
        is_folder_changed = self._fingerprint is not None and fingerprint != self._fingerprint
        if fingerprint != self._fingerprint:
            self._pending_by_note_file = {
                note_file: self._pending_by_note_file.get(note_file)
                or _PendingNote(first_found_at=now, is_unwatched=is_starting, is_converted=note_file in converted)
                for note_file in self.folder.pending()
            }
        is_recorded = self._record_what_is_placed(now)
        self._fingerprint = fingerprint
        self._is_started = True
        if is_folder_changed or is_recorded:
            self.broadcast_memory_changes_updated()

    def _record_what_is_placed(self, now: float) -> bool:
        """Record each waiting change whose chat is decided; whether any record changed."""
        is_any_watched = any(not pending.is_unwatched for pending in self._pending_by_note_file.values())
        evidence = self._evidence_of_chats_mid_turn() if is_any_watched else ()
        is_recorded = False
        for note_file, pending in list(self._pending_by_note_file.items()):
            if pending.is_unwatched:
                place = None
            else:
                is_wait_over = now - pending.first_found_at >= MEMORY_PLACE_WAIT_SECONDS
                decision = decide_place(note_file, evidence, is_wait_over, is_converted=pending.is_converted)
                if decision.verdict is PlaceVerdict.WAIT:
                    continue
                place = decision.place
            change = self.folder.record(note_file, place)
            del self._pending_by_note_file[note_file]
            is_recorded = is_recorded or change is not None
        return is_recorded

    def _evidence_of_chats_mid_turn(self) -> tuple[TurnEvidence, ...]:
        return tuple(
            read_turn_evidence(chat_id, self.read_tail_events(chat_id, _TURN_TAIL_EVENT_COUNT) or ())
            for chat_id in sorted(self._last_mid_turn_at_by_chat)
        )
