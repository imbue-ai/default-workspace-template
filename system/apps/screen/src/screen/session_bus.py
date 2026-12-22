"""The configuration the XFCE session's D-Bus bus runs with (``dbus-run-session --config-file``): the system's
session bus configuration, listening also at the Screen's fixed session bus address."""

from typing import Final

from imbue.imbue_common.pure import pure
from screen.primitives import SESSION_BUS_ADDRESS

SYSTEM_SESSION_BUS_CONF_PATH: Final[str] = "/usr/share/dbus-1/session.conf"


@pure
def render_session_bus_conf() -> str:
    """Listening addresses accumulate across includes, so the bus keeps the system's own (a random socket under
    ``/tmp``) beside this one; the address the bus reports lists the last ``<listen>`` first."""
    return (
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"\n'
        ' "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
        "<busconfig>\n"
        f"  <include>{SYSTEM_SESSION_BUS_CONF_PATH}</include>\n"
        f"  <listen>{SESSION_BUS_ADDRESS}</listen>\n"
        "</busconfig>\n"
    )
