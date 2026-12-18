"""The inbox's tunable values, read from ``settings.toml`` in its data directory.

The file is optional and written only by the user or an agent. It is read again whenever it changes, so a change
needs no restart. A value missing, of the wrong type or out of range falls back to its default, and a file that does
not parse falls back to every default; each is logged once per change of the file.
"""

import threading
import tomllib
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import ConfigDict
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import ValidationError

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel

# The longest retention a setting may give, so a sweep's arithmetic on times never leaves the date range.
MAX_RETENTION_DAYS: Final[float] = 36500


class InboxSettings(FrozenModel):
    """The inbox's tunable values; the contract's sizes are not among them, since senders trim to those."""

    model_config = ConfigDict(strict=True)

    viewed_retention_days: float = Field(
        default=7,
        gt=0,
        le=MAX_RETENTION_DAYS,
        allow_inf_nan=False,
        description="Days a viewed entry is kept after it was viewed",
    )
    unviewed_retention_days: float = Field(
        default=30,
        gt=0,
        le=MAX_RETENTION_DAYS,
        allow_inf_nan=False,
        description="Days an unviewed entry is kept after it was stored",
    )
    early_report_retention_days: float = Field(
        default=30,
        gt=0,
        le=MAX_RETENTION_DAYS,
        allow_inf_nan=False,
        description="Days a chat read, a view of an id not held and a dismissal are kept after last reported",
    )
    daily_add_cap: int = Field(default=500, ge=1, description="New entries admitted in any 24 hours")
    chat_reads_kept: int = Field(default=1000, ge=1, description="Chats whose latest read is kept, newest first")
    early_reports_kept: int = Field(
        default=5000, ge=1, description="Remembered views and dismissals kept, the most recently reported first"
    )


# What identifies one version of the file: its modification time and size, or None when there is no file.
_FileSignature = tuple[int, int] | None


def _read_settings_file(path: Path) -> InboxSettings:
    try:
        values = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        logger.warning("Using the default inbox settings: {} cannot be read ({})", path, e)
        return InboxSettings()
    valid_values: dict[str, object] = {}
    for name, value in values.items():
        if name not in InboxSettings.model_fields:
            logger.warning("Ignoring the unknown inbox setting {} in {}", name, path)
            continue
        try:
            InboxSettings.model_validate({name: value})
        except ValidationError:
            logger.warning(
                "Using the default of the inbox setting {}: the value in {} is of the wrong type or out of range",
                name,
                path,
            )
            continue
        valid_values[name] = value
    return InboxSettings.model_validate(valid_values)


class SettingsFile(MutableModel):
    """The settings file, read again only when its modification time or size changes."""

    path: Path = Field(frozen=True, description="Where the settings file is, whether or not it exists")
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _signature: _FileSignature = PrivateAttr(default=None)
    _settings: InboxSettings = PrivateAttr(default_factory=InboxSettings)

    def current(self) -> InboxSettings:
        with self._lock:
            signature = self._read_signature()
            if signature != self._signature:
                self._settings = InboxSettings() if signature is None else _read_settings_file(self.path)
                self._signature = signature
            return self._settings

    def _read_signature(self) -> _FileSignature:
        try:
            status = self.path.stat()
        except FileNotFoundError:
            return None
        return (status.st_mtime_ns, status.st_size)
