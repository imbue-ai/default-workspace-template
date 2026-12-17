"""What the Caretaker remembers between nights: ``data/.state/caretaker/state.json``.

The nightly check and the Caretaker's own commands both change it, so every change is a read, a
change and a write under one file lock, and every write replaces the file in a single step.
"""

import fcntl
import os
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from contextlib import suppress
from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Final

from pydantic import Field
from pydantic import ValidationError

from app_error_scan.data_types import LogPosition
from caretaker.errors import CaretakerStateError
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.primitives import NonEmptyStr

CARETAKER_STATE_DIR: Final[Path] = Path("data/.state/caretaker")
STATE_FILENAME: Final[str] = "state.json"
BRIEFING_FILENAME: Final[str] = "briefing.json"
_LOCK_FILENAME: Final[str] = "state.lock"


class FindingKind(UpperCaseStrEnum):
    """What sort of problem the check found."""

    ROUTINE = auto()
    # The workspace's update did not go through, or waits on the user.
    UPDATE = auto()
    SERVICE = auto()
    DISK = auto()
    LOG_ERRORS = auto()
    MEMORY_STOPS = auto()
    # The chat app is up but could not say who is at work.
    AGENT_LISTING = auto()
    # Processes still running after what started them is gone.
    LEFTOVER_PROCESSES = auto()
    # Finished processes their parent never collected.
    ZOMBIE_PROCESSES = auto()


class FindingStatus(UpperCaseStrEnum):
    """Where a problem the user was told about stands."""

    OPEN = auto()
    REPAIR_FAILED = auto()
    # The user explained it or said to leave it: what they said is in the workspace's memory.
    DISMISSED = auto()
    RESOLVED = auto()


class PassStatus(UpperCaseStrEnum):
    """Where a harden pass the Caretaker started stands; one that finished has no record, since its markers are it."""

    IN_FLIGHT = auto()
    FAILED = auto()


class FindingRecord(FrozenModel):
    """A problem the check found, and what came of it."""

    key: NonEmptyStr = Field(description="What has the problem: routine:<id>, service:<program>, disk")
    kind: FindingKind = Field(description="What sort of problem it is")
    fingerprint: str = Field(description="The problem's shape; a different one under the same key is a new problem")
    first_seen_at: datetime = Field(description="When the check first found it")
    reported_at: datetime | None = Field(
        description="When the user was told of it: the chat was woken about it, or recorded what came of it; None "
        "when they have yet to be, or when a yes left it to be acted on at the next check"
    )
    status: FindingStatus = Field(description="OPEN, REPAIR_FAILED, DISMISSED or RESOLVED")


class PassRecord(FrozenModel):
    """A harden pass the Caretaker started and has not finished."""

    slug: NonEmptyStr = Field(description="The pass's name, which its worker and runtime directory are named for")
    creations: tuple[NonEmptyStr, ...] = Field(description="The creations it covers, each as <type>:<name>")
    worker_name: NonEmptyStr = Field(description="The worker that runs it")
    status: PassStatus = Field(description="IN_FLIGHT or FAILED")
    started_at: datetime = Field(description="When it was started")
    commits_at_failure: dict[str, str] = Field(
        default_factory=dict,
        description="For a failed pass, each creation's newest unhardened commit when it failed ('' for one with "
        "none): the pass is tried again only once one of them differs",
    )


class SeenRecord(FrozenModel):
    """Something stale the chat was shown, as it stood then: it is shown again once it changes, and a lease or
    pass ticket also once it has been left a while."""

    key: NonEmptyStr = Field(description="What it is: ticket:<id>, or report:<path> for a leftover report file")
    changed_at: datetime = Field(description="When it had last changed when the chat was shown it")
    shown_at: datetime = Field(description="When the chat was shown it")


class PendingIssue(FrozenModel):
    """A built-in issue waiting to go to imbue in one report, which the user asks for."""

    title: NonEmptyStr = Field(description="A short title for it")
    details: NonEmptyStr = Field(description="Its root cause, classification and fix, as the report gives each issue")
    ticket_ids: tuple[NonEmptyStr, ...] = Field(default=(), description="The tickets it came from")
    files: tuple[NonEmptyStr, ...] = Field(default=(), description="The leftover report files it came from")


class UpdateWait(FrozenModel):
    """Where tonight's wait for the update began, kept so a check that takes over the one the update's pause stopped
    goes on with the same wait instead of starting it over."""

    run_id: NonEmptyStr = Field(description="The routine run of the check that is waiting")
    started_at: datetime = Field(description="When the night's wait began")
    quiet_hours_close: datetime | None = Field(
        description="When the night's quiet hours close, as the wait began; None when it began outside them"
    )


