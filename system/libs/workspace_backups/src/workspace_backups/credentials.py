"""The credentials a workspace backs up with, as the ``restic.env`` in place holds them."""

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from host_backup.config import RESTIC_ENV_PATH, parse_restic_env_file
from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field

from workspace_backups.errors import BackupsNotConfiguredError

_REDACTED: Final[str] = "[redacted]"
_DETAIL_MAX_CHARS: Final[int] = 600


class ResticCredentials(FrozenModel):
    """The variables restic is run with, and a digest that changes when they do."""

    env_values: dict[str, str] = Field(description="The variables of restic.env")
    digest: str = Field(description="The SHA-256, in hex, of the text of restic.env")


def read_restic_credentials(workspace_root: Path) -> ResticCredentials:
    """The credentials in use. Raises BackupsNotConfiguredError when no ``restic.env`` is in place, and when the
    one in place cannot be read. A byte of the file that is no valid UTF-8 is read as U+FFFD, as the backup
    state reads it, and restic then says what it makes of the value."""
    env_path = workspace_root / RESTIC_ENV_PATH
    try:
        env_text = env_path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise BackupsNotConfiguredError() from None
    except OSError as e:
        logger.warning(
            "Could not read the backup credentials in {}: {}; taking backups as not set up",
            env_path,
            e,
        )
        raise BackupsNotConfiguredError() from e
    return ResticCredentials(
        env_values=parse_restic_env_file(env_text),
        digest=hashlib.sha256(env_text.encode("utf-8")).hexdigest(),
    )


def strike_credentials(text: str, env_values: Mapping[str, str]) -> str:
    """``text`` with every value of the credentials struck out."""
    redacted = text
    for value in sorted(
        {value for value in env_values.values() if value}, key=len, reverse=True
    ):
        redacted = redacted.replace(value, _REDACTED)
    return redacted


def without_credentials(text: str, env_values: Mapping[str, str]) -> str:
    """Words restic or the backup service said, with every value of the credentials struck out, cut to their
    last few lines."""
    return strike_credentials(text, env_values).strip()[-_DETAIL_MAX_CHARS:]
