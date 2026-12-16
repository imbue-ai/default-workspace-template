"""Tests for the Apps view's list: which apps it holds, their memory from the breakdown, and their disk."""

from pathlib import Path
from typing import Any

from app_manifest.testing import write_app_record

from system_monitor import apps, disk

REGISTRY_ROWS: list[dict[str, Any]] = [
    {
        "name": "system-monitor",
        "display_name": "System Monitor",
        "program": "system-monitor",
        "system": True,
    },
    # A built-in app of the user priority: it has no record, so it is not the user's to remove.
    {
        "name": "datalib",
        "display_name": "Datalib",
        "program": "datalib",
        "priority": "user",
    },
    {
        "name": "sensor-watch",
        "display_name": "Sensor Watch",
        "program": "sensor-watch",
        "priority": "user",
    },
    {
        "name": "book-tracker",
        "display_name": "Book Tracker",
        "description": "Books I am reading",
        "icon": "<svg/>",
        "program": "book-tracker",
        "priority": "user",
    },
]


def _apps_usage_row(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": "apps", "label": "Your apps", "hint": "", "bytes": 0, "items": items}


def test_only_the_users_apps_are_listed_by_display_name_with_memory_only_while_running(
    tmp_path: Path,
) -> None:
    write_app_record(tmp_path, "book-tracker", "book_tracker", {})
    write_app_record(tmp_path, "sensor-watch", "sensor_watch", {})
    usage = [
        {"id": "workspace", "items": [{"name": "Book Tracker", "bytes": 999}]},
        _apps_usage_row([{"name": "Book Tracker", "bytes": 300, "stop": None}]),
    ]

    listed = apps.list_apps(
        apps.user_app_rows(tmp_path, REGISTRY_ROWS),
        {"book-tracker": 42},
        usage,
        {"book-tracker": 5000, "sensor-watch": None},
    )

    assert listed == [
        {
            "name": "book-tracker",
            "display_name": "Book Tracker",
            "description": "Books I am reading",
            "icon": "<svg/>",
            "is_running": True,
            "memory_bytes": 300,
            "disk_bytes": 5000,
        },
        {
            "name": "sensor-watch",
            "display_name": "Sensor Watch",
            "description": "",
            "icon": "",
            "is_running": False,
            "memory_bytes": None,
            "disk_bytes": None,
        },
    ]


def test_an_apps_disk_is_its_folder_and_its_stored_data(tmp_path: Path) -> None:
    write_app_record(tmp_path, "book-tracker", "book_tracker", {})
    (tmp_path / "system/apps/book_tracker").mkdir(parents=True)
    (tmp_path / "system/apps/book_tracker/app.py").write_bytes(b"x" * 64 * 1024)
    (tmp_path / "data/.apps/book-tracker").mkdir(parents=True)
    (tmp_path / "data/.apps/book-tracker/books.json").write_bytes(b"x" * 128 * 1024)
    # No record: only its stored data, which it has none of, is measured.
    rows = [
        row for row in REGISTRY_ROWS if row["name"] in ("book-tracker", "sensor-watch")
    ]

    measured = apps.measure_disk(tmp_path, rows)

    assert measured["sensor-watch"] == 0
    assert measured["book-tracker"] is not None
    assert measured["book-tracker"] >= 192 * 1024


def test_a_walk_that_fails_leaves_every_apps_disk_unknown(tmp_path: Path) -> None:
    def failing(paths: list[Path], excludes: list[Path]) -> disk.Measured | None:
        return None

    assert apps.measure_disk(tmp_path, REGISTRY_ROWS[2:], failing) == {
        "sensor-watch": None,
        "book-tracker": None,
    }
