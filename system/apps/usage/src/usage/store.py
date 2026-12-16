"""The Usage store: one SQLite file in WAL mode, written only by the ingest thread; page requests read it read-only.

Tables (all token columns nullable: NULL means "not reported", never zero):

- ``agents``: one row per mngr agent, live or removed, with the labels that classify it.
- ``usage``: one row per counted model response (``source='agent'``) or call from code (``source='call'``),
  unique on ``(source, source_key)`` so re-reading a file inserts nothing twice.
- ``limit_reading``: one row per plan-limit value an account was seen at, stored only when it changed.
- ``sampler_run``: when the limit sampler was running, so a gap in the history is drawn as a gap.
- ``cursor``: per source file, the inode and byte offset read up to.
- ``health``: counters the page shows (skipped lines, the last tick's duration).

The store's ``user_version`` is the number of migrations applied to it; the ingest's connection applies the rest, in
order, when it opens the store.
"""

import sqlite3
from pathlib import Path
from typing import Final

_BASE_TABLES: Final = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT,
    display_name TEXT,
    kind TEXT NOT NULL,
    chat_id TEXT,
    routine TEXT,
    lead_agent TEXT,
    account_id TEXT,
    harness TEXT,
    created_at TEXT,
    removed_at TEXT,
    source_path TEXT,
    labels_json TEXT,
    labels_mtime REAL
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('agent', 'call')),
    source_key TEXT NOT NULL,
    agent_id TEXT,
    call_id TEXT,
    caller TEXT,
    account_id TEXT,
    billing TEXT,
    model TEXT,
    ts TEXT NOT NULL,
    ts_estimated INTEGER NOT NULL DEFAULT 0,
    sidechain INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    input_uncached INTEGER,
    cache_read INTEGER,
    cache_write INTEGER,
    output INTEGER,
    cost_usd REAL,
    raw_ref TEXT,
    raw_json TEXT,
    UNIQUE (source, source_key)
);
CREATE INDEX IF NOT EXISTS usage_ts ON usage (ts);
CREATE INDEX IF NOT EXISTS usage_agent ON usage (agent_id);
CREATE INDEX IF NOT EXISTS usage_caller ON usage (caller);
CREATE TABLE IF NOT EXISTS limit_reading (
    account_id TEXT NOT NULL,
    key TEXT NOT NULL,
    used_pct REAL NOT NULL,
    resets_at REAL,
    observed_at REAL NOT NULL,
    agent_id TEXT,
    PRIMARY KEY (account_id, key, observed_at)
);
CREATE TABLE IF NOT EXISTS sampler_run (
    id INTEGER PRIMARY KEY,
    started_at REAL NOT NULL,
    last_seen_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cursor (
    path TEXT PRIMARY KEY,
    inode INTEGER NOT NULL,
    byte_offset INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS health (
    key TEXT PRIMARY KEY,
    value REAL NOT NULL
);
"""
# Each migration takes a store from the version before it to its own (its index plus one). A new store runs them all.
_MIGRATIONS: Final[tuple[str, ...]] = (
    # 1: the tables.
    _BASE_TABLES,
    # 2: drop the harness cost meter's tables, which per-reply pricing replaced.
    "DROP INDEX IF EXISTS account_cost_step_ts; DROP TABLE IF EXISTS account_cost_step; DROP TABLE IF EXISTS account_cost;",
    # 3: an account's rows by time, which the limit cards read on every poll.
    "CREATE INDEX IF NOT EXISTS usage_account_ts ON usage (account_id, ts);",
)
SCHEMA_VERSION: Final = len(_MIGRATIONS)


class UsageStoreError(Exception):
    """The store cannot be used."""


class StoreFromNewerVersionError(UsageStoreError, ValueError):
    """The store was migrated by a newer version of the app than this one."""

    def __init__(self, path: Path, version: int) -> None:
        super().__init__(
            f"the store at {path} is at schema version {version}; this app knows up to {SCHEMA_VERSION}"
        )


def connect_writer(path: Path) -> sqlite3.Connection:
    """Open (and create when missing) the store at ``path`` for the ingest, in WAL mode, rows readable by column name.

    This is the only connection that writes, and the only one that creates or migrates the schema.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        path, timeout=10.0, check_same_thread=False, isolation_level=None
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA busy_timeout=10000")
    _migrate(connection, path)
    return connection


def _migrate(connection: sqlite3.Connection, path: Path) -> None:
    """Apply the migrations the store has not had yet, each in its own transaction with its version.

    Raises StoreFromNewerVersionError for a store a newer version of the app has migrated.
    """
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise StoreFromNewerVersionError(path, version)
    for target in range(version + 1, SCHEMA_VERSION + 1):
        connection.executescript(
            f"BEGIN IMMEDIATE; {_MIGRATIONS[target - 1]} PRAGMA user_version={target}; COMMIT;"
        )


def connect_reader(path: Path) -> sqlite3.Connection:
    """Open the store at ``path`` read-only, for one page request; rows readable by column name.

    It takes no write lock, so a request never waits on the ingest's transaction (WAL lets readers run beside it).
    The ingest's connection creates the store before the page is served.
    """
    connection = sqlite3.connect(
        f"file:{path}?mode=ro", uri=True, timeout=10.0, check_same_thread=False
    )
    connection.row_factory = sqlite3.Row
    return connection


def add_to_health(connection: sqlite3.Connection, key: str, amount: float) -> None:
    connection.execute(
        "INSERT INTO health (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = value + excluded.value",
        (key, amount),
    )


def set_health(connection: sqlite3.Connection, key: str, value: float) -> None:
    connection.execute(
        "INSERT INTO health (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def read_health(connection: sqlite3.Connection) -> dict[str, float]:
    return {
        row["key"]: row["value"]
        for row in connection.execute("SELECT key, value FROM health")
    }
