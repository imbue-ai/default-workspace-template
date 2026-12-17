from collections.abc import Sequence
from pathlib import Path

import pytest

from agent_memory.data_types import NoteDraft
from agent_memory.errors import IndexBusyError
from agent_memory.errors import InvalidNoteError
from agent_memory.errors import NoteChangedError
from agent_memory.errors import NoteNotFoundError
from agent_memory.errors import NoteUnreadableError
from agent_memory.mock_note_files_test import AgentWritingNoteFiles
from agent_memory.notes import NoteFiles
from agent_memory.notes import readable_text
from agent_memory.notes import rewrite_index_file
from agent_memory.primitives import NoteId
from agent_memory.primitives import NoteVersion

NOTE = """---
name: likes-tea
description: User likes tea
metadata:
  node_type: memory
  type: user
  originSessionId: 842d7ff2
---

The user likes tea.

**Why:** Said so.
"""

INDEX = """# User Preferences

- [Likes tea](likes-tea.md) — user likes tea
- Always add emoticons
"""


def test_a_note_reads_as_its_summary_and_text_without_the_bookkeeping() -> None:
    text = readable_text("likes-tea.md", NOTE)
    assert text == "Summary: User likes tea\n\nThe user likes tea.\n\nWhy: Said so."


def test_the_index_reads_as_titles_and_summaries() -> None:
    assert readable_text("MEMORY.md", INDEX) == "User Preferences\n\nLikes tea — user likes tea\nAlways add emoticons"


@pytest.mark.parametrize("separator", [" ", "\x0c"], ids=["line separator", "form feed"])
def test_an_index_line_holding_another_line_break_reads_as_one_line(separator: str) -> None:
    index = f"# Prefs\n- Likes tea{separator}and coffee\n"
    assert readable_text("MEMORY.md", index) == f"Prefs\nLikes tea{separator}and coffee"


def test_a_missing_file_stays_missing() -> None:
    assert readable_text("likes-tea.md", None) is None


def _draft(title: str, summary: str = "a summary", body: str = "remember this", kind: str = "user") -> NoteDraft:
    return NoteDraft(title=title, summary=summary, kind=kind, body=body)


def _index(notes: NoteFiles) -> str:
    return (notes.memory_dir / "MEMORY.md").read_text()


def _write(notes: NoteFiles, name: str, text: str) -> None:
    notes.memory_dir.mkdir(parents=True, exist_ok=True)
    (notes.memory_dir / name).write_text(text)


def test_a_new_note_gets_a_file_and_an_index_line(notes: NoteFiles) -> None:
    note = notes.create(_draft("Likes tea", "user likes tea"))
    assert note.file_name == "likes-tea.md"
    assert _index(notes) == "- [Likes tea](likes-tea.md) — user likes tea\n"
    assert [listed.id for listed in notes.list_notes()] == ["likes-tea"]


def test_a_missing_folder_lists_no_notes_and_a_new_note_makes_it(notes: NoteFiles) -> None:
    assert not notes.memory_dir.exists()
    assert notes.list_notes() == ()
    notes.create(_draft("Tea"))
    assert (notes.memory_dir / "tea.md").is_file()


def test_a_title_with_square_brackets_is_refused(notes: NoteFiles) -> None:
    with pytest.raises(InvalidNoteError, match="square brackets"):
        notes.create(_draft("Likes [green] tea"))
    note = notes.create(_draft("Likes tea"))
    with pytest.raises(InvalidNoteError, match="square brackets"):
        notes.update(note.id, note.version, _draft("Likes tea]"))
    assert not (notes.memory_dir / "likes-green-tea.md").exists()


