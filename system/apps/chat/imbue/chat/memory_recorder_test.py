import os
from pathlib import Path
from typing import Any

import pytest
from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangePlace
from agent_memory.data_types import MemoryChange
from agent_memory.errors import IndexBusyError
from agent_memory.folder import MemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.paths import REPO_ROOT_ENV
from agent_memory.paths import paths_under_repo_root
from agent_memory.primitives import NoteId
from agent_memory.testing import ChangeCounter
from agent_memory.testing import append_as_agent
from agent_memory.testing import note_draft
from agent_memory.testing import note_text
from agent_memory.testing import write_as_agent
from pydantic import Field

from imbue.chat.activity_state import ActivityState
from imbue.chat.agent_manager import AgentManager
from imbue.chat.config import Config
from imbue.chat.harnesses.events import DisplayKind
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.main import build_production_state
from imbue.chat.memory_recorder import MemoryRecorder
from imbue.chat.memory_recorder import PlaceDecision
from imbue.chat.memory_recorder import PlaceVerdict
from imbue.chat.memory_recorder import TurnEvidence
from imbue.chat.memory_recorder import chats_mid_turn
from imbue.chat.memory_recorder import decide_place
from imbue.chat.memory_recorder import fingerprint_of_entries
from imbue.chat.memory_recorder import read_turn_evidence
from imbue.chat.models import AgentStateItem
from imbue.chat.primitives import ChatId
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import wait_until_true
from imbue.chat.worker_labels import AGENT_CREATED_LABEL_KEY
from imbue.chat.worker_labels import LEAD_AGENT_LABEL
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel

_CHAT_A = ChatId("agent-aaaa")
_CHAT_B = ChatId("agent-bbbb")


def _evidence(chat_id: ChatId, named: tuple[str, ...] = (), after_event_id: str | None = "msg") -> TurnEvidence:
    return TurnEvidence(
        chat_id=chat_id,
        after_event_id=None if after_event_id is None else f"{after_event_id}-{chat_id}",
        turn_event_id=f"turn-{chat_id}",
        named_files=frozenset(named),
    )


def _place_in(evidence: TurnEvidence) -> ChangePlace:
    assert evidence.after_event_id is not None
    return ChangePlace(
        chat_id=evidence.chat_id, after_event_id=evidence.after_event_id, turn_event_id=evidence.turn_event_id
    )


# Deciding the chat


def test_the_one_chat_whose_turn_names_the_file_gets_the_change() -> None:
    chat_a, chat_b = _evidence(_CHAT_A, named=("tea.md",)), _evidence(_CHAT_B)
    decision = decide_place("tea.md", (chat_a, chat_b), is_wait_over=False, is_converted=False)
    assert decision.verdict is PlaceVerdict.PLACED
    assert decision.place == _place_in(chat_a)


def test_the_only_chat_mid_turn_gets_a_change_no_chat_names() -> None:
    chat_a = _evidence(_CHAT_A)
    decision = decide_place("tea.md", (chat_a,), is_wait_over=False, is_converted=False)
    assert decision.verdict is PlaceVerdict.PLACED
    assert decision.place == _place_in(chat_a)


def test_once_the_wait_is_over_a_change_no_chat_names_gets_no_chat_even_with_one_chat_left() -> None:
    chat_a = _evidence(_CHAT_A)
    assert decide_place("tea.md", (chat_a,), is_wait_over=True, is_converted=False).verdict is PlaceVerdict.NO_CHAT
    assert decide_place("tea.md", (chat_a,), is_wait_over=True, is_converted=True).verdict is PlaceVerdict.NO_CHAT
    named = _evidence(_CHAT_A, named=("tea.md",))
    assert decide_place("tea.md", (named,), is_wait_over=True, is_converted=False).verdict is PlaceVerdict.PLACED


