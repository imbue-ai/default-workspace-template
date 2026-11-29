import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from host_backup.config import RESTIC_ENV_PATH
from loguru import logger

from workspace_backups.errors import BackupsNotConfiguredError
from workspace_backups.runs import (
    AGENT_STATE_DIRECTORY_ENV,
    EVENTS_DIRECTORY_POINTER_RELATIVE_PATH,
    HOST_DIRECTORY_ENV,
    BackupRunState,
    ask_for_backup_run,
    backup_events_directory,
    count_tick_failures_since,
    read_backup_runs,
    scan_recent_backup_ticks,
)
from workspace_backups.settings import BACKUP_TOML_RELATIVE_PATH

_NOW = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
_INTERVAL_SECONDS = 3600.0
_STORE_TOKEN = "token-4f1d9a77c2e0"
_REPOSITORY_PASSWORD = "password-8b20e6c1f5d3"


def _event(event_type: str, at: datetime, tick: str, **members: object) -> str:
    return json.dumps(
        {
            "timestamp": at.strftime("%Y-%m-%dT%H:%M:%S.%f000Z"),
            "type": event_type,
            "event_id": f"evt-{tick}-{event_type}",
            "source": "backup",
            "tick_id": tick,
            **members,
        }
    )


def _service_start(at: datetime) -> str:
    """The event the service writes once as it starts, which belongs to no tick."""
    return json.dumps(
        {
            "timestamp": at.strftime("%Y-%m-%dT%H:%M:%S.%f000Z"),
            "type": "CAPABILITIES_DETECTED",
            "event_id": "evt-start",
            "source": "backup",
            "method": "direct",
        }
    )


def _configured_workspace(tmp_path: Path, installed_at: datetime) -> Path:
    """A workspace whose ``restic.env`` was installed at ``installed_at``."""
    workspace_root = tmp_path / "workspace"
    env_path = workspace_root / RESTIC_ENV_PATH
    env_path.parent.mkdir(parents=True)
    env_path.write_text(
        "RESTIC_REPOSITORY=rest:https://backups.example/user/agent/\n"
        f"RESTIC_REST_PASSWORD={_STORE_TOKEN}\nRESTIC_PASSWORD={_REPOSITORY_PASSWORD}\n"
    )
    os.utime(env_path, (installed_at.timestamp(), installed_at.timestamp()))
    return workspace_root


def _events_directory(tmp_path: Path, lines: list[str]) -> Path:
    events_directory = tmp_path / "events" / "backup"
    events_directory.mkdir(parents=True)
    (events_directory / "events.jsonl").write_text(
        "".join(line + "\n" for line in lines)
    )
    return events_directory


def _runs_of(
    tmp_path: Path, lines: list[str], installed_at: datetime = _NOW - timedelta(days=3)
):
    runs = read_backup_runs(
        _configured_workspace(tmp_path, installed_at),
        _events_directory(tmp_path, lines),
        _INTERVAL_SECONDS,
        _NOW.timestamp(),
    )
    assert runs is not None
    return runs


def test_a_workspace_with_no_credentials_in_place_has_no_runs(tmp_path: Path) -> None:
    events_directory = _events_directory(
        tmp_path, [_event("RESTIC_BACKUP_SUCCEEDED", _NOW, "t1")]
    )

    assert (
        read_backup_runs(
            tmp_path / "workspace",
            events_directory,
            _INTERVAL_SECONDS,
            _NOW.timestamp(),
        )
        is None
    )


def test_a_workspace_whose_credentials_are_not_valid_utf_8_still_has_runs(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))
    with (workspace_root / RESTIC_ENV_PATH).open("ab") as env_file:
        env_file.write(b"AWS_SECRET_ACCESS_KEY=caf\xe9\n")
    events_directory = _events_directory(
        tmp_path, [_event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=5), "t1")]
    )

    runs = read_backup_runs(
        workspace_root, events_directory, _INTERVAL_SECONDS, _NOW.timestamp()
    )

    assert runs is not None
    assert runs.state is BackupRunState.UP_TO_DATE


def test_a_workspace_whose_service_log_cannot_be_found_has_no_runs(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))

    assert (
        read_backup_runs(workspace_root, None, _INTERVAL_SECONDS, _NOW.timestamp())
        is None
    )


