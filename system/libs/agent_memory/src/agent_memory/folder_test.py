"""The user's own edits, undo and removal, and the folder's lock across processes."""

import multiprocessing
from collections.abc import Callable
from datetime import datetime
from datetime import timezone
from typing import Final

import pytest

from agent_memory.changes import ChangeHistory
from agent_memory.data_types import ChangeKind
from agent_memory.data_types import MemoryChange
from agent_memory.data_types import NoteDraft
from agent_memory.errors import ChangeNotFoundError
from agent_memory.errors import ChangedSinceError
from agent_memory.errors import IndexBusyError
from agent_memory.errors import InvalidNoteError
from agent_memory.errors import MemoryReadOnlyError
from agent_memory.errors import NoteChangedError
from agent_memory.errors import UndoNotOfferedError
from agent_memory.folder import MemoryFolder
from agent_memory.mock_memory_folder_test import AgentAppendingAfterAWriteMemoryFolder
from agent_memory.mock_memory_folder_test import AgentWritingMemoryFolder
from agent_memory.mock_memory_folder_test import IndexOutrunByAnAgentMemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion
from agent_memory.testing import create_notes_in_a_loop
from agent_memory.testing import every_file_text_under
from agent_memory.testing import note_draft
from agent_memory.testing import note_text
from agent_memory.testing import place_in_turn
from agent_memory.testing import save_a_note_in_a_loop
from agent_memory.testing import write_as_agent

# The marker a test searches the state files for is an upper-case word, which no change id or timestamp can hold.
SECRET_MARKER: Final[str] = "SECRETX"
SECRET_BODY: Final[str] = f"The door code is {SECRET_MARKER}-BODY."
TEA_V1 = note_text("tea", "likes tea", "The user likes tea.")
TEA_V2 = note_text("tea", "likes green tea", "The user likes green tea.")
TEA_LINE_V1 = "- [Tea](tea.md) — likes tea"
TEA_LINE_V2 = "- [Tea](tea.md) — likes green tea"


@pytest.fixture
def with_tea(folder: MemoryFolder, paths: MemoryPaths) -> MemoryFolder:
    """A folder holding one note, Tea, already taken as it is."""
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V1}\n")
    folder.adopt()
    return folder


def _agent_changes_tea(folder: MemoryFolder, paths: MemoryPaths, turn_event_id: str) -> MemoryChange:
    write_as_agent(paths, "tea.md", TEA_V2)
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V2}\n")
    change = folder.record("tea.md", place_in_turn(turn_event_id, f"message-{turn_event_id}"))
    assert change is not None and change.kind is ChangeKind.CHANGED
    return change


def _retitled(draft_title: str, folder: MemoryFolder, note_id: str) -> NoteId:
    note = folder.get_note(NoteId(note_id))
    saved = folder.update_note(
        note.id, note.version, NoteDraft(title=draft_title, summary=note.summary, kind=note.kind, body=note.body)
    )
    return saved.id


def test_the_user_s_own_edits_are_never_pending(with_tea: MemoryFolder) -> None:
    created = with_tea.create_note(note_draft("Coffee", "no coffee", "The user drinks no coffee."))
    assert with_tea.pending() == ()
    updated = with_tea.update_note(created.id, created.version, note_draft("Coffee", "decaf only", "Decaf only."))
    assert with_tea.pending() == ()
    with_tea.remove_note(updated.id, updated.version)
    assert with_tea.pending() == ()
    assert with_tea.list_changes() == ()


def test_an_agent_s_unrecorded_change_is_recorded_before_the_user_s_edit_of_that_note(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "tea.md", TEA_V2)
    tea = with_tea.get_note(NoteId("tea"))
    with_tea.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Tea, any kind."))
    (change,) = with_tea.list_changes()
    assert change.place is None
    assert [(item.before, item.after) for item in change.files] == [(TEA_V1, TEA_V2)]
    assert with_tea.pending() == ()