def test_two_chats_mid_turn_naming_nothing_wait_for_their_transcripts_then_get_no_chat() -> None:
    evidence = (_evidence(_CHAT_A), _evidence(_CHAT_B))
    assert decide_place("tea.md", evidence, is_wait_over=False, is_converted=False) == PlaceDecision(
        verdict=PlaceVerdict.WAIT, place=None
    )
    assert decide_place("tea.md", evidence, is_wait_over=True, is_converted=False) == PlaceDecision(
        verdict=PlaceVerdict.NO_CHAT, place=None
    )


def test_a_change_two_chats_name_goes_in_no_chat_at_once() -> None:
    evidence = (_evidence(_CHAT_A, named=("tea.md",)), _evidence(_CHAT_B, named=("tea.md",)))
    assert decide_place("tea.md", evidence, is_wait_over=False, is_converted=False).verdict is PlaceVerdict.NO_CHAT


def test_a_chat_whose_turn_has_no_agent_message_yet_is_waited_for_then_given_up_on() -> None:
    evidence = (_evidence(_CHAT_A, named=("tea.md",), after_event_id=None),)
    assert decide_place("tea.md", evidence, is_wait_over=False, is_converted=False).verdict is PlaceVerdict.WAIT
    assert decide_place("tea.md", evidence, is_wait_over=True, is_converted=False).verdict is PlaceVerdict.NO_CHAT


def test_a_change_while_no_chat_is_mid_turn_goes_in_no_chat_at_once() -> None:
    assert decide_place("tea.md", (), is_wait_over=False, is_converted=False).verdict is PlaceVerdict.NO_CHAT


def test_a_change_to_the_index_s_other_lines_goes_to_the_chat_naming_the_index() -> None:
    chat_a, chat_b = _evidence(_CHAT_A), _evidence(_CHAT_B, named=("MEMORY.md",))
    assert decide_place(None, (chat_a, chat_b), is_wait_over=False, is_converted=False).place == _place_in(chat_b)


def test_a_note_converted_from_a_line_of_the_index_goes_to_the_one_chat_naming_the_index() -> None:
    chat_a, chat_b = _evidence(_CHAT_A), _evidence(_CHAT_B, named=("MEMORY.md",))
    decision = decide_place("likes-green-tea.md", (chat_a, chat_b), is_wait_over=False, is_converted=True)
    assert decision.verdict is PlaceVerdict.PLACED
    assert decision.place == _place_in(chat_b)


def test_a_note_converted_from_a_line_of_the_index_goes_to_no_chat_when_two_name_the_index() -> None:
    evidence = (_evidence(_CHAT_A, named=("MEMORY.md",)), _evidence(_CHAT_B, named=("MEMORY.md",)))
    decision = decide_place("likes-green-tea.md", evidence, is_wait_over=False, is_converted=True)
    assert decision.verdict is PlaceVerdict.NO_CHAT


def test_the_chat_naming_the_note_wins_over_one_naming_only_the_index() -> None:
    chat_a, chat_b = _evidence(_CHAT_A, named=("tea.md",)), _evidence(_CHAT_B, named=("MEMORY.md",))
    decision = decide_place("tea.md", (chat_a, chat_b), is_wait_over=False, is_converted=True)
    assert decision.place == _place_in(chat_a)


def test_another_writer_s_note_does_not_go_to_a_chat_that_named_the_index_for_its_own_save() -> None:
    saving_tea = _evidence(_CHAT_A, named=("tea.md", "MEMORY.md"))
    running_a_worker = _evidence(_CHAT_B)
    assert (
        decide_place("w.md", (saving_tea, running_a_worker), is_wait_over=False, is_converted=False).verdict
        is PlaceVerdict.WAIT
    )
    assert (
        decide_place("w.md", (saving_tea, running_a_worker), is_wait_over=True, is_converted=False).verdict
        is PlaceVerdict.NO_CHAT
    )


# One chat's current turn


def _user_message(event_id: str, display: str | None = None) -> dict[str, Any]:
    event: dict[str, Any] = {"type": "user_message", "event_id": event_id, "content": "hello"}
    if display is not None:
        event["display"] = display
    return event


