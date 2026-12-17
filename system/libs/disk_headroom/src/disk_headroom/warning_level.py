"""When the workspace is short of disk space: what it can still write, against the level the user picked.

The level is the resource gauge's ("Warn when disk space left falls to N GB"), which the shell keeps in its
settings file. Everything that tells the user the disk is short of space judges it here, by the space left and
never by the share used: 10% of a large disk is plenty and 10% of a small one is not, and on a disk the workspace
shares with the rest of a machine (a docker container's) the share used is mostly what else the machine holds.
"""

import json
from enum import Enum
from pathlib import Path
from typing import Final

GIB: Final[int] = 1024**3
# The least and most disk space left the user can pick as the warning level, in GB.
MIN_DISK_WARNING_FREE_GB: Final[float] = 0.5
MAX_DISK_WARNING_FREE_GB: Final[float] = 500.0
DEFAULT_DISK_WARNING_FREE_GB: Final[float] = 5.0
# A disk with this share of its warning level left is critical: writes are about to fail.
DISK_CRITICAL_FACTOR: Final[float] = 0.2
# The shell's resource gauge settings, relative to the workspace root, and the format version it writes.
RESOURCE_GAUGE_SETTINGS_PATH: Final[Path] = Path(
    "data/.state/system_interface/resource_gauge.json"
)
RESOURCE_GAUGE_SETTINGS_VERSION: Final[int] = 1
_DISK_LEVEL_KEY: Final[str] = "disk_warning_free_gb"


class DiskShortage(Enum):
    """How short of space the disk is, the worse last."""

    LOW = "LOW"
    CRITICAL = "CRITICAL"


def find_disk_shortage(free_bytes: int, level_gb: float) -> DiskShortage | None:
    """How short of space a disk with ``free_bytes`` left is at a warning level of ``level_gb``; None when it is not."""
    level_bytes = level_gb * GIB
    if free_bytes <= level_bytes * DISK_CRITICAL_FACTOR:
        return DiskShortage.CRITICAL
    if free_bytes <= level_bytes:
        return DiskShortage.LOW
    return None


def format_gigabytes(byte_count: int) -> str:
    """A byte count as GB the way the gauge says it: one decimal under 10, none from there."""
    gigabytes = byte_count / GIB
    return f"{gigabytes:.0f} GB" if gigabytes >= 10 else f"{gigabytes:.1f} GB"


def read_disk_warning_level_gb(settings_path: Path) -> float | None:
    """The disk warning level the gauge's settings at ``settings_path`` hold, None when the user turned it off.

    A file that is missing, unreadable, of another version or holding no valid level reads as the default. Only
    the shell writes this file, and a level it wrote reads back as written; a hand-edited file can read differently
    here than in the shell, which coerces a level such as ``"12"`` and drops the whole file over any invalid field.
    """
    try:
        document = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_DISK_WARNING_FREE_GB
    if (
        not isinstance(document, dict)
        or document.get("version") != RESOURCE_GAUGE_SETTINGS_VERSION
    ):
        return DEFAULT_DISK_WARNING_FREE_GB
    if _DISK_LEVEL_KEY not in document:
        return DEFAULT_DISK_WARNING_FREE_GB
    level = document[_DISK_LEVEL_KEY]
    if level is None:
        return None
    is_number = isinstance(level, (int, float)) and not isinstance(level, bool)
    if (
        not is_number
        or not MIN_DISK_WARNING_FREE_GB <= level <= MAX_DISK_WARNING_FREE_GB
    ):
        return DEFAULT_DISK_WARNING_FREE_GB
    return float(level)
