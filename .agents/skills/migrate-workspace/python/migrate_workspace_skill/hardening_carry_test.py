from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from app_manifest.hardening import (
    HardenOperation,
    compute_hardening_status,
    mark_hardened,
    read_marker,
)
from app_manifest.scope import parse_creation_spec
from app_manifest.testing import (
    commit_everything,
    init_git_repository,
    merge_branch,
    run_git,
    write_app_manifest,
    write_app_record,
    write_repo_file,
)

from migrate_workspace_skill import migrate_workspace
from migrate_workspace_skill.testing import put_a_local_ssh_on_path

_EARLIER = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _start_workspace(repo_root: Path) -> None:
    init_git_repository(repo_root)
    write_repo_file(repo_root, ".gitignore", "data/\n")
    write_repo_file(repo_root, ".agents/skills/assist/SKILL.md", "# assist\n")
    commit_everything(repo_root, "Initial workspace commit")


def _write_app(repo_root: Path, name: str, is_recorded: bool) -> None:
    write_app_manifest(
        repo_root,
        name,
        f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n',
        is_icon_written=True,
    )
    write_repo_file(repo_root, f"system/apps/{name}/server.py", "PORT = 1\n")
    if is_recorded:
        write_app_record(repo_root, name, name, {})


def _mark(repo_root: Path, creation: str) -> None:
    mark_hardened(
        repo_root,
        [parse_creation_spec(creation)],
        "HEAD",
        HardenOperation.CRYSTALLIZE,
        _EARLIER,
    )


def _build_source(repo_root: Path) -> None:
    """The old workspace: news hardened with a marker; weather built before records existed and hardened by a pass
    from before markers; notes hardened and then changed; inbox, feed and photos hardened and then changed in unsaved
    work (a file edited, deleted and added); draft never hardened; archive hardened, and left behind."""
    _start_workspace(repo_root)
    for name in ("news", "notes", "inbox", "feed", "photos", "archive"):
        _write_app(repo_root, name, is_recorded=True)
        commit_everything(repo_root, f"Build {name}")
        _mark(repo_root, f"app:{name}")
    _write_app(repo_root, "weather", is_recorded=False)
    commit_everything(repo_root, "Build weather")
    merge_branch(
        repo_root,
        "mngr/crystallize-weather",
        {"system/apps/weather/server_test.py": "def test_port() -> None:\n    pass\n"},
        "Merge crystallize-weather: tested",
    )
    write_repo_file(repo_root, "system/apps/notes/server.py", "PORT = 2\n")
    commit_everything(repo_root, "Sort notes by date")
    _write_app(repo_root, "draft", is_recorded=True)
    commit_everything(repo_root, "Build draft")
    write_repo_file(repo_root, "system/apps/inbox/server.py", "PORT = 3\n")
    (repo_root / "system/apps/feed/server.py").unlink()
    write_repo_file(repo_root, "system/apps/photos/albums.py", "ALBUMS = ()\n")


def _build_migrated_workspace(repo_root: Path) -> str:
    """This workspace once the migration landed: every app of the old one but archive, each converted to a record."""
    _start_workspace(repo_root)
    for name in ("news", "notes", "inbox", "feed", "photos", "weather", "draft"):
        _write_app(repo_root, name, is_recorded=True)
    return commit_everything(repo_root, "Merge mngr/migrate-workspace")


def _carry_hardening(tmp_path: Path, source: Path, checkout: Path) -> int:
    return migrate_workspace.main(
        [
            "carry-hardening",
            "--ssh-host",
            "source-host",
            "--ssh-port",
            "22",
            "--ssh-user",
            "root",
            "--ssh-key",
            str(tmp_path / "key"),
            "--repo-root",
            str(source),
            "--local-repo-root",
            str(checkout),
            "--scratch-dir",
            str(tmp_path / "scratch"),
        ]
    )


def test_what_the_old_workspace_had_hardened_and_kept_unchanged_comes_over_hardened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    source = tmp_path / "source" / "workspace"
    _build_source(source)
    source_status_before = run_git(source, ("status", "--porcelain"))
    checkout = tmp_path / "workspace"
    landed = _build_migrated_workspace(checkout)
    (tmp_path / "scratch").mkdir()

    assert _carry_hardening(tmp_path, source, checkout) == 0

    result = json.loads(capfd.readouterr().out)
    assert result["commit"] == landed
    assert result["marked"] == ["app:news", "app:weather"]
    assert result["owed_on_source"] == [
        "app:draft",
        "app:feed",
        "app:inbox",
        "app:notes",
        "app:photos",
    ]
    assert result["not_here"] == ["app:archive"]
    # The Caretaker's own reading of this workspace now owes a pass only for what the old one did not harden.
    status = compute_hardening_status(checkout)
    assert status.hardened == ("app:news", "app:weather")
    owed = sorted(
        creation.creation
        for harden_pass in status.passes
        for creation in harden_pass.creations
    )
    assert owed == ["app:draft", "app:feed", "app:inbox", "app:notes", "app:photos"]
    marker = read_marker(checkout, parse_creation_spec("app:weather"))
    assert marker is not None
    assert marker.commit == landed
    assert marker.operation is HardenOperation.MIGRATE
    # The scratch clone is gone, and the old workspace was only read.
    assert list((tmp_path / "scratch").iterdir()) == []
    assert run_git(source, ("status", "--porcelain")) == source_status_before
    assert read_marker(source, parse_creation_spec("app:weather")) is None


def test_a_source_whose_hardening_cannot_be_read_marks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    put_a_local_ssh_on_path(tmp_path, monkeypatch)
    source = tmp_path / "source" / "workspace"
    init_git_repository(source)
    _write_app(source, "news", is_recorded=True)
    commit_everything(source, "A repository the workspace bootstrap did not make")
    _mark(source, "app:news")
    checkout = tmp_path / "workspace"
    _build_migrated_workspace(checkout)
    (tmp_path / "scratch").mkdir()

    assert _carry_hardening(tmp_path, source, checkout) == 0

    result = json.loads(capfd.readouterr().out)
    assert result["marked"] == []
    assert "Initial workspace commit" in result["unreadable"]
    assert compute_hardening_status(checkout).hardened == ()
