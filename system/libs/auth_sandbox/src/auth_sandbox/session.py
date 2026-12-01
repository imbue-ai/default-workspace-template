"""The sign-in session's start-up material, which the web client sends as one body and the service installs.

One key per sign-in: the web client makes ``K``, which is both the sandbox store's ``LATCHKEY_ENCRYPTION_KEY`` and
the key the credential travels to the workspace's machine under, so nothing in the sandbox re-encrypts. The session
carries ``K``, the machine's browser state already encrypted under ``K`` (or null), and the two settings the
browser's fingerprint is pinned from:

    {"latchkey_key": "<K>", "browser_state": "<base64>" | null, "fingerprint_seed": "<text>" | null,
     "timezone": "<IANA>" | null}

Installing it writes ``K`` to ``latchkey_key``, the state into the latchkey directory, and the settings to
``session_settings.json`` for the sign-in.
"""

import base64
import binascii
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from pydantic import Field, SecretBytes, SecretStr, ValidationError

from auth_sandbox.errors import MissingMaterialError, SessionError
from auth_sandbox.runtime_files import SandboxPaths, write_private_file

_LATCHKEY_KEY_FIELD: Final[str] = "latchkey_key"
_BROWSER_STATE_FIELD: Final[str] = "browser_state"
_FINGERPRINT_SEED_FIELD: Final[str] = "fingerprint_seed"
_TIMEZONE_FIELD: Final[str] = "timezone"
_LATCHKEY_KEY_BYTES: Final[int] = 32
_MAX_FINGERPRINT_SEED_LENGTH: Final[int] = 256
# An IANA zone name's shape ("UTC", "America/Argentina/Buenos_Aires", "Etc/GMT+5"); the value ends up in the
# browser launcher's environment, so nothing else is let through.
_TIMEZONE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*"
)


class SessionSettings(FrozenModel):
    """What the sign-in pins the browser's fingerprint from, kept by the service."""

    fingerprint_seed: str | None = Field(
        description="What stands for the workspace being signed in, which seeds the fingerprint"
    )
    timezone: str | None = Field(
        description="The user's IANA zone, which the browser reports in place of the region's"
    )


class SessionMaterial(FrozenModel):
    """The session a caller sent, parsed."""

    latchkey_key: SecretStr = Field(description="K: 32 random bytes, base64")
    browser_state: SecretBytes | None = Field(
        description="The workspace's browser state, encrypted under K, when the caller sent one"
    )
    settings: SessionSettings = Field(
        description="The fingerprint settings the sign-in reads"
    )


def _decode_base64(value: str, name: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as e:
        raise SessionError(f"the session's {name!r} is not base64") from e


def _optional_string(document: Mapping[str, object], name: str) -> str | None:
    value = document.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise SessionError(f"the session's {name!r} must be a string or null")
    return value


@pure
def parse_session(document: Mapping[str, object]) -> SessionMaterial:
    """Parse a session; a field it does not know is ignored, an optional field may be absent.

    Raises:
        SessionError: when the object is not that shape; the message never quotes the key or the state.
    """
    latchkey_key = document.get(_LATCHKEY_KEY_FIELD)
    if not isinstance(latchkey_key, str) or not latchkey_key:
        raise SessionError(
            f"the session's {_LATCHKEY_KEY_FIELD!r} must be a non-empty string"
        )
    if len(_decode_base64(latchkey_key, _LATCHKEY_KEY_FIELD)) != _LATCHKEY_KEY_BYTES:
        raise SessionError(
            f"the session's {_LATCHKEY_KEY_FIELD!r} must be {_LATCHKEY_KEY_BYTES} bytes"
        )
    encoded_state = _optional_string(document, _BROWSER_STATE_FIELD)
    browser_state = (
        None
        if encoded_state is None
        else SecretBytes(_decode_base64(encoded_state, _BROWSER_STATE_FIELD))
    )
    fingerprint_seed = _optional_string(document, _FINGERPRINT_SEED_FIELD)
    if (
        fingerprint_seed is not None
        and len(fingerprint_seed) > _MAX_FINGERPRINT_SEED_LENGTH
    ):
        raise SessionError(
            f"the session's {_FINGERPRINT_SEED_FIELD!r} is longer than {_MAX_FINGERPRINT_SEED_LENGTH} characters"
        )
    timezone = _optional_string(document, _TIMEZONE_FIELD)
    if timezone is not None and _TIMEZONE_PATTERN.fullmatch(timezone) is None:
        raise SessionError(
            f"the session's {_TIMEZONE_FIELD!r} is not an IANA zone name"
        )
    return SessionMaterial(
        latchkey_key=SecretStr(latchkey_key),
        browser_state=browser_state,
        settings=SessionSettings(fingerprint_seed=fingerprint_seed, timezone=timezone),
    )


def _installed_key(paths: SandboxPaths) -> str | None:
    try:
        return paths.latchkey_key_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None


def is_session_installed(paths: SandboxPaths) -> bool:
    """Whether a session is in place: the key is written last, so a key on disk means the rest is too."""
    return paths.latchkey_key_path.is_file()


def install_session(material: SessionMaterial, paths: SandboxPaths) -> None:
    """Write the browser state, the settings, and the key, in that order: a key on disk means the rest of the
    session is in place, and a sign-in is refused without it.

    A session replaces the one before it. A state the earlier one installed is removed when this one brings none,
    and a store an earlier sign-in left under another key is removed with that key, since nothing could open it.
    """
    paths.latchkey_directory.mkdir(parents=True, exist_ok=True)
    key = material.latchkey_key.get_secret_value()
    if _installed_key(paths) not in (None, key):
        paths.latchkey_credentials_store_path.unlink(missing_ok=True)
        paths.latchkey_data_format_version_path.unlink(missing_ok=True)
    if material.browser_state is None:
        paths.latchkey_browser_state_path.unlink(missing_ok=True)
    else:
        write_private_file(
            paths.latchkey_browser_state_path,
            material.browser_state.get_secret_value(),
        )
    write_private_file(
        paths.session_settings_path,
        material.settings.model_dump_json().encode("utf-8"),
    )
    write_private_file(paths.latchkey_key_path, (key + "\n").encode("utf-8"))


def read_session_settings(path: Path) -> SessionSettings:
    """The settings the service kept from the session.

    Raises:
        MissingMaterialError: when no session has been installed.
        SessionError: when the file is not the settings the service writes.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        raise MissingMaterialError(f"no session settings at {path}") from e
    except (OSError, UnicodeDecodeError) as e:
        raise SessionError(f"the session settings at {path} cannot be read") from e
    try:
        return SessionSettings.model_validate_json(text)
    except ValidationError as e:
        raise SessionError(
            f"the session settings at {path} are malformed: {e.error_count()} errors"
        ) from e
