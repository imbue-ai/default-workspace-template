import json
from pathlib import Path

import pytest

from disk_headroom.warning_level import (
    DEFAULT_DISK_WARNING_FREE_GB,
    GIB,
    DiskShortage,
    find_disk_shortage,
    read_disk_warning_level_gb,
)


@pytest.mark.parametrize(
    ("free_gb", "expected"),
    [
        (39.0, None),
        (5.01, None),
        (5.0, DiskShortage.LOW),
        (1.01, DiskShortage.LOW),
        (1.0, DiskShortage.CRITICAL),
        (0.0, DiskShortage.CRITICAL),
    ],
)
def test_the_disk_is_short_of_space_by_what_is_left_against_the_level(
    free_gb: float, expected: DiskShortage | None
) -> None:
    assert find_disk_shortage(int(free_gb * GIB), 5.0) is expected


def test_the_level_is_the_one_saved_and_none_once_the_user_turned_the_warning_off(
    tmp_path: Path,
) -> None:
    settings = tmp_path / "resource_gauge.json"
    assert read_disk_warning_level_gb(settings) == DEFAULT_DISK_WARNING_FREE_GB

    settings.write_text(
        json.dumps({"version": 1, "visibility": "always", "disk_warning_free_gb": 12.5})
    )
    assert read_disk_warning_level_gb(settings) == 12.5
    settings.write_text(json.dumps({"version": 1, "disk_warning_free_gb": None}))
    assert read_disk_warning_level_gb(settings) is None


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[1, 2]",
        json.dumps({"version": 2, "disk_warning_free_gb": 12.5}),
        json.dumps({"version": 1, "visibility": "always"}),
        json.dumps({"version": 1, "disk_warning_free_gb": 0.1}),
        json.dumps({"version": 1, "disk_warning_free_gb": "12"}),
        json.dumps({"version": 1, "disk_warning_free_gb": True}),
    ],
)
def test_a_settings_file_with_no_valid_level_reads_as_the_default(
    tmp_path: Path, text: str
) -> None:
    settings = tmp_path / "resource_gauge.json"
    settings.write_text(text)

    assert read_disk_warning_level_gb(settings) == DEFAULT_DISK_WARNING_FREE_GB
