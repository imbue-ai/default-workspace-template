from pathlib import Path

import pytest

from workspace_backups.errors import InvalidBackupSettingsError
from workspace_backups.settings import (
    BACKUP_TOML_RELATIVE_PATH,
    DEFAULT_INTERVAL_SECONDS,
    LONGEST_INTERVAL_SECONDS,
    SHORTEST_INTERVAL_SECONDS,
    read_backup_settings,
    read_verification_disabled,
    render_backup_toml_with_root_key,
    write_backup_interval,
    write_verification_disabled,
)


def test_a_workspace_with_no_backup_config_reads_verification_as_on(
    tmp_path: Path,
) -> None:
    assert read_verification_disabled(tmp_path) is False


def test_the_flag_is_written_and_read_back(tmp_path: Path) -> None:
    write_verification_disabled(tmp_path, is_disabled=True)
    assert read_verification_disabled(tmp_path) is True
    assert (
        tmp_path / BACKUP_TOML_RELATIVE_PATH
    ).read_text() == "verification_disabled = true\n"

    write_verification_disabled(tmp_path, is_disabled=False)
    assert read_verification_disabled(tmp_path) is False


def test_every_other_line_of_the_users_file_is_kept_as_it_is(tmp_path: Path) -> None:
    path = tmp_path / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(
        "# my backup settings\ninterval_seconds = 900\nverification_disabled = false\n\n[retention]\n"
        "verification_disabled = 'a table own key'\nkeep_daily = 7\n"
    )

    write_verification_disabled(tmp_path, is_disabled=True)

    assert path.read_text() == (
        "verification_disabled = true\n# my backup settings\ninterval_seconds = 900\n\n[retention]\n"
        "verification_disabled = 'a table own key'\nkeep_daily = 7\n"
    )
    assert read_verification_disabled(tmp_path) is True


def test_an_unreadable_config_reads_verification_as_on(tmp_path: Path) -> None:
    path = tmp_path / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text("this is = not [ toml")

    assert read_verification_disabled(tmp_path) is False


def test_rendering_into_an_empty_file_yields_the_flag_line_alone() -> None:
    assert (
        render_backup_toml_with_root_key("", "verification_disabled", "false")
        == "verification_disabled = false\n"
    )


def test_a_workspace_with_no_backup_config_backs_up_at_the_default_interval(
    tmp_path: Path,
) -> None:
    assert read_backup_settings(tmp_path).interval_seconds == DEFAULT_INTERVAL_SECONDS


def test_the_interval_is_written_into_a_file_that_does_not_exist_and_read_back(
    tmp_path: Path,
) -> None:
    write_backup_interval(tmp_path, 21600)

    assert (
        tmp_path / BACKUP_TOML_RELATIVE_PATH
    ).read_text() == "backup_interval_seconds = 21600\n"
    assert read_backup_settings(tmp_path).interval_seconds == 21600.0


def test_writing_the_interval_keeps_every_other_line_of_the_users_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(
        "# how often\nbackup_interval_seconds = 3600\nverification_disabled = true\n"
        'extra_excludes = ["**/data/.apps/pr-review/repos"]\n\n[retention]\n# a table of its own\n'
        "keep_daily = 7\nbackup_interval_seconds = 5\n"
    )

    write_backup_interval(tmp_path, 86400)

    assert path.read_text() == (
        "backup_interval_seconds = 86400\n# how often\nverification_disabled = true\n"
        'extra_excludes = ["**/data/.apps/pr-review/repos"]\n\n[retention]\n# a table of its own\n'
        "keep_daily = 7\nbackup_interval_seconds = 5\n"
    )
    assert read_backup_settings(tmp_path).interval_seconds == 86400.0
    assert read_verification_disabled(tmp_path) is True


@pytest.mark.parametrize(
    "interval_seconds",
    [SHORTEST_INTERVAL_SECONDS - 1, LONGEST_INTERVAL_SECONDS + 1, 0, -3600],
)
def test_an_interval_out_of_range_is_refused_and_nothing_is_written(
    tmp_path: Path, interval_seconds: int
) -> None:
    with pytest.raises(
        InvalidBackupSettingsError, match="interval_seconds must be from 900 to 604800"
    ):
        write_backup_interval(tmp_path, interval_seconds)

    assert not (tmp_path / BACKUP_TOML_RELATIVE_PATH).exists()


@pytest.mark.parametrize(
    ("interval_seconds"), [SHORTEST_INTERVAL_SECONDS, LONGEST_INTERVAL_SECONDS]
)
def test_the_ends_of_the_range_are_taken(tmp_path: Path, interval_seconds: int) -> None:
    write_backup_interval(tmp_path, interval_seconds)

    assert read_backup_settings(tmp_path).interval_seconds == float(interval_seconds)


@pytest.mark.parametrize(
    "line",
    [
        "backup_interval_seconds = 0",
        "backup_interval_seconds = -60",
        "backup_interval_seconds = true",
        'backup_interval_seconds = "900"',
        "backup_interval_seconds = inf",
        "backup_interval_seconds = nan",
        "this is = not [ toml",
    ],
)
def test_an_interval_that_is_no_positive_number_reads_as_the_default(
    tmp_path: Path, line: str
) -> None:
    path = tmp_path / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text(line + "\n")

    assert read_backup_settings(tmp_path).interval_seconds == DEFAULT_INTERVAL_SECONDS


def test_an_interval_the_page_does_not_offer_is_read_as_the_file_holds_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / BACKUP_TOML_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    path.write_text("backup_interval_seconds = 2700.5\n")

    assert read_backup_settings(tmp_path).interval_seconds == 2700.5
