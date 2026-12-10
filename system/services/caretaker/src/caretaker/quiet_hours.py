"""Quiet hours: the hours of the day the workspace does things on its own.

They are the hours an automatic update may start in, which the workspace's update settings hold
(``workspace_update_control.settings``): the account's, unless the workspace has hours of its own.
The nightly check starts harden passes only inside them. Like those settings, everything here acts
on the workspace whose root is the current directory.
"""

from datetime import datetime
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
            start_hour=DEFAULT_START_HOUR, end_hour=DEFAULT_END_HOUR, timezone_name=timezone_name, is_own=False
        )
    start_hour, end_hour = settings.window_hours
    return QuietHours(
        start_hour=start_hour,
        end_hour=end_hour,
        timezone_name=timezone_name,
        is_own=settings.window_start_hour_here is not None and settings.window_end_hour_here is not None,
    )


@pure
def is_hour_inside(quiet_hours: QuietHours, hour: int) -> bool:
    """Whether an hour of the day falls inside the hours, which may cross midnight."""
    length = (quiet_hours.end_hour - quiet_hours.start_hour) % _HOURS_PER_DAY
    return (hour - quiet_hours.start_hour) % _HOURS_PER_DAY < length


def is_inside(quiet_hours: QuietHours, now: datetime) -> bool:
    """Whether ``now`` falls inside the hours, read in the timezone the workspace records for its user."""
    return is_hour_inside(quiet_hours, now.astimezone(read_user_zone()).hour)


def set_own_hours(start_hour: int, end_hour: int) -> QuietHours:
    """Give this workspace hours of its own, leaving the account's settings as they are; answers the hours now
    in force.

    The workspace's updates follow them too. A workspace that updates itself is also given its own answer
    saying so, which is what Imbue Studio stores for "Custom quiet hours": Studio shows a workspace's own hours
    only beside its own answer, and without one would show the account's hours over a workspace running on
    these. Raises QuietHoursError when the hours cannot be a range of the day, or when no client has written
    the workspace's settings yet, since there is then nothing to keep.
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
                "is_auto_update_enabled_here": True
                if stored.is_arming_enabled
                else stored.is_auto_update_enabled_here,
                "window_start_hour_here": start_hour,
                "window_end_hour_here": end_hour,
            }
        )
    except InvalidUpdateSettingsError as e:
        raise QuietHoursError(str(e)) from e
    return read_quiet_hours()
