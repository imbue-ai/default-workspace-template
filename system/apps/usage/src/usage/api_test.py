import sqlite3
import time
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from usage import store
from usage.ingest import Ingestor
from usage.data_types import NO_ACCOUNTS
from usage.prices import SavedPriceTable
from usage.runner import UsageAppContext, create_app
from usage.workspace import StaticWorkspace


@pytest.fixture
def client(connection: sqlite3.Connection, db_file: Path, mngr_root: Path, call_dir: Path) -> FlaskClient:
    Ingestor(connection=connection, mngr_root=mngr_root, call_dir=call_dir).tick()
    workspace = StaticWorkspace(
        fixed_accounts=NO_ACCOUNTS,
        fixed_app_names=frozenset(),
        fixed_links={"chat": "http://localhost:8010", "routines": None},
        fixed_prices=SavedPriceTable(path=None),
    )
    return create_app(UsageAppContext(store_path=db_file, workspace=workspace)).test_client()


def test_the_page_carries_its_sections(client: FlaskClient) -> None:
    page = client.get("/").get_data(as_text=True)

    assert "Where it went" in page and "By account" in page and "Tokens per day" in page
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/other.js").status_code == 404


def test_the_summary_answers_every_section(client: FlaskClient) -> None:
    body = client.get("/api/summary?range=30d&tz=-300").get_json()

    assert body["range"] == "30d"
    assert {row["label"] for row in body["entities"]} == {"Chat", "Helper"}
    assert len(body["days"]) == 30
    assert body["health"]["rows"] == 58


def test_a_row_opens_its_detail_and_an_unknown_one_is_not_found(client: FlaskClient) -> None:
    found = client.get("/api/entity?key=chat:agent-7ab8e726b414449ab2421d144b1507fc&range=30d")
    missing = client.get("/api/entity?key=app:nothing&range=30d")

    assert found.status_code == 200 and found.get_json()["name"] == "Nightly check-up"
    assert missing.status_code == 404


def test_no_route_serves_what_an_agent_was_told_or_said(client: FlaskClient) -> None:
    helper = "agent-03be89f618de4736b96eba04852584b9"
    removed = "agent-4ffecd6e0ce44787b3521ebbc13c7971"

    assert client.get(f"/api/agents/{helper}/conversation").status_code == 404
    assert client.get(f"/api/agents/{removed}/conversation").status_code == 404
    paths = client.get("/api/schema").get_json()["paths"]
    assert not [path for path in paths if "conversation" in path]


def test_a_helpers_drawer_links_to_the_chat_that_started_it(client: FlaskClient) -> None:
    body = client.get("/api/entity?key=agent:agent-03be89f618de4736b96eba04852584b9&range=30d").get_json()

    assert body["open"] == {"type": "details", "label": "Details", "url": None}
    assert body["chat_url"] == "http://localhost:8010/?chat=agent-421c78df1691430b93bdb082c27ebe05"


def test_the_page_answers_while_the_ingest_holds_its_write_transaction(
    client: FlaskClient, connection: sqlite3.Connection
) -> None:
    # A long first ingest holds BEGIN IMMEDIATE for its whole file: a request must read beside it, not wait it out.
    connection.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    try:
        response = client.get("/api/summary?range=30d")
    finally:
        connection.execute("ROLLBACK")

    assert response.status_code == 200
    assert response.get_json()["health"]["rows"] == 58
    assert time.monotonic() - started < 5.0


def test_a_request_opens_the_store_read_only(connection: sqlite3.Connection, db_file: Path) -> None:
    reader = store.connect_reader(db_file)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader.execute("INSERT INTO health (key, value) VALUES ('x', 1)")
    finally:
        reader.close()
