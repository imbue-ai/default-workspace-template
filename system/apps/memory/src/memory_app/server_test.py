import os
from datetime import datetime
from datetime import timezone
from pathlib import Path

from flask.testing import FlaskClient

from agent_memory.data_types import ChangeKind
from agent_memory.folder import MemoryFolder
from agent_memory.mock_memory_folder_test import IndexOutrunByAnAgentMemoryFolder
from agent_memory.note_routes import OWNER_ONLY_REFUSAL
from agent_memory.paths import MemoryPaths
from agent_memory.primitives import NoteId
from agent_memory.testing import TEST_CHAT_ID
from agent_memory.testing import VISITOR_IDENTITY_HEADER
from agent_memory.testing import every_file_text_under
from agent_memory.testing import note_text
from agent_memory.testing import place_in_turn
from agent_memory.testing import write_as_agent
from imbue.app_sdk.app_testing import CROSS_SITE_FETCH_HEADERS
from imbue.app_sdk.app_testing import assert_api_schema_describes_app
from imbue.app_sdk.app_testing import assert_request_guard_refuses_unknown_provenance
from imbue.app_sdk.identity import IDENTITY_HEADER
from memory_app.mock_memory_folder_test import NoteGoneWhileListedMemoryFolder
from memory_app.server import create_app

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "app.toml"
# 2026-03-01T09:30:00Z, a moment set as a note file's modification time.
MARCH_FIRST = datetime(2026, 3, 1, 9, 30, tzinfo=timezone.utc)
TEA_DRAFT: dict[str, object] = {
    "title": "Tea",
    "summary": "likes green tea",
    "kind": "user",
    "body": "The user likes green tea.",
}


def _with_tea_and_jazz(folder: MemoryFolder, paths: MemoryPaths) -> None:
    """Two notes the folder already held when it was first taken as it is: no chat is known to have added them."""
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "The user likes green tea."))
    write_as_agent(paths, "jazz.md", note_text("jazz", "plays jazz piano", "The user plays jazz piano."))
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes green tea\n- [Jazz](jazz.md) — plays jazz piano\n")
    folder.adopt()


def test_every_page_path_serves_the_one_document_with_the_chat_apps_label(
    client: FlaskClient, registry_path: Path
) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text('[[apps]]\nname = "chat"\nurl = "http://127.0.0.1:8010"\nlabel = "chat-x7k9q2w1"\n')
    for path in ("/", "/notes/tea", "/changes"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert b"<title>Memory</title>" in response.data
        # The chat app's minted origin label rides in the document, so the page can link the chat that saved a note.
        assert b'<meta name="memory-chat-label" content="chat-x7k9q2w1">' in response.data
        assert response.headers["Cache-Control"] == "no-store"
    assert client.get("/assets/app.js").data == b"console.log('built');"
    assert client.get("/assets/missing.js").status_code == 404


def test_the_health_probe_says_whether_the_pages_are_built(
    client: FlaskClient, folder: MemoryFolder, tmp_path: Path, registry_path: Path
) -> None:
    assert client.get("/api/health").get_json() == {"status": "ok", "is_frontend_built": True}
    unbuilt = create_app(folder, tmp_path / "nothing-built", registry_path).test_client()
    page = unbuilt.get("/")
    assert page.status_code == 200
    assert b"has not been built yet" in page.data
    assert unbuilt.get("/api/health").get_json() == {"status": "ok", "is_frontend_built": False}


def test_the_api_document_describes_every_route(client: FlaskClient) -> None:
    assert_api_schema_describes_app(client, MANIFEST_PATH)


def test_with_no_memory_folder_the_listing_is_empty(client: FlaskClient, paths: MemoryPaths) -> None:
    assert not paths.memory_dir.exists()
    response = client.get("/api/memory")
    assert response.status_code == 200
    assert response.get_json() == {"notes": [], "is_read_only": False}


def test_the_listing_names_the_chat_that_added_a_note_and_when_each_file_last_changed(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "cats.md", note_text("cats", "has two cats", "The user has two cats."))
    with (paths.memory_dir / "MEMORY.md").open("a") as index:
        index.write("- [Cats](cats.md) — has two cats\n")
    assert folder.record("cats.md", place_in_turn("turn-1", "message-1")) is not None
    os.utime(paths.memory_dir / "tea.md", (MARCH_FIRST.timestamp(), MARCH_FIRST.timestamp()))

    rows = client.get("/api/memory").get_json()["notes"]

    assert [(row["note_id"], row["saved_by_chat_id"]) for row in rows] == [
        ("tea", None),
        ("jazz", None),
        ("cats", TEST_CHAT_ID),
    ]
    assert rows[0]["updated_at"] == "2026-03-01T09:30:00Z"
    assert (rows[0]["title"], rows[0]["summary"], rows[0]["kind"]) == ("Tea", "likes green tea", "user")


def _tea_added_by_chat_then_deleted_by_an_agent(folder: MemoryFolder, paths: MemoryPaths) -> None:
    write_as_agent(paths, "MEMORY.md", "")
    folder.adopt()
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "The user likes green tea."))
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes green tea\n")
    assert folder.record("tea.md", place_in_turn("turn-1", "message-1")) is not None
    (paths.memory_dir / "tea.md").unlink()
    write_as_agent(paths, "MEMORY.md", "")
    deleted = folder.record("tea.md", None)
    assert deleted is not None and deleted.kind is ChangeKind.DELETED