def test_a_service_that_read_the_credentials_as_incomplete_has_no_runs(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))
    events_directory = _events_directory(
        tmp_path,
        [
            _event(
                "TICK_SKIPPED_DUE_TO_MISSING_SECRETS", _NOW - timedelta(minutes=1), "t1"
            )
        ],
    )

    assert (
        read_backup_runs(
            workspace_root, events_directory, _INTERVAL_SECONDS, _NOW.timestamp()
        )
        is None
    )


def test_the_first_backup_of_a_workspace_whose_service_started_before_its_credentials_is_running(
    tmp_path: Path,
) -> None:
    # The service starts with the workspace, skips the tick it starts then, and backs up once the credentials
    # are installed.
    runs = _runs_of(
        tmp_path,
        [
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=5), "t1"),
            _event(
                "TICK_SKIPPED_DUE_TO_MISSING_SECRETS", _NOW - timedelta(minutes=5), "t1"
            ),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=1), "t2"),
        ],
        installed_at=_NOW - timedelta(minutes=2),
    )

    assert runs.state is BackupRunState.RUNNING
    assert runs.last_success_at is None
    assert runs.last_failure_at is None


def test_a_backup_in_flight_is_running_and_names_the_success_before_it(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=1), "t1"),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=1), "t2"),
            _event("SNAPSHOT_CREATED", _NOW - timedelta(seconds=50), "t2"),
        ],
    )

    assert runs.state is BackupRunState.RUNNING
    assert runs.last_success_at == (_NOW - timedelta(hours=1)).timestamp()
    assert runs.last_failure_at is None
    assert runs.failure_detail == ""


def test_running_is_checked_before_a_failure(tmp_path: Path) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event(
                "RESTIC_BACKUP_FAILED",
                _NOW - timedelta(hours=1),
                "t1",
                stderr="Fatal: no route to host",
            ),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=1), "t2"),
        ],
    )

    assert runs.state is BackupRunState.RUNNING
    assert runs.last_failure_at == (_NOW - timedelta(hours=1)).timestamp()
    assert runs.failure_detail == ""


def test_a_recent_success_is_up_to_date_and_an_old_one_is_stale(tmp_path: Path) -> None:
    recent = _runs_of(
        tmp_path / "recent",
        [
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=95), "t1"),
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=90), "t1"),
            _event("FORGET_COMPLETED", _NOW - timedelta(minutes=89), "t1"),
        ],
    )
    old = _runs_of(
        tmp_path / "old",
        [_event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=121), "t1")],
    )

    assert recent.state is BackupRunState.UP_TO_DATE
    assert recent.last_success_at == (_NOW - timedelta(minutes=90)).timestamp()
    assert old.state is BackupRunState.STALE
    assert old.last_success_at == (_NOW - timedelta(minutes=121)).timestamp()


def test_a_workspace_that_was_stopped_for_a_day_and_has_just_started_is_up_to_date(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("BACKUP_STARTED", _NOW - timedelta(hours=25), "t1"),
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=24), "t1"),
            _service_start(_NOW - timedelta(minutes=1)),
        ],
    )

    assert runs.state is BackupRunState.UP_TO_DATE
    assert runs.last_success_at == (_NOW - timedelta(hours=24)).timestamp()


def test_a_service_that_started_long_ago_and_has_not_succeeded_since_is_stale(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=24), "t1"),
            _service_start(_NOW - timedelta(minutes=121)),
        ],
    )

    assert runs.state is BackupRunState.STALE


def test_a_tick_the_service_was_killed_in_does_not_make_a_just_started_workspace_stale(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=26), "t1"),
            _event("BACKUP_STARTED", _NOW - timedelta(hours=24), "t2"),
            _service_start(_NOW - timedelta(minutes=1)),
            _event("TICK_ABANDONED", _NOW - timedelta(minutes=1), "t2"),
        ],
    )

    assert runs.state is BackupRunState.UP_TO_DATE


def test_a_service_that_has_just_started_and_never_ended_a_tick_has_none_yet(
    tmp_path: Path,
) -> None:
    started = _runs_of(
        tmp_path / "started",
        [_service_start(_NOW - timedelta(minutes=1))],
        installed_at=_NOW - timedelta(days=2),
    )
    long_running = _runs_of(
        tmp_path / "long-running",
        [_service_start(_NOW - timedelta(hours=5))],
        installed_at=_NOW - timedelta(days=2),
    )

    assert started.state is BackupRunState.NONE_YET
    assert long_running.state is BackupRunState.STALE


