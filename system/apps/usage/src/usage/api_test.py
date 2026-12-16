import json
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from usage import store
from usage.data_types import NO_ACCOUNTS
from usage.ingest import Ingestor, IngestStatus
from usage.prices import SavedPriceTable
from usage.runner import UsageAppContext, create_app
from usage.workspace import StaticWorkspace


@pytest.fixture
def client(
    connection: sqlite3.Connection, db_file: Path, mngr_root: Path, call_dir: Path
) -> FlaskClient:
    Ingestor(connection=connection, mngr_root=mngr_root, call_dir=call_dir).tick()
    workspace = StaticWorkspace(
        fixed_accounts=NO_ACCOUNTS,
        fixed_app_names=frozenset(),
        fixed_links={"chat": "http://localhost:8010", "routines": None},
        fixed_prices=SavedPriceTable(path=None),
    )
    return create_app(
        UsageAppContext(
            store_path=db_file, workspace=workspace, ingest_status=IngestStatus()
        )
    ).test_client()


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


def test_a_row_opens_its_detail_and_an_unknown_one_is_not_found(
    client: FlaskClient,
) -> None:
    found = client.get(
        "/api/entity?key=chat:agent-7ab8e726b414449ab2421d144b1507fc&range=30d"
    )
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


def test_a_helpers_drawer_links_to_the_chat_that_started_it(
    client: FlaskClient,
) -> None:
    body = client.get(
        "/api/entity?key=agent:agent-03be89f618de4736b96eba04852584b9&range=30d"
    ).get_json()

    assert body["open"] == {"type": "details", "label": "Details", "url": None}
    assert (
        body["chat_url"]
        == "http://localhost:8010/?chat=agent-421c78df1691430b93bdb082c27ebe05"
    )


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


def test_a_request_opens_the_store_read_only(
    connection: sqlite3.Connection, db_file: Path
) -> None:
    reader = store.connect_reader(db_file)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader.execute("INSERT INTO health (key, value) VALUES ('x', 1)")
    finally:
        reader.close()


def _client_over(
    store_path: Path,
    status: IngestStatus,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FlaskClient:
    workspace = StaticWorkspace(
        fixed_accounts=NO_ACCOUNTS,
        fixed_app_names=frozenset(),
        fixed_links={},
        fixed_prices=SavedPriceTable(path=None),
    )
    return create_app(
        UsageAppContext(
            store_path=store_path,
            workspace=workspace,
            ingest_status=status,
            clock=clock,
        )
    ).test_client()


def test_while_the_ingest_is_stopped_the_page_and_the_probe_say_why(
    connection: sqlite3.Connection, db_file: Path
) -> None:
    status = IngestStatus()
    status.record_failure(
        "StoreFromNewerVersionError: the store is at schema version 99"
    )
    client = _client_over(db_file, status)

    probe = client.get("/health")
    page = client.get("/api/summary")

    assert probe.status_code == 200
    assert (
        probe.get_json()["ingest_stopped"]
        == "StoreFromNewerVersionError: the store is at schema version 99"
    )
    assert page.status_code == 200
    assert (
        page.get_json()["health"]["ingest_stopped"]
        == probe.get_json()["ingest_stopped"]
    )


def test_a_store_that_cannot_be_read_is_answered_with_why_and_not_a_crash(
    tmp_path: Path,
) -> None:
    status = IngestStatus()
    status.record_failure("OSError: disk full 51830")
    client = _client_over(tmp_path / "missing" / "usage.db", status)

    summary = client.get("/api/summary")
    detail = client.get("/api/entity?key=chat:x")

    assert (summary.status_code, detail.status_code) == (503, 503)
    assert summary.get_json()["detail"] == "Ingest stopped: OSError: disk full 51830"


_GUEST = json.dumps(
    {"owner": False, "user_id": "user-guest-77314", "email": "guest@example.test"}
)


def test_a_share_guest_gets_no_raw_records_and_no_local_paths(
    client: FlaskClient, mngr_root: Path, call_dir: Path
) -> None:
    key = "chat:agent-7ab8e726b414449ab2421d144b1507fc"

    owner = client.get(f"/api/entity?key={key}&range=30d")
    guest = client.get(
        f"/api/entity?key={key}&range=30d", headers={"X-Imbue-Identity": _GUEST}
    )
    garbled = client.get(
        f"/api/entity?key={key}&range=30d", headers={"X-Imbue-Identity": "{not json"}
    )

    assert owner.status_code == 200 and owner.get_json()["raw"]
    assert str(mngr_root) in owner.get_data(as_text=True)
    for answer in (guest, garbled):
        assert answer.status_code == 200
        assert answer.get_json()["raw"] == []
        assert str(mngr_root) not in answer.get_data(as_text=True)
        assert answer.get_json()["name"] == owner.get_json()["name"]


def test_a_share_guest_sees_a_scripts_calls_by_its_name_not_its_path(
    connection: sqlite3.Connection, db_file: Path, mngr_root: Path, call_dir: Path
) -> None:
    script = "script:/home/user/workspace/data/scripts/sum_receipts_66402.py"
    (call_dir / "2026-12-14.jsonl").write_text(
        json.dumps(
            {
                "call_id": "c-66402",
                "started_at": "2026-12-14T21:00:00.000Z",
                "caller": script,
            }
        )
        + "\n"
    )
    Ingestor(connection=connection, mngr_root=mngr_root, call_dir=call_dir).tick()
    client = _client_over(db_file, IngestStatus())
    [row] = [
        r
        for r in client.get("/api/summary?range=30d").get_json()["entities"]
        if r["label"] == "Script"
    ]

    guest = client.get(
        f"/api/entity?key={row['key']}&range=30d", headers={"X-Imbue-Identity": _GUEST}
    ).get_json()

    assert [call["caller"] for call in guest["calls"]] == [
        "script:sum_receipts_66402.py"
    ]
    assert "/home/user" not in json.dumps(guest)


def test_days_are_split_at_the_browsers_own_midnight_across_a_daylight_saving_change(
    connection: sqlite3.Connection, db_file: Path, mngr_root: Path, call_dir: Path
) -> None:
    # 00:30 on 31 October in New York is 04:30 UTC (summer time, UTC-4); the page asks on 2 November, in winter time
    # (UTC-5), when a fixed offset would put that call at 23:30 on the 30th.
    (call_dir / "2026-10-31.jsonl").write_text(
        json.dumps(
            {
                "call_id": "c-dst-30518",
                "started_at": "2026-10-31T04:30:00.000Z",
                "caller": "dst-check",
                "usage": {
                    "input_uncached": 1000,
                    "cache_read": 0,
                    "cache_write": 0,
                    "output": 0,
                },
            }
        )
        + "\n"
    )
    Ingestor(connection=connection, mngr_root=mngr_root, call_dir=call_dir).tick()
    now = datetime(2026, 11, 2, 15, 0, tzinfo=UTC)
    client = _client_over(db_file, IngestStatus(), clock=lambda: now)

    body = client.get(
        "/api/summary?range=30d&tz=-300&tz_name=America/New_York"
    ).get_json()

    tokens_by_day = {day["date"]: day["apps"] for day in body["days"]}
    assert (tokens_by_day["2026-10-30"], tokens_by_day["2026-10-31"]) == (0, 1000)
