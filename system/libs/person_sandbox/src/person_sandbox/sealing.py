"""Encryption at rest: one app-held master key, a key per person per app, AES-256-GCM bound to the person.

The app holds one 32-byte master key at ``DATA_DIR/.key`` (mode 0600, made once). Each person's data
is sealed under a key derived from it with HKDF-SHA256, ``info = "<app_label>:<person_key>"``, so the
same master key used by two labels gives unrelated keys and one app's ciphertext does not open in
another. The person key is also bound in as AES-GCM associated data, so a sealed file copied into
someone else's folder will not open there.

Two formats, both versioned:
- a sealed document (``seal``/``open_sealed``): the JSON record ``{"v": 1, "nonce": b64, "data": b64}``;
- a sealed text value for a database column (``seal_text``/``open_text``): ``"enc1:" + b64(nonce + ct)``,
  ``open_text`` refuses a value without the prefix; migrations test ``is_sealed_text`` explicitly.

This is app-held encryption: the key sits beside the data and travels in the same backup. Records
are not readable by accident, and agents never open them, but whoever holds both could deliberately
decrypt them.
"""

import base64
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import MasterKeyError
from person_sandbox.errors import SealError
from person_sandbox.identity import check_safe_name

KEY_FILE_NAME: Final[str] = ".key"
KEY_BYTES: Final[int] = 32
NONCE_BYTES: Final[int] = 12
RECORD_VERSION: Final[int] = 1
TEXT_PREFIX: Final[str] = "enc1:"


def check_app_label(app_label: str) -> str:
    """The label back if usable: non-empty, printable, no ':' (the separator before the person key)."""
    if not app_label or not app_label.isprintable() or ":" in app_label:
        raise InvalidNameError(f"app label {app_label!r} must be non-empty, printable, and contain no ':'")
    return app_label


def _read_key(path: Path) -> bytes:
    key = path.read_bytes()
    if len(key) != KEY_BYTES:
        raise MasterKeyError(f"{path} is not a {KEY_BYTES}-byte key")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        path.chmod(0o600)
    return key


def load_or_create_master_key(data_dir: Path) -> bytes:
    """The app's master key at ``data_dir/.key``, made once with mode 0600.

    Safe against two processes starting at once: the key is written in full to a private temporary
    file and then hard-linked into place, which fails if another process got there first, in which
    case that process's key is read. A reader never sees a half-written key.
    """
    path = data_dir / KEY_FILE_NAME
    if path.exists():
        return _read_key(path)
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=data_dir, prefix=".key-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(os.urandom(KEY_BYTES))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
    finally:
        os.unlink(temporary)
    return _read_key(path)


def derive_person_key(master: bytes, app_label: str, person: str) -> bytes:
    """The AES key for one person in one app."""
    info = f"{check_app_label(app_label)}:{check_safe_name(person, 'person key')}".encode("utf-8")
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=info).derive(master)


def seal(master: bytes, app_label: str, person: str, plaintext: bytes) -> bytes:
    """One person's bytes as a storable record."""
    nonce = os.urandom(NONCE_BYTES)
    data = AESGCM(derive_person_key(master, app_label, person)).encrypt(nonce, plaintext, person.encode("utf-8"))
    record = {"v": RECORD_VERSION, "nonce": base64.b64encode(nonce).decode(), "data": base64.b64encode(data).decode()}
    return json.dumps(record).encode("utf-8")


def open_sealed(master: bytes, app_label: str, person: str, sealed: bytes) -> bytes:
    """The bytes back from a record made by ``seal`` for this app and this person; SealError otherwise."""
    key = derive_person_key(master, app_label, person)
    try:
        record = json.loads(sealed)
        if not isinstance(record, dict) or record.get("v") != RECORD_VERSION:
            raise SealError("not a sealed record of a known version")
        nonce = base64.b64decode(record["nonce"], validate=True)
        data = base64.b64decode(record["data"], validate=True)
        return AESGCM(key).decrypt(nonce, data, person.encode("utf-8"))
    except (InvalidTag, ValueError, KeyError, TypeError) as error:
        raise SealError("sealed data could not be opened") from error


def is_sealed_text(value: str) -> bool:
    """Whether a stored text value is already ciphertext (for migrations)."""
    return value.startswith(TEXT_PREFIX)


def seal_text(master: bytes, app_label: str, person: str, text: str) -> str:
    """One person's text as a storable string for a database column: 'enc1:' + base64(nonce + ciphertext)."""
    nonce = os.urandom(NONCE_BYTES)
    data = AESGCM(derive_person_key(master, app_label, person)).encrypt(
        nonce, text.encode("utf-8"), person.encode("utf-8")
    )
    return TEXT_PREFIX + base64.b64encode(nonce + data).decode()


def open_text(master: bytes, app_label: str, person: str, stored: str) -> str:
    """The text back from ``seal_text``. A value without the prefix is refused, not passed through."""
    if not is_sealed_text(stored):
        raise SealError("value is not sealed text")
    key = derive_person_key(master, app_label, person)
    try:
        raw = base64.b64decode(stored[len(TEXT_PREFIX) :], validate=True)
        if len(raw) <= NONCE_BYTES:
            raise SealError("sealed text is too short")
        plain = AESGCM(key).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], person.encode("utf-8"))
        return plain.decode("utf-8")
    except (InvalidTag, ValueError) as error:
        raise SealError("sealed text could not be opened") from error