def test_the_start_of_a_log_the_service_moved_aside_is_still_read(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))
    events_directory = _events_directory(tmp_path, [])
    (events_directory / "events.jsonl.20261128145900").write_text(
        _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=24), "t1")
        + "\n"
        + _service_start(_NOW - timedelta(minutes=1))
        + "\n"
    )

    runs = read_backup_runs(
        workspace_root, events_directory, _INTERVAL_SECONDS, _NOW.timestamp()
    )

    assert runs is not None
    assert runs.state is BackupRunState.UP_TO_DATE


def test_a_workspace_set_up_a_moment_ago_has_none_yet_and_one_set_up_long_ago_is_stale(
    tmp_path: Path,
) -> None:
    fresh = _runs_of(tmp_path / "fresh", [], installed_at=_NOW - timedelta(minutes=30))
    silent = _runs_of(tmp_path / "silent", [], installed_at=_NOW - timedelta(hours=5))

    assert fresh.state is BackupRunState.NONE_YET
    assert fresh.last_success_at is None
    assert silent.state is BackupRunState.STALE


def test_a_failed_backup_is_failing_and_says_what_restic_said_without_the_credentials(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=3), "t1"),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=10), "t2"),
            _event(
                "RESTIC_BACKUP_FAILED",
                _NOW - timedelta(minutes=9),
                "t2",
                stderr=f"Fatal: server refused {_STORE_TOKEN} for password {_REPOSITORY_PASSWORD}\n",
                reason="",
            ),
        ],
    )

    assert runs.state is BackupRunState.FAILING
    assert runs.last_failure_at == (_NOW - timedelta(minutes=9)).timestamp()
    assert runs.last_success_at == (_NOW - timedelta(hours=3)).timestamp()
    assert (
        runs.failure_detail
        == "Fatal: server refused [redacted] for password [redacted]"
    )


def test_a_failed_snapshot_and_a_tick_error_are_failing_with_the_service_s_own_message(
    tmp_path: Path,
) -> None:
    snapshot = _runs_of(
        tmp_path / "snapshot",
        [
            _event(
                "SNAPSHOT_FAILED",
                _NOW - timedelta(minutes=5),
                "t1",
                error_message="the snapshot holds no home",
            )
        ],
    )
    tick = _runs_of(
        tmp_path / "tick",
        [
            _event(
                "TICK_ERROR",
                _NOW - timedelta(minutes=5),
                "t1",
                error_message="disk quota exceeded",
                traceback="",
            )
        ],
    )

    assert (snapshot.state, snapshot.failure_detail) == (
        BackupRunState.FAILING,
        "the snapshot holds no home",
    )
    assert (tick.state, tick.failure_detail) == (
        BackupRunState.FAILING,
        "disk quota exceeded",
    )


def test_an_account_over_its_storage_is_out_of_storage_whether_skipped_or_refused(
    tmp_path: Path,
) -> None:
    skipped = _runs_of(
        tmp_path / "skipped",
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(hours=2), "t1"),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=5), "t2"),
            _event(
                "BACKUP_SKIPPED_OVER_QUOTA",
                _NOW - timedelta(minutes=4),
                "t2",
                used_bytes=9,
                quota_bytes=5,
            ),
            _event("PRUNE_COMPLETED", _NOW - timedelta(minutes=2), "t2"),
        ],
    )
    refused = _runs_of(
        tmp_path / "refused",
        [
            _event(
                "RESTIC_BACKUP_FAILED",
                _NOW - timedelta(minutes=4),
                "t1",
                reason="quota_exceeded",
                stderr="unexpected HTTP response (507): 507 Insufficient Storage",
            )
        ],
    )

    assert skipped.state is BackupRunState.OUT_OF_STORAGE
    assert skipped.last_failure_at == (_NOW - timedelta(minutes=4)).timestamp()
    assert (
        skipped.failure_detail
        == "The account is over its backup storage, so no backup was taken."
    )
    assert refused.state is BackupRunState.OUT_OF_STORAGE
    assert (
        refused.failure_detail
        == "unexpected HTTP response (507): 507 Insufficient Storage"
    )


