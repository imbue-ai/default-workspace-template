"""Finding what an agent changed in the memory folder, and recording it per note."""

import time
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from agent_memory.changes import ChangeHistory
from agent_memory.changes import MAX_CHANGE_RECORDS
from agent_memory.changes import changed_keys
from agent_memory.changes import kept_conversions
from agent_memory.changes import kept_removals
from agent_memory.changes import next_change_id
from agent_memory.data_types import ChangeKind
from agent_memory.data_types import ChangedFile
from agent_memory.data_types import ConvertedLine
from agent_memory.data_types import RemovedNote
from agent_memory.folder import MemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.primitives import NoteId
from agent_memory.testing import append_as_agent
from agent_memory.testing import note_text
from agent_memory.testing import place_in_turn
from agent_memory.testing import write_as_agent

TEA = note_text("tea", "likes tea", "The user likes tea.")
COFFEE = note_text("coffee", "no coffee", "The user drinks no coffee.")


@pytest.fixture
def adopted(folder: MemoryFolder, paths: MemoryPaths) -> MemoryFolder:
    """A folder with an index heading, already taken as it is."""
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    return folder


def test_the_first_start_takes_the_folder_as_it_is(folder: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA)
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes tea\n")
    assert not folder.has_last_seen()
    folder.adopt()
    assert folder.has_last_seen()
    assert folder.pending() == ()


def test_a_new_note_with_its_index_line_is_one_added_change(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA)
    append_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes tea\n")
    assert adopted.pending() == ("tea.md",)
    change = adopted.record("tea.md", place_in_turn("turn-1", "message-1"))
    assert change is not None
    assert (change.kind, change.title, change.note_file) == (ChangeKind.ADDED, "Tea", "tea.md")
    assert change.files == (
        ChangedFile(name="MEMORY.md", before=None, after="- [Tea](tea.md) — likes tea", is_index_lines=True),
        ChangedFile(name="tea.md", before=None, after=TEA, is_index_lines=False),
    )
    assert adopted.pending() == ()
    assert adopted.list_changes() == (change,)


def test_two_notes_written_at_once_are_two_pending_notes(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA)
    write_as_agent(paths, "coffee.md", COFFEE)
    append_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — tea\n- [Coffee](coffee.md) — coffee\n")
    assert adopted.pending() == ("coffee.md", "tea.md")


def test_an_edit_to_the_index_s_other_lines_is_an_index_change(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "MEMORY.md", "# My notes\nNotes the agent keeps.\n")
    assert adopted.pending() == (None,)
    change = adopted.record(None, place_in_turn("turn-1", "message-1"))
    assert change is not None
    assert (change.kind, change.note_file) == (ChangeKind.INDEX, None)
    assert change.files == (
        ChangedFile(
            name="MEMORY.md", before="# Index", after="# My notes\nNotes the agent keeps.", is_index_lines=True
        ),
    )


