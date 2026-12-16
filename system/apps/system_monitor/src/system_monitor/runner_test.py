"""Tests for the routes: the page on each of its views and its bundle, the theme files, the stats, history and disk
endpoints, the shell modules, health, and the API document."""

import threading
from pathlib import Path
from typing import Any

import pytest
from app_manifest.testing import assert_document_policy_admits_page, write_app_record
from flask.testing import FlaskClient
from imbue.app_sdk.app_testing import (
    CROSS_SITE_FETCH_HEADERS,
    assert_api_schema_describes_app,
    assert_request_guard_refuses_unknown_provenance,
)
from oom_priority.owners import AGENTS_ROUTE
from oom_priority.testing import chat_app_agent, fake_owner_routes

from system_monitor import disk, runner, stats


@pytest.fixture
def client() -> FlaskClient:
    return runner.app.test_client()


@pytest.mark.parametrize("path", ["/", "/cpu", "/memory", "/disk", "/apps"])
def test_every_view_says_the_page_is_not_built_until_the_bundle_exists_and_then_serves_it(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    monkeypatch.setattr(runner, "STATIC_DIR", tmp_path / "static")

    unbuilt = client.get(path)
    assert unbuilt.status_code == 200
    assert "has not been built" in unbuilt.get_data(as_text=True)
    assert_document_policy_admits_page(unbuilt)

    (tmp_path / "static" / "assets").mkdir(parents=True)
    # The build puts the theme boot inline in the head (workspace_ui's themeBoot), so the policy must admit it.
    built_page = "<!doctype html><title>System Monitor</title><script>wearRememberedTheme()</script>"
    (tmp_path / "static" / "index.html").write_text(built_page)
    built = client.get(path)
    assert built.get_data(as_text=True) == built_page
    assert built.headers["Cache-Control"] == "no-store"
    assert_document_policy_admits_page(built)


def test_the_bundle_is_served_with_hashed_files_cached_for_good(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(runner, "STATIC_DIR", tmp_path)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-BaHKTKM-.js").write_text("console.log(1)")
    (tmp_path / "assets" / "font.woff2").write_text("font")

    hashed = client.get("/assets/index-BaHKTKM-.js")
    unhashed = client.get("/assets/font.woff2")

    assert hashed.data == b"console.log(1)"
    assert "max-age=31536000" in hashed.headers["Cache-Control"]
    assert (unhashed.data, unhashed.headers["Cache-Control"]) == (b"font", "no-cache")
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/assets/../index.html").status_code == 404


def test_the_workspace_color_and_the_theme_bundles_are_served_from_this_origin(
    client: FlaskClient,
) -> None:
    color = client.get("/_static/workspace_color.css")

    assert color.status_code == 200
    assert color.mimetype == "text/css"
    assert client.get("/_static/themes/no-such-theme/theme.css").status_code == 404


def test_the_stats_endpoint_answers_the_snapshot_uncached(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot: dict[str, Any] = {
        "cpu": {"usage": 0.37, "cores": 4, "processes": 150, "sampled_at": 1000.0},
        "memory": {"total": 1, "available": 0, "used": 1},
        "disk": {"total": 8, "used": 3, "free": 5},
        "usage": [
            {
                "id": "chats",
                "label": "Chats",
                "hint": "",
                "bytes": 1,
                "cpu": 0.24,
                "items": [{"name": "Inbox", "bytes": 1, "cpu": 0.24, "stop": None}],
            },
            {
                "id": "scratch",
                "label": "Temporary files",
                "hint": "",
                "bytes": 0,
                "cpu": None,
                "items": [],
                "limit": 2,
            },
        ],
        "usage_mode": "exact",
        "stops": [
            {
                "at": "2026-10-17T00:00:00+00:00",
                "what": "a chat's agent",
                "command": None,
            }
        ],
        "events": [
            {
                "at": "2026-10-17T00:00:00+00:00",
                "kind": "stop",
                "what": "Stopped a chat's agent to free memory",
                "duration_seconds": None,
                "top": [],
            },
            {
                "at": "2026-10-16T00:00:00+00:00",
                "kind": "busy",
                "what": "CPU above 90% for 8 minutes (mostly a chat)",
                "duration_seconds": 504,
                "top": [{"name": "a chat", "share": 0.7}],
            },
        ],
        "history": [{"t": 2000, "cpu": 0.3, "memory": 0.75}],
    }
    monkeypatch.setattr(runner, "SNAPSHOT", stats.SharedSnapshot(lambda: snapshot))

    response = client.get("/api/stats")

    # Every row carries limit on the wire; only the scratch row has one.
    chats_row, scratch_row = snapshot["usage"]
    assert response.get_json() == {
        **snapshot,
        "usage": [{**chats_row, "limit": None}, scratch_row],
    }
    assert response.headers["Cache-Control"] == "no-store"


def test_the_history_endpoint_answers_a_span_and_refuses_another(
    client: FlaskClient,
) -> None:
    response = client.get("/api/history?span=24h")

    assert response.status_code == 200
    body = response.get_json()
    assert (body["span"], body["step_seconds"]) == ("24h", 300)
    assert isinstance(body["samples"], list)
    assert client.get("/api/history?span=3d").status_code == 400


def test_the_disk_endpoint_answers_the_figures_the_backups_and_an_idle_walk(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(stats, "WORKSPACE_DIR", tmp_path)
    # No state dir means no backup events to read, so the backups are not configured.
    monkeypatch.delenv("MNGR_AGENT_STATE_DIR", raising=False)

    response = client.get("/api/disk")

    assert response.status_code == 200
    body = response.get_json()
    assert set(body["disk"]) == {"total", "used", "free"}
    assert body["disk"]["total"] > 0
    assert body["backups"]["state"] == "not_configured"
    assert body["backups"]["last_success_at"] is None
    assert body["backups"]["readme_path"].endswith("host_backup/README.md")
    # Nothing has asked for a walk of the disk.
    assert body["scan"] == {
        "state": "idle",
        "scanned_at": None,
        "rows": [],
        "missing": [],
    }


def test_starting_a_disk_walk_answers_202_then_200_while_it_runs(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(stats, "WORKSPACE_DIR", tmp_path)
    monkeypatch.delenv("MNGR_AGENT_STATE_DIR", raising=False)
    gate = threading.Event()
    rows = [
        {"id": "other", "label": "Everything else", "hint": "", "bytes": 7, "items": []}
    ]
    scanner = disk.DiskScanner(run=lambda: (gate.wait(10), (rows, ["caches"]))[1])
    monkeypatch.setattr(runner, "DISK_SCANNER", scanner)

    try:
        started = client.post("/api/disk/scan")
        assert started.status_code == 202
        assert started.get_json()["scan"]["state"] == "scanning"
        # A second request while the walk runs starts none.
        repeated = client.post("/api/disk/scan")
        assert repeated.status_code == 200
        assert repeated.get_json()["scan"]["state"] == "scanning"
    finally:
        gate.set()
    scanner.wait(10.0)

    body = client.get("/api/disk").get_json()
    assert body["scan"]["state"] == "done"
    assert body["scan"]["scanned_at"] is not None
    assert body["scan"]["rows"] == rows and body["scan"]["missing"] == ["caches"]


def test_only_the_two_shell_modules_are_served(client: FlaskClient) -> None:
    assert client.get("/_static/runner.py").status_code == 404
    assert client.get("/_static/..%2Frunner.py").status_code == 404


def test_health_answers_ok(client: FlaskClient) -> None:
    assert client.get("/health").get_json() == {"status": "ok"}


def test_the_app_describes_its_api_the_way_its_manifest_says(
    client: FlaskClient,
) -> None:
    assert_api_schema_describes_app(
        client, Path(__file__).resolve().parents[2] / "app.toml"
    )


def test_the_stop_endpoint_stops_through_the_owner_and_relays_a_refusal(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = {
        "agents": [
            chat_app_agent("chat-123"),
            chat_app_agent("chat-busy", is_busy=True),
        ]
    }
    with fake_owner_routes(documents={AGENTS_ROUTE: listing}) as owners:
        registry = tmp_path / "apps.toml"
        registry.write_text(
            f'[[apps]]\nname = "chat"\nprogram = "chat"\ncritical = true\nurl = "{owners.url}"\n\n'
            '[[apps]]\nname = "files"\nprogram = "files"\npriority = "files"\n'
        )
        monkeypatch.setenv("MINDS_APPS_FILE", str(registry))
        monkeypatch.setenv("MINDS_WORKSPACE_SERVER_URL", owners.url)
        monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "runtime"))

        stopped = client.post("/api/stop", json={"kind": "app", "id": "files"})
        in_use = client.post("/api/stop", json={"kind": "chat", "id": "chat-busy"})
        forced = client.post(
            "/api/stop", json={"kind": "chat", "id": "chat-busy", "force": True}
        )
        refused = client.post("/api/stop", json={"kind": "app", "id": "chat"})
        nonsense = client.post("/api/stop", json={"kind": "service", "id": "sshd"})
        empty = client.post("/api/stop")

    assert (stopped.status_code, stopped.get_json()) == (200, {"status": "ok"})
    # A busy chat is refused with what it is doing, which the page asks the user about before it forces the stop.
    assert (in_use.status_code, in_use.get_json()) == (
        409,
        {
            "detail": "In use: mid-turn or waiting on a background task",
            "needs_force": True,
        },
    )
    # Forced, a chat is stopped by ending its processes, and this one runs none.
    assert (forced.status_code, forced.get_json()) == (
        404,
        {"detail": "That chat is not running"},
    )
    assert (refused.status_code, refused.get_json()) == (
        403,
        {"detail": "chat cannot be quit to free memory"},
    )
    assert nonsense.status_code == 400
    assert "kind" in nonsense.get_json()["detail"]
    assert empty.status_code == 400
    # Only the stop carried out reached an owner: a chat's own stop waits for the cleanup.
    assert owners.asked == ["/api/apps/files/quit"]


def test_a_page_of_another_origin_and_a_header_less_request_off_loopback_are_refused(
    client: FlaskClient,
) -> None:
    """The workspace's own browser is on loopback too, so the app reads a header-less request as the owner's only
    from loopback under a loopback Host, and never one its browser marks as another origin's (the request guard,
    imbue.app_sdk.request_guard): such a page cannot stop a chat's agent."""
    assert_request_guard_refuses_unknown_provenance(client, "GET", "/health")
    cross_site = client.post(
        "/api/stop",
        json={"kind": "chat", "id": "chat-1"},
        headers=CROSS_SITE_FETCH_HEADERS,
    )
    assert cross_site.status_code == 403


def test_the_apps_endpoint_lists_the_users_apps_with_their_memory_and_disk(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "data/.state").mkdir(parents=True)
    (tmp_path / "data/.state/apps.toml").write_text(
        '[[apps]]\nname = "files"\nprogram = "files"\nsystem = true\n\n'
        '[[apps]]\nname = "book-tracker"\ndisplay_name = "Book Tracker"\nprogram = "book-tracker"\npriority = "user"\n'
    )
    write_app_record(tmp_path, "book-tracker", "book_tracker", {})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, "supervised_pids", lambda: {"book-tracker": 7})
    usage = [{"id": "apps", "items": [{"name": "Book Tracker", "bytes": 300}]}]
    monkeypatch.setattr(
        runner, "SNAPSHOT", stats.SharedSnapshot(lambda: {"usage": usage})
    )
    monkeypatch.setattr(
        runner, "APP_DISK", stats.SharedSnapshot(lambda: {"book-tracker": 4096})
    )

    response = client.get("/api/apps")

    assert response.get_json() == {
        "apps": [
            {
                "name": "book-tracker",
                "display_name": "Book Tracker",
                "description": "",
                "icon": "",
                "is_running": True,
                "memory_bytes": 300,
                "disk_bytes": 4096,
            }
        ]
    }
    assert response.headers["Cache-Control"] == "no-store"


def test_the_apps_endpoint_walks_the_disk_again_for_an_app_added_since_the_last_walk(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "data/.state").mkdir(parents=True)
    (tmp_path / "data/.state/apps.toml").write_text(
        '[[apps]]\nname = "book-tracker"\nprogram = "book-tracker"\npriority = "user"\n'
    )
    write_app_record(tmp_path, "book-tracker", "book_tracker", {})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, "supervised_pids", lambda: {})
    monkeypatch.setattr(runner, "SNAPSHOT", stats.SharedSnapshot(lambda: {"usage": []}))
    walks: list[int] = []

    def walk() -> dict[str, Any]:
        walks.append(1)
        names = [str(row["name"]) for row in runner.programs.registry_rows()]
        return {name: 1024 * len(walks) for name in names}

    monkeypatch.setattr(runner, "APP_DISK", stats.SharedSnapshot(walk, max_age=60.0))
    client.get("/api/apps")
    client.get("/api/apps")
    assert len(walks) == 1

    with (tmp_path / "data/.state/apps.toml").open("a") as registry:
        registry.write(
            '\n[[apps]]\nname = "sensor-watch"\nprogram = "sensor-watch"\npriority = "user"\n'
        )
    write_app_record(tmp_path, "sensor-watch", "sensor_watch", {})
    listed = client.get("/api/apps").get_json()["apps"]

    assert len(walks) == 2
    assert {app["name"]: app["disk_bytes"] for app in listed} == {
        "book-tracker": 2048,
        "sensor-watch": 2048,
    }