def test_a_tick_the_service_was_killed_in_is_neither_a_failure_nor_a_success(
    tmp_path: Path,
) -> None:
    runs = _runs_of(
        tmp_path,
        [
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=70), "t1"),
            _event("BACKUP_STARTED", _NOW - timedelta(minutes=10), "t2"),
            _event("TICK_ABANDONED", _NOW - timedelta(minutes=2), "t2"),
        ],
    )

    assert runs.state is BackupRunState.UP_TO_DATE
    assert runs.last_failure_at is None


def test_a_line_that_does_not_parse_is_passed_over(tmp_path: Path) -> None:
    runs = _runs_of(
        tmp_path,
        [
            "{ this is not json",
            json.dumps(["a", "list"]),
            json.dumps(
                {"type": "RESTIC_BACKUP_FAILED", "timestamp": "2026-11-28T14:59:00Z"}
            ),
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=20), "t1"),
            "",
        ],
    )

    assert runs.state is BackupRunState.UP_TO_DATE
    assert runs.last_failure_at is None


def test_the_success_of_a_log_the_service_moved_aside_is_still_read(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))
    events_directory = _events_directory(
        tmp_path, [_event("BACKUP_STARTED", _NOW - timedelta(minutes=1), "t9")]
    )
    (events_directory / "events.jsonl.20261128140000000000").write_text(
        _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=61), "t8") + "\n"
    )
    (events_directory / "events.jsonl.20261127140000000000").write_text(
        _event("RESTIC_BACKUP_FAILED", _NOW - timedelta(days=1), "t1") + "\n"
    )

    runs = read_backup_runs(
        workspace_root, events_directory, _INTERVAL_SECONDS, _NOW.timestamp()
    )

    assert runs is not None
    assert runs.state is BackupRunState.RUNNING
    assert runs.last_success_at == (_NOW - timedelta(minutes=61)).timestamp()
    assert runs.last_failure_at is None


def test_the_scan_names_the_tick_in_flight_only_until_it_ends(tmp_path: Path) -> None:
    in_flight = scan_recent_backup_ticks(
        _events_directory(
            tmp_path / "in-flight", [_event("BACKUP_STARTED", _NOW, "t1")]
        )
    )
    ended = scan_recent_backup_ticks(
        _events_directory(
            tmp_path / "ended",
            [
                _event("BACKUP_STARTED", _NOW, "t1"),
                _event("SNAPSHOT_FAILED", _NOW, "t1", error_message="no"),
            ],
        )
    )

    assert in_flight.inflight_tick_id == "t1"
    assert in_flight.newest_terminal_event is None
    assert ended.inflight_tick_id is None
    assert (
        ended.newest_terminal_event is not None
        and ended.newest_terminal_event["type"] == "SNAPSHOT_FAILED"
    )
    assert (
        scan_recent_backup_ticks(tmp_path / "no-such-directory").newest_terminal_event
        is None
    )


def test_the_day_s_failures_are_counted_from_the_end_of_the_log(tmp_path: Path) -> None:
    events_directory = _events_directory(
        tmp_path,
        [
            _event("RESTIC_BACKUP_FAILED", _NOW - timedelta(hours=30), "t0"),
            _event("RESTIC_BACKUP_FAILED", _NOW - timedelta(hours=2), "t1"),
            _event("BACKUP_SKIPPED_OVER_QUOTA", _NOW - timedelta(hours=1), "t2"),
            _event("SNAPSHOT_FAILED", _NOW - timedelta(minutes=50), "t3"),
            _event("RESTIC_BACKUP_SUCCEEDED", _NOW - timedelta(minutes=5), "t4"),
        ],
    )

    assert (
        count_tick_failures_since(
            events_directory, _NOW - timedelta(hours=24), 1024 * 1024
        )
        == 2
    )


def test_the_events_directory_is_the_one_the_service_published(tmp_path: Path) -> None:
    host_directory = tmp_path / "host"
    pointer = host_directory / EVENTS_DIRECTORY_POINTER_RELATIVE_PATH
    pointer.parent.mkdir(parents=True)
    pointer.write_text(str(tmp_path / "primary" / "events" / "backup") + "\n")
    environ = {
        HOST_DIRECTORY_ENV: str(host_directory),
        AGENT_STATE_DIRECTORY_ENV: str(tmp_path / "other"),
    }

    assert (
        backup_events_directory(environ) == tmp_path / "primary" / "events" / "backup"
    )