def _agent_message(event_id: str, memory_files: tuple[str, ...] = ()) -> dict[str, Any]:
    tool_call: dict[str, Any] = {"tool_call_id": f"call-{event_id}", "tool_name": "Write"}
    if memory_files:
        tool_call["memory_files"] = list(memory_files)
    return {"type": "assistant_message", "event_id": event_id, "text": "", "tool_calls": [tool_call]}


def test_the_evidence_is_the_current_turn_s_alone() -> None:
    events = [
        _user_message("user-1"),
        _agent_message("agent-1", memory_files=("tea.md",)),
        _user_message("user-2"),
        _agent_message("agent-2", memory_files=("coffee.md",)),
        _user_message("skill-body", display=DisplayKind.SKILL_EXPANSION),
        _agent_message("agent-3"),
        {"type": "tool_result", "event_id": "result-3", "tool_call_id": "call-agent-3"},
    ]
    assert read_turn_evidence(_CHAT_A, events) == TurnEvidence(
        chat_id=_CHAT_A, after_event_id="agent-3", turn_event_id="user-2", named_files=frozenset({"coffee.md"})
    )


def test_a_turn_that_opened_before_the_tail_opens_at_its_oldest_event() -> None:
    events = [_agent_message("agent-1", memory_files=("tea.md",)), _agent_message("agent-2")]
    evidence = read_turn_evidence(_CHAT_A, events)
    assert (evidence.turn_event_id, evidence.after_event_id) == ("agent-1", "agent-2")
    assert evidence.named_files == {"tea.md"}


def test_a_turn_with_no_agent_message_yet_has_no_anchor() -> None:
    evidence = read_turn_evidence(_CHAT_A, [_agent_message("agent-1"), _user_message("user-2")])
    assert (evidence.turn_event_id, evidence.after_event_id) == ("user-2", None)


# The chats mid-turn


def _chats_mid_turn_of(manager: AgentManager) -> frozenset[ChatId]:
    return chats_mid_turn(manager.get_agents(), manager.chat_id_of_agent)


def test_a_chat_is_mid_turn_while_its_agent_thinks(agent_manager: AgentManager) -> None:
    seed_agent_state(agent_manager, _CHAT_A, name="a", state="WAITING", activity_state=ActivityState.THINKING)
    seed_agent_state(agent_manager, _CHAT_B, name="b", state="WAITING", activity_state=ActivityState.IDLE)
    assert _chats_mid_turn_of(agent_manager) == {_CHAT_A}


def _seed_worker(manager: AgentManager, agent_id: str, lead_chat_id: str, activity_state: ActivityState) -> None:
    labels = {AGENT_CREATED_LABEL_KEY: "true", LEAD_AGENT_LABEL: lead_chat_id}
    seed_agent_state(manager, agent_id, name=agent_id, state="WAITING", labels=labels, activity_state=activity_state)


def test_a_chat_is_mid_turn_while_a_worker_it_launched_runs(agent_manager: AgentManager) -> None:
    seed_agent_state(agent_manager, _CHAT_A, name="a", state="WAITING", activity_state=ActivityState.IDLE)
    _seed_worker(agent_manager, "agent-worker", _CHAT_A, ActivityState.TOOL_RUNNING)
    assert _chats_mid_turn_of(agent_manager) == {_CHAT_A}


def test_a_chat_is_mid_turn_while_a_worker_of_its_worker_runs(agent_manager: AgentManager) -> None:
    seed_agent_state(agent_manager, _CHAT_A, name="a", state="WAITING", activity_state=ActivityState.IDLE)
    _seed_worker(agent_manager, "agent-worker", _CHAT_A, ActivityState.IDLE)
    _seed_worker(agent_manager, "agent-worker-of-worker", "agent-worker", ActivityState.THINKING)
    assert _chats_mid_turn_of(agent_manager) == {_CHAT_A}


