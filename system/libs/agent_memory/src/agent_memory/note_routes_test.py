from flask.testing import FlaskClient

from agent_memory.folder import MemoryFolder
from agent_memory.paths import MemoryPaths
from agent_memory.testing import ChangeCounter
from agent_memory.testing import PREVIEW_REFUSAL
from agent_memory.testing import VISITOR_IDENTITY_HEADER
from agent_memory.testing import note_text
from agent_memory.testing import write_as_agent

SECRET_BODY = "The user's locker code is 7319-SECRET."
TEA_PATH = "/api/memory/notes/tea"


def _with_tea(folder: MemoryFolder, paths: MemoryPaths) -> dict[str, object]:
    write_as_agent(paths, "tea.md", note_text("tea", "likes tea", SECRET_BODY))
    write_as_agent(paths, "MEMORY.md", "- [Tea](tea.md) — likes tea\n")
    folder.adopt()
    return folder.get_note(folder.list_notes()[0].id).model_dump(mode="json")


def _draft_of(note: dict[str, object], body: str) -> dict[str, object]:
    return {"title": note["title"], "summary": note["summary"], "kind": note["kind"], "body": body}


def test_a_note_reads_with_its_version(note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths) -> None:
    note = _with_tea(folder, paths)
    response = note_client.get(TEA_PATH)
    assert response.status_code == 200
    assert response.get_json()["body"] == SECRET_BODY
    assert response.get_json()["version"] == note["version"]


