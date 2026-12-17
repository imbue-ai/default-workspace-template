from pathlib import Path
from typing import Any

from agent_memory.data_types import ChangePlace
from agent_memory.data_types import MemoryChange
from agent_memory.errors import IndexBusyError
from agent_memory.folder import MemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.paths import paths_under_repo_root
from agent_memory.primitives import MemoryChangeId
from agent_memory.primitives import NoteId
from agent_memory.testing import VISITOR_IDENTITY_HEADER
from agent_memory.testing import note_draft
from agent_memory.testing import note_text
from agent_memory.testing import write_as_agent
from flask.testing import FlaskClient

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.chat.server import create_application
from imbue.chat.testing import build_test_state

_CHAT_A = "agent-aaaa"
_CHAT_B = "agent-bbbb"


def _paths(tmp_path: Path) -> MemoryPaths:
    return paths_under_repo_root(tmp_path / "workspace")


def _client(paths: MemoryPaths, is_secondary: bool = False) -> FlaskClient:
    folder = MemoryFolder(paths=paths, is_read_only=is_secondary)
    return create_application(build_test_state(memory_folder=folder, is_secondary=is_secondary)).test_client()


def _place_in(chat_id: str, turn: str) -> ChangePlace:
    return ChangePlace(chat_id=chat_id, after_event_id=f"agent-message-{turn}", turn_event_id=f"user-message-{turn}")


def _save_as_agent(paths: MemoryPaths, stem: str, title: str, body: str, place: ChangePlace | None) -> None:
    """An agent's new note, recorded in the place given: its file, then its line in the index."""
    folder = MemoryFolder(paths=paths)
    if not folder.has_last_seen():
        folder.adopt()
    write_as_agent(paths, f"{stem}.md", note_text(stem, f"about {stem}", body))
    index = paths.index_path.read_text() if paths.index_path.exists() else ""
    write_as_agent(paths, "MEMORY.md", f"{index}- [{title}]({stem}.md) — about {stem}\n")
    folder.record(f"{stem}.md", place)