def test_a_room_mid_turn_is_never_a_chat_mid_turn(agent_manager: AgentManager) -> None:
    seed_agent_state(
        agent_manager,
        _CHAT_A,
        name="a",
        state="WAITING",
        harness=HarnessType.ROOM,
        activity_state=ActivityState.THINKING,
    )
    assert _chats_mid_turn_of(agent_manager) == frozenset()


def test_a_worker_whose_lead_is_unknown_gives_no_chat(agent_manager: AgentManager) -> None:
    _seed_worker(agent_manager, "agent-worker", "agent-gone", ActivityState.THINKING)
    assert _chats_mid_turn_of(agent_manager) == frozenset()


# The recorder


class _Clock(MutableModel):
    """A settable monotonic clock."""

    now: float = Field(default=1000.0, description="What the clock reads")

    def read(self) -> float:
        return self.now


class _Transcripts(MutableModel):
    """The chats' transcript tails the recorder reads."""

    events_by_chat: dict[ChatId, list[dict[str, Any]]] = Field(default_factory=dict, description="Each chat's tail")
    failed_reads_left: int = Field(default=0, description="How many more reads fail with an unexpected error")
    unreadable_chat_id: ChatId | None = Field(default=None, description="A chat whose every read fails")

    def read_tail(self, chat_id: ChatId, limit: int) -> list[dict[str, Any]] | None:
        if chat_id == self.unreadable_chat_id:
            raise RuntimeError("this chat's transcript cannot be read")
        if self.failed_reads_left > 0:
            self.failed_reads_left = self.failed_reads_left - 1
            raise RuntimeError("the transcript watcher could not start")
        events = self.events_by_chat.get(chat_id)
        return None if events is None else events[-limit:]


class _RecorderFolder(MemoryFolder):
    """The recorder's folder: it counts the calls that read the notes, and an agent keeps writing its index through
    the first ``busy_calls_left`` records and adoptions."""

    busy_calls_left: int = Field(description="How many more records or adoptions run out of tries")
    note_reads: int = Field(default=0, description="How many calls read the notes to find or record a change")
    unreadable_reads_left: int = Field(default=0, description="How many more finds of the changed notes fail")

    def _refuse_while_busy(self) -> None:
        if self.busy_calls_left > 0:
            self.busy_calls_left = self.busy_calls_left - 1
            raise IndexBusyError("The memory index kept changing, so nothing was saved. Try again.")

    def adopt(self) -> None:
        self._refuse_while_busy()
        super().adopt()

    def pending(self) -> tuple[str | None, ...]:
        self.note_reads = self.note_reads + 1
        if self.unreadable_reads_left > 0:
            self.unreadable_reads_left = self.unreadable_reads_left - 1
            raise FileNotFoundError("a note vanished while the folder was read")
        return super().pending()

    def record(self, note_file: str | None, place: ChangePlace | None) -> MemoryChange | None:
        self.note_reads = self.note_reads + 1
        self._refuse_while_busy()
        return super().record(note_file, place)


class _Rig(FrozenModel):
    """A recorder over a temporary memory folder, with what drives it and what it is heard through."""

    paths: MemoryPaths = Field(description="The temporary memory folder and its state")
    recorder: MemoryRecorder = Field(description="The recorder under test")
    recorder_folder: _RecorderFolder = Field(description="The folder the recorder writes through")
    clock: _Clock = Field(description="The clock the recorder reads")
    broadcasts: ChangeCounter = Field(description="How many times the recorder told the pages")
    transcripts: _Transcripts = Field(description="Each chat's transcript tail")

    @property
    def folder(self) -> MemoryFolder:
        """The folder as another process sees it."""
        return MemoryFolder(paths=self.paths)