def test_a_save_at_the_current_version_answers_the_new_version_and_says_the_notes_changed(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    response = note_client.put(TEA_PATH, json={"version": note["version"], "draft": _draft_of(note, "Green tea.")})
    assert response.status_code == 200
    assert response.get_json()["body"] == "Green tea."
    assert response.get_json()["version"] != note["version"]
    assert "Green tea." in (paths.memory_dir / "tea.md").read_text()
    assert change_counter.count == 1


def test_a_save_by_the_id_a_note_was_listed_under_before_an_edit_converted_it_answers_with_the_note_it_became(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "# Index\n")
    folder.adopt()
    write_as_agent(paths, "MEMORY.md", "# Index\n- Likes tea\n- Locker code QZXL\n")
    listed = {note.raw: note.model_dump(mode="json") for note in folder.list_notes()}
    tea, locker = listed["- Likes tea"], listed["- Locker code QZXL"]
    saved = note_client.put(
        f"/api/memory/notes/{tea['id']}", json={"version": tea["version"], "draft": _draft_of(tea, "Tea.")}
    )
    assert saved.status_code == 200
    response = note_client.put(
        f"/api/memory/notes/{locker['id']}", json={"version": locker["version"], "draft": _draft_of(locker, "Mine.")}
    )
    assert response.status_code == 409
    assert response.get_json()["note"]["id"] == "locker-code-qzxl"
    assert "Mine." not in (paths.memory_dir / "locker-code-qzxl.md").read_text()


def test_a_save_from_an_old_version_is_refused_with_the_note_as_it_is_now(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    write_as_agent(paths, "tea.md", note_text("tea", "likes tea", "Changed by an agent."))
    response = note_client.put(TEA_PATH, json={"version": note["version"], "draft": _draft_of(note, "Mine.")})
    assert response.status_code == 409
    assert response.get_json()["note"]["body"] == "Changed by an agent."
    assert "Mine." not in (paths.memory_dir / "tea.md").read_text()
    assert change_counter.count == 0


def test_a_draft_that_cannot_be_saved_is_refused_with_the_editor_s_sentence(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    note = _with_tea(folder, paths)
    draft = {**_draft_of(note, "Green tea."), "summary": " "}
    response = note_client.put(TEA_PATH, json={"version": note["version"], "draft": draft})
    assert response.status_code == 400
    assert response.get_json()["detail"] == "Add a one-line summary."


def test_a_note_that_is_not_utf8_is_refused_on_save(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    write_as_agent(paths, "MEMORY.md", "")
    (paths.memory_dir / "odd.md").write_bytes(b"---\nname: odd\ndescription: odd\n---\n\nbad \xff\n")
    note = note_client.get("/api/memory/notes/odd").get_json()
    response = note_client.put(
        "/api/memory/notes/odd", json={"version": note["version"], "draft": _draft_of(note, "new")}
    )
    assert response.status_code == 409
    assert (paths.memory_dir / "odd.md").read_bytes().endswith(b"bad \xff\n")


def test_a_removal_answers_no_content_then_not_found(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    assert note_client.delete(TEA_PATH, json={"version": note["version"]}).status_code == 204
    assert not (paths.memory_dir / "tea.md").exists()
    assert note_client.delete(TEA_PATH, json={"version": note["version"]}).status_code == 404
    assert note_client.get(TEA_PATH).status_code == 404
    assert change_counter.count == 1


def test_a_preview_refuses_every_change_and_writes_nothing(
    refused_note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    saved_text = (paths.memory_dir / "tea.md").read_text()
    put = refused_note_client.put(TEA_PATH, json={"version": note["version"], "draft": _draft_of(note, "Mine.")})
    delete = refused_note_client.delete(TEA_PATH, json={"version": note["version"]})
    assert (put.status_code, delete.status_code) == (403, 403)
    assert put.get_json()["detail"] == PREVIEW_REFUSAL
    assert delete.get_json()["detail"] == PREVIEW_REFUSAL
    assert (paths.memory_dir / "tea.md").read_text() == saved_text
    assert refused_note_client.get(TEA_PATH).status_code == 200
    assert change_counter.count == 0


def test_a_visitor_can_neither_read_nor_change_a_note(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    saved_text = (paths.memory_dir / "tea.md").read_text()
    headers = {"X-Imbue-Identity": VISITOR_IDENTITY_HEADER}
    responses = (
        note_client.get(TEA_PATH, headers=headers),
        note_client.put(
            TEA_PATH, json={"version": note["version"], "draft": _draft_of(note, "Mine.")}, headers=headers
        ),
        note_client.delete(TEA_PATH, json={"version": note["version"]}, headers=headers),
    )
    assert [response.status_code for response in responses] == [403, 403, 403]
    assert not any("7319" in response.get_data(as_text=True) for response in responses)
    assert (paths.memory_dir / "tea.md").read_text() == saved_text
    assert change_counter.count == 0


def test_a_header_that_does_not_parse_is_refused(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea(folder, paths)
    response = note_client.get(TEA_PATH, headers={"X-Imbue-Identity": "{not json"})
    assert response.status_code == 403
    assert "7319" not in response.get_data(as_text=True)


def test_an_id_naming_a_path_outside_the_folder_is_not_found(
    note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths
) -> None:
    _with_tea(folder, paths)
    (paths.memory_dir.parent / "secret.md").write_text("OUTSIDE-6402\n")
    for path in (
        "/api/memory/notes/..%2Fsecret",
        "/api/memory/notes/..",
        "/api/memory/notes/%2E%2E%2Fsecret",
        "/api/memory/notes/%20",
    ):
        response = note_client.get(path)
        assert response.status_code == 404, path
        assert "OUTSIDE-6402" not in response.get_data(as_text=True)


def test_an_index_that_never_holds_still_is_not_reported_as_a_changed_note(
    busy_index_note_client: FlaskClient, folder: MemoryFolder, paths: MemoryPaths, change_counter: ChangeCounter
) -> None:
    note = _with_tea(folder, paths)
    put = busy_index_note_client.put(TEA_PATH, json={"version": note["version"], "draft": _draft_of(note, "Mine.")})
    delete = busy_index_note_client.delete(TEA_PATH, json={"version": note["version"]})
    assert (put.status_code, delete.status_code) == (503, 503)
    assert "partly saved" in put.get_json()["detail"]
    assert "note" not in put.get_json()
    assert change_counter.count == 2
