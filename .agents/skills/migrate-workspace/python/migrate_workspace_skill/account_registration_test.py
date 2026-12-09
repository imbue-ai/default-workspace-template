"""Tests for registering the account folders a migration brought over."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from imbue.chat import accounts
from imbue.chat.create_defaults import (
    LOCAL_SETTINGS_FILENAME,
    PROJECT_CONFIG_DIR_ENV_VAR,
)

from migrate_workspace_skill import account_registration


def test_register_migrated_accounts_indexes_the_brought_folders_so_the_chat_app_keeps_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat app's start removes an account folder with no row, chat history and all."""
    # Every index write also rewrites the workspace's create defaults, which would otherwise land in the
    # checkout the tests run from.
    project_config_dir = tmp_path / "mngr-project-config"
    monkeypatch.setenv(PROJECT_CONFIG_DIR_ENV_VAR, str(project_config_dir))
    own_id, _ = accounts.mint_account_dir(tmp_path)
    accounts.commit_account(own_id, "anthropic", "Anthropic", tmp_path)
    brought_id = "7d2cec44336e4fcd88b8865bfdff5a68"
    brought = accounts.account_dir(brought_id, tmp_path)
    (brought / "projects").mkdir(parents=True)
    (brought / "projects" / "6f8c51e1.jsonl").write_text("{}\n")
    (brought / "settings.json").write_text("{}")
    source_index = {
        "version": 2,
        "accounts": [
            {
                "id": brought_id,
                "lane": "anthropic",
                "seq": 1,
                "display": "Anthropic",
                "name": "",
            },
            {
                "id": "e4b436d5926445bba3099c1662d6b5e4",
                "lane": "codex",
                "seq": 1,
                "display": "OpenAI",
                "name": "",
            },
            {
                "id": own_id,
                "lane": "anthropic",
                "seq": 1,
                "display": "Anthropic",
                "name": "",
            },
        ],
        "mru": brought_id,
        "default_account": brought_id,
    }

    source_index_path = tmp_path / "source-accounts-index.json"
    source_index_path.write_text(json.dumps(source_index))

    registration = account_registration.register_migrated_accounts(
        source_index_path, tmp_path
    )
    removed, dropped = accounts.reconcile(tmp_path)

    assert registration == account_registration.AccountRegistration(
        registered=(brought_id,),
        already_indexed=(own_id,),
        missing_folder=("e4b436d5926445bba3099c1662d6b5e4",),
        source_default=brought_id,
    )
    assert (removed, dropped) == ((), ())
    assert (brought / "projects" / "6f8c51e1.jsonl").is_file()
    assert accounts.read_index(tmp_path).default_account != brought_id
    assert (project_config_dir / LOCAL_SETTINGS_FILENAME).is_file()
    assert json.loads((brought / "settings.json").read_text())["cleanupPeriodDays"] > 30
