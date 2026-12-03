"""The note reader and writer, on throwaway repositories (never the live notes ref)."""

import json
import subprocess
import threading
from pathlib import Path

import pytest

from user_changes.errors import HumanNoteError
from user_changes.notes import (
    DEFAULT_NOTES_REF,
    ChangeNote,
    NoteEntry,
    NoteSource,
    Requester,
    notes_ref_from_environment,
    read_all_notes,
    read_note,
    write_note,
)

TEST_REF = "refs/notes/user-changes-test"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "agent-a@host-h")
    _git(tmp_path, "config", "user.name", "a")
    for index in range(3):
        (tmp_path / "file.txt").write_text(f"{index}\n")
        _git(tmp_path, "add", "file.txt")
        _git(tmp_path, "commit", "-q", "-m", f"commit {index}")
    return tmp_path


def _commits(repo: Path) -> list[str]:
    return _git(repo, "rev-list", "HEAD").split()


def _note(text: str, source: NoteSource = NoteSource.AGENT) -> ChangeNote:
    return ChangeNote(
        entries=(
            NoteEntry(app="app:articles", app_name="Articles", show=True, text=text),
        ),
        requested_by=Requester(id="owner", name="Alex"),
        source=source,
    )


def test_notes_ref_is_a_setting_with_the_live_default() -> None:
    assert notes_ref_from_environment({}) == DEFAULT_NOTES_REF
    assert notes_ref_from_environment({"USER_CHANGES_NOTES_REF": TEST_REF}) == TEST_REF


def test_written_note_reads_back_on_its_own_ref_only(repo: Path) -> None:
    commit = _commits(repo)[0]
    note = _note("Articles can now hide read ones, because you asked — café")
    assert write_note(repo, TEST_REF, commit, note) is True
    assert read_note(repo, TEST_REF, commit) == note
    assert read_all_notes(repo, TEST_REF) == {commit: note}
    assert read_note(repo, DEFAULT_NOTES_REF, commit) is None
    assert (
        json.loads(_git(repo, "notes", "--ref", TEST_REF, "show", commit))["version"]
        == 1
    )


def test_writing_the_same_note_twice_changes_nothing(repo: Path) -> None:
    commit = _commits(repo)[0]
    write_note(repo, TEST_REF, commit, _note("Same"))
    ref_before = _git(repo, "rev-parse", TEST_REF)
    assert write_note(repo, TEST_REF, commit, _note("Same")) is False
    assert _git(repo, "rev-parse", TEST_REF) == ref_before


def test_writing_never_touches_another_commits_note(repo: Path) -> None:
    first, second, _third = _commits(repo)
    write_note(repo, TEST_REF, first, _note("First"))
    write_note(repo, TEST_REF, second, _note("Second"))
    write_note(repo, TEST_REF, second, _note("Second, reworded"))
    notes = read_all_notes(repo, TEST_REF)
    assert notes[first] == _note("First")
    assert notes[second] == _note("Second, reworded")


def test_an_agent_cannot_replace_a_persons_note_but_a_person_can(repo: Path) -> None:
    commit = _commits(repo)[0]
    write_note(repo, TEST_REF, commit, _note("Edited by hand", NoteSource.HUMAN))
    with pytest.raises(HumanNoteError):
        write_note(repo, TEST_REF, commit, _note("Agent rewrite"))
    write_note(repo, TEST_REF, commit, _note("Edited again by hand", NoteSource.HUMAN))
    assert read_note(repo, TEST_REF, commit) == _note(
        "Edited again by hand", NoteSource.HUMAN
    )


def test_malformed_and_unknown_version_notes_read_as_none(repo: Path) -> None:
    first, second, third = _commits(repo)
    _git(repo, "notes", "--ref", TEST_REF, "add", "-m", "not json", first)
    _git(
        repo,
        "notes",
        "--ref",
        TEST_REF,
        "add",
        "-m",
        json.dumps({"version": 99, "entries": []}),
        second,
    )
    write_note(repo, TEST_REF, third, _note("Fine"))
    notes = read_all_notes(repo, TEST_REF)
    assert notes == {first: None, second: None, third: _note("Fine")}


def test_empty_entries_note_round_trips(repo: Path) -> None:
    commit = _commits(repo)[0]
    note = ChangeNote(
        entries=(),
        requested_by=Requester(id="owner", name="Alex"),
        source=NoteSource.AGENT,
    )
    write_note(repo, TEST_REF, commit, note)
    assert read_note(repo, TEST_REF, commit) == note


def test_two_writers_at_once_both_land(repo: Path) -> None:
    commits = _commits(repo)
    errors: list[BaseException] = []

    def writer(commit: str, text: str) -> None:
        try:
            write_note(repo, TEST_REF, commit, _note(text))
        except BaseException as e:  # noqa: BLE001 - surfaced to the test thread below
            errors.append(e)

    threads = [
        threading.Thread(target=writer, args=(commit, f"note {i}"))
        for i, commit in enumerate(commits)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    notes = read_all_notes(repo, TEST_REF)
    assert {commit: note.entries[0].text for commit, note in notes.items() if note} == {
        commit: f"note {i}" for i, commit in enumerate(commits)
    }
