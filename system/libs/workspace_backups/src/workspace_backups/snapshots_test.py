import json

import pytest

from workspace_backups.errors import SnapshotsUnavailableError
from workspace_backups.snapshots import BackupSnapshot, parse_restic_snapshots


def _restic_snapshot(snapshot_id: str, time: str) -> dict[str, object]:
    return {"id": snapshot_id, "time": time, "tags": ["workspace"]}


def test_backups_taken_in_different_zones_are_ordered_by_when_they_were_taken() -> None:
    # The workspace moved from Los Angeles to Paris between the second backup and the third, so the newest
    # backup's time reads earliest as text.
    listed = json.dumps(
        [
            _restic_snapshot("oldest", "2026-11-28T09:00:00.123456789-08:00"),
            _restic_snapshot("middle", "2026-11-28T10:00:00.5-08:00"),
            _restic_snapshot("newest", "2026-11-28T20:00:00.25+01:00"),
        ]
    )

    snapshots = parse_restic_snapshots(listed)

    assert [snapshot.snapshot_id for snapshot in snapshots] == [
        "newest",
        "middle",
        "oldest",
    ]
    assert snapshots[0] == BackupSnapshot(
        snapshot_id="newest",
        time="2026-11-28T20:00:00.25+01:00",
        tags=("workspace",),
        total_size_bytes=None,
    )


def test_a_backup_whose_time_does_not_parse_is_listed_last_and_an_entry_with_no_id_is_left_out() -> (
    None
):
    listed = json.dumps(
        [
            _restic_snapshot("undated", "some time ago"),
            {"time": "2026-11-28T12:00:00Z"},
            _restic_snapshot("dated", "2026-11-28T10:00:00Z"),
        ]
    )

    snapshots = parse_restic_snapshots(listed)

    assert [snapshot.snapshot_id for snapshot in snapshots] == ["dated", "undated"]


@pytest.mark.parametrize("listed", ["not json", '{"id": "one-backup"}'])
def test_output_that_is_no_list_cannot_be_read(listed: str) -> None:
    with pytest.raises(
        SnapshotsUnavailableError, match="a form this workspace cannot read"
    ):
        parse_restic_snapshots(listed)
