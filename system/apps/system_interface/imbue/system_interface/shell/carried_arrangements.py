"""Carried arrangements: ``carried_arrangements.json``, each person's arrangement of the desktops another workspace
brought in (``workspace_layout.desktop_import``), kept for the browsers of theirs that have not arrived yet and
dropped once the client retention period has passed since the import."""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime
from pydantic import Field
from workspace_layout.desktop_import import CarriedArrangement
from workspace_layout.primitives import ParticipantKey

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

CARRIED_ARRANGEMENTS_FILENAME: Final[str] = "carried_arrangements.json"
CARRIED_ARRANGEMENTS_FILE_VERSION: Final[int] = 1


class CarriedArrangementsDocument(FrozenModel):
    """The whole of ``carried_arrangements.json``."""

    version: int = Field(description="The file format version")
    carried_until: AwareDatetime = Field(description="When the arrangements stop being handed to new browsers")
    arrangements: tuple[CarriedArrangement, ...] = Field(description="Each person's arrangement, at most one each")


@pure
def arrangement_of_participant(
    arrangements: Sequence[CarriedArrangement], participant: ParticipantKey
) -> CarriedArrangement | None:
    return next((arrangement for arrangement in arrangements if arrangement.participant == participant), None)


class CarriedArrangementStore(MutableModel):
    """Reads and writes ``carried_arrangements.json`` under the shell's state lock."""

    state_directory: Path = Field(frozen=True, description="The shell's state directory")

    def _path(self) -> Path:
        return self.state_directory / CARRIED_ARRANGEMENTS_FILENAME

    def _read_unlocked(self) -> CarriedArrangementsDocument | None:
        return parse_versioned_document(
            read_json_object(self._path()),
            CarriedArrangementsDocument,
            CARRIED_ARRANGEMENTS_FILE_VERSION,
            self._path(),
        )

    def replace(self, arrangements: Sequence[CarriedArrangement], carried_until: datetime) -> None:
        """Keep ``arrangements`` until ``carried_until``, in place of any an earlier import left."""
        document = CarriedArrangementsDocument(
            version=CARRIED_ARRANGEMENTS_FILE_VERSION, carried_until=carried_until, arrangements=tuple(arrangements)
        )
        with STATE_FILES_LOCK:
            write_json_atomic(self._path(), document.model_dump(mode="json"))

    def list_current(self, now: datetime) -> tuple[CarriedArrangement, ...]:
        """The arrangements still carried at ``now``; none once their time has passed or when there are none."""
        with STATE_FILES_LOCK:
            document = self._read_unlocked()
        if document is None or document.carried_until <= now:
            return ()
        return document.arrangements

    def delete_if_expired(self, now: datetime) -> bool:
        """Remove the file once its arrangements are no longer carried (or it cannot be read); answers whether it
        went."""
        with STATE_FILES_LOCK:
            if not self._path().is_file():
                return False
            document = self._read_unlocked()
            if document is not None and document.carried_until > now:
                return False
            self._path().unlink()
        return True
