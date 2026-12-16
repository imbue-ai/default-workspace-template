import sqlite3
from pathlib import Path

import pytest

from usage import store

# The store as the first version of the app wrote it (user_version 1), with the harness cost meter's tables.
_VERSION_1_EXTRA_TABLES = """
CREATE TABLE account_cost (
    agent_id TEXT NOT NULL, seq INTEGER NOT NULL, account_id TEXT NOT NULL, cost_usd REAL NOT NULL,
    updated_at REAL NOT NULL, PRIMARY KEY (agent_id, seq)
);
CREATE TABLE account_cost_step (
    agent_id TEXT NOT NULL, seq INTEGER NOT NULL, account_id TEXT NOT NULL, ts TEXT NOT NULL, delta_usd REAL NOT NULL
);
CREATE INDEX account_cost_step_ts ON account_cost_step (ts);
"""


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')"
        )
    }


def _user_version(connection: sqlite3.Connection) -> int:
    return connection.execute("PRAGMA user_version").fetchone()[0]


def test_a_version_1_store_is_migrated_without_losing_its_rows(db_file: Path) -> None:
    # Build a version 1 store: today's base tables, the old meter's tables, one stored reply.
    db_file.parent.mkdir(parents=True)
    old = sqlite3.connect(db_file)
    old.executescript(store._MIGRATIONS[0] + _VERSION_1_EXTRA_TABLES)
    old.execute("INSERT INTO account_cost VALUES ('a', 0, 'acct', 1.5, 0)")
    old.execute(
        "INSERT INTO usage (source, source_key, ts, output) VALUES ('agent', 'k-61873', '2026-12-14T00:00:00.000Z', 7)"
    )
    old.execute("PRAGMA user_version=1")
    old.commit()
    old.close()

    migrated = store.connect_writer(db_file)

    assert _user_version(migrated) == store.SCHEMA_VERSION
    assert not {"account_cost", "account_cost_step", "account_cost_step_ts"} & _tables(
        migrated
    )
    assert [
        tuple(row) for row in migrated.execute("SELECT source_key, output FROM usage")
    ] == [("k-61873", 7)]


def test_a_new_store_gets_every_migration_and_reopening_it_changes_nothing(
    db_file: Path,
) -> None:
    created = store.connect_writer(db_file)
    tables = _tables(created)
    created.close()

    reopened = store.connect_writer(db_file)

    assert _user_version(reopened) == store.SCHEMA_VERSION
    assert {
        "agents",
        "usage",
        "limit_reading",
        "sampler_run",
        "cursor",
        "health",
    } <= tables
    assert "account_cost" not in tables
    assert _tables(reopened) == tables


def test_a_store_from_a_newer_version_of_the_app_is_refused(db_file: Path) -> None:
    db_file.parent.mkdir(parents=True)
    newer = sqlite3.connect(db_file)
    newer.execute(f"PRAGMA user_version={store.SCHEMA_VERSION + 1}")
    newer.close()

    with pytest.raises(store.StoreFromNewerVersionError):
        store.connect_writer(db_file)
