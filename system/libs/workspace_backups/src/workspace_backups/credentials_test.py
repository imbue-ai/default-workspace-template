import hashlib
from pathlib import Path

import pytest
from host_backup.config import RESTIC_ENV_PATH
from loguru import logger

from workspace_backups.credentials import read_restic_credentials
from workspace_backups.errors import BackupsNotConfiguredError
from workspace_backups.testing import write_restic_env


def test_the_credentials_are_the_variables_of_restic_env_and_a_digest_of_its_text(
    workspace_root: Path,
) -> None:
    env_values = {"RESTIC_REPOSITORY": "/a/repository", "RESTIC_PASSWORD": "a-password"}
    write_restic_env(workspace_root, env_values)

    credentials = read_restic_credentials(workspace_root)

    assert credentials.env_values == env_values
    assert (
        credentials.digest
        == hashlib.sha256((workspace_root / RESTIC_ENV_PATH).read_bytes()).hexdigest()
    )


def test_a_restic_env_that_is_not_valid_utf_8_is_read_with_the_byte_replaced(
    workspace_root: Path,
) -> None:
    env_path = workspace_root / RESTIC_ENV_PATH
    env_path.parent.mkdir(parents=True)
    env_path.write_bytes(b"RESTIC_REPOSITORY=/a/repository\nRESTIC_PASSWORD=caf\xe9\n")

    credentials = read_restic_credentials(workspace_root)

    assert credentials.env_values == {
        "RESTIC_REPOSITORY": "/a/repository",
        "RESTIC_PASSWORD": "caf\ufffd",
    }


def test_a_workspace_with_no_restic_env_is_not_set_up_and_one_that_cannot_be_read_says_so_in_the_log(
    workspace_root: Path, tmp_path: Path
) -> None:
    # A directory in the file's place is there, and no read of it succeeds.
    unreadable_root = tmp_path / "unreadable"
    (unreadable_root / RESTIC_ENV_PATH).mkdir(parents=True)
    warnings: list[str] = []
    sink_id = logger.add(warnings.append, level="WARNING", format="{message}")
    try:
        with pytest.raises(BackupsNotConfiguredError):
            read_restic_credentials(workspace_root)
        warnings_for_an_absent_file = list(warnings)
        with pytest.raises(BackupsNotConfiguredError):
            read_restic_credentials(unreadable_root)
    finally:
        logger.remove(sink_id)

    assert warnings_for_an_absent_file == []
    assert len(warnings) == 1
    assert "restic.env" in warnings[0]
