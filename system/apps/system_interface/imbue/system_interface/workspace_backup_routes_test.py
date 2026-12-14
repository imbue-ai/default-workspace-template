"""The workspace routes that say how the backup runs stand, start one, set how often they run, list the backups,
and export one."""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from host_backup.config import RESTIC_ENV_PATH
from pydantic import Field
from workspace_backup_setup.program import BackupSetupProgram
from workspace_backup_setup.state import WORKSPACE_ID_ENV
from workspace_backup_setup.testing import FAKE_RESTIC_FAILS
from workspace_backup_setup.testing import WORKSPACE_ID
from workspace_backup_setup.testing import fake_restic_calls
from workspace_backup_setup.testing import imbue_cloud_request
from workspace_backup_setup.testing import set_fake_restic_mode
from workspace_backup_setup.testing import set_fake_restic_snapshots
from workspace_backups.exports import BackupExportFailedError
from workspace_backups.exports import BackupExports
from workspace_backups.runs import AGENT_STATE_DIRECTORY_ENV
from workspace_backups.settings import BACKUP_TOML_RELATIVE_PATH
from workspace_backups.snapshots import BackupSnapshot
from workspace_backups.snapshots import BackupSnapshotLister
from workspace_bare_scripts.backup_lease import HOLDER_SETUP
from workspace_bare_scripts.backup_lease import release_lease
from workspace_bare_scripts.backup_lease import take_lease

from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.app_context import state_of
from imbue.system_interface.shell.testing import build_inventory
from imbue.system_interface.shell.testing import identity_headers
from imbue.system_interface.shell.testing import shell_application
from imbue.system_interface.shell.testing import write_two_app_registry
from imbue.system_interface.workspace_name import WorkspaceNameSource
from imbue.system_interface.workspace_routes import BACKUPS_ROUTE
from imbue.system_interface.workspace_routes import BACKUP_DESTINATION_ROUTE
from imbue.system_interface.workspace_routes import BACKUP_EXPORT_ROUTE
from imbue.system_interface.workspace_routes import BACKUP_RUNS_ROUTE
from imbue.system_interface.workspace_routes import BACKUP_SETTINGS_ROUTE
from imbue.system_interface.workspace_routes import BACKUP_SNAPSHOTS_ROUTE
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

_GRANTEE = RequestIdentity(owner=False, user_id="user-visitor-0001", email="visitor@example.com")
_NEWER_SNAPSHOT_ID = "8d696d91" + "a" * 56
_OLDER_SNAPSHOT_ID = "5eb056ac" + "b" * 56
_SNAPSHOTS: list[dict[str, object]] = [
    {
        "id": _OLDER_SNAPSHOT_ID,
        "short_id": "5eb056ac",
        "time": "2026-11-28T15:57:55.250Z",
        "tags": ["2026-11-28T15:57:55Z"],
        "paths": ["/home/user"],
    },
    {
        "id": _NEWER_SNAPSHOT_ID,
        "short_id": "8d696d91",
        "time": "2026-11-28T16:58:09.5Z",
        "tags": ["pre-restore"],
        "paths": ["/home/user"],
        "summary": {"total_bytes_processed": 351244073, "total_files_processed": 9441},
    },
]

# A stand-in for the export program: it writes what it was told to and ends as it was told to.
_STAND_IN_EXPORT_PROGRAM = """
import os
import sys

arguments = sys.argv[1:]
sys.stdout.buffer.write(b"PK-zip-of-" + arguments[arguments.index("--snapshot") + 1][:8].encode())
sys.stdout.buffer.write(b"-with-" + os.environ.get("RESTIC_REPOSITORY", "no-repository").encode()[:12])
sys.stdout.buffer.flush()
sys.exit(int(os.environ.get("STAND_IN_EXIT", "0")))
"""


def _workspace_root(app: Flask) -> Path:
    return state_of(app).shell.repo_root


def _backups(client: FlaskClient) -> dict[str, Any]:
    return client.get(BACKUPS_ROUTE).get_json()


