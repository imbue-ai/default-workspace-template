"""Carried arrangements: ``carried_arrangements.json``, each person's arrangement of the desktops another workspace
brought in (``workspace_layout.desktop_import``), kept until one browser of theirs takes it up, and dropped for those
who have not arrived once the client retention period has passed since the import."""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from app_manifest.manifest import LocationScope
from pydantic import AwareDatetime
from pydantic import Field
from workspace_layout.desktop_import import CarriedArrangement
from workspace_layout.desktop_import import arrangement_participant_of_client
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.state_names import CARRIED_ARRANGEMENTS_FILENAME

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.desktop_document import drop_stale_placements
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

CARRIED_ARRANGEMENTS_FILE_VERSION: Final[int] = 1


class CarriedArrangementsDocument(FrozenModel):
    """The whole of ``carried_arrangements.json``."""

    version: int = Field(description="The file format version")
    carried_until: AwareDatetime = Field(description="When the arrangements not yet taken up are dropped")
    arrangements: tuple[CarriedArrangement, ...] = Field(description="Each person's arrangement, at most one each")


@pure
def arrangement_of_participant(
    arrangements: Sequence[CarriedArrangement], participant: ParticipantKey
) -> CarriedArrangement | None:
    return next((arrangement for arrangement in arrangements if arrangement.participant == participant), None)


@pure
def arrangement_by_first_known_client(
    records: Sequence[ClientRecord], arrangements: Sequence[CarriedArrangement]
) -> dict[ClientId, CarriedArrangement]:
    """Which client known at an import takes up each person's arrangement: the one of theirs seen most recently, so a
    person with several browsers open does not see them all rearranged at once, as if they were kept in step."""
    by_client_id: dict[ClientId, CarriedArrangement] = {}
    taken: set[ParticipantKey] = set()
    for record in sorted(records, key=lambda record: record.last_seen, reverse=True):
        participant = arrangement_participant_of_client(record)
        if participant is None or participant in taken:
            continue
        arrangement = arrangement_of_participant(arrangements, participant)
        if arrangement is not None:
            by_client_id[record.id] = arrangement
            taken.add(participant)
    return by_client_id


@pure
def arrangement_within_desktops(arrangement: CarriedArrangement, desktops: Sequence[Desktop]) -> CarriedArrangement:
    """The arrangement with every reference to what ``desktops`` do not hold dropped, as a stale placement is: the
    desktop it was last on, the layouts of other desktops, the placements of other windows, and the paths of windows
    that are not independent."""
    window_ids_by_desktop_id = {desktop.id: {window.id for window in desktop.windows} for desktop in desktops}
    independent_window_ids = {
        window.id for desktop in desktops for window in desktop.windows if window.scope is LocationScope.INDEPENDENT
    }
    return CarriedArrangement(
        participant=arrangement.participant,
        active_desktop=arrangement.active_desktop if arrangement.active_desktop in window_ids_by_desktop_id else None,
        layout_by_desktop_id={
            desktop_id: drop_stale_placements(layout, window_ids_by_desktop_id[desktop_id])
            for desktop_id, layout in arrangement.layout_by_desktop_id.items()
            if desktop_id in window_ids_by_desktop_id
        },
        window_path_by_window_id={
            window_id: stored
            for window_id, stored in arrangement.window_path_by_window_id.items()
            if window_id in independent_window_ids
        },
    )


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

    def _write_unlocked(self, arrangements: Sequence[CarriedArrangement], carried_until: datetime) -> None:
        if not arrangements:
            self._path().unlink(missing_ok=True)
            return
        document = CarriedArrangementsDocument(
            version=CARRIED_ARRANGEMENTS_FILE_VERSION, carried_until=carried_until, arrangements=tuple(arrangements)
        )
        write_json_atomic(self._path(), document.model_dump(mode="json"))

    def replace(self, arrangements: Sequence[CarriedArrangement], carried_until: datetime) -> None:
        """Keep ``arrangements`` until ``carried_until``, in place of any an earlier import left."""
        with STATE_FILES_LOCK:
            self._write_unlocked(arrangements, carried_until)

    def take(self, participant: ParticipantKey, now: datetime) -> CarriedArrangement | None:
        """Hand over ``participant``'s arrangement, still carried at ``now``, and stop carrying it, so no other browser
        of theirs takes it up; None when there is none."""
        with STATE_FILES_LOCK:
            document = self._read_unlocked()
            if document is None or document.carried_until <= now:
                return None
            taken = arrangement_of_participant(document.arrangements, participant)
            if taken is not None:
                remaining = tuple(
                    arrangement for arrangement in document.arrangements if arrangement.participant != participant
                )
                self._write_unlocked(remaining, document.carried_until)
        return taken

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