def _rig(manager: AgentManager, tmp_path: Path, busy_calls: int = 0) -> _Rig:
    paths = paths_under_repo_root(tmp_path / "workspace")
    clock = _Clock()
    broadcasts = ChangeCounter()
    transcripts = _Transcripts()
    recorder_folder = _RecorderFolder(paths=paths, busy_calls_left=busy_calls)
    recorder = MemoryRecorder(
        folder=recorder_folder,
        list_agents=manager.get_agents,
        chat_of_agent=manager.chat_id_of_agent,
        read_tail_events=transcripts.read_tail,
        broadcast_memory_changes_updated=broadcasts.heard,
        clock=clock.read,
    )
    return _Rig(
        paths=paths,
        recorder=recorder,
        recorder_folder=recorder_folder,
        clock=clock,
        broadcasts=broadcasts,
        transcripts=transcripts,
    )


def _set_mid_turn(manager: AgentManager, chat_id: ChatId, is_mid_turn: bool) -> None:
    activity_state = ActivityState.THINKING if is_mid_turn else ActivityState.IDLE
    seed_agent_state(manager, chat_id, name=chat_id, state="WAITING", activity_state=activity_state)


def _give_a_turn(rig: _Rig, chat_id: ChatId, memory_files: tuple[str, ...] = ()) -> None:
    """Make the chat's transcript end in a turn: a person's message, then an agent message naming ``memory_files``."""
    rig.transcripts.events_by_chat[chat_id] = [
        _user_message(f"user-{chat_id}"),
        _agent_message(f"agent-{chat_id}", memory_files=memory_files),
    ]


def _place_of_turn_in(chat_id: ChatId) -> ChangePlace:
    return ChangePlace(chat_id=chat_id, after_event_id=f"agent-{chat_id}", turn_event_id=f"user-{chat_id}")


def _save_coffee_as_agent(paths: MemoryPaths) -> None:
    write_as_agent(paths, "coffee.md", note_text("coffee", "drinks no coffee", "Drinks no coffee."))
    append_as_agent(paths, "MEMORY.md", "- [Coffee](coffee.md) — drinks no coffee\n")


def _save_tea_as_agent(paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", note_text("tea", "likes tea", "Likes green tea."))
    append_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes tea\n")


def test_a_note_saved_mid_turn_is_recorded_in_that_chat_and_told_once(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert change.note_file == "tea.md"
    assert change.place == _place_of_turn_in(_CHAT_A)
    assert rig.broadcasts.count == 1


def test_a_note_saved_just_after_a_turn_ended_is_recorded_in_that_chat(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A)
    rig.recorder.look()
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=False)
    rig.clock.now += 3
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert change.place == _place_of_turn_in(_CHAT_A)


def test_a_note_saved_long_after_the_last_turn_ended_is_recorded_with_no_chat(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A)
    rig.recorder.look()
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=False)
    rig.clock.now += 11
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("tea.md", None)


