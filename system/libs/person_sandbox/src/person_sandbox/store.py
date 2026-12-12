"""Sealed JSON documents, one folder per person.

Layout under the app's data dir (nothing readable on disk):

    .key                              the app's master key (sealing.py)
    people/<person_key>/<name>.enc    one sealed JSON document

``person_key`` is ``owner`` for the workspace's owner and ``u-<hash of user id>`` for everyone else
(identity.py). No email, user id, name, recording or transcript is stored by this module.
"""

import json
import os
import shutil
import tempfile
from functools import cached_property
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel

from person_sandbox import sealing
from person_sandbox.errors import SealError
from person_sandbox.identity import Viewer
from person_sandbox.identity import check_safe_name

PEOPLE_DIR_NAME: Final[str] = "people"
SEALED_SUFFIX: Final[str] = ".enc"


class ImportOutcome(FrozenModel):
    """What ``import_plaintext`` did with one plaintext file."""

    sealed: bool
    already_sealed: bool
    verified: bool
    removed_source: bool


class LegacyReport(FrozenModel):
    """What ``seal_legacy_folders`` did across every person's folder. Lists folder names only, never contents."""

    sealed: int = 0
    already_sealed: int = 0
    removed_plaintext: int = 0
    unreadable: tuple[str, ...] = ()


def _key_of(person: Viewer | str) -> str:
    key = person.person_key if isinstance(person, Viewer) else person
    return check_safe_name(key, "person key")


def write_atomic(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` so a reader sees the old file or the new one, never a torn one. Mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        # Gone already after a successful replace; removes the partial file after a failed write.
        Path(temporary).unlink(missing_ok=True)


class PersonStore:
    """Each person's JSON documents, sealed with this app's key and label.

    ``app_label`` names the app and the format version (``"notes v1"``); it is part of every key, so
    change it only together with a re-seal. Every method takes the requester's ``Viewer`` (or, for
    migrations, a bare person key) and touches that person's folder alone.
    """

    def __init__(self, data_dir: Path, app_label: str) -> None:
        self.data_dir = data_dir
        self.app_label = sealing.check_app_label(app_label)
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.data_dir.chmod(0o700)
        self.people_dir.mkdir(exist_ok=True, mode=0o700)
        self.people_dir.chmod(0o700)

    @cached_property
    def _master(self) -> bytes:
        return sealing.load_or_create_master_key(self.data_dir)

    @property
    def people_dir(self) -> Path:
        return self.data_dir / PEOPLE_DIR_NAME

    def folder(self, person: Viewer | str) -> Path:
        return self.people_dir / _key_of(person)

    def path_of(self, person: Viewer | str, document: str) -> Path:
        return self.folder(person) / (check_safe_name(document, "document name") + SEALED_SUFFIX)

    # --- sealing raw values (for apps that keep their own files or database columns) ---

    def seal_bytes(self, person: Viewer | str, plaintext: bytes) -> bytes:
        return sealing.seal(self._master, self.app_label, _key_of(person), plaintext)

    def open_bytes(self, person: Viewer | str, sealed: bytes) -> bytes:
        return sealing.open_sealed(self._master, self.app_label, _key_of(person), sealed)

    def seal_text(self, person: Viewer | str, text: str) -> str:
        return sealing.seal_text(self._master, self.app_label, _key_of(person), text)

    def open_text(self, person: Viewer | str, stored: str) -> str:
        return sealing.open_text(self._master, self.app_label, _key_of(person), stored)

    # --- documents ---

    def read(self, person: Viewer | str, document: str, default: object = None) -> object:
        """The document's JSON value, or ``default`` when this person has none. SealError if it will not open."""
        path = self.path_of(person, document)
        try:
            sealed = path.read_bytes()
        except FileNotFoundError:
            return default
        plaintext = self.open_bytes(person, sealed)
        try:
            return json.loads(plaintext)
        except ValueError as error:
            raise SealError(f"document {document!r} opened but is not JSON") from error

    def write(self, person: Viewer | str, document: str, value: object) -> None:
        """Seal ``value`` (anything ``json.dumps`` takes) and replace the document atomically."""
        plaintext = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        write_atomic(self.path_of(person, document), self.seal_bytes(person, plaintext))

    def documents(self, person: Viewer | str) -> list[str]:
        """The names of this person's documents, sorted."""
        folder = self.folder(person)
        if not folder.is_dir():
            return []
        return sorted(p.name[: -len(SEALED_SUFFIX)] for p in folder.iterdir() if p.name.endswith(SEALED_SUFFIX))

    def delete(self, person: Viewer | str, document: str) -> bool:
        """Remove one document; whether it existed."""
        path = self.path_of(person, document)
        if not path.exists():
            return False
        path.unlink()
        return True

    def delete_person(self, person: Viewer | str) -> bool:
        """Remove everything this person has in the app ("delete my data"); whether there was anything."""
        folder = self.folder(person)
        if not folder.exists():
            return False
        shutil.rmtree(folder)
        return True

    def person_keys(self) -> list[str]:
        """Every person folder's name (hashes, never identities): for counts and migrations, not for reading."""
        if not self.people_dir.is_dir():
            return []
        return sorted(p.name for p in self.people_dir.iterdir() if p.is_dir())

    # --- migration of data an earlier version kept in the clear ---

    def import_plaintext(
        self, person: Viewer | str, document: str, source: Path, *, remove_source: bool = False
    ) -> ImportOutcome:
        """Seal the JSON in ``source`` as this person's ``document``, then read it back to verify.

        An existing sealed document is never overwritten (the plaintext is the older copy). The source is
        removed only when ``remove_source`` is set and the sealed copy was verified: keep it until a backup
        exists and the app has been checked, then run again with ``remove_source=True``.
        Raises ValueError (json) if the source is not JSON; nothing is changed then.
        """
        value = json.loads(source.read_text("utf-8"))
        already = self.path_of(person, document).exists()
        if not already:
            self.write(person, document, value)
        verified = self.read(person, document) == value
        removed = False
        if remove_source and verified:
            source.unlink()
            removed = True
        return ImportOutcome(sealed=not already, already_sealed=already, verified=verified, removed_source=removed)

    def seal_legacy_folders(
        self, legacy_file_name: str, document: str, *, remove_plaintext: bool = False
    ) -> LegacyReport:
        """``import_plaintext`` for every ``people/<person_key>/<legacy_file_name>`` an earlier version left.

        For apps that already filed people by hashed key but stored plaintext JSON. A file that is not JSON is
        listed in ``unreadable`` by folder name and left alone.
        """
        sealed = already = removed = 0
        unreadable: list[str] = []
        for key in self.person_keys():
            source = self.people_dir / key / legacy_file_name
            if not source.is_file():
                continue
            try:
                outcome = self.import_plaintext(key, document, source, remove_source=remove_plaintext)
            except ValueError:
                unreadable.append(key)
                continue
            sealed += outcome.sealed
            already += outcome.already_sealed
            removed += outcome.removed_source
        return LegacyReport(
            sealed=sealed, already_sealed=already, removed_plaintext=removed, unreadable=tuple(unreadable)
        )
