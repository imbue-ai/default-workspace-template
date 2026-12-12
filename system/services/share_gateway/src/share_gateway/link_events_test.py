import json
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from share_gateway.link_events import EVENT_RETENTION
from share_gateway.link_events import LINK_ADMITTED
from share_gateway.link_events import LINK_ENABLED
from share_gateway.link_events import admission_event_paths
from share_gateway.link_events import parse_event_timestamp
from share_gateway.link_events import read_link_admissions
from share_gateway.link_events import write_link_event


def test_parse_event_timestamp_reads_the_envelope_and_rejects_anything_else() -> None:
    assert parse_event_timestamp("2026-12-11T23:59:00.123456789Z") == datetime(
        2026, 12, 11, 23, 59, 0, 123456, tzinfo=timezone.utc
    )
    assert parse_event_timestamp("2026-12-11T23:59:00Z") == datetime(2026, 12, 11, 23, 59, tzinfo=timezone.utc)
    assert parse_event_timestamp("2026-12-11T23:59:00") is None
    assert parse_event_timestamp("yesterday") is None


def test_admissions_are_read_from_every_agent_once_and_other_lines_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = tmp_path / "agents" / "agent-services" / "events" / "link_sharing"
    write_link_event(services, LINK_ADMITTED, {"app": "notes", "user_id": "user-1", "email": "a@example.com"})
    write_link_event(services, LINK_ENABLED, {"app": "notes", "by": "user:owner"})
    stream = services / "events.jsonl"
    with stream.open("a") as handle:
        handle.write("not json\n")
        handle.write(json.dumps({"type": LINK_ADMITTED, "app": "notes", "timestamp": "bad", "user_id": "u"}) + "\n")
    environ = {"MNGR_HOST_DIR": str(tmp_path), "MNGR_AGENT_STATE_DIR": str(tmp_path / "agents" / "agent-services")}

    paths = admission_event_paths(environ)
    assert paths == [stream.resolve()]
    [admission] = read_link_admissions([*paths, stream])
    assert (admission.app, admission.user_id, admission.email) == ("notes", "user-1", "a@example.com")
    assert admission_event_paths({}) == []


def test_event_history_and_monitoring_keep_only_the_retention_window(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    events_dir = tmp_path / "events"
    events_dir.mkdir()
    stream = events_dir / "events.jsonl"

    def event_line(event_id: str, at: datetime) -> str:
        return json.dumps(
            {
                "timestamp": at.isoformat().replace("+00:00", "Z"),
                "type": LINK_ADMITTED,
                "event_id": event_id,
                "source": "link_sharing",
                "app": "notes",
                "user_id": event_id,
                "email": f"{event_id}@example.com",
            }
        )

    expired = now - EVENT_RETENTION - timedelta(days=1)
    recent = now - EVENT_RETENTION + timedelta(days=1)
    stream.write_text(event_line("expired", expired) + "\n" + event_line("recent", recent) + "\n")

    admissions = read_link_admissions([stream], now=now)
    assert [admission.user_id for admission in admissions] == ["recent"]

    write_link_event(events_dir, LINK_ENABLED, {"app": "notes", "by": "user:owner"})
    retained = stream.read_text()
    assert '"event_id": "expired"' not in retained
    assert '"event_id": "recent"' in retained


def test_an_unset_state_dir_records_nothing_and_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    write_link_event(None, LINK_ADMITTED, {"app": "notes"})
    assert "not recording link-sharing event link_admitted" in capsys.readouterr().err
