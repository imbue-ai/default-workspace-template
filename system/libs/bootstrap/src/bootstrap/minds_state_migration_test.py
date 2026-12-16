"""Unit tests for the legacy (root-homed) account store migration."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from bootstrap.minds_state_migration import (
    ACCOUNTS_ROOT_ENV_VAR,
    MIGRATED_LEGACY_DIRNAME,
    REPLACED_STATE_DIRNAME,
    STAGING_DIRNAME,
    migrate_legacy_minds_state,
)


def _make_legacy_store(legacy_home: Path) -> str:
    """Lay down the store shape observed on a real root-homed Lima workspace; return the account id."""
    account_id = uuid4().hex
    state_dir = legacy_home / ".minds"
    account_dir = state_dir / "accounts" / account_id
    project_dir = account_dir / "projects" / "-home-user-workspace"
    project_dir.mkdir(parents=True)
    (project_dir / f"{uuid4().hex}.jsonl").write_text('{"type": "user"}\n')
    (account_dir / ".credentials.json").write_text('{"claudeAiOauth": {}}')
    (account_dir / "settings.json").write_text("{}")
    (state_dir / "accounts" / "index.json").write_text(
        json.dumps({"accounts": [{"id": account_id}]})
    )
    (state_dir / "first_chat_started").write_text("")
    return account_id


def _homes(tmp_path: Path) -> tuple[Path, Path]:
    legacy_home = tmp_path / "root"
    current_home = tmp_path / "home" / "user"
    legacy_home.mkdir()
    current_home.mkdir(parents=True)
    return legacy_home, current_home


def test_moves_the_store_and_leaves_a_symlink_at_the_legacy_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    account_id = _make_legacy_store(legacy_home)

    assert migrate_legacy_minds_state(legacy_home, current_home) is True

    current_account_dir = current_home / ".minds" / "accounts" / account_id
    assert not current_account_dir.is_symlink()
    assert (
        current_account_dir / ".credentials.json"
    ).read_text() == '{"claudeAiOauth": {}}'
    assert len(list((current_account_dir / "projects").glob("*/*.jsonl"))) == 1
    assert (current_home / ".minds" / "first_chat_started").is_file()
    assert (
        json.loads((current_home / ".minds" / "accounts" / "index.json").read_text())[
            "accounts"
        ][0]["id"]
        == account_id
    )
    # A path a chat recorded under the legacy home still names the same account folder.
    legacy_state_dir = legacy_home / ".minds"
    assert legacy_state_dir.is_symlink()
    assert os.path.samefile(
        legacy_state_dir / "accounts" / account_id, current_account_dir
    )
    assert sorted(entry.name for entry in legacy_home.iterdir()) == [".minds"]
    assert not (current_home / STAGING_DIRNAME).exists()


def test_second_run_is_a_noop_after_a_successful_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    _make_legacy_store(legacy_home)

    assert migrate_legacy_minds_state(legacy_home, current_home) is True
    assert migrate_legacy_minds_state(legacy_home, current_home) is False


def test_an_account_less_store_at_the_current_home_is_kept_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    account_id = _make_legacy_store(legacy_home)
    (current_home / ".minds" / "accounts").mkdir(parents=True)
    (current_home / ".minds" / "accounts" / "index.lock").write_text("")

    assert migrate_legacy_minds_state(legacy_home, current_home) is True

    assert (current_home / ".minds" / "accounts" / account_id).is_dir()
    assert (current_home / REPLACED_STATE_DIRNAME / "accounts" / "index.lock").is_file()


def test_a_current_store_that_holds_accounts_is_never_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    legacy_account_id = _make_legacy_store(legacy_home)
    current_account_dir = current_home / ".minds" / "accounts" / uuid4().hex
    current_account_dir.mkdir(parents=True)

    assert migrate_legacy_minds_state(legacy_home, current_home) is False

    assert current_account_dir.is_dir()
    assert not (legacy_home / ".minds").is_symlink()
    assert (legacy_home / ".minds" / "accounts" / legacy_account_id).is_dir()


def test_a_leftover_staging_copy_does_not_block_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    account_id = _make_legacy_store(legacy_home)
    (current_home / STAGING_DIRNAME / "accounts" / "half-copied").mkdir(parents=True)

    assert migrate_legacy_minds_state(legacy_home, current_home) is True

    assert sorted(
        entry.name for entry in (current_home / ".minds" / "accounts").iterdir()
    ) == sorted([account_id, "index.json"])


@pytest.mark.parametrize("is_symlink_made", [False, True])
def test_a_run_that_died_after_moving_the_legacy_store_aside_is_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_symlink_made: bool
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    account_id = _make_legacy_store(legacy_home)
    assert migrate_legacy_minds_state(legacy_home, current_home) is True
    # Recreate the state the run leaves between moving the legacy store aside and deleting it.
    legacy_state_dir = legacy_home / ".minds"
    legacy_state_dir.unlink()
    shutil.copytree(current_home / ".minds", legacy_home / MIGRATED_LEGACY_DIRNAME)
    if is_symlink_made:
        legacy_state_dir.symlink_to(current_home / ".minds", target_is_directory=True)

    assert migrate_legacy_minds_state(legacy_home, current_home) is False

    assert legacy_state_dir.is_symlink()
    assert os.path.samefile(
        legacy_state_dir / "accounts" / account_id,
        current_home / ".minds" / "accounts" / account_id,
    )
    assert sorted(entry.name for entry in legacy_home.iterdir()) == [".minds"]


@pytest.mark.parametrize("is_legacy_store_present", [False, True])
def test_nothing_moves_without_a_legacy_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_legacy_store_present: bool
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, current_home = _homes(tmp_path)
    if is_legacy_store_present:
        (legacy_home / ".minds" / "accounts").mkdir(parents=True)
        (legacy_home / ".minds" / "accounts" / "index.json").write_text("{}")

    assert migrate_legacy_minds_state(legacy_home, current_home) is False

    assert not (current_home / ".minds").exists()


def test_nothing_moves_when_the_home_is_the_legacy_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ACCOUNTS_ROOT_ENV_VAR, raising=False)
    legacy_home, _ = _homes(tmp_path)
    _make_legacy_store(legacy_home)

    assert migrate_legacy_minds_state(legacy_home, legacy_home) is False

    assert not (legacy_home / ".minds").is_symlink()


def test_a_blank_accounts_root_override_still_migrates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ACCOUNTS_ROOT_ENV_VAR, "  ")
    legacy_home, current_home = _homes(tmp_path)
    _make_legacy_store(legacy_home)

    assert migrate_legacy_minds_state(legacy_home, current_home) is True


def test_nothing_moves_when_the_store_is_not_home_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ACCOUNTS_ROOT_ENV_VAR, str(tmp_path / "elsewhere"))
    legacy_home, current_home = _homes(tmp_path)
    _make_legacy_store(legacy_home)

    assert migrate_legacy_minds_state(legacy_home, current_home) is False

    assert not (current_home / ".minds").exists()
