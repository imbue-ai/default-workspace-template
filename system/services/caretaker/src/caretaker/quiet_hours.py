"""Quiet hours: the hours of the day the workspace does things on its own.

They are the hours an automatic update may start in, which the workspace's update settings hold
(``workspace_update_control.settings``): the account's, unless the workspace has hours of its own.
The nightly check starts harden passes only inside them. Like those settings, everything here acts
on the workspace whose root is the current directory.
"""

from datetime import datetime
from datetime import timedelta
from datetime import timezone
from datetime import tzinfo
from typing import Final

from pydantic import Field

from caretaker.errors import QuietHoursError
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from workspace_update_control.settings import InvalidUpdateSettingsError
from workspace_update_control.settings import read_update_settings
from workspace_update_control.settings import read_user_zone
from workspace_update_control.settings import take_update_settings

# The hours in force in a workspace no client has written settings to: the account's default.
DEFAULT_START_HOUR: Final[int] = 2
DEFAULT_END_HOUR: Final[int] = 5
_HOURS_PER_DAY: Final[int] = 24


class QuietHours(FrozenModel):
    """The hours in force, in the user's own time."""

    start_hour: int = Field(ge=0, le=23, description="The hour of the day they open")
    end_hour: int = Field(ge=0, le=23, description="The hour of the day they close, which may be past midnight")
    timezone_name: str = Field(description="The timezone the hours are read in, as the workspace records it")
    is_own: bool = Field(description="Whether they are this workspace's own hours and not the account's")
    is_updating_itself: bool = Field(
        description="Whether the workspace's automatic updates start in these hours too: its own answer, else the "
        "account's; false while no client has written its settings"
    )

    @property
    def start_text(self) -> str:
        """The opening hour as a routine's time of day spells it."""
        return f"{self.start_hour:02d}:00"


def read_quiet_hours() -> QuietHours:
    """The hours in force: the workspace's own when it has them, else the account's, else the default."""
    settings = read_update_settings()
    zone = read_user_zone()
    timezone_name = getattr(zone, "key", "UTC")
    if settings is None:
        return QuietHours(
            start_hour=DEFAULT_START_HOUR,
            end_hour=DEFAULT_END_HOUR,
            timezone_name=timezone_name,
            is_own=False,
            is_updating_itself=False,
        )
    start_hour, end_hour = settings.window_hours
    return QuietHours(
        start_hour=start_hour,
        end_hour=end_hour,
        timezone_name=timezone_name,
        is_own=settings.window_start_hour_here is not None and settings.window_end_hour_here is not None,
        is_updating_itself=settings.is_arming_enabled,
    )


@pure
def is_hour_inside(quiet_hours: QuietHours, hour: int) -> bool:
    """Whether an hour of the day falls inside the hours, which may cross midnight."""
    length = (quiet_hours.end_hour - quiet_hours.start_hour) % _HOURS_PER_DAY
    return (hour - quiet_hours.start_hour) % _HOURS_PER_DAY < length


def is_inside(quiet_hours: QuietHours, now: datetime) -> bool:
    """Whether ``now`` falls inside the hours, read in the timezone the workspace records for its user."""
    return is_hour_inside(quiet_hours, now.astimezone(read_user_zone()).hour)


@pure
def closing_after(quiet_hours: QuietHours, moment: datetime, zone: tzinfo) -> datetime:
    """When the quiet hours next close after ``moment``, read in ``zone``."""
    local = moment.astimezone(zone)
    close = local.replace(hour=quiet_hours.end_hour, minute=0, second=0, microsecond=0)
    if close <= local:
        close += timedelta(days=1)
    return close.astimezone(timezone.utc)


def close_of_current(quiet_hours: QuietHours, now: datetime) -> datetime | None:
    """When the quiet hours ``now`` falls inside close; None when it falls outside them."""
    if not is_inside(quiet_hours, now):
        return None
    return closing_after(quiet_hours, now, read_user_zone())


def set_own_hours(start_hour: int, end_hour: int) -> QuietHours:
    """Give this workspace hours of its own, leaving the account's settings and its answer on updating itself as
    they are; answers the hours now in force. The workspace's automatic updates, when it has them on, follow them
    too. Raises QuietHoursError when the hours cannot be a range of the day, or when no client has written the
    workspace's settings yet, since there is then nothing to keep.
    """
    stored = read_update_settings()
    if stored is None:
        raise QuietHoursError(
            "This workspace has no update settings yet, so its quiet hours cannot be changed from here; "
            "they can be set in Imbue Studio's settings."
        )
    try:
        take_update_settings(
            {
                **stored.document(),
                "window_start_hour_here": start_hour,
                "window_end_hour_here": end_hour,
            }
        )
    except InvalidUpdateSettingsError as e:
        raise QuietHoursError(str(e)) from e
    return read_quiet_hours()