def test_undo_puts_the_note_and_its_index_line_back(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    change = _agent_changes_tea(with_tea, paths, "turn-1")
    undone = with_tea.undo(change.change_id, is_forced=False)
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1
    assert paths.index_path.read_text() == f"# Index\n{TEA_LINE_V1}\n"
    assert undone.undone_at is not None
    assert with_tea.list_changes() == (undone,)
    assert with_tea.pending() == ()


def test_undo_after_a_later_edit_is_refused_unless_forced(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    change = _agent_changes_tea(with_tea, paths, "turn-1")
    tea = with_tea.get_note(NoteId("tea"))
    with_tea.update_note(tea.id, tea.version, note_draft("Tea", "likes green tea", "Sencha, mostly."))
    with pytest.raises(ChangedSinceError):
        with_tea.undo(change.change_id, is_forced=False)
    assert "Sencha" in (paths.memory_dir / "tea.md").read_text()
    with_tea.undo(change.change_id, is_forced=True)
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1
    assert with_tea.pending() == ()


def test_an_added_note_offers_no_undo(folder: MemoryFolder, paths: MemoryPaths) -> None:
    folder.adopt()
    write_as_agent(paths, "tea.md", TEA_V1)
    change = folder.record("tea.md", None)
    assert change is not None and change.kind is ChangeKind.ADDED
    with pytest.raises(UndoNotOfferedError):
        folder.undo(change.change_id, is_forced=True)
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1


def test_an_unknown_change_is_not_found(with_tea: MemoryFolder) -> None:
    unknown = MemoryChangeId("20261216T100000000000-" + "0" * 32)
    with pytest.raises(ChangeNotFoundError):
        with_tea.undo(unknown, is_forced=False)
    with pytest.raises(ChangeNotFoundError):
        with_tea.get_change(unknown)


def test_a_change_is_read_alone_by_its_id(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    change = _agent_changes_tea(with_tea, paths, "turn-1")
    assert with_tea.get_change(change.change_id) == change


def test_removing_a_note_clears_its_text_from_every_record_and_state_file(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    folder.adopt()
    write_as_agent(paths, "secret.md", note_text("secret", "a code", SECRET_BODY))
    write_as_agent(paths, "MEMORY.md", "- [Secret](secret.md) — a code\n")
    folder.record("secret.md", place_in_turn("turn-1", "message-1"))
    write_as_agent(paths, "secret.md", note_text("secret", "a code", SECRET_BODY + " Twice."))
    folder.record("secret.md", place_in_turn("turn-2", "message-2"))
    secret = folder.get_note(NoteId("secret"))
    folder.remove_note(secret.id, secret.version)
    changes = folder.list_changes()
    assert len(changes) == 2
    assert all(change.is_text_removed for change in changes)
    assert all(item.before is None and item.after is None for change in changes for item in change.files)
    assert all(change.title == "" and change.note_file is None for change in changes)
    assert {item.name for change in changes for item in change.files} == {"MEMORY.md", ""}
    assert SECRET_MARKER not in every_file_text_under(paths.state_dir)
    assert "secret" not in _state_text_outside_the_removals_list(paths).lower()
    with pytest.raises(UndoNotOfferedError):
        folder.undo(changes[1].change_id, is_forced=True)


def test_records_follow_a_rename_and_a_removal_after_it_clears_them(folder: MemoryFolder, paths: MemoryPaths) -> None:
    folder.adopt()
    write_as_agent(paths, "secret.md", note_text("secret", "a code", SECRET_BODY))
    write_as_agent(paths, "MEMORY.md", "- [Secret](secret.md) — a code\n")
    folder.record("secret.md", place_in_turn("turn-1", "message-1"))
    new_id = _retitled("Door code", folder, "secret")
    (change,) = folder.list_changes()
    assert change.note_file == "door-code.md"
    assert {item.name for item in change.files} == {"MEMORY.md", "door-code.md"}
    assert change.files[0].after == "- [Secret](door-code.md) — a code"
    assert folder.pending() == ()
    renamed = folder.get_note(new_id)
    folder.remove_note(renamed.id, renamed.version)
    assert SECRET_MARKER not in every_file_text_under(paths.state_dir)


def test_a_forced_undo_after_a_rename_puts_the_earlier_text_under_the_new_name(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    change = _agent_changes_tea(with_tea, paths, "turn-1")
    _retitled("Green tea", with_tea, "tea")
    with pytest.raises(ChangedSinceError):
        with_tea.undo(change.change_id, is_forced=False)
    with_tea.undo(change.change_id, is_forced=True)
    assert not (paths.memory_dir / "tea.md").exists()
    assert (paths.memory_dir / "green-tea.md").read_text() == TEA_V1
    assert paths.index_path.read_text() == "# Index\n- [Tea](green-tea.md) — likes tea\n"
    assert with_tea.pending() == ()


def test_the_first_write_takes_the_folder_as_it_is(folder: MemoryFolder, paths: MemoryPaths) -> None:
    for name in ("one", "two", "three"):
        write_as_agent(paths, f"{name}.md", note_text(name, name, f"Note {name}."))
    assert not folder.has_last_seen()
    folder.create_note(note_draft("Four", "four", "Note four."))
    assert folder.pending() == ()
    assert folder.list_changes() == ()


def test_the_first_write_converts_the_notes_written_into_the_index_and_records_none_of_them(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n- Likes tea\n")
    assert not folder.has_last_seen()
    folder.create_note(note_draft("Coffee", "no coffee", "No coffee."))
    assert [note.id for note in folder.list_notes()] == ["likes-tea", "coffee"]
    assert folder.pending() == ()
    assert folder.list_changes() == ()


def test_a_read_only_folder_reads_and_creates_nothing_and_refuses_changes(paths: MemoryPaths) -> None:
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"{TEA_LINE_V1}\n")
    read_only = MemoryFolder(paths=paths, is_read_only=True)
    assert not read_only.has_last_seen()
    assert read_only.pending() == ()
    assert read_only.list_changes() == ()
    assert [note.id for note in read_only.list_notes()] == ["tea"]
    assert read_only.get_note(NoteId("tea")).summary == "likes tea"
    assert read_only.removed_since(datetime(2026, 1, 1, tzinfo=timezone.utc)) == ()
    assert not paths.state_dir.exists()


def _adopt(folder: MemoryFolder) -> None:
    folder.adopt()


def _record(folder: MemoryFolder) -> None:
    folder.record("tea.md", None)


def _create(folder: MemoryFolder) -> None:
    folder.create_note(note_draft("Coffee", "coffee", "Coffee."))


def _update(folder: MemoryFolder) -> None:
    tea = folder.get_note(NoteId("tea"))
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Changed by a preview."))


def _remove(folder: MemoryFolder) -> None:
    tea = folder.get_note(NoteId("tea"))
    folder.remove_note(tea.id, tea.version)


def _undo(folder: MemoryFolder) -> None:
    folder.undo(MemoryChangeId("20261216T100000000000-" + "1" * 32), is_forced=True)


def _convert(folder: MemoryFolder) -> None:
    folder.convert_loose_lines()


@pytest.mark.parametrize("write", [_adopt, _record, _create, _update, _remove, _undo, _convert])
def test_a_read_only_folder_refuses_every_change_and_writes_nothing(
    paths: MemoryPaths, write: Callable[[MemoryFolder], None]
) -> None:
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"{TEA_LINE_V1}\n- Likes green tea\n")
    read_only = MemoryFolder(paths=paths, is_read_only=True)
    with pytest.raises(MemoryReadOnlyError):
        write(read_only)
    assert not paths.state_dir.exists()
    assert sorted(file.name for file in paths.memory_dir.iterdir()) == ["MEMORY.md", "tea.md"]
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1
    assert paths.index_path.read_text() == f"{TEA_LINE_V1}\n- Likes green tea\n"


def test_removals_are_listed_newest_first(with_tea: MemoryFolder) -> None:
    before = datetime.now(timezone.utc)
    coffee = with_tea.create_note(note_draft("Coffee", "coffee", "Coffee."))
    tea = with_tea.get_note(NoteId("tea"))
    with_tea.remove_note(tea.id, tea.version)
    with_tea.remove_note(coffee.id, coffee.version)
    assert [(removed.title, removed.note_file) for removed in with_tea.removed_since(before)] == [
        ("Coffee", "coffee.md"),
        ("Tea", "tea.md"),
    ]
    assert with_tea.removed_since(datetime.now(timezone.utc)) == ()


def test_notes_two_processes_create_at_once_all_land_with_their_index_lines(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    context = multiprocessing.get_context("spawn")
    workers = [
        context.Process(target=create_notes_in_a_loop, args=(paths, prefix, 50)) for prefix in ("Alpha", "Beta")
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=60)
    assert [worker.exitcode for worker in workers] == [0, 0]
    assert len(list(paths.memory_dir.glob("*-*.md"))) == 100
    assert len(paths.index_path.read_text().splitlines()) == 100
    assert len(folder.list_notes()) == 100


def test_a_save_in_another_process_is_never_recorded_as_an_agent_s_change(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    saver = multiprocessing.get_context("spawn").Process(target=save_a_note_in_a_loop, args=(paths, "tea", 200))
    saver.start()
    looks = 0
    while saver.is_alive() or looks == 0:
        for note_file in with_tea.pending():
            with_tea.record(note_file, place_in_turn("turn-1", "message-1"))
        looks += 1
    saver.join(timeout=60)
    assert saver.exitcode == 0
    assert "saved 199" in (paths.memory_dir / "tea.md").read_text()
    assert with_tea.list_changes() == ()
    assert looks > 1


def test_undo_brings_back_a_note_an_agent_deleted(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    (paths.memory_dir / "tea.md").unlink()
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    change = with_tea.record("tea.md", place_in_turn("turn-1", "message-1"))
    assert change is not None and change.kind is ChangeKind.DELETED
    with_tea.undo(change.change_id, is_forced=False)
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1
    assert paths.index_path.read_text() == f"# Index\n{TEA_LINE_V1}\n"
    assert with_tea.pending() == ()


def test_undo_of_an_index_change_keeps_a_note_line_added_since(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "MEMORY.md", f"# My notes\n{TEA_LINE_V1}\nNotes the agent keeps.\n")
    change = with_tea.record(None, place_in_turn("turn-1", "message-1"))
    assert change is not None and change.kind is ChangeKind.INDEX
    coffee = with_tea.create_note(note_draft("Coffee", "no coffee", "No coffee."))
    with_tea.undo(change.change_id, is_forced=False)
    assert paths.index_path.read_text() == f"# Index\n{TEA_LINE_V1}\n- [Coffee]({coffee.file_name}) — no coffee\n"
    assert with_tea.pending() == ()


def _block_the_index(paths: MemoryPaths) -> None:
    """Make every write of the index fail as a full disk does: a directory where the file goes."""
    paths.index_path.unlink(missing_ok=True)
    paths.index_path.mkdir()


def test_a_note_created_when_the_index_write_fails_is_not_an_agent_s_change(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    _block_the_index(paths)
    with pytest.raises(OSError):
        with_tea.create_note(note_draft("Coffee", "no coffee", "USER-COFFEE"))
    assert (paths.memory_dir / "coffee.md").exists()
    assert "coffee.md" not in with_tea.pending()
    assert with_tea.record("coffee.md", place_in_turn("turn-9", "message-9")) is None


def test_a_save_whose_index_write_fails_is_not_an_agent_s_change(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    tea = with_tea.get_note(NoteId("tea"))
    _block_the_index(paths)
    with pytest.raises(OSError):
        with_tea.update_note(tea.id, tea.version, note_draft("Tea", "likes green tea", "USER-TYPED-TEXT"))
    assert "USER-TYPED-TEXT" in (paths.memory_dir / "tea.md").read_text()
    assert "tea.md" not in with_tea.pending()
    assert with_tea.record("tea.md", place_in_turn("turn-9", "message-9")) is None


def test_a_removal_whose_index_write_fails_removes_nothing_and_can_be_tried_again(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    folder.adopt()
    write_as_agent(paths, "secret.md", note_text("secret", "a code", SECRET_BODY))
    write_as_agent(paths, "MEMORY.md", "- [Secret](secret.md) — a code\n")
    folder.record("secret.md", place_in_turn("turn-1", "message-1"))
    secret = folder.get_note(NoteId("secret"))
    _block_the_index(paths)
    with pytest.raises(OSError):
        folder.remove_note(secret.id, secret.version)
    assert (paths.memory_dir / "secret.md").read_text() == secret.raw
    assert folder.get_note(NoteId("secret")).version == secret.version
    assert [change.is_text_removed for change in folder.list_changes()] == [False]
    assert folder.removed_since(datetime(2026, 1, 1, tzinfo=timezone.utc)) == ()
    paths.index_path.rmdir()
    write_as_agent(paths, "MEMORY.md", "- [Secret](secret.md) — a code\n")
    assert folder.pending() == ()
    folder.remove_note(secret.id, secret.version)
    assert not (paths.memory_dir / "secret.md").exists()
    assert SECRET_MARKER not in paths.index_path.read_text()
    assert SECRET_MARKER not in every_file_text_under(paths.state_dir)


def test_a_removal_refused_for_a_stale_version_leaves_the_note_s_history_alone(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    _agent_changes_tea(with_tea, paths, "turn-1")
    opened = with_tea.get_note(NoteId("tea"))
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Changed again by an agent."))
    with pytest.raises(NoteChangedError):
        with_tea.remove_note(opened.id, opened.version)
    assert (paths.memory_dir / "tea.md").exists()
    assert [change.is_text_removed for change in with_tea.list_changes()] == [False]
    assert with_tea.list_changes()[0].files[-1].after == TEA_V2
    assert with_tea.removed_since(datetime(2026, 1, 1, tzinfo=timezone.utc)) == ()


def test_an_undo_whose_index_write_fails_is_not_an_agent_s_change(with_tea: MemoryFolder, paths: MemoryPaths) -> None:
    change = _agent_changes_tea(with_tea, paths, "turn-1")
    _block_the_index(paths)
    with pytest.raises(OSError):
        with_tea.undo(change.change_id, is_forced=True)
    assert (paths.memory_dir / "tea.md").read_text() == TEA_V1
    assert "tea.md" not in with_tea.pending()


LOOSE_SECRET_LINE: Final[str] = f"- The door code is {SECRET_MARKER}-LOOSE"
DOOR_CODE_LINE: Final[str] = f"- Door code {SECRET_MARKER}"
EARLY_MOMENT: Final[datetime] = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _record_the_turn(folder: MemoryFolder, turn_event_id: str) -> None:
    """Record every pending change as an agent's in one turn."""
    for note_file in folder.pending():
        folder.record(note_file, place_in_turn(turn_event_id, f"message-{turn_event_id}"))


def _cleared_by_turn(folder: MemoryFolder) -> dict[tuple[str | None, str | None], bool]:
    """Whether each record's text was removed, by its note file and its turn."""
    return {
        (change.note_file, change.place.turn_event_id if change.place else None): change.is_text_removed
        for change in folder.list_changes()
    }


def _change_records_text(paths: MemoryPaths) -> str:
    """What the change records and the last-seen copy hold; the removals list keeps a removed memory's title."""
    return every_file_text_under(paths.changes_dir) + paths.last_seen_path.read_text()


def _state_text_outside_the_removals_list(paths: MemoryPaths) -> str:
    """Every state file's text but the removals list's, which keeps a removed memory's title and file name."""
    return "\n".join(
        path.read_text()
        for path in sorted(paths.state_dir.rglob("*"))
        if path.is_file() and path != paths.removals_path
    )


def test_removing_a_note_written_into_the_index_clears_its_line_from_the_records(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # The removal records the agent's line first, as a line written before any look still is, then clears it.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{LOOSE_SECRET_LINE}\n")
    (loose,) = folder.list_notes()
    assert loose.is_index_only
    folder.remove_note(loose.id, loose.version)
    assert paths.index_path.read_text() == "# Index\n"
    assert SECRET_MARKER not in _change_records_text(paths)
    assert [change.is_text_removed for change in folder.list_changes()] == [True]


def test_an_index_change_still_joins_its_turn_s_record_after_a_note_of_that_turn_was_removed(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # A removed note's record keeps no file name, as the index's own records have none; it must not be taken for one.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", "# Index\n## Drinks\n")
    index_change = folder.record(None, place_in_turn("turn-1", "message-1"))
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"# Index\n## Drinks\n{TEA_LINE_V1}\n")
    assert folder.record("tea.md", place_in_turn("turn-1", "message-2")) is not None
    tea = folder.get_note(NoteId("tea"))
    folder.remove_note(tea.id, tea.version)
    write_as_agent(paths, "MEMORY.md", "# Index\n## Drinks\n## Places\n")
    folded = folder.record(None, place_in_turn("turn-1", "message-3"))
    assert index_change is not None and folded is not None
    assert folded.change_id == index_change.change_id
    assert [change.is_text_removed for change in folder.list_changes()] == [False, True]


def test_removing_a_note_written_into_the_index_keeps_the_records_that_never_held_its_line(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", "# Index\n## Drinks\n")
    assert folder.record(None, place_in_turn("turn-1", "message-1")) is not None
    write_as_agent(paths, "MEMORY.md", f"# Index\n## Drinks\n{DOOR_CODE_LINE}\n")
    door_code = next(note for note in folder.list_notes() if note.raw == DOOR_CODE_LINE)
    folder.remove_note(door_code.id, door_code.version)
    assert _cleared_by_turn(folder) == {(None, "turn-1"): False, (None, None): True}
    assert folder.list_changes()[0].files[0].after == "# Index\n## Drinks"
    assert SECRET_MARKER not in _change_records_text(paths)


def test_removing_a_note_first_written_into_the_index_and_saved_since_clears_its_line_from_the_records(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{LOOSE_SECRET_LINE}\n")
    (loose,) = folder.list_notes()
    saved = folder.update_note(
        loose.id, loose.version, note_draft("Door code", "a code", f"Door code {SECRET_MARKER}-LOOSE.")
    )
    _retitled("Front door code", folder, saved.id)
    renamed = folder.get_note(NoteId("front-door-code"))
    folder.remove_note(renamed.id, renamed.version)
    assert SECRET_MARKER not in every_file_text_under(paths.state_dir)
    assert all(change.is_text_removed for change in folder.list_changes())


def test_removing_a_note_written_into_the_index_converts_the_others_first_and_clears_only_its_own_line(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}\n- Likes tea\n")
    door_code = next(note for note in folder.list_notes() if note.raw == DOOR_CODE_LINE)
    folder.remove_note(door_code.id, door_code.version)
    assert paths.index_path.read_text() == "# Index\n- [Likes tea](likes-tea.md) — Likes tea\n"
    assert [change.is_text_removed for change in folder.list_changes()] == [True]
    assert SECRET_MARKER not in _change_records_text(paths)
    assert folder.pending() == ("likes-tea.md",)
    assert [(removed.title, removed.note_file) for removed in folder.removed_since(EARLY_MOMENT)] == [
        ("Door code SECRETX", "MEMORY.md")
    ]


def test_a_note_written_straight_into_the_index_becomes_a_note_file_an_agent_added(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V1}\n- Likes green tea\n")
    assert with_tea.convert_loose_lines() == ("likes-green-tea.md",)
    assert paths.index_path.read_text() == (
        f"# Index\n{TEA_LINE_V1}\n- [Likes green tea](likes-green-tea.md) — Likes green tea\n"
    )
    assert (paths.memory_dir / "likes-green-tea.md").read_text() == (
        "---\nname: likes-green-tea\ndescription: Likes green tea\n---\n\nLikes green tea\n"
    )
    assert with_tea.pending() == ("likes-green-tea.md",)
    change = with_tea.record("likes-green-tea.md", place_in_turn("turn-1", "message-1"))
    assert change is not None and change.kind is ChangeKind.ADDED
    assert with_tea.pending() == ()


def test_a_long_note_written_straight_into_the_index_is_titled_by_its_first_whole_words(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    # 140 characters, the 60th inside "kitchens", so the title stops at the word before it.
    words = (
        "The spare key is under the blue flowerpot beside the kitchens door, and the alarm code changes every March "
        "when the gardener comes to visit."
    )
    title = "The spare key is under the blue flowerpot beside the"
    write_as_agent(paths, "MEMORY.md", f"# Index\n- {words}\n")
    assert with_tea.convert_loose_lines() == ("the-spare-key-is-under-the-blue-flowerpot.md",)
    assert paths.index_path.read_text() == (
        f"# Index\n- [{title}](the-spare-key-is-under-the-blue-flowerpot.md) — {words}\n"
    )
    note = with_tea.get_note(NoteId("the-spare-key-is-under-the-blue-flowerpot"))
    assert (note.title, note.summary, note.body) == (title, words, words)


def test_an_index_with_no_note_written_straight_into_it_is_left_byte_for_byte(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    index = f"# Index\n\n- [README](README.md)\n{TEA_LINE_V1}\n\n## Places\n- [Shed](shed.md): the shed"
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", index)
    assert folder.convert_loose_lines() == ()
    assert paths.index_path.read_bytes() == index.encode()
    assert sorted(file.name for file in paths.memory_dir.iterdir()) == ["MEMORY.md", "tea.md"]


def test_removing_a_converted_note_leaves_its_words_only_in_the_removals_list(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}\n")
    assert folder.convert_loose_lines() == ("door-code-secretx.md",)
    _record_the_turn(folder, "turn-1")
    door_code = folder.get_note(NoteId("door-code-secretx"))
    folder.remove_note(door_code.id, door_code.version)
    assert [change.is_text_removed for change in folder.list_changes()] == [True]
    outside_the_removals_list = _state_text_outside_the_removals_list(paths).lower()
    assert SECRET_MARKER.lower() not in outside_the_removals_list
    assert "door-code-secretx" not in outside_the_removals_list
    assert [(removed.title, removed.note_file) for removed in folder.removed_since(EARLY_MOMENT)] == [
        ("Door code SECRETX", "door-code-secretx.md")
    ]
    assert paths.index_path.read_text() == "# Index\n"


@pytest.mark.parametrize(
    ("tail", "note_id"),
    [("", "door-code-secretx"), (" more", "door-code-secretx-more"), ("\x0cmore", "door-code-secretx-more")],
    ids=["one line", "holding a line separator", "holding a form feed"],
)
def test_a_line_recorded_before_its_conversion_is_cleared_from_every_record_with_its_note(
    folder: MemoryFolder, paths: MemoryPaths, tail: str, note_id: str
) -> None:
    # The user's removal of the line recorded it first, then ran out of tries on an index an agent kept writing,
    # so the line is still there and nothing is removed yet; it is converted later, and the note it became removed.
    line = f"{DOOR_CODE_LINE}{tail}"
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{line}\n")
    (door_code_line,) = folder.list_notes()
    agent_texts = tuple(f"# Index\n{line}\n## Agent {letter}\n" for letter in "ABCDEFGHIJ")
    with pytest.raises(IndexBusyError):
        IndexOutrunByAnAgentMemoryFolder(paths=paths, index_texts_written=agent_texts).remove_note(
            door_code_line.id, door_code_line.version
        )
    assert SECRET_MARKER in _change_records_text(paths)
    assert folder.removed_since(EARLY_MOMENT) == ()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{line}\n")
    assert folder.convert_loose_lines() == (f"{note_id}.md",)
    _record_the_turn(folder, "turn-2")
    door_code = folder.get_note(NoteId(note_id))
    folder.remove_note(door_code.id, door_code.version)
    outside_the_removals_list = _state_text_outside_the_removals_list(paths).lower()
    assert SECRET_MARKER.lower() not in outside_the_removals_list
    assert "door-code-secretx" not in outside_the_removals_list


def _agent_rewords_the_converted_door_code(paths: MemoryPaths, other_lines: str) -> str:
    """The agent replaces the door code's note with a reworded line of its own; answers that line."""
    reworded = f"- Front door code {SECRET_MARKER}, since May"
    (paths.memory_dir / "door-code-secretx.md").unlink()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{other_lines}{reworded}\n")
    return reworded


def _remove_the_reworded_door_code(folder: MemoryFolder, paths: MemoryPaths, reworded: str) -> None:
    """The next look converts and records the reworded line; the user then removes the note it became."""
    folder.convert_loose_lines()
    _record_the_turn(folder, "turn-2")
    reworded_note = next(note for note in folder.list_notes() if note.summary == reworded.removeprefix("- "))
    folder.remove_note(reworded_note.id, reworded_note.version)


def test_a_user_s_save_converts_the_other_notes_written_into_the_index_before_recording_any(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # The user saves one of two lines an agent wrote before any look; the agent then rewords the other.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n- Likes tea\n{DOOR_CODE_LINE}\n")
    tea = next(note for note in folder.list_notes() if note.raw == "- Likes tea")
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Tea."))
    assert SECRET_MARKER not in _change_records_text(paths)
    assert folder.pending() == ("door-code-secretx.md",)
    reworded = _agent_rewords_the_converted_door_code(paths, f"{TEA_LINE_V1}\n")
    _remove_the_reworded_door_code(folder, paths, reworded)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def test_a_record_converts_a_note_written_into_the_index_after_the_look_s_conversion(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # The agent's line lands between a look's conversion and that look's record; the agent rewords it next turn.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    assert folder.convert_loose_lines() == ()
    write_as_agent(paths, "MEMORY.md", f"# Index\n## Codes\n{DOOR_CODE_LINE}\n")
    assert folder.pending() == (None,)
    change = folder.record(None, place_in_turn("turn-1", "message-1"))
    assert change is not None and change.files[0].after == "# Index\n## Codes"
    assert SECRET_MARKER not in _change_records_text(paths)
    assert folder.pending() == ("door-code-secretx.md",)
    reworded = _agent_rewords_the_converted_door_code(paths, "## Codes\n")
    _remove_the_reworded_door_code(folder, paths, reworded)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def test_creating_a_note_converts_the_notes_written_into_the_index_first(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}\n")
    coffee = folder.create_note(note_draft("Coffee", "no coffee", "No coffee."))
    assert paths.index_path.read_text() == (
        f"# Index\n- [Door code SECRETX](door-code-secretx.md) — Door code SECRETX\n"
        f"- [Coffee]({coffee.file_name}) — no coffee\n"
    )
    assert folder.pending() == ("door-code-secretx.md",)
    assert folder.list_changes() == ()


def test_an_undo_converts_a_note_written_into_the_index_since_and_records_none(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", "# Index\n## Drinks\n")
    heading = folder.record(None, place_in_turn("turn-1", "message-1"))
    assert heading is not None
    write_as_agent(paths, "MEMORY.md", f"# Index\n## Drinks\n{DOOR_CODE_LINE}\n")
    folder.undo(heading.change_id, is_forced=False)
    assert paths.index_path.read_text() == "# Index\n- [Door code SECRETX](door-code-secretx.md) — Door code SECRETX\n"
    assert SECRET_MARKER not in _change_records_text(paths)
    assert folder.pending() == ("door-code-secretx.md",)


def test_a_record_converts_again_a_note_an_agent_writes_into_the_index_while_it_converts(paths: MemoryPaths) -> None:
    # The agent's line lands right after the record's conversion and before its read; reworded next turn.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    MemoryFolder(paths=paths).adopt()
    folder = AgentWritingMemoryFolder(paths=paths, index_texts_written=(f"# Index\n## Codes\n{DOOR_CODE_LINE}\n",))
    write_as_agent(paths, "MEMORY.md", "# Index\n## Codes\n")
    change = folder.record(None, place_in_turn("turn-1", "message-1"))
    assert change is not None and change.files[0].after == "# Index\n## Codes"
    assert SECRET_MARKER not in _change_records_text(paths)
    assert folder.pending() == ("door-code-secretx.md",)
    reworded = _agent_rewords_the_converted_door_code(paths, "## Codes\n")
    _remove_the_reworded_door_code(folder, paths, reworded)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def test_removing_a_note_by_the_id_it_was_listed_under_before_an_edit_converted_it_is_refused_as_changed(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # Both lines are listed; removing the first converts the second, so its listed id and version are old.
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n- Likes tea\n{DOOR_CODE_LINE}\n")
    listed = {note.raw: note for note in folder.list_notes()}
    tea, door_code = listed["- Likes tea"], listed[DOOR_CODE_LINE]
    folder.remove_note(tea.id, tea.version)
    with pytest.raises(NoteChangedError):
        folder.remove_note(door_code.id, door_code.version)
    assert folder.get_note(door_code.id).id == "door-code-secretx"
    assert paths.index_path.read_text() == "# Index\n- [Door code SECRETX](door-code-secretx.md) — Door code SECRETX\n"


def test_the_id_a_converted_note_was_listed_under_finds_it_after_the_user_retitles_it(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", "# Index\n- Likes green tea\n")
    (listed,) = folder.list_notes()
    assert folder.convert_loose_lines() == ("likes-green-tea.md",)
    _retitled("Green tea", folder, "likes-green-tea")
    assert folder.get_note(listed.id).id == "green-tea"


def test_a_save_or_removal_refused_for_its_draft_or_version_writes_nothing(
    with_tea: MemoryFolder, paths: MemoryPaths
) -> None:
    index = f"# Index\n{TEA_LINE_V1}\n- Likes green tea\n"
    write_as_agent(paths, "MEMORY.md", index)
    tea = with_tea.get_note(NoteId("tea"))
    with pytest.raises(InvalidNoteError):
        with_tea.create_note(note_draft("", "no title", "No title."))
    with pytest.raises(InvalidNoteError):
        with_tea.update_note(tea.id, tea.version, note_draft("", "likes tea", "Tea."))
    with pytest.raises(NoteChangedError):
        with_tea.remove_note(tea.id, NoteVersion("0" * 16))
    assert paths.index_path.read_text() == index
    assert sorted(file.name for file in paths.memory_dir.iterdir()) == ["MEMORY.md", "tea.md"]


def test_a_first_save_beside_another_note_written_into_the_index_leaves_its_words_nowhere_after_its_removal(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    # No last-seen copy yet; the user saves one of two lines, then removes the note the other became.
    write_as_agent(paths, "MEMORY.md", f"# Index\n- Likes tea\n{DOOR_CODE_LINE}\n")
    tea = next(note for note in folder.list_notes() if note.raw == "- Likes tea")
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Tea."))
    door_code = folder.get_note(NoteId("door-code-secretx"))
    folder.remove_note(door_code.id, door_code.version)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def _last_seen_index_lines(paths: MemoryPaths) -> list[str]:
    last_seen = ChangeHistory(paths=paths).read_last_seen() or {}
    return last_seen.get("MEMORY.md", "").splitlines()


def test_a_line_an_agent_writes_while_a_user_s_save_is_moved_past_stays_pending(paths: MemoryPaths) -> None:
    # The agent appends the line after the user's save wrote, before the folder is read again; reworded next.
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V1}\n")
    MemoryFolder(paths=paths).adopt()
    folder = AgentAppendingAfterAWriteMemoryFolder(paths=paths, appended_line=DOOR_CODE_LINE)
    tea = folder.get_note(NoteId("tea"))
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Green tea."))
    assert DOOR_CODE_LINE not in _last_seen_index_lines(paths)
    assert folder.pending() == (None,)
    reworded = f"- Front door code {SECRET_MARKER}, since May"
    write_as_agent(paths, "MEMORY.md", paths.index_path.read_text().replace(DOOR_CODE_LINE, reworded))
    _remove_the_reworded_door_code(folder, paths, reworded)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def test_adopting_converts_a_note_written_into_the_index_so_no_index_record_ever_holds_it(paths: MemoryPaths) -> None:
    # The agent's line is there when the recorder's first start takes the folder; the agent rewords it next.
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}\n")
    folder = MemoryFolder(paths=paths)
    folder.adopt()
    assert paths.index_path.read_text() == "# Index\n- [Door code SECRETX](door-code-secretx.md) — Door code SECRETX\n"
    assert (folder.pending(), folder.list_changes()) == ((), ())
    reworded = _agent_rewords_the_converted_door_code(paths, "")
    _remove_the_reworded_door_code(folder, paths, reworded)
    # The deleted note's own record keeps its text (another memory's history); no index record holds it.
    assert [(change.kind, change.is_text_removed) for change in folder.list_changes()] == [
        (ChangeKind.DELETED, False),
        (ChangeKind.ADDED, True),
    ]


def _user_creates_a_note(folder: MemoryFolder) -> None:
    folder.create_note(note_draft("Coffee", "no coffee", "No coffee."))


def _user_saves_tea(folder: MemoryFolder) -> None:
    tea = folder.get_note(NoteId("tea"))
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Sencha."))


def _user_removes_tea(folder: MemoryFolder) -> None:
    tea = folder.get_note(NoteId("tea"))
    folder.remove_note(tea.id, tea.version)


def _user_undoes_the_agent_s_change(folder: MemoryFolder) -> None:
    (change,) = folder.list_changes()
    folder.undo(change.change_id, is_forced=True)


@pytest.mark.parametrize(
    "write", [_user_creates_a_note, _user_saves_tea, _user_removes_tea, _user_undoes_the_agent_s_change]
)
def test_a_line_an_agent_writes_during_a_user_s_write_never_enters_the_last_seen_copy(
    paths: MemoryPaths, write: Callable[[MemoryFolder], None]
) -> None:
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V1}\n")
    folder = AgentAppendingAfterAWriteMemoryFolder(paths=paths, appended_line=DOOR_CODE_LINE)
    folder.adopt()
    _agent_changes_tea(folder, paths, "turn-1")
    write(folder)
    assert DOOR_CODE_LINE in paths.index_path.read_text().splitlines()
    assert DOOR_CODE_LINE not in _last_seen_index_lines(paths)
    assert None in folder.pending()


def _records_the_index(folder: MemoryFolder) -> None:
    folder.record(None, place_in_turn("turn-1", "message-1"))


def _adopts(folder: MemoryFolder) -> None:
    folder.adopt()


@pytest.mark.parametrize("call", [_records_the_index, _adopts])
def test_a_line_written_into_the_index_never_enters_the_last_seen_copy_through_the_recorder_s_calls(
    folder: MemoryFolder, paths: MemoryPaths, call: Callable[[MemoryFolder], None]
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}\n")
    call(folder)
    assert DOOR_CODE_LINE not in _last_seen_index_lines(paths)


def test_a_conversion_leaves_the_last_seen_copy_so_the_note_it_wrote_is_pending(
    folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n## Codes\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n## Codes\n{DOOR_CODE_LINE}\n")
    assert folder.convert_loose_lines() == ("door-code-secretx.md",)
    assert folder.pending() == ("door-code-secretx.md",)


@pytest.mark.parametrize("separator", [" ", "\x0c"], ids=["line separator", "form feed"])
def test_a_line_holding_another_line_break_that_an_agent_writes_during_a_user_s_save_stays_pending(
    paths: MemoryPaths, separator: str
) -> None:
    # The agent appends a line holding a line break other than a newline during the user's save; not reworded.
    write_as_agent(paths, "tea.md", TEA_V1)
    write_as_agent(paths, "MEMORY.md", f"# Index\n{TEA_LINE_V1}\n")
    MemoryFolder(paths=paths).adopt()
    folder = AgentAppendingAfterAWriteMemoryFolder(paths=paths, appended_line=f"{DOOR_CODE_LINE}{separator}more")
    tea = folder.get_note(NoteId("tea"))
    folder.update_note(tea.id, tea.version, note_draft("Tea", "likes tea", "Green tea."))
    assert SECRET_MARKER not in paths.last_seen_path.read_text()
    assert folder.pending() == (None,)
    assert folder.convert_loose_lines() == ("door-code-secretx-more.md",)
    _record_the_turn(folder, "turn-2")
    door_code = folder.get_note(NoteId("door-code-secretx-more"))
    folder.remove_note(door_code.id, door_code.version)
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()
    assert paths.index_path.read_text() == f"# Index\n{TEA_LINE_V1}\n"


@pytest.mark.parametrize("separator", [" ", "\x0c"], ids=["line separator", "form feed"])
def test_removing_a_note_written_into_the_index_holding_another_line_break_removes_the_whole_line_and_its_text(
    folder: MemoryFolder, paths: MemoryPaths, separator: str
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", f"# Index\n{DOOR_CODE_LINE}{separator}more\n")
    (line_note,) = folder.list_notes()
    assert line_note.raw == f"{DOOR_CODE_LINE}{separator}more"
    folder.remove_note(line_note.id, line_note.version)
    assert paths.index_path.read_text() == "# Index\n"
    assert SECRET_MARKER.lower() not in _state_text_outside_the_removals_list(paths).lower()


def test_a_record_that_keeps_finding_new_notes_written_into_the_index_records_nothing(paths: MemoryPaths) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    texts = tuple(f"# Index\n- An agent's line {chr(ord('A') + count)}\n" for count in range(20))
    MemoryFolder(paths=paths).adopt()
    folder = AgentWritingMemoryFolder(paths=paths, index_texts_written=texts)
    with pytest.raises(IndexBusyError):
        folder.record(None, place_in_turn("turn-1", "message-1"))
    assert folder.list_changes() == ()