def test_a_new_title_renames_the_file_and_every_link_to_it(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Likes tea"))
    notes.create(_draft("Morning routine", body="Starts with tea, see [[likes-tea]] and [[ likes-tea ]]."))
    _write(notes, "MEMORY.md", _index(notes) + "- Ask before [[likes-tea]] changes\n")
    renamed = notes.update(tea.id, tea.version, _draft("Likes green tea"))
    assert (renamed.id, renamed.name) == ("likes-green-tea", "likes-green-tea")
    assert not (notes.memory_dir / "likes-tea.md").exists()
    assert "name: likes-green-tea" in (notes.memory_dir / "likes-green-tea.md").read_text()
    assert "[[likes-green-tea]] and [[likes-green-tea]]" in (notes.memory_dir / "morning-routine.md").read_text()
    assert _index(notes).splitlines() == [
        "- [Likes green tea](likes-green-tea.md) — a summary",
        "- [Morning routine](morning-routine.md) — a summary",
        "- Ask before [[likes-green-tea]] changes",
    ]


def test_a_new_title_that_slugs_the_same_keeps_the_file(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Likes tea"))
    kept = notes.update(tea.id, tea.version, _draft("Likes Tea!"))
    assert kept.id == "likes-tea"
    assert _index(notes) == "- [Likes Tea!](likes-tea.md) — a summary\n"


def test_a_rename_onto_a_taken_name_takes_the_next_free_one(notes: NoteFiles) -> None:
    notes.create(_draft("Coffee"))
    tea = notes.create(_draft("Tea"))
    assert notes.update(tea.id, tea.version, _draft("Coffee")).file_name == "coffee-2.md"
    assert sorted(path.name for path in notes.memory_dir.glob("*.md")) == ["MEMORY.md", "coffee-2.md", "coffee.md"]


def test_saving_a_note_written_into_the_index_gives_it_a_file_in_its_place(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "# Prefs\n\n- Always add emoticons\n")
    (loose,) = notes.list_notes()
    assert loose.is_index_only
    saved = notes.update(loose.id, loose.version, _draft("Emoticons", "add emoticons"))
    assert saved.file_name == "emoticons.md"
    assert _index(notes) == "# Prefs\n\n- [Emoticons](emoticons.md) — add emoticons\n"


def test_a_note_changed_elsewhere_is_not_overwritten(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Tea"))
    edited = tea.raw + "edited by hand\n"
    _write(notes, "tea.md", edited)
    with pytest.raises(NoteChangedError):
        notes.update(tea.id, tea.version, _draft("Tea", body="new"))
    with pytest.raises(NoteChangedError):
        notes.remove(tea.id, tea.version)
    assert (notes.memory_dir / "tea.md").read_text() == edited


def test_removing_a_note_removes_its_file_and_its_index_line(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Tea"))
    notes.create(_draft("Coffee"))
    notes.remove(tea.id, tea.version)
    assert not (notes.memory_dir / "tea.md").exists()
    assert _index(notes) == "- [Coffee](coffee.md) — a summary\n"


def test_removing_or_saving_a_note_already_gone_is_not_found(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Tea"))
    notes.remove(tea.id, tea.version)
    with pytest.raises(NoteNotFoundError):
        notes.remove(tea.id, tea.version)
    with pytest.raises(NoteNotFoundError):
        notes.update(tea.id, tea.version, _draft("Tea"))


def test_the_readme_line_of_the_index_is_no_note(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "- [README](README.md)\n- [Tea](tea.md) — tea\n")
    _write(notes, "README.md", "What this folder is.\n")
    _write(notes, "tea.md", "---\nname: tea\ndescription: tea\n---\n\nTea.\n")
    assert [note.id for note in notes.list_notes()] == ["tea"]


def test_an_unknown_type_is_kept_when_the_note_is_saved(notes: NoteFiles) -> None:
    _write(notes, "tea.md", "---\nname: tea\ndescription: tea\nmetadata:\n  type: preference\n---\n\nTea.\n")
    (tea,) = notes.list_notes()
    assert tea.kind == "preference"
    notes.update(tea.id, tea.version, _draft("Tea", "tea", body="Green tea.", kind=tea.kind))
    assert "type: preference" in (notes.memory_dir / "tea.md").read_text()


def test_an_index_line_with_a_colon_is_the_note_s_own_line(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "- [Tea](tea.md): likes tea\n")
    _write(notes, "tea.md", "---\nname: tea\ndescription: likes tea\n---\n\nTea.\n")
    (tea,) = notes.list_notes()
    assert (tea.id, tea.title, tea.is_index_only) == ("tea", "Tea", False)


def test_a_note_without_frontmatter_takes_its_summary_from_its_index_line_and_saves(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "- [Bare](bare.md) — hook\n")
    _write(notes, "bare.md", "Just text.\n")
    (bare,) = notes.list_notes()
    assert (bare.title, bare.summary, bare.body) == ("Bare", "hook", "Just text.")
    saved = notes.update(
        bare.id, bare.version, NoteDraft(title=bare.title, summary=bare.summary, kind=bare.kind, body="More text.")
    )
    assert (saved.summary, saved.body) == ("hook", "More text.")


def test_a_note_with_no_summary_anywhere_needs_one_to_save(notes: NoteFiles) -> None:
    _write(notes, "bare.md", "Just text.\n")
    (bare,) = notes.list_notes()
    assert bare.summary == ""
    with pytest.raises(InvalidNoteError, match="summary"):
        notes.update(bare.id, bare.version, _draft("Bare", summary=bare.summary))


def test_a_note_that_is_not_utf8_is_listed_but_not_saved(notes: NoteFiles) -> None:
    notes.memory_dir.mkdir(parents=True)
    original = b"---\nname: odd\ndescription: odd\n---\n\nbad \xff byte\n"
    (notes.memory_dir / "odd.md").write_bytes(original)
    (odd,) = notes.list_notes()
    assert "bad" in odd.body
    with pytest.raises(NoteUnreadableError):
        notes.update(odd.id, odd.version, _draft("Odd", body="new"))
    assert (notes.memory_dir / "odd.md").read_bytes() == original


def test_an_unknown_note_id_is_not_found(notes: NoteFiles) -> None:
    notes.create(_draft("Tea"))
    for note_id in ("nope", "..", "../secret"):
        with pytest.raises(NoteNotFoundError):
            notes.find(NoteId(note_id))


def test_a_line_appended_while_the_index_is_rewritten_is_kept(tmp_path: Path) -> None:
    index_path = tmp_path / "MEMORY.md"
    index_path.write_text("- [Tea](tea.md) — tea\n")
    calls: list[int] = []

    def append_once_then_edit(lines: Sequence[str]) -> list[str]:
        if not calls:
            # An agent's append lands after the library read the index and before it replaced it.
            index_path.write_text(index_path.read_text() + "- [Agent](agent.md) — agent\n")
        calls.append(len(lines))
        return [line.replace("— tea", "— green tea") for line in lines]

    rewrite_index_file(index_path, append_once_then_edit)
    assert index_path.read_text() == "- [Tea](tea.md) — green tea\n- [Agent](agent.md) — agent\n"
    assert calls == [1, 2]


def test_an_index_that_keeps_changing_under_a_rewrite_is_refused(tmp_path: Path) -> None:
    index_path = tmp_path / "MEMORY.md"
    index_path.write_text("- start\n")

    def append_every_time(lines: Sequence[str]) -> list[str]:
        index_path.write_text(index_path.read_text() + "- more\n")
        return [*lines, "- mine"]

    with pytest.raises(IndexBusyError):
        rewrite_index_file(index_path, append_every_time)
    assert "- mine" not in index_path.read_text()


def test_a_line_an_agent_appends_while_loose_lines_are_converted_is_kept(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "# Index\n- Likes green tea\n")
    agent_line = "- [Agent](agent.md) — the agent's own note"
    converting = AgentWritingNoteFiles(
        memory_dir=notes.memory_dir, index_texts_written=(f"# Index\n- Likes green tea\n{agent_line}\n",)
    )
    assert converting.convert_loose_lines(kept_line=None) == {"- Likes green tea": "likes-green-tea.md"}
    assert _index(notes) == f"# Index\n- [Likes green tea](likes-green-tea.md) — Likes green tea\n{agent_line}\n"
    assert converting.attempts == 2


def test_a_loose_line_with_square_brackets_is_converted_once_into_a_line_that_points_at_its_file(
    notes: NoteFiles,
) -> None:
    _write(notes, "MEMORY.md", "# Index\n- Use [[tea]] links, see [x]\n")
    assert notes.convert_loose_lines(kept_line=None) == {"- Use [[tea]] links, see [x]": "use-tea-links-see-x.md"}
    assert _index(notes) == "# Index\n- [Use tea links, see x](use-tea-links-see-x.md) — Use [[tea]] links, see [x]\n"
    assert notes.convert_loose_lines(kept_line=None) == {}


def test_a_nested_loose_line_keeps_its_place_under_its_parent_when_it_is_converted(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "# Index\n- Allergies:\n  - peanuts\n")
    notes.convert_loose_lines(kept_line=None)
    assert _index(notes) == "# Index\n- [Allergies:](allergies.md) — Allergies:\n  - [peanuts](peanuts.md) — peanuts\n"


def test_a_loose_line_an_agent_removes_while_it_is_converted_gets_no_file(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "# Index\n- Likes green tea\n")
    converting = AgentWritingNoteFiles(memory_dir=notes.memory_dir, index_texts_written=("# Index\n",))
    assert converting.convert_loose_lines(kept_line=None) == {}
    assert _index(notes) == "# Index\n"
    assert sorted(path.name for path in notes.memory_dir.iterdir()) == ["MEMORY.md"]


def test_loose_lines_whose_conversion_runs_out_of_tries_get_no_file(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "# Index\n- Likes green tea\n")
    texts = tuple(f"# Index\n- Likes green tea\n- [Agent {count}](agent-{count}.md) — agent\n" for count in range(20))
    converting = AgentWritingNoteFiles(memory_dir=notes.memory_dir, index_texts_written=texts)
    with pytest.raises(IndexBusyError):
        converting.convert_loose_lines(kept_line=None)
    assert sorted(path.name for path in notes.memory_dir.iterdir()) == ["MEMORY.md"]
    assert "- Likes green tea" in _index(notes).splitlines()


def test_saving_from_a_stale_version_is_refused_and_leaves_the_file(notes: NoteFiles) -> None:
    tea = notes.create(_draft("Tea"))
    with pytest.raises(NoteChangedError):
        notes.update(tea.id, NoteVersion("0000000000000000"), _draft("Tea", body="new"))
    assert (notes.memory_dir / "tea.md").read_text() == tea.raw


def test_a_note_never_takes_the_index_s_or_the_readme_s_file_name_in_any_case(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "- [Tea](tea.md) — tea\n")
    _write(notes, "README.md", "What this folder is.\n")
    _write(notes, "Tea.md", "---\nname: Tea\ndescription: tea\n---\n\nTea.\n")
    assert notes.create(_draft("Memory")).file_name == "memory-2.md"
    assert notes.create(_draft("Readme")).file_name == "readme-2.md"
    assert notes.create(_draft("tea")).file_name == "tea-2.md"
    assert (notes.memory_dir / "README.md").read_text() == "What this folder is.\n"
    assert _index(notes).splitlines()[0] == "- [Tea](tea.md) — tea"


def test_a_new_title_that_names_the_same_file_in_another_case_saves_in_place(notes: NoteFiles) -> None:
    _write(notes, "MEMORY.md", "- [Tea](Tea.md) — tea\n")
    _write(notes, "Tea.md", "---\nname: Tea\ndescription: tea\n---\n\nTea.\n")
    (tea,) = notes.list_notes()
    saved = notes.update(tea.id, tea.version, _draft("Tea.", "tea", body="Green tea, kept."))
    assert saved.file_name == "Tea.md"
    assert sorted(path.name for path in notes.memory_dir.iterdir()) == ["MEMORY.md", "Tea.md"]
    assert "Green tea, kept." in (notes.memory_dir / "Tea.md").read_text()
