"""What the workspace's show-around tour has done (the new-onboarding spec, section 3.4): whether it has started, the
card it resumes at when the agent's reply interrupted it, whether it has nothing left to show, and whether the shell
has put the onboarding checklist on screen for the agent's first work, in ``tour.json`` under the shell's state
directory.
Absent or unusable means it has not run, nothing waits to resume and the checklist has not been put up in a workspace
the bootstrap marked new on its first boot (``offer_tour`` beside it), so a new workspace offers the checklist once; in
any other (one that already existed when an update brought the tour in) it reads as seen, the checklist as put up. A
record written before the checklist was put up by the shell reads the same way, so an older workspace never has it
come up by itself.

Whether a tour is finished is the page's to decide and to write. A write that says so also sets the ``tour_finished``
marker, which outlives the record and is what the rest of the workspace reads."""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from onboarding_activity.markers import Marker
from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.system_interface.shell.onboarding_markers import set_onboarding_marker
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

TOUR_FILENAME: Final[str] = "tour.json"
# Written by the bootstrap (``OFFER_TOUR_SIGNAL``) on a workspace's first boot.
OFFER_TOUR_FILENAME: Final[str] = "offer_tour"
TOUR_FILE_VERSION: Final[int] = 1
TOUR_ROUTE: Final[str] = "/api/tour"
# Where the tour's pictures are hosted (the new-onboarding spec, section 3.5); the shell's page policy admits
# images from it, since the default admits only the page's own origin.
ONBOARDING_MEDIA_ORIGIN: Final[str] = "https://onboarding-media.imbueminds.com"


class TourProgress(FrozenModel):
    """What the tour has done in this workspace."""

    is_seen: bool = Field(
        description="Whether the tour has started in this workspace, however it was started, or is not offered "
        "here (a workspace that existed before the tour)"
    )
    resume_card_id: str | None = Field(
        default=None,
        min_length=1,
        description="The id of the card the tour resumes at once the agent is working again, after its reply "
        "interrupted the tour; None when nothing waits to resume",
    )
    is_finished: bool = Field(
        default=False,
        description="Whether the tour has nothing left to show: it was seen to its end or left, or it was seen and "
        "nothing waits to resume. A tour that waits to resume is not finished",
    )
    is_checklist_offered: bool = Field(
        default=True,
        description="Whether the shell has put the onboarding checklist on screen by itself, which it does once, as "
        "the agent first works or as the tour ends. A record that leaves it out was written before the shell did, "
        "and reads as offered",
    )


UNSEEN_TOUR: Final[TourProgress] = TourProgress(is_seen=False, resume_card_id=None, is_checklist_offered=False)
UNOFFERED_TOUR: Final[TourProgress] = TourProgress(is_seen=True, resume_card_id=None)

# CLEANUP: drop ``_LEGACY_RESUME_CARD_IDS``, ``_TourDocument.resume_index`` and ``_resume_card_id`` around late
# February 2027, once a tour paused before this release has had time to resume (the write as it resumes drops the
# position; files written since never hold one).
# The card each position of a ``resume_index`` resumes at, counting the cards as they stood before the opening card
# was folded into the agent's and the chat window's and the apps' cards were dropped. A dropped card's position
# resumes where this tour goes on after the cards before it, so no card that tour had yet to show is skipped.
_LEGACY_RESUME_CARD_IDS: Final[tuple[str, ...]] = (
    "agent",
    "agent",
    "workspace",
    "providers",
    "providers",
    "connect",
    "security",
    "share",
    "devices",
    "feedback",
    "providers",
    "done",
    "done",
)

# CLEANUP: drop ``_DROPPED_RESUME_CARD_IDS`` with the legacy positions above.
# A card the tour had and has dropped since its id was stored, and the card a tour paused on it resumes at: the one
# that followed it, so no card that tour had yet to show is skipped.
_DROPPED_RESUME_CARD_IDS: Final[Mapping[str, str]] = {"durable": "done"}


class _TourDocument(TourProgress):
    """The whole of ``tour.json``: the progress under a format version."""

    version: int = Field(description="The file format version")
    resume_index: int | None = Field(
        default=None,
        ge=0,
        description="The card the tour resumes at as a position in the card list, in a file written before the "
        "card's id was stored",
    )


def _resume_card_id(document: _TourDocument) -> str | None:
    """The card the stored tour resumes at: its id, or, in an older file, the card at its position; for a card
    dropped since, the card that followed it."""
    if document.resume_card_id is not None:
        return _DROPPED_RESUME_CARD_IDS.get(document.resume_card_id, document.resume_card_id)
    if document.resume_index is None:
        return None
    if document.resume_index >= len(_LEGACY_RESUME_CARD_IDS):
        return None
    return _LEGACY_RESUME_CARD_IDS[document.resume_index]


class TourStore(MutableModel):
    """Reads and writes ``tour.json`` under the shell's state lock."""

    state_directory: Path = Field(frozen=True, description="The shell's state directory")

    def _path(self) -> Path:
        return self.state_directory / TOUR_FILENAME

    def read(self) -> TourProgress:
        """What the tour has done, an older file's card position read as the card it held; when nothing usable is
        stored (logged), unseen with nothing to resume and the checklist not put up in a workspace marked new, else
        seen with the checklist put up."""
        with STATE_FILES_LOCK:
            raw = read_json_object(self._path())
        document = parse_versioned_document(raw, _TourDocument, TOUR_FILE_VERSION, self._path())
        if document is None:
            return UNSEEN_TOUR if (self.state_directory / OFFER_TOUR_FILENAME).exists() else UNOFFERED_TOUR
        return TourProgress(
            is_seen=document.is_seen,
            resume_card_id=_resume_card_id(document),
            is_finished=document.is_finished,
            is_checklist_offered=document.is_checklist_offered,
        )

    def write(self, progress: TourProgress) -> None:
        """Store the record, and set the ``tour_finished`` marker when it says the tour is finished."""
        document = _TourDocument(
            version=TOUR_FILE_VERSION,
            is_seen=progress.is_seen,
            resume_card_id=progress.resume_card_id,
            is_finished=progress.is_finished,
            is_checklist_offered=progress.is_checklist_offered,
        )
        with STATE_FILES_LOCK:
            write_json_atomic(self._path(), document.model_dump(mode="json", exclude={"resume_index"}))
        if progress.is_finished:
            set_onboarding_marker(Marker.TOUR_FINISHED)
