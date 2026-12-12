import json
import stat
from pathlib import Path

import pytest

from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import SealError
from person_sandbox.identity import OWNER
from person_sandbox.identity import person_key
from person_sandbox.identity import viewer_from_header
from person_sandbox.store import PersonStore
from person_sandbox.testing import assert_no_plaintext_on_disk
from person_sandbox.testing import assert_store_isolated
from person_sandbox.testing import identity_header

SECRET = "my secret wish is to sail around the world"
VISITOR_A = viewer_from_header(identity_header(user_id="user-a", email="a@example.com"))
VISITOR_B = viewer_from_header(identity_header(user_id="user-b", email="b@example.com"))


@pytest.fixture
def store(tmp_path: Path) -> PersonStore:
    return PersonStore(tmp_path, "test app v1")


def test_a_person_reads_back_what_they_wrote_and_nobody_else_does(store: PersonStore) -> None:
    store.write(VISITOR_A, "answers", {"wish": SECRET})
    assert store.read(VISITOR_A, "answers") == {"wish": SECRET}
    assert store.read(VISITOR_B, "answers") is None
    assert store.read(OWNER, "answers", default={}) == {}
    assert store.documents(VISITOR_A) == ["answers"]
    assert store.documents(VISITOR_B) == []


def test_the_layout_on_disk_is_hashed_folders_of_sealed_files(store: PersonStore, tmp_path: Path) -> None:
    store.write(VISITOR_A, "answers", {"wish": SECRET})
    path = tmp_path / "people" / person_key("user-a") / "answers.enc"
    assert path.is_file()
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "people").stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert store.person_keys() == [person_key("user-a")]
    assert_no_plaintext_on_disk(tmp_path, SECRET, "sail", "user-a", "a@example.com")


def test_a_rewrite_replaces_the_document_and_leaves_no_temporary_files(store: PersonStore) -> None:
    store.write(VISITOR_A, "answers", {"n": 1})
    store.write(VISITOR_A, "answers", {"n": 2})
    assert store.read(VISITOR_A, "answers") == {"n": 2}
    assert [p.name for p in store.folder(VISITOR_A).iterdir()] == ["answers.enc"]


def test_a_document_moved_into_another_persons_folder_does_not_open(store: PersonStore) -> None:
    store.write(VISITOR_A, "answers", {"wish": SECRET})
    target = store.path_of(VISITOR_B, "answers")
    target.parent.mkdir(parents=True)
    target.write_bytes(store.path_of(VISITOR_A, "answers").read_bytes())
    with pytest.raises(SealError):
        store.read(VISITOR_B, "answers")


def test_two_apps_sharing_a_data_dir_cannot_read_each_other(tmp_path: Path) -> None:
    PersonStore(tmp_path, "app one v1").write(VISITOR_A, "answers", {"x": 1})
    with pytest.raises(SealError):
        PersonStore(tmp_path, "app two v1").read(VISITOR_A, "answers")


def test_delete_one_document_and_delete_everything(store: PersonStore) -> None:
    store.write(VISITOR_A, "answers", {"x": 1})
    store.write(VISITOR_A, "drafts", {"y": 2})
    assert store.delete(VISITOR_A, "drafts")
    assert not store.delete(VISITOR_A, "drafts")
    assert store.documents(VISITOR_A) == ["answers"]
    assert store.delete_person(VISITOR_A)
    assert not store.folder(VISITOR_A).exists()
    assert not store.delete_person(VISITOR_A)


@pytest.mark.parametrize("document", ["../escape", "a/b", "", ".key"])
def test_document_names_cannot_leave_the_persons_folder(store: PersonStore, document: str) -> None:
    with pytest.raises(InvalidNameError):
        store.write(VISITOR_A, document, {})


def test_a_person_key_cannot_leave_the_people_folder(store: PersonStore) -> None:
    with pytest.raises(InvalidNameError):
        store.read("../owner", "answers")


def test_sealed_text_values_for_a_database_are_bound_to_the_person(store: PersonStore) -> None:
    stored = store.seal_text(VISITOR_A, SECRET)
    assert SECRET not in stored
    assert store.open_text(VISITOR_A, stored) == SECRET
    with pytest.raises(SealError):
        store.open_text(VISITOR_B, stored)


def test_import_plaintext_keeps_the_source_until_asked_and_verified(store: PersonStore, tmp_path: Path) -> None:
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps({"wish": SECRET}))
    first = store.import_plaintext(VISITOR_A, "answers", source)
    assert first.sealed and first.verified and not first.removed_source
    assert source.exists()
    second = store.import_plaintext(VISITOR_A, "answers", source, remove_source=True)
    assert second.already_sealed and second.verified and second.removed_source
    assert not source.exists()
    assert store.read(VISITOR_A, "answers") == {"wish": SECRET}
    assert_no_plaintext_on_disk(tmp_path, SECRET)


def test_import_never_overwrites_a_newer_sealed_copy(store: PersonStore, tmp_path: Path) -> None:
    store.write(VISITOR_A, "answers", {"wish": "newer"})
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps({"wish": "older"}))
    outcome = store.import_plaintext(VISITOR_A, "answers", source, remove_source=True)
    assert outcome.already_sealed and not outcome.verified and not outcome.removed_source
    assert store.read(VISITOR_A, "answers") == {"wish": "newer"}
    assert source.exists()


def test_seal_legacy_folders_converts_every_person_and_skips_unreadable_files(
    store: PersonStore, tmp_path: Path
) -> None:
    for key, content in ((person_key("user-a"), json.dumps({"wish": SECRET})), ("owner", json.dumps({"o": 1}))):
        (tmp_path / "people" / key).mkdir(parents=True)
        (tmp_path / "people" / key / "answers.json").write_text(content)
    (tmp_path / "people" / person_key("user-b")).mkdir(parents=True)
    (tmp_path / "people" / person_key("user-b") / "answers.json").write_text("{not json")

    kept = store.seal_legacy_folders("answers.json", "answers")
    assert (kept.sealed, kept.removed_plaintext) == (2, 0)
    assert kept.unreadable == (person_key("user-b"),)
    assert (tmp_path / "people" / "owner" / "answers.json").exists()

    removed = store.seal_legacy_folders("answers.json", "answers", remove_plaintext=True)
    assert (removed.sealed, removed.already_sealed, removed.removed_plaintext) == (0, 2, 2)
    assert store.read(VISITOR_A, "answers") == {"wish": SECRET}
    assert store.read(OWNER, "answers") == {"o": 1}
    assert not (tmp_path / "people" / person_key("user-a") / "answers.json").exists()


def test_the_store_passes_its_own_isolation_helper() -> None:
    assert_store_isolated(lambda data_dir: PersonStore(data_dir, "test app v1"))
