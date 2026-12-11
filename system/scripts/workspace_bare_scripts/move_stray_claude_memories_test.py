"""Tests for move_stray_claude_memories.py: merging notes Claude wrote under /root into the shared folder."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from workspace_bare_scripts import move_stray_claude_memories

_NOW = datetime(2026, 12, 11, 6, 30, 0, tzinfo=timezone.utc)
_MOVED_NAME = "memories.moved-20261211T063000Z"


def _note(name: str, body: str) -> str:
    return f"---\nname: {name}\ndescription: {body}\nmetadata:\n  type: user\n---\n\n{body}\n"


def _make_dirs(tmp_path: Path) -> tuple[Path, Path]:
    stray = tmp_path / "root" / "workspace" / "data" / "memories"
    shared = tmp_path / "home" / "user" / "workspace" / "data" / "memories"
    stray.mkdir(parents=True)
    shared.mkdir(parents=True)
    return stray, shared


def test_copies_new_notes_and_their_index_lines_then_renames_the_stray_folder(
    tmp_path: Path,
) -> None:
    stray, shared = _make_dirs(tmp_path)
    (stray / "user_role.md").write_text(
        _note("user_role", "Weishi is a backend engineer")
    )
    (stray / "MEMORY.md").write_text(
        "# Index\n\n- [Role](user_role.md) - backend engineer\n"
    )
    (shared / "MEMORY.md").write_text("- [Tools](tools.md) - uses uv")

    report = move_stray_claude_memories.move_stray_notes(stray, shared, _NOW)

    assert report is not None
    assert report.copied == ("user_role.md",)
    assert (shared / "user_role.md").read_text() == _note(
        "user_role", "Weishi is a backend engineer"
    )
    assert (
        (shared / "MEMORY.md").read_text()
        == "- [Tools](tools.md) - uses uv\n- [Role](user_role.md) - backend engineer\n"
    )
    assert not stray.exists()
    assert report.moved_to == stray.with_name(_MOVED_NAME)
    assert (report.moved_to / "user_role.md").exists()


def test_never_overwrites_a_shared_note_and_copies_a_clashing_one_under_a_new_name(
    tmp_path: Path,
) -> None:
    stray, shared = _make_dirs(tmp_path)
    (shared / "user_role.md").write_text(_note("user_role", "shared version"))
    (stray / "user_role.md").write_text(_note("user_role", "stray version"))
    (stray / "same.md").write_text(_note("same", "identical"))
    (shared / "same.md").write_text(_note("same", "identical"))
    (stray / "MEMORY.md").write_text(
        "- [Role](user_role.md) - stray hook\n- [Same](same.md) - identical\n"
    )
    (shared / "MEMORY.md").write_text(
        "- [Role](user_role.md) - shared hook\n- [Same](same.md) - identical\n"
    )

    report = move_stray_claude_memories.move_stray_notes(stray, shared, _NOW)

    assert report is not None
    assert (shared / "user_role.md").read_text() == _note("user_role", "shared version")
    assert (shared / "user_role-from-root.md").read_text() == _note(
        "user_role", "stray version"
    )
    assert report.renamed == (("user_role.md", "user_role-from-root.md"),)
    assert report.already_present == ("same.md",)
    assert (shared / "MEMORY.md").read_text().splitlines() == [
        "- [Role](user_role.md) - shared hook",
        "- [Same](same.md) - identical",
        "- [Role](user_role-from-root.md) - stray hook",
    ]


def test_does_nothing_without_a_stray_folder_or_when_it_is_the_shared_folder(
    tmp_path: Path,
) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    assert (
        move_stray_claude_memories.move_stray_notes(tmp_path / "missing", shared, _NOW)
        is None
    )
    alias = tmp_path / "alias"
    alias.symlink_to(shared)
    assert move_stray_claude_memories.move_stray_notes(alias, shared, _NOW) is None
    assert shared.is_dir() and alias.is_symlink()


def test_a_second_run_finds_nothing_to_move(tmp_path: Path) -> None:
    stray, shared = _make_dirs(tmp_path)
    (stray / "note.md").write_text(_note("note", "a fact"))
    assert move_stray_claude_memories.move_stray_notes(stray, shared, _NOW) is not None
    assert move_stray_claude_memories.move_stray_notes(stray, shared, _NOW) is None


def test_main_reports_the_move(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stray, shared = _make_dirs(tmp_path)
    (stray / "note.md").write_text(_note("note", "a fact"))

    assert (
        move_stray_claude_memories.main(
            ["--stray-dir", str(stray), "--shared-dir", str(shared)]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "1 copied" in out and (shared / "note.md").exists()
