"""Which onboarding facts the shell has already written to its client-activity log, in ``onboarding_facts.json``
under the shell's state directory: the onboarding items written as done (``checklist_item_done``), the apps the
user built written as registered (``user_app_built``), and whether the owner's first arrival was written
(``owner_arrived``) or never will be. Each is written to the log once per workspace, so the record only ever grows.

Only a workspace whose first boot carried a build that logs that arrival has ``owner_arrived`` written: the
bootstrap leaves ``log_owner_arrival`` beside this record on that boot. A workspace that existed before has its owner's
arrival settled as never written, so the analytics never take it for one whose onboarding the log holds.

Absent or unusable reads as nothing written, so every fact that holds is written again: whoever reads the log takes
a fact's first event."""

from enum import auto
from pathlib import Path
from typing import Final

from pydantic import Field

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.state_files import parse_versioned_document
from imbue.system_interface.shell.state_files import read_json_object
from imbue.system_interface.shell.state_files import write_json_atomic

ONBOARDING_FACTS_FILENAME: Final[str] = "onboarding_facts.json"
ONBOARDING_FACTS_FILE_VERSION: Final[int] = 1
# Written by the bootstrap (``LOG_OWNER_ARRIVAL_SIGNAL``) on a workspace's first boot.
LOG_OWNER_ARRIVAL_FILENAME: Final[str] = "log_owner_arrival"


class OwnerArrival(LowerCaseStrEnum):
    """Where the workspace's ``owner_arrived`` stands (a value of ``onboarding_facts.json``)."""

    # The owner has not arrived since the shell began logging arrivals.
    UNDECIDED = auto()
    WRITTEN = auto()
    # The workspace began on a build from before ``owner_arrived``, so none is ever written.
    NEVER_WRITTEN = auto()


class OnboardingFacts(FrozenModel):
    """The onboarding facts already written to the client-activity log."""

    done_item_ids: tuple[str, ...] = Field(default=(), description="The onboarding items written as done, by id")
    built_app_names: tuple[str, ...] = Field(
        default=(), description="The apps the user built that were written as registered, by name"
    )
    owner_arrival: OwnerArrival = Field(
        default=OwnerArrival.UNDECIDED, description="Whether the owner's first arrival was written, or never will be"
    )


class _OnboardingFactsDocument(OnboardingFacts):
    """The whole of ``onboarding_facts.json``: the facts under a format version."""

    version: int = Field(description="The file format version")


class OnboardingFactsStore(MutableModel):
    """Reads and writes ``onboarding_facts.json`` under the shell's state lock."""

    state_directory: Path = Field(frozen=True, description="The shell's state directory")

    def _path(self) -> Path:
        return self.state_directory / ONBOARDING_FACTS_FILENAME

    def read(self) -> OnboardingFacts:
        """The facts already written; none when nothing usable is stored (logged)."""
        with STATE_FILES_LOCK:
            raw = read_json_object(self._path())
        document = parse_versioned_document(raw, _OnboardingFactsDocument, ONBOARDING_FACTS_FILE_VERSION, self._path())
        if document is None:
            return OnboardingFacts()
        return OnboardingFacts(
            done_item_ids=document.done_item_ids,
            built_app_names=document.built_app_names,
            owner_arrival=document.owner_arrival,
        )

    def write(self, facts: OnboardingFacts) -> None:
        """Store the record; raises ShellStateError when it cannot be written."""
        document = _OnboardingFactsDocument(
            version=ONBOARDING_FACTS_FILE_VERSION,
            done_item_ids=facts.done_item_ids,
            built_app_names=facts.built_app_names,
            owner_arrival=facts.owner_arrival,
        )
        with STATE_FILES_LOCK:
            write_json_atomic(self._path(), document.model_dump(mode="json"))