def test_with_nothing_published_the_events_directory_is_this_agent_s_own(
    tmp_path: Path,
) -> None:
    environ = {
        HOST_DIRECTORY_ENV: str(tmp_path / "host"),
        AGENT_STATE_DIRECTORY_ENV: str(tmp_path / "agent"),
    }

    assert backup_events_directory(environ) == tmp_path / "agent" / "events" / "backup"
    assert backup_events_directory({}) is None


def test_a_file_that_is_there_and_cannot_be_read_is_answered_as_an_absent_one_and_logged(
    tmp_path: Path,
) -> None:
    # A directory in a file's place is there, and no read of it succeeds.
    host_directory = tmp_path / "host"
    (host_directory / EVENTS_DIRECTORY_POINTER_RELATIVE_PATH).mkdir(parents=True)
    environ = {
        HOST_DIRECTORY_ENV: str(host_directory),
        AGENT_STATE_DIRECTORY_ENV: str(tmp_path / "agent"),
    }
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(minutes=5))
    events_directory = tmp_path / "events" / "backup"
    (events_directory / "events.jsonl").mkdir(parents=True)
    workspace_with_unreadable_credentials = tmp_path / "unreadable"
    (workspace_with_unreadable_credentials / RESTIC_ENV_PATH).mkdir(parents=True)
    warnings: list[str] = []
    sink_id = logger.add(warnings.append, level="WARNING", format="{message}")
    try:
        absent_directory = backup_events_directory(
            {
                HOST_DIRECTORY_ENV: str(tmp_path / "no-host"),
                AGENT_STATE_DIRECTORY_ENV: str(tmp_path / "agent"),
            }
        )
        assert absent_directory is not None
        runs_with_no_events_directory = read_backup_runs(
            workspace_root, absent_directory, _INTERVAL_SECONDS, _NOW.timestamp()
        )
        warnings_for_absent_files = list(warnings)
        found_directory = backup_events_directory(environ)
        runs = read_backup_runs(
            workspace_root, events_directory, _INTERVAL_SECONDS, _NOW.timestamp()
        )
        runs_without_credentials = read_backup_runs(
            workspace_with_unreadable_credentials,
            events_directory,
            _INTERVAL_SECONDS,
            _NOW.timestamp(),
        )
    finally:
        logger.remove(sink_id)

    assert absent_directory == tmp_path / "agent" / "events" / "backup"
    assert runs_with_no_events_directory is not None
    assert runs_with_no_events_directory.state is BackupRunState.NONE_YET
    assert warnings_for_absent_files == []
    assert found_directory == tmp_path / "agent" / "events" / "backup"
    assert runs is not None
    assert runs.state is BackupRunState.NONE_YET
    assert runs_without_credentials is None
    assert len(warnings) == 3
    assert "service_events_dir" in warnings[0]
    assert "events.jsonl" in warnings[1]
    assert "restic.env" in warnings[2]


def test_asking_for_a_backup_moves_the_config_s_time_and_makes_the_file_when_there_is_none(
    tmp_path: Path,
) -> None:
    workspace_root = _configured_workspace(tmp_path, _NOW - timedelta(days=3))
    config_path = workspace_root / BACKUP_TOML_RELATIVE_PATH

    ask_for_backup_run(workspace_root, _NOW.timestamp())

    assert config_path.read_text() == ""
    assert config_path.stat().st_mtime == _NOW.timestamp()

    config_path.write_text("backup_interval_seconds = 21600\n")
    ask_for_backup_run(workspace_root, (_NOW + timedelta(minutes=5)).timestamp())

    assert config_path.read_text() == "backup_interval_seconds = 21600\n"
    assert config_path.stat().st_mtime == (_NOW + timedelta(minutes=5)).timestamp()


def test_asking_for_a_backup_of_a_workspace_with_no_credentials_is_refused(
    tmp_path: Path,
) -> None:
    with pytest.raises(BackupsNotConfiguredError):
        ask_for_backup_run(tmp_path, _NOW.timestamp())

    assert not (tmp_path / BACKUP_TOML_RELATIVE_PATH).exists()
