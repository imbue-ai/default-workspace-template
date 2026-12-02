"""The workspace's backup settings in ``data/system/backup.toml``: how often the backup service starts a backup,
and whether a client checks the workspace's backups.

``backup.toml`` is a user-authored file, so a write is a careful text edit rather than a TOML re-render: every
other line (settings, comments, tables) is kept byte for byte. Only a top-level line of the key being set (one
before the first table header) is replaced; absent one, the key is inserted at the top of the file. The backup
service reads the file again when its modification time moves, and starts a backup then, so every write here
starts one.
"""

import math
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field

from workspace_backups.errors import InvalidBackupSettingsError

BACKUP_TOML_RELATIVE_PATH: Final[Path] = Path("data/system/backup.toml")
VERIFICATION_DISABLED_KEY: Final[str] = "verification_disabled"
INTERVAL_KEY: Final[str] = "backup_interval_seconds"

# How often the backup service starts a backup when ``backup.toml`` names no interval it takes.
DEFAULT_INTERVAL_SECONDS: Final[float] = 3600.0
SHORTEST_INTERVAL_SECONDS: Final[int] = 15 * 60
LONGEST_INTERVAL_SECONDS: Final[int] = 7 * 24 * 60 * 60


class BackupSettings(FrozenModel):
    """The backup settings a client reads and sets."""

    interval_seconds: float = Field(
        description="How often the backup service starts a backup, in seconds"
    )


def _read_root_table(path: Path) -> dict[str, object]:
    """The values of the ``backup.toml`` at ``path``; empty for a file that is absent or does not parse."""
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        logger.warning(
            "Could not read the backup settings in {}: {}; reading them as unset",
            path,
            e,
        )
        return {}


def _is_line_of_key(line: str, key: str) -> bool:
    return line.split("=", 1)[0].strip() == key


def render_backup_toml_with_root_key(
    existing_text: str, key: str, rendered_value: str
) -> str:
    """``backup.toml``'s text with the root table's ``key`` set, every other line kept as it is.

    Only the root table's own line of the key (one before the first ``[table]`` header) is replaced;
    the new line goes at the top so it always lands in the root table.
    """
    kept: list[str] = []
    is_in_root_table = True
    for line in existing_text.splitlines():
        if line.lstrip().startswith("["):
            is_in_root_table = False
        if is_in_root_table and _is_line_of_key(line, key):
            continue
        kept.append(line)
    body = "\n".join([f"{key} = {rendered_value}", *kept])
    return body if body.endswith("\n") else body + "\n"


def _write_root_key(workspace_root: Path, key: str, rendered_value: str) -> None:
    """Set one key, through a scratch file of its own so two clients writing at once never share one."""
    path = workspace_root / BACKUP_TOML_RELATIVE_PATH
    try:
        existing_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        existing_text = ""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, scratch = tempfile.mkstemp(
        dir=path.parent, prefix=".backup.toml.", suffix=".tmp"
    )
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(render_backup_toml_with_root_key(existing_text, key, rendered_value))
    os.replace(scratch, path)


def read_verification_disabled(workspace_root: Path) -> bool:
    """Whether the workspace's backup config turns verification off (absent or unreadable reads enabled)."""
    return (
        _read_root_table(workspace_root / BACKUP_TOML_RELATIVE_PATH).get(
            VERIFICATION_DISABLED_KEY
        )
        is True
    )


def write_verification_disabled(workspace_root: Path, is_disabled: bool) -> None:
    _write_root_key(
        workspace_root, VERIFICATION_DISABLED_KEY, "true" if is_disabled else "false"
    )


def read_interval_seconds(backup_toml_path: Path) -> float:
    """How often the backup service starts a backup, as the ``backup.toml`` at ``backup_toml_path`` says; the
    default for a file that names no positive, finite number."""
    raw = _read_root_table(backup_toml_path).get(INTERVAL_KEY)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return DEFAULT_INTERVAL_SECONDS
    if not math.isfinite(raw) or raw <= 0:
        return DEFAULT_INTERVAL_SECONDS
    return float(raw)


def read_backup_settings(workspace_root: Path) -> BackupSettings:
    return BackupSettings(
        interval_seconds=read_interval_seconds(
            workspace_root / BACKUP_TOML_RELATIVE_PATH
        )
    )


def write_backup_interval(workspace_root: Path, interval_seconds: int) -> None:
    """Set how often the backup service starts a backup. Raises InvalidBackupSettingsError for an interval out
    of range."""
    if not SHORTEST_INTERVAL_SECONDS <= interval_seconds <= LONGEST_INTERVAL_SECONDS:
        raise InvalidBackupSettingsError(
            f"interval_seconds must be from {SHORTEST_INTERVAL_SECONDS} to {LONGEST_INTERVAL_SECONDS}, "
            f"not {interval_seconds}"
        )
    _write_root_key(workspace_root, INTERVAL_KEY, str(interval_seconds))
