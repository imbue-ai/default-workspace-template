from abc import ABC
from abc import abstractmethod
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import tzinfo
from pathlib import Path

from pydantic import Field

from imbue.imbue_common.mutable_model import MutableModel
from routines.data_types import LoadedRoutine
from routines.data_types import RecurrenceAnswer
from routines.data_types import RoutineDefinition
from routines.data_types import RoutineState
from routines.data_types import RunEvent
from routines.data_types import UpdatePause
from routines.data_types import UpdateRunIdentity
from routines.paths import RoutinesPaths
from routines.primitives import ChatStatusWord
from routines.primitives import RecurrenceRequestId
from routines.primitives import RoutineId
from routines.primitives import RunId


class ClockInterface(MutableModel, ABC):
    """Where the time comes from, and how a wait passes: injected so tests run without waiting."""

    @abstractmethod
    def now(self) -> datetime:
        """The current moment, timezone-aware in UTC."""

    @abstractmethod
    def local_zone(self) -> tzinfo:
        """The workspace's local time zone, which schedules are written in."""

    @abstractmethod
    def pause(self, seconds: float) -> None:
        """Let the given time pass."""


class DefinitionStoreInterface(MutableModel, ABC):
    """The definition files: the workspace's own under ``system/routines``, and each app's under its directory's
    ``routines``. An app's files are read, and added to, but never rewritten or deleted."""

    paths: RoutinesPaths = Field(frozen=True, description="Where the definitions live")

    @abstractmethod
    def list_routines(self) -> list[LoadedRoutine]:
        """Every routine, one per id in a fixed order, broken ones included; an id more than one file has is one
        broken routine."""

    @abstractmethod
    def load(self, routine_id: RoutineId) -> LoadedRoutine:
        """One routine, wherever its file is; raises RoutineNotFoundError when there is none."""

    @abstractmethod
    def add(self, routine_id: RoutineId, definition: RoutineDefinition) -> Path:
        """Write a new definition file and commit it: in the directory of the user app the definition names, else
        under ``system/routines``. Raises RoutineExistsError when any file has the id."""

    @abstractmethod
    def replace(
        self,
        routine_id: RoutineId,
        definition: RoutineDefinition,
        change_description: str,
    ) -> Path:
        """Rewrite the workspace's own definition file, keeping its comments, and commit it; raises
        RoutineNotFoundError when there is none, AppOwnedRoutineError for an app's file and DuplicateRoutineError
        for an id more than one file has."""

    @abstractmethod
    def remove(self, routine_id: RoutineId) -> None:
        """Delete the workspace's own definition file and commit the deletion; raises as ``replace`` does."""


class StateStoreInterface(MutableModel, ABC):
    """The per-routine state files under ``data/.state/routines``."""

    paths: RoutinesPaths = Field(frozen=True, description="Where the state lives")

    @abstractmethod
    def read(self, routine_id: RoutineId) -> RoutineState:
        """The routine's state; a fresh one when it has none."""

    @abstractmethod
    def update(self, routine_id: RoutineId, transform: Callable[[RoutineState], RoutineState]) -> RoutineState:
        """Replace the state with what transform makes of it, under the state lock; answers the new state."""

    @abstractmethod
    def remove(self, routine_id: RoutineId) -> None:
        """Delete the routine's state directory, runs included."""

    @abstractmethod
    def read_update_pause(self) -> UpdatePause | None:
        """The pause the workspace's update took, or None when there is none or it cannot be read."""

    @abstractmethod
    def write_update_pause(self, pause: UpdatePause) -> None:
        """Record the pause, replacing any there was."""

    @abstractmethod
    def clear_update_pause(self) -> None:
        """Remove the pause; a pause that is not there counts as removed."""


class LedgerInterface(MutableModel, ABC):
    """The append-only run events under ``data/.state/routines/events/runs``."""

    paths: RoutinesPaths = Field(frozen=True, description="Where the ledger lives")

    @abstractmethod
    def append(self, event: RunEvent) -> None:
        """Write one event."""

    @abstractmethod
    def recent_events(self, routine_id: RoutineId, run_limit: int) -> list[RunEvent]:
        """The events of the routine's most recent runs, newest first, enough for run_limit runs."""

    @abstractmethod
    def events_of_run(self, routine_id: RoutineId, run_id: RunId) -> list[RunEvent]:
        """One run's events, oldest first; empty when the ledger has none."""

    @abstractmethod
    def rotate_if_large(self, now: datetime) -> bool:
        """Archive the ledger once it is past the size cap; answers whether it did."""


class RepositoryInterface(MutableModel, ABC):
    """The workspace's git repository, as far as the library commits to it."""

    repo_root: Path = Field(frozen=True, description="The checkout")

    @abstractmethod
    def commit_path(self, path: Path, message: str) -> None:
        """Commit one path's working-tree state and nothing else; raises DefinitionCommitError when it cannot."""


class ChatAppInterface(MutableModel, ABC):
    """The workspace's chat app, as far as a skill run drives a chat through it."""

    @abstractmethod
    def chat_status(self, chat_id: str) -> ChatStatusWord | None:
        """The chat's status; None when the chat app does not list the chat."""

    @abstractmethod
    def stop_chat(self, chat_id: str) -> None:
        """Stop the chat's agent."""

    @abstractmethod
    def interrupt_chat(self, chat_id: str) -> None:
        """Interrupt the chat's current turn."""

    @abstractmethod
    def assistant_text_after(self, chat_id: str, cursor_event_id: str | None) -> str | None:
        """The text of the newest agent message after the cursor (the whole transcript for None); None if none."""

    # CLEANUP: drop this lookup with the chat a call names to take up, once the oldest release the desktop app
    # updates in place carries newRecurrence.
    @abstractmethod
    def find_chat(self, routine_id: RoutineId) -> str | None:
        """The chat of an agent already carrying the routine (its label, or the retired runner's); None for none."""

    @abstractmethod
    def new_recurrence(
        self,
        routine_id: RoutineId,
        title: str,
        opening_message: str,
        request_id: RecurrenceRequestId,
        adopt_chat_id: str | None,
        wait: timedelta,
    ) -> RecurrenceAnswer:
        """Call ``newRecurrence`` under the routine's key, replacing a busy recurrence; raises ChatAppNoAnswerError
        when no answer came (ChatAppNoRouteError when the chat app has no such route), and ChatAppError for an
        answer that cannot be read."""

    @abstractmethod
    def remove_recurrence_key(self, routine_id: RoutineId) -> None:
        """Remove the routine's key, leaving its chat an ordinary chat; a key with no chat counts as removed."""


class NotifierInterface(MutableModel, ABC):
    """Where the runner tells the user of a routine: the Imbue Studio app's notification feed and the workspace's inbox
    app."""

    @abstractmethod
    def notify(self, routine_id: RoutineId, title: str, message: str) -> bool:
        """Send one notification headed by the title and landing on the routine's page; answers whether the Imbue
        Studio app or the inbox app took it."""


class UpdateWatchInterface(MutableModel, ABC):
    """The workspace's update, as far as routines pause while it applies."""

    @abstractmethod
    def in_flight_run(self) -> UpdateRunIdentity | None:
        """The update run under way, as its run record names it; None when none is."""

    @abstractmethod
    def is_in_flight(self, update_run: UpdateRunIdentity) -> bool:
        """Whether that update run is still under way: its record still names it, with no verdict, and its lead is
        still there."""