def test_a_note_the_user_adds_after_an_agent_deleted_one_of_that_name_was_saved_by_no_chat(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _tea_added_by_chat_then_deleted_by_an_agent(folder, paths)
    assert client.post("/api/memory/notes", json={**TEA_DRAFT, "body": "Coffee."}).status_code == 201

    rows = client.get("/api/memory").get_json()["notes"]

    assert [(row["note_id"], row["saved_by_chat_id"]) for row in rows] == [("tea", None)]


def test_a_note_re_added_by_an_agent_no_chat_could_be_tied_to_was_saved_by_no_chat(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _tea_added_by_chat_then_deleted_by_an_agent(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "drinks coffee", "Coffee."))
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — drinks coffee\n")
    re_added = folder.record("tea.md", None)
    assert re_added is not None and re_added.kind is ChangeKind.ADDED

    rows = client.get("/api/memory").get_json()["notes"]

    assert [(row["note_id"], row["saved_by_chat_id"]) for row in rows] == [("tea", None)]


def test_a_note_restored_by_undoing_its_deletion_is_saved_by_no_chat(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    """Any deletion after the note's ADDED record, undone or not, leaves its chat unknown: an undo can put back a
    note other than the one the chat added (see the next test), so the chat is dropped rather than risk naming the
    wrong one."""
    _tea_added_by_chat_then_deleted_by_an_agent(folder, paths)
    deletion = folder.list_changes()[-1]
    folder.undo(deletion.change_id, is_forced=False)
    assert (paths.memory_dir / "tea.md").exists()

    rows = client.get("/api/memory").get_json()["notes"]

    assert [(row["note_id"], row["saved_by_chat_id"]) for row in rows] == [("tea", None)]


def test_the_users_note_put_back_by_a_forced_undo_after_an_older_deletion_was_undone_is_saved_by_no_chat(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _tea_added_by_chat_then_deleted_by_an_agent(folder, paths)
    first_deletion = folder.list_changes()[-1]
    assert client.post("/api/memory/notes", json={**TEA_DRAFT, "body": "The user's own text."}).status_code == 201
    (paths.memory_dir / "tea.md").unlink()
    write_as_agent(paths, "MEMORY.md", "")
    second_deletion = folder.record("tea.md", None)
    assert second_deletion is not None and second_deletion.kind is ChangeKind.DELETED
    first_undo = client.post(f"/api/memory/changes/{first_deletion.change_id}/undo", json={"is_forced": False})
    assert first_undo.status_code == 200
    undo_path = f"/api/memory/changes/{second_deletion.change_id}/undo"
    assert client.post(undo_path, json={"is_forced": False}).status_code == 409
    assert client.post(undo_path, json={"is_forced": True}).status_code == 200
    assert "The user's own text." in (paths.memory_dir / "tea.md").read_text()

    rows = client.get("/api/memory").get_json()["notes"]

    assert [(row["note_id"], row["saved_by_chat_id"]) for row in rows] == [("tea", None)]


def test_a_note_whose_file_goes_while_the_list_is_read_is_left_out(
    paths: MemoryPaths, static_directory: Path, registry_path: Path
) -> None:
    _with_tea_and_jazz(MemoryFolder(paths=paths), paths)
    folder = NoteGoneWhileListedMemoryFolder(paths=paths, gone_file_name="jazz.md")
    client = create_app(folder, static_directory, registry_path).test_client()
    response = client.get("/api/memory")
    assert response.status_code == 200
    assert [row["note_id"] for row in response.get_json()["notes"]] == ["tea"]


def test_adding_a_memory_writes_its_file_and_its_index_line(client: FlaskClient, paths: MemoryPaths) -> None:
    response = client.post("/api/memory/notes", json=TEA_DRAFT)
    assert response.status_code == 201
    assert response.get_json()["id"] == "tea"
    assert "The user likes green tea." in (paths.memory_dir / "tea.md").read_text()
    assert (paths.memory_dir / "MEMORY.md").read_text() == "- [Tea](tea.md) — likes green tea\n"


def test_adding_a_memory_with_a_title_already_taken_gives_it_another_file(
    client: FlaskClient, paths: MemoryPaths
) -> None:
    assert client.post("/api/memory/notes", json=TEA_DRAFT).status_code == 201
    second = client.post("/api/memory/notes", json={**TEA_DRAFT, "body": "Oolong, mostly."})
    assert second.status_code == 201
    assert second.get_json()["id"] == "tea-2"
    assert "The user likes green tea." in (paths.memory_dir / "tea.md").read_text()
    assert "Oolong, mostly." in (paths.memory_dir / "tea-2.md").read_text()


def test_a_draft_that_cannot_be_saved_is_refused_with_the_editors_sentence(
    client: FlaskClient, paths: MemoryPaths
) -> None:
    response = client.post("/api/memory/notes", json={**TEA_DRAFT, "title": "  "})
    assert response.status_code == 400
    assert response.get_json()["detail"]
    assert not paths.memory_dir.exists()


def test_adding_a_memory_while_an_agent_keeps_rewriting_the_index_asks_to_try_again(
    paths: MemoryPaths, static_directory: Path, registry_path: Path
) -> None:
    # The agent writes a new heading on each of the library's tries, so every try finds the index changed.
    agent_texts = tuple(f"# Index {attempt}\n" for attempt in range(6))
    busy_folder = IndexOutrunByAnAgentMemoryFolder(paths=paths, index_texts_written=agent_texts)
    client = create_app(busy_folder, static_directory, registry_path).test_client()
    response = client.post("/api/memory/notes", json=TEA_DRAFT)
    assert response.status_code == 503
    assert "Try again" in response.get_json()["detail"]


def test_a_preview_shows_the_memories_and_refuses_every_change_writing_nothing(
    preview_client: FlaskClient, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "The user likes green tea."))
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes green tea\n")
    folder_before = every_file_text_under(paths.memory_dir)
    listing = preview_client.get("/api/memory").get_json()
    assert listing["is_read_only"] is True
    assert [row["note_id"] for row in listing["notes"]] == ["tea"]
    tea = preview_client.get("/api/memory/notes/tea").get_json()
    edit = {"version": tea["version"], "draft": {**TEA_DRAFT, "body": "Coffee now."}}

    refusals = [
        preview_client.post("/api/memory/notes", json=TEA_DRAFT),
        preview_client.put("/api/memory/notes/tea", json=edit),
        preview_client.delete("/api/memory/notes/tea", json={"version": tea["version"]}),
        preview_client.post("/api/memory/changes/20260301T093000000000-abcdef/undo", json={"is_forced": True}),
    ]

    assert [response.status_code for response in refusals] == [403, 403, 403, 403]
    assert every_file_text_under(paths.memory_dir) == folder_before
    assert not paths.state_dir.exists()


def test_a_visitor_is_refused_every_memory_route_reads_included_and_shown_no_memory(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Coffee now."))
    change = folder.record("tea.md", place_in_turn("turn-1", "message-1"))
    assert change is not None
    tea = folder.get_note(NoteId("tea"))
    files_before = every_file_text_under(paths.memory_dir.parent)
    as_visitor = {"headers": {IDENTITY_HEADER: VISITOR_IDENTITY_HEADER}}
    edit = {"version": tea.version, "draft": {**TEA_DRAFT, "body": "Visitor's text."}}

    responses = [
        client.get("/api/memory", **as_visitor),
        client.get("/api/memory/changes", **as_visitor),
        client.get("/api/memory/notes/tea", **as_visitor),
        client.post("/api/memory/notes", json=TEA_DRAFT, **as_visitor),
        client.put("/api/memory/notes/tea", json=edit, **as_visitor),
        client.delete("/api/memory/notes/tea", json={"version": tea.version}, **as_visitor),
        client.post(f"/api/memory/changes/{change.change_id}/undo", json={"is_forced": True}, **as_visitor),
    ]

    assert [(response.status_code, response.get_json()) for response in responses] == [
        (403, {"detail": OWNER_ONLY_REFUSAL})
    ] * 7
    assert every_file_text_under(paths.memory_dir.parent) == files_before


def test_a_page_of_another_origin_and_a_header_less_request_off_loopback_are_refused(
    client: FlaskClient, paths: MemoryPaths
) -> None:
    """The workspace's own browser is on loopback too, so the app reads a header-less request as the owner's only
    from loopback under a loopback Host, and never one its browser marks as another origin's (the request guard,
    imbue.app_sdk.request_guard)."""
    assert_request_guard_refuses_unknown_provenance(client, "GET", "/api/memory")
    cross_site = client.post("/api/memory/notes", json=TEA_DRAFT, headers=CROSS_SITE_FETCH_HEADERS)
    assert cross_site.status_code == 403
    assert not paths.memory_dir.exists()


def test_the_changes_are_listed_newest_first_with_a_change_no_chat_made_among_them(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Green tea, no sugar."))
    assert folder.record("tea.md", place_in_turn("turn-1", "message-1")) is not None
    write_as_agent(paths, "jazz.md", note_text("jazz", "plays jazz piano", "Jazz piano, Tuesdays."))
    assert folder.record("jazz.md", None) is not None

    changes = client.get("/api/memory/changes").get_json()["changes"]

    assert [(change["note_id"], change["chat_id"]) for change in changes] == [("jazz", None), ("tea", TEST_CHAT_ID)]
    assert [(change["kind"], change["title"], change["can_undo"]) for change in changes] == [
        ("changed", "Jazz", True),
        ("changed", "Tea", True),
    ]


def test_undo_is_offered_for_neither_an_added_note_nor_a_removed_one_and_only_a_present_note_is_named(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "cats.md", note_text("cats", "has two cats", "The user has two cats."))
    with (paths.memory_dir / "MEMORY.md").open("a") as index:
        index.write("- [Cats](cats.md) — has two cats\n")
    assert folder.record("cats.md", None) is not None
    write_as_agent(paths, "jazz.md", note_text("jazz", "plays jazz piano", "Jazz piano, Tuesdays."))
    assert folder.record("jazz.md", None) is not None
    jazz = folder.get_note(NoteId("jazz"))
    folder.remove_note(jazz.id, jazz.version)
    (paths.memory_dir / "tea.md").unlink()
    write_as_agent(paths, "MEMORY.md", "- [Cats](cats.md) — has two cats\n")
    assert folder.record("tea.md", None) is not None

    changes = client.get("/api/memory/changes").get_json()["changes"]

    assert [
        (change["kind"], change["title"], change["note_id"], change["can_undo"], change["is_text_removed"])
        for change in changes
    ] == [
        ("deleted", "Tea", None, True, False),
        ("changed", "", None, False, True),
        ("added", "Cats", "cats", False, False),
    ]


def test_undo_puts_the_note_back_and_answers_the_change_as_undone(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Coffee now."))
    change = folder.record("tea.md", None)
    assert change is not None

    response = client.post(f"/api/memory/changes/{change.change_id}/undo", json={"is_forced": False})

    assert response.status_code == 200
    assert response.get_json()["undone_at"] is not None
    assert response.get_json()["can_undo"] is False
    assert "The user likes green tea." in (paths.memory_dir / "tea.md").read_text()


def test_undo_of_a_note_changed_since_says_why_until_it_is_forced(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Coffee now."))
    change = folder.record("tea.md", None)
    assert change is not None
    write_as_agent(paths, "tea.md", note_text("tea", "likes green tea", "Coffee, then tea again."))
    path = f"/api/memory/changes/{change.change_id}/undo"

    refused = client.post(path, json={"is_forced": False})
    assert refused.status_code == 409
    assert refused.get_json()["detail"].startswith("Changed again since: Tea.")
    assert "Coffee, then tea again." in (paths.memory_dir / "tea.md").read_text()

    forced = client.post(path, json={"is_forced": True})
    assert forced.status_code == 200
    assert "The user likes green tea." in (paths.memory_dir / "tea.md").read_text()


def test_undo_of_an_added_note_or_an_unknown_change_is_refused(
    client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea_and_jazz(folder, paths)
    write_as_agent(paths, "cats.md", note_text("cats", "has two cats", "The user has two cats."))
    added = folder.record("cats.md", None)
    assert added is not None

    not_offered = client.post(f"/api/memory/changes/{added.change_id}/undo", json={"is_forced": True})
    assert not_offered.status_code == 400
    assert (paths.memory_dir / "cats.md").exists()

    unknown = client.post("/api/memory/changes/20260301T093000000000-abcdef/undo", json={"is_forced": False})
    assert unknown.status_code == 404


def test_restoring_a_deleted_note_while_an_agent_keeps_rewriting_the_index_asks_to_try_again(
    folder: MemoryFolder, paths: MemoryPaths, static_directory: Path, registry_path: Path
) -> None:
    _with_tea_and_jazz(folder, paths)
    (paths.memory_dir / "jazz.md").unlink()
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes green tea\n")
    deleted = folder.record("jazz.md", None)
    assert deleted is not None
    agent_texts = tuple(f"- [Tea](tea.md) — likes green tea\n# Index {attempt}\n" for attempt in range(6))
    busy_folder = IndexOutrunByAnAgentMemoryFolder(paths=paths, index_texts_written=agent_texts)
    client = create_app(busy_folder, static_directory, registry_path).test_client()

    response = client.post(f"/api/memory/changes/{deleted.change_id}/undo", json={"is_forced": False})

    assert response.status_code == 503
    assert "Try again" in response.get_json()["detail"]
