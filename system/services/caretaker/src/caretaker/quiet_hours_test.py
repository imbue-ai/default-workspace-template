from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest

from caretaker.errors import QuietHoursError
from caretaker.quiet_hours import QuietHours
from caretaker.quiet_hours import is_inside
from caretaker.quiet_hours import read_quiet_hours
from caretaker.quiet_hours import set_own_hours
from workspace_update_control.protocol import USER_TIMEZONE_FILE_PATH
from workspace_update_control.settings import read_update_settings
from workspace_update_control.settings import take_update_settings
from workspace_update_control.testing import the_accounts_settings
from workspace_update_control.testing import update_settings_document


def _record_timezone(name: str) -> None:
    path = Path(USER_TIMEZONE_FILE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{name}\n")


def test_a_workspace_no_client_has_written_to_has_the_default_hours(caretaker_workspace: Path) -> None:
    assert read_quiet_hours() == QuietHours(start_hour=2, end_hour=5, timezone_name="UTC", is_own=False)


def test_the_workspaces_own_hours_win_over_the_accounts(caretaker_workspace: Path) -> None:
    take_update_settings(update_settings_document(window_start_hour=1, window_end_hour=4))
    assert (read_quiet_hours().start_hour, read_quiet_hours().is_own) == (1, False)

    take_update_settings(update_settings_document(window_start_hour_here=22, window_end_hour_here=23))

    own = read_quiet_hours()
    assert (own.start_hour, own.end_hour, own.is_own, own.start_text) == (22, 23, True, "22:00")


def test_hours_are_read_in_the_timezone_the_workspace_records(caretaker_workspace: Path) -> None:
    _record_timezone("America/Los_Angeles")
    quiet_hours = read_quiet_hours()
    assert quiet_hours.timezone_name == "America/Los_Angeles"

    # 11:30 UTC in December is 03:30 in Los Angeles, inside 02:00 to 05:00 there and far outside it in UTC.
    assert is_inside(quiet_hours, datetime(2026, 12, 10, 11, 30, tzinfo=timezone.utc))
    assert not is_inside(quiet_hours, datetime(2026, 12, 10, 3, 30, tzinfo=timezone.utc))


@pytest.mark.parametrize(
    ("hour", "is_expected_inside"),
    [(21, False), (22, True), (23, True), (0, True), (3, True), (4, False), (12, False)],
)
def test_hours_that_cross_midnight_hold_both_sides_of_it(
    caretaker_workspace: Path, hour: int, is_expected_inside: bool
) -> None:
    quiet_hours = QuietHours(start_hour=22, end_hour=4, timezone_name="UTC", is_own=True)

    assert is_inside(quiet_hours, datetime(2026, 12, 10, hour, 15, tzinfo=timezone.utc)) is is_expected_inside


def test_setting_the_workspaces_own_hours_leaves_the_accounts_settings_alone(caretaker_workspace: Path) -> None:
    take_update_settings(
        update_settings_document(window_start_hour=1, window_end_hour=4, is_auto_update_enabled=False)
    )
    before = read_update_settings()
    assert before is not None

    in_force = set_own_hours(20, 23)

    after = read_update_settings()
    assert after is not None
    assert (in_force.start_hour, in_force.end_hour, in_force.is_own) == (20, 23, True)
    # A workspace that does not update itself keeps having no answer of its own on that.
    assert after == before._replace(window_start_hour_here=20, window_end_hour_here=23)
    # A client that writes the account's settings afterwards does not wipe them.
    take_update_settings(the_accounts_settings(window_start_hour=6, window_end_hour=7))
    assert read_quiet_hours().start_hour == 20


def test_a_workspace_that_updates_itself_gets_its_own_answer_with_its_own_hours(caretaker_workspace: Path) -> None:
    # Imbue Studio shows a workspace's own hours only beside its own answer on updating itself.
    take_update_settings(update_settings_document(is_auto_update_enabled=True))

    set_own_hours(20, 23)

    after = read_update_settings()
    assert after is not None
    assert (after.is_auto_update_enabled_here, after.window_hours) == (True, (20, 23))
    # The account turning its updates off later no longer speaks for this workspace's hours or its answer.
    take_update_settings(the_accounts_settings(is_auto_update_enabled=False))
    assert read_quiet_hours().start_hour == 20


def test_hours_that_cannot_be_a_range_are_refused_and_nothing_is_stored(caretaker_workspace: Path) -> None:
    with pytest.raises(QuietHoursError, match="no update settings yet"):
        set_own_hours(20, 23)

    take_update_settings(update_settings_document())
    with pytest.raises(QuietHoursError, match="differ"):
        set_own_hours(3, 3)
    assert not read_quiet_hours().is_own
