from pathlib import Path

import pytest

from inbox_app.settings import InboxSettings
from inbox_app.settings import SettingsFile


def _warnings(log_lines: list[str]) -> list[str]:
    return [line for line in log_lines if line.startswith("WARNING ")]


def test_settings_without_a_file_are_the_defaults(tmp_path: Path, log_lines: list[str]) -> None:
    settings = SettingsFile(path=tmp_path / "settings.toml").current()
    assert settings == InboxSettings(
        viewed_retention_days=7,
        unviewed_retention_days=30,
        early_report_retention_days=30,
        daily_add_cap=500,
        chat_reads_kept=1000,
        early_reports_kept=5000,
    )
    assert _warnings(log_lines) == []


def test_settings_read_a_value_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_add_cap = 10\nviewed_retention_days = 1.5\n")
    settings = SettingsFile(path=path).current()
    assert settings.daily_add_cap == 10
    assert settings.viewed_retention_days == 1.5
    assert settings.unviewed_retention_days == 30


def test_settings_fall_back_to_the_default_for_a_value_out_of_range_and_warn(
    tmp_path: Path, log_lines: list[str]
) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_add_cap = -1\nchat_reads_kept = 5\n")
    settings = SettingsFile(path=path).current()
    assert settings.daily_add_cap == 500
    # The other value still applies.
    assert settings.chat_reads_kept == 5
    assert any("daily_add_cap" in line for line in _warnings(log_lines))


RETENTION_SETTING_NAMES = ("viewed_retention_days", "unviewed_retention_days", "early_report_retention_days")


@pytest.mark.parametrize("name", RETENTION_SETTING_NAMES)
@pytest.mark.parametrize("value", ["inf", "nan", "1e12"])
def test_settings_fall_back_to_the_default_for_a_retention_that_is_not_finite_or_too_long(
    tmp_path: Path, log_lines: list[str], name: str, value: str
) -> None:
    path = tmp_path / "settings.toml"
    path.write_text(f"{name} = {value}\n")
    assert SettingsFile(path=path).current() == InboxSettings()
    assert any(name in line for line in _warnings(log_lines))


@pytest.mark.parametrize("name", RETENTION_SETTING_NAMES)
def test_settings_admit_a_retention_of_100_years(tmp_path: Path, log_lines: list[str], name: str) -> None:
    path = tmp_path / "settings.toml"
    path.write_text(f"{name} = 36500\n")
    assert getattr(SettingsFile(path=path).current(), name) == 36500
    assert _warnings(log_lines) == []


def test_settings_fall_back_to_the_default_for_a_value_of_the_wrong_type(tmp_path: Path, log_lines: list[str]) -> None:
    path = tmp_path / "settings.toml"
    path.write_text('daily_add_cap = "10"\n')
    assert SettingsFile(path=path).current().daily_add_cap == 500
    assert any("daily_add_cap" in line for line in _warnings(log_lines))


def test_settings_fall_back_to_the_defaults_for_a_file_that_does_not_parse_and_warn(
    tmp_path: Path, log_lines: list[str]
) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_add_cap = = 10\n")
    assert SettingsFile(path=path).current() == InboxSettings()
    assert len(_warnings(log_lines)) == 1


def test_settings_warn_once_per_change_of_the_file(tmp_path: Path, log_lines: list[str]) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_add_cap = = 10\n")
    settings_file = SettingsFile(path=path)
    settings_file.current()
    settings_file.current()
    assert len(_warnings(log_lines)) == 1


def test_settings_reread_sees_a_change_of_the_file(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_add_cap = 10\n")
    settings_file = SettingsFile(path=path)
    assert settings_file.current().daily_add_cap == 10
    path.write_text("daily_add_cap = 200\n")
    assert settings_file.current().daily_add_cap == 200
    path.unlink()
    assert settings_file.current().daily_add_cap == 500
