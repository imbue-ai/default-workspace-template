"""The helpers must catch the failures they exist for, or every app test built on them passes vacuously."""

from pathlib import Path

import pytest

from person_sandbox.identity import viewer_from_header
from person_sandbox.store import PersonStore
from person_sandbox.testing import IDENTITY_HEADER
from person_sandbox.testing import assert_no_plaintext_on_disk
from person_sandbox.testing import assert_people_isolated
from person_sandbox.testing import assert_store_isolated


class _NotesApp:
    """A tiny stand-in for an app's save/load routes, keyed by the store, optionally leaky."""

    def __init__(self, data_dir: Path, *, leaky: bool = False, forgetful: bool = False) -> None:
        self.store = PersonStore(data_dir, "notes v1")
        self.leaky = leaky
        self.forgetful = forgetful

    def save(self, headers: dict[str, str], text: str) -> None:
        viewer = viewer_from_header(headers.get(IDENTITY_HEADER))
        notes = self.store.read(viewer, "notes", default=[])
        assert isinstance(notes, list)
        if not self.forgetful:
            self.store.write(viewer, "notes", [*notes, text])

    def load(self, headers: dict[str, str]) -> str:
        viewer = viewer_from_header(headers.get(IDENTITY_HEADER))
        if self.leaky:
            return " ".join(str(self.store.read(key, "notes", default=[])) for key in self.store.person_keys())
        return str(self.store.read(viewer, "notes", default=[]))


def test_people_isolated_passes_for_a_well_behaved_app(tmp_path: Path) -> None:
    app = _NotesApp(tmp_path)
    assert_people_isolated(app.save, app.load)


def test_people_isolated_catches_an_app_that_shows_everyones_data(tmp_path: Path) -> None:
    app = _NotesApp(tmp_path, leaky=True)
    with pytest.raises(AssertionError, match="can see"):
        assert_people_isolated(app.save, app.load)


def test_people_isolated_refuses_to_pass_when_nothing_was_saved(tmp_path: Path) -> None:
    app = _NotesApp(tmp_path, forgetful=True)
    with pytest.raises(AssertionError, match="isolation is unproven"):
        assert_people_isolated(app.save, app.load)


def test_people_isolated_can_allow_an_owner_overview(tmp_path: Path) -> None:
    app = _NotesApp(tmp_path)
    owner_view = _NotesApp(tmp_path, leaky=True)

    def load(headers: dict[str, str]) -> str:
        return owner_view.load(headers) if '"owner":true' in headers[IDENTITY_HEADER] else app.load(headers)

    assert_people_isolated(app.save, load, owner_sees_visitors=True)


def test_no_plaintext_finds_readable_text_in_any_form(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text('{"note": "caf\\u00e9 secret"}')
    (tmp_path / "b.db-wal").write_bytes("hidden".encode("utf-16-le"))
    (tmp_path / "user-a").mkdir()
    (tmp_path / "user-a" / "x").write_bytes(b"\x00")
    with pytest.raises(AssertionError) as raised:
        assert_no_plaintext_on_disk(tmp_path, "café secret", "hidden", "user-a")
    message = str(raised.value)
    assert "a.json (JSON-escaped)" in message
    assert "b.db-wal (utf-16)" in message
    assert "user-a (in its name)" in message
    assert "café" not in message


def test_no_plaintext_refuses_an_empty_data_dir_unless_told(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="proves nothing"):
        assert_no_plaintext_on_disk(tmp_path, "x")
    assert_no_plaintext_on_disk(tmp_path, "x", require_files=False)


def test_store_isolated_catches_a_store_that_ignores_the_person() -> None:
    class _OneFolderStore(PersonStore):
        def folder(self, person: object) -> Path:
            return self.people_dir / "everyone"

    with pytest.raises(AssertionError):
        assert_store_isolated(lambda data_dir: _OneFolderStore(data_dir, "bad v1"))
