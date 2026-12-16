import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from usage import store
from usage.prices import SavedPriceTable

# Copied from real agents' files with every message, tool argument and tool result replaced by a placeholder.
FIXTURE_MNGR = Path(__file__).parent / "testdata" / "mngr"


@pytest.fixture
def mngr_root(tmp_path: Path) -> Path:
    """A writable copy of the fixture mngr folder: three live agents (a chat, a helper, the Caretaker) and a removed chat."""
    root = tmp_path / "mngr"
    shutil.copytree(FIXTURE_MNGR, root)
    return root


@pytest.fixture
def call_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "ai_calls"
    directory.mkdir()
    return directory


@pytest.fixture
def db_file(tmp_path: Path) -> Path:
    return tmp_path / "data" / "usage.db"


@pytest.fixture
def connection(db_file: Path) -> Iterator[sqlite3.Connection]:
    opened = store.connect_writer(db_file)
    yield opened
    opened.close()


# The chat app's saved price table, cut down to two models (LiteLLM's format, with one bare and one prefixed id).
FIXTURE_PRICES = {
    "claude-opus-5-5": {
        "input_cost_per_token": 4e-06,
        "output_cost_per_token": 2e-05,
        "cache_read_input_token_cost": 2e-07,
        "cache_creation_input_token_cost": 5e-06,
    },
    "gemini/gemini-4-hydrogen": {
        "input_cost_per_token": 1e-06,
        "output_cost_per_token": 4e-06,
    },
}


@pytest.fixture
def prices_file(tmp_path: Path) -> Path:
    path = tmp_path / "chat" / "model_prices.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "source_url": "https://example.test/prices.json",
                "fetched_at": 1797300000.0,
                "prices": FIXTURE_PRICES,
            }
        )
    )
    return path


@pytest.fixture
def prices(prices_file: Path) -> SavedPriceTable:
    return SavedPriceTable(path=prices_file)