class CaretakerState(FrozenModel):
    """Everything the Caretaker carries from one night to the next."""

    consent: bool | None = Field(
        default=None,
        description="The user's answer to whether the Caretaker looks after the workspace; None until given",
    )
    first_check_at: datetime | None = Field(
        default=None,
        description="When the check first ran in this workspace, which only starts the clock: the Caretaker "
        "introduces itself at the nightly check after it",
    )
    handed_over_at: datetime | None = Field(
        default=None,
        description="When the workspace was handed to whoever created it: the boot that found their document "
        "started the clock again then if the Caretaker had not introduced itself, since a pool host's checks ran "
        "while it was baked",
    )
    introduced_at: datetime | None = Field(default=None, description="When the Caretaker introduced itself")
    asked_at: datetime | None = Field(default=None, description="When the user was last asked for their answer")
    findings: tuple[FindingRecord, ...] = Field(
        default=(), description="The problems still there, and those the user dismissed even while gone, by key"
    )
    passes: tuple[PassRecord, ...] = Field(default=(), description="The passes started and not finished")
    markers_backfilled_at: datetime | None = Field(
        default=None,
        description="When the markers of harden passes from before markers existed were written, which happens once",
    )
    last_digest_at: datetime | None = Field(default=None, description="When the weekly note last went to the chat")
    seen: tuple[SeenRecord, ...] = Field(
        default=(),
        description="The stale tickets and leftover report files the chat was last shown, as they stood then",
    )
    pending_report: tuple[PendingIssue, ...] = Field(
        default=(),
        description="The built-in issues gathered for one report to imbue, which goes out when the user asks",
    )
    log_positions: tuple[LogPosition, ...] = Field(
        default=(),
        description="How far the scan behind the last weekly note read each service log; the next note's scan "
        "starts there, so nothing it told is told again",
    )

    harden_until: datetime | None = Field(
        default=None,
        description="When tonight's check waited for an update, the end of the night's quiet hours moved later by "
        "as long as it waited: harden passes may start until then. None on a night it did not wait",
    )
    update_wait: UpdateWait | None = Field(
        default=None,
        description="Where the wait for the update of the last check a routine ran began, which every such check "
        "records as it starts, whether or not it then waits; None before any",
    )

    def finding(self, key: str) -> FindingRecord | None:
        return next((record for record in self.findings if record.key == key), None)

    def harden_pass(self, slug: str) -> PassRecord | None:
        return next((record for record in self.passes if record.slug == slug), None)


class CaretakerStateStore(FrozenModel):
    """The state file of one workspace, and the briefing beside it."""

    repo_root: Path = Field(description="The workspace checkout")

    @property
    def directory(self) -> Path:
        return self.repo_root / CARETAKER_STATE_DIR

    @property
    def state_path(self) -> Path:
        return self.directory / STATE_FILENAME

    @property
    def briefing_path(self) -> Path:
        return self.directory / BRIEFING_FILENAME

    def read(self) -> CaretakerState:
        """The stored state; a fresh one when nothing was ever stored.

        Raises CaretakerStateError for a file that is not a state: reading it as fresh would forget the user's answer.
        """
        try:
            text = self.state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return CaretakerState()
        except OSError as e:
            raise CaretakerStateError(f"cannot read {self.state_path}: {e}") from e
        try:
            return CaretakerState.model_validate_json(text)
        except ValidationError as e:
            raise CaretakerStateError(f"{self.state_path} does not hold the Caretaker's state: {e}") from e

    def write(self, state: CaretakerState) -> None:
        """Store ``state``; a writer that read the state first holds ``locked`` across both."""
        write_atomically(self.state_path, state.model_dump_json(indent=2) + "\n")

    def update(self, change: Callable[[CaretakerState], CaretakerState]) -> CaretakerState:
        """Store what ``change`` makes of the stored state, with no other writer in between; answers it as stored."""
        with self.locked():
            changed = change(self.read())
            self.write(changed)
            return changed

    @contextmanager
    def locked(self) -> Generator[None, None, None]:
        """Hold the state's lock for the block, waiting for whoever has it."""
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / _LOCK_FILENAME).open("a+") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield


def write_atomically(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` in one step, so a reader sees the old file or the new one, never part of one.

    Raises CaretakerStateError when the file cannot be written.
    """
    scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with scratch.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        scratch.replace(path)
    except OSError as e:
        # The scratch file is litter at worst; what could not be written is the error worth reporting.
        with suppress(OSError):
            scratch.unlink(missing_ok=True)
        raise CaretakerStateError(f"cannot write {path}: {e}") from e