def _set_up_backups(client: FlaskClient, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    """Name Imbue Cloud as the workspace's destination and run its own setup, so restic.env is in place."""
    monkeypatch.setenv(WORKSPACE_ID_ENV, WORKSPACE_ID)
    client.put(BACKUP_DESTINATION_ROUTE, json=imbue_cloud_request("token-a"))
    BackupSetupProgram(
        workspace_root=_workspace_root(app),
        lease_path=state_of(app).backup_lease_path,
        clock=time.time,
        workspace_id=WORKSPACE_ID,
    ).run_pass()
    assert _backups(client)["is_configured"] is True


def _write_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, events: list[dict[str, object]]) -> Path:
    """Write the backup service's event log where this process's own agent would, and answer its path."""
    monkeypatch.setenv(AGENT_STATE_DIRECTORY_ENV, str(tmp_path / "agent-state"))
    events_directory = tmp_path / "agent-state" / "events" / "backup"
    events_directory.mkdir(parents=True, exist_ok=True)
    events_path = events_directory / "events.jsonl"
    events_path.write_text("".join(json.dumps(event) + "\n" for event in events))
    return events_path


def _event(event_type: str, seconds_ago: float, tick: str, **members: object) -> dict[str, object]:
    at = time.gmtime(time.time() - seconds_ago)
    return {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", at), "type": event_type, "tick_id": tick, **members}


def _use_stand_in_export_program(app: Flask, tmp_path: Path) -> None:
    program = tmp_path / "stand_in_export.py"
    program.write_text(_STAND_IN_EXPORT_PROGRAM)
    state_of(app).backup_exports = BackupExports(
        scratch_root=tmp_path / "backup-export", program=(sys.executable, str(program)), needed_free_bytes=1
    )


# How the runs stand, and how often they run


def test_a_configured_workspace_with_no_service_log_answers_no_runs_and_the_default_interval(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)

    state = _backups(client)

    assert state["runs"] is None
    assert state["settings"] == {"interval_seconds": 3600.0}


def test_the_state_is_answered_for_a_workspace_whose_credentials_are_not_valid_utf_8(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    _write_events(tmp_path, monkeypatch, [])
    with (_workspace_root(app) / RESTIC_ENV_PATH).open("ab") as env_file:
        env_file.write(b"AWS_SECRET_ACCESS_KEY=caf\xe9\n")

    response = client.get(BACKUPS_ROUTE)

    assert response.status_code == 200
    state = response.get_json()
    assert state["is_configured"] is True
    assert state["runs"]["state"] == "NONE_YET"


def test_the_state_says_how_the_backup_runs_stand(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    events_path = _write_events(tmp_path, monkeypatch, [])

    assert _backups(client)["runs"] == {
        "state": "NONE_YET",
        "last_success_at": None,
        "last_failure_at": None,
        "failure_detail": "",
    }

    events_path.write_text(
        json.dumps(_event("BACKUP_STARTED", 600, "t1"))
        + "\n"
        + json.dumps(_event("RESTIC_BACKUP_SUCCEEDED", 500, "t1"))
        + "\n"
        + json.dumps(_event("BACKUP_STARTED", 30, "t2"))
        + "\n"
    )
    running = _backups(client)["runs"]
    assert running["state"] == "RUNNING"
    assert time.time() - 520 < running["last_success_at"] < time.time() - 480

    with events_path.open("a") as events:
        events.write(json.dumps(_event("RESTIC_BACKUP_FAILED", 5, "t2", stderr="Fatal: token-a was refused")) + "\n")
    failing = _backups(client)["runs"]
    assert (failing["state"], failing["failure_detail"]) == ("FAILING", "Fatal: [redacted] was refused")
    assert failing["last_failure_at"] > failing["last_success_at"]


def test_the_interval_is_written_into_the_workspace_s_own_config_and_answered_in_the_state(
    client: FlaskClient, app: Flask
) -> None:
    backup_toml = _workspace_root(app) / BACKUP_TOML_RELATIVE_PATH
    backup_toml.parent.mkdir(parents=True)
    backup_toml.write_text("# mine\nverification_disabled = true\n")

    written = client.put(BACKUP_SETTINGS_ROUTE, json={"interval_seconds": 21600})

    assert written.status_code == 200
    assert written.get_json()["settings"] == {"interval_seconds": 21600.0}
    assert written.get_json()["is_verification_enabled"] is False
    assert backup_toml.read_text() == "backup_interval_seconds = 21600\n# mine\nverification_disabled = true\n"
    assert _backups(client)["settings"] == {"interval_seconds": 21600.0}


@pytest.mark.parametrize("interval_seconds", [899, 604801, 0, -3600])
def test_an_interval_out_of_range_is_refused_and_writes_nothing(
    client: FlaskClient, app: Flask, interval_seconds: int
) -> None:
    refused = client.put(BACKUP_SETTINGS_ROUTE, json={"interval_seconds": interval_seconds})

    assert refused.status_code == 400
    assert refused.get_json() == {
        "detail": f"interval_seconds must be from 900 to 604800, not {interval_seconds}",
        "code": "INVALID_SETTINGS",
    }
    assert not (_workspace_root(app) / BACKUP_TOML_RELATIVE_PATH).exists()


@pytest.mark.parametrize(
    "body",
    [{}, {"interval_seconds": "3600"}, {"interval_seconds": 3600.5}, {"interval_seconds": 3600, "retention": 7}],
)
def test_settings_of_another_shape_are_refused_as_every_workspace_route_refuses_a_body(
    client: FlaskClient, app: Flask, body: dict[str, object]
) -> None:
    refused = client.put(BACKUP_SETTINGS_ROUTE, json=body)

    assert refused.status_code == 400
    assert refused.get_json()["code"] == "INVALID_REQUEST"
    assert not (_workspace_root(app) / BACKUP_TOML_RELATIVE_PATH).exists()


# Starting a backup


def test_a_backup_is_asked_for_by_moving_the_config_s_time(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    backup_toml = _workspace_root(app) / BACKUP_TOML_RELATIVE_PATH
    backup_toml.parent.mkdir(parents=True, exist_ok=True)
    backup_toml.write_text("backup_interval_seconds = 86400\n")
    # An old modification time, so the request's own is told from it.
    long_ago = time.time() - 5000
    os.utime(backup_toml, (long_ago, long_ago))

    asked = client.post(BACKUP_RUNS_ROUTE)

    assert asked.status_code == 202
    assert asked.get_json()["settings"] == {"interval_seconds": 86400.0}
    assert backup_toml.read_text() == "backup_interval_seconds = 86400\n"
    assert backup_toml.stat().st_mtime > time.time() - 60


def test_a_backup_cannot_be_asked_for_while_backups_are_off(client: FlaskClient, app: Flask) -> None:
    refused = client.post(BACKUP_RUNS_ROUTE)

    assert refused.status_code == 409
    assert refused.get_json() == {
        "detail": "Backups are not set up for this workspace.",
        "code": "BACKUPS_NOT_CONFIGURED",
    }
    assert not (_workspace_root(app) / BACKUP_TOML_RELATIVE_PATH).exists()


def test_a_preview_shell_starts_no_backup_writes_no_settings_and_reserves_no_export(
    tmp_path: Path, broadcaster: WebSocketBroadcaster
) -> None:
    inventory = build_inventory(write_two_app_registry(tmp_path), broadcaster)
    preview = shell_application(tmp_path, inventory, broadcaster, is_preview=True).test_client()

    started = preview.post(BACKUP_RUNS_ROUTE)
    written = preview.put(BACKUP_SETTINGS_ROUTE, json={"interval_seconds": 21600})
    reserved = preview.post(BACKUP_EXPORT_ROUTE, json={"snapshot_id": "0123abcd"})

    assert (started.status_code, started.get_json()["code"]) == (403, "PREVIEW")
    assert (written.status_code, written.get_json()["code"]) == (403, "PREVIEW")
    assert (reserved.status_code, reserved.get_json()["code"]) == (403, "PREVIEW")


# The list of backups


def test_the_backups_are_listed_newest_first_and_the_listing_is_kept(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)

    listed = client.get(BACKUP_SNAPSHOTS_ROUTE, headers=identity_headers(_GRANTEE))
    calls_after_one = [call for call in fake_restic_calls(fake_restic_control) if call.endswith("snapshots --json")]
    again = client.get(BACKUP_SNAPSHOTS_ROUTE)
    calls_after_two = [call for call in fake_restic_calls(fake_restic_control) if call.endswith("snapshots --json")]

    assert listed.status_code == 200
    assert listed.get_json() == {
        "snapshots": [
            {
                "snapshot_id": _NEWER_SNAPSHOT_ID,
                "time": "2026-11-28T16:58:09.5Z",
                "tags": ["pre-restore"],
                "total_size_bytes": 351244073,
            },
            {
                "snapshot_id": _OLDER_SNAPSHOT_ID,
                "time": "2026-11-28T15:57:55.250Z",
                "tags": ["2026-11-28T15:57:55Z"],
                "total_size_bytes": None,
            },
        ]
    }
    assert again.get_json() == listed.get_json()
    assert len(calls_after_one) == len(calls_after_two) == 1
    assert calls_after_one[0].endswith("|--no-lock snapshots --json")


def test_the_backups_of_a_workspace_whose_backups_are_off_are_not_listed(client: FlaskClient) -> None:
    refused = client.get(BACKUP_SNAPSHOTS_ROUTE)

    assert refused.status_code == 409
    assert refused.get_json()["code"] == "BACKUPS_NOT_CONFIGURED"


def test_a_repository_that_cannot_be_listed_is_refused_and_the_refusal_names_no_credential(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_mode(fake_restic_control, FAKE_RESTIC_FAILS)

    refused = client.get(BACKUP_SNAPSHOTS_ROUTE)

    assert refused.status_code == 409
    body = refused.get_json()
    assert body["code"] == "SNAPSHOTS_UNAVAILABLE"
    assert body["detail"].startswith("restic could not list the backups (exit 1): Fatal: could not reach [redacted]")
    assert "token-a" not in body["detail"]


# Downloading a backup


def _reserve(client: FlaskClient, snapshot_id: str = _NEWER_SNAPSHOT_ID) -> Any:
    return client.post(BACKUP_EXPORT_ROUTE, json={"snapshot_id": snapshot_id})


def test_a_reserved_export_is_fetched_once_as_an_attachment(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    _use_stand_in_export_program(app, tmp_path)

    reserved = _reserve(client)
    reservation = reserved.get_json()
    fetched = client.get(reservation["path"], headers=identity_headers(_GRANTEE))
    again = client.get(reservation["path"])

    assert reserved.status_code == 201
    assert reservation["path"] == f"{BACKUP_EXPORT_ROUTE}?export={reservation['export_id']}"
    assert reservation["total_size_bytes"] == 351244073
    assert fetched.status_code == 200
    assert fetched.data == b"PK-zip-of-8d696d91-with-rest:https:/"
    assert fetched.mimetype == "application/zip"
    assert fetched.headers["Content-Disposition"] == 'attachment; filename="Workspace-backup-20261128T165809Z.zip"'
    assert fetched.headers["Cache-Control"] == "no-store"
    assert "Content-Length" not in fetched.headers
    assert (again.status_code, again.get_json()["code"]) == (404, "UNKNOWN_EXPORT")
    assert not (tmp_path / "backup-export").exists() or list((tmp_path / "backup-export").iterdir()) == []


@pytest.mark.parametrize(
    ("workspace_name", "snapshot_time", "file_name"),
    [
        ('My "Work" space / 2', "2026-11-28T08:58:09.5-08:00", "My-Work-space-2-backup-20261128T165809Z.zip"),
        ("日本語", "2026-11-28T16:58:09.5Z", "workspace-backup-20261128T165809Z.zip"),
        ("notes.v2_final", "no time at all", "notes.v2_final-backup-undated.zip"),
    ],
)
def test_a_downloaded_backup_is_named_for_the_workspace_and_the_backup_s_time_in_utc(
    client: FlaskClient,
    app: Flask,
    tmp_path: Path,
    fake_restic_control: Path,
    monkeypatch: pytest.MonkeyPatch,
    workspace_name: str,
    snapshot_time: str,
    file_name: str,
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, [{"id": _NEWER_SNAPSHOT_ID, "time": snapshot_time}])
    _use_stand_in_export_program(app, tmp_path)
    state_of(app).workspace_name = WorkspaceNameSource(
        configured_name=workspace_name, host_directory=None, agent_id=None
    )

    fetched = client.get(_reserve(client).get_json()["path"])

    assert fetched.status_code == 200
    assert fetched.headers["Content-Disposition"] == f'attachment; filename="{file_name}"'


def test_an_export_that_was_never_reserved_is_unknown(client: FlaskClient) -> None:
    for path in (BACKUP_EXPORT_ROUTE, f"{BACKUP_EXPORT_ROUTE}?export=never-reserved"):
        refused = client.get(path)

        assert refused.status_code == 404
        assert refused.get_json() == {
            "detail": "This download is not one this workspace has ready; start it again.",
            "code": "UNKNOWN_EXPORT",
        }


def test_an_export_is_refused_for_a_backup_the_repository_does_not_hold_and_while_backups_are_off(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = _reserve(client)
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    unknown = _reserve(client, "0" * 64)

    assert (off.status_code, off.get_json()["code"]) == (409, "BACKUPS_NOT_CONFIGURED")
    assert unknown.status_code == 409
    assert unknown.get_json() == {"detail": f"This workspace has no backup {'0' * 64}.", "code": "UNKNOWN_SNAPSHOT"}


def test_a_second_export_is_refused_until_the_first_has_been_fetched(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    _use_stand_in_export_program(app, tmp_path)
    first = _reserve(client).get_json()

    second = _reserve(client, _OLDER_SNAPSHOT_ID)

    assert second.status_code == 409
    assert second.get_json() == {
        "detail": "Another backup of this workspace is being downloaded.",
        "code": "EXPORT_RUNNING",
    }
    assert client.get(first["path"]).data.startswith(b"PK-zip-of-8d696d91")
    assert _reserve(client, _OLDER_SNAPSHOT_ID).status_code == 201


class _ListerNotingWhenItFoundABackup(BackupSnapshotLister):
    """Lists as the shell's own lister does, and notes when it had found the backup it was asked for."""

    found_at: float = Field(default=0.0, description="When the last backup asked for was found")

    def find_snapshot(
        self, workspace_root: Path, events_directory: Path | None, now: float, snapshot_id: str
    ) -> BackupSnapshot:
        snapshot = super().find_snapshot(workspace_root, events_directory, now, snapshot_id)
        self.found_at = time.time()
        return snapshot


def test_the_minute_a_reserved_export_is_fetched_within_starts_once_its_backup_was_found(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    lister = _ListerNotingWhenItFoundABackup()
    state_of(app).backup_snapshots = lister

    reservation = _reserve(client).get_json()

    # Finding the backup lists the repository, which can take most of the minute the fetch is given.
    taken = state_of(app).backup_exports.take(reservation["export_id"], time.time())
    assert taken.reserved_at >= lister.found_at > 0.0


def test_an_export_is_refused_while_a_program_of_the_desktop_s_holds_the_backup_lease(
    client: FlaskClient, app: Flask, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    lease_path = state_of(app).backup_lease_path
    taken = take_lease(lease_path, "restore", time.time())

    refused = _reserve(client)

    assert refused.status_code == 409
    assert refused.get_json() == {
        "detail": "A backup operation is running (restore); a backup cannot be downloaded until it ends.",
        "code": "BACKUP_OPERATION_RUNNING",
        "lease": {"holder": "restore", "taken_at": taken.taken_at, "expires_at": taken.expires_at},
    }

    release_lease(lease_path, "restore", time.time())
    take_lease(lease_path, HOLDER_SETUP, time.time())
    assert _reserve(client).status_code == 201


def test_an_export_is_refused_when_the_scratch_space_has_too_little_room(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    state_of(app).backup_exports = BackupExports(scratch_root=tmp_path / "backup-export", needed_free_bytes=2**62)

    refused = _reserve(client)

    assert refused.status_code == 409
    assert refused.get_json()["code"] == "NO_ROOM_TO_EXPORT"
    assert "of free disk to prepare a download" in refused.get_json()["detail"]


def test_an_export_whose_program_fails_is_left_unfinished_and_frees_the_workspace_for_the_next(
    client: FlaskClient, app: Flask, tmp_path: Path, fake_restic_control: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_up_backups(client, app, monkeypatch)
    set_fake_restic_snapshots(fake_restic_control, _SNAPSHOTS)
    _use_stand_in_export_program(app, tmp_path)
    monkeypatch.setenv("STAND_IN_EXIT", "1")
    reservation = _reserve(client).get_json()

    # The answer is read as it is streamed, which is when the program's ending without a zip shows.
    with pytest.raises(BackupExportFailedError, match="did not finish"):
        client.get(reservation["path"]).get_data()

    monkeypatch.setenv("STAND_IN_EXIT", "0")
    assert _reserve(client).status_code == 201