def _changes_of(client: FlaskClient, chat_id: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    response = client.get(f"/api/chats/{chat_id}/memory-changes", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_a_chat_s_listing_holds_its_own_changes_oldest_first(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _save_as_agent(paths, "tea", "Tea", "Likes green tea.", _place_in(_CHAT_A, "1"))
    _save_as_agent(paths, "coffee", "Coffee", "Drinks no coffee.", _place_in(_CHAT_B, "1"))
    _save_as_agent(paths, "cake", "Cake", "Likes lemon cake.", None)
    _save_as_agent(paths, "rice", "Rice", "Likes brown rice.", _place_in(_CHAT_A, "2"))

    listing = _changes_of(_client(paths), _CHAT_A)

    assert [change["title"] for change in listing["changes"]] == ["Tea", "Rice"]
    tea = listing["changes"][0]
    assert tea["kind"] == "added"
    assert tea["after_event_id"] == "agent-message-1"
    assert tea["note_id"] == "tea"
    assert tea["is_note_present"] is True
    assert tea["can_undo"] is False
    assert tea["undone_at"] is None
    assert tea["before_text"] is None
    assert "Likes green tea." in tea["after_text"]
    assert listing["is_read_only"] is False
    assert listing["memory_app_label"] is None


def test_a_change_to_a_note_the_user_removed_keeps_neither_its_title_nor_its_text(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _save_as_agent(paths, "tea", "Tea", "Likes green tea.", _place_in(_CHAT_A, "1"))
    folder = MemoryFolder(paths=paths)
    folder.remove_note(NoteId("tea"), folder.get_note(NoteId("tea")).version)

    (tea,) = _changes_of(_client(paths), _CHAT_A)["changes"]

    assert (tea["is_note_present"], tea["note_id"], tea["title"]) == (False, None, "")
    assert (tea["before_text"], tea["after_text"], tea["can_undo"]) == (None, None, False)


def test_a_change_to_a_note_the_user_retitled_opens_the_note_under_its_new_name(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _save_as_agent(paths, "tea", "Tea", "Likes green tea.", _place_in(_CHAT_A, "1"))
    folder = MemoryFolder(paths=paths)
    note = folder.get_note(NoteId("tea"))
    renamed = folder.update_note(note.id, note.version, note_draft("Green tea", note.summary, note.body))

    (tea,) = _changes_of(_client(paths), _CHAT_A)["changes"]

    assert (tea["is_note_present"], tea["note_id"]) == (True, renamed.id)
    assert renamed.id != "tea"


def _change_tea_as_agent(paths: MemoryPaths, body: str, place: ChangePlace | None) -> None:
    write_as_agent(paths, "tea.md", note_text("tea", "about tea", body))
    MemoryFolder(paths=paths).record("tea.md", place)


def _tea_changed_in_a_second_turn(paths: MemoryPaths) -> str:
    """Tea saved in one turn of chat A and changed in the next; answers the change's id."""
    _save_as_agent(paths, "tea", "Tea", "Likes green tea.", _place_in(_CHAT_A, "1"))
    _change_tea_as_agent(paths, "Likes oolong.", _place_in(_CHAT_A, "2"))
    changed = MemoryFolder(paths=paths).list_changes()[-1]
    assert changed.kind.value == "changed"
    return changed.change_id


def test_undoing_a_change_puts_the_note_back_and_answers_the_card(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    change_id = _tea_changed_in_a_second_turn(paths)

    response = _client(paths).post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": False})

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["undone_at"] is not None
    assert response.get_json()["can_undo"] is False
    assert "Likes green tea." in (paths.memory_dir / "tea.md").read_text()


def test_undoing_a_change_to_a_note_changed_since_is_refused_naming_the_note_unless_forced(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    change_id = _tea_changed_in_a_second_turn(paths)
    write_as_agent(paths, "tea.md", note_text("tea", "about tea", "Likes black tea."))
    client = _client(paths)

    refused = client.post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": False})

    assert refused.status_code == 409
    assert "Tea" in refused.get_json()["detail"]
    assert "Likes black tea." in (paths.memory_dir / "tea.md").read_text()
    forced = client.post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": True})
    assert forced.status_code == 200, forced.get_json()
    assert "Likes green tea." in (paths.memory_dir / "tea.md").read_text()


def test_undoing_a_change_that_added_a_note_is_refused_as_a_bad_request(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _save_as_agent(paths, "tea", "Tea", "Likes green tea.", _place_in(_CHAT_A, "1"))
    added_change_id = MemoryFolder(paths=paths).list_changes()[0].change_id

    response = _client(paths).post(f"/api/memory-changes/{added_change_id}/undo", json={"is_forced": True})

    assert response.status_code == 400
    assert "Tea" in response.get_json()["detail"]
    assert (paths.memory_dir / "tea.md").exists()


def test_undoing_a_change_nobody_recorded_answers_not_found(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _save_as_agent(paths, "cake", "Cake", "Likes lemon cake.", None)
    no_chat_change_id = MemoryFolder(paths=paths).list_changes()[0].change_id
    client = _client(paths)

    assert client.post("/api/memory-changes/20261217-unknown/undo", json={"is_forced": False}).status_code == 404
    assert client.post(f"/api/memory-changes/{no_chat_change_id}/undo", json={"is_forced": False}).status_code == 404


class _BusyIndexFolder(MemoryFolder):
    """A folder whose index an agent writes without pause, so every undo runs out of tries on it."""

    def undo(self, change_id: MemoryChangeId, is_forced: bool) -> MemoryChange:
        raise IndexBusyError("The memory index kept changing, so nothing was saved. Try again.")


def test_an_undo_while_an_agent_keeps_writing_the_index_asks_to_try_again(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    change_id = _tea_changed_in_a_second_turn(paths)
    client = create_application(build_test_state(memory_folder=_BusyIndexFolder(paths=paths))).test_client()

    response = client.post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": False})

    assert response.status_code == 503
    assert "Try again" in response.get_json()["detail"]


def test_a_preview_shows_the_changes_and_refuses_every_change(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    change_id = _tea_changed_in_a_second_turn(paths)
    tea = MemoryFolder(paths=paths).get_note(NoteId("tea"))
    client = _client(paths, is_secondary=True)

    listing = _changes_of(client, _CHAT_A)
    undo = client.post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": True})
    save = client.put(
        "/api/memory/notes/tea",
        json={"version": tea.version, "draft": {"title": "Tea", "summary": "x", "kind": "user", "body": "Mine."}},
    )

    assert listing["is_read_only"] is True
    assert "Likes oolong." in listing["changes"][-1]["after_text"]
    assert (undo.status_code, save.status_code) == (403, 403)
    assert "Likes oolong." in (paths.memory_dir / "tea.md").read_text()


def test_a_visitor_sees_each_change_s_title_and_nothing_else(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    change_id = _tea_changed_in_a_second_turn(paths)
    client = _client(paths)
    visitor = {IDENTITY_HEADER: VISITOR_IDENTITY_HEADER}

    listing = _changes_of(client, _CHAT_A, headers=visitor)
    note = client.get("/api/memory/notes/tea", headers=visitor)
    undo = client.post(f"/api/memory-changes/{change_id}/undo", json={"is_forced": True}, headers=visitor)

    assert listing["is_read_only"] is True
    assert [change["title"] for change in listing["changes"]] == ["Tea", "Tea"]
    for change in listing["changes"]:
        assert (change["note_id"], change["before_text"], change["after_text"]) == (None, None, None)
    assert (note.status_code, undo.status_code) == (403, 403)
    assert "Likes oolong." in (paths.memory_dir / "tea.md").read_text()