def test_writes_to_one_note_in_one_turn_fold_into_one_change(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", "v1")
    adopted.record("tea.md", None)
    write_as_agent(paths, "tea.md", "v2")
    first = adopted.record("tea.md", place_in_turn("turn-1", "message-1"))
    write_as_agent(paths, "tea.md", "v3")
    second = adopted.record("tea.md", place_in_turn("turn-1", "message-2"))
    assert first is not None and second is not None
    assert second.change_id == first.change_id
    assert second.files == (ChangedFile(name="tea.md", before="v1", after="v3", is_index_lines=False),)
    assert second.place == place_in_turn("turn-1", "message-1")
    assert len(adopted.list_changes()) == 2


def test_writes_to_one_note_in_two_turns_are_two_changes(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", "v1")
    adopted.record("tea.md", place_in_turn("turn-1", "message-1"))
    write_as_agent(paths, "tea.md", "v2")
    adopted.record("tea.md", place_in_turn("turn-2", "message-2"))
    first, second = adopted.list_changes()
    assert (first.kind, second.kind) == (ChangeKind.ADDED, ChangeKind.CHANGED)
    assert second.files == (ChangedFile(name="tea.md", before="v1", after="v2", is_index_lines=False),)


def test_changes_with_no_chat_never_fold(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", "v1")
    adopted.record("tea.md", None)
    write_as_agent(paths, "tea.md", "v2")
    adopted.record("tea.md", None)
    assert len(adopted.list_changes()) == 2


def test_a_note_put_back_within_the_turn_leaves_no_change(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", "v1")
    adopted.record("tea.md", None)
    write_as_agent(paths, "tea.md", "v2")
    change = adopted.record("tea.md", place_in_turn("turn-1", "message-1"))
    assert change is not None
    write_as_agent(paths, "tea.md", "v1")
    assert adopted.record("tea.md", place_in_turn("turn-1", "message-1")) is None
    assert [kept.kind for kept in adopted.list_changes()] == [ChangeKind.ADDED]
    assert not (paths.changes_dir / f"{change.change_id}.json").exists()


def test_recording_one_note_leaves_another_note_s_later_write_pending(
    adopted: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "tea.md", TEA)
    append_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — tea\n")
    assert adopted.pending() == ("tea.md",)
    write_as_agent(paths, "coffee.md", COFFEE)
    append_as_agent(paths, "MEMORY.md", "- [Coffee](coffee.md) — coffee\n")
    adopted.record("tea.md", place_in_turn("turn-1", "message-1"))
    assert adopted.pending() == ("coffee.md",)


def test_a_note_another_instance_recorded_is_not_recorded_again(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA)
    assert adopted.pending() == ("tea.md",)
    other = MemoryFolder(paths=paths)
    assert other.record("tea.md", None) is not None
    assert adopted.record("tea.md", place_in_turn("turn-1", "message-1")) is None
    assert len(adopted.list_changes()) == 1


def test_a_last_seen_copy_that_does_not_parse_is_as_good_as_none(
    folder: MemoryFolder, paths: MemoryPaths, warnings_logged: list[str]
) -> None:
    paths.state_dir.mkdir(parents=True)
    paths.last_seen_path.write_text("{")
    write_as_agent(paths, "tea.md", TEA)
    assert not folder.has_last_seen()
    assert folder.pending() == ()
    assert any("last-seen" in message for message in warnings_logged)


def test_a_record_with_no_last_seen_copy_takes_the_folder_as_it_is(folder: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA)
    assert folder.record("tea.md", None) is None
    assert folder.has_last_seen()
    assert folder.list_changes() == ()


def test_the_history_keeps_the_newest_changes(adopted: MemoryFolder, paths: MemoryPaths) -> None:
    for number in range(MAX_CHANGE_RECORDS + 1):
        write_as_agent(paths, "tea.md", f"v{number}")
        adopted.record("tea.md", None)
    changes = adopted.list_changes()
    assert len(changes) == MAX_CHANGE_RECORDS
    assert changes[0].files[0].after == "v1"
    assert changes[-1].files[0].after == f"v{MAX_CHANGE_RECORDS}"


def test_a_new_change_id_sorts_after_the_newest_even_in_the_same_microsecond() -> None:
    moment = datetime(2026, 12, 16, 10, 0, 0, 5, tzinfo=timezone.utc)
    first = next_change_id(None, moment)
    second = next_change_id(first, moment)
    third = next_change_id(second, moment - timedelta(seconds=1))
    assert first.startswith("20261216T100000000005-")
    assert second.startswith("20261216T100000000006-")
    assert first < second < third


def test_removals_older_than_ninety_days_are_dropped() -> None:
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    old = RemovedNote(title="Old", note_file="old.md", removed_at=now - timedelta(days=91))
    recent = RemovedNote(title="Recent", note_file="recent.md", removed_at=now - timedelta(days=89))
    assert kept_removals((old, recent), now) == (recent,)


def test_conversions_older_than_ninety_days_are_dropped_though_their_notes_are_there() -> None:
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    old = ConvertedLine(line_note_id=NoteId("index-old"), note_id=NoteId("old"), converted_at=now - timedelta(days=91))
    recent = ConvertedLine(
        line_note_id=NoteId("index-recent"), note_id=NoteId("recent"), converted_at=now - timedelta(days=89)
    )
    assert kept_conversions((old, recent), now, {"old", "recent"}) == (recent,)


def test_the_last_seen_copy_is_stored_without_the_notes_written_straight_into_the_index(paths: MemoryPaths) -> None:
    history = ChangeHistory(paths=paths)
    history.write_last_seen({"MEMORY.md": "# Index\n- Likes tea\n- [Coffee](coffee.md) — no coffee\n  * nested\n"})
    assert history.read_last_seen() == {"MEMORY.md": "# Index\n- [Coffee](coffee.md) — no coffee\n"}


@pytest.mark.parametrize("separator", [" ", "\x0c"], ids=["line separator", "form feed"])
def test_the_last_seen_copy_leaves_out_a_note_written_into_the_index_holding_another_line_break_character(
    paths: MemoryPaths, separator: str
) -> None:
    history = ChangeHistory(paths=paths)
    history.write_last_seen({"MEMORY.md": f"# Index\n- Likes tea{separator}and coffee\n"})
    assert history.read_last_seen() == {"MEMORY.md": "# Index\n"}


def test_conversions_whose_notes_are_gone_are_dropped() -> None:
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    kept = ConvertedLine(line_note_id=NoteId("index-kept"), note_id=NoteId("kept"), converted_at=now)
    gone = ConvertedLine(line_note_id=NoteId("index-gone"), note_id=NoteId("gone"), converted_at=now)
    assert kept_conversions((kept, gone), now, {"kept"}) == (kept,)


def test_changed_keys_names_each_note_whose_file_or_index_lines_differ_and_the_index_only_key_last() -> None:
    last_seen = {
        "MEMORY.md": "# Index\n- [Tea](tea.md) — likes tea\n- [Coffee](coffee.md) — no coffee\n- [Milk](milk.md) — oat\n",
        "tea.md": TEA,
        "coffee.md": COFFEE,
        "milk.md": "oat milk",
        "gone.md": "gone",
    }
    current = {
        "MEMORY.md": "# Memories\n- [Tea](tea.md) — likes green tea\n- [Coffee](coffee.md) — no coffee\n"
        "- [Milk](milk.md) — oat\n- [New](new.md) — new\n",
        "tea.md": TEA,
        "coffee.md": COFFEE + "More.\n",
        "milk.md": "oat milk",
        "new.md": "new",
    }
    assert changed_keys(last_seen, current) == ("coffee.md", "gone.md", "new.md", "tea.md", "")


def test_changed_keys_takes_the_index_losing_its_final_newline_as_no_change() -> None:
    last_seen = {"MEMORY.md": "- [Tea](tea.md) — likes tea\n", "tea.md": TEA}
    current = {"MEMORY.md": "- [Tea](tea.md) — likes tea", "tea.md": TEA}
    assert changed_keys(last_seen, current) == ()


def test_changed_keys_stays_fast_as_the_notes_grow() -> None:
    """Finding one change takes time in step with the number of notes, not its square, which for these 3000 notes
    would take some 30 s."""
    count = 3000
    index = "".join(f"- [Note {i}](note_{i}.md) — a note\n" for i in range(count))
    last_seen = {"MEMORY.md": index, **{f"note_{i}.md": f"Note {i}." for i in range(count)}}
    current = {**last_seen, "note_7.md": "Note 7, changed."}
    started_at = time.monotonic()
    assert changed_keys(last_seen, current) == ("note_7.md",)
    assert time.monotonic() - started_at < 3.0