def test_a_note_two_chats_could_have_saved_waits_for_a_transcript_to_name_it(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    for chat_id in (_CHAT_A, _CHAT_B):
        _set_mid_turn(agent_manager, chat_id, is_mid_turn=True)
        _give_a_turn(rig, chat_id)
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()
    assert rig.folder.list_changes() == ()
    assert rig.broadcasts.count == 1

    rig.clock.now += 2
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert change.place == _place_of_turn_in(_CHAT_A)
    assert rig.broadcasts.count == 2


def test_a_note_no_transcript_names_is_recorded_with_no_chat_ten_seconds_after_it_was_first_found(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    for chat_id in (_CHAT_A, _CHAT_B):
        _set_mid_turn(agent_manager, chat_id, is_mid_turn=True)
        _give_a_turn(rig, chat_id)
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)
    rig.recorder.look()

    rig.clock.now += 5
    write_as_agent(rig.paths, "coffee.md", note_text("coffee", "drinks no coffee", "Drinks no coffee."))
    rig.recorder.look()
    rig.clock.now += 4.9
    rig.recorder.look()
    assert rig.folder.list_changes() == ()

    rig.clock.now += 0.1
    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("tea.md", None)
    assert rig.folder.pending() == ("coffee.md",)


def test_the_first_start_takes_the_notes_already_there_as_they_are(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()

    assert rig.folder.list_changes() == ()
    assert rig.folder.has_last_seen()
    _save_coffee_as_agent(rig.paths)
    rig.recorder.look()
    assert [change.note_file for change in rig.folder.list_changes()] == ["coffee.md"]


def test_a_note_saved_while_the_app_was_down_is_recorded_with_no_chat(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    rig.folder.adopt()
    _save_tea_as_agent(rig.paths)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("tea.md", None)


def test_a_note_saved_while_the_app_was_down_stays_no_chat_s_when_the_first_look_fails(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    rig = _rig(agent_manager, tmp_path)
    rig.folder.adopt()
    _save_tea_as_agent(rig.paths)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder_folder.unreadable_reads_left = 1

    rig.recorder.look()
    rig.recorder.look()

    assert any(record.startswith("WARNING") and "memory folder" in record for record in loguru_records)
    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("tea.md", None)


def test_a_line_an_agent_writes_straight_into_the_index_becomes_a_note_saved_in_its_chat(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    write_as_agent(rig.paths, "MEMORY.md", "# Memory\n")
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("MEMORY.md",))
    rig.recorder.look()
    append_as_agent(rig.paths, "MEMORY.md", "- Likes green tea\n")

    rig.recorder.look()

    (note,) = rig.folder.list_notes()
    assert not note.is_index_only
    assert f"]({note.file_name})" in rig.paths.index_path.read_text()
    (change,) = rig.folder.list_changes()
    assert (change.kind, change.note_file, change.place) == (
        ChangeKind.ADDED,
        note.file_name,
        _place_of_turn_in(_CHAT_A),
    )


def test_a_line_written_into_the_index_while_two_chats_work_goes_to_the_one_that_wrote_the_index(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    write_as_agent(rig.paths, "MEMORY.md", "# Memory\n")
    for chat_id in (_CHAT_A, _CHAT_B):
        _set_mid_turn(agent_manager, chat_id, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A)
    _give_a_turn(rig, _CHAT_B, memory_files=("MEMORY.md",))
    rig.recorder.look()
    append_as_agent(rig.paths, "MEMORY.md", "- Likes green tea\n")

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.kind, change.place) == (ChangeKind.ADDED, _place_of_turn_in(_CHAT_B))


def test_a_note_a_worker_saves_beside_another_chat_s_save_waits_rather_than_joining_that_chat(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    for chat_id in (_CHAT_A, _CHAT_B):
        _set_mid_turn(agent_manager, chat_id, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md", "MEMORY.md"))
    _give_a_turn(rig, _CHAT_B)
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)
    write_as_agent(rig.paths, "w.md", note_text("w", "worker's finding", "Found by a worker."))
    append_as_agent(rig.paths, "MEMORY.md", "- [W](w.md) — worker's finding\n")

    rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("tea.md", _place_of_turn_in(_CHAT_A))
    assert rig.folder.pending() == ("w.md",)


def test_the_first_start_gives_a_line_already_in_the_index_a_file_and_records_nothing(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    write_as_agent(rig.paths, "MEMORY.md", "# Memory\n- Likes green tea\n")

    rig.recorder.look()

    (note,) = rig.folder.list_notes()
    assert not note.is_index_only
    assert rig.folder.list_changes() == ()
    assert rig.folder.has_last_seen()
    _save_coffee_as_agent(rig.paths)
    rig.recorder.look()
    assert [change.note_file for change in rig.folder.list_changes()] == ["coffee.md"]


def test_a_look_over_a_folder_unchanged_since_the_last_reads_no_note(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _save_tea_as_agent(rig.paths)
    rig.recorder.look()
    reads_after_the_first_look = rig.recorder_folder.note_reads

    rig.recorder.look()
    rig.clock.now += 5
    rig.recorder.look()

    assert rig.recorder_folder.note_reads == reads_after_the_first_look
    write_as_agent(rig.paths, "tea.md", note_text("tea", "likes tea", "Likes oolong now."))
    rig.recorder.look()
    assert rig.recorder_folder.note_reads > reads_after_the_first_look
    assert rig.broadcasts.count == 1


def test_a_hidden_file_and_one_gone_since_the_listing_are_left_out_of_the_fingerprint(tmp_path: Path) -> None:
    (tmp_path / "tea.md").write_text("tea")
    (tmp_path / "coffee.md").write_text("coffee")
    (tmp_path / ".tea.md.x1.tmp").write_text("a save's temp file")
    with os.scandir(tmp_path) as listing:
        entries = list(listing)
    (tmp_path / "coffee.md").unlink()

    assert [name for name, _, _ in fingerprint_of_entries(entries)] == ["tea.md"]


def test_a_user_s_edit_in_another_app_is_recorded_as_nobody_s_but_told_to_the_pages(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _save_tea_as_agent(rig.paths)
    rig.recorder.look()
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    note = rig.folder.get_note(NoteId("tea"))

    rig.folder.update_note(note.id, note.version, note_draft(note.title, note.summary, "Likes oolong now."))
    rig.recorder.look()

    assert rig.folder.list_changes() == ()
    assert rig.broadcasts.count == 1


def test_a_folder_that_cannot_be_read_is_logged_and_the_next_look_works(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder.look()
    rig.paths.memory_dir.write_text("not a folder")

    rig.recorder.look()

    assert any(record.startswith("WARNING") and "memory folder" in record for record in loguru_records)
    rig.paths.memory_dir.unlink()
    _save_tea_as_agent(rig.paths)
    rig.recorder.look()
    (change,) = rig.folder.list_changes()
    assert change.place == _place_of_turn_in(_CHAT_A)


def test_an_unexpected_error_reading_a_transcript_is_logged_and_the_next_look_records(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)
    rig.transcripts.failed_reads_left = 1

    rig.recorder.look()

    assert rig.folder.list_changes() == ()
    assert any(record.startswith("ERROR") and "memory" in record for record in loguru_records)
    rig.recorder.look()
    (change,) = rig.folder.list_changes()
    assert change.place == _place_of_turn_in(_CHAT_A)


def test_a_note_two_chats_could_have_saved_gets_no_chat_after_an_unreadable_one_stops_counting(
    agent_manager: AgentManager, tmp_path: Path
) -> None:
    rig = _rig(agent_manager, tmp_path)
    for chat_id in (_CHAT_A, _CHAT_B):
        _set_mid_turn(agent_manager, chat_id, is_mid_turn=True)
        _give_a_turn(rig, chat_id)
    rig.transcripts.unreadable_chat_id = _CHAT_B
    rig.recorder.look()
    write_as_agent(rig.paths, "w.md", note_text("w", "a worker's finding", "Found by a worker."))
    append_as_agent(rig.paths, "MEMORY.md", "- [W](w.md) — a worker's finding\n")
    rig.recorder.look()
    rig.clock.now += 2
    _set_mid_turn(agent_manager, _CHAT_B, is_mid_turn=False)

    for _ in range(12):
        rig.clock.now += 1
        rig.recorder.look()

    (change,) = rig.folder.list_changes()
    assert (change.note_file, change.place) == ("w.md", None)


class _AgentListFailingOnce(MutableModel):
    """The agent manager's agent list, whose first read fails with an unexpected error."""

    model_config = {"arbitrary_types_allowed": True}

    manager: AgentManager = Field(description="Where the agents are read once the first read has failed")
    is_failed: bool = Field(default=False, description="Whether the first read has failed yet")

    def list_agents(self) -> list[AgentStateItem]:
        if not self.is_failed:
            self.is_failed = True
            raise RuntimeError("the agent list could not be read")
        return self.manager.get_agents()


def test_an_unexpected_error_listing_the_agents_is_logged_and_the_next_look_runs(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    paths = paths_under_repo_root(tmp_path / "workspace")
    agents = _AgentListFailingOnce(manager=agent_manager)
    recorder = MemoryRecorder(
        folder=MemoryFolder(paths=paths),
        list_agents=agents.list_agents,
        chat_of_agent=agent_manager.chat_id_of_agent,
        read_tail_events=_Transcripts().read_tail,
        broadcast_memory_changes_updated=ChangeCounter().heard,
    )

    recorder.look()
    assert not MemoryFolder(paths=paths).has_last_seen()
    assert any(record.startswith("ERROR") and "memory" in record for record in loguru_records)
    recorder.look()
    assert MemoryFolder(paths=paths).has_last_seen()


def test_a_record_refused_while_an_agent_keeps_writing_the_index_is_tried_again_on_the_next_look(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    rig = _rig(agent_manager, tmp_path)
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    _give_a_turn(rig, _CHAT_A, memory_files=("tea.md",))
    rig.recorder.look()
    _save_tea_as_agent(rig.paths)
    rig.recorder_folder.busy_calls_left = 1

    rig.recorder.look()

    assert rig.folder.list_changes() == ()
    assert any(record.startswith("WARNING") and "kept changing" in record for record in loguru_records)
    rig.recorder.look()
    (change,) = rig.folder.list_changes()
    assert change.place == _place_of_turn_in(_CHAT_A)


def test_a_first_start_refused_while_an_agent_keeps_writing_the_index_adopts_on_the_next_look(
    agent_manager: AgentManager, tmp_path: Path, loguru_records: list[str]
) -> None:
    rig = _rig(agent_manager, tmp_path, busy_calls=1)
    _save_tea_as_agent(rig.paths)

    rig.recorder.look()

    assert not rig.folder.has_last_seen()
    assert any(record.startswith("WARNING") and "kept changing" in record for record in loguru_records)
    rig.recorder.look()
    assert rig.folder.has_last_seen()
    assert rig.folder.list_changes() == ()


def test_a_started_recorder_records_a_note_as_the_folder_changes(agent_manager: AgentManager, tmp_path: Path) -> None:
    paths = paths_under_repo_root(tmp_path / "workspace")
    write_as_agent(paths, "MEMORY.md", "# Memory\n")
    transcripts = _Transcripts()
    recorder = MemoryRecorder(
        folder=MemoryFolder(paths=paths),
        list_agents=agent_manager.get_agents,
        chat_of_agent=agent_manager.chat_id_of_agent,
        read_tail_events=transcripts.read_tail,
        broadcast_memory_changes_updated=ChangeCounter().heard,
    )
    _set_mid_turn(agent_manager, _CHAT_A, is_mid_turn=True)
    transcripts.events_by_chat[_CHAT_A] = [_user_message("user-1"), _agent_message("agent-1")]
    recorder.start()
    try:
        wait_until_true(MemoryFolder(paths=paths).has_last_seen, 5.0, "the first look")
        _save_tea_as_agent(paths)
        wait_until_true(lambda: bool(MemoryFolder(paths=paths).list_changes()), 5.0, "recording the note")
    finally:
        recorder.stop()
    (change,) = MemoryFolder(paths=paths).list_changes()
    assert change.place == ChangePlace(chat_id=_CHAT_A, after_event_id="agent-1", turn_event_id="user-1")


@pytest.mark.parametrize("is_secondary", [False, True])
def test_only_the_live_chat_records_and_a_preview_reads_the_memories_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_secondary: bool
) -> None:
    monkeypatch.setenv(REPO_ROOT_ENV, str(tmp_path / "workspace"))
    state = build_production_state(Config(chat_data_dir=tmp_path / "chat-data"), is_secondary=is_secondary)
    try:
        assert (state.memory_recorder is None) is is_secondary
        assert state.memory_folder.is_read_only is is_secondary
        assert state.memory_folder.paths == paths_under_repo_root(tmp_path / "workspace")
    finally:
        state.shutdown()
